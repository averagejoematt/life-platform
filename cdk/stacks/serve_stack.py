"""
ServeStack — the public serving path (#793 / R22-ARCH-02).

The reader-facing API lambdas (site-api, site-api-ai) were split out of
LifePlatformOperational on 2026-07-08 so that ops-motivated deploy holds on the
15+ internal lambdas can never freeze the public serving path again, and vice
versa: stack boundaries now match change cadence and failure domains.

The physical resources were MOVED here from LifePlatformOperational with
`cdk refactor` (CloudFormation stack refactoring) — function names AND the two
Function URLs are unchanged. That matters: the Function URL subdomains are
pinned as static strings in cdk.json (`site_api_fn_url_domain`,
`site_api_ai_fn_url_domain`) and baked into the CloudFront origins in
web_stack (us-east-1). The URLs must never be deleted/recreated — a new URL
gets a new random subdomain and silently severs CloudFront.

Lambdas (2):
  life-platform-site-api      Function URL (via CloudFront /api/*) — read-mostly data endpoints
  life-platform-site-api-ai   Function URL (via CloudFront) — /api/ask + /api/board_ask

Ownership (#794, unchanged by the move): CDK owns the function definition,
IAM role, env vars, and alarms; deploy/deploy_site_api.sh remains the
sanctioned fast CODE path — both channels stage the identical
deploy/build_bundle.py full-tree bundle (ADR-131).
"""

import aws_cdk as cdk
from aws_cdk import (
    Duration,
    Stack,
    aws_cloudwatch as cloudwatch,
    aws_cloudwatch_actions as cw_actions,
    aws_dynamodb as dynamodb,
    aws_lambda as _lambda,
    aws_s3 as s3,
    aws_sns as sns,
)

from stacks import role_policies as rp
from stacks.constants import TABLE_NAME  # CONF-01 / #936: one source for the table name (DR cutover)
from stacks.lambda_helpers import add_table_schedule, create_platform_lambda, table_schedule
from stacks.reader_audience import URGENT_TOPIC_NAME, route_reader_audience  # #3499
from stacks.secrets_helpers import site_api_origin_secret_value

# #1328: every Lambda this stack defines gets a Throttles alarm — a throttle on
# the public serving path is a synchronous 429 to a real reader, never an
# unobserved event. tests/test_serve_throttles_alarms.py asserts this tuple
# covers every create_platform_lambda(function_name=...) in this file.
THROTTLE_ALARMED_FUNCTIONS = (
    ("life-platform-site-api", "SiteApiThrottles"),
    ("life-platform-site-api-ai", "SiteApiAiThrottles"),
    ("telegram-coach-worker", "TelegramWorkerThrottles"),
    ("telegram-webhook", "TelegramWebhookThrottles"),
)

REGION = "us-west-2"
ACCT = "205930651321"
LIFE_PLATFORM_TABLE = TABLE_NAME
LIFE_PLATFORM_BUCKET = "matthew-life-platform"
DIGEST_TOPIC_ARN = f"arn:aws:sns:{REGION}:{ACCT}:life-platform-alerts-digest"
ALERTS_TOPIC_ARN = f"arn:aws:sns:{REGION}:{ACCT}:{URGENT_TOPIC_NAME}"  # #3499: ADR-052 tier 1, real-time
# A 5-minute period counts toward `site-api-p95-latency-sustained` only when at least this many
# requests arrived in it. Below it "p95" is one or two cold loads, not readers waiting: on
# 2026-11-21 02:00-03:45 PT one /api/predictions request every ~10 min (5-7 s cold each)
# sent 8 urgent emails, because CloudWatch looks back past empty periods and read three lone
# requests 30 minutes apart as "15 minutes sustained". Median traffic is 2 requests / 5 min.
LATENCY_TRAFFIC_FLOOR = 10


