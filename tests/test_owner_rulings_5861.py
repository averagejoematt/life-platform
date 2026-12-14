"""#5861 FIX6 — THE OWNER'S RULINGS OF 2026-11-13 on the decision register, as LIVE-only behaviour (the library stays
`proposed`; tests/test_no_live_change_5861_l6.py holds the proposed drafts byte-identical and poisons every entry point here).

One section per ruling: the ruled default, the outcome on the drafted week, and a must-fail control in the same test (mutate the
rule or flip the setting -> the assertion goes red). Synthetic profiles only (tests/fixtures/sample_week_profiles_5861.json).

Fix round 9 (consolidation): the OUTCOMES of every ruling are re-pinned against the consolidated rules — one settings table
(`live_settings`), one volume plan + one time fit (`live_volume`), one load model (`live_load`). The mechanisms the earlier rounds
pinned here (ALLOCATION, ARMS_FLOOR, PRIORITY_ADD, the KB slot and its template setting, the symptom presets) are gone; the
outcomes are not.
"""

from __future__ import annotations

import copy
import json
import pathlib
import re
import sys
from unittest.mock import patch

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
for _p in (REPO, REPO / "lambdas", REPO / "scripts", REPO / "deploy"):
    sys.path.insert(0, str(_p))

import sample_weeks_5861 as sw  # noqa: E402
from health import rate_policy  # noqa: E402
from training import (  # noqa: E402
    cardio_model as cm,
    live_rulings as lr,
    live_sequence,
    live_settings,
    live_volume,
    quality_rubric as qr,
    routine_generator as rg,
    selection_engine as se,
    selection_live,
)

LIB0 = json.loads((REPO / "config" / "exercise_library.json").read_text())
PROFILES = sw.load_profiles()
LANDMARKS = rg._load_json("training_landmarks.json")


def _week(name: str, patches: dict | None = None, settings: dict | None = None, profile: dict | None = None) -> dict:
    prof = profile or PROFILES[name]
    with patch.dict(sw.SETTINGS, settings or {}):
        world = sw.build_world(prof, "approved")
        ps_ = [patch.object(m, a, v) for (m, a), v in (patches or {}).items()]
        for p in ps_:
            p.start()
        try:
            week = sw.generate_week(prof, "approved", world)
        finally:
            for p in ps_:
                p.stop()
    return {"week": week, "world": world, "m": sw.measure(week, world["lib"], world["catalog"]["movements"], LANDMARKS)}


@pytest.fixture(scope="module")
def weeks() -> dict:
    return {n: _week(n) for n in PROFILES}


def _lifts(week: dict, role: str | None = None) -> list[dict]:
    return [x for s in week["sessions"] if role in (None, s["role"]) for x in s["lifts"]]


# ── the settings: ruled, library-carried, one table ──────────────────────────────────────────────────────────────────────
def test_every_ruled_setting_is_library_carried_and_equal_to_its_code_default():
    have = LIB0["programming_settings"]
    assert have == live_settings.defaults()  # the ONE table, written by the builder (no per-round dicts, no stale disk value)
    assert (LIB0["status"], LIB0.get("approved_on")) == ("approved", "2026-11-14")  # owner approval; the settings are unchanged
    stale = {"behind_schedule_week", "adherence_response", "cardio_purpose_only", "kb_slot_role", "symptom_line", "rate_band_mode"}
    assert not stale & set(have)  # the dead alternatives the owner ruled out are gone from the data
    assert live_settings.settings({"programming_settings": {"press_sets": 2}})["press_sets"] == 2  # control: a value on disk wins


# ── ruling 1: the shared cap; the whole morning fits, strength is never cut for cardio ─────────────────────────────────────
def test_ruling_1_the_whole_morning_fits_and_no_needed_set_is_cut_for_cardio(weeks):
    for name, w in weeks.items():
        assert all(p["morning_minutes"] <= 75.05 for p in w["m"]["per_session"]), name
        assert not any(ln.startswith("cardio room") for s in w["week"]["sessions"] for ln in s["live_fit"] or []), name
    # control: no time fit -> over the cap (#6019: the full-gym week — the equipment-limited week no longer serves a pullover
    # for its pulldown, so it sits under the cap even unfitted)
    off = _week("a_large_deficit_experienced", {(live_volume, "time_fit"): lambda *a, **k: []})
    assert any(p["lifting_minutes"] > 75.05 for p in off["m"]["per_session"])


