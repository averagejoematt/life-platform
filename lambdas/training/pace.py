"""training/pace.py — THE pace position: a measured loss rate against a band, with a tolerance (#6484, fixes #6471).

WHY THIS EXISTS
  Three subsystems read the same quantity three ways on the same day (the 2026-11-30 Hevy review, transform-2):
  the May tracker put the 7-day rate against the band with no tolerance, the nutrition critics tested
  `loss < target` with no tolerance (`nutrition_critics.py`, #6471), and the titration read 14 days. A rate a
  hair under the target asked for a logging audit while another surface said "faster than the ceiling".
  This module is the ONE comparison those readers share: the weekly check-in, the May tracker and the
  nutrition critics all call `position`.

THE RULE (owner design approval 2026-11-30, C1)
  tolerance = max(the slope's own standard error, `tolerance_band_share` x the band width)   [heuristic, ADR-105]
  "above"  only when rate - tolerance > the band's ceiling (the ceiling lies below the whole interval);
  "below"  only when rate + tolerance < the band's floor;
  "in"     otherwise — a rate whose interval touches the band is not called out of it.
  `tolerance_band_share` is the charter's `weekly_checkin.pace.tolerance_band_share` — ONE constant, charter-owned,
  read at call time (no fallback literal: an unreadable share is a zero share, and the slope's error still applies).

  Each reader keeps its own window (28 days for the check-in and the tracker; the owner-ruled 14 days for the
  critics and the titration): the window is a reader's ruling, the comparison is not.

Pure: no I/O, no clock. Rates are POSITIVE when losing (the shared estimator's sign).
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

PACE_VERSION = "pace@1.0.0"
CHARTER_PATH = "weekly_checkin.pace"
ABOVE, IN, BELOW = "above", "in", "below"
BASIS_SE, BASIS_SHARE = "slope_standard_error", "band_width_share"
LABEL = "heuristic (ADR-105): the larger of the slope's standard error and a fixed share of the band width"


def _num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def settings(charter_reader: Any = None) -> dict[str, Any]:
    """The charter's pace block: `window_days` and `tolerance_band_share` (None when unreadable)."""
    if charter_reader is None:
        from training.training_charter import charter_value as charter_reader  # noqa: PLC0415 — lazy, import-safe offline
    block = charter_reader(CHARTER_PATH)
    block = block if isinstance(block, Mapping) else {}
    window = _num(block.get("window_days"))
    return {"window_days": int(window) if window else None, "tolerance_band_share": _num(block.get("tolerance_band_share"))}


def tolerance(se_lb_wk: Optional[float], floor: float, ceiling: float, share: Optional[float] = None) -> dict[str, Any]:
    """`{value, basis}`: the larger of the slope's standard error and `share` x (ceiling - floor)."""
    width = max(0.0, float(ceiling) - float(floor))
    by_share = (share or 0.0) * width
    se = _num(se_lb_wk)
    if se is not None and se >= by_share:
        return {"value": round(se, 3), "basis": BASIS_SE}
    return {"value": round(by_share, 3), "basis": BASIS_SHARE}


def position(
    rate_lb_wk: Optional[float],
    floor: Optional[float],
    ceiling: Optional[float],
    *,
    se_lb_wk: Optional[float] = None,
    share: Optional[float] = None,
    width_lb_wk: Optional[float] = None,
) -> dict[str, Any]:
    """THE pace position of a measured rate against [floor, ceiling] with the tolerance above.

    `{position, raw_position, tolerance_lb_wk, tolerance_basis, label, version}` — `position` is None (unknown, never
    "in") when the rate or the band is unknown; `raw_position` is the bare comparison, kept so a reader can say a rate
    sits a hair outside the band but within its tolerance. `share` None reads the charter. `width_lb_wk` is the band
    width the share applies to when [floor, ceiling] is a narrower served pair inside the charter band (the critics
    argue a served target to a cap, which can be one point); None = ceiling - floor."""
    rate, lo, hi = _num(rate_lb_wk), _num(floor), _num(ceiling)
    out: dict[str, Any] = {"position": None, "raw_position": None, "tolerance_lb_wk": None, "tolerance_basis": None}
    out.update(label=LABEL, version=PACE_VERSION)
    if rate is None or lo is None or hi is None:
        return out
    if share is None:
        share = settings().get("tolerance_band_share")
    w = _num(width_lb_wk)
    tol = tolerance(se_lb_wk, lo, (lo + w) if w is not None else hi, share)
    out["tolerance_lb_wk"], out["tolerance_basis"] = tol["value"], tol["basis"]
    out["raw_position"] = BELOW if rate < lo else ABOVE if rate > hi else IN
    out["position"] = ABOVE if rate - tol["value"] > hi else BELOW if rate + tol["value"] < lo else IN
    return out


def excess_over_ceiling(rate_lb_wk: Optional[float], ceiling: Optional[float], tolerance_lb_wk: Optional[float]) -> Optional[float]:
    """How much faster than the ceiling the rate is even at the low end of its interval (lb/wk, >= 0), or None.
    The C3 amendment's room: muscle protection may trim only this excess speed, never below the band's top edge."""
    rate, hi, tol = _num(rate_lb_wk), _num(ceiling), _num(tolerance_lb_wk)
    if rate is None or hi is None:
        return None
    return max(0.0, round(rate - (tol or 0.0) - hi, 3))


def served(rate_lb_wk: Optional[float], target: Optional[Mapping[str, Any]], se_lb_wk: Optional[float] = None) -> dict[str, Any]:
    """The nutrition critics' comparison (#6471): the rate against the SERVED pair — `owner_redlines.rate_target_lb_per_wk`'s
    target (protein-gated, tiered, capped) up to its cap — with the tolerance's share taken of the CHARTER band's width
    (`low_lb_wk`..`high_lb_wk`), since the served pair can be a single point. Unknown target -> position None."""
    t = target or {}
    lo, hi = _num(t.get("low_lb_wk")), _num(t.get("high_lb_wk"))
    width = None if lo is None or hi is None else max(0.0, hi - lo)
    return position(rate_lb_wk, t.get("target_lb_wk"), t.get("cap_lb_wk"), se_lb_wk=se_lb_wk, width_lb_wk=width)