class ServeStack(Stack):
    def __init__(self, scope, construct_id, **kwargs):
        super().__init__(scope, construct_id, **kwargs)
        # `-c serve_bootstrap=1` synthesizes an EMPTY stack (CDKMetadata only):
        # `cdk refactor` cannot create the destination stack, so the migration
        # is (1) deploy empty shell, (2) refactor moves the resources in.
        # Harmless to keep for a future re-bootstrap; never set it in normal use.
        if self.node.try_get_context("serve_bootstrap"):
            return

        local_table = dynamodb.Table.from_table_name(self, "LifePlatformTable", LIFE_PLATFORM_TABLE)
        local_bucket = s3.Bucket.from_bucket_name(self, "LifePlatformBucket", LIFE_PLATFORM_BUCKET)
        local_digest_topic = sns.Topic.from_topic_arn(self, "DigestTopic", DIGEST_TOPIC_ARN)
        # #3499: the urgent tier. Only reader-audience alarms reach it from this stack,
        # and the facet — not this file — decides which those are (see the block after
        # the alarm declarations below).
        local_alerts_topic = sns.Topic.from_topic_arn(self, "AlertsTopic", ALERTS_TOPIC_ARN)

        # #815 (R22-SEC-03): one read, reused for both Lambdas below. web_stack.py
        # calls the SAME helper (own construct instance, same underlying secret
        # ARN) to set the matching CloudFront custom origin header — see
        # stacks/secrets_helpers.py for why this can never drift between the two.
        site_api_origin_secret = site_api_origin_secret_value(self)

        # ── Site API Lambda — life-platform-site-api (R17-09: moved from web_stack us-east-1)
        # Read-only. DynamoDB same-region (eliminates cross-region latency).
        # Function URL is a global HTTPS endpoint — CloudFront in us-east-1 can origin to it.
        site_api_fn = create_platform_lambda(
            self,
            "SiteApiLambda",
            function_name="life-platform-site-api",
            source_file="lambdas/web/site_api_lambda.py",
            handler="web.site_api_lambda.lambda_handler",
            table=local_table,
            bucket=local_bucket,
            dlq=None,
            alerts_topic=None,
            custom_policies=rp.site_api(),
            timeout_seconds=30,  # Phase 1.6 (2026-05-16): 15s→30s. Matches CloudFront default; complex /api/changes-since queries hit 15s ceiling.
            # #1527 (2026-07-19): 256→1024. Lambda CPU scales with memory; at 256MB
            # (~1/6 vCPU) the career-backed predictions/calibration endpoints were
            # GIL-bound deserializing 8 coaches' PREDICTION# partitions (~2.2s at
            # origin even after the fetches went concurrent+projected) vs the
            # /method/board/ 2500ms LCP budget. ~4× CPU ≈ same per-request cost
            # (4× the GB-s rate for ~1/4 the ms) at this traffic.
            # #6271 (owner, 2026-12-08): 1024→1769, one full vCPU. A bounded trace showed /api/edition
            # CPU-bound (~66% botocore/boto3 response parsing on ~0.58 vCPU), est. ~5.0s → ~2.9-3.2s;
            # +$0-1.15/mo at this traffic. No caching or redesign.
            memory_mb=1769,
            environment={
                "USER_ID": "matthew",
                "TABLE_NAME": TABLE_NAME,
                "S3_BUCKET": "matthew-life-platform",
                "S3_REGION": "us-west-2",
                "CORS_ORIGIN": "https://averagejoematt.com",
                "SITE_API_ORIGIN_SECRET": site_api_origin_secret,  # #815 R22-SEC-03
                # #6194 (owner ruling 2026-11-22): weeks 8, 9 and 11 are retired; serve the retired state (#6178).
                "CHAPTERS_RETIRED_STATE": "on",
            },
            # #794: CDK owns this function's definition (role, env, alarms); the
            # code asset is the shared staged full-tree bundle (build_bundle.py
            # via lambda_helpers.staged_tree_asset()) — the SAME bundle shape
            # deploy_site_api.sh ships for hot deploys, so the two channels can
            # never drift apart in package layout (ADR-131 / #781 retired the
            # shared layer this comment used to reference).
        )
        site_api_url = site_api_fn.add_function_url(
            auth_type=_lambda.FunctionUrlAuthType.NONE,
            cors=_lambda.FunctionUrlCorsOptions(
                allowed_origins=["https://averagejoematt.com", "https://www.averagejoematt.com"],
                allowed_methods=[_lambda.HttpMethod.GET, _lambda.HttpMethod.POST],
                allowed_headers=["Content-Type"],
            ),
        )

        site_api_fn_url_domain = cdk.Fn.select(2, cdk.Fn.split("/", site_api_url.url))

        # ADR-036 fix: cap data Lambda concurrency to isolate from AI traffic spikes
        # 2026-06-17: account concurrency quota raised to 100 (AWS case 177921309700709) — enabled.
        # #1328 (2026-07-18): 5 → 20. The cap of 5 BOUND daily — ConcurrentExecutions
        # Max hit 5.0 every day 07-10..07-17 and readers ate 627 synchronous 429s
        # over 30d (peak 110/day) while monitoring showed green. 20 = 4× the
        # measured saturation point, still leaves 78 unreserved of the 100 account
        # limit (site-api-ai holds 2). Sized against measured traffic, not load
        # testing — see docs/RESERVED_CONCURRENCY.md.
        site_api_fn.node.default_child.add_property_override("ReservedConcurrentExecutions", 20)

        # ── Site API AI Lambda — /api/ask + /api/board_ask (split from site-api for blast radius isolation)
        # Separate Lambda for AI endpoints: sequential Haiku calls can take 3-20s.
        # Reserved concurrency=2 prevents AI traffic from starving data endpoints.
        site_api_ai_fn = create_platform_lambda(
            self,
            "SiteApiAiLambda",
            function_name="life-platform-site-api-ai",
            source_file="lambdas/web/site_api_ai_lambda.py",
            handler="web.site_api_ai_lambda.lambda_handler",
            table=local_table,
            bucket=local_bucket,
            dlq=None,
            alerts_topic=None,
            custom_policies=rp.site_api_ai(),
            timeout_seconds=30,  # AI calls take 3-5s each; board_ask chains up to 6
            memory_mb=256,
            environment={
                "USER_ID": "matthew",
                "TABLE_NAME": TABLE_NAME,
                "S3_BUCKET": "matthew-life-platform",
                "S3_REGION": "us-west-2",
                "CORS_ORIGIN": "https://averagejoematt.com",
                "SITE_API_ORIGIN_SECRET": site_api_origin_secret,  # #815 R22-SEC-03
            },
            # #794: same staged full-tree bundle as site-api above — no layer (ADR-131).
        )
        # Cap AI Lambda concurrency — 2 concurrent is enough for personal site traffic
        # 2026-06-17: account concurrency quota raised to 100 (AWS case 177921309700709) — enabled.
        site_api_ai_fn.node.default_child.add_property_override("ReservedConcurrentExecutions", 2)

        # ── #809: site-api-ai error alarm (adopted from the 2026-05-25 orphan batch) ──
        # site-api-ai is SYNC (Function URL) — the ADR-116 DLQ path can't cover it,
        # so it keeps a real Errors alarm.
        #
        # #3500 (owner ruling 2026-09-05, #3606 item 18.3 — "FIX, do not delete"):
        # threshold 3 -> 1, RE-DERIVED from this surface's own measured traffic
        # instead of inherited from another one. The old comment read "Threshold ≥3/hr
        # like slo-mcp-availability", and that is precisely the defect: slo-mcp-
        # availability guards a surface with a median of 5 invocations/hr, so 3/hr is
        # reachable there; site-api-ai's failing SUB-surface (/api/board_ask) saw ~8
        # gate attempts in 7 days. Measured (2026-09-05 review, CTO-2): across the 34h
        # launch outage 2026-08-31T12Z→09-01T22Z the function emitted 2 Errors TOTAL
        # (max 1.0 in any hour, n=15 hourly points); 14-day daily Errors ≤ 1; 30-day
        # max hourly Errors = 5, once. A 100% failure of the board sub-surface could
        # not reach 3 in an hour, so the alarm was unfirable for the outage class it
        # exists to catch — the #3413 P1 was found by the canary, not by this.
        # The cost of 1 is one digest LINE on a single transient Bedrock hiccup (this
        # alarm is digest-routed, never paging — verified below, unchanged by #3500),
        # which is the correct trade against a silent reader-facing outage.
        # Replaces the misnamed live orphan
        # `life-platform-life-platform-site-api-ai-errors` (deleted after deploy).
        site_api_ai_errors = cloudwatch.Alarm(
            self,
            "SiteApiAiErrorsAlarm",
            alarm_name="site-api-ai-errors",
            metric=cloudwatch.Metric(
                namespace="AWS/Lambda",
                metric_name="Errors",
                dimensions_map={"FunctionName": "life-platform-site-api-ai"},
                period=Duration.seconds(3600),
                statistic="Sum",
            ),
            evaluation_periods=1,
            threshold=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        site_api_ai_errors.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        site_api_ai_url = site_api_ai_fn.add_function_url(
            auth_type=_lambda.FunctionUrlAuthType.NONE,
            cors=_lambda.FunctionUrlCorsOptions(
                allowed_origins=["https://averagejoematt.com", "https://www.averagejoematt.com"],
                allowed_methods=[_lambda.HttpMethod.POST],
                allowed_headers=["Content-Type", "X-Subscriber-Token"],
            ),
        )

        site_api_ai_fn_url_domain = cdk.Fn.select(2, cdk.Fn.split("/", site_api_ai_url.url))

        # ── Site API CloudWatch alarms (moved from web_stack — alarms must be same region as Lambda)
        GTE = cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD

        site_api_errors = cloudwatch.Metric(
            namespace="AWS/Lambda",
            metric_name="Errors",
            dimensions_map={"FunctionName": "life-platform-site-api"},
            period=Duration.minutes(5),
            statistic="Sum",
        )
        site_api_invocations = cloudwatch.Metric(
            namespace="AWS/Lambda",
            metric_name="Invocations",
            dimensions_map={"FunctionName": "life-platform-site-api"},
            period=Duration.minutes(5),
            statistic="Sum",
        )
        site_api_duration_p95 = cloudwatch.Metric(
            namespace="AWS/Lambda",
            metric_name="Duration",
            dimensions_map={"FunctionName": "life-platform-site-api"},
            period=Duration.minutes(5),
            statistic="p95",
        )
        site_api_duration_p50 = cloudwatch.Metric(
            namespace="AWS/Lambda",
            metric_name="Duration",
            dimensions_map={"FunctionName": "life-platform-site-api"},
            period=Duration.minutes(5),
            statistic="p50",
        )
        _ = site_api_duration_p50  # kept for parity with the pre-move section (dashboard candidate)

        # ADR-050: site-api alarms route to digest. The canary covers true outages
        # (CanaryS3Fail / CanaryDDBFail fire urgently); these are degradation signals.
        _site_api_errors_alarm = cloudwatch.Alarm(
            self,
            "SiteApiErrors",
            alarm_name="site-api-errors",
            metric=site_api_errors,
            threshold=1,
            evaluation_periods=1,
            comparison_operator=GTE,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        _site_api_errors_alarm.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        # ── #2819: the handled-5xx detector ──
        # `site-api-errors` above watches AWS/Lambda Errors, which counts only
        # RAISED exceptions. The handler's top-level `except` returns
        # `_error(500, …)` instead of re-raising, so a route can serve 500s
        # indefinitely at Errors=0 — /api/fulfillment_ritual did exactly that for
        # ~4h on 2026-07-19 with no alarm. `Handled5xx` is emitted from the error
        # envelope in site_api_common (both serving lambdas) and alarmed here on
        # the dimensionless AGGREGATE, so one alarm covers all ~134 routes; the
        # per-Route dimension of the same metric names the failing door.
        # Threshold 5/15min: a single transient DDB timeout stays quiet, a route
        # that is actually broken does not.
        _site_api_handled_5xx = cloudwatch.Alarm(
            self,
            "SiteApiHandled5xx",
            alarm_name="site-api-handled-5xx",
            metric=cloudwatch.Metric(
                namespace="LifePlatform/SiteAPI",
                metric_name="Handled5xx",
                period=Duration.minutes(15),
                statistic="Sum",
            ),
            threshold=5,
            evaluation_periods=1,
            comparison_operator=GTE,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        _site_api_handled_5xx.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        # ── #3002: the content-filter fallback watch ──
        # `ContentFilterFallback` = the privacy content filter could not load its
        # off-repo vocabulary (#2503) and is serving the fail-closed sentinel.
        # Until #3002 it was emitted into a CASING TWIN namespace (lowercase-i
        # `SiteApi` — CloudWatch namespaces are case-sensitive) that no alarm
        # or dashboard read, and a real 9-day
        # fallback episode (2026-03-21 → 29, 62 datapoints, peak 16/day) passed
        # unwatched. Threshold per ADR-105, from the metric's measured
        # distribution rather than a guess: it is zero-inflated — 0/day for the
        # ~5 months since that episode — so ANY datapoint is an incident and
        # Sum >= 1/day is the distribution-derived threshold, not a default.
        # Digest severity (ADR-050): the filter fails CLOSED, so a fallback
        # over-hides rather than leaks — degradation, not breach. The namespace
        # literal here is pinned to lambdas/common/metric_namespaces.py by
        # tests/test_site_api_namespace_guard_3002.py (CDK is synth-time and
        # does not import lambda modules).
        _site_api_content_filter_fallback = cloudwatch.Alarm(
            self,
            "SiteApiContentFilterFallback",
            alarm_name="site-api-content-filter-fallback",
            metric=cloudwatch.Metric(
                namespace="LifePlatform/SiteAPI",
                metric_name="ContentFilterFallback",
                period=Duration.days(1),
                statistic="Sum",
            ),
            threshold=1,
            evaluation_periods=1,
            comparison_operator=GTE,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        _site_api_content_filter_fallback.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        # ── #5821: latency is two tiers — a digest blip and an urgent sustained hold ──
        # `site-api-p95-latency-high` (one 5-minute period) is the digest-only early signal:
        # ADR-052 puts latency on the digest, and on a low-traffic Lambda one period's p95 is
        # mostly a few cold loads (16 of 16 episodes in the week to 2026-11-11 cleared within
        # one period, each one an urgent email via #3499). Owner ruling 2026-11-11: email only
        # when the slowness is SUSTAINED for 15 minutes — `site-api-p95-latency-sustained`,
        # the same metric and threshold held for 3 of 3 periods, carries the reader-audience
        # tag (scripts/platform_model_alarms.py) and so the urgent route.
        _site_api_latency_alarm = cloudwatch.Alarm(
            self,
            "SiteApiLatencyHigh",
            alarm_name="site-api-p95-latency-high",
            alarm_description=(
                "Digest-only early signal (#5821): site-api p95 Duration >= 5 s in one 5-minute period. "
                "Usually a few cold loads; the urgent tier is site-api-p95-latency-sustained (15 min)."
            ),
            metric=site_api_duration_p95,
            threshold=5000,
            evaluation_periods=1,
            comparison_operator=GTE,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        _site_api_latency_alarm.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        # p95 where the period had real traffic, else 0 — so a quiet-night trickle of cold
        # loads can never assemble "3 of 3" (LATENCY_TRAFFIC_FLOOR above).
        site_api_latency_with_traffic = cloudwatch.MathExpression(
            expression=f"IF(inv >= {LATENCY_TRAFFIC_FLOOR}, p95, 0)",
            using_metrics={"inv": site_api_invocations, "p95": site_api_duration_p95},
            label="site-api p95 Duration (periods with traffic)",
            period=Duration.minutes(5),
        )
        _site_api_latency_sustained_alarm = cloudwatch.Alarm(
            self,
            "SiteApiLatencySustained",
            alarm_name="site-api-p95-latency-sustained",
            alarm_description=(
                "Readers are waiting (#5821): site-api p95 Duration >= 5 s in 3 of 3 consecutive 5-minute "
                "periods (15 minutes sustained). Digest + urgent email (reader-audience facet). "
                "Check recent site-api deploys and /api/edition upstream latency first. A period counts only "
                f"with >= {LATENCY_TRAFFIC_FLOOR} requests in it (a lone cold load is not readers waiting)."
            ),
            metric=site_api_latency_with_traffic,
            threshold=5000,
            evaluation_periods=3,
            datapoints_to_alarm=3,
            comparison_operator=GTE,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        _site_api_latency_sustained_alarm.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        # #5821: digest-only by owner ruling 2026-11-11 (READER_AUDIENCE_DIGEST_ONLY) — the
        # reader-audience escalation tag stays, the urgent email does not.
        # #5821 fix 4 (2026-12-11): retuned from ">= 200 in 1 of 1" (busy traffic) to ">= 400 in
        # 3 of 3" (sustained abuse). Measured, Sum(Invocations) per 5 min over the 62 days to
        # 2026-12-11 (17,856 periods): mean 17.8, p99 290, max 833. The old rule fired 57 times in
        # the 15 days to 2026-12-11 (describe-alarm-history), about 4 a day. One fire most days is the
        # 15:35Z period, which lines up with the 15:30Z web-preview-deploy cron. Every fire was a short
        # burst: no 5-minute period at >= 400 was ever followed by another one, and runs at >= 200
        # never lasted more than 3 periods. The new rule, ">= 400 for 15 minutes" (>= 1,200 requests,
        # >= 1.3 req/s held), fired 0 times in the 62 days, even with the empty periods between
        # bursts skipped (CloudWatch looks back past them).
        # A short burst that actually hurts readers saturates the reserved concurrency of 20, and
        # site-api-throttles (urgent) catches that first.
        _site_api_spike_alarm = cloudwatch.Alarm(
            self,
            "SiteApiInvocationSpike",
            alarm_name="site-api-invocation-spike",
            alarm_description=(
                "Sustained traffic (#5821): site-api Invocations >= 400 in each of 3 consecutive 5-minute "
                "periods (15 minutes held). Busy traffic, including the platform's own CI/QA sweeps, comes in single "
                "5-minute bursts and does not reach this. Digest only; escalates on first red via the reader-audience tag. A fire is the "
                "no-WAF revisit trigger in docs/PROPORTIONALITY.md."
            ),
            metric=site_api_invocations,
            threshold=400,
            evaluation_periods=3,
            datapoints_to_alarm=3,
            comparison_operator=GTE,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        _site_api_spike_alarm.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        # #6114: the reader-call door (web/site_api_reader_call.py) emits ReaderCallAccepted (dimensionless EMF) per
        # accepted reader call. Threshold from measured traffic (Logs Insights over the site-api log group,
        # 2026-10-17 -> 2026-11-16): 6 POSTs to ALL existing reader write doors in 30 days. One network may make one
        # call per open call (3 open at most so far) and 30 taps an hour, so 60 accepted calls in one hour needs at
        # least 20 distinct networks inside an hour — an unusual spike for this site, never a quiet day. Digest only;
        # the runtime kill switch (SSM /life-platform/reader-call = off) is the response. docs/RUNBOOK.md.
        _reader_call_spike = cloudwatch.Alarm(
            self,
            "ReaderCallAcceptedSpike",
            alarm_name="reader-call-accepted-spike",
            alarm_description=(
                "Reader calls (#6114): >= 60 accepted reader calls in one hour. Digest only. If unwelcome, shut the "
                "door without a deploy: aws ssm put-parameter --name /life-platform/reader-call --value off "
                "--type String --overwrite (docs/RUNBOOK.md)."
            ),
            metric=cloudwatch.Metric(
                namespace="LifePlatform/SiteAPI",
                metric_name="ReaderCallAccepted",
                period=Duration.hours(1),
                statistic="Sum",
            ),
            threshold=60,
            evaluation_periods=1,
            comparison_operator=GTE,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        _reader_call_spike.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        # ── #1328: Throttles alarms — one per serve-stack Lambda ──
        # A throttle on a Function-URL origin is a synchronous 429 to a real reader.
        # 627 throttles/30d ran unobserved (zero Throttles alarms existed anywhere)
        # while the reserved-concurrency cap of 5 bound daily. Threshold 5/15min:
        # a lone cold-start collision stays quiet, a binding cap does not.
        # tests/test_serve_throttles_alarms.py asserts one alarm per function here.
        # Deliberately unrolled (no loop): the #795/#934 alarm-count/name AST
        # discoverers resolve one Alarm() per call site with a literal name.
        _site_api_throttles = cloudwatch.Alarm(
            self,
            "SiteApiThrottles",
            alarm_name="site-api-throttles",
            metric=cloudwatch.Metric(
                namespace="AWS/Lambda",
                metric_name="Throttles",
                dimensions_map={"FunctionName": "life-platform-site-api"},
                period=Duration.minutes(15),
                statistic="Sum",
            ),
            threshold=5,
            evaluation_periods=1,
            comparison_operator=GTE,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        _site_api_throttles.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        _site_api_ai_throttles = cloudwatch.Alarm(
            self,
            "SiteApiAiThrottles",
            alarm_name="site-api-ai-throttles",
            metric=cloudwatch.Metric(
                namespace="AWS/Lambda",
                metric_name="Throttles",
                dimensions_map={"FunctionName": "life-platform-site-api-ai"},
                period=Duration.minutes(15),
                statistic="Sum",
            ),
            threshold=5,
            evaluation_periods=1,
            comparison_operator=GTE,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        _site_api_ai_throttles.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        # ── #3499: the reader-audience facet ALSO routes urgent ──
        # Every alarm above is digest-routed by the ADR-050/052 rulings recorded at each
        # declaration, and those rulings are unchanged — a degradation signal still lands
        # in the batched daily email. What #3499 adds is a SECOND action on the members of
        # `scripts/platform_model_alarms.py::READER_AUDIENCE_ALARMS` (#3423), the curated
        # set whose ALARM state means a real reader is hitting a broken door. Those now
        # also publish to `life-platform-alerts` — the urgent topic, whose one subscriber is
        # the digest queue since the remediation dispatcher was retired (#6654) — so escalation runs on the
        # DETECTOR's clock instead of the next 15:00Z digest or the next human session.
        #
        # The membership test is the facet's, never this file's: adding `audience: reader`
        # to an alarm is the one act that both lowers its escalation bar (#3423) and gives
        # it this route, and cdk/app.py's assert_facet_fully_routed() FAILS THE SYNTH if a
        # member declared anywhere went unrouted. The pairs below are (name, construct)
        # because an L2 Alarm's `.alarm_name` is a CDK token at synth time, not the literal
        # (verified — it renders `${Token[TOKEN.n]}`), so the name cannot be read back off
        # the construct; a forgotten pair is caught by the synth-time assertion, not by
        # trusting this list to be complete.
        for _ra_name, _ra_alarm in (
            ("site-api-errors", _site_api_errors_alarm),
            ("site-api-handled-5xx", _site_api_handled_5xx),
            ("site-api-ai-errors", site_api_ai_errors),
            ("site-api-ai-throttles", _site_api_ai_throttles),
            ("site-api-content-filter-fallback", _site_api_content_filter_fallback),
            ("site-api-invocation-spike", _site_api_spike_alarm),  # #5821: digest-only member — the seam declines it
            ("site-api-p95-latency-sustained", _site_api_latency_sustained_alarm),
            ("site-api-throttles", _site_api_throttles),
        ):
            route_reader_audience(_ra_alarm, _ra_name, local_alerts_topic)

        # #2364: the Telegram pair. The worker's reserved concurrency is 2 — a binding
        # cap means the owner's texts are silently queueing/dropping, which reads as
        # "the coach ignored me". Same threshold rationale as its siblings above.
        _telegram_worker_throttles = cloudwatch.Alarm(
            self,
            "TelegramWorkerThrottles",
            alarm_name="telegram-worker-throttles",
            metric=cloudwatch.Metric(
                namespace="AWS/Lambda",
                metric_name="Throttles",
                dimensions_map={"FunctionName": "telegram-coach-worker"},
                period=Duration.minutes(15),
                statistic="Sum",
            ),
            threshold=5,
            evaluation_periods=1,
            comparison_operator=GTE,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        _telegram_worker_throttles.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        # Act 1b: the worker gained a SCHEDULED path (the morning check-in), and a
        # scheduled path has no human on the other end to notice it broke — the
        # inbound half at least has Matthew wondering why nobody answered. The
        # function was created with alerts_topic=None, so until now it had no error
        # alarm at all.
        #
        # #3500 (same owner ruling as site-api-ai-errors above): threshold 3/hr -> 1.
        # The original reasoning ("one error is noise and a repeated one is a broken
        # deploy") is sound about SEVERITY and wrong about REACHABILITY: measured over
        # 14 days the worker has 30 ACTIVE hours, 40 invocations total, median 1/hr,
        # p95 5/hr, max 7/hr — so 3 errors in one clock hour requires a burst the
        # surface has never produced, and a 100%-failure hour at the median (1 of 1)
        # scores 1. The alarm could not fire for the outage it guards. Digest-routed
        # (unchanged): the owner reads a broken worker in the 8AM email, not a page.
        _telegram_worker_errors = cloudwatch.Alarm(
            self,
            "TelegramWorkerErrors",
            alarm_name="telegram-worker-errors",
            metric=cloudwatch.Metric(
                namespace="AWS/Lambda",
                metric_name="Errors",
                dimensions_map={"FunctionName": "telegram-coach-worker"},
                period=Duration.hours(1),
                statistic="Sum",
            ),
            threshold=1,
            evaluation_periods=1,
            comparison_operator=GTE,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        _telegram_worker_errors.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        # #3161 / epic #2799 residual "public-path-partial-watch" — DECIDED 2026-08-30 (owner):
        # DIGEST. Live-verified 2026-08-25 that `telegram-webhook` (this Lambda; alerts_topic=None
        # above, no `schedule=` so it is outside the heartbeat-completeness ledger's enumeration
        # domain too) had ONLY the throttle alarm below — an unhandled exception in the webhook
        # handler was silent. The posture call was the owner's because Telegram retries failed
        # webhook deliveries itself, so the urgency of an error here was a judgment, not a gap
        # (contrast life-platform-og-image in web_stack.py, #3161's same audit, where no posture
        # judgment was needed). Ruling: digest, not paging — a retried delivery that keeps failing
        # is a broken deploy the owner reads about in the 8AM email, not a 3AM page. Threshold 1
        # over 5 min (the site-api-errors shape, not the worker's 3/hour): the webhook is the
        # near-powerless front door with no fail-soft gates of its own, so a single unhandled
        # error IS the signal. Recorded here per the TODO's own resolution clause (#3317 PR).
        _telegram_webhook_errors = cloudwatch.Alarm(
            self,
            "TelegramWebhookErrors",
            alarm_name="telegram-webhook-errors",
            metric=cloudwatch.Metric(
                namespace="AWS/Lambda",
                metric_name="Errors",
                dimensions_map={"FunctionName": "telegram-webhook"},
                period=Duration.minutes(5),
                statistic="Sum",
            ),
            threshold=1,
            evaluation_periods=1,
            comparison_operator=GTE,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        _telegram_webhook_errors.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        _telegram_webhook_throttles = cloudwatch.Alarm(
            self,
            "TelegramWebhookThrottles",
            alarm_name="telegram-webhook-throttles",
            metric=cloudwatch.Metric(
                namespace="AWS/Lambda",
                metric_name="Throttles",
                dimensions_map={"FunctionName": "telegram-webhook"},
                period=Duration.minutes(15),
                statistic="Sum",
            ),
            threshold=5,
            evaluation_periods=1,
            comparison_operator=GTE,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        _telegram_webhook_throttles.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        # NOTE (2026-06-08): the "life-platform-site-api" CloudWatch Dashboard was
        # removed from CDK after it was deleted out-of-band — CFN tried to UPDATE a
        # non-existent dashboard and stuck the owning stack in
        # UPDATE_ROLLBACK_FAILED. Site-api monitoring is covered by the
        # life-platform-site-api-dashboard / -latency dashboards + the alarms above.
        # Re-add a Dashboard construct here (fresh name) if a curated board is wanted.

        # ── Telegram coach chat (#2364, epic #2363) — webhook front door + async worker.
        # Two Lambdas because the trust boundary is between them: the webhook is a
        # PUBLIC FunctionURL and is deliberately near-powerless (one secret read, one
        # invoke); the worker holds the real grants (DDB, Bedrock) and is reachable
        # only via that invoke. Serving path, so it lives in this stack (#793).
        telegram_worker_fn = create_platform_lambda(
            self,
            "TelegramCoachWorker",
            function_name="telegram-coach-worker",
            source_file="lambdas/coach/telegram_worker_lambda.py",
            handler="coach.telegram_worker_lambda.lambda_handler",
            table=local_table,
            bucket=local_bucket,
            dlq=None,
            alerts_topic=None,
            custom_policies=rp.telegram_worker(),
            timeout_seconds=60,  # typing → memory reads → Bedrock (regen possible) → send
            memory_mb=512,
            environment={
                "USER_ID": "matthew",
                "TABLE_NAME": TABLE_NAME,
                "TELEGRAM_SECRET_ID": "life-platform/telegram",
                # #3760: `/progress view` mints the viewer link with this key, pointed at this
                # origin. Both are env vars so a non-production deploy of this worker cannot
                # mint a live link into the live distribution by defaulting into it.
                "PROGRESS_SIGNING_SECRET_NAME": "life-platform/progress-photos-signing",
                "SITE_BASE_URL": "https://averagejoematt.com",
            },
        )
        # A chatty evening must not starve the site: the worker gets a small reserved
        # slice, sized like site-api-ai's (sequential model calls, one user).
        telegram_worker_fn.node.default_child.add_property_override("ReservedConcurrentExecutions", 2)

        # Eli's weekday morning check-in (Act 1b) — the ONE scheduled outbound the
        # coaching team has. its config/schedules.json row UTC = 10:15 AM PDT / 09:15 PST,
        # UTC-fixed per the no-DST-drift convention; the handler re-checks the
        # Pacific weekday itself, because the cron's weekday is a UTC weekday.
        #
        # The rule is defined here rather than via create_platform_lambda's
        # `schedule=` because the worker needs a CONSTANT INPUT to tell a scheduled
        # check-in apart from a webhook work order — the helper wires a bare
        # LambdaFunction target with no event override.
        #
        # This rule firing is NOT the same thing as a text being sent: the handler
        # is independently dark until Eli's bot exists in the telegram secret with a
        # chat id on it. Both halves have to be true, which is the property that
        # lets this ship before the owner's BotFather run.
        add_table_schedule(
            self,
            "TelegramMorningCheckin",
            target=telegram_worker_fn,
            schedule=table_schedule("telegram-coach-worker#TelegramMorningCheckin"),
            schedule_input={"kind": "morning_checkin"},
            description="Weekday morning check-in from the program lead (dark until his Telegram bot is registered)",
            name="telegram-coach-morning-checkin",
        )

        # #5106: the owner's 20-second evening check-in (hunger, stress, cravings, one word). Its
        # config/schedules.json row UTC = 20:00 PDT / 19:00 PST, both before coach_outbound's 21:00 PT
        # quiet hours. Deterministic (no model); same constant-input shape as the morning check-in.
        # Dead-man: the run stamps COACH#evening_checkin/EVAL#<day> every evening and qa-smoke's
        # `evening_checkin_nudge:eval_liveness` reds a completed day with no stamp.
        add_table_schedule(
            self,
            "TelegramEveningCheckin",
            target=telegram_worker_fn,
            schedule=table_schedule("telegram-coach-worker#TelegramEveningCheckin"),
            schedule_input={"kind": "evening_checkin"},
            description="Owner evening check-in prompt (#5106; dark until a coach Telegram bot is registered)",
            name="telegram-coach-evening-checkin",
        )

        # The event-triggered outbound sweep (#2490) — the data's chance to start a
        # conversation. its config/schedules.json row UTC = 09:00 PDT / 08:00 PST, UTC-fixed.
        #
        # Two things pin that hour. It runs EARLY, before the check-in rule above, so
        # that on a day with real news (a lift PR, a milestone, a slide) the news takes
        # the day's first slot and the routine good-morning stands down — better in that
        # order than the reverse. And it runs at/below coach_outbound's 09:00 PT
        # reserved-slot cutoff in BOTH offsets, so exactly one routine outbound can be
        # spent per day and the second slot stays available for a reactive text later.
        #
        # Daily, not weekday-only: a Saturday PR is still a PR. As with the check-in,
        # the rule firing is not the same thing as a text being sent — the handler is
        # dark until the owning coach's bot is registered, needs a real detected event,
        # and the message still has to pass the grounding gate.
        add_table_schedule(
            self,
            "TelegramEventOutbound",
            target=telegram_worker_fn,
            schedule=table_schedule("telegram-coach-worker#TelegramEventOutbound"),
            schedule_input={"kind": "event_outbound"},
            description="Daily event-triggered coach outbound sweep (celebration + soft concern; dark until the coaches' bots are registered)",
            name="telegram-coach-event-outbound",
        )

        # The sweep's LIVENESS signal — the absence-is-failure shape monitoring_stack's
        # `_heartbeat_alarm` uses for every other silent daily producer (SampleCount < 1
        # over N whole days, treat_missing=BREACHING, digest not page).
        #
        # It exists because an error alarm cannot see this failure. `telegram-worker-errors`
        # needs an invocation to fire; a rule that quietly stops firing produces none, and
        # "no celebration this week" is indistinguishable from "nothing worth celebrating".
        # Lambda `Invocations` is no help either — this function's primary traffic is
        # inbound chat, so its invocation count answers "did Matthew text" and never "did
        # the cron run". So the handler emits its own datapoint on every completed sweep
        # (LifePlatform/Telegram :: EventSweepCompleted, value = events found) and this
        # alarms on that datapoint being missing. Errors = "it broke"; this = "it stopped".
        #
        # Deliberately co-located with the rule it watches rather than living in the
        # monitoring stack: two stacks means a deploy order where the alarm exists before
        # the schedule does, and BREACHING-on-missing would then correctly-but-uselessly
        # fire for two days on nothing. One stack, one deploy, both arrive together.
        #
        # 2 consecutive days (the #1455 convention) — a missed ping is a next-morning
        # finding, not a page, and one whole silent day is inside the deploy window
        # between this stack and the worker's code bundle.
        _telegram_event_sweep_heartbeat = cloudwatch.Alarm(
            self,
            "TelegramEventSweepHeartbeat",
            alarm_name="telegram-event-sweep-heartbeat",
            metric=cloudwatch.Metric(
                namespace="LifePlatform/Telegram",
                metric_name="EventSweepCompleted",
                dimensions_map={"Coach": "sweep"},
                period=Duration.seconds(86400),
                statistic="SampleCount",
            ),
            threshold=1,
            evaluation_periods=2,
            datapoints_to_alarm=2,
            comparison_operator=cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.BREACHING,
        )
        _telegram_event_sweep_heartbeat.add_alarm_action(cw_actions.SnsAction(local_digest_topic))

        telegram_webhook_fn = create_platform_lambda(
            self,
            "TelegramWebhook",
            function_name="telegram-webhook",
            source_file="lambdas/web/telegram_webhook_lambda.py",
            handler="web.telegram_webhook_lambda.lambda_handler",
            # The helper reads table.table_name/bucket for env wiring unconditionally,
            # so the objects are passed — but the ROLE carries no DDB/S3 statement at
            # all (custom_policies is the only grant path): the webhook can read one
            # secret and invoke one function, nothing else.
            table=local_table,
            bucket=local_bucket,
            dlq=None,
            alerts_topic=None,
            custom_policies=rp.telegram_webhook(),
            timeout_seconds=10,  # verify + async-invoke only; inference is the worker's
            memory_mb=256,
            environment={
                "TELEGRAM_SECRET_ID": "life-platform/telegram",
                "TELEGRAM_WORKER_FUNCTION": "telegram-coach-worker",
            },
        )
        telegram_webhook_url = telegram_webhook_fn.add_function_url(
            auth_type=_lambda.FunctionUrlAuthType.NONE,  # Telegram can't sign; the gate is the echoed secret token
        )

        cdk.CfnOutput(
            self,
            "TelegramWebhookUrl",
            value=telegram_webhook_url.url,
            description="FunctionURL for telegram-webhook — pass to setup/register_telegram_webhooks.py --url",
        )

        cdk.CfnOutput(
            self,
            "SiteApiFunctionUrl",
            value=site_api_url.url,
            description="Lambda Function URL for life-platform-site-api (us-west-2) — R17-09",
        )
        cdk.CfnOutput(
            self,
            "SiteApiFunctionUrlDomain",
            value=site_api_fn_url_domain,
            description="Function URL domain (without https://) — use in web_stack CloudFront origin after R17-09 migration",
        )
        cdk.CfnOutput(
            self,
            "SiteApiAiFunctionUrl",
            value=site_api_ai_url.url,
            description="Lambda Function URL for life-platform-site-api-ai (us-west-2)",
        )
        cdk.CfnOutput(
            self,
            "SiteApiAiFunctionUrlDomain",
            value=site_api_ai_fn_url_domain,
            description="AI Lambda Function URL domain — use in web_stack CloudFront AiLambdaOrigin",
        )