# ── ruling 2: the 4-session week after missed sessions ───────────────────────────────────────────────────────────────────────
def test_ruling_2_a_dip_is_answered_by_a_four_session_week_without_make_up_sets(weeks):
    d = weeks["d_stalled_anchor_adherence_dip"]["week"]
    assert len(d["sessions"]) == 4 and "shoulders_arms" not in {s["role"] for s in d["sessions"]}
    total = sum(x["working_sets"] for x in _lifts(d))
    full = sum(x["working_sets"] for x in _lifts(weeks["a_large_deficit_experienced"]["week"]))
    assert total < full  # no make-up: the missed sets are not re-served
    nodip = _week("d_stalled_anchor_adherence_dip", {(live_sequence, "_dip"): lambda workouts, monday: False})["week"]  # control
    assert len(nodip["sessions"]) == 5


# ── ruling 3: the 4-day week holds shoulders and arms at MEV, counted ───────────────────────────────────────────────────────
def test_ruling_3_the_four_day_week_keeps_shoulders_and_arms_at_mev(weeks):
    e = weeks["e_short_week"]
    assert "shoulders_arms" not in {s["role"] for s in e["week"]["sessions"]} and len(e["week"]["sessions"]) == 4
    hard = e["m"]["hard_sets"]
    # owner ruling R1 (2026-11-29, #6365): a fill never shrinks a programmed slot, so a target with no room is SAID, never forced
    under = [
        mu for mu in live_volume.FOUR_DAY_MEV if hard.get(mu, 0) < LANDMARKS["muscles"][mu]["MEV"] and not sw.stated_short(e["week"], mu)
    ]
    assert under == [], (under, hard)
    with patch.object(live_volume, "FOUR_DAY_MEV", ()):  # control: the counted floor off -> an arm or the delts under MEV
        off = _week("e_short_week")
    assert any(off["m"]["hard_sets"].get(mu, 0) < LANDMARKS["muscles"][mu]["MEV"] for mu in ("shoulders", "biceps", "triceps"))


# ── ruling 4: purposeful cardio only ─────────────────────────────────────────────────────────────────────────────────────────
def test_ruling_4_no_cardio_block_without_a_named_purpose(weeks):
    for name, w in weeks.items():
        for s in w["week"]["sessions"]:
            if s["cardio"].get("key"):
                assert any(ln.startswith("cardio (live):") and "purpose:" in ln for ln in s["rationale"]), (name, s["role"])
            assert "easy cardio" not in (s["lifts"][0]["hevy_note"] if s["lifts"] else "") or s["cardio"].get("key"), (name, s["role"])
    nopurpose = {(lr, "purpose_line"): lambda kind: []}  # control: the served block's reason not recorded -> caught
    old = _week("a_large_deficit_experienced", nopurpose)
    assert any(
        s["cardio"].get("key") and not any("purpose:" in ln for ln in s["rationale"] if ln.startswith("cardio (live):"))
        for s in old["week"]["sessions"]
    )


# ── ruling 5: top set + one back-off; one lead lift on the heavy lower day ─────────────────────────────────────────────────
def _effort_top(note: str | None) -> float | None:
    return sw.lift_effort(note)


