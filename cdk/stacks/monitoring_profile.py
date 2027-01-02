"""cdk/stacks/monitoring_profile.py — the monitoring profile and the audit's own resources (#6747).

Two CDK context settings, both defaulting to the unchanged tree:

  monitoring_audit    `off` (default) | `shadow`. `shadow` builds the consolidated audit's own
                      resources on the QA smoke function: its two schedule rows, the read grants
                      it needs, and its two alarms (digest and urgent topics — the same routes the
                      urgent-tier alarms it evaluates use). With `off` none is in any template.
  monitoring_profile  `full` (default) | `audit`. `full` creates every alarm the stacks declare.
                      `audit` does not create the alarms the audit replaces
                      (`monitoring_audit_registry.omitted_alarms`). It requires `shadow`.

EVERY alarm definition stays in the stack code under both profiles. `apply_monitoring_profile`
runs AFTER every stack is built, so each definition still executes at synth (and every synth
guard still sees it); under `audit` it then takes the omitted alarms out of the tree, and under
`full` it returns before touching anything. That is what makes `full` byte-identical to a tree
without this module — deploy/check_monitoring_profile.py synthesizes all three trees and holds
it, in the PR workflow that runs on every change under cdk/.

Restoring `full` after a switch to `audit` is one deploy of the stacks that own the omitted
alarms: `bash deploy/monitoring_profile_restore.sh` (docs/RUNBOOK.md). The alarms return under
the same names; their earlier state history does not.
"""

from __future__ import annotations

import os
import sys

from aws_cdk import Duration, Stack, aws_cloudwatch as cloudwatch, aws_cloudwatch_actions as cw_actions, aws_iam as iam

from stacks.lambda_helpers import add_table_schedule, table_schedule
from stacks.role_policies_base import BUCKET_ARN, _s3

_LAMBDAS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "lambdas"))
if _LAMBDAS not in sys.path:
    sys.path.insert(0, _LAMBDAS)
from operational import monitoring_audit_registry as registry  # noqa: E402

#: The one S3 prefix the audit writes: its run reports and the daily and weekly comparisons.
#: Not under generated/ (that prefix is served publicly).
REPORT_PREFIX = "monitoring-audit/"


def audit_mode_of(scope) -> str:
    return registry.validate_audit_mode(scope.node.try_get_context(registry.AUDIT_CONTEXT_KEY))


def profile_of(scope) -> str:
    """The selected profile. `audit` without the audit being built does not synthesize."""
    profile = registry.validate_profile(scope.node.try_get_context(registry.PROFILE_CONTEXT_KEY))
    if profile == registry.AUDIT and audit_mode_of(scope) != registry.AUDIT_SHADOW:
        raise ValueError(
            f"{registry.PROFILE_CONTEXT_KEY}={registry.AUDIT} requires {registry.AUDIT_CONTEXT_KEY}={registry.AUDIT_SHADOW}: "
            "the replaced alarms may not be dropped from a tree that does not build the audit"
        )
    return profile


def audit_statements() -> list[iam.PolicyStatement]:
    """What the audit reads and the one prefix it writes. Read-only on CloudWatch: it can
    neither change nor delete an alarm."""
    return [
        iam.PolicyStatement(
            sid="MonitoringAuditRead",
            actions=["cloudwatch:GetMetricData", "cloudwatch:DescribeAlarmHistory", "cloudwatch:DescribeAlarms"],
            resources=["*"],  # fleet-wide reads; GetMetricData takes no narrower resource
        ),
        iam.PolicyStatement(
            sid="MonitoringAuditReports",
            actions=["s3:PutObject", "s3:GetObject"],
            resources=_s3(f"{REPORT_PREFIX}*"),
        ),
        iam.PolicyStatement(
            sid="MonitoringAuditList",
            actions=["s3:ListBucket"],
            resources=[BUCKET_ARN],
            conditions={"StringLike": {"s3:prefix": [f"{REPORT_PREFIX}*"]}},
        ),
    ]


