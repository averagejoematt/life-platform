"""cardio_progression.py — the cardio arm of the ADR-068 history cue (#3700).

WHY THIS EXISTS

ADR-068 pulls a factual "Last: …" cue into every generated Hevy routine, so the next
session opens with what the last one actually did. It works — for barbells.
`exercise_history.render_history_cue` reads a top-set weight and a reps list, and a
cardio set carries NEITHER:

    weight = _round_weight(facts.get("last_top_weight_kg", 0))
    reps = facts.get("last_reps_list") or []
    if not weight or not reps:
        return ""          # <- every cardio block lands here

The defect is one branch wider than that, and the outer half is the one that actually
hides the data: `load_recent_history` drops any set whose `reps` is not > 0 before the
renderer ever sees it, so a cycling block is not merely unrendered — it is absent from
the index. Notes and numbers go in and nothing comes back out.

Owner, on #3700: *"If I do cardio in the gym I will detail what I did on that equipment —
and then as I save the performed workout, I want you to pull those comments automatically
so next time you have baselines and know how to increase difficulty or mix it up."* The
outcome is the next prescription; the fields are only the means.

THE FOUR INPUTS, AND WHICH ONES PORT

The issue's own `## Set` enumerates the progression inputs by whether they survive a
change of equipment. This module's posture follows it exactly:

  * `distance_m`, `duration_sec` — portable, captured, and the basis of the trend
    (speed-at-level). Neither touches the note extractor.
  * level — NOT portable (one machine's dial) and prose-only on the wire. This module
    parses it DETERMINISTICALLY from the raw note (`LEVEL_RE`, the same pattern
    `training_notes` uses, held to it by a derivation test) so a level decision never
    depends on the LLM extractor tail. The raw note stays sovereign and is quoted
    verbatim into the cue.
  * HR at level — portable, and NOT joined to the set on the wire. `join_whoop_hr`
    below is that join, and it refuses far more often than it fires (see below).

WHAT THE LIVE DATA ACTUALLY SUPPORTS (verified against DynamoDB 2026-09-19)

Nineteen cycling blocks are on the record; TEN of them carry a note with a single
parseable level, and exactly TWO of those ten can be joined to a ride-scoped Whoop average
HR. That is not a bug in the join — a Hevy exercise block carries no timestamps of its
own, and Whoop's workout records are usually session-scoped ("Cross Training", 18:12–19:18,
spanning two hours of barbell work plus the bike — sport id 45, the vendor's own
``weightlifting``; "Cross Training" is the pre-#4629 table label, kept on stored history until
the owner's relabel). A session-scoped average HR is not
HR-at-level, so this module declines to substitute one: `join_whoop_hr` returns a NAMED
absence rather than the nearest available number.

The consequence travels into the verdict: HR coverage at the busiest level (10) is n=0, so
the rule runs on speed alone, and `level_verdict` says so in its own output, because speed
alone confounds fitness with effort (the issue's own caution, ADR-104/105).

THE RULE, AND WHY N IS DERIVED RATHER THAN PICKED (ADR-105)

Hold the level. Raise it only when the most recent block of `k` sessions at that level is
faster than the prior block by at least one **within-level standard deviation of his own
speed** — his measured noise, not a chosen percentage. `k` is not picked either: it is the
smallest block size whose mean is precise to half that effect (`sd/sqrt(k) <= effect/2`),
which at `effect = 1 sd` gives `k = 4` and therefore `n_required = 8` sessions at the
level. Below that the verdict is `insufficient_n` and `claims_improvement` is False — no
surface may render "your cardio is improving" off a handful of rides.

WHAT THIS MODULE NEVER DOES

No LLM. No invented number. No interpolated HR. No suggestion below `n_required`. Every
absence is returned as a named status, never as a zero or a silent omission.
"""

from __future__ import annotations

import math
import re
import statistics
from datetime import date
from typing import Any

# THE canonical ISO parser (#1964) — never a private fork. Hevy and Whoop both emit
# `Z`-suffixed UTC, and this states the tz-less semantic so a laptop run and the Lambda
# cannot disagree about what an unsuffixed stamp means.
from common.pacific_time import parse_day_key, parse_iso_utc

CARDIO_PROGRESSION_VERSION = "cardio-progression@1.0.0"

METERS_PER_MILE = 1609.344

# The level pattern. Held byte-identical to `training_notes._LEVEL_SPAN_RE` by
# tests/test_cardio_progression_3700.py::test_level_regex_is_derived_from_the_notes_taxonomy —
# two copies of a parser that disagree is how "level 9" becomes two different facts.
# Deliberately a COPY rather than an import of a private name: this module must keep
# working if the extractor module is unavailable, because the whole point of the
# structured level is that it does not depend on the extractor.
LEVEL_RE = re.compile(r"\b(?:level|lvl|l)\s*(\d{1,3})(?:\s*(?:-|–|/|to)\s*(\d{1,3}))?\b", re.IGNORECASE)

# ── the rule's constants, each one derived and each one stated ────────────────────────
# The smallest speed shift that is distinguishable from his own within-level noise is one
# within-level SD. It is a MULTIPLIER on a measured quantity, not a hand-picked mph.
EFFECT_IN_SD = 1.0
# k = ceil(4 * (sd/effect)^2): the block size whose mean is precise to half the effect.
# At EFFECT_IN_SD = 1.0 this is 4, and the rule needs two such blocks.
BLOCK_K = math.ceil(4.0 * (1.0 / EFFECT_IN_SD) ** 2)
N_REQUIRED_AT_LEVEL = 2 * BLOCK_K

