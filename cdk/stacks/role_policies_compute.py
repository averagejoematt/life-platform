"""role_policies_compute.py — Compute- and intelligence-stack IAM policies (#2604 extraction).

Holds `_compute_base()`, every `compute_*()` and the three `intelligence_*()`
roles. Re-exported by `role_policies.py`.

Why a sibling and not another block in `role_policies.py`: that module sat AT its
recorded ceiling in `tests/test_module_size_guard.py` (3,291 of 3,291 lines), and that
registry is a shrink-only ratchet — the sanctioned way to add policy is a cohesive
module beside it, never a raised number (#1400 set the precedent with
`role_policies_permanence.py`; #2604 generalised it to the whole file).
"""

from aws_cdk import aws_iam as iam

from stacks.role_policies_base import (
    ACCT,
    DLQ_ARN,
    KMS_KEY_ARN,
    NS_AI,
    NS_COMPUTE,
    NS_DYNAMODB,
    NS_INGEST_SHARED,
    NS_PREDICTIONS,
    REGION,
    SES_CONFIG_SET_ARN,
    SES_IDENTITY,
    TABLE_ARN,
    _bedrock_statement,
    _bedrock_telemetry_statement,
    _charter_twin_list,
    _put_metric_data_statement,
    _s3,
)

# ═══════════════════════════════════════════════════════════════════════════
# COMPUTE STACK — 7 Lambdas
# ═══════════════════════════════════════════════════════════════════════════


def _compute_base(
    needs_s3_config: bool = False,
    needs_s3_write: list[str] = None,
    needs_ai: bool = False,
    needs_kms: bool = False,
    needs_ses: bool = False,
    extra_statements: list[iam.PolicyStatement] = None,
    metric_namespaces: tuple = (NS_AI, NS_COMPUTE),
) -> list[iam.PolicyStatement]:
    """Build standard compute role policies.

    #5545: `metric_namespaces` conditions the AICostMetrics grant (only emitted when
    `needs_ai`). The default is what every AI-calling compute handler reaches:
    `bedrock_client` (LifePlatform/AI) and `common.compute_metadata` (LifePlatform/Compute).
    """
    stmts = [
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:BatchGetItem"],
            resources=[TABLE_ARN, f"{TABLE_ARN}/index/*"],
        ),
    ]
    if needs_kms:
        # Phase 2.4: include S3 CMK too — most compute Lambdas read S3 config
        # and some write to S3, all of which now go through the CMK by default.
        stmts.append(
            iam.PolicyStatement(
                sid="KMS",
                actions=["kms:Decrypt", "kms:GenerateDataKey"],
                resources=[KMS_KEY_ARN],
            )
        )
    if needs_s3_config:
        stmts.append(
            iam.PolicyStatement(
                sid="S3ConfigRead",
                actions=["s3:GetObject"],
                resources=_s3("config/*"),
            )
        )
        stmts.append(_charter_twin_list())
    if needs_s3_write:
        stmts.append(
            iam.PolicyStatement(
                sid="S3Write",
                actions=["s3:PutObject"],
                resources=_s3(*needs_s3_write),
            )
        )
    if needs_ai:
        # ADR-062: needs_ai marks AI-calling roles → grant Bedrock (IAM auth). #6351 removed the
        # legacy Anthropic key secret grant that used to ride this flag (then named for it):
        # no handler reads a key, so no role may.
        stmts.append(_bedrock_statement())
        # G1 (PR #142): bedrock_client.invoke() now emits per-feature token +
        # EstimatedCostUSD metrics at the single chokepoint, so EVERY AI-calling
        # role needs PutMetricData. Without it the emit fails AccessDenied (fail-
        # open → log spam) and the cost telemetry is silently dropped for that
        # feature — observed on ai-expert-analyzer. PutMetricData only accepts "*".
        stmts.append(_put_metric_data_statement("AICostMetrics", *metric_namespaces))
    if needs_ses:
        stmts.append(
            iam.PolicyStatement(
                sid="SES",
                actions=["ses:SendEmail", "sesv2:SendEmail"],
                resources=[SES_IDENTITY, SES_CONFIG_SET_ARN],
            )
        )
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


