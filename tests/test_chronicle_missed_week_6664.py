"""tests/test_chronicle_missed_week_6664.py — a missed Chronicle week is recorded, visible, and never an installment (#6664).

Owner decisions 2026-12-13 (#6664 items 4 and 5):
  * "A legitimate hold should only explain the installment to which it applies." The delivery heartbeat's editorial
    hold now reads ONE row — the installment the latest scheduled Wednesday run writes — so an older held draft can no
    longer keep the heartbeat quiet over a week that was never written.
  * "Record missing weeks explicitly. Do not silently fabricate or retrospectively generate an installment." The
    generator records the week when the budget hard stop or a failure ends the run; the heartbeat records a week that
    has neither an installment nor a record once its generation window has closed. The record is
    ``MISSED#<week end>`` in the chronicle partition and carries no text.
  * "Approve moving the Chronicle from budget tier 2 to tier 3 ... If a hard stop blocks generation, record the missed
    installment." Tier 2 now writes the week; tier 3 writes nothing and records it.

Every DynamoDB read here goes through ``WireTable``, which applies DynamoDB's key-condition semantics (eq on pk,
begins_with / BETWEEN on sk, in both the string and the boto3 ``Key`` form) to a finite list of rows — so each reader's
REAL query decides what it sees. No AWS, no Bedrock, no network. Every instant is fixed (no live clock reaches an
asserted value, #4848). Fixtures are synthetic: no title or prose from a real installment.
"""

from __future__ import annotations

import importlib
import importlib.util
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "lambdas", ROOT / "lambdas" / "emails", ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from ai import budget_guard  # noqa: E402
from common import content_cadence  # noqa: E402
from common.pacific_time import PACIFIC  # noqa: E402
from emails import chronicle_heartbeat as hb  # noqa: E402

_REAL_ALLOW = budget_guard.allow  # captured before any fixture pins it open

cel = importlib.import_module("chronicle_email_sender_lambda")
PK = cel.CHRONICLE_PK


def _pt(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=PACIFIC)


# The Wednesday 08:10 PT cron of 2026-12-09 and the Thursday after it. The week ending Tuesday 2026-12-08 is the one
# the heartbeat asks about at both; the week ending 2026-12-01 is the one before it.
CRON = _pt(2026, 12, 9, 8, 10)
THURSDAY = _pt(2026, 12, 10, 9, 0)
THIS_WEEK, LAST_WEEK, TWO_WEEKS_AGO = "2026-12-08", "2026-12-01", "2026-11-24"


# ── the wire ─────────────────────────────────────────────────────────────────


class ConditionalCheckFailedException(Exception):
    pass


def _flatten(cond, out):
    expr = cond.get_expression()
    if expr["operator"] == "AND":
        for sub in expr["values"]:
            _flatten(sub, out)
        return out
    field = expr["values"][0].name
    out[field] = (expr["operator"], expr["values"][1:])
    return out


