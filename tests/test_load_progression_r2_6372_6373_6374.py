"""tests/test_load_progression_r2_6372_6373_6374.py — owner ruling R2 (2026-11-29, #6014): the load comes from the movement's
last exposures, by double progression, never from an Epley load on 15–21-rep sets or a stale anchor.

  * #6372 — calf press prescribed 495–535 lb against a best ever performed of 500: the band e1RM was Epley on 15–21-rep sets
    (500 x 15 -> 750) and 71 % of it is 535. Now: e1RM only from <= 12 reps; the floor is the latest performed load.
  * #6373 — lateral raise prescribed 20 lb five times from a 2024 anchor (25 x 10) while he lifted 17.5 every session at RPE
    8.5–9. Now: 17.5, on the engine path AND the chat commit gate; the stale anchor still serves a lift with no recent history.
  * #6374 — a critic's weight change set every working set: 225/205/205 with to=215 became 215/215/215. Now the change sets
    the top set, back-offs keep their −10 % relation to the new top (never raised), drop rows are kept.

R2's worked checks are pinned by name below. Fixtures are SYNTHETIC: the loads are the ones quoted in the issues and the ruling,
the bodyweight is a fixed placeholder (every session in one band), the template ids are made up.
"""

from __future__ import annotations

import functools
import os
import pathlib
import sys

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")

REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "lambdas")):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest  # noqa: E402
from training import live_load, load_progression as lp, load_ramp, recent_load  # noqa: E402
from training.routine_generator import _enforce_load_floors, floor_rule_label  # noqa: E402
from training.routine_ir import ExerciseBlock, RoutineSpec, Set  # noqa: E402

LB = 0.45359237
BW = 200.0  # a placeholder bodyweight: every session in one band
CALF, LAT, PRESS, ROW = "T-CALF", "T-LATERAL", "T-PRESS", "T-ROW"
ACCESSORY = load_ramp.slot_of([{"reps": [8, 15]}], "accessory")
MODERATE = load_ramp.slot_of([{"reps": [6, 10]}], "moderate")
CATALOG = {
    "movements": {
        "calf_raise_machine": {"hevy_template_id_hint": CALF, "equipment": "machine", "title": "Calf Press (Machine)"},
        "db_lateral_raise": {
            "hevy_template_id_hint": LAT,
            "equipment": "dumbbell",
            "load_convention": "per_hand",
            "title": "Lateral Raise (Dumbbell)",
        },
        "db_shoulder_press": {
            "hevy_template_id_hint": PRESS,
            "equipment": "dumbbell",
            "load_convention": "per_hand",
            "title": "Shoulder Press (Dumbbell)",
            "anchor_family": "vertical_press",
        },
    }
}


def _s(lb: float, reps: int, rpe: float | None = None) -> dict:
    return {"weight_kg": lb * LB, "reps": reps, "rpe": rpe}


def _session(date: str, *sets: dict) -> dict:
    return {"date": date, "sets": list(sets), "top_weight_kg": max(s["weight_kg"] for s in sets)}


def _idx(tid: str, *sessions: dict) -> dict:
    """A history index in the live loader's order — most recent first (`exercise_history.load_history_indexes`)."""
    return {tid: sorted(sessions, key=lambda x: x["date"], reverse=True)}


def _weights(index: dict) -> dict:
    days = {s["date"] for rows in index.values() for s in rows} | {"2026-11-24", "2026-11-29", "2026-12-01"}
    return {d: BW for d in days}


