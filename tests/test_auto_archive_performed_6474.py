"""tests/test_auto_archive_performed_6474.py — a routine he performed is renamed out of his Hevy list (#6474 ux-9).

The 2026-11-30 Hevy review (ux-9): 44 platform routines sat live in his Hevy list, never archived; the review asked for an
auto-archive once the workout is ingested. Owner ruling 2026-12-12: build it.

THE RULE (`mcp.hevy_routine_archive.auto_archive_performed`, run by the nightly pre-draft, which also runs after each Hevy
ingest): a platform routine on Hevy whose Hevy id a workout ingested in the last `AUTO_ARCHIVE_LOOKBACK_DAYS` was
performed from is renamed `[archived <day>] <title>` through the SAME guarded, read-back-verified rename
`manage_hevy_routine archive` uses — title-only since the 2026-12-13 live run (`tests/test_title_only_archive_6474.py`). The record KEEPS its committed status — it is the plan he got, and the off-script
detector, the weekly grade and the cardio week all drop an `archived` record (`off_script.prescription_map`,
`panel_weekly_grade._committed`, `cardio_menu`): it is stamped `inputs_snapshot["archived_on_hevy"]` instead. An in-app
edit is never clobbered (kept by the title-only body; one made during the rename is refused, reported, nothing recorded). At most `AUTO_ARCHIVE_MAX_PER_RUN` renames a run.

Fixture = the wire: routines committed through the real commit path into the in-memory Hevy (Hevy's response shapes) and a
performed-workout row in the hevy partition with the field the ingest writes (`hevy_common`: `hevy_routine_id`).
Synthetic ids and titles only. The clock is pinned (`install_commit_env`).
"""

from __future__ import annotations

import pytest
from training import routine_repo

from tests.hevy_identity_fakes import commit, install_commit_env, install_hevy, install_store, stored_ir

TODAY = "2026-11-15"
RUN_AT = "2026-11-16T03:00:00Z"


@pytest.fixture
def env(monkeypatch):
    """The store, the in-memory Hevy, and the clock frozen at TODAY (`install_commit_env` pins `pacific_today`, #4848)."""
    store = install_store(monkeypatch)
    hevy = install_hevy(monkeypatch)
    install_commit_env(monkeypatch, today=TODAY)
    return store, hevy


def _performed(store, day: str, workout_id: str, hevy_routine_id: str) -> None:
    """The row the Hevy ingest writes for a workout performed from a routine (`hevy_common`, `hevy_routine_id`)."""
    store.put_item(
        Item={
            "pk": "USER#matthew#SOURCE#hevy",
            "sk": f"DATE#{day}#WORKOUT#{workout_id}",
            "date": day,
            "workout_uid": f"hevy:{workout_id}",
            "hevy_routine_id": hevy_routine_id,
        }
    )


def _run():
    from mcp import tools_hevy_routine as t
    from mcp.hevy_routine_archive import auto_archive_performed

    return auto_archive_performed(TODAY, RUN_AT, t._make_resolver)


def test_a_performed_routine_is_renamed_on_hevy_and_stays_the_plan_he_got(env):
    """Failing-first: on main there is no auto-archive (`auto_archive_performed` does not exist) — every performed routine
    stays live in his list. Mutation control: drop the performed-id match — the unperformed routine is renamed too."""
    store, hevy = env
    stored_ir("r-done", "2026-11-14", archetype="lower")
    stored_ir("r-next", "2026-11-15")
    done, nxt = commit("r-done")["hevy_routine_id"], commit("r-next")["hevy_routine_id"]
    shown_done, shown_next = hevy.routines[done]["title"], hevy.routines[nxt]["title"]
    before = routine_repo.get_current("r-done")
    _performed(store, "2026-11-14", "w-1", done)
    _performed(store, "2026-11-14", "w-adhoc", "")  # an ad-hoc log names no routine

    out = _run()

    assert [a["routine_id"] for a in out["archived"]] == ["r-done"], out
    assert hevy.routines[done]["title"] == f"[archived {TODAY}] {shown_done}"
    assert hevy.routines[nxt]["title"] == shown_next, "a routine nobody performed is left alone"
    after = routine_repo.get_current("r-done")
    assert after.status == before.status != "archived", "the record stays the committed plan"
    assert after.inputs_snapshot["archived_on_hevy"]["workout_date"] == "2026-11-14"
    assert after.version == before.version + 1

    # the plan he got is still read as the plan he got (each of these drops an `archived` record)
    from mcp import panel_weekly_grade

    assert routine_repo.is_pushed(after) and panel_weekly_grade._committed(after)


