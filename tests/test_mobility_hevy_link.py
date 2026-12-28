"""The timer link in the routine's Stretching block: it arrives, it never blocks a lift, and it never becomes public."""

import importlib
import json

import pytest
from training import hevy_common, hevy_compiler
from training.hevy_note_types import without_mobility
from training.routine_ir import ExerciseBlock, Set

from tests.hevy_identity_fakes import TODAY, install_commit_env, install_hevy, install_store, stored_ir, template_ids
from tests.test_mobility_repo import Table

STRETCHING = hevy_compiler.STRETCHING_TEMPLATE_ID
LINK = "https://averagejoematt.com/mobility/#r="


@pytest.fixture
def hevy(monkeypatch):
    """The real commit, over an in-memory Hevy and an in-memory mobility partition."""
    install_store(monkeypatch)
    fake = install_hevy(monkeypatch)
    tool = install_commit_env(monkeypatch)
    mobility = importlib.import_module("mcp.tools_mobility")
    fake.mobility = Table()
    monkeypatch.setattr(mobility, "_table", lambda: fake.mobility)
    monkeypatch.setattr(mobility, "pacific_today", lambda: TODAY)
    fake.call = lambda action, rid="r1", **kw: tool.tool_manage_hevy_routine({"action": action, "routine_id": rid, **kw})
    fake.plan = lambda **kw: mobility.tool_manage_mobility({"action": "plan", "date": TODAY, "mode": "in_lift", **kw})
    return fake


def last(hevy):
    return next(iter(hevy.routines.values()))["exercises"][-1]


def with_stretching(notes="", seconds=600):
    ir = stored_ir("r1", TODAY)
    ir.exercises.append(ExerciseBlock(movement_key=f"tmpl:{STRETCHING}", sets=[Set(duration_seconds=seconds)], notes=notes))
    from training import routine_repo

    from tests.redteam_binding_testkit import bind

    ir.version += 1
    bind(ir)
    routine_repo.put_versioned(ir)


def test_a_lifting_routine_gets_a_stretching_block_with_the_poses_and_the_link(hevy):
    stored_ir("r1", TODAY)
    out = hevy.call("commit")
    assert out["status"] == "committed" and out["verified"] and "warnings" not in out
    plan = hevy.plan()
    assert out["stretching"]["session_id"] == plan["session_id"]
    block = last(hevy)
    assert template_ids({"exercises": [block]}) == [STRETCHING] and block["sets"][0]["duration_seconds"] == plan["minutes"] * 60
    lines = block["notes"].split("\n")
    assert lines[-1] == plan["timer_url"] and lines[-1].startswith(LINK)  # alone on its line, so a tap opens it
    assert all(f"{p['name']} {p['dose']}" in lines for p in plan["poses"])
    assert not any(p["reason"] in block["notes"] for p in plan["poses"])


def test_a_stretching_block_already_there_is_used_not_doubled(hevy):
    with_stretching("10 minutes.")
    hevy.call("commit")
    routine = next(iter(hevy.routines.values()))
    assert template_ids(routine).count(STRETCHING) == 1
    assert last(hevy)["notes"].startswith("Mobility") and last(hevy)["sets"][0]["duration_seconds"] == 600


def test_words_already_in_the_block_are_kept(hevy):
    with_stretching("Easy on the left hip.")
    hevy.call("commit")
    assert last(hevy)["notes"].startswith("Easy on the left hip.\n\nMobility")


def test_the_session_already_planned_for_the_day_is_the_one_linked(hevy):
    stored_ir("r1", TODAY)
    plan = hevy.plan(kind="upper", minutes=15)
    hevy.call("commit")
    assert last(hevy)["notes"].endswith(plan["timer_url"])


def test_a_preview_shows_the_same_link_and_writes_nothing(hevy):
    stored_ir("r1", TODAY)
    preview = hevy.call("dry_run")
    assert not hevy.mobility.rows
    hevy.call("commit")
    assert preview["wire_body"]["routine"]["exercises"][-1]["notes"] == last(hevy)["notes"]


