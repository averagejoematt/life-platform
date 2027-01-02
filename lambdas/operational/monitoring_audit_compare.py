"""monitoring_audit_compare.py — alarm transitions against audit findings (#6747). REPORT-ONLY.

While the audit runs beside the existing alarms, this is the measurement of how well it
agrees with them.

DAILY  For one UTC day, every transition INTO ALARM of an alarm the audit evaluates is read
       from CloudWatch's alarm history and placed in exactly one class:
         matched         an audit run inside the check's latency target reported that alarm failing,
                         or `held_over` (CloudWatch fired on an older datapoint: the row is marked)
         matched_paused  the runs in that window reported it paused (a feature that is off)
         unmatched       runs covered the window and none reported it
         uncovered       no audit run fell inside the window (the audit was not running)
       Also recorded, because a transition count alone cannot see them: `audit_only` — an alarm
       the audit reported failing on that day that was in no ALARM state around it — and
       `standing_unreported` — an alarm in ALARM all that day that none of the day's runs
       reported failing, held over or paused. The record is `monitoring-audit/compare/daily/<day>.json`.

WEEKLY For one ISO week (Monday to Sunday, UTC), the seven daily records summed, per check and
       in total, with every unmatched transition listed by name: `compare/weekly/<year>-W<ww>.json`
       and a readable `.md` beside it. Nothing is emailed.

Both are written by the audit run itself when they have come due and do not exist yet
(`run_due`), so a missed run is made up by the next one. A day is due once its last possible
match deadline has passed. Days before the first stored run report are not compared.

Synthetic reports never enter: they are stored outside the run prefix this module reads, and
`read_runs` drops any report carrying the synthetic tag.

Reads `cloudwatch:DescribeAlarmHistory`, `cloudwatch:DescribeAlarms` and the audit's own run
reports. It writes only under `monitoring-audit/compare/`.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from operational import monitoring_audit_registry as registry
from operational.monitoring_audit import FAIL, HELD_OVER, PAUSED, REPORT_PREFIX, RUNS_PREFIX

COMPARE_SCHEMA = "monitoring_audit_compare/1"
WEEKLY_SCHEMA = "monitoring_audit_weekly/1"
DAILY_PREFIX = REPORT_PREFIX + "compare/daily/"
WEEKLY_PREFIX = REPORT_PREFIX + "compare/weekly/"
MATCHED, MATCHED_PAUSED, UNMATCHED, UNCOVERED = "matched", "matched_paused", "unmatched", "uncovered"
CLASSES = (MATCHED, MATCHED_PAUSED, UNMATCHED, UNCOVERED)
#: How many past days a run will make up if their daily record is missing.
CATCH_UP_DAYS = 7
ALARM = "ALARM"
#: DescribeAlarms takes at most 100 names a call.
NAMES_PER_CALL = 100


def _utc(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc)


def _iso(moment: datetime) -> str:
    return _utc(moment).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _day_start(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


def target_of(alarm: str) -> timedelta:
    """How long after a transition an audit run may still match it: the check's latency target
    plus the look-back overlap (a run that late still has the transition inside its window)."""
    check = registry.CHECKS[registry.REPLACED[alarm][0]]
    overlap = registry.LOOKBACK_HOURS - check.latency_target_hours
    return timedelta(hours=check.latency_target_hours + max(overlap, 0))


def due_day(now: datetime) -> date:
    """The latest UTC day whose every match deadline has passed."""
    longest = max(target_of(alarm) for alarm in registry.REPLACED)
    return (_utc(now) - longest).date() - timedelta(days=1)


# ── reading ────────────────────────────────────────────────────────────────────


def states_of(item: dict) -> tuple[str | None, str | None]:
    """(old state, new state) of one alarm-history StateUpdate item, from its HistoryData."""
    try:
        data = json.loads(item.get("HistoryData") or "{}")
    except ValueError:
        return None, None
    return (data.get("oldState") or {}).get("stateValue"), (data.get("newState") or {}).get("stateValue")


def read_history(cloudwatch, start: datetime, end: datetime) -> list[dict]:
    """Every state update of an audited alarm in [start, end): {alarm, at, old, new}, oldest first."""
    out = []
    kwargs = {"HistoryItemType": "StateUpdate", "StartDate": start, "EndDate": end, "ScanBy": "TimestampAscending", "MaxRecords": 100}
    while True:
        page = cloudwatch.describe_alarm_history(AlarmTypes=["MetricAlarm", "CompositeAlarm"], **kwargs)
        for item in page.get("AlarmHistoryItems", []):
            name = item.get("AlarmName")
            if name not in registry.REPLACED:
                continue
            old, new = states_of(item)
            out.append({"alarm": name, "at": _utc(item["Timestamp"]), "old": old, "new": new})
        if not page.get("NextToken"):
            return out
        kwargs["NextToken"] = page["NextToken"]


def read_states(cloudwatch) -> dict[str, str]:
    """The current state of every audited alarm that exists."""
    names = sorted(registry.REPLACED)
    out = {}
    for i in range(0, len(names), NAMES_PER_CALL):
        chunk = names[i : i + NAMES_PER_CALL]
        page = cloudwatch.describe_alarms(AlarmNames=chunk, AlarmTypes=["MetricAlarm", "CompositeAlarm"], MaxRecords=NAMES_PER_CALL)
        rows = [*page.get("MetricAlarms", []), *page.get("CompositeAlarms", [])]
        out.update({row["AlarmName"]: row["StateValue"] for row in rows})
    return out


def state_at(alarm: str, moment: datetime, history: list[dict], current: dict[str, str]) -> str | None:
    """The alarm's state at `moment`, from a history that runs to now: the last change before it,
    else what the first change after it changed FROM, else (no change at all) the current state."""
    own = [item for item in history if item["alarm"] == alarm]
    before = [item for item in own if item["at"] <= moment]
    if before:
        return before[-1]["new"]
    return own[0]["old"] if own else current.get(alarm)


def _list_keys(s3, bucket: str, prefix: str) -> list[str]:
    keys, token = [], None
    while True:
        kwargs = {"Bucket": bucket, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        page = s3.list_objects_v2(**kwargs)
        keys += [obj["Key"] for obj in page.get("Contents", [])]
        token = page.get("NextContinuationToken")
        if not token:
            return sorted(keys)


def _get_json(s3, bucket: str, key: str) -> dict:
    return json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())


def read_runs(s3, bucket: str, start: datetime, end: datetime) -> list[dict]:
    """The audit run reports with run_at in [start, end], oldest first (read by their day prefix)."""
    runs = []
    day = _utc(start).date()
    while day <= _utc(end).date():
        for key in _list_keys(s3, bucket, f"{RUNS_PREFIX}{day:%Y/%m/%d}/"):
            report = _get_json(s3, bucket, key)
            if not report.get("synthetic") and start <= _parse(report["run_at"]) <= end:
                runs.append(report)
        day += timedelta(days=1)
    return sorted(runs, key=lambda r: r["run_at"])


def _row(report: dict, alarm: str) -> dict | None:
    check = report["checks"].get(registry.REPLACED[alarm][0], {})
    return check.get("alarms", {}).get(alarm)


# ── the daily comparison (pure) ────────────────────────────────────────────────


def _statuses(transition: dict, runs: list[dict]) -> set:
    """What the audit runs inside a transition's target window said of its alarm."""
    deadline = transition["at"] + target_of(transition["alarm"])
    return {(_row(r, transition["alarm"]) or {}).get("status") for r in runs if transition["at"] <= _parse(r["run_at"]) <= deadline}


