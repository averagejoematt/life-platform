"""structured_references.py — targets, frozen thresholds and the three reference forecasts (method 2, #6408).

Pure: no I/O, no clock. Everything is computed from ``readings`` — ``{day: value}`` for one metric, through the day
before the round day — and written onto the row at filing, so a reference can never be recomputed after the outcome.

THE TARGET VALUE (``target_value``). One function turns a window of readings into the number a question is about;
the filing code uses it over past windows to build each reference, and the resolver uses it over the target window.
One definition on both sides, so a reference and an outcome are always the same kind of number.

THE REFERENCES. Each answers the same question the forecaster answers. Which ones apply to a question is the
registry's ``applicable_references``; ``references`` computes exactly those and nothing else:

  * ``nothing_changes`` — the latest value of the target, with a spread taken from how much the target has moved over
    the same lead in the trailing ``HISTORY_DAYS``: the sample is ``latest + (value at t+lead - value at t)``;
  * ``last_change_repeats`` — the same statistic, under its accurate name for a weekly-CHANGE target: the latest
    week-on-week change happens again (the trend continues at its last pace);
  * ``zero_change`` — for a weekly-change target: the level does not move. Centred on zero, with the spread of the
    past changes about their own median;
  * ``trailing_history`` — the target's own recent values: the last 28 days for a daily target, the last 56 days of
    rolling 7-day windows for a weekly one;
  * ``ewma_v1`` — the platform's forecast engine (``stats_core.ewma_forecast``, the function ``forecast-engine``
    issues with), at the question's lead. It forecasts a day's level; it does not apply to a weekly aggregate.

A quantile answer is the 10th, 50th and 90th percentile of a reference's sample (the engine's 80% interval and
point). A probability answer is the share of the sample at or above the threshold, smoothed as ``(k+1)/(n+2)``, then
kept inside the allowed probability range.

A reference with fewer than ``MIN_SAMPLE`` values is absent (None) — never guessed — and the round then does not ask
the question at all (``structured_round.build_questions``): a filed row always holds every applicable reference, so no
comparison is ever made over a subset chosen by which references happened to exist. Heart-rate-derived metrics read no
day on or before the active HR regime marker (``health.hr_regime``): numbers across it do not compare.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Mapping, Optional

from common import stats_core
from health import hr_regime

from coach import structured_registry as REG
from coach.structured_scoring import clamp_probability

HISTORY_DAYS = 56  # how far back a reference's sample may reach
DAILY_HISTORY_DAYS = 28
WEEKLY_HISTORY_DAYS = 56
ENGINE_HISTORY_DAYS = 60  # forecast-engine's own HISTORY_DAYS
ENGINE_CONFIDENCE = 0.80
ENGINE_MODEL_ID = "ewma-v1"
MIN_SAMPLE = 10
LATEST_MAX_AGE_DAYS = 3  # "the latest value" must be this recent, or nothing_changes is absent
WINDOW = REG.WINDOW_DAYS
#: Metrics whose numbers do not compare across an HR regime marker (``health.hr_regime.HR_DERIVED_COMPONENTS`` names
#: readiness components; these are the registry's and the evidence view's metric keys for the same quantities).
HR_DERIVED_METRICS = frozenset({"recovery_score", "hrv", "resting_heart_rate"})


def day(s: str, delta: int = 0) -> str:
    return (datetime.strptime(str(s)[:10], "%Y-%m-%d") + timedelta(days=delta)).strftime("%Y-%m-%d")


def regime_of(metric: str, as_of: str) -> tuple:
    """``(regime_id, first_usable_day)`` for ``metric`` on ``as_of``. A metric that is not heart-rate-derived, or a
    date before any marker, has regime ``"none"`` and no floor."""
    marker = hr_regime.latest_marker(as_of) if metric in HR_DERIVED_METRICS else None
    if not marker:
        return "none", None
    return f"hr-{marker['date']}", day(marker["date"], 1)


def usable(readings: Mapping, metric: str, as_of: str) -> dict:
    """``readings`` through ``as_of``, without any day the metric's regime floor excludes."""
    _rid, floor = regime_of(metric, as_of)
    return {d: float(v) for d, v in readings.items() if d <= as_of and (floor is None or d >= floor)}