CALF_HISTORY = _idx(
    CALF,
    _session("2026-10-19", *[_s(360, 21, 8)] * 3),
    _session("2026-10-23", *[_s(410, 21, 8)] * 4),
    _session("2026-10-28", *[_s(360, 21, 7)] * 3),
    _session("2026-11-16", *[_s(450, 15, 8)] * 3),
    _session("2026-11-17", _s(450, 20, 8), _s(450, 20, 8.5), _s(450, 20, 10)),
    _session("2026-11-23", *[_s(500, 15, 8)] * 3),
)
LATERAL_HISTORY = _idx(
    LAT,
    _session("2024-10-11", *[_s(25, 10)] * 4),  # the stale anchor: no RPE, two years old
    _session("2026-11-08", _s(17.5, 12, 8.5), _s(17.5, 12, 8.5), _s(17.5, 12, 9), _s(17.5, 12, 9)),
    _session("2026-11-11", *[_s(15, 12, 7.5)] * 4),
    _session("2026-11-15", _s(17.5, 12, 8.5), _s(17.5, 12, 8.5), _s(17.5, 12, 9)),
    _session("2026-11-18", *[_s(17.5, 12, 8.5)] * 3),
    _session("2026-11-22", _s(17.5, 12, 8.5), _s(17.5, 12, 8.5), _s(17.5, 12, 9)),
    _session("2026-11-25", _s(17.5, 12, 7.5), _s(17.5, 12, 7.5), _s(17.5, 12, 8.5)),
)
PRESS_HISTORY = _idx(
    PRESS,
    _session("2026-11-15", _s(85, 8, 8), _s(95, 8, 8.5), _s(95, 6, 9.5)),
    _session("2026-11-22", _s(90, 8, 9), _s(90, 8, 9), _s(90, 8, 10)),
)


def _floor(tid: str, index: dict, as_of: str, slot: dict, week: int = 10) -> dict:
    return load_ramp.v03_floor(tid, index, _weights(index), BW, as_of=as_of, week=week, slot=slot)


def _block(key: str, reps: tuple[int, int], n: int, tag: str) -> ExerciseBlock:
    return ExerciseBlock(movement_key=key, sets=[Set(rep_range_start=reps[0], rep_range_end=reps[1]) for _ in range(n)], rationale_tag=tag)


def _engine(block: ExerciseBlock, index: dict, as_of: str) -> tuple[ExerciseBlock, dict]:
    """The generator's load passes for one block: the v0.3 floor, then the double progression (`_enforce_load_floors`)."""
    audit = _enforce_load_floors(
        [block],
        CATALOG,
        index,
        _weights(index),
        target_date=as_of,
        days_since_last_workout=2,
        rationale=[],
        floor_fn=functools.partial(load_ramp.v03_floor, week=10),
    )
    return block, audit["movements"][block.movement_key]


def _lbs(block: ExerciseBlock) -> list[float]:
    return [round(s.weight_kg / LB, 1) for s in block.sets if s.type != "warmup"]


# ── #6372: calf press ─────────────────────────────────────────────────────────────────────────────────────────────────
def test_calf_press_floor_is_the_latest_performed_load_never_535():
    """R2 worked check: calf press 500 x 15 @ 8 (and 450 x 20 @ 10 before it) -> 500, never 535."""
    f = _floor(CALF, CALF_HISTORY, "2026-11-24", ACCESSORY)
    assert round(f["floor_kg"] / LB, 1) == 500.0, (f["floor_kg"] / LB, f["ramp"].get("recent"))
    # the e1RM cap at 12 reps alone brings the ramp to 500 here; R2's recent base agrees (a hold at the latest load)
    assert f["ramp"]["recent"]["decision"]["mode"] == "hold" and round(f["ramp"]["recent"]["decision"]["kg"] / LB) == 500


def test_calf_press_engine_draft_holds_500_on_every_set():
    block, row = _engine(_block("calf_raise_machine", (8, 15), 3, "accessory:calf_raise_machine:accessory"), CALF_HISTORY, "2026-11-24")
    assert _lbs(block) == [500.0, 500.0, 500.0], (_lbs(block), row.get("progression"))
    assert max(_lbs(block)) <= 500.0  # acceptance 1: never above the heaviest load he moved at that rep range


def test_epley_is_never_extrapolated_past_12_reps():
    """Acceptance 2: the cap is named in the ramp source (`recent_load.E1RM_MAX_REPS`) and binds the band e1RM."""
    assert recent_load.E1RM_MAX_REPS == 12
    assert load_ramp.band_e1rm_kg(500 * LB, [15, 15, 15]) == pytest.approx(load_ramp.band_e1rm_kg(500 * LB, [12]))
    assert load_ramp.band_e1rm_kg(450 * LB, [20]) / LB == pytest.approx(450 * 1.4)  # 630, not 750
    assert recent_load.e1rm_kg(500 * LB, 15, 8) is None and recent_load.e1rm_kg(200 * LB, 10, 8) is not None


