"""analyzer_grounding.py — the two SHARED groundings ai_expert_analyzer_lambda restated locally.

#3517 — THE EXPERIMENT FRAME.
`gather_data_for_expert`, `build_prompt` and `generate_and_cache` each carried their own
copy of `max(1, (today - genesis).days + 1)`. On a PRE-START day that clamp is a lie: with
genesis 2026-09-06 and today 2026-09-05 the true day count is 0, and the clamp made every
observatory prompt assert "started 2026-09-06, now day 1". The models did what they were
told — live `/api/coach_analysis?domain=physical` read "No weight reading has arrived since
the September 5th reset", a past-tense claim about a genesis that had not happened, twice,
and it passed every deterministic gate and the quality gate at 92. The impossible tense was
the PROMPT's, not only the model's.

The platform already owns the honest answer: `ai.ai_context.build_experiment_phase_context`
+ `format_experiment_phase_context` — the ONE shared phase block (#1086) that the public AI
surfaces ground on, with a `pre_start` branch and the "numbers that cannot exist yet"
guardrail. The analyzer was simply not wired to it. `experiment_frame()` is that wiring: one
derivation, three call sites, and NO clamp before genesis.

#3516 — THE SOURCE FACET.
`movement_source_state: {"garmin": "paused"}` handed the prompt a bare label with no reason,
and coaches supplied one: "Garmin step data isn't syncing to my dashboard yet". Garmin is
paused by ADR-074 and cannot report at all. `movement_source_reasons()` attaches the source
registry's OWN `method` string to each state, so the reason is the registry's, not the
model's invention.

ADR-155 amendment (2026-10-12) — THE CLINICAL RECORD.
`clinical_parts()` hands the shared system prompt the owner clinical record
(`health.clinical_facts`) in its NON-DISCLOSURE form: observatory analyses are published, so
the block tells every expert to use it for safety and never to name what it contains.

Fail-soft by construction: every helper degrades to the pre-#3517 arithmetic (or to an empty
reason map) rather than raising into a weekly cron.
"""

from __future__ import annotations

from datetime import date
from typing import NamedTuple


class ExperimentFrame(NamedTuple):
    """The analyzer's phase view. `days_in` is 0 before genesis — never clamped to 1.

    `as_of` is the PACIFIC calendar day the frame was resolved for — the #2813 contract's
    observable, so the sweep can drive this function at a PT-evening instant and prove the
    default day is Pacific rather than UTC.
    """

    days_in: int
    week_num: int
    pre_start: bool
    period: str
    phase_block: str
    as_of: str


def _pt_today() -> str:
    """Today, PACIFIC (#2811/#2813). Never `date.today()` — the analyzer's DATE# queries,
    the site and every gate name the Pacific day, and a naive clock silently disagrees
    with all three for seven hours a day."""
    try:
        from common.pacific_time import pacific_today

        return pacific_today()
    except Exception:  # noqa: BLE001 — a weekly cron never dies on a clock read
        return date.today().isoformat()  # utc-exempt(#3517): unreachable fallback when the PT helper is absent from the bundle


