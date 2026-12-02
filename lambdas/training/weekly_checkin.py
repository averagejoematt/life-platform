"""training/weekly_checkin.py — the Sunday-morning transformation check-in (#6484, epic #6014). OWNER-ONLY.

THE RULING (owner design approval 2026-11-30, late evening, on #6014 — C1 YES, C2 YES, C3 AMENDED "protect muscle,
keep pace"; ruling 7 of the same day). ONE owner-only read every Sunday morning over data through Saturday. It reads
pace, steps, food, strength, recovery and body composition and proposes AT MOST `max_levers` (2) lever changes, each
answered yes or no. No answer = no change. Each accepted lever is a one-week trial, reported the next Sunday as
PERFORMED (not committed). It never proposes a deload (ruling 2), never publishes, and never names the May target
picture (ruling 8). The titration step and the May tracker's lever asks fold into this one surface (C2).

THE PACE (C1). The 28-day least-squares rate ending Saturday (the shared estimator, water weeks excluded as it does)
against the charter band through `training.pace.position` — the ONE comparison the May tracker and the nutrition
critics also call (#6471): tolerance = max(the slope's standard error, the charter's share of the band width)
[heuristic]. "Behind" needs `behind_consecutive_sundays` (2) consecutive Sundays below. An intake lever also needs the
owner's 14-day titration rate on the same side of the band.

THE RULES (first match wins):
  unknown    a read the rules need broke, or no 28-day pace is measured with the logs complete -> hold, no lever, and
             the broken read is named (a read failure is never his logging gap)
  data_gap   < min_weighins_7d weigh-ins in 7 days, or < min_weighins_14d in 14, or < min_complete_food_logs_7d
             complete food logs in 7 -> ONE lever, "close the gap" (which log, which days); nothing else changes
  lean_risk  (C3 as AMENDED) EITHER >= anchors_down_min core anchors tripped the redline's strength-drop threshold, OR
             the 28-day pace is FASTER than the band top beyond tolerance AND any habit slipped: food under the served
             floor on >= food_under_served_floor_days_7d of 7 days; the protein floor met on < protein_floor_days_min
             measured days; recovery down two weeks running; anchor top-set RPE drifting up at flat loads.
             Levers, in order: protein days (when short) -> hold conditioning progression (drop a second hard dose if
             one is running) -> eat to the served floor on LIFTING days only, and NEVER when the projected effect
             would take the pace below the band's top edge (pace stays the target; muscle protection trims only the
             excess speed). `name_maintenance_after_sundays` (3) consecutive lean-risk Sundays NAME (never propose) a
             planned maintenance fortnight as his call.
  behind     the 28-day pace below the band floor beyond tolerance on two consecutive Sundays -> the LOWEST UNMET rung
             of the ladder plus at most one more: (1) two scheduled weekday walks, sized to the weekday gap -> (2) one
             45-60 min weekend walk -> (3) +10 min on two easy blocks, then a second hard dose (only with lifting
             effort measured and not drifting, and recovery not down) -> (4) one titration step (only with steps at the
             floor all 7 days, the 14-day rate also below the band, and the titration's own proposal on file in
             proposal mode)
  hold       on pace (or ahead with no lean signal, or below on the first Sunday only) -> hold, plus at most one habit
             nudge (protein days, then weekday steps); the bullet says nothing else changes

Pure: every input is handed in (`mcp/weekly_checkin_leg.py` reads them); the clock is the `saturday` argument; the
store, the answer path and the dead-man are `training.weekly_checkin_store`. No `lambdas/web/` or `lambdas/emails/`
module imports either (tests/test_weekly_checkin_6484.py, the May tracker's contract-test pattern).
"""

from __future__ import annotations

import datetime as _dt
import re
from typing import Any, Mapping, Optional

from training import pace as _pace

CHECKIN_VERSION = "weekly-checkin@1.0.0"
SOURCE = "weekly_checkin"
PK = f"USER#matthew#SOURCE#{SOURCE}"
SK_PREFIX = "WEEK#"
DECISION_PREFIX = "DECISION#"
CHARTER_PATH = "weekly_checkin"

UNKNOWN, DATA_GAP, LEAN_RISK, BEHIND, HOLD = "unknown", "data_gap", "lean_risk", "behind", "hold"
RULES = (UNKNOWN, DATA_GAP, LEAN_RISK, BEHIND, HOLD)  # first match wins, in this order
READS = {UNKNOWN: "unknown", DATA_GAP: "data gap", LEAN_RISK: "lean risk", BEHIND: "behind", HOLD: "on pace"}
PACE_WORDS = {_pace.ABOVE: "above the band", _pace.IN: "in the band", _pace.BELOW: "below the band", None: "unknown"}
MEASURED, ABSENT, READ_FAILED = "measured", "absent", "read_failed"
HEURISTIC = "heuristic (ADR-105): a platform design choice, re-tuned at the block retro"

# Rung 3's lifting-effort read (C4 precondition): an anchor's top-set RPE drifting up while its load is flat.
RPE_DRIFT_MIN = 0.5  # RPE points, later pair of sessions over the earlier pair [heuristic]
FLAT_LOAD_SHARE = 0.025  # loads within 2.5% of each other are "flat" [heuristic]
# The recovery trend (C2: "down only beyond noise for 2 weeks"): the week's mean under the prior 28 days' mean by more
# than RECOVERY_SE_K standard errors of the week's mean [heuristic].
RECOVERY_SE_K = 2.0
RECOVERY_MIN_DAYS = 4  # a week with fewer measured mornings has no trend [heuristic]
WEEKEND_WALK_MIN = (45, 60)  # rung 2's structured walk (design C4, approved)
EASY_BLOCK_STEP_MIN = 10  # rung 3's first step (design C4/A3, approved)
WEEKDAY_WALKS = 2  # rung 1: two scheduled weekday walks (design C4, approved)

