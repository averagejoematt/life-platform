"""
Daily Metrics Compute Lambda — v1.1.0
Scheduled daily at 9:40 AM PT (17:40 UTC via EventBridge).

Pre-computes all derived metrics needed by the Daily Brief so the Brief
becomes a pure read + render operation with zero inline derivation logic.

Computes and stores:
  - Day grade (total score, letter, component scores + details)
  - Readiness (score, colour)
  - Habit streaks (tier0, tier01, vice streaks per-habit)
  - TSB (training stress balance, 60-day Banister model)
  - HRV averages (7d, 30d)
  - Sleep debt (7-day cumulative vs target)
  - Weight (latest, week-ago, avatar fallback)

DynamoDB partitions written:
  1. SOURCE#computed_metrics   — primary; Daily Brief + dashboard refresh reads this
  2. SOURCE#day_grade          — existing schema; MCP tools + regrade backfill compat
  3. SOURCE#habit_scores       — existing schema; habit trending MCP tools compat
  4. SOURCE#achievements       — #1624 first-earn ledger (BADGE#<id>, write-once);
                                 /api/achievements reads it and never writes
  5. SOURCE#milestones         — #1626 durable milestone event ledger (MILESTONE#<id>,
                                 write-once, trailing-mean weight rungs, global cooldown,
                                 permanent hysteresis); consumers read-only (#1628)

Schedule ordering:
  9:30 AM PT  Whoop recovery refresh (ensures today's data exists)
  9:35 AM PT  character-sheet-compute  (no dependency on this Lambda)
  9:40 AM PT  daily-metrics-compute    ← this Lambda
  10:00 AM PT daily-brief              (reads computed_metrics record)

Pattern: follows character-sheet-compute Lambda architecture.

v1.0.0 — 2026-03-07
v1.1.0 — 2026-03-09: Sick day support — grade='sick', streaks preserved
v1.2.0 — 2026-07-21: #1624 achievement first-earn sweep (durable badge earn dates)
v1.3.0 — 2026-07-25: #1626 milestone event ledger sweep (write-once MILESTONE# rungs)
v1.4.0 — 2026-07-26: #1628 window-validated process milestones ride the same sweep
         (weight companion-only, spiral-breaker gate — logic in milestone_ledger/
         process_milestones; this Lambda only logs the suppression outcome)
v1.5.0 — 2026-07-27: #1843 diary_sessions — video-diary/solo-recording session count
         per date, so the correlation + hypothesis engines can test whether the diary
         itself is an intervention (measurement reactivity) rather than a neutral
         instrument. 0 is an honest absence, always written, never omitted.
"""

import logging
import math
import os
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import boto3
from common.compute_metadata import tag_record  # #2811: hoisted — it was imported locally in three functions
from common.constants import EXPERIMENT_START_DATE, PLAN_DAILY_PROTEIN_MIN_G  # #4184: the RATE is experiment-scoped; #4540: plan targets
from common.input_manifest import COMPUTE_INPUTS  # #3049: the compute-input census
from common.pacific_time import PACIFIC, pacific_now, pacific_today  # #2811: THE Pacific day helper — DATE# keys are Pacific days
from experiment import phase_taxonomy  # ADR-077/#1233: write-time provenance stamp for the first-earn ledger
from experiment.phase_filter import source_reads_cross_phase, with_phase_filter  # ADR-058 / #2109
from health import (
    achievement_rules,  # #1624: the ONE place badge thresholds live (shared with site_api_vitals)
    core_habits,  # #5124: THE core-12 calculation set — its habit_scores fields and its derived-basis inputs
    flourishing,  # #1843: entry_channel() — single source of truth for video_diary/solo_recording provenance
    habit_streaks,  # #4362: THE streak scan, shared with the daily brief
    hr_regime,  # #4999: THE dated HR regime markers — re-baselining window, post-marker baselines, AF-day exclusion
    milestone_ledger,  # #1626: the durable MILESTONE# event ledger (write-once, global cooldown)
    nutrition_logging,  # #4343: THE protein-intake derivation /api/nutrition_overview serves
    personal_baselines,  # #543: percentile bands from Matthew's own distribution (ADR-105 r4)
    scoring_engine,
    weight_trend,  # shared weekly-rate + projection (layer module)
)
from intelligence import weight_recency  # #2221: ONE definition of the week-ago weigh-in
from training import training_load  # shared TSS-like load model + Banister core (layer module, #490)

from compute.computed_metrics_contract import (  # #3443: the co-owned write contract; #4637: the window anchor + lag mark
    carry_coowned_fields,
    computed_lag_days,
    window_anchor,
)

# OBS-1: Structured logger — JSON output for CloudWatch Logs Insights
try:
    from common.platform_logger import get_logger

    logger = get_logger("daily-metrics-compute")
except ImportError:
    logger = logging.getLogger("daily-metrics-compute")
    logger.setLevel(logging.INFO)

# ── Configuration ──
_REGION = os.environ.get("AWS_REGION", "us-west-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "life-platform")
USER_ID = os.environ.get("USER_ID", "matthew")
ALGO_VERSION = "1.1"

USER_PREFIX = f"USER#{USER_ID}#SOURCE#"
PROFILE_PK = f"USER#{USER_ID}"

# ── AWS clients ──
dynamodb = boto3.resource("dynamodb", region_name=_REGION)
table = dynamodb.Table(TABLE_NAME)


# ==============================================================================
# HELPERS
# ==============================================================================


from common.digest_utils import d2f, safe_float  # shared bundled helpers (#970)
from common.strava_read_seam import strava_read_seam  # #4419: multi-device strava duplicates removed at the read


def latest_weight_lbs(records):
    """Most-recent non-null weight in a chronological withings record list, else None."""
    return next((safe_float(w, "weight_lbs") for w in reversed(records) if safe_float(w, "weight_lbs")), None)


def avg(vals):
    v = [x for x in vals if x is not None]
    return round(sum(v) / len(v), 1) if v else None


def clamp(val, lo=0, hi=100):
    return max(lo, min(hi, val))


# ==============================================================================
# DDB FETCH HELPERS
# ==============================================================================


def fetch_date(source, date_str):
    try:
        r = table.get_item(Key={"pk": USER_PREFIX + source, "sk": "DATE#" + date_str})
        return strava_read_seam(source, d2f(r.get("Item")))
    except Exception as e:
        logger.warning(f"fetch_date({source}, {date_str}) failed: {e}")
        return None


def fetch_range(source, start, end):
    """Every record for `source` in [start, end], read PER-SOURCE cross-phase (#2109).

    This is the widest-blast-radius instance of the class: `computed_metrics` is what
    this Lambda WRITES, and essentially every reader surface — cockpit, coach prompts,
    the brief, the site API — inherits whatever it computes here. When the 7/30-day HRV
    baselines, the 60-day Strava/Hevy Banister windows and the 7/14/28/30-day weight
    windows truncate to the cycle's age, the stub windows are published everywhere at
    once: on a fresh cycle the load model collapses to CTL = ATL = TSB = 0.0, which the
    downstream bands read as perfect freshness rather than as no data.

    Derived per source rather than flipped wholesale (#2092's shape) so a future call
    site here inherits the right behaviour from the source's own class. Today every
    caller is RAW_TIMESERIES, so this reads cross-phase throughout — but that is a
    property of the current call list, not a licence, and the derivation is what keeps
    it true when the list changes. See `experiment.phase_filter.source_reads_cross_phase`.
    """
    try:
        records = []
        cross_phase = source_reads_cross_phase(source)
        kwargs = {
            "KeyConditionExpression": "pk = :pk AND sk BETWEEN :s AND :e",
            "ExpressionAttributeValues": {
                ":pk": USER_PREFIX + source,
                ":s": "DATE#" + start,
                ":e": "DATE#" + end + "~",
            },
        }
        while True:
            r = table.query(**with_phase_filter(kwargs, include_pilot=cross_phase))
            records.extend(d2f(i) for i in r.get("Items", []))
            if "LastEvaluatedKey" not in r:
                break
            kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]
        return strava_read_seam(source, records)
    except Exception as e:
        logger.warning(f"fetch_range({source}, {start}→{end}) failed: {e}")
        return []


