"""
coach_prediction_evaluator.py — Scheduled Daily Coach Prediction Evaluator
v1.0.0 — 2026-04-06 (Coach Intelligence Phase 1B)

Deterministic Lambda that evaluates pending coach predictions and updates
Bayesian confidence scores. No LLM calls — purely data-driven evaluation.

Runs daily at 10:00 AM PT (18:00 UTC via EventBridge), after the computation
engine (9:45 AM PT) so EWMA trends are fresh.

Evaluation types:
  1. machine      — metric crosses threshold within window
  2. directional  — metric moves the called way from the first to the last reading of the call's own window,
                    beyond its own day-to-day noise (#4617); point (#3551) — reading on the target date within ±tolerance
  3. conditional  — if X then Y (check precondition, then evaluate)
  4. qualitative  — skip (needs human/LLM, not this Lambda)

DynamoDB patterns:
  Predictions:   PK=COACH#{coach_id}  SK=PREDICTION#{pred_id}
  Confidence:    PK=COACH#{coach_id}  SK=CONFIDENCE#{subdomain}
  Learning log:  PK=COACH#{coach_id}  SK=LEARNING#{date}#{slug}
  Data sources:  PK=USER#matthew#SOURCE#{source}  SK=DATE#{YYYY-MM-DD}

Bayesian model: Beta(alpha, beta) distribution per coach per subdomain.
  - confirmed + beats_null: alpha += 1
  - refuted: beta += 1
  - inconclusive / expired / confirmed-but-matches-null: no update

  Both deterministic verdict paths report beats_null=True on a confirm (#2219):
  the threshold (machine) or the above-noise directional move (directional) IS
  the falsifiable bar, so credit and debit are symmetric. The `beats_null`
  conjunction is kept in `_evaluate_all` as the explicit contract — a future
  evaluator that CAN measure a null may return confirmed-but-matches-null, and
  that outcome must still move neither side.

Idempotent: safe to re-run. Already-evaluated predictions (status not in
pending/confirming) are skipped. Learning log uses put_item (upsert).
"""

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import boto3
from common.metric_truth import resolved_metric, resolved_rows, sources_for  # #4630: resolved pseudo-sources
from experiment.phase_filter import with_phase_filter  # ADR-058
from experiment.phase_taxonomy import experiment_stamp_for  # #2811: hoisted from two functions; #3514: per-row class gate

# ── Structured logger ────────────────────────────────────────────────────────
try:
    from common.platform_logger import get_logger

    logger = get_logger("coach-prediction-evaluator")
except ImportError:
    logger = logging.getLogger("coach-prediction-evaluator")
    logger.setLevel(logging.INFO)

# ── Configuration ────────────────────────────────────────────────────────────
_REGION = os.environ.get("AWS_REGION", "us-west-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "life-platform")
USER_ID = os.environ.get("USER_ID", "matthew")

USER_PREFIX = f"USER#{USER_ID}#SOURCE#"
from coach.grading_quality import EVALUATOR_VERSION as ALGO_VERSION  # noqa: E402  (#5533: 1.1 — the rules below + the quality flags)

# #1841 — the on-tape claims ledger. Claims the SUBJECT made on camera are written in the
# canonical PREDICTION# record shape (diary_claims.build_claim_record) into their own
# partition, so grading them costs ONE extra partition on this scan rather than a second
# grader that would drift from this one. They carry `coach_id: ""`, which the existing
# `if bayesian_update and coach_id` guard below already honours — a claim of Matthew's
# must never move a coach's Bayesian confidence or write to a coach's LEARNING# trail.
# #6156: the platform's forecast rule files into its own partition the same way (coach_id "", FORECAST_PK).
# #5518: HYPOTHESES_PK is read-only, for the pre-registration overdue count.
DIARY_CLAIMS_PK, HYPOTHESES_PK = f"{USER_PREFIX}diary_claims", f"{USER_PREFIX}hypotheses"
from common.public_forecast_policy import FORECAST_PK  # noqa: E402

# Coach IDs — exhaustive list of all coaches that can issue predictions, derived
# from the canonical persona registry, never re-typed (#2334; guard:
# tests/test_coach_roster_set_guard_2334.py).
from coach.persona_registry import OPERATIONAL_COACH_IDS, RETIRED_COACH_IDS

COACH_IDS = list(OPERATIONAL_COACH_IDS)
# #5533 (b): a retired coach's sealed bets and pending calls are still graded — the seat is closed to NEW
# emissions (coach_state_updater reads OPERATIONAL_COACH_IDS), never to the grade it already owes.
GRADING_COACH_IDS = COACH_IDS + [c for c in RETIRED_COACH_IDS if c not in COACH_IDS]

# Metric → DynamoDB source mapping. CONSOLIDATED 2026-06-28 (Coherence Program
# Phase 2): this was a hand-synced duplicate of coach_state_updater's allowlist —
# drift silently broke prediction grading. Single source now; MEASURABLE_METRICS is
# DERIVED from this map, so the extractor's allowlist and the evaluator's source-map
# cannot diverge. See lambdas/measurable_metrics.py.
from experiment.measurable_metrics import METRIC_SOURCES, infer_direction, row_is_reading  # noqa: E402

# Window policy (domain minimums + subdomain map) moved to
# coach.prediction_windows (#3046) so the public scorecard surface computes due
# dates from the SAME clamp this evaluator grades with. Re-exported here because
# the suite + siblings (dispute_docket, diary_claims, coach_nudge) read them off
# this module.
from coach.prediction_windows import (  # noqa: E402,F401  (F401: DOMAIN_MIN_WINDOWS/SUBDOMAIN_TO_DOMAIN are re-exports)
    DOMAIN_MIN_WINDOWS,
    SUBDOMAIN_TO_DOMAIN,
    effective_window_days as _effective_window_days,
    is_gradeable as _is_gradeable,
)

# Statuses that are eligible for evaluation
EVALUABLE_STATUSES = {"pending", "confirming"}

# EWMA decay factor for directional trend evaluation
EWMA_DECAY = 0.87

# Directional evaluation: minimum slope to count as real signal — a DOCUMENTED ADR-105
# EXCEPTION (2026-09-02, #3448): fixed editorial band, the de-facto null for the #813
# rescue path. Stamp, reach + re-derive trigger: registry entry `directional_trend_verdict`
# + the PROPORTIONALITY row; failure regimes executable in test_directional_noise_band_3448.
# #4617: since the window grade (coach.prediction_direction_window) this band grades only an UNDATED
# direction call; every dated call is graded against its own window's day-to-day swing.
DIRECTIONAL_NOISE_THRESHOLD = 0.02

from coach import (  # noqa: E402  (#4585 baseline; #3553 ledger; #4541 counts; #5613 the settled-grade guard)
    coach_baseline,
    commitment_grading,
    conditional_branches,  # #5607: a conditional filed with its antecedent as a frozen, checkable spec
    evaluation_hold,  # #5607: a held row is skipped by every grading/expiry step here
    grade_corrections,
    grading_quality,  # #5533: zero-entry days, the HR regime marker, the quality flags
    prediction_count_grader,
    prediction_direction_window as direction_window,  # noqa: E402  (#4617: a direction call graded across its window)
    prereg_overdue,  # #5518: a sealed row is graded whatever its stamp; the overdue dead-man
)
from coach.prediction_grading import (  # noqa: E402  — #2221: the EWMA observation floor + the provisional-grade rules, reasoned out there
    EWMA_MIN_OBSERVATIONS,
    EWMA_MIN_PRIOR_POINTS,
    EWMA_PRIOR_LAG,
    EXPIRY_MULTIPLIER,
    build_outcome_notes,
    check_expiry as _check_expiry,
    grading_window_still_open,
    was_terminalized_by_duplicate_grader as _was_terminalized_by_duplicate_grader,  # #5533: moved beside its #2221 sibling
)
from coach.prediction_point_grader import (  # noqa: E402,F401  (#3551 — the point path + the threshold comparison it shares with machine specs)
    POINT_GRACE_DAYS,
    POINT_LOOKBACK_DAYS,
    evaluate_condition as _evaluate_condition,
    evaluate_point,
)

# ── AWS clients ──────────────────────────────────────────────────────────────
dynamodb = boto3.resource("dynamodb", region_name=_REGION)
table = dynamodb.Table(TABLE_NAME)
_lambda_client = boto3.client("lambda", region_name=_REGION)  # #534: fires coach-history-summarizer's event refresh
_cw = boto3.client("cloudwatch", region_name=_REGION)  # #727: grading-liveness metrics

# ── #727: grading-liveness (scientific-liveness heartbeat) ───────────────────
# The evaluator ran daily for weeks producing zero graded outcomes and nothing
# noticed — the ingestion/coherence heartbeats watch the *pipeline*, not the
# *science*. This emits, every run, the two counts that make a stall visible
# (LifePlatform/Predictions) plus a DaysSinceLastDecided gauge the monitoring
# stack alarms on at >= 14 days (monitoring_stack.GradingStalled). A rolling-sum
# "zero decided in N days" alarm can't express 14 days — CloudWatch caps a
# daily-period alarm's window at 7 days (EvaluationPeriods x Period <= 604800;
# see monitoring_stack._heartbeat_alarm) — so a single deterministic gauge
# alarmed at a threshold is both the correct 14-day semantic AND fires on the
# CURRENT state the day it deploys (no marker yet + 0 decided => sentinel => ALARM).
LIVENESS_NAMESPACE = "LifePlatform/Predictions"
_LAST_DECIDED_PK = "EVALUATOR#coach_prediction"
_LAST_DECIDED_SK = "STATE#last_decided"
# Emitted when the marker has never been written (grading has produced nothing in
# this experiment cycle). Any value >= the 14-day alarm threshold works; 999 reads
# unambiguously as "never" in a dashboard without pretending to be a real day count.
_NEVER_DECIDED_DAYS = 999


# =============================================================================
# HELPERS
# =============================================================================


from common.numeric import decimals_to_float as _decimal_to_float  # noqa: E402,F401
from common.strava_read_seam import strava_read_seam  # #4419: multi-device strava duplicates removed at the read

from coach.evaluator_helpers import (  # noqa: E402,F401  (#6408: moved verbatim; still read off this module by name)
    _safe_float,
    _scalar_to_decimal,
    _slugify,
)

# =============================================================================
# DATA FETCHING
# =============================================================================


def _fetch_range(source, start_date, end_date, include_pilot=False):
    """Paginated DynamoDB query for source records in a date range.

    `include_pilot` is the #2023 read: raw source timeseries is RAW_TIMESERIES /
    CROSS_PHASE by the phase taxonomy and survives a reset by design, so a caller
    grading a window that predates the current genesis (a #3553 commitment) must ask
    for it. Prediction grading is unchanged — it still reads the current phase only."""
    try:
        records = []
        kwargs = {
            "KeyConditionExpression": "pk = :pk AND sk BETWEEN :s AND :e",
            "ExpressionAttributeValues": {":pk": USER_PREFIX + source, ":s": "DATE#" + start_date, ":e": "DATE#" + end_date + "~"},
        }
        while True:
            r = table.query(**with_phase_filter(kwargs, include_pilot=include_pilot))
            records.extend(_decimal_to_float(i) for i in r.get("Items", []))
            if "LastEvaluatedKey" not in r:
                break
            kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]
        return strava_read_seam(source, records)
    except Exception as e:
        logger.warning("fetch_range(%s, %s -> %s) failed: %s", source, start_date, end_date, e)
        return []


