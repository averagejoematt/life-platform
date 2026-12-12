"""ledgers/pair_seam_residue.py — the #2847 must-agree-seam ledger (box 4, epic #2842).

The dated, shrink-only companion to ``tests/pair_seam_guard_lib.py``, in the shape
``ledgers/conformance_residue.py`` (#2844) and ``ledgers/lambda_enrollment_ledger.py``
(#2846) established: **an entry may only ever come OUT.** A row the sweep no longer
finds is a red, so the ratchet is forced to count down; a new seam is a red, never a
new baseline row you add to make the red go away.

Two dicts, and the difference between them is the whole point:

``PAIR_SEAM_RESIDUE`` — the must-agree seam census as it stood on the seed date.
    Reasonless by construction and honestly so: nobody can retroactively argue 286
    seams, and PR #3169 was right to refuse "299 rows of ceremony written by a model
    that cannot ground a single one of them". This is a PIN, not a debt claim —
    contracting all of these is neither the goal nor proportionate (ADR-103/144).
    Frozen: every value is the seed date, and the guard asserts that, so a new seam
    cannot be smuggled in here with a later date. Rows leave when the seam
    disappears or when a ``PairContract`` covers it.

``PAIR_SEAM_DECISIONS`` — seams born AFTER the seed date that are deliberately
    not contracted. ``(date, reason)``, and the reason has to be an argument, not a
    label: the guard enforces a 40-character floor, the same bar #2846 puts on its
    own dated exemptions. This dict starts EMPTY on purpose — the first row someone
    writes is the first time this instrument has actually cost anything, and that
    cost is the point of standing rule 3.

Seeded 2026-08-25 by ``python3 tests/pair_seam_guard_lib.py`` (286 seams over 39
partitions), the sweep's own output — no hand-typed list. Three seams the six
enrolled #2847 contracts already cover are absent by construction:
``computed_metrics`` <- daily_metrics_compute (write), ``adaptive_mode`` <-
adaptive_mode_lambda (write), ``engagement_state`` -> site_api_freshness (read).

THE NAMES ARE LOAD-BEARING (measured in CI, 2026-08-25)
--------------------------------------------------------
The first draft called these ``PAIR_SEAM_BASELINE`` / ``PAIR_SEAM_EXEMPTIONS``, and
the #3000 doc literal moved 557 -> 844 declared gates. ``scripts/gate_census.py``'s
``_REGISTRY_NAME`` matches ``.*_BASELINE`` and ``.*_EXEMPT.*``, so it enumerated all
286 rows as 286 SEPARATE gates and, because its exemption-data branch tests
``(root / entry).exists()``, flagged every one of them ``stale-exemption`` — the
keys are composite seam identities that merely CONTAIN a path, not paths. One gate
with 286 dated rows was being reported as 286 gates and 286 false leads.

Renamed to sit where its two siblings already sit: ``CONFORMANCE_RESIDUE`` (#2844)
and ``RAW_CONSTRUCTIONS``/``DEPLOY_REGISTRATION`` (#2846) do not match that regex
either, and they are the same kind of object. This is consistency, not evasion —
the census's composite-key blind spot is real and worth its own look, but silently
inflating the platform's gate count by 51% to make the point would be the wrong way
to raise it. Do not rename these back without re-measuring the census.
"""

SEED_DATE = "2026-08-25"