def fetch_profile():
    from intelligence.intelligence_common import fetch_profile as _shared_fetch_profile

    return _shared_fetch_profile(table, USER_ID)


def sweep_achievement_first_earns(profile: dict) -> int:
    """#1624 — persist a durable first-earn record for every newly-earned badge.

    The achievements surface used to be stateless: `/api/achievements` recomputed
    `earned_date = today if <condition> else None` on every request, so no first-earn
    was ever recorded and a badge un-earned whenever its metric dipped back under the
    threshold (a 2-3 lb water swing was enough to revoke `lost_10`). This sweep is the
    writer half of the fix; the serving path only reads what this writes.

    Why here and not in a new Lambda: daily-metrics-compute is the LAST compute in the
    daily chain (9:40 AM PT, after character-sheet at 9:35), it already reads or writes
    every partition the badge engine needs — habit_scores (streak, days tracked) it
    writes itself moments earlier, withings and the profile baseline it already loads —
    and the character sheet it reads is freshly written. It also already holds the DDB
    write grant on this table, so no new IAM surface is required.

    First run doubles as the backfill: an already-true badge with no record gets a
    first-earn date DERIVED from stored history where the history supports one, and is
    recorded earned-but-undated where it does not. No date is ever invented (ADR-104).

    Fail-soft: a badge ledger is not worth failing the daily metrics run over.
    """
    try:
        today_str = pacific_today()
        window_start = (pacific_now() - timedelta(days=365)).strftime("%Y-%m-%d")
        start_weight = float(profile.get("journey_start_weight_lbs") or profile.get("start_weight_lbs") or 0) or None
        if start_weight is None:
            from common.constants import EXPERIMENT_BASELINE_WEIGHT_LBS

            start_weight = float(EXPERIMENT_BASELINE_WEIGHT_LBS)

        inputs = achievement_rules.collect_inputs(
            table, USER_PREFIX, with_phase_filter, start_weight_lbs=start_weight, today=today_str, window_start=window_start
        )
        signals = achievement_rules.signals_from(inputs)
        existing = achievement_rules.read_first_earns(table, USER_PREFIX, with_phase_filter)
        histories = achievement_rules.histories_from(inputs)
        stamp = phase_taxonomy.experiment_stamp()  # ADR-077/#1233 write-time provenance

        written = achievement_rules.persist_first_earns(table, USER_PREFIX, signals, histories, existing, today_str, stamp=stamp)
        for rec in written:
            logger.info(
                "[achievements] First-earn recorded: %s (%s) earned_date=%s basis=%s",
                rec["badge_id"],
                rec["label"],
                rec["earned_date"] or "undated",
                rec["date_basis"],
            )
        return len(written)
    except Exception as e:  # noqa: BLE001 — fail-soft: the badge ledger never fails the metrics run
        logger.error("[achievements] First-earn sweep failed (non-fatal): %s", e)
        return 0


def sweep_milestone_ledger() -> int:
    """#1626 — evaluate the durable MILESTONE# event ledger; returns announced count.

    The ledger is the write-once memory the achievements surface never had: a rung
    crossed is a rung consumed, forever. Weight rungs fire on the trailing 7-day
    mean (never a single weigh-in) and the stored event carries window/n/mean
    (ADR-105); one global cooldown spans ALL categories combined; consumers
    (#1628) only ever read what this writes.

    Why here: same reasoning as the #1624 achievements sweep above — this is the
    last compute in the daily chain, the streak/character/withings partitions it
    reads are fresh, and the Lambda already holds the DDB write grant, so no new
    IAM surface. Must run AFTER store_habit_scores (the streak signal reads the
    record this run just wrote).

    The ledger partition is CROSS_PHASE (phase_taxonomy.py — an event is a dated
    past fact, not a present-state claim), so the write-time stamp carries the
    cycle only, never a phase attribute (the weight_episodes precedent), and the
    ledger read inside the module takes no phase filter.

    Fail-soft: a milestone ledger is not worth failing the daily metrics run over.
    """
    try:
        today_str = pacific_today()
        stamp = phase_taxonomy.experiment_stamp(include_phase=False)  # cycle-only provenance
        result = milestone_ledger.sweep(table, USER_PREFIX, with_phase_filter, today_str, stamp=stamp)
        if result["genesis"]:
            logger.info(
                "[milestones] Ledger genesis: %d already-satisfied rung(s) consumed as baseline (announced nothing)", len(result["written"])
            )
        for rec in result["announced"]:
            logger.info(
                "[milestones] Event: %s (%s) event_date=%s measurement=%s",
                rec["milestone_id"],
                rec["label"],
                rec["event_date"],
                rec["measurement"],
            )
        if result["cooldown_active"] and result["deferred"]:
            logger.info("[milestones] Global cooldown active — deferred: %s", result["deferred"])
        if result.get("suppressed") and result["deferred"]:
            # #1627/#1628: the spiral breaker held the announcements — rungs stay
            # unconsumed; during a suspected downturn we check in, not congratulate.
            logger.info("[milestones] Spiral breaker suppressed announcements — deferred: %s", result["deferred"])
        return len(result["announced"])
    except Exception as e:  # noqa: BLE001 — fail-soft: the milestone ledger never fails the metrics run
        logger.error("[milestones] Milestone sweep failed (non-fatal): %s", e)
        return 0


def fetch_journal_entries(date_str):
    try:
        r = table.query(
            KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
            ExpressionAttributeValues={
                ":pk": USER_PREFIX + "notion",
                ":prefix": "DATE#" + date_str + "#journal#",
            },
        )
        return [d2f(i) for i in r.get("Items", [])]
    except Exception as e:
        logger.warning(f"fetch_journal_entries({date_str}) failed: {e}")
        return []


# #1843: diary channels the video-diary/solo-recording flag counts. The video diary
# is not a neutral instrument — it is plausibly a treatment (Hawthorne effect, and
# the subject explicitly hopes it is one) — so recording days need to be visible to
# the correlation/hypothesis engines as a candidate variable, not silently folded
# into "journal happened." Uses flourishing.entry_channel() (the single source of
# truth, #1572/#1573) rather than reading the `channel` field directly, so rows
# written before the channel stamp still classify correctly via the Template fallback.
_DIARY_CHANNELS = frozenset({flourishing.CHANNEL_VIDEO_DIARY, flourishing.CHANNEL_SOLO_RECORDING})


def compute_diary_sessions(journal_entries):
    """#1843 AC1: video-diary/solo-recording session count for one date.

    Purely a count over that date's already-fetched journal entries — no new query,
    no new write path. 0 is an honest absence (he didn't record that day), not a
    gap; the caller always stores this field, never omits it when a day is scored.
    """
    return sum(1 for e in (journal_entries or []) if flourishing.entry_channel(e) in _DIARY_CHANNELS)


# ==============================================================================
# NORMALIZE WHOOP SLEEP  (mirrors daily_brief_lambda)
# ==============================================================================


