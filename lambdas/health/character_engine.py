"""
character_engine.py — Character Sheet scoring engine for the Life Platform.

Computes 7 weighted pillar scores, applies EMA smoothing, manages level/tier
transitions with anti-flip-flop rules, and applies cross-pillar effects.

Bundled alongside Lambda handlers (same pattern as board_loader.py).

Config: s3://{bucket}/config/character_sheet.json
DynamoDB: USER#matthew#SOURCE#character_sheet / DATE#YYYY-MM-DD

Usage:
    from health.character_engine import load_character_config, compute_character_sheet

v1.0.0 — 2026-03-02
v1.1.0 — 2026-03-30  (Statistical review: F-01 through F-15)
v1.2.0 — 2026-07-03  (ADR-104 believability: behavioral absence scores 0,
                      coverage gate on level changes, per-pillar drivers)
v1.3.0 — 2026-07-10  (#913 neglect honesty: up-gate compares raw to the TARGET
                      level (scale fix — level 8→13 climbed during a 14-day dark
                      stretch because raw 9 beat "current_level + 1"), presence-
                      driven atrophy on behavioral pillars, visible XP debt
                      instead of a silent 0-floor, deterministic character_mood)
"""

import copy
import json
import logging
import math
import statistics  # #2811 fold: was imported function-locally twice, paying for this slice's lines
import time
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from typing import Any, Optional

from common.constants import EXPERIMENT_BASELINE_WEIGHT_LBS, EXPERIMENT_START_DATE  # ADR-058
from common.macrofactor_fields import app_target_kcal, macro_value  # #4580 B-22: the row's declared field names
from common.metric_truth import resolve_steps  # #4630: the ONE steps resolver
from common.numeric import floats_to_decimal  # bundled shared module: canonical float->Decimal (#1207)
from common.pacific_time import pacific_today  # #2811: the character sheet's DAY is the Pacific day
from training import session_count  # #5387: THE session count — one gym visit is one session

from health import character_privacy, character_zone2, personal_baselines, protein_engine  # #5129 owner-only · #5214 · #5056 · #5389 Zone 2
from health.calorie_target import target_kcal  # #5095: the ONE calorie target

logger = logging.getLogger(__name__)

# ── In-memory cache (survives Lambda warm starts) ──
_config_cache: dict[str, Any] = {"data": None, "ts": 0}  # dict[str, Any]: heterogeneous, see #2638
_CONFIG_TTL_S = 300  # 5 minutes

ENGINE_VERSION = "1.12.0"  # #6293: a tier-weighted habit record's tier-1 share (it counts the journal habits) leaves Mind
# v1.12.0 — #6293 (owner ruling 2026-12-11, "keep and fix"): the last journaling-frequency path into Mind. On a day whose
# habit record is tier-weighted (the core-12 set not armed — every day before 2026-10-24), `t1_habit_compliance` read the
# tier-1 share, and the Morning and Evening Journal habits are tier 1. That component is not computed on such a day (out
# of the sum and the coverage, not a zero); core-set days and days with no habit record are unchanged.
# v1.11.0 — #6066 (owner ruling 2026-11-16, "an exact boundary counts as reached"): Step 6's headline mean is computed as
# an exact rational (`headline_level`), so a weighted mean of exactly N+1 reads N+1 in every summation order. The float
# mean landed one ulp under the integer in the compute's order and floored to N. Nothing below a boundary is promoted.
# (Supersedes draft PR #6096's v1.9.0, which carried the same rule onto v1.8.0.)
# v1.10.0 — #6293 (owner rulings 2026-11-26): `journal_consistency` and `values_alignment` leave Mind (sum AND coverage);
# Relationships scores nothing (no defensible, owner-approved assessment exists) and returns the not-instrumented state.
# Journal and flourishing rows stay stored and readable as interpretation; they feed no score. Habit components are
# unchanged. (1.9.0 is draft PR #6096's exact-boundary headline; the two compose — see docs/engines/CHARACTER.md.)
# v1.10.0 amendment (owner ruling 2026-11-26, before any deploy — same version): Relationships (``UNINSTRUMENTED_PILLARS``)
# leaves every aggregate, and a held pillar-day (no signal, or coverage below the floor) reaches none — no 50 stands in;
# XP never falls (no daily decay, no debt); the #913 neglect atrophy and the #959 dark down-streak are removed; only the
# T0/T1 habits score 0 when absent. See docs/engines/CHARACTER.md "Method revision v1.10.0".
# v1.8.0 — #1411: fitted-not-authored — active effects carry fit_status/n_eff/CI badges (ADR-105)
# #1412 (no version bump — no transition-formula change): component targets may arrive
# personalized via personal_baselines.apply_character_targets; _weighted_pillar_score
# surfaces each target's derivation provenance into component details. Target values
# live in CONFIG, so a baselines refresh shows as labeled config_drift in receipt
# replay (#1373) — by design, never an engine_drift.
# v1.7.0 — #1373: progression receipts — per-pillar transition capture at fire time
# v1.6.1 — #1125: character_level_up events persist their drivers at fire time
# v1.6.0 — #965: hevy→movement, reading→mind, todoist→consistency wired (ADR-134 amendment)
# v1.5.0 — #956 math v2: XP zero-point at "a decent day", XP gated on instrumentation,
# modifiers/challenge XP are engine inputs, dark down-streaks persist, headline renormalized (ADR-134)

# ── ADR-104: coverage floor below which a day carries no leveling signal ──
DEFAULT_LEVEL_CHANGE_MIN_COVERAGE = 0.5

# #6293 amendment (owner ruling 2026-11-26, "Amend the calculation so uninstrumented Relationships is excluded entirely
# from consistency, variance and related aggregate calculations. Do not substitute a neutral value of 50 for missing
# evidence."): pillars the METHOD does not instrument. The engine leaves them out of the whole state chain, as it does a
# caller's ``unscored_pillars`` — no raw score, EMA, level, XP or event, no place in the consistency variance, the
# effects, the mood or the headline mean — and stores the not-instrumented shape (the reason, no number) in their place.
UNINSTRUMENTED_PILLARS = ("relationships",)

# #6293 amendment: the ONLY components whose absent input scores 0 at full weight — the habit two-state rule (an
# unlogged habit is a failed habit; owner rulings, unchanged). Every other component with no input is unknown: out of
# the sum, and it lowers the coverage like a device gap — whatever its config ``behavioral`` flag says.
HABIT_TWO_STATE_COMPONENTS = ("t0_habit_compliance", "t1_habit_compliance")

# ── XP defaults (also in config) [F-02] ──
DEFAULT_XP_PER_LEVEL = 100
DEFAULT_XP_BUFFER_THRESHOLD = 20

# ── Tier definitions (also in config, but hardcoded as fallback) ──
_DEFAULT_TIERS = [
    {"name": "Foundation", "emoji": "🔨", "min_level": 1, "max_level": 20},
    {"name": "Momentum", "emoji": "🔥", "min_level": 21, "max_level": 40},
    {"name": "Discipline", "emoji": "⚔️", "min_level": 41, "max_level": 60},
    {"name": "Mastery", "emoji": "🏆", "min_level": 61, "max_level": 80},
    {"name": "Elite", "emoji": "👑", "min_level": 81, "max_level": 100},
]


# ==============================================================================
# CONFIG LOADER
# ==============================================================================


def load_character_config(
    s3_client: Any,
    bucket: str,
    force_refresh: bool = False,
    user_id: str = "matthew",
) -> Optional[dict[str, Any]]:
    """Load character_sheet.json from S3, warm-cached. None if unreadable with no cache (#2638)."""
    now = time.time()
    if not force_refresh and _config_cache["data"] and (now - _config_cache["ts"]) < _CONFIG_TTL_S:
        return _config_cache["data"]
    try:
        resp = s3_client.get_object(Bucket=bucket, Key=f"config/{user_id}/character_sheet.json")
        config = json.loads(resp["Body"].read().decode("utf-8"))
        _config_cache["data"] = config
        _config_cache["ts"] = now
        logger.info("[character_engine] Loaded config from S3 — %d pillars", len(config.get("pillars", {})))
        return config
    except Exception as e:
        logger.warning("[character_engine] Failed to load config from S3: %s", e)
        if _config_cache["data"]:
            return _config_cache["data"]
        return None


# ==============================================================================
# UTILITY FUNCTIONS
# ==============================================================================


def _clamp(val, lo=0, hi=100):
    """Clamp a numeric score to [lo, hi]; pass None through unchanged."""
    if val is None:
        return None
    return max(lo, min(hi, val))


def _safe_float(rec, field, default=None):
    """Return rec[field] coerced to float, or default if absent/non-numeric."""
    if rec and field in rec:
        try:
            return float(rec[field])
        except (ValueError, TypeError):
            return default
    return default


def _pct_of_target(actual, target, perfect_pct=1.2):
    """Score 0-100 based on actual vs target. 100 at perfect_pct*target."""
    if actual is None or target is None or target <= 0:
        return None
    ratio = actual / target
    if ratio >= perfect_pct:
        return 100.0
    if ratio <= 0:
        return 0.0
    return round((ratio / perfect_pct) * 100, 1)


def _deviation_score(std_dev, ideal=0, worst=120):
    """Score 0-100 where lower std_dev is better."""
    if std_dev is None:
        return None
    if std_dev <= ideal:
        return 100.0
    if std_dev >= worst:
        return 0.0
    return round(100.0 * (1.0 - (std_dev - ideal) / (worst - ideal)), 1)


def _in_range_score(value, low, high, buffer=0.1):
    """Score 0-100 for value within range. 100 if in range, drops outside. [F-13]"""
    if value is None:
        return None
    if low <= value <= high:
        return 100.0
    range_span = max(high - low, 1)  # avoid division by zero
    if value < low:
        dist = (low - value) / (range_span * buffer)
        return _clamp(100.0 - dist * 100)
    dist = (value - high) / (range_span * buffer)
    return _clamp(100.0 - dist * 100)


def _trend_score(values, higher_is_better=True):
    """Score 0-100 based on linear trend direction."""
    if not values or len(values) < 3:
        return None
    n = len(values)
    x_mean = (n - 1) / 2.0
    y_mean = sum(values) / n
    num = sum((i - x_mean) * (v - y_mean) for i, v in enumerate(values))
    den = sum((i - x_mean) ** 2 for i in range(n))
    if den == 0:
        return 50.0
    slope = num / den
    if y_mean == 0:
        rel_slope = slope
    else:
        rel_slope = slope / abs(y_mean)
    if higher_is_better:
        score = 50.0 + rel_slope * 500
    else:
        score = 50.0 - rel_slope * 500
    return round(_clamp(score), 1)


