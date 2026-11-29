"""operational/recovery_posture.py — the two recoverability legs that ride existing scheduled functions (#6352).

1. ``pitr_enabled`` — DynamoDB point-in-time recovery has no CloudWatch metric, so nothing alarmed when it was
   switched off. The canary asks ``DescribeContinuousBackups`` on its 4-hourly full run and emits
   ``LifePlatform/Canary::CanaryPitrFail`` when the answer is anything but ENABLED — including "could not ask":
   an unanswerable posture question is reported, never assumed healthy. It is a metric only, in no canary lane:
   a rollback cannot re-enable PITR, so it must not gate a deploy.

2. ``start_table_snapshot`` — the monthly ``ExportTableToPointInTime`` of the whole table to
   ``s3://<bucket>/backups/ddb-export/`` (DYNAMODB_JSON, SSE-KMS under a dedicated recovery key), started by
   ``life-platform-data-export`` on its monthly schedule. PITR reaches back 35 days; this is the copy that is older.
   The export itself runs inside DynamoDB after the call returns, so a failed export raises nothing here. The NEXT
   run therefore looks in the bucket for the newest earlier export's completion manifest and raises without one,
   which reaches the function's error alarm.

Retention is the bucket's lifecycle rule on the prefix (deploy/s3_lifecycle.json), not this module.
Restore procedure, coverage and limits: docs/DISASTER_RECOVERY.md "Monthly table export".
"""

from __future__ import annotations

EXPORT_PREFIX = "backups/ddb-export"
EXPORT_FORMAT = "DYNAMODB_JSON"  # the format ImportTable reads back
EXPORT_EVENT_TYPE = "table_snapshot"


def pitr_enabled(ddb_client, table_name: str) -> tuple[bool, str]:
    """(True, detail) only when point-in-time recovery is ENABLED on `table_name`. Never raises."""
    try:
        desc = ddb_client.describe_continuous_backups(TableName=table_name)["ContinuousBackupsDescription"]
        status = (desc.get("PointInTimeRecoveryDescription") or {}).get("PointInTimeRecoveryStatus")
    except Exception as e:  # noqa: BLE001 — "could not ask" is a failed posture check, reported as one
        return False, f"point-in-time recovery status unreadable ({type(e).__name__}: {e})"
    if status != "ENABLED":
        return False, f"point-in-time recovery is {status!r} on {table_name} (expected 'ENABLED')"
    return True, f"point-in-time recovery ENABLED on {table_name}"


def _newest_earlier_export(s3_client, bucket: str, started_arn: str) -> tuple[str, bool] | None:
    """(export id, completed?) for the newest export under the prefix other than the one just started, or None.

    Read from the bucket, not from DynamoDB's export list: the question is whether the backup OBJECTS exist. An export
    id leads with its start time in epoch milliseconds, so ids sort chronologically; DynamoDB writes
    `manifest-summary.json` only when an export completes, so its absence a month later is a failed export."""
    root = f"{EXPORT_PREFIX}/AWSDynamoDB/"
    started_id = started_arn.rsplit("/", 1)[-1]
    listing = s3_client.list_objects_v2(Bucket=bucket, Prefix=root, Delimiter="/")
    ids = sorted(p["Prefix"][len(root) :].strip("/") for p in listing.get("CommonPrefixes") or [])
    earlier = [i for i in ids if i and i != started_id]
    if not earlier:
        return None
    newest = earlier[-1]
    summary = s3_client.list_objects_v2(Bucket=bucket, Prefix=f"{root}{newest}/manifest-summary.json", MaxKeys=1)
    return newest, bool(summary.get("KeyCount") or summary.get("Contents"))


def start_table_snapshot(ddb_client, s3_client, *, table_arn: str, bucket: str, kms_key_arn: str, month: str) -> dict:
    """Start this month's full export, then check the newest earlier one. `month` (YYYY-MM) is the idempotency token:
    a retried invocation inside DynamoDB's idempotency window returns the same export, not a second copy."""
    resp = ddb_client.export_table_to_point_in_time(
        TableArn=table_arn,
        S3Bucket=bucket,
        S3Prefix=EXPORT_PREFIX,
        S3SseAlgorithm="KMS",
        S3SseKmsKeyId=kms_key_arn,
        ExportFormat=EXPORT_FORMAT,
        ClientToken=f"life-platform-table-snapshot-{month}",
    )["ExportDescription"]
    started = {
        "export_arn": resp["ExportArn"],
        "export_status": resp.get("ExportStatus"),
        "s3_prefix": f"s3://{bucket}/{EXPORT_PREFIX}/",
        "month": month,
    }
    previous = _newest_earlier_export(s3_client, bucket, resp["ExportArn"])
    if previous and not previous[1]:
        raise RuntimeError(
            f"TABLE-SNAPSHOT-PREVIOUS-INCOMPLETE: export {previous[0]} has no manifest-summary.json under "
            f"s3://{bucket}/{EXPORT_PREFIX}/AWSDynamoDB/ — it failed or never finished. This run started {resp['ExportArn']}. "
            "Run `aws dynamodb list-exports --table-arn <table arn>` then `describe-export` for FailureCode/FailureMessage."
        )
    started["previous_export"] = previous and {"export_id": previous[0], "completed": previous[1]}
    return started
