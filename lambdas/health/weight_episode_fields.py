"""weight_episode_fields.py — how a reader may present a stored weight episode (#6407).

THE LIMITATION (owner ruling 2026-11-29). `episode-detect` records the end of a loss episode only once
the smoothed weight has risen `MIN_SWING_LB` off its low. Every completed loss episode was therefore
followed by a rise by construction, and three stored fields say less than their names suggest:

  * `regain_180d_lb` — the largest rise in the window after the low. The window is
    `REGAIN_WINDOW_DAYS` (200) days, not 180: the name is wrong and is kept only so stored rows and
    older readers stay readable. The correctly named pair is `regain_in_window_lb` +
    `regain_window_days`, written beside it from now on and derived here for rows that predate it.
  * `outcome` (`held` | `reversed`) — a cut of that same rise against a third of the loss. It is not
    an independently observed maintenance outcome and must not be presented as one.
  * `confidence` — the one value `low` on every row. A fixed placeholder, not an assessment of any
    one episode's reliability.

So a count of "episodes followed by a regain" can never be fewer than all of them, and is not evidence
about sustainability or future risk. A maintenance analysis worth the name must define its observation
points independently of the later rise and account for sparse weigh-ins and overlapping periods; none
exists here yet, and this module does not attempt one.

THE RULE FOR READERS. A reader that shows an episode passes the row through `for_display`, which
drops `outcome`, `confidence` and the misnamed field and carries the renamed pair with
`regain_basis`. A view that shows any of it also carries `OUTCOME_QUALIFIER`.
`tests/test_weight_episode_fields_6407.py` holds that no module outside the writer and this one names
the regain fields. Pure: no AWS, no clock.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

#: The days after an episode's low over which the rise is measured (`episode-detect`'s
#: `OUTCOME_LOOKAHEAD_DAYS`; a test pins the two together).
REGAIN_WINDOW_DAYS = 200
#: The stored name, kept readable. It says 180 and has always been computed over `REGAIN_WINDOW_DAYS`.
LEGACY_REGAIN_FIELD = "regain_180d_lb"
REGAIN_FIELD = "regain_in_window_lb"
REGAIN_WINDOW_FIELD = "regain_window_days"
OUTCOME_FIELD = "outcome"
CONFIDENCE_FIELD = "confidence"
REGAIN_BASIS = "part_of_the_episode_definition"

OUTCOME_QUALIFIER = (
    "Regain is part of how an episode's end is defined here; it is not a separate observation. An episode is recorded "
    "as ended only once weight has risen off its low, so every completed episode shows a rise and no count of them is "
    "evidence about maintenance or future risk."
)
CONFIDENCE_QUALIFIER = "The stored per-episode confidence is one fixed value on every row: a placeholder, not a rating of any episode."


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def regain_in_window(row: Mapping[str, Any]) -> tuple[Optional[float], int]:
    """`(rise in lb, window in days)` for a stored loss episode: the correctly named field when the
    row has it, else the misnamed one it was always written under. `(None, days)` when neither is."""
    value = _num(row.get(REGAIN_FIELD))
    if value is None:
        value = _num(row.get(LEGACY_REGAIN_FIELD))
    days = _num(row.get(REGAIN_WINDOW_FIELD))
    return value, int(days) if days else REGAIN_WINDOW_DAYS


def stored_fields(regain_lb: Any) -> dict:
    """The correctly named pair the writer stores beside the legacy field (additive; nothing is renamed)."""
    value = _num(regain_lb)
    return {} if value is None else {REGAIN_FIELD: value, REGAIN_WINDOW_FIELD: REGAIN_WINDOW_DAYS}


def for_display(row: Mapping[str, Any]) -> dict:
    """The row as a reader may show it: no `outcome`, no `confidence`, no misnamed field; the rise
    under its real window and marked as part of the definition."""
    out = {
        k: v for k, v in row.items() if k not in (OUTCOME_FIELD, CONFIDENCE_FIELD, LEGACY_REGAIN_FIELD, REGAIN_FIELD, REGAIN_WINDOW_FIELD)
    }
    value, days = regain_in_window(row)
    if value is not None:
        out[REGAIN_FIELD], out[REGAIN_WINDOW_FIELD], out["regain_basis"] = value, days, REGAIN_BASIS
    return out
