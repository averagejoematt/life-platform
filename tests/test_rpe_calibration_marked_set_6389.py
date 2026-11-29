"""#6389 — the RPE calibration pair reads the MARKED set, never simply the last one.

`mark_session` records which set carries the calibration line (`set`: the Nth working set). He adds sets, so `pair` read
`sets[-1]` — a trailing set he added after the calibration set was paired as the prediction. The history index now keeps
each set's logged type so warm-ups are excluded from the count. Synthetic loads only.
"""

from __future__ import annotations

from training import exercise_history, rpe_calibration

P = {"rir_at_first_slow_rep": 2}
MARK = {"template_id": "PULLDOWN", "target_reps": 12, "exposure": 3, "set": 2}  # the second working set carried the line


def _s(reps, rpe, kind="normal", kg=50.0):
    return {"weight_kg": kg, "reps": reps, "rpe": rpe, "type": kind}


def test_an_added_trailing_set_never_displaces_the_marked_set():
    sets = [_s(10, 8.0), _s(13, 8.0), _s(9, 9.5)]  # he added a third set after the marked second one
    got = rpe_calibration.pair(MARK, sets, P)
    # the marked set: predicted RIR 10 - 8 = 2; actual 13 + 2 - 12 = 3; error +1
    assert (got["status"], got["reps_done"], got["predicted_rpe"], got["error"], got["set_index"]) == ("paired", 13, 8.0, 1.0, 1)


def test_warm_ups_are_not_counted_toward_the_marked_set():
    sets = [_s(10, None, "warmup", 20.0), _s(10, 8.0), _s(13, 8.0)]
    got = rpe_calibration.pair(MARK, sets, P)
    assert got["status"] == "paired" and got["set_index"] == 2 and got["reps_done"] == 13


def test_a_mark_whose_set_he_did_not_log_is_not_paired():
    got = rpe_calibration.pair(MARK, [_s(13, 8.0)], P)
    assert got["status"] == "no_prediction" and got["set_index"] is None


def test_a_routine_with_no_marks_yields_no_pair_negative_control():
    index = {"PULLDOWN": [{"date": "2026-11-16", "hevy_routine_id": "H1", "sets": [_s(10, 8.0), _s(13, 8.0)]}]}
    assert rpe_calibration.annotate(index, {}, P) == 0
    assert "calibration" not in index["PULLDOWN"][0]
    assert rpe_calibration.marks_from_index_rows([{"hevy_routine_id": "H1", "rpe_calibration": []}]) == {}


def test_the_join_pairs_the_marked_set_through_annotate():
    index = {"PULLDOWN": [{"date": "2026-11-16", "hevy_routine_id": "H1", "sets": [_s(10, 8.0), _s(13, 8.0), _s(9, 9.5)]}]}
    assert rpe_calibration.annotate(index, {"H1": [MARK]}, P) == 1
    assert index["PULLDOWN"][0]["calibration"]["reps_done"] == 13


class _Table:
    def __init__(self, items):
        self.items = items

    def query(self, **_kw):
        return {"Items": self.items}


def test_the_history_index_keeps_each_sets_logged_type(monkeypatch):
    """The stored row's set type (`type` on the live per-workout rows) reaches the weighted index, so `pair` can skip a
    warm-up; an absent type reads `normal`."""
    row = {
        "pk": "USER#matthew#SOURCE#hevy",
        "sk": "DATE#2026-11-16#WORKOUT#w1",
        "source_workout_id": "w1",
        "date": "2026-11-16",
        "hevy_routine_id": "H1",
        "exercises": [
            {
                "name": "Lat Pulldown (Cable)",
                "template_id": "PULLDOWN",
                "sets": [
                    {"weight_kg": 20.0, "reps": 10, "type": "warmup"},
                    {"weight_kg": 50.0, "reps": 10, "type": "normal", "rpe": 8.0},
                    {"weight_kg": 50.0, "reps": 13, "rpe": 8.0},
                ],
            }
        ],
    }
    monkeypatch.setattr(exercise_history, "_table", lambda: _Table([row]))
    monkeypatch.setattr(exercise_history, "_annotate_calibration", lambda index, start: None)
    from datetime import date

    weighted, _cardio = exercise_history.load_history_indexes(lookback_days=30, today=date(2026, 11, 20))
    assert [s["type"] for s in weighted["PULLDOWN"][0]["sets"]] == ["warmup", "normal", "normal"]
    got = rpe_calibration.pair(MARK, weighted["PULLDOWN"][0]["sets"], P)
    assert got["set_index"] == 2 and got["reps_done"] == 13


def test_a_mark_with_no_usable_set_number_is_not_paired():
    for bad in (None, 0, "x"):
        assert rpe_calibration.pair({**MARK, "set": bad}, [_s(13, 8.0)], P)["status"] == "no_prediction", bad
