"""set_raise_word.py — a set raise changes a prescription ONLY on the owner's recorded word (#5796, box (a)2).

`training.self_added_volume.propose_set_raises` turns a movement he trained above its prescribed working sets in each of
the last `progression.set_raise_proposal.weeks_running` complete weeks into a PROPOSAL on the plan's constraint block
(`set_raise_proposal`). His deviations are never the pattern copied by default: a proposal is evidence, never a change.
This module is the other half, the `training.deload_word` pattern (#5070):

  * THE WORD. `USER#matthew#SOURCE#training_constraints / SETRAISE#<movement_key>#<decided_on>` — `decision`
    (`approved` | `declined`), `words` VERBATIM, the proposal's own numbers (`from_sets` -> `sets`, its weeks), written
    from chat through `get_exercise_notes(action='set_raise')`. Tier 2 owner-only, CROSS_PHASE (ADR-077). Only a proposal
    the plan carries on the day can be decided; an approval past the `volume_ceiling` headroom is refused.
  * AN APPROVAL is the only path to a changed prescription. From its day on, the generator's session (`apply`, called by
    `full_body_session._prescription` after the live fit) serves the approved working sets on that movement wherever the
    session serves it at or above the count the raise was approved against. A session the plan itself trimmed below that
    count (a deload, a fatigue trim, a short week) keeps the plan's count, and a raise never pushes a session past its set
    ceiling. Each case is said on `set_raises`, never silent. An approved raise stands until a later approval replaces it.
  * A DECLINE holds: a declined movement is not proposed again for `decline_hold_weeks()` weeks from the day he declined
    (one block's length — the charter's `rotation.anchors_fixed_weeks`, `block_model.block_weeks()`), whatever count the
    next run reaches. After the hold, a run that is still there is proposed again.

Pure apart from `load_records` (the generator path's own fail-soft read; MCP reads through `mcp/tools_training_notes.py`).
"""

from __future__ import annotations

import logging
from typing import Any

from common.pacific_time import parse_day_key, shift_day_key

logger = logging.getLogger(__name__)
ISSUE = "#5796"
SOURCE = "training_constraints"
PK = f"USER#matthew#SOURCE#{SOURCE}"
SK_PREFIX = "SETRAISE#"
STORE = f"{PK} / {SK_PREFIX}<movement_key>#<YYYY-MM-DD> — CROSS_PHASE (ADR-077), Tier 2 owner-only"
APPROVED, DECLINED = "approved", "declined"
_DECISION_WORDS = {"approve": APPROVED, "approved": APPROVED, "decline": DECLINED, "declined": DECLINED}
HOW = (
    "get_exercise_notes action='set_raise' movement_key=<the proposal's movement_key> decision=approve|decline "
    "words=<his words, verbatim> (optional sets=<a smaller raise>)"
)
RULE = (
    "a set raise is a proposal until the owner's recorded word: only an approval changes the generator's prescription; "
    "a decline holds the movement out of the proposals for one block's length"
)


def _day(s: Any) -> str | None:
    d = str(s or "")[:10]
    return d if parse_day_key(d) is not None else None


def _int(v: Any) -> int | None:
    try:
        return None if v is None or isinstance(v, bool) else int(v)
    except (TypeError, ValueError):
        return None


def set_raise_sk(movement_key: str, decided_on: str) -> str:
    return f"{SK_PREFIX}{movement_key}#{str(decided_on)[:10]}"


def decline_hold_weeks() -> int:
    """How long a decline holds: one block (the charter's `rotation.anchors_fixed_weeks`). Raises when the charter cannot say."""
    from training import block_model

    return block_model.block_weeks()


def _sessions_per_week(proposal: dict[str, Any]) -> int:
    weeks = proposal.get("weeks") or []
    return max(1, len((weeks[-1] if weeks else {}).get("sessions") or []))


