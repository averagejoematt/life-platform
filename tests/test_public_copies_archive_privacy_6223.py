"""tests/test_public_copies_archive_privacy_6223.py — the archive's API copies follow the live publication policy (#6223).

2026-11-26: `scripts/check_public_copies.py --check` passed while the public archive tarball still held route copies with
restraint-derived names and a character method the live routes no longer serve. Rule C (``--check`` red, like the rest of
rule C) now fails an archived ``api/`` copy that carries a word the live policy withholds — the route walk's ONE list,
``character_privacy.withheld_public_tokens`` — or that declares an older character public-method version, and an archive
built before the newest public-method change. A clean archive passes; each must-fail fixture fails by name.
"""

from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

import check_public_copies as C  # noqa: E402
import restraint_route_walk as RW  # noqa: E402
from health import character_privacy as CP  # noqa: E402

NOW = CP.PUBLIC_METHOD_VERSION
EPOCH = max(m.get("defined_on") or "" for m in CP.PUBLIC_METHOD_HISTORY)


def _members(character: dict, config: dict | None = None) -> dict:
    out = {"api/character.json": json.dumps(character).encode()}
    if config is not None:
        out["api/character_config.json"] = json.dumps(config).encode()
    return out


CLEAN_CHAR = {"character": {"status": "recalculating", "method": {"version": NOW, "origin": "live"}}, "pillars": [{"name": "sleep"}]}
CLEAN_CONFIG = {"public_method": {"version": NOW, "history": [{"version": m["version"]} for m in CP.PUBLIC_METHOD_HISTORY]}}
BUILT = {"generated_at": f"{EPOCH}T23:00:00Z"}


def test_a_clean_archive_passes():
    assert C.archive_privacy_issues(_members(CLEAN_CHAR, CLEAN_CONFIG), BUILT) == []


def test_must_fail_an_archived_copy_with_a_withheld_word():
    token = CP.withheld_public_tokens(json.load(open(os.path.join(ROOT, "config", "character_sheet.json"))))[0]
    bad = dict(CLEAN_CHAR, pillars=[{"name": "mind", "drivers": {"top": [token]}}])
    issues = C.archive_privacy_issues(_members(bad, CLEAN_CONFIG), BUILT)
    assert [i[1] for i in issues] == ["C"] and "withholds" in issues[0][2] and "api/character.json" in issues[0][2]


def test_must_fail_an_archived_copy_served_under_an_older_method():
    old = {"character": {"method": {"version": CP.PUBLIC_METHOD_V1}}}
    issues = C.archive_privacy_issues(_members(old, CLEAN_CONFIG), BUILT)
    assert len(issues) == 1 and CP.PUBLIC_METHOD_V1 in issues[0][2]


def test_must_fail_an_archive_built_before_the_newest_method_change():
    issues = C.archive_privacy_issues(_members(CLEAN_CHAR, CLEAN_CONFIG), {"generated_at": "2026-11-01T00:00:00Z"})
    assert len(issues) == 1 and "before the public method change" in issues[0][2]


def test_the_guard_and_the_route_walk_read_one_token_list():
    policy = set(C._withheld_tokens())
    assert policy and policy <= set(RW.tokens())


