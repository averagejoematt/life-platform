"""evidence_sections.py — the evidence package's computed sections (#6407).

OWNER-PRIVATE. The judged domains, relationships, the weight slope against the plan band, trends, streaks, analogues, source conflicts,
the loss-episode history and the stored cross-domain reads, each built from the as-of record of
`intelligence.evidence_core`. `intelligence.evidence_package` is the entry point. Pure: no AWS, no clock.
"""

from __future__ import annotations

import statistics
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Mapping, Optional

from common import stats_core
from health import hr_regime_lifecycle, tdee as tdee_core, weight_trend

from intelligence.evidence_core import (
    _EXCL,
    _INSUFF,
    _MORNING,
    _NO,
    _SIG,
    _TIER_RANK,
    ABS_FLOOR,
    CONFLICT_KCAL,
    DOMAINS,
    FDR_ALPHA,
    HISTORY_MIN_EPISODE_START,
    INTAKE_AT_TARGET_PCT,
    KCAL_PER_G_PROTEIN,
    KEY_LIFTS,
    MAX_EXCLUDED_WEEK_DAYS,
    METRICS,
    MIN_ANALOGUES,
    MIN_BASE_N,
    MIN_N_EFF,
    MIN_N_PAIRS,
    MIN_PRIOR_WEEKS,
    MIN_WEEK_DAYS,
    MIN_WEEKDAY_N,
    POINTS_DEVIATION,
    POINTS_DEVIATION_STRONG,
    RELATIONSHIPS,
    SCOPE_DAY,
    SLOPE_CONFIDENCE,
    SLOPE_WINDOW_DAYS,
    STEPS_METRIC,
    UNJUDGED_DOMAINS,
    WEEK_ABS_FLOOR,
    WEEK_SD_DEVIATION,
    Z_DEVIATION,
    Z_STEPS,
    Z_STRONG,
    _confidence,
    _Known,
    _num,
    _q,
    _r,
    _Truncated,
    min_complete_food_days,
    privacy_of,
)


# ── relationships ────────────────────────────────────────────────────────────────────────────────
def _relationship_rows(K: _Known, end: date) -> list[dict]:
    rows = []
    for rid, x, y, lag, text in RELATIONSHIPS:
        xs, ys = [], []
        for d in sorted(K.v[x]):
            d2 = d + timedelta(days=lag)
            if d2 > end + timedelta(days=1) or not K.usable(x, d) or not K.usable(y, d2):
                continue
            xs.append(K.v[x][d])
            ys.append(K.v[y][d2])
        n = len(xs)
        row: dict[str, Any] = {"id": rid, "x": x, "y": y, "lag_d": lag, "what": text, "n": n}
        if n < MIN_N_PAIRS:
            row.update(status="not_emitted", why=f"n={n} under the minimum {MIN_N_PAIRS}")
        else:
            rho = stats_core.spearman_rho(xs, ys)
            ne = stats_core.effective_sample_size(xs, ys)
            if rho is None or ne < MIN_N_EFF:
                row.update(status="not_emitted", why=f"effective n={_r(ne, 0)} under the minimum {MIN_N_EFF}")
            else:
                ci = stats_core.fisher_ci(rho, ne)
                row.update(
                    rho=_r(rho, 2),
                    n_eff=_r(ne, 0),
                    p=stats_core.pearson_p_value(rho, ne),
                    ci95=[_r(ci[0], 2), _r(ci[1], 2)] if ci else None,
                )
        rows.append(row)
    adj = stats_core.bh_fdr([r.get("p") if r.get("status") != "not_emitted" else None for r in rows])
    for r, a in zip(rows, adj):
        if r.get("status") == "not_emitted":
            continue
        r["p_fdr"] = _r(a, 3)
        ci = r.get("ci95")
        if a is not None and a < FDR_ALPHA and ci and (ci[0] > 0 or ci[1] < 0):
            r["status"] = "supported"
        elif r.get("p") is not None and r["p"] < FDR_ALPHA:
            r["status"] = "weak_uncorrected"
        else:
            r["status"] = "not_distinguishable"
    return rows


def _relationships(K: _Known) -> dict:
    now = _relationship_rows(K, K.D)
    stability: dict[str, list[str]] = {}
    for i in range(4):  # the same rows truncated at the last four week-ends
        Kp = _Truncated(K, K.D - timedelta(days=7 * i))
        for r in _relationship_rows(Kp, Kp.D):
            stability.setdefault(r["id"], []).append(r["status"])
    window = f"{K.start.isoformat()}..{K.D.isoformat()}"
    emitted, withheld = {}, []
    for r in now:
        if r["status"] == "not_emitted":
            withheld.append({"id": r["id"], "why": r["why"]})
            continue
        directed = r["status"] in ("supported", "weak_uncorrected")
        row = {
            "what": r["what"],
            "kind": "associative",
            "lag_d": r["lag_d"],
            "rho": r["rho"],
            "ci95": r["ci95"],
            "n": r["n"],
            "n_eff": r["n_eff"],
            "p_fdr": r["p_fdr"],
            "status": r["status"],
            "sign": (1 if r["rho"] > 0 else -1 if r["rho"] < 0 else 0) if directed else 0,
            "supported_at_week_ends": f"{stability[r['id']].count('supported')} of 4",
            "window": window,
            "confidence": "moderate" if r["status"] == "supported" else "low",
            "privacy": max(K.privacy_for(r["x"]), K.privacy_for(r["y"]), key=lambda t: _TIER_RANK[t]),
            "sources": sorted(set(K.sources_of(r["x"])) | set(K.sources_of(r["y"]))),
            **({"as_of_uncertain": True} if {r["x"], r["y"]} & K.uncertain else {}),
        }
        if not directed:  # nothing to state about it but that it was tested: no estimate is offered for quoting
            row = {k: v for k, v in row.items() if k not in ("what", "rho", "ci95", "p_fdr", "lag_d", "supported_at_week_ends", "sources")}
        emitted[r["id"]] = row
    return {
        "rule": (
            f"Spearman over this cycle's days; emitted only at n>={MIN_N_PAIRS} and effective n>={MIN_N_EFF}; supported = BH-FDR p<{FDR_ALPHA} "
            f"across all {len(RELATIONSHIPS)} pre-registered pairs and an interval excluding 0; associative, never causal; sign 0 = no direction may be stated"
        ),
        "family_size": len(RELATIONSHIPS),
        "rows": emitted,
        "not_emitted": withheld,
    }


