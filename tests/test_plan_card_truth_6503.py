"""tests/test_plan_card_truth_6503.py — the plan card says the engine's truth (#6503).

The owner's QA of the 2026-12-02 coach chat found three plan-card lines the engine never said:

  1. CARDIO REASON — the card invented "no cardio because the lifting fills the session cap"; the engine had dropped the
     week's hard dose on a short night. The decision is now one structured field (`training.cardio_reason`: a closed
     `kind` + the plain `line`), recorded by `live_program.cardio_fit`, carried on the draft's pick and served by
     `plan_next_session` (stage 2 `cardio_reason`).
  2. NO DELOAD PROPOSAL — owner ruling 2 (2026-11-30): deloads are owner-only, no proposals. The summary, the coach
     context and the packet carry only HIS recorded word (`deload_word.owner_view`). A grip / hand / equipment pain note
     no longer counts as a deload trigger (the classifier itself is #6467's).
  3. ONE PACE + THE DATA GAP — the deficit advocate, the packet and the coach context read THE pace (the Sunday
     check-in's 28-day read through `training.pace`), never a 7- or 14-day rate against the band; with fewer complete
     food logs than the check-in needs, the line is "food not logged since <date> — log it" and nothing is concluded.

Every value here is synthetic. Pure: no AWS (each read seam is stubbed).
"""

from __future__ import annotations

import os
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "lambdas"))
sys.path.insert(0, str(REPO))
os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("TABLE_NAME", "test-table")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

from health import nutrition_critics as nc  # noqa: E402
from training import deload_word, live_program as lp, weekly_checkin as wc  # noqa: E402

from mcp import plan_summary as ps  # noqa: E402

BAND = {"floor_lb_wk": 2.0, "ceiling_lb_wk": 2.5, "source": "synthetic"}


# ── 1. the cardio reason ─────────────────────────────────────────────────────────────────
@pytest.fixture
def fit_seams(monkeypatch):
    """The live fit with its library reads stubbed: the menu's machine is available, the host is upper-volume."""
    from training import live_balance, live_shape, live_week, selection_engine

    monkeypatch.setattr(selection_engine, "load_library_failsoft", lambda: {})
    monkeypatch.setattr(live_balance, "cardio_machine", lambda menu, lib: (menu, []))
    monkeypatch.setattr(lp, "live_rulings_hosts", lambda live: ["upper_volume"])
    monkeypatch.setattr(live_shape, "walk_prompt", lambda live, minutes=0: [])
    monkeypatch.setattr(live_week, "cardio_progress", lambda kind, live, minutes: (20, []))


def _live(**over):
    base = {"role": "upper_volume", "action": "hold", "state": "ok", "strain": [], "tripwire": None, "cardio_strain": False}
    base.update(lifting_minutes=50, cap=75, aerobic={"line": "walks tracked apart"}, host="upper_volume", settings={})
    base.update(over)
    return base


def test_a_short_night_drop_records_its_own_reason_not_the_cap(fit_seams):
    live = _live(strain=["sleep"], lifting_minutes=74, settings={"session_cap_includes_cardio": True})
    fitted, _lines = lp.cardio_fit({"kind": "tempo", "machine": "treadmill"}, live)
    assert fitted is None
    reason = live["cardio_reason"]
    assert reason["kind"] == "dropped_strained", reason
    assert "a short night" in reason["line"] and "cap" not in reason["line"]
    assert "deload" not in reason["line"].lower()


def test_every_drop_and_the_cap_have_their_own_kind(fit_seams):
    cases = {
        "dropped_fatigue": _live(action="deload_recommended"),
        "stop_line": _live(tripwire={"tripwire": "synthetic", "lines": ["x"]}),
        "heavy_lower_guard": _live(role="lower_heavy", host="lower_heavy"),
        "not_host_day": _live(role="shoulders_arms"),
        "time_cap": _live(lifting_minutes=70, settings={"session_cap_includes_cardio": True}),
        "served": _live(),
    }
    for kind, live in cases.items():
        lp.cardio_fit({"kind": "tempo", "machine": "treadmill"}, live)
        assert live["cardio_reason"]["kind"] == kind, (kind, live["cardio_reason"])
        assert "deload" not in live["cardio_reason"]["line"].lower()  # ruling 2: never worded as a deload


