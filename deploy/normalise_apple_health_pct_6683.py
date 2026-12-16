#!/usr/bin/env python3
"""deploy/normalise_apple_health_pct_6683.py — put every apple_health `*_pct` field on one 0–100 scale (#6683).

Why: the retired export.xml import path (the 2026-02-22 bulk run, the S3-trigger `apple_health_lambda` retired by
#474, and its 2026-06-20 one-time run) copied HealthKit's "%" quantities as they sit in export.xml — fractions,
0–1. The HAE webhook, the only live writer, stores the same quantities as percents, 0–100. So one field name held
two scales. The decision (#6683): every `*_pct` field in the partition is a percent, 0–100; no field is renamed.

How a fraction-scaled value is recognised (the scale contract, `SCALE_RULES`):
  * `fraction_impossible` — SpO2, body fat, walking steadiness, double-support time: no real percent of these is
    at or below 1, so a stored value in (0.01, 1] IS a fraction and is multiplied by 100. A nonzero value at or
    below 0.01 is implausible on either scale: it is reported as ambiguous and never written.
  * `paired` — walking asymmetry is often a genuine sub-1 percent (the webhook's own readings show it), so its
    value alone cannot say which scale it is on. The export path wrote it on the same row as double-support time,
    so the row's double-support value names the writer: a fraction there means the asymmetry beside it is a
    fraction too. A row carrying the webhook's `_rd_walking_asymmetry_pct` reading map is webhook-written and is
    never touched. A row with no double-support value is ambiguous.
  * `computed_percent` — the CGM time-in-band fields are computed `n / total * 100` by every writer that has ever
    produced them; a small value is a small percent. Range-checked only.
Zero is the same on both scales and is never written.

Writes: one UpdateItem per row, SET of the rescaled fields only, conditional on every field (and, for the paired
field, its partner) still holding the value this run read, and on the webhook's reading map still being absent.
A row the webhook changed since the read fails its condition, is counted as skipped, and is picked up by a re-run.
Idempotent: a rescaled `fraction_impossible` value is above 1 (it was above 0.01), and once double-support time is
a percent the paired asymmetry is left alone, so a second run plans nothing.

  python3 deploy/normalise_apple_health_pct_6683.py                     # dry run: counts per field, nothing written
  python3 deploy/normalise_apple_health_pct_6683.py --check             # acceptance: full-partition range check
  python3 deploy/normalise_apple_health_pct_6683.py --apply --undo-log ~/somewhere/undo_6683.jsonl   # owner approval

The undo log (JSON lines: sk, field, old, new — written BEFORE each row's write) holds measured values, so it must
live outside the repository; the script refuses a path inside it. Nothing here prints a measured value.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from decimal import Decimal

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

PK = "USER#matthew#SOURCE#apple_health"
TABLE = "life-platform"
REGION = "us-west-2"
RD_PREFIX = "_rd_"  # the webhook's reading-level {timestamp: quantity} maps (#4628) — percent scale by construction
PCT_NAME = re.compile(r"(^|_)pct($|_)")

FRACTION_IMPOSSIBLE = "fraction_impossible"
PAIRED = "paired"
COMPUTED_PERCENT = "computed_percent"

# field -> (rule, partner field for `paired`)
SCALE_RULES: dict[str, tuple[str, str | None]] = {
    "spo2_pct": (FRACTION_IMPOSSIBLE, None),
    "spo2_pct_apple": (FRACTION_IMPOSSIBLE, None),
    "body_fat_pct": (FRACTION_IMPOSSIBLE, None),
    "walking_steadiness_pct": (FRACTION_IMPOSSIBLE, None),
    "walking_double_support_pct": (FRACTION_IMPOSSIBLE, None),
    "walking_asymmetry_pct": (PAIRED, "walking_double_support_pct"),
    "blood_glucose_time_in_range_pct": (COMPUTED_PERCENT, None),
    "blood_glucose_time_in_optimal_pct": (COMPUTED_PERCENT, None),
    "blood_glucose_time_below_70_pct": (COMPUTED_PERCENT, None),
    "blood_glucose_time_above_140_pct": (COMPUTED_PERCENT, None),
}

FRACTION_FLOOR = Decimal("0.01")  # a fraction_impossible value at or below this is implausible on BOTH scales
ONE = Decimal(1)
HUNDRED = Decimal(100)


def is_pct_field(name: str) -> bool:
    """A scalar percent attribute: `*_pct`, `*_pct_*` — not a webhook reading map."""
    return bool(PCT_NAME.search(name)) and not name.startswith(RD_PREFIX)


def _num(value) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, float)):
        return None
    return Decimal(str(value)) if isinstance(value, float) else Decimal(value)


def plan_row(item: dict) -> tuple[dict[str, tuple[Decimal, Decimal]], list[str]]:
    """({field: (stored, rescaled)}, [ambiguous fields]) for one stored row. Pure; reads nothing else."""
    changes: dict[str, tuple[Decimal, Decimal]] = {}
    ambiguous: list[str] = []
    for field, (rule, partner) in SCALE_RULES.items():
        value = _num(item.get(field))
        if value is None or value <= 0 or value > ONE:
            continue
        if rule == FRACTION_IMPOSSIBLE:
            if value <= FRACTION_FLOOR:
                ambiguous.append(field)
            else:
                changes[field] = (value, value * HUNDRED)
        elif rule == PAIRED:
            if f"{RD_PREFIX}{field}" in item:
                continue  # the webhook's day mean over its own percent readings
            pair = _num(item.get(partner)) if partner else None
            if pair is None or pair <= 0:
                ambiguous.append(field)
            elif pair <= ONE:
                changes[field] = (value, value * HUNDRED)  # written beside a fraction: the export path's row
    return changes, ambiguous


def row_violations(item: dict) -> list[tuple[str, str]]:
    """[(field, reason)] — why this row is NOT on the 0–100 contract. Empty means it is."""
    out: list[tuple[str, str]] = []
    for key, value in item.items():
        if key.startswith(RD_PREFIX) and PCT_NAME.search(key):
            if not isinstance(value, dict):
                out.append((key, "reading map is not a map"))
                continue
            for reading in value.values():
                q = _num(reading)
                if q is None or q < 0 or q > HUNDRED:
                    out.append((key, "reading outside 0-100"))
                    break
            continue
        if not is_pct_field(key):
            continue
        if key not in SCALE_RULES:
            out.append((key, "unclassified *_pct field (add it to SCALE_RULES with a rule)"))
            continue
        q = _num(value)
        if q is None:
            out.append((key, "not a number"))
        elif q < 0 or q > HUNDRED:
            out.append((key, "outside 0-100"))
    changes, ambiguous = plan_row(item)
    out += [(f, "fraction-scaled") for f in changes]
    out += [(f, "ambiguous scale") for f in ambiguous]
    return out


def build_update(item: dict, changes: dict[str, tuple[Decimal, Decimal]]) -> dict:
    """UpdateItem kwargs: SET the rescaled fields, conditional on the stored values this run read."""
    names: dict[str, str] = {}
    values: dict[str, Decimal] = {}
    sets: list[str] = []
    conds: list[str] = []
    guarded: set[str] = set()
    for i, (field, (old, new)) in enumerate(sorted(changes.items())):
        names[f"#f{i}"] = field
        values[f":n{i}"] = new
        values[f":o{i}"] = old
        sets.append(f"#f{i} = :n{i}")
        conds.append(f"#f{i} = :o{i}")
        guarded.add(field)
        rule, partner = SCALE_RULES[field]
        if rule == PAIRED:
            names[f"#r{i}"] = f"{RD_PREFIX}{field}"
            conds.append(f"attribute_not_exists(#r{i})")
            if partner and partner not in changes:  # the partner's stored scale is what made this a fraction
                names[f"#p{i}"] = partner
                values[f":p{i}"] = _num(item[partner])  # type: ignore[assignment]
                conds.append(f"#p{i} = :p{i}")
    return {
        "Key": {"pk": item["pk"], "sk": item["sk"]},
        "UpdateExpression": "SET " + ", ".join(sets),
        "ConditionExpression": " AND ".join(conds),
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": values,
    }


def iter_partition(table):
    """Every row of the partition — DATE# rows and the singleton rows alike (the check is full-partition)."""
    from boto3.dynamodb.conditions import Key

    kwargs = {"KeyConditionExpression": Key("pk").eq(PK)}
    while True:
        resp = table.query(**kwargs)
        yield from resp.get("Items", [])
        if "LastEvaluatedKey" not in resp:
            return
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def summarise(items: list[dict]) -> dict:
    present: Counter = Counter()
    to_scale: Counter = Counter()
    ambiguous: Counter = Counter()
    rows_to_write = 0
    for item in items:
        for key in item:
            if is_pct_field(key):
                present[key] += 1
        changes, amb = plan_row(item)
        to_scale.update(changes.keys())
        ambiguous.update(amb)
        rows_to_write += bool(changes)
    return {"rows": len(items), "present": present, "to_scale": to_scale, "ambiguous": ambiguous, "rows_to_write": rows_to_write}


