"""lift_note.py — the generator's lift note, composed LAST from what the engine decided (#5428).

THE DEFECT (four-voice review of the last 30 routines, graded C−; generator-written notes since 10-23 ≈ D): a lift
note was assembled by every pass that touched the block — the history line ("Last: 36.5kg 8/8/8 (19 Sep)"), the
exposure cue ("VOLUME: 3 sets of 8–12 @ RPE 8–9 (charter compound ceiling)"), the floor/ramp provenance ("Week 5 load
… 80% of your band anchor … v0.3 §3 … Down on the day if you must, never up."), the progression's reasoning ("hold:
… has a set with no RPE logged — not evidence …") and the warm-up clause. Up to 532 characters, kg beside lb, the set
count beside rows that disagreed with it, and the instruction last.

THE STANDARD (`HEVY_NOTE_STANDARD.md` §3.2–3.4, owner rulings 2026-10-27). Hevy already shows every row's load x reps,
the W rows and the PREVIOUS column, so the note carries only what a row cannot:

    RPE a–b[, last set RPE c–d]     line 1, always — the charter's band (`session_cues.exposure_cue`)
    ‹one reason›                    only when a row moves more than one step from PREVIOUS, or the scheme changes
    ‹one cue›                       the first exercise of a movement family (`movement_cues`)
                                    + an anchor lift's one sheet cue (`form_cue_sheets`, #5817)
    If taken: ‹X›, then ‹Y›.        last, when it fits: the ranked same-stimulus fallback (#5771, `fit_fallback`)

A movement with no session on file, or none in `STALE_AFTER_DAYS`, is the pick-load form: a no-load W row of 8 ahead
of the engine's start load, and `W set: up to 8 easy reps, test the load.` (`find the load.` when the rows carry
no load). A stale PREVIOUS more than one step from the row still gets its reason (`Lighter: first time in 2 years.`):
Hevy shows that PREVIOUS beside the row, and the drop needs a why (#5428 re-grade #2, 2026-10-31).

A FIRST SESSION BACK after a long layoff (owner ruling 2026-11-10, charter 1.41.0) is easy: line 1 is the charter's
`effort_ceilings.layoff_return_rpe` with no last-set target, the reason is the one layoff line (`Same load all sets: first
time in 2 years.` — the load rule's step is off), and the rows carry ONE W row at half the work (`warmup_sets.
layoff_warmup`), never the feeler AT the work. "Long" is the layoff ladder's long line (`layoff_tiers.is_long_layoff`, 90 days
and more — owner ruling 2026-12-02, #6502; `is_layoff_return`); a stale PREVIOUS is past it, so the stale pick-load form above is now for a lift never logged (or
unloaded rows). The 11-11 torso rotation read `RPE 8–9, last set RPE 9–10` over a W row at its working 100 lb.

WHAT LEAVES THE WIRE, NOT THE RECORD. The passes still compute everything they did — the floor, the ramp, the hold, the
progression — and their text is kept on `inputs_snapshot["lift_notes"][key]["detail"]` and in the rationale, where
the dry-run and the coach chat read it. Only the Hevy note is rewritten.

Pure: every input is a value the generator already holds. No reads, no clock.
"""

from __future__ import annotations

import re
from typing import Any

from training import form_cue_sheets, hevy_note_grammar, movement_cues
from training.rep_scheme import LB_IN_KG, implement_step_lb
from training.session_cues import effort_line, exposure_cue

STALE_AFTER_DAYS = 180
"""A PREVIOUS older than this is not a load to quote (a 2022 chest-fly anchor at another bodyweight); the note becomes
the pick-load form. HEVY_NOTE_STANDARD §3.3: "the newest one is over 180 days old". It was 28 (the detraining line,
`load_ramp.DETRAINING_ANCHOR_AGE_DAYS`) until the 2026-10-30 re-grade: a lift with a fresh PREVIOUS 33–131 days old read
"find the load" beside a row that carried his own logged load. The detraining discount stays the engine's, in the load.
§3.3's second test, a bodyweight more than 20 lb away, needs the weigh-in at PREVIOUS's date, which
`exercise_history.previous_load` does not carry (§10.2 is still open on it)."""

PICK_LOAD_W_REPS = hevy_note_grammar.PICK_LOAD_W_REPS
PICK_LOAD_LINE = hevy_note_grammar.pick_load_line(PICK_LOAD_W_REPS)
PICK_LOAD_OPEN_LINE = hevy_note_grammar.pick_load_line(PICK_LOAD_W_REPS, rows_loaded=False)
ROTATION_HEAD = hevy_note_grammar.ROTATION_HEAD
rotation_line = hevy_note_grammar.rotation_line  # #5083: the rotated accessory's one reason line, from the grammar

_TIMES = {2: "twice", 3: "three times", 4: "four times", 5: "five times"}


def _days_between(a: str, b: str) -> int | None:
    from common.pacific_time import parse_day_key

    da, db = parse_day_key(str(a or "")), parse_day_key(str(b or ""))
    return (db - da).days if (da is not None and db is not None) else None


def is_stale(previous: dict[str, Any] | None, target_date: str) -> bool:
    """True when he has no session of the movement on file, or the newest is older than `STALE_AFTER_DAYS`."""
    if not previous:
        return True
    gap = _days_between(str(previous.get("date") or ""), target_date)
    return gap is None or gap > STALE_AFTER_DAYS


def _is_warmup(s: Any) -> bool:
    return str(getattr(s, "type", "") or "").lower() in ("warmup", "warm_up", "warm-up")


def _working(sets: list[Any]) -> list[Any]:
    return [s for s in sets or [] if not _is_warmup(s)]


def _top_lb(sets: list[Any]) -> float | None:
    loads = [float(s.weight_kg) for s in _working(sets) if getattr(s, "weight_kg", None)]
    return round(max(loads) / LB_IN_KG, 1) if loads else None


