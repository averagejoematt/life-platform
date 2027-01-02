#!/usr/bin/env python3
"""
tests/test_integration_aws.py — Integration tests that run against live AWS.

These tests verify what offline unit tests cannot: IAM permissions, Lambda
Layer references, handler names, EventBridge rules, and basic invocability.
They catch the root cause of ~80% of historical incidents.

PREREQUISITES:
  - AWS credentials configured (AWS_PROFILE or env vars)
  - boto3 installed
  - Region: us-west-2

USAGE:
  python3 -m pytest tests/test_integration_aws.py -v --tb=short
  python3 -m pytest tests/test_integration_aws.py -v -k "test_handlers"   # one test
  python3 -m pytest tests/test_integration_aws.py -v -m integration       # by marker

SKIP:
  Tests skip automatically if no AWS credentials are available.
  They also skip if the platform is in a known maintenance state.

DESIGN PRINCIPLES (Jin Park / Viktor Sorokin, R11):
  - Every test catches a specific class of historical incident
  - Tests are read-only (no writes, no state changes)
  - Tests run in <60 seconds total
  - Tests fail loudly with actionable fix instructions
  - A passing run here means "works in AWS", not just "works in code"

RUN MANUALLY (not in CI/CD):
  These tests require live AWS credentials and are NOT wired into GitHub Actions
  (R12 Item 5). They are manual-only by design:
    1. They require AWS credentials not available in standard CI
    2. They invoke Lambdas (I3, I10) which could affect state
    3. They are best run as a post-CDK-deploy health check, not on every PR
  Run after any CDK deploy: python3 -m pytest tests/test_integration_aws.py -v --tb=short
  See RUNBOOK.md ’Session Close Checklist’ for trigger guidance.

v1.0.0 — 2026-03-14 (R11 engineering strategy item 8)
v1.1.0 — 2026-03-15 (R12: +I11 data-reconciliation check, manual-only doc)
"""

import json
import os
import sys
import textwrap

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REGION = "us-west-2"
ACCOUNT = "205930651321"
TABLE_NAME = "life-platform"
BUCKET = "matthew-life-platform"
DLQ_URL = f"https://sqs.{REGION}.amazonaws.com/{ACCOUNT}/life-platform-ingestion-dlq"
SHARED_LAYER_NAME = "life-platform-shared-utils"  # RETIRED (#781) — I2 asserts nothing references it


# ══════════════════════════════════════════════════════════════════════════════
# BOTO3 AVAILABILITY + CREDENTIAL CHECK
# ══════════════════════════════════════════════════════════════════════════════


def _get_boto3():
    """Return boto3 or skip if not available / no credentials."""
    try:
        import boto3
        from botocore.exceptions import ClientError, NoCredentialsError  # noqa: F401

        # Quick credential check
        sts = boto3.client("sts", region_name=REGION)
        sts.get_caller_identity()
        return boto3
    except ImportError:
        pytest.skip("boto3 not installed")
    except Exception as e:
        pytest.skip(f"No AWS credentials: {e}")


# Marker for all integration tests
pytestmark = pytest.mark.integration


# ══════════════════════════════════════════════════════════════════════════════
# I1 — Lambda handler names match expected module pattern
# Root cause of: 2026-02-28 P1 (5 Lambdas failing), 2026-03-12 P0 alarm flood
# ══════════════════════════════════════════════════════════════════════════════

# Expected handler mapping: function_name → expected_module_prefix
EXPECTED_HANDLERS = {
    "whoop-data-ingestion": "whoop_lambda",
    "strava-data-ingestion": "strava_lambda",
    "withings-data-ingestion": "withings_lambda",
    "habitify-data-ingestion": "habitify_lambda",
    "eightsleep-data-ingestion": "eightsleep_lambda",
    "macrofactor-data-ingestion": "macrofactor_lambda",
    "todoist-data-ingestion": "todoist_lambda",
    "notion-journal-ingestion": "notion_lambda",
    "health-auto-export-webhook": "health_auto_export_lambda",
    "daily-brief": "daily_brief_lambda",
    "weekly-digest": "weekly_digest_lambda",
    "life-platform-mcp": "mcp_server",
    "life-platform-freshness-checker": "freshness_checker_lambda",
    "character-sheet-compute": "character_sheet_lambda",
    "daily-metrics-compute": "daily_metrics_compute_lambda",
    "daily-insight-compute": "daily_insight_compute_lambda",
    "anomaly-detector": "anomaly_detector_lambda",
    "life-platform-canary": "canary_lambda",
    "life-platform-dlq-consumer": "dlq_consumer_lambda",
}


def _load_not_deployed_functions():
    """Load function names flagged as not_deployed in lambda_map.json."""
    map_path = os.path.join(ROOT, "ci", "lambda_map.json")
    try:
        with open(map_path) as f:
            lmap = json.load(f)
        return {v["function"] for v in lmap.get("lambdas", {}).values() if isinstance(v, dict) and v.get("not_deployed")}
    except Exception:
        return set()


def test_i1_lambda_handlers_match_expected():
    """I1: Lambda handlers in AWS must match expected module names.

    Catches CDK reconcile regression (2026-03-12 P0): CDK overwrites live
    handler config with wrong module name → Lambda silently fails on every
    invocation until the alarm fires hours later.

    Skips functions flagged as not_deployed in lambda_map.json.

    Fix: aws lambda update-function-configuration --function-name <fn>
         --handler <module>.lambda_handler --region us-west-2
    """
    boto3 = _get_boto3()
    lc = boto3.client("lambda", region_name=REGION)
    not_deployed = _load_not_deployed_functions()

    failures = []
    for fn_name, expected_module in EXPECTED_HANDLERS.items():
        if fn_name in not_deployed:
            continue
        try:
            config = lc.get_function_configuration(FunctionName=fn_name)
            actual_handler = config["Handler"]
            # P3.1 (2026-05-25): handlers are subpackage-qualified now, e.g.
            # "ingestion.whoop_lambda.lambda_handler". Strip the entry-point
            # (last component) then take the LAST module-path component as the
            # "basename" to compare against EXPECTED_HANDLERS.
            # Examples:
            #   "ingestion.whoop_lambda.lambda_handler" → "whoop_lambda"
            #   "site_api_lambda.lambda_handler" (flat) → "site_api_lambda"
            handler_module_path = actual_handler.rsplit(".", 1)[0]  # strip entry point
            actual_module = handler_module_path.rsplit(".", 1)[-1]  # basename

            if actual_module == "lambda_function":
                failures.append(
                    f"{fn_name}: handler is 'lambda_function.lambda_handler' " f"(CDK reconcile regression — expected '{expected_module}')"
                )
            elif actual_module != expected_module:
                failures.append(f"{fn_name}: module '{actual_module}' != expected '{expected_module}'")
        except Exception as e:
            if "ResourceNotFoundException" in str(e):
                failures.append(f"{fn_name}: Lambda does not exist in AWS")
            # Other errors (throttling etc.) — don't fail the test
            pass

    assert not failures, (
        f"I1 FAIL: {len(failures)} Lambda handler mismatch(es):\n"
        + "\n".join(f"  ❌ {f}" for f in failures)
        + "\n\nRun: bash deploy/post_cdk_reconcile_smoke.sh"
    )


# ══════════════════════════════════════════════════════════════════════════════
# I2 — Shared layer is retired: nothing may reference it (#781)
# Root cause class: layer-version drift (2026-03-09 P2, #697 personal_baselines).
# The layer is gone — shared modules ship inside every function bundle
# (deploy/build_bundle.py). Any function still referencing the layer either
# predates the collapse (redeploy its stack) or a regression re-attached it.
# ══════════════════════════════════════════════════════════════════════════════


def test_i2_shared_layer_retired():
    """I2: No Lambda function may reference the retired shared-utils layer."""
    boto3 = _get_boto3()
    lc = boto3.client("lambda", region_name=REGION)

    attached = []
    paginator = lc.get_paginator("list_functions")
    for page in paginator.paginate():
        for fn in page["Functions"]:
            for layer in fn.get("Layers", []):
                if SHARED_LAYER_NAME in layer.get("Arn", ""):
                    attached.append(f"{fn['FunctionName']} → {layer['Arn']}")

    assert not attached, (
        f"I2 FAIL: {len(attached)} function(s) still reference the RETIRED shared layer:\n"
        + "\n".join(f"  ⚠️  {s}" for s in attached)
        + "\n\nShared code ships inside the bundle now (#781). "
        "Fix: cd cdk && npx cdk deploy <their stacks> (removes the layer reference)."
    )


# ══════════════════════════════════════════════════════════════════════════════
# I3 — Spot-check Lambda invocability (no import errors)
# Root cause of: 2026-03-09 P2, 2026-02-28 P1 (ImportModuleError at runtime)
# ══════════════════════════════════════════════════════════════════════════════

SPOT_CHECK_LAMBDAS = [
    "life-platform-canary",  # always safe to invoke
    "life-platform-freshness-checker",  # read-only, non-destructive
    "life-platform-mcp",  # MCP health check (warmer path)
]


def test_i3_spot_check_lambda_invocability():
    """I3: Spot-check that key Lambdas boot without ImportModuleError.

    Tests the import stage specifically — wrong handler module, missing
    Layer dependency, or broken __init__.py all surface as import errors.

    Lambdas tested: canary (safe), freshness checker (read-only), MCP (health).
    """
    boto3 = _get_boto3()
    lc = boto3.client("lambda", region_name=REGION)
    import tempfile

    failures = []
    for fn_name in SPOT_CHECK_LAMBDAS:
        try:
            with tempfile.NamedTemporaryFile(suffix=".json", delete=False):
                pass

            response = lc.invoke(
                FunctionName=fn_name,
                Payload=json.dumps({"dry_run": True, "__integration_test": True}),
            )
            response["StatusCode"]
            payload = json.loads(response["Payload"].read())

            # Check for function-level errors
            if "FunctionError" in response:
                error_type = payload.get("errorType", "unknown")
                error_msg = payload.get("errorMessage", "")[:120]

                if "ImportModuleError" in error_type or "ImportModuleError" in error_msg:
                    failures.append(f"{fn_name}: ImportModuleError — {error_msg}")
                elif "AccessDenied" in error_msg:
                    failures.append(f"{fn_name}: AccessDenied — IAM permission missing")
                else:
                    # Non-import errors are warnings (could be expected, e.g. no data)
                    pass  # Don't fail on functional errors, only structural ones

        except Exception as e:
            failures.append(f"{fn_name}: invocation exception — {e}")

    assert not failures, (
        f"I3 FAIL: {len(failures)} Lambda(s) have structural errors:\n"
        + "\n".join(f"  ❌ {f}" for f in failures)
        + "\n\nThese are import/IAM errors that prevent ANY invocation from working."
    )


