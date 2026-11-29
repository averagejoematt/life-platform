"""#6383 — the stored `total_volume_kg` counts a per-hand dumbbell load for BOTH hands (the owner's tonnage rule).

`logging_conventions` (#5373): on every bilateral dumbbell exercise he logs the weight of ONE dumbbell, and volume counts
both hands everywhere. `muscle_volume.session_tonnage_lbs` already did; `hevy_common.normalize_workout` summed the logged
number once, so the stored total under-read every dumbbell session. The fixture is the Hevy `/v1/workouts` wire shape
with synthetic loads (never his own sets); the template ids are Hevy's public catalogue ids the movement catalog holds.
"""

from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))

KG_PER_LB = 0.45359237


def _set(i, lbs, reps, kind="normal"):
    return {
        "index": i,
        "type": kind,
        "weight_kg": round(lbs * KG_PER_LB, 3),
        "reps": reps,
        "distance_meters": None,
        "duration_seconds": None,
    }


def _wire(exercises, start="2026-11-16T17:00:00Z"):
    return {
        "id": "wkt-synthetic-6383",
        "title": "Synthetic Upper",
        "start_time": start,
        "end_time": "2026-11-16T18:00:00Z",
        "exercises": exercises,
    }


INCLINE_DB = {
    "index": 0,
    "title": "Incline Bench Press (Dumbbell)",
    "exercise_template_id": "07B38369",
    "notes": "",
    "sets": [_set(0, 20, 10, "warmup"), _set(1, 50, 8), _set(2, 50, 8)],
}
LEG_PRESS = {
    "index": 1,
    "title": "Leg Press (Machine)",
    "exercise_template_id": "C7973E0E",
    "notes": "",
    "sets": [_set(0, 200, 10), _set(1, 200, 10)],
}
FARMERS = {
    "index": 2,
    "title": "Farmers Walk",
    "exercise_template_id": "50C613D0",
    "notes": "",
    "sets": [{"index": 0, "type": "normal", "weight_kg": round(40 * KG_PER_LB, 3), "reps": None, "distance_meters": 60}],
}


@pytest.fixture(autouse=True)
def _fresh_catalog():
    from training import logging_conventions

    logging_conventions.set_catalog(None)
    yield
    logging_conventions.set_catalog(None)


def _lbs(kg):
    return round(kg / KG_PER_LB)


def test_a_per_hand_dumbbell_load_counts_both_hands():
    from training.hevy_common import normalize_workout

    rec = normalize_workout(_wire([INCLINE_DB]))
    # every set, warm-up included (session_tonnage_lbs's scope), x 2 hands: (20x10 + 50x8 + 50x8) x 2 = 2000 lb
    assert _lbs(rec["total_volume_kg"]) == 2000


def test_barbell_and_machine_loads_are_unchanged_negative_control():
    from training.hevy_common import normalize_workout

    rec = normalize_workout(_wire([LEG_PRESS]))
    assert _lbs(rec["total_volume_kg"]) == 4000  # 200 x 10 x 2 sets, as logged


def test_a_carry_adds_no_rep_tonnage():
    from training.hevy_common import normalize_workout

    rec = normalize_workout(_wire([INCLINE_DB, LEG_PRESS, FARMERS]))
    assert _lbs(rec["total_volume_kg"]) == 6000


def test_the_stored_total_agrees_with_session_tonnage_lbs():
    """One tonnage figure everywhere: the stored total equals the coach's own session tonnage over the same row."""
    from training.hevy_common import normalize_workout
    from training.muscle_volume import normalize_hevy_items, session_tonnage_lbs

    rec = normalize_workout(_wire([INCLINE_DB, LEG_PRESS, FARMERS]))
    (session,) = normalize_hevy_items([rec])
    assert session_tonnage_lbs(session) == pytest.approx(rec["total_volume_kg"] / KG_PER_LB, rel=1e-3)


def test_a_pre_rule_two_dumbbell_carry_total_is_never_doubled():
    """The dated convention: a two-dumbbell carry logged before 2026-10-27 was the TOTAL carried; with reps it would still
    count once. Proven on a synthetic carry-with-reps row so the date rule is exercised, not skipped."""
    from training.hevy_common import stored_total_volume_kg

    ex = [{"name": "Farmers Walk", "template_id": "50C613D0", "sets": [{"weight_kg": 10.0, "reps": 1}]}]
    assert stored_total_volume_kg(ex, "2026-10-20") == 10.0
    assert stored_total_volume_kg(ex, "2026-11-20") == 20.0
