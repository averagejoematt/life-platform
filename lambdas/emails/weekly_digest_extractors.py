"""weekly_digest_extractors.py — the Sunday Weekly Report's pure extractors.

Lifted verbatim out of `weekly_digest_lambda.py` (#1654's shape, done here because
#2221's honest-numbers fixes pushed that module past its size ratchet). Every function
below is a PURE transform of records the handler already fetched into the summary dicts
the renderer and the Board prompt consume: no DynamoDB, no SES, no clock. The handler
re-exports them, so `weekly_digest_lambda.ex_whoop` and every other call site — including
the behaviour suite's `wd.ex_*` — keeps working unchanged.

Deliberately NOT moved: `weight_projection` and `fetch_stale_insights` read
`datetime.now()`, and the behaviour suite freezes time by patching the handler module's
own `datetime` name. Moving them here would have left a fixture date being differenced
against the real clock — silently, and only on the days the arithmetic happened to agree.
"""

import statistics
from collections import defaultdict
from datetime import datetime

from common.constants import PLAN_DAILY_PROTEIN_MIN_G  # #4540: the plan's floor, never the profile row
from common.digest_utils import (
    _normalize_whoop_sleep,
    avg,
    compute_banister_from_dict,  # #490: shared TSS-like Banister
    fmt,
    safe_float,
)
from common.inferred_fields import resolved_value  # #6286: self-report-first mood/energy/stress
from common.metric_truth import resolve_steps  # #4630: the ONE steps resolver
from health import nutrition_logging  # #6401: THE complete / partial / missing food-day definition
from health.calorie_target import target_kcal  # #5095: the ONE calorie target
from health.protein_floor import met_floor  # #5098: THE protein hit predicate (strict, #5003)
from training import session_count  # #5387: THE session count; its zone2_total reads THE Zone 2 computation

# ══════════════════════════════════════════════════════════════════════════════
# PURE CELL FORMATTERS — summary dict → the HTML fragment a table cell carries.
# Lifted out of weekly_digest_lambda.py (#2332) for the same reason the extractors
# were (#2221): that module sits ON its size ratchet, and the honest-numbers work
# has to land without raising a BASELINE. Like the extractors these take no table,
# no clock and no SES client, and the handler re-exports them by name.
# ══════════════════════════════════════════════════════════════════════════════


def delta_html(cur, prev, unit="", dec=1, invert=False):
    if cur is None or prev is None:
        return ""
    diff = round(cur - prev, dec)
    if diff == 0:
        return '<span style="color:#888;font-size:11px;"> →0</span>'
    better = (diff < 0) if invert else (diff > 0)
    color = "#27ae60" if better else "#e74c3c"
    arrow = "↑" if diff > 0 else "↓"
    return f'<span style="color:{color};font-size:11px;"> {arrow}{abs(diff)}{unit}</span>'


def hit_bar(pct, color="#27ae60"):
    if pct is None:
        return "—"
    w = max(0, min(100, pct))
    return (
        f'<span style="font-weight:600;">{pct}%</span> '
        f'<span style="display:inline-block;width:80px;height:8px;background:#eee;'
        f'border-radius:4px;vertical-align:middle;">'
        f'<span style="display:inline-block;width:{w}%;height:8px;background:{color};'
        f'border-radius:4px;"></span></span>'
    )


def todoist_avg_per_day_cell(td):
    """#2332 / ADR-104 — the Productivity "Avg Per Day" cell, stated with its own n.

    `ex_todoist` averages only over the days that actually carried a `completed_count`
    (absence is not a measured zero), so `days` is the denominator that produced
    `avg_per_day` — NOT the number of records loaded for the week. Rendering the figure
    bare let a 2-reporting-day average read as a 7-day one. The n printed here is that
    same denominator, so the stated n and the arithmetic can never disagree.

    Zero reporting days means the source never gave us a count: say so, rather than
    letting `fmt(None)`'s dash sit where a number belongs with no explanation.
    """
    n = int(td.get("days") or 0)
    if n == 0:
        return '<span style="color:#888;">no reporting days</span>'
    unit = "day" if n == 1 else "days"
    return f'{fmt(td.get("avg_per_day"))} <span style="color:#888;font-size:11px;">(n={n} reporting {unit})</span>'


