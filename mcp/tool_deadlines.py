"""tool_deadlines.py — each MCP tool call's deadline, and the one write a deadline may never cut (#6464).

WHY PER TOOL. Until #6464 every tool shared one 30 s soft timeout (`mcp.handler`, R6). The heavy
training calls ran at ~80% of it — 14 days to 2026-12-06 (`LifePlatform/MCP::ToolDuration`, joined
to each call's action through the MCP log): `manage_hevy_routine commit` p90 24.8 s, `draft` p90
30.0 s with 5 timeouts, `draft_custom` p90 23.9 s, `plan_next_session` stage 1 p90 23.6 s and stage
2 p90 25.2 s; 30 days: 16 `plan_next_session` timeouts. Stage 2's own write deadline sat 4 s under
that cap, so the critics' model step was not started (or its replies not stored) on 33 of the 37
routines stage 2 ran on (the routine versions' `critics.model_ran`; 1 more was a paused budget
tier). Every read tool still fits in 30 s with room, so they keep it; only the calls named in
`LONG_ACTIONS` get `LONG_SECS`.

WHY 50 s AND NOT MORE. The Lambda's own timeout is 300 s (`cdk/stacks/mcp_stack.py`), so the
server is not the bound — the CLIENT is. The local bridge (`mcp_bridge.py`) invokes the Lambda with
a default boto3 client, whose read timeout is 60 s and whose retry mode re-invokes on that timeout
(docs/RUNBOOK.md, #2860 — a re-invoked commit is a second Hevy write). No client-side limit for the
remote claude.ai connector is documented in this repo; the MCP SDK's default request timeout is also
60 s (stated from the SDK, not measured here). 50 s stays under 60 s with room for a cold start and
the response's trip back.

THE WRITE A DEADLINE MAY NEVER CUT. The handler stops waiting at the deadline and returns; the
Lambda then freezes, so whatever the worker had not done never happens (#5313). For a Hevy commit
that is a routine in Hevy with no record of it here — the next commit POSTs a second one. So the
commit asks `begin_write(reserve)` immediately before its first Hevy call:
  * past the point where `reserve` seconds are left (or after the handler has given up), it is
    REFUSED and nothing is sent — the caller is told so and may simply run it again;
  * otherwise the call is marked as writing, and from then on the handler, at the deadline, waits
    for the tool to finish (up to `WRITE_GRACE_SECS`, inside the Lambda's 300 s) instead of cutting.
The check and the mark share one lock with the handler's give-up, so there is no instant between
them in which the handler can cut. Outside a handler call (the cron, the nightly job, tests) there
is no deadline: `remaining_secs()` is None and `begin_write` always proceeds.
"""

from __future__ import annotations

import threading
import time
from contextvars import ContextVar
from typing import Any, Callable

# The shared default — every tool not named below. `mcp.handler.TOOL_TIMEOUT_SECS` re-exports it.
DEFAULT_SECS = 30.0
# The heavy training calls (module docstring).
LONG_SECS = 50.0
# tool -> the actions that get LONG_SECS; None = every call of that tool.
LONG_ACTIONS: dict[str, frozenset[str] | None] = {
    "plan_next_session": None,  # stage 1 (the read set) and stage 2 (the critics) alike
    "manage_hevy_routine": frozenset({"commit", "draft", "draft_custom"}),
}
# Once a tool has started a write it must not be cut inside, the handler waits this much longer for it. 50 + 60 = 110 s,
# well inside the Lambda's 300 s; it can outlast the bridge's 60 s read timeout, and that is the trade: a late answer
# (the commit landed AND was recorded) over a cut one (in Hevy, not recorded, re-POSTed by the next commit).
WRITE_GRACE_SECS = 60.0
# What the Hevy commit needs after `begin_write` to land AND be recorded: the bounded title lookup before a first
# POST (`hevy_write_client.FIND_MAX_PAGES` throttled pages), the write, the readback, the id map + versioned record.
# A commit that reaches its write with less than this left is refused, unsent, rather than started and cut.
HEVY_COMMIT_RESERVE_SECS = 20.0
# The share of a tool's deadline its ToolDuration p90 may reach before `mcp-tool-duration-*` alarms
# (cdk/stacks/mcp_stack.py carries the thresholds as literals; tests/test_tool_deadlines_6464.py holds them equal).
ALARM_FRACTION = 0.6


def deadline_secs(name: str, arguments: dict[str, Any] | None) -> float:
    """The deadline for one call of tool `name` with `arguments`."""
    if name not in LONG_ACTIONS:
        return DEFAULT_SECS
    actions = LONG_ACTIONS[name]
    if actions is None or (arguments or {}).get("action") in actions:
        return LONG_SECS
    return DEFAULT_SECS


def long_tools() -> tuple[str, ...]:
    """The tools any of whose calls can get LONG_SECS — the ones `mcp-tool-duration-*` watches."""
    return tuple(sorted(LONG_ACTIONS))


class CallDeadline:
    """One handler call's clock, shared by the handler's thread and the tool's worker thread."""

    def __init__(self, secs: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.secs = float(secs)
        self._clock = clock
        self._t0 = clock()
        self._lock = threading.Lock()
        self.writing: str | None = None  # what the tool said it is writing, once it has started
        self.abandoned = False  # the handler gave up: nothing may start after this

    def remaining(self) -> float:
        return self.secs - (self._clock() - self._t0)

    def begin_write(self, what: str, reserve: float) -> str | None:
        """None = go (the call is now marked writing); else the refusal sentence — and NOTHING may be sent."""
        with self._lock:
            left = self.remaining()
            if self.abandoned or left < reserve:
                return (
                    f"NOT STARTED — {what} was not begun: {max(0.0, left):.1f}s of this call's {self.secs:.0f}s deadline were left, "
                    f"under the {reserve:.0f}s it needs to finish and be recorded. Nothing was sent. Run it again."
                )
            self.writing = what
            return None

    def give_up(self) -> str | None:
        """The handler, at the deadline: None = cut the call (and nothing may start now); else what is being written."""
        with self._lock:
            if self.writing is None:
                self.abandoned = True
            return self.writing


_CALL: ContextVar[CallDeadline | None] = ContextVar("mcp_call_deadline", default=None)


def run_under(call: CallDeadline, fn: Callable[[Any], Any], arguments: Any) -> Any:
    """Run `fn(arguments)` in the worker thread with `call` as its deadline (ContextVars do not cross into a pool)."""
    token = _CALL.set(call)
    try:
        return fn(arguments)
    finally:
        _CALL.reset(token)


def remaining_secs() -> float | None:
    """Seconds left before this handler call's deadline; None outside one (cron, nightly job, tests)."""
    call = _CALL.get()
    return None if call is None else call.remaining()


def begin_write(what: str, reserve: float) -> str | None:
    """Ask, immediately before a write the deadline must never cut, whether it may start (CallDeadline.begin_write)."""
    call = _CALL.get()
    return None if call is None else call.begin_write(what, reserve)
