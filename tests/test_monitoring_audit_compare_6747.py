"""tests/test_monitoring_audit_compare_6747.py — alarm transitions against audit findings (#6747).

DEFECT CLASSES OWNED
  * a transition into ALARM the audit never reported counted as matched (or not counted);
  * a transition no audit run could have seen counted as a miss, or a miss hidden as "uncovered";
  * a paused feature's transition counted as a miss;
  * a day compared before its last match deadline has passed;
  * a daily or weekly record rewritten, or a missed one never made up;
  * an alarm that stood in ALARM all day read as having no alarm state, or its silence missed;
  * a synthetic report counted as a real audit run.

The alarm-history fixture is the API's documented item shape (HistoryData as a JSON string);
every name, time and state in it is synthetic. Every call is given its clock.
"""

from __future__ import annotations

import json
import pathlib
import sys
from datetime import date, timedelta

ROOT = pathlib.Path(__file__).resolve().parent.parent
for _p in (str(ROOT / "lambdas"), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fakes_monitoring_6747 import FakeCloudWatch, FakeS3, history_item, utc  # noqa: E402
from operational import (
    monitoring_audit as audit,  # noqa: E402
    monitoring_audit_compare as compare,  # noqa: E402
    monitoring_audit_registry as registry,  # noqa: E402
)

DAY = date(2031, 3, 4)
CRITICAL = next(n for n in sorted(registry.REPLACED) if registry.is_critical(n))
ROUTINE = next(n for n in sorted(registry.REPLACED) if not registry.is_critical(n))
OTHER = [n for n in sorted(registry.REPLACED) if n not in (CRITICAL, ROUTINE)][0]


def _report(run_at, statuses: dict[str, str]) -> dict:
    """A run report in the audit's own shape, built by the audit's own builder."""
    rows = {name: {"critical": registry.is_critical(name), "status": statuses.get(name, audit.PASS)} for name in registry.REPLACED}
    return audit.build_report(run_at, rows)


def _transition(alarm, at, old="OK", new="ALARM"):
    return {"alarm": alarm, "at": at, "old": old, "new": new}


def test_states_are_read_from_the_history_item_shape():
    item = history_item(ROUTINE, utc(2031, 3, 4, 9), "OK", "ALARM")
    assert isinstance(item["HistoryData"], str)
    assert compare.states_of(item) == ("OK", "ALARM")
    assert compare.states_of({"HistoryData": "not json"}) == (None, None)


def test_read_history_keeps_only_audited_alarms():
    history = [
        history_item(ROUTINE, utc(2031, 3, 4, 9), "OK", "ALARM"),
        history_item("an-alarm-the-audit-does-not-evaluate", utc(2031, 3, 4, 10), "OK", "ALARM"),
    ]
    fake = FakeCloudWatch({}, lambda n, at: None, history=history)
    rows = compare.read_history(fake, utc(2031, 3, 4), utc(2031, 3, 5))
    assert [(r["alarm"], r["new"]) for r in rows] == [(ROUTINE, "ALARM")]


def test_classify_puts_each_transition_in_exactly_one_class():
    at = utc(2031, 3, 4, 9)
    inside = at + timedelta(hours=4)
    late = at + compare.target_of(ROUTINE) + timedelta(hours=1)
    assert compare.classify(_transition(ROUTINE, at), [_report(inside, {ROUTINE: audit.FAIL})]) == compare.MATCHED
    assert compare.classify(_transition(ROUTINE, at), [_report(inside, {ROUTINE: audit.PAUSED})]) == compare.MATCHED_PAUSED
    assert compare.classify(_transition(ROUTINE, at), [_report(inside, {ROUTINE: audit.HELD_OVER})]) == compare.MATCHED
    assert compare.classify(_transition(ROUTINE, at), [_report(inside, {})]) == compare.UNMATCHED
    # A run that reported a DIFFERENT alarm failing is not a match.
    assert compare.classify(_transition(ROUTINE, at), [_report(inside, {OTHER: audit.FAIL})]) == compare.UNMATCHED
    # A finding after the target window does not match; with no run inside it the transition is uncovered.
    assert compare.classify(_transition(ROUTINE, at), [_report(late, {ROUTINE: audit.FAIL})]) == compare.UNCOVERED
    # A run BEFORE the transition cannot have seen it.
    assert compare.classify(_transition(ROUTINE, at), [_report(at - timedelta(hours=1), {ROUTINE: audit.FAIL})]) == compare.UNCOVERED


def test_the_target_window_is_the_latency_target_plus_the_lookback_overlap():
    check = registry.CHECKS[registry.REPLACED[ROUTINE][0]]
    assert compare.target_of(ROUTINE) == timedelta(hours=max(check.latency_target_hours, registry.LOOKBACK_HOURS))


def test_compare_day_counts_only_that_days_transitions_into_alarm():
    runs = [_report(utc(2031, 3, 4, 13, 15), {ROUTINE: audit.FAIL}), _report(utc(2031, 3, 5, 1, 15), {})]
    history = [
        _transition(ROUTINE, utc(2031, 3, 4, 9)),  # matched by the 13:15 run
        _transition(CRITICAL, utc(2031, 3, 4, 14)),  # covered by the 01:15 run, which did not report it
        _transition(ROUTINE, utc(2031, 3, 4, 20), old="ALARM", new="OK"),  # a recovery: not a transition into ALARM
        _transition(OTHER, utc(2031, 3, 3, 23)),  # the day before: not this day's
    ]
    record = compare.compare_day(DAY, history, runs, {})
    assert record["schema"] == compare.COMPARE_SCHEMA and record["day"] == "2031-03-04" and record["report_only"] is True
    assert record["transitions"] == 2
    assert [r["alarm"] for r in record[compare.MATCHED]] == [ROUTINE]
    assert [(r["alarm"], r["critical"]) for r in record[compare.UNMATCHED]] == [(CRITICAL, True)]
    assert record["unmatched_critical"] == 1 and record[compare.UNCOVERED] == [] and record[compare.MATCHED_PAUSED] == []
    assert record["audit_runs"] == ["2031-03-04T13:15:00Z"]


def test_audit_only_names_a_finding_with_no_alarm_state_around_it():
    runs = [_report(utc(2031, 3, 4, 13, 15), {ROUTINE: audit.FAIL, OTHER: audit.FAIL})]
    history = [_transition(ROUTINE, utc(2031, 3, 3, 22))]  # ROUTINE was already in ALARM; OTHER never was
    assert compare.compare_day(DAY, history, runs, {})["audit_only"] == [OTHER]
    # OTHER has been in ALARM for longer than the history read: no transition, but not audit-only.
    assert compare.compare_day(DAY, history, runs, {OTHER: "ALARM"})["audit_only"] == []
    # A transition days later does not make an earlier finding look matched: it was OK on the day.
    later = [*history, _transition(OTHER, utc(2031, 3, 9))]
    assert compare.compare_day(DAY, later, runs, {OTHER: "ALARM"})["audit_only"] == [OTHER]


def test_a_held_over_condition_matches_its_alarm_marked_and_is_no_disagreement_alone():
    runs = [_report(utc(2031, 3, 4, 13, 15), {ROUTINE: audit.HELD_OVER, OTHER: audit.HELD_OVER})]
    record = compare.compare_day(DAY, [_transition(ROUTINE, utc(2031, 3, 4, 9))], runs, {})
    assert [(r["alarm"], r.get("held_over")) for r in record[compare.MATCHED]] == [(ROUTINE, True)]
    assert record["audit_only"] == []  # OTHER was never in ALARM


def test_a_standing_alarm_the_audit_does_not_report_is_named():
    quiet = [_report(utc(2031, 3, 4, 13, 15), {})]
    assert compare.compare_day(DAY, [], quiet, {ROUTINE: "ALARM"})["standing_unreported"] == [ROUTINE]
    for status in (audit.FAIL, audit.HELD_OVER, audit.PAUSED):
        runs = [_report(utc(2031, 3, 4, 13, 15), {ROUTINE: status})]
        assert compare.compare_day(DAY, [], runs, {ROUTINE: "ALARM"})["standing_unreported"] == []
    # It cleared after the day: the change it cleared with proves it stood through the day.
    cleared = [_transition(ROUTINE, utc(2031, 3, 6), old="ALARM", new="OK")]
    assert compare.compare_day(DAY, cleared, quiet, {ROUTINE: "OK"})["standing_unreported"] == [ROUTINE]
    # With no audit run that day there is nothing to hold it against.
    assert compare.compare_day(DAY, [], [], {ROUTINE: "ALARM"})["standing_unreported"] == []


def test_a_synthetic_report_never_counts_as_a_run():
    at = utc(2031, 3, 4, 13, 15)
    event = {"synthetic": {"id": "case-1", "observe": {"slo-source-freshness": [1]}}}
    synthetic = audit.audit_synthetic(event, at)
    s3 = FakeS3()
    _seed(s3, synthetic)
    assert compare.read_runs(s3, "b", utc(2031, 3, 4), utc(2031, 3, 5)) == []
    s3.objects[f"{audit.RUNS_PREFIX}2031/03/04/131500Z.json"] = json.dumps(synthetic).encode("utf-8")  # even misfiled
    assert compare.read_runs(s3, "b", utc(2031, 3, 4), utc(2031, 3, 5)) == []


def test_a_day_is_due_only_after_its_last_deadline():
    longest = max(compare.target_of(a) for a in registry.REPLACED)
    edge = utc(2031, 3, 5) + longest
    assert compare.due_day(edge) == DAY
    assert compare.due_day(edge - timedelta(minutes=1)) == DAY - timedelta(days=1)


def test_the_weekly_report_sums_days_and_names_the_missing_ones():
    label, monday = compare.week_of(DAY)
    assert (label, monday) == ("2031-W10", date(2031, 3, 3))
    runs = [_report(utc(2031, 3, 4, 13, 15), {ROUTINE: audit.FAIL}), _report(utc(2031, 3, 5, 1, 15), {})]
    history = [_transition(ROUTINE, utc(2031, 3, 4, 9)), _transition(CRITICAL, utc(2031, 3, 4, 14))]
    records = {"2031-03-04": compare.compare_day(DAY, history, runs, {})}
    report = compare.weekly(label, monday, records)
    assert report["totals"] == {compare.MATCHED: 1, compare.MATCHED_PAUSED: 0, compare.UNMATCHED: 1, compare.UNCOVERED: 0}
    assert report["unmatched_critical"] == 1 and len(report["days_missing"]) == 6 and "2031-03-04" not in report["days_missing"]
    assert report["per_check"][registry.REPLACED[ROUTINE][0]][compare.MATCHED] == 1
    assert set(report["per_check"]) == set(registry.CHECKS)
    text = compare.render_weekly(report)
    assert "2031-W10" in text and CRITICAL in text and "Report-only" in text and "1 critical" in text


def _seed(s3, report):
    s3.objects[audit.run_key(report)] = json.dumps(report).encode("utf-8")


def test_run_due_writes_each_record_once_and_makes_up_missed_days():
    s3 = FakeS3()
    _seed(s3, _report(utc(2031, 2, 1, 13, 15), {}))  # the audit has been running for weeks
    _seed(s3, _report(utc(2031, 3, 4, 13, 15), {ROUTINE: audit.FAIL}))
    _seed(s3, _report(utc(2031, 3, 5, 1, 15), {}))
    history = [history_item(ROUTINE, utc(2031, 3, 4, 9), "OK", "ALARM"), history_item(CRITICAL, utc(2031, 3, 4, 14), "OK", "ALARM")]
    fake = FakeCloudWatch({}, lambda n, at: None, history=history)
    now = utc(2031, 3, 5, 14, 15)  # the day 03-04 has just come due
    wrote = compare.run_due(cloudwatch=fake, s3=s3, bucket="b", now=now, emit=lambda line: None)
    assert wrote["days"] == [(DAY - timedelta(days=back)).isoformat() for back in range(compare.CATCH_UP_DAYS - 1, -1, -1)]
    record = json.loads(s3.objects[f"{compare.DAILY_PREFIX}2031-03-04.json"])
    assert [r["alarm"] for r in record[compare.MATCHED]] == [ROUTINE] and record["unmatched_critical"] == 1
    assert all(key.startswith(audit.REPORT_PREFIX) for key in s3.puts)
    # 03-04 is a Tuesday: the completed week is the one before, whose days were just made up.
    assert wrote["weeks"] == ["2031-W09"]
    assert f"{compare.WEEKLY_PREFIX}2031-W09.md" in s3.objects

    before = dict(s3.objects)
    again = compare.run_due(cloudwatch=fake, s3=s3, bucket="b", now=now + timedelta(hours=12), emit=lambda line: None)
    assert again == {"days": [], "weeks": []} and s3.objects == before


def test_days_before_the_first_run_are_not_compared():
    s3 = FakeS3()
    fake = FakeCloudWatch({}, lambda n, at: None)
    nothing = compare.run_due(cloudwatch=fake, s3=s3, bucket="b", now=utc(2031, 3, 5, 14, 15), emit=lambda line: None)
    assert nothing == {"days": [], "weeks": []}
    _seed(s3, _report(utc(2031, 3, 4, 13, 15), {}))
    wrote = compare.run_due(cloudwatch=fake, s3=s3, bucket="b", now=utc(2031, 3, 5, 14, 15), emit=lambda line: None)
    assert wrote == {"days": ["2031-03-04"], "weeks": []}
