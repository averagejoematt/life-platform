"""
Daily Brief Lambda — v2.82.0 (Compute refactor: reads pre-computed metrics from daily-metrics-compute Lambda)
Fires at 10:00am PT daily (18:00 UTC via EventBridge).

v2.2 changes:
  - MacroFactor workouts integration (exercise-level detail in Training Report)
  - Smart Guidance: AI-generated from all signals (replaces static table)
  - TL;DR line: single sentence under day grade
  - Weight: weekly delta callout
  - Sleep architecture: deep % + REM % in scorecard
  - Eight Sleep field name fixes (sleep_efficiency_pct, sleep_duration_hours)
  - Nutrition Report: meal timing in AI prompt
  - 4 AI calls: BoD, Training+Nutrition, Journal Coach, TL;DR+Guidance combined

v2.77.0 extraction:
  - html_builder.py   — build_html, hrv_trend_str, _section_error_html (~1,000 lines)
  - ai_calls.py       — all 4 AI call functions + data summary builders (~380 lines)
  - output_writers.py — write_dashboard_json, write_clinical_json, write_buddy_json,
                        evaluate_rewards, get_protocol_recs, sanitize_for_demo (~700 lines)
  Lambda shrinks from 4,002 → ~1,366 lines of orchestration logic.

Sections (15):
  1.  Day Grade + TL;DR (AI one-liner)
  2.  Yesterday's Scorecard (sleep architecture detail)
  3.  Readiness Signal
  4.  Training Report (exercise-level detail from Hevy, #485)
  5.  Nutrition Report (meal timing in AI prompt)
  6.  Habits Deep-Dive
  7.  CGM Spotlight (UPDATED: fasting proxy, hypo flag, 7-day trend)
  8.  Gait & Mobility (NEW: walking speed, step length, asymmetry, double support)
  9.  Habit Streaks
  10. Weight Phase Tracker (weekly delta callout)
  11. Today's Guidance (AI-generated smart guidance)
  12. Journal Pulse
  13. Journal Coach
  14. Board of Directors Insight
  15. Anomaly Alert

Profile-driven: all targets read from DynamoDB PROFILE#v1. No hardcoded constants.
4 AI calls: Board of Directors, Training+Nutrition Coach, Journal Coach, TL;DR+Guidance.

v2.54.0: Board of Directors prompt dynamically built from s3://matthew-life-platform/config/board_of_directors.json
         Falls back to hardcoded _FALLBACK_BOD_PROMPT if S3 config unavailable.
"""

import json
import os
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key

