"""session_deviations.py — what he did off script in one session, and why it matters (#6478).

WHY THIS EXISTS

Owner ruling 1 (2026-11-30, recorded on #6014), the coaching half: "If I go off script that's on me and I think in
reflections and interviews you would want to ask me and learn why and help me understand the science. Me making poor
choices in changing on the fly should not become an established pattern." The engine half (a performed set above the
prescription never sets the next load or floor) is #6468. This module is the read the coaching half stands on: for
ONE performed Hevy workout against the routine that was pushed for it, the meaningful off-script choices, each with a
one-line reason it matters, so a debrief can ask him once and explain once instead of either missing the deviation or
absorbing it as the plan.

A DEVIATION IS NEVER THE NEXT PRESCRIPTION (`RULE`). Nothing here feeds a load, a floor, a set count or a dose: the
output is a question for him and a line of science, owner-only, on the coach-session packet.

NO SECOND COUNT

  * set counts, the skipped slots, the added exercises and the effort grade come from the workout row's stored
    `adherence` (`health.adherence_calc.calculate_adherence`, computed at ingest against the same routine):
    `movements[].programmed_working_sets / performed_working_sets`, `missing`, `extra`, `substituted_by` and
    `intensity.sets_over_ceiling` (above the ceiling PLUS the charter's tolerance, so a set the charter calls "not a
    breach" is never named here);
  * the top set is `stall_detector.top_working_set` (the one heaviest-working-set rule) and the prescribed rep range
    is `load_ramp._rep_range_of` (the one IR rep-range reader, `rep_range_start/end` before `reps`, #6463's gap);
  * only the per-set LOAD comparison is read here, because the stored adherence keeps no per-set loads.

WHAT COUNTS AS MEANINGFUL (platform defaults, stated once)

  ramp_top_set        the first working set at or under the prescribed load, a later one above it by more than
                      `LOAD_TOLERANCE_KG` (half of one 5-lb plate step: unit rounding is not a deviation);
  load_above          the first working set already above the prescribed load by more than that;
  effort_over_ceiling a set graded over the ceiling plus tolerance, on a lift with no load item (a load item carries
                      its RPE and says so);
  sets_added          more working sets than prescribed;
  exercise_added      a lifting exercise the routine did not name and no same-purpose swap explains;
  cardio_over_dose    the routine's cardio blocks (and any unprogrammed cardio block done beside them) ran past
                      `CARDIO_OVER_RATIO` x the prescribed minutes AND at least `CARDIO_OVER_EXTRA_MIN` more; an
                      unprogrammed walk on a day with no cardio prescribed is the steps floor, never a deviation;
  slot_skipped        a prescribed slot with no performed set and no swap.

At most `MAX_ITEMS` are returned, the heaviest-consequence kinds first (`PRIORITY`); `not_shown` counts the rest.
Pure: rows in, dict out, no clock, no AWS. The charter is read through an injectable getter (`charter_get`).
"""

from __future__ import annotations

from typing import Any, Callable

from training.intensity_prescription import is_working_set
from training.load_ramp import _rep_range_of
from training.stall_detector import top_working_set

ISSUE = "#6478"
MAX_ITEMS = 3
KG_PER_LB = 0.45359237
LOAD_TOLERANCE_KG = 2.5 * KG_PER_LB  # half a 5-lb step: an lb/kg rounding is never "above the prescription"
CARDIO_OVER_RATIO = 1.5
CARDIO_OVER_EXTRA_MIN = 10

RAMP, LOAD, EFFORT, CARDIO, SETS, EXTRA, SKIPPED = (
    "ramp_top_set",
    "load_above",
    "effort_over_ceiling",
    "cardio_over_dose",
    "sets_added",
    "exercise_added",
    "slot_skipped",
)
PRIORITY = (RAMP, LOAD, EFFORT, CARDIO, SETS, EXTRA, SKIPPED)

RULE = (
    "A deviation is never the next prescription: what he did off script does not set the next load, floor, set count "
    "or dose (owner ruling 1, 2026-11-30; the engine half is #6468). Ask once, explain once, record his reason."
)


def _num(v: Any) -> float | None:
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def _lb(kg: float | None) -> str:
    return "?" if kg is None else f"{round(kg / KG_PER_LB)}"


def _reps(rng: tuple[int, int] | None) -> str:
    if not rng:
        return ""
    lo, hi = rng
    return f" × {lo}" if lo == hi else f" × {lo}–{hi}"


def _rpe(v: float | None) -> str:
    return "" if v is None else f" at RPE {v:g}"