def classify(transition: dict, runs: list[dict]) -> str:
    """One transition into ALARM against the audit runs inside its target window."""
    statuses = _statuses(transition, runs)
    if not statuses:
        return UNCOVERED
    if statuses & {FAIL, HELD_OVER}:
        return MATCHED
    return MATCHED_PAUSED if PAUSED in statuses else UNMATCHED


def compare_day(day: date, history: list[dict], runs: list[dict], current: dict[str, str]) -> dict:
    """The daily record: every transition into ALARM on `day` classified, and the two standing
    disagreements. `history` runs from the day before to now, oldest first; `current` is now."""
    start, end = _day_start(day), _day_start(day + timedelta(days=1))
    around = end + max(target_of(alarm) for alarm in registry.REPLACED)
    classes: dict[str, list[dict]] = {name: [] for name in CLASSES}
    for item in history:
        if item["new"] != ALARM or not start <= item["at"] < end:
            continue
        alarm = item["alarm"]
        check_id, critical = registry.REPLACED[alarm]
        placed, row = classify(item, runs), {"alarm": alarm, "check": check_id, "critical": critical, "at": _iso(item["at"])}
        if placed == MATCHED and FAIL not in _statuses(item, runs):
            row["held_over"] = True
        classes[placed].append(row)
    standing = {alarm for alarm in registry.REPLACED if state_at(alarm, start, history, current) == ALARM}
    seen_alarm = standing | {item["alarm"] for item in history if item["at"] < around and ALARM in (item["old"], item["new"])}
    todays = [r for r in runs if start <= _parse(r["run_at"]) < end]
    audit_only = {name for report in todays for name in report["verdict"]["failing"] if name not in seen_alarm}
    moved = {item["alarm"] for item in history if start <= item["at"] < end}
    reported = {name for report in todays for key in ("failing", "held_over", "paused") for name in report["verdict"].get(key, [])}
    standing_unreported = standing - moved - reported if todays else set()
    return {
        "schema": COMPARE_SCHEMA,
        "day": day.isoformat(),
        "report_only": True,
        "audit_runs": sorted(r["run_at"] for r in todays),
        "transitions": sum(len(v) for v in classes.values()),
        **classes,
        "unmatched_critical": sum(1 for row in classes[UNMATCHED] if row["critical"]),
        "audit_only": sorted(audit_only),
        "standing_unreported": sorted(standing_unreported),
    }