def compute_anomaly_detector() -> list[iam.PolicyStatement]:
    """Anomaly detector reads DDB + S3 config, sends SES alerts, calls Bedrock.

    #6591: + ssm:GetParameter on experiment-cycle (the single parameter) — the anomalies row is
    stamped at write time through experiment_stamp_for (#3599); without the grant its SSM
    fallback AccessDenies inside a fail-soft except and the row lands with no cycle."""
    return _compute_base(
        needs_kms=True,  # reads CMK-encrypted DDB table
        needs_s3_config=True,
        needs_ai=True,
        needs_ses=True,
        extra_statements=[
            # #6591: write_anomaly_record now stamps via phase_taxonomy.experiment_stamp_for, whose
            # post-genesis fallback (registry unavailable) reads the cycle via coach_checkin.read_cycle().
            iam.PolicyStatement(
                sid="ExperimentCycleRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
            ),
        ],
    )


def compute_character_sheet() -> list[iam.PolicyStatement]:
    """Character sheet: DDB read+write, KMS, S3 config read, Bedrock, S3 site/ write.
    site/character_stats.json written via site_writer.py for averagejoematt.com.
    """
    return _compute_base(
        needs_kms=True,
        needs_s3_config=True,
        needs_ai=True,
        needs_s3_write=["site/*", "generated/*"],
        metric_namespaces=(NS_AI, NS_COMPUTE, NS_DYNAMODB),  # #5545: + common.item_size_guard
    )


def compute_daily_metrics() -> list[iam.PolicyStatement]:
    """Daily metrics: DDB read+write, KMS.

    #1858: + ssm:GetParameter on experiment-cycle — phase_taxonomy.experiment_stamp()
    (ADR-077 write-time provenance on this Lambda's EXPERIMENT_SCOPED writes) calls
    coach_checkin.read_cycle(), which was un-granted here and fail-softing to no
    cycle stamp (AccessDeniedException, caught and logged, never blocking the write).
    """
    return _compute_base(
        needs_kms=True,
        extra_statements=[
            iam.PolicyStatement(
                sid="ExperimentCycleRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
            ),
            # #5906: store_computed_metrics -> common.compute_metadata.tag_record emits
            # LifePlatform/Compute RecordWritten on every write; with no grant it was AccessDenied
            # (swallowed) on all 98 runs in 14 days. LifePlatform/DynamoDB is owed by the import
            # closure (ingestion_validator -> item_size_guard), which rule 3 of
            # tests/test_putmetricdata_namespace_condition_5545.py holds every role to.
            _put_metric_data_statement("SharedModuleMetrics", NS_COMPUTE, NS_DYNAMODB),
        ],
    )


def compute_scenario_explorer() -> list[iam.PolicyStatement]:
    """#550 scenario explorer: DDB read (9 source partitions via the hypothesis
    engine's gather) + write (SOURCE#scenarios), KMS. Pure Python — no AI."""
    # #5906: tag_record (common.compute_metadata) emits LifePlatform/Compute RecordWritten on every write.
    return _compute_base(needs_kms=True, extra_statements=[_put_metric_data_statement("SharedModuleMetrics", NS_COMPUTE)])


def compute_forecast_engine() -> list[iam.PolicyStatement]:
    """#541 forecast engine: DDB read (whoop/withings history + own partition) + write
    (SOURCE#forecast rows + CROSS_PHASE calibration resolutions), KMS. Pure Python — no AI."""
    # #5906: tag_record (common.compute_metadata) emits LifePlatform/Compute RecordWritten on every write.
    return _compute_base(needs_kms=True, extra_statements=[_put_metric_data_statement("SharedModuleMetrics", NS_COMPUTE)])