def test_negative_control_an_8_to_12_rep_lift_with_no_recent_history_ramps_as_before(monkeypatch):
    """Acceptance 3: a lift whose 8–12-rep history is old (a re-entry) still ramps exactly as the pre-R2 path did."""
    index = _idx(ROW, _session("2026-08-01", *[_s(200, 10, 8)] * 3))
    vol = load_ramp.slot_of([{"reps": [8, 12]}], "volume")
    after = _floor(ROW, index, "2026-12-01", vol)
    monkeypatch.setattr(recent_load, "apply", lambda *a, **k: None)
    before = _floor(ROW, index, "2026-12-01", vol)
    assert after["floor_kg"] == pytest.approx(before["floor_kg"]) and after["floor_kg"] < 200 * LB
    assert after["ramp"]["recent"]["applies"] is False and after["ramp"]["recent"]["tier"] == "ramp"
    assert load_ramp.band_e1rm_kg(200 * LB, [10]) / LB == pytest.approx(200 * (1 + 10 / 30))  # <= 12 reps: Epley unchanged


def test_must_fail_control_without_r2_the_calf_floor_is_535(monkeypatch):
    """The incident's arithmetic, back: no recent base and Epley read at 15 reps -> the 535 floor."""
    monkeypatch.setattr(recent_load, "apply", lambda *a, **k: None)
    monkeypatch.setattr(recent_load, "E1RM_MAX_REPS", 99)
    f = _floor(CALF, CALF_HISTORY, "2026-11-24", ACCESSORY)
    assert round(f["floor_kg"] / LB) == 535


# ── #6373: lateral raise ──────────────────────────────────────────────────────────────────────────────────────────────
def test_lateral_raise_is_17_5_not_the_stale_anchors_20():
    """R2 worked check: lateral raise 17.5 x 12 @ 8.5–9 -> 17.5 (build to 15 reps, then 20)."""
    f = _floor(LAT, LATERAL_HISTORY, "2026-12-01", ACCESSORY)
    assert round(f["floor_kg"] / LB, 1) == 17.5, (f["floor_kg"] / LB, f["ramp"].get("recent"))
    block, row = _engine(_block("db_lateral_raise", (8, 15), 3, "accessory:db_lateral_raise:accessory"), LATERAL_HISTORY, "2026-12-01")
    assert _lbs(block) == [17.5, 17.5, 17.5], (_lbs(block), row.get("progression"))
    assert "last exposures" in floor_rule_label(f) and "2024" not in floor_rule_label(f)


def test_negative_control_the_stale_anchor_still_serves_a_lift_with_no_recent_history():
    index = _idx(LAT, LATERAL_HISTORY[LAT][-1])  # only the 2024 anchor
    f = _floor(LAT, index, "2026-12-01", ACCESSORY)
    assert round(f["floor_kg"] / LB) == 20 and f["ramp"]["recent"]["applies"] is False


def test_the_chat_commit_gate_does_not_refuse_a_17_5_lateral_raise(monkeypatch):
    """Acceptance 1, chat half: `chat_commit_gate_refusal` derives the same floor — a 17.5 draft commits."""
    from mcp import hevy_prescription_gate as gate

    monkeypatch.setattr(gate, "v03_load_rule", lambda *a, **k: {"rule": "stub", "week": 10, "back_off_pct_of_top": 90})
    monkeypatch.setattr(gate, "_in_block_performed", lambda *a, **k: ([], {"status": "stubbed"}))
    ir = RoutineSpec(routine_id="r-6373", target_date="2026-12-01", archetype="upper", variant="ideal")
    ir.exercises = [_block("db_lateral_raise", (8, 15), 3, "accessory:db_lateral_raise:accessory")]
    for s in ir.exercises[0].sets:
        s.weight_kg = 17.5 * LB
    v = gate.prescription_gate(ir, movements=CATALOG["movements"], history_index=LATERAL_HISTORY, weight_index=_weights(LATERAL_HISTORY))
    assert v["verdict"] == "clean", v["audit"]
    assert round(v["load_floors"]["movements"]["db_lateral_raise"]["floor_kg"] / LB, 1) == 17.5


