"""tests/test_hevy_lookup_and_sibling_archive_6465_6476.py — a replayed commit never POSTs a second routine (#6465);
archiving a routine never leaves a sibling that makes the nightly pre-draft skip the date (#6476).

#6465. The commit's idempotency read (`find_routine_by_title`, #3115) stopped at 10 pages x 10 = 100 routines, and Hevy
lists routines FOLDER BY FOLDER, newest first within a folder: on 2026-11-30 the account held 101, the newest Lower
routine at row ~84, so within weeks a replayed Lower commit would miss its own routine and POST a duplicate. The orphan
probe after a 4xx read page 1 only. Now the walk reads every page the account reports, and a pending-push row written
before the POST lets a replay reconcile from it (by id when the POST's response arrived, by a strict title walk when it
was lost).

#6476. 2026-11-29: the archived 11-30 engine draft's floor sibling stayed `draft`, unmarked, and the 19:00 PT pre-draft
logged `skipped_owner_routine` for 11-30 — no fresh draft was built. Now `archive` archives the unpushed siblings of the
same date + archetype (naming any it leaves), and the pre-draft reads a leftover unmarked draft sibling of an archived
routine as stale. A genuine owner routine (draft_custom, or a committed one) still makes it skip.

Fixture = the wire: the real commit, create, lookup, pending-push, archive and pre-draft code, against the in-memory Hevy
(Hevy's response shapes; pageSize capped at 10; listed folder by folder) and the paged fake DynamoDB, whose resource
Table refuses a pre-serialized value (tests/hevy_identity_fakes). Ids and titles are synthetic.
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest
from training import hevy_write_client as wc, routine_identity, routine_repo
from training.routine_ir import RoutineSpec
from training.routine_variants import family_ids

from mcp import nightly_predraft as npd
from tests.hevy_identity_fakes import commit, install_commit_env, install_hevy, install_store, stored_ir, wire_exercises

UPPER, LOWER, TARGET_FOLDER = "f-upper", "f-lower", 900  # 900: the folder the first commit's `_ensure_folder` creates


@pytest.fixture
def env(monkeypatch):
    store = install_store(monkeypatch)
    hevy = install_hevy(monkeypatch)
    install_commit_env(monkeypatch)
    return store, hevy


def _account_of_105(hevy):
    """100 routines in two earlier folders + 4 older ones in the target folder: a routine POSTed into the target folder
    is the newest there, so Hevy lists it at row 101 of 105."""
    hevy.seed(60, UPPER)
    hevy.seed(40, LOWER)
    hevy.seed(4, TARGET_FOLDER)
    hevy.folder_order = [UPPER, LOWER, TARGET_FOLDER]


def _posts(hevy):
    return [c for c in hevy.calls if c == ("POST", "/v1/routines")]


def _list_reads(hevy):
    return [c for c in hevy.calls if c == ("GET", "/v1/routines")]


def _pending(store, routine_id):
    return store.store.get((routine_repo.ID_MAP_PK, f"{routine_repo.PENDING_PUSH_SK}{routine_id}"))


# ── #6465: the lookup sees every page ──────────────────────────────────────────────────────────────────────────────────
def test_a_routine_at_row_101_of_105_is_found_and_nothing_is_posted(monkeypatch):
    hevy = install_hevy(monkeypatch)
    _account_of_105(hevy)
    hevy.seed(1, TARGET_FOLDER, start=50)
    hevy.routines["seed-900-0050"].update(title="Foundation - Lower - 7 - 50", created_at="2026-11-30T00:00:00Z")  # newest in folder
    rows = [r["id"] for r in hevy.listing()]
    assert rows.index("seed-900-0050") == 100 and len(rows) == 105, "fixture: the target is row 101 of 105"

    resp = wc.create_routine({"routine": {"title": "Foundation - Lower - 7 - 50", "exercises": wire_exercises("AAAA0003")}})

    assert resp.get("linked_existing") is True and resp["routine"]["id"] == "seed-900-0050", resp
    assert _posts(hevy) == [], "a routine past the old 100-routine horizon was not seen, and a duplicate was POSTed"
    assert len(_list_reads(hevy)) == 11, "the walk reads every page the account reports (page_count 11), not one past it"


def test_the_walk_pages_without_the_write_throttle(monkeypatch):
    """Every page of the walk skips the 1 s write throttle (Hevy publishes no rate limit; a GET 429 is retried with backoff);
    the clock is still stamped, so the write after a walk keeps its interval."""
    hevy = install_hevy(monkeypatch)
    _account_of_105(hevy)
    monkeypatch.setattr(wc, "MIN_INTERVAL_SECONDS", 1.0)
    sleeps: list[float] = []
    clock = [1000.0]
    monkeypatch.setattr(wc, "time", SimpleNamespace(time=lambda: clock[0], sleep=lambda s: sleeps.append(s)))
    wc._reset_throttle_for_tests()
    assert wc.find_routine_by_title("nowhere") is None
    assert len(_list_reads(hevy)) == 11 and sleeps == [], sleeps
    wc._throttle()  # the next (write-path) request still waits its interval after the walk's last page
    assert sleeps[-1] == pytest.approx(1.0)


def test_a_listing_that_ignores_the_page_ends_the_walk_instead_of_looping(monkeypatch):
    """No fixed cap, so the walk's other stop is progress: a page that adds no unseen routine ends it."""
    pages = []

    def _same_page(page=1, page_size=10, throttle=True):
        pages.append(page)
        return {"routines": [{"id": f"r{i}", "title": f"other {i}"} for i in range(page_size)]}  # full, no page_count

    monkeypatch.setattr(wc, "list_routines", _same_page)
    assert wc.find_routine_by_title("nowhere") is None
    assert pages == [1, 2]


