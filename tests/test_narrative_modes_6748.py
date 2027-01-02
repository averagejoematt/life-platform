"""tests/test_narrative_modes_6748.py — the five coach-narrative modes change behaviour by parameter alone (#6748).

Held here, every row synthetic and every clock fixed:

  * the cadence answers for the day it is ASKED about, under the mode in force on that day;
  * each job of the key returns before it reads or calls anything on a paused day, and runs on any other;
  * an on-demand run is accepted only where the mode accepts it, sends nothing, and never touches the brief's own lease;
  * an ask does not lapse, or age, through a pause, and a later edit of the parameter cannot make it age at once;
  * a page shows the newer of the last narrative and the weekly brief, under its own date, and never goes empty;
  * a monitor reports a pause as paused: not failed, and not green;
  * with the parameter absent, none of the above changes anything.

The 60-day walk through a pause and back is `tests/test_narrative_pause_restore_60d.py`.
"""

from __future__ import annotations

import datetime as dt
import logging
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "lambdas", ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from ai import operating_profile as op, operating_profile_catalogue as cat  # noqa: E402
from coach import (
    coach_moves_sheet,
    commitment_grading as cg,
    narrative_cadence as nc,
    narrative_pause_record as npr,
    narrative_run,
    narrative_stop,
)  # noqa: E402
from content import recap_data, story_dossier  # noqa: E402
from narrative_mode_fakes import DayTable, Profile, document  # noqa: E402
from test_narrative_stop_6395 import (  # noqa: E402,F401 — `site` is a fixture
    NARRATIVE_TEXT,
    READ_NEW,
    Table,
    _analysis,
    _brief,
    _dashboard,
    _narrative,
    _no_leak,
    _sleep_card,
    site,
)

PAUSED = ("consolidated", "on_demand", "off")
LOG = logging.getLogger("test-6748")

MON, TUE, THU, SUN = "2026-12-07", "2026-12-08", "2026-12-10", "2026-12-13"


@pytest.fixture
def profile(monkeypatch):
    p = Profile(monkeypatch)
    p.set_day(THU)
    return p


# ── the cadence ─────────────────────────────────────────────────────────────────────────────────
def _days(start, n):
    first = dt.date.fromisoformat(start)
    return [(first + dt.timedelta(days=i)).isoformat() for i in range(n)]


def test_each_mode_writes_on_its_own_days_from_the_day_it_starts(profile):
    """Mutation: `_weekdays` ignoring the mode reds `weekly` and the three paused modes."""
    week = _days(MON, 7)
    got = {}
    for mode in cat.NARRATIVE_MODES:
        profile.write(document(mode, since="2026-12-01"))
        got[mode] = [d for d in week if nc.is_narrative_day(d)]
    assert got == {"full": [MON, THU], "weekly": [MON], "consolidated": [], "on_demand": [], "off": []}


def test_absent_or_invalid_is_full_and_nothing_is_ever_paused(profile, monkeypatch):
    for raw in (None, "{}", "not json"):
        if raw is None:
            profile.write(None)
        else:
            monkeypatch.setattr(profile, "get_parameter", lambda raw=raw, **_k: {"Parameter": {"Value": raw}})
            profile.set_day(THU)
        assert [d for d in _days(MON, 7) if nc.is_narrative_day(d)] == [MON, THU]
        assert nc.max_gap_days() == 4 and nc.describe() == "Monday and Thursday"
        for d in _days("2026-11-30", 21):
            assert not nc.paused(d) and not nc.standing_down(d) and nc.last_paused_day(d) is None and nc.paused_since(d) == ""
            assert not narrative_stop.reads_weekly_brief(d)
            assert nc.skip_while_paused(d, LOG, "synthetic") is None


def test_a_past_day_keeps_the_mode_it_ran_under(profile):
    """Paused since Tuesday: Monday was still a narrative day, and a monitor asked about it says so."""
    profile.write(document("off", since=TUE))
    assert nc.is_narrative_day(MON) and not nc.paused(MON)
    assert nc.paused(TUE) and not nc.is_narrative_day(THU)
    profile.write(document("full", since=THU, prev="off"))
    assert nc.paused(TUE) and not nc.paused(THU) and nc.is_narrative_day(THU)


