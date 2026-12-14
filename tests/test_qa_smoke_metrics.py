"""tests/test_qa_smoke_metrics.py — #1445: qa-smoke emits fail/warn metrics
+ heartbeat alarm; the remediation agent ingests qa-smoke results.

Before this fix, qa_smoke_lambda.py only ever spoke by SENDING AN EMAIL, and
only on a real FAILURE. A green run and a dead Lambda produced identical
(zero) external signal — no metric, no heartbeat, nothing for the
remediation agent to see, and a warnings-only run was fully silent (no
email, no alarm, nothing in the digest).

Three tests here:
  1. `emf_summary_line()` is a pure function — call it directly and assert
     the EMF document shape (functional, not just AST).
  2. AST-check that `lambda_handler` calls it UNCONDITIONALLY (before the
     `if not fails:` branch that gates the direct failure email) — a
     regression here would silently reintroduce "only speaks on failure."
  3. AST-check monitoring_stack.py declares the three LifePlatform/QaSmoke
     alarms (heartbeat + failures + warnings, both routed digest — matching
     the dispatcher's own "the daily sweep already handles routine ... QA
     smoke" posture, ADR-050) that make qa-smoke results a queryable
     CloudWatch alarm the remediation agent's existing
     `describe_alarms(StateValue="ALARM")` sweep already ingests.

All three FAIL on the pre-#1445 tree.
"""

import ast
import inspect
import json
import os
import sys

# qa_smoke_lambda reads these at import time (conftest supplies fake AWS creds).
os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("EMAIL_RECIPIENT", "qa@example.com")
os.environ.setdefault("EMAIL_SENDER", "qa@example.com")

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lambdas"))

import qa_smoke_lambda as qa  # noqa: E402

MONITORING = os.path.join(os.path.dirname(__file__), "..", "cdk", "stacks", "monitoring_stack.py")


# ---------------------------------------------------------------------------
# 1. emf_summary_line() — functional
# ---------------------------------------------------------------------------


def test_emf_summary_line_is_valid_emf_and_always_reports_run_completed():
    assert hasattr(qa, "emf_summary_line"), "qa_smoke_lambda.emf_summary_line missing — #1445 metric emission not implemented"

    line = qa.emf_summary_line(passed=5, warned=2, failed=1, paused=3, timestamp_ms=1_700_000_000_000)
    doc = json.loads(line)  # must be pure JSON, one line — CloudWatch EMF requires this

    aws = doc["_aws"]
    assert aws["Timestamp"] == 1_700_000_000_000
    metric_def = aws["CloudWatchMetrics"][0]
    assert metric_def["Namespace"] == "LifePlatform/QaSmoke"
    metric_names = {m["Name"] for m in metric_def["Metrics"]}
    assert metric_names >= {"PassCount", "WarnCount", "FailCount", "PausedCount", "RunCompleted"}

    assert doc["PassCount"] == 5
    assert doc["WarnCount"] == 2
    assert doc["FailCount"] == 1
    assert doc["PausedCount"] == 3
    # RunCompleted is the heartbeat target: it must be 1 REGARDLESS of the
    # other counts, including on a run with zero of everything (e.g. every
    # check somehow paused) — its only job is proving the Lambda reached
    # this line at all.
    assert doc["RunCompleted"] == 1


def test_emf_summary_line_all_green_run_still_emits():
    """The AC's literal wording: 'on EVERY run, including green.' An
    all-pass, zero-fail, zero-warn run must still produce a valid metric
    document (not an early return / no-op)."""
    line = qa.emf_summary_line(passed=12, warned=0, failed=0, paused=1, timestamp_ms=1_700_000_000_000)
    doc = json.loads(line)
    assert doc["FailCount"] == 0
    assert doc["WarnCount"] == 0
    assert doc["RunCompleted"] == 1


# ---------------------------------------------------------------------------
# 2. lambda_handler calls emf_summary_line unconditionally
# ---------------------------------------------------------------------------


