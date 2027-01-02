"""
site_api_lambda.py — Real-time public API for averagejoematt.com

PURPOSE:
    Serves live health/journey/character data to the website.
    This is a SEPARATE, READ-ONLY Lambda from the MCP server.
    Never expose the MCP endpoint publicly — this Lambda is the
    only thing the website talks to.

ARCHITECTURE:
    Browser → CloudFront (TTL cache) → API Gateway → this Lambda → DynamoDB

    CloudFront TTL tiers (set on each route):
      /api/vitals      → 300s  (5 min) — weight, HRV, recovery
      /api/journey     → 3600s (1 hr)  — weight trajectory, goal date
      /api/character   → 900s  (15 min) — pillar scores, level
      /api/status      → 60s   (1 min) — system health check

DEPLOYMENT:
    1. Lambda: life-platform-site-api
    2. Reserved concurrency: 20 (hard cap — returns 429 if exceeded)
    3. Function URL or API Gateway HTTP route
    4. CloudFront distribution with /api/* → Lambda origin
    5. Add to CDK: operational_stack.py

IAM ROLE:
    Primary (read):  dynamodb:GetItem/Query, s3:GetObject
    Limited writes: vote/follow/checkin/suggestion records
    AI endpoints:   handled by life-platform-site-api-ai (ADR-036)
    NO access to MCP server.

P1.1 Phase B (2026-05-26):
    Shared helpers, CORS, AWS clients, caches, request-id state are now in
    lambdas/web/site_api_common.py and imported here. Site-api-only logic
    (endpoint handlers + routing) stays in this file.

v1.0.0 — 2026-03-16
"""

import base64 as _b64  # noqa: F401 — used by subscriber-token helpers

# stdlib
import hashlib  # noqa: F401 — used by handlers
import hmac as _hmac  # noqa: F401 — used by subscriber-token helpers
import json
import os
import urllib.request  # noqa: F401 — used by AI handlers (kept for backward-compat)
from decimal import Decimal  # noqa: F401 — kept for backward-compat with handlers

# third-party
import boto3  # noqa: F401 — kept for handlers that create clients
from boto3.dynamodb.conditions import Key
from common.journal_silence import guard_api_response  # #5131: defence in depth behind the provenance gate
from common.metric_namespaces import SITE_API_METRIC_NAMESPACE  # #3002 — ONE spelling, imported, never retyped

# bundled shared module
from experiment.phase_filter import with_phase_filter  # noqa: F401 — used by handlers below

from web import (
    coach_read_screen,  # #6224: the brief's medical screen on the coaching routes' coach reads
    day_window,  # #5584 — the optional ?date= / ?from=&to= window on three read routes
    derived_summary_freshness as _cd_fresh,  # owner ruling 2026-11-03: a read a correction overtook is not current
    narrative_publication,  # owner ruling 2026-11-03: the narrative publication chokepoint
    public_call_id,  # owner ruling 2026-11-14: opaque public call identity at the wire
    publication_snapshot,  # #6111: the complete withheld graded record (complete taint + call-id map)
)
from web.narrative_publication import servable as _np_servable, withheld_slot as _np_slot  # the dashboard's withheld slots
from web.site_api_agents import handle_agent_activity
from web.site_api_autonomic import (
    handle_autonomic_balance,
    handle_zone2_breakdown,
)
from web.site_api_brief_response import handle_brief_response  # #6175 — the Morning Brief trial's answer door (owner-only)
from web.site_api_cadence import handle_content_cadence  # #1972 — cron-derived next-installment line
from web.site_api_chapters import handle_chapters  # #5532 — every program week's chapter state (v9 Story)

# P1.1 Phase B extension (2026-05-27): coach + misc inline blocks extracted.
from web.site_api_coach import (
    _dossier_block,  # #4187 — the SAME reader /api/coach/{id} serves dossier.commitments from
    _integrator_digest,
    _lead_byline,  # #1986 — the ONE board-lead byline, resolved from the persona registry
    _paused_by_mode,
    _regeneration_paused,
    handle_ai_analysis,
    handle_calibration,
    handle_calls,
    handle_coach,
    handle_coach_analysis,
    handle_coach_docket,
    handle_coach_moves,
    handle_coach_team,
    handle_coach_timeline,
    handle_coaches,
    handle_decisions,
    handle_diary_reactions,
    handle_experiment_synthesis,
    handle_field_notes,
    handle_journal_quotes,
    handle_month_rollup,
    handle_owner_words,
    handle_panel_ledger,
    handle_predictions,
    handle_recap,
    handle_voice_fidelity,
    handle_weekly_priority,
)
from web.site_api_coach_brief import handle_coach_brief  # owner ruling 2026-11-09 (third, E), dark
from web.site_api_coach_room import (  # owner ruling 2026-11-09 (third, D): the approved historical words, CR2, dark
    handle_coach_room_words,
    in_scope as _in_cr2_scope,
)

# P1.1 Phase B (2026-05-26): shared helpers extracted to sibling module.
# Re-import as module-level names so the rest of this file (and the
# ROUTES dict) reference them unchanged.
from web.site_api_common import (  # config; AWS; CORS; caches; helpers; request-id state (set by lambda_handler; read by _ok/_error)
    CORS_HEADERS,
    EXPERIMENT_START,
    S3_REGION,
    SITE_API_ORIGIN_SECRET,
    _decimal_to_float,
    _error,
    _ok,
    as_of_day_n as _as_of_day_n,
    content_vintage as _content_vintage,  # #3252 — the envelope may not out-claim its stalest member
    get_request_id,
    logger,
    pre_start_meta,
    set_request_id,
    set_request_route,
    table,
)

# P1.1 Phase B step 6 (2026-05-26): data cluster extracted.
# #1240: the vitals-adjacent + intelligence-adjacent clusters were split out of
# site_api_data into site_api_vitals / site_api_intelligence (imports below).
from web.site_api_data import (
    handle_changes_since,
    handle_character_calibration,
    handle_cycle_compare,
    handle_device_agreement,
    handle_discoveries,
    handle_domains,
    handle_experiments,
    handle_fulfillment_index,
    handle_fulfillment_ritual,
    handle_habit_registry,
    handle_habit_streaks,
    handle_habits,
    handle_last_sync,
    handle_ledger,
    handle_observatory_week,
    handle_platform_stats,
    handle_presence,
    handle_protocols,
    handle_routine,
    handle_session,
    handle_source_freshness,
    handle_supplements,
    handle_survival,
    handle_tools_baseline,
    handle_vice_streaks,
    handle_what_changed,
)
from web.site_api_diary import handle_diary_shelf  # #1846 — the consent-gated diary shelf (/story/diary/)
from web.site_api_edition import handle_edition  # #4582 — the front page's one composed document
from web.site_api_fingerprint import handle_fingerprint, handle_wall  # #1379 — the Daily Fingerprint + the Wall

# P1.1 Phase B step 3 (2026-05-26): status + pulse handlers extracted.
# #1240: intelligence-adjacent domain handlers moved here from site_api_data.
from web.site_api_intelligence import (
    handle_correlations,
    handle_forecast,
    handle_hypotheses,
    handle_inference_receipt,
    handle_intelligence_summary,
    handle_pillar_coupling,
    handle_pulse,
    handle_pulse_history,
    handle_receipts,
    handle_scenarios,
    handle_state_of_matthew,
    handle_status,
    handle_status_summary,
    handle_wrong,
)
from web.site_api_ledger_export import handle_ledger_export  # #5532 — the whole prediction ledger, paged (v9 ledger)

# P1.1 Phase B step 2 (2026-05-26): observatory handlers extracted to sibling module.
from web.site_api_observatory import (
    handle_benchmark_trends,
    handle_deficit_sustainability,
    handle_food_delivery_overview,
    handle_frequent_meals,
    handle_journal_analysis,
    handle_meal_glucose,
    handle_mind_overview,
    handle_nutrition_overview,
    handle_physical_overview,
    handle_protein_sources,
    handle_strength_benchmarks,
    handle_strength_deep_dive,
    handle_training_overview,
    handle_weekly_physical_summary,
    handle_workouts,
)
from web.site_api_pairs import handle_pairs  # #5532 — precomputed pair statistics for the v9 data room (ADR-105)
from web.site_api_platform_forecasts import handle_platform_forecasts  # #6170 — rules-based platform forecasts (empty while dark)
from web.site_api_reader_call import handle_reader_call  # #6088 — a reader's call beside a coach's open call (DARK)

# P1.1 Phase B step 5 (2026-05-26): vitals cluster extracted.
from web.site_api_reading import (
    handle_constellation,
    handle_horizons,
    handle_reading_overview,
    handle_reading_shelf,
)
from web.site_api_series import handle_series  # #5532 — one metric, every day, with presence/gap flags (v9 data room)