# ── weight rate against the plan band ────────────────────────────────────────────────────────────
def _weight_rate(K: _Known, end: date) -> Optional[dict]:
    """`health.weight_trend.weight_trajectory` over the as-of weigh-ins. The plan band is read for a
    categorical state only: its figures are never emitted (owner ruling)."""
    series = [(d.isoformat(), w) for d, w in K.v["wt"].items() if K.start <= d <= end]
    recent = [s for s in series if s[0] > (end - timedelta(days=SLOPE_WINDOW_DAYS)).isoformat()]
    if len(recent) < 10:
        return None
    ref = datetime.combine(end, datetime.min.time())
    t = weight_trend.weight_trajectory(
        series, K.v["wt"][max(K.v["wt"])], K.goal, ref_dt=ref, window_days=SLOPE_WINDOW_DAYS, confidence=SLOPE_CONFIDENCE
    )
    lo, hi = t.get("weekly_rate_ci_low"), t.get("weekly_rate_ci_high")
    if lo is None or hi is None:
        return None
    out = {
        "lb_per_wk": t["weekly_rate_lbs"],
        "ci95": [lo, hi],
        "n": len(recent),
        "window": f"{SLOPE_WINDOW_DAYS}d to {end.isoformat()}",
        "provisional": bool(t["rate_provisional"]),
    }
    floor, ceiling = K._band
    if floor is not None and ceiling is not None:
        loss, loss_lo, loss_hi = -t["weekly_rate_lbs"], -hi, -lo
        out["vs_plan_band"] = "faster_than_band" if loss > ceiling else "slower_than_band" if loss < floor else "within_band"
        out["interval_clear_of_band"] = bool(loss_lo > ceiling or loss_hi < floor)
    return out


def _band_run(K: _Known, state: Optional[str], limit: int = 7) -> int:
    """Consecutive data days ending on D with the same plan-band state, counted up to `limit`."""
    if not state:
        return 0
    run = 1
    while run < limit:
        prev = _weight_rate(_Truncated(K, K.D - timedelta(days=run)), K.D - timedelta(days=run))
        if not prev or prev.get("vs_plan_band") != state:
            break
        run += 1
    return run


# ── trends, streaks ──────────────────────────────────────────────────────────────────────────────
def _blocks(K: _Known, name: str, end: date, n_blocks: int, agg: str = "mean") -> list[list]:
    """`n_blocks` seven-day blocks ending on `end`, oldest first: `[value, n usable days, n excluded]`."""
    out = []
    for b in range(n_blocks - 1, -1, -1):
        e = end - timedelta(days=7 * b)
        days = [e - timedelta(days=i) for i in range(7)]
        skip = [
            d
            for d in days
            if d in K.no_interp[name] or (METRICS[name][2] and K.regime_floor is not None and d <= K.regime_floor and d in K.v[name])
        ]
        vals = [K.v[name][d] for d in days if d in K.v[name] and d not in skip and d >= K.start]
        if agg == "sum":
            out.append([_r(sum(vals), 0), len(vals), len(skip)])
        else:
            out.append([_r(sum(vals) / len(vals), 1) if vals else None, len(vals), len(skip)])
    return out


_TREND_METRICS = (
    ("T.recovery", "rec", "mean"),
    ("T.sleep", "sleep_h", "mean"),
    ("T.steps", "steps", "mean"),
    ("T.kcal", "kcal", "mean"),
    ("T.protein", "prot", "mean"),
    ("T.lift_volume", "vol", "sum"),
)


def _trends(K: _Known, scope: str) -> dict:
    D = K.D
    n_blocks = 4 if scope == SCOPE_DAY else 8
    T: dict[str, Any] = {}
    wr = _weight_rate(K, K.M if K.M in K.v["wt"] else D)
    rate: dict[str, Any] = {"what": f"{SLOPE_WINDOW_DAYS}-day weight slope (least squares, block-bootstrap interval)"}
    if wr:
        rate.update(wr)
        rate["consecutive_days_in_state"] = _band_run(K, wr.get("vs_plan_band"))
        rate["confidence"] = "low" if wr["provisional"] else _confidence(wr["n"], MIN_BASE_N)
    else:
        rate.update(
            n=sum(1 for d in K.v["wt"] if d > D - timedelta(days=SLOPE_WINDOW_DAYS)),
            window=f"{SLOPE_WINDOW_DAYS}d to {D.isoformat()}",
            confidence="insufficient",
        )
    rate.update(privacy=privacy_of(("withings", "weight_lbs"), ("nutrition_titration", None)), sources=["withings", "nutrition_titration"])
    T["T.weight_rate"] = rate
    for tid, name, agg in _TREND_METRICS:
        end = K.M if name in _MORNING and K.M in K.v[name] else D
        blocks = _blocks(K, name, end, n_blocks, agg)
        n = sum(b[1] for b in blocks)
        src, fld, _hr = METRICS[name]
        T[tid] = {
            "what": f"{name}, seven-day {'totals' if agg == 'sum' else 'means'} oldest to newest as [value, usable days, excluded days]",
            "blocks": blocks,
            "n": n,
            "window": f"{7 * n_blocks}d to {end.isoformat()}",
            "confidence": _confidence(n, MIN_BASE_N),
            "privacy": K.privacy_for(name),
            "sources": K.sources_of(name),
        }
    lifts = {}
    for key in KEY_LIFTS:
        ser = sorted((d, x) for d, x in K.e1rm[key].items() if K.start <= d <= D)[-6:]
        if ser:
            lifts[key] = [[d.isoformat()[5:], _r(x, 0)] for d, x in ser]
    n_l = sum(len(s) for s in lifts.values())
    T["T.key_lifts"] = {
        "what": "estimated one-rep max (Epley, best working set of ten reps or fewer) at the last sessions of each lift, lb",
        "sessions": lifts,
        "n": n_l,
        "window": f"last six sessions of each lift to {D.isoformat()}",
        "confidence": _confidence(n_l, 6),
        "privacy": privacy_of(("hevy", None)),
        "sources": ["hevy"],
    }
    end_w = K.M if K.M in K.v["wt"] else D

    def med7(name: str, e: date) -> Optional[float]:
        vals = [K.v[name][e - timedelta(days=i)] for i in range(7) if (e - timedelta(days=i)) in K.v[name]]
        return statistics.median(vals) if len(vals) >= 4 else None

    w1, w0, f1, f0 = med7("wt", end_w), med7("wt", end_w - timedelta(days=28)), med7("ffm", end_w), med7("ffm", end_w - timedelta(days=28))
    lean: dict[str, Any] = {
        "what": "share of the 28-day weight change that bioimpedance assigns to fat-free mass (noisy, hydration-sensitive)",
        "window": f"28d to {end_w.isoformat()}",
    }
    if w1 is not None and w0 is not None and f1 is not None and f0 is not None and (w0 - w1) > 2:
        lean.update(
            weight_change_lb=_r(w1 - w0, 1),
            fat_free_change_lb=_r(f1 - f0, 1),
            lean_share_pct=_r(100 * (f0 - f1) / (w0 - w1), 0),
            n=8,
            confidence="low",
        )
    else:
        lean.update(n=0, confidence="insufficient")
    lean.update(privacy=privacy_of(("withings", "fat_free_mass_lbs")), sources=["withings"])
    T["T.lean_share"] = lean
    return T


