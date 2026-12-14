"""tests/test_familiar_pattern_lint_6429.py — #6429: the composer and the linter agree on ONE familiar-pattern predicate.

THE DRAFT (2026-11-30 Upper volume, the live path). Chest Fly (Dumbbell) rotates in; its own last session is years old,
while he trains the PATTERN (machine, cable and pectoral flys) every week. On the live path `lift_note.compose_blocks` is
handed the engine's `familiar` set (`live_load.familiar_keys`, #5861 fix round 9) and zeroes the layoff return for it, so
the note takes the pick-load form: a feeler W row AT the start load and `W at RPE 5 or less → one step, no more.` That
prescription is right by practice. The defect was two surfaces disagreeing:

  * the reason line still read `Lighter: first time in 3 years.`, which reads as a layoff return, and
  * `hevy_note_lint` L14 (which had no notion of familiar) read that line as a first session back, and flagged the
    hard band and the W row at the work.

THE FIX. The composer records `familiar_pattern: true` on the lift's note record (`inputs_snapshot["lift_notes"][key]`);
the linter reads it from the IR through `hevy_note_grammar.is_familiar_pattern` and does not apply L14; and the reason is
`Lighter: a move you train, on dumbbells.` (`familiar_reason_line`, no gap words). An UNFAMILIAR pattern after a long gap
keeps the layoff band and L14 (the control).

Fixture values are synthetic (loads and dates are not his readings). Clock: pure — a fixed target date and a fixed
history; nothing reads the clock (#4848).
"""

from __future__ import annotations

import json
import pathlib
from typing import Any

from training import hevy_compiler, hevy_note_grammar as g, hevy_note_lint as lint, lift_note, session_block
from training.rep_scheme import LB_IN_KG
from training.routine_ir import ExerciseBlock, RoutineSpec, Set

ROOT = pathlib.Path(__file__).resolve().parents[1]
CATALOG: dict[str, Any] = json.loads((ROOT / "config" / "movement_catalog.json").read_text())["movements"]
TARGET = "2026-11-30"
PRESS = "incline_db_press"
FLY = "chest_fly_dumbbell"
OLD_SESSION = "2023-02-01"  # more than 90 days (and 180) before TARGET: stale, and past the long-layoff line


def _n(lb: float, lo: int, hi: int) -> Set:
    return Set(type="normal", weight_kg=lb * LB_IN_KG, rep_range_start=lo, rep_range_end=hi)


def _blocks() -> list[ExerciseBlock]:
    return [
        ExerciseBlock(movement_key=PRESS, sets=[_n(60, 8, 12) for _ in range(3)], rationale_tag="anchor:bench:volume"),
        ExerciseBlock(movement_key=FLY, sets=[_n(20, 8, 15) for _ in range(3)], rationale_tag=f"accessory:{FLY}:accessory"),
    ]


def _history() -> dict[str, list]:
    def rows(key: str, day: str, lb: float, reps: int) -> tuple[str, list]:
        return CATALOG[key]["hevy_template_id_hint"], [{"date": day, "sets": [{"weight_kg": lb * LB_IN_KG, "reps": reps, "rpe": 8}] * 3}]

    return dict([rows(PRESS, "2026-11-26", 60, 10), rows(FLY, OLD_SESSION, 40, 12)])


def _draft(familiar: set[str] | None) -> tuple[RoutineSpec, dict[str, Any]]:
    blocks = _blocks()
    record = lift_note.compose_blocks(
        blocks,
        CATALOG,
        load_floors={},
        history_index=_history(),
        target_date=TARGET,
        **({} if familiar is None else {"familiar": familiar}),
    )
    ir = RoutineSpec(routine_id="r-6429", target_date=TARGET, archetype="upper", title="UPPER-VOLUME", exercises=blocks)
    ir.inputs_snapshot = dict(record)
    session_block.place_on_first(ir)
    return ir, record


def _lint(ir: RoutineSpec, fly_note: str | None = None) -> lint.LintResult:
    body = hevy_compiler.to_create_body(ir, lambda k: f"T-{k}", why_note=session_block.why_note_for(ir, ""))
    if fly_note is not None:
        body["routine"]["exercises"][1]["notes"] = fly_note
    return lint.lint_wire(body, ir, catalog=CATALOG)


