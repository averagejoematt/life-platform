"""tests/test_codeql_no_upload_6705.py — CodeQL as a self-contained gate on the private repo (#6705).

Owner ruling 2026-12-18: the repo went private, code scanning needs paid Code Security, keep
CodeQL and do not pay. Three pieces, each pinned here:

  1. `.github/workflows/codeql.yml` analyzes with `upload: never`, writes SARIF to a directory,
     and a step runs `scripts/codeql_sarif_gate.py` over that same directory. Weekly + dispatch
     only; no `security-events: write`.
  2. `scripts/codeql_sarif_gate.py` fails on any SARIF result whose (rule id, path) is not in the
     reviewed baseline, and on unreadable input; the baseline file itself is well-formed.
  3. `drift_sentinel.check_codeql_alerts`, on the live "Code scanning is not enabled" 403, grades
     the newest completed codeql.yml run on main: success within 8 days is clean, a failure or
     no recent run is drift, an unreadable run list is drift (never clean). Every other alerts-API
     answer keeps its old verdict.

Every API response is faked with the real wire shape and synthetic values; the clock is fixed
by the check's own `now=` argument. Nothing reaches GitHub or AWS.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _d in (os.path.join(_ROOT, "deploy"), os.path.join(_ROOT, "scripts")):
    if _d not in sys.path:
        sys.path.insert(0, _d)

import codeql_sarif_gate as gate  # noqa: E402
import drift_sentinel as ds  # noqa: E402

yaml = pytest.importorskip("yaml", reason="PyYAML parses the workflow document under test")

_WORKFLOW = os.path.join(_ROOT, ".github", "workflows", "codeql.yml")
_NOW = datetime(2031, 3, 10, 19, 50, tzinfo=timezone.utc)

# The live body read 2026-12-18, as `_gh_api_result` classifies it (gh prints the message + HTTP 403).
_NOT_ENABLED = {
    "classification": "scope",
    "detail": "gh: Code scanning is not enabled for this repository. Please enable code scanning in the repository settings. (HTTP 403)",
}


# ── 1. the workflow ──────────────────────────────────────────────────────────


def _workflow():
    with open(_WORKFLOW, encoding="utf-8") as f:
        doc = yaml.safe_load(f)
    return doc, (doc.get("on") or doc.get(True) or {})


def test_the_workflow_never_uploads_and_judges_its_own_sarif():
    doc, on = _workflow()
    problems = []
    if set(on) != {"schedule", "workflow_dispatch"}:
        problems.append(f"triggers are {sorted(on)}; want schedule + workflow_dispatch only (billable minutes, #6705)")
    for scope, perms in [("workflow", doc.get("permissions") or {})] + [
        (name, job.get("permissions") or {}) for name, job in (doc.get("jobs") or {}).items()
    ]:
        if "security-events" in perms:
            problems.append(f"{scope} still grants security-events: {perms['security-events']}")
    steps = doc["jobs"]["analyze"]["steps"]
    analyze = [s for s in steps if "codeql-action/analyze@" in str(s.get("uses", ""))]
    if len(analyze) != 1:
        problems.append(f"expected one analyze step, found {len(analyze)}")
    else:
        w = analyze[0].get("with") or {}
        if w.get("upload") != "never":
            problems.append(f"analyze upload={w.get('upload')!r}, want 'never'")
        if str(w.get("upload-database")).lower() != "false":
            problems.append(f"analyze upload-database={w.get('upload-database')!r}, want false")
        out_dir = w.get("output")
        if not out_dir:
            problems.append("analyze has no `output:` directory, so the SARIF lands somewhere the gate cannot name")
        gate_steps = [s for s in steps if "codeql_sarif_gate.py" in str(s.get("run", ""))]
        if len(gate_steps) != 1:
            problems.append(f"expected one SARIF gate step, found {len(gate_steps)}")
        else:
            run = gate_steps[0]["run"]
            if f"--sarif-dir {out_dir}" not in run:
                problems.append(f"gate step reads a different directory than analyze writes ({out_dir!r}): {run!r}")
            if steps.index(gate_steps[0]) < steps.index(analyze[0]):
                problems.append("the gate step runs before analyze")
            if gate_steps[0].get("continue-on-error"):
                problems.append("the gate step is continue-on-error, so a new finding cannot fail the run")
    assert not problems, problems


# ── 2. the SARIF gate + the baseline ─────────────────────────────────────────


def _sarif(tmp_path, results, name="python.sarif"):
    doc = {
        "version": "2.1.0",
        "runs": [
            {
                "tool": {"driver": {"name": "CodeQL"}},
                "results": [
                    {
                        "ruleId": rule,
                        "message": {"text": f"synthetic message for {rule}"},
                        "locations": [{"physicalLocation": {"artifactLocation": {"uri": path}, "region": {"startLine": line}}}],
                    }
                    for rule, path, line in results
                ],
            }
        ],
    }
    d = tmp_path / "sarif"
    d.mkdir(exist_ok=True)
    (d / name).write_text(json.dumps(doc))
    return str(d)


def _baseline(tmp_path, entries):
    p = tmp_path / "baseline.json"
    p.write_text(json.dumps({"accepted": entries}))
    return str(p)


_ENTRY = {"rule": "py/synthetic-rule", "path": "deploy/synthetic.py", "reason": "synthetic: not reachable from any input"}


def test_a_baselined_finding_passes_and_a_new_one_fails(tmp_path, capsys):
    base = _baseline(tmp_path, [_ENTRY])
    # The baselined pair passes even when its line moved: matching is on (rule, path).
    sarif = _sarif(tmp_path, [("py/synthetic-rule", "deploy/synthetic.py", 412)])
    assert gate.main(["--sarif-dir", sarif, "--baseline", base, "--language", "python"]) == 0
    # NEGATIVE CONTROL: one new pair alongside it fails the run and names the finding.
    sarif = _sarif(tmp_path, [("py/synthetic-rule", "deploy/synthetic.py", 412), ("py/other-rule", "deploy/synthetic.py", 3)])
    assert gate.main(["--sarif-dir", sarif, "--baseline", base, "--language", "python"]) == 1
    out = capsys.readouterr().out
    assert "NEW CodeQL finding py/other-rule @ deploy/synthetic.py:3" in out, out
    # The same rule in a DIFFERENT file is new too.
    sarif = _sarif(tmp_path, [("py/synthetic-rule", "deploy/elsewhere.py", 1)])
    assert gate.main(["--sarif-dir", sarif, "--baseline", base]) == 1


def test_unreadable_input_never_passes(tmp_path, capsys):
    base = _baseline(tmp_path, [_ENTRY])
    empty = tmp_path / "empty"
    empty.mkdir()
    assert gate.main(["--sarif-dir", str(empty), "--baseline", base]) == 1, "no SARIF file must not read as zero findings"
    sarif = _sarif(tmp_path, [])
    assert gate.main(["--sarif-dir", sarif, "--baseline", str(tmp_path / "missing.json")]) == 1
    no_reason = _baseline(tmp_path, [{"rule": "py/x", "path": "a.py", "reason": " "}])
    assert gate.main(["--sarif-dir", sarif, "--baseline", no_reason]) == 1, "an entry without a reason is an unreviewed dismissal"
    (tmp_path / "sarif" / "bad.sarif").write_text("{not json")
    assert gate.main(["--sarif-dir", sarif, "--baseline", base]) == 1


def test_a_stale_entry_is_a_notice_scoped_to_the_legs_language(tmp_path, capsys):
    js_entry = {"rule": "js/synthetic", "path": "site/a.js", "reason": "synthetic"}
    base = _baseline(tmp_path, [_ENTRY, js_entry])
    sarif = _sarif(tmp_path, [])
    assert gate.main(["--sarif-dir", sarif, "--baseline", base, "--language", "python"]) == 0
    out = capsys.readouterr().out
    assert "stale baseline entry" in out and "py/synthetic-rule" in out, out
    assert "js/synthetic" not in out, "the python leg cannot see JS results, so it must not call JS entries stale"


def test_the_committed_baseline_is_well_formed_and_names_real_files():
    """Every entry loads (rule, path, reason), and every path exists — an entry for a deleted
    file is dead weight that would silently accept a future file at the same path."""
    baseline = gate.load_baseline(gate.DEFAULT_ACCEPTED_FILE)
    missing = sorted(f"{r} @ {p}" for (r, p) in baseline if not os.path.isfile(os.path.join(_ROOT, p)))
    assert not missing, f"baseline entries whose file no longer exists: {missing}"
    bad_rule = sorted(r for (r, _p) in baseline if not r.startswith(("py/", "js/")))
    assert not bad_rule, f"baseline rule ids outside the two analyzed languages: {bad_rule}"


# ── 3. the sentinel leg ──────────────────────────────────────────────────────


def _run(conclusion, age_days, run_id=7001):
    created = (_NOW - timedelta(days=age_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "id": run_id,
        "status": "completed",
        "conclusion": conclusion,
        "event": "schedule",
        "head_branch": "main",
        "created_at": created,
        "html_url": f"https://github.com/synthetic/synthetic/actions/runs/{run_id}",
    }


def _wire(monkeypatch, runs=None, runs_err=None, alerts_err=_NOT_ENABLED):
    calls = []

    def fake(path, timeout=60):
        calls.append(path)
        if "code-scanning/alerts" in path:
            return (None, alerts_err) if alerts_err else ([], None)
        assert "actions/workflows/codeql.yml/runs" in path and "branch=main" in path and "status=completed" in path, path
        if runs_err:
            return None, runs_err
        return {"total_count": len(runs or []), "workflow_runs": runs or []}, None

    monkeypatch.setattr(ds, "_gh_api_result", fake)
    return calls


def test_not_enabled_reads_the_run_green_within_the_window(monkeypatch):
    _wire(monkeypatch, runs=[_run("success", 2.0)])
    res = ds.check_codeql_alerts(now=_NOW)
    assert res["status"] == "clean", res
    assert res["source"] == "workflow_run" and res["run"]["conclusion"] == "success"


def test_not_enabled_reds_on_failure_or_no_recent_run(monkeypatch):
    cases = [
        ("newest failed", [_run("failure", 1.0)], "run_failed"),
        ("newest cancelled", [_run("cancelled", 1.0)], "run_failed"),
        ("success but stale", [_run("success", 9.0)], "no_recent_run"),
        ("no completed run", [], "no_recent_run"),
        # The NEWEST run decides: an older success cannot mask a newer failure.
        ("older success, newer failure", [_run("success", 5.0, 1), _run("failure", 1.0, 2)], "run_failed"),
    ]
    wrong = []
    for label, runs, reason in cases:
        _wire(monkeypatch, runs=runs)
        res = ds.check_codeql_alerts(now=_NOW)
        if res["status"] != "drift" or res["reason"] != reason or not res.get("detail"):
            wrong.append((label, res))
    assert not wrong, wrong


def test_an_unreadable_run_list_is_never_clean(monkeypatch):
    _wire(monkeypatch, runs_err={"classification": "scope", "detail": "synthetic 403"})
    res = ds.check_codeql_alerts(now=_NOW)
    assert res["status"] == "drift" and res["reason"] == "unreadable" and res["source"] == "workflow_run", res
    # A body with no workflow_runs list is unreadable too, not "no runs".
    monkeypatch.setattr(ds, "_gh_api_result", lambda path, timeout=60: (None, _NOT_ENABLED) if "alerts" in path else ({}, None))
    assert ds.check_codeql_alerts(now=_NOW)["reason"] == "unreadable"


def test_other_alerts_api_failures_keep_the_old_verdict(monkeypatch):
    """Only the exact not-enabled answer switches source; a plain scope 403 stays the #2578 unreadable."""
    calls = _wire(monkeypatch, runs=[_run("success", 1.0)], alerts_err={"classification": "scope", "detail": "HTTP 403 synthetic"})
    res = ds.check_codeql_alerts(now=_NOW)
    assert res["status"] == "drift" and res["reason"] == "unreadable" and "source" not in res, res
    assert not any("actions/workflows" in c for c in calls), "the run list must not be read for an ordinary 403"


def test_the_summary_names_the_run_shape(monkeypatch):
    _wire(monkeypatch, runs=[_run("failure", 1.0)])
    cq = ds.check_codeql_alerts(now=_NOW)
    assert "CodeQL run on main failed" in ds._codeql_summary_label(cq)
    _wire(monkeypatch, runs=[])
    assert "no completed CodeQL run" in ds._codeql_summary_label(ds.check_codeql_alerts(now=_NOW))
