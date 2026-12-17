#!/usr/bin/env python3
"""deploy/tag_apple_health_export_sums_6684.py — tag the Apple Health export day sums that add every HealthKit writer.

Why (#6684; the evidence is in `common/apple_health_export_sums.py` and docs/audits/APPLE_HEALTH_EXPORT_SUMS_6684.md):
the 2026-02-22 bulk import and the 2026-06-20 one-time import summed every `<Record>` of a summed type across all
sources. The original export.xml is gone and the raw objects hold only the day sums, so the days cannot be
re-derived. They are tagged, and the platform's read seam hides the tagged fields from every generic reader.

Selection is by evidence, field by field. A row qualifies only when a raw export object for its date carries the
SAME `ingested_at` as the row (the parser stamped both from one clock read), and a field is listed only when the
row's stored value equals the parser's value in that object. A field the live webhook has since replaced is left out.
The raw objects are found by LISTING the prefixes of the registry's `apple_health` `unmodeled_legacy` facet (both
export copies; the timestamped HAE archive named beside them never matches the `YYYY/MM/DD.json.gz` leaf).

What --apply writes, per selected row, and nothing else:
    SET aggregate_unreliable_fields = <list>, aggregate_unreliable_reason = export_multi_source_sum_6684,
        aggregate_unreliable_at = <now>
conditional on the row still carrying the parser's `ingested_at` and every listed field still holding the value the
plan read. No value is changed or removed. Apply is refused unless the plan's counts are the ones #6684 measured.

    python3 deploy/tag_apple_health_export_sums_6684.py                  # dry run: counts only, no values
    python3 deploy/tag_apple_health_export_sums_6684.py --apply          # owner approval
    python3 deploy/tag_apple_health_export_sums_6684.py --untag --apply  # reverse: REMOVE the three tag attributes
                                                                         # from rows carrying this script's reason
"""

import argparse
import gzip
import json
import os
import re
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))

from common import apple_health_export_sums as aes  # noqa: E402

USER = "matthew"
PK = f"USER#{USER}#SOURCE#{aes.SOURCE}"
REGION = "us-west-2"
TABLE = "life-platform"
BUCKET = "matthew-life-platform"

#: What #6684 measured on 2026-12-16 (read-only): rows the two export imports wrote, and rows with at least one
#: summed field still holding the parser's value.
EXPECTED_EXPORT_ROWS = 3871
EXPECTED_TAG_ROWS = 3746

_DAY_LEAF = re.compile(r"/(\d{4})/(\d{2})/(\d{2})\.json\.gz$")


def export_prefixes():
    """The raw prefixes the registry names for the one-time export generations (a documentary facet: LISTED, never
    used to build a key)."""
    from ingestion.source_registry import raw_layout_for

    facet = raw_layout_for(aes.SOURCE).get("unmodeled_legacy") or {}
    return [p.strip().rstrip("/") + "/" for p in str(facet.get("prefix") or "").split(",") if p.strip()]


def day_of_key(key):
    """`.../YYYY/MM/DD.json.gz` -> `YYYY-MM-DD`; None for any other leaf."""
    m = _DAY_LEAF.search(key)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None


def plan_rows(rows, export_days):
    """[(date, sk, fields, row)] for every row a raw export object vouches for; `fields` may be empty.

    `export_days` maps date -> [parsed raw objects for that date] (both copies)."""
    out = []
    for row in rows:
        sk = str(row.get("sk") or "")
        if not sk.startswith("DATE#"):
            continue
        date = sk[5:15]
        for obj in export_days.get(date) or ():
            if str(obj.get("ingested_at")) == str(row.get("ingested_at")):
                out.append((date, sk, aes.fields_still_from_export(row, obj), row))
                break
    return out


def tag_request(sk, fields, row, now_iso):
    """UpdateItem kwargs that tag one row. Conditional on the row still being the parser's and every listed field
    still holding the value the plan read — so a day a later writer has touched is never tagged."""
    names = {"#ia": "ingested_at", "#tf": aes.FIELDS_ATTR, "#tr": aes.REASON_ATTR, "#ta": aes.AT_ATTR}
    values = {":stamp": row["ingested_at"], ":f": list(fields), ":r": aes.EXPORT_SUM_REASON, ":at": now_iso}
    cond = ["attribute_exists(pk)", "#ia = :stamp"]
    for i, field in enumerate(fields):
        names[f"#v{i}"] = field
        values[f":v{i}"] = row[field]
        cond.append(f"#v{i} = :v{i}")
    return {
        "Key": {"pk": PK, "sk": sk},
        "UpdateExpression": "SET #tf = :f, #tr = :r, #ta = :at",
        "ConditionExpression": " AND ".join(cond),
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": values,
    }


def untag_request(sk):
    """UpdateItem kwargs that reverse `tag_request`: REMOVE the three tag attributes, only where this script set them."""
    return {
        "Key": {"pk": PK, "sk": sk},
        "UpdateExpression": "REMOVE #tf, #tr, #ta",
        "ConditionExpression": "#tr = :r",
        "ExpressionAttributeNames": {"#tf": aes.FIELDS_ATTR, "#tr": aes.REASON_ATTR, "#ta": aes.AT_ATTR},
        "ExpressionAttributeValues": {":r": aes.EXPORT_SUM_REASON},
    }