def build_record(
    *, proposal: dict[str, Any], decision: str, words: str, decided_on: str, recorded_at: str, sets: Any = None
) -> dict[str, Any]:
    """Validate his word on ONE proposal (`set_raise_proposal.proposals[i]`) and return the DDB item body (strings and ints
    only — Decimal-safe). Raises ValueError. `sets` (approve only) may name a smaller raise than proposed, never a larger
    one and never one past the `volume_ceiling` headroom the proposal measured."""
    words = str(words or "").strip()
    if not words:
        raise ValueError("words is required and must be VERBATIM — a set raise changes only on the owner's recorded word")
    verdict = _DECISION_WORDS.get(str(decision or "").strip().lower())
    if verdict is None:
        raise ValueError("decision must be approve or decline")
    day = _day(decided_on)
    if day is None:
        raise ValueError("decided_on must be YYYY-MM-DD")
    key = str(proposal.get("movement_key") or "")
    current, proposed = _int(proposal.get("prescribed_sets_per_session")), _int(proposal.get("proposed_sets_per_session"))
    if not key or current is None or proposed is None or proposed <= current:
        raise ValueError("that is not a set-raise proposal the plan carries")
    chosen = proposed if sets is None or verdict == DECLINED else _int(sets)
    if chosen is None or not current < chosen <= proposed:
        raise ValueError(f"sets must be more than the {current} prescribed and at most the {proposed} proposed")
    headroom = _int((proposal.get("volume_ceiling") or {}).get("headroom_sets"))
    added_per_wk = (chosen - current) * _sessions_per_week(proposal)
    if verdict == APPROVED and headroom is not None and added_per_wk > headroom:
        raise ValueError(
            f"{added_per_wk} more set(s) a week would go past the weekly volume ceiling (headroom {headroom}) — "
            "the volume_ceiling redline is not moved by a set raise"
        )
    record: dict[str, Any] = {
        "sk": set_raise_sk(key, day),
        "movement_key": key,
        "movement": str(proposal.get("movement") or key),
        "decision": verdict,
        "decided_on": day,
        "from_sets": current,
        "sets": chosen,
        "proposed_sets": proposed,
        "weeks": [
            {"week_start": str(w.get("week_start")), "performed": [_int(s.get("performed_sets")) or 0 for s in w.get("sessions") or []]}
            for w in proposal.get("weeks") or []
        ],
        "words": words,
        "recorded_at": str(recorded_at),
        "recorded_via": "chat",
        "issue": ISSUE,
    }
    if verdict == DECLINED:
        record["holds_until"] = shift_day_key(day, 7 * decline_hold_weeks() - 1)
    return record


def standing(records: list[dict[str, Any]] | None, day: str) -> dict[str, dict[str, dict[str, Any]]]:
    """`{"approved": {key: the latest approval decided on or before day}, "held": {key: a decline that is his LATEST word on
    the movement and whose hold covers day}}`."""
    approved: dict[str, dict[str, Any]] = {}
    latest: dict[str, dict[str, Any]] = {}
    for r in sorted(records or [], key=lambda x: (str(x.get("decided_on")), str(x.get("recorded_at")))):
        d, key = _day(r.get("decided_on")), str(r.get("movement_key") or "")
        if d is None or not key or d > str(day)[:10]:
            continue
        latest[key] = r
        if r.get("decision") == APPROVED and _int(r.get("sets")):
            approved[key] = r
    held = {k: r for k, r in latest.items() if r.get("decision") == DECLINED and str(day)[:10] <= str(r.get("holds_until") or "")[:10]}
    return {"approved": approved, "held": held}


def _approved_view(r: dict[str, Any]) -> dict[str, Any]:
    return {k: r.get(k) for k in ("movement_key", "movement", "from_sets", "sets", "decided_on")}


def reconcile(block: dict[str, Any], records: list[dict[str, Any]] | None, day: str, records_state: str | None = None) -> dict[str, Any]:
    """`set_raise_proposal` with his recorded words applied: a proposal his approval in force already covers, or that a
    decline holds, leaves `proposals`; both are listed. An unread store is stated — the proposals stand, because a decline
    on file cannot be ruled out without the read (never read as "no word on file")."""
    out = {**(block or {}), "rule": RULE, "decided_by": HOW, "records_state": records_state, "issue": ISSUE}
    if records is None:
        out["records_note"] = "the owner's set-raise words could not be read — a decline on file cannot be ruled out"
        return out
    st = standing(records, day)
    keep, covered, held = [], [], []
    for p in (block or {}).get("proposals") or []:
        key = str(p.get("movement_key") or "")
        ap, dc = st["approved"].get(key), st["held"].get(key)
        if ap and (_int(p.get("proposed_sets_per_session")) or 0) <= int(ap["sets"]):
            covered.append({**_approved_view(ap), "why": "his approval already serves this count"})
        elif dc:
            held.append({**_approved_view(dc), "holds_until": dc.get("holds_until"), "why": "he declined it; not proposed again yet"})
        else:
            keep.append(p)
    out.update(proposals=keep, covered_by_approval=covered, held_by_decline=held)
    out["approved_in_force"] = [_approved_view(r) for r in st["approved"].values()]
    if out.get("state") == "proposed" and not keep:
        out["state"] = "none"
    return out


def _matches(exposure: dict[str, Any], key: str, catalog_movements: dict[str, Any] | None) -> bool:
    ek = str(exposure.get("movement_key") or "")
    if ek == key:
        return True
    if not key.startswith("tmpl:"):
        return False
    tid = key[5:].upper()
    hint = str(((catalog_movements or {}).get(ek) or {}).get("hevy_template_id_hint") or "").upper()
    return tid in (hint, str(exposure.get("template_id") or "").upper())


