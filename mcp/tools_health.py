"""
Health & body composition tools.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from common.pacific_time import pacific_today  # #2817: THE Pacific frame — DATE#/day keys name Pacific calendar days
from health import (
    calorie_target as calorie_resolver,  # #5095: the ONE calorie target
    hr_regime,  # #4999: THE dated HR regime markers (re-baselining window, post-marker baselines, AF days)
    tdee as tdee_core,  # ADR-152 / #2310: THE one TDEE definition
)

# #4979: the Whoop vs Apple Watch cross-check moved to the watch views' module (same function, same output)
from health.watch_views import (
    overnight as _watch_overnight,
    watch_daily_view as _watch_daily_view,
    whoop_vs_apple_agreement as _whoop_vs_apple_agreement,
)
from training import rate_band, session_count, training_load  # #4075: the ONE load-provenance predicate for the TSB label

from mcp import core as _mcp_core
from mcp.config import logger
from mcp.core import decimal_to_float, get_profile, phase_scope_block, query_source, query_source_cross_phase
from mcp.helpers import normalize_whoop_sleep
from mcp.tools_nutrition import expenditure_reconciliation  # #5097: the three burn estimates vs the scale
from mcp.tools_training import _get_training_load
from mcp.weight_rate import (
    annotate_weekly_rates,
    bmi_category,
    calc_bmi,
    rate_pct_bw,
)  # noqa: F401 — #5060, split by the size guard

# ── #4978: the readiness formula, stated once and returned with every score ─────────
READINESS_WEIGHTS = {
    "whoop_recovery": 0.40,
    "sleep_quality": 0.25,
    "hrv_trend": 0.20,
    "training_form": 0.10,
    "overnight_physiology": 0.05,
}
PHYSIOLOGY_BASELINE_DAYS = 30  # the nights BEFORE the scored night, never including it
PHYSIOLOGY_MIN_BASELINE_N = 7  # fewer readings than this and that signal is not scored
# Elevation above baseline at which the sub-score starts to fall, and at which it reaches 0.
# Platform choices, stated as such — not validated clinical cut-offs. Direction from the
# literature: a raised overnight respiratory rate and skin temperature precede symptoms of
# infection (Miller et al. 2020, PLoS ONE 15(12):e0243693; Mishra et al. 2020, Nat Biomed Eng 4:1208).
RESP_RATE_TOLERANCE_BRPM, RESP_RATE_ZERO_BRPM = 0.5, 3.0
SKIN_TEMP_TOLERANCE_C, SKIN_TEMP_ZERO_C = 0.3, 1.0

READINESS_FORMULA: dict[str, Any] = {
    "score": "round(Σ score_i · w_i / Σ w_i, 1) over the components present (missing ones re-normalise)",
    "labels": "GREEN ≥ 70 · YELLOW ≥ 40 · RED < 40",
    "components": {
        "whoop_recovery": {"weight": 0.40, "map": "Whoop recovery_score used directly (0–100)"},
        "sleep_quality": {"weight": 0.25, "map": "Whoop sleep_score; fallback clamp(sleep_efficiency_pct − 25)"},
        "hrv_trend": {"weight": 0.20, "map": "clamp(60 + (hrv_7d / hrv_30d − 1) × 200), Whoop HRV"},
        "training_form": {"weight": 0.10, "map": "clamp(70 + TSB × 2.5)"},
        "overnight_physiology": {
            "weight": 0.05,
            "map": (
                f"min over the scored signals of clamp(100 × (zero − dev) / (zero − tol)), dev = the night's value − the mean of "
                f"the {PHYSIOLOGY_BASELINE_DAYS} nights before it (≥ {PHYSIOLOGY_MIN_BASELINE_N} readings); respiratory rate "
                f"tol {RESP_RATE_TOLERANCE_BRPM} / zero {RESP_RATE_ZERO_BRPM} breaths/min, skin temperature tol "
                f"{SKIN_TEMP_TOLERANCE_C} / zero {SKIN_TEMP_ZERO_C} °C; only elevation lowers the score"
            ),
        },
    },
    "not_used": "No Body Battery (Garmin's feed is retired, #4640) and no imitation of Apple's Readiness or Sleep Score (not exported).",
}
READINESS_SCORING_NOTE = (
    "Weights: Whoop recovery 40%, Whoop sleep quality 25%, HRV 7d trend 20%, TSB form 10%, "
    "overnight physiology (respiratory rate + skin temperature vs his 30-night baseline) 5%. "
    "Missing components are excluded and remaining weights re-normalised. No Body Battery."
)
assert abs(sum(READINESS_WEIGHTS.values()) - 1.0) < 1e-9
assert {k: v["weight"] for k, v in READINESS_FORMULA["components"].items()} == READINESS_WEIGHTS


def _num_or_none(v):
    try:
        return None if v is None or isinstance(v, bool) else float(v)
    except (TypeError, ValueError):
        return None


def _elevation_subscore(dev, tol, zero):
    """100 at or below `tol` above baseline, 0 at or above `zero`, linear between."""
    if dev <= tol:
        return 100.0
    if dev >= zero:
        return 0.0
    return 100.0 * (zero - dev) / (zero - tol)


def overnight_physiology_component(night, baseline_rows):
    """#4978: the overnight-physiology component from one Whoop night and the Whoop
    nights before it, or None when no signal has both a reading and a baseline.

    Pure — no AWS. A baseline row dated on/after the night is ignored (the night never
    sits in its own baseline)."""
    night_date = (night or {}).get("date")
    if not night_date:
        return None
    signals = (
        ("respiratory_rate", "respiratory_rate_brpm", RESP_RATE_TOLERANCE_BRPM, RESP_RATE_ZERO_BRPM),
        ("skin_temp_celsius", "skin_temp_c", SKIN_TEMP_TOLERANCE_C, SKIN_TEMP_ZERO_C),
    )
    raw = {"date": night_date, "baseline_days": PHYSIOLOGY_BASELINE_DAYS, "source": "whoop"}
    subscores = {}
    for field, key, tol, zero in signals:
        value = _num_or_none(night.get(field))
        base = [
            v
            for r in baseline_rows or ()
            if (r.get("date") or "") < night_date and r.get("date") and (v := _num_or_none(r.get(field))) is not None
        ]
        raw[f"{key}_n_baseline"] = len(base)
        if value is None or len(base) < PHYSIOLOGY_MIN_BASELINE_N:
            raw[f"{key}_status"] = "no reading" if value is None else f"baseline too thin (n={len(base)} < {PHYSIOLOGY_MIN_BASELINE_N})"
            continue
        mean = sum(base) / len(base)
        dev = value - mean
        sub = _elevation_subscore(dev, tol, zero)
        raw.update(
            {key: round(value, 2), f"{key}_baseline": round(mean, 2), f"{key}_deviation": round(dev, 2), f"{key}_subscore": round(sub, 1)}
        )
        subscores[key] = sub
    if not subscores:
        return None
    return {"score": round(min(subscores.values()), 1), "weight": READINESS_WEIGHTS["overnight_physiology"], "raw": raw}


def tool_get_readiness_score(args):
    """
    Unified readiness score (0–100) synthesising Whoop recovery, Whoop sleep quality,
    HRV 7-day trend, TSB training form and an overnight-physiology deviation
    (respiratory rate + skin temperature vs his own 30-night baseline) into a single
    GREEN / YELLOW / RED signal with a 1-line actionable recommendation.

    Weights and every component's map are READINESS_WEIGHTS / READINESS_FORMULA
    (module level, returned in the output as `formula`; docs/engines/READINESS.md).
    No component reads Body Battery or any other retired-device field (#4976/#4978),
    and no vendor-proprietary score that is not exported (Apple's Readiness / Sleep
    Score) is imitated.

    If a component is unavailable, remaining weights are re-normalised so the
    score is still meaningful with partial data.

    The top-level "date" reflects the actual newest data date across components,
    not the requested date. When the requested date has no data yet (its
    overnight hasn't happened), "is_forward_dated" is true and a
    "staleness_warning" explains the score reflects the latest available data.

    Device agreement: Whoop vs Apple Watch resting HR on the same night is
    returned as a confidence signal. HRV is NOT compared — Whoop reports RMSSD,
    Apple reports SDNN, two different statistics.
    """
    # Bad input returns an error DICT, never a stack trace out of the tool: an
    # unparseable string used to raise ValueError and an explicit {"date": None}
    # raised TypeError, both of which reach the MCP caller as a crash.
    end_date = args.get("date", pacific_today())
    if not isinstance(end_date, str) or not end_date.strip():
        return {"error": f"Invalid 'date' argument ({end_date!r}) — expected a YYYY-MM-DD string, or omit it for today."}
    try:
        _end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    except ValueError:
        return {"error": f"Could not parse date {end_date!r} — expected YYYY-MM-DD (e.g. 2026-05-10)."}
    # #1917 window-name honesty: `sk BETWEEN DATE#start AND DATE#end~` is
    # INCLUSIVE at both ends, so a 7-day window starts 6 days back, not 7.
    # `days=7`/`days=30` spanned 8/31 dates while publishing hrv_7d_avg_ms,
    # hrv_30d_baseline_ms and n_days_7d — every one naming a window it outran.
    d7_start = (_end_dt - timedelta(days=6)).strftime("%Y-%m-%d")
    d30_start = (_end_dt - timedelta(days=29)).strftime("%Y-%m-%d")

    def _clamp(v, lo=0.0, hi=100.0):
        return max(lo, min(hi, v))

    # ── Pre-computed metrics (SIMP-1 Ph1): single read replaces 30d Whoop +
    #    264d Strava Banister model. Falls back to live calculation if absent. ──
    _cm = {}
    try:
        cm_recs = query_source("computed_metrics", d7_start, end_date)
        cm_recs_sorted = sorted(cm_recs, key=lambda r: r.get("date", ""), reverse=True)
        _cm = next((r for r in cm_recs_sorted if r.get("date") == end_date), cm_recs_sorted[0] if cm_recs_sorted else {})
    except Exception as _e:
        logger.warning(f"get_readiness_score: computed_metrics read failed — {_e}")

    components = {}

    # ── 1. Whoop recovery score (40%) ─────────────────────────────────────────
    whoop_recent = query_source("whoop", d7_start, end_date)
    whoop_sorted = sorted(whoop_recent, key=lambda x: x.get("date", ""), reverse=True)
    whoop_today = next((w for w in whoop_sorted if w.get("recovery_score") is not None), None)

    if whoop_today:
        rec_score = float(whoop_today["recovery_score"])
        components["whoop_recovery"] = {
            "score": round(rec_score, 1),
            "weight": READINESS_WEIGHTS["whoop_recovery"],
            "raw": {
                "date": whoop_today.get("date"),
                "recovery_score": whoop_today.get("recovery_score"),
                "hrv_ms": whoop_today.get("hrv"),
                "resting_hr": whoop_today.get("resting_heart_rate"),
                "sleep_hours": whoop_today.get("sleep_duration_hours"),
            },
        }

    # ── 2. Sleep quality score (25%) ─ Whoop SOT v2.55.0 ────────────────────────
    # Reuse whoop_recent (already fetched above) — avoids duplicate 7d Whoop query
    sleep_recent = [normalize_whoop_sleep(i) for i in whoop_recent]
    sleep_sorted = sorted(sleep_recent, key=lambda x: x.get("date", ""), reverse=True)
    sleep_today = next((s for s in sleep_sorted if s.get("sleep_score") is not None or s.get("sleep_efficiency_pct") is not None), None)

    if sleep_today:
        # Prefer native sleep_score (0-100); fallback: derive from efficiency
        if sleep_today.get("sleep_score") is not None:
            es_score = float(sleep_today["sleep_score"])
            es_method = "sleep_score"
        else:
            eff = float(sleep_today["sleep_efficiency_pct"])
            # 75% eff → ~50 score; 85% → ~70; 95% → ~90 (linear: score = eff - 25)
            es_score = _clamp(eff - 25.0)
            es_method = "derived_from_efficiency"

        components["sleep_quality"] = {
            "score": round(es_score, 1),
            "weight": 0.25,
            "raw": {
                "date": sleep_today.get("date"),
                "sleep_score": sleep_today.get("sleep_score"),
                "sleep_efficiency_pct": sleep_today.get("sleep_efficiency_pct"),
                "sleep_duration_hours": sleep_today.get("sleep_duration_hours"),
                "rem_pct": sleep_today.get("rem_pct"),
                "deep_pct": sleep_today.get("deep_pct"),
                "scoring_method": es_method,
            },
        }

    # ── 3. HRV 7-day trend vs 30-day baseline (20%) ───────────────────────────
    # SIMP-1 Ph1: read hrv_7d / hrv_30d from computed_metrics (single record)
    # instead of re-querying 30 days of Whoop at call time.
    hrv_7d_avg = float(_cm["hrv_7d"]) if _cm.get("hrv_7d") is not None else None
    hrv_30d_avg = float(_cm["hrv_30d"]) if _cm.get("hrv_30d") is not None else None

    if hrv_7d_avg is not None and hrv_30d_avg is not None and hrv_30d_avg > 0:
        ratio = hrv_7d_avg / hrv_30d_avg
        trend_pct = round((ratio - 1.0) * 100, 1)
        # Base 60 (neutral readiness); +10% HRV above baseline = score 80, -10% = score 40
        hrv_score = _clamp(60.0 + (ratio - 1.0) * 200.0)
        # ADR-105: the n travels with the average on BOTH branches. The live
        # fallback below counts its own readings; this branch can only report
        # what daily-metrics-compute stored beside the average — and today it
        # stores none, so the n publishes as an explicit absence rather than
        # being silently omitted (which read as "n not applicable").
        _n7 = _cm.get("hrv_7d_n")
        _n30 = _cm.get("hrv_30d_n")
        _hrv_raw = {
            "hrv_7d_avg_ms": round(hrv_7d_avg, 1),
            "hrv_30d_baseline_ms": round(hrv_30d_avg, 1),
            "trend_pct": trend_pct,
            "trend_direction": "above_baseline" if trend_pct > 3 else ("below_baseline" if trend_pct < -3 else "at_baseline"),
            "n_days_7d": int(_n7) if _n7 is not None else None,
            "n_days_30d": int(_n30) if _n30 is not None else None,
            "source": "pre_computed_metrics",
            "baseline_basis": decimal_to_float(_cm.get("hrv_30d_basis")),  # #4999: cut at an HR regime marker, AF days out
        }
        if _n7 is None or _n30 is None:
            _hrv_raw["n_note"] = (
                "daily-metrics-compute stores the HRV averages without the reading counts behind them, "
                "so the n is unknown for this branch — treat the trend as unweighted by sample size."
            )
        components["hrv_trend"] = {
            "score": round(hrv_score, 1),
            "weight": 0.20,
            "raw": _hrv_raw,
        }
    else:
        # Fallback: live 30-day Whoop query (pre-compute record missing) — #4999: post-marker, AF days out.
        hrv_30d_vals, hrv_7d_vals, _hrv_30d_basis = _live_hrv_baselines(d7_start, d30_start, end_date, _end_dt)
        if len(hrv_30d_vals) >= 7 and hrv_7d_vals:
            baseline = sum(hrv_30d_vals) / len(hrv_30d_vals)
            recent7 = sum(hrv_7d_vals) / len(hrv_7d_vals)
            ratio = recent7 / baseline if baseline > 0 else 1.0
            trend_pct = round((ratio - 1.0) * 100, 1)
            # Base 60 (neutral readiness); +10% HRV above baseline = score 80, -10% = score 40
            hrv_score = _clamp(60.0 + (ratio - 1.0) * 200.0)
            components["hrv_trend"] = {
                "score": round(hrv_score, 1),
                "weight": 0.20,
                "raw": {
                    "hrv_7d_avg_ms": round(recent7, 1),
                    "hrv_30d_baseline_ms": round(baseline, 1),
                    "trend_pct": trend_pct,
                    "trend_direction": "above_baseline" if trend_pct > 3 else ("below_baseline" if trend_pct < -3 else "at_baseline"),
                    "n_days_30d": len(hrv_30d_vals),
                    "n_days_7d": len(hrv_7d_vals),
                    "baseline_basis": _hrv_30d_basis,
                    "source": "live_whoop_query",
                },
            }

    # ── 4. TSB training form (10%) ────────────────────────────────────────────
    # SIMP-1 Ph1: read tsb from computed_metrics instead of calling
    # _get_training_load (which queries 264 days of Strava + runs Banister model).
    tsb_cm = float(_cm["tsb"]) if _cm.get("tsb") is not None else None
    if tsb_cm is not None:
        # TSB +12 = 100 (peak form), TSB -28 = 0 (deeply fatigued). #490: tsb is now
        # on the shared TSS-like scale (training_load), which is what these bands
        # always assumed. Band order: most-negative check first (the old ordering made
        # "very fatigued" unreachable).
        tsb_score = _clamp(70.0 + tsb_cm * 2.5)
        form = (
            "fresh — good for key sessions or race"
            if tsb_cm > 5
            else (
                "very fatigued — recovery priority"
                if tsb_cm < -25
                else "fatigued — accumulated training stress is high" if tsb_cm < -10 else "neutral"
            )
        )
        # M-3 (#490): surface the stored load provenance beside the number.
        _tsb_basis = _cm.get("tsb_load_basis") or {}
        _tsb_conf = str(_tsb_basis.get("confidence") or "")
        raw = {
            "tsb_form": round(tsb_cm, 2),
            "form_status": form,
            "load_basis": _tsb_conf or "unknown",
            "source": "pre_computed_metrics",
        }
        # #4075: the label follows the load's actual provenance — an HR-scored window is
        # measured, so `confidence != "power"` no longer means "duration proxy".
        # #4075 4A: the sentence is DERIVED from the basis shares (training_load.basis_description),
        # so a worked-set-driven window names worked-set time instead of reading as "heart-rate".
        if _basis_note := training_load.basis_description(_tsb_basis):
            raw["load_basis_note"] = _basis_note
        components["training_form"] = {
            "score": round(tsb_score, 1),
            "weight": 0.10,
            "raw": raw,
        }
    else:
        # Fallback: live Banister model (264d Strava query — only runs if pre-compute missing)
        try:
            load_result = _get_training_load({"end_date": end_date})
            cs = load_result.get("current_state") or {}
            # ADR-104: _get_training_load fills EVERY calendar date in its window,
            # using 0.0 for dates with no record — so a platform with no training
            # data at all still yields ctl=atl=0 -> tsb_form 0.0 -> clamp(70+0) =
            # a training_form component scoring 70.0 at 10% weight. With nothing
            # else present that renormalised to exactly 70.0 => GREEN => "go ahead
            # with your planned hard session" on a wholly silent platform. An
            # all-zero Banister series is the ABSENCE of training data, not
            # measured freshness: publish no component rather than a neutral 70.
            _measured_load = float(cs.get("ctl_fitness") or 0) > 0 or float(cs.get("atl_fatigue") or 0) > 0
            if cs and _measured_load:
                tsb = cs.get("tsb_form", 0.0)
                tsb_score = _clamp(70.0 + float(tsb) * 2.5)
                components["training_form"] = {
                    "score": round(tsb_score, 1),
                    "weight": 0.10,
                    "raw": {
                        "tsb_form": cs.get("tsb_form"),
                        "ctl_fitness": cs.get("ctl_fitness"),
                        "atl_fatigue": cs.get("atl_fatigue"),
                        "acwr": cs.get("acwr"),
                        "form_status": cs.get("form_status"),
                        "source": "live_banister_model",
                    },
                }
        except Exception as e:
            logger.warning(f"get_readiness_score: TSB fallback failed — {e}")

    # ── 5. Overnight physiology deviation (5%) — #4978 ───────────────────────
    # Replaces the retired Garmin Body Battery leg (#4640/#4976): the same 5% slot,
    # scored from two signals Whoop MEASURES every night — respiratory rate and skin
    # temperature — as a deviation from his own 30-night baseline. Elevation only:
    # a night below baseline scores 100, never "better than baseline".
    _night = whoop_today or next(
        (w for w in whoop_sorted if w.get("respiratory_rate") is not None or w.get("skin_temp_celsius") is not None), None
    )
    if _night and _night.get("date"):
        _base_end = (datetime.strptime(_night["date"], "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
        _base_start = (datetime.strptime(_night["date"], "%Y-%m-%d") - timedelta(days=PHYSIOLOGY_BASELINE_DAYS)).strftime("%Y-%m-%d")
        _baseline_rows = query_source("whoop", _base_start, _base_end)
        _phys = overnight_physiology_component(_night, _baseline_rows)
        if _phys is not None:
            components["overnight_physiology"] = _phys

    # ── Device agreement: Whoop vs Apple Watch (#4976) ───────────────────────
    # #492/M-7: never a silent null — when the cross-check can't run, say why.
    # Garmin's feed is retired (#4640); the second wrist is the Apple Watch, worn
    # nightly (owner ruling 2026-10-17 b). Same night only — a different night is
    # not a cross-check.
    device_agreement = _whoop_vs_apple_agreement(components.get("whoop_recovery"), end_date, d7_start, query_source)

    if (_regime := hr_regime.regime_status(end_date)) is not None:  # #4999: HR regime marker — re-baselining, not a tier
        return _rebaselining_result(end_date, components, device_agreement, _regime)

    # ── Weighted aggregate ────────────────────────────────────────────────────
    total_weight = sum(c["weight"] for c in components.values())

    if not components:
        return {"error": "No data available from any source for this date. Check ingestion pipeline."}

    raw_score = sum(c["score"] * c["weight"] for c in components.values()) / total_weight
    readiness_score = round(raw_score, 1)

    label = _readiness_label(readiness_score)

    # ── Recommendation ────────────────────────────────────────────────────────
    missing = []
    all_keys = set(READINESS_WEIGHTS)
    for k in sorted(all_keys - set(components.keys())):
        missing.append(k.replace("_", " "))

    # Build context-aware recommendation
    rec_parts = []

    if label == "GREEN":
        rec_parts.append("You're primed — go ahead with your planned hard session.")
        if "training_form" in components and components["training_form"]["raw"].get("tsb_form", 0) > 8:
            rec_parts.append("TSB is notably positive, meaning you're very fresh — a good day for a PR attempt or race effort.")
    elif label == "YELLOW":
        rec_parts.append("Moderate readiness — a controlled effort is appropriate; skip high-intensity intervals.")
        if "whoop_recovery" in components and components["whoop_recovery"]["score"] < 50:
            rec_parts.append("Whoop recovery is low — prioritise aerobic work over heavy strength training today.")
        if "sleep_quality" in components and components["sleep_quality"]["score"] < 50:
            rec_parts.append("Sleep quality was below average — consider a shorter session and extra cool-down.")
    else:  # RED
        rec_parts.append("Recovery day. Hard training now will deepen fatigue without adding fitness.")
        if "hrv_trend" in components and components["hrv_trend"]["raw"]["trend_pct"] < -10:
            rec_parts.append("HRV is trending meaningfully below your baseline — this is your body asking for rest.")

    recommendation = " ".join(rec_parts)

    # ── Honest data date + staleness ──────────────────────────────────────────
    # Each component pulls a 7-day window and takes the newest available record,
    # so the components may pre-date the requested end_date (e.g. asking for a
    # date whose overnight hasn't happened yet). Surface the ACTUAL data date
    # rather than stamping the request. Only whoop_recovery / sleep_quality /
    # overnight_physiology carry a raw.date.
    _data_dates = [
        components[k]["raw"].get("date")
        for k in ("whoop_recovery", "sleep_quality", "overnight_physiology")
        if k in components and components[k]["raw"].get("date")
    ]
    # hrv_trend / training_form carry no raw.date of their own, so a score built
    # PURELY from a pre-computed metrics row used to fall through to the requested
    # date — a six-day-old record presented as today's readiness, with
    # is_forward_dated False and no staleness warning. The record's own date is
    # the honest as-of for any component sourced from it.
    if _cm.get("date") and any(
        components.get(k, {}).get("raw", {}).get("source") == "pre_computed_metrics" for k in ("hrv_trend", "training_form")
    ):
        _data_dates.append(_cm["date"])
    as_of_date = max(_data_dates) if _data_dates else end_date
    is_forward_dated = as_of_date < end_date

    result = {
        "date": as_of_date,
        "requested_date": end_date,
        "is_forward_dated": is_forward_dated,
        "readiness_score": readiness_score,
        "label": label,
        # ADR-105: the label is the one thing a reader quotes, so its uncertainty
        # travels WITH it rather than four keys away in a free-text
        # data_completeness string. Derived from the weight actually covered.
        "label_confidence": {
            "level": "high" if total_weight >= 0.85 else ("moderate" if total_weight >= 0.60 else "low"),
            "weight_covered_pct": round(total_weight * 100),
            "n_components": len(components),
            "note": (
                "Confidence reflects how much of the 100% scoring weight was actually measured. "
                "A low-confidence label is a signal about the data, not about the body."
            ),
        },
        "recommendation": recommendation,
        "components": components,
        "device_agreement": device_agreement,
        # #4979: both wrists labelled for RHR / HRV / sleep (HRV never blended)
        "watch_overnight": _watch_overnight(as_of_date, query_source),
        "data_completeness": "full" if total_weight >= 0.99 else f"partial ({round(total_weight*100)}% weight covered)",
        "missing_components": missing if missing else None,
        "scoring_note": READINESS_SCORING_NOTE,
        # #4978: the formula travels with the number — every component's weight and map.
        "formula": READINESS_FORMULA,
        # R13-F09: Medical disclaimer on all health-assessment tool responses
        "_disclaimer": "For personal health tracking only. Not medical advice. Consult a qualified healthcare provider before making health decisions based on this data.",
    }
    if is_forward_dated:
        result["staleness_warning"] = _readiness_staleness_warning(end_date, as_of_date)
    # Cross-check: show pre-computed readiness if available (computed by daily-metrics-compute
    # with slightly different weights — useful to spot drift between models)
    if _cm.get("readiness_score") is not None:
        # `_cm` is selected as (exact end_date match, else newest in the 7-day
        # window), so the stored score can pre-date the live one. A drift detector
        # that silently compares today against last week reports drift that isn't
        # there — the day it was computed FOR ships with the number.
        _cc_date = _cm.get("date")
        result["_precomputed_cross_check"] = {
            "date": _cc_date,
            "computed_for_requested_date": _cc_date == end_date,
            "readiness_score": float(_cm["readiness_score"]),
            "label": _cm.get("readiness_colour", ""),
            "source": "daily-metrics-compute (9:40 AM)",
            "note": (
                "Pre-computed with Whoop recovery 40% + sleep 25% + HRV trend 20% + TSB 10% "
                "(sums to 95%, not 100% — no overnight-physiology component, and the shortfall isn't "
                "backfilled; present components are re-normalised the same way the live tool "
                "does it). Minor weight difference from live tool."
            ),
        }
        if _cc_date and _cc_date != end_date:
            result["_precomputed_cross_check"]["drift_note"] = (
                f"The stored score is for {_cc_date}, not the requested {end_date} — a difference from the live "
                "score above may be elapsed time rather than model drift."
            )
    return result


def _readiness_staleness_warning(end_date, as_of_date):
    """The forward-dated readiness caveat (extracted from tool_get_readiness_score, #4979 — same words)."""
    return (
        f"No data exists for the requested date ({end_date}) yet — its overnight hasn't been recorded. "
        f"This score reflects the latest available data ({as_of_date}) and should be treated as a "
        "current/trend signal, not the requested day's readiness."
    )


def _readiness_label(readiness_score):
    """The live tool's traffic light: GREEN >= 70, YELLOW >= 40, else RED."""
    if readiness_score >= 70:
        return "GREEN"
    if readiness_score >= 40:
        return "YELLOW"
    return "RED"


def _live_hrv_baselines(d7_start, d30_start, end_date, end_dt):
    """(30d values, 7d values, 30d basis) from a live Whoop read, through the same post-marker,
    AF-day-excluded baseline the pre-compute stores (health.hr_regime, #4999)."""
    whoop_30d = query_source("whoop", d30_start, end_date)
    d60_start = (end_dt - timedelta(days=59)).strftime("%Y-%m-%d")
    excluded = hr_regime.af_days(query_source("eightsleep", d60_start, end_date), query_source("withings", d30_start, end_date))
    hrv_30d_vals, basis = hr_regime.baseline_values(whoop_30d, "hrv", d30_start, end_date, excluded)
    hrv_7d_vals, _ = hr_regime.baseline_values(whoop_30d, "hrv", d7_start, end_date, excluded)
    return hrv_30d_vals, hrv_7d_vals, basis


# The readiness components computed from heart rate (#4999) — named by this tool's keys.
_HR_DERIVED_READINESS_KEYS = ("whoop_recovery", "hrv_trend")


def _rebaselining_result(end_date, components, device_agreement, regime):
    """`get_readiness_score` inside an HR regime marker's re-baselining window (#4999).

    No score, no tier. The HR-derived components are reported as re-baselining beside the raw
    values they would have scored (the owner can still read them); the non-HR components keep
    their own scores but are not combined into a label.
    """
    held = {}
    for k in _HR_DERIVED_READINESS_KEYS:
        c = components.pop(k, None)
        if c is not None:
            held[k] = {"state": hr_regime.REBASELINING, "weight": c["weight"], "raw": c.get("raw")}
        else:
            held[k] = {"state": hr_regime.REBASELINING}
    return {
        "date": end_date,
        "requested_date": end_date,
        "readiness_score": None,
        "label": "RE-BASELINING",
        "recommendation": regime["note"],
        "hr_regime": regime,
        "rebaselining_components": held,
        "components": components,
        "components_note": "Non-HR components are shown for reference only; they are not combined into a tier while HR is re-baselining.",
        "device_agreement": device_agreement,
        "_disclaimer": "For personal health tracking only. Not medical advice. Consult a qualified healthcare provider before making health decisions based on this data.",
    }


def _guidance_cap_state() -> tuple[Optional[float], str]:
    """(cap, "read" | "read_failed") — ADR-105: a broken clinical read is surfaced on rate_band, never read as 'no cap'."""
    try:
        return rate_band.guidance_cap_for(_mcp_core.table), "read"
    except rate_band.GuidanceReadError:
        return None, "read_failed"


def tool_get_weight_loss_progress(args):
    end_date = args.get("end_date", pacific_today())
    explicit_start = args.get("start_date")  # None when caller didn't pass one
    profile = get_profile()

    journey_start = profile.get("journey_start_date")
    journey_start_wt = profile.get("journey_start_weight_lbs")
    goal_weight = profile.get("goal_weight_lbs")
    # ADR-104: no default height. A missing height used to silently become 70in,
    # from which the tool published a BMI, a CLINICAL BMI CATEGORY, milestone
    # crossings and lbs-to-cross — a fabricated clinical classification with no
    # note anywhere that the input was assumed (at 311 lbs, 44.6 vs his real 42.2).
    height_in = profile.get("height_inches")

    # HONOR an explicit start_date verbatim — the old code always overrode it
    # with journey_start. Default to the profile's journey_start_date (the genesis —
    # 2026-09-06 live, read 2026-09-23) when no start is passed, then a far-past floor.
    # #4061: withings is RAW_TIMESERIES, so query_source no longer phase-filters it; the
    # "this journey" scope is this DATE window, not the phase tag. An explicit earlier
    # start_date therefore now returns the pre-genesis weigh-ins it asks for.
    effective_start = explicit_start or journey_start or "2010-01-01"

    # Future/empty-window guard: a freshly re-anchored genesis can sit AHEAD of
    # today (e.g. genesis 2026-06-14 set on 2026-06-13). query_source would then
    # get start > end and raise a DynamoDB BETWEEN ValidationException. Return the
    # honest pre-genesis state instead of erroring.
    if effective_start > end_date:
        return {
            "error": f"No weight data yet — the experiment is anchored to {journey_start or effective_start}, "
            f"which is after {end_date}. Progress appears once weigh-ins accrue.",
            "pre_genesis": True,
            "journey_start_date": journey_start,
        }

    withings_items = query_source("withings", effective_start, end_date)
    if not withings_items:
        return {"error": "No Withings weight data found. Ensure scale is syncing."}

    weight_series = []
    for item in sorted(withings_items, key=lambda x: x.get("date", "")):
        wt = item.get("weight_lbs")
        if wt is not None:
            weight_series.append({"date": item["date"], "weight_lbs": round(float(wt), 1)})

    if not weight_series:
        return {"error": "No weight_lbs field found in Withings data."}

    for pt in weight_series:
        bmi = calc_bmi(pt["weight_lbs"], height_in)
        pt["bmi"] = bmi
        pt["bmi_category"] = bmi_category(bmi)

    guidance_cap, guidance_read = _guidance_cap_state()
    weekly_rates = annotate_weekly_rates(weight_series, guidance_cap)

    milestones = {}
    milestone_thresholds = [
        (40.0, "🎯 Exited Obese Class III → Class II (BMI < 40)"),
        (35.0, "🎯 Exited Obese Class II → Class I (BMI < 35)"),
        (30.0, "🎯 Exited Obese → Overweight (BMI < 30)"),
        (25.0, "🎯 Reached Normal Weight (BMI < 25)"),
    ]
    prev_bmi = None
    for pt in weight_series:
        bmi = pt.get("bmi")
        if bmi is None or prev_bmi is None:
            prev_bmi = bmi
            continue
        for threshold, label in milestone_thresholds:
            key = f"bmi_{threshold}"
            if key not in milestones and prev_bmi >= threshold > bmi:
                milestones[key] = {"date": pt["date"], "milestone": label, "bmi": bmi, "weight_lbs": pt["weight_lbs"]}
        prev_bmi = bmi

    current_bmi = weight_series[-1].get("bmi")
    upcoming_milestones = []
    if current_bmi:
        for threshold, label in sorted(milestone_thresholds, key=lambda x: x[0], reverse=True):
            if current_bmi >= threshold:
                lbs_to_threshold = round((threshold - 0.1) * (height_in**2) / 703 - weight_series[-1]["weight_lbs"], 1) * -1
                # ADR-104: the old `max(mean_rate, 0.1)` floor existed to dodge a
                # divide-by-zero, but on a NEGATIVE mean (he is gaining) it clamped
                # to +0.1 lb/wk and published a confident finite ETA to a milestone
                # he is moving away from. A direction that isn't in the data is not
                # a number to manufacture: report None and say why.
                _recent = weekly_rates[-4:]
                _recent_mean = round(sum(_recent) / len(_recent), 2) if _recent else None
                _entry = {
                    "milestone": label,
                    "lbs_to_cross": round(lbs_to_threshold, 1),
                    "recent_pace_lbs_per_week": _recent_mean,
                    "recent_pace_pct_bodyweight_per_week": rate_pct_bw(_recent_mean, weight_series[-1]["weight_lbs"]),
                    "n_recent_rates": len(_recent),
                }
                if _recent_mean is not None and _recent_mean > 0:
                    _entry["weeks_at_current_pace"] = round(lbs_to_threshold / _recent_mean, 1)
                else:
                    _entry["weeks_at_current_pace"] = None
                    _entry["pace_note"] = (
                        "No ETA: recent weight trend is flat or reversing "
                        f"({'no paired weigh-ins yet' if _recent_mean is None else f'{_recent_mean} lbs/week'}) — "
                        "at this pace the milestone is not being approached."
                    )
                upcoming_milestones.append(_entry)
                break

    plateau = None
    # The lookback hangs off END_DATE — the report's own anchor — not the wall
    # clock. A live `now` spliced into a caller-chosen window made a real plateau
    # inside a historical request invisible, and the one-sided `<= 14` also
    # admitted FUTURE-dated points as negative day counts.
    _anchor = datetime.strptime(end_date, "%Y-%m-%d").date()
    recent_14 = [pt for pt in weight_series if 0 <= (_anchor - datetime.strptime(pt["date"], "%Y-%m-%d").date()).days <= 14]
    if len(recent_14) >= 3:
        wts = [pt["weight_lbs"] for pt in recent_14]
        spread = max(wts) - min(wts)
        # <1.5lb range in 14d = plateau; accounts for ~2lb daily water fluctuation noise
        if spread < 1.5:
            # #1917: duration_days was the literal 14 no matter how far the
            # qualifying weigh-ins actually spanned — a 4-day cluster was reported
            # as a 14-day stall, which is a reason to cut calories.
            # Elapsed days between the first and last qualifying weigh-in.
            _span = (datetime.strptime(recent_14[-1]["date"], "%Y-%m-%d") - datetime.strptime(recent_14[0]["date"], "%Y-%m-%d")).days
            plateau = {
                "detected": True,
                "duration_days": _span,
                "n_weigh_ins": len(recent_14),
                "first_weigh_in": recent_14[0]["date"],
                "last_weigh_in": recent_14[-1]["date"],
                "weight_range_lbs": spread,
                "note": (
                    f"Scale has moved less than 1.5 lbs across {_span} days ({len(recent_14)} weigh-ins, "
                    f"{recent_14[0]['date']} → {recent_14[-1]['date']}). This is normal — check training load "
                    "and sleep quality before changing nutrition."
                ),
            }

    # #4074: `weight_series` above is already real-only (no interpolation exists
    # anywhere in this function) but it spans the WHOLE requested window and
    # carries derived fields (bmi, weekly_loss_rate_lbs, rate_flag) computed by
    # pairing each point with its nearest neighbor within a 4-day tolerance —
    # a reader skimming it for "how's this week going" can mistake that nearest-
    # neighbor pairing for daily cadence and miss a real gap. `recent_weights` is
    # the narrow, honest answer: exactly the Withings partition rows
    # (USER#matthew#SOURCE#withings) in the trailing 14 days off end_date — date +
    # weight_lbs + the source row it came from, nothing manufactured. A 6-day gap
    # in real weigh-ins shows as 6 missing dates here, never an interpolated entry
    # standing in for them (on 2026-09-20 a chat session read a gap like this as
    # continuous). #1917: a 14-day window spans 14 dates, anchor-13 .. anchor.
    recent_weights = [
        {"date": pt["date"], "weight_lbs": pt["weight_lbs"], "source": "withings"}
        for pt in weight_series
        if 0 <= (_anchor - datetime.strptime(pt["date"], "%Y-%m-%d").date()).days <= 13
    ]

    start_weight = weight_series[0]["weight_lbs"]
    current_weight = weight_series[-1]["weight_lbs"]
    total_lost = round(start_weight - current_weight, 1)
    avg_weekly = round(sum(weekly_rates) / len(weekly_rates), 2) if weekly_rates else None

    projection = None
    if goal_weight and avg_weekly and avg_weekly > 0:
        weeks_remaining = (current_weight - goal_weight) / avg_weekly
        # Anchored to the LAST WEIGH-IN the projection was computed from, not the
        # wall clock: three weeks off the scale used to slide the goal date three
        # weeks later while the underlying rate never moved.
        _last_weigh_in = weight_series[-1]["date"]
        goal_date = datetime.strptime(_last_weigh_in, "%Y-%m-%d") + timedelta(weeks=weeks_remaining)
        projection = {
            "goal_weight_lbs": goal_weight,
            "lbs_remaining": round(current_weight - goal_weight, 1),
            "avg_weekly_loss_lbs": avg_weekly,
            "avg_weekly_loss_pct_bodyweight": rate_pct_bw(avg_weekly, current_weight),
            # ADR-105: the n behind the average travels with it — three paired
            # weigh-ins and thirty no longer produce identically-confident output.
            "n_weekly_rates": len(weekly_rates),
            "projected_from_date": _last_weigh_in,
            "projected_goal_date": goal_date.strftime("%Y-%m-%d"),
            "weeks_remaining": round(weeks_remaining, 1),
        }
        if journey_start_wt:
            pct_complete = round(100 * (journey_start_wt - current_weight) / (journey_start_wt - goal_weight), 1)
            projection["pct_complete"] = pct_complete

    return {
        "journey_start_date": journey_start,
        "journey_start_weight": journey_start_wt,
        "current_weight_lbs": current_weight,
        "current_bmi": weight_series[-1].get("bmi"),
        "current_bmi_category": weight_series[-1].get("bmi_category"),
        "total_lost_lbs": total_lost,
        "avg_weekly_loss_lbs": avg_weekly,
        "avg_weekly_loss_pct_bodyweight": rate_pct_bw(avg_weekly, current_weight),
        "rate_lb_per_wk": avg_weekly,
        "rate_pct_bodyweight_per_wk": rate_pct_bw(avg_weekly, current_weight),
        "rate_band": {**(rate_band.band_view(current_weight, avg_weekly, guidance_cap) or {}), "guidance_read": guidance_read},
        "projection": projection,
        "plateau_detected": plateau,
        "milestones_achieved": milestones,
        "next_milestone": upcoming_milestones[0] if upcoming_milestones else None,
        "weight_series": weight_series,
        # #4074: real weigh-ins only, trailing 14 days off end_date — see the
        # comment above where this is built. Any smoothed/interpolated weight
        # trend is a SEPARATE, separately-labelled series (none exists in this
        # tool today); this field never carries one.
        "recent_weights": recent_weights,
        "recent_weights_note": (
            "Real weigh-ins only, from USER#matthew#SOURCE#withings, trailing 14 days off end_date. "
            "A gap in logging shows as missing dates here — never an interpolated or smoothed entry."
        ),
        "clinical_note": (
            "Rate is judged against the owner's band (`rate_band`, from the training charter) and relative to bodyweight, "
            "shown in lb/wk and % of bodyweight; a weekly point is flagged only above his schedule's cap at that weight "
            "(sustained losses past it risk lean mass catabolism, Helms 2014)."
        ),
    }


# ══════════════════════════════════════════════════════════════════════════════
# HYDRATION TRACKING ENHANCEMENT  (#30)
# ══════════════════════════════════════════════════════════════════════════════


def _model_check_state(budget):
    """#5198 (ADR-104): tri-state, so a window no check ran on never reads as passed. `refused` when the
    impossibility check refused, `passed` only when the measured weight trend agreed, else `not_run`
    (no trend check, or a `published_unverified_*` basis)."""
    tc = budget.get("trend_check")
    if not tc:
        return "not_run"
    if not tc.get("publish", True):
        return "refused"
    return "passed" if str(tc.get("basis") or "").startswith("agrees_with_measured_weight_trend") else "not_run"


def _maintenance_context(budget, check=None):
    """#5198: one deficit-model window as maintenance context. Deliberately carries no key or flag
    named target (the view's single calorie target is `calorie_target_platform`)."""
    out = {
        "estimated_maintenance_kcal": budget["tdee"],
        "deficit_kcal": budget["deficit"],
        "model_check": _model_check_state(budget),
        "method": budget["method"],
        "basis": budget.get("target_basis"),
        "inputs": budget["inputs"],
    }
    if check is not None:
        out["check"] = check
    return out


def _get_energy_expenditure(args):
    end_date = args.get("end_date", pacific_today())
    try:
        _end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    except (ValueError, TypeError):
        return {"error": f"Could not parse end_date {end_date!r} — expected YYYY-MM-DD."}
    # Both window starts hang off END_DATE, not the wall clock. Asking for a
    # historical end_date used to issue `sk BETWEEN DATE#<recent> AND DATE#<older>~`
    # — a DynamoDB ValidationException — while the result was still stamped with
    # the requested as_of_date. #1917: an INCLUSIVE BETWEEN means a 7-day window
    # starts 6 days back; `days=7`/`days=30` summed 8/31 dates and then divided by
    # the literals 7 and 30, overstating the daily average that sets his calorie
    # target by ~14%.
    d30_start = (_end_dt - timedelta(days=29)).strftime("%Y-%m-%d")
    d7_start = (_end_dt - timedelta(days=6)).strftime("%Y-%m-%d")
    _d7_days = 7
    _d30_days = 30
    # `start_date` is declared in this tool's registry schema but the 7d/30d
    # averages are fixed-width by definition — honouring an arbitrary start would
    # make `exercise_kcal_7d_daily_avg` span something other than 7 days, which is
    # the exact dishonesty being fixed here. Say it is ignored instead of
    # silently dropping it.
    _ignored_start = args.get("start_date")
    profile = get_profile()

    height_in = profile.get("height_inches")
    if not height_in:
        # ADR-104: Mifflin-St Jeor is 6.25 kcal per cm of height. Assuming 70in
        # published a BMR, a TDEE and a calorie target he would eat to, all
        # derived from a guess, with nothing saying so.
        return {"error": "No height_inches in profile — BMR cannot be computed without it, and will not be estimated."}
    dob_str = profile.get("date_of_birth")
    sex = profile.get("biological_sex", "male").lower()
    target_deficit_kcal = args.get("target_deficit_kcal", tdee_core.DEFAULT_DEFICIT_KCAL)

    # #4032: every partition this function reads — withings, strava, hevy, macrofactor —
    # is RAW_TIMESERIES in `phase_taxonomy`, i.e. kept forever and genesis-ANCHORED on
    # read: the DATE window above is what bounds recency, not the phase tag. Each read
    # goes through `query_source_cross_phase`, which DERIVES `include_pilot` from
    # `phase_filter.source_reads_cross_phase(source)` (#2109) and drops superseded
    # `tombstone=true` rows. Read through the plain default these windows truncated at the
    # current genesis, so on the morning after a restart the 30-day term collapsed to one
    # day of training and `exercise_energy` under-reported the worked-set input to the
    # TDEE and the calorie target for a month afterwards — the exact loss #3931 added that
    # term to prevent.
    withings_recent = query_source_cross_phase("withings", d7_start, end_date)
    current_weight_lbs = None
    for item in sorted(withings_recent, key=lambda x: x.get("date", ""), reverse=True):
        if item.get("weight_lbs"):
            current_weight_lbs = float(item["weight_lbs"])
            current_weight_date = item["date"]
            break

    if current_weight_lbs is None:
        return {"error": "No recent weight data. Ensure Withings is syncing."}

    height_cm = height_in * tdee_core.IN_TO_CM
    # ADR-152 / #2310: age resolution, BMR and the exercise term all come from
    # `health.tdee` — the ONE implementation this tool and `tools_nutrition` share.
    age_years, age_basis, _age_err = tdee_core.resolve_age(dob_str, now=datetime.now(timezone.utc))
    if _age_err is not None:
        # CodeQL #144 / ADR-104 + docs/DATA_GOVERNANCE.md: log the FAILURE, never the
        # value. A date_of_birth is PII, CloudWatch retains it, and it is the one field
        # PhenoAge Option A exists to keep off every returned surface — leaking it into
        # an operator log is inconsistent with that posture for no debugging gain.
        # Length + the exception identify a malformed stamp precisely enough; the
        # `age_basis: date_of_birth_unparseable` marker is the signal a reader acts on.
        logger.warning("_get_energy_expenditure: could not parse date_of_birth (len=%d) — %s", len(str(dob_str or "")), _age_err)

    strava_7d = query_source_cross_phase("strava", d7_start, end_date)
    strava_30d = query_source_cross_phase("strava", d30_start, end_date)

    weight_kg = current_weight_lbs * tdee_core.LB_TO_KG
    # #3931: the Hevy set log is the worked-set input — without it the lifting term falls
    # back to the stated 0.25 work fraction of logged duration, never to full duration.
    # #4032: read through #4030's `_read_hevy_all_phases` — the ONE Hevy read path — so
    # the worked-set term and `get_exercise_history` can never disagree about what was
    # lifted. Imported lazily: `tools_strength` is only needed on this branch and the
    # module-level import graph stays as it was.
    try:
        from mcp.tools_strength import _read_hevy_all_phases

        hevy_7d = _read_hevy_all_phases(d7_start, end_date)[0]
        hevy_30d = _read_hevy_all_phases(d30_start, end_date)[0]
    except Exception:
        hevy_7d, hevy_30d = [], []
    ex_7d = tdee_core.exercise_energy(strava_7d, weight_kg, hevy_7d)
    ex_30d = tdee_core.exercise_energy(strava_30d, weight_kg, hevy_30d)

    # #3931 box 2: the impossibility check needs the measured intake and the measured
    # weight trend. Both are read here rather than assumed — an absent one is reported as
    # "unverified", never as agreement.
    try:
        mf_7d = query_source_cross_phase("macrofactor", d7_start, end_date)
    except Exception:
        mf_7d = []
    from health.nutrition_logging import complete_logs  # #6401: COMPLETE food days only (local: the module header is line-cited)

    _logged = [float(i["total_calories_kcal"]) for i in complete_logs(mf_7d) if i.get("total_calories_kcal") not in (None, "")]
    intake_avg = round(sum(_logged) / len(_logged), 1) if _logged else None
    _wt_trend_start = (_end_dt - timedelta(days=14)).strftime("%Y-%m-%d")
    try:
        wt_trend_rows = query_source_cross_phase("withings", _wt_trend_start, end_date)
    except Exception:
        wt_trend_rows = []
    trend_lb_wk, trend_days = tdee_core.weight_trend_lb_per_wk(wt_trend_rows)

    def _budget(ex, window_days, trend_check=None):
        return tdee_core.energy_budget(
            weight_lbs=current_weight_lbs,
            height_inches=height_in,
            age_years=age_years,
            age_basis=age_basis,
            sex=sex,
            exercise_kcal=ex["kcal"],
            exercise_energy_days=ex["days"],
            exercise_energy_basis=ex["basis"],
            window_days=window_days,
            deficit_kcal=target_deficit_kcal,
            trend_check=trend_check,
            lifting=ex.get("lifting"),
        )

    _probe = _budget(ex_7d, _d7_days)
    check_7d = tdee_core.implied_deficit_vs_trend(_probe["tdee"], intake_avg, trend_lb_wk, trend_days) if intake_avg is not None else None
    budget_7d = _budget(ex_7d, _d7_days, check_7d)
    budget_30d = _budget(ex_30d, _d30_days)

    bmr = budget_7d["inputs"]["bmr_kcal"]
    ex_basis_7d, ex_basis_30d = ex_7d["basis"], ex_30d["basis"]
    ex_daily_7d_avg = budget_7d["inputs"]["exercise_kcal_daily_avg"]
    ex_daily_30d_avg = budget_30d["inputs"]["exercise_kcal_daily_avg"]
    tdee_7d_avg = budget_7d["tdee"]
    tdee_30d_avg = budget_30d["tdee"]
    implied_weekly_loss_lbs = tdee_core.implied_weekly_loss_lbs(target_deficit_kcal)

    journey_start_wt = profile.get("journey_start_weight_lbs")
    bmr_change = None
    if journey_start_wt:
        start_kg = float(journey_start_wt) * tdee_core.LB_TO_KG
        bmr_start = tdee_core.mifflin_bmr(start_kg, height_cm, age_years, sex)
        bmr_change = {
            "bmr_at_start_weight": bmr_start,
            "bmr_now": bmr,
            "bmr_reduction_kcal": round(bmr_start - bmr, 0),
            "note": "BMR decreases as you lose weight — this is normal metabolic adaptation. Deficit targets should be recalculated every 10 lbs lost.",
        }

    return {
        "as_of_date": end_date,
        "current_weight_lbs": current_weight_lbs,
        "current_weight_date": current_weight_date,
        "bmr_formula": "Mifflin-St Jeor",
        "bmr_kcal": bmr,
        "bmr_age_years": round(age_years, 1),
        "bmr_age_basis": age_basis,
        "window": {
            "d7_start": d7_start,
            "d7_days": _d7_days,
            "d30_start": d30_start,
            "d30_days": _d30_days,
            "end_date": end_date,
            "start_date_ignored": _ignored_start,
            "note": (
                "The 7d/30d averages are fixed-width windows anchored to end_date; an explicit start_date is "
                "reported here rather than applied, so the field names keep matching the spans."
                if _ignored_start
                else None
            ),
        },
        # #4032: what was actually read, per source and per window, and across which
        # phases. Every figure below is computed off these rows; an answer that silently
        # truncated at a cycle boundary is indistinguishable from an honest one unless it
        # says so.
        "phase_scope": phase_scope_block(
            {
                f"withings_7d[{d7_start}..{end_date}]": withings_recent,
                f"withings_trend_14d[{_wt_trend_start}..{end_date}]": wt_trend_rows,
                f"strava_7d[{d7_start}..{end_date}]": strava_7d,
                f"strava_30d[{d30_start}..{end_date}]": strava_30d,
                f"hevy_7d[{d7_start}..{end_date}]": hevy_7d,
                f"hevy_30d[{d30_start}..{end_date}]": hevy_30d,
                f"macrofactor_7d[{d7_start}..{end_date}]": mf_7d,
            }
        ),
        "exercise_kcal_7d_daily_avg": ex_daily_7d_avg,
        "exercise_kcal_30d_daily_avg": ex_daily_30d_avg,
        "exercise_energy_basis_7d": ex_basis_7d,
        "exercise_energy_basis_30d": ex_basis_30d,
        # #4178: the same provenance as a ledger — kcal per basis (`kj` / `met:walk` /
        # `met:cardio_light` / `proxy:lifting` / `proxy:unsplit_legacy`), DERIVED from
        # health.tdee, so a reader can see a walk's energy is one figure whichever device
        # logged it, and how much of the term is a Compendium rate vs the lifting proxy.
        "exercise_kcal_by_basis_7d": ex_7d["kcal_by_basis"],
        "exercise_kcal_by_basis_30d": ex_30d["kcal_by_basis"],
        "tdee_7d_avg": tdee_7d_avg,
        "tdee_30d_avg": tdee_30d_avg,
        "expenditure_reconciliation": expenditure_reconciliation(end_date, tdee_7d_avg, read=query_source_cross_phase),
        "target_deficit_kcal": target_deficit_kcal,
        # #5198: `calorie_target_platform` is the ONE calorie target on this view (#5095). The deficit
        # model's windows are MAINTENANCE CONTEXT (estimated maintenance + the modelled deficit): no key
        # or flag in them is called a target, and the TDEE-minus-deficit figure is not published.
        "calorie_target_platform": calorie_resolver.resolve(end_date),
        # ADR-152/ADR-105: maintenance context carries its method and inputs, so a reader can check
        # the number without reading this source.
        "maintenance_context_7d": _maintenance_context(budget_7d, check_7d),
        "maintenance_context_30d": _maintenance_context(budget_30d),
        # #3931 box 4: the method name (DERIVED from health.tdee, never re-typed) and the
        # impossibility verdict, on the surface that publishes the number. When `basis`
        # begins with "refused: ", `maintenance_context_7d.model_check` is "refused" — the impossibility check
        # refused; the TDEE-minus-deficit figure is not emitted, only the maintenance estimate.
        "maintenance_method": tdee_core.METHOD,
        # #3931 box 3: the SECOND method, offered alongside rather than folded in. It
        # never touches a MET table or a Mifflin coefficient, so it fails in different
        # directions than `maintenance_method` does — and when the two disagree,
        # `maintenance_context_7d.check` below is what refuses. `None` when no intake average or
        # no measured trend exists to back-solve from (ADR-104: absent, not zero).
        "tdee_second_method": tdee_core.tdee_from_trend(intake_avg, trend_lb_wk, days=trend_days),
        "implied_weekly_loss_lbs": implied_weekly_loss_lbs,
        "bmr_change_since_start": bmr_change,
        "coaching_note": "Recalculate targets every 10 lbs lost as BMR decreases. Eating below 1200 kcal (women) or 1500 kcal (men) risks lean mass loss even with adequate protein.",
    }


def _get_hydration_score(args):
    """
    Hydration adequacy scoring: bodyweight-adjusted daily target,
    deficit alerts, rolling average, adequacy rate, and correlation
    with exercise intensity and journal energy scores.
    Source: apple_health (water_intake_ml). Bodyweight target: 35ml/kg (Webb).
    Fallback guidance: Habitify manual log if Apple Health sync is incomplete.
    """
    end = args.get("end_date", pacific_today())
    try:
        _end_dt = datetime.strptime(end, "%Y-%m-%d")
    except (ValueError, TypeError):
        return {"error": f"Could not parse end_date {end!r} — expected YYYY-MM-DD."}
    # Same class as the energy view: `start` defaulted to `now - 30` while `end`
    # came from args, so passing only end_date (a documented registry parameter)
    # produced an inverted BETWEEN that DynamoDB rejects. Hangs off end_date, and
    # 30 INCLUSIVE dates start 29 days back.
    start = args.get("start_date") or (_end_dt - timedelta(days=29)).strftime("%Y-%m-%d")
    target_ml_override = args.get("target_ml")

    # Pull water data from apple_health (SOT for water domain)
    water_items = query_source("apple_health", start, end)
    if not water_items:
        return {
            "error": "No Apple Health data found. Ensure the 9pm HAE automation is running.",
            "hint": "Water field: water_intake_ml in apple_health source.",
        }

    # Get weight for personalized target
    weight_kg = None
    try:
        wt_items = query_source("withings", (datetime.strptime(end, "%Y-%m-%d") - timedelta(days=14)).strftime("%Y-%m-%d"), end)
        if wt_items:
            wt_items.sort(key=lambda x: x.get("date", ""), reverse=True)
            weight_lbs = float(wt_items[0].get("weight_lbs") or 0)
            if weight_lbs > 0:
                weight_kg = round(weight_lbs * 0.453592, 1)
    except Exception:
        pass

    # Compute target: 35ml/kg (Webb's guidance), 2500ml floor, or override
    if target_ml_override:
        daily_target_ml = float(target_ml_override)
        target_basis = f"{int(daily_target_ml)}ml caller override"
    elif weight_kg:
        _bodyweight_ml = round(weight_kg * 35)
        daily_target_ml = max(2500, _bodyweight_ml)
        # The stated basis must multiply out to the target it claims to explain.
        # It was unconditionally "35ml/kg x {weight}kg" even when the 2500ml floor
        # was what actually set the number (120 lbs -> 54.4kg -> 1904ml, published
        # as the basis for a 2500ml target).
        target_basis = (
            f"35ml/kg x {weight_kg}kg = {_bodyweight_ml}ml, raised to the 2500ml minimum floor"
            if _bodyweight_ml < 2500
            else f"35ml/kg x {weight_kg}kg"
        )
    else:
        daily_target_ml = 3000  # reasonable default
        target_basis = "3000ml default"

    daily_target_oz = round(daily_target_ml / 29.5735, 1)

    # Pull exercise intensity for correlation
    # #5398: THE session count — a day's minutes are its visits' minutes claimed once (Hevy's whole-session push and
    # the ride inside it are one gym visit), not the sum of the day's Strava activity times.
    strava_items = query_source("strava", start, end) or []  # query_source already floats Decimals
    visit_min = session_count.count(strava=strava_items, hevy=query_source("hevy", start, end) or [])["by_date"]
    exercise_by_date = {}
    for item in strava_items:
        d = item.get("date", "")
        acts = item.get("activities", [])
        if acts:
            hr_list = [float(a.get("average_heartrate") or 0) for a in acts if a.get("average_heartrate")]
            avg_hr = sum(hr_list) / len(hr_list) if hr_list else 0
            exercise_by_date[d] = {"total_min": round(visit_min.get(d, {}).get("minutes", 0.0), 1), "avg_hr": round(avg_hr, 1)}

    # Build daily rows
    daily_rows = []
    deficit_days = []
    zero_data_days = 0
    water_vals = []

    for item in sorted(water_items, key=lambda x: x.get("date", "")):
        d = item.get("date", "")
        if not d:
            continue
        item = decimal_to_float(item)

        ml = float(item.get("water_intake_ml") or 0)
        oz = float(item.get("water_intake_oz") or (ml / 29.5735 if ml else 0))

        has_data = ml >= 500  # 500ml min = actual reading (same threshold as daily brief)
        if not has_data:
            zero_data_days += 1
            continue

        water_vals.append(ml)
        pct_target = round(ml / daily_target_ml * 100, 1)
        met_target = ml >= daily_target_ml * 0.9  # 90% counts as met
        score = min(100, round(pct_target))

        ex = exercise_by_date.get(d)
        row = {
            "date": d,
            "water_ml": round(ml, 0),
            "water_oz": round(oz, 1),
            "pct_target": pct_target,
            "met_target": met_target,
            "score": score,
            # ADR-104: a day with NO strava record is UNMEASURED, not zero minutes
            # of exercise. That fabricated 0 was then used to CLASSIFY the day
            # (`exercise_min <= 20` -> rest day), so every unmeasured day padded
            # the rest-day average the "you drink LESS on training days"
            # recommendation is computed against.
            "exercise_min": ex["total_min"] if ex else None,
            "exercise_avg_hr": ex["avg_hr"] if ex else None,
        }
        daily_rows.append(row)
        if not met_target:
            deficit_days.append(d)

    if not daily_rows:
        return {
            "error": "No valid water readings found (>= 500ml). Check the 9pm HAE automation.",
            "zero_data_days": zero_data_days,
            "hint": "If the 9pm HAE automation is not running, water data will not appear in the Daily Brief.",
        }

    n = len(daily_rows)
    avg_ml = round(sum(water_vals) / n, 0)
    avg_oz = round(avg_ml / 29.5735, 1)
    adequacy_rate = round((n - len(deficit_days)) / n * 100, 1)
    avg_score = round(sum(r["score"] for r in daily_rows) / n, 1)

    # Streak: current consecutive CALENDAR days at target, anchored to the window
    # end. daily_rows holds only days that cleared the 500ml floor — unlogged days
    # were `continue`d out — so walking it naively jumped calendar gaps (two
    # on-target days in April + two in May read as a 4-day streak across a 17-day
    # silence) and a streak that ended weeks ago was still called "current".
    streak = 0
    streak_note = None
    _prev_date = None
    for row in reversed(daily_rows):
        _row_dt = datetime.strptime(row["date"], "%Y-%m-%d")
        if _prev_date is None:
            # Anchor: the newest logged day must be the window end or the day before.
            if (_end_dt - _row_dt).days > 1:
                streak_note = (
                    f"No current streak: the most recent logged day is {row['date']}, {(_end_dt - _row_dt).days} days before {end}."
                )
                break
        elif (_prev_date - _row_dt).days != 1:
            break  # a calendar gap (unlogged day) ends the streak
        if not row["met_target"]:
            break
        streak += 1
        _prev_date = _row_dt

    # Correlation: exercise days vs rest days. Unmeasured days (exercise_min None)
    # belong to NEITHER side — counting them as rest days is what made the split
    # mostly unknowns.
    ex_days = [r for r in daily_rows if r["exercise_min"] is not None and r["exercise_min"] > 20]
    rest_days = [r for r in daily_rows if r["exercise_min"] is not None and r["exercise_min"] <= 20]
    unmeasured_exercise_days = sum(1 for r in daily_rows if r["exercise_min"] is None)
    ex_avg_ml = round(sum(r["water_ml"] for r in ex_days) / max(1, len(ex_days)), 0) if ex_days else None
    rest_avg_ml = round(sum(r["water_ml"] for r in rest_days) / max(1, len(rest_days)), 0) if rest_days else None

    # Recommendations
    recs = []
    if avg_ml < daily_target_ml * 0.8:
        gap = round((daily_target_ml - avg_ml) / 1000, 1)
        recs.append(
            f"Average intake ({int(avg_ml)}ml) is {int(100 - avg_ml/daily_target_ml*100)}% below target. "
            f"Add ~{gap}L/day — try one extra large glass at each meal."
        )
    if len(deficit_days) > n * 0.5:
        recs.append(
            f"Missing target on {len(deficit_days)}/{n} days ({int(len(deficit_days)/n*100)}%). " "Set a mid-day hydration check alarm."
        )
    if ex_avg_ml and rest_avg_ml and ex_avg_ml < rest_avg_ml:
        recs.append(
            f"Exercise days avg {int(ex_avg_ml)}ml vs rest days {int(rest_avg_ml)}ml — "
            "you are drinking LESS on training days. Add 500ml intra-workout."
        )
    if weight_kg:
        add_per_hr = round(weight_kg * 0.7)  # ~700ml/hr moderate exercise
        recs.append(
            f"At {weight_kg}kg, add ~{add_per_hr}ml for each hour of exercise " f"(above your {int(daily_target_ml)}ml base target)."
        )

    return {
        "period": {"start_date": start, "end_date": end, "days_with_data": n},
        "target": {
            "daily_target_ml": daily_target_ml,
            "daily_target_oz": daily_target_oz,
            "basis": target_basis,
            "weight_kg": weight_kg,
        },
        "summary": {
            "avg_ml": avg_ml,
            "avg_oz": avg_oz,
            "avg_score": avg_score,
            "adequacy_rate_pct": adequacy_rate,
            "deficit_days": len(deficit_days),
            "zero_data_days": zero_data_days,
            "current_streak_days": streak,
            "current_streak_note": streak_note,
        },
        "exercise_correlation": {
            "exercise_days_avg_ml": ex_avg_ml,
            "rest_days_avg_ml": rest_avg_ml,
            "n_exercise_days": len(ex_days),
            "n_rest_days": len(rest_days),
            "n_days_exercise_unmeasured": unmeasured_exercise_days,
            "note": (
                "Higher hydration on exercise days expected — flag if inverted. Days with no Strava record "
                "are excluded from both sides rather than counted as rest days."
            ),
        },
        "deficit_dates": deficit_days,
        "recommendations": recs,
        "daily_breakdown": daily_rows,
    }


# ── #6670: get_daily_metrics view="bed" — the Eight Sleep night-level fields ──────────────
BED_DEFAULT_DAYS = 14
BED_MAX_DAYS = 120
_BED_CONTEXT_FIELDS = ("sleep_score", "toss_turn_count", "toss_turn_count_omitted_reason")


def _bed_device(day: str) -> str | None:
    """The device that measured `day`, from the registry's dated device boundaries (#6670)."""
    from ingestion.source_registry import device_boundaries, device_epoch_start

    bounds = device_boundaries("eightsleep")
    start = device_epoch_start("eightsleep", day)
    if start is None:
        return bounds[0]["from_device"] if bounds else None
    return next(b["to_device"] for b in bounds if b["date"] == start)


def _bed_daily_view(args):
    """The owner's per-night Eight Sleep read: the owner-only fuller-response fields, each night labelled
    with the device that measured it. Field-selective: the owner-only names come from FIELD_TIERS, never
    a row dump. A field the night does not carry is absent, never zero (ADR-104)."""
    from privacy.field_tiers import FIELD_TIERS, TIER_OWNER_ONLY

    end = args.get("end_date") or pacific_today()
    try:
        end_dt = datetime.strptime(str(end), "%Y-%m-%d")
        start = args.get("start_date") or (end_dt - timedelta(days=BED_DEFAULT_DAYS - 1)).strftime("%Y-%m-%d")
        start_dt = datetime.strptime(str(start), "%Y-%m-%d")
    except ValueError:
        return {"error": f"Could not parse start_date/end_date ({args.get('start_date')!r}, {end!r}) — expected YYYY-MM-DD."}
    if start_dt > end_dt or (end_dt - start_dt).days >= BED_MAX_DAYS:
        return {"error": f"start_date must be on or before end_date and the window at most {BED_MAX_DAYS} days."}
    owner_fields = sorted(f for f, t in FIELD_TIERS.get("eightsleep", {}).items() if t == TIER_OWNER_ONLY)
    nights = []
    for row in sorted(query_source("eightsleep", str(start), str(end)), key=lambda r: str(r.get("date") or r.get("sk") or "")):
        day = str(row.get("date") or str(row.get("sk", "")).replace("DATE#", ""))[:10]
        night = {"date": day, "device": _bed_device(day)}
        for f in (*_BED_CONTEXT_FIELDS, *owner_fields):
            if row.get(f) is not None:
                night[f] = row[f]
        nights.append(night)
    from ingestion.source_registry import device_boundaries

    return decimal_to_float(
        {
            "start_date": str(start),
            "end_date": str(end),
            "nights": nights,
            "nights_with_fuller_fields": sum(1 for n in nights if any(f in n for f in owner_fields)),
            "device_boundaries": list(device_boundaries("eightsleep")),
            "note": (
                "Dates are wake dates. Each night names the bed that measured it; compare levels across a device "
                "boundary with care. A missing field is absent, not zero. Temperatures are the main session's hourly "
                "bed/room readings (C); rmssd_median is the median 5-minute RMSSD (ms)."
            ),
            "privacy": "Owner channel: these Eight Sleep fields are owner-only — never public and never quoted into an AI narrative.",
        }
    )


def tool_get_daily_metrics(args):
    """Unified daily metrics dispatcher.
    movement_score lives in tools_lifestyle; energy_expenditure and hydration_score are local.
    """
    from mcp.tools_lifestyle import _get_movement_score

    VALID_VIEWS = {
        "movement": _get_movement_score,
        "energy": _get_energy_expenditure,
        "hydration": _get_hydration_score,
        "watch": lambda a: _watch_daily_view(a, query_source),  # #4979: the Apple Watch's signals, labelled by source
        "bed": _bed_daily_view,  # #6670: the Eight Sleep night-level fields, labelled by device epoch
    }
    view = (args.get("view") or "movement").lower().strip()
    if view not in VALID_VIEWS:
        return {
            "error": f"Unknown view '{view}'.",
            "valid_views": list(VALID_VIEWS.keys()),
            "hint": "'movement' for NEAT/step score, 'energy' for calorie expenditure vs intake, 'hydration' for daily water intake adequacy, 'watch' for the Apple Watch's signals, 'bed' for the Eight Sleep night-level fields.",
        }
    return VALID_VIEWS[view](args)


# R13-F09: Standard medical disclaimer injected into all health-assessment responses.
_HEALTH_DISCLAIMER = (
    "For personal health tracking only. Not medical advice. "
    "Consult a qualified healthcare provider before making health decisions based on this data."
)


# ── BS-MP1: Autonomic Balance Score ──────────────────────────────────────
