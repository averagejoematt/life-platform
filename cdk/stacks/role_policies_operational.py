"""role_policies_operational.py — Operational-stack IAM policies (#2604 extraction).

Holds `_operational_base()` and every `operational_*()` role. Re-exported by
`role_policies.py`. Sibling `role_policies_permanence.py` holds one more
operational role (#1400) and is imported directly by `operational_stack.py`.

Why a sibling and not another block in `role_policies.py`: that module sat AT its
recorded ceiling in `tests/test_module_size_guard.py` (3,291 of 3,291 lines), and that
registry is a shrink-only ratchet — the sanctioned way to add policy is a cohesive
module beside it, never a raised number (#1400 set the precedent with
`role_policies_permanence.py`; #2604 generalised it to the whole file).
"""

from aws_cdk import aws_iam as iam

from stacks.role_policies_base import (
    ACCT,
    BUCKET_ARN,
    CF_DIST_ARN,
    DLQ_ARN,
    KMS_KEY_ARN,
    KMS_KEY_ID,
    NS_AI,
    NS_AI_CANARY,
    NS_BUDGET,
    NS_CANARY,
    NS_COHERENCE,
    NS_COMPUTE,
    NS_EMAIL,
    NS_FRESHNESS,
    NS_INGEST_SHARED,
    NS_QA,
    NS_READING,
    NS_TRAFFIC,
    REGION,
    S3_BUCKET,
    SES_CONFIG_SET_ARN,
    SES_IDENTITY,
    TABLE_ARN,
    _bedrock_statement,
    _charter_twin_list,
    _charter_twin_read,
    _put_metric_data_statement,
    _s3,
    _secret_arn,
    _ses_reader_resources,
)


def _operational_base(
    ddb_actions: list[str] = None,
    needs_ses: bool = False,
    needs_dlq: bool = False,
    needs_s3_read: list[str] = None,
    needs_s3_write: list[str] = None,
    extra_statements: list[iam.PolicyStatement] = None,
) -> list[iam.PolicyStatement]:
    """Build standard operational role policies.

    Operational Lambdas tend to share: DDB read+optional-write, KMS, optional
    SES, optional S3 read/write, optional DLQ. Use this for the simpler ones;
    keep bespoke patterns (canary, qa_smoke, delete_user_data) explicit.
    """
    stmts = [
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=ddb_actions or ["dynamodb:GetItem", "dynamodb:Query"],
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
    ]
    if needs_s3_read:
        stmts.append(
            iam.PolicyStatement(
                sid="S3Read",
                actions=["s3:GetObject"],
                resources=_s3(*needs_s3_read),
            )
        )
    if needs_s3_write:
        stmts.append(
            iam.PolicyStatement(
                sid="S3Write",
                actions=["s3:PutObject"],
                resources=_s3(*needs_s3_write),
            )
        )
    if needs_ses:
        stmts.append(
            iam.PolicyStatement(
                sid="SES",
                actions=["ses:SendEmail", "sesv2:SendEmail"],
                resources=[SES_IDENTITY, SES_CONFIG_SET_ARN],
            )
        )
    if needs_dlq:
        stmts.append(
            iam.PolicyStatement(
                sid="DLQ",
                actions=["sqs:SendMessage"],
                resources=[DLQ_ARN],
            )
        )
    if extra_statements:
        stmts.extend(extra_statements)
    return stmts


def operational_freshness_checker() -> list[iam.PolicyStatement]:
    """Freshness checker: reads DDB + publishes CloudWatch custom metrics, sends SES alert.
    R8-ST4: also calls DescribeSecret on OAuth secrets to check token freshness.
    """
    return [
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:GetItem", "dynamodb:Query"],
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            # #468: the checker writes two sentinel items on the apple_health partition —
            # DATATYPE_LIVENESS (per-datatype last-seen, surfaced on /api/source_freshness)
            # and ALERTSTATE#ah_activity_degraded (episode dedup so the DI-1.6 alert stops
            # re-firing every run). Scoped to that ONE partition via LeadingKeys so the
            # read-mostly checker can never write arbitrary rows.
            sid="DynamoDBWriteApHealthSentinels",
            actions=["dynamodb:PutItem"],
            resources=[TABLE_ARN],
            conditions={"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": ["USER#matthew#SOURCE#apple_health"]}},
        ),
        iam.PolicyStatement(
            # #3563 (finding INT-1): the #1480 journal-dark guard writes its episode-dedup
            # sentinel (ALERTSTATE#notion_journal_dark) on the NOTION partition, reusing the
            # #468 shape above — but that PR never widened the allowlist, so the write
            # AccessDenied'd on every run (155 denials in 14 days) and the dedup has never
            # once worked: every invocation re-opened the episode and re-published to the
            # digest. A SECOND statement rather than a second value in the sentinel
            # statement's LeadingKeys list, for two reasons: the two partitions are
            # independent concerns with independent reasons, and a changed condition on an
            # existing Allow is a NARROWING to deploy/iam_additive_gate.py (#2834) — which
            # strands CI — where a new Allow is admitted as additive.
            sid="DynamoDBWriteNotionAlertState",
            actions=["dynamodb:PutItem"],
            resources=[TABLE_ARN],
            conditions={"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": ["USER#matthew#SOURCE#notion"]}},
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        _put_metric_data_statement("CloudWatchMetrics", NS_COMPUTE, NS_FRESHNESS),  # #5545; #5905: no AI (reached, never called)
        iam.PolicyStatement(
            sid="SES",
            actions=["ses:SendEmail", "sesv2:SendEmail"],
            resources=[SES_IDENTITY, SES_CONFIG_SET_ARN],
        ),
        iam.PolicyStatement(
            # Output-artifact dead-man switch (2026-08-31). The checker ages the heartbeat
            # written by the laptop's daily memory backup — a job that runs under launchd
            # off-platform, where its death is otherwise silent (no partition to look
            # stale, no log line, no failing test, because nothing runs).
            #
            # Read-only and scoped to the ONE prefix. WITHOUT this grant the check reports
            # `unknown` rather than green — deliberately honest, but it means a merge of
            # the checker without `cdk deploy` leaves the switch armed-but-blind and
            # alerting daily. Deploy the two together.
            sid="S3ReadOutputArtifactHeartbeats",
            actions=["s3:GetObject"],
            resources=[f"{BUCKET_ARN}/claude-memory-backup/*"],
        ),
        iam.PolicyStatement(
            # WR-48 root-cause fix (PR-reentry-4, 2026-05-03): the freshness checker
            # was running daily and detecting 4-5 stale sources during the Apr 2 →
            # May 2 silence, but EVERY SNS publish failed with AuthorizationError
            # because this statement was missing.
            # ADR-052: now publishes to BOTH topics — env var SNS_ARN selects the
            # active target (currently digest). Keeping urgent in the grant means
            # an operational override (e.g., for a future "page me now" mode)
            # doesn't require a redeploy.
            sid="SnsPublishAlerts",
            actions=["sns:Publish"],
            resources=[
                f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts",
                f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts-digest",
            ],
        ),
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
        iam.PolicyStatement(
            sid="OAuthSecretDescribe",
            # R8-ST4: DescribeSecret to read LastChangedDate for token health monitoring.
            # 2026-05-28: the freshness checker also monitors MANUAL_ROTATION_SECRETS
            # (Phase 2.6) but the role only granted the 4 OAuth secrets → every run
            # AccessDenied'd on the manual ones (swallowed), so the "catch the next
            # dead OAuth integration" safeguard could never fire. Added the manual set.
            # Dropped dropbox (secret soft-deleted).
            # 2026-07-25 (#1330): re-added strava — it was RE-ENABLED in the checker's
            # OAUTH_SECRETS on 2026-06-20 but the grant was never restored, so the
            # DescribeSecret call AccessDenied'd every day for ~4 weeks (the identical
            # incident class this comment documents). tests/test_freshness_checker_iam_parity.py
            # now asserts the monitored set ⊆ this grant so it can't drift silently again.
            actions=["secretsmanager:DescribeSecret"],
            resources=[
                _secret_arn("life-platform/whoop"),
                _secret_arn("life-platform/withings"),
                _secret_arn("life-platform/strava"),
                # #6351: the two legacy Anthropic key secrets left with the checker's MANUAL_ROTATION_SECRETS entries.
                _secret_arn("life-platform/eightsleep-client"),
                _secret_arn("life-platform/notion"),
                _secret_arn("life-platform/todoist"),
                _secret_arn("life-platform/ingestion-keys"),
            ],
        ),
        # #5220: the checker reaches training_charter through training_notes and read the private twin on every
        # cold start with no grant -- `training_charter.private.json not read (AccessDenied)` flapped
        # swallowed-permission-denial on 2026-10-27/28. Object-scoped read + the prefix list, the #5226 pair.
        _charter_twin_read(),
        _charter_twin_list(),
    ]


