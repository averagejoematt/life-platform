"""tests/test_stall_rep_ranges_6463.py — the prescribed-vs-performed diff reads the engine's rep RANGES (#6463).

THE DEFECT
----------
An engine-prescribed set carries no rep count: `Set(weight_kg=..., reps=None, rep_range_start=lo, rep_range_end=hi)`
(`routine_generator`, `full_body_session`, `live_load`). `stall_detector.diff_prescribed_vs_performed` read the
prescription through `top_working_set`, which skips a set whose `reps` is None, so the prescribed load AND reps read
None and every engine row graded `unreadable`. On the live block ending 2026-12-06 that was 207 of the block's 208
movement rows (the 208th a hand-authored fixed-rep set), so `stall_check` and the block retro's stall count were blind.

THE SHAPES BELOW ARE THE LIVE ONES; EVERY NUMBER IS SYNTHETIC
-------------------------------------------------------------
The repo is public, so no logged load, rep or date from the owner's record appears here. The SHAPES were read from
the committed routines and Hevy sets of that block (read-only): one rep range per block (176 of 176 ranged blocks),
a lighter back-off set beside the top sets on 25 of them, an exercise alternating a heavy 4–6 slot with an 8–12
slot, a self-raised load the next prescription caught up to, a heavier set ground out under the range's bottom, and a
top set inside the range with a later set at the same load under it (the issue's "4, 4, 3 at 4–6").

What each test pins: the fixed-rep grading is unchanged; a range is met anywhere inside it (both boundaries
included); a set under its bottom at the prescribed load is a MISS; in-range rep variation is never a stall; a stall
under a range needs a miss on file; missing data stays unreadable; the block reader counts what the detector says.
"""

from __future__ import annotations

import os

import pytest
from training import progression_record as pr
from training.routine_ir import ExerciseBlock, RoutineSpec, Set
from training.stall_detector import (
    MATCH_AS_PRESCRIBED,
    MATCH_DEVIATED,
    MATCH_MISSED,
    MATCH_PROGRESSED,
    MATCH_UNREADABLE,
    VERDICT_STALL,
    VERDICT_STEP_DUE,
    VERDICT_UNKNOWN,
    SessionPoint,
    assess_stall,
    diff_prescribed_vs_performed,
    session_point_from_diff,
)

TID = "AAAA6463"
KEY = f"tmpl:{TID}"
DAYS = ("2026-01-05", "2026-01-08", "2026-01-12", "2026-01-15", "2026-01-19", "2026-01-22")


def _ranged_ir(day: str, kg: float, lo: int, hi: int | None, n: int = 3, backoff: tuple[float, int, int] | None = None) -> RoutineSpec:
    """An engine prescription: `reps=None`, the range on `rep_range_start/end` (the live shape)."""
    sets = [Set(type="warmup", weight_kg=kg / 2, reps=8)]
    sets += [Set(weight_kg=kg, rep_range_start=lo, rep_range_end=hi) for _ in range(n)]
    if backoff:
        sets.append(Set(weight_kg=backoff[0], rep_range_start=backoff[1], rep_range_end=backoff[2]))
    return RoutineSpec(routine_id=f"r-{day}", target_date=day, archetype="upper", exercises=[ExerciseBlock(movement_key=KEY, sets=sets)])


def _fixed_ir(day: str, kg: float, reps: int, n: int = 3) -> RoutineSpec:
    """A fixed-rep prescription (a hand-authored chat draft): the pre-#6463 shape, graded exactly as before."""
    return RoutineSpec(
        routine_id=f"r-{day}",
        target_date=day,
        archetype="upper",
        exercises=[ExerciseBlock(movement_key=KEY, sets=[Set(weight_kg=kg, reps=reps) for _ in range(n)])],
    )


def _did(kg: float, *reps: int, rpe: float | None = None, extra: list[dict] | None = None) -> list[dict]:
    """Performed Hevy sets at one load (a warm-up first, as logged), plus any `extra` sets."""
    return (
        [{"type": "warmup", "weight_kg": kg / 2, "reps": 8, "rpe": None}]
        + [{"type": "normal", "weight_kg": kg, "reps": r, "rpe": rpe} for r in reps]
        + list(extra or [])
    )


