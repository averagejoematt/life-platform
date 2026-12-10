"""tests/test_codeql_fail_on_6238.py — any open CodeQL alert on main FAILS the scheduled drift run (#6238).

Owner ruling 2026-12-10 on the craft review: the code-scanning count was report-only, so a new
alert sat open until someone read the drift record (an alert opened 2026-11-25 was still open
on 2026-12-10). The scheduled workflow now passes `codeql_alerts` to `--fail-on`, and
`CODEQL_ALERT_BUDGET` stays a hard 0.

The argv under test is READ from `.github/workflows/drift-sentinel.yml`, so dropping the name
from the workflow reds this file, not only a docstring. The code-scanning API is faked at
`_codeql_api` with the real response shape (a JSON list of alert objects); every value is
synthetic and nothing here reaches GitHub or AWS.
"""

from __future__ import annotations

import os
import re
import shlex
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DEPLOY = os.path.join(_ROOT, "deploy")
if _DEPLOY not in sys.path:
    sys.path.insert(0, _DEPLOY)

import drift_sentinel as ds  # noqa: E402

_WORKFLOW = os.path.join(_ROOT, ".github", "workflows", "drift-sentinel.yml")

_ALERT = {
    "number": 9001,
    "rule": {"id": "py/synthetic-rule"},
    "most_recent_instance": {"location": {"path": "deploy/synthetic.py", "start_line": 1}},
}


def _workflow_argv():
    """The drift_sentinel.py arguments exactly as the scheduled step passes them."""
    with open(_WORKFLOW, encoding="utf-8") as f:
        lines = [ln.strip() for ln in f if re.match(r"\s*python3 deploy/drift_sentinel\.py\b", ln)]
    assert len(lines) == 1, f"expected exactly one drift_sentinel.py invocation in the workflow, found {lines}"
    return shlex.split(lines[0])[2:]


def _run(monkeypatch, capsys, alerts):
    """main() with the workflow's argv, every other check clean, and the REAL check_codeql_alerts
    reading a faked alert list."""
    monkeypatch.setattr(ds, "_codeql_api", lambda path, timeout=60: (alerts, None))
    record = {
        "date": "2031-03-10",
        "generated_at": "2031-03-10T19:50:00+00:00",
        "status": "x",
        "summary": "s",
        "checks": {
            **{n: {"status": "clean"} for n in _workflow_argv()[1].split(",")},
            "codeql_alerts": ds.check_codeql_alerts(),
        },
    }
    monkeypatch.setattr(ds, "run_sweep", lambda: record)
    monkeypatch.setattr(ds, "print_summary", lambda rec: None)
    monkeypatch.setattr(ds, "persist", lambda rec: "s3://synthetic/drift-log/latest.json")
    rc = ds.main(_workflow_argv())
    return rc, capsys.readouterr().out


def test_the_workflow_fails_on_codeql_alerts_and_the_budget_is_zero():
    argv = _workflow_argv()
    problems = []
    if "--fail-on" not in argv:
        problems.append(f"no --fail-on in {argv}")
    else:
        names = argv[argv.index("--fail-on") + 1].split(",")
        if "codeql_alerts" not in names:
            problems.append(f"--fail-on names {names}, codeql_alerts missing")
        if "raw_replication" not in names:
            problems.append(f"--fail-on names {names}, raw_replication (#6352) dropped")
    if ds.CODEQL_ALERT_BUDGET != 0:
        problems.append(f"CODEQL_ALERT_BUDGET is {ds.CODEQL_ALERT_BUDGET}; raising it is an owner decision")
    assert not problems, problems


def test_one_open_alert_fails_the_scheduled_run_and_zero_passes(monkeypatch, capsys):
    rc, out = _run(monkeypatch, capsys, [_ALERT])
    assert rc == 1, out
    assert "FAIL-ON: codeql_alerts: drift" in out, out
    # NEGATIVE CONTROL: the same argv over an empty alert list exits 0.
    rc, out = _run(monkeypatch, capsys, [])
    assert rc == 0, out
    assert "FAIL-ON" not in out, out


def test_an_unreadable_alert_list_fails_the_run_too(monkeypatch, capsys):
    """Fail-closed (#2578): a list the sweep cannot read cannot prove main is triaged."""
    monkeypatch.setattr(ds, "_codeql_api", lambda path, timeout=60: (None, {"classification": "scope", "detail": "synthetic 403"}))
    assert ds.check_codeql_alerts()["status"] == "drift"
    rc, out = _run(monkeypatch, capsys, None)
    assert rc == 1, out
    assert "FAIL-ON: codeql_alerts: drift" in out, out
