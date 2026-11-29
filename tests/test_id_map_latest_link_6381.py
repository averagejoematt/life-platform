"""tests/test_id_map_latest_link_6381.py — HEVY#<id> names the LATEST routine committed to it; the write is atomic.

THE INCIDENT (#6381). Hevy routine a98f6295 was linked to platform routine 7d20b767 (06-18) and later to 3c8455a3
(09-09). `upsert_id_map` wrote PLATFORM# then HEVY# as two conditional puts: the second link's PLATFORM# put succeeded,
its HEVY# put failed its `attribute_not_exists` condition, and both callers swallowed the exception as "already
present". The reverse lookup (`adherence_calc`) kept answering 7d20b767, and the 09-09 workout was graded against June's
routine at 7.1%.

Fixture = the wire: the paged fake DynamoDB evaluates the real condition expressions, and its `transact_write_items`
takes the low-level serialized shape and is all-or-nothing, as DynamoDB's is.
"""

from __future__ import annotations

import pytest
from training import routine_identity, routine_repo

from tests.hevy_identity_fakes import install_store


@pytest.fixture
def store(monkeypatch):
    return install_store(monkeypatch)


def test_a_hevy_id_linked_to_two_routines_reverse_looks_up_the_latest(store):
    routine_repo.upsert_id_map("r-june", "hv-a98f", "2026-06-18T13:00:00+00:00")
    out = routine_repo.upsert_id_map("r-sept", "hv-a98f", "2026-09-09T13:00:00+00:00")  # pre-fix: RoutineConflict, swallowed

    assert routine_repo.lookup_routine_id("hv-a98f") == "r-sept"
    assert routine_repo.lookup_hevy_id("r-sept") == "hv-a98f"
    assert out["status"] == "repointed" and out["previous_routine_id"] == "r-june", "the repoint is reported, not silent"


def test_both_rows_are_one_transaction(store):
    routine_repo.upsert_id_map("r-1", "hv-1", "2026-11-15T19:41:00+00:00")
    tx = store.store and routine_repo._ddb.meta.client.transactions
    assert len(tx) == 1 and sorted(i["sk"] for i in tx[0]) == ["HEVY#hv-1", "PLATFORM#r-1"]


def test_a_stale_commit_arriving_late_is_refused_and_writes_NEITHER_row(store):
    routine_repo.upsert_id_map("r-new", "hv-1", "2026-11-16T10:00:00+00:00")
    with pytest.raises(routine_repo.RoutineConflict):
        routine_repo.upsert_id_map("r-old", "hv-1", "2026-11-15T10:00:00+00:00")
    assert routine_repo.lookup_routine_id("hv-1") == "r-new"
    assert routine_repo.lookup_hevy_id("r-old") is None, "a half-written map (PLATFORM# without HEVY#) cannot exist"


def test_a_recommit_of_the_same_routine_is_unchanged_not_an_error(store):
    routine_repo.upsert_id_map("r-1", "hv-1", "2026-11-15T10:00:00+00:00")
    assert routine_repo.upsert_id_map("r-1", "hv-1", "2026-11-15T11:00:00+00:00")["status"] == "unchanged"


def test_the_commit_paths_REPORT_a_failed_map_write_instead_of_swallowing_it(store, monkeypatch, caplog):
    def boom(*a, **k):
        raise RuntimeError("ProvisionedThroughputExceeded")

    monkeypatch.setattr(routine_repo, "upsert_id_map", boom)
    lines = routine_identity.link_id_map("r-1", "hv-1", "2026-11-15T10:00:00+00:00")
    assert lines and "id-map write FAILED" in lines[0] and "ProvisionedThroughputExceeded" in lines[0]
    assert not any("already present" in r.getMessage() for r in caplog.records)
    # and the repoint line rides in the result too
    monkeypatch.setattr(routine_repo, "upsert_id_map", lambda *a: {"status": "repointed", "previous_routine_id": "r-0"})
    assert routine_identity.link_id_map("r-1", "hv-1", None) == ["id map: Hevy routine hv-1 now names routine r-1 (was r-0)."]


def test_neither_commit_path_swallows_the_map_write_any_more():
    """Source read: the two `except ...: logger.info("id-map already present")` / `pass` swallows are gone."""
    import inspect

    from operational import hevy_routine_cron_lambda as cron

    from mcp import tools_hevy_routine as t

    for fn in (t._action_commit, cron.lambda_handler):
        src = inspect.getsource(fn)
        assert "upsert_id_map" not in src and "already present" not in src, fn.__name__
        assert "record_commit(" in src, fn.__name__