# P1.1 Phase B step 4 (2026-05-26): social cluster extracted to sibling module.
from web.site_api_social import (
    _handle_board_question,
    _handle_challenge_checkin,
    _handle_challenge_follow,
    _handle_challenge_vote,
    _handle_cohort_submit,
    _handle_experiment_detail,
    _handle_experiment_follow,
    _handle_experiment_suggest,
    _handle_experiment_vote,
    _handle_morning_note,
    _handle_nudge,
    _handle_page_feedback,
    _handle_predict_week,
    _handle_replicate_certify,
    _handle_ritual_log,
    _handle_social_context,
    _handle_submit_finding,
    _handle_verify_subscriber,
    handle_broadcast,
    handle_challenge_catalog,
    handle_challenges,
    handle_cohort_strip,
    handle_current_challenge,
    handle_experiment_library,
    handle_ladder_counts,
    handle_membrane,
    handle_morning_note_read,
    handle_predict_week_tally,
    handle_subscriber_count,
)

# #1240: vitals-adjacent domain handlers moved here from site_api_data.
from web.site_api_vitals import (
    handle_achievements,
    handle_character,
    handle_character_config,
    handle_character_receipt,
    handle_character_stats,
    handle_circadian,
    handle_genome_risks,
    handle_glucose,
    handle_journey,
    handle_journey_timeline,
    handle_journey_waveform,
    handle_labs,
    handle_phenoage,
    handle_sleep_correlations,
    handle_sleep_detail,
    handle_snapshot,
    handle_timeline,
    handle_vitals,
    handle_weight_progress,
)
from web.site_api_vitals_depth import handle_vitals_depth  # #421 — VO2max arc, walking HR, fitness age

# ── Endpoint handlers ───────────────────────────────────────

# ── BS-11: Timeline data ────────────────────────────────────────

# ── Sprint 9: Supplements + Habits public endpoints ─────────────

# ── WEB-CE: Correlation data ────────────────────────────────────

# ── BS-BM2: Genome risk data ────────────────────────────────────

# ── WR-24: Subscriber verification ──────────────────────────────────────────


# ── S2-T2-2: Board Ask ────────────────────────────────────────────────────────

# (The board persona definitions moved to site_api_ai_lambda's COACH_ROSTER —
#  /api/board_ask is served by the separate AI lambda; the old duplicate cast
#  here was dead code carrying retired wire IDs. Removed 2026-07-03, #373.)

BOARD_RATE_LIMIT = 5  # per IP per hour
# ── Ask the Platform (AI Q&A) ─────────────────────────────────────


# ── ARCH-03: Achievements endpoint ──────────────────────────

# ── ARCH-02: Snapshot endpoint ──────────────────────────────

# P1.1 Phase B step 7 follow-up (2026-05-26): NUDGE_CATEGORIES, NUDGE_LABELS,
# FINDING_RATE_LIMIT moved with their handlers to site_api_social.py (CI lint
# caught the orphan references).


# ── EL-2: Experiment Library endpoint ───────────────────────

# ── EL-3/4: Experiment Vote POST handler ────────────────────

# ── EL-F1: Per-experiment follow (email interest) ─────────

# ── EL-F2: Single experiment detail endpoint ────────────────

# ── Router ──────────────────────────────────────────────────

# P1.1 Phase B step 7 (2026-05-26): removed dead code in this section:
#   • _load_s3_json — moved to site_api_common.py (handle_protocols + handle_domains
#     now import it from there via site_api_data.py)
#   • handle_ai_analysis stub — the live handler is inline in lambda_handler
#     below (/api/ai_analysis takes ?expert= query param so it never went
#     through the ROUTES table). The stub returned None on direct call, which
#     ROUTES handled by sending None responses — kept the inline block, removed
#     the misleading function.


# ── Phase 1: Changes-Since endpoint ─────────────────────────────
# ── Phase 1: Observatory Week endpoint ─────────────────────────
# ── Benchmark trends endpoint ─────────────────────────────────
# ── Meal responses endpoint ───────────────────────────────────
# ── Experiment suggestion POST handler ────────────────────────
def handle_vacation_fund() -> dict:
    """GET /api/vacation_fund — workout miles since experiment start → USD fund.
    Read-only; delegates the math to the shared vacation_fund layer module."""
    try:
        from content.vacation_fund import compute_vacation_fund

        payload = compute_vacation_fund()
        # PRE-START (#948, the #939 contract): a staged FUTURE genesis inverts the
        # window (start_date 2026-07-12 > end_date 2026-07-11, day_count floored
        # to 1). The fund starts counting at genesis — serve the honest zero-window
        # (start_date = genesis stands as "counting begins", end_date/day_count go
        # to the not-yet state, no per-week pace off a week that doesn't exist).
        # Inert (pre_start=False, nothing else changes) once genesis <= today.
        _pre = pre_start_meta()
        payload["pre_start"] = bool(_pre)
        if _pre:
            payload.update(_pre)
            payload["end_date"] = None
            payload["day_count"] = 0
            payload["pace"] = {"miles_per_week": None, "projected_usd_1yr": None}
        return _ok(payload, cache_seconds=900)
    except Exception as e:
        logger.error(f"[site_api] /api/vacation_fund failed: {e}")
        return _error(500, "vacation fund unavailable")


def handle_methods() -> dict:
    """GET /api/methods — the auto-generated statistics registry (#544, ADR-105).

    Pure and deterministic: no DB/S3 reads, just the in-code registry (formula, window,
    limitations, source module) that also renders the public /method/registry/ page —
    same source, two surfaces. Long cache TTL since the registry only changes on deploy.
    """
    try:
        from experiment.methods_registry import list_categories, list_stats

        return _ok(
            {
                "stats": list_stats(),
                "categories": list_categories(),
            },
            cache_seconds=3600,
        )
    except Exception as e:
        logger.error(f"[site_api] /api/methods failed: {e}")
        return _error(500, "methods registry unavailable")


