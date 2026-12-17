#!/usr/bin/env python3
"""deploy/backfill_withings_6679.py — repair the Withings rows the 2026-02-21 bulk import lost.

What #6679 measured on 2026-12-15, against the Withings API over the whole account (1,305 weigh-in days
from 2012-06-04):
  * 3 weigh-in days have no row at all: 2025-12-31, 2026-01-05, 2026-01-20. The one-time import
    (raw/withings/measurements/, written 2026-02-21) has no object for them, and the Lambda's
    7-day gap fill could never reach back that far.
  * 19 rows hold a pulse reading only. Withings stores the scale's pulse and its weight as two
    measure groups with the same timestamp; the import kept one group per day. The Lambda's own
    parser (`withings_lambda._parse_measurements`) merges every group of a day and is not affected.

This script replays those days through the Lambda's own `transform`, so a repaired row is exactly what
the Lambda would have written. It reads the vendor with the STORED access token and stops on a 401: it
never refreshes (a refresh rotates the token the Lambda holds — the #4821 class).

What --apply writes, and nothing else:
  1. the whole vendor response, once, to a NEW object
     raw/matthew/withings/backfill_6679/<from>_<to>.json  (IfNoneMatch: never overwrites; no existing
     raw/* object is touched)
  2. a row that does not exist: created from the Lambda's transform, phase-tagged by
     `ingestion_framework.phase_for_date`, conditional on the row still not existing
  3. a row with no weight: SET of the fields it lacks only, conditional on the row existing. No field
     the row already holds is overwritten.
Rows that already carry a weight are reported (and their weight compared with the vendor's), never written.

Dry run by default: prints the plan per date and the totals. Measured values are never printed.

  python3 deploy/backfill_withings_6679.py                       # dry run over the whole account
  python3 deploy/backfill_withings_6679.py --apply               # owner approval
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")

PK = "USER#matthew#SOURCE#withings"
BUCKET = "matthew-life-platform"
REGION = "us-west-2"
MEAS_URL = "https://wbsapi.withings.net/measure"
ACCOUNT_START = "2012-01-01"
# A row is "missing its weight" when it lacks this field; the repair targets exactly those.
WEIGHT_FIELD = "weight_kg"
# The vendor's weight and the stored one agree when within this many kg (rounding to 4 dp in the parser).
WEIGHT_TOLERANCE_KG = 0.01


def _ts(date_str):
    return int(datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())


def fetch_all(access_token, date_from, date_to, meastypes, post=None):
    """Every measure group in [date_from, date_to], following the vendor's `more`/`offset` paging
    (the Lambda's `_fetch_range` makes one call and does not page; it only ever asks for ~8 days)."""
    post = post or _post
    groups, offset = [], None
    while True:
        params = {
            "action": "getmeas",
            "meastypes": ",".join(str(k) for k in meastypes),
            "category": "1",
            "startdate": _ts(date_from),
            "enddate": _ts(date_to) + 86400,
        }
        if offset is not None:
            params["offset"] = offset
        result = post(access_token, params)
        if result.get("status") == 401:
            sys.exit("vendor returned 401 — stopping; this script never refreshes (it would rotate the Lambda's token)")
        if result.get("status") != 0:
            sys.exit(f"vendor error status {result.get('status')} — stopping")
        body = result["body"]
        groups.extend(body.get("measuregrps", []))
        if not body.get("more"):
            return groups
        offset = body["offset"]


def _post(access_token, params):
    req = urllib.request.Request(
        MEAS_URL,
        data=urllib.parse.urlencode(params).encode(),
        method="POST",
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read())


def bucket_by_date(groups):
    """UTC-date buckets, the same bucketing as `withings_lambda._fetch_range` (the stored DATE# keys
    match it: 1,304 of the vendor's 1,305 days on 2026-12-15, the 1 being a missing row)."""
    by_date = {}
    for grp in groups:
        date_str = datetime.fromtimestamp(grp["date"], tz=timezone.utc).strftime("%Y-%m-%d")
        by_date.setdefault(date_str, {"measuregrps": []})["measuregrps"].append(grp)
    return by_date


def plan(by_date, get_row, transform, last_date):
    """One (date, kind, fields) per vendor day up to `last_date`.

    kind: create (no row) · add-weight (row lacks the weight; `fields` = what it lacks) ·
    ok (row has a matching weight) · weight-differs (row's weight disagrees; reported, never written) ·
    no-weight-from-vendor (the vendor's day carries no weight either; nothing to repair)."""
    out = []
    for date_str in sorted(by_date):
        if date_str > last_date:
            continue
        items = transform(by_date[date_str], date_str)
        if not items:
            continue
        rec = {k: v for k, v in items[0].items() if k not in ("source", "date", "captured_at")}
        row = get_row(date_str)
        if WEIGHT_FIELD not in rec:
            # Height-only / blood-pressure-only vendor days are not weigh-ins; the repair is scoped to weight.
            out.append((date_str, "no-weight-from-vendor", {}))
        elif row is None:
            out.append((date_str, "create", rec))
        elif WEIGHT_FIELD in row:
            if abs(float(row[WEIGHT_FIELD]) - float(rec[WEIGHT_FIELD])) > WEIGHT_TOLERANCE_KG:
                out.append((date_str, "weight-differs", {}))
            else:
                out.append((date_str, "ok", {}))
        else:
            out.append((date_str, "add-weight", {k: v for k, v in rec.items() if k not in row}))
    return out


def _ddb(value):
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, list):
        return [_ddb(v) for v in value]
    if isinstance(value, dict):
        return {k: _ddb(v) for k, v in value.items()}
    return value


