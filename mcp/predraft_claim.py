"""predraft_claim.py — one nightly pre-draft run at a time per target date (#6334).

WHY THIS EXISTS
  Two starts drafted the same target date at once on 2026-11-17, -18, -19 and -21: the 19:00 PT schedule
  (03:00:04Z) and, 11 s later, the Hevy poller's ingest trigger (`mcp/predraft_ingest.py`, #5795) for the
  session he had just finished. Both versioned the same routines, the slower lost on `RoutineConflict:
  VERSION#… already exists`, and the scheduled run logged `outcome=failed`, so the dead-man read a crash on a
  night the draft was fine. The issue named an EventBridge at-least-once duplicate as the likely cause; the
  14-night log read (PR body) found none — every second start was the ingest trigger. Both shapes are closed here.

THE CLAIM
  Every start that runs `nightly_predraft.run` takes a claim on its target date in the shared claim ledger
  (`mcp.idempotency`, scope `nightly_predraft`, key = the target date) BEFORE the sweep or any draft write, and
  releases it when the run ends, whatever the outcome. The claim records which START holds it:
    * `scheduled` — the 19:00 PT schedule (`lambda_entry` with no `target_date`);
    * `on_demand` — `lambda_entry` with an explicit `target_date`;
    * `hevy_ingest:<key>` — an ingest-triggered start, keyed on the workout ids that triggered it.
  A start that finds the claim held by:
    * the SAME start (an at-least-once redelivery of one event) exits `duplicate` at once — no sweep, no draft,
      no legs, no dead-man datapoint (the holder emits it);
    * a DIFFERENT start waits for the holder to release (up to `WAIT_S`), then runs on fresh reads: the ingest
      run after the scheduled one is exactly the run #5795 exists for (it archives a draft of the slot just
      performed and drafts the next), and a scheduled run after an ingest one still answers for the night.
      Still held at the end of the wait → `duplicate`.
  A holder that died without releasing (a Lambda killed at its timeout) is taken over once its claim is older
  than `WINDOW_S`, which is longer than the warmer's own timeout — so a crashed run never blocks the night.

FAILS OPEN — the ledger's contract (`mcp/idempotency.py`): an unreadable or unwritable ledger runs the start
unguarded (`claim.state = unguarded`), i.e. exactly what happened before this module. A lost night is worse than
the rare interleave this degrades to, and the interleave is still caught by `put_versioned`'s conditional write.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable

logger = logging.getLogger("nightly_predraft")

SCOPE = "nightly_predraft"
"""The claim-ledger scope: the row is `USER#…#MCP_IDEMPOTENCY` / `nightly_predraft#<target date>`."""
DUPLICATE = "duplicate"
"""The outcome of a start that did not run. Not an honest-terminal outcome: it emits no dead-man datapoint."""
SCHEDULED, ON_DEMAND, INGEST_PREFIX = "scheduled", "on_demand", "hevy_ingest"

WARMER_TIMEOUT_S = 300
"""`life-platform-mcp-warmer`'s `timeout_seconds` (cdk/stacks/mcp_stack.py) — pinned equal by the #6334 test."""
WINDOW_S = WARMER_TIMEOUT_S + 60
"""A claim older than this is a dead holder's (Lambda killed it at the timeout) and is taken over."""
WAIT_S = 120
"""How long a different start waits for the holder: a full run took 13–70 s over 2026-11-16 → 11-30."""
POLL_S = 5
TTL_DAYS = 2
"""The row is ops state for one night; DynamoDB expires it (a released row is re-stamped at 1 day)."""


def _default_table() -> Any:
    from mcp.config import table

    return table


def ingest_start(workout_ids: list[str]) -> str:
    """The start key of an ingest-triggered run — one per set of triggering workouts, so a redelivered invoke is a
    duplicate and a later poll's different workout is a different start."""
    from mcp import idempotency

    return f"{INGEST_PREFIX}:{idempotency.content_key(sorted(str(i) for i in workout_ids or []))}"


def take(
    target_date: str,
    start: str,
    *,
    table: Any = None,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    """Claim `target_date` for this `start`. Returns `{"state": "claimed" | "unguarded" | "duplicate", ...}`.

    `claimed` → run, then `release`. `unguarded` → run (the ledger failed open; nothing to release).
    `duplicate` → do not run; `held_by` names the holder's start and `reason` says why. Never raises."""
    from mcp import idempotency

    clock = clock or (lambda: datetime.now(timezone.utc))
    sleep = sleep or time.sleep
    try:
        table = table if table is not None else _default_table()
    except Exception as e:  # noqa: BLE001 — fail open, as the ledger does
        return {"state": "unguarded", "start": start, "error": f"{type(e).__name__}: {e}"[:200]}
    waited = 0.0
    while True:
        now = clock()
        payload = {"target_date": target_date, "start": start, "started_at": now.isoformat()}
        res = idempotency.claim(table, SCOPE, target_date, payload=payload, window_seconds=WINDOW_S, ttl_days=TTL_DAYS, now=now)
        if res["claimed"]:
            state = "unguarded" if res.get("degraded") else "claimed"
            return {"state": state, "start": start, "waited_s": int(waited)}
        held_by = str(((res.get("first") or {}).get("payload") or {}).get("start") or "unknown")
        if held_by == start:
            reason = f"the same start ({start}) is already running for {target_date} — a redelivered event"
            return {"state": DUPLICATE, "start": start, "held_by": held_by, "waited_s": int(waited), "reason": reason}
        if waited >= WAIT_S:
            reason = f"{held_by} still held {target_date} after {int(waited)} s — this start did not run"
            return {"state": DUPLICATE, "start": start, "held_by": held_by, "waited_s": int(waited), "reason": reason}
        logger.info("nightly predraft: %s waits for %s to finish %s (%d s so far)", start, held_by, target_date, int(waited))
        sleep(POLL_S)
        waited += POLL_S


def release(target_date: str, claim: dict[str, Any], *, table: Any = None) -> None:
    """Hand the claim back once the run is over (any outcome). Only a claim this start actually won is released —
    an unguarded or duplicate start never touches another run's row. Never raises."""
    if (claim or {}).get("state") != "claimed":
        return
    from mcp import idempotency

    try:
        idempotency.release(table if table is not None else _default_table(), SCOPE, target_date)
    except Exception as e:  # noqa: BLE001 — a held claim expires at WINDOW_S; a later start then takes it over
        logger.warning("nightly predraft: the claim on %s was not released (%s)", target_date, type(e).__name__)


def duplicate_result(target_date: str, claim: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """The run record of a start that did not run — the same keys the summary line reads."""
    return {"job": SCOPE, "target_date": target_date, "outcome": DUPLICATE, "reason": claim.get("reason"), "claim": claim, **extra}