# ══════════════════════════════════════════════════════════════════════════════
# I4 — DynamoDB table exists with deletion protection + PITR
# Root cause of: would be catastrophic data loss
# ══════════════════════════════════════════════════════════════════════════════


def test_i4_dynamodb_table_healthy():
    """I4: DynamoDB table exists, has deletion protection, and PITR enabled."""
    boto3 = _get_boto3()
    ddb = boto3.client("dynamodb", region_name=REGION)

    try:
        desc = ddb.describe_table(TableName=TABLE_NAME)["Table"]
    except Exception as e:
        pytest.fail(f"I4 FAIL: Could not describe DynamoDB table '{TABLE_NAME}': {e}")

    status = desc.get("TableStatus")
    assert status == "ACTIVE", f"I4 FAIL: Table status is '{status}' (expected ACTIVE)"

    deletion_protection = desc.get("DeletionProtectionEnabled", False)
    assert deletion_protection, (
        "I4 FAIL: DynamoDB deletion protection is OFF — risk of accidental deletion!\n"
        "Fix: aws dynamodb update-table --table-name life-platform "
        "--deletion-protection-enabled --region us-west-2"
    )

    # Check PITR
    try:
        pitr = ddb.describe_continuous_backups(TableName=TABLE_NAME)
        pitr_status = pitr["ContinuousBackupsDescription"]["PointInTimeRecoveryDescription"]["PointInTimeRecoveryStatus"]
        assert pitr_status == "ENABLED", f"I4 FAIL: PITR is '{pitr_status}' (expected ENABLED) — no 35-day backup!"
    except Exception as e:
        pytest.fail(f"I4 FAIL: Could not check PITR status: {e}")

    # Check required GSIs are present (#371: managed-where ledger assertion).
    # GSI1 (reading due-date sparse) and GSI2 (reading overview) are out-of-IaC
    # per ADR-097; they must survive a CDK full deploy since the table is imported.
    gsi_names = {g.get("IndexName") for g in desc.get("GlobalSecondaryIndexes", [])}
    for required_gsi in ("GSI1", "GSI2"):
        assert required_gsi in gsi_names, (
            f"I4 FAIL: Required GSI '{required_gsi}' is missing from DynamoDB table '{TABLE_NAME}'. "
            f"Present GSIs: {gsi_names}. Check docs/MANAGED_WHERE_LEDGER.md for recovery steps."
        )


# ══════════════════════════════════════════════════════════════════════════════
# I5 — Critical secrets exist in Secrets Manager
# Root cause of: 2026-03-08 P3 (stale SECRET_NAME env var pointing at deleted secret)
# ══════════════════════════════════════════════════════════════════════════════

REQUIRED_SECRETS = [
    # #6351: the legacy Anthropic key secret is no longer required — nothing reads it (Bedrock/IAM, ADR-062).
    "life-platform/whoop",
    "life-platform/strava",
    "life-platform/withings",
    "life-platform/eightsleep",
    "life-platform/todoist",
    "life-platform/notion",
    "life-platform/habitify",
]

DELETED_SECRETS = [
    "life-platform/api-keys",  # permanently deleted 2026-03-14
]


def test_i5_required_secrets_exist():
    """I5: All critical secrets must exist and not be in a deleted state."""
    boto3 = _get_boto3()
    sm = boto3.client("secretsmanager", region_name=REGION)

    missing = []
    for secret_name in REQUIRED_SECRETS:
        try:
            desc = sm.describe_secret(SecretId=secret_name)
            if desc.get("DeletedDate"):
                missing.append(f"{secret_name}: MARKED FOR DELETION")
        except Exception as e:
            if "ResourceNotFoundException" not in str(e):
                raise  # #6238: AccessDenied etc. must fail loudly, never read as "secret present"
            missing.append(f"{secret_name}: DOES NOT EXIST")

    # Verify permanently deleted secrets are actually gone
    still_alive = []
    for secret_name in DELETED_SECRETS:
        try:
            desc = sm.describe_secret(SecretId=secret_name)
            if not desc.get("DeletedDate"):
                still_alive.append(f"{secret_name}: still active (should be deleted)")
        except Exception as e:
            if "ResourceNotFoundException" not in str(e):
                raise  # #6238: only "not found" proves a secret is gone

    assert not missing, f"I5 FAIL: {len(missing)} required secret(s) missing or deleted:\n" + "\n".join(f"  ❌ {s}" for s in missing)

    assert not still_alive, f"I5 WARN: {len(still_alive)} secret(s) should have been deleted:\n" + "\n".join(
        f"  ⚠️  {s}" for s in still_alive
    )


# ══════════════════════════════════════════════════════════════════════════════
# I6 — Critical EventBridge rules exist and are enabled
# Root cause of: 2026-03-10 P3 (EB rule deleted, Lambda missed scheduled runs)
# ══════════════════════════════════════════════════════════════════════════════

REQUIRED_EB_RULES = [
    # #5252: no `daily-brief-schedule` here — that Events rule was retired when the brief moved
    # to a zoned EventBridge Scheduler schedule (#4284, CONVENTIONS §1b). A Scheduler schedule
    # is not an Events rule (`DescribeRule` never sees it); it is checked below through
    # `scheduler:GetSchedule`, derived from the schedule table rather than a hashed name.
    # #4284 (ADR-165): every cron row now follows the table's platform_timezone on an EventBridge
    # Scheduler schedule (checked below). What stays an Events rule is fixed-UTC by declaration:
    # the `utc_reason` opt-outs and the `rate(...)` rows — names read live 2026-10-27.
    "LifePlatformIngestion-HabitifyIngestionSchedule8F58-20xjBrPYKtC8",
    "LifePlatformIngestion-HevyBackfillSchedule97BF5DD5-bBl2eglWL6ag",
    "LifePlatformOperational-DlqConsumerScheduleEC15B7F4-jl4JyU2rFaNS",
]

#: The role the CI post-deploy job assumes for I6 (.github/workflows/ci-cd.yml post-deploy-checks).
I6_CI_ROLE = "github-actions-readonly-role"


def _zoned_schedule_rows():
    """The config/schedules.json rows the CDK factory puts on an EventBridge Scheduler schedule
    (a `timezone` row -> lambda_helpers._add_zoned_schedule), as key -> row (#5252)."""
    tests_dir = os.path.dirname(os.path.abspath(__file__))
    if tests_dir not in sys.path:
        sys.path.insert(0, tests_dir)
    from schedule_rows import built_rows

    return {k: r for k, r in built_rows().items() if r.get("timezone")}


def _check_zoned_schedules(scheduler, zoned_rows):
    """Resolve each zoned row to its live Scheduler schedule and read it with GetSchedule.

    #4284 (ADR-165): every cron row is zoned now, a function can carry several (whoop: the
    ingestion, the recovery refresh, the reconciliation), and a few are named. So the identity is
    the TARGET: per function, the multiset of declared (expression, zone, state) must equal the
    live one over every schedule in the default group. Returns the list of issues found."""
    live: dict[str, list] = {}
    for page in scheduler.get_paginator("list_schedules").paginate():
        for summary in page.get("Schedules", []):
            arn = summary.get("Target", {}).get("Arn", "")
            if ":function:" not in arn:
                continue
            sched = scheduler.get_schedule(Name=summary["Name"], GroupName=summary.get("GroupName", "default"))
            live.setdefault(arn.rsplit(":", 1)[-1], []).append(
                (sched.get("ScheduleExpression"), sched.get("ScheduleExpressionTimezone"), sched.get("State"))
            )
    declared: dict[str, list] = {}
    for _key, row in sorted(zoned_rows.items()):
        declared.setdefault(row["function"], []).append(
            (row["expression"], row["timezone"], "ENABLED" if row.get("enabled", True) else "DISABLED")
        )
    issues = []
    for fn, want in sorted(declared.items()):
        got = live.get(fn, [])
        if not got:
            issues.append(f"{fn}: no Scheduler schedule targets it — SCHEDULE DOES NOT EXIST (declared {sorted(want)})")
        elif sorted(got) != sorted(want):
            issues.append(f"{fn}: live {sorted(got)} != declared {sorted(want)} (config/schedules.json)")
    return issues


def test_i6_eventbridge_rules_exist_and_enabled():
    """I6: Critical EventBridge rules — and the zoned Scheduler schedules — must exist and be ENABLED.

    Missing/disabled rules cause scheduled Lambdas to silently stop running.
    Caught the March 10 P3 retroactively — this test would have caught it immediately.

    #5252: the daily brief runs on an EventBridge Scheduler schedule, not an Events rule, so
    every `timezone` row in config/schedules.json is resolved and read with `GetSchedule`.
    If the caller may not read Scheduler (AccessDenied — the CI role lacks the grant today),
    a clean rule leg SKIPS with the reason rather than passing silently: the grant is an
    owner-attended IAM change, never a test edit.
    """
    boto3 = _get_boto3()
    eb = boto3.client("events", region_name=REGION)

    missing = []
    disabled = []

    for rule_name in REQUIRED_EB_RULES:
        try:
            rule = eb.describe_rule(Name=rule_name)
            state = rule.get("State", "UNKNOWN")
            if state != "ENABLED":
                disabled.append(f"{rule_name}: state is '{state}'")
        except Exception as e:
            if "ResourceNotFoundException" in str(e):
                missing.append(f"{rule_name}: RULE DOES NOT EXIST")

    zoned_rows = _zoned_schedule_rows()
    assert zoned_rows, "I6: config/schedules.json carries no `timezone` row — the brief's zoned schedule has left the table"
    scheduler_denied = None
    sched_issues = []
    try:
        sched_issues = _check_zoned_schedules(boto3.client("scheduler", region_name=REGION), zoned_rows)
    except Exception as e:
        if "AccessDenied" not in str(e):
            raise
        scheduler_denied = e

    issues = missing + disabled + sched_issues
    assert not issues, (
        f"I6 FAIL: {len(issues)} EventBridge rule/schedule issue(s):\n"
        + "\n".join(f"  ❌ {i}" for i in issues)
        + "\n\nMissing rules mean Lambdas won't run on schedule!"
    )
    if scheduler_denied is not None:
        pytest.skip(
            f"I6 PARTIAL: {len(REQUIRED_EB_RULES)} Events rules OK; the Scheduler leg ({sorted(zoned_rows)}) is UNCHECKED — "
            f"the caller lacks scheduler:ListSchedules/GetSchedule ({scheduler_denied}). "
            f"On {I6_CI_ROLE} that grant is owner-required (infra/iam, IAM gate, #5252)."
        )


