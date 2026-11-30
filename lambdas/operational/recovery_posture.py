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
   ONE EXPORT A MONTH: a run that finds an export already started in the current Pacific month (completed, or under
   a day old) starts nothing and returns `skipped`. `{"force": true}` on the event overrides it.

Retention is the bucket's lifecycle rule on the prefix (deploy/s3_lifecycle.json), not this module.
Restore procedure, coverage and limits: docs/DISASTER_RECOVERY.md "Monthly table export".
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from common.pacific_time import PACIFIC  # #1964: the one Pacific frame

#: How long an export with no completion manifest is still treated as running. Exports of this table take minutes.
IN_PROGRESS_GRACE = timedelta(hours=24)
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


def _export_ids(s3_client, bucket: str) -> list[str]:
    """Every export id under the prefix, oldest first. An export id leads with its start time in epoch
    milliseconds (`01700000000000-1a2b3c4d`), so ids sort chronologically."""
    root = f"{EXPORT_PREFIX}/AWSDynamoDB/"
    listing = s3_client.list_objects_v2(Bucket=bucket, Prefix=root, Delimiter="/")
    return sorted(i for i in (p["Prefix"][len(root) :].strip("/") for p in listing.get("CommonPrefixes") or []) if i)


def _completed(s3_client, bucket: str, export_id: str) -> bool:
    """DynamoDB writes `manifest-summary.json` only when an export completes."""
    key = f"{EXPORT_PREFIX}/AWSDynamoDB/{export_id}/manifest-summary.json"
    summary = s3_client.list_objects_v2(Bucket=bucket, Prefix=key, MaxKeys=1)
    return bool(summary.get("KeyCount") or summary.get("Contents"))


def _started_at(export_id: str) -> datetime | None:
    """When an export started, read from its id; None when the id is not in the expected shape."""
    head = export_id.split("-", 1)[0]
    if not head.isdigit():
        return None
    try:
        return datetime.fromtimestamp(int(head) / 1000, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def existing_export_for_month(s3_client, bucket: str, month: str, now: datetime) -> str | None:
    """The id of an export that already covers Pacific month `month` (YYYY-MM), or None.

    DynamoDB's own idempotency token lasts 8 hours, so it cannot stop a hand-run export being followed by the
    scheduled one, nor two runs in a month. This can: an export that STARTED in `month` counts when it completed,
    or when it is younger than IN_PROGRESS_GRACE and may still be running. A failed export older than that does
    not count, so the month can be re-run. Read from the bucket, like the completion check: no extra permission."""
    for export_id in reversed(_export_ids(s3_client, bucket)):
        started = _started_at(export_id)
        if started is None or started.astimezone(PACIFIC).strftime("%Y-%m") != month:
            continue
        if _completed(s3_client, bucket, export_id) or now - started < IN_PROGRESS_GRACE:
            return export_id
    return None


def _newest_earlier_export(s3_client, bucket: str, started_arn: str) -> tuple[str, bool] | None:
    """(export id, completed?) for the newest export under the prefix other than the one just started, or None.
    Read from the bucket, not from DynamoDB's export list: the question is whether the backup OBJECTS exist."""
    started_id = started_arn.rsplit("/", 1)[-1]
    earlier = [i for i in _export_ids(s3_client, bucket) if i != started_id]
    if not earlier:
        return None
    return earlier[-1], _completed(s3_client, bucket, earlier[-1])


def client_token(month: str, forced_at: datetime | None = None) -> str:
    """The idempotency token: one per Pacific month, so identical calls collapse into one export. A forced run
    (`forced_at`) gets a token of its own, to the second — otherwise a re-run inside the 8-hour window would be
    handed back the failed export it is meant to replace."""
    base = f"life-platform-table-snapshot-{month}"
    return f"{base}-force-{forced_at.strftime('%Y%m%dT%H%M%SZ')}" if forced_at else base


def start_table_snapshot(
    ddb_client, s3_client, *, table_arn: str, bucket: str, kms_key_arn: str, month: str, now: datetime, force: bool = False
) -> dict:
    """Start this month's full export unless one already covers it, then check the newest earlier one.

    `month` is the Pacific month (YYYY-MM). One export per month: a second call in the same month returns
    `{"skipped": True}` without starting anything, unless `force` (a deliberate re-run after a failure)."""
    if not force:
        existing = existing_export_for_month(s3_client, bucket, month, now)
        if existing:
            return {"skipped": True, "reason": f"already exported for {month}", "export_id": existing, "month": month}
    # Two invocations seconds apart (a hand run overlapping the schedule, a Scheduler or Lambda retry) can both pass
    # the bucket check above before either export is visible there. DynamoDB's own idempotency closes that window:
    # the token is the month and every other parameter is constant, so within its 8 hours the second caller is
    # handed the FIRST caller's export. Should DynamoDB instead judge the two requests different, it answers
    # ExportConflictException, which means the same thing here: this month's export has already been requested.
    # A forced run is a deliberate second export, so it carries its own token.
    try:
        resp = ddb_client.export_table_to_point_in_time(
            TableArn=table_arn,
            S3Bucket=bucket,
            S3Prefix=EXPORT_PREFIX,
            S3SseAlgorithm="KMS",
            S3SseKmsKeyId=kms_key_arn,
            ExportFormat=EXPORT_FORMAT,
            ClientToken=client_token(month, now if force else None),
        )["ExportDescription"]
    except Exception as e:  # noqa: BLE001 — only the one named code is handled; everything else re-raises
        if (getattr(e, "response", None) or {}).get("Error", {}).get("Code") != "ExportConflictException":
            raise
        return {"skipped": True, "reason": f"export for {month} already requested (ExportConflictException)", "month": month}
    started = {
        "skipped": False,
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