def operational_alert_digest() -> list[iam.PolicyStatement]:
    """Alert digest Lambda (ADR-050): drains digest queue, sends one SES summary daily.

    #2827: + cloudwatch:DescribeAlarms (read-only) so every daily run can append
    the STILL-IN-ALARM section — SNS only notifies on transitions, so standing
    reds are otherwise invisible to the digest. DescribeAlarms has no useful
    resource-level scoping (same posture as the cost governor's CloudWatch
    statement)."""
    digest_queue_arn = f"arn:aws:sqs:{REGION}:{ACCT}:life-platform-alerts-digest-queue"
    return [
        iam.PolicyStatement(
            sid="SQSDrain",
            actions=["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:DeleteMessageBatch", "sqs:GetQueueAttributes"],
            resources=[digest_queue_arn],
        ),
        iam.PolicyStatement(
            sid="StandingAlarmSweep",
            actions=["cloudwatch:DescribeAlarms"],
            resources=["*"],
        ),
        iam.PolicyStatement(
            sid="SES",
            actions=["ses:SendEmail", "sesv2:SendEmail"],
            resources=[SES_IDENTITY, SES_CONFIG_SET_ARN],
        ),
        # #5573 R3 (owner, 2026-11-29: "Email per note, next morning", the ADR-170 amendment): the form follow-up reads the
        # Hevy-note request rows and stamps each one mailed/answered. ONE partition (LeadingKeys), Query + UpdateItem only —
        # no PutItem, no other partition.
        iam.PolicyStatement(
            sid="FormFollowupRequestRows",
            actions=["dynamodb:Query", "dynamodb:UpdateItem"],
            resources=[TABLE_ARN],
            conditions={"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": ["USER#matthew#SOURCE#training_constraints"]}},
        ),
        # ...and the channel allowlist its video links come from: that one object, nothing else under config/.
        iam.PolicyStatement(
            sid="FormFollowupAllowlistRead",
            actions=["s3:GetObject"],
            resources=[f"{BUCKET_ARN}/config/form_video_channel_allowlist.json"],
        ),
        # the table and the bucket are CMK-encrypted; an UpdateItem on a CMK table needs GenerateDataKey too
        iam.PolicyStatement(
            sid="FormFollowupKMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
    ]


def operational_traffic_digest() -> list[iam.PolicyStatement]:
    """Weekly traffic digest: reads CloudFront access logs from the log bucket
    (aggregate-only, IPs hashed-then-discarded, no PII retained) + one SES email
    + CloudWatch metric for the empty-log-source heartbeat (#349).

    #1446 (weekly green report): also READS CloudWatch metrics (qa-smoke EMF
    tallies, BudgetTier history, QAPausedByBudget) and the budget-tier SSM
    parameter so the Monday ops email can roll up the QA estate. Read-only
    additions; CloudWatch metric reads cannot be resource-scoped (same posture
    as the cost governor's CloudWatch statement).

    #1452 (QA-depth dial): + ssm:GetParameter on /life-platform/qa-level so the
    green report can surface the dial state (E3) — a lean/off estate must never
    read as a fully-swept green week. Read-only.

    #1954 (subscriber funnel): + dynamodb:Query on the table (and kms:Decrypt —
    the table is CMK-encrypted) so the Monday email can join the subscriber
    partition: counts by status, 7d new-pending/new-confirmed, stray-canary-row
    warning. Query only, never write — the digest is read-only by contract.

    #2835 (ops pack): + s3:GetObject on exactly the folded-report artifact key
    (reconciliation/latest.json) so the Monday email can embed the retired
    standalone report. Read-only addition. (pip-audit/latest.json left the grant
    with its Lambda, #5474 — the pack points at the CI scan instead.)"""
    log_bucket_arn = "arn:aws:s3:::matthew-life-platform-cf-logs"
    return [
        iam.PolicyStatement(
            sid="FoldedOpsArtifactsRead",
            actions=["s3:GetObject"],
            resources=_s3("reconciliation/latest.json"),
        ),
        iam.PolicyStatement(
            sid="SubscriberFunnelRead",
            actions=["dynamodb:Query"],
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="ReadCFLogs",
            actions=["s3:GetObject", "s3:ListBucket"],
            resources=[log_bucket_arn, f"{log_bucket_arn}/*"],
        ),
        iam.PolicyStatement(
            sid="SES",
            actions=["ses:SendEmail", "sesv2:SendEmail"],
            resources=[SES_IDENTITY, SES_CONFIG_SET_ARN],
        ),
        # #5545: the write is namespace-conditioned; the reads are a SEPARATE statement because
        # cloudwatch:namespace is absent from a Get* request and would deny it.
        _put_metric_data_statement("CloudWatchMetrics", NS_TRAFFIC),
        iam.PolicyStatement(
            sid="CloudWatchMetricsRead",
            actions=["cloudwatch:GetMetricData", "cloudwatch:GetMetricStatistics"],
            resources=["*"],
        ),
        iam.PolicyStatement(
            sid="OpsDialParamRead",
            actions=["ssm:GetParameter"],
            resources=[
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier",
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/qa-level",  # #1452
            ],
        ),
    ]