ROUTES = {
    "/api/vitals": handle_vitals,
    # #421 (VIT-02/03/04, PHY-06): vitals-depth arc metrics — VO2max trend, walking HR, fitness age
    "/api/vitals_depth": handle_vitals_depth,
    # RQA-06/07 (#414): two computed views ported from the private MCP tools to the data door
    "/api/autonomic_balance": handle_autonomic_balance,
    "/api/zone2": handle_zone2_breakdown,
    "/api/reading_shelf": handle_reading_shelf,  # Mind pillar (ADR-097) — public shelf
    "/api/reading_overview": handle_reading_overview,  # Mind pillar — wheel + stats + cockpit line
    "/api/horizons": handle_horizons,  # Horizons (#1707, epic #1686 S3) — coach-curated picks + grounded retrospectives
    "/api/constellation": handle_constellation,  # Mind pillar (Phase E) — the idea-graph signature
    "/api/journey": handle_journey,
    "/api/vacation_fund": handle_vacation_fund,
    "/api/content_cadence": handle_content_cadence,  # #1972 — chronicle/podcast next-installment line
    "/api/edition": None,  # #4582: the front page's one document — composed in _dispatch_route below
    "/api/owner_words": handle_owner_words,  # #4584: his own words (chat + email), verbatim; what /api/edition's his_words reads first
    "/api/methods": handle_methods,  # #544: the auto-generated statistics registry (ADR-105)
    "/api/character": handle_character,
    # #1379: the Daily Fingerprint (dateless = today; ?date=YYYY-MM-DD handled inline below) + the Wall (all-attempts field)
    "/api/fingerprint": handle_fingerprint,
    "/api/wall": handle_wall,
    "/api/character_receipt": handle_character_receipt,  # #1373: progression receipts (dateless = latest; ?date/&verify below)
    "/api/status": handle_status,
    "/api/status/summary": handle_status_summary,
    # BS-07: new public endpoints
    "/api/weight_progress": handle_weight_progress,
    "/api/cycle_compare": handle_cycle_compare,
    "/api/inference_receipt": handle_inference_receipt,
    "/api/receipts": handle_receipts,  # #1397 the Glass Engine — the budget envelope
    "/api/wrong": handle_wrong,
    "/api/survival": handle_survival,
    "/api/character_config": handle_character_config,  # the sheet's "how the engine works" contract (P1.2)
    "/api/character_stats": handle_character_stats,
    "/api/habit_streaks": handle_habit_streaks,
    "/api/experiments": handle_experiments,
    "/api/current_challenge": handle_current_challenge,
    # Sprint 4: BS-11, WEB-CE, BS-BM2
    "/api/timeline": handle_timeline,
    "/api/correlations": handle_correlations,
    "/api/what_changed": handle_what_changed,  # SS-08 monthly "what changed"
    "/api/pillar_coupling": handle_pillar_coupling,  # #590 constellation edge weights
    "/api/genome_risks": handle_genome_risks,
    # Sprint 9: new public endpoints
    "/api/supplements": handle_supplements,
    # #1066: the prescribed training block for the cockpit levers (counts-only projection)
    "/api/routine": handle_routine,
    # E3 (#4182, owner ruling 2026-09-26 option a): today's session as it will be lifted — names, sets × reps, the load in lb
    "/api/session": handle_session,
    "/api/habits": handle_habits,
    "/api/vice_streaks": handle_vice_streaks,
    "/api/fulfillment_ritual": handle_fulfillment_ritual,  # #769 (ADR-124): C-floor aggregate-only publish surface
    "/api/fulfillment_index": handle_fulfillment_index,  # #1404: asymmetric-channel fulfillment index (passive baseline, journal adds resolution only)
    "/api/character_calibration": handle_character_calibration,  # #1409: felt-reality calibration ledger (aggregates only)
    "/api/journey_timeline": handle_journey_timeline,
    "/api/journey_waveform": handle_journey_waveform,
    # The Social Membrane — /story/broadcast/ feed (#1672, epic #1668): cleared,
    # human-origin ingested posts (facade cards). Read-only; membrane filter in
    # site_api_social._is_broadcast_visible (S2 origin + S5 sensitivity seam).
    "/api/broadcast": handle_broadcast,
    # The bidirectional membrane dashboard (#1679, epic #1668 S11): what I said
    # (BROADCAST_ORIGIN# ledger) → where it went → what came back (the SAME
    # _membrane_visible_rows gate the feed above reads). Read-only, aggregate +
    # provenance only; no engagement metrics, no held-post counts.
    "/api/membrane": handle_membrane,
    # The Engagement Ladder (#1393, epic #1366): public rung counts + provenance.
    # Read-only; the reader's OWN rung is computed client-side from the subscriber
    # token + localStorage (engagement_ladder.js). POST /api/replicate_certify (the
    # self-cert) is in _SIMPLE_ROUTES below.
    "/api/ladder_counts": handle_ladder_counts,
    # Sprint 11: glucose + sleep intelligence pages
    "/api/glucose": handle_glucose,
    "/api/sleep_correlations": handle_sleep_correlations,
    "/api/sleep_detail": handle_sleep_detail,
    # Elite review (2026-06-15): surface two compute outputs that were stored
    # daily but never exposed — circadian-compliance score.
    # ( /api/sleep_reconciliation RETIRED #487/ADR-113 — dead merge + stale date, no consumers )
    "/api/circadian": handle_circadian,
    "/api/forecast": handle_forecast,
    "/api/scenarios": handle_scenarios,
    "/api/state_of_matthew": handle_state_of_matthew,  # #552 weekly model brief
    # ARCH-03: Achievement badges
    "/api/achievements": handle_achievements,
    # ARCH-02: Combined snapshot — single-call summary for pages that need vitals + journey + character
    "/api/snapshot": handle_snapshot,
    # WR-24 + S2-T2-2: handled specially in lambda_handler (POST routes)
    "/api/verify_subscriber": None,
    "/api/board_ask": None,
    "/api/submit_finding": None,  # NEW-1: POST handler in lambda_handler
    "/api/page_feedback": None,  # #4182: POST handler in _SIMPLE_ROUTES
    "/api/morning_note": None,  # #4189: GET read + POST owner write in _SIMPLE_ROUTES
    "/api/brief_response": None,  # #6175: GET confirmation page (no write) + POST the owner's answer, in _SIMPLE_ROUTES
    # #5532 (epic #5529): the four v9 reads — query-string routes, so each is a GET entry in _SIMPLE_ROUTES below.
    "/api/series": None,  # one metric's daily series with presence/gap flags
    "/api/ledger_export": None,  # the whole prediction ledger, paged, with the grader's flags and corrections
    "/api/reader_call": None,  # #6088: GET tally + token / POST a reader's tap — 404 while the switch is off (DARK)
    "/api/platform_forecasts": None,  # #6170: the rules-based platform forecasts — an empty list while the stream is dark
    "/api/chapters": None,  # every program week since genesis: published | held | skipped | pending
    "/api/coach_brief": None,  # owner ruling 2026-11-09 (third, E): the public-safe coaching brief — 404 while dark
    "/api/coach_room_words": None,  # owner ruling 2026-11-09 (third, D): approved historical coach words (CR2) — 404 while dark
    "/api/pairs": None,  # precomputed pair statistics (Pearson, Spearman, n_eff, Fisher CI, BH-FDR) for the data room
    # EL-2: Experiment library (GET) + EL-3: Experiment vote (POST)
    "/api/experiment_library": handle_experiment_library,
    "/api/experiment_vote": None,  # POST handler in lambda_handler
    "/api/experiment_follow": None,  # EL-F1: POST handler in lambda_handler
    "/api/experiment_detail": None,  # EL-F2: GET with query params
    # DATA-DRIVEN: S3 config + DynamoDB source-of-truth endpoints
    "/api/protocols": handle_protocols,
    "/api/challenges": handle_challenges,
    "/api/challenge_catalog": handle_challenge_catalog,
    "/api/challenge_vote": None,  # POST handler in lambda_handler
    "/api/challenge_follow": None,  # POST handler in lambda_handler
    "/api/challenge_checkin": None,  # POST handler in lambda_handler
    # #1394 (epic #1366): The Cohort Strip — anonymous weekly distribution (GET, aggregate-only,
    # k-anonymity n≥5 hard gate inside the handler). Submission is /api/cohort_submit (POST, below).
    "/api/cohort_strip": handle_cohort_strip,
    "/api/domains": handle_domains,
    "/api/habit_registry": handle_habit_registry,
    # PULSE-A4: Daily pulse endpoint
    "/api/pulse": handle_pulse,
    "/api/pulse_history": handle_pulse_history,
    # Subscriber count social proof (read-only) — must NOT match /api/subscribe* CloudFront pattern
    "/api/sub_count": handle_subscriber_count,
    # Observatory pages
    "/api/nutrition_overview": handle_nutrition_overview,
    "/api/deficit_sustainability": handle_deficit_sustainability,  # RQA-05
    "/api/training_overview": handle_training_overview,
    "/api/workouts": handle_workouts,
    "/api/mind_overview": handle_mind_overview,
    "/api/physical_overview": handle_physical_overview,
    "/api/journal_analysis": handle_journal_analysis,
    "/api/ai_analysis": None,  # GET with ?expert= query param, handled in lambda_handler
    "/api/coach_analysis": None,  # GET with ?domain= query param, handled in lambda_handler (Coach Intelligence)
    "/api/weekly_priority": None,  # GET — integrator synthesis, handled in lambda_handler
    "/api/month_rollup": handle_month_rollup,  # #1115 — integrator month rollup (trailing ~4 weeks)
    "/api/experiment_synthesis": handle_experiment_synthesis,  # C-1 — cross-week experiment arc
    "/api/recap": handle_recap,  # Phase 3 — Elena's "previously on" cold-open
    # BL-03: The Ledger / Snake Fund
    "/api/ledger": handle_ledger,
    # BL-04: Field Notes
    "/api/field_notes": None,  # GET with optional ?week= query param, handled in lambda_handler
    # BL-02: Bloodwork/Labs
    "/api/labs": handle_labs,
    "/api/phenoage": handle_phenoage,  # Levine PhenoAge, markers only — no figure of his own (owner ruling 2026-11-14)
    "/api/frequent_meals": handle_frequent_meals,
    "/api/protein_sources": handle_protein_sources,
    "/api/weekly_physical_summary": handle_weekly_physical_summary,
    "/api/strength_deep_dive": handle_strength_deep_dive,
    "/api/food_delivery_overview": handle_food_delivery_overview,
    "/api/meal_glucose": handle_meal_glucose,
    "/api/strength_benchmarks": handle_strength_benchmarks,
    # Benchmark trends (stub endpoint); /api/meal_responses retired (#2327 — dead
    # partition with no writer; the glucose door reads /api/meal_glucose)
    "/api/benchmark_trends": handle_benchmark_trends,
    # Tools page: baseline vs current comparison
    "/api/tools_baseline": handle_tools_baseline,
    # Platform stats: single source of truth for all site pages
    "/api/platform_stats": handle_platform_stats,
    # Live pipeline status: per-source freshness (fresh/stale/paused)
    "/api/source_freshness": handle_source_freshness,
    # #735 (/verify/ page): Whoop vs Apple Watch cross-device RHR agreement (#4976: was Garmin)
    "/api/device_agreement": handle_device_agreement,
    # #406: real intra-day ingestion write times for the cockpit sync strip
    "/api/last_sync": handle_last_sync,
    # Presence / quiet-stretch: is Matthew actively logging or has he gone quiet
    "/api/presence": handle_presence,
    # Discoveries page: active hypotheses + inner life + AI findings
    "/api/discoveries": handle_discoveries,
    # Experiment suggestion (POST)
    "/api/experiment_suggest": None,  # POST handler in lambda_handler
    # Phase 1: Reader engagement
    "/api/changes-since": None,  # GET with ?ts= query param
    "/api/observatory_week": None,  # GET with ?domain= query param
    # Coaching Dashboard
    "/api/coaching-dashboard": None,  # GET — assembled coaching dashboard data
    # Prediction Ledger + Coach Timeline
    "/api/calls": None,  # #4586: every settled, checkable coach call (GET, optional ?id=) — a page per call
    "/api/coach_moves": None,  # #4648: one day's coach lines (GET, ?date=YYYY-MM-DD) — what the day page reads
    "/api/predictions": None,  # GET with ?status=&coach_id=&limit= query params
    "/api/coach_timeline": None,  # GET with ?coach_id= query param
}