def compute_episode_detect() -> list[iam.PolicyStatement]:
    """BENCH-1: episode-detect — DDB read (withings/strava/hevy full history) + write
    (weight_episodes / training_reference computed sources), KMS. No AI, no S3."""
    return _compute_base(needs_kms=True)


def compute_coach_daily_reflection() -> list[iam.PolicyStatement]:
    """CC-08 daily reflection batch: reads COACH#/OUTPUT# + S3 voice specs, uses
    Bedrock (Haiku) for ≤120-word reflections, writes generated/coach_daily.json.
    Budget-tier SSM read is granted to every CDK role by create_platform_lambda.

    #4583: + ssm:GetParameter on experiment-cycle. The daily moves row (COACH#eli_marsh /
    MOVES#) and the Dispute Docket bet it may open (ENSEMBLE#docket) are both stamped by
    phase_taxonomy.experiment_stamp_for -> coach_checkin.read_cycle() — the grant
    compute_coach_memoir carries for the same reason. Without it the stamp fail-softs to an
    unstamped row. The docket's reads/writes (GetItem, Query, PutItem) are already in the
    base DynamoDB statement."""
    return _compute_base(
        needs_kms=True,
        needs_ai=True,
        needs_s3_config=True,
        needs_s3_write=["generated/coach_daily.json"],
        extra_statements=[
            iam.PolicyStatement(
                sid="ExperimentCycleRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
            ),
        ],
        metric_namespaces=(NS_AI, NS_COMPUTE, NS_PREDICTIONS),  # #5545: + dispute_docket -> coach_prediction_evaluator
    )


def compute_coach_memoir() -> list[iam.PolicyStatement]:
    """#553 quarterly coach memoir batch: reads COACH#/LEARNING#, PREDICTION#,
    STANCE# + S3 voice specs, writes MEMOIR# sentinel/records back to the same
    COACH# partition (needs PutItem, already granted by _compute_base's
    DynamoDB statement), uses Bedrock (Sonnet, narrative tier) for the
    first-person retrospective, writes generated/coach_memoirs.json.
    Budget-tier SSM read is granted to every CDK role by create_platform_lambda.
    #1441: + generated/qa_archive/text/* — the generation-time AI-surface archive (text leg only).

    #2824: + ssm:GetParameter on experiment-cycle. The MEMOIR# write-back runs
    phase_taxonomy.experiment_stamp() -> coach_checkin.read_cycle() (the same ADR-077
    write-time provenance #1858 granted compute_daily_metrics); the helper baseline covers
    budget-tier only, so the cycle read fail-softed to an unstamped quarterly memoir."""
    return _compute_base(
        needs_kms=True,
        needs_ai=True,
        needs_s3_config=True,
        needs_s3_write=["generated/coach_memoirs.json", "generated/qa_archive/text/*"],
        extra_statements=[
            iam.PolicyStatement(
                sid="ExperimentCycleRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
            ),
        ],
    )


def compute_daily_insight() -> list[iam.PolicyStatement]:
    """Daily insight compute (IC-2): reads DDB metrics, writes insight records, calls Bedrock for Haiku."""
    return _compute_base(
        needs_kms=True,  # writes to platform_memory + insights DDB partitions
        needs_ai=True,
        needs_s3_config=True,
        metric_namespaces=(NS_AI, NS_COMPUTE, NS_DYNAMODB),  # #5545: + common.item_size_guard
    )


# ── Intelligence Lambdas (ADR-081) ──────────────────────────────────────
# ai-expert-analyzer / field-notes-generate / journal-analyzer were CLI-created
# orphans adopted into CDK on 2026-06-08. They previously shared the
# daily-insight role, so these grants are deliberately identical to
# compute_daily_insight() — a provably-safe role swap (the workload runs on
# this exact grant-set today) while giving each function its own dedicated,
# least-privilege role per the one-role-per-Lambda convention.