def test_same_load_is_said_only_when_the_row_is_the_previous_load():
    """Acceptance 2: a live hold's `Same load:` clause over a PREVIOUS one step away names the direction instead."""
    prev = [{"date": "2026-11-25", "role": "upper_heavy", "sets": [{"kg": 20 * LB, "reps": 12, "rpe": 8.5}]}]
    rows = [{"date": "2026-11-22", "role": "upper_volume", "sets": [{"kg": 17.5 * LB, "reps": 12, "rpe": 8.5}]}]
    held = {"kg": 17.5 * LB, "mode": "hold", "clause": "Same load: all sets to 15 reps, then up."}
    assert live_load.previous_clause(held, rows, prev + rows, "dumbbell", "2026-12-01").startswith("Lighter:")
    same = [{"date": "2026-11-25", "role": "upper_heavy", "sets": [{"kg": 17.5 * LB, "reps": 12, "rpe": 8.5}]}]
    assert live_load.previous_clause(held, rows, same + rows, "dumbbell", "2026-12-01") is None


# ── R2 rules, one by one ──────────────────────────────────────────────────────────────────────────────────────────────
def test_shoulder_press_90x8_at_9_9_10_holds_90():
    """R2 worked check: shoulder press 90 x 8 @ 9/9/10 -> hold 90 (aim 9–10 reps). Two grinds at two DIFFERENT loads (95 then
    90) are not two in a row at one load — he already stepped down between them."""
    f = _floor(PRESS, PRESS_HISTORY, "2026-11-29", MODERATE)
    assert round(f["floor_kg"] / LB, 1) == 90.0 and f["ramp"]["recent"]["decision"]["mode"] == "hold"
    block, row = _engine(_block("db_shoulder_press", (6, 10), 3, "anchor:db_shoulder_press:moderate"), PRESS_HISTORY, "2026-11-29")
    assert _lbs(block) == [90.0, 90.0, 90.0] and row["progression"]["basis"] == "hold"
    rows = [{"date": "2026-11-22", "role": "shoulders_arms", "sets": [{"kg": 90 * LB, "reps": 8, "rpe": r} for r in (9, 9, 10)]}]
    d = live_load.decide(rows, 6, 10, "dumbbell", target_rpe=9)
    assert round(d["kg"] / LB) == 90 and d["mode"] == "hold", d
    assert d["clause"] == "Same load: 9 reps today, 10 then up."  # #6017: the hold names today's rep — R2's "aim 9–10 reps"


def test_two_grinds_at_the_same_load_step_down_5_to_10_percent():
    index = _idx(
        ROW, _session("2026-11-18", *[_s(100, 8, 9)] * 2, _s(100, 7, 10)), _session("2026-11-25", *[_s(100, 8, 9)] * 2, _s(100, 6, 10))
    )
    f = _floor(ROW, index, "2026-12-01", MODERATE)
    assert round(f["floor_kg"] / LB) == 95, f["ramp"]["recent"]
    assert f["ramp"]["recent"]["decision"]["mode"] == "down" and "stepped down" in floor_rule_label(f)


def test_a_single_grind_holds_and_never_steps_down():
    index = _idx(ROW, _session("2026-11-18", *[_s(100, 8, 8)] * 3), _session("2026-11-25", *[_s(100, 8, 9)] * 2, _s(100, 8, 10)))
    assert round(_floor(ROW, index, "2026-12-01", MODERATE)["floor_kg"] / LB) == 100


def test_r2a_reps_that_improved_at_the_load_hold_it():
    """Owner ruling R2a: two grinds at one load, but the reps CAME UP between them — effort without fatigue, the load holds."""
    index = _idx(
        ROW, _session("2026-11-18", *[_s(100, 8, 9)] * 2, _s(100, 6, 10)), _session("2026-11-25", *[_s(100, 8, 9)] * 2, _s(100, 8, 10))
    )
    f = _floor(ROW, index, "2026-12-01", MODERATE)
    assert round(f["floor_kg"] / LB) == 100 and f["ramp"]["recent"]["decision"]["mode"] == "hold"


def test_r2a_falling_reps_without_a_grind_never_step_down():
    """R2a: the step down needs the two grinds; fewer reps at RPE 9 alone hold the load (the reps are the progression)."""
    index = _idx(ROW, _session("2026-11-18", *[_s(100, 10, 8)] * 3), _session("2026-11-25", _s(100, 10, 8.5), _s(100, 8, 9), _s(100, 7, 9)))
    f = _floor(ROW, index, "2026-12-01", MODERATE)
    assert round(f["floor_kg"] / LB) == 100 and f["ramp"]["recent"]["decision"]["mode"] == "hold"


