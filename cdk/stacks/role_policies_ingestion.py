"""role_policies_ingestion.py — Ingestion-stack IAM policies — one role per ingest Lambda (#2604 extraction).

Holds `_ingestion_base()` and every `ingestion_<source>()` the #1949 raw-archive
parity guard resolves. Re-exported by `role_policies.py`, so `rp.ingestion_whoop()`
still resolves exactly as before.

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
    NS_INGEST_RECONCILIATION,
    NS_INGEST_SHARED,
    REGION,
    TABLE_ARN,
    _bedrock_statement,
    _bedrock_telemetry_statement,
    _charter_twin_list,
    _charter_twin_read,
    _put_metric_data_statement,
    _s3,
    _secret_arn,
)

# ═══════════════════════════════════════════════════════════════════════════
# INGESTION STACK — 15 Lambdas
# Pattern: DDB write, S3 raw/<source>/*, source-specific secret, DLQ
# ═══════════════════════════════════════════════════════════════════════════


def _source_pk(source_name: str) -> str:
    """The partition a source's rows live in — `USER#matthew#SOURCE#{source_name}`.

    It is also the auth-breaker's partition: `common.auth_breaker._pk(source_name, user_id)`
    and `ingestion_framework._auth_breaker_pk` build exactly this string, and the marker
    `clear_failure()` deletes on every clean run is the `AUTH_FAILURE` row in it. So
    `source_name` here must be the `source_name=` the HANDLER passes, not the role's label.
    """
    return f"USER#matthew#SOURCE#{source_name}"


def _ingestion_base(
    source: str,
    secret_name: str = None,
    s3_prefix: str = None,
    ddb_actions: list[str] = None,
    extra_secret_actions: list[str] = None,
    secret_exact: bool = False,
    read_only_secrets: list[str] = None,
    extra_s3_read: list[str] = None,
    extra_s3_write: list[str] = None,
    extra_statements: list[iam.PolicyStatement] = None,
    no_s3: bool = False,
    no_secret: bool = False,
    metric_namespaces: tuple = NS_INGEST_SHARED,
    delete_pks: list[str] = None,
) -> list[iam.PolicyStatement]:
    """Build standard ingestion role policies.

    #6350: `secret_exact=True` grants `secret_name` as `name-??????` (that secret only) instead of
    `name*` (that secret and every sibling sharing the prefix). `read_only_secrets` names any
    further secret the handler reads; each is exact and GetSecretValue-only, in its own
    `SecretsReadOnly` statement, so `extra_secret_actions` never reaches it.

    #5545: `metric_namespaces` conditions the CloudWatchMetrics grant. The default is what the
    shared ingestion framework reaches in every source: `common.item_size_guard`
    (LifePlatform/DynamoDB) and `common.auth_breaker` (LifePlatform/OAuth). Per-run liveness
    (`ingest_health`, LifePlatform/IngestLiveness) is EMF — logs, no IAM — so it is not here.

    #5513 (b): `dynamodb:DeleteItem` is NOT in the table-wide `DynamoDB` statement. Until
    2026-11-13 it was, so every role built here could delete any item in any partition —
    raw health data included — when the only deletes its code makes are a handful of rows
    in its own partition. A role now deletes only what `delete_pks` names: each caller
    passes the exact partition keys its handler's reachable code deletes from, and the
    grant lands in a separate `DynamoDBDeleteOwnPartitions` statement conditioned on
    `dynamodb:LeadingKeys`. No `delete_pks` means no DeleteItem at all.

    The list is DERIVED, not guessed from `source`: tests/test_role_family_write_scope.py
    walks each handler's call graph for `delete_item` sites (the auth-breaker clear in
    common/auth_breaker.py and ingestion_framework.py is a SHARED module, invisible to a
    handler-file scan) and asserts this list equals what the code reaches, both ways. That
    matters because a wrong narrowing fails silently — every one of these deletes sits in a
    try/except that logs and continues.
    """
    stmts = []

    # DynamoDB — table-wide read/write WITHOUT DeleteItem (#5513). An explicit `ddb_actions`
    # may not smuggle the verb back in table-wide; a delete goes through `delete_pks`.
    actions = ddb_actions or ["dynamodb:PutItem", "dynamodb:GetItem", "dynamodb:UpdateItem", "dynamodb:Query"]
    if "dynamodb:DeleteItem" in actions:
        raise ValueError(
            f"_ingestion_base({source!r}): dynamodb:DeleteItem is not granted table-wide (#5513) — "
            "name the partitions in delete_pks instead of passing it in ddb_actions"
        )
    stmts.append(
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=actions,
            resources=[TABLE_ARN],
        )
    )
    if delete_pks:
        stmts.append(
            iam.PolicyStatement(
                sid="DynamoDBDeleteOwnPartitions",
                actions=["dynamodb:DeleteItem"],
                resources=[TABLE_ARN],
                conditions={"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": list(delete_pks)}},
            )
        )

    # KMS — DDB CMK only. Phase 2.4 had also granted on the S3 CMK, but the
    # S3 bucket switched to AES256 default encryption (no per-object KMS), so
    # the S3 key is now orphaned and scheduled for deletion 2026-06-16.
    stmts.append(
        iam.PolicyStatement(
            sid="KMS",
            actions=["kms:Decrypt", "kms:GenerateDataKey"],
            resources=[KMS_KEY_ARN],
        )
    )

    # S3 write (raw data)
    if not no_s3:
        prefix = s3_prefix or f"raw/matthew/{source}/*"
        write_resources = _s3(prefix) + (_s3(*extra_s3_write) if extra_s3_write else [])
        stmts.append(
            iam.PolicyStatement(
                sid="S3Write",
                actions=["s3:PutObject"],
                resources=write_resources,
            )
        )

    # S3 read (if needed)
    if extra_s3_read:
        stmts.append(
            iam.PolicyStatement(
                sid="S3Read",
                actions=["s3:GetObject"],
                resources=_s3(*extra_s3_read),
            )
        )

    # Secrets
    # #499 (X-8): GetSecretValue only by default — a read-only-token Lambda has
    # no business overwriting its own (or a shared) secret. Write access
    # (UpdateSecret) is opt-in via extra_secret_actions, granted only to the
    # handful of sources that genuinely refresh + persist an OAuth token.
    if not no_secret and secret_name:
        secret_actions = ["secretsmanager:GetSecretValue"]
        if extra_secret_actions:
            secret_actions = list(set(secret_actions + extra_secret_actions))
        stmts.append(
            iam.PolicyStatement(
                sid="Secrets",
                actions=secret_actions,
                resources=[_secret_arn(secret_name, exact=secret_exact)],
            )
        )
        # #6350: a second secret the handler only READS gets its own GetSecretValue-only
        # statement, so `extra_secret_actions` (the UpdateSecret opt-in) never reaches it.
        # Always exact-named: a companion secret is by construction a sibling of another name.
        if read_only_secrets:
            stmts.append(
                iam.PolicyStatement(
                    sid="SecretsReadOnly",
                    actions=["secretsmanager:GetSecretValue"],
                    resources=[_secret_arn(name, exact=True) for name in read_only_secrets],
                )
            )

    # DLQ
    stmts.append(
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        )
    )

    # CloudWatch metrics (ADR-052): OAuth refresh writeback failures and other
    # custom ingestion metrics. PutMetricData only accepts "*" as a resource, so the
    # #5545 cloudwatch:namespace condition is the only scope it can carry.
    stmts.append(_put_metric_data_statement("CloudWatchMetrics", *metric_namespaces))

    # Extra statements
    if extra_statements:
        stmts.extend(extra_statements)

    return stmts


def ingestion_whoop() -> list[iam.PolicyStatement]:
    # #499: Whoop rotates its single-use refresh_token every run; the ONLY
    # persist path is ingestion_framework's enable_secret_writeback, which
    # calls secretsmanager.update_secret() (not put_secret_value — verified
    # against lambdas/ingestion_framework.py:592). UpdateSecret is opt-in and
    # scoped to this Lambda's own life-platform/whoop secret only.
    # TR-07 (#415): the same lambda serves the {"reconcile": true} provider-diff
    # invocation — READ-ONLY, needing only DDB Query + cloudwatch:PutMetricData +
    # the secret read/UpdateSecret already granted by _ingestion_base. No new
    # grant (mirrors ingestion_strava, whose _reconcile reuses this base).
    return _ingestion_base(
        "whoop",
        secret_name="life-platform/whoop",
        extra_secret_actions=["secretsmanager:UpdateSecret"],
        metric_namespaces=(*NS_INGEST_SHARED, NS_INGEST_RECONCILIATION),  # #5545: TR-07 provider-diff (_reconcile)
        # #5513: the only delete is the auth-breaker clear (AUTH_FAILURE row) in this source's own partition.
        delete_pks=[_source_pk("whoop")],
    )


def ingestion_notion() -> list[iam.PolicyStatement]:
    # #499: Notion uses a static integration token — no refresh, no writeback
    # (verified: no update_secret/put_secret_value call anywhere in
    # notion_lambda.py). GetSecretValue-only (the _ingestion_base default).
    return _ingestion_base(
        "notion",
        secret_name="life-platform/ingestion-keys",  # COST-B: bundled 2026-03-10
        s3_prefix="raw/matthew/notion/*",
        # #5513: two delete sites, one partition — auth_breaker.clear_failure(source_name="notion") and
        # _reconcile_deleted()'s removal of rekeyed/absent journal rows (notion_lambda.PK).
        delete_pks=[_source_pk("notion")],
    )


def ingestion_youtube() -> list[iam.PolicyStatement]:
    # #1669 (epic #1668): inbound social — YouTube via the free keyless per-channel RSS
    # feed. No paid token; the life-platform/youtube secret holds only the channel id
    # (owner-provisioned) and is read GetSecretValue-only (the _ingestion_base default —
    # no writeback). DDB GetItem (base default) is what the #1670 provenance membrane uses
    # to cross-reference the BROADCAST_ORIGIN# ledger. Raw archive under raw/matthew/youtube/*.
    #
    # #1673 (epic #1668): the fail-closed auto-publish sensitivity gate classifies every
    # origin:human post at ingestion (broadcast_sensitivity_gate) before it can appear in
    # the S4 feed. Its off-topic layer is a cheap Haiku pass via bedrock_client (ADR-062 —
    # IAM auth, no raw key), budget-gated and fail-closed, so this role needs bedrock:InvokeModel.
    #
    # #2824: that same gate's FIRST layer is the ER-06 blocked-term screen —
    # broadcast_sensitivity_gate -> privacy_guard -> content_filter_channel, whose S3 leg
    # reads config/content_filter.json (#2503 moved the vocabulary off-repo). This role had
    # s3:PutObject on raw/ and no GetObject anywhere, the exact shape #2655 fixed on the AI
    # canary. Scoped to the one object it reads.
    return _ingestion_base(
        "youtube",
        secret_name="life-platform/youtube",
        s3_prefix="raw/matthew/youtube/*",
        extra_s3_read=["config/content_filter.json"],
        metric_namespaces=(*NS_INGEST_SHARED, NS_AI),  # #5545: + the bedrock_client telemetry (sensitivity gate Haiku pass)
        # #5513: the only delete is the auth-breaker clear (AUTH_FAILURE row) in this source's own partition.
        delete_pks=[_source_pk("youtube")],
    ) + [_bedrock_statement()]


def ingestion_bluesky() -> list[iam.PolicyStatement]:
    # #1676 (epic #1668): inbound social — Bluesky via the free, keyless public AppView
    # feed. No paid token; the life-platform/bluesky secret holds only the handle
    # (owner-provisioned) and is read GetSecretValue-only (the _ingestion_base default —
    # no writeback). DDB GetItem (base default) is what the #1670 provenance membrane uses
    # to cross-reference the BROADCAST_ORIGIN# ledger. Raw archive under raw/matthew/bluesky/*.
    #
    # #1673 (epic #1668): the fail-closed auto-publish sensitivity gate classifies every
    # origin:human post at ingestion (broadcast_sensitivity_gate) before it can appear in
    # the S4 feed. Its off-topic layer is a cheap Haiku pass via bedrock_client (ADR-062 —
    # IAM auth, no raw key), budget-gated and fail-closed, so this role needs bedrock:InvokeModel.
    #
    # #2824: same gate, same missing first layer as ingestion_youtube — the ER-06
    # blocked-term screen (broadcast_sensitivity_gate -> privacy_guard ->
    # content_filter_channel) reads config/content_filter.json (#2503). Scoped to that
    # one object.
    return _ingestion_base(
        "bluesky",
        secret_name="life-platform/bluesky",
        s3_prefix="raw/matthew/bluesky/*",
        extra_s3_read=["config/content_filter.json"],
        metric_namespaces=(*NS_INGEST_SHARED, NS_AI),  # #5545: + the bedrock_client telemetry (sensitivity gate Haiku pass)
        # #5513: the only delete is the auth-breaker clear (AUTH_FAILURE row) in this source's own partition.
        delete_pks=[_source_pk("bluesky")],
    ) + [_bedrock_statement()]


def ingestion_mastodon() -> list[iam.PolicyStatement]:
    # #1676 (epic #1668): inbound social — Mastodon via each instance's free, keyless
    # public REST API. No paid token; the life-platform/mastodon secret holds only the
    # instance domain + handle (owner-provisioned) and is read GetSecretValue-only (the
    # _ingestion_base default — no writeback). DDB GetItem (base default) is what the
    # #1670 provenance membrane uses to cross-reference the BROADCAST_ORIGIN# ledger.
    # Raw archive under raw/matthew/mastodon/*.
    #
    # #1673 (epic #1668): the fail-closed auto-publish sensitivity gate classifies every
    # origin:human post at ingestion (broadcast_sensitivity_gate) before it can appear in
    # the S4 feed. Its off-topic layer is a cheap Haiku pass via bedrock_client (ADR-062 —
    # IAM auth, no raw key), budget-gated and fail-closed, so this role needs bedrock:InvokeModel.
    #
    # #2824: same gate, same missing first layer as ingestion_youtube — the ER-06
    # blocked-term screen (broadcast_sensitivity_gate -> privacy_guard ->
    # content_filter_channel) reads config/content_filter.json (#2503). Scoped to that
    # one object.
    return _ingestion_base(
        "mastodon",
        secret_name="life-platform/mastodon",
        s3_prefix="raw/matthew/mastodon/*",
        extra_s3_read=["config/content_filter.json"],
        metric_namespaces=(*NS_INGEST_SHARED, NS_AI),  # #5545: + the bedrock_client telemetry (sensitivity gate Haiku pass)
        # #5513: the only delete is the auth-breaker clear (AUTH_FAILURE row) in this source's own partition.
        delete_pks=[_source_pk("mastodon")],
    ) + [_bedrock_statement()]


def ingestion_withings() -> list[iam.PolicyStatement]:
    # #499: OAuth token refresh writes back to the secret via ingestion_framework's
    # enable_secret_writeback path, which calls secretsmanager.update_secret()
    # (not put_secret_value — verified against lambdas/ingestion_framework.py:592
    # and withings_lambda.py:249). UpdateSecret is opt-in and scoped to this
    # Lambda's own life-platform/withings secret only.
    return _ingestion_base(
        "withings",
        secret_name="life-platform/withings",
        extra_secret_actions=["secretsmanager:UpdateSecret"],
        # #5513: the only delete is the auth-breaker clear (AUTH_FAILURE row) in this source's own partition.
        delete_pks=[_source_pk("withings")],
    )


def ingestion_habitify() -> list[iam.PolicyStatement]:
    # ADR-014: life-platform/habitify has its own dedicated secret (restored 2026-03-10
    # after accidental deletion). NOT bundled in ingestion-keys — keep separate.
    return _ingestion_base(
        "habitify",
        secret_name="life-platform/habitify",
        s3_prefix="raw/matthew/habitify/*",
        # #5513: the auth-breaker clear in its own partition, plus supplement_bridge() (#4632), which deletes a
        # supplements row left holding nothing once a bridged completion is retracted (_SUPPLEMENTS_PK).
        delete_pks=[_source_pk("habitify"), _source_pk("supplements")],
    )


def ingestion_strava() -> list[iam.PolicyStatement]:
    # #499: strava rotates its refresh_token on every refresh; both the
    # ingestion_framework enable_secret_writeback path AND the lambda's own
    # _reconcile() writeback call secretsmanager.update_secret() directly
    # (not put_secret_value — verified against lambdas/ingestion/strava_lambda.py:443
    # and ingestion_framework.py:592). UpdateSecret is opt-in and scoped to this
    # Lambda's own life-platform/strava secret only.
    return _ingestion_base(
        "strava",
        secret_name="life-platform/strava",
        extra_secret_actions=["secretsmanager:UpdateSecret"],
        metric_namespaces=(*NS_INGEST_SHARED, NS_INGEST_RECONCILIATION),  # #5545: TR-07 provider-diff (_reconcile)
        # #5513: the only delete is the auth-breaker clear (AUTH_FAILURE row) in this source's own partition.
        delete_pks=[_source_pk("strava")],
    )


# ingestion_hevy_webhook() removed 2026-07-06 — see #756 / ADR-103 retire-candidate.
# The hevy-webhook FunctionURL Lambda it scoped was a standing public endpoint
# that never received traffic (Hevy has no webhook subscriptions). Handler
# source (lambdas/ingestion/hevy_webhook_lambda.py) stays in git history for
# revival if Hevy ever ships webhooks.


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


def ingestion_hevy_backfill() -> list[iam.PolicyStatement]:
    """Hevy scheduled events-cursor backfill Lambda.

    Same secret + storage as webhook, plus cursor read/write under
    USER#system / INGESTION_CURSOR#hevy.

    #3768: this role needs bedrock:InvokeModel. `_derive_training_notes` runs on ingest
    and its semantic tail is a bounded Haiku call through bedrock_client (ADR-062 — IAM
    auth, no raw key), exactly like the youtube/bluesky/mastodon roles above. Without the
    grant every call raised AccessDenied, `extract_signals` caught it and wrote
    `degraded: true`, and the derived note layer was dark from the day it shipped: the
    monthly-usage counter (`training_notes#USAGE / MONTH#...`) — bumped only AFTER a
    successful call — had no item for ANY month, while `get_freshness_status` reported
    `extractor_dark: true` with 15/15 records degraded. No budget-tier SSM grant is needed
    alongside it: `budget_guard.current_tier()` fails open to tier 0 when the parameter is
    unreadable, and the hard stop at tier 3 is enforced inside `bedrock_client.invoke`.

    #3599: + experiment-cycle (and ONLY that parameter) — this handler bundles
    `content.insight_writer`, whose write-time stamp falls back to the SSM cycle read.

    #6350: the secret grant names `life-platform/hevy` exactly (`hevy-??????`). Until then it was
    the prefix `hevy*`, which also matched `life-platform/hevy-write` — and the daily
    template-index rebuild really did read the write key through it (it borrowed
    `hevy_write_client.list_templates`). That walk now runs on the read key
    (`hevy_common.fetch_exercise_templates_page`), so this role reads ONE secret on every path:
    poll, reconcile, index rebuild, note re-extraction. GetSecretValue only — a static API key,
    nothing is written back.
    """
    return _ingestion_base(
        "hevy",
        secret_name="life-platform/hevy",
        secret_exact=True,
        s3_prefix="raw/hevy/*",
        # #412: adherence_calc reads the movement catalog + resolved template cache from S3 to map movements → Hevy template ids.
        # #3764: + the template INDEX, which this function now rebuilds daily. It reads the
        # previous copy (to refuse a shrink that would mean a partial walk) and writes the new one.
        # #6477 — OWNER-REQUIRED (additive IAM + cdk deploy LifePlatformIngestion): + raw/hevy/* READ. The hourly cardio-HR
        # rejoin re-grades a row's adherence from its raw payload when the block's heart rate lands (owner ruling 5); until
        # the grant is deployed that re-grade fails soft (AccessDenied is logged, the cardio_hr write still lands).
        # #6474 eng-9 — OWNER-REQUIRED (additive IAM + cdk deploy LifePlatformIngestion): + the template-ID alias registry.
        # adherence_calc._load_template_aliases read it on every ingest and got AccessDenied (logged 2026-12-07 -> 12-09 on
        # every run), so a workout logged under an alias template could score as "missing" against the movement it stands for.
        extra_s3_read=[
            "config/movement_catalog.json",
            "config/hevy_template_cache.json",
            "config/hevy_template_index.json",
            "config/hevy_template_aliases.json",
            "raw/hevy/*",
        ],
        extra_s3_write=["config/hevy_template_index.json"],
        # #5545: + AI (training-notes Haiku tail), Compute (insight_writer -> compute_metadata), HevyRoutine
        # (TemplateIndexRebuilt) and IngestReconciliation (the hevy provider diff).
        metric_namespaces=(*NS_INGEST_SHARED, NS_AI, NS_COMPUTE, NS_HEVY_ROUTINE, NS_INGEST_RECONCILIATION),
        # #5513: three delete sites, two partitions. In the hevy partition: auth_breaker.clear_failure
        # (source_name=SOURCE="hevy") and training.hevy_common.delete_workout_records (#475 — relocated and
        # tombstoned workouts). Under USER#system: _clear_event_failure(), the per-event quarantine counter
        # (QUARANTINE_PK). USER#system is shared with other system rows; the cursor itself is put, never deleted.
        delete_pks=[_source_pk("hevy"), "USER#system"],
        # #6603: adherence_calc reads the routine pointers through routine_repo.current_items — one BatchGetItem (#5813).
        ddb_actions=["dynamodb:PutItem", "dynamodb:GetItem", "dynamodb:UpdateItem", "dynamodb:Query", "dynamodb:BatchGetItem"],
    ) + [
        _bedrock_statement(),
        _experiment_cycle_read(),
        # #6474 eng-9 (the #5220 class): the ingest's training-notes path reaches training_charter.load_charter, and this
        # role held neither grant — `training_charter.private.json not read (AccessDenied)` on every cold start.
        _charter_twin_read(),
        _charter_twin_list(),
        # #5795 — OWNER-REQUIRED (additive IAM + cdk deploy LifePlatformIngestion): the poller starts the nightly
        # pre-draft when it writes a loaded session (ingestion/predraft_trigger.py, async `Event` invoke). Inert until
        # the function's PREDRAFT_ON_INGEST env reads `on`; the warmer's own gate (mcp/invoke_gate.py) still applies.
        iam.PolicyStatement(
            sid="PredraftOnIngestInvoke",
            actions=["lambda:InvokeFunction"],
            resources=[f"arn:aws:lambda:{REGION}:{ACCT}:function:life-platform-mcp-warmer"],
        ),
    ]  # #3599: bundles content.insight_writer (the stamp's SSM fallback)


# ingestion_macrofactor_puller() removed 2026-05-25 — see ADR-061. MF Tier 1
# (unofficial Firebase API) was blocked by App Check, code path torn down. MF
# data continues to flow via Tier 2 Dropbox export (dropbox-poll →
# macrofactor-data-ingestion).


def ingestion_journal_enrichment() -> list[iam.PolicyStatement]:
    """Journal enrichment calls Bedrock (IAM auth, ADR-062) for Haiku enrichment, no raw S3 write.

    #1756 (the #1574 diary-reaction trigger, Option A — inline in this pipeline, no new
    Lambda): the enrichment pass now also produces the coach reaction to a V3-consented
    Video Diary / Solo Recording entry, which needs two grants on top of the Bedrock +
    DDB it already had:
      - ssm:GetParameter on budget-tier — budget_guard.allow("coach_diary_reaction")
        must actually READ the tier (it fails OPEN to tier 0 without the grant, which
        would silently defeat the tier-2 pause, #1756 AC5) — and on experiment-cycle,
        for the ADR-077/#1233 cycle stamp on each stored reaction;
      - lambda:InvokeFunction on coach-quality-gate — the ADR-108 blocking gate is a
        SYNC invoke (ai_calls._enforce_quality_gate, max_regenerations=0: held ⇒ nothing
        published). Already fail-open on infra error, same as email_coach_nudge.
    """
    return [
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
        _bedrock_statement(),  # ADR-062: AI-calling enrichment role → Bedrock invoke
        iam.PolicyStatement(
            # #2824: the coach reaction resolves WHO is reacting through
            # persona_registry.load_registry(), which reads config/personas.json from S3.
            # This role had no s3:GetObject at all, so the registry read failed
            # AccessDenied and fail-softed to an empty registry — the #2469 shape
            # (a nameless, persona-free coach) on the diary-reaction path. Scoped to the
            # one object it reads.
            sid="S3ConfigRead",
            actions=["s3:GetObject"],
            resources=_s3("config/personas.json"),
        ),
        iam.PolicyStatement(
            sid="SSMRead",  # #1756: budget_guard tier gate + the ADR-077 cycle stamp
            actions=["ssm:GetParameter"],
            resources=[
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier",
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle",
            ],
        ),
        iam.PolicyStatement(
            sid="QualityGateInvoke",  # #1756: the ADR-108 blocking gate (sync, fail-open)
            actions=["lambda:InvokeFunction"],
            resources=[f"arn:aws:lambda:{REGION}:{ACCT}:function:coach-quality-gate"],
        ),
        # G1: every AI-calling role needs PutMetricData — bedrock_client.invoke()
        # emits per-feature token/EstimatedCostUSD at the chokepoint, and the
        # ADR-108 gate emits CoachQualityGateHeld when it holds a reaction. This
        # role called Bedrock without it (the emits failed AccessDenied fail-open,
        # so the enrichment cost telemetry was silently dropped). PutMetricData
        # only accepts "*" as a resource.
        # #5545: namespace-conditioned — AI (bedrock_client + the ADR-108 gate), Compute (insight_writer ->
        # compute_metadata) and the ingestion framework's DynamoDB/OAuth.
        _put_metric_data_statement("AICostMetrics", NS_AI, NS_COMPUTE, *NS_INGEST_SHARED),
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
        iam.PolicyStatement(
            sid="XRay",  # R13-XR: X-Ray active tracing
            actions=[
                "xray:PutTraceSegments",
                "xray:PutTelemetryRecords",
                "xray:GetSamplingRules",
                "xray:GetSamplingTargets",
            ],
            resources=["*"],  # X-Ray does not support resource-level restrictions
        ),
    ]


def ingestion_social_enrichment() -> list[iam.PolicyStatement]:
    """Social-post enrichment (#1671, epic #1668): Haiku extraction over ingested
    inbound-social posts (youtube …), written back in place. Same least-privilege shape as
    journal enrichment — DDB read/write to enrich the SAME record, Bedrock for
    Haiku (ADR-062), no raw S3 write (the ingestion Lambda already archived the post).

    #1675 (the #1574 reaction mechanism extended to this channel, Option A — inline in
    this pipeline, no new Lambda): the enrichment pass now also produces the coach
    reaction to a membrane-cleared public post, which needs the SAME three grants #1756
    added to the journal-enrichment role for the identical reason:
      - ssm:GetParameter on budget-tier — budget_guard.allow("coach_social_reaction")
        must actually READ the tier (it fails OPEN to tier 0 without the grant, which
        would silently defeat the band-2 pause) — and on experiment-cycle, for the
        ADR-077/#1233 cycle stamp on each stored reaction;
      - lambda:InvokeFunction on coach-quality-gate — the ADR-108 blocking gate is a
        SYNC invoke (ai_calls._enforce_quality_gate, max_regenerations=0: held ⇒ nothing
        published). Fail-open on infra error, same as the journal-enrichment role;
      - cloudwatch:PutMetricData (G1) — this role already called Bedrock WITHOUT it, so
        the per-feature token/EstimatedCostUSD emits at the chokepoint were failing
        AccessDenied fail-open and the enrichment cost telemetry was silently dropped.
        Fixed here rather than left, since the reaction adds a second spender.
    """
    return [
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
        _bedrock_statement(),  # ADR-062: AI-calling enrichment role → Bedrock invoke
        iam.PolicyStatement(
            # #2824: same gap as ingestion_journal_enrichment — the coach reaction
            # resolves its persona through persona_registry.load_registry(), which reads
            # config/personas.json from S3, and this role had no s3:GetObject at all.
            # Scoped to the one object it reads.
            sid="S3ConfigRead",
            actions=["s3:GetObject"],
            resources=_s3("config/personas.json"),
        ),
        iam.PolicyStatement(
            sid="SSMRead",  # #1675: budget_guard tier gate + the ADR-077 cycle stamp
            actions=["ssm:GetParameter"],
            resources=[
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/budget-tier",
                f"arn:aws:ssm:{REGION}:{ACCT}:parameter/life-platform/experiment-cycle",
            ],
        ),
        iam.PolicyStatement(
            sid="QualityGateInvoke",  # #1675: the ADR-108 blocking gate (sync, fail-open)
            actions=["lambda:InvokeFunction"],
            resources=[f"arn:aws:lambda:{REGION}:{ACCT}:function:coach-quality-gate"],
        ),
        # G1: every AI-calling role needs PutMetricData — bedrock_client.invoke()
        # emits per-feature token/EstimatedCostUSD at the chokepoint, and the
        # ADR-108 gate emits CoachQualityGateHeld when it holds a reaction.
        # PutMetricData only accepts "*" as a resource.
        # #5545: namespace-conditioned — AI (bedrock_client + the ADR-108 gate), Compute (insight_writer ->
        # compute_metadata) and the ingestion framework's DynamoDB/OAuth.
        _put_metric_data_statement("AICostMetrics", NS_AI, NS_COMPUTE, *NS_INGEST_SHARED),
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
        iam.PolicyStatement(
            sid="XRay",  # R13-XR: X-Ray active tracing
            actions=[
                "xray:PutTraceSegments",
                "xray:PutTelemetryRecords",
                "xray:GetSamplingRules",
                "xray:GetSamplingTargets",
            ],
            resources=["*"],  # X-Ray does not support resource-level restrictions
        ),
    ]


def ingestion_todoist() -> list[iam.PolicyStatement]:
    # #499: Todoist uses a static API token — no refresh, no writeback
    # (verified: no update_secret/put_secret_value call anywhere in
    # todoist_lambda.py). GetSecretValue-only (the _ingestion_base default).
    return _ingestion_base(
        "todoist",
        secret_name="life-platform/ingestion-keys",  # COST-B: bundled 2026-03-10
        s3_prefix="raw/todoist/*",  # NOTE: no matthew/ prefix — Lambda writes to raw/todoist/ directly
        # #5513: the only delete is the auth-breaker clear (AUTH_FAILURE row) in this source's own partition.
        delete_pks=[_source_pk("todoist")],
    )


def ingestion_eightsleep() -> list[iam.PolicyStatement]:
    # #499: eightsleep_lambda.save_secret() calls secretsmanager.update_secret()
    # directly (OAuth token writeback), and ingestion_framework's
    # enable_secret_writeback=True path does too — verified at
    # lambdas/ingestion/eightsleep_lambda.py (save_secret). UpdateSecret is opt-in
    # and scoped to this Lambda's own life-platform/eightsleep secret only.
    #
    # #6350: the function reads TWO secrets, and both are named exactly. Until then the one
    # prefix `eightsleep*` carried both, which hid the second read (nothing named it) and put
    # UpdateSecret on it as well:
    #   life-platform/eightsleep         GetSecretValue + UpdateSecret — account login + the token
    #                                    cache, rewritten on every re-login (get_secret/save_secret
    #                                    and ingestion_framework's writeback).
    #   life-platform/eightsleep-client  GetSecretValue ONLY — the app client id/secret, read by
    #                                    _get_es_client_creds() on every login() (there is no
    #                                    refresh endpoint, so every token expiry is a login).
    # Dropping the second grant fails SOFT: the read is caught, login() posts empty client
    # credentials, the vendor answers 401 and the auth breaker latches for 24h.
    return _ingestion_base(
        "eightsleep",
        secret_name="life-platform/eightsleep",
        secret_exact=True,
        extra_secret_actions=["secretsmanager:UpdateSecret"],
        read_only_secrets=["life-platform/eightsleep-client"],
        # #5513: the only delete is the auth-breaker clear (AUTH_FAILURE row) in this source's own partition.
        delete_pks=[_source_pk("eightsleep")],
    )


def ingestion_activity_enrichment() -> list[iam.PolicyStatement]:
    """Activity enrichment calls Bedrock (IAM auth, ADR-062) for Haiku enrichment, no raw S3 write."""
    return [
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
        _bedrock_statement(),  # ADR-062: AI-calling enrichment role → Bedrock invoke
        # #3563: the only non-email role in the measured set. No live denial is on
        # record for it (the function's Bedrock path did not run in the 30d window),
        # so this is fixed as the same structural pairing, not as a measured incident.
        _bedrock_telemetry_statement(),
        _put_metric_data_statement("SharedModuleMetrics", NS_COMPUTE, *NS_INGEST_SHARED),  # #5545: compute_metadata + framework
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
        iam.PolicyStatement(
            sid="XRay",  # R13-XR: X-Ray active tracing
            actions=[
                "xray:PutTraceSegments",
                "xray:PutTelemetryRecords",
                "xray:GetSamplingRules",
                "xray:GetSamplingTargets",
            ],
            resources=["*"],  # X-Ray does not support resource-level restrictions
        ),
    ]


def ingestion_macrofactor() -> list[iam.PolicyStatement]:
    """MacroFactor: DDB write + S3 raw/macrofactor, reads CSV from uploads/macrofactor/.

    #5513: NO DeleteItem. This handler is S3-triggered, does not run through the SIMP-2
    `run_ingestion` loop and never touches the auth breaker; no `delete_item` is reachable
    from it (tests/test_role_family_write_scope.py derives that), so it passes no `delete_pks`.
    """
    return _ingestion_base(
        "macrofactor",
        no_secret=True,
        extra_s3_read=["uploads/macrofactor/*"],
    )


def ingestion_weather() -> list[iam.PolicyStatement]:
    """Weather: DDB write + S3 raw/weather (legacy X-9 prefix, no user segment), no secrets.

    #1949: the 2026-03-09 IAM migration (8426d0e) shipped this role "DDB write
    only, no S3" while weather_lambda.py kept s3_archive_prefix="raw/weather" —
    the framework's swallowed AccessDenied killed the raw archive silently for
    ~5 months (newest object stayed 2026/03/2026-03-09.json). The archive is the
    intended posture (the lambda never stopped attempting the write), so the
    grant is restored here; tests/test_raw_archive_role_parity.py now pins every
    s3_archive_prefix to a role that can actually write it.
    """
    return [
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:PutItem", "dynamodb:GetItem", "dynamodb:Query"],
            resources=[TABLE_ARN],
        ),
        iam.PolicyStatement(
            sid="S3Write",
            actions=["s3:PutObject"],
            # Legacy raw layout — raw/weather/{YYYY}/{MM}/{YYYY-MM-DD}.json, no
            # user segment (X-9/#498; the registry's raw_layout facet is canon).
            resources=_s3("raw/weather/*"),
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
        # #5906: run_ingestion's breaker hooks (common.auth_breaker) emit LifePlatform/OAuth
        # IngestAuthHealthy on every clean run — 28 AccessDenied in 14 days before this — and
        # _store_item -> item_size_guard.safe_put_item emits LifePlatform/DynamoDB on a large item.
        _put_metric_data_statement("CloudWatchMetrics", *NS_INGEST_SHARED),
    ]


def ingestion_dropbox() -> list[iam.PolicyStatement]:
    # #499: Dropbox uses a static app token — no refresh, no writeback
    # (verified: no update_secret/put_secret_value call anywhere in
    # dropbox_lambda.py). GetSecretValue-only (the _ingestion_base default).
    return _ingestion_base(
        "dropbox",
        secret_name="life-platform/ingestion-keys",  # COST-B: bundled 2026-03-10
        s3_prefix="uploads/macrofactor/*",  # dropbox writes MacroFactor CSVs here
        extra_s3_read=["uploads/macrofactor/*"],
        # #5513: dropbox_poll calls auth_breaker.clear_failure(source_name="dropbox") directly (no SIMP-2 run).
        delete_pks=[_source_pk("dropbox")],
    )


# ingestion_apple_health() deleted 2026-07-04 (#474/D-5, ADR-103): the XML import
# lambda was a latent full-replace clobber of HAE-merged records with no S3
# trigger — retired; the HAE webhook is the sole apple_health writer.


def ingestion_hae() -> list[iam.PolicyStatement]:
    """Health Auto Export webhook: API Gateway trigger, DDB + S3 write.

    R8 Finding-2 fix: Added Secrets Manager access for Bearer token auth.
    (Note: a dedicated life-platform/webhook-key existed in early 2026 but was
    deleted 2026-03-14 per HANDOVER_v3.7.84; the new name below is deliberately different.)

    Already GetSecretValue-only (#499/X-8) — never had UpdateSecret.

    #5513 (c), the split #499 deferred: the token moved out of the shared
    life-platform/ingestion-keys bundle (notion/todoist/habitify/dropbox keys too) into
    its own life-platform/hae-webhook secret, the only one
    `ingestion/health_auto_export_auth.get_api_key` reads. The cutover (#6098) granted
    both while the code fell back to the bundle; the soak saw no fallback read, so this
    role now reads ONLY the dedicated secret — a leaked webhook role reads one token, not
    five services' keys (pinned in tests/test_secret_grant_exact_6350.py `EXPECTED`).
    """
    return [
        iam.PolicyStatement(
            sid="DynamoDB",
            actions=["dynamodb:PutItem", "dynamodb:GetItem", "dynamodb:UpdateItem", "dynamodb:Query"],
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
            # R8-ST7: tightened from raw/matthew/* to explicit HAE sub-paths (2026-03-14)
            resources=_s3(
                "raw/matthew/cgm_readings/*",
                "raw/matthew/blood_pressure/*",
                "raw/matthew/state_of_mind/*",
                "raw/matthew/workouts/*",
                "raw/matthew/health_auto_export/*",
                "raw/matthew/additive_readings/*",
            ),
        ),
        # #4626 (found 2026-10-17 by the #4628 lane): every one of these four day files is
        # read-merge-dedup-put (`health_auto_export_archive.py`), and on a read error other than
        # NoSuchKey the writer logs at WARNING and puts the delivery alone — so with PutObject and
        # no GetObject the live role OVERWROTE each day file with only the latest delivery
        # (`/aws/lambda/health-auto-export-webhook`: `s3_read_workouts raw/matthew/workouts/
        # 2026/10/11.json: … AccessDenied … s3:GetObject`). The missing-key case is answered as
        # NoSuchKey by the bucket-level ListBucket below (#4962). Same four trees as S3Write —
        # the registry's `sub_layouts` prefixes (tests/test_hae_getobject_grant_4626.py).
        iam.PolicyStatement(
            sid="S3ReadDayFiles",
            actions=["s3:GetObject"],
            resources=_s3(
                "raw/matthew/cgm_readings/*",
                "raw/matthew/blood_pressure/*",
                "raw/matthew/state_of_mind/*",
                "raw/matthew/workouts/*",
            ),
        ),
        # #4628 (Q2 b): the additive day value is the sum of the per-reading archive, so the
        # webhook READS back the day's object before merging. ListBucket is what makes S3 answer
        # a not-yet-written day with NoSuchKey (an empty day) instead of AccessDenied — which the
        # writer must treat as "archive unavailable" and fall back to the legacy write, so without
        # it the first delivery of every day would fall back and the object would never exist.
        # Bucket-level and UNCONDITIONED on purpose: `s3:prefix` is a ListBucket-request key, and
        # whether S3's implicit 404-vs-403 check on a GetObject honours it is not documented —
        # the fleet default (lambda_helpers) grants this same unconditioned form. Key names only.
        iam.PolicyStatement(
            sid="S3ReadAdditiveReadings",
            actions=["s3:GetObject"],
            resources=_s3("raw/matthew/additive_readings/*"),
        ),
        iam.PolicyStatement(
            sid="S3ListAdditiveReadings",
            actions=["s3:ListBucket"],
            resources=[BUCKET_ARN],
        ),
        iam.PolicyStatement(
            sid="Secrets",
            actions=["secretsmanager:GetSecretValue"],
            # #5513 (c): the dedicated token and nothing else — `exact` (`name-??????`) so no future
            # `life-platform/hae-webhook-*` sibling rides along on the prefix (#6350).
            resources=[_secret_arn("life-platform/hae-webhook", exact=True)],
        ),
        iam.PolicyStatement(
            sid="DLQ",
            actions=["sqs:SendMessage"],
            resources=[DLQ_ARN],
        ),
    ]
