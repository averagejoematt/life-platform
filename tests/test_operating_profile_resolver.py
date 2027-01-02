"""#6748 — how the operating profile decides (`ai.operating_profile.resolve` / `allowed_in`).

  * THE ORDER: the always-on key first, then the scheduled master (with its one exception
    list), then the on-demand master, then the key's own mode.
  * "ALL SCHEDULED AI OFF" MEANS ALL OF IT: with `scheduled_ai` off, every scheduled job in the
    catalogue is refused — the Chronicle included — and the ONLY way one runs is a key named in
    `exceptions`. Read from the catalogue's job rows, so a job added later is covered.
  * THE MASTERS ARE INDEPENDENT: either can be off while the other is on.
  * EXPIRY is computed from the clock handed in: before `until` the document holds, at and after
    it the `revert` settings hold.
  * HISTORY: a past day answers with the mode in force that day, across a change and an expiry.

Every clock here is an argument; nothing reads the wall clock.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lambdas"))

from ai import (  # noqa: E402
    budget_guard,
    operating_profile as op,
    operating_profile_catalogue as cat,
)

CHANGE = {"who": "owner", "why": "test", "made_at": "2026-03-01T18:00:00Z", "review_on": "2026-04-01"}
NOW = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)


def _state(now=NOW, **fields):
    """The state of a document. One that stops or slows the narratives must say since when
    (`validate`), so a test that is not about that gets the key's own mode, dated."""
    doc = {"v": 1, "profile": "FULL", "change": CHANGE, **fields}
    narratives = {"mode": cat.PROFILES[doc["profile"]].modes["coach_narratives"], "since": "2026-03-02", "prev": "full"}
    doc["modes"] = {"coach_narratives": narratives, **doc.get("modes", {})}
    assert op.validate(doc) == [], op.validate(doc)
    return op.resolve(doc, now)


def _scheduled_keys():
    return {job.key for job in cat.AI_JOBS if job.trigger in (cat.SCHEDULED, cat.INVOKED)}


def test_no_document_is_the_default():
    assert op.resolve(None, NOW) is op.DEFAULT
    assert op.DEFAULT.source == "default"


# ── the decision order ──────────────────────────────────────────────────────────────────
def test_all_scheduled_ai_off_stops_every_scheduled_job_including_the_chronicle():
    state = _state(scheduled_ai="off")
    scheduled = _scheduled_keys()
    assert "chronicle" in scheduled and len(scheduled) > 20, "the scheduled jobs were not found — vacuous"
    running = {key for key in scheduled if op.allowed_in(state, key, cat.SCHEDULED)}
    assert running == set(), f"scheduled jobs still run with scheduled_ai off: {sorted(running)}"
    # every key, not only those with a job row today
    still = {key for key in cat.KEYS if key not in cat.ALWAYS and op.allowed_in(state, key, cat.SCHEDULED)}
    assert still == set()


def test_the_chronicle_runs_under_the_master_only_when_named():
    named = _state(scheduled_ai="off", exceptions=["chronicle"])
    running = {key for key in cat.KEYS if key not in cat.ALWAYS and op.allowed_in(named, key, cat.SCHEDULED)}
    assert running == {"chronicle"}
    # named, but its own mode is off: the exception lifts the master, not the mode
    named_but_off = _state(scheduled_ai="off", exceptions=["chronicle"], modes={"chronicle": {"mode": "off"}})
    assert op.allowed_in(named_but_off, "chronicle", cat.SCHEDULED) is False
    # the two preservation profiles are that pair
    assert not op.allowed_in(_state(profile="PRESERVATION"), "chronicle", cat.SCHEDULED)
    assert op.allowed_in(_state(profile="PRESERVATION_KEEP_CHRONICLE"), "chronicle", cat.SCHEDULED)
    kept = {k for k in cat.KEYS if k not in cat.ALWAYS and op.allowed_in(_state(profile="PRESERVATION_KEEP_CHRONICLE"), k, cat.SCHEDULED)}
    assert kept == {"chronicle"}


