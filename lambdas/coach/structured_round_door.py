"""structured_round_door.py — the Lambda door of the weekly structured prediction round (method 2, #6408).

HOST. ``coach-history-summarizer`` (``{"mode": "structured_round"}``), on its own schedule row
``coach-history-summarizer#StructuredRound`` in ``config/schedules.json`` (Monday 09:30 Pacific, half an hour after the
public brief's run on the same function). The smallest host that already has everything the round needs: the table,
Bedrock, the budget-tier read and, with this change, a read of the round's runtime switch. No new function, no new
role. The row ships ``"enabled": false``; turning it on is a cut-over step (the PR's runbook), never a merge.

WHAT IT DOES. A scheduled event runs ``structured_round.run`` for TODAY (the Pacific day; the round refuses any day
that is not a Monday) and stamps the outcome at ``RUN#<day>`` in the method's own partition so the dead-man
(``operational.public_brief_qa.check_round_liveness``) can tell a run that decided "off" or "missed" from a run that never happened.
The stamp is written whatever the outcome EXCEPT the committed switch being off — then nothing is due and nothing is
written, exactly as ``public_forecast`` does. A stamp is overwritten by a second run of the same day; it holds counts
and statuses only, never an answer.

NEVER EARLY. With ``ROUND_LIVE`` on, a scheduled or manual live run dated before ``FIRST_ROUND_DAY`` is refused before
any read and writes nothing (``before_first_round_day``), so turning the switches on ahead of the agreed Monday cannot
file a scored round early. A dry run is not affected.

A DRY RUN (``{"mode": "structured_round", "dry_run": true, "today": "YYYY-MM-DD"}``) prepares the round for any
Monday, calls the model when ``invoke`` is allowed, writes NOTHING (no round, no claim, no stamp) and returns counts
only — never the answers. ``today`` without ``dry_run`` is refused before any read: a live round is only ever today's.
The off-Lambda rehearsal is ``scripts/structured_round_shakedown.py``.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from common import structured_prediction_policy as POL

logger = logging.getLogger(__name__)

MODE = "structured_round"
_ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
#: What the door returns from a dry run: the counts, never the round (which holds the answers).
_DRY_KEYS = ("status", "reason", "round_id", "asked", "not_asked", "calls", "input_tokens", "output_tokens", "cost_usd")


def stamp(table: Any, today: str, result: dict) -> bool:
    """``RUN#<day>``: the run's outcome for the dead-man (overwritten by a re-run of the day). Counts and statuses
    only. Fail-soft: a stamp that cannot be written leaves the dead-man to report the gap."""
    row = {
        "pk": POL.PARTITION_PK,
        "sk": POL.run_sk(today),
        "record": "run",
        "run_on": today,
        "status": str(result.get("status") or "unknown"),
        "method_version": POL.METHOD_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    for k in ("reason", "error", "round_id"):
        if result.get(k):
            row[k] = str(result[k])[:300]
    for k in ("asked", "rows_written", "restored"):
        if isinstance(result.get(k), int):
            row[k] = int(result[k])
    try:
        table.put_item(Item=row)
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning("[structured_round_door] run stamp not written for %s: %s", today, type(e).__name__)
        return False


def handle_event(table: Any, event: dict, *, today_fn: Optional[Callable[[], str]] = None, run: Optional[Callable] = None) -> dict:
    """The ``{"mode": "structured_round"}`` door. Never raises. Returns counts and statuses only."""
    from coach import structured_round as SR

    run = run or SR.run
    dry_run = bool(event.get("dry_run"))
    today = event.get("today")
    if today is not None:
        if not dry_run:
            return {"status": "refused", "reason": "today_override_requires_dry_run"}
        if not isinstance(today, str) or not _ISO_DAY.match(today):
            return {"status": "refused", "reason": "malformed_today"}
    if dry_run:
        if today is None:
            return {"status": "refused", "reason": "dry_run_needs_today"}
        out = run(table, today=today, persist=False)
        return {k: out[k] for k in _DRY_KEYS if k in out}
    if today_fn is None:
        from common.pacific_time import pacific_today

        today_fn = pacific_today
    today = today_fn()
    if POL.ROUND_LIVE and (POL.FIRST_ROUND_DAY is None or today < str(POL.FIRST_ROUND_DAY)):
        # The first scored round is FIRST_ROUND_DAY (owner 2026-11-30: enabling the switches must never file an early
        # scored round). Before it nothing is read, filed or stamped; the dead-man judges no Monday before it either.
        logger.info("[structured_round_door] %s: refused, before the first round day %s", today, POL.FIRST_ROUND_DAY)
        return {"status": "refused", "reason": "before_first_round_day"}
    result = run(table, today=today, persist=True)
    if result.get("reason") != "committed_switch_off":  # committed off: nothing is due, nothing is stamped
        stamp(table, today, result)
    logger.info("[structured_round_door] %s: %s", today, {k: result.get(k) for k in ("status", "reason", "asked")})
    return {k: result[k] for k in _DRY_KEYS + ("rows_written", "restored", "error") if k in result}
