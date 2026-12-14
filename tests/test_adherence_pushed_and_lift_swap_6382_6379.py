"""#6382 + #6379 — adherence grades a performed session only against a routine he was shown, and a same-purpose lift done
in place of a missing slot fills that slot.

#6382: the date fallback (`resolve_routine_for_workout`, no Hevy routine id on the workout) matched a draft that never
reached Hevy, and called a day `ambiguous` across three ARCHIVED routines. Only a pushed (hevy-linked), unarchived routine
is a candidate now; a day with none is `ad_hoc`.

#6379: three weeks running the routine served the pec deck (`butterfly_pec_deck`), he did another fly machine, and the
record read the slot `missing` AND the substitute `extra`. A same-purpose substitute (same catalog primary muscle, same
`classify_movement` class, exactly one each) is now linked to the slot. The pec deck itself is recorded through the
library's availability seed (his notes: still looking for one), so the engine stops serving it.

Fixtures are the RAW Hevy `/v1/workouts` item shape (`exercise_template_id`, `sets[]`) with synthetic loads; the
template ids are Hevy catalogue ids the committed movement catalog already holds.
"""

from __future__ import annotations

import json
import os

import pytest
from health import adherence_calc
from training import routine_repo
from training.routine_ir import ExerciseBlock, RoutineSpec, Set

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

PEC_DECK, CHEST_FLY_MACHINE, PECTORAL_FLY = "9DCE2D64", "78683336", "0daf2cff-c438-434c-85c0-c6498eca62ef"
INCLINE_DB, LAT_PULLDOWN, CHEST_FLY_DB = "07B38369", "6A6C31A5", "12017185"


def _ir(rid="r-1", *, status="active", hevy_id="h-1", movements=("incline_db_press", "butterfly_pec_deck", "lat_pulldown")):
    return RoutineSpec(
        routine_id=rid,
        target_date="2026-11-16",
        archetype="upper",
        status=status,
        hevy_routine_id=hevy_id,
        exercises=[ExerciseBlock(movement_key=m, sets=[Set(reps=10, weight_kg=20.0) for _ in range(3)]) for m in movements],
    )


def _ex(tid, n=3, rpe=7.5):
    return {
        "exercise_template_id": tid,
        "title": "",
        "notes": "",
        "sets": [{"type": "normal", "weight_kg": 20.0, "reps": 10, "rpe": rpe}] * n,
    }


def _workout(exercises, routine_id=""):
    return {"id": "w-synthetic", "routine_id": routine_id, "start_time": "2026-11-16T18:00:00Z", "exercises": exercises}


@pytest.fixture(autouse=True)
def _no_template_cache_read(monkeypatch):
    """The resolved template cache is S3-only (no committed copy); every id here is a catalog hint, so it is not needed."""
    from health import adherence_calc as _ac

    monkeypatch.setattr(_ac, "_load_template_cache", lambda: {})


# ── #6382: the date fallback matches only a routine he was shown ──────────────────────────────────────────────────


def _no_id_link(monkeypatch, candidates):
    """The day's routines in the wire fake, written through the real `put_versioned`: the filter under test is the repo's
    own (`list_by_date_range(pushed_only=True)`, #6382 box 2), not a stand-in for it."""
    from tests.hevy_identity_fakes import install_store

    install_store(monkeypatch)
    for c in candidates:
        routine_repo.put_versioned(c)


def test_a_draft_and_an_archived_routine_on_the_date_are_never_matched(monkeypatch):
    draft = _ir("r-draft", status="draft", hevy_id=None)
    archived = _ir("r-arch", status="archived", hevy_id="h-old")
    _no_id_link(monkeypatch, [draft, archived])
    adh = adherence_calc.derive_adherence(_workout([_ex(INCLINE_DB), _ex(LAT_PULLDOWN)]))
    assert adh["status"] == "ad_hoc" and adh["matched_routine_id"] is None
    assert "overall_pct" not in adh


