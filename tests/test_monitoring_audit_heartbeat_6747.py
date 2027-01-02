"""tests/test_monitoring_audit_heartbeat_6747.py — a missed or crashed audit run is detected (#6747).

DEFECT CLASSES OWNED: *another invocation of the same function stands in for the audit*, and *the
event happened but no email the owner gets ever showed it*. The audit
shares life-platform-qa-smoke with the nightly sweep and the deploy-triggered invokes, so every
day here is replayed through the REAL entry decorator and the REAL audit, with healthy sweeps and
deploy invokes around them, and the metrics that come out — the EMF lines actually printed, plus
Lambda's own Invocations and Errors — are evaluated minute by minute against the audit's two
alarms AS SYNTHESIZED (`audit_alarms` in monitoring_audit_specs.json, which the PR synth contract
holds to the template).

The evaluator is a model of CloudWatch, not CloudWatch: it applies FILL and the M-of-N rule to
sliding windows and leaves out metric delay. What it proves is the alarms' inputs and arithmetic.
Whether an alarm reaches the owner is asked of the daily email's own selection
(alert_digest_lambda._fetch_standing_alarms and _important_groups) at 8 AM on the schedules' clock.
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

from fakes_monitoring_6747 import FakeCloudWatch, FakeS3, breaching_value, quiet_value, utc  # noqa: E402
from operational import (
    monitoring_audit as audit,  # noqa: E402
    monitoring_audit_entry as entry,  # noqa: E402
    monitoring_audit_registry as registry,  # noqa: E402
)

OWN = json.loads(pathlib.Path(audit.SPECS_FILE).read_text(encoding="utf-8"))["audit_alarms"]
CONDITIONS = audit.load_conditions()
START = utc(2031, 3, 4)
# Four days on the schedules' own clock: audits at 11:45 and 23:45, the sweep fifteen minutes before one.
AUDITS = [START + timedelta(days=d, hours=h, minutes=45) for d in range(4) for h in (11, 23)]
SWEEPS = [START + timedelta(days=d, hours=11, minutes=30) for d in range(4)]
DEPLOYS = [START + timedelta(hours=h) for h in range(1, 96, 3)]  # a deploy-triggered invoke every three hours
WARM = AUDITS[1] + timedelta(minutes=1)  # two runs done: the heartbeat has what it needs
END = START + timedelta(hours=96)


def _email_after(at):
    """The next 8 AM email."""
    eight = at.replace(hour=8, minute=0)
    return eight if eight > at else eight + timedelta(days=1)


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
        self.breaching = lambda name, at: False  # what the audited conditions do, when a test says so
        fakes = {"cloudwatch": FakeCloudWatch(CONDITIONS, self._value), "s3": self.s3}
        monkeypatch.setattr(boto3, "client", lambda service, **kw: fakes.get(service))

    def _value(self, name, at):
        return (breaching_value if self.breaching(name, at) else quiet_value)(CONDITIONS[name])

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

    def red(self, name, at, condition=None):
        """Whether the alarm's rule holds on the window ending at `at`."""
        condition = condition or OWN[name]
        (term,) = [q for q in condition["queries"] if "MetricStat" in q]
        expression = next(q["Expression"] for q in condition["queries"] if "Expression" in q)
        assert expression == f"FILL({term['Id']}, 0)"
        return audit.window_state(self._series(term, at, condition["evaluation_periods"]), condition) == "alarm"

    def first_alarm(self, name, condition=None):
        """The first minute the alarm is red once it has two runs behind it (or None)."""
        at = WARM
        while at <= END:
            if self.red(name, at, condition):
                return at
            at += timedelta(minutes=1)
        return None

    def emailed(self, at, monkeypatch):
        """The audit's alarms the daily email sent at `at` would list, chosen by that email's own code.
        An alarm is red for it only if it is red at every evaluation of the hour before: CloudWatch
        evaluates a rule this long about once an hour, at an instant of its own."""
        digest = _digest_module(monkeypatch)
        red = [n for n in registry.AUDIT_ALARMS if all(self.red(n, at - timedelta(minutes=m)) for m in range(0, 61, 5))]
        rows = [
            {"AlarmName": n, "AlarmActions": [f"arn:aws:sns:us-west-2:000000000000:{t}" for t in TOPICS], "StateTransitionedTimestamp": at}
            for n in red
        ]
        digest.cloudwatch = type("Cw", (), {"describe_alarms": staticmethod(lambda **kw: {"MetricAlarms": rows})})
        groups = digest._important_groups(digest._fetch_standing_alarms())
        assert all(g["family"] != m["name"] for g in groups for m in g["members"]), "an alarm with no words of its own"
        return sorted(m["name"] for g in groups for m in g["members"])