def _streaks(K: _Known) -> dict:
    D, M, v = K.D, K.M, K.v
    S: dict[str, Any] = {}

    def item(what: str, n: int, window: str, sources: list, pairs: tuple, **extra: Any) -> dict:
        return {
            "what": what,
            "n": n,
            "window": window,
            "confidence": "moderate",
            "privacy": privacy_of(*pairs),
            "sources": sources,
            **extra,
        }

    gap, d = 0, D
    while d >= K.start and K.food_state.get(d) != "complete":
        gap += 1
        d -= timedelta(days=1)
    S["S.food_gap"] = item(
        "consecutive days up to the data day with no complete food day readable",
        gap,
        f"to {D.isoformat()}",
        ["macrofactor"],
        (("macrofactor", None),),
        days=gap,
    )
    end = M if M in v["sleep_h"] else D
    n, d = 0, end
    while d in v["sleep_h"] and v["sleep_h"][d] < 7.0:
        n += 1
        d -= timedelta(days=1)
    S["S.short_sleep"] = item(
        "consecutive nights under 7.0 h", n, f"to {end.isoformat()}", ["whoop"], (("whoop", "sleep_duration_hours"),), nights=n
    )
    n, d = 0, M
    while d not in v["wt"] and n < 30:
        n += 1
        d -= timedelta(days=1)
    S["S.no_weigh_in"] = item("days since the last weigh-in", n, f"to {M.isoformat()}", ["withings"], (("withings", "weight_lbs"),), days=n)
    s7 = sum(1 for i in range(7) if (D - timedelta(days=i)) in v["vol"])
    S["S.sessions_7d"] = item(
        "lifting sessions in the 7 days to the data day", s7, f"7d to {D.isoformat()}", ["hevy"], (("hevy", None),), sessions=s7
    )
    days14 = [D - timedelta(days=i) for i in range(14)]
    kc = [v["kcal"][d] for d in days14 if d in v["kcal"]]
    pr = [v["prot"][d] for d in days14 if d in v["prot"]]
    since = K.kcal_target_since  # intake against the target only over the days it was in effect
    kc_t = [v["kcal"][d] for d in days14 if d in v["kcal"] and since and d.isoformat() >= since]
    S["S.intake_14d"] = {
        "what": "complete food days in the 14 days to the data day (the shared day-state rule)",
        "n": len(kc),
        "window": f"14d to {D.isoformat()}",
        "confidence": _confidence(len(kc), min_complete_food_days(14)),
        "kcal_mean": _r(sum(kc) / len(kc), 0) if kc else None,
        "protein_mean_g": _r(sum(pr) / len(pr), 0) if pr else None,
        "kcal_target": K.kcal_target,
        "kcal_target_effective_from": since,
        "kcal_mean_in_target_period": _r(sum(kc_t) / len(kc_t), 0) if kc_t else None,
        "n_in_target_period": len(kc_t),
        "protein_floor_g": K.protein_floor,
        "food_days": {s: sum(1 for d in days14 if K.food_state.get(d) == s) for s in ("complete", "partial", "missing")},
        "privacy": privacy_of(("macrofactor", None), ("nutrition_titration", None)),
        "sources": ["macrofactor", "nutrition_titration", "computed_metrics"],
    }
    return S


# ── analogues: what followed the last times a condition held ─────────────────────────────────────
# (condition, metric, quantile, side, anchored on the morning). Cut-offs are the owner's own p10/p90
# over the last 90 days, needing 30 values. Descriptive counts and medians, not a tested effect.
_CONDITIONS = (
    ("high_steps", "steps", 0.9, "hi", False),
    ("low_steps", "steps", 0.1, "lo", False),
    ("high_strain", "strain", 0.9, "hi", False),
    ("low_kcal", "kcal", 0.1, "lo", False),
    ("high_kcal", "kcal", 0.9, "hi", False),
    ("short_sleep", "sleep_h", 0.1, "lo", True),
    ("late_onset", "onset", 0.9, "hi", True),
)
# outcome id, metric, lag days from the anchor, the deviation topic it speaks to
_OUTCOMES_DAY = (("rec_next", "rec", 1, "dev:rec"), ("dW_next", "dW", 1, "dev:weight_change"), ("sleep_next", "sleep_h", 1, "dev:sleep_h"))
_OUTCOMES_MORNING = (("rec_following", "rec", 1, None), ("sleep_following", "sleep_h", 1, None))