def test_ruling_5_the_squat_leads_and_the_deadlift_runs_a_notch_lower_every_week(weeks):
    """Fix round 11 (the tenth red team's simpler rule): the squat always leads at the session's effort; the deadlift is a top set
    + one back-off at RPE 8 (`effort_targets` deadlift) — every week, no ISO-week alternation. Fix round 12: the squat works at
    RPE 8 with only its last set to 9, so the deadlift is still the notch lower. Control: the rule off -> both read the same."""
    a = weeks["a_large_deficit_experienced"]["week"]
    lh = {x["key"]: x for x in _lifts(a, "lower_heavy")}
    squat, dl = _effort_top(lh["squat_barbell"]["hevy_note"]), _effort_top(lh["deadlift_barbell"]["hevy_note"])
    assert "last set RPE 8–9" in lh["squat_barbell"]["hevy_note"] and "last set" not in lh["deadlift_barbell"]["hevy_note"]
    assert squat == 8 and dl == live_settings.value("effort_targets")["deadlift"][0] == 8
    assert lh["deadlift_barbell"]["working_sets"] == 2  # top set + one back-off
    prof = PROFILES["a_large_deficit_experienced"]
    nxt = _week("a", profile=prof | {"days": [sw._day(d, 7) for d in prof["days"]]} | {"as_of": sw._day(prof["as_of"], 7)})
    lh2 = {x["key"]: x for x in _lifts(nxt["week"], "lower_heavy")}
    assert "last set RPE 8–9" in lh2["squat_barbell"]["hevy_note"] and "last set" not in lh2["deadlift_barbell"]["hevy_note"]  # no swap
    both = _week("a_large_deficit_experienced", {(lr, "lead_lift"): lambda rx, ctx: []})["week"]  # control
    lh = {x["key"]: x for x in _lifts(both, "lower_heavy")}
    assert "last set RPE 8–9" in lh["squat_barbell"]["hevy_note"] and "last set RPE 8–9" in lh["deadlift_barbell"]["hevy_note"]


def test_ruling_5_a_swapped_out_deadlift_is_not_a_second_maximal_lift(weeks):
    # discomfort swaps the barbell deadlift — #6019: for its equivalent, the dumbbell deadlift (was a hip-thrust machine, which
    # THE rule refuses: another pattern and target). The stand-in is held under the squat: a top set + one back-off, never a
    # second maximal lift.
    f = weeks["f_high_fatigue_poor_sleep"]["week"]
    lines = [ln for s in f["sessions"] if s["role"] == "lower_heavy" for ln in s["live_fit"] or []]
    lh = {x["key"]: x for x in _lifts(f, "lower_heavy")}
    assert "deadlift_barbell" not in lh and "deadlift_dumbbell" in lh
    assert "last set" not in lh["deadlift_dumbbell"]["hevy_note"]
    assert any(ln.startswith("heavy lower (live)") for ln in lines)


# ── ruling 6: overhead press 3 sets, from the lateral raises ────────────────────────────────────────────────────────────────
def test_ruling_6_the_press_takes_three_sets_from_the_lateral_raises(weeks):
    sa = {x["key"]: x for x in _lifts(weeks["a_large_deficit_experienced"]["week"], "shoulders_arms")}
    press = next(x for k, x in sa.items() if "press" in k)
    assert press["working_sets"] == 3 and press["reps"] == "6-10"
    cat = sw.build_world(PROFILES["a_large_deficit_experienced"])["catalog"]["movements"]
    plan = live_volume.week_plan(cat, LIB0, 5)
    assert any("from the lateral raises" in ln for ln in plan["lines"])  # the ruling: the laterals pay first
    alt = live_volume.press_trade_alternative(cat, LIB0)  # the owner's alternative (the rear-delt surplus pays), reported
    # owner ruling 2026-11-29 ("Band wins, 19 is fine"): the alternative keeps the side-delt aim; total shoulders may pass 16
    # where the charter's side+rear band needs every set (see test_programming_fix4_5861 ruling 9)
    assert all(v["side_delts"] >= live_settings.value("delt_heads")["side_delts"] for v in alt.values())
    one = _week("a_large_deficit_experienced", settings={"press_sets": 1})["week"]  # control: the charter's one set
    assert next(x for x in _lifts(one, "shoulders_arms") if "press" in x["key"])["working_sets"] == 1


