"""tests/test_routine_generator.py — deterministic engine invariants."""

from __future__ import annotations

import json
import os

import pytest
from training import routine_generator as rg
from training.routine_generator import GeneratorInputs, generate_routines

CONFIG = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "config"))


@pytest.fixture(autouse=True)
def _config_dir(monkeypatch):
    monkeypatch.setattr(rg, "CONFIG_DIR", CONFIG)


def _green_inputs(target_date: str = "2026-06-01") -> GeneratorInputs:
    return GeneratorInputs(
        target_date=target_date,
        recovery_tier="green",
        acwr_flag="safe",
        volume_7d={},
        z2_minutes_7d=120,
        days_since_last_workout=2,
        add_load_enabled=False,
    )


def test_generates_ideal_plus_floor_for_lifting_day():
    routines = generate_routines(_green_inputs("2026-06-01"))  # Monday upper
    variants = {r.variant for r in routines}
    assert {"ideal", "floor"}.issubset(variants)


def test_re_entry_triggered_from_the_ladders_re_entry_rung():
    """#6502 (owner ruling 2026-12-02, the ONE layoff ladder): the re-entry variant fires from 21 days — it was 8 against the
    retired 7-day trigger. Control: 8 and 20 days (a week off; the hold rung) draft no re-entry variant."""
    for days, fires in ((8, False), (20, False), (21, True)):
        inputs = _green_inputs("2026-06-01")
        inputs.days_since_last_workout = days
        assert ("re_entry" in {r.variant for r in generate_routines(inputs)}) is fires, days


def test_subtract_only_invariant_red_recovery_shrinks_budget():
    green = generate_routines(_green_inputs("2026-06-01"))
    ideal_green = next(r for r in green if r.variant == "ideal")
    red_inputs = _green_inputs("2026-06-01")
    red_inputs.recovery_tier = "red"
    red = generate_routines(red_inputs)
    ideal_red = next(r for r in red if r.variant == "ideal")
    green_total = sum(len(e.sets) for e in ideal_green.exercises)
    red_total = sum(len(e.sets) for e in ideal_red.exercises)
    assert red_total <= green_total, "red recovery must not increase total session sets"


def test_add_load_flag_does_not_increase_budget_today():
    """Until validation passes, add_load_enabled is a no-op (subtract-only stance)."""
    off = generate_routines(_green_inputs("2026-06-01"))
    on_inputs = _green_inputs("2026-06-01")
    on_inputs.add_load_enabled = True
    on = generate_routines(on_inputs)
    off_total = sum(len(e.sets) for r in off if r.variant == "ideal" for e in r.exercises)
    on_total = sum(len(e.sets) for r in on if r.variant == "ideal" for e in r.exercises)
    assert on_total == off_total


def test_bounded_outputs_session_set_ceiling():
    inputs = _green_inputs("2026-06-01")
    inputs.volume_7d = {m: 0 for m in ("chest", "back", "shoulders", "biceps", "triceps")}
    routines = generate_routines(inputs)
    week_cfg = json.load(open(os.path.join(CONFIG, "training_week.json")))
    cap = week_cfg["session_set_ceiling"]
    for r in routines:
        total = sum(len(e.sets) for e in r.exercises)
        assert total <= cap, f"{r.variant} variant: {total} sets > cap {cap}"


def test_catalog_has_skill_tier_1_for_each_landmark_muscle():
    catalog = json.load(open(os.path.join(CONFIG, "movement_catalog.json")))
    landmarks = json.load(open(os.path.join(CONFIG, "training_landmarks.json")))
    missing = []
    for muscle in landmarks["muscles"]:
        if landmarks["muscles"][muscle]["MEV"] == 0:
            continue
        tier_1 = [k for k, v in catalog["movements"].items() if v.get("primary_muscle") == muscle and v.get("skill_tier") == 1]
        if not tier_1:
            missing.append(muscle)
    assert not missing, f"Catalog missing skill-tier-1 movements for: {missing}"