def test_a_falling_e1rm_over_three_hard_sessions_is_a_deload_signal_not_a_push():
    """R2 rule 5: the load holds and the double progression is held this session — never a step up, never a cut on its own."""
    index = _idx(
        ROW,
        _session("2026-11-11", *[_s(110, 8, 9)] * 3),
        _session("2026-11-18", *[_s(105, 8, 9)] * 3),
        _session("2026-11-25", *[_s(100, 8, 9)] * 3),
    )
    f = _floor(ROW, index, "2026-12-01", MODERATE)
    d = f["ramp"]["recent"]["decision"]
    assert d["mode"] == "hold" and d["rule"] == 5 and d["deload_signal"] and f["floor_kg"] <= 100 * LB + 1e-6
    assert recent_load.hold_reason(f) and "deload signal" in recent_load.hold_reason(f)


def test_every_working_set_must_reach_the_top_and_a_last_set_grind_holds():
    """R2 rule 2 on the gain rule: one 12 beside two 10s is not the top of 8–12; a last set at RPE 9.5 holds."""
    vol = (8, 12)
    one_twelve = [_session(d, _s(100, 12, 8), _s(100, 10, 8), _s(100, 10, 8.5)) for d in ("2026-11-25", "2026-11-18")]
    p = lp.next_prescription(one_twelve, current_kg=100 * LB, rep_range=vol, cls=lp.CLASS_COMPOUND)
    assert p["basis"] == "hold", p
    grind = [_session(d, _s(100, 12, 8), _s(100, 12, 8.5), _s(100, 12, 9.5)) for d in ("2026-11-25", "2026-11-18")]
    assert lp.next_prescription(grind, current_kg=100 * LB, rep_range=vol, cls=lp.CLASS_ISOLATION)["basis"] == "hold"
    clean = [_session(d, *[_s(100, 12, 8)] * 3) for d in ("2026-11-25", "2026-11-18")]
    assert lp.next_prescription(clean, current_kg=100 * LB, rep_range=vol, cls=lp.CLASS_COMPOUND)["basis"] == "step"


def test_the_step_is_the_smallest_real_step_17_5_to_20_never_22_5():
    """R2: '…then 20' — two sessions at the top of 8–15 earn ONE real dumbbell step (2.5 lb), not the charter's 5-lb minimum."""
    at_top = [_session(d, *[_s(17.5, 15, 8)] * 3) for d in ("2026-12-08", "2026-12-04")]
    p = lp.next_prescription(at_top, current_kg=17.5 * LB, rep_range=(8, 15), cls=lp.CLASS_ISOLATION, load_convention="per_hand")
    lp.round_to_implement(p, "dumbbell")
    assert p["basis"] == "step" and round(p["next_load_kg"] / LB, 1) == 20.0, p


def test_a_step_too_big_for_the_range_progresses_reps_first():
    """R2 rule 3: 17.5 -> 20 (+14 %) costs ~6 reps at the top of an 8–12 slot (span 4) — reps first, the load holds."""
    at_top = [_session(d, *[_s(17.5, 12, 8)] * 3) for d in ("2026-12-08", "2026-12-04")]
    p = lp.next_prescription(at_top, current_kg=17.5 * LB, rep_range=(8, 12), cls=lp.CLASS_ISOLATION, load_convention="per_hand")
    lp.round_to_implement(p, "dumbbell")
    assert p["basis"] == "hold" and p["step_kind"] == "reps_first" and round(p["next_load_kg"] / LB, 1) == 17.5, p
    assert p["next_reps"] > 12 and p["reason"].startswith("Same load: all sets to ")