# ── ruling 7 (and #2/#6 of fix round 8): no KB hinge slot; the swing never fills a hinge slot ─────────────────────────────────
def test_ruling_7_no_kb_hinge_slot_and_no_make_up(weeks):
    """#6459 re-pin, owner ruling 2026-12-02 on #6459 ("keep the KB slot") (was: no kettlebell movement in any live week — exactly the week the commit gate refuses, WEEK_COMMITMENT
    kettlebell, 11-17 and 11-24): while the week's kettlebell commitment is armed the KB slot stays, ONLY in its own lower-volume
    slot (never a hinge slot, never a make-up on another morning) and never the gated swing. Control: the commitment's switch
    off (`kb_slot_needed` False) -> the rulings' removal stands, in the plan and in every drafted week."""
    from training import live_commitments

    for name, w in weeks.items():
        kb = [
            (s["role"], x["key"])
            for s in w["week"]["sessions"]
            for x in s["lifts"]
            if x["key"] in {"kettlebell_deadlift", "kettlebell_swing"}
        ]
        assert all(role == "lower_volume" and key == "kettlebell_deadlift" for role, key in kb), (name, kb)
    cat = weeks["a_large_deficit_experienced"]["world"]["catalog"]["movements"]
    assert [r["role"] for r in live_volume.week_plan(cat, LIB0, 5)["rows"] if r["slot"] == "kettlebell_swing"] == ["lower_volume"]
    from training import week_floors

    with patch.object(week_floors, "kettlebell_enforced", lambda on, status: None):  # control: the gate's switch off -> removed
        assert not live_commitments.kb_slot_needed(LIB0)
        assert not any(r["slot"] == "kettlebell_swing" for r in live_volume.week_plan(cat, LIB0, 5)["rows"])
        off = _week("a_large_deficit_experienced")
        assert not {x["key"] for x in _lifts(off["week"])} & {"kettlebell_deadlift", "kettlebell_swing"}


# ── ruling #8 (fix round 8): ~4 direct ab sets, spread ─────────────────────────────────────────────────────────────────────
def test_ruling_8_four_direct_ab_sets_spread_over_the_week(weeks):
    a = weeks["a_large_deficit_experienced"]
    # #6459: with the band kept ('Band wins'), ruling 6's press sets and the kettlebell slot, the ab dose holds because the
    # weekly ceiling is 77 (owner ruling 2026-12-02, "abs win") — never said short on a normal week
    assert a["m"]["hard_sets"].get("abs", 0) >= 4 and not sw.stated_short(a["week"], "abs"), a["m"]["hard_sets"].get("abs")
    days = [
        s["role"]
        for s in a["week"]["sessions"]
        if any(live_volume.landmark_muscle(x["key"], a["world"]["catalog"]["movements"], a["world"]["lib"]) == "abs" for x in s["lifts"])
    ]
    assert len(days) >= 2, days  # spread, not one slot of four
    none = _week("a_large_deficit_experienced", settings={"abs_direct_sets_per_week": 0})  # control: the ruling's dose off
    assert none["m"]["hard_sets"].get("abs", 0) < 4


# ── ruling 9 (+ #9 of fix round 8): priority muscles at MEV+, delt heads assessed apart ─────────────────────────────────────
def test_ruling_9_priority_muscles_at_or_over_mev_and_each_delt_head_has_its_aim(weeks):
    a = weeks["a_large_deficit_experienced"]
    assert live_settings.settings(LIB0)["priority_muscles"] == ["chest", "quadriceps"]
    for mu in ("chest", "quadriceps"):  # MEV is the floor — it is met; the aim above it may be stated short (R1, below)
        assert a["m"]["hard_sets"].get(mu, 0) >= LANDMARKS["muscles"][mu]["MEV"], mu
    heads = a["m"]["delt_heads"]
    assert heads["side_delts"] >= live_settings.value("delt_heads")["side_delts"] and heads["rear_delts"] >= 4, heads
    assert "shoulders" not in live_settings.settings(LIB0)["priority_muscles"]
    # fix round 11 (the tenth red team: 'priority' meant MEV + 1): the plan aims each priority muscle a quarter of the way to
    # MAV and reaches it by spending free minutes; the served-week outcomes are tests/test_fix11_5861.py
    cat, lib = a["world"]["catalog"]["movements"], a["world"]["lib"]
    plan = live_volume.week_plan(cat, lib, 5)
    for p in ("chest", "quadriceps"):
        # owner ruling R1 (2026-11-29, #6365): a fill never shrinks a programmed slot, so a target with no room is SAID, never forced
        assert plan["targets"][p]["aim"] > LANDMARKS["muscles"][p]["MEV"], p
        assert plan["counts"][p] >= plan["targets"][p]["aim"] or live_volume.stated_short(plan["lines"], p), p
    with patch.dict(live_settings.HEURISTICS["priority_aim_share"], {"value": 0.0}):
        flat = live_volume.week_plan(cat, lib, 5)["counts"]  # control: the aim at MEV -> fewer priority sets
    assert flat["chest"] + flat["quadriceps"] < plan["counts"]["chest"] + plan["counts"]["quadriceps"]