def test_three_archived_routines_are_ad_hoc_not_ambiguous(monkeypatch):
    _no_id_link(monkeypatch, [_ir(f"r-{i}", status="archived", hevy_id=f"h-{i}") for i in range(3)])
    assert adherence_calc.derive_adherence(_workout([_ex(INCLINE_DB)]))["status"] == "ad_hoc"


def test_the_pushed_routine_beside_a_draft_is_the_single_match(monkeypatch):
    _no_id_link(monkeypatch, [_ir("r-draft", status="draft", hevy_id=None), _ir("r-live")])
    adh = adherence_calc.derive_adherence(_workout([_ex(INCLINE_DB)]))
    assert (adh["status"], adh["match_method"], adh["matched_routine_id"]) == ("matched", "date_single", "r-live")


def test_only_the_pushed_routine_matches_beside_a_draft_and_an_archived_on_the_same_date(monkeypatch):
    """All three on one Pacific day; the draft and the archived plan share the pushed one's movements, so an unfiltered
    list would read the day ambiguous (a three-way overlap tie). Only the routine he was shown is a candidate."""
    _no_id_link(
        monkeypatch,
        [_ir("r-draft", status="draft", hevy_id=None), _ir("r-arch", status="archived", hevy_id="h-old"), _ir("r-live")],
    )
    adh = adherence_calc.derive_adherence(_workout([_ex(INCLINE_DB), _ex(LAT_PULLDOWN)]))
    assert (adh["status"], adh["match_method"], adh["matched_routine_id"]) == ("matched", "date_single", "r-live")


def test_an_unverified_push_still_counts_as_shown(monkeypatch):
    _no_id_link(monkeypatch, [_ir("r-unv", status="unverified", hevy_id="h-unv")])
    assert adherence_calc.derive_adherence(_workout([_ex(INCLINE_DB)]))["matched_routine_id"] == "r-unv"


def test_the_hevy_routine_id_path_is_unchanged_for_an_archived_routine(monkeypatch):
    """A workout STARTED from a routine names it; that routine was shown, whatever its status today."""
    monkeypatch.setattr(routine_repo, "lookup_routine_id", lambda h: "r-arch" if h == "h-arch" else None)
    monkeypatch.setattr(routine_repo, "get_current", lambda rid: _ir("r-arch", status="archived", hevy_id="h-arch"))
    adh = adherence_calc.derive_adherence(_workout([_ex(INCLINE_DB)], routine_id="h-arch"))
    assert (adh["status"], adh["match_method"]) == ("matched", "hevy_routine_id")


# ── #6379: a same-purpose lift done in place of a slot fills the slot ─────────────────────────────────────────────


def test_three_weeks_of_pec_deck_swaps_each_fill_the_slot():
    """The three served pec-deck sessions, replayed: a chest-fly machine (week 1) and another fly machine (weeks 2, 3)
    performed in its place. Before #6379 each read `missing: [butterfly_pec_deck]` + the fly in `extra`."""
    for sub in (CHEST_FLY_MACHINE, PECTORAL_FLY, PECTORAL_FLY):
        adh = adherence_calc.calculate_adherence(_ir(), _workout([_ex(INCLINE_DB), _ex(sub), _ex(LAT_PULLDOWN)]))
        slot = next(m for m in adh["movements"] if m["movement_key"] == "butterfly_pec_deck")
        assert adh["missing"] == [] and adh["extra"] == [], sub
        assert slot["performed_sets"] == 3 and slot["substituted_by"]["template_id"] == sub
        assert slot["substituted_by"]["basis"] == {"primary_muscle": "chest", "movement_class": "accessory"}
        assert adh["sets_adherence"]["pct"] == 100.0 and adh["per_muscle"]["chest"] == 100.0
        assert [s["slot"] for s in adh["substitutions"]] == ["butterfly_pec_deck"]