def percentile(values: list, q: float) -> float:
    vals = sorted(values)
    if len(vals) == 1:
        return vals[0]
    pos = q * (len(vals) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)


def _window_values(readings: Mapping, end: str, days: int = WINDOW) -> list:
    return [readings[d] for d in (day(end, -i) for i in range(days)) if d in readings]


def target_value(readings: Mapping, end: str, target: Mapping, *, line: Optional[float] = None, baseline: Optional[float] = None):
    """The target's value for the window ending ``end``; None when the window does not hold ``min_days`` readings.

    ``line`` is unused by registry 2.0 (kept on the row for a later target kind). ``baseline`` is the frozen prior-week mean of a
    weekly-change target (at resolution); when it is None the prior week is read from ``readings`` — the 7 days ending
    8 days before ``end``, the same gap the round day leaves between evidence and target."""
    kind, need = target["kind"], int(target.get("min_days") or 0)
    if kind == REG.DAILY_LEVEL:
        return readings.get(end)
    vals = _window_values(readings, end)
    if kind == REG.WEEKLY_COUNT:
        return float(len(vals))
    if len(vals) < max(need, 1):
        return None
    if kind == REG.WEEKLY_MEAN:
        return sum(vals) / len(vals)
    if kind == REG.WEEKLY_CHANGE:
        if baseline is None:
            prior = _window_values(readings, day(end, -(WINDOW + 1)))
            if len(prior) < max(need, 1):
                return None
            baseline = sum(prior) / len(prior)
        return sum(vals) / len(vals) - baseline
    return None


def lead_days(target: Mapping) -> int:
    """Days from the last evidence day (the day before the round day) to the end of the target window."""
    return int(target["last_day"]) + 1


def frozen_terms(q: Mapping, readings: Mapping, data_through: str) -> Optional[dict]:
    """What a question freezes at filing besides its answer: ``{"line", "threshold", "baseline"}`` (each None when the
    question has none). None when a term the question needs cannot be computed — the question is then not asked."""
    out = {"line": None, "threshold": None, "baseline": None}
    target, rule = q["target"], q.get("threshold_rule")
    if target["kind"] == REG.WEEKLY_CHANGE:
        prior = _window_values(readings, data_through)
        if len(prior) < int(target["min_days"]):
            return None
        out["baseline"] = round(sum(prior) / len(prior), 3)
    if not rule:
        return out

    def median(spec: Mapping) -> Optional[float]:
        vals = _window_values(readings, data_through, int(spec["days"]))
        return None if len(vals) < int(spec["min_readings"]) else round(percentile(vals, 0.5), int(q["places"]))

    if rule["kind"] == "trailing_median":
        out["threshold"] = median(rule)
    elif rule["kind"] == "median_of_previous_windows":
        counts = [float(len(_window_values(readings, day(data_through, -WINDOW * i)))) for i in range(int(rule["windows"]))]
        out["threshold"] = float(max(int(rule["minimum"]), math.floor(percentile(counts, 0.5) + 0.5)))
    return out if out["threshold"] is not None else None


def _past_values(q: Mapping, readings: Mapping, data_through: str, days: int, line: Optional[float]) -> dict:
    """``{end day: target value}`` for every window ending in the last ``days`` days through ``data_through``."""
    out = {}
    for i in range(days):
        end = day(data_through, -i)
        v = target_value(readings, end, q["target"], line=line)
        if v is not None:
            out[end] = v
    return out


def _sample_answer(q: Mapping, sample: list, threshold: Optional[float]) -> dict:
    if q["answer"] == REG.PROBABILITY:
        hits = sum(1 for v in sample if v >= threshold)
        return {"probability": round(clamp_probability((hits + 1) / (len(sample) + 2)), 4), "n": len(sample)}
    lo, hi = q["bounds"]
    qs = [min(hi, max(lo, percentile(sample, lv))) for lv in (0.1, 0.5, 0.9)]
    return {"q10": round(qs[0], 4), "q50": round(qs[1], 4), "q90": round(qs[2], 4), "n": len(sample)}


