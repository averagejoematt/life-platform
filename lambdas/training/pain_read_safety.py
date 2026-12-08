"""pain_read_safety.py — a pain-notes read that FAILED is not a read that found nothing (#6466).

THE DEFECT. `mcp.tools_plan._gather_performed_evidence` reads the derived note layer once per movement he performed in
the trailing window. A movement whose read raised was marked (`pain_read_error`, `unreadable_movements`) but the scope's
status stayed `read`, and `plan_engine._evidence_scope_read` checks only the status and the count — so the pain tripwire
read `clear` when one read, or every read, had failed (2026-11-30 Hevy workflows review, finding eng-4).

THE RULE (owner boundary on #6014: a conservative fallback where verified pain/safety context is unavailable, never an
unrestricted load after it):
  1. any unread movement makes the pain row `unknown`, naming the unread movements — never `clear` (`row_state`). A flag
     that WAS read still trips the row (flags first, #4051); the unread names ride on whichever row is written (`stamp`);
  2. the scope's input status is `read_failed` (`input_status_for`) — the steps ramp, the plan summary's `inputs_failed`
     and the block's failed-reads honesty line all read that state, so no reader takes the partial read as complete;
  3. a movement whose pain context could not be verified is NOT PROGRESSED: stage 1's session load keeps last session's
     load instead of a load step (`hold_session_loads`), and stage 2's joints critic holds a drafted lift whose own notes
     read failed back to its last top set (`hold_flags`) — a governed change the model cannot soften.

SOFTWARE, NOT CLINICAL. Every sentence here says what the software could not READ and what it therefore did not do. None
says anything about his body: an unread note is not evidence of pain, and it is not evidence of none.
"""

from __future__ import annotations

from typing import Any

ISSUE = "#6466"
METRIC = "pain_notes_unread"  # the joints critic's per-lift metric: `pain_notes_unread[<idx>]`
CLAUSE_REASON = "pain notes not read"  # the Hevy clause's reason (`session_block.change_reason`)
HOLD_TOLERANCE_LB = 1.0  # a drafted top set within this of the last one is the same load (kg -> lb rounding)
# the coach packet's per-lift line when that lift's notes read failed (`mcp.coach_packet_lift_history._notes`)
LIFT_LINE = f"pain notes could not be read for this lift — its pain context is unverified: hold last session's load, no step up ({ISSUE})"


UNSETTLED_SUFFIX = " (a note that could not be settled as pain or not pain)"
"""Rides on the movement's name wherever the unread movements are named (#6467): its notes were read, and one of them is a
review note (`training_notes_pain.REVIEW_REASONS`) — its pain context is as unverified as an unread one, and it is held alike."""


def unsettled_error(read: dict[str, Any] | None) -> str | None:
    """The `pain_read_error` a movement carries when its notes read holds a review note (`pain_review_notes`, #6467), else
    None. The reason codes only — never note text."""
    reasons = sorted({str(n.get("reason")) for n in (read or {}).get("pain_review_notes") or [] if n.get("reason")})
    return f"PainNoteUnsettled: {', '.join(reasons)}" if reasons else None


def unread(scope: dict[str, Any] | None) -> list[str]:
    """The movements whose pain notes could not be read, by name. A count with no names still counts — a reader is never
    told fewer movements went unread than did."""
    s = scope or {}
    names = [str(n) for n in s.get("unreadable_movement_names") or [] if str(n or "").strip()]
    extra = unread_count(s) - len(names)
    return names + ([f"{extra} more movement(s), names not captured"] if extra > 0 else [])


def unread_count(scope: dict[str, Any] | None) -> int:
    s = scope or {}
    try:
        n = int(s.get("unreadable_movements") or 0)
    except (TypeError, ValueError):
        n = 0
    return max(n, len([x for x in s.get("unreadable_movement_names") or [] if str(x or "").strip()]))


def summary(scope: dict[str, Any] | None) -> str | None:
    """The one sentence every surface carries, or None when nothing went unread."""
    names = unread(scope)
    if not names:
        return None
    considered = (scope or {}).get("movements_considered")
    of = f" of {considered}" if considered is not None else ""
    return (
        f"pain notes could not be read for {unread_count(scope)}{of} movement(s): {', '.join(names)} — the software cannot "
        "verify their pain context, so the pain tripwire is unknown (not clear) and those movements are held at their last "
        f"load, no step up, until the notes read ({ISSUE})"
    )


def row_state(scope: dict[str, Any] | None) -> tuple[str, list[str], str]:
    """`(state, observed, detail)` for the pain row once no flag is on the record and nothing else is unknown: `clear` only
    when every movement's notes were read."""
    names = unread(scope)
    if not names:
        return "clear", [], ""
    return "unknown", names, "evidence: incomplete — " + str(summary(scope))


def stamp(row: dict[str, Any], scope: dict[str, Any] | None) -> dict[str, Any]:
    """IN PLACE on the pain row, whatever its state: the unread movements and the sentence, beside a tripped flag too."""
    if unread(scope):
        row["unread_movements"] = unread(scope)
        row["unread_note"] = summary(scope)
    return row