def test_floor_session_uses_skill_tier_1_only():
    routines = generate_routines(_green_inputs("2026-06-01"))
    floor = next(r for r in routines if r.variant == "floor")
    for ex in floor.exercises:
        assert ex.skill_tier == 1, f"floor exercise {ex.movement_key} has skill_tier {ex.skill_tier}"


def test_inputs_snapshot_recorded():
    routines = generate_routines(_green_inputs("2026-06-01"))
    ideal = next(r for r in routines if r.variant == "ideal")
    snap = ideal.inputs_snapshot
    assert "recovery_tier" in snap
    assert "landmarks_hash" in snap
    assert "catalog_hash" in snap


def test_rest_day_returns_placeholder_only(monkeypatch):
    # #3753: the JSON grid's Sunday is `rest`; the ACTIVE v0.3 program walks every day (Sunday is
    # `aerobic`). This test is about the rest-day placeholder, so pin the seam to the JSON grid.
    from training import program_structure as _ps

    monkeypatch.setattr(_ps, "ACTIVE", False)
    monkeypatch.setattr(_ps, "LAST_REVIEWED_BY_OWNER", None)
    routines = generate_routines(_green_inputs("2026-06-07"))  # Sunday rest
    assert len(routines) == 1
    assert routines[0].archetype == "rest"
    assert routines[0].exercises == []


def test_exercise_notes_populated_from_history_index(monkeypatch):
    """ADR-068 end-to-end: generator pulls history, renders notes into the IR."""

    fake_index = {
        "7EB3F7C3": [  # machine_chest_press
            {
                "date": "2026-05-24",
                "sets": [{"weight_kg": 60.0, "reps": 8}, {"weight_kg": 60.0, "reps": 8}, {"weight_kg": 60.0, "reps": 7}],
                "top_weight_kg": 60.0,
            },
        ],
    }
    from training import exercise_history

    # #3700: the generator now takes BOTH indexes from one Query — (weighted, cardio).
    monkeypatch.setattr(exercise_history, "load_history_indexes", lambda lookback_days=180, today=None: (fake_index, {}))
    # #4064: a v0.3 day now takes the §3 full-body path, whose every block carries its
    # prescription cue (held in tests/test_program_session_4064_4147.py). This test
    # holds the MUSCLE-BUDGET path's ADR-068 rendering, so it runs that path explicitly —
    # the JSON grid an inactive program serves (v0.2 and earlier).
    from training import program_structure

    monkeypatch.setattr(program_structure, "ACTIVE", False)
    routines = generate_routines(_green_inputs("2026-06-01"))
    ideal = next(r for r in routines if r.variant == "ideal")
    notes = [(ex.movement_key, ex.notes) for ex in ideal.exercises]
    bench = [n for k, n in notes if k == "machine_chest_press"]
    # #5428: the Hevy note is the effort line (+ a cue); the history line is the stored record (Hevy's PREVIOUS column shows it)
    assert bench and bench[0].splitlines()[0] == "RPE 8–9" and "Last:" not in bench[0], notes
    assert ideal.inputs_snapshot["lift_notes"]["machine_chest_press"]["detail"].startswith("Last: 60kg 8/8/7")
    # Other exercises have no history → no history text anywhere on the wire
    others = [n for k, n in notes if k != "machine_chest_press"]
    assert all("Last:" not in n and n.splitlines()[0].startswith("RPE ") for n in others), notes


def test_exercise_notes_off_mode_yields_empty_notes(monkeypatch, tmp_path):
    """training_week.exercise_notes_mode=off → notes empty, no DDB call."""
    import json
    import os

    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    src_dir = os.path.join(os.path.dirname(__file__), "..", "config")
    for name in ("training_landmarks.json", "movement_catalog.json"):
        with open(os.path.join(src_dir, name)) as f:
            (cfg_dir / name).write_text(f.read())
    week = json.load(open(os.path.join(src_dir, "training_week.json")))
    week["exercise_notes_mode"] = "off"
    (cfg_dir / "training_week.json").write_text(json.dumps(week))
    monkeypatch.setattr(rg, "CONFIG_DIR", str(cfg_dir))
    # #3753: the test sets the mode in the JSON grid; pin the seam to JSON so the ACTIVE v0.3 program
    # (whose grid carries its own exercise_notes_mode) does not bypass the file being tested.
    from training import program_structure as _ps

    monkeypatch.setattr(_ps, "ACTIVE", False)
    monkeypatch.setattr(_ps, "LAST_REVIEWED_BY_OWNER", None)

    from training import exercise_history

    called = {"loaded": False}

    def _spy(*a, **k):
        called["loaded"] = True
        return ({}, {})

    monkeypatch.setattr(exercise_history, "load_history_indexes", _spy)

    routines = generate_routines(_green_inputs("2026-06-01"))
    ideal = next(r for r in routines if r.variant == "ideal")
    assert all(ex.notes == "" for ex in ideal.exercises)
    assert called["loaded"] is False  # off mode skips the DDB load entirely


