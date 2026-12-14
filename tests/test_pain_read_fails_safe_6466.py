"""tests/test_pain_read_fails_safe_6466.py — a failed per-movement pain-notes read never reads `clear` (#6466).

THE DEFECT (2026-11-30 Hevy workflows review, finding eng-4)
  `mcp.tools_plan._gather_performed_evidence` marked a movement whose note read raised (`pain_read_error`,
  `unreadable_movements`) but left the scope `status: read`, and `plan_engine._evidence_scope_read` checks only the
  status and the count. Reproduced on origin/main: scope `{status: read, movements_considered: 3, unreadable_movements:
  3}` -> `pain_flag_named_site: clear`. A failed read was reported as no pain.

WHAT IS PINNED (owner boundary on #6014: a conservative fallback where verified pain context is unavailable)
  1. partial failure (1 of 3) -> `unknown`, naming the unread movement; total failure -> `unknown`, naming all three;
  2. control: every read OK, no flag -> `clear`; every read OK with a flag -> `tripped` as before; a flag that WAS read
     still trips the row while another movement is unread, and the unread one is named beside it;
  3. the scope's input status is `read_failed`, the honesty line names the movements, the compact plan summary carries
     them, the failure is logged with the count affected;
  4. the unread movement is HELD in the draft: the joints critic's governed change puts a drafted lift whose own notes
     read failed back to its last top set (no step up), and stage 1's session load withholds a load step;
  5. every sentence is software wording — what could not be READ — never a claim about his body.

THE FIXTURE IS THE WIRE: the stage-1 cases run `tool_plan_next_session` over #4051's `_FakeTable` (real DynamoDB Query
semantics, live row shapes) with the note partition of one movement made to raise — not over a patched reader.
"""

from __future__ import annotations

import copy
import logging
import os
import pathlib
import sys
from unittest.mock import patch

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "lambdas"))
os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("TABLE_NAME", "test-table")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

from coach import critics  # noqa: E402
from training import pain_read_safety as prs, plan_engine, session_block  # noqa: E402
from training.routine_ir import ExerciseBlock, RoutineSpec, Set  # noqa: E402

import mcp.core as core  # noqa: E402
import mcp.tools_plan as tp  # noqa: E402
import mcp.tools_training_notes as tn  # noqa: E402
from mcp import plan_draft_evidence, plan_stage2_run, plan_summary  # noqa: E402
from tests.test_stage1_pain_evidence_4051 import (  # noqa: E402
    _LAT_CLEAN_NOTE,
    _PILOT_SESSION,
    _RDL_PAIN_NOTE,
    _SESSION_0913,
    _SESSION_0917,
    LAT,
    LAT_TID,
    PRESS,
    PRESS_TID,
    RDL,
    TODAY,
    _FakeTable,
    _pain_row,
    _stage1,
)

NOTES_PK = "USER#matthew#SOURCE#training_notes#EXERCISE#"
_HEALTH_OK = {"checked": True, "degraded": 0, "records_found": 4, "extractor_dark": False}
_CLINICAL_WORDS = ("injur", "diagnos", "strain", "tear", "inflam", "tendin")


@pytest.fixture(autouse=True)
def _frozen_clock(monkeypatch):
    """#2376/#4848: the handler's own clock frozen to the fixture day — no literal below reaches a live clock."""
    monkeypatch.setattr(tp, "pacific_today", lambda: TODAY)


def _wire(monkeypatch, rows, raise_on_pk=None):
    fake = _FakeTable(rows, raise_on_pk=raise_on_pk)
    monkeypatch.setattr(core, "table", fake)
    monkeypatch.setattr(tn, "table", fake)
    return fake


def _clean_rows(with_flag=False):
    """Three movements performed (RDL, Lat, Press), the RDL note flagged only when asked, no dismissal on file."""
    rows = [copy.deepcopy(r) for r in (_PILOT_SESSION, _SESSION_0913, _SESSION_0917, _LAT_CLEAN_NOTE)]
    return rows + ([copy.deepcopy(_RDL_PAIN_NOTE)] if with_flag else [])