def _rep_hi(sets: list[Any]) -> int | None:
    his = [int(getattr(s, "rep_range_end", None) or getattr(s, "reps", None) or 0) for s in _working(sets)]
    his = [h for h in his if h > 0]
    return max(his) if his else None


def delta_word(row_lb: float | None, previous_lb: float | None, step_lb: float | None) -> str | None:
    """'Heavier' / 'Lighter' when the row is more than one implement step from PREVIOUS, else None (no reason needed).
    Lane D's `hevy_note_grammar.delta_word` (the linter's own rule); a stack with no fixed step is never judged."""
    return hevy_note_grammar.delta_word(row_lb, previous_lb, step_lb)


def _rpe_text(rpe: Any) -> str:
    return f"RPE {float(rpe):g}"


def _heavier_why(previous: dict[str, Any] | None) -> str:
    """'15 reps was RPE 7' — what he did last time that earns the heavier row."""
    if not previous or not previous.get("reps"):
        return "a step up from last time"
    rpe = previous.get("rpe")
    return f"{int(previous['reps'])} reps was {_rpe_text(rpe)}" if rpe is not None else f"{int(previous['reps'])} reps last time"


def _same_load_after_a_grind(row_lb: float | None, previous: dict[str, Any] | None, re_entry: bool) -> bool:
    """The prescribed top load equals PREVIOUS and PREVIOUS ran to RPE 10 (#5428): the band asks for the same load at a
    lower effort, so the note says so. A re-entry lift carries its layoff clause instead; a stack with no logged RPE is
    not judged."""
    if re_entry or row_lb is None or not previous or previous.get("lb") is None or previous.get("rpe") is None:
        return False
    return abs(float(row_lb) - float(previous["lb"])) < 1e-6 and float(previous["rpe"]) >= hevy_note_grammar.SAME_LOAD_FROM_RPE


def _held_at_top(row_lb: float | None, previous: dict[str, Any] | None, rep_hi: int | None, prog: dict[str, Any], re_entry: bool) -> bool:
    """The engine HOLDS the load at PREVIOUS although PREVIOUS reached the top of the rep range at RPE <= 8.5 (#5428
    re-grade #2: the reverse fly at 60 x 15 @ 8.5 and the pushdown at 50 x 15 @ 8.5 read as "never progresses"). The
    gain rule wants the top twice in a row, and the load rule moves it in-session at RPE <= 8.5 — the note says so."""
    if re_entry or row_lb is None or not rep_hi or not previous or previous.get("lb") is None or previous.get("rpe") is None:
        return False
    if (prog or {}).get("basis") not in (None, "hold"):
        return False
    return (
        abs(float(row_lb) - float(previous["lb"])) < 0.6
        and int(float(previous.get("reps") or 0)) >= int(rep_hi)
        and float(previous["rpe"]) <= hevy_note_grammar.HELD_TOP_MAX_RPE
    )


def _stall_why(prog: dict[str, Any], history: list[dict[str, Any]] | None) -> str:
    """'8s were RPE 8 three times' — the stall rule's run, in his words."""
    dates = set(prog.get("dates") or [])
    reps = int(prog.get("from_reps") or 0)
    rpes = [
        float(x["rpe"])
        for s in history or []
        if str(s.get("date") or "") in dates
        for x in s.get("sets") or []
        if x.get("rpe") is not None and int(x.get("reps") or 0) == reps
    ]
    times = _TIMES.get(len(dates), f"{len(dates)} times")
    effort = f"RPE {max(rpes):g}" if rpes else "inside the band"
    return f"{reps}s were {effort} {times}"


def reason_line(
    *,
    prog: dict[str, Any] | None,
    intensity: str | None,
    row_lb: float | None,
    previous: dict[str, Any] | None,
    step_lb: float | None,
    rep_lo: int | None,
    rep_hi: int | None,
    history: list[dict[str, Any]] | None,
    re_entry: bool,
    shape: dict[str, Any] | None = None,
) -> str:
    """At most ONE reason (standard §3.2), or "": a scheme change (the stall rule's rep step), a heavier row the gain rule
    earned, any top row more than one step from PREVIOUS, or the same load as a PREVIOUS that ran to RPE 10 (#5428, owner
    ruling 2026-10-30: without the reason, "same load" reads as a copy of the grind). A reason never repeats a number the
    rows already show."""
    prog = prog or {}
    if prog.get("basis") == "step" and prog.get("step_kind") == "reps" and prog.get("next_reps") and rep_hi:
        return f"Now aiming {int(prog['next_reps'])}–{int(rep_hi)}: {_stall_why(prog, history)}."
    word = delta_word(row_lb, (previous or {}).get("lb"), step_lb)
    if prog.get("basis") == "step" and prog.get("changes"):
        word = word or "Heavier"
    if word is None and _same_load_after_a_grind(row_lb, previous, re_entry):
        return hevy_note_grammar.SAME_LOAD_LINE
    if word is None and _held_at_top(row_lb, previous, rep_hi, prog, re_entry):
        return hevy_note_grammar.held_top_line(rep_hi, row_lb=row_lb, **(shape or {}))
    if word == "Heavier":
        return f"Heavier: {_heavier_why(previous)}."
    if word == "Lighter":
        chase = rep_hi or rep_lo
        if re_entry:
            return "Lighter: back after a break."
        if intensity == "volume":
            return f"Volume day: chase {chase}." if chase else "Volume day."
        return f"Lighter: chase {chase}." if chase else "Lighter today."
    return ""


