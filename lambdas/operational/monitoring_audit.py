"""monitoring_audit.py — the consolidated deterministic monitoring audit (#6747). REPORT-ONLY.

One run evaluates, from the metric store, the condition of every alarm the registry maps to a
check (monitoring_audit_registry.REPLACED), groups the results under the registry's stable
check ids, and writes a report. It makes no model call, changes no alarm, and sends nothing:
its outputs are a JSON report under `monitoring-audit/runs/`, `[AUDIT]` log lines, and one EMF
summary line in the LifePlatform/MonitoringAudit namespace. That prefix is outside everything
the bucket policy or the site serves publicly.

HOW A CONDITION IS EVALUATED
  monitoring_audit_specs.json carries, per alarm, the GetMetricData queries that return the
  alarm's series and its M-of-N threshold rule. It is generated from the synthesized CDK
  templates (deploy/check_monitoring_profile.py), never hand-edited, so the audit evaluates the
  definition the stack declares. CloudWatch evaluates an alarm on a window that slides forward
  every minute. A run therefore applies the rule to windows that end at every STEP of the
  look-back, not to one window or to one fixed phase of the period:

    Sum, SampleCount, Minimum, Maximum   the series is read at a fine base period and re-aggregated
                                         into the alarm's own period ending at each step. Step:
                                         60 s for periods up to an hour, 300 s above it.
    a percentile or a metric expression  cannot be re-aggregated. The query is repeated with its
                                         time range shifted by one step at a time. Step: 60 s for
                                         periods up to an hour, 1800 s above it.

  A condition that held at any of those steps is `fail`, so one that began and cleared between two
  runs is still reported. The report lists each stretch of steps over which it held.

THE BLIND SPOT, STATED
  A condition can be missed only if it held for less than its step (`blind_spot_seconds`; the
  report lists by name every condition whose figure is above 300 s). Three rules go with it:
    absence   a rule that treats missing data as breaching must hold for ABSENCE_GRACE_SECONDS
              before it is a finding. A daily job that runs a few minutes later than yesterday
              leaves a gap of those minutes in a sliding 24-hour window; that is not a missed job.
    reach     when the current window lacks datapoints, CloudWatch can evaluate the most recent real
              ones from up to REACH_BACK_PERIODS before it, so an alarm can hold, or even fire, on
              an older datapoint (read off live alarm histories; it does not do so every time). A
              condition that holds only that way is `held_over`, never `fail`: it explains an alarm
              that is red, and it takes no part in deciding what is new.
              Absence rules do not reach back: the audit reports those earlier than the alarm.
    delivery  some AWS metrics arrive long after their own timestamp (S3 storage metrics 18 to 20
              hours). A daily datapoint that arrives up to 26 hours late is judged in full; up to
              40 hours late it is still seen, as `held_over`.

  This is a re-implementation of the alarm rule, not the alarm. The daily comparison
  (monitoring_audit_compare.py) is what measures the agreement.

NO DATA IS NOT A PASS
  `pass` means datapoints were read and the rule did not hold. A condition with no datapoint in
  the whole span is `fail` when its rule treats missing data as breaching, and otherwise
  `no_data`: named in the verdict, never counted as a pass. A series the metric store did not
  answer for, or answered only in part, is `error`.

COMPLETE, OR NOT
  `RunCompleted` is 1 only for a run that read what it was there to read: every critical condition
  readable, at most MAX_UNREADABLE_ROUTINE routine ones not, no condition unreadable that the
  previous run could not read either, and no check left with nothing readable. Otherwise it is 0,
  which the heartbeat counts as no run, and the report says why.

NEW, OR STANDING
  `NewCriticalFailCount` counts the critical conditions that began failing (or became unreadable)
  since the previous stored report; it is what the audit-failed alarm reads, so a red that stands for
  weeks cannot hold that alarm and hide the next one. A stretch is new unless the previous report
  lists it too, so one that cleared before that run is not announced twice, and one whose datapoints
  arrived after that run is announced by this one (up to 2 hours late; 1 hour on the night runs are
  13 hours apart). Standing ones stay in every report. The
  first run ever has nothing to compare with: it is the baseline, and counts none as new. If
  earlier reports exist but the newest cannot be read, every failing critical counts as new.

PAUSED IS NOT FAILED
  A condition whose feature is intentionally off reports `paused`, whatever its data says: a
  source the source registry marks paused, or a function whose every schedule is disabled.

The handler entry is `run(event, ...)`, reached through monitoring_audit_entry.audit_mode (the
decorator on the QA smoke handler) only for an event whose `mode` is the registry's
AUDIT_EVENT_MODE. Every other invocation of that function is untouched.

SYNTHETIC RUNS
  An audit event carrying `synthetic` evaluates FIXTURE observations for the conditions it names
  and reads nothing from the metric store:

    {"mode": "monitoring_audit", "synthetic": {
        "id": "stale-source",                          required; names the report
        "observe": {"slo-source-freshness": [3]},      alarm -> trailing datapoints, oldest first;
                                                       [] is no data, null one missing period,
                                                       "unreadable" a failed read
        "paused_sources": ["whoop"],                   these sources count as paused, for this run
        "emit_verdict": false}}                        true also writes the new-critical count,
                                                       the one way to drive the audit-failed alarm

  The report and every log line are tagged SYNTHETIC, it is stored under
  `monitoring-audit/synthetic/`, and the comparison neither runs on it nor reads it. It never
  writes the heartbeat metric, so it cannot stand in for a missed run. A malformed request
  raises; it never falls through to a real run.
"""

