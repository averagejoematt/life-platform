#!/usr/bin/env python3
"""close_coach_asks_6395.py — at the narrative stop, close the coach asks only a narrative could resolve (#6395 stage 1).

Owner ruling 2026-12-12 (on stage 0, ruling 4): "Coach asks still open at the stop are closed out with a note
('narratives retired'). Anything that still needs the owner surfaces through owner actions."

A ONE-SHOT, run by the driver at the flip, after the reviewed PR that sets BOTH
``outbound_trial.DARK[NARRATIVE_CONSUMERS_REPOINTED] = True`` and ``narrative_cadence.RETIRED_ON`` has merged and
deployed. It is never scheduled, and it lives here rather than in ``lambdas/`` so that no Lambda reaches the grader's
writer through it.

  * an OPEN ask is a ``COACH#<id> / COMMITMENT#`` row whose grader status is ``pending``, read by the grader's own
    reader (``commitment_grading.fetch_pending``: every partition, cross-phase);
  * one with NO machine check is closed. Only a coach's follow-up in a narrative could resolve it, and none will come.
    It goes through the grader's own writer (``commitment_grading.write_status``): status ``unresolved`` (the grader's
    word for an ask no follow-up resolved), dated today, ``outcome_notes`` carrying the note;
  * one WITH a machine check is left to the grader, which still decides it from the recorded data;
  * his own answers to the asks (the owner tool's family), the predictions and the narrative rows are never touched.
    "Needs you" already reads the owner actions and the exception note once the switch is live (stage 0).

It refuses (exit 2, nothing read) unless the switch is exactly True in the checked-out code and the narratives have
stopped on or before today (Pacific). Dry-run by default; ``--apply`` writes. Idempotent: a closed ask is no longer
pending, so a second run finds nothing to close and writes nothing.

    python3 deploy/close_coach_asks_6395.py            # dry-run: lists what it would close
    python3 deploy/close_coach_asks_6395.py --apply    # closes them
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lambdas"))  # coach/, common/ (the bundled tree)

TABLE = "life-platform"
REGION = "us-west-2"
#: The note a closed ask carries (owner ruling 2026-12-12, ruling 4).
CLOSE_NOTE = "narratives retired"
CLOSE_ALGO = "narrative_stop/6395"

logger = logging.getLogger("close-coach-asks-6395")


def coach_ids() -> list:
    """Every coach partition an ask can sit in: the engine coaches, then the retired ones still on the record."""
    from coach.persona_registry import OPERATIONAL_COACH_IDS, RETIRED_COACH_IDS

    return list(OPERATIONAL_COACH_IDS) + [c for c in RETIRED_COACH_IDS if c not in OPERATIONAL_COACH_IDS]


def _machine_checked(ask: dict) -> bool:
    check = ask.get("action_check")
    return isinstance(check, dict) and bool(check.get("metric")) and bool(check.get("direction"))


def open_asks(table: Any, ids: list) -> tuple:
    """``(to_close, left_to_grader)``: the pending asks without, and with, a machine check."""
    from coach import commitment_grading as CG
    from common.numeric import decimals_to_float
    from experiment.phase_filter import with_phase_filter

    pending, _corpus = CG.fetch_pending(table, ids, with_phase_filter, decimals_to_float, logger)
    return [a for a in pending if not _machine_checked(a)], [a for a in pending if _machine_checked(a)]


def close_open_asks(table: Any, ids: list, today: str, *, apply: bool, log: Callable[[str], Any] = print) -> dict:
    """Close every open ask with no machine check, with ``CLOSE_NOTE``. Raises RuntimeError (before any read) unless
    the switch is live and the narratives have stopped on or before ``today``."""
    from coach import commitment_grading as CG, narrative_cadence, narrative_stop

    if not narrative_stop.repointed():
        raise RuntimeError("refused: outbound_trial.DARK[NARRATIVE_CONSUMERS_REPOINTED] is not True")
    if not narrative_cadence.RETIRED_ON or not narrative_cadence.retired(today):
        raise RuntimeError(
            f"refused: the narratives have not stopped by {today} (narrative_cadence.RETIRED_ON={narrative_cadence.RETIRED_ON!r})"
        )
    to_close, left = open_asks(table, ids)
    for ask in to_close:
        log(f"{'close' if apply else 'would close'} {ask.get('pk')} {ask.get('sk')}")
        if apply:
            CG.write_status(table, ask, CG.STATUS_UNRESOLVED, CLOSE_NOTE, today, CLOSE_ALGO, logger)
    log(f"open asks: {len(to_close)} {'closed' if apply else 'to close'}; {len(left)} with a machine check left to the grader")
    return {"closed" if apply else "to_close": len(to_close), "left_to_grader": len(left), "applied": bool(apply)}


def main(argv: list | None = None, table=None, today: str | None = None) -> int:
    from common.pacific_time import pacific_today

    args = list(sys.argv[1:] if argv is None else argv)
    apply = "--apply" in args
    today = today or pacific_today()
    if table is None:
        import boto3

        table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE)
    try:
        close_open_asks(table, coach_ids(), today, apply=apply)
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
