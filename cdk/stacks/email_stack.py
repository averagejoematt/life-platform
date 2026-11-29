"""
EmailStack — email/digest Lambdas + EventBridge schedules.

v2.0 (v3.4.0): CDK-managed IAM roles replace existing_role_arn references.
  All 8 Lambdas get dedicated CDK-owned roles with least-privilege policies.

v2.1 (v3.7.62): BS-03 Chronicle Email Sender added.
v2.2 (FEAT-12): chronicle-approve Lambda + preview-before-publish workflow.

Lambdas (11):
  daily-brief, weekly-digest, monthly-digest, nutrition-review,
  wednesday-chronicle, weekly-plate, monday-compass, partner-weekly-email,
  evening-nudge, chronicle-email-sender (BS-03), chronicle-approve (FEAT-12),
  weekly-signal (PB-06), habit-skip-review (#4622)

"""

import sys
from pathlib import Path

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
    aws_sns as sns,
    aws_sqs as sqs,
)
from constructs import Construct

from stacks import role_policies as rp
from stacks.constants import ACCT, CF_DIST_ID, LAMEENC_LAYER_ARN, REGION, TABLE_NAME
from stacks.lambda_helpers import add_table_schedule, create_platform_lambda, table_schedule
from stacks.role_policies_serve import SUBSCRIBER_ONBOARDING_PARTITIONS  # #5543: the signup role's one partition

# ── #3568: the reader-facing From addresses, read at synth time from the ONE
# registry (lambdas/common/email_identity.py) rather than hand-typed here.
# Same sys.path pattern ingestion_stack.py uses for source_registry. The
# hand-typed literal is what let the code default and the CDK value disagree
# with each other and with SES; there is now one home for both.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "lambdas"))
from common.email_identity import CHRONICLE_SENDER, SIGNAL_SENDER, TRANSACTIONAL_SENDER  # noqa: E402

INGESTION_DLQ_ARN = f"arn:aws:sqs:{REGION}:{ACCT}:life-platform-ingestion-dlq"
LIFE_PLATFORM_TABLE = TABLE_NAME
LIFE_PLATFORM_BUCKET = "matthew-life-platform"
ALERTS_TOPIC_ARN = f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts"
DIGEST_TOPIC_ARN = f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts-digest"

#: The recommendation record's one partition (`coach.recommendation_record.pk("matthew")`; a test holds them equal).
RECOMMENDATION_RECORD_PK = "USER#matthew#SOURCE#coach_recommendations"
#: EVERY item write the daily-brief role may not use on that partition (a test reads this tuple from source).
RECOMMENDATION_RECORD_DENIED_ACTIONS = ("dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:BatchWriteItem")


def recommendation_record_no_write() -> iam.PolicyStatement:
    """#6158 Morning Brief pilot (OWNER-REQUIRED — presented for review, not yet acknowledged).

    The daily-brief role's `DynamoDB` statement (`role_policies._email_base`) lets it PutItem and UpdateItem the whole
    table, the recommendation record included. This Deny removes EVERY item write on the record's one partition: the
    brief cannot create, replace, update, delete or batch-write a record row. Its writes go through the dedicated
    `coach-recommendation-writer` (PutItem-only, LeadingKeys-scoped; `role_policies_compute.compute_recommendation_writer`).
    PartiQL writes are not granted to this role at all.

    It lives here, not in `role_policies_email`, because it is the platform's first Deny and the role-policy test estate
    models every statement as a grant; it is applied straight to the role at synth."""
    return iam.PolicyStatement(
        sid="RecommendationRecordNoWrite",
        effect=iam.Effect.DENY,
        actions=list(RECOMMENDATION_RECORD_DENIED_ACTIONS),
        resources=[f"arn:aws:dynamodb:{REGION}:{ACCT}:table/{TABLE_NAME}"],
        conditions={"ForAnyValue:StringEquals": {"dynamodb:LeadingKeys": [RECOMMENDATION_RECORD_PK]}},
    )