def operational_dlq_consumer() -> list[iam.PolicyStatement]:
    """DLQ consumer: reads the DLQ, re-drives transient failures to the source
    Lambda, tracks retries in a durable DDB ledger, archives + escalates
    permanent/repeated failures (S3 + SNS page + SES summary). ADR-115 / #402."""
    # #5980: read at call time — role_policies_base (imported above) is what puts lambdas/ on sys.path.
    from operational.redrive_targets import REDRIVE_TARGETS

    return [
        iam.PolicyStatement(
            sid="SQS",
            actions=["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"],
            resources=[DLQ_ARN],
        ),
        iam.PolicyStatement(
            sid="SES",
            actions=["ses:SendEmail", "sesv2:SendEmail"],
            resources=[SES_IDENTITY, SES_CONFIG_SET_ARN],
        ),
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
        # Durable retry ledger (ADR-115): the SYSTEM#dlq-ledger partition survives
        # the delete→re-invoke→re-land cycle so failure counts accumulate. Scoped
        # to the single table; no GSI (composite-key access only).
        iam.PolicyStatement(
            sid="DlqLedger",
            actions=["dynamodb:GetItem", "dynamodb:UpdateItem"],
            resources=[TABLE_ARN],
        ),
        # The table is CMK-encrypted — writes need data-key access on the DDB CMK.
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        # Escalation page: reuse the existing urgent operator topic (ADR-050/115).
        iam.PolicyStatement(
            sid="EscalationPage",
            actions=["sns:Publish"],
            resources=[f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts"],
        ),
        # Archive permanent failures for post-mortem (was AccessDenied — 2026-05-28).
        iam.PolicyStatement(
            sid="S3Archive",
            actions=["s3:PutObject"],
            resources=_s3("dead-letter-archive/*"),
        ),
        # Re-drive transient failures: resolve the source function from the
        # triggering EventBridge rule, then re-invoke it (2026-05-28).
        iam.PolicyStatement(
            sid="ResolveRuleTarget",
            actions=["events:ListTargetsByRule"],
            resources=[f"arn:aws:events:{REGION}:{ACCT}:rule/LifePlatform*"],
        ),
        # #5980: scoped from `function:*` to the functions the consumer is allowed to re-drive —
        # operational/redrive_targets.py, the same set the Lambda checks before every invoke.
        iam.PolicyStatement(
            sid="RedriveInvoke",
            actions=["lambda:InvokeFunction"],
            resources=[f"arn:aws:lambda:{REGION}:{ACCT}:function:{name}" for name in sorted(REDRIVE_TARGETS)],
        ),
    ]


def operational_remediation_dispatcher() -> list[iam.PolicyStatement]:
    """Remediation dispatcher (ADR-064 urgent fast path): subscribed to the
    life-platform-alerts SNS topic; reads the GH dispatch PAT from Secrets
    Manager; writes a 30-min dedupe marker to S3."""
    return [
        iam.PolicyStatement(
            sid="GHToken",
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/github-dispatch-token")],
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt"],
            resources=[f"arn:aws:kms:{REGION}:{ACCT}:key/{KMS_KEY_ID}"],
        ),
        iam.PolicyStatement(
            sid="Dedupe",
            actions=["s3:GetObject", "s3:PutObject"],
            resources=_s3("remediation-log/dispatch-dedupe/*"),
        ),
        # HeadObject on a non-existent key returns 403 instead of 404 without
        # ListBucket — the Lambda's existence check (_seen) needs the 404 to
        # signal "first time, go ahead and dispatch."
        iam.PolicyStatement(
            sid="DedupeList",
            actions=["s3:ListBucket"],
            resources=[f"arn:aws:s3:::{S3_BUCKET}"],
            conditions={"StringLike": {"s3:prefix": ["remediation-log/dispatch-dedupe/*"]}},
        ),
    ]


def operational_cost_governor() -> list[iam.PolicyStatement]:
    """Cost governor (budget guardrails): estimate spend (Cost Explorer non-AI +
    Bedrock per-model token metrics), write the budget tier to SSM, emit metrics,
    alert on tier change. ce:* and cloudwatch:* have no resource-level scoping."""
    return [
        iam.PolicyStatement(
            sid="CostExplorer",
            actions=["ce:GetCostAndUsage"],
            resources=["*"],
        ),
        iam.PolicyStatement(
            sid="CloudWatch",
            actions=[
                "cloudwatch:GetMetricData",
                "cloudwatch:GetMetricStatistics",
                "cloudwatch:ListMetrics",
            ],
            resources=["*"],
        ),
        # #5545: the governor WRITES LifePlatform/Budget (tier, projections, surge flips) and
        # LifePlatform/AI (TokenAlarmGenesisWindowActive) — and, after this, it is the only role
        # that can write Budget. Reads above stay unconditioned (they read AWS/Bedrock too).
        _put_metric_data_statement("CloudWatchMetrics", NS_AI, NS_BUDGET),
        iam.PolicyStatement(
            sid="BudgetTierParam",
            actions=["ssm:GetParameter", "ssm:PutParameter"],
            resources=[
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier",
                # #822: the projection breakdown persisted alongside the tier so
                # the daily brief can render its budget-headroom line.
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-breakdown",
                # ADR-133 (#739): edge-triggered surge-mode state, so the alert
                # fires only on engage/disengage, not every enforcement run.
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/surge-active",
            ],
        ),
        iam.PolicyStatement(
            sid="Alert",
            actions=["sns:Publish"],
            resources=[f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts"],
        ),
        # #5821: a tier change below the tier-3 hard cutoff is one line in the daily LP digest
        # (common.ops_digest). Fail-soft in the lambda — without this grant the publish fails and
        # the change is emailed on the alerts topic exactly as before.
        iam.PolicyStatement(
            sid="DigestLine",
            actions=["sns:Publish"],
            resources=[f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts-digest"],
        ),
    ]


# #5513: the canary's DynamoDB partitions, one per job (round trip, subscribe check, gate-recheck state).
CANARY_ROUND_TRIP_PARTITIONS = ("CANARY#matthew",)
CANARY_SUBSCRIBER_PARTITIONS = ("USER#matthew#SOURCE#subscribers",)
CANARY_STATE_PARTITIONS = ("USER#system",)

# #5513: delete-user-data writes only USER#* partitions, never a protected one except the two rows it owns there.
DELETE_USER_DATA_WRITE_ACTIONS = ["dynamodb:BatchWriteItem", "dynamodb:DeleteItem", "dynamodb:PutItem"]
DELETE_USER_DATA_WRITE_PARTITIONS = ("USER#*",)
DELETE_USER_DATA_PROTECTED_PARTITIONS = ("USER#matthew#*", "USER#admin#*", "USER#system", "USER#system#*")
DELETE_USER_DATA_OWNED_PROTECTED_PARTITIONS = ("USER#matthew#SOURCE#subscribers", "USER#admin#SOURCE#deletion_log")


def _leading_keys(partitions: tuple) -> dict:
    """Every key in the request must match one of `partitions` (the condition shape role_policies_serve uses)."""
    return {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": list(partitions)}}


def operational_canary() -> list[iam.PolicyStatement]:
    """Canary: write-read-delete round-trip test on DDB + S3, optional MCP check, SES alert."""
    return [
        iam.PolicyStatement(
            sid="DynamoDB",
            # Canary writes a synthetic record, reads it back, then deletes it.
            # #1954: + Query (read-only, Select=COUNT) so the subscribe check can
            # assert ZERO synthetic source='canary' rows survive in the subscriber
            # partition after cleanup — a silent cleanup failure left a stray row
            # sitting 12 days (2026-07-21).
            # #5513: each verb reaches only the partition that uses it — before this, DeleteItem reached every
            # partition in the table. The round trip lives in CANARY#matthew.
            actions=["dynamodb:PutItem", "dynamodb:GetItem", "dynamodb:DeleteItem"],
            resources=[TABLE_ARN],
            conditions=_leading_keys(CANARY_ROUND_TRIP_PARTITIONS),
        ),
        iam.PolicyStatement(
            # #1954 subscribe check: COUNT the synthetic source='canary' rows, read one back, delete it (#5513 scope).
            sid="DynamoDBSubscriberCheck",
            actions=["dynamodb:Query", "dynamodb:GetItem", "dynamodb:DeleteItem"],
            resources=[TABLE_ARN],
            conditions=_leading_keys(CANARY_SUBSCRIBER_PARTITIONS),
        ),
        iam.PolicyStatement(
            # Gate-recheck state USER#system / CANARY#last_state: read the previous failures, write this run's.
            sid="DynamoDBCanaryState",
            actions=["dynamodb:GetItem", "dynamodb:PutItem"],
            resources=[TABLE_ARN],
            conditions=_leading_keys(CANARY_STATE_PARTITIONS),
        ),
        iam.PolicyStatement(
            # #6352: read whether point-in-time recovery is still on (operational/recovery_posture.py). Read-only.
            sid="ReadPitrStatus",
            actions=["dynamodb:DescribeContinuousBackups"],
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            sid="KMS",
            # DDB table uses CMK — canary needs decrypt + generate for PutItem/GetItem
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="S3Canary",
            # Canary writes to canary/ prefix, reads back, then deletes
            actions=["s3:PutObject", "s3:GetObject", "s3:DeleteObject"],
            resources=_s3("canary/*"),
        ),
        _put_metric_data_statement("CloudWatchMetrics", NS_AI, NS_CANARY),  # #5545
        iam.PolicyStatement(
            sid="Secrets",
            # MCP check needs the Bearer token from life-platform/mcp-api-key.
            # The inference check (post-reentry, 2026-05-03 — the morning the vendor disabled
            # the platform's API key and daily-brief failed silently for ~2 hours) has probed
            # Bedrock with this role's own IAM auth since ADR-062: a tiny ($0.0001) call every
            # 4h, CanaryAnthropicFail on any failure, alarm wired to SNS. It reads no API key,
            # so #6351 removed the legacy Anthropic key secret from this grant.
            actions=["secretsmanager:GetSecretValue"],
            resources=[
                _secret_arn("life-platform/mcp-api-key"),
            ],
        ),
        iam.PolicyStatement(
            # SEC-02 (#780): discover the MCP Function URL at runtime instead of a
            # committed env var (the URL is the auth boundary; the repo is public).
            sid="DiscoverMcpUrl",
            actions=["lambda:GetFunctionUrlConfig"],
            resources=[f"arn:aws:lambda:{REGION}:{ACCT}:function:life-platform-mcp"],
        ),
        # ADR-062: canary's AI health-check now invokes Bedrock (was direct
        # Anthropic API). Catches the Bedrock access/throttle failure modes.
        _bedrock_statement(),
        iam.PolicyStatement(
            sid="SESAlert",
            # Canary sends an SES alert email when checks fail
            actions=["ses:SendEmail"],
            resources=[SES_IDENTITY],
        ),
    ]


def operational_qa_smoke() -> list[iam.PolicyStatement]:
    """QA smoke: reads DDB + cache, S3, MCP API key, Lambda/Secrets inventory, sends SES report.

    #1096: + Bedrock invoke (the nightly "Reader Truth" Haiku pass) and the
    budget-tier SSM read so budget_guard.allow("reader_truth_qa") gates it for
    real (without the grant, the guard's fail-open would silently report tier 0).

    #1440: + cloudwatch:PutMetricData. check_reader_truth() now calls
    reader_truth_qa.emit_budget_pause_metric() on a budget-tier pause (the
    QAPausedByBudget metric that feeds the new digest alarm). The emit lives in
    the SHARED lambdas/reader_truth_qa.py module (not this file), so the AST-scan
    #1196 lockstep gate (tests/test_put_metric_data_grant_lockstep.py) can't
    auto-detect it as an emitter — same documented exception as ai_calls/
    bedrock_client/retry_utils. Granted by hand here per the #1440 IAM check;
    without it the emit fails AccessDenied, fail-soft, same failure class #1196
    guards against for directly-wired emitters.

    #4022: + secretsmanager:GetSecretValue on life-platform/github-dispatch-token and
    s3:PutObject on remediation-log/closure-probe/* — arms the close-on-first-live-output
    leg's GitHub write path (report-only without this grant; see closure_probe_qa.py).
    """
    return [
        _bedrock_statement(),
        # #5545: QA (reader_truth_qa budget-pause), Freshness, AI/Compute and the ingestion framework's
        # DynamoDB/OAuth — every namespace qa_smoke's import closure can write.
        _put_metric_data_statement("CloudWatchMetrics", NS_AI, NS_COMPUTE, NS_FRESHNESS, NS_QA, *NS_INGEST_SHARED),
        iam.PolicyStatement(
            sid="SSMBudgetTier",
            actions=["ssm:GetParameter"],
            resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier"],
        ),
        # #2824: the reader-truth pass builds its phase_context through
        # coach_checkin.read_cycle() (the ADR-077 cycle stamp). This role granted
        # budget-tier only, so read_cycle() fail-softs to no cycle and the nightly
        # check grades against the wrong experiment generation — the #2959
        # cycle-param class (#3059 fixed the CI diagnosis role's copy).
        iam.PolicyStatement(
            sid="ExperimentCycleRead",
            actions=["ssm:GetParameter"],
            resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
        ),
        iam.PolicyStatement(
            sid="DynamoDB",
            # #1953: + PutItem — check_predict_week_freshness persists its
            # consecutive-dark-day streak in ONE state row
            # (USER#matthew#SOURCE#qa_predict_dark / STATE#predict_dark) so a dark
            # predict widget escalates WARN -> FAIL across nightly runs. The write
            # is fail-soft in the lambda (degrades to the single-day WARN without
            # the grant), but the >=2-day escalation only works once this deploys.
            # #3860: + Scan — check_pk_family_census() runs the ADR-077 totality census
            # nightly (experiment.pk_census), which is a full pk+sk table scan by nature:
            # its whole job is to enumerate EVERY live pk family, so there is no key
            # condition that could express it. Without this grant the scan
            # AccessDenied's into the check's errored branch and the nightly reports
            # "census errored" forever — a check that cannot pass, which is the #3563
            # swallowed-denial class this platform has already paid for once.
            actions=[
                "dynamodb:GetItem",
                "dynamodb:Query",
                "dynamodb:PutItem",
                "dynamodb:Scan",
                "dynamodb:BatchGetItem",
            ],  # #6603: routine pointers (routine_repo.current_items)
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            sid="KMS",
            # DDB table uses CMK — required for all GetItem/Query calls
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="S3Read",
            actions=["s3:GetObject"],
            # dashboard/* + config/* + blog/* (blog/* is now unread — #2307 deleted the orphaned blog-links check)
            # + ai-canary-log/* (#1956: check_canary_precision reads the canary's
            #   dated findings records for the nightly grounded false-positive-rate
            #   line; fail-soft in the lambda — degrades to a WARN naming this
            #   grant until it deploys).
            # + raw/matthew/health_auto_export/* (#4628): hae_additive_integrity_qa reads
            #   the last few days' archived HAE payloads back to compare each stored
            #   additive day total with the readings actually delivered. Scoped to the one
            #   HAE payload prefix (listing is already granted by S3List's raw/*); fail-soft
            #   in the lambda — an alarmed warn naming this grant until it deploys.
            resources=_s3("dashboard/*", "config/*", "blog/*", "ai-canary-log/*", "raw/matthew/health_auto_export/*"),
        ),
        # #5220: qa-smoke reads the charter (config/* GetObject above covers the twin); the missing twin must answer 404
        # `absent`, not 403, or every cold start trips swallowed-permission-denial.
        _charter_twin_list(),
        iam.PolicyStatement(
            sid="S3List",
            actions=["s3:ListBucket"],
            resources=[BUCKET_ARN],
            # check_avatar_assets lists the character avatar sprites (was AccessDenied —
            # 2026-06-03). blog/* kept scoped for if/when that surface is revived.
            # + raw/* (#1949): check_raw_archive_liveness lists each registry
            #   raw_layout prefix (metadata only — LastModified; no GetObject on
            #   raw/*) so a DDB-fresh/raw-dead source reds a check instead of
            #   printing into an unread log for five months. Fail-soft in the
            #   lambda — degrades to a WARN naming this grant until it deploys.
            # + ai-canary-log/* (#3502): S3Read above already grants GetObject on
            #   this prefix, but WITHOUT ListBucket S3 answers a *missing* key with
            #   403 AccessDenied instead of 404 NoSuchKey (it will not confirm or
            #   deny existence to a caller who cannot list). check_canary_precision
            #   walks 14 trailing dates while the canary runs 3x/week, so 8+ of them
            #   are legitimately absent — every one came back 403, the narrow
            #   NoSuchKey catch missed it, and the whole check bailed to a chronic
            #   warn. Measured: 249 "canary precision unreadable" events in 30d and
            #   ZERO rate lines. The grant makes absence answer 404; the lambda-side
            #   half (treat 403/404 per-date as "no record", never a bail) ships in
            #   the same PR so neither half alone is a silent no-op.
            conditions={"StringLike": {"s3:prefix": ["dashboard/avatar/*", "blog/*", "raw/*", "ai-canary-log/*"]}},
        ),
        iam.PolicyStatement(
            sid="SecretsGetMCP",
            # check_mcp_tool_calls: fetch MCP API key
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/mcp-api-key")],
        ),
        iam.PolicyStatement(
            sid="SecretsGetNotion",
            # #1840 check_notion_template_schema: reads the live Notion Journal
            # database schema to catch code<->Notion-schema drift (TEMPLATE_SK
            # options the live `Template` select property doesn't have yet, the
            # #1572/#1573 inert-ship class). Same secret notion_lambda.py reads.
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/ingestion-keys")],
        ),
        iam.PolicyStatement(
            sid="SecretsInventory",
            # check_lambda_secrets: list all secrets to validate Lambda SECRET_NAME refs
            actions=["secretsmanager:ListSecrets"],
            resources=["*"],
        ),
        iam.PolicyStatement(
            sid="LambdaList",
            # check_lambda_secrets: enumerate Lambda env vars to find stale SECRET_NAME values
            actions=["lambda:ListFunctions"],
            resources=["*"],
        ),
        iam.PolicyStatement(
            # SEC-02 (#780): discover the MCP Function URL at runtime instead of a
            # committed env var (the URL is the auth boundary; the repo is public).
            sid="DiscoverMcpUrl",
            actions=["lambda:GetFunctionUrlConfig"],
            resources=[f"arn:aws:lambda:{REGION}:{ACCT}:function:life-platform-mcp"],
        ),
        iam.PolicyStatement(
            sid="SES",
            actions=["ses:SendEmail", "sesv2:SendEmail"],
            resources=[SES_IDENTITY, SES_CONFIG_SET_ARN],
        ),
        # #4022: close-on-first-live-output leg (operational.closure_probe_qa). Reuses the
        # remediation dispatcher's scoped GitHub identity (ADR-064) rather than minting a
        # second PAT. `describe-secret` on life-platform/github-dispatch-token shows
        # KmsKeyId=null (the AWS-managed aws/secretsmanager key, not the platform CMK) —
        # no separate kms:Decrypt grant is needed here; the pre-existing "KMS" statement
        # above (kms:Decrypt + GenerateDataKey on KMS_KEY_ARN) is for the DDB table's CMK
        # and is unrelated to this secret.
        iam.PolicyStatement(
            sid="SecretsGetClosureProbeToken",
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/github-dispatch-token")],
        ),
        # #4022: the audit line the leg writes BEFORE every close (audit-first —
        # no audit object, no comment, no close).
        iam.PolicyStatement(
            sid="S3WriteClosureProbeAudit",
            actions=["s3:PutObject"],
            resources=_s3("remediation-log/closure-probe/*"),
        ),
        # #5821: a run whose failures are all content_truth is one line in the daily LP digest
        # (common.ops_digest), not an email. Fail-soft in the lambda — without this grant the
        # publish fails and the failure email goes out exactly as before.
        iam.PolicyStatement(
            sid="DigestLine",
            actions=["sns:Publish"],
            resources=[f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts-digest"],
        ),
    ]


def operational_reading_cover_pipeline() -> list[iam.PolicyStatement]:
    """Reading cover pipeline (ADR-097): reads/updates BOOK# items + writes the
    cached cover JPEG under generated/covers/. No Bedrock (enrichment runs in the
    MCP add_book path, Phase B). The /index/* resource is included for forward
    compatibility with the new reading GSIs (ADR-097)."""
    return [
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem", "dynamodb:UpdateItem"],
            resources=[TABLE_ARN, f"{TABLE_ARN}/index/*"],
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="S3WriteCovers",
            actions=["s3:PutObject"],
            resources=_s3("generated/covers/*"),
        ),
    ]


def operational_reading_recall_sweep() -> list[iam.PolicyStatement]:
    """Reading recall sweep (ADR-097, Phase D): queries the sparse GSI1 for due
    recall prompts, writes the owner-private nudge snapshot, emits a CloudWatch
    count. No Bedrock (gist scoring runs in the MCP answer path)."""
    return [
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem"],
            resources=[TABLE_ARN, f"{TABLE_ARN}/index/*"],
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        _put_metric_data_statement("CloudWatchMetrics", NS_COMPUTE, NS_READING),  # #5545; #5905: no AI (reached, never called)
    ]


def operational_key_rotator() -> list[iam.PolicyStatement]:
    """Key rotator: rotates MCP API key in Secrets Manager.

    UpdateSecretVersionStage is what `finish_secret` calls to move AWSCURRENT onto the
    pending version. It was dropped on 2026-03-10 (d2f996914 re-added this function after
    385894fbb truncated the file), so every rotation failed at finishSecret (#4707).
    tests/test_key_rotator_grants_4707.py derives the action set from the Lambda's own
    `sm.<method>` calls and reds on any call this statement does not grant.
    """
    return [
        iam.PolicyStatement(
            sid="Secrets",
            actions=[
                "secretsmanager:GetSecretValue",
                "secretsmanager:PutSecretValue",
                "secretsmanager:UpdateSecret",
                "secretsmanager:UpdateSecretVersionStage",
                "secretsmanager:DescribeSecret",
            ],
            resources=[_secret_arn("life-platform/mcp-api-key")],
        ),
    ]


def operational_data_export() -> list[iam.PolicyStatement]:
    """Data export: starts the monthly whole-table DynamoDB export and nothing else (#6352).

    Narrowed on the owner's ruling of 2026-12-10 (condition 3, "least-privilege export role"). The role used to also
    hold table-wide GetItem/Query/Scan, PutObject on exports/* and GenerateDataKey on the table key. They served the
    partitioned JSON dump, dormant since 2026-03-05, and together they allowed a plain table dump outside the
    protected backups/ddb-export/ prefix. That dump is retired (the handler refuses it): the role no longer holds the
    reads or the exports/* write.

    What the export needs, and nothing more:
      - ExportTableToPointInTime on the table (DynamoDB writes the export with the CALLER's permissions, on the export
        prefix only; s3:PutObjectAcl is deliberately NOT granted: the bucket is BucketOwnerEnforced).
      - kms:Decrypt on the TABLE's key: DynamoDB reads a customer-key table through the caller's permission on that
        key ("given through the IAM User/Role that triggers the export job"). Decrypt only; GenerateDataKey on the
        table key was never used by an export.
      - s3:ListBucket (this prefix only) so the next run can find the previous export's manifest, and s3:PutObject +
        s3:AbortMultipartUpload on backups/ddb-export/* only.
      - the recovery key's GenerateDataKey + Decrypt, granted in cdk/stacks/recovery_export_key.py.
    """
    return [
        iam.PolicyStatement(
            sid="StartTableSnapshot",
            actions=["dynamodb:ExportTableToPointInTime"],
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            # The next month's run looks for the previous export's completion manifest. Listing only, this prefix only.
            sid="ListTableSnapshots",
            actions=["s3:ListBucket"],
            resources=[BUCKET_ARN],
            conditions={"StringLike": {"s3:prefix": ["backups/ddb-export/*"]}},
        ),
        iam.PolicyStatement(
            sid="WriteTableSnapshot",
            actions=["s3:PutObject", "s3:AbortMultipartUpload"],
            resources=_s3("backups/ddb-export/*"),
        ),
    ]


def operational_delete_user_data() -> list[iam.PolicyStatement]:
    """Delete-user-data (P7.3): wipes a user's data from DDB + S3 + Secrets.
    Audit record written to DDB USER#admin#SOURCE#deletion_log.
    Refuses to operate on protected users (matthew/admin/system) — enforced in code.
    GetItem added for #1350: the single-subscriber deletion path looks up ONE row
    (USER#{owner}#SOURCE#subscribers / EMAIL#{hash}) before deleting it.
    """
    return [
        iam.PolicyStatement(
            # Reads stay table-wide: finding a user's rows is a filtered Scan, which no key condition can scope.
            sid="DynamoDB",
            actions=["dynamodb:GetItem", "dynamodb:Scan"],
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            # #5513: writes and deletes reach USER#* partitions only. The protected owner, admin and system
            # partitions are refused by an explicit Deny in operational_stack.py (DenyProtectedPartitionWrites;
            # the policy-enumeration test stubs do not model iam.Effect), except the two rows this role owns
            # there: the subscriber list and the deletion log.
            sid="DynamoDBWriteUserPartitions",
            actions=DELETE_USER_DATA_WRITE_ACTIONS,
            resources=[TABLE_ARN],
            conditions=_leading_keys(DELETE_USER_DATA_WRITE_PARTITIONS),
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="S3DeleteUserData",
            actions=["s3:ListBucket"],
            resources=[BUCKET_ARN],
        ),
        iam.PolicyStatement(
            sid="S3DeleteUserObjects",
            # Restricted to user-prefixed paths (not matthew's data — Lambda
            # also refuses 'matthew' in code).
            actions=["s3:DeleteObject"],
            resources=_s3("raw/*", "uploads/*", "dashboard/*", "generated/*", "exports/*"),
        ),
        iam.PolicyStatement(
            sid="SecretsList",
            actions=["secretsmanager:ListSecrets"],
            resources=["*"],
        ),
        iam.PolicyStatement(
            sid="SecretsDelete",
            actions=["secretsmanager:DeleteSecret"],
            # Scoped to life-platform/<user_id>/* — owner secrets (life-platform/<name>,
            # one path segment) are NOT included.
            resources=[f"arn:aws:secretsmanager:{REGION}:{ACCT}:secret:life-platform/*/*"],
        ),
    ]


def operational_data_reconciliation() -> list[iam.PolicyStatement]:
    """Data reconciliation: reads DDB, writes the report artifact (#2835 — the
    standalone SES email is retired; delivery is reconciliation/latest.json,
    embedded by the Monday ops pack)."""
    return _operational_base(
        ddb_actions=["dynamodb:GetItem", "dynamodb:Query", "dynamodb:Scan"],
        needs_s3_write=["reconciliation/*"],
    )


def operational_coherence_sentinel() -> list[iam.PolicyStatement]:
    """Coherence Sentinel: read-only DDB (predictions, computed metrics, served
    narratives) + emit LifePlatform/Coherence metrics + a budget-gated Bedrock
    (Haiku) semantic pass + persist its digest to a scoped audit prefix. No
    platform writes (coherence-log/ is an out-of-band audit trail, not site/data)."""
    return _operational_base(
        ddb_actions=["dynamodb:GetItem", "dynamodb:Query"],
        extra_statements=[
            _put_metric_data_statement("CoherenceMetrics", NS_AI, NS_COHERENCE, NS_COMPUTE),  # #5545
            iam.PolicyStatement(
                sid="CoherenceAuditLog",
                # Durable findings record so the remediation agent (and a human) can
                # see WHAT failed when the coherence-overall alarm fires — the alarm
                # itself only carries "OverallAlarm >= 1". Scoped to the audit prefix.
                actions=["s3:PutObject"],
                resources=_s3("coherence-log/*"),
            ),
            _bedrock_statement(),
            iam.PolicyStatement(
                sid="BudgetTierRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier"],
            ),
            # #5220: reads the charter through the shared loader; GetObject on the one twin key + the prefix list make the
            # absent twin a 404 instead of an AccessDenied the swallowed-denial alarm counts on every cold start.
            _charter_twin_read(),
            _charter_twin_list(),
        ],
    )


def operational_ai_quality_canary() -> list[iam.PolicyStatement]:
    """AI Quality Canary (#385): read-only DDB (#1956: feeds the ask pipeline's
    OWN context builders — _ask_fetch_context reads vitals/profile/character/
    computed items under the canary's role to derive the grounded-digits
    universe) + INVOKE the site-api-ai Lambda directly (never through
    CloudFront, so no reader rate-limit quota is spent) + emit LifePlatform/
    AICanary metrics + a budget-gated Haiku advisory judge + persist findings to
    a scoped audit prefix. No platform writes (ai-canary-log/ is an out-of-band
    audit trail, not site/data)."""
    return _operational_base(
        ddb_actions=["dynamodb:GetItem", "dynamodb:Query"],
        extra_statements=[
            iam.PolicyStatement(
                sid="InvokeSiteApiAi",
                actions=["lambda:InvokeFunction"],
                resources=[f"arn:aws:lambda:{REGION}:{ACCT}:function:life-platform-site-api-ai"],
            ),
            _put_metric_data_statement("CanaryMetrics", NS_AI, NS_AI_CANARY, NS_COMPUTE),  # #5545
            iam.PolicyStatement(
                # #1589: the probes must present x-amj-origin or site-api-ai's
                # R22-SEC-03 gate 403s every synthetic event (canary blind).
                sid="OriginSecretRead",
                actions=["secretsmanager:GetSecretValue"],
                resources=[_secret_arn("life-platform/site-api-origin-secret")],
            ),
            iam.PolicyStatement(
                sid="CanaryAuditLog",
                actions=["s3:PutObject"],
                resources=_s3("ai-canary-log/*"),
            ),
            iam.PolicyStatement(
                # #2655: the canary derives its blocked-term probe set from the
                # ER-06 content-filter vocabulary. #2503 (2026-08-09) moved that
                # vocabulary off-repo behind content_filter_channel, which reads
                # env -> gitignored local file -> S3. This role had s3:PutObject
                # to its audit prefix and NO GetObject anywhere, so every run
                # since 2026-08-10 raised ContentFilterUnavailable before the
                # first probe. _from_s3_boto swallows the AccessDenied, so the
                # failure presented as "no source available" rather than
                # "permission denied" — and with no DLQ the three retries
                # vanished. Scoped to the one object it actually reads.
                #
                # #2824: + config/personas.json. The canary runs the ask pipeline's
                # OWN context builders, which reach persona_registry.load_registry()
                # for the coach identity on a board answer; #2655's repair granted
                # content_filter.json EXACTLY, so personas.json was out of its scope
                # and the registry read still fail-softs to an empty registry.
                # Object-scoped, same as its sibling — not the house-standard config/*.
                sid="S3ConfigRead",
                actions=["s3:GetObject"],
                resources=_s3("config/content_filter.json", "config/personas.json"),
            ),
            # #5220: same shared-loader charter read as coherence_sentinel — the one twin key + the prefix list.
            _charter_twin_read(),
            _charter_twin_list(),
            _bedrock_statement(),
            iam.PolicyStatement(
                sid="BudgetTierRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier"],
            ),
        ],
    )


def operational_recap_card_generator() -> list[iam.PolicyStatement]:
    """The daily recap card (#3741): reads the day, writes one PNG, sends it to him.

    A SEPARATE role from the OG generator on purpose. That function is the public-surface
    producer — every crawler's first pixel of this platform — and its role is a deliberately
    tiny two-key GetObject plus two write prefixes. This one needs DynamoDB across six
    partitions, the Telegram secret and SES, and hanging all of that on the public producer
    would widen the blast radius of the one Lambda whose output everyone sees.

    Write scope is one partition. `recap_cards` holds the picker's record — what was drawn,
    what the losing candidates scored, what the privacy gate ruled, which channel took it —
    and the LeadingKeys condition (#468's shape) means this role can write nothing else.

    SES: `send_raw_email` is a DISTINCT IAM action from `send_email`, and the card is a MIME
    message with an attachment, so `needs_ses=True` would not have been enough. Naming both
    rather than discovering it at 11:30 the morning after.
    """
    return _operational_base(
        ddb_actions=["dynamodb:GetItem", "dynamodb:Query"],
        needs_dlq=True,
        needs_s3_write=["recap/*"],
        extra_statements=[
            iam.PolicyStatement(
                sid="DynamoDBWriteRecapRecord",
                actions=["dynamodb:PutItem"],
                resources=[TABLE_ARN],
                conditions={"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": ["USER#matthew#SOURCE#recap_cards"]}},
            ),
            iam.PolicyStatement(
                sid="TelegramSecret",
                actions=["secretsmanager:GetSecretValue"],
                resources=[_secret_arn("life-platform/telegram")],
            ),
            iam.PolicyStatement(
                sid="SES",
                actions=["ses:SendEmail", "ses:SendRawEmail"],
                resources=[SES_IDENTITY, SES_CONFIG_SET_ARN],
            ),
            # #2824: the fail-closed content-filter vocabulary (#2503 — off-repo, S3 channel).
            # `recap_gate.gate()` calls `content_filter_channel.load(require=True)` FIRST and
            # aborts the render if it is unavailable. Without this grant that load raises
            # AccessDenied on every invocation, so the gate would fail closed always and every
            # card would be held — the feature would ship dead, with the safest possible
            # symptom and no error. Caught by tests/test_grant_enumeration_drift.py before a
            # single card was rendered, which is the #2503 / #1196 incident class exactly.
            iam.PolicyStatement(
                sid="ContentFilterVocabulary",
                actions=["s3:GetObject"],
                resources=_s3("config/content_filter.json"),
            ),
            # #6519 (the #5220 class): the recap card's cold start reaches training_charter.load_charter, and this
            # role holds no `config/*` read, so S3 answered the absent private twin with 403 and
            # swallowed-permission-denial flapped daily (20:30Z). Same pair the other charter readers carry.
            _charter_twin_read(),
            _charter_twin_list(),
        ],
    )


def operational_og_image_generator() -> list[iam.PolicyStatement]:
    """OG image generator: reads public_stats.json (+ the published Q&A feed for
    #404 moment permalinks), writes PNG cards + moment shells, invalidates CloudFront.

    The coach-card sweep (`og_coach_cards.sweep_coach_cards`) also reads the board roster
    for each card's name and accent — object-scoped, never `config/*`. Without it every card
    fell back to "AI Coach" + the default accent and `swallowed-permission-denial` fired
    daily (#5434's first live run, 2026-10-27 19:30Z). The portrait bundle under `site/`
    needs no grant (the bucket policy's PublicReadSite)."""
    return [
        iam.PolicyStatement(
            sid="S3Read",
            actions=["s3:GetObject"],
            resources=_s3(
                "generated/public_stats.json",
                "generated/board_answers/answers.json",
                "config/board_of_directors.json",
            ),
        ),
        iam.PolicyStatement(
            sid="S3Write",
            actions=["s3:PutObject"],
            resources=_s3("generated/assets/images/*", "generated/moments/*"),
        ),
        iam.PolicyStatement(
            sid="CloudFrontInvalidation",
            actions=["cloudfront:CreateInvalidation"],
            resources=[CF_DIST_ARN],
        ),
    ]


def operational_site_stats_refresh() -> list[iam.PolicyStatement]:
    """Site stats refresh: invokes ingestion Lambdas, reads DDB, reads+writes public_stats.json."""
    return [
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:Query"],
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="S3Read",
            actions=["s3:GetObject"],
            resources=_s3("site/*", "generated/public_stats.json"),
        ),
        iam.PolicyStatement(
            sid="S3Write",
            actions=["s3:PutObject"],
            resources=_s3("site/*", "generated/public_stats.json"),
        ),
        iam.PolicyStatement(
            sid="InvokeIngestionLambdas",
            actions=["lambda:InvokeFunction"],
            resources=[
                f"arn:aws:lambda:{REGION}:{ACCT}:function:whoop-data-ingestion",
                f"arn:aws:lambda:{REGION}:{ACCT}:function:withings-data-ingestion",
                f"arn:aws:lambda:{REGION}:{ACCT}:function:habitify-data-ingestion",
            ],
        ),
    ]


