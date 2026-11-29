"""plan_conformance.py — stage 2's draft-vs-plan check: does the routine carry the session stage 1 served?

Stage 2's critics read the DRAFT's numbers; the week commitments (`week_commitments.side_rear_delt_band` and the rest) read the
PLANNED session. Nothing compared the two, so a draft that dropped a programmed slot or added one the program does not name
passed the red team with the commitments reported "met" off the plan (2026-11-29, shoulders+arms: the rotated rear-delt slot
was missing from the routine, a chest fly the role does not program was in it, and the lateral raise kept a superset id with no
partner — rest 0 into nothing).

This module is that comparison. Pure: the stage-1 session (`constraint_block.session`) and the routine's exercise list in, one
record out —

  * `missing` — a movement stage 1's prescription serves that the draft does not carry (FLAGGED);
  * `extra`   — a lifting movement the draft carries that stage 1 does not serve (FLAGGED; a live fill or swap shows here, with
                the draft rationale's line for it when there is one, so the difference is visible, never silent);
  * `lone_supersets` — a superset id only one exercise carries, in the coach's draft or after the critics' changes (FAIL:
                a one-member superset is never a valid Hevy routine — commit refuses it through `critics.veto_reason`).

Cardio blocks and fitness-test blocks are not lifting slots and are never compared."""

from __future__ import annotations

from typing import Any

CHECK = "plan_conformance"
ISSUE = "#6366"

_NOT_SLOTS = ("cardio:", "fitness_test:")
_CHANGE_WORDS = ("added", "not added", "swapped", "skipped", "kept", "rotated:", "spend:", "moved")


def _key(e: Any) -> str:
    return str((e.get("movement_key") if isinstance(e, dict) else getattr(e, "movement_key", "")) or "")


def _field(e: Any, name: str) -> Any:
    return e.get(name) if isinstance(e, dict) else getattr(e, name, None)


def _is_slot(e: Any, catalog: dict[str, Any]) -> bool:
    tag = str(_field(e, "rationale_tag") or "")
    if tag.startswith(_NOT_SLOTS):
        return False
    return (catalog.get(_key(e)) or {}).get("primary_muscle") != "cardio"


def lone_supersets(exercises: list[Any]) -> list[dict[str, Any]]:
    """Every superset id exactly one exercise carries: [{superset_id, movement_key}]."""
    members: dict[Any, list[str]] = {}
    for e in exercises or []:
        sid = _field(e, "superset_id")
        if sid is not None:
            members.setdefault(sid, []).append(_key(e))
    return [
        {"superset_id": sid, "movement_key": keys[0]} for sid, keys in sorted(members.items(), key=lambda kv: str(kv[0])) if len(keys) == 1
    ]


def check(
    session: dict[str, Any] | None,
    draft_exercises: list[Any] | None,
    final_exercises: list[Any] | None = None,
    catalog: dict[str, Any] | None = None,
    rationale: list[str] | None = None,
) -> dict[str, Any]:
    """The record (module doc). `draft_exercises`: the coach's draft as critiqued; `final_exercises`: after the critics' changes
    (a critic's drop can orphan a pair too). `rationale`: the draft's lines, quoted beside an extra or a missing movement."""
    catalog = catalog or {}
    rx = (session or {}).get("prescription") if isinstance(session, dict) else None
    exposures = rx.get("exposures") if isinstance(rx, dict) else None
    out: dict[str, Any] = {"check": CHECK, "issue": ISSUE}
    lone = lone_supersets(draft_exercises or []) + [
        x for x in lone_supersets(final_exercises or []) if x not in lone_supersets(draft_exercises or [])
    ]
    out["lone_supersets"] = lone
    if not exposures:
        out.update(state="not_compared", missing=[], extra=[], served=[], drafted=[])
        out["reason"] = "stage 1 served no prescription for this date (a rest/aerobic day, or the program is not active)"
    else:
        served = [_key(e) for e in exposures if _key(e)]
        drafted = [_key(e) for e in draft_exercises or [] if _key(e) and _is_slot(e, catalog)]
        out["served"], out["drafted"] = served, drafted
        lines = [str(x) for x in rationale or []]

        def why(key: str) -> str | None:
            title = str((catalog.get(key) or {}).get("title") or key)
            hits = [ln for ln in lines if title in ln or key in ln]
            # the live engine's own word for the change first (added / swapped / skipped), then any line naming it
            return next((ln for ln in hits if ln.startswith(_CHANGE_WORDS)), hits[0] if hits else None)

        out["missing"] = [{"movement_key": k, "draft_line": why(k)} for k in served if k not in drafted]
        out["extra"] = [{"movement_key": k, "draft_line": why(k)} for k in drafted if k not in served]
        out["state"] = "agrees" if not (out["missing"] or out["extra"]) else "differs"
    out["failed"] = bool(lone)
    if lone:
        out["state"] = "failed"
        out["reason"] = "; ".join(
            f"superset {x['superset_id']} has one member ({x['movement_key']}) — rest 0 into no partner" for x in lone
        )
    return out


def draft_lines(ir: Any) -> list[str]:
    """The draft's rationale plus the live engine's own lines (`inputs_snapshot.session_prescription.live_session.lines`:
    `added (live): …`, `swapped (live): …`, `skipped (live): …`), the words a difference is quoted with."""
    snap = getattr(ir, "inputs_snapshot", None) or {}
    live = ((snap.get("session_prescription") or {}).get("live_session") or {}).get("lines") or []
    return [str(x) for x in list(getattr(ir, "rationale", None) or []) + list(live)]


def veto_reason(record: dict[str, Any] | None) -> str | None:
    """The commit refusal for a stored conformance record, or None."""
    rec = record or {}
    return f"{CHECK}: {rec.get('reason')}" if rec.get("failed") else None


def summary_line(record: dict[str, Any] | None) -> str:
    rec = record or {}
    if rec.get("state") == "agrees":
        return "plan conformance: the draft carries exactly the session stage 1 served"
    if rec.get("state") == "not_compared":
        return f"plan conformance: not compared — {rec.get('reason')}"
    parts = [f"missing {', '.join(m['movement_key'] for m in rec.get('missing') or [])}"] if rec.get("missing") else []
    parts += [f"extra {', '.join(m['movement_key'] for m in rec.get('extra') or [])}"] if rec.get("extra") else []
    parts += [str(rec.get("reason"))] if rec.get("failed") else []
    return f"plan conformance {'FAILED' if rec.get('failed') else 'FLAGGED'}: " + "; ".join(parts)
