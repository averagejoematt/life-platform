"""tests/test_draft_custom_note_rewriter_lints_clean.py — the draft_custom note rewriter's output passes hevy-note-lint.

Live, 2026-11-29, the shoulders + arms custom routine (committed bfb1b9d6): the rewriter (`draft_custom_session.
compose_custom_notes` -> `lift_note.compose_blocks`) and the linter (`hevy_note_lint.lint_wire`, docs/coaching/
HEVY_NOTE_STANDARD.md) disagreed on two things —

  1. CARRY. The chat named the carry by its Hevy title, `Farmers Walk`. The catalog's `farmers_walk` entry is unreviewed, so
     the title resolves through the Hevy index to `tmpl:50C613D0`; the composer looked the key up in the catalog, found
     nothing, lost the carry family and wrote a LIFT note (`RPE 8–9` / the cue) — lint L3, L11 and L4 refused it. The
     linter resolves a `tmpl:` key through `hevy_template_id_hint` (`entry_for`); the composer now does the same.
  2. SESSION BLOCK. The chat copied the engine draft's exercise-1 note, session block included. The block's first ` · `
     segment, the day label `Shoulders + arms`, read as a clean authored cue and came back UNDER the block
     (`…\\n\\nShoulders + arms`), with or without the routine-level `notes` argument. The block is taken off the authored
     text before the author's lines are read.

Every carry / cardio / session-block case below runs through BOTH the rewriter and the linter. The cardio `RPE _` first
line is the ruled RPE capture prompt (#5796, `hevy_note_grammar.CARDIO_RPE_CAPTURE_LINE`) — asserted as present, by design.

Mutation controls (in-test): `test_control_*` put each old behaviour back and assert the linter (or the stray-label check)
goes red. Fixtures: exercise titles, published loads and the coach's note text only.
"""

from __future__ import annotations

import os
import sys
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")