def intelligence_ai_expert() -> list[iam.PolicyStatement]:
    """Observatory AI expert analyzer (weekly): reads DDB, calls Bedrock for the narrative, writes analysis to DDB.

    #3900: + ssm:GetParameter on experiment-cycle — intelligence_common.write_coach_thread
    now stamps its bare-USER#matthew/SOURCE#coach_thread# rows via experiment_stamp_for(),
    which reads the cycle (fail-soft, but an un-granted read is a stamp with no cycle)."""
    return _compute_base(
        needs_kms=True,  # writes observatory/insight records to DDB
        needs_ai=True,
        needs_s3_config=True,
        extra_statements=[
            iam.PolicyStatement(
                sid="ExperimentCycleRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
            ),
        ],
    )


def intelligence_field_notes() -> list[iam.PolicyStatement]:
    """Field-notes generator (weekly): reads DDB, calls Bedrock, writes field-note records to DDB.
    #1441: + generated/qa_archive/text/* — the generation-time AI-surface archive (text leg only)."""
    return _compute_base(
        needs_kms=True,
        needs_ai=True,
        needs_s3_config=True,
        needs_s3_write=["generated/qa_archive/text/*"],
    )


def intelligence_journal_analyzer() -> list[iam.PolicyStatement]:
    """Journal analyzer (nightly): reads journal entries from DDB, calls Bedrock, writes sentiment/insights to DDB."""
    return _compute_base(
        needs_kms=True,
        needs_ai=True,
        needs_s3_config=True,
        metric_namespaces=(NS_AI, NS_COMPUTE, *NS_INGEST_SHARED),  # #5545: imports the ingestion framework (item_size_guard + auth_breaker)
    )


def compute_adaptive_mode() -> list[iam.PolicyStatement]:
    """Adaptive mode compute: reads DDB + S3 config, calls Bedrock for mode inference."""
    return _compute_base(
        needs_kms=True,  # writes adaptive_mode record to DDB
        needs_ai=True,
        needs_s3_config=True,
        metric_namespaces=(NS_AI, NS_COMPUTE, NS_DYNAMODB),  # #5545: + common.item_size_guard
    )


def compute_hypothesis_engine() -> list[iam.PolicyStatement]:
    """Hypothesis engine: reads DDB, calls Bedrock for Opus hypothesis generation, writes results to DDB."""
    return _compute_base(
        needs_kms=True,  # writes hypothesis records to DDB
        needs_ai=True,
        needs_s3_config=True,
    )


def compute_state_of_matthew() -> list[iam.PolicyStatement]:
    """#552 State of Matthew weekly brief: reads forecast/hypotheses/coach/calibration
    DDB partitions, calls Bedrock for one weekly Haiku narration call, writes the
    combined brief back to DDB.
    #1441: + generated/qa_archive/text/* — the generation-time AI-surface archive (text leg only)."""
    return _compute_base(
        needs_kms=True,  # writes state_of_matthew records to DDB
        needs_ai=True,
        needs_s3_config=True,
        needs_s3_write=["generated/qa_archive/text/*"],
    )


