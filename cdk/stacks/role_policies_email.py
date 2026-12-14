"""role_policies_email.py — Email-stack IAM policies (#2604 extraction).

Holds `_email_base()` and every `email_*()` role. Re-exported by `role_policies.py`.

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
    NS_AI,
    NS_COMPUTE,
    NS_EMAIL,
    NS_INGEST_SHARED,
    NS_PODCAST,
    NS_PREDICTIONS,
    NS_ROOT,
    REGION,
    SES_CONFIG_SET_ARN,
    SES_IDENTITY,
    TABLE_ARN,
    _bedrock_statement,
    _bedrock_telemetry_statement,
    _charter_twin_list,
    _put_metric_data_statement,
    _s3,
    _secret_arn,
    _ses_reader_resources,
)

# ═════════════════════════════════════════════════════════════════════════
# EMAIL STACK — 8 Lambdas
# Pattern: DDB read, S3 config (board_of_directors.json), Bedrock, SES send, DLQ
# ═════════════════════════════════════════════════════════════════════════


def _email_base(
    needs_s3_write: list[str] = None,
    extra_secrets: list[str] = None,
    extra_statements: list[iam.PolicyStatement] = None,
    metric_namespaces: tuple = (NS_COMPUTE,),
) -> list[iam.PolicyStatement]:
    """Build standard email Lambda policies: DDB read, S3 config, Bedrock, SES, DLQ.

    #6351: the base grants NO secret. It used to carry the legacy Anthropic key secret for every
    email role; a Secrets statement now exists only for a role that names `extra_secrets`.

    #5545: `metric_namespaces` are the namespaces OTHER than LifePlatform/AI (which the
    telemetry statement carries) that the handler's import closure writes — by default
    `common.compute_metadata`'s LifePlatform/Compute. Pass `()` for a role that reaches none.
    """
    stmts = [
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:BatchGetItem"],
            resources=[TABLE_ARN, f"{TABLE_ARN}/index/*"],
        ),
        iam.PolicyStatement(
            sid="KMS",
            # Phase 2.4: include S3 CMK — email Lambdas read S3 (config, generated
            # content from S3) and some write back (chronicle, og images).
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="S3ConfigRead",
            actions=["s3:GetObject"],
            resources=_s3("config/*"),
        ),
        _charter_twin_list(),
        *(
            [
                iam.PolicyStatement(
                    sid="Secrets",
                    actions=["secretsmanager:GetSecretValue"],
                    resources=[_secret_arn(s) for s in extra_secrets],
                )
            ]
            if extra_secrets
            else []
        ),
        # ADR-062: all email Lambdas call AI → grant Bedrock invoke.
        _bedrock_statement(),
        # #3563: …and the right to RECORD that invoke. bedrock_client emits cost/
        # truncation/prompt-cache datapoints on every call and swallows the denial,
        # so nine email roles built here billed Bedrock and reported nothing.
        _bedrock_telemetry_statement(),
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
    ]
    if needs_s3_write:
        stmts.append(
            iam.PolicyStatement(
                sid="S3Write",
                actions=["s3:PutObject"],
                resources=_s3(*needs_s3_write),
            )
        )
    if metric_namespaces:
        stmts.append(_put_metric_data_statement("SharedModuleMetrics", *metric_namespaces))
    if extra_statements:
        stmts.extend(extra_statements)
    return stmts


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


def email_daily_brief() -> list[iam.PolicyStatement]:
    """Daily brief: DDB read, S3 config, Bedrock, SES, writes dashboard/ + buddy/ + site/ to S3.
    Risk-7: also emits ComputePipelineStaleness metric to CloudWatch.
    site/public_stats.json written via site_writer.py for averagejoematt.com.
    Coach Intelligence: invokes coach-computation-engine, coach-narrative-orchestrator, coach-state-updater.
    #1441: the coach_brief qa_archive writes (generated/qa_archive/text/*) ride the existing generated/* grant.

    #1858: + ssm:GetParameter on experiment-cycle — ai_calls._coach_corrections_block()
    (S5 #1697 prompt-memory injection into each per-coach V2 pipeline run) calls
    coach_corrections.corrections_prompt_block(), which defaults to
    coach_checkin.read_cycle() when no cycle is passed in. Un-granted here, it was
    fail-softing to no PRIOR-CYCLE flag on any injected correction line
    (AccessDeniedException, caught and logged, never blocking the brief).
    """
    return _email_base(
        needs_s3_write=["dashboard/*", "buddy/*", "site/*", "generated/*"],
        extra_statements=[
            # Risk-7 ComputePipelineStaleness — the BARE `LifePlatform` root namespace (#5545: exact match).
            _put_metric_data_statement(
                "CloudWatchMetrics", NS_ROOT, *NS_INGEST_SHARED
            ),  # #5545: + item_size_guard / auth_breaker, reached via its import closure
            iam.PolicyStatement(
                sid="ExperimentCycleRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
            ),
            iam.PolicyStatement(
                sid="CoachIntelligenceInvoke",
                actions=["lambda:InvokeFunction"],
                resources=[
                    f"arn:aws:lambda:{REGION}:{ACCT}:function:coach-computation-engine",
                    f"arn:aws:lambda:{REGION}:{ACCT}:function:coach-narrative-orchestrator",
                    f"arn:aws:lambda:{REGION}:{ACCT}:function:coach-state-updater",
                    f"arn:aws:lambda:{REGION}:{ACCT}:function:coach-ensemble-digest",
                    # Added 2026-05-24: daily-brief invokes coach-quality-gate
                    # per-coach during the V2 pipeline; without this grant every
                    # coach call logs an AccessDeniedException (non-blocking,
                    # but flooding CloudWatch with errors).
                    f"arn:aws:lambda:{REGION}:{ACCT}:function:coach-quality-gate",
                    # #6158 Morning Brief pilot (OWNER-REQUIRED, dark): the brief may not write the recommendation
                    # record (email_stack.py's Deny); it asks the dedicated writer to, synchronously.
                    f"arn:aws:lambda:{REGION}:{ACCT}:function:coach-recommendation-writer",
                ],
            ),
        ],
    )


def email_weekly_digest() -> list[iam.PolicyStatement]:
    """Weekly digest: DDB read, S3 config, Bedrock, SES, writes clinical.json to S3.

    #753: scoped ListBucket on mcp-audit/* — the "N MCP mutations this week" line
    aggregates the write-audit trail from object KEYS alone (tool name is embedded
    in the key by mcp/audit.py), so no GetObject on the prefix is needed.

    #6395 (stage 0's held item, owner ruling 2026-12-12): + cloudwatch:DescribeAlarms, read-only, so the weekly
    page's "Needs you" can list the owner actions whose alarm is standing in ALARM (``emails/weekly_needs_you.py``).
    Without it the read is denied and the page says "Not read this week: owner actions". DescribeAlarms is not scoped
    to an alarm ARN here: the alarm APIs are granted on ``*`` everywhere on this platform (the alert digest's
    StandingAlarmSweep, the site API), and no condition is invented. OWNER-REQUIRED under the #2834 additive gate
    (wildcard resource): it lands through an owner-acknowledged PR and ``bash deploy/cdk_deploy.sh LifePlatformEmail``.
    """
    return _email_base(
        needs_s3_write=["dashboard/clinical.json"],
        extra_statements=[
            iam.PolicyStatement(
                sid="S3ListMcpAudit",
                actions=["s3:ListBucket"],
                resources=[BUCKET_ARN],
                conditions={"StringLike": {"s3:prefix": ["mcp-audit/*"]}},
            ),
            iam.PolicyStatement(
                sid="OwnerActionAlarmRead",
                actions=["cloudwatch:DescribeAlarms"],
                resources=["*"],
            ),
            _experiment_cycle_read(),  # #3599: bundles content.insight_writer
        ],
    )


def email_monthly_digest() -> list[iam.PolicyStatement]:
    """Monthly digest: DDB read, S3 config, Bedrock, SES, + experiment-cycle (#3599, insight_writer stamp)."""
    return _email_base(extra_statements=[_experiment_cycle_read()])


def email_nutrition_review() -> list[iam.PolicyStatement]:
    """Nutrition review: DDB read, S3 config, Bedrock, SES, + experiment-cycle (#3599, insight_writer stamp)."""
    return _email_base(extra_statements=[_experiment_cycle_read()])


def email_milestone_digest() -> list[iam.PolicyStatement]:
    """Milestone digest (#1623): DDB read/write (ledger + digest cursor), SES,
    plus the operator-configured recipient list at life-platform/digest.

    #1858: + ssm:GetParameter on experiment-cycle — phase_taxonomy.experiment_stamp()
    (ADR-077 write-time provenance) calls coach_checkin.read_cycle(), which was
    un-granted here and fail-softing to no cycle stamp — observed live 2026-07-27
    17:15Z: `[coach_checkin] cycle read failed (AccessDeniedException) — writing
    without cycle stamp`. The fail-soft was correct behavior (ADR-104); this closes
    the underlying IAM gap so the stamp actually lands.
    """
    return _email_base(
        extra_secrets=["life-platform/digest"],
        extra_statements=[
            iam.PolicyStatement(
                sid="ExperimentCycleRead",
                actions=["ssm:GetParameter"],
                resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
            ),
        ],
    )


def email_chronicle_podcast() -> list[iam.PolicyStatement]:
    """Chronicle podcast: DDB read (content_markdown), S3 read the LIVE chronicle
    manifest (generated/journal/posts.json — #1121; site/chronicle/posts.json is
    the dead pre-v4 feed that froze the show on the pre-reset back catalogue) +
    read/write generated/podcast/* (HeadObject drives the per-article idempotency
    check and the enclosure byte sizes; it needs s3:GetObject or every head
    AccessDenies and no episode ever indexes). Voice via Google Chirp 3: HD
    (API key in life-platform/google-tts) — Polly dropped 2026-06-14."""
    return _email_base(
        needs_s3_write=["generated/podcast/*"],
        extra_secrets=["life-platform/google-tts"],
        metric_namespaces=(),  # #5545: its closure (google_tts, persona_registry, ...) emits no PutMetricData
        extra_statements=[
            iam.PolicyStatement(
                sid="ChroniclePostsRead",
                actions=["s3:GetObject"],
                resources=[f"{BUCKET_ARN}/generated/journal/posts.json", f"{BUCKET_ARN}/generated/podcast/*"],
            ),
        ],
    )


def email_daily_debrief() -> list[iam.PolicyStatement]:
    """Daily debrief (#734): DDB read (computed_metrics/habit_scores), Bedrock (one
    Haiku call, granted by _email_base), Google Chirp 3: HD voice
    (life-platform/google-tts), write generated/podcast/debrief/*, and emit the
    DebriefPublished heartbeat metric. Budget-tier SSM read granted by
    create_platform_lambda. No SES — the debrief is an audio/RSS artifact, not email."""
    return _email_base(
        needs_s3_write=["generated/podcast/debrief/*"],
        extra_secrets=["life-platform/google-tts"],
        extra_statements=[
            _put_metric_data_statement("PublishedMetric", NS_PODCAST),
        ],
    )


def email_coach_panel_podcast() -> list[iam.PolicyStatement]:
    """The Panel (two-host show): DDB read (chronicle + COACH#/OUTPUT#), S3 read
    posts.json, Bedrock (Haiku) script-gen, Google Chirp 3: HD voices
    (life-platform/google-tts), write generated/panelcast/*. Bedrock + budget-tier
    SSM granted by _email_base / create_platform_lambda."""
    return _email_base(
        # generated/panelcast/* = published episodes; panelcast-holds/* = NON-public
        # human-review drafts when the QA/compassion gate holds an episode.
        # editorial/* = atmospheric cover art (Part II, fail-soft, kill-switch off).
        needs_s3_write=["generated/panelcast/*", "panelcast-holds/*", "generated/assets/images/editorial/*"],
        # #3044: subscriber-token-secret = HMAC key minting the signed unsubscribe link.
        extra_secrets=["life-platform/google-tts", "life-platform/pexels", "life-platform/subscriber-token-secret"],
        extra_statements=[
            iam.PolicyStatement(
                sid="ChroniclePostsRead", actions=["s3:GetObject"], resources=[f"{BUCKET_ARN}/generated/journal/posts.json"]
            ),
            # #4449: the SS-02 hold sweep READS a week's hold and deletes it once the week publishes.
            # S3Write grants PutObject only, so every hold read AccessDenied and read as "no hold" —
            # a quality hold was never auto-retried. Not under generated/, so no bucket-policy read.
            iam.PolicyStatement(
                sid="PanelcastHoldsReadDelete", actions=["s3:GetObject", "s3:DeleteObject"], resources=_s3("panelcast-holds/*")
            ),
            # #4536: the #4449 grant above was still not enough. Without ListBucket S3 answers a
            # GetObject on a MISSING key with 403 AccessDenied, not 404 NoSuchKey (it will not confirm
            # or deny existence to a caller who cannot list) — and a week with no hold is the common
            # case, so every MON/WED sweep logged `[panel] hold read wk<N> FAILED — An error occurred
            # (AccessDenied) when calling the GetObject operation` (2026-10-18T04:31:07Z, wk6) and
            # `_read_hold` returned {} as if nothing were held. Bucket-level by necessity (ListBucket
            # is a bucket action), scoped with `s3:prefix` to the holds prefix — the same shape as
            # operational's `DedupeList` (HeadObject 404-vs-403) and `S3List` ai-canary-log/* (#3502).
            iam.PolicyStatement(
                sid="PanelcastHoldsList",
                actions=["s3:ListBucket"],
                resources=[BUCKET_ARN],
                conditions={"StringLike": {"s3:prefix": ["panelcast-holds/*"]}},
            ),
            # Loud HOLD + new-episode notify: SNS to life-platform-alerts.
            iam.PolicyStatement(
                sid="HoldAlertSNS", actions=["sns:Publish"], resources=[f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts"]
            ),
            # Publish heartbeat metric — the "show went silent" alarm watches for its absence.
            _put_metric_data_statement("PublishedMetric", NS_PODCAST),
            # Auto-invalidate /panelcast/* after publishing so a new episode is live
            # immediately — wk*.wav carries a 24h cache header, so without this the CDN
            # serves the prior cut for up to a day (observed 2026-06-17: a stale Ep0).
            iam.PolicyStatement(sid="PanelcastCdnInvalidate", actions=["cloudfront:CreateInvalidation"], resources=[CF_DIST_ARN]),
            _experiment_cycle_read(),  # #6591: _state_write + write_show_memory stamp via experiment_stamp_for
        ],
    )


def email_wednesday_chronicle() -> list[iam.PolicyStatement]:
    """Wednesday chronicle: DDB read, S3 config, Bedrock, SES, writes blog/* + site/journal/* to S3.
    site/journal/posts/week-{nn}/index.html + site/journal/posts.json written via publish_to_journal.
    """
    # editorial/* = atmospheric cover art (Part II, fail-soft, kill-switch off); pexels = image API key.
    # qa_archive/text/* (#1441) = the generation-time AI-surface archive (installment markdown at store time).
    return _email_base(
        needs_s3_write=[
            "blog/*",
            "site/journal/*",
            "generated/journal/*",
            "generated/assets/images/editorial/*",
            "generated/qa_archive/text/*",
        ],
        extra_secrets=["life-platform/pexels"],
        extra_statements=[
            iam.PolicyStatement(
                sid="InvokeElenaStateUpdater",  # #537: direct-publish path (PREVIEW_MODE=false)
                actions=["lambda:InvokeFunction"],
                resources=[f"arn:aws:lambda:{REGION}:{ACCT}:function:elena-state-updater"],
            ),
            # #2669: the timeout watchdog emits ChronicleTimeoutImminent.
            _put_metric_data_statement("TimeoutWatchdogMetric", NS_EMAIL),  # common.timeout_watchdog default namespace
            _experiment_cycle_read(),  # #3599: bundles content.insight_writer
        ],
    )


def email_weekly_plate() -> list[iam.PolicyStatement]:
    """Weekly Plate: DDB read, S3 config, Bedrock, SES, + experiment-cycle (#3599, insight_writer stamp)."""
    return _email_base(extra_statements=[_experiment_cycle_read()])


def email_monday_compass() -> list[iam.PolicyStatement]:
    """Monday Compass: DDB read, S3 config, Bedrock, todoist, SES.

    #2178: the lambda now fetches the real Todoist token (life-platform/todoist)
    instead of a hardcoded None — grant GetSecretValue on it or the fetch is a
    silent AccessDenied in prod (caught by the non-fatal except, so it degrades
    to the honest-unavailable state rather than erroring, but the fix wouldn't
    actually take effect without this).
    """
    return _email_base(extra_secrets=["life-platform/todoist"], extra_statements=[_experiment_cycle_read()])  # #3599: insight_writer stamp


def email_ai_review_pack() -> list[iam.PolicyStatement]:
    """Weekly AI review-pack (#1442, QA strategy D3): the human editorial plane.

    Deliberately NOT _email_base — this Lambda curates the already-generated,
    already-gate-passed D2 archive (generated/qa_archive/). Least privilege: read
    the archive (ListBucket on both qa_archive prefixes + GetObject on the text leg
    it parses — screenshots are only LINKED, never fetched), write the email-send
    status record, send via SES, DLQ on failure.

    #1688 (epic #1687 "The Coach Correction Loop"): the pack now HYBRID-ranks each
    generation. The deterministic heuristics are zero-cost, but a cheap Haiku "critic"
    layers on when the budget tier ≤ 1 — so this role now needs bedrock:InvokeModel
    (scoped to the Anthropic Claude inference profiles / foundation models, as every
    AI-calling role) AND an ssm:GetParameter on /life-platform/budget-tier (the
    per-feature tier gate). At tier ≥ 2 the critic is skipped and neither is exercised.
    """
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
            sid="QaArchiveRead",
            actions=["s3:GetObject"],
            resources=_s3("generated/qa_archive/text/*"),
        ),
        iam.PolicyStatement(
            sid="QaArchiveList",
            actions=["s3:ListBucket"],
            resources=[BUCKET_ARN],
            conditions={"StringLike": {"s3:prefix": ["generated/qa_archive/text/*", "generated/qa_archive/screenshots/*"]}},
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
        # #1688: the tier-gated Haiku critic. Bedrock invoke (Anthropic Claude only,
        # per _bedrock_statement/ADR-062) + the budget-tier SSM read that gates it.
        _bedrock_statement(),
        # #3563: 3 datapoint families per critic call were DROPPED here — this role
        # emitted the last live denial of the measured set, 2026-09-13 18:00:28Z.
        _bedrock_telemetry_statement(),
        _put_metric_data_statement("SharedModuleMetrics", NS_COMPUTE),  # #5545: common.compute_metadata
        iam.PolicyStatement(
            sid="BudgetTier",
            actions=["ssm:GetParameter"],
            resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier"],
        ),
    ]


def email_partner() -> list[iam.PolicyStatement]:
    """Partner weekly email: DDB read, S3 config, Bedrock, SES + the recipient
    SSM parameter (the address is PII, kept out of the repo)."""
    return _email_base() + [
        iam.PolicyStatement(
            sid="PartnerRecipientParam",
            actions=["ssm:GetParameter"],
            resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/partner-email"],
        )
    ]


def email_coach_nudge() -> list[iam.PolicyStatement]:
    """Coach nudge (#1382): DDB read/write (trigger facts, NUDGE#/ledger records,
    outcome grading), S3 config read (personas.json), Bedrock (Haiku phrasing —
    the ONLY model call, over a precomputed payload), SES, plus:
      - ssm:GetParameter on budget-tier (budget_guard tier gate, AC2) and
        experiment-cycle (ADR-077 cycle stamp on NUDGE# records);
      - lambda:InvokeFunction on coach-quality-gate — the blocking quality gate
        (ai_calls._enforce_quality_gate, max_regenerations=0: blocked = dropped
        silently, never regenerated — AC4).
    """
    return _email_base(
        # #5545: the nudge bundle reaches the ingestion framework (item_size_guard/auth_breaker) and the
        # prediction evaluator (dispute_docket) besides compute_metadata.
        metric_namespaces=(NS_COMPUTE, *NS_INGEST_SHARED, NS_PREDICTIONS),
        extra_statements=[
            iam.PolicyStatement(
                sid="SSMRead",
                actions=["ssm:GetParameter"],
                resources=[
                    f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier",
                    f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle",
                ],
            ),
            iam.PolicyStatement(
                sid="QualityGateInvoke",
                actions=["lambda:InvokeFunction"],
                resources=[f"arn:aws:lambda:{REGION}:{ACCT}:function:coach-quality-gate"],
            ),
        ],
    )


def email_evening_nudge() -> list[iam.PolicyStatement]:
    """Evening nudge: DDB read (supplements, notion, apple_health, state_of_mind), SES. No ai-keys needed.

    #769 (ADR-124): added GetSecretValue on the ritual-token secret — the nudge mints the
    signed one-tap links (connection/mood_valence) that site-api later verifies.

    #3113 (DIL-025): + dynamodb:PutItem. The nudge now writes a `common.send_ledger`
    completion row immediately after its SES call so a DLQ redrive cannot mail the
    same nudge twice. The write fails SOFT, so without this grant the guard would
    read an empty ledger forever and look armed while doing nothing.

    #4063: + s3:GetObject on the ONE private object naming the named human
    (`config/coaching/named_human.json`) — the contact-path leg reads it only once the
    owner has been quiet >= 3 days (never on an ordinary night), and fails closed
    without it. The object also carries the `armed` switch (owner act, no deploy). Object-scoped, never `config/coaching/*`:
    this role also holds ses:SendEmail, so it may read who to mail and nothing else of
    the owner's private coaching home. The leg's episode row reuses the existing
    PutItem above; its SES send reuses the existing SES statement (the From is the
    same verified OWNER_SENDER identity — SES authorises on the identity, not the
    recipient).
    """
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
            sid="SES",
            actions=["ses:SendEmail", "sesv2:SendEmail"],
            resources=[SES_IDENTITY, SES_CONFIG_SET_ARN],
        ),
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
        iam.PolicyStatement(
            sid="RitualTokenSecret",  # #769 (ADR-124): HMAC signing key for evening-ritual one-tap links.
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/ritual-token-secret")],
        ),
        iam.PolicyStatement(
            sid="NamedHumanConfigRead",  # #4063: the contact-path leg's fail-closed recipient read.
            actions=["s3:GetObject"],
            resources=_s3("config/coaching/named_human.json"),
        ),
    ]