def test_standing_down_ends_on_the_first_narrative_day_after_the_pause(profile):
    """Resumed on a Friday: Friday to Sunday still have no narrative; Monday does."""
    profile.write(document("full", since="2026-12-11", prev="consolidated"))
    assert [d for d in _days(TUE, 9) if nc.standing_down(d)] == _days(TUE, 6)
    assert not nc.standing_down("2026-12-14") and not nc.standing_down("2027-06-01")


def test_a_switch_that_stops_the_narratives_reads_as_a_pause_with_or_without_the_chronicle_exception(profile):
    profile.write(document("full", since=MON, scheduled_ai_except_extractors="off"))
    assert nc.paused(THU) and not nc.is_narrative_day(THU)
    profile.write(document("full", since=MON, scheduled_ai_except_extractors="off", exceptions=["chronicle"]))
    assert nc.paused(THU) and op.allowed("chronicle") and not op.allowed("coach_narratives")


def test_all_ai_off_pauses_from_the_day_it_was_made_and_leaves_earlier_weeks_alone(profile):
    doc = {k: v for k, v in document(since=TUE).items() if k != "modes"}
    profile.write({**doc, "all_ai": "off"})
    assert nc.paused(THU) and nc.is_narrative_day(MON) and not nc.paused(MON) and nc.is_narrative_day("2026-11-30")


def test_a_switch_is_dated_by_its_own_day_and_an_undated_document_is_refused(profile):
    """A mode set weeks ago and a switch thrown on Wednesday are two dates. Mutation: date the stop by the mode's `since`
    and Monday, which ran, reads as paused."""
    profile.write(document("weekly", since="2026-11-30", scheduled_ai_except_extractors="off", switches_since="2026-12-09"))
    assert nc.is_narrative_day(MON) and not nc.paused(TUE) and nc.paused(THU) and nc.paused_since(THU) == "2026-12-09"
    undated = document("off", since=TUE)
    undated["change"]["made_at"] = "some time on Tuesday"
    assert op.validate(undated), "a change with no usable instant must be refused"


def test_a_pause_planned_for_a_later_day_changes_nothing_until_that_day(profile):
    """Expected (the cadence a monitor reads) and refused (the gate a run meets) must turn on the same day."""
    profile.write(document("off", since="2026-12-14"))
    for day, paused in ((THU, False), (SUN, False), ("2026-12-14", True), ("2026-12-17", True)):
        profile.set_day(day)
        assert nc.paused(day) is paused and op.allowed("coach_narratives") is not paused
        assert (nc.skip_while_paused(day, LOG, "synthetic") is not None) is paused
    profile.set_day(THU)
    assert nc.last_paused_day(THU) is None and not nc.standing_down(THU) and narrative_stop.stand_in(_Untouchable(), "x", None) is None


def test_a_failed_read_does_not_lift_a_pause(profile, monkeypatch):
    profile.write(document("off", since=TUE))
    assert nc.paused(THU)
    monkeypatch.setattr(profile, "get_parameter", MagicMock(side_effect=RuntimeError("synthetic outage")))
    profile.set_day(THU)
    assert nc.paused(THU)


def test_an_expired_pause_keeps_its_days_and_resumes_by_itself(profile):
    doc = document("off", since=MON, until="2026-12-12T08:00:00Z", revert={"profile": "FULL"})
    profile.write(doc)
    assert nc.paused(THU)
    profile.set_day(SUN)
    assert nc.paused(THU) and not nc.paused(SUN) and nc.last_paused_day(SUN) == "2026-12-11"
    assert nc.standing_down(SUN) and nc.is_narrative_day("2026-12-14")


def test_the_log_line_and_the_neighbours_never_raise_around_a_pause(profile):
    """Mutation: `.isoformat()` on a missing neighbour raises, and the brief would lose its AI stage."""
    for mode in PAUSED:
        profile.write(document(mode, since=TUE))
        assert "paused (since 2026-12-08" in nc.skip_line(THU) and nc.describe() == "on no day" and nc.max_gap_days() == 4
        assert nc.next_narrative_day(THU) is None and nc.last_narrative_day("2026-12-20") is None
    profile.write(document("full", since="2026-12-25", prev="off"))
    assert "before a pause" in nc.skip_line("2026-12-26")
    profile.write(document("weekly", since="2026-11-30"))
    assert nc.max_gap_days() == 7 and nc.describe() == "Monday" and "Last written 2026-12-07, next 2026-12-14" in nc.skip_line(THU)


