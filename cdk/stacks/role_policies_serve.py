"""role_policies_serve.py — Serving-path + adopted-Lambda IAM policies (#2604 extraction).

Holds the public serving roles (`site_api`, `site_api_ai`, `mcp_server`,
`og_image`), the Hevy routine jobs, the R19 Phase-6 adopted Lambdas and the
Telegram coach pair. Re-exported by `role_policies.py`.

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
    DLQ_ARN,
    KMS_KEY_ARN,
    NS_AI,
    NS_COMPUTE,
    NS_HEVY_ROUTINE,
    NS_INGEST_LIVENESS,
    NS_INGEST_SHARED,
    NS_PIPELINE,
    NS_PREDICTIONS,
    NS_TELEGRAM,
    REGION,
    SES_IDENTITY,
    SES_SITE_IDENTITY,
    TABLE_ARN,
    _bedrock_statement,
    _bedrock_telemetry_statement,
    _charter_twin_list,
    _put_metric_data_statement,
    _s3,
    _secret_arn,
)

# #5512: the account's one CloudTrail trail (setup/setup_cloudtrail.sh; outside CDK).
CLOUDTRAIL_TRAIL_NAME = "life-platform-trail"
CLOUDTRAIL_TRAIL_ARN = f"arn:aws:cloudtrail:{REGION}:{ACCT}:trail/{CLOUDTRAIL_TRAIL_NAME}"

# ── #5543: the partitions each public serving role may READ (dynamodb:LeadingKeys) ─────────
# Before #5543 the three roles below read GetItem/Query on the WHOLE table, so privacy rested
# on lambdas/privacy/field_tiers.py alone and a code bug in a public Lambda could read any
# partition. These are the allowlists, derived two ways and held by
# tests/test_site_api_write_scope.py:
#   1. statically — every registered partition family (phase_taxonomy.classify) and every
#      USER#… key shape named anywhere in the Lambda's import closure must be covered;
#   2. empirically — a read-only replay of every GET route against the live table on
#      2026-11-15 (~375 requests, 115 distinct partitions) recorded the families listed.
# Granularity is the FAMILY, on purpose: the site legitimately reads ~85 of the ~115 owner
# source partitions (sensitive ones included, gated by field_tiers), so a per-source list
# would add an under-grant risk for little protection. What these lists DO keep out is every
# partition no public route reads: PERSONA#, NARRATIVE#, SYSTEM#, SUBSCRIBE#, CACHE#,
# COACHSIM#, PULSE, EVALRET#, PROGRESS_LINK#, and any family added later.
SITE_API_READ_PARTITIONS = (
    "USER#matthew",  # the profile row (PROFILE#v1)
    "USER#matthew#SOURCE#*",  # every owner source partition; field_tiers is the per-field gate
    "USER#matthew#ROUTINE#*",  # /api/routine, /api/protocols (training/routine_repo)
    "USER#system",  # ingest_health liveness sentinels (/api/source_freshness)
    "COACH#*",
    "ENSEMBLE#*",
    "EVALUATOR#*",  # coach_prediction grade summary
    "VOICEFIDELITY#*",
    "READING#*",
    "BOOK#*",
    "BROADCAST_ORIGIN#*",  # the social membrane
    "VOTES#*",
    "RATE#*",
    "COHORT#*",
    "EXPERIMENT_FOLLOWS",
    "CHALLENGE_FOLLOWS",
    "CHALLENGE_CHECKINS#*",  # reader "doing this too" partitions (common.challenge_checkins, #6087)
    "READERCALL#*",  # reader calls (web.reader_call_rules, #6114)
)
# The GSI half: for a Query on an index, LeadingKeys is the INDEX partition key. GSI2 is the
# reading state/time index (reading/reading_keys.py); GSI1 (RECALL_DUE, private recall
# prompts) is deliberately absent — no public route reads it.
SITE_API_INDEX_READ_PARTITIONS = (
    "READING_STATUS#*",
    "READING_SESSION",
)
SITE_API_AI_READ_PARTITIONS = (
    "USER#matthew",
    "USER#matthew#SOURCE#*",
    "USER#matthew#ROUTINE#*",  # training/routine_repo is in this Lambda's closure too
    "COACH#*",
    "ENSEMBLE#*",
    "BOARDSESS#*",  # #546 board follow-up sessions
    "RATE#*",
    "BROADCAST_ORIGIN#*",
)
# The viewer renders one page from three partitions (its docstring); nothing else.
PROGRESS_VIEWER_READ_PARTITIONS = (
    "USER#matthew#SOURCE#progress_photos",
    "USER#matthew#SOURCE#withings",
    "USER#matthew#SOURCE#measurements",
)


#: #5513 (b): the food-delivery ingestion role's one partition.
FOOD_DELIVERY_PARTITIONS = ("USER#matthew#SOURCE#food_delivery",)

#: #5543: the signup role's one partition (the subscriber list).
SUBSCRIBER_ONBOARDING_PARTITIONS = ("USER#matthew#SOURCE#subscribers",)


def _leading_keys(partitions: tuple) -> dict:
    """The one condition shape every scoped DynamoDB statement in this module uses."""
    return {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": list(partitions)}}


def site_api() -> list[iam.PolicyStatement]:
    """Site API Lambda: read access + limited writes for public interaction endpoints.

    Serves averagejoematt.com real-time data endpoints.
    GET endpoints are read-only. POST endpoints (vote, follow, checkin, nudge,
    submit_finding) perform targeted DDB writes to specific partitions.
    Yael directive: never expose MCP endpoint publicly — this is a
    separate, minimal-permission Lambda.
    WEB-WCT: Added S3 site/config/* read for /api/current_challenge endpoint.
    R17-04 gave this role a dedicated Anthropic key secret; #6351 removed the grant with its last reader (Bedrock/IAM, ADR-062).
    BL-02: Added S3 dashboard/* and generated/* read for /api/labs (clinical.json) and health check (public_stats.json).
    BL-02: Added S3 findings/* write for /api/submit_finding (generated/ until #3559; reader_input/ since).
    #1781: codified 3 permissions that were live-only (out-of-band console grants,
    never in CDK) since the status/observatory page shipped — docs/audits/
    AUDIT_2026-03-30_security.md documented them as intentional exceptions but they
    were never folded into role_policies.py, so the drift sentinel flagged all three
    as MODIFIED every week. site_api_intelligence.py actually calls all three APIs
    (DLQ depth, cost tracking, alarm overlay on the observatory/status surface):
      - ce:GetCostAndUsage (Cost Explorer has no resource-level scoping)
      - cloudwatch:DescribeAlarms (CloudWatch alarm APIs have no resource-level scoping)
      - sqs:GetQueueAttributes, scoped to the ingestion DLQ
    """
    return [
        iam.PolicyStatement(
            sid="DynamoDBRead",
            actions=["dynamodb:GetItem", "dynamodb:Query"],
            resources=[TABLE_ARN],
            conditions=_leading_keys(SITE_API_READ_PARTITIONS),  # #5543
        ),
        iam.PolicyStatement(
            # ADR-097: the public /api/reading_shelf + /api/reading_overview endpoints query
            # GSI2. #5543: split from the table statement so each carries its own key scope.
            sid="DynamoDBIndexRead",
            actions=["dynamodb:Query"],
            resources=[f"{TABLE_ARN}/index/*"],
            conditions=_leading_keys(SITE_API_INDEX_READ_PARTITIONS),
        ),
        iam.PolicyStatement(
            # SEC-01 (AUDIT 2026-06-30): the public site-api write was unconditioned on
            # the WHOLE table. Scope it to the exact interactive partitions the code
            # writes (votes, follows, reader challenge check-ins, experiment suggestions, and
            # the shared rate limiter), mirroring site_api_ai's RATE#* LeadingKeys.
            # tests/test_site_api_write_scope.py greps the site-api code and FAILS if a
            # new write partition appears that isn't covered here — keep them in lockstep.
            sid="DynamoDBWrite",
            actions=["dynamodb:PutItem", "dynamodb:UpdateItem"],
            resources=[TABLE_ARN],
            conditions={
                "ForAllValues:StringLike": {
                    "dynamodb:LeadingKeys": [
                        "VOTES#*",  # experiment/challenge/predict votes + their per-IP rate limits
                        "EXPERIMENT_FOLLOWS",  # experiment follows
                        "CHALLENGE_FOLLOWS",  # challenge follows
                        "RATE#*",  # shared rate_limiter.py (per-endpoint per-IP counters)
                        "USER#matthew#SOURCE#experiment_suggestions",  # reader experiment suggestions
                        "USER#matthew#SOURCE#reader_feedback",  # #4182: /api/page_feedback two-question reader door
                        "USER#matthew#SOURCE#morning_note",  # #4189: /api/morning_note — the owner's four words (owner-token write)
                        # #6087: NOT USER#matthew#SOURCE#challenges — the owner's challenge record is written only
                        # by the MCP tool log_challenge_checkin. A reader's check-in lands in its own partition:
                        "CHALLENGE_CHECKINS#*",  # reader challenge check-ins (common/challenge_checkins.py)
                        "USER#matthew#SOURCE#evening_ritual",  # #769 (ADR-124): one-tap ritual taps
                        "COHORT#*",  # #1394 (epic #1366): anonymous cohort-strip submissions (COHORT#<metric>#<week>)
                        "READERCALL#*",  # #6088: a reader's call beside a coach's call — TAP# dedup + TALLY# counters, DARK
                        # #6175 (OWNER-REQUIRED, additive): the Morning Brief trial's answer door spends a TOKEN# row and
                        # stamps the answer on its SEND# row — POST only, behind a one-use 256-bit token.
                        "USER#matthew#SOURCE#brief_trial",
                    ],
                },
            },
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="S3SiteConfigRead",
            actions=["s3:GetObject"],
            resources=[
                f"{BUCKET_ARN}/site/config/*",
                f"{BUCKET_ARN}/config/*",
                f"{BUCKET_ARN}/dashboard/*",
                f"{BUCKET_ARN}/generated/*",
            ],
        ),
        _charter_twin_list(),  # #5220: site-api still logged `not read (AccessDenied)` on 2026-10-24 — config/* GET without the prefix list
        iam.PolicyStatement(
            sid="S3FindingsWrite",
            actions=["s3:PutObject"],
            # reader_input/findings/* — /api/submit_finding (reader correlation findings)
            # reader_input/board_questions/* — /api/board_question (reader questions for the AI board)
            # Both are moderation queues Matthew reviews; capture only, never auto-published.
            # #3559 (SEC-1): moved OFF generated/*, whose bucket-policy statement grants anonymous
            # GetObject — the records carry a reader's email + ip_hash. The prefix leaf names are
            # web/site_api_capture_store.CAPTURE_DOORS; tests/test_reader_input_prefix_3559.py
            # holds this grant to that seam. The old generated/* grant is deliberately NOT kept:
            # the code no longer writes there and a residual PutObject is the next leak's seam.
            resources=[
                f"{BUCKET_ARN}/reader_input/findings/*",
                f"{BUCKET_ARN}/reader_input/board_questions/*",
            ],
        ),
        iam.PolicyStatement(
            sid="SubscriberTokenSecret",  # #106 (2026-05-30): HMAC signing key for subscriber tokens.
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/subscriber-token-secret")],
        ),
        iam.PolicyStatement(
            sid="IpHashSalt",  # #3620 (security ROW4): salt for the reader ip_hash on every engagement door.
            # site_api_social_engage._salted_ip_hash reads this through common/secret_cache (15 min TTL).
            # Without the grant the doors answer 503 by design — fail-closed, never an unsalted digest —
            # so this statement and the secret itself are both load-bearing for /api/nudge,
            # /api/submit_finding, /api/board_question, /api/predict, /api/ritual_log and
            # /api/verify_subscriber.
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/ip-hash-salt")],
        ),
        iam.PolicyStatement(
            sid="RitualTokenSecret",  # #769 (ADR-124): HMAC signing key for evening-ritual one-tap links.
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/ritual-token-secret")],
        ),
        # Inference receipt (2026-06-13): read-only token metrics + budget tier.
        # CloudWatch read APIs don't support resource-level scoping.
        # #1911: GetMetricData added — the receipt now batches its ~62 per-metric reads
        # into ONE call. The serial GetMetricStatistics fan-out ran 11-15s under
        # CloudWatch throttling and auto-rolled-back two correct deploys. Still
        # read-only, and GetMetricStatistics stays granted (other reads use it).
        iam.PolicyStatement(
            sid="InferenceReceiptMetrics",
            actions=["cloudwatch:GetMetricData", "cloudwatch:GetMetricStatistics", "cloudwatch:ListMetrics"],
            resources=["*"],
        ),
        iam.PolicyStatement(
            sid="BudgetTierRead",
            actions=["ssm:GetParameter"],
            resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier"],
        ),
        # #6114: the reader-call door's runtime kill switch (web/site_api_reader_call.SWITCH_PARAM). Read-only, one
        # parameter; the door fails CLOSED when this read is denied or the parameter is missing.
        iam.PolicyStatement(
            sid="ReaderCallSwitchRead",
            actions=["ssm:GetParameter"],
            resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/reader-call"],
        ),
        # #1371 follow-up: /api/source_freshness stamps carried/carried_from_cycle
        # provenance from the experiment-cycle param; without this read the payload
        # fail-softs to experiment.cycle=null and chips say "a previous attempt".
        iam.PolicyStatement(
            sid="ExperimentCycleRead",
            actions=["ssm:GetParameter"],
            resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
        ),
        # #1781: the three status/observatory-page permissions above (docstring) —
        # codifying the live out-of-band grants that site_api_intelligence.py has
        # actually relied on since the page shipped.
        iam.PolicyStatement(
            sid="CostExplorerRead",
            actions=["ce:GetCostAndUsage"],
            resources=["*"],  # Cost Explorer has no resource-level scoping
        ),
        iam.PolicyStatement(
            sid="CloudWatchAlarmRead",
            actions=["cloudwatch:DescribeAlarms"],
            resources=["*"],  # CloudWatch alarm APIs have no resource-level scoping
        ),
        iam.PolicyStatement(
            sid="SqsDlqRead",
            actions=["sqs:GetQueueAttributes"],
            resources=[DLQ_ARN],
        ),
    ]


def progress_viewer() -> list[iam.PolicyStatement]:
    """Progress-photo viewer Lambda (#3760, epic #3743) — the ONE role that may read the photos.

    Deliberately NOT folded into `site_api()`. #3757 ruled that no `site_api*` role may name
    `raw/` at all, and `tests/test_progress_photos_registration_3757.py` enforces it: the
    public read path answers ~134 anonymous endpoints, and giving it `GetObject` on the raw
    zone would make every one of those endpoints a potential path to a body photograph. The
    honest way past a gate that says no is a narrower principal, not a wider gate.

    Four statements, and each one is the minimum that makes a page render:

      * **DDB read** — the photo index (`USER#matthew#SOURCE#progress_photos`), plus the
        `withings` and `measurements` partitions the weight/tape figures come from. Read-only,
        and since #5543 LeadingKeys-scoped to exactly those three.
      * **DDB write, LeadingKeys `PROGRESS_LINK#*`** — the one-time link nonce, and nothing
        else on the table. This single conditional put is what makes a link single-use; the
        rows are TTL'd auth exhaust (SYSTEM_STATE in `phase_taxonomy`).
      * **S3 GetObject on the photo prefix** — for PRESIGNING. No `ListBucket` (the DDB index
        is the enumeration; a list grant would let a bug walk the prefix), no Put, no Delete.
        `telegram_worker` holds the matching PutObject and neither role holds both.
      * **The signing secret** — its own key, never the subscriber/ritual one.

    No Bedrock, no SSM, no CloudWatch reads, no cost APIs: this function renders one page.
    """
    return [
        iam.PolicyStatement(
            sid="DynamoDBRead",
            actions=["dynamodb:GetItem", "dynamodb:Query"],
            resources=[TABLE_ARN],
            conditions=_leading_keys(PROGRESS_VIEWER_READ_PARTITIONS),  # #5543: the three partitions above
        ),
        iam.PolicyStatement(
            sid="DynamoDBLinkNonceWrite",
            actions=["dynamodb:PutItem"],
            resources=[TABLE_ARN],
            conditions={
                "ForAllValues:StringLike": {
                    "dynamodb:LeadingKeys": ["PROGRESS_LINK#*"],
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
            resources=[f"{BUCKET_ARN}/raw/matthew/progress_photos/*"],
        ),
        iam.PolicyStatement(
            sid="ProgressPhotoSigningSecret",
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/progress-photos-signing")],
        ),
    ]


def site_api_ai() -> list[iam.PolicyStatement]:
    """Site API AI Lambda: read-only DDB + S3 config + Secrets Manager for AI endpoints.

    Handles /api/ask and /api/board_ask only. Separated from site_api() to isolate
    AI endpoint concurrency from data endpoints (ADR-036 fix).
    Phase 2.1 (2026-05-16): added scoped DDB write to RATE#* partition for
    DynamoDB-backed rate limiting (replaces in-memory dict that didn't survive
    warm-container distribution). Write scope enforced via dynamodb:LeadingKeys.
    """
    return [
        iam.PolicyStatement(
            sid="DynamoDBRead",
            actions=["dynamodb:GetItem", "dynamodb:Query"],
            resources=[TABLE_ARN],
            conditions=_leading_keys(SITE_API_AI_READ_PARTITIONS),  # #5543
        ),
        iam.PolicyStatement(
            sid="DynamoDBRateLimit",
            actions=["dynamodb:UpdateItem"],
            resources=[TABLE_ARN],
            conditions={
                "ForAllValues:StringLike": {
                    "dynamodb:LeadingKeys": ["RATE#*"],
                },
            },
        ),
        # #531: board_ask episodic write-back — a coach's public answer enters its
        # own memory (PK=COACH#{id}, SK=INTERACTION#...). PutItem only (no
        # UpdateItem): the code writes content-addressed interaction records and
        # must never be able to mutate STANCE#/COMPRESSED#/OUTPUT# in place.
        iam.PolicyStatement(
            sid="DynamoDBCoachInteractionWrite",
            actions=["dynamodb:PutItem"],
            resources=[TABLE_ARN],
            conditions={
                "ForAllValues:StringLike": {
                    "dynamodb:LeadingKeys": ["COACH#*"],
                },
            },
        ),
        # #812/#744: eval retention — when the board_ask ADR-104 gate fires, the
        # flagged draft + findings + disposition are persisted as eval data
        # (lambdas/eval_retention.py, pk EVALRET#board_ask). PutItem only, scoped
        # to that one partition; the write is fail-soft in code either way.
        iam.PolicyStatement(
            sid="DynamoDBEvalRetentionWrite",
            actions=["dynamodb:PutItem"],
            resources=[TABLE_ARN],
            conditions={
                "ForAllValues:StringLike": {
                    "dynamodb:LeadingKeys": ["EVALRET#*"],
                },
            },
        ),
        # #546: short-lived board follow-up sessions (opaque token, TTL ≤ 1h, no
        # PII). PutItem mints a thread; UpdateItem appends a follow-up turn +
        # bumps the counter under the atomic ≤3 cap. Scoped to the BOARDSESS#*
        # partition via LeadingKeys so this role can only touch session records.
        iam.PolicyStatement(
            sid="DynamoDBBoardSessionWrite",
            actions=["dynamodb:PutItem", "dynamodb:UpdateItem"],
            resources=[TABLE_ARN],
            conditions={
                "ForAllValues:StringLike": {
                    "dynamodb:LeadingKeys": ["BOARDSESS#*"],
                },
            },
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="S3ConfigRead",
            actions=["s3:GetObject"],
            resources=[f"{BUCKET_ARN}/config/*", f"{BUCKET_ARN}/site/config/*"],
        ),
        _charter_twin_list(),
        # #2824: board_ask's write-back (_write_board_interaction) stamps each stored
        # COACH#/INTERACTION# row through phase_taxonomy.experiment_stamp() ->
        # coach_checkin.read_cycle(). This role carried NO SSM statement at all (site_api()
        # has held one since #1371), so the stamp fail-softed to no cycle and the reader-
        # facing board's episodic memory landed unattributable to an experiment generation.
        iam.PolicyStatement(
            sid="ExperimentCycleRead",
            actions=["ssm:GetParameter"],
            resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
        ),
        # #1441: generation-time AI-surface archive — every published board answer
        # is copied to generated/qa_archive/text/ (fail-soft in code). PutObject only,
        # scoped to the one archive prefix; this role stays read-only everywhere
        # else in S3.
        iam.PolicyStatement(
            sid="QaArchiveWrite",
            actions=["s3:PutObject"],
            resources=[f"{BUCKET_ARN}/generated/qa_archive/text/*"],
        ),
        iam.PolicyStatement(
            sid="SubscriberTokenSecret",  # #106 (2026-05-30): HMAC signing key for subscriber tokens.
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/subscriber-token-secret")],
        ),
        iam.PolicyStatement(
            sid="IpHashSalt",  # #3620 (security ROW4): the repo-wide grep sweep found /api/ask,
            # /api/explain and /api/board_ask (+ its follow-up path) each keying their rate
            # limiter — and board_ask's session store — on the SAME unsalted digest the
            # site_api() role's IpHashSalt statement already fixed on the OTHER role. Fail-
            # closed by construction (common.client_ip.salted_ip_hash): without this grant
            # all three doors answer 503 rather than write/compare an unsalted digest.
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/ip-hash-salt")],
        ),
        # #968 -> #3414: the coach-voiced board answers run the ADR-108 quality
        # gate (the same coach-quality-gate lambda the daily brief enforces).
        # #3413 removed the #968 SYNCHRONOUS reader-path invoke; the grant now
        # backs the #3414 fire-and-forget Event invoke (web/board_verdict_observer
        # — observe-only, verdict captured callee-side). Fail-soft in code — but
        # without this grant every observe would log AccessDeniedException and
        # the board's voice-fidelity rate would silently stay unmeasured (the
        # daily-brief role hit that exact failure mode 2026-05-24).
        iam.PolicyStatement(
            sid="CoachQualityGateInvoke",
            actions=["lambda:InvokeFunction"],
            resources=[f"arn:aws:lambda:{REGION}:{ACCT}:function:coach-quality-gate"],
        ),
        _bedrock_statement(),  # ADR-062: /api/ask + /api/board_ask now use Bedrock
        # #1196: site_api_ai_lambda._emit_ai_token_metrics() emits AnthropicInput/
        # OutputTokens (+ cache tokens) to LifePlatform/AI on every /api/ask +
        # /api/board_ask call. Fail-soft (caught as WARNING at
        # site_api_ai_lambda.py:119) — so without this grant the emit fails
        # AccessDenied and the reader-facing AI token/cost telemetry is silently
        # dropped. Same class as coach_state_updater / coach_prediction_evaluator;
        # surfaced by the test_put_metric_data_grant_lockstep gate. PutMetricData
        # only accepts "*".
        _put_metric_data_statement("CloudWatchMetrics", NS_AI, NS_COMPUTE),  # #5545
    ]


# ═════════════════════════════════════════════════════════════════════════
# MCP STACK — 1 Lambda
# ═════════════════════════════════════════════════════════════════════════

_COVER_PIPELINE_ARN = f"arn:aws:lambda:{REGION}:{ACCT}:function:reading-cover-pipeline"


def mcp_server(*, serves_requests: bool = True) -> list[iam.PolicyStatement]:
    """MCP server: DDB read/write (cache), S3 read (config + CGM only), secrets, no full-bucket access.

    #5513 (g), owner ruling 2026-12-13: ONE policy function for both MCP roles, split on the two
    secrets only one of them reads.
      - `serves_requests=True` (life-platform-mcp, the default): + life-platform/mcp-api-key. Only
        the transport auth in mcp/handler.py reads it (bridge x-api-key, static Bearer, /authorize
        passcode + remembered-browser cookie, the /token refresh-token HMAC).
      - `serves_requests=False` (life-platform-mcp-warmer): + life-platform/habitify. Only the
        nightly pre-draft's titration leg (health/band_description.sync) reads it, and
        mcp/invoke_gate.py refuses that job anywhere but the warmer.
    Both keep todoist and hevy-write. A role-scoped pin: tests/test_mcp_warmer_secret_swap_5513.py.

    S3 tightened from BUCKET_ARN/* → explicit prefixes only (Yael, item 5, v3.7.27):
      - config/*                      board personas, character config, profile
      - raw/matthew/cgm_readings/*    5-min glucose readings for CGM tools
    ListBucket scoped to cgm_readings prefix only.

    ADR-066 (2026-05-31): Hevy routine write-loop adds the hevy-write secret +
    the hevy/* SSM params for the `manage_hevy_routine` fat tool's commit and
    dry-run actions.
    """
    return [
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:BatchGetItem"],
            resources=[TABLE_ARN, f"{TABLE_ARN}/index/*"],
        ),
        iam.PolicyStatement(
            # Scoped delete (2026-06-19, Yael): manage_meals.regroup_day prunes stale
            # MEAL#NN ordinals from the derived meal projection. DeleteItem is restricted
            # to the macrofactor_meals partition via dynamodb:LeadingKeys, so this
            # LLM-facing role can NEVER delete raw health data — even though it's a
            # single-table store (the no-write-to-raw test is code, not an IAM boundary;
            # this is the boundary). Mirrors the site_api_ai RATE#* LeadingKeys scoping.
            sid="DynamoDBMealPrune",
            actions=["dynamodb:DeleteItem"],
            resources=[TABLE_ARN],
            conditions={
                "ForAllValues:StringEquals": {
                    "dynamodb:LeadingKeys": ["USER#matthew#SOURCE#macrofactor_meals"],
                },
            },
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="S3Read",
            # #1690 (epic #1687): + generated/qa_archive/text/* — the log_coach_correction
            # tool resolves a review-pack #N back to the archived generation it numbered,
            # reading the D2 archive exactly as the weekly pack does (GetObject on the text
            # leg; the scoped ListBucket for it is QaArchiveList below).
            actions=["s3:GetObject"],
            resources=_s3("config/*", "raw/matthew/cgm_readings/*", "generated/qa_archive/text/*"),
        ),
        iam.PolicyStatement(
            # #5009: get_data_freshness (mcp/tools_labs.py) runs the same output-artifact
            # check as the freshness-checker Lambda, from THIS role. The grant existed only
            # on the checker's role (role_policies_operational.py), so the MCP tool read
            # `unknown` / AccessDenied. One exact key, read-only (HeadObject + GetObject
            # are both authorized by s3:GetObject) — never the prefix.
            sid="S3ReadMemoryBackupHeartbeat",
            actions=["s3:GetObject"],
            resources=_s3("claude-memory-backup/_backup_heartbeat.json"),
        ),
        _charter_twin_list(),
        iam.PolicyStatement(
            sid="S3ListCGM",
            # Scoped list for fasting_glucose_validation tool (paginates raw/matthew/cgm_readings/)
            actions=["s3:ListBucket"],
            resources=[BUCKET_ARN],
            conditions={"StringLike": {"s3:prefix": ["raw/matthew/cgm_readings/*"]}},
        ),
        iam.PolicyStatement(
            sid="QaArchiveList",
            # #1690: log_coach_correction lists the review-pack week's archived generations
            # (qa_archive.list_day) to number them — the same scoped listing the
            # email_ai_review_pack role uses.
            actions=["s3:ListBucket"],
            resources=[BUCKET_ARN],
            conditions={"StringLike": {"s3:prefix": ["generated/qa_archive/text/*"]}},
        ),
        iam.PolicyStatement(
            sid="S3Write",
            # #728: generated/experiments/prereg/* — create_experiment freezes the
            # pre-registration artifact (public, timestamped, immutable-by-contract).
            # Write-only; the delete-protection bucket policy still applies to generated/*.
            # #753: mcp-audit/* — the write-audit trail (mcp/audit.py) appends one JSON
            # record per mutating tool call. PutObject only, no Delete — combined with
            # the bucket-policy Deny (deploy/bucket_policy.json) the prefix is append-only.
            actions=["s3:PutObject"],
            resources=_s3("config/*", "generated/experiments/prereg/*", "mcp-audit/*"),
        ),
        iam.PolicyStatement(
            sid="Secrets",
            actions=["secretsmanager:GetSecretValue"],
            # #5513 (g): `exact=True` (`name-??????`) — this secret only, never a `name*` sibling (#6350).
            resources=[
                # The transport auth key — request-serving role only (#5513 g; see the docstring).
                *([_secret_arn("life-platform/mcp-api-key", exact=True)] if serves_requests else []),
                # TD-23 (2026-05-02): MCP write tools for Todoist read this secret
                # via mcp/tools_todoist.py:22. Without it, all create/update/close
                # Todoist tools fail with AccessDeniedException.
                _secret_arn("life-platform/todoist", exact=True),
                # ADR-066: manage_hevy_routine commits/dry-runs through the write secret.
                # Distinct from life-platform/hevy (read) per Yael bundling rule.
                _secret_arn("life-platform/hevy-write", exact=True),
            ],
        ),
        *(
            []
            if serves_requests
            else [
                iam.PolicyStatement(
                    # #5099: the weekly titration leg (mcp/titration_leg.py, run by the nightly pre-draft on the
                    # WARMER role — `serves_requests=False`; mcp/invoke_gate.py refuses the job on the server)
                    # rewrites the Habitify calorie-band habit's description when the band moves
                    # (health/band_description.py). Read-only; the secret holds the v1 ingestion key and the v2
                    # key, the leg reads the v2 field only. #5513 (g): warmer role only.
                    sid="HabitifyBandDescription",
                    actions=["secretsmanager:GetSecretValue"],
                    resources=[_secret_arn("life-platform/habitify", exact=True)],
                )
            ]
        ),
        iam.PolicyStatement(
            sid="HevySsmParams",
            # ADR-066: cron + add-load gates read from SSM.
            # #915: + experiment-cycle — coach check-in records are stamped with
            # the current cycle at write time (ADR-077 navigability; fail-soft
            # in code, so the stamp is simply absent until this deploys).
            actions=["ssm:GetParameter"],
            resources=[
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/hevy/cron_enabled",
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/hevy/autoreg_add_load_enabled",
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle",
                # #5080: the nightly pre-draft's plan-source switch (`v04 | charter`). Read-only; the parameter itself is
                # NOT CDK-owned (a deploy would re-assert its value and undo a revert) and its absence means `charter`.
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/training-plan-source",
            ],
        ),
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
        iam.PolicyStatement(
            # ADR-097: manage_reading add_book fire-and-forget invokes the reading
            # cover pipeline so a new book gets a cover. Scoped to that one function.
            sid="ReadingCoverInvoke",
            actions=["lambda:InvokeFunction"],
            resources=[_COVER_PIPELINE_ARN],
        ),
        # ADR-097: the reading LLM features run IN the MCP lambda — book enrichment,
        # the onboarding taste synthesis, recall gist scoring, and Constellation idea
        # extraction all go through bedrock_client (budget-guarded). Without this they
        # fail-soft to empty (un-tagged books, no taste hypothesis). Same scoped grant
        # every AI-calling role gets (ADR-062).
        _bedrock_statement(),
        # #4439: invoke implies record (#3563) — without it every MCP Bedrock call's
        # EstimatedCostUSD is dropped AccessDenied and the cost governor never sees it.
        _bedrock_telemetry_statement(),
        # #5545: the namespaces the MCP bundle reaches besides LifePlatform/AI. It is the widest
        # closure in the fleet because the surface waiter runs the site-api handlers in-process
        # (#4774): Budget via site_api_budget -> cost_governor_lambda (DevSessionSpendMTD),
        # Predictions via dispute_docket -> coach_prediction_evaluator, DynamoDB/OAuth via the
        # ingestion framework, Compute via compute_metadata. #5905: NOT Budget — site_api_budget imports
        # constants from cost_governor_lambda, whose Budget emitters run only from its own lambda_handler.
        _put_metric_data_statement("SharedModuleMetrics", NS_COMPUTE, NS_PREDICTIONS, *NS_INGEST_SHARED),
        # #4774: the surface waiter (mcp/tools_surfaces._dispatch) runs the site-api
        # handlers IN-PROCESS, so they execute under THIS role, not site_api()'s. With no
        # CloudWatch read here, get_platform_cost's inference_receipt 503'd on
        # ListMetrics AccessDenied (live 2026-10-10T05:38:49Z), and the receipts envelope
        # silently lost its history + typical day on GetMetricStatistics. These are the
        # CloudWatch reads lambdas/web/ makes (site_api_budget, site_api_status), derived
        # by tests/test_mcp_role_cloudwatch_reads_4774.py. Read-only; CloudWatch read
        # APIs have no resource-level scoping, same as site_api()'s InferenceReceiptMetrics.
        iam.PolicyStatement(
            sid="SurfaceWaiterCloudWatchRead",
            actions=[
                "cloudwatch:DescribeAlarms",
                "cloudwatch:GetMetricData",
                "cloudwatch:GetMetricStatistics",
                "cloudwatch:ListMetrics",
            ],
            resources=["*"],
        ),
    ]


def hevy_routine_cron() -> list[iam.PolicyStatement]:
    """Hevy routine cron (ADR-066): generates RoutineSpec IRs, persists to
    ROUTINE# partition, compiles via hevy_compiler, pushes to Hevy via the
    write secret. Reads SSM gates so it no-ops under Pause-Mode or while
    cron_enabled=false (default).
    """
    return [
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:BatchGetItem"],  # #6603
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="S3ConfigRead",
            actions=["s3:GetObject"],
            resources=_s3("config/*"),
        ),
        _charter_twin_list(),
        iam.PolicyStatement(
            sid="S3TemplateCacheWrite",
            actions=["s3:PutObject"],
            resources=_s3("config/hevy_template_cache.json"),
        ),
        iam.PolicyStatement(
            sid="HevyWriteSecret",
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/hevy-write")],
        ),
        iam.PolicyStatement(
            sid="SsmGates",
            actions=["ssm:GetParameter"],
            resources=[
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/pause-mode",
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier",
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/hevy/cron_enabled",
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/hevy/autoreg_add_load_enabled",
            ],
        ),
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
        _put_metric_data_statement("CloudWatchMetrics", NS_COMPUTE, NS_HEVY_ROUTINE),  # #5545; #5905: no AI (reached, never called)
    ]


def hevy_restamp() -> list[iam.PolicyStatement]:
    """Hevy overnight re-stamp (#417 / TR-05): reads the pushed routine +
    latest Whoop recovery, re-orders/re-highlights branches, and re-pushes the
    routine (Hevy PUT). Never adds/removes branches or set/rep content; fails
    open. Same data surface as the cron minus routine generation — it edits an
    existing routine rather than authoring a new one.
    """
    return [
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:BatchGetItem"],  # #6603
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="S3ConfigRead",
            actions=["s3:GetObject"],
            resources=_s3("config/*"),
        ),
        _charter_twin_list(),
        iam.PolicyStatement(
            sid="S3TemplateCacheWrite",
            actions=["s3:PutObject"],
            resources=_s3("config/hevy_template_cache.json"),
        ),
        iam.PolicyStatement(
            sid="HevyWriteSecret",
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/hevy-write")],
        ),
        iam.PolicyStatement(
            sid="SsmGates",
            actions=["ssm:GetParameter"],
            resources=[
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/pause-mode",
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier",
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/hevy/restamp_enabled",
            ],
        ),
        _put_metric_data_statement("CloudWatchMetrics", NS_COMPUTE),  # #5905: no AI (reached, never called)
    ]


# ═════════════════════════════════════════════════════════════════════════
# WEB STACK — OG Image Lambda (WR-17)
# ═════════════════════════════════════════════════════════════════════════


def og_image() -> list[iam.PolicyStatement]:
    """OG Image Lambda: S3 read public_stats + write OG images to generated/."""
    return [
        iam.PolicyStatement(
            sid="S3ReadPublicStats",
            actions=["s3:GetObject"],
            resources=[f"{BUCKET_ARN}/generated/public_stats.json"],
        ),
        iam.PolicyStatement(
            sid="S3WriteOgImages",
            actions=["s3:PutObject"],
            resources=[f"{BUCKET_ARN}/generated/assets/images/*"],
        ),
    ]


# ── R19 Phase 6 CDK adoption: 4 unmanaged Lambdas ──


def food_delivery_ingestion() -> list[iam.PolicyStatement]:
    """Food delivery: DDB write, S3 read from the CSV import prefix.

    #3563 — TWO grants this role was missing, both found by inspection and NOT by a live
    denial, because this role has never been exercised. The function's log group holds
    exactly ONE stream (2026-03-28 18:26-18:30Z, events long since aged out of the 30-day
    retention) and AWS/Lambda Invocations has no datapoint in the trailing 90 days; that
    single run predates the 2026-03-30 CDK adoption of this role (f44531a80), so it ran
    under the hand-made predecessor. Everything below is therefore a correctness fix on a
    cold path, stated as such, not a measured incident:

      * BatchWriteItem — food_delivery_lambda.py:161 writes through `table.batch_writer()`,
        which issues BatchWriteItem. PutItem does NOT imply it, so the 1,700-row import is
        the FIRST thing the next invocation would fail on (and unlike the two #3563
        incidents this path re-raises, so it would DLQ rather than go silent).
      * imports/food_delivery/* — the live S3 notification on matthew-life-platform filters
        `imports/food_delivery/` + `.csv` (verified read-only via
        get-bucket-notification-configuration, and the only two objects that prefix has ever
        held are the 2026-03-28 backfills). `uploads/food_delivery/` has never held an
        object. The legacy prefix is KEPT rather than replaced only because removing a
        resource from an existing Allow is a narrowing that strands CI's #2834 gate; it is a
        dead ARN and an owner-run narrowing may drop it.
    """
    return [
        # #5513 (b), owner approval 2026-11-29: BatchWriteItem carries DeleteRequests and is authorised by its own
        # action alone, so unconditioned it let this role delete any item in any partition — the class #5910 closed
        # for DeleteItem. Every table call the handler makes (food_delivery_lambda.py: the query, the batch writer,
        # the month/summary puts) targets PK = USER#matthew#SOURCE#food_delivery, so all four actions are scoped to it.
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:PutItem", "dynamodb:BatchWriteItem", "dynamodb:GetItem", "dynamodb:Query"],
            resources=[TABLE_ARN],
            conditions=_leading_keys(FOOD_DELIVERY_PARTITIONS),
        ),
        iam.PolicyStatement(sid="KMS", actions=["kms:Decrypt", "kms:GenerateDataKey"], resources=[KMS_KEY_ARN]),
        iam.PolicyStatement(
            sid="S3Read",
            actions=["s3:GetObject"],
            resources=[f"{BUCKET_ARN}/imports/food_delivery/*", f"{BUCKET_ARN}/uploads/food_delivery/*"],
        ),
        iam.PolicyStatement(sid="DLQ", actions=["sqs:SendMessage"], resources=[DLQ_ARN]),
    ]


def measurements_ingestion() -> list[iam.PolicyStatement]:
    """Measurements: DDB write, S3 read from imports/measurements/."""
    return [
        iam.PolicyStatement(sid="DynamoDB", actions=["dynamodb:PutItem", "dynamodb:GetItem", "dynamodb:Query"], resources=[TABLE_ARN]),
        iam.PolicyStatement(sid="KMS", actions=["kms:Decrypt", "kms:GenerateDataKey"], resources=[KMS_KEY_ARN]),
        iam.PolicyStatement(sid="S3Read", actions=["s3:GetObject"], resources=[f"{BUCKET_ARN}/imports/measurements/*"]),
    ]


def pipeline_health_check() -> list[iam.PolicyStatement]:
    """Pipeline health check: invoke Lambdas, read secrets, write DDB health_check.
    Phase 3.2 (2026-05-16): added cloudwatch:PutMetricData (compute-output metric)
    and sns:Publish on alerts-digest topic (compute-incomplete warning).
    """
    # #5980: read at call time — role_policies_base (imported above) is what puts lambdas/ on sys.path.
    from operational.probe_targets import probe_function_names

    return [
        iam.PolicyStatement(sid="DynamoDB", actions=["dynamodb:PutItem", "dynamodb:GetItem", "dynamodb:Query"], resources=[TABLE_ARN]),
        iam.PolicyStatement(sid="KMS", actions=["kms:Decrypt", "kms:GenerateDataKey"], resources=[KMS_KEY_ARN]),
        # #5980: scoped from `function:*` to the functions the boot probe invokes —
        # operational/probe_targets.py, the same list the Lambda iterates.
        iam.PolicyStatement(
            sid="LambdaInvoke",
            actions=["lambda:InvokeFunction"],
            resources=[f"arn:aws:lambda:{REGION}:{ACCT}:function:{name}" for name in probe_function_names()],
        ),
        iam.PolicyStatement(
            # ER/elite-review 2026-06-15: the health check only calls describe_secret
            # (existence/metadata) on a fixed source list — it NEVER reads secret
            # values. Dropped GetSecretValue so a compromised health-check can't
            # exfiltrate OAuth tokens / API keys it has no reason to read.
            sid="SecretsDescribe",
            actions=["secretsmanager:DescribeSecret"],
            resources=[f"arn:aws:secretsmanager:{REGION}:{ACCT}:secret:life-platform/*"],
        ),
        # #5545: IngestLiveness (CloudTrail delivery, sensor self-test, unhealthy-source gauges) + Pipeline.
        _put_metric_data_statement("CloudWatchMetrics", NS_INGEST_LIVENESS, NS_PIPELINE),
        iam.PolicyStatement(
            sid="SnsPublishDigest",
            actions=["sns:Publish"],
            resources=[
                f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts",
                f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts-digest",
            ],
        ),
        iam.PolicyStatement(
            # #5512: the CloudTrail delivery dead-man. The daily {check_ingest_liveness} run
            # reads the trail's LatestDeliveryTime / LatestDeliveryError (read-only, this one
            # trail) and emits CloudTrailDeliveryStale for the cloudtrail-delivery-stale alarm.
            # The trail delivered nothing for 115 days (2026-07-08 → 10-31) and no platform
            # signal said so — the trail lives outside CDK, so no drift check saw it.
            sid="CloudTrailStatusRead",
            actions=["cloudtrail:GetTrailStatus"],
            resources=[CLOUDTRAIL_TRAIL_ARN],
        ),
        iam.PolicyStatement(
            # #5522: the sensor self-test dead-man. The daily run reads LifePlatform/SelfTest
            # SelfTestWrite over 35 days and emits SensorSelfTestStale. CloudWatch metric reads
            # support no resource-level scoping, so `*` is the only expressible resource.
            sid="SelfTestMetricRead",
            actions=["cloudwatch:GetMetricStatistics"],
            resources=["*"],
        ),
    ]


def subscriber_onboarding() -> list[iam.PolicyStatement]:
    """Subscriber onboarding: DDB read, SES send, Secrets Manager read, S3 dispatch cards."""
    return [
        # #5543 (owner approval 2026-11-29): the onboarding Lambda's whole import closure names ONE partition, the
        # subscriber list, and makes two calls on it — the confirmed-subscriber Query and the onboarding_sent
        # UpdateItem (web/subscriber_onboarding_lambda.py). the never-called read-one and write-new actions are dropped. The
        # explicit deny of every other partition is added beside the role in email_stack.py (it needs iam.Effect,
        # which the policy-enumeration test stubs do not model).
        iam.PolicyStatement(
            sid="DynamoDBSubscribers",
            actions=["dynamodb:Query", "dynamodb:UpdateItem"],
            resources=[TABLE_ARN],
            conditions=_leading_keys(SUBSCRIBER_ONBOARDING_PARTITIONS),
        ),
        iam.PolicyStatement(sid="KMS", actions=["kms:Decrypt", "kms:GenerateDataKey"], resources=[KMS_KEY_ARN]),
        iam.PolicyStatement(
            sid="SES",
            actions=["ses:SendEmail", "ses:SendRawEmail"],
            # #3568: + the site identity — onboarding is reader mail.
            resources=[SES_IDENTITY, SES_SITE_IDENTITY],
        ),
        iam.PolicyStatement(
            sid="SubscriberTokenSecret",  # #3044: HMAC key minting the signed unsubscribe link (common/unsubscribe_token.py).
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/subscriber-token-secret")],
        ),
        # Day-2 bridge email reads the live dispatch cards from S3 (#352).
        # Without this grant the s3.get_object call raises AccessDenied and the
        # bridge falls back to generic FALLBACK_PAGES on every run.
        iam.PolicyStatement(
            sid="S3DispatchCards",
            actions=["s3:GetObject"],
            resources=_s3("generated/journal/posts.json"),
        ),
    ]


def telegram_webhook() -> list[iam.PolicyStatement]:
    """Telegram webhook (#2364): the public front door, deliberately near-powerless.

    One secret read + one lambda:InvokeFunction, nothing else. Zero-arg by
    contract: test_iam_secrets_consistency enumerates policy functions by CALLING
    them; the worker ARN builds from constants (the name is fixed).
    """
    return [
        iam.PolicyStatement(
            sid="TelegramSecretRead",
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/telegram")],
        ),
        iam.PolicyStatement(
            sid="InvokeWorker",
            actions=["lambda:InvokeFunction"],
            resources=[f"arn:aws:lambda:{REGION}:{ACCT}:function:telegram-coach-worker"],
        ),
    ]


def telegram_worker() -> list[iam.PolicyStatement]:
    """Telegram coach worker (#2364): the chat brain's runtime grants.

    DDB read-wide (persona/memory/facts span COACH#, computed_metrics, engagement)
    but WRITE-SCOPED to COACH#* via LeadingKeys — CHAT# turns + the outbound daily
    ledger (UpdateItem on COACH#outbound_ledger), never a DATE# timeseries row.
    Bedrock via ADR-062; the telegram store; read-only SSM for budget tier + cycle.

    #3758 added the only two writes outside that shape: the progress-photo index row
    (one named partition) and the photo object (one named raw prefix). They are the
    worker's first S3 write, so they arrive with the worker's first S3 write canary —
    `tests/test_telegram_worker_s3_write_scope_3758.py`, mirroring the site-api one,
    because `tests/test_raw_archive_role_parity.py` is scoped to `lambdas/ingestion/`
    and would never have seen a coach-worker prefix widen.
    """
    return [
        iam.PolicyStatement(
            sid="DynamoDBRead",
            actions=["dynamodb:GetItem", "dynamodb:Query"],
            resources=[TABLE_ARN],
        ),
        # CMK table (R1/R2): DDB is dead without the key grants.
        iam.PolicyStatement(sid="KMS", actions=["kms:Decrypt", "kms:GenerateDataKey"], resources=[KMS_KEY_ARN]),
        iam.PolicyStatement(
            sid="DynamoDBCoachChatWrite",
            actions=["dynamodb:PutItem", "dynamodb:UpdateItem"],
            resources=[TABLE_ARN],
            conditions={
                "ForAllValues:StringLike": {
                    "dynamodb:LeadingKeys": ["COACH#*"],
                },
            },
        ),
        # #3758: the progress-photo index row. A SECOND write statement rather than a
        # second pattern inside the one above, because the two grants exist for
        # unrelated reasons and must be removable independently — and because
        # `ForAllValues:StringLike` over a two-element list would widen COACH chat
        # writes to the photo partition as a side effect of the narrower grant.
        # One partition, named in full: not a prefix, not a wildcard.
        iam.PolicyStatement(
            sid="DynamoDBProgressPhotoIndexWrite",
            actions=["dynamodb:PutItem"],
            resources=[TABLE_ARN],
            conditions={
                "ForAllValues:StringLike": {
                    "dynamodb:LeadingKeys": ["USER#matthew#SOURCE#progress_photos"],
                },
            },
        ),
        # #5106: the evening check-in row. Its own statement for the #3758 reason (removable alone;
        # one more pattern in a ForAllValues list would widen the other grant). One partition, named in full.
        iam.PolicyStatement(
            sid="DynamoDBEveningCheckinWrite",
            actions=["dynamodb:UpdateItem"],
            resources=[TABLE_ARN],
            conditions={"ForAllValues:StringLike": {"dynamodb:LeadingKeys": ["USER#matthew#SOURCE#evening_checkin"]}},
        ),
        # #3758: the photo itself. The worker's FIRST S3 write of any kind, scoped to
        # the one prefix the source registry declares for it (`raw_layout.prefix`).
        # No ListBucket and no delete: a capture path writes, and a capture path that
        # can delete is a capture path that can lose the thing it captured.
        iam.PolicyStatement(
            sid="S3ProgressPhotoWrite",
            actions=["s3:PutObject"],
            resources=[f"{BUCKET_ARN}/raw/matthew/progress_photos/*"],
        ),
        _bedrock_statement(),
        iam.PolicyStatement(
            sid="TelegramSecretRead",
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/telegram"), _secret_arn("life-platform/google-tts")],  # google-tts: voice notes (#2494)
        ),
        iam.PolicyStatement(
            # #3760: the same viewer signing key the site-api reads. The worker MINTS links
            # with it and never verifies one; the site-api verifies and never mints. Read-only
            # on both sides — the asymmetry is in the code, not in the grant, because there is
            # no IAM action that distinguishes signing from verifying an HMAC.
            sid="ProgressPhotoSigningSecret",
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/progress-photos-signing")],
        ),
        iam.PolicyStatement(
            sid="SSMRead",
            actions=["ssm:GetParameter"],
            resources=[
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier",
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle",
            ],
        ),
        # #2469: the persona layer reads config/personas.json + config/coaches/*.json.
        # Without this grant the worker's registry read failed silently and every
        # conversation ran nameless and persona-free ("I'm mind_coach") — the config
        # prefix is the narrowest slice that restores WHO the coach is.
        iam.PolicyStatement(
            sid="S3ConfigRead",
            actions=["s3:GetObject"],
            resources=[f"{BUCKET_ARN}/config/*"],
        ),
        _charter_twin_list(),
        # Fail-loud partner of the same fix: an empty persona/registry now emits
        # TelegramPersonaMissing instead of a WARN nobody reads.
        _put_metric_data_statement("Metrics", NS_AI, NS_COMPUTE, NS_TELEGRAM),  # #5545
    ]