def _add_feeler(block: Any) -> bool:
    """The pick-load form's no-load W row of `PICK_LOAD_W_REPS`, ahead of the working rows — only on a rep-typed block that
    carries no W row yet (a warmed compound already climbs). Returns True when it was added."""
    from training.routine_ir import Set

    sets = list(block.sets or [])
    if not sets or any(_is_warmup(s) for s in sets):
        return False
    if any(getattr(s, "distance_meters", None) or getattr(s, "duration_seconds", None) for s in sets):
        return False
    # #5428 re-grade #4: the feeler is the test OF the start load, so it carries that load (a "— lb" W row under "test
    # the load" had nothing to act on); a block with no load on its rows keeps the no-load feeler (find the load)
    top = max((float(st.weight_kg) for st in sets if not _is_warmup(st) and getattr(st, "weight_kg", None)), default=None)
    block.sets = [Set(type="warmup", reps=PICK_LOAD_W_REPS, weight_kg=top)] + sets
    return True


def _intensity_of(block: Any, entry: dict[str, Any]) -> str:
    tag = str(getattr(block, "rationale_tag", "") or "")
    parts = tag.split(":")
    if len(parts) >= 3 and parts[0] in ("anchor", "accessory"):
        return parts[-1]
    return "volume" if entry.get("anchor_family") else "accessory"


def _skip(block: Any) -> bool:
    tag = str(getattr(block, "rationale_tag", "") or "")
    if tag.startswith(("cardio", "mobility", "stretch")):
        return True
    # #6020: a fitness-test block keeps its protocol note. The engine tags it `fitness_test:`, but a `draft_custom` re-tags
    # every block `custom`, so the note's own `Test ·` line 1 (§3.8) is the other half of the test
    if tag.startswith("fitness_test:") or hevy_note_grammar.is_test_note(str(getattr(block, "notes", "") or "")):
        return True
    return any(getattr(s, "duration_seconds", None) for s in block.sets or [])


AUTHORED_LINE_MAX_CHARS = 120
_AUTHORED_EFFORT_RE = re.compile(r"^RPE \d+(?:\.5)?(?:–\d+(?:\.5)?)?(?:, last set RPE \d+(?:\.5)?(?:–\d+(?:\.5)?)?)?$")
# what a kept line may not carry beyond the grammar's banned vocabulary (`hevy_note_grammar.BANNED`, linter L1) and its
# restated-row shapes (L2): a load x reps, a set count, `@`, the tier words of the retired branch menus, and the
# pick-load form's own subject (that W line is the composer's)
_AUTHORED_DIRTY_RE = re.compile(
    r"\d\s*(?:x|×)\s*\d|\b\d+\s*(?:x|×)\b|\bsets? of\b|\d+ sets?\b|Last:|@|\bfloor\b|subtract|"
    r"GREEN|YELLOW|RED\b|\d+(?:\.\d+)?\s*(?:lb|lbs)\b|\bno (?:load|history)\b|\blog it\b|pick (?:it|a load|the load)",
    re.I,
)


_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")
_COUNTED_RE = re.compile(r"RPE \d+(?:\.5)?(?:[–-]\d+(?:\.5)?)?|\b\d+ (?:reps?|min|weeks?|days?|steps?)\b|\b\d+s\b")


def _stray_number(line: str) -> bool:
    """A digit outside an effort (`RPE 9`), a rep / minute / week count or a rep-target plural (`8s`) — a load, a date or
    a set row restated, which the rows and PREVIOUS already show (standard §1.1)."""
    return any(ch.isdigit() for ch in _COUNTED_RE.sub("", line))


# #5782: a caller's effort CAP written beside other words (`RPE 7 · per hand.`, `RPE 7 cap.`, `cap at RPE 7`, `RPE ≤7`) — on
# 2026-11-11 only a sentence that WAS `RPE 7` was kept, so three capped accessories went out at the slot's `RPE 8–9, last
# set RPE 9–10`. The segment must be the effort phrase alone; one embedded in a restated row (`3 sets of 8-15 @ RPE 8-9`)
# is not a cap and the composer's line stands.
_AUTHORED_CAP_RE = re.compile(
    r"^(?:(?:cap(?:ped)?|max(?:imum)?|stay|keep it)\s+(?:at\s+|to\s+|under\s+)?)?RPE\s*(?:≤|<=)?\s*"
    r"(?P<lo>\d+(?:\.5)?)(?:\s*[–-]\s*(?P<hi>\d+(?:\.5)?))?(?:\s+(?:cap|max|ceiling|or (?:less|below)|tops?))?$",
    re.I,
)
# a unit qualifier the rows already carry (Hevy shows a dumbbell load per hand) — never the exercise's cue
_QUALIFIER_RE = re.compile(r"^(?:weight is |loads? (?:is |are )?)?(?:per|each) (?:hand|side|arm|leg)$", re.I)
# #5782: the caller's conditional instruction (`if set 1 stalls short of 8 at RPE 7, drop to 25`) — the one line a row
# cannot show, so it is kept with its numbers; a restated row or a `Last:` lead-in before it is not (`Last 30x8 was RPE
# 8.5: if …` keeps the `if …` clause only).
_CONDITIONAL_RE = re.compile(r"(?:^|:\s+)(?P<clause>(?:if|when|once)\b[^:]+)$|^(?P<whole>[^:]+\s(?:if|when|once)\s[^:]+)$", re.I)
_CONDITIONAL_DIRTY_RE = re.compile(r"\d\s*(?:x|×)\s*\d|@|Last:|\bsets? of\b|GREEN|YELLOW|RED\b")


def _authored_effort(segment: str) -> str | None:
    """The effort line a segment states, in the standard's form (`RPE 7`, `RPE 6–7`), or None."""
    if _AUTHORED_EFFORT_RE.match(segment):
        return segment
    m = _AUTHORED_CAP_RE.match(segment)
    if not m:
        return None
    return f"RPE {m.group('lo')}" + (f"–{m.group('hi')}" if m.group("hi") else "")