# ══════════════════════════════════════════════════════════════════════════════
# 1. the engine — `clear` only when every movement's notes were read
# ══════════════════════════════════════════════════════════════════════════════
def _engine_row(scope, sites=None, layer="ok"):
    rows = plan_engine._tripwire_states(
        protein_days_missed_7d=0,
        readiness_low_streak_days=0,
        anchor_lift_drop_pct=None,
        anchor_lift_drop_sessions=None,
        pain_flag_sites=sites,
        pain_layer_status=layer,
        pain_evidence_scope=scope,
    )
    return next(t for t in rows if t["id"] == "pain_flag_named_site")


def _scope(considered, names):
    s = {"status": "read", "source": "hevy", "movements_considered": considered, "reason": "checked"}
    if names:
        s.update(unreadable_movements=len(names), unreadable_movement_names=list(names), unreadable_template_ids=list(names))
    return s


def test_the_reproduced_defect_a_scope_with_every_read_failed_is_unknown_not_clear():
    """The exact scope eng-4 reproduced — a count, no names (an older caller) — must not read clear."""
    row = _engine_row({"status": "read", "movements_considered": 3, "unreadable_movements": 3})
    assert row["state"] == "unknown", row
    assert row["observed"] == ["3 more movement(s), names not captured"]


def test_engine_partial_failure_is_unknown_and_names_the_unread_movement():
    row = _engine_row(_scope(3, [PRESS]))
    assert row["state"] == "unknown" and row["observed"] == [PRESS]
    assert row["unread_movements"] == [PRESS]
    assert "pain notes could not be read for 1 of 3 movement(s)" in row["detail"] and "not clear" in row["detail"]


def test_engine_control_every_read_ok_and_no_flag_is_clear():
    row = _engine_row(_scope(3, []))
    assert row["state"] == "clear" and row["observed"] == [] and "unread_movements" not in row


def test_engine_a_read_flag_still_trips_while_another_movement_is_unread():
    row = _engine_row(_scope(3, [PRESS]), sites=[RDL])
    assert row["state"] == "tripped" and row["observed"] == [RDL]
    assert row["unread_movements"] == [PRESS] and "1 of 3" in row["unread_note"]


# ══════════════════════════════════════════════════════════════════════════════
# 2. the wire — stage 1 over the fake table, one note partition raising
# ══════════════════════════════════════════════════════════════════════════════
def test_partial_failure_one_of_three_reads_unknown_naming_it(monkeypatch, caplog):
    _wire(monkeypatch, _clean_rows(), raise_on_pk=NOTES_PK + PRESS_TID)
    with caplog.at_level(logging.WARNING, logger="tools_plan"):
        out = _stage1(None, health=_HEALTH_OK)
    row = _pain_row(out)
    assert row["state"] == "unknown", row
    assert row["state"] != "clear", "the defect: a failed read reported as no pain"
    assert row["observed"] == [PRESS] and row["unread_movements"] == [PRESS]
    block = out["constraint_block"]
    assert block["pain_evidence"]["unreadable_template_ids"] == [PRESS_TID]
    st = block["inputs"]["pain_evidence_scope"]
    assert st["state"] == "read_failed" and st["error"].startswith("PainNotesReadError: 1 of 3") and st["unread_movements"] == [PRESS]
    assert any("pain notes could not be read for 1 of 3 movement(s): " + PRESS in h for h in block["honesty"]), block["honesty"]
    assert "pain_flag_named_site" in block["unreadable_tripwires"]
    # the failure is logged with the number of movements it affected
    assert any("[#6466] pain notes unread for 1 of 3 movement(s)" in r.getMessage() for r in caplog.records)


