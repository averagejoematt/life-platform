#!/usr/bin/env python3
"""scripts/backfill_hevy_identity_6371.py — retire the routine that shares another's Hevy routine, and point every
HEVY# id-map row at the latest routine committed to it (#6371, #6381; owner-approved 2026-11-29).

WHAT IT DOES (dry-run by default; nothing is written without --apply):

  1. SUPERSEDE. Routine fcf63ab4 (target 2026-11-15) was linked by title to Hevy routine 19fdeeca, which 76249c06
     (2026-11-16) had created and which holds 76249c06's session — the one he trained (#6371). fcf63ab4 is marked
     `superseded` (a new VERSION, through `routine_repo.put_versioned`): the commit path refuses a superseded routine,
     a re-draft no longer carries its Hevy link, and the title counter and the map repair below skip it. The specimen
     is checked before it is touched: its PLATFORM# row must name a Hevy id starting 19fdeeca that another routine
     also names; anything else is reported and left alone.
  2. REPAIR THE MAP. For every Hevy id, the routines whose PLATFORM# row names it (plus the HEVY# row's own routine),
     superseded ones excluded, and the LATEST committed of them (`hevy_pushed_at`, then `target_date`) — the rule
     `routine_repo.upsert_id_map` now keeps (#6381). Where the HEVY# row names another routine, it is rewritten
     through `upsert_id_map`, so the repaired row carries `committed_at` like every new one.
  3. REPORT every Hevy id more than one routine names (#6381's "scan of duplicate Hevy ids").

RUN:  python3 scripts/backfill_hevy_identity_6371.py            # dry-run: DynamoDB reads only, prints the diff
      python3 scripts/backfill_hevy_identity_6371.py --apply    # writes it

--apply is a DynamoDB WRITE — an owner/driver act, never a lane's. Re-running after --apply prints an empty diff
(idempotent): the specimen is already superseded and every HEVY# row already names its owner.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

#: routine-id prefix -> the Hevy-id prefix it wrongly shares (#6371). The ONE specimen the owner approved.
SPECIMENS = {"fcf63ab4": "19fdeeca"}
SUPERSEDED = "superseded"


def _short(x: Any) -> str:
    return str(x or "-")[:8]


def read_id_map(table, pk: str) -> list[dict]:
    """Every row of the id-map partition, paginated."""
    from boto3.dynamodb.conditions import Key

    rows: list[dict] = []
    kwargs: dict = {"KeyConditionExpression": Key("pk").eq(pk)}
    while True:
        resp = table.query(**kwargs)
        rows.extend(resp.get("Items", []))
        if not resp.get("LastEvaluatedKey"):
            return rows
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def read_currents(table, routine_pk_prefix: str, routine_ids: set[str]) -> dict[str, dict]:
    """VERSION#current of each routine (only the fields the plan reads)."""
    out: dict[str, dict] = {}
    for rid in sorted(routine_ids):
        item = table.get_item(Key={"pk": f"{routine_pk_prefix}{rid}", "sk": "VERSION#current"}).get("Item")
        if item:
            out[rid] = {k: item.get(k) for k in ("status", "hevy_routine_id", "hevy_pushed_at", "target_date", "version")}
    return out