class WireTable:
    """DynamoDB key-condition semantics over a finite list of rows. Filters are not applied (the missed record carries
    no phase attribute, so the phase filter would pass it anyway); Limit, ScanIndexForward and conditional writes are."""

    def __init__(self, rows=()):
        self.rows = [dict(r) for r in rows]
        self.updates = []

    def _sk_ok(self, sk, op, vals):
        if op is None:
            return True
        if op == "begins_with":
            return sk.startswith(vals[0])
        if op == "BETWEEN":
            return vals[0] <= sk <= vals[1]
        if op == "=":
            return sk == vals[0]
        raise AssertionError(f"unmodelled sk operator {op}")

    def query(self, **kw):
        cond = kw["KeyConditionExpression"]
        if isinstance(cond, str):
            eav = kw.get("ExpressionAttributeValues") or {}
            pk = eav[re.search(r"pk\s*=\s*(:\w+)", cond).group(1)]
            between = re.search(r"sk\s+BETWEEN\s+(:\w+)\s+AND\s+(:\w+)", cond)
            begins = re.search(r"begins_with\(\s*sk\s*,\s*(:\w+)\s*\)", cond)
            if between:
                op, vals = "BETWEEN", [eav[between.group(1)], eav[between.group(2)]]
            elif begins:
                op, vals = "begins_with", [eav[begins.group(1)]]
            else:
                op, vals = None, []
        else:
            flat = _flatten(cond, {})
            pk = flat["pk"][1][0]
            op, vals = flat.get("sk", (None, []))
        items = sorted(
            (r for r in self.rows if r["pk"] == pk and self._sk_ok(r["sk"], op, vals)),
            key=lambda r: r["sk"],
            reverse=kw.get("ScanIndexForward") is False,
        )
        if kw.get("Limit"):
            items = items[: kw["Limit"]]
        return {"Items": [dict(i) for i in items]}

    def get_item(self, Key, **_kw):
        for r in self.rows:
            if r["pk"] == Key["pk"] and r["sk"] == Key["sk"]:
                return {"Item": dict(r)}
        return {}

    def put_item(self, Item, ConditionExpression=None, **_kw):
        if ConditionExpression and self.get_item({"pk": Item["pk"], "sk": Item["sk"]}):
            raise ConditionalCheckFailedException("ConditionalCheckFailedException")
        self.rows = [r for r in self.rows if (r["pk"], r["sk"]) != (Item["pk"], Item["sk"])] + [dict(Item)]
        return {}

    def update_item(self, Key, UpdateExpression, ConditionExpression=None, ExpressionAttributeValues=None, ExpressionAttributeNames=None):
        self.updates.append(Key)
        existing = self.get_item(Key).get("Item")
        if ConditionExpression == "attribute_not_exists(sk)" and existing:
            raise ConditionalCheckFailedException("ConditionalCheckFailedException")
        row = existing or {"pk": Key["pk"], "sk": Key["sk"]}
        names = ExpressionAttributeNames or {}
        for part in UpdateExpression.removeprefix("SET ").split(", "):
            name, ph = (x.strip() for x in part.split("="))
            row[names.get(name, name)] = ExpressionAttributeValues[ph]
        self.rows = [r for r in self.rows if (r["pk"], r["sk"]) != (Key["pk"], Key["sk"])] + [row]
        return {}

    def row(self, sk):
        return self.get_item({"pk": PK, "sk": sk}).get("Item")


def _week(week_end, status, n=1, **kw):
    """A chronicle installment row in the stored shape (synthetic content)."""
    return {"pk": PK, "sk": f"DATE#{week_end}", "date": week_end, "week_number": n, "status": status, "title": "T", **kw}


def _missed_row(week_end, reason=hb.GENERATION_FAILED):
    t = WireTable()
    assert hb.record_missed(t, PK, week_end, reason, detail="ai_error", detected_by="test", log=lambda *_: None) == "recorded"
    return t.row(f"MISSED#{week_end}")


# ── 1. the week the heartbeat asks about ─────────────────────────────────────


def test_the_heartbeat_asks_about_the_week_the_latest_wednesday_run_writes():
    assert hb.expected_week_end(_pt(2026, 12, 9, 7, 59)) == LAST_WEEK, "before 08:00 PT Wednesday the latest run was last week's"
    assert hb.expected_week_end(_pt(2026, 12, 9, 8, 0)) == THIS_WEEK
    assert hb.expected_week_end(CRON) == hb.expected_week_end(THURSDAY) == THIS_WEEK
    assert hb.expected_week_end(_pt(2026, 12, 16, 7, 0)) == THIS_WEEK, "through the next Tuesday it is still this week"


def test_the_expected_week_is_the_generators_own_window_end():
    """One definition: the gather's window and the heartbeat's key come from content_cadence.installment_window."""
    run_day = date(2026, 12, 9)
    first, last = content_cadence.installment_window(run_day)
    assert (first.isoformat(), last.isoformat()) == ("2026-12-02", THIS_WEEK)
    assert hb.expected_week_end(_pt(2026, 12, 9, 8, 0)) == last.isoformat()
    src = (ROOT / "lambdas" / "emails" / "chronicle_data.py").read_text(encoding="utf-8")
    assert "installment_window(today)" in src and "timedelta(days=7)).isoformat()  # 7 days back" not in src


