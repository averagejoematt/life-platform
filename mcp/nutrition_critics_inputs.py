"""mcp/nutrition_critics_inputs.py — the MCP-layer resolver for `health.nutrition_critics` (#3754 boxes 3+4).

The critic module is pure and takes a plain dict. This is the ONE place that dict is
assembled from the platform's readers, so both owner-facing surfaces —
`get_deficit_sustainability` and `plan_next_session` — carry the SAME block built the
same way:

  * intake / protein by day        — the MacroFactor partition, 14 days ending `end_date`
  * lifting-day flags              — the Hevy partition (a day with a non-cardio exercise)
  * weight + the 14-day loss rate  — the Withings partition through THE loss-rate definition,
                                     `mcp.shared_quantities.loss_rate_from_rows` (#4068: 14 days,
                                     water weeks 1–2 excluded, least-squares) — the same number
                                     `rate_advocate` reads off `get_benchmark`
  * weekly loss rates              — that definition over each trailing 7-day week
  * walking hr this week / last    — `mcp.shared_quantities.weekly_walking_hours` (Strava UNION
                                     Hevy, de-duplicated in time, 7 completed days), called twice
  * IC-29 adaptation severity      — `mcp.tools_nutrition._get_metabolic_adaptation`
  * sleep hours / RHR by day       — the Whoop partition (#5802: the `sleep` tripwire, the RHR stop line)
  * lab draws                      — `mcp.labs_helpers` (#5802: the medical stop lines' lab arms)
  * already-logged decisions       — `get_decisions` rows, trailing 14 days, source
                                     `nutrition_critics`, for box 4's dedup

A reader that raises yields None for its inputs — the critic names them in `unknown`
(ADR-104: an unreadable input is not a measurement of zero). Nothing here writes.
"""

from __future__ import annotations

from typing import Any, Callable

from common import nutrition_consistency as _nc  # #6195: the target-neutral consistency switchboard
from common.constants import day_n
from common.pacific_time import shift_day_key
from health import nutrition_critics, nutrition_logging, weight_trend
from training import walking_volume

from mcp import shared_quantities
from mcp.core import query_source

SERIES_DAYS = 14
DECISIONS_LOOKBACK_DAYS = 14
PARTIAL_REFERENCE_DAYS = int(nutrition_logging.PARTIAL_DAY_RULE["reference_days"])  # #6430


def _guidance_cap():
    from training import rate_band

    from mcp.config import table

    return rate_band.guidance_cap_for(table)


def _safe(fn: Callable[..., Any], *a: Any, **kw: Any) -> Any:
    try:
        return fn(*a, **kw)
    except Exception:  # noqa: BLE001 — an unreadable input is reported as unknown by the critic, never raised past it
        return None


def _num(v: Any) -> float | None:
    if v in (None, "") or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def day_keys(end_date: str, n: int = SERIES_DAYS) -> list[str]:
    """The `n` Pacific day keys ending at `end_date`, oldest first."""
    return [shift_day_key(end_date, -(n - 1 - i)) for i in range(n)]


def macrofactor_series(rows: list[dict[str, Any]] | None, keys: list[str]) -> tuple[list[float | None] | None, list[float | None] | None]:
    """(intake kcal by day, protein g by day) over `keys`; None per unlogged day; (None, None)
    when the partition could not be read at all."""
    if rows is None:
        return None, None
    by_day: dict[str, dict[str, Any]] = {}
    for r in rows:
        d = str(r.get("date") or str(r.get("sk") or "").replace("DATE#", ""))[:10]
        if d:
            by_day[d] = r
    intake = [_num((by_day.get(k) or {}).get("total_calories_kcal")) for k in keys]
    protein = [_num((by_day.get(k) or {}).get("total_protein_g")) for k in keys]
    return intake, protein


