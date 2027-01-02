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
  definition the stack declares. A run fetches each series over the look-back window plus the
  rule's own evaluation span, then applies the rule to every window of N consecutive periods
  that ended inside the look-back. A condition that held in ANY of those windows is a finding,
  so one that began and cleared between two runs is still reported.

  This is a re-implementation of the alarm rule, not the alarm. Known differences: periods are
  anchored to the run time (GetMetricData lays its periods from StartTime; CloudWatch anchors
  each alarm on its own clock), with missing data treated as `missing`/`ignore` the rule is
  applied to the datapoints that exist, and a sparse series is not evaluated over CloudWatch's
  wider evaluation range, so an absence can be reported here before its alarm turns. The daily
  comparison (monitoring_audit_compare.py) is what measures the agreement.

NO DATA IS NOT A PASS
  `pass` means datapoints were read and the rule did not hold. A condition with no datapoint in
  the whole span is `fail` when its rule treats missing data as breaching, and otherwise
  `no_data`: named in the verdict, never counted as a pass. A series the metric store did not
  answer for, or answered only in part, is `error`.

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
        "emit_verdict": false}}                        true also writes the critical-failure count,
                                                       the one way to drive the audit-failed alarm

  The report and every log line are tagged SYNTHETIC, it is stored under
  `monitoring-audit/synthetic/`, and the comparison neither runs on it nor reads it. It never
  writes the heartbeat metric, so it cannot stand in for a missed run. A malformed request
  raises; it never falls through to a real run.
"""

from __future__ import annotations

import json
import math
import os
import re
from datetime import datetime, timedelta, timezone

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

PASS, FAIL, PAUSED, ERROR, NO_DATA = "pass", "fail", "paused", "error", "no_data"
STATUSES = (PASS, FAIL, PAUSED, ERROR, NO_DATA)

#: GetMetricData takes at most 500 queries a call; stay well under it.
MAX_QUERIES_PER_CALL = 400
#: Run times are floored to this so period buckets line up from one run to the next.
ALIGN_SECONDS = 300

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


# ── the rule ───────────────────────────────────────────────────────────────────


def slides_of(condition: dict, lookback_hours: float = registry.LOOKBACK_HOURS) -> int:
    """How many evaluation windows end inside the look-back (at least the current one)."""
    return max(1, math.ceil(lookback_hours * 3600 / condition["period"]))


def buckets_of(condition: dict, lookback_hours: float = registry.LOOKBACK_HOURS) -> int:
    """Periods to fetch: the rule's N, plus one more for each earlier window in the look-back."""
    return condition["evaluation_periods"] + slides_of(condition, lookback_hours) - 1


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


def bucket_values(points: dict, condition: dict, end: datetime, count: int) -> list:
    """`points` (epoch seconds -> value) laid into `count` period buckets ending at `end`,
    oldest first. A datapoint belongs to the bucket its timestamp falls in."""
    period = condition["period"]
    start = int(end.timestamp()) - count * period
    out: list = [None] * count
    for stamp, value in points.items():
        index = (int(stamp) - start) // period
        if 0 <= index < count:
            out[index] = value
    return out


def evaluate(condition: dict, points: dict, end: datetime, lookback_hours: float = registry.LOOKBACK_HOURS) -> dict:
    """The condition over the look-back ending at `end`: whether it holds now, whether it held
    in any window that ended inside the look-back, when the earliest such window ended, and how
    many datapoints the whole span held."""
    n = condition["evaluation_periods"]
    slides = slides_of(condition, lookback_hours)
    values = bucket_values(points, condition, end, n + slides - 1)
    states = []  # newest window first
    for back in range(slides):
        stop = len(values) - back
        states.append(window_state(values[stop - n : stop], condition))
    breached = [back for back, state in enumerate(states) if state == "alarm"]
    observed = sum(1 for value in values if value is not None)
    out = {"breaching_now": states[0] == "alarm", "breached": bool(breached), "datapoints": observed}
    if breached:
        out["first_breach_at"] = _iso(end - timedelta(seconds=max(breached) * condition["period"]))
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


def plan(conditions: dict[str, dict], end: datetime, lookback_hours: float = registry.LOOKBACK_HOURS) -> list[dict]:
    """The GetMetricData calls for one run: alarms grouped by period (one time range per call)
    and chunked under the per-call query limit. Each call carries its alarms' returned ids."""
    by_period: dict[int, list[str]] = {}
    for name in sorted(conditions):
        by_period.setdefault(conditions[name]["period"], []).append(name)
    calls: list[dict] = []
    index = 0
    for period in sorted(by_period):
        names = by_period[period]
        span = max(buckets_of(conditions[n], lookback_hours) for n in names) * period
        call: dict = {"start": end - timedelta(seconds=span), "end": end, "queries": [], "returns": {}}
        for name in names:
            queries, returned = _qualified(index, conditions[name])
            index += 1
            if call["queries"] and len(call["queries"]) + len(queries) > MAX_QUERIES_PER_CALL:
                calls.append(call)
                call = {"start": call["start"], "end": end, "queries": [], "returns": {}}
            call["queries"] += queries
            call["returns"][returned] = name
        calls.append(call)
    return calls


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


