"""
ComputeStack — pre-computation Lambdas + EventBridge schedules.

v2.0 (v3.4.0): CDK-managed IAM roles replace existing_role_arn references.
  All 7 Lambdas now have dedicated CDK-owned roles with least-privilege policies.
  DLQ managed normally for all Lambdas (no more shared-role SQS workaround).

Schedules: every one is a row in config/schedules.json (#4284) — the stack carries no cron literal.

V2 P2.9 (2026-05-17): docstring corrected to match actual ADR-052 reordering
(was 17:35-17:50, now 16:30-16:45 to run BEFORE daily-brief at 17:00).
"""

from aws_cdk import (
    Duration,
    Stack,
    aws_cloudwatch as cloudwatch,
    aws_cloudwatch_actions as cw_actions,
    aws_dynamodb as dynamodb,
    aws_s3 as s3,
    aws_sns as sns,
    aws_sqs as sqs,
)
from constructs import Construct

from stacks import role_policies as rp
from stacks.constants import ACCT, AI_MODEL_HAIKU, REGION, S3_BUCKET, TABLE_NAME  # CONF-01, CONF-04
from stacks.lambda_helpers import add_table_schedule, create_platform_lambda, table_schedule

INGESTION_DLQ_ARN = f"arn:aws:sqs:{REGION}:{ACCT}:life-platform-ingestion-dlq"
LIFE_PLATFORM_TABLE = TABLE_NAME
LIFE_PLATFORM_BUCKET = S3_BUCKET
ALERTS_TOPIC_ARN = f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts"
DIGEST_TOPIC_ARN = f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts-digest"


