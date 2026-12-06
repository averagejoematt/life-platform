"""critics_apply.py — applying the critics' `change` verdicts to a routine IR (#3752, #4149).

Extracted from `coach.critics` (#4149; the #4112 sibling precedent — that module was nearing
its size ceiling). `critics.apply_changes` re-exports `apply_changes` from here unchanged, so
every caller and test still reads it through `coach.critics`.

THE FLOOR CLAMP (#4149). On 2026-09-23 the joints critic cut squat_barbell to 36 kg and the
commit gate then refused the draft against its 48 kg subtract-only floor — a red-team change
that produced an uncommittable routine. `apply_changes(..., set_floors=...)` takes the commit
gate's own per-set floors (`mcp.hevy_prescription_gate.critic_set_floors`) and holds every
working set a change touched at that floor, naming the clash on the change record
(`conflict`, prose) and stating it as data (`clamped_to_floor`, `requested_kg`, `floor_kg`,
`clamped_sets` — the machine-readable form the #4149 acceptance asks for, so a reader of the
stored record never has to parse the sentence). A load change the floor swallows whole is
`applied: False` — surfaced, never an uncommittable draft.

PURE but for one read: no I/O, and no import of `coach.critics` (which imports this module). The cardio swap
(#5428) composes its note through `cardio_note.compose`, which reads the training charter.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from training.rep_scheme import is_below_floor

# `change` grammar — the only fields a critic may move, and the only ones `apply_changes`
# knows how to move. Anything else is recorded as `unapplied` and never silently dropped.
CHANGE_FIELD_RE = re.compile(r"^(exercises\[(\d+)\]\.(weight_lbs|set_count|reps|drop|movement_key)|session\.total_sets)$")
# #4387: `movement_key` swaps a timed cardio block's modality (the joints critic's treadmill -> cycling),
# the sets and their durations untouched. Only these targets, and only on a block that is timed.
SWAPPABLE_CARDIO = ("cycling",)
# #4161 RULING (the 2026-09-24 red team, owner-approved: "drop" was its primary recommendation): NO critic adds
# sets. The rate advocate's "+1 set" is DROPPED, not restricted — in a deficit 20 vs 12 sets/week gave identical
# lean-mass retention (Roth 2023 SJMSS 33(1):20 doi:10.1111/sms.14237), so an added set buys nothing the evidence
# can see. Was 3 (#4149). A `session.total_sets` change ABOVE the draft is refused by name, never applied.
MAX_ADDED_SETS = 0
_LBS_PER_KG = 2.2046226218


def _label(ex: Any) -> str:
    tag = getattr(ex, "rationale_tag", "") or ""
    key = getattr(ex, "movement_key", "") or ""
    return (tag if tag and tag != "custom" else key) or "?"


# #4149/#4065: the commit gate's floor comparison. This module cannot import mcp/, so #4149
# mirrored the gate's 0.05 kg tolerance here and a test held the two numbers equal. Both sides
# now call the ONE predicate on the bundled side — `training.rep_scheme.is_below_floor` (imported
# above), the gap rounded to whole plate steps — so there is no second number to keep equal.


def apply_changes(ir: Any, verdicts: list[dict[str, Any]], *, set_floors: Callable[[Any], list] | None = None) -> list[dict[str, Any]]:
    """Apply every `change` verdict to the IR in place. Returns one record per change,
    `applied` True/False with the reason — an unapplied change is visible, never dropped.

    `set_floors(exercise)` (#4149) is the commit gate's own per-set floor in kg (None where no
    floor applies), injected by the caller from `mcp.hevy_prescription_gate.critic_set_floors`.
    After each change, every working set of the exercise it touched is held at that floor and
    the clash is NAMED on the record (`conflict`): no critic change may produce a draft the
    subtract-only gate refuses. A load change the floor swallows whole is `applied: False`."""
    records: list[dict[str, Any]] = []
    for v in _expanded(verdicts):
        if v.get("verdict") != "change" or not v.get("field"):
            if v.get("verdict") == "change":
                records.append(
                    {
                        "critic": v["critic"],
                        "field": None,
                        "applied": False,
                        "why": "change carried no mechanical field — coach must act on it",
                    }
                )
            continue
        m = CHANGE_FIELD_RE.match(v["field"])
        rec = {"critic": v["critic"], "field": v["field"], "to": v.get("to"), "applied": False, "why": None}
        if not m:
            rec["why"] = "field outside the change grammar"
            records.append(rec)
            continue
        try:
            before = _loads(ir)
            working_before = _working_counts(ir)
            rec["applied"], rec["why"] = _apply_one(ir, m, v.get("to"))
            if set_floors is not None and rec["applied"]:
                _hold_at_floors(ir, m, set_floors, rec, before, v["critic"])
            if rec["applied"]:
                _write_clauses(ir, m, v, before, working_before, rec)
        except Exception as e:  # noqa: BLE001
            rec["why"] = f"{type(e).__name__}: {e}"
        records.append(rec)
    return records


def _working_counts(ir: Any) -> dict[int, int]:
    from training.warmup_sets import working_set_count

    return {id(ex): working_set_count(getattr(ex, "sets", None)) for ex in getattr(ir, "exercises", None) or []}


def _write_clauses(
    ir: Any, m: "re.Match[str]", v: dict[str, Any], before: list, working_before: dict[int, int], rec: dict[str, Any]
) -> None:
    """#5428 (HEVY_NOTE_STANDARD §3.8): an APPLIED change writes one plain clause on the exercise it changed —
    `2 sets today: first time in 5 weeks.` — and nothing else reaches the wire (the verdict is stored). The set
    count in the clause is the exercise's WORKING rows after the change, so text and rows agree. A swap carries its
    composed cardio note instead; a drop leaves no exercise to write on. The exercises written are named on the
    record (`clauses`)."""
    from training import session_block
    from training.hevy_note_grammar import NO_JUMPS
    from training.layoff_tiers import EXPOSURE_CAPS
    from training.warmup_sets import working_set_count

    field = m.group(3) or "total_sets"
    if field in ("drop", "movement_key"):
        return
    prior = dict(before)
    written: list[dict[str, Any]] = []
    for ex in getattr(ir, "exercises", None) or []:
        working = working_set_count(getattr(ex, "sets", None))
        gap = session_block.layoff_gap(v, _previous_date(ir, ex), getattr(ir, "target_date", None))
        reason = session_block.change_reason(v, gap)
        if field in ("set_count", "total_sets"):
            if working == working_before.get(id(ex)):
                continue
            if session_block.is_layoff(v) and session_block.layoff_capped(gap, getattr(ex, "notes", "")):
                # #5428 re-grade: a layoff set cap gets the capped exposure's effort treatment (RPE 7, `No jumps`), the
                # one `lift_note` gives a ramp-capped lift — never "last set RPE 9–10" under the +10 lb rule
                existing = next((ln for ln in str(getattr(ex, "notes", "") or "").split("\n") if ln.startswith(NO_JUMPS)), None)
                clause = session_block.capped_clause(working, gap, existing)
                ex.notes = session_block.add_capped_reason(getattr(ex, "notes", "") or "", clause, EXPOSURE_CAPS["rpe_max"])
                written.append({"movement_key": getattr(ex, "movement_key", None), "clause": clause, "effort_capped": True})
                continue
            clause = session_block.applied_clause(field, working_sets=working, reason=reason)
        else:
            idx = int(m.group(2))
            exercises = getattr(ir, "exercises", None) or []
            if idx >= len(exercises) or exercises[idx] is not ex:
                continue
            lighter = None
            if field == "weight_lbs":
                was = [w for w in prior.get(id(ex), []) if w is not None]
                now = [w for s in ex.sets if (w := getattr(s, "weight_kg", None)) is not None]
                if was and now and was == now:
                    continue  # the floor held every set: nothing moved, nothing to say
                lighter = not (was and now and max(now) > max(was))
            clause = session_block.applied_clause(field, lighter=lighter, reason=reason)
        if clause:
            ex.notes = session_block.add_reason(getattr(ex, "notes", "") or "", clause)
            written.append({"movement_key": getattr(ex, "movement_key", None), "clause": clause})
    if written:
        rec["clauses"] = written


def _previous_date(ir: Any, ex: Any) -> Any:
    """Hevy's PREVIOUS date for one exercise, off the draft's `inputs_snapshot["previous_loads"]` (None when absent)."""
    prev = ((getattr(ir, "inputs_snapshot", None) or {}).get("previous_loads") or {}).get(str(getattr(ex, "movement_key", "") or ""))
    return prev.get("date") if isinstance(prev, dict) else None


def _expanded(verdicts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each verdict, then one pseudo-verdict per `additional_changes` entry (#4387) — same critic, own record."""
    out: list[dict[str, Any]] = []
    for v in verdicts:
        out.append(v)
        extra = (v.get("additional_changes") or []) if v.get("verdict") == "change" else []
        for a in extra:
            # #6466: the metric rides along — the Hevy clause's reason is read from it (`session_block.change_reason`)
            out.append(
                {
                    "critic": v["critic"],
                    "verdict": "change",
                    "metric": a.get("metric"),
                    "field": a.get("field"),
                    "to": a.get("to"),
                    "additional": True,
                }
            )
    return out