def test_an_absent_row_is_not_generated_only_after_the_generation_window_closes():
    """At the 08:10 cron this week's run may still be writing (it takes 4-12 minutes); the due week is last week's."""
    assert hb.due_week_end(CRON) == LAST_WEEK
    assert hb.due_week_end(_pt(2026, 12, 9, 9, 5)) == THIS_WEEK
    assert hb.due_week_end(THURSDAY) == THIS_WEEK


# ── 2. the corrected editorial hold ──────────────────────────────────────────


def _sender(monkeypatch, rows, now, tier=0):
    """Run the REAL sender handler against a WireTable at a fixed instant. Returns (result, emitted, table)."""
    table = WireTable(rows)
    cw_mock = mock.MagicMock()
    monkeypatch.setenv("EXTERNAL_EMAILS_ENABLED", "true")
    monkeypatch.setattr(cel, "table", table)
    monkeypatch.setattr(cel, "cw", cw_mock)
    monkeypatch.setattr(cel, "pacific_now", lambda: now)
    monkeypatch.setattr(cel, "_get_confirmed_subscribers", lambda: [])
    monkeypatch.setattr(budget_guard, "current_tier", lambda: tier)
    monkeypatch.setitem(budget_guard._cache, "readable", True)
    result = cel.lambda_handler({}, None)
    emitted = [(md["MetricName"], md["Value"]) for _, kw in cw_mock.put_metric_data.call_args_list for md in kw["MetricData"]]
    return result, emitted, table


def test_a_missing_week_behind_an_older_held_draft_is_not_a_hold(monkeypatch):
    """THE #6664 finding: the newest row in 60 days used to decide, so last week's waiting draft kept the heartbeat
    quiet over a week that was never written. Now the missing week emits 0 and the heartbeat can page."""
    result, emitted, table = _sender(monkeypatch, [_week(LAST_WEEK, "draft", 13)], THURSDAY)
    assert result["skipped"] is True
    assert emitted == [("ChronicleSent", 0.0)]
    rec = table.row(f"MISSED#{THIS_WEEK}")
    assert rec and rec["reason"] == hb.NOT_GENERATED and rec["detected_by"] == "chronicle-email-sender"


def test_this_weeks_draft_is_this_weeks_hold(monkeypatch):
    result, emitted, table = _sender(
        monkeypatch, [_week(LAST_WEEK, "published", 13, delivered_at="x"), _week(THIS_WEEK, "draft", 14)], CRON
    )
    assert emitted == [("ChroniclePaused", 1.0)]
    assert not [r for r in table.rows if r["sk"].startswith("MISSED#")], "a held week is not a missed week"


@pytest.mark.parametrize(
    "status, extra",
    [("retired", {}), ("published", {"delivered_at": "x", "delivery_decision": "no-send"})],
    ids=["retired", "published-no-send"],
)
def test_retired_and_no_send_hold_only_their_own_week(monkeypatch, status, extra):
    _r, emitted, _t = _sender(monkeypatch, [_week(THIS_WEEK, status, 14, **extra)], THURSDAY)
    assert emitted == [("ChroniclePaused", 1.0)], "this week's own decision is a hold"
    _r, emitted, table = _sender(monkeypatch, [_week(LAST_WEEK, status, 13, **extra)], THURSDAY)
    assert emitted == [("ChronicleSent", 0.0)], "last week's decision does not explain this week"
    assert table.row(f"MISSED#{THIS_WEEK}")["reason"] == hb.NOT_GENERATED


def test_a_tombstoned_row_for_this_week_is_history_not_a_hold(monkeypatch):
    _r, emitted, _t = _sender(monkeypatch, [_week(THIS_WEEK, "draft", 1, tombstone=True)], THURSDAY)
    assert emitted == [("ChronicleSent", 0.0)]
    _r, emitted, _t = _sender(monkeypatch, [_week(THIS_WEEK, "draft", 1, phase="pilot")], THURSDAY)
    assert emitted == [("ChronicleSent", 0.0)]


def test_the_cron_never_calls_a_week_still_being_written_missed(monkeypatch):
    """08:10: this week's row is absent (the run may still be writing) — 0 is emitted, but only LAST week can be
    recorded, and last week has its installment, so nothing is recorded."""
    _r, emitted, table = _sender(monkeypatch, [_week(LAST_WEEK, "published", 13, delivered_at="x")], CRON)
    assert emitted == [("ChronicleSent", 0.0)]
    assert not [r for r in table.rows if r["sk"].startswith("MISSED#")]


