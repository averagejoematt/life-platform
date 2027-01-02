"""tests/test_ask_pause_faults_6748.py — no failed, partial, empty or out-of-order read or write closes an ask (#6748).

The real `coach_prediction_evaluator.lambda_handler` runs once a day against `DayTable`, with every table call it makes
failed in turn on every day of a pause. Held each time: no ask closes on that day or the next, and a day later the record
of paused days is exactly what it is when nothing fails, so the fault has left nothing behind to age an ask with.

No AWS, no model, no live clock.
"""

from __future__ import annotations

import copy
import datetime as dt
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "lambdas", ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from ai import operating_profile_catalogue as cat  # noqa: E402
from coach import (  # noqa: E402
    coach_prediction_evaluator as evaluator,
    commitment_grading as cg,
    dispute_docket,
    narrative_cadence as nc,
    narrative_pause_record as npr,
)
from narrative_mode_fakes import DayTable, Profile, document  # noqa: E402

FIRST = dt.date(2026, 3, 2)  # a Monday
DAYS = [(FIRST + dt.timedelta(days=i)).isoformat() for i in range(70)]
START, END = 15, 45  # paused on DAYS[15]..DAYS[44]; DAYS[45] is a Thursday, the first narrative day after it
OFF, FULL_AGAIN = document("off", since=DAYS[START]), document("full", since=DAYS[END], prev="off")
RECORD = (npr.PK, npr.SK)
# c1 and c3 are at their limit when the pause begins (one day more and they lapse), c2 was made the day before it.
ASKS = {"c1": ("sleep_coach", 1), "c2": ("sleep_coach", 14), "c3": ("labs_coach", 1)}


class Grader:
    """The evaluator's daily run over a table and a parameter."""

    def __init__(self, monkeypatch):
        self.profile, self.day = Profile(monkeypatch), DAYS[0]
        self.table = DayTable(
            {"pk": f"COACH#{coach}", "sk": f"COMMITMENT#{i}", "created_date": DAYS[made], "window_days": 7, "status": "pending"}
            for i, (coach, made) in ASKS.items()
        )
        monkeypatch.setattr(evaluator, "pacific_today", lambda: self.day)
        monkeypatch.setattr(evaluator, "_cw", MagicMock())
        monkeypatch.setattr(evaluator, "_lambda_client", MagicMock())
        for module in (evaluator, dispute_docket):
            monkeypatch.setattr(module, "table", self.table)

    def run(self, i, fail=None, lose_reply=None):
        """The run of day `i`. Returns the calls it made on the table."""
        self.day = DAYS[i]
        self.profile.set_day(self.day, hour_utc=9)
        never = lambda *_a: False  # noqa: E731
        self.table.calls, self.table.fail, self.table.lose_reply = [], fail or never, lose_reply or never
        assert evaluator.lambda_handler({}, None)["statusCode"] == 200
        self.table.fail = self.table.lose_reply = never
        return self.table.calls

    def through(self, first, last):
        for i in range(first, last + 1):
            self.run(i)
        return self

    def paused_from_the_start(self, until):
        self.through(0, START - 1)
        self.profile.write(OFF)
        return self.through(START, until)

    def writes(self, i, *coaches):
        for coach in coaches:
            self.table.store[(f"COACH#{coach}", f"OUTPUT#{DAYS[i]}#daily_brief")] = {
                "pk": f"COACH#{coach}",
                "sk": f"OUTPUT#{DAYS[i]}#daily_brief",
            }

    def closed(self):
        return {i for i, (coach, _m) in ASKS.items() if self.table.store[(f"COACH#{coach}", f"COMMITMENT#{i}")]["status"] != "pending"}

    def recorded(self):
        return set(self.table.store.get(RECORD, {}).get(npr.DAYS_FIELD) or ())


@pytest.fixture
def grader(monkeypatch):
    return Grader(monkeypatch)


def _span(a, b):
    return set(DAYS[a:b])


def test_every_table_call_failed_in_turn_on_every_day_of_a_pause_closes_no_ask(grader):
    """Each read and each write fails; each write also takes effect and then reports an error. After the fault of the last
    paused day the parameter is DELETED, so nothing but the grader's own record can say there was a pause."""
    grader.through(0, START - 1)
    grader.profile.write(OFF)
    tried, kinds = 0, set()
    for i in range(START, END):
        before = copy.deepcopy(grader.table.store)
        calls = [op for op, _kw in grader.run(i)]
        after = copy.deepcopy(grader.table.store)
        for nth, op in enumerate(calls):
            this_call = lambda *_a, nth=nth: len(grader.table.calls) == nth + 1  # noqa: E731
            for fault in ("fail",) if op in ("get_item", "query") else ("fail", "lose_reply"):
                grader.table.store = copy.deepcopy(before)
                grader.run(i, **{fault: this_call})
                assert grader.closed() == set(), (DAYS[i], nth, op, fault)
                if i + 1 == END:
                    grader.profile.write(None)
                grader.run(i + 1)
                assert grader.closed() == set(), (DAYS[i], nth, op, fault)
                assert grader.recorded() == _span(START, min(i + 2, END)), (DAYS[i], nth, op, fault)
                if i + 1 == END:
                    grader.profile.write(OFF)
                tried, kinds = tried + 1, kinds | {op}
        grader.table.store = after
    assert kinds == {"get_item", "put_item", "query", "update_item"} and tried > 30 * 15, (tried, kinds)


