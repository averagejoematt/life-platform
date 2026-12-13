"""
hevy_note_grammar.py — the words, line shapes and budgets of a Hevy routine note (#5428).

The machine half of `docs/coaching/HEVY_NOTE_STANDARD.md`. Every producer that writes text into a
routine's Pinned Routine Note (`routine.exercises[].notes`) builds its lines from here, and
`training.hevy_note_lint` checks the compiled wire against the same constants, so the writer and
the checker cannot drift apart.

What a note is FOR (standard §1): Hevy already shows, per set row, the prescribed load × reps and
the PREVIOUS column, and it shows every note in full. So a note never restates the rows. A lift
note is the effort first, then at most one reason and one cue. Exercise 1's note opens with the
session block (the session line and the low-energy line). Length is scroll, so budgets are counted in phone lines.

Owner rulings this module encodes (dated in the standard §0):
  * 2026-10-27 R1/R2, then 2026-10-27 ~04:50Z: no medical, ECG or safety text on the wire. The
    session block is the session line and the low-energy option — nothing else (the load rule retired, below).
  * 2026-10-27 R3: the load rule (+10 lb at RPE <= 7, +5 lb at RPE 8, +5 max under 40 lb, once) — RETIRED: the
    2026-11-14 ruling took the in-session step off the engine, and the 2026-11-30 ruling (decision 9, #6460) retires it
    everywhere. No builder here writes an in-session step: the block is the session line and the low-energy line, a held
    top-of-range lift says what moves it next (`held_top_line`), a carry adjusts next session (`carry_adjust_line`). The
    old wording stays below only so readers can RECOGNISE it (`is_in_session_step`) — to strip it, and to lint it.
  * 2026-10-27 ~04:50Z: warm-up text is at most one prep-movement cue per compound family (the
    #5049 table: band pull-aparts / hip hinges / ankle and hip mobility). No general warm-up block.
  * 2026-12-10 (#5758): when the day's steps are projected behind, the session block carries ONE walk line after the
    low-energy line (`walk_line`); its minutes are the plan's gap-closing walk (`training.step_gap_walk`), never this
    module's. Absent on every other day.

Pure apart from one cached charter read at import (the load step in LOAD_RULE_LINE, the way routine_title reads
the compounds band); no clock.
"""

from __future__ import annotations

import re
from typing import Optional, Union

from training import cardio_model

GRAMMAR_VERSION = "hevy-note-grammar@1.9.0"  # 1.1.0: re-grade #2; 1.2.0: re-grade #3; 1.3.0: re-grade #4; 1.4.0: the test-block grammar;
# 1.5.0: re-grade #6 (2026-11-08) — one layoff line, plain load-rule line 4, intervals at steady + 2 (see each builder);
# 1.6.0: owner ruling 2026-11-10 — a first session back after a long layoff (`FIRST_RETURN_RE`);
# 1.7.0: #6429 — a familiar-pattern lift's stale-PREVIOUS reason (`familiar_reason_line`), never a layoff's gap words;
# 1.8.0: #6460 (owner ruling 2026-11-30, decision 9) — the in-session load step retired everywhere (`is_in_session_step`);
# 1.9.0: #5758 (owner ruling 2026-12-10) — the session block's optional walk line when steps are behind (`walk_line`)

Rpe = Union[float, int, tuple[float, float], list[float]]

# ── budgets (standard §7), in phone lines ───────────────────────────────────────────────────────────────────────────
# PHONE_CHARS is an INFERENCE (a conservative ~6.1-inch phone line); one screenshot of the next committed routine
# calibrates it. The test that stays true either way: exercise 1's first set row is on the first screen.
PHONE_CHARS = 40
SESSION_LINE_MAX_CHARS = 60
SESSION_BLOCK_MAX_LINES = 7
EX1_MAX_LINES = 11
LIFT_MAX_LINES = 4
CARDIO_MAX_LINES = 6
# #5428 re-grade #4: an interval ride's two-way escape (full sentences up; can't talk → shorter reps at the same level) is
# two phone lines; with line 1, the clock and the After line that is 7. Re-grade #6 (2026-11-08): the clock names its hard
# level after the rep length (`2 min at L13 from min …`, so the number pair is not read as one), which takes a start list
# of five two-digit minutes (a 40-min ride) to three phone lines: 8. Every other cardio note keeps 6.
CARDIO_INTERVAL_MAX_LINES = 8
CARDIO_LINE1_MAX_CHARS = 80
CARDIO_NOTE_MAX_CHARS = 240
CLOCK_LINE_MAX_CHARS = 110
AFTER_LINE_MAX_CHARS = 40
MOBILITY_MAX_LINES = 2
LINE_MAX_CHARS = 120  # no single line longer than three phone lines
ROUTINE_TOTAL_MAX_CHARS = 1600
CLOCK_MAX_LEVELS = 3
# #5796 (owner ruling 2026-11-11): a drafted cardio note opens with this line, a prompt he overwrites with the effort he
# rode at ("RPE 7"). Hevy's wire has an `rpe` slot on a duration set, but none of his timed sets has ever carried one, so the
# note is where cardio effort is logged. Not counted in the cardio line or character budgets (an input field, not prose).
CARDIO_RPE_CAPTURE_LINE = "RPE _"