# ══════════════════════════════════════════════════════════════════════════════
# EXTRACTORS — return summarized dicts from raw records
# ══════════════════════════════════════════════════════════════════════════════


def ex_day_grades(grades_dict):
    """Extract day grade summary from {date: record} dict."""
    if not grades_dict:
        return None
    days = []
    for date_str in sorted(grades_dict.keys()):
        rec = grades_dict[date_str]
        score = safe_float(rec, "total_score")
        grade = rec.get("letter_grade", "—")
        if score is not None:
            days.append({"date": date_str, "score": score, "grade": grade})
    if not days:
        return None
    scores = [d["score"] for d in days]
    grade_counts = defaultdict(int)
    for d in days:
        g = d["grade"]
        if g.startswith("A"):
            grade_counts["A"] += 1
        elif g.startswith("B"):
            grade_counts["B"] += 1
        elif g.startswith("C"):
            grade_counts["C"] += 1
        elif g == "D":
            grade_counts["D"] += 1
        elif g == "F":
            grade_counts["F"] += 1
    return {
        "days": days,
        "avg_score": avg(scores),
        "min_score": min(scores),
        "max_score": max(scores),
        "grade_counts": dict(grade_counts),
        "days_graded": len(days),
    }


def ex_whoop(recs_dict):
    recs = list(recs_dict.values()) if recs_dict else []
    if not recs:
        return None
    hrvs = [float(r["hrv"]) for r in recs if "hrv" in r]
    recoveries = [float(r["recovery_score"]) for r in recs if "recovery_score" in r]
    rhrs = [float(r["resting_heart_rate"]) for r in recs if "resting_heart_rate" in r]
    strains = [float(r["strain"]) for r in recs if "strain" in r]
    # ADR-105 (#2221): every average here has its OWN n — the strap can log recovery
    # on six days and HRV on two. This dict is serialised verbatim into the Board
    # prompt (call_haiku's data_json), so a lone `days` next to four averages told the
    # advisors one sample size for four different statistics. `days` keeps its honest
    # meaning (days with a Whoop record) and each average now carries its own n.
    return {
        "hrv_avg": avg(hrvs),
        "hrv_min": min(hrvs, default=None),
        "hrv_max": max(hrvs, default=None),
        "hrv_n": len(hrvs),
        "recovery_avg": avg(recoveries),
        "recovery_min": min(recoveries, default=None),
        "recovery_n": len(recoveries),
        "rhr_avg": avg(rhrs),
        "rhr_n": len(rhrs),
        "strain_avg": avg(strains),
        "strain_n": len(strains),
        "days": len(recs),
    }


# _normalize_whoop_sleep imported from digest_utils


def ex_whoop_sleep(recs_dict):
    """Extract sleep metrics from Whoop records (SOT for sleep duration/staging v2.55.0)."""
    recs = [_normalize_whoop_sleep(r) for r in (recs_dict.values() if recs_dict else [])]
    if not recs:
        return None
    scores = [float(r["sleep_score"]) for r in recs if "sleep_score" in r]
    durs = []
    for r in recs:
        d = safe_float(r, "sleep_duration_hours")
        if d is not None:
            durs.append(d)
    effs = [safe_float(r, "sleep_efficiency_pct") for r in recs]
    effs = [e for e in effs if e is not None]
    deep_pcts = [float(r["deep_pct"]) for r in recs if "deep_pct" in r]
    rem_pcts = [float(r["rem_pct"]) for r in recs if "rem_pct" in r]
    return {
        "score_avg": avg(scores),
        "score_min": min(scores, default=None),
        "duration_avg_hrs": avg(durs),
        "efficiency_avg": avg(effs),
        "deep_pct": avg(deep_pcts),
        "rem_pct": avg(rem_pcts),
        "nights": len(recs),
    }


