"""tests/test_monitoring_audit_windows_6747.py — WHEN a condition held, and whether the audit saw it (#6747).

DEFECT CLASS OWNED: *a condition that held between two runs, in a window the audit never looked at*.
CloudWatch evaluates an alarm on a window that slides every minute. An audit that looks at one
window, or at one fixed phase of the period, reports `pass` for a failure that fell across its edge.

The metric store here holds raw observations and aggregates them as the API does (RawCloudWatch), so
nothing in a test states what a window contains. The property test compares the audit with a
brute-force evaluation of every window ending at every minute, written here from the definition.
"""

from __future__ import annotations

import bisect
import json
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
    # Named for what it is: the daily comparison matches the alarm with it, and it is never a new failure.
    assert row["status"] == audit.HELD_OVER and row["breached"] is False and "stretches" not in row
    # The newest real datapoint decides while there is one.
    assert _row(name, {_metric(name): raw}, NIGHT)["breaching_now"] is False


def test_a_metric_delivered_most_of_a_day_late_is_still_judged():
    """S3 storage metrics are stamped midnight UTC and arrive 18 to 20 hours later. Up to
    26 hours late they are judged in full; up to 40 they are still seen, held over."""
    name = "life-platform-s3-bucket-size-high"
    threshold = CONDITIONS[name]["threshold"]
    for hours_late in (18, 20, 24, 26, 30, 36, 40):
        for big_day in (0, 1):
            raw = []
            for d in range(-5, 3):
                stamp = DAY + timedelta(days=d)
                raw.append((stamp, threshold + 1 if d == big_day else threshold - 1, stamp + timedelta(hours=hours_late)))
            runs = [MIDDAY + timedelta(hours=12 * k) for k in range(0, 6)]
            seen = _statuses(name, raw, runs, arrivals=True)
            wanted = {audit.FAIL} if hours_late <= 26 else {audit.FAIL, audit.HELD_OVER}
            assert wanted & set(seen) and audit.NO_DATA not in seen, (hours_late, big_day, seen)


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


# ── what is announced as new, over weeks of runs ───────────────────────────────


def _series_of_runs(name, raw, runs, arrivals=False):
    """The condition's row in each of `runs`, every run compared with the one before, as `run` does."""
    conditions, rows, previous = {name: CONDITIONS[name]}, [], None
    for at in runs:
        report = audit.audit(RawCloudWatch(raw, clock=at if arrivals else None), at, conditions, lambda source: False)
        row = report["checks"][registry.REPLACED[name][0]]["alarms"][name]
        report = audit.build_report(audit.aligned(at), {name: row})
        audit.compare_with_previous(report, previous, previous is not None, conditions)
        assert registry.is_critical(name) is False or report["verdict"]["new_critical"] == ([name] if row.get("new_onsets") else [])
        previous = json.loads(json.dumps(report))  # as the next run reads it back
        rows.append(row)
    return rows


def _announced(rows):
    return [(k, audit._parse(at)) for k, row in enumerate(rows) for at in row.get("new_onsets", [])]


def test_two_failures_on_a_condition_that_only_emits_on_failure_are_two():
    """Nothing is emitted between them, so the reach back spans the gap. It must not join them."""
    name = "site-api-content-filter-fallback"
    runs = [NIGHT + timedelta(hours=12 * k) for k in range(16)]
    first = NIGHT + timedelta(hours=15)
    for apart in (25, 30, 50, 70):
        raw = {_metric(name): [(first, 1), (first + timedelta(hours=apart), 1)]}
        rows = _series_of_runs(name, raw, runs)
        assert [at - first for _, at in _announced(rows)] == [timedelta(minutes=5), timedelta(hours=apart, minutes=5)], apart


def test_one_failure_reads_fail_only_while_the_rule_held():
    name = "site-api-content-filter-fallback"
    runs = [NIGHT + timedelta(hours=12 * k) for k in range(12)]
    first = NIGHT + timedelta(hours=15)
    rows = _series_of_runs(name, {_metric(name): [(first, 1)]}, runs)
    for at, row in zip(runs, rows):
        # It held for 24 hours from `first`; a run reports it while that overlaps its look-back.
        overlaps = first < at and at - timedelta(hours=registry.LOOKBACK_HOURS) < first + timedelta(hours=24)
        assert (row["status"] == audit.FAIL) is overlaps, at
    assert audit.HELD_OVER in {row["status"] for row in rows}
    assert audit.check_status({"a": {"status": audit.HELD_OVER}, "b": {"status": audit.PASS}}) == audit.HELD_OVER


