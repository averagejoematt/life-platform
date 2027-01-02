"""monitoring_audit_registry.py — THE registry of the consolidated monitoring audit (#6747).

One executable source of truth for three vocabularies:

  CHECKS    the audit's checks: a stable id, what the check covers, and the latency target
            (hours from a condition starting to the audit reporting it).
  REPLACED  CloudWatch alarm name -> (check id, criticality): the alarms whose condition the
            audit evaluates. Every alarm the CDK stacks declare and that is NOT a key here is a
            kept alarm: it is created under every monitoring profile. Two small sets name keys
            that are evaluated AND stay created (COMPOSITE_INPUTS, EVALUATED_KEPT).
  PROFILES  the monitoring profile setting. `full` (the default) creates every declared alarm.
            `audit` does not create the REPLACED alarms; their definitions stay in the stack
            code and keep executing at synth (cdk/stacks/monitoring_profile.py). `audit` is
            built and tested and is selected nowhere.

The audit is REPORT-ONLY: it reads metrics and writes a report. It changes no alarm.

Why this is spelled out in lambdas/ (the conformance_guard_lib precedent of redrive_targets.py
and owner_actions.py): the alarm -> check facet exists in no other registry, the CDK
declaration is the registry for the alarm NAME only, and the Lambda bundle does not stage
cdk/stacks. It is not a free-standing copy — tests/test_monitoring_audit_registry_6747.py
holds every key to an alarm the stacks declare, holds CRITICAL to the alarm's routing in the
platform model, and holds the generated metric conditions (monitoring_audit_specs.json, written
by deploy/check_monitoring_profile.py from the synthesized templates) to exactly this key set.

Stdlib only, no AWS: the CDK app, the CI guards and the Lambda all import it.
"""

from __future__ import annotations

from typing import NamedTuple

from common.metric_namespaces import MONITORING_AUDIT_METRIC_NAMESPACE

FULL = "full"
AUDIT = "audit"
PROFILES = (FULL, AUDIT)
DEFAULT_PROFILE = FULL

#: The CDK context key that selects the profile, and the one that builds the audit's own
#: resources (its schedule, its grants and its two alarms). Both default to the unchanged tree.
PROFILE_CONTEXT_KEY = "monitoring_profile"
AUDIT_CONTEXT_KEY = "monitoring_audit"
AUDIT_OFF = "off"
AUDIT_SHADOW = "shadow"
AUDIT_MODES = (AUDIT_OFF, AUDIT_SHADOW)

#: The audit runs inside this function, on its own schedule row and event mode.
AUDIT_FUNCTION = "life-platform-qa-smoke"
AUDIT_SCHEDULE_KEYS = ("life-platform-qa-smoke#MonitoringAuditMidday", "life-platform-qa-smoke#MonitoringAuditNight")
AUDIT_EVENT_MODE = "monitoring_audit"
AUDIT_NAMESPACE = MONITORING_AUDIT_METRIC_NAMESPACE

#: The audit's own two alarms (created only when the audit's resources are built).
#: AUDIT_FAILED — a critical condition began failing since the run before, or became unreadable.
#: AUDIT_SILENT — the heartbeat: fewer than two completed audit runs in the last 26 hours, read off
#: HEARTBEAT_METRIC with missing data breaching.
#: The audit shares its function with the nightly sweep and the deploy-triggered invokes, so the
#: function's own invocation count cannot tell a missed audit from a healthy sweep. This metric
#: is 1 only for an audit run that finished and read its conditions: a run that was never
#: scheduled, never invoked, raised, timed out, took the wrong branch or could not read leaves none.
AUDIT_FAILED_ALARM = "monitoring-audit-critical-failed"
AUDIT_SILENT_ALARM = "monitoring-audit-silent"
AUDIT_ALARMS = (AUDIT_FAILED_ALARM, AUDIT_SILENT_ALARM)
HEARTBEAT_METRIC = "RunCompleted"
NEW_CRITICAL_METRIC = "NewCriticalFailCount"
AUDIT_FAILED_TARGET_HOURS = 0.25
#: From the time a run was due to the heartbeat breaching.
AUDIT_SILENT_TARGET_HOURS = 13
#: Both alarms must still be red at the next daily email after the event, whatever later runs do.
#: The longest wait is from the midday run to the email the next morning, on a 25-hour day.
RED_UNTIL_EMAIL_HOURS = 22

#: How far back each run looks. Two runs a day are 12 h apart, and 13 h on the night the clock goes
#: back; the rest is the overlap that keeps a condition which started just before a run, or whose
#: last datapoints arrived just after it, from falling between two runs.
LOOKBACK_HOURS = 14

CRITICAL = True
ROUTINE = False


