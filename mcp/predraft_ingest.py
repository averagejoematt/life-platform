"""predraft_ingest.py — the nightly pre-draft, started by the Hevy ingest of a credited session (#5795).

WHY THIS EXISTS
  On 2026-11-11 the 19:00 PT pre-draft ran at 03:00:07Z; the day's session ended at 03:01:30Z and
  reached the store on a later Hevy poll. The run read the completed-session record before that
  session was in it, so it drafted the session he had just performed — the same sequence slot. A
  clock-only run races every evening session that crosses 19:00 PT.

WHAT AN INGEST-TRIGGERED RUN DOES
  The Hevy poller (`ingestion/predraft_trigger.py`, behind `PREDRAFT_ON_INGEST`, default off) invokes
  the warmer asynchronously with `{"job": "nightly_predraft", "trigger": "hevy_ingest", "workout_ids":
  [...]}` for the LOADED workouts it just wrote for today / yesterday (Pacific). Here:
    1. the record the sequence reads (`nightly_predraft._block_record`, stage 1's own read) decides
       whether any of those workouts is CREDITED (`session_sequence.classify_sessions` — an off-program
       complement such as Flex, #4312, or a content mismatch is not). None credited → `not_credited`,
       nothing swept, nothing drafted.
    2. credited → `nightly_predraft.run(tomorrow)`, unchanged: the same sweep (whose `sequence_done`
       reason archives a pre-draft of the slot just performed), the same idempotency and ownership
       rules (`exists`, resume, `skipped_owner_routine`), the same never-commit contract.
  #6334: the run takes the per-target-date claim (`mcp/predraft_claim.py`) after the credit gate: started beside
  the 19:00 PT run (the hourly poll lands at :00, 2026-11-17/18/19/21) it waits for that run, then runs; a
  redelivered invoke of the same workouts exits `duplicate`.
  It emits NO `PredraftOutcome` datapoint and runs none of the scheduled run's legs (tracker, battery,
  calibration, titration): the 19:00 PT schedule stays, as the fallback and as the run the
  `nightly-predraft-missing` dead-man watches — an ingest run must never mask that run's absence.
  #6459: it DOES emit the draft's commit check (`PredraftNotCommittable`, alarm `predraft-not-committable`) and logs the compact
  summary under NIGHTLY_PREDRAFT_INGEST_SUMMARY: the draft it writes is the one the evening chat commits (2026-12-09).
"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger("nightly_predraft")

INGEST_SUMMARY_MARK = "NIGHTLY_PREDRAFT_INGEST_SUMMARY"
NOT_CREDITED = "not_credited"
SEQUENCE_UNREADABLE = "sequence_unreadable"


def credited_ids(workout_ids: list[str], rows: list[dict[str, Any]], before_day: str) -> list[str]:
    """The ids in `workout_ids` the sequence CREDITS as a program session in [block start, `before_day`).

    A day's program logs are one session (`classify_sessions`), so a log is credited when its day carries
    a credited session and the log itself was not refused (an off-program complement on the same day is)."""
    from training import session_sequence, training_streaks

    credited, refused = session_sequence.classify_sessions(rows, before_day)
    days = {c["date"] for c in credited}
    refused_ids = {str(r.get("workout_id")) for r in refused if r.get("workout_id")}
    day_of = {
        str(w.get("source_workout_id") or w.get("workout_id")): training_streaks._day(w)
        for w in rows
        if not w.get("tombstone") and (w.get("source_workout_id") or w.get("workout_id"))
    }
    return [w for w in workout_ids if day_of.get(w) in days and w not in refused_ids]


def _gate_and_run(ids: list[str], target: str) -> dict[str, Any]:
    from mcp import nightly_predraft as npd

    rows = npd._block_record(target)
    if rows is None:
        return {"outcome": SEQUENCE_UNREADABLE, "reason": "the Hevy record since the block start was not read — nothing drafted"}
    hit = credited_ids(ids, rows, target)
    if not hit:
        return {
            "outcome": NOT_CREDITED,
            "reason": "no ingested workout is credited as a program session (off-program, content mismatch, or not yet readable)",
        }
    from mcp import predraft_claim as pc

    claim = pc.take(target, pc.ingest_start(ids))  # #6334: never beside the 19:00 PT run — after it, on fresh reads
    if claim["state"] == pc.DUPLICATE:
        return pc.duplicate_result(target, claim, credited_workout_ids=hit)
    try:
        res = npd.run(target)  # outcome + claim lead the record: the log line is clipped at 4000 chars, inside `session`
        return {"outcome": res.get("outcome"), "claim": claim, **res, "credited_workout_ids": hit}
    finally:
        pc.release(target, claim)


def lambda_entry(event: dict[str, Any]) -> dict[str, Any]:
    """The ingest-triggered entry (dispatched by `nightly_predraft.lambda_entry`). Never raises; never emits the dead-man."""
    from common.pacific_time import pacific_today, shift_day_key

    from mcp import nightly_predraft as npd

    ids = [str(i) for i in (event or {}).get("workout_ids") or [] if i]
    target = shift_day_key(pacific_today(), npd.JOB["target_offset_days"])
    try:
        result = _gate_and_run(ids, target)
    except Exception as e:  # noqa: BLE001 — named on the log line; the 19:00 PT run is the fallback
        logger.exception("ingest-triggered pre-draft failed")
        result = {"outcome": npd.FAILED, "error": f"{type(e).__name__}: {e}"[:300]}
    result = {**result, "job": npd.JOB["name"], "trigger": npd.INGEST_TRIGGER, "target_date": target, "workout_ids": ids}
    # #6459: the draft this run wrote is the one the evening chat commits, so its commit check feeds the same alarm
    # (`predraft-not-committable`) — on 2026-12-09 this path drafted the refused routine and the alarm, fed by the 19:00 PT run
    # alone, read 0. Not the dead-man: `PredraftOutcome` stays the scheduled run's. The compact line goes first, because the
    # detail line below is clipped inside `session` and never shows the verdict.
    try:
        from mcp.predraft_commit_check import emf_line as commit_emf
        from mcp.predraft_summary import summary_line

        if commit_line := commit_emf(result.get("commit_check"), npd.JOB["metric_dimension"]):
            print(commit_line)
        logger.info("%s", summary_line(result, None, mark=INGEST_SUMMARY_MARK))
    except Exception as e:  # noqa: BLE001 — never raises: the detail line below still carries the run
        logger.warning(f"ingest-triggered pre-draft: the commit-check datapoint was not emitted ({type(e).__name__}: {e})")
    logger.info("NIGHTLY_PREDRAFT_INGEST %s", json.dumps(result, default=str)[:4000])
    return {"statusCode": 200, "body": json.dumps(result, default=str), "headers": {"Content-Type": "application/json"}}