def test_total_failure_reads_unknown_naming_every_movement(monkeypatch):
    _wire(monkeypatch, _clean_rows(), raise_on_pk=NOTES_PK)
    row = _pain_row(_stage1(None, health=_HEALTH_OK))
    assert row["state"] == "unknown", row
    assert sorted(row["observed"]) == sorted([RDL, LAT, PRESS])
    assert "3 of 3" in row["detail"]


def test_control_every_read_ok_no_flag_is_clear(monkeypatch):
    _wire(monkeypatch, _clean_rows())
    out = _stage1(None, health=_HEALTH_OK)
    row = _pain_row(out)
    assert row["state"] == "clear" and "unread_movements" not in row
    assert out["constraint_block"]["inputs"]["pain_evidence_scope"]["state"] == "measured"
    assert not any("pain notes could not be read" in h for h in out["constraint_block"]["honesty"])


def test_control_every_read_ok_with_a_flag_trips_as_before(monkeypatch):
    _wire(monkeypatch, _clean_rows(with_flag=True))
    row = _pain_row(_stage1(None, health=_HEALTH_OK))
    assert row["state"] == "tripped" and row["observed"] == [RDL] and "unread_movements" not in row


def test_a_flag_on_record_still_trips_and_the_unread_movement_rides_beside_it(monkeypatch):
    _wire(monkeypatch, _clean_rows(with_flag=True), raise_on_pk=NOTES_PK + PRESS_TID)
    row = _pain_row(_stage1(None, health=_HEALTH_OK))
    assert row["state"] == "tripped" and row["observed"] == [RDL]
    assert row["unread_movements"] == [PRESS]


def test_the_compact_plan_summary_names_the_unread_movement_and_the_failed_input(monkeypatch):
    _wire(monkeypatch, _clean_rows(), raise_on_pk=NOTES_PK + PRESS_TID)
    s = plan_summary.summarize(_stage1(None, health=_HEALTH_OK))
    assert s["tripwires"]["pain_notes_unread"] == [PRESS]
    assert "pain_flag_named_site" in s["tripwires"]["unreadable"]
    assert s["inputs_failed"]["pain_evidence_scope"].startswith("PainNotesReadError")
    assert any("pain notes could not be read" in h for h in s["honesty"])


def test_a_template_the_batch_returned_no_entry_for_is_unread_not_clean(monkeypatch):
    """`flags.get(tid) or {}` used to read a MISSING entry as `pain_flag_any: False` — the same silence, one level down."""
    _wire(monkeypatch, _clean_rows())
    real = tn.pain_flags_for_templates

    def drops_press(tids, start, layer_status, **kw):
        out = real(tids, start, layer_status, **kw)
        out.pop(PRESS_TID, None)
        return out

    monkeypatch.setattr(tn, "pain_flags_for_templates", drops_press)
    ev = tp._gather_performed_evidence(TODAY, "ok")
    assert ev["scope"]["unreadable_movement_names"] == [PRESS]
    assert _engine_row(ev["scope"])["state"] == "unknown"


def test_a_draft_read_that_reached_the_movement_settles_it():
    """Stage 2: the batch missed it, the draft's own per-movement read reached it — verified after all."""
    scope = _scope(3, [PRESS_TID])
    prs.settle(scope, [{"template_id": PRESS_TID, "pain_flag_any": False}])
    assert prs.unread(scope) == [] and scope["reread_by_draft"] == 1
    assert _engine_row(scope)["state"] == "clear"


# ══════════════════════════════════════════════════════════════════════════════
# 3. the draft — the unread movement holds, never steps up
# ══════════════════════════════════════════════════════════════════════════════
_LB_PER_KG = 2.2046226218


def _ir(weights_lb):
    return RoutineSpec(
        routine_id="r6466",
        target_date=TODAY,
        archetype="upper",
        exercises=[
            ExerciseBlock(movement_key=f"tmpl:{i}", rationale_tag=name, sets=[Set(weight_kg=w / _LB_PER_KG, reps=8) for _ in range(3)])
            for i, (name, w) in enumerate(weights_lb)
        ],
    )