def test_the_substitutes_logged_effort_is_graded_against_the_slots_ceiling():
    ir = _ir()
    ir.exercises[1].notes = "RPE 8 max"
    adh = adherence_calc.calculate_adherence(ir, _workout([_ex(INCLINE_DB), _ex(CHEST_FLY_MACHINE, rpe=9.5), _ex(LAT_PULLDOWN)]))
    slot = next(m for m in adh["movements"] if m["movement_key"] == "butterfly_pec_deck")
    assert slot["intensity"]["sets_graded"] == 3 and slot["intensity"]["sets_over_ceiling"] == 3


def test_two_missing_chest_accessories_and_one_fly_link_nothing():
    """Which slot it replaced is not knowable: no guess (ADR-104)."""
    ir = _ir(movements=("butterfly_pec_deck", "chest_fly_dumbbell", "lat_pulldown"))
    adh = adherence_calc.calculate_adherence(ir, _workout([_ex(CHEST_FLY_MACHINE), _ex(LAT_PULLDOWN)]))
    assert set(adh["missing"]) == {"butterfly_pec_deck", "chest_fly_dumbbell"} and adh["extra"] == [CHEST_FLY_MACHINE]
    assert adh["substitutions"] == []


def test_a_press_never_fills_a_fly_slot():
    """Same muscle, different class (an anchor press for an accessory fly): not the same purpose."""
    ir = _ir(movements=("butterfly_pec_deck", "lat_pulldown"))
    adh = adherence_calc.calculate_adherence(ir, _workout([_ex(INCLINE_DB), _ex(LAT_PULLDOWN)]))
    assert adh["missing"] == ["butterfly_pec_deck"] and adh["extra"] == [INCLINE_DB] and adh["substitutions"] == []


def test_a_different_muscle_never_fills_the_slot_negative_control():
    ir = _ir(movements=("butterfly_pec_deck", "incline_db_press"))
    adh = adherence_calc.calculate_adherence(ir, _workout([_ex(INCLINE_DB), _ex(LAT_PULLDOWN)]))
    assert adh["missing"] == ["butterfly_pec_deck"] and adh["extra"] == [LAT_PULLDOWN]


def test_a_pair_the_owner_split_is_never_linked():
    """#5773 (owner ruling 2026-11-11): the overhead cable triceps extension is its own movement; prescribed the neutral-arm
    one and done as the overhead one is one missing + one extra. The shipped registry's `split` map keeps the swap link off."""
    ir = RoutineSpec(
        routine_id="r",
        target_date="2026-11-16",
        archetype="arms",
        exercises=[ExerciseBlock(movement_key="tmpl:21310F5F", sets=[Set()] * 3)],
    )
    adh = adherence_calc.calculate_adherence(ir, _workout([_ex("B5EFBF9C")]))
    assert adh["missing"] == ["tmpl:21310F5F"] and adh["extra"] == ["B5EFBF9C"] and adh["substitutions"] == []


def test_the_pec_deck_is_not_served_at_home_gym():
    """His notes (11-09, 11-16): still looking for a pec deck. The library's availability seed records the pec deck as
    unconfirmed, so the selection engine refuses both movements that need it and serves a fallback."""
    from training import selection_engine as se

    with open(os.path.join(ROOT, "config", "exercise_library.json"), encoding="utf-8") as f:
        lib = json.load(f)
    row = lib["gym_inventory"]["items"]["pec_deck"]["home_gym"]
    assert row["state"] != "available" and row.get("owner_confirmable") is True
    for key in ("butterfly_pec_deck", "chest_fly_machine"):
        assert se.availability(lib["movements"][key], lib, None), key
    fallbacks = [f["movement_id"] for f in lib["movements"]["butterfly_pec_deck"]["fallbacks"]]
    assert fallbacks and all(se.availability(lib["movements"][m], lib, None) is None for m in fallbacks)
