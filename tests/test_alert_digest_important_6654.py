"""tests/test_alert_digest_important_6654.py — ADR-170/ADR-143 amendments 2026-12-13 (#6654).

DEFECT CLASS OWNED: *a material red that reaches no human*. On 2026-12-13, 27 alarms routed to the
urgent topic reached nobody: the remediation agent is off, at rest there may be no session for weeks,
and the daily email carried owner actions only. The four paged alarms reached nobody either (SNS SMS
measured 0 delivered). Owner direction 2026-12-13: one daily email for the unresolved important
alarms (condition, duration, action), immediate pages for the critical few, and an independent path
for the email sender's own failure.

Held here:
  1. composition, offline: an important standing red is listed with condition, age (since, Pacific)
     and action; a fire that recovered is not; a digest-only red is counted, never listed; owner
     actions render exactly as before; nothing important + no owner action = no email; a failed
     alarm read still sends the owner email and says so; owner actions + important reds = ONE email;
  2. mutation: an importance rule that ignores the topic lets a digest-only alarm into the list;
  3. the words guard: every alarm the platform model routes to the urgent or paging topic in
     us-west-2 has words (ALARM_WORDS) or an owner action, and every words pattern matches a real alarm;
  4. the sender's queue-age alarm can fire: its threshold sits under the queue's retention.
"""

from __future__ import annotations