def build_create_item(date_str, rec, phase_for_date, schema_version, now_iso):
    item = {
        "pk": PK,
        "sk": f"DATE#{date_str}",
        "source": "withings",
        "date": date_str,
        "schema_version": schema_version,
        "ingested_at": now_iso,
        "captured_at": now_iso,
        "phase": phase_for_date(date_str),
    }
    item.update(rec)
    return _ddb(item)


def main():
    from ingestion import withings_lambda as wl
    from ingestion.ingestion_framework import phase_for_date

    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="date_from", default=ACCOUNT_START)
    # The Lambda owns the last 8 days (7-day gap fill + today); this script stays out of them.
    ap.add_argument("--to", dest="date_to", default=(datetime.now(timezone.utc) - timedelta(days=9)).strftime("%Y-%m-%d"))
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--save-local", help="write the fetched response to this local path (dry-run evidence)")
    args = ap.parse_args()

    import boto3

    secret = json.loads(boto3.client("secretsmanager", region_name=REGION).get_secret_value(SecretId=wl.SECRET_NAME)["SecretString"])
    if not wl._token_fresh(secret, now=time.time()):
        sys.exit("stored access token is near expiry — stopping; run again after the Lambda's next scheduled refresh")

    groups = fetch_all(secret["access_token"], args.date_from, args.date_to, wl.requested_meastypes())
    body = json.dumps({"fetched_at": datetime.now(timezone.utc).isoformat(), "measuregrps": groups}).encode()
    if args.save_local:
        with open(args.save_local, "wb") as fh:
            fh.write(body)

    table = boto3.resource("dynamodb", region_name=REGION).Table("life-platform")

    def get_row(date_str):
        return table.get_item(Key={"pk": PK, "sk": f"DATE#{date_str}"}).get("Item")

    by_date = bucket_by_date(groups)
    rows = plan(by_date, get_row, wl.transform, args.date_to)
    print(f"vendor returned {len(groups)} measure groups over {len(by_date)} days ({args.date_from} → {args.date_to})")
    kinds = Counter(k for _, k, _ in rows)
    for date_str, kind, fields in rows:
        if kind not in ("ok",):
            print(f"  {date_str}  {kind:22s}  {', '.join(sorted(fields)) if fields else ''}")
    print("totals:", dict(sorted(kinds.items())))
    key = f"raw/matthew/withings/backfill_6679/{args.date_from}_{args.date_to}.json"
    print(f"would archive the response once to s3://{BUCKET}/{key} (new object, never overwrites)")
    if not args.apply:
        print("dry run — nothing written")
        return 0

    boto3.client("s3", region_name=REGION).put_object(Bucket=BUCKET, Key=key, Body=body, ContentType="application/json", IfNoneMatch="*")
    print(f"archived {key}")
    now_iso = datetime.now(timezone.utc).isoformat()
    created = updated = 0
    for date_str, kind, fields in rows:
        if kind == "create":
            item = build_create_item(date_str, fields, phase_for_date, wl._config.schema_version, now_iso)
            table.put_item(Item=item, ConditionExpression="attribute_not_exists(pk)")
            created += 1
        elif kind == "add-weight":
            names = {f"#f{i}": k for i, k in enumerate(fields)}
            values = {f":v{i}": _ddb(v) for i, v in enumerate(fields.values())}
            table.update_item(
                Key={"pk": PK, "sk": f"DATE#{date_str}"},
                UpdateExpression="SET " + ", ".join(f"#f{i} = :v{i}" for i in range(len(fields))),
                ConditionExpression=f"attribute_exists(pk) AND attribute_not_exists({WEIGHT_FIELD})",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
            )
            updated += 1
    print(f"created {created} row(s), added weight to {updated} row(s)")
    return 0


if __name__ == "__main__":
    from lib.prod_write_guard import install_prod_write_guard  # #6116: under a test runner, no real AWS write

    install_prod_write_guard()
    sys.exit(main())
