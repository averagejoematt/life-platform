"""tests/test_station_rule_every_writer_6457.py — the gym station rule (#6392) holds at every routine writer (#6457).

Live finding (2026-11-30, mid-workout): the routine he trained from was authored by the chat through `manage_hevy_routine
draft_custom` and superset Bicep Curl (Machine) with Triceps Pushdown (cable stack) — two fixed stations. The rule ran
only in the engine builder (`full_body_session` -> `session_shape.unpair_station_clashes`); `draft_custom` took the
author's `superset_id` verbatim and the commit gates never asked. Now:

  * draft_custom unpairs a two-station superset through the SAME rule (`superset_stations.unpair_blocks` over
    `session_shape`'s passes and `gym_stations.clash`), restores each member's own rest, says so on the rationale, the
    snapshot and the result; a same-station pair stays paired; a lone member is cleared;
  * commit refuses (`STATION_SUPERSET`) any routine that still carries one, whatever wrote it — and the red-team owner
    override (#4066) does not reach it.

Offline: the draft path's reads are stubbed at the seams `test_draft_custom_cardio_block_6380` stubs, the commit path's
Hevy writes and the other gates at theirs; no AWS, no Hevy. Loads are synthetic.

Mutation controls, run on the lane: (M1) `finish_custom_draft` without `apply_station_rule` -> the draft tests red;
(M2) `_action_commit` without `superset_stations.commit_refusal` -> the commit refusal tests red; (M3) `unpair_blocks`
without the `unpair_orphans` pass -> the lone-member test reds; (M4) `_station_key` returning the key unchanged -> the
template-id test reds.
"""

from __future__ import annotations

import json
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

from training import exercise_history as eh, superset_stations as ss  # noqa: E402
from training.program_structure import EXPOSURES  # noqa: E402
from training.routine_ir import ExerciseBlock, RoutineBranch, RoutineSpec, Set  # noqa: E402

LIB = json.loads((REPO / "config" / "exercise_library.json").read_text())
CATALOG = json.loads((REPO / "config" / "movement_catalog.json").read_text())["movements"]
DAY = "2026-10-22"
ACCESSORY_REST = int(EXPOSURES["accessory"]["rest_seconds"])
LAYER = {"state": "read", "totals": {"weight_bearing_hr_48h": 0.5, "walks_over_75_min_48h": 0}}


def _ex(key: str, sid=None, rest=None, lbs=30) -> dict:
    out = {"movement_key": key, "sets": [{"weight_lbs": lbs, "rep_range_start": 10, "rep_range_end": 12, "count": 3}]}
    if sid is not None:
        out["superset_id"] = sid
    if rest is not None:
        out["rest_seconds"] = rest
    return out


# the 11-30 shape: a press, then the curl + pushdown superset the chat authored (rest 0 on the first, the pair's on the second)
TWO_STATIONS = [_ex("incline_db_press", rest=120), _ex("bicep_curl_machine", 1, 0), _ex("cable_tricep_pushdown", 1, 90)]


def _draft_custom(exercises: list[dict]):
    from mcp import draft_standing_constraint as dcg, shared_quantities, tools_hevy_routine as t

    slot = {"status": "inherited", "calendar": {"session_role": "upper_volume", "position_label": "fixture"}, "movements": [], "rule": "f"}
    captured: dict = {}
    with ExitStack() as st:
        st.enter_context(patch.object(dcg, "read_standing_constraint", lambda d: None))
        st.enter_context(patch.object(dcg, "_cardio_index_failsoft", lambda: {}))
        st.enter_context(patch.object(shared_quantities, "recent_aerobic_layer", lambda d: LAYER))
        st.enter_context(patch.object(eh, "load_whoop_workout_index", lambda *a, **k: {}))
        st.enter_context(patch("training.cardio_cues.week_routines", lambda *a, **k: []))
        st.enter_context(patch("training.routine_repo.draft_versioned", side_effect=lambda ir: captured.setdefault("ir", ir)))
        st.enter_context(patch("mcp.draft_custom_session._history_index", return_value={}))
        st.enter_context(patch("mcp.draft_custom_session.inherit_program_session", return_value=slot))
        out = t.tool_manage_hevy_routine(
            {
                "action": "draft_custom",
                "target_date": DAY,
                "archetype": "upper",
                "departure_reason": "fixture: a chat-authored upper session",
                "exercises": exercises,
                "no_cardio": True,
            }
        )
    assert out.get("status") == "drafted_custom", out
    return captured["ir"], out


def _block(ir, key):
    return next(b for b in ir.exercises if b.movement_key == key)