# ══════════════════════════════════════════════════════════════════════════════
# I7 — CloudWatch alarms exist and count matches expected
# Root cause of: would hide incidents if alarms were accidentally deleted
# ══════════════════════════════════════════════════════════════════════════════

EXPECTED_MIN_ALARMS = 40  # alert if dramatically fewer than expected


def test_i7_cloudwatch_alarms_exist():
    """I7: CloudWatch alarm count must meet minimum threshold."""
    boto3 = _get_boto3()
    cw = boto3.client("cloudwatch", region_name=REGION)

    try:
        paginator = cw.get_paginator("describe_alarms")
        alarms = []
        for page in paginator.paginate():
            alarms.extend(page["MetricAlarms"])
        alarm_count = len(alarms)
    except Exception as e:
        pytest.fail(f"I7 FAIL: Could not describe CloudWatch alarms: {e}")

    assert alarm_count >= EXPECTED_MIN_ALARMS, (
        f"I7 FAIL: Only {alarm_count} alarms found (expected ≥{EXPECTED_MIN_ALARMS}). "
        f"Alarms may have been accidentally deleted!\n"
        f"Fix: cdk deploy LifePlatformMonitoring"
    )


# ══════════════════════════════════════════════════════════════════════════════
# I8 — S3 bucket exists with critical config files
# Root cause of: would break AI coaching if board_of_directors.json was deleted
# ══════════════════════════════════════════════════════════════════════════════

REQUIRED_S3_KEYS = [
    "config/board_of_directors.json",
    "config/character_sheet.json",
    # profile.json: profile data lives in DynamoDB (PROFILE#v1), not S3
]


def test_i8_s3_bucket_and_config_files():
    """I8: S3 bucket exists and critical config files are present."""
    boto3 = _get_boto3()
    s3 = boto3.client("s3", region_name=REGION)

    # Check bucket exists
    try:
        s3.head_bucket(Bucket=BUCKET)
    except Exception as e:
        pytest.fail(f"I8 FAIL: S3 bucket '{BUCKET}' not accessible: {e}")

    # Check config files
    missing = []
    for key in REQUIRED_S3_KEYS:
        try:
            s3.head_object(Bucket=BUCKET, Key=key)
        except Exception:
            missing.append(key)

    assert not missing, (
        f"I8 FAIL: {len(missing)} critical config file(s) missing from S3:\n"
        + "\n".join(f"  ❌ s3://{BUCKET}/{k}" for k in missing)
        + "\n\nAI coaching will fall back to defaults without these files."
    )


# ══════════════════════════════════════════════════════════════════════════════
# I9 — SQS DLQ: no DEPLOY-CAUSED messages (transient-aware, #1327)
# Root cause of: 2026-03-08 P3 (DLQ messages accumulated for 2 days unnoticed)
# AND of the opposite failure: one documented-transient Withings message redded
# 38 consecutive main runs 2026-07-12..07-18 (alarm fatigue — a real red went
# unnoticed ~26h inside the noise).
# ══════════════════════════════════════════════════════════════════════════════

# A message older than this predates the deploy that is being verified (a full
# pipeline run is ~20 min) — it is a PRE-EXISTING transient, already covered by
# the dlq-depth CloudWatch alarm + the remediation agent, and must not red a
# green deploy. Messages younger than this arrived during/after the deploy —
# plausibly CAUSED by it — and fail hard.
DLQ_PREEXISTING_AGE_S = 3600


def _dlq_split_fresh_stale(sent_timestamps_ms, now_s, preexisting_age_s=DLQ_PREEXISTING_AGE_S):
    """Split DLQ message SentTimestamps (ms) into (fresh, stale) counts.

    Pure — unit-tested offline by tests/test_unred_main_1327.py. fresh = younger
    than preexisting_age_s (deploy-window ⇒ fail); stale = older (pre-existing
    transient ⇒ warn-lane).
    """
    fresh = sum(1 for t in sent_timestamps_ms if now_s - (t / 1000.0) < preexisting_age_s)
    return fresh, len(sent_timestamps_ms) - fresh


def test_i9_dlq_no_deploy_caused_messages():
    """I9: the DLQ holds no message ATTRIBUTABLE TO THIS DEPLOY.

    Empty queue passes. A non-empty queue is dated by SentTimestamp: messages
    younger than DLQ_PREEXISTING_AGE_S fail the deploy (something this deploy
    shipped is failing); older messages are pre-existing transients — loudly
    warned, never a red (the depth alarm + Mon/Wed/Fri remediation agent own
    their lifecycle). This is the #1327 warn-lane: a red main run means
    action-required again.
    """
    import warnings

    boto3 = _get_boto3()
    sqs = boto3.client("sqs", region_name=REGION)

    try:
        attrs = sqs.get_queue_attributes(
            QueueUrl=DLQ_URL,
            AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"],
        )["Attributes"]
        visible = int(attrs.get("ApproximateNumberOfMessages", 0))
        in_flight = int(attrs.get("ApproximateNumberOfMessagesNotVisible", 0))
        total = visible + in_flight
    except Exception as e:
        pytest.skip(f"Could not check DLQ: {e}")

    if total == 0:
        return

    # Date the messages. VisibilityTimeout=0 keeps the peek non-destructive.
    sent_ms = []
    try:
        resp = sqs.receive_message(
            QueueUrl=DLQ_URL,
            MaxNumberOfMessages=10,
            VisibilityTimeout=0,
            WaitTimeSeconds=1,
            AttributeNames=["SentTimestamp"],
        )
        for m in resp.get("Messages", []):
            ts = m.get("Attributes", {}).get("SentTimestamp")
            if ts:
                sent_ms.append(int(ts))
    except Exception as e:
        warnings.warn(f"I9: could not date {total} DLQ message(s) ({e}) — treating as pre-existing (warn-lane)")
        return

    import time as _time

    fresh, stale = _dlq_split_fresh_stale(sent_ms, _time.time())
    undated = total - len(sent_ms)
    if stale or undated:
        warnings.warn(
            f"I9 WARN: {stale} pre-existing + {undated} undated DLQ message(s) — transients, "
            f"not this deploy's fault. Lifecycle: dlq-depth alarm + remediation agent. "
            f"Drain: manually invoke life-platform-dlq-consumer"
        )
    assert fresh == 0, (
        f"I9 FAIL: {fresh} DLQ message(s) arrived within the last {DLQ_PREEXISTING_AGE_S}s — "
        f"plausibly CAUSED by this deploy (a shipped Lambda is failing now).\n"
        f"Check: aws sqs receive-message --queue-url {DLQ_URL} --region {REGION}"
    )


# ══════════════════════════════════════════════════════════════════════════════
# I10 — MCP Lambda responds to tool list (basic connectivity)
# Root cause of: any MCP deploy issue blocks all Claude tool calls
# ══════════════════════════════════════════════════════════════════════════════


def test_i10_mcp_lambda_responds():
    """I10: MCP Lambda must boot, and must refuse a privileged payload (#5540).

    Tests that the MCP Lambda boots and its handler is reachable, with no auth credentials: it sends
    the scheduled-event shape to the request-serving function, which the #5540 gate
    (mcp/invoke_gate.py) refuses with a 403 BEFORE any privileged branch runs — privileged work
    runs only on life-platform-mcp-warmer. The refusal is logged as `Rejected privileged invoke`
    with the event's keys, so `__integration_test` in that log line attributes it to this test.
    """
    boto3 = _get_boto3()
    lc = boto3.client("lambda", region_name=REGION)

    try:
        # The scheduled-event shape on the MAIN function: booting is proven by the gate answering.
        response = lc.invoke(
            FunctionName="life-platform-mcp",
            Payload=json.dumps({"source": "aws.events", "__integration_test": True}),
        )
    except Exception as e:
        pytest.fail(f"I10 FAIL: Could not invoke MCP Lambda: {e}")

    status = response["StatusCode"]
    assert status == 200, f"I10 FAIL: MCP Lambda returned HTTP {status}"

    payload = json.loads(response["Payload"].read())

    # Check for import error specifically
    if "FunctionError" in response:
        error_type = payload.get("errorType", "")
        error_msg = payload.get("errorMessage", "")[:150]
        if "ImportModuleError" in error_type or "ImportModuleError" in error_msg:
            pytest.fail(
                f"I10 FAIL: MCP Lambda has ImportModuleError — ALL tools broken!\n"
                f"Error: {error_msg}\n"
                f"Fix: bash deploy/deploy_lambda.sh life-platform-mcp lambdas/mcp_server.py"
            )
        pytest.fail(f"I10 FAIL: MCP Lambda raised {payload.get('errorType', '')}: {str(payload.get('errorMessage', ''))[:150]}")

    # #5540: the request-serving function must refuse the privileged shape, never run the warmer.
    assert payload.get("statusCode") == 403, (
        f"I10 FAIL: life-platform-mcp did not refuse a privileged scheduled-event payload "
        f"(statusCode={payload.get('statusCode')!r}) — the #5540 invoke gate is not live on it"
    )


# ══════════════════════════════════════════════════════════════════════════════
# I11 — data-reconciliation Lambda ran recently (end-to-end pipeline health)
# Root cause of: would silently mask data quality issues if reconciliation stops
# Jin (R12): "we don't have end-to-end verification; this is the first step."
# ══════════════════════════════════════════════════════════════════════════════

DRECON_FUNCTION = "life-platform-data-reconciliation"
# V2 P0.9: Lambda runs WEEKLY (cron(30 7 ? * MON *), see operational_stack.py).
# 192h = 8 days = 1 weekly cycle + 1 day grace for cron slippage. Was 48h (wrong).
DRECON_LOOKBACK_HOURS = 192