def test_a_budget_hard_stop_week_is_not_sanctioned_and_is_recorded(monkeypatch):
    """Until #6664 a budget pause emitted ChroniclePaused=1 and kept the alarm OK. Now a hard-stop week pages."""
    _r, emitted, table = _sender(monkeypatch, [_week(LAST_WEEK, "draft", 13)], THURSDAY, tier=3)
    assert emitted == [("ChronicleSent", 0.0)]
    rec = table.row(f"MISSED#{THIS_WEEK}")
    assert rec["reason"] == hb.NOT_GENERATED and "hard stop" in rec["detail"]


def test_the_generators_record_stands(monkeypatch):
    """A week the generator already recorded keeps the generator's reason; the heartbeat never overwrites it."""
    prior = _missed_row(THIS_WEEK, hb.BUDGET_HARD_STOP)
    _r, emitted, table = _sender(monkeypatch, [prior], THURSDAY, tier=3)
    assert emitted == [("ChronicleSent", 0.0)]
    assert table.row(f"MISSED#{THIS_WEEK}") == prior


# ── 3. the record: once, never over an installment, never unproven ───────────


def test_the_record_is_idempotent_and_the_first_reason_stands():
    t = WireTable()
    log = lambda *_: None  # noqa: E731
    assert hb.record_missed(t, PK, THIS_WEEK, hb.BUDGET_HARD_STOP, detected_by="a", log=log) == "recorded"
    assert hb.record_missed(t, PK, THIS_WEEK, hb.NOT_GENERATED, detected_by="b", log=log) == "already_recorded"
    assert [r["reason"] for r in t.rows] == [hb.BUDGET_HARD_STOP]


def test_the_record_is_never_written_over_or_beside_an_installment():
    t = WireTable([_week(THIS_WEEK, "draft", 14)])
    assert hb.record_missed(t, PK, THIS_WEEK, hb.GENERATION_FAILED, detected_by="t", log=lambda *_: None) == "installment_exists"
    assert t.updates == [] and t.row(f"DATE#{THIS_WEEK}")["status"] == "draft"


def test_an_unreadable_installment_writes_nothing():
    t = WireTable()
    t.get_item = mock.MagicMock(side_effect=RuntimeError("ddb down"))
    assert hb.record_missed(t, PK, THIS_WEEK, hb.NOT_GENERATED, detected_by="t", log=lambda *_: None) == "unreadable"
    assert t.updates == []


def test_the_record_carries_the_week_the_reason_and_when_and_no_content():
    rec = _missed_row(THIS_WEEK)
    assert rec["sk"] == f"MISSED#{THIS_WEEK}" and rec["week_end"] == THIS_WEEK
    assert rec["reason"] == hb.GENERATION_FAILED and rec["detected_at"] and rec["status"] == "missed"
    assert set(rec) == {"pk", "sk", "record_type", "status", "week_end", "reason", "detail", "detected_at", "detected_by"}
    with pytest.raises(ValueError):
        hb.record_missed(WireTable(), PK, THIS_WEEK, "invented", detected_by="t")


# ── 4. invisible to every reader of installments ─────────────────────────────


def _partition_with_a_missed_week():
    """Two real weeks and one missed week between them — the shape a missed week leaves in the live partition."""
    rows = [_week(TWO_WEEKS_AGO, "published", 12), _week(THIS_WEEK, "published", 14), _missed_row(LAST_WEEK)]
    return WireTable(rows)


def test_the_public_api_never_serves_a_missed_record(monkeypatch):
    """/api/chapters reads the chronicle through site_api_common._query_source (BETWEEN DATE#genesis and DATE#today~)."""
    from web import site_api_common

    table = _partition_with_a_missed_week()
    monkeypatch.setattr(site_api_common, "table", table)
    rows = site_api_common._query_source("chronicle", "2026-01-01", "2026-12-31", include_pilot=True)
    assert [r["sk"] for r in rows] == [f"DATE#{TWO_WEEKS_AGO}", f"DATE#{THIS_WEEK}"]