def _analogues(K: _Known) -> dict:
    out: dict[str, Any] = {}
    for cond, name, p, side, morning in _CONDITIONS:
        anchor = K.M if morning else K.D
        if anchor not in K.v[name] or anchor in K.no_interp[name]:
            continue
        vals = K.window(name, anchor, 90)
        if len(vals) < 30:
            continue
        cut = _q(vals, p)

        def holds(x: float) -> bool:
            return x >= cut if side == "hi" else x <= cut

        if not holds(K.v[name][anchor]):
            continue
        hits = [d for d in sorted(K.v[name]) if K.start <= d < anchor and K.usable(name, d) and holds(K.v[name][d])]
        src, fld, _hr = METRICS[name]
        row: dict[str, Any] = {
            "condition": f"{cond} on {anchor.isoformat()}",
            "n": len(hits),
            "window": f"{K.start.isoformat()}..{anchor.isoformat()}",
            "kind": "descriptive",
            "sources": K.sources_of(name),
            "privacy": K.privacy_for(name),
        }
        if len(hits) < MIN_ANALOGUES:
            row.update(confidence="insufficient", why=f"{len(hits)} earlier occurrence(s); minimum {MIN_ANALOGUES}")
            out[f"A.{cond}"] = row
            continue
        row["confidence"], row["followed_by"] = "low", {}
        for oid, om, lag, speaks_to in _OUTCOMES_MORNING if morning else _OUTCOMES_DAY:

            def outcome(d: date, om: str = om, lag: int = lag) -> Optional[float]:
                d2 = d + timedelta(days=lag)
                return K.v[om][d2] if K.usable(om, d2) else None

            got = [x for x in (outcome(h) for h in hits) if x is not None]
            every = [x for x in (outcome(K.start + timedelta(days=i)) for i in range((anchor - K.start).days)) if x is not None]
            if len(got) < MIN_ANALOGUES or not every:
                continue
            target = anchor + timedelta(days=lag)
            now = K.v[om].get(target) if target <= K.M and target not in K.no_interp[om] else None
            nd = 0 if om == "steps" else 1
            row["followed_by"][oid] = {
                "n": len(got),
                "median": _r(statistics.median(got), nd),
                "q25": _r(_q(got, 0.25), nd),
                "q75": _r(_q(got, 0.75), nd),
                "all_days_median": _r(statistics.median(every), nd),
                "all_days_n": len(every),
                "all_days_iqr": _r(_q(every, 0.75) - _q(every, 0.25), nd),
                "this_time": _r(now, nd),
                "speaks_to": speaks_to,
            }
            row["privacy"] = max(row["privacy"], K.privacy_for(om), key=lambda t: _TIER_RANK[t])
        out[f"A.{cond}"] = row
    return out


# ── source conflicts ─────────────────────────────────────────────────────────────────────────────
def _conflicts(K: _Known, wr: Mapping[str, Any]) -> dict:
    """Do logged intake, measured expenditure and the scale agree, over the last 28 days? The scale's
    side is `health.tdee.tdee_from_trend` (3,500 kcal a pound is a convention). None of the three is
    ground truth, and the package says which is off only when the data can: it cannot."""
    D = K.D
    days = [D - timedelta(days=i) for i in range(28)]
    kc = [K.v["kcal"][d] for d in days if d in K.v["kcal"]]
    burn = [K.v["burn"][d] for d in days if d in K.v["burn"]]
    item: dict[str, Any] = {
        "what": "logged intake, watch-measured expenditure and the scale over the last 28 days",
        "n": len(kc),
        "window": f"28d to {D.isoformat()}",
        "complete_food_days": len(kc),
        "watch_days": len(burn),
        "privacy": privacy_of(("macrofactor", None), ("withings", "weight_lbs"), ("apple_health", "active_calories")),
        "sources": [METRICS[m][0] for m in ("kcal", "wt", "burn")],
    }
    need = min_complete_food_days(28)
    rate = wr.get("lb_per_wk")
    if rate is None or len(kc) < need or len(burn) < need:
        item.update(confidence="insufficient", why=f"needs a weight slope and {need} complete food days and watch days of 28")
        return {"K.energy_balance": item}
    intake = sum(kc) / len(kc)
    back = tdee_core.tdee_from_trend(intake, rate) or {}
    watch = sum(burn) / len(burn)
    implied = _num(back.get("tdee"))
    if implied is None:
        item.update(confidence="insufficient", why="the scale-implied expenditure could not be computed")
        return {"K.energy_balance": item}
    item.update(
        confidence="low",
        logged_intake_kcal=_r(intake, 0),
        scale_implied_expenditure_kcal=_r(implied, 0),
        watch_expenditure_kcal=_r(watch, 0),
        watch_minus_scale_implied_kcal=_r(watch - implied, 0),
        loss_watch_and_log_would_predict_lb_wk=_r((watch - intake) * 7.0 / tdee_core.KCAL_PER_LB_FAT, 1),
        loss_on_the_scale_lb_wk=_r(-rate, 1),
        in_conflict=bool(abs(watch - implied) >= CONFLICT_KCAL),
        resolvable_from_data=False,
    )
    if K.kcal_target:  # the same cross-check at the TARGET instead of the logged intake, beside the observed loss
        item.update(
            kcal_target=K.kcal_target,
            loss_at_target_vs_watch_expenditure_lb_wk=_r((watch - K.kcal_target) * 7.0 / tdee_core.KCAL_PER_LB_FAT, 1),
            loss_at_target_vs_scale_implied_expenditure_lb_wk=_r((implied - K.kcal_target) * 7.0 / tdee_core.KCAL_PER_LB_FAT, 1),
        )
    return {"K.energy_balance": item}