def _fetch_predictions():
    """
    Fetch all evaluable predictions across all coaches.

    Queries each coach's PREDICTION# prefix and filters to statuses
    in EVALUABLE_STATUSES — plus the #813 reclaim: 'inconclusive' records
    terminalized by the removed duplicate grader get one real grading pass.

    Qualitative evaluation types have no deterministic grading path; they are
    returned SEPARATELY (#3046) rather than silently dropped — the handler
    retires the past-window ones (_retire_ungradeable) and the count feeds the
    GradableShare metric, so a structurally-skipped majority is visible instead
    of pending forever (the DIL-007 finding: 28/50 pending were qualitative).

    #1841: the subject's own on-tape diary claims live in DIARY_CLAIMS_PK under the same
    PREDICTION# sk prefix and the same record shape, so they ride this identical scan and
    are graded by identical code — one grader for every forecast on the platform.

    Returns (evaluable, ungradeable_pending).
    """
    predictions = []
    ungradeable = []
    reclaimed = 0
    second_look = 0
    partitions = [f"COACH#{coach_id}" for coach_id in GRADING_COACH_IDS] + [DIARY_CLAIMS_PK, FORECAST_PK]  # #5533 (b): retired incl.
    for partition_pk in partitions:
        try:
            kwargs = {
                "KeyConditionExpression": "pk = :pk AND begins_with(sk, :prefix)",
                "ExpressionAttributeValues": {
                    ":pk": partition_pk,
                    ":prefix": "PREDICTION#",
                },
            }
            while True:
                # #5518: the phase filter applied item-level, so a sealed row stamped pilot by the wall clock is still graded.
                resp = table.query(**with_phase_filter(kwargs, include_pilot=True))
                items = [_decimal_to_float(i) for i in resp.get("Items", []) if prereg_overdue.grader_visible(i)]
                for item in items:
                    status = item.get("status", "")
                    if not _is_gradeable(item.get("evaluation", {})):
                        # Legacy pending-qualitative debt (new qualitative claims are
                        # emitted status="observation" and never enter this set).
                        if status in EVALUABLE_STATUSES:
                            ungradeable.append(item)
                        continue
                    if status in EVALUABLE_STATUSES:
                        predictions.append(item)
                    elif grade_corrections.is_settled(item):  # #5613: a corrected or decided row is the ledger's
                        continue
                    elif _was_terminalized_by_duplicate_grader(item):
                        reclaimed += 1
                        predictions.append(item)
                    elif grading_window_still_open(item):  # #2221: provisional, re-grade
                        second_look += 1
                        predictions.append(item)
                if "LastEvaluatedKey" not in resp:
                    break
                kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
        except Exception as e:
            logger.warning("Failed to fetch predictions for %s: %s", partition_pk, e)
    logger.info(
        "Evaluable predictions: %d (%d reclaimed #813, %d provisional second-look #2221, %d ungradeable-pending #3046)",
        len(predictions),
        reclaimed,
        second_look,
        len(ungradeable),
    )
    return predictions, ungradeable


def _retire_ungradeable(ungradeable, today_str):
    """#3046: retire legacy pending-qualitative predictions at window end.

    A qualitative record has no deterministic grading path — left alone it pends
    forever (28/50 of the pending corpus at the DIL-007 audit, violating closed
    #715's "zero ungradeable-by-construction"). Once its domain-clamped window
    elapses it expires: 'expired' moves no Bayesian confidence — a call the world
    never tested is not a hit and not a miss — and no learning record is written
    (the learning log is for graded outcomes). No 2x grace period: grace exists
    for late-arriving data, and no data can ever grade these. Returns the count
    retired; fail-soft per record.
    """
    today = datetime.strptime(today_str, "%Y-%m-%d")
    retired = 0
    for pred in ungradeable:
        if evaluation_hold.skip_held(pred, logger):  # #5607: a held row is not retired while held
            continue
        try:
            created_dt = datetime.strptime(str(pred.get("created_date")), "%Y-%m-%d")
        except (ValueError, TypeError):
            continue
        window = _get_effective_window(pred.get("evaluation", {}), pred.get("subdomain", ""))
        if today < created_dt + timedelta(days=window):
            continue  # window still open — stays visible as an open observational claim
        evaluation = {
            "prediction_id": pred.get("prediction_id") or pred.get("sk", "").replace("PREDICTION#", ""),
            "status": "expired",
            "evaluated_date": today_str,
            "reason": (
                f"Retired unevaluated at window end ({window}d): eval_type=qualitative has no "
                "deterministic grading path (ungradeable-by-construction, #3046)"
            ),
        }
        _update_prediction_status(pred, evaluation)
        retired += 1
    if ungradeable:
        logger.info("[#3046] ungradeable-pending: %d found, %d retired at window end", len(ungradeable), retired)
    return retired


def _fetch_commitments():
    """`(pending, whole_corpus)` across all coaches — CROSS-PHASE by explicit rule
    (#3553; the reasoning, and the census that forced it, live in commitment_grading)."""
    return commitment_grading.fetch_pending(table, COACH_IDS, with_phase_filter, _decimal_to_float, logger)


def _update_commitment_status(commitment, status, reason, today_str):
    """Write a commitment's outcome (kept/broken/unresolved/ungradeable)."""
    commitment_grading.write_status(table, commitment, status, reason, today_str, ALGO_VERSION, logger)


def _commitment_observations(metric, data_cache, end_date):
    """Readings of `metric` in the 30 days ending `end_date` — the n that makes an
    `ungradeable` verdict a measurement rather than a shrug (ADR-105)."""
    key = metric
    source = METRIC_SOURCES.get(key)
    if not source:
        for suffix in ("_7day_avg", "_14day_avg", "_30day_avg"):
            if metric.endswith(suffix):
                key = metric[: -len(suffix)]
                source = METRIC_SOURCES.get(key)
                break
    if not source:
        return 0
    return len(_extract_metric_series(_get_source_data(source, data_cache, end_date, 30, True), key))