def test_the_paused_spans_merge_skip_an_empty_change_and_stay_open():
    def spans(*entries):
        return op.narrative_pauses_in(op.State(**{**op.DEFAULT.__dict__, "scheduled_narratives": entries}))

    assert spans(("", "full")) == ()
    assert spans(("", "full"), (MON, "off")) == ((MON, ""),)
    assert spans(("", "off"), (MON, "full")) == (("", "2026-12-06"),)
    assert spans(("", "full"), (MON, "off"), (THU, "consolidated"), (SUN, "weekly")) == ((MON, "2026-12-12"),)
    assert spans(("", "full"), (MON, "off"), (MON, "full")) == ()


# ── the producers ───────────────────────────────────────────────────────────────────────────────
class _Untouchable:
    def __getattr__(self, name):
        raise AssertionError(f"a paused run reached the table ({name})")


def _jobs():
    from coach import coach_history_summarizer as summarizer, inter_coach_dialogue_lambda as dialogue, voice_fidelity_harness as voice

    return [
        (summarizer, {}),
        (summarizer, {"mode": "event_stance_refresh", "coach_id": "sleep_coach"}),
        (dialogue, {}),
        (voice, {}),
    ]


def test_every_other_job_of_the_key_stops_before_any_read(profile, monkeypatch):
    """Sunday compression, the stance refresh, the dispute, the voice harness. Mutation: remove any one gate."""
    from ai import budget_guard

    monkeypatch.setattr(budget_guard, "current_tier", lambda: pytest.fail("a paused run read the budget tier"))
    for mode in PAUSED:
        profile.write(document(mode, since=MON))
        for module, event in _jobs():
            monkeypatch.setattr(module, "table", _Untouchable())
            monkeypatch.setattr(module, "pacific_today", lambda: SUN)
            out = module.lambda_handler(dict(event), None)
            assert (out["statusCode"], out["skipped"], out["since"]) == (200, "narratives_paused", MON), (module.__name__, event)


def test_the_same_jobs_run_when_nothing_is_paused(profile, monkeypatch):
    """The control: the same untouchable table is reached, so the test above cannot pass for another reason."""
    from ai import budget_guard

    monkeypatch.setattr(budget_guard, "current_tier", lambda: 0)
    for doc in (None, document("weekly", since=MON)):
        profile.write(doc)
        for module, event in _jobs():
            reached = MagicMock(side_effect=AssertionError("reached"))
            table = MagicMock(get_item=reached, query=reached)
            monkeypatch.setattr(module, "table", table)
            monkeypatch.setattr(module, "pacific_today", lambda: SUN)
            try:
                out = module.lambda_handler(dict(event), None)
            except AssertionError:
                out = {}
            assert reached.called and out.get("skipped") != "narratives_paused", (module.__name__, event)


def test_the_weekly_brief_and_the_prediction_round_keep_their_own_switches(profile, monkeypatch):
    from coach import coach_history_summarizer as summarizer, public_brief, structured_round_door

    profile.write(document("off", since=MON))
    monkeypatch.setattr(public_brief, "handle_event", lambda *_a: "brief ran")
    monkeypatch.setattr(structured_round_door, "handle_event", lambda *_a: "round ran")
    assert summarizer.lambda_handler({"mode": "public_brief"}, None) == "brief ran"
    assert summarizer.lambda_handler({"mode": "structured_round"}, None) == "round ran"


def test_the_daily_reaction_is_a_separate_control(profile):
    """Mutation: give the reaction the narratives' key and one of the two halves reds."""
    for mode in cat.NARRATIVE_MODES:
        profile.write(document(mode, since=MON))
        assert op.allowed("coach_daily_reaction") is True
    doc = document("full", since=MON)
    doc["modes"]["coach_daily_reaction"] = {"mode": "off"}
    profile.write(doc)
    assert op.allowed("coach_daily_reaction") is False
    assert nc.is_narrative_day(THU) and op.allowed("coach_narratives")
    source = (ROOT / "lambdas/compute/coach_daily_reflection_lambda.py").read_text(encoding="utf-8")
    assert "narrative_cadence" not in source and "OUTPUT#" not in source


# ── on demand ───────────────────────────────────────────────────────────────────────────────────
def test_only_an_exact_true_asks_for_an_on_demand_run():
    assert narrative_run.requested({"narratives_on_demand": True})
    for other in ({}, {"narratives_on_demand": "true"}, {"narratives_on_demand": 1}, {"narratives_on_demand": None}):
        assert not narrative_run.requested(other)