def ex_withings(recs_dict):
    recs = list(recs_dict.values()) if recs_dict else []
    if not recs:
        return None
    weights = [float(r["weight_lbs"]) for r in recs if "weight_lbs" in r]
    bodyfats = [float(r["body_fat_pct"]) for r in recs if "body_fat_pct" in r]
    sr = sorted(recs, key=lambda r: r.get("sk", ""), reverse=True)
    return {
        "weight_latest": float(sr[0]["weight_lbs"]) if sr and "weight_lbs" in sr[0] else None,
        "weight_avg": avg(weights),
        "weight_min": min(weights, default=None),
        "weight_max": max(weights, default=None),
        "body_fat_avg": avg(bodyfats),
        "measurements": len(recs),
    }


#: The Zone 2 band the digests now print: each device's own zones (#4627), never an average-HR band.
ZONE2_BAND = "devices' own zones"


def ex_strava(recs_dict, profile, hevy=None):
    """The week's training block. #5387: `activity_count` and `total_minutes` are THE session count
    (`training.session_count`) over the Strava rows and the week's Hevy sessions — one gym visit is one
    session, its minutes once, never Hevy's whole-session push plus the ride inside it. `zone2_minutes`
    is THE Zone 2 computation (#4627: devices' own zones, minutes in zone) — the average-HR method this
    replaced counted a whole activity as Zone 2. `profile` is kept for the call shape."""
    recs = list(recs_dict.values()) if recs_dict else []
    if not recs:
        return None
    visits = session_count.visits(strava=recs, hevy=hevy)
    counted = session_count.totals(visits)
    acts = []
    day_kj: dict = defaultdict(float)
    for v in visits:
        for p in v["parts"]:
            whole = p["seconds"] if len(p["activities"]) == 1 else None  # session-count: one activity is its part's minutes
            for a in p["activities"]:
                hr = float(a.get("average_heartrate") or 0)
                kj = float(a.get("kilojoules") or 0)
                day_kj[p["date"]] += kj
                acts.append(
                    {
                        "date": p["date"] or "",
                        "name": a.get("enriched_name") or a.get("name", ""),
                        "sport": a.get("sport_type", ""),
                        "miles": round(float(a.get("distance_miles") or 0), 1),
                        "elev": round(float(a.get("total_elevation_gain_feet") or 0)),
                        "hr": round(hr) if hr else None,
                        "mins": round((whole if whole is not None else float(a.get("moving_time_seconds") or 0)) / 60),
                        "kj": kj,
                    }
                )
    daily_loads = [kj for kj in day_kj.values() if kj > 0]
    total_mins = round(counted["minutes"])
    zone2_mins = session_count.zone2_total(recs, hevy=hevy)
    mono = (
        round(statistics.mean(daily_loads) / statistics.stdev(daily_loads), 2)
        if len(daily_loads) >= 3 and statistics.stdev(daily_loads) > 0
        else None
    )
    return {
        "total_miles": round(sum(a["miles"] for a in acts), 1),
        "total_elevation_feet": round(sum(a["elev"] for a in acts)),
        "total_minutes": total_mins,
        "activity_count": counted["sessions"],
        "zone2_minutes": round(zone2_mins),
        "zone2_pct": round(zone2_mins / total_mins * 100) if total_mins else 0,
        "zone2_target": 150,
        "zone2_band": ZONE2_BAND,
        "training_monotony": mono,
        "activities": acts,
    }


