#!/usr/bin/env python3
"""deploy/tag_macrofactor_synthetic_6681.py — mark the MacroFactor mock window synthetic, so every reader skips it.

What #6679/#6681 established on 2026-12-15:
  * The 90 `macrofactor` rows 2025-11-24..2026-02-21 are the output of `seeds/seed_macrofactor_mock.py`
    (added in 6f01ed276, since deleted; `random.seed(42)`): every one carries the script's hard-coded
    `ingested_at` 2026-02-22T23:00:00Z, and an offline replay of the script reproduces all 90. No CSV backs
    them. Real MacroFactor logging starts 2026-02-23.
  * The 668 `macrofactor_meals` rows on those dates were projected from the mock rows.

Owner ruling 2026-12-15: TAG, never delete. A tagged row keeps every field it had and gains:

    synthetic=true, synthetic_reason, tombstone=true, tombstoned_at, tombstoned_reason

`tombstone=true` is the platform's existing "superseded, read as absent" flag: the MCP `query_source`
chokepoint and the site API's `_query_source` drop it on every derived read, and so do the readers that
filter it themselves. `synthetic` says WHY, so the row is never mistaken for a superseded real day.

Selection is by evidence, not by window alone. A raw row qualifies only if its date is in the mock window AND
it carries the mock stamp. A meal row qualifies only if its date is one of those raw rows' dates. Apply is
refused unless the counts are exactly 90 and 668. Each write is conditional on the row still not being
tombstoned (and, for raw rows, still carrying the mock stamp), so a real import that has replaced a day is
never tagged.

  python3 deploy/tag_macrofactor_synthetic_6681.py               # dry run: the plan + counts
  python3 deploy/tag_macrofactor_synthetic_6681.py --apply       # owner approval
  python3 deploy/tag_macrofactor_synthetic_6681.py --untag --apply   # reverse: REMOVE exactly these fields
                                                                    # from rows carrying this script's reason
"""

import argparse
import sys
from collections import Counter
from datetime import datetime, timezone

USER = "matthew"
RAW_PK = f"USER#{USER}#SOURCE#macrofactor"
MEALS_PK = f"USER#{USER}#SOURCE#macrofactor_meals"
REGION = "us-west-2"
TABLE = "life-platform"

MOCK_STAMP = "2026-02-22T23:00:00Z"
WINDOW_FIRST = "2025-11-24"
WINDOW_LAST = "2026-02-21"
EXPECTED_RAW = 90
EXPECTED_MEALS = 668

REASON = "synthetic_seed_macrofactor_mock_6681"
SYNTHETIC_NOTE = "seeds/seed_macrofactor_mock.py output (seed 42), not logged intake; #6679/#6681"
TAG_FIELDS = ("synthetic", "synthetic_reason", "tombstone", "tombstoned_at", "tombstoned_reason")


def _row_date(sk):
    """`DATE#YYYY-MM-DD[#...]` -> `YYYY-MM-DD`."""
    return sk.split("#")[1]


def select_raw(rows):
    """The raw rows to tag: in the mock window AND carrying the mock stamp. Returns (to_tag, already)."""
    to_tag, already = [], []
    for r in rows:
        d = _row_date(r["sk"])
        if not (WINDOW_FIRST <= d <= WINDOW_LAST) or r.get("ingested_at") != MOCK_STAMP:
            continue
        (already if r.get("tombstoned_reason") == REASON else to_tag).append(r)
    return to_tag, already


def select_meals(rows, mock_dates):
    """The derived meal rows on a mock date. Returns (to_tag, already)."""
    to_tag, already = [], []
    for r in rows:
        if _row_date(r["sk"]) not in mock_dates:
            continue
        (already if r.get("tombstoned_reason") == REASON else to_tag).append(r)
    return to_tag, already


def tag_request(pk, sk, now_iso, raw):
    """UpdateItem kwargs that tag one row. Conditional: the row exists, is not already tombstoned, and (raw)
    still carries the mock stamp — a day a real import has since replaced is never tagged."""
    cond = "attribute_exists(pk) AND attribute_not_exists(tombstone)"
    values = {":t": True, ":sr": SYNTHETIC_NOTE, ":at": now_iso, ":r": REASON}
    if raw:
        cond += " AND ingested_at = :stamp"
        values[":stamp"] = MOCK_STAMP
    return {
        "Key": {"pk": pk, "sk": sk},
        "UpdateExpression": "SET synthetic = :t, synthetic_reason = :sr, tombstone = :t, tombstoned_at = :at, tombstoned_reason = :r",
        "ConditionExpression": cond,
        "ExpressionAttributeValues": values,
    }