def row_of(name: str, condition: dict, points: dict | None, error: str | None, end: datetime, source_paused=_source_paused) -> dict:
    """One alarm's result. Paused outranks everything; an unreadable series is an error, and a
    condition that does not hold over no datapoints at all is `no_data`, not a pass."""
    row: dict = {"critical": registry.is_critical(name)}
    reason = paused_reason(condition, source_paused)
    evaluation = evaluate(condition, points, end) if points is not None and not error else None
    if evaluation:
        row.update(evaluation)
    if reason:
        row.update(status=PAUSED, reason=reason)
    elif error or evaluation is None:
        row.update(status=ERROR, reason=error or "no series was returned for this condition")
    elif evaluation["breached"]:
        row["status"] = FAIL
    elif not evaluation["datapoints"]:
        row.update(status=NO_DATA, reason="no datapoint in the evaluated span")
    else:
        row["status"] = PASS
    return row


def check_status(rows: dict[str, dict]) -> str:
    """A check fails if any of its rows fails, errors if any could not be read, is paused only
    when EVERY row is paused, and passes only if at least one row passed on real datapoints.
    Rows with no data are named in the verdict whatever the check's status."""
    statuses = {row["status"] for row in rows.values()}
    if FAIL in statuses:
        return FAIL
    if ERROR in statuses:
        return ERROR
    if statuses == {PAUSED}:
        return PAUSED
    return PASS if PASS in statuses else NO_DATA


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
            "paused": sorted(n for n, r in rows.items() if r["status"] == PAUSED),
            "no_data": sorted(n for n, r in rows.items() if r["status"] == NO_DATA),
            "critical_failing": critical,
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
    series, errors = fetch(cloudwatch, plan(conditions, end))
    rows = {name: row_of(name, conditions[name], series.get(name), errors.get(name), end, source_paused) for name in sorted(conditions)}
    for name in missing:
        rows[name] = {"critical": registry.is_critical(name), "status": ERROR, "reason": "no generated condition for this alarm"}
    return build_report(end, rows)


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
        rows[name] = row_of(name, condition, points, error, end, lambda source: source in paused)
    return build_report(end, rows, synthetic=request)


def emf_line(report: dict) -> str:
    """The run's EMF summary: CriticalFailCount is what the audit-failed alarm reads, and the
    heartbeat metric what the heartbeat reads. A synthetic run's line (written only when it asks
    for one) carries the critical count alone: a fixture run must never look like a completed audit."""
    verdict = report["verdict"]
    metrics = {
        registry.HEARTBEAT_METRIC: 1,
        "FailCount": len(verdict["failing"]),
        "CriticalFailCount": len(verdict["critical_failing"]),
        "PausedCount": len(verdict["paused"]),
        "ErrorCount": len(verdict["errored"]),
    }
    if report.get("synthetic"):
        metrics = {"CriticalFailCount": metrics["CriticalFailCount"]}
    stamp = datetime.strptime(report["run_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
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
    lines.append(
        f"{lead} VERDICT report-only run_at={report['run_at']} failing={len(verdict['failing'])} "
        f"critical_failing={len(verdict['critical_failing'])} paused={len(verdict['paused'])} "
        f"errored={len(verdict['errored'])} no_data={len(verdict['no_data'])}"
    )
    return lines


def run_key(report: dict) -> str:
    stamp = report["run_at"]
    when = f"{stamp[0:4]}/{stamp[5:7]}/{stamp[8:10]}/{stamp[11:13]}{stamp[14:16]}{stamp[17:19]}Z"
    if report.get("synthetic"):
        return f"{SYNTHETIC_PREFIX}{when}-{report['synthetic']['id']}.json"
    return f"{RUNS_PREFIX}{when}.json"


def run(event, *, cloudwatch, s3, bucket: str, now: datetime, dry_run: bool = False, emit=print) -> dict:
    """The audit-mode handler body: audit, log, store, then the comparisons that have come due.
    A dry run stores nothing and emits no metric line. The comparison is fault-isolated: it can
    cost its own output, never the audit report. A synthetic event is audited from its fixtures:
    its report is stored apart, nothing is compared, and a metric line is written only on request."""
    synthetic = isinstance(event, dict) and "synthetic" in event
    report = audit_synthetic(event, now) if synthetic else audit(cloudwatch, now)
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