def ex_macrofactor(recs_dict, profile, window_days=7):
    """One week's food block. #6401: every average and hit rate is over COMPLETE days only
    (`nutrition_logging.day_state`) — a partly imported or summary-only row is not a day's intake — and is withheld
    (None, `averages_withheld`) under `nutrition_logging.MIN_COMPLETE_DAYS_OF_7` complete days. `days_logged` stays
    the stored-row count; `complete_days` is what the figures cover.

    `window_days` (#6395): the first-Sunday month block reads 30 days through this same extractor; its minimum is then
    `nutrition_logging.min_complete_days(30)`, a majority of the window. 7 (the default) is the weekly block, unchanged."""
    all_recs = list(recs_dict.values()) if recs_dict else []
    if not all_recs:
        return None
    window = nutrition_logging.window_record(all_recs, window_days=window_days)
    withheld = not window["enough"]
    recs = [] if withheld else nutrition_logging.complete_logs(all_recs)
    cal_target = target_kcal()
    prot_target = PLAN_DAILY_PROTEIN_MIN_G
    cals = [float(r["total_calories_kcal"]) for r in recs if "total_calories_kcal" in r]
    prots = [float(r["total_protein_g"]) for r in recs if "total_protein_g" in r]
    fats = [float(r["total_fat_g"]) for r in recs if "total_fat_g" in r]
    carbs = [float(r["total_carbs_g"]) for r in recs if "total_carbs_g" in r]
    fibers = [float(r["total_fiber_g"]) for r in recs if "total_fiber_g" in r]
    return {
        "calories_avg": avg(cals),
        "protein_avg_g": avg(prots),
        "fat_avg_g": avg(fats),
        "carbs_avg_g": avg(carbs),
        "fiber_avg_g": avg(fibers),
        "days_logged": len(all_recs),
        "complete_days": window["complete_days"],
        "partial_days": window["partial_days"],
        "partial_inferred_days": window["partial_inferred_days"],  # inferred from export timing, not flagged by the writer
        "unknown_days": window["unknown_days"],  # #6401: no import stamp — completeness unknown, not counted
        "averages_withheld": withheld,
        "min_complete_days": (
            nutrition_logging.MIN_COMPLETE_DAYS_OF_7 if window_days == 7 else nutrition_logging.min_complete_days(window_days)
        ),
        "protein_hit_rate": round(sum(1 for p in prots if met_floor(p, prot_target)) / len(prots) * 100) if prots else None,
        "calorie_hit_rate": round(sum(1 for c in cals if c <= cal_target * 1.10) / len(cals) * 100) if (cals and cal_target) else None,
        # ADR-105 (#2221): each hit rate's own denominator, so the renderer can state it.
        # NOT re-based on the 7-day week: an unlogged day is absence, and dividing by the
        # week would publish it as a MISS — the ADR-104 error the sibling habitify fix in
        # this same tranche removes. State the n; do not invent the miss.
        "protein_hit_n": len(prots),
        "calorie_hit_n": len(cals),
        "protein_target": prot_target,
        "calorie_target": cal_target,
    }


def over_complete_days(m) -> str:
    """ " over N complete days" for a stated food mean (#6401: a mean of four or five days is described as such)."""
    n = (m or {}).get("complete_days")
    if n is None or (m or {}).get("averages_withheld") or (m or {}).get("calories_avg") is None:
        return ""  # no mean is stated, so there is nothing to qualify
    return f" over {n} complete day{'s' if n != 1 else ''}"


def complete_days_rows(m, row, prior=None) -> str:
    """The digest's count rows under the food figures (#6401): how many COMPLETE days they cover in this week AND in
    the week they are compared with, any uncounted day named by the state of the log, and — under the minimum — that
    the averages are withheld."""
    complete, partial = m.get("complete_days", m.get("days_logged", 0)), m.get("partial_days") or 0
    inferred = min(partial, m.get("partial_inferred_days") or 0)
    named = [f"{partial - inferred} partly imported"] if partial - inferred else []
    named += [f"{inferred} not yet confirmed complete"] if inferred else []
    unknown = m.get("unknown_days") or 0
    named += [f"{unknown} completeness unknown"] if unknown else []
    text = f"{complete} of 7" + (f" ({', '.join(named)}; not counted)" if named else "")
    if (prior or {}).get("complete_days") is not None:
        text += f"; last week {prior['complete_days']} of 7"
    out = row("Complete Days", text)
    if m.get("averages_withheld"):
        out += row("Averages", f"withheld: fewer than {m.get('min_complete_days')} complete days")
    return out


