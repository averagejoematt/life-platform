"""tests/test_critic_cut_keeps_band_6459.py — a stage-2 critic cut never takes the week's side/rear-delt band under its floor (#6459).

THE EVIDENCE (2026-12-09, read from the routine store and the pre-draft log; counts only). After #6501 the engine's own pre-draft
was committable unchanged on 12-07 and 12-08. On 12-09 the ingest-triggered pre-draft wrote an upper-volume draft whose generator
had held the band (lateral raise stamped at 3, the rear-delt row at 2); stage 2's joints critic then applied its re-entry cap — the
lateral raise back after 34 days, exposure 1, cap 2 working sets — and the week read 13 against [14, 18]. Commit refused
(WEEK_COMMITMENT side_rear_delt_band) and the chat moved the set to the rear-delt row by hand, as it had on 12-06 for the same cap.
And the alarm read 0, because only the 19:00 PT run emitted the commit check, not the ingest run that wrote this draft.

What is asserted, on a SYNTHETIC week (no reading of the owner's data), through the gate's own record (`commit_refusal`):
  * failing first: the critic's cut, applied by stage 2 as it was, leaves the engine's draft refused by its own commit gate;
  * fixed: stage 2 keeps the cap and moves the set to the other band member — the gate passes, the session's set total is the
    draft's, and the move is on the critics record (`band_hold`);
  * controls: a member that cannot take a set (its own re-entry cap) is never given one — the refusal is then named, not hidden;
    a week with band to spare moves nothing; a chat-authored draft (no stamps) moves nothing;
  * the ingest-triggered run emits the commit check's datapoint, and still no dead-man datapoint.
"""

from __future__ import annotations

import copy
import json
import os
import pathlib
import sys
from dataclasses import asdict
from types import SimpleNamespace as NS

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "lambdas")):
    if p not in sys.path:
        sys.path.insert(0, p)

from coach import critics, critics_fatigue  # noqa: E402
from training import (  # noqa: E402
    live_commitments as lc,
    program_structure as ps,
    selection_engine as se,
    variant_rotation as vr,
    week_commitments as wc,
    week_floors,
)
from training.routine_generator import _load_json  # noqa: E402
from training.routine_ir import ExerciseBlock, RoutineSpec, Set  # noqa: E402
from training.warmup_sets import working_set_count  # noqa: E402

CAT = _load_json("movement_catalog.json")["movements"]
DAY = "2026-03-11"  # a synthetic program day: block 2, week 10
POS = {"week": 10, "block": 2}
LAT, REAR = "lateral_raise_machine", "db_rear_delt_rows"


def _rotation(role: str) -> dict:
    return vr.for_session({**POS, "session_role": role, "date": DAY}, CAT, read=False)


def _rx(role: str) -> dict:
    return ps.session_prescription_for_role(role, catalog_movements=CAT, accessory_variants=_rotation(role)["variants"])


def _keys(role: str) -> list[tuple[str, int]]:
    return [(e["movement_key"], len(e["sets"])) for e in _rx(role)["exposures"] if e.get("movement_key")]


def _committed(role: str, keys: list[tuple[str, int]], day: str) -> NS:
    return NS(
        routine_id=f"synthetic-{role}",
        target_date=day,
        status="active",
        source_action="cron_generated",
        variant="ideal",
        hevy_pushed_at=f"{day}T12:00:00Z",
        inputs_snapshot={"calendar": {**POS, "session_role": role}},
        exercises=[NS(movement_key=k, sets=[NS(type="normal") for _ in range(n)]) for k, n in keys],
    )


def _week(spare: bool = False) -> list:
    """upper_heavy is the week's last band morning; with it as served the band sits exactly at its floor (14). `spare`: the
    shoulders+arms day carried an extra rear-delt set, so the week has band to spare."""
    sa = _keys("shoulders_arms") + ([("face_pull", 3)] if spare else [])
    return [
        _committed("shoulders_arms", sa, "2026-03-08"),
        _committed("upper_volume", _keys("upper_volume"), "2026-03-09"),
        _committed("lower_volume", _keys("lower_volume"), "2026-03-10"),
    ]


