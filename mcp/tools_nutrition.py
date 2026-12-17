"""
Nutrition tools: micronutrients, meal timing, macros, food log.
"""

import math
from collections import defaultdict
from datetime import datetime, timedelta

from common import nutrition_consistency as _nc  # #6195: the target-neutral consistency switchboard
from health import (
    calorie_target as calorie_resolver,  # #5095: the ONE calorie target
    deficit_disclosures,  # #3754: BS-12 cutoff provenance + the ADR-104 sentence
    eating_window,  # #5099: THE eating window (charter nutrition.eating_window)
    macro_floors,
    nutrition_logging,  # #6195 F3: the complete-log rule (#5607/#5954)
    protein_engine,  # #5098: THE protein hit, the charter range and the feedings
    tdee as tdee_core,  # ADR-152 / #2310: THE one TDEE definition
    training_output_channel,  # #3754: THE training-output input (daily training load, never Strava kJ)
)

from mcp.core import (
    annotate_empty_with_coverage,
    get_profile,
    pacific_today,
    parallel_query_sources_cross_phase,
    phase_scope_block,
    query_source_cross_phase,
)
from mcp.nutrition_micronutrients import (  # noqa: F401 — re-exported; dispatch + tests read them here
    _MICRO_CATEGORY_ORDER,
    _MICRONUTRIENT_TARGETS,
    _OMEGA_RATIO_TARGET,
    _get_micronutrient_report,
)