def test_an_orphan_after_a_4xx_is_found_beyond_page_1(monkeypatch):
    """Hevy's 4xx-but-created quirk, with the orphan at the head of a later folder (row 101): the probe walks every page."""
    hevy = install_hevy(monkeypatch)
    _account_of_105(hevy)
    hevy.fail_next_post = 400
    now = datetime.fromisoformat("2026-11-15T19:01:00+00:00").timestamp()  # the fake's first write is 19:00:01Z
    monkeypatch.setattr(wc, "time", SimpleNamespace(time=lambda: now, sleep=lambda s: None))
    monkeypatch.setattr(wc, "find_routine_by_title", lambda *a, **k: None)  # the pre-flight lookup is not this test

    with pytest.raises(wc.HevyOrphanCreated) as exc:
        wc.create_routine({"routine": {"title": "Orphan - 1", "folder_id": TARGET_FOLDER, "exercises": wire_exercises("AAAA0001")}})

    assert exc.value.hevy_routine_id == "hv-0001" and exc.value.status == 400
    assert [r["id"] for r in hevy.listing()].index("hv-0001") == 100, "fixture: the orphan sits at row 101"


# ── #6465: a replay reconciles from the pending-push row ───────────────────────────────────────────────────────────────
def test_a_replay_after_a_lost_response_reconciles_from_the_pending_row_and_posts_nothing(env):
    store, hevy = env
    _account_of_105(hevy)
    stored_ir("r-lower", "2026-11-30", archetype="lower", movements=("goblet_squat",))
    hevy.fail_next_post = "timeout"  # the POST lands; its response never arrives

    with pytest.raises(TimeoutError):
        commit("r-lower")
    landed = [rid for rid in hevy.routines if rid.startswith("hv-")]
    assert landed == ["hv-0001"] and [r["id"] for r in hevy.listing()].index("hv-0001") == 100
    row = _pending(store, "r-lower")
    assert row and "created_hevy_routine_id" not in row, "the pending row was written BEFORE the POST, and nothing came back"
    assert "routine_id" not in row and "hevy_routine_id" not in row, "never read as an id-map link by the map's readers"

    out = commit("r-lower")  # the replay

    assert out["status"] == "committed" and out["hevy_routine_id"] == "hv-0001", out
    assert len(_posts(hevy)) == 1 and len(hevy.routines) == 105, "a replay of a lost-response commit POSTed a duplicate"
    assert routine_repo.lookup_routine_id("hv-0001") == "r-lower"


def test_a_replay_after_the_commit_died_past_the_post_links_by_id_without_a_title_walk(env, monkeypatch):
    store, hevy = env
    _account_of_105(hevy)
    stored_ir("r-lower", "2026-11-30", archetype="lower", movements=("goblet_squat",))
    real_put = routine_repo.put_versioned

    def _dies_once(ir):
        monkeypatch.setattr(routine_repo, "put_versioned", real_put)
        raise RuntimeError("Lambda timed out after the POST")

    monkeypatch.setattr(routine_repo, "put_versioned", _dies_once)
    with pytest.raises(RuntimeError):
        commit("r-lower")
    assert _pending(store, "r-lower")["created_hevy_routine_id"] == "hv-0001"
    reads_before = len(_list_reads(hevy))

    out = commit("r-lower")

    assert out["status"] == "committed" and out["hevy_routine_id"] == "hv-0001", out
    assert len(_posts(hevy)) == 1, "a replay POSTed a second routine"
    assert len(_list_reads(hevy)) == reads_before, "the pending row names the routine: no title walk was needed"


