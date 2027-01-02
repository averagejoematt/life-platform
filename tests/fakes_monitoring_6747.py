"""tests/fakes_monitoring_6747.py — the fakes the #6747 audit tests share.

`FakeCloudWatch` answers `get_metric_data`, `describe_alarm_history` and `describe_alarms` in
boto3's response shapes and has NO other method: an audit that tried to change, disable or delete an alarm
would raise AttributeError here, which is what makes "report-only" a structural property of
every test that uses it. `FakeS3` is a dict-backed bucket that records every key written.
"""

from __future__ import annotations

import io
import json
from datetime import datetime, timedelta, timezone


def breaching_value(condition: dict) -> float:
    """A datapoint on the breaching side of this condition's threshold."""
    return condition["threshold"] + 1 if condition["comparison"].startswith("Greater") else condition["threshold"] - 1


def quiet_value(condition: dict) -> float:
    """A datapoint on the non-breaching side of this condition's threshold."""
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
                if "MetricStat" in original and original["MetricStat"] == query.get("MetricStat"):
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
            period = self.conditions[name]["period"]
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
