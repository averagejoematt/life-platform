"""tests/test_ambiguous_put_6386.py — a Hevy PUT that errored but landed does not lock the routine out.

THE DEFECT (#6386). The update branch PUTs with a GET-before-PUT guard on `updated_at`. When the PUT timed out or came
back 5xx but Hevy had applied it, the commit failed with `hevy_updated_at` still the OLD value; the next commit's guard
then saw Hevy's newer `updated_at` and raised HEVY_CONFLICT — "in-app edit detected" — about our own write.

Fixture = the wire: the in-memory Hevy applies the PUT and THEN raises (a read timeout, or HTTP 502 → the client's
HevyRetryable), exactly the ambiguous shape; the real guard, client and commit path run against it.
"""

from __future__ import annotations

import pytest
from training import hevy_write_client as wc, routine_repo

from tests.hevy_identity_fakes import commit, install_commit_env, install_hevy, install_store, stored_ir, template_ids


@pytest.fixture
def env(monkeypatch):
    store = install_store(monkeypatch)
    hevy = install_hevy(monkeypatch)
    install_commit_env(monkeypatch)
    return store, hevy


def _committed(hevy):
    stored_ir("r-put", "2026-11-15")
    first = commit("r-put")
    assert first["status"] == "committed", first
    return first["hevy_routine_id"]


def _redraft(movements):
    """A new version of the same routine with different content — what a re-commit after a re-draft sends."""
    from training.routine_ir import ExerciseBlock, Set

    from tests.redteam_binding_testkit import bind

    ir = routine_repo.get_current("r-put")
    ir.exercises = [ExerciseBlock(movement_key=m, sets=[Set(type="normal", weight_kg=20.0, reps=8)] * 3) for m in movements]
    ir.parent_version, ir.version = ir.version, ir.version + 1
    bind(ir)
    routine_repo.put_versioned(ir)


@pytest.mark.parametrize("failure", ["timeout", 502])
def test_a_landed_but_errored_put_reconciles_and_the_next_commit_succeeds(env, failure):
    _, hevy = env
    hevy_id = _committed(hevy)
    _redraft(("goblet_squat", "machine_row"))
    hevy.fail_next_put = failure

    second = commit("r-put")
    assert second["status"] == "committed", second
    assert routine_repo.get_current("r-put").hevy_updated_at == hevy.routines[hevy_id]["updated_at"], "updated_at reconciled"

    _redraft(("db_bench_press_flat",))
    third = commit("r-put")  # pre-fix: HEVY_CONFLICT "in-app edit detected" about our own write
    assert third["status"] == "committed", third
    assert template_ids(hevy.routines[hevy_id]) == ["AAAA0001"]


def test_an_errored_put_that_did_NOT_land_is_named_unverified_never_an_in_app_edit(env, monkeypatch):
    _, hevy = env
    _committed(hevy)
    _redraft(("goblet_squat", "machine_row"))

    def put_never_lands(req, timeout=30, max_attempts=None):
        if req.get_method() == "PUT":
            raise TimeoutError("The read operation timed out")
        return hevy.urlopen(req, timeout, max_attempts)

    monkeypatch.setattr(wc, "urlopen_with_retry", put_never_lands)
    out = commit("r-put")
    assert out.get("error_code") == "HEVY_WRITE_UNVERIFIED", out
    assert "NOT an in-app edit" in out["error"] and "in-app edit detected" not in out["error"]


def test_a_stale_timestamp_over_our_own_content_proceeds(env):
    """The other half: a write that landed after the commit gave up. Hevy holds THIS body under a newer updated_at."""
    _, hevy = env
    hevy_id = _committed(hevy)
    hevy.routines[hevy_id]["updated_at"] = "2026-11-15T23:59:59Z"  # moved, content unchanged
    out = commit("r-put")
    assert out["status"] == "committed", out


def test_NEGATIVE_CONTROL_a_genuine_in_app_edit_still_raises_HEVY_CONFLICT(env):
    _, hevy = env
    hevy_id = _committed(hevy)
    edited = [dict(e, notes="he changed this in the app") for e in hevy.routines[hevy_id]["exercises"]]
    hevy.edit_in_app(hevy_id, exercises=edited)
    _redraft(("goblet_squat", "machine_row"))
    out = commit("r-put")
    assert out.get("error_code") == "HEVY_CONFLICT", out
    assert "in-app edit" in out["error"]
    assert hevy.routines[hevy_id]["exercises"][0]["notes"] == "he changed this in the app", "nothing clobbered"