def _evaluate_commitments(commitments, today_str, data_cache):
    """Grade due commitments' follow-through (#532). The loop lives in
    coach.commitment_grading (#3553); the three I/O legs are passed in, so this
    module's own `_evaluate_directional` / `_update_commitment_status` stay the live
    patch points the suite drives."""
    return commitment_grading.evaluate(
        commitments,
        today_str,
        data_cache,
        directional=lambda spec, cache, end: _evaluate_directional({}, spec, cache, end, True),
        observations=lambda metric, cache, end: _commitment_observations(metric, cache, end),
        update_status=lambda c, s, r, t: _update_commitment_status(c, s, r, t),
        min_observations=EWMA_MIN_OBSERVATIONS,
        expiry_multiplier=EXPIRY_MULTIPLIER,
        logger=logger,
    )


# =============================================================================
# METRIC RESOLUTION
# =============================================================================


def _extract_metric_series(records, metric):
    """
    Extract a chronological list of (date_str, value) tuples for a metric
    from a list of DynamoDB records, sorted by date.
    """
    series = []
    for rec in records:
        # #5533 (c): an unlogged day is no reading; nor is a row the metric's reading rule excludes (a Hevy plan, a load-free session)
        val = None if grading_quality.is_zero_entry_day(rec) or not row_is_reading(rec, metric) else _safe_float(rec, metric)
        if val is not None:
            date_str = rec.get("date") or (rec.get("sk", "").replace("DATE#", ""))
            if date_str:
                series.append((date_str, val))
    series.sort(key=lambda x: x[0])
    return series


def _resolve_metric_value(metric_key, data_cache, end_date):
    """
    Resolve a metric key to a current numeric value.

    Supports:
      - Raw metric names (returns most recent value in last 7 days)
      - Computed aggregates: hrv_7day_avg, hrv_14day_avg, hrv_30day_avg
    """
    # Handle computed aggregate metrics
    for suffix, days in [("_30day_avg", 30), ("_14day_avg", 14), ("_7day_avg", 7)]:
        if metric_key.endswith(suffix):
            base_metric = metric_key[: -len(suffix)]
            return _compute_metric_average(base_metric, data_cache, end_date, days)

    # Raw metric — get most recent value from last 7 days
    source = METRIC_SOURCES.get(metric_key)
    if not source:
        logger.warning("No source mapping for metric: %s", metric_key)
        return None

    records = _get_source_data(source, data_cache, end_date, lookback_days=7)
    series = _extract_metric_series(records, metric_key)
    if series:
        return series[-1][1]  # Most recent value
    return None


def _compute_metric_average(base_metric, data_cache, end_date, days):
    """Compute the average of the last N days for a base metric."""
    source = METRIC_SOURCES.get(base_metric)
    if not source:
        return None

    records = _get_source_data(source, data_cache, end_date, lookback_days=days)
    series = _extract_metric_series(records, base_metric)
    if not series:
        return None

    recent = [v for _, v in series[-days:]]
    if not recent:
        return None
    return sum(recent) / len(recent)


def source_cache_key(source, end_date, lookback_days=30, include_pilot=False):
    """The `data_cache` slot a (source, window) read occupies.

    #3553: the key used to be `{source}:{lookback_days}` with no date component — a
    documented trap (the #534 audit) that was survivable only while every caller passed
    today. The commitment grader anchors on each record's OWN due date, so a date-blind
    key would have served the first commitment's window to every later one. Exported
    because three test files hand-typed the old string; a key that can be derived is a
    key that cannot drift out from under its pre-warmers.
    """
    return f"{source}:{end_date}:{lookback_days}:{int(bool(include_pilot))}"


def _get_source_data(source, data_cache, end_date, lookback_days=30, include_pilot=False):
    """
    Fetch source data with caching. Avoids re-querying the same source
    if data for a sufficient range is already loaded. The slot is `source_cache_key`.
    """
    cache_key = source_cache_key(source, end_date, lookback_days, include_pilot)
    if cache_key in data_cache:
        return data_cache[cache_key]

    end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    start_dt = end_dt - timedelta(days=lookback_days)
    start_str = start_dt.strftime("%Y-%m-%d")

    metric = resolved_metric(source)
    if metric:
        # #4630: a resolved pseudo-source (measurable_metrics maps steps to one) reads every
        # source in the registry's METRIC_TRUTH facet and serves the resolved day rows.
        records = resolved_rows(metric, {s: _fetch_range(s, start_str, end_date, include_pilot) for s in sources_for(metric)})
    else:
        records = _fetch_range(source, start_str, end_date, include_pilot)
    data_cache[cache_key] = records
    return records


def _compute_ewma(values, decay):
    """
    Exponentially weighted moving average.
    Values are ordered chronologically — most recent value last.
    """
    if not values:
        return None
    n = len(values)
    weights = [(1 - decay) * (decay**i) for i in range(n - 1, -1, -1)]
    weight_sum = sum(weights)
    if weight_sum == 0:
        return None
    return sum(w * v for w, v in zip(weights, values)) / weight_sum


def _get_ewma_trend(metric_key, data_cache, end_date, include_pilot=False):
    """
    Compute EWMA trend direction and slope for a metric.

    Returns (direction, slope) where direction is 'up', 'down', or 'flat', and slope is
    the fractional change between the current EWMA and the EWMA as of EWMA_PRIOR_LAG
    observations ago. Fewer than EWMA_MIN_OBSERVATIONS readings is an honest (None, None):
    no trend, not a flat one — see prediction_grading for why that floor is what it is.
    """
    source = METRIC_SOURCES.get(metric_key)
    if not source:
        # Try stripping common suffixes
        for suffix in ["_7day_avg", "_14day_avg", "_30day_avg"]:
            if metric_key.endswith(suffix):
                source = METRIC_SOURCES.get(metric_key[: -len(suffix)])
                break
    if not source:
        return None, None

    records = _get_source_data(source, data_cache, end_date, 30, include_pilot)
    base_metric = metric_key
    for suffix in ["_7day_avg", "_14day_avg", "_30day_avg"]:
        if base_metric.endswith(suffix):
            base_metric = base_metric[: -len(suffix)]
            break

    series = _extract_metric_series(records, base_metric)
    values = [v for _, v in series]

    if len(values) < EWMA_MIN_OBSERVATIONS:
        logger.info("No EWMA trend for %s: %d observation(s), floor is %d", metric_key, len(values), EWMA_MIN_OBSERVATIONS)
        return None, None

    current_ewma = _compute_ewma(values, EWMA_DECAY)
    prior_values = values[: max(0, len(values) - EWMA_PRIOR_LAG)]
    prior_ewma = _compute_ewma(prior_values, EWMA_DECAY) if len(prior_values) >= EWMA_MIN_PRIOR_POINTS else None

    if current_ewma is None or prior_ewma is None or prior_ewma == 0:
        return None, None

    slope = (current_ewma - prior_ewma) / abs(prior_ewma)
    if slope > DIRECTIONAL_NOISE_THRESHOLD:
        direction = "up"
    elif slope < -DIRECTIONAL_NOISE_THRESHOLD:
        direction = "down"
    else:
        direction = "flat"

    return direction, slope


# =============================================================================
# EVALUATION LOGIC
# =============================================================================


def _get_effective_window(eval_spec, subdomain):
    """Domain-clamped evaluation window — delegates to the shared policy module
    (coach.prediction_windows, #3046); semantics unchanged."""
    return _effective_window_days(eval_spec, subdomain)


