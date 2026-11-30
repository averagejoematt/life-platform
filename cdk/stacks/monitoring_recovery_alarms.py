"""cdk/stacks/monitoring_recovery_alarms.py — MonitoringStack's "the brief did not send" alarm (#6352).

    daily-brief-not-sent-24h     no send line in /aws/lambda/daily-brief for a UTC day

(#6352's other alarm, point-in-time recovery switched off, reads a canary metric and so sits with the other canary
alarms in ``operational_stack.py``.)

WHY THE BRIEF NEEDS A SECOND DEAD-MAN. ``daily-brief-no-invocations-24h`` fires when the schedule stops and
``life-platform-daily-brief-errors`` when a run raises. Neither sees a run that returns 200 without sending:
a dry-run switch left on, the in-flight lease or the replay guard returning early on every run. This one counts
the send itself — the two log lines the handler writes one statement after each ``ses.send_email`` — and treats a
day with none as breaching. ``tests/test_backup_recoverability_6352.py`` pins the filter's two terms to those lines.

NO REPLICATION-FAILED ALARM, ON PURPOSE. One was drafted on ``AWS/S3 OperationsFailedReplication`` and removed in
review: it needs replication metrics switched on for the rule (a bucket-configuration change, about $1.20 a month),
while ``deploy/sentinel_replication.py`` already probes replication on the wire Mon/Wed/Fri. Current ``raw/`` objects
never expire and noncurrent versions are kept 7 days (30 on the replica), so a 2-3 day detection delay loses nothing.

The block is written out, not factored behind a helper, for the reason ``monitoring_silence_alarms.py`` gives:
the platform model, the alarm census and the alarm pins all read ``Alarm(alarm_name="literal")`` by shape.

Rent (ADR-103): one alarm at $0.10/mo; the log metric publishes a datapoint a day ($0.30/mo custom metric).
docs/PROPORTIONALITY.md carries the row.
"""

from aws_cdk import (
    Duration,
    aws_cloudwatch as cloudwatch,
    aws_cloudwatch_actions as cw_actions,
    aws_logs as logs,
)

#: The lines daily_brief_lambda logs for a run that did its job: one statement after an accepted SES send (main
#: brief, sick-day brief), or the run marker of an INTENTIONAL no-send (#6394: the daily exception note on a quiet
#: day logs `emails.brief_trial.RUN_SUPPRESSED`; silence on purpose is a successful run, not a missed brief).
BRIEF_SENT_LOG_TERMS = ("Sent: ", "Recovery brief sent: ", "MORNING-BRIEF-RUN outcome=suppressed")

LT = cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD


def add_recovery_alarms(scope, topic):
    """Create the alarm on `scope` (MonitoringStack). `topic` is the alerts topic."""
    brief_sent_lg = logs.LogGroup.from_log_group_name(scope, "DailyBriefSentLg", "/aws/lambda/daily-brief")
    brief_sent_mf = logs.MetricFilter(
        scope,
        "DailyBriefSentFilter",
        log_group=brief_sent_lg,
        filter_pattern=logs.FilterPattern.any_term(*BRIEF_SENT_LOG_TERMS),
        metric_name="DailyBriefSent",
        metric_namespace="LifePlatform/Email",
        metric_value="1",
    )
    brief_not_sent_alarm = cloudwatch.Alarm(
        scope,
        "DailyBriefNotSentAlarm",
        alarm_name="daily-brief-not-sent-24h",
        alarm_description=(
            "#6352: daily-brief logged no send for a full UTC day — the function may have run (see "
            "daily-brief-no-invocations-24h and life-platform-daily-brief-errors) but no email left. Read the last run "
            "in /aws/lambda/daily-brief: '[DRY_RUN] would have sent' means a dry-run switch is on; 'already in flight' "
            "or 'already sent' means the lease or replay guard returned early. To send today's: aws lambda invoke "
            "--function-name daily-brief with payload {}. Expected once after first deploy, until the next send."
        ),
        metric=brief_sent_mf.metric(period=Duration.seconds(86400), statistic="Sum"),
        evaluation_periods=1,
        threshold=1,
        comparison_operator=LT,
        treat_missing_data=cloudwatch.TreatMissingData.BREACHING,
    )
    brief_not_sent_alarm.add_alarm_action(cw_actions.SnsAction(topic))