class EmailStack(Stack):

    def __init__(self, scope: Construct, construct_id: str, table, bucket, dlq, alerts_topic, digest_topic=None, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        local_dlq = sqs.Queue.from_queue_arn(self, "IngestionDLQ", INGESTION_DLQ_ARN)
        local_table = dynamodb.Table.from_table_name(self, "LifePlatformTable", LIFE_PLATFORM_TABLE)
        local_bucket = s3.Bucket.from_bucket_name(self, "LifePlatformBucket", LIFE_PLATFORM_BUCKET)
        local_alerts_topic = sns.Topic.from_topic_arn(self, "AlertsTopic", ALERTS_TOPIC_ARN)
        local_digest_topic = sns.Topic.from_topic_arn(self, "DigestTopic", DIGEST_TOPIC_ARN)

        # COST-01 (#790, ADR-116 executed 2026-07-07): the ~16 per-Lambda
        # `ingestion-error-*` first-error alarms on email Lambdas are RETIRED
        # (error_alarm=False). Every email Lambda already routes terminal async
        # failures to the shared `life-platform-ingestion-dlq` (dlq=local_dlq below,
        # verified in synth: 17/17 have a DeadLetterConfig + per-role sqs:SendMessage),
        # which is alarmed by `life-platform-ingestion-dlq-messages` (monitoring) +
        # `life-platform-dlq-depth-warning` (operational) and covered by the DLQ
        # digest. daily-brief is unaffected — it already opted out here
        # (alerts_topic=None) and keeps its dedicated MonitoringStack alarms
        # (life-platform-daily-brief-errors, slo-daily-brief-delivery, etc.).
        # ~$1.60/mo (16 × $0.10). See ADR-116 §5.
        shared = dict(
            table=local_table,
            bucket=local_bucket,
            dlq=local_dlq,
            alerts_topic=local_alerts_topic,
            digest_topic=local_digest_topic,
            digest=True,
            error_alarm=False,
        )

        # daily-brief: alerts_topic=None — MonitoringStack owns its alarms
        # (slo-daily-brief-delivery, life-platform-daily-brief-errors,
        #  daily-brief-no-invocations-24h, daily-brief-duration-high).
        # Suppressed here to avoid ingestion-error-daily-brief duplicate. COST-A 2026-03-10.
        _email_env = {
            "ANTHROPIC_SECRET": "life-platform/ai-keys",
            # Editorial cover imagery (visual uplevel P3, 2026-07-03): the durable ON
            # switch for editorial_image.py — chronicle + podcast covers. Must live here
            # (a CLI env-set is wiped by the next stack deploy). Fail-soft by design;
            # flip to "off" + redeploy to roll back.
            "EDITORIAL_IMAGES": "on",
        }

        # daily-brief timeout bumped 300s → 900s (Lambda max) on 2026-05-03 v6.8.10.
        # Pre-existing chronic timeout: 6 coach V2 narratives + IC-3 + ensemble work
        # was sometimes exceeding 5 min, especially when Anthropic was slow. Today's
        # alarm cascade was triggered when Anthropic recovered after the morning
        # disable — calls actually completed but blew past the 300s budget. 900s
        # gives ample headroom; daily-brief typically completes in 4-5 min when
        # Anthropic is healthy. Memory bumped 512→768 MB for some headroom too.
        _daily_brief = create_platform_lambda(
            self,
            "DailyBrief",
            function_name="daily-brief",
            handler="emails.daily_brief_lambda.lambda_handler",
            source_file="lambdas/emails/daily_brief_lambda.py",
            # #4284 (owner ruling, docket #4644 Q42): the brief keeps its PACIFIC wall-clock time
            # across the DST change — 10:00 PDT (17:00 UTC) until 2026-11-01, 10:00 PST (18:00 UTC)
            # after. Every producer it reads runs 16:30-16:55 UTC, i.e. before 10:00 on both sides.
            timeout_seconds=900,
            memory_mb=768,
            environment=_email_env,
            custom_policies=rp.email_daily_brief(),
            **{**shared, "alerts_topic": None},
        )
        # #6158 Morning Brief pilot (OWNER-REQUIRED — presented for review): this role cannot write the recommendation
        # record at all; the dedicated writer does. See `recommendation_record_no_write` above.
        _daily_brief.role.add_to_principal_policy(recommendation_record_no_write())

        create_platform_lambda(
            self,
            "WeeklyDigest",
            function_name="weekly-digest",
            handler="emails.weekly_digest_lambda.lambda_handler",
            source_file="lambdas/emails/weekly_digest_lambda.py",
            timeout_seconds=120,
            memory_mb=256,
            environment=_email_env,
            custom_policies=rp.email_weekly_digest(),
            **shared,
        )

        create_platform_lambda(
            self,
            "MonthlyDigest",
            function_name="monthly-digest",
            handler="emails.monthly_digest_lambda.lambda_handler",
            source_file="lambdas/emails/monthly_digest_lambda.py",
            timeout_seconds=120,
            memory_mb=256,
            environment=_email_env,
            custom_policies=rp.email_monthly_digest(),
            **shared,
        )

        create_platform_lambda(
            self,
            "NutritionReview",
            function_name="nutrition-review",
            handler="emails.nutrition_review_lambda.lambda_handler",
            source_file="lambdas/emails/nutrition_review_lambda.py",
            # Verified at 63% of ceiling (max 75.5s / 120s over 30d) — the AI review's
            # only at-risk scheduled generator; 300s gives a slow-Bedrock-day cushion so
            # it can't follow coach-history-summarizer into the DLQ. (Audit 2026-06-28.)
            timeout_seconds=300,
            memory_mb=256,
            environment=_email_env,
            custom_policies=rp.email_nutrition_review(),
            **shared,
        )

        # SEASON-1 ZOMBIE RETIRED (2026-07-02, flagged by #310): the weekly Wed 15:40 UTC
        # cron kept re-indexing the stale /podcast/episodes.json from season 1's dead
        # posts.json (and _episode_exists keys mp3s by bare wk{N}, colliding across
        # cycles). The lambda STAYS for manual/one-off invokes (back-catalogue re-render,
        # feed repair) — only the schedule is removed. The live weekly show is
        # coach-panel-podcast ("The Panel"), below.
        create_platform_lambda(
            self,
            "ChroniclePodcast",
            function_name="chronicle-podcast",
            handler="emails.chronicle_podcast_lambda.lambda_handler",
            source_file="lambdas/emails/chronicle_podcast_lambda.py",
            # 900s: a force re-render voices the whole back-catalogue (5+ episodes,
            # multi-chunk Google TTS each) in one pass — 300s timed out mid-catalogue.
            timeout_seconds=900,
            memory_mb=512,
            environment=_email_env,
            custom_policies=rp.email_chronicle_podcast(),
            **shared,
        )

        # DAILY DEBRIEF (#734, epic #721) — the ~2-minute "state of Matthew" audio
        # briefing. Reads the already-computed daily-brief facts, ONE grounded Haiku
        # call (ADR-104, template fallback), Google Chirp 3: HD → MP3 under
        # generated/podcast/debrief/ + a podcast RSS feed. Daily 19:00 UTC (noon PT /
        # 11 AM PST) — after the morning compute + daily-brief window, so it narrates
        # the freshest complete day. Fixed UTC (no DST drift). 300s: one Haiku call +
        # a short single-voice TTS synth; 512 MB is ample. Narration is budget-gated
        # (budget_guard "daily_debrief", tier ≥ 2 → template), so the show never goes
        # dark for cost — it degrades to the deterministic narrative at $0 AI spend.
        create_platform_lambda(
            self,
            "DailyDebrief",
            function_name="daily-debrief",
            handler="emails.daily_debrief_lambda.lambda_handler",
            source_file="lambdas/emails/daily_debrief_lambda.py",
            timeout_seconds=300,
            memory_mb=512,
            environment=_email_env,
            custom_policies=rp.email_daily_debrief(),
            **shared,
        )

        # "The Panel" — two-host show (Elena + a rotating coach). EVENT-DRIVEN since
        # #734: the standing Friday cron was RETIRED (it fired every week regardless of
        # engagement and tripped the panelcast-no-episode alarm the moment Matthew
        # disengaged). It now ships only when a week EARNS an episode — chronicle-approve
        # async-invokes it on publish (mirrors its chronicle-email-sender / elena-state-
        # updater triggers). The Panel's own reset-proof week-selection + idempotency +
        # publish-or-HOLD are unchanged. Still manually invokable ({} / {"force": true} /
        # {"dry_run": true}) and driven by the hold-sweep rule below. Bedrock script-gen +
        # Google Chirp 3: HD. 900s: Sonnet writer + Haiku judge + Gemini synth.
        # lameenc dependency layer (#1018): audio_encode compresses the episode WAV
        # to spoken-word MP3 at publish. Fail-open — a missing layer publishes WAV.
        lameenc_layer = _lambda.LayerVersion.from_layer_version_arn(self, "LameencLayer", LAMEENC_LAYER_ARN)
        coach_panel_podcast = create_platform_lambda(
            self,
            "CoachPanelPodcast",
            function_name="coach-panel-podcast",
            handler="emails.coach_panel_podcast_lambda.lambda_handler",
            source_file="lambdas/emails/coach_panel_podcast_lambda.py",
            timeout_seconds=900,
            memory_mb=512,
            environment=_email_env,
            custom_policies=rp.email_coach_panel_podcast(),
            additional_layers=[lameenc_layer],
            **shared,
        )

        # SS-02 hold-aging sweep: a soft (quality) HOLD used to strand an episode in
        # panelcast-holds/ forever (the Friday cron moves on to the next week). This
        # Mon+Wed 18:00 UTC rule passes {"sweep_holds": true} to auto-RETRY a quality
        # hold on the current week (a fresh generation through every gate) once a review
        # window has lapsed — so a fixable flag can't permanently silence the show.
        # Safety/sensitivity holds are NEVER auto-retried (fail-closed in the handler).
        # Twice-weekly (not daily) keeps the regeneration spend low; the retry cap bounds it.
        add_table_schedule(
            self,
            "PanelHoldSweep",
            target=coach_panel_podcast,
            schedule=table_schedule("coach-panel-podcast#PanelHoldSweep"),
            schedule_input={"sweep_holds": True},
            description="SS-02: retry a soft (quality) Panel HOLD on the current week after the review window",
        )

        wednesday_chronicle = create_platform_lambda(
            self,
            "WednesdayChronicle",
            function_name="wednesday-chronicle",
            handler="emails.wednesday_chronicle_lambda.lambda_handler",
            source_file="lambdas/emails/wednesday_chronicle_lambda.py",
            # #2669: 120 → 300. A representative full generation measured ~102s
            # (Elena + ADR-104 corrective + Margaret + presence gates), and three
            # runs in 21 days hit the 120s wall AFTER the paid model work
            # completed. 300s = the measured pipeline + the persist/render tail
            # with real headroom; the generation cache (chronicle_store, #2669)
            # is the other half — a timeout retry reuses the text it already paid for.
            # #4535: 300 → 900. The Story Desk writes the post AND the episode in one run (desk budget, two writers, a
            # fact read per piece, at most one corrective rewrite each live) — measured 5-12 min per week on the cycle-17
            # rebuild. 900s is the Lambda ceiling; the generation cache keeps a timeout retry free of re-generation.
            timeout_seconds=900,
            memory_mb=256,
            environment={**_email_env, "STORY_DESK": "on", "STORY_DESK_MAX_REWRITES": "1"},
            custom_policies=rp.email_wednesday_chronicle(),
            **shared,
        )

        # #4546 the reply desk: Monday 16:00 UTC (09:00 PT), the week's 3-5 gap questions go to Matthew with Reply-To the
        # SES inbound address; his reply lands as owner voice for Wednesday's chronicle and episode. Never blocks a week.
        add_table_schedule(
            self,
            "StoryQuestionsMonday",
            target=wednesday_chronicle,
            schedule=table_schedule("wednesday-chronicle#StoryQuestionsMonday"),
            schedule_input={"story_questions": True},
            description="#4546: the Story Desk's weekly reply-by-email questions (optional; no reply is a normal week)",
        )

        # #4584 the Tuesday question: ONE fixed question on the same channel and routing token, so his reply lands
        # verbatim in the owner-words store and leads Wednesday's edition. Same target function, same role: no new
        # IAM (it already sends SES and writes the STORYQ# marker for Monday).
        # Clock: its config/schedules.json row = Tuesday 18:00 Pacific wall clock, all year (the platform_timezone,
        # #4284 / ADR-165): 01:00 UTC Wednesday under PDT, 02:00 UTC Wednesday under PST; the sender reads the PT day.
        add_table_schedule(
            self,
            "OwnerWordsQuestionTuesday",
            target=wednesday_chronicle,
            schedule=table_schedule("wednesday-chronicle#OwnerWordsQuestionTuesday"),
            schedule_input={"tuesday_question": True},
            description="#4584: the Tuesday-evening-PT question whose verbatim reply leads Wednesday's edition (optional)",
        )

        create_platform_lambda(
            self,
            "WeeklyPlate",
            function_name="weekly-plate",
            handler="emails.weekly_plate_lambda.lambda_handler",
            source_file="lambdas/emails/weekly_plate_lambda.py",
            timeout_seconds=120,
            memory_mb=512,
            environment=_email_env,
            custom_policies=rp.email_weekly_plate(),
            **shared,
        )

        create_platform_lambda(
            self,
            "MondayCompass",
            function_name="monday-compass",
            handler="emails.monday_compass_lambda.lambda_handler",
            source_file="lambdas/emails/monday_compass_lambda.py",
            timeout_seconds=120,
            memory_mb=512,
            environment=_email_env,
            custom_policies=rp.email_monday_compass(),
            **shared,
        )

        # #4622: the Saturday skipped-habits queue. Saturday 16:00 UTC (fixed, no DST drift —
        # 09:00 PDT). Reads the previous seven Pacific days of stored habitify records and mails
        # the owner ONE list of daily habits still `skipped` (sends nothing on an empty week;
        # every run emits an EMF run record). No AI, no secret: its role is a LeadingKeys-scoped
        # Query on the habitify partition + SES, nothing else.
        create_platform_lambda(
            self,
            "HabitSkipReview",
            function_name="habit-skip-review",
            handler="emails.habit_skip_review_lambda.lambda_handler",
            source_file="lambdas/emails/habit_skip_review_lambda.py",
            timeout_seconds=60,
            memory_mb=256,
            custom_policies=rp.email_habit_skip_review(),
            **shared,
        )

        # Weekly AI review-pack (#1442, QA strategy D3 — the human editorial plane).
        # Sunday 18:00 UTC (fixed, no DST drift) — after the Sunday weekly-digest
        # (16:00 UTC), covering the week just ended. Curates the D2 archive
        # (generated/qa_archive/) into one scannable email; makes NO Bedrock calls,
        # so it carries a minimal read-the-archive + SES role (no ai-keys/Bedrock).
        create_platform_lambda(
            self,
            "AiReviewPack",
            function_name="ai-review-pack",
            handler="emails.ai_review_pack_lambda.lambda_handler",
            source_file="lambdas/emails/ai_review_pack_lambda.py",
            timeout_seconds=120,
            memory_mb=256,
            environment=_email_env,
            custom_policies=rp.email_ai_review_pack(),
            **shared,
        )

        # EXTERNAL_EMAILS_ENABLED kill switch — flip to "true" to resume sending to
        # non-Matthew recipients (Partner, confirmed subscribers). Used by
        # partner-weekly-email, chronicle-email-sender, weekly-signal, between-chronicle.
        # #1951 (owner decision 2026-08-02, recorded on the issue): the three
        # SUBSCRIBER-facing senders (chronicle-email-sender, weekly-signal,
        # between-chronicle) are to be LIFTED to "true" — /subscribe/'s "every
        # Wednesday" promise becomes true rather than being disclosed as paused.
        # That flip is an infra/owner act taken outside this PR (see the PR body);
        # operational/qa_check_subscriber_promise.py (#1951) is the durable guard
        # that fires if the promise and the live switch state ever disagree again,
        # regardless of which direction each is set. partner-weekly-email is a
        # separate, still-open privacy-mode posture (single private recipient, not
        # a subscriber promise) and is unaffected by this decision.
        # The recipient address is PII and lives OUT of the repo: SSM parameter
        # /life-platform/partner-email (created via CLI; on the managed-where
        # ledger). The lambda reads it at runtime with a cached client and falls
        # back to Matthew's own address if the parameter is absent.
        _partner_env = {
            **_email_env,
            "PARTNER_EMAIL_PARAM": "/life-platform/partner-email",
            "EMAIL_SENDER": "awsdev@mattsusername.com",
            "EXTERNAL_EMAILS_ENABLED": "false",
        }
        create_platform_lambda(
            self,
            "PartnerWeeklyEmail",
            function_name="partner-weekly-email",
            handler="emails.partner_email_lambda.lambda_handler",
            source_file="lambdas/emails/partner_email_lambda.py",
            timeout_seconds=90,
            memory_mb=256,
            environment=_partner_env,
            custom_policies=rp.email_partner(),
            **shared,
        )

        # R54: Evening nudge — checks supplements/journal/How We Feel completeness at 8 PM PT
        # its config/schedules.json row = 3:00 AM UTC = 8:00 PM PDT (UTC-7). Adjust after DST ends.
        create_platform_lambda(
            self,
            "EveningNudge",
            function_name="evening-nudge",
            handler="emails.evening_nudge_lambda.lambda_handler",
            source_file="lambdas/emails/evening_nudge_lambda.py",
            timeout_seconds=60,
            memory_mb=256,
            environment=_email_env,
            custom_policies=rp.email_evening_nudge(),
            **shared,
        )

        # #1623: Private milestone digest — a short replyable note to the 5-8 people
        # Matthew chose, only on a durable MILESTONE# announcement, spiral-breaker
        # gated, ledger-spaced (>=10-14 days). Runs daily AFTER the 16:40 UTC
        # milestone sweep; a run with nothing new (or no recipients configured
        # yet) is a logged no-op. its config/schedules.json row = 10:15 AM PDT.
        create_platform_lambda(
            self,
            "MilestoneDigest",
            function_name="milestone-digest",
            handler="emails.milestone_digest_lambda.lambda_handler",
            source_file="lambdas/emails/milestone_digest_lambda.py",
            timeout_seconds=60,
            memory_mb=256,
            environment={**_email_env, "DIGEST_SECRET": "life-platform/digest"},
            custom_policies=rp.email_milestone_digest(),
            **shared,
        )

        # #1382: Coach nudge — "the coach who texts first". Deterministic decision-moment
        # triggers (no dinner log while a nutrition experiment is active, ACWR crossing
        # into an alert band, a verdict resolving tomorrow) fire ONE short coach-voiced
        # email per day at most; Haiku only phrases the precomputed trigger payload.
        # Hourly cron over UTC 15-23 + 0-5 covers the Pacific send window (08:00-19:00 PT,
        # enforced in code — the UTC-fixed cron just provides coverage across DST) AND the
        # +2h outcome-grading pass that runs on every tick (a sent nudge with no graded
        # outcome is a bug — AC3). Budget tier >=2 silences it (budget_guard "coach_nudge").
        create_platform_lambda(
            self,
            "CoachNudge",
            function_name="coach-nudge",
            handler="emails.coach_nudge_lambda.lambda_handler",
            source_file="lambdas/emails/coach_nudge_lambda.py",
            timeout_seconds=120,
            memory_mb=256,
            environment=_email_env,
            custom_policies=rp.email_coach_nudge(),
            **shared,
        )

        # PB-06: Weekly Signal — curated 5-section subscriber email every Sunday 9:30 AM PT.
        # Reads pre-computed data from S3 + DynamoDB — no AI calls.
        # Independent DLQ + alarm. timeout_seconds=300: headroom for rate-limited sends.
        create_platform_lambda(
            self,
            "WeeklySignal",
            function_name="weekly-signal",
            handler="compute.weekly_signal_lambda.lambda_handler",
            source_file="lambdas/compute/weekly_signal_lambda.py",
            # schedule: config/schedules.json (#4284) — Sunday 9:30 AM PT
            timeout_seconds=300,
            memory_mb=256,
            environment={
                "SITE_URL": "https://averagejoematt.com",
                "SEND_RATE_PER_SEC": "14.0",
                "EXTERNAL_EMAILS_ENABLED": "true",  # lifted 2026-08-03 — owner decision on #1951: make the weekly promise true
                "EMAIL_SENDER": SIGNAL_SENDER,  # #3568 — reader mail is From the site domain, not the personal one
            },
            custom_policies=rp.email_weekly_signal(),
            **shared,
        )

        # BS-03: Chronicle Email Sender — delivers Chronicle installment to confirmed subscribers.
        # Fires 10 min after wednesday-chronicle (its config/schedules.json row = 8:00 AM PT).
        # Viktor guard: clean no-op if no installment found this week.
        # Independent DLQ + alarm from wednesday-chronicle.
        # timeout_seconds=300: headroom for ~300 subs at 1/sec rate limit.
        # Bump SEND_RATE_PER_SEC env var after SES production access is granted.
        chronicle_sender = create_platform_lambda(
            self,
            "ChronicleEmailSender",
            function_name="chronicle-email-sender",
            handler="emails.chronicle_email_sender_lambda.lambda_handler",
            source_file="lambdas/emails/chronicle_email_sender_lambda.py",
            timeout_seconds=300,
            memory_mb=256,
            environment={
                "SITE_URL": "https://averagejoematt.com",
                "SEND_RATE_PER_SEC": "14.0",
                "EXTERNAL_EMAILS_ENABLED": "true",  # lifted 2026-08-03 — owner decision on #1951: make the weekly promise true
                "EMAIL_SENDER": CHRONICLE_SENDER,  # #3568 — reader mail is From the site domain, not the personal one
            },
            custom_policies=rp.email_chronicle_sender(),
            **shared,
        )

        # ══════════════════════════════════════════════════════════════
        # #2820: subscriber-promise delivery dead-men (the charter's 5th
        # primitive). "Every Wednesday" / weekly-Sunday are PUBLIC promises, and
        # before this a silent no-send produced zero signal on every channel:
        # the Viktor guard is a clean no-op, DLQ alarms need a crash, and
        # qa_check_subscriber_promise verifies the SWITCH, not delivery. Each
        # sender now emits one LifePlatform/Email datapoint per non-dry-run
        # invocation (value = real SES sends; 1 = sanctioned budget-pause skip,
        # #2490 pattern; 0 = ran-but-unfulfilled), and these page URGENT when
        # the trailing 7 daily Sums are all < 1 — no delivery and no sanctioned
        # pause for a week. Absence is the loudest state: a dead cron emits
        # nothing, and treat_missing=BREACHING catches it.
        #
        # 7 days, not the issue's 8: CloudWatch caps evaluation_periods x period
        # at 604800s (7d, same cap noted in monitoring_stack._alarm). 7 still
        # never false-fires on a healthy weekly cadence — a fixed UTC-day send
        # leaves at most 6 empty daily buckets between sends — and a missed
        # send pages at the next midnight-UTC bucket close, within the week.
        #
        # Deliberately co-located with the senders rather than monitoring_stack
        # (the #2490 serve_stack precedent): the alarm and the code that emits
        # its metric ship in ONE deploy, and monitoring_stack sits at its
        # module-size ratchet where an alarm is the most routine change it takes.
        _chronicle_delivery_heartbeat = cloudwatch.Alarm(
            self,
            "ChronicleDeliveryHeartbeat",
            alarm_name="chronicle-delivery-heartbeat",
            alarm_description=(
                "#2820: no Wednesday chronicle delivery for 7 consecutive days — the subscriber "
                "promise was silently missed. #3865: evaluates ChronicleSent + ChroniclePaused, "
                "because the sanctioned budget pause used to be a `1` on ChronicleSent itself and "
                "a real send to a SINGLE subscriber is also 1 — so a week of budget pauses read "
                "here exactly like a week of successful delivery. The alarm's MEANING is "
                "unchanged (a sanctioned pause still keeps it quiet); the two states are now "
                "separable by anything that reads the metrics. Check wednesday-chronicle "
                "generation, the unapproved-draft queue (chronicle-approve), and "
                "chronicle-email-sender logs."
            ),
            # #3865: SUM of the two, deliberately — NOT `ChronicleSent` alone. Dropping the
            # pause term would page on every sanctioned budget pause (the #2490 emit-and-skip
            # contract), and folding it back into ChronicleSent is the collision this fixes.
            metric=cloudwatch.MathExpression(
                expression="FILL(delivered, 0) + FILL(paused, 0)",
                using_metrics={
                    "delivered": cloudwatch.Metric(
                        namespace="LifePlatform/Email",
                        metric_name="ChronicleSent",
                        period=Duration.seconds(86400),
                        statistic="Sum",
                    ),
                    "paused": cloudwatch.Metric(
                        namespace="LifePlatform/Email",
                        metric_name="ChroniclePaused",
                        period=Duration.seconds(86400),
                        statistic="Sum",
                    ),
                },
                period=Duration.seconds(86400),
            ),
            threshold=1,
            evaluation_periods=7,
            datapoints_to_alarm=7,
            comparison_operator=cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.BREACHING,
        )
        _chronicle_delivery_heartbeat.add_alarm_action(cw_actions.SnsAction(local_alerts_topic))

        _weekly_signal_delivery_heartbeat = cloudwatch.Alarm(
            self,
            "WeeklySignalDeliveryHeartbeat",
            alarm_name="weekly-signal-delivery-heartbeat",
            alarm_description=(
                "#2820: no Sunday Weekly Signal delivery (WeeklySignalSent Sum < 1) for 7 "
                "consecutive days — the subscriber promise was silently missed. Check the "
                "weekly-signal Lambda's schedule and logs."
            ),
            metric=cloudwatch.Metric(
                namespace="LifePlatform/Email",
                metric_name="WeeklySignalSent",
                period=Duration.seconds(86400),
                statistic="Sum",
            ),
            threshold=1,
            evaluation_periods=7,
            datapoints_to_alarm=7,
            comparison_operator=cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.BREACHING,
        )
        _weekly_signal_delivery_heartbeat.add_alarm_action(cw_actions.SnsAction(local_alerts_topic))

        # #398: Between-chronicle note — the machine's mid-gap findings for
        # subscribers, assembled purely from already-computed records (monthly
        # what-changed, graded predictions, stance shifts). Zero AI inference.
        # Sends ONLY when there is real, previously-unsent content (content-hash
        # dedup marker); honors the same EXTERNAL_EMAILS_ENABLED kill switch.
        # Sunday 17:00 UTC — mid-gap between Wednesday chronicles.
        create_platform_lambda(
            self,
            "BetweenChronicle",
            function_name="between-chronicle",
            handler="emails.between_chronicle_lambda.lambda_handler",
            source_file="lambdas/emails/between_chronicle_lambda.py",
            timeout_seconds=300,
            memory_mb=256,
            environment={
                "SITE_URL": "https://averagejoematt.com",
                "SEND_RATE_PER_SEC": "14.0",
                "EXTERNAL_EMAILS_ENABLED": "true",  # lifted 2026-08-03 with the other two subscriber senders (#1951)
                "EMAIL_SENDER": CHRONICLE_SENDER,  # #3568 — reader mail is From the site domain, not the personal one
            },
            custom_policies=rp.email_between_chronicle(),
            **shared,
        )

        # #537: Elena Voss persona state updater — post-PUBLISH Haiku extraction
        # into PERSONA#elena (threads, callbacks ledger, motifs, receipts-gated
        # stance). No schedule — async-invoked from the chronicle publish paths
        # (chronicle-approve's approve click + stale-draft sweep, and
        # wednesday-chronicle's direct-publish branch when PREVIEW_MODE=false).
        create_platform_lambda(
            self,
            "ElenaStateUpdater",
            function_name="elena-state-updater",
            handler="emails.elena_state_updater.lambda_handler",
            source_file="lambdas/emails/elena_state_updater.py",
            timeout_seconds=120,
            memory_mb=256,
            custom_policies=rp.email_elena_state_updater(),
            **shared,
        )

        # FEAT-12: Chronicle Approve Lambda — one-click approve/reject for Chronicle drafts.
        # Invoked via Lambda Function URL embedded in the preview email.
        # No EventBridge schedule — triggered only by Matthew clicking the preview email link.
        # approve → writes pre-built S3 artifacts, invalidates CF, invokes chronicle-email-sender
        # + elena-state-updater (#537). request_changes → marks DDB status, no publish.
        chronicle_approve = create_platform_lambda(
            self,
            "ChronicleApprove",
            function_name="chronicle-approve",
            handler="emails.chronicle_approve_lambda.lambda_handler",
            source_file="lambdas/emails/chronicle_approve_lambda.py",
            timeout_seconds=60,
            memory_mb=256,
            # SS-01: a daily sweep HOLDS and pages on any draft unapproved past the review window
            # (CHRONICLE_AUTOPUBLISH_HOURS); it never publishes (owner ruling 2026-11-13: elapsed time is not consent).
            # The scheduled invoke arrives as source=aws.events → handled as a sweep.
            # schedule: config/schedules.json (#4284) — daily 10:00 AM PT
            environment={
                "CF_DIST_ID": CF_DIST_ID,
                "CHRONICLE_EMAIL_SENDER_ARN": chronicle_sender.function_arn,
                "CHRONICLE_AUTOPUBLISH_HOURS": "48",  # page on a draft unapproved for this long…
                "CHRONICLE_AUTOPUBLISH_MAX_DAYS": "10",  # …until it is this old (the heartbeat alarm still pages after)
            },
            custom_policies=rp.email_chronicle_approve(),
            **shared,
        )
        approve_url_obj = chronicle_approve.add_function_url(
            auth_type=_lambda.FunctionUrlAuthType.NONE,
        )
        cdk.CfnOutput(
            self,
            "ChronicleApproveFunctionUrl",
            value=approve_url_obj.url,
            description="Lambda Function URL for chronicle-approve (FEAT-12 preview workflow)",
        )

        # Update wednesday-chronicle to know the approve Lambda URL.
        # PREVIEW_MODE defaults to 'true'; set to 'false' in CDK context to disable preview.
        _preview_mode = self.node.try_get_context("chronicle_preview_mode") or "true"
        wednesday_chronicle.add_environment("PREVIEW_MODE", _preview_mode)
        wednesday_chronicle.add_environment("APPROVE_LAMBDA_URL", approve_url_obj.url)

        # ── Subscriber Onboarding — daily (Day 2 bridge email for new subscribers)
        subscriber_onboarding_fn = create_platform_lambda(
            self,
            "SubscriberOnboarding",
            function_name="subscriber-onboarding",
            source_file="lambdas/web/subscriber_onboarding_lambda.py",
            handler="web.subscriber_onboarding_lambda.lambda_handler",
            # schedule: config/schedules.json (#4284) — 10:05 AM PT daily (staggered from daily-brief)
            timeout_seconds=120,
            memory_mb=256,
            # #3568: onboarding is reader mail — From the site domain.
            environment={**_email_env, "EMAIL_SENDER": TRANSACTIONAL_SENDER},
            custom_policies=rp.subscriber_onboarding(),
            **shared,
        )
        # #5543 (owner approval 2026-11-29): an explicit deny of every partition outside the subscriber list, on the
        # table and its indexes — whatever a future allow statement on this role grants. Beside the role rather than
        # in rp.subscriber_onboarding() because the policy-enumeration test stubs do not model iam.Effect.
        subscriber_onboarding_fn.role.add_to_principal_policy(
            iam.PolicyStatement(
                sid="DenyOtherPartitions",
                effect=iam.Effect.DENY,
                actions=["dynamodb:*"],
                resources=[
                    f"arn:aws:dynamodb:{REGION}:{ACCT}:table/{TABLE_NAME}",
                    f"arn:aws:dynamodb:{REGION}:{ACCT}:table/{TABLE_NAME}/index/*",
                ],
                conditions={"ForAnyValue:StringNotLike": {"dynamodb:LeadingKeys": list(SUBSCRIBER_ONBOARDING_PARTITIONS)}},
            )
        )