def ex_hevy_workouts(recs):
    """Strength session summary sourced from Hevy per-workout records (#485 —
    macrofactor_workouts stopped ingesting ~4 months ago; Hevy is the live,
    hourly-ingested source per ADR-060).

    `recs` is a FLAT LIST of Hevy DDB records (one item per workout, fetched via
    query_range_list — NOT the {date: record} dict query_range produces, since
    Hevy can legitimately have more than one workout on a date). Each record
    already carries its own exercises/sets, so — unlike the old macrofactor
    daily-aggregate shape this replaces — there's no nested per-day "workouts"
    list to unpack; one Hevy record IS one workout.
    """
    if not recs:
        return None
    workouts = []
    total_vol = 0.0
    total_sets = 0
    for r in recs:
        exercises = r.get("exercises") or []
        vol_lbs = 0.0
        for ex in exercises:
            for s in ex.get("sets") or []:
                weight_kg = safe_float(s, "weight_kg")
                reps = s.get("reps")
                total_sets += 1
                if weight_kg is not None and reps is not None:
                    vol_lbs += (weight_kg / 0.45359237) * float(reps)
        workouts.append(
            {
                "date": r.get("date", ""),
                "name": r.get("title") or "Workout",
                "exercises": len(exercises),
                "volume_lbs": round(vol_lbs),
            }
        )
        total_vol += vol_lbs
    if not workouts:
        return None
    return {
        "workout_count": len(workouts),
        "workouts": workouts,
        "total_volume_lbs": round(total_vol),
        "total_sets": total_sets,
        "best_workout": max(workouts, key=lambda w: w["volume_lbs"], default=None),
    }


def ex_habitify(recs_dict, profile):
    recs = list(recs_dict.values()) if recs_dict else []
    if not recs:
        return None
    mvp_list = profile.get("mvp_habits", [])
    daily_mvp_pcts = []
    daily_overall_pcts = []
    mvp_completion = defaultdict(int)  # habit_name -> days completed
    mvp_offered = defaultdict(int)  # habit_name -> days Habitify actually returned it
    mvp_days_available = 0
    mvp_perfect_days = 0
    for r in recs:
        habits_map = r.get("habits", {})
        if not habits_map:
            continue
        mvp_days_available += 1
        mvp_done = 0
        # ADR-104 (#2221): a habit Habitify did not return for a day at all (archived,
        # paused, renamed, or an ingestion gap) is ABSENCE, not a recorded miss. It used
        # to read `habits_map.get(h, 0)`, so a rename rendered "0/7 (0%)" in red and
        # dragged the MVP average down with data that was never collected.
        offered = [h for h in mvp_list if h in habits_map]
        for h in offered:
            mvp_offered[h] += 1
            done = habits_map.get(h)
            if done is not None and float(done) >= 1:
                mvp_done += 1
                mvp_completion[h] += 1
        if offered:
            daily_mvp_pcts.append(mvp_done / len(offered) * 100)
            # #2221: the EXACT count of days on which every offered MVP habit was done.
            # The renderer used min(per-habit totals), which is only a lower bound —
            # two habits each done 5 of 7 days on disjoint days rendered 5 perfect days
            # where the true answer is 0. Overstated, never understated.
            if mvp_done == len(offered):
                mvp_perfect_days += 1
        comp = safe_float(r, "completion_pct")
        if comp is not None:
            daily_overall_pcts.append(comp * 100)
    return {
        "mvp_avg_pct": avg(daily_mvp_pcts),
        "overall_avg_pct": avg(daily_overall_pcts),
        "mvp_completion": dict(mvp_completion),
        "mvp_offered": dict(mvp_offered),
        "mvp_perfect_days": mvp_perfect_days,
        "mvp_total": len(mvp_list),
        "days_tracked": mvp_days_available,
    }