_COLD_START = True


# ═══════════════════════════════════════════════════════════════════════════
# Phase 4.5 SCOPED (2026-05-16): router dispatch table
# ═══════════════════════════════════════════════════════════════════════════
# Replaces 14 sequential `if path == "..."` / method-check / delegate branches
# in lambda_handler with a single dict lookup. Each entry is:
#   path → (allowed_methods, handler_fn)
# where allowed_methods is a set (or None for "any method").
#
# Only "simple delegate" routes are captured here. Complex routes (those that
# inline query-param logic, multi-step DDB queries, or branch on event shape)
# stay inline in lambda_handler. Full router-with-handler-extraction is the
# multi-week P4.5 work; this is the scoped subset that pays for itself today.


def _route_predict_week(event):
    """GET → read-only tallies; POST → record a prediction (one handler, two verbs)."""
    method = ((event.get("requestContext", {}).get("http", {}) or {}).get("method") or event.get("httpMethod") or "GET").upper()
    return _handle_predict_week(event) if method == "POST" else handle_predict_week_tally(event)


def _route_morning_note(event):
    """#4189: GET → the served note (Tier 1 by the owner's ruling); POST → the owner's write (one path, two verbs)."""
    method = ((event.get("requestContext", {}).get("http", {}) or {}).get("method") or event.get("httpMethod") or "GET").upper()
    return _handle_morning_note(event) if method == "POST" else handle_morning_note_read(event)


# #5584: the ROUTES entries that also take an optional day window (web/day_window.py). The
# paths are already registered in ROUTES above — this table adds no route, only the qs hand-off.
_DAY_WINDOW_ROUTES = {
    "/api/workouts": handle_workouts,
    "/api/sleep_detail": handle_sleep_detail,
    "/api/nutrition_overview": handle_nutrition_overview,
}

_SIMPLE_ROUTES = {
    "/api/verify_subscriber": ({"GET", "OPTIONS"}, _handle_verify_subscriber),
    "/api/nudge": ({"POST"}, _handle_nudge),
    "/api/submit_finding": ({"POST"}, _handle_submit_finding),
    "/api/experiment_vote": ({"POST"}, _handle_experiment_vote),
    "/api/experiment_follow": ({"POST"}, _handle_experiment_follow),
    "/api/experiment_suggest": ({"POST"}, _handle_experiment_suggest),
    "/api/challenge_checkin": ({"POST"}, _handle_challenge_checkin),
    "/api/cohort_submit": ({"POST"}, _handle_cohort_submit),  # #1394: one-tap weekly cohort single-number
    "/api/ritual_log": ({"GET", "OPTIONS"}, _handle_ritual_log),  # #769 (ADR-124): one-tap evening ritual
    "/api/challenge_vote": ({"POST"}, _handle_challenge_vote),
    "/api/challenge_follow": ({"POST"}, _handle_challenge_follow),
    "/api/experiment_detail": (None, _handle_experiment_detail),
    # Contextual social embeds (#1674, epic #1668 S6): the broadcast membrane
    # (_membrane_visible_rows) narrowed to a coach route via ?route=training|mind.
    "/api/social_context": ({"GET", "OPTIONS"}, _handle_social_context),
    "/api/predict_week": ({"GET", "POST"}, _route_predict_week),
    "/api/board_question": ({"POST"}, _handle_board_question),
    "/api/replicate_certify": ({"POST"}, _handle_replicate_certify),  # #1393 — Replicator self-cert
    "/api/page_feedback": ({"POST"}, _handle_page_feedback),  # #4182 — the two-question reader door
    "/api/brief_response": ({"GET", "POST"}, handle_brief_response),  # #6175 — GET confirmation page (no write) / POST the answer
    "/api/morning_note": ({"GET", "POST"}, _route_morning_note),  # #4189 — the morning note: GET served / POST owner write
    # #5532: the v9 reads (read-only, query-string GETs; privacy through field_tiers + the dossier filter)
    "/api/series": ({"GET"}, handle_series),
    "/api/ledger_export": ({"GET"}, handle_ledger_export),
    "/api/reader_call": ({"GET", "POST"}, handle_reader_call),  # #6088: reader_call_rules.READER_CALL_LIVE, committed off
    "/api/platform_forecasts": ({"GET"}, handle_platform_forecasts),  # #6170: read-only; empty while STREAM_LIVE is off
    "/api/chapters": ({"GET"}, handle_chapters),
    "/api/pairs": ({"GET"}, handle_pairs),
    "/api/coach_brief": ({"GET"}, handle_coach_brief),  # 2026-11-09 E: query-string GET (?coach=<id>); 404 while dark
    "/api/coach_room_words": ({"GET"}, handle_coach_room_words),  # 2026-11-09 D: ?coach=<id>; 404 while CR2 is dark
}


# ═══════════════════════════════════════════════════════════════════════════
# #2876: the single dispatch exit point
# ═══════════════════════════════════════════════════════════════════════════
# `_dispatch_route` resolves path+method to a response dict (or `None` for "no
# route matched" — the caller renders that as 404). It is the ONLY place in this
# module that decides which handler answers a request: every route table
# (`ROUTES`, `_SIMPLE_ROUTES`) and every inline `if path == "..."` branch lives
# inside this one function.
#
# The load-bearing property (#2876, out of #2819): this function must NEVER call
# `_emit_route_log` itself, or otherwise short-circuit past its caller.
# `lambda_handler` calls it exactly once and unconditionally emits the route
# metric on whatever comes back — a dict, `None`, or a propagated exception.
# That makes "does this route get measured" a structural fact of the call graph
# instead of something every branch has to remember to do. Before this refactor,
# 27 branches here (plus all of `_SIMPLE_ROUTES`) `return`ed straight out of
# `lambda_handler` and skipped the metric entirely — a fast route and a route
# that was never called looked identical: no datapoint either way.
# `tests/test_route_metric_coverage_2876.py` is the derivation guard: it parses
# every route literal this function dispatches on and asserts none of them can
# answer without returning through here.
def _serve_position_summary(entry: dict, table, item: dict, blurb: str) -> None:
    """The dashboard's ``position_summary`` (owner rulings 2026-11-03): the publication gate decides FIRST — a withheld
    read serves "" + the neutral reason and is never re-published by a correction-freshness summary; only a
    publishable read is then judged against later grade corrections (as-of + derived_from served)."""
    if narrative_publication.is_withheld(item):
        _np_slot(entry, item, "position_summary", blurb)
    else:
        _cd_fresh.judge_into(entry, table, item, blurb)


def _cd_latest_reads(table, coach_pk: str) -> list:
    """The dashboard card's coach read: the coach's newest ``OUTPUT#`` row (ADR-058: pilot rows hidden).

    #6395 stage 1 (built dark, owner ruling 2026-12-12): once ``coach.narrative_stop.repointed()`` is live — set with the
    narrative stop — it is the coach's newest WEEKLY PUBLIC BRIEF instead, laid onto the same fields
    (``narrative_stop.as_read``: its reading, dates, no calls), read through this table's publication chokepoint. The
    card's own guards (the public blurb, the publication slot, correction freshness) then run on it unchanged."""
    from coach import narrative_stop

    if narrative_stop.repointed():
        read = narrative_stop.latest_read(table, coach_pk.removeprefix("COACH#"), gated=True)
        return [read] if read else []
    resp = table.query(
        **with_phase_filter(
            {  # ADR-058: hide pilot coach outputs
                "KeyConditionExpression": Key("pk").eq(coach_pk) & Key("sk").begins_with("OUTPUT#"),
                "ScanIndexForward": False,
                "Limit": 1,
            }
        )
    )
    items = resp.get("Items", [])
    brief = narrative_stop.stand_in(table, coach_pk.removeprefix("COACH#"), items[0] if items else None, gated=True)  # #6748
    return [brief] if brief else items