# ── ruling #10 (fix round 8): a familiar swap works at target; the first session back after 10+ days is conservative ───────
def _later(name: str, weeks_later: int) -> dict:
    """The profile's week drafted `weeks_later` weeks on, over the SAME record (no session logged in between: a layoff)."""
    prof = PROFILES[name]
    world = sw.build_world(prof, "approved")
    later = prof | {"days": [sw._day(d, 7 * weeks_later) for d in prof["days"]], "as_of": sw._day(prof["as_of"], 7 * weeks_later)}
    world["profile"] = world["profile"] | {"days": later["days"], "as_of": later["as_of"]}
    return sw.generate_week(later, "approved", world)


def test_ruling_10_familiar_patterns_have_no_reentry_cap_and_the_first_session_back_runs_rpe_8(weeks):
    a = weeks["a_large_deficit_experienced"]["week"]
    notes = [x["hevy_note"] or "" for x in _lifts(a) if str(x["tag"]).startswith("anchor:")]
    assert not any("session back after" in n or "first time in" in n for n in notes)  # he trains these patterns weekly
    back = _later("a_large_deficit_experienced", 2)  # 14+ days with no session
    seen: set = set()  # each lift's FIRST exposure after the gap (later ones are its second session back)
    first = [x for x in _lifts(back) if x["key"] in ("barbell_bench_press", "machine_row", "squat_barbell", "deadlift_barbell")]
    first = [x for x in first if not (x["key"] in seen or seen.add(x["key"]))]
    assert first and all((_effort_top(x["hevy_note"]) or 0) <= 8 for x in first), [(x["key"], _effort_top(x["hevy_note"])) for x in first]
    assert not any("Heavier" in (x["hevy_note"] or "") for x in first)  # no automatic increase on the first session back
    with patch.dict(live_settings.HEURISTICS["layoff_days"], {"value": 99}):  # control: the layoff rule off -> full effort
        full = _later("a_large_deficit_experienced", 2)
    assert any((_effort_top(x["hevy_note"]) or 0) > 8 for x in _lifts(full) if x["key"] in ("barbell_bench_press", "machine_row"))


def test_ruling_10_no_symptom_warning_on_any_session(weeks):
    words = ("Stop, log it", "dizzy", "heart racing", "medical help")
    for name, w in weeks.items():
        notes = [x["hevy_note"] or "" for x in _lifts(w["week"])] + [s["cardio"].get("note") or "" for s in w["week"]["sessions"]]
        assert not any(t in n for n in notes for t in words), name
    assert "symptom_line" not in live_settings.SETTINGS and not hasattr(__import__("training.live_safety").live_safety, "SYMPTOM_PRESETS")


# ── ruling 11: the advisory loss-rate ceiling ───────────────────────────────────────────────────────────────────────────────
def _line(days: int, start: float, per_day: float, jump: float = 0.0) -> dict:
    w = {f"2026-10-{d:02d}": round(start - per_day * (d - 1), 2) for d in range(1, days + 1)}
    if jump:
        last = sorted(w)[-3:]
        for k in last:
            w[k] = round(w[k] - jump, 2)
    return w


def test_ruling_11_the_ceiling_tapers_with_weight_and_one_fast_week_is_not_muscle_loss():
    hi, lo = rate_policy.advisory_ceiling(_line(31, 300, 0.3)), rate_policy.advisory_ceiling(_line(31, 200, 0.2))
    assert hi["ceiling_lb_per_wk"] > lo["ceiling_lb_per_wk"] and hi["ceiling_pct_bw"] == lo["ceiling_pct_bw"] == 1.0  # tapers
    fast = rate_policy.advisory_ceiling(_line(31, 300, 0.3, jump=4), strength_regressing=True)
    assert fast["weeks_over"] == 1 and not fast["muscle_loss_risk"] and "one fast week" in fast["verdict"]
    sustained = rate_policy.advisory_ceiling(_line(31, 300, 0.55), strength_regressing=True)
    assert sustained["muscle_loss_risk"]  # over the reference 3+ of 4 weeks AND strength sliding
    held = rate_policy.advisory_ceiling(_line(31, 300, 0.55), strength_regressing=False)
    assert not held["muscle_loss_risk"] and "watch" in held["verdict"]  # sustained, strength holding: a watch
    slow = rate_policy.advisory_ceiling(_line(31, 300, 0.3), fatigue_level="high", recovery_low=True)
    assert slow["ceiling_pct_bw"] == 1.0 - 2 * rate_policy.SIGNAL_STEP_PCT and slow["applied"] is False  # modulated, advisory
    with patch.object(rate_policy, "SUSTAINED_WEEKS", 1):  # control: the guard removed -> one fast week reads as risk
        assert rate_policy.advisory_ceiling(_line(31, 300, 0.3, jump=4), strength_regressing=True)["muscle_loss_risk"]