def _authored_conditional(segment: str) -> str | None:
    """The segment's conditional clause as a sentence (`If set 1 stalls short of 8 at RPE 7, drop to 25.`), or None when
    there is none or it reads as something the standard keeps off the wire (a banned word, a restated row, truncation)."""
    m = _CONDITIONAL_RE.search(segment)
    if not m:
        return None
    clause = (m.group("clause") or m.group("whole") or "").strip().rstrip(".")
    line = clause[:1].upper() + clause[1:] + "."
    if any(re.search(pat, line, flags=0 if case else re.I) for pat, _label, case in hevy_note_grammar.BANNED):
        return None
    if len(line) > AUTHORED_LINE_MAX_CHARS or hevy_note_grammar.TRUNCATION_RE.search(line) or _CONDITIONAL_DIRTY_RE.search(line):
        return None
    return line


def authored_lines(note: str | None) -> dict[str, str]:
    """The chat author's sentences that already read as the standard (#5428), for `compose_blocks(authored=...)`:
    `effort` — a segment that IS an effort line or an effort cap (`RPE 7`, `RPE 7 cap`; #5782: a sentence's ` · ` parts
    are read one by one, so `RPE 7 · per hand.` keeps its cap), kept as line 1; `conditional` — the author's first
    conditional instruction (`If set 1 stalls short of 8 at RPE 7, drop to 25.`, #5782), kept with its numbers; `line` —
    the first other sentence of at most AUTHORED_LINE_MAX_CHARS with no restated row, no load or date, no banned word —
    the coach's own cue ("Elbows to hips, no lean-back."), which the standard counts as the exercise's cue (§4).
    Everything else is left to the composer and kept on the record as `detail`. Empty when nothing qualifies."""
    out: dict[str, str] = {}
    for raw in str(note or "").split("\n"):
        for part in _SENTENCE_RE.split(raw):
            for seg in part.split(" · "):
                line = " ".join(seg.split())
                if not line or _QUALIFIER_RE.match(line.rstrip(".")):
                    continue
                effort = _authored_effort(line.rstrip("."))
                if effort:
                    out.setdefault("effort", effort)
                elif "conditional" not in out and _authored_conditional(line):
                    out["conditional"] = _authored_conditional(line) or ""
                elif "line" not in out and line not in hevy_note_grammar.PREP_CUES.values() and _clean_authored(line):
                    out["line"] = line
    return out


def _effort_top(line: str | None) -> float | None:
    m = re.match(r"^RPE (\d+(?:\.5)?)(?:–(\d+(?:\.5)?))?", line or "")
    return float(m.group(2) or m.group(1)) if m else None


def keep_stricter(own: str | None, charter: str) -> str:
    """#5782: the caller's effort line when it caps LOWER than the charter's (an OD1 exposure cap, the layoff-return band);
    the charter's otherwise — a caller's cap never raises a charter cap, and a charter cap never raises the caller's."""
    mine, theirs = _effort_top(own), _effort_top(charter)
    return own if own and mine is not None and theirs is not None and mine < theirs else charter


def _clean_authored(line: str) -> bool:
    """A sentence fit for the cue slot: short, nothing banned, no number, and no second effort (line 1 is the only RPE)."""
    if any(re.search(pat, line, flags=0 if case else re.I) for pat, _label, case in hevy_note_grammar.BANNED):
        return False
    return (
        len(line) <= AUTHORED_LINE_MAX_CHARS
        and not hevy_note_grammar.TRUNCATION_RE.search(line)
        and not hevy_note_grammar.RESTATED_ROWS_RE.search(line)
        and not _AUTHORED_DIRTY_RE.search(line)
        and not _stray_number(line)
        and not re.search(r"\bRPE\b", line)
    )


def _step_due_line(prog: dict[str, Any], history: list[dict[str, Any]] | None) -> str:
    """The chat path's not-carried LOAD step (#5057, #5428): the rows hold the author's load, so the note names the step
    as a delta (never a load the rows would contradict) and the run that earned it: `Step due: +5 lb, 10s were RPE 8 twice.`"""
    inc_lb = (float(prog.get("next_load_kg") or 0) - float(prog.get("from_load_kg") or 0)) / LB_IN_KG
    return f"{hevy_note_grammar.STEP_DUE_HEAD}{round(inc_lb * 2) / 2:g} lb, {_stall_why(prog, history)}."


def _engine_reason(
    block: Any, entry: dict[str, Any], row: dict[str, Any], previous: dict[str, Any] | None, history: list | None, intensity: str
) -> str:
    """The computed reason for a block with a fresh PREVIOUS (`reason_line`), or the chat path's step-due line."""
    prog = row.get("progression") or {}
    if prog.get("authored_below") and prog.get("step_kind") == "load":
        return _step_due_line(prog, history)
    working = _working(block.sets)
    row_lb = _top_lb(block.sets)
    rep_lo = min((int(getattr(s, "rep_range_start", 0) or 0) for s in working), default=0) or None
    return reason_line(
        prog=prog,
        intensity=intensity,
        row_lb=row_lb,
        previous=previous,
        step_lb=implement_step_lb(entry.get("equipment"), row_lb),
        rep_lo=rep_lo,
        rep_hi=_rep_hi(block.sets),
        history=history,
        re_entry=bool(row.get("layoff_reason")),
        shape=_step_shape(block, entry),
    )


def _step_shape(block: Any, entry: dict[str, Any]) -> dict[str, Any]:
    """What a step looks like on THIS lift (#5428 re-grade #3), for the held-top reason and the one-set line: its working
    set count, whether it is a stack (anything but a barbell or a dumbbell — the catalog cannot tell a plate machine from a
    pin stack, standard §5, so the step is "the next plate"), whether a load is per hand, the session's load-rule step
    (the charter's) and the gain rule's next-session step for this load."""
    from training import load_progression

    top = _top_lb(block.sets)
    nxt = load_progression.step_kg(top * LB_IN_KG, load_progression.gain_rule()) if top else None
    return {
        "working_sets": len(_working(block.sets)),
        "stack": str(entry.get("equipment") or "") not in ("barbell", "dumbbell"),
        "per_hand": entry.get("equipment") == "dumbbell",
        "step_lb": hevy_note_grammar.charter_step_lb(),
        "next_step_lb": round(nxt / LB_IN_KG * 2) / 2 if nxt else None,
        "small_step_lb": implement_step_lb(entry.get("equipment"), top),  # §5's step for this implement at this load
    }


