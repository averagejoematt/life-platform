"""#6748 — how the operating profile decides (`ai.operating_profile.resolve` / `allowed_in`).

  * THE ORDER: the emergency control, then the privacy key, then the scheduled master with its
    exceptions, then the on-demand master, then the key's own mode.
  * THE SCHEDULED MASTER STOPS EVERYTHING BUT THE EXTRACTORS: with it off every other scheduled
    job in the catalogue is refused, the Chronicle included unless `exceptions` names it. Read
    from the catalogue's job rows, so a job added later is covered.
  * ALL AI OFF MEANS ALL: no key, trigger, mode or exception survives it.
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
RUNS_ANYWAY = {"extractors", "privacy_classifier"}


def _running(state, trigger=cat.SCHEDULED):
    return set(op.still_running(state)[trigger])


def test_the_scheduled_master_stops_every_scheduled_job_but_the_extractors():
    state = _state(scheduled_ai_except_extractors="off")
    scheduled = _scheduled_keys()
    assert {"chronicle", "extractors"} <= scheduled and len(scheduled) > 20, "the scheduled jobs were not found — vacuous"
    running = {key for key in scheduled if op.allowed_in(state, key, cat.SCHEDULED)}
    assert running == {"extractors"}, sorted(running)
    # every key, not only those with a job row today
    assert _running(state) == RUNS_ANYWAY
    # a coach reacting to an entry is not extraction, though it runs in the same function
    assert not op.allowed_in(state, "entry_reactions", cat.SCHEDULED)


def test_the_extractor_exception_is_visible_in_every_resolved_state():
    assert tuple(cat.STANDING_EXCEPTIONS) == ("extractors",)
    for state in (op.DEFAULT, _state(scheduled_ai_except_extractors="off"), _state(profile="PRESERVATION")):
        assert state.standing_exceptions == ("extractors",) and "extractors" in _running(state), state.profile
    # it lifts the master, not the key's own mode
    assert "extractors" not in _running(_state(modes={"extractors": {"mode": "off"}}))


def test_the_chronicle_runs_under_the_master_only_when_named():
    named = _state(scheduled_ai_except_extractors="off", exceptions=["chronicle"])
    assert _running(named) == RUNS_ANYWAY | {"chronicle"}
    # named, but its own mode is off: the exception lifts the master, not the mode
    named_but_off = _state(scheduled_ai_except_extractors="off", exceptions=["chronicle"], modes={"chronicle": {"mode": "off"}})
    assert _running(named_but_off) == RUNS_ANYWAY
    # the two preservation profiles are that pair
    assert _running(_state(profile="PRESERVATION")) == RUNS_ANYWAY
    assert _running(_state(profile="PRESERVATION_KEEP_CHRONICLE")) == RUNS_ANYWAY | {"chronicle"}


# ── the emergency control ───────────────────────────────────────────────────────────────
def test_all_ai_off_overrides_every_exception_mode_and_switch():
    for profile in cat.PROFILES:
        state = _state(profile=profile, all_ai="off", exceptions=["chronicle"], scheduled_ai_except_extractors="on", on_demand_ai="on")
        assert op.still_running(state) == {cat.SCHEDULED: (), cat.ON_DEMAND: ()}, profile
        assert op.narrative_mode_in(state).paused is True, profile


def test_an_emergency_document_needs_no_dated_entry_and_is_dated_by_its_own_change():
    doc = {"v": 1, "profile": "FULL", "all_ai": "off", "change": CHANGE}  # made 2026-03-01
    assert op.validate(doc) == []
    state = op.resolve(doc, NOW)
    assert op.narrative_mode_in(state, "2026-02-26").weekdays == (0, 3)
    assert op.narrative_mode_in(state, "2026-03-01").paused is True and op.narrative_mode_in(state).paused is True
    # a made_at that is not an instant does not block the stop
    loose = {**doc, "change": {**CHANGE, "made_at": "today"}}
    assert op.validate(loose) == [] and op.still_running(op.resolve(loose, NOW))[cat.SCHEDULED] == ()


def test_all_ai_off_expires_into_its_revert_settings():
    doc = {"all_ai": "off", "until": "2026-04-01T08:00:00Z", "revert": {"profile": "FULL"}}
    after = _state(now=datetime(2026, 4, 5, tzinfo=timezone.utc), **doc)
    assert after.all_ai == "on" and "chronicle" in _running(after)
    assert op.narrative_mode_in(after, "2026-03-20").paused is True and op.narrative_mode_in(after).weekdays == (0, 3)


def test_every_key_states_what_the_emergency_control_does_to_it():
    listed = [key for row in cat.ALL_AI_CONSEQUENCES for key in row.keys]
    assert sorted(listed) == sorted(cat.KEYS), "each key belongs to exactly one consequence row"
    assert all(len(row.effect) > 30 and len(row.afterwards) > 30 for row in cat.ALL_AI_CONSEQUENCES)
    unreached = {job.name for job in cat.AI_JOBS if job.key is None}
    assert unreached and unreached <= set(cat.ALL_AI_DOES_NOT_REACH), "a job no key governs must be listed as not reached"


@pytest.mark.parametrize("how", ["the budget guard refuses", "the chokepoint raises"])
def test_a_stopped_privacy_classifier_holds_the_post(how, monkeypatch):
    """Why the emergency control may stop the classifier: with no verdict a post is HELD, and only a
    cleared post is public. If either route ever clears, this key must leave the control's reach."""
    from ai import bedrock_client
    from privacy import broadcast_sensitivity_gate as gate

    def stopped(*_a, **_k):
        raise op.ProfilePaused("all_ai is off")

    monkeypatch.setattr(gate.privacy_guard, "find_violations", lambda text: [])  # the vocabulary is off-repo
    monkeypatch.setattr(budget_guard, "allow", lambda feature: how == "the chokepoint raises")
    monkeypatch.setattr(bedrock_client, "invoke", stopped)
    attrs = gate.classify_and_stamp("a long walk this morning", offtopic_classifier=gate.bedrock_offtopic_classifier)
    assert attrs[gate.STATUS_ATTR] == gate.SENSITIVITY_HELD and not gate.is_cleared(attrs)
    assert not gate.is_cleared({}), "an unstamped post must not be public either"