def test_the_masters_are_independent():
    scheduled_off = _state(scheduled_ai="off")
    on_demand_off = _state(on_demand_ai="off")
    for key in cat.KEYS:
        if key in cat.ALWAYS:
            continue
        assert op.allowed_in(scheduled_off, key, cat.ON_DEMAND) is True, key
        assert op.allowed_in(scheduled_off, key, cat.SCHEDULED) is False, key
        assert op.allowed_in(on_demand_off, key, cat.SCHEDULED) is True, key
        assert op.allowed_in(on_demand_off, key, cat.ON_DEMAND) is False, key
    # the exception list belongs to the scheduled master only
    both_off = _state(scheduled_ai="off", on_demand_ai="off", exceptions=["chronicle"])
    assert op.allowed_in(both_off, "chronicle", cat.SCHEDULED) is True
    assert op.allowed_in(both_off, "chronicle", cat.ON_DEMAND) is False


def test_the_always_key_outranks_both_masters_and_its_own_mode():
    assert cat.ALWAYS == ("privacy_classifier",)
    everything_off = _state(scheduled_ai="off", on_demand_ai="off", modes={"privacy_classifier": {"mode": "off"}})
    for trigger in cat.DECIDED_TRIGGERS:
        assert op.allowed_in(everything_off, "privacy_classifier", trigger) is True


def test_the_mode_decides_when_the_masters_allow():
    state = _state(modes={"coach_daily_reaction": {"mode": "off"}})
    assert op.allowed_in(state, "coach_daily_reaction", cat.SCHEDULED) is False
    assert op.allowed_in(state, "coach_memoir", cat.SCHEDULED) is True
    # daily reactions and narratives are separate keys: either moves without the other
    narratives_off = _state(modes={"coach_narratives": {"mode": "off", "since": "2026-03-02", "prev": "full"}})
    assert op.allowed_in(narratives_off, "coach_narratives", cat.SCHEDULED) is False
    assert op.allowed_in(narratives_off, "coach_daily_reaction", cat.SCHEDULED) is True


@pytest.mark.parametrize(
    "mode,scheduled,on_demand",
    [("full", True, True), ("weekly", True, True), ("consolidated", False, False), ("on_demand", False, True), ("off", False, False)],
)
def test_the_five_narrative_modes(mode, scheduled, on_demand):
    state = _state(modes={"coach_narratives": {"mode": mode, "since": "2026-03-02", "prev": "full"}})
    assert op.allowed_in(state, "coach_narratives", cat.SCHEDULED) is scheduled
    assert op.allowed_in(state, "coach_narratives", cat.ON_DEMAND) is on_demand
    row = op.narrative_mode_in(state)
    assert row is cat.NARRATIVE_MODES[mode]
    assert {"full": (0, 3), "weekly": (0,)}.get(mode, ()) == row.weekdays
    # the scheduled master forces the off row for scheduled runs, whatever the mode says
    forced = _state(scheduled_ai="off", modes={"coach_narratives": {"mode": mode, "since": "2026-03-02", "prev": "full"}})
    assert op.narrative_mode_in(forced) is cat.NARRATIVE_MODES["off"]
    assert op.allowed_in(forced, "coach_narratives", cat.ON_DEMAND) is on_demand


def test_profile_modes_apply_and_a_modes_entry_overrides_them():
    lean = _state(profile="LEAN")
    assert lean.mode_on("coach_narratives") == "consolidated" and lean.mode_on("coach_daily_reaction") == "off"
    overridden = _state(profile="LEAN", modes={"coach_daily_reaction": {"mode": "on"}})
    assert overridden.mode_on("coach_daily_reaction") == "on" and overridden.mode_on("coach_narratives") == "consolidated"
    # an explicit master overrides the profile's
    assert _state(profile="PRESERVATION", scheduled_ai="on").scheduled_ai == "on"
    assert _state(profile="PRESERVATION").scheduled_ai == "off"