def macro_floor_series(rows: list[dict[str, Any]] | None, keys: list[str]) -> dict[str, list[float | None] | None]:
    """(#5102) fat / carbohydrate / fibre g by day over `keys`; None per unlogged day; None series when unreadable."""
    fields = (("fat_g_by_day", "total_fat_g"), ("carb_g_by_day", "total_carbs_g"), ("fiber_g_by_day", "total_fiber_g"))
    if rows is None:
        return {k: None for k, _ in fields}
    by_day = {str(r.get("date") or str(r.get("sk") or "").replace("DATE#", ""))[:10]: r for r in rows}
    return {k: [_num((by_day.get(d) or {}).get(f)) for d in keys] for k, f in fields}


def lifting_day_flags(workouts: list[dict[str, Any]] | None, keys: list[str]) -> list[bool] | None:
    """True on a day with at least one Hevy exercise that is NOT a cardio modality and carries
    a set — the same modality lexicon `training.walking_volume` uses, so a treadmill-only
    session is not a lifting day. None when the partition could not be read."""
    if workouts is None:
        return None
    lifted: set[str] = set()
    for w in workouts:
        day = str(w.get("date") or str(w.get("sk") or "").replace("DATE#", ""))[:10]
        for ex in w.get("exercises") or []:
            name = (ex.get("name") or ex.get("exercise_name") or "").strip()
            if walking_volume._modality_for_hevy(name) is not None:
                continue
            if any((_num(s.get("reps")) or 0) > 0 or _num(s.get("weight_kg")) is not None for s in ex.get("sets") or []):
                lifted.add(day)
                break
    return [k in lifted for k in keys]


def withings_trend(rows: list[dict[str, Any]] | None, keys: list[str]) -> dict[str, Any]:
    """Latest weight, the signed 14-day trend (negative = losing) with its n/span/provisional
    flag, and the loss rate over each trailing 7-day week — all from THE loss-rate definition
    (`mcp.shared_quantities`, #4068). It was `health.tdee.weight_trend_lb_per_wk`'s
    first-vs-last endpoint over the whole window, water weeks included: 2.99 lb/wk on 09-22
    beside `rate_advocate`'s 4.52 for the same body on the same day."""
    out: dict[str, Any] = {
        "weight_lb": None,
        "weight_trend_lb_wk": None,
        "weighin_count": None,
        "weighin_span_days": None,
        "last_weighin_date": None,  # #5802: weigh_in_dark's input
        "rate_provisional": None,
        "weekly_loss_rates_lb_wk": None,
        "weekly_loss_rate_weeks": None,
    }
    if rows is None:
        return out
    usable = [r for r in rows if (_num(r.get("weight_lbs")) or 0) > 0]
    latest = weight_trend.latest_weight(usable)
    out["weight_lb"], out["last_weighin_date"] = latest.get("weight_lbs"), latest.get("as_of")
    end = shared_quantities.completed_end(keys[-1])
    rate = shared_quantities.loss_rate_from_rows(usable, end)
    out["weighin_count"] = rate["n_weighins"]
    out["weighin_span_days"] = rate["span_days"]
    if rate["rate_lb_wk"] is not None:
        out["weight_trend_lb_wk"] = round(-rate["rate_lb_wk"], 2)  # SIGNED, negative = losing — the critic's contract
        out["rate_provisional"] = rate["provisional"]
    out["loss_rate"] = rate
    out["weekly_loss_rates_lb_wk"] = shared_quantities.weekly_loss_rates_from_rows(
        usable, end, trend_days=shared_quantities.LOSS_RATE_WINDOW_DAYS
    )
    # #4150: every trailing week with its status — a partial/thin week is REPORTED here and never counted above
    out["weekly_loss_rate_weeks"] = shared_quantities.weekly_loss_rate_weeks_from_rows(
        usable, end, trend_days=shared_quantities.LOSS_RATE_WINDOW_DAYS
    )
    return out