def ex_apple_health(recs_dict, whoop_recs=None):
    recs = list(recs_dict.values()) if recs_dict else []
    if not recs:
        return None
    # #4630: the week's daily steps through the ONE resolver (registry METRIC_TRUTH facet) —
    # the wrist's count when Whoop has one for the day, else the phone's.
    _whoop = whoop_recs if isinstance(whoop_recs, dict) else {}
    steps = [
        v
        for v in (
            resolve_steps({"whoop": _whoop.get(d), "apple_health": recs_dict.get(d)}).value for d in sorted(set(recs_dict) | set(_whoop))
        )
        if v is not None
    ]
    water = [float(r["water_intake_ml"]) for r in recs if "water_intake_ml" in r and float(r.get("water_intake_ml", 0)) >= 118]
    glucose_avgs = [float(r["blood_glucose_avg"]) for r in recs if "blood_glucose_avg" in r]
    tir_vals = [float(r["blood_glucose_time_in_range_pct"]) for r in recs if "blood_glucose_time_in_range_pct" in r]
    gait_speeds = [float(r["walking_speed_mph"]) for r in recs if "walking_speed_mph" in r]
    return {
        "steps_avg": avg(steps),
        "steps_total": round(sum(steps)) if steps else None,
        "water_avg_ml": avg(water),
        "water_days": len(water),
        "glucose_avg": avg(glucose_avgs),
        "glucose_tir_avg": avg(tir_vals),
        "glucose_days": len(glucose_avgs),
        "gait_speed_avg": avg(gait_speeds),
        "gait_days": len(gait_speeds),
        "days": len(recs),
    }


def ex_todoist(recs_dict):
    recs = list(recs_dict.values()) if recs_dict else []
    if not recs:
        return None
    # #2245: todoist_lambda writes `completed_count` (the #480/A-7 rename documented in
    # ingestion_validator.py) — reading the pre-rename `tasks_completed` matched nothing
    # and published a permanent measured zero. The OUTPUT key stays `tasks_completed`:
    # it is the renderer's and the Board prompt's contract, not the storage field.
    # ADR-104 (#2332): a record that exists but carries no `completed_count` at all — an
    # ingestion gap, or a write that omitted the field — is ABSENCE, not a recorded zero.
    # It used to read `r.get("completed_count", 0) or 0`, so a gap contributed a 0 to both
    # the sum and the avg_per_day denominator, same shape as ex_habitify's fix above:
    # data that was never collected dragged the average down as if it had been measured.
    # `days` is the count of days that actually backed the average, not the raw record
    # count, so the renderer can say "n" alongside the figure instead of implying a full
    # week's worth of reporting.
    c = [int(r["completed_count"]) for r in recs if r.get("completed_count") is not None]
    return {"tasks_completed": sum(c), "avg_per_day": avg(c), "days": len(c)}


def ex_journal(entries_by_date):
    """Extract journal signals from {date: [entries]} dict."""
    if not entries_by_date:
        return None
    mood_scores, energy_scores, stress_scores = [], [], []
    # #6286: the model-inferred avoidance / cognitive-distortion labels are not extracted —
    # they were printed as a red "Avoidance" row and fed the AI section as established fact.
    all_themes, all_emotions = [], []
    notable_quotes = []
    templates_count = {}
    daily_mood = {}
    total_entries = 0
    for date_str, entries in entries_by_date.items():
        for entry in entries:
            total_entries += 1
            template = str(entry.get("template", ""))
            templates_count[template] = templates_count.get(template, 0) + 1
            # #6286: his own rating first; the enrichment model's score only when he gave none.
            m = resolved_value(entry, "mood")
            e = resolved_value(entry, "energy")
            s = resolved_value(entry, "stress")
            if m is not None:
                mood_scores.append(m)
                daily_mood.setdefault(date_str, []).append(m)
            if e is not None:
                energy_scores.append(e)
            if s is not None:
                stress_scores.append(s)
            for t in entry.get("enriched_themes") or []:
                all_themes.append(str(t))
            for em in entry.get("enriched_emotions") or []:
                all_emotions.append(str(em))
            q = entry.get("enriched_notable_quote")
            if q:
                notable_quotes.append({"date": date_str, "quote": str(q)})
    if total_entries == 0:
        return None
    theme_freq = defaultdict(int)
    for t in all_themes:
        theme_freq[t] += 1
    emotion_freq = defaultdict(int)
    for em in all_emotions:
        emotion_freq[em] += 1
    daily_mood_avg = {d: round(sum(v) / len(v), 1) for d, v in daily_mood.items() if v}
    best_day = max(daily_mood_avg.items(), key=lambda x: x[1], default=(None, None))
    worst_day = min(daily_mood_avg.items(), key=lambda x: x[1], default=(None, None))
    return {
        "mood_avg": avg(mood_scores),
        "energy_avg": avg(energy_scores),
        "stress_avg": avg(stress_scores),
        "entries": total_entries,
        "days_journaled": len(entries_by_date),
        "top_themes": sorted(theme_freq.items(), key=lambda x: -x[1])[:6],
        "top_emotions": sorted(emotion_freq.items(), key=lambda x: -x[1])[:6],
        "notable_quotes": notable_quotes[:3],
        "best_mood_day": {"date": best_day[0], "score": best_day[1]} if best_day[0] else None,
        "worst_mood_day": {"date": worst_day[0], "score": worst_day[1]} if worst_day[0] else None,
    }


