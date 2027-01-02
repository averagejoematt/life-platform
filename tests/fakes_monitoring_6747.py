"""tests/fakes_monitoring_6747.py — the fakes the #6747 audit tests share.

`FakeCloudWatch` answers `get_metric_data`, `describe_alarm_history` and `describe_alarms` in
boto3's response shapes and has NO other method: an audit that tried to change, disable or delete an alarm
would raise AttributeError here, which is what makes "report-only" a structural property of
every test that uses it. `RawCloudWatch` answers the same read from raw observations, aggregating them the
way the API does, for the tests that are about WHEN something happened. `FakeS3` is a dict-backed bucket that records every key written.
"""

from __future__ import annotations

import io
import json
import math
import re
from datetime import datetime, timedelta, timezone


def _accumulates(condition: dict) -> bool:
    """Whether the alarm's series adds up over its period, so a value repeated in every fine period grows."""
    query = next(q for q in condition["queries"] if q["Id"] == condition["return_id"])
    return query.get("MetricStat", {}).get("Stat") in ("Sum", "SampleCount")


def breaching_value(condition: dict) -> float:
    """A value that, in every period read, keeps this condition's series on the breaching side."""
    if _accumulates(condition) and condition["comparison"].startswith("Less"):
        return 0
    return condition["threshold"] + 1 if condition["comparison"].startswith("Greater") else condition["threshold"] - 1


def quiet_value(condition: dict) -> float:
    """A value that, in every period read, keeps this condition's series on the quiet side."""
    if _accumulates(condition) and condition["comparison"].startswith("Greater"):
        return 0
    return condition["threshold"] - 1 if condition["comparison"].startswith("Greater") else condition["threshold"] + 1


class FakeCloudWatch:
    """`values_for(alarm, bucket_start)` -> the returned series' value at that period start,
    or None for no datapoint. Queries are mapped back to alarms by what they select, so the
    fake never depends on the ids the audit assigns."""

    def __init__(
        self,
        conditions: dict,
        values_for,
        history: list | None = None,
        fail_metric_data: Exception | None = None,
        states: dict | None = None,
    ):
        self.conditions = conditions
        self.values_for = values_for
        self.history = history or []
        self.states = states or {}
        self.fail_metric_data = fail_metric_data
        self.metric_calls: list[dict] = []
        self.history_calls: list[dict] = []

    def _alarm_of(self, query: dict) -> str:
        """The alarm whose returned query this is (matched on its de-prefixed content)."""
        base_id = query["Id"].split("_", 1)[1]
        prefix = query["Id"][: -len(base_id)]
        for name, condition in self.conditions.items():
            for original in condition["queries"]:
                if not original["ReturnData"] or original["Id"] != base_id:
                    continue
                # Period is the audit's choice (it reads finer than the alarm's own), so it is not part of the match.
                if "MetricStat" in original and dict(original["MetricStat"], Period=0) == dict(query.get("MetricStat", {}), Period=0):
                    return name
                if "Expression" in original and query.get("Expression", "").replace(prefix, "") == original["Expression"]:
                    return name
        raise AssertionError(f"no condition owns returned query {query['Id']}")

    def get_metric_data(self, **kwargs):
        self.metric_calls.append(kwargs)
        if self.fail_metric_data:
            raise self.fail_metric_data
        assert set(kwargs) <= {"MetricDataQueries", "StartTime", "EndTime", "ScanBy", "NextToken"}
        results = []
        for query in kwargs["MetricDataQueries"]:
            if not query["ReturnData"]:
                continue
            name = self._alarm_of(query)
            period = query["MetricStat"]["Period"] if "MetricStat" in query else self.conditions[name]["period"]
            stamps, values = [], []
            moment = kwargs["StartTime"]
            while moment < kwargs["EndTime"]:
                value = self.values_for(name, moment)
                if value is not None:
                    stamps.append(moment)
                    values.append(float(value))
                moment += timedelta(seconds=period)
            results.append({"Id": query["Id"], "Label": name, "Timestamps": stamps, "Values": values, "StatusCode": "Complete"})
        return {"MetricDataResults": results, "Messages": []}

    def describe_alarm_history(self, **kwargs):
        self.history_calls.append(kwargs)
        assert kwargs["HistoryItemType"] == "StateUpdate"
        items = [i for i in self.history if kwargs["StartDate"] <= i["Timestamp"] < kwargs["EndDate"]]
        return {"AlarmHistoryItems": sorted(items, key=lambda i: i["Timestamp"])}

    def describe_alarms(self, *, AlarmNames, AlarmTypes, MaxRecords):
        assert len(AlarmNames) <= 100 and MaxRecords <= 100
        return {"MetricAlarms": [{"AlarmName": n, "StateValue": self.states[n]} for n in AlarmNames if n in self.states]}


