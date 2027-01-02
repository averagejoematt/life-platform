"""
OperationalStack — Platform health, safety, and lifecycle Lambdas.

v2.1 (v3.4.0): CDK-managed IAM roles + CDK-managed EventBridge rules.
  All Lambdas have dedicated CDK-owned roles with least-privilege policies.
  EventBridge rules created via schedule= (no more add_permission workaround).
  Freshness-checker and insight-email-parser added (previously unmanaged).

Schedules: every one is a row in config/schedules.json (#4284) — the stack carries no cron literal.
Unscheduled here: life-platform-key-rotator (Secrets Manager rotation), insight-email-parser (SES inbound),
reading-cover-pipeline (on-demand). life-platform-data-export's JSON dump is on-demand; its one schedule is the
monthly table snapshot (#6352).
"""

import aws_cdk as cdk
from aws_cdk import (
    Duration,
    Stack,
    aws_cloudwatch as cloudwatch,
    aws_cloudwatch_actions as cw_actions,
    aws_dynamodb as dynamodb,
    aws_iam as iam,
    aws_lambda as _lambda,
    aws_s3 as s3,
    aws_ses as ses,
    aws_ses_actions as ses_actions,
    aws_sns as sns,
    aws_sns_subscriptions as sns_subs,
    aws_sqs as sqs,
)

from stacks import (
    role_policies as rp,
    role_policies_operational as rpo,  # #5513: the delete-user-data partition lists the Deny below reads
    role_policies_permanence as rpp,  # #1400 — sibling module; role_policies.py is at its size ceiling
)
from stacks.constants import PILLOW_LAYER_ARN, TABLE_NAME  # CONF-01 / #936: one source for the table name (DR cutover)
from stacks.lambda_helpers import add_table_schedule, create_platform_lambda, table_schedule
from stacks.monitoring_profile import add_monitoring_audit  # #6747
from stacks.recovery_export_key import add_recovery_export_key, grant_export_use  # #6352

# ── #793 (2026-07-08): the public serving path moved OUT of this stack ───────
# site-api + site-api-ai (functions, Function URLs, roles, alarms, outputs) now
# live in serve_stack.py (LifePlatformServe), moved via `cdk refactor` so the
# physical functions and Function URLs were preserved. Ops-motivated deploy
# holds on this stack no longer freeze the reader-facing API path. The R17-09
# cross-region note and the #794 ownership rules travel with the code — see
# serve_stack.py's module docstring.
# ──────────────────────────────────────────────────────────────────────────────

REGION = "us-west-2"
ACCT = "205930651321"
INGESTION_DLQ_ARN = f"arn:aws:sqs:{REGION}:{ACCT}:life-platform-ingestion-dlq"

# #4633: the inbound-email door. ONE sender list, read by both the receipt gate (inbound-auth-gate, the SES rule's
# first action) and the parser (insight-email-parser) — two functions, one constant, so the lists cannot drift. The
# parser also honours STORY_REPLY_SENDERS (#4546, OFF by default); set it HERE so the gate sees the same value.
INBOUND_SENDER_ENV = {
    "ALLOWED_SENDERS": "awsdev@mattsusername.com,mattsthrowaway@protonmail.com",
}
INBOUND_RECIPIENT = "insight@aws.mattsusername.com"  # the address the hand-made capture rule already matches
INBOUND_RULE_SET_NAME = "life-platform-inbound"  # the ACTIVE receipt rule set (hand-made; imported, never replaced)
LIFE_PLATFORM_TABLE = TABLE_NAME
LIFE_PLATFORM_BUCKET = "matthew-life-platform"
ALERTS_TOPIC_ARN = f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts"
DIGEST_TOPIC_ARN = f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts-digest"
PAGING_TOPIC_ARN = f"arn:aws:sns:{REGION}:{ACCT}:life-platform-paging"  # ADR-143 (#1333)


