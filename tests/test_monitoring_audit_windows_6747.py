"""tests/test_monitoring_audit_windows_6747.py — WHEN a condition held, and whether the audit saw it (#6747).

DEFECT CLASS OWNED: *a condition that held between two runs, in a window the audit never looked at*.
CloudWatch evaluates an alarm on a window that slides every minute. An audit that looks at one
window, or at one fixed phase of the period, reports `pass` for a failure that fell across its edge.

The metric store here holds raw observations and aggregates them as the API does (RawCloudWatch), so
nothing in a test states what a window contains. The property test compares the audit with a
brute-force evaluation of every window ending at every minute, written here from the definition.
"""

from __future__ import annotations

import pathlib
import random
import sys
from datetime import timedelta

ROOT = pathlib.Path(__file__).resolve().parent.parent
for _p in (str(ROOT / "lambdas"), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fakes_monitoring_6747 import RawCloudWatch, evaluate_expression, metric_key, statistic, utc  # noqa: E402
from operational import (
    monitoring_audit as audit,  # noqa: E402
    monitoring_audit_registry as registry,  # noqa: E402
)

CONDITIONS = audit.load_conditions()
DAY = utc(2031, 3, 4)  # midnight on the schedules' own clock
MIDDAY, NIGHT = DAY + timedelta(hours=11, minutes=45), DAY + timedelta(hours=23, minutes=45)
RUNS = [MIDDAY - timedelta(hours=12), MIDDAY, NIGHT, MIDDAY + timedelta(days=1), NIGHT + timedelta(days=1)]


def _metric(name, index=0):
    stats = [q["MetricStat"]["Metric"] for q in CONDITIONS[name]["queries"] if "MetricStat" in q]
    return metric_key(stats[index])


def _row(name, raw, run, arrivals=False):
    conditions = {name: CONDITIONS[name]}
    report = audit.audit(RawCloudWatch(raw, clock=run if arrivals else None), run, conditions, lambda source: False)
    return report["checks"][registry.REPLACED[name][0]]["alarms"][name]


def _statuses(name, observations, runs=RUNS, **kwargs):
    return [_row(name, {_metric(name): observations}, run, **kwargs)["status"] for run in runs]


# ── the shapes that were missed ────────────────────────────────────────────────


def test_a_daily_job_that_ran_an_hour_and_a_half_late_is_reported():
    name = "daily-brief-no-invocations-24h"
    brief = DAY + timedelta(hours=9)
    on_time = [(brief + timedelta(days=d, seconds=s), 1) for d, s in ((-2, 20), (-1, 41), (0, 3), (1, 55))]
    assert _statuses(name, on_time) == [audit.PASS] * 5  # a minute's jitter is not a missed job
    late = [*on_time[:2], (brief + timedelta(hours=1, minutes=30), 1), (brief + timedelta(days=1, hours=1, minutes=30), 1)]
    assert _statuses(name, late)[1] == audit.FAIL


def test_failures_split_around_a_run_add_up():
    name = "slo-ai-coaching-success"  # three or more in 24 hours
    assert CONDITIONS[name]["threshold"] == 3
    split = [(MIDDAY - timedelta(hours=20), 1), (MIDDAY - timedelta(hours=1), 1), (MIDDAY + timedelta(hours=2), 1)]
    assert _statuses(name, split, RUNS[:4]) == [audit.PASS, audit.PASS, audit.FAIL, audit.PASS]
    apart = [(MIDDAY - timedelta(hours=20), 1), (MIDDAY - timedelta(hours=1), 1), (MIDDAY + timedelta(hours=6), 1)]
    assert audit.FAIL not in _statuses(name, apart)  # never three within 24 hours


def test_throttles_split_across_a_bucket_edge_add_up():
    name = "site-api-throttles"
    condition = CONDITIONS[name]
    each = int(condition["threshold"]) - 1
    edge = MIDDAY - timedelta(hours=3)  # a multiple of the period before the run: a fixed bucket's edge
    raw = [(edge - timedelta(minutes=2), each), (edge + timedelta(minutes=2), each)]
    assert _statuses(name, raw)[1] == audit.FAIL
    far = [(edge - timedelta(minutes=10), each), (edge + timedelta(minutes=10), each)]
    assert _statuses(name, far)[1] == audit.PASS  # never within one period


def test_a_slow_burst_across_a_bucket_edge_is_seen_by_the_percentile():
    """The live miss of a five-minute p95: the fixed buckets dilute the slow calls, a shifted one does not."""
    name = "site-api-p95-latency-high"
    condition = CONDITIONS[name]
    assert condition["period"] == 300 and condition["evaluation_periods"] == 1
    edge = MIDDAY - timedelta(hours=2)
    slow = [(edge + timedelta(minutes=m), 9000) for m in (-1, 0)]
    fast = [(edge + timedelta(minutes=m, seconds=s), 50) for m in (-5, -4, 2, 3) for s in range(0, 60, 2)]
    fast += [(edge + timedelta(minutes=m, seconds=s), 50) for m in (-3, -2, 1) for s in range(0, 50, 10)]
    raw = {_metric(name): slow + fast}
    fixed = [
        statistic("p95", [v for at, v in raw[_metric(name)] if edge + timedelta(minutes=m) <= at < edge + timedelta(minutes=m + 5)])
        for m in (-5, 0)
    ]
    assert all(value < condition["threshold"] for value in fixed)  # what one phase sees
    assert _row(name, raw, MIDDAY)["status"] == audit.FAIL


def test_an_alarm_that_reached_back_to_the_day_before_is_matched():
    """The live miss of predraft-not-committable, in its own shape: 1 on one day, 0 two hours earlier
    the next day, nothing by then on the third. With no datapoint in the current 24 hours CloudWatch
    evaluated the 24 before them, where the 1 was."""
    name = "predraft-not-committable"
    noon = DAY + timedelta(hours=12, minutes=1)
    raw = [(noon - timedelta(days=2), 1), (noon - timedelta(days=1, hours=2), 0), (noon, 0)]
    row = _row(name, {_metric(name): raw}, MIDDAY + timedelta(minutes=5))
    assert row["status"] == audit.FAIL
    assert row["first_breach_at"] == audit._iso(DAY + timedelta(hours=10, minutes=5))  # when the 0 left the window
    assert row["onset_before_window"] is True  # an old datapoint seen again is not a new failure
    # The newest real datapoint decides while there is one.
    assert _row(name, {_metric(name): raw}, NIGHT)["breaching_now"] is False


def test_a_metric_delivered_most_of_a_day_late_is_still_judged():
    """S3 storage metrics are stamped midnight UTC and arrive 18 to 20 hours later; twice that is still seen."""
    name = "life-platform-s3-bucket-size-high"
    threshold = CONDITIONS[name]["threshold"]
    for hours_late in (18, 20, 30, 36, 40):
        for big_day in (0, 1):
            raw = []
            for d in range(-5, 3):
                stamp = DAY + timedelta(days=d)
                raw.append((stamp, threshold + 1 if d == big_day else threshold - 1, stamp + timedelta(hours=hours_late)))
            runs = [MIDDAY + timedelta(hours=12 * k) for k in range(0, 6)]
            seen = _statuses(name, raw, runs, arrivals=True)
            assert audit.FAIL in seen and audit.NO_DATA not in seen, (hours_late, big_day, seen)


def test_every_aws_metric_is_one_whose_delivery_was_measured():
    """A metric that arrives days late would be judged on nothing. These arrive in minutes, except
    S3's, which the test above covers."""
    measured = {"AWS/Lambda", "AWS/SQS", "AWS/DynamoDB", "AWS/S3"}
    used = {q["MetricStat"]["Metric"]["Namespace"] for c in CONDITIONS.values() for q in c["queries"] if "MetricStat" in q}
    unknown = {space for space in used if space.startswith("AWS/")} - measured
    assert not unknown, f"{sorted(unknown)}: measure how late these arrive and cover it in the test above"


# ── the stated blind spot ──────────────────────────────────────────────────────


def test_every_condition_above_five_minutes_of_blind_spot_is_listed_by_name():
    longer = {name for name, c in CONDITIONS.items() if audit.blind_spot_seconds(c) > audit.LISTED_BLIND_SPOT_SECONDS}
    absence = {name for name, c in CONDITIONS.items() if c["treat_missing"] == "breaching"}
    assert longer - absence == {
        "board-verdict-silence-7d",
        "daily-brief-duration-high",
        "life-platform-inbound-auth-gate-bypassed",
        "mcp-server-duration-high",
        "mcp-tool-duration-manage-hevy-routine",
        "mcp-tool-duration-plan-next-session",
    }
    assert {audit.blind_spot_seconds(CONDITIONS[name]) for name in longer} == {1800}
    assert not {n for n in longer - absence if registry.is_critical(n)}
    report = audit.audit(RawCloudWatch({}), MIDDAY, CONDITIONS, lambda source: False)
    assert report["blind_spot_seconds"]["longer"] == {name: 1800 for name in sorted(longer)}


# ── against a brute-force rolling evaluation ───────────────────────────────────


def _brute_force(condition, raw, run):
    """Whether the rule held, for the window ending at every minute of the span: from the definition."""
    period, n = timedelta(seconds=condition["period"]), condition["evaluation_periods"]
    stats = {q["Id"]: q["MetricStat"] for q in condition["queries"] if "MetricStat" in q}
    returned = next(q for q in condition["queries"] if q["ReturnData"])
    breaks = {"Gre": lambda v: v > condition["threshold"], "Les": lambda v: v < condition["threshold"]}[condition["comparison"][:3]]
    at_edge = condition["comparison"].endswith("OrEqualToThreshold")
    absence = condition["treat_missing"] == "breaching"

    def value(end):
        terms = {}
        for i, stat in stats.items():
            inside = [v for at, v in raw.get(metric_key(stat["Metric"]), []) if end - period <= at < end]
            terms[i] = statistic(stat["Stat"], inside) if inside else None
        return evaluate_expression(returned["Expression"], terms) if "Expression" in returned else terms[returned["Id"]]

    held, end = [], run - timedelta(seconds=registry.LOOKBACK_HOURS * 3600)
    while end <= run:
        window = [value(end - k * period) for k in range(n)]  # newest first
        if not absence and None in window:  # the newest N real values, up to two periods further back
            window = [v for v in [*window, value(end - n * period), value(end - (n + 1) * period)] if v is not None][:n]
        bad = [(v is None and absence) or (v is not None and (breaks(v) or (at_edge and v == condition["threshold"]))) for v in window]
        held.append((end, sum(bad) >= condition["datapoints_to_alarm"]))
        end += timedelta(minutes=1)
    return held


def _shapes():
    """One condition for every distinct rule shape the stacks declare."""
    out = {}
    for name, c in sorted(CONDITIONS.items()):
        stats = tuple(q["MetricStat"]["Stat"] for q in c["queries"] if "MetricStat" in q)
        expression = next((q["Expression"] for q in c["queries"] if "Expression" in q), "")
        key = (c["period"], c["evaluation_periods"], c["treat_missing"], c["comparison"], stats, expression)
        out.setdefault(key, name)
    return sorted(out.values())


def test_the_audit_agrees_with_a_brute_force_rolling_evaluation():
    """Complete: whatever held for at least the stated blind spot is found. Sound: nothing else is."""
    rng = random.Random(6747)
    offenders, found, quiet = [], 0, 0
    shapes = _shapes()
    assert len(shapes) >= 25
    for name in shapes:
        condition = CONDITIONS[name]
        minutes = (registry.LOOKBACK_HOURS * 3600 + audit.periods_of(condition) * condition["period"]) // 60
        keys = [metric_key(q["MetricStat"]["Metric"]) for q in condition["queries"] if "MetricStat" in q]
        threshold = condition["threshold"]
        for case in range(6):
            raw = {}
            for key in keys:
                near = rng.randrange(0, minutes)
                spread = [rng.randrange(0, minutes) for _ in range(rng.choice((0, 2, 8, 20)))]
                cluster = [
                    min(minutes - 1, near + rng.randrange(0, max(2, condition["period"] // 60))) for _ in range(rng.choice((0, 3, 6)))
                ]
                raw[key] = [
                    (
                        MIDDAY - timedelta(minutes=m, seconds=-rng.randrange(0, 60)),
                        rng.choice((0, threshold / 2, threshold * 0.9, threshold, threshold + 1)),
                    )
                    for m in (x + 1 for x in spread + cluster)
                ]
            held = _brute_force(condition, raw, MIDDAY)
            longest = run = 0
            for _, holds in held:
                run = run + 1 if holds else 0
                longest = max(longest, run)
            row = _row(name, raw, MIDDAY)
            breached = row["breached"]
            found, quiet = found + breached, quiet + (not breached)
            if longest * 60 >= audit.blind_spot_seconds(condition) and not breached:
                offenders.append(f"{name} case {case}: held for {longest} min and was not reported")
            if breached and not dict((audit._iso(end), holds) for end, holds in held)[row["first_breach_at"]]:
                offenders.append(f"{name} case {case}: reported from {row['first_breach_at']}, when the rule did not hold")
    assert not offenders, "\n".join(offenders)
    assert found >= 40 and quiet >= 20, (found, quiet)  # both sides were exercised