def test_the_draft_pick_and_the_stage_2_summary_carry_the_reason_verbatim(fit_seams, monkeypatch):
    from training import cardio_menu, cardio_reason, recent_aerobic

    from mcp import draft_standing_constraint as dsc

    monkeypatch.setattr(recent_aerobic, "cardio_pick", lambda layer, arch, d: {"modality": "treadmill"})
    monkeypatch.setattr(recent_aerobic, "legs_loaded", lambda layer: (False, None))
    hist = {"week_kinds": [], "prior_day_kind": None, "last_tempo_or_hills": None, "by_machine": {}}
    monkeypatch.setattr(cardio_menu, "history_context", lambda idx, cat, d: hist)
    monkeypatch.setattr(cardio_menu, "choose_kind", lambda **kw: {"kind": "tempo", "machine": "treadmill", "why": "synthetic"})
    monkeypatch.setattr(dsc, "_catalog", lambda: {})
    block, pick = dsc.cardio_block("2026-12-02", "upper", None, layer={"rows": []}, live=_live(strain=["sleep"]))
    assert block is None and pick["state"] == "live_dropped"
    assert pick["reason"]["kind"] == "dropped_strained"

    class _IR:
        inputs_snapshot = {"cardio_pick": pick}

    assert cardio_reason.of_routine(_IR())["line"] == pick["reason"]["line"]
    summ = ps.summarize({"target_date": "2026-12-02", "constraint_block": {}, "critics": {}, "cardio_reason": pick["reason"]})
    assert summ["cardio_reason"] == pick["reason"]  # verbatim: the chat says this line, never one of its own


# ── 2. no deload proposal ────────────────────────────────────────────────────────────────
ACTIVE = {
    "active": True,
    "reasons": ["pain/soreness note on a drafted lift: Synthetic Row"],
    "proposed_response": {"sets_pct": -40, "days": 7, "loads": "held"},
    "applied": False,
    "applied_on": None,
}
PROPOSAL_KEYS = {"active", "reasons", "proposed_response"}


def test_the_summary_carries_his_word_only_never_a_proposal():
    summ = ps.summarize({"target_date": "2026-12-02", "constraint_block": {"deload_recommendation": ACTIVE}})
    assert "deload_recommendation" not in summ
    assert not PROPOSAL_KEYS & set(summ["deload"]), summ["deload"]
    assert summ["deload"]["applied"] is False


def test_the_coach_context_block_section_carries_his_word_only():
    from training import coach_context as cc

    sec = cc._block_section({"deload_recommendation": ACTIVE, "session": {"deload_recommendation": ACTIVE, "label": "x"}})
    assert not PROPOSAL_KEYS & set(sec["deload_recommendation"])
    assert not PROPOSAL_KEYS & set(sec["session"]["deload_recommendation"])


def test_a_critic_reason_never_carries_the_deload_proposal():
    from coach import critics

    v = critics.deterministic_verdict({"numbers": {}, "flags": [{"severity": "recommend", "metric": "m", "reason": "r", "proposed": {}}]})
    assert "deload" in v["reason"]  # the stored verdict keeps it, for code
    assert "deload" not in ps._verdict(v)["reason"]  # the owner-facing view never shows it


def _pain_row(text):
    return {
        "id": "pain_flag_named_site",
        "state": "tripped",
        "observed": ["Synthetic Pull"],
        "instances": [{"movement": "Synthetic Pull", "notes": [{"date": "2026-11-30", "text": text}]}],
    }


def test_a_grip_note_is_not_a_deload_trigger_but_a_joint_note_is(monkeypatch):
    monkeypatch.setattr(deload_word, "event_signals", lambda d, **kw: {"read": True, "reasons": [], "sources": {}, "unread": []})
    grip = deload_word.for_plan({}, "2026-12-02", [], None, None, [_pain_row("higher effort, mostly the grip hurting")], {})
    assert grip["active"] is False and grip["pain_notes_set_aside"], grip
    joint = deload_word.for_plan({}, "2026-12-02", [], None, None, [_pain_row("grip fine but the elbow hurting")], {})
    assert joint["active"] is True and not joint["pain_notes_set_aside"]


# ── 3. one pace + the data gap ───────────────────────────────────────────────────────────
def _pace(rate28, rate14, se=0.05):
    from mcp import coach_pace

    inputs = {
        "pace28": {"rate_lb_wk": rate28, "rate_se_lb_wk": se, "provisional": False, "window": {"days": 28}},
        "rate14": {"rate_lb_wk": rate14, "rate_se_lb_wk": se, "provisional": False},
        "band": BAND,
    }
    return coach_pace.view(inputs, wc.settings(), "2026-12-01"), inputs


def test_the_coach_pace_is_the_check_ins_own_position():
    view, inputs = _pace(3.1, 1.2)
    assert view["position"] == wc.pace_read(inputs, wc.settings())["position"] == "above"
    assert view["window_days"] == 28 and "above the band" in view["line"]


