"""tests/test_chat_fallbacks_checked_6019.py — a chat draft's 'If taken' names pass THE equivalence rule (#6019).

Owner ruling 2026-12-13: the chat draft's fallback names (`chat_safety.custom_fallbacks` -> `live_custom.fallbacks`, #6460) go
through the same test every engine swap passes — `library_integrity.substitution_problems` (the same purpose, function and
stimulus; no added joint stress, skill, impact or ballistic load), both sides joined to the library as the engine joins them
(`selection_engine.key_index`, reached through `live_session.swap_breaks`). A name the rule breaks, or cannot judge, is
dropped, never shown; a lift left with none prints no 'If taken' line. The same holds for the chat author's own copied
`If taken: …` line, which stood unchecked whenever the engine named nothing for that lift. A kept line's text is unchanged.

The 12-13 scan's two `['function']` lines judged the catalog key `db_shoulder_press` against the library directly; the engine
joins it by exact title to the library's `shoulder_press_dumbbell` (ADR-069: no template hint), so `test_the_engine_join_judges_
a_title_joined_served_key` pins that the check uses the join.

Every test drives the real `manage_hevy_routine draft_custom` tool with its reads stubbed at their seams (no AWS, no Hevy, no
AI) over the repo's catalog and library — variants of the library are in-test copies. Loads are synthetic.

Failing first on origin/main (a0696ec6d): the joint-stress, function and two authored-drop tests red there because the line
is shown; the valid-kept, db_shoulder_press and shared-title tests red on the missing `dropped` record / `_title_problems`.
Mutation controls, run on the lane: (M1) `live_custom.fallbacks` keeping every name (`problems = []`) -> the joint-stress and
function tests red; (M2) `_engine_fallback_wins` keeping an authored line without the check -> both authored-drop tests red;
(M3) `_title_problems` judging the raw catalog key instead of the library join (the scan's read) -> the valid-kept,
joint-stress, db_shoulder_press, authored-kept and shared-title tests red; (M4) `_title_problems` judging only the first entry of a shared
title -> the shared-title test reds. `selection_engine` is unchanged (the engine-path test).
"""

from __future__ import annotations

import copy
import json
import os
import pathlib
import sys
from contextlib import ExitStack
from typing import Any
from unittest.mock import patch

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "lambdas"))
sys.path.insert(0, str(REPO))

from training import (  # noqa: E402
    exercise_history as eh,
    hevy_note_grammar as g,
    library_integrity as li,
    live_custom,
    live_session,
    selection_engine as se,
)

DAY = "2026-12-14"
CATALOG: dict[str, Any] = json.loads((REPO / "config" / "movement_catalog.json").read_text(encoding="utf-8"))["movements"]
LAYER = {"state": "read", "totals": {"weight_bearing_hr_48h": 0.5, "walks_over_75_min_48h": 0}}
SERVED = "lateral_raise_machine"  # its one named fallback in the repo library is the dumbbell lateral raise
FALLBACK_LIB = "lateral_raise_dumbbell"


def _lift(key: str, lb: float, sets: int = 3, lo: int = 8, hi: int = 12, notes: str = "") -> dict[str, Any]:
    return {"movement_key": key, "sets": [{"weight_lbs": lb, "rep_range_start": lo, "rep_range_end": hi, "count": sets}], "notes": notes}


def _lifts(note: str = "") -> list[dict[str, Any]]:
    return [_lift("incline_db_press", 40), _lift(SERVED, 20, 3, 12, 15, notes=note), _lift("lat_pulldown", 90)]


def _lib(mutate=None) -> dict[str, Any]:
    out = copy.deepcopy(se.load_library_failsoft())
    if mutate:
        mutate(out["movements"])
    return out


