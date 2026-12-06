"""pain_return.py — a lift back after a pain-related exclusion returns on a per-lift ramp, never at its full old load (#6469).

LIVE only (reached from `live_session.for_live_draft` and `live_load.set_loads`, which return first in shadow).

THE DEFECT (2026-11-30 Hevy workflows review, finding year-8; simulation t4b). `live_load.layoff` measures the gap between ANY
two sessions. A squat the joint rule routed out for six weeks while every other lift was trained therefore had no layoff: the
first squat back read its last same-role exposure through `live_load.same_role` and was prescribed at exactly the pre-route
load, at the role's normal effort, with no ramp.

THE RECORD (`note`, `record`, `drafted_record`, `index_field`). Every live draft records what it kept out for pain:
  * the joint rule's `avoid` flags (the flagged lift itself, whether or not today's session serves it) and every lift the joint
    rule routed or skipped above the mild line (`live_program.apply_joint_rule`);
  * the session fit's `pain` and `discomfort` swaps and skips (`live_session.fit_exposures`) — a fresh note-layer pain flag
    reaches both through the same pain exclusion;
  * the chat draft's joint rule (`live_custom.plan`) records the same way;
  * stage 2's joints critic: a pain flag it vetoes and the owner did not override (`stage2`).
The record ({template id or catalog key: why}) rides the engine draft's live mark
(`inputs_snapshot.session_prescription.live_session.pain_excluded`) or the chat draft's `inputs_snapshot["pain_excluded"]`,
and, through `routine_repo.versioned_items`, the routine-index row as a list — so ONE Query of the index reads a window of
them (`read`).
A row WITHOUT the field is a draft that recorded nothing either way (a draft written before #6469, a shadow draft): its day is
UNRECORDED, never read as "no pain".

THE PER-LIFT GAP (`plan`). Days between THIS lift's own exposures (every role), never the whole training record. The draft
being made is exposure 1 when the gap ending today had a pain exclusion on record; the two sessions after it are exposures 2
and 3 (the OD1 return caps' own count, `layoff_tiers.EXPOSURE_CAPS`).

THE RAMP (`ramp`; every line from the charter's `layoff_ladder` through `layoff_tiers`, the caps from `EXPOSURE_CAPS`):
  * exposure 1 — a per-lift gap on the ladder's re-entry rung or past it (`reentry_from_days`+): `reentry_lighter_pct` under
    the last load before the gap, down to the implement; a shorter one holds that load. RPE <= `rpe_max` and the stop line;
  * exposures 2 and 3 rebuild — halfway back, then the old load — never above it, and never under the session he came back
    at. A rebuild step waits when the previous session back fell under the rep floor, or when the day holds every load (a
    slump, a strained day);
  * the normal model's step down still wins (the lighter of the two); the old load is never the first session back.

UNKNOWN (owner boundary on #6014: a conservative fallback where verified pain context is unavailable). The history could not
be read (`READ_FAILED`), or a day in the gap was drafted with no record: a per-lift gap at or past the ladder's hold line
(`hold_from_days`) with other training inside it is treated with the same ramp (RPE capped, no stop line — no pain is claimed).
A gap with no training in it at all is a whole layoff, which the ladder's own first-session-back rule already answers.
Outside a Lambda with nothing injected nothing is read (`NOT_READ`) and nothing here runs — the laptop / test path, like the
fresh pain read (`fresh_pain`).

KNOWN, NO PAIN. A lift merely rotated out (every day in its gap recorded, none naming it) follows the normal ladder, unchanged.
AN OPEN FLAG. The joint rule keeps excluding the lift; this module only shapes a lift that IS served.

SOFTWARE, NOT CLINICAL. Every line says what the software did and why (a pain-route pause on record, or a gap whose cause it
could not read). None says anything about his body.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any

logger = logging.getLogger(__name__)

ISSUE = "#6469"
SNAPSHOT_KEY = "pain_excluded"
"""`inputs_snapshot[SNAPSHOT_KEY]` ({id: why}), the live mark's record, and the routine-index row's field (a list of ids)."""
FIT_CODES = ("pain", "discomfort")
"""The session fit's swap / skip codes that are a pain-related exclusion (`live_session._blocked`)."""
READ, READ_FAILED, NOT_READ = "read", "read_failed", "not_read"
CAUSE_PAIN, CAUSE_UNKNOWN = "pain", "unknown"
JOINTS_CRITIC = "joints_tendons"
_PAIN_METRIC = re.compile(r"pain_flag\[(\d+)\]")
_EPS_KG = 0.2