def daily(cloudwatch, s3, bucket: str, day: date, now: datetime) -> dict:
    """Read what the daily record for `day` needs and build it. History is read from the day
    before to now, so that with the current states it fixes every alarm's state on the day."""
    longest = max(target_of(alarm) for alarm in registry.REPLACED)
    start, end = _day_start(day), _day_start(day + timedelta(days=1))
    history = read_history(cloudwatch, start - timedelta(days=1), _utc(now))
    runs = read_runs(s3, bucket, start, end + longest)
    return compare_day(day, history, runs, read_states(cloudwatch))


# ── the weekly report (pure) ───────────────────────────────────────────────────


def week_of(day: date) -> tuple[str, date]:
    """(`<iso year>-W<ww>`, that week's Monday)."""
    year, week, weekday = day.isocalendar()
    return f"{year}-W{week:02d}", day - timedelta(days=weekday - 1)


def weekly(label: str, monday: date, records: dict[str, dict]) -> dict:
    """The seven daily records of one ISO week summed. A missing day is named, never assumed clean."""
    days = [(monday + timedelta(days=i)).isoformat() for i in range(7)]
    totals = {name: 0 for name in CLASSES}
    per_check = {check_id: {name: 0 for name in CLASSES} for check_id in registry.CHECKS}
    unmatched: list[dict] = []
    audit_only: set[str] = set()
    standing: set[str] = set()
    for day in days:
        record = records.get(day)
        if not record:
            continue
        for name in CLASSES:
            for row in record.get(name, []):
                totals[name] += 1
                per_check[row["check"]][name] += 1
        unmatched += [dict(row, day=day) for row in record.get(UNMATCHED, [])]
        audit_only |= set(record.get("audit_only", []))
        standing |= set(record.get("standing_unreported", []))
    return {
        "schema": WEEKLY_SCHEMA,
        "week": label,
        "days": days,
        "days_missing": [d for d in days if d not in records],
        "report_only": True,
        "totals": totals,
        "unmatched_critical": sum(1 for row in unmatched if row["critical"]),
        "per_check": per_check,
        "unmatched": unmatched,
        "audit_only": sorted(audit_only),
        "standing_unreported": sorted(standing),
    }