# THE LEVER REGISTRY — every lever the check-in can propose; a lever id outside it is a test failure.
LEVERS: dict[str, dict[str, str]] = {
    "close_the_gap": {"rung": "gap", "short": "close the logging gap"},
    "protein_days": {"rung": "protect", "short": "protein days: hit the protein floor on more days"},
    "hold_conditioning": {"rung": "protect", "short": "hold conditioning progression"},
    "eat_to_floor_lifting_days": {"rung": "protect", "short": "eat to the served floor on lifting days"},
    "weekday_walks": {"rung": "1", "short": "two scheduled weekday walks"},
    "weekend_long_walk": {"rung": "2", "short": "one 45-60 min weekend walk"},
    "easy_blocks_plus10": {"rung": "3", "short": "+10 min on two easy cardio blocks"},
    "second_hard_dose": {"rung": "3", "short": "a second hard conditioning dose"},
    "intake_step": {"rung": "4", "short": "one titration step"},
}
_CIRCLED = "①②③④"


def _num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _day(day: str) -> _dt.date:
    """#3609: the platform's one day-key parser (`common.pacific_time.parse_day_key`); a malformed key raises."""
    from common.pacific_time import parse_day_key

    d = parse_day_key(str(day)[:10])
    if d is None:
        raise ValueError(f"not a day key: {day!r}")
    return d


def shift(day: str, days: int) -> str:
    return (_day(day) + _dt.timedelta(days=days)).isoformat()


def checkin_sunday(today: str) -> str:
    """The Sunday a run on `today` builds for: tomorrow on a Saturday, today on a Sunday (the retry), else the coming one."""
    d = _day(today)
    return (d + _dt.timedelta(days=(6 - d.weekday()) % 7)).isoformat()


def expected_sunday(today: str) -> str:
    """The newest Sunday on or before `today` — the row the dead-man expects to exist."""
    d = _day(today)
    return (d - _dt.timedelta(days=(d.weekday() + 1) % 7)).isoformat()


# ── the rule values (the charter's `weekly_checkin` block) ───────────────────────────────


def settings(charter_reader: Any = None) -> dict[str, Any]:
    """The charter's check-in block, flattened. A value that cannot be read is None — never a fallback literal; a rule
    whose value is None does not fire (and the row names it under `unknowns`)."""
    if charter_reader is None:
        from training.training_charter import charter_value as charter_reader  # noqa: PLC0415 — lazy, import-safe offline
    b = charter_reader(CHARTER_PATH)
    b = b if isinstance(b, Mapping) else {}

    def sub(key: str) -> Mapping[str, Any]:
        v = b.get(key)
        return v if isinstance(v, Mapping) else {}

    gap, lean = sub("data_gap"), sub("lean_risk")
    return {
        "readable": bool(b),
        "max_levers": int(_num(b.get("max_levers")) or 0) or None,
        "behind_sundays": int(_num(b.get("behind_consecutive_sundays")) or 0) or None,
        "min_weighins_7d": _num(gap.get("min_weighins_7d")),
        "min_weighins_14d": _num(gap.get("min_weighins_14d")),
        "min_food_logs_7d": _num(gap.get("min_complete_food_logs_7d")),
        "food_under_days": _num(lean.get("food_under_served_floor_days_7d")),
        "protein_days_min": _num(lean.get("protein_floor_days_min")),
        "anchors_down_min": _num(lean.get("anchors_down_min")),
        "maintenance_after": _num(lean.get("name_maintenance_after_sundays")),
        "titration_via_checkin": b.get("titration_via_checkin") is True,
        "dead_man_armed_from": (sub("dead_man").get("armed_from") or None),
        "kcal_per_lb_wk": _num(charter_reader("nutrition.titration.kcal_per_lb_wk")),
        "share": _pace.settings(charter_reader).get("tolerance_band_share"),
    }


# ── the cheap inputs the design listed as missing (C6), built here ───────────────────────


def steps_split(days: Optional[list[Mapping[str, Any]]], floor: Optional[float]) -> dict[str, Any]:
    """Weekday (Mon-Fri) and weekend (Sat-Sun) means and days at the floor over `steps_resolver` days (device steps
    only — treadmill minutes are never added on top, transform-4/5). An absent day is never a 0."""
    if days is None:
        return {"state": READ_FAILED}
    out: dict[str, Any] = {"state": ABSENT, "floor": floor}
    groups: dict[str, list[int]] = {"weekday": [], "weekend": []}
    for d in days:
        n = d.get("steps")  # steps-truth: a steps_resolver day (already resolved), not a source row
        if n is None or d.get("date") is None:
            continue
        groups["weekend" if _day(d["date"]).weekday() >= 5 else "weekday"].append(int(n))
    for name, counts in groups.items():
        out[f"{name}_days_measured"] = len(counts)
        out[f"{name}_mean"] = round(sum(counts) / len(counts)) if counts else None
        out[f"{name}_days_at_floor"] = sum(1 for c in counts if floor is not None and c >= floor) if counts else 0
    out["days_measured"] = out["weekday_days_measured"] + out["weekend_days_measured"]
    out["days_at_floor"] = out["weekday_days_at_floor"] + out["weekend_days_at_floor"]
    if out["days_measured"]:
        out["state"] = MEASURED
    return out


