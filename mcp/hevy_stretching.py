"""mcp/hevy_stretching.py — put the day's stretching session into the lifting routine's Stretching block.

Owner, 2026-12-28: open the workout, lift, reach Stretching, and tap the timer link there or follow the poses with his own
timer. The text goes on that block's routine note, which Hevy shows in the workout and keeps out of the finished one.
A mobility problem is a warning on the commit, never a reason not to have the lifting session.
"""

from __future__ import annotations

import logging
from typing import Any

from common import pacific_time
from training import hevy_compiler

logger = logging.getLogger("hevy_stretching")


def attach(ir: Any, body: dict[str, Any], args: dict[str, Any], store: bool) -> dict[str, Any]:
    """Add the session to the compiled `body` in place. Returns `{"stretching": …}`, `{"warning": …}` or `{}`."""
    if args.get("stretching") is False or str(ir.target_date) < pacific_time.pacific_today() or not hevy_compiler.has_lifting(body):
        return {}
    try:
        from mcp.tools_mobility import lifting_day_session

        session = lifting_day_session(str(ir.target_date), hevy_compiler.stretching_minutes(body), store)
        hevy_compiler.set_stretching(body, session["hevy_note"], session["minutes"])
        return {"stretching": {k: session[k] for k in ("session_id", "kind", "minutes")}}
    except Exception as e:  # noqa: BLE001 — the lift must reach Hevy whatever happens here
        logger.warning("stretching not added: %s", type(e).__name__)
        return {"warning": f"the stretching session and its timer link were not added ({type(e).__name__}); the lifting is unaffected"}