def _row(ir: RoutineSpec, performed: list[dict], limit: float | None = None) -> dict:
    return diff_prescribed_vs_performed(ir, {TID: performed}, limit_for={KEY: limit} if limit is not None else None)[KEY]


def _point(ir: RoutineSpec, performed: list[dict], limit: float | None = None) -> SessionPoint:
    return session_point_from_diff(str(ir.target_date), _row(ir, performed, limit))


# ── the diff: a range is read, and graded ─────────────────────────────────────────


def test_acceptance_a_4_to_6_slot_performed_4_4_3_is_a_miss_not_unreadable():
    """The issue's failing-first case. Its top set (the first at the heaviest load) is 4 — inside the range — so a
    top-set-only read would call it met; the third set at that load is under the bottom."""
    row = _row(_ranged_ir(DAYS[0], 60.0, 4, 6), _did(60.0, 4, 4, 3))
    assert row["match"] == MATCH_MISSED
    assert row["prescribed_load_kg"] == pytest.approx(60.0)
    assert row["prescribed_reps"] is None and row["prescribed_rep_range"] == [4, 6]
    assert row["performed_reps"] == 4 and row["performed_min_reps_at_load"] == 3


BOUNDARIES = [
    ((4, 4, 4), MATCH_AS_PRESCRIBED),  # the bottom itself meets the range
    ((6, 6, 6), MATCH_AS_PRESCRIBED),  # the top itself meets it
    ((6, 5, 4), MATCH_AS_PRESCRIBED),  # moving inside the range is the plan being done
    ((3, 3, 3), MATCH_MISSED),  # bottom - 1
    ((5, 5, 3), MATCH_MISSED),  # a later set at the load under the bottom
    ((7, 6, 6), MATCH_DEVIATED),  # top + 1: more than was asked, never a miss
]


def test_the_range_boundaries():
    """One test over every boundary (a parametrized test is one census gate per parameter); reports every offender."""
    ir = _ranged_ir(DAYS[0], 60.0, 4, 6)
    wrong = [(reps, want, got) for reps, want in BOUNDARIES if (got := _row(ir, _did(60.0, *reps))["match"]) != want]
    assert not wrong, wrong


def test_a_lighter_top_load_is_deviated_and_a_lighter_back_off_set_is_not_read_against_the_top_range():
    """25 of the live block's ranged blocks carry a lighter back-off set with its own range. The range read is the
    TOP load's, and only sets at the performed top load can miss it."""
    ir = _ranged_ir(DAYS[0], 60.0, 4, 6, n=2, backoff=(50.0, 8, 10))
    row = _row(ir, _did(60.0, 5, 5, extra=[{"type": "normal", "weight_kg": 50.0, "reps": 7, "rpe": None}]))
    assert row["prescribed_rep_range"] == [4, 6]
    assert row["match"] == MATCH_AS_PRESCRIBED
    assert _row(ir, _did(55.0, 6, 6))["match"] == MATCH_DEVIATED


def test_a_heavier_set_ground_out_under_the_bottom_is_not_progressed():
    """The charter's `progression.self_raised_load`: a CLEAN raise is at or over the slot's rep floor and is graded
    `progressed`; under the floor it is a grind and never counts. A clean raise still reads `progressed`."""
    ir = _ranged_ir(DAYS[0], 60.0, 4, 6)
    assert _row(ir, _did(65.0, 3, 3, rpe=9.0), limit=9.5)["match"] == MATCH_DEVIATED
    assert _row(ir, _did(65.0, 5, 4, rpe=9.0), limit=9.5)["match"] == MATCH_PROGRESSED


def test_a_one_rep_range_and_an_open_top_read_as_that_one_count():
    assert _row(_ranged_ir(DAYS[0], 60.0, 5, 5), _did(60.0, 5, 5))["match"] == MATCH_AS_PRESCRIBED
    assert _row(_ranged_ir(DAYS[0], 60.0, 5, None), _did(60.0, 5, 4))["match"] == MATCH_MISSED


# ── missing data stays unreadable: absence is never compliance (ADR-104) ──────────