@pytest.mark.parametrize("op", ["get_item", "put_item", "query", "update_item"])
def test_one_kind_of_call_failing_throughout_a_pause_closes_no_ask(grader, op):
    """Where the record itself was out of reach all along, the restored document states only the pause's last day, so every
    earlier unrecorded day is counted in the asks' favour."""
    grader.through(0, START - 1)
    grader.profile.write(OFF)
    for i in range(START, END):
        grader.run(i, fail=lambda called, _kw: called == op)
        assert grader.closed() == set(), DAYS[i]
    grader.profile.write(FULL_AGAIN)
    grader.run(END)
    assert grader.closed() == set() and grader.recorded() >= _span(START, END)
    assert DAYS[END] not in grader.recorded()
    if op in ("put_item", "query"):
        assert grader.recorded() == _span(START, END)


def test_the_reviewed_failure_one_coach_unreadable_on_one_day_keeps_every_paused_day(grader):
    """Paused on day 15, a coach's query fails on day 30: on day 31 the ask used to read as 30 days old and close."""
    grader.paused_from_the_start(29)
    grader.run(30, fail=lambda _op, kw: (kw.get("ExpressionAttributeValues") or {}).get(":pk") == "COACH#sleep_coach")
    grader.run(31)
    assert grader.closed() == set() and grader.recorded() == _span(START, 32)


@pytest.mark.parametrize("coaches", [("sleep_coach",), ("sleep_coach", "labs_coach")])
def test_an_empty_fetch_loses_no_paused_day_even_when_the_parameter_is_then_deleted(grader, coaches):
    """No ask is seen at all, or only some: the record does not depend on which asks a run fetched."""
    grader.through(0, START - 1)
    grader.profile.write(OFF)
    asks = {k: grader.table.store.pop(k) for k in list(grader.table.store) if k[0].removeprefix("COACH#") in coaches}
    grader.through(START, END - 1)
    grader.table.store.update(asks)
    grader.profile.write(None)
    grader.run(END)
    assert grader.closed() == set() and grader.recorded() == _span(START, END)


def test_a_late_run_for_an_older_day_changes_nothing(grader):
    grader.paused_from_the_start(40)
    before = copy.deepcopy(grader.table.store[RECORD])
    for late in (START - 1, 20, 39):
        grader.run(late)
        assert grader.table.store[RECORD] == before and grader.closed() == set()
    grader.run(41)
    assert grader.closed() == set() and grader.recorded() == _span(START, 42)


@pytest.mark.parametrize("inner,outer", [(30, 30), (31, 30), (30, 31)])
def test_two_overlapping_runs_merge_what_they_record(grader, inner, outer):
    """A whole run happens between the other one's read of the record and its first write to it."""
    grader.paused_from_the_start(29)
    real, nested = grader.table.get_item, []

    def get_item(**kw):
        row = real(**kw)
        if kw["Key"]["pk"] == npr.PK and not nested:
            nested.append(True)
            grader.run(inner)
            grader.day = DAYS[outer]
        return row

    grader.table.get_item = get_item
    grader.run(outer)
    assert nested and grader.closed() == set()
    assert grader.recorded() == _span(START, max(inner, outer) + 1)
    assert grader.table.store[RECORD][npr.MARK_FIELD] == DAYS[max(inner, outer)], "the mark never moves back"


def test_days_no_run_recorded_count_as_paused_when_the_day_before_them_was(grader):
    """The record cannot be written for the last four paused days, and then the parameter is deleted."""
    grader.paused_from_the_start(40)
    for i in range(41, END):
        grader.run(i, fail=lambda op, kw: op == "update_item" and kw["Key"]["pk"] == npr.PK)
    grader.profile.write(None)
    grader.run(END)
    assert grader.closed() == set() and grader.recorded() == _span(START, END)


def test_a_pause_written_after_that_mornings_run_still_counts_its_first_day(grader):
    grader.through(0, START)  # the run of the first paused day found no pause
    assert grader.closed() == set()  # c1 and c3 are exactly at their limit
    grader.profile.write(OFF)
    grader.through(START + 1, END - 1)
    assert grader.closed() == set() and grader.recorded() == _span(START, END)


@pytest.mark.parametrize("restored", [FULL_AGAIN, None], ids=["restored", "deleted"])
@pytest.mark.parametrize("first_that_runs", [45, 49, 52], ids=["on_time", "one_failed_run", "two_failed_runs"])
def test_an_ask_at_its_limit_waits_for_its_coachs_next_narrative(grader, restored, first_that_runs):
    """Mutation: answer True from `_coach_has_had_a_turn` and c1 lapses on the restore day, hours before the narrative."""
    grader.paused_from_the_start(END - 1)
    grader.profile.write(restored)
    for i in range(END, first_that_runs + 1):
        grader.run(i)
        assert grader.closed() == set(), DAYS[i]
    grader.writes(first_that_runs, "sleep_coach")
    grader.run(first_that_runs + 1)
    assert grader.closed() == {"c1"}, "c3 waits for its own coach"