def recovery_week_down(scores: Optional[list[Optional[float]]]) -> Optional[bool]:
    """`scores` = 35 daily recovery scores oldest -> newest (None = no reading): is the last 7 days' mean below the 28
    days before it by more than RECOVERY_SE_K standard errors of the week's mean? None when either side is too thin."""
    if scores is None or len(scores) < 35:
        return None
    base = [float(s) for s in scores[:28] if s is not None]
    week = [float(s) for s in scores[28:] if s is not None]
    if len(week) < RECOVERY_MIN_DAYS or len(base) < 2 * RECOVERY_MIN_DAYS:
        return None
    mb = sum(base) / len(base)
    sd = (sum((x - mb) ** 2 for x in base) / (len(base) - 1)) ** 0.5
    mw = sum(week) / len(week)
    return mw < mb - RECOVERY_SE_K * sd / len(week) ** 0.5


def recovery_trend(scores: Optional[list[Optional[float]]]) -> dict[str, Any]:
    """`scores` = 42 daily recovery scores ending Saturday: this week and last week, each against its own prior 28
    days. "down" only when BOTH weeks are down (C2: beyond noise for two weeks)."""
    if scores is None:
        return {"state": READ_FAILED, "down": None}
    this, last = recovery_week_down(scores[-35:]), recovery_week_down(scores[-42:-7])
    if this is None or last is None:
        return {"state": ABSENT, "down": None, "this_week_down": this, "last_week_down": last}
    return {"state": MEASURED, "down": bool(this and last), "this_week_down": this, "last_week_down": last, "label": HEURISTIC}


def _top_set(session: Mapping[str, Any]) -> Optional[tuple[float, float]]:
    """(load, RPE) of the session's heaviest working set with an RPE, or None."""
    sets = [s for s in session.get("sets") or [] if _num(s.get("rpe")) is not None and _num(s.get("weight_lbs"))]
    if not sets:
        return None
    top = max(sets, key=lambda s: (float(s["weight_lbs"]), int(s.get("reps") or 0)))
    return float(top["weight_lbs"]), float(top["rpe"])


def rpe_drift(series: Optional[Mapping[str, list[Mapping[str, Any]]]], saturday: str) -> dict[str, Any]:
    """Anchor top-set RPE drifting up at flat loads (C2's lean proxy, missing before #6484): per core anchor, the last
    four sessions of its latest identity with a logged top-set RPE; the later pair's mean RPE over the earlier pair's by
    >= RPE_DRIFT_MIN while the mean loads sit within FLAT_LOAD_SHARE. `drifting` names the anchors; `state` absent when
    no anchor has four such sessions (unknown, never "not drifting")."""
    if series is None:
        return {"state": READ_FAILED, "drifting": None}
    drifting, measured = [], 0
    for fam, sessions in sorted(series.items()):
        cut = sorted((s for s in sessions or [] if str(s.get("date") or "")[:10] <= saturday), key=lambda s: str(s.get("date")))
        if not cut:
            continue
        ident = str(cut[-1].get("identity") or "").upper()
        tops = [t for t in (_top_set(s) for s in cut if str(s.get("identity") or "").upper() == ident) if t]
        if len(tops) < 4:
            continue
        measured += 1
        (l1, r1), (l2, r2), (l3, r3), (l4, r4) = tops[-4:]
        early_load, late_load = (l1 + l2) / 2, (l3 + l4) / 2
        flat = early_load > 0 and abs(late_load - early_load) / early_load <= FLAT_LOAD_SHARE
        if flat and (r3 + r4) / 2 - (r1 + r2) / 2 >= RPE_DRIFT_MIN:
            drifting.append(fam)
    if not measured:
        return {"state": ABSENT, "drifting": None, "detail": "no core anchor has four sessions with a logged top-set RPE"}
    return {"state": MEASURED, "drifting": drifting, "anchors_read": measured, "label": HEURISTIC}


def eat_to_floor_effect(shortfall_kcal_week: Optional[float], kcal_per_lb_wk: Optional[float]) -> Optional[float]:
    """The projected slowing (lb/wk) if he ate to the served floor on the lifting days he fell under it: the week's
    shortfall spread over 7 days / the charter's kcal per lb/wk. None when either is unknown."""
    s, k = _num(shortfall_kcal_week), _num(kcal_per_lb_wk)
    if s is None or not k:
        return None
    return round(max(0.0, s) / 7.0 / k, 3)


# ── the read ──────────────────────────────────────────────────────────────────────────


def _fact(fid: str, text: str, label: str = MEASURED) -> dict[str, str]:
    return {"id": fid, "text": text, "label": label}


def _lever(lid: str, text: str, binds: Mapping[str, Any]) -> dict[str, Any]:
    if lid not in LEVERS:
        raise KeyError(f"not a registered check-in lever: {lid}")
    return {"id": lid, "rung": LEVERS[lid]["rung"], "short": LEVERS[lid]["short"], "text": text, "binds": dict(binds)}


