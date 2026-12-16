#!/usr/bin/env python3
"""deploy/repair_garmin_sentinels_6682.py — one-time repair of Garmin values stored as measurements (#6682).

The rule and its evidence live in `lambdas/common/garmin_quality.py`; this script applies the same rule
to the stored rows, so a reader that bypasses the seam (a raw export, a console query) sees it too.
Nothing is deleted, every original value stays on the row, and `--revert` restores the rows exactly.

Per garmin day row (one conditional UpdateItem each):

  hrv_weekly_average outside the plausible range (the vendor code 511):
      REMOVE hrv_weekly_average
      SET    hrv_weekly_average_vendor_raw = <stored>, hrv_weekly_average_omitted_reason = <reason>
  recovery_time_hours (stored in MINUTES — unit evidence in the module docstring):
      SET    recovery_time_minutes = <stored>, recovery_time_hours = <stored / 60, 2 dp>
  garmin_chronic_load equal to the partition's constant (TAG ONLY — the value is left in place,
  because "vendor default" is inference; readers withhold it through the seam):
      SET    garmin_chronic_load_default = true, garmin_load_omitted_reason = <reason>
  every row written:
      SET    garmin_quality_repair = "6682", garmin_quality_repaired_at = <UTC now>

Each write's ConditionExpression re-checks the stored value it read, and that the row was not repaired
before, so a re-run is a no-op and a row that changed since the plan is left alone. Apply is refused
unless the counts match the ones #6682 measured (the partition is retired, ADR-074 amendment #4640, so
they should not move); a different count means re-investigate first.

  python3 deploy/repair_garmin_sentinels_6682.py                    # dry run: the plan + counts
  python3 deploy/repair_garmin_sentinels_6682.py --apply            # owner approval required
  python3 deploy/repair_garmin_sentinels_6682.py --revert           # dry run of the reversal
  python3 deploy/repair_garmin_sentinels_6682.py --revert --apply   # restore every repaired row

The dry run reads only (DynamoDB Query) and prints counts and dates, never a stored value.
"""

import argparse
import os
import sys
from collections import Counter
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))

from common import garmin_quality as gq  # noqa: E402

USER = "matthew"
# Built from the source constant, not a `SOURCE#garmin` literal: this script repairs rows, it produces none, and
# tests/test_site_partition_orphans.py would otherwise count it as the partition's writer (garmin has none, #4640).
PK = f"USER#{USER}#SOURCE#{gq.GARMIN_SOURCE}"
REGION = "us-west-2"
TABLE = "life-platform"

REPAIR_TAG = "6682"
REPAIR_FIELD = "garmin_quality_repair"
REPAIRED_AT_FIELD = "garmin_quality_repaired_at"

#: What #6682 measured on 2026-12-15 (docs/audits/BACKFILL_STRESS_TEST_2026-12-15.md, PR #6680).
EXPECTED = {"hrv": 96, "recovery": 143, "load": 145}
#: The chronic-load constant must cover at least this share of rows carrying the field.
LOAD_CONSTANT_MIN_SHARE = 0.9


def _row_date(sk):
    return sk.split("#")[1]


def load_constant(rows):
    """The partition's constant chronic load, or None when the field is not (near-)constant.

    Derived from the data, never hard-coded: the modal value, accepted only when it covers
    `LOAD_CONSTANT_MIN_SHARE` of the rows carrying the field AND the acute load on those rows varies
    (a flat chronic load beside a moving acute load is the evidence it is not tracked)."""
    vals = [r["garmin_chronic_load"] for r in rows if "garmin_chronic_load" in r]
    if not vals:
        return None
    value, n = Counter(vals).most_common(1)[0]
    if n / len(vals) < LOAD_CONSTANT_MIN_SHARE:
        return None
    acute = {r.get("garmin_acute_load") for r in rows if r.get("garmin_chronic_load") == value and "garmin_acute_load" in r}
    return value if len(acute) > 1 else None