REPO = Path(__file__).resolve().parents[1]
for p in (REPO / "lambdas", REPO, REPO / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from training import hevy_note_grammar, hevy_note_lint, lift_note, session_block  # noqa: E402
from training.exercise_history import CARRY_INDEX_PREFIX  # noqa: E402
from training.hevy_compiler import to_create_body  # noqa: E402
from training.routine_title import format_why_note  # noqa: E402

LB = 0.45359237
FARMERS_TID = "50C613D0"
LIVE_CARRY_NOTE = (
    "RPE 8–9 · 70 lb per hand to start\nTall, ribs down, bells off your legs.\nBoth RPE 7 or less → heavier next time.\n"
    "Steps go in the yards box."
)
ENGINE_BLOCK = (
    "Shoulders + arms · RPE 8–9 on big lifts\nLow energy → first 2 lifts + easy cardio.\n"
    "Top reps at RPE 7 or less → +10 lb on later sets; 7.5–8.5 → +5 lb.\n"
    "Dumbbells under 40 lb or a machine: next step only. One load change per lift."
)
TEMPLATE_INDEX = {"Farmers Walk": FARMERS_TID, "Lateral Raise (Machine)": "D5D0354D"}
HISTORY = {CARRY_INDEX_PREFIX + FARMERS_TID: [{"date": "2026-11-22", "top_weight_kg": 70 * LB}]}
PRESS = {"movement_key": "db_shoulder_press", "sets": [{"weight_lbs": 95, "reps": 8, "count": 3}]}
RAISE = {"title": "Lateral Raise (Machine)", "sets": [{"weight_lbs": 20, "rep_range_start": 12, "rep_range_end": 15, "count": 3}]}


def _carry(how: str, note: str | None = LIVE_CARRY_NOTE) -> dict:
    ref = {"title": "Farmers Walk"} if how == "title" else {"movement_key": "farmers_walk"}
    return {**ref, "sets": [{"weight_lbs": 70, "distance_meters": 40, "count": 2}], **({"notes": note} if note else {})}


def _bike(note: str | None = "Easy spin.") -> dict:
    return {"movement_key": "cycling", "sets": [{"duration_seconds": 1200}], **({"notes": note} if note else {})}


def _draft(exercises: list[dict], notes: str | None = None) -> tuple[object, dict, object]:
    """draft_custom offline (no store, no Hevy, no history read), then the compiled wire body and its lint."""
    from mcp import tools_hevy_routine as t

    captured: dict = {}
    slot = {"status": "inherited", "calendar": {"session_role": "shoulders_arms", "position_label": "fixture"}, "movements": []}
    with ExitStack() as st:
        st.enter_context(patch("training.routine_repo.draft_versioned", side_effect=lambda ir: captured.setdefault("ir", ir)))
        st.enter_context(patch("mcp.draft_custom_session._history_index", return_value=HISTORY))
        st.enter_context(patch("mcp.draft_custom_session.inherit_program_session", return_value=slot))
        st.enter_context(patch("mcp.shared_quantities.recent_aerobic_layer", return_value=None))
        index = {t._normalize_title(title): {"id": tid} for title, tid in TEMPLATE_INDEX.items()}  # the Hevy index, offline
        # the cardio composer, offline: his ride history from the #5428 cardio fixtures, no Whoop read
        import test_cardio_notes_standard_5428 as cardio_fx
        from training import cardio_cues

        real = cardio_cues.attach_cardio_cues
        rides = {cardio_fx.CYCLING_TID: list(cardio_fx.HISTORY)}
        st.enter_context(
            patch("training.routine_generator.attach_cardio_cues", lambda spec, **kw: real(spec, cardio_index=rides, whoop_index={}, **kw))
        )
        st.enter_context(patch("mcp.tools_hevy_routine._template_index", return_value=index))
        args = {
            "action": "draft_custom",
            "target_date": "2026-11-29",
            "archetype": "upper",
            "departure_reason": "fixture: the 2026-11-29 shoulders + arms chat draft",
            "exercises": exercises,
        }
        if notes is not None:
            args["notes"] = notes
        out = t.tool_manage_hevy_routine(args)
    assert out.get("status") == "drafted_custom", out
    ir = captured["ir"]
    why = session_block.why_note_for(ir, format_why_note(ir))
    body = to_create_body(ir, lambda k: "T-" + k, why_note=why)
    return ir, body, hevy_note_lint.lint_wire(body, ir)


def _wire(ir, body) -> dict[str, str]:
    return {str(b.movement_key): e.get("notes") or "" for b, e in zip(ir.exercises, body["routine"]["exercises"])}


def _stray_labels(note: str) -> list[str]:
    """Day labels under exercise 1's session block (the block's own first line excepted)."""
    _block, own = session_block.split(note)
    labels = set(session_block.DAY_LABELS.values())
    return [ln for ln in own.split("\n") if ln.strip() in labels]


CASES = {
    "carry_by_title": [PRESS, RAISE, _carry("title")],
    "carry_by_key": [PRESS, RAISE, _carry("key")],
    "carry_by_title_no_note": [PRESS, RAISE, _carry("title", None)],
    "cardio_easy_after_lifts": [PRESS, RAISE, _carry("title"), _bike()],
    "cardio_no_note": [PRESS, RAISE, _bike(None)],
    "session_block_copied": [{**PRESS, "notes": ENGINE_BLOCK}, RAISE, _carry("title"), _bike()],
    "session_block_copied_with_own_cue": [{**PRESS, "notes": ENGINE_BLOCK + "\n\nBrace, press straight up."}, RAISE, _carry("title")],
    "session_block_stacked_label": [{**PRESS, "notes": ENGINE_BLOCK + "\n\nShoulders + arms"}, RAISE, _carry("title"), _bike()],
}


@pytest.mark.parametrize("session_notes", [None, "Shoulders + arms"], ids=["no_notes_arg", "notes_arg"])
@pytest.mark.parametrize("case", sorted(CASES))
def test_every_carry_cardio_and_session_block_case_lints_clean(case, session_notes):
    ir, body, lint = _draft([dict(e) for e in CASES[case]], notes=session_notes)
    assert lint.ok, (case, lint.lines())
    wire = _wire(ir, body)
    first = body["routine"]["exercises"][0]["notes"] or ""
    assert first.startswith("Shoulders + arms · RPE "), first  # ONE session block, at the head of exercise 1
    assert first.count("Shoulders + arms") == 1 and _stray_labels(first) == [], first
    for key, note in wire.items():
        if key in ("farmers_walk", "tmpl:" + FARMERS_TID):
            lines = note.split("\n")
            assert lines[-1] == hevy_note_grammar.CARRY_STEPS_LINE, note  # L11
            assert lines[1] == hevy_note_grammar.CARRY_CUE, note
        if key == "cycling":
            assert note.split("\n")[0] == hevy_note_grammar.CARDIO_RPE_CAPTURE_LINE, note  # #5796: the ruled capture prompt


def test_the_live_carry_by_title_keeps_its_start_load_and_the_carry_grammar():
    ir, body, lint = _draft([dict(e) for e in CASES["carry_by_title"]])
    note = _wire(ir, body)["tmpl:" + FARMERS_TID]
    assert note.split("\n")[0].startswith("RPE 8–9 · 70 lb per hand to start"), note
    assert lint.ok, lint.lines()


def test_control_the_old_catalog_lookup_reds_the_carry_by_title():
    """Must-fail control: the composer's old `catalog.get(key)` lookup — the 11-29 wire (L3, L11, L4)."""
    with patch.object(lift_note, "catalog_entry", lambda key, cat: (cat or {}).get(key) or {}):
        _ir, _body, lint = _draft([dict(e) for e in CASES["carry_by_title"]])
    codes = {p.rule for p in lint.problems}
    assert not lint.ok and {"L3", "L11", "L4"} <= codes, lint.lines()


def test_control_reading_the_copied_block_as_authored_text_stacks_the_day_label():
    """Must-fail control: the block left on the authored text — the stray `Shoulders + arms` under the block comes back."""
    from mcp import draft_custom_session

    with patch.object(draft_custom_session, "_without_session_block", lambda note: str(note or "")):
        ir, body, _lint = _draft([dict(e) for e in CASES["session_block_copied"]])
    assert _stray_labels(body["routine"]["exercises"][0]["notes"]) == ["Shoulders + arms"]
