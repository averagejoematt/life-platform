"""tests/test_pain_lighter_at_commit_6462.py — a lighter load for a pain note commits; an unsanctioned one still refuses (#6462).

The 2026-11-30 Hevy workflows review (safety-4): the commit gate (`mcp/hevy_prescription_gate.py`) refused a pain-motivated
lighter load on the SAME lift — a squat drafted under its floor after a knee note was a `SUBTRACT_ONLY_VIOLATION`, "not
overridable from chat", so the only legal pain response was to drop or swap the lift.

The fix lowers the floor only where the live joint rule itself reaches the lift (`live_session.pain_context` over the fresh note
layer of #6467 -> `live_program.joint_flags` -> `live_pain.hit`), by the charter's `progression.pain_lighter.max_pct` at most
(owner ruling 2026-12-05 on #6462: up to 30 % lighter than the floor); a failed pain read allows the same capped lighter load
and says so. It never
admits a heavier load. Every test drives the real gate over the repo's approved library and catalog; the only seams are the
one DynamoDB table every pain read goes through (`exercise_history._table`), `AWS_LAMBDA_FUNCTION_NAME` (the read runs inside a
Lambda), the private overlay (none) and the gate's Hevy-record read (`_pain_workouts`). Every note text and load is SYNTHETIC.

Failing first on origin/main (983dcc353, charter 1.57.0): all 13 red there (no pain pass, no charter cap). Mutation controls run
on the lane are listed in the PR body.
"""

from __future__ import annotations

import os
import pathlib
import sys
from contextlib import ExitStack
from typing import Any
from unittest.mock import patch

import pytest

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")

REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "lambdas")):
    if p not in sys.path:
        sys.path.insert(0, p)

from training import exercise_history as eh, rep_scheme, selection_engine as se, training_charter as tc  # noqa: E402
from training.routine_ir import ExerciseBlock, RoutineSpec, Set  # noqa: E402

from mcp import hevy_prescription_gate as gate  # noqa: E402

DAY = "2026-12-07"
NOTE_DAY = "2026-12-05"
LB = rep_scheme.LB_IN_KG
SQUAT, GOBLET, PULL = "D04AC939", "3D0C7C75", "6A6C31A5"  # the catalog's template hints: squat_barbell, goblet_squat, lat_pulldown
KNEE_NOTE = "knee 5/10 on the way down"  # synthetic
ELBOW_NOTE = "elbow 5/10 at the bottom"  # synthetic
FLOOR_LB, BACK_OFF_LB = 205, 185  # the repro's ramp floor (synthetic) and a back-off floor under it
CAP_TOP_LB, CAP_BACK_LB = 140, 125  # the charter's pain cap under each: 70 % rounded DOWN on the 5-lb grid
LIGHT = (155, 135)  # the issue's repro: ~24 % under the 205 floor — inside the owner's 30 %
DEEP = (135, 120)  # ~34 % under the 205 floor — past the owner's 30 %


def _kg(lb: float) -> float:
    return lb * LB


class _Table:
    """The one DynamoDB seam every pain read goes through: an empty note layer (a Hevy note with no record is classed from its
    own words) and no dismissals; `fail` names templates whose read raises."""

    def __init__(self, fail: set[str] | None = None):
        self.fail = fail or set()

    @staticmethod
    def _pk(cond: Any) -> str:
        for v in cond.get_expression()["values"]:
            got = _Table._pk(v) if hasattr(v, "get_expression") else (v if isinstance(v, str) and v.startswith("USER#") else "")
            if got:
                return got
        return ""

    def query(self, **kw: Any) -> dict[str, Any]:
        pk = self._pk(kw["KeyConditionExpression"])
        if pk.rsplit("#", 1)[-1].upper() in self.fail:
            raise RuntimeError("synthetic note read failure")
        return {"Items": []}


def _ex(tid: str, title: str, note: str = "") -> dict[str, Any]:
    return {"template_id": tid, "title": title, "notes": note, "sets": [{"weight_kg": 60.0, "reps": 5}]}