def test_a_concurrent_push_of_the_same_routine_refuses_instead_of_posting(env, monkeypatch):
    store, hevy = env
    routine_repo.put_pending_push("r-x", {"title": "T", "started_at": "2026-11-30T01:00:00+00:00", "attempt_at": "A2"}, None)
    stale = {"title": "T", "started_at": "2026-11-30T01:00:00+00:00", "attempt_at": "A1"}  # read before the other commit's
    monkeypatch.setattr(routine_repo, "read_pending_push", lambda rid: dict(stale))

    with pytest.raises(wc.HevyRetryable, match="in flight"):
        routine_identity.create_once("r-x", {"routine": {"title": "T", "exercises": wire_exercises("AAAA0001")}})
    assert _posts(hevy) == []


def test_an_unlanded_replay_whose_lookup_cannot_finish_refuses_instead_of_posting(env, monkeypatch):
    store, hevy = env
    routine_repo.put_pending_push("r-x", {"title": "T", "started_at": "2026-11-30T01:00:00+00:00", "attempt_at": "A1"}, None)
    monkeypatch.setattr(wc, "list_routines", lambda *a, **k: (_ for _ in ()).throw(wc.HevyRetryable("Hevy 503 after retries")))

    with pytest.raises(wc.HevyRetryable, match="earlier push may have landed"):
        routine_identity.create_once("r-x", {"routine": {"title": "T", "exercises": wire_exercises("AAAA0001")}})
    assert _posts(hevy) == []


def test_control_an_unreadable_ledger_fails_open_and_the_push_still_happens_once(env, monkeypatch):
    _, hevy = env
    monkeypatch.setattr(routine_repo, "read_pending_push", lambda rid: (_ for _ in ()).throw(RuntimeError("throttled")))
    monkeypatch.setattr(routine_repo, "put_pending_push", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("throttled")))
    stored_ir("r-lower", "2026-11-30", archetype="lower", movements=("goblet_squat",))

    out = commit("r-lower")

    assert out["status"] == "committed" and len(_posts(hevy)) == 1, out


def test_control_a_title_link_to_another_routines_hevy_routine_is_still_refused(env, monkeypatch):
    """The pending row proves only what THIS routine minted: an older same-title routine of another platform routine is
    still judged by `confirm_link` (#6371) and refused, and is never recorded as this routine's push."""
    store, hevy = env
    from training import routine_title

    monkeypatch.setattr(routine_title, "count_pending_of_type", lambda *a, **k: 0)
    stored_ir("r-day1", "2026-11-15")
    stored_ir("r-day2", "2026-11-16", movements=("goblet_squat", "machine_row"))
    assert commit("r-day1")["status"] == "committed"
    second = commit("r-day2")
    assert second.get("error_code") == "HEVY_ROUTINE_TAKEN", second
    assert "created_hevy_routine_id" not in (_pending(store, "r-day2") or {})


# ── #6476: archive takes the siblings with it ──────────────────────────────────────────────────────────────────────────
DAY, ARCH = "2026-11-30", "lower"


def _family():
    from training.routine_generator import _new_routine_id

    return {v: _new_routine_id(DAY, ARCH, v) for v in ("ideal", "floor", "re_entry")}


def _generator_routine(variant, **kw):
    ids = _family()
    base = dict(
        target_date=DAY, archetype=ARCH, variant=variant, created_by="chat", inputs_snapshot={"calendar": {"session_role": "lower_volume"}}
    )
    base.update(kw)
    return stored_ir(
        ids[variant],
        DAY,
        archetype=ARCH,
        movements=("goblet_squat",),
        **{k: v for k, v in base.items() if k not in ("target_date", "archetype")},
    )


def _archive(routine_id):
    from mcp.hevy_routine_archive import action_archive

    return action_archive({"routine_id": routine_id}, lambda: (lambda mk: "AAAA0003"), lambda title: (None, "fixture"))


def test_archiving_the_ideal_archives_its_unpushed_siblings_and_names_a_pushed_one(env):
    _generator_routine("ideal")
    _generator_routine("floor")
    _generator_routine("re_entry", hevy_routine_id="hv-pushed", status="active")
    custom = stored_ir("r-custom", DAY, archetype=ARCH, source_action="draft_custom")
    ids = _family()
    assert set(ids.values()) <= family_ids(DAY, ARCH), "fixture: the ids are the generator's own recipe"

    out = _archive(ids["ideal"])

    assert out["status"] == "archived_local_only" and out["siblings_archived"] == [ids["floor"]], out
    assert routine_repo.get_current(ids["floor"]).status == "archived"
    assert [s["routine_id"] for s in out["siblings_left"]] == [ids["re_entry"]] and "on Hevy" in out["siblings_left"][0]["reason"]
    assert routine_repo.get_current(ids["re_entry"]).status == "active", "a pushed sibling is named, never renamed unasked"
    assert routine_repo.get_current(custom.routine_id).status == "draft", "a draft_custom routine is in no family"


