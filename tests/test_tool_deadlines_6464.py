"""tests/test_tool_deadlines_6464.py — per-tool deadlines, and the commit a deadline may never cut (#6464).

Live, 14 days to 2026-12-06 (`LifePlatform/MCP::ToolDuration`, each call joined to its action through the MCP log; the
read-only query is on the PR): `manage_hevy_routine commit` p90 24.8 s, `draft` p90 30.0 s with 5 timeouts, stage 2 p90
25.2 s — all against ONE 30 s cap — and stage 2's own 26 s write deadline left the critics' model step no time on 33 of
the 37 routines it ran on. A timeout returns and the Lambda freezes, so a commit cut after its Hevy write and before
`record_commit` leaves a routine in Hevy that nothing here knows about.

What is held here:
  1. every tool keeps 30 s except the heavy training calls, whose deadline stays under the client's 60 s;
  2. a commit that runs past 30 s but inside its own deadline completes AND records (through the real handler);
  3. the commit checks the deadline BEFORE its Hevy write and never again until the record is written; a commit
     that reaches its write too late sends nothing; one that passes its deadline mid-write is waited for, not cut;
  4. at the live stage-2 start time the critics' model step runs (it was not started on the old deadline);
  5. the two duration alarms watch the metric the handler emits, at 60% of each tool's deadline.

Clock-free where it can be: the end-to-end tests scale the deadlines down (DEFAULT 0.3 s, LONG 3 s) instead of
sleeping 30 s, and read the outcome (recorded or not), never a wall-clock budget.

Mutation controls (run on the lane, recorded on the PR): (M1) `deadline_secs` returns DEFAULT_SECS for every call ->
the past-30-s commit test reds (cut at the default); (M2) `give_up` returns None while writing (the handler cuts
mid-write) -> the mid-write test reds; (M3) move `begin_write` after `wc.create_routine` -> the ordering test reds;
(M4) restore `STAGE_2_WRITE_DEADLINE_SECS = 26.0` -> the model-step test reds.
"""

from __future__ import annotations

import ast
import concurrent.futures
import json
import os
import re
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("TABLE_NAME", "test-table")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

from mcp import (  # noqa: E402
    handler as mcp_handler,  # noqa: E402
    plan_call_scope,
    tool_deadlines,
)
from tests.hevy_identity_fakes import install_commit_env, install_hevy, install_store, stored_ir  # noqa: E402

_REPO = Path(__file__).resolve().parent.parent
_MCP_STACK = _REPO / "cdk" / "stacks" / "mcp_stack.py"
CLIENT_READ_TIMEOUT_SECS = 60.0  # botocore's default read timeout — mcp_bridge.py's Lambda client sets none (docs/RUNBOOK.md #2860)


# ── 1. who gets which deadline ─────────────────────────────────────────────────────────────────────────────────────────
def test_every_tool_but_the_heavy_training_calls_keeps_30s():
    long_calls = {
        ("plan_next_session", None),
        ("plan_next_session", "stage2"),
        ("manage_hevy_routine", "commit"),
        ("manage_hevy_routine", "draft"),
        ("manage_hevy_routine", "draft_custom"),
    }
    wrong = []
    for name in mcp_handler.TOOLS:
        if name in tool_deadlines.LONG_ACTIONS:
            continue
        for args in ({}, {"action": "commit"}):
            if tool_deadlines.deadline_secs(name, args) != 30.0:
                wrong.append((name, args))
    for action in ("get", "list", "dry_run", "archive", None):
        if tool_deadlines.deadline_secs("manage_hevy_routine", {"action": action}) != 30.0:
            wrong.append(("manage_hevy_routine", action))
    assert not wrong, f"tools moved off the 30 s default: {wrong}"
    assert mcp_handler.TOOL_TIMEOUT_SECS == 30.0
    for name, action in long_calls:
        args = {"routine_id": "r1"} if action == "stage2" else ({"action": action} if action else {})
        assert tool_deadlines.deadline_secs(name, args) == tool_deadlines.LONG_SECS, (name, action)