# ═════════════════════════════════════════════════════════════════════════
# OPERATIONAL STACK — 8 Lambdas
# ═════════════════════════════════════════════════════════════════════════


def email_chronicle_sender() -> list[iam.PolicyStatement]:
    """Chronicle email sender (BS-03): reads DDB (chronicle + subscribers), KMS, SES send, DLQ.
    No ai-keys — content is pre-generated by wednesday-chronicle and stored in DDB.
    No S3 read — no config or file reads needed.
    Separate from wednesday-chronicle IAM by design (Board: independent failure domains).
    UpdateItem is scoped to the delivered_at/sent_to_count marker on the installment
    row (the #2112 double-send guard).
    #3563: PutItem on the email_log#wednesday_chronicle partition — `_record_email_send`
    writes the row /api/status reads for the "Wednesday chronicle" component. #2254 moved
    that write out of the generator and into this sender WITHOUT widening this grant, so
    every send since 2026-08-08 logged a swallowed AccessDeniedException and the public
    status page read the flagship weekly product as red / "46d ago" while it shipped 3/3.
    It gets its OWN statement, scoped by dynamodb:LeadingKeys to that one partition (the
    #468 shape), so a read-mostly sender still cannot write an arbitrary row.
    #2820: + cloudwatch:PutMetricData (the ChronicleSent delivery-heartbeat datapoint;
    PutMetricData only accepts "*" as a resource) and ssm:GetParameter on budget-tier
    (the sanctioned budget-pause check — tier >= 2 pauses generation per ADR-125, so
    an absent installment on a paused week must not page the delivery dead-man).
    """
    return [
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:GetItem", "dynamodb:Query", "dynamodb:UpdateItem"],
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            # #3563 (finding G-3): the ONE row this sender creates — the delivery record
            # site_api_status.py reads as the "Wednesday chronicle" component. Separate
            # statement rather than a fourth action on sid="DynamoDB" so the write scope
            # stays a single partition and stays readable next to the reason above.
            sid="DynamoDBWriteEmailLog",
            actions=["dynamodb:PutItem"],
            resources=[TABLE_ARN],
            conditions={"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": ["USER#matthew#SOURCE#email_log#wednesday_chronicle"]}},
        ),
        # #5545: the heartbeat is LifePlatform/Email; Compute is reached through the bundle's imports.
        # #5905: not LifePlatform/AI — reached by import only, never called (no Bedrock grant on this role).
        _put_metric_data_statement("DeliveryHeartbeatMetric", NS_COMPUTE, NS_EMAIL),
        iam.PolicyStatement(
            sid="BudgetTierRead",
            actions=["ssm:GetParameter"],
            resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier"],
        ),
        iam.PolicyStatement(
            sid="KMS",
            # GenerateDataKey required alongside Decrypt for the marker UpdateItem
            # on the CMK-encrypted table (same pairing as between-chronicle's write).
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="SubscriberTokenSecret",  # #3044: HMAC key minting the signed unsubscribe link (common/unsubscribe_token.py).
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/subscriber-token-secret")],
        ),
        iam.PolicyStatement(
            sid="SES",
            actions=["ses:SendEmail", "sesv2:SendEmail"],
            resources=_ses_reader_resources(),  # #3568: + the site identity — reader mail is From averagejoematt.com
        ),
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
    ]