def compute_coach_vision() -> list[iam.PolicyStatement]:
    """#3759 (epic #3743): the Monday coach-vision Lambda — the ONE compute role that may read
    the progress photos, and only to show them to the model.

    Deliberately NOT `_compute_base()`: that helper grants table-wide PutItem/UpdateItem, and
    this function writes exactly one owner-only partition. Each statement is the minimum
    that makes the run complete:

      * **DDB read** — the photo index (`USER#matthew#SOURCE#progress_photos`), the `dexa`
        and `measurements` anchors, and its own partition (the idempotence read).
      * **DDB write, LeadingKeys `USER#matthew#SOURCE#coach_vision`** — the observation row
        and nothing else on the table. It can never write a photo index row, a nutrition
        row, or anything a reader surface serves.
      * **S3 GetObject on the photo prefix** — by the keys the index rows carry. No
        ListBucket (the index is the enumeration), no Put, no Delete. The viewer (#3760)
        holds the same read for presigning; `telegram-worker` holds the matching PutObject;
        no site-API role names `raw/` at all (#3757).
      * **Bedrock + the telemetry companion** (#3563) and the budget-tier SSM read — the
        ADR-062 chokepoint and the ADR-125 gate in front of it.
    """
    return [
        iam.PolicyStatement(
            sid="DynamoDBRead",
            actions=["dynamodb:GetItem", "dynamodb:Query"],
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            sid="DynamoDBCoachVisionWrite",
            actions=["dynamodb:PutItem"],
            resources=[TABLE_ARN],
            conditions={
                "ForAllValues:StringEquals": {
                    "dynamodb:LeadingKeys": ["USER#matthew#SOURCE#coach_vision"],
                },
            },
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="S3ProgressPhotoRead",
            actions=["s3:GetObject"],
            resources=_s3("raw/matthew/progress_photos/*"),
        ),
        _bedrock_statement(),
        _bedrock_telemetry_statement(),
        _put_metric_data_statement("SharedModuleMetrics", NS_COMPUTE),  # #5545: common.compute_metadata
        iam.PolicyStatement(
            sid="BudgetTierRead",
            actions=["ssm:GetParameter"],
            resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier"],
        ),
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
    ]


def compute_recommendation_writer() -> list[iam.PolicyStatement]:
    """#6158 Morning Brief pilot — `coach-recommendation-writer`, the dedicated function that writes the brief's
    recommendations into the canonical record. It is NOT the only principal that can write that partition: other
    roles keep older table-wide grants, a separate remediation (#6237). (Owner feedback 2026-11-22 on #6232: "a small
    dedicated internal writer with narrowly scoped IAM permissions … the permission actually restricts the DynamoDB
    keys the function can write".)
    OWNER-REQUIRED; presented for review, not yet acknowledged.

    Deliberately NOT `_compute_base()` (table-wide PutItem/UpdateItem). Each statement is the minimum:

      * **PutItem ONLY, LeadingKeys `USER#matthew#SOURCE#coach_recommendations`** — an offered head, an exposure,
        his button answer. No UpdateItem, DeleteItem or BatchWriteItem anywhere: nothing it holds can modify or
        remove a row. IAM cannot require a condition expression on PutItem; the no-overwrite guarantee is the
        module's create-only put (`attribute_not_exists(sk)`), held by an AST test, for every row the brief's
        pilot writes. Other roles' older table-wide grants are outside that guarantee (#6237).
      * **GetItem/Query, LeadingKeys = the record partition and the brief's trial partition** — the idempotence
        reads, the stamped token that binds an offer to its send, and the spent tokens it carries.
      * **KMS** — the table's customer-managed key (reads and writes need it).
      * Logs come from the helper's basic-execution policy. No S3, no secrets, no Bedrock, no metrics, no DLQ
        (it is invoked synchronously by the daily brief and by nothing else).
    """
    rec_pk = "USER#matthew#SOURCE#coach_recommendations"
    return [
        iam.PolicyStatement(
            sid="RecommendationRecordCreateOnly",
            actions=["dynamodb:PutItem"],
            resources=[TABLE_ARN],
            conditions={"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": [rec_pk]}},
        ),
        iam.PolicyStatement(
            sid="RecordAndTrialRead",
            actions=["dynamodb:GetItem", "dynamodb:Query"],
            resources=[TABLE_ARN],
            conditions={"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": [rec_pk, "USER#matthew#SOURCE#brief_trial"]}},
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
    ]


# ingestion_google_calendar() removed v3.7.46 — ADR-030 (integration retired)


def compute_challenge_generator() -> list[iam.PolicyStatement]:
    """Challenge generator: reads journal/character/habits from DDB, calls Bedrock for Sonnet, writes challenges to DDB.

    #6591: + ssm:GetParameter on experiment-cycle — store_challenge stamps via experiment_stamp_for (#3599)."""
    return _compute_base(
        needs_kms=True,
        needs_ai=True,
        needs_s3_config=True,
        extra_statements=[
            # #6591: store_challenge now stamps via phase_taxonomy.experiment_stamp_for, whose
            # post-genesis fallback (registry unavailable) reads the cycle via coach_checkin.read_cycle().
            iam.PolicyStatement(
                sid="ExperimentCycleRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
            ),
        ],
    )