def test_a_failure_that_cleared_just_before_a_run_is_announced_once():
    """The two look-backs overlap by two hours. What held inside the overlap is in both reports."""
    for name in ("life-platform-dlq-consumer-errors", "ingest-consecutive-failures-hevy", "site-api-content-filter-fallback"):
        condition = CONDITIONS[name]
        runs = [NIGHT + timedelta(hours=12 * k) for k in range(8)]
        quiet = [(NIGHT + timedelta(hours=h, minutes=7), 0) for h in range(-30, 96)]
        for minutes in (1, 30, 60, 119, 121, 124):
            cleared = runs[3] - timedelta(minutes=minutes)
            raw = {_metric(name): [*quiet, (cleared - timedelta(seconds=condition["period"]), condition["threshold"] + 1)]}
            assert len(_announced(_series_of_runs(name, raw, runs))) == 1, (name, minutes)


def test_a_failure_whose_datapoints_arrived_after_a_run_is_announced_by_the_next():
    name = "life-platform-dlq-consumer-errors"
    runs = [NIGHT + timedelta(hours=12 * k) for k in range(5)]
    for minutes in (10, 60, 110):  # it happened, and cleared, before runs[2], which could not see it
        at = runs[2] - timedelta(minutes=minutes)
        raw = {_metric(name): [(at, CONDITIONS[name]["threshold"] + 1, runs[2] + timedelta(minutes=5))]}
        assert [k for k, _ in _announced(_series_of_runs(name, raw, runs, arrivals=True))] == [3], minutes


