"""mcp/coach_pace.py — THE pace a coaching chat reads, and the food-log gap line (#6503). OWNER-ONLY.

WHY THIS EXISTS
  On 2026-12-02 the plan card's food bullet put a 14-day loss rate (the packet's `loss_rate`, the deficit advocate's
  `loss_rate_14d_lb_wk`) against the band and concluded "the log is missing food", while the shared 28-day pace (the
  Sunday check-in's and the May tracker's, `training.pace`) placed him ABOVE the band: the opposite read. A one-week rate
  in the coach context's tracker line made a third figure. And the conclusion came from two complete food days with
  nothing logged for four: a data gap, not a finding.

THE ONE PACE
  `read(target)` is the Sunday check-in's own pace read, unchanged, over the 28 days ending the last completed day
  before the coached session (`read_at(end)` for an explicit end): the Withings partition and the band through `mcp.weekly_checkin_leg._pace_inputs` (the shared
  estimator `shared_quantities.loss_rate_from_rows`, `health.titration.band_for` with the clinical cap), and the
  comparison through `training.weekly_checkin.pace_read` -> `training.pace.position` (the tolerance: the slope's own
  standard error or the charter's share of the band width). Nothing here computes a rate or a position of its own; the
  window is the check-in's (C1, 28 days), only its end date is the coach's.

THE FOOD-LOG GAP (the check-in's rule 1, `weekly_checkin.data_gap`)
  `food_gap(daily, need)`: fewer than the charter's `weekly_checkin.data_gap.min_complete_food_logs_7d` complete food
  days in the 7 read is a DATA GAP. The line is "food not logged since <date> — log it" (or "no food logged in the last
  7 days — log it"), and NOTHING is concluded from the intake: no adherence audit, no under-reporting, no "eat more".
"""

from __future__ import annotations

from typing import Any, Optional

from common.pacific_time import shift_day_key

SOURCE = (
    "mcp.coach_pace.read (#6503): the Sunday check-in's pace read over the 28 days ending the day before the session — "
    "mcp.weekly_checkin_leg._pace_inputs (shared_quantities.loss_rate_from_rows + health.titration.band_for) through "
    "training.weekly_checkin.pace_read -> training.pace.position"
)
GAP_SOURCE = "mcp.coach_pace.food_gap (#6503): the check-in's rule 1 (weekly_checkin.data_gap.min_complete_food_logs_7d)"
COMPLETE = "complete"


def _words(position: Optional[str]) -> str:
    from training import weekly_checkin as wc

    return wc.PACE_WORDS.get(position, "unknown")


def view(inputs: dict[str, Any], cfg: dict[str, Any], end: str) -> dict[str, Any]:
    """PURE: the pace block from the check-in leg's `_pace_inputs` dict and the check-in settings. `position` None =
    unknown (never "in")."""
    from training import weekly_checkin as wc

    got = wc.pace_read(inputs, cfg)
    rate, pos = got.get("rate_lb_wk"), got.get("position")
    lo, hi, tol = got.get("band_floor_lb_wk"), got.get("band_ceiling_lb_wk"), got.get("tolerance_lb_wk")
    p28 = inputs.get("pace28") or {}
    if rate is None or pos is None:
        why = p28.get("reason") or ("no band could be read" if not inputs.get("band") else "the 28-day rate is provisional or unmeasured")
        line = f"28-day pace unknown ({why}) — say the pace is unknown, never quote a shorter window instead"
    else:
        line = f"28-day pace (ending {end}) {rate} lb/wk — {_words(pos)} ({lo}-{hi} lb/wk, tolerance ±{tol} lb/wk)"
    return {
        "window_days": got.get("window_days"),
        "window": p28.get("window") or {"end": end},
        "rate_lb_wk": rate,
        "rate_se_lb_wk": got.get("rate_se_lb_wk"),
        "position": pos,
        "raw_position": got.get("raw_position"),
        "tolerance_lb_wk": tol,
        "tolerance_basis": got.get("tolerance_basis"),
        "tolerance_label": got.get("tolerance_label"),
        "band_floor_lb_wk": lo,
        "band_ceiling_lb_wk": hi,
        "band_source": got.get("band_source"),
        "provisional": p28.get("provisional"),
        "n_weighins": p28.get("n_weighins"),
        # C1: an intake lever also needs the 14-day rate on the same side — a confirmation, never quoted as the pace
        "rate14_position": got.get("rate14_position"),
        "line": line,
        "rule": "THE pace (the Sunday check-in's): quote `line`; never put a 7- or 14-day rate against the band beside it",
        "source": SOURCE,
    }