def compute_weekly_correlations() -> list[iam.PolicyStatement]:
    """Weekly correlation compute (R8-LT9): reads 8 source partitions, writes SOURCE#weekly_correlations."""
    # #5906: tag_record (common.compute_metadata) emits LifePlatform/Compute RecordWritten on every write.
    return _compute_base(needs_kms=True, extra_statements=[_put_metric_data_statement("SharedModuleMetrics", NS_COMPUTE)])


def compute_dashboard_refresh() -> list[iam.PolicyStatement]:
    """Dashboard refresh: reads DDB + its own dashboard/buddy JSON, writes them back."""
    policies = _compute_base(
        needs_kms=True,  # reads CMK-encrypted DDB table
        needs_s3_config=True,
        needs_s3_write=["dashboard/*", "buddy/*"],
    )
    # 2026-05-29: it reads back the existing dashboard/buddy data.json to PATCH them,
    # but the role only had PutObject on those prefixes (+ GetObject on config/*) — so
    # every read_existing_json() AccessDenied'd, swallowed as "No existing data.json —
    # skipping". The 4x/day live-stats refresh silently never ran, leaving data.json
    # stale between the daily primary write → recurring QA "stale dashboard" failures.
    policies.append(
        iam.PolicyStatement(
            sid="S3DashboardRead",
            actions=["s3:GetObject"],
            resources=_s3("dashboard/*", "buddy/*"),
        )
    )
    return policies


def compute_acwr() -> list[iam.PolicyStatement]:
    """ACWR compute (BS-09): reads Whoop strain from DDB, writes acwr fields to computed_metrics."""
    return _compute_base(needs_kms=True)


def compute_personal_baselines() -> list[iam.PolicyStatement]:
    """Personal baselines compute (#543): reads ~365d of computed_metrics from DDB, writes
    one SOURCE#personal_baselines snapshot. Deterministic, no LLM — DDB read/write only."""
    return _compute_base(needs_kms=True)


def compute_failure_pattern() -> list[iam.PolicyStatement]:
    """Failure pattern compute (IC-4): reads DDB metrics, calls Bedrock for pattern analysis, writes to DDB."""
    return _compute_base(
        needs_kms=True,  # writes failure_pattern records to platform_memory DDB partition
        needs_ai=True,
        needs_s3_config=True,
    )


def compute_coach_computation() -> list[iam.PolicyStatement]:
    """Coach computation engine: reads all source partitions + COACH# predictions, writes COACH#computation results to DDB, reads S3 config.

    Shared with coach-observatory-renderer (read-only DDB + S3 — see compute_stack.py).

    #1858: + ssm:GetParameter on experiment-cycle — phase_taxonomy.experiment_stamp()
    (ADR-077 write-time provenance on this Lambda's COACH# writes) calls
    coach_checkin.read_cycle(), which was un-granted here and fail-softing to no
    cycle stamp (AccessDeniedException, caught and logged, never blocking the write).
    """
    return _compute_base(
        needs_kms=True,
        needs_s3_config=True,
        extra_statements=[
            iam.PolicyStatement(
                sid="ExperimentCycleRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
            ),
        ],
    )


def compute_voice_fidelity_harness() -> list[iam.PolicyStatement]:
    """Voice-fidelity harness (#545): reads COACH#{id} OUTPUT# samples + the persona
    registry (S3 config), runs a Haiku judge panel, writes VOICEFIDELITY# judgments
    + the scoreboard back to DDB. needs_ai=True also covers Bedrock invoke +
    the AI cost-metrics PutMetricData grant."""
    return _compute_base(needs_kms=True, needs_ai=True, needs_s3_config=True)