def _draft(exercises: list[dict[str, Any]], lib: Any = ...) -> Any:
    """`manage_hevy_routine draft_custom` end to end, every read at its seam (as `test_draft_custom_safety_pass_6460`)."""
    from mcp import draft_standing_constraint as dcg, shared_quantities, tools_hevy_routine as t
    from mcp.recovery_authoring import derive_training_context

    slot = {"status": "inherited", "calendar": {"session_role": "upper_volume", "position_label": "fixture"}, "movements": [], "rule": "f"}
    captured: dict[str, Any] = {}
    with ExitStack() as st:
        st.enter_context(patch.object(dcg, "read_standing_constraint", lambda d: None))
        st.enter_context(patch.object(dcg, "_cardio_index_failsoft", lambda: {}))
        st.enter_context(patch.object(dcg, "protein_tripwire", lambda d: {"id": "protein_floor_missed", "state": "clear"}))
        st.enter_context(patch.object(shared_quantities, "recent_aerobic_layer", lambda d: LAYER))
        st.enter_context(patch.object(eh, "load_whoop_workout_index", lambda *a, **k: {}))
        st.enter_context(patch("training.cardio_cues.week_routines", lambda *a, **k: []))
        st.enter_context(patch("training.routine_repo.draft_versioned", side_effect=lambda ir: captured.setdefault("ir", ir)))
        st.enter_context(patch("mcp.draft_custom_session._history_index", return_value={}))
        st.enter_context(patch("mcp.draft_custom_session.inherit_program_session", return_value=slot))
        st.enter_context(patch("mcp.chat_safety._workouts", lambda d: []))
        st.enter_context(patch.object(t, "_gather_training_context", lambda d: derive_training_context(2, "moderate", d)))
        st.enter_context(patch.object(se, "load_overlay_failsoft", lambda: None))
        if lib is not ...:
            st.enter_context(patch.object(se, "load_library_failsoft", lambda: lib))
        out = t.tool_manage_hevy_routine(
            {
                "action": "draft_custom",
                "target_date": DAY,
                "archetype": "upper",
                "departure_reason": "fixture: the chat's own session for the fallback check",
                "exercises": exercises,
                "no_cardio": True,
            }
        )
    assert out.get("status") == "drafted_custom", out
    return captured["ir"]


def _fallback_lines(ir: Any) -> dict[str, list[str]]:
    return {str(b.movement_key): [ln for ln in str(b.notes or "").split("\n") if g.FALLBACK_RE.match(ln)] for b in ir.exercises}


# ── the engine's names on a chat lift ────────────────────────────────────────────────────────────────────────────────────
def test_a_valid_fallback_is_kept_with_its_text_unchanged():
    """Every name the repo library gives these lifts passes the rule, so the check changes nothing: the lines are the same
    as with the check switched off, and the served lift's line is the engine's own `fallback_line` of its titles."""
    ir = _draft(_lifts())
    with patch.object(live_session, "swap_breaks", lambda *a, **k: []):
        unchecked = _draft(_lifts())
    lines = _fallback_lines(ir)
    assert lines[SERVED] == [g.fallback_line(ir.inputs_snapshot["note_fallbacks"]["by_key"][SERVED])], lines
    assert lines == _fallback_lines(unchecked) and lines[SERVED]
    assert ir.inputs_snapshot["note_fallbacks"]["dropped"] == []


def test_a_fallback_that_adds_joint_stress_is_dropped_and_its_line_goes():
    """The served lift's one named fallback, raised to shoulder `high` in an in-test library copy: the engine's join still
    ranks it, but it breaks `joint_stress`, so the lift prints no 'If taken' line and the record names why."""

    def worse_shoulder(mv: dict[str, Any]) -> None:
        mv[FALLBACK_LIB]["joint_stress"] = {**mv[FALLBACK_LIB]["joint_stress"], "shoulder": "high"}

    lib = _lib(worse_shoulder)
    assert li.substitution_problems(lib, SERVED, FALLBACK_LIB) == ["joint_stress"]
    ir = _draft(_lifts(), lib=lib)
    lines = _fallback_lines(ir)
    assert lines[SERVED] == [], lines
    assert lines["lat_pulldown"], lines  # the other lifts keep theirs
    dropped = ir.inputs_snapshot["note_fallbacks"]["dropped"]
    assert {(d["movement_key"], d["problems"][0]) for d in dropped} == {(SERVED, "joint_stress")}, dropped
    assert SERVED not in ir.inputs_snapshot["note_fallbacks"]["by_key"]


def test_a_fallback_of_another_function_is_dropped_and_its_line_goes():
    def a_press(mv: dict[str, Any]) -> None:
        mv[FALLBACK_LIB].update(pattern="vertical_press", job="compound", target={**mv[FALLBACK_LIB]["target"], "primary": "front_delts"})

    lib = _lib(a_press)
    assert "function" in li.substitution_problems(lib, SERVED, FALLBACK_LIB)
    ir = _draft(_lifts(), lib=lib)
    assert _fallback_lines(ir)[SERVED] == []
    assert [d for d in ir.inputs_snapshot["note_fallbacks"]["dropped"] if d["movement_key"] == SERVED and "function" in d["problems"]]


