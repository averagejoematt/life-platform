#!/usr/bin/env python3
"""scripts/hae_distance_minute_repair_4968.py — recompute ``distance_walk_run_miles`` on the Apple Health day rows
since the 2026-10-25 automation reconfiguration, one reading per UTC minute (#4968, owner-approved build 2026-12-08).

WHY. From 2026-10-25 two Health Auto Export automations both deliver Walking + Running Distance, each stamping a
minute at its own run-second (``16:00:17`` and ``16:00:19`` for one minute). The additive archive dedups on the raw
stamp, so the day summed the same minute twice. ``health_auto_export_additive.day_value`` now counts ONE quantity per
UTC minute for the fields in ``MINUTE_COLLAPSE_FIELDS``; the live writer applies it to every day a delivery touches.
This script brings the rows written before the fix into line, from the archive that is already in S3.

WHAT IT READS (default, read-only — no write of any kind):
  * the day rows ``DATE#<since>`` .. ``DATE#<until>`` (one DynamoDB QUERY, the field and the marker only);
  * each day's archive object ``raw_date_key("apple_health", day, sub="additive_distance_walk_run_miles")`` (S3
    GetObject), recomputed through the FIXED ``additive.day_value`` — imported, never re-implemented here.

WHAT IT PRINTS. A summary only — days, rows that would change, median / min / max change in PERCENT — never a
day's value. The per-row old -> new table is written to ``--out`` (refused inside the repo: this repo is public).

WRITE MODE — THE OWNER'S / DRIVER'S LINE ONLY, AFTER THE FIX IS DEPLOYED. ``--apply``:
  1. re-reads every row it will change (consistent read) and stops with no write if one no longer holds the value
     the plan read;
  2. backs those rows up BEFORE any write — the full pre-image, locally in ``--out`` (+ ``.sha256``) and to
     ``s3://<bucket>/backups/hae-distance-4968/<run stamp>/export.json`` (conditional put, ``IfNoneMatch='*'``,
     read back and hashed); a backup that cannot be written or verified stops the run with no write;
  3. per row: ``update_item`` SET of the one field plus the correction marker ``distance_minute_collapse_4968``
     (``{corrected_at, previous, rule}``), conditioned on ``attribute_exists(sk) AND <field> = <the old value>`` — a
     row the live writer moved since is refused and left as it is, never overwritten;
  4. re-reads every written row and verifies the field and the marker.
Raw S3 and the archive objects are never written (capture-all). A second run finds nothing to change.

RUN:  python3 scripts/hae_distance_minute_repair_4968.py --out <dir outside the repo>            # dry run
      python3 scripts/hae_distance_minute_repair_4968.py --out <dir outside the repo> --apply    # OWNER / DRIVER ONLY
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.environ.setdefault("AWS_MAX_ATTEMPTS", "1")
os.environ.setdefault("DYNAMODB_TABLE", "life-platform")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

import backfill_public_variant_backup as bk  # noqa: E402 — S3Backups / BackupExists / BackupError
from common.pacific_time import shift_day_key  # noqa: E402
from ingestion import health_auto_export_additive as additive  # noqa: E402
from ingestion.source_registry import raw_date_key  # noqa: E402

SOURCE = "apple_health"
FIELD = "distance_walk_run_miles"
MARKER = "distance_minute_collapse_4968"
RULE = "one reading per UTC minute (#4968)"
DEFAULT_SINCE = "2026-10-25"  # the HAE automation reconfiguration: the first day two automations delivered distance
BACKUP_PREFIX = "backups/hae-distance-4968"
TOLERANCE = 0.005  # the writer stores 2 dp

assert FIELD in additive.MINUTE_COLLAPSE_FIELDS, "the repair recomputes only a field the writer collapses per minute"


class Refused(RuntimeError):
    """A precondition failed: nothing (further) is written."""


def iter_days(since: str, until: str):
    d = since
    while d <= until:
        yield d
        d = shift_day_key(d, 1)


def outside_repo(path: str) -> str:
    """The absolute ``--out`` directory; refused when it resolves inside this checkout (case-insensitive: macOS)."""
    out = os.path.realpath(os.path.abspath(path))
    root = os.path.realpath(ROOT)
    if os.path.normcase(out).lower() == os.path.normcase(root).lower() or os.path.normcase(out).lower().startswith(
        os.path.normcase(root).lower() + os.sep
    ):
        raise Refused(f"--out {out} is inside the repo — per-row values are private; use a directory outside it")
    return out


def read_rows(table, pk: str, since: str, until: str) -> dict:
    """{day: {"stored": Decimal | None, "marked": bool}} for the DATE# day rows in range."""
    from boto3.dynamodb.conditions import Key

    kw = {
        "KeyConditionExpression": Key("pk").eq(pk) & Key("sk").between(f"DATE#{since}", f"DATE#{until}"),
        "ProjectionExpression": "sk, #f, #m",
        "ExpressionAttributeNames": {"#f": FIELD, "#m": MARKER},
    }
    out = {}
    while True:
        resp = table.query(**kw)
        for item in resp.get("Items", []):
            sk = item.get("sk", "")
            if len(sk) == 15:  # DATE#YYYY-MM-DD only — never a sub-row
                out[sk[5:]] = {"stored": item.get(FIELD), "marked": MARKER in item}
        if "LastEvaluatedKey" not in resp:
            return out
        kw["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def read_archive(s3, bucket: str, day: str):
    try:
        return json.loads(s3.get_object(Bucket=bucket, Key=raw_date_key(SOURCE, day, sub=f"additive_{FIELD}"))["Body"].read())
    except s3.exceptions.NoSuchKey:
        return None


def plan(s3, bucket: str, rows: dict, since: str, until: str) -> list:
    """One verdict per UTC day: {day, stored, new, action, change_pct}. ``stored`` is the row's exact stored string."""
    out = []
    for day in iter_days(since, until):
        row = rows.get(day)
        obj = read_archive(s3, bucket, day)
        stored = None if row is None or row["stored"] is None else row["stored"]
        new = None
        if obj and obj.get("readings"):
            new = additive.day_value(FIELD, obj["readings"], obj.get("units") or "")
        if new is None:
            action = "skip:no_archive"
        elif row is None:
            action = "skip:no_row"
        elif stored is None:
            action = "skip:no_stored_value"  # the repair corrects a stored value; it never adds a field
        elif abs(float(stored) - float(new)) <= TOLERANCE:
            action = "unchanged"
        else:
            action = "write"
        change = None
        if stored is not None and new is not None and float(stored) != 0:
            change = round((float(new) - float(stored)) / float(stored) * 100, 1)
        out.append(
            {
                "day": day,
                "stored": None if stored is None else str(stored),
                "new": new,
                "action": action,
                "change_pct": change,
                "marked": bool(row and row["marked"]),
            }
        )
    return out


def summarize(verdicts: list, since: str, until: str, mode: str) -> dict:
    """Counts and percent changes only — never a day's value (this is what may be quoted publicly)."""
    actions: dict = {}
    for v in verdicts:
        actions[v["action"]] = actions.get(v["action"], 0) + 1
    changes = [v["change_pct"] for v in verdicts if v["action"] == "write" and v["change_pct"] is not None]
    return {
        "issue": "#4968",
        "field": FIELD,
        "range": [since, until],
        "mode": mode,
        "days": len(verdicts),
        "rows_with_value": sum(1 for v in verdicts if v["stored"] is not None and v["new"] is not None),
        "rows_to_change": actions.get("write", 0),
        "actions": actions,
        "median_change_pct": round(statistics.median(changes), 1) if changes else None,
        "min_change_pct": min(changes) if changes else None,
        "max_change_pct": max(changes) if changes else None,
    }


def write_rows_file(out_dir: str, stamp: str, verdicts: list, summary: dict) -> str:
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"hae_distance_4968_{summary['mode']}_{stamp}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"summary": summary, "rows": verdicts}, fh, indent=1, default=str)
    return path


# ── apply ──────────────────────────────────────────────────────────────────────────────────────────


def _wire(item: dict) -> dict:
    from boto3.dynamodb.types import TypeSerializer

    ser = TypeSerializer()
    return {k: ser.serialize(v) for k, v in item.items()}


def backup(s3b, out_dir: str, stamp: str, pk: str, pre_images: list) -> dict:
    """The pre-image export, locally (+ .sha256) and to S3 (conditional put, read back to its hash), BEFORE any write.
    Raises bk.BackupError on any failure — the caller then writes nothing."""
    export = {
        "issue": "#4968",
        "field": FIELD,
        "pk": pk,
        "taken_at": stamp,
        "rows": [{"sk": i["sk"], "pre_image": _wire(i)} for i in pre_images],
    }
    body = json.dumps(export, sort_keys=True, indent=1).encode()
    sha = hashlib.sha256(body).hexdigest()
    safe = stamp.replace(":", "")
    local = os.path.join(out_dir, f"hae_distance_4968_backup_{safe}.json")
    try:
        with open(local, "wb") as fh:
            fh.write(body)
        with open(local, "rb") as fh:
            if hashlib.sha256(fh.read()).hexdigest() != sha:
                raise bk.BackupError("the local backup does not read back to its hash — no write made")
        with open(local + ".sha256", "w", encoding="utf-8") as fh:
            fh.write(sha + "\n")
    except OSError as exc:
        raise bk.BackupError(f"the local backup could not be written ({exc}) — no write made") from exc
    key = f"{BACKUP_PREFIX}/{safe}/export.json"
    assert key.startswith("backups/") and "/site/" not in key and "/generated/" not in key
    try:
        s3b.put_new(key, body)
        if hashlib.sha256(s3b.get(key)).hexdigest() != sha:
            raise bk.BackupError("the S3 backup does not read back to its hash — no write made")
        s3b.put_new(key + ".sha256", (sha + "\n").encode())
    except bk.BackupExists as exc:
        raise bk.BackupError(f"a backup already exists at {exc} — refusing to reuse it — no write made") from exc
    except bk.BackupError:
        raise
    except Exception as exc:  # noqa: BLE001 — any put failure aborts before a write
        raise bk.BackupError(f"the S3 backup failed ({exc}) — no write made") from exc
    return {"key": key, "sha256": sha, "local": local}


def update_args(pk: str, v: dict, stamp: str) -> dict:
    """SET the one field + the marker; only while the row exists and still holds the value the plan read."""
    return {
        "Key": {"pk": pk, "sk": f"DATE#{v['day']}"},
        "UpdateExpression": "SET #f = :new, #m = :marker",
        "ConditionExpression": "attribute_exists(sk) AND #f = :old",
        "ExpressionAttributeNames": {"#f": FIELD, "#m": MARKER},
        "ExpressionAttributeValues": {
            ":new": Decimal(str(v["new"])),
            ":old": Decimal(v["stored"]),
            ":marker": {"corrected_at": stamp, "previous": Decimal(v["stored"]), "rule": RULE},
        },
    }


def apply(table, s3b, pk: str, verdicts: list, out_dir: str, stamp: str) -> dict:
    todo = [v for v in verdicts if v["action"] == "write"]
    if not todo:
        return {"written": 0, "refused": [], "verified": 0, "backup": None}
    pre_images = []
    for v in todo:
        item = table.get_item(Key={"pk": pk, "sk": f"DATE#{v['day']}"}, ConsistentRead=True).get("Item")
        if item is None or item.get(FIELD) is None or Decimal(str(item[FIELD])) != Decimal(v["stored"]):
            raise Refused(f"DATE#{v['day']} changed since the plan was read — re-run the dry run; no write made")
        pre_images.append(item)
    record = backup(s3b, out_dir, stamp, pk, pre_images)  # raises -> zero writes
    from botocore.exceptions import ClientError

    written, refused = [], []
    for v in todo:
        try:
            table.update_item(**update_args(pk, v, stamp))
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
            refused.append(v["day"])  # the live writer moved it since the backup: left as it is
            continue
        written.append(v)
    bad = []
    for v in written:
        item = table.get_item(Key={"pk": pk, "sk": f"DATE#{v['day']}"}, ConsistentRead=True).get("Item") or {}
        ok = item.get(FIELD) is not None and abs(float(item[FIELD]) - float(v["new"])) <= TOLERANCE
        if not ok or (item.get(MARKER) or {}).get("corrected_at") != stamp:
            bad.append(v["day"])
    return {"written": len(written), "refused": refused, "verified": len(written) - len(bad), "verify_failed": bad, "backup": record}


def _clients():
    import boto3
    from botocore.config import Config

    cfg = Config(connect_timeout=10, read_timeout=60, retries={"max_attempts": 1})
    region = os.environ["AWS_DEFAULT_REGION"]
    return boto3.client("s3", region_name=region, config=cfg), boto3.resource("dynamodb", region_name=region, config=cfg).Table(
        os.environ["DYNAMODB_TABLE"]
    )


def main(argv: list | None = None, s3=None, table=None, now: datetime | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--since", default=DEFAULT_SINCE, help=f"first UTC DATE# day (default {DEFAULT_SINCE}, the reconfiguration)")
    ap.add_argument("--until", default=None, help="last UTC DATE# day (default: yesterday, UTC)")
    ap.add_argument("--out", required=True, help="directory OUTSIDE the repo for the per-row table (and the backup under --apply)")
    ap.add_argument("--apply", action="store_true", help="OWNER / DRIVER ONLY, after the fix is deployed: back up, then SET the field")
    args = ap.parse_args(argv)
    now = now or datetime.now(timezone.utc)
    stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    since = date.fromisoformat(args.since).isoformat()
    until = (
        date.fromisoformat(args.until).isoformat() if args.until else (now.astimezone(timezone.utc).date() - timedelta(days=1)).isoformat()
    )
    try:
        out_dir = outside_repo(args.out)
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    if s3 is None or table is None:
        s3, table = _clients()
    bucket, pk = os.environ["S3_BUCKET"], f"USER#{os.environ['USER_ID']}#SOURCE#{SOURCE}"
    mode = "apply" if args.apply else "dry-run"
    verdicts = plan(s3, bucket, read_rows(table, pk, since, until), since, until)
    summary = summarize(verdicts, since, until, mode)
    rows_file = write_rows_file(out_dir, stamp.replace(":", ""), verdicts, summary)
    print(f"# {SOURCE} {FIELD} — {since} .. {until} — {mode} — summary only; per-row table: {rows_file}")
    if args.apply:
        try:
            summary["applied"] = apply(table, bk.S3Backups(s3, bucket), pk, verdicts, out_dir, stamp)
        except (Refused, bk.BackupError) as exc:
            print(json.dumps(summary, indent=2))
            print(f"refused: {exc}", file=sys.stderr)
            return 3
    print(json.dumps(summary, indent=2, default=str))
    return 1 if args.apply and (summary["applied"].get("verify_failed") or []) else 0


if __name__ == "__main__":
    sys.exit(main())