def test_ruling_11_the_draft_reports_the_ceiling_once_a_week_and_nothing_applies_it(weeks):
    a = weeks["a_large_deficit_experienced"]["week"]
    lines = {s["role"]: [ln for ln in s["rationale"] if ln.startswith("loss rate (advisory")] for s in a["sessions"]}
    assert lines["upper_heavy"] and all(not v for r, v in lines.items() if r != "upper_heavy")
    assert "not applied" in lines["upper_heavy"][0]
    src = (REPO / "lambdas/health/calorie_target.py").read_text()
    assert "advisory_ceiling" not in src and "rate_policy" not in src  # the live kcal path never reads it


# ── ruling 12: aerobic credit from recorded sessions with intensity; steps reported ────────────────────────────────────────
def _apple(wid: str, start: str, minutes: int, mets: float | None = None, cadence: float | None = None, name: str = "Outdoor Walk"):
    w = {"id": wid, "name": name, "start": start, "duration": minutes * 60}
    if mets is not None:
        w["intensity"] = {"qty": mets, "units": "kcal/hr·kg"}
    if cadence is not None:
        w["stepCadence"] = {"qty": cadence, "units": "spm"}
    return {"apple_workouts": {wid: w}}


def _strava(sid: str, start: str, minutes: int, speed: float | None = None):
    a = {
        "strava_id": sid,
        "sport_type": "Walk",
        "start_date": start,
        "moving_time_seconds": minutes * 60,
        "elapsed_time_seconds": minutes * 60,
    }
    return {"activities": [a | ({"average_speed_ms": speed} if speed is not None else {})]}


def test_ruling_12_recorded_minutes_with_intensity_count_once_and_steps_never_count():
    apple = [
        _apple("A1", "2026-11-10T15:00:00+00:00", 40, mets=3.6),  # moderate by METs
        _apple("A2", "2026-11-11T15:00:00+00:00", 30, cadence=108),  # moderate by cadence (population heuristic)
        _apple("A3", "2026-11-12T15:00:00+00:00", 25, mets=2.2),  # light
    ]
    strava = [
        _strava("S1", "2026-11-10T15:01:00+00:00", 39),  # A1's copy: one identity
        _strava("S2", "2026-11-13T15:00:00+00:00", 45),  # no speed, no Apple copy: intensity unknown
        _strava("S3", "2026-11-14T15:00:00+00:00", 30, speed=1.40),  # a brisk walk by its speed (walking equation, a floor)
        _strava("S4", "2026-11-15T15:00:00+00:00", 20, speed=2.70),  # outside the walking equation's range: unknown
    ]
    out = cm.recorded_aerobic(apple=apple, strava=strava, hevy=[])
    # A1 + its Strava copy S1 are ONE identity, timed by Strava's moving time (39, the resolver's precedence): 39 + 30 credited
    assert out["credited_min"] == 99 and out["light_min"] == 25 and out["unknown_min"] == 65  # S2, S4: reported, not credited
    assert out["hr_used"] is False and "intensity unknown" in out["line"]
    hevy = [{"workout_id": "H1", "start_time": "2026-11-10T14:55:00+00:00", "end_time": "2026-11-10T15:45:00+00:00",
             "exercises": [{"name": "Treadmill", "sets": [{"duration_sec": 2400, "rpe": 6}]}]}]  # fmt: skip
    gym = cm.recorded_aerobic(apple=apple, strava=strava, hevy=hevy)
    assert gym["credited_min"] == 60  # A1/S1 sit inside the gym block: the gym's, never counted twice
    dose = cm._walking_dose({d: 15000 for d in ("2026-11-10", "2026-11-11")})
    assert dose["moderate_min_per_wk"] == 0 and dose["steps_per_day"] == 15000  # steps reported, not credited
    with patch.object(cm, "MODERATE_METS", 10.0), patch.object(cm, "CADENCE_MODERATE_SPM", 200):  # control: the thresholds bite
        assert cm.recorded_aerobic(apple=apple, strava=strava, hevy=[])["credited_min"] == 0


