"""tests/test_draft_custom_safety_pass_6460.py — a chat-built routine gets the engine draft's safety pass (#6460).

The 2026-11-30 Hevy workflows review: every routine he trained from since 11-22 came from `manage_hevy_routine
draft_custom`, which skipped the pass the engine's own draft runs once the exercise library is approved — no joint-wide pain
hold or route and no stop line, no isolation cap, no 'If taken' lines (`compose_blocks` was called without `fallbacks=`), no
recovery branches, and the in-session "+10/+5 lb on later sets" step on 12 of 12 chat routines, which the owner retired
everywhere on 2026-11-30 (decision 9). Each test below drives the real `draft_custom` tool with its reads stubbed at their
seams (no AWS, no Hevy, no AI); the library and catalog are the repo's config copies (the library is `approved`, so live).

Failing first on origin/main (7d2e89d07): the step-line, 'If taken', pain, isolation-cap, recovery-branch and `safety_pass`
tests all red there. Mutation controls, run on the lane: (M1) `live_custom.plan` returning before the joint rule -> the pain
and isolation tests red; (M2) `chat_safety.custom_fallbacks` returning None -> the 'If taken' test reds; (M3)
`session_block.render` writing `hevy_note_grammar.LOAD_RULE_LINES` again -> the step-line tests red; (M4) `_tier` naming an
unreviewed custom -> the ranking test reds.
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
    exercise_library as xl,
    hevy_note_grammar as g,
    hevy_note_lint,
    live_custom,
    live_program,
    live_safety,
    live_session,
    selection_engine as se,
    session_block,
)
from training.hevy_compiler import to_create_body  # noqa: E402

DAY = "2026-11-30"
KG = 0.45359237
CATALOG: dict[str, Any] = json.loads((REPO / "config" / "movement_catalog.json").read_text(encoding="utf-8"))["movements"]
LAYER = {"state": "read", "totals": {"weight_bearing_hr_48h": 0.5, "walks_over_75_min_48h": 0}}
INCLINE_TID = CATALOG["incline_db_press"]["hevy_template_id_hint"]
PUSHDOWN_TID = CATALOG["cable_tricep_pushdown"]["hevy_template_id_hint"]


def _lift(key: str, lb: float, sets: int = 3, lo: int = 8, hi: int = 12, notes: str = "") -> dict[str, Any]:
    return {"movement_key": key, "sets": [{"weight_lbs": lb, "rep_range_start": lo, "rep_range_end": hi, "count": sets}], "notes": notes}


UPPER = [
    _lift("incline_db_press", 60),
    _lift("lat_pulldown", 120),
    _lift("cable_tricep_pushdown", 50, 2, 10, 15),
    _lift("bicep_curl_machine", 70, 2, 10, 15),
]


def _pain(tid: str, note: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """A classed overlay flagging `tid` (the #5806 pain class) and the Hevy record whose latest note on it is `note`."""
    overlay = {"pain_source": xl.PAIN_SOURCE_ID, "per_template": {tid: {"note_signals": {"pain_flag": True}}}}
    workouts = [{"date": "2026-11-28", "exercises": [{"template_id": tid, "notes": note, "sets": [{"weight_kg": 27.2, "reps": 10}]}]}]
    return overlay, workouts


def _history(tid: str, lb: float, reps: int = 15, rpe: float = 8.0) -> dict[str, list]:
    return {tid: [{"date": "2026-11-26", "sets": [{"weight_kg": lb * KG, "reps": reps, "rpe": rpe}] * 2}]}


def _draft(
    exercises: list[dict[str, Any]],
    overlay: dict[str, Any] | None = None,
    workouts: list[dict[str, Any]] | None = None,
    history: dict[str, list] | None = None,
    lib: Any = ...,
    role: str = "upper_volume",
) -> tuple[Any, dict[str, Any]]:
    """`manage_hevy_routine draft_custom` end to end, every read at its seam: the slot (its role), the history index, the
    pain record and overlay, the training context and protein reads, and the cardio placement's reads."""
    from mcp import draft_standing_constraint as dcg, shared_quantities, tools_hevy_routine as t
    from mcp.recovery_authoring import derive_training_context

    slot = {"status": "inherited", "calendar": {"session_role": role, "position_label": "fixture"}, "movements": [], "rule": "f"}
    captured: dict[str, Any] = {}
    with ExitStack() as st:
        st.enter_context(patch.object(dcg, "read_standing_constraint", lambda d: None))
        st.enter_context(patch.object(dcg, "_cardio_index_failsoft", lambda: {}))
        st.enter_context(patch.object(dcg, "protein_tripwire", lambda d: {"id": "protein_floor_missed", "state": "clear"}))
        st.enter_context(patch.object(shared_quantities, "recent_aerobic_layer", lambda d: LAYER))
        st.enter_context(patch.object(eh, "load_whoop_workout_index", lambda *a, **k: {}))
        st.enter_context(patch("training.cardio_cues.week_routines", lambda *a, **k: []))
        st.enter_context(patch("training.routine_repo.draft_versioned", side_effect=lambda ir: captured.setdefault("ir", ir)))
        st.enter_context(patch("mcp.draft_custom_session._history_index", return_value=history or {}))
        st.enter_context(patch("mcp.draft_custom_session.inherit_program_session", return_value=slot))
        st.enter_context(patch("mcp.chat_safety._workouts", lambda d: list(workouts or [])))
        st.enter_context(patch.object(t, "_gather_training_context", lambda d: derive_training_context(2, "moderate", d)))
        st.enter_context(patch.object(se, "load_overlay_failsoft", lambda: overlay))
        if lib is not ...:
            st.enter_context(patch.object(se, "load_library_failsoft", lambda: lib))
        out = t.tool_manage_hevy_routine(
            {
                "action": "draft_custom",
                "target_date": DAY,
                "archetype": "upper",
                "departure_reason": "fixture: the chat's own session for the safety pass",
                "exercises": exercises,
                "no_cardio": True,
            }
        )
    assert out.get("status") == "drafted_custom", out
    return captured["ir"], out


def _wire(ir: Any) -> list[dict[str, Any]]:
    return to_create_body(ir, lambda k: "T-" + k, why_note=session_block.why_note_for(ir, ""))["routine"]["exercises"]


def _notes(ir: Any) -> dict[str, str]:
    return {str(b.movement_key): str(b.notes or "") for b in ir.exercises}


def _steps(texts: Any) -> list[str]:
    return [ln for t in texts for ln in str(t or "").split("\n") if g.is_in_session_step(ln)]


# ── the in-session step line: retired everywhere ───────────────────────────────────────────────────────────────────────────
def test_a_chat_routine_carries_no_in_session_step_line_and_keeps_the_low_energy_line():
    """12 of 12 committed chat routines printed `Top reps at RPE 7 or less → +10 lb on later sets; …` (session_block
    .place_on_first). Owner ruling 2026-11-30 (decision 9): retired everywhere; the R7 low-energy line stays."""
    ir, out = _draft(UPPER, history=_history(PUSHDOWN_TID, 50.0))
    wire = _wire(ir)
    assert _steps(_notes(ir).values()) == [] and _steps(w["notes"] for w in wire) == []
    block = session_block.block_of(ir).split("\n")
    assert block == ["Upper volume · RPE 8–9 on big lifts", g.LOW_ENERGY_LINE], block
    lint = hevy_note_lint.lint_wire({"routine": {"title": "t", "exercises": wire}}, ir, catalog=CATALOG)
    assert not [p for p in lint.lines() if "in-session" in p], lint.lines()
    assert out["safety_pass"]["step_lines_removed"] == 0  # nothing to strip: no builder writes the step any more


def test_no_writer_on_either_path_prints_the_step():
    """The engine's shadow draft (no live mark), the live one, the chat's, a role's WHY block and every builder: one block
    for one routine, and no in-session step in any of them (#6460: retired at the source, `hevy_note_grammar.rule_lines`)."""
    from training.routine_title import _ROLE_WHY

    chat, _ = _draft(UPPER)
    shadow = copy.deepcopy(chat)
    shadow.inputs_snapshot = {"calendar": {"session_role": "upper_volume"}}
    live = copy.deepcopy(shadow)
    live.inputs_snapshot["session_prescription"] = {live_session.MARK: {}}
    assert session_block.render_for(shadow) == session_block.render_for(live) == session_block.block_of(chat)
    for sets, others in ((1, False), (1, True), (2, True)):
        assert _steps([session_block.render("Upper volume", (8, 9), 5, None, sets, others), g.session_block("Upper volume", (8, 9))]) == []
    assert _steps(_ROLE_WHY.values()) == []
    assert _steps([g.held_top_line(15, stack=True), g.held_top_line(12, row_lb=95, step_lb=5), g.carry_adjust_line(5)]) == []


# ── 'If taken' lines ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_chat_lifts_carry_the_engines_if_taken_lines():
    """`draft_custom_session.compose_custom_notes` called `lift_note.compose_blocks` without `fallbacks=` (10 fallback lines
    across 60 chat lifts). It now passes the engine's names (`selection_engine.note_fallbacks`), on the wire under live."""
    ir, out = _draft(UPPER)
    lines = [ln for n in _notes(ir).values() for ln in n.split("\n") if g.FALLBACK_RE.match(ln)]
    assert lines and ir.inputs_snapshot["note_fallbacks"]["render"] is True, _notes(ir)
    assert out["safety_pass"]["fallback_lines"] == len(lines) and "If taken" in out["safety_pass"]["say"]
    named = ir.inputs_snapshot["note_fallbacks"]["by_key"]
    assert set(named) <= {e["movement_key"] for e in UPPER}


def test_a_tmpl_block_gets_its_catalog_movements_fallbacks():
    """A title the chat resolved to a Hevy template (`tmpl:<id>`, 5 of 6 blocks on 11-29) joins the catalog by its template id."""
    tid = CATALOG["lat_pulldown"]["hevy_template_id_hint"]
    by_key = live_custom.fallbacks([type("B", (), {"movement_key": f"tmpl:{tid}"})()], CATALOG)["by_key"]
    plain = live_custom.fallbacks([type("B", (), {"movement_key": "lat_pulldown"})()], CATALOG)["by_key"]
    assert by_key == {f"tmpl:{tid}": plain["lat_pulldown"]} and plain["lat_pulldown"]


def test_fallbacks_rank_reviewed_standard_items_first_and_never_name_an_unreviewed_custom():
    lib = se.load_library_failsoft()
    idx = se.key_index(lib, CATALOG)
    block = [type("B", (), {"movement_key": "bicep_curl_machine"})()]
    names = live_custom.fallbacks(block, CATALOG)["by_key"]["bicep_curl_machine"]
    by_title = {str(c.get("title")): k for k, c in CATALOG.items()}
    first = by_title[names[0]]
    entry = lib["movements"][idx["to_lib"][first]]
    assert live_custom._tier(first, lib, idx) == 0

    def variant(reviewed: bool, template_id: str) -> dict[str, Any]:
        out = copy.deepcopy(lib)
        e = out["movements"][idx["to_lib"][first]]
        e["objective_inputs"] = {**(entry.get("objective_inputs") or {}), "reviewed": reviewed}
        e["template_id"] = template_id
        return out

    with patch.object(se, "load_library_failsoft", lambda: variant(False, "0a030723-d433-476c-9dca-b185f9e065c5")):
        custom = live_custom.fallbacks(block, CATALOG)["by_key"].get("bicep_curl_machine") or []
    assert names[0] not in custom, custom  # an unreviewed custom is never named
    with patch.object(se, "load_library_failsoft", lambda: variant(False, str(entry.get("template_id")))):
        unreviewed = live_custom.fallbacks(block, CATALOG)["by_key"]["bicep_curl_machine"]
    assert names[0] in unreviewed and unreviewed[0] != names[0], unreviewed  # kept, after the reviewed items


# ── the pain rule: hold, route, stop line, isolation cap ─────────────────────────────────────────────────────────────────
def _engine_decision(overlay: dict[str, Any], workouts: list[dict[str, Any]]) -> dict[str, Any]:
    """What the ENGINE's joint rule decides for the same lifts (its own functions over an engine-shaped prescription)."""
    lib = se.load_library_failsoft()
    with patch.object(se, "load_overlay_failsoft", lambda: overlay):
        ctx, _ = live_session.pain_context(lib, CATALOG, workouts, DAY, "upper_volume")
    rx = {
        "session_role": "upper_volume",
        "exposures": [{"movement_key": e["movement_key"], "kind": "accessory", "intensity": "accessory"} for e in UPPER],
    }
    flags = live_program.joint_flags(ctx, workouts, set(ctx["discomfort"]) | set(ctx["light_discomfort"]))
    live_program.apply_joint_rule(rx, ctx, {}, flags)
    return {e.get("live_swap", {}).get("from") or e["movement_key"]: e for e in rx["exposures"]}


def test_a_fresh_pain_flag_holds_and_routes_the_authored_lifts_like_the_engine():
    """An elbow pain note at 5/10 on the incline press (above the mild line): the engine routes the flagged lift to a
    reviewed pain-free member and holds every lift loading the elbow at moderate+ (load held, RPE <= 8, the stop line). The
    chat's draft now does the same, on the authored rows: the pushdown's 50 lb comes down to last time's 45 lb."""
    overlay, workouts = _pain(INCLINE_TID, "elbow pain 5/10 on the press")
    ir, out = _draft(UPPER, overlay, workouts, _history(PUSHDOWN_TID, 45.0))
    engine = _engine_decision(overlay, workouts)
    served = {str(b.movement_key) for b in ir.exercises}
    assert "incline_db_press" not in served and engine["incline_db_press"]["movement_key"] in served
    stop = live_safety.stop_line(5.0)
    rpe = live_program.PAIN_RULE["pain_rpe"]["value"]
    for key in ("cable_tricep_pushdown", "bicep_curl_machine"):
        assert (engine[key].get("live_load") or {}).get("hold") and engine[key]["live_stop"] == stop
        note = _notes(ir)[key]
        assert stop in note.split("\n") and note.split("\n")[0] == f"RPE {rpe}", note
    pushdown = next(b for b in ir.exercises if b.movement_key == "cable_tricep_pushdown")
    assert {round(s.weight_kg / KG) for s in pushdown.sets if s.type != "warmup"} == {45}
    assert "Same load: elbow flag." in _notes(ir)["cable_tricep_pushdown"]
    say = out["safety_pass"]["say"]
    assert "Swapped Incline Bench Press (Dumbbell)" in say and "Triceps Pushdown: elbow flag, held at last time's 45 lb" in say, say
    assert out["safety_pass"]["flags"][0]["joints"] == ["elbow"]


def test_a_mild_pain_note_keeps_the_lift_with_the_stop_line():
    """At or under the mild line (3/10, not sharp) the flagged lift is kept and held, with the stop line at the stated score."""
    overlay, workouts = _pain(PUSHDOWN_TID, "elbow a bit sore, pain 2/10")
    ir, out = _draft(UPPER, overlay, workouts, _history(PUSHDOWN_TID, 50.0))
    note = _notes(ir)["cable_tricep_pushdown"]
    assert "cable_tricep_pushdown" in _notes(ir) and live_safety.stop_line(2.0) in note.split("\n"), note


def test_the_isolation_cap_reaches_an_isolation_lift_the_joint_rule_does_not():
    """A wrist flag above the mild line: the machine curl loads the wrist LOW, so the joint rule passes it by — the isolation
    cap (`live_rules.isolation_joint_cap`) still caps it at the pain RPE with the stop line, its authored load kept."""
    overlay, workouts = _pain(INCLINE_TID, "wrist pain 5/10")
    ir, out = _draft(UPPER, overlay, workouts)
    note = _notes(ir)["bicep_curl_machine"]
    assert live_safety.stop_line(5.0) in note.split("\n") and note.split("\n")[0] == "RPE 8", note
    curl = next(b for b in ir.exercises if b.movement_key == "bicep_curl_machine")
    assert {round(s.weight_kg / KG) for s in curl.sets if s.type != "warmup"} == {70}
    assert any(ln.startswith("capped (live): Bicep Curl (Machine) — isolation on the flagged wrist") for ln in ir.rationale)
    assert "Bicep Curl (Machine): capped at RPE 8 with a stop line" in out["safety_pass"]["say"]


# ── recovery branches, the record, and the fail-soft edges ───────────────────────────────────────────────────────────────
def test_the_recovery_branches_are_stored_on_the_chat_routine():
    """The engine draft's own step (`_apply_recovery_adaptation`): the block on exercise 1 and the GREEN/YELLOW/RED branches
    stored on `inputs_snapshot.recovery_branches`, never in a note."""
    ir, out = _draft(UPPER)
    rb = ir.inputs_snapshot["recovery_branches"]
    assert rb["session_block"] == session_block.block_of(ir) and ir.inputs_snapshot["adaptive"] is True
    assert set(rb["exercises"]) == {b.movement_key for b in ir.exercises if b.skill_tier >= 2}
    assert out["safety_pass"]["recovery_branches"]["stored"] is True
    assert not any("GREEN" in n or "YELLOW" in n for n in _notes(ir).values())


def test_a_proposed_library_runs_no_pain_pass_and_still_prints_no_step():
    """Like the engine: under a proposed library nothing live runs (no hold, no stop line, no fallback line on the wire); the
    step stays retired either way."""
    lib = copy.deepcopy(se.load_library_failsoft())
    lib["status"] = "proposed"
    overlay, workouts = _pain(INCLINE_TID, "elbow pain 5/10")
    ir, out = _draft(UPPER, overlay, workouts, lib=lib)
    assert out["safety_pass"]["mode"] == se.MODE_SHADOW and "incline_db_press" in _notes(ir)
    assert not any("Pain past" in n or "If taken" in n for n in _notes(ir).values())
    assert _steps(_notes(ir).values()) == []


def test_a_failed_pass_never_costs_the_draft_and_says_so():
    with patch.object(live_custom, "plan", side_effect=RuntimeError("boom")):
        ir, out = _draft(UPPER)
    assert out["safety_pass"]["mode"] == "failed" and "boom" in out["safety_pass"]["error"]
    assert _steps(_notes(ir).values()) == [] and session_block.block_of(ir)


def test_a_dropped_lift_and_a_ride_never_misplace_the_caps():
    """The note half finds each lift by identity: a lift the rule skips leaves the routine (every index after it moves) and a
    ride stays out of the lift pass (its clock is never cut to a lift's 4-line budget, as the engine's annotate never sees it)."""
    ride = {"movement_key": "cycling", "sets": [{"duration_seconds": 1200}], "notes": "Bike · 20 min · level 10 · easy"}
    real = live_program.apply_joint_rule

    def skip_first(rx, ctx, rotation, flags):  # the rule skips the flagged press: no pain-free route
        lines = real(rx, ctx, rotation, flags)
        rx["exposures"] = [e for e in rx["exposures"] if e[live_custom._KEY] != 0]
        return lines

    overlay, workouts = _pain(INCLINE_TID, "elbow pain 5/10 on the press")
    clean, _ = _draft(UPPER + [ride])
    with patch.object(live_program, "apply_joint_rule", skip_first):
        ir, out = _draft(UPPER + [ride], overlay, workouts, _history(PUSHDOWN_TID, 45.0))
    assert [b.movement_key for b in ir.exercises][:3] == ["lat_pulldown", "cable_tricep_pushdown", "bicep_curl_machine"]
    assert "Dropped Incline Bench Press (Dumbbell)" in out["safety_pass"]["say"]
    notes = _notes(ir)
    assert "Pain past" not in notes["lat_pulldown"] and live_safety.stop_line(5.0) in notes["cable_tricep_pushdown"].split("\n")
    assert notes["cycling"] == _notes(clean)["cycling"], notes["cycling"]


def test_the_pain_pass_runs_before_the_station_rule_so_a_routed_pair_is_unpaired():
    """Order (#6460 on top of #6457): the pain pass re-points a lift BEFORE the gym station rule judges the supersets. The
    authored pair — a dumbbell curl with the pushdown, one fixed station — is fine; the pain rule routes the curl to the
    machine curl, which with the pushdown needs two fixed stations, so the station rule must unpair them (each its own rest).
    Control: the station rule run first sees the clean authored pair and leaves the two-station superset on the routine."""
    from training import live_pain, superset_stations

    from mcp import draft_custom_session as dcs

    real = live_program.apply_joint_rule

    def route_the_curl(rx, ctx, rotation, flags):  # the joint rule's route for the curl, as `live_pain.serve_route` writes it
        lines = real(rx, ctx, rotation, flags)
        rx["exposures"] = [
            live_pain.serve_route(e, "bicep_curl_machine", flags[0], "pain_free_variant") if e["movement_key"] == "db_curl" else e
            for e in rx["exposures"]
        ]
        return lines

    pair = [
        {**_lift("db_curl", 30, 2, 10, 15), "superset_id": 1, "rest_seconds": 0},
        {**_lift("cable_tricep_pushdown", 50, 2, 10, 15), "superset_id": 1, "rest_seconds": 90},
    ]
    overlay, workouts = _pain(INCLINE_TID, "wrist pain 5/10")
    with patch.object(live_program, "apply_joint_rule", route_the_curl):
        ir, out = _draft(pair, overlay, workouts)
    assert [b.movement_key for b in ir.exercises][:2] == ["bicep_curl_machine", "cable_tricep_pushdown"]
    assert all(b.superset_id is None for b in ir.exercises) and superset_stations.clashes(ir) == []
    assert out["station_rule"]["status"] == "unpaired" and out["station_rule"]["say"], out["station_rule"]
    assert "Swapped" in out["safety_pass"]["say"]

    def station_first(ir, catalog, args, history_reader=None):  # control: the passes in the wrong order
        from mcp import chat_safety

        dcs.stamp_program_slot(ir)
        stations = dcs.apply_station_rule(ir, catalog)
        index, _ = dcs._history_failsoft(history_reader)
        safety = chat_safety.plan_safety(ir, catalog, index)
        return {"station_rule": stations, "safety_pass": chat_safety.finish_safety(ir, safety)}

    with patch.object(live_program, "apply_joint_rule", route_the_curl), patch.object(dcs, "_finish", station_first):
        bad, _ = _draft(pair, overlay, workouts)
    assert superset_stations.clashes(bad), "station rule first: the routed two-station pair survives"