def _draft_evidence(monkeypatch, ir, failing_tid):
    """`_draft_exercise_rows` over stubbed reads: per-exercise history (last top set 120 lb) and notes, one notes read raising."""
    tids = {f"tmpl:{i}": tid for i, tid in enumerate((LAT_TID, PRESS_TID))}
    monkeypatch.setattr(plan_draft_evidence, "_resolver", lambda: (lambda key: tids.get(key)))
    monkeypatch.setattr(plan_draft_evidence, "_core_anchor_identities", lambda: {})

    def history(args):
        return {
            "sessions": [{"date": "2026-09-17", "exercise_name": "x", "template_id": args["template_id"], "best_weight": 120.0, "sets": []}]
        }

    def notes(args):
        if args["template_id"] == failing_tid:
            raise RuntimeError("DDB down")
        return {"pain_flag_any": False, "pain_dates": [], "timeline": [], "layer_status": "ok"}

    with patch("mcp.tools_strength.tool_get_exercise_history", history), patch("mcp.tools_training_notes.tool_get_exercise_notes", notes):
        rows = plan_draft_evidence._draft_exercise_rows(ir, TODAY)
    return {"exercises": rows, "loaded_lifting_streak": 1, "pain_layer_status": "ok", "fatigue": None}


def _joints(ir, evidence):
    block = {"program_week": 3, "tripwires": [], "walking": None, "rate_target": None, "recent_aerobic": None}
    build = plan_stage2_run.packet_builder(block, None, evidence, None, None, [])
    return build(critics.draft_summary(ir))["joints_tendons"]


def test_the_unread_movement_holds_at_its_last_top_set_in_the_draft(monkeypatch):
    ir = _ir([("Lat Pulldown", 130.0), ("Shoulder Press", 130.0)])  # both drafted a step above the 120 lb last top set
    ev = _draft_evidence(monkeypatch, ir, failing_tid=PRESS_TID)
    assert ev["exercises"][1]["pain_read_error"].startswith("RuntimeError") and ev["exercises"][1]["pain_flag_any"] is None
    assert ev["exercises"][1]["last_top_weight_lbs"] == 120.0 and "pain_read_error" not in ev["exercises"][0]
    packet = _joints(ir, ev)
    v = critics.reconcile(critics.deterministic_verdict(packet), None, packet)
    # the hold is the verdict's change, or rides beside the packet's first one (here the stale-lift set cap on the other lift)
    changes = [v] + list(v.get("additional_changes") or [])
    hold = next(c for c in changes if c["field"] == "exercises[1].weight_lbs")
    assert v["verdict"] == "change" and hold["to"] == 120.0, v
    assert "pain notes could not be read" in hold["reason"]
    critics.apply_changes(ir, [{"critic": "joints_tendons", **v}], set_floors=lambda ex: [])
    tops = [round(max(s.weight_kg for s in ex.sets) * _LB_PER_KG, 1) for ex in ir.exercises]
    assert tops == [130.0, 120.0], "only the movement whose notes went unread is held; the verified one keeps its step"
    assert "Lighter today: pain notes not read." in (ir.exercises[1].notes or "")


def test_the_hold_rides_beside_another_change_and_a_model_cannot_soften_it(monkeypatch):
    ir = _ir([("Lat Pulldown", 130.0), ("Shoulder Press", 130.0)])
    packet = _joints(ir, _draft_evidence(monkeypatch, ir, failing_tid=LAT_TID))
    flag = next(f for f in packet["flags"] if f["metric"] == "pain_notes_unread[0]")
    assert flag["governed"] is True and flag["independent"] is True and flag["severity"] == "change"
    packet["flags"].insert(0, critics._flag("other", "change", "x", provenance="owner", field="exercises[1].set_count", to=2))
    packet["numbers"]["other"] = 1
    v = critics.deterministic_verdict(packet)
    assert v["metric"] == "other" and v["additional_changes"][0]["field"] == "exercises[0].weight_lbs"
    model = {"verdict": "approve", "metric": "pain_notes_unread[0]", "value": True, "field": None, "to": None, "sentence": "Fine."}
    assert critics.reconcile(v, model, packet)["verdict"] == "change"