def honesty_line(scope: dict[str, Any] | None, scope_read: bool) -> str | None:
    """The block's honesty line about the pain evidence: an empty scope (#4051), else the unread movements (#6466)."""
    if not scope_read:
        return (
            "the pain tripwire examined NO movements — "
            + str((scope or {}).get("reason") or "the caller stated no pain-evidence scope")
            + " (#4051)"
        )
    return summary(scope)


def settle(scope: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """IN PLACE: a movement the batch read missed but a draft's own per-movement read reached (stage 2's union rows carry its
    `pain_flag_any`) is verified after all — only what is STILL unread stays named."""
    tids = [str(t) for t in scope.get("unreadable_template_ids") or []]
    if not tids:
        return scope
    read = {str(r.get("template_id")) for r in rows or [] if r.get("pain_flag_any") is not None}
    still = [t for t in tids if t not in read]
    if len(still) == len(tids):
        return scope
    names = dict(zip(tids, scope.get("unreadable_movement_names") or []))
    scope["reread_by_draft"] = len(tids) - len(still)
    scope["unreadable_template_ids"] = still
    scope["unreadable_movement_names"] = [names.get(t, t) for t in still]
    scope["unreadable_movements"] = len(still)
    return scope


def input_status_for(scope: dict[str, Any] | None, current: dict[str, Any]) -> dict[str, Any]:
    """The pain scope's input status: `read_failed` once any movement went unread, else `current` unchanged."""
    if not unread(scope):
        return current
    from training.plan_engine import READ_FAILED, input_status

    considered = (scope or {}).get("movements_considered")
    error = f"PainNotesReadError: {unread_count(scope)} of {considered if considered is not None else '?'} movement(s) unread"
    return input_status(READ_FAILED, summary(scope), error=error, unread_movements=unread(scope))


def hold_session_loads(session: dict[str, Any] | None, scope: dict[str, Any] | None) -> list[str]:
    """IN PLACE on stage 1's `session.prescription.exposures[*].load` (`load_ramp.annotate_prescription`): an exposure whose
    template's notes went unread is marked, and a load STEP on it is withheld — the top goes back to the load the step was
    taken from (last session's), the back-off scaled with it. A hold, a floor raise (the load he carried) or a re-entry is
    no step and is left as it is. Returns the lines, also put on `session.pain_unverified_holds`."""
    tids = {str(t).upper() for t in (scope or {}).get("unreadable_template_ids") or []}
    rx = (session or {}).get("prescription") or {}
    if not tids or not isinstance(rx, dict):
        return []
    lines: list[str] = []
    for e in rx.get("exposures") or []:
        load = e.get("load") if isinstance(e, dict) else None
        if not isinstance(load, dict) or str(load.get("template_id") or "").upper() not in tids:
            continue
        line = f"{e.get('movement_key')}: pain notes could not be read — no load step up today, held at last session's load ({ISSUE})"
        mark: dict[str, Any] = {"held": True, "line": line}
        prog = load.get("progression") or {}
        top, base = load.get("top_kg"), prog.get("from_load_kg")
        if prog.get("basis") == "step" and top is not None and base is not None and float(base) < float(top):
            mark["step_withheld_from_kg"] = top
            load["top_kg"] = float(base)
            if load.get("back_off_kg") is not None:
                load["back_off_kg"] = int(float(load["back_off_kg"]) * float(base) / float(top) * 2) / 2
        load["pain_unverified"] = mark
        lines.append(line)
    if lines and session is not None:
        session["pain_unverified_holds"] = lines
    return lines


def hold_flags(packet: dict[str, Any], draft: dict[str, Any], evidence_by_idx: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """IN PLACE on the joints critic's packet (`coach.critics.build_joints_packet`): one flag per drafted lift whose OWN
    pain-notes read failed. Drafted above its last top set -> a governed, independent `change` holding it there (it rides
    beside the packet's first change, never displacing it — appended last, like the aerobic swap); otherwise `info`,
    saying the context is unverified and that there is no step to withhold. Never a veto: nothing was read to veto on."""
    from coach.critics import _flag

    for ex in draft.get("exercises") or []:
        row = (evidence_by_idx or {}).get(ex.get("idx")) or {}
        if not row.get("pain_read_error"):
            continue
        i = ex["idx"]
        metric = f"{METRIC}[{i}]"
        packet.setdefault("numbers", {})[metric] = True
        why = str(row["pain_read_error"]).split(":")[0][:60]
        base = f"{ex.get('label')}: pain notes could not be read ({why}) — its pain context is unverified"
        top, last = ex.get("top_weight_lbs"), row.get("last_top_weight_lbs")
        if top is not None and last is not None and float(top) > float(last) + HOLD_TOLERANCE_LB:
            f = _flag(
                metric,
                "change",
                f"{base}: held at last session's top set {float(last):g} lb, not the drafted {float(top):g} lb — no step up ({ISSUE})",
                provenance="owner",
                field=f"exercises[{i}].weight_lbs",
                to=round(float(last), 1),
                governed=True,
            )
            f["independent"] = True
        else:
            tail = (
                "no earlier top set was read, so no hold could be computed — the drafted load is a ceiling, not a step"
                if last is None
                else "it is drafted at or under its last top set — no step up"
            )
            f = _flag(metric, "info", f"{base}: {tail} ({ISSUE})", provenance="owner", governed=True)
        packet.setdefault("flags", []).append(f)
    return packet