def test_the_long_deadline_stays_under_the_client_and_its_grace_inside_the_lambda():
    bridge = (_REPO / "mcp_bridge.py").read_text(encoding="utf-8")
    assert "read_timeout" not in bridge, "the bridge set its own read timeout — re-derive CLIENT_READ_TIMEOUT_SECS from it"
    assert tool_deadlines.LONG_SECS + 5 <= CLIENT_READ_TIMEOUT_SECS, "no room for a cold start and the response under 60 s"
    src = _MCP_STACK.read_text(encoding="utf-8")
    server = src[src.index('"McpServer"') :]
    lambda_timeout = int(re.search(r"timeout_seconds=(\d+)", server).group(1))
    assert tool_deadlines.LONG_SECS + tool_deadlines.WRITE_GRACE_SECS + 30 <= lambda_timeout


# ── 2/3. the commit, end to end over the Hevy + DynamoDB fakes ─────────────────────────────────────────────────────────
@pytest.fixture
def commit_env(monkeypatch):
    install_store(monkeypatch)
    hevy = install_hevy(monkeypatch)
    install_commit_env(monkeypatch)
    monkeypatch.setattr(mcp_handler, "_check_write_rate_limit", lambda name: None)
    monkeypatch.setattr(mcp_handler, "_audit_tool_call", lambda *a, **k: None)
    durations = []
    monkeypatch.setattr(mcp_handler, "_emit_tool_metric", lambda name, ms, success: durations.append((name, ms, success)))
    return hevy, durations


def _slow_writes(monkeypatch, hevy, secs):
    """Every Hevy POST/PUT takes `secs` — the throttled page walk + write, compressed."""
    real = hevy.urlopen

    def urlopen(req, timeout=30, max_attempts=None):
        if req.get_method() in ("POST", "PUT") and "/v1/routines" in req.full_url:
            time.sleep(secs)
        return real(req, timeout=timeout, max_attempts=max_attempts)

    from training import hevy_write_client as wc

    monkeypatch.setattr(wc, "urlopen_with_retry", urlopen)


def _call_commit(routine_id):
    out = mcp_handler.handle_tools_call({"name": "manage_hevy_routine", "arguments": {"action": "commit", "routine_id": routine_id}})
    return json.loads(out["content"][0]["text"]), bool(out.get("isError"))


def _hevy_writes(hevy):
    return [c for c in hevy.calls if c[0] in ("POST", "PUT") and c[1].startswith("/v1/routines")]


def test_a_commit_that_runs_past_the_default_but_inside_its_deadline_completes_and_records(commit_env, monkeypatch):
    """The 30 s / 50 s geometry at 1/100 scale: past the default, inside the commit's own deadline."""
    from training import routine_repo

    hevy, durations = commit_env
    monkeypatch.setattr(mcp_handler, "TOOL_TIMEOUT_SECS", 0.3)  # the one cap every tool shared before #6464, scaled
    monkeypatch.setattr(tool_deadlines, "DEFAULT_SECS", 0.3)
    monkeypatch.setattr(tool_deadlines, "LONG_SECS", 3.0)
    monkeypatch.setattr(tool_deadlines, "HEVY_COMMIT_RESERVE_SECS", 0.5)
    _slow_writes(monkeypatch, hevy, 0.6)
    stored_ir("r-day1", "2026-11-15")

    payload, is_error = _call_commit("r-day1")

    assert not is_error and payload["status"] == "committed", payload
    assert len(_hevy_writes(hevy)) == 1
    hevy_id = payload["hevy_routine_id"]
    assert routine_repo.lookup_hevy_id("r-day1") == hevy_id, "the commit landed in Hevy but was not recorded"
    assert routine_repo.get_current("r-day1").hevy_routine_id == hevy_id
    assert durations and durations[-1][0] == "manage_hevy_routine" and durations[-1][2] is True
    assert durations[-1][1] > 300, "the call ran past the default deadline, as the fixture intends"


def test_the_deadline_is_checked_before_the_hevy_write_and_never_between_write_and_record(commit_env, monkeypatch):
    from training import routine_identity

    hevy, _ = commit_env
    events = []
    real_begin, real_record = tool_deadlines.begin_write, routine_identity.record_commit
    real_remaining = tool_deadlines.remaining_secs

    def begin(what, reserve):
        events.append(("check", len(_hevy_writes(hevy))))
        return real_begin(what, reserve)

    def remaining():
        events.append(("check", len(_hevy_writes(hevy))))
        return real_remaining()

    def record(ir, status):
        events.append(("record", len(_hevy_writes(hevy))))
        return real_record(ir, status)

    monkeypatch.setattr(tool_deadlines, "begin_write", begin)
    monkeypatch.setattr(tool_deadlines, "remaining_secs", remaining)
    monkeypatch.setattr(routine_identity, "record_commit", record)
    stored_ir("r-day1", "2026-11-15")

    payload, is_error = _call_commit("r-day1")

    assert not is_error and payload["status"] == "committed", payload
    checks = [n for kind, n in events if kind == "check"]
    records = [n for kind, n in events if kind == "record"]
    assert checks == [0], f"the deadline must be checked exactly once, before any Hevy routine write: {events}"
    assert records == [1], f"the record follows the one write: {events}"