# ── the draft side ─────────────────────────────────────────────────────────────
def test_a_chat_machine_and_cable_superset_is_unpaired_with_the_line_and_each_members_own_rest():
    ir, out = _draft_custom(TWO_STATIONS)
    curl, push = _block(ir, "bicep_curl_machine"), _block(ir, "cable_tricep_pushdown")
    assert (curl.superset_id, push.superset_id) == (None, None)
    # the engine's restore: the member's own rest (the pushdown authored one), else its exposure type's (the curl's was 0)
    assert (curl.rest_seconds, push.rest_seconds) == (ACCESSORY_REST, 90)
    line = next(ln for ln in ir.rationale if ln.startswith("unpaired: "))
    assert "Bicep Curl (Machine)" in line and "Triceps Pushdown" in line and "two fixed stations" in line and "#6392" in line
    rec = ir.inputs_snapshot["station_rule"]
    assert rec["status"] == "unpaired" and rec["unpaired"][0]["movements"] == ["bicep_curl_machine", "cable_tricep_pushdown"]
    assert rec["unpaired"][0]["line"] == line and "same station first, then trim" in rec["rule"]
    assert out["station_rule"]["say"] == ["Bicep Curl (Machine) and Triceps Pushdown run separately — different stations."]
    assert _block(ir, "incline_db_press").rest_seconds == 120  # nothing outside the pair moves


def test_the_unpaired_draft_reaches_the_wire_without_the_superset():
    from training.hevy_compiler import to_create_body

    ir, _ = _draft_custom(TWO_STATIONS)
    body = to_create_body(ir, lambda k: "T-" + k)
    assert all(e.get("superset_id") is None for e in body["routine"]["exercises"]), body["routine"]["exercises"]
    assert ss.clashes(ir) == []


def test_two_moves_on_one_cable_stack_stay_paired():
    ir, out = _draft_custom([_ex("face_pull", 1, 0), _ex("cable_tricep_pushdown", 1, 90)])
    assert [(b.superset_id, b.rest_seconds) for b in ir.exercises if b.movement_key != "cycling"] == [(1, 0), (1, 90)]
    assert out["station_rule"] == {"status": "clean", "unpaired": [], "say": []}
    assert not any(ln.startswith("unpaired: ") for ln in ir.rationale)


def test_dumbbells_with_a_bench_stay_paired():
    ir, out = _draft_custom([_ex("incline_db_press", 1, 0), _ex("db_curl", 1, 90)])
    assert [b.superset_id for b in ir.exercises if b.movement_key != "cycling"] == [1, 1]
    assert out["station_rule"]["status"] == "clean"


def test_a_lone_superset_member_is_cleared_with_its_rest_back():
    ir, out = _draft_custom([_ex("face_pull", 2, 0), _ex("cable_tricep_pushdown", rest=90)])
    face = _block(ir, "face_pull")
    assert (face.superset_id, face.rest_seconds) == (None, ACCESSORY_REST)
    assert out["station_rule"]["unpaired"][0]["line"].startswith("unpaired: superset 2 had one member")
    assert out["station_rule"]["say"] == []


def test_a_template_resolved_block_joins_the_library_by_its_template_id():
    tid = CATALOG["bicep_curl_machine"]["hevy_template_id_hint"]
    blocks = [
        ExerciseBlock(movement_key=f"tmpl:{tid}", superset_id=1, rest_seconds=0, rationale_tag="Bicep Curl (Machine)"),
        ExerciseBlock(movement_key="cable_tricep_pushdown", superset_id=1, rest_seconds=90, rationale_tag="custom"),
    ]
    rows = ss.unpair_blocks(blocks, CATALOG, LIB)
    assert [b.superset_id for b in blocks] == [None, None] and "two fixed stations" in rows[0]["line"]
    assert "unknown:" not in rows[0]["line"], rows[0]["line"]  # judged on its real station, not the fail-safe


def test_a_slot_tag_restores_the_slot_rest_not_the_accessory_default():
    blocks = [
        ExerciseBlock(movement_key="bicep_curl_machine", superset_id=1, rest_seconds=0, rationale_tag="anchor:curl:volume"),
        ExerciseBlock(movement_key="cable_tricep_pushdown", superset_id=1, rest_seconds=90, rationale_tag="custom"),
    ]
    ss.unpair_blocks(blocks, CATALOG, LIB)
    assert blocks[0].rest_seconds == int(EXPOSURES["volume"]["rest_seconds"])


# ── the commit side ────────────────────────────────────────────────────────────
def _ir(pairs=(("bicep_curl_machine", 0), ("cable_tricep_pushdown", 90)), sid=1, branches=()):
    blocks = [ExerciseBlock(movement_key="incline_db_press", sets=[Set(weight_kg=20.0, reps=10)], rest_seconds=120, rationale_tag="custom")]
    blocks += [
        ExerciseBlock(movement_key=k, sets=[Set(weight_kg=20.0, reps=10)], superset_id=sid, rest_seconds=r, rationale_tag="custom")
        for k, r in pairs
    ]
    return RoutineSpec(
        routine_id="r-6457",
        target_date=DAY,
        archetype="upper",
        source_action="draft_custom",
        exercises=blocks,
        branches=list(branches),
    )