#: The grandfathered census. FROZEN at SEED_DATE — see the module docstring.
PAIR_SEAM_RESIDUE: dict[str, str] = {
    "adaptive_mode::mcp/tools_coach_checkin.py::read": SEED_DATE,
    "adaptive_mode::mcp/tools_reading.py::read": SEED_DATE,
    "ai_analysis::lambdas/compute/state_of_matthew_lambda.py::read": SEED_DATE,
    "ai_analysis::lambdas/emails/chronicle_data.py::read": SEED_DATE,
    "ai_analysis::lambdas/operational/coherence_sentinel_lambda.py::read": SEED_DATE,
    "ai_analysis::lambdas/web/site_api_coach_narrative.py::read": SEED_DATE,
    "ai_analysis::lambdas/web/site_api_coach_stance.py::read": SEED_DATE,
    "anomalies::lambdas/emails/anomaly_detector_lambda.py::write": SEED_DATE,
    "anomalies::lambdas/emails/daily_brief_lambda.py::read": SEED_DATE,
    "apple_health::lambdas/emails/evening_nudge_lambda.py::read": SEED_DATE,
    "apple_health::lambdas/emails/freshness_checker_lambda.py::read": SEED_DATE,
    "apple_health::lambdas/emails/freshness_checker_lambda.py::write": SEED_DATE,
    "apple_health::lambdas/ingestion/health_auto_export_lambda.py::read": SEED_DATE,
    "apple_health::lambdas/ingestion/health_auto_export_lambda.py::write": SEED_DATE,
    "apple_health::lambdas/intelligence/ai_expert_analyzer_lambda.py::read": SEED_DATE,
    "apple_health::lambdas/operational/qa_smoke_lambda.py::read": SEED_DATE,
    "apple_health::lambdas/web/site_api_biomarkers.py::read": SEED_DATE,
    "apple_health::lambdas/web/site_api_body.py::read": SEED_DATE,
    "apple_health::lambdas/web/site_api_fingerprint.py::read": SEED_DATE,
    "apple_health::lambdas/web/site_api_journey.py::read": SEED_DATE,
    "apple_health::lambdas/web/site_api_meals.py::read": SEED_DATE,
    "apple_health::lambdas/web/site_api_mind.py::read": SEED_DATE,
    "apple_health::lambdas/web/site_api_physical.py::read": SEED_DATE,
    "apple_health::lambdas/web/site_api_pulse.py::read": SEED_DATE,
    "apple_health::lambdas/web/site_api_rollups.py::read": SEED_DATE,
    "apple_health::lambdas/web/site_api_training.py::read": SEED_DATE,
    "apple_health::lambdas/web/site_stats_refresh_lambda.py::read": SEED_DATE,
    "apple_health::mcp/tools_cgm.py::read": SEED_DATE,
    "apple_health::mcp/tools_health.py::read": SEED_DATE,
    "apple_health::mcp/tools_lifestyle.py::read": SEED_DATE,
    "challenges::lambdas/compute/character_sheet_lambda.py::write": SEED_DATE,
    "challenges::lambdas/intelligence/challenge_generator_lambda.py::read": SEED_DATE,
    "challenges::lambdas/intelligence/challenge_generator_lambda.py::write": SEED_DATE,
    "challenges::lambdas/web/site_api_social_challenges.py::read": SEED_DATE,
    "chronicle::lambdas/content/site_writer.py::read": SEED_DATE,
    "chronicle::lambdas/emails/chronicle_approve_lambda.py::read": SEED_DATE,
    "chronicle::lambdas/emails/chronicle_approve_lambda.py::write": SEED_DATE,
    "chronicle::lambdas/emails/chronicle_data.py::read": SEED_DATE,
    "chronicle::lambdas/emails/chronicle_email_sender_lambda.py::read": SEED_DATE,
    "chronicle::lambdas/emails/chronicle_email_sender_lambda.py::write": SEED_DATE,
    "chronicle::lambdas/emails/chronicle_podcast_lambda.py::read": SEED_DATE,
    "chronicle::lambdas/emails/chronicle_store.py::read": SEED_DATE,
    "chronicle::lambdas/emails/chronicle_store.py::write": SEED_DATE,
    "chronicle::lambdas/emails/coach_panel_podcast_lambda.py::read": SEED_DATE,
    "chronicle::lambdas/web/ask_retrieval.py::read": SEED_DATE,
    "chronicle::lambdas/web/site_api_coach_narrative.py::read": SEED_DATE,
    "coach_thread::lambdas/training/training_notes.py::write": SEED_DATE,
    "coach_thread::mcp/tools_coach_intelligence.py::read": SEED_DATE,
    "computed_insights::lambdas/compute/daily_insight_compute_lambda.py::read": SEED_DATE,
    "computed_insights::lambdas/compute/daily_insight_compute_lambda.py::write": SEED_DATE,
    "computed_insights::lambdas/compute/weekly_signal_lambda.py::read": SEED_DATE,
    "computed_insights::lambdas/emails/daily_brief_lambda.py::write": SEED_DATE,
    "computed_metrics::lambdas/ai/ai_calls.py::read": SEED_DATE,
    "computed_metrics::lambdas/ai/ai_output_validator.py::read": SEED_DATE,
    "computed_metrics::lambdas/compute/acwr_compute_lambda.py::write": SEED_DATE,
    "computed_metrics::lambdas/emails/anomaly_detector_lambda.py::read": SEED_DATE,
    "computed_metrics::lambdas/emails/coach_nudge_lambda.py::read": SEED_DATE,
    "computed_metrics::lambdas/emails/daily_debrief_lambda.py::read": SEED_DATE,
    "computed_metrics::lambdas/emails/monday_compass_lambda.py::read": SEED_DATE,
    "computed_metrics::lambdas/emails/weekly_digest_lambda.py::read": SEED_DATE,
    "computed_metrics::lambdas/intelligence/ai_expert_analyzer_lambda.py::read": SEED_DATE,
    "computed_metrics::lambdas/intelligence/field_notes_lambda.py::read": SEED_DATE,
    "computed_metrics::lambdas/operational/coherence_sentinel_lambda.py::read": SEED_DATE,
    "computed_metrics::lambdas/web/site_api_discovery.py::read": SEED_DATE,
    "computed_metrics::lambdas/web/site_api_habits.py::read": SEED_DATE,
    "computed_metrics::mcp/tools_health.py::read": SEED_DATE,
    "computed_metrics::mcp/tools_training.py::read": SEED_DATE,
    "day_grade::lambdas/compute/adaptive_mode_lambda.py::read": SEED_DATE,
    "day_grade::lambdas/compute/daily_metrics_compute_lambda.py::write": SEED_DATE,
    "day_grade::lambdas/emails/daily_brief_lambda.py::write": SEED_DATE,
    "day_grade::lambdas/emails/monday_compass_lambda.py::read": SEED_DATE,
    "day_grade::lambdas/operational/coherence_sentinel_lambda.py::read": SEED_DATE,
    "diary_claims::lambdas/web/site_api_diary.py::read": SEED_DATE,
    "diary_claims::mcp/tools_coach_intelligence.py::read": SEED_DATE,
    "diary_claims::mcp/tools_journal.py::write": SEED_DATE,
    "diary_reactions::lambdas/coach/coach_diary_reaction.py::write": SEED_DATE,
    "diary_reactions::lambdas/web/site_api_thirdwall.py::read": SEED_DATE,
    "email_log::lambdas/common/send_ledger.py::read": SEED_DATE,
    "email_log::lambdas/compute/weekly_signal_lambda.py::read": SEED_DATE,
    "email_log::lambdas/compute/weekly_signal_lambda.py::write": SEED_DATE,
    "email_log::lambdas/emails/ai_review_pack_lambda.py::read": SEED_DATE,
    "email_log::lambdas/emails/ai_review_pack_lambda.py::write": SEED_DATE,
    "email_log::lambdas/emails/anomaly_detector_lambda.py::read": SEED_DATE,
    "email_log::lambdas/emails/anomaly_detector_lambda.py::write": SEED_DATE,
    "email_log::lambdas/emails/between_chronicle_lambda.py::read": SEED_DATE,
    "email_log::lambdas/emails/between_chronicle_lambda.py::write": SEED_DATE,
    "email_log::lambdas/emails/chronicle_email_sender_lambda.py::write": SEED_DATE,
    "email_log::lambdas/emails/chronicle_store.py::write": SEED_DATE,
    "email_log::lambdas/emails/daily_brief_lambda.py::read": SEED_DATE,
    "email_log::lambdas/emails/daily_brief_lambda.py::write": SEED_DATE,
    "email_log::lambdas/emails/evening_nudge_lambda.py::read": SEED_DATE,
    "email_log::lambdas/emails/evening_nudge_lambda.py::write": SEED_DATE,
    "email_log::lambdas/emails/insight_email_parser_lambda.py::read": SEED_DATE,
    "email_log::lambdas/emails/insight_email_parser_lambda.py::write": SEED_DATE,
    "email_log::lambdas/emails/milestone_digest_lambda.py::read": SEED_DATE,
    "email_log::lambdas/emails/milestone_digest_lambda.py::write": SEED_DATE,
    "email_log::lambdas/emails/monday_compass_lambda.py::read": SEED_DATE,
    "email_log::lambdas/emails/monday_compass_lambda.py::write": SEED_DATE,
    "email_log::lambdas/emails/nutrition_review_lambda.py::read": SEED_DATE,
    "email_log::lambdas/emails/nutrition_review_lambda.py::write": SEED_DATE,
    "email_log::lambdas/emails/partner_email_lambda.py::read": SEED_DATE,
    "email_log::lambdas/emails/partner_email_lambda.py::write": SEED_DATE,
    "email_log::lambdas/emails/weekly_digest_lambda.py::read": SEED_DATE,
    "email_log::lambdas/emails/weekly_digest_lambda.py::write": SEED_DATE,
    "email_log::lambdas/emails/weekly_plate_lambda.py::read": SEED_DATE,
    "email_log::lambdas/emails/weekly_plate_lambda.py::write": SEED_DATE,
    "engagement_state::lambdas/coach/coach_chat_grounding.py::read": SEED_DATE,
    "engagement_state::lambdas/compute/adaptive_mode_lambda.py::write": SEED_DATE,
    "engagement_state::lambdas/compute/character_sheet_lambda.py::read": SEED_DATE,
    "engagement_state::lambdas/compute/state_of_matthew_lambda.py::read": SEED_DATE,
    "engagement_state::lambdas/emails/coach_panel_podcast_lambda.py::read": SEED_DATE,
    "engagement_state::lambdas/emails/daily_brief_lambda.py::read": SEED_DATE,
    "engagement_state::lambdas/emails/daily_debrief_lambda.py::read": SEED_DATE,
    "engagement_state::lambdas/emails/monday_compass_lambda.py::read": SEED_DATE,
    "engagement_state::lambdas/emails/monthly_digest_lambda.py::read": SEED_DATE,
    "engagement_state::lambdas/emails/weekly_digest_lambda.py::read": SEED_DATE,
    "engagement_state::lambdas/intelligence/ai_expert_analyzer_lambda.py::read": SEED_DATE,
    "engagement_state::mcp/tools_coach_checkin.py::read": SEED_DATE,
    "experiments::lambdas/compute/daily_insight_compute_lambda.py::read": SEED_DATE,
    "experiments::lambdas/emails/chronicle_data.py::read": SEED_DATE,
    "experiments::lambdas/emails/coach_nudge_lambda.py::read": SEED_DATE,
    "experiments::lambdas/intelligence/ai_expert_analyzer_lambda.py::read": SEED_DATE,
    "experiments::lambdas/web/site_api_discovery.py::read": SEED_DATE,
    "experiments::lambdas/web/site_api_protocols.py::read": SEED_DATE,
    "experiments::lambdas/web/site_api_rollups.py::read": SEED_DATE,
    "experiments::mcp/tools_lifestyle.py::write": SEED_DATE,
    "field_notes::lambdas/emails/chronicle_data.py::read": SEED_DATE,
    "field_notes::lambdas/intelligence/ai_expert_analyzer_lambda.py::read": SEED_DATE,
    "field_notes::lambdas/intelligence/field_notes_lambda.py::read": SEED_DATE,
    "field_notes::lambdas/intelligence/field_notes_lambda.py::write": SEED_DATE,
    "field_notes::lambdas/web/site_api_thirdwall.py::read": SEED_DATE,
    "field_notes::mcp/tools_lifestyle.py::read": SEED_DATE,
    "field_notes::mcp/tools_lifestyle.py::write": SEED_DATE,
    "flourishing::lambdas/content/theme_river.py::read": SEED_DATE,
    "flourishing::lambdas/health/flourishing.py::write": SEED_DATE,
    "flourishing::mcp/tools_journal.py::read": SEED_DATE,
    "food_delivery::lambdas/common/digest_utils.py::read": SEED_DATE,
    "food_delivery::lambdas/ingestion/food_delivery_lambda.py::write": SEED_DATE,
    "food_delivery::lambdas/web/site_api_meals.py::read": SEED_DATE,
    "food_delivery::lambdas/web/site_api_nutrition.py::read": SEED_DATE,
    "forecast::lambdas/ai/ai_calls.py::read": SEED_DATE,
    "forecast::lambdas/compute/forecast_engine_lambda.py::write": SEED_DATE,
    "forecast::lambdas/compute/state_of_matthew_lambda.py::read": SEED_DATE,
    "forecast::lambdas/web/site_api_foresight.py::read": SEED_DATE,
    "habit_scores::lambdas/coach/coach_prediction_evaluator.py::read": SEED_DATE,
    "habit_scores::lambdas/compute/adaptive_mode_lambda.py::read": SEED_DATE,
    "habit_scores::lambdas/compute/daily_metrics_compute_lambda.py::write": SEED_DATE,
    "habit_scores::lambdas/compute/failure_pattern_compute_lambda.py::read": SEED_DATE,
    "habit_scores::lambdas/emails/daily_brief_lambda.py::write": SEED_DATE,
    "habit_scores::lambdas/emails/monday_compass_lambda.py::read": SEED_DATE,
    "habit_scores::lambdas/web/site_api_ai_context.py::read": SEED_DATE,
    "habit_scores::lambdas/web/site_api_habits.py::read": SEED_DATE,
    "health_check::lambdas/operational/pipeline_health_check_lambda.py::write": SEED_DATE,
    "health_check::lambdas/web/site_api_status.py::read": SEED_DATE,
    "hevy::lambdas/compute/daily_metrics_compute_lambda.py::read": SEED_DATE,
    "hevy::lambdas/content/vacation_fund.py::read": SEED_DATE,
    "hevy::lambdas/intelligence/ai_expert_analyzer_lambda.py::read": SEED_DATE,
    "hevy::lambdas/training/hevy_common.py::write": SEED_DATE,
    "hevy::lambdas/training/training_notes.py::read": SEED_DATE,
    "hevy::lambdas/web/site_api_pulse.py::read": SEED_DATE,
    "hevy::lambdas/web/site_api_training.py::read": SEED_DATE,
    "hevy::mcp/tools_strength.py::read": SEED_DATE,
    "hevy::mcp/tools_training_notes.py::read": SEED_DATE,
    "hypotheses::lambdas/compute/hypothesis_engine_lambda.py::write": SEED_DATE,
    "hypotheses::lambdas/compute/state_of_matthew_lambda.py::read": SEED_DATE,
    "hypotheses::lambdas/intelligence/challenge_generator_lambda.py::read": SEED_DATE,
    "hypotheses::mcp/tools_lifestyle.py::read": SEED_DATE,
    "insights::lambdas/emails/insight_email_parser_lambda.py::write": SEED_DATE,
    "insights::lambdas/web/site_api_ledger.py::read": SEED_DATE,
    "insights::mcp/tools_lifestyle.py::read": SEED_DATE,
    "insights::mcp/tools_lifestyle.py::write": SEED_DATE,
    "journal_quotes::lambdas/web/site_api_diary.py::read": SEED_DATE,
    "journal_quotes::lambdas/web/site_api_thirdwall.py::read": SEED_DATE,
    "journal_quotes::mcp/tools_journal.py::write": SEED_DATE,
    "measurements::lambdas/ingestion/measurements_ingestion_lambda.py::write": SEED_DATE,
    "measurements::lambdas/intelligence/ai_expert_analyzer_lambda.py::read": SEED_DATE,
    "measurements::lambdas/web/site_api_physical.py::read": SEED_DATE,
    "notion::lambdas/compute/adaptive_mode_lambda.py::read": SEED_DATE,
    "notion::lambdas/compute/circadian_compliance_lambda.py::read": SEED_DATE,
    "notion::lambdas/compute/daily_insight_compute_lambda.py::read": SEED_DATE,
    "notion::lambdas/compute/daily_metrics_compute_lambda.py::read": SEED_DATE,
    "notion::lambdas/emails/evening_nudge_lambda.py::read": SEED_DATE,
    "notion::lambdas/emails/freshness_checker_lambda.py::read": SEED_DATE,
    "notion::lambdas/emails/freshness_checker_lambda.py::write": SEED_DATE,
    "notion::lambdas/ingestion/notion_lambda.py::read": SEED_DATE,
    "notion::lambdas/ingestion/notion_lambda.py::write": SEED_DATE,
    "notion::lambdas/intelligence/field_notes_lambda.py::read": SEED_DATE,
    "notion::lambdas/intelligence/intelligence_common.py::read": SEED_DATE,
    "notion::mcp/tools_journal.py::read": SEED_DATE,
    "notion::mcp/tools_social_connection.py::read": SEED_DATE,
    "panelcast::lambdas/emails/coach_panel_podcast_lambda.py::read": SEED_DATE,
    "panelcast::lambdas/emails/coach_panel_podcast_lambda.py::write": SEED_DATE,
    "panelcast::lambdas/emails/podcast_script_v2.py::read": SEED_DATE,
    "panelcast::lambdas/emails/podcast_script_v2.py::write": SEED_DATE,
    "panelcast::lambdas/web/site_api_coach_ledger.py::read": SEED_DATE,
    "platform_memory::lambdas/compute/daily_insight_compute_lambda.py::read": SEED_DATE,
    "platform_memory::lambdas/compute/daily_insight_compute_lambda.py::write": SEED_DATE,
    "platform_memory::lambdas/compute/failure_pattern_compute_lambda.py::write": SEED_DATE,
    "platform_memory::lambdas/compute/hypothesis_engine_lambda.py::write": SEED_DATE,
    "platform_memory::lambdas/emails/weekly_plate_lambda.py::read": SEED_DATE,
    "platform_memory::lambdas/emails/weekly_plate_lambda.py::write": SEED_DATE,
    "routine_index::lambdas/training/routine_repo.py::write": SEED_DATE,
    "routine_index::lambdas/training/routine_title.py::read": SEED_DATE,
    "routine_index::lambdas/web/site_api_protocols.py::read": SEED_DATE,
    "sick_days::lambdas/health/sick_day_checker.py::read": SEED_DATE,
    "sick_days::lambdas/health/sick_day_checker.py::write": SEED_DATE,
    "sick_days::mcp/tools_sick_days.py::read": SEED_DATE,
    "sick_days::mcp/tools_sick_days.py::write": SEED_DATE,
    "strava::lambdas/content/vacation_fund.py::read": SEED_DATE,
    "strava::lambdas/emails/monthly_digest_lambda.py::read": SEED_DATE,
    "strava::lambdas/ingestion/enrichment_lambda.py::write": SEED_DATE,
    "strava::lambdas/intelligence/ai_expert_analyzer_lambda.py::read": SEED_DATE,
    "strava::lambdas/intelligence/intelligence_common.py::read": SEED_DATE,
    "strava::lambdas/web/site_api_autonomic.py::read": SEED_DATE,
    "strava::lambdas/web/site_api_nutrition.py::read": SEED_DATE,
    "strava::lambdas/web/site_api_physical.py::read": SEED_DATE,
    "strava::lambdas/web/site_api_pulse.py::read": SEED_DATE,
    "strava::lambdas/web/site_api_training.py::read": SEED_DATE,
    "strava::lambdas/web/site_api_vitals_depth.py::read": SEED_DATE,
    "strava::lambdas/web/site_stats_refresh_lambda.py::read": SEED_DATE,
    "strava::mcp/tools_benchmark.py::read": SEED_DATE,
    "strava::mcp/tools_correlation.py::read": SEED_DATE,
    "strava::mcp/tools_health.py::read": SEED_DATE,
    "strava::mcp/tools_nutrition.py::read": SEED_DATE,
    "strava::mcp/tools_training.py::read": SEED_DATE,
    "subscribers::lambdas/emails/weekly_digest_lambda.py::read": SEED_DATE,
    "subscribers::lambdas/operational/canary_lambda.py::read": SEED_DATE,
    "subscribers::lambdas/operational/canary_lambda.py::write": SEED_DATE,
    "subscribers::lambdas/operational/delete_user_data_lambda.py::read": SEED_DATE,
    "subscribers::lambdas/operational/delete_user_data_lambda.py::write": SEED_DATE,
    "subscribers::lambdas/web/email_subscriber_lambda.py::read": SEED_DATE,
    "subscribers::lambdas/web/email_subscriber_lambda.py::write": SEED_DATE,
    "subscribers::lambdas/web/site_api_social.py::read": SEED_DATE,
    "subscribers::lambdas/web/site_api_social_engage.py::read": SEED_DATE,
    "subscribers::lambdas/web/site_api_social_ladder.py::read": SEED_DATE,
    "subscribers::lambdas/web/subscriber_onboarding_lambda.py::read": SEED_DATE,
    "supplements::lambdas/ingestion/habitify_lambda.py::write": SEED_DATE,
    "supplements::lambdas/web/site_api_protocols.py::read": SEED_DATE,
    "training_notes::lambdas/training/training_notes_llm.py::write": SEED_DATE,
    "training_notes::mcp/tools_training_notes.py::read": SEED_DATE,
    "weekly_correlations::lambdas/compute/daily_insight_compute_lambda.py::read": SEED_DATE,
    "weekly_correlations::lambdas/compute/weekly_correlation_compute_lambda.py::write": SEED_DATE,
    "weekly_correlations::lambdas/intelligence/ai_expert_analyzer_lambda.py::read": SEED_DATE,
    "weekly_correlations::lambdas/web/site_api_ai_context.py::read": SEED_DATE,
    "weekly_correlations::lambdas/web/site_api_discovery.py::read": SEED_DATE,
    "weekly_correlations::lambdas/web/site_api_journey.py::read": SEED_DATE,
    "weekly_correlations::lambdas/web/site_api_ledger.py::read": SEED_DATE,
    "what_changed::lambdas/compute/weekly_correlation_compute_lambda.py::write": SEED_DATE,
    "what_changed::lambdas/emails/between_chronicle_lambda.py::read": SEED_DATE,
    "what_changed::lambdas/web/site_api_ai_context.py::read": SEED_DATE,
    "what_changed::lambdas/web/site_api_ledger.py::read": SEED_DATE,
    "whoop::lambdas/coach/intake_response.py::read": SEED_DATE,
    "whoop::lambdas/compute/failure_pattern_compute_lambda.py::read": SEED_DATE,
    "whoop::lambdas/emails/monday_compass_lambda.py::read": SEED_DATE,
    "whoop::lambdas/ingestion/enrichment_lambda.py::read": SEED_DATE,
    "whoop::lambdas/ingestion/whoop_lambda.py::write": SEED_DATE,
    "whoop::lambdas/intelligence/ai_expert_analyzer_lambda.py::read": SEED_DATE,
    "whoop::lambdas/operational/hevy_restamp_lambda.py::read": SEED_DATE,
    "whoop::lambdas/web/site_api_autonomic.py::read": SEED_DATE,
    "whoop::lambdas/web/site_api_body.py::read": SEED_DATE,
    "whoop::lambdas/web/site_api_fingerprint.py::read": SEED_DATE,
    "whoop::lambdas/web/site_api_freshness.py::read": SEED_DATE,
    "whoop::lambdas/web/site_api_lambda.py::read": SEED_DATE,
    "whoop::lambdas/web/site_api_nutrition.py::read": SEED_DATE,
    "whoop::lambdas/web/site_api_pulse.py::read": SEED_DATE,
    "whoop::lambdas/web/site_api_rollups.py::read": SEED_DATE,
    "whoop::lambdas/web/site_api_sleep.py::read": SEED_DATE,
    "whoop::lambdas/web/site_api_training.py::read": SEED_DATE,
    "whoop::mcp/tools_health.py::read": SEED_DATE,
    "whoop::mcp/tools_hevy_routine.py::read": SEED_DATE,
    "whoop::mcp/tools_training.py::read": SEED_DATE,
}

