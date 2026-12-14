#!/usr/bin/env python3
"""deploy/repair_eightsleep_unreported_tnt_6670.py — one-time repair of stored false zeros.

The Pod 6 (from wake date 2026-12-13) does not report tosses, and nights ingested before
the #6670 writer fix stored the vendor's `tnt: 0` as `toss_turn_count = 0`. Those rows'
raw archives come from the plain trends call (no session series), so the writer rule
cannot be replayed on them; this script applies its outcome directly:

    REMOVE toss_turn_count
    SET    toss_turn_count_omitted_reason = <the writer's reason>

Scope is fail-closed: only rows on or after the device boundary, only where the stored
value is exactly 0 and no reason is present (a ConditionExpression enforces this at write
time too, so a row re-ingested between plan and apply is left alone). Nothing else on the
row changes. Dry run by default; --apply writes (owner approval required).

  python3 deploy/repair_eightsleep_unreported_tnt_6670.py                 # dry run
  python3 deploy/repair_eightsleep_unreported_tnt_6670.py --apply
"""

import argparse
import sys
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key

BOUNDARY = "2026-12-13"  # first wake date on the Pod 6
PK = "USER#matthew#SOURCE#eightsleep"
REASON = (
    "vendor tnt is 0 with an empty per-session tnt series: the device did not report tosses for this night "
    "(sensor gap, not a measured zero)"
)


def plan(table):
    rows = table.query(KeyConditionExpression=Key("pk").eq(PK) & Key("sk").gte(f"DATE#{BOUNDARY}"))["Items"]
    out = []
    for r in rows:
        if r.get("toss_turn_count") == Decimal(0) and "toss_turn_count_omitted_reason" not in r:
            out.append(r["sk"])
    return rows, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    table = boto3.resource("dynamodb", region_name="us-west-2").Table("life-platform")
    rows, targets = plan(table)
    print(f"rows on/after {BOUNDARY}: {len(rows)}")
    for r in rows:
        mark = "REPAIR" if r["sk"] in targets else "keep  "
        print(
            f"  {mark} {r['sk']}  toss_turn_count={r.get('toss_turn_count')}  reason={'yes' if 'toss_turn_count_omitted_reason' in r else 'no'}"
        )
    print(f"would write {len(targets)} row(s): REMOVE toss_turn_count, SET toss_turn_count_omitted_reason")
    if not args.apply:
        print("dry run — nothing written")
        return 0
    for sk in targets:
        table.update_item(
            Key={"pk": PK, "sk": sk},
            UpdateExpression="REMOVE toss_turn_count SET toss_turn_count_omitted_reason = :r",
            ConditionExpression="toss_turn_count = :zero AND attribute_not_exists(toss_turn_count_omitted_reason)",
            ExpressionAttributeValues={":r": REASON, ":zero": Decimal(0)},
        )
        print(f"  repaired {sk}")
    return 0


if __name__ == "__main__":
    from lib.prod_write_guard import install_prod_write_guard  # #6116: under a test runner, no real AWS write

    install_prod_write_guard()
    sys.exit(main())