def check(items: list[dict]) -> Counter:
    """Acceptance (#6683): Counter of (field, reason) over the whole partition. Empty = every `*_pct` field is 0–100."""
    found: Counter = Counter()
    for item in items:
        found.update(row_violations(item))
    return found


def _print_summary(s: dict) -> None:
    print(f"partition {PK}: {s['rows']} rows")
    print(f"{'field':38s} {'rows':>6s} {'to scale':>9s} {'ambiguous':>10s}  rule")
    for field in sorted(set(s["present"]) | set(SCALE_RULES)):
        rule = SCALE_RULES.get(field, ("UNCLASSIFIED", None))[0]
        print(f"{field:38s} {s['present'][field]:6d} {s['to_scale'][field]:9d} {s['ambiguous'][field]:10d}  {rule}")
    print(f"rows to write: {s['rows_to_write']} (one conditional UpdateItem each)")


def _print_check(found: Counter) -> None:
    if not found:
        print("CHECK PASS: every *_pct field in the partition is on the 0-100 scale")
        return
    print("CHECK FAIL: rows off the 0-100 contract")
    for (field, reason), n in sorted(found.items()):
        print(f"  {field:38s} {reason:60s} {n:6d}")


def _inside_repo(path: str) -> bool:
    real = os.path.realpath(os.path.expanduser(path))
    return os.path.commonpath([real, os.path.realpath(ROOT)]) == os.path.realpath(ROOT)


