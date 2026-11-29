"""tests/test_qa_smoke_skip_ai_6340.py — the qa-smoke prose judge is nightly, not per deploy (#6340).

Owner ruling 2026-11-29: ci-cd.yml's smoke step invoked `life-platform-qa-smoke` with `{}` after
every deploy, and `check_reader_truth()` called the Bedrock prose judge on every invocation —
which put back on the per-deploy path the judge #3251 had taken off it. The deploy-triggered
invoke now sends `{"skip_ai": true}`.

What is pinned:

  1. THE CHECK — with the flag, `reader_truth:verdict` is an explicit pause (not a pass, not a
     fail, not a warn), returned before the budget read and before any judge call, and BOTH
     deterministic reader-truth passes still ran over the fetched surfaces. Without the flag the
     judge is called exactly as before.
  2. THE HANDLER — the flag reaches the check only as a literal JSON `true`; every other step in
     the run list still runs; the pause is named in the response and counted by no alarm metric;
     the #1345 DR-drill flag still injects its failure when the two are combined.
  3. THE WIRING — both payloads the smoke step can send carry the flag, and nothing scheduled does.

Offline: no AWS, no Bedrock, no network (the surface fetch is stubbed; the handler runs dry-run).
"""

# clock-literal-ok: the pinned literals are fail counts and kwargs over sentinel checks; the handler's clock feeds only its run-time stamp, which no assertion reads.

import json
import os
import pathlib
import re
import sys

import pytest

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("EMAIL_RECIPIENT", "qa@example.com")
os.environ.setdefault("EMAIL_SENDER", "qa@example.com")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "lambdas"))

from ai import bedrock_client, budget_guard  # noqa: E402
from operational import (
    qa_check_reader_truth as rt,  # noqa: E402
    qa_smoke_lambda as qa,  # noqa: E402
    reader_truth_qa,  # noqa: E402
)
from operational.qa_check import CONTENT_TRUTH, Check  # noqa: E402

# ── 1. the check ───────────────────────────────────────────────────────────────

_SURFACES = [
    {"name": "Home", "path": "/", "prose": "A synthetic page.", "frozen": False},
    {"name": "API · vitals", "path": "/api/vitals", "prose": "{}", "frozen": False},
    {"name": "Prologue I", "path": "/journal/posts/week-01/", "prose": "A synthetic frozen page.", "frozen": True},
]


@pytest.fixture()
def judged(monkeypatch):
    """Stub the one network point and count every path that could reach Bedrock or the budget tier."""
    calls = {"assess_prose": 0, "invoke": 0, "allow": 0, "pause_metric": 0}

    def _count(key, result):
        def fn(*_a, **_k):
            calls[key] += 1
            return result

        return fn

    monkeypatch.setattr(rt, "_fetch_reader_truth_surfaces", lambda: ([dict(s) for s in _SURFACES], []))
    monkeypatch.setattr(reader_truth_qa, "assess_prose", _count("assess_prose", ([], [])))
    monkeypatch.setattr(bedrock_client, "invoke", _count("invoke", None))
    monkeypatch.setattr(budget_guard, "allow", _count("allow", True))
    monkeypatch.setattr(reader_truth_qa, "emit_budget_pause_metric", _count("pause_metric", None))
    return calls


def _by_name(checks):
    return {c.name: c for c in checks}


def test_the_skip_flag_pauses_the_judge_before_any_bedrock_call_and_the_deterministic_passes_still_run(judged):
    checks = _by_name(rt.check_reader_truth(skip_ai=True))

    assert judged == {"assess_prose": 0, "invoke": 0, "allow": 0, "pause_metric": 0}, f"the skip reached the AI path: {judged}"

    verdict = checks["reader_truth:verdict"]
    # A pause: rendered ⏸, in neither the fail bucket (passed is False) nor the warn bucket (passed is None).
    assert verdict.paused is True and verdict.passed is True
    assert verdict.message == rt.DEPLOY_SKIP_MESSAGE and "not a pass" in verdict.message and "#6340" in verdict.message

    # Both deterministic halves reported — they are not behind the flag.
    assert "reader_truth:plausibility" in checks and "reader_truth:frozen_artifacts" in checks
    assert not checks["reader_truth:plausibility"].paused and not checks["reader_truth:frozen_artifacts"].paused


def test_without_the_flag_the_judge_is_called(judged):
    checks = _by_name(rt.check_reader_truth())
    assert judged["assess_prose"] == 1 and judged["allow"] == 1, f"the unflagged (scheduled) path no longer runs the judge: {judged}"
    assert checks["reader_truth:verdict"].paused is False
    assert "reader_truth:plausibility" in checks and "reader_truth:frozen_artifacts" in checks