def test_missing_data_is_unreadable():
    bodyweight = RoutineSpec(
        routine_id="r",
        archetype="upper",
        target_date=DAYS[0],
        exercises=[ExerciseBlock(movement_key=KEY, sets=[Set(rep_range_start=8, rep_range_end=12)])],
    )
    warmup_only = RoutineSpec(
        routine_id="r",
        archetype="upper",
        target_date=DAYS[0],
        exercises=[ExerciseBlock(movement_key=KEY, sets=[Set(type="warmup", weight_kg=20.0, rep_range_start=8, rep_range_end=12)])],
    )
    no_range = RoutineSpec(
        routine_id="r", target_date=DAYS[0], archetype="upper", exercises=[ExerciseBlock(movement_key=KEY, sets=[Set(weight_kg=60.0)])]
    )
    ir = _ranged_ir(DAYS[0], 60.0, 4, 6)
    assert _row(bodyweight, _did(60.0, 10))["match"] == MATCH_UNREADABLE  # no prescribed load
    assert _row(warmup_only, _did(20.0, 10))["match"] == MATCH_UNREADABLE  # no working set prescribed
    assert _row(no_range, _did(60.0, 5))["match"] == MATCH_UNREADABLE  # neither reps nor a range
    assert _row(ir, [])["match"] == MATCH_UNREADABLE  # prescribed, never performed
    assert _row(ir, [{"type": "normal", "weight_kg": 60.0, "reps": None}])["match"] == MATCH_UNREADABLE  # no reps logged


# ── fixed-rep prescriptions grade exactly as before ──────────────────────────────


def test_a_fixed_rep_prescription_keeps_its_two_states():
    ir = _fixed_ir(DAYS[0], 60.0, 6)
    row = _row(ir, _did(60.0, 6, 6, 4))
    assert row["match"] == MATCH_AS_PRESCRIBED and row["prescribed_reps"] == 6 and row["prescribed_rep_range"] is None
    assert _row(ir, _did(60.0, 5, 5))["match"] == MATCH_DEVIATED  # short of a fixed count stays `deviated`, never `missed`
    assert _row(ir, _did(60.0, 7, 7))["match"] == MATCH_DEVIATED


def test_a_set_carrying_both_reps_and_a_range_reads_the_fixed_reps_as_before():
    """The pre-#6463 reader took `reps` when present; a set with both keeps that reading."""
    ir = RoutineSpec(
        routine_id="r",
        archetype="upper",
        target_date=DAYS[0],
        exercises=[ExerciseBlock(movement_key=KEY, sets=[Set(weight_kg=60.0, reps=8, rep_range_start=6, rep_range_end=10)])],
    )
    row = _row(ir, _did(60.0, 7))
    assert row["prescribed_reps"] == 8 and row["prescribed_rep_range"] is None and row["match"] == MATCH_DEVIATED


# ── the detector: in-range variation is never a stall; a stall under a range needs a miss ──


def _series(plan: list[tuple[float, int, int]], done: list[tuple]) -> list[SessionPoint]:
    """`plan`: (kg, lo, hi) per session; `done`: (kg, reps...) per session, top set first."""
    return [_point(_ranged_ir(d, kg, lo, hi), _did(dk, *reps)) for d, (kg, lo, hi), (dk, *reps) in zip(DAYS, plan, done)]


CLIMB = [(60.0, 6, 8), (62.5, 6, 8), (62.5, 6, 8), (62.5, 6, 8)]  # double progression: top of the range, then a load step


def test_a_load_step_with_reps_back_to_the_bottom_is_not_a_stall():
    """Live shape: a load step back to the range's bottom, every session inside the range — e1RM flat by design."""
    pts = _series(CLIMB, [(60.0, 8, 8), (62.5, 6, 6), (62.5, 7, 6), (62.5, 6, 6)])
    assert [p.match() for p in pts] == [MATCH_AS_PRESCRIBED] * 4
    out = assess_stall(pts, movement_key=KEY, rep_range=(6, 8))
    assert out["verdict"] == VERDICT_UNKNOWN, out["reason"]
    assert "no session fell under the range's bottom" in out["reason"]