#: The two topics the alarms publish to (tests/test_monitoring_audit_registry_6747.py holds the routing).
TOPICS = ("life-platform-alerts-digest", "life-platform-alerts")


def _digest_module(monkeypatch):
    monkeypatch.setenv("DIGEST_QUEUE_URL", "https://sqs.invalid/queue")
    from operational import alert_digest_lambda

    return alert_digest_lambda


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


SILENT, FAILED = registry.AUDIT_SILENT_ALARM, registry.AUDIT_FAILED_ALARM


@pytest.mark.parametrize("missed", [2, 3], ids=["midday", "night"])
def test_a_missed_audit_breaches_and_is_in_the_next_email(replay, monkeypatch, missed):
    """The sweep and the deploy-triggered invokes all succeed, and so does every other audit run."""
    _day(replay, [at for i, at in enumerate(AUDITS) if i != missed])
    breached = replay.first_alarm(SILENT)
    assert breached is not None
    late = breached - AUDITS[missed]
    # CloudWatch may evaluate a rule this long an hour later than the first minute it holds.
    assert timedelta(0) < late <= timedelta(hours=3) < timedelta(hours=registry.AUDIT_SILENT_TARGET_HOURS - 1)
    email = _email_after(AUDITS[missed])
    assert replay.emailed(email, monkeypatch) == [SILENT]
    assert replay.emailed(email - timedelta(days=1), monkeypatch) == []  # the day before was clean
    assert replay.emailed(email + timedelta(days=1), monkeypatch) == []  # and it does not linger
    # The control: the function's own invocation count, over the same days, never breaches.
    masked = json.loads(json.dumps(OWN[SILENT]))
    for query in masked["queries"]:
        if "MetricStat" in query:
            query["MetricStat"]["Metric"] = {"Namespace": "AWS/Lambda", "MetricName": "Invocations"}
    assert replay.first_alarm("control", masked) is None


@pytest.mark.parametrize("broken", [2, 3], ids=["midday", "night"])
def test_an_audit_that_raises_before_it_emits_breaches_and_is_in_the_next_email(replay, monkeypatch, broken):
    real = audit.audit

    def _raise_once(cloudwatch, now, *args, **kwargs):
        if now == AUDITS[broken]:
            raise RuntimeError("synthetic crash before anything is emitted")
        return real(cloudwatch, now, *args, **kwargs)

    monkeypatch.setattr(audit, "audit", _raise_once)
    _day(replay, AUDITS)
    silent = replay.first_alarm(SILENT)
    assert silent is not None and silent - AUDITS[broken] <= timedelta(hours=3)
    assert SILENT in replay.emailed(_email_after(AUDITS[broken]), monkeypatch)


def test_an_audit_that_could_not_read_its_conditions_is_a_missed_audit(replay, monkeypatch):
    def _unreadable(cloudwatch, calls):
        return {}, {name: "synthetic read failure" for name in CONDITIONS}

    _day(replay, AUDITS[:2])
    monkeypatch.setattr(audit, "fetch", _unreadable)
    replay.invoke(AUDIT_EVENT, AUDITS[2])
    monkeypatch.undo()
    assert replay.points[(registry.AUDIT_NAMESPACE, "RunCompleted")][-1][1] == 0
    assert replay.first_alarm(SILENT) is not None


def test_an_audit_that_dies_without_an_error_or_takes_the_wrong_branch_still_breaches(replay):
    """The run was invoked and returned success, but the audit did not complete."""
    _day(replay, AUDITS[:2])
    for at in AUDITS[2:]:
        replay.invoke({"mode": "not-the-audit"}, at)
    assert replay.first_alarm(SILENT) is not None