class AuditCheck(NamedTuple):
    title: str
    latency_target_hours: int


CHECKS: dict[str, AuditCheck] = {
    "A-AI": AuditCheck("model call failures", 12),
    "A-CANARY": AuditCheck("canary probe results and canary liveness", 12),
    "A-COST": AuditCheck("budget tier, model spend and governor liveness", 12),
    "A-DLQ": AuditCheck("dead-letter queue depth and its consumer", 12),
    "A-ERR": AuditCheck("function errors over the look-back window", 12),
    "A-FRESH": AuditCheck("source freshness, interior gaps, sign-in health and ingest failures", 12),
    "A-JOBS": AuditCheck("scheduled job liveness and expected outputs", 12),
    "A-PLAT": AuditCheck("platform capacity and guard signals", 12),
    "A-PUB": AuditCheck("publishing holds and failed-closed events", 12),
    "A-QUAL": AuditCheck("product quality signals", 12),
    "A-SELF": AuditCheck("the QA sweep's own verdict metrics", 12),
    "A-SERVE": AuditCheck("serving latency, throttles and invocation peaks", 12),
}

#: alarm name -> (check id, CRITICAL | ROUTINE). CRITICAL is the alarm's routing restated
#: (an urgent or paging route), held equal to the platform model by the registry test.
REPLACED: dict[str, tuple[str, bool]] = {
    # A-AI
    "slo-ai-coaching-success": ("A-AI", ROUTINE),
    # A-CANARY
    "ai-canary-blind": ("A-CANARY", CRITICAL),
    "ai-canary-heartbeat": ("A-CANARY", CRITICAL),
    "ai-canary-overall": ("A-CANARY", CRITICAL),
    "canary-no-invocations-1h": ("A-CANARY", ROUTINE),
    "life-platform-canary-anthropic-failure": ("A-CANARY", ROUTINE),
    "life-platform-canary-mcp-failure": ("A-CANARY", ROUTINE),
    "life-platform-canary-subscribe-cleanup-failure": ("A-CANARY", ROUTINE),
    "life-platform-canary-subscribe-residue": ("A-CANARY", ROUTINE),
    # A-COST
    "ai-dev-session-month-high": ("A-COST", ROUTINE),
    "ai-tokens-daily-brief-runaway": ("A-COST", ROUTINE),
    "ai-tokens-platform-daily-total": ("A-COST", ROUTINE),
    "budget-tier-sustained-7d": ("A-COST", ROUTINE),
    "budget-tier-unreadable": ("A-COST", ROUTINE),
    "cost-governor-heartbeat": ("A-COST", ROUTINE),
    "cost-metric-drift-sustained": ("A-COST", ROUTINE),
    "life-platform-budget-tier-escalation": ("A-COST", ROUTINE),
    "qa-paused-by-budget": ("A-COST", ROUTINE),
    # A-DLQ
    "life-platform-dlq-consumer-errors": ("A-DLQ", CRITICAL),
    "life-platform-ingestion-dlq-messages": ("A-DLQ", CRITICAL),
    # A-ERR
    "hae-webhook-errors": ("A-ERR", ROUTINE),
    "hevy-restamp-errors": ("A-ERR", ROUTINE),
    "hevy-routine-cron-errors": ("A-ERR", ROUTINE),
    "key-rotator-errors": ("A-ERR", ROUTINE),
    "life-platform-daily-brief-errors": ("A-ERR", CRITICAL),
    "life-platform-data-export-errors": ("A-ERR", ROUTINE),
    "life-platform-delete-user-data-errors": ("A-ERR", ROUTINE),
    "mcp-warmer-error": ("A-ERR", ROUTINE),
    "permanence-errors": ("A-ERR", ROUTINE),
    "site-api-ai-errors": ("A-ERR", CRITICAL),
    "slo-mcp-availability": ("A-ERR", ROUTINE),
    "telegram-webhook-errors": ("A-ERR", ROUTINE),
    "telegram-worker-errors": ("A-ERR", ROUTINE),
    # A-FRESH
    "cloudtrail-delivery-stale": ("A-FRESH", ROUTINE),
    "freshness-checker-errors": ("A-FRESH", ROUTINE),
    "freshness-interior-gap": ("A-FRESH", ROUTINE),
    "freshness-interior-gap-heartbeat": ("A-FRESH", ROUTINE),
    "freshness-sentinel-write-failed": ("A-FRESH", ROUTINE),
    "hae-webhook-no-invocations-24h": ("A-FRESH", ROUTINE),
    "ingest-auth-unhealthy-24h": ("A-FRESH", CRITICAL),
    "ingest-auth-unhealthy-dropbox": ("A-FRESH", CRITICAL),
    "ingest-auth-unhealthy-habitify": ("A-FRESH", CRITICAL),
    "ingest-auth-unhealthy-notion": ("A-FRESH", ROUTINE),
    "ingest-auth-unhealthy-todoist": ("A-FRESH", CRITICAL),
    "ingest-auth-unhealthy-whoop": ("A-FRESH", CRITICAL),
    "ingest-consecutive-failures-eightsleep": ("A-FRESH", CRITICAL),
    "ingest-consecutive-failures-hevy": ("A-FRESH", CRITICAL),
    "ingest-consecutive-failures-strava": ("A-FRESH", CRITICAL),
    "ingest-consecutive-failures-whoop": ("A-FRESH", CRITICAL),
    "ingest-consecutive-failures-withings": ("A-FRESH", CRITICAL),
    "ingest-liveness-heartbeat": ("A-FRESH", ROUTINE),
    "ingest-liveness-unhealthy": ("A-FRESH", ROUTINE),
    "ingest-reconciliation-hevy": ("A-FRESH", ROUTINE),
    "ingest-reconciliation-hevy-heartbeat": ("A-FRESH", ROUTINE),
    "ingest-reconciliation-strava": ("A-FRESH", ROUTINE),
    "ingest-reconciliation-strava-heartbeat": ("A-FRESH", ROUTINE),
    "ingest-reconciliation-whoop": ("A-FRESH", ROUTINE),
    "ingest-reconciliation-whoop-heartbeat": ("A-FRESH", ROUTINE),
    "ingestion-error-coach-recommendation-writer": ("A-FRESH", ROUTINE),
    "ingestion-error-inbound-auth-gate": ("A-FRESH", ROUTINE),
    "ingestion-error-insight-email-parser": ("A-FRESH", ROUTINE),
    "ingestion-error-og-image-generator": ("A-FRESH", ROUTINE),
    "ingestion-error-pipeline-health-check": ("A-FRESH", ROUTINE),
    "ingestion-error-reading-cover-pipeline": ("A-FRESH", ROUTINE),
    "ingestion-error-reading-recall-sweep": ("A-FRESH", ROUTINE),
    "ingestion-error-recap-card-generator": ("A-FRESH", ROUTINE),
    "life-platform-freshness-checker-not-emitting": ("A-FRESH", ROUTINE),
    "sensor-self-test-stale": ("A-FRESH", ROUTINE),
    "slo-source-freshness": ("A-FRESH", ROUTINE),
    # A-JOBS
    "board-verdict-silence-7d": ("A-JOBS", ROUTINE),
    "calibration-deadman": ("A-JOBS", CRITICAL),
    "coach-vision-no-invocations-7d": ("A-JOBS", ROUTINE),
    "coherence-heartbeat": ("A-JOBS", ROUTINE),
    "commitments-ungraded": ("A-JOBS", ROUTINE),
    "compute-outputs-heartbeat": ("A-JOBS", ROUTINE),
    "compute-outputs-missing": ("A-JOBS", ROUTINE),
    "compute-pipeline-stale-heartbeat": ("A-JOBS", ROUTINE),
    "daily-brief-no-invocations-24h": ("A-JOBS", CRITICAL),
    "daily-debrief-no-invocations-24h": ("A-JOBS", ROUTINE),
    "field-notes-missing": ("A-JOBS", ROUTINE),
    "fitness-battery-missed": ("A-JOBS", ROUTINE),
    "grading-stalled": ("A-JOBS", ROUTINE),
    "hevy-template-index-not-rebuilt-48h": ("A-JOBS", ROUTINE),
    "nightly-predraft-missing": ("A-JOBS", ROUTINE),
    "panel-weekly-grade-missing": ("A-JOBS", ROUTINE),
    "permanence-heartbeat": ("A-JOBS", ROUTINE),
    "predraft-not-committable": ("A-JOBS", ROUTINE),
    "prereg-overdue": ("A-JOBS", ROUTINE),
    "recap-card-no-invocations-24h": ("A-JOBS", ROUTINE),
    "telegram-event-sweep-heartbeat": ("A-JOBS", ROUTINE),
    "weekly-signal-delivery-heartbeat": ("A-JOBS", CRITICAL),
    # A-PLAT
    "life-platform-daily-brief-memory-high": ("A-PLAT", ROUTINE),
    "life-platform-ddb-item-size-warning": ("A-PLAT", ROUTINE),
    "life-platform-ddb-throttled-requests": ("A-PLAT", CRITICAL),
    "life-platform-inbound-auth-gate-bypassed": ("A-PLAT", ROUTINE),
    "life-platform-recursive-loop": ("A-PLAT", ROUTINE),
    "life-platform-s3-bucket-size-high": ("A-PLAT", ROUTINE),
    "swallowed-permission-denial": ("A-PLAT", ROUTINE),
    # A-PUB
    "chronicle-autopublish-held": ("A-PUB", ROUTINE),
    "chronicle-status-write-failed": ("A-PUB", ROUTINE),
    "expert-gate-infra-hold": ("A-PUB", ROUTINE),
    "life-platform-chronicle-email-sender-kill-switch-skip": ("A-PUB", ROUTINE),
    "life-platform-insight-email-parser-parse-failure": ("A-PUB", ROUTINE),
    "life-platform-weekly-signal-kill-switch-skip": ("A-PUB", ROUTINE),
    "panelcast-autopublish-held": ("A-PUB", ROUTINE),
    "recall-index-failed-chronicle-approve": ("A-PUB", ROUTINE),
    "recall-index-failed-wednesday-chronicle": ("A-PUB", ROUTINE),
    "telegram-coach-hold": ("A-PUB", ROUTINE),
    # A-QUAL
    "character-public-inputs-degraded": ("A-QUAL", ROUTINE),
    "coherence-overall": ("A-QUAL", ROUTINE),
    "compute-pipeline-stale": ("A-QUAL", ROUTINE),
    "daily-brief-duration-high": ("A-QUAL", ROUTINE),
    "prediction-gradable-share-low": ("A-QUAL", ROUTINE),
    # A-SELF
    "qa-smoke-failures": ("A-SELF", ROUTINE),
    "qa-smoke-heartbeat": ("A-SELF", ROUTINE),
    "qa-smoke-warnings": ("A-SELF", ROUTINE),
    # A-SERVE
    "mcp-auth-failures": ("A-SERVE", ROUTINE),
    "mcp-server-duration-high": ("A-SERVE", ROUTINE),
    "mcp-throttles": ("A-SERVE", ROUTINE),
    "mcp-tool-duration-manage-hevy-routine": ("A-SERVE", ROUTINE),
    "mcp-tool-duration-plan-next-session": ("A-SERVE", ROUTINE),
    "mcp-warmer-no-invocations-24h": ("A-SERVE", ROUTINE),
    "reader-call-accepted-spike": ("A-SERVE", ROUTINE),
    "site-api-content-filter-fallback": ("A-SERVE", CRITICAL),
    "site-api-invocation-spike": ("A-SERVE", ROUTINE),
    "site-api-p95-latency-high": ("A-SERVE", ROUTINE),
    "site-api-p95-latency-sustained": ("A-SERVE", CRITICAL),
    "site-api-throttles": ("A-SERVE", CRITICAL),
    "telegram-webhook-throttles": ("A-SERVE", ROUTINE),
    "telegram-worker-throttles": ("A-SERVE", ROUTINE),
}