def _percentile(values: list, rank: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(rank / 100 * len(ordered)) - 1))]


STATISTICS = {"Sum": sum, "Maximum": max, "Minimum": min, "SampleCount": len}


def statistic(name: str, values: list) -> float:
    return STATISTICS[name](values) if name in STATISTICS else _percentile(values, float(name[1:]))


def evaluate_expression(expression: str, terms: dict) -> float | None:
    """The small part of metric math the stacks use: arithmetic, comparison, AND, IF and FILL(x, 0).
    `terms` is id -> value or None; a term that is missing and not FILLed yields no datapoint."""
    filled = re.sub(r"FILL\((\w+), 0\)", lambda m: f"({terms[m.group(1)] or 0})", expression)
    used = [t for t in terms if re.search(rf"\b{t}\b", filled)]
    if any(terms[t] is None for t in used):
        return None
    python = filled.replace(" AND ", " and ")
    scope = {"__builtins__": {}, "IF": lambda a, b, c: b if a else c}
    return float(eval(python, scope, dict(terms)))  # noqa: S307 — the repo's own generated expressions, in a test


def metric_key(metric: dict) -> tuple:
    return metric["Namespace"], metric["MetricName"], tuple(sorted((d["Name"], d["Value"]) for d in metric.get("Dimensions", [])))


class RawCloudWatch:
    """`get_metric_data` over raw observations `{metric_key: [(at, value) or (at, value, arrives_at)]}`.
    Periods are laid from StartTime and labelled with their start, as the API lays them; an
    observation that had not arrived by `clock` is not there yet."""

    def __init__(self, raw: dict, clock: datetime | None = None):
        self.raw, self.clock, self.calls = raw, clock, []

    def _value(self, stat: dict, start: datetime) -> float | None:
        stop = start + timedelta(seconds=stat["Period"])
        seen = [o for o in self.within[metric_key(stat["Metric"])] if start <= o[0] < stop]
        seen = [o[1] for o in seen if len(o) == 2 or self.clock is None or o[2] <= self.clock]
        return float(statistic(stat["Stat"], seen)) if seen else None

    def get_metric_data(self, *, MetricDataQueries, StartTime, EndTime, ScanBy):
        self.calls.append(MetricDataQueries)
        self.within = {
            key: [o for o in self.raw.get(key, []) if StartTime <= o[0] < EndTime + timedelta(days=7)]
            for key in (metric_key(q["MetricStat"]["Metric"]) for q in MetricDataQueries if "MetricStat" in q)
        }
        groups: dict = {}
        for query in MetricDataQueries:
            groups.setdefault(query["Id"].split("_", 1)[0], []).append(query)
        results = []
        for group in groups.values():
            returned = next(q for q in group if q["ReturnData"])
            stats = {q["Id"]: q["MetricStat"] for q in group if "MetricStat" in q}
            period = next(iter(stats.values()))["Period"]
            stamps, values, at = [], [], StartTime
            while at < EndTime:
                terms = {i: self._value(stat, at) for i, stat in stats.items()}
                value = evaluate_expression(returned["Expression"], terms) if "Expression" in returned else terms[returned["Id"]]
                if value is not None:
                    stamps.append(at)
                    values.append(value)
                at += timedelta(seconds=period)
            results.append({"Id": returned["Id"], "Timestamps": stamps, "Values": values, "StatusCode": "Complete"})
        return {"MetricDataResults": results, "Messages": []}


def history_item(alarm: str, at: datetime, old: str, new: str) -> dict:
    """One `describe_alarm_history` StateUpdate item in the API's shape: HistoryData is a JSON
    STRING carrying oldState/newState. (Shape per the CloudWatch API reference; values synthetic.)"""
    return {
        "AlarmName": alarm,
        "AlarmType": "MetricAlarm",
        "Timestamp": at,
        "HistoryItemType": "StateUpdate",
        "HistorySummary": f"Alarm updated from {old} to {new}",
        "HistoryData": json.dumps(
            {
                "version": "1.0",
                "oldState": {"stateValue": old, "stateReason": "synthetic"},
                "newState": {"stateValue": new, "stateReason": "synthetic", "stateReasonData": {"version": "1.0"}},
            }
        ),
    }


class FakeS3:
    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.puts: list[str] = []

    def put_object(self, *, Bucket, Key, Body, ContentType=None):
        self.objects[Key] = Body
        self.puts.append(Key)
        return {}

    def get_object(self, *, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key])}

    def list_objects_v2(self, *, Bucket, Prefix, ContinuationToken=None):
        return {"Contents": [{"Key": k} for k in sorted(self.objects) if k.startswith(Prefix)]}


def utc(year, month, day, hour=0, minute=0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)