def test_lambda_handler_emits_emf_metric_before_the_fail_gate():
    """The pre-#1445 bug: qa-smoke only spoke on failure. Statically prove
    the EMF emission happens at the TOP LEVEL of the handler's try-block
    (not nested inside `if not fails:` or any other conditional) and BEFORE
    that gate — so it always runs regardless of outcome."""
    src = inspect.getsource(qa.lambda_handler)
    tree = ast.parse(src)
    func = tree.body[0]
    assert isinstance(func, ast.FunctionDef) and func.name == "lambda_handler"

    # lambda_handler's body is a single try/except; walk the try body's
    # direct statements only (top level of the try, no descending into any
    # nested `if`) looking for the emf_summary_line call and the `if not
    # fails:` gate, in source order.
    try_node = next(n for n in func.body if isinstance(n, ast.Try))

    emf_call_index = None
    fail_gate_index = None
    for i, stmt in enumerate(try_node.body):
        # Direct top-level `if` matching `if not fails:`
        if (
            fail_gate_index is None
            and isinstance(stmt, ast.If)
            and isinstance(stmt.test, ast.UnaryOp)
            and isinstance(stmt.test.op, ast.Not)
            and isinstance(stmt.test.operand, ast.Name)
            and stmt.test.operand.id == "fails"
        ):
            fail_gate_index = i
        # A top-level Expr statement whose call graph contains emf_summary_line
        if emf_call_index is None and isinstance(stmt, ast.Expr):
            for sub in ast.walk(stmt):
                if isinstance(sub, ast.Name) and sub.id == "emf_summary_line":
                    emf_call_index = i
                    break

    assert emf_call_index is not None, "lambda_handler never calls emf_summary_line() at the top level of its try-block (#1445)"
    assert fail_gate_index is not None, "lambda_handler's `if not fails:` gate not found — parser broke, investigate"
    assert emf_call_index < fail_gate_index, (
        "emf_summary_line() is called AFTER (or is nested inside) the `if not fails:` gate — "
        "it must run unconditionally, before any branch that could skip it (#1445)"
    )


def test_lambda_handler_logs_itemized_fails_and_warns_before_the_fail_gate():
    """#1610: the specific failing check must reach stdout (CloudWatch), not just
    the failure email. Statically prove the handler iterates `fails` AND `warns`
    at the top level of its try-block, printing each, BEFORE the `if not fails:`
    gate — so a latched FailCount alarm is diagnosable from logs even on a
    warnings-only run (which early-returns at that gate) and without inbox access."""
    src = inspect.getsource(qa.lambda_handler)
    tree = ast.parse(src)
    func = tree.body[0]
    try_node = next(n for n in func.body if isinstance(n, ast.Try))

    fail_gate_index = None
    fails_loop_index = None
    warns_loop_index = None
    for i, stmt in enumerate(try_node.body):
        if (
            fail_gate_index is None
            and isinstance(stmt, ast.If)
            and isinstance(stmt.test, ast.UnaryOp)
            and isinstance(stmt.test.op, ast.Not)
            and isinstance(stmt.test.operand, ast.Name)
            and stmt.test.operand.id == "fails"
        ):
            fail_gate_index = i
        # a top-level `for c in fails:` / `for c in warns:` whose body prints
        if isinstance(stmt, ast.For) and isinstance(stmt.iter, ast.Name):
            prints = any(isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id == "print" for sub in ast.walk(stmt))
            if prints and stmt.iter.id == "fails" and fails_loop_index is None:
                fails_loop_index = i
            if prints and stmt.iter.id == "warns" and warns_loop_index is None:
                warns_loop_index = i

    assert fails_loop_index is not None, "lambda_handler never prints each item of `fails` at the top level of its try-block (#1610)"
    assert warns_loop_index is not None, "lambda_handler never prints each item of `warns` at the top level of its try-block (#1610)"
    assert fail_gate_index is not None, "lambda_handler's `if not fails:` gate not found — parser broke, investigate"
    assert fails_loop_index < fail_gate_index and warns_loop_index < fail_gate_index, (
        "the itemized fail/warn logging is AFTER the `if not fails:` gate — it must run before it so "
        "a warnings-only run (which returns at that gate) still logs its warns (#1610)"
    )


# ---------------------------------------------------------------------------
# 3. monitoring_stack.py declares the three LifePlatform/QaSmoke alarms
# ---------------------------------------------------------------------------


def _tree(path):
    with open(path) as f:
        return ast.parse(f.read())


def _kw(call, name):
    for k in call.keywords:
        if k.arg == name:
            return k.value
    return None


def _walk_no_nested_func(body):
    for stmt in body:
        yield stmt
        for field in ("body", "orelse", "finalbody"):
            sub = getattr(stmt, field, None)
            if sub:
                yield from _walk_no_nested_func(sub)