def _evaluate_machine(pred, eval_spec, data_cache, today_str):
    """
    Machine evaluation: metric crosses threshold within window.

    Steps:
      1. Fetch current metric value
      2. Apply condition against threshold
      3. Return status: confirmed / refuted / inconclusive

    A met condition is `confirmed` with beats_null=True (#2219) — the threshold
    is the bar the call had to clear, so a hit credits alpha the same way a miss
    debits beta. The spec's free-text `null_hypothesis` / `beats_null_if` keys
    are not read: neither is machine-checkable, and no writer emits them.
    """
    metric_key = eval_spec.get("metric")
    if not metric_key:
        return None

    threshold = eval_spec.get("threshold")
    condition = eval_spec.get("condition")

    # ── #813: legacy null-threshold rescue ────────────────────────────────────
    # Every machine-type spec written before the C-3 emission fix (2026-06-28)
    # carries threshold=None + condition='gt' regardless of the claim ('gt' was a
    # constant, not a signal). A threshold-less comparison can only ever grade
    # inconclusive, which is how the corpus starved the scorecard. When the claim
    # text yields a deterministic direction, re-route to the directional (EWMA)
    # evaluator — the same grading path C-3 gives new predictions. No inferable
    # direction → inconclusive with an explicit reason (expiry will retire it).
    if threshold is None:
        direction = infer_direction(None, pred.get("claim_natural") or "", metric_key)  # #3551: metric name excluded
        if direction:
            rescued_spec = dict(eval_spec)
            rescued_spec["condition"] = direction
            result = _evaluate_directional(pred, rescued_spec, data_cache, today_str)
            if result:
                result["reason"] = "[null-threshold machine spec re-routed to directional] " + result.get("reason", "")
            return result
        return {
            "status": "inconclusive",
            "reason": ("Machine spec has threshold=None (pre-C-3 emission bug) and the claim " "has no inferable direction"),
            "actual_value": None,
            "beats_null": False,
        }

    actual_value = _resolve_metric_value(metric_key, data_cache, today_str)

    if actual_value is None:
        return {
            "status": "inconclusive",
            "reason": f"No data available for metric '{metric_key}'",
            "actual_value": None,
            "beats_null": False,
        }

    result = _evaluate_condition(actual_value, condition, threshold)

    if result is None:
        return {
            "status": "inconclusive",
            "reason": f"Could not evaluate condition '{condition}'",
            "actual_value": round(actual_value, 4),
            "beats_null": False,
        }

    # ── #2219: a confirmed threshold call credits alpha, symmetrically ────────
    # This branch used to set beats_null=True only when the spec carried a truthy
    # `null_hypothesis`, and fall through to beats_null=False when it did not.
    # No writer in this repo has ever emitted that key (coach_state_updater's
    # _build_prediction_eval_spec hard-codes it to None; diary_claims omits it),
    # and the live corpus agrees — 0 of the 2,458 PREDICTION# rows standing on
    # 2026-08-08 carried one. So `_evaluate_all` could never reach its
    # `confirmed and beats_null` -> alpha branch from here, while every refuted
    # call took the unconditional beta branch: the posterior could only fall.
    #
    # The threshold IS the null on this path. The spec names a number and a
    # comparison the evaluator grades deterministically, so crossing it is the
    # falsifiable event — there is nothing further to beat, exactly as
    # `_evaluate_directional` has always treated a matched, above-noise move
    # (beats_null=True with no null-hypothesis gate). A free-text
    # `null_hypothesis` is not machine-checkable and therefore cannot change a
    # deterministic verdict; giving one real gating power would need its own
    # numeric spec field and an ADR-105 threshold derived from personal variance,
    # not a prose string. The `beats_null_if` three-way branch is gone with it:
    # all three of its arms assigned True, so it distinguished nothing.
    if result:
        status = "confirmed"
        beats_null = True
    else:
        status = "refuted"
        beats_null = False

    return {
        "status": status,
        "reason": (f"{metric_key}={actual_value:.4f} " f"{'meets' if result else 'fails'} " f"{condition} {threshold}"),
        "actual_value": round(actual_value, 4),
        "beats_null": beats_null,
    }


def _evaluate_directional(pred, eval_spec, data_cache, today_str, include_pilot=False):
    """Directional evaluation: did the metric move the called way ACROSS THE CALL'S OWN WINDOW?

    #4617: graded on the first vs last reading of [created_date, created_date + its STATED window]
    against a noise band derived from the window's own day-to-day changes — see
    coach.prediction_direction_window. A flat window refutes (#801); only missing data or a
    malformed call is inconclusive. An undated row keeps the legacy EWMA trend verdict.
    """
    window_days = eval_spec.get("evaluation_window_days") or _get_effective_window(eval_spec, (pred or {}).get("subdomain", ""))
    # #5533 (e): an HR call whose window spans the 2026-10-10 regime marker is re-baselined after it (health.hr_regime)
    pred, window_days, series_fn, regime = grading_quality.regime_adjust(
        pred or {}, eval_spec, window_days, today_str, _extract_metric_series, _fetch_range, data_cache
    )
    if regime and regime.get("verdict"):
        return regime["verdict"]
    result = direction_window.evaluate(
        pred,
        eval_spec,
        data_cache,
        today_str,
        window_days=window_days,
        get_source_data=_get_source_data,
        extract_metric_series=series_fn,
        ewma_trend=_get_ewma_trend,  # resolved at call time: the legacy path for an undated row
        noise_threshold=DIRECTIONAL_NOISE_THRESHOLD,
        include_pilot=include_pilot,
    )
    return grading_quality.note_regime(result, regime)


def _evaluate_point(pred, eval_spec, data_cache, today_str):
    """#3551 — delegates to prediction_point_grader with this module's own data path.
    #5533 (e): a number call priced before the 2026-10-10 HR regime marker and due after it has no single-regime comparison."""
    pred, _days, series_fn, regime = grading_quality.regime_adjust(
        pred,
        eval_spec,
        _get_effective_window(eval_spec, pred.get("subdomain", "")),
        today_str,
        _extract_metric_series,
        _fetch_range,
        data_cache,
    )
    if regime:
        return regime.get("verdict") or grading_quality.note_regime(
            evaluate_point(pred, eval_spec, data_cache, today_str, get_source_data=_get_source_data, extract_metric_series=series_fn),
            regime,
        )
    return evaluate_point(
        pred, eval_spec, data_cache, today_str, get_source_data=_get_source_data, extract_metric_series=_extract_metric_series
    )


def _evaluate_conditional(pred, eval_spec, data_cache, today_str):
    """
    Conditional evaluation: if X then Y.

    Structure in eval_spec:
      - condition_metric: the precondition metric (X)
      - condition_threshold: threshold for X
      - condition_condition: comparison operator for X
      - metric: the outcome metric (Y)
      - threshold: threshold for Y
      - condition: comparison operator for Y (overloaded, but Y's operator)

    If the precondition is not met, status remains 'pending' (re-evaluate later).
    If precondition met, evaluate Y normally.
    """
    if eval_spec.get("branches"):  # #5607: the antecedent tested on its frozen window; only the branch that held is graded
        graders = {"directional": _evaluate_directional, "point": _evaluate_point, "machine": _evaluate_machine}
        return conditional_branches.grade(pred, eval_spec, data_cache, today_str, _get_source_data, _extract_metric_series, graders)
    # Check precondition X
    cond_metric = eval_spec.get("condition_metric")
    cond_threshold = eval_spec.get("condition_threshold")
    cond_condition = eval_spec.get("condition_condition")

    if not cond_metric or cond_threshold is None or not cond_condition:
        return None  # Malformed conditional — skip

    x_value = _resolve_metric_value(cond_metric, data_cache, today_str)
    if x_value is None:
        return {
            "status": "pending",
            "reason": f"Precondition metric '{cond_metric}' has no data",
            "actual_value": None,
            "beats_null": False,
        }

    x_met = _evaluate_condition(x_value, cond_condition, cond_threshold)
    if not x_met:
        return {
            "status": "pending",
            "reason": (f"Precondition not met: {cond_metric}={x_value:.4f} " f"does not satisfy {cond_condition} {cond_threshold}"),
            "actual_value": None,
            "beats_null": False,
        }

    # Precondition met — evaluate Y
    y_result = _evaluate_machine(pred, eval_spec, data_cache, today_str)
    if y_result:
        y_result["reason"] = f"Precondition met ({cond_metric}={x_value:.4f} " f"{cond_condition} {cond_threshold}). " + y_result.get(
            "reason", ""
        )
    return y_result


# =============================================================================
# DYNAMO WRITES
# =============================================================================


def _update_prediction_status(prediction, evaluation, baseline=None):
    """Write a grade onto a row that is not yet settled — through `grade_corrections.write_first_grade`, which
    refuses a settled row (#5613: a settled grade changes only through `apply_correction`). False when refused/failed."""
    try:
        grade_corrections.write_first_grade(
            table, prediction, evaluation, outcome_notes=build_outcome_notes(evaluation, ALGO_VERSION), evaluator_version=ALGO_VERSION
        )
        pk = prediction.get("pk") or f"COACH#{prediction.get('coach_id', '')}"
        coach_baseline.write_stamp(table, pk, prediction.get("sk") or f"PREDICTION#{prediction.get('prediction_id', '')}", baseline)
        logger.info("Updated prediction %s -> %s", evaluation.get("prediction_id", "?"), evaluation["status"])
        return True
    except Exception as e:
        logger.error("Failed to update prediction %s: %s", evaluation.get("prediction_id", "?"), e)
        return False


