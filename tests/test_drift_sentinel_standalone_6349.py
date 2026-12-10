"""tests/test_drift_sentinel_standalone_6349.py — the drift sentinel's one home,
`.github/workflows/drift-sentinel.yml` (#6349).

The sentinel moved out of `.github/workflows/remediation-agent.yml` into its own workflow.
After a parallel week with matching verdicts (2026-11-30, 12-02, 12-04, recorded on #6349)
the remediation step, the report lane and the comparison module were removed. Held here:

  1. the cadence source is the standalone workflow's cron, and the remediation workflow
     no longer runs the sentinel in any form;
  2. the standalone workflow is the sentinel step as it ran before: the run guard, the
     env, the role, the read scopes, no write-scoped token, no artifact upload (the repo
     is public), a crash reds the run;
  3. the report goes to the canonical `drift-log/{date}.json` + `drift-log/latest.json`
     that `remediation/drift_report.py` and the cadence dead-man read — a leftover
     `DRIFT_REPORT_LANE` cannot move it;
  4. the parallel week's `drift-log/standalone/` objects, still in the bucket, are not
     read as dates by the cadence dead-man.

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

_WF_DIR = os.path.join(_ROOT, ".github", "workflows")
_STANDALONE = os.path.join(_WF_DIR, "drift-sentinel.yml")
_REMEDIATION = os.path.join(_WF_DIR, "remediation-agent.yml")
_STEP = "Infra drift sentinel"
_LANE_ENV = "DRIFT_REPORT_LANE"  # the parallel week's report lane, retired at the cut-over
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


# ── 1. one home, one cadence source ──────────────────────────────────────────


def test_the_cadence_source_is_the_standalone_workflows_cron():
    """ONE cadence source (#3508), moved with the sentinel: `sentinel_cadence` parses the
    standalone workflow's cron, and that parse is what the run guard and the dead-man use."""
    assert scad.CADENCE_SOURCE_ERROR is None, scad.CADENCE_SOURCE_ERROR
    assert os.path.samefile(scad.WORKFLOW_PATH, _STANDALONE), scad.WORKFLOW_PATH
    assert scad.EXPECTED_WEEKDAYS == scad.workflow_cron_weekdays(_STANDALONE)
    assert scad.EXPECTED_WEEKDAYS == frozenset({0, 2, 4}), "Mon/Wed/Fri, the cadence the parallel week verified"

    # NEGATIVE CONTROL: a different day set in that file is seen as different.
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


def test_the_remediation_workflow_no_longer_runs_the_sentinel():
    """The duplicate is gone: no step by the old name, and nothing in the remediation
    workflow executes the sentinel or its cadence guard. Comments may still name them."""
    old = _load(_REMEDIATION)
    problems = [f"step {s.get('name')!r} is still present" for s in _steps(old) if s.get("name") == _STEP]
    for s in _steps(old):
        for line in _executable(s.get("run", "")):
            if "drift_sentinel.py" in line or "sentinel_cadence.py" in line:
                problems.append(f"step {s.get('name')!r} executes {line!r}")
    # The scope that existed only for the sentinel's code-scanning read moved with it.
    if "security-events" in (old.get("permissions") or {}):
        problems.append("remediation-agent.yml still grants security-events (only the sentinel used it)")
    assert not problems, "remediation-agent.yml:\n  " + "\n  ".join(problems)


def test_the_standalone_workflow_is_the_sentinel_step():
    """Every offender is collected and reported together."""
    new = _load(_STANDALONE)
    step = _step(new, _STEP)
    problems = []

    triggers = _triggers(new)
    if "workflow_dispatch" not in triggers:
        problems.append("no workflow_dispatch trigger")
    if set(triggers) - {"schedule", "workflow_dispatch"}:
        problems.append(f"unexpected trigger(s): {sorted(set(triggers) - {'schedule', 'workflow_dispatch'})}")

    # The run guard and the sweep, as they ran in the remediation step.
    want_lines = [
        'if [ "${{ github.event_name }}" = "workflow_dispatch" ] || python3 deploy/sentinel_cadence.py --should-run-today; then',
        "python3 deploy/drift_sentinel.py --fail-on raw_replication,codeql_alerts,layer_uniformity,config_drift,asset_completeness,orphan_functions,bucket_policy,dynamodb_ttl,site_sha_ancestry,github_push_runs,github_quota,hae_webhook_ingress,eventbridge_rules,sentinel_cadence,log_retention",
        "else",
        'echo "drift sentinel skipped: today is not in the schedule cron\'s day set"',
        "fi",
    ]
    if _executable(step["run"]) != want_lines:
        problems.append(f"the step's executable lines changed: {_executable(step['run'])}")

    # The env the step always had, and no report lane anywhere.
    want_env = {"AWS_REGION", "S3_BUCKET", "GH_TOKEN", "GITHUB_REPOSITORY", "GH_POSTURE_TOKEN", "GH_BILLING_TOKEN"}
    if set(step["env"]) != want_env:
        problems.append(f"the step's env keys are {sorted(step['env'])}, expected {sorted(want_env)}")
    with open(_STANDALONE, encoding="utf-8") as f:
        if _LANE_ENV in f.read():
            problems.append(f"{_LANE_ENV} is still named in the workflow (the lane was retired at the cut-over)")

    # Same role, through the shared composite.
    roles = [s["with"]["aws-role"] for s in _steps(new) if "setup-ci" in str(s.get("uses", "")) and (s.get("with") or {}).get("aws-role")]
    if roles != [_ROLE]:
        problems.append(f"role(s) assumed: {roles}; must be exactly [{_ROLE}]")

    # Minimum token permissions: everything the sentinel reads, nothing it could write with.
    want = {"id-token": "write", "contents": "read", "actions": "read", "security-events": "read"}
    if new.get("permissions") != want:
        problems.append(f"permissions are {new.get('permissions')}, expected exactly {want}")
    for job_name, job in new["jobs"].items():
        if "permissions" in job:
            problems.append(f"job {job_name!r} overrides the workflow permissions")

    # Public repo: the report never leaves through an artifact, and actions are sha-pinned.
    for s in _steps(new):
        uses = str(s.get("uses", ""))
        if "upload-artifact" in uses:
            problems.append("the workflow uploads an artifact")
        if uses and not uses.startswith("./") and not re.search(r"@[0-9a-f]{40}$", uses):
            problems.append(f"action not pinned by full sha: {uses}")

    # A sentinel that crashes must red its own workflow.
    if step.get("continue-on-error") or any(job.get("continue-on-error") for job in new["jobs"].values()):
        problems.append("the sentinel step swallows its own failure")

    # Full history, or the site-SHA ancestry check cannot run.
    checkout = [s for s in _steps(new) if "actions/checkout" in str(s.get("uses", ""))]
    if not checkout or (checkout[0].get("with") or {}).get("fetch-depth") != 0:
        problems.append("checkout is not fetch-depth: 0")

    assert not problems, "drift-sentinel.yml:\n  " + "\n  ".join(problems)


def test_every_run_script_in_the_standalone_workflow_is_valid_bash():
    scripts = [s["run"] for s in _steps(_load(_STANDALONE)) if "run" in s]
    assert len(scripts) >= 2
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


# ── 2. the report goes to the canonical keys ─────────────────────────────────


class _PutRecorder:
    def __init__(self):
        self.keys = []

    def put_object(self, **kw):
        self.keys.append(kw["Key"])


_RECORD = {"date": "2031-03-05", "generated_at": "2031-03-05T19:55:00+00:00", "status": "clean", "summary": "synthetic", "checks": {}}
_CANONICAL = ["drift-log/2031-03-05.json", "drift-log/latest.json"]


def test_persist_writes_the_canonical_pair_and_ignores_a_leftover_lane(monkeypatch):
    fake = _PutRecorder()
    monkeypatch.setattr(ds, "_client", lambda *a, **k: fake)

    monkeypatch.delenv(_LANE_ENV, raising=False)
    assert ds.persist(dict(_RECORD)).endswith("/drift-log/latest.json")
    assert fake.keys == _CANONICAL

    # A runner or shell that still exports the retired lane variable must not move the
    # report away from what drift_report.py and the cadence dead-man read.
    fake.keys.clear()
    monkeypatch.setenv(_LANE_ENV, "standalone")
    assert ds.persist(dict(_RECORD)).endswith("/drift-log/latest.json")
    assert fake.keys == _CANONICAL


def test_the_report_is_where_its_readers_look():
    """The agent's reader and the dead-man's prefix name the keys persist() writes."""
    sys.path.insert(0, os.path.join(_ROOT, "remediation"))
    import drift_report  # noqa: PLC0415

    assert drift_report.LOG_KEY == _CANONICAL[1]
    assert all(k.startswith(scad.DRIFT_LOG_PREFIX) and "/" not in k[len(scad.DRIFT_LOG_PREFIX) :] for k in _CANONICAL)


def test_the_report_keys_are_inside_what_the_role_can_write_and_read():
    """No IAM change: the keys fall under grants the remediation role already holds
    (PutObject on drift-log/*, GetObject on the bucket)."""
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

    for key in _CANONICAL:
        arn = f"arn:aws:s3:::matthew-life-platform/{key}"
        assert allowed("s3:PutObject", arn), key
        assert allowed("s3:GetObject", arn), key
    assert not allowed("s3:PutObject", "arn:aws:s3:::matthew-life-platform/raw/x.json"), "the matcher itself cannot fail"


# ── 3. the parallel week's leftover objects are not dates ───────────────────


class _ListOnly:
    def __init__(self, keys):
        self._keys = keys

    def list_objects_v2(self, **kw):
        return {"Contents": [{"Key": k} for k in self._keys], "IsTruncated": False}


def test_the_cadence_check_does_not_read_a_standalone_report_as_a_date():
    """Thursday 2031-03-06; every Mon/Wed/Fri of the lookback is present canonically.
    The parallel week's drift-log/standalone/ keys stay in the bucket after the cut-over.
    They — including one for a day the canonical set LACKS — must change nothing: not
    crash the staleness arithmetic, and not fill a canonical gap."""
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
