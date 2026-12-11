"""
Anomaly Detector Lambda — v2.5.0 (TB7-21: raise Z-floor to 2.0, reduce single-day FP rate)
Fires at 8:05am PT daily (config/schedules.json) — after enrichment, before daily brief.

v2.5.0 Changes:
  - CV_THRESHOLDS: floor raised from Z=1.5/1.75 to Z=2.0 across all buckets
    (TB7-21 / Henning: at 13 metrics, Z=1.5 floor produced ~42% daily FP rate)
    New table: high variability CV>=0.30 → Z=2.5, medium CV>=0.15 → Z=2.0, low → Z=2.0
  - detector_version bumped to 2.5.0

v2.4.0 Changes:
  - LOG_TRANSFORM_METRICS: HRV Z-score now computed on log(HRV) — reduces false high-HRV
    flags and makes low-HRV detection more statistically precise (lognormal distribution)
  - compute_baseline accepts log_transform param; mean/SD computed in log domain
  - check_anomalies applies log() to yesterday_val for LOG_TRANSFORM_METRICS before Z calc
  - Flagged dict gains log_transform (bool) and distribution_note fields for transparency
  - display values (yesterday_val, baseline_mean, baseline_sd, pct_from_mean) remain in
    original units — only the Z-score computation moves to log domain
  - detector_version bumped to 2.4.0

v2.3.0 Changes:
  - _check_sustained_streaks(): detects metrics flagged 3+ consecutive days (same direction)
  - Sick/travel days = streak BREAK (not just suppression)
  - Training load covariate for HRV/RHR streaks (ATL vs CTL + recovery score joint condition)
  - Sleep metric deduplication (keep most clinically meaningful when multiple streak together)
  - Sustained alert email: yellow accent, softer language, behavioral interpretation frame
  - write_anomaly_record: additive sustained_metrics + sustained_alert_sent fields
  - Fixed duplicate sick_mode block in lambda_handler
  - detector_version bumped to 2.3.0

v2.2.0 Changes:
  - Sick day suppression (sick_day_checker integration)

v2.1.0 Changes:
  - Travel awareness: checks travel partition before alerting
  - If traveling: still detects anomalies, writes record, but SUPPRESSES alert email
  - Anomaly record tagged with travel_mode=True and travel_destination
  - New severity level: "travel_suppressed"

v2.0.0 Changes:
  - Per-metric learned thresholds based on coefficient of variation (CV)
  - Day-of-week normalization for weekday vs weekend patterns (steps, tasks, habits)
  - Minimum absolute change filters (weight ±1.5 lbs, steps ±2000)
  - Learned thresholds stored in DynamoDB record for transparency
  - Updated metrics: chronicling→habitify, added Body Battery, caffeine

Logic:
  1. Check travel partition — if yesterday was a travel day, flag for suppression
  2. Fetch yesterday's values for 13 key metrics across 7 sources
  3. Compute 30-day rolling mean + SD for each metric
  4. Compute coefficient of variation (CV) → adaptive Z threshold
  5. Day-of-week normalization for lifestyle-variable metrics
  6. Minimum absolute change filter prevents noise on stable metrics
  7. Check sustained streaks (3+ consecutive days same metric + direction)
  8. If 2+ flagged metrics span 2+ sources AND not traveling → multi-source anomaly
  9. Write anomaly record to DynamoDB (always — even if no anomaly)
  10. If multi-source anomaly and NOT traveling: Haiku hypothesis + alert email
  11. If sustained streaks detected: separate trend alert email
"""

import json
import logging
import math
import os
import statistics
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import boto3
from common import send_ledger  # #3113 / DIL-025: the durable replay guard
from common.macrofactor_fields import intake_window  # #5431: intake reads bounded at the Pacific today
from common.metric_truth import resolve, resolve_by_date, sources_for  # #4630: the ONE multi-source resolver
from common.send_guard import guarded_send_email, is_dry_run  # #2222: SES send-suppressor gate
from health import illness_triad  # #4978: the owner-only early-illness/overload triad — its own row, never this mail
from ingestion.source_registry import METRIC_TRUTH  # #4630: metrics resolved per day across sources

_logger_std = logging.getLogger()
_logger_std.setLevel(logging.INFO)

# AI-3: Output validation
try:
    from ai.ai_output_validator import AIOutputType, validate_ai_output

    _HAS_AI_VALIDATOR = True
except ImportError:
    _HAS_AI_VALIDATOR = False

# OBS-1: Structured logger
try:
    from common.platform_logger import get_logger

    logger = get_logger("anomaly-detector")
except ImportError:
    import logging as _log

    logger = _log.getLogger("anomaly-detector")
    logger.setLevel(_log.INFO)

# ── AWS clients ───────────────────────────────────────────────────────────────