def _rule_history(condition, raw, first, last):
    """Every stretch over which the rule held for windows ending at each minute of (first, last]: from
    the definition. The state can only change when an observation enters or leaves a period, so only
    the minutes at which one does are evaluated."""
    period, n = condition["period"], condition["evaluation_periods"]
    stats = {q["Id"]: q["MetricStat"] for q in condition["queries"] if "MetricStat" in q}
    returned = next(q for q in condition["queries"] if q["ReturnData"])
    absence = condition["treat_missing"] == "breaching"
    seen = {i: sorted((o[0].timestamp(), o[1]) for o in raw.get(metric_key(stat["Metric"]), [])) for i, stat in stats.items()}
    low, high = int(first.timestamp()), int(last.timestamp())
    moments = {low} | {(int(at) // 60 + 1) * 60 + k * period for own in seen.values() for at, _ in own for k in range(n + 1)}

    def value(end):
        terms = {}
        for i, own in seen.items():
            inside = [v for _, v in own[bisect.bisect_left(own, (end - period,)) : bisect.bisect_left(own, (end,))]]
            terms[i] = statistic(stats[i]["Stat"], inside) if inside else None
        return evaluate_expression(returned["Expression"], terms) if "Expression" in returned else terms[returned["Id"]]

    def breaks(v):
        if v is None:
            return absence
        over = v > condition["threshold"] if condition["comparison"].startswith("Greater") else v < condition["threshold"]
        return over or (condition["comparison"].endswith("OrEqualToThreshold") and v == condition["threshold"])

    stretches, holding = [], False
    for end in sorted(m for m in moments if low <= m <= high):
        holds = sum(breaks(value(end - k * period)) for k in range(n)) >= condition["datapoints_to_alarm"]
        if holds and not holding:
            stretches.append([end, high + 60])
        elif holding and not holds:
            stretches[-1][1] = end  # the first minute at which it no longer held
        holding = holds
    return stretches


def _observations(rng, condition, stat, first, last, late):
    """Weeks of observations for one metric, in spells: quiet, breaching or silent, each shorter or
    longer than the rule needs. Half the histories emit only when something is wrong."""
    period, whole, threshold = condition["period"], condition["period"] * condition["evaluation_periods"], condition["threshold"]
    less, absence = condition["comparison"].startswith("Less"), condition["treat_missing"] == "breaching"
    good = threshold + 1 if less else threshold * rng.choice((0, 0.5, 0.9))
    bad = threshold - 1 if less else threshold + 1
    only_failures = not absence and rng.random() < 0.5
    raw, at = [], first
    while at < last:
        kind = rng.choice(("quiet", "silent", "breaching"))
        stop = at + timedelta(seconds=rng.choice((0.3, 1.1, 1.6)) * max(whole, 2400) + rng.choice((300, 5000, 40000)))
        every = period * rng.choice((0.3, 0.9)) if stat != "SampleCount" else period / (2 * threshold)
        every = every if kind == "breaching" and whole > period else max(every, 1200)
        if kind == "breaching" and only_failures:  # one to five of them, then nothing
            raw += [(at + timedelta(seconds=rng.uniform(0, period)), rng.choice((threshold, bad))) for _ in range(rng.choice((1, 2, 5)))]
        while kind != "silent" and not only_failures and at < stop:
            raw.append((at, bad if kind == "breaching" else good))
            at += timedelta(seconds=every * rng.uniform(0.9, 1.1))
        at = max(at, stop)
    if late:
        raw = [(at, v, at + timedelta(minutes=rng.choice((0, 1, 30, 110)))) for at, v in raw]
    return sorted(raw)


def _announcement_offenders(name, rng, late=False, together=False):
    """(what is wrong, how many true onsets were checked) for one random history of one condition."""
    condition = CONDITIONS[name]
    weeks = 6 if condition["period"] * condition["evaluation_periods"] > 3 * 86400 else 3
    start = NIGHT - timedelta(days=2)
    runs = [start + timedelta(hours=12 * k, minutes=rng.choice((0, 0, 1, 4))) for k in range(weeks * 14)]
    runs = [at + timedelta(hours=1 if k > weeks * 7 and not late else 0) for k, at in enumerate(runs)]  # the night the clock goes back
    lead = timedelta(seconds=condition["period"] * (condition["evaluation_periods"] + 2))
    stats = {metric_key(q["MetricStat"]["Metric"]): q["MetricStat"]["Stat"] for q in condition["queries"] if "MetricStat" in q}
    raw = {key: _observations(rng, condition, stat, start - lead, runs[-1], late) for key, stat in stats.items()}
    if together:  # an expression over two metrics that go wrong at the same time
        raw = dict.fromkeys(raw, next(iter(raw.values())))
    begun, over = int(audit.aligned(runs[0]).timestamp()), int(audit.aligned(runs[-1]).timestamp())
    history = _rule_history(condition, raw, runs[0] - timedelta(hours=registry.LOOKBACK_HOURS), audit.aligned(runs[-1]))
    told = [(k, int(at.timestamp())) for k, at in _announced(_series_of_runs(name, raw, runs, arrivals=late))]
    over -= 7200 if late else 0  # a datapoint that arrives after the last run is the next one's
    step, spot = audit.grid_of(condition).step, audit.blind_spot_seconds(condition)
    wrong, checked = [], 0
    for k, at in told:
        if not any(a <= at < (b if late else a + step) for a, b in history):
            wrong.append(
                f"{name}: run {k} announced {audit._iso(utc(1970, 1, 1) + timedelta(seconds=at))}, where the rule did not begin to hold"
            )
    for index, (a, b) in enumerate(history):
        cleared_before = a - history[index - 1][1] if index else step
        cleared_after = history[index + 1][0] - b if index + 1 < len(history) else step
        if a <= begun or b - a < spot or a + spot > over or min(cleared_before, cleared_after) < step:
            continue  # the first run's baseline, or shorter than the stated blind spot
        checked += 1
        telling = {k for k, at in told if a <= at < b}
        if late and telling:  # datapoints still on their way can split what stands, for the alarm too
            telling = {k for k, at in told if a <= at < b and (k == min(telling) or at < int(runs[k].timestamp()) - 7200)}
        if len(telling) != 1 or (not late and sum(a <= at < b for _, at in told) != 1):
            wrong.append(f"{name}: held {(b - a) // 60} min, announced by runs {sorted(telling)}")
    return wrong, checked


def test_every_real_transition_is_announced_exactly_once():
    """For every rule shape the stacks declare, over weeks of runs: no missed onset, no duplicate."""
    rng = random.Random(67471)
    offenders, unexercised, total = [], [], 0
    for name in _shapes():
        checked = 0
        for case in range(12):
            if case >= 2 and checked >= 3:
                break  # few transitions fit in one history of a week-long window: those shapes get more
            wrong, count = _announcement_offenders(name, rng, together=case % 2 == 1)
            offenders, checked = offenders + wrong, checked + count
        total += checked
        if not checked:
            unexercised.append(name)
    assert not offenders, "\n".join(offenders)
    assert not unexercised and total >= 300, (unexercised, total)


def test_every_transition_is_announced_once_when_datapoints_arrive_late():
    """Up to 110 minutes late, which the two-hour overlap of two look-backs covers. (On the one night a year
    that runs are 13 hours apart the overlap is an hour.)"""
    rng = random.Random(67472)
    offenders, total = [], 0
    for name in _shapes():
        condition = CONDITIONS[name]
        if (
            condition["treat_missing"] == "breaching"
            or not condition["comparison"].startswith("Greater")
            or not audit.grid_of(condition).rolled
        ):
            continue  # a late datapoint can end such a rule, or lower a percentile: the early reading was true when made
        wrong, count = _announcement_offenders(name, rng, late=True)
        offenders, total = offenders + wrong, total + count
    assert not offenders, "\n".join(offenders)
    assert total >= 50, total