# ── the record ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def note(ctx: dict[str, Any] | None, why: str, *, key: Any = None, lib_id: Any = None) -> None:
    """IN PLACE on `ctx`: the lift `key` (a catalog key) or `lib_id` (a library id) was kept out of this draft for pain."""
    if ctx is None:
        return
    lib = ctx.get("lib") or {}
    if lib_id is not None:
        ident = str(((lib.get("movements") or {}).get(lib_id) or {}).get("template_id") or "").upper()
    else:
        from training.live_load import tid_of

        ident = tid_of(key, ctx.get("catalog") or {}, lib, ctx.get("idx")) if key else ""
        ident = ident or (str(key) if key else "")
    if ident:
        ctx.setdefault(SNAPSHOT_KEY, {}).setdefault(ident, str(why))


def record(ctx: dict[str, Any] | None) -> dict[str, str] | None:
    """The draft's record: {id: why}, empty when nothing was kept out; None when the live fit did not run (unrecorded)."""
    if ctx is None:
        return None
    return dict(sorted((ctx.get(SNAPSHOT_KEY) or {}).items()))


def drafted_record(snap: dict[str, Any] | None) -> dict[str, str] | None:
    """The draft's record off its inputs_snapshot: the chat draft's own (`stamp`), else the engine draft's live mark
    (`session_prescription.live_session`, where `for_live_draft` stores it); None when the draft carries none."""
    from training.live_session import MARK

    s = snap if isinstance(snap, dict) else {}
    rec = s.get(SNAPSHOT_KEY)
    if not isinstance(rec, dict):
        rec = (((s.get("session_prescription") or {}).get(MARK)) or {}).get(SNAPSHOT_KEY)
    return rec if isinstance(rec, dict) else None


def stamp(ir: Any, ctx: dict[str, Any] | None) -> None:
    """IN PLACE: the chat draft's record onto its inputs_snapshot (the engine draft carries it on its live mark)."""
    rec = record(ctx)
    if rec is not None and isinstance(getattr(ir, "inputs_snapshot", None), dict):
        ir.inputs_snapshot[SNAPSHOT_KEY] = rec


def stage2(critics: dict[str, Any] | None) -> set[str]:
    """The catalog keys stage 2's joints critic vetoed for an open pain flag (`pain_flag[i]` true, not dismissed) on a verdict
    the owner did not override. Read off the stored critics record (`plan_stage2_run`), so no second reader."""
    rec = critics or {}
    joints = next((v for v in rec.get("verdicts") or [] if isinstance(v, dict) and v.get("critic") == JOINTS_CRITIC), None)
    if joints is None or (joints.get("verdict") == "veto" and joints.get("owner_override")):
        return set()
    nums = (rec.get("packet_numbers") or {}).get(JOINTS_CRITIC) or {}
    drafted = rec.get("draft_exercises") or []
    out = set()
    for metric, value in nums.items():
        m = _PAIN_METRIC.fullmatch(str(metric))
        if not m or value is not True or nums.get(f"pain_dismissed[{m.group(1)}]") is True:
            continue
        i = int(m.group(1))
        key = (drafted[i] or {}).get("movement_key") if i < len(drafted) and isinstance(drafted[i], dict) else None
        if key:
            out.add(str(key))
    return out


def index_field(ir: Any) -> list[str] | None:
    """The routine-index row's `pain_excluded`: the draft's record plus stage 2's pain vetoes, or None when the draft carries
    no record (a draft before #6469, a shadow draft) — its day then reads UNRECORDED, never clear."""
    snap = getattr(ir, "inputs_snapshot", None) or {}
    rec = drafted_record(snap)
    if rec is None:
        return None
    return sorted({str(k) for k in rec} | stage2(snap.get("critics")))


# ── the read ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def lookback_days() -> int:
    """The window read: the live model's `history_days` plus a week (every gap the live model can reach starts inside it)."""
    from training import live_settings

    return int(live_settings.value("history_days")) + 7


