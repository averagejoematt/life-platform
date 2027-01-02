"""tests/test_operating_profile_reader_faults.py — a fault in the operating-profile reader never takes a job down (#6748).

Two layers. The reader refuses the dates at the two ends of the calendar, and its `state` never raises. Its callers in
the coach narratives survive any one of its functions raising: with no stop held they behave as they do today, and a
stop this process already holds stays in force. The one caller that reads it directly, the ask grader's record of paused
days, answers "not known", so no ask lapses. No AWS, no live clock.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "lambdas", ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from ai import operating_profile as op, operating_profile_catalogue as cat  # noqa: E402
from coach import narrative_cadence as nc, narrative_pause_record as npr, narrative_run  # noqa: E402
from narrative_mode_fakes import DayTable, Profile, document  # noqa: E402

MON, WED, THU, FRI = "2026-03-16", "2026-03-18", "2026-03-19", "2026-03-20"
EDGES = ("0001-01-01T00:00:00Z", "9999-12-31T23:59:59-14:00")
#: Every function of the reader a caller can reach.
FUNCTIONS = ("load", "resolve", "state", "held", "narrative_mode_in", "narrative_pauses_in", "allowed_in")
STOPS = {
    "all_ai": document("full", since=MON, all_ai="off"),
    "off": document("off", since=MON),
    "scheduled": document("full", since=MON, scheduled_ai_except_extractors="off", on_demand_ai="off"),
}


@pytest.fixture
def profile(monkeypatch):
    p = Profile(monkeypatch)
    p.set_day(THU)
    return p


def _raises(*_a, **_k):
    raise RuntimeError("synthetic reader fault")


def _answers():
    """What the narrative jobs, readers and monitors ask, for a narrative day, an off day and the days around them."""
    days = {d: (nc.is_narrative_day(d), nc.paused(d), nc.standing_down(d), nc.next_narrative_day(d)) for d in (MON, WED, THU, FRI)}
    return days, nc.skip_while_paused(THU, MagicMock(), "job") is None, nc.describe(), nc.max_gap_days(), narrative_run.refusal(MagicMock())


@pytest.mark.parametrize("edge", EDGES)
@pytest.mark.parametrize("field", ["made_at", "until"])
def test_a_date_at_either_end_of_the_calendar_is_a_bad_date(profile, edge, field):
    """Mutation: return `parse_iso_utc(text)` unchecked from `_instant` and every answer raises OverflowError."""

    def dated(**fields):
        doc = document("full", since=MON, **fields)
        if field == "made_at":
            doc["change"]["made_at"] = edge
        else:
            doc.update(until=edge, revert={"profile": "FULL"})
        return doc

    assert op.validate(dated()), "a document that is not a stop is refused"
    profile.doc = dated(all_ai="off")
    profile.new_process()
    assert op.state().all_ai == cat.OFF and nc.paused(THU) and not op.allowed(cat.COACH_NARRATIVES)
    profile.doc = dated()
    profile.new_process()
    assert op.state() is op.DEFAULT and op.read_fault() == "InvalidDocument"


def test_the_first_day_of_the_calendar_is_not_a_usable_day(profile):
    assert op.validate(document("full", since="0001-01-01", prev="off"))


@pytest.mark.parametrize("broken", FUNCTIONS)
def test_one_raising_function_with_no_stop_held_changes_nothing(profile, monkeypatch, caplog, broken):
    """Mutation: take the `try` out of `in_force` or of `op.state` and the daily brief's stage raises."""
    today = _answers()
    monkeypatch.setattr(op, broken, _raises)
    profile._reset()
    assert _answers() == today
    assert broken == "held" or [r for r in caplog.records if r.levelname == "ERROR" and "synthetic reader fault" in r.getMessage()]


@pytest.mark.parametrize("stop", sorted(STOPS))
@pytest.mark.parametrize("broken", FUNCTIONS)
def test_one_raising_function_does_not_lift_a_stop_this_process_holds(profile, monkeypatch, broken, stop):
    profile.write(STOPS[stop])
    assert nc.paused(THU) and narrative_run.refusal(MagicMock())
    monkeypatch.setattr(op, broken, _raises)
    profile._reset()
    assert nc.paused(THU) and nc.standing_down(THU) and not nc.is_narrative_day(THU)
    assert nc.skip_while_paused(THU, MagicMock(), "job")["skipped"] == nc.PAUSED_REASON
    assert narrative_run.refusal(MagicMock())["skipped"] == "operating_profile"


def test_a_stop_just_read_holds_even_if_it_cannot_be_resolved(profile, monkeypatch):
    """The process knew only the default when the stop arrived and the resolver failed on it."""
    assert not nc.paused(THU)
    profile.write(STOPS["all_ai"])
    monkeypatch.setattr(op, "resolve", _raises)
    assert op.state().all_ai == cat.OFF and nc.paused(THU) and op.read_fault() == "Unexpected.RuntimeError"


@pytest.mark.parametrize("broken", [*FUNCTIONS[:3], "narrative_pauses_in", "narrative_mode", "narrative_pauses", "read_fault"])
def test_a_raising_reader_lets_no_ask_lapse_and_loses_no_recorded_day(profile, monkeypatch, broken):
    table = DayTable([])
    profile.write(document("off", since=MON))
    assert npr.record(table, THU, MagicMock()).known
    before = dict(table.store[(npr.PK, npr.SK)])
    monkeypatch.setattr(op, broken, _raises)
    profile._reset()
    assert not npr.record(table, FRI, MagicMock()).known
    assert table.store[(npr.PK, npr.SK)] == before