def _commit(ir, **args):
    from training import hevy_write_client as wc

    from mcp import tools_hevy_routine as t

    created: list = []

    def _create(body):
        created.append(body)
        return {"routine": {"id": "new-id", "updated_at": "2026-10-22T12:00:00Z"}}

    with ExitStack() as st:
        for cm in [
            patch("training.routine_repo.get_current", return_value=ir),
            patch("training.routine_identity.superseded_refusal", return_value=None),
            patch("training.routine_identity.confirm_link", return_value=None),
            patch("training.routine_identity.record_commit", return_value=[]),
            patch("coach.critics.veto_reason", return_value=None),
            patch.object(t, "prescription_gate", return_value={}),
            patch("training.week_commitments.commit_refusal", return_value=None),
            patch("training.commit_binding.check", return_value={"bound": True, "message": "bound — fixture"}),
            patch("training.hevy_template_cache.resolve_movement", return_value="55E6546B"),
            patch("training.routine_title.build_title_context", return_value=None),
            patch("training.hevy_write_client.list_folders", return_value={"routine_folders": []}),
            patch("training.hevy_write_client.create_folder", return_value={"id": 1}),
            patch("training.hevy_write_client.create_routine", side_effect=_create),
            patch.object(wc, "verify_commit_landed", lambda rid, body, before: {"verified": True, "folder_id": None, "updated_at": "x"}),
            patch("mcp.routine_spec_ledger.save_routine_spec", return_value={"saved": True}),
        ]:
            st.enter_context(cm)
        res = t.tool_manage_hevy_routine({"action": "commit", "routine_id": ir.routine_id, **args})
    return res, created


def test_a_commit_carrying_a_two_station_superset_refuses_by_name_and_never_reaches_hevy():
    res, created = _commit(_ir())
    assert res.get("error_code") == ss.ERROR_CODE, res
    assert "two fixed gym stations" in res["error"] and "Bicep Curl (Machine)" in res["error"] and "Triceps Pushdown" in res["error"]
    assert any("draft_custom" in s for s in res.get("suggestions") or []), res
    assert created == []


def test_the_red_team_owner_override_does_not_reach_the_station_refusal():
    res, created = _commit(_ir(), owner_override_redteam=True, override_reason="fixture: owner says push it")
    assert res.get("error_code") == ss.ERROR_CODE, res
    assert created == []


def test_a_same_station_superset_commits():
    res, created = _commit(_ir(pairs=(("face_pull", 0), ("cable_tricep_pushdown", 90))))
    assert res.get("status") == "committed", res
    assert len(created) == 1


def test_mutation_without_the_station_refusal_the_pair_reaches_hevy():
    with patch.object(ss, "commit_refusal", return_value=None):
        res, created = _commit(_ir())
    assert res.get("status") == "committed" and len(created) == 1, res


def test_a_branch_carrying_the_pair_is_caught_too():
    branch = RoutineBranch(label="easier", exercises=_ir().exercises)
    ir = _ir(pairs=(("face_pull", 0), ("cable_tricep_pushdown", 90)), branches=[branch])
    found = ss.clashes(ir, LIB, CATALOG)
    assert [f["where"] for f in found] == ["branch easier"], found


def test_a_check_that_cannot_run_refuses_closed_and_named():
    with patch.object(ss, "clashes", side_effect=KeyError("library")):
        res, created = _commit(_ir())
    assert res.get("error_code") == ss.ERROR_CODE and "could not run" in res["error"], res
    assert created == []


def test_dry_run_previews_the_refusal():
    from mcp import tools_hevy_routine as t

    ir = _ir()
    with ExitStack() as st:
        for cm in [
            patch("training.routine_repo.get_current", return_value=ir),
            patch.object(t, "prescription_gate", return_value={}),
            patch("training.hevy_template_cache.resolve_movement", return_value="55E6546B"),
            patch("training.routine_title.build_title_context", return_value=None),
        ]:
            st.enter_context(cm)
        out = t.tool_manage_hevy_routine({"action": "dry_run", "routine_id": ir.routine_id})
    assert out["station_rule"]["ok"] is False and out["station_rule"]["two_station_supersets"][0]["superset_id"] == 1, out


def test_the_commit_checks_stations_before_the_binding_and_the_hevy_write():
    src = (REPO / "mcp" / "tools_hevy_routine.py").read_text()
    body = src[src.index("def _action_commit") :]
    body = body[: body.index("\ndef ")]
    assert body.index("superset_stations.commit_refusal(ir, mcp_error)") < body.index("commit_binding.preflight")
    assert body.index("superset_stations.commit_refusal(ir, mcp_error)") < body.index("ident.create_once")  # #6465: the create