def test_the_site_writer_and_subscriber_email_never_get_a_missed_record(monkeypatch):
    from content import site_writer

    table = _partition_with_a_missed_week()
    with mock.patch.object(site_writer, "pacific_today", return_value="2026-12-09"):
        head = site_writer._get_latest_chronicle_headline(table, "matthew")
    assert head is None or "MISSED" not in str(head)
    recent = site_writer._get_recent_chronicles(table, "matthew", count=5)
    assert all("MISSED" not in str(r) for r in recent)
    # the subscriber email reads only _get_this_weeks_installment: BETWEEN DATE#week_ago and DATE#today
    monkeypatch.setattr(cel, "table", table)
    monkeypatch.setattr(cel, "pacific_now", lambda: _pt(2026, 12, 9, 9, 0))
    got = cel._get_this_weeks_installment()
    assert got is not None and got["sk"] == f"DATE#{THIS_WEEK}"


def test_continuity_and_the_approve_sweep_never_read_a_missed_record():
    from content import story_pipeline
    from operational import chronicle_manifest_qa

    table = _partition_with_a_missed_week()
    sks = [r["sk"] for r in chronicle_manifest_qa._chronicle_rows(table, PK)]  # begins_with DATE# (the approve sweep's shape too)
    assert sks == [f"DATE#{TWO_WEEKS_AGO}", f"DATE#{THIS_WEEK}"]
    prior = story_pipeline._published_before(table, PK, "2026-12-15", 15)  # BETWEEN DATE# and DATE#<d>~
    assert len(prior) == 2 and all("MISSED" not in v for v in prior.values())


def test_the_one_whole_partition_reader_drops_a_missed_record():
    """web.ask_retrieval.coverage_gaps queries the partition with no sk condition; it keeps DATE# keys with
    status == published only (operational.recall_freshness_qa.published_installment_dates)."""
    from operational.recall_freshness_qa import published_installment_dates

    items = _partition_with_a_missed_week().query(KeyConditionExpression=__import__("boto3").dynamodb.conditions.Key("pk").eq(PK))["Items"]
    assert any(i["sk"].startswith("MISSED#") for i in items), "the whole-partition read does return it"
    assert published_installment_dates(items) == [TWO_WEEKS_AGO, THIS_WEEK]


def test_the_restart_verifier_and_the_boot_queue_do_not_take_it_for_an_installment():
    spec = importlib.util.spec_from_file_location("_rvs_6664", ROOT / "deploy" / "restart_verify_semantic.py")
    rvs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rvs)
    assert rvs.live_chronicle_keys([_missed_row(LAST_WEEK)]) == set()
    pf = _preflight()
    assert pf.chronicle_queue_lines([_missed_row(LAST_WEEK)], datetime(2026, 12, 13, tzinfo=timezone.utc)) == [
        "  chronicle   no draft awaiting approval"
    ]


def test_no_key_condition_in_the_code_can_reach_a_missed_key():
    """Sort-order proof for each shape the readers use: MISSED# sorts after every DATE# upper bound they pass."""
    key = hb.missed_key(LAST_WEEK)
    assert not key.startswith("DATE#")
    for upper in (f"DATE#{THIS_WEEK}", f"DATE#{THIS_WEEK}~", "DATE#9999-12-31~"):
        assert not ("DATE#" <= key <= upper), upper


# ── 5. the boot line names the week and why ──────────────────────────────────