def whoop_series(rows: list[dict[str, Any]] | None, keys: list[str], field: str = "sleep_duration_hours") -> list[float | None] | None:
    """(#5802) one Whoop field by day over `keys` — `sleep_duration_hours` (the `sleep` tripwire) and `resting_heart_rate`
    (the medical stop line's RHR arm), from the same partition the readiness_floor tripwire reads; None per unmeasured
    night, None when the partition could not be read."""
    if rows is None:
        return None
    by_day: dict[str, dict[str, Any]] = {}
    for r in rows:
        sk = str(r.get("sk") or "")
        if sk.count("#") > 1:  # `DATE#<day>#WORKOUT#<id>` sub-rows share the day's prefix and carry no daily fields
            continue
        by_day[str(r.get("date") or sk.replace("DATE#", ""))[:10]] = r
    return [_num((by_day.get(k) or {}).get(field)) for k in keys]


def _lab_draws() -> list[dict[str, Any]] | None:
    """(#5802) every labs draw, chronological by draw date (`mcp.labs_helpers`) — the medical stop lines' panel; None on a raise."""
    from mcp.labs_helpers import _query_all_lab_draws

    return _safe(_query_all_lab_draws)


def _walking_hours(end_date: str) -> float | None:
    """THE weekly walking hours for the 7 completed days ending `end_date` (#4068)."""
    return _num(_safe(shared_quantities.weekly_walking_hours, end_date))


def _metabolic_severity(end_date: str) -> str | None:
    from mcp.tools_nutrition import _get_metabolic_adaptation

    ma = _safe(_get_metabolic_adaptation, {"end_date": end_date})
    if not isinstance(ma, dict) or ma.get("error"):
        return None
    return (ma.get("metabolic_adaptation") or {}).get("severity")


def _above_prescription_weeks(end_date: str) -> tuple[int | None, bool]:
    """(the self_added_volume run length, whether the read RAISED) — #4081.

    The SAME evaluation plan_engine's tripwire row reads (`training.self_added_volume` over the
    per-movement set counts `health.adherence_calc` stored on each Hevy row), so the critic and
    the engine cannot disagree. The run is None when the read raised or the verdict is
    `unknown` (no session, or no assessable week) — the critic names None as unknown.
    """
    from training import owner_redlines, self_added_volume
    from training.routine_title import annotate_with_routine_index

    start = self_added_volume.window_start(end_date)
    rows = _safe(query_source, "hevy", start, end_date) if start else None
    if rows is None:
        return None, bool(start)
    # #4312: off-program complements (Flex) are separated by routine archetype; an index read that
    # raises leaves the run unknown — a week cannot be called "above" on sets the plan never asked for.
    rows = _safe(annotate_with_routine_index, rows, start)
    if rows is None:
        return None, True
    t = next(t for t in owner_redlines.TRIPWIRES if t["id"] == "self_added_volume")
    ev = self_added_volume.evaluate(rows, end_date, int(t["threshold_weeks"]))
    return (ev.get("run_weeks") if ev.get("state") in ("tripped", "clear") else None), False


def already_logged(days: int = DECISIONS_LOOKBACK_DAYS) -> list[dict[str, Any]] | None:
    from mcp.tools_decisions import tool_get_decisions

    res = _safe(tool_get_decisions, {"days": days})
    if not isinstance(res, dict) or "decisions" not in res:
        return None
    return [d for d in res["decisions"] if isinstance(d, dict) and d.get("source") == nutrition_critics.DECISION_SOURCE]