def pace_read(inputs: Mapping[str, Any], cfg: Mapping[str, Any]) -> dict[str, Any]:
    """The 28-day pace and the 14-day confirmation, each through `training.pace.position` against the same band."""
    band = inputs.get("band") or {}
    lo, hi = band.get("floor_lb_wk"), band.get("ceiling_lb_wk")
    p28 = inputs.get("pace28") or {}
    rate = None if p28.get("provisional") else p28.get("rate_lb_wk")
    got = _pace.position(rate, lo, hi, se_lb_wk=p28.get("rate_se_lb_wk"), share=cfg.get("share"))
    r14 = inputs.get("rate14") or {}
    rate14 = None if r14.get("provisional") else r14.get("rate_lb_wk")
    p14 = _pace.position(rate14, lo, hi, se_lb_wk=r14.get("rate_se_lb_wk"), share=cfg.get("share"))
    return {
        "window_days": 28,
        "rate_lb_wk": rate,
        "rate_se_lb_wk": p28.get("rate_se_lb_wk"),
        "position": got["position"],
        "raw_position": got["raw_position"],
        "tolerance_lb_wk": got["tolerance_lb_wk"],
        "tolerance_basis": got["tolerance_basis"],
        "tolerance_label": got["label"],
        "band_source": band.get("source"),
        "band_floor_lb_wk": lo,
        "band_ceiling_lb_wk": hi,
        "rate14_position": p14["position"],
        "excess_over_ceiling_lb_wk": _pace.excess_over_ceiling(rate, hi, got["tolerance_lb_wk"]),
    }


def _streak(prior: list[Mapping[str, Any]], sunday: str, hit: Any) -> int:
    """Consecutive earlier Sundays (one week apart, newest first) for which `hit(row)` holds."""
    n, expect = 0, shift(sunday, -7)
    for r in prior:
        if r.get("sunday") != expect or not hit(r):
            break
        n, expect = n + 1, shift(expect, -7)
    return n


