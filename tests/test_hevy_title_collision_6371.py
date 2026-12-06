"""tests/test_hevy_title_collision_6371.py — two routines committed before either is performed get two Hevy routines.

THE INCIDENT (#6371). fcf63ab4 (target 2026-11-15) and 76249c06 (target 2026-11-16) were both committed before either
was performed. The title's N counted PERFORMED workouts only, so both rendered the same "Phase - Type - N - Y"; the
create's find-by-title (#3115) found the first one's Hevy routine and returned `linked_existing: True`, writing nothing;
neither commit path read the flag. Both platform routines ended up `active` on Hevy routine 19fdeeca.

Fixture = the wire: the commit runs end to end through the real `_action_commit`, `create_routine`,
`find_routine_by_title`, `verify_commit_landed`, `put_versioned`, `upsert_id_map` and `build_title_context`, against an
in-memory Hevy behind `urlopen_with_retry` (Hevy's response shapes) and a paged fake DynamoDB (tests/hevy_identity_fakes).
"""

from __future__ import annotations

import pytest
from training import routine_identity, routine_repo, routine_title
from training.routine_ir import RoutineSpec

from tests.hevy_identity_fakes import commit, install_commit_env, install_hevy, install_store, stored_ir, template_ids, wire_exercises


@pytest.fixture
def env(monkeypatch):
    store = install_store(monkeypatch)
    hevy = install_hevy(monkeypatch)
    install_commit_env(monkeypatch)
    return store, hevy


def _title(hevy, hevy_id):
    return hevy.routines[hevy_id]["title"]


def test_two_routines_committed_before_either_is_performed_get_distinct_titles_and_distinct_hevy_routines(env):
    _, hevy = env
    stored_ir("r-day1", "2026-11-15")
    stored_ir("r-day2", "2026-11-16", movements=("goblet_squat", "machine_row"))

    first = commit("r-day1")
    second = commit("r-day2")

    assert first["status"] == "committed", first
    assert second["status"] == "committed", second
    assert first["hevy_routine_id"] != second["hevy_routine_id"], "the second routine adopted the first's Hevy routine"
    assert _title(hevy, first["hevy_routine_id"]) != _title(hevy, second["hevy_routine_id"])
    assert len(hevy.routines) == 2
    # each Hevy routine holds its OWN session, and the id map says which is whose
    assert template_ids(hevy.routines[second["hevy_routine_id"]]) == ["AAAA0003", "AAAA0002"]
    assert routine_repo.lookup_routine_id(first["hevy_routine_id"]) == "r-day1"
    assert routine_repo.lookup_routine_id(second["hevy_routine_id"]) == "r-day2"


def test_a_title_link_to_ANOTHER_routines_hevy_routine_fails_the_commit_by_name(env, monkeypatch):
    """Force the collision the counter now prevents (the counter returns the same N for both): the create's title lookup
    finds the first routine's Hevy routine, and the commit refuses with HEVY_ROUTINE_TAKEN instead of linking."""
    _, hevy = env
    monkeypatch.setattr(routine_title, "count_pending_of_type", lambda *a, **k: 0)
    stored_ir("r-day1", "2026-11-15")
    stored_ir("r-day2", "2026-11-16", movements=("goblet_squat", "machine_row"))
    first = commit("r-day1")
    second = commit("r-day2")

    assert first["status"] == "committed"
    assert second.get("error_code") == "HEVY_ROUTINE_TAKEN", second
    assert first["hevy_routine_id"] in second["error"] and "r-day1" in second["error"]
    assert len(hevy.routines) == 1 and [m for m, _ in hevy.calls].count("PUT") == 0, "nothing was written to Hevy"
    after = routine_repo.get_current("r-day2")
    assert after.status == "draft" and not after.hevy_routine_id, "the refused routine was not linked or activated"


def test_the_cron_path_refuses_the_same_foreign_link(env, monkeypatch):
    """The cron's push reads `linked_existing` through the same `confirm_link` (it is the second blind spot #6371 names)."""
    stored_ir("r-day1", "2026-11-15")
    commit("r-day1")
    other = RoutineSpec(routine_id="r-day2", target_date="2026-11-16", archetype="upper")
    linked = {"routine": {"id": routine_repo.lookup_hevy_id("r-day1"), "title": "Foundation - Upper - 1 - 1", "exercises": []}}
    linked["linked_existing"] = True
    with pytest.raises(routine_identity.HevyRoutineTaken) as exc:
        routine_identity.confirm_link(other.routine_id, linked, {"routine": {"exercises": wire_exercises("AAAA0003")}})
    assert exc.value.owner == "r-day1"
    import inspect

    from operational import hevy_routine_cron_lambda as cron

    src = inspect.getsource(cron.lambda_handler)
    # #6465: the cron creates through `create_once`, whose last step is `confirm_link` (both paths share it)
    assert "ident.create_once(ir.routine_id, body)" in src and "except ident.HevyRoutineTaken" in src
    assert "confirm_link(routine_id, resp, body)" in inspect.getsource(routine_identity.create_once)