def _dispatch_route(event, path, method):
    """Resolve `path`/`method` to a response dict, or `None` if unmatched.

    Exceptions propagate to the caller (`lambda_handler`) — do not catch and
    emit here; that would recreate the per-branch bypass this function exists
    to remove.
    """
    # Phase 4.5 SCOPED (2026-05-16): single dispatch for 11 simple delegate
    # routes. The complex inline routes (correlations, changes_since, etc.)
    # remain below — they include query-param parsing or multi-step logic.
    _route_entry = _SIMPLE_ROUTES.get(path)
    if _route_entry:
        _allowed_methods, _handler_fn = _route_entry
        if _allowed_methods is not None and method not in _allowed_methods:
            return _error(405, f"Method not allowed; use {'/'.join(sorted(_allowed_methods))}")
        return _handler_fn(event)

    # HP-06: Correlations with optional ?featured=true&limit=N
    if path == "/api/correlations":
        return handle_correlations(event)

    # PB-08 / #8: Intelligence-page data feeds (Decision: public, read-only,
    # filters private hypotheses, evidence rules enforced inside the handlers).
    if path == "/api/hypotheses" and method == "GET":
        return handle_hypotheses()
    if path == "/api/intelligence_summary" and method == "GET":
        return handle_intelligence_summary()

    # Phase 1: Changes-since (GET with query params)
    if path == "/api/changes-since":
        return handle_changes_since(event.get("queryStringParameters") or {})

    # Time scrubber (2026-06-13): /api/character?date=YYYY-MM-DD — any past
    # morning's sheet. Dateless requests fall through to the ROUTES default.
    if path == "/api/character" and (event.get("queryStringParameters") or {}).get("date"):
        return handle_character(date=event["queryStringParameters"]["date"].strip())

    # #1373: progression-receipt drill-down — ?date=YYYY-MM-DD picks the day,
    # &verify=1 replays it against the live engine+config. Param-less requests
    # fall through to the ROUTES default (latest current-cycle receipt).
    if path == "/api/character_receipt":
        _qs = event.get("queryStringParameters") or {}
        if _qs.get("date") or _qs.get("verify"):
            return handle_character_receipt(
                date=(_qs.get("date") or "").strip() or None,
                verify=str(_qs.get("verify") or "").lower() in ("1", "true"),
            )

    # Phase 4 historical window (2026-06-29): /api/vitals?date=YYYY-MM-DD — the
    # cockpit as of a past date. Dateless requests fall through to the ROUTES default.
    if path == "/api/vitals" and (event.get("queryStringParameters") or {}).get("date"):
        return handle_vitals(date=event["queryStringParameters"]["date"].strip())

    # #1379: /api/fingerprint?date=YYYY-MM-DD — a past day's mark. Dateless falls
    # through to the ROUTES default (today's fingerprint).
    if path == "/api/fingerprint" and (event.get("queryStringParameters") or {}).get("date"):
        return handle_fingerprint(date=event["queryStringParameters"]["date"].strip())

    # #5584: the Day pages' window — ?date=YYYY-MM-DD or ?from=&to= on three read routes
    # (contract: web/day_window.py). A request with none of the three keys falls through to
    # the ROUTES default, which serves the trailing window exactly as before.
    if path in _DAY_WINDOW_ROUTES and method == "GET" and day_window.requested(event.get("queryStringParameters")):
        return _DAY_WINDOW_ROUTES[path](event.get("queryStringParameters"))

    # Phase 1: Observatory week (GET with query params)
    if path == "/api/observatory_week":
        return handle_observatory_week(event.get("queryStringParameters") or {})

    # #399: Agents Showcase — roster + dated weekly Agent Activity feed, sourced
    # purely from existing watchdog artifacts (coherence-log/, ai-canary-log/,
    # remediation-log/). Read-only, content-filtered. Optional ?week=YYYY-MM-DD.
    if path == "/api/agent_activity":
        return handle_agent_activity(event)

    # BL-04: Field Notes (GET with optional ?week= query param)
    if path == "/api/field_notes":
        return handle_field_notes(event)
    # #1569: logged decisions carrying a verbatim note (the widened Third Wall).
    if path == "/api/decisions":
        return handle_decisions(event)
    # #1574: coach reactions to Video Diary entries — the lab-notes Third Wall,
    # polarity inverted (the coach reacts to the human). Optional ?date=, ?limit=.
    if path == "/api/diary_reactions":
        return handle_diary_reactions(event)
    # #1846: the consent-gated diary shelf on /story — one card per entry Matthew
    # cleared, carrying only the lines he marked. Unconsented entries are invisible
    # (counted in `withheld`, never rendered as a redacted row).
    if path == "/api/diary_shelf":
        return handle_diary_shelf(event)
    # #1568 (ADR-142): consent-per-line verbatim journal pull-quotes — "from the
    # journal, in his words". Only explicitly-marked lines; honest-empty otherwise.
    if path == "/api/journal_quotes":
        return handle_journal_quotes(event)
    if path == "/api/ai_analysis":
        return handle_ai_analysis(event)
    if path == "/api/coach_analysis":
        return handle_coach_analysis(event)
    # CC-01/02/10: Coaches-as-Characters roster + My Team + per-coach page (shaped-empty 200s)
    if path == "/api/coaches":
        return handle_coaches(event)
    if path == "/api/coach_team":
        return handle_coach_team(event)
    # #1386: the Dispute Docket — standing coach disagreements with frozen
    # stakes; open positions + resolved history (losses never buried).
    if path == "/api/coach_docket":
        return handle_coach_docket(event)
    if path == "/api/calls":
        return handle_calls(event)
    if path == "/api/coach_moves":
        return handle_coach_moves(event)
    if path == "/api/panel_ledger":
        return handle_panel_ledger(event)
    if path.startswith("/api/coach/"):
        return handle_coach(event)
    # #4582: the front page's ONE document, composed in-process from the routes this
    # function dispatches (never an HTTP call to itself) under one Pacific as_of.
    #
    # #4607: every read the edition makes carries `composed_for` — a top-level event key a
    # Function-URL request cannot set (only headers, query string and body are the caller's),
    # so a route may leave out work the front page never reads without growing a public knob.
    if path == "/api/edition" and method == "GET":
        _ed_event = {"headers": {}, "composed_for": "edition"}
        return handle_edition(lambda p, qs: _dispatch_route({**_ed_event, "rawPath": p, "queryStringParameters": qs}, p, "GET"))
    if path == "/api/coaching-dashboard":
        try:
            # Registry-derived (coaching-team v2). The retired training seat stays
            # renderable for history; live iteration below keys off whatever this dict
            # carries, so the registry decides the roster.
            #
            # #2757: title/color used to be re-typed per coach here (a THIRD hand-typed
            # copy alongside site_api_coach_narrative.py and coach_observatory_renderer.py
            # — all three had already drifted apart, e.g. nutrition_coach '#10b981' here
            # vs the registry's '#22c55e'). display_map() already carries title/color, so
            # only `observatory_link` is still hand-typed — it is a ROUTING fact (which
            # page a domain's card links to), not a persona-identity fact, so it stays a
            # small local map rather than moving into the persona registry.
            from coach import audience_guard  # #2972 — the public-audience frame for the blurb slot
            from coach.persona_registry import display_map as _registry_display_map

            _cd_observatory_link = {
                "sleep": "/sleep/",
                "nutrition": "/nutrition/",
                "mind": "/mind/",
                "physical": "/physical/",
                "glucose": "/glucose/",
                "labs": "/labs/",
                "explorer": "/explorer/",
            }
            _cd_names = _registry_display_map(include=("operational",))
            # #4217: which coaches are ABSENT right now — a dark domain instrument, decided by
            # the SAME liveness /api/source_freshness serves (health.instrument_presence). An
            # absent coach's slot carries {absent, reason, instrument} and NO prose: no
            # position summary, no open ask, no prediction. Fail-open with a logged warning —
            # the renderer keeps its own darkCoaches guard (defence in depth, PairContract).
            from health import instrument_presence as _cd_presence

            try:
                _cd_absent = _cd_presence.absent_coaches(table)
            except Exception as _cd_pe:
                print(f"[WARN] /api/coaching-dashboard instrument presence check failed (fail-open): {_cd_pe}")
                _cd_absent = {}
            _cd_coach_display = {
                short: {
                    "coach_id": short,
                    "name": _cd_names[f"{short}_coach"]["name"],
                    "initials": _cd_names[f"{short}_coach"]["initials"],
                    "title": _cd_names[f"{short}_coach"]["title"],
                    "color": _cd_names[f"{short}_coach"]["color"],
                    "observatory_link": link,
                }
                for short, link in _cd_observatory_link.items()
                if f"{short}_coach" in _cd_names
            }
            _cd_coach_id_map = {
                "sleep": "sleep_coach",
                "nutrition": "nutrition_coach",
                "training": "training_coach",
                "mind": "mind_coach",
                "physical": "physical_coach",
                "glucose": "glucose_coach",
                "labs": "labs_coach",
                "explorer": "explorer_coach",
            }

            # 1. Weekly priority from integrator
            # #1986: the dashboard's weekly-call byline is the registry's board lead —
            # the same character the roster one tab away bills as lead.
            _cd_lead_name, _cd_lead_title = _lead_byline()
            # #3252: `as_of_day_n` is not decoration here — it is the ONLY machine-checkable
            # anchor on the board's most prominent block. The integrator's call makes explicit
            # RELATIVE-TIME claims in its prose ("he's been eleven days into the cycle…"), and
            # until now this dict carried `generated_at` and nothing else, so no check anywhere
            # could compare the sentence's day against the day it was written for. The seven
            # coach cards below have carried `analysis_as_of_day_n` since 2026-08-27; the block
            # a reader meets FIRST had no anchor at all. None = UNKNOWN (renders nothing).
            _cd_priority = {
                "text": None,
                "coach_name": _cd_lead_name,
                "coach_title": _cd_lead_title,
                "generated_at": None,
                "as_of_day_n": None,
                # #4185 / #4163: the last data day the weekly call was written from — the
                # door labels a weekly read as weekly instead of serving it as current.
                "data_through": None,
            }
            # #4607: the edition reads `moves` and `coaches` and nothing else. Composed for it
            # (`composed_for`, an event key a Function-URL caller cannot set), the three
            # blocks it never reads — this weekly call, the lead's daily read and the
            # regeneration-pause flag — are NOT READ and served `null`, never an empty value.
            _cd_for_edition = event.get("composed_for") == "edition"
            try:
                _cd_int = None if _cd_for_edition else _integrator_digest()  # #946: tombstone/phase-guarded
                if _cd_int:
                    _np_slot(_cd_priority, _cd_int, "text", _cd_int.get("analysis", ""))  # owner ruling 2026-11-03
                    _cd_priority["generated_at"] = _cd_int.get("generated_at", "")
                    _cd_priority["as_of_day_n"] = _as_of_day_n(_cd_priority["generated_at"], EXPERIMENT_START)
                    _cd_priority["data_through"] = _cd_int.get("data_through")
            except Exception:
                pass

            # 2. Open actions — every coach's PENDING dossier commitment, roster from
            # the registry-derived `_cd_coach_display`/`_cd_coach_id_map` above (built
            # from persona_registry.display_map, never a hand list).
            #
            # #4187: this used to query a `coach_actions` partition that never carried
            # a single record, so the door's "what should I do" slot always served []
            # while ≥9 commitments sat pending one endpoint over
            # (/api/coach/{id}.dossier.commitments). Reused here via `_dossier_block`
            # — the EXACT function /api/coach/{id} calls (web.site_api_coach) — so
            # this is not a second reader of the COMMITMENT# rows; the privacy pass,
            # corrections/retractions and phase filtering all apply identically.
            #
            # #4607: the edition reads `moves` and `coaches` from this body and never
            # `open_actions`, whose six dossier reads were ~80% of this branch's time
            # (measured 2026-10-04: 761 of 956 ms). Composed for the edition, the asks are
            # NOT READ and the key is served `null` — never `[]`, which would say "no asks".
            _cd_actions = []
            try:
                for _cd_domain, _cd_info in ({} if _cd_for_edition else _cd_coach_display).items():
                    _cd_full_id = _cd_coach_id_map[_cd_domain]
                    if _cd_full_id in _cd_absent:
                        continue  # #4217: an absent coach has no standing ask on the door
                    try:
                        _cd_dossier = _dossier_block(_cd_full_id, commitments_only=True)  # only commitments are read here
                    except Exception:
                        continue  # one coach's dossier failing must not blank the board
                    for _cd_commit in _cd_dossier.get("commitments", []) or []:
                        # #4213: `text` is the commitment's PUBLIC twin (coach_dossier) — a
                        # commitment with none is not an ask a visitor can be shown.
                        if _cd_commit.get("status") != "pending" or not _np_servable(_cd_commit.get("text")):
                            continue
                        _cd_actions.append(
                            {
                                "coach_id": _cd_domain,
                                "coach_name": _cd_info.get("name", ""),
                                "text": _cd_commit.get("text", ""),
                                "asked_on": _cd_commit.get("date"),
                                "due": _cd_commit.get("due_date"),
                                "status": _cd_commit.get("status"),
                                "check": _cd_commit.get("check"),
                                "evidence_link": _cd_commit.get("evidence_link"),
                            }
                        )
                # #4219: the cockpit served a commitment seven days past due as "the one
                # ask" with nothing marking it late — soonest-due-first sorted a stale ask
                # to the top of the door's FIRST screen. `days_overdue` (PT-today minus
                # `due`, the #2506 clock) is additive on every entry; 0 when due today or
                # later, None when `due` is unusable (a lateness this endpoint cannot
                # substantiate is never served as a number). `entry_age.daysOverdue` on the
                # site prefers this served field over its own client-side fallback.
                from common.pacific_time import pacific_today, parse_day_key  # local: this file has no other date import

                _cd_pt_today = parse_day_key(pacific_today())
                for _cd_a in _cd_actions:
                    _cd_due_dt = parse_day_key(_cd_a.get("due"))
                    _cd_a["days_overdue"] = max((_cd_pt_today - _cd_due_dt).days, 0) if (_cd_pt_today and _cd_due_dt) else None
                # Current asks before overdue ones (#4219): an ask past its due date no
                # longer sorts ahead of one that is still current. Within each group,
                # soonest-due first — a commitment with no due date is unscheduled, never
                # treated as sooner than one that has a date. Cap at 10: this slot is the
                # door's FIRST screen, not the full dossier.
                _cd_actions.sort(key=lambda a: (1 if (a.get("days_overdue") or 0) > 0 else 0, a.get("due") is None, a.get("due") or ""))
                _cd_actions = _cd_actions[:10]
            except Exception:
                pass

            # 3. Coach thread summaries + predictions
            _cd_coaches = []
            _cd_predictions = []
            # #3519 (AIQ-8): data_phase used to be a hand-typed constant, so a
            # Day-0 coach whose draft was HELD still shipped "established" — an
            # ADR-104 mislabel. Derived from the SAME shared phase context every
            # other narrative surface grounds on (ai.ai_context, #1086):
            # pre-start genesis -> "pre_start"; inside the cannot-exist-yet
            # window (build_experiment_phase_context's own `early_phase` flag,
            # <=14 days in) -> "early"; otherwise -> "established".
            from ai.ai_context import build_experiment_phase_context as _cd_build_pctx

            _cd_pctx = _cd_build_pctx()
            if _cd_pctx.get("pre_start"):
                _cd_data_phase = "pre_start"
            elif _cd_pctx.get("early_phase"):
                _cd_data_phase = "early"
            else:
                _cd_data_phase = "established"
            for _cd_domain, _cd_info in _cd_coach_display.items():
                _cd_coach_pk = f"COACH#{_cd_coach_id_map[_cd_domain]}"
                coach_entry = dict(_cd_info)
                coach_entry["position_summary"] = ""
                coach_entry["emotional_investment"] = "neutral"
                coach_entry["prediction_count"] = 0
                coach_entry["data_phase"] = _cd_data_phase
                # #1226 (recurrence of #787): stamp each digest read with its OWN
                # as-of date so the "EACH COACH'S READ" cards can't present a stale
                # Day-1 vitals quote tense-free next to a cockpit showing fresh values.
                coach_entry["analysis_generated_at"] = ""
                # 2026-08-27: the DAY-NUMBER half of that stamp. The card's prose can
                # bake an absolute day ("Day 10 as of today") into cacheable text, and a
                # calendar date alone never reconciles it — see site_api_common.as_of_day_n.
                # None (unknown) until an OUTPUT# with a parseable timestamp is found;
                # coachAsOf renders nothing for an unknown day, never a guess.
                coach_entry["analysis_as_of_day_n"] = None
                # #4185: the last data day the read was written from (OUTPUT#.data_through,
                # coach_state_updater). None = the record predates the stamp — unknown.
                coach_entry["analysis_data_through"] = None
                # #4217: the coach's domain instrument on the wire ({source, datatype} or
                # null) — the v7 renderer reads THIS rather than its own table — and the
                # absence verdict. An absent coach's slot stops here: no OUTPUT# read, no
                # prose, no predictions; the reason is the engine's own words.
                coach_entry["instrument"] = _cd_presence.served_instrument(_cd_coach_id_map[_cd_domain])
                coach_entry["absent"] = _cd_coach_id_map[_cd_domain] in _cd_absent
                if coach_entry["absent"]:
                    coach_entry["reason"] = _cd_absent[_cd_coach_id_map[_cd_domain]].get("reason")
                    _cd_coaches.append(coach_entry)
                    continue

                # Latest output for position_summary
                try:
                    _cd_out_items = _cd_latest_reads(table, _cd_coach_pk)  # #6395 stage 1 (dark): the weekly public brief once live
                    if _cd_out_items:
                        _cd_out_item = _decimal_to_float(_cd_out_items[0])
                        # #2972: this slot is served to site VISITORS, so it carries ONLY the
                        # audience-guarded public register (`public_summary`, guarded on the FULL
                        # text before the #1224 word-boundary truncation). `position_summary` is
                        # RETIRED from this read path: the OUTPUT# rows never carried it (it is
                        # written to SOURCE#coach_thread — a different partition, the #2569
                        # reader/writer-mismatch class), so the old chain always fell through to
                        # `observatory_summary`/`content`, both written TO Matthew — the exact
                        # audience_violation the reader-truth oracle flagged. The response key
                        # keeps its historical name; the front-ends drop empty entries honestly.
                        _serve_position_summary(coach_entry, table, _cd_out_item, audience_guard.public_blurb(_cd_out_item))
                        coach_entry["emotional_investment"] = _cd_out_item.get("emotional_investment", "neutral")
                        # #1226: as-of date for the digest card kicker. Prefer the
                        # OUTPUT# record's ISO timestamp (matches the observatory
                        # renderer + the #787 by-coach surface, coachAsOf); fall back
                        # to the date embedded in the sk (OUTPUT#{YYYY-MM-DD}#{type}).
                        _cd_asof = _cd_out_item.get("created_at") or _cd_out_item.get("generated_at") or ""
                        if not _cd_asof:
                            _cd_sk_parts = _cd_out_item.get("sk", "").split("#")
                            if len(_cd_sk_parts) >= 2 and _cd_sk_parts[1]:
                                _cd_asof = _cd_sk_parts[1]
                        coach_entry["analysis_generated_at"] = _cd_asof
                        coach_entry["analysis_as_of_day_n"] = _as_of_day_n(_cd_asof, EXPERIMENT_START)
                        coach_entry["analysis_data_through"] = _cd_out_item.get("data_through")
                        # #2575: the cockpit's reading AT PUBLICATION, frozen with the
                        # narrative (coach/published_vitals.py). Absent on records
                        # written before that stamp shipped — the nightly cross-surface
                        # check treats absence as "compare against live", not as a pass.
                        _cd_pub_vitals = _cd_out_item.get("published_vitals")
                        if isinstance(_cd_pub_vitals, dict) and _cd_pub_vitals:
                            coach_entry["published_vitals"] = _cd_pub_vitals
                        # Count predictions
                        # Owner ruling 2026-11-05: a withheld read's calls are not counted either — the number
                        # of calls in a read made from private sources is metadata about them.
                        preds = [] if narrative_publication.is_withheld(_cd_out_item) else _cd_out_item.get("predictions", [])
                        if isinstance(preds, list):
                            coach_entry["prediction_count"] = len(preds)
                            for _p in preds[-3:]:
                                if isinstance(_p, dict) and str(_p.get("text", _p.get("prediction", "")) or "").strip():
                                    _cd_predictions.append(
                                        {
                                            "coach_id": _cd_domain,
                                            "text": _p.get("text", _p.get("prediction", "")),
                                            "confidence": _p.get("confidence", "medium"),
                                            "status": _p.get("status", "pending"),
                                            "date": _cd_out_item.get("sk", "").replace("OUTPUT#", ""),
                                        }
                                    )
                except Exception:
                    pass

                _cd_coaches.append(coach_entry)

            # Sort coaches: invested/concerned first, then neutral
            _ei_order = {"concerned": 0, "invested": 1, "curious": 2, "neutral": 3}
            _cd_coaches.sort(key=lambda c: _ei_order.get(c.get("emotional_investment", "neutral"), 3))

            # Limit predictions to 10 most recent
            _cd_predictions = _cd_predictions[-10:]

            # #3252 — the envelope's vintage, and the board's day SPAN.
            #
            # Every narrative block on this payload is a STORED record, so the response
            # has two different times and used to publish only one of them: `_meta`
            # carried the request instant while the prose under it was frozen (measured
            # live 2026-08-27 — an envelope stamped 00:28Z over a sleep-coach card
            # written 31h earlier, under `regeneration_paused: true`). Declaring the
            # OLDEST constituent stamp makes `_meta.generated_at` describe the content;
            # `_meta.served_at` keeps the request instant, so nothing is lost.
            _cd_content_as_of = _content_vintage(
                _cd_priority.get("generated_at"),
                *[_c.get("analysis_generated_at") for _c in _cd_coaches],
            )
            # The board is not a single vintage and pretending otherwise is the second
            # half of the same untruth: while regeneration is paused the members drift
            # APART (one coach's daily run lands, another's does not), so "six at Day 11,
            # one at Day 10" is the normal state, not an anomaly. It is DISCLOSED rather
            # than reconciled — reconciling would mean either withholding six current
            # reads or restating one stale read as current, and both are worse than
            # saying which days the board is speaking from. Absent when no member has a
            # known day (absent-is-unknown, #1971), never a fabricated span.
            _cd_day_ns = sorted(
                {
                    _d
                    for _d in [_cd_priority.get("as_of_day_n")] + [_c.get("analysis_as_of_day_n") for _c in _cd_coaches]
                    if isinstance(_d, int) and not isinstance(_d, bool) and _d > 0
                }
            )
            _cd_day_span = (
                {
                    "oldest_day_n": _cd_day_ns[0],
                    "newest_day_n": _cd_day_ns[-1],
                    "mixed": len(_cd_day_ns) > 1,
                }
                if _cd_day_ns
                else None
            )

            # #4188: the head coach's DAILY lead read (coach.lead_daily_read) — what the door
            # opens on when it is under 24 h old; absent (None) until the first row lands.
            from coach import lead_daily_read as _cd_lead_mod

            _cd_lead_daily = None if _cd_for_edition else _cd_lead_mod.latest_served(table)
            if _cd_lead_daily:
                _cd_lead_daily.update(coach_name=_cd_lead_name, coach_title=_cd_lead_title)
            # #4583: the board's daily moves (coach.coach_moves, COACH#eli_marsh / MOVES#) — at
            # most three move-tagged lines + the absent coaches' reasons; None until a row lands.
            from coach import coach_moves as _cd_moves_mod

            return _ok(
                {
                    "weekly_priority": None if _cd_for_edition else _cd_priority,
                    "lead_daily": _cd_lead_daily,
                    "moves": _cd_moves_mod.latest_served(table),
                    "open_actions": None if _cd_for_edition else _cd_actions,
                    "coaches": _cd_coaches,
                    "predictions": _cd_predictions,
                    "content_day_span": _cd_day_span,
                    # #1971 (completes #802 on the door's FIRST screen): the same
                    # budget-guard pause signal /api/coach_analysis already carries.
                    # The coach OUTPUT# reads above are written by the coach_narrative
                    # feature — when its regeneration is tier-paused (ADR-063/125),
                    # every position_summary here is a HELD read, and the front-end
                    # must disclose that instead of presenting "as of <date>" as
                    # merely dated. Fail-open to False inside _regeneration_paused.
                    "regeneration_paused": None if _cd_for_edition else _regeneration_paused("coach_narrative"),
                    **({} if _cd_for_edition else _paused_by_mode()),  # #6748: present only while the operating mode is the cause
                },
                cache_seconds=300,
                content_as_of=_cd_content_as_of,
            )
        except Exception as _e:
            print(f"[WARN] /api/coaching-dashboard failed: {_e}")
            return _ok({"weekly_priority": {}, "open_actions": [], "coaches": [], "predictions": []}, cache_seconds=60, degraded=_e)

    # Prediction Ledger (GET with query params)
    if path == "/api/predictions":
        return handle_predictions(event)
    if path == "/api/calibration":
        return handle_calibration(event)
    if path == "/api/voice_fidelity":
        return handle_voice_fidelity(event)
    if path == "/api/coach_timeline":
        return handle_coach_timeline(event)
    if path == "/api/weekly_priority":
        return handle_weekly_priority(event)
    if method != "GET":
        return _error(405, "Method not allowed")

    handler = ROUTES.get(path)
    if not handler:
        return None

    return handler()