def _nutrition_through_date():
    """The latest COMPLETE nutrition day — the default end of any nutrition range.

    MacroFactor is a manual end-of-day Dropbox upload, so it is ALWAYS ~24h behind
    by design: today's intake doesn't exist until tomorrow. Defaulting a range to
    `today` (the old behavior across these tools) makes Claude read an absent today
    as "0 calories / hasn't logged today" — a pipeline characteristic mis-framed as
    a user failure. Anchor to yesterday (the latest complete day), matching
    tool_get_food_log. Callers may still pass an explicit end_date.
    """
    # Pacific day: "yesterday" must be relative to the PT calendar, else a caller in
    # the UTC-evening window gets today's (still-empty) PT day. See AUDIT BUG-03.
    return (datetime.strptime(pacific_today(), "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")


_DEFAULT_RANGE_DAYS = 30


def _nutrition_default_range(args, days=_DEFAULT_RANGE_DAYS):
    """Resolve (start_date, end_date) for a view the caller gave no explicit range.

    Both ends MUST come from one calendar frame. Every view used to anchor its end to
    `_nutrition_through_date()` (Pacific yesterday) while deriving its start from
    `datetime.now(timezone.utc) - 29 days`. Two frames defining one window make its
    LENGTH depend on where the clock sits relative to the UTC/PT boundary — 30 inclusive
    dates in the PT morning, 29 in the UTC-evening window — while the registry documents
    a flat "default: 30 days ago". Deriving the start from the RESOLVED end makes the
    span exactly `days` inclusive dates at every hour, and matches how the macros view
    (`_get_macro_targets`) has always computed its rolling window.
    """
    end_date = args.get("end_date") or _nutrition_through_date()
    start_date = args.get("start_date") or (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    return start_date, end_date


def _latest_weight_lbs(wt_items):
    """The most recent Withings weight in `wt_items`, or None.

    A Withings row can sync WITHOUT a weight (a body-composition-only or partial sync),
    so "the latest row" is not the same thing as "the latest weigh-in". Reading
    `.get('weight_lbs', 0)` off the newest row put a ZERO through Mifflin-St Jeor and
    produced a 1508 kcal/day target for a 220 lb man (ADR-104: an absent measurement is
    not a measurement of zero). Pick the newest row that actually carries a weight.
    """
    for item in sorted(wt_items or [], key=lambda x: x.get("date", ""), reverse=True):
        raw = item.get("weight_lbs")
        if raw in (None, ""):
            continue
        try:
            val = float(raw)
        except (TypeError, ValueError):
            continue
        if val > 0:
            return val
    return None


#: Last-resort MAINTENANCE stand-in for the deficit views when neither a weigh-in nor a profile
#: height exists — the "we could not compute one" branch. #5095: it is no longer anyone's calorie
#: TARGET (the name is historical); the macros view grades against health.calorie_target.
_DEFAULT_CALORIE_TARGET = 2400


def _trend_check(end_date, tdee, intake_avg, days=14):
    """#3931 box 2: the impossibility verdict for `end_date`, from live weigh-ins.

    Queries Withings over the trailing `days` window, takes the endpoint trend, and asks
    `health.tdee.implied_deficit_vs_trend` whether the model-implied deficit and the
    measured trend can both be true. A Withings outage is an ABSENT trend, which the
    check reports as `published_unverified_...` — never as agreement.
    """
    try:
        end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    except (TypeError, ValueError):
        return tdee_core.implied_deficit_vs_trend(tdee, intake_avg, None, 0)
    try:
        wt_rows = query_source_cross_phase("withings", (end_dt - timedelta(days=days)).strftime("%Y-%m-%d"), end_date)
    except Exception:
        wt_rows = []
    trend, span = tdee_core.weight_trend_lb_per_wk(wt_rows)
    return tdee_core.implied_deficit_vs_trend(tdee, intake_avg, trend, span)


# #5001: on 2026-10-18 this view printed -4.38 lb/wk (`calorie_target_check.weight_trend_lb_per_wk`) beside the
# plan's 4.12 for the same body. The check's trend is the TDEE back-solve's ENDPOINT input (#3931, ruled a different
# quantity in `mcp.shared_quantities`) — it stays, labelled; the loss rate is `shared_quantities.loss_rate_lb_wk`.
TREND_CHECK_NOTE = (
    "weight_trend_lb_per_wk here is the first-vs-last ENDPOINT slope the impossibility check needs (signed, negative = losing) — "
    "NOT the loss rate. The loss rate is shared_quantities.loss_rate_lb_wk (14-day least-squares, water weeks excluded), "
    "the number plan_next_session's critics read."
)


def _labelled_trend_check(check):
    return {**check, "weight_trend_is_not_the_loss_rate": TREND_CHECK_NOTE} if isinstance(check, dict) else check


def _shared_loss_rate(end_date):
    """THE stated loss rate for the view's end date (#5001). A failed read is named, never a missing key."""
    from mcp import shared_quantities

    try:
        return shared_quantities.loss_rate_lb_wk(end_date)
    except Exception as e:  # noqa: BLE001 — an unreadable rate is unknown, never 0
        return {"value": None, "source": shared_quantities.LOSS_RATE_SOURCE, "read_failed": f"{type(e).__name__}: {e}"[:160]}


def _hevy_workouts(start_date, end_date):
    """The Hevy set log over the window — the worked-set input to `exercise_energy`.

    #3931: without it the lifting term falls back to the stated 0.25 work fraction of
    logged duration. A Hevy outage therefore costs precision, never correctness, and the
    branch names itself in the returned `basis`.

    #4032: read through #4030's `_read_hevy_all_phases` — the ONE Hevy read path — rather
    than the plain `query_source("hevy", …)` default. `SOURCE#hevy` is RAW_TIMESERIES in
    `phase_taxonomy`: kept forever, genesis-ANCHORED on read, never HIDDEN, so the window
    passed in is what bounds recency. Through the default this trailing window truncated
    at the current genesis, which re-introduced on a schedule exactly the worked-set loss
    #3931 added this term to prevent — and made the calorie TARGET step at every restart.
    """
    try:
        from mcp.tools_strength import _read_hevy_all_phases

        return _read_hevy_all_phases(start_date, end_date)[0]
    except Exception:
        return []


def _energy_budget(end_date, deficit_kcal=tdee_core.DEFAULT_DEFICIT_KCAL, weight_lbs=None, intake_avg=None):
    """The ADR-152 energy budget for `end_date`, or None when it cannot be computed.

    ONE definition, shared with `mcp/tools_health._get_energy_expenditure` and the site's
    `estimate_mifflin` fallback: Mifflin-St Jeor BMR + MEASURED trailing-7-day exercise
    energy, deficit applied to the TARGET only (#2310). The flat x1.55 activity
    multiplier this module used to carry is retired — it published 3055 kcal as "today's
    calorie target" while the energy view published 1557 for the same day and the same
    weight.

    Returns None (never a guess) when weight or profile height is absent: Mifflin is
    6.25 kcal per cm of height, so assuming one publishes a number he would eat to,
    derived from a guess, with nothing saying so (ADR-104).
    """
    try:
        end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    except (TypeError, ValueError):
        return None
    if weight_lbs is None:
        try:
            weight_lbs = _latest_weight_lbs(
                query_source_cross_phase("withings", (end_dt - timedelta(days=14)).strftime("%Y-%m-%d"), end_date)
            )
        except Exception:
            return None
    if weight_lbs is None:
        return None

    profile = get_profile() or {}
    height_in = profile.get("height_inches")
    if not height_in:
        return None
    # No `now=` on purpose: this module must not import `timezone` at all, so no default
    # in it CAN read the UTC wall clock (tests/test_pacific_date_selection.py — the frame
    # mismatch that made a 30-day window 29 days in the UTC-evening hour). An AGE is not a
    # window boundary, so `resolve_age`'s own clock is the right one here.
    age_years, age_basis, _ = tdee_core.resolve_age(profile.get("date_of_birth"))

    weight_kg = float(weight_lbs) * tdee_core.LB_TO_KG
    d7_start = (end_dt - timedelta(days=tdee_core.EXERCISE_WINDOW_DAYS - 1)).strftime("%Y-%m-%d")
    try:
        strava_7d = query_source_cross_phase("strava", d7_start, end_date)
    except Exception:
        strava_7d = []
    ex = tdee_core.exercise_energy(strava_7d, weight_kg, _hevy_workouts(d7_start, end_date))

    # #3931: TDEE first, then the impossibility check against the measured weight trend,
    # then the target — in that order, because the check needs a TDEE to judge.
    probe = tdee_core.energy_budget(
        weight_lbs=weight_lbs,
        height_inches=height_in,
        age_years=age_years,
        age_basis=age_basis,
        sex=(profile.get("biological_sex") or "male"),
        exercise_kcal=ex["kcal"],
        exercise_energy_days=ex["days"],
        exercise_energy_basis=ex["basis"],
        window_days=tdee_core.EXERCISE_WINDOW_DAYS,
        deficit_kcal=deficit_kcal,
        lifting=ex.get("lifting"),
    )
    check = _trend_check(end_date, probe["tdee"], intake_avg) if (probe and intake_avg is not None) else None

    return tdee_core.energy_budget(
        weight_lbs=weight_lbs,
        height_inches=height_in,
        age_years=age_years,
        age_basis=age_basis,
        sex=(profile.get("biological_sex") or "male"),
        exercise_kcal=ex["kcal"],
        exercise_energy_days=ex["days"],
        exercise_energy_basis=ex["basis"],
        window_days=tdee_core.EXERCISE_WINDOW_DAYS,
        deficit_kcal=deficit_kcal,
        trend_check=check,
        lifting=ex.get("lifting"),
    )


def expenditure_reconciliation(end_date, model_measured_kcal=None, read=None):
    """#5097: which of the three burn estimates matches the scale, for `end_date`.

    The MCP binding of `health.expenditure_reconciler.reconcile_window`: the shared
    loss rate (`shared_quantities.loss_rate_lb_wk`, through `read`), the macrofactor
    rows, the ADR-152 TDEE (`model_measured_kcal`, or this module's `_energy_budget`)
    and the platform-flat estimate. The calorie resolver (#5095) and the titration
    engine (#5096) call this; `get_daily_metrics view=energy` carries it. A failed read
    is named in the payload, never raised into the view that carries it."""
    from health import expenditure_reconciler

    from mcp import shared_quantities

    read = read or query_source_cross_phase
    try:
        if model_measured_kcal is None:
            model_measured_kcal = (_energy_budget(end_date) or {}).get("tdee")
        return expenditure_reconciler.reconcile_window(
            end_date,
            read_loss_rate=lambda d: shared_quantities.loss_rate_lb_wk(d, read=read),
            read_macrofactor=lambda s, e: read("macrofactor", s, e),
            model_measured_kcal=model_measured_kcal,
        )
    except Exception as e:  # noqa: BLE001 — an unreadable reconciliation is unknown, never a verdict
        return {"method": expenditure_reconciler.METHOD, "read_failed": f"{type(e).__name__}: {e}"[:160]}


# ── MacroFactor reference data ──

# RDA: NIH DRI for adult males 31-50. "optimal": longevity targets per Attia/Patrick (not official guidelines). "upper": NIH Tolerable Upper Intake Level.
_LEUCINE_MPS_THRESHOLD = 2.5  # g leucine per meal to trigger MPS (Phillips / Attia)


def _avg_sleep_onset_hour(start_date, end_date):
    """Average local sleep-onset hour over the window, from the Eight Sleep partition.

    Reader/writer agreement: `ingestion/eightsleep_lambda.py` writes `sleep_onset_hour`
    (a LOCAL fractional hour, e.g. 23.9, derived with the night's tz offset) alongside the
    raw UTC ISO `sleep_start`. This block used to read `sleep_start_local` / `sleep_onset_local`
    — the first is a GARMIN field name, the second has no writer anywhere in the repo — and
    then sliced `str(onset_str)[:5]` off it, which would have parsed "2026-" even had the
    field existed. Two independent faults over one feature is why nobody ever saw the
    sleep-overlap section fail: it was permanently dark, always "no_sleep_data", and Panda's
    ">=3h before sleep onset" flag could never fire.

    Returns None (never 0) when nothing in the window carries an onset.
    """
    onsets = []
    try:
        for si in query_source_cross_phase("eightsleep", start_date, end_date):
            hour = si.get("sleep_onset_hour")
            if hour is None and si.get("sleep_start"):
                hour = _hour_from_iso_local(si["sleep_start"])
            if hour is None:
                continue
            try:
                h = float(hour) % 24
            except (TypeError, ValueError):
                continue
            # An onset recorded before 08:00 local is a past-midnight bedtime; lift it onto
            # the same evening axis as the last bite so the gap arithmetic stays monotonic.
            onsets.append(h if h > 8 else h + 24)
    except Exception:
        return None
    return sum(onsets) / len(onsets) if onsets else None


def _hour_from_iso_local(ts_str):
    """Pacific fractional hour of a UTC ISO timestamp — the same conversion
    `mcp/helpers.py` applies when back-filling `sleep_onset_hour` from `sleep_start`."""
    try:
        from common.pacific_time import PACIFIC, parse_iso_utc

        dt = parse_iso_utc(ts_str)
        if dt is None:
            return None
        local = dt.astimezone(PACIFIC)
        return round(local.hour + local.minute / 60 + local.second / 3600, 2)
    except Exception:
        return None


def _charter_window_summary(daily_rows):
    """#5099: the charter's eating window (nutrition.eating_window) and the period's inside / outside / unknown days."""
    statuses = [r["charter_window"] for r in daily_rows]
    return {
        "window": eating_window.describe(),
        "days_inside": statuses.count("inside"),
        "days_outside": statuses.count("outside"),
        "days_unknown": statuses.count("unknown"),
    }


def _get_meal_timing(args):
    """
    Eating window analysis: first bite, last bite, window duration, caloric distribution
    across morning/midday/evening/late, circadian consistency (SD of meal times),
    and overlap with sleep onset. Based on Satchin Panda / Salk Institute TRF research.
    """
    start_date, end_date = _nutrition_default_range(args)

    raw = query_source_cross_phase("macrofactor", start_date, end_date)
    items, excluded_days = nutrition_logging.complete_logs(raw), nutrition_logging.incomplete_days(raw)  # #6401: whole days
    if not items:
        return {"error": "No complete MacroFactor day for range.", "start_date": start_date, "end_date": end_date}

    def t2d(t):
        if not t:
            return None
        try:
            p = str(t).strip().split(":")
            return int(p[0]) + int(p[1]) / 60
        except Exception:
            return None

    def d2hm(d):
        if d is None:
            return None
        h = int(d) % 24
        m = int(round((d % 1) * 60))
        if m == 60:
            h += 1
            m = 0
        return f"{h:02d}:{m:02d}"

    daily_rows = []
    first_bites = []
    last_bites = []
    windows = []

    # `.get("date", "")`, not `x["date"]`: one malformed partition row without the
    # attribute used to raise KeyError straight out of the tool and take down the whole
    # answer, where the micronutrient view (which does not sort) kept working.
    for item in sorted(items, key=lambda x: x.get("date", "")):
        food_log = item.get("food_log", [])
        if not food_log:
            continue
        times = []
        entries_skipped = 0
        morning_cal = midday_cal = evening_cal = late_cal = 0.0
        for entry in food_log:
            td = t2d(entry.get("time"))
            cal = float(entry.get("calories_kcal", 0) or 0)
            if td is None:
                # `t2d` parses only HH:MM, and the string comes straight from a MacroFactor
                # CSV column whose format the platform does not control. A dropped entry
                # shrinks the eating window AND (before the denominator fix below) deflated
                # every distribution percentage — silently. Count it and publish the count.
                entries_skipped += 1
                continue
            times.append(td)
            if td < 11:
                morning_cal += cal
            elif td < 15:
                midday_cal += cal
            elif td < 20:
                evening_cal += cal
            else:
                late_cal += cal
        if not times:
            continue
        fb = min(times)
        lb = max(times)
        wh = round(lb - fb, 2)
        # ADR-104: divide by what was actually BUCKETED, not by the day-level rollup.
        # `macrofactor_lambda` drops zero-valued totals at write time, so a day missing
        # `total_calories_kcal` published a factual 0.0% in every bucket — a fully logged
        # day reading as "no calories in any part of the day" — and whenever the rollup and
        # the entries disagreed the four percentages silently failed to sum to 100.
        located_cal = morning_cal + midday_cal + evening_cal + late_cal
        day_cal = float(item.get("total_calories_kcal", 0) or 0)
        row = {
            "date": item.get("date", ""),
            "first_bite": d2hm(fb),
            "last_bite": d2hm(lb),
            "eating_window_hrs": wh,
            "total_calories": round(day_cal or located_cal, 0),
            "located_calories": round(located_cal, 0),
            "distribution": {
                "morning_pct": round(morning_cal / located_cal * 100, 1) if located_cal else 0,
                "midday_pct": round(midday_cal / located_cal * 100, 1) if located_cal else 0,
                "evening_pct": round(evening_cal / located_cal * 100, 1) if located_cal else 0,
                "late_pct": round(late_cal / located_cal * 100, 1) if located_cal else 0,
            },
            "late_eating_flag": lb >= 20.0,
            "entries_skipped": entries_skipped,
            # #5099: the charter's window (nutrition.eating_window, 16:8) graded on the day's meal rows — inside /
            # outside / unknown, one definition with the day grade (health.eating_window)
            "charter_window": eating_window.evaluate_day(food_log)["status"],
        }
        first_bites.append(fb)
        last_bites.append(lb)
        windows.append(wh)
        daily_rows.append(row)

    if not daily_rows:
        return {"error": "No food log entries with timestamps found."}

    n = len(daily_rows)
    avg_fb = sum(first_bites) / n
    avg_lb = sum(last_bites) / n
    avg_win = round(sum(windows) / n, 1)

    def stdev(vals):
        """Sample SD, or None below n=2.

        ADR-104/105: returning the literal 0 here is not a neutral placeholder — 0 is the
        BEST possible value on a consistency scale, so ONE logged day read as perfect
        circadian consistency and simultaneously suppressed the '>1.5h SD' flag. The one
        case where the tool has no idea was the case where it reassured him.
        """
        n2 = len(vals)
        if n2 < 2:
            return None
        m = sum(vals) / n2
        return round(math.sqrt(sum((v - m) ** 2 for v in vals) / (n2 - 1)), 2)

    fb_sd = stdev(first_bites)
    lb_sd = stdev(last_bites)
    late_days = sum(1 for r in daily_rows if r["late_eating_flag"])
    sleep_onset_avg = _avg_sleep_onset_hour(start_date, end_date)

    pre_sleep_gap = None
    if sleep_onset_avg is not None:
        gap = sleep_onset_avg - avg_lb
        if gap < 0:
            gap += 24
        pre_sleep_gap = round(gap, 1)

    # Panda/Salk 2018: 10h optimal TRF window; 12h minimum for metabolic benefit
    trf_flags = []
    if avg_win > 12:
        trf_flags.append(
            f"Average eating window is {avg_win}h — wider than the 10h TRF target. Try compressing to <10h for metabolic benefit."
        )
    if fb_sd is not None and fb_sd > 1.5:
        trf_flags.append(f"First bite time varies by {fb_sd}h SD — inconsistent circadian signalling. Aim for <1h variation.")
    if late_days > n * 0.3:
        trf_flags.append(f"Eating after 8pm on {late_days}/{n} days. Late eating suppresses melatonin-mediated metabolic signalling.")
    # >=3h pre-sleep fasting allows GLP-1 clearance (Panda 2018, Huberman); <2.5h too close
    if pre_sleep_gap is not None and pre_sleep_gap < 2.5:
        trf_flags.append(
            f"Average last bite → sleep gap is only {pre_sleep_gap}h. Panda recommends ≥3h to allow GLP-1 clearance before sleep onset."
        )

    return {
        "period": {"start_date": start_date, "end_date": end_date, "days_with_data": n, "days_excluded_incomplete": excluded_days},
        "eating_window": {
            "avg_first_bite": d2hm(avg_fb),
            "avg_last_bite": d2hm(avg_lb),
            "avg_window_hrs": avg_win,
            "first_bite_consistency_sd_hrs": fb_sd,
            "last_bite_consistency_sd_hrs": lb_sd,
            "consistency_n_days": n,
            "trf_status": "OPTIMAL" if avg_win <= 10 else "BORDERLINE" if avg_win <= 12 else "WIDE",
            "charter_window": _charter_window_summary(daily_rows),  # #5099: the PLAN's window, not the TRF line above
        },
        "late_eating": {"days_eating_after_8pm": late_days, "pct_days": round(late_days / n * 100, 1)},
        "sleep_overlap": {
            "avg_last_bite_to_sleep_hrs": pre_sleep_gap,
            "status": (
                "GOOD"
                if pre_sleep_gap and pre_sleep_gap >= 3
                else "MARGINAL" if pre_sleep_gap and pre_sleep_gap >= 2 else "TOO_CLOSE" if pre_sleep_gap else "no_sleep_data"
            ),
        },
        "circadian_flags": trf_flags,
        "daily_breakdown": daily_rows,
    }


def _get_nutrition_summary(args):
    """
    Daily macro breakdown + rolling averages for any date range.
    Returns per-day rows and period averages for calories, protein, carbs, fat, fiber,
    sodium, caffeine, omega-3, and key micronutrients.
    """
    start_date, end_date = _nutrition_default_range(args)

    items = query_source_cross_phase("macrofactor", start_date, end_date)

    if not items:
        return {"error": "No MacroFactor data found for the requested range.", "start_date": start_date, "end_date": end_date}

    MACRO_FIELDS = [
        ("total_calories_kcal", "calories_kcal"),
        ("total_protein_g", "protein_g"),
        ("total_carbs_g", "carbs_g"),
        ("total_fat_g", "fat_g"),
        ("total_fiber_g", "fiber_g"),
        ("total_sodium_mg", "sodium_mg"),
        ("total_caffeine_mg", "caffeine_mg"),
        ("total_omega3_total_g", "omega3_total_g"),
        ("total_potassium_mg", "potassium_mg"),
        ("total_magnesium_mg", "magnesium_mg"),
        ("total_vitamin_d_mcg", "vitamin_d_mcg"),
        ("total_alcohol_g", "alcohol_g"),
    ]

    daily_rows = []
    for item in sorted(items, key=lambda x: x.get("date", "")):  # `.get`: a row with no date must not KeyError the tool
        # #6401 `log_state`: complete | partial | missing. Every row is returned; only complete rows are averaged below.
        row = {"date": item.get("date", ""), "entries_logged": item.get("entries_count", 0), **nutrition_logging.log_fields(item)}
        for db_field, out_field in MACRO_FIELDS:
            v = item.get(db_field)
            if v is not None:
                row[out_field] = float(v)
        # Derived: protein % of calories
        cal = row.get("calories_kcal", 0)
        prot = row.get("protein_g", 0)
        if cal > 0:
            row["protein_pct_of_calories"] = round(prot * 4 / cal * 100, 1)
        # Board rec 1A: fiber density (Norton) — normalizes for caloric intake
        fib = row.get("fiber_g", 0)
        if cal > 0 and fib > 0:
            row["fiber_per_1000kcal"] = round(fib / (cal / 1000), 1)
        daily_rows.append(row)

    whole_rows = [r for r in daily_rows if r["log_state"] == nutrition_logging.DAY_COMPLETE]  # #6401

    def field_n(field):
        return sum(1 for r in whole_rows if field in r)

    def avg(field):
        vals = [r[field] for r in whole_rows if field in r]
        return round(sum(vals) / len(vals), 1) if vals else None

    averages = {out: avg(out) for _, out in MACRO_FIELDS}
    averages["protein_pct_of_calories"] = avg("protein_pct_of_calories")
    averages["fiber_per_1000kcal"] = avg("fiber_per_1000kcal")

    # Reference targets. #5095: calories are the ONE calorie target (health.calorie_target — the number the macros view,
    # scoring, the emails and the coach read). This view kept a 2,400 kcal literal after the resolver landed, so the coach
    # packet graded his intake against a target the charter retired. An unavailable target is no row, never a stand-in.
    # Protein is the plan's floor (common.constants, #4540).
    kcal_target = calorie_resolver.resolve(end_date).get("kcal")
    TARGETS = {
        **({"calories_kcal": kcal_target} if kcal_target else {}),
        "protein_g": protein_engine.range_low(),
        "fiber_g": macro_floors.floor_g("fibre"),  # #5102: the charter floor, not a second 30 g literal
        "fiber_per_1000kcal": 14,  # Board rec 1A (Norton): minimum fiber density
        "sodium_mg": 2300,
        "omega3_total_g": 2.0,
        "vitamin_d_mcg": 20,
    }
    target_comparison = {}
    for field, target in TARGETS.items():
        avg_val = averages.get(field)
        if avg_val is not None:
            target_comparison[field] = {
                "target": target,
                "average": avg_val,
                "gap": round(avg_val - target, 1),
                "pct_of_target": round(avg_val / target * 100, 1),
                # ADR-105: `avg()` averages a per-FIELD sample, but the only n published used to
                # be `period.days_with_data` — the count of ROWS. A nutrient MacroFactor tracks
                # sporadically averaged over a smaller, invisible sample than the payload
                # advertised. Each comparison now states the n behind its own number.
                "n": field_n(field),
            }

    return {
        # #6401: + complete_days / partial_days / averages_basis / averages_below_minimum — what the averages cover
        "period": {"start_date": start_date, "end_date": end_date, **nutrition_logging.period_fields(daily_rows, start_date, end_date)},
        "daily_averages": averages,
        "target_comparison": target_comparison,
        "daily_breakdown": daily_rows,
    }


def _get_macro_targets(args):
    """
    Compare actual nutrition vs calorie / protein targets.
    Pulls recent Withings weight to compute TDEE-based calorie target,
    then scores daily adherence to each macro goal.
    """
    end_date = args.get("end_date", _nutrition_through_date())
    days = int(args.get("days", 30))
    start_date = args.get("start_date") or ((datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=days - 1)).strftime("%Y-%m-%d"))
    calorie_target = args.get("calorie_target")  # optional override
    protein_target = args.get("protein_target")  # optional override

    items = query_source_cross_phase("macrofactor", start_date, end_date)

    if not items:
        return {"error": "No MacroFactor data found.", "start_date": start_date, "end_date": end_date}

    # ADR-152 (#2310): the published target is `tdee - deficit`, from the ONE definition
    # in `health.tdee`. This view used to publish a MAINTENANCE figure (BMR x 1.55, no
    # deficit) as "calories_kcal" under `targets` and grade adherence against it, while
    # `get_daily_metrics view=energy` told him to eat ~1500 kcal less. Adherence is now
    # re-based on the target he is actually asked to hit — changeover 2026-08-09, cycle
    # 13's genesis, so the denominator break lands on a cycle boundary.
    # #3931: the impossibility check needs the measured intake, so it is averaged BEFORE
    # the budget is built. A day MacroFactor could not total carries no rollup and is
    # absent from this mean (ADR-104) — it is not a zero-calorie day.
    # #6401: COMPLETE days only (`nutrition_logging.day_state`) — a partly imported row is not a day's intake.
    _logged = [
        float(i["total_calories_kcal"]) for i in nutrition_logging.complete_logs(items) if i.get("total_calories_kcal") not in (None, "")
    ]
    _intake_avg = round(sum(_logged) / len(_logged), 1) if _logged else None

    # #5095: the graded target is the ONE calorie target (health.calorie_target — the number scoring,
    # the emails, the coach and the critics use), never TDEE minus a flat deficit. The ADR-152 budget
    # still ships beside it as MAINTENANCE context (TDEE + its trend check), not as a target.
    budget = None if calorie_target else _energy_budget(end_date, intake_avg=_intake_avg)
    resolved = calorie_resolver.resolve(end_date)
    calorie_target = calorie_target or resolved["kcal"]
    protein_target = protein_target or protein_engine.range_low()  # the charter range low = the plan's floor (#4540, #5098)

    def measured(item, field):
        """The day's rollup for `field`, or None when the day carries none.

        ADR-104: `float(item.get(field, 0) or 0)` folded an UNLOGGED day into the adherence
        denominator as a failure. `macrofactor_lambda` drops zero-valued rollups at write
        time, so a day it could not total is exactly a day with the key absent — and the
        hit-rate he is graded on fell for days he simply did not upload.
        """
        raw = item.get(field)
        if raw in (None, ""):
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None

    daily_rows = []
    hits = {"calorie": 0, "protein": 0, "fiber": 0}
    measured_days = {"calorie": 0, "protein": 0, "fiber": 0}
    for item in sorted(items, key=lambda x: x.get("date", "")):  # `.get`: a row with no date must not KeyError the tool
        cal = measured(item, "total_calories_kcal")
        prot = measured(item, "total_protein_g")
        fiber = measured(item, "total_fiber_g")
        fat = measured(item, "total_fat_g")
        carbs = measured(item, "total_carbs_g")

        hit_cal = (0.85 <= cal / calorie_target <= 1.10) if (cal is not None and calorie_target) else None
        prot_day = protein_engine.evaluate_day(item, floor=protein_target)  # #5098: THE hit (strict, #5003) + the feedings
        hit_prot = prot_day["hit"]
        floors_day = macro_floors.evaluate_day(item)
        hit_fiber = floors_day["fibre"]["met"]  # ONE fibre hit: the charter floor (#5102)
        log_state = nutrition_logging.day_state(item)
        if log_state != nutrition_logging.DAY_COMPLETE:  # #6401: listed with its state, not graded — never a miss
            hit_cal = hit_prot = hit_fiber = None
        for axis, hit in (("calorie", hit_cal), ("protein", hit_prot), ("fiber", hit_fiber)):
            if hit is not None:
                measured_days[axis] += 1
                hits[axis] += int(hit)

        daily_rows.append(
            {
                "date": item.get("date", ""),
                **nutrition_logging.log_fields(item),
                "calories_kcal": round(cal, 0) if cal is not None else None,
                "calories_pct": round(cal / calorie_target * 100, 1) if (cal is not None and calorie_target) else None,
                "protein_g": round(prot, 1) if prot is not None else None,
                "protein_pct": round(prot / protein_target * 100, 1) if prot is not None else None,
                "fat_g": round(fat, 1) if fat is not None else None,
                "carbs_g": round(carbs, 1) if carbs is not None else None,
                "fiber_g": round(fiber, 1) if fiber is not None else None,
                "hit_calorie_target": hit_cal,
                "hit_protein_target": hit_prot,
                "protein_feedings_40g": prot_day["feedings_40g"],  # None = no timed food-log rows (unknown, never 0)
                "protein_first_feeding_behind": prot_day["first_feeding_behind"],
                "hit_fiber_target": hit_fiber,
                "floors": floors_day,  # #5102: fat / carb / fibre floor, value + floor + met + unknown
            }
        )

    def hit_pct(axis):
        n_axis = measured_days[axis]
        return round(hits[axis] / n_axis * 100, 1) if n_axis else None

    n = len(daily_rows)
    return {
        "period": {"start_date": start_date, "end_date": end_date, "days_with_data": n},
        # #4032: the MacroFactor rows this view graded, and the phases they came from.
        # The budget's own inputs (withings + strava + hevy) are read inside
        # `_energy_budget` over their own 7-day window and are named in
        # `targets.calorie_target_detail.inputs`.
        "phase_scope": phase_scope_block({f"macrofactor[{start_date}..{end_date}]": items}),
        "targets": {
            "calories_kcal": calorie_target,
            "protein_g": protein_target,
            "fiber_g": macro_floors.floor_g("fibre"),  # #5102: the charter floor, not a second 30 g literal
            "macro_floors_g": {m: macro_floors.floor_g(m) for m in macro_floors.MACROS},  # #5102: the charter's floors
            # ADR-105: the target ships with its source and provenance (#5095: the ONE resolver).
            "calorie_target_detail": None if args.get("calorie_target") else resolved,
            "calorie_target_method": "health.calorie_target.resolve",
            "calorie_target_basis": "caller_override" if args.get("calorie_target") else resolved["source"],
            # The ADR-152 energy budget: MAINTENANCE context (TDEE, method, inputs, trend check) — not the target.
            "energy_budget": budget,
            "calorie_target_check": _labelled_trend_check(budget.get("trend_check")) if budget else None,
            "note": (
                "Calorie target = the platform's ONE calorie target (health.calorie_target: the week's titration record "
                "when one exists, else the charter's nutrition.calories target; the served target is clamped at the day's energy floor, #5794) — the same "
                "number scoring, the emails, the coach and the critics use. Adherence below is graded against it. "
                "energy_budget is maintenance context (TDEE), not a target."
                if calorie_target
                else "No calorie target could be resolved (charter unreadable) — calorie adherence is not graded."
            ),
        },
        "adherence": {
            "calorie_target_hit_pct": hit_pct("calorie"),
            "protein_target_hit_pct": hit_pct("protein"),
            "fiber_target_hit_pct": hit_pct("fiber"),
            # The n behind each rate — days that actually carried the rollup, not days in range.
            "days_scored": dict(measured_days),
        },
        "daily_breakdown": daily_rows,
        # #5001: THE stated loss rate — the same quantity, method and window plan_next_session's packet carries
        "shared_quantities": {"loss_rate_lb_wk": _shared_loss_rate(end_date)},
        # #3754 box 5: adherence read as "is this the same discipline as last time" is a
        # natural question this view invites and cannot answer — reuse the ADR-104 sentence
        # verbatim rather than let the omission read as silence.
        "prior_cut_comparability": deficit_disclosures.INTAKE_NOT_COMPARABLE_TO_PRIOR_CUT,
    }


def tool_get_nutrition(args):
    """
    Unified nutrition intelligence dispatcher. Routes to the appropriate
    underlying function based on the 'view' parameter.
    """
    VALID_VIEWS = {
        "summary": _get_nutrition_summary,
        "macros": _get_macro_targets,
        "meal_timing": _get_meal_timing,
        "micronutrients": _get_micronutrient_report,
    }
    view = (args.get("view") or "summary").lower().strip()
    if view not in VALID_VIEWS:
        return {
            "error": f"Unknown view '{view}'.",
            "valid_views": list(VALID_VIEWS.keys()),
            "hint": "Default is 'summary'. Use 'macros' for calorie/protein adherence, 'meal_timing' for eating window analysis, 'micronutrients' for RDA scoring.",
        }
    return annotate_empty_with_coverage(VALID_VIEWS[view](args), "macrofactor")  # #6681: an empty view names the coverage


# ── BS-12: Deficit Sustainability Tracker ────────────────────────────────────


def tool_get_deficit_sustainability(args):
    """
    BS-12: Multi-signal early warning for unsustainable caloric deficit.
    Monitors 5 channels simultaneously over a rolling window:
      1. HRV trend (Whoop) — declining HRV under deficit = ANS stress
      2. Sleep quality (Whoop) — efficiency + deep sleep % degradation
      3. Recovery trend (Whoop) — sustained low recovery under deficit
      4. Habit completion (Habitify daily `completion_pct`) — behavioural unravelling
      5. Training output (Strava + Hevy) — volume/intensity dropping
    When 3+ of 5 degrade concurrently during an active deficit → flag.
    Attia / Huberman: aggressive deficits destroy adherence and muscle.
    """
    end_date = args.get("end_date", _nutrition_through_date())
    days = int(args.get("days", 14))
    start_date = args.get("start_date") or (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=days - 1)).strftime("%Y-%m-%d")

    # ── 1. Caloric deficit detection ──
    mf_items = query_source_cross_phase("macrofactor", start_date, end_date)
    mf_items = nutrition_logging.complete_logs(mf_items) if _nc.on(_nc.PARTIAL_EXPORT_EXCLUDED) else mf_items  # #6195 F3 (#5954)
    if len(mf_items) < 7:
        return {"error": f"Need ≥7 days of MacroFactor data. Found {len(mf_items)}."}

    cals = [float(i.get("total_calories_kcal", 0) or 0) for i in mf_items if i.get("total_calories_kcal")]
    if not cals:
        # ADR-104: seven rows that carry no calorie rollup clear the `len(mf_items) < 7`
        # floor and then averaged to a factual ZERO intake, making `tdee - 0` a 100%
        # "aggressive" deficit fabricated entirely out of missing data — with every
        # severity verdict downstream computed against it. Absent intake is an error,
        # exactly as the <7-day case already is.
        return {"error": f"Need ≥7 days with a calorie rollup. Found {len(mf_items)} MacroFactor days, none carrying total_calories_kcal."}
    avg_cal = sum(cals) / len(cals)

    # Estimate TDEE from profile or Withings
    profile = get_profile()
    tdee_estimate = profile.get("tdee_estimate")
    if not tdee_estimate:
        # ADR-152: TDEE means MAINTENANCE. This tracker's whole signal is `tdee - intake`,
        # so no deficit may be folded into the TDEE itself — `budget["tdee"]`, not
        # `budget["target"]`. One definition, shared with the macros and energy views.
        _b = _energy_budget(end_date, intake_avg=avg_cal)
        tdee_estimate = _b["tdee"] if _b else _DEFAULT_CALORIE_TARGET
        _tdee_method = tdee_core.METHOD if _b else "flat_default_no_weight_or_height"
        _tdee_check = _b.get("trend_check") if _b else None
    else:
        _tdee_method, _tdee_check = "macrofactor_profile_tdee_estimate", None

    deficit_kcal = round(tdee_estimate - avg_cal)
    deficit_pct = round(deficit_kcal / tdee_estimate * 100, 1) if tdee_estimate else 0
    # #3754 box 2: every cutoff from here down is population-derived and lives in
    # deficit_disclosures so the value graded and the value disclosed in `thresholds`
    # below can never drift apart. Verdict logic is unchanged — only named.
    in_deficit = deficit_kcal > deficit_disclosures.IN_DEFICIT_FLOOR_KCAL["value"]
    # #3931 box 4: this tracker publishes a deficit, so it carries the method behind the
    # TDEE it subtracted from, plus the impossibility verdict. `deficit_published` is
    # False when the check refused — the channels below still report (they are measured
    # independently), but the deficit number must not be read as a fact.
    _deficit_published = bool(_tdee_check is None or _tdee_check.get("publish", True))

    # ── 2. Pull multi-source data ──
    sources = parallel_query_sources_cross_phase(["whoop", "habitify", "strava", "hevy"], start_date, end_date)
    whoop_items = sorted(sources.get("whoop", []), key=lambda x: x.get("date", ""))
    habit_items = sorted(sources.get("habitify", []), key=lambda x: x.get("date", ""))
    strava_items = sorted(sources.get("strava", []), key=lambda x: x.get("date", ""))

    def safe_avg(vals):
        v = [x for x in vals if x is not None]
        return round(sum(v) / len(v), 2) if v else None

    _stable_band_pct = deficit_disclosures.TREND_WINDOW_METHOD["stable_band_pct"]

    def trend_direction(vals):
        """Simple: compare last-third avg to first-third avg."""
        v = [x for x in vals if x is not None]
        if len(v) < 6:
            return "insufficient_data", 0
        third = len(v) // 3
        first_avg = sum(v[:third]) / third
        last_avg = sum(v[-third:]) / third
        if first_avg == 0:
            return "stable", 0
        delta_pct = round((last_avg - first_avg) / abs(first_avg) * 100, 1)
        if delta_pct < -_stable_band_pct:
            return "declining", delta_pct
        elif delta_pct > _stable_band_pct:
            return "improving", delta_pct
        return "stable", delta_pct

    # ── Channel 1: HRV trend ──
    _hrv_cutoff = deficit_disclosures.CHANNEL_CUTOFFS["hrv"]["decline_pct"]
    hrv_vals = [float(w.get("hrv", 0)) for w in whoop_items if w.get("hrv")]
    hrv_dir, hrv_delta = trend_direction(hrv_vals)
    hrv_avg = safe_avg(hrv_vals)
    hrv_degraded = hrv_dir == "declining" and abs(hrv_delta) > _hrv_cutoff

    # ── Channel 2: Sleep quality ──
    eff_vals = [
        float(w.get("sleep_efficiency_pct") or w.get("sleep_efficiency_percentage", 0))
        for w in whoop_items
        if w.get("sleep_efficiency_pct") or w.get("sleep_efficiency_percentage")
    ]
    deep_vals = [
        float(w.get("slow_wave_sleep_hours", 0)) / max(float(w.get("sleep_duration_hours", 1)), 1) * 100
        for w in whoop_items
        if w.get("slow_wave_sleep_hours") and w.get("sleep_duration_hours")
    ]
    _eff_cutoff = deficit_disclosures.CHANNEL_CUTOFFS["sleep_efficiency"]["decline_pct"]
    _deep_cutoff = deficit_disclosures.CHANNEL_CUTOFFS["sleep_deep_pct"]["decline_pct"]
    eff_dir, eff_delta = trend_direction(eff_vals)
    deep_dir, deep_delta = trend_direction(deep_vals)
    sleep_degraded = (eff_dir == "declining" and abs(eff_delta) > _eff_cutoff) or (
        deep_dir == "declining" and abs(deep_delta) > _deep_cutoff
    )

    # ── Channel 3: Recovery trend ──
    _recovery_cutoff = deficit_disclosures.CHANNEL_CUTOFFS["recovery"]["decline_pct"]
    rec_vals = [float(w.get("recovery_score", 0)) for w in whoop_items if w.get("recovery_score")]
    rec_dir, rec_delta = trend_direction(rec_vals)
    rec_avg = safe_avg(rec_vals)
    recovery_degraded = rec_dir == "declining" and abs(rec_delta) > _recovery_cutoff

    # ── Channel 4: Habit completion ──
    # Reader/writer agreement: `ingestion/habitify_lambda.py` writes `completion_pct`
    # (pending-aware) and `completion_pct_strict`, plus `by_group[*].pct` over the nine
    # P40 groups — there is no "Tier 0" partition and NOTHING in the repo has ever
    # written `tier_0_completion_rate` or `t0_rate`. This channel therefore never carried
    # a value: the list was always [], the direction always "insufficient_data" and
    # `habits_degraded` always False, so behavioural unravelling — the earliest and most
    # actionable sign a cut is failing — was structurally invisible to the tool built to
    # catch it.
    t0_rates = []
    for h in habit_items:
        t0 = h.get("completion_pct")
        if t0 is None:
            t0 = h.get("completion_pct_strict")
        if t0 is not None:
            t0_rates.append(float(t0))
    _habit_cutoff = deficit_disclosures.CHANNEL_CUTOFFS["habit_completion"]["decline_pct"]
    t0_dir, t0_delta = trend_direction(t0_rates)
    t0_avg = safe_avg(t0_rates)
    habits_degraded = t0_dir == "declining" and abs(t0_delta) > _habit_cutoff

    # ── Channel 5: Training output ──
    # #3754 (2026-10-04 sweep): this channel read the Strava day row's `total_kilojoules`,
    # which is > 0 on 0 of 1,242 stored day rows all-time (only power-equipped activities
    # report kilojoules), so its series was always all-zero and it could never read
    # "degraded". The input is now the SAME per-day training load the ACWR/TSB surfaces
    # use (`training.training_load`, #4075) over Strava + Hevy — see
    # health/training_output_channel.py for the series contract.
    _training_cutoff = deficit_disclosures.CHANNEL_CUTOFFS["training_output"]["decline_pct"]
    _training = training_output_channel.series(strava_items, sources.get("hevy", []))
    training_vals = _training["values"]
    train_dir, train_delta = trend_direction(training_vals)
    train_avg = safe_avg(training_vals)
    training_degraded = train_dir == "declining" and abs(train_delta) > _training_cutoff

    # ── Composite assessment ──
    # #3754 box 2: every channel carries the cutoff it was graded against plus its
    # provenance, ON OUTPUT — not just in a separate `thresholds` block a caller might
    # not read.
    channels = [
        {
            "name": "HRV",
            "status": "degraded" if hrv_degraded else "stable",
            "direction": hrv_dir,
            "delta_pct": hrv_delta,
            "avg": hrv_avg,
            "cutoff_pct": _hrv_cutoff,
            "provenance": deficit_disclosures.CHANNEL_CUTOFFS["hrv"]["provenance"],
        },
        {
            "name": "Sleep Quality",
            "status": "degraded" if sleep_degraded else "stable",
            "direction": eff_dir,
            "delta_pct": eff_delta,
            "cutoff_pct": {"efficiency": _eff_cutoff, "deep_sleep_share": _deep_cutoff},
            "provenance": deficit_disclosures.CHANNEL_CUTOFFS["sleep_efficiency"]["provenance"],
        },
        {
            "name": "Recovery",
            "status": "degraded" if recovery_degraded else "stable",
            "direction": rec_dir,
            "delta_pct": rec_delta,
            "avg": rec_avg,
            "cutoff_pct": _recovery_cutoff,
            "provenance": deficit_disclosures.CHANNEL_CUTOFFS["recovery"]["provenance"],
        },
        {
            "name": "Habit Completion",
            "status": "degraded" if habits_degraded else "stable",
            "direction": t0_dir,
            "delta_pct": t0_delta,
            "avg": t0_avg,
            "cutoff_pct": _habit_cutoff,
            "provenance": deficit_disclosures.CHANNEL_CUTOFFS["habit_completion"]["provenance"],
        },
        {
            "name": "Training Output",
            "status": "degraded" if training_degraded else "stable",
            "direction": train_dir,
            "delta_pct": train_delta,
            "avg": train_avg,
            "cutoff_pct": _training_cutoff,
            "provenance": deficit_disclosures.CHANNEL_CUTOFFS["training_output"]["provenance"],
            # #3754: what this channel measured, so a reader can tell a measured rest
            # window from the all-zero input the channel used to carry.
            "input": _training["input"],
        },
    ]
    degraded_count = sum(1 for c in channels if c["status"] == "degraded")

    _bands = deficit_disclosures.CONCURRENT_DEGRADATION_BANDS
    if not in_deficit:
        severity = "NOT_IN_DEFICIT"
        recommendation = "No active deficit detected. Monitor normally."
    elif degraded_count >= _bands["critical"]["min_channels"]:
        severity = "CRITICAL"
        recommendation = f"4+ channels degrading under {deficit_kcal} kcal/day deficit. Increase intake by 300-400 kcal for 5-7 days. Prioritise sleep and reduce training intensity."
    elif degraded_count >= _bands["warning"]["min_channels"]:
        severity = "WARNING"
        recommendation = f"3 channels degrading under {deficit_kcal} kcal/day deficit. Consider adding 200 kcal/day for 3-5 days and scheduling a deload."
    elif degraded_count >= _bands["watch"]["min_channels"]:
        severity = "WATCH"
        recommendation = "2 channels showing stress. Monitor closely — this may resolve or escalate."
    else:
        severity = "SUSTAINABLE"
        recommendation = "Deficit appears sustainable. All systems holding."

    deficit_label = _deficit_label(deficit_pct)

    out = {
        # ADR-105/#1917: `days` is the REQUESTED window; every intake figure below is
        # computed over however many days actually carried a calorie rollup. Publishing
        # only the request let seven logged days inside a fourteen-day ask read as "days: 14".
        "period": {"start_date": start_date, "end_date": end_date, "days": days, "days_with_data": len(cals)},
        # #4032: every partition this tool reads is raw_timeseries, so the window above —
        # not the cycle it lands in — is what bounds it. Stated here because the five
        # channels and the deficit are all computed off these rows.
        "phase_scope": phase_scope_block(
            {
                f"macrofactor[{start_date}..{end_date}]": mf_items,
                **{f"{src}[{start_date}..{end_date}]": rows for src, rows in sorted(sources.items())},
            }
        ),
        "deficit": {
            "in_deficit": in_deficit,
            "avg_intake_kcal": round(avg_cal),
            "estimated_tdee": tdee_estimate,
            "deficit_kcal": deficit_kcal,
            "deficit_pct": deficit_pct,
            "deficit_label": deficit_label,
            # #3931 box 4: the method behind `estimated_tdee`, and the impossibility
            # verdict against the measured weight trend. `basis` begins with "refused: "
            # whenever this deficit must not be read as a published number.
            "tdee_method": _tdee_method,
            "basis": (_tdee_check or {}).get("basis", _tdee_method),
            "deficit_published": _deficit_published,
            "trend_check": _tdee_check,
        },
        "channels": channels,
        "degraded_count": degraded_count,
        "severity": severity,
        "recommendation": recommendation,
        "methodology": (
            "Monitors 5 channels: HRV trend, sleep quality, recovery, habit completion, training output. "
            "Compares first-third vs last-third of the window. 3+ concurrent degradations = deficit unsustainable. "
            "Based on Attia, Huberman: aggressive deficits erode adherence, sleep, and lean mass."
        ),
        # #3754 box 2: the values graded above, named, with provenance — one block so a
        # caller never has to reverse-engineer a cutoff from the verdict logic.
        "thresholds": deficit_disclosures.thresholds_block(),
        # #3754 box 2: SUSTAINABLE is a statement about five behavioural/physiological
        # channels, never about the deficit's nutritional soundness (no intake floor,
        # protein channel, electrolyte or DXA input feeds this tool at all).
        "honesty": deficit_disclosures.DEFICIT_SUSTAINABILITY_HONESTY,
        # #3754 box 5: reused verbatim — see lambdas/health/deficit_disclosures.py.
        "prior_cut_comparability": deficit_disclosures.INTAKE_NOT_COMPARABLE_TO_PRIOR_CUT,
        # #3754 boxes 3+4: the three nutrition critics (deficit advocate / muscle defense /
        # adherence) over the owner's redlines, and the refeed / diet-break decisions they
        # surface for HIM to log — this tool never writes one. Resolved by the MCP layer
        # (`mcp/nutrition_critics_inputs.py`) from the same window plus the trailing-14-day
        # Withings trend; a reader that fails is named in `critics.unknown`, never a crash.
        **_nutrition_critics_block(end_date, severity, degraded_count, tdee_estimate if _deficit_published else None, args),
    }
    return _holding_wording(out, severity, _deficit_published)