def add_monitoring_audit(scope, fn, digest_topic, urgent_topic) -> bool:
    """Build the audit's own resources on `scope` (the stack that owns `fn`, the QA smoke
    function) when `monitoring_audit=shadow`; otherwise add NOTHING. Returns whether it built."""
    if audit_mode_of(scope) != registry.AUDIT_SHADOW:
        return False

    for statement in audit_statements():
        fn.add_to_role_policy(statement)

    # Two runs a day, twelve hours apart, each after the nightly sweep's own time of day.
    add_table_schedule(
        scope,
        "MonitoringAuditMidday",
        target=fn,
        schedule=table_schedule("life-platform-qa-smoke#MonitoringAuditMidday"),
        schedule_input={"mode": registry.AUDIT_EVENT_MODE},
        description="the consolidated monitoring audit, report-only, midday run (#6747)",
    )
    add_table_schedule(
        scope,
        "MonitoringAuditNight",
        target=fn,
        schedule=table_schedule("life-platform-qa-smoke#MonitoringAuditNight"),
        schedule_input={"mode": registry.AUDIT_EVENT_MODE},
        description="the consolidated monitoring audit, report-only, night run (#6747)",
    )

    # ── The audit failed a critical check, or the function raised ──
    # Errors is the function's NATIVE metric, so a run that raises before it can emit anything
    # still counts. It is the whole function's count, so a raising nightly sweep turns this red
    # too; that can only add a notice, never hide one. 1 of 48 fifteen-minute periods: red within a period of the run, and held
    # red until twelve hours pass without a failing run.
    critical = cloudwatch.Metric(
        namespace="LifePlatform/MonitoringAudit", metric_name="CriticalFailCount", period=Duration.seconds(900), statistic="Maximum"
    )
    failed = cloudwatch.Alarm(
        scope,
        "MonitoringAuditCriticalFailed",
        alarm_name="monitoring-audit-critical-failed",
        alarm_description=(
            "#6747: the consolidated monitoring audit reported a failing CRITICAL check, or life-platform-qa-smoke raised. "
            "Read the run report under s3://<bucket>/monitoring-audit/runs/ (newest key) or the [AUDIT] lines in "
            "/aws/lambda/life-platform-qa-smoke: each failing row names the alarm whose condition it evaluates."
        ),
        metric=cloudwatch.MathExpression(
            expression="FILL(critical, 0) + FILL(errors, 0)",
            using_metrics={"critical": critical, "errors": fn.metric_errors(period=Duration.seconds(900), statistic="Sum")},
            period=Duration.seconds(900),
        ),
        evaluation_periods=48,
        datapoints_to_alarm=1,
        threshold=1,
        comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
        treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
    )
    failed.add_alarm_action(cw_actions.SnsAction(digest_topic))
    failed.add_ok_action(cw_actions.SnsAction(digest_topic))
    failed.add_alarm_action(cw_actions.SnsAction(urgent_topic))

    # ── The heartbeat: no COMPLETED audit run ──
    # Not the function's invocation count: the nightly sweep and every deploy-triggered invoke run
    # the same function, and one of them between two audit slots would read as an audit that ran.
    # RunCompleted is written by the audit path alone, after its report is stored, so a run that was
    # never scheduled, never invoked, raised, timed out or took the wrong branch leaves it absent;
    # absence is the signal (FILL 0, and missing data breaching for a metric that never existed).
    # FILL matters: with a bare sparse series CloudWatch reaches back past the 14 periods for a real
    # datapoint, which holds the alarm OK longer. 14 hours without a completed run is about 2 hours
    # after the missed slot, and clears the 13-hour gap of the night the clock goes back.
    completed = cloudwatch.Metric(
        namespace="LifePlatform/MonitoringAudit", metric_name="RunCompleted", period=Duration.seconds(3600), statistic="Sum"
    )
    silent = cloudwatch.Alarm(
        scope,
        "MonitoringAuditSilent",
        alarm_name="monitoring-audit-silent",
        alarm_description=(
            "#6747: no monitoring audit run has completed for 14 hours: a twice-daily run was missed, or it did not finish. "
            "Other invocations of life-platform-qa-smoke do not count. Check the two MonitoringAudit schedules, then the "
            "[AUDIT] lines and any error in /aws/lambda/life-platform-qa-smoke."
        ),
        metric=cloudwatch.MathExpression(
            expression="FILL(completed, 0)", using_metrics={"completed": completed}, period=Duration.seconds(3600)
        ),
        evaluation_periods=14,
        datapoints_to_alarm=14,
        threshold=1,
        comparison_operator=cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
        treat_missing_data=cloudwatch.TreatMissingData.BREACHING,
    )
    silent.add_alarm_action(cw_actions.SnsAction(digest_topic))
    silent.add_ok_action(cw_actions.SnsAction(digest_topic))
    silent.add_alarm_action(cw_actions.SnsAction(urgent_topic))
    return True


def apply_monitoring_profile(app) -> list[str]:
    """Take the profile's omitted alarms out of a fully built tree. Returns the names removed.

    `full` returns before it looks at the tree. Under `audit` every omitted name must be found
    (a registry row naming an alarm no stack builds is an error, not a no-op)."""
    profile = profile_of(app)
    omitted = registry.omitted_alarms(profile)
    if not omitted:
        return []
    removed: list[str] = []
    for construct in list(app.node.find_all()):
        if not isinstance(construct, cloudwatch.CfnAlarm):
            continue
        name = construct.alarm_name
        if not isinstance(name, str) or name not in omitted:
            continue
        # An L2 Alarm owns its CfnAlarm as the child `Resource`; drop the L2 so nothing of it is left.
        owner = construct.node.scope if isinstance(construct.node.scope, cloudwatch.Alarm) else construct
        stack = Stack.of(owner)
        if not owner.node.scope.node.try_remove_child(owner.node.id):
            raise ValueError(f"monitoring profile {profile!r}: could not remove {name!r} from {stack.stack_name}")
        removed.append(name)
    missing = sorted(omitted - set(removed))
    if missing:
        raise ValueError(f"monitoring profile {profile!r}: the registry omits alarms no stack builds: {missing}")
    return sorted(removed)