def _goals(K: _Known) -> dict:
    """The numerical goals and the arithmetic between them, computed here so that a model reads the results and
    never redoes the sums (week scope). Each fact is its own item; one that lacks an input is
    `insufficient_evidence` with the reason. Assumptions are named parameters (`KCAL_PER_G_PROTEIN`,
    `INTAKE_AT_TARGET_PCT`, the advisory `protein_share_advisory_pct`), stated in the item and not argued. The loss the target
    would imply against each expenditure estimate is on `K.energy_balance`, beside the observed loss. The plan
    band for weight is not here: its figures are never emitted."""
    D = K.D
    days = [D - timedelta(days=i) for i in range(6, -1, -1)]
    window = f"{days[0].isoformat()}..{D.isoformat()}"
    kc = [K.v["kcal"][d] for d in days if d in K.v["kcal"]]
    need = min_complete_food_days(7)
    enough = len(kc) >= need
    mean = sum(kc) / len(kc) if kc else None
    target, floor = K.kcal_target, K.protein_floor
    food = {s: sum(1 for d in days if K.food_state.get(d) == s) for s in ("complete", "partial", "missing")}
    thin = f"{len(kc)} complete food day(s) of 7; minimum {need}; missing food is not evidence of what was eaten"
    # adherence is judged only over the days the target was IN EFFECT (owner ruling 2026-11-29), not from its decision
    eff = [d for d in days if K.kcal_target_since and d.isoformat() >= K.kcal_target_since]
    kc_t = [K.v["kcal"][d] for d in eff if d in K.v["kcal"]]
    need_t = min_complete_food_days(len(eff)) if eff else need
    enough_t = bool(eff) and len(kc_t) >= need_t
    mean_t = sum(kc_t) / len(kc_t) if kc_t else None
    period = f"{eff[0].isoformat()}..{D.isoformat()}" if eff else None
    thin_t = (
        f"{len(kc_t)} complete food day(s) of {len(eff)} in the target's effective period ({period}); minimum {need_t}; "
        "missing food is not evidence of what was eaten"
        if eff
        else "the target in force took effect after this week"
    )

    def item(what: str, sources: list, **fields: Any) -> dict:
        base = {"what": what, "n": len(kc), "window": window, "sources": sources, "privacy": privacy_of(*((s, None) for s in sources))}
        return {**base, **fields}

    def lacking(what: str, sources: list, why: str) -> dict:
        return item(what, sources, state=_INSUFF, confidence="insufficient", why=why)

    G: dict[str, Any] = {}
    what = "the calorie target in force, where it comes from and what it is being compared with"
    if target:
        G["G.calorie_target"] = item(
            what,
            ["nutrition_titration", "macrofactor"],
            state=_NO,
            confidence="recorded",
            kcal_target=target,
            provenance=f"the weekly titration record {K.kcal_target_row}",
            decided_on=K.kcal_target_decided_on,
            effective_from=K.kcal_target_since,
            applies_from=K.kcal_target_since,
            applies_through=D.isoformat(),
            effective_period_in_week=period,
            complete_food_days_compared=len(kc_t),
            food_days=food,
            comparison_reliable=enough_t,
            **({} if enough_t else {"limitation": thin_t}),
            **({"next_target": {k: K.kcal_target_next[k] for k in ("kcal", "decided_on", "effective_from")}} if K.kcal_target_next else {}),
        )
    else:
        G["G.calorie_target"] = lacking(what, ["nutrition_titration"], "no titration record readable at as_of carries a calorie target")
    what = "mean logged intake on complete days against the calorie target"
    if not target or mean_t is None or not enough_t:
        G["G.intake_vs_target"] = lacking(what, ["macrofactor", "nutrition_titration"], thin_t if target else "no calorie target on record")
    else:
        diff = mean_t - target
        pct = 100.0 * diff / target
        G["G.intake_vs_target"] = item(
            what,
            ["macrofactor", "nutrition_titration"],
            state=_NO,
            confidence=_confidence(len(kc_t), need),
            n=len(kc_t),
            window=period,
            mean_intake_kcal=_r(mean_t, 0),
            kcal_target=target,
            difference_kcal=_r(diff, 0),
            difference_pct=_r(pct, 0),
            relation="at" if abs(pct) <= INTAKE_AT_TARGET_PCT else "under" if diff < 0 else "over",
            at_means_within_pct=INTAKE_AT_TARGET_PCT,
        )
    what = "the protein floor as calories and as a share of calories, at the mean intake and at the target"
    if not floor:
        G["G.protein_floor_share"] = lacking(what, ["computed_metrics"], "no protein floor on record")
    else:
        floor_kcal = floor * KCAL_PER_G_PROTEIN
        G["G.protein_floor_share"] = item(
            what,
            ["computed_metrics", "macrofactor", "nutrition_titration"],
            state=_NO if (enough or target) else _INSUFF,
            confidence=_confidence(len(kc), need) if enough else "recorded" if target else "insufficient",
            protein_floor_g=floor,
            kcal_per_g_protein=KCAL_PER_G_PROTEIN,
            protein_floor_kcal=_r(floor_kcal, 0),
            share_of_target_pct=_r(100.0 * floor_kcal / target, 0) if target else None,
            share_of_mean_intake_pct=_r(100.0 * floor_kcal / mean, 0) if enough and mean else None,
            mean_intake_kcal=_r(mean, 0) if enough else None,
            **({} if enough else {"limitation": thin}),
            **(
                {}
                if (enough or target)
                else {"why": "neither a calorie target nor enough complete food days to express the floor as a share"}
            ),
        )
    what = "the protein floor as a share of calories at the target and at current intake: arithmetic only"
    if not floor or not target:
        G["G.floor_and_target"] = lacking(
            what, ["computed_metrics", "nutrition_titration"], "needs both a protein floor and a calorie target on record"
        )
    else:
        floor_kcal = floor * KCAL_PER_G_PROTEIN
        at_target = 100.0 * floor_kcal / target
        at_intake = 100.0 * floor_kcal / mean if enough and mean else None
        ref = K.protein_share_advisory_pct

        def versus(share: Optional[float]) -> Optional[str]:
            if share is None:
                return None
            return f"{'above' if round(share) > ref else 'at or below'} the advisory reference of {ref:g}%"

        G["G.floor_and_target"] = item(
            what,
            ["computed_metrics", "nutrition_titration", "macrofactor"],
            state=_NO,
            confidence="recorded",
            protein_floor_kcal=_r(floor_kcal, 0),
            floor_share_of_target_pct=_r(at_target, 0),
            floor_share_of_mean_intake_pct=_r(at_intake, 0),
            fits_within_target=bool(at_target <= 100.0),  # feasibility is the share of calories at or under 100%, nothing else
            advisory_reference_pct=ref,
            at_target_vs_advisory_reference=versus(at_target),
            at_intake_vs_advisory_reference=versus(at_intake),
            advisory_reference_note="a configurable comparison figure; it does not decide whether the floor fits the target",
        )
    return G