def normalize_whoop_sleep(item):
    """Map Whoop field names to common schema used by scoring engine."""
    if not item:
        return item
    out = dict(item)
    if "sleep_quality_score" in out and "sleep_score" not in out:
        out["sleep_score"] = out["sleep_quality_score"]
    if "sleep_efficiency_percentage" in out and "sleep_efficiency_pct" not in out:
        out["sleep_efficiency_pct"] = out["sleep_efficiency_percentage"]
    dur = None
    try:
        dur = float(out.get("sleep_duration_hours", 0)) or None
    except (TypeError, ValueError):
        pass
    if dur and dur > 0:
        for src_field, pct_field in [
            ("slow_wave_sleep_hours", "deep_pct"),
            ("rem_sleep_hours", "rem_pct"),
            ("light_sleep_hours", "light_pct"),
        ]:
            try:
                hrs = float(out.get(src_field, 0))
                if pct_field not in out:
                    out[pct_field] = round(hrs / dur * 100, 1)
            except (TypeError, ValueError):
                pass
    if "time_awake_hours" in out and "waso_hours" not in out:
        out["waso_hours"] = out["time_awake_hours"]
    if "disturbance_count" in out and "toss_and_turns" not in out:
        out["toss_and_turns"] = out["disturbance_count"]
    return out


# ==============================================================================
# DEDUP ACTIVITIES  (mirrors daily_brief_lambda)
# ==============================================================================


def dedup_activities(activities):
    """Remove overlapping multi-device Strava activities.

    Overlap = same sport_type AND start times within 15 minutes.
    Keep = richer record (has distance > longer duration > has polyline).
    """
    if len(activities) <= 1:
        return activities
    from datetime import datetime as _dt

    def parse_start(a):
        s = a.get("start_date_local") or a.get("start_date") or ""
        try:
            return _dt.fromisoformat(str(s).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return None

    def richness(a):
        score = 0
        if float(a.get("distance_meters") or 0) > 0:
            score += 1000
        score += float(a.get("moving_time_seconds") or 0)
        if a.get("summary_polyline"):
            score += 500
        if a.get("average_cadence") is not None:
            score += 100
        return score

    indexed = [(i, a, parse_start(a)) for i, a in enumerate(activities)]
    indexed = [(i, a, t) for i, a, t in indexed if t is not None]
    indexed.sort(key=lambda x: x[2])
    remove = set()
    for j in range(len(indexed)):
        if j in remove:
            continue
        i_j, a_j, t_j = indexed[j]
        sport_j = (a_j.get("sport_type") or a_j.get("type") or "").lower()
        for k in range(j + 1, len(indexed)):
            if k in remove:
                continue
            i_k, a_k, t_k = indexed[k]
            sport_k = (a_k.get("sport_type") or a_k.get("type") or "").lower()
            if sport_j != sport_k:
                continue
            if abs((t_k - t_j).total_seconds()) / 60 > 15:
                break
            remove.add(k if richness(a_j) >= richness(a_k) else j)
    kept = [a for i, (_, a, _) in enumerate(indexed) if i not in remove]
    no_time = [a for a in activities if parse_start(a) is None]
    return kept + no_time


# ==============================================================================
# TSB COMPUTATION
# ==============================================================================
# #490 (C-5/C-6): the load model lives in the bundled training_load module —
# TSS-like points (100 ≈ 1 h at threshold), walks count via a moving-time
# fallback, and the Hevy proxy is calibrated to the same scale the form bands
# downstream assume. The wrappers keep this module's public names stable.


def _daily_training_load(strava_60d, hevy_60d, today):
    return training_load.daily_training_load(strava_60d, hevy_60d, today)


def compute_tsb(strava_60d, today, hevy_60d=None):
    """Banister Training Stress Balance = CTL − ATL over the 60-day window."""
    _ctl, _atl, tsb = compute_ctl_atl_tsb(strava_60d, today, hevy_60d)
    return tsb


def compute_ctl_atl_tsb(strava_60d, today, hevy_60d=None):
    """Banister CTL (42d fitness), ATL (7d fatigue), and TSB = CTL − ATL."""
    return training_load.compute_ctl_atl_tsb(strava_60d, today, hevy_60d)


def tsb_load_basis(strava_60d, hevy_60d, today):
    """Provenance/basis summary for the TSB load inputs. Pure; no I/O."""
    _, basis = training_load.daily_training_load(strava_60d, hevy_60d, today)
    return basis


# ==============================================================================
# READINESS COMPUTATION
# ==============================================================================


def compute_readiness(data, baselines=None):
    """Composite readiness: recovery (40%), sleep (25%), HRV trend (20%), TSB (10%)."""
    # Readiness: recovery 40% (most actionable), sleep 25%, HRV trend 20%, TSB 10% (lagging).
    # Sleep is 25% (not 30%) to stay aligned with the live MCP get_readiness_score model
    # so the tool's _precomputed_cross_check is a true drift detector — on the typical day
    # (no overnight-physiology component — the live tool's 5% leg since #4978) the weights are identical.
    # #4999: inside an HR regime marker's window (hr_regime) the HR inputs draw no tier — no score,
    # colour "gray" (the stored no-tier value every colour map knows), HR components re-baselining.
    if hr_regime.is_rebaselining(data.get("date")):
        return None, "gray", [{"key": k, "state": hr_regime.REBASELINING} for k in ("recovery", "hrv_trend")]
    components = []
    whoop_today = data.get("whoop_today")
    whoop_yest = data.get("whoop")
    recovery = safe_float(whoop_today, "recovery_score") or safe_float(whoop_yest, "recovery_score")
    if recovery is not None:
        components.append(("recovery", float(recovery), 0.40))
    sleep_score = safe_float(data.get("sleep"), "sleep_score")
    if sleep_score is not None:
        components.append(("sleep", float(sleep_score), 0.25))
    hrv_7d = data["hrv"].get("hrv_7d")
    hrv_30d = data["hrv"].get("hrv_30d")
    if hrv_7d and hrv_30d and hrv_30d > 0:
        # #543/ADR-105 rule 4: map the 7d/30d HRV ratio to 0-100 using percentile bands of
        # Matthew's OWN ratio history (personal_baselines). Falls back to the hand-set
        # 0.75/1.0/1.25 map when the band is thin — floor-guarded, so behavior is unchanged
        # until enough of his data exists. (The fallback reproduces the old formula exactly.)
        hrv_score, _band_src = personal_baselines.readiness_hrv_score(hrv_7d / hrv_30d, baselines)
        components.append(("hrv_trend", hrv_score, 0.20))
    tsb = data.get("tsb")
    if tsb is not None:
        # TSB=0->score 60, TSB=-30->0, TSB=+20->100
        components.append(("tsb", clamp(round(60 + tsb * 2)), 0.10))
    if not components:
        return None, "gray", []
    tw = sum(w for _, _, w in components)
    score = round(sum(v * w for _, v, w in components) / tw)
    # #492/M-4: return the actual inputs so they can be stored beside the score —
    # the cockpit previously displayed the day-grade component set next to this
    # score, which is computed from an entirely different set.
    breakdown = [{"key": k, "score": round(v, 1), "weight": w} for k, v, w in components]
    if score >= 80:
        return score, "green", breakdown
    if score >= 60:
        return score, "yellow", breakdown
    return score, "red", breakdown


# ==============================================================================
# HABIT STREAKS
# ==============================================================================


def compute_habit_streaks(profile, yesterday_str):
    """Thin delegate to THE streak scan, `health.habit_streaks` (#2221) — as the daily brief does.

    #4362: this module carried its own pre-#2221 copy, which scored a habit the day's
    Habitify record did not name as a break. After "Walk 5k" was renamed upstream every
    day read as a tier-0 miss, so the stored `t0_perfect_streak` the recap card draws sat
    at 0. One definition now, rename-aware through `scoring_engine.habitify_reading`.
    """
    return habit_streaks.compute_habit_streaks(profile, yesterday_str, fetch_date)


# ==============================================================================
# DECIMAL SERIALIZATION HELPERS
# ==============================================================================


def _to_dec(val):
    if val is None:
        return None
    return Decimal(str(round(float(val), 4)))


def _deep_dec(obj):
    """Recursively convert floats/ints to Decimal for DynamoDB storage.
    DynamoDB requires all map keys to be strings — int keys (e.g. tier_status {0:, 1:, 2:})
    are coerced to str here.
    """
    if isinstance(obj, list):
        return [_deep_dec(i) for i in obj]
    if isinstance(obj, dict):
        return {str(k): _deep_dec(v) for k, v in obj.items()}
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, float):
        return Decimal(str(round(obj, 4))) if math.isfinite(obj) else None  # #5524: NaN/Inf never reach the write
    if isinstance(obj, int):
        return Decimal(str(obj))
    return obj