def compute_coach_prediction_evaluator() -> list[iam.PolicyStatement]:
    """Coach prediction evaluator: same DDB/S3 footprint as compute_coach_computation
    (deterministic, no LLM), PLUS #534's two narrow additions for the event-driven
    mid-week stance refresh this Lambda now also detects and fires:
      - ssm:GetParameter on budget-tier — so budget_guard.allow() actually reads the
        live tier instead of silently fail-opening (the tier=0 default) the way
        inter_coach_dialogue_lambda's un-granted budget_guard call does today.
      - lambda:InvokeFunction scoped to coach-history-summarizer ONLY — the async
        fire-and-forget invoke that starts the mid-week STANCE# refresh.
    Kept as its own dedicated function (not folded into compute_coach_computation,
    which coach-observatory-renderer and the computation engine also use) so those
    two Lambdas don't inherit permissions they don't need.

    #1196: added cloudwatch:PutMetricData. emit_grading_liveness() emits the #727
    scientific-liveness gauge (DaysSinceLastDecided / DecidedCount / GradableCount
    in the LifePlatform/Predictions namespace) EVERY run so the monitoring_stack
    GradingStalled alarm has daily data. Pre-fix every emit failed AccessDenied
    (non-fatal — caught as WARNING at coach_prediction_evaluator.py:1471), the
    gauge never landed a single datapoint, and grading-stalled sat in ALARM on
    missing-data-breaching and could never clear. Mirrors the identical grant
    compute_coach_state_updater already carries. PutMetricData only accepts "*".

    #1858: + ssm:GetParameter on experiment-cycle — phase_taxonomy.experiment_stamp()
    and dispute_docket.resolve_due() (the mid-week docket resolution this Lambda
    fires) both call coach_checkin.read_cycle(), which was un-granted here and
    fail-softing to no cycle stamp (AccessDeniedException, caught and logged,
    never blocking the write).

    #4216: + dynamodb:DeleteItem scoped by LeadingKeys to ENSEMBLE#docket ONLY.
    dispute_docket._finalize retires the OPEN# row after writing RESOLVED#; the role
    never carried DeleteItem, so every daily run from 2026-08-17 wrote the derived
    LEARNING#/PREDICTION#/RESOLVED# rows and then failed on the delete
    (CloudWatch: "not authorized to perform: dynamodb:DeleteItem", every run through
    09-11) — the OPEN# row survived and was re-graded the next day: 20 identical
    learnings per side. test_role_family_write_scope scans only the HANDLER file, so
    an imported module's delete_item was invisible to it. The code side is now
    idempotent without this grant (a resolution marker on the OPEN# row); the grant is
    what lets the row actually leave /api/coach_docket. Partition-scoped like the MCP
    role's meal-prune delete — this role can never delete raw health data.
    """
    return _compute_base(
        needs_kms=True,
        needs_s3_config=True,
        extra_statements=[
            iam.PolicyStatement(
                sid="DocketRetireOpenRow",
                actions=["dynamodb:DeleteItem"],
                resources=[TABLE_ARN],
                conditions={
                    "ForAllValues:StringEquals": {
                        "dynamodb:LeadingKeys": ["ENSEMBLE#docket"],
                    },
                },
            ),
            iam.PolicyStatement(
                sid="BudgetTierRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier"],
            ),
            iam.PolicyStatement(
                sid="ExperimentCycleRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
            ),
            iam.PolicyStatement(
                sid="InvokeStanceRefresh",
                actions=["lambda:InvokeFunction"],
                resources=[f"arn:aws:lambda:{REGION}:{ACCT}:function:coach-history-summarizer"],
            ),
            # #5545: no needs_ai here, so this is the role's ONLY metric grant. #5905: NOT LifePlatform/AI —
            # the role holds no Bedrock grant and no code path from the handler calls an AI emitter (reached only).
            _put_metric_data_statement("CloudWatchMetrics", NS_COMPUTE, NS_PREDICTIONS),
        ],
    )


