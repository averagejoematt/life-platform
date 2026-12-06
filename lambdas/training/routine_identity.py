"""routine_identity.py — which Hevy routine a platform routine owns, decided once for both commit paths (#6371, #6381, #6385).

Two paths push a routine to Hevy: the chat commit (`mcp/tools_hevy_routine._action_commit`) and the routine cron
(`operational/hevy_routine_cron_lambda`). Each used to carry its own copy of three decisions, and each copy was wrong
the same way:

  * LINK (#6371). `hevy_write_client.create_routine` is find-or-create by title (#3115): when a routine with the
    rendered title exists, it returns that routine with `linked_existing: True` and writes NOTHING. Neither path read
    the flag, so when two platform routines rendered the same title (fcf63ab4 for 11-15 and 76249c06 for 11-16, both
    committed before either was performed), the second silently adopted the first's Hevy routine — it never reached
    Hevy, and a re-commit of it would have overwritten the other's session. `confirm_link` accepts a title link only
    when the Hevy routine is this routine's own: the id map says so, or (no map row — a POST that landed but whose
    response was lost) Hevy already holds exactly this body. Anything else is `HevyRoutineTaken`, by name.

  * RECORD (#6385). The chat path wrote the routine `active`, then — when the readback did not verify — wrote it
    again at the SAME version as `unverified`; the second write hit the version guard (`RoutineConflict`) and left the
    routine stored `active`. `record_commit` writes once, with the status the readback earned.

  * MAP (#6381). The id-map write's failure was swallowed as "already present" on both paths. `link_id_map` returns
    the outcome as result lines — a repoint is reported, a failure is reported — and never raises past the commit.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger("routine_identity")

#: The status a routine carries once a commit has pushed it but a readback did not show the write (#6385).
UNVERIFIED = "unverified"
#: A routine marked by the #6371 backfill: it pointed at another routine's Hevy routine. Never committed again.
SUPERSEDED = "superseded"


class HevyRoutineTaken(Exception):
    """A create found a Hevy routine with this title that belongs to a DIFFERENT platform routine (#6371)."""

    def __init__(self, routine_id: str, hevy_routine_id: str, title: str, owner: str | None, reason: str):
        self.routine_id = routine_id
        self.hevy_routine_id = hevy_routine_id
        self.title = title
        self.owner = owner
        super().__init__(
            f"Hevy routine {hevy_routine_id} already carries the title {title!r} and is not routine {routine_id}'s "
            f"({reason}). Nothing was written to Hevy. Rename or archive that Hevy routine, or re-draft so the title "
            "renders a new counter, then commit again."
        )


def confirm_link(routine_id: str, resp: dict[str, Any], body: dict[str, Any]) -> None:
    """Accept a `create_routine` response, or raise `HevyRoutineTaken` when it linked someone else's routine (#6371).

    A response without `linked_existing` was a real POST — nothing to check. A linked one is this routine's own when
    the id map's HEVY# row names `routine_id` (an idempotent replay), or when there is no map row and Hevy already holds
    exactly this body (#3115's lost-response replay: the POST landed, the commit died before mapping it)."""
    if not (isinstance(resp, dict) and resp.get("linked_existing")):
        return
    from training import hevy_write_client as wc, routine_repo

    existing = resp.get("routine") or {}
    hevy_id = str(existing.get("id") or "")
    title = str(existing.get("title") or "")
    if hevy_id and resp.get(PENDING_MATCH) == hevy_id:  # #6465: this routine's own pending push minted it
        return
    try:
        owner = routine_repo.lookup_routine_id(hevy_id) if hevy_id else None
    except Exception as e:  # noqa: BLE001 — an unreadable map proves nothing; the content check below still can
        logger.warning(f"id-map read for Hevy {hevy_id} failed ({type(e).__name__}); judging the link by content alone")
        owner = None
    if owner == routine_id:
        return
    if owner:
        raise HevyRoutineTaken(routine_id, hevy_id, title, owner, f"the id map links it to routine {owner}")
    if wc.holds_body(existing, body):
        logger.info(f"routine {routine_id}: unmapped Hevy routine {hevy_id} holds exactly this body — a replay, linking")
        return
    mismatch = wc.content_mismatch(body, existing)
    reason = mismatch[0] if mismatch else "there are no exercises to compare"
    raise HevyRoutineTaken(routine_id, hevy_id, title, None, f"no id-map row and its content differs: {reason}")


#: The `create_once` response key naming the Hevy routine this routine's own pending push minted (#6465).
PENDING_MATCH = "pending_push_match"
#: Clock slack between our `started_at` and Hevy's `created_at` when a lost-response replay matches its routine.
PENDING_CLOCK_SKEW_SECONDS = 120


def _epoch(iso: Any) -> float | None:
    from common.pacific_time import parse_iso_utc  # #1964: THE ISO parser (aware; a tz-less stamp is UTC)

    when = parse_iso_utc(iso)
    return when.timestamp() if when else None


def _pending_reconcile(pending: dict, title: str) -> dict[str, Any] | None:
    """A replay whose earlier POST LANDED and recorded its id (the commit died after the POST): the routine, read by id
    — no title walk, no POST. None when the row has no id, or Hevy no longer holds that routine under this title (a
    404, or it was renamed — archived — since: that one is not this push's to adopt)."""
    from training import hevy_write_client as wc

    hevy_id = str(pending.get("created_hevy_routine_id") or "")
    if not hevy_id:
        return None
    try:
        rt = wc.routine_of(wc.get_routine(hevy_id))
    except Exception as e:  # noqa: BLE001 — unreadable: the strict title walk below still decides
        logger.warning(f"pending push names Hevy {hevy_id} but it could not be read ({type(e).__name__}: {e})")
        return None
    if not rt or " ".join(str(rt.get("title") or "").split()).lower() != " ".join(str(title or "").split()).lower():
        return None
    return {"routine": rt, "linked_existing": True, PENDING_MATCH: hevy_id}


def create_once(routine_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Create this routine's Hevy routine at most once, across replays (#6465) — then `confirm_link` (#6371).

    Hevy has no idempotency key, and the title lookup alone (#3115) is a read of a list that grows. So BEFORE the POST a
    pending-push row (`routine_repo.put_pending_push`: the intended title, a hash of the body, `started_at`) is written
    by compare-and-set, and the POST's id is added when it returns. A replay reads the row first:
      * it names a routine Hevy still holds under this title → linked by id, nothing written;
      * it names none (the response was lost) → the title walk runs STRICT (a lookup that cannot finish refuses rather
        than POSTs) and a match created at/after `started_at` is this push's own, whatever its body;
      * no row → the ordinary fail-soft find-or-create.
    A concurrent commit of the same routine loses the compare-and-set and refuses (`HevyRetryable`) instead of POSTing
    a second routine. The ledger itself fails OPEN (`mcp/idempotency.py`'s rule): an unreadable or unwritable row
    leaves the push exactly as guarded as it was before #6465 — never blocked."""
    from training import hevy_write_client as wc, routine_repo

    title = str(((body or {}).get("routine") or {}).get("title") or "")
    try:
        pending = routine_repo.read_pending_push(routine_id)
    except Exception as e:  # noqa: BLE001 — fail open
        logger.warning(f"pending-push read for {routine_id} failed ({type(e).__name__}: {e}); pushing without it")
        pending = None
    if pending and (resp := _pending_reconcile(pending, title)):
        confirm_link(routine_id, resp, body)
        return resp
    unlanded = pending is not None and not pending.get("created_hevy_routine_id")  # an earlier POST may have landed unseen
    row, claimed = _claim_pending(routine_id, title, body, pending, unlanded)
    try:
        # an unlanded replay looks first, STRICT: a lookup that cannot finish refuses (HevyRetryable) rather than POSTs
        found = wc.find_routine_by_title(title, strict=True) if unlanded else None
        resp = {"routine": found, "linked_existing": True} if found else wc.create_routine(body)
    except wc.HevyOrphanCreated as e:
        if claimed:
            _land_pending(routine_id, row, str(e.hevy_routine_id or ""))
        raise
    rt = wc.routine_of(resp)
    if resp.get("linked_existing") and unlanded:
        created, started = _epoch(rt.get("created_at")), _epoch(row["started_at"])
        if created is not None and started is not None and created >= started - PENDING_CLOCK_SKEW_SECONDS:
            resp[PENDING_MATCH] = str(rt.get("id") or "")
    if claimed and rt.get("id") and (not resp.get("linked_existing") or resp.get(PENDING_MATCH)):
        _land_pending(routine_id, row, str(rt["id"]))  # never a title link to a routine this push did not mint
    confirm_link(routine_id, resp, body)
    return resp


def _claim_pending(routine_id: str, title: str, body: dict, pending: dict | None, unlanded: bool) -> tuple[dict, bool]:
    """Write the pending row, compare-and-set on the `attempt_at` that was read. `started_at` is the FIRST attempt of
    an unlanded series (any of them may have landed), else now. `(row, False)` when the ledger is unavailable (fail
    open); a lost race raises `HevyRetryable` — another commit of this routine is pushing it right now."""
    import hashlib
    import json

    from training import hevy_write_client as wc, routine_repo

    now = datetime.now(timezone.utc).isoformat()
    row = {
        "title": title,
        "body_hash": hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16],
        "started_at": str(pending.get("started_at") or now) if (pending and unlanded) else now,
        "attempt_at": now,
    }
    try:
        routine_repo.put_pending_push(routine_id, row, str(pending.get("attempt_at") or "") if pending else None)
        return row, True
    except routine_repo.RoutineConflict as e:
        raise wc.HevyRetryable(f"{e} — nothing was written to Hevy; re-run the commit in a minute") from e
    except Exception as e:  # noqa: BLE001 — fail open
        logger.warning(f"pending-push write for {routine_id} failed ({type(e).__name__}: {e}); pushing without it")
        return row, False


def _land_pending(routine_id: str, row: dict, hevy_id: str) -> None:
    """Add the POST's Hevy id to the pending row, so a replay after a later failure links by id."""
    from training import routine_repo

    if not hevy_id:
        return
    try:
        routine_repo.put_pending_push(routine_id, {**row, "created_hevy_routine_id": hevy_id}, row["attempt_at"])
    except Exception as e:  # noqa: BLE001 — the title walk still finds it on a replay
        logger.warning(f"pending-push landing for {routine_id} (Hevy {hevy_id}) failed ({type(e).__name__}: {e})")


def superseded_refusal(ir: Any) -> str | None:
    """Why this routine may not be committed, or None. A superseded routine (#6371) shares a Hevy routine with the
    routine that owns it; committing it would overwrite that routine's session on his phone."""
    if getattr(ir, "status", None) == SUPERSEDED:
        return (
            f"routine {ir.routine_id} is superseded (#6371): its Hevy link {ir.hevy_routine_id} belongs to another routine. "
            "Re-draft the session to get a new routine, then commit that."
        )
    return None


def link_id_map(routine_id: str, hevy_routine_id: str | None, committed_at: str | None) -> list[str]:
    """Write the id map and say what happened, as result lines (#6381). Empty when the map already said this.

    Never raises: the routine is already in Hevy and stored when this runs, so a failure here is REPORTED in the commit
    result (adherence cannot find a workout's routine by its Hevy id without this row) — not swallowed, not fatal."""
    if not hevy_routine_id:
        return []
    from training import routine_repo

    try:
        res = routine_repo.upsert_id_map(routine_id, hevy_routine_id, committed_at)
    except Exception as e:  # noqa: BLE001 — the result names it; the commit itself landed
        logger.error(f"id-map write FAILED for routine {routine_id} / Hevy {hevy_routine_id}: {type(e).__name__}: {e}")
        return [
            f"id-map write FAILED ({type(e).__name__}: {e}) — adherence cannot resolve Hevy routine {hevy_routine_id} "
            f"to routine {routine_id} until it is re-linked (re-run the commit)."
        ]
    if (res or {}).get("status") == "repointed":
        return [f"id map: Hevy routine {hevy_routine_id} now names routine {routine_id} (was {res.get('previous_routine_id')})."]
    return []


def record_commit(ir: Any, status: str) -> list[str]:
    """Persist a pushed routine ONCE, with the status its commit earned, then link the id map (#6385, #6381).

    `status` is "active" for a write the readback verified (or a path that does not read back), `unverified` for one it
    did not. The version is bumped here and written once — the old second write at the same version is what raised
    `RoutineConflict` after the routine was already stored active. Returns the id-map result lines."""
    from training import routine_repo

    ir.hevy_pushed_at = datetime.now(timezone.utc).isoformat()
    ir.status = status
    ir.parent_version = int(ir.version)
    ir.version = int(ir.version) + 1
    routine_repo.put_versioned(ir)
    return link_id_map(ir.routine_id, ir.hevy_routine_id, ir.hevy_pushed_at)