def _why(kind: str, charter_get: Callable[[str, Any], Any], below_floor: bool = False) -> tuple[str, str]:
    """(one-line reason it matters, the charter key it rests on) — the science in his program's own terms."""
    if kind in (RAMP, LOAD):
        n = (charter_get("progression.gain_rule", {}) or {}).get("consecutive_same_type_exposures") or "consecutive"
        floor = " Reps under the floor stop counting as the slot's stimulus and the grind is mostly fatigue." if below_floor else ""
        head = (
            "One heavy top set adds fatigue without adding working-set stimulus, and a deficit recovers from it slowly."
            if kind == RAMP
            else "In a deficit recovery is the scarce resource, and a load taken on the day spends it before the next session."
        )
        return (
            f"{head}{floor} A step is earned by {n} same-type sessions topping the rep range at or under the ceiling, "
            "which is what makes it repeatable.",
            "progression.gain_rule",
        )
    if kind == EFFORT:
        tol = charter_get("effort_ceilings.overage_tolerance_rpe", None)
        tail = f" (the ceiling plus {tol:g} RPE)" if isinstance(tol, (int, float)) else ""
        return (
            f"Sets past the ceiling{tail} buy little more stimulus than sets at it but cost far more fatigue, "
            "which a deficit pays back slowly.",
            "effort_ceilings",
        )
    if kind == CARDIO:
        return (
            "Cardio far past the dose adds fatigue that competes with lifting recovery (the interference effect), "
            "and the dose is already sized against the deficit.",
            "cardio_menu.placement",
        )
    if kind in (SETS, EXTRA):
        cap = (charter_get("split.session_minutes", {}) or {}).get("lifting_ceiling")
        cap_txt = f" and the {cap}-minute session ceiling" if cap else ""
        return (
            f"Sets past the prescribed dose give diminishing returns and draw on the next session's recovery{cap_txt}; "
            "a lasting want for more sets goes through the set-raise proposal, not the day.",
            "progression.set_raise_proposal",
        )
    per_wk = ((charter_get("split.frequency", {}) or {}).get("each_major_muscle_per_wk")) or "the planned"
    return (
        f"A skipped slot leaves that muscle short of its {per_wk}x weekly stimulus, which is what holds muscle in a deficit.",
        "split.frequency",
    )


def _item(kind: str, name: str, said: str, charter_get: Callable[[str, Any], Any], size: float, **extra: Any) -> dict[str, Any]:
    why, source = _why(kind, charter_get, bool(extra.get("below_rep_floor")))
    return {"kind": kind, "movement": name, "said": said, "why": why, "why_source": source, "_size": size, **extra}