def test_the_modes_that_accept_an_on_demand_run(profile):
    accepted = []
    for mode in cat.NARRATIVE_MODES:
        profile.write(document(mode, since=MON))
        if narrative_run.refusal(LOG) is None:
            accepted.append(mode)
    assert sorted(accepted) == ["full", "on_demand", "weekly"]
    profile.write(document("on_demand", since=MON, on_demand_ai="off"))
    assert narrative_run.refusal(LOG)["skipped"] == "operating_profile"


def test_a_refused_request_ends_the_brief_handler_before_it_reads_anything(profile, monkeypatch):
    import daily_brief_lambda as brief

    monkeypatch.setattr(brief, "table", _Untouchable())
    monkeypatch.setattr(brief, "_init_output_writers", lambda: None)  # it would hand the stand-in table to a shared module
    monkeypatch.setattr(brief, "fetch_profile", lambda: pytest.fail("a refused run read the profile row"))
    for mode in ("consolidated", "off"):
        profile.write(document(mode, since=MON))
        out = brief.lambda_handler({"narratives_on_demand": True}, None)
        assert (out["skipped"], out["mode"]) == ("operating_profile", mode)


class _Hold:
    reason = "synthetic"


def _coaches(on_call=lambda: None, **results):
    """An `ai_calls` stand-in: seven coaches that answer "text" unless told otherwise."""
    calls = MagicMock(CoachHold=_Hold)
    for name in ("sleep", "nutrition", "mind", "physical", "glucose", "labs", "explorer"):
        getattr(calls, f"call_{name}_coach_v2").side_effect = lambda *_a, name=name: (on_call(), results.get(name, "text"))[1]
    return calls


def _request(table, calls, day=THU, force=False, client=None):
    return narrative_run.run_on_demand(
        {}, {}, day=day, table=table, ai_calls=calls, lambda_client_factory=client or MagicMock(), persist=True, force=force, logger=LOG
    )


def _ran(calls):
    return calls.call_sleep_coach_v2.call_count


def _scheduled(table, day=THU):
    return bool(narrative_run.scheduled_roster([("sleep", None, "Sleep")], table, day, dry_run=False, logger=LOG))


def test_an_on_demand_run_writes_today_only_and_reports_what_it_held():
    client = MagicMock()
    out = _request(DayTable([]), _coaches(labs=_Hold()), client=client)
    assert out["narratives_on_demand"] == THU and out["held"] == ["labs"] and len(out["written"]) == 6
    (invoke,) = client.return_value.invoke.call_args_list
    assert invoke.kwargs["FunctionName"] == "coach-ensemble-digest" and THU in invoke.kwargs["Payload"].decode()


def test_a_second_request_for_the_day_is_refused_unless_it_is_forced(monkeypatch):
    """However long after: the row, not its lease, is what refuses."""
    clock = [1_000_000]
    monkeypatch.setattr(narrative_run.time, "time", lambda: clock[0])
    table, calls = DayTable([]), _coaches()
    assert _request(table, calls)["written"] and _ran(calls) == 1
    for later in (1, narrative_run.LEASE_S + 1, 12 * 3600):
        clock[0] = 1_000_000 + later
        assert _request(table, calls) == {"statusCode": 200, "skipped": "already_claimed", "day": THU}
    assert _ran(calls) == 1
    assert _request(table, calls, force=True)["written"] and _ran(calls) == 2
    assert _request(table, calls, day=MON)["written"], "another day is another claim"


def test_a_request_and_the_scheduled_roster_never_overlap(monkeypatch):
    clock = [1_000_000]
    monkeypatch.setattr(narrative_run.time, "time", lambda: clock[0])
    # the request is running: the scheduled stage gives way, and so does a second request, forced or not
    table, seen = DayTable([]), []
    other = _coaches()
    during = _coaches(on_call=lambda: seen.append((_scheduled(table), "skipped" in _request(table, other, force=True))))
    assert _request(table, during)["written"] and set(seen) == {(False, True)} and _ran(other) == 0
    assert _scheduled(table), "a finished request does not stop the scheduled narratives"
    # the scheduled roster holds the day: no request runs beside it, forced or not; after its lease only a forced one
    for force in (False, True):
        assert _request(table, other, force=force)["skipped"] == "already_claimed"
    clock[0] += narrative_run.LEASE_S + 1
    assert _request(table, other)["skipped"] == "already_claimed" and _ran(other) == 0
    assert _request(table, other, force=True)["written"]