def test_i11_data_reconciliation_running():
    """I11: data-reconciliation Lambda must have run within the last 48 hours.

    The reconciliation Lambda cross-checks DDB state against ingestion history.
    If it stops running, data quality issues accumulate silently.
    This test is the first step toward Jin's end-to-end pipeline verification.

    Checks:
      1. Lambda exists and is invocable
      2. CloudWatch log group has recent activity (within DRECON_LOOKBACK_HOURS)
    """
    boto3 = _get_boto3()
    lc = boto3.client("lambda", region_name=REGION)
    logs = boto3.client("logs", region_name=REGION)

    # Step 1: Lambda must exist
    try:
        lc.get_function_configuration(FunctionName=DRECON_FUNCTION)
    except Exception as e:
        if "ResourceNotFoundException" in str(e):
            pytest.skip(f"I11: {DRECON_FUNCTION} Lambda not found — may not be deployed yet")
        pytest.fail(f"I11 FAIL: Could not describe {DRECON_FUNCTION}: {e}")

    # Step 2: CloudWatch log group has recent activity
    log_group = f"/aws/lambda/{DRECON_FUNCTION}"
    import time as _time

    cutoff_ms = int((_time.time() - DRECON_LOOKBACK_HOURS * 3600) * 1000)

    try:
        streams = logs.describe_log_streams(
            logGroupName=log_group,
            orderBy="LastEventTime",
            descending=True,
            limit=1,
        ).get("logStreams", [])
    except Exception as e:
        if "ResourceNotFoundException" in str(e):
            pytest.fail(
                f"I11 FAIL: No CloudWatch log group for {DRECON_FUNCTION}. "
                f"Lambda has never run or logs are missing!\n"
                f"Check: aws lambda invoke --function-name {DRECON_FUNCTION} "
                f"--payload '{{}}' /tmp/recon.json --region {REGION}"
            )
        pytest.skip(f"I11: Could not check CloudWatch logs: {e}")

    if not streams:
        pytest.fail(f"I11 FAIL: {DRECON_FUNCTION} log group exists but has no log streams. " f"Lambda has never successfully run!")

    last_event_ms = streams[0].get("lastEventTimestamp", 0)
    if last_event_ms < cutoff_ms:
        import datetime as _dt

        last_run = _dt.datetime.fromtimestamp(last_event_ms / 1000).strftime("%Y-%m-%d %H:%M UTC")
        pytest.fail(
            f"I11 FAIL: {DRECON_FUNCTION} last ran at {last_run} "
            f"({DRECON_LOOKBACK_HOURS}h+ ago). Expected to run weekly (Mon 07:30 UTC).\n"
            f"Manual trigger: aws lambda invoke --function-name {DRECON_FUNCTION} "
            f"--payload '{{}}' /tmp/recon.json --region {REGION}"
        )


# ══════════════════════════════════════════════════════════════════════════════
# I12 — MCP tool call with response shape validation (R13-F02)
# Root cause it prevents: MCP server starts but tools return wrong shape
# (IAM gap, schema mismatch, import error in tool function)
# ══════════════════════════════════════════════════════════════════════════════


def test_i12_mcp_tool_call_response_shape():
    """I12: MCP server must execute a representative tool call and return valid JSON
    with the expected content array shape.

    R13-F02: Validates the full MCP path — auth, tool dispatch, DDB read, serialisation.
    Uses `get_weight_loss_progress` as the probe: it reads DDB but writes nothing and is
    always fast (<5s). Passes even when no data has been ingested yet.

    Failure modes caught: IAM DDB read denied, tool import error, response serialisation
    failure, wrong handler name post-CDK-deploy.
    """
    boto3 = _get_boto3()
    lc = boto3.client("lambda", region_name=REGION)
    sm = boto3.client("secretsmanager", region_name=REGION)

    # Get the MCP API key to build a valid Bearer token
    try:
        secret = sm.get_secret_value(SecretId="life-platform/mcp-api-key")
        api_key = secret["SecretString"]
    except Exception as e:
        pytest.skip(f"I12: Cannot retrieve MCP API key: {e}")

    import hashlib
    import hmac as _hmac

    sig = _hmac.new(api_key.encode(), b"life-platform-bearer-v1", hashlib.sha256).hexdigest()
    bearer = f"lp_{sig}"

    # Build a minimal MCP tools/call JSON-RPC payload
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "get_weight_loss_progress",
            "arguments": {},
        },
    }
    event = {
        "requestContext": {
            "http": {"method": "POST", "path": "/"},
            "domainName": "mcp-endpoint.lambda-url.us-west-2.on.aws",  # SEC-02 #780: synthetic host; real URL is not committed
        },
        "headers": {"authorization": f"Bearer {bearer}"},
        "body": json.dumps(payload),
        "isBase64Encoded": False,
    }

    try:
        response = lc.invoke(
            FunctionName="life-platform-mcp",
            Payload=json.dumps(event),
        )
    except Exception as e:
        pytest.fail(f"I12 FAIL: Could not invoke MCP Lambda: {e}")

    if "FunctionError" in response:
        raw = json.loads(response["Payload"].read())
        pytest.fail(f"I12 FAIL: MCP Lambda returned FunctionError: " f"{raw.get('errorType')}: {raw.get('errorMessage', '')[:150]}")

    raw_body = json.loads(response["Payload"].read())
    body_str = raw_body.get("body", "")

    try:
        body = json.loads(body_str)
    except (json.JSONDecodeError, TypeError) as e:
        pytest.fail(f"I12 FAIL: MCP response body is not valid JSON: {e}\nRaw: {body_str[:200]}")

    # Validate JSON-RPC response shape
    assert "jsonrpc" in body, f"I12 FAIL: response missing 'jsonrpc' field: {body}"
    assert "result" in body or "error" in body, f"I12 FAIL: response has neither 'result' nor 'error': {body}"

    if "error" in body:
        # An RPC-level error (e.g. auth failure) is a real failure
        pytest.fail(f"I12 FAIL: MCP tool call returned RPC error: {body['error']}.\n" "Check IAM permissions and Bearer token derivation.")

    result = body.get("result", {})
    content = result.get("content", [])
    assert isinstance(content, list) and len(content) > 0, f"I12 FAIL: result.content is empty or not a list: {result}"

    # Content items must have type and text
    first = content[0]
    assert first.get("type") == "text", f"I12 FAIL: content[0].type is not 'text': {first}"
    text = first.get("text", "")
    assert len(text) > 10, f"I12 FAIL: content[0].text is suspiciously short: {text!r}"

    # Must be parseable JSON (tool returns a dict)
    try:
        tool_result = json.loads(text)
    except json.JSONDecodeError as e:
        pytest.fail(f"I12 FAIL: tool result text is not valid JSON: {e}\nText: {text[:200]}")

    assert isinstance(tool_result, dict), f"I12 FAIL: tool result is not a dict: {type(tool_result)}"


# ══════════════════════════════════════════════════════════════════════════════
# I13 — Freshness checker returns valid data (R13-F02)
# Root cause it prevents: freshness Lambda exits 0 but freshness data is wrong/absent
# ══════════════════════════════════════════════════════════════════════════════

FRESHNESS_FUNCTION = "life-platform-freshness-checker"
_FRESHNESS_EXPECTED_SOURCES = ["whoop", "withings", "strava", "habitify"]


def test_i13_freshness_checker_returns_valid_data():
    """I13: Freshness checker Lambda must return structured data with at least
    the core health sources present and having non-null last-seen dates.

    R13-F02: Validates the DDB read path for freshness data. An invocation
    that returns 200 but empty/malformed freshness data indicates a DDB
    schema mismatch, missing partition, or IAM read gap that wouldn't show
    up in the liveness checks of I3/I10.
    """
    boto3 = _get_boto3()
    lc = boto3.client("lambda", region_name=REGION)

    try:
        response = lc.invoke(
            FunctionName=FRESHNESS_FUNCTION,
            Payload=json.dumps({}),
        )
    except Exception as e:
        pytest.fail(f"I13 FAIL: Could not invoke {FRESHNESS_FUNCTION}: {e}")

    status = response["StatusCode"]
    assert status == 200, f"I13 FAIL: {FRESHNESS_FUNCTION} returned HTTP {status}"

    if "FunctionError" in response:
        payload = json.loads(response["Payload"].read())
        pytest.fail(
            f"I13 FAIL: {FRESHNESS_FUNCTION} FunctionError: " f"{payload.get('errorType')}: {payload.get('errorMessage', '')[:150]}"
        )

    raw = json.loads(response["Payload"].read())

    # Freshness checker returns a JSON body — parse it
    body_str = raw.get("body", raw) if isinstance(raw, dict) else raw
    if isinstance(body_str, str):
        try:
            body = json.loads(body_str)
        except json.JSONDecodeError:
            body = raw
    else:
        body = body_str

    # Must contain some freshness data — accept several possible shapes
    has_sources = isinstance(body, dict) and (
        "sources" in body or "freshness" in body or any(src in str(body).lower() for src in _FRESHNESS_EXPECTED_SOURCES)
    )

    assert has_sources, (
        f"I13 FAIL: Freshness checker response does not contain expected source data.\n"
        f"Expected at least one of: {_FRESHNESS_EXPECTED_SOURCES}\n"
        f"Got: {str(body)[:400]}"
    )


# ══════════════════════════════════════════════════════════════════════════════
# I14 — Canary Lambda MCP check passes end-to-end (R14-F04)
# Root cause it prevents: canary silently broken for ~5 versions due to
# auth changes (R13-F05 HMAC bearer migration) not reflected in canary's
# Bearer token derivation — canary reported "skip" but not caught as failure.
# ══════════════════════════════════════════════════════════════════════════════

CANARY_FUNCTION = "life-platform-canary"