def _one_set_line(block: Any, entry: dict[str, Any]) -> str:
    """Exercise 1 with ONE working set carries no load rule (nothing to step today), so its note names the gain rule's
    next-session step instead (#5428 re-grade #3): `One set: 10 reps at RPE 9 or less two sessions running → +5 lb per
    hand.` "" with no rep range or no load."""
    from training import load_progression

    shape, hi = _step_shape(block, entry), _rep_hi(block.sets)
    if shape["working_sets"] != 1 or not hi or not shape["next_step_lb"]:
        return ""
    ceiling = load_progression.set_ceiling(load_progression.movement_class(entry), True).get("ceiling_rpe")
    if ceiling is None:
        return ""
    return hevy_note_grammar.one_set_line(hi, ceiling, shape["next_step_lb"], shape["per_hand"])


def _stale_reason(block: Any, entry: dict[str, Any], previous: dict[str, Any], target_date: str, familiar: bool = False) -> str:
    """A stale PREVIOUS (§3.3) still shows in Hevy's PREVIOUS column, so a row more than one step from it says why
    (`hevy_note_grammar.stale_reason_line`), or "" within a step / on a stack with no fixed step. On a familiar-pattern
    lift (#6429) the why is the variant (`familiar_reason_line`), never the gap: it is not a layoff return."""
    row_lb = _top_lb(block.sets)
    word = delta_word(row_lb, previous.get("lb"), implement_step_lb(entry.get("equipment"), row_lb))
    if not word:
        return ""
    if familiar:
        return hevy_note_grammar.familiar_reason_line(word, entry.get("equipment"))
    return hevy_note_grammar.stale_reason_line(
        word, hevy_note_grammar.gap_text(_days_between(str(previous.get("date") or ""), target_date))
    )


def _has_load(block: Any) -> bool:
    return any(getattr(s, "weight_kg", None) for s in _working(block.sets))


_LOADED_EQUIPMENT = ("barbell", "dumbbell", "machine", "cable", "kettlebell", "plate")
_UNLOADED_HEVY_TYPES = ("reps_only", "duration", "distance_duration")


def _feeler_fits(block: Any, entry: dict[str, Any], chat: bool) -> bool:
    """Is the pick-load form right for this block? Never for a bodyweight / band / timed movement (there is no load to
    find). On the chat path also never when the author put a load on the rows (the load is chosen), and only for a
    catalog implement that takes one (a `tmpl:` block the catalog does not know, e.g. a burpee, gets no feeler)."""
    if entry.get("hevy_type") in _UNLOADED_HEVY_TYPES or entry.get("equipment") in ("none", "resistance_band"):
        return False
    if chat:
        return not _has_load(block) and entry.get("equipment") in _LOADED_EQUIPMENT
    return True


def is_layoff_return(caps: dict[str, Any] | None, previous: dict[str, Any] | None, target_date: str) -> bool:
    """A movement's FIRST session back after a long layoff (owner ruling 2026-11-10, charter 1.41.0): the ramp's OD1
    exposure cap at exposure 1, or — where the ramp set no cap (a nearest-band fallback, an unramped accessory) — a
    PREVIOUS at or past the same line, the layoff ladder's long line (`layoff_tiers.is_long_layoff`, #6502; PREVIOUS is his
    newest session, so the session being drafted is exposure 1). No new threshold: the exposure-cap gap is the long-layoff
    line. A lift with no session on file is new, not a return; exposures 2–3 keep the OD1 cap."""
    from training.layoff_tiers import is_long_layoff

    if caps:
        return int(caps.get("exposure") or 1) == 1
    if not previous:
        return False
    gap = _days_between(str(previous.get("date") or ""), target_date)
    return is_long_layoff(gap)


def layoff_return_effort() -> str | None:
    """Line 1 of a layoff return: the charter's `effort_ceilings.layoff_return_rpe`, with no last-set target; None when
    the charter does not state it (the lift keeps its line 1)."""
    from training import effort_ceilings

    band = effort_ceilings.layoff_return_band()
    return effort_line(tuple(band)) if band else None


def _layoff_return_treatment(block: Any, line1: str) -> str:
    """Owner ruling 2026-11-10 (A), IN PLACE: a layoff return's working sets run at the layoff band (the returned line 1,
    no `last set RPE 9–10`), behind a W row lighter than the work (`warmup_sets.layoff_warmup`) when the block carries no
    W row yet — a warmed compound already climbs below its work. A block with no load on its rows keeps what it has."""
    from training.warmup_sets import layoff_warmup

    top = max((float(s.weight_kg) for s in _working(block.sets) if getattr(s, "weight_kg", None)), default=None)
    if top is not None and not any(_is_warmup(s) for s in block.sets or []):
        block.sets = layoff_warmup(top) + list(block.sets or [])
    return layoff_return_effort() or line1


def no_jumps_line(caps: dict[str, Any]) -> str:
    """A capped exposure's one line (standard §3.2, R3 "opts out by name"; re-grade #6, 2026-11-08: one grammar, no
    "No jumps"): `Same load all sets: first time in 19 weeks.` on exposure 1, `Same load all sets: 2nd session back after
    19 months off.` on exposures 2–3, `Same load all sets: back after a break.` when the gap is unknown
    (`hevy_note_grammar.layoff_gap_words`). The name is historical: the coach's critic pass imports it by this name."""
    words = hevy_note_grammar.layoff_gap_words(caps.get("gap_days"), int(caps.get("exposure") or 1))
    return hevy_note_grammar.layoff_line(words)


layoff_line_for = no_jumps_line