def _experiment_cycle_read() -> iam.PolicyStatement:
    """#3599/#3513: ssm:GetParameter on experiment-cycle, the single parameter and nothing
    wider. `content.insight_writer` (and the inbound insight parser) now stamp every INSIGHT#
    row through `phase_taxonomy.experiment_stamp_for`, whose post-genesis fallback reads the
    cycle from SSM via `coach_checkin.read_cycle()`. Every handler that bundles the writer
    reaches that channel; `tests/test_grant_enumeration_drift.py` enumerates them from the
    import closure. Without this grant the read AccessDenies inside a fail-soft `except` and
    the row lands with no cycle — a silent provenance defect, never a failed write. Same
    action + resource the coach-nudge role's `SSMRead` carries for its NUDGE# stamp."""
    return iam.PolicyStatement(
        sid="ExperimentCycleRead",
        actions=["ssm:GetParameter"],
        resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
    )


def operational_insight_email_parser() -> list[iam.PolicyStatement]:
    """Insight email parser: reads from SES S3 drop, writes insight records to DDB.

    #1690 (epic #1687): also the email-reply CORRECTION channel — a reply to the weekly
    review-pack email with '#N <correction>' lines lands rows in the corrections ledger
    (coach_corrections, the USER#matthew#SOURCE#coach_corrections partition; already
    covered by the table-level PutItem below). To resolve each #N back to the archived
    generation the pack numbered, it re-reads the D2 archive exactly as the pack does —
    so it needs GetObject on the qa_archive text leg + a scoped ListBucket (mirrors the
    email_ai_review_pack role's QaArchiveRead/QaArchiveList).

    #2821: two additions closing the watch-surface gap — S3Write scoped to the
    handler's own dead-letter-archive/insight-email-parser/ prefix (a failure it
    catches and does not re-raise persists its envelope there, never on the
    shared dlq-consumer's dead-letter-archive/ root) and CloudWatchMetrics so it
    can emit LifePlatform/Email::InsightParseFailure — required in lockstep with
    that emit by tests/test_put_metric_data_grant_lockstep.py (#1196).

    #3113 (DIL-025): + dynamodb:Query. The confirmation reply is now gated on a
    `common.send_ledger` row keyed on the inbound message's S3 key, and
    `send_ledger.already_sent` reads it with a bounded Query. The read fails
    OPEN, so without this grant the guard would silently never fire.
    """
    return _operational_base(
        ddb_actions=["dynamodb:PutItem", "dynamodb:GetItem", "dynamodb:UpdateItem", "dynamodb:Query"],
        # #4546: the SES receipt rule (insight-capture) writes raw/inbound_email/ — the old "inbound-email/*" grant matched
        # nothing, so every reply since 2026-02-27 died on GetObject. Both kept until the old prefix is proven empty.
        # #4584: + config/content_filter.json — each Story Desk answer also lands in the owner-words store, screened by
        # the fail-closed content filter (content.owner_words.screen -> content_filter_channel). Without this read the
        # vocabulary is unloadable and every email entry is HELD (stored, never published) and counted on
        # InsightParseFailure — fail closed, never a silent pass. One object, read-only.
        needs_s3_read=["raw/inbound_email/*", "inbound-email/*", "generated/qa_archive/text/*", "config/content_filter.json"],
        needs_s3_write=["dead-letter-archive/insight-email-parser/*"],
        needs_dlq=True,
        extra_statements=[
            iam.PolicyStatement(
                sid="QaArchiveList",
                actions=["s3:ListBucket"],
                resources=[BUCKET_ARN],
                conditions={"StringLike": {"s3:prefix": ["generated/qa_archive/text/*"]}},
            ),
            _put_metric_data_statement("CloudWatchMetrics", NS_COMPUTE, NS_EMAIL),  # #5545; #5905: no AI (reached, never called)
            _experiment_cycle_read(),  # #3599/#3513: save_insight stamps through experiment_stamp_for
        ],
    )