# -- Configuration from environment variables (with backwards-compatible defaults) --
_REGION = os.environ.get("AWS_REGION", "us-west-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "life-platform")
S3_BUCKET = os.environ.get("S3_BUCKET", "")
USER_ID = os.environ.get("USER_ID", "")
RECIPIENT = os.environ.get("EMAIL_RECIPIENT", "")
SENDER = os.environ.get("EMAIL_SENDER", "")

# BUG-11: Validate required env vars at startup with descriptive errors
_MISSING = [
    k for k, v in [("S3_BUCKET", S3_BUCKET), ("USER_ID", USER_ID), ("EMAIL_RECIPIENT", RECIPIENT), ("EMAIL_SENDER", SENDER)] if not v
]
if _MISSING:
    raise RuntimeError(f"daily-brief Lambda misconfigured — missing required env vars: {_MISSING}")

# BUG-10: Validate email format for recipient and sender
import re as _re

from common.macrofactor_fields import intake_window  # #5431: intake reads bounded at the Pacific today
from common.pacific_time import pacific_now, pacific_today  # #2817: THE Pacific frame — DATE#/day keys name Pacific calendar days
from health import nutrition_logging  # #6401: THE complete / partial / missing food-day definition

_EMAIL_RE = _re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
for _var, _addr in [("EMAIL_RECIPIENT", RECIPIENT), ("EMAIL_SENDER", SENDER)]:
    if not _EMAIL_RE.match(_addr):
        raise RuntimeError(f"daily-brief Lambda misconfigured — {_var}={_addr!r} is not a valid email address")

USER_PREFIX = f"USER#{USER_ID}#SOURCE#"
PROFILE_PK = f"USER#{USER_ID}"
# #1962: reset-genesis alarm-suppression marker, stamped by
# deploy/restart_pipeline.py's stamp_compute_staleness_window(). SYSTEM_STATE
# per phase_taxonomy.py's `SYSTEM#` prefix rule — same non-USER# singleton-key
# shape as dlq_consumer_lambda.py's LEDGER_PK.
GENESIS_ALARM_WINDOW_PK = "SYSTEM#alarm-windows"
GENESIS_ALARM_WINDOW_SK = "GENESIS#compute-pipeline-stale"

# #3430: daily-metrics-compute's OWN schedule — `cron(40 9 * * ? *)`, Pacific wall clock in
# config/schedules.json (the platform_timezone, #4284 / ADR-165). It is restated here because the staleness ops metric
# below is only ANSWERABLE after that cron has had its chance, and it is pinned against
# the CDK source by tests/test_compute_staleness_offschedule_3430.py so the two cannot
# drift (#2003's "read the registry, never hand-state a schedule" rule applied to the one
# place a Lambda has to know a sibling's clock).
COMPUTE_DEADLINE_PT_HOUR = 9
COMPUTE_DEADLINE_PT_MINUTE = 40

# -- AWS clients ---------------------------------------------------------------
dynamodb = boto3.resource("dynamodb", region_name=_REGION)
table = dynamodb.Table(TABLE_NAME)
ses = boto3.client("sesv2", region_name=_REGION)
s3 = boto3.client("s3", region_name=_REGION)
secrets = boto3.client("secretsmanager", region_name=_REGION)


# BUG-08: Emit EMF metric when optional layer module fails to import.
def _emit_module_load_failure(module_name: str) -> None:
    try:
        print(
            json.dumps(
                {
                    "_aws": {
                        "Timestamp": int(time.time() * 1000),
                        "CloudWatchMetrics": [
                            {
                                "Namespace": "LifePlatform/DailyBrief",
                                "Dimensions": [["Module"]],
                                "Metrics": [{"Name": "ModuleLoadFailure", "Unit": "Count"}],
                            }
                        ],
                    },
                    "Module": module_name,
                    "ModuleLoadFailure": 1,
                }
            )
        )
    except Exception as _e:
        logger.warning("[_emit_module_load_failure] metric emit failed: %s", _e)


# Board of Directors config loader
try:
    from coach import board_loader

    _HAS_BOARD_LOADER = True
except ImportError:
    _HAS_BOARD_LOADER = False
    import logging as _log

    _log.getLogger().warning("[daily] board_loader not available — using fallback prompts")
    _emit_module_load_failure("board_loader")

# Insight Ledger (IC-15)
try:
    from content import insight_writer

    insight_writer.init(table, USER_ID)
    _HAS_INSIGHT_WRITER = True
except ImportError:
    _HAS_INSIGHT_WRITER = False
    # NOTE: logger is initialized 15 lines below — use print() at module load time
    print("[WARN] insight_writer not available — insights will not be persisted")
    _emit_module_load_failure("insight_writer")

# AI-3: Output Validator — validates coaching text before delivery
try:
    from ai.ai_output_validator import validate_daily_brief_outputs

    _HAS_AI_VALIDATOR = True
except ImportError:
    _HAS_AI_VALIDATOR = False
    # NOTE: logger is initialized 10 lines below — use print() at module load time
    print("[WARN] ai_output_validator not available — AI output validation skipped")
    _emit_module_load_failure("ai_output_validator")

# OBS-1: Structured logger — JSON output for CloudWatch Logs Insights
try:
    from common.platform_logger import get_logger

    logger = get_logger("daily-brief")
except ImportError:
    import logging as _log

    logger = _log.getLogger("daily-brief")
    logger.setLevel(_log.INFO)

from ai import ai_calls, regen_deadline  # -- Extracted module imports ---------------------------------------------------
from common import (
    dry_run,  # #2255: one definition of what DRY_RUN suppresses
    send_ledger,  # DIL-025: the durable replay guard (redrive/async-retry)
)
from common.constants import EXPERIMENT_BASELINE_WEIGHT_LBS, EXPERIMENT_START_DATE  # ADR-058
from content import html_builder, output_writers
from experiment import phase_taxonomy  # ADR-077: the class registry the reads derive from (#2089)
from experiment.phase_filter import with_phase_filter  # ADR-058: default-deny pilot data
from ingestion import source_registry  # #2003: the canonical freshness set + thresholds
from intelligence import brief_domain_inputs, weight_recency  # #1894/#1924: a weigh-in carries its own date; #4358/#4359 coach blocks
from training import (
    session_count,  # #5387: THE session count; its zone2_total reads THE Zone 2 computation
    training_load,  # shared TSS-like load model + Banister core (layer module, #490)
)

from emails import brief_editorial_inputs, brief_lines, brief_trial  # #5056 readouts; #6163 editorial inputs; #6175 trial
from emails.brief_data_status import (  # #2326 quiet notice / #3049 partial-input notice
    build_data_status_banner_html,
    qualified_compute_outputs,
    scan_quiet_behavioral_sources,
)
from emails.daily_brief_lock import acquire_daily_brief_lock  # #2860 in-flight guard

# ai_calls can be init'd at import time (no dependency on locally-defined functions)
ai_calls.init(
    s3_client=s3,
    bucket=S3_BUCKET,
    has_board_loader=_HAS_BOARD_LOADER,
    board_loader_module=board_loader if _HAS_BOARD_LOADER else None,
)
# output_writers.init() is called lazily from lambda_handler via _init_output_writers()
# because it depends on fetch_range / fetch_date which are defined below.


# ── pure signal computations — extracted sibling (#1665, 2026-08-23) ─────────
# ==============================================================================
# HELPERS
# ==============================================================================
from common.digest_utils import coerce_int, d2f, get_food_delivery_streak_state, rhr_trend_str, safe_float  # shared helpers (#970)
from common.strava_read_seam import strava_read_seam  # #4419: multi-device strava duplicates removed at the read

from emails.daily_brief_signals import (  # noqa: F401,E402
    avg,
    clamp,
    compute_readiness,
    compute_tsb,
    dedup_activities,
    extract_journal_signals,
    fmt_num,
)


def fetch_date(source, date_str):
    try:
        r = table.get_item(Key={"pk": USER_PREFIX + source, "sk": "DATE#" + date_str})
        return strava_read_seam(source, d2f(r.get("Item")))
    except Exception:
        return None


def _compute_staleness_metric_value(compute_stale, today_str):
    """#1962: the value the ComputePipelineStaleness metric should report.

    `compute_stale` is the honest, user-facing signal (drives the email's own
    "data may be estimated" banner and is never altered by this function). The
    OPS ALARM METRIC additionally consults the declared genesis suppression
    window — see `_compute_staleness_alarm_suppressed` — so a reset-predictable
    false red doesn't page/digest as a real one. Returns (value, suppressed).
    """
    suppressed = bool(compute_stale) and _compute_staleness_alarm_suppressed(today_str)
    value = 1.0 if (compute_stale and not suppressed) else 0.0
    return value, suppressed


def _compute_staleness_observation_deadline(yesterday_str):
    """#3430: the earliest instant at which `yesterday`'s computed_metrics row can exist.

    `daily-metrics-compute` runs at COMPUTE_DEADLINE_PT_HOUR:MINUTE Pacific and writes the
    row for ITS yesterday. So the row for date D is written by the cron that fires on
    D+1 — before that instant the row is absent BY CONSTRUCTION, not by failure.

    Derived from the date being read rather than from "today" on purpose: a late/backfill
    run reading an old date is still entitled to report that date's row missing.
    """
    from common.pacific_time import PACIFIC

    run_day = datetime.strptime(yesterday_str, "%Y-%m-%d").date() + timedelta(days=1)
    local = datetime(run_day.year, run_day.month, run_day.day, COMPUTE_DEADLINE_PT_HOUR, COMPUTE_DEADLINE_PT_MINUTE, tzinfo=PACIFIC)
    return local.astimezone(timezone.utc)


def _compute_staleness_observation_authoritative(yesterday_str, event=None, now_utc=None):
    """#3430: may THIS run's staleness reading speak for the compute PIPELINE?

    `compute-pipeline-stale` asks exactly one question — did daily-metrics-compute put
    yesterday's row in place by the time the 17:00 UTC brief needed it? Two kinds of run
    cannot answer it, and both have fired the alarm:

    1. **A run before the upstream cron's own deadline.** It reads the row as absent
       because the compute has not run yet; its 1.0 describes the invoker's clock, not
       the pipeline. Measured over the 60 days of retained 5-minute data (2026-09-02,
       #3430): ComputePipelineStaleness emitted 1.0 exactly four times — 2026-07-26
       16:05Z and 16:10Z, 2026-07-27 16:35Z, 2026-08-30 15:55Z. Every one is before
       16:40Z; not one is the scheduled 17:00Z brief; and every scheduled run in the
       window emitted 0.0, INCLUDING the two cycle-11 genesis mornings #1962 was filed
       about. The 2026-08-30 15:55Z datapoint is the #3430 episode itself.
    2. **A DRY_RUN invocation.** common/dry_run.py already draws its line at
       "observability datapoints that describe the *pipeline* rather than this run".
       This datapoint's value is a function of when the run happened, so it sits on the
       far side of that line and #2255 sorted it onto the wrong one — the 2026-08-30
       episode was an operator's `{"dry_run": true}` invoke (the run's own first log
       line is the DRY_RUN banner) writing to a production alarm.

    Fail-open on an unparseable date: an unknown deadline must not silence a real red.
    """
    if event is not None and dry_run.is_dry_run(event):
        return False
    try:
        deadline = _compute_staleness_observation_deadline(yesterday_str)
    except Exception as _e:  # pragma: no cover - defensive; a malformed date is not a silencer
        logger.warning("#3430: could not derive the compute-staleness observation deadline: " + str(_e))
        return True
    return (now_utc or datetime.now(timezone.utc)) >= deadline


def _compute_staleness_alarm_suppressed(today_str):
    """#1962: is today inside a declared reset-cutover alarm-suppression window?

    A reset (deploy/restart_pipeline.py) predictably makes computed_metrics
    look stale for the first day or two post-genesis even when the compute
    chain is healthy — the intelligence wipe tombstones the outgoing cycle's
    "yesterday" row before the new cycle's compute has had a cron cycle to
    write a fresh one. Cycle 11 fired compute-pipeline-stale red on BOTH
    genesis-cutover mornings (2026-07-26, 2026-07-27) while DDB already held
    a healthy computed_metrics DATE#2026-07-27 row — an honest-at-fire-time
    but entirely foreseeable false red every future reset would reproduce.

    restart_pipeline.py's stamp_compute_staleness_window() writes a dated,
    auto-clearing marker at SYSTEM#alarm-windows / GENESIS#compute-pipeline-stale
    (SYSTEM_STATE per phase_taxonomy.py's `SYSTEM#` prefix rule — untouched by
    the wipe) with an explicit suppress_until date. This only gates the OPS
    ALARM METRIC below; it never touches `_compute_stale` / the email's own
    "data may be estimated" banner, so the reader-facing honesty contract
    (ADR-104) is unaffected — only the alarm's false positive is suppressed,
    and only for the declared span.
    """
    try:
        r = table.get_item(Key={"pk": GENESIS_ALARM_WINDOW_PK, "sk": GENESIS_ALARM_WINDOW_SK})
        item = r.get("Item")
        if not item:
            return False
        return today_str <= item.get("suppress_until", "")
    except Exception as _e:
        logger.warning("REL-1/#1962: could not read genesis alarm-suppression marker: " + str(_e))
        return False


# ── #2089: the brief's two shared raw-source readers go cross-phase by TAXONOMY ──
#
# `_latest_item` and `fetch_range` are the brief's generic readers — between them
# they feed the "latest measurements" line (dexa/measurements/labs), the 7/30-day
# HRV trend, the 60-day Strava window behind Banister CTL/ATL/TSB, and the
# 14/30/90-day weight trends. Both applied the ADR-058 phase filter, and the
# experiment reset tags every pre-genesis row phase=pilot (ADR-077), so on a fresh
# cycle both saw ONLY days since genesis:
#   * `_latest_item` is the #1203 shape exactly — newest-first `Limit: 1`, and
#     DynamoDB applies `Limit` BEFORE `FilterExpression`, so it read the single
#     newest row, discarded it for being pilot-tagged, and returned nothing. A
#     pre-genesis DEXA/labs/measurements record vanished from the brief entirely.
#   * `fetch_range` returned a window truncated at genesis, so a "7-day HRV trend"
#     on Day 2 was one point and the Banister load model ran on a stub window.
#
# The contract is the one #2079/#2080/#2081 settled: the BODY's timeseries does not
# reset when the experiment does, and the window (7/14/30/60/90d) is what bounds
# recency — not the phase tag. Rather than hard-code `include_pilot=True` at these
# two sites, the decision is DERIVED from phase_taxonomy per source, because these
# are generic readers: `fetch_range` is also called with `habit_scores`, which is
# EXPERIMENT_SCOPED (the weekly habit review is a current-cycle view by contract),
# and a blanket flip would have silently widened that read too. Deriving it means a
# future call site inherits the right behaviour from the source's own class instead
# of from whoever wrote the call.
#
# Fail-soft and conservative: an unknown source (classify raises KeyError by design
# so nothing defaults silently) keeps the current-cycle filter — the pre-#2089
# behaviour — rather than silently widening a read the taxonomy has not classified.
#
# NB these two functions build the partition key from the module-level USER_PREFIX
# constant, so the #2079 AST ratchet (which keys on a literal "#SOURCE#" inside the
# function) cannot see them and never carried debt records for them — that blind
# spot is #2090, a separate classification pass. They are pinned instead by direct
# behavioural tests in tests/test_genesis_blind_brief_windows_2089.py.
def _source_reads_cross_phase(source):
    """True when a read for `source` must ignore the ADR-058 phase filter (#2089).

    The phase filter is only meaningful for EXPERIMENT_SCOPED records — those are
    what the reset tombstones. RAW_TIMESERIES is kept forever and genesis-ANCHORED
    on read (date-clamped, not hidden); CROSS_PHASE and SYSTEM_STATE are invisible
    to the phase machinery altogether.
    """
    try:
        return phase_taxonomy.classify(USER_PREFIX + source) != phase_taxonomy.EXPERIMENT_SCOPED
    except Exception:
        return False


def _latest_item(source):
    """Fetch the most recent record for a source (e.g., dexa, labs, measurements).

    Cross-phase for non-scoped sources (#2089) — see the block comment above.
    """
    try:
        kwargs = with_phase_filter(
            {
                "KeyConditionExpression": Key("pk").eq(USER_PREFIX + source) & Key("sk").begins_with("DATE#"),
                "ScanIndexForward": False,
                "Limit": 1,
            },
            include_pilot=_source_reads_cross_phase(source),
        )
        r = table.query(**kwargs)
        items = r.get("Items", [])
        return strava_read_seam(source, d2f(items[0]) if items else None)
    except Exception:
        return None


def fetch_range(source, start, end):
    """Fetch every record for a source in [start, end].

    Cross-phase for non-scoped sources (#2089) — see the block comment above. The
    date window is what bounds the answer; the phase tag is not.
    """
    _w = intake_window(source, start, end)  # #5431: never read an intake source past the Pacific today
    if _w is None:
        return []
    start, end = _w
    try:
        kwargs = with_phase_filter(
            {
                "KeyConditionExpression": "pk = :pk AND sk BETWEEN :s AND :e",
                "ExpressionAttributeValues": {":pk": USER_PREFIX + source, ":s": "DATE#" + start, ":e": "DATE#" + end + "~"},
            },
            include_pilot=_source_reads_cross_phase(source),
        )
        r = table.query(**kwargs)
        return strava_read_seam(source, [d2f(i) for i in r.get("Items", [])])
    except Exception:
        return []


# ── WR-48 "Data Status" banner: the per-source staleness scan (#2080) ──────────
#
# The source SET and the thresholds are module-level so they are derivable by a
# guard (a list buried inside lambda_handler could not be checked against
# phase_taxonomy) and so the scan itself is testable without running the brief.
#
# #2221: these were hand-kept literals that disagreed with the canonical thresholds
# on most of the list (withings 48h vs 168h, todoist 48 vs 72, macrofactor 48 vs 96,
# food_delivery 2160 vs 336) and still watched ADR-074-paused `garmin` — so the
# banner cried wolf on four healthy sources daily and could not report a
# food-delivery pipe dead for 76 days. Derived from source_registry now (#2003).
STALENESS_SOURCES = sorted(source_registry.checker_sources())
STALENESS_DEFAULT_THRESHOLD_DAYS = source_registry.DEFAULT_STALE_HOURS / 24
STALENESS_THRESHOLD_OVERRIDE_DAYS = {k: h / 24 for k, h in source_registry.stale_hours_overrides(STALENESS_SOURCES).items()}


def scan_stale_sources(today_d, user_id=None):
    """Return one dict per stale source: {source, age_days, last_date|label}.

    The read is CROSS-PHASE on purpose (#2080 — a recurrence of the closed #1203).
    DynamoDB applies `Limit` BEFORE `FilterExpression`, so a newest-first Limit:1
    query with the ADR-058 phase filter attached reads the single newest row and
    then discards it whenever it is pilot-tagged. Because the experiment reset tags
    every pre-genesis row phase=pilot (ADR-077), on a fresh cycle every source whose
    newest row predates genesis came back empty and was reported as "no data" —
    indistinguishable from a genuinely dead pipe, and a guaranteed false alarm each
    cycle for the long-threshold sources (food_delivery 90d, measurements 60d),
    whose newest row is legitimately old.

    Staleness asks "is this SENSOR still producing", which is a question about the
    pipe, not about the experiment generation; every source in STALENESS_SOURCES is
    classed RAW_TIMESERIES by phase_taxonomy (kept across resets by contract), and
    the answer is bounded by the date arithmetic below, not by the phase tag — so a
    genuinely stale source still alarms with its true age. This also restores parity
    with freshness_checker_lambda, the canonical freshness path this block's comment
    claims to mirror, which has never phase-filtered its recency reads.

    Guarded by tests/test_genesis_blind_reads_2080_2081.py.
    """
    user_id = user_id or os.environ.get("USER_ID", "matthew")
    stale = []
    for src in STALENESS_SOURCES:
        threshold_d = STALENESS_THRESHOLD_OVERRIDE_DAYS.get(src, STALENESS_DEFAULT_THRESHOLD_DAYS)
        try:
            kwargs = with_phase_filter(
                {
                    "KeyConditionExpression": Key("pk").eq(f"USER#{user_id}#SOURCE#{src}") & Key("sk").begins_with("DATE#"),
                    "Limit": 1,
                    "ScanIndexForward": False,
                },
                include_pilot=True,  # #2080: cross-phase staleness
            )
            items = table.query(**kwargs).get("Items", [])
            if not items:
                stale.append({"source": src, "age_days": None, "label": "no data"})
                continue
            sk = items[0].get("sk", "")
            date_part = sk.split("DATE#", 1)[1][:10] if sk.startswith("DATE#") else ""
            last_d = datetime.strptime(date_part, "%Y-%m-%d").date()
            age = (today_d - last_d).days
            if age >= threshold_d:
                stale.append({"source": src, "age_days": age, "last_date": last_d.isoformat()})
        except Exception:
            pass
    return stale


def fetch_hevy_workouts(date_str):
    """Fetch Hevy per-workout records for one date, mapped into the legacy
    macrofactor_workouts Training Report shape the html_builder renderer expects.

    #485: macrofactor_workouts stopped ingesting ~4 months ago; Hevy is now the
    live strength source (hourly ingestion, ADR-060). Hevy's schema is one DDB
    item PER WORKOUT with sk=DATE#{date}#WORKOUT#{id} (possibly several a day),
    unlike macrofactor_workouts' one-item-per-day daily aggregate — so this uses
    a begins_with query rather than fetch_date's exact-sk get_item, and folds
    the per-workout records back into the day-aggregate shape the template renders:
        {"workouts": [{"workout_name", "exercises": [{"exercise_name", "sets": [...]}]}],
         "total_volume_lbs", "total_sets"}
    Hevy sets carry weight_kg (converted to lbs here) and rpe (NOT rir — a
    different scale, so it's intentionally left unset rather than mislabeled).
    """
    try:
        kwargs = with_phase_filter(
            {
                "KeyConditionExpression": Key("pk").eq(USER_PREFIX + "hevy") & Key("sk").begins_with("DATE#" + date_str),
            }
        )
        r = table.query(**kwargs)
        items = [d2f(i) for i in r.get("Items", [])]
    except Exception:
        items = []
    if not items:
        return None

    workouts = []
    total_sets = 0
    total_volume_lbs = 0.0
    for rec in items:
        exercises_out = []
        for ex in rec.get("exercises") or []:
            sets_out = []
            for s in ex.get("sets") or []:
                weight_kg = safe_float(s, "weight_kg")
                reps = s.get("reps")
                weight_lbs = round(weight_kg / 0.45359237, 1) if weight_kg is not None else None
                if weight_lbs is not None and reps is not None:
                    total_volume_lbs += weight_lbs * float(reps)
                total_sets += 1
                sets_out.append({"reps": reps, "weight_lbs": weight_lbs})
            exercises_out.append({"exercise_name": ex.get("name") or "?", "sets": sets_out})
        workouts.append({"workout_name": rec.get("title") or "Strength Session", "exercises": exercises_out})

    return {
        "workouts": workouts,
        "total_volume_lbs": round(total_volume_lbs, 1),
        "total_sets": total_sets,
    }


def _normalize_whoop_sleep(item):
    """Map Whoop sleep field names to common schema used by Daily Brief."""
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
            # ADR-104 (#2221): `out.get(src_field, 0)` published a factual 0.0% for an
            # absent breakdown, dragging write_clinical_json's 30-day average to zero.
            if out.get(src_field) is None:
                continue
            try:
                hrs = float(out[src_field])
                if pct_field not in out:
                    out[pct_field] = round(hrs / dur * 100, 1)
            except (TypeError, ValueError):
                pass
    if "time_awake_hours" in out and "waso_hours" not in out:
        out["waso_hours"] = out["time_awake_hours"]
    if "disturbance_count" in out and "toss_and_turns" not in out:
        out["toss_and_turns"] = out["disturbance_count"]
    return out


def fetch_journal_entries(date_str):
    try:
        kwargs = with_phase_filter(
            {
                "KeyConditionExpression": "pk = :pk AND begins_with(sk, :prefix)",
                "ExpressionAttributeValues": {":pk": USER_PREFIX + "notion", ":prefix": "DATE#" + date_str + "#journal#"},
            }
        )
        r = table.query(**kwargs)
        return [d2f(i) for i in r.get("Items", [])]
    except Exception as e:
        logger.warning("fetch_journal_entries: " + str(e))
        return []


def fetch_social_posts(start, end):
    """#1671 (epic #1668): enriched inbound social posts, human-origin only (#1670 membrane).
    Fail-soft: a query error or an unprovisioned channel yields []. Channel set is
    registry-derived (#2808); SOCIAL_CHANNELS overrides.
    """
    env = os.environ.get("SOCIAL_CHANNELS", "")
    channels = [c.strip() for c in env.split(",") if c.strip()] or source_registry.social_channel_source_ids()
    out = []
    for ch in channels:
        try:
            kwargs = with_phase_filter(
                {
                    "KeyConditionExpression": "pk = :pk AND sk BETWEEN :s AND :e",
                    # sk=DATE#{date}#{post_id}; the #~ upper bound sorts after every suffix on the end day.
                    "ExpressionAttributeValues": {":pk": USER_PREFIX + ch, ":s": "DATE#" + start, ":e": "DATE#" + end + "#~"},
                }
            )
            r = table.query(**kwargs)
            out.extend(d2f(i) for i in r.get("Items", []) if str(i.get("origin", "")) != "platform")
        except Exception as e:
            logger.warning("fetch_social_posts(%s): %s", ch, e)
    return out


def fetch_profile():
    from intelligence.intelligence_common import fetch_profile as _shared_fetch_profile

    return _shared_fetch_profile(table, USER_ID)


def get_current_phase(profile, current_weight_lbs):
    phases = profile.get("weight_loss_phases", [])
    for p in phases:
        if current_weight_lbs >= p.get("end_lbs", 0):
            return p
    return phases[-1] if phases else None


# ==============================================================================
# DATA GATHERING
# ==============================================================================


def _emit_source_fetch_metrics(sources: dict) -> None:
    """OBS-06: Per-source DataPresent metric via EMF stdout. Zero-config CloudWatch."""
    ts = int(time.time() * 1000)
    for source, data in sources.items():
        try:
            print(
                json.dumps(
                    {
                        "_aws": {
                            "Timestamp": ts,
                            "CloudWatchMetrics": [
                                {
                                    "Namespace": "LifePlatform/DailyBrief",
                                    "Dimensions": [["Source"]],
                                    "Metrics": [{"Name": "DataPresent", "Unit": "Count"}],
                                }
                            ],
                        },
                        "Source": source,
                        "DataPresent": 1 if data else 0,
                    }
                )
            )
        except Exception as _e:
            logger.warning("[_emit_source_fetch_metrics] metric emit failed for %s: %s", source, _e)


def training_facts(data):
    """(Zone 2 minutes this week, miles over 30 days, sessions over 30 days) for the brief and its public stats.

    #2221/#1917: Zone 2 is measured zone minutes, never a whole activity's moving time. #5387: it is THE Zone 2
    computation (#4627, as /api/zone2) — each session once, Hevy's own push of a gym visit an echo of the Hevy
    session — never Strava's day `total_zone2_seconds`, which held the ride's minutes under both; and the 30-day
    count is THE session count (one gym visit is one session). The 30-day totals are None on an empty partition:
    absence, not a measured "you did nothing" (#2221)."""
    strava_30d, hevy = data.get("strava_30d") or [], data.get("hevy_30d")
    z2 = session_count.zone2_total(data.get("strava_7d") or [], hevy=hevy)
    if not strava_30d:
        return z2, None, None
    miles = round(sum(float(d.get("total_distance_miles") or 0) for d in strava_30d), 1)
    return z2, miles, session_count.count(strava=strava_30d, hevy=hevy)["sessions"]


def gather_daily_data(profile, yesterday):
    today = pacific_now().date()

    whoop = fetch_date("whoop", yesterday)
    sleep = _normalize_whoop_sleep(whoop)  # Whoop is now SOT for sleep duration/staging
    apple = fetch_date("apple_health", yesterday)
    # #6401: only a COMPLETE day is yesterday's intake. A partly imported row (the export was taken while the day was
    # still being logged) or a summary-only row is absent data here, so both formats say the export has not arrived
    # for the day (`brief_editorial.nutrition_arrival`) instead of grading a breakfast as the day.
    macrofactor = nutrition_logging.intake_day(fetch_date("macrofactor", yesterday))
    strava = fetch_date("strava", yesterday)
    habitify = fetch_date("habitify", yesterday)
    garmin = fetch_date("garmin", yesterday)
    whoop_today = fetch_date("whoop", today.isoformat())

    # DEXA, measurements, labs — latest records (not date-specific; periodic data)
    dexa = _latest_item("dexa")
    measurements = _latest_item("measurements")
    # #3792: the WHOLE draw history, chronological (newest last), not just the newest
    # record — `total_draws` and the "periodic draws over your full history" framing are
    # properties of the LIST. `_build_labs_data` is the only consumer of this key, and
    # `coach_brief_input_gate.data_inventory` already treats a list as present.
    labs_draws = fetch_range("labs", "1900-01-01", today.isoformat())

    # Strength workout detail — exercise-level (v2.2 MacroFactor; repointed to
    # Hevy per #485, macrofactor_workouts having gone dark ~4 months ago)
    mf_workouts = fetch_hevy_workouts(yesterday)

    journal_entries = fetch_journal_entries(yesterday)
    journal = extract_journal_signals(journal_entries)

    # #1671: inbound social posts (trailing 7d), enriched + routed to a coach surface.
    social_posts = fetch_social_posts((today - timedelta(days=7)).isoformat(), yesterday)

    hrv_7d_recs = fetch_range("whoop", (today - timedelta(days=7)).isoformat(), yesterday)
    hrv_30d_recs = fetch_range("whoop", (today - timedelta(days=30)).isoformat(), yesterday)
    # #4999: the post-marker, AF-day-excluded HRV + RHR baselines daily-metrics-compute stores (a NULL cell is skipped, #2221).
    _bl = hr_regime.trailing_baselines(hrv_30d_recs, ("hrv", "resting_heart_rate"), today, yesterday, fetch_range=fetch_range)
    hrv_7d_vals, hrv_30d_vals = _bl[("hrv", 7)][0], _bl[("hrv", 30)][0]
    rhr_7d_vals, rhr_30d_vals = _bl[("resting_heart_rate", 7)][0], _bl[("resting_heart_rate", 30)][0]
    strava_60d = fetch_range("strava", (today - timedelta(days=60)).isoformat(), yesterday)
    tsb = compute_tsb(strava_60d, today)
    strava_7d_cutoff = (today - timedelta(days=7)).isoformat()
    strava_7d = [r for r in strava_60d if r.get("sk", "").replace("DATE#", "") >= strava_7d_cutoff]
    # #2221: sliced, not re-read — public_stats' 30-day totals were hard-coded zeros
    # because this window was computed here and then dropped.
    strava_30d_cutoff = (today - timedelta(days=30)).isoformat()
    strava_30d = [r for r in strava_60d if r.get("sk", "").replace("DATE#", "") >= strava_30d_cutoff]

    # Weight: latest + 7-day ago for weekly delta
    # 30-day lookback so a few days without weighing doesn't null out the homepage
    withings_recent = fetch_range("withings", (today - timedelta(days=30)).isoformat(), yesterday)
    latest_weight = next((wt for w in reversed(withings_recent) if (wt := safe_float(w, "weight_lbs"))), None)
    # G-3 FIX: extend to 90-day lookback if 30-day found nothing (e.g. scale not used for weeks)
    if not latest_weight:
        withings_90d_wt = fetch_range("withings", (today - timedelta(days=90)).isoformat(), yesterday)
        for w in reversed(withings_90d_wt):
            wt = safe_float(w, "weight_lbs")
            if wt:
                latest_weight = wt
                break

    # #1924: the reading's own date has to travel with it. `latest_weight` above is a
    # bare float, and the window it comes from ENDS AT `yesterday` by construction — so
    # on a day when the brief runs before a fresh weigh-in lands (or simply after a
    # skipped morning) it is the most recent AVAILABLE weight, not the current one. The
    # physical coach was handed exactly that and narrated "the latest reading is 316.3
    # lbs" while the cockpit served 317.0 from today's weigh-in. Same defect #1894 fixed
    # in ai_expert_analyzer; this is the OTHER coach generator, which never got it.
    # Reuses that module rather than re-deriving staleness — one definition, two callers.
    weight_recency_facts = weight_recency.summarize_weight_readings(withings_recent, today.isoformat())

    withings_14d = fetch_range("withings", (today - timedelta(days=14)).isoformat(), yesterday)
    # #2221: one definition, one place — the compute Lambda resolves the same concept
    # through this helper, so the weekly delta no longer flips on which pipeline ran.
    week_ago_weight = weight_recency.week_ago_weight(withings_14d, (today - timedelta(days=7)).isoformat())

    # Avatar weight: 30-day lookback so avatar doesn't reset to frame 1 on missed weigh-ins
    avatar_weight = latest_weight
    if not avatar_weight:
        for w in reversed(withings_14d):
            wt = safe_float(w, "weight_lbs")
            if wt:
                avatar_weight = wt
                break
    if not avatar_weight:
        withings_30d = fetch_range("withings", (today - timedelta(days=30)).isoformat(), yesterday)
        for w in reversed(withings_30d):
            wt = safe_float(w, "weight_lbs")
            if wt:
                avatar_weight = wt
                break

    apple_7d = fetch_range("apple_health", (today - timedelta(days=7)).isoformat(), yesterday)  # CGM trend + 7d steps baseline

    # Cumulative sleep debt (last 7 days) for smart guidance
    sleep_7d = [_normalize_whoop_sleep(i) for i in hrv_7d_recs]  # #4630: the same 7-day Whoop read, not a second query
    target_hrs, sleep_debt_hrs = profile.get("sleep_target_hours_ideal", 7.5), 0.0
    for s in sleep_7d:
        dur = safe_float(s, "sleep_duration_hours")
        if dur is not None:
            sleep_debt_hrs += max(0, target_hrs - dur)

    anomaly = fetch_anomaly_record(yesterday)

    # Supplements — last 7 days for adherence context
    supplements_today = fetch_date("supplements", yesterday)
    supplements_7d = fetch_range("supplements", (today - timedelta(days=7)).isoformat(), yesterday)
    habitify_7d = fetch_range("habitify", (today - timedelta(days=7)).isoformat(), yesterday)

    # Todoist — task load snapshot for decision fatigue signal
    todoist_yesterday = fetch_date("todoist", yesterday)

    # Weather — yesterday + today (pre-populated by weather-data-ingestion Lambda)
    weather_yesterday = fetch_date("weather", yesterday)
    weather_today = fetch_date("weather", today.isoformat())

    # Travel — check if currently traveling (v2.40.0), read CROSS-PHASE (#2109).
    #
    # SOURCE#travel is RAW_TIMESERIES, and TRIP# rows are the one shape in it that
    # carries NO date in its sort key. The tagger therefore falls through to its
    # timestamp fallbacks (created_at/stored_at/ingested_at) and tags a trip by WHEN IT
    # WAS BOOKED, not when it happens — so a trip booked before a genesis but occurring
    # inside the cycle was tagged pilot and vanished from the brief, taking the brief's
    # travel-aware sleep and circadian framing with it.
    #
    # Two things settle this. The row's own `start_date`/`end_date` are what decide
    # whether the trip is active — the loop below does exactly that — so the phase tag
    # was answering a question nobody asked. And the brief was the OUTLIER: the two
    # sibling readers of this same partition, `anomaly_detector_lambda._check_travel`
    # and `mcp/tools_lifestyle._is_traveling`, have always read it unfiltered. This
    # aligns the brief with them rather than inventing a third behaviour.
    #
    # A literal include_pilot=True rather than the per-source derivation used elsewhere
    # in this file, because the source is fixed at this call site — the derivation
    # exists for readers that take a `source` argument.
    travel_active = None
    try:
        travel_kwargs = with_phase_filter(
            {
                "KeyConditionExpression": "pk = :pk AND begins_with(sk, :prefix)",
                "ExpressionAttributeValues": {":pk": USER_PREFIX + "travel", ":prefix": "TRIP#"},
            },
            include_pilot=True,
        )
        travel_resp = table.query(**travel_kwargs)
        for trip in travel_resp.get("Items", []):
            start = trip.get("start_date", "")
            end = trip.get("end_date") or "9999-12-31"
            if start <= yesterday <= end:
                travel_active = {
                    "destination": trip.get("destination_city", "Unknown"),
                    "country": trip.get("destination_country", ""),
                    "timezone": trip.get("destination_timezone", ""),
                    "tz_offset": trip.get("tz_offset_hours", 0),
                    "direction": trip.get("direction", ""),
                    "start_date": start,
                }
                break
    except Exception as e:
        logger.warning("trip_data_parse: %s", e)

    # Blood pressure — from apple_health record (v2.40.0)
    bp_data = None
    bp_sys = safe_float(apple, "blood_pressure_systolic")
    bp_dia = safe_float(apple, "blood_pressure_diastolic")
    if bp_sys is not None and bp_dia is not None:
        bp_data = {
            "systolic": bp_sys,
            "diastolic": bp_dia,
            "pulse": safe_float(apple, "blood_pressure_pulse"),
            "readings": int(apple.get("blood_pressure_readings_count", 1)) if apple.get("blood_pressure_readings_count") else 1,
        }
        # AHA classification
        if bp_sys > 180 or bp_dia > 120:
            bp_data["class"] = "Crisis"
            bp_data["class_color"] = "#dc2626"
        elif bp_sys >= 140 or bp_dia >= 90:
            bp_data["class"] = "Stage 2"
            bp_data["class_color"] = "#dc2626"
        elif bp_sys >= 130 or bp_dia >= 80:
            bp_data["class"] = "Stage 1"
            bp_data["class_color"] = "#d97706"
        elif bp_sys >= 120:
            bp_data["class"] = "Elevated"
            bp_data["class_color"] = "#d97706"
        else:
            bp_data["class"] = "Normal"
            bp_data["class_color"] = "#059669"

    # IC-2: Pre-computed insight context (written by daily-insight-compute Lambda at 9:42 AM)
    computed_insights = fetch_date("computed_insights", yesterday)
    if computed_insights:
        logger.info("Computed insights loaded for " + yesterday)
    else:
        logger.info("No computed_insights for " + yesterday + " — IC-2 Lambda may not have run yet")

    # BS-09: ACWR training load (written by acwr-compute Lambda at 9:55 AM)
    computed_metrics = fetch_date("computed_metrics", yesterday)
    if computed_metrics and computed_metrics.get("acwr"):
        # #2243: writer stores these prefixed (acwr_zone/acwr_alert) — the bare
        # names never existed, so this log line always printed "?" and never ALERT.
        _acwr_zone = computed_metrics.get("acwr_zone", "?")
        _acwr_alert = computed_metrics.get("acwr_alert", False)
        logger.info(
            "ACWR loaded for %s: %s (%s)%s",
            yesterday,
            round(float(computed_metrics["acwr"]), 3),
            _acwr_zone,
            " \u26a0 ALERT" if _acwr_alert else "",
        )
    else:
        logger.info("No computed_metrics/ACWR for " + yesterday + " — acwr-compute may not have run yet")

    # OBS-06: Emit per-source data presence metrics to CloudWatch via EMF
    _emit_source_fetch_metrics(
        {
            "whoop": whoop,
            "apple_health": apple,
            "macrofactor": macrofactor,
            "strava": strava,
            "garmin": garmin,
            "habitify": habitify,
            "withings": latest_weight,
            "supplements": supplements_today,
            "todoist": todoist_yesterday,
            "weather": weather_yesterday,
        }
    )

    # Phase-3 day-selection: ONE chosen whoop for every "last night" surface — today's
    # record if it already carries a finalized recovery_score, else yesterday's. The
    # vitals block, the recovery line, and the AI narrative all read this, so the brief
    # can't show recovery 30 in the headline while the prose says 86.
    primary_whoop = whoop_today if safe_float(whoop_today, "recovery_score") is not None else whoop

    return {
        "date": yesterday,
        "whoop": whoop,
        "whoop_today": whoop_today,
        "primary_whoop": primary_whoop,
        "sleep": sleep,
        "apple": apple,
        "macrofactor": macrofactor,
        "strava": strava,
        "habitify": habitify,
        "garmin": garmin,
        "mf_workouts": mf_workouts,
        # ADR-163: the day's raw Hevy workout rows — the inline day grade's movement score reads its
        # walking/treadmill blocks beside Strava's walks (the compute Lambda carries the same key)
        "hevy": fetch_range("hevy", yesterday, yesterday),
        "hrv": {"hrv_7d": avg(hrv_7d_vals), "hrv_30d": avg(hrv_30d_vals), "hrv_yesterday": safe_float(whoop, "hrv")},
        # #2221: the CGM day aggregate rides the apple_health row (where the HAE webhook
        # writes it and /api/biomarkers reads it) — a re-key of a row already in hand,
        # not another DDB read. None unless the day carries glucose readings.
        "cgm": apple if (apple or {}).get("blood_glucose_readings_count") else None,
        "rhr": {"rhr_7d": avg(rhr_7d_vals), "rhr_30d": avg(rhr_30d_vals)},
        "tsb": tsb,
        "journal": journal,
        "journal_entries": journal_entries,
        "social_posts": social_posts,  # #1671: enriched public voice → coach signal
        "apple_7d": apple_7d,
        "whoop_7d": hrv_7d_recs,  # #4630: the same window's Whoop rows, so the 7d steps baseline resolves like the day
        "anomaly": anomaly,
        "latest_weight": latest_weight,
        # #1924: namespaced rather than spread, so adding dated weight facts cannot
        # collide with the many existing consumers of this dict.
        "weight_recency": weight_recency_facts,
        "week_ago_weight": week_ago_weight,
        "avatar_weight": avatar_weight,
        "sleep_debt_7d_hrs": round(sleep_debt_hrs, 1),
        "supplements_today": supplements_today,
        "supplements_7d": supplements_7d,
        "habitify_7d": habitify_7d,
        "weather_yesterday": weather_yesterday,
        "weather_today": weather_today,
        "travel_active": travel_active,
        "bp_data": bp_data,
        "strava_7d": strava_7d,
        "strava_30d": strava_30d,
        "hevy_30d": fetch_range("hevy", strava_30d_cutoff, yesterday),  # #5387: anchors each gym visit's parts
        "todoist": todoist_yesterday,
        "computed_insights": computed_insights,
        "computed_metrics": computed_metrics,  # BS-09: ACWR + training load alert
        "dexa": dexa,
        "measurements": measurements,
        "labs": labs_draws,  # #3792: the full draw LIST — see gather_daily_data above
        # #4358/#4359/#4373: the keys the physical (Hevy 14d, the subject day's Withings row) and
        # explorer (correlations, experiments) blocks read — the builders read keys this dict never set, so both blocks were empty.
        **brief_domain_inputs.gather(table, fetch_range, today, yesterday, USER_PREFIX, withings_recent),
    }


def fetch_anomaly_record(date_str):
    try:
        r = table.get_item(Key={"pk": USER_PREFIX + "anomalies", "sk": "DATE#" + date_str})
        return d2f(r.get("Item") or {})
    except Exception:
        return {}


# ==============================================================================
# COMPONENT SCORERS — canonical implementations live in the bundled
# scoring_engine module; the ~470-line local copies were deleted 2026-06-12 after an
# AST-level check confirmed zero logic divergence. One implementation, one
# place for the next scoring change.
# ==============================================================================
from health import character_privacy, day_grade_public, habit_streaks, hr_regime  # noqa: E402 — #2221; #4999; 2026-11-05 public variants
from health.scoring_engine import (  # noqa: E402,F401
    COMPONENT_SCORERS,
    compute_day_grade,
    grade_colour,
    letter_grade,
    score_glucose,
    score_habits_registry,
    score_hydration,
    score_journal,
    score_movement,
    score_nutrition,
    score_recovery,
    score_sleep,
)

# ==============================================================================
# DAY GRADE
# ==============================================================================


def store_day_grade(date_str, total_score, grade, component_scores, weights, algo_version, public_inputs=None):
    try:
        item = {
            "pk": USER_PREFIX + "day_grade",
            "sk": "DATE#" + date_str,
            "date": date_str,
            "total_score": Decimal(str(total_score)),
            "letter_grade": grade,
            "algorithm_version": algo_version,
            "weights_snapshot": json.loads(json.dumps(weights), parse_float=Decimal) if weights else {},
            "computed_at": datetime.now(timezone.utc).isoformat(),
            "schema_version": 1,
        }
        for comp, score in component_scores.items():
            if score is not None:
                item["component_" + comp] = Decimal(str(score))
        item.update(day_grade_public.stored_fields(public_inputs))  # {} without inputs: public readers then fail closed
        # ADR-058 (#1814): every write carries `phase` — an unstamped row passes the
        # default-deny read filter as CURRENT (pre-genesis rows counted as experiment days).
        from common.compute_metadata import tag_record

        item = tag_record(item, source_id="day_grade")
        table.put_item(Item=item)
        logger.info("Day grade stored: " + date_str + " -> " + str(total_score) + " (" + grade + ")")
    except Exception as e:
        logger.error("CRITICAL: Failed to store day grade: " + str(e))
        raise  # Re-raise — day grade loss cascades to character sheet + insights


def store_habit_scores(date_str, component_details, component_scores, vice_streaks, profile, tier0_streak=None):
    """Persist tier-level habit scores for historical trending.

    #2242: `tier0_streak` is persisted as `t0_perfect_streak` — the field name the
    /api/habit_streaks endpoint, the five streak badges and the N-Day Streak
    milestone ladder all read. This is the FALLBACK writer (it only runs when
    daily-metrics-compute left no `computed_metrics` row); it must agree with the
    primary writer in `compute/daily_metrics_compute_lambda.py` or the streak
    resets on every fallback day.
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

        sg_pcts = {}
        for sg, counts in synergy_groups.items():
            if counts["total"] > 0:
                sg_pcts[sg] = round(counts["done"] / counts["total"], 3)

        item = {
            "pk": USER_PREFIX + "habit_scores",
            "sk": "DATE#" + date_str,
            "date": date_str,
            "scoring_method": "core_set_v1" if hd.get("composite_method") == "core_set" else "tier_weighted_v1",
            "composite_score": (
                Decimal(str(component_scores.get("habits_mvp", 0))) if component_scores.get("habits_mvp") is not None else None
            ),
            "tier0_done": t0.get("done", 0),
            "tier0_total": t0.get("total", 0),
            "tier0_pct": Decimal(str(round(t0["done"] / t0["total"], 3))) if t0.get("total") else None,
            "tier1_done": t1.get("done", 0),
            "tier1_total": t1.get("total", 0),
            "tier1_pct": Decimal(str(round(t1["done"] / t1["total"], 3))) if t1.get("total") else None,
            "vices_held": vices.get("held", 0),
            "vices_total": vices.get("total", 0),
            "missed_tier0": missed_t0 if missed_t0 else None,
            "computed_at": datetime.now(timezone.utc).isoformat(),
        }
        if tier0_streak is not None:
            # Written even when 0 — an honest zero is the reset signal (ADR-104).
            item["t0_perfect_streak"] = Decimal(str(int(tier0_streak)))
        if vice_streaks:
            item["vice_streaks"] = json.loads(json.dumps(vice_streaks), parse_float=Decimal)
        if sg_pcts:
            item["synergy_groups"] = json.loads(json.dumps(sg_pcts), parse_float=Decimal)
        # #5124: the core-12 calculation set's day — the same fields the primary writer stores (empty unarmed)
        from health import core_habits

        item.update(json.loads(json.dumps(core_habits.habit_scores_fields(hd.get("core"))), parse_float=Decimal))
        item = {k: v for k, v in item.items() if v is not None}
        # ADR-058 (#1814): phase-stamp — see store_day_grade above.
        from common.compute_metadata import tag_record

        item = tag_record(item, source_id="habit_scores")
        table.put_item(Item=item)
        logger.info("Habit scores stored: " + date_str + " T0=" + str(t0.get("done", 0)) + "/" + str(t0.get("total", 0)))
    except Exception as e:
        logger.error("CRITICAL: Failed to store habit scores: " + str(e))
        raise  # Re-raise — habit score loss corrupts character sheet progression


# ==============================================================================
# HABIT STREAKS
# ==============================================================================


def compute_habit_streaks(profile, yesterday_str):
    """Thin delegate — the scan lives in `health.habit_streaks` (#2221). Kept as a
    module-level name because every caller reaches it here, and because `fetch_date`
    (which closes over this module's `table`) is what the pure helper needs."""
    return habit_streaks.compute_habit_streaks(profile, yesterday_str, fetch_date)


# ==============================================================================


# ==============================================================================
# HANDLER
# ==============================================================================


def _regrade_handler(dates, profile):
    """Recompute and store day grades for a list of dates (no email)."""
    results = []
    for date_str in dates:
        try:
            data = gather_daily_data(profile, date_str)
            score, grade, comp_scores, comp_details = compute_day_grade(data, profile)
            store_day_grade(
                date_str,
                score,
                grade,
                comp_scores,
                profile.get("day_grade_weights", {}),
                profile.get("day_grade_algorithm_version", "1.1"),
                public_inputs=(data, profile),
            )
            hyd = comp_scores.get("hydration", "—")
            logger.info(f"[REGRADE] {date_str}: {score} ({grade}) hydration={hyd}")
            results.append({"date": date_str, "score": score, "grade": grade, "hydration": hyd, "components": comp_scores})
        except Exception as e:
            logger.info(f"[REGRADE] {date_str} FAILED: {e}")
            results.append({"date": date_str, "error": str(e)})
    return {"statusCode": 200, "regraded": len(results), "results": results}


def _init_output_writers():
    """Late-bind output_writers dependencies.

    fetch_range / fetch_date / _normalize_whoop_sleep are defined at module level
    above, but output_writers.init() must be called after they exist.
    Called once at the top of lambda_handler.
    """
    output_writers.init(
        s3_client=s3,
        table_client=table,
        bucket=S3_BUCKET,
        user_id=USER_ID,
        user_prefix=USER_PREFIX,
        fetch_range_fn=fetch_range,
        fetch_date_fn=fetch_date,
        normalize_whoop_fn=_normalize_whoop_sleep,
    )


def get_food_delivery_brief_signal():
    """Returns a one-line signal for the daily brief nutrition section.

    Reads the food_delivery STREAK#current record via the shared #2235 read path
    (get_food_delivery_streak_state) and returns a contextual message about the
    current delivery-free streak or recent order — None (no line at all) once the
    source is stale, rather than a frozen count from the last import. Non-fatal —
    returns None on any error.

    Gated by nutrition_delivery_public() (P2.3, #2209/#2210, this door #2233) —
    checked BEFORE the query, matching the sibling readers in
    web/site_api_meals.py and web/site_api_nutrition.py. With the flag off
    (default), the food_delivery partition is never queried and no
    delivery-derived narrative reaches the daily brief, group_narratives, or
    the public public_stats.json artifact it feeds. The gate lives INSIDE this
    function (not at its one current call site) so every future caller is
    protected without anyone needing to remember to re-check the flag.
    """
    from web.site_api_common import nutrition_delivery_public

    if not nutrition_delivery_public():
        return None
    try:
        streak = get_food_delivery_streak_state(table, USER_ID, now=datetime.now(timezone.utc))
        if not streak:
            return None
        streak_days = int(streak.get("streak_days", 0))
        last_order = streak.get("last_order_date", "")
        today_str = pacific_today()
        if last_order == today_str:
            return "Food delivery ordered today — nutrition score modifier applied (0.85x)."
        if streak_days >= 30:
            return f"Delivery-free streak: {streak_days} days — nutrition bonus active (1.10x)."
        if streak_days >= 14:
            return f"Delivery-free streak: {streak_days} days — nutrition bonus active (1.05x)."
        if streak_days >= 7:
            return f"Delivery-free streak: {streak_days} days — nutrition bonus active (1.02x)."
        if streak_days > 0:
            return f"Delivery-free streak: {streak_days} days."
        return None
    except Exception:
        return None


def record_email_send(table, lambda_name, period_key, outcome=None):
    """Record a completed send: the status page's row, plus the replay guard's.

    Same row the status page has always read (DIL-025 added `period_key`, which
    names the BRIEF DATE this letter covered rather than merely the UTC day the
    send happened — see common/send_ledger.py for why the distinction matters
    across a UTC midnight). Delegates so the writer and `already_sent`'s reader
    cannot drift apart.

    Still non-fatal: the mail is already on the wire by the time this runs, and
    raising here would trigger the very retry the ledger exists to make safe.
    """
    # The clock is read HERE, from this module's `datetime`, and handed down —
    # so the row's send-date still comes from the same clock every other date in
    # this handler comes from (and stays freezable by the test suite's module-wide
    # time freeze, rather than silently escaping it into a helper).
    send_ledger.record_sent(table, lambda_name, period_key, now=int(datetime.now(timezone.utc).timestamp()), logger=logger, outcome=outcome)


def _daily_brief_ai_allowed() -> bool:
    """Explicit Band-3 budget-ladder gate for the brief's AI pipeline (ADR-125,
    R22-COST-04 / #810). Before this, the only thing standing between the
    brief and Tier-3 spend was bedrock_client.invoke() raising BudgetExceeded
    deep inside ai_calls — an exception that ~20 generic `except Exception`
    blocks around each AI call site were swallowing as a coincidental catch,
    not an intentional feature-level check. This mirrors the call-site pattern
    used by coach_narrative_orchestrator / state_of_matthew_lambda: check
    budget_guard.allow(...) explicitly at the branch point, and skip AI
    cleanly into the existing data-only path with a clear log line.

    Fail-open: an unavailable budget_guard module or an SSM blip must never
    take the brief's AI down — same convention as every other gated feature
    (budget_guard.current_tier() itself fails open to tier 0).
    """
    try:
        from ai import budget_guard

        if not budget_guard.allow("daily_brief_ai"):
            logger.info("[budget] daily_brief_ai paused by budget tier — falling back to the data-only brief")
            return False
        return True
    except Exception as e:
        logger.warning(f"[budget] daily_brief_ai gate check failed (fail-open, AI proceeds): {e}")
        return True


def _run_ai_coach_pipeline(
    data,
    profile,
    day_grade_score,
    grade,
    component_scores,
    component_details,
    readiness_score,
    readiness_colour,
    character_sheet,
    brief_mode,
    persist=True,
):
    """Runs the full AI coach pipeline (8 v2 coaches + ensemble digest kick-off +
    Board of Directors + Training/Nutrition + Journal + TL;DR/Guidance) and
    returns a dict of the generated fields. Gated on `_daily_brief_ai_allowed()`
    (budget tier 3 / ADR-125 Band 3, "daily_brief_ai") — when false, returns
    all-empty defaults so the caller's existing data-only rendering path is
    exercised unchanged."""
    result = {
        "bod_insight": "",
        "training_nutrition": {},
        "journal_coach_text": "",
        "journal_coach_is_stub": False,
        # #2944: True when there was no journal input to coach on — a declared
        # absence (ADR-104), not an AI failure. Distinct from an empty
        # journal_coach_text with entries present, which IS a failure.
        "journal_coach_absent": False,
        # #2944: True when the whole AI pipeline was skipped by the tier gate —
        # a designed pause, so the validator must not fabricate fallbacks.
        "ai_paused": False,
        "tldr_guidance": {},
        "sleep_coach_v2_text": "",
        "nutrition_coach_v2_text": "",
        "training_coach_v2_text": "",
        "mind_coach_v2_text": "",
        "physical_coach_v2_text": "",
        "glucose_coach_v2_text": "",
        "labs_coach_v2_text": "",
        "explorer_coach_v2_text": "",
    }
    if not _daily_brief_ai_allowed():
        result["ai_paused"] = True
        return result

    # Coach Intelligence Pipeline — Full 8-coach system (Phase 5)
    # Reset computation cache at start of each daily brief cycle
    ai_calls._comp_results_cache = None

    # #966: domains whose v2 draft was deliberately HELD by a blocking gate
    # (quality gate N-06, presence-ack #914). A hold is terminal for that
    # domain this cycle — the legacy fallback narrative is skipped for it, so
    # "hold, don't publish" actually holds. Error-caused None (infra failure)
    # keeps the legacy fallback: no gate made a judgment there.
    # #4589: the long per-coach narratives are written twice a week (coach/narrative_cadence.py).
    # Off a narrative day the roster is empty — no orchestrator/Sonnet/gate call — and nothing
    # is held (no gate judged anything), so the short legacy training/nutrition note still runs.
    from coach import narrative_cadence as _cadence

    # v2 roster: training seat retired — its _v2_text stays "" so renderers never show it.
    _roster, _held_domains = _cadence.plan(
        pacific_today(),
        [
            ("sleep", ai_calls.call_sleep_coach_v2, "Sleep"),
            ("nutrition", ai_calls.call_nutrition_coach_v2, "Nutrition"),
            ("mind", ai_calls.call_mind_coach_v2, "Mind"),
            ("physical", ai_calls.call_physical_coach_v2, "Physical"),
            ("glucose", ai_calls.call_glucose_coach_v2, "Glucose"),
            ("labs", ai_calls.call_labs_coach_v2, "Labs"),
            ("explorer", ai_calls.call_explorer_coach_v2, "Explorer"),
        ],
    )
    if not _roster:
        logger.info(_cadence.skip_line(pacific_today()))
    for _cid, _call_fn, _label in _roster:
        try:
            _raw = _call_fn(data, profile)
            if isinstance(_raw, ai_calls.CoachHold):
                # #966: deliberate gate hold — terminal. Render nothing for this
                # domain AND suppress its legacy fallback below.
                _held_domains.add(_cid)
                logger.info(f"{_label} Coach V2 HELD by {_raw.reason} gate — terminal for this domain, legacy fallback skipped (#966)")
                _raw = None
            _result = _raw or ""
            result[f"{_cid}_coach_v2_text"] = _result  # every roster id has its pre-declared key above
            if _result:
                logger.info(f"{_label} Coach V2: {_result[:80]}")
            elif _cid not in _held_domains:
                logger.info(f"{_label} Coach V2 returned None — will use legacy")
        except Exception as e:
            logger.warning(f"{_label} Coach V2 failed (non-blocking): {e}")

    # #4188: the head coach's DAILY lead read for the coaching door — one budget-first Haiku
    # call over facts computed from this same `data`, every figure cited, fail-closed.
    from coach import lead_daily_read

    logger.info(f"[lead_daily] {lead_daily_read.run(data, profile, table=table, persist=persist)}")

    # Invoke ensemble digest (async) after all v2 coaches complete.
    # #2255: fanning this out is a write — coach-ensemble-digest persists its own
    # record and spends Bedrock budget — so a dry run must not trigger it.
    # #4589: nor an off-cadence day — it summarises the narratives, and none were written.
    _cadence.fan_out_ensemble(boto3.client, persist, pacific_today(), bool(_roster), logger)

    # Build the shared system block ONCE; pass to all 4 AI calls so they
    # share one preamble object (smaller request build, single construction).
    # NB (D-01, 2026-06-05): the original Phase-3.8 intent was Anthropic
    # prompt-cache reuse across the 4 calls (first pays full, next 3 pay 10%).
    # That never materialized — CloudWatch showed 0 cache-reads / ~10K writes
    # per 14d. Root cause: Bedrock cross-region inference profiles route each
    # call to a region-local cache, so a once/day, 4-call brief never hits;
    # we were only paying the 25% cache-write premium. cache_system is now
    # False on all 4 daily-brief calls in ai_calls.py. (coach-narrative-
    # orchestrator is high-frequency and keeps a region warm, so it still caches.)
    try:
        shared_system = ai_calls.daily_brief_shared_system(data, profile, day_grade=day_grade_score, grade=grade)
    except Exception as e:
        shared_system = None
        logger.warning("shared_system build failed (proceeding without): " + str(e))

    try:
        result["bod_insight"] = ai_calls.call_board_of_directors(
            data,
            profile,
            day_grade_score,
            grade,
            component_scores,
            character_sheet=character_sheet,
            brief_mode=brief_mode,
            shared_system=shared_system,
        )
        logger.info("BoD: " + result["bod_insight"][:80])
    except Exception as e:
        logger.warning("BoD failed: " + str(e))

    # #966: the legacy training/nutrition call is the automatic fallback for the
    # v2 training/nutrition coaches — but a domain whose v2 draft was HELD by a
    # blocking gate must stay held (skip the ungated legacy narrative for it).
    _tn_held = _held_domains & {"training", "nutrition"}
    if _tn_held == {"training", "nutrition"}:
        logger.info("Training/Nutrition legacy call skipped — both domains HELD by a blocking gate (#966)")
    else:
        try:
            _tn = ai_calls.call_training_nutrition_coach(data, profile, shared_system=shared_system)
            if isinstance(_tn, dict) and _tn_held:
                for _held_key in sorted(_tn_held):
                    if _tn.pop(_held_key, None) is not None:
                        logger.info(f"Legacy {_held_key} narrative dropped — {_held_key} coach v2 draft HELD by a blocking gate (#966)")
            result["training_nutrition"] = _tn
            logger.info("Training/Nutrition coach returned")
        except Exception as e:
            logger.warning("Training/Nutrition coach failed: " + str(e))

    if data.get("journal_entries"):
        try:
            journal_coach_text = ai_calls.call_journal_coach(data, profile, shared_system=shared_system)
            # V2 P3.5 (2026-05-17): substitute a stub if LLM returned empty
            # (validator blocks empty + falls through). Stub keeps the section
            # rendered with a graceful no-op rather than a missing block.
            if not journal_coach_text or len(journal_coach_text.strip()) < 10:
                n_entries = len(data.get("journal_entries", []))
                logger.info(f"Journal coach: empty after {n_entries} entries — using stub")
                journal_coach_text = (
                    "Quieter journal day — no clear pattern surfaced. " "|| One small thing: jot down what you're saving energy for."
                )
                # #2221/ADR-104: the stub keeps the email section rendered, but it is an
                # AI-FAILURE placeholder, not coaching. It used to be persisted into the
                # Insight Ledger and read back by later briefs as prior advice Matthew
                # never received. Marked so the ledger write can exclude it.
                result["journal_coach_is_stub"] = True
            else:
                logger.info("Journal coach: " + journal_coach_text[:80])
            result["journal_coach_text"] = journal_coach_text
        except Exception as e:
            logger.warning("Journal coach failed: " + str(e))
    else:
        # #2944 / ADR-104: no journal entries for the brief's day — nothing to
        # coach on. Declared absent, NOT routed through the validator's
        # empty-output BLOCK path (which logged an ERROR and shipped a generic
        # fallback line as if coaching had happened — dark 08-20→08-22).
        result["journal_coach_absent"] = True
        logger.info("Journal coach: no journal entries — declared absent (ADR-104), generation skipped")

    try:
        result["tldr_guidance"] = ai_calls.call_tldr_and_guidance(
            data,
            profile,
            day_grade_score,
            grade,
            component_scores,
            component_details,
            readiness_score,
            readiness_colour,
            "",  # ADR-062: api_key positional is ignored (Bedrock IAM); ai_calls has no default here
            shared_system=shared_system,
        )
        logger.info("TL;DR+Guidance: " + str(result["tldr_guidance"].get("tldr", ""))[:80])
    except Exception as e:
        logger.warning("TL;DR+Guidance failed: " + str(e))

    return result


@brief_trial.run_marked  # #6394: an escaping exception logs the run's `failed` marker, then propagates unchanged
def lambda_handler(event, context):
    if event.get("healthcheck"):
        return {"statusCode": 200, "body": "ok"}

    # DRY_RUN gate (added 2026-05-26; SCOPE CORRECTED 2026-08-08, #2255).
    # Event payload `{"dry_run": true}` OR env DRY_RUN=1 (overridable for a
    # one-off real send with `{"force_send": true}`). It generates the brief
    # end-to-end and then suppresses every side effect:
    #   * both ses.send_email calls (sick-day banner, main brief) — the
    #     original 2026-05-26 purpose, killing the "5 duplicate Morning Briefs"
    #     bug class where manual test invocations shipped to recipients;
    #   * every WRITE on the path (#2255). Until this fix the writes were gated
    #     on `demo_mode` alone, so a dry run pushed the LIVE
    #     generated/public_stats.json + pulse.json that averagejoematt.com
    #     serves, plus write_dashboard/clinical/buddy_json, store_day_grade,
    #     store_habit_scores, the guidance_given update_item, the insight
    #     ledger batch, and the async coach-ensemble-digest invoke;
    #   * record_email_send (#2255) — it used to stamp `status: "success"` +
    #     `sent_at` into the email_log partition the status page and the
    #     missing-send alarm read, for mail that was never sent. That false
    #     success is the worse half: an overwritten artifact is corrected by
    #     the next real run, a silenced alarm is not.
    # It deliberately does NOT suppress reads, rendering, AI generation (that's
    # usually what you invoked a dry run to look at — cap the spend with the
    # budget tier, not with this flag), the ComputePipelineStaleness datapoint,
    # or — #2860, see daily_brief_lock.py — the in-flight lock's own lease write
    # (a dry run must still guard against a concurrent duplicate dry run).
    # The single predicate below is `dry_run.persistence_enabled(event, demo_mode)`
    # — one place, so a new CONTENT write site cannot pick up only the demo_mode half.
    _dry_run = dry_run.stash(event)
    if _dry_run:
        logger.info("[daily-brief] DRY_RUN mode — generating the brief but writing nothing (no SES, no S3, no DynamoDB)")

    _init_output_writers()  # late-bind; safe to call multiple times (idempotent)
    regen_deadline.arm(context)  # #4343: past the reserved tail a failing coach is HELD, not regenerated

    # Regrade mode: recompute day grades without sending email
    regrade_dates = event.get("regrade_dates")
    if regrade_dates:
        logger.info(f"Regrade mode: {len(regrade_dates)} dates")
        profile = fetch_profile()
        if not profile:
            raise RuntimeError("daily-brief regrade: no profile found")
        return _regrade_handler(regrade_dates, profile)

    demo_mode = event.get("demo_mode", False)
    # #2255: THE gate for every write below — demo_mode OR dry_run suppresses it.
    _persist = dry_run.persistence_enabled(event, demo_mode)
    logger.info("Daily Brief v2.82.0 starting..." + (" [DEMO MODE]" if demo_mode else ""))

    today = pacific_now().date()
    yesterday = (today - timedelta(days=1)).isoformat()

    # #2860 in-flight guard (daily_brief_lock.py) — claims a lease BEFORE
    # fetch_profile/any AI call, so a duplicate sync-invoke retry costs nothing.
    if not acquire_daily_brief_lock(yesterday, _dry_run, _g={"table": table, "logger": logger}):
        logger.warning("[#2860] daily-brief %s dry_run=%s already in flight — skipping", yesterday, _dry_run)
        return {"statusCode": 200, "body": f"Daily brief for {yesterday} (dry_run={_dry_run}) already in flight — skipped"}

    # DIL-025 replay guard — the DURABLE half of the pair above. #2860's lease is
    # 1200s, deliberately short so a genuine crash gets a real retry; the DLQ
    # consumer re-invokes with the ORIGINAL payload on a rate(6 hours) schedule,
    # by which time no lease survives. Only a completed-send record can answer
    # "this brief already went out". Skipped for dry runs (they send nothing to
    # replay) and for an operator's explicit {"force_send": true}.
    if not _dry_run and not send_ledger.force_resend_requested(event):
        if send_ledger.already_sent(table, "daily_brief", yesterday, logger=logger):
            logger.warning("[DIL-025] daily-brief %s was already sent — refusing to send it twice (pass force_send to override)", yesterday)
            return {"statusCode": 200, "body": f"Daily brief for {yesterday} already sent — skipped (replay guard)"}

    profile = fetch_profile()
    if not profile:
        # RAISE so the daily-brief Errors alarm fires — a returned 500 reads as a
        # successful invocation and the brief would silently never send. (Elite review 2026-06-15)
        raise RuntimeError("daily-brief: no profile found")

    # OBS-1: Set correlation_id so all structured logs tie to this execution date
    try:
        logger.set_date(yesterday)
    except Exception as e:
        logger.warning(f"logger.set_date failed (correlation_id missing for this execution): {e}")

    data = gather_daily_data(profile, yesterday)
    logger.info(
        "Date: %s | sources: %s",
        yesterday,
        ", ".join(k for k in ["whoop", "sleep", "macrofactor", "habitify", "apple", "strava", "mf_workouts"] if data.get(k)),
    )

    # ── Sick day check ─────────────────────────────────────────────────────
    # If today's subject date was a sick/rest day, send a brief recovery
    # summary instead of the full brief. Skip scoring, habits, and coaching.
    try:
        from health.sick_day_checker import check_sick_day as _check_sick_brief

        _sick_brief_rec = _check_sick_brief(table, USER_ID, yesterday)
    except ImportError:
        _sick_brief_rec = None

    if _sick_brief_rec:
        _sick_brief_reason = _sick_brief_rec.get("reason") or "sick day"
        logger.info(f"Sick day flagged for {yesterday} ({_sick_brief_reason}) — sending recovery brief")

        _sb_whoop = fetch_date("whoop", yesterday)
        _sb_sleep_hrs = safe_float(_sb_whoop, "sleep_duration_hours")
        _sb_recovery = safe_float(_sb_whoop, "recovery_score")
        _sb_hrv = safe_float(_sb_whoop, "hrv")

        _sb_sleep_line = f"{_sb_sleep_hrs:.1f} hrs" if _sb_sleep_hrs else "—"
        _sb_recovery_line = f"{int(_sb_recovery)}%" if _sb_recovery else "—"
        _sb_hrv_line = f"{int(_sb_hrv)} ms" if _sb_hrv else "—"

        try:
            _today_short = today.strftime("%a %b %-d")
        except Exception:
            _today_short = today.isoformat()

        _sb_reason_display = _sick_brief_reason.title()
        _sb_html = f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>@media (prefers-color-scheme: dark){{body{{background:#1a1a1f !important;color:#e5e5e5 !important}}div[style*="background:#fff"]{{background:#22222a !important;color:#e5e5e5 !important}}h1,h2,h3,h4{{color:#f5f5f5 !important}}td{{color:#d5d5d5 !important}}}}</style></head>
<body style="margin:0;padding:0;background:#f4f4f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
  <div style="max-width:560px;margin:24px auto;background:#fff;border-radius:14px;overflow:hidden;box-shadow:0 2px 12px rgba(0,0,0,0.08);">
    <div style="background:#1a1a2e;padding:20px 24px 16px;">
      <p style="color:#8892b0;font-size:11px;margin:0 0 2px;text-transform:uppercase;letter-spacing:1px;">Daily Brief — Recovery Day</p>
      <h1 style="color:#fff;font-size:17px;font-weight:700;margin:0;">{_today_short}</h1>
    </div>
    <div style="background:#7c3aed;padding:14px 24px;">
      <p style="color:#fff;font-size:14px;font-weight:700;margin:0;">🤒 Rest &amp; Recovery — {_sb_reason_display}</p>
      <p style="color:#e9d5ff;font-size:12px;margin:4px 0 0;">No grades, no scores, no coaching today. Just recover.</p>
    </div>
    <div style="padding:20px 24px 8px;">
      <p style="font-size:11px;font-weight:700;color:#374151;text-transform:uppercase;letter-spacing:0.5px;margin:0 0 12px;">What Your Body Is Doing</p>
      <table style="width:100%;border-collapse:collapse;">
        <tr>
          <td style="padding:8px 0;font-size:13px;color:#6b7280;">Sleep last night</td>
          <td style="padding:8px 0;font-size:14px;font-weight:600;color:#1a1a2e;text-align:right;">{_sb_sleep_line}</td>
        </tr>
        <tr style="border-top:1px solid #f3f4f6;">
          <td style="padding:8px 0;font-size:13px;color:#6b7280;">Recovery score</td>
          <td style="padding:8px 0;font-size:14px;font-weight:600;color:#1a1a2e;text-align:right;">{_sb_recovery_line}</td>
        </tr>
        <tr style="border-top:1px solid #f3f4f6;">
          <td style="padding:8px 0;font-size:13px;color:#6b7280;">HRV</td>
          <td style="padding:8px 0;font-size:14px;font-weight:600;color:#1a1a2e;text-align:right;">{_sb_hrv_line}</td>
        </tr>
      </table>
    </div>
    <div style="padding:4px 24px 20px;">
      <div style="background:#f8f8fc;border-radius:8px;padding:14px 16px;border-left:3px solid #7c3aed;">
        <p style="font-size:14px;color:#1a1a2e;line-height:1.65;margin:0;">
          <strong>Today's only job:</strong> rest, hydrate, and let your immune system do its work.
          Habits, calories, and streaks are frozen — no progress lost for being sick.
          Your character sheet is paused. See you when you're back. 💜
        </p>
      </div>
    </div>
    <div style="background:#f8f8fc;padding:12px 24px;border-top:1px solid #e8e8f0;">
      <p style="color:#9ca3af;font-size:10px;margin:0;text-align:center;">Life Platform — Recovery Day Brief | {_sick_brief_reason}</p>
      <p style="color:#b0b0b0;font-size:8px;margin:4px 0 0;text-align:center;">&#9874;&#65039; Personal health tracking only &mdash; not medical advice.</p>
    </div>
  </div>
</body>
</html>"""

        _sb_subject = f"Recovery Day | {_today_short} | 🤒 Rest up — no scores today"
        # #6394: under the exception-note variant a sick day is a recorded event like any other, so the note (which
        # acknowledges it and compares nothing) replaces this recovery email. None for every other switch value.
        _sb_trial = brief_trial.sick_day_trial(globals(), yesterday, _today_short, demo_mode)
        if _sb_trial is not None and _sb_trial.document:
            _sb_subject, _sb_html = _sb_trial.subject or _sb_subject, _sb_trial.document
        if brief_trial.suppress(_sb_trial, _dry_run, lambda: None, logger):
            pass
        elif event.get("_dry_run_resolved"):
            logger.info(f"[DRY_RUN] would have sent: {_sb_subject} ({len(_sb_html)} bytes)")
        else:
            ses.send_email(
                FromEmailAddress=SENDER,
                Destination={"ToAddresses": [RECIPIENT]},
                Content={
                    "Simple": {
                        "Subject": {"Data": _sb_subject, "Charset": "UTF-8"},
                        "Body": {"Html": {"Data": _sb_html, "Charset": "UTF-8"}, **brief_trial.text_part(_sb_trial)},
                    }
                },
                ConfigurationSetName="life-platform-emails",  # V2 P1.6: open/bounce tracking
                EmailTags=[{"Name": "message_type", "Value": "daily_brief_sick"}],
            )
            logger.info(f"Recovery brief sent: {_sb_subject}")
            brief_trial.log_sent(_sb_trial, yesterday, logger)  # #6394: the run marker
        brief_trial.record_sick_day(globals(), _sb_trial, yesterday, len(_sb_html), _persist)  # #6394: the note's row; retention

        if _persist:  # #2255: a dry run of the sick-day path writes nothing either
            try:
                output_writers.write_buddy_json(
                    {"date": yesterday, "whoop": _sb_whoop, "sick_day": True, "sick_day_reason": _sick_brief_reason},
                    profile,
                    yesterday,
                    character_sheet=None,
                )
            except Exception as _sbe:
                logger.warning(f"write_buddy_json (sick) failed: {_sbe}")

        # #2221: this branch returned BEFORE record_email_send, so a real SES send left
        # no email_log row — which monitoring reads as "the brief did not send". Every
        # sick day raised a false missed-brief alarm. #2255 rule still applies: a dry
        # run wrote nothing, so it logs nothing.
        if not _dry_run:
            record_email_send(table, "daily_brief", yesterday)

        brief_trial.raise_if_fallback(_sb_trial, _dry_run)  # #6394: a failure notice on a sick day is a Lambda error too
        # #2255: report honestly — a dry run generated it, it did not send it.
        return {"statusCode": 200, "body": f"Recovery brief {'generated (DRY_RUN, not sent)' if _dry_run else 'sent'} for {yesterday}"}

    # Deduplicate multi-device Strava activities (idempotent after the read seam). #5387: the day's
    # session count and minutes are `training.session_count`'s, so the day totals are not restated here.
    strava = data.get("strava")
    if strava and strava.get("activities"):
        strava["activities"] = dedup_activities(strava["activities"])

    # Try to read pre-computed metrics from daily-metrics-compute Lambda (9:40 AM PT).
    # If the record exists, we skip all inline scoring and stores — they already happened.
    # Fallback to inline computation if record is missing (Lambda not yet deployed, backfill, etc.).
    # Risk-7: emit CloudWatch metric when compute pipeline is stale/missing so alarm can fire.
    _cloudwatch = boto3.client("cloudwatch", region_name=_REGION)
    _computed = None
    _compute_stale = False  # REL-1: flag stale/missing compute for email banner
    _compute_age_msg = ""
    try:
        _computed = fetch_date("computed_metrics", yesterday)
        if _computed:
            # REL-1: Check computed_at timestamp — warn if >4 hours old
            _computed_at_str = _computed.get("computed_at", "")
            if _computed_at_str:
                try:
                    _computed_at = datetime.fromisoformat(_computed_at_str.replace("Z", "+00:00"))
                    _age_hours = (datetime.now(timezone.utc) - _computed_at).total_seconds() / 3600
                    if _age_hours > 4:
                        _compute_stale = True
                        _compute_age_msg = f"{_age_hours:.1f}h ago"
                        logger.warning(f"REL-1: computed_metrics is stale ({_compute_age_msg}) — metrics may be estimated")
                    else:
                        logger.info(f"Using pre-computed metrics for {yesterday} (age: {_age_hours:.1f}h)")
                except Exception as _ts_e:
                    # #2221: an unparseable stamp is an UNKNOWN age, not a fresh row.
                    _compute_stale = True
                    _compute_age_msg = "age unknown (unparseable computed_at)"
                    logger.warning("REL-1: could not parse computed_at: " + str(_ts_e))
            else:
                # #2221: NO computed_at was declared fresh on the basis of nothing — the
                # shape a partial write leaves. Unknown age is stale.
                _compute_stale = True
                _compute_age_msg = "age unknown (no computed_at)"
                logger.warning("REL-1: computed_metrics for " + yesterday + " carries no computed_at — treating as stale")
        else:
            _compute_stale = True
            _compute_age_msg = "not available"
            logger.warning("No pre-computed metrics for " + yesterday + " — computing inline (fallback)")
    except Exception as _e:
        _compute_stale = True
        _compute_age_msg = "fetch error"
        logger.warning("Could not fetch computed_metrics: " + str(_e))

    # Risk-7: emit CloudWatch metric for compute pipeline staleness monitoring.
    # Alarm: LifePlatformComputeStaleness >= 1 for 1 datapoint within 1 day → alert.
    # #1962: a reset cutover predictably makes this look stale for the first day
    # or two post-genesis even though the compute chain is healthy — while a
    # declared genesis suppression window is active, report 0.0 to the ALARM
    # (the reader-facing "data may be estimated" banner above is untouched).
    # #3430: and a run that CANNOT answer the pipeline question emits nothing at all —
    # see `_compute_staleness_observation_authoritative`. Silence is the honest report
    # here (the alarm is treat-missing-data=notBreaching and the scheduled 17:00 UTC
    # brief still emits every day), where a 1.0 was a 24h digest red about the clock.
    _staleness_metric_value, _staleness_suppressed = _compute_staleness_metric_value(_compute_stale, today.isoformat())
    if _staleness_suppressed:
        logger.warning(
            "REL-1/#1962: compute staleness suppressed for the ops alarm — "
            "within a declared post-reset genesis window (" + _compute_age_msg + ")"
        )
    _staleness_authoritative = _compute_staleness_observation_authoritative(yesterday, event=event)
    if not _staleness_authoritative:
        logger.info(
            "#3430: not emitting ComputePipelineStaleness — this run cannot speak for the "
            "pipeline (dry run, or earlier than daily-metrics-compute's own "
            f"{COMPUTE_DEADLINE_PT_HOUR:02d}:{COMPUTE_DEADLINE_PT_MINUTE:02d} PT schedule for {yesterday}); "
            "compute_stale=" + str(_compute_stale) + " (" + _compute_age_msg + ")"
        )
    if _staleness_authoritative:
        try:
            _cloudwatch.put_metric_data(
                Namespace="LifePlatform",
                MetricData=[
                    {
                        "MetricName": "ComputePipelineStaleness",
                        "Value": _staleness_metric_value,
                        "Unit": "Count",
                        "Dimensions": [{"Name": "Source", "Value": "computed_metrics"}],
                    }
                ],
            )
        except Exception as _cw_e:
            logger.warning("Risk-7: failed to emit compute staleness metric: " + str(_cw_e))

    if _computed:
        # Read pre-computed values — daily-metrics-compute already stored day_grade + habit_scores
        # #2221 (P1): unwrapped, a single non-numeric cell (an "—", a stringified None
        # — shapes a partial compute write leaves) raised ValueError out of
        # lambda_handler and lost the whole brief. It costs the day grade, not the email.
        _cm_score = _computed.get("day_grade_score")
        day_grade_score = coerce_int(_cm_score)
        grade = _computed.get("day_grade_letter", "—")
        component_scores = {k: coerce_int(v) for k, v in _computed.get("component_scores", {}).items()}
        component_details = _computed.get("component_details", {})
        # Overwrite data dict with pre-computed derived values for HTML rendering
        if _computed.get("tsb") is not None:
            data["tsb"] = float(_computed["tsb"])
            # #490/M-3: carry the load provenance beside the number so every
            # prompt/render that names TSB can qualify it.
            data["tsb_load_basis"] = _computed.get("tsb_load_basis")
            data["tsb_basis_note"] = training_load.basis_note(data["tsb_load_basis"])
        if _computed.get("hrv_7d") is not None:
            data["hrv"]["hrv_7d"] = float(_computed["hrv_7d"])
        if _computed.get("hrv_30d") is not None:
            data["hrv"]["hrv_30d"] = float(_computed["hrv_30d"])
        if _computed.get("sleep_debt_7d_hrs") is not None:
            data["sleep_debt_7d_hrs"] = float(_computed["sleep_debt_7d_hrs"])
        if _computed.get("latest_weight"):
            data["latest_weight"] = float(_computed["latest_weight"])
        if _computed.get("week_ago_weight"):
            data["week_ago_weight"] = float(_computed["week_ago_weight"])
        if _computed.get("avatar_weight"):
            data["avatar_weight"] = float(_computed["avatar_weight"])
        # CTL/ATL + weight trajectory — read the authoritative computed values so
        # public_stats stops reverse-engineering CTL/ATL and recomputing a 7-day rate.
        if _computed.get("ctl") is not None:
            data["ctl"] = float(_computed["ctl"])
        if _computed.get("atl") is not None:
            data["atl"] = float(_computed["atl"])
        if _computed.get("weekly_rate_lbs") is not None:
            data["weekly_rate_lbs"] = float(_computed["weekly_rate_lbs"])
        data["rate_provisional"] = bool(_computed.get("rate_provisional"))
        data["projected_goal_date"] = _computed.get("projected_goal_date")  # None when provisional
        # #535: uncertainty travels with the number — rate CI + goal-date range.
        if _computed.get("weekly_rate_ci_low") is not None:
            data["weekly_rate_ci_low"] = float(_computed["weekly_rate_ci_low"])
            data["weekly_rate_ci_high"] = float(_computed["weekly_rate_ci_high"])
        data["projected_goal_date_earliest"] = _computed.get("projected_goal_date_earliest")
        data["projected_goal_date_latest"] = _computed.get("projected_goal_date_latest")
        logger.info("Day Grade (pre-computed): " + str(day_grade_score) + " (" + grade + ")")
    else:
        # Fallback: compute inline and store (pre-computed Lambda not yet run)
        try:
            day_grade_score, grade, component_scores, component_details = compute_day_grade(data, profile)
            logger.info("Day Grade (inline): " + str(day_grade_score) + " (" + grade + ")")
        except Exception as e:
            logger.warning("compute_day_grade failed, using defaults: " + str(e))
            day_grade_score, grade, component_scores, component_details = None, "—", {}, {}

        if day_grade_score is not None and _persist:
            try:
                store_day_grade(
                    yesterday,
                    day_grade_score,
                    grade,
                    component_scores,
                    profile.get("day_grade_weights", {}),
                    profile.get("day_grade_algorithm_version", "1.1"),
                    public_inputs=(data, profile),
                )
            except Exception as e:
                logger.warning("store_day_grade failed: " + str(e))

    # Fetch pre-computed adaptive mode (computed by adaptive-mode-compute Lambda at 9:36 AM)
    brief_mode = "standard"
    engagement_score = None
    # #3049: bound BEFORE the try — a fetch_date exception previously left this
    # name undefined, which was invisible only because nothing downstream read it.
    adaptive_rec = None
    try:
        adaptive_rec = fetch_date("adaptive_mode", yesterday)
        if adaptive_rec:
            brief_mode = adaptive_rec.get("brief_mode", "standard")
            engagement_score = adaptive_rec.get("engagement_score")
            logger.info("Adaptive mode: " + brief_mode + " (score=" + str(engagement_score) + ")")
        else:
            logger.info("No adaptive mode record for " + yesterday + " — using standard")
    except Exception as _am_e:
        logger.warning("adaptive mode fetch failed: " + str(_am_e))

    # Fetch pre-computed character sheet (computed by character-sheet-compute Lambda at 9:35 AM)
    character_sheet = None
    try:
        character_sheet = fetch_date("character_sheet", yesterday)
        if character_sheet:
            cs_level = character_sheet.get("character_level", "?")
            cs_tier = character_sheet.get("character_tier", "?")
            cs_events = len(character_sheet.get("level_events", []))
            logger.info("Character Sheet: Level " + str(cs_level) + " (" + str(cs_tier) + ") — " + str(cs_events) + " events")
        else:
            logger.warning("No character sheet record for " + yesterday + " — section will be skipped")
    except Exception as e:
        logger.warning("character_sheet fetch failed: " + str(e))

    if _computed:
        _cm_r = _computed.get("readiness_score")
        readiness_score = int(float(_cm_r)) if _cm_r is not None else None
        readiness_colour = _computed.get("readiness_colour", "gray")
    else:
        try:
            readiness_score, readiness_colour = compute_readiness(data)
        except Exception as e:
            logger.warning("compute_readiness failed: " + str(e))
            readiness_score, readiness_colour = None, "gray"

    streak_data = None  # FIX: always initialise so write_public_stats_json ref is safe
    if _computed:
        mvp_streak = int(float(_computed.get("tier0_streak", 0)))
        full_streak = int(float(_computed.get("tier01_streak", 0)))
        vice_streaks = {k: int(float(v)) for k, v in _computed.get("vice_streaks", {}).items()}
    else:
        try:
            streak_data = compute_habit_streaks(profile, yesterday)
            mvp_streak = streak_data.get("tier0_streak", 0)
            full_streak = streak_data.get("tier01_streak", 0)
            vice_streaks = streak_data.get("vice_streaks", {})
        except Exception as e:
            logger.warning("compute_habit_streaks failed: " + str(e))
            mvp_streak, full_streak, vice_streaks = 0, 0, {}

        if _persist:
            try:
                store_habit_scores(yesterday, component_details, component_scores, vice_streaks, profile, tier0_streak=mvp_streak)
            except Exception as e:
                logger.warning("store_habit_scores failed: " + str(e))

    # Phase 4: Labs + genome personalization
    _labs_ctx = ""
    _genome_ctx = ""
    try:
        from health.labs_coaching import build_labs_coaching_context

        _labs_ctx = build_labs_coaching_context(table, USER_PREFIX)
        if _labs_ctx:
            logger.info(f"Phase 4: Labs coaching context loaded ({len(_labs_ctx)} chars)")
    except Exception as _lc_e:
        logger.warning(f"Phase 4: Labs coaching failed (non-fatal): {_lc_e}")
    try:
        from health.genome_coaching import build_genome_coaching_context

        _genome_ctx = build_genome_coaching_context(table, USER_PREFIX)
        if _genome_ctx:
            logger.info(f"Phase 4: Genome coaching context loaded ({len(_genome_ctx)} chars)")
    except Exception as _gc_e:
        logger.warning(f"Phase 4: Genome coaching failed (non-fatal): {_gc_e}")

    # Phase 2: Inject additional data sources for richer AI prompts
    data["character_sheet"] = character_sheet or {}
    data["adaptive_mode"] = {"brief_mode": brief_mode, "engagement_score": engagement_score}
    # #914: the shared presence / quiet-stretch block (engagement_core, written by
    # adaptive_mode → STATE#current). Rendered once here; daily_brief_shared_system
    # injects it into all 4 brief AI calls. Empty when Matthew is present. Fail-soft.
    data["presence_block"] = ""
    try:
        from content.engagement_core import presence_prompt_block

        _pres_sig = table.get_item(Key={"pk": USER_PREFIX + "engagement_state", "sk": "STATE#current"}).get("Item") or {}
        data["presence_block"] = presence_prompt_block(_pres_sig)
        if data["presence_block"]:
            logger.info("Presence block injected (class=" + str(_pres_sig.get("presence_class")) + ")")
    except Exception as _pres_e:
        logger.warning("presence block skipped (non-fatal): " + str(_pres_e))
    data["weather"] = data.get("weather_yesterday") or {}
    data["supplements_recent"] = data.get("supplements_7d") or []
    # State of Mind — SoM daily aggregates (som_avg_valence, som_top_associations)
    # live on the apple_health partition, not a separate state_of_mind partition.
    try:
        _som_data = fetch_date("apple_health", yesterday)
        data["state_of_mind"] = _som_data or {}
    except Exception:
        data["state_of_mind"] = {}
    # Journal signals (enrichment fields)
    data["journal_signals"] = extract_journal_signals(data.get("journal_entries") or []) or {}
    # Phase 4: Labs + genome context
    data["labs_coaching_ctx"] = _labs_ctx
    data["genome_coaching_ctx"] = _genome_ctx

    # AI calls (all optional — brief works without them). Gated by the explicit
    # budget_guard.allow("daily_brief_ai") check inside _run_ai_coach_pipeline
    # (Band 3 / ADR-125, #810) — at tier 3 this returns all-empty defaults and
    # the brief below renders data-only.
    _ai = _run_ai_coach_pipeline(
        data,
        profile,
        day_grade_score,
        grade,
        component_scores,
        component_details,
        readiness_score,
        readiness_colour,
        character_sheet,
        brief_mode,
        persist=_persist,  # #2255: gates the async ensemble-digest fan-out
    )
    bod_insight = _ai["bod_insight"]
    training_nutrition = _ai["training_nutrition"]
    journal_coach_text = _ai["journal_coach_text"]
    _journal_coach_is_stub = bool(_ai.get("journal_coach_is_stub"))
    _journal_coach_absent = bool(_ai.get("journal_coach_absent"))  # #2944: declared absence, not failure
    _ai_paused = bool(_ai.get("ai_paused"))  # #2944: tier-gate pause, not failure
    tldr_guidance = _ai["tldr_guidance"]
    sleep_coach_v2_text = _ai["sleep_coach_v2_text"]
    nutrition_coach_v2_text = _ai["nutrition_coach_v2_text"]
    training_coach_v2_text = _ai["training_coach_v2_text"]
    mind_coach_v2_text = _ai["mind_coach_v2_text"]
    physical_coach_v2_text = _ai["physical_coach_v2_text"]
    glucose_coach_v2_text = _ai["glucose_coach_v2_text"]
    labs_coach_v2_text = _ai["labs_coach_v2_text"]
    explorer_coach_v2_text = _ai["explorer_coach_v2_text"]

    # Phase 1B: Write guidance_given back to computed_insights for anti-repetition
    try:
        if tldr_guidance and _persist:  # #2255: a dry run must not poison anti-repetition state
            _guidance_items = tldr_guidance.get("guidance", [])
            _tldr_text = tldr_guidance.get("tldr", "")
            _guidance_given = [_tldr_text] + _guidance_items if _tldr_text else _guidance_items
            if _guidance_given:
                import json as _gg_json

                table.update_item(
                    Key={"pk": f"USER#{USER_ID}#SOURCE#computed_insights", "sk": f"DATE#{yesterday}"},
                    UpdateExpression="SET guidance_given = :gg",
                    ExpressionAttributeValues={":gg": _gg_json.dumps(_guidance_given)},
                )
                logger.info(f"Wrote {len(_guidance_given)} guidance items to computed_insights for anti-repetition")
    except Exception as _gg_e:
        logger.warning(f"guidance_given write failed (non-fatal): {_gg_e}")

    # AI-3: Validate all AI outputs before delivery
    # #2944: when the tier gate paused the whole pipeline there is nothing to
    # validate — running the validator over the all-empty defaults fabricated a
    # BLOCK + fallback line for every coach section of a deliberately AI-free
    # brief. A designed pause is declared, not narrated as failure (ADR-104).
    if _HAS_AI_VALIDATOR and _ai_paused:
        logger.info("[AI-3] AI pipeline paused by budget tier — outputs declared absent, validation skipped (#2944)")
    elif _HAS_AI_VALIDATOR:
        try:
            _primary_whoop = data.get("primary_whoop") or data.get("whoop") or {}
            _health_ctx = {
                "recovery_score": _primary_whoop.get("recovery_score"),
                "hrv": _primary_whoop.get("hrv"),
                "resting_heart_rate": _primary_whoop.get("resting_heart_rate"),
                "tsb": data.get("tsb"),
            }
            _validated = validate_daily_brief_outputs(
                bod_insight=bod_insight,
                training_nutrition=training_nutrition,
                journal_coach_text=journal_coach_text,
                tldr_guidance=tldr_guidance,
                health_context=_health_ctx,
                # #2944: no journal input = declared absence; skip the JOURNAL_COACH
                # empty-output BLOCK path (fallback text implying coaching happened).
                journal_coach_absent_reason=("no journal entries for " + yesterday) if _journal_coach_absent else None,
            )
            bod_insight = _validated["bod_insight"]
            training_nutrition = _validated["training_nutrition"]
            journal_coach_text = _validated["journal_coach_text"]
            tldr_guidance = _validated["tldr_guidance"]
            _v_warnings = _validated.get("validation_warnings", [])
            if _v_warnings:
                logger.info(f"[AI-3] {len(_v_warnings)} validation warning(s): {_v_warnings[:5]}")
            else:
                logger.info("[AI-3] All AI outputs passed validation")
        except Exception as _v_e:
            logger.warning(f"AI-3 validation failed (non-fatal): {_v_e}")

    # #6333 (owner ruling 2026-11-29, strict separation): the TL;DR is generated from a context that carries the
    # journal's mood, energy, stress and themes (ai_calls.daily_brief_shared_system, ai_summaries.build_data_summary),
    # so no public field is built from it. It stays in the private email. The public files keep their
    # deterministic lines; a public-safe model line would need its own allowlisted context, an eligible
    # narrative_provenance record, and the owner's publication process. Until then these stay empty.
    _elena_hero_line = None

    # Pre-compute rewards + protocol recs (passed to html_builder as params)
    triggered_rewards = []
    protocol_recs = []
    if character_sheet:
        try:
            triggered_rewards = output_writers.evaluate_rewards(character_sheet)
        except Exception as _e:
            logger.warning("evaluate_rewards failed: " + str(_e))
        try:
            protocol_recs = output_writers.get_protocol_recs(character_sheet)
        except Exception as _e:
            logger.warning("get_protocol_recs failed: " + str(_e))

    # ── S2-T1-10: Weekly Habit Review (Sunday only) ──────────────────────────────
    _weekly_habit_review = None
    try:

        _is_sunday = pacific_now().weekday() == 6  # 6 = Sunday; #2817 — the PACIFIC weekday, like the window two lines down
        if _is_sunday:
            # Fetch 7-day habit_scores for the review
            _whr_habit_7d = fetch_range(
                "habit_scores",
                (pacific_now().date() - timedelta(days=7)).isoformat(),
                yesterday,
            )
            if _whr_habit_7d:
                from content.html_builder import _compute_weekly_habit_review

                _weekly_habit_review = _compute_weekly_habit_review(_whr_habit_7d, profile)
                logger.info("S2-T1-10: Weekly Habit Review computed for Sunday brief")
            else:
                logger.warning("S2-T1-10: No habit_scores data for weekly review")
    except Exception as _whr_err:
        logger.warning("S2-T1-10: Weekly habit review failed (non-fatal): " + str(_whr_err))

    # Vacation fund: workout miles since experiment start → USD ($1/mile). Non-fatal.
    _vacation_fund = None
    try:
        from content.vacation_fund import compute_vacation_fund

        _vacation_fund = compute_vacation_fund()
    except Exception as _vf_err:
        logger.warning("vacation fund compute failed (non-fatal): " + str(_vf_err))

    # Budget-headroom readout (#822): one code-derived line from the cost governor's persisted projection
    # breakdown (SSM /life-platform/budget-breakdown). Fail-soft: missing/stale/malformed → the line is absent.
    _budget_headroom_line = brief_lines.budget_headroom(logger)

    # #1405: the private intake-ledger line (n + CI per ADR-105, or arming progress). Fail-soft.
    _intake_line = None
    try:
        from coach import intake_response

        _intake_line = intake_response.brief_line(intake_response.compute_intake_response(table))
    except Exception as _ir_err:
        logger.warning("intake-response line failed (non-fatal): " + str(_ir_err))

    _steps_line = brief_lines.steps_line(table, pacific_today(), logger)  # #5056: the day's steps floor/target, owner-only
    # #4972: owner-only heart-rhythm section, window ending on the data day — the email alone; a demo brief omits it
    _rhythm_lines = None if demo_mode else brief_lines.rhythm_lines(table, yesterday, logger)
    # #5821: the owner's folded emails (protein note, nutrition review, habits to settle) — each fail-soft, owner-only
    _folded = None if demo_mode else brief_lines.folded_sections(table, pacific_now(), logger, USER_ID)

    try:
        html = html_builder.build_html(
            data,
            profile,
            day_grade_score,
            grade,
            component_scores,
            component_details,
            readiness_score,
            readiness_colour,
            tldr_guidance,
            bod_insight,
            training_nutrition,
            journal_coach_text,
            mvp_streak,
            full_streak,
            vice_streaks,
            character_sheet=character_sheet,
            brief_mode=brief_mode,
            engagement_score=engagement_score,
            triggered_rewards=triggered_rewards,
            protocol_recs=protocol_recs,
            compute_stale=_compute_stale,
            compute_age_msg=_compute_age_msg,
            weekly_habit_review=_weekly_habit_review,
            sleep_coach_v2_text=sleep_coach_v2_text,
            nutrition_coach_v2_text=nutrition_coach_v2_text,
            training_coach_v2_text=training_coach_v2_text,
            mind_coach_v2_text=mind_coach_v2_text,
            physical_coach_v2_text=physical_coach_v2_text,
            glucose_coach_v2_text=glucose_coach_v2_text,
            labs_coach_v2_text=labs_coach_v2_text,
            explorer_coach_v2_text=explorer_coach_v2_text,
            vacation_fund=_vacation_fund,
            budget_headroom_line=_budget_headroom_line,
            intake_line=_intake_line,
            steps_line=_steps_line,
            rhythm_lines=_rhythm_lines,
            folded_sections=_folded,
            journal_coach_absent=_journal_coach_absent,  # #2944: explicit declared-absent label
            editorial=brief_editorial_inputs.gather(table, fetch_date, USER_PREFIX, yesterday, logger),  # #6163: read-only, fail-soft
        )
    except Exception as e:
        logger.error("build_html crashed, sending minimal brief: " + str(e))
        html = (
            '<!DOCTYPE html><html><body style="font-family:sans-serif;padding:20px;">'
            "<h2>⚠ Daily Brief — Partial Failure</h2>"
            "<p>The HTML builder crashed: <code>" + str(e) + "</code></p>"
            "<p>Day Grade: " + str(day_grade_score) + " (" + grade + ")</p>"
            "<p>Readiness: " + str(readiness_score) + " (" + readiness_colour + ")</p>"
            "<p>Check CloudWatch logs for details.</p>"
            "</body></html>"
        )

    grade_str = str(day_grade_score) + " (" + grade + ")" if day_grade_score is not None else "—"
    r_emoji = {"green": "🟢", "yellow": "🟡", "red": "🔴", "gray": "⚪"}.get(readiness_colour, "⚪")
    try:
        today_short = today.strftime("%a %b %-d")
    except Exception:
        today_short = today.isoformat()
    subject = "Morning Brief | " + today_short + " | Grade: " + grade_str + " | " + r_emoji

    # WR-48 Enhancement 1 (PR re-entry, 2026-05-03): if any source is stale, prepend
    # a "⚠️ Data Status" banner so today's grade has explicit context. Without this,
    # a low grade could be either real (Matthew's data is bad) or platform-induced
    # (data is stale and we're scoring a void). Reads the SAME freshness logic the
    # freshness-checker Lambda + get_freshness_status MCP tool use — direct DDB
    # query, no CloudWatch dependency (works even if metrics emission silently
    # fails like it did for 30 days).
    # #2326: alongside the amber staleness banner, a calm "Quiet inputs" notice
    # for load-bearing behavioral sources that have been silent far longer than
    # their canonical threshold (MacroFactor's 45-day dark stretch was on no
    # surface an operator reads). Non-paging by construction — it is a line in
    # this email and nothing else. Quiet sources are re-homed out of the amber
    # list so a logging lapse is never dressed up as breakage (ADR-104).
    try:
        _scan_today = pacific_now().date()
        _stale = scan_stale_sources(_scan_today)
        _quiet = scan_quiet_behavioral_sources(table, _scan_today)
        # #3049 (DIL-024): the compute runs' OWN verdicts on what they could see,
        # read off the records this brief already fetched — no extra DDB reads.
        _compute_partial = qualified_compute_outputs(
            {
                "Day grade / readiness (computed_metrics)": _computed,
                "Character sheet": character_sheet,
                "Brief mode (adaptive_mode)": adaptive_rec,
            }
        )
        _banner = build_data_status_banner_html(_stale, _quiet, compute_partial=_compute_partial)
        if _banner:
            # Inject banner immediately after <body...> tag (`_re` is the module-level import; #6175 dropped the
            # local re-import that made `_re` a handler-local name, unbound whenever there was no banner)
            html = _re.sub(
                r"(<body[^>]*>)",
                r"\1" + _banner,
                html,
                count=1,
                flags=_re.IGNORECASE,
            )
            logger.info(f"WR-48 banner prepended: {len(_stale)} stale, {len(_quiet)} quiet-behavioral sources")
    except Exception as _be:
        logger.warning(f"WR-48 banner failed (non-fatal): {_be}")

    # #6175 hybrid trial: ONE switch (emails/brief_trial.py); off = one read, an empty block, today's brief byte for byte.
    # #6240 compact: the switch's exact word "compact" REPLACES the whole email (its document, or the short failure notice).
    _trial, _block, subject = brief_trial.run(globals(), locals(), subject)
    html = (_trial and _trial.document) or _re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + _block, html, count=1, flags=_re.IGNORECASE)
    if demo_mode:
        html = output_writers.sanitize_for_demo(html, data, profile)
        prefix = (profile.get("demo_mode_rules") or {}).get("subject_prefix", "[DEMO]")
        subject = prefix + " " + subject
        logger.info("Demo mode: sanitization applied")

    # #6394: the exception note on a quiet day sends NOTHING, on purpose. The run is recorded as complete and logs
    # the suppressed marker; everything after the send (the row, the public writers) runs as on any other day.
    if brief_trial.suppress(_trial, _dry_run, lambda: record_email_send(table, "daily_brief", yesterday, outcome="suppressed"), logger):
        pass
    elif event.get("_dry_run_resolved"):
        logger.info(f"[DRY_RUN] would have sent: {subject} ({len(html)} bytes)")
    else:
        _ses_sent = ses.send_email(  # #6158 pilot: the accepted send's MessageId is the delivery evidence for an offered record
            FromEmailAddress=SENDER,
            Destination={"ToAddresses": [RECIPIENT]},
            Content={
                "Simple": {
                    "Subject": {"Data": subject, "Charset": "UTF-8"},
                    "Body": {"Html": {"Data": html, "Charset": "UTF-8"}, **brief_trial.text_part(_trial)},  # #6240: compact only
                }
            },
            ConfigurationSetName="life-platform-emails",  # V2 P1.6: open/bounce tracking
            EmailTags=[{"Name": "message_type", "Value": "daily_brief"}],
        )
        # DIL-025: record the send HERE, one line after the wire — not at the end
        # of the handler. ~445 lines of post-send work follow, and a crash in any
        # of them used to lose the only evidence this letter went out, leaving the
        # DLQ redrive (6h later, long past the #2860 lease) free to send it again.
        record_email_send(table, "daily_brief", yesterday)
        logger.info("Sent: " + subject)
        brief_trial.log_sent(_trial, yesterday, logger)  # #6394: the run marker (a failure notice logs `failed` instead)
    # #6175: no-op when off, dry run or demo. #6158: `sent` is SES's reply — bound ONLY when SES accepted the send.
    brief_trial.record(table, USER_PREFIX, _trial, len(html), _persist, logger, sent=locals().get("_ses_sent"))
    brief_trial.prune_after_send(globals(), _trial, yesterday, _persist)  # #6394: the note's snapshot retention; never raises

    # #6224: the PUBLIC tier-0 figures (one predicate) — the stored streak and share count restraint habits, so
    # neither public_stats.json writer below publishes them. None: no tier-0 figure at all.
    from web.site_api_habits import public_tier0_or_none

    _pub_t0 = public_tier0_or_none(table, yesterday, EXPERIMENT_START_DATE) if _persist else None

    if _persist:  # #2255: demo_mode OR dry_run
        output_writers.write_dashboard_json(
            data,
            profile,
            day_grade_score,
            grade,
            component_scores,
            readiness_score,
            readiness_colour,
            tldr_guidance,
            yesterday,
            component_details=component_details,
            character_sheet=character_sheet,
        )
        output_writers.write_clinical_json(data, profile, yesterday)
        output_writers.write_buddy_json(data, profile, yesterday, character_sheet=character_privacy.public_sheet(character_sheet))
        # BS-02: hero stats for averagejoematt.com homepage (Jordan: delta, not absolute)
        output_writers.write_public_stats_json(data, profile, streak_data={"tier0_streak": _pub_t0["streak"] if _pub_t0 else None})

        # IC-15: Insight Ledger — persist AI-generated insights for compounding
        if _HAS_INSIGHT_WRITER:
            try:
                insights_list = insight_writer.extract_daily_brief_insights(
                    bod_insight=bod_insight,
                    tldr_guidance=tldr_guidance,
                    training_nutrition=training_nutrition,
                    # #2221: a stub is not coaching — withheld, not filed as prior advice.
                    journal_coach_text=None if _journal_coach_is_stub else journal_coach_text,
                    date=yesterday,
                    component_scores=component_scores,
                )
                written = insight_writer.write_insights_batch(insights_list)
                logger.info(f"IC-15: {written}/{len(insights_list)} insights persisted")
            except Exception as e:
                logger.warning(f"IC-15 insight write failed (non-fatal): {e}")

    # site_writer: write public_stats.json to S3 for averagejoematt.com
    # Non-fatal — failure here never breaks the Daily Brief
    # #2255: `_persist`, not `not demo_mode` — these are the LIVE artifacts the
    # public site serves, and a dry run used to overwrite them.
    if _persist:
        try:
            from content.site_writer import write_public_stats
            from web.site_api_common import PLATFORM_STATS  # #1369: the ONE counts home
            from web.vitals_resolver import resolve_vitals  # #1369: the ONE vitals truth

            # Build vitals from data already gathered above
            _hrv = data["hrv"]
            # #1369 Truth Spine: the PUBLIC json's recovery/hrv/rhr/sleep come from
            # the canonical resolver — the same module /api/pulse and /api/vitals
            # read — so public_stats can't disagree with the live site. (The email
            # prose keeps its own subject-date whoop selection; honest-null replaces
            # the old `or 0` + always-colored status.)
            _vr = resolve_vitals(table, f"USER#{USER_ID}#SOURCE#")
            _rec = _vr["recovery_pct"]
            _rec_status = _vr["recovery_status"]

            # Journey calc from profile
            _start_wt = float(profile.get("journey_start_weight_lbs", EXPERIMENT_BASELINE_WEIGHT_LBS))
            _goal_wt = float(profile.get("goal_weight_lbs", 185))
            # G-3/G-4 FIX: fall back to avatar_weight (broader lookback) when latest_weight is None
            _curr_wt = data.get("latest_weight") or data.get("avatar_weight")  # float or None
            _lost = round(_start_wt - _curr_wt, 1) if _curr_wt else None
            _remain = round(_curr_wt - _goal_wt, 1) if _curr_wt else None
            # G-4 FIX: always compute progress from constants; negative = gained back (honest)
            _prog_pct = round((_start_wt - _curr_wt) / (_start_wt - _goal_wt) * 100, 1) if _curr_wt and _start_wt != _goal_wt else None

            # TSB/training from data — Zone 2 this week and the 30-day totals (#2221, #5387: `training_facts`)
            _z2_this_week, _miles_30d, _activity_count_30d = training_facts(data)

            # #2221: RHR trend, measured. Lower is better, so the polarity is the
            # inverse of hrv_trend_str's; absent either window, absent trend.
            _rhr = data.get("rhr") or {}
            _rhr_trend = rhr_trend_str(_rhr.get("rhr_7d"), _rhr.get("rhr_30d"))

            # #6224: the PUBLIC run (restraint and private habits out), never mvp_streak — that one is the owner's.
            _tier0_streak = _pub_t0["streak"] if _pub_t0 else None

            # Journey start date → days_in
            try:
                from datetime import date as _date

                _started = profile.get("journey_start_date", EXPERIMENT_START_DATE)
                _days_in = max(1, (pacific_now().date() - _date.fromisoformat(_started)).days + 1)
            except Exception:
                _days_in = 0

            # Weekly rate: the authoritative regression value from computed_metrics
            # (weight_trend) — identical to the website's /api/journey. Falls back to a
            # 7-day delta only if the computed value is missing (compute not yet run).
            _week_ago = data.get("week_ago_weight")
            _weekly_rate = data.get("weekly_rate_lbs")
            if _weekly_rate is None:
                _weekly_rate = round(_curr_wt - float(_week_ago), 2) if _week_ago and _curr_wt else None

            # ACWR from computed_metrics if available
            _cm = data.get("computed_metrics") or {}
            # ADR-104 (#2221): was `float(_cm.get("acwr") or 1.1)` — a fabricated healthy
            # mid-band ratio, published to public_stats.json and drawn on the OG card.
            _acwr = safe_float(_cm, "acwr")

            # v1.2.0: Build trend arrays for homepage sparklines
            _trends = {}
            _weight_as_of = None  # G-3: date of last known weight reading
            _sleep_hours_30d_avg = None  # HOME-3: 30-day average sleep hours
            _sleep_hours_30d_n = None  # #3451: nights the average above is over
            try:
                # Weight trend (last 12 weeks of weekly averages)
                _wt_90d = fetch_range("withings", (today - timedelta(days=84)).isoformat(), yesterday)
                _wt_vals = [
                    (w.get("sk", "").replace("DATE#", ""), safe_float(w, "weight_lbs")) for w in _wt_90d if safe_float(w, "weight_lbs")
                ]
                if _wt_vals:
                    _trends["weight_daily"] = [{"date": d, "lbs": round(v, 1)} for d, v in _wt_vals[-30:]]
                    # G-3 FIX: track date of latest known weight for staleness display
                    _weight_as_of = _wt_vals[-1][0] if _wt_vals else None
                else:
                    _weight_as_of = None

                # HRV trend (last 30 days)
                _whoop_30d = fetch_range("whoop", (today - timedelta(days=30)).isoformat(), yesterday)
                _hrv_vals = [(r.get("sk", "").replace("DATE#", ""), safe_float(r, "hrv")) for r in _whoop_30d if safe_float(r, "hrv")]
                if _hrv_vals:
                    _trends["hrv_daily"] = [{"date": d, "ms": round(v, 1)} for d, v in _hrv_vals]

                # Sleep trend (last 14 days) + HOME-3: 30d average
                _sleep_vals = [
                    (r.get("sk", "").replace("DATE#", ""), safe_float(r, "sleep_duration_hours"))
                    for r in _whoop_30d
                    if safe_float(r, "sleep_duration_hours")
                ]
                if _sleep_vals:
                    _trends["sleep_daily"] = [{"date": d, "hrs": round(v, 1)} for d, v in _sleep_vals[-14:]]
                _sleep_hours_30d_avg = round(sum(v for _, v in _sleep_vals) / len(_sleep_vals), 2) if _sleep_vals else None
                # #3451: the average carried no n anywhere — a Whoop outage would silently
                # shrink "30d" to a handful of nights with no way for a reader (or the
                # weekly-signal email, or public_stats.json) to tell. Travels WITH the
                # average, same discipline as weight_delta_window_days (#1917).
                _sleep_hours_30d_n = len(_sleep_vals) if _sleep_vals else None

                # Recovery trend (last 14 days)
                _rec_vals = [
                    (r.get("sk", "").replace("DATE#", ""), safe_float(r, "recovery_score"))
                    for r in _whoop_30d
                    if safe_float(r, "recovery_score")
                ]
                if _rec_vals:
                    _trends["recovery_daily"] = [{"date": d, "pct": round(v, 0)} for d, v in _rec_vals[-14:]]
            except Exception as _te:
                logger.warning(f"Trend array build failed (non-fatal): {_te}")

            # #6333: no brief excerpt is built from the TL;DR (journal-derived context); see _elena_hero_line above.
            _brief_excerpt = None

            # LIVE-2: Build one-sentence narratives for each cockpit group on /live/
            _group_narratives = {}
            try:
                # Body
                if _curr_wt and _lost is not None:
                    _group_narratives["body"] = (
                        f"Currently at {round(_curr_wt, 1)} lbs — {abs(_lost)} lbs "
                        f"{'down' if _lost > 0 else 'up'} from Day 1" + (f", {_prog_pct}% of goal." if _prog_pct else ".")
                    )
                # Recovery
                _hrv_val = _hrv.get("hrv_yesterday") or _hrv.get("hrv_7d")
                _sleep_val = safe_float(data.get("sleep"), "sleep_duration_hours")
                if _hrv_val or _rec:
                    _parts = []
                    if _hrv_val:
                        _parts.append(f"HRV {round(float(_hrv_val))} ms")
                    if _rec:
                        _parts.append(f"recovery {round(_rec)}%")
                    if _sleep_val:
                        _parts.append(f"sleep {round(float(_sleep_val), 1)} hrs")
                    _group_narratives["recovery"] = " · ".join(_parts) + "."
                # Activity
                if _z2_this_week > 0:
                    _z2pct = round(_z2_this_week / 150 * 100)
                    _group_narratives["activity"] = (
                        f"Zone 2 this week: {round(_z2_this_week)} / 150 min "
                        f"({_z2pct}% of target){'  ✓' if _z2_this_week >= 150 else ''}."
                    )
                # Nutrition — CGM time-in-range if available.
                #
                # #2221, reader/writer mismatch THREE layers deep: (a) `data` carried
                # neither key, so this had never rendered; (b) `time_in_range_pct` /
                # `tir_pct` are fields no writer stores — HAE writes
                # `blood_glucose_time_in_range_pct` onto the apple_health row, which is
                # what /api/biomarkers reads; (c) the label named 70–140, a band that
                # does not exist (70–180 is in_range, 70–120 is optimal). #1917.
                _cgm_data = data.get("cgm") or data.get("cgm_today") or {}
                _tir = safe_float(_cgm_data, "blood_glucose_time_in_range_pct")
                if _tir:
                    _group_narratives["nutrition"] = f"Time in range (70–180 mg/dL): {round(_tir)}% today" + (
                        " — on target." if _tir >= 70 else " — below target."
                    )
                # Food delivery streak signal (appended to nutrition narrative)
                _fd_signal = get_food_delivery_brief_signal()
                if _fd_signal:
                    _existing_nut = _group_narratives.get("nutrition", "")
                    if _existing_nut:
                        _group_narratives["nutrition"] = _existing_nut + " " + _fd_signal
                    else:
                        _group_narratives["nutrition"] = _fd_signal
                # Habits
                # #2221: this read tier0_pct off `streak_data` and `_computed`, which carry
                # it on neither path, so the clause had never rendered. TWO writers store
                # it, both onto SOURCE#habit_scores, both as a FRACTION — so the old
                # `round(float(pct))%` would have said "1%" for 0.75.
                # #6224: the stored tier0_pct counts restraint habits — the line is the PUBLIC figures' (one formatter).
                from web.site_api_habits import public_tier0_narrative

                _hab_line = public_tier0_narrative(_pub_t0)
                if _hab_line:
                    _group_narratives["habits"] = _hab_line
                # Mind — the PUBLIC character headline (#6224: never the method-1 record; "being recalculated" while pending)
                _pub_head = character_privacy.public_headline(character_sheet) if character_sheet else None
                if _pub_head and _pub_head.get("status") == character_privacy.PENDING_STATUS:
                    _group_narratives["mind"] = "The character scores are being recalculated."
                elif _pub_head and _pub_head.get("level"):
                    _group_narratives["mind"] = f"Character at Level {int(float(_pub_head['level']))}" + (
                        f" — {_pub_head['tier']} tier." if _pub_head.get("tier") else "."
                    )
                # Platform — use TL;DR if available, else systems count
            except Exception as _gn_e:
                logger.warning("group_narratives build failed (non-fatal): %s", _gn_e)

            write_public_stats(
                s3_client=s3,
                vitals={
                    "weight_lbs": round(_curr_wt, 1) if _curr_wt else None,
                    "weight_as_of": _weight_as_of,  # G-3: date of reading for staleness display
                    # #1917: this is a SEVEN-day delta (_week_ago == data["week_ago_weight"]).
                    # It shipped under the name `weight_delta_30d` since the field was added,
                    # so public_stats.json — and the weekly-signal email that renders it as
                    # "(↓X lbs 30d)" — overstated the window by 4x on EVERY day of EVERY
                    # cycle, not just after a reset. Named for the window it actually covers.
                    "weight_delta_7d": round(_curr_wt - float(_week_ago), 1) if _week_ago and _curr_wt else None,
                    "weight_delta_window_days": 7 if (_week_ago and _curr_wt) else None,
                    "hrv_ms": round(_vr["hrv_ms"], 1) if _vr["hrv_ms"] is not None else None,
                    "hrv_trend": html_builder.hrv_trend_str(_hrv.get("hrv_7d"), _hrv.get("hrv_30d")),
                    "rhr_bpm": _vr["rhr_bpm"],
                    # ADR-104/105 (#2221): was the hard-coded string "improving", shipped
                    # beside a real rhr_bpm and rendered as a measured trend — so it read
                    # "improving" on a day RHR rose. Now 7d-vs-30d, RHR polarity, and
                    # honest absence when either window is empty.
                    "rhr_trend": _rhr_trend,
                    "recovery_pct": round(_rec, 0) if _rec is not None else None,
                    "recovery_status": _rec_status,
                    "sleep_hours": _vr["sleep_hours"],
                    "sleep_hours_30d_avg": _sleep_hours_30d_avg,  # HOME-3
                    "sleep_hours_30d_n": _sleep_hours_30d_n,  # #3451: nights the average is over
                },
                journey={
                    "start_weight_lbs": _start_wt,
                    "goal_weight_lbs": _goal_wt,
                    "current_weight_lbs": _curr_wt,
                    # Review 2026-11-14 (growth-2): the reading's own date travels with it (the brief's window ends at
                    # yesterday, so this is the latest AVAILABLE weigh-in, not today's) — the share cards print it.
                    "weight_as_of": _weight_as_of,
                    "lost_lbs": _lost,
                    "remaining_lbs": _remain,
                    "progress_pct": _prog_pct,
                    "weekly_rate_lbs": _weekly_rate,
                    # Computed projection (regression-based, suppressed while provisional) —
                    # NOT the stale static profile field that implied 115 lb in 5 weeks.
                    "projected_goal_date": data.get("projected_goal_date"),
                    # #535: the honest finish line is a range; the rate carries a CI.
                    "projected_goal_date_earliest": data.get("projected_goal_date_earliest"),
                    "projected_goal_date_latest": data.get("projected_goal_date_latest"),
                    "weekly_rate_ci_low": data.get("weekly_rate_ci_low"),
                    "weekly_rate_ci_high": data.get("weekly_rate_ci_high"),
                    "rate_provisional": bool(data.get("rate_provisional")),
                    "started_date": profile.get("journey_start_date", EXPERIMENT_START_DATE),
                    "current_phase": (get_current_phase(profile, _curr_wt) or {}).get("name", "Ignition") if _curr_wt else None,
                    "days_in": _days_in,
                },
                training={
                    # Authoritative CTL/ATL from computed_metrics (>=0) — no more
                    # reverse-engineering them from TSB with magic offsets (the -955 bug).
                    # ADR-104 (#2221): these fell back to a literal 0. Zero CTL is not
                    # "unknown fitness", it is "completely detrained". Absence is null.
                    "ctl_fitness": safe_float(data, "ctl"),
                    "atl_fatigue": safe_float(data, "atl"),
                    "tsb_form": safe_float(data, "tsb"),
                    "acwr": _acwr,
                    # #2243: writer stores these prefixed (acwr_zone/acwr_alert) — the bare
                    # names never existed on the record, so form_status was permanently
                    # "neutral" and injury_risk permanently "low", even on a genuine alert
                    # day. ADR-104: when the compute genuinely hasn't run (no acwr_alert
                    # key at all), publish honest absence rather than fabricating "low".
                    # #5029: public (OG FORM) — never the HR-regime zone
                    "form_status": "neutral" if (_z := _cm.get("acwr_zone", "neutral")) == hr_regime.REBASELINING else _z,
                    "injury_risk": ("high" if _cm.get("acwr_alert") else "low") if "acwr_alert" in _cm else None,
                    # ADR-104 (#2221): hard-coded zeros — a reader (and the OG card) could
                    # not tell "we do not compute this" from "you did nothing for 30 days".
                    "total_miles_30d": _miles_30d,
                    "activity_count_30d": _activity_count_30d,
                    "zone2_this_week_min": round(_z2_this_week),
                    "zone2_target_min": 150,
                },
                platform={
                    # #1369: counts derive from the ONE guarded home (PLATFORM_STATS —
                    # rewritten by sync_doc_metadata.py, pinned by
                    # tests/test_platform_stats_truth.py). The hand-authored 121/26/62
                    # here is what put "19/26 data sources" hero copy live against the
                    # registry's real ~20.
                    "mcp_tools": PLATFORM_STATS["mcp_tools"],
                    "data_sources": PLATFORM_STATS["data_sources"],
                    "lambdas": PLATFORM_STATS["lambdas"],
                    "last_review_grade": PLATFORM_STATS["review_grade"],
                    "tier0_streak": _tier0_streak,
                    "days_in": _days_in,
                },
                trends=_trends,
                brief_excerpt=_brief_excerpt,
                group_narratives=_group_narratives,
                # D10: Day 1 baseline from profile — historical constants, not live data
                baseline={
                    "date": profile.get("baseline_date") or profile.get("journey_start_date", EXPERIMENT_START_DATE),
                    "weight_lbs": float(
                        profile.get("baseline_weight_lbs") or profile.get("journey_start_weight_lbs", EXPERIMENT_BASELINE_WEIGHT_LBS)
                    ),
                    "hrv_ms": float(profile.get("baseline_hrv_ms", 45)),
                    "rhr_bpm": float(profile.get("baseline_rhr_bpm", 62)),
                    "recovery_pct": float(profile.get("baseline_recovery_pct", 55)),
                },
                elena_hero_line=_elena_hero_line,
                # #3066: the exact data day the line's numbers describe (this brief run's
                # `yesterday`, not the write time) — lets the homepage stamp the line
                # "as of <date>" in the cockpit's own vocabulary instead of leaving it
                # unqualified.
                elena_hero_line_as_of=yesterday if _elena_hero_line else None,
                # PB-R1: Character sheet headline data for homepage heartbeat + nav badge
                # #6224: the PUBLIC headline (the variant, never the method-1 record; pending while recalculated)
                character=character_privacy.public_headline(character_sheet) if character_sheet else None,
            )
            logger.info("site_writer: public_stats.json written with baseline + character")

            # PULSE-A1: Write pulse.json to S3 + DynamoDB for /api/pulse endpoint
            try:
                from content.site_writer import write_pulse_json

                write_pulse_json(
                    s3_client=s3,
                    vitals={
                        "weight_lbs": round(_curr_wt, 1) if _curr_wt else None,
                        "weight_as_of": _weight_as_of,
                        # #1917: a 7-day delta — see the write_public_stats call above.
                        "weight_delta_7d": round(_curr_wt - float(_week_ago), 1) if _week_ago and _curr_wt else None,
                        "weight_delta_window_days": 7 if (_week_ago and _curr_wt) else None,
                        "hrv_ms": round(_vr["hrv_ms"], 1) if _vr["hrv_ms"] is not None else None,
                        "rhr_bpm": _vr["rhr_bpm"],
                        "recovery_pct": round(_rec, 0) if _rec is not None else None,
                        "recovery_status": _rec_status,
                        "sleep_hours": _vr["sleep_hours"],
                    },
                    journey={
                        "current_weight_lbs": _curr_wt,
                        "weight_as_of": _weight_as_of,
                        "lost_lbs": _lost,
                        "progress_pct": _prog_pct,
                    },
                    training={
                        "zone2_this_week_min": round(_z2_this_week),
                        "today_activity": None,
                    },
                    trends=_trends,
                    brief_excerpt=_brief_excerpt,
                    table_client=table,
                    user_id=USER_ID,
                )
                logger.info("PULSE-A: pulse.json written")
            except Exception as _pulse_e:
                logger.warning(f"PULSE-A: pulse write failed (non-fatal): {_pulse_e}")

        except Exception as _sw_e:
            logger.warning(f"site_writer failed (non-fatal): {_sw_e}")

    # DIL-025: the email_log row is now written immediately after the SES call
    # (see the send site above), not here. #2255's rule is unchanged and is
    # enforced at that site: a dry run never reaches the send branch, so it
    # still writes no row the status page would read as proof it mailed.
    brief_trial.raise_if_fallback(_trial, _dry_run)  # #6240: a compact failure notice is a Lambda error AFTER every write
    return {"statusCode": 200, "body": ("Daily brief v2.77.0 " + brief_trial.outcome_words(_trial, _dry_run) + subject)}