def _ctx(routines: list) -> dict:
    lib = se.load_library_failsoft() or week_floors.library() or {}
    return {
        "target_date": DAY,
        "catalog": CAT,
        "lib": lib,
        "idx": se.key_index(lib, CAT),
        "overlay": None,
        "week_routines": (routines, None),
    }


def _engine_draft(routines: list, stamps: bool = True) -> RoutineSpec:
    """The engine's upper_heavy draft as the generator leaves it: held (`lc.hold`) and stamped, every set a real wire row."""
    rx = _rx("upper_heavy")
    out = copy.deepcopy(rx)
    lc.hold(out, rx, _rotation("upper_heavy"), _ctx(routines))
    exercises = [
        ExerciseBlock(
            movement_key=e["movement_key"], sets=[Set(weight_kg=20.0, reps=10, rep_range_start=8, rep_range_end=12) for _ in e["sets"]]
        )
        for e in out["exposures"]
        if e.get("movement_key")
    ]
    snap = {"rotation": _rotation("upper_heavy"), "calendar": {**POS, "session_role": "upper_heavy"}}
    if stamps:
        snap["session_prescription"] = {"exposures": out["exposures"]}
    return RoutineSpec(
        routine_id="synthetic-engine-draft",
        target_date=DAY,
        archetype="upper",
        source_action="cron_generated",
        version=1,
        exercises=exercises,
        inputs_snapshot=snap,
    )


def _refusal(ir: RoutineSpec, routines: list) -> dict | None:
    return wc.commit_refusal(ir, lambda msg, **kw: {"error": msg, **kw}, lister=lambda a, b: list(routines))


def _idx(ir: RoutineSpec, key: str) -> int:
    return next(i for i, e in enumerate(ir.exercises) if e.movement_key == key)


def _sets(ir: RoutineSpec, key: str) -> int:
    return working_set_count(ir.exercises[_idx(ir, key)].sets)


def _back_after(days: int) -> dict:
    """The joints critic's own exposure reading for a lift last performed `days` before the session (one run, then the gap)."""
    from common.pacific_time import shift_day_key

    return critics_fatigue.stale_exposure([shift_day_key(DAY, -days)], DAY, window_start=shift_day_key(DAY, -400))


def _stage2(ir: RoutineSpec, stale: dict[str, dict], passes: int = 1) -> dict:
    """Stage 2's `_Run.record` over the deterministic critics, as the pre-draft runs it with the model paused: the joints critic's
    packet reads `stale` (movement key -> its exposure row), the other three critics see nothing to flag. No I/O."""
    from mcp import plan_stage2_run

    by_idx = {_idx(ir, k): row for k, row in stale.items()}

    def build(draft: dict) -> dict:
        quiet = {"numbers": {}, "flags": [], "unknown": [], "violations": []}
        joints = critics.build_joints_packet(
            draft,
            pain_by_idx={},
            days_since_by_idx={e["idx"]: 3 for e in draft["exercises"]},
            loaded_lifting_streak=1,
            pain_layer_status="ok",
            stale_by_idx=by_idx,
            fatigue=None,
        )
        return {cid: ({**quiet, "critic": cid} if cid != "joints_tendons" else joints) for cid in critics.CRITIC_IDS}

    run = plan_stage2_run._Run.__new__(plan_stage2_run._Run)
    run.ir, run.build, run.target_date, run.overrides, run.recorder = ir, build, DAY, [], lambda *a: "synthetic"
    run.stale_caps = {i: critics_fatigue.stale_cap(row) for i, row in by_idx.items()}
    run.draft_exercises = [asdict(e) for e in ir.exercises]  # what `_Run.__init__` snapshots: the coach's draft as critiqued
    run.draft = critics.draft_summary(ir)
    run.packets = build(run.draft)
    run.floors = None
    verdicts = critics.run_critics(run.packets, run.draft, invoke=None, model_allowed=False, model_paused_reason="synthetic")
    rec = run.record(verdicts, False, "synthetic", {})
    for _ in range(passes - 1):  # the narration pass: restore the draft, re-apply the (reconciled) verdicts
        run.restore()
        rec = run.record(verdicts, True, None, {})
    return rec