def _monitoring_alarm_calls():
    """Returns {alarm_name: {"fn": "_alarm"|"_heartbeat_alarm", "namespace":..,
    "metric_name":.., "to_digest": bool}} for every direct helper call in
    MonitoringStack.__init__."""
    tree = _tree(MONITORING)
    init = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "__init__")

    out = {}
    for stmt in _walk_no_nested_func(init.body):
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            call = stmt.value
            fname = getattr(call.func, "id", None)
            if fname not in ("_alarm", "_heartbeat_alarm"):
                continue
            name_node = call.args[1] if len(call.args) >= 2 else _kw(call, "alarm_name")
            namespace_node = call.args[2] if len(call.args) >= 3 else _kw(call, "namespace")
            metric_node = call.args[3] if len(call.args) >= 4 else _kw(call, "metric_name")
            if not (
                isinstance(name_node, ast.Constant) and isinstance(namespace_node, ast.Constant) and isinstance(metric_node, ast.Constant)
            ):
                continue
            to_digest_node = _kw(call, "to_digest")
            to_digest = bool(to_digest_node.value) if isinstance(to_digest_node, ast.Constant) else (fname == "_heartbeat_alarm")
            out[name_node.value] = {
                "fn": fname,
                "namespace": namespace_node.value,
                "metric_name": metric_node.value,
                "to_digest": to_digest,
            }
    return out


def test_qa_smoke_heartbeat_alarm_declared():
    alarms = _monitoring_alarm_calls()
    assert "qa-smoke-heartbeat" in alarms, "qa-smoke-heartbeat alarm missing from monitoring_stack.py (#1445 AC2)"
    a = alarms["qa-smoke-heartbeat"]
    assert (
        a["fn"] == "_heartbeat_alarm"
    ), "qa-smoke-heartbeat must use the _heartbeat_alarm helper (absence=BREACHING, mirrors the REL-01 heartbeats)"
    assert a["namespace"] == "LifePlatform/QaSmoke"
    assert a["metric_name"] == "RunCompleted"


def test_qa_smoke_failures_and_warnings_alarms_declared():
    alarms = _monitoring_alarm_calls()

    assert "qa-smoke-failures" in alarms, "qa-smoke-failures alarm missing from monitoring_stack.py (#1445 AC1/AC3)"
    fails = alarms["qa-smoke-failures"]
    assert fails["namespace"] == "LifePlatform/QaSmoke"
    assert fails["metric_name"] == "FailCount"

    assert "qa-smoke-warnings" in alarms, "qa-smoke-warnings alarm missing — warnings-only runs must surface in the digest (#1445 AC4)"
    warns = alarms["qa-smoke-warnings"]
    assert warns["namespace"] == "LifePlatform/QaSmoke"
    assert warns["metric_name"] == "PersistentWarnCount"  # #5928: an id present 3 Pacific days running, not any warn
    # Digest, not urgent: matches the retired remediation dispatcher's (#6654)
    # philosophy that routine QA findings are the daily-sweep's job, and
    # means a warnings-only run appears in the digest, not a full alert.
    assert (
        warns["to_digest"] is True
    ), "qa-smoke-warnings must route to the digest topic, not urgent (#1445 AC4: 'not a full alert, but visible')"


# ---------------------------------------------------------------------------
# 4. #3501 — the CAUSE line: which check ids the run is red on, every run
# ---------------------------------------------------------------------------
#
# FailCount is a count, so `qa-smoke-failures` cannot transition when the CAUSE
# changes: it was lit 2026-09-03 on `cross_surface:weight` and from 09-04 on
# `reader_truth:frozen_artifacts` in ONE unbroken episode, under a citation that
# said "CURED and PROVEN LIVE" about a third, older cause. The identity of the
# failure has to leave the Lambda on every run, in a form a gate can read.


# The cause format's owner is qa_check (the module that defines the Check class the ids
# come from); qa_smoke_lambda re-exports only what it calls. Import the pure functions
# from their home rather than adding unused re-exports for a test's convenience.
from operational.qa_check import cause_fingerprint, cause_line, parse_cause_line  # noqa: E402


class _StubCheck:
    def __init__(self, name):
        self.name = name


