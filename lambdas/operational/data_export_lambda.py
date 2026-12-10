#!/usr/bin/env python3
"""
Life Platform — Data Export & Portability Lambda (#19)

Full DynamoDB table dump to S3 as partitioned JSON files.
One file per source partition for easy consumption.

Schedule: the partitioned JSON dump is ON-DEMAND ONLY, by design (docs/DATA_GOVERNANCE.md §Export).
  The pre-IaC monthly EventBridge rule this line used to cite — ENABLED with zero targets — was
  retired by #3279 (deploy/teardown_orphan_export_rule.py); deploy/sentinel_events.py now reports
  any such rule as drift. The ONE schedule on this function (#6352, config/schedules.json row
  `life-platform-data-export#MonthlyTableSnapshot`) sends {"export_type": "table_snapshot"}, which
  starts a native DynamoDB ExportTableToPointInTime — it never runs the dump below.
Event: {"export_type": "full"} or {} for full export

Also supports:
  {"export_type": "source", "source": "whoop"} — single source export
  {"export_type": "table_snapshot"} — start the monthly whole-table export (operational/recovery_posture.py)
      One a month: a second call in the same Pacific month is skipped unless {"force": true} is also sent.

Output: s3://matthew-life-platform/exports/YYYY-MM-DD/ (dump) · backups/ddb-export/ (table snapshot)

Environment variables:
  TABLE_NAME  — DynamoDB table (default: life-platform)
  S3_BUCKET   — S3 bucket (default: matthew-life-platform)
  USER_ID     — User ID (default: matthew)
"""

import json
import logging
import os
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from common.pacific_time import pacific_today  # #2798: the export is named for the Pacific day it covers
from common.strava_read_seam import strava_read_seam  # #4419: the read seam (opted out here, by name)

from operational import recovery_posture  # #6352: the monthly table snapshot

# OBS-1: Structured logger — JSON output for CloudWatch Logs Insights
try:
    from common.platform_logger import get_logger

    logger = get_logger("data-export")
except ImportError:
    logger = logging.getLogger("data-export")
    logger.setLevel(logging.INFO)

TABLE_NAME = os.environ.get("TABLE_NAME", "life-platform")
S3_BUCKET = os.environ["S3_BUCKET"]
USER_ID = os.environ.get("USER_ID", "matthew")
REGION = os.environ.get("AWS_REGION", "us-west-2")

dynamodb = boto3.resource("dynamodb", region_name=REGION)
table = dynamodb.Table(TABLE_NAME)
s3 = boto3.client("s3", region_name=REGION)

# #498 (X-10): the export census derives from phase_taxonomy.SOURCE_CLASS — the
# one registry that already names every `USER#…#SOURCE#*` partition (with a
# coverage assertion). Everything except SYSTEM_STATE exports: system-state is
# ops plumbing, regenerating caches, and dead partitions. The hand-rolled list
# this replaces had silently omitted 14 partitions (engagement_state, calibration,
# forecast, travel, mood, temptations, …) — exports were quietly incomplete.
from experiment.phase_taxonomy import SOURCE_CLASS, SYSTEM_STATE

# Exported despite not deriving cleanly:
# - platform_memory: category-split in the taxonomy (durable vs coach-state), but
#   the partition is real user data — export all of it.
# - google_calendar: dead (no writer, ADR-030) but the historical rows are data.
_EXPORT_EXTRAS = ["platform_memory", "google_calendar"]

ALL_SOURCES = sorted([k for k, cls in SOURCE_CLASS.items() if cls != SYSTEM_STATE] + _EXPORT_EXTRAS)

# Partitions intentionally EXCLUDED (all SYSTEM_STATE in phase_taxonomy):
# - email_log (sent-mail archive), health_check, dropbox_tracker (ops)
# - journal_analysis (regenerating nightly cache — was exported by the old list)
# - composite_scores (partition removed, ADR-025 — was exported by the old list)
# - hevy_id_map / routine_index (infra caches)


class DecimalEncoder(json.JSONEncoder):
    """Handle Decimal types from DynamoDB."""

    def default(self, obj):
        if isinstance(obj, Decimal):
            if obj % 1 == 0:
                return int(obj)
            return float(obj)
        return super().default(obj)


def query_partition(source):
    """Query all items for a given source partition."""
    pk = f"USER#{USER_ID}#SOURCE#{source}"
    items = []
    kwargs = {"KeyConditionExpression": Key("pk").eq(pk)}

    while True:
        resp = table.query(**kwargs)
        items.extend(resp.get("Items", []))
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]

    # #4419: the export is a verbatim backup — both device copies of a session stay in it.
    return strava_read_seam(source, items, keep_duplicates="data export is a verbatim partition backup")


