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

A PAUSE IS NOT THE STOP (#6748). The operating profile can pause the narratives, and a pause ends. ``repointed()``
never reads it. ``reads_weekly_brief(day)`` and ``stand_in`` are what a pause adds: a week-bounded reader takes the
brief of its week, and a "latest read" takes the newer of the last narrative and the brief, each under its own date.
The last narrative therefore stays readable until something newer exists, and a narrative asked for during a pause is
shown. Both answer "no" whenever no pause is on record. Coach asks are untouched by either.

THE ASK CLOSE-OUT is not here: ``deploy/close_coach_asks_6395.py`` runs it once at the flip, so no Lambda that reads a
brief also reaches the grader's writer (or its metric namespace).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Optional

logger = logging.getLogger(__name__)

SOURCE = "weekly_public_brief"
WEEK_DAYS = 7


def repointed() -> bool:
    """True only when the stage 0 switch reads exactly True (``outbound_trial.is_live``)."""
    from common import outbound_trial as OT

    return OT.is_live(OT.NARRATIVE_CONSUMERS_REPOINTED)


def reads_weekly_brief(day: str) -> bool:
    """True when a week-bounded reader working on ``day`` reads the brief: after the stop, or while the narratives are
    paused and until the first one after the pause (``narrative_cadence.standing_down``)."""
    from coach import narrative_cadence

    return repointed() or narrative_cadence.standing_down(day)


def _written(row: dict):
    """The instant a narrative row or a brief read was written; the start of its ``sk`` day when it carries no stamp."""
    from common.pacific_time import anchor_day_key, parse_iso_utc

    stamped = parse_iso_utc(row.get("created_at") or row.get("generated_at"))
    return stamped or anchor_day_key(str(row.get("sk") or "").split("#")[1][:10], "coach")


def stand_in(
    table: Any,
    coach_id: str,
    narrative: Optional[dict],
    *,
    start: Optional[str] = None,
    end: Optional[str] = None,
    gated: bool = False,
) -> Optional[dict]:
    """The coach's brief, as a read, when a pause has left ``narrative`` behind it; else None and ``narrative`` stands.

    ``narrative`` is the newest row the caller would have used, or None. A narrative written after the last pause is
    never replaced, and neither is one newer than the brief. ``[start, end]`` bounds both, as in ``newest``."""
    from common.pacific_time import pacific_today

    from coach import narrative_cadence

    last = narrative_cadence.last_paused_day(min(end, pacific_today()) if end else pacific_today())
    if last is None or (start and last < start):
        return None
    if narrative and str(narrative.get("sk") or "").split("#")[1][:10] > last:
        return None
    read = latest_read(table, coach_id, start=start, end=end, gated=gated)
    if read is None or (narrative and _written(read) <= _written(narrative)):
        return None
    return read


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