def test_the_same_climb_with_sets_under_the_bottom_is_a_stall_that_names_the_misses():
    pts = _series(CLIMB, [(60.0, 8, 8), (62.5, 6, 5), (62.5, 7, 5), (62.5, 6, 4)])
    assert [p.match() for p in pts] == [MATCH_AS_PRESCRIBED, MATCH_MISSED, MATCH_MISSED, MATCH_MISSED]
    out = assess_stall(pts, movement_key=KEY, rep_range=(6, 8))
    assert out["verdict"] == VERDICT_STALL, out["reason"]
    assert "60.0 kg × 6–8 to 62.5 kg × 6–8" in out["reason"]
    assert "3 of 4 sessions fell under the prescribed range's bottom" in out["reason"]
    assert out["prescribed_vs_performed"]["missed"] == 3


def test_the_fixed_rep_reading_of_that_same_climb_still_stalls():
    """Control: the ranged no-miss rule is scoped to ranges — a fixed-rep window keeps its pre-#6463 verdict."""
    pts = [
        _point(_fixed_ir(d, kg, r), _did(kg, dr))
        for d, (kg, r), dr in zip(DAYS, [(60.0, 8), (62.5, 6), (62.5, 6), (62.5, 6)], [8, 6, 7, 6])
    ]
    assert assess_stall(pts, movement_key=KEY)["verdict"] == VERDICT_STALL


def test_reps_moving_inside_a_held_range_are_never_a_stall():
    pts = _series([(60.0, 4, 6)] * 3, [(60.0, 4, 4), (60.0, 6, 5), (60.0, 5, 5)])
    out = assess_stall(pts, movement_key=KEY, rep_range=(4, 6))
    assert out["verdict"] == VERDICT_UNKNOWN
    assert "met its prescription" in out["reason"] and "60.0 kg × 4–6" in out["reason"]


def test_a_self_raised_load_the_prescription_caught_up_to_is_not_a_stall():
    """Live shape: he raised the load himself (clean, `progressed`), the next prescriptions caught up, he held it."""
    plan = [(20.0, 8, 15), (25.0, 8, 15), (25.0, 8, 15)]
    pts = [
        _point(_ranged_ir(d, kg, lo, hi), _did(dk, r, r, rpe=7.5), limit=9.0)
        for d, (kg, lo, hi), (dk, r) in zip(DAYS, plan, [(25.0, 10), (25.0, 10), (25.0, 10)])
    ]
    assert [p.match() for p in pts] == [MATCH_PROGRESSED, MATCH_AS_PRESCRIBED, MATCH_AS_PRESCRIBED]
    assert assess_stall(pts, movement_key=KEY, rep_range=(8, 15))["verdict"] != VERDICT_STALL


def test_alternating_heavy_and_volume_slots_with_heavier_grinds_are_not_a_stall():
    """Live shape: one exercise alternating a heavy 4–6 slot and an 8–12 slot; on the heavy days he loaded past the
    prescription and ground out 3s. Each grind is `deviated` (never `progressed`, never `missed` at a load he was not
    asked for), and a window with no miss at the asked load is no stall."""
    plan = [(80.0, 8, 12), (95.0, 4, 6), (80.0, 8, 12), (97.5, 4, 6), (80.0, 8, 12), (97.5, 4, 6)]
    done = [(80.0, 8, 8), (105.0, 3, 3), (80.0, 9, 8), (102.5, 3, 3), (80.0, 8, 8), (105.0, 3, 3)]
    pts = [_point(_ranged_ir(d, kg, lo, hi), _did(dk, *r, rpe=9.0), limit=9.5) for d, (kg, lo, hi), (dk, *r) in zip(DAYS, plan, done)]
    assert [p.match() for p in pts] == [MATCH_AS_PRESCRIBED, MATCH_DEVIATED] * 3
    assert assess_stall(pts, movement_key=KEY, rep_range=(4, 6))["verdict"] != VERDICT_STALL


# ── the stall rule (step_due) reads a ranged miss as falling short ───────────────


