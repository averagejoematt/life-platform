"""coach/narrative_stop.py — what the twice-weekly narratives' readers read once the narratives stop (#6395 stage 1).

THE RULING (owner, 2026-12-12, on stage 0, PR #6634). After the stop, every consumer that still reads the last
per-coach narrative reads the WEEKLY PUBLIC BRIEF instead: the coach "latest read" routes (``/api/coach_analysis``, the
per-coach read on ``/api/coaching-dashboard``), the recap cards' coach line, the moves sheet's coach positions and the
chronicle's coach entry. The Panel podcast reads it too, WEEK-BOUNDED. Coach asks still open at the stop are closed
out with a note ("narratives retired"); anything that still needs the owner surfaces through owner actions.

BUILT DARK. ``repointed()`` is the stage 0 line, ``outbound_trial.DARK[NARRATIVE_CONSUMERS_REPOINTED]``, committed
False and live only on exactly True. It flips together with the stop itself (``narrative_cadence.RETIRED_ON``), never
before. While it is False no consumer calls anything else in this module, so each one's output is what it was.
This module is the switch's ONE reader outside the senders and the sentinel; the consumers ask it.

THE STORE AND ITS READER. ``COACH#<id> / PUBLIC_BRIEF#<cycle>`` (``coach.public_brief``), written each Monday by
``coach-history-summarizer``, which keeps running after the stop. It is read through the producer's own reader
(``public_brief._query_briefs``: paged, phase-filtered), and only the brief row itself counts
(``public_brief_policy.is_brief_sk``), never its evidence, revision or dispute rows. A cycle is the Monday-to-Sunday
week that opens on the brief's Monday, so a seven-day window ending on any day holds exactly one cycle.

WHAT CROSSES (privacy). A brief is written from publishable inputs only, and its provenance stamp says so; a row is
still used only when that stamp is publishable (``narrative_provenance``) or, behind the site's chokepoint, when it
was not withheld (``gated=True``: the chokepoint strips the stamp and marks a withheld row). From the row only its
words cross: the interpretations (the coach's reading) and the first recommendation, with the brief's dates. Its calls
(classified private while ``public_brief_policy.PUBLICATION_LIVE`` is False), observations, costs, model and
dropped-item counts never do. Nothing from the narrative store (``OUTPUT#``, ``LEARNING#``, ``ENSEMBLE#``) is read.

``as_read`` lays a brief onto the few fields the consumers already read from a narrative row (``public_summary``,
``key_recommendation``, ``created_at``, ``data_through``), so each consumer keeps its own guard and its own shape;
only the row it reads changes. ``derived_from`` names no call: the reading rests on the observation table, never on a
graded call, so a later grade correction cannot make it stale.

THE ASK CLOSE-OUT (``close_open_asks``). Run once at the flip by ``deploy/close_coach_asks_6395.py``; never
scheduled. See that function.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

SOURCE = "weekly_public_brief"
#: The note a closed ask carries (owner ruling 2026-12-12, ruling 4).
CLOSE_NOTE = "narratives retired"
CLOSE_ALGO = "narrative_stop/6395"
WEEK_DAYS = 7


def repointed() -> bool:
    """True only when the stage 0 switch reads exactly True (``outbound_trial.is_live``)."""
    from common import outbound_trial as OT

    return OT.is_live(OT.NARRATIVE_CONSUMERS_REPOINTED)


def week_start(day: str) -> str:
    """The first day of the seven-day window that ends on ``day`` (YYYY-MM-DD)."""
    from common.pacific_time import parse_day_key

    d = parse_day_key(str(day)[:10])
    if d is None:
        raise ValueError(f"not a YYYY-MM-DD day: {day!r}")
    return (d - timedelta(days=WEEK_DAYS - 1)).isoformat()


def _cycle(row: dict) -> str:
    from common import public_brief_policy as POL

    return str(row.get("brief_cycle") or str(row.get("sk") or "")[len(POL.BRIEF_SK_PREFIX) :])[:10]


def usable(row: Any, *, gated: bool = False) -> bool:
    """A brief row itself whose provenance is publishable (or, ``gated``, which the site's chokepoint did not withhold)."""
    from common import narrative_provenance as NP, public_brief_policy as POL

    if not isinstance(row, dict) or not POL.is_brief_sk(row.get("sk")):
        return False
    if gated:
        from web.narrative_publication import is_withheld

        return not is_withheld(row)
    return NP.is_publishable(row)


def newest(table: Any, coach_id: str, *, start: Optional[str] = None, end: Optional[str] = None, gated: bool = False) -> Optional[dict]:
    """The coach's newest usable brief whose cycle lies in ``[start, end]`` (either bound optional), or None.

    A read error propagates: each consumer keeps its own failure handling."""
    from coach.public_brief import _query_briefs

    rows = [r for r in _query_briefs(table, coach_id) if usable(r, gated=gated)]
    rows = [r for r in rows if (start is None or _cycle(r) >= start) and (end is None or _cycle(r) <= end)]
    return max(rows, key=_cycle) if rows else None


def reading(brief: dict) -> str:
    """The coach's reading: the brief's interpretations, in order, as one text."""
    texts = [str((i or {}).get("text") or "").strip() for i in (brief or {}).get("interpretations") or [] if isinstance(i, dict)]
    return " ".join(t for t in texts if t)


def first_recommendation(brief: dict) -> Optional[str]:
    for r in (brief or {}).get("recommendations") or []:
        text = str((r or {}).get("text") or "").strip() if isinstance(r, dict) else ""
        if text:
            return text
    return None


def as_read(brief: Optional[dict]) -> Optional[dict]:
    """The brief laid onto the fields a narrative read's consumers use, or None. Nothing else of the row crosses."""
    if not brief:
        return None
    generated_at = brief.get("generated_at")
    out: dict = {
        "pk": brief.get("pk"),
        "sk": brief.get("sk"),
        "coach_id": brief.get("coach_id"),
        "brief_cycle": _cycle(brief),
        "public_summary": reading(brief),
        "key_recommendation": first_recommendation(brief),
        "themes": [],
        "created_at": generated_at,
        "generated_at": generated_at,
        "data_through": brief.get("data_through"),
        "derived_from": {"as_of": generated_at, "predictions": []},
        "read_source": SOURCE,
    }
    if "provenance" in brief:
        out["provenance"] = brief["provenance"]  # a line built on it inherits its sources (owner ruling 2026-11-03)
    return out


def latest_read(
    table: Any, coach_id: str, *, start: Optional[str] = None, end: Optional[str] = None, gated: bool = False
) -> Optional[dict]:
    """``as_read`` of ``newest``: the coach's newest brief, as a read, or None."""
    return as_read(newest(table, coach_id, start=start, end=end, gated=gated))


def panel_read(table: Any, coach_id: str, until: str) -> Optional[dict]:
    """The Panel's co-host material: the brief of the episode's own week (the seven days ending ``until``), never an
    older one. ``{"summary", "themes"}`` like the narrative read it replaces, or None. Fail-soft, like that read."""
    try:
        read = latest_read(table, coach_id, start=week_start(until), end=str(until)[:10])
    except Exception as e:  # noqa: BLE001 — no material is the Panel's honest state
        logger.warning("[narrative_stop] panel brief read %s failed: %s", coach_id, e)
        return None
    summary = (read or {}).get("public_summary")
    return {"summary": summary, "themes": []} if summary else None


# ── the ask close-out ───────────────────────────────────────────────────────────────────────
def _machine_checked(ask: dict) -> bool:
    check = ask.get("action_check")
    return isinstance(check, dict) and bool(check.get("metric")) and bool(check.get("direction"))


def open_asks(table: Any, coach_ids: list) -> tuple:
    """``(to_close, left_to_grader)`` — the coach asks still open (grader status ``pending``), read by the grader's own
    reader (``commitment_grading.fetch_pending``: every partition, cross-phase).

    ``to_close``: no machine check. Only a coach's follow-up in a narrative could resolve one, and none will come.
    ``left_to_grader``: a machine check. The grader still decides it from the recorded data; the narratives play no
    part in that, so it is not closed."""
    from common.numeric import decimals_to_float
    from experiment.phase_filter import with_phase_filter

    from coach import commitment_grading as CG

    pending, _corpus = CG.fetch_pending(table, coach_ids, with_phase_filter, decimals_to_float, logger)
    to_close = [a for a in pending if not _machine_checked(a)]
    return to_close, [a for a in pending if _machine_checked(a)]


def close_open_asks(table: Any, coach_ids: list, today: str, *, apply: bool, log: Callable[[str], Any] = print) -> dict:
    """Close every open ask with no machine check, with the note ``CLOSE_NOTE`` (owner ruling 2026-12-12, ruling 4).

    Through the grader's own writer (``commitment_grading.write_status``): status ``unresolved`` — the grader's word
    for an ask no follow-up resolved — dated ``today``, ``outcome_notes`` carrying the note. It never touches his
    answers to the asks (the owner tool's own family), a prediction or a narrative row.

    Refuses unless the switch is live AND the narratives have stopped on or before ``today``. Idempotent: it selects
    pending asks only and a closed ask is no longer pending, so a second run finds nothing and writes nothing."""
    from coach import commitment_grading as CG, narrative_cadence

    if not repointed():
        raise RuntimeError("refused: outbound_trial.DARK[NARRATIVE_CONSUMERS_REPOINTED] is not True")
    if not narrative_cadence.RETIRED_ON or not narrative_cadence.retired(today):
        raise RuntimeError(
            f"refused: the narratives have not stopped by {today} (narrative_cadence.RETIRED_ON={narrative_cadence.RETIRED_ON!r})"
        )
    to_close, left = open_asks(table, coach_ids)
    for ask in to_close:
        log(f"{'close' if apply else 'would close'} {ask.get('pk')} {ask.get('sk')}")
        if apply:
            CG.write_status(table, ask, CG.STATUS_UNRESOLVED, CLOSE_NOTE, today, CLOSE_ALGO, logger)
    log(f"open asks: {len(to_close)} {'closed' if apply else 'to close'}; {len(left)} with a machine check left to the grader")
    return {"closed" if apply else "to_close": len(to_close), "left_to_grader": len(left), "applied": bool(apply)}