def _loads(ir: Any) -> list[tuple[int, list]]:
    return [(id(ex), [getattr(s, "weight_kg", None) for s in ex.sets]) for ex in getattr(ir, "exercises", None) or []]


def _hold_at_floors(ir: Any, m: "re.Match[str]", set_floors: Callable[[Any], list], rec: dict[str, Any], before: list, critic: str) -> None:
    """Raise every working set the change touched back to the gate's floor, naming each clash.

    The clash is recorded twice on purpose: `conflict` is the sentence the Hevy notes carry
    (`critics.notes_block`); `clamped_to_floor` / `requested_kg` / `floor_kg` / `clamped_sets` are
    the same fact as data (#4149 acceptance box 2). `requested_kg` is the load the critic asked for
    (a `weight_lbs` change, converted; None for a set-count or drop change whose survivors sat
    under the floor), `floor_kg` the highest floor applied (the top set's), `clamped_sets` one row
    per set held (`set` is 1-based, as the sentence numbers it)."""
    prior = dict(before)
    clashes: list[str] = []
    rows: list[dict[str, Any]] = []
    for ex in getattr(ir, "exercises", None) or []:
        if [getattr(s, "weight_kg", None) for s in ex.sets] == prior.get(id(ex)):
            continue  # untouched by this change — the coach's own draft is the gate's business, not the clamp's
        floors = list(set_floors(ex) or [])
        for i, s in enumerate(ex.sets):
            f = floors[i] if i < len(floors) else None
            w = getattr(s, "weight_kg", None)
            if f is None or w is None or (getattr(s, "type", "normal") or "normal") == "warmup" or not is_below_floor(float(w), float(f)):
                continue
            clashes.append(f"{_label(ex)} set {i + 1} {float(w):.1f}kg < floor {float(f):.1f}kg")
            rows.append({"exercise": _label(ex), "set": i + 1, "requested_kg": round(float(w), 2), "floor_kg": round(float(f), 2)})
            s.weight_kg = float(f)
    if not clashes:
        return
    rec["conflict"] = f"{critic} vs the subtract-only floor: " + "; ".join(clashes) + " — clamped to the floor (#4149)"
    rec["clamped_to_floor"] = True
    rec["requested_kg"] = round(float(rec["to"]) / _LBS_PER_KG, 2) if m.group(3) == "weight_lbs" and rec.get("to") is not None else None
    rec["floor_kg"] = max(r["floor_kg"] for r in rows)
    rec["clamped_sets"] = rows
    if m.group(3) == "weight_lbs" and dict(_loads(ir)) == prior:
        rec["applied"], rec["why"] = (
            False,
            "conflict: the floor holds every working set this load change would move — surfaced, not applied",
        )