class ComputeStack(Stack):

    def __init__(self, scope: Construct, construct_id: str, table, bucket, dlq, alerts_topic, digest_topic=None, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        local_dlq = sqs.Queue.from_queue_arn(self, "IngestionDLQ", INGESTION_DLQ_ARN)
        local_table = dynamodb.Table.from_table_name(self, "LifePlatformTable", LIFE_PLATFORM_TABLE)
        local_bucket = s3.Bucket.from_bucket_name(self, "LifePlatformBucket", LIFE_PLATFORM_BUCKET)
        local_alerts_topic = sns.Topic.from_topic_arn(self, "AlertsTopic", ALERTS_TOPIC_ARN)
        local_digest_topic = sns.Topic.from_topic_arn(self, "DigestTopic", DIGEST_TOPIC_ARN)
        # #781 (2026-07-06): the shared utils layer is retired — every function's
        # code asset is the staged full-tree bundle (deploy/build_bundle.py), so
        # shared modules ship inside the bundle itself.

        # COST-01 (#790, ADR-116 executed 2026-07-07): the ~32 per-Lambda
        # `ingestion-error-*` first-error alarms on compute Lambdas are RETIRED
        # (error_alarm=False). Every compute Lambda already routes terminal async
        # failures to the shared `life-platform-ingestion-dlq` (dlq=local_dlq below,
        # verified in synth: 32/32 have a DeadLetterConfig + per-role sqs:SendMessage),
        # which is alarmed by `life-platform-ingestion-dlq-messages` (monitoring) +
        # `life-platform-dlq-depth-warning` (operational) and covered by the DLQ
        # digest. That per-N → digest consolidation preserves the terminal-failure
        # signal while shrinking the fixed CloudWatch floor (~$3.20/mo, 32 × $0.10).
        # The only failure mode it drops is a single transient throw that self-heals
        # on retry — explicitly the noise class this change targets. See ADR-116 §5.
        shared = dict(
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
            error_alarm=False,
        )

        # ══════════════════════════════════════════════════════════════
        # Intelligence Lambdas (ADR-081) — adopted into CDK 2026-06-08.
        # ai-expert-analyzer, field-notes-generate + journal-analyzer were
        # CLI-created orphans (no IaC, no shared layer, no DLQ, no error alarm,
        # shared the daily-insight role). `cdk import` adopts the physical
        # functions; the first deploy converges them to the platform standard:
        # dedicated least-priv role, shared layer, DLQ, X-Ray, 30-day logs +
        # a digest error alarm — identical to their compute siblings.
        # ══════════════════════════════════════════════════════════════
        create_platform_lambda(
            self,
            "AIExpertAnalyzer",
            function_name="ai-expert-analyzer",
            handler="intelligence.ai_expert_analyzer_lambda.lambda_handler",
            source_file="lambdas/intelligence/ai_expert_analyzer_lambda.py",
            # #3366: 6:00 AM PT MONDAYS — THIS RULE is what enforces the weekly cadence.
            # The old daily rule's comment claimed "weekly cadence is enforced in-handler";
            # that gate never existed (the handler runs every expert on every fire), so a
            # weekly product regenerated daily at ~7x the designed inference cost. No
            # second daily arc_only rule: the arc's substantive input (field_notes WEEK#,
            # written Sundays 18:00 UTC) changes weekly, so Monday 14:00 UTC reads each
            # new week note at the same first opportunity the daily rule did, and no
            # serving surface renders the arc with a sub-weekly freshness expectation
            # (record TTLs are 8-10 days; the weekly surfaces use weeklyAsOf, 8d).
            # 2026-06-17: 120s → 600s. The handler analyzes ~8 experts sequentially,
            # each a multi-second Bedrock call; 120s timed out mid-run (~15 errors/day),
            # so the async EventBridge events exhausted retries into the ingestion DLQ
            # (drove the dlq-messages + ingestion-error + dlq-depth alarms). Peers
            # (daily-brief, coaches) run at 900s; 600s gives ample headroom (mem fine
            # at 115/256MB — it needed TIME, not memory).
            timeout_seconds=600,
            memory_mb=256,
            environment={"AI_SECRET_NAME": "life-platform/ai-keys"},
            custom_policies=rp.intelligence_ai_expert(),
            **shared,
        )

        create_platform_lambda(
            self,
            "FieldNotesGenerate",
            function_name="field-notes-generate",
            handler="intelligence.field_notes_lambda.lambda_handler",
            source_file="lambdas/intelligence/field_notes_lambda.py",
            # schedule: config/schedules.json (#4284) — 11:00 AM PT Sundays
            timeout_seconds=120,
            memory_mb=256,
            custom_policies=rp.intelligence_field_notes(),
            **shared,
        )

        # #5128: the field-notes dead-man. The W42 edition (2026-10-18T18:00:28Z) was HELD by the
        # grounding gate and nothing reported it: a hold writes no WEEK# row and the function still
        # "succeeded", so Errors and Invocations alarms stayed green. field_notes_lambda.emit_outcome()
        # emits FieldNotesOutcome = 1 (edition exists) / 0 (held or crashed) as EMF on every run.
        # Sum < 1 over seven daily buckets, missing = BREACHING (a dead cron emits nothing; seven
        # daily periods is the CloudWatch ceiling, #3685). Digest (ADR-050): a missed edition is a
        # missing weekly note, never a wrong one.
        field_notes_missing = cloudwatch.Alarm(
            self,
            "FieldNotesMissing",
            alarm_name="field-notes-missing",
            alarm_description=(
                "#5128: no field-notes edition written in 7 days — the Sunday 18:00Z run was held by the grounding gate "
                "(see the field_notes_held WEEK# marker: reason, detail), crashed, or never ran. Re-invoke with "
                '{"manual_week": "YYYY-Www"} once the cause is understood.'
            ),
            metric=cloudwatch.Metric(
                namespace="LifePlatform/FieldNotes",
                metric_name="FieldNotesOutcome",
                dimensions_map={"Job": "field_notes_generate"},
                period=Duration.seconds(86400),
                statistic="Sum",
            ),
            evaluation_periods=7,
            datapoints_to_alarm=7,
            threshold=1,
            comparison_operator=cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.BREACHING,
        )
        field_notes_missing.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        create_platform_lambda(
            self,
            "JournalAnalyzer",
            function_name="journal-analyzer",
            handler="intelligence.journal_analyzer_lambda.lambda_handler",
            source_file="lambdas/intelligence/journal_analyzer_lambda.py",
            # schedule: config/schedules.json (#4284) — 3:00 AM PT daily (nightly journal sweep)
            timeout_seconds=180,
            memory_mb=256,
            custom_policies=rp.intelligence_journal_analyzer(),
            **shared,
        )

        # CC-08: per-coach daily reflection batch. Runs at noon PT — AFTER the
        # daily brief (17:00 UTC) has written today's COACH#/OUTPUT# records.
        # Haiku, budget-tier>=2 self-skip, ER-03-gated, writes generated/coach_daily.json.
        # #4583: + the board's daily moves first (one Haiku cast + up to six Sonnet line
        # calls) — 300 s covers that on top of the reflection loop's measured ~50 s.
        create_platform_lambda(
            self,
            "CoachDailyReflection",
            function_name="coach-daily-reflection",
            handler="compute.coach_daily_reflection_lambda.lambda_handler",
            source_file="lambdas/compute/coach_daily_reflection_lambda.py",
            # schedule: config/schedules.json (#4284) — 19:00 UTC = 12:00 PM PT, after the daily brief
            timeout_seconds=300,
            memory_mb=256,
            custom_policies=rp.compute_coach_daily_reflection(),
            **shared,
        )

        # #553: quarterly in-voice coach memoirs. Runs on the 1st of each
        # calendar quarter (Jan/Apr/Jul/Oct) at 15:00 UTC — well after the
        # daily brief and the prior day's coach-prediction-evaluator have
        # written the quarter's final LEARNING#/STANCE# records.
        # Sonnet (narrative tier), budget-tier-1 self-pause via
        # budget_guard.allow("coach_narrative"), regen-once-per-quarter via a
        # MEMOIR#{quarter} DDB sentinel, writes generated/coach_memoirs.json.
        create_platform_lambda(
            self,
            "CoachMemoir",
            function_name="coach-memoir",
            handler="compute.coach_memoir_lambda.lambda_handler",
            source_file="lambdas/compute/coach_memoir_lambda.py",
            timeout_seconds=300,
            memory_mb=256,
            custom_policies=rp.compute_coach_memoir(),
            **shared,
        )

        create_platform_lambda(
            self,
            "AnomalyDetector",
            function_name="anomaly-detector",
            handler="emails.anomaly_detector_lambda.lambda_handler",
            source_file="lambdas/emails/anomaly_detector_lambda.py",
            timeout_seconds=90,
            memory_mb=256,
            custom_policies=rp.compute_anomaly_detector(),
            **shared,
        )

        create_platform_lambda(
            self,
            "CharacterSheetCompute",
            function_name="character-sheet-compute",
            handler="compute.character_sheet_lambda.lambda_handler",
            source_file="lambdas/compute/character_sheet_lambda.py",
            # schedule: config/schedules.json (#4284) — Phase 3.1 (2026-05-16): 17:35→16:30 (9:30 AM PT) so character_sheet completes BEFORE daily-brief at 17:00 UTC. Was reading yesterday's sheet.
            # 2026-11-06 (owner rulings): 09:30→09:50 PT, AFTER daily-metrics and its retries — at 09:30 Mind read the day's habit_scores before they existed.
            timeout_seconds=60,
            memory_mb=512,
            custom_policies=rp.compute_character_sheet(),
            **shared,
        )

        daily_metrics_fn = create_platform_lambda(
            self,
            "DailyMetricsCompute",
            function_name="daily-metrics-compute",
            handler="compute.daily_metrics_compute_lambda.lambda_handler",
            source_file="lambdas/compute/daily_metrics_compute_lambda.py",
            # schedule: config/schedules.json (#4284) — Phase 3.1 (2026-05-16): 17:40→16:40 (9:40 AM PT) so daily-metrics completes BEFORE daily-brief.
            timeout_seconds=120,
            memory_mb=512,
            custom_policies=rp.compute_daily_metrics(),
            **shared,
        )

        # #541: forecast engine — deterministic EWMA next-day/next-7-day expectations
        # with 80% intervals (stats_core, no AI). Runs at 16:50 UTC: after daily-metrics
        # (16:40) so the same morning's actuals are in, before the 17:00 daily-brief lane
        # so coaches narrate TODAY's expectation. Resolutions grade into the CROSS_PHASE
        # calibration ledger.
        create_platform_lambda(
            self,
            "ForecastEngine",
            function_name="forecast-engine",
            handler="compute.forecast_engine_lambda.lambda_handler",
            source_file="lambdas/compute/forecast_engine_lambda.py",
            # schedule: config/schedules.json (#4284) — 9:50 AM PT daily (fixed UTC, no DST drift)
            timeout_seconds=120,
            memory_mb=512,
            custom_policies=rp.compute_forecast_engine(),
            **shared,
        )

        # #550: scenario explorer — nightly what-followed conditional distributions
        # (stats_core matching + block-bootstrap CIs, effective-n gate). Pure Python,
        # no AI. 12:10 UTC (~5:10 AM PT): after the overnight ingest, hours before
        # anyone reads /method/scenarios/.
        create_platform_lambda(
            self,
            "ScenarioExplorer",
            function_name="scenario-explorer",
            handler="compute.scenario_explorer_lambda.lambda_handler",
            source_file="lambdas/compute/scenario_explorer_lambda.py",
            # schedule: config/schedules.json (#4284) — fixed UTC, no DST drift
            timeout_seconds=120,
            memory_mb=512,
            custom_policies=rp.compute_scenario_explorer(),
            **shared,
        )

        # #109 (2026-05-30): second daily run at 5 PM PT (00:00 UTC) so
        # workouts logged after the 9:40 AM PT compute (e.g. Hevy sessions
        # logged mid-morning) surface on averagejoematt.com + coach insights
        # the same day instead of waiting for tomorrow's run. Event-driven
        # recompute is the proper fix (Option A), but this twice-daily
        # schedule covers ~90% of late-arrival cases at a single CDK line.
        add_table_schedule(
            self,
            "DailyMetricsComputeEvening",
            target=daily_metrics_fn,
            schedule=table_schedule("daily-metrics-compute#DailyMetricsComputeEvening"),
        )

        # BENCH-1.2: episode-detect — weekly cut/regain benchmarking (Viktor's
        # weekly-not-nightly cadence). Reads full withings/strava/hevy history, writes
        # weight_episodes + training_reference. Sun 17:00 UTC (~10 AM PT). Manual-invoke
        # supported for the one-time backfill. Pure-Python algorithm, no Bedrock.
        create_platform_lambda(
            self,
            "EpisodeDetect",
            function_name="episode-detect",
            handler="compute.episode_detect_lambda.lambda_handler",
            source_file="lambdas/compute/episode_detect_lambda.py",
            # schedule: config/schedules.json (#4284) — weekly, Sunday ~10:00 AM PT (fixed UTC, no DST drift)
            timeout_seconds=120,
            memory_mb=512,
            custom_policies=rp.compute_episode_detect(),
            **shared,
        )

        create_platform_lambda(
            self,
            "DailyInsightCompute",
            function_name="daily-insight-compute",
            handler="compute.daily_insight_compute_lambda.lambda_handler",
            source_file="lambdas/compute/daily_insight_compute_lambda.py",
            # schedule: config/schedules.json (#4284) — Phase 3.1 (2026-05-16): 17:45→16:45 (9:45 AM PT) so daily-insight completes BEFORE daily-brief.
            timeout_seconds=120,
            memory_mb=512,
            custom_policies=rp.compute_daily_insight(),
            **shared,
        )

        create_platform_lambda(
            self,
            "AdaptiveModeCompute",
            function_name="adaptive-mode-compute",
            handler="compute.adaptive_mode_lambda.lambda_handler",
            source_file="lambdas/compute/adaptive_mode_lambda.py",
            # schedule: config/schedules.json (#4284) — Phase 3.1 (2026-05-16): 17:50→16:35 (9:35 AM PT) so adaptive-mode completes BEFORE daily-brief.
            timeout_seconds=120,
            memory_mb=256,
            custom_policies=rp.compute_adaptive_mode(),
            **shared,
        )

        create_platform_lambda(
            self,
            "HypothesisEngine",
            function_name="hypothesis-engine",
            handler="compute.hypothesis_engine_lambda.lambda_handler",
            source_file="lambdas/compute/hypothesis_engine_lambda.py",
            timeout_seconds=120,
            memory_mb=256,
            custom_policies=rp.compute_hypothesis_engine(),
            **shared,
        )

        # #552: "State of Matthew" weekly model brief — deterministic assembly of
        # the forecast engine + hypothesis engine + coach consensus + calibration
        # scoreboard into one narrated brief (ONE Haiku call/week, ADR-104 gated).
        # Sunday 19:30 UTC (12:30 PM PT): 30 min after hypothesis-engine (19:00 UTC)
        # so this week's fresh checks/resolutions are in before the brief reads them.
        create_platform_lambda(
            self,
            "StateOfMatthew",
            function_name="state-of-matthew",
            handler="compute.state_of_matthew_lambda.lambda_handler",
            source_file="lambdas/compute/state_of_matthew_lambda.py",
            timeout_seconds=60,
            memory_mb=256,
            custom_policies=rp.compute_state_of_matthew(),
            **shared,
        )

        # #3759 (epic #3743): the Monday coach-vision read over the progress photos. ONE
        # Haiku vision call a week over this week's set + the prior one (≤ 6 camera JPEGs,
        # read by key off the owner-only index — `coach.coach_vision`), writing ONE owner-only
        # row to USER#matthew#SOURCE#coach_vision. Monday 17:00 UTC (10:00 PT): after the
        # week-close capture day (#3761) and after ai-expert-analyzer's 14:00 UTC run, so a
        # late Sunday set is in. Compute stack rather than serve: the role reads `raw/`, which
        # no site-API role may name (#3757). 512 MB because six JPEGs are held in memory.
        create_platform_lambda(
            self,
            "CoachVision",
            function_name="coach-vision",
            handler="coach.coach_vision_lambda.lambda_handler",
            source_file="lambdas/coach/coach_vision_lambda.py",
            timeout_seconds=180,
            memory_mb=512,
            custom_policies=rp.compute_coach_vision(),
            **shared,
        )
        # Absence heartbeat (tests/test_heartbeat_completeness.py): a weekly function that
        # stops being invoked emits NO Invocations datapoint, so missing data is BREACHING
        # (#2754) and seven daily periods is the CloudWatch ceiling for an hourly-or-longer
        # period (#3685: periods × period ≤ 604800). A run that honestly declines to write
        # (no set this week, budget pause) still invokes, so a quiet week never false-fires.
        coach_vision_absent = cloudwatch.Alarm(
            self,
            "CoachVisionNoInvocations",
            alarm_name="coach-vision-no-invocations-7d",
            metric=cloudwatch.Metric(
                namespace="AWS/Lambda",
                metric_name="Invocations",
                dimensions_map={"FunctionName": "coach-vision"},
                period=Duration.seconds(86400),
                statistic="Sum",
            ),
            evaluation_periods=7,
            datapoints_to_alarm=7,
            threshold=1,
            comparison_operator=cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.BREACHING,
        )
        coach_vision_absent.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        # #6158 Morning Brief pilot (OWNER-REQUIRED, dark): `coach-recommendation-writer`, the dedicated function that
        # writes the brief's recommendations into the canonical record (not the partition's only possible writer: older
        # table-wide grants on other roles remain, #6237). PutItem-only, LeadingKeys-scoped to the record partition
        # (`rp.compute_recommendation_writer`); invoked synchronously by daily-brief and by nothing else — no schedule,
        # no URL, no event source. No absence heartbeat: it is invoked only while `CANONICAL_INTAKE_LIVE` is True, so an
        # absence alarm would breach every day the pilot is dark; while live, the daily SEND# row's `rec_offer` /
        # `rec_answers` fields are the absence evidence the acceptance reads check.
        create_platform_lambda(
            self,
            "CoachRecommendationWriter",
            function_name="coach-recommendation-writer",
            handler="coach.recommendation_writer_lambda.lambda_handler",
            source_file="lambdas/coach/recommendation_writer_lambda.py",
            timeout_seconds=30,
            memory_mb=256,
            custom_policies=rp.compute_recommendation_writer(),
            # Its alarm story: the constructor's per-Lambda Errors alarm, on the existing digest topic (no new path).
            # No DLQ: it is only ever invoked synchronously, so a failure returns to the brief, which logs it.
            table=local_table,
            bucket=local_bucket,
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
            error_alarm=True,
        )

        create_platform_lambda(
            self,
            "WeeklyCorrelationCompute",
            function_name="weekly-correlation-compute",
            handler="compute.weekly_correlation_compute_lambda.lambda_handler",
            source_file="lambdas/compute/weekly_correlation_compute_lambda.py",
            # schedule: config/schedules.json (#4284) — Sunday 11:30 AM PT (30 min before hypothesis engine)
            timeout_seconds=120,
            memory_mb=256,
            custom_policies=rp.compute_weekly_correlations(),
            **shared,
        )

        dashboard = create_platform_lambda(
            self,
            "DashboardRefresh",
            function_name="dashboard-refresh",
            handler="compute.dashboard_refresh_lambda.lambda_handler",
            source_file="lambdas/compute/dashboard_refresh_lambda.py",
            timeout_seconds=60,
            memory_mb=256,
            custom_policies=rp.compute_dashboard_refresh(),
            **shared,
        )

        add_table_schedule(
            self,
            "DashboardRefreshEveningRule",
            target=dashboard,
            schedule=table_schedule("dashboard-refresh#DashboardRefreshEveningRule"),
            # #1781: the fixed-UTC rule only read 6:00 PM during PDT; since #4284 (ADR-165) the
            # row is Pacific wall-clock, so the description is true in both halves of the year.
            description="Dashboard refresh — 6:00 PM PT",
        )

        # ══════════════════════════════════════════════════════════════
        # 8. failure-pattern-compute — Sunday 9:50 AM PT (previously unmanaged)
        # ══════════════════════════════════════════════════════════════
        # ══════════════════════════════════════════════════════════════
        # 9. acwr-compute — BS-09 (9:55 AM PT — after adaptive-mode, before brief)
        # ══════════════════════════════════════════════════════════════
        create_platform_lambda(
            self,
            "ACWRCompute",
            function_name="acwr-compute",
            handler="compute.acwr_compute_lambda.lambda_handler",
            source_file="lambdas/compute/acwr_compute_lambda.py",
            timeout_seconds=60,
            memory_mb=256,
            custom_policies=rp.compute_acwr(),
            **shared,
        )

        # ══════════════════════════════════════════════════════════════
        # 9b. personal-baselines — #543 (ADR-105 rule 4): monthly percentile
        #     bands from Matthew's OWN distribution replace hand-set cutoffs.
        #     Monthly cadence (slow-moving distribution); fixed UTC, no DST drift.
        # ══════════════════════════════════════════════════════════════
        create_platform_lambda(
            self,
            "PersonalBaselinesCompute",
            function_name="personal-baselines-compute",
            handler="compute.personal_baselines_lambda.lambda_handler",
            source_file="lambdas/compute/personal_baselines_lambda.py",
            # schedule: config/schedules.json (#4284) — 1st of every month, 08:00 UTC (fixed UTC, no DST drift)
            timeout_seconds=120,
            memory_mb=256,
            custom_policies=rp.compute_personal_baselines(),
            **shared,
        )

        # 10. sleep-reconciler — RETIRED 2026-07-05 (#487 / ADR-113). The unified-sleep
        #     per-field merge read record fields that never existed (it stored the Whoop record
        #     plus one Eight Sleep score, not the promised best-source-per-field merge) and ran
        #     1–2 nights stale, mislabelling the public /data/sleep "night of" header. Zero
        #     compute consumers; /api/sleep_detail already carries the same figures, fresher.

        # ══════════════════════════════════════════════════════════════
        # 11. circadian-compliance — BS-SL2 (7:00 PM PT — evening nudge window)
        # ══════════════════════════════════════════════════════════════
        create_platform_lambda(
            self,
            "CircadianCompliance",
            function_name="circadian-compliance",
            handler="compute.circadian_compliance_lambda.lambda_handler",
            source_file="lambdas/compute/circadian_compliance_lambda.py",
            # schedule: config/schedules.json (#4284) — 7:00 PM PT daily (02:00 UTC)
            timeout_seconds=60,
            memory_mb=256,
            custom_policies=rp.compute_circadian_compliance(),
            **shared,
        )

        create_platform_lambda(
            self,
            "FailurePatternCompute",
            function_name="failure-pattern-compute",
            handler="compute.failure_pattern_compute_lambda.lambda_handler",
            source_file="lambdas/compute/failure_pattern_compute_lambda.py",
            timeout_seconds=300,
            memory_mb=256,
            environment={
                "ANTHROPIC_SECRET": "life-platform/ai-keys",
                "AI_MODEL_HAIKU": AI_MODEL_HAIKU,
            },
            custom_policies=rp.compute_failure_pattern(),
            **shared,
        )

        # ══════════════════════════════════════════════════════════════
        # Challenge Generator — AI-powered weekly challenge pipeline
        # Runs Sunday 3 PM PT (after hypothesis engine + weekly correlations)
        # ══════════════════════════════════════════════════════════════
        create_platform_lambda(
            self,
            "ChallengeGenerator",
            function_name="challenge-generator",
            handler="intelligence.challenge_generator_lambda.lambda_handler",
            source_file="lambdas/intelligence/challenge_generator_lambda.py",
            # schedule: config/schedules.json (#4284) — Sunday 3:00 PM PT (22:00 UTC)
            timeout_seconds=120,
            memory_mb=512,
            environment={
                "ANTHROPIC_SECRET": "life-platform/ai-keys",
            },
            custom_policies=rp.compute_challenge_generator(),
            **shared,
        )

        # ══════════════════════════════════════════════════════════════
        # Coach Intelligence Architecture — Phase 1+2
        # No schedule — invoked by daily-brief pipeline
        # ══════════════════════════════════════════════════════════════
        create_platform_lambda(
            self,
            "CoachComputationEngine",
            function_name="coach-computation-engine",
            handler="coach.coach_computation_engine.lambda_handler",
            source_file="lambdas/coach/coach_computation_engine.py",
            timeout_seconds=60,
            memory_mb=256,
            custom_policies=rp.compute_coach_computation(),
            **shared,
        )

        create_platform_lambda(
            self,
            "CoachNarrativeOrchestrator",
            function_name="coach-narrative-orchestrator",
            handler="coach.coach_narrative_orchestrator.lambda_handler",
            source_file="lambdas/coach/coach_narrative_orchestrator.py",
            timeout_seconds=90,
            memory_mb=256,
            environment={
                "ANTHROPIC_SECRET": "life-platform/ai-keys",
                "AI_MODEL_HAIKU": AI_MODEL_HAIKU,
            },
            custom_policies=rp.compute_coach_orchestrator(),
            **shared,
        )

        create_platform_lambda(
            self,
            "CoachStateUpdater",
            function_name="coach-state-updater",
            handler="coach.coach_state_updater.lambda_handler",
            source_file="lambdas/coach/coach_state_updater.py",
            timeout_seconds=60,
            memory_mb=256,
            environment={
                "ANTHROPIC_SECRET": "life-platform/ai-keys",
                "AI_MODEL_HAIKU": AI_MODEL_HAIKU,
            },
            custom_policies=rp.compute_coach_state_updater(),
            **shared,
        )

        create_platform_lambda(
            self,
            "CoachEnsembleDigest",
            function_name="coach-ensemble-digest",
            handler="coach.coach_ensemble_digest.lambda_handler",
            source_file="lambdas/coach/coach_ensemble_digest.py",
            # #3829: 90 -> 300. The old ceiling was not chosen badly; it was chosen
            # while the feature was DARK. `budget_guard` pauses the ensemble at tier >= 1
            # ("ensemble": 1), and SSM /life-platform/budget-tier sat at 1 or 2 from
            # 2026-08-05 until 17:00:12 on 2026-08-31. Through that window this function
            # returned the deterministic fallback in ~1.3s, so 90,000ms read as 68x
            # headroom to anyone who checked. The tier dropped to 0 and the daily cron
            # fired minutes later; measured duration stepped 47x overnight
            # (2026-08-15..08-30 median 1,326ms, n=16 -> 2026-08-31..09-14 median
            # 62,279ms, n=15) and has breached the ceiling on 3 of the last 4 cycles,
            # costing 3 x 90s of billed Bedrock work per breach and landing no row.
            #
            # RE-DERIVED 2026-09-17 (#3829 box 2). The value is unchanged at 300; what
            # changed is that it is now a measurement instead of a placeholder.
            #
            # The earlier note here said the distribution was CENSORED at 90s and that an
            # honest number needed a fortnight of uncapped running. That was true of the
            # whole-INVOCATION series and false of its parts. The invocation is two
            # sequential Bedrock calls, and the FIRST one completes on every run — including
            # the ones the ceiling killed, which died in the second. That leg was never
            # censored, and it is measurable back to 2026-09-01 from the log stream
            # (GEN-CACHE-MISS -> "Ensemble digest produced"):
            #
            #   one Bedrock call, max_tokens=6000, 7-coach prompt, n=19 (2026-09-01..09-17)
            #     min 16.5s   median 36.0s   p90 52.1s   MAX 57.0s
            #   the gate's corrective regen, the second call, n=2 uncensored (09-16, 09-17)
            #     55.3s, 56.6s          <- same population, same prompt, same ceiling
            #   fixed overhead measured on 09-17: init 0.7s + gather 0.6s + persist 1.1s
            #
            #   worst case = 2 x 57.0s + 3s = 117s
            #   observed whole-invocation max under the raised ceiling: 115.2s (09-17)
            #
            # The model and the observation agree to 2s, which is what makes the 2-leg
            # derivation usable at n=2 on the whole run: the leg sample is n=21.
            #
            # HEADROOM IS SIZED TO A HORIZON, NOT A FEELING. The per-call max is not
            # stationary — it moved 34.7s (09-01) to 57.0s (09-17), about +1.3s/day, and
            # both legs grow together, so the invocation grows ~+2.6s/day. From 117s a 300s
            # ceiling absorbs (300-117)/2.6 ~= 70 days of that trend. That is the number
            # 300 encodes: 2.56x the measured worst case, or one quarter of runway before
            # this comment has to be re-measured. Re-derive when the per-call max passes
            # ~115s, whichever comes first.
            #
            # Deliberately NOT lowered toward 117s. Lambda bills wall clock actually used,
            # so a generous ceiling on a once-daily function costs nothing (~$0.001/run at
            # 256MB in the worst case) while a tight one costs the cycle row plus 3x the
            # Bedrock spend — the asymmetry that produced this issue. #3829 also added a
            # deadline guard in the handler (_REGEN_DEADLINE_BUDGET_S) so that even a breach of
            # this ceiling's assumptions degrades to a stored fallback row rather than to
            # nothing at all.
            timeout_seconds=300,
            memory_mb=256,
            environment={
                "ANTHROPIC_SECRET": "life-platform/ai-keys",
                "AI_MODEL_HAIKU": AI_MODEL_HAIKU,
            },
            custom_policies=rp.compute_coach_orchestrator(),  # same permissions as orchestrator
            **shared,
        )

        # #540: real inter-coach dialogue — the week's most persistent ensemble
        # disagreement gets two gated in-voice Haiku turns, persisted as an
        # ENSEMBLE#dispute thread. Sunday 18:00 UTC — after the history summarizer
        # (17:00) so the week's disagreement ledger is settled. Tier>=1 self-pauses.
        create_platform_lambda(
            self,
            "InterCoachDialogue",
            function_name="inter-coach-dialogue",
            handler="coach.inter_coach_dialogue_lambda.lambda_handler",
            source_file="lambdas/coach/inter_coach_dialogue_lambda.py",
            # schedule: config/schedules.json (#4284) — Sunday 11:00 AM PT (fixed UTC)
            timeout_seconds=300,
            memory_mb=256,
            environment={"AI_MODEL_HAIKU": AI_MODEL_HAIKU},
            custom_policies=rp.compute_coach_orchestrator(),
            **shared,
        )

        # #545: the blind voice-fidelity harness — monthly, samples each coach's own
        # real recent OUTPUT# text, blinds it, and runs a 3-judge Haiku panel that
        # guesses authorship. Confusion matrix + per-coach distinguishability persist
        # cumulatively at VOICEFIDELITY#scoreboard/latest (public via /api/voice_fidelity
        # -> /method/voice-fidelity/). At most 8 coaches x 2 samples x 3-judge panel =
        # 48 Haiku calls/month. 1st of the month, 15:00 UTC (8 AM PT, fixed UTC).
        # Tier>=1 self-pauses (a monthly luxury metric, same cutoff as the dispute above).
        create_platform_lambda(
            self,
            "VoiceFidelityHarness",
            function_name="voice-fidelity-harness",
            handler="coach.voice_fidelity_harness.lambda_handler",
            source_file="lambdas/coach/voice_fidelity_harness.py",
            timeout_seconds=600,
            memory_mb=256,
            environment={
                "ANTHROPIC_SECRET": "life-platform/ai-keys",
                "AI_MODEL_HAIKU": AI_MODEL_HAIKU,
            },
            custom_policies=rp.compute_voice_fidelity_harness(),
            **shared,
        )

        coach_history_summarizer = create_platform_lambda(
            self,
            "CoachHistorySummarizer",
            function_name="coach-history-summarizer",
            handler="coach.coach_history_summarizer.lambda_handler",
            source_file="lambdas/coach/coach_history_summarizer.py",
            # schedule: config/schedules.json (#4284) — Sunday 10:00 AM PT (before weekly digest)
            # 120s was too tight for the Haiku history-summarization call — the Sunday
            # run timed out and dumped its scheduled event into the ingestion DLQ
            # (reddening the I9 post-deploy check). 600s matches the ai-expert-analyzer
            # precedent for AI-calling scheduled Lambdas; Lambda hard max is 900s.
            timeout_seconds=600,
            memory_mb=256,
            environment={
                "ANTHROPIC_SECRET": "life-platform/ai-keys",
                "AI_MODEL_HAIKU": AI_MODEL_HAIKU,
            },
            custom_policies=rp.compute_coach_orchestrator(),
            **shared,
        )
        # Owner ruling 2026-11-09 (third, E): the public-safe coaching brief's Monday run (coach.public_brief) — its own
        # schedule and its own inputs on the same function and role (DDB table, Bedrock, config read are all granted).
        add_table_schedule(
            self,
            "PublicBrief",
            target=coach_history_summarizer,
            schedule=table_schedule("coach-history-summarizer#PublicBrief"),
            schedule_input={"mode": "public_brief"},
            description="2026-11-09 E: the weekly public-safe coaching brief (dark until its switch)",
        )
        # #6408: the weekly structured prediction round (method 2) — its own row on the same function and role (DDB table,
        # Bedrock and the budget tier are granted; role_policies_compute grants the round's runtime switch). The table
        # row ships "enabled": false, so the schedule exists DISABLED until the cut-over flips it.
        add_table_schedule(
            self,
            "StructuredRound",
            target=coach_history_summarizer,
            schedule=table_schedule("coach-history-summarizer#StructuredRound"),
            schedule_input={"mode": "structured_round"},
            description="#6408: the weekly structured prediction round, method 2 (disabled until cut-over)",
        )

        create_platform_lambda(
            self,
            "CoachQualityGate",
            function_name="coach-quality-gate",
            handler="coach.coach_quality_gate.lambda_handler",
            source_file="lambdas/coach/coach_quality_gate.py",
            timeout_seconds=30,
            memory_mb=256,
            environment={
                "ANTHROPIC_SECRET": "life-platform/ai-keys",
                "AI_MODEL_HAIKU": AI_MODEL_HAIKU,
            },
            custom_policies=rp.compute_coach_state_updater(),
            **shared,
        )

        create_platform_lambda(
            self,
            "CoachObservatoryRenderer",
            function_name="coach-observatory-renderer",
            handler="coach.coach_observatory_renderer.lambda_handler",
            source_file="lambdas/coach/coach_observatory_renderer.py",
            timeout_seconds=30,
            memory_mb=256,
            custom_policies=rp.compute_coach_computation(),  # read-only DDB + S3
            **shared,
        )

        create_platform_lambda(
            self,
            "CoachPredictionEvaluator",
            function_name="coach-prediction-evaluator",
            handler="coach.coach_prediction_evaluator.lambda_handler",
            source_file="lambdas/coach/coach_prediction_evaluator.py",
            # schedule: config/schedules.json (#4284) — 9:00 AM PT daily (before daily brief at 11 AM)
            # 60s -> 90s (#534): the event-driven stance-refresh detection tacked onto
            # the end of this run adds a handful of extra GetItem/Query reads (sick
            # day, habit_scores, weight) plus up to 2 fire-and-forget async Lambda
            # invokes — cheap, but not free inside the old 60s budget on a slow day.
            timeout_seconds=90,
            memory_mb=256,
            # #534: dedicated policy (was compute_coach_computation()) — adds
            # budget-tier read + a scoped InvokeFunction on coach-history-summarizer
            # for the mid-week stance-refresh trigger; see role_policies.py.
            custom_policies=rp.compute_coach_prediction_evaluator(),
            **shared,
        )
