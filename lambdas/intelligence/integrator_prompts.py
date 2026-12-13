"""
integrator_prompts.py — the board lead's narrative prompt builders, extracted
from ai_expert_analyzer_lambda (#1115, ADR-080 size gate).

WHO SIGNS THESE (#1986). The integrator voice used to be hardcoded as "Kai
Nakamura, Integrative Health Director" while the public roster billed Eli
Marsh as the lead — two characters in one role, and a reader could not tell who
ran the board. The name is now DERIVED from the persona registry's single
``lead: true`` persona (config/personas.json → coach.persona_registry), so the
prompt, the API byline and the static noscript cannot drift apart again.

Three cross-domain narrative prompts, one per timeframe altitude:

  build_synthesis_prompt     — the WEEKLY priority + cross-domain notes
                               (EXPERT#integrator, the Week lens's call)
  build_month_rollup_prompt  — the MONTH rollup: the trailing ~4 lab-note weeks
                               as one pattern (EXPERT#integrator_month, #1115)
  build_arc_prompt           — the JOURNEY rollup: the whole run's arc
                               (EXPERT#experiment_arc, the Experiment lens)

Each is a PURE builder (strings in → prompt out) so the #1086 phase-context
coverage suite can drive it offline, and each carries the mandatory
experiment-phase grounding block via _phase_context_block() — a narrative
prompt that doesn't know what day/phase it is cannot ship (ADR-104, #1138).

#3018: `build_synthesis_prompt` now also asks for `public_summary` — the
integrator's weekly call rewritten for site VISITORS (third person for
Matthew, never addressed) — mirroring `coach_extraction_prompt`'s task 12.
`weekly_priority` stays the owner-directed channel; `ai_expert_analyzer_lambda`
grounds and writes both, guarded at write by `coach.audience_guard.reader_safe`
and served at `site_api_coach_stance._integrator_digest`, the ONE public
chokepoint (#2972's shape, pointed at the producer #2972 didn't reach).
"""

import logging
import re

from common.pacific_time import parse_day_key

from intelligence import labelled_facts as _lf  # #4580 A-X1: the reader-surface (cycle/attempt/reset) findings

logger = logging.getLogger(__name__)


def _lead():
    """(name, surname, title) of the registry's board lead (#1986).

    Fail-soft to the registry's own pinned fallback constants — a narrative prompt
    must never open with an empty byline or a persona id. The fallback is asserted
    equal to config/personas.json by tests/test_board_lead_single_character.py.
    """
    try:
        from coach import persona_registry

        name, title = persona_registry.lead_byline()
    except Exception as e:  # noqa: BLE001 — a byline lookup must never block generation
        logger.warning("lead byline unavailable, using pinned fallback (non-blocking): %s", e)
        name, title = "Eli Marsh", "Principal Investigator — Program Lead"
    return name, name.split()[-1], title


def _phase_context_block(today_iso=None):
    """#1086/#1115: the ONE mandatory experiment-phase grounding block for every
    narrative prompt this module builds. No-arg build reads EXPERIMENT_START_DATE
    + today (PT); `today_iso` anchors it to the caller's day (#6520: the arc's gate day).
    Fail-soft to "" only on an import/runtime error — the bundle
    always ships ai_context, and tests pin the block's presence in every prompt."""
    try:
        from ai.ai_context import build_experiment_phase_context, format_experiment_phase_context

        return format_experiment_phase_context(build_experiment_phase_context(current_date_str=today_iso))
    except Exception as e:  # noqa: BLE001 — grounding must never hard-fail generation
        logger.warning("phase-context block unavailable (non-blocking): %s", e)
        return ""


def _prose_date(iso):
    """'2026-09-06' -> 'September 6' (a calendar-day label, never an instant); None when unparseable."""
    from datetime import datetime

    try:
        d = datetime.strptime(str(iso)[:10], "%Y-%m-%d")
    except (TypeError, ValueError):
        return None
    return f"{d:%B} {d.day}"


