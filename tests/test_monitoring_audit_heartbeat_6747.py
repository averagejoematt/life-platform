"""tests/test_monitoring_audit_heartbeat_6747.py — a missed or crashed audit run is detected (#6747).

DEFECT CLASS OWNED: *another invocation of the same function stands in for the audit*. The audit
shares life-platform-qa-smoke with the nightly sweep and the deploy-triggered invokes, so every
day here is replayed through the REAL entry decorator and the REAL audit, with healthy sweeps and
deploy invokes around them, and the metrics that come out — the EMF lines actually printed, plus
Lambda's own Invocations and Errors — are evaluated minute by minute against the audit's two
alarms AS SYNTHESIZED (`audit_alarms` in monitoring_audit_specs.json, which the PR synth contract
holds to the template).

The evaluator is a model of CloudWatch, not CloudWatch: it applies FILL and the M-of-N rule to
sliding windows and leaves out metric delay. What it proves is the alarms' inputs and arithmetic.
"""

from __future__ import annotations

import json
import pathlib
import sys
from datetime import timedelta

import boto3
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
for _p in (str(ROOT / "lambdas"), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fakes_monitoring_6747 import FakeCloudWatch, FakeS3, quiet_value, utc  # noqa: E402
from operational import (
    monitoring_audit as audit,  # noqa: E402
    monitoring_audit_entry as entry,  # noqa: E402
    monitoring_audit_registry as registry,  # noqa: E402
)

OWN = json.loads(pathlib.Path(audit.SPECS_FILE).read_text(encoding="utf-8"))["audit_alarms"]
CONDITIONS = audit.load_conditions()
START = utc(2031, 3, 4)
# The day in the schedule's own clock: audits at 11:45 and 23:45, the sweep fifteen minutes before one.
AUDITS = [START + timedelta(hours=h, minutes=45) for h in (11, 23, 35, 47)]
SWEEPS = [START + timedelta(hours=h, minutes=30) for h in (11, 35)]
DEPLOYS = [START + timedelta(hours=h) for h in range(1, 48, 3)]  # a deploy-triggered invoke every three hours
END = START + timedelta(hours=49)


def _sweep(event, context):
    print(json.dumps({"_aws": {"CloudWatchMetrics": [{"Namespace": "LifePlatform/QaSmoke"}]}, "RunCompleted": 1, "FailCount": 0}))
    return {"statusCode": 200, "body": "{}"}


class Replay:
    """Invokes the entry point at each instant and collects the metrics that result."""

    def __init__(self, monkeypatch, capsys):
        self.points: dict[tuple[str, str], list] = {}
        self.capsys, self.monkeypatch = capsys, monkeypatch
        self.s3 = FakeS3()
        self.handler = entry.audit_mode(_sweep)
        monkeypatch.setenv("S3_BUCKET", "b")
        fakes = {"cloudwatch": FakeCloudWatch(CONDITIONS, lambda n, at: quiet_value(CONDITIONS[n])), "s3": self.s3}
        monkeypatch.setattr(boto3, "client", lambda service, **kw: fakes[service])

    def _add(self, namespace, metric, at, value):
        self.points.setdefault((namespace, metric), []).append((at, value))

    def invoke(self, event, at):
        class Clock:
            @staticmethod
            def now(tz):
                return at

        self.monkeypatch.setattr(entry, "datetime", Clock)
        self.capsys.readouterr()
        self._add("AWS/Lambda", "Invocations", at, 1)
        try:
            self.handler(event, None)
            self._add("AWS/Lambda", "Errors", at, 0)
        except Exception:  # noqa: BLE001 — what the Lambda runtime does with it: count it
            self._add("AWS/Lambda", "Errors", at, 1)
        for line in self.capsys.readouterr().out.splitlines():
            if line.startswith("{"):
                body = json.loads(line)
                namespace = body["_aws"]["CloudWatchMetrics"][0]["Namespace"]
                for key, value in body.items():
                    if isinstance(value, (int, float)):
                        self._add(namespace, key, at, value)

    def _series(self, query, end, periods):
        stat = query["MetricStat"]
        metric, period = stat["Metric"], stat["Period"]
        points = self.points.get((metric["Namespace"], metric["MetricName"]), [])
        out = []
        for index in range(periods, 0, -1):
            low, high = end - timedelta(seconds=index * period), end - timedelta(seconds=(index - 1) * period)
            values = [value for at, value in points if low < at <= high]
            out.append({"Sum": sum, "Maximum": max}[stat["Stat"]](values) if values else 0)  # FILL(x, 0)
        return out

    def first_alarm(self, name, condition=None):
        """The first minute the alarm is in ALARM, from one evaluation span in (or None)."""
        condition = condition or OWN[name]
        terms = [q for q in condition["queries"] if "MetricStat" in q]
        expression = next(q["Expression"] for q in condition["queries"] if "Expression" in q)
        assert sorted(expression.split(" + ")) == sorted(f"FILL({q['Id']}, 0)" for q in terms), expression
        n = condition["evaluation_periods"]
        at = AUDITS[0] + timedelta(minutes=1)
        while at <= END:
            window = [sum(column) for column in zip(*(self._series(q, at, n) for q in terms))]
            if audit.window_state(window, condition) == "alarm":
                return at
            at += timedelta(minutes=1)
        return None


@pytest.fixture
def replay(monkeypatch, capsys):
    return Replay(monkeypatch, capsys)


AUDIT_EVENT = {"mode": registry.AUDIT_EVENT_MODE}


def _day(replay, audits, others=True):
    events = [(at, AUDIT_EVENT) for at in audits]
    if others:
        events += [(at, {"source": "aws.events"}) for at in SWEEPS] + [(at, {"skip_ai": True}) for at in DEPLOYS]
    for at, event in sorted(events, key=lambda pair: pair[0]):
        replay.invoke(event, at)


@pytest.mark.parametrize("missed", [1, 2])
def test_a_missed_audit_breaches_while_the_sweep_and_deploys_succeed(replay, missed):
    _day(replay, [at for i, at in enumerate(AUDITS) if i != missed])
    breached = replay.first_alarm(registry.AUDIT_SILENT_ALARM)
    assert breached is not None
    late = breached - AUDITS[missed]
    assert timedelta(0) < late <= timedelta(hours=3) < timedelta(hours=registry.AUDIT_SILENT_TARGET_HOURS)
    # The control: the function's own invocation count, over the same days, never breaches.
    invocations = {"Id": "completed", "MetricStat": {"Metric": {"Namespace": "AWS/Lambda", "MetricName": "Invocations"}}}
    masked = json.loads(json.dumps(OWN[registry.AUDIT_SILENT_ALARM]))
    for query in masked["queries"]:
        if "MetricStat" in query:
            query["MetricStat"]["Metric"] = invocations["MetricStat"]["Metric"]
    assert replay.first_alarm("control", masked) is None


def test_an_audit_that_raises_before_it_emits_breaches_both_alarms(replay, monkeypatch):
    real = audit.audit

    def _raise_on_the_second_run(cloudwatch, now, *args, **kwargs):
        if now >= AUDITS[1]:
            raise RuntimeError("synthetic crash before anything is emitted")
        return real(cloudwatch, now, *args, **kwargs)

    monkeypatch.setattr(audit, "audit", _raise_on_the_second_run)
    _day(replay, AUDITS)
    failed, silent = (replay.first_alarm(name) for name in registry.AUDIT_ALARMS)
    assert failed is not None and failed - AUDITS[1] <= timedelta(hours=registry.AUDIT_FAILED_TARGET_HOURS)
    assert silent is not None and silent - AUDITS[1] <= timedelta(hours=3)


def test_an_audit_that_dies_without_an_error_or_takes_the_wrong_branch_still_breaches(replay):
    """The run was invoked and returned success, but the audit did not complete."""
    _day(replay, AUDITS[:1])
    for at in AUDITS[1:]:
        replay.invoke({"mode": "not-the-audit"}, at)
    assert replay.first_alarm(registry.AUDIT_SILENT_ALARM) is not None


def test_a_synthetic_run_cannot_stand_in_for_a_missed_one(replay):
    _day(replay, AUDITS[:1])
    event = dict(AUDIT_EVENT, synthetic={"id": "case-1", "observe": {"slo-source-freshness": [1]}, "emit_verdict": True})
    for at in AUDITS[1:]:
        replay.invoke(event, at)
    assert replay.first_alarm(registry.AUDIT_SILENT_ALARM) is not None


def test_neither_alarm_breaches_when_every_audit_runs(replay):
    _day(replay, AUDITS)
    assert [replay.first_alarm(name) for name in registry.AUDIT_ALARMS] == [None, None]
    assert len([key for key in replay.s3.puts if key.startswith(audit.RUNS_PREFIX)]) == len(AUDITS)


def test_the_night_the_clock_goes_back_does_not_breach(replay):
    """Twelve hours on the wall clock is thirteen that night."""
    _day(replay, [AUDITS[0], AUDITS[1], *(at + timedelta(hours=1) for at in AUDITS[2:])])
    assert replay.first_alarm(registry.AUDIT_SILENT_ALARM) is None


def test_a_metric_that_never_existed_breaches():
    """The heartbeat created before the first run: no datapoint at all, and missing data breaches."""
    condition = OWN[registry.AUDIT_SILENT_ALARM]
    assert condition["treat_missing"] == "breaching"
    assert audit.window_state([None] * condition["evaluation_periods"], condition) == "alarm"
