#!/usr/bin/env python3
"""scripts/structured_round_shakedown.py — rehearse one PAST structured prediction round, writing nothing (#6408).

Runs the real forecaster (``coach.structured_round``) for a round day whose every target window has already closed:
the public-eligible evidence view through the day before that round day, the frozen thresholds and references, ONE
model call (two if the first reply is refused), the validator — and then resolves the unfiled rows in memory with the
real resolver against the stored readings, so the whole path from evidence to score is exercised.

    python3 scripts/structured_round_shakedown.py --round 2026-11-02 --out /path/outside/the/repo/shakedown.json
    python3 scripts/structured_round_shakedown.py --round 2026-11-02 --out ... --model claude-haiku-4-5-20251001

WHAT IT DOES NOT DO. It files nothing: the table it is given can only be queried (any write raises). It ignores the
switches the way every dry run does. It refuses a round whose windows are still open, so it can never show the owner an
open prediction. It refuses an ``--out`` path inside the repository, because the output holds stored readings and the
repository is public.

It is a rehearsal of machinery, not a result: answers made today about a past week are not prospective, and the
resolved scores it prints must never be reported as evidence about the forecaster.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_REPO, "lambdas"))

from coach import structured_references as REF, structured_resolver as RES, structured_round as RND  # noqa: E402

LAST_WINDOW_SETTLE_DAYS = 10  # the round's last target day is +7; the slowest question voids 7 days after its window


class ReadOnlyTable:
    """The live table, queries only. A dry run that tried to write would raise here."""

    def __init__(self, table):
        self._table = table

    def query(self, **kwargs):
        return self._table.query(**kwargs)

    def get_item(self, **kwargs):
        return self._table.get_item(**kwargs)

    def __getattr__(self, name):
        raise RuntimeError(f"shakedown: table.{name} is not available (read-only)")


def refuse(round_day: str, out_path: str, today: str) -> str:
    """Why this rehearsal may not run ('' when it may). Pure."""
    try:
        when = datetime.strptime(round_day, "%Y-%m-%d")
    except ValueError:
        return "--round is not a YYYY-MM-DD day"
    if when.weekday() != RND.ROUND_WEEKDAY:
        return "--round is not a Monday"
    if REF.day(round_day, LAST_WINDOW_SETTLE_DAYS) > today:
        return "that round's windows have not all closed: a rehearsal never shows an open prediction"
    inside = os.path.commonpath([os.path.realpath(out_path), os.path.realpath(_REPO)]) == os.path.realpath(_REPO)
    return "--out is inside the repository: the output holds stored readings and the repository is public" if inside else ""


def resolve_in_memory(rows: list, readings, today: str, table=None) -> list:
    out = []
    for row in rows:
        got = readings(row["metric"], row["target"]["window_start"], row["target"]["window_end"])
        ok = RES.source_reporting(table, row["source"], row["target"]["window_end"]) if row.get("availability") else True
        update = RES.resolve_row(row, None if got is None else {str(d)[:10]: float(v) for d, v in got}, today, ok)
        out.append({**row, **(update or {})})
    return out


def summary(rows: list) -> dict:
    """Counts per family. A rehearsal's scores are machinery checks, never evidence."""
    fams: dict = {}
    for r in rows:
        f = fams.setdefault(r["family"], {"asked": 0, "resolved": 0, "void": 0, "open": 0, "covered": 0, "quantile_resolved": 0})
        f["asked"] += 1
        f[r["status"]] += 1
        score = (r.get("resolution") or {}).get("score") or {}
        if "covered" in score:
            f["quantile_resolved"] += 1
            f["covered"] += int(bool(score["covered"]))
    return fams


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--round", required=True, help="a past Monday whose target windows have all closed")
    ap.add_argument("--out", required=True, help="where to write the full JSON (must be outside the repository)")
    ap.add_argument("--model", default=None, help="model name for this rehearsal only (default: the route's)")
    args = ap.parse_args(argv)

    from common.pacific_time import pacific_today

    today = pacific_today()
    why = refuse(args.round, args.out, today)
    if why:
        print(f"refused: {why}", file=sys.stderr)
        return 2
    if args.model:
        RND.MODEL = args.model

    import boto3
    from ai import bedrock_client

    table = ReadOnlyTable(boto3.resource("dynamodb", region_name="us-west-2").Table(os.environ.get("TABLE_NAME", "life-platform")))

    readings = RND.default_readings(table)  # complete food days for the food log; the grader's own read for the rest

    result = RND.run(table, today=args.round, persist=False, shakedown=True, invoke=bedrock_client.invoke, readings=readings)
    rows = resolve_in_memory((result.get("round") or {}).get("questions") or [], readings, today, table)
    payload = {"rehearsal": True, "not_evidence": "answers made after the outcomes existed", "result": result, "resolved_rows": rows}
    payload["summary"] = summary(rows)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=1, sort_keys=True, default=str)
    line = {k: result.get(k) for k in ("status", "reason", "round_id", "asked", "calls", "input_tokens", "output_tokens", "cost_usd")}
    print(json.dumps({**line, "model": RND.MODEL, "not_asked": result.get("not_asked"), "families": payload["summary"]}, indent=1))
    return 0 if result.get("status") == "dry_run" else 1


if __name__ == "__main__":
    sys.exit(main())
