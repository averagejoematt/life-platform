"""tests/test_structured_cutover_6408.py — the structured prediction method's cut-over surfaces, shipped dark (#6408).

What is held here (everything still OFF: nothing is filed, nothing is public, until the runbook is executed):

  * the Monday round has a host (``coach-history-summarizer``, mode ``structured_round``), a door that stamps its
    outcome with counts only, and a schedule row that ships DISABLED;
  * the round's dead-man judges nothing while the committed switch is off, and reports a missing, failed, missed or
    filed round correctly once it is on;
  * the narrative-cadence dependents stand down for a retirement made on purpose (one constant, read by the producer
    and the consumers), and the evaluator stops emitting the GradableShare composition gauge after it;
  * the public read joins ``/api/calibration`` and labels ``/api/ledger_export`` ONLY while ``PUBLIC_LIVE`` is on —
    off, both responses are untouched; on, a sealed answer never reaches the block, the static build's data file, or
    a page;
  * the switches cannot be turned on half-way: ``ROUND_LIVE`` needs ``FIRST_ROUND_DAY``; ``PUBLIC_LIVE`` needs the
    rebuilt method 1 figures.

Every value is synthetic. Every date is fixed and passed in; nothing here reads the clock (#4848).
"""

from __future__ import annotations

import copy
import json
import os
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_REPO, "lambdas"))
sys.path.insert(0, os.path.join(_REPO, "scripts"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_structured_predictions_6408 as T  # noqa: E402 — the method's own synthetic store, replies and table
from coach import (  # noqa: E402
    narrative_cadence,
    structured_registry as REG,
    structured_resolver as RES,
    structured_round as RND,
    structured_round_door as DOOR,
)
from common import structured_prediction_policy as POL  # noqa: E402
from operational import public_brief_qa as QA  # noqa: E402
from web import site_api_structured as PUB  # noqa: E402

PT = ZoneInfo("America/Los_Angeles")
ROUND = T.ROUND  # a Monday


@pytest.fixture(autouse=True)
def _food_rule(monkeypatch):
    monkeypatch.setattr(RND, "nutrition_ready", lambda: True)
    monkeypatch.setattr(RES, "nutrition_ready", lambda: True)


class Check:
    def __init__(self, name, category, partition):
        self.name, self.verdict, self.msg = name, None, ""

    def ok(self, m):
        self.verdict, self.msg = "ok", m
        return self

    def warn(self, m):
        self.verdict, self.msg = "warn", m
        return self

    def fail(self, m):
        self.verdict, self.msg = "fail", m
        return self


# ── the host, the door and the schedule row ──────────────────────────────────────────────────────
def test_the_round_has_a_host_a_door_and_a_schedule_row_enabled_with_the_committed_switch():
    rows = json.load(open(os.path.join(_REPO, "config", "schedules.json"), encoding="utf-8"))["schedules"]
    row = rows["coach-history-summarizer#StructuredRound"]
    assert row["function"] == "coach-history-summarizer" and row["stack"] == "LifePlatformCompute"
    # the cut-over (owner 2026-11-30): the row is enabled in the same change that commits ROUND_LIVE and FIRST_ROUND_DAY
    assert row["enabled"] is POL.ROUND_LIVE is True and POL.FIRST_ROUND_DAY == "2026-12-07"
    assert row["expression"] == f"cron({QA.ROUND_DUE_MINUTE_PT} {QA.ROUND_DUE_HOUR_PT} ? * MON *)"  # the dead-man's due time IS the row's
    host = open(os.path.join(_REPO, "lambdas", "coach", "coach_history_summarizer.py"), encoding="utf-8").read()
    assert 'event.get("mode") == "structured_round"' in host and "structured_round_door.handle_event(table, event)" in host
    cdk = open(os.path.join(_REPO, "cdk", "stacks", "compute_stack.py"), encoding="utf-8").read()
    assert 'table_schedule("coach-history-summarizer#StructuredRound")' in cdk and 'schedule_input={"mode": "structured_round"}' in cdk
    grants = open(os.path.join(_REPO, "cdk", "stacks", "role_policies_compute.py"), encoding="utf-8").read()
    assert 'parameter/life-platform/structured-predictions"' in grants and POL.SWITCH_PARAM == "/life-platform/structured-predictions"
    assert RND.SWITCH_PARAM == POL.SWITCH_PARAM, "the literal the grant lockstep reads is the policy's switch"


def test_the_door_refuses_a_live_backfill_and_a_dry_run_returns_counts_only(monkeypatch):
    table = T.Table()
    assert DOOR.handle_event(table, {"today": ROUND}) == {"status": "refused", "reason": "today_override_requires_dry_run"}
    assert DOOR.handle_event(table, {"today": "next monday", "dry_run": True})["reason"] == "malformed_today"
    asked = RND.prepare(ROUND, T.readings)["asked"]
    run = lambda tbl, **kw: RND.run(tbl, invoke=T.Invoke(T._reply_from(asked)), readings=T.readings, **kw)  # noqa: E731
    dry = DOOR.handle_event(table, {"dry_run": True, "today": ROUND}, run=run)
    assert dry["status"] == "dry_run" and dry["asked"] == 19 and "round" not in dry and "answers" not in json.dumps(dry)
    assert [c for c in table.calls if c[0] == "put"] == []  # a dry run writes nothing: no round, no claim, no stamp


def test_the_door_stamps_every_live_outcome_but_the_committed_switch_off(monkeypatch):
    monkeypatch.setattr(POL, "ROUND_LIVE", False)  # the committed-off path, still a supported state
    table = T.Table()
    assert DOOR.handle_event(table, {}, today_fn=lambda: ROUND) == {"status": "off", "reason": "committed_switch_off"}
    assert table.calls == [], "committed off: no read, no write, nothing is due"
    live = T._live(monkeypatch)
    monkeypatch.setattr(POL, "FIRST_ROUND_DAY", ROUND)
    asked = RND.prepare(ROUND, T.readings)["asked"]
    run = lambda tbl, **kw: RND.run(tbl, invoke=T.Invoke(T._reply_from(asked)), readings=T.readings, **live, **kw)  # noqa: E731
    out = DOOR.handle_event(table, {}, today_fn=lambda: ROUND, run=run)
    assert out["status"] == "filed" and out["rows_written"] == 19
    stamp = table.items[(POL.PARTITION_PK, POL.run_sk(ROUND))]
    assert (stamp["status"], stamp["asked"], stamp["round_id"]) == ("filed", 19, ROUND)
    assert not {"answer", "answers", "questions", "evidence", "references"} & set(stamp), "a stamp holds counts only"
    assert POL.public_view(stamp, live=True) is None and not POL.is_round_sk(stamp["sk"])
    # the runtime switch off is stamped too: the dead-man then WARNs instead of reporting a run that never happened
    off = DOOR.handle_event(T.Table(), {}, today_fn=lambda: ROUND, run=lambda tbl, **kw: RND.run(tbl, switch=lambda: False, **kw))
    assert off == {"status": "off", "reason": "runtime_switch_off"}


def test_turning_the_switches_on_early_never_files_a_scored_round_before_the_first_round_day(monkeypatch):
    """Owner 2026-11-30: enabling must not create an early scored round. A live run dated before FIRST_ROUND_DAY (or
    with no first day committed) is refused before any read and writes nothing; the agreed Monday files."""
    live = T._live(monkeypatch)
    asked = RND.prepare(ROUND, T.readings)["asked"]
    calls = []

    def run(tbl, **kw):
        calls.append(kw["today"])
        return RND.run(tbl, invoke=T.Invoke(T._reply_from(asked)), readings=T.readings, **live, **kw)

    earlier = (datetime.strptime(ROUND, "%Y-%m-%d") - timedelta(days=7)).strftime("%Y-%m-%d")  # the Monday before
    for first in (None, ROUND):
        monkeypatch.setattr(POL, "FIRST_ROUND_DAY", first)
        table = T.Table()
        day = ROUND if first is None else earlier
        assert DOOR.handle_event(table, {}, today_fn=lambda d=day: d, run=run) == {
            "status": "refused",
            "reason": "before_first_round_day",
        }
        assert table.calls == [] and calls == [], "refused before any read: no round, no claim, no stamp"
    table = T.Table()
    assert DOOR.handle_event(table, {}, today_fn=lambda: ROUND, run=run)["status"] == "filed" and calls == [ROUND]
    # a dry run of an earlier Monday is unaffected (it never files)
    assert DOOR.handle_event(T.Table(), {"dry_run": True, "today": earlier}, run=run)["status"] != "refused"


# ── the dead-man ─────────────────────────────────────────────────────────────────────────────────
def _now(day: str, hh: int, mm: int = 0):
    return lambda: datetime.strptime(day, "%Y-%m-%d").replace(hour=hh, minute=mm, tzinfo=PT)


def _judge(table, now, **kw):
    return QA.check_round_liveness(table, Check, "content", now, **kw)[0]


def test_the_dead_man_judges_nothing_while_off_and_each_outcome_once_on(monkeypatch):
    monkeypatch.setattr(POL, "ROUND_LIVE", False)
    monkeypatch.setattr(POL, "FIRST_ROUND_DAY", None)
    assert _judge(T.Table(), _now(ROUND, 23)).verdict == "ok" and "off by commit" in _judge(T.Table(), _now(ROUND, 23)).msg
    on = {"live": True, "first_day": ROUND}
    assert QA.round_due_day(_now(ROUND, 10, 29)()) == T._day(ROUND, -7) and QA.round_due_day(_now(ROUND, 10, 30)()) == ROUND
    assert _judge(T.Table(), _now(ROUND, 10, 0), **on).verdict == "ok"  # before 09:30 + 60 min: the previous Monday, before the first
    assert _judge(T.Table(), _now(ROUND, 23), **on).verdict == "fail"  # due and no stamp: the run never happened
    for status, verdict in (
        ("off", "warn"),
        ("missed", "warn"),
        ("held", "warn"),
        ("not_filed", "fail"),
        ("error", "fail"),
        ("refused", "fail"),
    ):
        table = T.Table()
        DOOR.stamp(table, ROUND, {"status": status, "reason": "synthetic"})
        assert _judge(table, _now(ROUND, 23), **on).verdict == verdict, status
    table = T.Table()
    DOOR.stamp(table, ROUND, {"status": "filed", "round_id": ROUND})
    assert _judge(table, _now(ROUND, 23), **on).verdict == "fail", "a filed stamp with no round row behind it"
    table.items[(POL.PARTITION_PK, POL.round_sk(ROUND))] = {"pk": POL.PARTITION_PK, "sk": POL.round_sk(ROUND), "status": "filed"}
    assert _judge(table, _now(ROUND, 23), **on).verdict == "ok"
    assert _judge(table, _now(T._day(ROUND, 1), 9), **on).verdict == "ok", "the Tuesday after: still this Monday's round"
    assert _judge(table, _now(T._day(ROUND, 7), 11), **on).verdict == "fail", "the next Monday's round is missing"
    qa_smoke = open(os.path.join(_REPO, "lambdas", "operational", "qa_smoke_lambda.py"), encoding="utf-8").read()
    assert "public_brief_qa.check_round_liveness(table, Check, CONTENT_TRUTH, pt_now)" in qa_smoke


# ── the narrative-cadence dependents ─────────────────────────────────────────────────────────────
def test_a_narrative_retirement_is_one_constant_the_producer_and_the_dead_men_read(monkeypatch):
    assert narrative_cadence.RETIRED_ON is None, "the narratives run: only the retirement change sets this"
    monday, thursday = "2027-03-01", "2027-03-04"
    assert narrative_cadence.is_narrative_day(monday) and narrative_cadence.is_narrative_day(thursday)
    monkeypatch.setattr(narrative_cadence, "RETIRED_ON", "2027-03-02")
    assert narrative_cadence.is_narrative_day(monday) and not narrative_cadence.is_narrative_day(thursday)
    assert narrative_cadence.plan(thursday, [("a", 1)]) == ([], set()), "the brief's v2 loop runs no coach after retirement"
    from operational import ensemble_digest_qa as EQ

    monkeypatch.setattr(EQ, "EXPERIMENT_START_DATE", "2027-01-01")
    later = lambda: datetime(2027, 3, 20, 23, 0, tzinfo=PT)  # noqa: E731
    got = EQ.check_ensemble_digest_liveness(T.Table(), Check, "content", later)[0]
    assert got.verdict == "ok" and "retired on 2027-03-02" in got.msg, got.msg
    from coach import coach_prediction_evaluator as ev

    emitted = []
    monkeypatch.setattr(ev, "_read_last_decided_date", lambda: "2027-03-19")
    monkeypatch.setattr(ev, "_write_last_decided_date", lambda day: None)
    monkeypatch.setattr(ev, "_cw", type("CW", (), {"put_metric_data": lambda self, **k: emitted.append(k)})())
    ev.emit_grading_liveness({"structured_resolved": 1}, 2, "2027-03-20", ungradeable_count=6)
    names = {m["MetricName"] for m in emitted[-1]["MetricData"]}
    assert "GradableShare" not in names and "DaysSinceLastDecided" in names, "share stands down; grading-stalled keeps watching"
    monkeypatch.setattr(narrative_cadence, "RETIRED_ON", None)
    ev.emit_grading_liveness({}, 2, "2027-03-20", ungradeable_count=6)
    assert "GradableShare" in {m["MetricName"] for m in emitted[-1]["MetricData"]}, "while the narratives run: as before"


# ── the public read ──────────────────────────────────────────────────────────────────────────────
SENTINEL = 0.4343


def _resolved_record(monkeypatch, rounds=2):
    """``rounds`` synthetic weekly rounds filed through the real producer and resolved through the real resolver, three
    blinded answers carrying a sentinel. Returns the table."""
    live = T._live(monkeypatch)
    table = T.Table()
    for k in range(rounds):
        day = T._day(ROUND, 7 * k)
        series = {m: {T._day(d, 7 * k): v for d, v in s.items()} for m, s in T.SERIES.items()}
        read = lambda m, s, e, series=series: sorted((d, v) for d, v in series.get(m, {}).items() if s <= d <= e)  # noqa: E731
        asked = RND.prepare(day, read)["asked"]
        reply = T._reply_from(asked)
        for a in reply["answers"]:
            if a["id"] in T.BLINDED and "probability" in a:
                a["probability"] = SENTINEL
        assert RND.run(table, today=day, invoke=T.Invoke(reply), readings=read, **live)["status"] == "filed"
    after = {m: {**s, **{T._day(ROUND, i): s[T.SUNDAY] for i in range(1, 7 * rounds + 1)}} for m, s in T.SERIES.items()}
    read_after = lambda m, s, e: sorted((d, v) for d, v in after.get(m, {}).items() if s <= d <= e)  # noqa: E731
    RES.resolve_due(table, T._day(ROUND, 2), read_after, lambda *_a: True)  # day 1 of round 1 resolves; the rest stay open
    return table


def test_off_the_calibration_and_ledger_responses_are_untouched(monkeypatch):
    assert POL.PUBLIC_LIVE is False  # the method 1 figures may be committed ahead of the switch (owner decision 7, 2026-12-11)
    resp = {"statusCode": 200, "body": json.dumps({"_meta": {}, "platform": {}})}
    assert PUB.with_method_2(resp, object()) is resp, "off: the same object, never re-encoded"
    assert PUB.calibration_entry(object()) == {} and PUB.calibration_block(object()) == {"state": "off"}
    item = {"item_id": "x:1", "status": "pending"}
    assert PUB.ledger_label(dict(item)) == item


def test_on_the_block_counts_rounds_and_never_carries_a_sealed_answer(monkeypatch):
    table = _resolved_record(monkeypatch, rounds=2)
    monkeypatch.setattr(POL, "PUBLIC_LIVE", True)
    from web import narrative_publication as NPG

    door = NPG.PublicationTable(table) if hasattr(NPG, "PublicationTable") else table
    block = PUB.calibration_block(door)
    assert block["state"] == "ok" and block["since"] == ROUND and block["questions_per_round"] == 19
    assert block["rounds"] == {"filed": 2, "scored": 1, "missed": 0, "shakedown": 0, "needed_for_report": 12}
    recovery = next(g for g in block["groups"] if g["group"] == "recovery_daily")
    assert (recovery["resolved"], recovery["void"]) == (1, 0) and recovery["coverage_of"] == 1
    assert block["sealed_now"] == 6, "three blinded questions a round, two rounds, none resolved"
    assert all(f["evidence"] == "too_early" and "words" not in f for f in block["families"])
    assert [r["label"] for r in block["references"]][0] == "Recovery, each day" and block["method_1"] == PUB.method_1_block()
    text = json.dumps(block)
    assert str(SENTINEL) not in text, "a sealed answer reached the public block"
    for q in block["record"]["questions"]:
        if q.get("blinded") is True:
            assert not {"answer", "references", "commitment_nonce"} & set(q) and q["commitment"]["sha256"]
    # wired at the calibration delegate: the method 1 payload is untouched and method 2 sits beside it
    resp = {"statusCode": 200, "body": json.dumps({"_meta": {"a": 1}, "platform": {"n": 3}})}
    body = json.loads(PUB.with_method_2(resp, door)["body"])
    assert body["platform"] == {"n": 3} and body["method_2"]["state"] == "ok"
    assert PUB.ledger_label({"item_id": "x:1"})["method_version"] == "1"
    # the static build's data file re-checks the sealing: a leak fails the export
    import publish_snapshot_structured as SNAP

    doc = SNAP.live_structured(lambda _p: {"as_of": "2027-01-20", "method_2": block}, lambda _m: None)
    assert doc["source"] == ["/api/calibration"] and doc["rounds"]["filed"] == 2
    leak = copy.deepcopy(block)
    sealed = next(q for q in leak["record"]["questions"] if q.get("blinded") is True and q.get("status") == "open")
    sealed["answer"] = {"probability": SENTINEL}
    with pytest.raises(ValueError, match="carries its answer"):
        SNAP.validate({"source": [], "as_of": None, **leak})
    assert SNAP.live_structured(lambda _p: {"as_of": "x"}, lambda _m: None) is None, "no method_2 key: no file"


def test_from_twelve_scored_rounds_a_primary_family_gets_one_exploratory_sentence_and_nothing_stronger():
    result = {"skill": 0.12, "lo": -0.05, "hi": 0.25, "rounds": 12, "n": 84}
    words = PUB.exploratory_words("recovery_daily", "ewma_v1", result)
    assert words.startswith(
        "Exploratory. Recovery, each day: in 12 weekly rounds the forecaster's loss was 12% lower than the forecast engine's"
    )
    assert "(−25% to +5%, treating rounds as independent" in words and "not a test" in words
    for banned in ("better than", "worse than", "no difference", "equivalent", "significant"):
        assert banned not in words.replace("better, worse or the same", "")
    higher = PUB.exploratory_words("sleep_daily", "trailing_history", {**result, "skill": -0.08, "lo": -0.2, "hi": 0.04})
    assert "8% higher than the trailing history's" in higher


# ── the switches cannot be half-turned ───────────────────────────────────────────────────────────
def test_the_switches_need_their_companions():
    if POL.ROUND_LIVE:
        assert POL.FIRST_ROUND_DAY and datetime.strptime(POL.FIRST_ROUND_DAY, "%Y-%m-%d").weekday() == RND.ROUND_WEEKDAY
    else:
        assert POL.FIRST_ROUND_DAY is None
    if POL.PUBLIC_LIVE:
        assert PUB.method_1_block()["state"] == "ok", "the method 1 figures are rebuilt and committed with the public switch"
    assert not (POL.PUBLIC_LIVE and not POL.ROUND_LIVE), "nothing is published before the method files"


def test_registry_words_on_the_page_follow_the_registry():
    table = dict(PUB._reference_table(REG))
    assert table["Recovery, each day"][0] == "the platform's forecast engine"
    assert table["Weight, weekly change"] == ["last week's change repeats", "the last 8 weeks", "zero change"]
    assert len(table) == 5 and sum(1 for q in REG.QUESTIONS) == 19


def test_dark_snapshot_writes_no_structured_file(tmp_path):
    import publish_snapshot_structured as SNAP

    files: dict = {}
    (tmp_path / "structured.json").write_text("{}")
    SNAP.write(str(tmp_path), {}, files, json.dumps)
    assert not (tmp_path / "structured.json").exists() and files == {}
    assert SNAP.resolve("fixture", str(tmp_path), None, print, env={}) is None
    fixture = os.path.join(_REPO, "www", "content", "fixtures", "structured.json")
    doc = SNAP.validate(json.load(open(fixture, encoding="utf-8")))
    assert doc["sample"] is True, "the review fixture is synthetic and marked so"
    assert SNAP.resolve("fixture", os.path.dirname(fixture), None, print, env={"WEB_STRUCTURED": "1"})["state"] == "ok"
    assert (datetime(2027, 1, 4) + timedelta(days=0)).weekday() == 0