def test_step_due_is_raised_on_a_held_range_but_never_over_a_miss():
    """Three identical top sets at RPE 7 inside 4–6: the PRESCRIPTION's failure to progress, a rep step to 6. The
    same three with a set under the bottom each time are his short sessions, not the plan's — no step."""
    held = _series([(60.0, 4, 6)] * 3, [(60.0, 5, 5)] * 3)
    held = [SessionPoint(**{**p.__dict__, "rpe": 7.0}) for p in held]
    out = assess_stall(held, movement_key=KEY, rep_range=(4, 6))
    assert out["verdict"] == VERDICT_STEP_DUE and out["step"]["next_reps"] == 6

    short = _series([(60.0, 4, 6)] * 3, [(60.0, 5, 3)] * 3)
    short = [SessionPoint(**{**p.__dict__, "rpe": 7.0}) for p in short]
    assert [p.match() for p in short] == [MATCH_MISSED] * 3
    assert assess_stall(short, movement_key=KEY, rep_range=(4, 6))["verdict"] != VERDICT_STEP_DUE


# ── the block reader: the retro's stall count is the detector's ──────────────────


def _committed(ir: RoutineSpec) -> RoutineSpec:
    ir.status, ir.hevy_pushed_at = "active", "2026-01-01T00:00:00Z"
    return ir


def _history(done: list[tuple]) -> dict:
    return {TID: [{"date": d, "sets": _did(dk, *reps)} for d, (dk, *reps) in reversed(list(zip(DAYS, done)))]}


def test_the_block_count_reads_ranged_rows_and_counts_only_the_stall_with_misses():
    routines = [_committed(_ranged_ir(d, kg, lo, hi)) for d, (kg, lo, hi) in zip(DAYS, CLIMB)]
    clean = pr.block_progression(routines, _history([(60.0, 8, 8), (62.5, 6, 6), (62.5, 7, 6), (62.5, 6, 6)]), start=DAYS[0], end=DAYS[-1])
    assert clean["stalls"] == 0 and clean["stalled_movements"] == []
    missed = pr.block_progression(routines, _history([(60.0, 8, 8), (62.5, 6, 5), (62.5, 7, 5), (62.5, 6, 4)]), start=DAYS[0], end=DAYS[-1])
    assert missed["stalls"] == 1 and missed["stalled_movements"] == [KEY]


# ── stall_check (the MCP read) grades the same ranged rows ───────────────────────


def test_stall_check_reads_a_ranged_prescription(monkeypatch):
    os.environ.setdefault("S3_BUCKET", "test-bucket")
    os.environ.setdefault("USER_ID", "matthew")
    os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
    from mcp import hevy_readback_report

    by_day = {d: _ranged_ir(d, kg, lo, hi) for d, (kg, lo, hi) in zip(DAYS, CLIMB)}
    done = dict(zip(DAYS, [(60.0, 8, 8), (62.5, 6, 5), (62.5, 7, 5), (62.5, 6, 4)]))
    monkeypatch.setattr(hevy_readback_report, "_prescription_for", lambda w: (by_day[w["start_time"][:10]], "hevy_routine_id"))
    monkeypatch.setattr(hevy_readback_report, "_template_map_for", lambda _ir: {KEY: TID})
    monkeypatch.setattr(hevy_readback_report, "_limits_for", lambda _ir: {})
    # the normalized `template_id` spelling `sets_by_template` also reads — the raw Hevy wire key stays in the one
    # file `tests/test_hevy_compiler_isolation.py` allows (`mcp/hevy_readback_report.py`)
    workouts = [
        {"start_time": f"{d}T17:30:00+00:00", "exercises": [{"template_id": TID, "sets": _did(done[d][0], *done[d][1:])}]}
        for d in reversed(DAYS[:4])
    ]
    out = hevy_readback_report.stall_check(
        {"template_id": TID, "sessions": 4}, get_workouts=lambda page=1, page_size=10: {"workouts": workouts if page == 1 else []}
    )
    assert [r["match"] for r in out["prescription_provenance"]] == [MATCH_AS_PRESCRIBED, MATCH_MISSED, MATCH_MISSED, MATCH_MISSED]
    assert out["stall"]["verdict"] == VERDICT_STALL
