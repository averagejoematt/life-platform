"""structured_registry.py — the fixed question list of the structured prediction method (registry 2.0, #6408).

Data, not logic: every question the weekly round asks, with its target, answer type, resolution rule, void rule,
contamination class, whether the owner is blinded until it resolves, and the ONE reference its skill is reported
against (chosen here, before any answer exists — never after the outcomes are known).

CONTAMINATION (owner amendment 2026-11-29). No question is classed ``none``: the owner can read every unsealed
forecast, and a forecast he has read can change what he does, which moves recovery as surely as sleep or weight. A
question is ``indirect`` when his choices move the outcome through his body, and ``direct`` when the outcome IS a
choice (what he logs eating, whether he lifts). Direct questions are blinded; the class ``none`` stays defined for a
target he could neither see a forecast of nor act on, and no registry row uses it.

NUTRITION (owner amendment 2026-11-29). A nutrition question reads COMPLETE food days only, by the shared day-state
rule (``health.nutrition_logging``: complete / partial / missing), and needs ``min_complete_days(7)`` of them — below
that the week is void for the forecaster and every reference alike. ``completeness`` names the rule on the question;
``coach.structured_round.nutrition_ready`` refuses to ask it until that rule is importable.

THE ROUND. Filed on a Monday (the round day, ``R``) from readings through Sunday (``R-1``). Every target lies after
the round day: day ``k`` of the grid is ``R+k`` (Tuesday to the following Monday) and the weekly window is ``R+1`` to
``R+7``. The round day itself is neither evidence nor a target: its readings exist by the time the round is filed, so
it cannot be a prospective question, and a part-logged day is not evidence.

CHANGING THIS FILE. A filed row carries ``registry_version`` and is never re-read against a later registry. Any edit
to a question changes ``registry_sha256()``; the pinned hash in ``tests/test_structured_predictions_6408.py`` then
fails until ``REGISTRY_VERSION`` is raised, and a new version applies only to rounds filed after it.
"""

from __future__ import annotations

import hashlib
import json
from typing import Optional

from common.structured_prediction_policy import DIRECT, INDIRECT

REGISTRY_VERSION = "2.0"

QUANTILES = "quantiles"
PROBABILITY = "probability"

# Target kinds (how the readings of the target window become one number).
DAILY_LEVEL = "daily_level"  # the reading on one day
WEEKLY_MEAN = "weekly_mean"  # the mean of the window's readings
WEEKLY_CHANGE = "weekly_change"  # the window's mean minus the mean of the 7 days before the round day
WEEKLY_COUNT = "weekly_count"  # how many of the window's days have a reading at all

# The three reference forecasts.
NOTHING_CHANGES = "nothing_changes"
HISTORY = "trailing_history"
EWMA = "ewma_v1"
REFERENCES = (NOTHING_CHANGES, HISTORY, EWMA)

NUTRITION_DAY_STATE = "nutrition_day_state"  # health.nutrition_logging's complete / partial / missing rule

GRID_DAYS = 7
WINDOW_DAYS = 7

# metric -> (source, unit, decimal places, lower bound, upper bound) for an answer about the metric's level.
_LEVELS = {
    "recovery_score": ("whoop", "%", 0, 0.0, 100.0),
    "sleep_duration_hours": ("whoop", "hours", 2, 0.0, 16.0),
}

_DAILY_RESOLUTION = "Resolved on the reading for the target day, read from the source on the first daily run after that day."
_DAILY_VOID = "Void if the source has no reading for the target day 3 days after it."


def _grid(metric: str, family: str, contamination: str, designated: str) -> list:
    source, unit, places, lo, hi = _LEVELS[metric]
    return [
        {
            "id": f"{metric}.d{k}.q",
            "family": family,
            "primary": True,
            "metric": metric,
            "source": source,
            "unit": unit,
            "places": places,
            "bounds": [lo, hi],
            "horizon": f"d{k}",
            "target": {"kind": DAILY_LEVEL, "first_day": k, "last_day": k, "min_days": 1},
            "answer": QUANTILES,
            "threshold_rule": None,
            "resolution_rule": _DAILY_RESOLUTION,
            "void_rule": _DAILY_VOID,
            "settle_days": 1,
            "grace_days": 3,
            "contamination": contamination,
            "blinded": False,
            "designated_reference": designated,
        }
        for k in range(1, GRID_DAYS + 1)
    ]


def _next_day_probability(metric: str, designated: str, contamination: str) -> dict:
    source, unit, places, lo, hi = _LEVELS[metric]
    return {
        "id": f"{metric}.d1.p",
        "family": "next_day_probability",
        "primary": False,
        "metric": metric,
        "source": source,
        "unit": unit,
        "places": places,
        "bounds": [lo, hi],
        "horizon": "d1",
        "target": {"kind": DAILY_LEVEL, "first_day": 1, "last_day": 1, "min_days": 1},
        "answer": PROBABILITY,
        "threshold_rule": {"kind": "trailing_median", "days": 28, "min_readings": 14},
        "resolution_rule": "Happened if the reading for the target day is at or above the threshold frozen at filing.",
        "void_rule": _DAILY_VOID,
        "settle_days": 1,
        "grace_days": 3,
        "contamination": contamination,
        "blinded": False,
        "designated_reference": designated,
    }