def export_to_s3(source, items, export_date):
    """Write items to S3 as JSON."""
    if not items:
        return 0

    key = f"exports/{export_date}/{source}.json"
    body = json.dumps(items, cls=DecimalEncoder, indent=2, default=str)

    s3.put_object(
        Bucket=S3_BUCKET,
        Key=key,
        Body=body.encode("utf-8"),
        ContentType="application/json",
        StorageClass="STANDARD_IA",
    )

    return len(items)


def export_profile(export_date):
    """Export user profile separately."""
    pk = f"USER#{USER_ID}"
    sk = "PROFILE#v1"
    try:
        resp = table.get_item(Key={"pk": pk, "sk": sk})
        item = resp.get("Item")
        if item:
            key = f"exports/{export_date}/profile.json"
            body = json.dumps(item, cls=DecimalEncoder, indent=2, default=str)
            s3.put_object(
                Bucket=S3_BUCKET,
                Key=key,
                Body=body.encode("utf-8"),
                ContentType="application/json",
                StorageClass="STANDARD_IA",
            )
            return 1
    except Exception as e:
        logger.warning(f"Profile export failed: {e}")
    return 0


def lambda_handler(event, context):
    try:
        """
        Main handler.

        Event:
          {} or {"export_type": "full"} — full export of all partitions
          {"export_type": "source", "source": "whoop"} — single source
        """
        export_type = event.get("export_type", "full")
        export_date = pacific_today()

        if export_type == recovery_posture.EXPORT_EVENT_TYPE:  # #6352: the monthly whole-table export
            started = recovery_posture.start_table_snapshot(
                dynamodb.meta.client,
                s3,
                table_arn=os.environ["TABLE_ARN"],
                bucket=S3_BUCKET,
                kms_key_arn=os.environ["EXPORT_KMS_KEY_ARN"],
                month=str(export_date)[:7],
                now=datetime.now(timezone.utc),
                force=bool(event.get("force")),
            )
            logger.info(f"Table snapshot {'skipped' if started.get('skipped') else 'started'}: {json.dumps(started)}")
            return {"statusCode": 200, "body": json.dumps(started)}

        # The partitioned JSON dump is retired (#6352, owner ruling 2026-12-10): its role no longer holds the table
        # reads or the exports/* write, so refuse up front instead of failing partition by partition.
        logger.warning(f"Refusing retired export_type={export_type!r}; only {recovery_posture.EXPORT_EVENT_TYPE!r} is served")
        return {
            "statusCode": 410,
            "body": json.dumps({"error": f"export_type {export_type!r} is retired", "supported": recovery_posture.EXPORT_EVENT_TYPE}),
        }

        logger.info(f"Starting {export_type} export for {export_date}")

        results = {}
        total_items = 0
        sources_exported = 0

        if export_type == "source":
            source = event.get("source")
            if not source:
                return {"statusCode": 400, "body": "Missing 'source' parameter"}
            sources_to_export = [source]
        else:
            sources_to_export = ALL_SOURCES

        for source in sources_to_export:
            try:
                items = query_partition(source)
                if items:
                    count = export_to_s3(source, items, export_date)
                    results[source] = count
                    total_items += count
                    sources_exported += 1
                    logger.info(f"  ✓ {source}: {count} items")
                else:
                    logger.info(f"  - {source}: empty")
            except Exception as e:
                results[source] = f"ERROR: {e}"
                logger.error(f"  ✗ {source}: {e}")

        # Export profile
        profile_count = export_profile(export_date)
        if profile_count:
            results["profile"] = profile_count
            total_items += profile_count

        # Write manifest
        manifest = {
            "export_date": export_date,
            "export_type": export_type,
            "total_items": total_items,
            "sources_exported": sources_exported,
            "s3_prefix": f"s3://{S3_BUCKET}/exports/{export_date}/",
            "results": results,
        }
        s3.put_object(
            Bucket=S3_BUCKET,
            Key=f"exports/{export_date}/manifest.json",
            Body=json.dumps(manifest, indent=2).encode("utf-8"),
            ContentType="application/json",
        )

        logger.info(f"Export complete: {total_items} items across {sources_exported} sources")

        return {"statusCode": 200, "body": json.dumps(manifest)}
    except Exception as e:
        logger.error("lambda_handler failed: %s", e, exc_info=True)
        raise