def email_between_chronicle() -> list[iam.PolicyStatement]:
    """#398 between-chronicle note: reads already-computed DDB records
    (what_changed + predictions + stances + subscribers), writes ONLY its
    content-hash dedup marker, SES send. Zero AI — no bedrock, no ai-keys.

    #2654: it ALSO needs the ER-06 content-filter vocabulary. `_scrub()` calls
    privacy_guard.scrub on every narrative field of the outbound email, and that
    resolves through content_filter_channel.blocked_keywords(require=True) —
    deliberately fail-CLOSED so a screen can never scan with an empty vocabulary
    and report a pass. #2503 moved the vocabulary off-repo to env / a gitignored
    local file / S3; this role had none of the three, so the raise was caught by
    _scrub's `except Exception` and the email shipped UNSCRUBBED while logging
    success. Granting the S3 leg is what makes the fail-closed design reachable."""
    return [
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem"],
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            # Scoped to the single object rather than the house-standard
            # `config/*` — this is a privacy-screen input on a role that also
            # holds ses:SendEmail, so the blast radius is worth the tighter grant.
            sid="S3ConfigRead",
            actions=["s3:GetObject"],
            resources=_s3("config/content_filter.json"),
        ),
        iam.PolicyStatement(
            sid="SubscriberTokenSecret",  # #3044: HMAC key minting the signed unsubscribe link (common/unsubscribe_token.py).
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/subscriber-token-secret")],
        ),
        iam.PolicyStatement(
            sid="KMS",
            # GenerateDataKey required alongside Decrypt for PutItem on the
            # CMK-encrypted table (the dedup marker write).
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="SES",
            actions=["ses:SendEmail", "sesv2:SendEmail"],
            resources=_ses_reader_resources(),  # #3568: + the site identity — reader mail is From averagejoematt.com
        ),
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
    ]