# ══════════════════════════════════════════════════════════════════════════════
# CHARACTER SHEET EXTRACTION (v2.71.0)
# ══════════════════════════════════════════════════════════════════════════════


def ex_character_sheet(recs_dict):
    """Extract weekly character sheet summary from pre-computed records."""
    if not recs_dict:
        return None

    pillar_order = ["sleep", "movement", "nutrition", "metabolic", "mind", "relationships", "consistency"]
    tier_order = ["Foundation", "Momentum", "Discipline", "Mastery", "Elite"]
    dates = sorted(recs_dict.keys())
    latest = recs_dict[dates[-1]] if dates else {}
    earliest = recs_dict[dates[0]] if dates else {}

    levels = [recs_dict[d].get("character_level", 0) for d in dates]
    start_level = levels[0] if levels else 0
    end_level = levels[-1] if levels else 0

    all_events = []
    for d in dates:
        for ev in recs_dict[d].get("level_events", []):
            all_events.append({**ev, "date": d})

    pillar_summary = {}
    for p in pillar_order:
        start_pd = earliest.get(f"pillar_{p}") or {}
        end_pd = latest.get(f"pillar_{p}") or {}
        xp_earned = sum((recs_dict[d].get(f"pillar_{p}") or {}).get("xp_delta", 0) for d in dates)
        raw_scores = [(recs_dict[d].get(f"pillar_{p}") or {}).get("raw_score") for d in dates]
        raw_scores = [r for r in raw_scores if r is not None]
        avg_raw = round(sum(raw_scores) / len(raw_scores), 1) if raw_scores else None

        pillar_summary[p] = {
            "start_level": start_pd.get("level", 0),
            "end_level": end_pd.get("level", 0),
            "level_delta": end_pd.get("level", 0) - start_pd.get("level", 0),
            "tier": end_pd.get("tier", "Foundation"),
            "tier_emoji": end_pd.get("tier_emoji", "\U0001f528"),
            "xp_earned": xp_earned,
            "avg_raw": avg_raw,
        }

    # Closest to next tier transition
    closest_to_tier = None
    min_gap = 999
    for p in pillar_order:
        end_pd = latest.get(f"pillar_{p}") or {}
        level = end_pd.get("level", 0)
        tier = end_pd.get("tier", "Foundation")
        tier_idx = tier_order.index(tier) if tier in tier_order else 0
        if tier_idx < len(tier_order) - 1:
            next_min = [1, 21, 41, 61, 81][tier_idx + 1]
            gap = next_min - level
            if 0 < gap < min_gap:
                min_gap = gap
                closest_to_tier = {
                    "pillar": p,
                    "current_level": level,
                    "current_tier": tier,
                    "next_tier": tier_order[tier_idx + 1],
                    "levels_needed": gap,
                }

    return {
        "character_level_start": start_level,
        "character_level_end": end_level,
        "character_level_delta": end_level - start_level,
        "character_tier": latest.get("character_tier", "Foundation"),
        "character_tier_emoji": latest.get("character_tier_emoji", "\U0001f528"),
        "character_xp": latest.get("character_xp", 0),
        "pillar_summary": pillar_summary,
        "events": all_events,
        "closest_to_tier": closest_to_tier,
        "days_with_data": len(dates),
        "active_effects": latest.get("active_effects", []),
    }


# ══════════════════════════════════════════════════════════════════════════════
# TRAINING LOAD (Banister)
# ══════════════════════════════════════════════════════════════════════════════