def test_a_killed_or_failed_run_does_not_hold_the_day(monkeypatch):
    clock = [1_000_000]
    monkeypatch.setattr(narrative_run.time, "time", lambda: clock[0])
    table = DayTable([])
    assert _scheduled(table) and _scheduled(table), "the brief's own retry writes its narratives"
    table = DayTable([])
    assert narrative_run.claim(table, THU, narrative_run.REQUEST, dry_run=False, logger=LOG)  # killed: never released
    assert not _scheduled(table)
    clock[0] += narrative_run.LEASE_S + 1
    assert _scheduled(table)
    table, broken = DayTable([]), MagicMock()
    broken.return_value.invoke.side_effect = KeyboardInterrupt  # not an Exception: nothing on the way catches it
    with pytest.raises(KeyboardInterrupt):
        _request(table, _coaches(), client=broken)
    assert _scheduled(table), "a request that raised has released the day"


def test_when_the_claim_cannot_be_written_the_schedule_runs_and_a_request_does_not():
    table, calls = DayTable([]), _coaches()
    table.fail = lambda op, _kw: op == "put_item"
    assert _scheduled(table)
    assert _request(table, calls, force=True)["skipped"] == "already_claimed" and _ran(calls) == 0


def test_a_day_without_a_roster_claims_nothing():
    assert narrative_run.scheduled_roster([], _Untouchable(), THU, dry_run=False, logger=LOG) == []


# ── asks ────────────────────────────────────────────────────────────────────────────────────────
def _ask(created, **extra):
    row = {"pk": "COACH#sleep_coach", "sk": "COMMITMENT#c1", "commitment_id": "c1", "coach_id": "sleep_coach"}
    return {**row, "created_date": created, "window_days": 7, "status": "pending", "text": "synthetic ask", **extra}


def _grade(table, asks, day):
    """One daily grading run, as the evaluator makes it. Returns {id: status} of what it changed."""
    applied = {}
    cg.evaluate(
        asks,
        day,
        {},
        directional=lambda *_a: pytest.fail("no machine check here"),
        observations=lambda *_a: 0,
        update_status=lambda c, status, _reason, _today: applied.update({c["sk"]: status}),
        min_observations=3,
        expiry_multiplier=2,
        logger=LOG,
        pauses=npr.record(table, day, LOG),
    )
    cg.write_tally(table, asks, applied, day, LOG)
    return applied


def test_an_ask_lapses_on_the_day_it_always_did_when_nothing_was_paused(profile):
    table, ask = DayTable([]), _ask("2026-03-02")
    lapsed = [d for d in _days("2026-03-02", 20) if _grade(table, [ask], d)]
    assert lapsed[0] == "2026-03-17"  # 15 days: past twice its 7-day window
    assert (npr.PK, npr.SK) not in table.store


def test_a_pause_closes_no_ask_and_its_age_resumes_where_it_stopped(profile):
    """Mutation: drop `- paused_days` and the ask lapses inside the pause."""
    table, ask = DayTable([]), _ask("2026-03-02")
    for d in _days("2026-03-02", 8):
        assert _grade(table, [ask], d) == {}
    profile.write(document("off", since="2026-03-10"))
    for d in _days("2026-03-10", 40):
        assert _grade(table, [ask], d) == {}
    profile.write(document("full", since="2026-04-20", prev="off"))  # a Monday: the first narrative day
    table.store[("COACH#sleep_coach", "OUTPUT#2026-04-20#daily_brief")] = {"pk": "COACH#sleep_coach", "sk": "OUTPUT#2026-04-20#daily_brief"}
    lapsed = [d for d in _days("2026-04-19", 20) if _grade(table, [ask], d)]
    assert lapsed[0] == "2026-04-27"  # 8 days before the pause + 7 after it: the 15 of the test above


def test_a_later_edit_of_the_parameter_cannot_age_an_ask_all_at_once(profile):
    """The parameter remembers one change back. Mutation: derive the days from it alone and this ask lapses at once."""
    table, ask = DayTable([]), _ask("2026-03-02")
    _grade(table, [ask], "2026-03-02")
    profile.write(document("off", since="2026-03-03"))
    for d in _days("2026-03-03", 60):
        _grade(table, [ask], d)
    profile.write(document("full", since="2026-05-04", prev="off"))
    _grade(table, [ask], "2026-05-04")
    profile.write(document("weekly", since="2026-05-05", prev="full"))  # the pause is gone from the parameter
    assert nc.last_paused_day("2026-05-05") is None
    assert _grade(table, [ask], "2026-05-05") == {}
    assert len(table.store[(npr.PK, npr.SK)][npr.DAYS_FIELD]) >= 60