def inputs_from_rows(rows: Any, end: str, cap: Any, *, band_readable: bool = True) -> dict[str, Any]:
    """PURE: the check-in's pace inputs from Withings rows — the 28-day rate (C1), the 14-day confirmation and the band
    (`health.titration.band_for` at the latest weigh-in, with the clinical cap). `mcp.weekly_checkin_leg._pace_inputs` and
    the nutrition critics' resolver both build their pace through this, so there is one derivation."""
    from health import titration

    from mcp import shared_quantities as sq

    pts = [p for p in sq._weighins(rows) if p[0] <= end]
    band = titration.band_for(pts[-1][1] if pts else None, cap) if band_readable else None
    return {
        "pace28": sq.loss_rate_from_rows(rows, end, window_days=28),
        "rate14": sq.loss_rate_from_rows(rows, end, window_days=sq.LOSS_RATE_WINDOW_DAYS),
        "band": {k: band.get(k) for k in ("floor_lb_wk", "ceiling_lb_wk", "source", "guidance_capped")} if band else None,
    }


def read(target_date: str) -> dict[str, Any]:
    """THE pace for a coached session on `target_date`: the 28 days ending the last COMPLETED day before it
    (`shared_quantities.completed_end`: never a day in progress) — the same end the nutrition critics' block reads, so
    the packet and the critics quote one figure."""
    from mcp import shared_quantities

    return read_at(shared_quantities.completed_end(shift_day_key(target_date, -1)))


def read_at(end: str) -> dict[str, Any]:
    """THE pace over the 28 days ending `end` (inclusive). A failed read raises nothing: its class is on `read_errors`
    and the position is None."""
    from training import weekly_checkin as wc

    from mcp import weekly_checkin_leg as leg

    errors: dict[str, str] = {}
    inputs = leg._pace_inputs(errors, end)
    out = view(inputs, wc.settings(), end)
    out["read_errors"] = errors
    return out


def food_gap(daily: Any, need: Optional[float], end: Optional[str] = None) -> dict[str, Any]:
    """PURE: is the food log a data gap? `daily` = the packet's `nutrition_7d.daily` rows (`date`, `log_state`); `need`
    = the charter's `min_complete_food_logs_7d` (None = unreadable -> state unknown, never "complete")."""
    rows = [r for r in daily or [] if isinstance(r, dict) and r.get("date")]
    complete = sum(1 for r in rows if r.get("log_state") == COMPLETE)
    logged = sorted(str(r["date"])[:10] for r in rows if r.get("log_state") not in (None, "missing"))
    last = logged[-1] if logged else None
    out: dict[str, Any] = {"complete_days": complete, "need": need, "last_logged": last, "source": GAP_SOURCE}
    if need is None:
        return {**out, "state": "unknown", "line": None}
    if complete >= need:
        return {**out, "state": "complete", "line": None}
    if not last:
        since = "no food logged in the last 7 days"
    elif end is None or last < end:
        since = f"food not logged since {last}"
    else:
        since = "food not fully logged in the last 7 days"
    return {
        **out,
        "state": "data_gap",
        "line": f"{since} — log it",
        "rule": "a data gap: say `line` and nothing else about food — no adherence, under-reporting or intake conclusion (#6503)",
    }


def food_gap_from_series(keys: list[str], intake: Any, logged_days: Any, need: Optional[float]) -> dict[str, Any]:
    """`food_gap` over a critic's series: the last 7 of `keys` (oldest -> newest), a day complete when `intake` has a value
    for it, logged (partial) when `logged_days` holds it. Used by the nutrition critics' resolver (#6503)."""
    seven = list(keys or [])[-7:]
    vals = list(intake or [])[-7:] if intake is not None else [None] * len(seven)
    vals = [None] * (len(seven) - len(vals)) + vals
    seen = {str(d)[:10] for d in logged_days or []}
    daily = [{"date": d, "log_state": COMPLETE if v is not None else ("partial" if d in seen else "missing")} for d, v in zip(seven, vals)]
    return food_gap(daily, need, seven[-1] if seven else None)


def min_complete_food_logs() -> Optional[float]:
    """The charter's check-in threshold (`weekly_checkin.data_gap.min_complete_food_logs_7d`), or None."""
    from training import weekly_checkin as wc

    return wc.settings().get("min_food_logs_7d")
