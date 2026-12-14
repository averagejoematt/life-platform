#!/usr/bin/env python3
"""deploy/backfill_eightsleep_fuller_6670.py — add the #6670 night-level fields to past rows.

The archived raw objects come from the plain trends call and carry no `sessions[]`, so the
session fields cannot be replayed from S3. This script makes ONE fuller trends request for
the whole range (the vendor served 112 nights in one request on 2026-12-14) with the stored
token — it never logs in (a login rotates the token the Lambda holds) and stops on a 401.

What --apply writes, and nothing else:
  1. the whole fuller response, once, to a NEW object
     raw/matthew/eightsleep/backfill_6670/<from>_<to>.json  (IfNoneMatch: never overwrites;
     no existing raw/* object is touched)
  2. per existing row: SET of the #6670 owner-only fields only (`FIELD_TIERS["eightsleep"]`),
     conditional on the row existing. No existing field is overwritten (a field the row
     already holds is left as it is) and no row is created. The toss fields are not touched
     (the Pod 6 repair is its own script).

Dry run by default: prints what it would write per date and the totals.

  python3 deploy/backfill_eightsleep_fuller_6670.py --from 2026-08-20 --to 2026-12-14
  python3 deploy/backfill_eightsleep_fuller_6670.py --from ... --to ... --apply      # owner approval
"""

import argparse
import json
import os
import sys
import urllib.error
from collections import Counter
from decimal import Decimal

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")

import boto3  # noqa: E402
from ingestion import eightsleep_lambda as es  # noqa: E402
from privacy.field_tiers import FIELD_TIERS  # noqa: E402

PK = "USER#matthew#SOURCE#eightsleep"
BUCKET = "matthew-life-platform"
NEW_FIELDS = frozenset(FIELD_TIERS["eightsleep"])


def fetch(date_from, date_to):
    sec = json.loads(boto3.client("secretsmanager", region_name="us-west-2").get_secret_value(SecretId=es.SECRET_NAME)["SecretString"])
    params = es._trends_params(date_from, date_to, sec.get("timezone", "America/Los_Angeles"))
    try:
        return es.api_get(f"/v1/users/{sec['user_id']}/trends", sec["access_token"], params=params)
    except urllib.error.HTTPError as e:
        sys.exit(f"vendor HTTP {e.code} — stopping; this script never logs in (it would rotate the Lambda's token)")


def plan(table, trends):
    out = []
    for day in trends.get("days") or []:
        date = day.get("day")
        fields = {k: v for k, v in es.parse_fuller_fields(day).items() if k in NEW_FIELDS}
        row = table.get_item(Key={"pk": PK, "sk": f"DATE#{date}"}).get("Item")
        if row is None:
            out.append((date, "no-row", {}))
            continue
        add = {k: v for k, v in fields.items() if k not in row}
        out.append((date, "update" if add else "nothing-new", add))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="date_from", required=True)
    ap.add_argument("--to", dest="date_to", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--save-local", help="write the fetched response to this local path (dry-run evidence)")
    args = ap.parse_args()

    trends = fetch(args.date_from, args.date_to)
    body = json.dumps(trends).encode()
    if args.save_local:
        with open(args.save_local, "wb") as fh:
            fh.write(body)
    table = boto3.resource("dynamodb", region_name="us-west-2").Table("life-platform")
    rows = plan(table, trends)
    days = [d for d, _, _ in rows]
    print(f"vendor returned {len(days)} nights ({days[0] if days else '-'} → {days[-1] if days else '-'}), response {len(body):,} bytes")
    kinds = Counter(k for _, k, _ in rows)
    per_field = Counter(f for _, k, add in rows if k == "update" for f in add)
    for date, kind, add in rows:
        print(f"  {date}  {kind:11s}  {len(add)} field(s)")
    print("totals:", dict(kinds))
    print("field coverage over rows to update:", dict(sorted(per_field.items())))
    key = f"raw/matthew/eightsleep/backfill_6670/{args.date_from}_{args.date_to}.json"
    print(f"would archive the response once to s3://{BUCKET}/{key} (new object, never overwrites)")
    if not args.apply:
        print("dry run — nothing written")
        return 0

    boto3.client("s3", region_name="us-west-2").put_object(
        Bucket=BUCKET, Key=key, Body=body, ContentType="application/json", IfNoneMatch="*"
    )
    print(f"archived {key}")
    n = 0
    for date, kind, add in rows:
        if kind != "update":
            continue
        names = {f"#f{i}": k for i, k in enumerate(add)}
        values = {f":v{i}": (Decimal(str(v)) if isinstance(v, float) else v) for i, v in enumerate(add.values())}
        table.update_item(
            Key={"pk": PK, "sk": f"DATE#{date}"},
            UpdateExpression="SET " + ", ".join(f"#f{i} = :v{i}" for i in range(len(add))),
            ConditionExpression="attribute_exists(pk)",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
        )
        n += 1
    print(f"updated {n} row(s)")
    return 0


if __name__ == "__main__":
    from lib.prod_write_guard import install_prod_write_guard  # #6116: under a test runner, no real AWS write

    install_prod_write_guard()
    sys.exit(main())