def test_NEGATIVE_CONTROL_a_same_routine_recommit_still_links_idempotently(env):
    """A replay of THIS routine's create (the IR lost its link; the map row names it) links, writes no second routine."""
    _, hevy = env
    stored_ir("r-day1", "2026-11-15")
    first = commit("r-day1")
    ir = routine_repo.get_current("r-day1")
    ir.hevy_routine_id = None  # e.g. a replayed draft that never carried the link
    ir.hevy_updated_at = None
    ir.parent_version, ir.version = ir.version, ir.version + 1
    routine_repo.put_versioned(ir)

    again = commit("r-day1")
    assert again["status"] == "committed", again
    assert again["hevy_routine_id"] == first["hevy_routine_id"]
    assert len(hevy.routines) == 1


def test_an_unmapped_routine_holding_exactly_this_body_is_a_lost_response_replay_and_links():
    """#3115's case: the POST landed, the commit died before the map row. No owner, identical content: link."""
    body = {"routine": {"title": "t", "exercises": wire_exercises("AAAA0001")}}
    existing = {"id": "hv-9", "title": "t", "exercises": wire_exercises("AAAA0001")}
    import unittest.mock as um

    with um.patch.object(routine_repo, "lookup_routine_id", return_value=None):
        routine_identity.confirm_link("r-x", {"routine": existing, "linked_existing": True}, body)  # no raise
        other = {**existing, "exercises": wire_exercises("AAAA0002")}
        with pytest.raises(routine_identity.HevyRoutineTaken):
            routine_identity.confirm_link("r-x", {"routine": other, "linked_existing": True}, body)


def test_the_pending_counter_counts_only_routines_waiting_in_hevy():
    """Pure: other routines of the type, pushed, today or later, not yet started. Skipped past sessions never count."""
    ir = RoutineSpec(routine_id="r-new", target_date="2026-11-17", archetype="upper")
    rows = [
        {"routine_id": "r-a", "archetype": "upper", "status": "active", "target_date": "2026-11-15", "hevy_routine_id": "h-a"},
        {"routine_id": "r-b", "archetype": "upper", "status": "unverified", "target_date": "2026-11-16", "hevy_routine_id": "h-b"},
        {"routine_id": "r-skipped", "archetype": "upper", "status": "active", "target_date": "2026-11-14", "hevy_routine_id": "h-s"},
        {"routine_id": "r-draft", "archetype": "upper", "status": "draft", "target_date": "2026-11-16", "hevy_routine_id": ""},
        {"routine_id": "r-lower", "archetype": "lower", "status": "active", "target_date": "2026-11-16", "hevy_routine_id": "h-l"},
        {"routine_id": "r-sup", "archetype": "upper", "status": "superseded", "target_date": "2026-11-16", "hevy_routine_id": "h-a"},
        {"routine_id": "r-new", "archetype": "upper", "status": "active", "target_date": "2026-11-17", "hevy_routine_id": "h-n"},
    ]
    assert routine_title.count_pending_of_type(ir, rows, [], "2026-11-15") == 2
    started = [{"date": "2026-11-15", "hevy_routine_id": "h-a", "workout_uid": "hevy:w1"}]
    assert routine_title.count_pending_of_type(ir, rows, started, "2026-11-15") == 1, "a started routine is in the performed count"


def test_a_superseded_routine_refuses_to_commit(env):
    stored_ir("r-sup", "2026-11-15", status="superseded", hevy_routine_id="hv-other")
    out = commit("r-sup")
    assert out.get("error_code") == "ROUTINE_SUPERSEDED", out


def test_a_redraft_of_a_superseded_routine_does_not_carry_its_foreign_hevy_link(env):
    stored_ir("r-sup", "2026-11-15", status="superseded", hevy_routine_id="hv-other")
    fresh = RoutineSpec(routine_id="r-sup", target_date="2026-11-15", archetype="upper")
    routine_repo.draft_versioned(fresh)
    assert routine_repo.get_current("r-sup").hevy_routine_id is None
