"""tests/test_narrative_pause_restore_60d.py — sixty synthetic days: normal, paused, restored (#6748).

The real producer stage (`daily_brief_lambda._run_ai_coach_pipeline`), the real Sunday and dispute handlers, the real
`coach_prediction_evaluator.lambda_handler` (its own fetch, record, grading and tally) and the real digest dead-man run
once a day for sixty days against one in-memory table, the evaluator hours before the brief as scheduled. Only the parameter moves:
days 1-15 normal, 16-45 paused, 46-60 restored. The walk is repeated for every way the narratives can be paused, for the
weekly mode, and for a pause that ends by its own expiry.

Held for each: no narrative call inside the pause while the short daily pieces run on all sixty days; the first narrative
after it is dated its own day, with all seven coaches, and nothing is ever dated inside the pause; no catch-up run; every
row that existed before the pause is byte-identical at the end of it; no ask closes or ages, and one that was at its
limit when the pause began outlives the restore until its coach has written.

No AWS, no model, no live clock: the calls are mocks that write the row the state updater would, and the reader's clock is
set for each day. The sixty days start on a Monday. They end on a Thursday.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "lambdas", ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from coach import commitment_grading as cg, narrative_cadence as nc, narrative_pause_record as npr  # noqa: E402
from narrative_mode_fakes import DayTable, Profile, document  # noqa: E402
from test_narrative_stop_6395 import NARRATIVE_ASK, _narrative  # noqa: E402

FIRST = dt.date(2026, 3, 2)
DAYS = [(FIRST + dt.timedelta(days=i)).isoformat() for i in range(60)]
PAUSE, RESTORE = DAYS[15], DAYS[45]  # Tuesday 2026-03-17 and Thursday 2026-04-16
COACHES = ("sleep", "nutrition", "mind", "physical", "glucose", "labs", "explorer")
WEEKDAYS = {"full": (0, 3), "weekly": (0,), "consolidated": (), "on_demand": (), "off": ()}


def _restored():
    return {RESTORE: document("full", since=RESTORE, prev="off")}


SCENARIOS = {
    "consolidated": {PAUSE: document("consolidated", since=PAUSE), RESTORE: document("full", since=RESTORE, prev="consolidated")},
    "on_demand": {PAUSE: document("on_demand", since=PAUSE), RESTORE: document("full", since=RESTORE, prev="on_demand")},
    "off": {PAUSE: document("off", since=PAUSE), **_restored()},
    "scheduled_switch": {PAUSE: document("full", since=PAUSE, scheduled_ai_except_extractors="off"), **_restored()},
    "scheduled_switch_keeping_the_chronicle": {
        PAUSE: document("full", since=PAUSE, scheduled_ai_except_extractors="off", exceptions=["chronicle"]),
        **_restored(),
    },
    "all_ai_switch": {PAUSE: document("full", since=PAUSE, all_ai="off"), **_restored()},
    # Nobody restores anything: the document carries its own end, midnight Pacific at the start of the restore day.
    "expiry": {PAUSE: document("off", since=PAUSE, until=f"{RESTORE}T07:00:00Z", revert={"profile": "FULL"})},
    # The parameter is deleted instead of edited back.
    "deleted": {PAUSE: document("off", since=PAUSE), RESTORE: None},
}


class Walk:
    """One walk: the day, the table, and everything that was asked of a model."""

    def __init__(self, monkeypatch, changes):
        import daily_brief_lambda as brief
        from ai import budget_guard
        from coach import (
            coach_history_summarizer as summarizer,
            coach_prediction_evaluator as evaluator,
            dispute_docket,
            inter_coach_dialogue_lambda as dialogue,
            lead_daily_read,
        )
        from operational import ensemble_digest_qa

        self.brief, self.summarizer, self.dialogue, self.evaluator = brief, summarizer, dialogue, evaluator
        self.changes, self.profile, self.day = changes, Profile(monkeypatch), DAYS[0]
        self.narratives: list = []  # (day, coach) per long narrative generated
        self.sundays: list = []
        self.disputes: list = []
        self.monitor: dict = {}
        self.fan_out: list = []
        seed = [
            {"pk": "COACH#sleep_coach", "sk": "COMMITMENT#c1", "created_date": DAYS[10], "window_days": 7, "status": "pending"},
            {"pk": "COACH#sleep_coach", "sk": "COMMITMENT#c2", "created_date": DAYS[1], "window_days": 7, "status": "pending"},
            {"pk": "COACH#sleep_coach", "sk": "COMPRESSED#latest", "summary": "synthetic state", "phase": "experiment"},
            {"pk": "COACH#sleep_coach", "sk": "STANCE#latest", "stance": "synthetic stance", "phase": "experiment"},
            {"pk": "COACH#sleep_coach", "sk": "PERSONALITY#v1", "voice": "synthetic voice"},
        ]
        self.table = DayTable([{**r, "text": NARRATIVE_ASK} if "COMMITMENT#" in r["sk"] else r for r in seed])

        for coach in COACHES:
            monkeypatch.setattr(brief.ai_calls, f"call_{coach}_coach_v2", lambda _d, _p, coach=coach: self._write(coach))
        self.short = {n: MagicMock(return_value="short") for n in ("call_board_of_directors", "call_journal_coach")}
        self.short["call_training_nutrition_coach"] = MagicMock(return_value={"training": "t", "nutrition": "n"})
        self.short["call_tldr_and_guidance"] = MagicMock(return_value={"tldr": "t", "guidance": []})
        for name, mock in self.short.items():
            monkeypatch.setattr(brief.ai_calls, name, mock)
        monkeypatch.setattr(brief.ai_calls, "daily_brief_shared_system", MagicMock(return_value="shared"))
        boto = MagicMock()
        boto.client.return_value.invoke.side_effect = self._invoke
        monkeypatch.setattr(brief, "boto3", boto)
        monkeypatch.setattr(brief, "table", self.table)
        monkeypatch.setattr(brief, "_daily_brief_ai_allowed", lambda: True)
        monkeypatch.setattr(lead_daily_read, "run", lambda *_a, **_k: "stubbed")
        for module in (brief, summarizer, dialogue, evaluator):
            monkeypatch.setattr(module, "pacific_today", lambda: self.day)
        monkeypatch.setattr(budget_guard, "current_tier", lambda: 0)
        monkeypatch.setattr(summarizer, "table", self.table)
        monkeypatch.setattr(summarizer, "_presence_signal", lambda: self.sundays.append(self.day))
        monkeypatch.setattr(summarizer, "_absent_coaches", lambda *_a, **_k: {})
        monkeypatch.setattr(dialogue, "table", self.table)
        monkeypatch.setattr(evaluator, "table", self.table)
        monkeypatch.setattr(dispute_docket, "table", self.table)
        monkeypatch.setattr(evaluator, "_cw", MagicMock())
        monkeypatch.setattr(evaluator, "_lambda_client", MagicMock())
        monkeypatch.setattr(dialogue, "load_influence_weights", lambda: self.disputes.append(self.day) or {})
        monkeypatch.setattr(ensemble_digest_qa, "EXPERIMENT_START_DATE", DAYS[0])

    def _write(self, coach):
        self.narratives.append((self.day, coach))
        self.table.put_item(_narrative(f"{coach}_coach", self.day))
        return f"{coach} narrative"

    def _invoke(self, FunctionName, Payload, **_kw):
        if FunctionName == "coach-ensemble-digest":
            cycle = json.loads(Payload)["cycle_date"]
            self.fan_out.append((self.day, cycle))
            self.table.put_item({"pk": "ENSEMBLE#digest", "sk": f"CYCLE#{cycle}"})

    def run(self):
        for self.day in DAYS:
            self.profile.set_day(self.day)
            if self.day in self.changes:
                self.profile.write(self.changes[self.day])
            if self.day == PAUSE:
                self.before = copy.deepcopy(self.table.store)
            if self.day == RESTORE:
                self.after = copy.deepcopy(self.table.store)
            self._one_day()
        return self

    def _one_day(self):
        from operational import ensemble_digest_qa as edq
        from operational.qa_check import CONTENT_TRUTH, Check

        assert self.evaluator.lambda_handler({}, None)["statusCode"] == 200
        self.brief._run_ai_coach_pipeline(
            data={"date": self.day, "journal_entries": [{"raw_text": "synthetic"}]},
            profile={"goal_weight_lbs": 185},
            day_grade_score=79,
            grade="B+",
            component_scores={},
            component_details={},
            readiness_score=72,
            readiness_colour="green",
            character_sheet=None,
            brief_mode="standard",
        )
        weekday = dt.date.fromisoformat(self.day).weekday()
        if weekday == 6:
            self.summarizer.lambda_handler({"coach_ids": []}, None)
        if weekday == 1:
            self.dialogue.lambda_handler({}, None)
        moment = dt.datetime.fromisoformat(f"{self.day}T20:30:00+00:00")
        self.monitor[self.day] = edq.check_ensemble_digest_liveness(self.table, Check, CONTENT_TRUTH, lambda: moment)[0]

    def closed_on(self, ask):
        return self.table.store[("COACH#sleep_coach", f"COMMITMENT#{ask}")].get("outcome_date")

    def narrative_days(self):
        return sorted({d for d, _c in self.narratives})


def _expected(mode_in_pause):
    def weekdays(day):
        return WEEKDAYS[mode_in_pause] if PAUSE <= day < RESTORE else WEEKDAYS["full"]

    return [d for d in DAYS if dt.date.fromisoformat(d).weekday() in weekdays(d)]


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_a_pause_spends_nothing_keeps_everything_and_resumes_from_the_current_day(monkeypatch, name):
    walk = Walk(monkeypatch, SCENARIOS[name]).run()
    inside = [d for d in DAYS if PAUSE <= d < RESTORE]

    # 1. nothing is generated inside the pause, and no catch-up after it
    assert walk.narrative_days() == _expected("off")
    assert len(walk.narratives) == len(walk.narrative_days()) * len(COACHES), "each narrative day ran each coach once"
    assert walk.fan_out == [(d, d) for d in walk.narrative_days()], "one digest per narrative day, for that day"
    assert not [d for d in walk.sundays if d in inside] and not [d for d in walk.disputes if d in inside]
    assert [d for d in walk.sundays if d >= RESTORE] and [d for d in walk.disputes if d >= RESTORE], "both jobs resume"

    # 2. the daily surfaces run on all sixty days
    for mock in walk.short.values():
        assert mock.call_count == len(DAYS)

    # 3. the first generation after the restore is that day's, from all seven coaches; no row is dated inside the pause
    first = min(d for d in walk.narrative_days() if d >= PAUSE)
    assert first == RESTORE and sorted(c for d, c in walk.narratives if d == first) == sorted(COACHES)
    dated = {sk.split("#")[1] for _pk, sk in walk.table.store if sk.startswith(("OUTPUT#", "CYCLE#"))}
    assert not dated & set(inside)

    # 4. every row from before the pause is unchanged at its end (the grader's daily tally and its record of the pause aside)
    def kept(store):
        return {k: v for k, v in store.items() if k not in ((cg.ROLLUP_PK, cg.ROLLUP_SK), (npr.PK, npr.SK))}

    assert kept(walk.before) == kept(walk.after)

    # 5. the asks: open throughout. c1 then lapses 15 days old, counting only days a coach could have followed up. c2 was
    # at its limit when the pause began: it is still open when the grader runs on the restore day, hours before the first
    # narrative, and lapses the day after its coach has written.
    assert walk.closed_on("c1") == DAYS[10 + 15 + len(inside)] > RESTORE
    assert walk.closed_on("c2") == DAYS[46]

    # 6. the monitor: paused while paused, never failed, itself again after
    states = {d: ("paused" if c.paused else "ok" if c.passed else "FAIL") for d, c in walk.monitor.items()}
    assert {states[d] for d in inside} == {"paused"}
    after = [d for d in DAYS if d >= RESTORE]
    if name == "deleted":  # deleting the parameter deletes the record of the pause, so the dead-man asks for its cycles
        assert {states[d] for d in after[:5]} - {"ok"} and {states[d] for d in after[5:]} == {"ok"}
        after = []  # for the days they stay in its window; a restore written as `full` has no such tail
    assert {states[d] for d in [d for d in DAYS if d < PAUSE] + after} <= {"ok"}


def test_the_weekly_mode_writes_mondays_only_and_pauses_nothing(monkeypatch):
    changes = {PAUSE: document("weekly", since=PAUSE), RESTORE: document("full", since=RESTORE, prev="weekly")}
    walk = Walk(monkeypatch, changes).run()
    assert walk.narrative_days() == _expected("weekly")
    assert walk.sundays == [d for d in DAYS if dt.date.fromisoformat(d).weekday() == 6]
    assert {c.paused for c in walk.monitor.values()} == {False} and all(c.passed for c in walk.monitor.values())
    assert (walk.closed_on("c1"), walk.closed_on("c2")) == (DAYS[25], DAYS[16])  # ordinary lapses


def test_with_the_parameter_absent_the_sixty_days_are_the_committed_cadence(monkeypatch):
    """The control: the same walk with no parameter is Mondays and Thursdays, and leaves no trace of this feature."""
    walk = Walk(monkeypatch, {}).run()
    assert walk.narrative_days() == _expected("full") and not any(nc.paused(d) for d in DAYS)
    assert (npr.PK, npr.SK) not in walk.table.store
    assert (walk.closed_on("c1"), walk.closed_on("c2")) == (DAYS[25], DAYS[16])