#: Replaced alarms that stay created under `audit` because a composite alarm that is kept takes
#: them as an input (a composite cannot reference an alarm that does not exist). The audit still
#: evaluates their condition. deploy/check_monitoring_profile.py holds this set equal to the
#: replaced alarms the synthesized composites actually reference.
COMPOSITE_INPUTS: frozenset[str] = frozenset({"ai-tokens-platform-daily-total"})

#: Alarms the audit evaluates that stay created under `audit` because minutes matter for them.
#: The audit's row is a second reading beside the alarm, and it gives the parallel comparison a
#: condition that changes state often.
EVALUATED_KEPT: frozenset[str] = frozenset({"life-platform-ingestion-dlq-messages"})


def is_critical(alarm_name: str) -> bool:
    row = REPLACED.get(alarm_name)
    return bool(row and row[1])


def alarms_of(check_id: str) -> list[str]:
    return sorted(name for name, (cid, _crit) in REPLACED.items() if cid == check_id)


def validate_profile(profile: str | None) -> str:
    """The profile to use: the default when unset, else a member of PROFILES (ValueError otherwise)."""
    if profile is None or profile == "":
        return DEFAULT_PROFILE
    if profile not in PROFILES:
        raise ValueError(f"{PROFILE_CONTEXT_KEY}={profile!r} is not one of {PROFILES}")
    return profile


def validate_audit_mode(mode: str | None) -> str:
    if mode is None or mode == "":
        return AUDIT_OFF
    if mode not in AUDIT_MODES:
        raise ValueError(f"{AUDIT_CONTEXT_KEY}={mode!r} is not one of {AUDIT_MODES}")
    return mode


def omitted_alarms(profile: str) -> frozenset[str]:
    """The alarm names a profile does NOT create. `full` omits nothing, ever."""
    return frozenset(REPLACED) - COMPOSITE_INPUTS - EVALUATED_KEPT if validate_profile(profile) == AUDIT else frozenset()