def untag_request(pk, sk):
    """UpdateItem kwargs that reverse `tag_request`: REMOVE exactly the tag fields, only from a row this script tagged."""
    return {
        "Key": {"pk": pk, "sk": sk},
        "UpdateExpression": "REMOVE " + ", ".join(TAG_FIELDS),
        "ConditionExpression": "tombstoned_reason = :r",
        "ExpressionAttributeValues": {":r": REASON},
    }


def _query_all(table, pk):
    from boto3.dynamodb.conditions import Key

    items, kwargs = [], {"KeyConditionExpression": Key("pk").eq(pk) & Key("sk").begins_with("DATE#")}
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
    ap.add_argument("--untag", action="store_true", help="reverse a previous tag run")
    args = ap.parse_args(argv)

    table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE)
    raw_rows, meal_rows = _query_all(table, RAW_PK), _query_all(table, MEALS_PK)
    raw_to_tag, raw_done = select_raw(raw_rows)
    mock_dates = {_row_date(r["sk"]) for r in raw_to_tag + raw_done}
    meals_to_tag, meals_done = select_meals(meal_rows, mock_dates)

    print(
        f"macrofactor: {len(raw_rows)} rows; mock-stamped in {WINDOW_FIRST}..{WINDOW_LAST}: "
        f"{len(raw_to_tag)} to tag, {len(raw_done)} already tagged"
    )
    print(f"macrofactor_meals: {len(meal_rows)} rows; on mock dates: {len(meals_to_tag)} to tag, {len(meals_done)} already tagged")
    by_month = Counter(_row_date(r["sk"])[:7] for r in raw_to_tag + raw_done)
    print("mock days by month: " + ", ".join(f"{m} {n}" for m, n in sorted(by_month.items())))
    outside = [r["sk"] for r in raw_rows if r.get("ingested_at") == MOCK_STAMP and not (WINDOW_FIRST <= _row_date(r["sk"]) <= WINDOW_LAST)]
    if outside:
        print(f"NOTE: {len(outside)} mock-stamped row(s) OUTSIDE the window, left alone: {outside[:5]}")

    if args.untag:
        targets = [(RAW_PK, r["sk"]) for r in raw_done] + [(MEALS_PK, r["sk"]) for r in meals_done]
        print(f"untag plan: REMOVE {', '.join(TAG_FIELDS)} from {len(targets)} row(s)")
        if not args.apply:
            print("dry run: nothing written")
            return 0
        for pk, sk in targets:
            table.update_item(**untag_request(pk, sk))
        print(f"untagged {len(targets)} row(s)")
        return 0

    total_raw, total_meals = len(raw_to_tag) + len(raw_done), len(meals_to_tag) + len(meals_done)
    if (total_raw, total_meals) != (EXPECTED_RAW, EXPECTED_MEALS):
        print(
            f"REFUSED: expected {EXPECTED_RAW} raw + {EXPECTED_MEALS} meal rows, found {total_raw} + {total_meals}. "
            "The partition changed since #6681 measured it — re-investigate before tagging."
        )
        return 2
    if not args.apply:
        print(f"dry run: would tag {len(raw_to_tag)} + {len(meals_to_tag)} row(s); nothing written")
        return 0
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for r in raw_to_tag:
        table.update_item(**tag_request(RAW_PK, r["sk"], now_iso, raw=True))
    for r in meals_to_tag:
        table.update_item(**tag_request(MEALS_PK, r["sk"], now_iso, raw=False))
    print(f"tagged {len(raw_to_tag)} macrofactor + {len(meals_to_tag)} macrofactor_meals row(s) at {now_iso}")
    return 0


if __name__ == "__main__":
    from lib.prod_write_guard import install_prod_write_guard  # #6116: under a test runner, no real AWS write

    install_prod_write_guard()
    sys.exit(main())
