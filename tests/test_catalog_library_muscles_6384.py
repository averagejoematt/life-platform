"""#6384 — the catalog's primary muscle for the movements Hevy mislabels comes from the exercise library, and survives a rebuild.

`deploy/build_movement_catalog.py` copies Hevy's own muscle label into `primary_muscle`, so a Pallof press read
`shoulders` and a linear leg press `other` — and eight readers (adherence `per_muscle`, the
generator, the week commitments, ...) credited the wrong muscle. The builder now takes the library's reviewed target for
each entry `LIBRARY_TARGET_MUSCLE` names, so the library is the one source and a rebuild keeps it.
"""

from __future__ import annotations

import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (REPO, REPO / "lambdas", REPO / "deploy"):
    sys.path.insert(0, str(p))

import build_movement_catalog as bmc  # noqa: E402
from training import movement_catalog as mc  # noqa: E402

CATALOG = json.loads((REPO / "config" / "movement_catalog.json").read_text())["movements"]
LIBRARY = json.loads((REPO / "config" / "exercise_library.json").read_text())["movements"]

WANT = {"cable_pallof_press": "abs", "pallof_press": "abs", "linear_leg_press": "quadriceps"}


@pytest.fixture(autouse=True)
def _no_template_cache_read(monkeypatch):
    """The resolved template cache is S3-only (no committed copy); every id here is a catalog hint, so it is not needed."""
    from health import adherence_calc as _ac

    monkeypatch.setattr(_ac, "_load_template_cache", lambda: {})


def test_the_mislabelled_movements_carry_the_librarys_muscle():
    for key, muscle in WANT.items():
        e = CATALOG[key]
        assert e["primary_muscle"] == muscle, key
        assert e["primary_muscle"] == bmc.LIBRARY_TARGET_TO_PLANNER[LIBRARY[key]["target"]["primary"]], key
        assert e["primary_muscle_source"].startswith("exercise_library.target:"), key
        assert e["volume_muscle"] == bmc._volume_label(muscle), key


def test_the_farmers_walk_reads_the_librarys_ruling_not_a_guess():
    """The library rules a carry is graded against no single muscle (`full_body`); the catalog says so (`other`) with its
    source named, rather than the issue's implied single muscle — changing that is an owner call, not a mapping."""
    e = CATALOG["farmers_walk"]
    assert LIBRARY["farmers_walk"]["target"]["primary"] == "full_body"
    assert (e["primary_muscle"], e["primary_muscle_source"]) == ("other", "exercise_library.target:full_body (#6384)")


def test_the_kettlebell_deadlift_stays_out_of_every_muscle_count_by_design():
    """#5774's kettlebell slot never moves a weekly muscle count and is never the hinge anchor; crediting the library's glutes
    makes the anchor rule file it under the hinge family and refuses the served week (test_library_guarantees_5780 g4)."""
    e = CATALOG["kettlebell_deadlift"]
    assert "kettlebell_deadlift" not in bmc.LIBRARY_TARGET_MUSCLE
    assert (e["primary_muscle"], e["anchor_family"]) == ("other", None) and "primary_muscle_source" not in e


def test_every_override_is_the_librarys_answer_and_its_anchor_follows_the_rule():
    for key in bmc.LIBRARY_TARGET_MUSCLE:
        e = CATALOG[key]
        assert e["primary_muscle"] == bmc.LIBRARY_TARGET_TO_PLANNER[LIBRARY[key]["target"]["primary"]], key
        assert e.get("anchor_family") == mc.anchor_family(e), key


def _meta(tid, title, group):
    return {"id": tid, "title": title, "type": "weight_reps", "primary_muscle_group": group, "equipment": "machine", "is_custom": True}


def test_a_rebuild_keeps_the_correction():
    """A regenerated (hevy_history) entry is rebuilt from Hevy's label on every run — the override is applied after, so the
    library's muscle wins every time; a kept curated entry is corrected the same way."""
    tid = "CB2D3813-D5B7-4C2E-A85E-6508C4A18D8B"
    hist = {"workouts": 1, "first": "2026-01-01", "last": "2026-01-02", "templates": {}}
    hist["templates"][tid] = {"sessions": 2, "first_done": "2026-01-01", "last_done": "2026-01-02", "names": {"Linear Leg Press": 2}}
    current = {
        "movements": {
            "cable_pallof_press": dict(CATALOG["cable_pallof_press"], primary_muscle="shoulders", provenance="hand_curated", reviewed=True)
        }
    }
    targets = {"linear_leg_press": "quadriceps", "cable_pallof_press": "abs"}
    out = bmc.build_catalog(current, hist, {tid: _meta(tid, "Linear Leg Press", "other")}, library_targets=targets)["movements"]
    assert out["linear_leg_press"]["primary_muscle"] == "quadriceps" and out["linear_leg_press"]["anchor_family"] == "squat"
    assert out["cable_pallof_press"]["primary_muscle"] == "abs"  # a kept (non-regenerated) entry is corrected the same way
    again = bmc.build_catalog({"movements": out}, hist, {tid: _meta(tid, "Linear Leg Press", "other")}, library_targets=targets)
    assert again["movements"]["linear_leg_press"]["primary_muscle"] == "quadriceps"


def test_mutation_control_without_the_layer_the_hevy_label_returns():
    tid = "CB2D3813-D5B7-4C2E-A85E-6508C4A18D8B"
    hist = {"workouts": 1, "first": "2026-01-01", "last": "2026-01-02", "templates": {}}
    hist["templates"][tid] = {"sessions": 2, "first_done": "2026-01-01", "last_done": "2026-01-02", "names": {"Linear Leg Press": 2}}
    entry = bmc.generated_entry(tid, hist["templates"][tid], _meta(tid, "Linear Leg Press", "other"))
    assert entry["primary_muscle"] == "other"  # what Hevy says; only the override layer corrects it


def test_an_override_with_no_library_target_refuses_rather_than_doing_nothing():
    with pytest.raises(SystemExit):
        bmc.apply_library_muscles({"linear_leg_press": dict(CATALOG["linear_leg_press"])}, {})
    with pytest.raises(SystemExit):
        bmc.apply_library_muscles({"linear_leg_press": dict(CATALOG["linear_leg_press"])}, {"linear_leg_press": "tibialis"})


def test_adherence_per_muscle_credits_the_library_muscle():
    """The first reader the issue names: a programmed Pallof press and linear leg press credit abs and quadriceps."""
    from health import adherence_calc
    from training.routine_ir import ExerciseBlock, RoutineSpec, Set

    ir = RoutineSpec(
        routine_id="r",
        target_date="2026-11-19",
        archetype="lower",
        exercises=[ExerciseBlock(movement_key=k, sets=[Set(), Set()]) for k in ("cable_pallof_press", "linear_leg_press")],
    )
    performed = {
        "exercises": [
            {"exercise_template_id": CATALOG["cable_pallof_press"]["hevy_template_id_hint"], "sets": [{}, {}]},
            {"exercise_template_id": CATALOG["linear_leg_press"]["hevy_template_id_hint"], "sets": [{}]},
        ]
    }
    assert adherence_calc.calculate_adherence(ir, performed)["per_muscle"] == {"abs": 100.0, "quadriceps": 50.0}