# ── Config (env vars with backwards-compatible defaults) ──
REGION = os.environ.get("AWS_REGION", "us-west-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "life-platform")
USER_ID = os.environ.get("USER_ID", "matthew")

dynamodb = boto3.resource("dynamodb", region_name=REGION)
table = dynamodb.Table(TABLE_NAME)
ses = boto3.client("sesv2", region_name=REGION)
secrets = boto3.client("secretsmanager", region_name=REGION)

# AI model constant — read from env so model can be updated without redeployment
from ai.model_routing import model_for  # noqa: E402 — #4770: the one model registry

AI_MODEL_HAIKU = model_for("anomaly_detector")

RECIPIENT = "awsdev@mattsusername.com"
SENDER = "awsdev@mattsusername.com"
MIN_BASELINE_DAYS = 7

# #2179: single source of truth for the detector version — both the DDB write and
# the HTTP response body must reference this constant, never a hand-typed literal
# (they had drifted to 2.5.0 vs 2.3.0).
DETECTOR_VERSION = "2.5.0"

# ── Adaptive threshold configuration ─────────────────────────────────────────
# TB7-21 (2026-03-13): Raised floor from 1.5/1.75 to Z=2.0 across all CV buckets.
# At 13 metrics, Z=1.5 floor yields ~42% daily FP rate. Z=2.0 floor drops it to ~2.3% per metric.
# Sustained streak tracker (DDB history) is unaffected by this change.
CV_THRESHOLDS = [
    (0.30, 2.5),  # high variability → Z=2.5
    (0.15, 2.0),  # medium variability → Z=2.0
    (0.0, 2.0),  # low variability → Z=2.0
]

MIN_ABSOLUTE_CHANGE = {
    "weight_lbs": 1.5,
    "steps": 2000,
    "resting_heart_rate": 3,
    "blood_pressure_systolic": 8,
    "blood_pressure_diastolic": 5,
}

# #2271: these are METRICS *field* names, so they must move in lockstep with
# METRICS below — "tasks_completed" here named a field METRICS no longer emits
# (and the todoist record never carried), which would silently drop the
# day-of-week normalisation this set exists to apply. Guarded by
# tests/test_todoist_reader_writer_contract.py.
DOW_NORMALIZED_METRICS = {"steps", "completed_count", "completion_pct"}

# Metrics where Z-scoring should be performed on log(value) rather than raw value.
# HRV is right-skewed / lognormal: raw Z-scores over-alert on high-HRV days and
# under-calibrate on low-HRV days. Log-domain Z-scoring corrects this.
# Add a metric here only if its distribution is verifiably right-skewed from your data.
LOG_TRANSFORM_METRICS = {"hrv"}

STEPS_TRUTH_SOURCE = METRIC_TRUTH["steps"]["truth_source"]  # steps-truth: the registry facet itself

# 4th element (low_is_bad): True=flag LOW values, False=flag HIGH, None=flag either direction
METRICS = [
    ("whoop", "recovery_score", "Recovery Score", True),
    ("whoop", "hrv", "HRV", True),
    ("whoop", "resting_heart_rate", "Resting Heart Rate", False),
    ("whoop", "sleep_quality_score", "Sleep Score", True),
    ("whoop", "sleep_efficiency_percentage", "Sleep Efficiency", True),
    ("withings", "weight_lbs", "Weight", None),
    # #4630: steps resolve per day through common.metric_truth (registry METRIC_TRUTH facet);
    # the source named here is the facet's truth source, and a flag carries the day's WINNER.
    (STEPS_TRUTH_SOURCE, "steps", "Steps", True),
    ("apple_health", "walking_speed_mph", "Walking Speed", True),
    ("apple_health", "walking_asymmetry_pct", "Walking Asymmetry", False),
    # #2271: field was "tasks_completed", which todoist_lambda has never
    # written — safe_float() returned None for it on every run, so this metric
    # `continue`d out of check_anomalies before any baseline was computed and
    # todoist anomaly detection has been dark since it was added.
    ("todoist", "completed_count", "Tasks Completed", True),
    ("habitify", "completion_pct", "P40 Habits", True),
    ("garmin", "body_battery_high", "Body Battery", True),
    ("garmin", "avg_stress", "Garmin Stress", False),
    ("apple_health", "blood_pressure_systolic", "BP Systolic", False),
    ("apple_health", "blood_pressure_diastolic", "BP Diastolic", False),
]

# #2179: sleep-metric dedup set for _check_sustained_streaks — deliberately hoisted
# to a module constant (guard the SET, not one call site) so it's directly testable
# against METRICS. Must name real fields METRICS actually emits — a prior version
# named "sleep_score"/"sleep_performance", which METRICS never produces (the real
# sleep fields are sleep_quality_score and sleep_efficiency_percentage), so the
# dedup this set exists to perform could never fire.
SLEEP_DEDUP_FIELDS = {"sleep_efficiency_percentage", "sleep_quality_score"}


# ══════════════════════════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════════════════════════


from common.digest_utils import d2f, safe_float  # shared bundled helpers (#970)
from common.pacific_time import pacific_now  # #2817: THE Pacific frame — DATE#/day keys name Pacific calendar days
from common.strava_read_seam import strava_read_seam  # #4419: multi-device strava duplicates removed at the read

# ── Travel awareness (v2.1.0) ─────────────────────────────────────────────────
TRAVEL_PK = f"USER#{USER_ID}#SOURCE#travel"


def _check_travel(date_str):
    """Check if date falls within an active trip. Returns trip dict or None."""
    try:
        resp = table.query(
            KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
            ExpressionAttributeValues={":pk": TRAVEL_PK, ":prefix": "TRIP#"},
        )
        for item in resp.get("Items", []):
            item = d2f(item)
            start = item.get("start_date", "")
            end = item.get("end_date") or "9999-12-31"
            if start <= date_str <= end:
                return item
        return None
    except Exception as e:
        logger.warning(f"Travel check failed: {e}")
        return None


def fetch_date(source, date_str):
    try:
        r = table.get_item(Key={"pk": f"USER#{USER_ID}#SOURCE#{source}", "sk": f"DATE#{date_str}"})
        return strava_read_seam(source, d2f(r.get("Item") or {}))
    except Exception:
        return {}


def fetch_range(source, start, end):
    """Read a source's DATE# rows between `start` and `end`, CROSS-PHASE (#2081).

    ADR-058 hides phase=pilot rows by default, and the experiment reset tags every
    pre-genesis row phase=pilot (ADR-077) — so a phase-filtered read here saw only
    the days elapsed since genesis. This function's only consumer is
    compute_baseline(), which needs MIN_BASELINE_DAYS (7) points out of a 30-day
    window: for the first week of every cycle it therefore got fewer than 7 and
    returned None on every metric (anomaly detection entirely OFF), and from day 8
    to day 30 it computed the SD over a truncated window — an artificially tight SD
    that makes the detector over-fire on ordinary variance.

    A rolling statistical baseline describes the BODY's variance, which does not
    reset when the experiment does. Every source in METRICS is classed
    RAW_TIMESERIES by phase_taxonomy (kept across resets by contract, "current
    experiment views are GENESIS-ANCHORED … not hidden"), so what bounds this read
    is the `sk BETWEEN` window below, not the phase tag. Guarded by
    tests/test_genesis_blind_reads_2080_2081.py.
    """
    _w = intake_window(source, start, end)  # #5431: never read an intake source past the Pacific today
    if _w is None:
        return []
    start, end = _w
    try:
        from experiment.phase_filter import with_phase_filter

        r = table.query(
            **with_phase_filter(
                {
                    "KeyConditionExpression": "pk = :pk AND sk BETWEEN :s AND :e",
                    "ExpressionAttributeValues": {":pk": f"USER#{USER_ID}#SOURCE#{source}", ":s": f"DATE#{start}", ":e": f"DATE#{end}~"},
                },
                include_pilot=True,  # #2081: cross-phase rolling baseline
            )
        )
        return strava_read_seam(source, [d2f(item) for item in r.get("Items", [])])
    except Exception:
        return []


def is_weekend(date_str):
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        return dt.weekday() >= 5
    except Exception:
        return False


# ══════════════════════════════════════════════════════════════════════════════
# ADAPTIVE THRESHOLD LEARNING
# ══════════════════════════════════════════════════════════════════════════════


def compute_adaptive_threshold(cv):
    for cv_floor, z_threshold in CV_THRESHOLDS:
        if cv >= cv_floor:
            return z_threshold
    return 1.5


def _baseline_records(source, field, start, end):
    """The baseline window's rows for (source, field). A metric with a registry truth facet
    (steps, #4630) is resolved per day across ALL its sources — `source` is ignored — and
    handed back as `{date, field}` rows, so the baseline and the observation share one truth."""
    if field not in METRIC_TRUTH:
        return fetch_range(source, start, end)
    resolved = resolve_by_date(field, {src: fetch_range(src, start, end) for src in sources_for(field)})
    return [{"date": d, field: r.value} for d, r in sorted(resolved.items()) if r.value is not None]


def compute_baseline(source, field, end_date, lookback_days=30, dow_normalize=False, target_is_weekend=False, log_transform=False):
    """Compute rolling baseline mean, SD, CV, and adaptive Z-threshold.

    Args:
        log_transform: if True, compute mean/SD on log(values) rather than raw values.
            Used for lognormal metrics (currently: HRV). The returned mean/SD are in log
            domain — callers must apply the same transform to the observation before
            computing a Z-score. Display values should always be back-converted to original
            units by the caller.
    """
    start = (end_date - timedelta(days=lookback_days)).isoformat()
    end = (end_date - timedelta(days=1)).isoformat()
    records = _baseline_records(source, field, start, end)

    if dow_normalize:
        weekday_vals = []
        weekend_vals = []
        for r in records:
            v = safe_float(r, field)
            if v is None:
                continue
            d = r.get("date") or r.get("sk", "").replace("DATE#", "")
            if is_weekend(d):
                weekend_vals.append(v)
            else:
                weekday_vals.append(v)
        vals = weekend_vals if target_is_weekend else weekday_vals
        baseline_type = "weekend" if target_is_weekend else "weekday"
    else:
        vals = [safe_float(r, field) for r in records]
        vals = [v for v in vals if v is not None]
        baseline_type = "rolling_30d"

    if len(vals) < MIN_BASELINE_DAYS:
        return None, None, None, None, len(vals), baseline_type

    # Log-domain computation for lognormal metrics (e.g. HRV).
    # CV and z_threshold are derived from original-scale values so the adaptive
    # threshold logic stays comparable across all metrics.
    if log_transform:
        safe_vals = [v for v in vals if v > 0]
        if len(safe_vals) < MIN_BASELINE_DAYS:
            return None, None, None, None, len(safe_vals), baseline_type
        log_vals = [math.log(v) for v in safe_vals]
        mean = statistics.mean(log_vals)  # log-domain mean
        sd = statistics.stdev(log_vals) if len(log_vals) > 1 else 0
        # CV still computed in original domain for consistent adaptive-threshold logic
        orig_mean = statistics.mean(safe_vals)
        orig_sd = statistics.stdev(safe_vals) if len(safe_vals) > 1 else 0
        cv = (orig_sd / orig_mean) if orig_mean != 0 else 0
    else:
        mean = statistics.mean(vals)
        sd = statistics.stdev(vals) if len(vals) > 1 else 0
        cv = (sd / mean) if mean != 0 else 0

    z_threshold = compute_adaptive_threshold(cv)
    return mean, sd, cv, z_threshold, len(vals), baseline_type


def check_anomalies(yesterday_str, today):
    flagged = []
    yesterday_date = datetime.strptime(yesterday_str, "%Y-%m-%d").date()
    yesterday_is_weekend = is_weekend(yesterday_str)

    records_cache = {}
    sources_needed = set(source for source, _, _, _ in METRICS) | {s for _, f, _, _ in METRICS if f in METRIC_TRUTH for s in sources_for(f)}
    for source in sources_needed:
        records_cache[source] = fetch_date(source, yesterday_str)

    for source, field, label, low_is_bad in METRICS:
        if field in METRIC_TRUTH:
            # #4630: the day's value through the ONE resolver; the flag names the winning source.
            _res = resolve(field, {s: records_cache.get(s) for s in sources_for(field)})
            yesterday_val, source = _res.value, (_res.source or source)
        else:
            yesterday_val = safe_float(records_cache[source], field)
        if yesterday_val is None:
            continue

        dow_normalize = field in DOW_NORMALIZED_METRICS
        log_transform = field in LOG_TRANSFORM_METRICS

        mean, sd, cv, z_threshold, sample_size, baseline_type = compute_baseline(
            source,
            field,
            yesterday_date,
            dow_normalize=dow_normalize,
            target_is_weekend=yesterday_is_weekend,
            log_transform=log_transform,
        )

        if mean is None or sd is None:
            continue
        if sd == 0:
            continue

        # For log-transform metrics: Z is computed in log domain.
        # Absolute-change filter and display values stay in original units.
        if log_transform and yesterday_val > 0:
            z_val = math.log(yesterday_val)  # log-domain observation
        else:
            z_val = yesterday_val

        z = (z_val - mean) / sd
        abs_change = abs(yesterday_val - (math.exp(mean) if log_transform else mean))

        min_abs = MIN_ABSOLUTE_CHANGE.get(field, 0)
        if abs_change < min_abs:
            continue

        is_anomalous = False
        direction = None

        if low_is_bad is True:
            if z <= -z_threshold:
                is_anomalous = True
                direction = "low"
        elif low_is_bad is False:
            if z >= z_threshold:
                is_anomalous = True
                direction = "high"
        else:
            if abs(z) >= z_threshold:
                is_anomalous = True
                direction = "low" if z < 0 else "high"

        if is_anomalous:
            # Display mean/SD in original units for readability regardless of transform.
            display_mean = round(math.exp(mean) if log_transform else mean, 1)
            display_sd = round(
                # Approximate original-unit SD from log-domain SD via delta method: σ_orig ≈ μ_orig * σ_log
                math.exp(mean) * sd if log_transform else sd,
                1,
            )
            flagged.append(
                {
                    "source": source,
                    "field": field,
                    "label": label,
                    "yesterday_val": round(yesterday_val, 1),
                    "baseline_mean": display_mean,
                    "baseline_sd": display_sd,
                    "z_score": round(z, 2),
                    "direction": direction,
                    "pct_from_mean": round(((yesterday_val - display_mean) / display_mean) * 100, 1) if display_mean != 0 else 0,
                    "cv": round(cv, 3) if cv is not None else None,
                    "z_threshold": z_threshold,
                    "baseline_type": baseline_type,
                    "sample_size": sample_size,
                    "log_transform": log_transform,
                    "distribution_note": "lognormal_z" if log_transform else "gaussian_approx",
                }
            )

    return flagged


def is_multi_source(flagged):
    sources = set(f["source"] for f in flagged)
    return len(sources) >= 2


# ══════════════════════════════════════════════════════════════════════════════
# HAIKU — ROOT CAUSE HYPOTHESIS
# ══════════════════════════════════════════════════════════════════════════════

HYPOTHESIS_PROMPT = """You are a health data analyst. Matthew's life platform detected anomalies across multiple data sources yesterday.

ANOMALOUS METRICS:
{anomalies_json}

ADDITIONAL CONTEXT (yesterday's full data):
{context_json}

Your job: write a concise root cause hypothesis in 2-3 sentences.

Rules:
- Reference specific numbers (e.g. "HRV dropped to 42ms vs your 61ms baseline")
- Propose the most likely causal chain connecting the anomalies
- If one anomaly likely caused another, say so explicitly
- End with ONE specific, actionable recommendation for today
- No bullet points, no headers, no markdown — flowing prose only
- Max 80 words total

Write the hypothesis now."""


def build_context(yesterday_str):
    sources = ["whoop", "eightsleep", "withings", "strava", "todoist", "habitify", "macrofactor", "garmin"]
    context = {"date": yesterday_str}
    for source in sources:
        rec = fetch_date(source, yesterday_str)
        if rec:
            clean = {
                k: v
                for k, v in rec.items()
                if k not in ("pk", "sk", "activities", "food_log", "habits", "workouts") and not isinstance(v, list)
            }
            context[source] = clean
    return context


def call_anthropic_with_retry(req, timeout=30, max_attempts=None, backoff_s=None):
    """Phase 3.4 (2026-05-16): delegated to retry_utils.call_anthropic_raw.
    Retry is the one policy, bedrock_client.invoke_with_retry (#4279) — no loop here.
    Also emits per-Lambda CloudWatch token + failure metrics.
    Signature kept for callers; max_attempts/backoff_s args ignored.
    """
    from common.retry_utils import call_anthropic_raw

    return call_anthropic_raw(req, timeout=timeout)


def call_haiku_hypothesis(flagged, context):
    body = {
        "model": AI_MODEL_HAIKU,
        "max_tokens": 250,
        "messages": [
            {
                "role": "user",
                "content": HYPOTHESIS_PROMPT.format(
                    anomalies_json=json.dumps(flagged, indent=2), context_json=json.dumps(context, indent=2)
                ),
            }
        ],
    }
    resp = call_anthropic_with_retry(body, timeout=25)  # #6351: the Messages dict, no vendor-API Request wrapper
    return resp["content"][0]["text"].strip()


# ══════════════════════════════════════════════════════════════════════════════
# SUSTAINED ANOMALY TRACKING  (IC-19 Deliverable 2 — Board v2 spec)
# ══════════════════════════════════════════════════════════════════════════════


def _check_sustained_streaks(yesterday_str, today_flagged):
    """Detect metrics that have been flagged in the same direction for 3+ consecutive days.

    Design rules (Board v2):
    - Reads last 6 days of SOURCE#anomalies records.
    - Sick OR travel days = streak BREAK (resets counter to zero). (Jin)
    - 3+ consecutive days same metric + same direction → sustained_single_source label.
    - HRV/RHR escalation: check yesterday's computed_metrics ATL vs CTL (Henning/Chen).
      Use yesterday's record — timing safe (anomaly detector runs 9:05 AM, computed
      metrics written 9:40 AM yesterday; yesterday's record is always available).
    - If streak-read DDB query fails, Lambda must still proceed. (Jin: non-fatal wrapping)
    - Sleep metrics: deduplicate to most clinically meaningful metric when multiple
      sleep metrics streak simultaneously. (Park)

    Args:
        yesterday_str: YYYY-MM-DD
        today_flagged:  list of flagged dicts from check_anomalies (today's single-day flags)

    Returns:
        list of sustained dicts:
            {metric, label, source, direction, streak_days, severity, training_context}
    """
    # ── 1. Read last 6 days of anomaly records (non-fatal) ──
    try:
        yest_dt = datetime.strptime(yesterday_str, "%Y-%m-%d").date()
        start_6d = (yest_dt - timedelta(days=6)).isoformat()

        pk = f"USER#{USER_ID}#SOURCE#anomalies"
        from experiment.phase_filter import with_phase_filter

        resp = table.query(
            **with_phase_filter(
                {
                    "KeyConditionExpression": "pk = :pk AND sk BETWEEN :s AND :e",
                    "ExpressionAttributeValues": {
                        ":pk": pk,
                        ":s": f"DATE#{start_6d}",
                        ":e": f"DATE#{yesterday_str}",
                    },
                }
            )
        )
        history = {item["date"]: item for item in resp.get("Items", [])}
    except Exception as e:
        logger.warning(f"_check_sustained_streaks: DDB read failed (non-fatal, falling back to single-day): {e}")
        return []  # Jin: never silences primary anomaly alert

    if not history:
        return []

    # ── 2. Build per-metric streak counters ──
    # Index today's flagged by (field, direction) for lookup
    today_by_key = {(f["field"], f["direction"]): f for f in today_flagged}

    # Collect all unique (field, direction) combos seen across history + today
    all_metric_keys = set(today_by_key.keys())
    for day_rec in history.values():
        for m in day_rec.get("anomalous_metrics") or []:
            all_metric_keys.add((m.get("field", ""), m.get("direction", "")))

    sustained = []

    for field, direction in all_metric_keys:
        if not field or not direction:
            continue

        # Walk backwards from yesterday, counting consecutive days this (field, direction) appeared
        streak = 0
        candidate_label = None
        candidate_source = None

        for i in range(7):  # up to 7 days back
            check_date = (yest_dt - timedelta(days=i)).isoformat()

            if check_date == yesterday_str:
                # Use today's freshly-computed flagged list
                if (field, direction) in today_by_key:
                    streak += 1
                    candidate_label = today_by_key[(field, direction)]["label"]
                    candidate_source = today_by_key[(field, direction)]["source"]
                else:
                    break  # not flagged today → streak ends
                continue

            day_rec = history.get(check_date)
            if day_rec is None:
                break  # missing record = streak break

            # Sick or travel day = streak BREAK (Chen/spec)
            if day_rec.get("sick_mode") or day_rec.get("travel_mode"):
                break

            day_flags = day_rec.get("anomalous_metrics") or []
            match = next((f for f in day_flags if f.get("field") == field and f.get("direction") == direction), None)
            if match:
                streak += 1
                if not candidate_label:
                    candidate_label = match.get("label", field)
                    candidate_source = match.get("source", "")
            else:
                break  # streak ends

        if streak < 3:
            continue  # not sustained yet

        # ── 3. Training load covariate for HRV / RHR streaks (Chen/Henning) ──
        training_context = None
        if field in ("hrv", "resting_heart_rate") and direction in ("low", "high"):
            try:
                yesterday_computed = table.get_item(
                    Key={
                        "pk": f"USER#{USER_ID}#SOURCE#computed_metrics",
                        "sk": f"DATE#{yesterday_str}",
                    }
                ).get("Item", {})
                atl = float(yesterday_computed.get("atl") or 0)
                ctl = float(yesterday_computed.get("ctl") or 0)
                recovery = float(yesterday_computed.get("recovery_score") or 0)

                if atl > ctl and recovery < 60:
                    # Overreaching signature — flag but still send alert (Chen)
                    training_context = (
                        f"Training load context: ATL ({atl:.0f}) > CTL ({ctl:.0f}) "
                        f"with low recovery ({recovery:.0f}). This pattern may reflect "
                        f"acute overreaching rather than an independent health signal — "
                        f"monitor and consider reducing load if it persists."
                    )
                elif atl > ctl and recovery >= 65:
                    # Adapting under load — soften alert framing (Chen)
                    training_context = (
                        f"Training load context: ATL ({atl:.0f}) > CTL ({ctl:.0f}) "
                        f"but recovery is holding ({recovery:.0f}). This may reflect "
                        f"normal adaptation under current training load rather than "
                        f"an independent health concern."
                    )
            except Exception as e:
                logger.warning(f"Training covariate check failed (non-fatal): {e}")

        sustained.append(
            {
                "metric": field,
                "label": candidate_label or field,
                "source": candidate_source or "",
                "direction": direction,
                "streak_days": streak,
                "severity": "sustained_single_source",
                "training_context": training_context,
            }
        )

    # ── 4. Park: deduplicate sleep metrics — keep most clinically meaningful ──
    sleep_hits = [s for s in sustained if s["metric"] in SLEEP_DEDUP_FIELDS]
    if len(sleep_hits) > 1:
        # sleep_efficiency_percentage is most clinically meaningful; keep it, drop others
        priority_field = "sleep_efficiency_percentage"
        keep = next((s for s in sleep_hits if s["metric"] == priority_field), sleep_hits[0])
        sustained = [s for s in sustained if s["metric"] not in SLEEP_DEDUP_FIELDS or s is keep]

    return sustained


def build_sustained_alert_html(sustained_list, date_str):
    """Build HTML email for sustained anomaly alerts.

    Design: yellow accent, softer language. No 'WARNING'. (Board v2)
    Reeves: alert copy must include a behavioral interpretation frame.
    """
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        day_label = dt.strftime("%A, %b %-d")
    except Exception:
        day_label = date_str

    rows = []
    for s in sustained_list:
        direction_word = "below" if s["direction"] == "low" else "above"
        tc_html = ""
        if s.get("training_context"):
            tc_html = f'<p style="color:#92400e;font-size:13px;margin:6px 0 0 0;">' f'<em>{s["training_context"]}</em></p>'
        rows.append(f"""
        <tr>
          <td style="padding:12px 16px;border-bottom:1px solid #fef3c7;">
            <strong style="color:#1f2937;">{s["label"]}</strong><br>
            <span style="color:#6b7280;font-size:13px;">
              Flagged {s["direction"]} for <strong>{s["streak_days"]} consecutive days</strong>
              ({direction_word} baseline)
            </span>
            {tc_html}
          </td>
        </tr>""")

    return f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"></head>
<body style="font-family:system-ui,sans-serif;background:#fffbeb;margin:0;padding:24px;">
  <div style="max-width:600px;margin:0 auto;background:white;border-radius:12px;
              border:2px solid #f59e0b;overflow:hidden;">

    <!-- Header -->
    <div style="background:#f59e0b;padding:20px 24px;">
      <h2 style="margin:0;color:white;font-size:18px;">
        📊 Trend Alert — {day_label}
      </h2>
      <p style="margin:6px 0 0;color:#fffbeb;font-size:14px;">
        {len(sustained_list)} metric{"s" if len(sustained_list) > 1 else ""} flagged
        across multiple consecutive days
      </p>
    </div>

    <!-- Metrics table -->
    <table style="width:100%;border-collapse:collapse;">
      {"".join(rows)}
    </table>

    <!-- Behavioral frame (Reeves: mandatory) -->
    <div style="padding:16px 24px;background:#fef9f0;border-top:1px solid #fef3c7;">
      <p style="margin:0;color:#78350f;font-size:14px;line-height:1.5;">
        <strong>Before adjusting anything:</strong> check whether your training load,
        recent sleep window, or any life stressors account for this pattern. A streak
        doesn't always mean something is wrong — it means a pattern is worth noticing.
      </p>
    </div>

    <!-- Footer -->
    <div style="padding:12px 24px;background:#f9fafb;border-top:1px solid #f3f4f6;">
      <p style="margin:0;color:#9ca3af;font-size:12px;">
        Sustained anomaly detection · Life Platform · {date_str}
      </p>
    </div>
  </div>
</body>
</html>"""


def _direction_word(sustained_list):
    """The subject's verb names the direction of the reading (#6152): a low HRV is not 'elevated'."""
    directions = {s["direction"] for s in sustained_list[:3]}
    if directions == {"low"}:
        return "low"
    if directions == {"high"}:
        return "elevated"
    return "off baseline"


def send_sustained_alert_email(sustained_list, date_str, dry_run: bool = False):
    """Send sustained anomaly trend alert email."""
    metrics_summary = ", ".join(s["label"] for s in sustained_list[:3])
    if len(sustained_list) > 3:
        metrics_summary += f" +{len(sustained_list) - 3} more"

    subject = f"Trend Alert — {metrics_summary} {_direction_word(sustained_list)} {sustained_list[0]['streak_days']} consecutive days"
    html = build_sustained_alert_html(sustained_list, date_str)

    guarded_send_email(
        ses,
        dry_run,
        FromEmailAddress=SENDER,
        Destination={"ToAddresses": [RECIPIENT]},
        Content={
            "Simple": {
                "Subject": {"Data": subject, "Charset": "UTF-8"},
                "Body": {"Html": {"Data": html, "Charset": "UTF-8"}},
            }
        },
    )
    logger.info(f"Sustained alert email sent: {subject}")


# ══════════════════════════════════════════════════════════════════════════════
# DYNAMODB WRITE
# ══════════════════════════════════════════════════════════════════════════════


def write_anomaly_record(
    date_str,
    flagged,
    alert_sent,
    hypothesis,
    severity,
    travel_mode=False,
    travel_dest=None,
    sick_mode=False,
    sick_reason=None,
    sustained_metrics=None,
    sustained_alert_sent=False,
):
    """Write anomaly record. Additive sustained_metrics field — no schema breakage. (Jin/Omar)"""
    # R17-17: 90-day TTL — anomaly records are investigative, not long-term data
    record_dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    ttl_epoch = int((record_dt + timedelta(days=90)).timestamp())
    item = {
        "pk": f"USER#{USER_ID}#SOURCE#anomalies",
        "sk": f"DATE#{date_str}",
        "date": date_str,
        "anomalous_metrics": flagged,
        "source_count": len(set(f["source"] for f in flagged)),
        "alert_sent": alert_sent,
        "hypothesis": hypothesis,
        "severity": severity,
        "travel_mode": travel_mode,
        "travel_destination": travel_dest,
        "sick_mode": sick_mode,
        "sick_reason": sick_reason,
        "detector_version": DETECTOR_VERSION,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "ttl": ttl_epoch,
    }
    # Sustained streak fields — additive, harmless if absent (IC-19 Deliverable 2)
    if sustained_metrics:
        item["sustained_metrics"] = sustained_metrics
    if sustained_alert_sent:
        item["sustained_alert_sent"] = True
    # #3599/#6591: the class-gated write-time stamp, dated by the row's own DATE# day (the day the
    # tagger and phase_stamp_sweep grade it by), so a back-dated write is never stamped current.
    from experiment.phase_taxonomy import experiment_stamp_for

    item.update(experiment_stamp_for(item["pk"], item["sk"], as_of=date_str))
    item = json.loads(json.dumps(item), parse_float=Decimal)
    table.put_item(Item=item)
    logger.info(
        f"Anomaly record written: date={date_str} severity={severity} "
        f"metrics={len(flagged)} sources={item['source_count']} "
        f"sustained={len(sustained_metrics or [])} sustained_alerted={sustained_alert_sent}"
    )


# ══════════════════════════════════════════════════════════════════════════════
# ALERT EMAIL
# ══════════════════════════════════════════════════════════════════════════════


def build_alert_html(flagged, hypothesis, date_str):
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        day_label = dt.strftime("%A, %b %-d")
    except Exception:
        day_label = date_str

    severity_count = len(flagged)
    severity_colour = "#dc2626" if severity_count >= 4 else "#d97706"
    severity_label = "HIGH" if severity_count >= 4 else "MODERATE"

    metric_rows = ""
    for m in flagged:
        direction_emoji = "\U0001f4c9" if m["direction"] == "low" else "\U0001f4c8"
        pct = m["pct_from_mean"]
        pct_str = f'{"+" if pct > 0 else ""}{pct}% vs baseline'
        z_str = f'Z = {m["z_score"]} (threshold: {m.get("z_threshold", 1.5)})'
        baseline_note = m.get("baseline_type", "rolling_30d")
        if baseline_note != "rolling_30d":
            baseline_note = f"{baseline_note} baseline"
        else:
            baseline_note = ""
        metric_rows += f"""
        <tr>
          <td style="padding:10px 16px;font-size:13px;font-weight:600;color:#1a1a2e;border-bottom:1px solid #f3f4f6;">
            {direction_emoji} {m["label"]}
          </td>
          <td style="padding:10px 16px;font-size:13px;color:#374151;border-bottom:1px solid #f3f4f6;text-align:right;">
            <strong>{m["yesterday_val"]}</strong>
            <span style="color:#9ca3af;font-size:11px;margin-left:6px;">(baseline: {m["baseline_mean"]} +/- {m["baseline_sd"]})</span>
          </td>
          <td style="padding:10px 16px;font-size:11px;color:{severity_colour};border-bottom:1px solid #f3f4f6;text-align:right;">
            {pct_str}<br><span style="color:#9ca3af;">{z_str}</span>
            {'<br><span style="color:#9ca3af;font-size:10px;">' + baseline_note + '</span>' if baseline_note else ''}
          </td>
        </tr>"""

    return f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:#f4f4f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
  <div style="max-width:560px;margin:24px auto;background:#fff;border-radius:14px;overflow:hidden;box-shadow:0 2px 12px rgba(0,0,0,0.08);">
    <div style="background:#1a1a2e;padding:20px 24px 16px;">
      <p style="color:#8892b0;font-size:11px;margin:0 0 2px;text-transform:uppercase;letter-spacing:1px;">Life Platform - Anomaly Alert v2.1</p>
      <h1 style="color:#fff;font-size:17px;font-weight:700;margin:0;">{day_label}</h1>
    </div>
    <div style="background:{severity_colour};padding:12px 24px;">
      <p style="color:#fff;font-size:13px;font-weight:700;margin:0;">
        Warning {severity_label} - {severity_count} metric{"s" if severity_count != 1 else ""} flagged across {len(set(m["source"] for m in flagged))} sources
      </p>
    </div>
    <div style="padding:20px 24px 16px;">
      <p style="font-size:11px;font-weight:700;color:#374151;text-transform:uppercase;letter-spacing:0.5px;margin:0 0 8px;">Root Cause Hypothesis</p>
      <p style="font-size:14px;color:#1a1a2e;line-height:1.65;margin:0;background:#f8f8fc;padding:14px 16px;border-radius:8px;border-left:3px solid {severity_colour};">
        {hypothesis}
      </p>
    </div>
    <div style="padding:0 24px 16px;">
      <p style="font-size:11px;font-weight:700;color:#374151;text-transform:uppercase;letter-spacing:0.5px;margin:0 0 8px;">Flagged Metrics (Adaptive Thresholds)</p>
      <table style="width:100%;border-collapse:collapse;border:1px solid #f3f4f6;border-radius:8px;overflow:hidden;">
        {metric_rows}
      </table>
    </div>
    <div style="background:#f8f8fc;padding:12px 24px;border-top:1px solid #e8e8f0;">
      <p style="color:#9ca3af;font-size:10px;margin:0;text-align:center;">
        Life Platform - Anomaly Detector v2.5.0 - Adaptive thresholds (CV-based, Z-floor=2.0) - 2+ source rule - Travel aware - Sustained tracking
      </p>
      <p style="color:#b0b0b0;font-size:8px;margin:4px 0 0;text-align:center;">&#9874;&#65039; Personal health tracking only &mdash; not medical advice. Consult a qualified healthcare professional before making changes to your health regimen.</p>
    </div>
  </div>
</body>
</html>"""


def send_alert_email(flagged, hypothesis, date_str, dry_run: bool = False):
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        day_short = dt.strftime("%a %b %-d")
    except Exception:
        day_short = date_str

    source_list = ", ".join(sorted(set(m["source"] for m in flagged)))
    subject = f"Warning Anomaly Alert - {day_short} - {len(flagged)} metrics flagged ({source_list})"
    html = build_alert_html(flagged, hypothesis, date_str)

    guarded_send_email(
        ses,
        dry_run,
        FromEmailAddress=SENDER,
        Destination={"ToAddresses": [RECIPIENT]},
        Content={
            "Simple": {
                "Subject": {"Data": subject, "Charset": "UTF-8"},
                "Body": {"Html": {"Data": html, "Charset": "UTF-8"}},
            }
        },
    )
    logger.info(f"Alert email sent: {subject}")


# ══════════════════════════════════════════════════════════════════════════════
# HANDLER
# ══════════════════════════════════════════════════════════════════════════════


#: The `email_log#` partition this sender's completion rows live in (#3113).
LEDGER_NAME = "anomaly_detector"


def record_email_send(table, lambda_name, period_key):
    """The status page's completion row, plus DIL-025's `period_key`.

    ONE key covers both letters this handler can mail (the multi-source alert
    and the sustained-streak alert) because both are alerts ABOUT the same
    analysed date, and the row shape is one row per sender per send-day — two
    period keys would collide on the sort key and the second would silently
    erase the first. Deliberately the analysed date, not the send date.
    """
    send_ledger.record_sent(table, lambda_name, period_key, now=int(datetime.now(timezone.utc).timestamp()), logger=logger)


def lambda_handler(event, context):
    dry_run = is_dry_run(event)
    if event.get("healthcheck"):
        return {"statusCode": 200, "body": "ok"}
    logger.info("Anomaly Detector v2.3.0 starting (adaptive thresholds + travel + sustained tracking)...")

    today = pacific_now().date()
    yesterday = (today - timedelta(days=1)).isoformat()
    logger.info(f"Checking anomalies for: {yesterday}")

    # DIL-025 / #3113. Deliberately NOT an early return: a replay must still
    # re-run the analysis and rewrite the anomaly record (idempotent, keyed on
    # the date), because the original may have crashed between the alert mail
    # and `write_anomaly_record`. Only the MAIL is suppressed — and `alert_sent`
    # still records True, because an alert for this date genuinely did go out.
    period_key = f"date:{yesterday}"
    replayed = send_ledger.should_skip_replay(table, LEDGER_NAME, period_key, dry_run=dry_run, event=event, logger=logger)
    if replayed:
        logger.warning(f"[DIL-025] anomaly alerts for {yesterday} already mailed — analysis re-runs, mail does not")

    # ── Travel check (v2.1.0) ──
    travel = _check_travel(yesterday)
    travel_mode = travel is not None
    travel_dest = travel.get("destination_city") if travel else None
    if travel_mode:
        logger.info(f"TRAVEL MODE: {travel_dest} -- anomaly alerts will be suppressed")

    # ── Sick day check (v2.2.0) ──
    try:
        from health.sick_day_checker import check_sick_day as _check_sick_anomaly

        _sick_rec_anomaly = _check_sick_anomaly(table, USER_ID, yesterday)
    except ImportError:
        _sick_rec_anomaly = None
    sick_mode = _sick_rec_anomaly is not None
    sick_reason = (_sick_rec_anomaly or {}).get("reason") or "sick day"
    if sick_mode:
        logger.info(f"SICK MODE: {sick_reason} -- anomaly alerts will be suppressed")

    flagged = check_anomalies(yesterday, today)
    logger.info(f"Flagged metrics: {len(flagged)}")
    for m in flagged:
        logger.info(
            f"  [{m['source']}] {m['label']}: {m['yesterday_val']} "
            f"(Z={m['z_score']}, threshold={m.get('z_threshold')}, "
            f"CV={m.get('cv')}, baseline={m.get('baseline_type')}, {m['direction']})"
        )

    # ── Sustained streak detection (IC-19 Deliverable 2 — non-fatal) ──
    sustained_metrics = []
    sustained_alert_sent = False
    if not travel_mode and not sick_mode:
        try:
            sustained_metrics = _check_sustained_streaks(yesterday, flagged)
            if sustained_metrics:
                logger.info(f"Sustained streaks: {len(sustained_metrics)} metric(s): " f"{[s['label'] for s in sustained_metrics]}")
        except Exception as e:
            logger.warning(f"_check_sustained_streaks failed (non-fatal): {e}")

    multi = is_multi_source(flagged)
    alert_sent = False
    hypothesis = ""
    severity = "none"

    if multi and not travel_mode and not sick_mode:
        source_count = len(set(f["source"] for f in flagged))
        severity = "high" if len(flagged) >= 4 else "moderate"
        logger.info(f"Multi-source anomaly -- {len(flagged)} metrics across {source_count} sources. Severity: {severity}")

        try:
            context_data = build_context(yesterday)
            hypothesis = call_haiku_hypothesis(flagged, context_data)
            logger.info(f"Hypothesis: {hypothesis[:100]}...")
            # AI-3: Validate hypothesis output
            if _HAS_AI_VALIDATOR and hypothesis:
                _val = validate_ai_output(hypothesis, AIOutputType.GENERIC)
                if _val.blocked:
                    logger.error(f"[AI-3] Anomaly hypothesis BLOCKED: {_val.block_reason}")
                    hypothesis = "Multiple metrics flagged -- check your daily brief for details."
                elif _val.warnings:
                    logger.warning(f"[AI-3] Anomaly hypothesis warnings: {_val.warnings}")
        except Exception as e:
            logger.warning(f"Haiku hypothesis failed: {e}")
            hypothesis = "Multiple metrics flagged -- check your daily brief for details."

        if replayed:
            alert_sent = True  # it DID go out — on the invocation this replays
        else:
            try:
                send_alert_email(flagged, hypothesis, yesterday, dry_run=dry_run)
                alert_sent = True
                if not dry_run:
                    record_email_send(table, LEDGER_NAME, period_key)  # DIL-025: one line after the send
            except Exception as e:
                logger.error(f"Alert email failed: {e}")

    elif multi and travel_mode:
        source_count = len(set(f["source"] for f in flagged))
        severity = "travel_suppressed"
        hypothesis = (
            f"[TRAVEL] Currently in {travel_dest}. "
            "Anomalies expected due to timezone shift, routine disruption, "
            "and environmental change. Alert suppressed."
        )
        logger.info(f"Travel mode -- {len(flagged)} metrics flagged across " f"{source_count} sources, alert SUPPRESSED")

    elif multi and sick_mode:
        source_count = len(set(f["source"] for f in flagged))
        severity = "sick_suppressed"
        hypothesis = (
            f"[SICK DAY] {sick_reason}. Missing data and biometric drops are expected "
            "during illness — recovery score, HRV, habits, and nutrition will all look "
            "off. Anomaly alerts suppressed. Rest and recover."
        )
        logger.info(f"Sick mode -- {len(flagged)} metrics flagged across " f"{source_count} sources, alert SUPPRESSED")

    else:
        logger.info("No multi-source anomaly -- no alert sent.")

    # ── Send sustained alert if streaks detected (separate from primary alert) ──
    if sustained_metrics and not travel_mode and not sick_mode:
        if replayed:
            sustained_alert_sent = True  # DIL-025: already mailed for this date
        else:
            try:
                send_sustained_alert_email(sustained_metrics, yesterday, dry_run=dry_run)
                sustained_alert_sent = True
                if not dry_run:
                    record_email_send(table, LEDGER_NAME, period_key)  # DIL-025: one line after the send
            except Exception as e:
                logger.error(f"Sustained alert email failed (non-fatal): {e}")

    write_anomaly_record(
        yesterday,
        flagged,
        alert_sent,
        hypothesis,
        severity,
        travel_mode=travel_mode,
        travel_dest=travel_dest,
        sick_mode=sick_mode,
        sick_reason=sick_reason if sick_mode else None,
        sustained_metrics=sustained_metrics,
        sustained_alert_sent=sustained_alert_sent,
    )

    # #4978: the triad writes its OWN owner-only row (illness_triad_flag) — never the anomalies row above, which
    # the chronicle and the daily brief read, and never the mail. Fail-soft: it never raises.
    triad = illness_triad.run(table, fetch_range, today.isoformat(), dry_run=dry_run)

    # The completion row the status page reads. It shares pk+sk with the
    # per-send write above, so it necessarily OVERWRITES it — which is why its
    # period key is chosen, not copied. On an alerting day it repeats the send's
    # key (identical content, guard intact). On a quiet day — this handler
    # completes most days without mailing anything — it writes a `run:` key that
    # can never match the guard's `date:` key, so a completed-but-silent run
    # cannot suppress a later alert an operator's re-invoke would legitimately
    # raise. A dry run writes nothing at all (#2255).
    if not dry_run:
        mailed = alert_sent or sustained_alert_sent
        record_email_send(table, LEDGER_NAME, period_key if mailed else f"run:{yesterday}")
    return {
        "statusCode": 200,
        "body": json.dumps(
            {
                "date": yesterday,
                "flagged_count": len(flagged),
                "multi_source": multi,
                "severity": severity,
                "alert_sent": alert_sent,
                "travel_mode": travel_mode,
                "travel_destination": travel_dest,
                "sustained_count": len(sustained_metrics),
                "sustained_alert_sent": sustained_alert_sent,
                "detector_version": DETECTOR_VERSION,
                "illness_triad_active": triad["active"],
            }
        ),
    }