def compute_banister(strava_60d):
    # #490: one Banister implementation — digest_utils scores activities on the shared
    # TSS-like scale (walks count), so the digest's form bands mean the same thing as
    # computed_metrics.
    return compute_banister_from_dict(strava_60d)


# ══════════════════════════════════════════════════════════════════════════════
# 4-WEEK TRENDS
# ══════════════════════════════════════════════════════════════════════════════


def compute_4week_trends(weekly_data):
    """Given 4 weeks of extracted data (newest first), compute trend arrows."""
    trends = {}
    for metric, source, field in [
        ("weight", "withings", "weight_avg"),
        ("hrv", "whoop", "hrv_avg"),
        ("recovery", "whoop", "recovery_avg"),
        ("sleep", "sleep", "score_avg"),
        ("rhr", "whoop", "rhr_avg"),
        ("day_grade", "day_grades", "avg_score"),
    ]:
        vals = []
        for wk in weekly_data.get(source, []):
            vals.append(wk.get(field) if wk else None)
        v = [x for x in vals if x is not None]
        if len(v) < 2:
            trends[metric] = "→"
        else:
            slope = v[0] - v[-1]
            trends[metric] = "→" if abs(slope) < 0.5 else ("↑" if slope > 0 else "↓")
    return trends


def ex_nutrition_last_log_absence(table, user_id, genesis, today, logger):
    """#2387 (ADR-104): what the digest may honestly say about an unlogged nutrition week.

    One descending query for the newest macrofactor ``DATE#`` record — the source's own
    data, not a hand-typed date. Three honest answers, in the #2382 vocabulary
    (``lambdas/ai/behavior_logs.py``: a stopped log and a never-logged window are
    different sentences):

      ``{"last_log": "YYYY-MM-DD", "days_ago": N}`` — he logged this cycle and stopped;
      ``{"last_log": None}`` — KNOWN never-logged-this-cycle: no record at all, or the
          newest one predates the cycle genesis. Deliberately day-count-free — a count
          measured against the cycle window would fabricate a transition that never
          happened (the six-coach-card defect, #2382/#2394);
      ``{}`` — the lookup itself failed. Unknown licenses nothing (#2056 semantics), so
          the renderer states only the week, never the cycle.
    """
    try:
        resp = table.query(
            # #5431: bounded at `today` — a projected future-dated row is not a log
            KeyConditionExpression="pk = :pk AND sk BETWEEN :lo AND :hi",
            ExpressionAttributeValues={":pk": f"USER#{user_id}#SOURCE#macrofactor", ":lo": "DATE#", ":hi": f"DATE#{today.isoformat()}~"},
            ScanIndexForward=False,
            Limit=1,
            ProjectionExpression="sk, #d",
            ExpressionAttributeNames={"#d": "date"},  # `date` is a DDB reserved word
        )
        items = resp.get("Items") or []
    except Exception as e:  # noqa: BLE001 — an absence line must never sink the digest
        logger.info(f"[#2387] nutrition last-log lookup unavailable: {e}")
        return {}
    if not items:
        return {"last_log": None}
    it = items[0]
    last = str(it.get("date") or str(it.get("sk", "")).replace("DATE#", ""))[:10]
    if not last or last < genesis:
        return {"last_log": None}
    try:
        days_ago = (today - datetime.strptime(last, "%Y-%m-%d").date()).days
    except ValueError:
        return {}
    return {"last_log": last, "days_ago": days_ago}


# Moved from weekly_digest_lambda.py (#4111): the digest was FULL at its #1665 baseline.
def compute_sleep_debt(whoop_dict, target_hrs=7.5):
    """Compute 7-day sleep debt from Whoop records (SOT for sleep duration v2.55.0)."""
    if not whoop_dict:
        return None
    durs = []
    for r in whoop_dict.values():
        d = safe_float(r, "sleep_duration_hours")
        if d is not None:
            durs.append(d)
    if not durs:
        return None
    debt = round(max(0, (target_hrs * len(durs)) - sum(durs)), 1)
    return {"debt_hrs": debt, "nights": len(durs), "avg_hrs": avg(durs), "target_hrs": target_hrs}