def read(inputs: Any, target: str, workouts: Any = None) -> dict[str, Any]:
    """The pain-exclusion history for a draft on `target`. Never raises. `inputs.pain_history` (a list of routine-index rows)
    injects it; else ONE Query of the routine index inside a Lambda; else nothing is read (`NOT_READ`). {state, from, days:
    {day: [ids] | None (drafted, no record)}, trained: [days he logged a loaded session]}."""
    from common.pacific_time import parse_day_key, shift_day_key

    if parse_day_key(str(target or "")) is None:  # no session day to read for: nothing read, nothing claimed
        return {"state": NOT_READ, "from": "", "days": {}, "trained": [], "issue": ISSUE}
    start = shift_day_key(target, -lookback_days())
    out: dict[str, Any] = {"state": NOT_READ, "from": start, "days": {}, "trained": _trained(workouts, target), "issue": ISSUE}
    given = getattr(inputs, "pain_history", None)
    try:
        if given is not None:
            rows, cut = list(given), False
        elif os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
            from training import routine_repo

            rows, cut = routine_repo.index_rows(start, target, routine_repo.LIST_SCAN_CAP)
        else:
            return out
    except Exception as e:  # noqa: BLE001 — an unread history is UNKNOWN, never "no pain"
        logger.warning(f"pain_return: the routine-index read failed ({type(e).__name__}) — every per-lift gap is unknown")
        return out | {"state": READ_FAILED}
    if cut:
        return out | {"state": READ_FAILED}
    days: dict[str, list[str] | None] = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        day = str(r.get("target_date") or "")[:10]
        if not day or not start <= day <= target:
            continue
        got = r.get(SNAPSHOT_KEY)
        if got is None:
            days.setdefault(day, None)
        else:
            days[day] = sorted(set(days.get(day) or []) | {str(x) for x in got})
    return out | {"state": READ, "days": days}


def _trained(workouts: Any, target: str) -> list[str]:
    from training.live_load import _day

    return sorted(
        {_day(w) for w in workouts or [] if _day(w) and _day(w) < target and any(x.get("sets") for x in w.get("exercises") or [])}
    )


def cause(history: dict[str, Any] | None, ids: set[str], start: str, end: str) -> str | None:
    """Why this lift was out over (start, end]: `pain` (a draft in the window recorded it), `unknown` (the history is unread,
    or a drafted day in the window carries no record, or the window starts before the read), else None (known: not for pain)."""
    h = history or {}
    if h.get("state") in (None, NOT_READ):
        return None
    if h.get("state") != READ:
        return CAUSE_UNKNOWN
    unknown = start < str(h.get("from") or "")
    for day, got in (h.get("days") or {}).items():
        if start < day <= end:
            if got is None:
                unknown = True
            elif ids & set(got):
                return CAUSE_PAIN
    return CAUSE_UNKNOWN if unknown else None


def plan(all_rows: list[dict[str, Any]], ids: set[str], target: str, history: dict[str, Any] | None) -> dict[str, Any] | None:
    """Where this lift stands on a return ramp: {exposure (1-3), gap_days, cause, pre (the last day before the gap)} or None.
    `all_rows`: the lift's exposures of every role. An unknown cause counts only for a gap at or past the ladder's hold line
    with other training inside it (a gap with none is a whole layoff — the ladder's own rule)."""
    from common.pacific_time import parse_day_key

    from training import layoff_tiers as lt

    dates = sorted({str(r.get("date") or "") for r in all_rows or [] if str(r.get("date") or "") < target}, reverse=True)
    points = [target] + [d for d in dates if d]
    trained = set((history or {}).get("trained") or ())
    for n in range(1, int(lt.EXPOSURE_CAPS["exposures"]) + 1):
        if len(points) <= n:
            return None
        end, start = points[n - 1], points[n]
        a, b = parse_day_key(start), parse_day_key(end)
        if a is None or b is None:
            return None
        gap = (b - a).days
        why = cause(history, ids, start, end)
        if why == CAUSE_UNKNOWN and (gap < lt.hold_from_days() or not any(start < d < end for d in trained)):
            why = None
        if why:
            return {"exposure": n, "gap_days": gap, "cause": why, "pre": start}
    return None


# ── the ramp ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _clause(n: int, mode: str, why: str) -> str:
    total = int(_caps()["exposures"])
    head = {"down": "Lighter today", "up": "Heavier", "hold": "Same load"}[mode]
    words = "back after a pain-route pause" if why == CAUSE_PAIN else "back on this lift after a gap"
    if n == 1:
        return f"{head}: {words}, rebuild over {total} sessions."
    return f"{head}: rebuilding, {words}."