def _workouts(squat_note: str = "", goblet_note: str = "", pull_note: str = "") -> list[dict[str, Any]]:
    return [
        {"date": "2026-12-01", "exercises": [_ex(PULL, "Lat Pulldown (Cable)", pull_note)]},
        {"date": NOTE_DAY, "exercises": [_ex(SQUAT, "Squat (Barbell)", squat_note), _ex(GOBLET, "Goblet Squat", goblet_note)]},
    ]


def _ir(top_lb: float, back_lb: float) -> RoutineSpec:
    """A chat-authored lower day: the squat at [top, back-off, back-off] under a stored floor audit (the reuse path)."""
    rows = {
        "squat_barbell": {
            "status": "ok",
            "floor_kg": _kg(FLOOR_LB),
            "back_off_floor_kg": _kg(BACK_OFF_LB),
            "basis": {"date": "2026-11-20"},
        },
    }
    return RoutineSpec(
        routine_id="synthetic-6462",
        target_date=DAY,
        archetype="lower",
        variant="ideal",
        source_action="draft_custom",
        exercises=[
            ExerciseBlock(
                movement_key="squat_barbell",
                sets=[Set(weight_kg=_kg(top_lb), reps=5), Set(weight_kg=_kg(back_lb), reps=5), Set(weight_kg=_kg(back_lb), reps=5)],
            )
        ],
        inputs_snapshot={"load_floors": {"status": "applied", "source": "routine_generator", "band": "B", "movements": rows}},
    )


def _gate(ir: RoutineSpec, workouts: Any, table: _Table | None = None, in_lambda: bool = True) -> dict[str, Any]:
    with ExitStack() as st:
        st.enter_context(patch.object(se, "load_overlay_failsoft", lambda: None))
        st.enter_context(patch.object(eh, "_table", lambda: table or _Table()))
        st.enter_context(patch.object(gate, "_pain_workouts", workouts if callable(workouts) else (lambda _d: workouts)))
        st.enter_context(patch.dict(os.environ, {"AWS_LAMBDA_FUNCTION_NAME": "life-platform-mcp"} if in_lambda else {}))
        if not in_lambda:
            os.environ.pop("AWS_LAMBDA_FUNCTION_NAME", None)
        return gate.prescription_gate(ir)


def _squat(g: dict[str, Any]) -> dict[str, Any]:
    return g["load_floors"]["movements"]["squat_barbell"]


def test_the_cap_is_the_owners_charter_value():
    """The depth is the owner's ruling of 2026-12-05, read from the charter (never the 10 % re-entry rung), with its change-log line."""
    assert gate.pain_cap_pct() == 30.0 == float(tc.charter_value("progression.pain_lighter.max_pct"))
    assert tc.charter_value("progression.pain_lighter.ruling") == "#6462"
    # found by its own content, not by position: a later ruling appends after it (#5934 added 1.59.0)
    (line,) = [c for c in tc.charter_value("change_log") if "#6462" in c["by"] and "pain_lighter" in c["what"]]
    assert line["version"] == "1.58.0" and line["date"] == "2026-12-05"
    assert gate._pain_floor_kg(_kg(FLOOR_LB), 30.0) == pytest.approx(_kg(CAP_TOP_LB))
    assert gate._pain_floor_kg(_kg(BACK_OFF_LB), 30.0) == pytest.approx(_kg(CAP_BACK_LB))


def test_the_cap_moves_with_the_charter_and_an_absent_cap_lowers_nothing(monkeypatch):
    """Move only the charter value and watch the gate move; take it away and the strict floor stands (no depth invented)."""
    real = tc.charter_value

    def charter(value):
        return lambda dotted, default=None: value if dotted == gate.PAIN_CAP_KEY else real(dotted, default)

    monkeypatch.setattr(tc, "charter_value", charter(10))
    assert _gate(_ir(*LIGHT), _workouts(squat_note=KNEE_NOTE))["verdict"] == "refuse"
    monkeypatch.setattr(tc, "charter_value", charter(None))
    g = _gate(_ir(*LIGHT), _workouts(squat_note=KNEE_NOTE))
    assert g["verdict"] == "refuse" and "pain_lighter" not in _squat(g) and "cap_error" in g["load_floors"]["pain_lighter"]


