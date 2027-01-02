"""tests/test_monitoring_audit_6747.py — the consolidated monitoring audit's engine (#6747).

DEFECT CLASSES OWNED
  * a condition that holds is not reported (every one of the generated conditions is driven
    to its breaching side and to its quiet side, so each check id has a fixture for every
    alarm it covers — the set is read from the generated file, never listed here);
  * a paused feature reported as failed;
  * a condition that could not be read, or that had no datapoint at all, reported as a pass;
  * a synthetic run that cannot be told from a real one, or that reaches the comparison, the
    heartbeat or the metric store;
  * a blip that began and cleared inside the look-back lost between two runs;
  * the audit doing anything but read and report (it may call three CloudWatch reads and put
    objects under its own prefix — the fakes have no other method, and an AST sweep holds
    the modules to that and to no model client).

Every run is given its clock (`NOW`): nothing here reads the wall clock.
"""

from __future__ import annotations

import ast
import json
import pathlib
import re
import sys
from datetime import timedelta

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
for _p in (str(ROOT / "lambdas"), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fakes_monitoring_6747 import FakeCloudWatch, FakeS3, breaching_value, quiet_value, utc  # noqa: E402
from operational import (
    monitoring_audit as audit,  # noqa: E402
    monitoring_audit_registry as registry,  # noqa: E402
)

NOW = utc(2031, 3, 4, 13, 17)  # a fixed instant; floors to 13:15
CONDITIONS = audit.load_conditions()
NEVER_PAUSED = lambda source: False  # noqa: E731


def _run(conditions, values_for, source_paused=NEVER_PAUSED, **fake_kwargs):
    fake = FakeCloudWatch(conditions, values_for, **fake_kwargs)
    return audit.audit(fake, NOW, conditions=conditions, source_paused=source_paused), fake


def _only(name):
    return {name: CONDITIONS[name]}


def _row(report, name):
    return report["checks"][registry.REPLACED[name][0]]["alarms"][name]


# ── every condition, both sides: the per-check fixtures ────────────────────────


def test_every_condition_fails_when_it_holds_and_passes_when_it_does_not():
    """One test over the whole generated set (a per-alarm parametrization would be 125 gates
    in the census): each offender is collected and reported together."""
    offenders = []
    for name, condition in sorted(CONDITIONS.items()):
        holds, _ = _run(_only(name), lambda n, at, c=condition: breaching_value(c))
        quiet, _ = _run(_only(name), lambda n, at, c=condition: quiet_value(c))
        if "schedule_disabled" in condition.get("pause", {}):  # statically off: paused whatever the data says
            if {_row(holds, name)["status"], _row(quiet, name)["status"]} != {audit.PAUSED}:
                offenders.append(f"{name}: a condition on a function with no enabled schedule did not report paused")
            continue
        if _row(holds, name)["status"] != audit.FAIL:
            offenders.append(f"{name}: breaching series reported {_row(holds, name)['status']}")
        if _row(quiet, name)["status"] != audit.PASS:
            offenders.append(f"{name}: quiet series reported {_row(quiet, name)['status']}")
        check_id = registry.REPLACED[name][0]
        if holds["checks"][check_id]["status"] != audit.FAIL:
            offenders.append(f"{name}: its check {check_id} did not fail with it")
    assert not offenders, "\n".join(offenders)


def test_every_check_id_has_conditions_to_evaluate():
    covered = {registry.REPLACED[name][0] for name in CONDITIONS}
    assert covered == set(registry.CHECKS)


def test_an_absence_condition_fails_on_no_data_at_all():
    """A heartbeat (missing data breaching) is the case where NOTHING comes back."""
    heartbeats = [n for n, c in CONDITIONS.items() if c["treat_missing"] == "breaching"]
    assert heartbeats, "the generated set has no absence condition — the fixture lost its subject"
    offenders = [n for n in heartbeats if _row(_run(_only(n), lambda name, at: None)[0], n)["status"] != audit.FAIL]
    assert not offenders, offenders


def test_a_condition_with_no_data_at_all_is_named_no_data_never_a_pass():
    quiet = [n for n, c in CONDITIONS.items() if c["treat_missing"] != "breaching" and "schedule_disabled" not in c.get("pause", {})]
    assert quiet
    offenders = []
    for name in quiet:
        report, _ = _run(_only(name), lambda n, at: None)
        if _row(report, name)["status"] != audit.NO_DATA or name not in report["verdict"]["no_data"]:
            offenders.append(name)
        if report["checks"][registry.REPLACED[name][0]]["status"] == audit.PASS:
            offenders.append(f"{name}: its check passed on nothing")
    assert not offenders, offenders


def test_a_series_missing_from_the_response_or_only_partly_returned_is_an_error():
    name = next(n for n, c in sorted(CONDITIONS.items()) if c["treat_missing"] == "notBreaching")

    class Short(FakeCloudWatch):
        def get_metric_data(self, **kwargs):
            page = super().get_metric_data(**kwargs)
            return self.shorten(page)

    for shorten in (
        lambda page: {"MetricDataResults": []},
        lambda page: {"MetricDataResults": [dict(r, StatusCode="PartialData") for r in page["MetricDataResults"]]},
        lambda page: {"MetricDataResults": [dict(r, StatusCode="Forbidden") for r in page["MetricDataResults"]]},
    ):
        fake = Short(_only(name), lambda n, at: quiet_value(CONDITIONS[n]))
        fake.shorten = shorten
        report = audit.audit(fake, NOW, conditions=_only(name), source_paused=NEVER_PAUSED)
        assert _row(report, name)["status"] == audit.ERROR


def test_a_series_completed_on_a_later_page_is_read_whole():
    name = next(n for n, c in sorted(CONDITIONS.items()) if c["treat_missing"] == "notBreaching")

    class Paged(FakeCloudWatch):
        def get_metric_data(self, **kwargs):
            page = super().get_metric_data(**{k: v for k, v in kwargs.items() if k != "NextToken"})
            if "NextToken" in kwargs:
                return page
            return {"MetricDataResults": [dict(r, StatusCode="PartialData") for r in page["MetricDataResults"]], "NextToken": "t"}

    report = audit.audit(Paged(_only(name), lambda n, at: quiet_value(CONDITIONS[n])), NOW, _only(name), NEVER_PAUSED)
    assert _row(report, name)["status"] == audit.PASS


# ── paused is not failed ───────────────────────────────────────────────────────


def _source_condition():
    return next(n for n, c in sorted(CONDITIONS.items()) if "source" in c.get("pause", {}))


def test_a_paused_source_reports_paused_never_failed():
    name = _source_condition()
    source = CONDITIONS[name]["pause"]["source"]
    breaching = lambda n, at: breaching_value(CONDITIONS[n])  # noqa: E731
    paused, _ = _run(_only(name), breaching, source_paused=lambda s: s == source)
    row = _row(paused, name)
    assert row["status"] == audit.PAUSED and source in row["reason"]
    assert row["breached"] is True  # what the data said is kept beside the verdict
    assert name in paused["verdict"]["paused"]
    assert name not in paused["verdict"]["failing"] and name not in paused["verdict"]["critical_failing"]
    # Control: the same data with the source live is a failure.
    live, _ = _run(_only(name), breaching)
    assert _row(live, name)["status"] == audit.FAIL


def test_a_check_is_paused_only_when_every_row_is_paused():
    assert audit.check_status({"a": {"status": audit.PAUSED}, "b": {"status": audit.PAUSED}}) == audit.PAUSED
    assert audit.check_status({"a": {"status": audit.PAUSED}, "b": {"status": audit.PASS}}) == audit.PASS
    assert audit.check_status({"a": {"status": audit.PAUSED}, "b": {"status": audit.FAIL}}) == audit.FAIL
    assert audit.check_status({"a": {"status": audit.PASS}, "b": {"status": audit.ERROR}}) == audit.ERROR
    assert audit.check_status({"a": {"status": audit.NO_DATA}, "b": {"status": audit.PAUSED}}) == audit.NO_DATA
    assert audit.check_status({"a": {"status": audit.NO_DATA}, "b": {"status": audit.PASS}}) == audit.PASS


def test_a_disabled_schedule_pauses_an_absence_condition():
    condition = dict(next(iter(CONDITIONS.values())), pause={"schedule_disabled": "some-function"})
    assert "some-function" in audit.paused_reason(condition, NEVER_PAUSED)
    assert audit.paused_reason(dict(condition, pause={"source": "x"}), NEVER_PAUSED) is None


def test_the_source_pause_reads_the_source_registry():
    from ingestion.source_registry import SOURCE_REGISTRY

    paused = [s for s, row in SOURCE_REGISTRY.items() if row.get("paused")]
    live = [s for s, row in SOURCE_REGISTRY.items() if not row.get("paused")]
    assert paused and live
    assert audit._source_paused(paused[0]) is True and audit._source_paused(live[0]) is False


# ── the rule ───────────────────────────────────────────────────────────────────

_METRIC = {"Namespace": "LifePlatform/Synthetic", "MetricName": "M"}
_QUERY = {"Id": "m", "MetricStat": {"Metric": _METRIC, "Period": 3600, "Stat": "Maximum"}, "ReturnData": True}
RULE = {
    "queries": [_QUERY],
    "return_id": "m",
    "comparison": "GreaterThanOrEqualToThreshold",
    "threshold": 1.0,
    "datapoints_to_alarm": 2,
    "evaluation_periods": 3,
    "period": 3600,
}


@pytest.mark.parametrize(
    "treat_missing, window, expected",
    [
        ("notBreaching", [1, 1, None], "alarm"),
        ("notBreaching", [1, None, None], "ok"),
        ("breaching", [1, None, 0], "alarm"),
        ("breaching", [0, 0, None], "ok"),
        ("missing", [None, None, None], "no_data"),
        ("missing", [1, None, 1], "alarm"),
        ("ignore", [None, None, None], "no_data"),
        ("ignore", [0, 1, None], "ok"),
    ],
)
def test_window_state_applies_m_of_n_with_the_missing_data_rule(treat_missing, window, expected):
    assert audit.window_state(window, dict(RULE, treat_missing=treat_missing)) == expected


def test_a_blip_inside_the_lookback_is_still_a_finding():
    """It began and cleared hours before the run: not breaching now, but reported, with when."""
    condition = dict(RULE, treat_missing="notBreaching", datapoints_to_alarm=1, evaluation_periods=1)
    end = audit.aligned(NOW)
    blip = int((end - timedelta(hours=6)).timestamp())
    result = audit.evaluate(condition, {blip: 5.0}, end)
    assert result["breached"] is True and result["breaching_now"] is False
    # The first minute-step window that holds the datapoint's own minute.
    assert result["first_breach_at"] == result["stretches"][0][0] == (end - timedelta(hours=6, minutes=-1)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_a_blip_older_than_the_lookback_is_not_a_finding():
    condition = dict(RULE, treat_missing="notBreaching", datapoints_to_alarm=1, evaluation_periods=1)
    end = audit.aligned(NOW)
    old = int((end - timedelta(hours=registry.LOOKBACK_HOURS + 4)).timestamp())
    assert audit.evaluate(condition, {old: 5.0}, end)["breached"] is False


def test_the_lookback_covers_the_gap_between_two_runs():
    """Two runs are 12 h apart, and 13 h on the night the clock goes back; the look-back must overlap both."""
    assert registry.LOOKBACK_HOURS * 3600 >= 13 * 3600 + audit.ABSENCE_GRACE_SECONDS
    assert all(0 < check.latency_target_hours <= registry.LOOKBACK_HOURS for check in registry.CHECKS.values())


# ── reading: the plan, and a read that fails ───────────────────────────────────


def test_the_plan_keeps_ids_unique_and_calls_under_the_limit():
    calls = audit.plan(CONDITIONS, audit.aligned(NOW))
    returned = []
    for call in calls:
        ids = [q["Id"] for q in call["queries"]]
        assert len(ids) == len(set(ids)) and len(ids) <= audit.MAX_QUERIES_PER_CALL
        assert all(re.fullmatch(r"[a-z][a-zA-Z0-9_]*", i) for i in ids)
        assert call["start"] < call["end"] <= audit.aligned(NOW)
        returned += list(call["returns"].values())
    assert set(returned) == set(CONDITIONS)
    # Read once when it can be re-aggregated; once per phase otherwise.
    for name, condition in CONDITIONS.items():
        assert (returned.count(name) == 1) == audit.grid_of(condition).rolled, name


def test_what_a_run_asks_of_the_metric_store_is_reported_and_bounded():
    """GetMetricData is charged per metric requested, so the sliding windows may not grow it unseen."""
    report, fake = _run(CONDITIONS, lambda n, at: quiet_value(CONDITIONS[n]))
    asked = sum(1 for call in fake.metric_calls for q in call["MetricDataQueries"] if "MetricStat" in q)
    assert report["reads"] == {"calls": len(fake.metric_calls), "metrics_requested": asked}
    assert len(CONDITIONS) < asked <= 500 and len(fake.metric_calls) <= 120


def test_an_expression_is_rewritten_to_its_qualified_ids():
    name = next(n for n, c in sorted(CONDITIONS.items()) if any("Expression" in q for q in c["queries"]))
    queries, returned = audit._qualified(7, CONDITIONS[name])
    ids = {q["Id"] for q in queries}
    expression = next(q["Expression"] for q in queries if "Expression" in q)
    assert returned in ids and all(i.startswith("q7_") for i in ids)
    for original in CONDITIONS[name]["queries"]:
        if "MetricStat" in original:
            assert f"q7_{original['Id']}" in expression
            assert not re.search(rf"(?<!q7_)\b{re.escape(original['Id'])}\b", expression)


def test_a_read_that_fails_is_an_error_never_a_pass_and_counts_when_critical():
    critical = next(n for n in sorted(CONDITIONS) if registry.is_critical(n))
    routine = next(n for n in sorted(CONDITIONS) if not registry.is_critical(n))
    conditions = {critical: CONDITIONS[critical], routine: CONDITIONS[routine]}
    report, _ = _run(conditions, lambda n, at: 0, fail_metric_data=RuntimeError("synthetic read failure"))
    assert _row(report, critical)["status"] == audit.ERROR and _row(report, routine)["status"] == audit.ERROR
    assert "GetMetricData failed" in _row(report, critical)["reason"]
    assert critical in report["verdict"]["critical_failing"] and routine not in report["verdict"]["critical_failing"]
    assert set(conditions) <= set(report["verdict"]["errored"]) and not report["verdict"]["failing"]


def test_an_alarm_with_no_generated_condition_is_an_error_row():
    name = sorted(CONDITIONS)[0]
    report, _ = _run(_only(name), lambda n, at: quiet_value(CONDITIONS[n]))
    missing = sorted(set(registry.REPLACED) - {name})
    assert sorted(report["verdict"]["errored"]) == missing


# ── the report and the handler body ────────────────────────────────────────────


def _clean_fake():
    return FakeCloudWatch(CONDITIONS, lambda n, at: quiet_value(CONDITIONS[n]))


def test_the_emf_line_carries_the_counts_the_audit_alarm_reads():
    critical = next(n for n in sorted(CONDITIONS) if registry.is_critical(n))
    report, _ = _run(_only(critical), lambda n, at: breaching_value(CONDITIONS[n]))
    line = json.loads(audit.emf_line(report))
    spec = line["_aws"]["CloudWatchMetrics"][0]
    assert spec["Namespace"] == registry.AUDIT_NAMESPACE and spec["Dimensions"] == [[]]
    assert {m["Name"] for m in spec["Metrics"]} == {
        "RunCompleted",
        "FailCount",
        "CriticalFailCount",
        "NewCriticalFailCount",
        "PausedCount",
        "ErrorCount",
    }
    assert line["CriticalFailCount"] >= 1 and line["FailCount"] == 1
    assert line["RunCompleted"] == 0  # every other condition had no row that could be read


def _report_with(errored=()):
    rows = {n: {"critical": registry.is_critical(n), "status": audit.ERROR if n in errored else audit.PASS} for n in registry.REPLACED}
    return audit.build_report(audit.aligned(NOW), rows)


def _completed(report):
    return json.loads(audit.emf_line(report))["RunCompleted"]


def test_a_run_that_could_not_read_its_conditions_is_not_a_completed_run():
    critical = sorted(n for n in registry.REPLACED if registry.is_critical(n))
    routine = sorted(n for n in registry.REPLACED if not registry.is_critical(n) and registry.REPLACED[n][0] == "A-FRESH")
    assert _completed(_report_with()) == 1
    # One unreadable critical condition blocks it, whichever it is.
    assert [n for n in critical if _completed(_report_with([n])) != 0] == []
    # A stray routine series does not; more than the allowance does.
    allowed = audit.MAX_UNREADABLE_ROUTINE
    assert _completed(_report_with(routine[:allowed])) == 1
    over = _report_with(routine[: allowed + 1])
    assert _completed(over) == 0 and f"{allowed + 1} routine" in over["verdict"]["incomplete_because"][0]
    # Every routine condition unreadable, every critical one fine: the case that used to count as complete.
    everything = [n for n in registry.REPLACED if not registry.is_critical(n)]
    assert _completed(_report_with(everything)) == 0
    # A check with nothing readable blocks it even inside the allowance.
    alone = next(
        c for c in registry.CHECKS if len(registry.alarms_of(c)) <= allowed and not any(map(registry.is_critical, registry.alarms_of(c)))
    )
    assert _completed(_report_with(registry.alarms_of(alone))) == 0


def test_a_condition_unreadable_twice_in_a_row_ends_the_allowance():
    routine = [n for n in registry.alarms_of("A-ERR") if not registry.is_critical(n)][:2]

    def after(errored, previous):
        return audit.compare_with_previous(_report_with(errored), previous, previous is not None, CONDITIONS)

    first = after(routine, None)
    assert _completed(first) == 1
    second = after(routine[1:], first)
    assert _completed(second) == 0 and second["verdict"]["incomplete_because"] == [f"not readable in two runs in a row: {routine[1]}"]
    assert _completed(after(routine[1:], second)) == 0  # for as long as it lasts
    assert _completed(after(routine[:1], second)) == 1  # a different one starts its own allowance
    assert _completed(after([], second)) == 1


# ── new against standing ───────────────────────────────────────────────────────

CRITICAL = "life-platform-dlq-consumer-errors"  # 300 s, 1 of 1
STANDING = "calibration-deadman"


def _stored(at, breaching, conditions=None):
    """A stored run report at `at`, where `breaching(name, moment)` says what was breaching when."""
    conditions = conditions or {n: CONDITIONS[n] for n in (CRITICAL, STANDING)}
    fake = FakeCloudWatch(conditions, lambda n, m: breaching_value(conditions[n]) if breaching(n, m) else quiet_value(conditions[n]))
    rows = audit.audit(fake, at, conditions, NEVER_PAUSED)
    kept = {n: _row(rows, n) for n in conditions}
    return audit.build_report(audit.aligned(at), kept)


def _new(report, previous, had_earlier=True):
    return audit.compare_with_previous(report, previous, had_earlier, CONDITIONS)["verdict"]["new_critical"]


def test_only_a_critical_condition_that_began_failing_since_the_last_report_is_new():
    first, second = NOW, NOW + timedelta(hours=12)
    always = lambda n, m: n == STANDING  # noqa: E731
    before = _stored(first, always)
    assert before["verdict"]["critical_failing"] == [STANDING]
    # A red that stands is not new, and it does not hide the one that is.
    begins = second - timedelta(hours=5)
    after = _stored(second, lambda n, m: n == STANDING or begins <= m < begins + timedelta(minutes=10))
    assert _new(after, before) == [CRITICAL]
    assert after["verdict"]["standing_critical"] == [STANDING] and after["verdict"]["critical_failing"] == [STANDING, CRITICAL]
    assert _new(_stored(second, always), before) == []


def test_the_overlap_does_not_report_one_failure_twice_and_a_second_episode_is_new():
    first, second = NOW, NOW + timedelta(hours=12)
    early = first - timedelta(hours=1)  # inside both look-backs
    one = lambda n, m: n == CRITICAL and early <= m < early + timedelta(minutes=10)  # noqa: E731
    before = _stored(first, one)
    assert before["verdict"]["critical_failing"] == [CRITICAL]
    again = _stored(second, one)
    assert again["verdict"]["critical_failing"] == [CRITICAL] and _new(again, before) == []
    later = first + timedelta(hours=6)
    assert _new(_stored(second, lambda n, m: one(n, m) or (n == CRITICAL and later <= m < later + timedelta(minutes=5))), before) == [
        CRITICAL
    ]


def test_the_rule_for_a_missing_previous_report():
    standing = lambda: _stored(NOW, lambda n, m: n == STANDING)  # noqa: E731
    # The first run ever is the baseline: nothing is new, and what stands is still named.
    report = standing()
    assert _new(report, None, had_earlier=False) == [] and report["compared_with"] == "baseline"
    assert report["verdict"]["standing_critical"] == [STANDING]
    # Reports exist but the newest cannot be read: everything failing counts as new.
    report = standing()
    assert _new(report, None, had_earlier=True) == [STANDING] and report["compared_with"] == "unreadable"


def test_an_unreadable_critical_condition_is_new_once():
    fine, errored = _report_with(), _report_with([CRITICAL])
    assert _new(errored, fine) == [CRITICAL]
    assert _new(_report_with([CRITICAL]), errored) == []


def test_the_previous_report_is_the_newest_earlier_one():
    s3 = FakeS3()
    assert audit.previous_report(s3, "b", f"{audit.RUNS_PREFIX}2031/03/04/131500Z.json") == (None, False)
    for hour in ("011500", "131500"):
        s3.objects[f"{audit.RUNS_PREFIX}2031/03/04/{hour}Z.json"] = json.dumps({"schema": audit.REPORT_SCHEMA, "at": hour}).encode()
    found, earlier = audit.previous_report(s3, "b", f"{audit.RUNS_PREFIX}2031/03/04/131500Z.json")
    assert found["at"] == "011500" and earlier is True
    s3.objects[f"{audit.RUNS_PREFIX}2031/03/04/011500Z.json"] = b"not json"
    assert audit.previous_report(s3, "b", f"{audit.RUNS_PREFIX}2031/03/04/131500Z.json") == (None, True)


def test_run_stores_one_report_under_its_prefix_and_says_report_only(monkeypatch):
    from operational import monitoring_audit_compare

    monkeypatch.setattr(monitoring_audit_compare, "run_due", lambda **kw: {"days": [], "weeks": []})
    s3, emitted = FakeS3(), []
    response = audit.run({"mode": registry.AUDIT_EVENT_MODE}, cloudwatch=_clean_fake(), s3=s3, bucket="b", now=NOW, emit=emitted.append)
    body = json.loads(response["body"])
    assert s3.puts == ["monitoring-audit/runs/2031/03/04/131500Z.json"] == [body["report_key"]]
    stored = json.loads(s3.objects[s3.puts[0]])
    assert stored["schema"] == audit.REPORT_SCHEMA and stored["report_only"] is True and body["report_only"] is True
    assert body["failing"] == 0 and body["critical_failing"] == 0
    assert any(line.startswith("[AUDIT] VERDICT report-only") for line in emitted)
    assert sum(1 for line in emitted if line.startswith("{")) == 1  # exactly one EMF line


def test_a_dry_run_stores_nothing_and_emits_no_metric():
    s3, emitted = FakeS3(), []
    response = audit.run({}, cloudwatch=_clean_fake(), s3=s3, bucket="b", now=NOW, dry_run=True, emit=emitted.append)
    assert s3.puts == [] and json.loads(response["body"])["report_key"] is None
    assert not any(line.startswith("{") for line in emitted)


def test_a_comparison_failure_does_not_cost_the_run_its_report(monkeypatch):
    from operational import monitoring_audit_compare

    def _boom(**kwargs):
        raise RuntimeError("synthetic comparison failure")

    monkeypatch.setattr(monitoring_audit_compare, "run_due", _boom)
    s3 = FakeS3()
    response = audit.run({}, cloudwatch=_clean_fake(), s3=s3, bucket="b", now=NOW, emit=lambda line: None)
    assert len(s3.puts) == 1 and "synthetic comparison failure" in json.loads(response["body"])["compared"]["error"]


def test_only_the_audit_mode_is_an_audit_event():
    assert audit.is_audit_event({"mode": registry.AUDIT_EVENT_MODE})
    for event in ({}, None, {"mode": "other"}, {"skip_ai": True}, {"source": "aws.events"}, "monitoring_audit"):
        assert not audit.is_audit_event(event)


# ── synthetic runs ─────────────────────────────────────────────────────────────


class _NoCloudWatch:
    def __getattr__(self, name):
        raise AssertionError(f"a synthetic run called cloudwatch.{name}")


def _synthetic(observe, **extra):
    s3, emitted = FakeS3(), []
    event = {"mode": registry.AUDIT_EVENT_MODE, "synthetic": {"id": "case-1", "observe": observe, **extra}}
    response = audit.run(event, cloudwatch=_NoCloudWatch(), s3=s3, bucket="b", now=NOW, emit=emitted.append)
    assert len(s3.puts) == 1
    return json.loads(s3.objects[s3.puts[0]]), json.loads(response["body"]), s3.puts[0], emitted


@pytest.mark.parametrize(
    "name, points",
    [
        ("life-platform-ingestion-dlq-messages", [2]),  # a dead-letter queue with messages
        ("slo-source-freshness", [1]),  # one source stale
        ("ingest-auth-unhealthy-todoist", "breaching"),  # a sign-in unhealthy
        ("daily-brief-no-invocations-24h", []),  # a scheduled job stopped: nothing at all came back
        ("chronicle-autopublish-held", [1]),  # a publishing hold
    ],
)
def test_each_synthetic_failure_is_detected_and_tagged(name, points):
    if points == "breaching":
        points = [breaching_value(CONDITIONS[name])] * CONDITIONS[name]["evaluation_periods"]
    report, body, key, emitted = _synthetic({name: points})
    assert report["verdict"]["failing"] == [name] and report["tag"] == body["tag"] == "SYNTHETIC"
    assert key.startswith("monitoring-audit/synthetic/") and key.endswith("-case-1.json")
    assert set(report["checks"]) == {registry.REPLACED[name][0]}  # nothing it did not name
    assert all("SYNTHETIC case-1" in line for line in emitted) and body["compared"] == {}


def test_a_synthetic_pause_flag_reports_paused_not_failed():
    name = _source_condition()
    source = CONDITIONS[name]["pause"]["source"]
    breaching = [breaching_value(CONDITIONS[name])] * CONDITIONS[name]["evaluation_periods"]
    report, *_ = _synthetic({name: breaching}, paused_sources=[source])
    assert report["verdict"]["paused"] == [name] and not report["verdict"]["failing"] and not report["verdict"]["critical_failing"]
    report, *_ = _synthetic({name: "unreadable"})
    assert report["verdict"]["errored"] == [name]


def test_a_synthetic_run_writes_a_metric_only_on_request_and_never_the_heartbeat():
    critical = "life-platform-ingestion-dlq-messages"
    assert registry.is_critical(critical)
    *_, emitted = _synthetic({critical: [1]})
    assert not any(line.startswith("{") for line in emitted)
    *_, emitted = _synthetic({critical: [1]}, emit_verdict=True)
    (line,) = [json.loads(text) for text in emitted if text.startswith("{")]
    assert line["NewCriticalFailCount"] == 1 and line["Synthetic"] == "case-1"
    assert [m["Name"] for m in line["_aws"]["CloudWatchMetrics"][0]["Metrics"]] == ["NewCriticalFailCount"]
    assert registry.HEARTBEAT_METRIC not in line


def test_a_malformed_synthetic_request_raises_and_never_becomes_a_real_run():
    good = {"id": "x", "observe": {"slo-source-freshness": [1]}}
    for bad in (
        None,
        {},
        {"id": "x"},
        {"id": "x", "observe": {}},
        {"id": "../runs/x", "observe": good["observe"]},
        {"id": "x", "observe": {"an-alarm-not-audited": [1]}},
        {"id": "x", "observe": {"slo-source-freshness": "stale"}},
        {"id": "x", "observe": {"slo-source-freshness": [True]}},
        dict(good, paused_sources=["not-a-source"]),
        dict(good, emit_verdict="yes"),
        dict(good, surprise=1),
    ):
        s3 = FakeS3()
        with pytest.raises(ValueError):
            audit.run({"synthetic": bad}, cloudwatch=_NoCloudWatch(), s3=s3, bucket="b", now=NOW, emit=lambda line: None)
        assert s3.puts == []


# ── report-only and deterministic, structurally ────────────────────────────────

AUDIT_MODULES = ("monitoring_audit.py", "monitoring_audit_compare.py", "monitoring_audit_registry.py")
ALLOWED_CLOUDWATCH = {"get_metric_data", "describe_alarm_history", "describe_alarms"}
ALLOWED_S3 = {"put_object", "get_object", "list_objects_v2"}


def test_the_audit_modules_only_read_cloudwatch_and_call_no_model():
    offenders = []
    for filename in AUDIT_MODULES:
        tree = ast.parse((ROOT / "lambdas" / "operational" / filename).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] + [getattr(node, "module", "") or ""]
                if any(part in name for name in names for part in ("bedrock", "ai_calls", "anthropic", "boto3")):
                    offenders.append(f"{filename}: imports {names}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                if node.func.value.id == "cloudwatch" and node.func.attr not in ALLOWED_CLOUDWATCH:
                    offenders.append(f"{filename}: cloudwatch.{node.func.attr}")
                if node.func.value.id == "s3" and node.func.attr not in ALLOWED_S3:
                    offenders.append(f"{filename}: s3.{node.func.attr}")
    assert not offenders, offenders


def test_every_s3_write_is_under_the_audit_prefix():
    from operational import monitoring_audit_compare as compare

    assert audit.RUNS_PREFIX.startswith(audit.REPORT_PREFIX) and not audit.REPORT_PREFIX.startswith("generated/")
    assert compare.DAILY_PREFIX.startswith(audit.REPORT_PREFIX) and compare.WEEKLY_PREFIX.startswith(audit.REPORT_PREFIX)
    assert audit.SYNTHETIC_PREFIX.startswith(audit.REPORT_PREFIX) and not audit.SYNTHETIC_PREFIX.startswith(audit.RUNS_PREFIX)


def test_the_report_prefix_is_not_publicly_readable():
    """No statement that allows an anonymous principal covers a key under the audit's prefix."""
    import fnmatch

    policy = json.loads((ROOT / "deploy" / "bucket_policy.json").read_text(encoding="utf-8"))
    public = []
    for statement in policy["Statement"]:
        if statement["Effect"] == "Allow" and statement["Principal"] in ("*", {"AWS": "*"}):
            resources = statement["Resource"]
            public += [resources] if isinstance(resources, str) else resources
    assert public, "the policy has no public statement — this guard lost its subject"
    for prefix in (audit.RUNS_PREFIX, audit.SYNTHETIC_PREFIX, audit.REPORT_PREFIX + "compare/daily/"):
        key = f"arn:aws:s3:::matthew-life-platform/{prefix}x.json"
        assert not [r for r in public if fnmatch.fnmatchcase(key, r)]
