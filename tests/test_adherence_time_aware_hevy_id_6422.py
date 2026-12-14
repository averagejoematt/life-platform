"""#6422 — a workout grades against the routine committed to its Hevy routine id most recently BEFORE the workout started.

THE CASE. Hevy reused one routine id for a June routine and, months later, a September one. After #6381 the `HEVY#` id-map
row names the LATEST routine committed to that id, so the June workout would have graded against the September routine.
The `PLATFORM#` rows keep every routine ever committed to the id, and each routine carries its own push time
(`hevy_pushed_at`, the same instant the commit hands `upsert_id_map` as `committed_at`); the resolver reads them only
when the latest routine was pushed after the workout began.

Also #6382's remaining box: `routine_repo.list_by_date_range` honours an opt-in `pushed_only` filter (a routine he was
shown — on Hevy, not archived), and every caller that does not ask for it reads exactly what it read before.

Fixture = the wire: the paged fake DynamoDB (`tests.hevy_identity_fakes`), routines written through the real
`put_versioned`, links through the real `upsert_id_map`. Ids, dates and loads are synthetic.
"""

from __future__ import annotations

import pytest
from health import adherence_calc
from training import routine_repo
from training.routine_ir import ExerciseBlock, RoutineSpec, Set

from tests.hevy_identity_fakes import install_store

HEVY_ID = "hv-reused"
JUNE_PUSH, SEPT_PUSH = "2026-06-18T01:54:46+00:00", "2026-09-08T23:38:40+00:00"
INCLINE_DB, LAT_PULLDOWN = "07B38369", "6A6C31A5"


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setattr(adherence_calc, "_load_template_cache", lambda: {})
    return install_store(monkeypatch)


def _put(rid, target_date, *, hevy_id=HEVY_ID, pushed_at=None, status="active", movements=("incline_db_press",)):
    ir = RoutineSpec(
        routine_id=rid,
        target_date=target_date,
        archetype="upper",
        status=status,
        hevy_routine_id=hevy_id,
        hevy_pushed_at=pushed_at,
        exercises=[ExerciseBlock(movement_key=m, sets=[Set(reps=10, weight_kg=20.0) for _ in range(3)]) for m in movements],
    )
    routine_repo.put_versioned(ir)
    if hevy_id and pushed_at:
        routine_repo.upsert_id_map(rid, hevy_id, pushed_at)
    return ir


def _workout(start_time, routine_id=HEVY_ID, tids=(INCLINE_DB,)):
    return {
        "id": f"w-{start_time[:10]}",
        "routine_id": routine_id,
        "start_time": start_time,
        "exercises": [
            {"exercise_template_id": t, "title": "", "notes": "", "sets": [{"type": "normal", "weight_kg": 20.0, "reps": 10}]} for t in tids
        ],
    }


def _two_routines_on_one_hevy_id():
    _put("r-june", "2026-06-18", pushed_at=JUNE_PUSH)
    _put("r-sept", "2026-09-09", pushed_at=SEPT_PUSH, movements=("lat_pulldown",))
    assert routine_repo.lookup_routine_id(HEVY_ID) == "r-sept", "precondition: the HEVY# row names the latest (#6381)"


# ── #6422: each workout grades against the routine pushed before it ────────────────────────────────────────────────


def test_each_workout_grades_against_the_routine_pushed_before_it(store):
    _two_routines_on_one_hevy_id()
    june = adherence_calc.derive_adherence(_workout("2026-06-18T15:00:00Z"))
    sept = adherence_calc.derive_adherence(_workout("2026-09-09T15:00:00Z", tids=(LAT_PULLDOWN,)))

    assert (june["matched_routine_id"], june["match_method"], june["routine_target_date"]) == ("r-june", "hevy_routine_id", "2026-06-18")
    assert june["overall_pct"] == pytest.approx(sept["overall_pct"]) and june["missing"] == [] and june["extra"] == []
    assert (sept["matched_routine_id"], sept["match_method"]) == ("r-sept", "hevy_routine_id")


def test_the_resolver_names_the_latest_push_at_or_before_the_start(store):
    _two_routines_on_one_hevy_id()
    _put("r-nov", "2026-11-03", pushed_at="2026-11-02T20:00:00+00:00")
    at = routine_repo.routine_for_hevy_id_at
    assert at(HEVY_ID, "2026-07-01T12:00:00Z").routine_id == "r-june"
    assert at(HEVY_ID, "2026-10-01T12:00:00+00:00").routine_id == "r-sept"
    assert at(HEVY_ID, SEPT_PUSH).routine_id == "r-sept", "a start AT the push instant is after it"
    assert at(HEVY_ID, "2026-11-03T15:00:00Z").routine_id == "r-nov"
    assert sorted(routine_repo.hevy_links(HEVY_ID)) == ["r-june", "r-nov", "r-sept"]


def test_a_superseded_routine_is_never_the_earlier_answer(store):
    """#6371's shape: a superseded routine linked to another routine's Hevy id and wrote nothing, so it never held that
    content — even when it is the only other link pushed before the workout."""
    _put("r-superseded", "2026-11-15", pushed_at="2026-11-15T19:41:44+00:00", status="superseded")
    _put("r-owner", "2026-11-16", pushed_at="2026-11-16T20:00:00+00:00")
    ir = routine_repo.routine_for_hevy_id_at(HEVY_ID, "2026-11-16T15:00:00Z")
    assert ir.routine_id == "r-owner", "no shown routine was pushed before the start: the latest link, as before #6422"


# ── controls: a single-routine Hevy id is unchanged ─────────────────────────────────────────────────────────────────