# ==============================================================================
# STORE HELPERS
# ==============================================================================


# Phase-3 canonical vitals + the protein window (#4343: its n) — the numeric fields
# `store_computed_metrics` writes from `vitals`, one tuple for the handler and the writer.
VITAL_FIELDS = ("recovery_pct", "hrv_ms", "rhr_bpm", "protein_g_avg", "protein_g_avg_days", "protein_g_target", "protein_g_floor")


def store_computed_metrics(
    date_str,
    day_grade_score,
    grade,
    component_scores,
    component_details,
    readiness_score,
    readiness_colour,
    streak_data,
    tsb,
    hrv_7d,
    hrv_30d,
    sleep_debt_7d_hrs,
    latest_weight,
    week_ago_weight,
    avatar_weight,
    source_fingerprints=None,
    tsb_load_basis=None,
    ctl=None,
    atl=None,
    weight_traj=None,
    vitals=None,
    readiness_components=None,
    diary_sessions=None,
):
    """Write computed_metrics record — primary output of this Lambda."""
    item = {
        "pk": USER_PREFIX + "computed_metrics",
        "sk": "DATE#" + date_str,
        "date": date_str,
        "day_grade_letter": grade,
        "readiness_colour": readiness_colour,
        "tier0_streak": Decimal(str(streak_data.get("tier0_streak", 0))),
        "tier01_streak": Decimal(str(streak_data.get("tier01_streak", 0))),
        "sleep_debt_7d_hrs": _to_dec(sleep_debt_7d_hrs) or Decimal("0"),
        "computed_at": datetime.now(timezone.utc).isoformat(),
        "algo_version": ALGO_VERSION,
    }
    # #4637: computed-at against the row's date — 1 on the scheduled run, >=2 on a late recompute.
    _lag = computed_lag_days(date_str, pacific_now().date())
    if _lag is not None:
        item["computed_lag_days"] = Decimal(str(_lag))
    # #1843 AC1: diary-day intervention flag — written whenever the caller passes a
    # count, INCLUDING 0 (honest absence, never a gap), so "diary_sessions" in item is
    # a reliable presence test for the correlation/hypothesis engines. Skipped only on
    # None (the sick-day path writes its own minimal record, never through here).
    if diary_sessions is not None:
        item["diary_sessions"] = Decimal(str(int(diary_sessions)))
    if day_grade_score is not None:
        item["day_grade_score"] = _to_dec(day_grade_score)
    if readiness_score is not None:
        item["readiness_score"] = _to_dec(readiness_score)
    # #492/M-4: the score's ACTUAL inputs, stored beside it so the cockpit can
    # show an honest breakdown instead of borrowing the day-grade component set.
    if readiness_components:
        item["readiness_components"] = _deep_dec(readiness_components)
    item.update(_deep_dec(hr_regime.computed_row_fields(date_str, (vitals or {}).get("hrv_basis"))))  # #4999
    for field, val in [
        ("tsb", tsb),
        ("ctl", ctl),  # Banister fitness (>=0) — stored so consumers stop reverse-engineering it from tsb
        ("atl", atl),  # Banister fatigue (>=0)
        ("hrv_7d", hrv_7d),
        ("hrv_30d", hrv_30d),
        ("latest_weight", latest_weight),
        ("week_ago_weight", week_ago_weight),
        ("avatar_weight", avatar_weight),
    ]:
        if val is not None:
            item[field] = _to_dec(val)

    # Weight trajectory (regression rate + suppressed-when-provisional projection) —
    # the authoritative numbers the brief/public_stats read instead of re-deriving.
    if weight_traj:
        item["weekly_rate_lbs"] = _to_dec(weight_traj.get("weekly_rate_lbs"))
        item["rate_provisional"] = bool(weight_traj.get("rate_provisional"))
        # #535: every claim carries its uncertainty — rate CI + goal-date range.
        if weight_traj.get("weekly_rate_ci_low") is not None:
            item["weekly_rate_ci_low"] = _to_dec(weight_traj["weekly_rate_ci_low"])
            item["weekly_rate_ci_high"] = _to_dec(weight_traj["weekly_rate_ci_high"])
            item["projection_confidence"] = _to_dec(weight_traj.get("projection_confidence"))
        if weight_traj.get("projected_goal_date"):
            item["projected_goal_date"] = weight_traj["projected_goal_date"]
        if weight_traj.get("projected_goal_date_earliest"):
            item["projected_goal_date_earliest"] = weight_traj["projected_goal_date_earliest"]
        if weight_traj.get("projected_goal_date_latest"):
            item["projected_goal_date_latest"] = weight_traj["projected_goal_date_latest"]
        if weight_traj.get("days_to_goal") is not None:
            item["days_to_goal"] = _to_dec(weight_traj["days_to_goal"])

    # Phase-3 canonical vitals + protein — the single chosen-day recovery/HRV/RHR and the
    # window protein avg+target+floor, units in the field names. Every surface (brief,
    # AI narrative, website, coaches) reads these — one number, never two ways on a page.
    if vitals:
        for field in VITAL_FIELDS:
            if vitals.get(field) is not None:
                item[field] = _to_dec(vitals[field])

        if vitals.get("protein_g_avg_since"):
            item["protein_g_avg_since"] = str(vitals["protein_g_avg_since"])

    # Component scores
    cs_dec = {k: Decimal(str(v)) for k, v in component_scores.items() if v is not None}
    if cs_dec:
        item["component_scores"] = cs_dec

    # Component details (nested — convert floats to Decimal)
    cd_dec = {k: _deep_dec(v) for k, v in component_details.items() if v}
    if cd_dec:
        item["component_details"] = cd_dec

    # Vice streaks
    vs = streak_data.get("vice_streaks", {})
    if vs:
        item["vice_streaks"] = {k: Decimal(str(v)) for k, v in vs.items()}

    # Source fingerprints — used for data-aware idempotency on subsequent runs
    if source_fingerprints:
        item["source_fingerprints"] = source_fingerprints

    # DI-1.2: which source(s) backed the TSB load (strava / hevy_fallback / mixed / none)
    if tsb_load_basis:
        item["tsb_load_basis"] = _deep_dec(tsb_load_basis)

    item = {k: v for k, v in item.items() if v is not None}

    # #3443: co-owned record — acwr-compute merges fields on at 16:55Z and this
    # from-scratch rebuild erased them nightly 08-24→09-01. Carry them through.
    carry_coowned_fields(table, item)

    # DATA-2: Use validate_item directly (no S3 client — compute partitions don't archive
    # to S3 on failure; they log and skip. validate_and_write requires s3_client != None.)
    try:
        from ingestion.ingestion_validator import validate_item as _vi

        _vr = _vi("computed_metrics", item, date_str)
        if _vr.should_skip_ddb:
            logger.error("[DATA-2] Skipping computed_metrics write for %s: %s", date_str, _vr.errors)
            return  # critical validation failure — don't write corrupt data
        if _vr.warnings:
            logger.warning("[DATA-2] computed_metrics warnings for %s: %s", date_str, _vr.warnings)
    except ImportError:
        pass  # validator not bundled — proceed without check
    except Exception as ve:
        logger.warning("[DATA-2] validate_item failed (proceeding with write): %s", ve)
    # Phase 3.3 (2026-05-16): tag with run_id + computed_at.
    item = tag_record(item, source_id="computed_metrics")
    try:
        table.put_item(Item=item)
    except Exception as ddb_err:
        logger.error(f"[ERROR] CRITICAL: computed_metrics DDB write failed: {ddb_err}")
        raise
    logger.info(
        "Stored computed_metrics: %s — grade=%s (%s) readiness=%s (%s) " "T0_streak=%s TSB=%s",
        date_str,
        day_grade_score,
        grade,
        readiness_score,
        readiness_colour,
        streak_data.get("tier0_streak", 0),
        tsb,
    )