def test_the_engine_join_judges_a_title_joined_served_key():
    """`db_shoulder_press` has no template hint (ADR-069); the engine joins it to the library by exact title. The check judges
    through that join, so the 12-13 line `If taken: Seated Shoulder Press (Machine).` is a judged, valid line — while the
    catalog key read raw, as the 12-13 scan read it, cannot be judged."""
    lib = se.load_library_failsoft()
    assert "db_shoulder_press" not in lib["movements"] and li.substitution_problems(lib, "db_shoulder_press", "x") == ["function"]
    rec = live_custom.fallbacks([type("B", (), {"movement_key": "db_shoulder_press"})()], CATALOG)
    assert rec["by_key"].get("db_shoulder_press") and rec["dropped"] == [], rec
    for title in rec["by_key"]["db_shoulder_press"]:
        assert live_custom.authored_fallback_problems("db_shoulder_press", g.fallback_line([title]) or "", CATALOG) == []


# ── the chat author's own copied line ────────────────────────────────────────────────────────────────────────────────────
def _no_named_fallbacks(mv: dict[str, Any]) -> None:
    mv[SERVED]["fallbacks"] = []  # the engine names nothing for the served lift, so the author's own line is what shows


def test_an_authored_line_naming_a_valid_fallback_is_kept_verbatim():
    ir = _draft(_lifts("If taken: Lateral Raise (Dumbbell)."), lib=_lib(_no_named_fallbacks))
    assert _fallback_lines(ir)[SERVED] == ["If taken: Lateral Raise (Dumbbell)."]
    assert "authored_dropped" not in ir.inputs_snapshot["note_fallbacks"]


def test_an_authored_line_the_rule_cannot_judge_is_dropped():
    """A name no catalog title matches cannot be judged: dropped, never shown."""
    ir = _draft(_lifts("If taken: Mystery Shoulder Machine."), lib=_lib(_no_named_fallbacks))
    assert _fallback_lines(ir)[SERVED] == []
    rows = ir.inputs_snapshot["note_fallbacks"]["authored_dropped"]
    assert rows == [{"movement_key": SERVED, "authored": "If taken: Mystery Shoulder Machine.", "problems": ["function"]}]


def test_an_authored_line_on_a_lift_the_library_does_not_hold_is_dropped():
    """The ruling's case: a served key the library does not know. The library copy drops the served lift's entry, so the
    engine names nothing and the author's line — a valid one had the lift been known — cannot be judged."""

    def unknown_served(mv: dict[str, Any]) -> None:
        mv.pop(SERVED)

    ir = _draft(_lifts("If taken: Lateral Raise (Dumbbell)."), lib=_lib(unknown_served))
    assert _fallback_lines(ir)[SERVED] == []
    assert ir.inputs_snapshot["note_fallbacks"]["authored_dropped"][0]["problems"] == ["function"]
    # a `tmpl:` block the catalog does not hold (a Hevy custom template) is the same: unjudgeable
    assert live_custom.authored_fallback_problems("tmpl:0000FFFF", "If taken: Lateral Raise (Dumbbell).", CATALOG) == ["function"]


# ── the engine path ──────────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_engine_path_is_unchanged():
    """The engine's own `selection_engine.note_fallbacks` (the engine draft's 'If taken' names) never runs the chat check: with
    the check forced to refuse every name, its output is identical. The check lives on the chat path only."""
    lib = se.load_library_failsoft()
    rot = {"selection": {"mode": se.mode(lib)}}
    keys = ["incline_db_press", SERVED, "lat_pulldown", "db_shoulder_press"]
    titled = se.note_fallbacks(rot, keys, CATALOG, lib=lib, overlay=None)
    assert titled["by_key"].get(SERVED), titled
    with patch.object(live_session, "swap_breaks", lambda *a, **k: ["function"]):
        assert se.note_fallbacks(rot, keys, CATALOG, lib=lib, overlay=None) == titled


def test_a_title_two_catalog_entries_share_is_judged_for_each_and_an_unknown_title_cannot_be_judged():
    """The chat path names a fallback by its catalog title; a title two entries share (the catalog has `Farmers Walk` twice)
    is judged for each entry and any break drops it. A title no entry carries breaks `function`."""
    ctx = {"lib": {}, "idx": {}, "by_title": {"twin title": ["twin_a", "twin_b"]}}
    with patch.object(live_session, "swap_breaks", lambda ck, fk, c: ["joint_stress"] if fk == "twin_b" else []):
        assert live_custom._title_problems(SERVED, "Twin Title", ctx) == ["joint_stress"]
        assert live_custom._title_problems(SERVED, "Nobody's Machine", ctx) == ["function"]