def test_the_masters_are_independent():
    scheduled_off = _state(scheduled_ai_except_extractors="off")
    on_demand_off = _state(on_demand_ai="off")
    for key in cat.KEYS:
        if key in cat.STOPPED_ONLY_BY_ALL_AI:
            continue
        assert op.allowed_in(scheduled_off, key, cat.ON_DEMAND) is True, key
        assert op.allowed_in(scheduled_off, key, cat.SCHEDULED) is (key in cat.STANDING_EXCEPTIONS), key
        assert op.allowed_in(on_demand_off, key, cat.SCHEDULED) is True, key
        assert op.allowed_in(on_demand_off, key, cat.ON_DEMAND) is False, key
    # the exception list belongs to the scheduled master only
    both_off = _state(scheduled_ai_except_extractors="off", on_demand_ai="off", exceptions=["chronicle"])
    assert op.allowed_in(both_off, "chronicle", cat.SCHEDULED) is True
    assert op.allowed_in(both_off, "chronicle", cat.ON_DEMAND) is False


def test_the_privacy_key_outranks_both_masters_and_its_own_mode():
    assert cat.STOPPED_ONLY_BY_ALL_AI == ("privacy_classifier",)
    everything_off = _state(scheduled_ai_except_extractors="off", on_demand_ai="off", modes={"privacy_classifier": {"mode": "off"}})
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
    forced = _state(scheduled_ai_except_extractors="off", modes={"coach_narratives": {"mode": mode, "since": "2026-03-02", "prev": "full"}})
    assert op.narrative_mode_in(forced) is cat.NARRATIVE_MODES["off"]
    assert op.allowed_in(forced, "coach_narratives", cat.ON_DEMAND) is on_demand


def test_profile_modes_apply_and_a_modes_entry_overrides_them():
    lean = _state(profile="LEAN")
    assert lean.mode_on("coach_narratives") == "consolidated" and lean.mode_on("coach_daily_reaction") == "off"
    overridden = _state(profile="LEAN", modes={"coach_daily_reaction": {"mode": "on"}})
    assert overridden.mode_on("coach_daily_reaction") == "on" and overridden.mode_on("coach_narratives") == "consolidated"
    # an explicit master overrides the profile's
    assert _state(profile="PRESERVATION", scheduled_ai_except_extractors="on").scheduled_ai_except_extractors == "on"
    assert _state(profile="PRESERVATION").scheduled_ai_except_extractors == "off"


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
    assert (during.scheduled_ai_except_extractors, during.exceptions) == ("off", ("chronicle",))
    assert (after.profile, after.scheduled_ai_except_extractors, after.on_demand_ai, after.exceptions) == ("BALANCED", "on", "on", ())
    assert after.mode_on("coach_narratives") == "weekly" and after.mode_on("coach_daily_reaction") == "off"
    assert after.mode_on("coach_narratives", "2026-03-20") == "off"
    assert op.narrative_mode_in(after, "2026-03-20").paused is True and op.narrative_mode_in(after, "2026-04-01").weekdays == (0,)
    assert after.mode_on("chronicle", "2026-03-20") == "on" and after.mode_on("chronicle") == "on"
    assert after.history["chronicle"] == (("", "on"),), "an unchanged mode gains no history entry"