def render_weekly(report: dict) -> str:
    totals = report["totals"]
    lines = [
        f"# Monitoring audit comparison — {report['week']}",
        "",
        f"Days {report['days'][0]} to {report['days'][-1]} (UTC). Report-only: nothing was changed.",
        "",
        f"- transitions into ALARM: {sum(totals.values())}",
        f"- matched by an audit finding inside the target: {totals[MATCHED]}",
        f"- reported paused by the audit: {totals[MATCHED_PAUSED]}",
        f"- unmatched: {totals[UNMATCHED]} ({report['unmatched_critical']} critical)",
        f"- uncovered (no audit run in the window): {totals[UNCOVERED]}",
        f"- days with no daily record: {', '.join(report['days_missing']) or 'none'}",
        "",
        "| check | matched | paused | unmatched | uncovered |",
        "|---|---:|---:|---:|---:|",
    ]
    for check_id, row in report["per_check"].items():
        lines.append(f"| {check_id} | {row[MATCHED]} | {row[MATCHED_PAUSED]} | {row[UNMATCHED]} | {row[UNCOVERED]} |")
    lines += ["", "## Unmatched transitions", ""]
    lines += [
        f"- {row['day']} {row['at']} {row['alarm']} ({row['check']}{', critical' if row['critical'] else ''})"
        for row in report["unmatched"]
    ] or ["none"]
    lines += ["", "## Reported by the audit with no alarm state", ""]
    lines += [f"- {name}" for name in report["audit_only"]] or ["none"]
    lines += ["", "## In ALARM for a whole day and not reported by the audit", ""]
    lines += [f"- {name}" for name in report["standing_unreported"]] or ["none"]
    return "\n".join(lines) + "\n"


# ── what has come due ──────────────────────────────────────────────────────────


def _put_json(s3, bucket: str, key: str, payload: dict) -> None:
    s3.put_object(Bucket=bucket, Key=key, Body=json.dumps(payload, sort_keys=True).encode("utf-8"), ContentType="application/json")


def run_due(*, cloudwatch, s3, bucket: str, now: datetime, emit=print) -> dict:
    """Write every daily record that is due and missing (up to CATCH_UP_DAYS back, and never for
    a day before the first stored run), then the weekly report of any ISO week those days
    completed. Returns what it wrote."""
    last = due_day(now)
    stored = _list_keys(s3, bucket, RUNS_PREFIX)
    if not stored:
        return {"days": [], "weeks": []}
    first = date(*(int(part) for part in stored[0][len(RUNS_PREFIX) :].split("/")[:3]))
    have = {key[len(DAILY_PREFIX) : -len(".json")] for key in _list_keys(s3, bucket, DAILY_PREFIX)}
    wrote_days = []
    for back in range(CATCH_UP_DAYS - 1, -1, -1):
        day = last - timedelta(days=back)
        if day < first or day.isoformat() in have:
            continue
        record = daily(cloudwatch, s3, bucket, day, now)
        _put_json(s3, bucket, f"{DAILY_PREFIX}{day.isoformat()}.json", record)
        wrote_days.append(day.isoformat())
        emit(
            f"[AUDIT] COMPARE day={record['day']} transitions={record['transitions']} matched={len(record[MATCHED])} "
            f"paused={len(record[MATCHED_PAUSED])} unmatched={len(record[UNMATCHED])} unmatched_critical={record['unmatched_critical']} "
            f"uncovered={len(record[UNCOVERED])}"
        )
    wrote_weeks = []
    label, monday = week_of(last)
    if last < monday + timedelta(days=6):  # the week `last` falls in is not complete: report the one before
        label, monday = week_of(monday - timedelta(days=1))
    weekly_key = f"{WEEKLY_PREFIX}{label}.json"
    if weekly_key not in _list_keys(s3, bucket, f"{WEEKLY_PREFIX}{label}"):
        records = {}
        for i in range(7):
            key = f"{DAILY_PREFIX}{(monday + timedelta(days=i)).isoformat()}.json"
            if key in _list_keys(s3, bucket, key):
                records[(monday + timedelta(days=i)).isoformat()] = _get_json(s3, bucket, key)
        if records:  # a week with no daily record at all predates the audit: nothing to report
            report = weekly(label, monday, records)
            _put_json(s3, bucket, weekly_key, report)
            s3.put_object(
                Bucket=bucket, Key=f"{WEEKLY_PREFIX}{label}.md", Body=render_weekly(report).encode("utf-8"), ContentType="text/markdown"
            )
            wrote_weeks.append(label)
            emit(f"[AUDIT] COMPARE week={label} unmatched={report['totals'][UNMATCHED]} unmatched_critical={report['unmatched_critical']}")
    return {"days": wrote_days, "weeks": wrote_weeks}