def _apply_one(ir: Any, m: "re.Match[str]", to: Any) -> tuple[bool, str | None]:
    exercises = getattr(ir, "exercises", None) or []
    if m.group(1) == "session.total_sets":
        if to == "hold":
            return False, "hold: no growth this week — the draft is not enlarged, nothing to trim automatically"
        target = int(to)
        from training.warmup_sets import is_warmup, working_set_count  # #5049: the cut is of WORKING sets

        current = sum(working_set_count(getattr(e, "sets", None)) for e in exercises)
        if target == current:
            return False, f"total_sets already {current}"
        if target > current:
            # #4161: the advocate's add-sets lane is closed — MAX_ADDED_SETS is 0 (Roth 2023)
            return False, f"refused: no critic adds sets ({current} -> {target}; MAX_ADDED_SETS={MAX_ADDED_SETS}, #4161 — Roth 2023)"
        # LIVE FINDING 2026-09-20 (routine 73bc228c v2): trimming from the LAST exercise backwards
        # took a 22 -> 18 cut entirely out of face pulls and hammer curls (3 -> 1 each) and left
        # the two 4-set anchors untouched — a deload shape no coach would write. Round-robin:
        # one set at a time from the exercise with the MOST sets (ties -> the later one), never
        # below one set per exercise, so a cut spreads across the session instead of hollowing
        # out its tail.
        while current > target:
            candidates = [ex for ex in exercises if working_set_count(ex.sets) > 1]
            if not candidates:
                break
            victim = max(candidates, key=lambda ex: (working_set_count(ex.sets), exercises.index(ex)))
            # the LAST working set goes; a programmed warm-up is never trimmed (#5049)
            last = max(i for i, st in enumerate(victim.sets) if not is_warmup(st))
            victim.sets.pop(last)
            current -= 1
        return current == target, None if current == target else f"could only trim to {current}"
    idx, attr = int(m.group(2)), m.group(3)
    if idx >= len(exercises):
        return False, f"exercises[{idx}] does not exist"
    ex = exercises[idx]
    if attr == "drop":
        exercises.pop(idx)
        return True, None
    if attr == "movement_key":
        if to not in SWAPPABLE_CARDIO or not any(getattr(s, "duration_seconds", None) for s in ex.sets):
            return False, f"refused: exercises[{idx}] is not a timed cardio block, or {to!r} is not a swap target (#4387)"
        ex.movement_key, ex.rationale_tag = str(to), "custom"
        # #5428: the swapped block's note is the cardio composer's (level, RPE + talk words, its why) — never an HR
        # target (the 120/105 bpm walking numbers predate two HR regime changes) and never an engine name or issue id
        ex.notes = _swapped_cardio_note(ir, ex)
        return True, None
    if attr == "weight_lbs":
        _set_top_load(ex, float(to) / _LBS_PER_KG)
        return True, None
    if attr == "reps":
        for s in ex.sets:
            if (getattr(s, "type", "normal") or "normal") != "warmup":
                s.reps = int(to)
        return True, None
    if attr == "set_count":
        # #5428: the count is of WORKING sets (the critic's own "3 -> 2 working sets"); a programmed warm-up row is
        # never popped. The old `len(ex.sets)` pop took a 3 W + 3 N block to 2 W + 0 N.
        from training.warmup_sets import is_warmup, working_set_count

        n = int(float(to))
        if n < 1:
            return False, "set_count below 1"
        current = working_set_count(ex.sets)
        if n > current:
            # #4161: MAX_ADDED_SETS = 0 is structural — a set_count ABOVE the draft is an addition, refused by name
            return False, f"refused: no critic adds sets (set_count {current} -> {n}; MAX_ADDED_SETS={MAX_ADDED_SETS}, #4161)"
        if current == n:
            return False, f"already {n} working set(s): nothing to cut"  # never reported applied when nothing moved
        while working_set_count(ex.sets) > n:
            last = max(i for i, st in enumerate(ex.sets) if not is_warmup(st))
            ex.sets.pop(last)
        return working_set_count(ex.sets) == n, None
    return False, "unreachable"