def test_the_week_is_exactly_at_the_band_floor_and_the_engine_draft_commits_as_the_generator_left_it():
    """The setting: the generator held and stamped the band, and its draft passes its own gate."""
    routines = _week()
    ir = _engine_draft(routines)
    exp = {e["movement_key"]: e.get(lc.PROTECT) for e in ir.inputs_snapshot["session_prescription"]["exposures"]}
    assert (_sets(ir, LAT), exp[LAT], exp[REAR]) == (3, 3, 2), exp
    assert _refusal(ir, routines) is None


def test_failing_first_the_critics_re_entry_cut_alone_leaves_the_engine_draft_refused_by_its_own_gate():
    """12-09 reproduced: the joints critic's cap (back after 34 days -> 2 working sets) applied as stage 2 applied it, with
    nothing holding the band afterwards. This is what the chat repaired by hand."""
    routines = _week()
    ir = _engine_draft(routines)
    assert critics_fatigue.stale_cap(_back_after(34)) == 2
    changes = critics.apply_changes(
        ir, [{"critic": "joints_tendons", "verdict": "change", "field": f"exercises[{_idx(ir, LAT)}].set_count", "to": 2}]
    )
    assert changes[0]["applied"] and _sets(ir, LAT) == 2
    hit = _refusal(ir, routines)
    assert hit is not None and "side_rear_delt_band" in hit["detail"]["blocking"], hit


def test_stage_2_keeps_the_cap_moves_the_set_to_the_other_band_member_and_the_gate_passes():
    routines = _week()
    ir = _engine_draft(routines)
    total = sum(working_set_count(e.sets) for e in ir.exercises)
    rec = _stage2(ir, {LAT: _back_after(34)})
    cut = [c for c in rec["changes"] if c.get("field") == f"exercises[{_idx(ir, LAT)}].set_count"]
    assert cut and cut[0]["applied"], rec["changes"]
    assert _sets(ir, LAT) == 2, "the critic's re-entry cap stands"
    assert _sets(ir, REAR) == 3, "the set the week needs moved to the other band member"
    assert sum(working_set_count(e.sets) for e in ir.exercises) == total, "the session's set total is the draft's (#4161)"
    assert [(h["cut"], h["moved_to"]) for h in rec["band_hold"]] == [(LAT, REAR)], rec["band_hold"]
    assert _refusal(ir, routines) is None, "the engine's draft now commits unchanged"


def test_the_moved_set_is_the_members_own_working_row():
    routines = _week()
    ir = _engine_draft(routines)
    before = copy.deepcopy(ir.exercises[_idx(ir, REAR)].sets[-1])
    _stage2(ir, {LAT: _back_after(34)})
    assert ir.exercises[_idx(ir, REAR)].sets[-1] == before


def test_control_a_member_under_its_own_re_entry_cap_never_takes_the_set_and_the_refusal_is_named():
    """Both band members back after a gap: the rear-delt row is at its own cap (2), so it cannot carry the set. Nothing is
    forced through — the record names it and the commit gate still refuses (the honest outcome)."""
    routines = _week()
    ir = _engine_draft(routines)
    rec = _stage2(ir, {LAT: _back_after(34), REAR: _back_after(40)})
    assert (_sets(ir, LAT), _sets(ir, REAR)) == (2, 2)
    assert rec["band_hold"] and rec["band_hold"][0]["moved_to"] is None and "re-entry cap" in rec["band_hold"][0]["why"]
    assert _refusal(ir, routines) is not None