from __future__ import annotations

import bisect
import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

from common import metric_namespaces

from operational import monitoring_audit_registry as registry

SPECS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "monitoring_audit_specs.json")
REPORT_SCHEMA = "monitoring_audit/1"
REPORT_PREFIX = "monitoring-audit/"
RUNS_PREFIX = REPORT_PREFIX + "runs/"
#: Synthetic reports live outside RUNS_PREFIX, which is the only place the comparison reads.
SYNTHETIC_PREFIX = REPORT_PREFIX + "synthetic/"
SYNTHETIC_TAG = "SYNTHETIC"
UNREADABLE = "unreadable"

PASS, FAIL, HELD_OVER, PAUSED, ERROR, NO_DATA = "pass", "fail", "held_over", "paused", "error", "no_data"
STATUSES = (PASS, FAIL, HELD_OVER, PAUSED, ERROR, NO_DATA)

#: GetMetricData takes at most 500 queries a call; stay well under it.
MAX_QUERIES_PER_CALL = 400
#: Run times are floored to this so period buckets line up from one run to the next.
ALIGN_SECONDS = 300

#: Statistics whose value over a period is computable from finer periods, and how.
_ROLL_UP = {"Sum": sum, "SampleCount": sum, "Minimum": min, "Maximum": max}
#: CloudWatch evaluates alarms, and stores standard metrics, at one-minute grain.
MINUTE = 60
HOUR = 3600
BASE_SECONDS_LONG = 300
SHIFT_SECONDS_LONG = 1800
#: How long an absence must hold before it is a finding (see THE BLIND SPOT).
ABSENCE_GRACE_SECONDS = 1800
#: Periods before the window that are consulted when it lacks datapoints.
REACH_BACK_PERIODS = 2
#: Above this, a condition's blind spot is listed by name in the report.
LISTED_BLIND_SPOT_SECONDS = 300
#: Routine conditions a run may fail to read and still count as completed: a stray series, about
#: 2% of them. A failed call that takes out a group of conditions is over it.
MAX_UNREADABLE_ROUTINE = 2

_BREACH = {
    "GreaterThanOrEqualToThreshold": lambda v, t: v >= t,
    "GreaterThanThreshold": lambda v, t: v > t,
    "LessThanThreshold": lambda v, t: v < t,
    "LessThanOrEqualToThreshold": lambda v, t: v <= t,
}


def is_audit_event(event) -> bool:
    return isinstance(event, dict) and event.get("mode") == registry.AUDIT_EVENT_MODE


def load_conditions(path: str = SPECS_FILE) -> dict[str, dict]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)["conditions"]