def rollup_facts_block(facts, *, baseline_lbs=None, start_date_iso=None):
    """The AUTHORITATIVE FACTS line of the month rollup and the experiment arc (#5458).

    Both prompts say "judge against where Matthew STARTED" and, before #5458, neither said
    where that was. On 2026-10-28 the arc invented a start ("341.1" next to baseline
    framing, while the cycle baseline is 327.34) and then did its own subtraction ("28.24",
    which the allow-list gate refuses because no input carries it). The start is this
    cycle's constant (`EXPERIMENT_BASELINE_WEIGHT_LBS` on `EXPERIMENT_START_DATE`, ADR-058),
    never an earlier cycle's, and the change since then is computed HERE from the same
    current weight the line already cites, so the model never has to.

    The start is written in the one form the weight checks accept, a starting-weight
    phrase with the genesis date in the same sentence. "Day 1" is not offered: on Day 52
    a bare "Day 1" is a stale-phase finding.
    """
    bits = []
    latest = facts.get("latest_weight")
    if latest is not None:
        bits.append(f"current weight {latest:g} lb")
    if facts.get("recovery_pct") is not None:
        bits.append(f"recovery {facts['recovery_pct']:g}%")
    start = _prose_date(start_date_iso) if start_date_iso else None
    if baseline_lbs is not None and start:
        bits.append(f"a starting weight of {baseline_lbs:g} lb on {start} (this experiment's start; no other start weight exists)")
        if latest is not None:
            delta = round(float(latest) - float(baseline_lbs), 2)
            bits.append(f"{abs(delta):g} lb {'lost' if delta < 0 else 'gained'} since {start}")
    if not bits:
        return ""
    return "\nAUTHORITATIVE FACTS (cite these exact numbers; invent no others): " + "; ".join(bits) + "\n"


def arc_span_line(newest_week, *, start_date_iso, today_iso):
    """The SPAN line of the experiment arc (#6520): how many days of the experiment the notes cover, computed here.

    The owner-approved arc run of 2026-12-13 was held on "the number 92 appears in the narrative but nowhere in the
    data provided". 92 was the day count from genesis (2026-09-06, Day 1) through 2026-12-06, the Sunday that ends
    the newest note's week (2026-W49). The prompt carried both dates and "Today is Day 99", so the model did the
    arithmetic and the allow-list gate refused a figure no input carried. The span is a natural thing for a
    journey-altitude narrative to say, so it is supplied, computed from the calendar, and the gate is unchanged.

    `newest_week` is the newest note's ISO week key ("2026-W49"). The span ends on that week's Sunday, or on
    `today_iso` if the week is still running (no clamp when it is None). "" when no span is computable: no or
    malformed key, or a week wholly before genesis.
    """
    from datetime import datetime

    try:
        key = str(newest_week or "")
        end = datetime.fromisocalendar(int(key[:4]), int(key[6:]), 7).date()
    except (TypeError, ValueError):
        return ""
    start, today = parse_day_key(str(start_date_iso or "")[:10]), parse_day_key(str(today_iso or "")[:10])
    if start is None:
        return ""
    end = min(end, today) if today else end
    days = (end - start).days + 1
    if days < 1:
        return ""
    return (
        f"\nSPAN (computed from the calendar; quote it exactly, never count days yourself): the weekly notes below run from "
        f"{_prose_date(start.isoformat())} through {_prose_date(end.isoformat())}, {days} day{'s' if days != 1 else ''} "
        f"of the experiment.\n"
    )


# #5458: the week notes' sleep / HRV / training figures are each THAT WEEK's average, and the
# night-scope gate holds a vitals figure that names neither a night nor a window. A named week is
# a window (`coach.reader_checks._WINDOW_RE`), so this line asks for exactly that form, and for
# figures as given: "nearly 900 minutes" for 896 and "20 points" for a delta are both refused.
ROLLUP_FIGURE_GUIDANCE = (
    "- A sleep, HRV or recovery figure in a week's note is THAT WEEK's average, not one night's reading. Cite it as an average and name "
    'its week in the same clause ("sleep averaged <hours> hours in Week <N>", "HRV averaged <value> ms in Week <N>"; never a bare '
    '"HRV climbed to <value> ms in Week <N>"), and only for the week whose note states it.\n'
    "- Quote figures exactly as the notes and facts give them. Never round one to a round number, never compute a new "
    "one (a difference, a total, a change in points), and refer to the start by its date, never by a day number."
)