def store_day_grade(date_str, total_score, grade, component_scores, weights, public_inputs=None):
    """Write day_grade record — preserves existing schema for MCP tool compatibility. ``public_inputs`` = (data,
    profile): the PUBLIC variant (health.day_grade_public, owner ruling 2026-11-05) is stored beside method 1."""
    try:
        from health import day_grade_public

        item = {
            "pk": USER_PREFIX + "day_grade",
            "sk": "DATE#" + date_str,
            "date": date_str,
            "total_score": Decimal(str(total_score)),
            "letter_grade": grade,
            "algorithm_version": ALGO_VERSION,
            "weights_snapshot": _deep_dec(weights) if weights else {},
            "computed_at": datetime.now(timezone.utc).isoformat(),
        }
        for comp, score in component_scores.items():
            if score is not None:
                item["component_" + comp] = Decimal(str(score))
        item.update(day_grade_public.stored_fields(public_inputs))  # {} when there are no inputs or the compute failed
        # ADR-058 (#1814): every write carries `phase` — an unstamped row passes the
        # default-deny read filter as CURRENT, so a row written between the reset's
        # tagger pass and genesis silently counted as an experiment day.
        item = tag_record(item, source_id="day_grade")
        # DATA-2: validate_item directly (no S3 client for compute partitions)
        try:
            from ingestion.ingestion_validator import validate_item as _vi

            _vr = _vi("day_grade", item, date_str)
            if _vr.should_skip_ddb:
                logger.error("[DATA-2] Skipping day_grade write for %s: %s", date_str, _vr.errors)
                return
            if _vr.warnings:
                logger.warning("[DATA-2] day_grade warnings for %s: %s", date_str, _vr.warnings)
        except ImportError:
            pass
        except Exception as ve:
            logger.warning("[DATA-2] day_grade validate_item failed (proceeding): %s", ve)
        table.put_item(Item=item)
        logger.info(f"Stored day_grade: {date_str} → {total_score} ({grade})")
    except Exception as e:
        logger.warning(f"store_day_grade failed: {e}")


def store_habit_scores(date_str, component_details, component_scores, vice_streaks, profile, tier0_streak=None):
    """Write habit_scores record — preserves existing schema for trending tool compatibility.

    #2242: `tier0_streak` (the running Tier-0 perfect-day streak this run already
    computed for computed_metrics) is persisted here as `t0_perfect_streak` — the
    field name every downstream reader already agrees on (/api/habit_streaks, the
    five streak badges in achievement_rules, the N-Day Streak ladder in
    milestone_ledger). Before this it was computed and dropped on the floor on this
    partition, so eleven awards read a permanent 0 and were structurally unearnable.
    """
    try:
        hd = component_details.get("habits_mvp", {})
        if not hd or hd.get("composite_method") not in ("tier_weighted", "core_set"):  # #5124: core_set = the armed core-12
            return
        t0 = hd.get("tier0", {})
        t1 = hd.get("tier1", {})
        vices = hd.get("vices", {})
        tier_status = hd.get("tier_status", {})
        missed_t0 = [name for name, done in tier_status.get(0, {}).items() if not done]

        registry = profile.get("habit_registry", {})
        all_status = {}
        for tier_habits in tier_status.values():
            all_status.update(tier_habits)

        synergy_groups = {}
        for h_name, meta in registry.items():
            sg = meta.get("synergy_group")
            if not sg or meta.get("status") != "active":
                continue
            synergy_groups.setdefault(sg, {"done": 0, "total": 0})
            synergy_groups[sg]["total"] += 1
            if all_status.get(h_name, False):
                synergy_groups[sg]["done"] += 1

        sg_pcts = {sg: round(counts["done"] / counts["total"], 3) for sg, counts in synergy_groups.items() if counts["total"] > 0}

        habit_score = component_scores.get("habits_mvp")
        item = {
            "pk": USER_PREFIX + "habit_scores",
            "sk": "DATE#" + date_str,
            "date": date_str,
            "scoring_method": "core_set_v1" if hd.get("composite_method") == "core_set" else "tier_weighted_v1",
            "tier0_done": t0.get("done", 0),
            "tier0_total": t0.get("total", 0),
            "tier1_done": t1.get("done", 0),
            "tier1_total": t1.get("total", 0),
            "vices_held": vices.get("held", 0),
            "vices_total": vices.get("total", 0),
            "computed_at": datetime.now(timezone.utc).isoformat(),
        }
        if habit_score is not None:
            item["composite_score"] = Decimal(str(habit_score))
        if t0.get("total"):
            item["tier0_pct"] = Decimal(str(round(t0["done"] / t0["total"], 3)))
        if t1.get("total"):
            item["tier1_pct"] = Decimal(str(round(t1["done"] / t1["total"], 3)))
        if missed_t0:
            item["missed_tier0"] = missed_t0
        if tier0_streak is not None:
            # Written even when 0 — an honest zero is the reset signal the streak
            # badges need, not an absence (ADR-104).
            item["t0_perfect_streak"] = Decimal(str(int(tier0_streak)))
        if vice_streaks:
            item["vice_streaks"] = _deep_dec(vice_streaks)
        if sg_pcts:
            item["synergy_groups"] = _deep_dec(sg_pcts)
        # #5124: the core-12 calculation set's day (core_done/known/total/pct, core_status, missed_core) — empty unarmed
        item.update(_deep_dec(core_habits.habit_scores_fields(hd.get("core"))))
        item = {k: v for k, v in item.items() if v is not None}
        # ADR-058 (#1814): phase-stamp — see store_day_grade above.
        item = tag_record(item, source_id="habit_scores")
        # DATA-2: validate_item for habit_scores (Item 3, R12)
        try:
            from ingestion.ingestion_validator import validate_item as _vi

            _vr = _vi("habit_scores", item, date_str)
            if _vr.should_skip_ddb:
                logger.error("[DATA-2] Skipping habit_scores write for %s: %s", date_str, _vr.errors)
                return
            if _vr.warnings:
                logger.warning("[DATA-2] habit_scores warnings for %s: %s", date_str, _vr.warnings)
        except ImportError:
            pass
        except Exception as ve:
            logger.warning("[DATA-2] habit_scores validate_item failed (proceeding): %s", ve)
        table.put_item(Item=item)
        logger.info(
            f"Stored habit_scores: {date_str} T0={t0.get('done', 0)}/{t0.get('total', 0)} T1={t1.get('done', 0)}/{t1.get('total', 0)}"
        )
    except Exception as e:
        logger.warning(f"store_habit_scores failed: {e}")


# ==============================================================================
# DATA ASSEMBLY
# ==============================================================================