def aligned(now: datetime) -> datetime:
    """`now` floored to ALIGN_SECONDS, in UTC."""
    epoch = int(now.astimezone(timezone.utc).timestamp())
    return datetime.fromtimestamp(epoch - epoch % ALIGN_SECONDS, tz=timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


# ── the rule ───────────────────────────────────────────────────────────────────


class Grid(NamedTuple):
    """How a condition's series is read and how far apart its window ends are (seconds)."""

    rolled: bool  # True: read at `step` and re-aggregated; False: each value covers a whole period
    step: int


def _returned(condition: dict) -> dict:
    return next(q for q in condition["queries"] if q["Id"] == condition["return_id"])


def grid_of(condition: dict, floor: int = MINUTE) -> Grid:
    """`floor` is the finest grain the metric store still holds (one minute for 15 days, then 300 s)."""
    period, query = condition["period"], _returned(condition)
    if "MetricStat" in query and query["MetricStat"]["Stat"] in _ROLL_UP:
        return Grid(True, max(MINUTE if period <= HOUR else BASE_SECONDS_LONG, floor))
    return Grid(False, max(MINUTE if period <= HOUR else SHIFT_SECONDS_LONG, floor))


def blind_spot_seconds(condition: dict) -> int:
    """The longest a condition can hold and still be missed by a run whose look-back covers it."""
    step = grid_of(condition).step
    return max(step, ABSENCE_GRACE_SECONDS) if condition["treat_missing"] == "breaching" else step


def periods_of(condition: dict) -> int:
    """Periods each window reads: the rule's N, plus the reach-back where it applies."""
    return condition["evaluation_periods"] + (0 if condition["treat_missing"] == "breaching" else REACH_BACK_PERIODS)


def window_state(window: list, condition: dict) -> str:
    """The rule applied to one window of N datapoints (None = no datapoint): `alarm`, `ok`,
    or `no_data` (nothing to evaluate and missing data is neither breaching nor not)."""
    breach = _BREACH[condition["comparison"]]
    missing = condition["treat_missing"]
    present = [v for v in window if v is not None]
    breaching = sum(1 for v in present if breach(v, condition["threshold"]))
    if missing == "breaching":
        breaching += len(window) - len(present)
    elif missing in ("missing", "ignore") and not present:
        return "no_data"
    return "alarm" if breaching >= condition["datapoints_to_alarm"] else "ok"


def reaches_back(values: list, condition: dict) -> bool:
    """Whether the rule holds only on older datapoints. `values` is one window's periods, oldest
    first, with the reach-back periods in front; the window itself must lack datapoints."""
    n = condition["evaluation_periods"]
    if len(values) == n or None not in values[-n:] or window_state(values[-n:], condition) == "alarm":
        return False
    real = [value for value in values if value is not None][-n:]
    return len(real) == n and window_state(real, condition) == "alarm"


def _rolled(points: dict, condition: dict, ends: set[int]) -> dict[int, float]:
    """Base-period `points` re-aggregated into the period that ends at each of `ends`."""
    stamps = sorted(points)
    values = [points[stamp] for stamp in stamps]
    roll_up = _ROLL_UP[_returned(condition)["MetricStat"]["Stat"]]
    out = {}
    for end in ends:
        low, high = bisect.bisect_left(stamps, end - condition["period"]), bisect.bisect_left(stamps, end)
        if low < high:
            out[end] = roll_up(values[low:high])
    return out


def evaluate(
    condition: dict, points: dict, end: datetime, lookback_hours: float = registry.LOOKBACK_HOURS, grid: Grid | None = None
) -> dict:
    """The condition over every window that ends in the look-back: whether it holds now, whether it
    held at all, every stretch of windows over which it held (first and last window end), whether it
    held only by reach back, and how many datapoints were read. `points` is {start of the period
    each value covers: value}."""
    grid = grid or grid_of(condition)
    period, last = condition["period"], int(end.timestamp())
    steps = int(lookback_hours * HOUR) // grid.step
    ends = [last - back * grid.step for back in range(steps, -1, -1)]  # oldest first
    reach = [back * period for back in range(periods_of(condition) - 1, -1, -1)]
    by_end = _rolled(points, condition, {e - r for e in ends for r in reach}) if grid.rolled else {s + period: v for s, v in points.items()}
    windows = [[by_end.get(e - r) for r in reach] for e in ends]
    held = [window_state(window[-condition["evaluation_periods"] :], condition) == "alarm" for window in windows]

    need = ABSENCE_GRACE_SECONDS if condition["treat_missing"] == "breaching" else 0
    stretches: list[tuple[int, int]] = []  # index of the first and the last step of each
    for index, holds in enumerate(held):
        if holds and index and held[index - 1]:
            stretches[-1] = (stretches[-1][0], index)
        elif holds:
            stretches.append((index, index))
    stretches = [(a, b) for a, b in stretches if (b - a + 1) * grid.step >= need]
    out: dict = {"breaching_now": bool(stretches) and stretches[-1][1] == steps, "breached": bool(stretches), "datapoints": len(points)}
    if stretches:
        at = [_iso(datetime.fromtimestamp(e, tz=timezone.utc)) for e in ends]
        out["first_breach_at"] = at[stretches[0][0]]
        out["stretches"] = [[at[a], at[b]] for a, b in stretches]
        out["look_back_from"] = at[0]
    else:
        out["held_over"] = any(reaches_back(window, condition) for window in windows)
    return out


# ── pause ──────────────────────────────────────────────────────────────────────


def _source_paused(source: str) -> bool:
    from ingestion.source_registry import SOURCE_REGISTRY

    return bool(SOURCE_REGISTRY.get(source, {}).get("paused"))


def paused_reason(condition: dict, source_paused=_source_paused) -> str | None:
    """Why this condition's feature is intentionally off, or None when it is live."""
    facet = condition.get("pause") or {}
    if "source" in facet and source_paused(facet["source"]):
        return f"source {facet['source']} is paused in the source registry"
    if "schedule_disabled" in facet:
        return f"every schedule of {facet['schedule_disabled']} is disabled in the schedule table"
    return None


# ── reading the metric store ───────────────────────────────────────────────────


def _qualified(alarm_index: int, condition: dict) -> tuple[list[dict], str]:
    """One alarm's queries with ids made unique for a shared call (expressions rewritten to
    match), and the id of its returned series."""
    prefix = f"q{alarm_index}_"
    ids = [q["Id"] for q in condition["queries"]]
    out = []
    for query in condition["queries"]:
        item = dict(query, Id=prefix + query["Id"])
        if "Expression" in item:
            expression = item["Expression"]
            for original in sorted(ids, key=len, reverse=True):
                expression = re.sub(rf"\b{re.escape(original)}\b", prefix + original, expression)
            item["Expression"] = expression
        out.append(item)
    return out, prefix + condition["return_id"]


def _shifted(condition: dict, grid: Grid, lookback_hours: float) -> list[int]:
    """The shifts, in seconds before the run, at which a query that cannot be re-aggregated is read.
    Each read returns every window of its own phase, so one period's worth of shifts is enough."""
    return list(range(0, min(condition["period"], int(lookback_hours * HOUR) + grid.step), grid.step))


def plan(conditions: dict[str, dict], end: datetime, lookback_hours: float = registry.LOOKBACK_HOURS, floor: int = MINUTE) -> list[dict]:
    """The GetMetricData calls for one run. Conditions that share a time range share calls, chunked
    under the per-call query limit; each call maps the ids it returns to their alarms."""
    span = int(lookback_hours * HOUR)
    ranges: dict[tuple[int, int], list[tuple[str, dict]]] = {}
    for name in sorted(conditions):
        condition = conditions[name]
        grid = grid_of(condition, floor)
        period, periods = condition["period"], periods_of(condition)
        if grid.rolled:
            fine = [dict(q, MetricStat=dict(q["MetricStat"], Period=grid.step)) for q in condition["queries"]]
            ranges.setdefault((span + periods * period, 0), []).append((name, dict(condition, queries=fine)))
            continue
        for shift in _shifted(condition, grid, lookback_hours):
            slides = (span - shift) // period + 1
            ranges.setdefault(((slides + periods - 1) * period + shift, shift), []).append((name, condition))
    calls: list[dict] = []
    index = 0
    for (start, stop), members in sorted(ranges.items()):
        new = {"start": end - timedelta(seconds=start), "end": end - timedelta(seconds=stop)}
        call: dict = {**new, "queries": [], "returns": {}}
        for name, condition in members:
            queries, returned = _qualified(index, condition)
            index += 1
            if call["queries"] and len(call["queries"]) + len(queries) > MAX_QUERIES_PER_CALL:
                calls.append(call)
                call = {**new, "queries": [], "returns": {}}
            call["queries"] += queries
            call["returns"][returned] = name
        calls.append(call)
    return calls


def reads_of(calls: list[dict]) -> dict[str, int]:
    """What a run asks of the metric store. GetMetricData is charged per metric requested."""
    return {"calls": len(calls), "metrics_requested": sum(1 for call in calls for q in call["queries"] if "MetricStat" in q)}


def fetch(cloudwatch, calls: list[dict]) -> tuple[dict[str, dict], dict[str, str]]:
    """Run the planned calls. Returns (alarm -> {epoch: value}, alarm -> error text). A call
    that raises costs only its own alarms, and a series that is absent from the response or was
    not returned in full is an error too: none of them can read as a pass."""
    series: dict[str, dict] = {}
    errors: dict[str, str] = {}
    for call in calls:
        status: dict[str, str] = {}
        try:
            token = None
            while True:
                kwargs = {
                    "MetricDataQueries": call["queries"],
                    "StartTime": call["start"],
                    "EndTime": call["end"],
                    "ScanBy": "TimestampAscending",
                }
                if token:
                    kwargs["NextToken"] = token
                page = cloudwatch.get_metric_data(**kwargs)
                for result in page.get("MetricDataResults", []):
                    name = call["returns"].get(result.get("Id"))
                    if name is None:
                        continue
                    status[name] = result.get("StatusCode", "")  # PartialData until the page that completes it
                    points = series.setdefault(name, {})
                    for stamp, value in zip(result.get("Timestamps", []), result.get("Values", [])):
                        points[int(stamp.timestamp())] = float(value)
                token = page.get("NextToken")
                if not token:
                    break
            for name in call["returns"].values():
                if name not in status:
                    errors[name] = "GetMetricData returned no result for this series"
                elif status[name] != "Complete":
                    errors[name] = f"GetMetricData returned {status[name] or 'no status'} for this series"
        except Exception as exc:  # noqa: BLE001 — fault isolation: one failed call is N error rows, not a dead run
            for name in call["returns"].values():
                errors[name] = f"GetMetricData failed: {type(exc).__name__}: {exc}"[:300]
    return series, errors


# ── the report ─────────────────────────────────────────────────────────────────


def row_of(
    name: str,
    condition: dict,
    points: dict | None,
    error: str | None,
    end: datetime,
    source_paused=_source_paused,
    grid: Grid | None = None,
) -> dict:
    """One alarm's result. Paused outranks everything; an unreadable series is an error, and a
    condition that does not hold over no datapoints at all is `no_data`, not a pass."""
    row: dict = {"critical": registry.is_critical(name)}
    reason = paused_reason(condition, source_paused)
    evaluation = evaluate(condition, points, end, grid=grid) if points is not None and not error else None
    if evaluation:
        row.update(evaluation)
    if reason:
        row.update(status=PAUSED, reason=reason)
    elif error or evaluation is None:
        row.update(status=ERROR, reason=error or "no series was returned for this condition")
    elif evaluation["breached"]:
        row["status"] = FAIL
    elif evaluation["held_over"]:
        row.update(status=HELD_OVER, reason="no datapoint in the current window; the rule held on the newest ones before it")
    elif not evaluation["datapoints"]:
        row.update(status=NO_DATA, reason="no datapoint in the evaluated span")
    else:
        row["status"] = PASS
    return row


def check_status(rows: dict[str, dict]) -> str:
    """A check fails if any of its rows fails, errors if any could not be read, is held over if any is, is paused only
    when EVERY row is paused, and passes only if at least one row passed on real datapoints.
    Rows with no data are named in the verdict whatever the check's status."""
    statuses = {row["status"] for row in rows.values()}
    if FAIL in statuses:
        return FAIL
    if ERROR in statuses:
        return ERROR
    if HELD_OVER in statuses:
        return HELD_OVER
    if statuses == {PAUSED}:
        return PAUSED
    return PASS if PASS in statuses else NO_DATA


def incomplete_because(rows: dict[str, dict]) -> list[str]:
    """Why this run may not count as a completed audit; empty when it may."""
    errored = sorted(name for name, row in rows.items() if row["status"] == ERROR)
    critical = [name for name in errored if rows[name]["critical"]]
    routine = [name for name in errored if not rows[name]["critical"]]
    reasons = []
    if critical:
        reasons.append(f"critical conditions not readable: {', '.join(critical)}")
    if len(routine) > MAX_UNREADABLE_ROUTINE:
        reasons.append(f"{len(routine)} routine conditions not readable (at most {MAX_UNREADABLE_ROUTINE})")
    for check_id in registry.CHECKS:
        own = [rows[name]["status"] for name in registry.alarms_of(check_id) if name in rows]
        if own and set(own) == {ERROR}:
            reasons.append(f"no condition of {check_id} was readable")
    return reasons


def new_onsets(row: dict, before: dict | None, condition: dict | None, previous_run: datetime | None) -> list[str]:
    """When each stretch of a failing row began that the previous report does not list. A stretch is
    the same one if the two are less than a step apart: steps of 300 s and under fall on the same
    instants in every run, longer ones may not."""
    known = [(_parse(a), _parse(b)) for a, b in (before or {}).get("stretches", [])]
    if before and before["status"] in (PAUSED, ERROR):
        known = []  # it was not reported then
    step = timedelta(seconds=grid_of(condition).step if condition else MINUTE)
    out = []
    for index, (first, last) in enumerate(row.get("stretches", [])):
        start, stop = _parse(first), _parse(last)
        seen = any(start - b < step and a - stop < step for a, b in known)
        if index == 0 and known and before and before["breaching_now"] and previous_run:
            # A run was missed and it held both before the gap and when this look-back begins: still standing.
            look_back_start = _parse(row["look_back_from"])
            seen = seen or (start == look_back_start and start > previous_run)
        if not seen:
            out.append(first)
    return out


def _is_new(row: dict, before: dict | None) -> bool:
    """Whether a critical failing or unreadable row (its `new_onsets` filled in) is a new failure."""
    if row["status"] == ERROR:
        return before is None or before["status"] not in (FAIL, ERROR)
    return bool(row["new_onsets"])


def compare_with_previous(report: dict, previous: dict | None, had_earlier: bool, conditions: dict[str, dict]) -> dict:
    """Split the report's critical failures into new and standing (see NEW, OR STANDING), and hold a
    condition that two runs in a row could not read against the run's completeness."""
    verdict = report["verdict"]
    baseline = previous is None and not had_earlier
    rows = {name: row for check in report["checks"].values() for name, row in check["alarms"].items()}
    prior = {name: row for check in (previous or {"checks": {}})["checks"].values() for name, row in check["alarms"].items()}
    previous_run = _parse(previous["run_at"]) if previous else None
    for name in verdict["failing"]:
        row = rows[name]
        row["new_onsets"] = [] if baseline else new_onsets(row, prior.get(name), conditions.get(name), previous_run)
    new = [] if baseline else [name for name in verdict["critical_failing"] if _is_new(rows[name], prior.get(name))]
    report["compared_with"] = previous["run_at"] if previous else ("baseline" if baseline else UNREADABLE)
    verdict["new_critical"] = new
    verdict["standing_critical"] = [name for name in verdict["critical_failing"] if name not in new]
    again = [name for name in verdict["errored"] if prior.get(name, {}).get("status") == ERROR]
    if again:
        verdict["incomplete_because"].append(f"not readable in two runs in a row: {', '.join(again)}")
    return report


def build_report(end: datetime, rows: dict[str, dict], synthetic: dict | None = None) -> dict:
    checks: dict[str, dict] = {}
    for check_id, check in registry.CHECKS.items():
        own = {name: rows[name] for name in registry.alarms_of(check_id) if name in rows}
        if synthetic and not own:
            continue  # a synthetic run evaluates only what it names
        checks[check_id] = {
            "title": check.title,
            "latency_target_hours": check.latency_target_hours,
            "status": check_status(own) if own else ERROR,
            "alarms": own,
        }
    failing = sorted(n for n, r in rows.items() if r["status"] == FAIL)
    errored = sorted(n for n, r in rows.items() if r["status"] == ERROR)
    # A critical condition that could not be read is not a pass: it counts with the failures.
    critical = sorted(n for n in failing + errored if rows[n]["critical"])
    report: dict = {
        "schema": REPORT_SCHEMA,
        "run_at": _iso(end),
        "lookback_hours": registry.LOOKBACK_HOURS,
        "report_only": True,
        "verdict": {
            "checks": {status: sorted(c for c, v in checks.items() if v["status"] == status) for status in STATUSES},
            "failing": failing,
            "errored": errored,
            "held_over": sorted(n for n, r in rows.items() if r["status"] == HELD_OVER),
            "paused": sorted(n for n, r in rows.items() if r["status"] == PAUSED),
            "no_data": sorted(n for n, r in rows.items() if r["status"] == NO_DATA),
            "critical_failing": critical,
            "new_critical": critical,
            "standing_critical": [],
            "incomplete_because": incomplete_because(rows),
        },
        "checks": checks,
    }
    if synthetic:
        report.update(tag=SYNTHETIC_TAG, synthetic=synthetic)
    return report


def audit(cloudwatch, now: datetime, conditions: dict[str, dict] | None = None, source_paused=_source_paused) -> dict:
    """One audit run at `now`: read, evaluate, report. Pure apart from the GetMetricData reads."""
    conditions = load_conditions() if conditions is None else conditions
    end = aligned(now)
    missing = sorted(set(registry.REPLACED) - set(conditions))
    calls = plan(conditions, end)
    series, errors = fetch(cloudwatch, calls)
    rows = {name: row_of(name, conditions[name], series.get(name), errors.get(name), end, source_paused) for name in sorted(conditions)}
    for name in missing:
        rows[name] = {"critical": registry.is_critical(name), "status": ERROR, "reason": "no generated condition for this alarm"}
    report = build_report(end, rows)
    spots = {name: blind_spot_seconds(condition) for name, condition in sorted(conditions.items())}
    report["reads"] = reads_of(calls)
    report["blind_spot_seconds"] = {
        "listed_above": LISTED_BLIND_SPOT_SECONDS,
        "longer": {name: spot for name, spot in spots.items() if spot > LISTED_BLIND_SPOT_SECONDS},
    }
    return report


def _synthetic_request(event: dict, conditions: dict[str, dict]) -> dict:
    """The validated `synthetic` block. Raises ValueError on anything it does not understand."""
    from ingestion.source_registry import SOURCE_REGISTRY

    request = event["synthetic"]
    if not isinstance(request, dict):
        raise ValueError("synthetic must be an object")
    unknown = sorted(set(request) - {"id", "observe", "paused_sources", "emit_verdict"})
    if unknown:
        raise ValueError(f"synthetic: unknown keys {unknown}")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(request.get("id") or "")):
        raise ValueError("synthetic.id is required: 1 to 64 letters, digits, '-' or '_'")
    observe = request.get("observe")
    if not isinstance(observe, dict) or not observe:
        raise ValueError("synthetic.observe must name at least one condition")
    for name, points in observe.items():
        if name not in conditions:
            raise ValueError(f"synthetic.observe: {name!r} is not a condition the audit evaluates")
        numeric = isinstance(points, list) and all(p is None or (isinstance(p, (int, float)) and not isinstance(p, bool)) for p in points)
        if points != UNREADABLE and not numeric:
            raise ValueError(f"synthetic.observe[{name!r}] must be a list of numbers or nulls, or {UNREADABLE!r}")
    paused = request.get("paused_sources", [])
    if not isinstance(paused, list) or any(source not in SOURCE_REGISTRY for source in paused):
        raise ValueError("synthetic.paused_sources must list sources of the source registry")
    if not isinstance(request.get("emit_verdict", False), bool):
        raise ValueError("synthetic.emit_verdict must be true or false")
    return request