def _fallback_frame(start_str: str, today_iso: str, days_in=None, week_number=None) -> ExperimentFrame:
    """The pre-#3517 arithmetic, minus the clamp — used only if the shared block is unreadable."""
    today_iso = str(today_iso or _pt_today())
    try:
        delta = (date.fromisoformat(today_iso) - date.fromisoformat(start_str)).days + 1
    except Exception:  # noqa: BLE001
        delta = 1
    # PRE-START IS DECIDED BY THE CLOCK, BEFORE any caller override is applied. The
    # reverse order is the defect: `generate_and_cache` passes an explicit
    # `days_in_experiment`, so honouring it first would let a clamped 1 reinstate exactly
    # the "now day 1" claim this exists to remove.
    if delta <= 0:
        return ExperimentFrame(
            0, 0, True, f"pre-start (genesis {start_str} has not arrived)", _PRE_START_LINE.format(start=start_str), today_iso
        )
    d = days_in if days_in is not None else max(0, delta)
    w = week_number if week_number is not None else max(1, d // 7 + 1)
    line = f"This is Week {w} of the experiment (started {start_str}, now day {d})."
    return ExperimentFrame(d, w, False, f"experiment days 1-{d}", line, today_iso)


_PRE_START_LINE = (
    "PRE-START: the experiment has NOT begun. Genesis is {start} and it is still in the FUTURE. "
    "There is no Day 1, no week number, and no experiment data. Never write about the genesis, "
    "the reset, or any cycle event in the past tense."
)


def experiment_frame(days_in=None, week_number=None, today_iso=None) -> ExperimentFrame:
    """The analyzer's phase frame, derived from the shared #1086 block.

    `days_in` / `week_number` override the derived values when a caller has its own (the
    `build_prompt(expert_key, data, days_in, week_num)` signature); `pre_start` and the
    prompt block are ALWAYS derived from the clock, so an override cannot resurrect the
    "now day 1" claim on a pre-start day.

    `today_iso` is the CALLER's clock instant — the analyzer passes its own
    `pacific_today()`. Threading it rather than reading a second clock in here is what
    keeps the frame anchored to the same Pacific day the caller's DATE# queries use
    (#2811), and is what lets a frozen-clock test reach this derivation at all.
    """
    try:
        from common.constants import EXPERIMENT_START_DATE as _start
    except Exception:  # noqa: BLE001
        _start = ""
    today_iso = str(today_iso or _pt_today())
    try:
        from ai.ai_context import build_experiment_phase_context, format_experiment_phase_context

        pctx = build_experiment_phase_context(current_date_str=today_iso)
        block = format_experiment_phase_context(pctx)
    except Exception:  # noqa: BLE001 — a weekly cron never dies on a grounding read
        return _fallback_frame(_start, today_iso, days_in, week_number)

    start_str = str(pctx.get("start_date") or _start)
    as_of = str(pctx.get("as_of") or today_iso)
    if pctx.get("pre_start"):
        # No clamp, no week number, and the shared PRE-START block leads the prompt.
        return ExperimentFrame(
            0, 0, True, f"pre-start (genesis {start_str} has not arrived)", _PRE_START_LINE.format(start=start_str) + "\n" + block, as_of
        )
    d = days_in if days_in is not None else int(pctx.get("days_in") or 1)
    w = week_number if week_number is not None else int(pctx.get("week_num") or 1)
    line = f"This is Week {w} of the experiment (started {start_str}, now day {d})."
    return ExperimentFrame(d, w, False, f"experiment days 1-{d}", line + "\n" + block, as_of)


# #2813: the day-default contract. `experiment_frame()` decides what "today" is for every
# observatory prompt, so the sweep drives it at a PT-evening instant and asserts the
# resolved day is the PACIFIC one. Registration is inert at runtime (the decorator returns
# the same function object) and fail-soft on a partial bundle.
try:
    from common.pt_day_contract import pt_day_contract

    experiment_frame = pt_day_contract(extract=lambda f: f.as_of)(experiment_frame)
except Exception:  # noqa: BLE001
    pass


def movement_source_reasons(source_states) -> dict:
    """{source: registry reason} for every source in `source_states` that has a facet (#3516).

    Only PAUSED / LAG-BY-DESIGN sources appear: a live source's absence needs no caveat, and
    emitting an empty string for one would invite a coach to narrate it. The strings are the
    registry's `method` facet verbatim — the ADR reference and the cadence come from the one
    place they are maintained.
    """
    try:
        from ingestion.source_registry import availability_facet
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for src in source_states or {}:
        caveat = availability_facet(src)["caveat"]
        if caveat:
            out[src] = caveat
    return out


def clinical_parts(table) -> list:
    """The shared-prompt part for the owner clinical record: `[block]`, or `[]` when there is
    none or anything fails. Published form — an observatory analysis can reach a public page."""
    try:
        from health.clinical_facts import clinical_context_block

        block = clinical_context_block(table, published=True)
    except Exception:  # noqa: BLE001 — a weekly cron is never load-bearing on this read
        return []
    return [block] if block else []


def averages_window_block(data) -> str:
    """#5458: the prompt rider that names the window of an expert's `avg_*` figures; "" without `averages_since`.

    The 2026-10-31 run held the sleep read on "your 8.2-hour average" with no window. 8.2 is the context's own
    `avg_sleep_hours`, but the context never said what it averages over: `period` reads "experiment days 1-N" while the
    pack averages only the rows since `d30`. The gate is right to refuse an average with no window in its sentence
    (owner ruling 8, #4343; `coach.reader_checks._WINDOW_RE`); the model was never told the window. "since <Month D>"
    is the form both the window rule and the night-scope gate accept. No year: "September 30, 2026" is a full date,
    which the night-scope gate would read as ONE night and compare the average against that night's reading.
    """
    from common.pacific_time import parse_day_key

    since = parse_day_key(str(data.get("averages_since") or "")[:10])
    if since is None:
        return ""
    when = f"{since:%B} {since.day}"
    return f"""
AVERAGES NAME THEIR WINDOW — READ BEFORE CITING ANY:
Every avg_* figure in the data below is an average over the nights since {when}, not one night's reading. A sentence
that cites one names that window in the same sentence ("averaged <value> hours since {when}", "<value> ms on average
since {when}"). An average with no window beside it is refused.
""" + hrv_divergence_block(data)  # #6520: silent unless the pack carries a latest night that has parted from avg_hrv


# ── #6520: the latest night's HRV travels beside the trailing average ─────────────────────────────────────────
# The 2026-12-07 sleep read stated its 30-night HRV average as "your HRV has averaged <avg> ms" with no window,
# in a week whose latest nights ran ~1.4x that average. The average was arithmetically right (it equals the
# computed_metrics `hrv_30d` to the decimal); the sentence was not: it described a state the latest night no longer
# showed, and the coherence sentinel's facts_agreement (which grades any "HRV ... N ms" against the latest night,
# within its own tolerance) flagged it. The pack now carries the latest night, the prompt says when the two have
# parted, and `hrv_agreement_findings` runs that same sentinel check on the draft, so the two cannot disagree.


def _hrv_tolerance() -> float:
    """The sentinel's own HRV tolerance (`coherence_invariants._FACT_PATTERNS`) — read, never restated."""
    from experiment.coherence_invariants import _FACT_PATTERNS

    return float(_FACT_PATTERNS["hrv_ms"][1])


def hrv_latest_night(facts):
    """`{"hrv_ms", "night_of"}` — the latest night's HRV exactly as the authoritative facts block states it — or None."""
    facts = facts or {}
    hrv, night = facts.get("hrv_ms"), str(facts.get("night_of") or "")[:10]
    if hrv is None or not night or facts.get("facts_are_pre_genesis"):
        return None
    try:
        return {"hrv_ms": round(float(hrv), 1), "night_of": night}
    except (TypeError, ValueError):
        return None


def hrv_divergence_block(data) -> str:
    """The rider for a latest night that has parted from `avg_hrv` beyond the sentinel's tolerance; "" otherwise.

    The latest night is a full date ("December 5, 2026") because it IS one night, which the night-scope gate then
    checks against the stored reading. The average keeps "since <Month D>" with no year (`averages_window_block`), and
    the two go in separate sentences: a sentence holding both would hand the average to the named night's check."""
    from common.pacific_time import parse_day_key

    latest, avg = data.get("hrv_latest_night") or {}, data.get("avg_hrv")
    night, since = parse_day_key(str(latest.get("night_of") or "")[:10]), parse_day_key(str(data.get("averages_since") or "")[:10])
    try:
        cur, avg = float(latest["hrv_ms"]), float(avg)
    except (KeyError, TypeError, ValueError):
        return ""
    if night is None or since is None or cur <= 0 or abs(avg - cur) <= cur * _hrv_tolerance():
        return ""
    when, on = f"{since:%B} {since.day}", f"{night:%B} {night.day}, {night.year}"
    side = "above" if cur > avg else "below"
    return f"""
HRV — THE LATEST NIGHT HAS PARTED FROM THE AVERAGE (READ BEFORE CITING HRV):
avg_hrv ({avg:g} ms) is the average over the nights since {when}. The latest night, {on}, read {cur:g} ms, well {side}
that average, so the average alone no longer describes his HRV. If you cite HRV at all, state the latest night in its
own sentence with its date ("HRV read {cur:g} ms on the night of {on}"). If you also cite the average, give it a sentence
of its own with its window ("{avg:g} ms on average since {when}"). An HRV figure stated without the latest night is refused.
"""


def hrv_agreement_findings(text, facts) -> list:
    """#6520: the coherence sentinel's facts_agreement HRV check, run on an expert draft before it is cached.

    Same function, same tolerance, same "the latest night cited anywhere grounds the draft" rule — so a weekly expert
    record the gate passed cannot be the sentinel's HRV offender. Only the value class: HRV quoted in bpm is
    `grounding_findings`' own check already."""
    hrv = (facts or {}).get("hrv_ms")
    if hrv is None or not (text or "").strip():
        return []
    import re

    from experiment.coherence_invariants import check_facts_agreement

    night = str((facts or {}).get("night_of") or "")[:10] or "the latest night"
    out = []
    for off in check_facts_agreement([text], {"hrv_ms": hrv}, surfaces=["draft"]).offenders:
        if "'hrv_ms'" not in off:
            continue
        cited = (re.search(r"cited ([\d.]+)", off) or [None, "?"])[1]
        out.append(
            {
                "type": "hrv_latest_night_missing",
                "claimed": cited,
                "detail": (
                    f"the draft states HRV {cited} ms, more than {_hrv_tolerance():.0%} away from the latest night "
                    f"({float(hrv):g} ms, the night of {night}), and never states the latest night. State the latest "
                    f"night's {float(hrv):g} ms with its date in a sentence of its own, and name any average's window in its sentence"
                ),
            }
        )
    return out