def get_source_fingerprints(yesterday_str, sources=None):
    """Return dict of source → ingested_at timestamp for the key daily sources.

    Data-aware idempotency pattern
    ──────────────────────────────
    Rather than using a simple 'skip if computed today' guard (which would
    silently miss late-arriving data), this Lambda records a per-source
    ingestion timestamp fingerprint when it first runs.

    On the *next* invocation for the same date, fingerprints_changed() compares
    the stored timestamps against the current DDB records. If any source has a
    newer ingested_at (e.g. a delayed Whoop sync arriving after the 9:40 AM run),
    the Lambda recomputes from scratch — ensuring the Daily Brief always reflects
    the freshest available data without manual reruns.

    Fingerprint fields checked (in priority order):
      webhook_ingested_at  — Health Auto Export webhook writes
      ingested_at          — Scheduled Lambda writes (Strava, Habitify, etc.)
    """
    if sources is None:
        # TB7-16 / #3049: the set is DECLARED ONCE in the compute-input census
        # (common.input_manifest.COMPUTE_INPUTS) — this was a second copy, carried as
        # conformance debt since 2026-08-17 (#2844 ledger). Add a new source THERE and
        # both the recompute fingerprint and the freshness manifest pick it up.
        sources = list(COMPUTE_INPUTS["daily-metrics-compute"])
    fps = {}
    for src in sources:
        if src == "hevy":
            # DI-1.2: Hevy stores one record per workout under DATE#{date}#WORKOUT#{id},
            # so there's no plain DATE# item to fetch_date — query the day and take the
            # newest ingested_at across that day's sessions so a late Hevy sync still
            # triggers a recompute.
            ts = _hevy_day_fingerprint(yesterday_str)
            if ts:
                fps[src] = ts
            continue
        rec = fetch_date(src, yesterday_str)
        ts = (rec or {}).get("webhook_ingested_at") or (rec or {}).get("ingested_at")
        if ts:
            fps[src] = str(ts)
    return fps


def _hevy_day_fingerprint(date_str):
    """Newest ingested_at across a day's Hevy workout records (sub-keyed by WORKOUT#)."""
    try:
        r = table.query(
            KeyConditionExpression="pk = :pk AND begins_with(sk, :sk)",
            ExpressionAttributeValues={
                ":pk": USER_PREFIX + "hevy",
                ":sk": "DATE#" + date_str + "#WORKOUT#",
            },
        )
        stamps = [str(i.get("ingested_at")) for i in r.get("Items", []) if i.get("ingested_at")]
        return max(stamps) if stamps else None
    except Exception as e:
        logger.warning(f"_hevy_day_fingerprint({date_str}) failed: {e}")
        return None


def fingerprints_changed(stored_fps, current_fps):
    """Return True if any source in current_fps is newer than stored_fps.

    ISO string comparison is safe for UTC timestamps (lexicographic order matches
    chronological order when the format is consistent). A missing stored timestamp
    for a source that now has data also triggers recompute (new source appeared).
    """
    for src, current_ts in current_fps.items():
        stored_ts = stored_fps.get(src)
        if not stored_ts:
            return True  # new source appeared
        if current_ts > stored_ts:  # ISO string comparison works for UTC timestamps
            return True
    return False


