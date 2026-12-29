"""mcp/hevy_stretching.py — put the day's stretching session into the lifting routine's Stretching block.

Owner, 2026-12-28: open the workout, lift, reach Stretching, and tap the timer link there or follow the poses with his own
timer. The text goes on that block's routine note, which Hevy shows in the workout and keeps out of the finished one.
A mobility problem is a warning on the commit, never a reason not to have the lifting session.

`refresh` is the other half: a routine already in his Hevy that shows a session he can no longer do gets the new one. Only that
one note is written, on the routine as Hevy holds it now, so his own edits in the app are kept.
"""

from __future__ import annotations

import copy
import logging
from typing import Any, Optional

from common import pacific_time
from training import hevy_compiler
from training.hevy_note_types import MOBILITY_NOTE_HEADING, without_mobility
from training.mobility_routine import from_timer_url

logger = logging.getLogger("hevy_stretching")

_WRITE_RESERVE_SECS = 10.0  # what the guarded write, its readback and the record need


def attach(ir: Any, body: dict[str, Any], args: dict[str, Any], store: bool) -> dict[str, Any]:
    """Add the session to the compiled `body` in place. Returns `{"stretching": …}`, `{"warning": …}` or `{}`."""
    if args.get("stretching") is False or str(ir.target_date) < pacific_time.pacific_today() or not hevy_compiler.has_lifting(body):
        return {}
    try:
        from mcp.tools_mobility import lifting_day_session

        session = lifting_day_session(str(ir.target_date), hevy_compiler.stretching_minutes(body), store)
        hevy_compiler.set_stretching(body, session["hevy_note"], session["minutes"])
        return {"stretching": {k: session[k] for k in ("session_id", "kind", "minutes", "not_known") if k in session}}
    except Exception as e:  # noqa: BLE001 — the lift must reach Hevy whatever happens here
        logger.warning("stretching not added: %s", type(e).__name__)
        return {"warning": f"the stretching session and its timer link were not added ({type(e).__name__}); the lifting is unaffected"}


def refresh(since: str, until: str, barred: frozenset[str], seen: Any = None) -> list[dict[str, Any]]:
    """Every pushed routine whose Stretching note shows a session holding a barred pose gets the day's current session, or
    none when there is none. One row per routine that needed it; a routine he has already done is left alone."""
    from training import routine_repo

    from mcp.hevy_routine_archive import PERFORMED_KEY

    out = []
    for ir in routine_repo.list_by_date_range(since, until, pushed_only=True):
        if PERFORMED_KEY in (getattr(ir, "inputs_snapshot", None) or {}):
            continue
        try:
            done = _rewrite(ir, barred, seen)
        except Exception as e:  # noqa: BLE001 — one routine Hevy will not give us never hides another
            logger.warning("stretching note not refreshed: %s", type(e).__name__)
            done = {"hevy": _old(f"Hevy could not be updated ({type(e).__name__})")}
        if done:
            out.append({"date": ir.target_date, **done})
    return out


def _shown(note: str, barred: frozenset[str]) -> list[str]:
    """The barred poses of the session a note shows, read from its own link. An unreadable link counts as one."""
    try:
        steps = from_timer_url(next((line for line in note.split("\n") if "#r=" in line), "").strip()).steps
    except ValueError:
        return ["a session that could not be read"]
    return sorted({s.name for s in steps if s.pose_id in barred})


def _old(reason: str) -> dict[str, Any]:
    return {"status": "not_updated", "reason": f"{reason}; the Stretching note on Hevy still has the old session"}


def _rewrite(ir: Any, barred: frozenset[str], seen: Any) -> Optional[dict[str, Any]]:
    from training import hevy_write_client as wc, routine_repo

    from mcp import tool_deadlines, tools_mobility

    live = wc.routine_of(wc.get_routine(ir.hevy_routine_id))
    title = str(live.get("title") or "")
    body = hevy_compiler.title_only_update_body(live, title)  # the routine as it stands, in the shape a PUT takes
    hit: list[str] = []
    for ex in hevy_compiler.stretching_blocks(body):
        note = ex.get("notes") or ""
        if MOBILITY_NOTE_HEADING in note:
            hit += _shown(note, barred)
            ex["notes"] = without_mobility(note)
    if not hit:
        return None
    told: dict[str, Any] = {"taken_out": sorted(set(hit)), "session": None}
    try:
        told["session"] = tools_mobility.lifting_day_session(ir.target_date, None, store=True, seen=seen)
    except ValueError:
        pass  # nothing safe is left for that day, so the old one comes off
    session = told["session"]
    if session:
        hevy_compiler.set_stretching(body, session["hevy_note"], session["minutes"])
    if late := tool_deadlines.begin_write("the Hevy note", _WRITE_RESERVE_SECS):
        return {**told, "hevy": _old(late)}
    wanted = copy.deepcopy(live)
    for ex, new in zip(wanted["exercises"], body["routine"]["exercises"]):
        ex["notes"] = new.get("notes")
    try:
        wc.update_title_only(ir.hevy_routine_id, body, live)  # refused if he edited the routine since it was read
    except wc.HevyConflict:
        return {**told, "hevy": _old("the routine was being edited in Hevy")}
    after = wc.routine_of(wc.get_routine(ir.hevy_routine_id))
    differs = wc.title_only_differences(wanted, after)["differs"]
    if differs:
        return {**told, "hevy": _old(f"Hevy did not show the change ({', '.join(differs)})")}
    if ir.hevy_updated_at and str(live.get("updated_at") or "") == str(ir.hevy_updated_at):
        # Hevy held our version, and holds it still but for this note: the next commit must not read our write as his edit
        ir.hevy_updated_at = after.get("updated_at") or ir.hevy_updated_at
        ir.parent_version, ir.version = int(ir.version), int(ir.version) + 1
        routine_repo.put_versioned(ir)
    return {**told, "hevy": {"status": "updated", "routine": title}}