# Whoop workout duration must land within this fraction of the Hevy block duration for the
# join to fire. 10% is wide enough for the start/stop slop of thumbing a watch and narrow
# enough that a 2-hour session record can never match a 30-minute ride (the live failure
# mode: 3,959 s of "Cross Training" against an 1,800 s bike block).
HR_DURATION_TOLERANCE = 0.10
# Slack on the Hevy session window, since the watch is started before the phone app.
HR_WINDOW_SLACK_SEC = 600

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _num(v: Any) -> float | None:
    """float(v) or None. Never 0.0 for an absent value — absence is not zero (ADR-104)."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f


def _short_date(iso: str) -> str:
    try:
        y, m, d = str(iso)[:10].split("-")
        return f"{int(d)} {_MONTHS[int(m) - 1]}"
    except (ValueError, IndexError):
        return ""


# ── the structured level ──────────────────────────────────────────────────────────────


def _is_decimal_head(text: str, end: int) -> bool:
    """True when the integer just consumed is followed by `.<digit>` — i.e. it was the
    head of a decimal ("5" of "5.6"), not a level bound."""
    if end < 0 or end + 1 >= len(text):
        return False
    return text[end] == "." and text[end + 1].isdigit()


def structured_level(notes: str | None) -> dict[str, Any]:
    """The level as a STRUCTURED field, parsed deterministically from the raw note.

    Always returns a dict carrying `status`, so "no level" is legible as WHICH absence it
    is and never as a default number:

      ``ok``                  exactly one level reference, a single value -> `level` set
      ``level_range``         one reference but a span ("L9-10") — not a session level
      ``multi_level_session`` two or more distinct references ("level 9 for 20 and then
                              level 6 for 10"): a single number would misreport the ride, so
                              `level` stays None and (#6391) the ride's STRUCTURE comes back as
                              `shape` (`level_shape`: ramp / intervals / steady_with_surges /
                              blocks, min, max, dominant level, peaks, step) plus `min_level`,
                              `max_level`, `dominant_level` at the top level
      ``shaped_session``      #5374 — a ride stated on the watch clock ("8/12 for 2 mins for
                              20 mins / … / 8 level up every 2 mins from 40 to 60 to level 18",
                              `training.wrist_clock.parse_note`): `level` stays None and the
                              levels he actually rode come back as `levels`, `level_minutes`,
                              `base_level`, `top_level` and the structured `shape`
      ``no_level_in_note``    nothing matched
      ``no_note``             the exercise carried no note at all

    The `multi_level_session` refusal is not hypothetical — 2026-06-22 and 2026-06-25 are
    both live examples, and both would have been silently mislabelled "level 9".

    Neither is `shaped_session`: his 10-25 ride (the note above) carries ONE "level N" reference —
    "to level 18", the END of a ramp — so the single-level reader returned `ok`, level 18, for a
    ride that spent 20 of its 60 minutes at level 8 (#5374). The clock grammar is read first.

    Nor is a ramp in prose (#6391): "Up every minute to level 20 from 10 and then down" (11-20) carries one "level N"
    token — the PEAK — and read as `ok`, level 20, until a bare level bound to a level word ("from 10") counted too.
    """
    text = (notes or "").strip()
    if not text:
        return {"level": None, "status": "no_note", "raw": "", "source": "note_regex_deterministic"}
    shaped = _clock_shape(text)
    if shaped is not None:
        return {
            "level": None,
            "status": "shaped_session",
            "raw": text,
            "source": "wrist_clock_grammar",
            "levels": shaped["levels"],
            "level_minutes": shaped["level_minutes"],
            "base_level": shaped["base_level"],
            "top_level": shaped["top_level"],
            "mean_level": shaped["mean_level"],
            "shape": {k: shaped.get(k) for k in ("family", "total_min", "change_points", "clauses", "unparsed")},
        }
    spans: list[tuple[int, int]] = []
    for m in LEVEL_RE.finditer(text):
        low = int(m.group(1))
        high = int(m.group(2)) if m.group(2) else low
        # THE RANGE PLAUSIBILITY CHECK, and it is not academic. The live 2026-09-07 note
        # this issue was filed against reads "Level 9 - 5.6 miles": the shared pattern
        # happily matches "9 - 5" as a span and the ride loses its level entirely. A span
        # is only a span when it ASCENDS and its upper bound is not the integer part of a
        # decimal. `training_notes` needs no such check — a calibration anchor reads the
        # span, while this module has to emit a single structured NUMBER.
        if high != low and (high < low or _is_decimal_head(text, m.end(2) if m.group(2) else -1)):
            high = low
        spans.append((low, high))
    out: dict[str, Any] = {"level": None, "raw": text, "source": "note_regex_deterministic", "references": spans}
    if not spans:
        out["status"] = "no_level_in_note"
        return out
    # #6391: a bare level bound to a level word ("from 10", "some 15") is a level too — without it the 11-20 ramp
    # "Up every minute to level 20 from 10 and then down" carried ONE reference, its peak, and read as level 20
    spans = spans + [(n, n) for n in _bare_levels(text)]
    distinct = {s for s in spans}
    if len(distinct) > 1:
        out["status"] = "multi_level_session"
        out["references"] = spans
        shape = level_shape(text)
        if shape is not None:
            out["shape"] = shape
            out["min_level"], out["max_level"], out["dominant_level"] = shape["min_level"], shape["max_level"], shape["dominant_level"]
        return out
    low, high = spans[0]
    if low != high:
        out["status"] = "level_range"
        out["level_low"], out["level_high"] = low, high
        return out
    out["level"] = low
    out["status"] = "ok"
    return out


def _clock_shape(text: str) -> dict[str, Any] | None:
    """The note's clock shape when it is a multi-level ride on the clock (an alternation, ramp or sprint with at least
    one level read), else None. `training.wrist_clock` is pure and has no extractor dependency, so a level decision
    still never depends on the LLM layer."""
    from training import wrist_clock

    shape = wrist_clock.parse_note(text)
    if shape["status"] != "shaped" or not shape.get("levels"):
        return None
    return shape


# ── #6391: the multi-level shape (ramp, intervals, steady with surges, timed blocks) ──────────
# His multi-level notes are prose, not the wrist-clock grammar, and before #6391 they all came back as level None with no
# structure. `level_shape` reads them deterministically into {form, min, max, dominant level, peaks, step, pattern}.
LEVEL_SHAPE_GRAMMAR = "cardio-level-shape@1.0.0"
_LEVEL_CEILING = 30  # no bike/elliptical dial he rides goes past this; a larger bare number is a minute or a distance
# A bare number is a level only when a level word binds it ("some 15", "from 10") AND a terminator follows it — so
# "with 3 sprints" and "and 5 mins cooldown" stay counts, and "5.6" (a decimal) never reads as 5.
_BARE_LEVEL_RE = re.compile(
    r"\b(some|and|with|from|to)\s+(\d{1,2})\b(?!\.\d)(?=\s*(?:$|[,;:/)]|\.(?!\d)|(?:and|then|with|for|to|from)\b))", re.IGNORECASE
)
# "from N"/"to N" is a level only when the OTHER end of the span is a level ("to level 20 from 10")
_ENDPOINT_LEVEL_RE = re.compile(r"\b(?:from|to)\s+(?:level|lvl|l)\s*\d", re.IGNORECASE)
_RAMP_RE = re.compile(r"\b(?:up|down|climb(?:ed|ing)?)\b[^.;]*?\bevery\b|\bramp(?:ed|ing|s)?\b", re.IGNORECASE)
_EVERY_MIN_RE = re.compile(r"\bevery\s+(?:(\d{1,2})\s*)?(?:min|mins|minute|minutes)\b", re.IGNORECASE)
_STEP_LEVELS_RE = re.compile(r"\b(?:up|down)\s+(\d)\s+levels?\b|\+\s*(\d)\s*levels?\b", re.IGNORECASE)
_REPEAT_RE = re.compile(r"\brepeat(?:ed|s)?\b|\b\d{1,2}\s*(?:x|times|rounds)\b|\bx\s*\d{1,2}\b|\balternat", re.IGNORECASE)
_REPEAT_N_RE = re.compile(r"\brepeat(?:ed)?\s+(\d{1,2})\b|\b(\d{1,2})\s*(?:x|times|rounds)\b|\bx\s*(\d{1,2})\b", re.IGNORECASE)
_MOSTLY_RE = re.compile(r"\b(?:mostly|mainly|majority)\b[^,;]*?\b(?:level|lvl|l)\s*(\d{1,3})\b", re.IGNORECASE)
_LEVEL_FOR_RE = re.compile(
    r"\b(?:level|lvl|l)\s*(\d{1,3})\s+for\s+(\d{1,3})\b(?:\s*(?:min|mins|minute|minutes)\b|(?!\s*(?:sec|secs|seconds|reps?|mi\b|miles?)))",
    re.IGNORECASE,
)
_MIN_OF_LEVEL_RE = re.compile(r"\b(\d{1,3})\s*(?:min|mins|minute|minutes)\s+(?:of|at)\s+(?:level|lvl|l)\s*(\d{1,3})\b", re.IGNORECASE)


def _bare_level_refs(text: str) -> list[tuple[int, int]]:
    """(position, level) for each bare level number a level word binds. [] when the note names no level at all."""
    if not LEVEL_RE.search(text):
        return []
    spans_endpoint = bool(_ENDPOINT_LEVEL_RE.search(text))
    out = []
    for m in _BARE_LEVEL_RE.finditer(text):
        n = int(m.group(2))
        if m.group(1).lower() in ("from", "to") and not spans_endpoint:
            continue
        if 1 <= n <= _LEVEL_CEILING:
            out.append((m.start(2), n))
    return out


def _bare_levels(text: str) -> list[int]:
    return [n for _, n in _bare_level_refs(text)]


def _level_refs(text: str) -> list[int]:
    """Every level the note names, in note order (a "level N" token or a bound bare number)."""
    refs = [(m.start(1), int(m.group(1))) for m in LEVEL_RE.finditer(text)]
    refs += [(m.start(2), int(m.group(2))) for m in LEVEL_RE.finditer(text) if m.group(2) and not _is_decimal_head(text, m.end(2))]
    refs += _bare_level_refs(text)
    return [n for _, n in sorted(refs)]


def _level_minutes(text: str) -> dict[str, int]:
    """Minutes he stated at a level ("level 10 for 5 mins", "5 mins of level 20"); only what he timed."""
    out: dict[str, int] = {}
    for m in _LEVEL_FOR_RE.finditer(text):
        out[str(int(m.group(1)))] = out.get(str(int(m.group(1))), 0) + int(m.group(2))
    for m in _MIN_OF_LEVEL_RE.finditer(text):
        out[str(int(m.group(2)))] = out.get(str(int(m.group(2))), 0) + int(m.group(1))
    return out


def _ramp_fields(text: str) -> dict[str, Any]:
    low = text.lower()
    up, down = re.search(r"\bup\b", low), re.search(r"\bdown\b", low)
    if up and down:
        pattern = "up_then_down" if up.start() < down.start() else "down_then_up"
    else:
        pattern = "down" if down else "up"
    every = _EVERY_MIN_RE.search(text)
    step_n = _STEP_LEVELS_RE.search(text)
    step = None
    if every:
        step = {"levels": int(next(g for g in step_n.groups() if g)) if step_n else 1, "every_min": int(every.group(1) or 1)}
    return {"pattern": pattern, "step": step}


def level_shape(notes: str | None) -> dict[str, Any] | None:
    """The structured shape of a multi-level ride note, or None when it names fewer than two distinct levels.

    `form` — ``ramp`` ("up every minute to level 20 from 10 and then down"), ``intervals`` (a level sequence he repeats),
    ``steady_with_surges`` ("mostly level 12 with some 15"), ``blocks`` (timed levels, one after another) or ``mixed``
    (levels named, no shape stated). `dominant_level` is the level that carried the ride — the "mostly" level, or the
    one with strictly the most stated minutes — and is None for a ramp or an interval ride, where no level dominates:
    a ramp's peak or an interval's work level is never "the" level (#6391). `level_minutes` holds only minutes he stated.
    """
    text = (notes or "").strip()
    levels: list[int] = []
    for n in _level_refs(text):
        if n not in levels:
            levels.append(n)
    if len(levels) < 2:
        return None
    minutes = _level_minutes(text)
    out: dict[str, Any] = {
        "grammar": LEVEL_SHAPE_GRAMMAR,
        "form": "mixed",
        "levels": levels,
        "min_level": min(levels),
        "max_level": max(levels),
        "dominant_level": None,
        "dominant_basis": "no level dominates",
        "peaks": [],
        "step": None,
        "pattern": None,
        "repeats": None,
        "level_minutes": minutes,
    }
    mostly = _MOSTLY_RE.search(text)
    if _RAMP_RE.search(text):
        out.update(form="ramp", levels=sorted(levels), **_ramp_fields(text))
    elif _REPEAT_RE.search(text):
        rep = _REPEAT_N_RE.search(text)
        repeats = int(next(g for g in rep.groups() if g)) if rep else None
        out.update(form="intervals", repeats=repeats, pattern="/".join(str(n) for n in levels))
        out["level_minutes"] = {k: v * (repeats or 1) for k, v in minutes.items()}
    elif mostly:
        out.update(form="steady_with_surges", dominant_level=int(mostly.group(1)), dominant_basis="his 'mostly' level")
    elif len(minutes) >= 2:
        top = max(minutes.values())
        leaders = [k for k, v in minutes.items() if v == top]
        out["form"] = "blocks"
        if len(leaders) == 1:
            out.update(dominant_level=int(leaders[0]), dominant_basis="the level with the most stated minutes")
    floor = out["dominant_level"] if out["dominant_level"] is not None else out["min_level"]
    out["peaks"] = sorted(n for n in levels if n > floor)
    return out


def speed_mph(distance_m: Any, duration_sec: Any) -> float | None:
    """Speed in mph, or None when either input is absent or non-positive.

    None rather than 0.0 on purpose: a ride whose machine shut off mid-session (live,
    2026-09-10) has an unknown distance, and a 0.0 mph entry in a speed series is a
    measurement claim nobody made.
    """
    d, t = _num(distance_m), _num(duration_sec)
    if not d or not t or d <= 0 or t <= 0:
        return None
    return round((d / METERS_PER_MILE) / (t / 3600.0), 2)


def _fmt_duration(duration_sec: Any) -> str:
    t = _num(duration_sec)
    if not t or t <= 0:
        return ""
    total = int(round(t))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# ── the Whoop join ────────────────────────────────────────────────────────────────────
# #6477: a WHOOP sport name -> the block modality it measured (`training.cardio_hr.cardio_modality`'s words). A sport
# not listed (weightlifting, stretching, a whole gym session) names no machine and decides nothing.
SPORT_MODALITY = {"cycling": "cycling", "spin": "cycling", "spinning": "cycling", "walking": "walking", "hiking": "walking"}
DEDICATED_SPAN_MAX = 1.25  # a workout this much longer than the block is a whole-session record, never ride-scoped
WINDOW_COVERAGE_MIN = 0.5  # #4068's same-minutes convention (`training.cardio_hr.HR_COVERAGE_MIN`)


def sport_modality(sport_name: Any) -> str | None:
    return SPORT_MODALITY.get(str(sport_name or "").strip().lower())


def _dedup(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each WHOOP workout once: one that crosses midnight sits in two date partitions (`workout_id`)."""
    seen: set[str] = set()
    out = []
    for w in rows or []:
        wid = str(w.get("workout_id") or "") or f"{w.get('start_time')}|{w.get('end_time')}"
        if wid not in seen:
            seen.add(wid)
            out.append(w)
    return out


def _window(block_window: tuple[Any, Any] | None) -> tuple[float, float] | None:
    if not block_window:
        return None
    b0, b1 = parse_iso_utc(block_window[0]), parse_iso_utc(block_window[1])
    return (b0.timestamp(), b1.timestamp()) if b0 and b1 and b1 > b0 else None


def _covers(win: tuple[float, float] | None, ws: float, we: float, block: float) -> bool:
    """True when a ride-scoped workout covers at least `WINDOW_COVERAGE_MIN` of the block's placed minutes."""
    if win is None or (we - ws) > DEDICATED_SPAN_MAX * block:
        return False
    return max(0.0, min(we, win[1]) - max(ws, win[0])) >= WINDOW_COVERAGE_MIN * block


def whoop_candidates(whoop_index: dict[str, list[dict[str, Any]]] | None, day: Any) -> list[dict[str, Any]]:
    """#6477: the WHOOP workouts that can overlap a Hevy session on Pacific `day` — that date's partition AND the next
    (a WHOOP workout is filed under its UTC date; an evening session is the next UTC day), each workout once."""
    from common.pacific_time import shift_day_key

    d = str(day or "")[:10]
    if not parse_day_key(d):
        return []
    return _dedup(list((whoop_index or {}).get(d) or []) + list((whoop_index or {}).get(shift_day_key(d, 1)) or []))


def join_whoop_hr(
    session_start: Any,
    session_end: Any,
    block_seconds: Any,
    whoop_workouts: list[dict[str, Any]] | None,
    tolerance: float = HR_DURATION_TOLERANCE,
    sibling_block_seconds: list[Any] | None = None,
    block_window: tuple[Any, Any] | None = None,
    modality: str | None = None,
) -> dict[str, Any]:
    """Average HR for THIS cardio block, or a named refusal. Never a substitute number.

    A Hevy exercise block carries no timestamps, so the only honest join is by duration
    inside the session window: a Whoop workout that (a) starts and ends within the Hevy
    session (plus `HR_WINDOW_SLACK_SEC`), (b) lasts within `tolerance` of the block, and
    (c) actually carries an average HR. Exactly one candidate must survive — two is
    ambiguity, and picking the closer one would be a guess wearing a number's clothes.

    AMBIGUITY RUNS BOTH WAYS, and the second direction is the one that bites. On the live
    2026-09-12 session a 1,739 s Whoop "Hiking" workout (sport id 63 — the vendor's own name is
    ``walking``; "Hiking" was the pre-#4629 hand-written table label) matched the 1,800 s CYCLING block
    — and equally matched the 1,800 s WALKING block sitting beside it in the same session.
    A per-block join that only looks at its own block sees one candidate and reports a
    heart rate for the bike that was almost certainly the treadmill. `sibling_block_seconds`
    is the other blocks' durations, and any candidate that also matches one of them is
    refused as `ambiguous_sibling_block`.

    `status` values: ``ok`` · ``no_block_duration`` · ``no_session_window`` ·
    ``no_whoop_workouts`` · ``no_ride_scoped_match`` · ``ambiguous_match`` ·
    ``ambiguous_sibling_block``.

    On every non-``ok`` status `average_heart_rate` is None. The session-level average is
    deliberately NOT used as a fallback: over a two-hour session that is a number about
    barbells, and calling it HR-at-level would be the exact ADR-104 violation this issue
    was filed against.

    #6477 — WHY IT MATCHED 1 RIDE IN 11, and the three fixes (the join, not its refusal rule):
      * the candidates were the WHOOP rows of the Hevy row's PACIFIC date, but a WHOOP workout sits under its UTC
        date, so every evening session (after 16:00 PT) looked in the wrong partition. `whoop_candidates` reads the
        Hevy date AND the next one, each workout once (`workout_id`);
      * a watch started late or stopped early missed the 10% duration rule though it measured the ride.
        `block_window` (the block's minutes placed by block order, `training.cardio_hr.block_windows`) admits a
        workout that covers at least `HR_COVERAGE_MIN` of the block and is ride-scoped (no longer than
        `DEDICATED_SPAN_MAX` x the block — a whole-session record never qualifies);
      * two equal-length blocks (a 30-min ride and a 30-min walk) refused both. `modality` (`cycling` / `walking`)
        drops a workout whose own sport names the OTHER machine, and a workout whose sport names this block's is never
        a sibling collision.
    """
    block = _num(block_seconds)
    out: dict[str, Any] = {
        "average_heart_rate": None,
        "scope": None,
        "status": "",
        "method": "whoop workout inside the Hevy session window, duration-matched to the block",
        "tolerance": tolerance,
        "candidates_considered": 0,
    }
    if not block or block <= 0:
        out["status"] = "no_block_duration"
        return out
    start, end = parse_iso_utc(session_start), parse_iso_utc(session_end)
    if not start or not end:
        out["status"] = "no_session_window"
        out["reason"] = "the Hevy workout record carried no usable start/end time"
        return out
    if not whoop_workouts:
        out["status"] = "no_whoop_workouts"
        return out

    siblings = [s for s in (_num(x) or 0.0 for x in (sibling_block_seconds or [])) if s > 0]
    lo = start.timestamp() - HR_WINDOW_SLACK_SEC
    hi = end.timestamp() + HR_WINDOW_SLACK_SEC
    win = _window(block_window)
    matches: list[dict[str, Any]] = []
    sibling_collisions = 0
    for w in _dedup(whoop_workouts):
        hr = _num(w.get("average_heart_rate"))
        ws, we = parse_iso_utc(w.get("start_time")), parse_iso_utc(w.get("end_time"))
        if not ws or not we:
            continue
        out["candidates_considered"] += 1
        if hr is None or hr <= 0:
            continue
        if ws.timestamp() < lo or we.timestamp() > hi:
            continue
        dur = we.timestamp() - ws.timestamp()
        sport = sport_modality(w.get("sport_name"))
        if dur <= 0 or (modality and sport and sport != modality):
            continue
        if abs(dur - block) > tolerance * block and not _covers(win, ws.timestamp(), we.timestamp(), block):
            continue
        if not (modality and sport == modality) and any(abs(dur - s) <= tolerance * s for s in siblings):
            sibling_collisions += 1
            continue
        matches.append(
            {
                "average_heart_rate": int(round(hr)),
                "workout_id": w.get("workout_id"),
                "sport_name": w.get("sport_name"),
                "whoop_seconds": int(round(dur)),
                "block_seconds": int(round(block)),
            }
        )
    if not matches:
        if sibling_collisions:
            out["status"] = "ambiguous_sibling_block"
            out["reason"] = (
                f"{sibling_collisions} Whoop workout(s) match this block's duration AND another cardio block "
                "in the same session; the watch cannot say which one it was"
            )
            return out
        out["status"] = "no_ride_scoped_match"
        out["reason"] = (
            "no Whoop workout inside the session window lasts within "
            f"{int(tolerance * 100)}% of this block; the session-scoped average is NOT substituted"
        )
        return out
    if len(matches) > 1:
        out["status"] = "ambiguous_match"
        out["reason"] = f"{len(matches)} Whoop workouts match this block's duration; choosing one would be a guess"
        out["matches"] = matches
        return out
    out.update(matches[0])
    out["scope"] = "ride"
    out["status"] = "ok"
    return out


def session_hr(s: dict[str, Any], whoop_index: dict[str, list[dict[str, Any]]] | None) -> dict[str, Any]:
    """`join_whoop_hr` for one cardio-index session (`exercise_history.load_history_indexes`): its session window, its
    block window and modality (#6477) and the WHOOP workouts of its date and the next (`whoop_candidates`)."""
    win = (s.get("block_start"), s.get("block_end")) if s.get("block_start") and s.get("block_end") else None
    return join_whoop_hr(
        s.get("session_start"),
        s.get("session_end"),
        s.get("duration_sec"),
        whoop_candidates(whoop_index, s.get("date")),
        sibling_block_seconds=s.get("sibling_block_seconds"),
        block_window=win,
        modality=s.get("modality"),
    )


# ── facts ─────────────────────────────────────────────────────────────────────────────


def cardio_facts(
    template_id: str | None,
    cardio_index: dict[str, list[dict[str, Any]]] | None,
    whoop_index: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Facts a renderer may quote for one cardio movement. `{"sessions_count": 0}` if none.

    `cardio_index` is `exercise_history.load_history_indexes()`'s second return: template_id
    -> sessions, most-recent first, each `{date, name, note, duration_sec, distance_m,
    session_start, session_end}`.

    The returned `series` is chronological and carries ONLY rides with a single parseable
    level and a real distance — the rest are counted by name in `excluded` so a thin
    series is legible as which rides were dropped and why, never as a short history.
    """
    sessions = list((cardio_index or {}).get(template_id or "") or [])
    if not template_id or not sessions:
        return {"sessions_count": 0, "modality": "cardio", "series": [], "excluded": {}, "calibration": [], "multi_level": []}

    excluded: dict[str, int] = {}
    series: list[dict[str, Any]] = []
    shaped: list[dict[str, Any]] = []
    multi: list[dict[str, Any]] = []
    calibration: list[dict[str, Any]] = []
    for s in sessions:
        note = s.get("note") or ""
        lvl = structured_level(note)
        rx = prescribed_level_of(s, lvl)
        spd = speed_mph(s.get("distance_m"), s.get("duration_sec"))
        anchors = _calibration_anchors(note)
        if anchors:
            calibration.append({"date": s.get("date"), "anchors": anchors, "raw": note})
        if lvl["status"] == "shaped_session":
            # #5374: read for the levels he rode, kept OUT of the speed series — a mixed-level ride's speed is not
            # speed at one level, so it can never move a hold/raise verdict
            shaped.append(
                {
                    "date": s.get("date"),
                    "levels": lvl["levels"],
                    "level_minutes": lvl["level_minutes"],
                    "base_level": lvl["base_level"],
                    "top_level": lvl["top_level"],
                    "mean_level": lvl["mean_level"],
                    "family": lvl["shape"]["family"],
                    "speed_mph": spd,
                }
            )
        if lvl.get("shape"):
            # #6391: a multi-level ride's structure is READ (its dominant level can inform his steady level), and like a
            # clock-shaped ride it stays out of the speed series
            multi.append({"date": s.get("date"), **lvl["shape"], "speed_mph": spd})
        if rx is not None and rx["kind"] != "easy":
            # #5076: a prescribed tempo/intervals/hills ride is not speed at one easy-effort level (tempo rides a level up
            # at a harder RPE; intervals and hills mix levels), so it never moves the hold/raise comparison
            excluded["prescribed_not_easy"] = excluded.get("prescribed_not_easy", 0) + 1
            continue
        if lvl["status"] != "ok" and rx is None:
            excluded[lvl["status"]] = excluded.get(lvl["status"], 0) + 1
            continue
        if spd is None:
            excluded["no_distance"] = excluded.get("no_distance", 0) + 1
            continue
        hr = session_hr(s, whoop_index)
        series.append(
            {
                "date": s.get("date"),
                "level": lvl["level"] if rx is None else rx["base_level"],
                # #5076: where the level came from — his note, or the routine he performed (his note was silent)
                "level_source": "note" if rx is None else "prescription",
                "speed_mph": spd,
                "duration_sec": _num(s.get("duration_sec")),
                "distance_m": _num(s.get("distance_m")),
                "average_heart_rate": hr["average_heart_rate"],
                "hr_status": hr["status"],
            }
        )
    series.sort(key=lambda r: str(r["date"]))
    shaped.sort(key=lambda r: str(r["date"]))
    multi.sort(key=lambda r: str(r["date"]))

    last = sessions[0]
    last_level = structured_level(last.get("note") or "")
    # #5076: his note wins (a logged level, or his clock shape); only a SILENT note takes the level the routine he
    # performed prescribed, and it is stated as that (`prescribed_level`), never as a level he logged
    last_rx = prescribed_level_of(last, last_level)
    if last_rx is not None:
        last_level = {**last_level, "level": last_rx["base_level"], "status": PRESCRIBED_STATUS}
    last_hr = session_hr(last, whoop_index)
    return {
        "sessions_count": len(sessions),
        "modality": "cardio",
        "template_id": template_id,
        "name": last.get("name"),
        "last_date": last.get("date"),
        "last_duration_sec": _num(last.get("duration_sec")),
        "last_distance_m": _num(last.get("distance_m")),
        "last_speed_mph": speed_mph(last.get("distance_m"), last.get("duration_sec")),
        "last_level": last_level["level"],
        "last_level_status": last_level["status"],
        # #5076: the prescription a silent-note last ride was performed from ({machine, kind, level, base_level}); None
        # when his note gave the level (or no routine was matched)
        "last_prescription": last_rx,
        # #5374: the last ride's clock shape when it was one (its levels, never one of them as "the" level)
        "last_shape": _last_shape(last_level),
        "last_note": (last.get("note") or "").strip(),
        "last_hr": last_hr,
        "series": series,
        "shaped": shaped,
        # #6391: his multi-level rides, chronological, each the `level_shape` of its note + date + speed
        "multi_level": multi,
        "excluded": excluded,
        "calibration": calibration,
        "version": CARDIO_PROGRESSION_VERSION,
    }


def _last_shape(last_level: dict[str, Any]) -> dict[str, Any] | None:
    """The last ride's shape when it had one: a clock shape (#5374), or (#6391) a multi-level prose shape stated in the
    same keys — `base_level` its floor, `top_level` its peak, plus its `dominant_level` and `form`. Never one level."""
    if last_level["status"] == "shaped_session":
        return {k: last_level.get(k) for k in ("levels", "base_level", "top_level", "mean_level", "level_minutes", "shape")}
    shape = last_level.get("shape")
    if last_level["status"] != "multi_level_session" or not shape:
        return None
    return {
        "levels": shape["levels"],
        "base_level": shape["min_level"],
        "top_level": shape["max_level"],
        "dominant_level": shape["dominant_level"],
        "form": shape["form"],
        "level_minutes": shape["level_minutes"],
        "shape": shape,
    }


# #5076: the last ride's level came from the routine he performed (his note named none), not from his note
PRESCRIBED_STATUS = "prescribed_level"
# the note statuses that say nothing about the level: only these take the routine's prescription. A span, two levels
# or a clock shape is HIS statement of the level, so the prescription never overrides it.
SILENT_NOTE_STATUSES = ("no_note", "no_level_in_note")


def prescribed_level_of(session: dict[str, Any], lvl: dict[str, Any]) -> dict[str, Any] | None:
    """The prescription a performed ride is read at when his note is silent on the level, else None.

    `session["served_level"]` is `cardio_menu.served_levels`' entry for the routine he performed (joined by
    `cardio_cues.with_served_kinds`); `lvl` is `structured_level` of his note. None when his note names a level in
    any form (`ok`, `level_range`, `multi_level_session`, `shaped_session` — his word wins), when no routine was
    matched, or when his note names a different kind than the one served (he did not ride the prescription). An
    absent prescription stays absent: no level is ever defaulted (ADR-104)."""
    rx = session.get("served_level")
    if lvl.get("status") not in SILENT_NOTE_STATUSES or not isinstance(rx, dict):
        return None
    base, kind, machine = rx.get("base_level"), rx.get("kind"), rx.get("machine")
    if not isinstance(base, int) or isinstance(base, bool) or base < 1 or not kind or not machine:
        return None
    from training import cardio_menu

    if cardio_menu.kind_of_performed(str(machine), session.get("note"), str(kind)) != kind:
        return None
    return {
        "machine": machine,
        "kind": kind,
        "level": rx.get("level"),
        "base_level": base,
        "hevy_routine_id": session.get("hevy_routine_id"),
    }


def _calibration_anchors(note: str) -> list[dict[str, Any]]:
    """`training_notes.calibration_anchors` when importable, [] when it is not.

    #3817's deterministic detector — no LLM in the path. Wrapped because a cardio cue
    must still render if the extractor module cannot be imported: box 1 of this issue is
    that a level decision never depends on the extractor layer.
    """
    try:
        from training.training_notes import calibration_anchors
    except Exception:  # pragma: no cover - exercised by the import-failure test
        return []
    try:
        return list(calibration_anchors(note or ""))
    except Exception:  # pragma: no cover
        return []


# ── the rule ──────────────────────────────────────────────────────────────────────────


def level_verdict(series: list[dict[str, Any]] | None, level: int | None, shaped: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Hold, raise, or say why neither can be claimed. Never asserts improvement.

    `claims_improvement` is the load-bearing key: it is True ONLY for a `raise` verdict,
    which needs `N_REQUIRED_AT_LEVEL` sessions at that level AND a between-block gain of
    at least one within-level SD of his own speed. Any surface rendering a progress claim
    must read that flag rather than inspecting `delta_mph` itself.

    `shaped` (#5374) is `cardio_facts(...)["shaped"]`: his clock-shaped rides. They are READ —
    `shaped_arm` says how many touched the level, for how many minutes, and the top level he rode
    — and never enter the speed comparison (a mixed-level ride's speed is not speed at one level).
    """
    out: dict[str, Any] = {
        "level": level,
        "verdict": "insufficient_n",
        "claims_improvement": False,
        "n_at_level": 0,
        "n_required": N_REQUIRED_AT_LEVEL,
        "block_k": BLOCK_K,
        "effect_in_sd": EFFECT_IN_SD,
        "within_level_sd_mph": None,
        "effect_mph": None,
        "recent_mean_mph": None,
        "prior_mean_mph": None,
        "delta_mph": None,
        "hr_arm": {"status": "not_evaluated", "n_with_ride_scoped_hr": 0},
        "basis": "",
    }
    at = [r for r in (series or []) if r.get("level") == level and r.get("speed_mph") is not None]
    at.sort(key=lambda r: str(r["date"]))
    out["n_at_level"] = len(at)

    hr_n = sum(1 for r in at if r.get("average_heart_rate"))
    out["hr_arm"] = {
        "status": "ok" if hr_n >= N_REQUIRED_AT_LEVEL else "insufficient_hr_n",
        "n_with_ride_scoped_hr": hr_n,
        "n_required": N_REQUIRED_AT_LEVEL,
        "note": (
            "HR-at-level is not yet decidable, so this verdict rests on speed alone — which "
            "confounds fitness with effort. A Hevy cardio block carries no timestamps, so HR "
            "joins only when a Whoop workout matches the block's duration inside the session."
            if hr_n < N_REQUIRED_AT_LEVEL
            else "HR-at-level available for every session in the comparison."
        ),
    }

    out["shaped_arm"] = _shaped_arm(shaped, level)
    if level is None:
        out["verdict"] = "no_level"
        out["basis"] = "the last ride's note carried no single parseable level, so there is no level to hold or raise"
        if out["shaped_arm"]["n_rides"]:
            last = (shaped or [])[-1]
            out["basis"] += (
                f"; his last clock-shaped ride ({last.get('date')}) rode levels {last.get('base_level')}–{last.get('top_level')}"
                " and is read for its levels, not its speed"
            )
        return out
    if len(at) < 2:
        out["basis"] = f"n={len(at)} at level {level}: no within-level variance estimate yet, so no effect size can be honest"
        return out

    speeds = [float(r["speed_mph"]) for r in at]
    sd = round(statistics.stdev(speeds), 2)
    out["within_level_sd_mph"] = sd
    out["effect_mph"] = round(sd * EFFECT_IN_SD, 2)
    if len(at) < N_REQUIRED_AT_LEVEL:
        out["basis"] = (
            f"n={len(at)} at level {level}, need {N_REQUIRED_AT_LEVEL} "
            f"(two blocks of {BLOCK_K}); his own within-level spread is {sd} mph"
        )
        return out

    recent = speeds[-BLOCK_K:]
    prior = speeds[:-BLOCK_K]
    r_mean, p_mean = round(statistics.fmean(recent), 2), round(statistics.fmean(prior), 2)
    delta = round(r_mean - p_mean, 2)
    out["recent_mean_mph"], out["prior_mean_mph"], out["delta_mph"] = r_mean, p_mean, delta
    if delta >= out["effect_mph"]:
        out["verdict"] = "raise"
        out["claims_improvement"] = True
        out["basis"] = (
            f"last {BLOCK_K} at level {level} averaged {r_mean} mph vs {p_mean} mph before "
            f"(+{delta}), clearing his own {sd} mph within-level spread"
        )
    else:
        out["verdict"] = "hold"
        out["basis"] = (
            f"last {BLOCK_K} at level {level} averaged {r_mean} mph vs {p_mean} mph before "
            f"({delta:+}), inside his own {sd} mph within-level spread"
        )
    return out


def _shaped_arm(shaped: list[dict[str, Any]] | None, level: int | None) -> dict[str, Any]:
    """What his clock-shaped rides say about `level` (#5374): the rides that touched it and the minutes he spent at it.
    With no level, every shaped ride is counted and the top level ridden is named."""
    rides = list(shaped or [])
    key = None if level is None else f"{level:g}"
    touching = rides if key is None else [r for r in rides if key in (r.get("level_minutes") or {})]
    return {
        "status": "read" if rides else "none",
        "n_rides": len(touching),
        "minutes_at_level": None if key is None else sum(int((r.get("level_minutes") or {}).get(key, 0)) for r in touching),
        "top_level_ridden": max((r["top_level"] for r in rides if r.get("top_level") is not None), default=None),
        "dates": [r.get("date") for r in touching],
        "in_speed_comparison": False,
    }


# ── the cue ───────────────────────────────────────────────────────────────────────────

_NOTE_QUOTE_MAX = 120
CUE_MAX_CHARS = 260


def render_cardio_cue(facts: dict[str, Any], verdict: dict[str, Any] | None = None) -> str:
    """One-line factual cue for a cardio block. '' when there is no usable history.

    Positive control (acceptance box 1): the live 2026-09-07 cycling record —
    `notes="Level 9 - 5.6 miles"`, `duration_sec=1800`, `distance_m=9012` — renders

        Last: level 9, 5.60 mi in 30:00 (11.2 mph) ["Level 9 - 5.6 miles"]

    where `render_history_cue` returns ''.

    A `hold`/`raise` verdict is appended WITH its basis. An `insufficient_n` verdict
    appends nothing: at low n the cue states the baseline and suggests nothing.
    """
    if not facts or facts.get("sessions_count", 0) == 0:
        return ""
    dur = _fmt_duration(facts.get("last_duration_sec"))
    if not dur:
        return ""
    dist_m = _num(facts.get("last_distance_m"))
    spd = facts.get("last_speed_mph")
    # A duration alone is not a baseline. The live proof is the `Stretching` block, which
    # is duration-bearing on exactly the same wire as a ride and would otherwise render
    # "Last: 15:00 - 19 Sep" onto every routine: true, useless, and indistinguishable at a
    # glance from a cue that carries something. A cue needs a level, a distance, or the
    # athlete's own words.
    if facts.get("last_level") is None and not (dist_m and dist_m > 0) and not (facts.get("last_note") or "").strip():
        return ""

    head = "Last: "
    shape = facts.get("last_shape") or {}
    rx = facts.get("last_prescription") if facts.get("last_level_status") == PRESCRIBED_STATUS else None
    if rx:
        # #5076: his note named no level; the level is the one his routine printed, and the cue says so
        head += f"level {rx.get('level') or facts['last_level']} as prescribed, "
    elif facts.get("last_level") is not None:
        head += f"level {facts['last_level']}, "
    elif shape.get("base_level") is not None:
        head += f"levels {shape['base_level']}–{shape['top_level']}, "  # #5374: a clock-shaped ride
    if dist_m and dist_m > 0:
        head += f"{dist_m / METERS_PER_MILE:.2f} mi in {dur}"
        if spd:
            head += f" ({spd:.1f} mph)"
    else:
        head += dur
    when = _short_date(str(facts.get("last_date") or ""))
    if when:
        head += f" — {when}"

    parts = [head]
    note = (facts.get("last_note") or "").strip()
    if note:
        quoted = note if len(note) <= _NOTE_QUOTE_MAX else note[: _NOTE_QUOTE_MAX - 1].rstrip() + "…"
        parts.append(f'["{quoted}"]')

    cal = facts.get("calibration") or []
    if cal:
        a = cal[0]
        anchor = (a.get("anchors") or [{}])[0]
        low, high = anchor.get("level_low"), anchor.get("level_high")
        span = f"L{low}" if low == high else f"L{low}-{high}"
        cal_when = _short_date(str(a.get("date") or ""))
        parts.append(f"· his calibration: {span} is {anchor.get('verdict')}" + (f" ({cal_when})" if cal_when else ""))

    if verdict and verdict.get("verdict") in ("hold", "raise"):
        parts.append(f"· {verdict['verdict']} level {verdict.get('level')}: {verdict.get('basis')}")

    cue = " ".join(p for p in parts if p)
    if len(cue) > CUE_MAX_CHARS:
        # Trim the trailing clauses, never the measured head — the facts outrank the prose.
        cue = ""
        for p in parts:
            candidate = f"{cue} {p}".strip() if cue else p
            if len(candidate) > CUE_MAX_CHARS:
                break
            cue = candidate
    return cue


def _today() -> date:  # pragma: no cover - trivial seam kept for symmetry with exercise_history
    from common.pacific_time import pacific_today

    parsed = parse_day_key(pacific_today())  # #3609: the platform's one day-key parser, never a hand-rolled fromisoformat
    if parsed is None:  # pacific_today() always emits a well-formed key; a None here is a programming error, not a data gap
        raise ValueError(f"pacific_today() returned an unparseable day key: {pacific_today()!r}")
    return parsed