class OperationalStack(Stack):
    def __init__(self, scope, construct_id, table, bucket, dlq, alerts_topic, digest_topic=None, **kwargs):
        super().__init__(scope, construct_id, **kwargs)
        local_dlq = sqs.Queue.from_queue_arn(self, "IngestionDLQ", INGESTION_DLQ_ARN)
        local_table = dynamodb.Table.from_table_name(self, "LifePlatformTable", LIFE_PLATFORM_TABLE)
        local_bucket = s3.Bucket.from_bucket_name(self, "LifePlatformBucket", LIFE_PLATFORM_BUCKET)
        local_alerts_topic = sns.Topic.from_topic_arn(self, "AlertsTopic", ALERTS_TOPIC_ARN)
        local_digest_topic = sns.Topic.from_topic_arn(self, "DigestTopic", DIGEST_TOPIC_ARN)
        # #781 (2026-07-06): the shared utils layer is retired — every function's
        # code asset is the staged full-tree bundle (deploy/build_bundle.py), so
        # shared modules ship inside the bundle itself.

        # ── 1. Freshness Checker — 9:45 AM PT daily (previously in separate CFn stack)
        # ADR-052: SNS_ARN points to the digest topic. The freshness checker's
        # direct publishes (stale-source / partial-completeness / OAuth-token-stale)
        # are exactly the "4 stale source(s)" daily emails we want to batch.
        freshness = create_platform_lambda(
            self,
            "FreshnessChecker",
            function_name="life-platform-freshness-checker",
            source_file="lambdas/emails/freshness_checker_lambda.py",
            handler="emails.freshness_checker_lambda.lambda_handler",
            timeout_seconds=30,
            memory_mb=128,
            environment={
                "EMAIL_RECIPIENT": "awsdev@mattsusername.com",
                "EMAIL_SENDER": "awsdev@mattsusername.com",
                "SNS_ARN": DIGEST_TOPIC_ARN,
            },
            custom_policies=rp.operational_freshness_checker(),
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,  # #2694: terminal async EventBridge failures -> DLQ digest (dead-man primitive, #809/ADR-116)
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
            alarm_name="freshness-checker-errors",
        )

        # ── 2. DLQ Consumer — every 6 hours
        create_platform_lambda(
            self,
            "DlqConsumer",
            function_name="life-platform-dlq-consumer",
            source_file="lambdas/operational/dlq_consumer_lambda.py",
            handler="operational.dlq_consumer_lambda.lambda_handler",
            timeout_seconds=120,
            memory_mb=256,
            environment={
                # 2026-05-26: DLQ_URL was never wired in CDK; the Lambda
                # required it (see lambda body) but only ever got default
                # env from create_platform_lambda. Result: every scheduled
                # fire logged "DLQ_URL not set" and returned 500 silently.
                # The Lambda comment says "set from deploy script" but no
                # such script exists. Wired here now.
                "DLQ_URL": f"https://sqs.{REGION}.amazonaws.com/{ACCT}/life-platform-ingestion-dlq",
                # ADR-115/#402: escalation pages the operator on the existing
                # urgent SNS topic when a message crosses the failure threshold.
                "ALERTS_TOPIC_ARN": f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts",
            },
            custom_policies=rp.operational_dlq_consumer(),
            table=local_table,
            bucket=local_bucket,
            # DLQ exemption (2026-08-20, #2694): this IS the consumer that drains
            # life-platform-ingestion-dlq. Wiring dlq=local_dlq here would let a
            # terminal failure of the sweep loop its own event back into the queue
            # it exists to empty — self-referential and structurally exempt, not
            # an oversight. (Named "obviously exempt" in #2694's own issue text.)
            dlq=None,
            alerts_topic=None,
        )

        # ── 2b. Alert Digest (ADR-050) — drains digest queue daily at 8 AM PT
        # SQS retention is 25h so the daily run never misses a fire that happened
        # during the previous 24h window. SNS raw message delivery puts the
        # CloudWatch alarm JSON directly into the SQS body (no envelope).
        digest_queue = sqs.Queue(
            self,
            "AlertDigestQueue",
            queue_name="life-platform-alerts-digest-queue",
            retention_period=Duration.hours(25),
            visibility_timeout=Duration.seconds(120),
        )
        # Subscribe the queue to the digest SNS topic (raw delivery for simpler parsing).
        local_digest_topic.add_subscription(
            sns_subs.SqsSubscription(digest_queue, raw_message_delivery=True),
        )
        # ADR-170: the urgent topic feeds the same queue, so an owner action raised there (a
        # Panel hold, a tier-3 hard stop) reaches the one owner email. NOT raw: plain-text
        # publishes need their SNS Subject, which only the envelope carries.
        local_alerts_topic.add_subscription(
            sns_subs.SqsSubscription(digest_queue, raw_message_delivery=False),
        )

        digest_lambda = create_platform_lambda(
            self,
            "AlertDigest",
            function_name="life-platform-alert-digest",
            source_file="lambdas/operational/alert_digest_lambda.py",
            handler="operational.alert_digest_lambda.lambda_handler",
            # its config/schedules.json row = 15:00 UTC = 8 AM PT (UTC-fixed, no DST drift).
            timeout_seconds=60,
            memory_mb=128,
            environment={
                "DIGEST_QUEUE_URL": digest_queue.queue_url,
                "EMAIL_RECIPIENT": "awsdev@mattsusername.com",
                "EMAIL_SENDER": "awsdev@mattsusername.com",
            },
            custom_policies=rp.operational_alert_digest(),
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,  # #2694: terminal async EventBridge failures -> DLQ digest (dead-man primitive, #809/ADR-116)
            alerts_topic=None,
        )
        cdk.CfnOutput(self, "AlertDigestQueueUrl", value=digest_queue.queue_url)
        cdk.CfnOutput(self, "AlertDigestLambdaArn", value=digest_lambda.function_arn)

        # ── 2c. Weekly traffic digest — the Monday ops-pack email (#2835) ──
        # Besides the traffic sections it always carried (green report #1446,
        # subscriber funnel #1954), it embeds the folded data-reconciliation and
        # pip-audit report artifacts, making it the ONE weekly ops email.
        # CloudFront standard access logs (first-party server logs — no cookies, no
        # client JS, no third party) land in this bucket; the Lambda aggregates the
        # past 7 days (IPs hashed-then-discarded) and emails a digest. ObjectOwnership
        # = BUCKET_OWNER_PREFERRED so CloudFront standard logging can grant itself the
        # awslogsdelivery ACL. Enabling logging on the (non-CDK) site distribution is
        # a one-time manual step — see docs/SITE_UPLEVEL_PLAYBOOK.md.
        cf_log_bucket = s3.Bucket(
            self,
            "CfLogBucket",
            bucket_name="matthew-life-platform-cf-logs",
            object_ownership=s3.ObjectOwnership.BUCKET_OWNER_PREFERRED,
            encryption=s3.BucketEncryption.S3_MANAGED,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            lifecycle_rules=[s3.LifecycleRule(expiration=Duration.days(90))],  # logs are transient
            removal_policy=cdk.RemovalPolicy.RETAIN,
        )
        traffic_digest = create_platform_lambda(
            self,
            "TrafficDigest",
            function_name="life-platform-traffic-digest",
            source_file="lambdas/operational/traffic_digest_lambda.py",
            handler="operational.traffic_digest_lambda.lambda_handler",
            # its config/schedules.json row = 16:00 UTC Mondays = 9 AM PT (UTC-fixed, no DST drift).
            timeout_seconds=120,
            memory_mb=256,
            environment={
                "LOG_BUCKET": cf_log_bucket.bucket_name,
                "LOG_PREFIX": "cf/",
                "SITE_HOST": "averagejoematt.com",
                "EMAIL_RECIPIENT": "awsdev@mattsusername.com",
                "EMAIL_SENDER": "awsdev@mattsusername.com",
            },
            custom_policies=rp.operational_traffic_digest(),
            table=local_table,
            bucket=local_bucket,
            # #2694 (2026-08-20): dlq=local_dlq — a terminal async EventBridge failure
            # now lands a durable envelope in the DLQ digest instead of evaporating
            # after Lambda's automatic retry-twice-then-drop (dead-man primitive,
            # #809/ADR-116). This is orthogonal to the alerts_topic=None call below:
            # a DLQ answers "what failed, with the event"; an error alarm answers
            # "that it failed, right now" — this Lambda still opts out of the latter.
            dlq=local_dlq,
            # No error alarm by design — a weekly digest failing is low-stakes (you miss
            # one traffic email; the CF logs are retained, so the next run still sees the
            # window). Consistent with the other alerts_topic=None operational Lambdas
            # (canary, qa_smoke, cost_governor). To add a failure signal later, pass
            # alerts_topic=local_alerts_topic + digest_topic=local_digest_topic + digest=True.
            #
            # DLQ EXEMPTION RULE (2026-08-20, #2694): every scheduled, asynchronously-
            # invoked operational Lambda in this stack must pass dlq=local_dlq so a
            # terminal failure (raises, retried twice by EventBridge, then dropped)
            # leaves an envelope for life-platform-dlq-consumer instead of just
            # tracebacks in CloudWatch (charter primitive 5, dead-man: absence/silent-
            # failure must be louder than a log line). The two remaining dlq=None
            # scheduled exceptions in this file are dated, named exemptions at their
            # own call sites, not the default:
            #   * life-platform-dlq-consumer — self-referential (see its own comment).
            # A NEW create_platform_lambda(schedule=..., dlq=None) is therefore a
            # decision, not an oversight — tests/test_dlq_coverage_2694.py enforces
            # this on shape (every scheduled construct here must pass dlq= or be in
            # its dated EXEMPT registry).
            alerts_topic=None,
        )
        cdk.CfnOutput(self, "CfLogBucketName", value=cf_log_bucket.bucket_name)
        cdk.CfnOutput(self, "TrafficDigestLambdaArn", value=traffic_digest.function_arn)

        # ── 2d. The Permanence Contract (#1400) — nightly public archive + continuity clock ──
        # Packages everything the site already publishes into one download at a
        # stable address, and measures how long the platform has gone without a
        # signal that requires a living person. Both halves are published to
        # generated/archive/*, which CloudFront serves at /archive/*.
        #
        # its config/schedules.json row = 06:00 UTC = 11 PM PT — the end of the Pacific day,
        # after the daily brief (17:00 UTC), the OG cards (18:30 UTC) and the
        # nightly QA sweep have all landed, so the archive captures a finished
        # day rather than a half-written one. UTC-fixed, no DST drift.
        #
        # 10 minutes / 1 GB: it reads ~250 published objects and fetches ~115
        # public API routes serially, then gzips ~7 MB in memory. Generous
        # headroom on purpose — a timed-out archive is a missing promise, and
        # the run is once a night.
        permanence = create_platform_lambda(
            self,
            "Permanence",
            function_name="life-platform-permanence",
            source_file="lambdas/operational/permanence_lambda.py",
            handler="operational.permanence_lambda.lambda_handler",
            timeout_seconds=600,
            memory_mb=1024,
            environment={
                "TABLE_NAME": TABLE_NAME,
                "S3_BUCKET": "matthew-life-platform",
                "USER_ID": "matthew",
                "CONTINUITY_CONTACTS_SECRET": "life-platform/continuity-contacts",
            },
            custom_policies=rpp.operational_permanence(),
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,  # #2694: terminal async EventBridge failures -> DLQ digest (dead-man primitive, #809/ADR-116)
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
            alarm_name="permanence-errors",
        )
        cdk.CfnOutput(self, "PermanenceLambdaArn", value=permanence.function_arn)

        # The contract's own dead-man's switch. Both halves of #1400 fail
        # SILENTLY: a Lambda that stops running errors nothing, and the archive
        # simply gets older while its manifest keeps asserting yesterday's
        # numbers. An error alarm cannot catch that — errors require an
        # invocation — so every completed run emits ArchiveBuilt=1 and this
        # fires on two consecutive UTC days without one (treat_missing_data
        # BREACHING: absence IS the failure). A contract whose own machinery can
        # go quiet unnoticed is not a contract.
        #
        # Lives here rather than in monitoring_stack.py because that file sits at
        # its recorded size ceiling (tests/test_module_size_guard.py), and this
        # stack already owns the alarms for the Lambdas it defines.
        permanence_heartbeat = cloudwatch.Alarm(
            self,
            "PermanenceHeartbeat",
            alarm_name="permanence-heartbeat",
            metric=cloudwatch.Metric(
                namespace="LifePlatform/Permanence",
                metric_name="ArchiveBuilt",
                period=Duration.seconds(86400),
                statistic="SampleCount",
            ),
            evaluation_periods=2,
            datapoints_to_alarm=2,
            threshold=1,
            comparison_operator=cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.BREACHING,
        )
        permanence_heartbeat.add_alarm_action(cw_actions.SnsAction(local_digest_topic))
        permanence_heartbeat.add_ok_action(cw_actions.SnsAction(local_digest_topic))

        # ── 3. Canary — every 4 hours
        canary = create_platform_lambda(
            self,
            "Canary",
            function_name="life-platform-canary",
            source_file="lambdas/operational/canary_lambda.py",
            handler="operational.canary_lambda.lambda_handler",
            timeout_seconds=60,
            memory_mb=256,
            environment={
                # SEC-02 (#780): MCP_FUNCTION_URL is discovered at runtime (mcp_url.resolve_mcp_url)
                # via lambda:GetFunctionUrlConfig — not committed here (repo is public, URL is the boundary).
                "MCP_SECRET_NAME": "life-platform/mcp-api-key",
            },
            custom_policies=rp.operational_canary(),
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,  # #809/ADR-116: terminal async failures -> DLQ digest (replaces the 2026-05-25 orphan error alarm)
            alerts_topic=None,
        )

        # ── 3b. Cost Governor — budget-tier estimator (budget guardrails)
        # Estimates near-real-time spend (Cost Explorer non-AI + Bedrock token
        # metrics) and writes /life-platform/budget-tier to SSM. The AI features
        # read it (budget_guard) to degrade gracefully; bedrock_client enforces
        # the Tier-3 hard stop. AWS Budgets is the lagged backstop.
        # Cadence: every 8h (was hourly, then 4h). Each run makes one Cost
        # Explorer GetCostAndUsage call ($0.01 each) — hourly was ~$2-4/mo of
        # self-cost to poll a slow-moving non-AI bill. 3×/day keeps the tier
        # fresh enough (the fast-moving AI half is priced from cheap CloudWatch
        # token metrics, and public AI is rate-limited + the AWS Budget alerts
        # independently) while cutting the CE-API line further.
        create_platform_lambda(
            self,
            "CostGovernor",
            function_name="life-platform-cost-governor",
            source_file="lambdas/operational/cost_governor_lambda.py",
            handler="operational.cost_governor_lambda.lambda_handler",
            # schedule: config/schedules.json (#4284) — every 8h (3x/day) — CE self-cost: each run = 1 Cost Explorer call ($0.01). Non-AI spend is slow-moving + Bedrock is tracked via free CloudWatch token metrics, so 3x/day is ample; the actual-mtd cap in _decide_tier still catches a real runaway within a day.
            timeout_seconds=60,
            memory_mb=256,
            # 2026-05-29: enforcement ENABLED — the projection fix makes the
            # estimate reliable (projected ~$45, Tier 0). Writes the SSM tier +
            # alerts on change; budget_guard then gates AI. Set OBSERVE_MODE=true
            # to revert to observe-only.
            environment={"OBSERVE_MODE": "false"},
            custom_policies=rp.operational_cost_governor(),
            table=local_table,
            bucket=local_bucket,
            # #2694 (2026-08-20): cost-governor is the SOLE writer of the budget tier
            # that gates every AI feature — a terminal failure here previously left
            # the platform reading a frozen tier while spend kept accruing, with only
            # the heartbeat alarm (which catches a STOPPED governor, not a FAILING
            # one) as a signal. dlq=local_dlq closes exactly that gap.
            dlq=local_dlq,
            alerts_topic=None,
        )

        # #2883 box 3: the governor publishes LifePlatform/Budget::CostMetricDriftRatio
        # every run — how much the platform's self-emitted per-caller AI attribution
        # (LifePlatform/AI::EstimatedCostUSD) under-counts the authoritative
        # AWS/Bedrock-derived estimate, AI-only and unbuffered on both sides since
        # #2887 fixed the scope. The acceptance bar is < 1.15 (the threshold here MUST
        # equal cost_governor_lambda.DRIFT_RATIO_BAR — tests/test_cost_drift_alarm_2883.py
        # pins the two literals by AST). #357's regression (3x → 2.44x, closed, never
        # re-read) sat unnoticed for weeks precisely because the governor PUBLISHED the
        # ratio and nothing was obligated to read it. This alarm is the obligation.
        #
        # Shape mirrors monitoring_stack's budget-tier-sustained-7d: 28800s × 21 =
        # 604800s, exactly CloudWatch's evaluation-window ceiling (never lengthen one
        # factor without shortening the other). Minimum + all-21-must-breach means one
        # below-bar reading anywhere in the week clears it, and the noisy first days of
        # a month (tiny MTD sums on both sides of the division; the governor skips
        # emission entirely while self-reported MTD is 0, and a missing datapoint is
        # NOT_BREACHING) cannot fire it alone. A dead governor is a different fact with
        # its own alarms (cost-governor-heartbeat + the DLQ above). Digest, not urgent:
        # sustained drift is a trust-in-attribution problem, not an outage.
        #
        # Lives here rather than in monitoring_stack.py because that file sits at its
        # recorded size ceiling (tests/test_module_size_guard.py) and this stack owns
        # the alarms for the Lambdas it defines — the permanence-heartbeat precedent.
        #
        # NB deploys RED-bound (the grading-stalled precedent — firing on the current
        # true state is the point): the live ratio has held ~1.37 since 2026-08-19, so
        # absent a fix for the residual self-report undercount (#2883 box 2) this fires
        # ~7 days after deploy. docs/alarm_citations.json carries the expected-red note.
        cost_drift_alarm = cloudwatch.Alarm(
            self,
            "CostMetricDriftSustained",
            alarm_name="cost-metric-drift-sustained",
            metric=cloudwatch.Metric(
                namespace="LifePlatform/Budget",
                metric_name="CostMetricDriftRatio",
                period=Duration.seconds(28800),
                statistic="Minimum",
            ),
            evaluation_periods=21,
            datapoints_to_alarm=21,
            threshold=1.15,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        cost_drift_alarm.add_alarm_action(cw_actions.SnsAction(local_digest_topic))
        cost_drift_alarm.add_ok_action(cw_actions.SnsAction(local_digest_topic))

        # ── 3c. Remediation Dispatcher — SNS-subscribed urgent-alarm → GH dispatch
        # Closes the urgent-alarm latency the Mon/Wed/Fri ~10:35 PT sweep can't cover.
        # Subscribes to life-platform-alerts (urgent topic), filters to a narrow
        # urgent-pattern list, dedupes per 30-min window, calls GH repository_dispatch.
        # Operator step: populate life-platform/github-dispatch-token with a
        # fine-grained PAT (Contents: read+write on this repo only).
        dispatcher_lambda = create_platform_lambda(
            self,
            "RemediationDispatcher",
            function_name="life-platform-remediation-dispatcher",
            source_file="lambdas/operational/remediation_dispatcher_lambda.py",
            handler="operational.remediation_dispatcher_lambda.lambda_handler",
            timeout_seconds=30,
            memory_mb=128,
            environment={
                "REPO_OWNER": "averagejoematt",
                "REPO_NAME": "life-platform",
                "TOKEN_SECRET": "life-platform/github-dispatch-token",
            },
            custom_policies=rp.operational_remediation_dispatcher(),
            table=local_table,
            bucket=local_bucket,
            dlq=None,
            alerts_topic=None,
        )
        local_alerts_topic.add_subscription(sns_subs.LambdaSubscription(dispatcher_lambda))

        # ADR-170 (2026-11-21): the raw "ALARM: …" email subscription (#1444) is retired. In six
        # months its mail was never acted on; the urgent topic now reaches the owner only through
        # the digest queue above, which emails just the steps only he can take
        # (operational/owner_actions.py). The dispatcher above keeps the real-time triage path,
        # and the life-platform-paging alarms page by email (ADR-143, amended 2026-12-13: SMS measured non-delivering).

        # ── 4. (retired 2026-10-30, #5474) Pip Audit — `life-platform-pip-audit` scanned the pinned layer manifests on
        # a Monday cron, but the python3.12 runtime ships no pip, so every scan errored and read "0 vulnerabilities"
        # (#5473). The scan is CI's now (`.github/workflows/layer-pip-audit.yml` weekly + ci-lint per PR, both red when
        # they cannot scan); the Dependabot count prints at every session boot. Its ops-pack section, role policy,
        # denial-alarm log group, schedule row and import-map rows left with it.

        # ── 5. QA Smoke — daily 11:30 AM PT
        qa_smoke = create_platform_lambda(
            self,
            "QaSmoke",
            function_name="life-platform-qa-smoke",
            source_file="lambdas/operational/qa_smoke_lambda.py",
            handler="operational.qa_smoke_lambda.lambda_handler",
            # 120 → 240 (#1096): the Reader Truth pass adds 6 HTTPS fetches + one
            # or two Haiku batches (~20-60s) on top of the existing checks.
            timeout_seconds=240,
            memory_mb=256,
            environment={
                "EMAIL_RECIPIENT": "awsdev@mattsusername.com",
                "EMAIL_SENDER": "awsdev@mattsusername.com",
                # SEC-02 (#780): MCP_FUNCTION_URL discovered at runtime (mcp_url.resolve_mcp_url) — not committed.
                "MCP_SECRET_NAME": "life-platform/mcp-api-key",
                # #4022: arms the close-on-first-live-output leg's GitHub write path. The
                # leg (operational.closure_probe_qa) reads this env var by name and does NOT
                # attempt the secretsmanager read at all when it's unset — setting it here
                # and granting the matching secretsmanager:GetSecretValue below must land in
                # the SAME deploy, or the first scheduled run logs an AccessDenied and lights
                # the #3563 swallowed-denial alarm for a gap this comment already declares.
                "CLOSURE_PROBE_TOKEN_SECRET": "life-platform/github-dispatch-token",
            },
            custom_policies=rp.operational_qa_smoke(),
            # #498: qa tiers derive from source_registry (shared layer). Without the
            # layer, CI's single-file hot deploy strips the bundled copy and the
            # import dies (broke the 2026-07-04 smoke run).
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,  # #809/ADR-116: terminal async failures -> DLQ digest (replaces the 2026-05-25 orphan error alarm)
            alerts_topic=None,
        )

        # ── 6. Key Rotator — Secrets Manager rotation trigger only
        key_rotator = create_platform_lambda(
            self,
            "KeyRotator",
            function_name="life-platform-key-rotator",
            source_file="lambdas/operational/key_rotator_lambda.py",
            handler="operational.key_rotator_lambda.lambda_handler",
            timeout_seconds=30,
            memory_mb=128,
            alarm_name="key-rotator-errors",
            custom_policies=rp.operational_key_rotator(),
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,  # #2694: terminal async invoke failures -> DLQ digest (dead-man primitive, #809/ADR-116)
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
        )
        key_rotator.add_permission(
            "SecretsManagerInvokeKeyRotator",
            principal=iam.ServicePrincipal("secretsmanager.amazonaws.com"),
            source_arn=f"arn:aws:secretsmanager:{REGION}:{ACCT}:secret:life-platform/mcp-api-key-*",
        )

        # ── 7. Data Export — the JSON dump is on-demand only; the ONE schedule is the monthly table snapshot (#6352)
        recovery_export_key = add_recovery_export_key(self)  # its own key, so an export outlives the table's
        data_export_fn = create_platform_lambda(
            self,
            "DataExport",
            function_name="life-platform-data-export",
            source_file="lambdas/operational/data_export_lambda.py",
            handler="operational.data_export_lambda.lambda_handler",
            timeout_seconds=300,
            memory_mb=512,
            alarm_name="life-platform-data-export-errors",
            custom_policies=rp.operational_data_export(),
            environment={"TABLE_ARN": rp.TABLE_ARN, "EXPORT_KMS_KEY_ARN": recovery_export_key.key_arn},  # #6352
            # #498: export census derives from phase_taxonomy (shared layer as of v109).
            table=local_table,
            bucket=local_bucket,
            # #6352: no DLQ on purpose. The DLQ consumer re-invokes hours later, outside DynamoDB's 8-hour idempotency
            # window, which would start a SECOND export for the month. A failed run reaches the error alarm below.
            dlq=None,
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
        )
        # #6352: PITR reaches back 35 days and nothing older existed. Once a month this starts a native
        # ExportTableToPointInTime to backups/ddb-export/ (operational/recovery_posture.py), encrypted under the
        # recovery key above; the bucket lifecycle
        # (deploy/s3_lifecycle.json) keeps ~13 and expires the rest. A Lambda target, not a Scheduler universal
        # target: every schedule is a config/schedules.json row keyed by its function (#4284).
        grant_export_use(recovery_export_key, data_export_fn)
        add_table_schedule(
            self,
            "MonthlyTableSnapshot",
            target=data_export_fn,
            schedule=table_schedule("life-platform-data-export#MonthlyTableSnapshot"),
            schedule_input={"export_type": "table_snapshot"},
            description="#6352: monthly whole-table DynamoDB export to backups/ddb-export/",
        )

        # ── 7b. Delete User Data (P7.3) — on-demand + weekly retention sweep ──
        # Phase 7.3 (2026-05-16): right-to-be-forgotten flow. Invoked manually
        # via `aws lambda invoke --payload '{"user_id":"X","dry_run":true}'`.
        # Refuses protected users (matthew/admin/system) in code. Writes audit
        # record to USER#admin#SOURCE#deletion_log on every real run.
        delete_user_data_fn = create_platform_lambda(
            self,
            "DeleteUserData",
            function_name="life-platform-delete-user-data",
            source_file="lambdas/operational/delete_user_data_lambda.py",
            handler="operational.delete_user_data_lambda.lambda_handler",
            timeout_seconds=300,
            memory_mb=256,
            alarm_name="life-platform-delete-user-data-errors",
            custom_policies=rp.operational_delete_user_data(),
            table=local_table,
            bucket=local_bucket,
            dlq=None,
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
        )
        # #5513: the write grant reaches USER#*; this Deny takes the protected owner, admin and system partitions back
        # out, except the subscriber list and the deletion log this role legitimately writes. It lives here, not in
        # rp.operational_delete_user_data(), because the policy-enumeration test stubs do not model iam.Effect.
        delete_user_data_fn.role.add_to_principal_policy(
            iam.PolicyStatement(
                sid="DenyProtectedPartitionWrites",
                effect=iam.Effect.DENY,
                actions=rpo.DELETE_USER_DATA_WRITE_ACTIONS + ["dynamodb:UpdateItem"],
                resources=[f"arn:aws:dynamodb:{REGION}:{ACCT}:table/{TABLE_NAME}"],
                conditions={
                    "ForAnyValue:StringLike": {"dynamodb:LeadingKeys": list(rpo.DELETE_USER_DATA_PROTECTED_PARTITIONS)},
                    "ForAnyValue:StringNotEquals": {"dynamodb:LeadingKeys": list(rpo.DELETE_USER_DATA_OWNED_PROTECTED_PARTITIONS)},
                },
            )
        )

        # #1350: weekly subscriber-email retention sweep. Enacts the SIGNED policy in
        # docs/DATA_GOVERNANCE.md's "Subscriber emails" row — anonymize the plaintext
        # email on unsubscribed rows older than the signed 18-month (548d) window. Reuses
        # the delete-user-data role (Scan + PutItem + DeleteItem already granted) — NO
        # new IAM. Monday 08:00 UTC (after the 07:30 UTC reconciliation job), UTC-fixed
        # (no DST drift). {"apply": True} enacts; flip to False to make it observe-only.
        add_table_schedule(
            self,
            "SubscriberRetentionSweep",
            target=delete_user_data_fn,
            schedule=table_schedule("life-platform-delete-user-data#SubscriberRetentionSweep"),
            schedule_input={"subscriber_retention_sweep": True, "apply": True},
            description="#1350: anonymize unsubscribed subscriber emails past the signed 18-month retention window",
        )

        # ── 8. Data Reconciliation — Monday 12:30 AM PT
        # #2835: no longer sends its own email — it writes reconciliation/latest.json,
        # which the 16:00 UTC Monday ops pack (traffic-digest) embeds.
        create_platform_lambda(
            self,
            "DataReconciliation",
            function_name="life-platform-data-reconciliation",
            source_file="lambdas/operational/data_reconciliation_lambda.py",
            handler="operational.data_reconciliation_lambda.lambda_handler",
            timeout_seconds=120,
            memory_mb=256,
            custom_policies=rp.operational_data_reconciliation(),
            # #498: expected-days derive from source_registry (shared layer).
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,  # #809/ADR-116: terminal async failures -> DLQ digest (replaces the 2026-05-25 orphan error alarm)
            alerts_topic=None,
        )

        # ── 8b. Coherence Sentinel — does the intelligence layer still make sense?
        # Daily 10:45 AM PT (after compute 9:40 + prediction-evaluator 10:00). Runs the
        # pure invariants (coherence_invariants.py, bundled with the lambdas/ asset)
        # against live state and emits LifePlatform/Coherence metrics → DIGEST alarms in
        # monitoring_stack. Read-only; budget-gated Haiku semantic pass on top. (ADR: the
        # Self-Management & Coherence Program — detect incoherent-but-green output.)
        create_platform_lambda(
            self,
            "CoherenceSentinel",
            function_name="life-platform-coherence-sentinel",
            source_file="lambdas/operational/coherence_sentinel_lambda.py",
            handler="operational.coherence_sentinel_lambda.lambda_handler",
            timeout_seconds=120,
            memory_mb=256,
            custom_policies=rp.operational_coherence_sentinel(),
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,  # #2694: terminal async EventBridge failures -> DLQ digest (dead-man primitive, #809/ADR-116)
            alerts_topic=None,
        )

        # ── AI Quality Canary (#385) — standing eyes on the two public AI
        # endpoints. Invokes site-api-ai directly (no reader rate-limit spend),
        # runs pre-registered probes with deterministic quality checks +
        # regression cases for the 2026-07 review defects, emits LifePlatform/
        # AICanary (→ digest alarm + heartbeat), persists findings to
        # ai-canary-log/. 3×/week + read-only + idempotent (#1443 — the public-AI
        # blind window was 7d at weekly; Mon/Wed/Fri caps it at ~2-3d).
        create_platform_lambda(
            self,
            "AiQualityCanary",
            function_name="life-platform-ai-quality-canary",
            source_file="lambdas/operational/ai_quality_canary_lambda.py",
            handler="operational.ai_quality_canary_lambda.lambda_handler",
            # schedule: config/schedules.json (#4284) — 3×/week, 16:20 UTC (09:20 AM PDT), UTC-fixed
            timeout_seconds=120,
            memory_mb=256,
            custom_policies=rp.operational_ai_quality_canary(),
            table=local_table,
            bucket=local_bucket,
            # #2655: EventBridge invokes this asynchronously, so a raising handler
            # retries twice and is then DROPPED. From 2026-08-10 to 08-14 every run
            # failed that way and the only trace was three tracebacks in CloudWatch.
            # Same instrument as #809/ADR-116: terminal async failures land in the
            # DLQ digest instead of evaporating.
            dlq=local_dlq,
            alerts_topic=None,
        )

        # ── 9. Insight Email Parser — SES inbound trigger (previously unmanaged)
        # #2821: this Lambda had ZERO watch surface — dlq=None + alerts_topic=None
        # meant the shared helper's error alarm was never minted, and SES's async
        # invoke (2 retries, then drop) had nowhere durable to land a terminal
        # failure. Two independent signals now cover the two ways a reply can be
        # lost:
        #   (a) an unhandled exception (crash class) → the helper's own Errors
        #       alarm (alerts_topic below, digest-routed like its siblings) PLUS
        #       dlq=local_dlq so the original SES/S3 event is preserved verbatim
        #       and picked up by the existing dlq-consumer sweep (#402/ADR-115),
        #       same pattern as AiQualityCanary's #2655/#809/ADR-116 fix.
        #   (b) a failure this handler catches itself and does NOT re-raise (a
        #       record it deliberately skips rather than crash the batch) → the
        #       handler now persists the failing envelope to
        #       dead-letter-archive/insight-email-parser/ and emits
        #       LifePlatform/Email::InsightParseFailure, alarmed right below
        #       (InsightEmailParserParseFailure) — a class the Errors alarm
        #       structurally cannot see (the function still returns 200). Landed
        #       here rather than monitoring_stack.py because that module is
        #       BASELINED at zero headroom (tests/test_module_size_guard.py) —
        #       operational_stack.py owns the Lambda already and has room.
        insight_parser = create_platform_lambda(
            self,
            "InsightEmailParser",
            function_name="insight-email-parser",
            source_file="lambdas/emails/insight_email_parser_lambda.py",
            handler="emails.insight_email_parser_lambda.lambda_handler",
            timeout_seconds=30,
            memory_mb=128,
            environment=dict(INBOUND_SENDER_ENV),  # #4633: the ONE sender list, shared with the receipt gate below
            custom_policies=rp.operational_insight_email_parser(),
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
        )
        insight_parser.add_permission(
            "SESInvokeInsightParser",
            principal=iam.ServicePrincipal("ses.amazonaws.com"),
            source_arn=f"arn:aws:ses:{REGION}:{ACCT}:receipt-rule-set/*",
        )

        # ── 9a. Inbound auth gate — the provider-level verdict BEFORE the parser (#4633)
        # The sweep of 2026-10-04 found the inbound-email door authenticated only by the
        # parser's header allowlist: the hand-made receipt rule stored every message and
        # the S3 notification fired the parser regardless of SES's own SPF/DKIM/DMARC
        # verdicts. This rule is the fix, in IaC: a REQUEST_RESPONSE Lambda action that
        # returns STOP_RULE_SET on a non-PASS DMARC verdict, a spam/virus FAIL or an
        # unlisted From — and because it is the first rule of the ACTIVE set (an
        # AWS::SES::ReceiptRule with no `After` is inserted at the head of the list), a
        # STOP_RULE_SET means the existing capture rule's S3 action never runs: no object
        # under raw/inbound_email/, no notification, no parser, no record. The rule set
        # itself stays the hand-made one, imported by name — CloudFormation cannot adopt
        # it and a second set would need an activation step; adding a rule to it needs
        # only `cdk deploy LifePlatformOperational`.
        #
        # Role: no grants of its own — `custom_policies=[]` is the helper's least-privilege
        # path (a CDK-owned role with AWSLambdaBasicExecutionRole only, plus the fleet
        # baseline it adds to every role: X-Ray and ssm:GetParameter on the budget tier).
        # There is deliberately NO role_policies function for it: the static IAM linter's
        # R6 reads an empty policy function as a half-written one, and this role has no
        # policy to write — the function reads the receipt SES hands it, returns a
        # disposition, constructs no boto3 client and touches no table, bucket, secret or
        # metric. Adding a grant here is a design change, not a fix. So "a refused
        # message writes nothing" is structural. Its only outputs
        # are the disposition and a [REJECT]/[PASS] log line (messageId + the five
        # verdict statuses, never an address) — the line the issue's live proof pastes.
        inbound_auth_gate = create_platform_lambda(
            self,
            "InboundAuthGate",
            function_name="inbound-auth-gate",
            source_file="lambdas/emails/inbound_auth_gate_lambda.py",
            handler="emails.inbound_auth_gate_lambda.lambda_handler",
            timeout_seconds=10,  # SES's RequestResponse budget is 30s; a verdict is microseconds
            memory_mb=128,
            environment=dict(INBOUND_SENDER_ENV),
            custom_policies=[],  # zero grants, on purpose — see the role note above
            table=local_table,
            bucket=local_bucket,
            dlq=None,  # RequestResponse: SES gets the error synchronously, there is no async retry to dead-letter
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
        )
        inbound_auth_gate.add_permission(
            "SESInvokeInboundAuthGate",
            principal=iam.ServicePrincipal("ses.amazonaws.com"),
            source_arn=f"arn:aws:ses:{REGION}:{ACCT}:receipt-rule-set/*",
        )
        inbound_rule_set = ses.ReceiptRuleSet.from_receipt_rule_set_name(self, "InboundRuleSet", INBOUND_RULE_SET_NAME)
        inbound_rule_set.add_rule(
            "InsightAuthGate",
            receipt_rule_name="insight-auth-gate",
            recipients=[INBOUND_RECIPIENT],
            enabled=True,
            scan_enabled=True,  # the spam/virus verdicts the gate reads come from this flag
            actions=[
                # ORDER IS THE CONTRACT: the verdict is the first and only action of the first rule. The store (the
                # hand-made capture rule's S3 action) is a later rule and is reached only on CONTINUE.
                ses_actions.Lambda(function=inbound_auth_gate, invocation_type=ses_actions.LambdaInvocationType.REQUEST_RESPONSE),
            ],
        )
        # The gate's ABSENCE signal (tests/test_heartbeat_completeness.py's ALARM row for it). An event-driven function
        # has no cadence to grade, but it has a downstream that must never run without it: every parser invocation is
        # preceded by a gate invocation while the rule above holds. The one way the gate goes silently absent is the
        # hand-made rule set being edited by hand (the gate rule dropped, disabled or re-ordered behind the store) —
        # and that reads here as parser runs with no gate run in the same day. 24h period: a message straddling a
        # bucket boundary would need its two invocations seconds apart to land on different days (negligible), and
        # one genuine bypass is one message, so a single datapoint must be enough. Digest-routed like its siblings.
        gate_bypass_alarm = cloudwatch.Alarm(
            self,
            "InboundAuthGateBypassedAlarm",
            alarm_name="life-platform-inbound-auth-gate-bypassed",
            metric=cloudwatch.MathExpression(
                expression="parser - gate",
                label="insight-email-parser invocations not preceded by an inbound-auth-gate invocation",
                using_metrics={
                    "parser": insight_parser.metric_invocations(period=Duration.days(1), statistic="Sum"),
                    "gate": inbound_auth_gate.metric_invocations(period=Duration.days(1), statistic="Sum"),
                },
                period=Duration.days(1),
            ),
            evaluation_periods=1,
            threshold=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        gate_bypass_alarm.add_alarm_action(cw_actions.SnsAction(local_digest_topic))
        # #2821 (b) above: the custom-metric twin of the Errors alarm — fires on a
        # caught-and-continued parse failure the Lambda Errors metric never sees.
        # 1h window matches the helper's own per-function Errors alarm period.
        insight_parser_parse_failure_alarm = cloudwatch.Alarm(
            self,
            "InsightEmailParserParseFailureAlarm",
            alarm_name="life-platform-insight-email-parser-parse-failure",
            metric=cloudwatch.Metric(
                namespace="LifePlatform/Email",
                metric_name="InsightParseFailure",
                period=Duration.hours(1),
                statistic="Sum",
            ),
            evaluation_periods=1,
            threshold=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        insight_parser_parse_failure_alarm.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        # ── Canary custom metric alarms ──
        # ADR-143 (#1333): the DDB + S3 canary legs are the serving path's
        # true-outage signals (serve_stack routes site-api degradation alarms to
        # digest and names these as the outage detectors) — they page (by email since the
        # ADR-143 amendment of 2026-12-13) via the
        # dedicated life-platform-paging topic IN ADDITION to the digest. MCP
        # failure is not a reader outage; it stays digest-only.
        local_paging_topic = sns.Topic.from_topic_arn(self, "PagingTopic", PAGING_TOPIC_ARN)

        # #6747: the consolidated monitoring audit's own schedules, grants and two alarms. Builds NOTHING unless the
        # `monitoring_audit` context is `shadow` (stacks/monitoring_profile.py) — the default tree is unchanged.
        add_monitoring_audit(self, qa_smoke, local_digest_topic, local_alerts_topic)

        def _canary_alarm(aid, aname, mname, page=False, description=None):
            a = cloudwatch.Alarm(
                self,
                aid,
                alarm_name=aname,
                alarm_description=description,
                metric=cloudwatch.Metric(namespace="LifePlatform/Canary", metric_name=mname, period=Duration.seconds(300), statistic="Sum"),
                evaluation_periods=1,
                threshold=1,
                comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
                treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
            )
            a.add_alarm_action(cw_actions.SnsAction(local_digest_topic))
            a.add_ok_action(cw_actions.SnsAction(local_digest_topic))
            if page:
                a.add_alarm_action(cw_actions.SnsAction(local_paging_topic))

        # NOTE: CanaryAnyFailureAlarm removed 2026-03-10 — bug: watched CanaryDDBFail
        # (identical to canary-ddb-failure). The 3 individual alarms below provide full coverage.
        _canary_alarm("CanaryDdbFailureAlarm", "life-platform-canary-ddb-failure", "CanaryDDBFail", page=True)
        _canary_alarm("CanaryMcpFailureAlarm", "life-platform-canary-mcp-failure", "CanaryMCPFail")
        _canary_alarm("CanaryS3FailureAlarm", "life-platform-canary-s3-failure", "CanaryS3Fail", page=True)
        # Reentry sweep (2026-05-03): catches the "Anthropic API access turned off"
        # failure mode (key disabled by Anthropic for billing). Canary runs every 4h,
        # makes a $0.0001 Anthropic call per run, alarm fires within ≤4h of any 4xx.
        _canary_alarm("CanaryAnthropicFailureAlarm", "life-platform-canary-anthropic-failure", "CanaryAnthropicFail")

        # ── Stored-state lane alarms (#2051) ──
        # These two checks no longer gate the CI smoke oracle (a leftover row
        # is not evidence about the code that just shipped, and a rollback
        # cannot delete it — #1921's reasoning, one path over). De-gating is
        # only defensible if the finding gets a signal of its own, so it gets
        # these: digest-routed, not paging — nobody should be woken for a test
        # row, but nobody should discover it twelve days later either, which is
        # exactly what happened on 2026-07-21 → 2026-08-02.
        #
        # The residue counter detects the AFTERMATH; the cleanup alarm detects
        # the CAUSE on the day it happens.
        _canary_alarm("CanarySubscribeResidueAlarm", "life-platform-canary-subscribe-residue", "CanarySubscribeResidueFail")
        _canary_alarm("CanarySubscribeCleanupFailureAlarm", "life-platform-canary-subscribe-cleanup-failure", "CanarySubscribeCleanupFail")

        # ── Recovery posture (#6352) ──
        # DynamoDB publishes no metric for point-in-time recovery, so switching it off was silent. The canary asks
        # on every full run (4-hourly) and emits CanaryPitrFail only when the answer is not ENABLED or cannot be
        # read, so the metric costs nothing while healthy. Digest, not paging: nothing is down, the 35-day undo is.
        # Rent (ADR-103): $0.10/mo. Demote when: the drift sentinel asserts PITR and runs daily.
        _canary_alarm(
            "CanaryPitrDisabledAlarm",
            "life-platform-canary-pitr-disabled",
            "CanaryPitrFail",
            description=(
                "#6352: point-in-time recovery on the life-platform table is not ENABLED, or the canary could not read "
                "its status (the 'PITR:' line in /aws/lambda/life-platform-canary says which). While it is off there is "
                "no 35-day restore and the monthly export cannot run. Check: aws dynamodb describe-continuous-backups "
                "--table-name life-platform. Re-enable: aws dynamodb update-continuous-backups --table-name life-platform "
                "--point-in-time-recovery-specification PointInTimeRecoveryEnabled=true. Then find who changed it: "
                "CloudTrail event UpdateContinuousBackups. Runbook: docs/DISASTER_RECOVERY.md."
            ),
        )

        # ── The canary's own dead-man (#3506) ──
        # Every alarm above is treat_missing_data=NOT_BREACHING on a
        # LifePlatform/Canary metric the canary itself publishes. That is the
        # right posture for a failure counter and it is also, by construction,
        # unfalsifiable: disable the canary's EventBridge rules and all six go
        # quiet and stay OK forever — including life-platform-canary-ddb-failure
        # and -s3-failure, which PAGE. The prober that backs the serving path's
        # two true-outage detectors had no detector of its own; it was waived in
        # the heartbeat ledger on 2026-07-19 as "the 4x-daily synthetic prober",
        # a description that was wrong by ~20x.
        #
        # MEASURED CADENCE (AWS/Lambda Invocations, us-west-2, 2026-09-09→15):
        # 102/102/106/113/114/116/124 per day — TWO rules feed this function,
        # only one of them CDK-owned:
        #   * this stack's `rate(4 hours)`                         -> 6/day
        #   * life-platform-mcp-canary-15min, `rate(15 minutes)`   -> 96/day,
        #     created by deploy/create_mcp_canary_15min.sh (R13-F14), outside CDK
        # Hourly SampleCount over the same 7 days: 175 of 175 buckets populated,
        # MINIMUM 4, median 4. Never once below 4.
        #
        # WHY threshold=2 RATHER THAN THE LITERAL "no invocations". Two reasons,
        # both arithmetic rather than taste:
        #   (a) At threshold=1 this alarm would FLAP every four hours whenever
        #       the 15-min rule alone is missing: `rate(4 hours)` leaves exactly
        #       three empty hourly buckets between runs by construction, so a
        #       3-period evaluation trips, clears, and trips again forever.
        #   (b) The 15-min rule's own death matters and is otherwise invisible.
        #       The six alarms above are Period=300 — they are only worth five
        #       minutes of detection latency BECAUSE the canary probes every
        #       15 minutes. With the 4h rule alone, every hourly bucket holds at
        #       most 1, so this alarm goes to ALARM and STAYS there (no flap),
        #       which is the honest report: the canary is running, at 1/16th of
        #       the cadence its downstream alarms are sized for.
        # 4 consecutive periods, not 3: `rate(4 hours)` guarantees at least one
        # invocation in any 4 consecutive hourly buckets, so 4-of-4 can only
        # breach when the cadence is genuinely degraded — never on rule jitter.
        # Margin against the measured floor is 2x (min 4 vs threshold 2).
        #
        # Digest, not paging (ADR-050): a dead schedule is not itself an outage,
        # and every no-invocations dead-man in the fleet (daily-brief,
        # mcp-warmer, recap-card, hae-webhook) routes to the digest. What it
        # restores is the ability of the SIX alarms above to be believed.
        canary_no_invocations_alarm = cloudwatch.Alarm(
            self,
            "CanaryNoInvocations",
            alarm_name="canary-no-invocations-1h",
            alarm_description=(
                "#3506: life-platform-canary has run fewer than 2 times in each of 4 consecutive hours. "
                "Expected >= 4/hour from two rules (this stack's rate(4 hours) + the script-managed "
                "life-platform-mcp-canary-15min rate(15 minutes)); measured min 4/hour over 175 of 175 "
                "hourly buckets, 2026-09-09..15. This is the dead-man for the six LifePlatform/Canary "
                "notBreaching alarms (ddb/s3/mcp/anthropic/subscribe-cleanup/subscribe-residue, two of "
                "them paging) — while it is lit, their OK state means nothing. Check both EventBridge "
                "rules first: `aws events list-rule-names-by-target --target-arn <canary arn>`."
            ),
            metric=cloudwatch.Metric(
                namespace="AWS/Lambda",
                metric_name="Invocations",
                dimensions_map={"FunctionName": "life-platform-canary"},
                period=Duration.seconds(3600),
                statistic="SampleCount",
            ),
            evaluation_periods=4,
            datapoints_to_alarm=4,
            threshold=2,
            comparison_operator=cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
            # BREACHING, deliberately: a function with no invocations publishes no
            # Invocations datapoint at all, so "missing" IS the failure here.
            treat_missing_data=cloudwatch.TreatMissingData.BREACHING,
        )
        canary_no_invocations_alarm.add_alarm_action(cw_actions.SnsAction(local_digest_topic))
        canary_no_invocations_alarm.add_ok_action(cw_actions.SnsAction(local_digest_topic))

        # ── DLQ depth alarm ──
        dlq_depth = cloudwatch.Alarm(
            self,
            "DlqDepthAlarm",
            alarm_name="life-platform-dlq-depth-warning",
            metric=cloudwatch.Metric(
                namespace="AWS/SQS",
                metric_name="ApproximateNumberOfMessagesVisible",
                dimensions_map={"QueueName": "life-platform-ingestion-dlq"},
                period=Duration.seconds(300),
                statistic="Maximum",
            ),
            evaluation_periods=1,
            threshold=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        dlq_depth.add_alarm_action(cw_actions.SnsAction(local_digest_topic))
        dlq_depth.add_ok_action(cw_actions.SnsAction(local_digest_topic))

        # ── WR-48 Enhancement 5: backstop alarm for the freshness checker itself ──
        # PR-reentry-4 (2026-05-03): the freshness-checker is the platform's gap-detection
        # alarm. Without a backstop, if it silently stops emitting (Lambda crashes / schedule
        # disabled / IAM regression), the platform loses its self-monitoring without anyone
        # noticing. This alarm fires if no `StaleSourceCount` metric has been emitted in the
        # last 26 hours (freshness checker runs daily at 9:45 AM PT = ~16:45 UTC).
        # treat_missing_data=BREACHING is intentional — missing data IS the alarm condition.
        freshness_backstop = cloudwatch.Alarm(
            self,
            "FreshnessCheckerBackstopAlarm",
            alarm_name="life-platform-freshness-checker-not-emitting",
            alarm_description="WR-48 backstop: freshness checker has not emitted StaleSourceCount in >26h. Check the Lambda + EventBridge schedule.",
            metric=cloudwatch.Metric(
                namespace="LifePlatform/Freshness",
                metric_name="StaleSourceCount",
                period=Duration.seconds(26 * 3600),
                statistic="SampleCount",
            ),
            evaluation_periods=1,
            threshold=1,
            comparison_operator=cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.BREACHING,
        )
        freshness_backstop.add_alarm_action(cw_actions.SnsAction(local_digest_topic))
        freshness_backstop.add_ok_action(cw_actions.SnsAction(local_digest_topic))

        # ── 10. (site-api / site-api-ai moved to serve_stack.py — #793, cdk refactor 2026-07-08)

        # ── 11. Site Stats Refresh — 4x/day: 8am, 12pm, 4pm, 8pm PT (15:00, 19:00, 23:00, 03:00 UTC)
        # Invokes ingestion Lambdas synchronously, reads fresh DynamoDB, updates vitals in
        # public_stats.json in-place without any AI calls. Zero incremental cost.
        site_stats_fn = create_platform_lambda(
            self,
            "SiteStatsRefresh",
            function_name="site-stats-refresh",
            source_file="lambdas/web/site_stats_refresh_lambda.py",
            handler="web.site_stats_refresh_lambda.lambda_handler",
            timeout_seconds=300,
            memory_mb=256,
            environment={
                "TABLE_NAME": TABLE_NAME,
                "S3_BUCKET": "matthew-life-platform",
                "USER_ID": "matthew",
            },
            custom_policies=rp.operational_site_stats_refresh(),
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,  # #809/ADR-116: terminal async failures -> DLQ digest (replaces the 2026-05-25 orphan error alarm)
            alerts_topic=None,
            # #794: same staged full-tree bundle as site-api above — no layer (ADR-131).
        )
        # Four EventBridge cron rules — UTC equivalents of 8am/12pm/4pm/8pm Pacific (no DST drift)
        # (the four rows site-stats-refresh#SiteStatsRefresh<label> in config/schedules.json, #4284)
        for label in ("8amPT", "12pmPT", "4pmPT", "8pmPT"):
            add_table_schedule(
                self,
                f"SiteStatsRefresh{label}",
                target=site_stats_fn,
                schedule=table_schedule(f"site-stats-refresh#SiteStatsRefresh{label}"),
            )

        # ── 12. OG Image Generator — daily at 19:30 UTC (11:30 AM PT, after daily brief)
        # Adopted into CDK 2026-06-08 (ADR-081): the last CLI orphan. Its source was
        # already in the monorepo at lambdas/web/og_image_lambda.py (the deployed CLI
        # package was byte-identical) — no relocation needed, just CDK wiring. Pillow-
        # renders 12 PNG + WebP share cards from generated/public_stats.json into
        # generated/assets/images/, then self-invalidates CloudFront. Needs the standalone
        # pillow-layer; imports no shared platform modules so the shared utils layer is
        # intentionally omitted. (NB: web_stack's us-east-1 life-platform-og-image points
        # at the SAME file via a stale `.handler` ref — a separate pre-existing bug; that
        # function has errored since 2026-03-20. Out of scope here; tracked in ADR-081.)
        # #2099: this was a HARDCODED `...:layer:pillow-layer:1` literal, so bumping
        # PILLOW_LAYER_VERSION in constants.py changed nothing here — a rebuilt layer could
        # be published and the two functions that mount it would silently stay on v1. The
        # ARN now flows from the single source (constants.py), which is what makes the
        # build → publish → bump → `cdk deploy` runbook in deploy/build_lambda_layer.py
        # actually land. (ingestion_stack already used GARTH_LAYER_ARN correctly.)
        pillow_layer = _lambda.LayerVersion.from_layer_version_arn(
            self,
            "PillowLayer",
            # Externally managed runtime layer (Pillow) — not the platform shared-utils layer.
            PILLOW_LAYER_ARN,
        )
        create_platform_lambda(
            self,
            "OGImageGenerator",
            function_name="og-image-generator",
            source_file="lambdas/web/og_image_lambda.py",
            handler="web.og_image_lambda.lambda_handler",
            # schedule: config/schedules.json (#4284) — 11:30 AM PT daily, after the daily brief refreshes public_stats
            timeout_seconds=60,
            memory_mb=512,
            additional_layers=[pillow_layer],
            custom_policies=rp.operational_og_image_generator(),
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,  # #2694: terminal async EventBridge failures -> DLQ digest (dead-man primitive, #809/ADR-116)
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
        )

        # ── 12a. Recap Card Generator — daily at 19:30 UTC (11:30 AM PT), #3741.
        # Renders YESTERDAY's card. One day behind on purpose and not as a compromise: Day
        # N is not a finished day until the next morning (MacroFactor lands ~24h late, the
        # night's Whoop sleep arrives the following morning, and computed_metrics for D is
        # written by the compute cron on D+1). A same-evening card would publish a nutrition
        # figure missing dinner and call it the day.
        #
        # A SEPARATE function from og-image-generator above, sharing only the Pillow layer.
        # That one is the public-surface producer with a deliberately tiny role; this one
        # needs DynamoDB, the Telegram secret and SES, and it writes to `recap/` — a prefix with
        # no CloudFront behaviour AND no anonymous read, because the card is private until the
        # owner posts it by hand (ADR-140 rule 5: no automated surface posts a vitals-derived
        # mark, human selection only). It first shipped under `generated/recap/`, where the
        # bucket policy made every card world-readable at a derivable key — the #3559 defect
        # exactly, one prefix over. 'No CloudFront route' was never the property that mattered.
        #
        # The weekly card is derived inside the handler from `day_n % 7 == 0`, not a second
        # rule: genesis moves every cycle and a weekday literal would be silently wrong
        # after the next reset.
        create_platform_lambda(
            self,
            "RecapCardGenerator",
            function_name="recap-card-generator",
            source_file="lambdas/web/recap_card_lambda.py",
            handler="web.recap_card_lambda.lambda_handler",
            # schedule: config/schedules.json (#4284) — 11:30 AM PT daily — the same clock as the OG cards
            # ── TEMPORARY HOLD (owner ruling 2026-09-14) ───────────────────────────────
            # The owner has not yet reviewed the v2 campaign cards, so the schedule renders
            # and stores but sends NOTHING. Delete this line to resume delivery — the
            # handler's own default is `deliver=True` and that stays the designed
            # behaviour; this is a hold, not a contract change.
            #
            # It exists because the hold was ASSUMED and was not real: the rule passed no
            # input, `lambda_handler` reads `event.get("deliver", True)`, and so every
            # scheduled run would have delivered while the owner believed it was
            # render-only. A default is not a decision until something states it.
            schedule_input={"deliver": False},
            timeout_seconds=120,
            memory_mb=512,
            additional_layers=[pillow_layer],
            custom_policies=rp.operational_recap_card_generator(),
            environment={
                "RECAP_S3_PREFIX": "recap/",
                "TELEGRAM_SECRET_ID": "life-platform/telegram",
                "TELEGRAM_BOT_KEY": "headcoach",
            },
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
            # needs_ses deliberately NOT set: the custom policy above already grants
            # ses:SendEmail + ses:SendRawEmail scoped to the identity and config set, and
            # EMAIL_SENDER / EMAIL_RECIPIENT come from create_platform_lambda's shared env
            # block. Setting it too would add a second, broader grant for nothing.
        )

        # ── #3741: the card's absence heartbeat ──────────────────────────────────
        # The first draft of this took a dated EXEMPT on the heartbeat-completeness
        # ledger, reasoning that a missing card is self-evident to its only consumer the
        # same morning — he asked for a card every day to post, so a morning without one
        # is the feature failing in his hand rather than in a log.
        #
        # That reasoning is sound ONLY once he is actually receiving a card every morning,
        # and today he is not: delivery is off by default and the distribution path is
        # still undecided (#3741). Until then "someone would notice" has no one to do the
        # noticing — which is exactly what was believed about the training-note extractor
        # while it sat dark for three months (#3768). An exemption whose premise is not
        # yet true is not an exemption, so this gets the real thing instead.
        #
        # Invocations is the honest metric HERE specifically because this function has
        # exactly ONE trigger — the daily rule above. (The same watch on hevy-backfill
        # would be green by construction, because its hourly poll shares the function
        # with #3764's rebuild rule.) A run that honestly declines to draw a card — no
        # signal, or held by the privacy gate — still INVOKES and still emits a datapoint,
        # so this never false-fires on a quiet day; only a dead schedule reads as zero.
        # Digest, not paging (ADR-050): a missed card costs a day of the campaign, and the
        # backfill script can render any past day on demand.
        recap_no_invocations_alarm = cloudwatch.Alarm(
            self,
            "RecapCardNoInvocations",
            alarm_name="recap-card-no-invocations-24h",
            alarm_description=(
                "#3741: recap-card-generator has not run in 24h. Its only trigger is the 11:30 PT daily "
                "rule, so zero invocations means the schedule is dead — a run that declines to draw a "
                "card still invokes. No daily card is being produced for the campaign."
            ),
            metric=cloudwatch.Metric(
                namespace="AWS/Lambda",
                metric_name="Invocations",
                dimensions_map={"FunctionName": "recap-card-generator"},
                period=Duration.seconds(86400),
                statistic="Sum",
            ),
            evaluation_periods=1,
            threshold=1,
            comparison_operator=cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.BREACHING,
        )
        recap_no_invocations_alarm.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        # ── 12b. Reading Cover Pipeline (ADR-097, Mind pillar Phase A) — on-demand only.
        # Invoked with a book dict; fetches a cover (Open Library → Google Books →
        # designed placeholder), caches it to generated/covers/<bookId>.jpg, and
        # updates BOOK#.coverS3Key. No schedule (the add_book path / MCP triggers it in
        # Phase B). Pillow via the standalone pillow-layer (same as OG); imports no
        # shared-layer modules. Never hot-links — always stores bytes (spec §8).
        create_platform_lambda(
            self,
            "ReadingCoverPipeline",
            function_name="reading-cover-pipeline",
            source_file="lambdas/reading/cover_pipeline_lambda.py",
            handler="reading.cover_pipeline_lambda.lambda_handler",
            timeout_seconds=60,
            memory_mb=512,
            additional_layers=[pillow_layer],
            custom_policies=rp.operational_reading_cover_pipeline(),
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,  # #2694: terminal async invoke failures -> DLQ digest (dead-man primitive, #809/ADR-116)
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
        )

        # ── 12c. Reading Recall Sweep (ADR-097, Mind pillar Phase D) — daily 16:00 UTC
        # (8 AM PT). Queries the sparse GSI1 for due spaced-retrieval prompts, writes
        # the owner-PRIVATE nudge snapshot, emits LifePlatform/Reading::RecallsDue.
        # Fixed-UTC schedule (DST-safe). No AI (gist scoring runs in the MCP answer path).
        create_platform_lambda(
            self,
            "ReadingRecallSweep",
            function_name="reading-recall-sweep",
            source_file="lambdas/reading/reading_recall_sweep_lambda.py",
            handler="reading.reading_recall_sweep_lambda.lambda_handler",
            timeout_seconds=60,
            memory_mb=256,
            custom_policies=rp.operational_reading_recall_sweep(),
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,  # #2694: terminal async EventBridge failures -> DLQ digest (dead-man primitive, #809/ADR-116)
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
        )

        # ── 13. Pipeline Health Check — daily at 13:00 UTC (6 AM PT)
        # SNS_ARN env added 2026-05-25: Lambda hardcodes life-platform-alerts as
        # fallback (the immediate-email topic). Set explicitly to digest so
        # direct publishes batch into the daily alerts-digest email.
        pipeline_health = create_platform_lambda(
            self,
            "PipelineHealthCheck",
            function_name="pipeline-health-check",
            source_file="lambdas/operational/pipeline_health_check_lambda.py",
            handler="operational.pipeline_health_check_lambda.lambda_handler",
            # schedule: config/schedules.json (#4284) — 5x daily, 30 min after ingestion
            timeout_seconds=300,
            memory_mb=256,
            environment={"SNS_ARN": DIGEST_TOPIC_ARN},
            # DI-1.1 (2026-06-20): needs the shared layer for ingest_health + source_state
            # (is_paused). Was previously running on an out-of-band v85 that CDK didn't
            # manage, so source_state silently fell back to the no-op stub.
            custom_policies=rp.pipeline_health_check(),
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,  # #2694: terminal async EventBridge failures -> DLQ digest (dead-man primitive, #809/ADR-116)
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
        )

        # Phase 3.2 (2026-05-16): second EventBridge schedule for compute-output
        # verification. Fires at 16:58 UTC = 9:58 AM PT — between the compute
        # cascade ending at 9:55 and the daily-brief at 10:00. Invokes with
        # {check_compute_outputs: true} so the Lambda runs the DDB freshness
        # check instead of the default Lambda-probe path.
        add_table_schedule(
            self,
            "PipelineHealthComputeCheck",
            target=pipeline_health,
            schedule=table_schedule("pipeline-health-check#PipelineHealthComputeCheck"),
            schedule_input={"check_compute_outputs": True},
            description="Phase 3.2: verify today's compute records exist before daily-brief",
        )

        # ER-01 (2026-06-09): infra-liveness heartbeat. Fires once daily at 17:10
        # UTC = 10:10 AM PT — after the morning ingestion crons (4–10 AM PT hourly)
        # have all run, so the INGEST_HEALTH sentinels reflect the day's attempts.
        # Invokes with {check_ingest_liveness: true} so the Lambda asserts each
        # active source ran + 200'd (vs. behavioral freshness), emitting
        # UnhealthySourceCount for the ingest-liveness-unhealthy alarm.
        add_table_schedule(
            self,
            "PipelineHealthIngestLiveness",
            target=pipeline_health,
            schedule=table_schedule("pipeline-health-check#PipelineHealthIngestLiveness"),
            schedule_input={"check_ingest_liveness": True},
            description="ER-01: assert each active source's ingestion Lambda ran + 200'd (infra-liveness)",
        )

        # ── 14. Hevy Routine Cron (ADR-066) — Phase 3 scheduled generator ──
        # SHIPS DISABLED at the EventBridge level AND SSM /life-platform/hevy/cron_enabled
        # defaults to "false" (belt-and-suspenders gate). Operator flips both ON
        # after ~3 weeks of Phase 1 chat-path usage justifies it (SPEC §2).
        # Schedule expression below is for the eventual cadence — Sunday 06:30 PT
        # (13:30 UTC, UTC-fixed, no DST). Until enabled, the cron does not fire.
        hevy_routine_cron = create_platform_lambda(
            self,
            "HevyRoutineCron",
            function_name="hevy-routine-cron",
            source_file="lambdas/operational/hevy_routine_cron_lambda.py",
            handler="operational.hevy_routine_cron_lambda.lambda_handler",
            timeout_seconds=120,
            memory_mb=256,
            environment={
                "TABLE_NAME": TABLE_NAME,
                "USER_ID": "matthew",
                "S3_BUCKET": "matthew-life-platform",
                "PAUSE_MODE_PARAM": "/life-platform/pause-mode",
                "BUDGET_TIER_PARAM": "/life-platform/budget-tier",
                "HEVY_CRON_ENABLED_PARAM": "/life-platform/hevy/cron_enabled",
                "HEVY_ADD_LOAD_PARAM": "/life-platform/hevy/autoreg_add_load_enabled",
                "HEVY_WRITE_SECRET": "life-platform/hevy-write",
            },
            custom_policies=rp.hevy_routine_cron(),
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,  # #2694: terminal async invoke failures -> DLQ digest (dead-man primitive, #809/ADR-116)
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
            alarm_name="hevy-routine-cron-errors",
        )
        # Manual events.Rule escape hatch — create_platform_lambda's schedule= shortcut
        # auto-enables the rule. ADR-066 ships disabled. Do NOT collapse this back.
        add_table_schedule(
            self,
            "HevyRoutineCronRule",
            target=hevy_routine_cron,
            schedule=table_schedule("hevy-routine-cron#HevyRoutineCronRule"),
            description="ADR-066 ships disabled; operator enables after Phase 1 use justifies it.",
            name="hevy-routine-cron-weekly",
        )

        # ── 14b. Hevy Overnight Branch Re-stamp (#417 / TR-05) ──
        # Runs AFTER the overnight wearable sync and RE-ORDERS / re-highlights
        # which branch of the already-pushed routine is recommended, so the
        # morning's plan reflects the night's recovery. FAILS OPEN: a missed or
        # failed run leaves the last pushed routine fully usable. Never adds or
        # removes a branch.
        #
        # Schedule (UTC-fixed, no DST): 18:00 UTC = 10:00 PST / 11:00 PDT — moved
        # here (from the originally proposed 12:45 UTC) per Matthew's call on
        # PR #711's deferred decision 2a: Whoop recovery refreshes ~17:30 UTC, so
        # 12:45 UTC would have re-stamped on STALE recovery. 18:00 UTC runs after
        # the recovery pull lands. ENABLED here; the SSM belt-and-suspenders gate
        # (/life-platform/hevy/restamp_enabled, default "false") is flipped true
        # as a separate post-merge step so the enabled rule and the new push
        # format (#417 2b) arrive together.
        hevy_restamp = create_platform_lambda(
            self,
            "HevyRestamp",
            function_name="hevy-restamp",
            source_file="lambdas/operational/hevy_restamp_lambda.py",
            handler="operational.hevy_restamp_lambda.lambda_handler",
            timeout_seconds=120,
            memory_mb=256,
            environment={
                "TABLE_NAME": TABLE_NAME,
                "USER_ID": "matthew",
                "S3_BUCKET": "matthew-life-platform",
                "PAUSE_MODE_PARAM": "/life-platform/pause-mode",
                "BUDGET_TIER_PARAM": "/life-platform/budget-tier",
                "HEVY_RESTAMP_ENABLED_PARAM": "/life-platform/hevy/restamp_enabled",
                "HEVY_WRITE_SECRET": "life-platform/hevy-write",
            },
            custom_policies=rp.hevy_restamp(),
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,  # #2694: terminal async EventBridge failures -> DLQ digest (dead-man primitive, #809/ADR-116)
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
            alarm_name="hevy-restamp-errors",
        )
        add_table_schedule(
            self,
            "HevyRestampRule",
            target=hevy_restamp,
            schedule=table_schedule("hevy-restamp#HevyRestampRule"),
            description="#417 TR-05: re-stamps on fresh Whoop recovery (~17:30 UTC refresh); enabled post PR #711 decision 2a.",
            name="hevy-restamp-daily",
        )

        cdk.CfnOutput(self, "FreshnessCheckerArn", value=freshness.function_arn, description="Freshness checker Lambda ARN")
        cdk.CfnOutput(self, "CanaryArn", value=canary.function_arn, description="Canary Lambda ARN")