def test_control_a_week_with_band_to_spare_moves_nothing():
    routines = _week(spare=True)
    ir = _engine_draft(routines)
    rec = _stage2(ir, {LAT: _back_after(34)})
    assert _sets(ir, LAT) == 2 and _sets(ir, REAR) == 2 and "band_hold" not in rec
    assert _refusal(ir, routines) is None


def test_control_a_draft_without_the_generators_stamps_moves_nothing():
    """A chat-authored routine carries no stamps: nothing says the week needs the set, so stage 2 moves none."""
    routines = _week()
    ir = _engine_draft(routines, stamps=False)
    rec = _stage2(ir, {LAT: _back_after(34)})
    assert _sets(ir, LAT) == 2 and _sets(ir, REAR) == 2 and "band_hold" not in rec


def test_a_second_pass_re_evaluates_the_draft_and_never_compounds_the_move():
    """Stage 2 restores the coach's draft before the narration pass re-applies the verdicts: one move, never two."""
    routines = _week()
    ir = _engine_draft(routines)
    total = sum(working_set_count(e.sets) for e in ir.exercises)
    rec = _stage2(ir, {LAT: _back_after(34)}, passes=2)
    assert (_sets(ir, LAT), _sets(ir, REAR)) == (2, 3) and len(rec["band_hold"]) == 1, rec.get("band_hold")
    assert sum(working_set_count(e.sets) for e in ir.exercises) == total
    assert _refusal(ir, routines) is None


# ── the ingest-triggered run feeds the alarm ──────────────────────────────────────────────────────────────────────────────
def _ingest(monkeypatch, capsys, commit_check: dict | None) -> tuple[list[dict], str]:
    from mcp import nightly_predraft as npd, predraft_ingest

    result = {"outcome": "drafted", "routine_id": "synthetic", "commit_check": commit_check}
    monkeypatch.setattr(predraft_ingest, "_gate_and_run", lambda ids, target: dict(result))
    predraft_ingest.lambda_entry({"job": "nightly_predraft", "trigger": npd.INGEST_TRIGGER, "workout_ids": ["w1"]})
    out = capsys.readouterr().out
    points = [json.loads(line) for line in out.splitlines() if line.startswith("{") and '"_aws"' in line]
    return points, out


def test_the_ingest_run_emits_the_commit_checks_datapoint(monkeypatch, capsys):
    from mcp import nightly_predraft as npd, predraft_commit_check as pcc

    points, _ = _ingest(monkeypatch, capsys, {"committable_unchanged": False, "codes": ["WEEK_COMMITMENT"], "degraded": []})
    assert [p[pcc.METRIC] for p in points if pcc.METRIC in p] == [1], points
    assert not [p for p in points if npd.JOB["metric_name"] in p], "the dead-man datapoint stays the scheduled run's"
    points, _ = _ingest(monkeypatch, capsys, {"committable_unchanged": True, "codes": [], "degraded": []})
    assert [p[pcc.METRIC] for p in points if pcc.METRIC in p] == [0]


def test_control_an_ingest_run_with_no_verdict_emits_nothing(monkeypatch, capsys):
    from mcp import predraft_commit_check as pcc

    points, _ = _ingest(monkeypatch, capsys, None)
    assert not [p for p in points if pcc.METRIC in p]


def test_the_ingest_run_logs_its_verdict_on_a_compact_line_of_its_own(monkeypatch, capsys, caplog):
    import logging

    from mcp import predraft_ingest

    caplog.set_level(logging.INFO, logger="nightly_predraft")
    _ingest(monkeypatch, capsys, {"committable_unchanged": False, "codes": ["WEEK_COMMITMENT"], "degraded": []})
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith(predraft_ingest.INGEST_SUMMARY_MARK + " "))
    body = json.loads(line.split(" ", 1)[1])
    assert body["commit_check"] == {"committable_unchanged": False, "codes": ["WEEK_COMMITMENT"], "degraded": []}
    assert not any(r.getMessage().startswith("NIGHTLY_PREDRAFT_SUMMARY") for r in caplog.records), "never counted as a scheduled run"
