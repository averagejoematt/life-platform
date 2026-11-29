"""
Pipeline Health Check Lambda — active probe of all ingestion pipelines + Phase 3.2
compute-output freshness check.

Two modes (selected by event):
  - default ({}):  invokes each Lambda with {"healthcheck":true} and checks it
                   doesn't crash. Catches dead secrets, expired tokens, missing
                   modules, auth failures. Schedule: 13:00 UTC daily (6 AM PT,
                   before morning ingestion crons).
  - {"check_compute_outputs": true}: queries DDB to verify today's compute
                   records exist (character_sheet, computed_metrics, daily_insight,
                   adaptive_mode). Phase 3.2 addition. Schedule: 16:58 UTC daily
                   (9:58 AM PT, after compute cascade completes by 9:55 PT,
                   before daily-brief at 10:00 PT). Emits metric + warning if any
                   today-record is missing so the brief reads stale data silently.

Writes results to DynamoDB for status page consumption.
"""

import json
import logging
import os
from datetime import datetime, timedelta, timezone

import boto3
from common.pacific_time import pacific_today  # #2798: the DATE# rows this writes name Pacific days

try:
    from common.platform_logger import get_logger

    logger = get_logger("pipeline-health-check")
except ImportError:
    logger = logging.getLogger("pipeline-health-check")
    logger.setLevel(logging.INFO)