def _raise_one(e: dict[str, Any], r: dict[str, Any], room: int | None) -> tuple[int, str | None]:
    """(sets added, why not) for one exposure under one approval."""
    n, frm, to = len(e.get("sets") or []), int(r.get("from_sets") or 0), int(r["sets"])
    if n >= to:
        return 0, f"already served at {n} set(s) today — at or above the approved {to}"
    if n < frm:
        return 0, f"served at {n} set(s) today, under the {frm} the raise was approved against — the plan's own trim stands"
    copyable = [s for s in e["sets"] if s.get("kind") not in ("top", "drop")]
    if not copyable:
        return 0, "the exposure has no set to repeat"
    add = to - n
    if room is not None and add > room:
        return 0, f"{add} more set(s) would pass the session's set ceiling (room for {max(room, 0)})"
    e["sets"].extend(dict(copyable[-1]) for _ in range(add))
    e["set_raise"] = {"from": n, "to": to, "decided_on": r.get("decided_on"), "issue": ISSUE}
    return add, None


def apply(
    rx: dict[str, Any] | None,
    records: list[dict[str, Any]] | None,
    day: str,
    set_cap: int | None = None,
    catalog_movements: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """IN PLACE on a session prescription (`program_structure.session_prescription_for_role`'s shape, after any live fit):
    every approval in force raises its movement's working sets to the approved count. Returns (and stamps as
    `rx['set_raises']`) what was applied and what was not, with why; None when no approval is in force."""
    if not isinstance(rx, dict) or not records:
        return None
    approvals = standing(records, day)["approved"]
    if not approvals:
        return None
    applied: list[dict[str, Any]] = []
    not_applied: list[dict[str, Any]] = []
    exposures = rx.get("exposures") or []
    for key, r in sorted(approvals.items()):
        base = {"movement_key": key, "sets": int(r["sets"]), "decided_on": r.get("decided_on")}
        if rx.get("deload"):
            not_applied.append({**base, "why": "a deload day — his deload cut stands"})
            continue
        hits = [e for e in exposures if _matches(e, key, catalog_movements)]
        if not hits:
            not_applied.append({**base, "why": "not in this session"})
        for e in hits:
            room = None if set_cap is None else int(set_cap) - sum(len(x.get("sets") or []) for x in exposures)
            added, why = _raise_one(e, r, room)
            if why:
                not_applied.append({**base, "why": why})
            elif added:
                applied.append({**base, "from": e["set_raise"]["from"]})
    if applied:
        from training import program_structure

        for e in exposures:
            if e.get("set_raise"):
                e["cue"] = program_structure.exposure_cue(e["intensity"], e["sets"])
        if "total_sets" in rx:
            rx["total_sets"] = sum(len(x.get("sets") or []) for x in exposures)
    rx["set_raises"] = {"applied": applied, "not_applied": not_applied, "rule": RULE, "issue": ISSUE}
    return rx["set_raises"]


def rationale_lines(rx: dict[str, Any] | None) -> list[str]:
    """The routine's rationale lines for `rx['set_raises']` — every approval, applied or not, said once."""
    sr = (rx or {}).get("set_raises") or {}
    lines = [
        f"set raise ({ISSUE}): {a['movement_key']} {a['from']} -> {a['sets']} working sets — his approval of {a['decided_on']}"
        for a in sr.get("applied") or []
    ]
    lines += [f"set raise ({ISSUE}) not applied: {a['movement_key']} — {a['why']}" for a in sr.get("not_applied") or []]
    return lines


def attach(block: dict[str, Any], records: list[dict[str, Any]] | None, records_state: str | None = None) -> None:
    """Stage 1 (`mcp.tools_plan`), IN PLACE: the plan's `set_raise_proposal` reconciled with his words, and the served
    session's prescription carrying the approvals in force — the same `apply` the generator runs."""
    day = str(block.get("date") or "")
    if isinstance(block.get("set_raise_proposal"), dict):
        block["set_raise_proposal"] = reconcile(block["set_raise_proposal"], records, day, records_state)
    rx = (block.get("session") or {}).get("prescription")
    if isinstance(rx, dict) and records:
        from training import program_structure

        apply(rx, records, day, program_structure.week_grid().get("session_set_ceiling"))


def load_records() -> list[dict[str, Any]]:
    """Every recorded set-raise word (the generator path's own DDB read). Raises on a failed read."""
    from boto3.dynamodb.conditions import Key

    from training import exercise_history

    items: list[dict[str, Any]] = []
    kwargs: dict[str, Any] = {"KeyConditionExpression": Key("pk").eq(PK) & Key("sk").begins_with(SK_PREFIX)}
    while True:
        resp = exercise_history._table().query(**kwargs)
        items.extend(resp.get("Items", []))
        if "LastEvaluatedKey" not in resp:
            return items
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def load_records_failsoft() -> list[dict[str, Any]]:
    """`load_records`, or [] when the read fails — SAFE for an applier: no readable approval means no raise, so an
    unreadable store can never add a set."""
    try:
        return load_records()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"set_raise_word: the recorded-word read failed ({type(e).__name__}: {e}) — no set raise applied")
        return []
