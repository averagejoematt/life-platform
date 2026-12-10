"""#6384 follow-up: the weekly panel tallies traps as its own row, read from the catalog's `fine_muscle`."""

import json
import pathlib

from training import panel_rubric

REPO = pathlib.Path(__file__).resolve().parent.parent
MOVEMENTS = json.loads((REPO / "config" / "movement_catalog.json").read_text())["movements"]
BACK_ONLY = {"title": "Cable Row", "primary_muscle": "back"}


def _muscle(key):
    e = MOVEMENTS[key]
    return panel_rubric._muscle(e, e["title"])


def test_every_fine_muscle_entry_is_tallied_under_traps_not_back():
    keys = [k for k, e in MOVEMENTS.items() if e.get("fine_muscle") == "traps"]
    assert keys and "farmers_walk" in keys and "shrug_barbell" in keys
    assert {_muscle(k) for k in keys} == {"traps"}


def test_an_entry_without_fine_muscle_keeps_its_primary_muscle():
    assert panel_rubric._muscle(BACK_ONLY, "Cable Row") == "back"
    assert panel_rubric._muscle({"primary_muscle": "back"}, "Dumbbell Shrug") == "back"  # the title no longer decides traps


def test_traps_sets_are_their_own_row_and_count_once_in_the_pull_total():
    f = {"sets_by_muscle": {"back": 10, "traps": 2, "chest": 6}}
    score, why = panel_rubric.check_pull_push(f)
    assert why == "back 10 + traps 2 sets vs chest 6 sets" and score == 10.0
    # a plan with no traps keeps the old evidence text
    assert panel_rubric.check_pull_push({"sets_by_muscle": {"back": 10, "chest": 6}})[1] == "back 10 sets vs chest 6 sets"
    # traps alone moves the ratio exactly once
    assert panel_rubric.check_pull_push({"sets_by_muscle": {"back": 2, "traps": 2, "chest": 8}})[0] == 5.0