def test_lighter_with_an_open_knee_flag_on_the_squat_commits_with_the_reason():
    """The issue's repro: squat 155/135 against a 205 floor (~24 % lighter) after a knee note on the squat now commits."""
    g = _gate(_ir(*LIGHT), _workouts(squat_note=KNEE_NOTE))
    assert g["verdict"] == "clean", gate.refusal_message(g)
    pl = _squat(g)["pain_lighter"]
    assert pl["kind"] == "open" and pl["site"] == "knee" and pl["used"] is True, pl
    assert pl["reason"] == "lighter for a pain note on knee; software allows it while the flag is open"
    assert pl["ramp_floor_kg"] == pytest.approx(_kg(FLOOR_LB)) and _squat(g)["floor_kg"] == pytest.approx(_kg(CAP_TOP_LB))
    assert g["load_floors"]["pain_lighter"]["sanctioned"] == ["squat_barbell"]
    line = gate.summary(g)
    assert "clean" in line and "squat_barbell: lighter for a pain note on knee; software allows it while the flag is open" in line


def test_a_knee_note_on_another_knee_lift_reaches_the_squat():
    """The lift's JOINT, not only its own note: a knee note on the goblet squat reaches the squat (knee HIGH) — the joint rule."""
    g = _gate(_ir(*LIGHT), _workouts(goblet_note=KNEE_NOTE))
    assert g["verdict"] == "clean", gate.refusal_message(g)
    assert _squat(g)["pain_lighter"]["site"] == "knee"


def test_lighter_with_no_flag_is_refused():
    """The control: the same lighter squat with no pain note anywhere — the floor stands, the refusal names it."""
    g = _gate(_ir(*LIGHT), _workouts())
    assert g["verdict"] == "refuse" and "pain_lighter" not in _squat(g)
    assert g["load_floors"]["pain_lighter"]["sanctioned"] == []
    assert "not overridable from chat" in gate.refusal_message(g)


def test_a_flag_on_another_joint_is_refused():
    """An elbow note on the pulldown: the squat loads the elbow LOW, so the flag does not reach it — refused."""
    g = _gate(_ir(*LIGHT), _workouts(pull_note=ELBOW_NOTE))
    assert g["verdict"] == "refuse" and "pain_lighter" not in _squat(g)


def test_deeper_than_the_cap_is_refused_even_with_the_flag():
    """More than 30 % lighter (135/120 against 205/185) is refused even with the flag, and the refusal names the cap."""
    g = _gate(_ir(*DEEP), _workouts(squat_note=KNEE_NOTE))
    assert g["verdict"] == "refuse"
    violations = g["audit"]["violations"]
    assert sorted({round(v["floor_kg"] / LB) for v in violations}) == [CAP_BACK_LB, CAP_TOP_LB], violations
    msg = gate.refusal_message(g)
    assert "lighter for a pain note on knee" in msg and "no deeper" in msg, msg


def test_a_failed_pain_read_allows_the_capped_lighter_load_and_says_so():
    def boom(_d: str) -> list:
        raise RuntimeError("synthetic Hevy read failure")

    g = _gate(_ir(*LIGHT), boom)
    assert g["verdict"] == "clean", gate.refusal_message(g)
    assert g["load_floors"]["pain_lighter"]["state"] == "read_failed"
    assert _squat(g)["pain_lighter"]["reason"].startswith("pain notes could not be read")
    assert "pain notes could not be read" in gate.summary(g)
    # still capped: a read failure never removes the floor
    assert _gate(_ir(*DEEP), boom)["verdict"] == "refuse"


def test_one_unread_template_allows_lighter_on_that_lift_only():
    g = _gate(_ir(*LIGHT), _workouts(), table=_Table(fail={SQUAT}))
    assert g["verdict"] == "clean", gate.refusal_message(g)
    assert _squat(g)["pain_lighter"]["kind"] == "unread"