def _deficit_label(deficit_pct):
    """The deficit-intensity label from deficit_disclosures' bands (moved out of the tool for the #4880 ceiling, unchanged)."""
    bands = deficit_disclosures.DEFICIT_LABEL_BANDS
    if deficit_pct > bands["aggressive_above_pct"]:
        return "aggressive"
    if deficit_pct > bands["moderate_above_pct"]:
        return "moderate"
    return "mild" if deficit_pct > bands["mild_above_pct"] else "maintenance"


def _holding_wording(out, severity, deficit_published):
    """#6195 F15 (MCP_SUSTAINABILITY_WORDING, default OFF): the severity token stays (the critics and the deload word read
    it); with the switch on, the all-holding recommendation stops reading as a clearance and names a refused deficit and
    a critic veto when the same response carries them."""
    if severity == "SUSTAINABLE" and _nc.on(_nc.MCP_SUSTAINABILITY_WORDING):
        out["recommendation"] = _nc.mcp_holding_recommendation(deficit_published, bool((out.get("critics") or {}).get("veto")))
    return out


def _nutrition_critics_block(end_date, severity, degraded_count, maintenance_kcal, args=None):
    """`{"critics": ..., "decisions_offered": [...]}` for the deficit view (#3754 boxes 3+4). The critics'
    narrative layer (#5114) runs on the owner's own call; an internal reader of this tool passes
    `critics_model: False` and gets the deterministic block alone."""
    from mcp import nutrition_critics_inputs

    model = args is not None and args.get("critics_model", True) is not False

    block = nutrition_critics_inputs.block(
        end_date, model=model, deficit_severity=severity, degraded_count=degraded_count, estimated_maintenance_kcal=maintenance_kcal
    )
    return {"critics": block, "decisions_offered": block.get("decisions_offered", [])}


