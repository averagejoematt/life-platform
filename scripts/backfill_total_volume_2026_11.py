#!/usr/bin/env python3
"""backfill_total_volume_2026_11.py — recompute the stored `total_volume_kg` of every Hevy workout row (#6383).

The stored total counted a per-hand dumbbell load ONCE; the owner's rule (`training.logging_conventions`, #5373) is that
volume counts both hands. Ingestion now writes `hevy_common.stored_total_volume_kg`; this script re-derives the same value
for every stored row from the row's own normalized `exercises` (the exact input ingestion uses) and the row's Pacific
`date` (the convention is dated), and prints every row whose total changes, before and after, in kg and lb.

Dry-run by default (reads only: one paged Query of the Hevy partition). `--apply` writes ONLY `total_volume_kg` on each
changed row (one UpdateItem per row, conditional on the row still existing) — owner-approved 2026-11-29; never run it from
a lane, the driver runs it from main after the merge.

    python3 scripts/backfill_total_volume_2026_11.py             # dry-run: the changed rows and the series delta
    python3 scripts/backfill_total_volume_2026_11.py --since 2026-09-01
    python3 scripts/backfill_total_volume_2026_11.py --apply     # write the changed totals
"""

from __future__ import annotations

import argparse
import os
import sys
from decimal import Decimal
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))

KG_PER_LB = 0.45359237
HEVY_PK = f"USER#{os.environ.get('USER_ID', 'matthew')}#SOURCE#hevy"


def _query_all(table: Any, **kwargs: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    while True:
        resp = table.query(**kwargs)
        items.extend(resp.get("Items", []))
        if not resp.get("LastEvaluatedKey"):
            return items
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def workout_rows(table: Any, since: str | None = None) -> list[dict[str, Any]]:
    """Every live per-workout Hevy row (`DATE#<d>#WORKOUT#<id>`), oldest first; tombstoned rows are skipped."""
    from boto3.dynamodb.conditions import Key

    cond = Key("pk").eq(HEVY_PK) & (Key("sk").between(f"DATE#{since}", "DATE#~") if since else Key("sk").begins_with("DATE#"))
    rows = _query_all(table, KeyConditionExpression=cond)
    return [r for r in rows if "#WORKOUT#" in str(r.get("sk")) and r.get("exercises") is not None and not r.get("tombstoned_reason")]


def recompute(row: dict[str, Any]) -> dict[str, Any] | None:
    """{sk, date, title, before_kg, after_kg} when the row's total changes, else None. Pure over the row."""
    from training.hevy_common import stored_total_volume_kg

    day = str(row.get("date") or str(row.get("sk"))[5:15])
    after = stored_total_volume_kg(_floats(row.get("exercises") or []), day)
    before = round(float(row.get("total_volume_kg") or 0), 2)
    if abs(after - before) < 0.005:
        return None
    return {"sk": row["sk"], "date": day, "title": str(row.get("title") or ""), "before_kg": before, "after_kg": after}


def _floats(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, list):
        return [_floats(x) for x in v]
    if isinstance(v, dict):
        return {k: _floats(x) for k, x in v.items()}
    return v


def _lb(kg: float) -> int:
    return round(kg / KG_PER_LB)


def report(changes: list[dict[str, Any]], scanned: int) -> str:
    lines = [f"scanned {scanned} workout rows; {len(changes)} change"]
    for c in changes:
        delta = c["after_kg"] - c["before_kg"]
        lines.append(
            f"  {c['date']}  {c['title'][:34]:<34}  {_lb(c['before_kg']):>7,} lb -> {_lb(c['after_kg']):>7,} lb"
            f"  ({c['before_kg']:.2f} -> {c['after_kg']:.2f} kg, {'+' if delta >= 0 else ''}{_lb(delta):,} lb)"
        )
    before, after = sum(c["before_kg"] for c in changes), sum(c["after_kg"] for c in changes)
    lines.append(f"series delta over the changed rows: {_lb(before):,} lb -> {_lb(after):,} lb ({_lb(after - before):+,} lb)")
    return "\n".join(lines)


def apply(table: Any, changes: list[dict[str, Any]]) -> int:
    for c in changes:
        table.update_item(
            Key={"pk": HEVY_PK, "sk": c["sk"]},
            UpdateExpression="SET total_volume_kg = :v",
            ConditionExpression="attribute_exists(sk)",
            ExpressionAttributeValues={":v": Decimal(str(c["after_kg"]))},
        )
    return len(changes)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="write the changed totals (default: dry-run)")
    ap.add_argument("--since", help="only rows on/after this Pacific date (YYYY-MM-DD)")
    args = ap.parse_args(argv)

    import boto3

    table = boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "us-west-2")).Table(
        os.environ.get("TABLE_NAME", "life-platform")
    )
    rows = workout_rows(table, args.since)
    changes = [c for c in (recompute(r) for r in rows) if c]
    print(report(changes, len(rows)))
    if not args.apply:
        print("\ndry-run — nothing written (pass --apply)")
        return 0
    print(f"\nwrote total_volume_kg on {apply(table, changes)} rows")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.join(ROOT, "deploy", "lib"))
    from prod_write_guard import install_prod_write_guard

    install_prod_write_guard()
    sys.exit(main(sys.argv[1:]))