def plan(rows: list[dict], currents: dict[str, dict]) -> dict[str, Any]:
    """Pure: the supersede list, the HEVY# repairs and the duplicate scan, from the map rows and current IRs."""
    platform = {str(r["sk"])[len("PLATFORM#") :]: str(r.get("hevy_routine_id") or "") for r in rows if str(r["sk"]).startswith("PLATFORM#")}
    hevy_owner = {str(r["sk"])[len("HEVY#") :]: str(r.get("routine_id") or "") for r in rows if str(r["sk"]).startswith("HEVY#")}
    by_hevy: dict[str, set[str]] = {}
    for rid, hid in platform.items():
        if hid:
            by_hevy.setdefault(hid, set()).add(rid)
    for hid, rid in hevy_owner.items():
        if rid and platform.get(rid, hid) == hid:
            by_hevy.setdefault(hid, set()).add(rid)

    supersede, problems = [], []
    for prefix, hevy_prefix in SPECIMENS.items():
        hits = [rid for rid in platform if rid.startswith(prefix)]
        if len(hits) != 1:
            problems.append(f"specimen {prefix}: {len(hits)} routine(s) match — left alone")
            continue
        rid, hid = hits[0], platform[hits[0]]
        status = (currents.get(rid) or {}).get("status")
        if not hid.startswith(hevy_prefix):
            problems.append(f"specimen {prefix}: maps to Hevy {_short(hid)}, not {hevy_prefix} — left alone")
        elif len(by_hevy.get(hid, ())) < 2:
            problems.append(f"specimen {prefix}: no other routine names Hevy {_short(hid)} — left alone")
        elif status != SUPERSEDED:
            supersede.append(
                {
                    "routine_id": rid,
                    "hevy_routine_id": hid,
                    "status_before": status,
                    "version_before": (currents.get(rid) or {}).get("version"),
                }
            )

    retired = {s["routine_id"] for s in supersede} | {rid for rid, cur in currents.items() if cur.get("status") == SUPERSEDED}

    def committed(rid: str) -> tuple[str, str, str]:
        cur = currents.get(rid) or {}
        return (str(cur.get("hevy_pushed_at") or ""), str(cur.get("target_date") or ""), rid)

    repairs = []
    for hid, rids in sorted(by_hevy.items()):
        candidates = sorted(rids - retired, key=committed)
        if candidates and hevy_owner.get(hid) != candidates[-1]:
            owner = candidates[-1]
            repairs.append({"hevy_routine_id": hid, "from": hevy_owner.get(hid), "to": owner, "committed_at": committed(owner)[0] or None})
    duplicates = {hid: sorted(rids, key=committed) for hid, rids in sorted(by_hevy.items()) if len(rids) > 1}
    return {"supersede": supersede, "repairs": repairs, "duplicates": duplicates, "problems": problems, "rows": len(rows)}


def render(p: dict[str, Any], currents: dict[str, dict]) -> list[str]:
    def who(rid):
        cur = currents.get(rid) or {}
        return f"{_short(rid)} ({cur.get('target_date') or '?'}, {cur.get('status') or 'no IR'}, pushed {str(cur.get('hevy_pushed_at') or '-')[:16]})"

    out = [f"id-map rows read: {p['rows']}"]
    out.append(f"SUPERSEDE ({len(p['supersede'])}):")
    out += [
        f"  routine {who(s['routine_id'])} -> status superseded (VERSION {s['version_before']} -> {int(s['version_before'] or 0) + 1}); "
        f"it shares Hevy {_short(s['hevy_routine_id'])}"
        for s in p["supersede"]
    ]
    out.append(f"HEVY# REPAIRS ({len(p['repairs'])}):")
    out += [f"  HEVY#{_short(r['hevy_routine_id'])}: {who(r['from']) if r['from'] else '(no row)'} -> {who(r['to'])}" for r in p["repairs"]]
    out.append(f"HEVY IDS NAMED BY MORE THAN ONE ROUTINE ({len(p['duplicates'])}):")
    out += [f"  {_short(hid)}: " + ", ".join(who(r) for r in rids) for hid, rids in p["duplicates"].items()]
    out += [f"PROBLEM: {x}" for x in p["problems"]]
    return out


def apply(p: dict[str, Any]) -> list[str]:
    from training import routine_repo

    done = []
    for s in p["supersede"]:
        ir = routine_repo.get_current(s["routine_id"])
        ir.status = SUPERSEDED
        ir.parent_version = int(ir.version)
        ir.version = int(ir.version) + 1
        routine_repo.put_versioned(ir)
        done.append(f"superseded {_short(s['routine_id'])} at VERSION {ir.version}")
    for r in p["repairs"]:
        res = routine_repo.upsert_id_map(r["to"], r["hevy_routine_id"], r["committed_at"])
        done.append(f"HEVY#{_short(r['hevy_routine_id'])} -> {_short(r['to'])} ({res['status']})")
    return done


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="write the supersede + HEVY# repairs (default: dry-run, reads only)")
    args = ap.parse_args(argv)

    import boto3

    user = os.environ["USER_ID"]
    table = boto3.resource("dynamodb", region_name=os.environ["AWS_DEFAULT_REGION"]).Table(os.environ["TABLE_NAME"])
    rows = read_id_map(table, f"USER#{user}#SOURCE#hevy_id_map")
    rids = {str(r.get("routine_id") or "") for r in rows} - {""}
    currents = read_currents(table, f"USER#{user}#ROUTINE#", rids)
    p = plan(rows, currents)
    print(f"[backfill_hevy_identity_6371] {'APPLY' if args.apply else 'DRY-RUN (reads only)'}")
    print("\n".join(render(p, currents)))
    if args.apply:
        print("\n".join(apply(p)) or "nothing to write")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.join(ROOT, "deploy"))
    from lib.prod_write_guard import install_prod_write_guard  # #6116: under a test runner, no real AWS write

    install_prod_write_guard()
    sys.exit(main())
