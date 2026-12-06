"""generator_inputs.py — THE reader of the routine generator's readiness inputs (#6461).

WHY THIS EXISTS. Every live routine writer — the chat `draft` (`mcp.tools_hevy_routine._generator_inputs`), the nightly
pre-draft and its v0.4 shadow (both through `_generator_inputs`) — built `GeneratorInputs` with defaults: recovery `yellow`,
ACWR `safe`, an empty 7-day volume, 2 days since the last workout, no sleep and no medical stop line. The one writer that read
real values (`hevy_routine_cron_lambda._live_inputs`) is switched off (SSM `cron_enabled=false`). So the fatigue model's
recovery and sleep votes never fired, a red-band day was never excused at a held step (`live_load.held_step`), and the
re-entry variant (then a 7-day training_week key; since #6502 the layoff ladder's re-entry rung) never fired after a real layoff. This module is the cron's reader,
moved here so every writer calls the SAME one: the cron passes its bundled `_read_partition`, the MCP side
`mcp.core.query_source_range` — `read(source, start, end)` is the only I/O, injected.

WHAT IT READS, each fail-soft and each LABELLED in `Reading.record` (`measured` / `absent` / `read_failed`; never a value
invented for an unread input — the generator's conservative defaults stand, and the record says they are defaults):

  * the newest Whoop recovery tier and sleep on or before the session day — the morning of the session, or (a draft made the
    evening before, the 19:00 PT pre-draft) THAT day's morning, never more than `MORNING_MAX_DAYS_BEFORE` before it. A score
    dated before the session day is `forward_dated` and says so; it is never presented as the session morning's.
  * the RHR medical stop line (`health.tripwire_readers`, the last `MEDICAL_RHR_NIGHTS` nights), and the HRV / RHR direction
    against the same nights' mean — REPORTED, not a vote (the fatigue model has no HRV/RHR vote; the stop line is the RHR arm);
  * the red-band days of the progression window (`live_settings` `history_days`) — the dates `live_load.excused_days` excuses
    at a held step (a poor set on a red-band morning is not a failed exposure);
  * the ACWR zone (mapped to the generator's autoreg key), the 7-day hard sets per muscle, the days since the last logged
    workout (`days_since_last_workout`, read back to the layoff ladder's long line, `layoff_tiers.long_ramp_from_days` — no
    workout in that window is a measured lower bound, and a lower bound at the line is the long-layoff ramp), the week's steps, recorded aerobic sessions and weigh-ins (as the cron read them).

LIVE ONLY. While the exercise library is `proposed` (`selection_engine.mode`) nothing is read and the draft is exactly the
pre-#5861 one — the one-flip rollback (docs/coaching/ENGINE_ARCHITECTURE.md §9) stays byte for byte.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

logger = logging.getLogger(__name__)

ISSUE = "#6461"
MEASURED, ABSENT, READ_FAILED, NOT_READ, CALLER_SUPPLIED = "measured", "absent", "read_failed", "not_read", "caller_supplied"

# The vendor's own bands, the ones `mcp/tools_plan._recovery_tier` maps the score with: green >= 67, yellow >= 34, else red.
RECOVERY_BANDS = (67, 34)
# #5861 L3: the ACWR writer's zones onto the generator's autoreg keys; anything else (detraining, re-baselining) = safe.
ACWR_ZONE_TO_AUTOREG = {"safe": "safe", "caution": "caution", "danger": "high"}
MEDICAL_RHR_NIGHTS = 14  # `health.tripwire_readers._rhr_arm`: the latest night against the mean of the nights before it
RATE_WEIGH_IN_DAYS = 35  # #5861 FIX6: five weeks of weigh-ins — the advisory ceiling's sustained-trend guard reads 4 weekly rates
# A morning score stands for a session on its own day or the day after it (the evening pre-draft), never older: a score two
# mornings old says nothing about the session morning.
MORNING_MAX_DAYS_BEFORE = 1
LEGACY_DAYS_SINCE = 2  # what every writer typed before #6461 — kept ONLY while the library is proposed (the rollback path)

Reader = Callable[[str, str, str], list]


class Reading(dict):
    """The values the generator takes (a plain dict — the keys the cron's `_live_inputs` always returned) and, on `.record`,
    each input's read state: `{state, as_of, detail, ...}`. Empty (no record) while the library is proposed."""

    def __init__(self, *a: Any, record: dict[str, dict[str, Any]] | None = None, **k: Any) -> None:
        super().__init__(*a, **k)
        self.record: dict[str, dict[str, Any]] = record if record is not None else {}


def _st(state: str, detail: str | None = None, **extra: Any) -> dict[str, Any]:
    return {"state": state, **({"detail": detail} if detail else {}), **{k: v for k, v in extra.items() if v is not None}}


def _day(row: dict[str, Any]) -> str:
    return str(row.get("date") or str(row.get("sk") or "")[5:15])[:10]


def _gap(a: str, b: str) -> int | None:
    """Calendar days from day key `a` to day key `b` (the one day-key parser, #3609)."""
    from common.pacific_time import parse_day_key

    da, db = parse_day_key(a), parse_day_key(b)
    return (db - da).days if da is not None and db is not None else None


def tier_of(score: Any) -> str | None:
    try:
        s = float(score)
    except (TypeError, ValueError):
        return None
    return "green" if s >= RECOVERY_BANDS[0] else ("yellow" if s >= RECOVERY_BANDS[1] else "red")


def _safe(read: Reader, source: str, start: str, end: str, record: dict[str, Any], key: str) -> list | None:
    try:
        return list(read(source, start, end) or [])
    except Exception as e:  # noqa: BLE001 — an unread input is labelled, never a blocked draft
        logger.warning(f"generator inputs: {source} read failed ({type(e).__name__})")
        record.setdefault(key, _st(READ_FAILED, f"the {source} read failed", error=type(e).__name__))
        return None


# ── Whoop: the morning, the stop line, the red-band days ─────────────────────────────────────────────────────────────────
def _morning(whoop: list, field: str, target_date: str) -> tuple[Any, str | None, dict[str, Any]]:
    """(value, its day, its read state) — the newest `field` on or before the session day, if it is recent enough to stand
    for the session morning."""
    hits = sorted((r for r in whoop if r.get(field) is not None and "#WORKOUT#" not in str(r.get("sk") or "")), key=_day)
    hits = [r for r in hits if _day(r) <= target_date]
    if not hits:
        return None, None, _st(ABSENT, f"no Whoop {field} on or before {target_date}")
    day = _day(hits[-1])
    behind = _gap(day, target_date)
    if behind is None or behind > MORNING_MAX_DAYS_BEFORE:
        return None, day, _st(ABSENT, f"the newest Whoop {field} is from {day} — too old to stand for the {target_date} session")
    if behind:
        why = f"the morning of {day}: a draft made before the session morning reads that day's score, not the session morning's"
        return hits[-1][field], day, _st(MEASURED, why, as_of=day, forward_dated=True)
    return hits[-1][field], day, _st(MEASURED, f"the morning of {day}", as_of=day, forward_dated=False)


def _trend(whoop: list, field: str, target_date: str) -> dict[str, Any]:
    """The newest night's `field` against the mean of the nights before it in the stop line's window — a direction word,
    reported only (no threshold, no vote)."""
    from common.pacific_time import shift_day_key

    since = shift_day_key(target_date, -MEDICAL_RHR_NIGHTS)
    rows = sorted((r for r in whoop if r.get(field) is not None and since <= _day(r) <= target_date), key=_day)
    if len(rows) < 3:
        return _st(ABSENT, f"fewer than 3 nights of {field} in the last {MEDICAL_RHR_NIGHTS}")
    *before, last = [float(r[field]) for r in rows]
    mean = sum(before) / len(before)
    word = "below" if last < mean else ("above" if last > mean else "at")
    return _st(MEASURED, f"{word} its {len(before)}-night mean", as_of=_day(rows[-1]), direction=word, reported_only=True)


def _medical_stop_lines(whoop: list, target_date: str) -> dict[str, Any] | None:
    """`owner_redlines` `medical_stop_lines` through its ONE reader (`health.tripwire_readers.medical_stop_lines`) over the last
    `MEDICAL_RHR_NIGHTS` nights: the RHR arm is measured; the labs arms read unknown (no labs read here); palpitations and syncope
    are self-report with no input on the platform (unknown, never clear). Live only; the draft acts on `tripped`."""
    from common.pacific_time import shift_day_key

    try:
        from health import tripwire_readers

        since = shift_day_key(target_date, -MEDICAL_RHR_NIGHTS)
        rows = sorted((r for r in whoop if r.get("resting_heart_rate") is not None and _day(r) >= since), key=_day)
        return tripwire_readers.medical_stop_lines(
            {"rhr_by_day": [r["resting_heart_rate"] for r in rows], "lab_draws": None, "window_end": target_date}
        )
    except Exception as e:  # noqa: BLE001 — an unread stop line is unknown, never a blocked draft
        logger.warning(f"medical stop line read failed: {type(e).__name__}")
        return None


def red_days(whoop: list, start: str, end: str) -> list[str]:
    """The days in [start, end] whose Whoop recovery is in the red band — outside an HR regime marker's window (an HR-derived
    tier is not evidence inside it)."""
    from health import hr_regime

    days = {_day(r) for r in whoop if tier_of(r.get("recovery_score")) == "red" and start <= _day(r) <= end}
    return sorted(d for d in days if not hr_regime.is_rebaselining(d))


def _whoop_inputs(whoop: list | None, target_date: str, history_days: int, out: Reading) -> None:
    from common.pacific_time import shift_day_key
    from health import hr_regime

    rec = out.record
    if whoop is None:
        for key in ("recovery_tier", "sleep_hours", "medical_stop_lines", "red_days", "hrv_trend", "rhr_trend"):
            rec[key] = rec.get("whoop") or _st(READ_FAILED, "the whoop read failed")
        out["sleep_hours"] = None
        return
    score, _, rec["recovery_tier"] = _morning(whoop, "recovery_score", target_date)
    if hr_regime.is_rebaselining(target_date):
        rec["recovery_tier"] = _st(ABSENT, "inside an HR regime marker's window: an HR-derived tier is not evidence")
        rec["red_days"] = _st(ABSENT, "inside an HR regime marker's window")
    else:
        if score is not None:
            out["recovery_tier"] = tier_of(score)
            rec["recovery_tier"]["band"] = out["recovery_tier"]
        out["medical_stop_lines"] = _medical_stop_lines(whoop, target_date)  # #5861 second red team: the stop line, read
        rec["medical_stop_lines"] = _st(MEASURED if out["medical_stop_lines"] else READ_FAILED, f"last {MEDICAL_RHR_NIGHTS} nights")
        out["red_days"] = red_days(whoop, shift_day_key(target_date, -history_days), shift_day_key(target_date, -1))
        rec["red_days"] = _st(MEASURED, f"red-band mornings in the last {history_days} days", days=list(out["red_days"]))
    sleep, _, rec["sleep_hours"] = _morning(whoop, "sleep_duration_hours", target_date)
    out["sleep_hours"] = float(sleep) if sleep is not None else None
    rec["hrv_trend"], rec["rhr_trend"] = _trend(whoop, "hrv", target_date), _trend(whoop, "resting_heart_rate", target_date)


# ── Hevy: the 7-day volume and the days since the last logged workout ────────────────────────────────────────────────────
def gap_window_days() -> int:
    from training import layoff_tiers

    return layoff_tiers.long_ramp_from_days()  # #6502: a lower bound this long already lands on the ramp rung


def days_since_last_workout(workouts: list | None, target_date: str, window_days: int | None = None) -> tuple[int | None, dict]:
    """(days from the last logged workout — any exercise with a set, `live_load.layoff`'s own test — to `target_date`, its
    read state). THE one derivation every writer's `days_since_last_workout` comes from. No workout in the window read is a
    measured LOWER BOUND (`window_days`), said so; an unread record is (None, read_failed)."""
    if workouts is None:
        return None, _st(READ_FAILED, "the hevy read failed")
    window = int(window_days or gap_window_days())
    days = sorted({_day(w) for w in workouts if _day(w) < target_date and any(x.get("sets") for x in w.get("exercises") or [])})
    if not days:
        return window, _st(MEASURED, f"no logged workout in the {window} days read: at least {window} days", lower_bound=True)
    gap = _gap(days[-1], target_date)
    if gap is None:
        return None, _st(READ_FAILED, f"unparseable day keys {days[-1]!r} / {target_date!r}")
    return gap, _st(MEASURED, f"the last logged workout was {days[-1]}", as_of=days[-1])


def _hevy_inputs(hevy: list | None, target_date: str, lib: Any, out: Reading) -> None:
    from training import fatigue_model

    days, out.record["days_since_last_workout"] = days_since_last_workout(hevy, target_date)
    if days is not None:
        out["days_since_last_workout"] = days
    if hevy is None:
        out.record["volume_7d"] = _st(READ_FAILED, "the hevy read failed")
        return
    sets = fatigue_model.hard_sets_by_muscle(hevy, fatigue_model.library_index(lib), as_of=target_date)
    out["volume_7d"] = {m: int(round(n)) for m, n in sets.items() if m != "unplaced"}
    out.record["volume_7d"] = _st(MEASURED, "hard sets per muscle, the last 7 days")


# ── the week's activity: steps, recorded aerobic, weigh-ins (#5861 L6 / FIX6) ────────────────────────────────────────────
def _activity_inputs(read: Reader, target_date: str, hevy_7d: list | None, out: Reading) -> None:
    """Rulings 11 and 12: the week's steps through the one steps-truth resolver, the RECORDED aerobic sessions (Apple + Strava +
    the Hevy record, one workout identity counted once: `cardio_model.recorded_aerobic`), and the weigh-ins the advisory
    loss-rate ceiling reads. Each read fail-soft; an unread input adds no key."""
    from common.pacific_time import shift_day_key

    from training import cardio_model, steps_resolver

    rec = out.record
    try:
        sr = steps_resolver.steps_range(shift_day_key(target_date, -7), shift_day_key(target_date, -1), fetch=read, derived=False)
        resolved = [d for d in sr.get("days") or [] if d.get("steps") is not None]  # steps-truth: steps_range output
        out["steps_by_day"] = {d["date"]: d["steps"] for d in resolved}  # steps-truth: steps_resolver.steps_range output
        rec["steps_by_day"] = _st(MEASURED if resolved else ABSENT, f"{len(resolved)} of 7 days resolved")
    except Exception as e:  # noqa: BLE001 — unread steps keep the walking dose out of the cardio load, said so in the model
        logger.warning(f"live input read failed for steps: {type(e).__name__}")
        rec["steps_by_day"] = _st(READ_FAILED, "the steps resolver failed", error=type(e).__name__)
    week = shift_day_key(target_date, -7)
    apple, strava = _safe(read, "apple_health", week, target_date, rec, "aerobic_record"), _safe(
        read, "strava", week, target_date, rec, "aerobic_record"
    )
    if apple is not None or strava is not None:
        try:
            out["aerobic_record"] = cardio_model.recorded_aerobic(apple=apple or [], strava=strava or [], hevy=hevy_7d or [])
            rec["aerobic_record"] = _st(MEASURED, "Apple + Strava + Hevy, the last 7 days")
        except Exception as e:  # noqa: BLE001 — an unresolved record is unknown, never a blocked draft
            logger.warning(f"recorded aerobic failed: {type(e).__name__}")
            rec["aerobic_record"] = _st(READ_FAILED, "the recorded-aerobic join failed", error=type(e).__name__)
    withings = _safe(read, "withings", shift_day_key(target_date, -RATE_WEIGH_IN_DAYS), target_date, rec, "weights_by_day")
    weights = {_day(r): float(r["weight_lbs"]) for r in withings or [] if r.get("weight_lbs")}
    if weights:
        out["weights_by_day"] = weights
    if withings is not None:
        rec["weights_by_day"] = _st(MEASURED if weights else ABSENT, f"weigh-ins, the last {RATE_WEIGH_IN_DAYS} days")


# ── the reader ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def gather(target_date: str, read: Reader, lib: Any = None) -> Reading:
    """The real readiness inputs for a session on `target_date` — ONLY when the exercise library is approved
    (`selection_engine.mode`); an empty Reading (no record, nothing read) while it is proposed. `read(source, start, end)` is
    the caller's partition reader. Never raises."""
    from common.pacific_time import shift_day_key

    from training import live_settings, selection_engine as se

    lib = se.load_library_failsoft() if lib is None else lib  # the same cached read the draft's selection makes
    if se.mode(lib) != se.MODE_LIVE:
        return Reading()
    out = Reading()
    history_days = int(live_settings.value("history_days"))
    whoop_from = shift_day_key(target_date, -max(history_days, MEDICAL_RHR_NIGHTS))
    _whoop_inputs(_safe(read, "whoop", whoop_from, target_date, out.record, "whoop"), target_date, history_days, out)
    out.record.pop("whoop", None)
    cm = _safe(read, "computed_metrics", shift_day_key(target_date, -2), target_date, out.record, "acwr_flag")
    zones = sorted((r for r in cm or [] if r.get("acwr_zone") is not None), key=_day)
    out["acwr_flag"] = ACWR_ZONE_TO_AUTOREG.get(str(zones[-1]["acwr_zone"]), "safe") if zones else None
    if cm is not None:
        out.record["acwr_flag"] = (
            _st(MEASURED, f"ACWR zone of {_day(zones[-1])}", as_of=_day(zones[-1])) if zones else _st(ABSENT, "no ACWR zone in 2 days")
        )
    hevy = _safe(read, "hevy", shift_day_key(target_date, -gap_window_days()), target_date, out.record, "hevy")
    out.record.pop("hevy", None)
    _hevy_inputs(hevy, target_date, lib, out)
    week = shift_day_key(target_date, -7)
    _activity_inputs(read, target_date, None if hevy is None else [w for w in hevy if _day(w) >= week], out)
    return out


# ── the generator's inputs, built from the reading ───────────────────────────────────────────────────────────────────────
_OPTIONAL = ("steps_by_day", "aerobic_record", "weights_by_day", "medical_stop_lines", "red_days")


def build(
    target_date: str,
    reading: dict[str, Any] | None,
    *,
    z2_minutes_7d: float | None,
    add_load_enabled: bool = False,
    overrides: dict[str, Any] | None = None,
    **extra: Any,
) -> Any:
    """`GeneratorInputs` from a `gather` reading — the ONE construction the cron and every MCP writer share. An unread value
    keeps the generator's conservative default (recovery yellow, ACWR safe, no volume) and the record says it is a default;
    `days_since_last_workout` is None when unread under live (never an invented gap), `LEGACY_DAYS_SINCE` on the proposed path.
    `overrides`: values the caller passed explicitly (the chat's own arguments) — they win, and the record says so."""
    from training.routine_generator import GeneratorInputs

    values, record = dict(reading or {}), {k: dict(v) for k, v in (getattr(reading, "record", None) or {}).items()}
    for key, v in (overrides or {}).items():
        if v is not None:
            was = (record.get(key) or {}).get("state", NOT_READ)
            record[key] = _st(CALLER_SUPPLIED, f"passed by the caller (the reader's state was {was})")
            values[key] = v
    days = values.get("days_since_last_workout", None if record else LEGACY_DAYS_SINCE)
    inputs = GeneratorInputs(
        target_date=target_date,
        recovery_tier=values.get("recovery_tier") or "yellow",
        acwr_flag=values.get("acwr_flag") or "safe",
        volume_7d=values.get("volume_7d") or {},
        z2_minutes_7d=z2_minutes_7d,
        days_since_last_workout=None if days is None else int(days),
        add_load_enabled=add_load_enabled,
        **extra,
    )
    if values.get("sleep_hours") is not None:
        setattr(inputs, "sleep_hours", values["sleep_hours"])  # read by fatigue_model.for_live_draft (live only)
    for key in _OPTIONAL:
        if values.get(key):
            setattr(inputs, key, values[key])
    if record:
        setattr(inputs, "readiness_inputs", record)  # stamped on the IR (`inputs_snapshot.readiness_inputs`) + the rationale
    return inputs


def tier_for_fatigue(inputs: Any) -> str | None:
    """The readiness tier the fatigue model may vote on: the generator's tier, unless the reader says it was NOT measured —
    then None (the model's `unknown`), never the yellow default read as an 'ok' vote."""
    rec = (getattr(inputs, "readiness_inputs", None) or {}).get("recovery_tier") or {}
    if rec and rec.get("state") not in (MEASURED, CALLER_SUPPLIED):
        return None
    return getattr(inputs, "recovery_tier", None)


# ── the rationale lines (owner-only; Whoop as a band, never a score) ─────────────────────────────────────────────────────
def _word(rec: dict[str, Any], measured: str, default: str = "") -> str:
    st = rec.get("state") or NOT_READ
    if st in (MEASURED, CALLER_SUPPLIED):
        return measured + (" (passed by the caller)" if st == CALLER_SUPPLIED else "")
    return f"{st.replace('_', ' ')} ({rec.get('detail') or 'no detail'})" + (f" — {default}" if default else "")


def _sleep_phrase(inputs: Any, rec: dict[str, Any]) -> str:
    from training.fatigue_model import THRESHOLDS

    line = THRESHOLDS["sleep_short_hours"]["value"]
    hours = getattr(inputs, "sleep_hours", None)
    said = f"short, under the {line:g} h line" if hours is not None and hours < line else f"at or over the {line:g} h line"
    return _word(rec, f"{said} ({rec.get('as_of')})", "unknown to the fatigue model")


def rationale_lines(inputs: Any) -> list[str]:
    """What the draft read, said once: the band and the morning it came from, sleep against the fatigue model's line, the
    ACWR zone, the days since the last workout, the HRV / RHR direction (reported), the red-band mornings in the window. []
    without a record (proposed library, or a caller that built its own inputs)."""
    rec = getattr(inputs, "readiness_inputs", None) or {}
    if not rec:
        return []
    tier = rec.get("recovery_tier") or {}
    when = f", {tier['detail']}" if tier.get("state") == MEASURED else ""
    default = "the yellow default stands for the autoreg; the fatigue model reads it as unknown"
    parts = [
        "recovery " + _word(tier, f"{inputs.recovery_tier} band{when}", default),
        "sleep " + _sleep_phrase(inputs, rec.get("sleep_hours") or {}),
        "ACWR " + _word(rec.get("acwr_flag") or {}, str(inputs.acwr_flag), "safe is the default"),
    ]
    dsl = rec.get("days_since_last_workout") or {}
    days = f"{inputs.days_since_last_workout}" + (" or more" if dsl.get("lower_bound") else "")
    parts.append("days since the last logged workout " + _word(dsl, days, "no re-entry is inferred"))
    out = [f"readiness inputs ({ISSUE}): " + "; ".join(parts)]
    trend = [
        f"{k.split('_')[0].upper()} {rec[k]['direction']} its mean"
        for k in ("hrv_trend", "rhr_trend")
        if (rec.get(k) or {}).get("direction")
    ]
    if trend:
        out.append(f"readiness inputs ({ISSUE}): {', '.join(trend)} over the last {MEDICAL_RHR_NIGHTS} nights (reported, not a vote)")
    red = (rec.get("red_days") or {}).get("days") or []
    if red:
        out.append(
            f"readiness inputs ({ISSUE}): red-band mornings in the window — a set on one is never a failed exposure at a held step: {', '.join(red)}"
        )
    return out