def _update_bayesian_confidence(coach_id, subdomain, update_type):
    """
    Update the Bayesian confidence (Beta distribution) for a coach's subdomain.

    Beta(alpha, beta): alpha += 1 for success, beta += 1 for failure.
    Uninformed prior: Beta(1, 1).
    """
    pk = f"COACH#{coach_id}"
    sk = f"CONFIDENCE#{subdomain}"

    try:
        resp = table.get_item(Key={"pk": pk, "sk": sk})
        item = resp.get("Item")
        if item and item.get("tombstone"):
            # ADR-077: a tombstoned CONFIDENCE# row is a prior cycle's archive —
            # inheriting its Beta counts would contaminate the new cycle, and the
            # full-item put below would resurrect it. Start fresh instead.
            item = None

        if item:
            alpha = float(item.get("alpha", 1))
            beta_val = float(item.get("beta_param", 1))
        else:
            alpha = 1.0
            beta_val = 1.0

        if update_type == "success":
            alpha += 1
        elif update_type == "failure":
            beta_val += 1

        mean_confidence = alpha / (alpha + beta_val)
        # #1787: n = GRADED predictions only. This path increments by exactly 1 per
        # graded outcome, but the SAME Beta also carries #1481's fractional
        # conversational pseudo-observations — so the honest count subtracts them
        # (ONE shared definition, `coach_calibration.graded_sample_size`, used by both
        # writers; the conversational contribution stays disclosed in its own
        # accumulators, carried forward below).
        from coach.coach_calibration import graded_sample_size

        sample_size = graded_sample_size(
            alpha, beta_val, item.get("conversation_alpha") if item else 0, item.get("conversation_beta") if item else 0
        )

        new_item = {
            **experiment_stamp_for(pk, sk),
            "pk": pk,
            "sk": sk,
            "alpha": _scalar_to_decimal(alpha),
            "beta_param": _scalar_to_decimal(beta_val),
            "mean_confidence": _scalar_to_decimal(mean_confidence),
            "sample_size": Decimal(str(max(0, sample_size))),
            "subdomain": subdomain,
            "coach_id": coach_id,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            # #1481 (ADR-141): provenance of the LAST update — the conversation
            # path (lambdas/coach_calibration.py) stamps "conversation" here.
            "source": "data",
        }
        # #1481: carry the conversational contribution accumulators forward —
        # this full-item put must not erase the audit split ADR-141 requires.
        if item:
            for carry in ("conversation_alpha", "conversation_beta"):
                if item.get(carry) is not None:
                    new_item[carry] = item[carry]
        table.put_item(Item=new_item)
        logger.info(
            "Updated confidence for %s/%s: Beta(%.0f,%.0f) = %.3f (n=%d)",
            coach_id,
            subdomain,
            alpha,
            beta_val,
            mean_confidence,
            sample_size,
        )
    except Exception as e:
        logger.error("Failed to update Bayesian confidence for %s/%s: %s", coach_id, subdomain, e)