def _ex1_room() -> int:
    """Phone lines exercise 1's own note may take under the session block (standard §7: exercise 1 total ≤ 11, the
    block, then a blank line), measured on the longest ‹Day› the block can carry."""
    from training import session_block

    longest = max(hevy_note_grammar.SESSION_DAYS, key=len)
    block = session_block.render(longest, session_block.compounds_band(), session_block.step_lb())
    # #6460: the in-session rule left the block (owner ruling 2026-11-30), but exercise 1 keeps the budget it had beside it, so
    # the engine's composed notes do not move with the ruling — widening §7's exercise-1 budget is its own decision
    held = hevy_note_grammar.phone_lines(hevy_note_grammar.LOAD_RULE_LINE)
    return min(hevy_note_grammar.LIFT_MAX_LINES, hevy_note_grammar.EX1_MAX_LINES - 1 - hevy_note_grammar.phone_lines(block) - held)


def _cue_for(family: str | None, entry: dict[str, Any], lines: list[str], room: int, sheet_cue: str = "") -> str:
    """The family cue, with the #5049 prep clause when the note still fits its budget with it (R8: one prep cue per
    compound family, "if overkill skip"); a reason line no longer drops the prep by itself.

    `sheet_cue` (#5817, owner ruling 2026-11-11 D8): an anchor lift's one still-visible cue from its cue sheet
    (`form_cue_sheets.anchor_note_cue`) rides between the prep clause and the family cue. It outranks the prep clause
    and never displaces the family breathing cue (standard §6.1): `prep + sheet + family`, then `sheet + family`, then
    the family cue's own forms. Empty for every non-anchor, which is then exactly the old two-step choice."""
    with_prep = movement_cues.cue_line(family, entry.get("anchor_family"), with_prep=True)
    bare = movement_cues.cue_line(family, entry.get("anchor_family"), with_prep=False)
    tries = [with_prep]
    if sheet_cue and bare:
        prefix = with_prep[: -len(bare)]  # the prep clause and its space, or "" when the family has none
        tries = [f"{prefix}{sheet_cue} {bare}", f"{sheet_cue} {bare}", with_prep]
    for line in tries:
        if hevy_note_grammar.phone_lines("\n".join(lines + [line])) <= room:
            return line
    return bare


def fit_fallback(lines: list[str], cue: str, names: list[str] | None, room: int) -> tuple[str, str]:
    """(cue, fallback line) for a lift note whose other lines are `lines` (#5771, owner ruling 2026-11-11: every movement's
    ranked same-stimulus fallback renders in its note). The fallback line is LAST and is the first thing the budget takes,
    after the optional prep clause (standard §3.2, the fallback line): try it with the cue as chosen, then with the prep
    clause dropped from the cue; two names, then one; else no fallback line. The breathing / family cue and an anchor's
    sheet cue never yield to it. ("", cue unchanged) when it does not fit or there is no clean name."""
    g = hevy_note_grammar
    names = [n for n in names or [] if g.fallback_line([n])]  # a title that cannot go on the wire is skipped, not the line
    if not names:
        return cue, ""
    cues = [cue]
    if cue:
        lead = next((p for p in g.PREP_CUES.values() if cue.startswith(p + " ")), None)
        if lead:
            cues.append(cue[len(lead) + 1 :])
    for c in cues:
        for n in range(min(len(names), g.FALLBACK_MAX_NAMES), 0, -1):
            line = g.fallback_line(names[:n])
            if line and g.phone_lines("\n".join(lines + ([c] if c else []) + [line])) <= room:
                return c, line
    return cue, ""


def _form_cue(form_cues: dict[str, dict[str, str]] | None, tid: str | None, previous: dict[str, Any] | None) -> str:
    """#6497: the form follow-up's cue for this lift, only on its NEXT session after the note — Hevy's PREVIOUS (his last
    session before this one) is on or before the note's day; once he has trained it since, the cue is spent. "" otherwise."""
    fc = (form_cues or {}).get(str(tid or "")) or {}
    if not fc.get("cue") or str((previous or {}).get("date") or "") > str(fc.get("date") or ""):
        return ""
    return str(fc["cue"])


def catalog_entry(key: str, catalog_movements: dict[str, Any] | None) -> dict[str, Any]:
    """The catalog entry for `key`; a `tmpl:<id>` key resolves through the entries' `hevy_template_id_hint` (the linter's
    rule, `hevy_note_lint.entry_for`, so the composer and the linter grade the same movement)."""
    from training.hevy_note_lint import entry_for

    return entry_for(key, catalog_movements) or {}