# #6520: the experiment arc reads the notes' prose with every figure MASKED. The arc speaks at journey altitude
# (the start, the turns, the throughline); the week list beside it already carries each week's numbers. The arc
# was held on 2026-10-31, 11-30 and 12-07 (11-23 needed a rewrite to clear five findings), and every residual was
# a figure lifted from, or rounded from, a week note: a week's average restated with no week named, a training
# total rounded to a round number, a figure from a quoted earlier week. A held arc keeps serving the prior record, so its `week_count` falls behind the
# week list and the coherence sentinel's count_agreement goes red, correctly. The gate is unchanged. The arc no
# longer receives the figures it kept restating. Its numbers come only from the AUTHORITATIVE FACTS line and
# the deterministic BEHAVIORAL PRESENCE counts. The month rollup keeps the #5458 week-form path below.
ARC_FIGURE_MASK = "[figure]"
ARC_FIGURE_GUIDANCE = (
    f"- The weekly notes' own figures are withheld from you and appear as {ARC_FIGURE_MASK}. Write NO sleep, HRV, recovery, "
    "training-volume, nutrition or weight figure from the notes. The only numbers you may write are the AUTHORITATIVE FACTS "
    "line and the BEHAVIORAL PRESENCE counts, quoted exactly as given. Tell each week's movement in words (rose, held, dipped, "
    f"recovered), never as an estimated, rounded or remembered number, and never write {ARC_FIGURE_MASK}.\n"
    "- Refer to the start by its date, never by a day number. An elapsed span (how long the run or the notes have gone) is "
    "the SPAN line's day count or the phase context's Day number, quoted exactly; never count days or weeks yourself."
)


def arc_week_prose(text):
    """A week note's prose as the ARC prompt carries it (#6520): every figure masked, week and date references kept
    ("Week 5", "W40", "2026-W40", "2026-10-04") so each block still says which week it is and what it compares to."""
    text = str(text or "")
    keep = [m.span() for m in _DATE_OR_WEEK.finditer(text)]

    def _mask(m):
        return m.group(0) if any(a <= m.start() < b for a, b in keep) else ARC_FIGURE_MASK

    return _NOTE_FIGURE.sub(_mask, text)


# #5458 (2026-10-31 run): the arc held on "HRV climbed to 69.9 ms in Week 6", which IS Week 6's note. A rollup's
# figure tied to a named week passes the night-scope gate when that week's note states it (`ai.night_scope.
# _served_week_figure`). The figures are read back out of the prompt the model was given, so the set is exactly what
# was served. Each week block opens "[<label>] tone=" (the arc and month generators) and the block list ends where
# both templates continue "Write in first person as".
_WEEK_HEADER = re.compile(r"^\[(?P<label>[^\]\n]+)\] tone=", re.MULTILINE)
_WEEKS_END = "\n\nWrite in first person as"
_PRESENCE_MONDAY = re.compile(r"BEHAVIORAL PRESENCE \((\d{4}-\d{2}-\d{2})\.\.")
_DATE_OR_WEEK = re.compile(r"\d{4}-\d{2}-\d{2}|\b(?:\d{4}-)?W\d{1,2}\b|\bweek\s+\d{1,2}\b", re.IGNORECASE)
_NOTE_FIGURE = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
# A note also quotes OTHER weeks: "up from the 33.9 ms low point in W37", "from last week's 37.2 ms", "above your W40
# recovery baseline of 49.6 ms", "well above the concerning 33.9 ms low point". A figure with a comparison origin
# before it, an earlier-time word after it, or any week reference this close is not the week's own. "dropped to 33.9 ms
# from last week's 37.2" keeps the 33.9: "from"/"last" AFTER a figure name what it moved from, not what it is.
_NOT_THIS_WEEKS_BEFORE = re.compile(r"\b(?:from|than|above|below|versus|vs|compared|last|previous|prior|earlier)\b", re.IGNORECASE)
_NOT_THIS_WEEKS_AFTER = re.compile(r"\b(?:earlier|previous|prior|ago)\b", re.IGNORECASE)
# Before: "your W40 recovery baseline of " is 30 characters. After: " ms low point in W37" is 20, and a wider window
# reaches the next clause ("49.3 ms, consistent with your W40 baseline" is Week 7's own 49.3).
_BEFORE_CHARS, _AFTER_CHARS = 32, 20


def _own_figures(note):
    """The figures a week note states as that week's own, cross-references to other weeks dropped."""
    blank = _DATE_OR_WEEK.sub(lambda m: " " * len(m.group(0)), note)
    out = set()
    for m in _NOTE_FIGURE.finditer(blank):
        before, after = note[max(0, m.start() - _BEFORE_CHARS) : m.start()], note[m.end() : m.end() + _AFTER_CHARS]
        if _NOT_THIS_WEEKS_BEFORE.search(before) or _NOT_THIS_WEEKS_AFTER.search(after) or _DATE_OR_WEEK.search(before + " " + after):
            continue
        out.add(float(m.group(0).replace(",", "")))
    return out