def test_cause_line_carries_the_sorted_ids_and_a_stable_fingerprint():
    line = cause_line("fail", [_StubCheck("b:two"), _StubCheck("a:one")])
    kind, fingerprint, ids = parse_cause_line(line)
    assert (kind, ids) == ("fail", ["a:one", "b:two"])
    assert fingerprint == cause_fingerprint(["a:one", "b:two"]) != "none"
    # Order-independent: the same SET fingerprints identically however the run
    # accumulated it (fault-isolated steps do not run in a fixed order).
    assert cause_line("fail", [_StubCheck("a:one"), _StubCheck("b:two")]) == line


def test_a_clean_run_states_its_cleanliness_explicitly():
    """#1920's rule applied to the cause channel: 'no CAUSE line' and 'the log read
    failed' must never look the same to the reader."""
    line = cause_line("fail", [])
    assert parse_cause_line(line) == ("fail", "none", [])


def test_a_different_failing_set_fingerprints_differently():
    assert cause_fingerprint(["a:one"]) != cause_fingerprint(["b:two"])


def test_parse_rejects_a_line_that_is_not_ours():
    assert parse_cause_line("[QA] FAIL [content_truth] Reader Truth / x: y") is None
    assert parse_cause_line("[QA] CAUSE sideways abc123 a:b") is None, "an unknown kind must read as ABSENT, never as a clean set"
    assert parse_cause_line(None) is None


def test_lambda_handler_emits_both_cause_lines_before_the_fail_gate():
    """Same shape as the #1445 EMF proof above: statically prove BOTH cause lines are
    printed at the top level of the handler's try-block and BEFORE `if not fails:`, so
    a clean run emits them too. A cause channel that only speaks on failure is exactly
    the pre-#1445 defect, one layer in."""
    src = inspect.getsource(qa.lambda_handler)
    func = ast.parse(src).body[0]
    try_node = next(n for n in func.body if isinstance(n, ast.Try))

    kinds_seen = {}
    fail_gate_index = None
    for i, stmt in enumerate(try_node.body):
        if (
            fail_gate_index is None
            and isinstance(stmt, ast.If)
            and isinstance(stmt.test, ast.UnaryOp)
            and isinstance(stmt.test.op, ast.Not)
            and isinstance(stmt.test.operand, ast.Name)
            and stmt.test.operand.id == "fails"
        ):
            fail_gate_index = i
        if not isinstance(stmt, ast.Expr):
            continue
        for sub in ast.walk(stmt):
            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id == "cause_line":
                kind = sub.args[0].value if sub.args and isinstance(sub.args[0], ast.Constant) else None
                kinds_seen.setdefault(kind, i)

    assert set(kinds_seen) == {"fail", "warn"}, f"lambda_handler must emit a cause line for BOTH alarmed sides, saw {sorted(kinds_seen)}"
    assert fail_gate_index is not None, "lambda_handler's `if not fails:` gate not found — parser broke, investigate"
    for kind, index in kinds_seen.items():
        assert index < fail_gate_index, f"the {kind!r} cause line is emitted after the `if not fails:` gate — a clean run must emit it too"


def test_the_warn_cause_line_uses_the_alarmed_warns_not_every_warn():
    """The warn cause line names the ALARMED warns only (#1958; since #5928 the alarm fires on the subset of them that persist).
    A cause line built from every warn would name chronic ids no alarm watches."""
    src = inspect.getsource(qa.lambda_handler)
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "cause_line":
            if node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == "warn":
                assert isinstance(node.args[1], ast.Name) and node.args[1].id == "warns_alarmed", (
                    "the warn cause line must be built from `warns_alarmed` (qa_check.split_warns' alarmed side), "
                    "not from every warn — WarnCount excludes chronic warns (#1958)"
                )
                return
    raise AssertionError("no cause_line('warn', ...) call found in lambda_handler")


# ── #5928: persistence — the alarm fires on a warning that will not go away ─────────────────────────────────
def _run_days(days):
    """Replay day-by-day lists of runs (each run a list of ids) through the pure streak function."""
    from operational import qa_check as qc

    state, out = {}, []
    for n, runs in enumerate(days):
        today, yesterday = f"2026-11-{n + 2:02d}", f"2026-11-{n + 1:02d}"
        persistent = []
        for ids in runs:
            state, persistent = qc.advance_warn_streaks(state, today, yesterday, ids)
        out.append(persistent)
    return out