def compose_blocks(
    blocks: list[Any],
    catalog_movements: dict[str, Any],
    *,
    load_floors: dict[str, Any] | None,
    history_index: dict[str, list] | None,
    target_date: str,
    rotations: dict[str, str] | None = None,
    authored: dict[str, dict[str, str]] | None = None,
    fallbacks: dict[str, list[str]] | None = None,
    familiar: set[str] | None = None,
    form_cues: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Rewrite every lift block's note to the standard, IN PLACE, after every load and warm-up pass. Returns the
    `inputs_snapshot` record: `previous_loads` (Hevy's PREVIOUS, for the linter) and `lift_notes` (per movement: the
    note, the reason kind and its line, whether the pick-load form fired, and the replaced text as `detail`).

    `rotations` (`variant_rotation.swaps`: served key -> the title it replaces) gives a rotated accessory its ONE reason
    line, `New: replaces …` (#5083) — only when the movement is genuinely new to him: NO PREVIOUS at all (the 2026-10-30
    re-grade: a hammer curl and a face pull he had logged weeks before read "New"; re-grade #2, 2026-10-31: a machine
    lateral raise whose PREVIOUS column showed 65 lb x 10 from 2024 read "New" beside a 35 lb row). A stale PREVIOUS
    more than one step from the row gets `stale_reason_line` (`Lighter: first time in 2 years.`) instead; a rotation onto
    a lift with any PREVIOUS keeps its computed reason and the swap stays on the record (`rotation_of`). The line never
    outranks a capped exposure's layoff line (`Same load all sets: …`), and the pick-load W line still follows it on an
    uncapped lift — that line is the instruction for the feeler W row, not a second reason. A capped lift holds its load,
    so it never carries the W step line (re-grade #6, 2026-11-08; lint L4).

    A capped exposure (OD1, the ramp's `exposure_caps`) reads `RPE 7` and opts out of the load rule by name
    (`no_jumps_line`, the one layoff line); a critic's layoff set cap gets the same treatment downstream (`session_block.add_capped_reason`).
    A FIRST session back (`is_layoff_return`, owner ruling 2026-11-10) reads the layoff-return band instead, takes the same
    layoff line when the ramp set no cap, and gets one W row lighter than the work (`_layoff_return_treatment`). A key in
    `familiar` (live only, `live_load.familiar_keys`) is never a layoff return: its record carries `familiar_pattern: true`
    for the linter (L14, #6429) and a stale reason names the variant, not the gap (`familiar_reason_line`).

    `authored` is the chat path's (`draft_custom`, #5428): per movement, the author's own sentences that already read as
    the standard (`authored_lines`) — `effort` replaces line 1, `line` takes the cue slot (a chat-era technique cue counts
    as the cue, standard §4, so the family cue is not added beside it). On that path a block whose rows carry the
    author's load never gets the pick-load feeler (the load is chosen).

    `fallbacks` (`selection_engine.note_fallbacks`, #5771: served key -> ranked same-stimulus Hevy titles, unavailable ones
    never named) gives a lift its LAST line, `If taken: X, then Y.`, when it fits the budget (`fit_fallback`: it yields
    before the breathing cue and an anchor's sheet cue, after the prep clause). A carry keeps its own four-line grammar.

    `form_cues` (`form_followup.note_cues`, #6497: Hevy template id -> {cue, date}) puts the top cue of the form follow-up
    email on the lift's NEXT note after his form note — in the anchor sheet cue's slot (`_form_cue`), so it rides beside
    the family cue and never displaces it, and an author's own cue or an anchor's sheet cue still wins."""
    from training.exercise_history import previous_load

    movements = (load_floors or {}).get("movements") or {}
    previous_loads: dict[str, Any] = {}
    notes: dict[str, Any] = {}
    seen_families: set[str] = set()
    # #6020: the titles this session serves — `New: replaces X` is never written beside an X block (a note that contradicts its session)
    served_titles = {str(((catalog_movements or {}).get(str(b.movement_key)) or {}).get("title") or "") for b in blocks or []} - {""}
    for index, block in enumerate(blocks or []):
        if _skip(block):
            continue
        key = str(block.movement_key)
        # a `tmpl:<id>` block (draft_custom resolved a title through the Hevy index — an unreviewed catalog entry such as the
        # Farmers Walk is skipped by the reviewed-only title match) is the catalog movement whose template id it is, as the
        # linter reads it (`hevy_note_lint.entry_for`): without it the carry lost its family and got a lift note lint L3 refuses
        entry = catalog_entry(key, catalog_movements)
        tid = entry.get("hevy_template_id_hint") or (key[len("tmpl:") :] if key.startswith("tmpl:") else None)
        previous = previous_load(history_index, tid, target_date)
        if previous is not None:
            previous_loads[key] = previous
        intensity = _intensity_of(block, entry)
        family = movement_cues.family_of(key, entry)
        detail = str(block.notes or "")
        if intensity == "carry" or family == "carry":
            start = _last_carry(history_index, tid, target_date)
            if start is not None:
                previous_loads[key] = start
            if start is not None:
                _load_carry_rows(block, start)
            block.notes = carry_note(start)
            seen_families.add("carry")
            notes[key] = {"note": block.notes, "reason": None, "reason_line": None, "pick_load": False, "detail": detail}
            continue
        own = (authored or {}).get(key) or {}
        row = movements.get(key) or {}
        caps = (row.get("ramp") or {}).get("exposure_caps")
        stale = is_stale(previous, target_date)
        layoff = is_layoff_return(caps, previous, target_date)
        familiar_pattern = familiar is not None and key in familiar
        if familiar_pattern:  # #5861 fix round 9 (live only): a familiar pattern has no re-entry cap
            caps, layoff = None, False
        line1 = own.get("effort") or exposure_cue(intensity, [{}] * max(1, len(_working(block.sets))))
        line2, pick, reason_kind = "", False, None
        if caps:
            # OD1: a capped exposure after a long gap opts out of the session's load rule, by name
            line1 = keep_stricter(own.get("effort"), effort_line(caps.get("rpe_max")))
            line2, reason_kind = no_jumps_line(caps), "no_jumps"
        elif layoff and _has_load(block):
            # owner 2026-11-10 (A): a return the ramp did not cap is eased the same way — one load all sets at the layoff
            # band, behind a W row lighter than the work (never the pick-load feeler AT the work, whose step would undo it)
            gap = _days_between(str((previous or {}).get("date") or ""), target_date)
            line2, reason_kind = no_jumps_line({"gap_days": gap, "exposure": 1}), "no_jumps"
        elif stale:
            pick = _feeler_fits(block, entry, authored is not None) and _add_feeler(block)
            reason_kind = "pick_load" if pick else None
            if previous is not None:
                line2 = _stale_reason(block, entry, previous, target_date, familiar_pattern)
                reason_kind = line2.split(":")[0] if line2 else reason_kind
        else:
            line2 = _engine_reason(block, entry, row, previous, (history_index or {}).get(tid) if tid else None, intensity)
            if not line2 and index == 0:
                line2 = _one_set_line(block, entry)
            reason_kind = line2.split(":")[0] if line2 else None
        if layoff:
            line1 = keep_stricter(own.get("effort"), _layoff_return_treatment(block, line1))
        swapped = (rotations or {}).get(key)
        lead = rotation_line(swapped) if swapped and previous is None and reason_kind != "no_jumps" and swapped not in served_titles else ""
        if lead:
            reason_kind = "rotation"
        pick_line = (_pick_result_line(block, entry) if _has_load(block) else PICK_LOAD_OPEN_LINE) if pick else ""
        body = [x for x in (line1, lead, line2, own.get("conditional"), pick_line) if x]  # #5782: the caller's if-then
        cue = own.get("line") or ""
        room = _ex1_room() if index == 0 else hevy_note_grammar.LIFT_MAX_LINES
        # #5817: an author's own cue wins; #6497: else the form note's cue on the lift's next session after the note
        sheet_cue = "" if cue else (form_cue_sheets.anchor_note_cue(key, entry) or _form_cue(form_cues, tid, previous))
        if family and family not in seen_families:
            cue = cue or _cue_for(family, entry, body, room, sheet_cue)
            seen_families.add(family)
        elif sheet_cue and hevy_note_grammar.phone_lines("\n".join(body + [sheet_cue])) <= room:
            cue = sheet_cue  # an anchor after its family's first exercise: its sheet cue alone (the family cue was given)
        cue, fb_line = fit_fallback(body, cue, (fallbacks or {}).get(key), room)  # #5771: last, and first to yield
        block.notes = "\n".join(body + ([cue] if cue else []) + ([fb_line] if fb_line else []))
        notes[key] = {
            "note": block.notes,
            "layoff_return": layoff,
            "reason": reason_kind,
            "reason_line": (lead or line2) or None,
            "authored_line": own.get("line"),
            "pick_load": pick,
            "detail": detail,
        }
        fb_names = (fallbacks or {}).get(key)
        if familiar_pattern:  # #6429: the linter reads this, so L14 and the composer agree it is not a layoff return
            notes[key][hevy_note_grammar.FAMILIAR_PATTERN_KEY] = True
        if fb_names:  # #5771: the ranked names, and whether the budget let the line on the wire
            notes[key]["fallback"] = {"names": list(fb_names), "line": fb_line or None}
        if swapped and not lead:
            notes[key]["rotation_of"] = swapped  # #5428: a swap onto a lift he did recently is not "New" on the wire
    return {"previous_loads": previous_loads, "lift_notes": notes}


def _last_carry(history_index: dict[str, list] | None, tid: str | None, target_date: str) -> dict[str, Any] | None:
    """His last carry before `target_date`: {date, lb (per hand — the index is already in the current unit, #5373),
    template_id, carry}; None when none is on file."""
    from training.exercise_history import CARRY_INDEX_PREFIX  # a loaded carry's own key in the index (#5428 re-grade #3)

    if not tid:
        return None
    for s in (history_index or {}).get(CARRY_INDEX_PREFIX + tid) or []:
        d = str(s.get("date") or "")
        if d and d < target_date and s.get("top_weight_kg"):
            lb = float(s["top_weight_kg"]) / LB_IN_KG
            return {"date": d, "template_id": tid, "lb": round(lb * 2) / 2, "reps": 0, "rpe": None, "carry": True}
    return None


def _pick_result_line(block: Any, entry: dict[str, Any]) -> str:
    """The pick-load W line with its result rule (#5428 re-grade #4: "test the load." said nothing about the answer):
    `W at RPE 5 or less → one step, no more.` — one step of the implement's own size (a stack's next plate), and it IS
    the lift's one step today (re-grade #5: "next plate" alone left the load rule's step open on top of it)."""
    del block, entry
    return hevy_note_grammar.pick_load_line(PICK_LOAD_W_REPS)


def _load_carry_rows(block: Any, start: dict[str, Any]) -> None:
    """Put his last carry load on the carry's unloaded working rows (#5428 re-grade #4: the load lived only in the note,
    so the logged set recorded none and the next PREVIOUS came back empty). `start["lb"]` is already in the movement's
    CURRENT convention (`exercise_history` scales a dated total to per hand, #5373), which is what he types now."""
    for st in _working(block.sets):
        if getattr(st, "weight_kg", None) is None:
            st.weight_kg = round(float(start["lb"]) * LB_IN_KG, 6)


def carry_note(start: dict[str, Any] | None) -> str:
    """The carry's note (standard §3.5): the effort with his last load per hand to start (or "pick the load" with none on
    file), the cue, the one adjust rule after set 1, and where the steps go (#5428 re-grade #3)."""
    from training import effort_ceilings
    from training.session_cues import _EFFORT

    g = hevy_note_grammar
    line1 = g.carry_line1(_EFFORT[effort_ceilings.COMPOUNDS], (start or {}).get("lb"))
    return "\n".join((line1, g.CARRY_CUE, g.carry_adjust_line(g.charter_step_lb()), g.CARRY_STEPS_LINE))


def render_floor_cue(floor: dict[str, Any]) -> str:
    """The floor's line for the CHAT and the dry-run (moved here from `routine_generator`, #5428 — it no longer reaches a
    Hevy note; the generator's note is `compose_blocks`). Factual only — a load, a date, a bodyweight band.

    Never a conditional: the whole defect is a cue that makes the athlete decide
    whether to 'go for' a number the platform already watched him hit.
    """
    if not floor or floor.get("status") != "ok" or not floor.get("floor_kg"):
        return ""
    if floor.get("ramp"):  # #4090: a v0.3 entry-ramp load names the ramp, not a best-load floor
        from training.load_ramp import render_ramp_cue

        return render_ramp_cue(floor)
    from training.routine_generator import _fmt_load

    basis = floor.get("basis") or {}
    reps = "/".join(str(r) for r in (basis.get("reps") or []))
    got = f"{_fmt_load(float(basis.get('weight_kg') or 0))}"
    if reps:
        got += f" x {reps}"
    cue = f"Floor {_fmt_load(float(floor['floor_kg']))} — you did {got} on {basis.get('date')} at {basis.get('bodyweight_lb')} lb."
    if floor.get("layoff_reason"):
        cue += f" Discounted {floor['discount_pct']}% for the layoff."
    return cue + " Down on the day if you must, never up."