# ═════════════════════════════════════════════════════════════════════════
# WEB API STACK — 1 Lambda (read-only public site API)
# ═════════════════════════════════════════════════════════════════════════


def operational_email_subscriber() -> list[iam.PolicyStatement]:
    """Email subscriber Lambda (BS-03): DDB read+write (subscribers partition), KMS, SES send."""
    return [
        iam.PolicyStatement(
            sid="SubscriberTokenSecret",  # #3044: HMAC key minting the signed unsubscribe link (common/unsubscribe_token.py).
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/subscriber-token-secret")],
        ),
        iam.PolicyStatement(
            sid="IpHashSalt",  # #3620 (security ROW4): the confirmed-subscriber record's ip_hash and the
            # subscribe rate limiter's dedup key both routed through unsalted sha256(ip). The
            # subscriber-record field is optional (common.client_ip.salted_ip_hash fail-closed
            # omits it, never writes an unsalted digest); the rate limiter fails CLOSED on a
            # missing salt since #6353 (no bucket key means no limit, so the signup is
            # refused with a 503). Without this grant every signup is refused, never an
            # unsalted write.
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/ip-hash-salt")],
        ),
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query"],
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="SES",
            actions=["ses:SendEmail", "sesv2:SendEmail"],
            resources=_ses_reader_resources(),  # #3568: + the site identity — subscribe/confirm is reader mail
        ),
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
    ]