def email_weekly_signal() -> list[iam.PolicyStatement]:
    """Weekly Signal subscriber email (PB-06): reads DDB (insights + subscribers),
    S3 (generated/public_stats.json, generated/journal/posts.json), KMS, SES send, DLQ.
    No ai-keys — reads pre-computed data only.
    #2820: + cloudwatch:PutMetricData for the WeeklySignalSent delivery-heartbeat
    datapoint (PutMetricData only accepts "*" as a resource).

    #3113 (DIL-025): + dynamodb:PutItem. The #2820 datapoint is a METRIC, not a
    durable per-letter record — it cannot answer "did this week's letter already
    go to the list?". The Signal now writes a `common.send_ledger` row after its
    first successful send; the write fails soft, so without this grant the guard
    would read an empty ledger forever and look armed while doing nothing.
    """
    return [
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem"],
            resources=[TABLE_ARN],
        ),
        # #5545: the heartbeat is LifePlatform/Email; Compute is reached through the bundle's imports.
        # #5905: not LifePlatform/AI — reached by import only, never called (no Bedrock grant on this role).
        _put_metric_data_statement("DeliveryHeartbeatMetric", NS_COMPUTE, NS_EMAIL),
        iam.PolicyStatement(
            sid="S3Read",
            actions=["s3:GetObject"],
            resources=[
                f"{BUCKET_ARN}/generated/public_stats.json",
                f"{BUCKET_ARN}/generated/journal/*",
            ],
        ),
        iam.PolicyStatement(
            sid="SubscriberTokenSecret",  # #3044: HMAC key minting the signed unsubscribe link (common/unsubscribe_token.py).
            actions=["secretsmanager:GetSecretValue"],
            resources=[_secret_arn("life-platform/subscriber-token-secret")],
        ),
        iam.PolicyStatement(
            sid="KMS",
            # GenerateDataKey joins Decrypt with the #3113 PutItem above: a write
            # to the CMK-encrypted table needs it, and R2 in tests/test_role_policies.py
            # enforces the pair so a write grant can never ship half-arrived.
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="SES",
            actions=["ses:SendEmail", "sesv2:SendEmail"],
            resources=_ses_reader_resources(),  # #3568: + the site identity — reader mail is From averagejoematt.com
        ),
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
    ]


