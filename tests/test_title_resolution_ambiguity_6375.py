"""tests/test_title_resolution_ambiguity_6375.py — a bare, ambiguous exercise title is refused, never quietly swapped.

THE DEFECT (#6375). `draft_custom` resolves a title through six steps. Step 4 (token-subset over the Hevy index) REFUSED
"Deadlift" as ambiguous — and step 5 (contains-match over the curated catalog) then picked the first reviewed entry
whose title contained it: Sumo Deadlift (`kettlebell_deadlift`). Same class: "Squat" -> goblet_squat, "Bench Press" ->
db_bench_press_flat, "Row" -> machine_row, "Fly" -> cable_chest_fly. The draft never showed the substituted title.

Fixture = the wire: the REAL curated catalog (`config/movement_catalog.json`, whose reviewed entries are the five wrong
answers) and a template index in the shape `hevy_template_index.json` has (`normalized title -> {id, title}`), holding
the titles the live index returned for each bare name on 2026-11-29 (Hevy's public catalogue names; ids synthetic).
"""

from __future__ import annotations

import pytest

from mcp import hevy_resolution as res, tools_hevy_routine as t

_LIVE_TITLES = [
    "DB Stiff Legged Deadlift",
    "Deadlift (Band)",
    "Deadlift (Barbell)",
    "Deadlift (Dumbbell)",
    "Deadlift (Kettlebell)",
    "Sumo Deadlift",
    "Squat (Barbell)",
    "Goblet Squat",
    "Box Squat (Barbell)",
    "Belt Squat (Machine)",
    "Bench Press (Barbell)",
    "Bench Press (Dumbbell)",
    "Bench Press (Cable)",
    "Decline Bench Press (Barbell)",
    "Bent Over Row (Barbell)",
    "Seated Row (Machine)",
    "1 Arm High Cable Row",
    "Cable Fly Crossovers",
    "Chest Fly (Dumbbell)",
    "Chest Fly (Machine)",
    "Seated Leg Curl (Machine)",
]
INDEX = {res._normalize_title(title): {"id": f"ID{i:06d}", "title": title} for i, title in enumerate(_LIVE_TITLES)}
WRONG_ANSWERS = {
    "Deadlift": "kettlebell_deadlift",
    "Squat": "goblet_squat",
    "Bench Press": "db_bench_press_flat",
    "Row": "machine_row",
    "Fly": "cable_chest_fly",
}


class _NoLiveMatch(res._LiveWalk):
    def __init__(self):
        super().__init__(list_templates_fn=lambda page=1, page_size=100: {"exercise_templates": []})


@pytest.fixture
def index(monkeypatch):
    monkeypatch.setattr(res, "_template_index", lambda force=False: INDEX)
    monkeypatch.setattr(t, "_template_index", lambda force=False: INDEX)
    return INDEX


@pytest.mark.parametrize("bare", sorted(WRONG_ANSWERS))
def test_a_bare_ambiguous_title_is_refused_with_candidates_not_swapped(index, bare):
    catalog = t._catalog_movements()
    assert catalog[WRONG_ANSWERS[bare]].get("reviewed", True), "fixture: the wrong answer is a reviewed catalog entry"
    walk = _NoLiveMatch()
    got = t._resolve_movement_key({"title": bare}, catalog, walk)
    assert got != WRONG_ANSWERS[bare], f"{bare!r} quietly resolved to {got}"
    assert got is None
    assert len(walk.ambiguous[bare]) > 1, "the refusal carries the candidates"
    assert bare in res.ambiguity_note(walk) and "ambiguous" in res.ambiguity_note(walk)


def test_NEGATIVE_CONTROL_an_unambiguous_full_title_still_resolves(index):
    catalog = t._catalog_movements()
    walk = _NoLiveMatch()
    assert t._resolve_movement_key({"title": "Deadlift (Barbell)"}, catalog, walk) == "tmpl:" + INDEX["deadlift (barbell)"]["id"]
    assert walk.resolved_as == {} and walk.ambiguous == {}, "an exact title is echoed nowhere"


def test_a_non_exact_resolution_is_recorded_for_the_echo(index):
    walk = _NoLiveMatch()
    got = t._resolve_movement_key({"title": "Leg Curl (Machine)"}, t._catalog_movements(), walk)
    assert got == "tmpl:" + INDEX["seated leg curl (machine)"]["id"]
    assert walk.resolved_as == {"Leg Curl (Machine)": "Seated Leg Curl (Machine)"}
    assert res.resolved_titles(walk) == {"resolved_titles": ["'Leg Curl (Machine)' -> 'Seated Leg Curl (Machine)'"]}


def test_draft_custom_echoes_the_resolved_title_and_names_the_ambiguity(index, monkeypatch):
    from tests.hevy_identity_fakes import install_store

    install_store(monkeypatch)
    monkeypatch.setattr(t, "_LiveWalk", _NoLiveMatch)
    monkeypatch.setattr("common.pacific_time.pacific_today", lambda: "2026-11-15")
    monkeypatch.setattr("mcp.draft_custom_session._history_failsoft", lambda reader: ({}, "fixture: no history read"))
    sets = [{"weight_lbs": 50, "reps": 10, "count": 3}]
    ok = t.tool_manage_hevy_routine(
        {
            "action": "draft_custom",
            "target_date": "2026-11-15",
            "archetype": "lower",
            "departure_reason": "fixture: the resolution path is the subject",
            "exercises": [{"title": "Leg Curl (Machine)", "sets": sets}, {"title": "Deadlift (Barbell)", "sets": sets}],
        }
    )
    assert ok.get("status") == "drafted_custom", ok
    assert ok["resolved_titles"] == ["'Leg Curl (Machine)' -> 'Seated Leg Curl (Machine)'"]

    refused = t.tool_manage_hevy_routine(
        {
            "action": "draft_custom",
            "target_date": "2026-11-15",
            "archetype": "lower",
            "departure_reason": "fixture: the resolution path is the subject",
            "exercises": [{"title": "Deadlift", "sets": sets}],
        }
    )
    assert refused.get("error_code") == "MOVEMENT_UNMAPPABLE", refused
    assert "'Deadlift' is ambiguous" in refused["error"] and "Deadlift (Barbell)" in refused["error"]
