"""training/layoff_tiers.py — THE one layoff ladder (#6502, owner ruling 2026-12-02) and the OD1 load tiers inside it (#4503).

THE LADDER (owner ruling 2026-12-02 on #6461 — "one ladder everywhere, 10 / 21 / 90 days"):

    under 10 days   normal — a week off is just a week off;
    10–20 days      the same load at RPE <= 8, no new patterns;
    21–89 days      the re-entry session, about 10 % lighter;
    90+ days        the long-layoff ramp (OD1).

The numbers live in ONE place, the charter's `layoff_ladder` block (`config/training_charter.json`, read through
`training_charter.charter_value`), and this module is their one reader: `rung`, `od1_tier`, `offers_re_entry`,
`is_long_layoff`, `reentry_load_kg`, `exposure_caps`. `live_settings` names the same block by path (its `layoff_days`,
`long_layoff_days`, `long_layoff_pct` and `first_back_rpe` rows hold no number of their own). The 7-day re-entry trigger
(the training_week key) is retired; nothing reads it. An unreadable ladder raises (`ladder`) — a layoff
line is never invented. Pinned by tests/test_one_layoff_ladder_6502.py, which moves only the charter block and watches every
consumer move.

THE OD1 LOAD TIERS (owner ruling OD1 (A), 2026-09-30, #4503, training program v0.5) are kept as the ladder's internals, on
the ladder's boundaries (they were <= 28 held / 29–90 re-entry / > 90 ramp):

  * HOLD (a gap under `reentry_from_days`: the normal and hold rungs): the #4408 hold, its qualifying sets read from the
    same window (`hold_max_gap_days`).
  * RE-ENTRY (`reentry_from_days` .. `long_ramp_from_days` - 1): the same RPE-adjusted, slot-aware hold over the window up to
    the long line, at `100 - reentry_lighter_pct` % of the band best, rounded DOWN on the one 5-lb grid
    (`rep_scheme.load_step_kg`); under ~100 lb the grid can step further down, and the row's `pct_of_band_best` says so
    rather than rounding up.
  * RAMP (`long_ramp_from_days`+, or nothing at this band inside the window): the week's entry ramp (60–65 %), unchanged.

`load_ramp._apply_hold` reads the tier off ONE gap: the larger of the caller's days since the last workout, the record's gap
since the last loaded session (any movement), and THIS movement's gap since its last session at the current bodyweight band
— so a squat last done 40 days ago is a re-entry even if he benched last week.

Exposure caps (RPE <= 7, reps <= 8) are RECORDED on every ramped row for exposures 1–3 after an OBSERVED gap at or past the
long line in this movement's own record (a gap before the start of the loaded history is not observed — it is not counted).
The generator names them in the load cue; it does not rewrite the set shape (the IR `Set` carries no RPE field).
"""

from __future__ import annotations

from typing import Any

LADDER_KEY = "layoff_ladder"
LADDER_KEYS = ("hold_from_days", "reentry_from_days", "long_ramp_from_days", "hold_rpe_max", "reentry_lighter_pct")
EXPOSURE_CAPS = {"exposures": 3, "rpe_max": 7, "reps_max": 8}

RUNG_NORMAL = "normal"
RUNG_HOLD = "hold"
RUNG_REENTRY = "reentry"
RUNG_RAMP = "ramp"

TIER_HOLD = "hold"
TIER_REENTRY = "reentry"
TIER_RAMP = "ramp"

LADDER_RULING = (
    "owner ruling 2026-12-02 (#6461): one layoff ladder — under hold_from_days normal; hold_from_days to reentry_from_days - 1 "
    "the same load at RPE <= hold_rpe_max, no new patterns; reentry_from_days to long_ramp_from_days - 1 the re-entry session "
    "about reentry_lighter_pct % lighter; long_ramp_from_days+ the long-layoff ramp (charter `layoff_ladder`)"
)
OD1_RULING = (
    "owner ruling OD1 (A), 2026-09-30 (#4503), on the ladder of 2026-12-02: under the re-entry line -> held at the RPE-adjusted "
    "load; the re-entry rung -> about 10 % under the band best; the long line and past it / novel-again -> the 60–65 % ramp, "
    "RPE <= 7 and reps <= 8 for exposures 1–3"
)


def ladder() -> dict[str, Any]:
    """The charter's `layoff_ladder` block — THE one source of every layoff line. Read at every call (the charter loader caches
    it, 15 min), never at import. Raises KeyError naming the missing key: a layoff line is never invented."""
    from training.training_charter import charter_value

    got = charter_value(LADDER_KEY)
    missing = [k for k in LADDER_KEYS if not isinstance(got, dict) or got.get(k) is None]
    if missing:
        raise KeyError(f"training charter {LADDER_KEY}: {', '.join(missing)} not found")
    return {k: got[k] for k in LADDER_KEYS}


def hold_from_days() -> int:
    """The first day of the hold rung (a gap this long or longer is a layoff)."""
    return int(ladder()["hold_from_days"])


def reentry_from_days() -> int:
    """The first day of the re-entry rung."""
    return int(ladder()["reentry_from_days"])


def long_ramp_from_days() -> int:
    """The long-layoff line: the first day of the long-layoff ramp."""
    return int(ladder()["long_ramp_from_days"])


