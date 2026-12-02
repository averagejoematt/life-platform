"""chat_safety.py — the chat's draft (`manage_hevy_routine draft_custom`) gets the engine draft's safety pass (#6460).

The engine's draft runs, under an approved exercise library, the live pain pass (hold / route by joint, the isolation cap, the
assess and stop lines), the 'If taken' fallback lines, the session block with the recovery branches stored beside it, and the
note pass (no in-session step, one effort, the phone-line caps). Every committed routine since 11-22 came from the chat and
got none of it (the 2026-11-30 Hevy workflows review). This is the MCP side: the reads, the fail-soft wrapping and the
record. Every rule is the engine's, reached through `training.live_custom` and `mcp.tools_hevy_routine._apply_recovery_adaptation`
(the engine draft's own block-and-branches step); nothing is copied.

What the chat says: `safety_pass.say` — one line naming what the pass held, swapped, dropped, capped or added. A safety change
to an authored lift is never silent.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

SNAPSHOT_KEY = "safety_pass"


def _workouts(target_date: str) -> list[dict[str, Any]] | None:
    """The engine's pain-note record: every Hevy row since the block start (`plan_hevy_windows._block_workouts`, the read the
    slot tags already made in this call — memoized)."""
    from mcp.plan_hevy_windows import _block_workouts

    return _block_workouts(target_date)


def plan_safety(ir: Any, catalog: dict[str, Any], history: dict[str, list] | None, workouts_reader=None) -> dict[str, Any]:
    """`live_custom.plan` on the drafted blocks, IN PLACE, fail-soft: a failed pass is named on the record and the draft is kept
    as authored (the step strip and the rest still run at the end)."""
    try:
        from training import live_custom

        workouts = (workouts_reader or _workouts)(str(ir.target_date))
        record = live_custom.plan(ir, catalog, workouts, history)
    except Exception as e:  # noqa: BLE001 — named on the draft, never a lost draft
        logger.warning(f"draft_custom: live safety pass failed ({type(e).__name__}: {e}); lifts as authored")
        record = {"mode": "failed", "error": f"{type(e).__name__}: {e}"[:200], "lines": [], "say": [], "rx": None}
    ir.inputs_snapshot[SNAPSHOT_KEY] = {k: v for k, v in record.items() if k != "rx"}
    return record


def custom_fallbacks(ir: Any, catalog: dict[str, Any], safety: dict[str, Any]) -> dict[str, list[str]] | None:
    """The 'If taken' names per block (`live_custom.fallbacks`) when the engine's switch renders them (live), else None; the
    record rides `inputs_snapshot.note_fallbacks` as the engine draft's does. Fail-soft."""
    try:
        from training import live_custom

        fb = live_custom.fallbacks(list(ir.exercises or []), catalog)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"draft_custom: fallback names failed ({type(e).__name__}: {e}); no 'If taken' line")
        fb = {"render": False, "state": "failed", "error": f"{type(e).__name__}: {e}"[:200], "by_key": {}}
    ir.inputs_snapshot["note_fallbacks"] = fb
    safety["fallbacks_render"] = bool(fb.get("render"))
    return fb["by_key"] if fb.get("render") else None


def _recovery(ir: Any, context_reader=None) -> dict[str, Any]:
    """The engine draft's own step (`tools_hevy_routine._apply_recovery_adaptation`): the session block on exercise 1 and the
    GREEN/YELLOW/RED branches stored on `inputs_snapshot.recovery_branches`, over the same training-context and protein reads.
    The standing-constraint gate it can also take retired with R2 (2026-10-27), so none is passed. A failure still places the
    block (`session_block.place_on_first`) and is named."""
    from training import session_block

    from mcp import tools_hevy_routine as th

    try:
        from mcp.draft_standing_constraint import green_withheld_reason, protein_tripwire

        ctx = (context_reader or th._gather_training_context)(str(ir.target_date))
        withheld = green_withheld_reason(protein_tripwire(str(ir.target_date)))
        structured = th._apply_recovery_adaptation(ir, ctx, None, None, withheld)
        return {"stored": bool(structured), "branched_lifts": list((structured or {}).get("exercises", {}).keys())}
    except Exception as e:  # noqa: BLE001
        logger.warning(f"draft_custom: recovery branches failed ({type(e).__name__}: {e}); block placed without them")
        session_block.place_on_first(ir)
        return {"stored": False, "error": f"{type(e).__name__}: {e}"[:200]}


def _step_lines(ir: Any) -> int:
    from training import hevy_note_grammar as g

    return sum(1 for b in ir.exercises or [] for ln in str(b.notes or "").split("\n") if g.is_in_session_step(ln))


def _fallback_lines(ir: Any) -> int:
    from training import hevy_note_grammar as g

    return sum(1 for b in ir.exercises or [] for ln in str(b.notes or "").split("\n") if g.FALLBACK_RE.match(ln.strip()))


def finish_safety(ir: Any, safety: dict[str, Any], context_reader=None) -> dict[str, Any]:
    """The last draft_custom pass, IN PLACE: the session block and the recovery branches (`_recovery`), then the note half of
    the live pass (`live_custom.finish`). Returns the `safety_pass` summary — the one line the chat says — and stores it."""
    from training import live_custom

    recovery = _recovery(ir, context_reader)
    before = _step_lines(ir)
    try:
        ir.rationale.extend(live_custom.finish(ir, safety.get("rx")))
    except Exception as e:  # noqa: BLE001
        logger.warning(f"draft_custom: live note pass failed ({type(e).__name__}: {e}); notes as composed")
        safety["note_pass_error"] = f"{type(e).__name__}: {e}"[:200]
    removed = before - _step_lines(ir)
    out = live_custom.summary({**safety, "fallback_lines": _fallback_lines(ir)}, removed) | {"recovery_branches": recovery}
    if safety.get("error") or safety.get("note_pass_error"):
        out["error"] = safety.get("error") or safety.get("note_pass_error")
    ir.inputs_snapshot[SNAPSHOT_KEY] = {**(ir.inputs_snapshot.get(SNAPSHOT_KEY) or {}), **out}
    return out
