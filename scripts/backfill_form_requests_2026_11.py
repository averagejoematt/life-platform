#!/usr/bin/env python3
"""scripts/backfill_form_requests_2026_11.py — raise the two missed form requests of November 2026 (#5573).

Owner-approved (R4 on #6014, 2026-11-29: "Re-raise the missed 11-20 and 11-25 form requests", each dry-run first with
its diff shown). The 11-20 Seated Calf Raise note and the 11-25 Overhead Triceps Extension (Cable) note asked for help
with form and raised no request row: the deterministic detector had no rule for a form concern without an ask, and the
model tail missed both. `training_notes_requests.owner_request_of` now reads them (note-extractor@1.4.0); this script
raises their rows exactly as the Hevy ingest hook would have, through `note_requests.build_request_row`.

  * DRY RUN by default: reads the two stored Hevy workouts (read-only) and prints the rows it WOULD write.
  * `--apply` writes each row with the same write-once condition the hook uses (`attribute_not_exists(sk)`): a row that
    already exists is reported and left alone, so a re-run writes nothing.
  * The 14-day raise lookback (`note_requests.RAISE_LOOKBACK_DAYS`) is deliberately bypassed for these two notes only —
    that is the owner's approval, not a general backfill. Nothing else is raised.
  * A raised row is mailed once by the form follow-up (`training.form_followup`, the next morning) — rows are stamped
    with the apply instant as `opened_at`, which is after the ruling.

Usage:
    python3 scripts/backfill_form_requests_2026_11.py            # dry run
    python3 scripts/backfill_form_requests_2026_11.py --apply    # write (owner-approved; run once, dry first)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lambdas"))

for _k, _v in (("TABLE_NAME", "life-platform"), ("USER_ID", "matthew"), ("S3_BUCKET", "matthew-life-platform")):
    os.environ.setdefault(_k, _v)

# (workout day, exercise name) — the two misses the issue names; the note text is read from the stored workout
TARGETS = (("2026-11-20", "Seated Calf Raise"), ("2026-11-25", "Overhead Triceps Extension (Cable)"))
_SHOWN = ("sk", "date", "exercise_name", "template_id", "subtype", "detected_by", "matched", "status", "repeat", "coach_flag", "note_raw")


def _workouts(table, day: str) -> list[dict]:
    from boto3.dynamodb.conditions import Key

    pk = f"USER#{os.environ['USER_ID']}#SOURCE#hevy"
    r = table.query(KeyConditionExpression=Key("pk").eq(pk) & Key("sk").begins_with(f"DATE#{day}#WORKOUT#"))
    return r.get("Items") or []


def plan(table, now_iso: str) -> list[dict]:
    """The rows this backfill would write, built exactly as the ingest hook builds them. Read-only."""
    from training import note_requests as nr, training_notes as tn

    prior = nr._prior_rows(table) or []
    rows = []
    for day, exercise in TARGETS:
        for w in _workouts(table, day):
            items = tn.build_workout_note_items(w["date"], w.get("workout_uid", ""), w.get("exercises") or [], now_iso=now_iso)
            for it in items:
                if it.get("exercise_name") != exercise:
                    continue
                req = nr.request_signal(it)
                if req is None:
                    raise SystemExit(f"refused: {day} {exercise} still raises no request — the detector fix is not in this tree")
                row = nr.build_request_row(it, req, now_iso=now_iso)
                nr._flag_repeat(row, prior)
                prior.append(row)
                rows.append(row)
    return rows


def apply(table, rows: list[dict]) -> dict:
    from common.numeric import floats_to_decimal
    from training import note_requests as nr

    out = {"written": 0, "already": 0}
    for row in rows:
        try:
            table.put_item(Item=floats_to_decimal(row), ConditionExpression=nr._not_exists())
            out["written"] += 1
        except Exception as e:  # noqa: BLE001
            if not nr._already_written(e):
                raise
            out["already"] += 1
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--apply", action="store_true", help="write the rows (default: dry run, read-only)")
    args = ap.parse_args(argv)

    import boto3
    from training.note_requests import _now_z

    table = boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "us-west-2")).Table(os.environ["TABLE_NAME"])
    rows = plan(table, _now_z())
    print(f"{'APPLY' if args.apply else 'DRY RUN'}: {len(rows)} request row(s) for {len(TARGETS)} target note(s)")
    for row in rows:
        print(json.dumps({k: row.get(k) for k in _SHOWN if row.get(k) is not None}, default=str, indent=1))
        print(f"  reply: {(row.get('reply') or {}).get('kind') or row.get('reply_pending')}")
    if len(rows) != len(TARGETS):
        print(f"WARNING: expected {len(TARGETS)} rows, found {len(rows)} — nothing written", file=sys.stderr)
        return 2
    if args.apply:
        print("result:", apply(table, rows))
    else:
        print("dry run: nothing written. Re-run with --apply (owner-approved, R4) to write.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