def test_ruling_12_the_cron_reads_the_record_only_when_live(monkeypatch):
    sys.path.insert(0, str(REPO / "lambdas" / "operational"))
    import hevy_routine_cron_lambda as cron

    rollback = {k: v for k, v in LIB0.items() if k != "approved_on"} | {"status": "proposed"}  # the committed library, rolled back
    monkeypatch.setattr(se, "load_library_failsoft", lambda: rollback)
    assert cron._live_inputs("2026-11-16", read=lambda *a: pytest.fail("no read while proposed")) == {}
    live = copy.deepcopy(LIB0) | {"status": "approved", "approved_on": "2026-01-02"}
    monkeypatch.setattr(se, "load_library_failsoft", lambda: live)
    rows = {
        "apple_health": [_apple("A1", "2026-11-10T15:00:00+00:00", 40, mets=3.6)],
        "strava": [],
        "withings": [{"date": "2026-11-10", "weight_lbs": 250}],
    }
    out = cron._live_inputs("2026-11-16", read=lambda source, start, end: rows.get(source, []))
    assert out["aerobic_record"]["credited_min"] == 40 and out["weights_by_day"] == {"2026-11-10": 250.0}


# ── ruling 13: unconfirmed equipment is never served ────────────────────────────────────────────────────────────────────────
def _unknown_served(w: dict) -> list[str]:
    lib, cat = w["world"]["lib"], w["world"]["catalog"]["movements"]
    out = []
    for s in w["week"]["sessions"]:
        for x in s["lifts"]:
            e = sw._lib_entry(lib, cat, x["key"])
            if not e or se.availability(e, lib, None):
                out.append(f"{s['role']}: {x['key']}")
        ck = s["cardio"].get("key")
        if ck and se.availability((lib["movements"].get(ck) or sw._lib_entry(lib, cat, ck)), lib, None):
            out.append(f"{s['role']}: cardio {ck}")
    return out


def test_ruling_13_unknown_availability_is_never_served(weeks):
    items = LIB0["gym_inventory"]["items"]
    ruled = (
        "hip_abduction_machine",
        "hip_adduction_machine",
        "stair_climber",
        "belt_squat_machine",
        "pendulum_squat_machine",
        "incline_press_machine",
    )
    assert all(items[i]["home_gym"]["state"] == "unknown" for i in ruled)
    for k, e in LIB0["movements"].items():
        if set(e.get("equipment") or []) & set(ruled):
            assert se.availability(e, LIB0, None), k  # unknown equipment reads unavailable
    for name, w in weeks.items():
        assert _unknown_served(w) == [], name
    for cap in (False,):
        assert _unknown_served(_week("c_equipment_limited", settings={"session_cap_includes_cardio": cap})) == []
    bad = copy.deepcopy(weeks["a_large_deficit_experienced"])  # control: an unknown-equipment movement planted -> caught
    bad["week"]["sessions"][0]["lifts"].append({"key": "hip_adduction_machine", "working_sets": 2})
    bad["world"] = {**bad["world"], "lib": LIB0}
    assert _unknown_served(bad)


