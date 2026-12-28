#!/usr/bin/env python3
"""mobility_link.py — a timer link for a hand-picked mobility session (the fallback when planning is down).

  python3 scripts/mobility_link.py --kind hips pigeon:120 childs-pose:150 cat-cow:10
  python3 scripts/mobility_link.py --list            # pose ids

Amounts are seconds per side, or repetitions for a counted pose; leave one off for the usual dose.
The session's result code imports into the permanent history like any other.
"""

import argparse
import os
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lambdas"))

from training.mobility_catalog import load_catalog, pose_steps  # noqa: E402
from training.mobility_routine import MODES, SESSION_KINDS, Routine, session_id_for, timer_url  # noqa: E402


def build(poses, kind="full_body", mode="standard", context="standalone", date=None, seed=None) -> Routine:
    catalog = load_catalog()
    steps = []
    for item in poses:
        pose_id, _, amount = item.partition(":")
        if pose_id not in catalog:
            raise SystemExit(f"unknown pose {pose_id!r}; see --list")
        steps += pose_steps(catalog[pose_id], int(amount or catalog[pose_id].default))
    date = date or datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
    session_id = session_id_for(date, kind, mode, context, int(time.time()) if seed is None else seed)
    return Routine(session_id, date, kind, mode, context, tuple(steps))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("poses", nargs="*")
    ap.add_argument("--kind", choices=SESSION_KINDS, default="full_body")
    ap.add_argument("--mode", choices=MODES, default="standard")
    ap.add_argument("--base", default=None, help="another host, for a local test")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()
    if args.list or not args.poses:
        for p in load_catalog().values():
            print(f"{p.id:34s} {p.default}{' reps' if p.dose_kind == 'reps' else ' s'}{' per side' if p.unilateral else ''}")
        return
    routine = build(args.poses, args.kind, args.mode, "in_lift" if args.mode == "in_lift" else "standalone")
    print(f"{routine.planned_seconds() / 60:.0f} min")
    print(timer_url(routine, args.base) if args.base else timer_url(routine))


if __name__ == "__main__":
    main()
