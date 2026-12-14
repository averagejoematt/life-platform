"""Small pure helpers split out of `mcp/tools_plan.py` to keep it under the 1000-line
module-size ceiling (tests/test_module_size_guard.py) after #4104 + #4105 landed together.
`tools_plan` re-imports every name, so callers and behaviour are unchanged."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from mcp import plan_call_scope

logger = logging.getLogger(__name__)


def _safe(fn, *a, **kw):
    """Call a tool defensively — a reader that fails yields None, never a default. (Moved from tools_plan, #4161.)"""
    try:
        return fn(*a, **kw)
    except Exception:  # noqa: BLE001
        return None


def _union_evidence_rows(performed: list[dict[str, Any]], draft: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Performed movements UNION the draft's, keyed by template id (#4051).

    The draft row wins where it has something to say — it carries the anchor-lift trend the
    performed set does not compute — but it never overwrites a performed value with an
    absent one, which is how a dark per-movement read (`pain_flag_any: None`) used to erase
    a flag the batch read found.
    """
    out: dict[str, dict[str, Any]] = {}
    for r in performed or []:
        out[str(r.get("template_id") or r.get("label") or "")] = dict(r)
    for r in draft or []:
        key = str(r.get("template_id") or r.get("label") or "")
        merged = dict(out.get(key) or {})
        for k, v in r.items():
            if v not in (None, [], "", {}) or k not in merged:
                merged[k] = v
        out[key] = merged
    return list(out.values())


@plan_call_scope.timed("catalog")  # #5813
def _catalog_and_ceiling() -> tuple[dict[str, Any] | None, int]:
    """(movement catalog `movements` dict or None, the week grid's skill ceiling) — #4064."""
    try:
        from training.program_seam import resolve_week_grid
        from training.routine_generator import _load_json

        catalog = (_load_json("movement_catalog.json") or {}).get("movements")
        ceiling = int(resolve_week_grid(_load_json).week.get("skill_ceiling", 2))
        return (catalog if isinstance(catalog, dict) else None), ceiling
    except Exception as e:  # noqa: BLE001 — a missing catalog degrades the session to patterns, never fails the plan
        logger.warning(f"movement catalog unreadable for plan_next_session: {e}")
        return None, 2


def _resolver():
    from mcp.tools_hevy_routine import _make_resolver

    return _make_resolver()


def _minus_days(date_str: str, days: int) -> str:
    """#3751: day-key arithmetic belongs to the Pacific frame, not to this module.

    Was a local `date.fromisoformat(...) - timedelta(...)`, which is the idiom #3609's
    registry exists to inventory. `shift_day_key` is that operation, named once, with
    the same return-it-unchanged fallback this function already had.
    """
    from common.pacific_time import shift_day_key

    return shift_day_key(date_str, -days)


def _days_between(a: str | None, b: str) -> int | None:
    """Whole days from `a` to `b` (YYYY-MM-DD); None when `a` is absent or unparseable.
    Moved from mcp/tools_plan.py under the #1665 size ratchet (#4149); re-exported there."""
    try:
        return (datetime.strptime(b, "%Y-%m-%d") - datetime.strptime(str(a)[:10], "%Y-%m-%d")).days
    except (TypeError, ValueError):
        return None


# ── #4189: the owner's morning note on the readiness/constraint block ────────────────────────
# Two coaches asked for four words before the number ("how do I feel before Whoop tells me?").
# The note reached /api/morning_note, the coach packet and the coach input, but the block
# `plan_next_session` stage 1 hands the planning chat did not read it. It is read here through
# `coach.morning_note` — `read_notes` over the coach lookback (today, or the morning before) and
# `coach_fact` over the newest row: the SAME derivation the coach packet's `morning_note` field
# and `coach.coach_input_facts` serve; nothing here queries the partition or reshapes the words
# (pinned equal to the packet's by tests/test_plan_morning_note_4189.py). Three read states,
# measured / absent / read_failed (ADR-104): a failed read is never "no note".

#: tiers that make `felt_recovered` comparable — YELLOW is neither recovered nor not.
_TIER_SAYS_RECOVERED = {"GREEN": True, "RED": False}


def morning_note_fact(target_date: str, table=None) -> dict[str, Any]:
    """`coach.morning_note.coach_fact` for `target_date`'s morning (or the one before).
    A malformed stored row RAISES (public_view's contract) — the caller reports it read_failed."""
    from coach import morning_note as mn

    if table is None:
        import mcp.core as core

        table = core.table
    rows = mn.read_notes(table, target_date, mn.COACH_LOOKBACK_DAYS)
    if rows is None:
        return mn.coach_fact(None, read_ok=False)
    return mn.coach_fact(rows[0] if rows else None)


def felt_vs_recovery_tier(fact: dict[str, Any], recovery_tier: str | None) -> dict[str, Any] | None:
    """His `felt_recovered` against the block's recovery tier — `agrees` is a bool only when both
    are known and the tier is GREEN or RED. None when there is no measured note with words."""
    if (fact or {}).get("state") != "measured" or not isinstance(fact.get("felt_recovered"), bool):
        return None
    tier_says = _TIER_SAYS_RECOVERED.get(str(recovery_tier or "").upper())
    return {
        "felt_recovered": fact["felt_recovered"],
        "recovery_tier": recovery_tier,
        "agrees": None if tier_says is None else fact["felt_recovered"] == tier_says,
    }


@plan_call_scope.timed("morning_note")  # #5813
def attach_morning_note(block: dict[str, Any], target_date: str, recovery_tier: str | None, reader=None) -> None:
    """Stamp `block["morning_note"]` and its read state on `block["inputs"]["morning_note"]`."""
    from training.plan_engine import ABSENT, MEASURED, READ_FAILED, error_label, input_status

    try:
        fact = (reader or morning_note_fact)(target_date)
    except Exception as e:  # noqa: BLE001 — a malformed row or a raise is a FAILED read, never absence
        status = input_status(READ_FAILED, error=error_label(e))
        block["morning_note"] = {"state": READ_FAILED, "error": status["error"]}
        block.setdefault("inputs", {})["morning_note"] = status
        return
    state = fact.get("state")
    if state == MEASURED:
        status = input_status(MEASURED, f"the owner's note for {fact.get('date')}", source="morning_note")
    elif state == ABSENT:
        status = input_status(ABSENT, fact.get("note"), source="morning_note")
    else:
        status = input_status(READ_FAILED, error=f"ReadError: {fact.get('note') or 'the morning-note query failed'}")
    view = dict(fact)
    compared = felt_vs_recovery_tier(fact, recovery_tier)
    if compared is not None:
        view["felt_vs_recovery_tier"] = compared
    block["morning_note"] = view
    block.setdefault("inputs", {})["morning_note"] = status


# ── #5071: the one coaching context — read, assemble, attach ────────────────────────────────
# `training.coach_context.assemble` is pure; these do its one DynamoDB read (the clinical partition,
# through `health.clinical_facts`, the one reader) and put the result on the payloads a planning
# conversation reads: plan_next_session (stages 1 and 2), get_coach_session_packet (the pre-flight
# call — it carries the guidance, the charter and the May tracker `coach_context.PRE_FLIGHT` names),
# the nightly pre-draft's run record, and the four critics' packets. Every MCP surface is the owner's
# own channel, so the context is assembled published=False. Fail-soft: a failure is named on the
# payload (`state: read_failed`), never raised into the tool.

EXPLAIN_IN_MAY_TERMS = (
    "Explain the plan in May-target terms: quote `coach_context.may_frame` and say which line of the charter or the panel "
    "synthesis each choice serves. The clinical guidance in `coach_context` is reference context, never a gate on intensity."
)


def _clinical_guidance() -> Any:
    """The clinical partition's rows, or a read_failed marker `assemble` reports as such."""
    from health import clinical_facts

    from mcp.config import table

    try:
        rows = clinical_facts.fetch_clinical_rows(table)
    except Exception as e:  # noqa: BLE001 — named on the context, never raised into the tool
        return {"state": "read_failed", "error": type(e).__name__}
    return rows if rows is not None else {"state": "read_failed", "error": "NoResponse"}


def _freshness_from(guidance: Any, target_date: str) -> dict[str, Any]:
    """#5059: the guidance freshness flag over the rows `_clinical_guidance` already read — one partition read
    feeds both the guidance text and its freshness. A read_failed marker reads as `unreadable` (read_failed)."""
    from health import guidance_freshness

    return guidance_freshness.from_rows(guidance if isinstance(guidance, list) else None, target_date)


def _lab_followup(guidance: Any, target_date: str) -> dict[str, Any]:
    """#5111: the next follow-up draw's date and state (`training.lab_priorities.read`) over the clinical rows
    `_clinical_guidance` already read — the clinical partition is not read again; only the labs partition's draw dates
    are. A read_failed marker reads as a failed clinical read (the follow-up says read_failed)."""
    from training import lab_priorities

    from mcp.config import table

    if not isinstance(guidance, list):
        return {"priorities": None, "followup": lab_priorities.followup_view({"state": "read_failed", "error": "ClinicalReadFailed"})}
    return lab_priorities.read(table, target_date, rows=guidance)


def _may_tracker(target_date: str) -> dict[str, Any]:
    """#5200: the newest COMPLETED May-tracker week before `target_date` (`may_tracker.latest_completed_row`), read
    HERE so every caller path (plan_next_session, the nightly pre-draft, the session packet) is supplied the same row.
    Before this no caller passed one, so the section was always not_supplied although the weekly row existed."""
    from training import may_tracker

    from mcp.config import table

    return may_tracker.latest_completed_row(table, target_date)


def _weekly_checkin(target_date: str) -> dict[str, Any]:
    """#6484: the newest Sunday check-in on or before `target_date` and his answer (`weekly_checkin_store.latest`) — so
    the session packet, the plan and the pre-draft all carry the same Sunday read and this week's accepted trials."""
    from training import weekly_checkin_store

    from mcp.config import table

    return weekly_checkin_store.latest(table, target_date)


def _response_protocol() -> dict[str, Any] | None:
    """#5126: the ONE early-warning owner and its protocol (`coach.response_protocol.current`), or None (fail-soft)."""
    from coach import response_protocol

    return response_protocol.current()


def _day_mode(target_date: str) -> dict[str, Any] | None:
    """#5122: the whole-day disruption mode + the lapse offer (`training.life_disruption.current`) over the MCP's own
    disruption read (`tools_training_notes._disruption_records`) and the early-warning flag, or None (fail-soft)."""
    from training import life_disruption

    from mcp.config import table
    from mcp.tools_training_notes import _disruption_records

    try:
        records = _disruption_records()
    except Exception as e:  # noqa: BLE001 — no record read: no mode is claimed
        logger.warning("[#5122] disruption records unreadable: %s", type(e).__name__)
        records = []
    return life_disruption.current(table, target_date, records=records, response=_response_protocol())


def coach_context_for(
    target_date: str,
    *,
    packet: dict[str, Any] | None = None,
    constraint_block: dict[str, Any] | None = None,
    packet_reason: str | None = None,
    with_checkin: bool = False,
) -> dict[str, Any]:
    """The full context dict (owner channel), or ``{"state": "read_failed", ...}``. ``with_checkin`` (#6484): read the
    Sunday check-in — only the session packet does (its bullet leads the plan card); stage 1 and the pre-draft keep
    their pinned read set (tests/test_stage1_reads_5813.py) and state the section as not read."""
    try:
        from training import coach_context, lab_priorities

        guidance = _clinical_guidance()
        labs = _lab_followup(guidance, target_date)
        return coach_context.assemble(
            target_date,
            packet=packet,
            constraint_block=constraint_block,
            tracker=_may_tracker(target_date),
            packet_reason=packet_reason,
            guidance=guidance,
            guidance_freshness=_freshness_from(guidance, target_date),
            lab_priorities=lab_priorities.from_rows(guidance),
            lab_followup=labs.get("followup"),
            published=False,
            response_protocol=_response_protocol(),
            day_mode=_day_mode(target_date),
            weekly_checkin=_weekly_checkin(target_date) if with_checkin else None,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("[#5071] coach context could not be assembled: %s", type(e).__name__)
        return {"state": "read_failed", "error": f"{type(e).__name__}: {e}"[:200]}


@plan_call_scope.timed("coach_context")  # #5813
def attach_coach_context(
    out: dict[str, Any],
    target_date: str,
    *,
    packet: dict[str, Any] | None = None,
    constraint_block: dict[str, Any] | None = None,
    packet_reason: str | None = None,
    with_checkin: bool = False,
) -> dict[str, Any]:
    """Put ``coach_context`` (the compact summary + its text block) on a tool payload and lead its
    ``how_to_use`` with the May-terms instruction. Returns ``out``. ``with_checkin``: see ``coach_context_for``."""
    from training import coach_context

    ctx = coach_context_for(
        target_date, packet=packet, constraint_block=constraint_block, packet_reason=packet_reason, with_checkin=with_checkin
    )
    out["coach_context"] = ctx if ctx.get("state") == "read_failed" else coach_context.summary(ctx)
    if "how_to_use" in out:
        out["how_to_use"] = f"{EXPLAIN_IN_MAY_TERMS} {out['how_to_use']}"
    return out


# #5200: why the packet is absent on the two callers that do not read it — stated in `not_supplied_reason`.
PACKET_NOT_REREAD = (
    "plan_next_session does not re-read the plan packet: get_coach_session_packet is the pre-flight call that carries it, "
    "and stage 1 reads its own inputs into constraint_block"
)
PACKET_NOT_READ_PREDRAFT = "the nightly pre-draft reads no plan packet (no chat pre-flight runs)"
# #5247: the pre-draft's draft is built inside `manage_hevy_routine draft`, which does not hand stage 1's constraint block
# back to the caller, so the pre-draft's coach context cannot carry it. Stated, not implied (the generic reason says
# "plan_next_session builds it after pre-flight", which is not why it is missing here).
BLOCK_NOT_READ_PREDRAFT = (
    "the nightly pre-draft's coach context carries no constraint block: the draft is built inside manage_hevy_routine draft, "
    "which does not return stage 1's block to the pre-draft; plan_next_session's own context carries it"
)


def coach_context_brief(target_date: str) -> dict[str, Any]:
    """The context's summary WITHOUT its text block — for a run record (the nightly pre-draft) whose log
    line is clipped: the charter version, each section's state, the May frame line and the order."""
    from training import coach_context

    ctx = coach_context_for(target_date, packet_reason=PACKET_NOT_READ_PREDRAFT)
    if ctx.get("state") == "read_failed":
        return ctx
    brief = {k: v for k, v in coach_context.summary(ctx).items() if k != "text"}
    reasons = brief.get("not_supplied_reason")
    if isinstance(reasons, dict) and "constraint_block" in reasons:  # #5247
        brief["not_supplied_reason"] = {**reasons, "constraint_block": BLOCK_NOT_READ_PREDRAFT}
    return brief


def critics_with_charter(
    packets: dict[str, dict[str, Any]], target_date: str, block: dict[str, Any] | None = None
) -> dict[str, dict[str, Any]]:
    """The four critics' packets, each carrying the charter summary and the May frame from the one
    assembly (`critics._prompt` sends it to the model beside the packet's numbers). Pure: no read."""
    try:
        from training import coach_context

        section = coach_context.charter_section(published=False)
        charter = {
            "source": section["source"],
            "charter_version": section["charter_version"],
            "headlines": coach_context.headlines(section),
            "may_frame": (coach_context.may_frame(target_date, block) or {}).get("line"),
        }
    except Exception as e:  # noqa: BLE001 — the critics run on their numbers without it
        logger.warning("[#5071] critic charter summary unavailable: %s", type(e).__name__)
        return packets
    for p in packets.values():
        p["charter"] = charter
    return packets


@plan_call_scope.timed("calibration_due")  # #5813
def calibration_due_field(target_date: str) -> dict[str, Any]:
    """#5760: the due measurement items (tape, photos, the fitness battery) as an explicit field of the daily plan, every
    day until each is logged (`calibration_cadence.plan_block`). Never raises: a failed read is `read_failed` with its class,
    never an empty list. Owner-only (MCP); dates only, never a measurement."""
    try:
        from training import calibration_cadence

        from mcp.config import table

        return calibration_cadence.plan_block(table, target_date)
    except Exception as e:  # noqa: BLE001 — named on the field, never raised into the plan
        logger.warning("[calibration] plan field failed (%s)", type(e).__name__)
        return {"state": "read_failed", "error": type(e).__name__, "items": None}
