"""training/cardio_reason.py — the engine's OWN reason for the day's cardio block, as one structured field (#6503).

WHY THIS EXISTS
  On 2026-12-02 the plan card told the owner there was no cardio block "because the lifting already takes the session
  cap". The engine's actual reason, on the draft's rationale, was a short night: the week's hard dose was dropped under
  a strained recovery read. The reason only existed as a free-text rationale line mixed with the walking ledger, so the
  chat inferred one of its own. This module names the decision once: `kind` (a closed set, `KINDS`) and `line` (the
  plain sentence the chat says VERBATIM, never re-derives). `live_program.cardio_fit` records it where it decides;
  `draft_standing_constraint.cardio_block` carries it on the pick (the draft payload and the routine's
  `inputs_snapshot.cardio_pick.reason`); `plan_next_session` serves it on stage 2 (`of_routine`).

Pure: no I/O, no clock. The lines never carry a deload word (owner ruling 2, 2026-11-30: deloads are owner-only, no
proposals) and never an engine internal (a gate, a critic, a tripwire id).
"""

from __future__ import annotations

from typing import Any, Optional

SERVED = "served"
DROPPED_STRAINED = "dropped_strained"  # a strained recovery read: red readiness or a short night
DROPPED_FATIGUE = "dropped_fatigue"  # the fatigue model's own action (never worded as a deload)
DROPPED_CARDIO_STRAIN = "dropped_cardio_strain"  # hard cardio is itself this week's strain signal
STOP_LINE = "stop_line"  # a stop line is flagged: no hard work until it is reviewed
HEAVY_LOWER_GUARD = "heavy_lower_guard"  # never on the heavy lower day or the session before it
OWNER_OFF = "owner_off"  # his setting: hard_conditioning_doses 0
NOT_HOST_DAY = "not_host_day"  # the week's dose sits on another morning
NO_EASY_BLOCK = "no_easy_block"  # a gym block exists only for the week's hard dose
TIME_CAP = "time_cap"  # the shared session cap leaves too few minutes after lifting
NO_MACHINE = "no_machine"  # no machine the gym has fits the pick
NOT_DRAFTED = "not_drafted"  # stage 1: the decision is made by the draft, not here
UNKNOWN = "unknown"  # the pick failed, or a routine written before this field existed carries no reason
KINDS = (
    SERVED,
    DROPPED_STRAINED,
    DROPPED_FATIGUE,
    DROPPED_CARDIO_STRAIN,
    STOP_LINE,
    HEAVY_LOWER_GUARD,
    OWNER_OFF,
    NOT_HOST_DAY,
    NO_EASY_BLOCK,
    TIME_CAP,
    NO_MACHINE,
    NOT_DRAFTED,
    UNKNOWN,
)
SOURCE = "training.cardio_reason (#6503): the engine's own cardio decision — say `line` verbatim, never infer a reason"
FIELD_PATH = "inputs_snapshot.cardio_pick.reason"


def _role_words(role: Any) -> str:
    return str(role or "another morning").replace("_", " ").replace("shoulders arms", "shoulders + arms")


def _strained_cause(strain: Any, state: Any) -> str:
    sig = set(strain or [])
    parts = [w for k, w in (("sleep", "a short night"), ("readiness", "red readiness")) if k in sig]
    if parts:
        return " and ".join(parts)
    return "the recovery read is strained" if state in ("strained", "overreached") else "recovery signals are down"


def dropped_line(kind: str, live: Optional[dict[str, Any]] = None, **detail: Any) -> str:
    """The owner-facing sentence for a dropped block of `kind` (`live` is `live_program.cardio_context`'s dict)."""
    lv = live or {}
    if kind == DROPPED_STRAINED:
        return (
            f"No cardio block today: {_strained_cause(lv.get('strain'), lv.get('state'))}, so this week's hard cardio is "
            "dropped rather than served easy."
        )
    if kind == DROPPED_FATIGUE:
        return "No cardio block today: this week's fatigue signals are up, so the hard cardio is dropped rather than served easy."
    if kind == DROPPED_CARDIO_STRAIN:
        return "No cardio block today: hard cardio is itself one of this week's strain signals, so it is dropped."
    if kind == STOP_LINE:
        return "No cardio block today: a stop line is flagged, so no hard work until it is reviewed."
    if kind == HEAVY_LOWER_GUARD:
        return "No cardio block today: the week's hard cardio never sits on the heavy lower day or the session before it."
    if kind == OWNER_OFF:
        return "No cardio block today: your setting trades this week's hard cardio for lifting minutes."
    if kind == NOT_HOST_DAY:
        return f"No cardio block today: this week's hard cardio sits on the {_role_words(detail.get('host'))} session."
    if kind == NO_EASY_BLOCK:
        return "No cardio block today: the gym block is only for the week's hard cardio, and free minutes are never filled with cardio."
    if kind == TIME_CAP:
        return (
            f"No cardio block today: the {detail.get('cap')}-minute session cap leaves {detail.get('room')} minutes after lifting, "
            "too few for a block."
        )
    if kind == NO_MACHINE:
        return "No cardio block today: no cardio machine the gym has fits the block."
    return "The engine's reason for today's cardio could not be read."


def make(kind: str, line: str, **detail: Any) -> dict[str, Any]:
    """`{kind, line, appended, source}` plus any detail (minutes, machine, host, cap, room). `kind` outside KINDS raises."""
    if kind not in KINDS:
        raise ValueError(f"not a cardio reason kind: {kind!r}")
    return {"kind": kind, "line": line, "appended": kind == SERVED, **{k: v for k, v in detail.items() if v is not None}, "source": SOURCE}


def dropped(kind: str, live: Optional[dict[str, Any]] = None, **detail: Any) -> dict[str, Any]:
    return make(kind, dropped_line(kind, live, **detail), **detail)


def served(kind: str, minutes: Any, machine: Any, capped_from: Any = None) -> dict[str, Any]:
    """A served block: what it is, in plain words (the card's cardio line carries the rest)."""
    words = str(machine or "cardio machine").replace("_", " ")
    line = f"Cardio today: {minutes} min {kind} on the {words}."
    if capped_from is not None:
        line = line[:-1] + f" (trimmed from {capped_from} min to fit the session cap)."
    return make(SERVED, line, minutes=minutes, machine=machine, block_kind=kind, capped_from=capped_from)


def unknown(detail: str) -> dict[str, Any]:
    return make(UNKNOWN, dropped_line(UNKNOWN), detail=detail)


def not_drafted() -> dict[str, Any]:
    return make(
        NOT_DRAFTED,
        "Stage 1 makes no cardio decision: the draft does. Read `cardio_block.reason` from manage_hevy_routine draft "
        "(or stage 2 with the routine id); `recent_aerobic.cardio_pick` is only the menu's starting pick.",
    )


def of_pick(pick: Any) -> dict[str, Any]:
    """The reason a stored pick carries; a pick written before #6503 says it carries none (never a guessed reason)."""
    p = pick if isinstance(pick, dict) else {}
    r = p.get("reason")
    if isinstance(r, dict) and r.get("kind") in KINDS:
        return r
    if p.get("state") == "live_dropped":
        return unknown("a dropped block written before #6503: its reason is the routine's rationale line, quoted, never re-worded")
    return unknown("no structured cardio reason on this routine")


def of_routine(ir: Any) -> Optional[dict[str, Any]]:
    """Stage 2's field: the routine's own stored reason (`FIELD_PATH`), or None for no routine."""
    if ir is None:
        return None
    snap = getattr(ir, "inputs_snapshot", None) or {}
    return of_pick(snap.get("cardio_pick"))