def email_elena_state_updater() -> list[iam.PolicyStatement]:
    """#537: Elena persona state updater — reads the published chronicle record,
    one Haiku extraction (Bedrock), writes ONLY the PERSONA#* partition
    (LeadingKeys-scoped: threads, callbacks ledger, motifs, stance). Budget-tier
    SSM read for the tier-1 narrative pause. No SES, no S3, no secrets."""
    return [
        iam.PolicyStatement(
            sid="DynamoDBRead",
            actions=["dynamodb:GetItem", "dynamodb:Query"],
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            sid="DynamoDBPersonaWrite",
            actions=["dynamodb:PutItem", "dynamodb:UpdateItem"],
            resources=[TABLE_ARN],
            conditions={
                "ForAllValues:StringLike": {
                    "dynamodb:LeadingKeys": ["PERSONA#*"],
                },
            },
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="BudgetTierParam",
            actions=["ssm:GetParameter"],
            resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier"],
        ),
        iam.PolicyStatement(
            # #3900: every PERSONA#elena write now carries the write-time stamp
            # (experiment_stamp_for reads the cycle; fail-soft, but un-granted = no cycle).
            sid="ExperimentCycleRead",
            actions=["ssm:GetParameter"],
            resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle"],
        ),
        _put_metric_data_statement("CloudWatchMetrics", NS_AI, NS_COMPUTE),  # retry_utils token telemetry + compute_metadata
        _bedrock_statement(),
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
    ]