def test_a_check_against_data_keeps_its_own_clock_through_a_pause(profile):
    """A pause changes none of the evidence a machine check reads, so it is graded as it would have been."""
    got = []
    for doc in (None, document("off", since="2026-03-03")):
        profile.write(doc)
        ask, seen = _ask("2026-03-02", action_check={"metric": "hrv", "direction": "up"}), {}
        cg.evaluate(
            [ask],
            "2026-03-20",
            {},
            directional=lambda *_a: {"status": "refuted", "reason": "synthetic"},
            observations=lambda *_a: 9,
            update_status=lambda c, status, _r, _t, seen=seen: seen.update({c["sk"]: status}),
            min_observations=3,
            expiry_multiplier=2,
            pauses=npr.record(DayTable([]), "2026-03-20", LOG),
        )
        got.append(seen)
    assert got[0] == got[1] and got[0], got


# ── the readers ─────────────────────────────────────────────────────────────────────────────────
def _paused_rows():
    return [_narrative("sleep_coach", "2026-12-03"), _brief("sleep_coach", MON, READ_NEW)]


def test_during_a_pause_the_newer_of_the_narrative_and_the_brief_is_served_with_its_date(profile, monkeypatch, site):  # noqa: F811
    profile.write(document("consolidated", since="2026-12-04"))
    body, _raw = _analysis(monkeypatch, _paused_rows())
    assert body["analysis"] == READ_NEW and body["generated_at"] == f"{MON}T17:00:00+00:00"
    assert body["regeneration_paused"] is True and body["regeneration_paused_reason"] == "operating_mode"
    _no_leak(body)
    board, _raw = _dashboard(monkeypatch, _paused_rows())
    card = _sleep_card(board)
    assert card["position_summary"] == READ_NEW and card["analysis_generated_at"] == f"{MON}T17:00:00+00:00"
    assert board["regeneration_paused"] is True and board["regeneration_paused_reason"] == "operating_mode"


def test_with_no_brief_the_last_narrative_stays_up_under_its_own_date(profile, monkeypatch, site):  # noqa: F811
    profile.write(document("off", since="2026-12-04"))
    body, _raw = _analysis(monkeypatch, [_narrative("sleep_coach", "2026-12-03")])
    assert body["analysis"] == NARRATIVE_TEXT and body["generated_at"] == "2026-12-03T17:00:00+00:00"
    assert body["regeneration_paused_reason"] == "operating_mode"


def test_a_narrative_asked_for_during_a_pause_is_the_one_shown(profile, monkeypatch, site):  # noqa: F811
    profile.write(document("on_demand", since="2026-12-04"))
    body, _raw = _analysis(monkeypatch, [_narrative("sleep_coach", "2026-12-09"), _brief("sleep_coach", MON, READ_NEW)])
    assert body["analysis"] == NARRATIVE_TEXT


def test_the_first_narrative_after_a_pause_replaces_the_brief(profile, monkeypatch, site):  # noqa: F811
    profile.write(document("full", since="2026-12-08", prev="off"))  # Thursday is the first narrative day
    rows = [*_paused_rows(), _narrative("sleep_coach", THU)]
    body, _raw = _analysis(monkeypatch, rows)
    assert body["analysis"] == NARRATIVE_TEXT and body["generated_at"].startswith(THU)
    assert body["regeneration_paused"] is False and "regeneration_paused_reason" not in body


def test_when_the_budget_holds_the_reads_the_reason_is_not_the_mode(profile, monkeypatch, site):  # noqa: F811
    from ai import budget_guard

    monkeypatch.setattr(budget_guard, "current_tier", lambda: 2)
    for doc in (None, document("off", since=MON)):
        profile.write(doc)
        body, _raw = _analysis(monkeypatch, _paused_rows())
        assert body["regeneration_paused"] is True and "regeneration_paused_reason" not in body