REGION = os.environ.get("AWS_REGION", "us-west-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "life-platform")
USER_ID = os.environ.get("USER_ID", "matthew")

dynamodb = boto3.resource("dynamodb", region_name=REGION)
table = dynamodb.Table(TABLE_NAME)
lambda_client = boto3.client("lambda", region_name=REGION)

from ingestion.source_registry import active_api_source_ids, best_effort_source_ids, health_probe_targets

# #4643: the INGESTION probe rows are DERIVED from the registry's `probe_functions`
# facet — (lambda_function_name, display_name, source_id). This was a hand-written
# literal that omitted the Hevy poller and all three enrichment functions and still
# listed paused Garmin with nothing tying it to the facet. A paused source stays in
# the list and is skipped at probe time by `is_paused` (the registry `paused` facet),
# so it is reported `paused`, never invoked. tests/test_health_probe_registry_4643.py
# holds this list equal to the registry and the registry equal to the scheduled
# functions in cdk/stacks/ingestion_stack.py.
INGESTION_PROBES = health_probe_targets()

# The compute/serve cascade is not ingestion and has no registry row. #5980: it lives in
# operational/probe_targets.py (boto3-free), which the CDK role policy also reads, so this
# function's invoke grant is exactly the list it probes.
from operational.probe_targets import COMPUTE_PROBES  # noqa: E402

PIPELINES = INGESTION_PROBES + COMPUTE_PROBES

# ── ER-01 infra-liveness ──────────────────────────────────────────────────────
# Active OAuth/API *pull* sources that should run at least once per day. These are
# the sources whose silent auth-rot / de-scheduling is the 44-day-outage class.
# Webhook/push sources (apple_health/CGM) are excluded — they have no cron to go
# stale, so the attempt-staleness arm doesn't apply to them. Every source listed
# here MUST write the INGEST_HEALTH sentinel (framework sources via run_ingestion;
# hevy/notion/dropbox — pattern-exempt scheduled pulls — via record_ingest_health,
# #466/#467), otherwise it sits at 'unknown' forever and the listing fakes coverage.
# #498 (X-10): derived from the registry's active_api facet — this was one of the
# two hand-rolled copies of "which pulls must attempt daily".
ACTIVE_API_SOURCES = active_api_source_ids()

# Best-effort sources: known-brittle by an accepted, unfixable upstream cause. They are
# still EVALUATED and logged for visibility, but excluded from UnhealthySourceCount so a
# permanent expected failure can't keep `ingest-liveness-unhealthy` red or mask a real
# source death. Garmin (2026-06-19): datacenter-IP 429 defeats server-side OAuth refresh;
# sleep/HRV/recovery are covered by Whoop + Eight Sleep. Flagged best_effort in the registry.
BEST_EFFORT_SOURCES = best_effort_source_ids()

# #518: audited against `aws secretsmanager list-secrets` 2026-07-04.
# `life-platform/dropbox` NEVER existed (dropbox creds live in
# ingestion-keys) — it had this check red every day since 2026-05-25.
# todoist + hevy added: real, load-bearing secrets the list was missing.
# #5513: hoisted to module scope (the handler sat at its #4880 length ceiling).
REQUIRED_SECRETS = [
    "life-platform/whoop",
    "life-platform/withings",
    "life-platform/strava",
    "life-platform/todoist",
    "life-platform/eightsleep",
    "life-platform/habitify",
    "life-platform/notion",
    "life-platform/hevy",
    # #6351: the two legacy Anthropic key secrets are no longer REQUIRED — nothing reads them
    # (inference is Bedrock/IAM, ADR-062), and listing them here would alarm on their planned deletion.
    "life-platform/ingestion-keys",
    # #5513 (c): the HAE webhook's dedicated bearer token. MISSING here while the webhook still
    # answers is the cutover state (it falls back to the bundle) — the owner's create-secret clears it.
    "life-platform/hae-webhook",
]

# Per-source attempt-gap overrides were an EMPTY dict read with a 1560 fallback —
# an inert mechanism (#2309 census note, ADR-103/144): deleted; every source uses
# the 1560-minute (~26h) default below. Reintroduce a map only WITH a first entry.

# ── #5512: the CloudTrail delivery dead-man ──────────────────────────────────
# The account's one trail (setup/setup_cloudtrail.sh) lives OUTSIDE CDK, so no drift
# check sees it. It delivered nothing from 2026-07-08 to 2026-10-31: a bucket-policy
# apply replaced the document and dropped the two cloudtrail.amazonaws.com statements,
# CloudTrail retried every few minutes with AccessDenied, and nothing in the platform
# said so for 115 days. The daily {check_ingest_liveness} run now reads the trail's own
# status and emits one gauge the cloudtrail-delivery-stale alarm watches. Fail-loud: an
# unreadable status (IAM, throttle, deleted trail) is reported stale, never skipped —
# a dead-man that goes quiet when its sensor breaks is the class this exists to end.
CLOUDTRAIL_TRAIL_ARN = os.environ.get(
    "CLOUDTRAIL_TRAIL_ARN",
    f"arn:aws:cloudtrail:{REGION}:205930651321:trail/life-platform-trail",
)
CLOUDTRAIL_DELIVERY_MAX_AGE_HOURS = 24
CLOUDTRAIL_STALE_METRIC = "CloudTrailDeliveryStale"  # 0/1 — the alarmed gauge
CLOUDTRAIL_AGE_METRIC = "CloudTrailDeliveryAgeHours"  # the measurement behind it

# ── #5522: the post-deploy sensor self-test's dead-man ──────────────────────
# deploy/sensor_self_test.py (#4034) runs as the last step of every attended
# `deploy/cdk_deploy.sh` and writes LifePlatform/SelfTest SelfTestWrite (the
# dimensionless run-level stream). It is an attended path, so nothing ELSE notices
# when it stops: on 2026-10-31 the namespace held no metric at all while three stacks
# had deployed that day. A 35-day absence cannot be one alarm window (CloudWatch caps
# evaluation_periods x period at 7 days), so this daily run reads the stream and emits
# a 0/1 gauge the sensor-self-test-stale alarm watches. Fail-loud like #5512: an
# unreadable stream is reported stale.
SELF_TEST_NAMESPACE = "LifePlatform/SelfTest"  # deploy/sensor_self_test.py SCRATCH_NAMESPACE
SELF_TEST_METRIC = "SelfTestWrite"  # deploy/sensor_self_test.py SCRATCH_METRIC
SELF_TEST_MAX_AGE_DAYS = 35
SELF_TEST_STALE_METRIC = "SensorSelfTestStale"  # 0/1 — the alarmed gauge

try:
    from ingestion.ingest_health import SYSTEM_PK, evaluate_source_health

    _INGEST_HEALTH_AVAILABLE = True
except ImportError:  # pragma: no cover - layer-module fallback
    _INGEST_HEALTH_AVAILABLE = False

# DI-1.1: source-state legibility. A deliberately-paused source's healthcheck "ok"
# must NOT be reported as healthy (that masks a missing cron) nor alarmed as broken.
try:
    from ingestion.source_state import is_paused

    _SOURCE_STATE_AVAILABLE = True
except ImportError:  # pragma: no cover - layer not yet rebuilt → old behaviour

    def is_paused(_source):
        return False

    _SOURCE_STATE_AVAILABLE = False


def _probe_lambda(fn_name: str) -> dict:
    """Invoke a Lambda and check if it crashes. Returns result dict."""
    try:
        resp = lambda_client.invoke(
            FunctionName=fn_name,
            InvocationType="RequestResponse",
            Payload=b'{"healthcheck": true}',
        )
        resp.get("StatusCode", 0)
        has_error = "FunctionError" in resp

        if has_error:
            payload = json.loads(resp["Payload"].read())
            error_type = payload.get("errorType", "Unknown")
            error_msg = payload.get("errorMessage", "")[:120]
            return {
                "healthy": False,
                "error_type": error_type,
                "error_message": error_msg,
            }
        else:
            return {"healthy": True}

    except Exception as e:
        return {
            "healthy": False,
            "error_type": "InvocationError",
            "error_message": str(e)[:120],
        }


def _check_compute_outputs(today_str: str) -> dict:
    """Phase 3.2: Verify the compute cascade wrote its expected records.

    Returns: {missing: [...source_ids...], present: [...], all_present: bool}.

    Designed to run at 9:58 AM PT (after compute cascade 9:30-9:55 PT completes).
    If any expected partition is missing its expected-date record, daily-brief
    will read older data silently. Flag it loudly here.

    Each compute Lambda writes for a different reference date — the EXPECTED
    list below encodes it per-partition and was VERIFIED against each writer
    (#2309): adaptive_mode, like most, is checked against YESTERDAY's record.
    Trust the list over any prose summary; an inverted docstring here is what
    makes a future reader "correct" a working check.
    """
    from datetime import timedelta as _td

    yesterday_str = (datetime.strptime(today_str, "%Y-%m-%d") - _td(days=1)).strftime("%Y-%m-%d")

    EXPECTED = [
        # (partition_source_id, display_name, expected_date)
        ("character_sheet", "Character Sheet", yesterday_str),
        ("computed_metrics", "Daily Metrics", yesterday_str),
        ("computed_insights", "Daily Insights", yesterday_str),
        ("adaptive_mode", "Adaptive Mode", yesterday_str),
    ]
    missing, present = [], []
    for source_id, display, expected_date in EXPECTED:
        pk = f"USER#{USER_ID}#SOURCE#{source_id}"
        sk = f"DATE#{expected_date}"
        try:
            resp = table.get_item(Key={"pk": pk, "sk": sk}, ProjectionExpression="sk")
            if resp.get("Item"):
                present.append(source_id)
            else:
                missing.append({"source_id": source_id, "display": display, "pk": pk, "sk": sk, "expected_date": expected_date})
        except Exception as e:
            missing.append({"source_id": source_id, "display": display, "error": str(e)[:120]})

    # Emit CloudWatch metric so we can graph this over time
    try:
        cw = boto3.client("cloudwatch", region_name=REGION)
        cw.put_metric_data(
            Namespace="LifePlatform/Pipeline",
            MetricData=[
                {
                    "MetricName": "ComputeOutputsMissing",
                    "Value": float(len(missing)),
                    "Unit": "Count",
                }
            ],
        )
    except Exception as e:
        logger.warning(f"compute_outputs metric emit failed: {e}")

    return {"missing": missing, "present": present, "all_present": not missing}


def _check_ingest_liveness(now: datetime, day: str | None = None) -> dict:
    """ER-01: read the INGEST_HEALTH sentinels and assert per-source infra-liveness.

    Distinct from behavioral freshness: this fires when an ingestion Lambda has been
    running-but-erroring (failure streak) or has stopped running entirely (attempt
    staleness) — independent of whether the user logged any new data. Emits
    UnhealthySourceCount to LifePlatform/IngestLiveness and pushes a distinct-subject
    digest alert when any source is unhealthy.
    """
    day = day or pacific_today()
    if not _INGEST_HEALTH_AVAILABLE:
        logger.warning("ingest_liveness: ingest_health module unavailable (layer not rebuilt?) — skipping")
        return {"skipped": "ingest_health_unavailable"}

    # Pull every sentinel under the USER#system partition in one query.
    sentinels = {}
    try:
        resp = table.query(
            KeyConditionExpression="pk = :pk AND begins_with(sk, :pfx)",
            ExpressionAttributeValues={":pk": SYSTEM_PK, ":pfx": "INGEST_HEALTH#"},
        )
        for item in resp.get("Items", []):
            src = item.get("source") or item.get("sk", "").replace("INGEST_HEALTH#", "")
            sentinels[src] = item
    except Exception as e:
        logger.error(f"ingest_liveness: sentinel query failed: {e}")
        return {"error": str(e)}

    verdicts = []
    for source in ACTIVE_API_SOURCES:
        verdict = evaluate_source_health(
            sentinels.get(source),
            now=now,
            max_gap_minutes=1560,
            source=source,
        )
        verdicts.append(verdict)
        if verdict["alert"]:
            logger.warning(f"INGEST UNHEALTHY: {source} — {verdict['status']}: {verdict['reason']}")

    # Best-effort sources (e.g. Garmin) are logged above but excluded from the count/alert
    # so an accepted, unfixable upstream failure can't mask a real source death. DI-1.1:
    # declared-paused sources (Strava, off-by-design) are likewise excluded — a paused
    # source has no cron to be "stopped", so the attempt-staleness arm would false-fire.
    for v in verdicts:
        v["paused"] = is_paused(v["source"])
    alerting = [v for v in verdicts if v["alert"] and v["source"] not in BEST_EFFORT_SOURCES and not v["paused"]]
    unhealthy_count = len(alerting)

    # #5512: the CloudTrail delivery dead-man rides this daily run (same namespace, so the
    # ingest-liveness-heartbeat covers its death too). Computed BEFORE the emit so the two
    # gauges and UnhealthySourceCount land in one put_metric_data call.
    cloudtrail = _check_cloudtrail_delivery(now)
    if cloudtrail["stale"]:
        logger.warning(f"CLOUDTRAIL DELIVERY STALE: {cloudtrail['reason']}")
    self_test = _check_sensor_self_test(now)  # #5522
    if self_test["stale"]:
        logger.warning(f"SENSOR SELF-TEST STALE: {self_test['reason']}")

    # Emit the metrics the ingest-liveness and cloudtrail-delivery-stale alarms watch.
    try:
        cw = boto3.client("cloudwatch", region_name=REGION)
        metric_data = [
            {"MetricName": "UnhealthySourceCount", "Value": unhealthy_count, "Unit": "Count"},
            {"MetricName": CLOUDTRAIL_STALE_METRIC, "Value": 1 if cloudtrail["stale"] else 0, "Unit": "Count"},
            {"MetricName": SELF_TEST_STALE_METRIC, "Value": 1 if self_test["stale"] else 0, "Unit": "Count"},  # #5522
        ]
        if cloudtrail["age_hours"] is not None:
            metric_data.append({"MetricName": CLOUDTRAIL_AGE_METRIC, "Value": cloudtrail["age_hours"], "Unit": "None"})
        cw.put_metric_data(Namespace="LifePlatform/IngestLiveness", MetricData=metric_data)
    except Exception as e:
        logger.warning(f"ingest_liveness metric emit failed: {e}")

    # Distinct-subject digest alert so a failing source is unmissable (no pager).
    if alerting:
        lines = [f"• {v['source']}: {v['status'].upper()} — {v['reason']} (last_error={v['last_error_class']})" for v in alerting]
        msg = (
            f"🔌 Ingestion infra-liveness: {unhealthy_count} source(s) unhealthy "
            f"(running-but-erroring or stopped running):\n\n"
            + "\n".join(lines)
            + "\n\nThis is infra-liveness, NOT data-freshness — these sources are failing "
            "their upstream fetch regardless of whether new data was expected."
        )
        try:
            sns = boto3.client("sns", region_name=REGION)
            digest_arn = os.environ.get("DIGEST_SNS_ARN", f"arn:aws:sns:{REGION}:205930651321:life-platform-alerts-digest")
            sns.publish(TopicArn=digest_arn, Subject=f"⚠️ Ingest-liveness: {unhealthy_count} source(s) failing", Message=msg)
        except Exception as e:
            logger.warning(f"ingest_liveness SNS publish failed: {e}")

    # Persist for the status page.
    try:
        table.put_item(
            Item={
                "pk": f"USER#{USER_ID}#SOURCE#ingest_liveness",
                "sk": f"DATE#{day}",
                "date": day,
                "checked_at": now.isoformat(),
                "unhealthy_count": unhealthy_count,
                "verdicts": json.dumps(verdicts, default=str),
                "cloudtrail": json.dumps(cloudtrail, default=str),  # #5512
            }
        )
    except Exception as e:
        logger.warning(f"ingest_liveness store failed: {e}")

    logger.info(
        f"ingest_liveness: {unhealthy_count} unhealthy of {len(ACTIVE_API_SOURCES)} active sources; "
        f"cloudtrail {'STALE' if cloudtrail['stale'] else 'delivering'} ({cloudtrail['reason']})"
    )
    return {"unhealthy_count": unhealthy_count, "verdicts": verdicts, "cloudtrail": cloudtrail}


def _check_cloudtrail_delivery(now: datetime) -> dict:
    """#5512: is the CloudTrail trail still delivering log files to the bucket?

    Reads get_trail_status (read-only, this one trail). Stale when ANY of: the last
    delivery is older than CLOUDTRAIL_DELIVERY_MAX_AGE_HOURS, the trail reports a
    LatestDeliveryError, logging is off, or the status cannot be read. Returns the
    verdict; the caller emits the gauges and persists it beside the liveness verdicts.
    """
    verdict = {
        "trail_arn": CLOUDTRAIL_TRAIL_ARN,
        "stale": True,
        "age_hours": None,
        "latest_delivery_time": None,
        "latest_delivery_error": None,
        "is_logging": None,
        "reason": None,
    }
    try:
        status = boto3.client("cloudtrail", region_name=REGION).get_trail_status(Name=CLOUDTRAIL_TRAIL_ARN)
    except Exception as e:  # fail-loud: an unreadable trail is reported stale, not skipped
        verdict["reason"] = f"get_trail_status failed: {type(e).__name__}: {e}"
        return verdict

    verdict["is_logging"] = bool(status.get("IsLogging"))
    verdict["latest_delivery_error"] = status.get("LatestDeliveryError") or None
    last = status.get("LatestDeliveryTime")
    if last is not None:
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        verdict["latest_delivery_time"] = last.isoformat()
        verdict["age_hours"] = round((now - last).total_seconds() / 3600, 2)

    reasons = []
    if not verdict["is_logging"]:
        reasons.append("IsLogging is false")
    if verdict["latest_delivery_error"]:
        reasons.append(f"LatestDeliveryError={verdict['latest_delivery_error']}")
    if verdict["age_hours"] is None:
        reasons.append("no LatestDeliveryTime on the trail")
    elif verdict["age_hours"] > CLOUDTRAIL_DELIVERY_MAX_AGE_HOURS:
        reasons.append(f"last delivery {verdict['age_hours']}h ago (> {CLOUDTRAIL_DELIVERY_MAX_AGE_HOURS}h)")
    verdict["stale"] = bool(reasons)
    verdict["reason"] = "; ".join(reasons) or "delivering"
    return verdict


def _check_sensor_self_test(now: datetime) -> dict:
    """#5522: has the post-deploy sensor self-test written SelfTestWrite in the last 35 days?

    Reads the dimensionless run-level stream (daily Sum buckets). Stale when no bucket in the
    window holds a datapoint above zero, or the read fails (fail-loud, never skipped)."""
    verdict: dict = {"stale": True, "last_write_day": None, "reason": None}
    try:
        resp = boto3.client("cloudwatch", region_name=REGION).get_metric_statistics(
            Namespace=SELF_TEST_NAMESPACE,
            MetricName=SELF_TEST_METRIC,
            StartTime=now - timedelta(days=SELF_TEST_MAX_AGE_DAYS),
            EndTime=now,
            Period=86400,
            Statistics=["Sum"],
        )
    except Exception as e:  # fail-loud: an unreadable stream is a blind dead-man, reported stale
        verdict["reason"] = f"get_metric_statistics failed: {type(e).__name__}: {e}"
        return verdict
    written = sorted(d["Timestamp"] for d in resp.get("Datapoints", []) if (d.get("Sum") or 0) > 0)
    if not written:
        verdict["reason"] = f"no {SELF_TEST_METRIC} in {SELF_TEST_MAX_AGE_DAYS} days — no attended cdk_deploy.sh ran its sensor self-test"
        return verdict
    verdict["stale"] = False
    verdict["last_write_day"] = written[-1].date().isoformat() if hasattr(written[-1], "date") else str(written[-1])
    verdict["reason"] = f"last self-test write {verdict['last_write_day']}"
    return verdict


def lambda_handler(event: dict, context) -> dict:  # Phase 4.12 type hints
    if hasattr(logger, "set_date"):
        logger.set_date(pacific_today())

    # #2798: `now` is the INSTANT (attempt-staleness arithmetic, `checked_at`); `today_str`
    # is the DAY, and every day this handler touches — the `DATE#` rows it writes and the
    # compute outputs it verifies — is a Pacific day. The 16:00Z cron only masked the split.
    now = datetime.now(timezone.utc)
    today_str = pacific_today()

    # ER-01: infra-liveness mode — assert each active source's ingestion Lambda ran
    # and 200'd, independent of whether new data came back.
    if event.get("check_ingest_liveness"):
        return {"statusCode": 200, "body": json.dumps(_check_ingest_liveness(now, today_str), default=str)}

    # Phase 3.2: compute-output verification mode
    if event.get("check_compute_outputs"):
        result = _check_compute_outputs(today_str)
        if result["missing"]:
            missing_names = [m.get("display", m.get("source_id")) for m in result["missing"]]
            msg = (
                f"⚠️ Compute pipeline incomplete for {today_str}: "
                f"missing {len(result['missing'])} record(s) — {', '.join(missing_names)}. "
                f"Daily-brief will read yesterday's data for these."
            )
            logger.warning(msg)
            # Publish to digest SNS so it lands in tomorrow's 8 AM digest.
            try:
                sns = boto3.client("sns", region_name=REGION)
                digest_arn = os.environ.get(
                    "DIGEST_SNS_ARN",
                    f"arn:aws:sns:{REGION}:205930651321:life-platform-alerts-digest",
                )
                sns.publish(
                    TopicArn=digest_arn,
                    Subject=f"Compute pipeline incomplete {today_str}",
                    Message=msg,
                )
            except Exception as e:
                logger.warning(f"compute_outputs SNS publish failed: {e}")
        else:
            logger.info(f"compute_outputs all present for {today_str}")
        return {"statusCode": 200, "body": json.dumps(result)}

    # Default mode: probe Lambdas + check secrets
    results = []
    pass_count = 0
    fail_count = 0

    # Run probes in parallel (was sequential — caused 480s+ worst case)
    from concurrent.futures import ThreadPoolExecutor, as_completed

    paused_count = 0

    def _run_probe(pipeline):
        fn_name, display_name, source_id = pipeline
        # DI-1.1: a paused source has no live cron — a healthcheck "ok" would only prove
        # the Lambda boots, masking that ingestion is off-by-design. Skip the probe and
        # report it as `paused` (neither healthy-green nor failed-red).
        if is_paused(source_id):
            logger.info(f"{display_name} ({source_id}) is paused (off-by-design) — skipping boot probe")
            return {
                "function_name": fn_name,
                "display_name": display_name,
                "source_id": source_id,
                "healthy": True,
                "paused": True,
                "state": "paused",
                "note": "deliberately paused (no cron); boot-probe skipped — not 'healthy', not 'failed'",
            }
        logger.info(f"Probing {display_name} ({fn_name})...")
        result = _probe_lambda(fn_name)
        result["function_name"] = fn_name
        result["display_name"] = display_name
        # #4761: an enrichment function rides on its parent source but is not its ingestion.
        # Record it under its own id so the status page's `sid in failures` match leaves the
        # parent source green (the failure stays in the stored health_check, operator-only).
        result["source_id"] = f"{source_id}:enrichment" if fn_name.endswith("-enrichment") else source_id
        return result

    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {executor.submit(_run_probe, p): p for p in PIPELINES}
        for future in as_completed(futures):
            result = future.result()
            results.append(result)
            if result.get("paused"):
                paused_count += 1
            elif result["healthy"]:
                pass_count += 1
            else:
                fail_count += 1
                logger.warning(f"FAIL: {result['display_name']} — {result.get('error_type')}: {result.get('error_message')}")

    # Secret health check — detect deleted/missing secrets. #2309: secret
    # findings get their OWN axis (secrets_failed/secrets_total) instead of
    # folding into fail_count against a total that never counted them — the
    # tally must reconcile: passed + failed + paused == total (ADR-105).
    secrets_failed = 0
    sm = boto3.client("secretsmanager", region_name=REGION)
    for secret_name in REQUIRED_SECRETS:
        try:
            desc = sm.describe_secret(SecretId=secret_name)
            if desc.get("DeletedDate"):
                secrets_failed += 1
                results.append(
                    {
                        "function_name": f"secret:{secret_name}",
                        "display_name": f"Secret: {secret_name}",
                        "source_id": secret_name.replace("life-platform/", ""),
                        "healthy": False,
                        "error_type": "SecretDeleted",
                        "error_message": f"Secret {secret_name} is scheduled for deletion",
                    }
                )
                logger.warning(f"SECRET DELETED: {secret_name}")
        except Exception as e:
            if "ResourceNotFoundException" in str(e):
                secrets_failed += 1
                results.append(
                    {
                        "function_name": f"secret:{secret_name}",
                        "display_name": f"Secret: {secret_name}",
                        "source_id": secret_name.replace("life-platform/", ""),
                        "healthy": False,
                        "error_type": "SecretMissing",
                        "error_message": f"Secret {secret_name} does not exist",
                    }
                )
                logger.warning(f"SECRET MISSING: {secret_name}")

    # Write results to DynamoDB
    try:
        table.put_item(
            Item={
                "pk": f"USER#{USER_ID}#SOURCE#health_check",
                "sk": f"DATE#{today_str}",
                "date": today_str,
                "checked_at": now.isoformat(),
                "total": len(PIPELINES),
                "passed": pass_count,
                "failed": fail_count,
                "paused": paused_count,
                "secrets_total": len(REQUIRED_SECRETS),
                "secrets_failed": secrets_failed,
                "results": json.dumps(results),
                "failures": json.dumps([r for r in results if not r.get("paused") and not r["healthy"]]),
            }
        )
        logger.info(
            f"Health check stored: {pass_count} pass, {fail_count} fail, {paused_count} paused, {secrets_failed}/{len(REQUIRED_SECRETS)} secrets failed"
        )
    except Exception as e:
        logger.error(f"Failed to store health check: {e}")

    return {
        "statusCode": 200,
        "body": json.dumps(
            {
                "passed": pass_count,
                "failed": fail_count,
                "paused": paused_count,
                "total": len(PIPELINES),
                "secrets_total": len(REQUIRED_SECRETS),
                "secrets_failed": secrets_failed,
                "failures": [
                    {"name": r["display_name"], "error": r.get("error_message", "")}
                    for r in results
                    if not r.get("paused") and not r["healthy"]
                ],
            }
        ),
    }