def split(plan):
    """(to_tag, already, untouched): rows with fields not yet tagged by this script, rows already tagged by it, and
    rows the export wrote that hold no summed field with the parser's value (it recorded none that day — the early
    weight-only days — or a later writer replaced every one)."""
    to_tag, already, untouched = [], [], []
    for item in plan:
        _date, _sk, fields, row = item
        if not fields:
            untouched.append(item)
        elif row.get(aes.REASON_ATTR) == aes.EXPORT_SUM_REASON:
            already.append(item)
        else:
            to_tag.append(item)
    return to_tag, already, untouched


def _query_all(table):
    from boto3.dynamodb.conditions import Key

    items, kwargs = [], {"KeyConditionExpression": Key("pk").eq(PK) & Key("sk").begins_with("DATE#")}
    while True:
        r = table.query(**kwargs)
        items += r["Items"]
        if "LastEvaluatedKey" not in r:
            return items
        kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]


def _list_keys(s3, prefix):
    kwargs = {"Bucket": BUCKET, "Prefix": prefix}
    while True:
        r = s3.list_objects_v2(**kwargs)
        for obj in r.get("Contents", []):
            yield obj["Key"]
        if not r.get("IsTruncated"):
            return
        kwargs["ContinuationToken"] = r["NextContinuationToken"]


def read_export_days(s3, dates, workers=16):
    """date -> [raw export objects] for the wanted dates, from every registry export prefix."""
    keys = defaultdict(list)
    for prefix in export_prefixes():
        for key in _list_keys(s3, prefix):
            day = day_of_key(key)
            if day in dates:
                keys[day].append(key)

    def _get(key):
        body = s3.get_object(Bucket=BUCKET, Key=key)["Body"].read()
        try:
            body = gzip.decompress(body)
        except OSError:
            pass  # stored uncompressed under a .gz name
        return json.loads(body)

    flat = [(day, key) for day, ks in keys.items() for key in ks]
    out = defaultdict(list)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for (day, _key), obj in zip(flat, pool.map(lambda dk: _get(dk[1]), flat)):
            out[day].append(obj)
    return out, len(flat)


def main(argv=None):
    import boto3

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="WRITE (default is a dry run)")
    ap.add_argument("--untag", action="store_true", help="reverse a previous tag run")
    args = ap.parse_args(argv)

    table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE)
    rows = _query_all(table)
    if args.untag:
        targets = [r["sk"] for r in rows if r.get(aes.REASON_ATTR) == aes.EXPORT_SUM_REASON]
        print(f"untag plan: REMOVE {', '.join(aes.TAG_ATTRS)} from {len(targets)} row(s)")
        if not args.apply:
            print("dry run: nothing written")
            return 0
        for sk in targets:
            table.update_item(**untag_request(sk))
        print(f"untagged {len(targets)} row(s)")
        return 0

    stamped = {str(r["sk"])[5:15] for r in rows if r.get("ingested_at") and str(r.get("sk", "")).startswith("DATE#")}
    export_days, n_objects = read_export_days(boto3.client("s3", region_name=REGION), stamped)
    plan = plan_rows(rows, export_days)
    to_tag, already, untouched = split(plan)
    summary = aes.summarise((d, f) for d, _sk, f, _r in to_tag + already)
    first = min((d for d, *_ in plan), default=None)
    last = max((d for d, *_ in plan), default=None)
    print(f"{aes.SOURCE}: {len(rows)} day rows; {n_objects} raw export objects read for {len(stamped)} stamped dates")
    print(f"rows the export imports wrote (ingested_at matches a raw export object): {len(plan)}  [{first} .. {last}]")
    print(f"  to tag: {len(to_tag)}   already tagged: {len(already)}   no summed field from the export: {len(untouched)}")
    print("  tagged rows per field: " + ", ".join(f"{k} {v}" for k, v in summary["per_field"].items()))
    print("  tagged rows per year: " + ", ".join(f"{k} {v}" for k, v in summary["per_year"].items()))
    replaced = defaultdict(int)
    for _d, _sk, fields, row in plan:
        for f in aes.EXPORT_SUM_FIELDS:
            if f in row and f not in fields:
                replaced[f] += 1
    if replaced:
        print("  fields left untagged because a later writer replaced them: " + ", ".join(f"{k} {v}" for k, v in sorted(replaced.items())))

    if (len(plan), len(to_tag) + len(already)) != (EXPECTED_EXPORT_ROWS, EXPECTED_TAG_ROWS):
        print(
            f"REFUSED to apply: expected {EXPECTED_EXPORT_ROWS} export rows / {EXPECTED_TAG_ROWS} to tag, found "
            f"{len(plan)} / {len(to_tag) + len(already)}. The partition changed since #6684 measured it — re-investigate."
        )
        return 2
    if not args.apply:
        print(f"dry run: would tag {len(to_tag)} row(s); nothing written")
        return 0
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for _d, sk, fields, row in to_tag:
        table.update_item(**tag_request(sk, fields, row, now_iso))
    print(f"tagged {len(to_tag)} row(s) at {now_iso}")
    return 0


if __name__ == "__main__":
    from lib.prod_write_guard import install_prod_write_guard  # #6116: under a test runner, no real AWS write

    install_prod_write_guard()
    sys.exit(main())