# ── personal history: the stored loss episodes, in the form their validation supports ────────────
def _history(K: _Known) -> dict:
    """Earlier loss episodes from the stored `weight_episodes` rows (`episode-detect`), descriptive.

    WHAT THE VALIDATION FOUND (2026-11-29, private): an episode's end is recorded only once the
    smoothed weight has risen 12 lb off its low, so "episodes followed by a regain" can never be
    fewer than all of them — it held at every threshold tried and is a property of the
    segmentation, not a finding. The regain figures are therefore NOT emitted. What the rows do
    support is how long and how fast earlier episodes ran, which is what is stated, with the current
    cycle placed against it and a question for the owner rather than a warning. The rows' `outcome`
    field has the same construction and is not read either. Their `confidence` field holds one fixed
    value on every row: a placeholder, never read as a rating of an episode (the item's own
    confidence is this module's, from the number of episodes). Rows before 2020 carry no reliable
    activity record, and no food log exists before late 2025, so no episode is comparable on how it
    was run. Owner ruling 2026-11-29: no regain or outcome statistic, and no alternative
    maintenance calculation, appears in any package."""
    eps = sorted(
        (
            r
            for r in K.rows["weight_episodes"]
            if r.get("type") == "loss"
            and HISTORY_MIN_EPISODE_START <= str(r.get("start_date", ""))
            and str(r.get("end_date", "9")) < K.start.isoformat()
        ),
        key=lambda r: str(r.get("start_date")),
    )
    weeks = [w for w in (_num(r.get("duration_wk")) for r in eps) if w is not None]
    rates = [x for x in (_num(r.get("rate_lb_wk")) for r in eps) if x is not None]
    item: dict[str, Any] = {
        "what": "earlier loss episodes of 15 lb or more in the stored record since 2018: how long and how fast they ran",
        "kind": "descriptive",
        "n": len(eps),
        "window": f"{HISTORY_MIN_EPISODE_START}..{K.start.isoformat()}",
        "privacy": privacy_of(("weight_episodes", None), ("withings", "weight_lbs")),
        "sources": ["weight_episodes"],
        "as_of_uncertain": True,
    }
    if len(eps) < MIN_ANALOGUES or len(weeks) < MIN_ANALOGUES:
        item.update(confidence="insufficient", why=f"{len(eps)} stored episode(s); minimum {MIN_ANALOGUES}")
        return {"H.loss_episodes": item}
    week_now = (K.D - K.start).days // 7 + 1
    longer = sum(1 for w in weeks if w > week_now)
    item.update(
        confidence="low",
        median_weeks=_r(statistics.median(weeks), 0),
        longest_weeks=_r(max(weeks), 0),
        median_rate_lb_wk=_r(statistics.median(rates), 1) if rates else None,
        this_cycle_week=week_now,
        earlier_episodes_still_running_at_this_week=longer,
        not_a_prediction=True,
        regain_statistics="not emitted: an episode ends, by construction, only once weight has risen off its low",
        limits=[
            "the stored rows carry one fixed confidence value on every episode: it is a placeholder, not an assessment of any one of them",
            "no food log exists before late 2025 and activity rows before 2020 are unreliable, so episodes are not comparable on how they were run",
            "goals and circumstances of earlier episodes are not recorded",
        ],
        question=(
            f"This cycle is in week {week_now}. {len(eps) - longer} of the {len(eps)} earlier episodes had already reached their low by this week. "
            "What would make this one sustainable past the point where earlier ones stopped?"
        ),
    )
    # The signature is what `communicate` is judged on. It moves only when the number of stored episodes changes or
    # this cycle passes a MILESTONE against them (it outlasts the median earlier episode, then the longest). The
    # count of episodes still running drifts down most weeks; it is stated in the item and is NOT in the signature,
    # or the history would be restated every week.
    median_w, longest_w = statistics.median(weeks), max(weeks)
    milestone = "past_longest" if week_now > longest_w else "past_median" if week_now > median_w else "within_median"
    item["milestone"] = milestone
    item["signature"] = f"{len(eps)}:{milestone}"
    return {"H.loss_episodes": item}


def _stored(K: _Known) -> dict:
    """Stored cross-domain computation written by other jobs, read as stored (week scope)."""
    out: dict[str, Any] = {}
    rows = sorted(K.rows["weekly_correlations"], key=lambda r: str(r.get("computed_at", "")))
    if rows:
        r = rows[-1]
        sig = sorted(
            (
                {
                    "pair": k,
                    "r": _r(_num(c.get("pearson_r")), 2),
                    "n": int(_num(c.get("n_days")) or 0),
                    "n_eff": _r(_num(c.get("n_eff")), 0),
                    "p_fdr": _r(_num(c.get("p_value_fdr")), 3),
                }
                for k, c in (r.get("correlations") or {}).items()
                if isinstance(c, Mapping) and c.get("fdr_significant") and _num(c.get("pearson_r")) is not None
            ),
            key=lambda x: (-abs(x["r"] or 0.0), x["pair"]),
        )[:5]
        out["Q.correlations"] = {
            "what": "weekly-correlation-compute, newest stored row: same-day and one-day-lag Pearson pairs significant after FDR within its own family",
            "kind": "associative",
            "pairs": sig,
            "n": int(_num(r.get("n_pairs")) or 0),
            "window": f"{r.get('start_date')}..{r.get('end_date')}",
            "confidence": "low",
            "privacy": "owner_only",  # the stored family mixes owner-only sources; tagged at the strictest tier
            "sources": ["weekly_correlations"],
        }
    hyp = [
        h
        for h in K.rows["hypotheses"]
        if h.get("deterministic_verdict")
        and (_num(h.get("n_condition")) or 0) >= MIN_ANALOGUES
        and (_num(h.get("n_comparison")) or 0) >= MIN_ANALOGUES
    ]
    if hyp:
        last = sorted(hyp, key=lambda h: str(h.get("sk", "")))[-4:]
        out["Q.hypotheses"] = {
            "what": "hypothesis-engine rows with a deterministic verdict and five or more days an arm; verdicts are as stored now (rows are updated in place)",
            "rows": [
                {
                    "id": str(h.get("hypothesis_id") or h.get("sk")),
                    "verdict": str(h["deterministic_verdict"]),
                    "n_condition": int(_num(h.get("n_condition")) or 0),
                    "n_comparison": int(_num(h.get("n_comparison")) or 0),
                }
                for h in last
            ],
            "n": len(last),
            "window": "stored to as_of",
            "confidence": "low",
            "privacy": "owner_only",
            "sources": ["hypotheses"],
            "as_of_uncertain": True,
        }
    return out


# ── domains ──────────────────────────────────────────────────────────────────────────────────────
def _exclusion(K: _Known, name: str, days: Iterable[date]) -> Optional[dict]:
    """The contextual event that makes `name` not interpretable on any of `days`, else None."""
    hr = METRICS[name][2]
    wanted = set(days)
    for e in K.events:
        if (e["affects"] == "all" or (e["affects"] == "hr" and hr)) and wanted & set(e["days"]):
            return e
    return None


