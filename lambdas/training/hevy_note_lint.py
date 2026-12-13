"""
hevy_note_lint.py — the style linter for Hevy routine notes (#5428; rules L1–L15 of
`docs/coaching/HEVY_NOTE_STANDARD.md` §8).

It reads what Matthew will read: the COMPILED wire body (`hevy_compiler` output) plus the IR it
came from. The IR names each block's movement, which the catalog turns into an implement kind
(`kind_of`), and carries `inputs_snapshot["previous_loads"]` — Hevy's PREVIOUS column, the last
performed working load per movement. Without that key the PREVIOUS rule reports itself
"not checked" by name; it never passes silently.

Where it runs:
  * `hevy_compiler.to_create_body` / `to_update_body` — every writer (the MCP tool, the nightly
    cron, the restamp) passes there. Mode `HEVY_NOTE_LINT_MODE`: `warn` (the default) logs the
    problems and never changes or blocks a write; `off` skips. `enforce` is DECLARED, NOT BUILT
    (#6474 eng-5): no commit gate reads the lint (`mcp/hevy_prescription_gate.py` has no lint
    step; lane D2 of #5428 never landed), so `enforce` behaves exactly as `warn` and refuses
    nothing. The compiler only ever logs, in every mode.
  * `hevy_render.render_check` — dry_run shows the problems.
  * CI — tests/test_hevy_note_lint_5428.py over the golden corpus (clean) and the archived
    originals (every one fails).

The prototype is the review's `lint_notes.py` (2026-10-27); every one of its checks is here
under its standard rule id. Pure apart from `catalog=None`, which reads the movement catalog
once per process through `logging_conventions.catalog_movements` (fail-soft: an unread catalog
degrades kinds to the movement key and says so in `not_checked`).
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Union

from training import hevy_note_grammar as g

logger = logging.getLogger(__name__)

LINT_VERSION = "hevy-note-lint@1.9.0"  # 1.1.0 / 1.2.0 / 1.3.0: the 2026-10-31 re-grade #2 / #3 / #4 classes; 1.4.0: test blocks;
# 1.5.0: the 2026-11-08 re-grade #6 classes (a pick-load compound with no load, a W step on a capped lift, the one layoff
# line, intervals at steady + 2 with a two-way one-level escape) — see each rule's comment; 1.6.0: L14 / L15, the owner's
# 2026-11-10 ruling (an easy first session back after a long layoff; a 10+ rep barbell compound climbs two W rows); 1.7.0:
# #6429 — L14 skips a lift the composer recorded as a familiar pattern (`hevy_note_grammar.is_familiar_pattern`); 1.8.0: #6460
# (owner ruling 2026-11-30, decision 9) — an in-session load step anywhere on the wire is a problem (L3 on the block, L11 on a lift);
# 1.9.0: #5758 (owner ruling 2026-12-10) — L3 admits ONE walk line after the low-energy line, in its own grammar
MODE_ENV = "HEVY_NOTE_LINT_MODE"
MODES = ("off", "warn", "enforce")
DEFAULT_MODE = "warn"
PREVIOUS_LOADS_KEY = "previous_loads"
LIVE_MARK = "live_session"  # `live_session.MARK`, as a literal: this module is the shadow path's too and imports nothing live
RULES = {
    "L1": "no banned token",
    "L2": "no restated rows",
    "L3": "line-1 grammar by note type; the session block (its low-energy line for the session's cardio, then at most one walk "
    "line in its own grammar; no in-session load rule)",
    "L4": "text agrees with the rows and PREVIOUS (set count, W reps, a reason for a move past one step or a held top-of-range, "
    "New only with no PREVIOUS, find-the-load only over unloaded rows, a held-top reason that is the load rule's step, a carry's "
    "start load (on its rows) and adjust rule, a feeler W line's result rule; a barbell or machine compound never asks him to "
    "find the load over unloaded rows; a capped lift's one layoff line, and no W step line beside it)",
    "L5": "loadable steps; W rows ascend below the work",
    "L6": "one effort expression on a lift's line 1; exercise 1 does not repeat the session line's",
    "L7": "phone-line budgets (an interval ride's note 8 with its escape line and rep-first clock; a fitness-test block's 6)",
    "L8": "safety facts present (family cue, cardio effort leads, no HR lead target)",
    "L9": "clock lines: minutes, at most 3 levels on the ride (the escape swaps the hard level, it adds none), interval start "
    "minutes; intervals: easy = hard − 2 on every other minute with its talk words, an escape checked as rep 1 ends (full "
    "sentences the reps one level up; can't talk the reps one level down, still over the easy level)",
    "L10": "an After line exactly when a Hevy block follows the cardio",
    "L11": "per hand on dumbbell and carry loads only; no pins on a dumbbell; no in-session load step on any lift (retired "
    "2026-11-30); a carry row is whole steps and its note names no metres; no speed off the treadmill",
    "L12": "exercise 1 opens with the session block; nothing truncated",
    "L13": "the first dumbbell compound at 50 lb per hand or more has a W row",
    "L14": "a first session back after a long layoff (its reason names 'first time in ‹gap›') runs line 1 at the charter's "
    "layoff-return band with no last-set target, behind a W row lighter than the work (never a lift its note record calls a "
    "familiar pattern, #6429)",
    "L15": "a barbell compound prescribed at 10+ reps, at or over the warm-up floor, climbs at least 2 W rows",
}

KG_PER_LB = 0.45359237
Row = tuple[str, Optional[float], Optional[str]]  # ("W" | "N", load in lb or None, reps / "30 min" / None)
Previous = Union[float, list[Optional[float]], None]


@dataclass
class LintExercise:
    name: str
    kind: str  # one of hevy_note_grammar.KINDS
    rows: list[Row]
    note: str
    compound: bool = False
    family: Optional[str] = None  # cue family (hevy_note_grammar.FAMILY_CUES); None = unknown, cue rules skip it
    anchor_family: Optional[str] = None  # catalog anchor family (prep cues)
    previous_lb: Previous = None  # Hevy's PREVIOUS: one load, or one per working row; None = never done / unknown
    previous_reps: Optional[float] = None  # PREVIOUS's top-set reps and RPE (the held-at-top rule), when the snapshot has them
    previous_rpe: Optional[float] = None
    familiar_pattern: bool = False  # #6429: the composer's record says the live engine ruled its pattern familiar (no L14)


@dataclass
class LintRoutine:
    exercises: list[LintExercise]
    previous_supplied: bool = False  # inputs_snapshot carried previous_loads
    title: str = ""
    not_checked: list[str] = field(default_factory=list)
    live: bool = False  # #5861: the draft ran the live session fit (`LIVE_MARK` on its prescription) — no in-session load rule
    test_first: bool = False  # #6459: the IR's exercise 1 is a fitness-battery test (its `fitness_test:` tag) — see `_test_first`


@dataclass
class Problem:
    rule: str
    where: str
    message: str

    def __str__(self) -> str:
        return f"{self.rule} {self.where}: {self.message}" if self.where else f"{self.rule} {self.message}"


@dataclass
class LintResult:
    problems: list[Problem]
    not_checked: list[str]
    total_chars: int = 0

    @property
    def ok(self) -> bool:
        return not self.problems

    def lines(self) -> list[str]:
        return [str(p) for p in self.problems]

    def rules(self) -> set[str]:
        return {p.rule for p in self.problems}

    def to_dict(self) -> dict[str, Any]:
        return {"version": LINT_VERSION, "problems": self.lines(), "not_checked": list(self.not_checked), "total_chars": self.total_chars}


# ── the checks ─────────────────────────────────────────────────────────────────────────────────────────────────────


def _working(rows: list[Row]) -> list[Row]:
    return [r for r in rows if r[0] == "N"]


def _split_session(note: str) -> tuple[Optional[str], str]:
    """(the session block, exercise 1's own note). None when the note does not open with a session line."""
    head, sep, rest = note.partition("\n\n")
    first = head.split("\n", 1)[0]
    if not g.SESSION_LINE_RE.match(first):
        return None, note
    return head, rest if sep else ""


def cardio_kinds(rt: "LintRoutine") -> list[str]:
    """The menu kind of each cardio exercise, read off its composed line 1 (`cardio_note.read_line1`); `easy` when the
    note is not composed (the low-energy rule then keeps the ruled line)."""
    from training import cardio_note

    out = []
    for ex in rt.exercises:
        if ex.kind == "cardio":
            facts = cardio_note.read_line1(ex.note)
            out.append(str((facts or {}).get("kind") or "easy"))
    return out


def _test_first(rt: "LintRoutine", body: str) -> bool:
    """#6459 (owner ruling 2026-12-13): a TEST-FIRST session — exercise 1 is a fitness-battery test, read the way the session
    shape reads a test (`session_shape.is_fitness_test`): its `fitness_test:` tag on the IR, or its own note opening `Test · …`."""
    return bool(rt.test_first or g.is_test_note(body))


def _lint_session(session: str, note: str, out: list[Problem], rt: Optional["LintRoutine"] = None, ex1_max: int = g.EX1_MAX_LINES) -> None:
    lines = session.split("\n")
    if len(lines[0]) > g.SESSION_LINE_MAX_CHARS:
        out.append(Problem("L7", "session line", f"{len(lines[0])} chars > {g.SESSION_LINE_MAX_CHARS}"))
    is_test = lines[0].startswith(g.TEST_DAY + " · ")
    low = g.low_energy_line(cardio_kinds(rt) if rt is not None else None)
    # #5861 fix round 12 took the in-session load rule off a LIVE draft; #6460 (owner ruling 2026-11-30, decision 9) off every one
    if is_test:
        if lines != [lines[0]]:
            out.append(Problem("L3", "session block", f"is {len(lines)} line(s); a test day's block is its session line"))
    elif len(lines) >= 2 and lines[1] in g.LOW_ENERGY_LINES:
        # #5428 re-grades #2/#3: each part its own message, so a draft with several defects shows each
        if lines[1] != low and not (lines[1] == g.LOW_ENERGY_LIFTS_LINE and not (cardio_kinds(rt) if rt is not None else [])):
            # "+ easy cardio" over a session whose only cardio is intervals promises a block it lacks
            out.append(Problem("L3", "session block", f"the low-energy line for this session's cardio is {low!r}"))
        out.extend(_block_rule_problems(lines[2:]))
    else:
        out.append(Problem("L3", "session block", f"is {len(lines)} line(s); the grammar is the session line and the low-energy line"))
    if g.phone_lines(session) > g.SESSION_BLOCK_MAX_LINES:
        out.append(Problem("L7", "session block", f"{g.phone_lines(session)} phone lines > {g.SESSION_BLOCK_MAX_LINES}"))
    if g.phone_lines(note) > ex1_max:
        out.append(
            Problem(
                "L7",
                "[1]",
                f"exercise 1 note is {g.phone_lines(note)} phone lines > {ex1_max}: its set rows leave the first screen",
            )
        )


def _block_rule_problems(extra: list[str]) -> list[Problem]:
    """L3 past the block's two lines (#6460, owner ruling 2026-11-30 decision 9): the retired in-session load rule, by name,
    else any other extra line. #5758 (owner ruling 2026-12-10): ONE walk line may follow the low-energy line, in its own
    grammar (`hevy_note_grammar.WALK_LINE_RE`); a second one, or one off that grammar, is named."""
    if any(g.is_in_session_step(ln) for ln in extra):
        return [Problem("L3", "session block", f"carries the in-session load rule ({g.IN_SESSION_STEP_RULING})")]
    walks = [ln for ln in extra if g.is_walk_line(ln)]
    out: list[Problem] = []
    if any(not g.is_walk_line(ln) for ln in extra):
        out.append(
            Problem(
                "L3",
                "session block",
                "is more than the standard's lines (the session line, the low-energy line, the walk line when steps are behind)",
            )
        )
    if len(walks) > 1:
        out.append(Problem("L3", "session block", f"carries {len(walks)} walk lines; the standard's walk line is one"))
    if walks and not g.is_walk_line(extra[0]):
        out.append(Problem("L3", "session block", "the walk line goes right after the low-energy line"))
    bad = next((ln for ln in walks if not g.WALK_LINE_RE.match(ln.strip())), None)
    if bad is not None:
        out.append(Problem("L3", "session block", f"walk line {bad!r} is off the grammar ('Walk: ~‹n› min today to close the step gap.')"))
    return out


def _steppable(ex: LintExercise) -> bool:
    """A rep-counted lift with 2+ working rows — one the session's load rule can step (`session_block.steppable`)."""
    if ex.kind in ("cardio", "mobility", "carry"):
        return False
    work = _working(ex.rows)
    return len(work) >= 2 and all(r[2] is None or not str(r[2]).endswith((" min", " steps", " m")) for r in work)


def _session_effort(session: Optional[str]) -> Optional[str]:
    m = g.SESSION_LINE_RE.match((session or "").split("\n", 1)[0])
    return f"RPE {m.group('rpe')}" if m and m.group("rpe") else None


def _banned(note: str, where: str, out: list[Problem]) -> None:
    for pat, label, case_sensitive in g.BANNED:
        hit = re.search(pat, note, flags=0 if case_sensitive else re.I)
        if hit:
            out.append(Problem("L1", where, f"banned ({label}): {hit.group(0)!r}"))
    if g.TRUNCATION_RE.search(note):
        out.append(Problem("L12", where, "a note is never truncated ('…')"))
    for ln in note.split("\n"):
        if len(ln) > g.LINE_MAX_CHARS:
            out.append(Problem("L7", where, f"line {len(ln)} chars > {g.LINE_MAX_CHARS}: {ln[:40]!r}"))


def _top_load(work: list[Row]) -> Optional[float]:
    loads = [r[1] for r in work if r[1] is not None]
    return max(loads) if loads else None


def _rep_value(v: Optional[str]) -> Union[float, str, None]:
    """A row's or the text's rep count as a number when it is one ('8', '8.0' -> 8.0), else the text ('8–12', '30 min')."""
    try:
        return float(v) if v is not None else None
    except ValueError:
        return v


def _previous_for(prev: Previous, i: int) -> Optional[float]:
    if isinstance(prev, list):
        return prev[i] if i < len(prev) else (prev[-1] if prev else None)
    return prev


def _rep_top(reps: Optional[str]) -> Optional[float]:
    """A row's rep target's top: '8–15' -> 15, '8' -> 8; None for a duration / distance row."""
    if not reps:
        return None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(?:–(\d+(?:\.\d+)?))?", str(reps))
    return float(m.group(2) or m.group(1)) if m else None


def _lint_previous(ex: LintExercise, lines: list[str], where: str, out: list[Problem]) -> None:
    """L4: a working row more than one step from Hevy's PREVIOUS carries a reason, in the right direction.

    #5428 re-grade #2 (2026-10-31): the pick-load W line is no longer read as that reason (it instructs the feeler row;
    a stale PREVIOUS far from the row says why with its own `Lighter:` line); `New: replaces …` is wrong whenever a
    PREVIOUS exists (Hevy shows it beside the row); and a held load whose PREVIOUS reached the top of the range at
    RPE <= 8.5 says what moves it."""
    if ex.previous_lb is None or ex.kind == "carry":
        return
    reasons = [ln for ln in lines[1:] if g.REASON_RE.match(ln)]
    if any(ln.startswith(g.ROTATION_HEAD) for ln in reasons):
        out.append(
            Problem("L4", where, "'New: replaces …' over a PREVIOUS (Hevy shows it beside the row): New is only for a lift never logged")
        )
    work = _working(ex.rows)
    top = _top_load(work)
    hi = max((t for t in (_rep_top(r[2]) for r in work) if t is not None), default=None)
    held_top = (
        top is not None
        and not isinstance(ex.previous_lb, list)
        and abs(top - float(ex.previous_lb)) < 0.6
        and hi is not None
        and ex.previous_reps is not None
        and ex.previous_rpe is not None
        and float(ex.previous_reps) >= hi
        and float(ex.previous_rpe) <= g.HELD_TOP_MAX_RPE
    )
    if held_top and reasons and not any(g.HELD_TOP_RE.match(ln) for ln in reasons):
        # #5428 re-grade #3: "Same load: hit 15 again to move it up." beside a load rule that already steps 15 @ 8.5 today
        out.append(
            Problem(
                "L4",
                where,
                f"the reason contradicts the load rule or leaves its timeline open: {reasons[0]!r} (PREVIOUS's top reps at RPE <= 8.5 "
                f"earn a step: say what moves it, 'Same load: all sets to {g.fmt_num(hi)} reps, then up.')",
            )
        )
    if held_top and not reasons:
        out.append(
            Problem(
                "L4",
                where,
                f"held at PREVIOUS {g.fmt_num(top)} lb, which reached the top of {g.fmt_num(hi)} reps at RPE "
                f"{g.fmt_num(ex.previous_rpe)}, with no reason (what moves it?)",
            )
        )
    for i, r in enumerate(work):
        if not isinstance(ex.previous_lb, list) and r[1] != _top_load(work):
            # one PREVIOUS load is the TOP working load of his last session (`exercise_history.previous_load`), so it is
            # judged against the top row only: a top-set day's back-off sits under it by design (#5428 replay, bench
            # 225 top / 205 back-offs vs PREVIOUS 225 read as an unexplained drop). A per-row list judges every row.
            continue
        prev = _previous_for(ex.previous_lb, i)
        # a stack or cable load has no fixed step (standard §5: "a value he has logged on that machine"), so it is
        # never judged — the same rule as the producer (`lift_note.delta_word`)
        word = g.delta_word(r[1], prev, g.implement_step_lb(ex.kind, prev))
        if not word:
            continue
        if not reasons:
            out.append(
                Problem(
                    "L4",
                    where,
                    f"working row {i + 1} is {g.fmt_num(r[1] or 0)} lb against PREVIOUS {g.fmt_num(prev or 0)} lb with no reason line",
                )
            )
            return
        opposite = g.LIGHTER if word == g.HEAVIER else g.HEAVIER
        if any(ln.startswith(opposite + ":") for ln in reasons):
            out.append(Problem("L4", where, f"the reason says {opposite} but row {i + 1} is {word.lower()} than PREVIOUS"))
            return


def _lint_test(body: str, where: str, out: list[Problem], budget: int = g.TEST_MAX_LINES) -> None:
    """A fitness-test block (§3.8): line 1 `Test · ‹protocol›`, then the protocol one sentence per line within the phone
    budget. No effort grammar: the protocol is the effort (the charter's own bike test is "at RPE 6"). Every line's
    length and the banned scan run for it as for any note."""
    if g.phone_lines(body) > budget:
        out.append(Problem("L7", where, f"test note {g.phone_lines(body)} phone lines > {budget}"))


def _lint_lift(ex: LintExercise, body: str, where: str, out: list[Problem], live: bool = False) -> None:
    lines = body.split("\n")
    l1 = lines[0]
    rx = g.CARRY_LINE1_RE if ex.kind == "carry" else g.EFFORT_RE
    if not rx.match(l1):
        out.append(Problem("L3", where, f"line 1 is not the {'carry' if ex.kind == 'carry' else 'effort'} grammar: {l1!r}"))
    if g.phone_lines(body) > g.LIFT_MAX_LINES:
        out.append(Problem("L7", where, f"lift note {g.phone_lines(body)} phone lines > {g.LIFT_MAX_LINES}"))
    for ln in lines:
        if g.RESTATED_ROWS_RE.search(ln):
            out.append(Problem("L2", where, f"restates the set rows (Hevy shows them, with PREVIOUS): {ln!r}"))
    work = _working(ex.rows)
    msets = g.SET_COUNT_RE.search(body)
    if msets and int(msets.group(1)) != len(work):
        out.append(Problem("L4", where, f"text says {msets.group(1)} sets, the rows hold {len(work)} working sets"))
    loads = g.NAMED_LOAD_RE.findall(body)
    if ex.kind in g.PER_HAND_KINDS and any(not ph for ph in loads):
        out.append(Problem("L11", where, "a dumbbell load without 'per hand'"))
    if ex.kind == "carry":
        _lint_carry(ex, body, where, out)
    if ex.kind != "carry" and any(r[1] is not None for r in work) and g.PICK_LOAD_OPEN_TAIL in body:
        # #5428 re-grade #2: "find the load" over rows that carry the start load reads as "ignore the rows"
        out.append(Problem("L4", where, f"the W line says {g.PICK_LOAD_OPEN_TAIL!r} but the working rows carry a load"))
    # #5861 fix round 12: a LIVE draft never invents a load for a lift with no exposure in its window; on a MACHINE the W-set
    # feeler is the instruction (stable, low skill) — the rule stays for a barbell, and for every shadow draft
    kinds = ("barbell",) if live else ("barbell", "machine")
    if ex.kind in kinds and ex.compound and work and all(r[1] is None for r in work) and g.PICK_LOAD_OPEN_TAIL in body:
        # #5428 re-grade #6 (2026-11-08, 4 of 4 voices): the 11-06 Romanian deadlift asked him to "find the load" at RPE 8–9
        # after heavy squats, with no load on any row. A barbell or machine compound carries the engine's start load
        # (§3.3); with no basis for one, the draft is not ready — this fails it rather than shipping the open form
        out.append(
            Problem("L4", where, f"a {ex.kind} compound with no load on any working row asks him to {g.PICK_LOAD_OPEN_TAIL!r} (§3.3)")
        )
    layoff = [ln for ln in lines[1:] if ln.startswith(g.LAYOFF_HEAD)]
    for ln in layoff:
        if not g.LAYOFF_RE.match(ln):
            # re-grade #6: one layoff grammar — the gap (or `back after a break`), never a set count or a bare ordinal
            out.append(Problem("L4", where, f"the layoff line is not the standard's `Same load all sets: ‹gap›.`: {ln!r}"))
    capped = layoff or [ln for ln in lines[1:] if g.RETIRED_LAYOFF_RE.match(ln)]  # the retired wording caps the lift too
    if capped and any(g.PICK_LOAD_RESULT_RE.match(ln) for ln in lines):
        # re-grade #6 (4 of 4 voices): `No jumps: 3 sets today, 18 months off.` then `W at RPE 5 or less → one step` —
        # one line said hold, the next said add. The capped exposure holds its load.
        out.append(Problem("L4", where, "a capped lift (same load all sets) carries the W step line: it holds its load"))
    w_line = next((ln for ln in body.split("\n") if ln.startswith(("W set", "W at "))), None)
    if w_line and any(r[1] is not None for r in work) and not g.PICK_LOAD_RESULT_RE.match(w_line):
        # #5428 re-grade #4: "test the load." — a test with no result rule has nothing to act on
        out.append(Problem("L4", where, f"the W line gives its test no result rule: {w_line!r}"))
    if ex.kind not in g.PER_HAND_KINDS and "per hand" in body:
        out.append(Problem("L11", where, f"'per hand' on a {ex.kind} lift"))
    for lb in sorted({r[1] for r in work if r[1] is not None}):
        step = g.implement_step_lb(ex.kind, lb) if ex.kind in ("barbell", "dumbbell") else None
        if step and not g.on_step(lb, step):
            out.append(Problem("L5", where, f"{ex.kind} load {g.fmt_num(lb)} lb is not on a {g.fmt_num(step)} lb step"))
    work_loads = {r[1] for r in work}
    for lb in sorted({r[1] for r in ex.rows if r[0] == "W" and r[1] is not None} - work_loads):  # a feeler AT the work is the work's step
        if ex.kind in ("barbell", "dumbbell") and not g.on_step(lb, g.WARMUP_ROUNDING_LB):
            out.append(Problem("L5", where, f"warm-up {g.fmt_num(lb)} lb is not on a {g.fmt_num(g.WARMUP_ROUNDING_LB)} lb step"))
    if ex.kind != "carry" and l1.count("RPE") - l1.count("last set RPE") != 1:
        out.append(Problem("L6", where, f"line 1 carries {l1.count('RPE')} RPE expressions"))
    if not ex.familiar_pattern and any(g.FIRST_RETURN_RE.match(ln) for ln in lines[1:]):
        _lint_layoff_return(ex, l1, where, out)  # #6429: a familiar-pattern lift is never a layoff return, as the composer ruled
    _lint_previous(ex, lines, where, out)


LAYOFF_W_FROM_LB = 2 * g.WARMUP_ROUNDING_LB  # under this there is no W row lighter than the work on the 5-lb step


def _lint_layoff_return(ex: LintExercise, l1: str, where: str, out: list[Problem]) -> None:
    """L14 (owner ruling 2026-11-10, charter 1.41.0): the 11-11 torso rotation read `Lighter: first time in 2 years.` under
    `RPE 8–9, last set RPE 9–10`, with its W row at the working 100 lb. A first session back runs at the charter's
    layoff-return band, never a last-set target, and its W row sits below the work (one is owed over a load of 10 lb+)."""
    from training import effort_ceilings

    band = effort_ceilings.layoff_return_band()
    m = g.EFFORT_RE.match(l1)
    if band and m and ("last set" in l1 or float(m.group("rpe").split("–")[-1]) > float(band[1])):
        out.append(
            Problem("L14", where, f"a first session back after a long layoff reads {l1!r}, over the layoff band RPE {g.fmt_rpe(band)}")
        )
    work = [r[1] for r in _working(ex.rows) if r[1] is not None]
    w = [r[1] for r in ex.rows if r[0] == "W" and r[1] is not None]
    if work and w and max(w) >= max(work):
        out.append(Problem("L14", where, f"a first session back has a W row at {g.fmt_num(max(w))} lb, not lighter than the work"))
    elif work and not w and max(work) >= LAYOFF_W_FROM_LB:
        out.append(Problem("L14", where, "a first session back after a long layoff has no W row lighter than the work"))


def _lint_high_rep_climb(exs: list[LintExercise], out: list[Problem]) -> None:
    """L15 (owner ruling 2026-11-10): the 11-11 volume squat went out at 225 x 8–12 behind ONE W row (160 x 5) — the RDL
    ahead of it took the session's first climb. A barbell compound of the warm-up families at or over the warm-up floor
    whose working rep range tops out at 10 or more climbs at least two W rows (`warmup_sets.WARMUP_PRESCRIPTION`)."""
    from training.warmup_sets import WARMUP_PRESCRIPTION as rule

    for i, ex in enumerate(exs):
        if ex.kind != "barbell" or ex.anchor_family not in rule["compound_families"]:
            continue
        work = _working(ex.rows)
        top = _top_load(work)
        hi = max((t for t in (_rep_top(r[2]) for r in work) if t is not None), default=None)
        if top is None or top < float(rule["floor_lb"]) or hi is None or hi < int(rule["high_rep_from"]):
            continue
        n = sum(1 for r in ex.rows if r[0] == "W")
        if n < 2:
            out.append(Problem("L15", f"[{i + 1}] {ex.name}", f"a barbell compound at {g.fmt_num(hi)} reps climbs {n} W row(s), not 2+"))


_LEVEL_SPAN = re.compile(r"\bL(\d+) → L(\d+)\b")
_LEVEL_LADDER = re.compile(r"\bL(\d+) to min (\d+) · up (a level|(\d+) levels) every (\d+) min (?:from min \d+ )?to min (\d+)")


def _levels(line1: str, clock: str) -> set[int]:
    """Every level the ride uses (L9, standard §3.7 "≤ 3 levels"): the levels named, every level a line-1 span
    `L11 → L15` passes through, and every rung of a clock ladder `L11 to min 6 · up a level every 2 min to min 14` — the
    2026-10-30 re-grade's hill named two levels and climbed five, and the old check counted the two."""
    levels = {int(x) for x in re.findall(r"\bL(\d+)", line1 + " " + clock)}
    for a, b in _LEVEL_SPAN.findall(line1 + " " + clock):
        levels |= set(range(min(int(a), int(b)), max(int(a), int(b)) + 1))
    for base, start, _word, n, every, end in _LEVEL_LADDER.findall(clock):
        step = int(n or 1)
        rungs = max(0, (int(end) - int(start)) // max(1, int(every)))
        levels |= {int(base) + step * i for i in range(rungs + 1)}
    return levels


_CLOCK_NUM = re.compile(r"(?<![\w.])(\d+)(?![\w.%])")
_MIN_LIST_BEFORE = re.compile(r"min(?: [\d]+[,]?)*(?:,| and)? ?$")


def _lint_carry(ex: LintExercise, body: str, where: str, out: list[Problem]) -> None:
    """L11 on a carry (#5428 re-grade #2): the distance box holds his STEP count (owner 2026-10-25, #5373) and Hevy passes
    the number through unconverted, so a carry row is a whole number of steps, the note names no metres, and the note
    says where the steps go."""
    hit = g.CARRY_METRE_RE.search(body)
    if hit:
        out.append(Problem("L11", where, f"a carry note names metres ({hit.group(0)!r}); the row is a step count"))
    steps = [r[2] for r in _working(ex.rows) if r[2] and str(r[2]).endswith(" steps")]
    if any(not re.fullmatch(r"\d+ steps", s) for s in steps):
        out.append(Problem("L11", where, f"a carry row is not a whole step count: {steps}"))
    if steps and g.CARRY_STEPS_LINE not in body.split("\n"):
        out.append(Problem("L11", where, f"a step-count carry without {g.CARRY_STEPS_LINE!r}"))
    # #5428 re-grade #3: "pick the load per hand" gave no number to start from and no rule after set 1
    if not any(g.CARRY_ADJUST_RE.match(ln) for ln in body.split("\n")):
        out.append(Problem("L4", where, "a carry with no adjust rule after set 1"))
    m = g.CARRY_LINE1_RE.match(body.split("\n", 1)[0])
    if m and m.group("start") and any(r[1] is None for r in _working(ex.rows)):
        # #5428 re-grade #4: the start load lived only in the note, so the logged set recorded none
        out.append(Problem("L4", where, "the carry's start load is in the note but not on its rows"))
    if ex.previous_lb is not None and m and not m.group("start"):
        out.append(
            Problem("L4", where, f"a carry with his last load on file ({g.fmt_num(float(ex.previous_lb))} lb per hand) names no start")
        )


_PIN_RE = re.compile(r"\bpins?\b", re.I)
_LATER_SETS_RE = re.compile(r"\blater sets\b", re.I)


def _lint_set_words(ex: LintExercise, note: str, where: str, out: list[Problem]) -> None:
    """L11 (#5428 re-grade #2) over the WHOLE note, session block included (it sits on exercise 1 and is read with it):
    a dumbbell has no pins, and a one-set lift has no later sets."""
    if ex.kind == "dumbbell" and _PIN_RE.search(note):
        out.append(Problem("L11", where, "'pins' on a dumbbell lift (a step is lb per hand)"))
    own_lines = "\n".join(ln for ln in note.split("\n") if not ln.startswith(g.OTHER_LIFTS_HEAD))  # addressed to the others
    if ex.kind not in ("cardio", "mobility") and len(_working(ex.rows)) <= 1 and _LATER_SETS_RE.search(own_lines):
        out.append(Problem("L11", where, "'later sets' on a lift with one working set"))
    # #6460 (owner ruling 2026-11-30, decision 9): no in-session load step on any lift (the block's own is L3's)
    from training import session_block

    step = next((ln for ln in session_block.split(note)[1].split("\n") if g.is_in_session_step(ln)), None)
    if step:
        out.append(Problem("L11", where, f"an in-session load step {step.strip()!r} ({g.IN_SESSION_STEP_RULING})"))


def _lint_intervals(m: "re.Match[str]", lines: list[str], clock: list[str], where: str, out: list[Problem]) -> None:
    """L9 on an interval ride (#5428 re-grade #2, standard §3.7): line 1's `La/Lb` is his steady level and the hard level
    `INTERVAL_HARD_STEP` over it (owner ruling 2026-11-08: two; was one); the clock names the easy level before, between
    and after the reps; the escape is checked as rep 1 ends, never at a bare minute (that minute is also where the easy
    minutes start), and moves the reps one level either way — never down to the easy level."""
    pair = re.fullmatch(r"L(\d+)/L(\d+)", m["levels"].strip())
    if pair and int(pair.group(2)) - int(pair.group(1)) != g.INTERVAL_HARD_STEP:
        out.append(
            Problem(
                "L9",
                where,
                f"interval levels {m['levels'].strip()}: the hard level is his steady level + {g.INTERVAL_HARD_STEP} (owner ruling 2026-11-08)",
            )
        )
    for c in clock:
        if " between" in c and "before" not in c:
            out.append(Problem("L9", where, "interval clock names no level before and after the reps (warm-up, cool-down)"))
        if re.search(r"Full sentences at min \d+", c):
            out.append(Problem("L9", where, "interval talk check at a bare minute; it lands as a hard rep ends"))
        # #5428 re-grade #3: the warm-up, recoveries and cool-down carry their talk words
        if not re.search(rf"L\d+ \(({'|'.join(g.TALK_WORDS)})\)", c):
            out.append(Problem("L9", where, "interval clock gives the easy minutes no talk words"))
        if re.search(r"\bL\d+ \d+ min\b", c):
            # re-grade #6: `L12 2 min at min 6` read as one number pair; the rep length comes first, then its level
            out.append(Problem("L9", where, "interval clock sets a level and the rep length side by side ('L12 2 min')"))
    easy = int(pair.group(1)) if pair else None
    hard = int(pair.group(2)) if pair else None
    for ln in lines[1:]:
        for esc in re.findall(r"→ (?:reps at )?L(\d+)", ln):
            if hard is not None and abs(int(esc) - hard) > g.INTERVAL_ESCAPE_STEP:
                out.append(Problem("L9", where, f"interval escape L{hard} → L{esc} is more than one level"))
    if hard is not None and not any(
        (mm := g.INTERVAL_ESCAPE_RE.match(ln))
        and int(mm["up"]) == hard + g.INTERVAL_ESCAPE_STEP
        and int(mm["down"]) == hard - g.INTERVAL_ESCAPE_STEP
        and int(mm["down"]) > int(easy or 0)
        for ln in lines
    ):
        # #5428 re-grade #4: never the recovery level on "can't talk" (`none → L11` cancelled the intervals). Re-grade #6:
        # each branch names the level the reps move to (`can't talk → 1 min at L12` could not be parsed mid-rep)
        out.append(
            Problem(
                "L9",
                where,
                "interval escape is not full sentences → reps one level up, can't talk → reps one level down (over the easy level)",
            )
        )


def _lint_cardio(body: str, where: str, followed: bool, out: list[Problem]) -> None:
    lines = body.split("\n")
    # #5796 (owner ruling 2026-11-11): the RPE capture prompt opens a drafted cardio note; it is an input field, so the
    # rules below read the note after it. Anywhere else it is a misplaced prompt.
    if lines[0].strip() == g.CARDIO_RPE_CAPTURE_LINE and len(lines) > 1:
        lines = lines[1:]
        body = "\n".join(lines)
    if any(ln.strip() == g.CARDIO_RPE_CAPTURE_LINE for ln in lines):
        out.append(Problem("L3", where, f"the {g.CARDIO_RPE_CAPTURE_LINE!r} prompt is the note's first line only"))
    m = g.CARDIO_LINE1_RE.match(lines[0])
    if not m:
        out.append(Problem("L3", where, f"cardio line 1 grammar: {lines[0]!r}"))
    elif "mph" in body and m["machine"] not in g.SPEED_MACHINES:
        out.append(Problem("L11", where, f"speed on a {m['machine']} (an output, not a setting)"))
    if m and not g.talk_agrees([float(x) for x in m["rpe"].split("–")], m["talk"]):
        # the talk words are fixed per effort (standard §3.7's table): "RPE 5–7 (short phrases)" says RPE 5 is short phrases
        out.append(Problem("L3", where, f"RPE {m['rpe']} is not the talk table's row for {m['talk']!r}"))
    budget = g.CARDIO_INTERVAL_MAX_LINES if any(g.INTERVAL_ESCAPE_RE.match(ln) for ln in lines) else g.CARDIO_MAX_LINES
    if g.phone_lines(body) > budget:
        out.append(Problem("L7", where, f"cardio note {g.phone_lines(body)} phone lines > {budget}"))
    if g.CARDIO_MINUTES_ON_LINE1_RE.search(lines[0]):
        out.append(Problem("L2", where, "line 1 restates the duration row"))
    if len(lines[0]) > g.CARDIO_LINE1_MAX_CHARS:
        out.append(Problem("L7", where, f"cardio line 1 {len(lines[0])} chars > {g.CARDIO_LINE1_MAX_CHARS}"))
    if len(body) > g.CARDIO_NOTE_MAX_CHARS:
        out.append(Problem("L7", where, f"cardio note {len(body)} chars > {g.CARDIO_NOTE_MAX_CHARS}"))
    clock = [ln for ln in lines if g.is_clock_line(ln)]
    hard = bool(m and m["hard"])
    rpe_lo = float(m["rpe"].split("–")[0]) if m else 0.0
    if (hard or rpe_lo >= 6) and not clock:
        out.append(Problem("L9", where, "a tempo, hill or interval ride without a ⌚ clock line"))
    for c in clock:
        if len(c) > g.CLOCK_LINE_MAX_CHARS:
            out.append(Problem("L7", where, f"clock line {len(c)} chars > {g.CLOCK_LINE_MAX_CHARS}"))
        # every number on the clock line is a level (L11), a grade (8%), or carries "min" on one side
        for mt in _CLOCK_NUM.finditer(c):
            before, after = c[: mt.start()], c[mt.end() :]
            if before.endswith("L") or after.startswith(" min") or _MIN_LIST_BEFORE.search(before):
                continue
            out.append(Problem("L9", where, f"clock number {mt.group(1)} has no 'min' unit"))
            break
        # re-grade #6 (owner ruling 2026-11-08, hard = steady + 2): the escape's levels are not counted — it swaps the hard
        # level for one beside it, so the ride as ridden still uses at most three; the escape is checked on its own below
        levels = _levels(lines[0], c)
        if len(levels) > g.CLOCK_MAX_LEVELS:
            out.append(Problem("L9", where, f"{len(levels)} levels > {g.CLOCK_MAX_LEVELS}"))
    if hard and not any(re.search(r"(?:at|from) min \d+(?:, \d+)+", c) for c in clock):
        out.append(Problem("L9", where, "intervals without their start minutes"))
    if hard and m:
        _lint_intervals(m, lines, clock, where, out)
    has_after = any(ln.startswith("After:") for ln in lines)
    if followed and not has_after:
        out.append(Problem("L10", where, "a Hevy block follows the cardio but there is no After line"))
    if not followed and has_after:
        out.append(Problem("L10", where, "an After line with nothing after the cardio"))
    for ln in lines:
        if ln.startswith("After:") and len(ln) > g.AFTER_LINE_MAX_CHARS:
            out.append(Problem("L7", where, f"After line {len(ln)} chars > {g.AFTER_LINE_MAX_CHARS}"))
    if g.HR_RE.search(body) and not re.search(r"RPE", lines[0]):
        out.append(Problem("L8", where, "HR used as the lead cardio target (RPE and the talk test lead; zones not re-baselined)"))


def _lint_cues(rt: LintRoutine, bodies: list[str], out: list[Problem], not_checked: list[str]) -> None:
    """L8: the first exercise of each cue family carries a cue; no cue from another family; prep cues match."""
    cue_family = {v: k for k, v in g.FAMILY_CUES.items()}
    prep_family = {v: k for k, v in g.PREP_CUES.items()}
    seen: set[str] = set()
    known = 0
    for i, (ex, body) in enumerate(zip(rt.exercises, bodies)):
        where = f"[{i + 1}] {ex.name}"
        present = {fam for cue, fam in cue_family.items() if cue in body}
        if ex.family is not None:
            known += 1
            wrong = sorted(present - {ex.family})
            if wrong:
                out.append(Problem("L8", where, f"a {wrong[0]} cue on a {ex.family} exercise"))
            if ex.family not in seen:
                lines = body.split("\n")[1:]
                # #5771: the fallback line (`If taken: …`) names other exercises; it is never the family's cue
                free = [
                    ln
                    for ln in lines
                    if not g.REASON_RE.match(ln)
                    and not ln.startswith("W set:")
                    and ln not in prep_family
                    and not g.FALLBACK_RE.match(ln)
                    and not g.ADDED_RE.match(ln)  # #6365: the fill's name line is not its cue
                ]
                if ex.family not in present and not free:
                    out.append(Problem("L8", where, f"first {ex.family} exercise without its cue ({g.FAMILY_CUES[ex.family]!r})"))
                seen.add(ex.family)
        for cue, fam in prep_family.items():
            if cue in body and ex.anchor_family is not None and ex.anchor_family != fam:
                out.append(Problem("L8", where, f"the {fam} prep cue on a {ex.anchor_family} lift"))
    if not known:
        not_checked.append("L8 family cue: no exercise's cue family is known")


def lint_routine(rt: LintRoutine) -> LintResult:
    """Every rule over one routine. `problems == []` is the A-grade bar."""
    out: list[Problem] = []
    not_checked = list(rt.not_checked)
    exs = rt.exercises
    bodies: list[str] = []
    total = 0
    for i, ex in enumerate(exs):
        where = f"[{i + 1}] {ex.name}"
        note = ex.note or ""
        body = note
        test_first = False
        if i == 0:
            session, body = _split_session(note)
            test_first = _test_first(rt, body)
            if session is None and any(e.kind not in ("cardio", "mobility") for e in exs):
                # a cardio-only session has no big lifts and no load rule: no block (session_block.place_on_first)
                out.append(Problem("L12", where, "exercise 1 does not open with the session block"))
            else:
                _lint_session(session, note, out, rt, g.EX1_TEST_FIRST_MAX_LINES if test_first else g.EX1_MAX_LINES)
                eff = _session_effort(session)
                first = body.split("\n", 1)[0]
                if eff and first == eff:
                    out.append(Problem("L6", where, f"exercise 1 repeats the session line's effort ({eff!r})"))
                elif eff and not g.EFFORT_RE.match(first) and ex.kind not in ("cardio", "mobility", "carry"):
                    body = eff + ("\n" + body if body else "")  # the session line IS exercise 1's effort
        bodies.append(body)
        total += len(note)
        _banned(note, where, out)
        _lint_set_words(ex, note, where, out)
        if g.is_test_note(body):
            # a fitness-test block (§3.8): its own grammar, whatever the movement's kind (#5428, 2026-11-08)
            _lint_test(body, where, out, g.TEST_FIRST_MAX_LINES if test_first else g.TEST_MAX_LINES)
        elif ex.kind == "cardio":
            followed = any(e.kind != "cardio" for e in exs[i + 1 :])
            _lint_cardio(body, where, followed, out)
        elif ex.kind == "mobility":
            if body and g.phone_lines(body) > g.MOBILITY_MAX_LINES:
                out.append(Problem("L7", where, f"mobility note {g.phone_lines(body)} phone lines > {g.MOBILITY_MAX_LINES}"))
        else:
            _lint_lift(ex, body, where, out, live=rt.live)
        mw = g.W_TEXT_RE.search(body)
        if mw:
            wreps = {r[2] for r in ex.rows if r[0] == "W"}
            said = mw.group(2) or mw.group(1)
            # compared as numbers: a wire rep count of 8.0 (a float off the stored IR) is the text's 8 (#5428 replay)
            if {_rep_value(w) for w in wreps} != {_rep_value(said)}:
                out.append(Problem("L4", where, f"the W text says {said} reps, the W rows hold {sorted(str(w) for w in wreps)}"))
        w = [r[1] for r in ex.rows if r[0] == "W" and r[1] is not None]
        work = [r[1] for r in _working(ex.rows) if r[1] is not None]
        # a capped lift's feeler keeps its row but not its step line (re-grade #6): its layoff line says the load holds
        feeler = (
            len(w) == 1
            and work
            and w[0] == max(work)
            and any(g.PICK_LOAD_RESULT_RE.match(ln) or g.LAYOFF_RE.match(ln) for ln in body.split("\n"))
        )
        if w and not feeler and (w != sorted(w) or (work and w[-1] >= work[0])):
            # (#5428 re-grade #4: the pick-load feeler is a W row AT the start load — it is the test of that load)
            out.append(Problem("L5", where, "warm-up rows do not ascend below the work"))
    for i, ex in enumerate(exs):
        if ex.kind == "dumbbell" and ex.compound:
            work = [r[1] for r in _working(ex.rows) if r[1]]
            if work and max(work) >= g.DB_BIG_STEP_FROM_LB:
                if not any(r[0] == "W" for r in ex.rows):
                    out.append(Problem("L13", f"[{i + 1}] {ex.name}", "the first dumbbell compound at 50 lb per hand or more has no W row"))
                break
    _lint_high_rep_climb(exs, out)
    _lint_cues(rt, bodies, out, not_checked)
    if not rt.previous_supplied:
        not_checked.append(f"L4 PREVIOUS: inputs_snapshot[{PREVIOUS_LOADS_KEY!r}] absent")
    if total > g.ROUTINE_TOTAL_MAX_CHARS:
        out.append(Problem("L7", "routine", f"total {total} chars > {g.ROUTINE_TOTAL_MAX_CHARS}"))
    return LintResult(problems=out, not_checked=not_checked, total_chars=total)


# ── fixtures and the wire ──────────────────────────────────────────────────────────────────────────────────────────


_CARRY_RE = re.compile(r"carry|carries|farmer|suitcase", re.I)
_MOBILITY_RE = re.compile(r"stretch|mobility|yoga|foam roll", re.I)


def kind_of(movement_key: str, entry: Optional[dict[str, Any]]) -> str:
    """The implement kind of one movement, from its catalog entry (`equipment`, Hevy type, primary muscle)."""
    from training.cardio_note import MACHINES  # the cardio machines the composer knows

    e = entry or {}
    key = str(movement_key or "").lower()
    title = str(e.get("title") or key)
    if key in MACHINES or e.get("primary_muscle") == "cardio":
        return "cardio"
    if e.get("hevy_type") == "short_distance_weight" or _CARRY_RE.search(title) or _CARRY_RE.search(key):
        return "carry"
    if _MOBILITY_RE.search(title) or _MOBILITY_RE.search(key):
        return "mobility"
    eq = e.get("equipment")
    if eq is None:
        for word, kind in (
            ("dumbbell", "dumbbell"),
            ("db_", "dumbbell"),
            ("barbell", "barbell"),
            ("cable", "cable"),
            ("machine", "machine"),
        ):
            if word in key:
                return kind
        return "other"
    return {"dumbbell": "dumbbell", "barbell": "barbell", "machine": "machine", "plate": "machine", "cable": "cable"}.get(
        str(eq), "bodyweight" if eq in ("none", "resistance_band") else "other"
    )


def family_of(movement_key: str, entry: Optional[dict[str, Any]]) -> Optional[str]:
    """The cue family (standard §4) the linter can derive on its own: the catalog anchor family, with the leg press
    told apart from the squat. Lane B's movement_cues may supply a fuller classifier (`lint_wire(family_of=...)`)."""
    e = entry or {}
    title = str(e.get("title") or movement_key or "").lower()
    if "leg press" in title:
        return "leg_press"
    if "calf" in title and "press" in title:
        return "calf_press"
    return g.ANCHOR_TO_CUE_FAMILY.get(str(e.get("anchor_family") or ""))


def entry_for(movement_key: str, catalog: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """The catalog entry for a movement key; a `tmpl:<id>` key (a block the chat named by Hevy template) resolves
    through the entries' `hevy_template_id_hint`."""
    cat = catalog or {}
    key = str(movement_key or "")
    if key in cat:
        return cat[key]
    if key.lower().startswith("tmpl:"):
        tid = key[5:].strip().upper()
        for entry in cat.values():
            if isinstance(entry, dict) and str(entry.get("hevy_template_id_hint") or "").strip().upper() == tid:
                return entry
    return None


def _count_text(v: Any) -> str:
    """A rep count as Matthew reads it: 8.0 (a float off the stored IR) -> '8'; a non-number stays as written."""
    try:
        return g.fmt_num(float(v))
    except (TypeError, ValueError):
        return str(v)


def _reps_of(s: dict[str, Any]) -> Optional[str]:
    rr = s.get("rep_range") or {}
    lo, hi = rr.get("start"), rr.get("end")
    if lo is not None and hi is not None:
        return _count_text(lo) if lo == hi else f"{_count_text(lo)}–{_count_text(hi)}"
    if s.get("reps") is not None:
        return _count_text(s["reps"])
    if s.get("duration_seconds"):
        return f"{int(round(float(s['duration_seconds']) / 60))} min"
    if s.get("distance_meters"):
        return f"{g.fmt_num(float(s['distance_meters']))} m"
    return None


def _rows_of(sets: list[dict[str, Any]], *, carry: bool = False) -> list[Row]:
    """The wire's rows. On a carry the distance is his step count (#5373), so it reads `60 steps`, never `60 m`."""
    rows: list[Row] = []
    for s in sets or []:
        kind = "W" if str(s.get("type") or "") == "warmup" else "N"
        kg = s.get("weight_kg")
        lb = None if kg is None else round(float(kg) / KG_PER_LB, 1)
        reps = _reps_of(s)
        if carry and s.get("distance_meters") and not s.get("reps") and not s.get("rep_range"):
            reps = f"{g.fmt_num(float(s['distance_meters']))} steps"
        rows.append((kind, lb, reps))
    return rows


def _num_or_none(v: Any) -> Optional[float]:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _previous_value(v: Any) -> Previous:
    if isinstance(v, dict):
        v = v.get("loads_lb", v.get("lb"))
    if isinstance(v, (list, tuple)):
        return [None if x is None else float(x) for x in v]
    return None if v is None else float(v)


def from_wire(
    body: dict[str, Any],
    ir: Any = None,
    *,
    catalog: Optional[dict[str, Any]] = None,
    family_fn: Optional[Callable[[str, Optional[dict[str, Any]]], Optional[str]]] = None,
) -> LintRoutine:
    """A compiled wire body (+ the IR it came from) as a LintRoutine. The IR's primary exercises pair with the wire's
    exercises by position (the compiler emits them in order); without an IR every kind is 'other'."""
    routine = (body or {}).get("routine") or body or {}
    wire = routine.get("exercises") or []
    keys: list[str] = []
    first_tag = ""
    snap: dict[str, Any] = {}
    from training.fitness_tests import FITNESS_TEST_TAG_PREFIX

    if ir is not None:
        from training.hevy_compiler import _primary_exercises

        primary = _primary_exercises(ir)
        keys = [str(b.movement_key) for b in primary]
        first_tag = str(getattr(primary[0], "rationale_tag", "") or "") if primary else ""
        snap = getattr(ir, "inputs_snapshot", None) or {}
    not_checked: list[str] = []
    if catalog is None:
        from training.logging_conventions import catalog_movements

        catalog = catalog_movements()
    if not catalog:
        not_checked.append("kinds: the movement catalog was not read; kinds come from the movement keys")
    if ir is None:
        not_checked.append("kinds: no IR; every exercise is linted as 'other'")
    prev_map = snap.get(PREVIOUS_LOADS_KEY)
    notes_rec = snap.get("lift_notes")
    note_map: dict[str, Any] = notes_rec if isinstance(notes_rec, dict) else {}
    fam = family_fn or family_of
    exs: list[LintExercise] = []
    for i, w in enumerate(wire):
        key = keys[i] if i < len(keys) else ""
        entry = entry_for(key, catalog) if key else None
        kind = kind_of(key, entry) if key else "other"
        prev = prev_map.get(key) if isinstance(prev_map, dict) else None
        exs.append(
            LintExercise(
                name=str((entry or {}).get("title") or key or f"exercise {i + 1}"),
                kind=kind,
                rows=_rows_of(w.get("sets") or [], carry=kind == "carry"),
                note=str(w.get("notes") or ""),
                compound=bool((entry or {}).get("anchor_family")),
                family=fam(key, entry) if key else None,
                anchor_family=(entry or {}).get("anchor_family"),
                previous_lb=_previous_value(prev),
                previous_reps=_num_or_none(prev.get("reps")) if isinstance(prev, dict) else None,
                previous_rpe=_num_or_none(prev.get("rpe")) if isinstance(prev, dict) else None,
                familiar_pattern=g.is_familiar_pattern(note_map.get(key)) if key else False,
            )
        )
    return LintRoutine(
        exercises=exs,
        previous_supplied=isinstance(prev_map, dict),
        title=str(routine.get("title") or ""),
        not_checked=not_checked,
        live=LIVE_MARK in (snap.get("session_prescription") or {}),
        test_first=bool(first_tag.startswith(FITNESS_TEST_TAG_PREFIX)),
    )


def lint_wire(body: dict[str, Any], ir: Any = None, *, catalog: Optional[dict[str, Any]] = None, family_fn: Any = None) -> LintResult:
    """Lint a compiled routine body (hevy_compiler output) against the standard."""
    return lint_routine(from_wire(body, ir, catalog=catalog, family_fn=family_fn))


def lint_mode() -> str:
    """HEVY_NOTE_LINT_MODE: off | warn (default) | enforce. An unknown value reads as warn. `enforce` is declared, not built:
    nothing refuses on it (module doc), so it acts as warn."""
    v = (os.environ.get(MODE_ENV) or DEFAULT_MODE).strip().lower()
    return v if v in MODES else DEFAULT_MODE


def check_compiled(body: dict[str, Any], ir: Any = None) -> Optional[LintResult]:
    """The compiler's hook: lint, LOG, return. It never raises and never changes the body, in any mode — a lint
    defect cannot block a write (`enforce` would belong in the commit gate, and is not built there)."""
    mode = lint_mode()
    if mode == "off":
        return None
    try:
        res = lint_wire(body, ir)
    except Exception as e:  # noqa: BLE001 — a linter bug must never block a routine write
        logger.warning(f"hevy note lint: not run ({type(e).__name__}: {e})")
        return None
    title = str(((body or {}).get("routine") or {}).get("title") or "")
    if res.problems:
        shown = "; ".join(res.lines()[:12])
        more = f" (+{len(res.problems) - 12} more)" if len(res.problems) > 12 else ""
        logger.warning(f"hevy note lint ({mode}): {len(res.problems)} problem(s) on {title!r}: {shown}{more}")
    else:
        # #5428 (2026-10-30): a clean lint logged nothing, so "no problem line" after a predraft proved nothing — the
        # positive line is what a reader of the log looks for
        n = len(((body or {}).get("routine") or {}).get("exercises") or [])
        logger.info(f"hevy note lint ({mode}): clean ({title!r}, {n} exercises)")
    return res