def test_the_standalone_visual_sweep_archives_privately_and_uploads_no_public_artifact():
    """#6223 (owner ruling 2026-11-23): this repo is public, so a run artifact is a public copy of rendered pages that
    outlives a later removal. The standalone sweep copies qa-screenshots/ to the private archive prefix instead (the
    same diagnosis-role grant the #1441 step uses) and has no upload-artifact step at all."""
    import yaml

    with open(os.path.join(ROOT, ".github", "workflows", "visual-qa.yml"), encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    steps = [s for job in doc["jobs"].values() for s in job.get("steps") or []]
    assert not [s for s in steps if "upload-artifact" in str(s.get("uses") or "")], "visual-qa.yml regained a public artifact upload"
    archive = [s for s in steps if "deploy/archive_qa_sweep.sh qa-screenshots" in str(s.get("run") or "")]
    assert archive, "the private archive copy of qa-screenshots/ is gone"
    with open(os.path.join(ROOT, "deploy", "archive_qa_sweep.sh"), encoding="utf-8") as fh:
        assert "s3://matthew-life-platform/generated/qa_archive/screenshots/" in fh.read()


def test_the_archive_script_copies_to_the_private_prefix_and_never_fails(tmp_path):
    """The copy is advisory: a failing CLI WARNs and exits 0; a missing directory WARNs and exits 0; a working CLI
    is called with the private prefix and the run id."""
    import subprocess

    script = os.path.join(ROOT, "deploy", "archive_qa_sweep.sh")
    calls = tmp_path / "calls.txt"
    fake = tmp_path / "aws"
    fake.write_text(f'#!/usr/bin/env bash\necho "$@" >> "{calls}"\nexit ${{FAKE_RC:-0}}\n')
    fake.chmod(0o755)
    sweep = tmp_path / "qa-screenshots"
    sweep.mkdir()
    (sweep / "report.json").write_text("{}")
    env = {**os.environ, "AWS_CLI": str(fake)}
    ok = subprocess.run(["bash", script, str(sweep), "123"], env=env, capture_output=True, text=True)
    assert ok.returncode == 0 and "archived privately" in ok.stdout
    assert "s3://matthew-life-platform/generated/qa_archive/screenshots/" in calls.read_text()
    assert "/run-123/" in calls.read_text()
    bad = subprocess.run(["bash", script, str(sweep), "123"], env={**env, "FAKE_RC": "1"}, capture_output=True, text=True)
    assert bad.returncode == 0 and "failed (advisory)" in bad.stdout
    gone = subprocess.run(["bash", script, str(tmp_path / "missing")], env=env, capture_output=True, text=True)
    assert gone.returncode == 0 and "nothing to archive" in gone.stdout


def test_the_ai_screens_leg_keeps_the_1441_key_layout(tmp_path):
    """The #1441 leg moved out of the workflow unchanged: one <date>/<slug>.png per AI-surface page that has a
    screenshot, a WARN for one that does not, and exit 0 either way."""
    import subprocess

    script = os.path.join(ROOT, "deploy", "archive_qa_sweep.sh")
    calls = tmp_path / "calls.txt"
    fake = tmp_path / "aws"
    fake.write_text(f'#!/usr/bin/env bash\necho "$@" >> "{calls}"\n')
    fake.chmod(0o755)
    sweep = tmp_path / "qa-screenshots"
    sweep.mkdir()
    (sweep / "home.png").write_bytes(b"png")
    env = {**os.environ, "AWS_CLI": str(fake), "QA_MANIFEST_CMD": "printf home\\nmissing\\n #"}
    r = subprocess.run(["bash", script, "--ai-screens", str(sweep)], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "qa_archive: 1 AI-surface screenshot(s) archived" in r.stdout
    assert "WARN: no screenshot at" in r.stdout and "missing.png" in r.stdout
    line = calls.read_text().strip()
    assert line.startswith(f"s3 cp {sweep}/home.png s3://matthew-life-platform/generated/qa_archive/screenshots/")
    assert line.split()[3].endswith("/home.png")


# The set-wide check (#6223): no workflow on this PUBLIC repo uploads rendered pages or screenshots as a run artifact.
# The residue ledger it held drained on 2026-11-29 (owner approval): fresh-eyes archives privately under a scoped grant
# on the remediation role, and the v9 root build reaches the record job through the private www-previous/ prefix.
_RENDERED_PATH = ("screenshot", "qa-screenshots", "dist", "www/", "site/", ".png", "_site")


def test_no_workflow_uploads_rendered_pages_or_screenshots():
    import yaml

    found = set()
    wf_dir = os.path.join(ROOT, ".github", "workflows")
    for name in sorted(os.listdir(wf_dir)):
        if not name.endswith((".yml", ".yaml")):
            continue
        with open(os.path.join(wf_dir, name), encoding="utf-8") as fh:
            doc = yaml.safe_load(fh) or {}
        for job in (doc.get("jobs") or {}).values():
            for step in job.get("steps") or []:
                if "upload-artifact" not in str(step.get("uses") or ""):
                    continue
                path = str((step.get("with") or {}).get("path") or "")
                if any(t in path for t in _RENDERED_PATH):
                    found.add((name, path.strip()))
    assert not found, f"a workflow uploads rendered pages or screenshots as a public run artifact: {sorted(found)}"


def test_every_qa_screenshot_job_archives_privately_under_the_diagnosis_role():
    import yaml

    # each archiving job runs under a role that holds the scoped put on the private prefix (infra/iam is the source)
    granted = set()
    for role in ("diagnosis", "remediation"):
        with open(os.path.join(ROOT, "infra", "iam", f"github-actions-{role}-role.permissions.json"), encoding="utf-8") as fh:
            if "generated/qa_archive/screenshots/*" in fh.read():
                granted.add(f"github-actions-{role}-role")
    for name in ("ci-cd.yml", "site-deploy.yml", "web-preview-deploy.yml", "webkit-mobile-qa.yml", "fresh-eyes.yml"):
        with open(os.path.join(ROOT, ".github", "workflows", name), encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
        jobs = [j for j in doc["jobs"].values() if any("archive-qa-sweep" in str(s.get("uses") or "") for s in j.get("steps") or [])]
        assert jobs, f"{name}: no private archive step"
        for job in jobs:
            text = json.dumps(job)
            assert any(r in text for r in granted), f"{name}: the archive step's job is on no role granted the prefix {granted}"


def test_the_v9_root_build_reaches_the_record_job_privately():
    """#6223: the deploy job's root sync stages the build at www-previous/<sha>/ (private) with a sibling completion
    marker; the green-only record job moves LATEST to it with --staged. No upload or download artifact remains."""
    import yaml

    with open(os.path.join(ROOT, ".github", "workflows", "web-preview-deploy.yml"), encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    runs = {j: [str(s.get("run") or "") for s in (job.get("steps") or [])] for j, job in doc["jobs"].items()}
    uses = [str(s.get("uses") or "") for job in doc["jobs"].values() for s in job.get("steps") or []]
    assert not [u for u in uses if "upload-artifact" in u or "download-artifact" in u]
    assert any("www_preview_sync.sh" in r and "--stage-previous" in r for r in runs["deploy"])
    assert any("--record-previous --staged" in r for r in runs["record-previous"])
    with open(os.path.join(ROOT, "deploy", "www_preview_sync.sh"), encoding="utf-8") as fh:
        sync = fh.read()
    assert "PREVIOUS_ROOT/$BUILD_ID.staged" in sync, "the completion marker must be a SIBLING of the build prefix"
