"""tests/test_unverified_commit_6385.py — an unverified commit is stored ONCE, as `unverified`, and says so.

THE INCIDENT (#6385). Live traceback 2026-11-15T19:41:45Z (fcf63ab4): the commit wrote the routine `active`, the
readback did not verify, and the commit wrote it AGAIN at the same VERSION as `unverified`. The version guard refused
the second write (`RoutineConflict`), the exception escaped the tool, and the routine stayed stored `active` — a write
nobody could see, reported as live.

Fixture = the wire: the real commit path against the in-memory Hevy and the paged fake DynamoDB, whose `put_item`
evaluates `put_versioned`'s `attribute_not_exists` condition exactly as DynamoDB does. The readback is made to disagree
the way it did live: Hevy holds a different exercise list from the one sent.
"""

from __future__ import annotations

import pytest
from training import hevy_write_client as wc, routine_repo

from tests.hevy_identity_fakes import commit, install_commit_env, install_hevy, install_store, stored_ir


@pytest.fixture
def env(monkeypatch):
    store = install_store(monkeypatch)
    hevy = install_hevy(monkeypatch)
    install_commit_env(monkeypatch)
    return store, hevy


def _versions(store, routine_id):
    return sorted(sk for (pk, sk) in store.store if pk == routine_repo._pk(routine_id) and sk != "VERSION#current")


def test_an_unverified_commit_writes_once_raises_nothing_and_is_stored_unverified(env, monkeypatch):
    store, hevy = env
    real_get = wc.get_routine

    def readback_disagrees(rid):
        got = real_get(rid)
        got["routine"] = {**got["routine"], "exercises": got["routine"]["exercises"][:1]}  # Hevy holds less than was sent
        return got

    monkeypatch.setattr(wc, "get_routine", readback_disagrees)
    stored_ir("r-unv", "2026-11-15")
    puts_before = len(store.put_calls)

    out = commit("r-unv")  # pre-fix: RoutineConflict escaped here

    assert out["status"] == "unverified", out
    assert out["error"].startswith("NOT VERIFIED"), out
    current = routine_repo.get_current("r-unv")
    assert current.status == "unverified", "a failed verification must never be stored active"
    assert _versions(store, "r-unv") == ["VERSION#000001", "VERSION#000002"], "ONE versioned write for the commit"
    history = [c for c in store.put_calls[puts_before:] if str(c.get("sk", "")).startswith("VERSION#0")]
    assert [c["status"] for c in history] == ["unverified"]


def test_NEGATIVE_CONTROL_a_verified_commit_is_unchanged(env):
    store, _ = env
    stored_ir("r-ok", "2026-11-15")
    out = commit("r-ok")
    assert out["status"] == "committed" and out["verified"] is True and "error" not in out, out
    assert routine_repo.get_current("r-ok").status == "active"
    assert _versions(store, "r-ok") == ["VERSION#000001", "VERSION#000002"]