def test_live_high_rep_work_waits_for_the_top_twice():
    """R2 rule 4 on the live model: calf press 500 x 15 @ 8 once -> 500 (add reps); twice at the top -> one real step."""
    once = [{"date": "2026-11-23", "role": "lower_volume", "sets": [{"kg": 500 * LB, "reps": 15, "rpe": 8}] * 3}]
    d = live_load.decide(once, 8, 15, "machine", target_rpe=9)
    assert d["mode"] == "hold" and round(d["kg"] / LB) == 500, d
    twice = once + [{"date": "2026-11-16", "role": "lower_heavy", "sets": [{"kg": 500 * LB, "reps": 15, "rpe": 8}] * 3}]
    up = live_load.decide(twice, 8, 15, "machine", target_rpe=9)
    assert up["mode"] == "up" and round(up["kg"] / LB) == 505, up
    eight = [{"date": "2026-11-23", "role": "upper_volume", "sets": [{"kg": 100 * LB, "reps": 12, "rpe": 8}] * 3}]
    # #6468 RE-PIN (owner ruling 6, 2026-11-30): PINNED_BEFORE_6468 was `up` — "<= 12 reps: one exposure", the retired
    # one-exposure step. Every lift now needs the gain rule's two topped sessions; the high-rep line above keeps its own words.
    assert live_load.decide(eight, 8, 12, "machine", target_rpe=9)["why"] == "the top once: twice running first"
    eight_twice = eight + [{"date": "2026-11-16", "role": "upper_volume", "sets": [{"kg": 100 * LB, "reps": 12, "rpe": 8.5}] * 3}]
    assert live_load.decide(eight_twice, 8, 12, "machine", target_rpe=9)["mode"] == "up"
    from unittest.mock import patch

    with patch.object(live_load, "earned", lambda r, hi, t: live_load.topped(r[0], hi, t)):  # mutation: the retired rule back
        assert live_load.decide(eight, 8, 12, "machine", target_rpe=9)["mode"] == "up", "PINNED_BEFORE_6468 comes back"


# ── #6374: a critic's weight change ───────────────────────────────────────────────────────────────────────────────────
def _critic_ir(*sets: Set) -> RoutineSpec:
    ir = RoutineSpec(routine_id="r-6374", target_date="2026-12-03", archetype="lower", variant="ideal")
    ir.exercises = [ExerciseBlock(movement_key="squat_barbell", sets=list(sets), rationale_tag="anchor:squat:heavy")]
    return ir


def _apply(ir: RoutineSpec, to: float) -> list[float]:
    from coach import critics

    [rec] = critics.apply_changes(ir, [{"critic": "muscle_defense", "verdict": "change", "field": "exercises[0].weight_lbs", "to": to}])
    assert rec["applied"], rec
    return [round(s.weight_kg / LB, 1) for s in ir.exercises[0].sets]


def test_a_critic_cut_sets_the_top_set_and_keeps_the_back_off_relation():
    """Acceptance 1: 225/205/205 with to=215 -> 215/<=205/<=205 — the back-offs at −10 % of the new top (195)."""
    loads = _apply(_critic_ir(Set(weight_kg=225 * LB, reps=5), Set(weight_kg=205 * LB, reps=5), Set(weight_kg=205 * LB, reps=5)), 215)
    assert loads == [215.0, 195.0, 195.0], loads


def test_drop_rows_keep_their_descending_shape():
    """Acceptance 2."""
    ir = _critic_ir(
        Set(weight_kg=225 * LB, reps=5), Set(type="dropset", weight_kg=180 * LB, reps=6), Set(type="dropset", weight_kg=135 * LB, reps=8)
    )
    assert _apply(ir, 215) == [215.0, 180.0, 135.0]


def test_negative_control_a_set_already_below_the_target_is_left_untouched():
    """Acceptance 3: a back-off already under the new top's back-off load (180 < 195) is not moved; warm-ups never are."""
    ir = _critic_ir(Set(type="warmup", weight_kg=135 * LB, reps=5), Set(weight_kg=225 * LB, reps=5), Set(weight_kg=180 * LB, reps=5))
    assert _apply(ir, 215) == [135.0, 215.0, 180.0]
    straight = _critic_ir(*[Set(weight_kg=200 * LB, reps=8) for _ in range(3)])
    assert _apply(straight, 190) == [190.0, 190.0, 190.0]  # straight sets are all top sets


def _live(date: str, *sets: tuple[float, int, float | None]) -> dict:
    return {"date": date, "role": "upper_volume", "sets": [{"kg": lb * LB, "reps": r, "rpe": rpe} for lb, r, rpe in sets]}