def _advocate(pace, food=None):
    return nc.build_deficit_advocate_packet(
        {"window_end": "2026-12-01", "intake_kcal_by_day": [1500] * 14, "pace": pace, "food_log": food, "weeks_since_genesis": 9}
    )


def test_a_short_window_under_the_band_never_asks_for_an_audit_when_the_pace_is_above():
    pace, _ = _pace(3.1, 1.2)  # the 14-day rate well under the band, the 28-day pace above it
    p = _advocate(pace)
    assert not [f for f in p["flags"] if f["severity"] == "change"], p["flags"]
    assert p["numbers"]["pace_28d_lb_wk"] == 3.1 and p["numbers"]["pace_position"] == "above"
    v = nc.run({"window_end": "2026-12-01", "intake_kcal_by_day": [1500] * 14, "pace": pace})["verdicts"][0]
    assert v["critic"] == "deficit_advocate" and "AUDIT" not in v["reason"]


def test_two_logged_days_are_a_data_gap_said_as_a_gap_and_nothing_else():
    from mcp import coach_pace

    daily = [
        {"date": "2026-11-26", "log_state": "complete"},
        {"date": "2026-11-27", "log_state": "complete"},
        {"date": "2026-11-28", "log_state": "partial"},
    ]
    gap = coach_pace.food_gap(daily, coach_pace.min_complete_food_logs(), "2026-12-02")
    assert gap["state"] == "data_gap" and gap["line"] == "food not logged since 2026-11-28 — log it"
    pace, _ = _pace(1.2, 1.1)  # below the band on both windows: before #6503, the adherence audit
    p = _advocate(pace, gap)
    assert not [f for f in p["flags"] if f["severity"] == "change"], p["flags"]
    reasons = " ".join(f["reason"] for f in p["flags"])
    assert "food not logged since 2026-11-28 — log it" in reasons and "AUDIT" not in reasons


def test_the_coach_context_tracker_line_is_the_28_day_pace_not_the_week():
    from training import coach_context as cc

    row = {
        "week_start": "2026-11-23",
        "week_end": "2026-11-29",
        "weight": {
            "rate_week": {"value": 0.9, "pct_bodyweight_per_wk": 0.3},
            "band_position_week": "below",
            "rate_4wk": {"value": 3.1, "pct_bodyweight_per_wk": 1.1},
            "pace_4wk": {"position": "above", "tolerance_lb_wk": 0.125},
        },
        "triggers": {},
    }
    text = " ".join(str(v) for _k, v in cc._tracker_rows({"value": row}))
    assert "3.1 lb/wk" in text and "position above" in text
    assert "0.9" not in text and "band position below" not in text


def test_the_packet_reads_the_one_pace_never_the_14_day_loss_rate():
    from mcp import tools_coach_packet as pkt

    assert "pace" in pkt.READERS and "loss_rate" not in pkt.READERS
    assert "pace" in pkt.SOURCES and "coach_pace" in pkt.SOURCES["pace"]


def test_the_packet_food_log_reads_the_seven_completed_days_and_says_the_gap(monkeypatch):
    """The window ends at the last COMPLETED day (MacroFactor lands a day late): a session planned on 12-02 for 12-03 reads
    11-25..12-01, and two complete days with nothing since 11-28 is the gap line — the clock is frozen (#4848)."""
    from mcp import shared_quantities, tools_coach_packet as pkt, tools_nutrition

    monkeypatch.setattr(shared_quantities, "pacific_today", lambda: "2026-12-02")
    seen = {}
    rows = [
        {"date": "2026-11-26", "log_state": "complete"},
        {"date": "2026-11-27", "log_state": "complete"},
        {"date": "2026-11-28", "log_state": "partial"},
    ]
    monkeypatch.setattr(tools_nutrition, "tool_get_nutrition", lambda a: (seen.update(a), {"daily_breakdown": rows})[1])
    got = pkt._food_log("2026-12-03")
    assert (seen["start_date"], seen["end_date"]) == ("2026-11-25", "2026-12-01")
    assert got["state"] == "data_gap" and got["line"] == "food not logged since 2026-11-28 — log it"


def test_the_draft_rationale_fatigue_line_never_proposes_a_deload():
    """#6501 landed: the live session's `fatigue (live)` rationale line no longer carries the deload clause (ruling 2)."""
    from training import live_session as ls

    rx = {
        ls.MARK: {"summary": [], "lines": []},
        "fatigue": {"state": "strained", "strain_signals": ["sleep"], "action": "hold", "deload": {"recommended": True}},
    }
    lines = ls.rationale_lines(rx)
    (fat,) = [ln for ln in lines if ln.startswith("fatigue (live): ")]
    assert "strained" in fat and "deload" not in fat.lower(), fat