#: Seams born after SEED_DATE that are deliberately not contracted: (date, reason).
#: The reason must be an argument (40-char floor, enforced by the guard).
# The first rows this dict has ever carried (#3741). See the reason itself for why these
# five are a decision rather than five contracts.
_RECAP_READ_REASON = "#3741 recap card: a READ-ONLY consumer that cannot make a false claim from a shape change. Verified on the module, not assumed: recap_data does no [] indexing on any source row (every field goes through .get()), DayFacts declares 21 Optional fields and the non-Optional ones default to empty list/dict, and web/recap_templates raises RecapNullFact on any None at RENDER rather than formatting it — fmt(None) == '-' is forbidden on this surface. So a renamed or dropped field makes the beat that needs it DECLINE; it can never become a wrong number on a public card. Residual risk stated plainly rather than waved: the card would then degrade to a fallback beat silently, and the only record is `absent_sources` on the SOURCE#recap_cards row per run, which is queryable but not alarmed. Contracting five read seams whose worst case is 'draws less' is disproportionate (ADR-103/144) while that holds; if a card ever derives a number from two partitions that must agree, that seam gets a PairContract instead of this row."

_HEVY_WORKED_SET_REASON = (
    "#3931 routed all three TDEE surfaces through ONE shared hevy reader (health.tdee.worked_set_seconds), whose "
    "dependence on the exercises[].sets[] wire shape is pinned against hevy_compiler._set_to_wire; a shape drift "
    "collapses sets to 0 and flips the PUBLISHED basis string to lifting_duration_x0.25_no_set_log, so the two "
    "sides cannot disagree silently."
)

