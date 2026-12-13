#!/usr/bin/env python3
"""close_coach_asks_6395.py — at the narrative stop, close the coach asks only a narrative could resolve (#6395 stage 1).

Owner ruling 2026-12-12 (on stage 0, ruling 4): "Coach asks still open at the stop are closed out with a note
('narratives retired'). Anything that still needs the owner surfaces through owner actions."

A ONE-SHOT, run by the driver at the flip, after the reviewed PR that sets BOTH
``outbound_trial.DARK[NARRATIVE_CONSUMERS_REPOINTED] = True`` and ``narrative_cadence.RETIRED_ON`` has merged and
deployed. It is never scheduled. The logic, and what it does and never does, is ``coach.narrative_stop.close_open_asks``:

  * an open ask is a ``COACH#<id> / COMMITMENT#`` row whose grader status is ``pending``;
  * one with NO machine check is closed: status ``unresolved``, dated today, ``outcome_notes`` reason
    "narratives retired", through the grader's own writer (``commitment_grading.write_status``);
  * one WITH a machine check is left to the grader, which still decides it from the recorded data;
  * his own answers to the asks, the predictions and the narrative rows are never touched.

It refuses (exit 2, nothing read) unless the switch is exactly True in the checked-out code and the narratives have
stopped on or before today (Pacific). Dry-run by default; ``--apply`` writes. Idempotent: a second run finds no open
ask without a check and writes nothing.

    python3 deploy/close_coach_asks_6395.py            # dry-run: lists what it would close
    python3 deploy/close_coach_asks_6395.py --apply    # closes them
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lambdas"))  # coach/, common/ (the bundled tree)

TABLE = "life-platform"
REGION = "us-west-2"


def coach_ids() -> list:
    """Every coach partition an ask can sit in: the engine coaches, then the retired ones still on the record."""
    from coach.persona_registry import OPERATIONAL_COACH_IDS, RETIRED_COACH_IDS

    return list(OPERATIONAL_COACH_IDS) + [c for c in RETIRED_COACH_IDS if c not in OPERATIONAL_COACH_IDS]


def main(argv: list | None = None, table=None, today: str | None = None) -> int:
    from coach import narrative_stop
    from common.pacific_time import pacific_today

    args = list(sys.argv[1:] if argv is None else argv)
    apply = "--apply" in args
    today = today or pacific_today()
    if table is None:
        import boto3

        table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE)
    try:
        narrative_stop.close_open_asks(table, coach_ids(), today, apply=apply)
    except RuntimeError as e:
        print(str(e))
        return 2
    if not apply:
        print("dry-run: nothing written (pass --apply to close them)")
    return 0


if __name__ == "__main__":
    from lib.prod_write_guard import install_prod_write_guard  # #6116: under a test runner, no real AWS write

    install_prod_write_guard()
    raise SystemExit(main())
