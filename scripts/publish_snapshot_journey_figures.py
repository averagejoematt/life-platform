"""scripts/publish_snapshot_journey_figures.py — which of the Journey's weight figures may be null (#6724).

The platform withholds two answers when recent weigh-ins are too few, and each is then null whole: the pace with its interval,
and the goal date with its range and day count. The range's far end may be null alone (open-ended). Every other figure is
required. Kept out of publish_snapshot_contract.py for its size (tests/test_module_size_guard.py).
"""

from __future__ import annotations

import re

JOURNEY_NUMBERS = (
    "start_weight_lbs",
    "goal_weight_lbs",
    "current_weight_lbs",
    "lost_lbs",
    "remaining_lbs",
    "progress_pct",
    "weighin_count",
    "weekly_rate_lbs",
    "weekly_rate_ci_low",
    "weekly_rate_ci_high",
    "weighin_span_days",
    "days_to_goal",
    "day_n",
    "silent_days",
)
JOURNEY_DAYS = ("start_date", "last_weighin_date", "projected_goal_date", "projected_goal_date_earliest", "projected_goal_date_latest")
JOURNEY_RATE = ("weekly_rate_lbs", "weekly_rate_ci_low", "weekly_rate_ci_high")


def figures_problem(journey: dict, iso_day: re.Pattern) -> str | None:
    """What is wrong with the figures, or None."""
    no_rate = all(journey.get(k) is None for k in JOURNEY_RATE)
    no_goal = all(journey.get(k) is None for k in ("days_to_goal", *JOURNEY_DAYS[2:]))
    for k in JOURNEY_NUMBERS:
        v = journey.get(k)
        if v is None and ((no_rate and k in JOURNEY_RATE) or (no_goal and k == "days_to_goal")):
            continue
        if v is None or isinstance(v, bool) or not isinstance(v, (int, float)):
            return f"{k} must be a number"
    for k in JOURNEY_DAYS:
        v = journey.get(k)
        if v is None and ((no_goal and k in JOURNEY_DAYS[2:]) or k == "projected_goal_date_latest"):
            continue
        if not iso_day.match(str(v or "")):
            return f"{k} must be a day"
    return None