_WHOOP_HISTORY_READ_REASON = (
    "#4025: a READ-ONLY, fail-soft consumer (resolve_vitals_history). It reads four named whoop daily fields "
    "(recovery_score, hrv, resting_heart_rate, sleep_duration_hours) through dict.get() only — never [] indexing "
    "— and wraps the whole DDB call in a bare except that returns None. VERIFIED, not assumed: a writer-side field "
    "rename or shape drift just makes that metric's per-day entry absent from the returned history dict, which "
    "routes assess_cross_surface_vitals's dated-citation exemption to 'no matching day' — the pre-#4025 STRICT "
    "compare, byte-identical to today's behaviour. So the two sides cannot disagree SILENTLY: the worst case a "
    "shape drift causes is the exemption going dark (a stale citation still correctly FAILs), never a coach's "
    "wrong number being wrongly forgiven. Pinned by "
    "tests/test_cross_surface_vitals_dated_citation_4025.py::test_resolve_vitals_history_parses_the_real_whoop_field_names "
    "and its fail-soft/mutation-control siblings in the same file."
)


#: #5387: the one reason two Hevy reads that feed THE session count share (both hand the rows to it, read nothing themselves).
REASON_5387_HEVY = (
    "#5387: the read hands Hevy workout rows to the pure `training.session_count` (over `training.workout_identity`"
    "), which reads only `sk` (the `#WORKOUT#<id>` key; `workout_id`/`id` first when present), `date`, `start_time`"
    "/`end_time`, `exercises[].name`, `exercises[].sets[].duration_sec` and `tombstone` — the names `hevy_common` w"
    "rites (VERIFIED read-only against live rows 2026-10-26: start_time, end_time, exercises[name, sets[duration_se"
    "c, reps, weight_kg]], sk, date). A drift cannot fabricate a session: an unparsable span makes the Hevy session"
    " untimed (its own visit, never folded into another), missing exercises make it no part, and the visit count fa"
    "lls back to the Strava records. Pinned on the #5369 shared fixture by tests/test_strava_session_count_set_5387"
    ".py."
)