def _unsettled(state: Optional[Mapping[str, Any]]) -> bool:
    """A heart-rate baseline that may not be compared against: forming, or waiting on the owner's review."""
    return state is not None and state["state"] in (hr_regime_lifecycle.BASELINE_FORMING, hr_regime_lifecycle.BASELINE_UNRESOLVED)


def _baseline_view(state: Mapping[str, Any]) -> dict:
    keys = ("state", "n", "needed", "regime_entry", "regime_exit", "cause", "ended_by_owner")
    return {k: state[k] for k in keys if k in state}


def _steps_weekday(K: _Known, D: date) -> tuple[Optional[float], int, Optional[float]]:
    """Steps are bimodal by weekday, so the baseline is the same weekday over the last eight weeks."""
    days = [D - timedelta(days=7 * i) for i in range(1, 9)]
    series = K.v[STEPS_METRIC]  # steps-truth: resolved by common.metric_truth in the as-of record
    vals = [series[d] for d in days if d in series and d >= K.start and d not in K.no_base[STEPS_METRIC]]
    x = series.get(D)
    if x is None or len(vals) < MIN_WEEKDAY_N:
        return None, len(vals), None
    med = statistics.median(vals)
    mad = statistics.median([abs(a - med) for a in vals]) * 1.4826
    return ((x - med) / mad if mad > 0 else None), len(vals), med


def _domains_day(K: _Known) -> tuple[dict, list[dict]]:
    D, M, v = K.D, K.M, K.v
    dom: dict[str, Any] = {}
    topics: list[dict] = []
    for did, name, label, unit, morning, _reports in DOMAINS:
        src, fld, _hr = METRICS[name]
        anchor = (M if M in v[name] else D if name == "wt" and D in v["wt"] else M) if morning else D
        item: dict[str, Any] = {
            "what": f"{label}{f' ({unit})' if unit else ''}",
            "date": anchor.isoformat(),
            "sources": K.sources_of(name),
            "privacy": K.privacy_for(name),
        }
        if name in K.uncertain:
            item["as_of_uncertain"] = True
        window = f"28d to {anchor.isoformat()}"
        ev = _exclusion(K, name, [anchor])
        value = v[name].get(anchor)
        if name == "kcal":
            fs = K.food_state.get(D, "missing")
            item["food_day_state"] = fs
            if fs != "complete":
                value = None
        state, reason, points, text = _NO, None, 0, ""
        if ev is not None:
            state, reason = _EXCL, f"{ev['kind']} recorded {ev['date']} ({ev['id']}): not comparable with the baseline"
            item.update(v=_r(value, 1), n=0, window=window, confidence="not_interpreted", excluded_by=ev["id"])
        elif value is None:
            state = _INSUFF
            reason = (
                f"food for {D.isoformat()} is {item.get('food_day_state')}: nothing about that day's intake can be concluded, and missing food is not evidence of what was eaten"
                if name == "kcal"
                else f"no reading readable at as_of for {anchor.isoformat()}"
            )
            item.update(v=None, n=0, window=window, confidence="insufficient")
        elif name == "wt":
            item.update(v=_r(value, 1))
            change = v["dW"].get(anchor)
            b = K.base("dW", anchor, change)
            item.update(
                change_vs_prev_day=_r(change, 1), change_z=b["z"], n=b["n28"], window=window, confidence=_confidence(b["n28"], MIN_BASE_N)
            )
            if change is None or b["z"] is None:
                state, reason = _INSUFF, f"no previous-day weigh-in or under {MIN_BASE_N} daily changes in the window (n={b['n28']})"
            elif abs(b["z"]) >= Z_DEVIATION and abs(change) >= ABS_FLOOR["dW"]:
                state, points = _SIG, POINTS_DEVIATION_STRONG if abs(b["z"]) >= Z_STRONG else POINTS_DEVIATION
                text = f"weight {change:+.1f} lb overnight (robust z {b['z']:+.1f} against {b['n28']} daily changes)"
        elif name == "steps":
            z, n_w, med = _steps_weekday(K, D)
            item.update(
                v=_r(value, 0),
                same_weekday_median=_r(med, 0),
                z=_r(z, 1),
                n=n_w,
                window=f"same weekday, 8 weeks to {D.isoformat()}",
                confidence=_confidence(n_w, MIN_WEEKDAY_N),
            )
            if z is None or med is None:
                state, reason = _INSUFF, f"under {MIN_WEEKDAY_N} earlier same weekdays (n={n_w})"
            elif abs(z) >= Z_STEPS and n_w >= 6 and abs(value - med) >= ABS_FLOOR[STEPS_METRIC]:
                state, points = _SIG, POINTS_DEVIATION
                text = f"steps {value:.0f} against a same-weekday median of {med:.0f} (n={n_w}, robust z {z:+.1f})"
        else:
            b = K.base(name, anchor, value)
            item.update(
                v=b["v"],
                med28=b["med28"],
                med90=b["med90"],
                n90=b["n90"],
                z=b["z"],
                n=b["n28"],
                window=window,
                confidence=_confidence(b["n28"], MIN_BASE_N),
            )
            if name == "kcal":
                p = K.base("prot", D, v["prot"].get(D))
                item["protein_g"] = {"v": p["v"], "med28": p["med28"], "n": p["n28"]}
            forming = K.hr_baseline_state(name, anchor)
            if forming and forming["state"] != hr_regime_lifecycle.BASELINE_RELIABLE:
                item["baseline_state"] = _baseline_view(forming)
            if b["z"] is None or b["med28"] is None or _unsettled(forming):
                state = _INSUFF
                reason = (
                    forming["wording"]
                    if forming and "wording" in forming and forming["state"] != hr_regime_lifecycle.BASELINE_RELIABLE
                    else f"baseline has {b['n28']} values; minimum {MIN_BASE_N}"
                )
            elif abs(b["z"]) >= Z_DEVIATION and abs(value - b["med28"]) >= ABS_FLOOR.get(name, 0.0):
                state, points = _SIG, POINTS_DEVIATION_STRONG if abs(b["z"]) >= Z_STRONG and name != "kcal" else POINTS_DEVIATION
                text = f"{label} {b['v']} against a 28-day median of {b['med28']} (n={b['n28']}, robust z {b['z']:+.1f})"
        item["state"] = state
        dom[did] = item
        tid = {"wt": "dev:weight_change"}.get(name, f"dev:{name}")
        topics.append(
            _topic(
                tid,
                state,
                points if state == _SIG else 0,
                text or reason or f"{label}: inside its usual range",
                [did],
                domain=did,
                reason=reason,
            )
        )
    for did, name, label in UNJUDGED_DOMAINS:
        src, fld, _hr = METRICS[name]
        b = K.base(name, D, v[name].get(D))
        ev = _exclusion(K, name, [D])
        item = {
            "what": label,
            "date": D.isoformat(),
            "v": b["v"],
            "judged": False,
            "why_not_judged": "no deviation rule was set for this domain; value and baseline only",
            "sources": K.sources_of(name),
            "privacy": K.privacy_for(name),
        }
        item.update(n=b["n28"], window=f"28d to {D.isoformat()}", confidence="not_interpreted" if ev else _confidence(b["n28"], MIN_BASE_N))
        if ev:
            item["excluded_by"] = ev["id"]
        else:
            item.update(med28=b["med28"])
        if name == "vol":
            item.update(session=K.sessions.get(D), working_sets=_r(v["sets"].get(D), 0), load_ratio=_r(v["acwr"].get(D), 2))
        dom[did] = item
    return dom, topics


