"""tests/test_draft_custom_cardio_block_6380.py — a chat-built (draft_custom) routine carries the engine's cardio block (#6380).

Live finding (Hevy end-to-end review, 2026-11-29): 7 of 10 active routines from 11-16 to 11-27 had no cardio block and a
null `cardio_plan`, while he did cardio in every session. The engine draft appends the day's block from the charter's
cardio menu (`draft_standing_constraint.gate_draft`); `draft_custom` builds blocks straight from the chat's arguments and
never did. It now places the SAME block through the SAME call (`draft_standing_constraint.append_cardio`, reached via
`plan_cardio_pick.place_custom_cardio`) when the caller passed no cardio block, never duplicates one the caller passed,
and honours (and records) an explicit `no_cardio` request.

Offline: the draft path's reads are stubbed at the same seams `test_cardio_menu_dose_5076` stubs; no AWS, no Hevy.
Mutation controls, run on the lane: (M1) make `place_custom_cardio` return before placing -> the engine-parity test reds;
(M2) drop the caller-block check -> the no-duplicate test reds; (M3) ignore `no_cardio` -> the removal test reds.
"""

from __future__ import annotations

import os
import pathlib
import sys
from contextlib import ExitStack
from unittest.mock import patch

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "lambdas"))
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

from training import (  # noqa: E402
    exercise_history as eh,  # noqa: E402
    hevy_note_lint,
    session_block,
)
from training.hevy_compiler import to_create_body  # noqa: E402
from training.routine_ir import ExerciseBlock, RoutineSpec, Set  # noqa: E402
from training.routine_title import format_why_note  # noqa: E402

DAY = "2026-10-22"
LAYER = {"state": "read", "totals": {"weight_bearing_hr_48h": 0.5, "walks_over_75_min_48h": 0}}
LIFTS = [
    {"movement_key": "db_lateral_raise", "sets": [{"weight_lbs": 15, "rep_range_start": 12, "rep_range_end": 15, "count": 3}]},
    {"movement_key": "seated_incline_curl_dumbbell", "sets": [{"weight_lbs": 20, "rep_range_start": 8, "rep_range_end": 12, "count": 2}]},
    {"movement_key": "triceps_rope_pushdown", "sets": [{"weight_lbs": 40, "rep_range_start": 8, "rep_range_end": 15, "count": 2}]},
]
RIDE = {"movement_key": "cycling", "sets": [{"duration_seconds": 1200}], "notes": "Bike · 20 min · level 10 · easy"}


def _stubs(st: ExitStack) -> None:
    """The cardio placement's reads (`append_cardio`): no constraint, his walking layer, an empty week of cardio."""
    from mcp import draft_standing_constraint as dcg, shared_quantities

    st.enter_context(patch.object(dcg, "read_standing_constraint", lambda d: None))
    st.enter_context(patch.object(dcg, "_cardio_index_failsoft", lambda: {}))
    st.enter_context(patch.object(shared_quantities, "recent_aerobic_layer", lambda d: LAYER))
    st.enter_context(patch.object(eh, "load_whoop_workout_index", lambda *a, **k: {}))
    st.enter_context(patch("training.cardio_cues.week_routines", lambda *a, **k: []))


def _draft_custom(exercises: list[dict], **extra):
    from mcp import tools_hevy_routine as t

    slot = {
        "status": "inherited",
        "calendar": {"session_role": "shoulders_arms", "position_label": "fixture"},
        "movements": [],
        "rule": "f",
    }
    captured: dict = {}
    with ExitStack() as st:
        _stubs(st)
        st.enter_context(patch("training.routine_repo.draft_versioned", side_effect=lambda ir: captured.setdefault("ir", ir)))
        st.enter_context(patch("mcp.draft_custom_session._history_index", return_value={}))
        st.enter_context(patch("mcp.draft_custom_session.inherit_program_session", return_value=slot))
        out = t.tool_manage_hevy_routine(
            {
                "action": "draft_custom",
                "target_date": DAY,
                "archetype": "upper",
                "departure_reason": "fixture: the engine draft's lifts, copied by the chat",
                "exercises": exercises,
                **extra,
            }
        )
    assert out.get("status") == "drafted_custom", out
    return captured["ir"], out


def _engine_block():
    """What the engine path appends on the same day to an upper routine (`gate_draft`)."""
    from mcp import draft_standing_constraint as dcg

    ideal = RoutineSpec(
        routine_id="fixture-6380",
        target_date=DAY,
        archetype="upper",
        variant="ideal",
        exercises=[ExerciseBlock(movement_key="db_lateral_raise", sets=[Set(weight_kg=7.0, reps=12)], rationale_tag="accessory:x")],
    )
    with ExitStack() as st:
        _stubs(st)
        st.enter_context(patch.object(dcg, "protein_tripwire", lambda d: {"id": dcg.GREEN_TRIPWIRE, "state": "clear"}))
        dcg.gate_draft(ideal, DAY, lambda c, w: {})
    return ideal.exercises[-1], ideal.inputs_snapshot["cardio_plan"]


def _cardio(ir) -> list:
    from training import cardio_note

    return [b for b in ir.exercises if cardio_note.machine_for(b.movement_key)]


def test_a_chat_draft_of_the_engine_lifts_gets_the_engines_cardio_block_and_plan():
    engine, engine_plan = _engine_block()
    ir, out = _draft_custom(LIFTS)
    cardio = _cardio(ir)
    assert len(cardio) == 1, [b.movement_key for b in ir.exercises]
    block = cardio[0]
    assert ir.exercises[-1] is block  # after the last lift, as the engine places it
    assert (block.movement_key, block.rationale_tag, [s.duration_seconds for s in block.sets]) == (
        engine.movement_key,
        engine.rationale_tag,
        [s.duration_seconds for s in engine.sets],
    )
    plan = ir.inputs_snapshot["cardio_plan"]
    assert plan and plan["movement_minutes"] == engine_plan["movement_minutes"]
    assert ir.inputs_snapshot["cardio_block"]["placed"] is True and out["cardio_block"]["placed"] is True
    assert ir.inputs_snapshot.get("cardio_pick")
    # it survives to the wire the commit pushes, and the session block's low-energy line names the cardio it now has
    why = session_block.why_note_for(ir, format_why_note(ir))
    body = to_create_body(ir, lambda k: "T-" + k, why_note=why)
    assert body["routine"]["exercises"][-1]["notes"] == block.notes
    assert hevy_note_lint.lint_wire(body, ir).problems == [] or all(p.rule == "L4" for p in hevy_note_lint.lint_wire(body, ir).problems)


def test_a_caller_cardio_block_is_never_duplicated():
    ir, out = _draft_custom(LIFTS + [RIDE])
    assert [b.movement_key for b in _cardio(ir)] == ["cycling"]
    assert ir.inputs_snapshot["cardio_block"] == {"placed": False, "reason": "the caller's draft carries a cardio block"}


def test_an_explicit_removal_is_honoured_and_recorded():
    ir, out = _draft_custom(LIFTS, no_cardio="hotel gym, no machines free")
    assert _cardio(ir) == []
    rec = ir.inputs_snapshot["cardio_block"]
    assert rec == {"placed": False, "removed_by_request": "hotel gym, no machines free"} == out["cardio_block"]
    assert any("no_cardio" in ln for ln in ir.rationale), ir.rationale


def test_a_session_with_no_lift_gets_no_block():
    stretch = {"movement_key": "stretching", "sets": [{"duration_seconds": 600}]}
    ir, _ = _draft_custom([stretch, RIDE])
    assert [b.movement_key for b in _cardio(ir)] == ["cycling"]