def test_a_second_run_writes_nothing(env):
    store, hevy = env
    stored_ir("r-done", "2026-11-14")
    done = commit("r-done")["hevy_routine_id"]
    _performed(store, "2026-11-14", "w-1", done)
    _run()
    puts = sum(1 for m, _ in hevy.calls if m == "PUT")
    out = _run()
    assert out["archived"] == [] and sum(1 for m, _ in hevy.calls if m == "PUT") == puts, out


def test_an_in_app_edit_is_never_clobbered(env):
    """He accepted Hevy's 'update routine' after the workout: the title-only rename (2026-12-13 fix) keeps his version and
    renames it. An edit made DURING the rename (between its read and its PUT) is refused, named and not recorded
    (`tests/test_title_only_archive_6474.py` holds both cases with his exercises byte for byte)."""
    store, hevy = env
    stored_ir("r-done", "2026-11-14")
    done = commit("r-done")["hevy_routine_id"]
    hevy.edit_in_app(done, exercises=[])
    _performed(store, "2026-11-14", "w-1", done)
    out = _run()
    assert [a["routine_id"] for a in out["archived"]] == ["r-done"] and hevy.routines[done]["exercises"] == [], out

    stored_ir("r-two", "2026-11-14")
    two = commit("r-two")["hevy_routine_id"]
    _performed(store, "2026-11-14", "w-2", two)
    hevy.edit_after_next_get[two] = {"exercises": []}
    before = routine_repo.get_current("r-two")

    out = _run()
    assert out["archived"] == [] and out["left"][0]["error_code"] == "HEVY_CONFLICT", out
    after = routine_repo.get_current("r-two")
    assert (after.version, after.title) == (before.version, before.title)
    assert not hevy.routines[two]["title"].startswith("[archived ")


def test_a_workout_older_than_the_lookback_is_not_a_backfill(env):
    """The 44 already on his list are not drained by this rule — a bulk rename is a backfill (dry run first, R4)."""
    from mcp import hevy_routine_archive as ha

    store, hevy = env
    stored_ir("r-old", "2026-10-20")
    old = commit("r-old")["hevy_routine_id"]
    _performed(store, "2026-10-20", "w-old", old)
    assert ha.AUTO_ARCHIVE_LOOKBACK_DAYS < 26
    out = _run()
    assert out["archived"] == [] and not hevy.routines[old]["title"].startswith("[archived ")


def test_at_most_the_cap_is_renamed_per_run(env, monkeypatch):
    from mcp import hevy_routine_archive as ha

    store, _ = env
    monkeypatch.setattr(ha, "AUTO_ARCHIVE_MAX_PER_RUN", 1)
    for i, day in enumerate(("2026-11-13", "2026-11-14")):
        stored_ir(f"r-{i}", day)
        _performed(store, day, f"w-{i}", commit(f"r-{i}")["hevy_routine_id"])
    out = _run()
    assert len(out["archived"]) == 1 and [x["reason"] for x in out["left"]] == ["per-run cap"], out


def test_the_hevy_ingest_entry_runs_it_and_the_predraft_stays_write_free(monkeypatch, caplog):
    """The one call site: the warmer's Hevy-ingest entry (`predraft_ingest.lambda_entry`, invoked by the poller after it writes
    a loaded session), after the pre-draft and whatever its outcome. `nightly_predraft.run` keeps #4084's no-write contract.
    Fail-soft: a raise is named on the result, never the entry's failure."""
    from mcp import hevy_routine_archive as ha, nightly_predraft as npd, predraft_ingest as pi

    calls = []
    monkeypatch.setattr("common.pacific_time.pacific_today", lambda: TODAY)  # #4848: the entry's day is a clock read
    monkeypatch.setattr(pi, "_gate_and_run", lambda ids, target: {"outcome": pi.NOT_CREDITED})
    monkeypatch.setattr(ha, "auto_archive_performed", lambda today, run_at, mr: calls.append(today) or {"archived": []})
    with caplog.at_level("INFO", logger="nightly_predraft"):
        out = pi.lambda_entry({"job": npd.JOB["name"], "trigger": npd.INGEST_TRIGGER, "workout_ids": ["w-1"]})
    assert out["statusCode"] == 200 and calls == [TODAY]
    assert any(r.getMessage().startswith(pi.AUTO_ARCHIVE_MARK + " ") for r in caplog.records), "its own log line"

    def boom(*a):
        raise RuntimeError("hevy down")

    monkeypatch.setattr(ha, "auto_archive_performed", boom)
    import json

    body = json.loads(pi.lambda_entry({"workout_ids": ["w-1"]})["body"])
    assert body["auto_archive"]["error"].startswith("RuntimeError") and body["outcome"] == pi.NOT_CREDITED

    import inspect

    assert "auto_archive_performed" not in inspect.getsource(npd)