def _domains_week(K: _Known, trends: Mapping[str, Any]) -> tuple[dict, list[dict]]:
    D = K.D
    days = [D - timedelta(days=i) for i in range(6, -1, -1)]
    dom: dict[str, Any] = {}
    topics: list[dict] = []
    for did, name, label, unit, _morning, _reports in DOMAINS:
        src, fld, _hr = METRICS[name]
        blocks = _blocks(K, name, D, MIN_PRIOR_WEEKS * 2 + 1)
        this, prior = blocks[-1], [b for b in blocks[:-1] if b[0] is not None and b[1] >= MIN_WEEK_DAYS and b[2] <= MAX_EXCLUDED_WEEK_DAYS]
        need = min_complete_food_days(7) if name == "kcal" else MIN_WEEK_DAYS
        item: dict[str, Any] = {
            "what": f"{label}{f' ({unit})' if unit else ''}, mean of the week",
            "week_mean": this[0],
            "n": this[1],
            "days_excluded": this[2],
            "window": f"{days[0].isoformat()}..{D.isoformat()}",
            "prior_weeks_n": len(prior),
            "sources": K.sources_of(name),
            "privacy": K.privacy_for(name),
        }
        if name == "kcal":
            item["food_days"] = {s: sum(1 for d in days if K.food_state.get(d) == s) for s in ("complete", "partial", "missing")}
        if name in K.uncertain:
            item["as_of_uncertain"] = True
        state, reason, points, text = _NO, None, 0, ""
        ev = _exclusion(K, name, days)
        forming = K.hr_baseline_state(name, D + timedelta(days=1))
        if this[2] > MAX_EXCLUDED_WEEK_DAYS and ev is not None:
            state, reason = (
                _EXCL,
                f"{this[2]} of 7 days fall under {ev['kind']} recorded {ev['date']} ({ev['id']}): the week is not comparable",
            )
            item.update(confidence="not_interpreted", excluded_by=ev["id"])
            item.pop("week_mean")
        elif this[0] is None or this[1] < need or len(prior) < MIN_PRIOR_WEEKS or _unsettled(forming):
            short = this[0] is None or this[1] < need
            state, reason = _INSUFF, (
                f"{this[1]} usable day(s) of 7; minimum {need}"
                + ("; missing food is not evidence of what was eaten" if name == "kcal" else "")
                if short
                else f"{len(prior)} earlier usable week(s); minimum {MIN_PRIOR_WEEKS}"
            )
            if forming is not None and _unsettled(forming):
                reason = f"{forming['wording']} ({reason})"
                item["baseline_state"] = _baseline_view(forming)
            item["confidence"] = "insufficient"
        else:
            vals = [b[0] for b in prior]
            mean, sd = sum(vals) / len(vals), statistics.pstdev(vals)
            diff = this[0] - mean
            item.update(
                prior_mean=_r(mean, 1),
                prior_sd=_r(sd, 1),
                diff=_r(diff, 1),
                diff_in_sd=_r(diff / sd, 1) if sd > 0 else None,
                confidence=_confidence(len(prior), MIN_PRIOR_WEEKS),
            )
            if name != "wt" and sd > 0 and abs(diff) / sd >= WEEK_SD_DEVIATION and abs(diff) >= WEEK_ABS_FLOOR.get(name, 0.0):
                state, points = _SIG, POINTS_DEVIATION
                text = (
                    f"{label}: week mean {this[0]} against {_r(mean, 1)} over the {len(prior)} weeks before ({_r(diff / sd, 1)} weekly SDs)"
                )
        item["state"] = state
        dom[did] = item
        topics.append(
            _topic(
                f"dev:{name}",
                state,
                points,
                text or reason or f"{label}: inside its usual range for a week",
                [did],
                domain=did,
                reason=reason,
            )
        )
    for did, name, label in UNJUDGED_DOMAINS:
        src, fld, _hr = METRICS[name]
        vals = [K.v[name][d] for d in days if d in K.v[name]]
        dom[did] = {
            "what": f"{label}, the week",
            "judged": False,
            "why_not_judged": "no deviation rule was set for this domain; value only",
            "n": len(vals),
            "window": f"{days[0].isoformat()}..{D.isoformat()}",
            "confidence": "not_interpreted",
            "value": _r(sum(vals), 0) if name == "vol" else (_r(sum(vals) / len(vals), 0) if vals else None),
            "sources": K.sources_of(name),
            "privacy": K.privacy_for(name),
        }
    return dom, topics


# ── topics, memory, materiality, verdict ─────────────────────────────────────────────────────────
def _topic(
    tid: str,
    state: str,
    points: int,
    text: str,
    cites: list,
    *,
    domain: Optional[str] = None,
    reason: Optional[str] = None,
    level: str = "",
    admin: bool = False,
) -> dict:
    return {
        "id": tid,
        "state": state,
        "points": points,
        "admin": admin,
        "level": level,
        "text": text,
        "cites": cites,
        "domain": domain,
        "reason": reason,
        "new": True,
    }