def _caps() -> dict[str, Any]:
    from training import layoff_tiers as lt

    return lt.EXPOSURE_CAPS


def targets(pre_kg: float, gap_days: int, equipment: str | None) -> list[float]:
    """The ramp's loads for exposures 1, 2 and 3 from the last load before the gap: the re-entry rung's lighter start (or the
    same load under it), halfway back, the old load. Down to the implement; never above the old load."""
    from training import layoff_tiers as lt
    from training.live_load import _floor_to_implement

    first = pre_kg
    if gap_days >= lt.reentry_from_days():
        first = _floor_to_implement(pre_kg * (1 - float(lt.ladder()["reentry_lighter_pct"]) / 100.0), equipment)
    mid = max(first, _floor_to_implement(first + (pre_kg - first) / 2.0, equipment))
    return [min(first, pre_kg), min(mid, pre_kg), pre_kg]


def _reference(rows: list[dict[str, Any]], all_rows: list[dict[str, Any]], pre: str, rep_lo: int, equipment: str | None) -> Any:
    """The last exposure on or before `pre`: today's role first (`rows`, read on script), else any role."""
    from training.live_load import on_script

    got = next((r for r in rows or [] if r["date"] <= pre), None)
    if got is None:
        older = [r for r in all_rows or [] if str(r.get("date") or "") <= pre]
        read = on_script(older[:1], rep_lo, equipment) if older else []
        got = read[0] if read else None
    return got


def ramp(
    e: dict[str, Any],
    d: dict[str, Any] | None,
    rows: list[dict[str, Any]],
    all_rows: list[dict[str, Any]],
    history: dict[str, Any] | None,
    ids: set[str],
    target: str,
    rep_lo: int,
    equipment: str | None,
    hold: str | None = None,
) -> dict[str, Any] | None:
    """One lift on its return ramp (module doc): the load decision that replaces `d`, or None (not on a ramp, or no load before
    the gap to ramp from — the engine's own load then stands, still capped). IN PLACE on `e`: the effort cap and, after a
    pain-route pause, the stop line."""
    from training.live_load import _top

    where = plan(all_rows, ids, target, history)
    if where is None:
        return None
    caps, n = _caps(), int(where["exposure"])
    e["live_effort"] = min(int(caps["rpe_max"]), int(e.get("live_effort") or 99))
    if where["cause"] == CAUSE_PAIN and not e.get("live_stop"):
        from training import live_safety

        e["live_stop"] = live_safety.stop_line(None)
    e["live_pain_return"] = where
    ref = _reference(rows, all_rows, where["pre"], rep_lo, equipment) if rows else None
    if ref is None:  # no same-role exposure in the window: the engine's own per-movement load stands (capped above)
        return None
    pre_kg = float(_top(ref)["kg"])
    kg = targets(pre_kg, int(where["gap_days"]), equipment)[n - 1]
    last = rows[0] if rows and rows[0]["date"] > where["pre"] else None  # the previous session back, same role
    if last is not None:
        back_kg = float(_top(last)["kg"])
        waits = bool(hold) or _top(last)["reps"] < rep_lo  # a hold day, or the last session back under the rep floor
        kg = back_kg if waits else max(min(kg, pre_kg), back_kg)  # the rebuild only climbs from the session he came back at
    if d is not None and d.get("mode") == "down" and d.get("kg"):
        kg = min(kg, float(d["kg"]))  # the normal model's step down still wins
    ref_kg = float(_top(rows[0])["kg"]) if rows else pre_kg
    mode = "down" if kg < ref_kg - _EPS_KG else ("up" if kg > ref_kg + _EPS_KG else "hold")
    paused = "pain-route pause" if where["cause"] == CAUSE_PAIN else "gap on this lift (its cause is not on record)"
    why = (
        f"exposure {n} of {caps['exposures']} after a {where['gap_days']}-day {paused}: RPE <= {caps['rpe_max']}, never the old load first"
    )
    return {"kg": kg, "mode": mode, "why": why, "clause": _clause(n, mode, where["cause"]), "pain_return": where | {"pre_kg": pre_kg}}