def test_a_typo_fails_loudly():
    with pytest.raises(op.UnknownKeyError):
        op.allowed_in(op.DEFAULT, "coach_narrative", cat.SCHEDULED)
    with pytest.raises(op.UnknownKeyError):
        op.DEFAULT.mode_on("chronicles")
    with pytest.raises(ValueError):
        op.allowed_in(op.DEFAULT, "chronicle", "cron")
    with pytest.raises(ValueError):
        op.allowed_in(op.DEFAULT, "chronicle", cat.INVOKED)


# ── history and expiry ──────────────────────────────────────────────────────────────────
PAUSE = {
    "profile": "FULL",
    "modes": {"coach_narratives": {"mode": "off", "since": "2026-03-02", "prev": "full"}},
    "until": "2026-04-01T08:00:00Z",  # 01:00 Pacific on 2026-04-01
    "revert": {"profile": "FULL", "modes": {}},
}


def test_a_past_day_answers_with_the_mode_in_force_that_day():
    state = _state(**PAUSE)
    assert state.source == "parameter"
    assert state.mode_on("coach_narratives", "2026-03-01") == "full"
    assert state.mode_on("coach_narratives", "2026-03-02") == "off"
    assert state.mode_on("coach_narratives", "2026-03-09") == "off"
    assert state.mode_on("coach_narratives") == "off"
    assert op.narrative_mode_in(state, "2026-02-26").weekdays == (0, 3)
    assert op.narrative_mode_in(state, "2026-03-05").paused is True


def test_expiry_is_computed_from_the_clock():
    just_before = datetime(2026, 4, 1, 7, 59, 59, tzinfo=timezone.utc)
    at = datetime(2026, 4, 1, 8, 0, 0, tzinfo=timezone.utc)
    assert _state(now=just_before, **PAUSE).mode_on("coach_narratives") == "off"
    after = _state(now=at, **PAUSE)
    assert after.source == "revert"
    assert after.mode_on("coach_narratives") == "full"
    assert op.allowed_in(after, "coach_narratives", cat.SCHEDULED) is True
    # the whole window is still answerable after it has closed
    assert after.mode_on("coach_narratives", "2026-03-01") == "full"
    assert after.mode_on("coach_narratives", "2026-03-15") == "off"
    assert after.mode_on("coach_narratives", "2026-03-31") == "off"
    assert after.mode_on("coach_narratives", "2026-04-01") == "full"
    assert after.history["coach_narratives"] == (("", "full"), ("2026-03-02", "off"), ("2026-04-01", "full"))


def test_expiry_reverts_the_masters_and_the_exceptions_too():
    doc = {
        "profile": "PRESERVATION_KEEP_CHRONICLE",
        "until": "2026-04-01T08:00:00Z",
        "revert": {"profile": "BALANCED", "modes": {"coach_daily_reaction": {"mode": "off"}}},
    }
    during, after = _state(**doc), _state(now=datetime(2026, 4, 2, tzinfo=timezone.utc), **doc)
    assert (during.scheduled_ai, during.exceptions) == ("off", ("chronicle",))
    assert (after.profile, after.scheduled_ai, after.on_demand_ai, after.exceptions) == ("BALANCED", "on", "on", ())
    assert after.mode_on("coach_narratives") == "weekly" and after.mode_on("coach_daily_reaction") == "off"
    assert after.mode_on("coach_narratives", "2026-03-20") == "off"
    assert op.narrative_mode_in(after, "2026-03-20").paused is True and op.narrative_mode_in(after, "2026-04-01").weekdays == (0,)
    assert after.mode_on("chronicle", "2026-03-20") == "on" and after.mode_on("chronicle") == "on"
    assert after.history["chronicle"] == (("", "on"),), "an unchanged mode gains no history entry"