def audit_synthetic(event: dict, now: datetime, conditions: dict[str, dict] | None = None) -> dict:
    """One audit over FIXTURE observations: the same rule, pause and report code as `audit`, with
    the metric store replaced by the event. Pure: no client is involved."""
    conditions = load_conditions() if conditions is None else conditions
    request = _synthetic_request(event, conditions)
    end = aligned(now)
    paused = set(request.get("paused_sources", []))
    rows = {}
    for name, values in sorted(request["observe"].items()):
        condition, error, points = conditions[name], None, {}
        if values == UNREADABLE:
            error = "synthetic: the series could not be read"
        else:
            for back, value in enumerate(reversed(values), start=1):
                if value is not None:
                    points[int(end.timestamp()) - back * condition["period"]] = float(value)
        rows[name] = row_of(name, condition, points, error, end, lambda source: source in paused, Grid(False, condition["period"]))
    return build_report(end, rows, synthetic=request)


def emf_line(report: dict) -> str:
    """The run's EMF summary: NewCriticalFailCount is what the audit-failed alarm reads, and the
    heartbeat metric (1 only for a complete run) what the heartbeat reads. A synthetic run's line
    (written only when it asks for one) carries the new-critical count alone: a fixture run must
    never look like a completed audit."""
    verdict = report["verdict"]
    metrics = {
        registry.HEARTBEAT_METRIC: 0 if verdict["incomplete_because"] else 1,
        "FailCount": len(verdict["failing"]),
        "CriticalFailCount": len(verdict["critical_failing"]),
        registry.NEW_CRITICAL_METRIC: len(verdict["new_critical"]),
        "PausedCount": len(verdict["paused"]),
        "ErrorCount": len(verdict["errored"]),
    }
    if report.get("synthetic"):
        metrics = {registry.NEW_CRITICAL_METRIC: metrics[registry.NEW_CRITICAL_METRIC]}
    stamp = _parse(report["run_at"])
    return json.dumps(
        {
            "_aws": {
                "Timestamp": int(stamp.timestamp() * 1000),
                "CloudWatchMetrics": [
                    {
                        "Namespace": metric_namespaces.MONITORING_AUDIT_METRIC_NAMESPACE,
                        "Dimensions": [[]],
                        "Metrics": [{"Name": name, "Unit": "Count"} for name in metrics],
                    }
                ],
            },
            **metrics,
            **({"Synthetic": report["synthetic"]["id"]} if report.get("synthetic") else {}),
        }
    )


