#!/usr/bin/env python3
"""scripts/hae_steps_pacific_backfill_6432.py — set `steps_pacific_day` on the Apple Health rows since
the steps switch, from the additive steps archive (#6432).

WHY. From the watch's first day `METRIC_TRUTH["steps"]` reads Apple Health's PACIFIC-day total
(`steps_pacific_day`), not the UTC-day `steps` sum. The live writer
(`health_auto_export_additive.apply_archived_sums`) sets that field for every Pacific day a steps
delivery touches; rows written before it carry none, so those days resolve to Whoop until this runs.

WHAT IT DOES (default, read-only). For every Pacific day in [--since, --until]:
  1. reads the two UTC-day steps objects the day straddles (`raw_date_key("apple_health", d,
     sub="additive_steps")` for d and d+1) and sums, through the writer's own
     `pacific_day_total`, every counted reading stamped on that Pacific day;
  2. reads the stored apple_health day rows (one DynamoDB QUERY);
  3. prints one line per day (stored UTC `steps`, stored `steps_pacific_day`, the computed value) and a
     JSON totals block: days, rows that would be written, rows skipped and why.

WRITE MODE — THE OWNER'S / DRIVER'S LINE ONLY. `--apply` SETs `steps_pacific_day` (Decimal) on each
existing row whose stored value differs, under `attribute_exists(sk)` (a row is never created), and
nothing else. A day with no archived reading is left as stored. A second run writes nothing.

RUN:  python3 scripts/hae_steps_pacific_backfill_6432.py                 # dry run, the switch day .. today (Pacific)
      python3 scripts/hae_steps_pacific_backfill_6432.py --apply         # OWNER / DRIVER ONLY
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from decimal import Decimal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
os.environ.setdefault("AWS_MAX_ATTEMPTS", "1")
os.environ.setdefault("DYNAMODB_TABLE", "life-platform")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

from common.pacific_time import pacific_today, shift_day_key  # noqa: E402
from ingestion import health_auto_export_additive as additive  # noqa: E402
from ingestion.source_registry import METRIC_TRUTH  # noqa: E402

SOURCE = "apple_health"
FIELD = additive.PACIFIC_STEPS_FIELD
TOLERANCE = 0.005  # the writer stores 2 dp


def iter_days(since: str, until: str):
    d = since
    while d <= until:
        yield d
        d = shift_day_key(d, 1)


def read_rows(table, pk: str, since: str, until: str) -> dict:
    from boto3.dynamodb.conditions import Key

    out, kw = {}, {
        "KeyConditionExpression": Key("pk").eq(pk) & Key("sk").between(f"DATE#{since}", f"DATE#{until}"),
        "ProjectionExpression": "sk, steps, #p",
        "ExpressionAttributeNames": {"#p": FIELD},
    }
    while True:
        resp = table.query(**kw)
        for item in resp.get("Items", []):
            if len(item.get("sk", "")) == 15:
                out[item["sk"][5:]] = item
        if "LastEvaluatedKey" not in resp:
            return out
        kw["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def plan(s3, bucket: str, rows: dict, since: str, until: str) -> list[dict]:
    """One verdict per Pacific day: {day, stored_steps, stored_pacific, value, action}."""
    out = []
    for day in iter_days(since, until):
        value = additive.pacific_steps(s3, bucket, day)
        row = rows.get(day)
        stored = None if row is None or row.get(FIELD) is None else float(row[FIELD])
        if value is None:
            action = "skip:no_reading"
        elif row is None:
            action = "skip:no_row"
        elif stored is not None and abs(stored - value) <= TOLERANCE:
            action = "unchanged"
        else:
            action = "write"
        out.append(
            {
                "day": day,
                "stored_steps": None if row is None or row.get("steps") is None else float(row["steps"]),
                "stored_pacific": stored,
                "value": value,
                "action": action,
            }
        )
    return out


def apply(table, pk: str, verdicts: list[dict]) -> int:
    n = 0
    for v in verdicts:
        if v["action"] != "write":
            continue
        table.update_item(
            Key={"pk": pk, "sk": f"DATE#{v['day']}"},
            UpdateExpression="SET #f = :v",
            ConditionExpression="attribute_exists(sk)",
            ExpressionAttributeNames={"#f": FIELD},
            ExpressionAttributeValues={":v": Decimal(str(v["value"]))},
        )
        n += 1
    return n


def _clients():
    import boto3
    from botocore.config import Config

    cfg = Config(connect_timeout=10, read_timeout=60, retries={"max_attempts": 1})
    region = os.environ["AWS_DEFAULT_REGION"]
    return boto3.client("s3", region_name=region, config=cfg), boto3.resource("dynamodb", region_name=region, config=cfg).Table(
        os.environ["DYNAMODB_TABLE"]
    )


def main(argv: list | None = None, s3=None, table=None, rows=None, today: str | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--since", default=METRIC_TRUTH["steps"]["effective_from"], help="first Pacific day (default: the steps switch)")
    ap.add_argument("--until", default=None, help="last Pacific day (default: today, Pacific)")
    ap.add_argument("--apply", action="store_true", help=f"OWNER / DRIVER ONLY: SET {FIELD} on the existing rows")
    args = ap.parse_args(argv)
    since = date.fromisoformat(args.since).isoformat()
    until = date.fromisoformat(args.until or today or pacific_today()).isoformat()
    if s3 is None or table is None:
        s3, table = _clients()
    bucket, pk = os.environ["S3_BUCKET"], f"USER#{os.environ['USER_ID']}#SOURCE#{SOURCE}"
    rows = read_rows(table, pk, since, until) if rows is None else rows
    verdicts = plan(s3, bucket, rows, since, until)
    print(f"# {SOURCE} {FIELD} — {since} .. {until} — {'APPLY' if args.apply else 'dry run'} (utc steps | stored pacific -> computed)")
    for v in verdicts:
        print(f"{v['day']}  {v['stored_steps']!s:>10} | {v['stored_pacific']!s:>10} -> {v['value']!s:>10}  {v['action']}")
    actions: dict[str, int] = {}
    for v in verdicts:
        actions[v["action"]] = actions.get(v["action"], 0) + 1
    report = {"range": [since, until], "mode": "apply" if args.apply else "dry-run", "days": len(verdicts), "actions": actions}
    if args.apply:
        report["written"] = apply(table, pk, verdicts)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