def nothing_changes(q: Mapping, readings: Mapping, data_through: str, terms: Mapping) -> Optional[dict]:
    past = _past_values(q, readings, data_through, HISTORY_DAYS, terms.get("line"))
    recent = [d for d in sorted(past) if d >= day(data_through, -LATEST_MAX_AGE_DAYS)]
    if not recent:
        return None
    latest = past[recent[-1]]
    lead = lead_days(q["target"])
    moves = [past[day(d, lead)] - v for d, v in past.items() if day(d, lead) in past]
    if len(moves) < MIN_SAMPLE:
        return None
    return {**_sample_answer(q, [latest + m for m in moves], terms.get("threshold")), "latest": round(latest, 4)}


def trailing_history(q: Mapping, readings: Mapping, data_through: str, terms: Mapping) -> Optional[dict]:
    days = DAILY_HISTORY_DAYS if q["target"]["kind"] == REG.DAILY_LEVEL else WEEKLY_HISTORY_DAYS
    sample = list(_past_values(q, readings, data_through, days, terms.get("line")).values())
    if len(sample) < MIN_SAMPLE:
        return None
    return {**_sample_answer(q, sample, terms.get("threshold")), "days": days}


def ewma_v1(q: Mapping, readings: Mapping, data_through: str, terms: Mapping) -> Optional[dict]:
    if q["target"]["kind"] != REG.DAILY_LEVEL:
        return None  # the engine forecasts a day's level only
    floor = day(data_through, -(ENGINE_HISTORY_DAYS - 1))
    values = [v for d, v in sorted(readings.items()) if floor <= d <= data_through]
    fc = stats_core.ewma_forecast(values, horizon=lead_days(q["target"]), confidence=ENGINE_CONFIDENCE)
    if fc is None:
        return None
    lo, hi = q["bounds"]
    if q["answer"] == REG.PROBABILITY:
        sigma_h = fc["sigma"] * math.sqrt(1.0 + (fc["horizon"] - 1) * fc["alpha"] ** 2)
        z = (terms["threshold"] - fc["point"]) / sigma_h
        p = 1.0 - 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
        return {"probability": round(clamp_probability(p), 4), "n": fc["n"], "model": ENGINE_MODEL_ID}
    qs = [min(hi, max(lo, fc[k])) for k in ("lo", "point", "hi")]  # clamped to the metric's bounds, as the engine does
    return {"q10": round(qs[0], 4), "q50": round(qs[1], 4), "q90": round(qs[2], 4), "n": fc["n"], "model": ENGINE_MODEL_ID}


def zero_change(q: Mapping, readings: Mapping, data_through: str, terms: Mapping) -> Optional[dict]:
    if q["target"]["kind"] != REG.WEEKLY_CHANGE:
        return None  # "the level does not move" is a statement about a change
    past = list(_past_values(q, readings, data_through, HISTORY_DAYS, None).values())
    if len(past) < MIN_SAMPLE:
        return None
    centre = percentile(past, 0.5)
    return _sample_answer(q, [v - centre for v in past], terms.get("threshold"))


_BUILDERS = {
    REG.NOTHING_CHANGES: nothing_changes,
    REG.LAST_CHANGE_REPEATS: nothing_changes,  # the same statistic, named for what it means on a change target
    REG.ZERO_CHANGE: zero_change,
    REG.HISTORY: trailing_history,
    REG.EWMA: ewma_v1,
}


def references(q: Mapping, readings: Mapping, data_through: str, terms: Mapping) -> dict:
    """The answer of each reference that APPLIES to ``q`` (None where it could not be computed), from the metric's
    usable readings. A reference the registry does not list for the question is not in the result at all."""
    series = usable(readings, q["metric"], data_through)
    return {name: _BUILDERS[name](q, series, data_through, terms) for name in q["applicable_references"]}