def _weekly_mean(metric: str, family: str, contamination: str) -> dict:
    source, unit, places, lo, hi = _LEVELS[metric]
    return {
        "id": f"{metric}.w1.mean.q",
        "family": family,
        "primary": False,
        "metric": metric,
        "source": source,
        "unit": unit,
        "places": max(places, 1),
        "bounds": [lo, hi],
        "horizon": "w1",
        "target": {"kind": WEEKLY_MEAN, "first_day": 1, "last_day": WINDOW_DAYS, "min_days": 5},
        "answer": QUANTILES,
        "threshold_rule": None,
        "resolution_rule": "Resolved on the mean of the readings for the 7 target days, 2 days after the window ends.",
        "void_rule": "Void if fewer than 5 of the 7 target days have a reading 3 days after the window ends.",
        "settle_days": 2,
        "grace_days": 3,
        "contamination": contamination,
        "blinded": False,
        "designated_reference": HISTORY,
    }


QUESTIONS: tuple = tuple(
    _grid("recovery_score", "recovery_daily", INDIRECT, EWMA)
    + _grid("sleep_duration_hours", "sleep_daily", INDIRECT, HISTORY)
    + [
        _next_day_probability("recovery_score", EWMA, INDIRECT),
        _next_day_probability("sleep_duration_hours", HISTORY, INDIRECT),
        _weekly_mean("recovery_score", "recovery_weekly_mean", INDIRECT),
        _weekly_mean("sleep_duration_hours", "sleep_weekly_mean", INDIRECT),
        {
            "id": "weight_lbs.w1.change.q",
            "family": "weight_weekly_change",
            "primary": False,
            "metric": "weight_lbs",
            "source": "withings",
            "unit": "lb",
            "places": 1,
            "bounds": [-15.0, 15.0],
            "horizon": "w1",
            "target": {"kind": WEEKLY_CHANGE, "first_day": 1, "last_day": WINDOW_DAYS, "min_days": 4},
            "answer": QUANTILES,
            "threshold_rule": None,
            "resolution_rule": (
                "Resolved on the mean weigh-in of the 7 target days minus the mean weigh-in of the 7 days before the "
                "round day (that mean is frozen at filing), 2 days after the window ends."
            ),
            "void_rule": "Void if fewer than 4 of the 7 target days have a weigh-in 3 days after the window ends.",
            "settle_days": 2,
            "grace_days": 3,
            "contamination": INDIRECT,
            "blinded": False,
            "designated_reference": NOTHING_CHANGES,
        },
        {
            "id": "total_protein_g.w1.mean.p",
            "family": "behaviour_probability",
            "primary": False,
            "metric": "total_protein_g",
            "source": "macrofactor",
            "unit": "g",
            "places": 0,
            "bounds": [0.0, 600.0],
            "horizon": "w1",
            "target": {"kind": WEEKLY_MEAN, "first_day": 1, "last_day": WINDOW_DAYS, "min_days": 4},
            "completeness": NUTRITION_DAY_STATE,
            "answer": PROBABILITY,
            "threshold_rule": {"kind": "trailing_median", "days": 28, "min_readings": 14},
            "resolution_rule": (
                "Happened if mean logged protein over the COMPLETE food days of the 7 target days is at or above the "
                "threshold frozen at filing (the median of the complete days among the 28 before the round day), read 3 "
                "days after the window ends. A partly imported or missing day is not a day of intake."
            ),
            "void_rule": "Void if fewer than 4 of the 7 target days are complete food days 7 days after the window ends.",
            "settle_days": 3,
            "grace_days": 7,
            "contamination": DIRECT,
            "blinded": True,
            "designated_reference": HISTORY,
        },
        {
            "id": "total_volume_kg.w1.lifting_days.p",
            "family": "behaviour_probability",
            "primary": False,
            "metric": "total_volume_kg",
            "source": "hevy",
            "unit": "days",
            "places": 0,
            "bounds": [0.0, 7.0],
            "horizon": "w1",
            "target": {"kind": WEEKLY_COUNT, "first_day": 1, "last_day": WINDOW_DAYS, "min_days": 0},
            "answer": PROBABILITY,
            "threshold_rule": {"kind": "median_of_previous_windows", "windows": 4, "minimum": 1},
            "resolution_rule": (
                "Happened if the number of the 7 target days with a logged lifting session is at or above the count "
                "frozen at filing (the median of the 4 weeks before the round day), read 2 days after the window ends."
            ),
            "void_rule": "A week with no logged session is a count of zero, not a void. Void only by a recorded erratum.",
            "settle_days": 2,
            "grace_days": 3,
            "contamination": DIRECT,
            "blinded": True,
            "designated_reference": HISTORY,
        },
    ]
)

BY_ID: dict = {q["id"]: q for q in QUESTIONS}
#: The families whose skill is the headline. Everything else is reported beside them as secondary.
PRIMARY_FAMILIES = ("recovery_daily", "sleep_daily")


def question(question_id: str) -> Optional[dict]:
    return BY_ID.get(question_id)


def registry_sha256() -> str:
    """SHA-256 of the registry as canonical JSON. Stored on every round; pinned by the test suite."""
    payload = {"version": REGISTRY_VERSION, "questions": list(QUESTIONS)}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