def test_control_every_draft_read_ok_adds_no_hold(monkeypatch):
    ir = _ir([("Lat Pulldown", 130.0), ("Shoulder Press", 130.0)])
    packet = _joints(ir, _draft_evidence(monkeypatch, ir, failing_tid=None))
    assert not [f for f in packet["flags"] if f["metric"].startswith(prs.METRIC)]


def test_a_lift_drafted_at_its_last_load_gets_info_not_a_change(monkeypatch):
    ir = _ir([("Lat Pulldown", 120.0), ("Shoulder Press", 120.0)])
    packet = _joints(ir, _draft_evidence(monkeypatch, ir, failing_tid=PRESS_TID))
    flag = next(f for f in packet["flags"] if f["metric"] == "pain_notes_unread[1]")
    assert flag["severity"] == "info" and flag["field"] is None


def test_stage_1_withholds_a_load_step_on_an_unread_movement():
    session = {
        "prescription": {
            "exposures": [
                {
                    "movement_key": "press",
                    "load": {
                        "template_id": PRESS_TID,
                        "top_kg": 52.5,
                        "back_off_kg": 45.0,
                        "progression": {"basis": "step", "from_load_kg": 50.0},
                    },
                },
                {
                    "movement_key": "lat",
                    "load": {"template_id": LAT_TID, "top_kg": 60.0, "progression": {"basis": "step", "from_load_kg": 57.5}},
                },
                {"movement_key": "row", "load": {"template_id": "ROW1", "top_kg": 40.0, "progression": {"basis": "hold"}}},
            ]
        }
    }
    lines = prs.hold_session_loads(session, {"unreadable_template_ids": [PRESS_TID, "ROW1"]})
    press, lat, row = (e["load"] for e in session["prescription"]["exposures"])
    assert press["top_kg"] == 50.0 and press["pain_unverified"]["step_withheld_from_kg"] == 52.5 and press["back_off_kg"] <= 45.0
    assert lat["top_kg"] == 60.0 and "pain_unverified" not in lat, "a verified movement keeps its step"
    assert row["top_kg"] == 40.0 and row["pain_unverified"]["held"] is True, "a hold is no step — left as it is, still marked"
    assert len(lines) == 2 and session["pain_unverified_holds"] == lines


# ══════════════════════════════════════════════════════════════════════════════
# 4. the other readers, and the wording
# ══════════════════════════════════════════════════════════════════════════════
def test_the_steps_ramp_input_reads_a_partial_failure_as_failed():
    st = prs.input_status_for(_scope(3, [PRESS]), plan_engine.input_status(plan_engine.MEASURED))
    assert st["state"] == plan_engine.READ_FAILED
    ramp = plan_engine._steps_ramp_block(
        TODAY, {"days": []}, [], [], [], {"pain_evidence_scope": st, "steps_window": {"state": "measured"}}
    )
    assert ramp["state"] == "unknown" and "pain_evidence_scope read failed" in ramp["reason"]


def test_the_hevy_clause_reason_is_the_modules_own_words():
    assert session_block.change_reason({"metric": f"{prs.METRIC}[1]", "critic": "joints_tendons"}) == prs.CLAUSE_REASON


def test_every_sentence_is_software_wording_never_a_body_claim():
    scope = _scope(3, [PRESS])
    words = [prs.summary(scope), prs.row_state(scope)[2], prs.LIFT_LINE, prs.CLAUSE_REASON, prs.honesty_line(scope, True)]
    for w in words:
        assert w and not any(c in w.lower() for c in _CLINICAL_WORDS), w
        assert "could not be read" in w or "not read" in w, w
