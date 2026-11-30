"""#6441 — the stall check pairs each session with the routine pushed to its Hevy id BEFORE that session started.

THE CASE. Hevy reuses one routine id across cycles: a June routine and, months later, a September one. The id map's
`HEVY#` row names only the LATEST routine committed to the id (#6381), so the stall check's own reverse lookup
(`lookup_routine_id` + `get_current`) read September's prescription for the June session. #6422 fixed that class for
adherence with `routine_repo.routine_for_hevy_id_at`; this pins the stall/readback path on the same resolver, and its
date fallback on the repo's `pushed_only` listing (#6382) — a draft or an archived routine is not a plan he was shown.

Fixture = the wire: the paged fake DynamoDB (`tests.hevy_identity_fakes`, which refuses a pre-serialized value on the
resource client), routines written through the real `put_versioned`, links through the real `upsert_id_map`, and the
raw `/v1/workouts` item shape. Ids, dates and loads are synthetic.
"""

from __future__ import annotations

import pytest
from training import routine_repo
from training.routine_ir import ExerciseBlock, RoutineSpec, Set

from tests.hevy_identity_fakes import install_store

HEVY_ID = "hv-reused"
JUNE_PUSH, SEPT_PUSH = "2026-06-18T01:54:46+00:00", "2026-09-08T23:38:40+00:00"
TID = "AAAA6441"
MOVEMENT = "incline_db_press"


@pytest.fixture
def store(monkeypatch):
    from training import hevy_template_cache

    monkeypatch.setattr(hevy_template_cache, "peek_template_id", lambda key: TID if key == MOVEMENT else None)
    return install_store(monkeypatch)


def _put(rid, target_date, *, hevy_id=HEVY_ID, pushed_at=None, status="active", load_kg=20.0):
    ir = RoutineSpec(
        routine_id=rid,
        target_date=target_date,
        archetype="upper",
        status=status,
        hevy_routine_id=hevy_id,
        hevy_pushed_at=pushed_at,
        exercises=[ExerciseBlock(movement_key=MOVEMENT, sets=[Set(reps=10, weight_kg=load_kg) for _ in range(3)])],
    )
    routine_repo.put_versioned(ir)
    if hevy_id and pushed_at:
        routine_repo.upsert_id_map(rid, hevy_id, pushed_at)
    return ir


def _workout(start_time, load_kg, routine_id=HEVY_ID):
    """One raw Hevy /v1/workouts item."""
    return {
        "id": f"w-{start_time[:10]}",
        "routine_id": routine_id,
        "start_time": start_time,
        "exercises": [
            {
                "exercise_template_id": TID,
                "title": "Incline Bench Press (Dumbbell)",
                "notes": "",
                "sets": [{"type": "normal", "weight_kg": load_kg, "reps": 10, "rpe": None} for _ in range(3)],
            }
        ],
    }


def _check(workouts_newest_first):
    from mcp import hevy_readback_report

    def get_workouts(page=1, page_size=10):
        return {"workouts": workouts_newest_first if page == 1 else []}

    return hevy_readback_report.stall_check({"template_id": TID, "sessions": 3}, get_workouts=get_workouts)


def _by_date(out):
    return {row["date"]: row for row in out["prescription_provenance"]}


# ── #6441: each session reads the routine pushed before it ─────────────────────────────────────────────────────────


def test_each_session_reads_the_prescription_pushed_before_it(store):
    _put("r-june", "2026-06-18", pushed_at=JUNE_PUSH, load_kg=20.0)
    _put("r-sept", "2026-09-09", pushed_at=SEPT_PUSH, load_kg=30.0)
    assert routine_repo.lookup_routine_id(HEVY_ID) == "r-sept", "precondition: the HEVY# row names the latest (#6381)"

    out = _check([_workout("2026-09-09T15:00:00Z", 30.0), _workout("2026-06-18T15:00:00Z", 20.0)])
    rows = _by_date(out)

    assert out["status"] == "ok" and out["sessions_examined"] == 2
    assert rows["2026-06-18"] == {"date": "2026-06-18", "prescription": "hevy_routine_id", "routine_id": "r-june", "match": "as_prescribed"}
    assert rows["2026-09-09"] == {"date": "2026-09-09", "prescription": "hevy_routine_id", "routine_id": "r-sept", "match": "as_prescribed"}


def test_the_date_fallback_reads_only_a_routine_he_was_shown(store):
    """No Hevy id on the workout: a draft and an archived routine beside the pushed one are never candidates, so the
    day resolves to the one pushed routine instead of reading as ambiguous."""
    _put("r-draft", "2026-11-19", hevy_id=None, status="draft")
    _put("r-arch", "2026-11-19", hevy_id="hv-arch", pushed_at="2026-11-18T20:00:00+00:00", status="archived")
    _put("r-live", "2026-11-19", hevy_id="hv-live", pushed_at="2026-11-18T21:00:00+00:00")

    row = _by_date(_check([_workout("2026-11-19T18:00:00Z", 20.0, routine_id="")]))["2026-11-19"]
    assert (row["prescription"], row["routine_id"], row["match"]) == ("date_single", "r-live", "as_prescribed")


# ── controls: unchanged behaviour ───────────────────────────────────────────────────────────────────────────────────


def test_control_a_single_routine_id_reads_as_before_and_nothing_more(store):
    _put("r-only", "2026-11-16", pushed_at="2026-11-16T01:00:00+00:00")
    before = len(store.queries)
    row = _by_date(_check([_workout("2026-11-16T18:00:00Z", 20.0)]))["2026-11-16"]
    assert (row["prescription"], row["routine_id"], row["match"]) == ("hevy_routine_id", "r-only", "as_prescribed")
    assert len(store.queries) == before, "the latest routine was pushed before the start: no id-map partition read"


def test_control_two_pushed_routines_on_one_day_stay_unresolved(store):
    """The readback deliberately does not guess between two shown plans (ADR-104): no prescription, never a pick."""
    _put("r-a", "2026-11-19", hevy_id="hv-a", pushed_at="2026-11-18T20:00:00+00:00")
    _put("r-b", "2026-11-19", hevy_id="hv-b", pushed_at="2026-11-18T21:00:00+00:00")
    row = _by_date(_check([_workout("2026-11-19T18:00:00Z", 20.0, routine_id="")]))["2026-11-19"]
    assert (row["prescription"], row["routine_id"], row["match"]) == ("ambiguous", None, "unreadable")
