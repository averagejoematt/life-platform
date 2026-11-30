"""structured_registry.py — the fixed question list of the structured prediction method (registry 2.1, #6408).

Data, not logic: every question the weekly round asks, with its target, answer type, resolution rule, void rule,
contamination class, whether it is blinded until it resolves, the reference forecasts that APPLY to it, and the ONE
reference its skill is reported against. All of it is chosen here, before any answer exists. The designated reference
is never changed after the first round is filed and never picked for being the one the forecaster beats: a change is a
new registry version, for later rounds only.

THE ROUND. Filed on a Monday (the round day, ``R``) from readings through Sunday (``R-1``). Every target lies after
the round day: day ``k`` of the grid is ``R+k`` (Tuesday to the following Monday) and the weekly window is ``R+1`` to
``R+7``. The round day itself is neither evidence nor a target: its readings exist by the time the round is filed, so
it cannot be a prospective question, and a part-logged day is not evidence.

WHICH CALENDAR DAY A WHOOP TARGET MEANS. A stored Whoop day row holds the main sleep that STARTED inside that UTC day
and the recovery scored when that sleep ended (``ingestion.whoop_lambda``: each day is fetched as the window
``[day 00:00Z, next day 00:00Z)`` and filed under that label). The UTC day begins at 16:00 or 17:00 Pacific, so for a
night's sleep the row's day is the day he WAKES: "Tuesday" is the sleep of Monday night into Tuesday morning and the
recovery read on waking Tuesday. Checked against the stored rows on 2026-11-29: of 70 day rows, the row's day was the
Pacific day of waking in 70 and the UTC day the sleep started in 70; it was the Pacific day the sleep started in 8. A
main sleep that began before 16:00 Pacific would file under the day it began.

REFERENCES (``applicable_references``). A question is scored against the references that exist for its kind of
target, and only those — a reference that does not apply is not on the row at all, and no skill is ever computed
against an absent one:

  * a daily level: ``nothing_changes``, ``trailing_history`` and ``ewma_v1`` (the platform's forecast engine);
  * a weekly mean or count: ``nothing_changes`` and ``trailing_history`` — the engine forecasts a day's level, not a
    weekly aggregate, so it does not apply;
  * the weekly change in weight: ``last_change_repeats`` (the previous week's change happens again),
    ``trailing_history`` and ``zero_change`` (weight does not move). "Nothing changes" is ambiguous for a change — it
    could mean the trend continues or the weight stays put — so each meaning is frozen under its own name.

A question is asked in a round only when EVERY one of its applicable references can be computed (otherwise it is
not asked that round, with the reason recorded), so a filed row always carries its complete set.

CONTAMINATION. No question is classed ``none``: the owner can read every unsealed forecast, and a forecast he has
read can change what he does. ``indirect``: his choices move the outcome through his body. ``direct``: the outcome IS
a choice. BLINDED questions (answer sealed from him and from the public until resolution): the two direct ones, and
the weekly weight change (owner decision 2026-11-29: a week's intake is his to choose).

NUTRITION. A nutrition question reads COMPLETE food days only, by the shared day-state rule
(``health.nutrition_logging.day_state``: complete, confirmed or unconfirmed; never a partial day, confirmed or
inferred; never a missing one), and needs ``min_complete_days(7)`` of them.

SOURCE AVAILABILITY. The lifting question counts days with a logged session, and a week with none is a count of zero —
but only when the source was demonstrably reporting. No row can mean "he did not train" or "the import was down";
``availability`` names the check that tells them apart (``coach.structured_resolver.source_reporting``).

CHANGING THIS FILE. A filed row carries ``registry_version`` and is never re-read against a later registry. Any edit
to a question changes ``registry_sha256()``; the pinned hash in ``tests/test_structured_predictions_6408.py`` then
fails until ``REGISTRY_VERSION`` is raised, and a new version applies only to rounds filed after it.
"""

from __future__ import annotations

import hashlib
import json
from typing import Optional

from common.structured_prediction_policy import DIRECT, INDIRECT

REGISTRY_VERSION = "2.1"

QUANTILES = "quantiles"
PROBABILITY = "probability"

# Target kinds (how the readings of the target window become one number).
DAILY_LEVEL = "daily_level"  # the reading on one day
WEEKLY_MEAN = "weekly_mean"  # the mean of the window's readings
WEEKLY_CHANGE = "weekly_change"  # the window's mean minus the mean of the 7 days before the round day
WEEKLY_COUNT = "weekly_count"  # how many of the window's days have a reading at all

# The reference forecasts.
NOTHING_CHANGES = "nothing_changes"  # the target's latest value persists
HISTORY = "trailing_history"  # the target's own recent values
EWMA = "ewma_v1"  # the platform's forecast engine (a day's level only)
LAST_CHANGE_REPEATS = "last_change_repeats"  # weekly change only: the previous week's change happens again
ZERO_CHANGE = "zero_change"  # weekly change only: the level does not move
REFERENCES = (NOTHING_CHANGES, HISTORY, EWMA, LAST_CHANGE_REPEATS, ZERO_CHANGE)

