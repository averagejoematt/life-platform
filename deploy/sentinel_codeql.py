#!/usr/bin/env python3
"""deploy/sentinel_codeql.py — the drift sentinel's CodeQL verdict when code scanning is off (#6705).

Own module (same split shape as `sentinel_github.py` / `sentinel_cadence.py` — the module-size
ceiling #1665, `tests/test_module_size_guard.py`). `deploy/drift_sentinel.py::check_codeql_alerts`
still owns the leg and the alerts-API path; it calls in here only on the not-enabled answer.
Tests: `tests/test_codeql_no_upload_6705.py`, `tests/test_codeql_fail_on_6238.py`.
"""

from __future__ import annotations

from datetime import datetime, timezone

# #6705 (owner ruling 2026-12-18): the repo went private on 2026-12-17 and code scanning
# on a private repo needs paid GitHub Code Security, so the code-scanning alerts API answers 403
# "Code scanning is not enabled for this repository". The scan was kept, not switched off:
# the CodeQL workflow (codeql.yml) analyzes with `upload: never` and FAILS its own job on any
# SARIF result missing from the reviewed baseline (.github/codeql/baseline.json). So on that
# exact answer — and only on it — the verdict comes from that workflow's newest COMPLETED run
# on main instead: `success` no older than CODEQL_RUN_MAX_AGE_DAYS is clean; a failure (any
# non-success conclusion), or no completed run inside the window, is drift. A run list the
# sweep cannot read stays unreadable (drift, fail-closed as #2578), never clean. Any OTHER
# alerts-API failure keeps the #2578 unreadable verdict unchanged.
CODEQL_WORKFLOW_FILE = "codeql.yml"
# The workflow's cron is weekly (Saturdays); 8 days = one cadence plus a day of GitHub's
# documented scheduler lateness. Two missed Saturdays can never both read clean.
CODEQL_RUN_MAX_AGE_DAYS = 8
# Matched lower-cased against the classified error detail. The first is the live 403 body
# read 2026-12-18 on this repo; the second is GitHub's wording when Advanced Security is off.
CODEQL_NOT_ENABLED_MARKERS = (
    "code scanning is not enabled",
    "advanced security must be enabled",
)


def codeql_scanning_not_enabled(err):
    """True only for the exact not-enabled answer (a plain 403 is not it)."""
    detail = str((err or {}).get("detail") or "").lower()
    return any(m in detail for m in CODEQL_NOT_ENABLED_MARKERS)


def codeql_from_workflow_runs(api, now=None):
    """The #6705 verdict: the newest completed codeql.yml run on main, graded by age + conclusion.

    `api` is the classified GET (`sentinel_github._gh_api_result`'s `(data, errinfo)` contract)."""
    now = now or datetime.now(timezone.utc)
    path = f"repos/{{owner}}/{{repo}}/actions/workflows/{CODEQL_WORKFLOW_FILE}/runs?branch=main&status=completed&per_page=20"
    data, err = api(path)
    runs = (data or {}).get("workflow_runs") if isinstance(data, dict) else None
    if err or not isinstance(runs, list):
        detail = (err or {}).get("detail") or "actions runs API returned no `workflow_runs` list"
        return {
            "status": "drift",
            "reason": "unreadable",
            "source": "workflow_run",
            "open_count": None,
            "sample": [],
            "detail": (
                f"code scanning is off (private repo, #6705) and the {CODEQL_WORKFLOW_FILE} run list on main is "
                f"UNREADABLE — cannot prove the scan is green ({detail}). fix: the calling workflow needs `actions: read`"
            ),
        }
    dated = []
    for r in runs:
        try:
            dated.append((datetime.fromisoformat(str(r.get("created_at")).replace("Z", "+00:00")), r))
        except ValueError:
            continue
    base = {"source": "workflow_run", "open_count": None, "sample": [], "max_age_days": CODEQL_RUN_MAX_AGE_DAYS}
    if not dated:
        return {
            **base,
            "status": "drift",
            "reason": "no_recent_run",
            "detail": f"no completed {CODEQL_WORKFLOW_FILE} run on main — the weekly CodeQL scan has not run (#6705)",
        }
    created, newest = max(dated, key=lambda t: t[0])
    age_days = (now - created).total_seconds() / 86400
    conclusion = newest.get("conclusion")
    run = {
        "id": newest.get("id"),
        "conclusion": conclusion,
        "event": newest.get("event"),
        "created_at": newest.get("created_at"),
        "html_url": newest.get("html_url"),
        "age_days": round(age_days, 2),
    }
    if age_days > CODEQL_RUN_MAX_AGE_DAYS:
        return {
            **base,
            "status": "drift",
            "reason": "no_recent_run",
            "run": run,
            "detail": (
                f"newest completed {CODEQL_WORKFLOW_FILE} run on main is {age_days:.1f} days old "
                f"(window {CODEQL_RUN_MAX_AGE_DAYS}) — the weekly CodeQL scan stopped running (#6705)"
            ),
        }
    if conclusion != "success":
        return {
            **base,
            "status": "drift",
            "reason": "run_failed",
            "run": run,
            "detail": (
                f"newest {CODEQL_WORKFLOW_FILE} run on main concluded {conclusion!r} ({run['html_url']}) — a new CodeQL "
                "finding outside .github/codeql/baseline.json, or a broken scan; its log names each finding (#6705)"
            ),
        }
    return {**base, "status": "clean", "reason": "run_green", "run": run}


def codeql_summary_label(cq):
    """codeql_alerts has several drift shapes and a fixed label would lie about some (#2578, #6705)."""
    reason = cq.get("reason")
    if cq.get("source") == "workflow_run":
        return {
            "unreadable": "CodeQL run list UNREADABLE (fail-closed)",
            "no_recent_run": f"no completed CodeQL run on main in {CODEQL_RUN_MAX_AGE_DAYS} days",
            "run_failed": "CodeQL run on main failed (a finding outside the reviewed baseline, or a broken scan)",
        }.get(reason, f"CodeQL run verdict {reason}")
    if reason == "unreadable":
        return "CodeQL alert list UNREADABLE (fail-closed)"
    return f"{cq.get('open_count')} un-triaged open CodeQL alert(s)"