def test_archiving_a_pushed_ideal_renames_it_and_archives_the_unpushed_floor(env):
    _, hevy = env
    ids = _family()
    _generator_routine("ideal")
    assert commit(ids["ideal"])["status"] == "committed"
    _generator_routine("floor")

    out = _archive(ids["ideal"])

    assert out["status"] == "archived" and out["siblings_archived"] == [ids["floor"]], out
    assert routine_repo.get_current(ids["floor"]).status == "archived"
    assert hevy.routines[routine_repo.get_current(ids["ideal"]).hevy_routine_id]["title"].startswith("[archived ")


# ── #6476: the pre-draft reads a leftover sibling as stale, and an owner routine as his ────────────────────────────────
def _run_predraft(monkeypatch):
    from training.routine_generator import _new_routine_id

    drafts: list[str] = []

    def _draft(target_date):
        drafts.append(target_date)
        out = {"status": "drafted"}
        for variant in ("ideal", "floor"):
            rid = _new_routine_id(target_date, ARCH, variant)
            routine_repo.draft_versioned(
                RoutineSpec(
                    routine_id=rid,
                    target_date=target_date,
                    archetype=ARCH,
                    variant=variant,
                    created_by="cron",
                    inputs_snapshot={"calendar": {"session_role": "lower_volume"}},
                )
            )
            out[f"{variant}_routine_id"] = rid
        return out

    def _stage_2(target_date, rid):
        ir = routine_repo.get_current(rid)
        rec = {"verdicts": [], "binding": {"routine_id": rid}, "model_ran": True, "veto": False}
        ir.inputs_snapshot = {**ir.inputs_snapshot, "critics": rec}
        ir.parent_version, ir.version = ir.version, ir.version + 1
        routine_repo.put_versioned(ir)
        return {"critics": {**rec, "routine_version": ir.version}}

    session = {"label": "lower_volume", "archetype": ARCH, "session_role": "lower_volume", "prescription": {"exposures": []}}
    monkeypatch.setattr(npd, "scheduled_session", lambda target: session)
    monkeypatch.setattr(npd, "_block_record", lambda target: [])
    monkeypatch.setattr(npd, "_switch", lambda target: {"source": "charter", "read": "default", "reason": "test", "shadow": {"due": False}})
    monkeypatch.setattr(npd, "_disruption", lambda target: {})
    monkeypatch.setattr(npd, "_draft", _draft)
    monkeypatch.setattr(npd, "_stage_2", _stage_2)
    monkeypatch.setattr(npd, "_commit_check", lambda *a, **k: {"committable_unchanged": True, "reasons": []})
    return npd.run(DAY), drafts


def test_the_predraft_drafts_when_only_a_stale_sibling_of_an_archived_routine_remains(env, monkeypatch):
    """The 2026-11-29 state: the ideal archived, its floor sibling still `draft`, unmarked, never pushed."""
    ids = _family()
    _generator_routine("ideal", status="archived")
    _generator_routine("floor")

    out, drafts = _run_predraft(monkeypatch)

    assert out["outcome"] == npd.DRAFTED, out
    assert drafts == [DAY] and [s["routine_id"] for s in out["stale_siblings"]] == [ids["floor"]]
    assert routine_repo.get_current(ids["floor"]).inputs_snapshot[npd.MARKER]["role"] == npd.SIBLING


def test_archive_then_predraft_drafts_the_date(env, monkeypatch):
    """The acceptance path end to end: archive the ideal of a pair, then run the pre-draft for that date."""
    ids = _family()
    _generator_routine("ideal")
    _generator_routine("floor")
    assert _archive(ids["ideal"])["siblings_archived"] == [ids["floor"]]

    out, drafts = _run_predraft(monkeypatch)

    assert out["outcome"] == npd.DRAFTED and drafts == [DAY], out


def test_control_a_genuine_owner_chat_routine_still_skips(env, monkeypatch):
    """draft_custom routines are never in a generator family — with an archived ideal beside it, his draft still skips."""
    _generator_routine("ideal", status="archived")
    stored_ir("r-custom", DAY, archetype=ARCH, source_action="draft_custom", inputs_snapshot={"authored": "custom"})

    out, drafts = _run_predraft(monkeypatch)

    assert out["outcome"] == npd.SKIPPED_OWNER_ROUTINE and drafts == [], out
    assert [r["routine_id"] for r in out["routines"]] == ["r-custom"]


def test_control_a_committed_sibling_of_an_archived_routine_still_skips(env, monkeypatch):
    """A committed (pushed) floor is his session, archived ideal or not."""
    ids = _family()
    _generator_routine("ideal", status="archived")
    _generator_routine("floor", status="active", hevy_routine_id="hv-floor")

    out, drafts = _run_predraft(monkeypatch)

    assert out["outcome"] == npd.SKIPPED_OWNER_ROUTINE and drafts == [], out
    assert [r["routine_id"] for r in out["routines"]] == [ids["floor"]]
