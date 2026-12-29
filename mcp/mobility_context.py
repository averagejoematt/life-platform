"""mcp/mobility_context.py — reads the lifting and cardio record for one stretching plan. Reads only; owner-only answers.

Each part may fail alone: the session is planned without it and the plan says what was missing, never that it was clear.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from common.pacific_time import shift_day_key
from training import fresh_pain, muscle_volume
from training.training_notes_pain import safe_flag

logger = logging.getLogger("mobility_context")


_USUAL_DAYS = 26


@dataclass(frozen=True)
class Context:
    workouts: list[dict[str, Any]] = field(default_factory=list)
    open_pain: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)  # lift -> {date, text}
    cardio: Optional[Mapping[str, Any]] = None  # walking and cycling, the last two days
    usual_cardio: Optional[Mapping[str, Any]] = None  # and the weeks before them
    problems: tuple[str, ...] = ()


def read(day: str) -> Context:
    from mcp import core, shared_quantities

    problems: list[str] = []
    workouts: list[dict[str, Any]] = []
    try:
        rows = core.query_source_range("hevy", shift_day_key(day, -fresh_pain.LOOKBACK_DAYS), day)
        workouts = muscle_volume.normalize_hevy_items(rows)
    except Exception as e:  # noqa: BLE001 — a plan without the lifting record is still a plan, and says so
        logger.warning("lifting not read: %s", type(e).__name__)
        problems.append("The lifting record could not be read, so pain in workout notes is not known")
    recent = usual = None
    try:  # one definition for both sides of the comparison
        recent = shared_quantities.walking_layer(day, days=2, through_day_in_progress=True)
        if recent:
            usual = shared_quantities.walking_layer(shift_day_key(recent["window"]["start"], -1), days=_USUAL_DAYS)
    except Exception as e:  # noqa: BLE001
        logger.warning("cardio not read: %s", type(e).__name__)
    open_pain, unsure = _pain(workouts, day)
    if unsure:
        problems.append("Some workout notes about pain could not be settled; ask him before stretching that area")
    return Context(workouts, open_pain, recent, usual, tuple(problems))


def _pain(workouts: list[dict[str, Any]], day: str) -> tuple[dict[str, Any], bool]:
    """The pain notes still open, as the lifting engine sees them: its classifier, its window and his dismissals. Where its
    own read did not run or failed, the workout's words are classed directly and no dismissal is assumed."""
    fresh = fresh_pain.read(workouts, day)
    found = dict(fresh["open"])
    unread = set(fresh["unread"])
    whole = fresh["state"] == fresh_pain.NOT_READ or fresh["unread_all"]
    unsure = bool(fresh["review"])
    for w in sorted(workouts, key=lambda w: str(w.get("date") or "")):
        for ex in w["exercises"]:
            tid = str(ex.get("template_id") or "").upper()
            if ex.get("notes") and (whole or tid in unread):
                _, pain, review = safe_flag({"note_raw": ex["notes"]}, None, [])
                unsure = unsure or bool(review)
                if pain:
                    found[tid or ex["name"]] = {"date": str(w["date"])[:10], "text": ex["notes"]}
    return found, unsure