def lambda_handler(event, context):
    """
    Main Lambda handler. Supports both API Gateway HTTP API and Function URL events.
    """
    import time as _time
    import uuid as _uuid

    _req_start = _time.time()

    path = event.get("rawPath") or event.get("path", "/")
    method = (event.get("requestContext", {}).get("http", {}).get("method") or event.get("httpMethod", "GET")).upper()

    # P3.4: assign a per-request correlation ID. Honor an inbound x-request-id
    # header if the client (CloudFront / a debugging operator) set one — this
    # lets the same id flow end-to-end. Otherwise generate a fresh uuid4.
    inbound_headers = event.get("headers") or {}
    incoming_rid = inbound_headers.get("x-request-id") or inbound_headers.get("X-Request-Id")
    set_request_id(incoming_rid if incoming_rid else _uuid.uuid4().hex[:16])
    # #2819: the handled-5xx emitter lives on the error envelope, which is called
    # from modules that never see the event — hand it the route the same way.
    set_request_route(path)

    # Phase 2.2 (2026-05-16): centralized request envelope validation.
    # Catches oversized bodies, injection patterns, malformed user_id/date/source
    # before any handler runs. Returns 4xx for obvious abuse; legit traffic unaffected.
    try:
        from common.request_validator import validate_envelope

        validate_envelope(event, path=path, method=method)
    except ImportError:
        pass  # Validator not yet deployed; fall through to legacy behavior
    except Exception as _ve:
        # Imported as ValidationError above when import succeeds
        if _ve.__class__.__name__ == "ValidationError":
            return {
                "statusCode": getattr(_ve, "status", 400),
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": getattr(_ve, "message", str(_ve))}),
            }
        raise

    def _emit_route_log(status_code):
        """Emit structured JSON route metric to CloudWatch Logs.

        Uses CloudWatch EMF (Embedded Metric Format) so the dimensionless
        aggregate is auto-extracted as a real CloudWatch metric (no
        PutMetricData cost — see docs/CONVENTIONS.md and #2876's PR body for
        the pricing basis).

        ONE dimension set ships: `[]` — the dimensionless aggregate, so a
        fleet-wide p95/cold-start alarm can watch every route without
        enumerating any of them (the same "alarm on the aggregate, diagnose
        on the per-route" split `emit_handled_5xx` uses for its own alarm
        half).

        `Route` and `Method` deliberately are NOT listed in any `Dimensions`
        entry (#2876 cost amendment, 2026-08-18). CloudWatch bills
        $0.30/metric/month per *unique dimension set*, and Route x Method
        was measured live at 158 already-active billable streams on
        2026-08-18 — before this PR's ~44 newly-covered routes would have
        added ~88 more. Route and Method stay as plain top-level JSON fields
        on every log line (EMF *properties*, not *dimensions*), so per-route
        latency/cold-start stays fully queryable via CloudWatch Logs Insights
        — see the `LogQueryWidget`s in `cdk/stacks/monitoring_dashboards.py`
        and the example query in the #2876 PR body — it just no longer mints
        a billed metric per route. This applies uniformly to every route,
        old and new: a per-route allowlist/exception here would be exactly
        the hand-enumeration the charter's standing rule 1 forbids.
        tests/test_route_metric_coverage_2876.py's
        `test_route_metric_dimensions_have_no_route_or_method` guards the
        declaration itself so this can't silently regress.
        """
        global _COLD_START
        try:
            duration_ms = round((_time.time() - _req_start) * 1000, 1)
            emf = {
                # _aws block → CloudWatch automatically ingests the named
                # fields as metrics. Cheap (1 dimension set, no API call).
                "_aws": {
                    "Timestamp": int(_time.time() * 1000),
                    "CloudWatchMetrics": [
                        {
                            "Namespace": SITE_API_METRIC_NAMESPACE,
                            "Dimensions": [[]],
                            "Metrics": [
                                {"Name": "DurationMs", "Unit": "Milliseconds"},
                                {"Name": "ColdStart", "Unit": "Count"},
                            ],
                        }
                    ],
                },
                "_type": "route_metric",
                "Route": path,
                "Method": method,
                "status": status_code,
                "DurationMs": duration_ms,
                "ColdStart": 1 if _COLD_START else 0,
                "request_id": get_request_id(),
                "duration_ms": duration_ms,  # back-compat field name
                "cold_start": _COLD_START,
            }
            print(json.dumps(emf))
        except Exception:
            pass
        _COLD_START = False

    # CORS preflight
    if method == "OPTIONS":
        return {"statusCode": 200, "headers": CORS_HEADERS, "body": ""}

    # SEC-04: Reject requests that didn't come through CloudFront (when secret is configured).
    #
    # #3561: NOTHING that touches data may run above this block. `/api/healthz` used
    # to — it answered a DynamoDB `get_item` + an S3 `get_object` + a version string
    # to any caller of the committed Function URL (auth_type NONE, so the invocation
    # itself is unpreventable in-handler; what was preventable is the two data-plane
    # calls and the ~30x billed duration each direct hit bought). Every other route
    # 403'd. The health check's real consumers all arrive through CloudFront —
    # `deploy/deploy_convergence.py` polls `{site}/api/healthz` for `checks.lambda_warm`
    # and the smoke suite fetches the site domain — so they carry the header and are
    # unaffected; a direct Function-URL hit now costs a 403 and nothing else.
    if SITE_API_ORIGIN_SECRET:
        req_headers = event.get("headers") or {}
        incoming = req_headers.get("x-amj-origin") or req_headers.get("X-AMJ-Origin") or ""
        if not _hmac.compare_digest(incoming, SITE_API_ORIGIN_SECRET):
            return _error(403, "Forbidden")

    # /api/healthz — lightweight health check (no PII). Handled here rather than in
    # `_dispatch_route` because it emits its own route metric; see #2876's sanctioned
    # exception. It sits BELOW the SEC-04 gate (#3561), not above it.
    if path == "/api/healthz" and method == "GET":
        try:
            ddb_start = _time.time()
            table.get_item(Key={"pk": "USER#matthew#SOURCE#whoop", "sk": "DATE#2026-01-01"})
            ddb_ms = round((_time.time() - ddb_start) * 1000)
            ddb_ok = True
        except Exception:
            ddb_ms = -1
            ddb_ok = False
        try:
            s3_client = boto3.client("s3", region_name=S3_REGION)
            stats_obj = s3_client.get_object(Bucket=os.environ.get("S3_BUCKET", "matthew-life-platform"), Key="generated/public_stats.json")
            refreshed = json.loads(stats_obj["Body"].read()).get("_meta", {}).get("refreshed_at", "unknown")
        except Exception:
            refreshed = "unavailable"
        total_ms = round((_time.time() - _req_start) * 1000)
        health = {
            "status": "ok" if ddb_ok else "degraded",
            "version": "v4.5.1",
            "checks": {
                "dynamodb": {"status": "ok" if ddb_ok else "error", "latency_ms": ddb_ms},
                "last_daily_refresh": refreshed,
                "lambda_warm": not _COLD_START,
            },
            "response_ms": total_ms,
        }
        _emit_route_log(200)
        return {"statusCode": 200, "headers": CORS_HEADERS, "body": json.dumps(health)}

    publication_begin()
    # Owner ruling 2026-11-09 (D): the CR2 scope is opened for /api/coach_room_words ONLY (web.site_api_coach_room), for
    # the dispatch AND the wire half, so the approved rows that route reads are served. Every other path: no scope.
    try:
        result = _in_cr2_scope(path, lambda: _dispatch_route(event, path, method))
    except Exception as e:
        if isinstance(e, publication_snapshot.SnapshotUnavailable):  # #6111 fail closed: no complete record, no response
            logger.error(f"[site_api] {path} refused: {e}")
            _emit_route_log(503)
            return _error(503, "Temporarily unavailable")
        logger.error(f"[site_api] {path} failed: {e}")
        _emit_route_log(500)
        return _error(500, "Internal error — check CloudWatch logs")

    if result is None:
        _emit_route_log(404)
        return _error(404, "Not found")

    _emit_route_log(result.get("statusCode", 200))
    return publication_wire(path, result)