def _working(sets: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return [s for s in sets or [] if isinstance(s, dict) and is_working_set(s)]


def _load_item(name: str, block: Any, sets: list[dict[str, Any]], mv: dict[str, Any], cg: Callable) -> dict[str, Any] | None:
    """A ramp to a heavier top set, or a session worked above the prescribed load; None when neither."""
    presc = [s for s in getattr(block, "sets", []) or [] if str(getattr(s, "type", "normal") or "normal").lower() != "warmup"]
    presc_kg = max((w for w in (_num(getattr(s, "weight_kg", None)) for s in presc) if w is not None), default=None)
    loads = [(_num(s.get("weight_kg")), s) for s in _working(sets)]
    loads = [(w, s) for w, s in loads if w is not None]
    if presc_kg is None or not loads:
        return None
    top = top_working_set([s for _w, s in loads])
    top_kg = _num(top.get("weight_kg"))
    if top_kg is None or top_kg <= presc_kg + LOAD_TOLERANCE_KG:
        return None
    rng = _rep_range_of(getattr(block, "sets", None))
    first_kg = loads[0][0]
    kind = RAMP if first_kg is not None and first_kg <= presc_kg + LOAD_TOLERANCE_KG else LOAD
    below = bool(rng and top.get("reps") is not None and top["reps"] < rng[0])
    over = int(((mv.get("intensity") or {}).get("sets_over_ceiling")) or 0) > 0
    verb = "climbed to" if kind == RAMP else "worked at"
    said = f"{name} {verb} {_lb(top_kg)} lb × {top.get('reps')}{_rpe(top.get('rpe'))} against {_lb(presc_kg)} lb{_reps(rng)}"
    said += ", under the rep floor" if below else ""
    said += ", past the effort ceiling" if over else ""
    return _item(kind, name, said, cg, top_kg - presc_kg, below_rep_floor=below, over_ceiling=over)


def _minutes(sets: list[dict[str, Any]] | None) -> float:
    return sum((_num(s.get("duration_sec") or s.get("duration_seconds")) or 0.0) for s in sets or [] if isinstance(s, dict)) / 60


def _is_cardio_block(sets: list[dict[str, Any]]) -> bool:
    """A timed block with no reps and no load — a machine block; a carry carries a load and stays a lift."""
    work = _working(sets)
    return bool(work) and all(not s.get("reps") and not _num(s.get("weight_kg")) and _minutes([s]) > 0 for s in work)


def _cardio_item(ir: Any, adherence: dict[str, Any], tmap: dict[str, str], by_tid: dict, extra: list[str]) -> dict[str, Any] | None:
    cardio_keys = {m.get("movement_key") for m in adherence.get("movements") or [] if m.get("kind") == "cardio"}
    blocks = [b for b in getattr(ir, "exercises", []) or [] if getattr(b, "movement_key", None) in cardio_keys]
    presc = sum((_num(getattr(s, "duration_seconds", None)) or 0.0) for b in blocks for s in getattr(b, "sets", []) or []) / 60
    if not blocks or presc <= 0:
        return None  # no cardio prescribed: an unprogrammed walk is the steps floor, never a deviation
    tids = {tmap.get(b.movement_key) for b in blocks} | {t for t in extra if _is_cardio_block(by_tid.get(t, []))}
    done = sum(_minutes(by_tid.get(t, [])) for t in tids if t)
    if done < presc * CARDIO_OVER_RATIO or done - presc < CARDIO_OVER_EXTRA_MIN:
        return None
    return {"done": round(done), "prescribed": round(presc)}


def _charter_value(dotted: str, default: Any = None) -> Any:
    from training.training_charter import charter_value

    return charter_value(dotted, default)


def read(
    ir: Any,
    performed: dict[str, Any],
    adherence: dict[str, Any],
    template_for: dict[str, str],
    *,
    titles: dict[str, str] | None = None,
    charter_get: Callable[[str, Any], Any] | None = None,
) -> dict[str, Any]:
    """The session's off-script choices, at most `MAX_ITEMS`, heaviest consequence first.

    `performed` is the normalized workout row (`exercises[].template_id / name / sets`); `template_for` maps each IR
    movement_key to the Hevy template id the routine was pushed as (alias-resolved by the caller, as adherence does);
    `titles` names a slot with no performed exercise. Returns {deviations, not_shown, question, rule}.
    """
    cg = charter_get or _charter_value
    titles = dict(titles or {})
    by_tid: dict[str, list[dict[str, Any]]] = {}
    names: dict[str, str] = {}
    for ex in performed.get("exercises") or []:
        tid = str(ex.get("template_id") or "")
        if tid:
            by_tid.setdefault(tid, []).extend(ex.get("sets") or [])
            names.setdefault(tid, str(ex.get("name") or ex.get("title") or ""))
    mvs = {m.get("movement_key"): m for m in adherence.get("movements") or [] if isinstance(m, dict)}
    items: list[dict[str, Any]] = []
    for block in getattr(ir, "exercises", []) or []:
        key = getattr(block, "movement_key", "") or ""
        mv = mvs.get(key) or {}
        if mv.get("kind") == "cardio":
            continue
        tid = str(((mv.get("substituted_by") or {}).get("template_id")) or template_for.get(key) or "")
        name = names.get(tid) or titles.get(key) or key.replace("_", " ").capitalize()
        load = _load_item(name, block, by_tid.get(tid, []), mv, cg)
        if load:
            items.append(load)
        intensity = mv.get("intensity") or {}
        if not load and int(intensity.get("sets_over_ceiling") or 0) > 0:
            said = f"{name} went to RPE {intensity.get('max_rpe')} against a ceiling of {intensity.get('ceiling_rpe')}"
            items.append(_item(EFFORT, name, said, cg, float(intensity.get("max_overage") or 0)))
        presc_n, done_n = mv.get("programmed_working_sets"), mv.get("performed_working_sets")
        if isinstance(presc_n, (int, float)) and isinstance(done_n, (int, float)) and done_n > presc_n:
            said = f"{name} got {int(done_n)} working sets against {int(presc_n)} prescribed"
            items.append(_item(SETS, name, said, cg, float(done_n - presc_n)))
        if key in (adherence.get("missing") or []):
            items.append(_item(SKIPPED, name, f"{name} was prescribed and not done", cg, 0.0))
    extra = [str(t) for t in adherence.get("extra") or []]
    for tid in extra:
        work = _working(by_tid.get(tid, []))
        if work and not _is_cardio_block(by_tid.get(tid, [])):
            name = names.get(tid) or tid
            said = f"{name} was added: {len(work)} working set{'s' if len(work) != 1 else ''} not in the routine"
            items.append(_item(EXTRA, name, said, cg, float(len(work))))
    cardio = _cardio_item(ir, adherence, template_for, by_tid, extra)
    if cardio:
        said = f"Cardio ran {cardio['done']} min against {cardio['prescribed']} prescribed"
        items.append(_item(CARDIO, "cardio", said, cg, float(cardio["done"] - cardio["prescribed"])))
    items.sort(key=lambda i: (PRIORITY.index(i["kind"]), -i["_size"]))
    shown = [{k: v for k, v in i.items() if k != "_size"} for i in items[:MAX_ITEMS]]
    question = f"{shown[0]['said']} — what was going on?" if shown else None
    return {"deviations": shown, "not_shown": max(0, len(items) - MAX_ITEMS), "question": question, "rule": RULE}