def test_a_pause_by_the_master_switch_is_dated_like_a_pause_by_mode():
    """The narratives' own mode stays `full`; the master is what stops them. Days before it, inside
    it and after it expired must each answer as they ran."""
    doc = {
        "scheduled_ai": "off",
        "modes": {"coach_narratives": {"mode": "full", "since": "2026-03-02", "prev": "full"}},
        "until": "2026-04-01T08:00:00Z",
        "revert": {"profile": "FULL"},
    }
    during, after = _state(**doc), _state(now=datetime(2026, 4, 5, tzinfo=timezone.utc), **doc)
    for state in (during, after):
        assert op.narrative_mode_in(state, "2026-03-01").weekdays == (0, 3), state.source
        assert op.narrative_mode_in(state, "2026-03-02").paused is True, state.source
        assert op.narrative_mode_in(state, "2026-03-31").paused is True, state.source
    assert op.narrative_mode_in(during).paused is True
    assert op.narrative_mode_in(after).weekdays == (0, 3) == op.narrative_mode_in(after, "2026-04-01").weekdays
    assert op.allowed_in(after, "coach_narratives", cat.SCHEDULED) is True


def test_a_future_since_takes_effect_on_its_day(monkeypatch):
    doc = {
        "v": 1,
        "profile": "FULL",
        "change": CHANGE,
        "modes": {"coach_narratives": {"mode": "off", "since": "2026-03-12", "prev": "full"}},
    }
    assert op.validate(doc) == []
    monkeypatch.setattr(op, "load", lambda: doc)

    class _Clock(datetime):
        at = NOW

        @classmethod
        def now(cls, tz=None):
            return cls.at

    monkeypatch.setattr(op, "datetime", _Clock)
    answers = []
    # 06:59Z on the 12th is still the 11th in Pacific time; 07:00Z is the 12th
    for hour, minute in ((6, 59), (7, 0)):
        _Clock.at = datetime(2026, 3, 12, hour, minute, tzinfo=timezone.utc)
        answers.append((op.mode("coach_narratives"), op.allowed("coach_narratives"), op.narrative_mode().paused))
    assert answers == [("full", True, False), ("off", False, True)]


def test_a_second_named_exception_is_a_data_change(monkeypatch):
    """Whether any other key may be excepted from the scheduled master is the catalogue's
    `EXCEPTION_KEYS` and nothing else: adding one there is enough for the validator and the decision."""
    doc = {
        "v": 1,
        "profile": "PRESERVATION",
        "change": CHANGE,
        "exceptions": ["extractors"],
        "modes": {
            "extractors": {"mode": "on"},
            "coach_narratives": {"mode": "off", "since": "2026-03-02", "prev": "full"},
        },
    }
    assert op.validate(doc) == ["exceptions may only name ['chronicle']"]
    monkeypatch.setattr(cat, "EXCEPTION_KEYS", ("chronicle", "extractors"))
    assert op.validate(doc) == []
    state = op.resolve(doc, NOW)
    assert {k for k in cat.KEYS if k not in cat.ALWAYS and op.allowed_in(state, k, cat.SCHEDULED)} == {"extractors"}


# ── the trigger of the current run, and the stop a caller sees ───────────────────────────
def test_the_trigger_defaults_to_scheduled_and_is_scoped():
    assert op.current_trigger() == cat.SCHEDULED
    with op.as_trigger(cat.ON_DEMAND):
        assert op.current_trigger() == cat.ON_DEMAND
        with op.as_trigger(cat.SCHEDULED):
            assert op.current_trigger() == cat.SCHEDULED
        assert op.current_trigger() == cat.ON_DEMAND
    assert op.current_trigger() == cat.SCHEDULED
    with pytest.raises(ValueError):
        with op.as_trigger("cron"):
            pass


def test_a_profile_stop_is_a_budget_stop_to_existing_callers():
    assert issubclass(op.ProfilePaused, budget_guard.BudgetExceeded)
    with pytest.raises(budget_guard.BudgetExceeded):
        raise op.ProfilePaused("coach_narratives")