def assemble_data(yesterday_str, profile):
    """Fetch all raw data needed for scoring (not HTML rendering).

    Returns (data_dict, hrv_7d_avg, hrv_30d_avg) so caller can store HRV avgs
    directly without re-deriving from the data dict.
    """
    t0_timer = time.time()
    # #4637: `today` is the TARGET's morning-after, not the wall clock. On the scheduled
    # run the two are the same day; on a late / back-filled recompute they are not, and
    # every window below ([today - N, target], the readiness input, the load model, the
    # weight trajectory and the protein window) must describe the target's period.
    # Nothing in this function may read the clock for a window —
    # tests/test_late_recompute_windows_4637.py fails if one does.
    today = window_anchor(yesterday_str)

    # Single-day records
    whoop = fetch_date("whoop", yesterday_str)
    sleep = normalize_whoop_sleep(whoop)
    apple = fetch_date("apple_health", yesterday_str)
    macrofactor = nutrition_logging.intake_day(fetch_date("macrofactor", yesterday_str))  # #6401: complete days only
    strava = fetch_date("strava", yesterday_str)
    habitify = fetch_date("habitify", yesterday_str)
    whoop_today = fetch_date("whoop", today.isoformat())
    journal_entries = fetch_journal_entries(yesterday_str)
    diary_sessions = compute_diary_sessions(journal_entries)  # #1843 AC1

    # Dedup Strava multi-device activities
    if strava and strava.get("activities"):
        orig = len(strava["activities"])
        strava["activities"] = dedup_activities(strava["activities"])
        deduped = len(strava["activities"])
        if deduped < orig:
            strava["activity_count"] = deduped
            strava["total_moving_time_seconds"] = sum(float(a.get("moving_time_seconds") or 0) for a in strava["activities"])
            logger.info(f"Dedup: {orig} → {deduped} Strava activities")

    # HRV averages. #4999: never across an HR regime marker (cut to the day after it, with its n),
    # never over an AF day (health.hr_regime.af_days — the device field is reduced to "excluded").
    hrv_30d_recs = fetch_range("whoop", (today - timedelta(days=30)).isoformat(), yesterday_str)
    _bl = hr_regime.trailing_baselines(hrv_30d_recs, ("hrv",), today, yesterday_str, fetch_range=fetch_range)
    (hrv_7d_vals, hrv_7d_basis), (hrv_30d_vals, hrv_30d_basis) = _bl[("hrv", 7)], _bl[("hrv", 30)]
    hrv_7d_avg = avg(hrv_7d_vals)
    hrv_30d_avg = avg(hrv_30d_vals)

    # TSB (60-day Banister). DI-1.2 Hevy-aware: Strava kJ stays authoritative, but
    # when Strava is paused/stale the Hevy duration proxy keeps training days nonzero
    # instead of collapsing fitness/fatigue to zero. tsb_load_basis records which.
    strava_60d = fetch_range("strava", (today - timedelta(days=60)).isoformat(), yesterday_str)
    hevy_60d = fetch_range("hevy", (today - timedelta(days=60)).isoformat(), yesterday_str)
    ctl, atl, tsb = compute_ctl_atl_tsb(strava_60d, today, hevy_60d)
    tsb_basis = tsb_load_basis(strava_60d, hevy_60d, today)

    # Sleep debt (7-day cumulative vs profile target)
    target_hrs = profile.get("sleep_target_hours_ideal", 7.5)
    sleep_7d = [normalize_whoop_sleep(r) for r in fetch_range("whoop", (today - timedelta(days=7)).isoformat(), yesterday_str)]
    sleep_debt_hrs = sum(max(0, target_hrs - (safe_float(s, "sleep_duration_hours") or target_hrs)) for s in sleep_7d)

    # Weight (latest + week-ago + avatar fallback)
    withings_7d = fetch_range("withings", (today - timedelta(days=7)).isoformat(), yesterday_str)
    withings_14d = fetch_range("withings", (today - timedelta(days=14)).isoformat(), yesterday_str)
    # #2221: was `next(...)` — the OLDEST reading in the 14-day window at or before
    # day-7, i.e. a figure that could be 14 days old under a name (`weight_delta_7d`)
    # that #1917 gave it FOR honesty — while daily_brief_lambda took the NEWEST such
    # reading off the same window. Both now resolve through the one helper.
    week_ago_weight = weight_recency.week_ago_weight(withings_14d, (today - timedelta(days=7)).isoformat())
    # BUG-01 (#783): weigh-ins are sporadic — a >7-day gap is routine, not an outage
    # (source_registry: 'a missing week is a lapse, not an outage'). latest_weight feeds
    # the ADR-104 grounding/honesty gate via canonical_facts; with only a 7-day lookback it
    # goes dark on the headline metric during normal gaps and fires false-positive canary
    # alarms. Fall back 14d then 30d so the gate actually covers weight. avatar_weight
    # (display) shares the same resolved value.
    latest_weight = latest_weight_lbs(withings_7d) or latest_weight_lbs(withings_14d)
    if not latest_weight:
        withings_30d = fetch_range("withings", (today - timedelta(days=30)).isoformat(), yesterday_str)
        latest_weight = latest_weight_lbs(withings_30d)
    avatar_weight = latest_weight

    # Weight trajectory (28d regression rate + suppressed-when-provisional projection) —
    # the ONE shared computation (weight_trend); the brief/public_stats read this, so the
    # rate is identical to the website's /api/journey instead of a divergent 7-day delta.
    # #4184: the RATE is experiment-scoped even though RAW_TIMESERIES fetches elsewhere in
    # this function are deliberately cross-phase (see fetch_range's docstring) — a flat
    # 28-day window reaches across the genesis into the prior cycle's weigh-ins, clearing
    # weight_trajectory's 21-day provisional floor on data the experiment hasn't earned yet.
    # The window (genesis-clamped, ending TODAY) and the series/current-weight resolution
    # are weight_trend's, shared with site_api_journey.journey(), so the two producers of
    # one number cannot drift apart again (the yesterday-ended window did, 2026-09-27).
    _goal = float(profile.get("goal_weight_lbs", 185.0))
    # #4637: the reference DAY is the anchor too (weight_trajectory only ever renders
    # `ref` as a day — its window cutoff and the projected goal date). Noon keeps a
    # fractional-day projection off the midnight boundary, the same for every run.
    _ref_dt = datetime(today.year, today.month, today.day, 12, tzinfo=PACIFIC)
    weight_traj = weight_trend.fetch_experiment_trajectory(fetch_range, today, EXPERIMENT_START_DATE, _goal, ref_dt=_ref_dt)

    # Habitify 7-day (tier-2 habit frequency scoring)
    habitify_7d = fetch_range("habitify", (today - timedelta(days=7)).isoformat(), yesterday_str)

    # Phase-3 canonical vitals — the chosen day's whoop (this record is keyed to the
    # complete day `yesterday_str`, so its vitals ARE that day's whoop). Stored with
    # explicit units in the field names so every consumer reads ONE recovery/HRV/RHR
    # and the brief can't show 30 in the headline while the prose says 86.
    primary_recovery_pct = safe_float(whoop, "recovery_score")
    primary_hrv_ms = safe_float(whoop, "hrv")
    primary_rhr_bpm = safe_float(whoop, "resting_heart_rate")

    # Protein: the window average is what the coaches narrate (the "stuck at ~140g"
    # read); store it here once, with the canonical target/floor from profile, so no
    # surface re-derives or invents the number (kills the 140/170/190 split at source).
    # #4343: through THE derivation /api/nutrition_overview serves (`avg_protein_g`) — the
    # genesis-floored window ending the Pacific today, with its n. The old 30-calendar-day
    # mean crossed the genesis (122.7 g vs the served 153.5 g over 21 logged days on 09-27).
    _pt_today = today.isoformat()
    _mf_rows = fetch_range("macrofactor", nutrition_logging.window_start(_pt_today, EXPERIMENT_START_DATE), _pt_today)
    _protein = nutrition_logging.protein_intake(_mf_rows, _pt_today, EXPERIMENT_START_DATE)
    protein_g_avg = _protein["avg_g"]
    protein_g_target = float(PLAN_DAILY_PROTEIN_MIN_G)
    protein_g_floor = float(PLAN_DAILY_PROTEIN_MIN_G)

    # #5124: the core-12's derived bases (steps, wake times, check-in state), each fail-soft to unknown
    core_inputs = core_habits.read_inputs(yesterday_str, whoop, apple, hrv_30d_recs, fetch_date=fetch_date, get_item=table.get_item)

    elapsed = time.time() - t0_timer
    logger.info(
        "Data assembled for %s in %.1fs — sources: %s",
        yesterday_str,
        elapsed,
        ", ".join(
            k
            for k, v in [
                ("whoop", whoop),
                ("macrofactor", macrofactor),
                ("apple", apple),
                ("strava", strava),
                ("habitify", habitify),
            ]
            if v
        ),
    )

    data = {
        "date": yesterday_str,
        "whoop": whoop,
        "whoop_today": whoop_today,
        "sleep": sleep,
        "apple": apple,
        "macrofactor": macrofactor,
        "strava": strava,
        # ADR-163: the day's Hevy workout rows (sk DATE#<day>#WORKOUT#<id>) — the movement score's walking
        # half reads Hevy walking/treadmill blocks beside Strava's walks, time-de-duplicated (#4068)
        "hevy": [r for r in hevy_60d if str(r.get("sk", "")).startswith("DATE#" + yesterday_str + "#")],
        "habitify": habitify,
        "habitify_7d": habitify_7d,
        "journal_entries": journal_entries,
        "diary_sessions": diary_sessions,  # #1843: honest int, 0 when no diary session that day
        "hrv": {
            "hrv_7d": hrv_7d_avg,
            "hrv_30d": hrv_30d_avg,
            "hrv_yesterday": safe_float(whoop, "hrv"),
        },
        "hrv_basis": {"hrv_7d_basis": hrv_7d_basis, "hrv_30d_basis": hrv_30d_basis},  # #4999: n, since, truncation, excluded count
        "tsb": tsb,
        "ctl": ctl,
        "atl": atl,
        "tsb_load_basis": tsb_basis,
        "sleep_debt_7d_hrs": round(sleep_debt_hrs, 1),
        "latest_weight": latest_weight,
        "week_ago_weight": week_ago_weight,
        "avatar_weight": avatar_weight,
        "weight_traj": weight_traj,
        # Phase-3 canonical vitals + protein (one source; units in the names)
        "recovery_pct": primary_recovery_pct,
        "hrv_ms": primary_hrv_ms,
        "rhr_bpm": primary_rhr_bpm,
        "protein_g_avg": protein_g_avg,
        "protein_g_avg_days": _protein["days"],  # #4343: the n and window the average is over
        "protein_g_avg_since": _protein["window_start"],
        "protein_g_target": protein_g_target,
        "protein_g_floor": protein_g_floor,
        "core_inputs": core_inputs,  # #5124: steps, wake times, check-in state for health.core_habits
    }
    return data, hrv_7d_avg, hrv_30d_avg


# ==============================================================================
# LAMBDA HANDLER
# ==============================================================================