def email_chronicle_approve() -> list[iam.PolicyStatement]:
    """Chronicle approve Lambda (FEAT-12): reads + updates DDB draft, writes pre-built
    artifacts to S3, creates CloudFront invalidation, invokes chronicle-email-sender.
    No SES — subscriber emails are delegated to chronicle-email-sender.

    #2977: this role SAID "no ai-keys — content was pre-generated" long after the
    publish path grew three write-side effects the grants never followed: the #1384
    recall hook (Titan embed via Bedrock + a put_item into the recall partition), the
    Phase-3 recap commit (put_item), and the #405 share kit (PutObject under
    generated/moments/). All three failed AccessDenied on the 2026-08-21 auto-publish
    sweep — fail-soft, so the 2026-08-18 installment published with a silent hole in
    the recall corpus (the third recurrence of the class: #2705, #2858). The grants
    below are the root-cause fix; the loud half is the `recall-index-failed-*` alarm
    in monitoring_stack.py, and the self-heal lives in recall_freshness_qa.
    """
    return [
        _experiment_cycle_read(),  # #4531: _commit_ledger stamps the LEDGER# row via experiment_stamp_for
        iam.PolicyStatement(
            sid="DynamoDB",
            # Query added for the SS-01 daily sweep (find stale drafts to auto-publish).
            # PutItem (#2977): the recall-corpus row (recall_indexer.index_document) and
            # the on-publish recap commit (_commit_recap) are both put_item writes.
            actions=["dynamodb:GetItem", "dynamodb:UpdateItem", "dynamodb:Query", "dynamodb:PutItem"],
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        ),
        iam.PolicyStatement(
            sid="S3Write",
            actions=["s3:PutObject"],
            # generated/moments/* (#2977): the #405 share kit lands at
            # chronicle_share_kit.kit_s3_key = generated/moments/share-kits/<slug>/kit.json.
            resources=_s3("blog/*", "site/journal/*", "generated/journal/*", "generated/moments/*"),
        ),
        # #2977: the #1384 recall hook embeds the published installment via Titan
        # (bedrock_client.embed_text) at publish time — the AccessDenied that left
        # 2026-08-18 out of the corpus. Same shared statement every AI-calling role uses.
        _bedrock_statement(),
        # #3563: and its companion — the embed's cost datapoints were dropped too.
        _bedrock_telemetry_statement(),
        _put_metric_data_statement("SharedModuleMetrics", NS_COMPUTE),  # #5545: common.compute_metadata
        iam.PolicyStatement(
            sid="SSMBudgetTier",
            # budget_guard.allow("semantic_recall") gates the embed (band 2, ADR-125);
            # without the read the guard fails open and a paused tier would still spend.
            actions=["ssm:GetParameter"],
            resources=[f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier"],
        ),
        iam.PolicyStatement(
            sid="CloudFrontInvalidate",
            actions=["cloudfront:CreateInvalidation"],
            resources=[CF_DIST_ARN],
        ),
        iam.PolicyStatement(
            sid="InvokeEmailSender",
            actions=["lambda:InvokeFunction"],
            # chronicle-email-sender + (#537) elena-state-updater + (#734) the
            # event-driven Panel podcast, all async-invoked on publish
            resources=[
                f"arn:aws:lambda:{REGION}:{ACCT}:function:chronicle-email-sender",
                f"arn:aws:lambda:{REGION}:{ACCT}:function:elena-state-updater",
                f"arn:aws:lambda:{REGION}:{ACCT}:function:coach-panel-podcast",
            ],
        ),
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
    ]


def email_habit_skip_review() -> list[iam.PolicyStatement]:
    """Saturday skipped-habits queue (#4622): read the habitify partition, send ONE owner email.

    Deliberately NOT _email_base — it makes no AI call (no ai-keys, no Bedrock), reads no
    S3 config, holds no Habitify secret and writes no DynamoDB row. The read is Query only,
    scoped by dynamodb:LeadingKeys to the habitify partition (the #468 shape), so the role
    cannot read any other partition. Its run record is an EMF stdout line (no
    cloudwatch:PutMetricData needed). kms:Decrypt is the table CMK the Query reads through;
    the DLQ grant is the shared failure route every email Lambda carries.
    """
    return [
        iam.PolicyStatement(
            sid="HabitifyPartitionRead",
            actions=["dynamodb:Query"],
            resources=[TABLE_ARN],
            conditions={"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": ["USER#matthew#SOURCE#habitify"]}},
        ),
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt"],
            resources=[KMS_KEY_ARN],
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
    ]
