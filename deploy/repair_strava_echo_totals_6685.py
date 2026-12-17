#!/usr/bin/env python3
"""deploy/repair_strava_echo_totals_6685.py — recount the strava day totals of days that hold an echoed upload.

Before #6685 the ingest writer summed the day totals over EVERY stored activity, so a session two
devices uploaded (Hevy's push + a WHOOP recording of the same session) was counted twice in
`activity_count`, `total_moving_time_seconds` and the other totals. The writer now sums over the
read seam's deduped set (`common.strava_read_seam.dedup_activities`, the one rule). This script
corrects the rows written before that.

What --apply writes, and nothing else: per affected day, a SET of the day-total fields whose value
changes (the keys `common.strava_read_seam.day_totals` derives, restricted to ones the row already
carries plus `activity_count` / `total_moving_time_seconds`). The `activities` list is never read for
writing and never touched (capture-all, #5696: both copies stay stored). The write is conditional on
the row still holding the `activity_count` and `total_moving_time_seconds` the plan was made from, so
a concurrent ingest rewrite wins and the row is simply skipped.

A day is affected only when the seam actually removes an activity from it; tombstones and rows
whose totals already agree are left alone. Dry run by default.

  python3 deploy/repair_strava_echo_totals_6685.py                 # read-only: counts + per-field tally
  python3 deploy/repair_strava_echo_totals_6685.py --apply         # owner approval required
"""

import argparse
import os
import sys
from collections import Counter
from decimal import Decimal

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))

from common.numeric import decimals_to_float  # noqa: E402
from common.strava_read_seam import DEDUPED_MARKER, dedup_strava_day  # noqa: E402

PK = "USER#matthew#SOURCE#strava"
TABLE = "life-platform"


def _differs(old, new) -> bool:
    if isinstance(new, list):
        return list(old or []) != new
    try:
        return abs(float(old) - float(new)) > 1e-6
    except (TypeError, ValueError):
        return old != new


def plan_row(item: dict) -> dict:
    """{field: new value} for the day totals that change once the row's echoes are counted once ({} if none).

    Pure. The new values come from `dedup_strava_day` — the read seam's own recount — so the stored
    row and what every reader derives cannot disagree."""
    if not isinstance(item, dict) or item.get("tombstone"):
        return {}
    row = decimals_to_float({k: v for k, v in item.items() if k != DEDUPED_MARKER})
    out = dedup_strava_day(row)
    if not out.get("duplicate_activity_count"):
        return {}
    skip = {"activities", DEDUPED_MARKER, "duplicate_activity_count"}
    return {
        k: v
        for k, v in out.items()
        if k not in skip and (k in row or k in ("activity_count", "total_moving_time_seconds")) and _differs(row.get(k), v)
    }


def scan(table):
    kwargs = {"KeyConditionExpression": "pk = :p AND begins_with(sk, :d)", "ExpressionAttributeValues": {":p": PK, ":d": "DATE#"}}
    while True:
        resp = table.query(**kwargs)
        yield from resp.get("Items", [])
        if not resp.get("LastEvaluatedKey"):
            return
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def _dec(v):
    return Decimal(str(v)) if isinstance(v, float) else v


def apply_one(table, item: dict, changes: dict) -> bool:
    """Conditional SET of the changed totals; False when the row moved under us (skipped)."""
    from botocore.exceptions import ClientError

    names = {f"#f{i}": k for i, k in enumerate(changes)}
    values = {f":v{i}": (_dec(v) if not isinstance(v, list) else v) for i, v in enumerate(changes.values())}
    cond = "attribute_exists(pk)"
    for j, key in enumerate(("activity_count", "total_moving_time_seconds")):
        if key in item:
            names[f"#c{j}"] = key
            values[f":c{j}"] = item[key]
            cond += f" AND #c{j} = :c{j}"
    try:
        table.update_item(
            Key={"pk": item["pk"], "sk": item["sk"]},
            UpdateExpression="SET " + ", ".join(f"#f{i} = :v{i}" for i in range(len(changes))),
            ConditionExpression=cond,
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
        )
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    import boto3

    table = boto3.resource("dynamodb", region_name="us-west-2").Table(TABLE)
    rows = days = 0
    per_field = Counter()
    todo = []
    for item in scan(table):
        rows += 1
        changes = plan_row(item)
        if changes:
            days += 1
            per_field.update(changes.keys())
            todo.append((item, changes))
    print(f"scanned {rows} strava day row(s); {days} day(s) would change")
    print("fields that would change (day counts):", dict(sorted(per_field.items())))
    if not args.apply:
        print("dry run — nothing written")
        return 0
    done = skipped = 0
    for item, changes in todo:
        if apply_one(table, item, changes):
            done += 1
        else:
            skipped += 1
    print(f"updated {done} row(s); skipped {skipped} (changed since the plan)")
    return 0


if __name__ == "__main__":
    from lib.prod_write_guard import install_prod_write_guard  # #6116: under a test runner, no real AWS write

    install_prod_write_guard()
    sys.exit(main())