PAIR_SEAM_DECISIONS: dict[str, tuple[str, str]] = {
    # #6473 (2026-12-11): the chat door to the tape row. It imports the CSV writer's own MEASUREMENT_FIELDS, number parse,
    # _compute_derived and phase stamp, so the two writers cannot disagree about the shape; its only read is of the same
    # date's own row, to merge sites. tests/test_tape_chat_log_6473.py pins the parity against the CSV writer's output.
    "measurements::mcp/tools_tape.py::read": (
        "2026-12-11",
        "#6473: shares the CSV writer's field list and derivations by import (one definition, no second shape); it reads only "
        "its own date's row to merge sites, and the parity test compares its row with the CSV path's field for field",
    ),
    # #6294 (2026-11-27): the owner's read-only development profile (mcp/tools_development_profile.py). Every value it reads
    # passes through `_num`/`.get` in health.development_profile, and every rule there needs a MINIMUM of observations, so a
    # writer-side rename or drop empties an indicator — it reads not_enough_to_say, by name in `not_observed` — and can never
    # produce a wrong figure or a `harder` (absence never reads harder; tests/test_development_profile_6294.py pins it).
    "evening_checkin::mcp/tools_development_profile.py::read": (
        "2026-11-27",
        "#6294: reads `date`, `mood` and `stress` only, each through .get and a numeric coercion that drops a non-number; a "
        "writer drift leaves fewer than 8 rated days and the indicator reads not_enough_to_say — never a wrong mean, never harder",
    ),
    "evening_checkin::lambdas/coach/evening_checkin.py::write": (
        "2026-11-27",
        "#6294: the one new reader of this row (mcp/tools_development_profile.py) reads `date`/`mood`/`stress` defensively; "
        "see the read row — a shape change degrades it to not_enough_to_say, nothing is stored or published",
    ),
    "habit_scores::mcp/tools_development_profile.py::read": (
        "2026-11-27",
        "#6294 (owner ruling on #6317): reads `date`, `core_done` and `core_known` only — the core set's own day counts "
        "(`health.core_habits.habit_scores_fields`, documented in SCHEMA.md); each passes a numeric coercion and a day with no "
        "known core habit is skipped, so a writer drift leaves fewer than 14 days and the indicator reads not_enough_to_say — "
        "never a wrong fraction, never harder; no habit name is read",
    ),
    "hevy::mcp/tools_development_profile.py::read": (
        "2026-11-27",
        "#6294: does NOT parse the hevy wire shape. Reads through `tools_strength._read_hevy_all_phases` (the ONE sanctioned "
        "cross-phase Hevy read), `normalize_hevy_items` and `strength_helpers.extract_hevy_sessions` (the get_exercise_history "
        "path), then uses `date`, `identity`, `exercise_name` and `best_1rm`. A drift that empties those leaves fewer than 3 "
        "lifts in both windows and the indicator reads not_enough_to_say — owner-only, nothing stored or published",
    ),
    "experiments::mcp/experiment_close.py::read": (
        "2026-11-23",
        "#6209: mcp/experiment_close.py is the close-path body split out of mcp/tools_lifestyle.py (the module-size ceiling); the two are one writer of the experiments row split across two files. experiment_close reads only fields tools_lifestyle.tool_create_experiment writes (sk, start_date, design, baseline_snapshot) and writes exactly one field, `baseline_snapshot`, write-once under attribute_not_exists, which no other module interprets and no PUBLIC reader serves (every public reader projects named fields; site_api_protocols allowlists `analysis` keys) — but owner-only MCP tools that return a whole experiment row do return it. tools_lifestyle now reads the row after experiment_close has written to it (list_experiments / get_experiment_results capture a due baseline through the same module). The create -> capture -> close round trip across both files is pinned by tests/test_lift_outcomes_6209.py.",
    ),
    "experiments::mcp/experiment_close.py::write": (
        "2026-11-23",
        "#6209: mcp/experiment_close.py is the close-path body split out of mcp/tools_lifestyle.py (the module-size ceiling); the two are one writer of the experiments row split across two files. experiment_close reads only fields tools_lifestyle.tool_create_experiment writes (sk, start_date, design, baseline_snapshot) and writes exactly one field, `baseline_snapshot`, write-once under attribute_not_exists, which no other module interprets and no PUBLIC reader serves (every public reader projects named fields; site_api_protocols allowlists `analysis` keys) — but owner-only MCP tools that return a whole experiment row do return it. tools_lifestyle now reads the row after experiment_close has written to it (list_experiments / get_experiment_results capture a due baseline through the same module). The create -> capture -> close round trip across both files is pinned by tests/test_lift_outcomes_6209.py.",
    ),
    "experiments::mcp/tools_lifestyle.py::read": (
        "2026-11-23",
        "#6209: mcp/experiment_close.py is the close-path body split out of mcp/tools_lifestyle.py (the module-size ceiling); the two are one writer of the experiments row split across two files. experiment_close reads only fields tools_lifestyle.tool_create_experiment writes (sk, start_date, design, baseline_snapshot) and writes exactly one field, `baseline_snapshot`, write-once under attribute_not_exists, which no other module interprets and no PUBLIC reader serves (every public reader projects named fields; site_api_protocols allowlists `analysis` keys) — but owner-only MCP tools that return a whole experiment row do return it. tools_lifestyle now reads the row after experiment_close has written to it (list_experiments / get_experiment_results capture a due baseline through the same module). The create -> capture -> close round trip across both files is pinned by tests/test_lift_outcomes_6209.py.",
    ),
    "training_constraints::lambdas/training/note_requests.py::read": (
        "2026-11-08",
        "training_constraints is sk-family partitioned: training.note_requests reads ONLY sk begins_with REQUEST# (read_rows), and the only writers of that family are note_requests.raise_requests (write-once) and note_requests.resolve (the chat's answer, reached from mcp/tools_training_notes.py's answer_request/decline_request actions). variant_rotation writes ROTATION#, tools_training_notes writes DISMISSAL#/DELOAD#/MODE#disruption# families — none starts with REQUEST#, so no other writer's shape can reach this reader; the round trip is one module's own shape, pinned by tests/test_note_requests_5573.py (#5573).",
    ),
    "training_constraints::lambdas/training/variant_rotation.py::write": (
        "2026-11-08",
        "training_constraints is sk-family partitioned: training.note_requests reads ONLY sk begins_with REQUEST# (read_rows), and the only writers of that family are note_requests.raise_requests (write-once) and note_requests.resolve (the chat's answer, reached from mcp/tools_training_notes.py's answer_request/decline_request actions). variant_rotation writes ROTATION#, tools_training_notes writes DISMISSAL#/DELOAD#/MODE#disruption# families — none starts with REQUEST#, so no other writer's shape can reach this reader; the round trip is one module's own shape, pinned by tests/test_note_requests_5573.py (#5573).",
    ),
    "training_constraints::mcp/tools_training_notes.py::write": (
        "2026-11-08",
        "training_constraints is sk-family partitioned: training.note_requests reads ONLY sk begins_with REQUEST# (read_rows), and the only writers of that family are note_requests.raise_requests (write-once) and note_requests.resolve (the chat's answer, reached from mcp/tools_training_notes.py's answer_request/decline_request actions). variant_rotation writes ROTATION#, tools_training_notes writes DISMISSAL#/DELOAD#/MODE#disruption# families — none starts with REQUEST#, so no other writer's shape can reach this reader; the round trip is one module's own shape, pinned by tests/test_note_requests_5573.py (#5573).",
    ),
    "day_grade::lambdas/content/recap_data.py::read": (
        "2026-11-05",
        "Owner ruling 2026-11-05: the recap card's grade is the day_grade record's PUBLIC variant, read ONLY through "
        "health.day_grade_public.public_grade/public_letter — the same module whose stored_fields() both writers "
        "(daily_metrics_compute_lambda.store_day_grade and the daily brief's fallback store_day_grade) store under "
        "`public`. Reader and writers share the one shape by construction (tests/test_character_public_variant.py pins "
        "the round trip); a record without the variant reads as no grade, never as method 1.",
    ),
    "adaptive_mode::lambdas/compute/adaptive_mode_lambda.py::write": (
        "2026-11-03",
        "Owner ruling 2026-11-03 retired the one enrolled PUBLIC reader (/api/ask grounding): the engagement score weights the "
        "private journal at 25%. The remaining readers are the owner's MCP tools. tools_coach_checkin reads date/brief_mode/"
        "mode_label/engagement_score, every one written by store_adaptive_mode (pinned by tests/test_adaptive_mode*.py). "
        "tools_reading reads `mode`/`color`, which the writer does NOT write, so its capacity read always falls back to its "
        "documented YELLOW default: a pre-existing owner-only mismatch, recorded here rather than contracted, for a follow-up.",
    ),
    "measurements::lambdas/training/calibration_cadence.py::read": (
        "2026-10-19",
        "#5061: the cadence reads ONLY the `date` (falling back to the `sk` DATE# suffix) of each tape row, to find when a tape was "
        "last logged; the writer (measurements_ingestion_lambda) writes `sk` = DATE#<session_date> and `date` = session_date in one "
        "put. A drift cannot fabricate a row: an unparseable value is skipped and the kind reads as never logged. Pinned on the real "
        "writer's key shape by tests/test_calibration_cadence_5061.py::test_the_readers_parse_what_the_real_writers_store.",
    ),
    "progress_photos::lambdas/training/calibration_cadence.py::read": (
        "2026-10-19",
        "#5061: the cadence projects only `sk` and `date` of the photo index rows (never `s3_key`), the two fields "
        "progress_capture.store writes with `index_sk(date, pose)` = DATE#<date>#<pose>. Pinned against the REAL writer "
        "(progress_capture.store with a fake S3 and table) by tests/test_calibration_cadence_5061.py::"
        "test_the_readers_parse_what_the_real_writers_store; an unparseable date is skipped, never a photo path read.",
    ),
    "progress_photos::lambdas/coach/progress_capture.py::write": (
        "2026-10-19",
        "#5061: the same seam as the cadence's read, seen from the writer: the index row's `sk` and `date` are what "
        "`calibration_cadence` reads; no other field of the row is read by it. Pinned by "
        "tests/test_calibration_cadence_5061.py::test_the_readers_parse_what_the_real_writers_store.",
    ),
    "hevy::mcp/authoring_input_age.py::read": (
        "2026-10-19",
        "#5085: the authoring gate's input-age check reads ONLY the newest hevy `sk` (ProjectionExpression='sk', "
        "begins_with 'DATE#', Limit=1, descending) and takes the YYYY-MM-DD after 'DATE#'; it reads no attribute. The "
        "writer's sk is hevy_common.normalize_workout's DATE#{date}#WORKOUT#{id}. Pinned two-sided on the writer's real "
        "output by tests/test_authoring_freshness_and_charter_stamp_5085.py::"
        "test_the_hevy_date_read_parses_exactly_the_sk_the_writer_writes.",
    ),
    "strava::lambdas/ingestion/strava_lambda.py::read": (
        "2026-10-18",
        "#4626: strava_lambda reads back its OWN day row (strava_id, zoneN_seconds, hr_recovery, elapsed_time_seconds) to skip "
        "re-fetching unchanged enrichment; the writer of those fields is the same module's _normalize, and enrichment_lambda only "
        "writes enriched_name/enriched_at. Pinned on the real row shape by tests/test_strava_enrichment_reuse_4626.py::"
        "test_reader_parses_exactly_what_normalize_writes; a stale or missing field degrades to the vendor call.",
    ),
    "strava::lambdas/intelligence/labelled_facts.py::read": (
        "2026-10-26",
        "#4580 B-01, re-pointed by #5387: the analyzer's served 30-day workout count reads the strava day rows ONLY through "
        "`training.session_count.count` — the same call /api/training_overview's `workouts_30d` is computed with, so this "
        "reader cannot disagree with that consumer about the row shape; it reads no field of its own. A drift in the strava "
        "writer moves both counts together. tests/test_analyzer_labelled_facts_4580.py pins the gate on the count.",
    ),
    "hevy::lambdas/intelligence/labelled_facts.py::read": ("2026-10-26", REASON_5387_HEVY),
    "hevy::lambdas/intelligence/field_notes_lambda.py::read": ("2026-10-26", REASON_5387_HEVY),
    "whoop::lambdas/ingestion/whoop_cycle_day.py::read": (
        "2026-10-18",
        "#5002: the cycle-id guard reads back ONLY `sk` and `cycle_id` of the neighbouring whoop day rows. Both sides of "
        "`cycle_id` live in the one module: `whoop_cycle_day.cycle_identity` builds the field `whoop_lambda._extract_cycle` "
        "writes, and `cycle_id_filed_elsewhere` beside it reads it back. A drift cannot fabricate a row: an unmatched "
        "name reads as no neighbour holding the id, and the "
        "start-day rule (`cycle_for_day`) still keeps the prior day's cycle off the row. Pinned two-sided on the "
        "archived 2026-10-17/18 payloads by tests/test_whoop_cycle_day_dedup_5002.py (guard removed -> 2 red; "
        "start-day rule removed too -> the 10-18 duplicate is written again).",
    ),
    "whoop::lambdas/web/site_api_physical.py::read": (
        "2026-10-16",
        "#4630: the weekly physical summary reads whoop rows ONLY to hand them to common.metric_truth's steps resolver, "
        "which reads the field the registry's METRIC_TRUTH facet names (step_count). The writer side "
        "(whoop_lambda._set_dec(fields, 'step_count', ...)) and the facet are pinned to agree, with a mutation control, "
        "by tests/test_steps_truth_resolver_4630.py::test_the_facet_fields_are_the_fields_the_writers_write.",
    ),
    "chronicle::lambdas/emails/panelcast_desk.py::read": (
        "2026-10-02",
        "#4536: the Panel's desk path (split out of coach_panel_podcast_lambda for #1665) reads desk_episode_json off "
        "DATE#<week end>, which wednesday_chronicle_lambda._attach_desk_artifacts writes; the pair is proven two-sided "
        "on the real row shape with mutation controls in tests/test_story_desk_wiring.py.",
    ),
    "chronicle::lambdas/emails/wednesday_chronicle_lambda.py::read": (
        "2026-10-02",
        "#4546: the only new direct read is the STORYQ#W<n> send-once marker (get_item by exact key, no attribute read beyond "
        "existence); the week's installment reads still go through chronicle_store. Covered by tests/test_story_desk_wiring.py.",
    ),
    "chronicle::lambdas/emails/wednesday_chronicle_lambda.py::write": (
        "2026-10-02",
        "#4535/#4536/#4533: the desk attaches desk_episode_json / desk_ledger_json (+ budget, findings, phase) to DATE#<week end>; "
        "the readers are coach_panel_podcast_lambda._desk_episode and chronicle_approve_lambda._commit_ledger. The pair is "
        "proven two-sided on the real row shape with mutation controls in tests/test_story_desk_wiring.py.",
    ),
    # #3900 (2026-09-20): the writer gained a write-time `phase`/`cycle` stamp via
    # experiment_stamp_for(); the reader (mcp/tools_coach_intelligence.py) never inspects
    # those keys — it selects rows through with_phase_filter, which IS the contract between
    # them (taxonomy-derived on both sides). The shape the reader depends on
    # (position_summary, predictions, surprises, …) did not change, so there is no field
    # the two sides could disagree about; a PairContract here would pin the filter, which
    # tests/test_tagger_blind_writers_stamp_3900.py already does from the writer's side.
    # #4217 (2026-09-26): the apple_health READ that site_api_freshness.py held since the seed
    # (its `DATATYPE_LIVENESS` sentinel read for the board's `datatypes[]` block) MOVED into
    # health.instrument_presence.datatype_liveness, which the board now delegates to and the
    # coach absence gate reads — one function, two callers. The seed row for the old module
    # left the ledger above (the sweep no longer finds it) and this is that row re-homed, not
    # a new seam: the writer (freshness_checker_lambda) and the reader agree on the sentinel's
    # shape through tests/test_hae_datatype_liveness_468.py + tests/test_persona_registry.py's
    # #4217 block, and the reader's ONLY consumer-facing contract (the absent coach) is the
    # enrolled PairContract "source_freshness -> the absent coach", which travels over the
    # board payload rather than this partition (partition=None by design).
    "apple_health::lambdas/health/instrument_presence.py::read": (
        "2026-09-26",
        "#4217 re-homed the seed row `apple_health::lambdas/web/site_api_freshness.py::read`: the DATATYPE_LIVENESS sentinel "
        "read moved into health.instrument_presence.datatype_liveness (the board delegates to it); the writer/reader shape is "
        "pinned by test_hae_datatype_liveness_468.py, and the reader's contract is the enrolled #4217 PairContract.",
    ),
    "coach_thread::lambdas/intelligence/intelligence_common.py::write": (
        "2026-09-20",
        "#3900 added the write-time phase/cycle stamp to write_coach_thread; the MCP reader selects through "
        "with_phase_filter and reads none of the stamped keys, so the stamp is the contract, not a shape to agree on.",
    ),
    "computed_metrics::lambdas/content/recap_data.py::read": (
        "2026-09-13",
        _RECAP_READ_REASON,
    ),
    "habit_scores::lambdas/content/recap_data.py::read": (
        "2026-09-13",
        _RECAP_READ_REASON,
    ),
    "hevy::lambdas/content/recap_data.py::read": (
        "2026-09-13",
        _RECAP_READ_REASON,
    ),
    "strava::lambdas/content/recap_data.py::read": (
        "2026-09-13",
        _RECAP_READ_REASON,
    ),
    # #3931 (2026-09-20): three TDEE surfaces began reading the `hevy` partition so the
    # lifting energy term can be charged on WORKED-SET time instead of the full logged
    # session duration (rest between sets included). All three read it through ONE shared
    # accessor — `health.tdee.worked_set_seconds` — never inline, and that accessor's
    # dependence on the wire shape (`exercises[].sets[].reps` / `.duration_seconds` /
    # `.type`) is asserted against the shape `lambdas/training/hevy_compiler._set_to_wire`
    # writes in tests/test_tdee_worked_set_3931_behavior.py.
    #
    # VERIFIED (not asserted): the two sides cannot disagree SILENTLY here. The accessor
    # treats every unmatched set row as contributing zero, so a shape drift collapses
    # `sets` to 0, which routes `lifting_energy` to its NAMED fallback branch — the
    # published `basis` string flips from "worked_set_time_from_hevy_set_log…" to
    # "lifting_duration_x0.25_no_set_log" on every calorie surface. That flip is pinned by
    # test_without_a_set_log_the_lifting_duration_is_charged_at_the_stated_work_fraction.
    # A drift changes a published label, not just a number.
    "hevy::lambdas/web/site_api_nutrition.py::read": (
        "2026-09-20",
        _HEVY_WORKED_SET_REASON,
    ),
    "hevy::mcp/tools_health.py::read": (
        "2026-09-20",
        _HEVY_WORKED_SET_REASON,
    ),
    # #4976 (2026-10-18): /api/device_agreement re-pointed from garmin to the Apple Watch. It reads
    # `date` + `resting_heart_rate_apple` only — the one name health_auto_export_lambda's tier-2
    # _METRIC_DEFS writes for Apple RHR (freshness_checker writes no such field). A writer-side
    # rename leaves the reader with NO matching rows, which the endpoint serves as an explicit
    # 'unavailable' with a reason (tests/test_device_agreement.py::test_no_overlap_returns_shaped_unavailable_200)
    # — the two sides can disagree only into an honest absence, never into a wrong number.
    "apple_health::lambdas/web/site_api_freshness.py::read": (
        "2026-10-18",
        "reads resting_heart_rate_apple + date only; a writer rename degrades to an explicit 'unavailable', never a wrong value",
    ),
    # get_advice_link_queue (2026-11-11): owner-facing CONTEXT only, never evidence. Reads `date`, `title`, `duration_sec`,
    # `set_count`, `total_volume_kg` off per-workout rows (sk carries `#WORKOUT#`); every field is read with a default, so a
    # writer rename shows a zero or a blank in a labelled context row and never reaches a stored record or a public surface.
    "hevy::mcp/tools_advice_queue.py::read": (
        "2026-11-11",
        "context-only owner read of five per-workout fields, each defaulted; a writer drift degrades a context row, nothing is stored or published",
    ),
    "hevy::mcp/tools_nutrition.py::read": (
        "2026-09-20",
        _HEVY_WORKED_SET_REASON,
    ),
    # #4025 (2026-09-21): weight_truth_qa.checks() gained an optional `table=` param so
    # the nightly's already-instantiated DDB Table is reused to resolve trailing Whoop
    # history — the fix for a coach narrating a PAST reading BY DATE (e.g. "the 97%
    # recovery reading on September 18th") being judged as a claim about TODAY.
    "whoop::lambdas/operational/weight_truth_qa.py::read": (
        "2026-09-21",
        _WHOOP_HISTORY_READ_REASON,
    ),
    # #4051 (2026-09-22): stage-1 plan_next_session's pain-flag evidence set became the
    # movements PERFORMED in the trailing 28 days (it was a draft routine's exercise list,
    # which is empty before a draft exists — so a flagged, owner-dismissed site read
    # "clear"). That read is what joins tools_plan to the hevy partition.
    "hevy::mcp/tools_plan.py::read": (
        "2026-09-22",
        "#4051: tools_plan does NOT parse the hevy wire shape. `_performed_movements` reads through "
        "`tools_strength._read_hevy_all_phases` (itself already a residue seam, and the ONE sanctioned cross-phase "
        "Hevy read) and `strength_helpers.normalize_hevy_items`, the shared normaliser that gives every field an "
        "explicit default; it then touches only `date`, `exercises[].template_id` and `exercises[].name`. VERIFIED, "
        "not assumed: a writer-side shape drift makes the normaliser yield blocks with an empty template_id/name, "
        "which `_performed_movements` counts as `blocks_without_template_id` and drops — collapsing the evidence set "
        "to zero movements. That is the EMPTY-EVIDENCE path #4051 exists to make loud: the scope reports "
        "`status: none` and the `pain_flag_named_site` row reads `unknown` with `evidence: none — <reason>`, with "
        "the count of dropped blocks named in the payload. So the two sides cannot disagree SILENTLY — a drift turns "
        "the tripwire off BY NAME, it can never turn it green. Pinned by "
        "tests/test_stage1_pain_evidence_4051.py::TestTheEmptyPath::test_no_session_in_the_window_reads_unknown_with_evidence_none "
        "and by test_mutation_control_break_the_derivation_and_the_planted_flag_disappears.",
    ),
    # #4072 (2026-09-22): the readiness_floor tripwire had NO producer — nothing supplied
    # `readiness_low_streak_days`, so it read "no recovery series" with Whoop fresh. Its
    # input is now read from the whoop partition, which is what joins tools_plan to it.
    "whoop::mcp/tools_plan.py::read": (
        "2026-09-22",
        "#4072: `_readiness_low_streak` reads ONLY `sk` (to keep the DATE#<day> daily rows and drop the "
        "DATE#<day>#WORKOUT# rows) and `recovery_score`, through `query_source_cross_phase`. VERIFIED, not assumed: "
        "a writer-side rename of `recovery_score` leaves daily rows with no numeric score, which raises "
        "InputShapeError, and the plan block then reports the input `read_failed (InputShapeError: ...)` and the "
        "readiness_floor row `read_failed` BY NAME — it can never read clear, and it no longer reads a merely "
        "absent `unknown`. A change to the sk scheme empties the daily set and reads `absent` with the window "
        "named. Pinned by tests/test_plan_input_read_state_4072.py::TestReadinessFloorReadsWhoop::"
        "test_a_writer_shape_drift_is_read_failed_not_absent and test_an_empty_window_is_absent_not_failed.",
    ),
    # #4082 (2026-09-23): get_coach_session_packet's `last_session_by_type` shows the newest
    # performed session of each type — the read that joins tools_coach_packet to the hevy partition.
    "hevy::mcp/tools_coach_packet.py::read": (
        "2026-09-23",
        "#4082: `_last_sessions` reads through `tools_strength._read_hevy_all_phases` (the ONE sanctioned "
        "cross-phase Hevy read, itself a residue seam) and parses no set shape of its own: exercises go through "
        "`training.muscle_volume.normalize_hevy_items`, the type through `routine_title.resolve_archetype`, load "
        "through `training_streaks.is_loaded_session` — the shared readers every other consumer uses. Its own keys "
        "are `sk` (the DATE#<day>#WORKOUT#<id> filter) plus display pass-throughs (date, title, workout_uid, "
        "duration_sec, adherence, description), shown verbatim, None visible. VERIFIED, not assumed: a writer-side "
        "sk change leaves rows with no per-workout marker, which raises InputShapeError and the field reports "
        "`read_failed (InputShapeError: ...)` BY NAME — never `absent`. Pinned by "
        "tests/test_coach_session_packet_4082.py::test_a_hevy_key_scheme_drift_is_read_failed_not_absent.",
    ),
    # #4110 (2026-09-24): the three stage-1 Hevy window readers moved VERBATIM out of
    # mcp/tools_plan.py (module-size ceiling) into mcp/plan_hevy_windows.py, and one of them
    # (`_block_workouts`) is new: the v0.3 session sequence's record since the block start.
    "hevy::mcp/plan_draft_evidence.py::read": (
        "2026-09-24",
        "#4161: code MOVED from mcp/tools_plan.py under the #1665 size ratchet, not a new reader. plan_draft_evidence does "
        "NOT parse the hevy wire shape: `_training_streaks` reads through `tools_strength._read_hevy_all_phases` (the ONE "
        "sanctioned cross-phase Hevy read) and `strength_helpers.normalize_hevy_items`, then hands the rows to "
        "`training_streaks.streaks`, whose only field reads are `date`/`sk` and — through `is_loaded_session`, the one "
        "loaded-session definition (#4105) — `exercises[].name` and `exercises[].sets[].{type|set_type, "
        "weight_kg|weight_lbs}`; `_workout_dates` takes dates from `get_workouts`; the per-lift history comes from "
        "`get_exercise_history`'s own session rows. VERIFIED, not assumed: a writer-side rename of the set weight makes "
        "every session unloaded, so `loaded_lifting_streak` reads 0 — and since #4161 the loaded streak is CONTEXT ONLY "
        "(it flags nothing; the fatigue trigger is performance or readiness), so a drift cannot manufacture or suppress a "
        "cut. Pinned by tests/test_training_streaks_4067.py::test_no_loaded_streak_length_flags_since_4161 and "
        "::test_the_evidence_gatherer_reads_load_from_the_sanctioned_hevy_path.",
    ),
    "hevy::mcp/plan_hevy_windows.py::read": (
        "2026-09-24",
        "#4110: plan_hevy_windows does NOT parse the hevy wire shape — each reader turns a date into rows and hands "
        "them on untouched (`_rotation_window`/`_prescription_window` through `mcp.core.query_source_range`, the "
        "`hevy::mcp/tools_plan.py` reads they were before the move; `_block_workouts` through "
        "`tools_strength._read_hevy_all_phases`, the ONE sanctioned cross-phase Hevy read). The field-level consumers "
        "are the training modules: `_block_workouts`' rows reach `session_sequence.completed_sessions`, which reads "
        "only `date`, `tombstone`, `title`, `source_workout_id`/`workout_id`, `start_time` and — through "
        "`training_streaks.is_loaded_session`, the one loaded-session definition (#4105) — `exercises[].name` and "
        "`exercises[].sets[].{type|set_type, weight_kg|weight_lbs}`, accepting both the raw row and the normalised "
        "shape. VERIFIED, not assumed: a writer-side rename of the set weight makes every session unloaded, so the "
        "sequence stops ADVANCING and serves the same session with `advanced_by: null` and the note 'no loaded Hevy "
        "session since the block start' — it can postpone, never skip or double a session, and the stale position is "
        "named on every plan. A failed read is `sequence_unreadable` / week None, never session 1. Pinned by "
        "tests/test_session_sequence_4110.py::test_engine_days_warmup_only_logs_and_rest_days_never_advance, "
        "::test_an_unread_record_is_unknown_never_session_one and "
        "::test_mutation_control_a_walk_that_advances_the_position_reds_the_fixture.",
    ),
    # #4075 decision 4A (2026-09-23): get_training view=load stopped running its own
    # Hevy-blind day model and now reads the hevy partition — but only to hand the rows,
    # untouched, to training_load.daily_training_load, the SAME function daily-metrics-compute
    # feeds (whose hevy read is already in the residue above).
    "hevy::mcp/tools_training.py::read": (
        "2026-09-23",
        "#4075 4A: `_get_training_load` reads no hevy field itself; it passes the rows to "
        "training_load.daily_training_load, the one consumer daily-metrics-compute also feeds, so this seam adds no "
        "second shape to agree on. The shape that consumer depends on (`exercises[].sets[]` with `type`/`reps`/"
        "`duration_sec`/`distance_m`, `start_time`/`end_time`, `duration_sec`, `tombstone`) is pinned key-for-key "
        "from a live SOURCE#hevy read in tests/test_training_load_worked_set_4075.py, and a record with no set log "
        "degrades to the stated work fraction BY NAME (basis `no_set_log_work_fraction`), never to zero.",
    ),
    # #4244 (2026-09-26): the public nutrition door joins the latest day's supplement record
    # into the micronutrient figure it serves — the food-only number was published as
    # "sufficiency" while this partition held Vitamin D 5,000 IU on a day the bar read 5%.
    "supplements::lambdas/web/site_api_nutrition.py::read": (
        "2026-09-26",
        "#4244: site_api_nutrition reads no supplement field itself — it hands the day's row, untouched, to "
        "health.nutrient_intake.nutrient_intake, the ONE consumer the weekly review (emails/nutrition_review_lambda, "
        "already a reader of this partition in the residue above) also feeds, so this seam adds no second shape to "
        "agree on. The shape that consumer depends on is exactly what the writer (habitify_lambda.supplement_bridge) "
        "emits — `supplements[].{name, dose, unit}` — and is pinned from a live SOURCE#supplements read (2026-09-25 "
        "and 2026-09-26 rows) in tests/test_macrofactor_ingestion_behavior.py::test_the_live_wire_row_joins_the_"
        "supplement_record_into_vitamin_d; a writer-side rename of `dose`/`unit` makes every entry unconvertible, "
        "which lands it in `unconverted[]` BY NAME and drops the supplement channel from `channels_counted` — never a "
        "silent zero and never a silent addition (the mutation control in the same module).",
    ),
    # #4311 (2026-09-26): the packet's `today` view — the day a night-before debrief reviews,
    # across Hevy AND Strava, each activity once.
    "hevy::mcp/coach_packet_today.py::read": (
        "2026-09-26",
        "#4311: `read_hevy_day` reads through `tools_strength._read_hevy_all_phases` (the ONE sanctioned "
        "cross-phase Hevy read, itself a residue seam) and parses no set shape of its own: cardio blocks go through "
        "`walking_volume.hevy_sessions`, the time interval through `start_time`/`end_time` exactly as "
        "`walking_volume.hevy_cardio_intervals` reads them, the type through `routine_title.resolve_archetype`, load "
        "through `training_streaks.is_loaded_session` — the same shared readers `hevy::mcp/tools_coach_packet.py::read` "
        "is dispositioned on. Its own keys are `sk` (the DATE#<day>#WORKOUT#<id> filter), `date` (the writer keys the "
        "row by the LOCAL day of the start — `hevy_common.local_date_of_start` — so the Pacific day is read, not "
        "re-derived) and display pass-throughs (title, workout_uid, source_workout_id, duration_sec, exercise_count, "
        "set_count), shown verbatim, None visible. VERIFIED, not assumed: a Hevy read that raises reports the field "
        "`measured` as a FLOOR with `sources.hevy.status = read_failed` BY NAME, and with Strava also unreadable the "
        "field is `read_failed` naming both errors — never `absent`, never an empty day. Pinned by "
        "tests/test_coach_session_packet_4082.py::test_today_is_read_failed_when_neither_source_reads_and_a_floor_when_one_does.",
    ),
    # #4412 (2026-09-29): the hourly rejoin re-reads the last two days' Hevy workout rows.
    "hevy::lambdas/training/cardio_hr_store.py::read": (
        "2026-09-29",
        "#4412: `rejoin_recent` queries the Hevy partition (a literal pk, never a caller-chosen source) and hands each "
        "`#WORKOUT#` row to the pure join `training.cardio_hr`, which reads only the fields `hevy_common.normalize_workout` "
        "writes and the shared cardio readers already depend on: `start_time`/`end_time` (the same instants "
        "`walking_volume.hevy_cardio_intervals` reads), `exercises[].name` through `walking_volume._modality_for_hevy` "
        "(the one counted-name rule), and `sets[].duration_sec|duration_seconds/reps/weight_kg`. VERIFIED, not assumed: "
        "a drift cannot fabricate a heart rate — an unmatched name means no cardio block and `derive` returns None (no "
        "write); an unmatched set shape means no placeable window and the block is `state: unknown` with every HR field "
        "None. Pinned by tests/test_walking_volume_3930.py::test_the_hourly_rejoin_heals_an_unknown_block_once_the_"
        "wearable_lands_and_then_writes_nothing and ::test_the_0925_treadmill_replays_joined_on_the_live_fixture.",
    ),
    # #4412 (2026-10-01): the cardio-HR join also reads the WHOOP workout rows (WHOOP pushes only some to Strava).
    "whoop::lambdas/training/cardio_hr_store.py::read": (
        "2026-10-01",
        "#4412: `_whoop_workouts` queries the WHOOP partition (a literal pk) for `DATE#{day}#WORKOUT#` rows and hands "
        "them, unparsed, to the pure `training.cardio_hr.whoop_activity`, which reads exactly the keys "
        "`whoop_lambda._extract_workout` writes — `start_time`/`end_time` (the API's `start`/`end`, parsed by "
        "`parse_iso_utc`), `average_heart_rate`, `max_heart_rate`, `sport_name`, `workout_id`. VERIFIED, not assumed: "
        "a drift cannot fabricate a heart rate — an unparseable time drops the row (None), and a missing "
        "`average_heart_rate` makes it non-HR-bearing, so the block stays `state: unknown` with avg/max None. The "
        "`zone_{n}_minutes` keys are deliberately NOT read (they read 0 on 135 bpm sessions). Pinned by "
        "tests/test_walking_volume_3930.py::test_the_live_rides_join_through_the_store_and_the_0928_ride_needs_the_"
        "whoop_partition (the live rows).",
    ),
    # #4627 (2026-10-16): THE Zone 2 computation's two new readers (the shared module parses; these only fetch).
    "hevy::lambdas/web/site_api_autonomic.py::read": (
        "2026-10-16",
        "#4627: the read hands Hevy workout rows to the pure `training.zone2_minutes.hevy_cardio_blocks`, which reads only `workout_uid`/`source_workout_id`, `exercises[].name` and `sets[].duration_sec` — the names `hevy_common` writes (VERIFIED against live rows 2026-10-16). The value is reported as cardio minutes and NEVER enters Zone 2, so a drift can only zero `hevy_cardio_minutes`, a visible change. Pinned by tests/test_zone2_shared_computation_4627.py.",
    ),
    "hevy::mcp/tools_correlation.py::read": (
        "2026-10-16",
        "#4627: the read hands Hevy workout rows to the pure `training.zone2_minutes.hevy_cardio_blocks`, which reads only `workout_uid`/`source_workout_id`, `exercises[].name` and `sets[].duration_sec` — the names `hevy_common` writes (VERIFIED against live rows 2026-10-16). The value is reported as cardio minutes and NEVER enters Zone 2, so a drift can only zero `hevy_cardio_minutes`, a visible change. Pinned by tests/test_zone2_shared_computation_4627.py.",
    ),
    "whoop::mcp/tools_correlation.py::read": (
        "2026-10-16",
        "#4627: the read hands Whoop workout sub-rows to the pure `training.zone2_minutes`, which reads only `workout_id`, `start_time`/`end_time`, `vendor_sport_name`/`sport_name` and `zone_{0..5}_minutes` — exactly the names `whoop_lambda._extract_workout` writes through `zone_minutes_from_score` (#4629). VERIFIED against live rows 2026-10-16. A drift cannot fabricate a number: an absent or all-zero zone family makes the recording UNMEASURED (adds nothing to Zone 2, counted in `unmeasured_sessions`). Pinned on the real row shapes by tests/test_zone2_shared_computation_4627.py.",
    ),
    # #4412 (2026-09-29): the cardio-HR join reads the Strava day item's `activities[]`.
    "strava::lambdas/training/cardio_hr_store.py::read": (
        "2026-09-29",
        "#4412: the store hands the Strava day item's `activities` list, unparsed, to the pure join "
        "`training.cardio_hr`, which reads the HR-covered minutes ONLY through `common.activity_overlap.hr_intervals` "
        "(`start_date`, `elapsed_time_seconds`, `average_heartrate`; since 1.1.0 with `lift_is_echo=False`, only the Hevy device is an echo) — the SAME reader the "
        "Hevy-vs-Strava load and calorie de-dup already depend on (#4075/#4158), so there is no second parse of the "
        "time shape to drift. Its own keys are `average_heartrate`/`max_heartrate`/`zone{n}_seconds`/`device_name`, "
        "exactly the names `strava_lambda._normalize` + `_fetch_activity_zones` write. VERIFIED, not assumed: a drift "
        "cannot fabricate a number — an unmatched field makes the activity non-HR-bearing, coverage 0.0 and the block "
        "`state: unknown` with avg/max None (never 0), a visible flip on the stored `cardio_hr` record. Pinned by "
        "tests/test_walking_volume_3930.py::test_no_overlap_or_thin_coverage_is_unknown_never_zero and "
        "::test_the_0925_treadmill_replays_joined_on_the_live_fixture (the live-row fixture).",
    ),
    # #6478 (2026-11-30): the packet's `deviations_last_session` — the last session's off-script choices.
    "hevy::mcp/coach_packet_deviations.py::read": (
        "2026-11-30",
        "#6478: reads through `tools_strength._read_hevy_all_phases` (the ONE sanctioned cross-phase Hevy read, itself a "
        "residue seam) and keys only `sk` (the DATE#<day>#WORKOUT#<id> filter), `date`, `start_time`, `title`, the stored "
        "`adherence` block the writer embeds from `adherence_calc.derive_adherence` (status, matched_routine_id, movements, "
        "missing, extra) and the normalized `exercises[].template_id/name/sets[]` that `hevy_common._normalize_exercise` / "
        "`_normalize_set` write. A drift can only HIDE a deviation, never invent one: no `adherence.status == matched` reads "
        "`absent` with the status named; a renamed template or load key leaves the sets unmatched or their loads None, so no "
        "load, set or added-exercise item is produced; skipped slots come only from the stored `missing`. VERIFIED by "
        "tests/test_session_deviations_6478.py::test_a_writer_side_key_drift_hides_a_deviation_and_never_invents_one and "
        "::test_packet_is_absent_with_a_reason_when_the_last_day_has_no_routine_or_no_session.",
    ),
    # #5187 (2026-10-22): the breakfast nudge reads the apple_health day row's `_rd_protein_hae` map.
    "apple_health::lambdas/emails/protein_nudge_runner.py::read": (
        "2026-10-22",
        "#5187: the runner projects ONE attribute, `_rd_protein_hae`, whose name is imported from the writer "
        "(`ingestion.health_auto_export_protein.RD_FIELD`, the same constant both sides use), and hands the map unparsed to "
        "`health.protein_engine.hae_feeding_rows`, which reads only the entry keys `t` and `g` that the writer stores. A drift cannot "
        "fabricate a number: an entry missing either key is skipped, and no entries means the nudge withholds (`no_same_day_log`). "
        "VERIFIED: tests/test_hae_protein_intraday_5187.py drives the writer's real output through the runner end to end.",
    ),
}

__all__ = ["PAIR_SEAM_RESIDUE", "PAIR_SEAM_DECISIONS", "SEED_DATE"]