def test_a_heavier_load_is_unaffected():
    """With the flag open a load at or above the floor commits exactly as before: no `used`, no chat line."""
    g = _gate(_ir(225, 205), _workouts(squat_note=KNEE_NOTE))
    assert g["verdict"] == "clean" and _squat(g)["pain_lighter"]["used"] is False
    assert gate.pain_line(g) is None and "Pain (#6462)" not in gate.summary(g)


def test_outside_a_lambda_nothing_is_read_and_the_floor_stands():
    """The laptop / test path reads nothing (as `fresh_pain.reader`): the strict floor, no record of a sanction."""
    g = _gate(_ir(*LIGHT), _workouts(squat_note=KNEE_NOTE), in_lambda=False)
    assert g["verdict"] == "refuse" and g["load_floors"]["pain_lighter"]["state"] == "not_read"


def test_a_stored_exemption_closes_with_its_flag():
    """A routine whose stored audit carries last time's exemption is re-judged: with the flag closed, the ramp floor is back."""
    first = _gate(_ir(*LIGHT), _workouts(squat_note=KNEE_NOTE))
    ir = _ir(*LIGHT)
    ir.inputs_snapshot["load_floors"] = first["load_floors"]
    again = _gate(ir, _workouts())
    assert again["verdict"] == "refuse" and _squat(again)["floor_kg"] == pytest.approx(_kg(FLOOR_LB))


def test_the_commit_tool_commits_and_stamps_the_reason(monkeypatch):
    """Through `manage_hevy_routine commit`: the pain-lighter squat reaches Hevy and the stored audit carries the reason."""
    from mcp import tools_hevy_routine as t
    from tests.redteam_binding_testkit import bind

    ir = bind(_ir(*LIGHT))
    created = {"routine": {"id": "hevy-6462", "updated_at": f"{DAY}T05:00:00Z", "folder_id": 42}}
    with ExitStack() as st:
        st.enter_context(patch.object(se, "load_overlay_failsoft", lambda: None))
        st.enter_context(patch.object(eh, "_table", lambda: _Table()))
        st.enter_context(patch.object(gate, "_pain_workouts", lambda _d: _workouts(squat_note=KNEE_NOTE)))
        st.enter_context(patch.dict(os.environ, {"AWS_LAMBDA_FUNCTION_NAME": "life-platform-mcp"}))
        st.enter_context(patch("training.week_commitments.commit_refusal", return_value=None))  # not this contract
        st.enter_context(patch("training.routine_repo.get_current", return_value=ir))
        st.enter_context(patch("training.routine_repo.put_versioned"))
        st.enter_context(patch("training.routine_repo.upsert_id_map"))
        st.enter_context(patch("training.hevy_template_cache.resolve_movement", return_value="D04AC939"))
        st.enter_context(patch("training.routine_title.build_title_context", return_value={"phase": "Phase", "type_count_in_phase": 1}))
        st.enter_context(patch("training.hevy_write_client.list_folders", return_value={"routine_folders": [{"id": 42, "title": "Lower"}]}))
        create = st.enter_context(patch("training.hevy_write_client.create_routine", return_value=created))
        st.enter_context(
            patch(
                "training.hevy_write_client.verify_commit_landed",
                return_value={"verified": True, "reason": None, "folder_id": 42, "updated_at": f"{DAY}T05:00:00Z"},
            )
        )
        st.enter_context(patch("mcp.routine_spec_ledger.save_routine_spec", return_value={"saved": True, "key": "stub.json"}))
        out = t.tool_manage_hevy_routine({"action": "commit", "routine_id": ir.routine_id})
    assert create.called and "error_code" not in out, out
    assert "lighter for a pain note on knee" in out["prescription_gate"], out["prescription_gate"]
    assert ir.inputs_snapshot["load_floors"]["movements"]["squat_barbell"]["pain_lighter"]["used"] is True