import ast
import fnmatch
import importlib.util
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
for _p in (os.path.join(ROOT, "lambdas"), os.path.join(ROOT, "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from operational import owner_actions as oa  # noqa: E402

# Synthetic account id — never the real one.
_ARN = "arn:aws:sns:us-west-2:123456789012:{}"
URGENT = [_ARN.format("life-platform-alerts")]
PAGING = [_ARN.format("life-platform-paging")]
DIGEST = [_ARN.format("life-platform-alerts-digest")]
SATURDAY = "2026-11-21"


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("DIGEST_QUEUE_URL", "https://sqs.fake/queue")
    monkeypatch.setenv("EMAIL_RECIPIENT", "test@example.com")
    monkeypatch.setenv("EMAIL_SENDER", "test@example.com")
    monkeypatch.setenv("AWS_REGION", "us-west-2")


def _mod(standing=(), today=SATURDAY, sweep_error=None):
    sys.modules.pop("operational.alert_digest_lambda", None)
    with patch("boto3.client") as client:
        sqs, ses, cw = MagicMock(), MagicMock(), MagicMock()
        if sweep_error is not None:
            cw.describe_alarms.side_effect = sweep_error
        else:
            cw.describe_alarms.return_value = {"MetricAlarms": list(standing), "CompositeAlarms": []}
        client.side_effect = lambda svc, **kw: {"sqs": sqs, "sesv2": ses, "cloudwatch": cw}[svc]
        from operational import alert_digest_lambda as mod
    mod.sqs, mod.ses, mod.cloudwatch = sqs, ses, cw
    mod.pacific_today = lambda: today
    return mod


def _standing(name, actions, age=timedelta(days=1, hours=3), description="", reason="threshold crossed"):
    return {
        "AlarmName": name,
        "StateValue": "ALARM",
        "StateReason": reason,
        "AlarmActions": list(actions),
        "AlarmDescription": description,
        "StateTransitionedTimestamp": datetime.now(timezone.utc) - age,
    }


def _alarm(name, state="ALARM", t="2026-11-21T02:20:41Z"):
    return json.dumps({"AlarmName": name, "NewStateValue": state, "NewStateReason": "threshold crossed", "StateChangeTime": t})


def _run(mod, *bodies):
    mod.sqs.receive_message.side_effect = [
        {"Messages": [{"MessageId": str(i), "ReceiptHandle": f"h{i}", "Body": b} for i, b in enumerate(bodies)]},
        {"Messages": []},
    ]
    return mod.lambda_handler({}, None)


def _sent(mod):
    mod.ses.send_email.assert_called_once()
    kw = mod.ses.send_email.call_args.kwargs["Content"]["Simple"]
    return kw["Subject"]["Data"], kw["Body"]["Text"]["Data"]


# ── 1. composition ────────────────────────────────────────────────────────────


def test_an_important_standing_red_is_listed_with_condition_age_and_action(env):
    red = _standing("daily-brief-not-sent-24h", URGENT, age=timedelta(days=1, hours=3))
    mod = _mod(standing=[red])
    result = _run(mod)
    assert result["sent"] is True and result["important"] == 1 and result["owner_items"] == 0
    subject, body = _sent(mod)
    words = oa.alarm_words_for("daily-brief-not-sent-24h")
    assert subject == f"Still red: {words.family}"
    assert words.condition in body
    assert "Red for 1d 3h, since " in body
    since = mod._since_pacific(red["StateTransitionedTimestamp"])  # same call, same clock (#4848)
    assert f"since {since}." in body and since.endswith(" PT")
    assert "Alarm(s): daily-brief-not-sent-24h" in body
    assert f"First: {words.check}" in body
    assert f"Then: {oa.SESSION_ACTION}" in body
    assert "remediation" not in body.lower()


def test_since_is_pacific_wall_clock(env):
    mod = _mod()
    # 16:15 UTC on 2026-12-12 is 8:15 AM PST, a Saturday.
    assert mod._since_pacific(datetime(2026, 12, 12, 16, 15, tzinfo=timezone.utc)) == "Sat 12 Dec, 8:15 AM PT"
    assert mod._since_pacific(None) == "an unknown time"


def test_a_family_with_several_reds_is_one_group_with_each_age(env):
    mod = _mod(
        standing=[
            _standing("ingest-consecutive-failures-whoop", URGENT, age=timedelta(days=3)),
            _standing("ingest-consecutive-failures-hevy", URGENT, age=timedelta(hours=7)),
        ]
    )
    _run(mod)
    _, body = _sent(mod)
    words = oa.alarm_words_for("ingest-consecutive-failures-whoop")
    assert body.count(words.condition) == 1, "one family, one line group"
    assert "Red for 3d 0h" in body, "the group's age is its oldest member's"
    assert "ingest-consecutive-failures-whoop (3d 0h), ingest-consecutive-failures-hevy (7h 0m)" in body


def test_a_fire_that_recovered_is_not_listed_and_nothing_mails(env):
    """A transient: fired and back to OK before 08:00. In the queue (so in the record), not standing."""
    mod = _mod(standing=[])
    result = _run(
        mod,
        _alarm("site-api-errors", t="2026-11-21T02:00:00Z"),
        _alarm("site-api-errors", state="OK", t="2026-11-21T02:10:00Z"),
    )
    assert result["sent"] is False and result["important"] == 0
    mod.ses.send_email.assert_not_called()
    assert "site-api-errors" in result["record"], "the transient stays in the logged record"


def test_a_digest_only_red_is_counted_not_listed(env):
    mod = _mod(
        standing=[
            _standing("site-api-errors", URGENT + DIGEST),
            _standing("qa-smoke-warnings", DIGEST, age=timedelta(days=20)),
            _standing("slo-source-freshness", DIGEST),
        ]
    )
    result = _run(mod)
    assert result["important"] == 1 and result["lower_priority"] == 2
    _, body = _sent(mod)
    assert "site-api-errors" in body
    assert "qa-smoke-warnings" not in body and "slo-source-freshness" not in body
    assert body.rstrip().endswith("2 lower-priority alarm(s) are also red; they wait for the next session.")


def test_only_digest_only_reds_send_nothing(env):
    mod = _mod(standing=[_standing("qa-smoke-warnings", DIGEST, age=timedelta(days=20))])
    result = _run(mod)
    assert result["sent"] is False and result["lower_priority"] == 1
    mod.ses.send_email.assert_not_called()


def test_nothing_important_and_no_owner_action_sends_nothing(env):
    mod = _mod(standing=[])
    result = _run(mod, _alarm("site-api-p95-latency-high"), _alarm("qa-smoke-warnings"))
    assert result["sent"] is False
    mod.ses.send_email.assert_not_called()


def test_owner_actions_render_exactly_as_before(env):
    """The owner section is byte-for-byte the pre-#6654 rendering; the important section follows it."""
    mod = _mod(standing=[_standing("site-api-errors", URGENT + DIGEST)])
    _run(mod, _alarm("chronicle-autopublish-held"))
    subject, body = _sent(mod)
    a = oa.owner_action_for("chronicle-autopublish-held")
    assert subject == f"Do: {a.short}"
    expected_owner = (
        f"Life Platform — what only you can do ({SATURDAY})\n\n"
        f"1. {a.do}\n"
        f"   Why you: {a.why_you}\n"
        "   Signal: chronicle-autopublish-held — threshold crossed\n\n"
    )
    assert body.startswith(expected_owner)
    assert body.index("Still red — 1 important alarm(s)") > len(expected_owner) - 1


def test_owner_action_and_important_reds_are_one_email(env):
    mod = _mod(standing=[_standing("site-api-errors", URGENT + DIGEST), _standing("paging-pipeline-dead", PAGING)])
    result = _run(mod, _alarm("calibration-deadman"))
    assert result["sent"] is True and result["owner_items"] == 1 and result["important"] == 2
    subject, body = _sent(mod)  # asserts exactly one send
    assert subject.startswith("Do: ")
    assert oa.alarm_words_for("paging-pipeline-dead").condition in body


def test_an_owner_alarm_standing_red_is_not_listed_twice(env):
    """An owner-action alarm (urgent-routed) keeps its own section and weekly rule; it is not an 'important' line."""
    mod = _mod(standing=[_standing("calibration-deadman", URGENT, age=timedelta(days=28))])
    result = _run(mod)
    assert result["important"] == 0 and result["sent"] is False, "Saturday: the owner red waits for Monday, as before"


def test_a_failed_alarm_read_still_sends_the_owner_email_and_says_so(env):
    mod = _mod(sweep_error=Exception("throttled"))
    result = _run(mod, _alarm("chronicle-autopublish-held"))
    assert result["sent"] is True and result["sweep_ok"] is False
    subject, body = _sent(mod)
    assert subject.startswith("Do: ")
    assert "The alarm list could not be read this morning" in body
    assert "lower-priority" not in body


def test_an_important_alarm_without_words_still_appears(env, monkeypatch):
    monkeypatch.setattr(oa, "ALARM_WORDS", ())
    mod = _mod(
        standing=[
            _standing(
                "weekly-signal-delivery-heartbeat",
                URGENT,
                description="#2820: no Sunday Weekly Signal delivery for 7 consecutive days. Check the weekly-signal Lambda.",
            )
        ]
    )
    _run(mod)
    subject, body = _sent(mod)
    assert subject == "Still red: weekly-signal-delivery-heartbeat"
    assert "1. #2820: no Sunday Weekly Signal delivery for 7 consecutive days.\n" in body
    assert "Check the weekly-signal Lambda" not in body, "only the first sentence"
    assert f"Then: {oa.SESSION_ACTION}" in body


def test_subject_counts_the_rest(env):
    mod = _mod(
        standing=[
            _standing("site-api-errors", URGENT, age=timedelta(days=2)),
            _standing("site-api-throttles", URGENT, age=timedelta(days=1)),
            _standing("life-platform-ddb-throttled-requests", URGENT, age=timedelta(hours=2)),
        ]
    )
    _run(mod)
    subject, _ = _sent(mod)
    assert subject == f"Still red: {oa.alarm_words_for('site-api-errors').family} (+2 more)"


# ── 2. mutation ───────────────────────────────────────────────────────────────


def test_mutation_an_importance_rule_without_the_topic_test_leaks_digest_reds(env, monkeypatch):
    """MUTATION: drop the topic-ARN test (any action = important) and the digest-only red is listed —
    the counted-not-listed assertion above is what fails. The control can fail."""
    mod = _mod(standing=[_standing("qa-smoke-warnings", DIGEST, age=timedelta(days=20))])
    monkeypatch.setattr(mod, "_is_important", lambda actions: bool(actions))
    result = _run(mod)
    assert result["sent"] is True, "under the mutation a digest-only red mails"
    _, body = _sent(mod)
    assert "qa-smoke-warnings" in body


def test_the_importance_rule_reads_the_topic_name(env):
    mod = _mod()
    assert mod._is_important(URGENT) and mod._is_important(PAGING) and mod._is_important(DIGEST + PAGING)
    assert not mod._is_important(DIGEST)
    assert not mod._is_important([])
    assert not mod._is_important([_ARN.format("life-platform-alerts-us-east-1")]), "a name prefix is not a match"


# ── 3. the words guard ────────────────────────────────────────────────────────


def _us_west_2_alarm_routes() -> dict[str, str]:
    """name → routing for every alarm the stacks declare (built or behind a context setting), minus stacks deployed outside us-west-2
    (the digest function sweeps its own region; the us-east-1 web alarms have their own email topic)."""
    import platform_model_alarms as pma

    spec = importlib.util.spec_from_file_location("lcd_6654", os.path.join(ROOT, "deploy", "check_lambda_config_drift.py"))
    lcd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lcd)
    other_region = {f.removesuffix(".py") for f, region in lcd.STACK_FILE_REGION.items() if region != "us-west-2"}
    return {name: rec["routing"] for name, rec in pma.extract_alarms(include_unbuilt=True).items() if rec["stack"] not in other_region}


def test_every_urgent_or_paging_alarm_has_words_or_an_owner_action():
    routes = _us_west_2_alarm_routes()
    important = {n for n, r in routes.items() if {"urgent", "paging"} & set(r.split("+"))}
    assert len(important) >= 30, f"the model found only {len(important)} important alarms — the trace is broken, not the set"
    missing = sorted(n for n in important if oa.alarm_words_for(n) is None and oa.owner_action_for(n) is None)
    assert not missing, f"important alarms with no words in owner_actions.ALARM_WORDS: {missing}"


def test_every_words_pattern_matches_a_declared_alarm():
    names = set(_us_west_2_alarm_routes())
    for words in oa.ALARM_WORDS:
        assert words.family and words.condition and words.condition[0].isupper()
        assert len(f"Still red: {words.family}") <= 60, f"subject too long for a phone: {words.family!r}"
        for pattern in words.patterns:
            hits = [n for n in names if fnmatch.fnmatchcase(n.lower(), pattern.lower())]
            assert hits, f"words pattern {pattern!r} matches no declared alarm — retire it with its alarm"


# ── 4. the sender's queue-age alarm can fire ──────────────────────────────────


def test_the_digest_queue_age_threshold_sits_under_the_queue_retention():
    """#6654: the threshold was 48 h against a 25 h retention, so the alarm could never fire."""
    mon = open(os.path.join(ROOT, "cdk", "stacks", "monitoring_stack.py"), encoding="utf-8").read()
    op = open(os.path.join(ROOT, "cdk", "stacks", "operational_stack.py"), encoding="utf-8").read()
    threshold = None
    for node in ast.walk(ast.parse(mon)):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_alarm" and len(node.args) >= 7:
            if getattr(node.args[1], "value", None) == "life-platform-alert-digest-queue-age":
                threshold = node.args[6].value
    m = re.search(r'queue_name="life-platform-alerts-digest-queue",\s*retention_period=Duration\.hours\((\d+)\)', op)
    assert threshold is not None and m, "queue-age alarm or digest-queue retention not found"
    retention_s = int(m.group(1)) * 3600
    assert (
        86400 < threshold < retention_s
    ), f"queue-age threshold {threshold}s must sit above the daily cadence and under retention {retention_s}s"


def test_a_missed_chronicle_week_reads_in_plain_words_in_the_daily_email(env):
    """#6664 (owner decision 2026-12-13): a missed Chronicle week reaches the owner through the existing heartbeat and
    this email's important-alarm list — in plain words, not as "approve the chronicle draft". A draft awaiting approval
    keeps the heartbeat OK, so its red never means that; it is no longer an owner action."""
    assert oa.owner_action_for("chronicle-delivery-heartbeat") is None
    words = oa.alarm_words_for("chronicle-delivery-heartbeat")
    assert words is not None and "not written" in words.family
    mod = _mod(standing=[_standing("chronicle-delivery-heartbeat", URGENT)])
    result = _run(mod)
    assert result["sent"] is True and result["important"] == 1
    subject, body = _sent(mod)
    assert subject == f"Still red: {words.family}"
    for phrase in ("installment was not written", "budget hard stop", "generation failure", "recorded with its reason"):
        assert phrase in body, phrase
    assert "press Approve" not in body