def test_i14_canary_mcp_check_passes():
    """I14: Canary Lambda must execute the mcp_only=True path without errors
    and report all_pass=True.

    R14-F04: The canary was silently broken for ~5 versions after the
    R13-F05 HMAC bearer auth migration. The mcp_only path tests exactly the
    auth derivation + MCP tool-list round-trip that broke. A test here catches
    future canary regressions immediately rather than discovering them at the
    next architecture review.

    Failure modes caught:
      - ImportModuleError in canary_lambda (structural)
      - MCP auth derivation mismatch (HMAC secret changed or rotated)
      - MCP Lambda unreachable / returned wrong HTTP status
      - MCP tools/list returned < 50 tools (SIMP-1 headroom guard)
      - Canary SES or CloudWatch IAM gaps (env var errors that prevent invocation)

    Note: mcp_only=True skips the DDB/S3 round-trip checks so this test is
    read-safe — no write operations on real data partitions.
    """
    boto3 = _get_boto3()
    lc = boto3.client("lambda", region_name=REGION)

    # Invoke canary in mcp_only mode — skips DDB/S3, only tests MCP reachability
    try:
        response = lc.invoke(
            FunctionName=CANARY_FUNCTION,
            Payload=json.dumps({"mcp_only": True, "__integration_test": True}),
        )
    except Exception as e:
        pytest.fail(f"I14 FAIL: Could not invoke {CANARY_FUNCTION}: {e}")

    status = response["StatusCode"]
    assert status == 200, f"I14 FAIL: Lambda invocation returned HTTP {status}"

    # Check for Lambda-level errors (import error, unhandled exception, etc.)
    if "FunctionError" in response:
        raw = json.loads(response["Payload"].read())
        error_type = raw.get("errorType", "unknown")
        error_msg = raw.get("errorMessage", "")[:200]
        pytest.fail(
            f"I14 FAIL: {CANARY_FUNCTION} FunctionError ({error_type}): {error_msg}\n"
            f"If ImportModuleError: redeploy canary — bash deploy/deploy_lambda.sh "
            f"{CANARY_FUNCTION} lambdas/canary_lambda.py\n"
            f"If auth error: check life-platform/mcp-api-key secret and HMAC derivation in canary_lambda.py"
        )

    raw_payload = json.loads(response["Payload"].read())

    # Parse the canary response body
    body_str = raw_payload.get("body", "")
    try:
        body = json.loads(body_str)
    except (json.JSONDecodeError, TypeError) as e:
        pytest.fail(f"I14 FAIL: Canary response body is not valid JSON: {e}\nRaw: {str(raw_payload)[:300]}")

    # Must report all_pass=True — any failure in the MCP check shows here
    all_pass = body.get("all_pass", False)
    failures = body.get("failures", -1)
    results = body.get("results", {})
    mcp_result = results.get("mcp", {})

    assert all_pass, (
        f"I14 FAIL: Canary reported {failures} failure(s) in mcp_only mode.\n"
        f"MCP result: {mcp_result}\n\n"
        f"Most likely causes:\n"
        f"  1. MCP auth regression — check life-platform/mcp-api-key and HMAC derivation\n"
        f"     (canary derives Bearer via hmac(api_key, b'life-platform-bearer-v1', sha256))\n"
        f"  2. MCP Lambda unreachable — check life-platform-mcp CloudWatch logs\n"
        f"  3. MCP tools/list < 50 tools — SIMP-1 cut went too far or deploy regressed\n"
        f"  4. MCP_FUNCTION_URL env var missing on canary Lambda\n\n"
        f"Full canary response: {json.dumps(body, indent=2)}"
    )

    # Verify MCP result has expected shape
    assert mcp_result.get("ok") is True, f"I14 FAIL: MCP check did not return ok=True: {mcp_result}"

    # Latency sanity check — MCP cold start should be < 10s
    latency_ms = mcp_result.get("latency_ms", 0)
    assert latency_ms < 10_000, (
        f"I14 WARN: MCP latency {latency_ms}ms exceeds 10s — Lambda may be cold-starting " f"or experiencing resource contention."
    )


# ══════════════════════════════════════════════════════════════════════════════
# I15 — Reserved concurrency guard
# Catches: "Lambda quota raised to 100 but CDK reserved-concurrency overrides
# are still commented out" (or the inverse: quota still 10 but someone
# uncommented them and the deploy will fail).
# Added 2026-05-24 per P1.2 of the holistic platform investment plan.
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.integration
def test_i15_reserved_concurrency_guard():
    """I15: account quota and CDK reserved-concurrency overrides must agree.

    Reserved-concurrency overrides are pre-staged as commented-out lines in
    cdk/stacks/{ingestion,operational}_stack.py. They MUST stay commented while
    the account concurrency quota is at the AWS default of 10 (otherwise CDK
    deploys fail). They SHOULD be uncommented once AWS Support raises the
    quota (case 177921309700709).
    """

    boto3 = _get_boto3()
    lambda_client = boto3.client("lambda", region_name=REGION)

    try:
        account_settings = lambda_client.get_account_settings()
        # AccountLimit.ConcurrentExecutions is the regional concurrent-execution cap.
        quota = account_settings["AccountLimit"]["ConcurrentExecutions"]
    except Exception as e:
        pytest.skip(f"I15 SKIP: could not fetch Lambda account settings: {e}")

    stack_files = [
        os.path.join(ROOT, "cdk", "stacks", "ingestion_stack.py"),
        os.path.join(ROOT, "cdk", "stacks", "operational_stack.py"),
        os.path.join(ROOT, "cdk", "stacks", "compute_stack.py"),
        os.path.join(ROOT, "cdk", "stacks", "mcp_stack.py"),
    ]
    uncommented_lines = []
    commented_lines = []
    for path in stack_files:
        if not os.path.exists(path):
            continue
        with open(path) as f:
            for lineno, line in enumerate(f, 1):
                if "ReservedConcurrentExecutions" not in line:
                    continue
                stripped = line.lstrip()
                if stripped.startswith("#"):
                    commented_lines.append(f"{os.path.basename(path)}:{lineno}")
                else:
                    uncommented_lines.append(f"{os.path.basename(path)}:{lineno}")

    if quota < 100 and uncommented_lines:
        pytest.fail(
            f"I15 FAIL: Account quota is {quota} (< 100) but CDK has "
            f"{len(uncommented_lines)} uncommented reserved-concurrency override(s):\n"
            + "\n".join(f"    {ln}" for ln in uncommented_lines)
            + "\n\nThis combination will fail CDK deploy. Either re-comment the "
            "overrides, or wait for AWS Support case 177921309700709 to raise quota to 100+."
        )

    if quota >= 100 and commented_lines and not uncommented_lines:
        pytest.fail(
            f"I15 FAIL: Account quota is {quota} (≥ 100, raised by AWS), but ALL "
            f"reserved-concurrency overrides are still commented out:\n"
            + "\n".join(f"    {ln}" for ln in commented_lines)
            + "\n\nFix: uncomment the overrides in the listed CDK stacks and "
            "cdk deploy --all to protect critical Lambdas from starve-out."
        )


# ══════════════════════════════════════════════════════════════════════════════
# I16 — Ingest → DDB sanity check
# Each day after genesis, at least 2 ingestion sources should have a DATE#
# record. Catches "ingest cron silently broken — daily-brief renders zeros".
# Added 2026-05-24 per P2.1 of the holistic platform investment plan.
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.integration
def test_i16_recent_ingest_records_exist():
    """I16: no INFRASTRUCTURE source has breached its OWN declared staleness window.

    #2651. This test used to hardcode `["withings", "whoop", "macrofactor",
    "todoist", "notion"]` and a flat 2-day window, and required >=2 of them to have
    a record. Both halves were wrong:

      * The window was not each source's own contract. Measured 2026-08-14,
        `withings` (age ~77h against its declared 168h threshold) and `todoist`
        (~53h against 72h) were BOTH FRESH by their own registry facets, and the
        test failed on them anyway.
      * Three of the five were BEHAVIORAL sources — weigh-ins, food logs, Todoist
        tasks. Their silence means the human did not log, not that ingestion broke.
        The old docstring said so out loud ("This is NOT a code regression — the
        platform is faithfully reporting that you haven't been logging"), which is
        an admission that the assertion was measuring the wrong thing. A gate that
        reds on honest data teaches people to ignore it.

    CLAUDE.md forbids hand-stating a source's cadence (#2003) precisely for this;
    the rule was guarded for `docs/` but not for `tests/`. So nothing here is
    hand-listed: the source set, the per-source threshold and the
    behavioral/paused exclusions are all read from
    `lambdas/ingestion/source_registry.py`.
    """
    from datetime import date, datetime, timezone

    boto3 = _get_boto3()

    sys.path.insert(0, os.path.join(ROOT, "lambdas"))
    # #3222: EXPERIMENT_START_DATE names a PACIFIC calendar day, so "have we reached
    # genesis yet" is a Pacific question — a UTC `today` declares genesis reached seven
    # hours early every evening. `now` below stays UTC on purpose: it feeds an age-in-hours
    # instant computation, not a day comparison.
    from common.constants import EXPERIMENT_START_DATE
    from common.pacific_time import pacific_today
    from ingestion import source_registry as reg

    genesis = datetime.strptime(EXPERIMENT_START_DATE, "%Y-%m-%d").date()
    now = datetime.now(timezone.utc)
    today_pt = date.fromisoformat(pacific_today())
    if today_pt < genesis:
        pytest.skip(f"I16 SKIP: pre-genesis (today={today_pt}, genesis={genesis})")

    # Infrastructure sources only: monitored, not paused, not behavioral. A
    # behavioral source's staleness is a logging lapse and never pages (see the
    # registry's own header) — asserting on it here would re-introduce the flake.
    behavioral = reg.behavioral_source_keys()
    overrides = reg.stale_hours_overrides()
    monitored = {k: v for k, v in reg._active_monitored().items() if k not in behavioral}
    assert monitored, "derived no infrastructure sources — the registry accessors moved (#2651)"

    ddb = boto3.client("dynamodb", region_name=REGION)
    breached, checked = [], []
    for source in sorted(monitored):
        stale_hours = overrides.get(source, reg.DEFAULT_STALE_HOURS)
        resp = ddb.query(
            TableName=TABLE_NAME,
            KeyConditionExpression="pk = :p AND begins_with(sk, :s)",
            ExpressionAttributeValues={":p": {"S": f"USER#matthew#SOURCE#{source}"}, ":s": {"S": "DATE#"}},
            ScanIndexForward=False,
            Limit=1,
            ProjectionExpression="sk",
        )
        items = resp.get("Items") or []
        if not items:
            breached.append(f"{source}: NO DATE# records at all (threshold {stale_hours}h)")
            continue
        # Some sources sub-key their rows (whoop: DATE#YYYY-MM-DD#WORKOUT#<uuid>).
        # The date SEGMENT still orders lexically with plain DATE# rows, so the
        # newest sk's first segment is the newest date; parse that segment only.
        # A key whose first segment is not a date still reports unparseable —
        # this widens the accepted SHAPE, never the accepted content (found as a
        # standing local red on 2026-08-16: whoop's newest row was a fresh
        # workout sub-key and the gate called it unparseable).
        latest = items[0]["sk"]["S"][len("DATE#") :].split("#")[0]
        try:
            age_h = (now - datetime.strptime(latest, "%Y-%m-%d").replace(tzinfo=timezone.utc)).total_seconds() / 3600
        except ValueError:
            breached.append(f"{source}: unparseable sort key {items[0]['sk']['S']!r}")
            continue
        checked.append(f"{source}@{latest} ({age_h:.0f}h/{stale_hours}h)")
        # The record is stamped with a DATE, so "today's record" is 0h old at 00:00Z
        # and 24h old just before midnight. Allow one day of stamp granularity on top
        # of the declared threshold rather than re-deriving a cadence here.
        if age_h > stale_hours + 24:
            breached.append(f"{source}: latest {latest} is {age_h:.0f}h old, threshold {stale_hours}h (+24h grace)")

    assert not breached, "I16 FAIL — source(s) past their OWN declared stale_hours:\n  " + "\n  ".join(breached) + f"\n\nChecked: {checked}"