def served_week_figures(prompt):
    """{week key: figures} for every week block in a rollup prompt; {} when it carries none. Keys are
    `ai.night_scope.week_keys` of the label ("Week 5") plus the ISO week of its BEHAVIORAL PRESENCE Monday ("W40")."""
    try:
        from ai.night_scope import week_keys
    except ImportError:  # pragma: no cover — flat-staged runtime layout
        from night_scope import week_keys
    end = prompt.find(_WEEKS_END)
    heads = list(_WEEK_HEADER.finditer(prompt))
    out: dict = {}
    for i, h in enumerate(heads):
        block = prompt[h.end() : heads[i + 1].start() if i + 1 < len(heads) else (end if end > h.start() else len(prompt))]
        keys = set(week_keys(h.group("label")))
        found = _PRESENCE_MONDAY.search(block)
        monday = parse_day_key(found.group(1)) if found else None
        if monday:
            keys.add(("w", monday.isocalendar()[1]))
        figures = _own_figures(block)
        for k in keys:
            out.setdefault(k, set()).update(figures)
    return out


def build_synthesis_prompt(coach_sections, goals_json, facts_block, presence_block):
    """The integrator (weekly-priority) prompt — extracted pure so the #1086
    phase-context coverage suite can drive it offline (#1115)."""
    phase_block = _phase_context_block()
    lead_name, lead_surname, lead_title = _lead()
    return f"""You are {lead_name}, {lead_title}. You've just read assessments from all domain coaches. Your job: synthesize, resolve contradictions, and make ONE call.

Matthew's goals: {goals_json}
{phase_block}
{facts_block}{presence_block}
Coach assessments:
{coach_sections}

Write in first person. You are {lead_surname} — direct, decisive, and on Matthew's side.

HOW TO JUDGE THE WEEK (read this before you write):
- Judge progress against where Matthew STARTED, not only against the end goal. He is early in a long experiment; "not at the goal yet" is NOT failure. Distance-to-goal is context, never the verdict.
- Start from what actually happened. Before you name a problem, account for what he DID this week — the workouts, the walks, the logged meals, the habits checked off. Credit the real wins first. A coach who only sees what's missing isn't reading the data, he's projecting onto it.
- Be honest about genuine problems, but calibrate the tone: direct and warm, never catastrophizing. NO clinical doom labels ("behavioral arrest", "he's avoiding himself"), no diagnosing his character from one thin week. Describe behavior and numbers, not pathology.
- Effort and consistency are the wins worth reinforcing at this stage, even when the scale or a lab hasn't moved yet. Lagging outcomes are expected to lag — don't read a slow-moving number as a behavioral failure.

Produce EXACTLY this JSON structure (no markdown, no explanation):
{{
  "weekly_priority": "One paragraph. Open by crediting what Matthew actually did well this week (be specific, drawn from the data). Then name the ONE thing that matters most NEXT — framed as the next step forward from where he is, not a scolding about the gap to the goal. One concrete action. If coaches disagree, make the call and say why. Decisive but encouraging — the voice of a coach who saw the real effort this week.",
  "public_summary": "The same weekly call, rewritten for VISITORS to the public website — an audience reading ABOUT Matthew's experiment, not Matthew himself (2 short paragraphs, ~120-180 words). Speak AS {lead_surname} in first person ('I'm watching…'), but refer to Matthew strictly in the THIRD person — by his first name or 'he'/'his'. NEVER address him: no 'you'/'your', no name-as-salutation ('Matthew — …'), no imperatives aimed at him. Open with what he did well this week, then the one thing that matters most next — reported ('I've asked him to…'), never commanded. Keep the most important data point. Never refer to an earlier cycle, attempt, start, reset or restart of the experiment, and never count them (owner ruling 2026-09-26): there is ONE experiment, counted in days ('Day 42', 'since September 6'). This is the ONLY field served to site visitors; weekly_priority speaks to Matthew directly and is never shown to them.",
  "cross_domain_notes": {{
    "sleep": "1-2 sentences connecting sleep to the other domains this week",
    "nutrition": "1-2 sentences connecting nutrition to the other domains",
    "training": "1-2 sentences connecting training to the other domains",
    "glucose": "1-2 sentences connecting glucose to the other domains",
    "physical": "1-2 sentences connecting physical/body comp to the other domains",
    "mind": "1-2 sentences connecting mind/behavioral to the other domains"
  }},
  "disagreements": [
    {{
      "topic": "what the disagreement is about",
      "coaches": ["coach_a", "coach_b"],
      "position_a": "what coach A recommends",
      "position_b": "what coach B recommends",
      "lead_call": "your resolution — who is right and why"
    }}
  ]
}}

For disagreements: only flag GENUINE conflicts where two coaches would give Matthew contradictory advice. Do not invent disagreements. Empty list is fine if all coaches are aligned."""