def plan_row(row, constant, now_iso):
    """UpdateItem kwargs for one row, and the set of parts ("hrv"/"recovery"/"load") it covers. (None, set()) if nothing to do."""
    if row.get(REPAIR_FIELD) == REPAIR_TAG:
        return None, set()
    sets, removes, conds, values, parts = [], [], [], {}, set()

    if "hrv_weekly_average" in row and not gq.hrv_weekly_is_measurement(row["hrv_weekly_average"]):
        parts.add("hrv")
        removes.append("hrv_weekly_average")
        sets += [f"{gq.HRV_VENDOR_RAW_FIELD} = :hv", f"{gq.HRV_OMITTED_REASON_FIELD} = :hr"]
        conds += ["hrv_weekly_average = :hv", f"attribute_not_exists({gq.HRV_OMITTED_REASON_FIELD})"]
        values.update({":hv": row["hrv_weekly_average"], ":hr": gq.hrv_omitted_reason(row["hrv_weekly_average"])})

    if "recovery_time_hours" in row and gq.RECOVERY_MINUTES_FIELD not in row:
        parts.add("recovery")
        hours = gq.minutes_to_hours(row["recovery_time_hours"])
        sets.append(f"{gq.RECOVERY_MINUTES_FIELD} = :rm")
        if hours is None or hours > gq.RECOVERY_DEVICE_MAX_HOURS:
            removes.append("recovery_time_hours")  # the seam withholds it too; the minutes stay
        else:
            sets.append("recovery_time_hours = :rh")
            values[":rh"] = hours
        conds += ["recovery_time_hours = :rm", f"attribute_not_exists({gq.RECOVERY_MINUTES_FIELD})"]
        values[":rm"] = row["recovery_time_hours"]

    if constant is not None and row.get("garmin_chronic_load") == constant and gq.LOAD_DEFAULT_FIELD not in row:
        parts.add("load")
        sets += [f"{gq.LOAD_DEFAULT_FIELD} = :t", f"{gq.LOAD_OMITTED_REASON_FIELD} = :lr"]
        conds += ["garmin_chronic_load = :c", f"attribute_not_exists({gq.LOAD_DEFAULT_FIELD})"]
        values.update({":t": True, ":lr": gq.LOAD_REASON, ":c": constant})

    if not parts:
        return None, set()
    sets += [f"{REPAIR_FIELD} = :tag", f"{REPAIRED_AT_FIELD} = :at"]
    conds.append(f"attribute_not_exists({REPAIR_FIELD})")
    values.update({":tag": REPAIR_TAG, ":at": now_iso})
    expr = "SET " + ", ".join(sets) + (" REMOVE " + ", ".join(removes) if removes else "")
    return {
        "Key": {"pk": PK, "sk": row["sk"]},
        "UpdateExpression": expr,
        "ConditionExpression": " AND ".join(conds),
        "ExpressionAttributeValues": values,
    }, parts


def revert_row(row):
    """UpdateItem kwargs that undo `plan_row` on a row this script repaired, or None."""
    if row.get(REPAIR_FIELD) != REPAIR_TAG:
        return None
    sets, removes = [], [REPAIR_FIELD, REPAIRED_AT_FIELD]
    if gq.HRV_VENDOR_RAW_FIELD in row:
        sets.append(f"hrv_weekly_average = {gq.HRV_VENDOR_RAW_FIELD}")
        removes += [gq.HRV_VENDOR_RAW_FIELD, gq.HRV_OMITTED_REASON_FIELD]
    if gq.RECOVERY_MINUTES_FIELD in row:
        sets.append(f"recovery_time_hours = {gq.RECOVERY_MINUTES_FIELD}")
        removes.append(gq.RECOVERY_MINUTES_FIELD)
    if gq.LOAD_DEFAULT_FIELD in row:
        removes += [gq.LOAD_DEFAULT_FIELD, gq.LOAD_OMITTED_REASON_FIELD]
    expr = ("SET " + ", ".join(sets) + " " if sets else "") + "REMOVE " + ", ".join(removes)
    return {
        "Key": {"pk": PK, "sk": row["sk"]},
        "UpdateExpression": expr,
        "ConditionExpression": f"{REPAIR_FIELD} = :tag",
        "ExpressionAttributeValues": {":tag": REPAIR_TAG},
    }


def build_plan(rows, now_iso):
    constant = load_constant(rows)
    requests, counts = [], Counter()
    for r in rows:
        req, parts = plan_row(r, constant, now_iso)
        if req:
            requests.append((r["sk"], req, parts))
            counts.update(parts)
    return constant, requests, counts