def phone_lines(text: str) -> int:
    """How many phone lines `text` wraps to at PHONE_CHARS per line (an empty line still costs one)."""
    return sum(max(1, -(-len(ln) // PHONE_CHARS)) for ln in (text or "").split("\n"))


# ── the session block (standard §3.1) ───────────────────────────────────────────────────────────────────────────────
SESSION_DAYS = (
    "Upper volume",
    "Upper heavy",
    "Lower volume",
    "Lower heavy",
    "Shoulders + arms",
    "Full body",
    "Minimum",
    "Travel",
)
# owner ruling 2026-10-27 ~04:50Z ("yes add it back"): the low-energy option returns as one line.
LOW_ENERGY_LINE = "Low energy → first 2 lifts + easy cardio."
# #5428 re-grade #2 (2026-10-31): a session whose only cardio is a hard kind (intervals, tempo, hills) has no easy cardio
# to fall back on, so the line names the change instead of promising a block that is not there.
LOW_ENERGY_HARD_CARDIO_LINE = "Low energy → first 2 lifts + cardio, no hard efforts."
LOW_ENERGY_LIFTS_LINE = "Low energy → first 2 lifts, then stop."
"""#5861 fix round 9, LIVE only (`live_program.annotate`): a morning that hosts no cardio block (purposeful cardio, owner ruling 4)
never promises 'easy cardio'. Shadow sessions never carry it (`low_energy_line` is unchanged)."""
LOW_ENERGY_LINES = (LOW_ENERGY_LINE, LOW_ENERGY_HARD_CARDIO_LINE, LOW_ENERGY_LIFTS_LINE)
HARD_CARDIO_KINDS = ("tempo", "hills", "intervals")  # `cardio_menu.HARD`


def low_energy_line(cardio_kinds: Optional[list[str]] = None) -> str:
    """Session line 2: the hard-cardio form when the session's cardio blocks are ALL hard kinds, else the ruled line."""
    kinds = [k for k in (cardio_kinds or []) if k]
    return LOW_ENERGY_HARD_CARDIO_LINE if kinds and all(k in HARD_CARDIO_KINDS for k in kinds) else LOW_ENERGY_LINE


# #5758 (owner ruling 2026-12-10): the session block's optional third line — ONE short walk line when the day's steps are
# projected behind (`step_gap_walk.hevy_note`). Its minutes are the plan's gap-closing walk, rounded up to 5 there; this
# module only words it. No numbers but the minutes: the goal, the projection and the floor stay on the stored record.
WALK_LINE_HEAD = "Walk: ~"
WALK_LINE_RE = re.compile(r"^Walk: ~(?P<minutes>[1-9]\d*) min today to close the step gap\.$")


def walk_line(minutes: object) -> Optional[str]:
    """`Walk: ~25 min today to close the step gap.` — None for no positive whole number of minutes (absence is absence)."""
    try:
        m = int(minutes)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return None
    return f"{WALK_LINE_HEAD}{m} min today to close the step gap." if m > 0 else None


def is_walk_line(line: object) -> bool:
    """True when `line` is the session block's walk line (or an off-grammar line wearing its head: L3 names it)."""
    return str(line or "").strip().startswith(WALK_LINE_HEAD)


TEST_DAY = "Test"
# #5428 (2026-11-08): a fitness-test block's note is §3.8's `Test · ‹protocol›` line, then the charter's protocol one
# sentence per line. Its effort is the protocol's own (no effort grammar) and it is linted by its own grammar, never the lift's —
# the 11-01 and 11-07 nightly predrafts logged 6 false L3/L6 problems on the dead-hang and pull-up test blocks.
# The budget is platform-chosen to fit the longest charter protocol (the assisted pull-up: 6 phone lines); a longer
# protocol is a lint problem to shorten in the charter, never a note cut.
TEST_LINE1_RE = re.compile(r"^" + re.escape(TEST_DAY) + r" · \S.*$")
TEST_MAX_LINES = 6
# #6459 (owner ruling 2026-12-13, option (c)): on a TEST-FIRST session (a fitness-battery day, whose exercise 1 is the 6-minute
# walk test) exercise 1 carries the session block, the walk test's protocol, the session block's `Walk: ~` line and the optional
# walk prompt, which stay where they are. Measured on the 2026-12-14 battery pre-draft: exercise 1 at 13 phone lines, its test note at 7.
# The raised budgets are those plus a small margin (one wrapped line on exercise 1, one line on its test note). They apply to
# exercise 1 on a test-first session ONLY; every other day and every other block (the other tests' 6 included) keep theirs.
EX1_TEST_FIRST_MAX_LINES = 15
TEST_FIRST_MAX_LINES = 8


def is_test_note(note: str) -> bool:
    """True when a note's line 1 is a fitness-test block's (§3.8)."""
    return bool(TEST_LINE1_RE.match((note or "").split("\n", 1)[0]))


# R3's small-load safeguard: under this load a lift moves one step at most (two steps on a 15 lb raise is +67 %).
SMALL_LOAD_LB = 40


# R3's one-step band. #5428 re-grade #2 (2026-10-31): the rule said "RPE 7 or less" and "at RPE 8", so RPE 7.5 and 8.5 —
# his PREVIOUS on three lifts that day — fell in neither branch. The one-step branch now runs to the top of the band
# under it: everything up to 8.5 moves, RPE 9 holds.
ONE_STEP_RPE = (7.5, 8.5)
LOAD_RULE_HEAD = "Top reps at RPE 7 or less → "


OTHER_LIFTS_HEAD = "Other lifts: top reps at RPE 7 or less → "
# #5428 re-grade #5 (2026-10-31): "Under 40 lb: +5 lb max" was two steps on a 30-lb dumbbell (§5's step there is 2.5 lb)
# and said nothing when a lift is both a stack and under 40 lb. "One step" is §5's table's step for that implement, and a
# stack's next plate wins at any load. Re-grade #6 (2026-11-08, 2 of 4 voices): "Under 40 lb: one step. Stack: next plate
# at any load. Once per lift." was shorthand. Same meaning in plain words: a dumbbell under 40 lb and any machine (the
# catalog cannot tell a plate machine from a pin stack, §5, so every machine's step is its next plate) move one step,
# and every lift changes load once. One line of at most 80 characters, so the block stays inside its 7 phone lines.
LOAD_RULE_LIMITS = f"Dumbbells under {SMALL_LOAD_LB} lb or a machine: next step only. One load change per lift."


def load_rule_line(step_lb: Optional[float], *, other_lifts: bool = False) -> str:
    """The load rule (owner ruling 2026-10-27 R3): two load steps when the top reps land at RPE <= 7, one step at RPE
    7.5–8.5, one step at most under SMALL_LOAD_LB, once per lift. The step is the charter's
    (`progression.gain_rule.step_lb`), so the line moves with it.

    TWO lines, newline-joined (#5428 re-grade #3: the one-line form was five clauses with a unitless "+5"): the if/then,
    then the limits. Every step carries its unit; no "per hand" (a step adds to the row, and a dumbbell row is already
    per hand); a stack has no fixed step (§5), so its step is the next plate.

    `other_lifts` (re-grade #4, 2026-10-31): a one-set exercise 1 has no later set to step, but the rule must still reach
    the session's multi-set lifts — removing it left the routine with no in-session rule at all. So the block keeps it,
    addressed to them: `Other lifts: top reps …` (`rule_mode`)."""
    lo, hi = fmt_num(ONE_STEP_RPE[0]), fmt_num(ONE_STEP_RPE[1])
    head = OTHER_LIFTS_HEAD if other_lifts else LOAD_RULE_HEAD
    if not step_lb:
        first = f"{head}2 steps on later sets; {lo}–{hi} → 1 step."
        return first + f"\n{LOAD_RULE_LIMITS}"
    one, two = fmt_num(step_lb), fmt_num(2 * step_lb)
    first = f"{head}+{two} lb on later sets; {lo}–{hi} → +{one} lb."
    return first + f"\n{LOAD_RULE_LIMITS}"


def rule_fits(working_sets: int) -> bool:
    """Exercise 1 itself has a later set to step (#5428 re-grade #3)."""
    return int(working_sets or 0) >= 2


def rule_mode(ex1_working_sets: int, others_multi: bool = True) -> Optional[str]:
    """Which load rule the block carries (re-grade #4): `ex1` (exercise 1 has 2+ working sets: the rule as written),
    `others` (exercise 1 has one, another lift has 2+: `Other lifts: …`), or None (no lift in the session can step)."""
    if rule_fits(ex1_working_sets):
        return "ex1"
    return "others" if others_multi else None


def charter_step_lb() -> Optional[float]:
    """The charter's load step (cached charter read; None when the charter does not name one)."""
    from training.training_charter import charter_value

    v = charter_value("progression.gain_rule.step_lb")
    return float(v) if v else None


def fmt_num(v: float) -> str:
    """8.0 -> '8', 8.5 -> '8.5'."""
    return f"{float(v):g}"


def fmt_rpe(rpe: Rpe) -> str:
    """8 -> '8'; (8, 9) or [8, 9] -> '8–9' (en dash, the standard's range mark)."""
    if isinstance(rpe, (tuple, list)):
        lo, hi = rpe[0], rpe[-1]
        return fmt_num(lo) if float(lo) == float(hi) else f"{fmt_num(lo)}–{fmt_num(hi)}"
    return fmt_num(rpe)


def session_line(day: str, big_lift_rpe: Rpe) -> str:
    """Line 1 of exercise 1: `‹Day› · RPE a–b on big lifts`. `day` must be one of SESSION_DAYS."""
    if day not in SESSION_DAYS:
        raise ValueError(f"session day {day!r} is not one of {SESSION_DAYS}")
    return f"{day} · RPE {fmt_rpe(big_lift_rpe)} on big lifts"


def fitness_test_line(protocol: str) -> str:
    """A fitness-test day's line 1: `Test · ‹protocol›`."""
    return f"{TEST_DAY} · {protocol}"


# owner ruling 2026-10-27 R3, with the panel's two safeguards (one step max on a small load; RPE 8 is never a band top)
LOAD_RULE_LINE = load_rule_line(charter_step_lb())


LOAD_RULE_LINES = tuple(LOAD_RULE_LINE.split("\n"))
OTHER_LIFTS_RULE_LINES = tuple(load_rule_line(charter_step_lb(), other_lifts=True).split("\n"))


def rule_lines(mode: Optional[str]) -> list[str]:
    """The load-rule lines a session block carries: none, in every mode (#6460, owner ruling 2026-11-30 decision 9 — the
    in-session step is retired everywhere; double progression, session to session, is the one progression rule)."""
    del mode
    return []


IN_SESSION_STEP_RULING = "owner ruling 2026-11-30 (decision 9, #6460): the in-session load step is retired everywhere"
_IN_SESSION_STEP_RE = re.compile(r"on later sets|: \+\d+(?:\.\d+)? lb per hand")  # a lift's own step, and a carry's set-2 step


def is_in_session_step(line: str) -> bool:
    """A RETIRED in-session load-step line (#6460): the session block's rule (its if/then, addressed to exercise 1 or to the
    other lifts, and its limits line), a lift's own "on later sets" step, or a carry's set-2 step. The one recogniser the
    stripper (`live_safety.no_step`) and the linter read."""
    s = (line or "").strip()
    return bool(_IN_SESSION_STEP_RE.search(s)) or s.startswith((LOAD_RULE_HEAD, OTHER_LIFTS_HEAD)) or s == LOAD_RULE_LIMITS


def session_block(
    day: str, big_lift_rpe: Rpe, cardio_kinds: Optional[list[str]] = None, ex1_working_sets: int = 2, others_multi: bool = True
) -> str:
    """The block that heads exercise 1 (followed by a blank line, then exercise 1's own note): the session line and the
    low-energy line. The load rule's lines are retired (#6460: `rule_lines` is empty in every mode)."""
    head = [session_line(day, big_lift_rpe), low_energy_line(cardio_kinds)]
    return "\n".join(head + rule_lines(rule_mode(ex1_working_sets, others_multi)))


# ── lift notes (standard §3.2–3.4) ──────────────────────────────────────────────────────────────────────────────────
def effort_line(rpe: Rpe, last_set_rpe: Optional[Rpe] = None) -> str:
    """Line 1 of every lift note: `RPE a–b[, last set RPE c–d]`."""
    out = f"RPE {fmt_rpe(rpe)}"
    return f"{out}, last set RPE {fmt_rpe(last_set_rpe)}" if last_set_rpe is not None else out


PICK_LOAD_W_REPS = 8


# #5428 re-grade #2 (2026-10-31): "find the load" over working rows that carry the engine's start load read as "ignore the
# rows". With a load on the rows the feeler checks THAT load; "find" is kept only where the rows carry none (a chat draft).
PICK_LOAD_FIXED_TAIL = "test the load."  # 40 chars with its head: one phone line, as "find the load." was
PICK_LOAD_OPEN_TAIL = "find the load."


# re-grade #4 (2026-10-31): "test the load." gave the test no result — the W line now says what the answer does. RPE 5 is
# the top of the talk table's "full sentences" row: a start load that easy is a step light.
PICK_LOAD_EASY_RPE = 5


def pick_load_line(w_reps: int = PICK_LOAD_W_REPS, *, rows_loaded: bool = True, step_text: Optional[str] = None) -> str:
    """The pick-load form's W line (no history, or stale history). Over loaded rows the feeler W row is AT the start load
    and the line is its result rule: `W set at RPE 5 or less → next plate.` (`step_text`: the lift's one step — a stack's
    next plate, a fixed implement's `+5 lb[ per hand]`); over unloaded rows (a chat draft, a no-load W row of `w_reps`):
    `W set: up to 8 easy reps, find the load.`"""
    if not rows_loaded:
        return f"W set: up to {w_reps} easy reps, {PICK_LOAD_OPEN_TAIL}"
    del step_text  # re-grade #5: "one step" (§5's step for the implement; a stack's next plate), not a typed number
    return f"W at RPE {PICK_LOAD_EASY_RPE} or less → one step, no more."


# the feeler W row carries the start load itself (it IS the test of that load), so the line is the result rule alone —
# one phone line, so a lift with a reason and its family cue stays inside 4. Re-grade #5: "no more" — the feeler's step
# IS the lift's once ("Once per lift"); "next plate" alone left a second step open on a lift last done years ago.
PICK_LOAD_RESULT_RE = re.compile(r"^W at RPE \d+ or less → one step, no more\.$")


def gap_text(days: Union[int, float, str, None]) -> Optional[str]:
    """A layoff in his words: `10 days` (7–13), `5 weeks` (to 26 weeks), `17 months` (to 2 years), `3 years`; None under
    7 days or when the gap is unknown. Weeks past half a year read as months: "first time in 76 weeks" is a sum."""
    if days is None:
        return None
    try:
        d = int(float(days))
    except (TypeError, ValueError):
        return None
    if d < 7:
        return None
    if d < 14:
        return f"{d} days"
    if d < 183:
        return f"{round(d / 7)} weeks"
    if d < 730:
        return f"{round(d / 30.44)} months"
    return f"{d // 365} years"


def sets_today_clause(n: int, why: str) -> str:
    """A critic's changed set count, checked against the working rows: `2 sets today: first incline in 5 weeks.`"""
    why = why.strip().rstrip(".")
    return f"{n} sets today: {why}."


# The reason words. A reason never repeats a number the rows already show.
HEAVIER = "Heavier"
LIGHTER = "Lighter"
VOLUME_DAY = "Volume day"
NOW_AIMING = "Now aiming"
# #5428 re-grade #6 (2026-11-08, 3 of 4 voices): a capped exposure's line was worded three ways (`No jumps: 2 sets today,
# session 2 back.` / `No jumps today: session 2 back after a break.` / `No jumps: first time in 14 months.`), and "No jumps"
# next to a split squat read as a movement instruction. ONE line now: `Same load all sets: ‹gap›.` — the gap when it is
# known (`layoff_gap_words`), else `back after a break`. Never a set count (the rows show it) and never a bare session
# ordinal. `NO_JUMPS` keeps its name (the coach's critic pass finds the line by it) and now holds the new head.
LAYOFF_HEAD = "Same load all sets"
NO_JUMPS = LAYOFF_HEAD
LAYOFF_BREAK_WORDS = "back after a break"
# a first-exposure gate on a lift he has never logged (trap bar, crunch): there is no gap to name and no break to come back
# from, so the ‹gap› slot says so — with no ordinal (the rows and the gate's own count carry that)
LAYOFF_NEW_WORDS = "new lift"
# #5428 (owner ruling 2026-10-30): the same load as a PREVIOUS that ran to RPE 10, prescribed inside the band, says why
SAME_LOAD = "Same load"
SAME_LOAD_LINE = f"{SAME_LOAD}: aim to leave one more rep."
SAME_LOAD_FROM_RPE = 10.0
# #5428 re-grade #2 (2026-10-31): a held load after a PREVIOUS that reached the top of its rep range at RPE <= 8.5 read as
# "never progresses" (the reverse fly at 60 x 15 @ 8.5, the pushdown at 50 x 15 @ 8.5). The gain rule wants the top of the
# range twice in a row, and the load rule moves it in-session at RPE <= 8.5, so the note says what moves it.
HELD_TOP_MAX_RPE = 8.5


def _step_text(lb: Union[int, float], per_hand: bool) -> str:
    return f"+{fmt_num(lb)} lb" + (" per hand" if per_hand else "")


def held_top_line(
    rep_hi: Union[int, float],
    *,
    working_sets: int = 2,
    row_lb: Optional[float] = None,
    stack: bool = False,
    per_hand: bool = False,
    step_lb: Optional[float] = None,
    next_step_lb: Optional[float] = None,
    small_step_lb: Optional[float] = None,
) -> str:
    """A held load whose PREVIOUS reached the top of the range at RPE <= 8.5 (#5428): it says what moves it, session to
    session. A multi-set lift: `Same load: all sets to 15 reps, then up.` (double progression's words). A one-set lift: the
    gain rule's step "next session" (`next_step_lb`). Re-grades #3/#4's in-session form (`Set 1: 15 reps at RPE 7 or less →
    +10 lb on later sets; …`) is retired (#6460, owner ruling 2026-11-30 decision 9); the implement keywords stay in the
    signature for the composer that passes them."""
    hi = fmt_num(rep_hi)
    if int(working_sets or 0) < 2:
        return f"{SAME_LOAD}: {hi} reps again → {_step_text(next_step_lb or step_lb or 5, per_hand)} next session."
    # #6460 (owner ruling 2026-11-30, decision 9): the in-session step is retired everywhere, so a multi-set lift's reason is
    # double progression's own words — the live engine's (`live_load.decide`), accepted by HELD_TOP_RE — whatever the implement
    del row_lb, stack, small_step_lb
    return f"{SAME_LOAD}: all sets to {hi} reps, then up."


SET_1_HEAD = "Set 1: "


# what a held-top reason must read as (lint L4): the in-session step on set 1, or the next-session step on a one-set lift
HELD_TOP_RE = re.compile(
    r"^(?:Set 1: \d+ reps at RPE .* on later sets|Same load: \d+ reps again → .* next session\."
    # #5861 fix round 11: the live load model's held-top reasons (`live_load.decide`) — each names what moves it or why it waits
    # #6017: `N reps today, M then up` — the held-for-reps line with today's rep named (`live_load.next_rep_target`)
    r"|Same load: (?:recovery first|slump week|first session back|[a-z ]+ flag|(?:all sets|top set) to \d+ reps, then up|\d+ reps today, \d+ then up|still under \d+ reps after \d+ step-downs"
    r"|\d+ reps at RPE [\d.]+ or less(?: two sessions running)?, then up)\.$)"  # #6468: the gain rule's second session
)
# #5428 re-grade #3: a one-set exercise 1 carries no load rule (nothing to step today), so its note names the gain rule's
# next-session step instead — the live branch on the lift that most needs one
ONE_SET_HEAD = "One set: "


def one_set_line(rep_hi: Union[int, float], ceiling_rpe: Union[int, float], next_step_lb: float, per_hand: bool) -> str:
    """`One set: 10 reps at RPE 9 or less two sessions running → +5 lb per hand.` (the charter's gain rule: the top of
    the range on two consecutive same-type exposures, at or under the effort ceiling)."""
    return f"{ONE_SET_HEAD}{fmt_num(rep_hi)} reps at RPE {fmt_num(ceiling_rpe)} or less two sessions running → {_step_text(next_step_lb, per_hand)}."


def ordinal(n: int) -> str:
    """2 -> '2nd', 3 -> '3rd', 11 -> '11th'."""
    n = int(n)
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def layoff_gap_words(gap_days: Union[int, float, str, None], exposure: Optional[int] = 1, *, new_lift: bool = False) -> str:
    """The layoff line's ‹gap› (re-grade #6): exposure 1 `first time in 14 months`; a later exposure
    `2nd session back after 5 weeks off`; the gap unknown (or under a week) `back after a break` — never a bare ordinal.
    `new_lift`: a first-exposure gate on a lift never logged, `new lift`."""
    if new_lift:
        return LAYOFF_NEW_WORDS
    gap = gap_text(gap_days)
    if not gap:
        return LAYOFF_BREAK_WORDS
    n = int(exposure or 1)
    return f"first time in {gap}" if n <= 1 else f"{ordinal(n)} session back after {gap} off"


def layoff_line(gap_words: Optional[str]) -> str:
    """A capped exposure's one line (§3.2, §3.8): `Same load all sets: first time in 14 months.` The capped exposure
    holds its load, so the line replaces the load rule for this lift, and no W step line rides with it (lint L4)."""
    words = str(gap_words or "").strip().rstrip(".") or LAYOFF_BREAK_WORDS
    return f"{LAYOFF_HEAD}: {words}."


_GAP = r"\d+ (?:days|weeks|months|years)"
# what a layoff line must read as (lint L4): the gap, a later exposure's ordinal WITH its gap, or the break words
LAYOFF_RE = re.compile(
    rf"^{LAYOFF_HEAD}: (?:first time in {_GAP}|\d+(?:st|nd|rd|th) session back after {_GAP} off|{LAYOFF_BREAK_WORDS}|{LAYOFF_NEW_WORDS})\.$"
)
# a FIRST session back after a long layoff, as its reason line names it (owner ruling 2026-11-10, lint L14): the layoff
# line on exposure 1, or a stale PREVIOUS's `Lighter:` / `Heavier:` reason — both name `first time in ‹gap›` only past
# the layoff ladder's long line (`layoff_tiers.is_long_layoff`; the stale reason past `lift_note.STALE_AFTER_DAYS`)
FIRST_RETURN_RE = re.compile(rf"^(?:{LAYOFF_HEAD}|Lighter|Heavier): first time in {_GAP}\.$")
# the retired capped-exposure wording (re-grade #6): any `No jumps` line on the wire fails lint L1
RETIRED_LAYOFF_RE = re.compile(r"^No jumps\b")


def stale_reason_line(word: str, gap: Optional[str]) -> str:
    """A stale PREVIOUS (§3.3) more than one step from the row: `Lighter: first time in 2 years.` (`gap_text`), never
    `New: replaces …`, which is only for a lift with no PREVIOUS at all."""
    return f"{word}: first time in {gap}." if gap else f"{word}: back after a break."


# #6429: a lift whose PATTERN the live engine ruled familiar (`live_load.familiar_keys`: a pattern logged in the last
# `familiar_days`, or rule 5's first session back) is never a layoff return, however old its own PREVIOUS. The composer
# records it on `inputs_snapshot["lift_notes"][key]` under this key; the linter reads it there (L14 does not apply).
FAMILIAR_PATTERN_KEY = "familiar_pattern"
# on a phone line each (`PHONE_CHARS`) with either delta word, so the lift's fallback line still fits its 4-line budget
_FAMILIAR_KITS = {"dumbbell": "on dumbbells", "barbell": "on a barbell", "cable": "on the cable", "machine": "on a machine"}


def is_familiar_pattern(record: object) -> bool:
    """The ONE predicate the composer writes and the linter reads: this lift's note record says familiar pattern."""
    return isinstance(record, dict) and record.get(FAMILIAR_PATTERN_KEY) is True


def familiar_reason_line(word: str, equipment: Optional[str]) -> str:
    """A stale PREVIOUS more than a step from the row on a familiar-pattern lift (#6429): `Lighter: a move you train, on
    dumbbells.` — why the row is not his old load, without reading as a layoff (no gap words, so `FIRST_RETURN_RE` never
    matches it); `Lighter: a move you train, new variant.` on any other implement."""
    return f"{word}: a move you train, {_FAMILIAR_KITS.get(str(equipment or ''), 'new variant')}."


# #5083/#5075: a rotated accessory's one reason — the exercise it stands in for, by its Hevy title
ROTATION_HEAD = "New: replaces "
# #5771 (owner ruling 2026-11-11): every movement carries a ranked same-stimulus fallback IN its note, so a missing or taken
# item is a swap, not a hole. The LAST line of a lift note, never a reason (it does not take the reason slot) and never the
# cue (lint L8 does not count it as one). Names are Hevy titles, at most FALLBACK_MAX_NAMES, best first.
ADDED_HEAD = "Added: "
"""Owner ruling R1 (2026-11-29, #6365): a fill the weekly plan added is NAMED on its own note — `Added: chest under its weekly
aim.` An information line like the fallback line: never the reason slot, never the family cue."""
ADDED_RE = re.compile(r"^Added: [a-z ]+ under its weekly aim\.$")


def added_line(muscle: str) -> str:
    return f"{ADDED_HEAD}{str(muscle).replace('_', ' ')} under its weekly aim."


FALLBACK_HEAD = "If taken: "
FALLBACK_JOIN = ", then "
FALLBACK_MAX_NAMES = 2
FALLBACK_RE = re.compile(r"^If taken: \S[^\n]*\.$")


def fallback_line(names: list[str] | tuple[str, ...] | None) -> Optional[str]:
    """`If taken: Lateral Raise (Machine), then Lateral Raise (Cable).` — the first FALLBACK_MAX_NAMES titles that read clean
    on the wire (no banned token, no truncation); None when none does."""
    clean = []
    for n in names or []:
        t = " ".join(str(n or "").split()).rstrip(".")
        if not t or TRUNCATION_RE.search(t) or any(re.search(p, t, flags=0 if case else re.I) for p, _label, case in BANNED):
            continue
        if t not in clean:
            clean.append(t)
    if not clean:
        return None
    line = FALLBACK_HEAD + FALLBACK_JOIN.join(clean[:FALLBACK_MAX_NAMES]) + "."
    return line if len(line) <= LINE_MAX_CHARS else (fallback_line(clean[:1]) if len(clean) > 1 else None)


# #5057 on the chat path: a stall-rule load step the author's rows did not take, named as a delta
STEP_DUE_HEAD = "Step due: +"
REASON_RE = re.compile(
    r"^(?:Heavier: |Lighter: |Volume day: |Now aiming \d+–\d+: |Same load all sets: |Set \d over RPE \d+(?:\.5)? → |\d+ sets? today[:.]"
    r"|New: replaces |Step due: \+|Same load(?: to start)?: |One set: |Set 1: \d+ reps at RPE "
    # a critic's applied load / rep change (`session_block.applied_clause`) is a reason too (standard §3.2's list, §3.8)
    r"|(?:Lighter|Heavier|Fewer reps) today[:.])"
)


def back_off_line(pct: int) -> str:
    """A minimum / travel lift's one instruction (§3.8): the session carries no loads, so the rows cannot show that the
    back-off is lighter than the top set. `Top set, then one back-off 10% lighter.`"""
    return f"Top set, then one back-off {int(pct)}% lighter."


def rotation_line(replaced_title: str) -> str:
    """`New: replaces Calf Press.` — never a slot id, a week count or an issue number (those stay in the rationale)."""
    return f"{ROTATION_HEAD}{str(replaced_title).strip().rstrip('.')}."


def reason_line(word: str, why: str) -> str:
    """`Heavier: 15 reps was RPE 7.` — word is HEAVIER / LIGHTER / VOLUME_DAY / NO_JUMPS."""
    why = why.strip().rstrip(".")
    return f"{word}: {why}."


# Hevy's PREVIOUS column vs the prescribed row: more than one implement step away needs a reason.
def delta_word(row_lb: Optional[float], previous_lb: Optional[float], step_lb: Optional[float]) -> Optional[str]:
    """'Heavier' / 'Lighter' when the row is more than one step from PREVIOUS, else None (no reason needed). A load with
    no fixed step (a stack) is never judged."""
    if row_lb is None or previous_lb is None or not step_lb or step_lb <= 0:
        return None
    diff = float(row_lb) - float(previous_lb)
    if diff > step_lb + 1e-6:
        return HEAVIER
    if -diff > step_lb + 1e-6:
        return LIGHTER
    return None


# ── implements and loadable steps (standard §5) ─────────────────────────────────────────────────────────────────────
KINDS = ("barbell", "dumbbell", "machine", "cable", "bodyweight", "carry", "cardio", "mobility", "other")
PER_HAND_KINDS = ("dumbbell", "carry")
DB_BIG_STEP_FROM_LB = 50.0
WARMUP_ROUNDING_LB = 5.0  # W rows round to 5 lb on a bar or a dumbbell (standard §3.4)


def implement_step_lb(kind: str, lb: Optional[float] = None) -> Optional[float]:
    """The loadable step: barbell 5; dumbbell 5 at >= 50 lb per hand, 2.5 below; plate machine 5. Stack and cable
    loads are 'a value he has logged on that machine', which has no fixed step, so None (not checked)."""
    if kind == "barbell":
        return 5.0
    if kind == "dumbbell":
        return 5.0 if (lb or 0) >= DB_BIG_STEP_FROM_LB else 2.5
    if kind == "machine":
        return 5.0
    return None


def on_step(lb: float, step: float) -> bool:
    q = float(lb) / step
    return abs(q - round(q)) < 0.02


# ── carry (standard §3.5) ───────────────────────────────────────────────────────────────────────────────────────────
def carry_line1(rpe: Rpe, start_lb: Optional[float] = None) -> str:
    """`RPE 8–9 · 60 lb per hand to start` when his last carry load is known (#5428 re-grade #3: "pick the load" gave no
    number to start from), else `RPE 8–9 · pick the load per hand`."""
    if start_lb:
        return f"RPE {fmt_rpe(rpe)} · {fmt_num(start_lb)} lb per hand to start"
    return f"RPE {fmt_rpe(rpe)} · pick the load per hand"


CARRY_NEXT_LINE = "Both RPE 7 or less → heavier next time."
"""A carry's one adjust rule (#5861 fix round 12; every writer since #6460): session to session, never in-session — the note's
start load is his last logged carry load, so a heavier pair next time is what the next note starts from."""


def carry_adjust_line(step_lb: Optional[float]) -> str:
    """The carry's one adjust rule: `CARRY_NEXT_LINE`. Re-grade #3's in-session form (`Set 1 at RPE 7 or less: +10 lb per
    hand.`) is retired with every in-session step (#6460, owner ruling 2026-11-30 decision 9); `step_lb` stays in the
    signature for its callers."""
    del step_lb
    return CARRY_NEXT_LINE


CARRY_ADJUST_RE = re.compile(
    r"^(?:Set 1 at RPE \d+(?:\.5)? or less: \+\d+(?:\.5)? lb per hand\."
    # #5861 fix round 12: the live engine's session-to-session form (`live_safety.CARRY_NEXT_LINE`) — no in-session step
    r"|Both RPE \d+(?:\.5)? or less → heavier next time\.)$"
)


CARRY_CUE = "Tall, ribs down, bells off your legs."
CARRY_STEPS_LINE = "Steps go in the yards box."
# #5428 re-grade #2 (2026-10-31): a carry row's distance is his STEP COUNT (owner 2026-10-25, #5373): the number the
# routine writes is the number his yards box shows (Hevy passes it through unconverted — his own logged carries read back
# as whole numbers, 50 / 60 / 60 on 2026-10-25). So a carry row is a whole number of steps and the note names no metres.
CARRY_METRE_RE = re.compile(r"\bmet(?:re|er)s?\b|\b\d+(?:\.\d+)? ?m\b", re.I)

# ── cardio (standard §3.7) ──────────────────────────────────────────────────────────────────────────────────────────
CARDIO_MACHINES = ("Recumbent", "Upright bike", "Treadmill", "Elliptical", "Rower", "Air bike")
SPEED_MACHINES = ("Treadmill",)  # speed is a setting only on the treadmill; elsewhere it is an output
# talk-test words per effort (the words lead; HR is not a lead target until his zones are re-baselined)
TALK_WORDS: dict[str, tuple[float, float]] = {
    "full sentences": (4, 5),
    "short phrases": (6, 7),
    "a few words": (8, 8),
}
CLOCK_PREFIX = "⌚ ride clock: "
# #5428 re-grade (2026-10-30): "ride clock" on a treadmill walk. The clock is the same watch clock, read from 0; the
# treadmill's line names the walk (standard §3.7, the clock rule).
WALK_CLOCK_PREFIX = "⌚ walk clock: "
CLOCK_PREFIXES = (CLOCK_PREFIX, WALK_CLOCK_PREFIX)
AFTER_LINE = "After: end watch cardio, restart Hevy."
# #5428 re-grade #2 (2026-10-31), §3.7 intervals: the talk check lands at the END of a hard rep (not a bare minute that is
# also where the easy minutes start), and the escape is one level.
INTERVAL_ESCAPE_STEP = 1
# OWNER RULING 2026-11-08 (#5428, on re-grade #6, 3 of 4 voices: steady + 1 was the same L12 the tempo rides hold for 30 min
# at RPE 6–7): an interval's hard minutes sit TWO levels over his steady level (L11/L13). Was 1 (platform-chosen, panel).
# Not a charter number: the composer (`cardio_note`) and the linter (L9) both read it here. Epic #5861 (lane L4): the value
# is protocol data now, `cardio_model.PROTOCOLS["structured_intervals"]["levels"]["hard_over_steady"]` (still 2).
INTERVAL_HARD_STEP = int(cardio_model.PROTOCOLS["structured_intervals"]["levels"]["hard_over_steady"])


def interval_escape_line(up_level: int, down_level: int) -> str:
    """`As rep 1 ends: full sentences → reps at L14; can't talk → reps at L12.` — the talk check as rep 1 ends, in the
    talk table's words: full sentences (too easy) the remaining reps one level up; "a few words" is the target (line 1);
    can't talk (too hard) the remaining reps one level down — still over his steady level, so the intervals stay
    intervals (re-grade #4: `none → L11` dropped the reps to the recovery level). Re-grade #6 (2026-11-08): the old
    `can't talk → 1 min at L12` could not be parsed mid-rep (L12 was the rep level already); each branch now names the
    level the reps move to. Two phone lines."""
    return f"As rep 1 ends: full sentences → reps at L{int(up_level)}; can't talk → reps at L{int(down_level)}."


INTERVAL_ESCAPE_RE = re.compile(r"^As rep 1 ends: full sentences → reps at L(?P<up>\d+); can't talk → reps at L(?P<down>\d+)\.$")
# the easy minutes' talk words on the interval clock (warm-up, recoveries, cool-down: his steady level)
INTERVAL_EASY_TALK = "full sentences"


def clock_prefix_for(machine: str) -> str:
    """The ⌚ line's head for a cardio machine: `walk clock` on the treadmill, `ride clock` on every other machine."""
    return WALK_CLOCK_PREFIX if machine in SPEED_MACHINES else CLOCK_PREFIX


def is_clock_line(line: str) -> bool:
    return line.startswith(CLOCK_PREFIXES)


def _band_of(rpe: Rpe) -> tuple[float, float]:
    if isinstance(rpe, (tuple, list)):
        return float(rpe[0]), float(rpe[-1])
    return float(rpe), float(rpe)


def talk_words_for(rpe: Rpe) -> str:
    """The fixed talk-test words for an RPE or a band (standard §3.7's table): the row the band sits inside; a band that
    straddles two rows takes the row it overlaps most (ties: the easier row). Was "the top of a range decides", which
    labelled an RPE 5–7 band "short phrases" though RPE 5 is full sentences (the 2026-10-30 re-grade)."""
    lo, hi = _band_of(rpe)
    best, best_overlap = None, -1.0
    for words, (a, b) in TALK_WORDS.items():
        overlap = min(hi, b) - max(lo, a) + 1  # whole RPE points shared with the row
        if overlap > best_overlap:
            best, best_overlap = words, overlap
    if best_overlap <= 0:  # outside the table: under 4 is full sentences, over 8 a few words
        return "full sentences" if hi < 4 else "a few words"
    return str(best)


def _talk_row(words: str) -> tuple[float, float]:
    """The words' row of the table, open at the ends: full sentences is RPE 5 or less, a few words RPE 8 or more."""
    a, b = TALK_WORDS[words]
    words_order = list(TALK_WORDS)
    return (0.0 if words == words_order[0] else float(a)), (10.0 if words == words_order[-1] else float(b))


def talk_band(rpe: Rpe, words: str) -> tuple[float, float]:
    """The band line 1 prints beside `words`: the menu's band clipped to the words' row of the table, so the talk test
    and the RPE always agree (hills 5–7 with "short phrases on the climbs" -> 6–7; the incline walk 4–6 with "full
    sentences" -> 4–5, the standard's own treadmill example). A band wholly outside the row keeps the row."""
    lo, hi = _band_of(rpe)
    a, b = _talk_row(words)
    clipped = (max(lo, a), min(hi, b))
    return clipped if clipped[0] <= clipped[1] else (float(TALK_WORDS[words][0]), float(TALK_WORDS[words][1]))


def talk_agrees(rpe: Rpe, words: str) -> bool:
    """True when the RPE (or band) sits inside the talk words' row (lint L3 on cardio line 1)."""
    if words not in TALK_WORDS:
        return False
    lo, hi = _band_of(rpe)
    a, b = _talk_row(words)
    return a <= lo and hi <= b


def cardio_line1(machine: str, levels: str, rpe: Rpe, talk: Optional[str] = None, *, hard: bool = False) -> str:
    """`Recumbent · L11 · RPE 4–5 (full sentences)`; `hard=True` for an interval day's `hard RPE 8`.
    No minutes (the row shows them) and no speed on a bike, elliptical or rower (an output)."""
    if machine not in CARDIO_MACHINES:
        raise ValueError(f"cardio machine {machine!r} is not one of {CARDIO_MACHINES}")
    words = talk or talk_words_for(rpe)
    if words not in TALK_WORDS:
        raise ValueError(f"talk words {words!r} are not one of {tuple(TALK_WORDS)}")
    return f"{machine} · {levels} · {'hard ' if hard else ''}RPE {fmt_rpe(rpe)} ({words})"


def clock_line(rule: str, machine: str = "") -> str:
    """`⌚ ride clock: ‹rule›` (`⌚ walk clock:` on the treadmill) — whole minutes off the watch clock, `min` on every time."""
    return clock_prefix_for(machine) + rule


# ── cues (standard §4): the first exercise of each family per session ───────────────────────────────────────────────
FAMILY_CUES: dict[str, str] = {
    "press": "Breathe out on the press.",
    "squat": "Brace each rep, breathe between reps.",
    "hinge": "Brace; breathe out on the way up.",
    "leg_press": "As deep as your hips stay on the pad.",
    "calf_press": "Full stretch at the bottom; knees soft.",
    "pull": "Breathe out on the pull.",
    "lying_extension": "Elbows still.",
    "crunch": "Breathe out on the crunch.",
    "carry": CARRY_CUE,
}
# owner ruling 2026-10-27 ~04:50Z: warm-up text is ONE prep-movement cue per compound family, from the #5049 table
# (`warmup_sets.WARMUP_MOVEMENT_CUES`), optional. Keyed by the catalog's anchor family.
PREP_CUES: dict[str, str] = {
    "bench": "Band pull-aparts first.",
    "hinge": "Hip hinges first.",
    "squat": "Ankles + hips first.",
}
# the catalog anchor family -> the cue family above
ANCHOR_TO_CUE_FAMILY: dict[str, str] = {
    "bench": "press",
    "overhead_press": "press",
    "squat": "squat",
    "hinge": "hinge",
    "row": "pull",
    "vertical_pull": "pull",
}

# ── vocabulary (standard §5): banned on the wire (linter L1) ─────────────────────────────────────────────────────────
# (pattern, label, case-sensitive). Case-sensitive entries are the ones whose lower-case form is ordinary English.
BANNED: tuple[tuple[str, str, bool], ...] = (
    (r"#\d{3,}", "issue number", False),
    (r"\bv\d+\.\d+", "version id", False),
    (r"§", "section sign", False),
    (r"critic", "critics", False),
    (r"red team", "red team", False),
    (r"\bcharter\b", "charter", False),
    (r"tripwire", "tripwire", False),
    (r"\bengine\b", "engine", False),
    (r"\bplatform\b", "platform", False),
    (r"\bfloor \d|\bfloor:|IS the floor|load floor|rep floor", "floor jargon", False),
    (r"\bramp\b|ramp sets", "ramp jargon", False),
    # the prep cue's band pull-aparts is a movement (owner ruling 2026-10-27, R8), not the load model's band
    (r"e1RM|\banchor\b|\bband\b(?! pull-aparts)", "load-model jargon", False),
    (r"inputs_current_through|_\w+_|\w+_\w+\(", "code identifier", False),
    (r"standing-constraint|subtract-only|never up|is a bug", "rule jargon", False),
    (r"\bRIR\b|in the tank|\bleave \d", "non-RPE effort", False),
    (r"\bkg\b|\d+(?:\.\d+)?kg", "kg", False),
    (r"🟢|🟡|🔴|✅|⚠️|🛑|⛔", "tier emoji", False),
    (r"\bWhoop\b", "Whoop tiers", False),
    (r"\bhis\b|\bhe\b|\bhim\b", "third person", True),
    (r"APPROVE|FLAG\b|CHANGE:|applied:", "verdict text", True),
    (r"protein|lb/wk|calorie|badge|weigh", "bookkeeping", False),
    (r"Nosaka|Chen \d{4}|et al", "citation", False),
    (r"carried it|you carried", "'carried' on a non-carry", False),
    (r"as written", "empty phrase", False),
    (r"@ RPE|@\s*\d+(?:\.5)?(?:–\d+)? *\(", "@ used for effort or a date (loads only)", False),
    (r"Optional if", "per-exercise branch", False),
    (r"model paused|platform-chosen", "engine status", False),
    # #5428 re-grade #6 (2026-11-08): the capped exposure's line is `Same load all sets: ‹gap›.`; "No jumps" read as a movement
    # instruction beside a split squat and was worded three ways
    (r"(?m)^No jumps\b", "retired layoff wording ('No jumps'; the line is 'Same load all sets: ‹gap›.')", True),
    (
        r"\bmetoprolol\b|\bAF\b|afib|atrial|\bECG\b|\bSinus\b|cardiolog|beta-blocker|\bretake\b",
        "medical or gate text (owner ruling 2026-10-27: none on the wire)",
        False,
    ),
)
TRUNCATION_RE = re.compile(r"…|\.\.\.")

# ── line grammars (linter L2/L3) ────────────────────────────────────────────────────────────────────────────────────
LOAD = r"\d+(?:\.5)?"
RPE_RANGE = r"\d+(?:\.5)?(?:–\d+(?:\.5)?)?"
EFFORT_RE = re.compile(rf"^RPE (?P<rpe>{RPE_RANGE})(?:, last set RPE \d+(?:\.5)?–\d+(?:\.5)?)?$")
CARRY_LINE1_RE = re.compile(rf"^RPE (?P<rpe>{RPE_RANGE}) · (?:pick the load per hand|(?P<start>{LOAD}) lb per hand to start)$")
_TALK = "|".join(re.escape(w) for w in TALK_WORDS)
CARDIO_LINE1_RE = re.compile(
    rf"^(?P<machine>{'|'.join(re.escape(m) for m in CARDIO_MACHINES)}) · (?P<levels>[^·]+) · "
    rf"(?P<hard>hard )?RPE (?P<rpe>\d+(?:–\d+)?) \((?P<talk>{_TALK})\)$"
)
SESSION_LINE_RE = re.compile(
    rf"^(?:(?P<day>{'|'.join(re.escape(d) for d in SESSION_DAYS)}) · RPE (?P<rpe>{RPE_RANGE}) on big lifts"
    rf"|{TEST_DAY} · [^\n]{{3,50}})$"
)
RESTATED_ROWS_RE = re.compile(rf"^\d+ × \d|^Top \d+–\d+ @|^Last:|@ {LOAD} lb")
CARDIO_MINUTES_ON_LINE1_RE = re.compile(r"\b\d+ min · ")
# a set count the text states ("2 sets today: …" is the only one the standard writes; "3 sets of 8–12" is the old drift)
SET_COUNT_RE = re.compile(r"\b(\d+) (?:working )?sets? (?:today|of)\b")  # #5428: `1 set today` is a count too
W_TEXT_RE = re.compile(r"W set: (?:up to )?(\d+)(?:–(\d+))?[ ,]")
# a load the text names: not a delta after Up/Down, not a fragment of a bigger number
NAMED_LOAD_RE = re.compile(rf"(?<!Up )(?<!Down )(?<![\d.]){LOAD} lb( per hand)?")
HR_RE = re.compile(r"bpm|heart rate|\bHR\b")