def test_a_commit_that_reaches_its_write_too_late_sends_nothing_and_says_so(commit_env):
    from training import routine_repo

    from mcp import tools_hevy_routine as t

    hevy, _ = commit_env
    stored_ir("r-day1", "2026-11-15")
    call = tool_deadlines.CallDeadline(tool_deadlines.HEVY_COMMIT_RESERVE_SECS - 1.0)  # less left than the write needs

    out = tool_deadlines.run_under(call, t.tool_manage_hevy_routine, {"action": "commit", "routine_id": "r-day1"})

    assert out.get("error_code") == "COMMIT_NOT_STARTED", out
    assert "Nothing was sent" in out["error"] and "Run it again" in out["error"]
    assert _hevy_writes(hevy) == [] and routine_repo.lookup_hevy_id("r-day1") is None
    assert call.writing is None


def test_a_commit_that_passes_its_deadline_mid_write_is_waited_for_not_cut(commit_env, monkeypatch):
    """The write starts inside the deadline and is still in flight at it: the handler waits (grace) and the commit
    lands AND is recorded — never a Hevy routine with no record of it."""
    from training import routine_repo

    hevy, _ = commit_env
    monkeypatch.setattr(mcp_handler, "TOOL_TIMEOUT_SECS", 0.2)  # the one cap every tool shared before #6464, scaled
    monkeypatch.setattr(tool_deadlines, "DEFAULT_SECS", 0.2)
    monkeypatch.setattr(tool_deadlines, "LONG_SECS", 0.6)
    monkeypatch.setattr(tool_deadlines, "HEVY_COMMIT_RESERVE_SECS", 0.05)
    monkeypatch.setattr(tool_deadlines, "WRITE_GRACE_SECS", 10.0)
    _slow_writes(monkeypatch, hevy, 1.0)
    stored_ir("r-day1", "2026-11-15")

    payload, is_error = _call_commit("r-day1")

    assert not is_error and payload["status"] == "committed", payload
    assert routine_repo.lookup_hevy_id("r-day1") == payload["hevy_routine_id"]


def test_a_call_with_no_write_begun_is_still_cut_at_its_deadline_and_cannot_start_one_after(monkeypatch):
    monkeypatch.setattr(mcp_handler, "_check_write_rate_limit", lambda name: None)
    monkeypatch.setattr(mcp_handler, "_audit_tool_call", lambda *a, **k: None)
    monkeypatch.setattr(mcp_handler, "_emit_tool_metric", lambda *a, **k: None)
    monkeypatch.setattr(tool_deadlines, "DEFAULT_SECS", 0.2)
    release, refused = threading.Event(), []

    def slow_read(args):
        release.wait(5)
        refused.append(tool_deadlines.begin_write("a late write", 0.0))
        return {"ok": True}

    monkeypatch.setitem(mcp_handler.TOOLS, "get_sources", dict(mcp_handler.TOOLS["get_sources"], fn=slow_read))
    out = mcp_handler.handle_tools_call({"name": "get_sources", "arguments": {}})
    assert out.get("isError") and json.loads(out["content"][0]["text"])["error_code"] == "QUERY_TOO_BROAD"
    release.set()
    for _ in range(100):
        if refused:
            break
        time.sleep(0.02)
    assert refused and refused[0] and refused[0].startswith("NOT STARTED"), "a write must not start after the handler gave up"


def test_give_up_and_begin_write_cannot_interleave():
    call = tool_deadlines.CallDeadline(10.0)
    assert call.begin_write("w", 1.0) is None and call.writing == "w"
    assert call.give_up() == "w" and call.abandoned is False, "a call mid-write is not abandoned"
    late = tool_deadlines.CallDeadline(10.0)
    assert late.give_up() is None and late.abandoned is True
    assert late.begin_write("w", 0.0).startswith("NOT STARTED")
    assert tool_deadlines.begin_write("outside a handler call", 1e9) is None and tool_deadlines.remaining_secs() is None