def test_a_warning_on_three_consecutive_days_is_persistent_and_a_visitor_is_not():
    # TRIGGERING CASE: the same id three days running fires on the third day and keeps firing.
    assert _run_days([[["reader_truth:verdict"]]] * 4) == [[], [], ["reader_truth:verdict"], ["reader_truth:verdict"]]
    # CLEAN CASE: one- and two-day visitors, and different ids on successive days, never fire.
    assert _run_days([[["a"]], [["a"]], [["b"]], [["c"], ["d"]], [[]]]) == [[], [], [], [], []]
    # A clean day breaks the streak: two days, a gap, two more is not three.
    assert _run_days([[["a"]], [["a"]], [[]], [["a"]], [["a"]]]) == [[], [], [], [], []]


def test_an_unconfirmed_high_reader_truth_finding_alarms_on_its_first_day():
    # SEVERITY: a high finding that failed its confirmation pass is a warning, and must not wait three days.
    assert _run_days([[["reader_truth:confirm"]], [[]], [["reader_truth:confirm", "a"]]]) == [
        ["reader_truth:confirm"],
        [],
        ["reader_truth:confirm"],
    ]
    # an ordinary reader-truth verdict warning (low or medium findings) still needs to persist
    assert _run_days([[["reader_truth:verdict"]], [["reader_truth:verdict"]]]) == [[], []]


def test_reruns_on_one_day_do_not_double_count_and_a_days_ids_are_the_union():
    # Six runs in a day (schedule plus post-deploy) are one day, however many of them saw the warning.
    assert _run_days([[["a"]] * 6, [["a"]] * 6]) == [[], []]
    # Seen by only one of a day's runs still counts for that day.
    assert _run_days([[["a"], []], [[], ["a"]], [["a"], []]]) == [[], [], ["a"]]


def test_a_missed_day_breaks_every_streak():
    from operational import qa_check as qc

    state, _ = qc.advance_warn_streaks({}, "2026-11-02", "2026-11-01", ["a"])
    state, _ = qc.advance_warn_streaks(state, "2026-11-03", "2026-11-02", ["a"])
    _, persistent = qc.advance_warn_streaks(state, "2026-11-05", "2026-11-04", ["a"])  # no run on the 4th
    assert persistent == []


def test_owner_engagement_warnings_are_counted_apart_and_never_persist_the_alarm():
    from operational import qa_check as qc

    class C:
        def __init__(self, name):
            self.name = name

    platform, engagement = qc.split_owner_engagement([C("morning_checkin:weekday_liveness"), C("reader_truth:verdict")])
    assert [c.name for c in platform] == ["reader_truth:verdict"] and [c.name for c in engagement] == ["morning_checkin:weekday_liveness"]
    doc = json.loads(
        qa.emf_summary_line(passed=1, warned=2, failed=0, paused=0, timestamp_ms=1, warned_persistent=1, warned_owner_engagement=1)
    )
    names = {m["Name"] for m in doc["_aws"]["CloudWatchMetrics"][0]["Metrics"]}
    assert {"PersistentWarnCount", "OwnerEngagementWarnCount", "WarnCount"} <= names
    assert (doc["PersistentWarnCount"], doc["OwnerEngagementWarnCount"], doc["WarnCount"]) == (1, 1, 2)
    # nothing in the monitoring stack alarms the engagement metric: it is a product condition, not an infrastructure one
    stack = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cdk", "stacks", "monitoring_stack.py")).read()
    assert '"OwnerEngagementWarnCount"' not in stack


def test_an_unreadable_streak_state_falls_back_to_every_warning_and_a_dry_run_writes_nothing():
    import datetime as dt

    class Broken:
        def get_item(self, **kw):
            raise RuntimeError("AccessDenied")

    class Store:
        def __init__(self):
            self.puts = 0

        def get_item(self, **kw):
            return {}

        def put_item(self, **kw):
            self.puts += 1

    from operational import qa_check as qc

    now = dt.datetime(2026, 11, 23, 10, 30)
    # FAILS CLOSED: persistence unknown -> the old any-warning trigger, never a quiet zero
    assert qc.store_warn_streaks(Broken(), "pk", now, ["b", "a"]) == ["a", "b"]
    store = Store()
    assert qc.store_warn_streaks(store, "pk", now, ["a"], persist=False) == [] and store.puts == 0
    assert qc.store_warn_streaks(store, "pk", now, ["a"], persist=True) == [] and store.puts == 1
