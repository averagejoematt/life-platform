"""narrative_cadence.py — the long per-coach narratives are written twice a week (#4589).

THE DECISION
  The owner-approved platform plan (2026-10-03, decision 4) cut "long daily coach
  narratives" to twice a week. Those are the seven 300-450-word per-coach reads the daily
  brief writes through the Coach Intelligence pipeline (`ai_calls._run_coach_v2_pipeline`:
  computation engine -> coach-narrative-orchestrator (Haiku) -> Sonnet generation ->
  coach-quality-gate -> coach-state-updater), plus the coach-ensemble-digest fan-out that
  summarises them. Measured cost, 2026-09-04..10-03 (`LifePlatform/AI::EstimatedCostUSD`
  by `LambdaFunction`, and the daily-brief's one-minute series split at the
  "Ensemble digest invoked" log line): ~0.54 USD/day inside daily-brief, plus
  orchestrator 0.24, quality gate 0.08, state updater 0.08, ensemble digest 0.06 — about
  1.00 USD/day, ~30 USD/month, the largest recurring AI line after the brief itself.

WHY THIS IS A CODE CADENCE AND NOT A CRON
  The narratives have no schedule of their own: they are a stage inside the daily-brief
  Lambda, whose EventBridge cron (`email_stack.py`, 17:00 UTC) must stay daily — the brief
  is "protect longest" (ADR-125). So the cadence lives here, read by BOTH the producer
  (daily-brief) and every consumer that would otherwise expect a row each day (the
  ENSEMBLE#digest dead-man, the coherence sentinel's freshness floor). One constant, two
  sides — a dead-man that read a different cadence than the producer would page on every
  off day.

THE TWO DAYS — MONDAY AND THURSDAY (Pacific calendar day of the brief run; 17:00 UTC is
10:00 PT, the same calendar day in both frames)
  * Monday opens the week next to Monday's bet and the Monday Panel episode
    (coach-panel-podcast runs MON,WED 18:00 UTC, an hour after the brief), so the episode
    that starts the week reads a same-morning narrative.
  * Thursday is the most even split of the remaining week: the gaps are 3 days
    (Mon -> Thu) and 4 days (Thu -> Mon). The oldest read a reader can meet is 4 days,
    inside the coaching door's 7-day "off the first screen" bound (READ_OFF_FIRST_SCREEN_DAYS
    in site/assets/js/coach_today.js), and every read is already served with its own
    written-day stamp and a ">48 h old" banner.

WHAT AN OFF DAY DOES
  No long narrative is generated and nothing is backfilled; the ensemble digest is not
  fanned out (it summarises the coaches' new outputs; there are none). Nothing is HELD
  either — a hold (#966) means a gate judged a draft unpublishable, and no gate judged
  anything — so the brief's short daily pieces run exactly as on a day the v2 pipeline
  returned nothing: the legacy 2-4-sentence training/nutrition note, the head coach's
  lead read (#4188), the Board of Directors line, the journal coach and the TL;DR.

MODES (#6748)
  The operating profile (`ai/operating_profile.py`) can write the narratives on Mondays only
  (`weekly`) or not at all (`consolidated`, `on_demand`, `off`, or a switch that stops them).
  Absent, unreadable or invalid, it answers `full`: the two days above, every day. Each
  predicate here answers for the day it is ASKED about, with the mode in force on that day, so
  a monitor judging last Thursday never judges it by today's mode.

  A pause is reversible and `RETIRED_ON` is not: nothing in a mode sets, reads as, or implies
  the one-way stop. Nothing is queued while paused. After one, the next narrative day writes
  for its own date; until it has come, the coaches are `standing_down`, and consumers treat
  those days like the pause they belong to.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Iterable, Optional

from common.pacific_time import parse_day_key  # THE calendar-day parse (#3741/#3609)

logger = logging.getLogger(__name__)

# date.weekday(): Monday == 0 ... Sunday == 6.
NARRATIVE_WEEKDAYS = (0, 3)  # Monday, Thursday
_WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

#: #6408: the day the long per-coach narratives stop for good (Pacific YYYY-MM-DD), or None while they run. ONE
#: constant read by the producer (``is_narrative_day`` -> the brief's v2 loop and the ensemble fan-out) and by every
#: consumer that expects a narrative row (the ENSEMBLE#digest dead-man, the evaluator's GradableShare composition
#: gauge), so no dead-man pages for a narrative that was retired on purpose. Set ONLY by the narrative-retirement
#: change, after the structured prediction method (method 2) has filed and resolved live (the #6408 cut-over runbook).
RETIRED_ON: Optional[str] = None

# What `fan_out_ensemble` reports when an off day skipped the fan-out.
OFF_CADENCE_REASON = "off_cadence"
# What a job of this key reports on a paused day (#6748). Never `narratives_retired`: a pause ends.
PAUSED_REASON = "narratives_paused"


def _as_date(day) -> date:
    if isinstance(day, date):
        return day
    parsed = parse_day_key(str(day)[:10])
    if parsed is None:
        raise ValueError(f"not a YYYY-MM-DD day: {day!r}")
    return parsed


def retired(day, retired_on: Optional[str] = None) -> bool:
    """True on and after ``RETIRED_ON`` (#6408): the narratives have stopped for good. False while it is None."""
    when = RETIRED_ON if retired_on is None else retired_on
    return bool(when) and _as_date(day) >= _as_date(when)


def in_force(ask, plainly, fallback):
    """``ask(reader, state)`` for the operating profile's state now. If that raises, the same for the last state this
    process held, then ``plainly(state)``, which reads that state's own fields with no help from the reader: a fault must
    not lift a stop that is already held. Only if all three raise is it ``fallback``, which is today's behaviour."""
    from ai import operating_profile as reader

    tries = (lambda: ask(reader, reader.state()), lambda: ask(reader, reader.held()), lambda: plainly(reader.held()))
    for attempt in tries:
        try:
            return attempt()
        except Exception as e:  # noqa: BLE001 — no fault in the reader may take the brief, a page or a monitor down
            logger.error("[coach-cadence] the operating profile reader failed (%s: %s)", type(e).__name__, e)
    return fallback


def _mode(day):
    """The narrative mode in force on `day`; today's when None."""
    from ai import operating_profile_catalogue as cat
    from common import pacific_time

    key = pacific_time.pacific_today() if day is None else _as_date(day).isoformat()
    return in_force(
        lambda reader, state: reader.narrative_mode_in(state, key),
        lambda state: cat.NARRATIVE_MODES[state.scheduled_narratives[-1][1]],
        cat.NARRATIVE_MODES[cat.FULL_MODE],
    )


def _pauses() -> tuple:
    return in_force(lambda reader, state: reader.narrative_pauses_in(state), lambda _state: (), ())


def _weekdays(day=None) -> tuple:
    """The weekdays narratives are written on in the mode in force on `day` (today when omitted); `()` while paused.
    The Full days are ``NARRATIVE_WEEKDAYS`` itself, so this constant stays the one definition of them."""
    from ai import operating_profile_catalogue as cat

    mode = _mode(day)
    return NARRATIVE_WEEKDAYS if mode == cat.NARRATIVE_MODES[cat.FULL_MODE] else mode.weekdays


def paused(day) -> bool:
    """True when the mode in force on `day` writes no scheduled narrative. Reversible; never ``retired``."""
    return _mode(day).paused


def last_paused_day(day) -> Optional[str]:
    """The newest paused day on or before `day` (YYYY-MM-DD), or None when no pause is on record."""
    key = _as_date(day).isoformat()
    return max((min(last or key, key) for first, last in _pauses() if first <= key), default=None)


def paused_since(day) -> str:
    """The first day of the pause `day` is in; "" when it is in none or its start is not on record."""
    key = _as_date(day).isoformat()
    return next((first for first, last in _pauses() if first <= key <= (last or key)), "")


def standing_down(day) -> bool:
    """True on a paused day, and on the days after a pause until its first narrative day. No coach has written since
    the pause on any of them, so none counts against a coach, an ask or a monitor."""
    if paused(day):
        return True
    last = last_paused_day(day)
    if last is None:
        return False
    d, resumed = _as_date(day), _as_date(last) + timedelta(days=1)
    return not any(is_narrative_day(resumed + timedelta(days=i)) for i in range(min((d - resumed).days + 1, 7)))


def skip_while_paused(day, logger, job: str) -> Optional[dict]:
    """The result a job of this key returns on a paused day, before it reads or calls anything; None on any other day.
    A normal return: nothing retries, and nothing reaches a dead-letter queue."""
    if not paused(day):
        return None
    key = _as_date(day).isoformat()
    logger.info(f"[coach-cadence] {job} skipped on {key}: the coach narratives are paused (since {paused_since(day) or 'unrecorded'})")
    return {"statusCode": 200, "skipped": PAUSED_REASON, "since": paused_since(day), "day": key}


def is_narrative_day(day) -> bool:
    """True when the long per-coach narratives are written on `day` (YYYY-MM-DD or date). Never on or after
    ``RETIRED_ON``, never on a paused day."""
    return _as_date(day).weekday() in _weekdays(day) and not retired(day)


def _nearest(day, step: int, first: int) -> Optional[date]:
    """The nearest day to `day` in direction `step` that its own mode makes a narrative day; None inside a pause."""
    d = _as_date(day)
    for i in range(first, first + 7):
        cand = d + timedelta(days=step * i)
        if cand.weekday() in _weekdays(cand):
            return cand
    return None


def last_narrative_day(day) -> Optional[date]:
    """The most recent narrative day on or before `day`; None when the week to it holds none (a pause)."""
    return _nearest(day, -1, 0)


def next_narrative_day(day) -> Optional[date]:
    """The first narrative day strictly after `day`; None when the week after it holds none (a pause)."""
    return _nearest(day, 1, 1)


def max_gap_days() -> int:
    """The longest a written narrative can be the newest one (4 for Monday/Thursday, 7 for Mondays only). A pause has
    no cadence of its own, so it answers with the Full one: the days before it are still judged on that horizon."""
    days = sorted(set(_weekdays() or NARRATIVE_WEEKDAYS))
    if not days:
        raise ValueError("NARRATIVE_WEEKDAYS is empty")
    gaps = [(days[(i + 1) % len(days)] - days[i]) % 7 or 7 for i in range(len(days))]
    return max(gaps)


def describe() -> str:
    """'Monday and Thursday' — the cadence in words, for logs and reader copy. "on no day" while paused."""
    names = [_WEEKDAY_NAMES[i] for i in sorted(set(_weekdays()))]
    if not names:
        return "on no day"
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def skip_line(day) -> str:
    """The one log line an off day writes — names the cadence, the last and next run."""
    d = _as_date(day)
    if paused(d):
        return (
            f"[coach-cadence] {d.isoformat()}: the long per-coach narratives are paused (since {paused_since(d) or 'unrecorded'}, "
            "#6748). No orchestrator/Sonnet/quality-gate call and no ensemble fan-out; the short daily pieces run as usual."
        )
    last, following = last_narrative_day(d), next_narrative_day(d)
    return (
        f"[coach-cadence] {d.isoformat()} ({_WEEKDAY_NAMES[d.weekday()]}) is not a narrative day — the long per-coach "
        f"narratives are written {describe()} (#4589). Last written {last.isoformat() if last else 'before a pause'}, next "
        f"{following.isoformat() if following else 'not scheduled'}. No orchestrator/Sonnet/quality-gate call and no ensemble fan-out today; "
        "the short daily pieces (training/nutrition note, lead read, BoD, journal, TL;DR) run as usual."
    )


def plan(day, roster: Iterable[tuple]) -> tuple:
    """(roster_to_run, held_domains) for the brief's v2 loop on `day`.

    On a narrative day the whole roster runs; on an off day nothing does. `held_domains`
    starts empty either way — the loop adds a domain only when a gate actually holds its
    draft (#966). An off day is not a hold: no gate judged anything.
    """
    roster = list(roster)
    return (roster if is_narrative_day(day) else []), set()


def fan_out_ensemble(lambda_client_factory, persist: bool, day: str, ran_roster: bool, logger) -> Optional[str]:
    """The async coach-ensemble-digest kick-off, gated on persist (#2255) and cadence.

    Returns what happened ("dry_run" | "off_cadence" | "invoked" | "failed") so a test can
    read the decision without a log scrape. Never raises — the fan-out is non-blocking.
    """
    if not persist:
        logger.info("[DRY_RUN] skipping the async coach-ensemble-digest invoke")
        return "dry_run"
    if not ran_roster:
        logger.info(f"[coach-cadence] ensemble digest not fanned out on {day}: no coach narratives were written today (#4589)")
        return OFF_CADENCE_REASON
    try:
        import json

        lambda_client_factory("lambda", region_name="us-west-2").invoke(
            FunctionName="coach-ensemble-digest",
            InvocationType="Event",
            Payload=json.dumps({"cycle_date": day}).encode(),
        )
        logger.info("Ensemble digest invoked (async)")
        return "invoked"
    except Exception as e:  # noqa: BLE001 — non-blocking by design
        logger.warning(f"Ensemble digest invoke failed (non-blocking): {e}")
        return "failed"