@pytest.mark.parametrize("restored", [document("full", since=DAYS[46], prev="off"), None], ids=["restored", "deleted"])
def test_the_days_between_a_restore_and_its_first_narrative_day_age_no_ask(grader, restored):
    """Restored on a Friday; the next narrative day is Monday, DAYS[49]. A narrative a person asked for in between is not
    the scheduled one."""
    grader.paused_from_the_start(45)
    grader.profile.write(restored)
    grader.run(46)
    grader.writes(46, "sleep_coach")
    grader.through(47, 49)
    assert grader.closed() == set() and grader.recorded() == _span(START, 49)
    grader.writes(49, "sleep_coach", "labs_coach")
    grader.run(50)
    assert grader.closed() == {"c1", "c3"}


def test_an_unreadable_turn_keeps_the_ask_open(grader):
    grader.paused_from_the_start(END - 1)
    grader.profile.write(FULL_AGAIN)
    grader.run(END)
    grader.writes(END, "sleep_coach", "labs_coach")
    grader.run(END + 1, fail=lambda _op, kw: str((kw.get("ExpressionAttributeValues") or {}).get(":s", "")).startswith("OUTPUT#"))
    assert grader.closed() == set()
    grader.run(END + 2)
    assert grader.closed() == {"c1", "c3"}


@pytest.mark.parametrize("cold", [True, False], ids=["new_process", "running_process"])
@pytest.mark.parametrize("error", ["ThrottlingException", "AccessDeniedException"])
def test_an_unreadable_parameter_closes_no_ask_on_any_day_of_a_pause(grader, error, cold):
    """On the first paused day nothing is on record yet, so only a passing fault can be told from no pause there."""
    grader.through(0, START - 1)
    grader.profile.write(OFF)
    for i in range(START, END):
        if i > START or error == "ThrottlingException":
            before = copy.deepcopy(grader.table.store)
            grader.profile.error = error
            if cold:
                grader.profile.new_process()
            grader.run(i)
            assert grader.closed() == set(), DAYS[i]
            grader.profile.error, grader.table.store = "", before
        grader.run(i)
        assert grader.closed() == set() and grader.recorded() == _span(START, i + 1)


def test_an_unreadable_parameter_with_no_pause_on_record(grader):
    """Denied (the grant is missing) is the default profile: the ask lapses on its usual day. A passing fault could be
    hiding the first day of a pause, so the lapse waits for the next run that can read."""
    grader.through(0, START)
    store = copy.deepcopy(grader.table.store)
    for error, closed in (("AccessDeniedException", {"c1", "c3"}), ("ThrottlingException", set())):
        grader.table.store = copy.deepcopy(store)
        grader.profile.error = error
        grader.profile.new_process()
        grader.run(START + 1)
        assert grader.closed() == closed and RECORD not in grader.table.store, error
    grader.profile.error = ""
    grader.run(START + 2)
    assert grader.closed() == {"c1", "c3"}


def test_with_no_parameter_the_grader_makes_no_write_it_did_not_make_before(grader):
    for i in range(0, 40):
        for op, kw in grader.run(i):
            row = (kw.get("Key") or kw.get("Item") or {}).get("pk")
            assert op in ("get_item", "query") or row != npr.PK
            assert ":s" not in (kw.get("ExpressionAttributeValues") or {}) or "OUTPUT#" not in kw["ExpressionAttributeValues"][":s"]
    assert grader.closed() == set(ASKS) and not nc.paused(DAYS[39])


@pytest.mark.parametrize("name", sorted(cat.PROFILES))
def test_a_stop_with_no_usable_date_is_recorded_day_by_day(grader, name):
    """Such a stop, and the mode its profile implies, begin on "today" whatever day it is, so the parameter never knows
    about yesterday. The days recorded are still exactly the days it held, before and after it is deleted."""
    grader.through(0, START - 1)
    grader.profile.doc = {"all_ai": "off", "profile": name}
    grader.profile.new_process()
    for i in range(START, END):
        grader.run(i)
        assert grader.closed() == set() and grader.recorded() == _span(START, i + 1)
    grader.profile.write(None)
    grader.run(END)
    assert grader.closed() == set() and grader.recorded() == _span(START, END)


def test_a_mistyped_start_date_writes_a_bounded_record(grader):
    grader.profile.write(document("off", since="1926-03-17"))
    grader.run(START)
    assert len(grader.recorded()) == npr.LOOK_BACK_DAYS + 1


def test_the_record_outlives_a_reset_and_is_not_on_the_public_tally_row():
    from experiment import phase_taxonomy

    assert phase_taxonomy.classify(npr.PK, npr.SK) == phase_taxonomy.SYSTEM_STATE
    assert npr.PK != cg.ROLLUP_PK