def test_a_synthetic_run_cannot_stand_in_for_a_missed_one(replay):
    _day(replay, AUDITS[:2])
    event = dict(AUDIT_EVENT, synthetic={"id": "case-1", "observe": {"slo-source-freshness": [1]}, "emit_verdict": True})
    for at in AUDITS[2:]:
        replay.invoke(event, at)
    assert replay.first_alarm(SILENT) is not None


def test_neither_alarm_breaches_when_every_audit_runs(replay, monkeypatch):
    _day(replay, AUDITS)
    assert [replay.first_alarm(name) for name in registry.AUDIT_ALARMS] == [None, None]
    assert len([key for key in replay.s3.puts if key.startswith(audit.RUNS_PREFIX)]) == len(AUDITS)
    assert replay.emailed(START + timedelta(days=2, hours=8), monkeypatch) == []


def test_the_night_the_clock_goes_back_does_not_breach(replay):
    """Twelve hours on the wall clock is thirteen that night."""
    _day(replay, [*AUDITS[:3], *(at + timedelta(hours=1) for at in AUDITS[3:])])
    assert replay.first_alarm(SILENT) is None


def test_a_metric_that_never_existed_breaches():
    """The heartbeat created before the first run: no datapoint at all, and missing data breaches."""
    condition = OWN[SILENT]
    assert condition["treat_missing"] == "breaching"
    assert audit.window_state([None] * condition["evaluation_periods"], condition) == "alarm"


# ── a new critical failure ─────────────────────────────────────────────────────

STANDING, NEW = "calibration-deadman", "life-platform-dlq-consumer-errors"


def test_a_standing_critical_does_not_hold_the_alarm_or_hide_a_new_one(replay, monkeypatch):
    """A red older than the audit itself is the baseline. One that begins later is in the next email."""
    assert registry.is_critical(STANDING) and registry.is_critical(NEW)
    begins = AUDITS[4] - timedelta(hours=3)
    replay.breaching = lambda name, at: name == STANDING or (name == NEW and begins <= at < begins + timedelta(minutes=20))
    _day(replay, AUDITS)
    first = replay.first_alarm(FAILED)
    assert first is not None and timedelta(0) <= first - AUDITS[4] <= timedelta(hours=registry.AUDIT_FAILED_TARGET_HOURS)
    assert replay.emailed(_email_after(AUDITS[4]), monkeypatch) == [FAILED]
    assert replay.emailed(_email_after(AUDITS[4]) + timedelta(days=1), monkeypatch) == []
    reports = [json.loads(replay.s3.objects[key]) for key in sorted(replay.s3.puts) if key.startswith(audit.RUNS_PREFIX)]
    assert all(STANDING in report["verdict"]["standing_critical"] for report in reports)
    assert [report["verdict"]["new_critical"] for report in reports] == [[], [], [], [], [NEW], [], [], []]


@pytest.mark.parametrize("hour", [1, 5, 10, 13, 20, 23])
def test_a_short_critical_failure_that_has_cleared_is_still_in_an_email(replay, monkeypatch, hour):
    """Ten minutes, at any time of day: in the first email after the audit run that follows it."""
    begins = START + timedelta(days=1, hours=hour)
    replay.breaching = lambda name, at: name == NEW and begins <= at < begins + timedelta(minutes=10)
    _day(replay, AUDITS)
    run = next(at for at in AUDITS if at > begins)
    assert FAILED in replay.emailed(_email_after(run), monkeypatch)
    assert _email_after(run) - begins <= timedelta(hours=33)


def test_both_alarms_hold_until_the_next_email_even_on_a_25_hour_day():
    """Midday run to the 8 AM after it, with the clock going back in between."""
    condition = OWN[FAILED]
    assert condition["datapoints_to_alarm"] == 1
    assert condition["evaluation_periods"] * condition["period"] >= registry.RED_UNTIL_EMAIL_HOURS * 3600
    midday_to_email = timedelta(hours=8 + 24 - 11.75 + 1)
    assert midday_to_email <= timedelta(hours=registry.RED_UNTIL_EMAIL_HOURS)