def test_the_handler_wait_is_bounded_by_the_grace(monkeypatch):
    """A write that never returns is not waited on forever: past deadline + grace the call is cut after all."""
    call = tool_deadlines.CallDeadline(0.05)
    monkeypatch.setattr(tool_deadlines, "WRITE_GRACE_SECS", 0.1)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    gate = threading.Event()

    def stuck(_):
        tool_deadlines.begin_write("stuck", 0.0)
        gate.wait(5)

    fut = pool.submit(tool_deadlines.run_under, call, stuck, {})
    with pytest.raises(concurrent.futures.TimeoutError):
        mcp_handler._await_tool(fut, call, "stuck")
    gate.set()
    pool.shutdown(wait=True)


# ── 4. stage 2's model step gets its time ──────────────────────────────────────────────────────────────────────────────
def test_at_the_live_stage_2_start_the_critics_model_step_runs():
    """Stage 2 reached its model step ~21-23 s into the call live (stage-2 p50 23.8 s with the step skipped). On the old
    26 s write deadline that left 26 - 2 - 22 = 2 s, under MODEL_MIN_SECS: not started. It must now run, with a wait a
    Haiku reply fits (Bedrock p90 5.9 s over 14 days, all callers)."""
    import test_stage2_verdict_before_narration_5781 as s5781

    waits = []
    real = plan_call_scope.model_budget_secs

    def budget():
        waits.append(real())
        return waits[-1]

    from unittest.mock import patch

    with patch.object(plan_call_scope, "model_budget_secs", budget):
        ir, crit, stored, thread = s5781._stage2([22.0], s5781.base._approving)
    assert crit["verdict_state"] == "landed" and crit["model_ran"] is True, crit.get("model_step")
    assert waits and waits[0] >= 15.0, waits
    assert len(stored) == 2 and thread == [ir]


# ── 5. the alarms ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _alarm_ms_literal():
    tree = ast.parse(_MCP_STACK.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "TOOL_DURATION_ALARM_MS" for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError("TOOL_DURATION_ALARM_MS not found in cdk/stacks/mcp_stack.py")


def test_each_long_tool_has_a_p90_alarm_at_60pct_of_its_own_deadline(capsys):
    literal = _alarm_ms_literal()
    expected = {t: round(tool_deadlines.ALARM_FRACTION * tool_deadlines.LONG_SECS * 1000) for t in tool_deadlines.long_tools()}
    assert literal == expected
    tree = ast.parse(_MCP_STACK.read_text(encoding="utf-8"))
    alarmed = {}  # tool -> alarm_name, from each `cloudwatch.Alarm(..., alarm_name=<literal>, **_tool_duration_alarm_props(<tool>))`
    for call in ast.walk(tree):
        if not (isinstance(call, ast.Call) and getattr(call.func, "attr", None) == "Alarm"):
            continue
        spread = [k.value for k in call.keywords if k.arg is None]
        if spread and isinstance(spread[0], ast.Call) and getattr(spread[0].func, "id", None) == "_tool_duration_alarm_props":
            name = next(k.value.value for k in call.keywords if k.arg == "alarm_name")
            alarmed[spread[0].args[0].value] = name
    assert set(alarmed) == set(expected), f"the alarmed tools drifted from the deadlines: {alarmed}"
    props = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_tool_duration_alarm_props")
    block = ast.get_source_segment(_MCP_STACK.read_text(encoding="utf-8"), props)
    for needle in ('metric_name="ToolDuration"', 'dimensions_map={"ToolName": tool}', 'statistic="p90"', '"threshold": threshold_ms'):
        assert needle in block, needle
    # the wire: the handler's EMF line carries that namespace / metric / dimension
    mcp_handler._emit_tool_metric("plan_next_session", 1234.5, success=True)
    line = json.loads([ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("{")][-1])
    cw = line["_aws"]["CloudWatchMetrics"][0]
    assert cw["Namespace"] == "LifePlatform/MCP" and cw["Dimensions"] == [["ToolName"]]
    assert "ToolDuration" in {m["Name"] for m in cw["Metrics"]} and line["ToolName"] == "plan_next_session"
    namespace = re.search(r'namespace="([^"]+)"', block).group(1)
    assert namespace == cw["Namespace"]