def _set_top_load(ex: Any, to_kg: float) -> None:
    """#6374, IN PLACE: a critic's `weight_lbs` change sets the TOP set — the heaviest working set and every set carried at
    it (straight sets are all top sets). A back-off keeps its −10 % relation to the NEW top (`program_structure.EXPOSURES
    ["heavy"]["back_off_pct"]`, the generator's own scheme) and is never raised by it: the lower of its load and the new
    top's back-off load, so one already under that is left alone. A drop-set row is kept as written unless it would sit over
    the new top. It wrote one load on every working set before: 225/205/205 with to=215 became 215/215/215 — the back-offs
    went UP 10 lb and drop rows were flattened, and the floor clamp only raises, so nothing put them back."""
    from training.rep_scheme import heavy_back_off_scheme, load_step_kg

    kg = load_step_kg(to_kg)  # #5428: a load he can put on the bar, never an unrounded kg
    work = [s for s in ex.sets if (getattr(s, "type", "normal") or "normal") != "warmup" and getattr(s, "weight_kg", None) is not None]
    top = max((float(s.weight_kg) for s in work), default=None)
    if top is None:
        return
    scheme = heavy_back_off_scheme()
    pct = float(scheme["back_off_pct"]) if scheme.get("status") == "ok" else 10.0
    back_off = load_step_kg(kg * (100.0 - pct) / 100.0)  # the generator's own back-off off this top (215 -> 195, never 190)
    for s in work:
        w = float(s.weight_kg)
        if w >= top - 0.05:
            s.weight_kg = kg
        elif (getattr(s, "type", "normal") or "normal") == "dropset":
            s.weight_kg = min(w, kg)
        else:
            s.weight_kg = min(w, back_off)


def _swapped_cardio_note(ir: Any, ex: Any) -> str:
    """The cardio composer's note for the swapped block (`cardio_note.compose`, its signature unchanged), at the
    block's own minutes. The HR half of an active standing constraint rides through, so no HR target is printed."""
    from training import cardio_note, standing_constraints

    target_date = str(getattr(ir, "target_date", "") or "")[:10]
    minutes = round(sum(int(getattr(s, "duration_seconds", None) or 0) for s in ex.sets) / 60) or 1
    note, _audit = cardio_note.compose(
        movement_key=str(ex.movement_key),
        minutes=minutes,
        target_date=target_date,
        archetype=getattr(ir, "archetype", "") or "",
        constraint=standing_constraints.active_constraint(target_date) if target_date else None,
    )
    return note
