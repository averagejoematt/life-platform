"""health/deficit_pace.py — the deficit advocate's pace flags, read from THE pace (#6503). Pure.

WHY THIS EXISTS
  Before #6503 the deficit advocate put its own 14-day loss rate against the SERVED target and, a hair under it, asked
  for "an ADHERENCE AUDIT (gram-scale logging week)". On 2026-12-02 that read "below" while the shared 28-day pace (the
  Sunday check-in's, the May tracker's) read ABOVE the band, and the plan card turned it into "the log is missing food"
  from two complete food days. The critic now argues from the one pace the coach reads — `inputs["pace"]`, built by
  `mcp.coach_pace.view` (the check-in's `pace_read` -> `training.pace.position`) — and from the check-in's rule 1:

  * the food log is a DATA GAP (`inputs["food_log"]["state"] == "data_gap"`) -> one `info` flag, the gap line
    ("food not logged since <date> — log it"), and NO adherence, under-reporting or intake conclusion;
  * the pace is unknown or provisional -> `info`, no change argued;
  * BELOW the band beyond tolerance AND the 14-day rate on the same side (C1) -> the pre-#6503 change (intake above the
    prescribed band -> bring it to the band's top; else the adherence audit). Below on the 28 days only -> `info`;
  * ABOVE -> `info` (the overshoot rule, in the caller, counts the weeks); IN -> `info`.

Split from `health.nutrition_critics` for the #1665 module-size ceiling; the flag shape is that module's `_flag`.
"""

from __future__ import annotations

from typing import Any, Optional

PACE_METRIC = "pace_28d_lb_wk"
FOOD_METRIC = "food_log_complete_days_7d"
GAP = "data_gap"
BELOW, ABOVE = "below", "above"


def _flag(metric: str, severity: str, reason: str, *, provenance: str, field: Optional[str] = None, to: Any = None) -> dict[str, Any]:
    return {"metric": metric, "severity": severity, "reason": reason, "provenance": provenance, "field": field, "to": to}


def numbers(inputs: dict[str, Any]) -> dict[str, Any]:
    """The pace and food-log numbers the deficit advocate's packet carries (each None when unread)."""
    pace = inputs.get("pace") or {}
    food = inputs.get("food_log") or {}
    return {
        PACE_METRIC: pace.get("rate_lb_wk"),
        "pace_position": pace.get("position"),
        "pace_tolerance_lb_wk": pace.get("tolerance_lb_wk"),
        "pace_band_lb_wk": [pace.get("band_floor_lb_wk"), pace.get("band_ceiling_lb_wk")],
        "pace_line": pace.get("line"),
        "rate14_position": pace.get("rate14_position"),
        FOOD_METRIC: food.get("complete_days"),
        "food_log_state": food.get("state"),
    }


def flags(inputs: dict[str, Any], *, mean14: Optional[float], band_kcal: tuple[Any, Any], provenance: str) -> list[dict[str, Any]]:
    """The deficit advocate's pace flags (the module docstring is the rule). `band_kcal` = the prescribed (low, high)."""
    pace = inputs.get("pace") or {}
    food = inputs.get("food_log") or {}
    line = pace.get("line") or "28-day pace unknown"
    pos = pace.get("position")
    out: list[dict[str, Any]] = []
    if food.get("state") == GAP:
        out.append(
            _flag(
                FOOD_METRIC,
                "info",
                f"{food.get('line')} (a data gap: {food.get('complete_days')} complete food day(s) of the {food.get('need')} the check-in needs "
                "— nothing about intake, adherence or logging accuracy is concluded from the days that were logged)",
                provenance="the Sunday check-in's rule 1 (weekly_checkin.data_gap, heuristic)",
                field="logging",
                to="log_food",
            )
        )
    if pos is None or pace.get("provisional"):
        out.append(_flag(PACE_METRIC, "info", f"{line} — no change is argued from it", provenance=provenance))
        return out
    lo, hi = band_kcal
    if pos == BELOW and food.get("state") != GAP and pace.get("rate14_position") == BELOW:
        if mean14 is not None and hi is not None and mean14 > hi:
            out.append(
                _flag(
                    PACE_METRIC,
                    "change",
                    f"{line}, the 14-day rate below too, and mean intake {mean14:.0f} kcal is ABOVE the prescribed {lo}-{hi} band — bring "
                    f"intake to the band's top ({hi}), not below it",
                    provenance=provenance,
                    field="intake_kcal_per_day",
                    to=hi,
                )
            )
            return out
        out.append(
            _flag(
                PACE_METRIC,
                "change",
                f"{line}, the 14-day rate below too, with mean intake {'unknown' if mean14 is None else f'{mean14:.0f} kcal'} inside or "
                f"below the prescribed {lo}-{hi} band — an ADHERENCE AUDIT (gram-scale logging week), never 'eat less': the redline "
                "is eat MORE, not less",
                provenance=provenance,
                field="logging",
                to="adherence_audit",
            )
        )
        return out
    if pos == BELOW:
        why = "the food log is a data gap" if food.get("state") == GAP else "the 14-day rate is not below as well (C1: both must agree)"
        out.append(_flag(PACE_METRIC, "info", f"{line} — no change argued: {why}", provenance=provenance))
    elif pos == ABOVE:
        out.append(
            _flag(
                PACE_METRIC,
                "info",
                f"{line} — faster than the band; the overshoot rule counts consecutive weeks, below",
                provenance=provenance,
            )
        )
    else:
        out.append(_flag(PACE_METRIC, "info", f"{line} — on pace", provenance=provenance))
    return out