def _gaps(inputs: Mapping[str, Any], cfg: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The logging gaps (C3 rule 1), each naming its log and its days."""
    out = []
    w7, w14, logs = inputs.get("weighins_7"), inputs.get("weighins_14"), (inputs.get("food") or {}).get("complete_logs_7")
    if cfg.get("min_weighins_7d") is not None and w7 is not None and w7 < cfg["min_weighins_7d"]:
        out.append({"log": "weigh-ins", "have": w7, "need": int(cfg["min_weighins_7d"]), "window": 7})
    if cfg.get("min_weighins_14d") is not None and w14 is not None and w14 < cfg["min_weighins_14d"]:
        out.append({"log": "weigh-ins", "have": w14, "need": int(cfg["min_weighins_14d"]), "window": 14})
    if cfg.get("min_food_logs_7d") is not None and logs is not None and logs < cfg["min_food_logs_7d"]:
        out.append({"log": "complete food logs", "have": logs, "need": int(cfg["min_food_logs_7d"]), "window": 7})
    return out


def _unknown_reads(inputs: Mapping[str, Any]) -> list[str]:
    """Reads the first two rules cannot run without: a broken one is named, never read as his gap."""
    errs = inputs.get("read_errors") or {}
    out = [k for k in ("weigh_ins", "food_logs") if k in errs]  # the leg's read names (mcp/weekly_checkin_leg.py)
    if inputs.get("weighins_7") is None or inputs.get("weighins_14") is None:
        out.append("weigh-in count")
    if (inputs.get("food") or {}).get("complete_logs_7") is None:
        out.append("food-log count")
    if not inputs.get("band"):
        out.append("band")
    return sorted(set(out))


def habits(inputs: Mapping[str, Any], cfg: Mapping[str, Any]) -> dict[str, Optional[bool]]:
    """The four habit slips C3(b) reads; None = unknown (never a slip, never clear)."""
    food, prot = inputs.get("food") or {}, inputs.get("protein") or {}
    under = food.get("under_floor_days")
    floor_days = prot.get("floor_days")
    rec = inputs.get("recovery") or {}
    drift = inputs.get("rpe_drift") or {}
    return {
        "food_under_floor": None if under is None or cfg.get("food_under_days") is None else under >= cfg["food_under_days"],
        "protein_short": None if floor_days is None or cfg.get("protein_days_min") is None else floor_days < cfg["protein_days_min"],
        "recovery_down": rec.get("down") if rec.get("state") == MEASURED else None,
        "rpe_drifting": bool(drift.get("drifting")) if drift.get("state") == MEASURED else None,
    }


def _tripped_anchors(inputs: Mapping[str, Any]) -> Optional[list[str]]:
    a = inputs.get("anchors")
    return None if a is None or a.get("state") != MEASURED else sorted(a.get("tripped") or [])


# ── the levers each rule proposes ───────────────────────────────────────────────────────


def _protein_lever(inputs: Mapping[str, Any], cfg: Mapping[str, Any]) -> dict[str, Any]:
    prot, need = inputs.get("protein") or {}, int(cfg.get("protein_days_min") or 0)
    return _lever(
        "protein_days",
        f"Protein days: the floor was met on {prot.get('floor_days')} of {prot.get('measured_days')} measured days — "
        f"aim for {need} or more this week (the four-feeding plan).",
        {"kind": "protein_days", "target_days": need},
    )


def _gap_lever(gaps: list[dict[str, Any]], inputs: Mapping[str, Any]) -> dict[str, Any]:
    parts, days = [], {}
    for g in gaps:
        parts.append(f"{g['log']}: {g['have']} of the {g['need']} needed in {g['window']} days")
    if any(g["log"] == "weigh-ins" for g in gaps):
        days["weigh-ins"] = list(inputs.get("weighin_days_missing_7") or [])
    if any(g["log"] == "complete food logs" for g in gaps):
        days["food logs"] = list((inputs.get("food") or {}).get("incomplete_days_7") or [])
    named = "; ".join(f"{k} missing on {', '.join(v)}" for k, v in days.items() if v)
    text = "Close the gap: " + "; ".join(parts) + (f" ({named})" if named else "") + ". Nothing else changes until the read is whole."
    return _lever("close_the_gap", text, {"kind": "logging", "logs": sorted({g["log"] for g in gaps}), "days": days})


def lean_levers(inputs: Mapping[str, Any], read: Mapping[str, Any], cfg: Mapping[str, Any], slips: Mapping[str, Any]) -> tuple:
    """(levers, facts) for lean risk, in the amended C3 order, capped at max_levers. Eat-to-floor is offered on lifting
    days only, and only when its projected effect stays inside the excess speed (the band's top edge is never crossed)."""
    cap = int(cfg.get("max_levers") or 0)
    levers: list[dict[str, Any]] = []
    facts: list[dict[str, str]] = []
    if slips.get("protein_short"):
        levers.append(_protein_lever(inputs, cfg))
    levers.append(
        _lever(
            "hold_conditioning",
            "Hold conditioning progression this week (no added minutes or level); if a second hard dose is running, drop it.",
            {"kind": "cardio", "progression": "hold", "second_hard_dose": "drop_if_running"},
        )
    )
    food = inputs.get("food") or {}
    if slips.get("food_under_floor"):
        effect = eat_to_floor_effect(food.get("lifting_shortfall_kcal"), cfg.get("kcal_per_lb_wk"))
        excess = read.get("excess_over_ceiling_lb_wk")
        if effect is None or excess is None:
            facts.append(_fact("eat_to_floor_withheld", "Eat-to-the-floor withheld: its projected effect on pace is unknown.", ABSENT))
        elif effect > excess:
            facts.append(
                _fact(
                    "eat_to_floor_withheld",
                    "Eat-to-the-floor withheld: on its own it would take pace below the band's top edge, and pace stays the target.",
                )
            )
        elif effect > 0:
            levers.append(
                _lever(
                    "eat_to_floor_lifting_days",
                    f"On lifting days, eat to the served floor (it fell under it on {food.get('lifting_days_under')} lifting days); "
                    "rest days are unchanged. Pace stays above the band's top edge.",
                    {"kind": "eat_to_floor", "days": "lifting", "projected_slowing_lb_wk": effect},
                )
            )
    return levers[:cap], facts


def _rung1(inputs: Mapping[str, Any], cfg: Mapping[str, Any]) -> tuple[Optional[dict[str, Any]], Optional[dict[str, str]]]:
    from training import steps_nudge  # noqa: PLC0415 — the evening nudge's one walk sizing (gap / cadence, rounded up)

    st = inputs.get("steps") or {}  # steps-truth: the check-in input block (steps_split output), not a row
    if st.get("state") != MEASURED or not st.get("weekday_days_measured"):
        return None, _fact("rung1_unknown", "Weekday steps were not measured, so the walk rung is not read.", ABSENT)
    if st["weekday_days_at_floor"] >= st["weekday_days_measured"] or st.get("floor") is None:
        return None, None
    gap = max(0, int(st["floor"]) - int(st.get("weekday_mean") or 0))
    mins = steps_nudge.walk_minutes(gap) if gap else 20
    text = (
        f"Two scheduled weekday walks (~{mins} min each): weekdays averaged {st.get('weekday_mean'):,} steps and reached the "
        f"floor on {st['weekday_days_at_floor']} of {st['weekday_days_measured']} days."
    )
    return _lever("weekday_walks", text, {"kind": "steps_walks", "weekdays": WEEKDAY_WALKS, "minutes": mins}), None


def _rung2(inputs: Mapping[str, Any]) -> tuple[Optional[dict[str, Any]], Optional[dict[str, str]]]:
    longest = (inputs.get("walks") or {}).get("weekend_longest_outside_min")
    if longest is None:
        return None, _fact("rung2_unknown", "Weekend walking minutes were not read, so the weekend-walk rung is not read.", ABSENT)
    if longest >= WEEKEND_WALK_MIN[0]:
        return None, None
    lo, hi = WEEKEND_WALK_MIN
    text = f"One {lo}-{hi} min weekend walk (the longest outside walk last weekend was {int(longest)} min)."
    return _lever("weekend_long_walk", text, {"kind": "weekend_walk", "minutes": [lo, hi]}), None


def _rung3(
    slips: Mapping[str, Any], prior_decision: Optional[Mapping[str, Any]]
) -> tuple[Optional[dict[str, Any]], Optional[dict[str, str]]]:
    if slips.get("rpe_drifting") is None:
        return None, _fact("rung3_withheld", "Conditioning rung withheld: lifting effort (anchor top-set RPE) is not measured.", ABSENT)
    if slips["rpe_drifting"] or slips.get("recovery_down") is not False:
        why = "lifting effort is drifting up" if slips["rpe_drifting"] else "recovery is down or unknown"
        return None, _fact("rung3_withheld", f"Conditioning rung withheld: {why}.")
    accepted = {a.get("lever_id") for a in (prior_decision or {}).get("answers") or [] if a.get("answer") == "yes"}
    if "easy_blocks_plus10" in accepted:
        text = "A second hard conditioning dose this week (the +10 min easy step was taken last week)."
        return _lever("second_hard_dose", text, {"kind": "cardio", "hard_doses": 2}), None
    text = f"+{EASY_BLOCK_STEP_MIN} min on two easy cardio blocks this week (lifting effort steady, recovery not down)."
    return _lever("easy_blocks_plus10", text, {"kind": "cardio", "easy_blocks_plus_min": EASY_BLOCK_STEP_MIN, "blocks": 2}), None


def _rung4(
    inputs: Mapping[str, Any], read: Mapping[str, Any], cfg: Mapping[str, Any]
) -> tuple[Optional[dict[str, Any]], Optional[dict[str, str]]]:
    t = inputs.get("titration") or {}
    if not cfg.get("titration_via_checkin"):
        return None, _fact("intake_direct", "Intake: the titration engine decides its own step this week (the check-in switch is off).")
    st = inputs.get("steps") or {}  # steps-truth: the check-in input block (steps_split output), not a row
    if st.get("state") != MEASURED or st.get("days_measured") != 7 or st.get("days_at_floor") != 7:
        return None, _fact("intake_withheld", "Intake step withheld: steps were not at the floor on all 7 days (feet before fork).")
    if read.get("rate14_position") != _pace.BELOW:
        return None, _fact("intake_withheld", "Intake step withheld: the 14-day rate is not below the band too.")
    prop = t.get("proposal") or {}
    if prop.get("action") != "down":
        return None, _fact("intake_withheld", "Intake step withheld: the titration's own rule has no step on file for the week.")
    text = f"One titration step for the week of {t.get('week')}: {prop.get('step_kcal')} kcal/day (the titration's own step)."
    return _lever("intake_step", text, {"kind": "titration", "week": t.get("week"), "step_kcal": prop.get("step_kcal")}), None


def ladder_levers(
    inputs: Mapping[str, Any],
    read: Mapping[str, Any],
    cfg: Mapping[str, Any],
    slips: Mapping[str, Any],
    prior_decision: Optional[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """(levers, facts) for behind: the lowest unmet rung plus at most one more (feet before fork)."""
    levers, facts = [], []
    for got, fact in (_rung1(inputs, cfg), _rung2(inputs), _rung3(slips, prior_decision), _rung4(inputs, read, cfg)):
        if got:
            levers.append(got)
        if fact:
            facts.append(fact)
    return levers[: int(cfg.get("max_levers") or 0)], facts


def _nudge(inputs: Mapping[str, Any], cfg: Mapping[str, Any], slips: Mapping[str, Any]) -> list[dict[str, Any]]:
    """At most one habit nudge on a hold week: protein days, else weekday steps."""
    if slips.get("protein_short"):
        return [_protein_lever(inputs, cfg)]
    walk, _fact_ = _rung1(inputs, cfg)
    return [walk] if walk else []


# ── the one evaluation ──────────────────────────────────────────────────────────────────


def _rule(
    inputs: Mapping[str, Any], read: Mapping[str, Any], cfg: Mapping[str, Any], prior: list[Mapping[str, Any]], sunday: str
) -> tuple[str, dict[str, Any]]:
    """(rule, context) — first match wins (module docstring)."""
    broken = _unknown_reads(inputs)
    if broken:
        return UNKNOWN, {"unreadable": broken}
    gaps = _gaps(inputs, cfg)
    if gaps:
        return DATA_GAP, {"gaps": gaps}
    if read.get("position") is None:
        return UNKNOWN, {"unreadable": ["28-day pace"]}
    slips = habits(inputs, cfg)
    tripped = _tripped_anchors(inputs)
    anchors_hit = tripped is not None and cfg.get("anchors_down_min") is not None and len(tripped) >= cfg["anchors_down_min"]
    fast_and_slipping = read["position"] == _pace.ABOVE and any(v is True for v in slips.values())
    if anchors_hit or fast_and_slipping:
        return LEAN_RISK, {"slips": slips, "tripped": tripped or [], "fast": read["position"] == _pace.ABOVE}
    below_before = _streak(prior, sunday, lambda r: (r.get("pace") or {}).get("position") == _pace.BELOW)
    need = cfg.get("behind_sundays")
    if read["position"] == _pace.BELOW and need and below_before + 1 >= need:
        return BEHIND, {"slips": slips, "sundays_below": below_before + 1}
    return HOLD, {"slips": slips, "sundays_below": below_before + 1 if read["position"] == _pace.BELOW else 0}


def _rule_facts(rule: str, ctx: Mapping[str, Any], read: Mapping[str, Any], cfg: Mapping[str, Any], streak: int) -> list[dict]:
    facts = [
        _fact(
            "pace",
            f"Pace over 28 days ending Saturday: {PACE_WORDS[read.get('position')]} (tolerance from the "
            f"{'slope error' if read.get('tolerance_basis') == _pace.BASIS_SE else 'band-width share'}; {HEURISTIC}).",
            MEASURED if read.get("position") else ABSENT,
        )
    ]
    if read.get("rate14_position"):
        facts.append(_fact("pace14", f"The 14-day titration rate is {PACE_WORDS[read['rate14_position']]}."))
    if rule == HOLD and read.get("position") == _pace.ABOVE:
        facts.append(_fact("ahead_no_slip", "Faster than the band top with no habit slipping: hold; nothing is trimmed."))
    if rule == HOLD and read.get("position") == _pace.BELOW:
        facts.append(
            _fact("below_once", f"Below the band on {ctx.get('sundays_below')} Sunday; 'behind' needs {cfg.get('behind_sundays')}.")
        )
    if rule == LEAN_RISK:
        if ctx.get("tripped"):
            facts.append(_fact("anchors_down", f"Core anchors down beyond the redline threshold: {', '.join(ctx['tripped'])}."))
        slipped = [k for k, v in (ctx.get("slips") or {}).items() if v]
        if slipped:
            facts.append(_fact("slips", "Habits slipping: " + ", ".join(s.replace("_", " ") for s in slipped) + "."))
        if cfg.get("maintenance_after") and streak >= cfg["maintenance_after"]:
            facts.append(
                _fact(
                    "maintenance_named",
                    f"Lean risk has held {streak} Sundays running. A planned maintenance fortnight is the evidence-backed "
                    "option here (Byrne 2018); it is your call, not a proposal.",
                    "evidence",
                )
            )
    if rule == UNKNOWN:
        facts.append(
            _fact("unreadable", "Not read this week: " + ", ".join(ctx.get("unreadable") or []) + ". Nothing changes.", READ_FAILED)
        )
    return facts


def _unknowns(inputs: Mapping[str, Any]) -> list[dict[str, str]]:
    out = []
    cardio = inputs.get("cardio") or {}
    if cardio.get("effort") in (None, "unknown"):
        out.append({"id": "cardio_effort", "why": "cardio effort is unknown (no RPE note, HR effort not wired yet) — never read as easy"})
    if cardio.get("hard_doses") is None:
        out.append({"id": "hard_doses", "why": "hard conditioning doses this week are not counted (effort unknown)"})
    for key, why in (
        ("recovery", "recovery weekly trend"),
        ("rpe_drift", "anchor top-set RPE drift"),
        ("bodyscan", "body-scan lean trend"),
    ):
        if (inputs.get(key) or {}).get("state") != MEASURED:
            out.append({"id": key, "why": f"{why}: {(inputs.get(key) or {}).get('state') or 'not read'}"})
    if (inputs.get("tape") or {}).get("state") in (None, READ_FAILED, "unknown"):  # a due / overdue cycle IS a reading
        out.append({"id": "tape", "why": f"tape cadence: {(inputs.get('tape') or {}).get('state') or 'not read'}"})
    out.append({"id": "tape_from_chat", "why": "a tape entry cannot be logged from chat yet (#6473)"})
    return out


def _context_facts(inputs: Mapping[str, Any]) -> list[dict[str, str]]:
    """Facts that never trigger a rule on their own: the body scan (noise-banded), the tape due line, steps split."""
    out = []
    st = inputs.get("steps") or {}  # steps-truth: the check-in input block (steps_split output), not a row
    if st.get("state") == MEASURED:
        out.append(
            _fact(
                "steps_split",
                f"Steps: weekdays {st.get('weekday_mean') or 0:,} mean ({st['weekday_days_at_floor']}/{st['weekday_days_measured']} at the floor), "
                f"weekend {st.get('weekend_mean') or 0:,} mean ({st['weekend_days_at_floor']}/{st['weekend_days_measured']}).",
            )
        )
    bs = inputs.get("bodyscan") or {}
    if bs.get("state") == MEASURED and bs.get("line"):
        out.append(_fact("bodyscan", f"Body scan (never a trigger alone): {bs['line']}."))
    tape = inputs.get("tape") or {}
    if tape.get("state") in ("due", "overdue", "missed_2"):
        out.append(_fact("tape_due", f"Tape and photos are {tape['state'].replace('_', ' ')} (due {tape.get('due_on')})."))
    rec = inputs.get("recovery") or {}
    if rec.get("state") == MEASURED and rec.get("down"):
        out.append(
            _fact("recovery_down", "Recovery is down two weeks running against its own 28-day baseline; conditioning progression is held.")
        )
    return out


def evaluate(
    inputs: Mapping[str, Any],
    *,
    prior: Optional[list[Mapping[str, Any]]] = None,
    prior_decision: Optional[Mapping[str, Any]] = None,
    cfg: Optional[Mapping[str, Any]] = None,
    built_at: Optional[str] = None,
) -> dict[str, Any]:
    """THE check-in for the Sunday after `inputs['saturday']`: `{rule, read, levers[<= max_levers], facts, unknowns, ...}`.
    `prior` = earlier check-in rows, newest first (the two-Sunday and three-Sunday streaks); `prior_decision` = last
    Sunday's answer row (the trial report). Pure and deterministic."""
    c = dict(cfg if cfg is not None else settings())
    saturday = str(inputs["saturday"])[:10]
    sunday = shift(saturday, 1)
    prior = [r for r in prior or [] if str(r.get("sunday") or "") < sunday]
    read = pace_read(inputs, c)
    rule, ctx = _rule(inputs, read, c, prior, sunday)
    slips = ctx.get("slips") or habits(inputs, c)
    lean_streak = 1 + _streak(prior, sunday, lambda r: r.get("rule") == LEAN_RISK) if rule == LEAN_RISK else 0
    levers: list[dict[str, Any]] = []
    extra: list[dict[str, str]] = []
    if rule == DATA_GAP:
        levers = [_gap_lever(ctx["gaps"], inputs)]
    elif rule == LEAN_RISK:
        levers, extra = lean_levers(inputs, read, c, slips)
    elif rule == BEHIND:
        levers, extra = ladder_levers(inputs, read, c, slips, prior_decision)
    elif rule == HOLD:
        levers = _nudge(inputs, c, slips)[:1]
    levers = levers[: int(c.get("max_levers") or 0)]
    for i, lv in enumerate(levers, 1):
        lv["n"] = i
    from training.training_charter import charter_version  # noqa: PLC0415

    row: dict[str, Any] = {
        "pk": PK,
        "sk": SK_PREFIX + sunday,
        "sunday": sunday,
        "read_through": saturday,
        "rule": rule,
        "week_read": READS[rule],
        "pace": read,
        "habits": slips,
        "lean_risk_sundays": lean_streak,
        "levers": levers,
        "facts": _rule_facts(rule, ctx, read, c, lean_streak) + extra + _context_facts(inputs) + trial_report(prior_decision, inputs, c),
        "unknowns": _unknowns(inputs),
        "titration_mode": "proposal" if c.get("titration_via_checkin") else "direct",
        "read_errors": dict(inputs.get("read_errors") or {}) or None,
        "version": CHECKIN_VERSION,
        "charter_version": charter_version(),
        "tier": "owner_only",
    }
    if built_at:
        row["built_at"] = built_at
    row["bullet"] = bullet(row)
    return row


# ── the trial report (performed, not committed) ─────────────────────────────────────────


def _performed(lever_id: str, inputs: Mapping[str, Any], cfg: Mapping[str, Any]) -> tuple[Optional[bool], str]:
    walks, prot, food = inputs.get("walks") or {}, inputs.get("protein") or {}, inputs.get("food") or {}
    if lever_id == "weekday_walks":
        n = walks.get("weekday_walk_days")
        return (None, "weekday walks not read") if n is None else (n >= WEEKDAY_WALKS, f"{n} weekdays with an outside walk")
    if lever_id == "weekend_long_walk":
        m = walks.get("weekend_longest_outside_min")
        return (None, "weekend walks not read") if m is None else (m >= WEEKEND_WALK_MIN[0], f"longest weekend walk {int(m)} min")
    if lever_id == "protein_days":
        d, need = prot.get("floor_days"), cfg.get("protein_days_min")
        if d is None or need is None:
            return None, "protein not measured"
        return d >= need, f"protein floor met on {d} of {prot.get('measured_days')} days"
    if lever_id == "eat_to_floor_lifting_days":
        u = food.get("lifting_days_under")
        return (None, "lifting-day intake not measured") if u is None else (u == 0, f"{u} lifting days under the served floor")
    if lever_id == "close_the_gap":
        gaps = _gaps(inputs, cfg)
        return (not gaps, "the logs are whole" if not gaps else "a log is still short")
    if lever_id == "intake_step":
        return None, "the step was applied to the week's target; adherence reads through the food logs"
    if lever_id in ("hold_conditioning", "easy_blocks_plus10", "second_hard_dose"):
        return None, "cardio effort is not measured yet, so the conditioning trial is reported as unknown"
    return None, "not measured"


def trial_report(
    prior_decision: Optional[Mapping[str, Any]], inputs: Mapping[str, Any], cfg: Optional[Mapping[str, Any]] = None
) -> list[dict[str, str]]:
    """Last Sunday's accepted levers, each reported as performed / not performed / unknown over this week's data."""
    out = []
    for a in (prior_decision or {}).get("answers") or []:
        if a.get("answer") != "yes":
            continue
        done, why = _performed(str(a.get("lever_id")), inputs, cfg if cfg is not None else settings())
        word = "performed" if done else "not performed" if done is False else "unknown"
        short = LEVERS.get(str(a.get("lever_id")), {}).get("short", a.get("lever_id"))
        out.append(
            _fact(f"trial_{a.get('lever_id')}", f"Last week's trial — {short}: {word} ({why}).", MEASURED if done is not None else ABSENT)
        )
    return out


# ── the plan-card bullet and the answer ─────────────────────────────────────────────────


def bullet(row: Mapping[str, Any]) -> str:
    """The ONE Sunday plan-card bullet: the read, pace as in / above / below the band (never a weight or a rate), the
    levers numbered, and the yes/no ask. Nothing else changes when there is no lever."""
    pace_word = PACE_WORDS.get((row.get("pace") or {}).get("position"))
    head = f"Week read: {row.get('week_read')} (pace {pace_word})."
    levers = row.get("levers") or []
    if not levers:
        return head + " Nothing changes this week."
    body = " ".join(f"{_CIRCLED[i]} {lv['short']}" for i, lv in enumerate(levers))
    return f"{head} Proposed: {body}. Reply yes/no" + (" for each." if len(levers) > 1 else ".")


_YES = frozenset({"yes", "y", "yep", "yeah", "ok", "okay", "accept", "accepted", "sure"})
_NO = frozenset({"no", "n", "nope", "decline", "declined", "skip", "pass"})


def parse_answer(text: str, n_levers: int) -> dict[int, bool]:
    """His words -> {lever number: yes?}. Accepts "yes", "no", "yes to both", "yes 1, no 2", "1 yes 2 no", "1y 2n",
    "yes ①" (the others unanswered). Pairs follow the order he used (number-first or word-first). Raises ValueError when
    nothing parses or a number is out of range — an answer that cannot be read records nothing (no answer = no change)."""
    t = str(text or "").lower().replace("①", " 1 ").replace("②", " 2 ")
    tokens = [x for x in re.findall(r"\d|[a-z]+", t) if x.isdigit() or x in _YES or x in _NO]
    if not tokens or n_levers <= 0:
        raise ValueError(f"could not read a yes or no for any of the {n_levers} levers")
    out: dict[int, bool] = {}
    if not any(x.isdigit() for x in tokens):
        if len({x in _YES for x in tokens}) != 1:
            raise ValueError("a yes and a no with no lever numbers — say which lever each one is for")
        return {i: tokens[0] in _YES for i in range(1, n_levers + 1)}
    num_first = tokens[0].isdigit()
    for a, b in zip(tokens[::2], tokens[1::2]):
        num, word = (a, b) if num_first else (b, a)
        if not num.isdigit() or word.isdigit():
            raise ValueError("pair each lever number with one yes or no")
        out.setdefault(int(num), word in _YES)
    bad = [k for k in out if not 1 <= k <= n_levers]
    if bad or not out:
        raise ValueError(f"lever number(s) {bad} not on this week's list (1..{n_levers})")
    return dict(sorted(out.items()))