# ── Branch model (#417 / TR-04) ──────────────────────────────────────────────


def test_emit_branch_model_folds_variants_into_primary():
    """The scheduled path emits ONE branched routine, not a separate ideal/floor pair."""
    from training.routine_generator import emit_branch_model

    routines = generate_routines(_green_inputs("2026-06-01"))  # ideal + floor
    primary = emit_branch_model(routines)
    assert primary is not None
    assert primary.variant == "ideal"
    labels = {b.label for b in primary.branches}
    assert "as-written" in labels
    assert "easier" in labels  # the floor variant, folded in — not dropped
    recommended = [b for b in primary.branches if b.recommended]
    assert len(recommended) == 1
    assert recommended[0].label == "as-written"
    # No variant is lost: one branch per generated routine.
    assert len(primary.branches) == len(routines)


def test_emit_branch_model_includes_re_entry_when_present():
    from training.routine_generator import emit_branch_model

    inputs = _green_inputs("2026-06-01")
    inputs.days_since_last_workout = 21  # #6502: the ladder's re-entry rung (8 under the retired 7-day trigger)
    routines = generate_routines(inputs)
    primary = emit_branch_model(routines)
    labels = {b.label for b in primary.branches}
    assert "re-entry" in labels


def test_emit_branch_model_none_on_empty():
    from training.routine_generator import emit_branch_model

    assert emit_branch_model([]) is None


def test_emit_branch_model_branch_carries_its_own_exercises():
    from training.routine_generator import emit_branch_model

    routines = generate_routines(_green_inputs("2026-06-01"))
    primary = emit_branch_model(routines)
    easier = next(b for b in primary.branches if b.label == "easier")
    floor = next(r for r in routines if r.variant == "floor")
    assert [e.movement_key for e in easier.exercises] == [e.movement_key for e in floor.exercises]


def test_no_draft_caller_hands_the_generator_a_literal_z2_minutes():
    """#4410 — guard the SET of callers, not the one call site that was caught. Every
    `GeneratorInputs(...)` built in shipped code (lambdas/ mcp/ scripts/ deploy/) must pass `z2_minutes_7d` as a
    READ value (`shared_quantities.z2_minutes_7d`, the cron's `_z2_minutes_7d`) — never a literal,
    and never omitted where a draft path is concerned (the default is None = unknown, not 0).
    Mutation control: put `z2_minutes_7d=0.0` back in `hevy_routine_cron_lambda._gather_inputs` — this reds."""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    offenders, seen = [], 0
    for base in ("lambdas", "mcp", "scripts", "deploy"):
        for path in sorted((root / base).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) == "GeneratorInputs"):
                    continue
                seen += 1
                kw = {k.arg: k.value for k in node.keywords}
                val = kw.get("z2_minutes_7d")
                if val is None or isinstance(val, ast.Constant):
                    offenders.append(f"{path.relative_to(root)}:{node.lineno} z2_minutes_7d={ast.unparse(val) if val else '(omitted)'}")
    assert seen >= 2, f"the sweep found {seen} GeneratorInputs call sites — the guard is not reading the tree"
    assert offenders == [], "draft callers must pass the READ aerobic minutes (#4410):\n" + "\n".join(offenders)


# premerge-gate: #4410: rglob sweep — no GeneratorInputs caller may pass a literal (or no) z2_minutes_7d