def publication_begin() -> None:
    """Open one request's publication state. #6111: nothing carries over from an earlier request — the narrative gate's
    taint is this request's reads, and the public call ids are read from the table's complete partitions."""
    narrative_publication.begin_request()  # owner ruling 2026-11-03: count this request's withheld narrative rows
    publication_snapshot.begin_request(table)  # the complete record: the gate's complete taint and the call-id map


def publication_wire(path, result):
    """The response's last steps, in order (the handler's tail; the determinism tests call it the same way)."""
    # The provenance gate (web.narrative_publication) is the policy; the #5131 scrub stays as defence in depth.
    # owner ruling 2026-11-14: every call identity on the wire is its opaque public id, never its stored word-slug
    # (web.public_call_id) — before the taint guard, so an id is never mistaken for withheld words again.
    try:
        result = public_call_id.publicize_response(result)
        # #6224 (owner ruling 2026-11-23): a coach read with an unsupported medical claim is withheld on the coaching routes
        result = coach_read_screen.screen_response(path, result)
        return guard_api_response(_in_cr2_scope(path, lambda: narrative_publication.annotate(result)), logger)
    except publication_snapshot.SnapshotUnavailable as e:  # fail closed: no complete record, no response
        logger.error(f"[site_api] {path} refused at the wire: {e}")
        return _error(503, "Temporarily unavailable")