def log_lines(report: dict) -> list[str]:
    lines = []
    lead = f"[AUDIT] {SYNTHETIC_TAG} {report['synthetic']['id']}" if report.get("synthetic") else "[AUDIT]"
    for check_id, check in report["checks"].items():
        for name, row in check["alarms"].items():
            if row["status"] in (PASS, NO_DATA):  # the no-data names go on one line below
                continue
            tag = " critical" if row["critical"] else ""
            detail = row.get("reason") or (f"condition held; earliest window ended {row.get('first_breach_at')}")
            lines.append(f"{lead} {row['status'].upper()} {check_id} {name}{tag}: {detail}")
    verdict = report["verdict"]
    if verdict["no_data"]:
        lines.append(f"{lead} NO_DATA {len(verdict['no_data'])}: {', '.join(verdict['no_data'])}")
    for label, names in (("NEW_CRITICAL", verdict["new_critical"]), ("STANDING_CRITICAL", verdict["standing_critical"])):
        if names:
            lines.append(f"{lead} {label} {len(names)}: {', '.join(names)}")
    lines += [f"{lead} INCOMPLETE {reason}" for reason in verdict["incomplete_because"]]
    lines.append(
        f"{lead} VERDICT report-only run_at={report['run_at']} failing={len(verdict['failing'])} "
        f"critical_failing={len(verdict['critical_failing'])} new_critical={len(verdict['new_critical'])} "
        f"complete={not verdict['incomplete_because']} paused={len(verdict['paused'])} "
        f"errored={len(verdict['errored'])} held_over={len(verdict['held_over'])} no_data={len(verdict['no_data'])}"
    )
    return lines