def _write_learning_record(coach_id, today_str, evaluation):
    """
    Write a LEARNING# record documenting the evaluation outcome.

    These records build an audit trail of what the coach got right and wrong,
    enabling downstream analysis of prediction calibration.

    #1841: coach_id is empty for the subject's own on-tape diary claims. Writing one
    would land a LEARNING# row on a `COACH#` partition with no coach — a phantom that
    every track-record and hit-rate surface reading `COACH#` would then count. The claim's
    own record already carries its graded outcome, so there is nothing to lose by
    skipping, and a coach's calibration to corrupt by not.

    #2119: COACH#* is a tagger-blind partition — stamp write-time provenance
    (experiment_stamp(), #1233) so this LEARNING# row self-describes its reset
    generation, matching this module's own _update_bayesian_confidence.
    """
    if not coach_id:
        return

    prediction_id = evaluation.get("prediction_id", "unknown")
    slug = _slugify(f"{prediction_id}-{evaluation.get('status', 'eval')}")
    pk = f"COACH#{coach_id}"
    sk = f"LEARNING#{today_str}#{slug}"

    try:
        item = {
            **experiment_stamp_for(pk, sk),
            "pk": pk,
            "sk": sk,
            "coach_id": coach_id,
            "date": today_str,
            "prediction_id": prediction_id,
            "channel": "data",  # #1481 (ADR-141): provenance — vs channel="conversation" from coach_calibration
            "evaluation_type": evaluation.get("evaluation_type", "machine"),
            "status": evaluation.get("status", ""),
            "metric": evaluation.get("metric", ""),
            "actual_value": _scalar_to_decimal(evaluation.get("actual_value")),
            "threshold": _scalar_to_decimal(evaluation.get("threshold")),
            "condition": evaluation.get("condition", ""),
            "subdomain": evaluation.get("subdomain", ""),
            "beats_null": evaluation.get("beats_null", False),
            "bayesian_update": evaluation.get("bayesian_update"),
            "reason": evaluation.get("reason", ""),
            "algo_version": ALGO_VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        # Remove None values to keep items clean
        item = {k: v for k, v in item.items() if v is not None}
        table.put_item(Item=item)
        logger.info("Wrote LEARNING record: %s / %s", pk, sk)
    except Exception as e:
        logger.error("Failed to write LEARNING record for %s: %s", prediction_id, e)


# =============================================================================
# MAIN EVALUATION LOOP
# =============================================================================


_BASELINE_IO = (_get_source_data, _extract_metric_series, DIRECTIONAL_NOISE_THRESHOLD)  # #4585: the rule reads the grader's own data path


def _evaluate_all(predictions, today_str, write=True):
    """
    Evaluate all pending predictions.

    For each prediction:
      1. Determine effective evaluation window (with domain minimum)
      2. Check if window has elapsed
      3. Route to appropriate evaluator (machine / directional / point / conditional)
      4. Handle expiry for unevaluable predictions
      5. Update prediction status in DynamoDB
      6. Update Bayesian confidence if confirmed or refuted
      7. Write LEARNING# record

    ``write=False`` (#5533) grades without steps 5-7 — the re-grade script's dry run and
    its correction path read the evaluation dicts (each carries its ``baseline`` stamp).

    Returns a list of evaluation result dicts.
    """
    today = datetime.strptime(today_str, "%Y-%m-%d")
    data_cache = {}  # Shared cache across all evaluations
    evaluations = []
    stats = {
        "confirmed": 0,
        "refuted": 0,
        "inconclusive": 0,
        "expired": 0,
        "skipped_window": 0,
        "skipped_error": 0,
        "pending": 0,
        "held": 0,  # #5607: rows under an owner evaluation hold — not graded, not expired
    }

    for pred in predictions:
        # #5607: BEFORE any window, grading or expiry logic — a held row emits nothing (no grade, no
        # confidence move, no learning row, no expiry) until the hold is released.
        if evaluation_hold.skip_held(pred, logger, stats) or conditional_branches.skip_misfiled(pred, logger, stats):  # #5611
            continue
        eval_spec = pred.get("evaluation", {})
        eval_type = eval_spec.get("type", "machine")
        coach_id = pred.get("coach_id", "")
        subdomain = pred.get("subdomain", "")
        prediction_id = pred.get("prediction_id") or pred.get("sk", "").replace("PREDICTION#", "")

        # Determine effective window with domain minimum enforcement
        effective_window = _get_effective_window(eval_spec, subdomain)

        # Check if evaluation window has elapsed
        created_date = pred.get("created_date")
        if not created_date:
            stats["skipped_error"] += 1
            continue

        try:
            created_dt = datetime.strptime(created_date, "%Y-%m-%d")
        except (ValueError, TypeError):
            stats["skipped_error"] += 1
            continue

        eval_deadline = created_dt + timedelta(days=effective_window)
        if today < eval_deadline:
            stats["skipped_window"] += 1
            continue  # Window hasn't elapsed yet

        # Route to appropriate evaluator
        try:
            # #4541: a count claim ("at least K of N days >= X") is COUNTED, or held ungraded — never routed to slope below.
            result = prediction_count_grader.grade(pred, eval_spec, data_cache, today_str, _get_source_data, _extract_metric_series)
            if result is None and eval_type == "machine":
                result = _evaluate_machine(pred, eval_spec, data_cache, today_str)
            elif result is None and eval_type in ("directional", "point"):  # #3551: point rides the same branch
                result = (_evaluate_point if eval_type == "point" else _evaluate_directional)(pred, eval_spec, data_cache, today_str)
            elif result is None and eval_type == "conditional":
                result = _evaluate_conditional(pred, eval_spec, data_cache, today_str)
            elif result is None:
                logger.info("Skipping unsupported evaluation type: %s", eval_type)
                stats["skipped_error"] += 1
                continue
        except Exception as e:
            logger.error("Evaluation error for %s (%s): %s", prediction_id, eval_type, e)
            stats["skipped_error"] += 1
            continue

        if result is None:
            stats["skipped_error"] += 1
            continue

        status = result.get("status", "inconclusive")
        past_grace = _check_expiry(pred, effective_window, today)

        # Retire any undecided call past the 2x window. #2221: this covered 'inconclusive'
        # only, so a conditional whose precondition never materialised stayed 'pending'
        # forever — re-graded daily, never decided, never retired, inflating GradableCount
        # while ADR-105's "every forecast is graded" went unmet. 'expired' moves no
        # confidence: a call the world never tested is not a hit and not a miss.
        if status in ("inconclusive", "pending") and past_grace:
            status = "expired"
            result["status"] = "expired"
            result["reason"] = (
                f"Expired: {(today - created_dt).days} days elapsed "
                f"(window={effective_window}, max={effective_window * EXPIRY_MULTIPLIER}). " + result.get("reason", "")
            )

        # Still inside the grace period — the precondition may yet arrive; don't write.
        if status == "pending":
            stats["pending"] += 1
            continue

        # Determine Bayesian update direction
        bayesian_update = None
        if status == "confirmed" and result.get("beats_null"):
            bayesian_update = "success"  # alpha += 1
        elif status == "refuted":
            bayesian_update = "failure"  # beta += 1
        # inconclusive, expired, or confirmed-but-matches-null: no update

        evaluation = {
            "prediction_id": prediction_id,
            "coach_id": coach_id,
            "subdomain": subdomain,
            "evaluation_type": result.get("evaluation_type", eval_type),  # #4541: "count" when the count rule graded it
            "metric": result.get("metric", eval_spec.get("metric", "")),
            "threshold": result.get("threshold", eval_spec.get("threshold")),
            "condition": result.get("condition", eval_spec.get("condition", "")),
            "actual_value": result.get("actual_value"),
            "status": status,
            "beats_null": result.get("beats_null", False),
            "bayesian_update": bayesian_update,
            "reason": result.get("reason", ""),
            "created_date": created_date,
            "evaluated_date": today_str,
            "evaluation_window_days": effective_window,
            # #2221: undecidable inside the grace period -> provisional, re-graded tomorrow.
            "grading_open": status == "inconclusive" and not past_grace,
            "window": result.get("window"),  # #4617: the start/end readings a direction call was graded on
            **grading_quality.stamp(pred, eval_spec, result, data_cache, effective_window, today_str),  # #5533 (a): flags + version
        }
        evaluations.append(evaluation)

        # Write status update to prediction record
        _bl = coach_baseline.stamp_at_grading(pred, result.get("rule_spec", eval_spec), result, status, data_cache, *_BASELINE_IO)  # #4585
        evaluation["baseline"] = _bl  # #5533: carried so a re-grade can write the stamp with its correction
        if not write:
            continue
        if _update_prediction_status(pred, evaluation, _bl) is False:
            continue  # #5613: a refused or failed write moves no confidence and writes no learning row

        # Update Bayesian confidence if applicable
        if bayesian_update and coach_id and subdomain:
            _update_bayesian_confidence(coach_id, subdomain, bayesian_update)

        # Write learning log record. #2221: a provisional grade writes none — one row per
        # day per undecided call would crowd real outcomes out of the 60-row window the
        # public coach profile reads. The terminal outcome writes exactly one.
        if not evaluation["grading_open"]:
            _write_learning_record(coach_id, today_str, evaluation)

        stats[status] = stats.get(status, 0) + 1

    _keys = ("confirmed", "refuted", "inconclusive", "expired", "pending", "skipped_window", "skipped_error", "held")  # #5607: + held
    logger.info("Evaluation stats: %s", " ".join(f"{k}={stats[k]}" for k in _keys))
    return evaluations, stats


# =============================================================================
# #534: EVENT-DRIVEN STANCE REFRESH — deterministic significant-event detector
# =============================================================================
#
# Epic #526's "weekly-frozen personality" gap: STANCE# (the coach-opinion) only
# refreshes on the Sunday batch (coach_history_summarizer.py), so a big Tuesday
# event changes nothing until the weekend. This runs at the end of the
# (already daily, already deterministic, already no-LLM) evaluation pass and
# fires an ASYNC, single-coach STANCE# refresh for the coach whose domain the
# event actually happened in — never a platform-wide refresh.
#
# Four event classes, each deterministic and read from data this run already
# has in memory or can cheaply read (no LLM, no guessing at "significance" —
# every trigger below is a hard, already-computed fact):
#   - prediction_refuted  — one of a coach's own predictions was just graded
#                            refuted by _evaluate_all above (free — already in
#                            memory). Coach: the prediction's own coach_id.
#   - sick_day_onset      — a sick day was logged for today and NOT yesterday
#                            (onset only, so a multi-day sick spell fires once,
#                            not once per day of the spell). Coach: physical_coach
#                            (longevity_medicine / "the long arc" — the closest
#                            of the 8 to a body-recovery owner; no dedicated
#                            recovery coach exists to route to instead).
#   - vice_relapse        — a habit_scores.vice_streaks entry dropped from >0
#                            to 0 between yesterday and today. Coach: mind_coach
#                            (behavioral_psychology — "the stories behind the
#                            streaks" is its own bio line in config/personas.json).
#   - weight_milestone    — today's resolved weight crossed one of the canonical
#                            _WEIGHT_MILESTONES thresholds (ai_context.py) that
#                            yesterday's resolved weight had not yet crossed —
#                            a strict crossing, not a fuzzy proximity window, so
#                            it fires exactly once, the day it's actually true.
#                            Coach: physical_coach (longevity_medicine — the
#                            milestones are framed as biological/longevity
#                            events: sleep-apnea risk, cardiovascular age, FFMI).
#
# Deliberately NOT covered here: "a PR" (a new personal record), even though
# the epic names it. The only existing PR computation
# (mcp/tools_training.py::tool_get_personal_records) is an MCP-package,
# on-demand, full-history scan (2000-01-01 → today) built on MCP-only helpers
# (get_profile / parallel_query_sources / get_sot) that aren't available to this
# bundle without a new cross-package coupling the deploy convention warns
# against (docs/CONVENTIONS.md — the single-file/bundle sibling-import trap).
# Rather than invent a cheaper, unvetted approximation, this is left as a named,
# documented fast-follow (see the PR description) instead of guessing broadly.
#
# Budget (matches epic #526's Budget line verbatim): capped Haiku calls, ≤2/day
# PLATFORM-WIDE (not per-coach) — a mid-week refresh is a nice-to-have, not the
# product; the $75/mo ceiling and the Sunday batch stay the priority. Same
# tier-1 cutoff as every other coach narrative (budget_guard "coach_narrative").

STANCE_EVENT_REFRESH_DAILY_CAP = 2  # epic #526 Budget: "Capped Haiku calls (≤2/day platform-wide)"

from ai.ai_context import _WEIGHT_MILESTONES  # noqa: E402 — the one canonical list (see ai_context._build_milestone_context)
from ai.budget_guard import allow as _budget_allow  # noqa: E402
from common.pacific_time import pacific_today  # #2811: THE Pacific day helper — DATE# keys are Pacific days
from health.sick_day_checker import check_sick_day  # noqa: E402

# physical_coach owns both sick-day onset and weight-milestone crossings (see
# the docstring above); mind_coach owns vice-streak relapses.
_SICK_DAY_COACH = "physical_coach"
_RELAPSE_COACH = "mind_coach"
_MILESTONE_COACH = "physical_coach"


def _detect_prediction_miss_events(evaluations):
    """A coach's own prediction was refuted THIS run — the coach's most
    confident public claims just took a deterministic, real hit. One event per
    coach even if multiple predictions refuted the same day (the cap is
    precious; the refresh reasons over the whole track record, not one miss)."""
    events = {}
    for e in evaluations or []:
        if e.get("status") != "refuted":
            continue
        coach_id = e.get("coach_id")
        if not coach_id or coach_id in events:
            continue
        claim = e.get("metric") or "a prediction"
        events[coach_id] = {
            "type": "prediction_refuted",
            "detail": f"a prediction about {claim} was just graded refuted ({e.get('reason', '')})".strip(),
        }
    return events


def _detect_sick_day_event(today_str, yesterday_str):
    """Sick day ONSET only (today flagged, yesterday not) — a multi-day sick
    spell must not re-fire the refresh once per day of the spell."""
    try:
        today_sick = check_sick_day(table, USER_ID, today_str)
        if not today_sick:
            return None
        yesterday_sick = check_sick_day(table, USER_ID, yesterday_str)
        if yesterday_sick:
            return None  # continuation, not onset
        reason = (today_sick or {}).get("reason") or "logged"
        return {"type": "sick_day_onset", "detail": f"a sick day was logged today ({reason})"}
    except Exception as e:
        logger.warning("[stance-event] sick day check failed (non-fatal): %s", e)
        return None


def _habit_scores_for(date_str):
    # #1969 (#946 class): habit_scores is EXPERIMENT_SCOPED — around a reset the
    # exact-key read can hit a tombstoned row, and a relapse "event" fired off
    # wiped vice_streaks would trigger stance refreshes from a cycle that no
    # longer exists. Tombstoned/wrong-phase rows read as absent.
    try:
        from experiment.phase_filter import singleton_visible

        resp = table.get_item(Key={"pk": f"{USER_PREFIX}habit_scores", "sk": f"DATE#{date_str}"})
        item = _decimal_to_float(resp.get("Item"))
        if not singleton_visible(item):
            return {}
        return item
    except Exception as e:
        logger.warning("[stance-event] habit_scores read failed for %s (non-fatal): %s", date_str, e)
        return {}


def _detect_relapse_event(today_str, yesterday_str):
    """Any vice whose streak dropped from >0 to 0 between yesterday and today."""
    today_vs = (_habit_scores_for(today_str) or {}).get("vice_streaks") or {}
    if not isinstance(today_vs, dict) or not today_vs:
        return None
    yesterday_vs = (_habit_scores_for(yesterday_str) or {}).get("vice_streaks") or {}
    if not isinstance(yesterday_vs, dict):
        return None
    relapsed = sorted(v for v, streak in today_vs.items() if streak == 0 and (yesterday_vs.get(v) or 0) > 0)
    if not relapsed:
        return None
    return {"type": "vice_relapse", "detail": f"the streak on {', '.join(relapsed)} just reset to 0"}


def _crossed_milestones(prior_weight, current_weight):
    """Milestones whose threshold sits strictly between prior and current
    weight — a downward crossing only (this is a weight-LOSS journey; a regain
    isn't the positive 'milestone' _WEIGHT_MILESTONES models)."""
    if prior_weight is None or current_weight is None or current_weight >= prior_weight:
        return []
    return [m for m in _WEIGHT_MILESTONES if current_weight <= m["weight_lbs"] < prior_weight]


def _detect_milestone_event(today_str, yesterday_str):
    """A canonical weight milestone (ai_context._WEIGHT_MILESTONES) crossed
    strictly between yesterday's and today's resolved weight.

    Each call gets its OWN fresh data_cache — _get_source_data's cache key is
    `{source}:{lookback_days}` (no end_date component, #534 audit), so sharing
    one cache dict across the today/yesterday calls would silently serve
    today's fetch back for the "yesterday" lookup too and the crossing check
    would never fire. Two isolated one-shot caches sidestep that trap cleanly
    rather than touching the shared caching helper other evaluators rely on.
    """
    try:
        current = _resolve_metric_value("weight_lbs", {}, today_str)
        prior = _resolve_metric_value("weight_lbs", {}, yesterday_str)
        crossed = _crossed_milestones(prior, current)
        if not crossed:
            return None
        deepest = min(crossed, key=lambda m: m["weight_lbs"])  # multiple crossed in one day -> report the furthest
        return {"type": "weight_milestone", "detail": f"'{deepest['name']}' just crossed — {deepest['significance']}"}
    except Exception as e:
        logger.warning("[stance-event] milestone check failed (non-fatal): %s", e)
        return None


def _detect_stance_events(evaluations, today_str, yesterday_str):
    """Union of all 4 deterministic event classes, deduped to ONE event per
    coach (first class wins if a coach somehow qualifies for two the same day).
    Returns {coach_id: {"type": ..., "detail": ...}}."""
    events = _detect_prediction_miss_events(evaluations)

    sick = _detect_sick_day_event(today_str, yesterday_str)
    if sick and _SICK_DAY_COACH not in events:
        events[_SICK_DAY_COACH] = sick

    relapse = _detect_relapse_event(today_str, yesterday_str)
    if relapse and _RELAPSE_COACH not in events:
        events[_RELAPSE_COACH] = relapse

    milestone = _detect_milestone_event(today_str, yesterday_str)
    if milestone and _MILESTONE_COACH not in events:
        events[_MILESTONE_COACH] = milestone

    return events


def _event_refresh_count_today(today_str):
    """How many event-driven STANCE# refreshes have already landed today,
    across all 8 coach partitions (cheap — 8 GetItems, no GSI/scan needed).
    Counts only trigger="event:*" writes, never the weekly Sunday batch, so
    the two caps stay independent of each other."""
    count = 0
    for coach_id in COACH_IDS:
        try:
            resp = table.get_item(Key={"pk": f"COACH#{coach_id}", "sk": f"STANCE#{today_str}"})
            item = resp.get("Item")
            if item and str(item.get("trigger", "")).startswith("event:"):
                count += 1
        except Exception as e:
            logger.warning("[stance-event] cap check read failed for %s (non-fatal): %s", coach_id, e)
    return count


def _fire_event_stance_refreshes(events, today_str):
    """Budget-gate, cap-enforce, and async-invoke coach-history-summarizer's
    mid-week single-coach refresh path (#534) for each detected event, up to
    STANCE_EVENT_REFRESH_DAILY_CAP total across the whole platform per day.

    Fail-soft throughout — a detection or invoke error here must never fail
    the prediction-evaluation run this is bolted onto.
    """
    if not events:
        return {"detected": 0, "fired": 0, "skipped": "no_events"}

    if not _budget_allow("coach_narrative"):
        logger.info("[stance-event] budget tier paused coach narratives — skipping all %d event(s)", len(events))
        return {"detected": len(events), "fired": 0, "skipped": "budget_tier"}

    already_today = _event_refresh_count_today(today_str)
    remaining = max(0, STANCE_EVENT_REFRESH_DAILY_CAP - already_today)
    if remaining <= 0:
        logger.info(
            "[stance-event] daily cap (%d) already reached (%d done) — skipping %d event(s)",
            STANCE_EVENT_REFRESH_DAILY_CAP,
            already_today,
            len(events),
        )
        return {"detected": len(events), "fired": 0, "skipped": "daily_cap_reached", "already_today": already_today}

    fired = []
    for coach_id, event_context in events.items():
        if len(fired) >= remaining:
            break
        try:
            _lambda_client.invoke(
                FunctionName="coach-history-summarizer",
                InvocationType="Event",  # async, fire-and-forget — never block the evaluator
                Payload=json.dumps(
                    {
                        "mode": "event_stance_refresh",
                        "coach_id": coach_id,
                        "trigger_event": event_context,
                    }
                ).encode(),
            )
            fired.append(coach_id)
            logger.info("[stance-event] fired mid-week refresh for %s (%s)", coach_id, event_context.get("type"))
        except Exception as e:
            logger.warning("[stance-event] invoke failed for %s (non-fatal): %s", coach_id, e)

    return {"detected": len(events), "fired": len(fired), "coaches": fired, "already_today": already_today}


# =============================================================================
# #727: SCIENTIFIC-LIVENESS HEARTBEAT
# =============================================================================


def _read_last_decided_date():
    """The date grading last produced a decided (confirmed/refuted) outcome, or
    None if the marker has never been written. Exact-key GetItem — not phase
    filtered (this is operational system-state, not experiment-scoped data)."""
    try:
        item = table.get_item(Key={"pk": _LAST_DECIDED_PK, "sk": _LAST_DECIDED_SK}).get("Item")
        return (item or {}).get("date")
    except Exception as e:
        logger.warning("[liveness] read last-decided marker failed (non-fatal): %s", e)
        return None


def _write_last_decided_date(today_str):
    """Stamp the last-decided marker to today. Called only when this run actually
    decided something, so the DaysSinceLastDecided gauge resets to 0."""
    try:
        table.put_item(
            Item={
                "pk": _LAST_DECIDED_PK,
                "sk": _LAST_DECIDED_SK,
                "date": today_str,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        )
    except Exception as e:
        logger.warning("[liveness] write last-decided marker failed (non-fatal): %s", e)


def _days_since(today_str, prior_str):
    """Whole days between two YYYY-MM-DD strings (>= 0), or the never sentinel if
    prior is missing/unparseable."""
    if not prior_str:
        return _NEVER_DECIDED_DAYS
    try:
        d = (datetime.strptime(today_str, "%Y-%m-%d") - datetime.strptime(prior_str, "%Y-%m-%d")).days
        return max(0, d)
    except (ValueError, TypeError):
        return _NEVER_DECIDED_DAYS


def emit_grading_liveness(stats, gradable_count, today_str, ungradeable_count=0):
    """#727: emit the scientific-liveness metrics EVERY run (even a zero run — the
    whole point is that a metric must be present daily for the stall alarm to have
    data). Returns the dict it emitted so the handler can surface + tests can pin it.

    - DecidedCount    — confirmed + refuted THIS run (the outcomes that fill the
      public track record). The number that has been silently 0 for weeks.
    - GradableCount   — evaluable predictions found this run (pending/confirming,
      non-qualitative). A gradability floor: >0 gradable but 0 decided over a long
      window is the exact stall this closes.
    - DaysSinceLastDecided — the gauge monitoring_stack.GradingStalled alarms on at
      >= 14. Reads the marker; if this run decided anything, resets to 0 and
      re-stamps the marker. Fail-soft — a metrics error must never sink evaluation.
    - UngradeablePendingCount / GradableShare (#3046) — pending-corpus composition.
      GradingStalled resets on ANY decided outcome, so a structurally-skipped
      qualitative MAJORITY was invisible to it (DIL-007: 28/50 pending). The share
      = gradable / (gradable + ungradeable-pending); monitoring alarms at < 0.5
      sustained (prediction-gradable-share-low). Emitted only when the pending
      corpus is non-empty — an empty board has no composition to judge, and the
      alarm treats missing data as not-breaching (a dead evaluator is
      GradingStalled's job, via its BREACHING gauge).
    """
    decided_count = int(stats.get("confirmed", 0)) + int(stats.get("refuted", 0))

    # #6408 (owner decision 2026-11-29): a method 2 RESOLUTION also resets the grading-stalled gauge, so the one
    # existing alarm keeps watching "is anything being decided" after cut-over. DecidedCount stays method 1 only.
    # Inert until the method is live: structured_resolved is 0 while structured_prediction_policy.ROUND_LIVE is off.
    if decided_count > 0 or int(stats.get("structured_resolved", 0) or 0) > 0:
        _write_last_decided_date(today_str)
        days_since = 0
    else:
        days_since = _days_since(today_str, _read_last_decided_date())

    pending_total = int(gradable_count) + int(ungradeable_count)
    gradable_share = (float(gradable_count) / pending_total) if pending_total > 0 else None

    payload = {
        "decided_count": decided_count,
        "gradable_count": int(gradable_count),
        "days_since_last_decided": days_since,
        "ungradeable_pending_count": int(ungradeable_count),
        "gradable_share": gradable_share,
    }
    try:
        metric_data = [
            {"MetricName": "DecidedCount", "Value": float(decided_count), "Unit": "Count"},
            {"MetricName": "GradableCount", "Value": float(gradable_count), "Unit": "Count"},
            {"MetricName": "DaysSinceLastDecided", "Value": float(days_since), "Unit": "Count"},
            {"MetricName": "UngradeablePendingCount", "Value": float(ungradeable_count), "Unit": "Count"},
        ]
        if gradable_share is not None:
            metric_data.append({"MetricName": "GradableShare", "Value": gradable_share, "Unit": "None"})
        _cw.put_metric_data(Namespace=LIVENESS_NAMESPACE, MetricData=metric_data)
        logger.info(
            "[liveness] decided=%d gradable=%d days_since_last_decided=%d ungradeable_pending=%d share=%s",
            decided_count,
            gradable_count,
            days_since,
            ungradeable_count,
            "n/a" if gradable_share is None else f"{gradable_share:.2f}",
        )
    except Exception as e:
        logger.warning("[liveness] metric emit failed (non-fatal): %s", e)
    return payload


# =============================================================================
# LAMBDA HANDLER
# =============================================================================


def lambda_handler(event: dict, context) -> dict:
    """
    Coach Prediction Evaluator entry point.

    Invoked daily by EventBridge. Fetches all pending/confirming predictions
    across all coaches, evaluates those whose window has elapsed, updates
    statuses, Bayesian confidence scores, and writes learning records.

    Returns a summary of all evaluations performed.
    """
    try:
        today_str = pacific_today()

        logger.info("coach-prediction-evaluator START date=%s", today_str)

        # Fetch all evaluable predictions (+ the legacy ungradeable-pending set, #3046)
        predictions, ungradeable = _fetch_predictions()

        # Run prediction evaluations (commitments are graded below regardless — a coach
        # can have follow-through to check even on a day with no open predictions).
        if predictions:
            evaluations, stats = _evaluate_all(predictions, today_str)
            logger.info("coach-prediction-evaluator COMPLETE: %d predictions evaluated out of %d found", len(evaluations), len(predictions))
        else:
            logger.info("No evaluable predictions found.")
            evaluations, stats = [], {}

        # #3046: retire legacy pending-qualitative records at window end — they have
        # no grading path and would otherwise pend forever. Fail-soft.
        retired_ungradeable = 0
        try:
            retired_ungradeable = _retire_ungradeable(ungradeable, today_str)
        except Exception as e:
            logger.error("Ungradeable retirement failed (non-fatal): %s", e)

        # #532: grade coach commitments' follow-through in the same lane (shares the
        # metric cache; deterministic, zero AI). Fail-soft — a commitment error must
        # never sink the prediction evaluation.
        commitment_stats: dict = {}
        commitment_pass_completed = False
        try:
            commitments, commitment_corpus = _fetch_commitments()
            commitment_stats = _evaluate_commitments(commitments, today_str, {}) if commitments else {}
            commitment_pass_completed = True
            # #3553: publish the tally the public scorecard reads. Written HERE, once a
            # day, rather than re-derived by /api/predictions on every request — that
            # would have doubled the endpoint's partition fan-out and re-opened the
            # #1527 origin-latency regression (CI measured 0.76s against a 0.70s budget).
            commitment_stats["tally"] = commitment_grading.write_tally(
                table, commitment_corpus, commitment_stats.pop("applied", None) or {}, today_str, logger
            )  # popped: it can carry hundreds of sks and the handler response is a log line
        except Exception as e:
            logger.error("Commitment evaluation failed (non-fatal): %s", e)
        # #3553 dead-man. Emit on every COMPLETED pass, including a wholly empty one —
        # an alarm with no daily datapoint cannot tell healthy from dead. But stay
        # SILENT when the pass itself failed: this lane is fail-soft, so a crash raises
        # nothing a Lambda Errors alarm would see, and a comforting due=0 would read as
        # "nothing was due" — the exact absence-as-zero this issue is about. Silence is
        # the honest signal, and the alarm treats missing data as breaching to hear it.
        if commitment_pass_completed:
            try:
                commitment_stats["liveness"] = commitment_grading.emit_liveness(_cw, commitment_stats, logger)
            except Exception as e:
                logger.error("Commitment liveness emit failed (non-fatal): %s", e)
        else:
            logger.error("[liveness] commitment pass FAILED — emitting no gauge, so the dead-man's missing-data breach can see it")

        # #534: deterministic significant-event detection -> mid-week STANCE#
        # refresh for the affected coach only. Fail-soft — a detection/invoke
        # error here must never sink prediction evaluation.
        stance_refresh_stats = {}
        try:
            yesterday_str = (datetime.strptime(today_str, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
            stance_events = _detect_stance_events(evaluations, today_str, yesterday_str)
            stance_refresh_stats = _fire_event_stance_refreshes(stance_events, today_str)
        except Exception as e:
            logger.error("Stance-event detection failed (non-fatal): %s", e)

        # #1386: resolve due Dispute Docket entries in the same deterministic
        # lane (ADR-105 — verdicts are code; the docket resolver reuses THIS
        # module's metric resolution + Bayesian update). Fail-soft — a docket
        # error must never sink prediction evaluation.
        docket_stats = {}
        try:
            from coach import dispute_docket

            docket_stats = dispute_docket.resolve_due(today_str)
        except Exception as e:
            logger.error("Dispute-docket resolution failed (non-fatal): %s", e)

        # #6408: structured predictions (method 2) are resolved AFTER and APART from the pass above, from each row's
        # own frozen rule, in a partition _fetch_predictions never reads — so nothing here can change a method 1
        # grade, and a resolution here counts toward none of the method 1 statistics or liveness gauges below.
        # Off (no read) while structured_prediction_policy.ROUND_LIVE is off. Fail-soft.
        structured_stats = {}
        try:
            from coach import structured_resolver

            structured_stats = structured_resolver.resolve_due(table, today_str)
        except Exception as e:
            logger.error("Structured-prediction resolution failed (non-fatal): %s", e)

        # #727: scientific-liveness — emit decided/gradable counts + the
        # days-since-last-decided gauge EVERY run (the stall alarm needs a daily
        # datapoint). gradable_count is the evaluable predictions found this run.
        liveness = {}
        try:
            liveness = emit_grading_liveness({**stats, **structured_stats}, len(predictions), today_str, ungradeable_count=len(ungradeable))
        except Exception as e:
            logger.error("Grading-liveness emit failed (non-fatal): %s", e)
        # #5518: the pre-registration dead-man — a failed scan emits nothing, and the alarm hears the silence.
        try:
            liveness["prereg_overdue"] = prereg_overdue.emit(
                _cw, prereg_overdue.scan(table, GRADING_COACH_IDS, HYPOTHESES_PK, today_str), logger
            )
        except Exception as e:
            logger.error("[#5518] pre-registration overdue scan failed — no datapoint, so prereg-overdue breaches: %s", e)

        return {
            "statusCode": 200,
            "date": today_str,
            "algo_version": ALGO_VERSION,
            "predictions_found": len(predictions),
            "predictions_evaluated": len(evaluations),
            "ungradeable_pending": len(ungradeable),
            "ungradeable_retired": retired_ungradeable,
            "stats": stats,
            "commitment_stats": commitment_stats,
            "stance_refresh_stats": stance_refresh_stats,
            "docket_stats": docket_stats,
            "structured_stats": structured_stats,
            "liveness": liveness,
            "evaluations": evaluations,
        }
    except Exception as e:
        logger.error("coach-prediction-evaluator FAILED: %s", e, exc_info=True)
        return {"statusCode": 500, "error": str(e)}
