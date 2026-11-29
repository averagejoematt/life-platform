"""tests/test_drift_sentinel_standalone_6349.py — the drift sentinel's own workflow and the
parallel week with the remediation workflow's step (#6349).

Four things are held here:

  1. `.github/workflows/drift-sentinel.yml` is the SAME sentinel: same cron day set as the
     one cadence source, same step body, same env, same role, no write-scoped token
     permission, and no artifact upload (the repo is public);
  2. the two runs of a day cannot overwrite each other's report, and a bad lane name
     writes nothing instead of falling back to the canonical keys;
  3. the cadence dead-man still grades the canonical record set only — the standalone
     report's nested key is not read as a date;
  4. the comparison command says MATCH only when both reports were read and agree.

All fixture values are synthetic. Nothing here reaches AWS or the network.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

import pytest

yaml = pytest.importorskip("yaml", reason="PyYAML parses the workflow documents under test")

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(_ROOT, "deploy"), os.path.join(_ROOT, "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import drift_sentinel as ds  # noqa: E402
import sentinel_cadence as scad  # noqa: E402
import sentinel_parallel as sp  # noqa: E402

_WF_DIR = os.path.join(_ROOT, ".github", "workflows")
_STANDALONE = os.path.join(_WF_DIR, "drift-sentinel.yml")
_REMEDIATION = os.path.join(_WF_DIR, "remediation-agent.yml")
_STEP = "Infra drift sentinel"
_ROLE = "arn:aws:iam::205930651321:role/github-actions-remediation-role"


def _load(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _triggers(wf):
    # PyYAML reads the bare key `on` as the boolean True.
    return wf.get("on") or wf.get(True) or {}


def _steps(wf):
    return [s for job in wf["jobs"].values() for s in job["steps"]]


def _step(wf, name):
    hits = [s for s in _steps(wf) if s.get("name") == name]
    assert len(hits) == 1, f"expected exactly one step named {name!r}, found {len(hits)}"
    return hits[0]


def _executable(script):
    """A run script minus comment-only and blank lines: the rule is about what executes."""
    return [ln.strip() for ln in script.splitlines() if ln.strip() and not ln.strip().startswith("#")]


def _cron_minute_of_day(wf):
    crons = [row["cron"] for row in _triggers(wf)["schedule"]]
    assert len(crons) == 1, crons
    minute, hour = crons[0].split()[:2]
    return int(hour) * 60 + int(minute)


# ── 1. the workflow ──────────────────────────────────────────────────────────


def test_the_standalone_workflow_runs_on_the_cadence_sources_day_set():
    """ONE cadence source (#3508): `sentinel_cadence` parses the remediation workflow's
    cron. The standalone workflow's cron must fire on exactly that day set — read through
    the same parser, so this cannot pass by both sides sharing a typo'd literal."""
    assert scad.CADENCE_SOURCE_ERROR is None, scad.CADENCE_SOURCE_ERROR
    assert os.path.samefile(
        scad.WORKFLOW_PATH, _REMEDIATION
    ), "the cadence source moved: the parallel week's cut-over has happened, retire this file's parallel checks with it"
    assert scad.workflow_cron_weekdays(_STANDALONE) == scad.EXPECTED_WEEKDAYS

    # NEGATIVE CONTROL: a different day set in the standalone file is seen as different.
    with open(_STANDALONE, encoding="utf-8") as f:
        text = f.read()
    crons = scad._CRON_RE.findall(text)
    assert len(crons) == 1, crons
    mutated = text.replace(crons[0], " ".join(crons[0].split()[:4] + ["1"]))
    assert mutated != text
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "mutated.yml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(mutated)
        assert scad.workflow_cron_weekdays(path) != scad.EXPECTED_WEEKDAYS


def test_the_standalone_workflow_is_the_same_sentinel_step():
    """Every offender is collected and reported together."""
    new, old = _load(_STANDALONE), _load(_REMEDIATION)
    new_step, old_step = _step(new, _STEP), _step(old, _STEP)
    problems = []

    triggers = _triggers(new)
    if "workflow_dispatch" not in triggers:
        problems.append("no workflow_dispatch trigger")
    if set(triggers) - {"schedule", "workflow_dispatch"}:
        problems.append(f"unexpected trigger(s): {sorted(set(triggers) - {'schedule', 'workflow_dispatch'})}")

    # Offset in time so the two sweeps do not overlap (CloudFormation refuses a second
    # drift detection on a stack while one is running). Same UTC day, at least an hour on.
    gap = _cron_minute_of_day(new) - _cron_minute_of_day(old)
    if gap < 60:
        problems.append(
            f"the standalone cron fires {gap} min after the remediation cron; it must be at least 60 min later the same UTC day"
        )

    # Same body: what executes is identical to the remediation step's.
    if _executable(new_step["run"]) != _executable(old_step["run"]):
        problems.append("the step's executable lines differ from the remediation workflow's step")

    # Same env, plus the report lane — and the lane is on the standalone side ONLY.
    if dict(new_step["env"]) != {**old_step["env"], sp.LANE_ENV: sp.STANDALONE_LANE}:
        problems.append("the step's env is not the remediation step's env plus DRIFT_REPORT_LANE=standalone")
    if sp.LANE_ENV in old_step["env"] or sp.LANE_ENV in (old.get("env") or {}) or sp.LANE_ENV in (new.get("env") or {}):
        problems.append("DRIFT_REPORT_LANE must be set on the standalone sentinel step only")

    # Same role, through the shared composite.
    roles = [s["with"]["aws-role"] for s in _steps(new) if "setup-ci" in str(s.get("uses", "")) and (s.get("with") or {}).get("aws-role")]
    old_roles = [
        s["with"]["aws-role"] for s in _steps(old) if "setup-ci" in str(s.get("uses", "")) and (s.get("with") or {}).get("aws-role")
    ]
    if roles != [_ROLE] or old_roles != [_ROLE]:
        problems.append(f"role(s) assumed: standalone {roles}, remediation {old_roles}; both must be exactly [{_ROLE}]")

    # Minimum token permissions: everything the sentinel reads, nothing it could write with.
    want = {"id-token": "write", "contents": "read", "actions": "read", "security-events": "read"}
    if new.get("permissions") != want:
        problems.append(f"permissions are {new.get('permissions')}, expected exactly {want}")
    for job_name, job in new["jobs"].items():
        if "permissions" in job:
            problems.append(f"job {job_name!r} overrides the workflow permissions")
    # The read scopes it keeps are the ones the remediation workflow grants the step today.
    for scope in ("actions", "security-events"):
        if old["permissions"].get(scope) != "read":
            problems.append(f"remediation-agent.yml no longer grants {scope}: read — re-derive the standalone set")

    # Public repo: the report never leaves through an artifact, and actions are sha-pinned.
    for s in _steps(new):
        uses = str(s.get("uses", ""))
        if "upload-artifact" in uses:
            problems.append("the workflow uploads an artifact")
        if uses and not uses.startswith("./") and not re.search(r"@[0-9a-f]{40}$", uses):
            problems.append(f"action not pinned by full sha: {uses}")

    # A sentinel that crashes must red its own workflow.
    if new_step.get("continue-on-error") or any(job.get("continue-on-error") for job in new["jobs"].values()):
        problems.append("the standalone sentinel step swallows its own failure")

    # Full history, or the site-SHA ancestry check cannot run.
    checkout = [s for s in _steps(new) if "actions/checkout" in str(s.get("uses", ""))]
    if not checkout or (checkout[0].get("with") or {}).get("fetch-depth") != 0:
        problems.append("checkout is not fetch-depth: 0")

    assert not problems, "drift-sentinel.yml:\n  " + "\n  ".join(problems)


def test_every_run_script_in_the_standalone_workflow_is_valid_bash():
    scripts = [s["run"] for s in _steps(_load(_STANDALONE)) if "run" in s]
    assert len(scripts) >= 3
    bad = []
    for script in scripts:
        shell = re.sub(r"\$\{\{.*?\}\}", "expr", script)
        proc = subprocess.run(["bash", "-n"], input=shell, text=True, capture_output=True, timeout=30)
        if proc.returncode != 0:
            bad.append(f"{script.splitlines()[0]!r}: {proc.stderr.strip()}")
    assert not bad, bad


def test_the_install_step_covers_the_sentinels_real_imports():
    """The producer census imports tests/test_heartbeat_completeness.py, which imports
    pytest at module level. Without it that leg reports `error` in the standalone run
    only, and the two reports could never match."""
    install = [s["run"] for s in _steps(_load(_STANDALONE)) if "ci_pins.py" in s.get("run", "")]
    assert len(install) == 1
    pins = re.search(r"\$\(python3 scripts/ci_pins\.py ([^)]+)\)", install[0]).group(1).split()
    assert {"boto3", "botocore", "pytest"} <= set(pins), pins


# ── 2. the report lane ───────────────────────────────────────────────────────


class _PutRecorder:
    def __init__(self):
        self.keys = []

    def put_object(self, **kw):
        self.keys.append(kw["Key"])


_RECORD = {"date": "2031-03-05", "generated_at": "2031-03-05T19:55:00+00:00", "status": "clean", "summary": "synthetic", "checks": {}}


def test_report_keys_default_to_the_canonical_pair_and_a_lane_moves_both(monkeypatch):
    monkeypatch.delenv(sp.LANE_ENV, raising=False)
    assert sp.report_keys("2031-03-05") == ("drift-log/2031-03-05.json", "drift-log/latest.json")
    monkeypatch.setenv(sp.LANE_ENV, "standalone")
    assert sp.report_keys("2031-03-05") == ("drift-log/standalone/2031-03-05.json", "drift-log/standalone/latest.json")
    # An explicit empty lane is the canonical pair even with the variable set (the comparison reads both).
    assert sp.report_keys("2031-03-05", "") == ("drift-log/2031-03-05.json", "drift-log/latest.json")
    for bad in ("../raw", "a/b", "Standalone", "2031-03-05", "-x", "x" * 40, "latest.json"):
        with pytest.raises(ValueError):
            sp.report_prefix(bad)


def test_persist_writes_one_pair_and_never_the_other(monkeypatch):
    fake = _PutRecorder()
    monkeypatch.setattr(ds, "_client", lambda *a, **k: fake)

    monkeypatch.delenv(sp.LANE_ENV, raising=False)
    assert ds.persist(dict(_RECORD)).endswith("/drift-log/latest.json")
    assert fake.keys == ["drift-log/2031-03-05.json", "drift-log/latest.json"]

    fake.keys.clear()
    monkeypatch.setenv(sp.LANE_ENV, "standalone")
    assert ds.persist(dict(_RECORD)).endswith("/drift-log/standalone/latest.json")
    assert fake.keys == ["drift-log/standalone/2031-03-05.json", "drift-log/standalone/latest.json"]

    # A lane that is not a slug writes NOTHING — never the canonical keys.
    fake.keys.clear()
    monkeypatch.setenv(sp.LANE_ENV, "../standalone")
    with pytest.raises(ValueError):
        ds.persist(dict(_RECORD))
    assert fake.keys == []


def test_the_lane_is_inside_what_the_role_can_already_write_and_read():
    """No IAM change: the standalone keys must fall under grants the remediation role
    already holds (PutObject on drift-log/*, GetObject on the bucket)."""
    import fnmatch

    with open(os.path.join(_ROOT, "infra", "iam", "github-actions-remediation-role.permissions.json"), encoding="utf-8") as f:
        policy = json.load(f)

    def allowed(action, arn):
        for st in policy["Statement"]:
            if st.get("Effect") != "Allow":
                continue
            acts = st["Action"] if isinstance(st["Action"], list) else [st["Action"]]
            res = st["Resource"] if isinstance(st["Resource"], list) else [st["Resource"]]
            if action in acts and any(fnmatch.fnmatchcase(arn, r) for r in res):
                return True
        return False

    for key in sp.report_keys("2031-03-05", sp.STANDALONE_LANE):
        arn = f"arn:aws:s3:::matthew-life-platform/{key}"
        assert allowed("s3:PutObject", arn), key
        assert allowed("s3:GetObject", arn), key
    assert not allowed("s3:PutObject", "arn:aws:s3:::matthew-life-platform/raw/x.json"), "the matcher itself cannot fail"


# ── 3. the cadence dead-man grades the canonical set only ────────────────────


class _ListOnly:
    def __init__(self, keys):
        self._keys = keys

    def list_objects_v2(self, **kw):
        return {"Contents": [{"Key": k} for k in self._keys], "IsTruncated": False}


def test_the_cadence_check_does_not_read_a_standalone_report_as_a_date():
    """Thursday 2031-03-06; every Mon/Wed/Fri of the lookback is present canonically.
    The standalone lane's keys — including one for a day the canonical set LACKS — must
    change nothing: not crash the staleness arithmetic, and not fill a canonical gap."""
    now = datetime(2031, 3, 6, 12, tzinfo=timezone.utc)
    canonical = [d.isoformat() for d in scad._expected_dates(now)]
    assert len(canonical) >= 5
    nested = [f"drift-log/standalone/{d}.json" for d in canonical] + ["drift-log/standalone/latest.json"]

    keys = [f"drift-log/{d}.json" for d in canonical] + ["drift-log/latest.json"] + nested
    res = scad.check_sentinel_cadence(client_factory=lambda *a, **k: _ListOnly(keys), now=now)
    assert res["status"] == "clean", res
    assert res["latest_date"] == max(canonical)

    # A canonical gap stays a gap even though the standalone lane has that day.
    gapped = [k for k in keys if k != f"drift-log/{canonical[-2]}.json"]
    res = scad.check_sentinel_cadence(client_factory=lambda *a, **k: _ListOnly(gapped), now=now)
    assert res["status"] == "drift" and res["missing_dates"] == [canonical[-2]], res


# ── 4. the comparison ────────────────────────────────────────────────────────


def _report(**statuses):
    return {
        "date": "2031-03-05",
        "generated_at": "2031-03-05T17:40:00+00:00",
        "status": "drift" if "drift" in statuses.values() else "clean",
        "checks": {name: {"status": st, "detail": f"synthetic {name}"} for name, st in statuses.items()},
    }


class _Bodies:
    """get_object over a dict of key -> record; a missing key raises like S3 does."""

    def __init__(self, objects):
        self._objects = objects

    def get_object(self, Bucket, Key):
        if Key not in self._objects:
            raise KeyError(f"NoSuchKey: {Key}")
        body = json.dumps(self._objects[Key]).encode()
        return {"Body": type("B", (), {"read": lambda self: body})()}


def test_compare_matches_on_verdicts_and_names_every_difference():
    a = _report(bucket_policy="clean", raw_replication="clean", cfn_drift="drift")
    same = _report(bucket_policy="clean", raw_replication="clean", cfn_drift="drift")
    same["checks"]["cfn_drift"]["detail"] = "a different detail string is not a different verdict"
    res = sp.compare(a, same)
    assert res["match"] and len(res["same"]) == 3
    assert sp.verdict_digest(a) == sp.verdict_digest(same)

    differs = _report(bucket_policy="clean", raw_replication="degraded", cfn_drift="drift")
    res = sp.compare(a, differs)
    assert not res["match"] and res["differing"] == {"raw_replication": ("clean", "degraded")}
    assert sp.verdict_digest(a) != sp.verdict_digest(differs)

    fewer = _report(bucket_policy="clean", cfn_drift="drift")
    res = sp.compare(a, fewer)
    assert not res["match"] and res["only_canonical"] == ["raw_replication"] and res["only_standalone"] == []

    # Two reports with no checks agree about nothing; that is not a match.
    assert not sp.compare({"checks": {}}, {"checks": {}})["match"]
    # A check with no status never equals another check with no status.
    assert not sp.compare({"checks": {"x": {}}}, {"checks": {"x": {"status": "clean"}}})["match"]


def test_the_comparison_command_reads_both_keys_and_never_calls_a_missing_report_a_match():
    a = _report(bucket_policy="clean", raw_replication="clean")
    b = _report(bucket_policy="clean", raw_replication="clean")
    both = {"drift-log/2031-03-05.json": a, "drift-log/standalone/2031-03-05.json": b}
    lines = []
    assert sp.run("2031-03-05", _Bodies(both), "bucket", out=lines.append) == 0
    assert lines[-1].startswith("MATCH: 2 checks")
    assert not any("synthetic" in ln for ln in lines), "the comparison printed a check's detail, not just its verdict"

    b["checks"]["raw_replication"]["status"] = "drift"
    lines.clear()
    assert sp.run("2031-03-05", _Bodies(both), "bucket", out=lines.append) == 1
    assert lines[-1].startswith("MISMATCH") and "raw_replication" in lines[-1]

    for missing in both:
        lines.clear()
        partial = {k: v for k, v in both.items() if k != missing}
        assert sp.run("2031-03-05", _Bodies(partial), "bucket", out=lines.append) == 2
        assert lines[-1].startswith("INCOMPLETE")
        assert any(missing in ln and "NOT READ" in ln for ln in lines)