def _write_all(table, requests):
    """Issue each conditional UpdateItem; a failed condition (the row changed since the plan) is skipped, not fatal."""
    done = skipped = 0
    for req in requests:
        try:
            table.update_item(**req)
            done += 1
        except Exception as e:  # botocore ClientError; the name check keeps boto3 out of the import graph
            if getattr(e, "response", {}).get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
            skipped += 1
            print(f"  skipped {req['Key']['sk']}: condition failed")
    return done, skipped


def _query_all(table):
    from boto3.dynamodb.conditions import Key

    items, kwargs = [], {"KeyConditionExpression": Key("pk").eq(PK) & Key("sk").begins_with("DATE#")}
    while True:
        r = table.query(**kwargs)
        items += r["Items"]
        if "LastEvaluatedKey" not in r:
            return items
        kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]


def main(argv=None):
    import boto3

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="WRITE (default is a dry run)")
    ap.add_argument("--revert", action="store_true", help="reverse a previous repair")
    args = ap.parse_args(argv)

    table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE)
    rows = _query_all(table)
    already = [r for r in rows if r.get(REPAIR_FIELD) == REPAIR_TAG]
    print(f"garmin: {len(rows)} day rows; {len(already)} already repaired by #{REPAIR_TAG}")

    if args.revert:
        reqs = [q for q in (revert_row(r) for r in already) if q]
        print(f"revert plan: restore {len(reqs)} row(s)")
        if not args.apply:
            print("dry run: nothing written")
            return 0
        done, skipped = _write_all(table, reqs)
        print(f"reverted {done} row(s); {skipped} skipped (changed since the plan)")
        return 0

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    constant, requests, counts = build_plan(rows, now_iso)
    with_field = {f: sum(1 for r in rows if f in r) for f in ("hrv_weekly_average", "recovery_time_hours", "garmin_chronic_load")}
    print(
        f"hrv_weekly_average: {with_field['hrv_weekly_average']} rows carry it; "
        f"{counts['hrv']} outside the plausible range (value {gq.HRV_WEEKLY_SENTINEL}: "
        f"{sum(1 for r in rows if gq.as_number(r.get('hrv_weekly_average')) == gq.HRV_WEEKLY_SENTINEL)}) -> withhold"
    )
    over = sum(1 for r in rows if (gq.as_number(r.get("recovery_time_hours")) or 0) > gq.RECOVERY_DEVICE_MAX_HOURS)
    print(
        f"recovery_time_hours: {with_field['recovery_time_hours']} rows carry it; {counts['recovery']} to restate "
        f"minutes -> hours ({over} exceed {gq.RECOVERY_DEVICE_MAX_HOURS} if read as hours)"
    )
    if constant is None:
        print(f"garmin_chronic_load: {with_field['garmin_chronic_load']} rows carry it; NOT constant -> nothing tagged")
    else:
        print(
            f"garmin_chronic_load: {with_field['garmin_chronic_load']} rows carry it; {counts['load']} hold the partition constant "
            f"-> tag (value kept); {with_field['garmin_chronic_load'] - counts['load']} differ and are left untagged"
        )
    by_month = Counter(_row_date(sk)[:7] for sk, _, _ in requests)
    print("rows to write by month: " + ", ".join(f"{m} {n}" for m, n in sorted(by_month.items())))
    print(f"would write {len(requests)} row(s)")

    found = {k: counts[k] + sum(1 for r in already if k in _parts_of_repaired(r)) for k in EXPECTED}
    if found != EXPECTED:
        print(f"REFUSED: expected {EXPECTED}, found {found}. The partition changed since #6682 measured it — re-investigate.")
        return 2
    if not args.apply:
        print("dry run: nothing written")
        return 0
    done, skipped = _write_all(table, [req for _, req, _ in requests])
    print(f"repaired {done} row(s) at {now_iso}; {skipped} skipped (changed since the plan)")
    return 0


def _parts_of_repaired(row):
    parts = set()
    if gq.HRV_VENDOR_RAW_FIELD in row:
        parts.add("hrv")
    if gq.RECOVERY_MINUTES_FIELD in row:
        parts.add("recovery")
    if gq.LOAD_DEFAULT_FIELD in row:
        parts.add("load")
    return parts


if __name__ == "__main__":
    from lib.prod_write_guard import install_prod_write_guard  # #6116: under a test runner, no real AWS write

    install_prod_write_guard()
    sys.exit(main())