def hold_max_gap_days() -> int:
    """The longest gap OD1 still HOLDS at the achieved load (the day before the re-entry rung), and the hold's window."""
    return reentry_from_days() - 1


def reentry_max_gap_days() -> int:
    """The longest gap OD1 re-enters at the lighter load (the day before the long line), and the re-entry best's window."""
    return long_ramp_from_days() - 1


def rung(gap_days: int | None) -> str:
    """The ladder rung for a gap in days: normal | hold | reentry | ramp. None (no gap readable) is normal — an unread gap
    never invents a layoff (the #6461 contract: None = unread, no layoff)."""
    lad = ladder()
    if gap_days is None:
        return RUNG_NORMAL
    g = int(gap_days)
    if g >= int(lad["long_ramp_from_days"]):
        return RUNG_RAMP
    if g >= int(lad["reentry_from_days"]):
        return RUNG_REENTRY
    return RUNG_HOLD if g >= int(lad["hold_from_days"]) else RUNG_NORMAL


def offers_re_entry(days_since_last_workout: int | None) -> bool:
    """The generators' re-entry variant (the easy sibling routine) is offered from the re-entry rung on — a 90+ day return is
    at least as much a re-entry. Under it (a week off, a 10–20 day hold) it is not."""
    return rung(days_since_last_workout) in (RUNG_REENTRY, RUNG_RAMP)


def is_long_layoff(gap_days: int | None) -> bool:
    """True at or past the long line (`long_ramp_from_days`): the OD1 exposure caps, the lift note's layoff return (L14)."""
    return gap_days is not None and rung(gap_days) == RUNG_RAMP


def od1_tier(gap_days: int | None) -> str:
    """The OD1 load tier for a gap in days, on the ladder: under the re-entry line (normal and hold rungs) HOLD, the re-entry
    rung RE-ENTRY, the long line and past it RAMP. None (no gap readable) is the hold tier — the #4408 hold still needs a
    qualifying set, so an unreadable gap never invents a load."""
    r = rung(gap_days)
    if r == RUNG_RAMP:
        return TIER_RAMP
    return TIER_REENTRY if r == RUNG_REENTRY else TIER_HOLD


def movement_band_gap_days(
    template_id: str | None,
    history_index: dict[str, list],
    weight_index: dict[str, float] | None,
    current_weight_lb: float | None,
    as_of: str | None,
    tolerance_days: int | None = None,
) -> int | None:
    """Days from this movement's last session at the current band to `as_of` (None: none on record)."""
    from common.pacific_time import parse_day_key

    from training.band_reference import band_key
    from training.exercise_history import BODYWEIGHT_TOLERANCE_DAYS, nearest_bodyweight

    if not template_id or not current_weight_lb or not as_of:
        return None
    band = band_key(float(current_weight_lb))
    tol = BODYWEIGHT_TOLERANCE_DAYS if tolerance_days is None else tolerance_days
    latest = ""
    for s in (history_index or {}).get(template_id) or []:
        d = str(s.get("date") or "")
        if not d or d >= as_of or d <= latest:
            continue
        lbs = nearest_bodyweight(d, weight_index, tol)
        if lbs is not None and band_key(lbs) == band:
            latest = d
    a, b = parse_day_key(as_of), parse_day_key(latest)
    return (a - b).days if (a is not None and b is not None) else None


def reentry_load_kg(band_best_kg: float) -> tuple[float, float]:
    """(load, % of band best) for a re-entry-rung return: `reentry_lighter_pct` under the band best, rounded DOWN on the one
    5-lb grid."""
    from training.rep_scheme import load_step_kg

    pct = 100.0 - float(ladder()["reentry_lighter_pct"])
    kg = load_step_kg(float(band_best_kg) * pct / 100.0, down=True)
    return kg, round(100.0 * kg / float(band_best_kg), 1)


def exposure_caps(template_id: str | None, history_index: dict[str, list], as_of: str | None) -> dict[str, Any] | None:
    """The OD1 exposure-1–3 caps, or None when no gap at or past the long line (`long_ramp_from_days`) is observed in this
    movement's own record before `as_of` (or the caps have run out: exposure 4 onward)."""
    from common.pacific_time import parse_day_key

    if not template_id or not as_of:
        return None
    dates = sorted(
        {str(s.get("date") or "")[:10] for s in (history_index or {}).get(template_id) or [] if str(s.get("date") or "") < as_of}
    )
    days = [parse_day_key(d) for d in dates if d]
    end = parse_day_key(as_of)
    if end is None or any(d is None for d in days):
        return None
    points = [d for d in days if d is not None] + [end]
    line = long_ramp_from_days()
    gap_at = next((i for i in range(len(points) - 1, 0, -1) if (points[i] - points[i - 1]).days >= line), None)
    if gap_at is None:
        return None
    exposure = len(points) - gap_at  # the session being drafted is exposure 1 when the gap ends at `as_of`
    if exposure > int(EXPOSURE_CAPS["exposures"]):
        return None
    return {
        "exposure": exposure,
        "rpe_max": EXPOSURE_CAPS["rpe_max"],
        "reps_max": EXPOSURE_CAPS["reps_max"],
        "gap_days": (points[gap_at] - points[gap_at - 1]).days,
        "rule": OD1_RULING,
    }