def compute_coach_orchestrator() -> list[iam.PolicyStatement]:
    """Coach narrative orchestrator: reads COACH#/ENSEMBLE#/NARRATIVE# partitions from DDB, reads S3 voice specs, calls Bedrock for Haiku LLM, writes briefs to DDB.

    Shared with coach-ensemble-digest and coach-history-summarizer (same permissions — see compute_stack.py).

    #1858: + ssm:GetParameter on experiment-cycle — phase_taxonomy.experiment_stamp()
    (coach-history-summarizer's writer, ADR-077) and dispute_docket.open_from_disagreements()
    (coach-ensemble-digest's docket-open path) both call coach_checkin.read_cycle(),
    which was un-granted here and fail-softing to no cycle stamp (AccessDeniedException,
    caught and logged, never blocking the write).
    """
    return _compute_base(
        needs_kms=True,
        needs_ai=True,
        needs_s3_config=True,
        extra_statements=[
            iam.PolicyStatement(
                sid="ExperimentCycleRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
            ),
            # #6156: the forecast rule (coach.public_forecast, on coach-history-summarizer's Monday public_brief run)
            # reads its runtime kill switch. Read-only, one parameter; absent or unreadable = off (fail closed).
            iam.PolicyStatement(
                sid="PublicForecastSwitchRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/public-forecast"],
            ),
            # #6408: the structured prediction round (coach.structured_round, on coach-history-summarizer's Monday
            # structured_round run) reads its runtime switch. Read-only, one parameter; absent or unreadable = off.
            iam.PolicyStatement(
                sid="StructuredPredictionsSwitchRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/structured-predictions"],
            ),
        ],
        # #5545: coach-ensemble-digest (shares this role) reaches dispute_docket -> coach_prediction_evaluator.
        metric_namespaces=(NS_AI, NS_COMPUTE, NS_PREDICTIONS),
    )


def compute_coach_state_updater() -> list[iam.PolicyStatement]:
    """Coach state updater: reads S3 voice specs, calls Bedrock for Haiku extraction, writes COACH# state records to DDB.

    Reentry sweep (2026-05-03 v6.8.10): added cloudwatch:PutMetricData. Lambda emits
    AnthropicInputTokens / AnthropicOutputTokens per coach for cost tracking. Pre-fix
    every emit failed with AccessDenied (non-fatal — caught as WARNING) which made
    downstream alarms (ai-tokens-daily-brief-runaway) inaccurate.

    Shared with coach-quality-gate (same permissions — see compute_stack.py).

    #1858: + ssm:GetParameter on experiment-cycle — phase_taxonomy.experiment_stamp()
    (ADR-077 write-time provenance on this Lambda's COACH# state writes) calls
    coach_checkin.read_cycle(), which was un-granted here and fail-softing to no
    cycle stamp (AccessDeniedException, caught and logged, never blocking the write).
    """
    return _compute_base(
        needs_kms=True,
        needs_ai=True,
        needs_s3_config=True,
        extra_statements=[
            _put_metric_data_statement("CloudWatchMetrics", NS_PREDICTIONS),  # #5545: AI/Compute ride AICostMetrics
            iam.PolicyStatement(
                sid="ExperimentCycleRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
            ),
        ],
    )


# ═════════════════════════════════════════════════════════════════════════
# BS-SL2 — Circadian Compliance  (BS-08 Sleep Reconciler RETIRED #487/ADR-113)
# ═════════════════════════════════════════════════════════════════════════


def compute_circadian_compliance() -> list[iam.PolicyStatement]:
    """BS-SL2: Circadian Compliance Score — reads journal/MacroFactor/Whoop/Strava, writes circadian."""
    return [
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem"],
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
        # #5906: store_circadian_score -> tag_record emits LifePlatform/Compute RecordWritten.
        _put_metric_data_statement("SharedModuleMetrics", NS_COMPUTE),
    ]