def _fly(ir: RoutineSpec) -> ExerciseBlock:
    return next(b for b in ir.exercises if b.movement_key == FLY)


def _fly_problems(res: lint.LintResult) -> list[str]:
    """The fly's own problems (exercise 1's session-block placement is not under test here; the live proof lints whole)."""
    return [ln for ln in res.lines() if "[2] Chest Fly (Dumbbell)" in ln]


def _l14(res: lint.LintResult) -> list[str]:
    return [ln for ln in _fly_problems(res) if ln.startswith("L14")]


def test_a_familiar_pattern_rotation_onto_an_old_lift_lints_clean_and_does_not_read_as_a_layoff():
    ir, record = _draft({PRESS, FLY})
    fly = _fly(ir)
    assert not _l14(_lint(ir)), _lint(ir).lines()  # pre-fix: two L14 problems on this exact shape
    lines = fly.notes.split("\n")
    assert "first time in" not in fly.notes and "session back" not in fly.notes, fly.notes
    assert lines[1] == "Lighter: a move you train, on dumbbells.", fly.notes
    assert g.REASON_RE.match(lines[1]) and not g.FIRST_RETURN_RE.match(lines[1])
    assert g.PICK_LOAD_RESULT_RE.match(lines[2]), fly.notes  # the pick-load form stands: the feeler W row at the start load
    assert not _fly_problems(_lint(ir)), _lint(ir).lines()
    rec = record["lift_notes"][FLY]
    assert g.is_familiar_pattern(rec) and rec["layoff_return"] is False


def test_control_an_unfamiliar_pattern_after_a_long_gap_keeps_the_layoff_band_and_l14():
    for familiar in (set(), {PRESS}, None):  # live with the fly unfamiliar, and the shadow path (no familiar set at all)
        ir, record = _draft(familiar)
        fly, rec = _fly(ir), record["lift_notes"][FLY]
        assert not g.is_familiar_pattern(rec) and g.FAMILIAR_PATTERN_KEY not in rec
        assert rec["layoff_return"] is True
        lines = fly.notes.split("\n")
        assert lines[0] == "RPE 6–7" and lines[1].startswith("Same load all sets: first time in "), fly.notes
        work = max(s.weight_kg for s in fly.sets if s.type != "warmup")
        assert any(s.type == "warmup" and s.weight_kg < work for s in fly.sets)
        assert not _fly_problems(_lint(ir)), _lint(ir).lines()
        # L14 still guards it: the hard band over its layoff line fires
        hard = "\n".join(["RPE 8–9, last set RPE 9–10"] + lines[1:])
        assert _l14(_lint(ir, hard)), familiar


def test_the_linter_reads_the_flag_from_the_ir_mutation_control():
    """The pre-fix wire text (the gap reason over the pick-load form) fires L14 without the record's flag, and not with it."""
    ir, _record = _draft({PRESS, FLY})
    old = "\n".join(["RPE 8–9, last set RPE 9–10", "Lighter: first time in 3 years.", "W at RPE 5 or less → one step, no more."])
    assert not _l14(_lint(ir, old))
    ir.inputs_snapshot["lift_notes"][FLY].pop(g.FAMILIAR_PATTERN_KEY)
    assert len(_l14(_lint(ir, old))) == 2  # the band over the layoff line, and the W row AT the work


def test_the_predicate_and_the_reason_words():
    assert g.is_familiar_pattern({g.FAMILIAR_PATTERN_KEY: True})
    assert not any(g.is_familiar_pattern(r) for r in (None, {}, {g.FAMILIAR_PATTERN_KEY: "yes"}, "familiar_pattern"))
    for word in (g.LIGHTER, g.HEAVIER):
        for kit in ("dumbbell", "barbell", "cable", "machine", "kettlebell", None):
            line = g.familiar_reason_line(word, kit)
            assert line.startswith(word + ": ") and g.REASON_RE.match(line) and not g.FIRST_RETURN_RE.match(line)
            assert g.phone_lines(line) == 1, line  # one phone line, so the fallback line keeps its room