# ── 2. the handler ─────────────────────────────────────────────────────────────


@pytest.fixture()
def handler(monkeypatch):
    """The real lambda_handler over the real label set, every check a cheap sentinel (as #2307's harness)."""
    labels = [label for label, _fn in qa.check_steps()]
    seen = {"ran": [], "reader_truth_kwargs": []}

    def reader_truth(**kw):
        seen["reader_truth_kwargs"].append(kw)
        v = Check("reader_truth:verdict", "Reader Truth", CONTENT_TRUTH)
        return [v.pause(rt.DEPLOY_SKIP_MESSAGE) if kw.get("skip_ai") else v.ok("judged (stub)")]

    def fake_steps():
        steps = []
        for label in labels:
            if label == "reader_truth":
                steps.append((label, qa.check_reader_truth))
                continue

            def ok(_lab=label):
                seen["ran"].append(_lab)
                return [Check(f"stub:{_lab}", "Stub", CONTENT_TRUTH).ok("stub")]

            steps.append((label, ok))
        return steps

    monkeypatch.setattr(qa, "check_reader_truth", reader_truth)
    monkeypatch.setattr(qa, "check_steps", fake_steps)

    def run(event):
        seen["ran"].clear()
        seen["reader_truth_kwargs"].clear()
        result = qa.lambda_handler(dict(event, dry_run=True), None)
        assert result["statusCode"] == 200, f"handler did not complete: {result}"
        return json.loads(result["body"]), list(seen["ran"]), list(seen["reader_truth_kwargs"])

    run.deterministic_labels = [lab for lab in labels if lab != "reader_truth"]
    return run


def test_a_deploy_triggered_invoke_skips_only_the_judge(handler, capsys):
    body, ran, rt_kwargs = handler({"skip_ai": True})
    assert rt_kwargs == [{"skip_ai": True}]
    assert ran == handler.deterministic_labels, "a deterministic step did not run on a skip_ai invoke"
    assert "reader_truth:verdict" in body["paused"], "the skipped judge is not named in the response — it would read as a pass"
    out = capsys.readouterr().out
    assert f"[QA] PAUSE [{CONTENT_TRUTH}] Reader Truth / reader_truth:verdict: {rt.DEPLOY_SKIP_MESSAGE}" in out
    # Counted by no alarm metric: not a failure (qa-smoke-failures) and not a warn (the warnings alarm).
    assert body["failed"] == 0 and body["failed_deploy_health"] == 0 and body["failed_content_truth"] == 0


def test_a_scheduled_invoke_runs_the_judge(handler):
    for event in ({}, {"skip_ai": False}, {"skip_ai": "true"}):  # only a literal JSON true is the flag
        body, ran, rt_kwargs = handler(event)
        assert rt_kwargs == [{}], f"{event}: the judge was not called on its default path"
        assert ran == handler.deterministic_labels
        assert "reader_truth:verdict" not in body["paused"]


def test_the_dr_drill_flag_still_fails_the_run_when_combined_with_the_skip(handler):
    body, ran, rt_kwargs = handler({"skip_ai": True, "synthetic_fail": True})
    assert rt_kwargs == [{"skip_ai": True}] and ran == handler.deterministic_labels
    assert body["failed"] == 1 and body["failed_deploy_health"] == 1, "the #1345 drill no longer injects its deploy-health failure"


# ── 3. the wiring ──────────────────────────────────────────────────────────────


def test_both_smoke_payloads_carry_the_flag_and_nothing_scheduled_does():
    ci = (REPO / ".github" / "workflows" / "ci-cd.yml").read_text(encoding="utf-8")
    payloads = [json.loads(p) for p in re.findall(r"SMOKE_PAYLOAD='([^']*)'", ci)]
    assert payloads == [{"skip_ai": True}, {"skip_ai": True, "synthetic_fail": True}], payloads
    assert '--payload "$SMOKE_PAYLOAD"' in ci
    # The nightly is an EventBridge Scheduler target defined in CDK; it must never send the flag,
    # or the judge would be dark on every path while each run reported an honest-looking pause.
    stacks = REPO / "cdk" / "stacks"
    flagged = [p.name for p in sorted(stacks.glob("*.py")) if "skip_ai" in p.read_text(encoding="utf-8")]
    assert not flagged, f"{flagged}: a CDK stack sends skip_ai — the scheduled qa-smoke judge would never run"