def lambda_handler(event, context):
    if event.get("healthcheck"):
        return {"statusCode": 200, "body": "ok"}
    t0 = time.time()
    logger.info("Daily Metrics Compute v1.0.0 starting...")

    # Determine target date (default: yesterday; override via event for backfill/testing)
    if event.get("date"):
        yesterday_str = event["date"]
        logger.info(f"Override date: {yesterday_str}")
    else:
        today = pacific_now().date()
        yesterday_str = (today - timedelta(days=1)).isoformat()

    # Idempotency — data-aware: recompute if any source has updated since last run
    if not event.get("force"):
        existing = fetch_date("computed_metrics", yesterday_str)
        if existing:
            stored_fps = existing.get("source_fingerprints", {})
            current_fps = get_source_fingerprints(yesterday_str)
            if stored_fps and not fingerprints_changed(stored_fps, current_fps):
                logger.info(
                    "Already computed for %s (grade=%s) and inputs unchanged — skipping",
                    yesterday_str,
                    existing.get("day_grade_letter", "?"),
                )
                return {
                    "statusCode": 200,
                    "body": f"Already computed for {yesterday_str} (inputs unchanged)",
                    "day_grade_letter": existing.get("day_grade_letter"),
                    "skipped": True,
                }
            if not stored_fps:
                reason = "no fingerprint stored (legacy record)"
            else:
                changed = [s for s, ts in current_fps.items() if ts > stored_fps.get(s, "")]
                reason = f"newer data in: {', '.join(changed)}"
            logger.info(f"Recomputing {yesterday_str} — {reason}")

    # ── Sick day check ─────────────────────────────────────────────────────
    # If the target date is flagged as a sick/rest day, store a minimal record:
    #   - day_grade_letter = "sick" (not scored, excluded from trend charts)
    #   - Streak timers preserved from previous day (not broken, not advanced)
    #   - Anomaly alerts will be suppressed separately by anomaly_detector
    try:
        from health.sick_day_checker import check_sick_day as _check_sick

        _sick_rec = _check_sick(table, USER_ID, yesterday_str)
    except ImportError:
        _sick_rec = None

    if _sick_rec:
        _sick_reason = _sick_rec.get("reason") or "sick day"
        logger.info(f"Sick day flagged for {yesterday_str} ({_sick_reason}) — storing sick record")

        # Load previous day's computed_metrics to preserve streak values
        _dt_y = datetime.strptime(yesterday_str, "%Y-%m-%d")
        _prev_date = (_dt_y - timedelta(days=1)).strftime("%Y-%m-%d")
        _prev_cm = fetch_date("computed_metrics", _prev_date)
        _t0_streak = int(float(_prev_cm.get("tier0_streak", 0))) if _prev_cm else 0
        _t01_streak = int(float(_prev_cm.get("tier01_streak", 0))) if _prev_cm else 0
        _vice_streaks = {k: int(float(v)) for k, v in _prev_cm.get("vice_streaks", {}).items()} if _prev_cm else {}

        _sick_item = {
            "pk": USER_PREFIX + "computed_metrics",
            "sk": "DATE#" + yesterday_str,
            "date": yesterday_str,
            "day_grade_letter": "sick",
            "sick_day": True,
            "sick_day_reason": _sick_reason,
            "readiness_colour": "gray",
            "tier0_streak": Decimal(str(_t0_streak)),
            "tier01_streak": Decimal(str(_t01_streak)),
            "sleep_debt_7d_hrs": Decimal("0"),
            "computed_at": datetime.now(timezone.utc).isoformat(),
            "algo_version": ALGO_VERSION,
        }
        _lag = computed_lag_days(yesterday_str, pacific_now().date())  # #4637: the sick-day row carries the same mark
        if _lag is not None:
            _sick_item["computed_lag_days"] = Decimal(str(_lag))
        if _vice_streaks:
            _sick_item["vice_streaks"] = {k: Decimal(str(v)) for k, v in _vice_streaks.items()}

        # #3443: the other from-scratch rebuild — same co-owned carry (see above).
        carry_coowned_fields(table, _sick_item)

        try:
            table.put_item(Item=_sick_item)
        except Exception as ddb_err:
            logger.error(f"[ERROR] Sick day record write failed: {ddb_err}")
            raise
        logger.info(f"Sick day record stored for {yesterday_str} — streaks preserved (T0={_t0_streak} T01={_t01_streak})")
        return {
            "statusCode": 200,
            "body": f"Sick day {yesterday_str}: computed_metrics stored with grade='sick'",
            "day_grade_letter": "sick",
            "sick_day": True,
            "tier0_streak": _t0_streak,
            "tier01_streak": _t01_streak,
        }

    profile = fetch_profile()
    if not profile:
        # RAISE (not return 500): this is a scheduled async invocation, so a returned
        # dict is seen as SUCCESS — the failure would vanish (no Errors metric, no DLQ,
        # no alarm). Raising surfaces it. (Elite review 2026-06-15, silent-failure class)
        raise RuntimeError("daily-metrics-compute: no profile found — aborting")

    # ── Capture source fingerprints before assembling (same fetches, cached by DDB) ──
    source_fps = get_source_fingerprints(yesterday_str)
    logger.info(f"Source fingerprints: {source_fps}")

    # ── Assemble raw data ──
    data, hrv_7d_avg, hrv_30d_avg = assemble_data(yesterday_str, profile)

    # ── Day grade ──
    day_grade_score, grade, component_scores, component_details = scoring_engine.compute_day_grade(data, profile)
    logger.info("Day grade: %s (%s) %s", day_grade_score, grade, {c: s for c, s in component_scores.items() if s is not None})

    # ── Readiness ──
    # #543: load the personal percentile bands once (floor-guarded read; {} on miss → the
    # HRV sub-score cleanly falls back to the hand-set map).
    baselines = personal_baselines.load_baselines(table, USER_PREFIX)
    readiness_score, readiness_colour, readiness_components = compute_readiness(data, baselines)
    logger.info(f"Readiness: {readiness_score} ({readiness_colour})")

    # ── Habit streaks ──
    streak_data = compute_habit_streaks(profile, yesterday_str)
    logger.info(
        "Streaks: T0=%s T01=%s vices=%s",
        streak_data["tier0_streak"],
        streak_data["tier01_streak"],
        {k: v for k, v in streak_data["vice_streaks"].items() if v > 0},
    )

    # ── Store all three partitions ──
    store_computed_metrics(
        yesterday_str,
        day_grade_score,
        grade,
        component_scores,
        component_details,
        readiness_score,
        readiness_colour,
        streak_data,
        data.get("tsb"),
        hrv_7d_avg,
        hrv_30d_avg,
        data.get("sleep_debt_7d_hrs", 0),
        data.get("latest_weight"),
        data.get("week_ago_weight"),
        data.get("avatar_weight"),
        source_fingerprints=source_fps,
        tsb_load_basis=data.get("tsb_load_basis"),
        ctl=data.get("ctl"),
        atl=data.get("atl"),
        weight_traj=data.get("weight_traj"),
        readiness_components=readiness_components,
        diary_sessions=data.get("diary_sessions"),
        vitals={k: data.get(k) for k in VITAL_FIELDS + ("protein_g_avg_since", "hrv_basis")},
    )

    if day_grade_score is not None:
        store_day_grade(
            yesterday_str,
            day_grade_score,
            grade,
            component_scores,
            profile.get("day_grade_weights", {}),
            public_inputs=(data, profile),  # owner ruling 2026-11-05: the public variant is computed beside method 1
        )

    store_habit_scores(
        yesterday_str,
        component_details,
        component_scores,
        streak_data.get("vice_streaks", {}),
        profile,
        tier0_streak=streak_data.get("tier0_streak", 0),
    )

    # CLEANUP-1 complete (v3.7.28): write_composite_scores() removed per ADR-025.
    # All composite fields live in computed_metrics. composite_scores partition
    # retained in DynamoDB for historical records but no longer written to.

    # ── #1624: achievement first-earn sweep ────────────────────────────────
    # Must run AFTER store_habit_scores above — the streak and days-tracked
    # signals read the record this run just wrote. This is the ONLY writer of
    # SOURCE#achievements; /api/achievements reads it and never writes (a core
    # data query must not write, CLAUDE.md).
    first_earns_written = sweep_achievement_first_earns(profile)

    # ── #1626: milestone event-ledger sweep ────────────────────────────────
    # After the achievements sweep, same fresh-data reasoning. The ONLY writer
    # of SOURCE#milestones; consumers (#1628) read the ledger and never derive
    # "a milestone happened" from a live threshold comparison.
    milestones_announced = sweep_milestone_ledger()

    elapsed = time.time() - t0
    logger.info("Done in %.1fs", elapsed)

    return {
        "statusCode": 200,
        "body": f"Daily metrics computed for {yesterday_str}: {day_grade_score} ({grade})",
        "date": yesterday_str,
        "day_grade_score": day_grade_score,
        "day_grade_letter": grade,
        "readiness_score": readiness_score,
        "readiness_colour": readiness_colour,
        "tier0_streak": streak_data["tier0_streak"],
        "tier01_streak": streak_data["tier01_streak"],
        "first_earns_written": first_earns_written,
        "milestones_announced": milestones_announced,
        "elapsed_seconds": round(elapsed, 1),
    }