def build_month_rollup_prompt(weeks_text, goals_json, facts_block, n_weeks, window_label):
    """#1115: the integrator's MONTH-altitude rollup prompt — the trailing ~4 weeks
    as one pattern, sitting between the weekly priority (week lens) and the
    experiment arc (journey lens)."""
    phase_block = _phase_context_block()
    lead_name, lead_surname, lead_title = _lead()
    return f"""You are {lead_name}, {lead_title}. You've read the board's weekly lab notes for the past month{f" ({window_label})" if window_label else ""}. Your job: name the MONTH'S pattern — not this week's call (that exists separately), not the whole experiment's arc (that exists separately) — the shape of the last ~{n_weeks} weeks taken together.

Matthew's goals: {goals_json}
{phase_block}
{facts_block}
The board's read, week by week (oldest first, most recent last):
{weeks_text}

Write in first person as {lead_surname} — direct, warm, on Matthew's side.

HOW TO READ THE MONTH (read before writing):
- Speak at MONTH altitude: recurring patterns, trends across the weeks, what compounded and what stalled. Do NOT restate any single week's priority sentence — a reader sees the weekly call elsewhere; give them what only a month of distance shows.
- Judge against where Matthew STARTED, not the end goal. Lagging outcomes are expected to lag; a slow-moving number is not a behavioral failure.
- Only {n_weeks} weeks of notes exist in this window; do not pretend to more history than the notes contain.
- BEHAVIORAL PRESENCE lines are deterministic counts from the raw logs — AUTHORITATIVE, and they override any rosier read in a week's notes. Absence weeks are narrated AS absence, never as progress; rest-inflated recovery during an absence week is never credited.
{ROLLUP_FIGURE_GUIDANCE}

Produce EXACTLY this JSON (no markdown, no preamble):
{{
  "narrative": "1-2 short paragraphs. The month's pattern — what the weeks add up to, what recurred, what changed across them, where the month leaves things. Specific, drawn from the weekly notes, month-altitude only.",
  "headline": "4-10 words naming what this month was"
}}"""


def build_arc_prompt(weeks_text, goals_json, facts_block, n_weeks, *, newest_week=None, today_iso=None):
    """The journey-rollup (experiment-arc) prompt — extracted pure so the #1086
    phase-context coverage suite can drive it offline (#1115). #6520: `newest_week` (the newest note's ISO
    week) adds the computed SPAN line; `today_iso` anchors the phase block and the span to the gate's day. None reads
    no clock here: the phase block falls back to `build_experiment_phase_context`'s own PT today, the span is unclamped."""
    from common.constants import EXPERIMENT_START_DATE

    phase_block = _phase_context_block(today_iso)
    span_line = arc_span_line(newest_week, start_date_iso=EXPERIMENT_START_DATE, today_iso=today_iso)
    lead_name, lead_surname, lead_title = _lead()
    return f"""You are {lead_name}, {lead_title}. You've read the board's weekly lab notes across Matthew's entire experiment so far. Your job: step back and tell the ARC — not this week, but the whole trajectory.

Matthew's goals: {goals_json}
{phase_block}
{facts_block}{span_line}
The board's read, week by week (oldest first):
{weeks_text}

Write in first person as {lead_surname} — direct, warm, on Matthew's side.

HOW TO JUDGE THE ARC (read before writing):
- Judge the trajectory against where Matthew STARTED, not the end goal. He is early in a long experiment; a slow-moving outcome is expected to lag and is NOT failure.
- Tell the real story: where this began, what shifted, what held steady, where it stands now. Name the turning points honestly but never catastrophize and never diagnose his character from thin data.
- Credit the throughline of effort and consistency. If the weeks rhymed (the same pattern recurring), say so plainly — that's the signal.
- Only {n_weeks} weeks exist; do not pretend to more history than the notes contain.
- BEHAVIORAL PRESENCE lines are deterministic counts from the raw logs — they are AUTHORITATIVE and override any rosier read in that week's notes. A week whose counts are zero (or near-zero) is an ABSENCE week: narrate it AS absence — the logging stopped, and that is the week's story — never as progress or triumph. Recovery/HRV that looks good during an absence week is REST-INFLATED (no training, no logged deficit behind it) and must NOT be credited as progress or "the best of the arc". Never call a fully-dark week's missing data "a minor logging problem".
{ARC_FIGURE_GUIDANCE}

Produce EXACTLY this JSON (no markdown, no preamble):
{{
  "arc": "2-3 short paragraphs. The trajectory of the experiment to date — the start, the turns, the throughline, where it stands now. Specific, drawn from the weekly notes. The voice of a coach who has watched the whole run.",
  "throughline": "One sentence — the single sentence that names what this experiment has actually been about so far.",
  "chapters": [
    {{ "week_label": "the week's label exactly as given", "headline": "4-8 words naming what that week was, in the arc" }}
  ]
}}

For chapters: one entry per week given, in order. The headline is the chapter title that week earns in the larger story."""