# ══════════════════════════════════════════════════════════════════════════════
# I17 — Character compute → EMA continuity
# The character-sheet-compute Lambda runs daily and writes a single record per
# day. Catches "compute Lambda silently failed; level stays frozen for days".
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.integration
def test_i17_character_sheet_recent_record():
    """I17: a character_sheet record exists in the last 3 days with level ≥ 1.

    Compute writes the PRIOR day's sheet daily at ~16:30 UTC, so the freshest record is
    routinely 1-2 days old (offset 2 before the run lands, offset 1 after). Window is 3
    days to match that cadence rather than flaking every morning before 16:30 UTC.
    """
    from datetime import date, datetime, timedelta

    boto3 = _get_boto3()

    sys.path.insert(0, os.path.join(ROOT, "lambdas"))
    from common.constants import EXPERIMENT_START_DATE

    # #3222: `character_sheet` rows are keyed `DATE#{pacific day}` and genesis is a
    # Pacific day, so both the skip and the offsets below have to be asked in that frame.
    # A UTC `today` spent the 17:00-PT-to-midnight window probing tomorrow-Pacific first.
    from common.pacific_time import pacific_today

    genesis = datetime.strptime(EXPERIMENT_START_DATE, "%Y-%m-%d").date()
    today = date.fromisoformat(pacific_today())
    if today < genesis:
        pytest.skip(f"I17 SKIP: pre-genesis (today={today})")

    ddb = boto3.client("dynamodb", region_name=REGION)
    pk = "USER#matthew#SOURCE#character_sheet"

    for offset in (0, 1, 2):
        date = (today - timedelta(days=offset)).isoformat()
        resp = ddb.get_item(
            TableName=TABLE_NAME,
            Key={"pk": {"S": pk}, "sk": {"S": f"DATE#{date}"}},
        )
        item = resp.get("Item")
        if item:
            level_attr = item.get("character_level") or item.get("level") or {}
            level_raw = level_attr.get("N") if isinstance(level_attr, dict) else None
            assert level_raw is not None, (
                f"I17 FAIL: character record exists for {date} but has no "
                f"character_level/level attribute. Item keys: {sorted(item.keys())}"
            )
            assert float(level_raw) >= 1, f"I17 FAIL: character level is {level_raw} on {date} — expected ≥ 1."
            return

    pytest.fail(
        "I17 FAIL: no character_sheet DATE# record for today or yesterday. "
        "character-sheet-compute may have silently failed; investigate "
        "/aws/lambda/character-sheet-compute logs."
    )


# ══════════════════════════════════════════════════════════════════════════════
# I18 — Daily-brief recent successful invocation
# Catches "daily-brief stopped sending; nobody noticed because the failure is
# silent (no alarm if it raises in error-trapped section)".
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.integration
def test_i18_daily_brief_recently_invoked():
    """I18: daily-brief Lambda has been invoked successfully in the past 48h."""
    from datetime import date, datetime, timedelta, timezone

    boto3 = _get_boto3()

    sys.path.insert(0, os.path.join(ROOT, "lambdas"))
    from common.constants import EXPERIMENT_START_DATE

    # #3222: the genesis comparison is a Pacific-day question (the CloudWatch window
    # below is a real UTC instant range and stays UTC).
    from common.pacific_time import pacific_today

    genesis = datetime.strptime(EXPERIMENT_START_DATE, "%Y-%m-%d").date()
    today = date.fromisoformat(pacific_today())
    if today < genesis:
        pytest.skip(f"I18 SKIP: pre-genesis (today={today})")

    cw = boto3.client("cloudwatch", region_name=REGION)
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=48)

    resp = cw.get_metric_statistics(
        Namespace="AWS/Lambda",
        MetricName="Invocations",
        Dimensions=[{"Name": "FunctionName", "Value": "daily-brief"}],
        StartTime=start,
        EndTime=end,
        Period=3600,
        Statistics=["Sum"],
    )
    total = sum(p["Sum"] for p in resp.get("Datapoints", []))
    assert total >= 1, "I18 FAIL: daily-brief has 0 invocations in the last 48h. " "Check EventBridge rule + Lambda permissions."


