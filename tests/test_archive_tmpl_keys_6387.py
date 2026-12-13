"""tests/test_archive_tmpl_keys_6387.py — archiving a chat-built routine renames it from the title on his phone.

THE DEFECT (#6387). `archive` compiled its body with the raw catalog `resolve_movement`, which raises
MovementUnmappable on the `tmpl:<id>` keys every `draft_custom` routine carries — after it had already ensured the
Archive folder. It renamed from `ir.title` (the draft placeholder, "Lower — 2026-11-15"), and stored `hevy_folder_id` =
the Archive folder although `folder_id` is create-only in Hevy and nothing moved.

Fixture = the wire: a `tmpl:`-keyed routine committed through the real commit path to the in-memory Hevy (Hevy's
response shapes), then archived through the real tool.
"""

from __future__ import annotations

import pytest
from training import routine_repo

from mcp import tools_hevy_routine as _t
from tests.hevy_identity_fakes import TEMPLATE_IDS, commit, install_commit_env, install_hevy, install_store, stored_ir

_REAL_MAKE_RESOLVER = _t._make_resolver  # captured before any fixture holds it still


@pytest.fixture
def env(monkeypatch):
    store = install_store(monkeypatch)
    hevy = install_hevy(monkeypatch)
    install_commit_env(monkeypatch)
    return store, hevy


def _archive(routine_id):
    from mcp import tools_hevy_routine as t

    return t.tool_manage_hevy_routine({"action": "archive", "routine_id": routine_id})


def test_archiving_a_tmpl_keyed_routine_succeeds_and_renames_from_the_hevy_title(env, monkeypatch):
    from mcp import tools_hevy_routine as t

    _, hevy = env
    ir = stored_ir("r-custom", "2026-11-15", archetype="lower", movements=("tmpl:" + TEMPLATE_IDS["goblet_squat"],))
    committed = commit("r-custom")
    assert committed["status"] == "committed", committed
    hevy_id = committed["hevy_routine_id"]
    shown = hevy.routines[hevy_id]["title"]
    assert shown != ir.title, "fixture: the title on his phone is the rendered one, not the draft placeholder"
    before_folder = routine_repo.get_current("r-custom").hevy_folder_id

    # the archive runs on the REAL resolver — the raw `resolve_movement` it used to call is what crashed on `tmpl:`
    monkeypatch.setattr(t, "_make_resolver", _REAL_MAKE_RESOLVER)
    out = _archive("r-custom")

    assert out["status"] == "archived", out
    assert hevy.routines[hevy_id]["title"] == "[archived 2026-11-15] " + shown, "renamed from the title Hevy shows"
    after = routine_repo.get_current("r-custom")
    assert after.status == "archived"
    assert after.hevy_folder_id == before_folder, "the Archive folder is never recorded — nothing moved"
    assert any(f["title"] == "Archive" for f in hevy.folders) and out["archive_folder_id"] is not None


def test_the_real_resolver_is_the_one_archive_uses():
    """The crash: `resolve_movement` on a `tmpl:` key. Archive now compiles through the tool's `_make_resolver`."""
    import inspect

    from mcp import hevy_routine_archive, tools_hevy_routine as t

    assert "resolve_movement" not in inspect.getsource(hevy_routine_archive.action_archive)
    assert "action_archive(args, _make_resolver, _ensure_folder)" in inspect.getsource(t._action_archive)
    assert t._make_resolver()("tmpl:D8F7F851") == "D8F7F851"


def test_a_failed_rename_changes_nothing_locally_and_creates_no_folder(env):
    _, hevy = env
    stored_ir("r-arch", "2026-11-15")
    committed = commit("r-arch")
    hevy_id = committed["hevy_routine_id"]
    # he changes it in the app WHILE the rename is between its read and its PUT: the guarded rename must refuse (#6474: an
    # edit made before the archive is kept by the title-only body, not refused)
    hevy.edit_after_next_get[hevy_id] = {"exercises": []}
    before = routine_repo.get_current("r-arch")

    out = _archive("r-arch")
    assert out.get("error_code") == "HEVY_CONFLICT", out
    after = routine_repo.get_current("r-arch")
    assert (after.status, after.hevy_folder_id, after.version) == (before.status, before.hevy_folder_id, before.version)
    assert not any(f["title"] == "Archive" for f in hevy.folders), "no side effect before the rename lands"


def test_rearchiving_never_stacks_a_second_prefix():
    from mcp.hevy_routine_archive import archived_title

    once = archived_title("Foundation - Lower - 3 - 9", "lower", "2026-11-15")
    assert once == "[archived 2026-11-15] Foundation - Lower - 3 - 9"
    assert archived_title(once, "lower", "2026-11-16") == once