def test_committing_again_changes_neither_the_session_nor_the_block_count(hevy):
    stored_ir("r1", TODAY)
    hevy.call("commit")
    first, rows = last(hevy)["notes"], len(hevy.mobility.rows)
    assert hevy.call("commit")["status"] in ("committed", "unverified")
    routine = next(iter(hevy.routines.values()))
    assert last(hevy)["notes"] == first and len(hevy.mobility.rows) == rows and template_ids(routine).count(STRETCHING) == 1


def test_the_stored_routine_never_carries_the_link(hevy):
    from training import routine_repo

    stored_ir("r1", TODAY)
    hevy.call("commit")
    table = routine_repo._table
    assert "/mobility/" not in json.dumps(list(table.store.values()), default=str)


def test_a_mobility_failure_never_stops_the_lift(hevy, monkeypatch):
    stored_ir("r1", TODAY)

    def broken():
        raise RuntimeError("down")

    monkeypatch.setattr(importlib.import_module("mcp.tools_mobility"), "_table", broken)
    out = hevy.call("commit")
    assert out["status"] == "committed" and STRETCHING not in template_ids(next(iter(hevy.routines.values())))
    assert any("stretching" in w for w in out["warnings"])


def test_he_can_leave_it_out(hevy):
    stored_ir("r1", TODAY)
    out = hevy.call("commit", stretching=False)
    assert STRETCHING not in template_ids(next(iter(hevy.routines.values()))) and "stretching" not in out and not hevy.mobility.rows


def test_a_past_day_and_a_day_without_lifting_get_nothing(hevy):
    stored_ir("r1", "2026-11-14")
    assert "stretching" not in hevy.call("commit")
    timed = {"routine": {"exercises": [{"sets": [{"type": "normal", "duration_seconds": 1800}]}]}}
    assert not hevy_compiler.has_lifting(timed)


# ── privacy: a routine note does not become a workout note, but if one ever did ─────────────────────────────────────────


def test_a_copied_link_is_dropped_before_the_workout_is_stored(hevy):
    stored_ir("r1", TODAY)
    hevy.call("commit")
    note = last(hevy)["notes"]
    raw = {"id": "w", "start_time": f"{TODAY}T18:00:00Z", "end_time": f"{TODAY}T19:00:00Z", "title": "Upper"}
    raw["exercises"] = [{"title": "Stretching", "notes": f"{note}\nfelt fine", "sets": [{"duration_seconds": 600}]}]
    row = hevy_common.normalize_workout(raw)
    text = json.dumps(row, default=str)
    assert "/mobility/" not in text and hevy.plan()["poses"][0]["name"] not in text and "felt fine" in text


@pytest.mark.parametrize("note", [None, "", "5.0 incline 3.3 speed", "see https://example.com/#r=abc"])
def test_every_other_note_is_untouched(note):
    assert without_mobility(note) == (note or "")


@pytest.mark.parametrize("change", [
    lambda n: n.replace("https://", ""), lambda n: n.replace("https", "Https"), lambda n: n.split("\n\n")[0],
    lambda n: n.replace("#r=", "#r=\n"), lambda n: " ".join(n.split()), lambda n: n.split("#", 1)[1],  # the code alone
])  # fmt: skip
def test_a_link_pasted_in_another_shape_is_dropped_too(hevy, change):
    plan = hevy.plan()
    left = without_mobility(f"before\n{change(plan['hevy_note'])}\nfelt fine")
    assert plan["timer_url"][-40:] not in left and not any(p["name"] in left for p in plan["poses"])
    assert left.startswith("before") and left.endswith("felt fine")


def test_the_public_workouts_route_withholds_the_link_and_the_stretching_note(monkeypatch):
    from web import site_api_training

    exercises = [
        {"name": "Stretching", "notes": "left hip tight", "sets": []},
        {"name": "Treadmill", "notes": f"flat 5 min {LINK}abc-_", "sets": []},
    ]
    assert [site_api_training._public_note(e) for e in exercises] == ["", "flat 5 min"]