def _pace_and_food_log(
    keys: list[str], intake: Any, logged_days: list[str], withings: Any, cap: Any, cap_read: bool
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """#6503: THE pace over the 28 days ending this block's own rate end (`completed_end`, the 14-day rate's end) from the
    Withings rows this resolver already read, and the food-log gap over the series' last 7 days — both through
    `mcp.coach_pace` (the check-in's pace inputs and comparison; no read of its own, #5813); None on a raise."""
    from training import weekly_checkin as wc

    from mcp import coach_pace

    end = shared_quantities.completed_end(keys[-1])
    pace = None
    if withings is not None:
        pace = _safe(lambda: coach_pace.view(coach_pace.inputs_from_rows(withings, end, cap, band_readable=cap_read), wc.settings(), end))
    food = _safe(coach_pace.food_gap_from_series, keys, intake, logged_days, _safe(coach_pace.min_complete_food_logs))
    return pace, food


def resolve(
    end_date: str,
    *,
    deficit_severity: str | None = None,
    degraded_count: int | None = None,
    estimated_maintenance_kcal: float | None = None,
    include_metabolic: bool = True,
) -> dict[str, Any]:
    """The critic inputs for the 14 days ending `end_date`, plus `unresolved` — the readers
    that raised, by name."""
    keys = day_keys(end_date)
    start = keys[0]
    unresolved: dict[str, str] = {}
    # #6430: the partial-day rule's reference window reaches back further than the series; the series read only `keys`
    mf = _safe(query_source, "macrofactor", min(start, day_keys(end_date, PARTIAL_REFERENCE_DAYS)[0]), end_date)
    mf_logged = [str(r.get("date") or str(r.get("sk") or "").replace("DATE#", ""))[:10] for r in mf or []]  # any log, partial too
    if mf is not None and _nc.on(_nc.PARTIAL_EXPORT_EXCLUDED):
        mf = nutrition_logging.complete_logs(mf)  # #6195 F3: a partial export or stub is an unlogged day here, never a low one
    mf, partial = nutrition_logging.drop_partial_days(mf, keys)
    hevy = _safe(query_source, "hevy", start, end_date)
    # the oldest weekly checkpoint (`end - 7`) reads its own 14-day trend, so weigh-ins reach back
    # LOSS_RATE_WINDOW_DAYS + 7 days; a 14-day fetch left it the week's own slope (#5100, live 10-20)
    # #6503: and THE pace's 28-day window (`coach_pace`) — the earlier of the two starts, still one read
    wt = _safe(query_source, "withings", min(shift_day_key(start, -shared_quantities.WEEK_DAYS), shift_day_key(end_date, -34)), end_date)
    whoop = _safe(query_source, "whoop", start, end_date)  # #5802: the sleep tripwire's nights + the RHR stop line
    labs = _lab_draws()
    if labs is None:
        unresolved["labs"] = "the labs partition read raised — the medical stop lines' lab arms are unknown"
    for name, rows in (("macrofactor", mf), ("hevy", hevy), ("withings", wt), ("whoop", whoop)):
        if rows is None:
            unresolved[name] = "partition read raised"
    intake, protein = macrofactor_series(mf, keys)
    trend = withings_trend(wt, keys)
    dn = day_n(end_date)
    walk_end = shared_quantities.completed_end(end_date)  # the week the plan reads, never a day in progress
    this_wk = _walking_hours(walk_end)
    last_wk = _walking_hours(shift_day_key(walk_end, -7))
    if this_wk is None or last_wk is None:
        unresolved["walking_volume"] = (
            "the walking-volume layer could not be built for one or both weeks, or a walk signal (a WHOOP walk or a completed "
            "walk habit) had no counted walk, so the week's hours are only a floor (#5669)"
        )
    sev = _metabolic_severity(end_date) if include_metabolic else None
    if include_metabolic and sev is None:
        unresolved["metabolic_adaptation"] = "IC-29 returned an error or could not be read (thin data reads the same as an outage here)"
    dxa = _safe(shared_quantities.dxa_scans, end_date)  # #4166: the protein gate's body-fat tier, the plan's one reader
    if dxa is None:
        unresolved["dexa"] = "the DXA partition read raised — the protein gate's body-fat tier is unknown (report-only)"
    above_weeks, above_raised = _above_prescription_weeks(end_date)
    if above_raised:
        unresolved["self_added_volume"] = "the Hevy prescription-window read raised"
    try:
        guidance_cap = _guidance_cap()
    except Exception:  # noqa: BLE001 — reported by name below; a broken read is not 'no cap'
        guidance_cap = None
        unresolved["guidance_cap"] = "the clinical guidance read failed — the rate cap could not be applied (report-only)"
    pace, food_log = _pace_and_food_log(keys, intake, mf_logged, wt, guidance_cap, "guidance_cap" not in unresolved)
    inputs: dict[str, Any] = {
        "window_end": end_date,
        "partial_intake_days": partial,  # #6430: the days the partial-day rule left out of every series below
        "intake_kcal_by_day": intake,
        "protein_g_by_day": protein,
        **macro_floor_series(mf, keys),
        "lifting_day_flags": lifting_day_flags(hevy, keys),
        **trend,
        "pace": pace,  # #6503: THE pace (the check-in's 28-day read) — the deficit advocate argues from this, not the 14-day rate
        "food_log": food_log,  # #6503: the check-in's rule 1 over this series — a gap concludes nothing about intake
        "weeks_since_genesis": ((dn - 1) // 7) if dn else 0,
        "walking_hr_this_wk": this_wk,
        "walking_hr_last_wk": last_wk,
        "deficit_severity": deficit_severity,
        "degraded_count": degraded_count,
        "metabolic_adaptation_severity": sev,
        "metabolic_adaptation_flag": (sev in nutrition_critics.IC29_FLAG_SEVERITIES) if sev is not None else None,
        # #4081: the run of complete weeks above the committed routine's sets (None → the critic names it unknown)
        "training_above_prescription_weeks": above_weeks,
        "estimated_maintenance_kcal": estimated_maintenance_kcal,
        "dxa_scans": dxa,
        "guidance_cap_lb_wk": guidance_cap,  # #5074: the clinical record's rate cap outranks the charter band
        "sleep_hours_by_day": whoop_series(whoop, keys),  # #5802
        "rhr_by_day": whoop_series(whoop, keys, "resting_heart_rate"),  # #5802: the RHR stop line
        "lab_draws": labs,  # #5802: the medical stop lines' panel
    }
    return {"inputs": inputs, "unresolved": unresolved}


def model_layer(out: dict[str, Any], inputs: dict[str, Any], *, guard: Any = None, invoke: Callable | None = None) -> None:
    """#5114: the critics' narrative, under the `nutrition_critics` budget feature (band 1). Reads the tier,
    never moves it; the chokepoint is `bedrock_client.invoke` (ADR-062) unless a test hands one in. Never
    raises — a failure here leaves the deterministic block exactly as it was and says why."""
    from health import nutrition_critics_ai

    try:
        state = nutrition_critics_ai.gate(guard)
        if state["allowed"] and invoke is None:
            from ai.bedrock_client import invoke
        nutrition_critics_ai.apply(out, nutrition_critics.build_packets(inputs), invoke=invoke, gate_state=state)
    except Exception as e:  # noqa: BLE001
        out["model_layer"] = {"state": "error", "error": f"{type(e).__name__}: {e}"[:200]}


def block(end_date: str, *, model: bool = False, **kw: Any) -> dict[str, Any]:
    """The owner-facing block both surfaces embed: verdicts + decisions_offered + what could
    not be read. Never raises — a resolver failure is reported in the block. `model=True` adds
    the narrative layer (#5114); the verdicts and the decisions are identical either way."""
    try:
        resolved = resolve(end_date, **kw)
        logged = already_logged()
        out = nutrition_critics.block(resolved["inputs"], already_logged=logged or [])
        out["window_end"] = end_date
        out["pace"] = resolved["inputs"].get("pace")  # #6503: THE pace the verdicts argued from, carried for the summary
        out["food_log"] = resolved["inputs"].get("food_log")
        out["inputs_unresolved"] = resolved["unresolved"]
        if logged is None:
            out["inputs_unresolved"]["decisions"] = "get_decisions could not be read — dedup against prior decisions did not run"
        if model:
            model_layer(out, resolved["inputs"])
        return out
    except Exception as e:  # noqa: BLE001 — the surface still ships; the block says why it is empty
        return {
            "engine": nutrition_critics.CRITICS_VERSION,
            "error": f"{type(e).__name__}: {e}"[:200],
            "verdicts": [],
            "decisions_offered": [],
        }
