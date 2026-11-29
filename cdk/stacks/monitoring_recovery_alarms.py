"""cdk/stacks/monitoring_recovery_alarms.py — MonitoringStack's recoverability alarms (#6352).

Two alarms, each on a loss that was silent before. (The third of #6352's set, point-in-time recovery switched
off, reads a canary metric and so sits with the other canary alarms in ``operational_stack.py``.)

    s3-raw-replication-failed    AWS/S3 OperationsFailedReplication >= 1 in an hour
    daily-brief-not-sent-24h     no send line in /aws/lambda/daily-brief for a UTC day

WHY THE BRIEF NEEDS A SECOND DEAD-MAN. ``daily-brief-no-invocations-24h`` fires when the schedule stops and
``life-platform-daily-brief-errors`` when a run raises. Neither sees a run that returns 200 without sending:
a dry-run switch left on, the in-flight lease or the replay guard returning early on every run. This one counts
the send itself — the two log lines the handler writes one statement after each ``ses.send_email`` — and treats a
day with none as breaching. ``tests/test_backup_recoverability_6352.py`` pins the filter's two terms to those lines.

WHY THE REPLICATION ALARM NEEDS A BUCKET CHANGE. S3 publishes replication metrics only for a rule whose
``Destination.Metrics`` is Enabled (``deploy/s3_replication.json``; asserted live by
``deploy/sentinel_replication.py``). ``OperationsFailedReplication`` is published in the SOURCE bucket's region,
which is this stack's.

The blocks are written out, not factored behind a helper, for the reason ``monitoring_silence_alarms.py`` gives:
the platform model, the alarm census and the alarm pins all read ``Alarm(alarm_name="literal")`` by shape.

Rent (ADR-103): two alarms at $0.10/mo; the brief's log metric publishes a datapoint a day ($0.30/mo custom metric);
S3 bills the rule's four replication metrics as custom metrics (~$1.20/mo). docs/PROPORTIONALITY.md carries the row.
"""

from aws_cdk import (
    Duration,
    aws_cloudwatch as cloudwatch,
    aws_cloudwatch_actions as cw_actions,
    aws_logs as logs,
)

from stacks.constants import RAW_BACKUP_BUCKET, S3_BUCKET

#: The replication rule's ID in deploy/s3_replication.json (pinned by tests/test_backup_recoverability_6352.py).
RAW_REPLICATION_RULE_ID = "raw-zone-crr-us-east-2"

#: The two lines daily_brief_lambda logs one statement after an accepted SES send (main brief, sick-day brief).
BRIEF_SENT_LOG_TERMS = ("Sent: ", "Recovery brief sent: ")

GTE = cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD
LT = cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD


def add_recovery_alarms(scope, topic, digest):
    """Create the two alarms on `scope` (MonitoringStack). `topic` pages; `digest` is the daily digest."""
    replication_alarm = cloudwatch.Alarm(
        scope,
        "RawReplicationFailedAlarm",
        alarm_name="s3-raw-replication-failed",
        alarm_description=(
            "#6352: S3 failed to replicate at least one raw/ operation to the us-east-2 backup bucket in the last hour, "
            "so the newest captures have no second copy. Find them: aws s3api list-objects-v2 on the newest raw/ keys, "
            "then head-object and read ReplicationStatus (FAILED). Usual causes: the replication role or its policy "
            "changed (cdk/stacks/backup_stack.py), the destination bucket lost versioning, or the rule was edited "
            "(deploy/s3_replication.json). Fix the cause, then re-run S3 Batch Replication for FAILED objects "
            "(deploy/apply_s3_replication.sh header, BACKFILL). Check config: python3 deploy/drift_sentinel.py."
        ),
        metric=cloudwatch.Metric(
            namespace="AWS/S3",
            metric_name="OperationsFailedReplication",
            dimensions_map={"SourceBucket": S3_BUCKET, "DestinationBucket": RAW_BACKUP_BUCKET, "RuleId": RAW_REPLICATION_RULE_ID},
            period=Duration.seconds(3600),
            statistic="Sum",
        ),
        evaluation_periods=1,
        threshold=1,
        comparison_operator=GTE,
        treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
    )
    replication_alarm.add_alarm_action(cw_actions.SnsAction(digest))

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