# ── ruling 16: evidence and completeness visible; provisional never proves suitability ─────────────────────────────────────
def test_ruling_16_every_served_movement_shows_tier_evidence_and_completeness(weeks):
    for name, w in weeks.items():
        for s in w["week"]["sessions"]:
            ev = [ln for ln in s["rationale"] if ln.startswith("evidence (live): ")]
            assert len(ev) == 1, (name, s["role"])
            assert all(re.search(r"(none_reviewed|consensus|rct_\w+), data \d+/\d+", part) for part in ev[0].split("; ")), ev
    e = copy.deepcopy(LIB0["movements"]["squat_barbell"])
    assert qr.objective_ratings(e)["strength"]["tier"] == "S"
    e["objective_inputs"]["reviewed"] = False  # control: the same row, provisional -> never S
    assert qr.objective_ratings(e)["strength"]["tier"] == "A"
    c = {"tier": "A", "discomfort": False, "n1": {"score": 0}, "fatigue_cost": 0, "novel": False, "exposures": 0, "movement_id": "x"}
    inside = selection_live.rank_key(c | {"provisional": False}, set(), {}, ("S", "A"))
    outside = selection_live.rank_key(c | {"provisional": True}, set(), {}, ("S", "A"))
    assert inside[0] == 0 and outside[0] == 1  # a provisional A is not inside the suitable pool


# ── ruling 17: the glute S standard ─────────────────────────────────────────────────────────────────────────────────────────
def test_ruling_17_glute_tiers_follow_the_same_standard_as_every_muscle():
    """#5861 FIX7 (rubric 3.5.0; the sixth red team on ruling 17): "the same evidence + personal-fit standard as other muscles" —
    glute length is scored like every muscle's (lengthened 5 / mid 3 / short 1), so no shortened glute lift earns a stretch credit
    and no glute S is manufactured; the barbell hip thrust reaches A through its direct trial's equivalence with the back squat
    (the rubric's +1 for a higher-tier comparator), and its untested machine form ties it, never above."""
    mv = LIB0["movements"]
    tiers = {k: next((r["tier"] for r in e.get("hypertrophy") or [] if r["target"] == "glutes"), None) for k, e in mv.items()}
    assert sorted(k for k, t in tiers.items() if t == "S") == []
    row = mv["hip_thrust_barbell"]["hypertrophy"][0]
    assert qr.capped_tier(mv["hip_thrust_barbell"], row) == "B" and row["evidence_adjustment"]["comparator"] == "squat_barbell"
    assert tiers["hip_thrust_barbell"] == "A" == tiers["hip_thrust_machine"] and tiers["cable_kickback"] == "B"
    with patch.dict(qr.STRETCH_CAPS, {"glutes": ("lengthened", "x", "the 3.4.0 override")}):  # control: the override -> S again
        assert qr.quality_tier(mv["hip_thrust_barbell"], row) == "S"


# ── ruling 18: every heuristic labelled, with its block-retro metric ────────────────────────────────────────────────────────
def _resolve(key: str):
    mod, *path = key.split(".")
    obj = sys.modules.get(f"training.{mod}") or sys.modules.get(f"health.{mod}")
    if obj is None:
        __import__(f"training.{mod}" if mod != "rate_policy" else "health.rate_policy")
        obj = sys.modules.get(f"training.{mod}") or sys.modules[f"health.{mod}"]
    for p in path:
        obj = obj[p] if isinstance(obj, dict) else getattr(obj, p)
    return obj, mod, path


def _labelled(obj, mod: str, name: str) -> bool:
    if isinstance(obj, dict) and (
        obj.get("label") == "heuristic" or (obj and all(isinstance(v, dict) and v.get("label") == "heuristic" for v in obj.values()))
    ):
        return True
    if isinstance(obj, dict) and all(isinstance(v, dict) for v in obj.values()) and obj:
        return False  # a table of rows: every row carries its own label
    src = (REPO / "lambdas" / ("health" if mod == "rate_policy" else "training") / f"{mod}.py").read_text()
    marker = next((m for m in (f"\n{name} = ", f"\n{name}: ") if m in src), None)
    if marker is None:
        return False
    before, after = src.split(marker, 1)
    return any(w in (before[-400:] + after[:600]) for w in ("HEURISTIC", "heuristic"))


def test_ruling_18_every_heuristic_names_its_block_retro_metric_and_is_documented():
    doc = (REPO / "docs/coaching/ENGINE_ARCHITECTURE.md").read_text()
    assert "## Block-retro hooks" in doc
    for key, metric in lr.HEURISTIC_HOOKS.items():
        obj, mod, path = _resolve(key)
        assert _labelled(obj, mod, path[-1]), key
        assert metric and f"`{key}`" in doc, key
    assert not _labelled({"value": 1}, "live_rulings", "X")  # control: an unlabelled table is caught