# ── IC-29: Metabolic Adaptation Intelligence ─────────────────────────────────


def _get_metabolic_adaptation(args):
    """
    IC-29: TDEE divergence tracker — detects metabolic adaptation during prolonged deficit.
    Compares expected weight loss (from caloric deficit) against actual weight loss.
    When actual loss < 60% of expected → adaptation flag.
    Lyle McDonald / Layne Norton: metabolic adaptation = TDEE suppression beyond
    what weight loss alone predicts. Key signal for diet breaks and reverse diets.
    """
    end_date = args.get("end_date", _nutrition_through_date())
    weeks = int(args.get("weeks", 8))
    start_date = args.get("start_date") or (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(weeks=weeks)).strftime("%Y-%m-%d")

    # Pull nutrition + weight data
    data = parallel_query_sources_cross_phase(["macrofactor", "withings"], start_date, end_date)
    mf_items = sorted(data.get("macrofactor", []), key=lambda x: x.get("date", ""))
    wt_items = sorted(data.get("withings", []), key=lambda x: x.get("date", ""))

    if len(mf_items) < 14:
        return {"error": f"Need ≥14 days of MacroFactor data. Found {len(mf_items)}."}
    if len(wt_items) < 4:
        return {"error": f"Need ≥4 Withings weigh-ins. Found {len(wt_items)}."}

    # ── Weekly aggregation ──
    def iso_week(date_str):
        return datetime.strptime(date_str, "%Y-%m-%d").strftime("%G-W%V")

    weekly_cal = defaultdict(list)
    weekly_wt = defaultdict(list)
    for item in mf_items:
        d = item.get("date", "")
        cal = item.get("total_calories_kcal")
        if d and cal:
            weekly_cal[iso_week(d)].append(float(cal))
    for item in wt_items:
        d = item.get("date", "")
        wt = item.get("weight_lbs")
        if d and wt:
            weekly_wt[iso_week(d)].append(float(wt))

    weeks_sorted = sorted(set(weekly_cal.keys()) & set(weekly_wt.keys()))
    if len(weeks_sorted) < 3:
        return {"error": "Need ≥3 weeks with both nutrition and weight data."}

    # Estimate TDEE from profile or Mifflin
    profile = get_profile()
    base_tdee = profile.get("tdee_estimate")
    if not base_tdee:
        first_wt = sum(weekly_wt[weeks_sorted[0]]) / len(weekly_wt[weeks_sorted[0]])
        # ADR-152: the baseline is MAINTENANCE at the starting weight — one definition,
        # fed the first week's weight rather than today's.
        _b = _energy_budget(end_date, weight_lbs=first_wt)
        base_tdee = _b["tdee"] if _b else _DEFAULT_CALORIE_TARGET

    weekly_data = []
    for wk in weeks_sorted:
        avg_cal = sum(weekly_cal[wk]) / len(weekly_cal[wk])
        avg_wt = sum(weekly_wt[wk]) / len(weekly_wt[wk])
        weekly_data.append(
            {
                "week": wk,
                "avg_cal": round(avg_cal),
                "avg_weight": round(avg_wt, 1),
                "cal_days": len(weekly_cal[wk]),
                "wt_days": len(weekly_wt[wk]),
            }
        )

    # ── Expected vs actual weight loss ──
    # 1 lb fat ≈ 3500 kcal deficit
    # ADR-104/105: charge each week only the days it actually LOGGED. Multiplying by a
    # flat 7 billed every week a full seven days of deficit regardless — `cal_days` was
    # computed two blocks above and sat unused in the very dict being iterated. At two
    # logged days a week that inflates expected loss 3.5x (8.0 lb against a real 2.3),
    # collapsing the adaptation ratio from an honest 0.91 ("NONE") to 0.26 -> SEVERE:
    # "plateau territory... check thyroid markers at next blood draw." Partial logging
    # alone manufactured a metabolic-suppression diagnosis and a medical follow-up.
    total_deficit_kcal = 0
    for wd in weekly_data:
        weekly_deficit = (base_tdee - wd["avg_cal"]) * min(wd["cal_days"], 7)
        total_deficit_kcal += max(weekly_deficit, 0)  # only count deficit weeks

    expected_loss_lbs = round(total_deficit_kcal / 3500, 1)
    actual_loss_lbs = round(weekly_data[0]["avg_weight"] - weekly_data[-1]["avg_weight"], 1)

    # Adaptation ratio: actual / expected
    if expected_loss_lbs > 0.5:
        adaptation_ratio = round(actual_loss_lbs / expected_loss_lbs, 2)
    else:
        adaptation_ratio = None

    # Weekly rate analysis
    for i, wd in enumerate(weekly_data):
        if i == 0:
            wd["weekly_loss_lbs"] = None
        else:
            wd["weekly_loss_lbs"] = round(weekly_data[i - 1]["avg_weight"] - wd["avg_weight"], 2)

    # ADR-105: `rate_slowdown_pct` compares an "early" window to a "recent" one, but the two
    # fixed slices OVERLAP below nine weeks — and at the three-week minimum this tool accepts
    # they are the IDENTICAL two weeks, publishing a 0.0% slowdown as a measured comparison of
    # a period against itself. Derive the index sets and only compare when they are disjoint.
    n_weeks = len(weekly_data)
    early_idx = set(range(1, min(5, n_weeks)))
    recent_idx = set(range(max(0, n_weeks - 4), n_weeks))
    windows_disjoint = bool(early_idx) and bool(recent_idx) and not (early_idx & recent_idx)

    recent_rates = [weekly_data[i]["weekly_loss_lbs"] for i in sorted(recent_idx) if weekly_data[i].get("weekly_loss_lbs") is not None]
    early_rates = [weekly_data[i]["weekly_loss_lbs"] for i in sorted(early_idx) if weekly_data[i].get("weekly_loss_lbs") is not None]
    recent_avg = round(sum(recent_rates) / len(recent_rates), 2) if recent_rates else None
    early_avg = round(sum(early_rates) / len(early_rates), 2) if early_rates else None

    rate_slowdown = None
    if windows_disjoint and recent_avg is not None and early_avg is not None and early_avg > 0.3:
        rate_slowdown = round((1 - recent_avg / early_avg) * 100, 1)

    # ── Severity classification ──
    if adaptation_ratio is None:
        severity = "INSUFFICIENT_DATA"
        recommendation = "Not enough deficit data to assess metabolic adaptation."
    elif actual_loss_lbs < 0:
        # A GAIN has a negative ratio, which fell through every band to SEVERE and was then
        # interpolated into "Losing only -63% of expected" — nonsense, and it is the sentence
        # a reader quotes. The severity is right; the gain needs its own sentence.
        severity = "SEVERE"
        recommendation = (
            f"Weight is UP {abs(actual_loss_lbs)} lb over this window against an expected "
            f"{expected_loss_lbs} lb LOSS from the logged deficit. Before reading this as metabolic "
            "adaptation, check the inputs: intake under-logging, water/glycogen shifts and a "
            f"stale TDEE estimate ({base_tdee} kcal) all produce this shape. Re-weigh under "
            "consistent conditions for 7-10 days, then reassess."
        )
    elif adaptation_ratio >= 0.85:
        severity = "NONE"
        recommendation = "Weight loss tracking close to expected. No adaptation detected."
    elif adaptation_ratio >= 0.60:
        severity = "MILD"
        recommendation = (
            f"Losing {round(adaptation_ratio*100)}% of expected. Mild adaptation is normal "
            "during sustained deficit. Consider a 1-week maintenance-calorie diet break "
            "every 6-8 weeks (Trexler et al.)."
        )
    elif adaptation_ratio >= 0.35:
        severity = "MODERATE"
        recommendation = (
            f"Losing only {round(adaptation_ratio*100)}% of expected. TDEE has likely "
            "suppressed significantly. Recommend a 10-14 day diet break at estimated maintenance "
            f"({base_tdee} kcal) to restore metabolic rate before resuming deficit."
        )
    else:
        severity = "SEVERE"
        recommendation = (
            f"Losing only {round(adaptation_ratio*100)}% of expected — plateau territory. "
            "Strong recommendation: 2-3 week reverse diet (increase 100 kcal/week), "
            "then reassess TDEE before resuming any deficit. Check thyroid markers (TSH, T3, T4) "
            "at next blood draw."
        )

    return {
        "period": {"start_date": start_date, "end_date": end_date, "weeks_analysed": len(weeks_sorted)},
        "metabolic_adaptation": {
            "expected_loss_lbs": expected_loss_lbs,
            "actual_loss_lbs": actual_loss_lbs,
            "adaptation_ratio": adaptation_ratio,
            "severity": severity,
            "estimated_base_tdee": base_tdee,
        },
        "rate_analysis": {
            "early_avg_lbs_per_week": early_avg,
            "recent_avg_lbs_per_week": recent_avg,
            "rate_slowdown_pct": rate_slowdown,
            "rate_windows_disjoint": windows_disjoint,
        },
        "weekly_data": weekly_data,
        "recommendation": recommendation,
        "methodology": (
            "Compares cumulative caloric deficit (intake vs estimated TDEE) to actual weight change. "
            "Adaptation ratio = actual_loss / expected_loss. <0.60 = moderate adaptation, <0.35 = severe. "
            "Based on Trexler, McDonald, Norton metabolic adaptation frameworks. "
            "Note: weight fluctuations, water retention, and measurement error add noise — "
            "minimum 3-week window recommended for reliable signal."
        ),
    }