def test_a_pause_by_the_master_switch_is_dated_like_a_pause_by_mode():
    """The narratives' own mode stays `full`; the master is what stops them. Days before it, inside
    it and after it expired must each answer as they ran."""
    doc = {
        "scheduled_ai_except_extractors": "off",
        "switches_since": "2026-03-02",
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


def _paused(state, *days):
    return [op.narrative_mode_in(state, day).paused for day in days]


def test_an_emergency_stop_keeps_the_history_that_was_already_there():
    """Weekly from 2 March, all AI off on 8 March: the weeks before the stop stay weekly."""
    weekly = {"coach_narratives": {"mode": "weekly", "since": "2026-03-02", "prev": "full"}}
    state = _state(all_ai="off", modes=weekly, change={**CHANGE, "made_at": "2026-03-08T20:00:00Z"})
    assert op.narrative_mode_in(state, "2026-03-01").weekdays == (0, 3)
    assert op.narrative_mode_in(state, "2026-03-07").weekdays == (0,)
    assert _paused(state, "2026-03-08", None) == [True, True]


@pytest.mark.parametrize("profile", sorted(cat.PROFILES))
def test_an_emergency_stop_under_any_profile_leaves_earlier_days_alone(profile):
    """No narrative entry, so nothing says when the profile's own mode began: the day of the change."""
    doc = {"v": 1, "profile": profile, "all_ai": "off", "change": {**CHANGE, "made_at": "2026-03-08T20:00:00Z"}}
    assert op.validate(doc) == []
    state = op.resolve(doc, NOW)
    assert op.narrative_mode_in(state, "2026-03-07").weekdays == (0, 3) and state.mode_on("coach_narratives", "2026-03-07") == "full"
    assert _paused(state, "2026-03-08", None) == [True, True]


@pytest.mark.parametrize("made_at", ["yesterday", "2026-03-08", "2026-13-45T00:00:00Z"])
def test_an_emergency_stop_with_no_usable_date_rewrites_no_past_day(made_at):
    doc = {"v": 1, "profile": "FULL", "all_ai": "off", "change": {**CHANGE, "made_at": made_at}}
    assert op.validate(doc) == [], "an emergency document is never refused over a date"
    state = op.resolve(doc, NOW)
    assert op.still_running(state) == {cat.SCHEDULED: (), cat.ON_DEMAND: ()}
    assert _paused(state, "2025-12-01", "2026-03-09", "2026-03-10", None) == [False, False, True, True]
    # a bad `switches_since` does not refuse it either
    assert op.validate({**doc, "switches_since": "March"}) == []


@pytest.mark.parametrize("switch", [{"scheduled_ai_except_extractors": "off"}, {"profile": "PRESERVATION"}, {"all_ai": "off"}])
def test_a_switch_with_a_future_since_reports_what_it_refuses(switch):
    """The mode changes on the 20th, but the switch stops the narratives now: the report must say so."""
    later = {"coach_narratives": {"mode": "off", "since": "2026-03-20", "prev": "full"}}
    state = _state(modes=later, change={**CHANGE, "made_at": "2026-03-05T18:00:00Z"}, **switch)
    assert op.allowed_in(state, "coach_narratives", cat.SCHEDULED) is False
    assert _paused(state, "2026-03-04", "2026-03-05", "2026-03-10", "2026-03-20", None) == [False, True, True, True, True]


def test_a_switch_is_never_dated_later_than_the_day_it_is_read():
    for late in ({"switches_since": "2026-05-01"}, {"change": {**CHANGE, "made_at": "2026-05-01T18:00:00Z"}}):
        assert _paused(_state(scheduled_ai_except_extractors="off", **late), "2026-03-09", "2026-03-10") == [False, True], late


def test_a_later_edit_keeps_the_switch_day_with_switches_since():
    edited = {"change": {**CHANGE, "made_at": "2026-03-09T18:00:00Z"}, "scheduled_ai_except_extractors": "off"}
    assert _paused(_state(**edited), "2026-03-05") == [False]
    assert _paused(_state(**edited, switches_since="2026-03-02"), "2026-03-01", "2026-03-05") == [False, True]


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


# ── the stop a caller sees ───────────────────────────
def test_a_profile_stop_is_a_budget_stop_to_existing_callers():
    assert issubclass(op.ProfilePaused, budget_guard.BudgetExceeded)
    with pytest.raises(budget_guard.BudgetExceeded):
        raise op.ProfilePaused("coach_narratives")
