"""tests/test_title_only_archive_6474.py — an archive renames the routine Hevy holds, and changes nothing but its title.

THE DEFECT (#6474, live run 2026-12-13). `auto_archive_performed` found 5 performed routines and refused all 5 with
HEVY_CONFLICT. The rename (`_rename_on_hevy`, shared with `manage_hevy_routine archive`) compiled the platform's IR into a
guarded full-body PUT, and every performed routine had been updated in the Hevy app since its push — Hevy prompts "update
routine" after a workout. The guard was right to refuse overwriting his version; the archive was wrong to send one.

THE RULE. An archive is a TITLE-ONLY change: read the live routine, PUT that body with only `title` changed (read-only
fields stripped, `hevy_compiler.title_only_update_body`), refuse if `updated_at` moved between the read and the PUT
(`hevy_write_client.update_title_only`), and read it back requiring that only the title changed (`verify_title_only`).
No IR compile on this path. The compile path's guard (commit/push) is unchanged.

Fixture = the wire: routines committed through the real commit path into the in-memory Hevy (`tests/hevy_identity_fakes.py`:
Hevy's response shapes, and a PUT that 400s on any key the spec does not declare for a PUT), a performed-workout row as the
ingest writes it. Synthetic ids, titles and loads only. The clock is pinned (`install_commit_env`, #4848).

Mutation controls (each run; see the PR):
  * compile instead of the live body          -> `test_a_routine_he_updated_in_the_app_is_renamed_and_keeps_his_version` reds
  * drop the title-only readback check        -> `test_a_put_that_changes_more_than_the_title_is_never_recorded` reds
  * drop the race guard (the re-read)         -> `test_an_edit_between_the_read_and_the_put_is_refused` reds

The readback's false negative (2026-12-13, second run: every rename landed, all 5 reported unverified, reason never logged):
  * compare read-only fields (index, title, rpe)    -> `test_a_rename_verifies_however_hevy_re_represents_the_routine` reds
  * drop the numeric tolerance (exact equality)     -> the same test reds (a load stored at 2 decimals)
  * drop None = missing                             -> the same test reds (missing set keys returned as null)
  * compare superset ids raw, not as grouping       -> the same test reds (ids renumbered)
  * skip `weight_kg`, or a 5 kg tolerance           -> `test_a_real_change_to_a_set_or_exercise_still_fails_the_readback` reds
  * drop `detail` from the `left` entry             -> the same test reds
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from training import routine_repo

from tests.hevy_identity_fakes import TEMPLATE_IDS, commit, install_commit_env, install_hevy, install_store, stored_ir

TODAY = "2026-11-15"
RUN_AT = "2026-11-16T03:00:00Z"
SPEC = Path(__file__).parent / "fixtures" / "hevy_openapi_5010" / "hevy_openapi_2026-10-18.json"

#: What he did in the app after the workout (synthetic): a swapped exercise, heavier sets, an extra set, his own note.
IN_APP = [
    {
        "exercise_template_id": TEMPLATE_IDS["db_bench_press_flat"],
        "superset_id": None,
        "rest_seconds": 120,
        "notes": "felt strong, add a set next time",
        "sets": [
            {"type": "warmup", "weight_kg": 10, "reps": 12},
            {"type": "normal", "weight_kg": 22.5, "reps": 8, "rep_range": {"start": 6, "end": 10}},
            {"type": "normal", "weight_kg": 22.5, "reps": 8},
            {"type": "normal", "weight_kg": 22.5, "reps": 7},
        ],
    },
    {
        "exercise_template_id": TEMPLATE_IDS["goblet_squat"],
        "superset_id": 1,
        "rest_seconds": 90,
        "notes": "",
        "sets": [{"type": "normal", "reps": 15}],
    },
]


@pytest.fixture
def env(monkeypatch):
    """The store, the in-memory Hevy, and the clock frozen at TODAY (`install_commit_env` pins `pacific_today`, #4848): the
    archive day in the new title is a clock read."""
    store = install_store(monkeypatch)
    hevy = install_hevy(monkeypatch)
    install_commit_env(monkeypatch, today=TODAY)
    return store, hevy


def _performed(store, day: str, workout_id: str, hevy_routine_id: str) -> None:
    store.put_item(
        Item={
            "pk": "USER#matthew#SOURCE#hevy",
            "sk": f"DATE#{day}#WORKOUT#{workout_id}",
            "date": day,
            "workout_uid": f"hevy:{workout_id}",
            "hevy_routine_id": hevy_routine_id,
        }
    )


def _auto():
    from mcp import tools_hevy_routine as t
    from mcp.hevy_routine_archive import auto_archive_performed

    return auto_archive_performed(TODAY, RUN_AT, t._make_resolver)


def _archive(routine_id):
    from mcp import tools_hevy_routine as t

    return t.tool_manage_hevy_routine({"action": "archive", "routine_id": routine_id})


def _all_but_title(rt: dict) -> dict:
    return {k: v for k, v in rt.items() if k not in ("title", "updated_at")}


def _performed_and_updated_in_app(store, hevy, rid="r-done", day="2026-11-14"):
    stored_ir(rid, day, archetype="upper")
    hid = commit(rid)["hevy_routine_id"]
    hevy.update_in_app(hid, IN_APP)
    _performed(store, day, f"w-{rid}", hid)
    return hid


def _puts(hevy) -> int:
    return sum(1 for m, _ in hevy.calls if m == "PUT")


def test_a_routine_he_updated_in_the_app_is_renamed_and_keeps_his_version(env):
    """Failing-first: on main this run returns `left: [HEVY_CONFLICT]` and nothing is renamed (the 2026-12-13 live result).
    Now it is renamed, its exercises and sets are byte-identical to his in-app version, and only the title changed."""
    store, hevy = env
    hid = _performed_and_updated_in_app(store, hevy)
    before_hevy = copy.deepcopy(hevy.routines[hid])
    before = routine_repo.get_current("r-done")

    out = _auto()

    assert [a["routine_id"] for a in out["archived"]] == ["r-done"] and out["left"] == [], out
    after_hevy = hevy.routines[hid]
    assert after_hevy["title"] == f"[archived {TODAY}] {before_hevy['title']}"
    assert json.dumps(after_hevy["exercises"], sort_keys=True) == json.dumps(before_hevy["exercises"], sort_keys=True)
    assert _all_but_title(after_hevy) == _all_but_title(before_hevy), "only the title changed"
    assert after_hevy["updated_at"] != before_hevy["updated_at"]
    after = routine_repo.get_current("r-done")
    assert after.status == before.status != "archived", "the record stays the committed plan"
    assert after.inputs_snapshot["archived_on_hevy"]["title"] == after_hevy["title"]
    assert after.version == before.version + 1
    assert [e.movement_key for e in after.exercises] == [e.movement_key for e in before.exercises], "the plan is not rewritten"


def test_the_manual_archive_is_the_same_title_only_rename(env):
    """`manage_hevy_routine archive` shares the rename: an in-app-updated routine archives, his version intact."""
    store, hevy = env
    hid = _performed_and_updated_in_app(store, hevy)
    before_hevy = copy.deepcopy(hevy.routines[hid])

    out = _archive("r-done")

    assert out["status"] == "archived", out
    assert hevy.routines[hid]["title"] == f"[archived {TODAY}] {before_hevy['title']}"
    assert _all_but_title(hevy.routines[hid]) == _all_but_title(before_hevy)
    assert routine_repo.get_current("r-done").status == "archived"


def test_an_edit_between_the_read_and_the_put_is_refused(env):
    """The race guard: he edits the routine while the rename is between its read and its PUT. The body was built from the
    read, so it no longer holds his edit — refused (HEVY_CONFLICT), no PUT, his edit intact, nothing recorded."""
    store, hevy = env
    hid = _performed_and_updated_in_app(store, hevy)
    before = routine_repo.get_current("r-done")
    hevy.edit_after_next_get[hid] = {"exercises": hevy._shape_exercises(IN_APP[:1])}
    puts = _puts(hevy)

    out = _auto()

    assert out["archived"] == [] and out["left"][0]["error_code"] == "HEVY_CONFLICT", out
    assert _puts(hevy) == puts, "no PUT after the guard refused"
    assert len(hevy.routines[hid]["exercises"]) == 1, "his mid-rename edit is what Hevy still holds"
    assert not hevy.routines[hid]["title"].startswith("[archived ")
    assert routine_repo.get_current("r-done").version == before.version


def test_a_put_that_changes_more_than_the_title_is_never_recorded(env, monkeypatch):
    """The title-only readback: a PUT acknowledged but that left the routine's exercises different (here Hevy drops a set)
    is HEVY_WRITE_UNVERIFIED, and nothing is recorded."""
    from training import hevy_write_client as wc

    store, hevy = env
    hid = _performed_and_updated_in_app(store, hevy)
    real = hevy.urlopen

    def lossy(req, timeout=30, max_attempts=None):
        resp = real(req, timeout=timeout, max_attempts=max_attempts)
        if req.get_method() == "PUT":
            hevy.routines[hid]["exercises"][0]["sets"].pop()
        return resp

    monkeypatch.setattr(wc, "urlopen_with_retry", lossy)
    before = routine_repo.get_current("r-done")

    out = _auto()

    assert out["archived"] == [] and out["left"][0]["error_code"] == "HEVY_WRITE_UNVERIFIED", out
    assert routine_repo.get_current("r-done").version == before.version


def test_an_already_archived_title_is_a_no_op(env):
    """Idempotency: a routine whose Hevy title already carries the prefix (a rename that landed unrecorded) is not PUT
    again — the record is stamped with the title Hevy shows."""
    store, hevy = env
    hid = _performed_and_updated_in_app(store, hevy)
    hevy.edit_in_app(hid, title=f"[archived 2026-11-14] {hevy.routines[hid]['title']}")
    shown = hevy.routines[hid]["title"]
    puts = _puts(hevy)

    out = _auto()

    assert [a["routine_id"] for a in out["archived"]] == ["r-done"], out
    assert _puts(hevy) == puts and hevy.routines[hid]["title"] == shown
    assert routine_repo.get_current("r-done").inputs_snapshot["archived_on_hevy"]["title"] == shown


def test_the_compile_path_guard_still_refuses_after_a_title_only_rename(env):
    """The commit/push guard is untouched, and the rename does not disarm it: after a title-only rename of his in-app
    version, a compiled push of that routine still refuses to overwrite it (the record's `hevy_updated_at` did not
    advance over an edit that is not ours)."""
    store, hevy = env
    hid = _performed_and_updated_in_app(store, hevy)
    assert _archive("r-done")["status"] == "archived"
    ir = routine_repo.get_current("r-done")
    ir.status, ir.parent_version, ir.version = "committed", ir.version, ir.version + 1  # as if re-pushed by hand
    routine_repo.put_versioned(ir)
    held = copy.deepcopy(hevy.routines[hid]["exercises"])

    out = commit("r-done")

    assert out.get("error_code") == "HEVY_CONFLICT", out
    assert hevy.routines[hid]["exercises"] == held


def test_the_title_only_body_carries_only_what_the_spec_declares_for_a_put():
    """Every key of the body is a declared PutRoutinesRequest* property; every read-only key of a Hevy routine read is
    stripped; folder_id is omitted (create-only on the wire the platform sends); values are carried untouched."""
    from training.hevy_compiler import title_only_update_body

    spec = json.loads(SPEC.read_text())["components"]["schemas"]
    props = {n: set(spec[n]["properties"]) for n in ("PutRoutinesRequestExercise", "PutRoutinesRequestSet")}
    live = {
        "id": "hv-0001",
        "title": "Foundation - Upper - 1 - 1",
        "folder_id": 42,
        "created_at": "2026-11-14T01:00:00Z",
        "updated_at": "2026-11-14T20:00:00Z",
        "exercises": [
            {
                "index": 0,
                "title": "Bench Press (Dumbbell)",
                "notes": "n",
                "exercise_template_id": "AAAA0001",
                "superset_id": None,
                "rest_seconds": 90,
                "sets": [{"index": 0, "type": "normal", "weight_kg": 20, "reps": 10, "rpe": None, "rep_range": {"start": 8, "end": 12}}],
            }
        ],
    }
    snapshot = copy.deepcopy(live)
    body = title_only_update_body(live, "[archived 2026-11-15] Foundation - Upper - 1 - 1")
    assert live == snapshot, "the live read is never mutated"
    assert set(body) == {"routine"} and set(body["routine"]) == {"title", "exercises"}
    ex = body["routine"]["exercises"][0]
    assert set(ex) <= props["PutRoutinesRequestExercise"] and set(ex["sets"][0]) <= props["PutRoutinesRequestSet"]
    assert ex == {
        "exercise_template_id": "AAAA0001",
        "superset_id": None,
        "rest_seconds": 90,
        "notes": "n",
        "sets": [{"type": "normal", "weight_kg": 20, "reps": 10, "rep_range": {"start": 8, "end": 12}}],
    }
    from training.hevy_compiler import PUT_EXERCISE_FIELDS, PUT_SET_FIELDS

    assert set(PUT_EXERCISE_FIELDS) == props["PutRoutinesRequestExercise"] and set(PUT_SET_FIELDS) == props["PutRoutinesRequestSet"]


# ── #6474 (live run 2026-12-13, second half): the readback called 5 landed renames unverified ────────────────────────────
# All 5 performed routines returned HEVY_WRITE_UNVERIFIED; a re-run 2 minutes later found every one already prefixed. The
# renames landed; `verify_title_only` compared EVERY read field, read-only ones included, byte for byte, and its reason was
# never logged. Now it compares the PUT-able fields, normalised, and names what differs (never a value) in the result and log.

#: The routine as the app leaves it after "update routine" (synthetic): the read-only `rpe` filled, `index` with gaps (a set
#: deleted in the app), the template's catalogue title, a lb-entered load as its long kg float, set keys simply absent, a
#: re-spaced note, a superset id the store may renumber.
LB_LOAD_KG = 22.6796185


def _in_app_read_shape(hevy, hid: str) -> None:
    rt = hevy.routines[hid]
    ex0, ex1 = rt["exercises"][0], rt["exercises"][1]
    ex0["index"], ex1["index"] = 0, 2
    ex0["title"], ex1["title"] = "Bench Press (Dumbbell)", "Goblet Squat"
    ex0["notes"] = "felt strong,  add a set next time "
    ex1["superset_id"] = 3
    for j, st in enumerate(ex0["sets"]):
        st["index"] = j * 2
        st["rpe"] = 8
        if st.get("weight_kg") == 22.5:
            st["weight_kg"] = LB_LOAD_KG
    ex1["sets"][0].pop("weight_kg", None)


def _renamed_under(hevy, store, kinds: set[str]) -> dict:
    hid = _performed_and_updated_in_app(store, hevy)
    _in_app_read_shape(hevy, hid)
    hevy.put_rewrites = set(kinds)
    return {"hid": hid, "out": _auto()}


def test_a_rename_verifies_however_hevy_re_represents_the_routine(monkeypatch):
    """Each plausible re-representation a real Hevy store makes on a PUT (`HEVY_PUT_REWRITES`: ints become floats, a load
    rounded to 2 decimals, missing becomes null, `rpe` returned null or dropped, superset ids renumbered, a note re-spaced, an
    empty rep range as an all-null object, the exercise title re-derived, `index` regenerated, `created_at` re-formatted) —
    alone and all at once — is a verified rename: archived, and the readback names what it tolerated or did not compare."""
    from tests.hevy_identity_fakes import HEVY_PUT_REWRITES

    offenders = []
    for kinds in [set()] + [{k} for k in sorted(HEVY_PUT_REWRITES)] + [set(HEVY_PUT_REWRITES)]:
        with monkeypatch.context() as m:
            store, hevy = install_store(m), install_hevy(m)
            install_commit_env(m, today=TODAY)
            got = _renamed_under(hevy, store, kinds)
            out = got["out"]
            if [a["routine_id"] for a in out["archived"]] != ["r-done"] or out["left"]:
                offenders.append((sorted(kinds), out["left"]))
            elif not hevy.routines[got["hid"]]["title"].startswith(f"[archived {TODAY}] "):
                offenders.append((sorted(kinds), "title not renamed"))
    assert offenders == [], offenders


def test_the_verified_readback_names_what_hevy_rewrote_never_a_value(env):
    """The evidence the 2026-12-13 run lacked: a verified rename's `archived` entry carries the fields Hevy rewrote, by name
    (read-only ones under `unchecked`, normalised-equal ones under `tolerated`), with no load or rep value anywhere."""
    store, hevy = env
    out = _renamed_under(hevy, store, {"floats", "round_2dp", "rpe_null", "template_titles"})["out"]
    rb = out["archived"][0]["readback"]
    assert any(n.startswith("exercises[*].sets[*].weight_kg") for n in rb["tolerated"]), rb
    assert any(n.startswith("exercises[*].sets[*].rpe") for n in rb["unchecked"]), rb
    assert any(n.startswith("exercises[*].title") for n in rb["unchecked"]), rb
    text = json.dumps(rb)
    assert str(LB_LOAD_KG) not in text and "22.68" not in text and "22.5" not in text


#: Real changes to the routine — each must fail the readback, with every rewrite also on (tolerance never masks an edit).
REAL_CHANGES = {
    "weight": lambda rt: rt["exercises"][0]["sets"][1].update(weight_kg=rt["exercises"][0]["sets"][1]["weight_kg"] + 2.5),
    "reps": lambda rt: rt["exercises"][0]["sets"][2].update(reps=rt["exercises"][0]["sets"][2]["reps"] - 1),
    "set_type": lambda rt: rt["exercises"][0]["sets"][0].update(type="normal"),
    "rest": lambda rt: rt["exercises"][0].update(rest_seconds=45),
    "note": lambda rt: rt["exercises"][0].update(notes="a different note"),
    "template": lambda rt: rt["exercises"][0].update(exercise_template_id="AAAA0009"),
    "rep_range": lambda rt: rt["exercises"][0]["sets"][1].update(rep_range={"start": 6, "end": 12}),
    "superset_regrouped": lambda rt: rt["exercises"][0].update(superset_id=rt["exercises"][1]["superset_id"]),
    "set_added": lambda rt: rt["exercises"][1]["sets"].append({"index": 9, "type": "normal", "reps": 5}),
}


def test_a_real_change_to_a_set_or_exercise_still_fails_the_readback(monkeypatch, caplog):
    """Every real change Hevy could hold after the PUT (a load, reps, set type, rest, note, template, rep range, superset
    grouping, set count) is HEVY_WRITE_UNVERIFIED with nothing recorded — and the `left` entry's `detail` and the log name
    the field, never its value."""
    import logging

    from training import hevy_write_client as wc

    from tests.hevy_identity_fakes import HEVY_PUT_REWRITES

    offenders = []
    for name, change in REAL_CHANGES.items():
        with monkeypatch.context() as m:
            store, hevy = install_store(m), install_hevy(m)
            install_commit_env(m, today=TODAY)
            hid = _performed_and_updated_in_app(store, hevy)
            _in_app_read_shape(hevy, hid)
            hevy.put_rewrites = set(HEVY_PUT_REWRITES)
            real = hevy.urlopen

            def changing(req, timeout=30, max_attempts=None, _real=real, _hevy=hevy, _hid=hid, _change=change):
                resp = _real(req, timeout=timeout, max_attempts=max_attempts)
                if req.get_method() == "PUT":
                    _change(_hevy.routines[_hid])
                return resp

            m.setattr(wc, "urlopen_with_retry", changing)
            before = routine_repo.get_current("r-done")
            caplog.clear()
            with caplog.at_level(logging.WARNING, logger="hevy_write_client"):
                out = _auto()
            left = out["left"][0] if out["left"] else {}
            detail = str(left.get("detail") or "")
            if out["archived"] or left.get("error_code") != "HEVY_WRITE_UNVERIFIED" or "not a title-only change" not in detail:
                offenders.append((name, out))
            elif routine_repo.get_current("r-done").version != before.version:
                offenders.append((name, "recorded"))
            elif any(v in detail + caplog.text for v in (str(LB_LOAD_KG), "22.68", "25.1", "a different note", "AAAA0009")):
                offenders.append((name, "a value reached the detail or the log", detail))
            elif "title-only readback" not in caplog.text:
                offenders.append((name, "not logged"))
    assert offenders == [], offenders


def test_the_manual_archive_names_the_failing_comparison(env, monkeypatch):
    """`manage_hevy_routine archive` carries the same reason: its error text and `detail` name the differing field."""
    from training import hevy_write_client as wc

    store, hevy = env
    hid = _performed_and_updated_in_app(store, hevy)
    real = hevy.urlopen

    def heavier(req, timeout=30, max_attempts=None):
        resp = real(req, timeout=timeout, max_attempts=max_attempts)
        if req.get_method() == "PUT":
            hevy.routines[hid]["exercises"][0]["sets"][1]["weight_kg"] = 30
        return resp

    monkeypatch.setattr(wc, "urlopen_with_retry", heavier)

    out = _archive("r-done")

    assert out["error_code"] == "HEVY_WRITE_UNVERIFIED", out
    assert "exercises[*].sets[*].weight_kg" in out["error"] and "exercises[*].sets[*].weight_kg" in out["detail"], out
    assert "30" not in out["detail"]
    assert routine_repo.get_current("r-done").status != "archived"


def test_a_title_hevy_did_not_apply_is_named_without_the_title():
    """`title not applied` says WHICH title Hevy shows (the read one, or another), not the title text."""
    from training import hevy_write_client as wc

    live = {"id": "hv-1", "title": "Upper A", "updated_at": "t0", "exercises": []}
    for shown, which in (("Upper A", "the title it was read with"), ("Something else", "a different title")):
        wc_get = {"routine": {**live, "title": shown, "updated_at": "t1"}}
        orig = wc.get_routine
        wc.get_routine = lambda rid, _p=wc_get: _p
        try:
            check = wc.verify_title_only("hv-1", live, "[archived 2026-11-15] Upper A")
        finally:
            wc.get_routine = orig
        assert not check["verified"] and which in check["reason"] and shown not in check["reason"], check


def test_updated_at_is_required_only_when_the_title_proves_nothing():
    """The title is the write's proof when the read did not carry it, so an unmoved `updated_at` does not fail a rename; when
    the read already carried that title, an unmoved `updated_at` is no write shown."""
    from training import hevy_write_client as wc

    live = {"id": "hv-1", "title": "Upper A", "updated_at": "t0", "exercises": []}
    orig = wc.get_routine
    try:
        wc.get_routine = lambda rid: {"routine": {**live, "title": "[archived 2026-11-15] Upper A"}}
        assert wc.verify_title_only("hv-1", live, "[archived 2026-11-15] Upper A")["verified"]
        wc.get_routine = lambda rid: {"routine": dict(live)}
        check = wc.verify_title_only("hv-1", live, "Upper A")
        assert not check["verified"] and "updated_at did not move" in check["reason"], check
    finally:
        wc.get_routine = orig