# ══════════════════════════════════════════════════════════════════════════════
# I19 — Site-api /api/journey contract
# The homepage hero and Day-N counter are populated by /api/journey. The
# endpoint must keep returning the expected JSON shape — a typo'd field name
# silently breaks the homepage with no Lambda error.
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.integration
def test_i19_site_api_journey_contract():
    """I19: /api/journey returns the expected fields with sensible values."""
    import urllib.request

    sys.path.insert(0, os.path.join(ROOT, "lambdas"))
    from common.constants import EXPERIMENT_START_DATE

    try:
        req = urllib.request.Request(
            "https://averagejoematt.com/api/journey",
            headers={"User-Agent": "integration-test-i19/1.0"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read())
    except Exception as e:
        pytest.skip(f"I19 SKIP: /api/journey unreachable: {e}")

    # Contract: top-level wrapper.
    assert "journey" in body, f"I19 FAIL: /api/journey missing 'journey' wrapper key. " f"Got keys: {sorted(body.keys())}"
    j = body["journey"]
    required = ["started_date", "start_weight_lbs", "current_weight_lbs", "goal_weight_lbs"]
    missing = [k for k in required if k not in j]
    assert not missing, f"I19 FAIL: /api/journey.journey missing fields: {missing}\n" f"Got keys: {sorted(j.keys())}"

    # Cross-check started_date matches our deployed constants.
    assert j["started_date"] == EXPERIMENT_START_DATE, (
        f"I19 FAIL: /api/journey started_date={j['started_date']} but "
        f"deployed constants say {EXPERIMENT_START_DATE}. site-api Lambda is stale."
    )

    # Sanity bounds on weight.
    cw = j["current_weight_lbs"]
    if cw is not None:
        assert 100 < float(cw) < 500, f"I19 FAIL: weight {cw} outside [100, 500]"


# ══════════════════════════════════════════════════════════════════════════════
# I20 — Pre-genesis DDB phase-tag integrity
# Anything written before EXPERIMENT_START_DATE should be phase-tagged "pilot"
# (so read-path phase_filter excludes it). A miss here means the launch-eve
# bug class is back. Catches "DDB read returns a 2026-04 record because someone
# forgot to phase-tag a partition".
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.integration
def test_i20_pre_genesis_records_are_phase_tagged():
    """I20: spot-check that pre-genesis DATE# records carry phase='pilot'."""
    boto3 = _get_boto3()

    sys.path.insert(0, os.path.join(ROOT, "lambdas"))
    from common.constants import EXPERIMENT_START_DATE

    ddb = boto3.client("dynamodb", region_name=REGION)
    # Pick three partitions known to have pre-genesis history.
    sample_partitions = [
        "USER#matthew#SOURCE#whoop",
        "USER#matthew#SOURCE#withings",
        "USER#matthew#SOURCE#macrofactor",
    ]

    untagged_pre_genesis: list[str] = []
    checked = 0
    for pk in sample_partitions:
        resp = ddb.query(
            TableName=TABLE_NAME,
            KeyConditionExpression="pk = :p AND begins_with(sk, :s)",
            ExpressionAttributeValues={
                ":p": {"S": pk},
                ":s": {"S": "DATE#"},
            },
            Limit=20,
            ScanIndexForward=True,  # oldest first
        )
        for item in resp.get("Items", []):
            sk_raw = item["sk"]["S"]
            if not sk_raw.startswith("DATE#"):
                continue
            date_part = sk_raw[5:15]
            if date_part >= EXPERIMENT_START_DATE:
                continue  # post-genesis — skip
            checked += 1
            phase = item.get("phase", {}).get("S") if "phase" in item else None
            if phase != "pilot":
                untagged_pre_genesis.append(f"{pk} {sk_raw} phase={phase!r}")

    if checked == 0:
        pytest.skip("I20 SKIP: no pre-genesis records found in sample (table may " "be empty pre-launch — that's also fine)")

    assert not untagged_pre_genesis, (
        f"I20 FAIL: {len(untagged_pre_genesis)} pre-genesis records lack "
        f"phase='pilot' tag:\n  "
        + "\n  ".join(untagged_pre_genesis[:5])
        + (f"\n  ... ({len(untagged_pre_genesis) - 5} more)" if len(untagged_pre_genesis) > 5 else "")
        + "\n\nFix: rerun deploy/restart_phase_tag.py --apply"
    )


# ══════════════════════════════════════════════════════════════════════════════
# I21 — DDB profile matches deployed constants.py
# constants.py is the source of truth for EXPERIMENT_START_DATE +
# EXPERIMENT_BASELINE_WEIGHT_LBS. The DDB PROFILE#v1 record is what site-api
# reads. If they diverge, the site shows stale data with no Lambda error.
# Catches the "site_api warm cache held stale weight" class of bug.
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.integration
def test_i21_ddb_profile_matches_constants():
    """I21: USER#matthew PROFILE#v1 fields must match lambdas/constants.py."""
    boto3 = _get_boto3()

    sys.path.insert(0, os.path.join(ROOT, "lambdas"))
    from common.constants import EXPERIMENT_BASELINE_WEIGHT_LBS, EXPERIMENT_START_DATE

    ddb = boto3.client("dynamodb", region_name=REGION)
    resp = ddb.get_item(
        TableName=TABLE_NAME,
        Key={"pk": {"S": "USER#matthew"}, "sk": {"S": "PROFILE#v1"}},
    )
    item = resp.get("Item")
    assert item, "I21 FAIL: USER#matthew PROFILE#v1 record missing from DDB"

    ddb_start = item.get("journey_start_date", {}).get("S")
    ddb_weight_raw = item.get("journey_start_weight_lbs", {}).get("N")
    ddb_weight = float(ddb_weight_raw) if ddb_weight_raw else None

    assert ddb_start == EXPERIMENT_START_DATE, (
        f"I21 FAIL: DDB profile journey_start_date={ddb_start!r} but constants.py "
        f"says {EXPERIMENT_START_DATE!r}. Run deploy/restart_pipeline.py to reconcile."
    )

    # Allow 0.5lb tolerance for Decimal/float rounding noise.
    if ddb_weight is not None:
        assert abs(ddb_weight - EXPERIMENT_BASELINE_WEIGHT_LBS) < 0.5, (
            f"I21 FAIL: DDB profile journey_start_weight_lbs={ddb_weight} vs "
            f"constants.py EXPERIMENT_BASELINE_WEIGHT_LBS={EXPERIMENT_BASELINE_WEIGHT_LBS}. "
            f"Run deploy/restart_pipeline.py to reconcile."
        )


# ══════════════════════════════════════════════════════════════════════════════
# I22 — Live site /version.json SHA is an ancestor of origin/main (#369)
# Guards against main and live silently diverging after a squash-merge.
# A SHA on main (or an ancestor of main) is benign — main is just ahead of
# the deployed site. A SHA NOT in main's history is a real divergence.
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.integration
def test_i22_site_version_sha_on_main():
    """I22: Live site /version.json build SHA must be an ancestor of origin/main."""
    import subprocess
    import urllib.request

    try:
        with urllib.request.urlopen("https://averagejoematt.com/version.json", timeout=10) as r:
            version_data = json.loads(r.read())
    except Exception as e:
        pytest.skip(f"I22 SKIP: Could not fetch /version.json ({e}) — network may be unavailable in this environment")

    live_sha = version_data.get("build", "").strip()
    if not live_sha:
        pytest.fail("I22 FAIL: /version.json has no 'build' field — sync_site_to_s3.sh may not have been run")

    # Fetch origin/main to get the latest
    try:
        subprocess.run(["git", "fetch", "origin", "main", "--quiet"], check=True, capture_output=True, cwd=ROOT)
    except Exception:
        pass  # non-fatal; use cached refs

    # Check if live_sha is a valid commit in the git history
    result = subprocess.run(
        ["git", "merge-base", "--is-ancestor", live_sha, "origin/main"],
        cwd=ROOT,
        capture_output=True,
    )
    if result.returncode == 128:
        # SHA not found at all — not even in history
        pytest.fail(
            f"I22 FAIL: Live site SHA {live_sha!r} is not in git history. "
            "This could mean the site was deployed from a branch that was never merged, "
            "or from a different repo clone. Deploy from origin/main to fix."
        )
    elif result.returncode != 0:
        # returncode 1 means SHA exists but is NOT an ancestor (diverged forward — unusual)
        pytest.fail(
            f"I22 FAIL: Live site SHA {live_sha!r} exists in git but is not an ancestor "
            "of origin/main — site may have diverged from the main branch. "
            "Run 'bash deploy/sync_site_to_s3.sh' from origin/main checkout to fix."
        )
    # returncode 0 = SHA is an ancestor (or equal) — benign


# ══════════════════════════════════════════════════════════════════════════════
# I23 — the alert-digest consumer + its queue are themselves watched (#1229)
# Root cause: life-platform-alert-digest is the single consumer through which the
# MAJORITY of alarms (52 of 67) become visible, and it was completely unwatched —
# no Errors alarm on the function, no age alarm on life-platform-alerts-digest-queue.
# If it fails, alarm notifications pile up in the 25h-retention queue silently
# (>1 day of failure permanently loses notifications). Both alarms MUST route to the
# URGENT topic (to_digest falsy) — the digest path cannot announce its own death.
#
# This is a STATIC-ANALYSIS assertion (no AWS creds, no CDK synth): it AST-parses
# monitoring_stack.py the same way test_budget_tier_alarms.py does, so it runs
# (rather than skips) wherever this file is collected. It pins the two new alarms
# against the digest consumer/queue exactly the way the ingestion DLQ alarm is
# pinned (asserted below as the control), which is the pattern #1229 extends.
# ══════════════════════════════════════════════════════════════════════════════

_MONITORING_STACK = os.path.join(ROOT, "cdk", "stacks", "monitoring_stack.py")

# Positional parameter order of the in-stack `_alarm(...)` helper.
_ALARM_PARAMS = [
    "alarm_id",
    "alarm_name",
    "namespace",
    "metric_name",
    "period_sec",
    "statistic",
    "threshold",
    "operator",
    "dims",
    "ext_stat",
    "to_digest",
]


def _alarm_literal(node):
    """Best-effort constant extraction; returns the identifier name for Name/Attribute."""
    import ast

    try:
        return ast.literal_eval(node)
    except Exception:
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return node.attr
        return None


def _monitoring_alarm_calls():
    """All `_alarm(...)` calls in monitoring_stack.py as {param: value} dicts."""
    import ast

    with open(_MONITORING_STACK) as f:
        tree = ast.parse(f.read())
    calls = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_alarm":
            kw = {a: None for a in _ALARM_PARAMS}
            for i, arg in enumerate(node.args):
                if i < len(_ALARM_PARAMS):
                    kw[_ALARM_PARAMS[i]] = _alarm_literal(arg)
            for k in node.keywords:
                if k.arg in kw:
                    kw[k.arg] = _alarm_literal(k.value)
            calls.append(kw)
    return calls


def _alarm_watching(*, metric_name, dim_key, dim_value):
    """Return the first _alarm call whose metric + dims match, or None."""
    for c in _monitoring_alarm_calls():
        dims = c.get("dims") or {}
        if c.get("metric_name") == metric_name and isinstance(dims, dict) and dims.get(dim_key) == dim_value:
            return c
    return None


def test_i23_alert_digest_consumer_and_queue_are_watched():
    """I23: the alert-digest lambda (Errors) and its queue (age) each have a live,
    URGENT-routed alarm (#1229). Static AST assertion — no AWS creds required."""
    # Control: the ingestion DLQ alarm this pattern extends must still be pinned.
    dlq = _alarm_watching(
        metric_name="ApproximateNumberOfMessagesVisible",
        dim_key="QueueName",
        dim_value="life-platform-ingestion-dlq",
    )
    assert dlq is not None, "I23 FAIL: the control ingestion-dlq depth alarm went missing from monitoring_stack.py"

    # 1) alert-digest Lambda Errors >= 1/day → URGENT.
    fn_alarm = _alarm_watching(
        metric_name="Errors",
        dim_key="FunctionName",
        dim_value="life-platform-alert-digest",
    )
    assert fn_alarm is not None, (
        "I23 FAIL: no Errors alarm watches the life-platform-alert-digest consumer. "
        "The lambda that drains 52/67 alarms to email is unwatched — add it to monitoring_stack.py (#1229)."
    )
    assert fn_alarm["to_digest"] in (None, False), (
        "I23 FAIL: the alert-digest Errors alarm routes to the DIGEST topic — but the digest path "
        "cannot announce its own death. It must route URGENT (the default `topic`)."
    )

    # 2) digest queue ApproximateAgeOfOldestMessage → URGENT.
    q_alarm = _alarm_watching(
        metric_name="ApproximateAgeOfOldestMessage",
        dim_key="QueueName",
        dim_value="life-platform-alerts-digest-queue",
    )
    assert q_alarm is not None, (
        "I23 FAIL: no age alarm watches life-platform-alerts-digest-queue. If the daily drain fails, "
        "notifications rot in the 25h-retention queue silently — add the age alarm to monitoring_stack.py (#1229)."
    )
    assert q_alarm["to_digest"] in (None, False), "I23 FAIL: the digest-queue age alarm routes to the DIGEST topic — it must route URGENT."
    # The age threshold is in SECONDS and must clear the ~24h healthy once-daily drain
    # ceiling, so a fire means a full missed cycle (not normal batching).
    assert isinstance(q_alarm["threshold"], (int, float)) and q_alarm["threshold"] >= 24 * 3600, (
        f"I23 FAIL: digest-queue age threshold {q_alarm['threshold']!r}s is <= the normal 24h "
        "once-daily-drain ceiling — it would false-fire on healthy operation."
    )


# ══════════════════════════════════════════════════════════════════════════════
# I24 — EventBridge rule parity: every ENABLED rule targeting a life-platform
# Lambda must be CDK-governed (#1257 regression guard)
# Root cause of: #1257 — two hand-created rules (pipeline-health-check-daily,
# subscriber-onboarding-daily, created by the legacy pre-CDK setup scripts
# deploy/setup_pipeline_health_check.sh / deploy/setup_subscriber_onboarding.sh,
# now tombstoned) double-scheduled lambdas CDK ALREADY scheduled — invisible to
# `cdk diff` (CDK never owned them) and only caught by a manual /fullreview
# live-vs-code audit. This closes the gap permanently: this test doesn't just
# assert the two known offenders are gone (they are, verified this session),
# it catches ANY future hand-created/console-clicked rule targeting one of our
# Lambdas.
# ══════════════════════════════════════════════════════════════════════════════

# Functions legitimately schedule-governed OUTSIDE cdk/stacks/*.py's
# create_platform_lambda / events.Rule declarations. Empty today — every
# EventBridge → Lambda schedule in this platform is CDK-owned (either the
# schedule= shortcut or the documented "manual events.Rule escape hatch"
# pattern in operational_stack.py). Add an entry here — with the issue/ADR
# that authorizes the exception — rather than weakening the assertion below.
EVENTBRIDGE_RULE_EXEMPTIONS: set[str] = set()


def _cdk_scheduled_lambda_names(stacks_dir=None):
    """Statically discover every Lambda function_name that CDK associates with
    an EventBridge schedule, by parsing cdk/stacks/*.py.

    This is the pre-synth source of truth — the same precedent as
    deploy/sync_doc_metadata.py's AST-based lambda/alarm counters: parsing the
    stack declarations directly is dependency-free and fast (no `npx cdk
    synth`, no Node toolchain, no live AWS lookup needed to build the CDK side
    of the comparison), and the declarations ARE what `cdk synth` renders into
    AWS::Events::Rule resources — walking them is equivalent for this purpose.

    Two patterns are recognized (both are load-bearing per operational_stack.py's
    own comments — do not collapse to just one):
      1. create_platform_lambda(..., function_name="x", schedule=<anything>) —
         the schedule= shortcut auto-creates + attaches the Rule. The schedule
         value itself may be a plain string, an f-string, or a variable (e.g.
         ingestion_stack.py's whoop ingestion uses schedule=f"cron(0 {INGEST_HOURLY} ...)"))
         — only presence (not the literal cron) matters here.
      2. A manual `events.Rule(...)` + `<rule>.add_target(targets.LambdaFunction(<var>))`
         where <var> was assigned by a create_platform_lambda(...) call earlier
         in the SAME file — the "manual events.Rule escape hatch" documented at
         operational_stack.py (used for ships-disabled and secondary/staggered
         schedules on top of a Lambda's primary one).
    """
    import ast as _ast

    stacks_dir = stacks_dir or os.path.join(ROOT, "cdk", "stacks")
    scheduled = set()
    # #4284: the factory takes no schedule= any more — it attaches the function's row from
    # config/schedules.json (key == function name), so a factory row IS pattern 1.
    import schedule_rows as _schedule_rows

    _factory_rows = {k for k in _schedule_rows.rows() if "#" not in k}

    def _is_create_platform_lambda_call(node):
        return isinstance(node, _ast.Call) and (
            (isinstance(node.func, _ast.Name) and node.func.id == "create_platform_lambda")
            or (isinstance(node.func, _ast.Attribute) and node.func.attr == "create_platform_lambda")
        )

    def _has_non_none_kwarg(call, name):
        for kw in call.keywords:
            if kw.arg == name:
                return not (isinstance(kw.value, _ast.Constant) and kw.value.value is None)
        return False

    for fname in sorted(os.listdir(stacks_dir)):
        if not fname.endswith(".py"):
            continue
        path = os.path.join(stacks_dir, fname)
        with open(path) as f:
            try:
                tree = _ast.parse(f.read(), filename=path)
            except SyntaxError:
                continue

        # Module-level string constants (e.g. mcp_stack.py's
        # MCP_FUNCTION_NAME = "life-platform-mcp"), so function_name=SOME_CONST
        # resolves the same as function_name="literal".
        module_consts = {}
        for node in tree.body:
            if (
                isinstance(node, _ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], _ast.Name)
                and isinstance(node.value, _ast.Constant)
                and isinstance(node.value.value, str)
            ):
                module_consts[node.targets[0].id] = node.value.value

        def _resolve_function_name(call):
            for kw in call.keywords:
                if kw.arg != "function_name":
                    continue
                if isinstance(kw.value, _ast.Constant) and isinstance(kw.value.value, str):
                    return kw.value.value
                if isinstance(kw.value, _ast.Name) and kw.value.id in module_consts:
                    return module_consts[kw.value.id]
            return None

        var_to_function_name = {}  # per-file scope

        # Pass 1: every create_platform_lambda call — record var->function_name
        # (for pattern 2), and if schedule= is also present, it's DIRECTLY
        # scheduled (pattern 1).
        for node in _ast.walk(tree):
            if isinstance(node, _ast.Assign) and _is_create_platform_lambda_call(node.value):
                fn_name = _resolve_function_name(node.value)
                if not fn_name:
                    continue
                if _has_non_none_kwarg(node.value, "schedule") or fn_name in _factory_rows:
                    scheduled.add(fn_name)
                for target in node.targets:
                    if isinstance(target, _ast.Name):
                        var_to_function_name[target.id] = fn_name
            elif _is_create_platform_lambda_call(node):
                # Not assigned to a simple Name (e.g. passed straight into
                # another expression) — schedule= still counts directly.
                fn_name = _resolve_function_name(node)
                if fn_name and (_has_non_none_kwarg(node, "schedule") or fn_name in _factory_rows):
                    scheduled.add(fn_name)

        # Pass 2: manual add_target(targets.LambdaFunction(<var>)) calls.
        for node in _ast.walk(tree):
            if isinstance(node, _ast.Call) and isinstance(node.func, _ast.Attribute) and node.func.attr == "add_target":
                for arg in node.args:
                    if (
                        isinstance(arg, _ast.Call)
                        and isinstance(arg.func, _ast.Attribute)
                        and arg.func.attr == "LambdaFunction"
                        and arg.args
                        and isinstance(arg.args[0], _ast.Name)
                    ):
                        var_name = arg.args[0].id
                        if var_name in var_to_function_name:
                            scheduled.add(var_to_function_name[var_name])
            # #4284 (ADR-165): a schedule built beside the factory is
            # `add_table_schedule(self, "<Id>", target=<var>, schedule=table_schedule("<key>"))`.
            if isinstance(node, _ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "add_table_schedule":
                for kw in node.keywords:
                    if kw.arg == "target" and isinstance(kw.value, _ast.Name) and kw.value.id in var_to_function_name:
                        scheduled.add(var_to_function_name[kw.value.id])

    return scheduled


@pytest.mark.integration
def test_i24_eventbridge_rule_lambda_targets_are_cdk_managed():
    """I24: every ENABLED EventBridge rule targeting a life-platform Lambda must
    be governed by CDK (#1257).

    #1257: two hand-created rules (pipeline-health-check-daily,
    subscriber-onboarding-daily) double-scheduled lambdas CDK already
    scheduled — invisible to `cdk diff` because CDK never owned them, caught
    only by /fullreview's live-vs-code audit (both rules are gone as of this
    session's AWS cleanup). This test is the standing guard: any FUTURE
    hand-created (or console-clicked) rule targeting one of our Lambdas is
    caught the next time this runs, instead of waiting for the next manual audit.

    Fix: cdk-import the rule (give CDK ownership), delete it if it's a
    duplicate of a CDK-managed schedule, or — if it's a deliberate, documented
    exception — add the target function name to EVENTBRIDGE_RULE_EXEMPTIONS
    with a comment citing the issue/ADR that authorizes it.
    """
    boto3 = _get_boto3()
    eb = boto3.client("events", region_name=REGION)
    lc = boto3.client("lambda", region_name=REGION)

    known_functions = set()
    try:
        paginator = lc.get_paginator("list_functions")
        for page in paginator.paginate():
            for fn in page.get("Functions", []):
                known_functions.add(fn["FunctionName"])
    except Exception as e:
        pytest.skip(f"I24 SKIP: could not list Lambda functions: {e}")

    cdk_scheduled = _cdk_scheduled_lambda_names()

    offenders = []
    try:
        rule_paginator = eb.get_paginator("list_rules")
        for page in rule_paginator.paginate():
            for rule in page.get("Rules", []):
                if rule.get("State") != "ENABLED":
                    continue
                rule_name = rule["Name"]
                try:
                    targets_resp = eb.list_targets_by_rule(Rule=rule_name)
                except Exception:
                    continue
                for target in targets_resp.get("Targets", []):
                    arn = target.get("Arn", "")
                    if ":function:" not in arn:
                        continue
                    fn_name = arn.rsplit(":function:", 1)[-1].split(":")[0]
                    if fn_name not in known_functions:
                        continue  # not one of ours (or a cross-account/region target)
                    if fn_name in cdk_scheduled or fn_name in EVENTBRIDGE_RULE_EXEMPTIONS:
                        continue
                    offenders.append(f"{rule_name} (ENABLED) → {fn_name}: not CDK-scheduled and not exempted")
    except Exception as e:
        pytest.skip(f"I24 SKIP: could not list EventBridge rules: {e}")

    assert not offenders, (
        f"I24 FAIL: {len(offenders)} ENABLED EventBridge rule(s) target a life-platform Lambda "
        f"outside CDK's ownership (the #1257 class):\n" + "\n".join(f"  ❌ {o}" for o in offenders) + "\n\n"
        "Fix: cdk-import the rule, delete it if it duplicates a CDK-managed schedule, "
        "or add the function name to EVENTBRIDGE_RULE_EXEMPTIONS in tests/test_integration_aws.py "
        "with a comment citing the issue/ADR that authorizes the exception."
    )


# ══════════════════════════════════════════════════════════════════════════════
# Standalone runner
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import subprocess

    result = subprocess.run(
        ["python3", "-m", "pytest", __file__, "-v", "--tb=short", "-m", "integration"],
        cwd=ROOT,
    )
    sys.exit(result.returncode)


# ══════════════════════════════════════════════════════════════════════════════
# #2651 — the ingest-liveness gate must stay registry-derived
# ══════════════════════════════════════════════════════════════════════════════


def test_i16_derives_its_windows_from_the_registry_not_from_literals():
    """I16 must never re-acquire a hand-typed source list or staleness window.

    CLAUDE.md forbids hand-stating a source's cadence (#2003) because those
    literals rot: the previous I16 hardcoded five sources and a flat 2-day window,
    and by 2026-08-14 it failed on `withings` (~77h against its OWN declared 168h)
    and `todoist` (~53h against 72h) — both fresh by their own contract.

    Deliberately scoped to THIS function rather than all of `tests/`. A repo-wide
    scan was measured first: hand-listing >=3 registry keys hits 38 sites and a
    staleness-vocabulary scan hits 39, and nearly all are legitimate — fixtures,
    or comments citing a registry value to explain a threshold. A gate that fires
    on those is noise, and noise is what #2649 was about. So this asserts the one
    contract that actually rotted.
    """
    import ast
    import inspect

    src = inspect.getsource(test_i16_recent_ingest_records_exist)
    tree = ast.parse(textwrap.dedent(src))

    sys.path.insert(0, os.path.join(ROOT, "lambdas"))
    from ingestion.source_registry import SOURCE_REGISTRY

    keys = set(SOURCE_REGISTRY)
    for node in ast.walk(tree):
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            named = [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str) and e.value in keys]
            assert not named, f"I16 hand-lists source key(s) {named} — derive them from source_registry instead (#2003/#2651)"

    assert "source_registry" in src, "I16 no longer reads the registry — its windows are hand-typed again (#2651)"
    assert (
        "stale_hours_overrides" in src and "behavioral_source_keys" in src
    ), "I16 must derive BOTH the per-source threshold and the behavioral exclusion from the registry (#2651)"