def run_key(report: dict) -> str:
    stamp = report["run_at"]
    when = f"{stamp[0:4]}/{stamp[5:7]}/{stamp[8:10]}/{stamp[11:13]}{stamp[14:16]}{stamp[17:19]}Z"
    if report.get("synthetic"):
        return f"{SYNTHETIC_PREFIX}{when}-{report['synthetic']['id']}.json"
    return f"{RUNS_PREFIX}{when}.json"


def previous_report(s3, bucket: str, key: str) -> tuple[dict | None, bool]:
    """(the newest stored run report before `key`, whether any earlier one exists). A newest report
    that cannot be read is (None, True): never mistaken for a first run."""
    from operational.monitoring_audit_compare import _get_json, _list_keys

    try:
        earlier = [stored for stored in _list_keys(s3, bucket, RUNS_PREFIX) if stored < key]
        if not earlier:
            return None, False
        previous = _get_json(s3, bucket, earlier[-1])
        return (previous, True) if previous.get("schema") == REPORT_SCHEMA else (None, True)
    except Exception:  # noqa: BLE001 — unreadable history makes every critical failure count as new
        return None, True


def run(event, *, cloudwatch, s3, bucket: str, now: datetime, dry_run: bool = False, emit=print) -> dict:
    """The audit-mode handler body: audit, split new from standing, log, store, then the comparisons that have come due.
    A dry run stores nothing and emits no metric line. The comparison is fault-isolated: it can
    cost its own output, never the audit report. A synthetic event is audited from its fixtures:
    its report is stored apart, nothing is compared, and a metric line is written only on request."""
    synthetic = isinstance(event, dict) and "synthetic" in event
    report = audit_synthetic(event, now) if synthetic else audit(cloudwatch, now)
    if not synthetic:
        previous, had_earlier = previous_report(s3, bucket, run_key(report))
        compare_with_previous(report, previous, had_earlier, load_conditions())
    for line in log_lines(report):
        emit(line)
    key = run_key(report)
    compared: dict = {}
    if not dry_run:
        s3.put_object(Bucket=bucket, Key=key, Body=json.dumps(report, sort_keys=True).encode("utf-8"), ContentType="application/json")
        if not synthetic or event["synthetic"].get("emit_verdict", False):
            emit(emf_line(report))  # after the report is stored: the heartbeat metric means "completed"
        if not synthetic:
            try:
                from operational import monitoring_audit_compare

                compared = monitoring_audit_compare.run_due(cloudwatch=cloudwatch, s3=s3, bucket=bucket, now=now, emit=emit)
            except Exception as exc:  # noqa: BLE001 — the comparison may not cost the run its report
                emit(f"[AUDIT] COMPARE error {type(exc).__name__}: {exc}")
                compared = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    body = {"mode": registry.AUDIT_EVENT_MODE, "report_only": True, "report_key": None if dry_run else key, "compared": compared}
    if synthetic:
        body.update(tag=SYNTHETIC_TAG, synthetic=event["synthetic"]["id"])
    body.update({k: len(v) for k, v in report["verdict"].items() if k != "checks"})
    return {"statusCode": 200, "body": json.dumps(body, sort_keys=True)}
