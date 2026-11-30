"""Synthetic import stamps for MacroFactor food-row fixtures (#6401).

Owner ruling 2026-11-29: a food row with no import stamp is of UNKNOWN completeness and is not counted as a complete
day (`health.nutrition_logging.day_basis` -> `unknown`). The writer stamps every stored row (`ingested_at`), so a
fixture that stands for a stored, whole day carries a stamp too. `after_day` gives the stamp an export made after the
row's day ended would leave: noon UTC on the next calendar day, which is the next morning in Pacific time.

Every value here is synthetic.
"""

from __future__ import annotations

from datetime import date, timedelta

INGESTED_AT = "ingested_at"


def after_day(day) -> str:
    """The synthetic `ingested_at` of an export that saw the whole of `day` (YYYY-MM-DD, or a date)."""
    d = day if isinstance(day, date) else date.fromisoformat(str(day)[:10])
    return f"{(d + timedelta(days=1)).isoformat()}T12:00:00Z"


def stamped(row: dict, day=None) -> dict:
    """`row` with an `ingested_at` stamp after its own day, unless it already carries one. The day is `day`, else the
    row's `date`, else its `sk` (`DATE#YYYY-MM-DD`)."""
    if not isinstance(row, dict) or row.get(INGESTED_AT):
        return row
    d = day or row.get("date") or str(row.get("sk") or "").replace("DATE#", "")
    try:
        return {**row, INGESTED_AT: after_day(d)}
    except ValueError:
        return row