def _preflight():
    spec = importlib.util.spec_from_file_location("_preflight_6664", ROOT / "scripts" / "hooks" / "session_preflight.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_session_preflight_prints_each_unwritten_missed_week_with_its_reason():
    pf = _preflight()
    missed = [_missed_row(LAST_WEEK, hb.BUDGET_HARD_STOP), _missed_row(TWO_WEEKS_AGO)]
    lines = pf.chronicle_missed_lines(missed, [_week(TWO_WEEKS_AGO, "draft", 12)])
    assert len(lines) == 1 and f"MISSED week ending {LAST_WEEK}" in lines[0] and hb.BUDGET_HARD_STOP in lines[0]
    assert pf.chronicle_missed_lines([dict(missed[0], tombstone=True)], []) == []


# ── 6. the generator: tier 3 writes nothing and records the week; failures record; drafts emit their hold ──

twb = importlib.import_module("test_wednesday_chronicle_behavior")
env = twb.env  # noqa: F811 — the generator suite's fakes (no AWS, no Bedrock, no mail)
frozen_clock = twb.frozen_clock
GEN_WEEK = twb.WEEK_END  # the frozen generator run is Wednesday 2026-08-05 08:00 PT, so its week ends 2026-08-04


@pytest.fixture
def gen(env, monkeypatch):
    from content import story_pipeline

    table = WireTable()
    monkeypatch.setattr(twb.m, "table", table)
    monkeypatch.setattr(story_pipeline, "live_week", lambda *a, **k: None)  # the legacy writer path; the desk has its own suite
    metrics = []
    env["lambda_client"].put_metric_data = lambda **kw: metrics.extend((md["MetricName"], md["Value"]) for md in kw["MetricData"])
    env["table6664"], env["metrics"] = table, metrics
    return env


def _at_tier(monkeypatch, tier):
    monkeypatch.setattr(budget_guard, "allow", _REAL_ALLOW)
    monkeypatch.setattr(budget_guard, "current_tier", lambda: tier)
    monkeypatch.setitem(budget_guard._cache, "readable", True)


def test_at_the_hard_stop_nothing_is_generated_and_the_week_is_recorded(gen, monkeypatch):
    _at_tier(monkeypatch, 3)
    resp = twb.m.lambda_handler({}, None)
    assert resp["statusCode"] == 200 and gen["calls"]["ai"] == [] and gen["ses"].sent == []
    assert not [r for r in gen["table6664"].rows if r["sk"].startswith("DATE#")], "no installment at the hard stop"
    rec = gen["table6664"].row(f"MISSED#{GEN_WEEK}")
    assert rec["reason"] == hb.BUDGET_HARD_STOP and rec["detected_by"] == "wednesday-chronicle"
    assert gen["metrics"] == [], "a hard-stop week emits no hold"


def test_at_tier_2_the_week_is_written_and_its_draft_is_this_weeks_hold(gen, monkeypatch):
    _at_tier(monkeypatch, 2)
    resp = twb.m.lambda_handler({}, None)
    assert resp["statusCode"] == 200 and len(gen["calls"]["ai"]) >= 1
    assert gen["table6664"].row(f"DATE#{GEN_WEEK}")["status"] == "draft"
    assert gen["table6664"].row(f"MISSED#{GEN_WEEK}") is None
    assert gen["metrics"] == [(hb.PAUSED_METRIC_NAME, 1.0)]
    assert hb.PAUSED_METRIC_NAME == cel.PAUSED_METRIC_NAME and hb.METRIC_NAMESPACE == cel.METRIC_NAMESPACE


@pytest.mark.parametrize(
    "breaks, detail",
    [
        (lambda e: e["state"].update(ai_error=RuntimeError("model down")), "ai_error"),
        (lambda e: e["monkeypatch"].setattr(twb.m, "gather_chronicle_data", lambda: None), "generation_error"),
        (lambda e: e["state"].update(ai='"T"\n\n[x]\n\nToo short.'), "safety_hold"),
    ],
    ids=["model-failure", "gather-failure", "withheld-by-check"],
)
def test_a_failed_run_records_the_week(gen, monkeypatch, breaks, detail):
    breaks(gen)
    twb.m.lambda_handler({}, None)
    rec = gen["table6664"].row(f"MISSED#{GEN_WEEK}")
    assert rec["reason"] == hb.GENERATION_FAILED and rec["detail"] == detail
    assert gen["metrics"] == []


def test_a_rehearsal_records_nothing(gen, monkeypatch):
    _at_tier(monkeypatch, 3)
    twb.m.lambda_handler({"dry_run": True}, None)
    assert gen["table6664"].updates == []


def test_a_failed_rerun_over_a_stored_draft_records_nothing(gen, monkeypatch):
    gen["table6664"].rows.append(_week(GEN_WEEK, "draft", 5))
    _at_tier(monkeypatch, 3)
    twb.m.lambda_handler({"force": True}, None)
    assert gen["table6664"].row(f"MISSED#{GEN_WEEK}") is None
