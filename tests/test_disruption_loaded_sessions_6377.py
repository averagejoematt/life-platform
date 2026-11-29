"""tests/test_disruption_loaded_sessions_6377.py — disruption mode counts strength sessions, never a cardio-only workout (#6377).

The 2026-11-19 Hevy workout was all cardio (elliptical, stair machine, rower, bike, treadmill, a stretch): duration and
distance rows, no load and no reps. `disruption._session_days` counted it as a session, so under the travel band [2, 3] a
walk-only day made `due` False and the nightly pre-draft built nothing. A session day is now one that carries a strength
set: a LOADED set by the platform's one rule (`training_streaks.is_loaded_session`, #4105), or a bodyweight rep set on a
non-cardio exercise (the travel bodyweight pool is a session — the docstring ruling this module already carried).

Fixtures are synthetic (shape of the live per-workout row, no real readings). Mutation control, run on the lane: revert
`_session_days` to "any set" -> the cardio-only tests red; drop the bodyweight clause -> the bodyweight control reds.
"""

from __future__ import annotations

import os
import pathlib
import sys

import pytest

os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

_REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO / "lambdas"))

from training import (
    disruption as d,  # noqa: E402
    training_charter as tc,  # noqa: E402
)


@pytest.fixture(autouse=True)
def _public_charter_only(monkeypatch):
    monkeypatch.delenv(tc.PRIVATE_ENV_VAR, raising=False)
    monkeypatch.setattr(tc, "_from_s3", lambda key: None)
    tc.reset_cache()
    yield
    tc.reset_cache()


def _timed(name: str, distance: bool = True) -> dict:
    """A cardio row as the per-workout record stores it: duration (and distance), no load, no reps."""
    return {"name": name, "sets": [{"type": "normal", "duration_sec": 600, "distance_m": 1000 if distance else None, "reps": None}]}


# the 11-19 shape: every exercise is a timed cardio or stretching block
CARDIO_ONLY_1119 = {
    "date": "2026-11-19",
    "sk": "DATE#2026-11-19#WORKOUT#fixture-1119",
    "exercises": [
        _timed("Elliptical Trainer"),
        _timed("Stair Machine (Floors)", distance=False),
        _timed("Rowing Machine"),
        _timed("Cycling"),
        _timed("Treadmill"),
        _timed("Stretching", distance=False),
    ],
}


def _lifting(day: str, with_cardio: bool = False) -> dict:
    ex = [{"name": "Bench Press (Barbell)", "sets": [{"type": "normal", "weight_kg": 50.0, "reps": 8}]}]
    return {"date": day, "exercises": ex + ([_timed("Treadmill")] if with_cardio else [])}


def _bodyweight(day: str) -> dict:
    return {"date": day, "exercises": [{"name": "Push Up", "sets": [{"type": "normal", "reps": 12}]}]}


def _travel_state(day: str) -> dict:
    rec = d.build_disruption_record(start_date="2026-11-16", until="2026-11-30", words="fixture trip", template="travel", recorded_at="t")
    st = d.state([rec], day)
    assert st["phase"] == "active" and st["sessions_per_wk"] == [2, 3], st
    return st


def test_the_1119_cardio_only_workout_is_not_a_session_day():
    assert d._session_days([CARDIO_ONLY_1119]) == []


def test_a_walk_day_does_not_meet_the_travel_band():
    """Two lifting days and the 11-19 cardio-only day before 11-21: two sessions, under the band's top (3) -> still due."""
    rows = [_lifting("2026-11-17"), _lifting("2026-11-18"), CARDIO_ONLY_1119]
    out = d.sessions_due(_travel_state("2026-11-21"), "2026-11-21", rows)
    assert out["done_7d"] == 2 and out["due"] is True, out


def test_a_mixed_lifting_and_cardio_day_counts_once():
    """Negative control: a lifting day that also ran a treadmill block is one session, not zero and not two."""
    rows = [_lifting("2026-11-18", with_cardio=True), {**_lifting("2026-11-18"), "sk": "DATE#2026-11-18#WORKOUT#b"}]
    assert d._session_days(rows) == ["2026-11-18"]


def test_a_bodyweight_session_still_counts():
    """The travel bodyweight pool carries reps, not load: it is a session (the module's own ruling), unlike a cardio row."""
    assert d._session_days([_bodyweight("2026-11-18"), CARDIO_ONLY_1119]) == ["2026-11-18"]


def test_a_warmup_only_or_cardio_lexicon_loaded_row_is_not_a_session():
    """A loaded row on a cardio modality (a weighted treadmill walk) is cardio by the one lexicon; a warm-up alone is not work."""
    rows = [
        {"date": "2026-11-20", "exercises": [{"name": "Treadmill", "sets": [{"type": "normal", "weight_kg": 10.0, "duration_sec": 600}]}]},
        {
            "date": "2026-11-21",
            "exercises": [{"name": "Bench Press (Barbell)", "sets": [{"type": "warmup", "weight_kg": 20.0, "reps": 10}]}],
        },
    ]
    assert d._session_days(rows) == []


def test_the_missed_session_offer_reads_the_last_strength_day_not_the_walk():
    """The busy offer's gap runs from the last strength session: a cardio-only day after it does not reset the gap."""
    gap = int(d.policy()["offer"]["missed_session_days"])
    from common.pacific_time import shift_day_key

    day = shift_day_key("2026-11-10", gap)
    rows = [_lifting("2026-11-10"), {**CARDIO_ONLY_1119, "date": shift_day_key(day, -1)}]
    assert d.offer(day, block_workouts=rows, windows=[])["template"] == "busy"