def test_control_a_single_routine_id_grades_as_before_and_reads_nothing_more(store):
    _put("r-only", "2026-11-16", pushed_at="2026-11-16T01:00:00+00:00")
    before = len(store.queries)
    adh = adherence_calc.derive_adherence(_workout("2026-11-16T18:00:00Z"))
    assert (adh["matched_routine_id"], adh["match_method"]) == ("r-only", "hevy_routine_id")
    assert len(store.queries) == before, "the latest routine was pushed before the start: no id-map partition read"


def test_control_a_routine_repushed_after_the_workout_still_resolves_to_itself(store):
    """A re-commit moves the push time forward; the workout started from the earlier push still names this routine."""
    _put("r-only", "2026-11-16", pushed_at="2026-11-17T09:00:00+00:00")
    adh = adherence_calc.derive_adherence(_workout("2026-11-16T18:00:00Z"))
    assert (adh["matched_routine_id"], adh["match_method"]) == ("r-only", "hevy_routine_id")


def test_control_an_unknown_hevy_id_and_a_missing_start_are_unchanged(store):
    _two_routines_on_one_hevy_id()
    assert routine_repo.routine_for_hevy_id_at("hv-never-linked", "2026-06-18T15:00:00Z") is None
    assert routine_repo.routine_for_hevy_id_at(HEVY_ID, None).routine_id == "r-sept"
    assert routine_repo.routine_for_hevy_id_at(HEVY_ID, "not-a-time").routine_id == "r-sept"


# ── #6382 remaining box: list_by_date_range honours an opt-in status filter ────────────────────────────────────────


def _day_with_a_draft_an_archived_and_a_pushed_routine():
    _put("r-draft", "2026-11-19", hevy_id=None, status="draft")
    _put("r-arch", "2026-11-19", hevy_id="hv-arch", pushed_at="2026-11-18T20:00:00+00:00", status="archived")
    _put("r-live", "2026-11-19", hevy_id="hv-live", pushed_at="2026-11-18T21:00:00+00:00")


def test_list_by_date_range_pushed_only_keeps_only_a_routine_he_was_shown(store):
    _day_with_a_draft_an_archived_and_a_pushed_routine()
    assert [ir.routine_id for ir in routine_repo.list_by_date_range("2026-11-19", "2026-11-19", pushed_only=True)] == ["r-live"]


def test_control_list_by_date_range_without_the_filter_returns_every_status(store):
    _day_with_a_draft_an_archived_and_a_pushed_routine()
    got = sorted(ir.routine_id for ir in routine_repo.list_by_date_range("2026-11-19", "2026-11-19"))
    assert got == ["r-arch", "r-draft", "r-live"], "callers that do not opt in read what they read before"


def test_pushed_only_filters_before_the_limit_cut(store):
    """A draft early in date order cannot use up the page: the filter runs before `limit`, as #6388 made list_for_tool's."""
    _put("r-a-draft", "2026-11-19", hevy_id=None, status="draft")
    _put("r-b-draft", "2026-11-19", hevy_id=None, status="draft")
    _put("r-c-live", "2026-11-19", hevy_id="hv-c", pushed_at="2026-11-18T21:00:00+00:00")
    assert [ir.routine_id for ir in routine_repo.list_by_date_range("2026-11-19", "2026-11-19", limit=1, pushed_only=True)] == ["r-c-live"]


def test_the_adherence_date_fallback_reads_through_the_repo_filter(store):
    """The matcher asks the repo for pushed routines; a draft and an archived routine beside it are never candidates."""
    _day_with_a_draft_an_archived_and_a_pushed_routine()
    adh = adherence_calc.derive_adherence(_workout("2026-11-19T18:00:00Z", routine_id=""))
    assert (adh["status"], adh["match_method"], adh["matched_routine_id"]) == ("matched", "date_single", "r-live")


# ── the regrade backfill: the #6422 step is switchable and attributed ──────────────────────────────────────────────


def _regrade_script():
    import importlib.util
    import pathlib

    path = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "backfill_adherence_regrade_2026_11.py"
    spec = importlib.util.spec_from_file_location("backfill_adherence_regrade_2026_11", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_backfill_regrades_the_june_workout_against_the_june_routine_and_names_the_step(store):
    _two_routines_on_one_hevy_id()
    script = _regrade_script()
    with script.memoized_reads():
        grades = script.regrade(_workout("2026-06-18T15:00:00Z"))
        sept = script.regrade(_workout("2026-09-09T15:00:00Z", tids=(LAT_PULLDOWN,)))
    # v0..#6384 read the latest link; #6422 and every later step (#5796, #6477) the June routine
    assert [g["matched_routine_id"] for g in grades] == ["r-sept"] * 4 + ["r-june"] * (
        len(grades) - 4
    ), "steps v0..#6384 read the latest link"
    assert "#6422" in script.attribute([script.summary(g) for g in grades])
    assert {g["matched_routine_id"] for g in sept} == {"r-sept"}, "the September workout keeps its routine at every step"
    assert routine_repo.routine_for_hevy_id_at.__name__ == "routine_for_hevy_id_at", "the step switch is restored"


def test_the_backfill_v0_step_lists_every_status_and_the_merged_step_only_pushed(store):
    _day_with_a_draft_an_archived_and_a_pushed_routine()
    script = _regrade_script()
    with script.memoized_reads():
        grades = script.regrade(_workout("2026-11-19T18:00:00Z", routine_id=""))
    assert grades[0]["status"] == "ambiguous" and set(grades[0]["candidate_routine_ids"]) == {"r-arch", "r-draft", "r-live"}
    assert (grades[-1]["status"], grades[-1]["matched_routine_id"]) == ("matched", "r-live")