NUTRITION_DAY_STATE = "nutrition_day_state"  # health.nutrition_logging's complete / partial / missing rule
SOURCE_REPORTING = "source_reporting"  # the source's ingestion is recorded as succeeding after the window closed

GRID_DAYS = 7
WINDOW_DAYS = 7

_WAKE_DAY = (
    "The target day is the Whoop day row's own day: the main sleep that began inside that UTC day, which for a night's "
    "sleep is the day he wakes (Tuesday = Monday night into Tuesday morning), and the recovery scored on waking."
)
# metric -> (source, unit, decimal places, lower bound, upper bound) for an answer about the metric's level.
_LEVELS = {
    "recovery_score": ("whoop", "%", 0, 0.0, 100.0),
    "sleep_duration_hours": ("whoop", "hours", 2, 0.0, 16.0),
}


def _grid(metric: str, family: str, designated: str) -> list:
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
            "target_day_convention": _WAKE_DAY,
            "answer": QUANTILES,
            "threshold_rule": None,
            "resolution_rule": "Resolved on the reading of the target day's row, read on the first daily run after that day.",
            "void_rule": "Void if the source has no reading for the target day 3 days after it.",
            "settle_days": 1,
            "grace_days": 3,
            "contamination": INDIRECT,
            "blinded": False,
            "applicable_references": [NOTHING_CHANGES, HISTORY, EWMA],
            "designated_reference": designated,
        }
        for k in range(1, GRID_DAYS + 1)
    ]


def _weekly_mean(metric: str, family: str) -> dict:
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
        "target_day_convention": _WAKE_DAY + " The week is the 7 day rows after the round day.",
        "answer": QUANTILES,
        "threshold_rule": None,
        "resolution_rule": "Resolved on the mean of the readings for the 7 target days, 2 days after the window ends.",
        "void_rule": "Void if fewer than 5 of the 7 target days have a reading 3 days after the window ends.",
        "settle_days": 2,
        "grace_days": 3,
        "contamination": INDIRECT,
        "blinded": False,
        "applicable_references": [NOTHING_CHANGES, HISTORY],
        "designated_reference": HISTORY,
    }


QUESTIONS: tuple = tuple(
    _grid("recovery_score", "recovery_daily", EWMA)
    + _grid("sleep_duration_hours", "sleep_daily", HISTORY)
    + [
        _weekly_mean("recovery_score", "recovery_weekly_mean"),
        _weekly_mean("sleep_duration_hours", "sleep_weekly_mean"),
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
            "target_day_convention": "A weigh-in is read from the Withings day row of that date. The week is the 7 day rows after the round day.",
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
            "blinded": True,
            "applicable_references": [LAST_CHANGE_REPEATS, HISTORY, ZERO_CHANGE],
            "designated_reference": LAST_CHANGE_REPEATS,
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
            "target_day_convention": "A food day is the MacroFactor diary row of that date. The week is the 7 day rows after the round day.",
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
            "applicable_references": [NOTHING_CHANGES, HISTORY],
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
            "target_day_convention": "A session is read from the Hevy day row of that date. The week is the 7 day rows after the round day.",
            "availability": SOURCE_REPORTING,
            "answer": PROBABILITY,
            "threshold_rule": {"kind": "median_of_previous_windows", "windows": 4, "minimum": 1},
            "resolution_rule": (
                "Happened if the number of the 7 target days with a logged lifting session is at or above the count "
                "frozen at filing (the median of the 4 weeks before the round day), read 2 days after the window ends. A "
                "week with no logged session counts as zero ONLY when the source's import is recorded as succeeding "
                "after the window closed."
            ),
            "void_rule": (
                "Void if, 3 days after the window ends, the source's import has no recorded success after the window "
                "closed: an import outage is not evidence that no training happened."
            ),
            "settle_days": 2,
            "grace_days": 3,
            "contamination": DIRECT,
            "blinded": True,
            "applicable_references": [NOTHING_CHANGES, HISTORY],
            "designated_reference": HISTORY,
        },
    ]
)

BY_ID: dict = {q["id"]: q for q in QUESTIONS}
#: The families whose skill is reported first. Everything else is reported beside them as secondary.
PRIMARY_FAMILIES = ("recovery_daily", "sleep_daily")


def question(question_id: str) -> Optional[dict]:
    return BY_ID.get(question_id)


def registry_sha256() -> str:
    """SHA-256 of the registry as canonical JSON. Stored on every round; pinned by the test suite."""
    payload = {"version": REGISTRY_VERSION, "questions": list(QUESTIONS)}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
