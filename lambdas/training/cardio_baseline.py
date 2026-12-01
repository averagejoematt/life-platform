"""training/cardio_baseline.py — the fixed-workload treadmill test served as a cardio block every 2–3 weeks (#6477).

Owner ruling 5 (2026-11-30, epic #6014): "A fixed-workload 20-min treadmill test every 2–3 weeks builds the baseline."
The test already exists in the six-weekly fitness battery (`calibration.fitness_tests.tests.treadmill_20min_fixed`,
#5798: 20 minutes at one fixed speed and incline, mean heart rate over minutes 10 to 20). This module serves it between
batteries, on the cadence the charter carries (`treadmill_20min_fixed.serve_every_days`: `[due, overdue]`), and reads the
series the heart-rate bands personalise from (`training.cardio_effort.hr_reference`).

  * DUE — the last performed test (a battery's, or one served here) is at least `due` days before the draft day, or none
    is on record. It is served only in the place of an EASY treadmill block the menu placed (never a conditioning slot,
    never a block an author named, never a yellow/red recovery day — the placement already keeps those easy-or-not); the
    block becomes the test: its minutes, its protocol note (`fitness_tests.test_note`) and its `fitness_test:` tag, so
    the menu's note composer, the conditioning offers and the week's count all skip it as they skip a battery test.
  * THE SERIES — each performed test's minutes-10-to-20 mean is the stored cardio-HR join's `final_window`
    (`cardio_hr.final_window`, kept on the Hevy row and re-derived by the hourly rejoin). A test with no joined window is
    in the series as `invalid`, never as a value. Nothing new is written: the series is read from the rows.

Pure (no I/O): the sessions are the cardio index's (`exercise_history.load_history_indexes`).
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

TEST_ID = "treadmill_20min_fixed"
ISSUE = "#6477"


def spec() -> dict[str, Any]:
    from training import fitness_tests

    return dict(fitness_tests.tests_spec().get(TEST_ID) or {})


def cadence_days(row: Mapping[str, Any] | None = None) -> tuple[int, int] | None:
    """(due, overdue) days from the charter's `serve_every_days`; None when the charter carries no cadence."""
    days = (row if row is not None else spec()).get("serve_every_days")
    if not isinstance(days, (list, tuple)) or len(days) != 2:
        return None
    lo, hi = int(days[0]), int(days[1])
    return (lo, hi) if 0 < lo <= hi else None


def test_line(row: Mapping[str, Any] | None = None) -> str:
    from training.hevy_note_grammar import fitness_test_line

    return fitness_test_line(str((row if row is not None else spec()).get("label") or ""))


def is_baseline_note(note: Any) -> bool:
    """True when a block's note opens with this test's line (`Test · 20-minute fixed treadmill`), after any RPE prompt."""
    from training import cardio_note

    first = cardio_note.without_capture(str(note or "")).strip().split("\n", 1)[0].strip()
    return bool(first) and first == test_line()


def series(sessions: Iterable[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    """Every performed test, oldest first: `{date, mean_hr, state}` — `state` `valid` with the minutes-10-to-20 mean, or
    `invalid` (no joined window: no value)."""
    out = []
    for s in sessions or []:
        if not is_baseline_note(s.get("note")):
            continue
        hr = s.get("final_window_hr")
        out.append({"date": str(s.get("date") or "")[:10], "mean_hr": hr, "state": "valid" if hr is not None else "invalid"})
    return sorted(out, key=lambda r: r["date"])


def due(sessions: Iterable[Mapping[str, Any]] | None, target_date: str) -> dict[str, Any]:
    """`{due, state, last, days_since, reason}` for the draft day. `state`: `due` (on or past the due day), `overdue` (past
    the overdue day, or none on record), `not_due`, or `unknown` (no cadence in the charter: never served)."""
    from common.pacific_time import parse_day_key

    cad = cadence_days()
    if cad is None:
        return {"due": False, "state": "unknown", "last": None, "days_since": None, "reason": "the charter carries no serve_every_days"}
    done = [r["date"] for r in series(sessions) if r["date"] < str(target_date)[:10]]
    last = done[-1] if done else None
    day, prev = parse_day_key(str(target_date)[:10]), parse_day_key(last) if last else None
    since = (day - prev).days if day and prev else None
    if since is None:
        return {"due": True, "state": "overdue", "last": None, "days_since": None, "reason": "no fixed-workload test on record"}
    state = "overdue" if since >= cad[1] else ("due" if since >= cad[0] else "not_due")
    reason = f"last fixed-workload test {last} ({since} days ago; served every {cad[0]}–{cad[1]} days)"
    return {"due": state != "not_due", "state": state, "last": last, "days_since": since, "reason": reason}


def serve(ex: Any) -> bool:
    """Turn one easy treadmill block into the fixed-workload test, in place: the test's minutes, protocol note and tag.
    False (unchanged) when the charter's test cannot be read."""
    from training import fitness_tests
    from training.routine_ir import Set

    row = spec()
    if not row.get("duration_s") or not row.get("label"):
        return False
    ex.sets = [Set(duration_seconds=int(row["duration_s"]))]
    ex.notes = fitness_tests.test_note(row)
    ex.rationale_tag = f"{fitness_tests.FITNESS_TEST_TAG_PREFIX}{TEST_ID}"
    return True