def test_r2a_live_two_grinds_with_flat_reps_step_down_one_step_even_on_a_hold_day():
    """R2a on the live model (the RDL shape): 225 x 8 ending at RPE 10, twice, reps flat -> one step down (210), even on a
    'recovery first' hold day (a hold stops a step up, never a step down). The clause is a standard reason line."""
    from training import hevy_note_grammar as g

    rows = [_live("2026-11-24", (225, 8, 9), (225, 8, 9.5), (225, 8, 10)), _live("2026-11-17", (225, 8, 8.5), (225, 8, 8.5), (225, 8, 10))]
    d = live_load.decide(rows, 8, 10, "barbell", hold="recovery first", target_rpe=9)
    assert d["mode"] == "down" and round(d["kg"] / LB) == 210, d
    assert g.REASON_RE.match(d["clause"]) and "e1RM" not in d["clause"]


def test_r2a_live_reps_improved_hold_and_one_rpe_10_never_moves_a_load():
    """R2a controls: two grinds at one load with the reps UP hold; ONE session ending at RPE 10 never moves a load."""
    improved = [
        _live("2026-11-23", (90, 10, 9), (90, 10, 9), (90, 10, 10)),
        _live("2026-11-16", (90, 10, 8.5), (90, 10, 9), (90, 6, 10), (90, 7, 10)),
    ]
    assert live_load.decide(improved, 8, 12, "dumbbell", hold="recovery first", target_rpe=9)["mode"] == "hold"
    once = [_live("2026-11-23", (90, 10, 9), (90, 10, 9), (90, 8, 10)), _live("2026-11-16", (90, 10, 8), (90, 10, 8.5), (90, 10, 8.5))]
    assert live_load.decide(once, 8, 12, "dumbbell", target_rpe=9)["mode"] != "down"


def test_r2a_engine_and_live_read_one_predicate():
    """The engine floor and the live model step down on the same evidence (the shared `recent_load.grind_step_due`)."""
    rows = [_live("2026-11-24", (225, 8, 9), (225, 8, 10)), _live("2026-11-17", (225, 8, 9), (225, 8, 10))]
    exps = [recent_load.from_live(r) for r in rows]
    assert recent_load.grind_step_due(exps) and recent_load.decide(exps)["mode"] == "down"
    assert live_load.decide(rows, 8, 10, "barbell", target_rpe=9)["mode"] == "down"


def test_composed_notes_lint_clean_on_the_r2_engine_draft():
    """The notes the generator composes over R2 loads pass the standard's linter (`hevy_note_lint`)."""
    from training import hevy_note_lint, lift_note
    from training.hevy_compiler import to_create_body

    index = {**CALF_HISTORY, **LATERAL_HISTORY, **PRESS_HISTORY}
    blocks = [
        _block("db_shoulder_press", (6, 10), 3, "anchor:db_shoulder_press:moderate"),
        _block("db_lateral_raise", (8, 15), 3, "accessory:db_lateral_raise:accessory"),
        _block("calf_raise_machine", (8, 15), 3, "accessory:calf_raise_machine:accessory"),
    ]
    audit = _enforce_load_floors(
        blocks,
        CATALOG,
        index,
        _weights(index),
        target_date="2026-12-01",
        days_since_last_workout=2,
        rationale=[],
        floor_fn=functools.partial(load_ramp.v03_floor, week=10),
    )
    record = lift_note.compose_blocks(blocks, CATALOG["movements"], load_floors=audit, history_index=index, target_date="2026-12-01")
    ir = RoutineSpec(routine_id="r-lint", target_date="2026-12-01", archetype="upper", variant="ideal", exercises=blocks)
    ir.inputs_snapshot = {"load_floors": audit, **record}
    res = hevy_note_lint.lint_wire(to_create_body(ir, lambda k: "T-" + k), ir, catalog=CATALOG["movements"])
    # this excerpt runs the load passes and the composer only — the session block (L12), the warm-up rows (L13) and the
    # movement cues (L8) are later passes' rules, and are left to their own suites
    structural = ("L12 ", "L13 ", "L8 ")
    problems = [p for p in res.to_dict()["problems"] if not p.startswith(structural)]
    assert problems == [], (problems, [b.notes for b in blocks])
    assert any(p.startswith("L12 ") for p in res.to_dict()["problems"])  # the linter ran over this routine
    assert [_lbs(b)[-1] for b in blocks] == [90.0, 17.5, 500.0]