def apply(table, items: list[dict], undo_log: str) -> Counter:
    done: Counter = Counter()
    with open(undo_log, "a", encoding="utf-8") as log:
        for item in items:
            changes, _amb = plan_row(item)
            if not changes:
                continue
            for field, (old, new) in sorted(changes.items()):
                log.write(json.dumps({"sk": item["sk"], "field": field, "old": str(old), "new": str(new)}) + "\n")
            log.flush()
            try:
                table.update_item(**build_update(item, changes))
                done["written"] += 1
            except Exception as e:  # noqa: BLE001 — only the conditional failure is expected; anything else stops
                code = getattr(e, "response", {}).get("Error", {}).get("Code")
                if code != "ConditionalCheckFailedException":
                    raise
                done["changed_since_read"] += 1
    return done


def _table():
    import boto3

    return boto3.resource("dynamodb", region_name=REGION).Table(TABLE)


def main(argv=None, table=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--apply", action="store_true", help="write (owner approval required)")
    ap.add_argument("--check", action="store_true", help="acceptance range check only; exit 1 on any violation")
    ap.add_argument("--undo-log", help="JSON-lines undo log, outside the repo (required with --apply)")
    args = ap.parse_args(argv)
    if args.apply:
        if not args.undo_log:
            print("--apply needs --undo-log <path outside the repo>", file=sys.stderr)
            return 2
        if _inside_repo(args.undo_log):
            print("--undo-log must be outside the repository (it holds measured values; the repo is public)", file=sys.stderr)
            return 2

    table = table if table is not None else _table()
    items = list(iter_partition(table))
    if args.check:
        found = check(items)
        _print_check(found)
        return 1 if found else 0

    _print_summary(summarise(items))
    if not args.apply:
        print("dry run — nothing written")
        return 0
    done = apply(table, items, args.undo_log)
    print(f"written {done['written']} row(s); {done['changed_since_read']} changed since the read (re-run to pick them up)")
    found = check(list(iter_partition(table)))
    _print_check(found)
    return 1 if found else 0


if __name__ == "__main__":
    from lib.prod_write_guard import install_prod_write_guard  # #6116: under a test runner, no real AWS write

    install_prod_write_guard()
    sys.exit(main())