def get_tier(level: int, config: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Get tier info for a given level."""
    tiers = (config or {}).get("tiers", _DEFAULT_TIERS)
    for tier in tiers:
        if tier["min_level"] <= level <= tier["max_level"]:
            return tier
    return tiers[-1] if level > 80 else tiers[0]


# #6293 amendment (owner ruling 2026-11-26): the net value a MEASURED day's raw score earns, signed. Bands are net of the
# old daily decay (the zero-point stays "a decent day": raw 40-59 nets 0). XP itself only ever credits the positive part.
DEFAULT_XP_BANDS = [
    {"min_raw_score": 80, "xp": 2},
    {"min_raw_score": 60, "xp": 1},
    {"min_raw_score": 40, "xp": 0},
    {"min_raw_score": 20, "xp": -1},
    {"min_raw_score": 0, "xp": -2},
]


def xp_day_verdict(raw_score, config):
    """The signed net value of a MEASURED day (#6293 amendment): the band's ``xp`` less any legacy ``daily_xp_decay``.

    The decay is retired (owner ruling 2026-11-26: inactivity, missing data or rest must not generate punitive character
    mechanics). A stale config that still carries the old gross bands (+3..-1) with ``daily_xp_decay: 1`` yields the same
    verdict as the net bands config v1.7.0 carries with no decay, so the two cannot disagree. The verdict is never
    charged to XP: a low measured day earns zero (``_compute_xp``); its negative part only drains the demotion shield
    (``xp_shield_delta``), so a level can still fall on sustained MEASURED evidence."""
    bands = config.get("xp_bands", DEFAULT_XP_BANDS)
    offset = (config.get("leveling", {}) or {}).get("daily_xp_decay", 0) or 0
    earned = bands[-1]["xp"] if bands else 0
    for band in bands:
        if raw_score >= band["min_raw_score"]:
            earned = band["xp"]
            break
    return earned - offset


def _compute_xp(raw_score, previous_xp, config, day_number=None, previous_debt=0, bonus_xp=0):
    """A measured day's XP. Returns (xp_earned, xp_delta, new_xp_total, new_xp_debt). [F-02, #913, #6293]

    #6293 amendment (owner ruling 2026-11-26, "Inactivity, missing journals or appropriate rest should not automatically
    imply psychological deterioration or generate punitive character mechanics"): XP never falls. There is no daily
    decay, no negative balance and no debt: a genuinely low measured day earns zero. ``xp_earned`` is the positive part
    of ``xp_day_verdict``; ``xp_delta`` adds a completed challenge's ``bonus_xp`` (#961). ``new_xp_debt`` is always 0 —
    the field stays in the record's shape, retired. ``previous_debt`` (a pre-amendment record's) is forgiven, never
    collected; ``day_number`` is accepted for old callers and unused (the grace period scaled the retired decay)."""
    earned = max(0, xp_day_verdict(raw_score, config))
    xp_delta = earned + max(0, bonus_xp or 0)
    return earned, xp_delta, (previous_xp or 0) + xp_delta, 0


def pillar_xp_transition(raw_score, prev_xp, prev_debt, bonus_xp, xp_hold, config, day_number=None):
    """The ONE pillar-day XP transition rule (#964 hold semantics, #6293 no debt).

    Extracted from compute_character_sheet so the #1373 progression-receipt
    replay exercises the IDENTICAL code path the nightly compute ran — never a
    reimplementation that could drift. Returns (xp_earned, xp_delta, new_xp,
    new_debt); new_debt is always 0 (#6293).

    xp_hold=True (coverage below the floor, or not instrumented at all): the
    day carries no XP judgment — but a completed challenge still credits (#961)."""
    if xp_hold:
        bonus = max(0, bonus_xp or 0)
        return 0, bonus, (prev_xp or 0) + bonus, 0
    return _compute_xp(raw_score, prev_xp, config, day_number=day_number, previous_debt=prev_debt, bonus_xp=bonus_xp)


def xp_shield_delta(raw_score, xp_hold, bonus_xp, config):
    """How far today moves the level-down shield (``xp_buffer``, #954), #6293 amendment.

    The shield used to roll with the XP total; XP can no longer fall, so a shield rolled from it would only ever fill and
    once past the threshold block every demotion for good. It rolls instead with the day's signed MEASURED verdict
    (``xp_day_verdict``) plus any challenge bonus: a held day (no signal) moves it only by the bonus, a measured low day
    drains it, exactly as the old XP drain did on a measured day. Silence never drains it."""
    bonus = max(0, bonus_xp or 0)
    if xp_hold or raw_score is None:
        return bonus
    return xp_day_verdict(raw_score, config) + bonus


def _roll_xp_buffer(prev_buffer, prev_xp, new_xp, xp_per_level, buffer_cap=None):
    """Roll the level-down XP buffer forward one day. [F-02, #954]

    The old buffer was ``xp_total % xp_per_level`` — a modulo that WRAPS UPWARD
    as XP declines: losing XP across a 100-boundary (205 → 199) re-armed
    near-maximum demotion immunity (buffer 5 → 99), so a crashed pillar with
    lucky lifetime XP fell 30→28 instead of 30→18 over 60 days. The buffer is
    now explicit state, monotone in the day's XP change: it FILLS by XP gained
    and DRAINS by XP lost, floored at 0 — a decline can only ever deplete it.
    ``prev_buffer=None`` (state stored before this fix, or the first day of a
    cycle) seeds from the legacy within-level remainder of the PREVIOUS total,
    the last honest reading before the wrap.

    #958/ADR-134 sizing: the fill caps at ``leveling.xp_buffer_cap`` (default
    one level's worth for legacy configs). With the v2 XP economy any sustained
    good stretch pins an uncapped buffer at 100, which — against the ≥20 gate
    and a −1..−2/day bleed — silently granted 40+ days of demotion immunity.
    The cap bounds the shield to the anti-flip-flop scale it was meant for
    (cap 40 ≈ 10–20 days), and a confirmed dark stretch bypasses the gate
    entirely (see evaluate_level_changes).
    """
    if xp_per_level <= 0:
        return 0
    cap = float(buffer_cap) if buffer_cap else float(xp_per_level)
    if prev_buffer is None:
        prev_buffer = min((prev_xp or 0) % xp_per_level, cap)
    return round(max(0.0, min(float(prev_buffer) + (float(new_xp) - float(prev_xp or 0)), cap)), 2)


# ==============================================================================
# PILLAR RAW SCORE COMPUTATIONS
# ==============================================================================


def compute_sleep_raw(data: dict[str, Any], config: dict[str, Any]) -> tuple[float, dict[str, Any]]:
    """Compute Sleep pillar raw_score (0-100)."""
    pillar_cfg = config.get("pillars", {}).get("sleep", {})
    components = pillar_cfg.get("components", {})

    sleep = data.get("sleep") or {}
    scores = {}

    # Duration vs target
    dur_cfg = components.get("duration_vs_target", {})
    target_hrs = dur_cfg.get("target_hours", 7.5)
    sleep_hrs = _safe_float(sleep, "sleep_duration_hours") or _safe_float(sleep, "total_sleep_seconds")
    if sleep_hrs is not None and sleep_hrs > 24:
        sleep_hrs = sleep_hrs / 3600
    scores["duration_vs_target"] = _pct_of_target(sleep_hrs, target_hrs, 1.15) if sleep_hrs else None

    # Efficiency — v1.2.0: include the field names the Whoop v2 ingestion actually
    # writes (sleep_performance_percentage / sleep_efficiency_percentage). The old
    # names left this component permanently None → sleep stuck below the coverage
    # floor despite full data.
    eff = (
        _safe_float(sleep, "sleep_performance")
        or _safe_float(sleep, "sleep_performance_percentage")
        or _safe_float(sleep, "sleep_efficiency_pct")
        or _safe_float(sleep, "sleep_efficiency_percentage")
        or _safe_float(sleep, "sleep_quality_score")
    )
    scores["efficiency"] = _clamp(eff) if eff is not None else None

    # Deep sleep %
    deep_cfg = components.get("deep_sleep_pct", {})
    target_deep = deep_cfg.get("target_pct", 0.15)
    deep_pct = _safe_float(sleep, "deep_sleep_pct")
    if deep_pct is None:
        deep_s = _safe_float(sleep, "deep_sleep_seconds")
        total_s = _safe_float(sleep, "total_sleep_seconds")
        if deep_s and total_s and total_s > 0:
            deep_pct = deep_s / total_s
    if deep_pct is None:  # v1.2.0: Whoop v2 stores hours (slow-wave = deep)
        deep_h = _safe_float(sleep, "slow_wave_sleep_hours")
        total_h = _safe_float(sleep, "sleep_duration_hours")
        if deep_h and total_h and total_h > 0:
            deep_pct = deep_h / total_h
    if deep_pct is not None:
        if deep_pct > 1:
            deep_pct = deep_pct / 100
        scores["deep_sleep_pct"] = _clamp(round((deep_pct / target_deep) * 100, 1))
    else:
        scores["deep_sleep_pct"] = None

    # REM %
    rem_cfg = components.get("rem_pct", {})
    target_rem = rem_cfg.get("target_pct", 0.20)
    rem_pct = _safe_float(sleep, "rem_sleep_pct")
    if rem_pct is None:
        rem_s = _safe_float(sleep, "rem_sleep_seconds")
        total_s = _safe_float(sleep, "total_sleep_seconds")
        if rem_s and total_s and total_s > 0:
            rem_pct = rem_s / total_s
    if rem_pct is None:  # v1.2.0: Whoop v2 stores hours
        rem_h = _safe_float(sleep, "rem_sleep_hours")
        total_h = _safe_float(sleep, "sleep_duration_hours")
        if rem_h and total_h and total_h > 0:
            rem_pct = rem_h / total_h
    if rem_pct is not None:
        if rem_pct > 1:
            rem_pct = rem_pct / 100
        scores["rem_pct"] = _clamp(round((rem_pct / target_rem) * 100, 1))
    else:
        scores["rem_pct"] = None

    # Onset consistency (std dev of sleep_start over 14d)
    sleep_14d = data.get("sleep_14d", [])
    onset_minutes = []
    for s in sleep_14d:
        start = s.get("sleep_start") or s.get("start")
        if start:
            try:
                if isinstance(start, str) and "T" in start:
                    dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
                    mins = dt.hour * 60 + dt.minute
                    if mins < 720:
                        mins += 1440
                    onset_minutes.append(mins)
                elif isinstance(start, (int, float)):
                    onset_minutes.append(float(start))
            except Exception:
                pass

    if len(onset_minutes) >= 3:
        std = statistics.stdev(onset_minutes)
        scores["onset_consistency"] = _deviation_score(std, ideal=0, worst=120)
    else:
        scores["onset_consistency"] = None

    return _weighted_pillar_score(scores, components)


# #6293 final amendments (owner ruling 2026-11-26, "Finish the four outstanding scoring-method amendments"). Each is ONE
# module switch, default on, so a method ladder (scripts/recompute_character_private.py) can turn exactly that behaviour
# off to replay the step before it — never a second implementation.
PLANNED_REST_PRORATES = True  # planned_rest: a recorded planned pause (sick / travel) leaves Movement's count windows
LAB_AGE_TAPERS_WEIGHT = True  # lab_ageing: an ageing lab result loses WEIGHT (evidence), never score
REST_DAY_COMPLETENESS = True  # rest_day_completeness: a day with no activity anywhere does not expect a Strava row
MOOD_NOT_OBSERVED = True  # mood_label_presence: logging silence reads "unavailable", never "dormant"/"fading"

# The Movement components that count sessions / days / minutes / kinds over the trailing 7-day window.
MOVEMENT_WINDOW_COMPONENTS = ("training_frequency", "zone2_adequacy", "movement_diversity", "strength_sessions")
MOVEMENT_WINDOW_DAYS = 7


def planned_rest_in_window(data: dict[str, Any]) -> int:
    """#6293 planned_rest: how many of the 7 days ending ``data["date"]`` are a recorded planned pause.

    ``data["planned_rest_days_7d"]`` is the list of dates the caller found with a sick-day record (``SOURCE#sick_days``,
    not cleared) or a travel log (``SOURCE#travel``) — exactly the set ``engagement_core`` excuses as a planned pause.
    0 when the switch is off, the key is absent, or the date is unparseable."""
    if not PLANNED_REST_PRORATES:
        return 0
    days = data.get("planned_rest_days_7d") or ()
    try:
        end = datetime.strptime(str(data.get("date"))[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return 0
    window = {(end - timedelta(days=i)).isoformat() for i in range(MOVEMENT_WINDOW_DAYS)}
    return len({str(d)[:10] for d in days} & window)


def data_completeness_pct(present: dict[str, Any], activity_elsewhere: bool) -> Optional[float]:
    """The day's data completeness (0-100) from ``present`` — {source: arrived?} for the sources the caller counts.

    #6293 rest_day_completeness (owner ruling 2026-11-26): a day with no activity is not missing data. The ``strava``
    row is expected only when another source shows a session that day (``activity_elsewhere``: Hevy, Whoop or the
    Apple Watch, by ``training.session_count``); on a day no source shows activity it leaves the denominator. A Strava
    row that did arrive always counts. With the switch off: the pre-amendment rule, every source always expected."""
    expected = [s for s in present if not (REST_DAY_COMPLETENESS and s == "strava" and not present.get(s) and not activity_elsewhere)]
    return round(sum(1 for s in expected if present.get(s)) / len(expected) * 100, 1) if expected else None


def compute_movement_raw(data: dict[str, Any], config: dict[str, Any]) -> tuple[float, dict[str, Any]]:
    """Compute Movement pillar raw_score (0-100).

    #6293 planned_rest (owner ruling 2026-11-26, "appropriate rest should not ... generate punitive character
    mechanics"): the four window components' targets are prorated to the days of the window that were NOT a recorded
    planned pause (``planned_rest_in_window``); a window made entirely of planned rest leaves them unknown. A session done
    on a planned-rest day still counts. Unplanned inactivity is still a measured zero. When any planned-rest day falls in
    the window, ``details["_planned_rest"]`` records the count and the pre-proration raw and details, so a reader that
    may not use the (owner-only) sick/travel record — the public method — restores the day exactly."""
    rest_days = planned_rest_in_window(data)
    if not rest_days:
        return _movement_scored(data, config, 1.0)
    raw, details = _movement_scored(data, config, (MOVEMENT_WINDOW_DAYS - rest_days) / MOVEMENT_WINDOW_DAYS)
    pre_raw, pre_details = _movement_scored(data, config, 1.0)
    details["_planned_rest"] = {
        "days": rest_days,
        "pre_rest_raw": pre_raw,
        "pre_rest_raw_unblended": pre_details.get("_raw_unblended"),
        "pre_rest_details": pre_details,
    }
    return raw, details


def _movement_scored(data: dict[str, Any], config: dict[str, Any], expect: float) -> tuple[float, dict[str, Any]]:
    """Movement's (raw, details) with the window components' targets scaled by ``expect`` (1.0 = the full week; 0 = a
    week of planned rest: those components are unknown)."""
    pillar_cfg = config.get("pillars", {}).get("movement", {})
    components = pillar_cfg.get("components", {})
    scores = {}

    # Training frequency (sessions/week) — #5387: THE session count over the week's Strava rows and the
    # Hevy sessions that anchor them: one gym visit is one session (never Hevy's push + the ride inside it)
    strava_7d = data.get("strava_7d", [])
    week = session_count.count(strava=strava_7d, hevy=data.get("hevy_7d"))
    freq_target = components.get("training_frequency", {}).get("target_sessions_week", 5) * expect
    scores["training_frequency"] = _pct_of_target(week["sessions"], freq_target, 1.4) if expect > 0 else None

    # Zone 2 adequacy
    z2_target = components.get("zone2_adequacy", {}).get("target_minutes", 150) * expect
    z2_minutes = character_zone2.zone2_minutes_7d(data)  # #5389: THE Zone 2 computation
    scores["zone2_adequacy"] = _pct_of_target(z2_minutes, z2_target, 1.3) if expect > 0 else None

    # Training load balance (TSB)
    tsb = data.get("tsb")
    if tsb is not None and isinstance(tsb, dict):
        tsb_val = _safe_float(tsb, "tsb") or _safe_float(tsb, "value")
    elif isinstance(tsb, (int, float)):
        tsb_val = float(tsb)
    else:
        tsb_val = None
    if tsb_val is not None:
        scores["training_load_balance"] = _in_range_score(tsb_val, -10, 25, buffer=0.5)
    else:
        scores["training_load_balance"] = None

    # Progressive overload (CTL trend over 42d)
    strava_42d = data.get("strava_42d", [])
    if len(strava_42d) >= 7:
        ctl_vals = []
        for day in strava_42d:
            ctl = _safe_float(day, "training_load") or _safe_float(day, "ctl")
            if ctl is not None:
                ctl_vals.append(ctl)
        scores["progressive_overload"] = _trend_score(ctl_vals, higher_is_better=True) if len(ctl_vals) >= 7 else None
    else:
        scores["progressive_overload"] = None

    # Movement diversity — the kinds among the week's counted parts (#5387: a gym visit's lift, ride and
    # mobility block are three kinds; an echo of one of them is not a fourth)
    kinds = {str(k).lower() for k in week["by_sport"]}
    diversity_target = components.get("movement_diversity", {}).get("target_types", 4) * expect
    scores["movement_diversity"] = _pct_of_target(len(kinds), diversity_target, 1.5) if expect > 0 else None

    # Daily steps
    # #4630: the day's steps through the ONE resolver (registry METRIC_TRUTH facet).
    steps = resolve_steps({"whoop": data.get("whoop"), "apple_health": data.get("apple"), "garmin": data.get("garmin")}).value
    sc = components.get("daily_steps", {})  # #5056: target = charter floor, perfect_at = charter target (personal_baselines overlay)
    scores["daily_steps"] = _pct_of_target(steps, sc.get("target"), personal_baselines.perfect_ratio(sc, 1.5)) if steps else None

    # Strength sessions (#965/ADR-134 amendment): distinct hevy workout DAYS in
    # the trailing 7 — days, never sets/volume/tonnage, so logging junk volume
    # can't buy score (one honest session per day is all that counts). Hevy is
    # a primary cycle-5 instrument; before this a heavy lifting week read as
    # movement absence (the pillar was Strava-only). Behavioral per ADR-104
    # (matches the source registry's classing of hevy): unlogged = didn't lift.
    if "strength_sessions" in components:
        strength_days = data.get("hevy_workout_days_7d")
        strength_target = components.get("strength_sessions", {}).get("target_days_week", 3)
        # perfect at target+1 days (4/3 for the default target): a fourth
        # session maxes the component; more days add nothing (cap, anti-gaming)
        perfect = (strength_target + 1) / strength_target if strength_target else 1.0
        if strength_days is None or expect <= 0:
            scores["strength_sessions"] = None
        else:
            scores["strength_sessions"] = _pct_of_target(len(strength_days), strength_target * expect, perfect)

    return _weighted_pillar_score(scores, components)


def _body_comp_score(current_weight, config):
    """Two-phase body composition scoring: sigmoid during loss, band during maintenance. [F-04]"""
    baseline = config.get("baseline", {})
    start = baseline.get("start_weight_lbs", EXPERIMENT_BASELINE_WEIGHT_LBS)
    goal = baseline.get("goal_weight_lbs", 185)
    maintenance_band = baseline.get("maintenance_band_lbs", 3)
    phase = baseline.get("weight_phase", "loss")

    if current_weight is None:
        return None

    if phase == "maintenance":
        deviation = abs(current_weight - goal)
        if deviation <= maintenance_band:
            return 100.0
        penalty_range = 20.0 - maintenance_band
        if penalty_range <= 0:
            return 0.0
        score = 100.0 - ((deviation - maintenance_band) / penalty_range) * 100
        return round(_clamp(score), 1)

    # Loss phase: sigmoid curve
    if start == goal:
        return None
    progress = (start - current_weight) / (start - goal)
    progress = max(0, min(1.2, progress))
    # Sigmoid: steeper in middle, rewards early momentum
    score = 100 / (1 + math.exp(-8 * (progress - 0.5)))
    return round(_clamp(score), 1)


def compute_nutrition_raw(data: dict[str, Any], config: dict[str, Any]) -> tuple[float, dict[str, Any]]:
    """Compute Nutrition pillar raw_score (0-100)."""
    pillar_cfg = config.get("pillars", {}).get("nutrition", {})
    components = pillar_cfg.get("components", {})
    scores = {}

    mf = data.get("macrofactor") or {}
    from health.nutrition_logging import complete_logs, is_incomplete  # noqa: PLC0415 — the ONE complete-day definition (#6401)

    # A summary-only stub (no diary entries) is not intake: score it as a missing day — calories and protein absent —
    # never its stub totals as eaten (acceptance review 2026-11-02: 80 kcal / 15 g scored Nutrition 8 as real intake).
    if is_incomplete(mf):  # #6401: nor is a partly imported row (a breakfast-only export day)
        mf = {}

    # Calorie adherence
    # #4580 B-22: the row's macro names come from common.macrofactor_fields (SCHEMA.md § macrofactor) —
    # this read spelled `calories`/`protein`, names a v1 row never carries, so every logged day scored
    # ABSENT. #5095: the reference is the ONE calorie target (health.calorie_target). The row's MacroFactor-app
    # target is read by its STORED name (`target_calories_kcal` — this read spelled `target_calories`, a name the
    # row never carries) and only as a drift signal: scoring against it would be a second target.
    cals = macro_value(mf, "calories")
    cal_target = target_kcal(data.get("date"))
    app_target = app_target_kcal(mf)
    if app_target and cal_target and abs(app_target - cal_target) > 50:
        logger.warning("[character_engine] MacroFactor app target %.0f kcal != platform target %d kcal (#5095)", app_target, cal_target)
    if cals is not None and cal_target and cal_target > 0:
        deviation = abs(cals - cal_target) / cal_target
        scores["calorie_adherence"] = _clamp(round(100 - (deviation / 0.20) * 100, 1))
    else:
        scores["calorie_adherence"] = None

    # Protein total
    protein = macro_value(mf, "protein")
    # #1898: the fallback is a PLAN LITERAL and must track the sealed pre-registration
    # (170 g floor for cycle 11), not the wiped pilot cycle's 190. A stale default here
    # is the same drift class as the config copies — worse, it only bites when the config
    # key is missing, so it fails silently. tests/test_plan_literal_reconciliation.py
    # pins this against the sealed prereg artifact.
    protein_target = components.get("protein_total", {}).get("target_grams", 170)
    scores["protein_total"] = _pct_of_target(protein, protein_target, 1.2)

    # Protein distribution — #4580 B-22: a v1 row has no `meals` list; the ingest's own meal grouping stores the count
    # #5214: ONE feeding definition — the protein engine's (charter nutrition.protein.feeding_threshold_g, merged by
    # feeding_merge_minutes), read via protein_engine. No per-meal gram default here; an untimed day is unknown.
    dist_target = components.get("protein_distribution", {}).get("target_meals", 4)
    scores["protein_distribution"] = _pct_of_target(protein_engine.feedings_at_threshold(mf), dist_target, 1.25)

    # Consistency (14d)
    mf_14d = data.get("macrofactor_14d", [])
    if mf_14d:
        in_range_count = 0
        tracked_count = 0
        # a stub or partial day was not tracked: the 14 days are read through the one window read (#6401),
        # which also drops a diary row no export has reached since its day ended
        for day in complete_logs(mf_14d):
            dc = macro_value(day, "calories")
            dt_target = target_kcal(day.get("date") or data.get("date"))  # #5095: that day's week's target
            if dc is not None and dt_target and dt_target > 0:
                tracked_count += 1
                if abs(dc - dt_target) / dt_target <= 0.10:
                    in_range_count += 1
        scores["consistency"] = round((in_range_count / tracked_count) * 100, 1) if tracked_count >= 3 else None
    else:
        scores["consistency"] = None

    # Body composition progress — sigmoid loss / maintenance band [F-04]
    scores["body_composition_progress"] = _body_comp_score(data.get("latest_weight"), config)

    return _weighted_pillar_score(scores, components)


def compute_metabolic_raw(data: dict[str, Any], config: dict[str, Any]) -> tuple[float, dict[str, Any]]:
    """Compute Metabolic Health pillar raw_score (0-100)."""
    pillar_cfg = config.get("pillars", {}).get("metabolic", {})
    components = pillar_cfg.get("components", {})
    scores = {}

    # Body fat trajectory: REMOVED (#486/B-3) — at removal (2026-07-04) 0/1198 withings records carried body_fat_pct/
    # fat_mass_pct, so it could never score and structurally capped metabolic coverage at 0.75. The "weight-only scale"
    # premise behind that expired 2026-08-16 (#3417): full scans (handles held) now write composition, but only on
    # full-scan days — behavioral/sparse (n=2 as of 2026-09-01), like `dexa` far too sparse for a 30-day trend. Removal
    # stands by recorded decision (ADR-154 amendment, 2026-09-01); the component is gone from character_sheet.json too.

    # CGM glucose control
    apple = data.get("apple") or {}
    tir = _safe_float(apple, "blood_glucose_time_in_range_pct")
    if tir is not None:
        scores["cgm_glucose_control"] = _clamp(tir)
    else:
        avg_glucose = _safe_float(apple, "glucose_avg") or _safe_float(apple, "blood_glucose_avg")
        scores["cgm_glucose_control"] = _in_range_score(avg_glucose, 70, 110, buffer=0.5) if avg_glucose else None

    # Lab biomarkers (with decay)
    labs_latest = data.get("labs_latest") or {}
    # #2811 — the DEFAULT is the defect: it decided the lab-DECAY reference day, in UTC.
    compute_date = data.get("date", pacific_today())
    scores["lab_biomarkers"] = _compute_lab_score(labs_latest, compute_date, components.get("lab_biomarkers", {}))
    # #6293 lab_ageing: an ageing result keeps its score and loses WEIGHT — the aged share of the evidence is unknown
    # (still in the coverage denominator, out of the sum), never a decline. Past the horizon the score is None.
    factor = lab_evidence_factor(labs_latest, compute_date) if LAB_AGE_TAPERS_WEIGHT else None
    if factor is not None and isinstance(components.get("lab_biomarkers"), dict) and scores["lab_biomarkers"] is not None:
        components = dict(components, lab_biomarkers=dict(components["lab_biomarkers"], evidence_weight=factor))

    # Blood pressure
    bp = data.get("bp_data") or {}
    bp_sys = _safe_float(bp, "systolic")
    bp_dia = _safe_float(bp, "diastolic")
    if bp_sys is not None and bp_dia is not None:
        sys_score = _in_range_score(bp_sys, 90, 120, buffer=0.3)
        dia_score = _in_range_score(bp_dia, 60, 80, buffer=0.3)
        scores["blood_pressure"] = round((sys_score + dia_score) / 2, 1)
    else:
        scores["blood_pressure"] = None

    # Resting heart rate
    whoop = data.get("whoop") or data.get("sleep") or {}
    rhr = _safe_float(whoop, "resting_heart_rate")
    scores["resting_heart_rate"] = _in_range_score(rhr, 40, 65, buffer=0.4) if rhr else None

    return _weighted_pillar_score(scores, components)


def _lab_days_since(labs, compute_date):
    """Days between the lab draw and the scored day (floored at 0), or None when either date is unreadable."""
    if not labs:
        return None
    lab_date_str = labs.get("date") or labs.get("draw_date")
    if not lab_date_str:
        return None
    try:
        lab_date = datetime.strptime(lab_date_str[:10], "%Y-%m-%d").date()
        comp_date = datetime.strptime(compute_date[:10], "%Y-%m-%d").date()
    except Exception:
        return None
    return max(0, (comp_date - lab_date).days)


def _lab_age_factor(days_since):
    """The existing [F-07] ageing curve: 1.0 for 30d, to 0.5 at 90d, to 0.0 at 180d (the validity horizon)."""
    if days_since <= 30:
        return 1.0
    if days_since <= 90:
        return 1.0 - 0.5 * ((days_since - 30) / 60)
    if days_since <= 180:
        return 0.5 - 0.5 * ((days_since - 90) / 90)
    return 0.0


def lab_evidence_factor(labs, compute_date):
    """#6293 lab_ageing: the share of the lab component's weight a result of this age still carries (the [F-07] curve),
    or None when there is no dated result."""
    days_since = _lab_days_since(labs, compute_date)
    return None if days_since is None else round(_lab_age_factor(days_since), 4)


def _compute_lab_score(labs, compute_date, lab_cfg):
    """Lab biomarker composite score. #6293 lab_ageing (``LAB_AGE_TAPERS_WEIGHT``): the score is the markers' own; age
    tapers the component's WEIGHT instead (``lab_evidence_factor``), and past the horizon the score is None (unknown).
    With the switch off: the pre-amendment rule, the score multiplied toward 0 by age."""
    days_since = _lab_days_since(labs, compute_date)
    if days_since is None:
        return None
    decay = _lab_age_factor(days_since)
    if LAB_AGE_TAPERS_WEIGHT and decay <= 0:
        return None  # past the validity horizon: no evidence, not a zero

    markers = {
        "apob": {"ideal_low": 40, "ideal_high": 90},
        "hba1c": {"ideal_low": 4.0, "ideal_high": 5.4},
        "fasting_glucose": {"ideal_low": 70, "ideal_high": 100},
        "ldl": {"ideal_low": 50, "ideal_high": 100},
        "hdl": {"ideal_low": 50, "ideal_high": 100},
        "triglycerides": {"ideal_low": 30, "ideal_high": 100},
    }
    marker_scores = []
    for marker, ranges in markers.items():
        val = _safe_float(labs, marker)
        if val is not None:
            marker_scores.append(_in_range_score(val, ranges["ideal_low"], ranges["ideal_high"], buffer=0.4))
    if not marker_scores:
        return None
    if LAB_AGE_TAPERS_WEIGHT:
        return round(sum(marker_scores) / len(marker_scores), 1)
    return round(sum(marker_scores) / len(marker_scores) * decay, 1)


def compute_mind_raw(data: dict[str, Any], config: dict[str, Any]) -> tuple[float, dict[str, Any]]:
    """Compute Mind pillar raw_score (0-100)."""
    pillar_cfg = config.get("pillars", {}).get("mind", {})
    components = pillar_cfg.get("components", {})
    scores = {}

    hs = data.get("habit_scores") or {}

    # #5124: once the core-12 calculation set is armed, its day (`core_pct`, done over KNOWN core habits, written
    # by health.core_habits.habit_scores_fields) IS the habit compliance: it fills BOTH habit components, so the
    # pillar's habit weight is the core set's and no tier share is read — every other habit is retained and
    # tracked, not scored. (Not None for t1: a behavioral component with no value scores 0 at full weight, ADR-104.)
    core_set = hs.get("scoring_method") == "core_set_v1"

    # T0 habit compliance (the core set's share when armed)
    t0_pct = _safe_float(hs, "core_pct") if core_set else _safe_float(hs, "tier0_pct")
    if t0_pct is not None:
        scores["t0_habit_compliance"] = round(t0_pct * 100, 1) if t0_pct <= 1 else _clamp(t0_pct)
    else:
        scores["t0_habit_compliance"] = None

    # T1 habit compliance. #6293 v1.12.0: a TIER-WEIGHTED habit record's tier-1 share counts the Morning and Evening
    # Journal habits, and the record stores only the share, so the journal ticks cannot be taken back out of it. On such
    # a day t1 is not computed — out of the sum AND the coverage, never a zero — so ticking a journal habit cannot move
    # Mind. The core-12 set holds no journal habit and fills t1 as before; a day with no habit record at all keeps the
    # two-state rule (both habit components absent, scored 0).
    if core_set or not hs:
        t1_pct = _safe_float(hs, "core_pct") if core_set else None
        if t1_pct is not None:
            scores["t1_habit_compliance"] = round(t1_pct * 100, 1) if t1_pct <= 1 else _clamp(t1_pct)
        else:
            scores["t1_habit_compliance"] = None

    # #6293 (owner ruling 2026-11-26): journaling FREQUENCY is not psychological progress — `journal_consistency`
    # (entries in 14 days / 14) is no longer computed, so it is in neither the sum nor the coverage, and a day without
    # a journal entry is unknown, never a zero.

    # State of Mind valence — HAE writes the daily aggregate as som_avg_valence
    # (-1..+1) on the apple_health record; legacy field names kept as a fallback.
    som = data.get("state_of_mind") or {}
    som_valence = _safe_float(som, "som_avg_valence")
    if som_valence is not None:
        # HealthKit valence is -1..+1 → map to 0..100.
        scores["state_of_mind_valence"] = _clamp(round((som_valence + 1) / 2 * 100, 1))
    else:
        valence = _safe_float(som, "valence") or _safe_float(som, "average_valence")
        if valence is not None:
            if -5 <= valence <= 5:
                scores["state_of_mind_valence"] = _clamp(round((valence + 3) / 6 * 100, 1))
            elif 1 <= valence <= 7:
                scores["state_of_mind_valence"] = _clamp(round((valence - 1) / 6 * 100, 1))
            else:
                scores["state_of_mind_valence"] = _clamp(valence)
        else:
            scores["state_of_mind_valence"] = None

    # Stress management (#5129): the stress Matthew REPORTED that evening (the #5106 check-in), not
    # Whoop recovery — recovery is a physiology proxy and was scoring a good night's sleep as calm.
    # No check-in that evening is "unavailable" (None), never a stand-in from another source.
    scores["stress_management"] = character_privacy.stress_management_score(data.get("evening_checkin"))

    # Vice control — logarithmic curve [F-12]
    vice_streaks = data.get("vice_streaks") or {}
    if vice_streaks:
        streaks = [v for v in vice_streaks.values() if isinstance(v, (int, float))]
        if streaks:
            avg_streak = sum(streaks) / len(streaks)
            # Log curve: day 7 ≈ 58, day 14 ≈ 77, day 30 = 100
            scores["vice_control"] = _clamp(round(100 * math.log(1 + avg_streak) / math.log(31), 1))
        else:
            scores["vice_control"] = None
    else:
        scores["vice_control"] = None

    # Reading practice (#965/ADR-134 amendment): distinct reading-session DAYS
    # in the trailing 7 (ADR-097 sessions via GSI2), against a 4-day/week
    # target — days, never minutes/pages, so marathon-logging one book can't
    # buy a week of score. Behavioral per ADR-104: sessions are manual logs,
    # an unlogged session didn't happen.
    if "reading_practice" in components:
        reading_days = data.get("reading_session_days_7d")
        reading_target = components.get("reading_practice", {}).get("target_days_week", 4)
        scores["reading_practice"] = _pct_of_target(len(reading_days), reading_target, 1.25) if reading_days is not None else None

    # #6293 (owner ruling 2026-11-26): `values_alignment` — a model's count of values it found in the journal's prose
    # (SOURCE#flourishing) — is no longer scored. The flourishing row stays stored and readable as interpretation.
    return _weighted_pillar_score(scores, components)


def compute_relationships_raw(data: dict[str, Any], config: dict[str, Any]) -> tuple[float, dict[str, Any]]:
    """Relationships — NOT INSTRUMENTED (#6293, owner ruling 2026-11-26: "Relationships should remain uninstrumented
    until a defensible, owner-approved assessment exists").

    Every input it used to read was a model's reading of journal prose: the enrichment's categorical
    `enriched_social_quality` (and the flourishing row's `social_quality_score` projected from it), a keyword match over
    `enriched_themes`, and the model's mood rescaled (a "correlation" that never correlated anything). None is scored.
    The pillar returns the engine's existing no-signal state whatever the day's data or the config's component list
    holds — neutral 50 flagged `_not_instrumented`, XP held, levels frozen, out of the headline mean while it has never
    earned a level (#747/#960/#964). A stale config that still lists the retired components cannot revive them: no
    component is computed here, and `_weighted_pillar_score` only weighs computed components."""
    return _weighted_pillar_score({}, {})


#  Primary pillars whose raw scores feed the derived consistency inputs (#962).
_STREAK_PILLARS = ("sleep", "movement", "nutrition", "metabolic", "mind")


def derive_consistency_inputs(dated_records: list[dict[str, Any]], as_of_date: str) -> dict[str, Any]:
    """#962: derive the two consistency inputs no producer ever set, from
    stored character_sheet records (each carrying ``date`` + ``pillar_*``).

    Returns {"streak_all_above_30th": int|None, "weekend_weekday_ratio": float|None}.

    - streak_all_above_30th — consecutive days ending the day before
      ``as_of_date`` where every instrumented primary pillar's raw_score held
      ≥ 30 (the "no pillar below 30" floor the consistency protocols coach).
      #6293 amendment: a pillar-day with no judgeable evidence (``day_is_held``)
      is skipped, never counted against; a day on which NO pillar was judged —
      or with no stored record — neither extends nor breaks the streak (silence
      is not a floor dropped). The walk covers the records the caller passed.
    - weekend_weekday_ratio — mean composite raw on weekend days / weekday
      days over the trailing 14 records; None below 2 weekend + 4 weekday
      days of data (no ratio from nothing, ADR-105).

    Pure function — the compute lambda calls it with the same 21-day record
    window it already fetches for EMA histories, so no extra reads.
    """
    by_date = {}
    for rec in dated_records or []:
        d = rec.get("date") or (rec.get("sk", "") or "").replace("DATE#", "")
        if d:
            by_date[d[:10]] = rec

    def _day_raws(rec):
        raws = []
        for p in _STREAK_PILLARS:
            pd = rec.get(f"pillar_{p}") or {}
            if day_is_held(pd):
                continue
            raw = pd.get("raw_score")
            if raw is not None:
                try:
                    raws.append(float(raw))
                except (TypeError, ValueError):
                    pass
        return raws

    try:
        as_of = datetime.strptime(as_of_date[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return {"streak_all_above_30th": None, "weekend_weekday_ratio": None}

    # ── streak: walk back day by day from yesterday; a judged sub-30 day breaks, a silent day is skipped (#6293) ──
    streak = 0
    cursor = as_of - timedelta(days=1)
    earliest = min(by_date) if by_date else None
    while earliest is not None and cursor.isoformat() >= earliest:
        rec = by_date.get(cursor.isoformat())
        raws = _day_raws(rec) if rec else []
        cursor -= timedelta(days=1)
        if not raws:
            continue
        if min(raws) < 30:
            break
        streak += 1
        if streak >= 60:  # nothing downstream distinguishes past this; bound the walk
            break

    # ── weekend/weekday composite ratio over the trailing 14 days ──
    weekend: list[float] = []
    weekday: list[float] = []
    for back in range(1, 15):
        d = as_of - timedelta(days=back)
        rec = by_date.get(d.isoformat())
        if not rec:
            continue
        raws = _day_raws(rec)
        if not raws:
            continue
        composite = sum(raws) / len(raws)
        (weekend if d.weekday() >= 5 else weekday).append(composite)

    ratio = None
    if len(weekend) >= 2 and len(weekday) >= 4:
        wk_mean = sum(weekday) / len(weekday)
        if wk_mean > 0:
            ratio = round((sum(weekend) / len(weekend)) / wk_mean, 3)

    return {"streak_all_above_30th": streak if streak > 0 else (0 if by_date else None), "weekend_weekday_ratio": ratio}


def compute_consistency_raw(
    data: dict[str, Any], config: dict[str, Any], other_pillar_raw_scores: dict[str, float]
) -> tuple[float, dict[str, Any]]:
    """Compute Consistency meta-pillar raw_score (0-100)."""
    pillar_cfg = config.get("pillars", {}).get("consistency", {})
    components = pillar_cfg.get("components", {})
    scores = {}

    # Cross-pillar variance
    other_scores = [v for k, v in other_pillar_raw_scores.items() if k != "consistency" and v is not None]
    if len(other_scores) >= 3:
        std = statistics.stdev(other_scores)
        scores["cross_pillar_variance"] = _deviation_score(std, ideal=0, worst=30)
    else:
        scores["cross_pillar_variance"] = None

    # Data completeness. #6293 amendment: a day on which NO expected source arrived is unknown, never a 0% — total
    # silence is the absence of evidence, not evidence of inconsistency (owner ruling 2026-11-26).
    completeness = data.get("data_completeness_pct")
    if completeness is not None:
        scores["data_completeness"] = _clamp(completeness) if float(completeness) > 0 else None
    else:
        expected = ["sleep", "macrofactor", "apple", "habitify", "strava"]
        present = sum(1 for k in expected if data.get(k))
        scores["data_completeness"] = round((present / len(expected)) * 100, 1) if present else None

    # Streak maintenance
    streak = data.get("streak_all_above_30th")
    if streak is not None:
        scores["streak_maintenance"] = _clamp(round((streak / 14) * 100, 1))
    else:
        scores["streak_maintenance"] = None

    # Weekend-weekday stability
    ww_ratio = data.get("weekend_weekday_ratio")
    if ww_ratio is not None:
        scores["weekend_weekday_stability"] = _clamp(round(100 - abs(1.0 - ww_ratio) * 200, 1))
    else:
        scores["weekend_weekday_stability"] = None

    # Task follow-through (#965/ADR-134 amendment): the todoist overdue queue —
    # follow-through is measured by NOT letting due work rot, which task-volume
    # gaming can't improve (creating trivial tasks doesn't clear overdue ones).
    # Measured-class per ADR-104: the todoist record is an automatic daily API
    # pull, so a missing record is an ingestion gap (drops out of the weight
    # sum), never a behavior judgment.
    if "task_follow_through" in components:
        todoist = data.get("todoist")
        if todoist:
            overdue = _safe_float(todoist, "overdue_count")
            scores["task_follow_through"] = _clamp(round(100 - (overdue or 0) * 12.5, 1)) if overdue is not None else None
        else:
            scores["task_follow_through"] = None

    return _weighted_pillar_score(scores, components)


def _weighted_pillar_score(component_scores, components_config):
    """Weighted average with data completeness confidence penalty. [F-01]

    ADR-104, narrowed by #6293 (owner ruling 2026-11-26: missing data must not imply deterioration): only the T0/T1
    habit components (``HABIT_TWO_STATE_COMPONENTS``, flagged ``behavioral``) score 0 at full weight when absent — an
    unlogged habit is a failed habit. Any other component with no input (a reading log, a food log, a lifting log) is
    unknown: it drops out of the weighted sum and lowers the coverage, as a device gap always did.
    """
    weighted_sum = 0.0
    total_weight = 0.0
    max_possible_weight = 0.0
    details = {}
    absent_behaviors = []

    for comp_name, score in component_scores.items():
        comp_cfg = components_config.get(comp_name, {})
        weight = comp_cfg.get("weight", 0) if isinstance(comp_cfg, dict) else comp_cfg
        behavioral = comp_cfg.get("behavioral", False) if isinstance(comp_cfg, dict) else False
        # #5129: an owner-only input is never named, and is held out of sum + coverage unless the
        # config opts in (fail-closed in code) — see health/character_privacy.py.
        owner_only, held_out = character_privacy.component_visibility(comp_name, comp_cfg)
        if owner_only or held_out:
            details[comp_name] = {"score": score, "weight": weight, "owner_only": owner_only, "held_out": held_out}
            if held_out:
                continue
        max_possible_weight += weight
        if score is None and behavioral and weight > 0 and comp_name in HABIT_TWO_STATE_COMPONENTS:
            score = 0.0
            absent_behaviors.append(comp_name)
            details[comp_name] = {"score": 0.0, "weight": weight, "absent": True}
        elif comp_name not in details:
            details[comp_name] = {"score": score, "weight": weight}
        # #1412 (ADR-105 rule 4): surface the target's derivation provenance —
        # personal {method, window_days, n} or the explicit "population prior,
        # n<30" label — wherever the component score is surfaced. Attached by
        # personal_baselines.apply_character_targets; never fabricated here.
        if isinstance(comp_cfg, dict) and isinstance(comp_cfg.get("target_provenance"), dict):
            details[comp_name]["target_provenance"] = comp_cfg["target_provenance"]
        # #6293 lab_ageing: ``evidence_weight`` (0..1, set by the caller for one day) is the share of the weight the
        # evidence still carries — the rest is unknown: in the coverage denominator above, out of the sum.
        ev = comp_cfg.get("evidence_weight") if isinstance(comp_cfg, dict) else None
        if ev is not None and comp_name in details:
            details[comp_name]["evidence_weight"] = ev
        eff = weight * (float(ev) if ev is not None else 1.0)
        if score is not None and eff > 0:
            weighted_sum += score * eff
            total_weight += eff

    details["_absent_behaviors"] = absent_behaviors

    if total_weight == 0:
        details["_confidence"] = 0.0
        details["_data_coverage"] = 0.0
        # #747: zero components had ANY value today — not a bad day for an
        # otherwise-instrumented pillar, but a literal absence of signal. The
        # 50.0 below is a mathematical placeholder (F-09's "true neutral"),
        # never a real reading; callers must not present it as one.
        details["_not_instrumented"] = True
        details["_raw_unblended"] = None  # #957: no measurement exists — nothing for the up-gate to credit
        return 50.0, details  # true neutral when no data [F-09]

    raw_score = weighted_sum / total_weight
    data_coverage = total_weight / max_possible_weight if max_possible_weight > 0 else 0
    confidence_threshold = 0.80  # full confidence at 80%+ data coverage
    confidence = min(1.0, data_coverage / confidence_threshold)

    # Blend toward neutral as confidence drops
    adjusted_score = raw_score * confidence + 50.0 * (1.0 - confidence)

    details["_confidence"] = round(confidence, 3)
    details["_data_coverage"] = round(data_coverage, 3)
    details["_not_instrumented"] = False
    # #957: what the day actually measured, BEFORE the confidence blend pulls
    # thin-data scores toward neutral 50. In total behavioral silence this is
    # exactly 0 (absent behaviors score 0, absent devices drop out) — the blend
    # is uncertainty smoothing for display/EMA, never performance, so it is the
    # unblended value the level-up gate must judge (evaluate_level_changes).
    details["_raw_unblended"] = round(_clamp(raw_score), 1)

    return round(_clamp(adjusted_score), 1), details


# ==============================================================================
# EMA + LEVEL COMPUTATION
# ==============================================================================


def compute_ema_level_score(raw_scores_history: list[float], config: dict[str, Any], pillar_name: Optional[str] = None) -> float:
    """Compute EMA of raw scores. Uses per-pillar lambda if available. [F-03]"""
    leveling = config.get("leveling", {})

    # Per-pillar lambda override
    if pillar_name:
        pillar_cfg = config.get("pillars", {}).get(pillar_name, {})
        lam = pillar_cfg.get("ema_lambda", leveling.get("ema_lambda", 0.85))
    else:
        lam = leveling.get("ema_lambda", 0.85)

    window = leveling.get("ema_window_days", 21)
    recent = raw_scores_history[-window:] if len(raw_scores_history) > window else raw_scores_history
    if not recent:
        return 50.0  # [F-09]

    weights = [lam**i for i in range(len(recent))]
    weights.reverse()

    total = sum(r * w for r, w in zip(recent, weights))
    total_w = sum(weights)
    return round(total / total_w, 1) if total_w > 0 else 50.0


# #913: the deterministic character moods. #6293 mood_label_presence: "unavailable" (the engine's existing word for a
# no-signal state, ``character_public.UNAVAILABLE_NOTE``) replaces "dormant" — silence is not observed, not decline.
# "dormant" stays listed only so a reader can recognise a record stored before the amendment.
MOOD_UNAVAILABLE = "unavailable"
CHARACTER_MOODS = (MOOD_UNAVAILABLE, "fading", "steady", "thriving", "dormant")


def compute_character_mood(
    engagement: Optional[dict[str, Any]],
    pillar_raw_scores: dict[str, float],
    raw_score_histories: dict[str, list[float]],
) -> dict[str, Any]:
    """#913: one deterministic mood — thriving / steady / fading / dormant.

    Pure code, no LLM (ADR-105): f(presence gap, 7d composite raw-score trend,
    presence_class). Returns {"mood", "inputs"} where inputs carries the exact
    numbers the verdict came from.

    Rules, first match wins (#6293 mood_label_presence, ``MOOD_NOT_OBSERVED``):
      fading      — the 7d composite raw trend over JUDGED days (mean of last 3 days minus mean of the 4 before) <= -5:
                    measured values, whatever the presence class
      unavailable — presence_class "dark" or "quiet": logging silence is not observed, never described as decline
      thriving    — actively logging (present/light), trend >= +3, composite >= 55
      steady      — everything else
    With the switch off: the pre-amendment rules (dark ⇒ dormant; quiet or trend <= -5 ⇒ fading).
    """
    presence_class = (engagement or {}).get("presence_class") or "present"
    gap_days = (engagement or {}).get("gap_days")

    # 7d composite raw series: day-wise mean across pillars of the trailing
    # histories (each history already ends with today's raw score when called
    # from compute_character_sheet).
    series = []
    histories = [h for h in (raw_score_histories or {}).values() if h]
    if histories:
        depth = min(7, min(len(h) for h in histories))
        for i in range(-depth, 0):
            vals = [h[i] for h in histories if h[i] is not None]
            if vals:
                series.append(sum(vals) / len(vals))
    trend = None
    if len(series) >= 5:
        recent = series[-3:]
        prior = series[:-3]
        trend = round(sum(recent) / len(recent) - sum(prior) / len(prior), 1)
    composite = None
    scores = [v for v in (pillar_raw_scores or {}).values() if v is not None]
    if scores:
        composite = round(sum(scores) / len(scores), 1)

    if MOOD_NOT_OBSERVED:
        if trend is not None and trend <= -5:
            mood = "fading"
        elif presence_class in ("dark", "quiet"):
            mood = MOOD_UNAVAILABLE
        elif presence_class in ("present", "light") and trend is not None and trend >= 3 and composite is not None and composite >= 55:
            mood = "thriving"
        else:
            mood = "steady"
    elif presence_class == "dark":
        mood = "dormant"
    elif presence_class == "quiet" or (trend is not None and trend <= -5):
        mood = "fading"
    elif presence_class in ("present", "light") and trend is not None and trend >= 3 and composite is not None and composite >= 55:
        mood = "thriving"
    else:
        mood = "steady"

    return {
        "mood": mood,
        "inputs": {
            "presence_class": presence_class,
            "gap_days": gap_days,
            "trend_7d": trend,
            "composite_raw": composite,
        },
    }


def _level_step(delta: float, leveling: dict[str, Any]) -> int:
    """Step size for a level move given the gap between target and current.

    ADR-104: graduated bands (config leveling.level_step_bands) let a pillar
    with a large honest gap converge faster than the old fixed 1/2 step —
    post-reset, levels should differentiate by performance, not march in
    lockstep at one shared pace. Falls back to the v1.1 threshold rule.
    """
    bands = leveling.get("level_step_bands")
    if bands:
        for band in sorted(bands, key=lambda b: -b.get("min_delta", 0)):
            if delta > band.get("min_delta", 0):
                return int(band.get("step", 1))
        return 1
    return 2 if delta > leveling.get("level_step_threshold", 10) else 1


def evaluate_level_changes(
    pillar_name: str,
    current_level_score: float,
    previous_state: dict[str, Any],
    config: dict[str, Any],
    data_coverage: Optional[float] = None,
    raw_score: Optional[float] = None,
    unadjusted_level_score: Optional[float] = None,
    raw_score_unblended: Optional[float] = None,
) -> dict[str, Any]:
    """Level changes with progressive difficulty by tier. [F-15, F-10, F-11, F-02]

    ADR-104 believability rules:
    - a day whose data_coverage is below leveling.level_change_min_coverage
      carries no leveling signal — both streaks hold and no level moves in
      either direction (the confidence blend pulls thin-data scores toward
      neutral 50, which must never be climbable; nor should a pillar crash
      on no information).
    - a level-up additionally requires the day's own raw_score to be at the
      TARGET level: the EMA decides the target, but you climb only on days you
      actually performed at it. This stops a pillar from continuing to level up
      on EMA momentum after the behavior stopped.

      #913 scale fix: the gate used to be ``raw_score >= current_level + 1`` —
      a 0-100 daily score compared against a 1-100 level that is still
      CONVERGING from 1. Early in a cycle the level is small (say 8) purely
      because streak gates are slow, so a crashed raw score of 9 still "beat"
      it and the character climbed 8→13 through 14 days of total logging
      silence. Levels and scores share the 0-100 scale by construction
      (``target_level = round(level_score)``), so the like-for-like rule is
      against the target itself: today's raw performance must be at least the
      score the EMA says the pillar deserves. Strictly tighter than the old
      gate whenever target > current + 1, never looser; a below-target day
      HOLDS the up-streak (it doesn't reset it), so honest climbs still land.

      #954 boost fix: ``current_level_score`` arrives AFTER cross-pillar
      modifiers (F-05), so a standing positive boost (Alignment + Synergy +
      Training Boost = x1.16) pushed the raw-day gate above any achievable
      raw score and froze the boosted pillar forever (steady raw 76 vs a
      boosted target of 89 — day_supports_up never True). The #913 rationale
      is like-for-like — today's RAW performance vs what the EMA of RAW
      scores says the pillar deserves — so callers pass the pre-modifier EMA
      as ``unadjusted_level_score`` and the raw-day gate compares against
      ``min(boosted target, unboosted target)``: boosts still raise the level
      the pillar converges TO, but never demand a raw day nobody can live.
      (min, not the unboosted value outright, so a NEGATIVE modifier keeps
      the previous, looser behavior — the gate never exceeds the target the
      pillar is actually climbing toward.) When the caller doesn't pass it
      (legacy paths), the gate falls back to the boosted target unchanged.

      #957 blend fix: ``raw_score`` arrives AFTER the confidence blend
      (_weighted_pillar_score pulls thin-coverage scores toward neutral 50),
      so total behavioral silence still produced a positive "raw" floor
      (~15.6 for movement: 0 performance at coverage 0.55). Atrophy pins the
      level score at that same blended floor, the EMA converges down to it,
      and after ~15-17 dark days ``round(15.6) >= target 16`` self-satisfied
      every day — a character that never logs anything climbed with level_up
      celebrations while mood read dormant. ADR-104 model decision: a day
      with no behavioral data can never support a level-up, at any horizon.
      Callers therefore pass ``raw_score_unblended`` — the day's measured
      performance BEFORE the blend (weighted_sum/total_weight; exactly 0 in
      silence) — and the up-gate judges THAT. The blend keeps smoothing the
      EMA/display path; it just isn't performance, so it can't buy a climb.
      Legacy callers that don't pass it fall back to the blended raw.

      #6293 amendment (owner ruling 2026-11-26): the #959 dark persistence is retired. A level falls only on the
      sustained MEASURED streak below (and past the XP shield) — never because the presence signal reads dark: silence,
      inactivity or rest alone never lowers a level. A held day (coverage below the floor) holds both streaks.
    """
    leveling = config.get("leveling", {})

    # Progressive streak overrides by tier [F-15]
    tier_overrides = leveling.get("tier_streak_overrides", {})

    prev = previous_state or {"level": 1, "tier": "Foundation", "streak_above": 0, "streak_below": 0, "xp_total": 0}
    current_level = prev.get("level", 1)
    current_tier_info = get_tier(current_level, config)
    current_tier_name = current_tier_info["name"]
    streak_above = prev.get("streak_above", 0)
    streak_below = prev.get("streak_below", 0)
    xp_total = prev.get("xp_total", 0)

    # Look up streak requirements for current tier
    tier_cfg = tier_overrides.get(current_tier_name, {})
    up_streak_needed = tier_cfg.get("up", leveling.get("level_up_streak_days", 5))
    down_streak_needed = tier_cfg.get("down", leveling.get("level_down_streak_days", 7))
    tier_up_streak_needed = tier_cfg.get("tier_boundary_up", leveling.get("tier_up_streak_days", 7))
    tier_down_streak_needed = tier_cfg.get("tier_boundary_down", leveling.get("tier_down_streak_days", 10))

    # XP buffer gate for level-down [F-02]
    # #954: the buffer is explicit state (see _roll_xp_buffer) — trusted from
    # previous_state when present so an XP decline can never re-arm it via the
    # old % wrap; the modulo remains only as the seed for legacy stored state.
    xp_per_level = leveling.get("xp_per_level", DEFAULT_XP_PER_LEVEL)
    xp_buffer_threshold = leveling.get("xp_buffer_threshold", DEFAULT_XP_BUFFER_THRESHOLD)
    xp_buffer = prev.get("xp_buffer")
    if xp_buffer is None:
        xp_buffer = xp_total % xp_per_level if xp_per_level > 0 else 0

    target_level = max(1, min(100, round(current_level_score)))
    events = []

    # ADR-104: no-signal day — insufficient coverage to judge either direction
    min_coverage = leveling.get("level_change_min_coverage", DEFAULT_LEVEL_CHANGE_MIN_COVERAGE)
    coverage_hold = data_coverage is not None and data_coverage < min_coverage

    # ADR-104/#913: the EMA sets the target, but climbing also requires the day
    # itself to have performed AT the target — no up-credit on EMA momentum, and
    # never a comparison against the still-converging (small) current level.
    # round() on both sides: target_level is round(level_score), so the raw
    # side gets the same treatment (raw 86.9 must not lose to its own EMA's 87).
    # #954: the raw-day gate compares against the UNboosted EMA when the caller
    # provides it — cross-pillar boosts raise the target, never the daily bar.
    raw_gate_target = target_level
    if unadjusted_level_score is not None:
        raw_gate_target = min(target_level, max(1, min(100, round(unadjusted_level_score))))
    # #957: judge the day on what it MEASURED, not on the confidence-blended
    # score — in total silence the unblended raw is 0, so no dark day can ever
    # satisfy the up-gate (the blended floor ~15.6 could, once EMA converged).
    gate_raw = raw_score if raw_score_unblended is None else raw_score_unblended
    day_supports_up = gate_raw is None or round(gate_raw) >= raw_gate_target

    if coverage_hold:
        pass  # hold both streaks; levels frozen until real data returns
    elif target_level > current_level and not day_supports_up:
        pass  # target above, but today wasn't lived at that level — hold [ADR-104]
    elif target_level > current_level:
        streak_above += 1
        streak_below = 0
        if streak_above >= up_streak_needed:
            delta = target_level - current_level
            step = _level_step(delta, leveling)
            old_tier = get_tier(current_level, config)["name"]
            new_tier = get_tier(min(current_level + step, 100), config)["name"]
            would_cross_tier = old_tier != new_tier

            if would_cross_tier and streak_above < tier_up_streak_needed:
                pass  # Hold — need longer streak for tier transition
            else:
                old_level = current_level
                current_level = min(current_level + step, 100)
                streak_above = 0
                events.append(
                    {
                        "type": "level_up",
                        "pillar": pillar_name,
                        "old_level": old_level,
                        "new_level": current_level,
                    }
                )
    elif target_level < current_level:
        streak_below += 1
        streak_above = 0
        if streak_below >= down_streak_needed:
            # XP buffer gate: can't lose a level until the shield is depleted (it drains only on measured low days,
            # ``xp_shield_delta``). #6293: the #959 dark bypass is retired.
            if xp_buffer >= xp_buffer_threshold:
                pass  # Buffer absorbs the pressure — hold level
            else:
                delta = current_level - target_level
                step = _level_step(delta, leveling)
                old_tier = get_tier(current_level, config)["name"]
                new_tier = get_tier(max(current_level - step, 1), config)["name"]
                would_cross_tier = old_tier != new_tier

                if would_cross_tier and streak_below < tier_down_streak_needed:
                    pass  # Hold — need longer streak for tier demotion
                else:
                    old_level = current_level
                    current_level = max(current_level - step, 1)
                    streak_below = 0
                    events.append(
                        {
                            "type": "level_down",
                            "pillar": pillar_name,
                            "old_level": old_level,
                            "new_level": current_level,
                        }
                    )
    else:
        # Equal day: hold streaks constant [F-11]
        pass

    # Check tier transitions
    new_tier_info = get_tier(current_level, config)
    new_tier = new_tier_info["name"]
    current_tier = prev.get("tier", "Foundation")
    if new_tier != current_tier:
        etype = "tier_up" if current_level > prev.get("level", 1) else "tier_down"
        events.append(
            {
                "type": etype,
                "pillar": pillar_name,
                "old_tier": current_tier,
                "new_tier": new_tier,
                "old_level": prev.get("level", 1),
                "new_level": current_level,
            }
        )
        current_tier = new_tier

    return {
        "level": current_level,
        "tier": current_tier,
        "tier_emoji": new_tier_info.get("emoji", "🔨"),
        "streak_above": streak_above,
        "streak_below": streak_below,
        "xp_total": xp_total,
        "xp_buffer": xp_buffer,
        "coverage_hold": coverage_hold,
        "events": events,
    }


def pillar_drivers(details: dict[str, Any], top_n: int = 2) -> dict[str, list[str]]:
    """ADR-104: derive a provenance summary from a pillar's component details.

    Returns {"top": [...], "dragging": [...], "absent": [...], "no_data": [...]}
    — the components lifting the pillar, the scored-but-weak ones pulling it
    down, the behaviors that didn't happen, and the measurements with no data.
    Pure function of the details dict; every value is computed, never narrated.
    """
    scored = {}
    no_data = []
    absent = list(details.get("_absent_behaviors", []))
    for name, d in details.items():
        if name.startswith("_") or not isinstance(d, dict) or character_privacy.is_private_detail(d):
            continue  # #5129: an owner-only input never names itself on a published driver list
        weight = d.get("weight") or 0
        if weight <= 0:
            continue
        if d.get("absent"):
            continue  # already in absent_behaviors
        score = d.get("score")
        if score is None:
            no_data.append(name)
        else:
            scored[name] = (float(score), float(weight))

    by_contribution = sorted(scored.items(), key=lambda kv: kv[1][0] * kv[1][1], reverse=True)
    top = [n for n, (s, _w) in by_contribution if s >= 60][:top_n]
    dragging = [n for n, (s, _w) in sorted(scored.items(), key=lambda kv: kv[1][0]) if s < 40][:top_n]
    return {"top": top, "dragging": dragging, "absent": absent, "no_data": no_data}


def character_level_up_drivers(pillar_results: dict[str, Any], top_n: int = 3) -> list[dict[str, Any]]:
    """#1125: the persisted "what drove this" attribution for a character-level
    level-up, computed at EVENT FIRE time from the same day's pillar results.

    Same selection rule as the journey-timeline read-time enrichment
    (web/site_api_vitals.handle_journey_timeline: top-N pillars by raw_score,
    zero/absent scores excluded), so on the day the event fires the persisted
    and reconstructed attributions agree — but the persisted copy survives
    engine re-tuning and record-shape changes, which read-time reconstruction
    does not. Historical events without it fall back to read-time enrichment
    (honest absence — never a fabricated backfill, ADR-104).
    """
    scored = []
    for name, result in pillar_results.items():
        raw = result.get("raw_score")
        if raw is None or float(raw) <= 0:
            continue
        scored.append({"pillar": name, "raw_score": round(float(raw), 1), "level": result.get("level")})
    scored.sort(key=lambda d: -d["raw_score"])
    return scored[:top_n]


# ==============================================================================
# CROSS-PILLAR EFFECTS
# ==============================================================================


def compute_cross_pillar_effects(
    pillar_levels: dict[str, float], config: dict[str, Any], vice_streaks: Optional[dict[str, Any]] = None
) -> tuple[list[Any], dict[str, float]]:
    """Evaluate cross-pillar effects. Returns (active_effects, modifier_dict). [F-05]

    ADR-134 (#963, decided): conditions evaluate EMA level_SCORES, not earned
    levels — deliberately. Effects model current-state physiology synergies
    (poor sleep drags today's training capacity), not tier achievements; gating
    them on the slow-converging earned level would fire Sleep Drag on every
    fresh-cycle character regardless of how they actually slept. The config
    narrative is worded to match (thresholds are score thresholds).

    #962: ``vice_streaks`` (the day's {vice: streak_days} dict from
    habit_scores) makes ``any_vice_streak`` conditions data-driven — they were
    hardcoded always-False while the config advertised a Vice Shield effect.
    """
    effects_config = config.get("cross_pillar_effects", [])
    active = []
    modifiers: dict[str, float] = {}

    for effect in effects_config:
        condition = effect.get("condition", "")
        targets = effect.get("targets", {})

        if _evaluate_condition(condition, pillar_levels, vice_streaks=vice_streaks):
            active.append(
                {
                    "name": effect["name"],
                    "emoji": effect.get("emoji", ""),
                    "condition": condition,
                    "targets": targets,
                    # #1411 (ADR-105): an active effect always states whether the
                    # data ever confirmed it. The fit fields arrive merged into the
                    # config by effect_fitter.merge_fit_into_config (quarterly
                    # re-fit); with nothing merged, the honest default is the
                    # authored prior — "fitted" can never appear out of thin air.
                    "fit_status": effect.get("fit_status", "authored-prior"),
                    "fit_n_eff": effect.get("fit_n_eff"),
                    "fit_ci_95": effect.get("fit_ci_95"),
                    "fit_badge": effect.get("fit_badge") or _default_fit_badge(effect),
                }
            )
            for target_pillar, mod_spec in targets.items():
                # Support both old format (raw number) and new format (dict with type+value)
                if isinstance(mod_spec, dict):
                    mod_value = mod_spec.get("value", 0)
                else:
                    mod_value = mod_spec

                if target_pillar == "_all":
                    for p in pillar_levels:
                        modifiers[p] = modifiers.get(p, 0) + mod_value
                else:
                    modifiers[target_pillar] = modifiers.get(target_pillar, 0) + mod_value

    return active, modifiers


def _default_fit_badge(effect):
    """#1411: badge for an effect no fit has annotated — the authored-prior
    grammar with the honest n (0: never tested). effect_fitter.badge_text is
    the full grammar; this engine-local default keeps the engine importable
    without the fitter and can never say "fitted"."""
    n_eff = effect.get("fit_n_eff")
    n_txt = f"{n_eff:.0f}" if isinstance(n_eff, (int, float)) else "0"
    return f"authored prior — not yet confirmed (n_eff={n_txt})"


def _evaluate_condition(condition_str, pillar_levels, vice_streaks=None):
    """Evaluate a cross-pillar effect condition against current pillar scores.

    Supports "all_pillars <op> <val>", a single "<pillar> <op> <val>" comparison,
    "any_vice_streak <op> <val>" (against the day's vice_streaks dict, #962),
    and " AND "-joined conjunctions. Returns True if the condition holds.
    """
    if not condition_str:
        return False
    condition_str = condition_str.strip()

    if condition_str.startswith("all_pillars"):
        parts = condition_str.split()
        if len(parts) >= 3:
            op, val = parts[1], float(parts[2])
            return all(_compare(lv, op, val) for lv in pillar_levels.values() if lv is not None)
        return False

    if "vice_streak" in condition_str:
        # #962: was hardcoded False ("handled via data" — nothing handled it).
        # any_vice_streak <op> <val> holds when ANY tracked vice streak does.
        parts = condition_str.split()
        if len(parts) >= 3 and parts[0] == "any_vice_streak" and vice_streaks:
            try:
                op, val = parts[1], float(parts[2])
                streaks = [float(v) for v in vice_streaks.values() if isinstance(v, (int, float))]
                return any(_compare(s, op, val) for s in streaks)
            except (ValueError, TypeError):
                return False
        return False

    if " AND " in condition_str:
        return all(_evaluate_condition(sc.strip(), pillar_levels, vice_streaks=vice_streaks) for sc in condition_str.split(" AND "))

    parts = condition_str.split()
    if len(parts) >= 3:
        pillar, op, val = parts[0].strip(), parts[1].strip(), float(parts[2])
        level = pillar_levels.get(pillar)
        return _compare(level, op, val) if level is not None else False
    return False


def _compare(a, op, b):
    """Apply a comparison operator given as a string (<, <=, >, >=, ==, !=)."""
    if op == "<":
        return a < b
    if op == "<=":
        return a <= b
    if op == ">":
        return a > b
    if op == ">=":
        return a >= b
    if op == "==":
        return a == b
    if op == "!=":
        return a != b
    return False


# ==============================================================================
# MAIN ORCHESTRATOR
# ==============================================================================

PILLAR_COMPUTERS = {
    "sleep": compute_sleep_raw,
    "movement": compute_movement_raw,
    "nutrition": compute_nutrition_raw,
    "metabolic": compute_metabolic_raw,
    "mind": compute_mind_raw,
    "relationships": compute_relationships_raw,
}

# The order compute_character_sheet builds and sums the pillars in (Step 1's computers, then Step 2's consistency
# meta-pillar); progression_receipts replays in it. Until v1.11.0 it was part of the headline's arithmetic: the level was
# the FLOOR of a float weighted mean, and at an exact integer boundary the sum's order decided the floor (2026-11-14:
# exactly 20 — 19.999999999999996 in this order, 20.000000000000004 alphabetically). `headline_level` is exact (#6066),
# so no order can change the headline any more; the order stays declared for the receipts' readability.
HEADLINE_PILLAR_ORDER = (*PILLAR_COMPUTERS, "consistency")


def _exact(x: Any) -> Fraction:
    """A number as the exact rational it is CONFIGURED as: a float through its shortest repr (0.18 -> 9/50, the decimal in
    config/character_sheet.json, not the binary double); int, Decimal (a DynamoDB read) and str exactly as they are."""
    return Fraction(repr(x)) if isinstance(x, float) else Fraction(x)


def headline_level(entries: Any) -> int:
    """Step 6's headline: floor(sum level*weight / sum weight) over (level, weight) pairs, EXACT, clamped to 1..100; 1
    when no weight remains (#6066). One function for the compute and the receipt replay, so they cannot disagree."""
    num = den = Fraction(0)
    for level, weight in entries:
        num += _exact(level) * _exact(weight)
        den += _exact(weight)
    return max(1, min(100, math.floor(num / den))) if den > 0 else 1


# Keys a computed record carries that the sheet item never stores: the #1373 fire-time transition capture (it persists
# to the receipt partition) and the public variant's own capture (owner ruling 2026-11-05, health.character_public).
_UNSTORED_KEYS = ("progression_transitions", "public_progression_transitions")


def _pillar_raw_and_details(name, compute_fn, data, config, *extra):
    """A pillar's (raw_score, details) for the day: ``compute_fn``'s, or the caller's when ``data["precomputed_pillars"]``
    names the pillar. The public variant (owner ruling 2026-11-05) hands in pillars it already scored from public inputs
    so the SAME state chain below (EMA, effects, levels, XP, headline) runs over them — never a second engine."""
    pre = (data.get("precomputed_pillars") or {}).get(name)
    if pre is None:
        return compute_fn(data, config, *extra)
    raw_score, details = pre
    return raw_score, copy.deepcopy(details)  # a copy: the engine annotates details in place


# The (pillar, computer) pairs the day scores. #6224: ``data["unscored_pillars"]`` names a pillar the caller does not
# score at all (the public method's Mind, owner rulings 2026-11-26) — left out of the whole state chain: no raw score,
# level, XP or event, no place in the consistency variance, the effects' conditions, the mood's composite or the
# headline mean; never scored at a placeholder. Method 1 sets none of its own; both methods add the METHOD's
# ``UNINSTRUMENTED_PILLARS`` (#6293 amendment). The ``_modifier`` record's
# ``pre_modifier_raw_unblended`` is the day's unblended raw before a modifier, so a reader that may not apply it (the
# public method, when its source is not public) restores the day exactly — never by dividing it back out.
def _scored_computers(data: dict[str, Any]) -> list:
    unscored = {str(p) for p in (data.get("unscored_pillars") or ())} | set(UNINSTRUMENTED_PILLARS)
    return [(name, fn) for name, fn in PILLAR_COMPUTERS.items() if name not in unscored]


def day_is_held(pillar: Any, min_coverage: float = DEFAULT_LEVEL_CHANGE_MIN_COVERAGE) -> bool:
    """#6293 amendment: whether a pillar-day carried no judgeable evidence — not instrumented that day, or coverage below
    the leveling floor (ADR-104's coverage hold). Works on a stored pillar block (``not_instrumented``/``coverage_hold``/
    ``data_coverage``) or on engine details (``_not_instrumented``/``_data_coverage``). A held day contributes nothing to
    any aggregate: not the EMA history, the consistency variance or streak, nor the mood's composite. A pillar with no
    block at all (unscored, uninstrumented, or a missing day) is held."""
    if not isinstance(pillar, dict) or not pillar:
        return True
    if pillar.get("not_instrumented") or pillar.get("_not_instrumented") or pillar.get("not_scored") or pillar.get("coverage_hold"):
        return True
    cov = pillar.get("_data_coverage", pillar.get("data_coverage"))
    try:
        return cov is not None and float(cov) < float(min_coverage)
    except (TypeError, ValueError):
        return False


def uninstrumented_pillar(name: str, config: dict[str, Any]) -> dict[str, Any]:
    """#6293 amendment: the stored shape of a pillar the method does not instrument — the reason and the held flags every
    renderer's held branch engages on, and NO number (no score, level, tier or XP key), so no reader can show or default
    one. The public method stores ``character_privacy.not_scored_pillar`` instead (the same flags, its own note)."""
    note = ((config.get("pillars") or {}).get(name) or {}).get("not_instrumented_note") or "Not instrumented."
    return {
        "not_scored": True,
        "not_scored_note": note,
        "not_instrumented": True,
        "not_instrumented_note": note,
        "coverage_hold": True,
        "absent_behaviors": [],
        "drivers": {"top": [], "dragging": [], "absent": [], "no_data": []},
    }


def compute_character_sheet(
    data: dict[str, Any], previous_day_state: Optional[dict[str, Any]], raw_score_histories: dict[str, list[float]], config: dict[str, Any]
) -> dict[str, Any]:
    """Compute the full character sheet for a single day."""
    # #2811 — same default; this one feeds `_day_number` off the Pacific genesis anchor.
    compute_date = data.get("date", pacific_today())
    experiment_start = config.get("experiment_start", EXPERIMENT_START_DATE)
    try:
        _day_number = max(1, (datetime.strptime(compute_date, "%Y-%m-%d") - datetime.strptime(experiment_start, "%Y-%m-%d")).days + 1)
    except Exception:
        _day_number = None
    pillar_configs = config.get("pillars", {})

    # #747: a pillar's config may carry an explanatory note for the day it has
    # zero data — e.g. Relationships has no wired data source at all today, so
    # `_not_instrumented` is True on every compute. The note is attached here
    # (not baked into the front end) so it clears itself automatically the day
    # a real source starts filling the pillar's components (`_not_instrumented`
    # goes False and the note is simply never attached).
    def _attach_not_instrumented_note(pillar_name, details):
        if details.get("_not_instrumented"):
            details["_not_instrumented_note"] = pillar_configs.get(pillar_name, {}).get("not_instrumented_note")

    # Step 1: Raw scores for 6 primary pillars
    # #961 (ADR-134): behavioral modifiers (e.g. the food-delivery penalty/bonus)
    # arrive as ENGINE INPUTS via data["raw_score_modifiers"] =
    # {pillar: {"multiplier": m, "source": "..."}} and apply HERE, before the
    # EMA, XP bands, up-gate, and drivers — so the stored raw_score is exactly
    # the number the engine scored, with provenance. The old post-engine
    # overwrite mutated the stored value after every gate had judged the
    # unmodified one and leaked silently into the next day's EMA history.
    raw_modifiers = data.get("raw_score_modifiers") or {}
    pillar_raw_scores = {}
    pillar_details = {}
    for pillar_name, compute_fn in _scored_computers(data):
        raw_score, details = _pillar_raw_and_details(pillar_name, compute_fn, data, config)
        mod = raw_modifiers.get(pillar_name)
        if mod and raw_score is not None:
            try:
                mult = float(mod.get("multiplier", 1.0))
            except (TypeError, ValueError):
                mult = 1.0
            if mult != 1.0:
                details["_modifier"] = {
                    "source": mod.get("source"),
                    "multiplier": mult,
                    "pre_modifier_raw": raw_score,
                    "pre_modifier_raw_unblended": details.get("_raw_unblended"),  # #6224: restorable exactly
                }
                raw_score = round(_clamp(raw_score * mult), 1)
                if details.get("_raw_unblended") is not None:
                    # The gate judges the modified performance too — a delivery
                    # day IS the behavior being scored, not measurement noise.
                    details["_raw_unblended"] = round(_clamp(details["_raw_unblended"] * mult), 1)
        pillar_raw_scores[pillar_name] = raw_score
        pillar_details[pillar_name] = details
        _attach_not_instrumented_note(pillar_name, details)

    # #6293 amendment: which pillar-days carry no judgeable evidence (``day_is_held``). Their placeholder (the 50 of a
    # pillar with no signal, or a thin day blended toward it) reaches no aggregate below.
    _min_cov = (config.get("leveling", {}) or {}).get("level_change_min_coverage", DEFAULT_LEVEL_CHANGE_MIN_COVERAGE)
    held_today = {n for n, d in pillar_details.items() if day_is_held(d, _min_cov)}
    judged_raw_scores = {n: v for n, v in pillar_raw_scores.items() if n not in held_today}

    # Step 2: Consistency meta-pillar (its cross-pillar variance reads judged pillars only — #6293)
    consistency_raw, consistency_details = _pillar_raw_and_details("consistency", compute_consistency_raw, data, config, judged_raw_scores)
    pillar_raw_scores["consistency"] = consistency_raw
    pillar_details["consistency"] = consistency_details
    _attach_not_instrumented_note("consistency", consistency_details)
    if day_is_held(consistency_details, _min_cov):
        held_today.add("consistency")
    else:
        judged_raw_scores["consistency"] = consistency_raw

    # Step 3: EMA level scores — per-pillar lambda [F-03]. #6293 amendment: a held day is not appended — silence never
    # moves the EMA (the caller's histories already leave out stored held days, ``character_sheet_lambda``). A pillar with
    # no judged day in its window has no EMA evidence; its placeholder level score reaches no effect condition.
    pillar_level_scores = {}
    histories_with_today = {}
    no_ema_evidence = set()
    for pillar_name in pillar_raw_scores:
        history = list(raw_score_histories.get(pillar_name, []))
        if pillar_name not in held_today:
            history.append(pillar_raw_scores[pillar_name])
        if not history:
            no_ema_evidence.add(pillar_name)
        histories_with_today[pillar_name] = history
        pillar_level_scores[pillar_name] = compute_ema_level_score(history, config, pillar_name)

    # Step 4: Cross-pillar effects — ALL modifiers multiplicative [F-05]
    # #962: vice_streaks (lifted from habit_scores by the caller) makes the
    # any_vice_streak conditions data-driven instead of hardcoded-False.
    active_effects, modifiers = compute_cross_pillar_effects(
        {n: v for n, v in pillar_level_scores.items() if n not in no_ema_evidence}, config, vice_streaks=data.get("vice_streaks")
    )
    adjusted_level_scores = {}
    for pillar_name, ls in pillar_level_scores.items():
        mod = modifiers.get(pillar_name, 0)
        if mod != 0:
            adjusted = ls * (1 + mod)
            adjusted_level_scores[pillar_name] = round(_clamp(adjusted), 1)
        else:
            adjusted_level_scores[pillar_name] = ls

    # #6293 amendment (owner ruling 2026-11-26): the #913 neglect atrophy (a dark presence stretch multiplying behavioral
    # pillars' level scores down) and the #959 dark down-streak persistence are retired — silence, inactivity or rest
    # alone never lowers a level or its EMA. ``neglect_decay`` stays in the record's shape, always None.
    engagement = data.get("engagement_state")

    # Step 5: Level changes per pillar
    prev_pillars = {}
    if previous_day_state:
        for pn in pillar_raw_scores:
            pp = previous_day_state.get(f"pillar_{pn}") or {}
            prev_pillars[pn] = {
                "level": pp.get("level", 1),
                "tier": pp.get("tier", "Foundation"),
                "streak_above": pp.get("streak_above", 0),
                "streak_below": pp.get("streak_below", 0),
                "xp_total": pp.get("xp_total", 0),
                "xp_debt": 0,  # #6293: debt is retired — a pre-amendment record's debt is forgiven, never collected
                "xp_buffer": pp.get("xp_buffer"),  # #954: explicit buffer state (None = legacy, seeds from % remainder)
            }

    # #961: challenge bonus XP arrives as an engine input ({pillar: xp}) and credits through _compute_xp.
    challenge_bonus = data.get("challenge_bonus_xp") or {}

    all_events = []
    pillar_results = {}
    # #1373: per-pillar transition capture — the exact inputs the gates judged
    # and the outputs they produced, persisted to the receipt partition by the
    # compute lambda (store_character_sheet strips it from the sheet item).
    progression_transitions: dict[str, Any] = {}
    for pillar_name in pillar_raw_scores:
        prev_state = prev_pillars.get(pillar_name)
        level_state = evaluate_level_changes(
            pillar_name,
            adjusted_level_scores[pillar_name],
            prev_state,
            config,
            data_coverage=pillar_details[pillar_name].get("_data_coverage"),
            raw_score=pillar_raw_scores[pillar_name],
            # #954: the raw-day up-gate compares against the pre-modifier EMA —
            # cross-pillar boosts raise the target, never the daily bar.
            unadjusted_level_score=pillar_level_scores[pillar_name],
            # #957: the up-gate judges the day's UNBLENDED raw (0 in silence) —
            # the confidence blend smooths uncertainty, it never buys a climb.
            raw_score_unblended=pillar_details[pillar_name].get("_raw_unblended"),
        )

        prev_xp = prev_state.get("xp_total", 0) if prev_state else 0
        prev_debt = 0  # #6293: retired
        bonus_xp = challenge_bonus.get(pillar_name, 0) or 0
        # #964 (ADR-134): XP mirrors the level gate — a day with no signal for
        # this pillar (coverage below the floor, or not instrumented at all)
        # carries no XP judgment in either direction. The uninstrumented
        # relationships pillar used to feed its 50.0 placeholder into the
        # bands as "a mediocre day" and bleed a permanent phantom −100 debt,
        # contradicting ADR-104's "a device gap is not a failure".
        xp_hold = bool(level_state.get("coverage_hold")) or bool(pillar_details[pillar_name].get("_not_instrumented"))
        # #1373: the transition rule is a named function so the progression-
        # receipt replay runs the IDENTICAL code path, never a reimplementation.
        xp_earned, xp_delta, new_xp, new_debt = pillar_xp_transition(
            pillar_raw_scores[pillar_name], prev_xp, prev_debt, bonus_xp, xp_hold, config, day_number=_day_number
        )
        level_state["xp_total"] = new_xp
        # #954: roll the demotion buffer forward — never the wrap-prone % of lifetime XP. #6293: by the day's signed
        # MEASURED verdict (``xp_shield_delta``), since XP itself no longer falls.
        _leveling_cfg = config.get("leveling", {}) or {}
        xp_per_level_cfg = _leveling_cfg.get("xp_per_level", DEFAULT_XP_PER_LEVEL)
        level_state["xp_buffer"] = _roll_xp_buffer(
            prev_state.get("xp_buffer") if prev_state else None,
            prev_xp,
            prev_xp + xp_shield_delta(pillar_raw_scores[pillar_name], xp_hold, bonus_xp, config),
            xp_per_level_cfg,
            buffer_cap=_leveling_cfg.get("xp_buffer_cap"),
        )

        # #1373: capture the transition at fire time — events copied FILTERED
        # (type/pillar/levels/tiers only) before the annotation pass below
        # mutates them, so replay compares like for like.
        progression_transitions[pillar_name] = {
            "inputs": {
                "prev": (
                    {k: prev_state.get(k) for k in ("level", "tier", "streak_above", "streak_below", "xp_total", "xp_debt", "xp_buffer")}
                    if prev_state
                    else None
                ),
                "level_score": adjusted_level_scores[pillar_name],
                "unadjusted_level_score": pillar_level_scores[pillar_name],
                "raw_score": pillar_raw_scores[pillar_name],
                "raw_score_unblended": pillar_details[pillar_name].get("_raw_unblended"),
                "data_coverage": pillar_details[pillar_name].get("_data_coverage"),
                "not_instrumented": bool(pillar_details[pillar_name].get("_not_instrumented", False)),
                "bonus_xp": bonus_xp,
            },
            "outputs": {
                "level": level_state["level"],
                "tier": level_state["tier"],
                "streak_above": level_state["streak_above"],
                "streak_below": level_state["streak_below"],
                "coverage_hold": bool(level_state.get("coverage_hold", False)),
                "xp_earned": xp_earned,
                "xp_delta": xp_delta,
                "xp_total": new_xp,
                "xp_debt": new_debt,
                "xp_buffer": level_state.get("xp_buffer", 0),
                "events": [
                    {k: ev.get(k) for k in ("type", "pillar", "old_level", "new_level", "old_tier", "new_tier") if k in ev}
                    for ev in level_state.get("events", [])
                ],
            },
        }

        pillar_results[pillar_name] = {
            "raw_score": pillar_raw_scores[pillar_name],
            "level_score": adjusted_level_scores[pillar_name],
            "level": level_state["level"],
            "tier": level_state["tier"],
            "tier_emoji": level_state.get("tier_emoji", "🔨"),
            "xp_total": level_state["xp_total"],
            "xp_delta": xp_delta,
            "xp_earned": xp_earned,
            # #961: engine-input provenance — the modifier that scaled today's
            # raw_score (None when none applied) and any challenge bonus XP.
            "raw_modifier": pillar_details[pillar_name].get("_modifier"),
            "challenge_bonus_xp": bonus_xp,
            # #6293: retired — always 0 and None; kept in the shape for readers of older records.
            "xp_debt": new_debt,
            "neglect_decay": None,
            "confidence": pillar_details[pillar_name].get("_confidence"),
            "data_coverage": pillar_details[pillar_name].get("_data_coverage"),
            # #747: deterministic, engine-computed — True only when every
            # weighted component had zero data today (never an LLM verdict,
            # ADR-105). Auto-clears the day any component gets a real value.
            "not_instrumented": bool(pillar_details[pillar_name].get("_not_instrumented", False)),
            "not_instrumented_note": pillar_details[pillar_name].get("_not_instrumented_note"),
            "xp_buffer": level_state.get("xp_buffer", 0),
            "streak_above": level_state["streak_above"],
            "streak_below": level_state["streak_below"],
            "coverage_hold": level_state.get("coverage_hold", False),
            "absent_behaviors": pillar_details[pillar_name].get("_absent_behaviors", []),
            "drivers": pillar_drivers(pillar_details[pillar_name]),
            "components": pillar_details[pillar_name],
        }
        # Annotate level events with "why" context for the event log
        for ev in level_state.get("events", []):
            ev["raw_score"] = round(pillar_raw_scores[pillar_name], 1)
            ev["level_score"] = round(adjusted_level_scores[pillar_name], 1)
            ev["xp_earned"] = xp_earned
            ev["streak_days"] = level_state.get("streak_above", 0) or level_state.get("streak_below", 0)
            # Extract top contributing component (skip private keys).
            # v1.2.0: detail values are {"score", "weight"} dicts — read the score
            # (the old isinstance(v, (int, float)) filter matched nothing).
            # #5129: an owner-only component is never the event's named driver (character_privacy)
            components = {
                k: s for k, v in pillar_details[pillar_name].items() if (s := character_privacy.event_driver_score(k, v)) is not None
            }
            if components:
                top = max(components, key=components.get)
                ev["top_driver"] = top.replace("_", " ").title()
                ev["top_driver_value"] = round(components[top], 1)
        all_events.extend(level_state.get("events", []))

    # Step 6: Overall Character Level — floor instead of round [F-14]
    # #960 (ADR-134): a pillar that has NEVER been instrumented (flagged
    # not_instrumented today AND still at level 1) is excluded and the weights
    # renormalize over the pillars that actually measure something. The frozen
    # relationships pillar (#747) used to sit in the mean at level 1 × 0.07,
    # silently capping the reachable headline at floor(93.07) = 93 and pushing
    # Elite out of any horizon. Once a pillar earns its first level it counts
    # forever — going dark later drags honestly instead of vanishing.
    # #6066 (v1.11.0): the mean is exact — a mean of exactly N+1 reads N+1 (owner ruling 2026-11-16).
    headline_terms = []
    headline_excluded = [p for p in UNINSTRUMENTED_PILLARS if p not in pillar_results]  # #6293: never in the mean
    for pillar_name, result in pillar_results.items():
        if result.get("not_instrumented") and result["level"] <= 1:
            headline_excluded.append(pillar_name)
            continue
        headline_terms.append((result["level"], pillar_configs.get(pillar_name, {}).get("weight", 1.0 / 7)))

    character_level = headline_level(headline_terms)
    character_tier = get_tier(character_level, config)

    prev_char_level = previous_day_state.get("character_level", 1) if previous_day_state else 1
    if character_level > prev_char_level:
        all_events.append(
            {
                "type": "character_level_up",
                "old_level": prev_char_level,
                "new_level": character_level,
                # #1125: attribution persisted at fire time — the true cause,
                # kept with the event so it survives engine re-tuning.
                "drivers": character_level_up_drivers(pillar_results),
            }
        )
    elif character_level < prev_char_level:
        all_events.append({"type": "character_level_down", "old_level": prev_char_level, "new_level": character_level})

    # #1373: headline transition — replay recomputes the weighted floor-mean
    # from the replayed pillar levels + CURRENT config weights, so a weight
    # edit is detectable drift (the weights live under config_hash, not here).
    progression_transitions_all = {
        "day_number": _day_number,
        "pillars": progression_transitions,
        "headline": {
            "inputs": {"prev_character_level": prev_char_level},
            "outputs": {
                "character_level": character_level,
                "events": [
                    {"type": ev["type"], "old_level": ev.get("old_level"), "new_level": ev.get("new_level")}
                    for ev in all_events
                    if ev.get("type") in ("character_level_up", "character_level_down")
                ],
            },
        },
    }

    total_xp = sum(pr["xp_total"] for pr in pillar_results.values())
    total_xp_debt = sum(pr.get("xp_debt", 0) or 0 for pr in pillar_results.values())

    # #913: deterministic character mood — thriving/steady/fading/dormant from
    # the presence signal + the 7d composite raw trend. Pure code, ADR-105.
    # #6293: the mood's composite reads judged pillars only (no placeholder raw).
    mood_verdict = compute_character_mood(engagement, judged_raw_scores, histories_with_today)

    # Confidence stats [F-01]
    confidences: list[float] = [pr["confidence"] for pr in pillar_results.values() if pr.get("confidence") is not None]
    min_confidence = round(min(confidences), 3) if confidences else 0.0
    avg_confidence = round(sum(confidences) / len(confidences), 3) if confidences else 0.0

    record = {
        "date": compute_date,
        "character_level": character_level,
        "character_tier": character_tier["name"],
        "character_tier_emoji": character_tier.get("emoji", "🔨"),
        "character_xp": total_xp,
        "character_xp_debt": total_xp_debt,  # #6293: retired, always 0
        "character_mood": mood_verdict["mood"],  # #913: deterministic, never narrated
        "character_mood_inputs": mood_verdict["inputs"],
        "neglect_decay": None,  # #6293: retired (atrophy removed), kept in the shape
        "min_confidence": min_confidence,
        "avg_confidence": avg_confidence,
        "active_effects": active_effects,
        "level_events": all_events,
        # #960: which pillars the headline mean excluded (never-instrumented).
        "headline_excluded_pillars": headline_excluded,
        "computed_at": datetime.now(timezone.utc).isoformat(),
        "engine_version": ENGINE_VERSION,
        # #1373: fire-time transition capture — consumed by progression_receipts,
        # stripped from the persisted sheet item by store_character_sheet.
        "progression_transitions": progression_transitions_all,
    }
    # #961: record-level challenge summary (site_writer contract).
    if challenge_bonus:
        record["challenge_bonus_xp"] = dict(challenge_bonus)
    for pillar_name, result in pillar_results.items():
        record[f"pillar_{pillar_name}"] = result
    # #6293 amendment: a method-uninstrumented pillar is stored as its reason, with no number (a caller's own unscored
    # pillar is the caller's to fill — the public method stores ``character_privacy.not_scored_pillar``).
    caller_unscored = {str(p) for p in (data.get("unscored_pillars") or ())}
    for name in UNINSTRUMENTED_PILLARS:
        if name not in caller_unscored:
            record[f"pillar_{name}"] = uninstrumented_pillar(name, config)
    record["uninstrumented_pillars"] = list(UNINSTRUMENTED_PILLARS)

    return record


# ==============================================================================
# DDB HELPERS
# ==============================================================================


def store_character_sheet(table_resource: Any, user_prefix: str, record: dict[str, Any]) -> dict[str, Any]:
    """Write a character_sheet record to DynamoDB.
    Phase 3.3 (2026-05-16): tags with run_id + computed_at via compute_metadata.
    ADR-058 (2026-05-25): pre-genesis dates are tagged phase='pilot' so the
    read-path phase_filter excludes them by default. Without this, compute
    runs on pre-genesis dates (e.g., from manual test invocations or backfill
    scripts) silently leak as live data post-launch.
    """
    item = {"pk": user_prefix + "character_sheet", "sk": "DATE#" + record["date"]}
    # #1373: the fire-time transition capture persists to the RECEIPT partition
    # (SOURCE#character_receipt, full float precision for digest replay) — the
    # sheet item never carries it.
    item.update(floats_to_decimal({k: v for k, v in record.items() if k not in _UNSTORED_KEYS}, precision=4))
    if record.get("date", "") < EXPERIMENT_START_DATE:
        item["phase"] = "pilot"
    try:
        from common.compute_metadata import tag_record

        item = tag_record(item, source_id="character_sheet")
    except ImportError:
        pass  # Helper not in deploy bundle; fall through to untagged write
    table_resource.put_item(Item=item)
    return item


def _from_decimal(obj):
    """Recursively convert DynamoDB Decimal values back to float."""
    from decimal import Decimal

    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, dict):
        return {k: _from_decimal(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_from_decimal(i) for i in obj]
    return obj