def test_the_week_bounded_readers_take_the_brief_of_their_week(profile, monkeypatch):
    import coach_panel_podcast_lambda as panel

    profile.write(document("off", since="2026-12-04"))
    table = Table([_narrative("physical_coach", "2026-12-03"), _brief("physical_coach", MON, READ_NEW)])
    line = recap_data.coach_line(table, "2026-12-09", "session", coach_order=("physical_coach",))
    assert line == (READ_NEW, f"COACH#physical_coach|PUBLIC_BRIEF#{MON}", "ok")
    (entry,) = story_dossier._coaches(table, {"start": "2026-12-03", "end": "2026-12-09"}, {})
    assert (entry["latest_public_summary"], entry["latest_date"]) == (READ_NEW, MON)
    assert coach_moves_sheet._positions(table, ["physical_coach"])["physical_coach"]["as_of"] == MON
    monkeypatch.setattr(panel, "table", table)
    assert panel._coach_latest("physical_coach", "2026-12-09") == {"summary": READ_NEW, "themes": []}
    # A week before the pause is still told from its own narratives.
    (entry,) = story_dossier._coaches(table, {"start": "2026-11-27", "end": "2026-12-03"}, {})
    assert entry["latest_date"] == "2026-12-03"


def test_a_withheld_brief_never_stands_in(profile):
    from test_narrative_stop_6395 import PRIVATE_PROV

    profile.write(document("off", since="2026-12-04"))
    table = Table([_brief("sleep_coach", MON, READ_NEW, prov=PRIVATE_PROV)])
    assert narrative_stop.stand_in(table, "sleep_coach", None) is None


# ── the monitors ────────────────────────────────────────────────────────────────────────────────
def _deadman(cycles, day):
    from operational import ensemble_digest_qa as edq
    from operational.qa_check import CONTENT_TRUTH, Check

    table = Table([{"pk": "ENSEMBLE#digest", "sk": f"CYCLE#{c}"} for c in cycles])
    moment = dt.datetime.fromisoformat(f"{day}T20:30:00+00:00")
    return edq.check_ensemble_digest_liveness(table, Check, CONTENT_TRUTH, lambda: moment)[0]


@pytest.fixture
def old_genesis(monkeypatch):
    from operational import ensemble_digest_qa as edq

    monkeypatch.setattr(edq, "EXPERIMENT_START_DATE", "2026-01-01")


def test_the_digest_dead_man_says_paused_and_still_judges_the_days_before(profile, old_genesis):
    """Mutation: `c.ok` in place of `c.pause` reds the first half; judging by today's mode reds the second."""
    profile.write(document("off", since=TUE))
    quiet = _deadman([MON], "2026-12-20")
    assert quiet.paused and quiet.passed and "paused (since 2026-12-08)" in quiet.message
    landed = _deadman([MON], "2026-12-09")
    assert landed.paused and MON in landed.message
    hole = _deadman([], "2026-12-09")  # Monday ran under `full` and has no row
    assert hole.passed is False and MON in hole.message


def test_the_digest_dead_man_is_itself_again_once_narratives_resume(profile, old_genesis):
    profile.write(document("full", since=TUE, prev="off"))
    assert _deadman([], "2026-12-09").paused  # the first is due on Thursday
    assert _deadman([], THU).passed is False
    done = _deadman([THU], THU)
    assert done.passed and not done.paused


def test_the_read_freshness_check_says_paused_only_for_the_operating_mode():
    from operational.coach_read_freshness_qa import assess

    board = {"regeneration_paused": True, "coaches": [{"coach_id": "sleep_coach"}]}
    assert assess({**board, "regeneration_paused_reason": "operating_mode"})[0] == "paused"
    assert assess(board)[0] == "ok"  # the budget pause, exactly as before


def test_the_sentinel_names_the_pause_in_its_record_and_digest(profile, monkeypatch):
    from operational import coherence_sentinel_lambda as sentinel

    monkeypatch.setattr(sentinel, "_today", lambda: THU)
    assert "coach_narratives" not in sentinel.build_record([], None, "", "ok") and "⏸" not in sentinel._digest([], None)
    profile.write(document("off", since=TUE))
    assert sentinel.build_record([], None, "", "ok")["coach_narratives"] == "paused since 2026-12-08"
    assert "⏸ coach narratives paused since 2026-12-08" in sentinel._digest([], None)


def test_the_gradable_share_gauge_stands_down_with_the_narratives(profile):
    from coach.evaluator_helpers import _narratives_retired

    assert _narratives_retired(THU) is False
    profile.write(document("off", since=TUE))
    assert _narratives_retired(THU) is True and _narratives_retired(MON) is False