def gate_json_record(label, parsed, key, partial, prompt, *, gate_prose, lenient_json, reader_keys=()):
    """#2421: gate the reader-bound field(s) of a JSON-shaped generator (the weekly-
    priority synthesis, the experiment arc, the month rollup). A rewrite comes back as
    raw JSON, so the extractor re-parses it and keeps the WHOLE rewritten record —
    publishing a corrected headline beside the uncorrected chapters/notes it was
    generated with would be the post-gate-mutation bug in another costume. Returns the
    grounded record, or None to hold (the caller's prior cached record keeps serving).

    Extracted out of `ai_expert_analyzer_lambda.py` (#3018, the #1665 size ratchet —
    the module sat at its baselined ceiling) — the same #2604/#2610 earned-headroom
    shape as every other split in this tree. `gate_prose`/`lenient_json` are the
    caller's own grounding transport (that module's `_gate_prose`/`_lenient_json`);
    this module picks no model and owns no retry, the `coach_derived_prose.recondense`
    posture pointed at a different caller's `call_model`.

    `key` is normally one field name. #3018 lets it be a tuple — the weekly-priority
    synthesis's `public_summary` is produced by the SAME model call as `weekly_priority`,
    so the two are graded as one joined text: the `coach_derived_prose.DERIVED_PROSE_FIELDS`
    "guard the SET, not the instance" idiom, mirrored at this producer. Only the FIRST key
    is required for a regen to count as usable — the others are graded when present but
    never block an otherwise-clean primary field, so a rewrite that drops a secondary key
    still publishes (that key just comes back empty, the honest degradation)."""
    keys = key if isinstance(key, tuple) else (key,)
    fresh: dict = {}

    def _extract(_raw):
        _p = lenient_json(_raw, keys[0], partial)
        if _p and _p.get(keys[0]):
            fresh["parsed"] = _p
            return "\n\n".join(str(_p.get(k) or "") for k in keys)
        return ""

    joined = "\n\n".join(str(parsed.get(k) or "") for k in keys)

    def _reader(_t):
        # #4580 A-X1: `reader_keys` name the reader-bound fields (the synthesis's public_summary); their own text is
        # checked for the cycle/attempt/reset class — the record graded is the draft, or the rewrite `_extract` parsed.
        rec = parsed if _t == joined else (fresh.get("parsed") or {})
        return [f for k in reader_keys for f in _lf.reader_surface_findings(str(rec.get(k) or ""))]

    _kw = {"reader": _reader} if reader_keys else {}
    # #5458: a prompt that asked for a week's average named with its week gets that form offered in the
    # rewrite too — derived from the prompt itself, so a new rollup carrying the guidance is covered.
    text = gate_prose(label, joined, prompt, extract=_extract, week_window=ROLLUP_FIGURE_GUIDANCE in prompt, **_kw)
    if not text:
        logger.warning("%s HELD by the grounding gate (#2421/#2391) — prior cached record keeps serving", label)
        return None
    out = fresh.get("parsed", parsed)
    if len(keys) == 1:
        # #2421's original shape: for the single-key callers (experiment arc, month
        # rollup) the grounded text IS the field — set directly (a no-op when `out`
        # already carries it from `fresh["parsed"]`, load-bearing when it doesn't).
        out[keys[0]] = text
    return out
