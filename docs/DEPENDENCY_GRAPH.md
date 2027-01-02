# Life Platform — Dependency Graph

> **Status:** canonical · **Owner:** Matthew · **GENERATED — do not hand-edit.**
> This document is a rendering of `model/platform_model.json` (#2845), produced by
> `scripts/generate_platform_model.py` and drift-gated by `tests/test_platform_model_drift.py`:
> CI regenerates and diffs both artifacts on every run, so a hand-edit or a stale commit
> fails the build. Blast-radius queries: `python3 scripts/blast_radius.py --touches <partition>`
> / `--feeds <module>`. Scope cuts are stated in the model's `meta.scope_cuts` and §6 below.

## 1. Scheduled Lambdas (CDK ground truth)

Crons are the CDK `schedule=` strings (fixed UTC, no DST drift — except a schedule marked with its zone, #4284); `resolved` = an
f-string schedule resolved through module constants; `constructed` = built from a
`Schedule.cron(...)` keyword form. Multi-schedule lambdas show every schedule.

| Lambda | Stack | Schedule (UTC) | Resolution |
|--------|-------|----------------|------------|
| `activity-enrichment` | ingestion_stack | `cron(30 8 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `acwr-compute` | compute_stack | `cron(55 9 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `adaptive-mode-compute` | compute_stack | `cron(35 9 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `ai-expert-analyzer` | compute_stack | `cron(0 7 ? * MON *)` (America/Los_Angeles, not UTC) | table |
| `ai-review-pack` | email_stack | `cron(0 11 ? * SUN *)` (America/Los_Angeles, not UTC) | table |
| `anomaly-detector` | compute_stack | `cron(5 8 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `between-chronicle` | email_stack | `cron(0 10 ? * SUN *)` (America/Los_Angeles, not UTC) | table |
| `challenge-generator` | compute_stack | `cron(0 15 ? * SUN *)` (America/Los_Angeles, not UTC) | table |
| `character-sheet-compute` | compute_stack | `cron(50 9 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `chronicle-approve` | email_stack | `cron(0 11 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `chronicle-email-sender` | email_stack | `cron(10 8 ? * WED *)` (America/Los_Angeles, not UTC) | table |
| `circadian-compliance` | compute_stack | `cron(0 19 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `coach-daily-reflection` | compute_stack | `cron(0 12 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `coach-history-summarizer` | compute_stack | `cron(0 10 ? * SUN *)` (America/Los_Angeles, not UTC) + `cron(0 9 ? * MON *)` (America/Los_Angeles, not UTC) + `cron(30 9 ? * MON *)` (America/Los_Angeles, not UTC) | table, table, table |
| `coach-memoir` | compute_stack | `cron(0 8 1 1,4,7,10 ? *)` (America/Los_Angeles, not UTC) | table |
| `coach-nudge` | email_stack | `cron(10 8-22 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `coach-panel-podcast` | email_stack | `cron(0 11 ? * MON,WED *)` (America/Los_Angeles, not UTC) | table |
| `coach-prediction-evaluator` | compute_stack | `cron(0 9 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `coach-vision` | compute_stack | `cron(0 10 ? * MON *)` (America/Los_Angeles, not UTC) | table |
| `daily-brief` | email_stack | `cron(0 10 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `daily-debrief` | email_stack | `cron(0 12 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `daily-insight-compute` | compute_stack | `cron(45 9 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `daily-metrics-compute` | compute_stack | `cron(0 17 * * ? *)` (America/Los_Angeles, not UTC) + `cron(40 9 * * ? *)` (America/Los_Angeles, not UTC) | table, table |
| `dashboard-refresh` | compute_stack | `cron(0 14 * * ? *)` (America/Los_Angeles, not UTC) + `cron(0 18 * * ? *)` (America/Los_Angeles, not UTC) | table, table |
| `dropbox-poll` | ingestion_stack | `rate(2 hours)` | table |
| `eightsleep-data-ingestion` | ingestion_stack | `cron(15 7,9,11,13 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `episode-detect` | compute_stack | `cron(0 10 ? * SUN *)` (America/Los_Angeles, not UTC) | table |
| `evening-nudge` | email_stack | `cron(0 20 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `failure-pattern-compute` | compute_stack | `cron(50 10 ? * SUN *)` (America/Los_Angeles, not UTC) | table |
| `field-notes-generate` | compute_stack | `cron(0 11 ? * SUN *)` (America/Los_Angeles, not UTC) | table |
| `forecast-engine` | compute_stack | `cron(50 9 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `habit-skip-review` | email_stack | `cron(0 9 ? * SAT *)` (America/Los_Angeles, not UTC) | table |
| `habitify-data-ingestion` | ingestion_stack | `cron(5 * * * ? *)` | table |
| `hevy-backfill` | ingestion_stack | `cron(0 * * * ? *)` + `cron(30 11 * * ? *)` (America/Los_Angeles, not UTC) + `cron(40 6 * * ? *)` (America/Los_Angeles, not UTC) | table, table, table |
| `hevy-restamp` | operational_stack | `cron(0 11 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `hevy-routine-cron` | operational_stack | `cron(30 6 ? * SUN *)` (America/Los_Angeles, not UTC) | table |
| `hypothesis-engine` | compute_stack | `cron(0 12 ? * SUN *)` (America/Los_Angeles, not UTC) | table |
| `inter-coach-dialogue` | compute_stack | `cron(0 11 ? * SUN *)` (America/Los_Angeles, not UTC) | table |
| `journal-analyzer` | compute_stack | `cron(0 3 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `journal-enrichment` | ingestion_stack | `cron(30 7 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `life-platform-ai-quality-canary` | operational_stack | `cron(20 9 ? * MON,WED,FRI *)` (America/Los_Angeles, not UTC) | table |
| `life-platform-alert-digest` | operational_stack | `cron(0 8 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `life-platform-canary` | operational_stack | `rate(4 hours)` | table |
| `life-platform-coherence-sentinel` | operational_stack | `cron(45 11 ? * * *)` (America/Los_Angeles, not UTC) | table |
| `life-platform-cost-governor` | operational_stack | `cron(0 1/8 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `life-platform-data-export` | operational_stack | `cron(0 3 1 * ? *)` (America/Los_Angeles, not UTC) | table |
| `life-platform-data-reconciliation` | operational_stack | `cron(30 0 ? * MON *)` (America/Los_Angeles, not UTC) | table |
| `life-platform-delete-user-data` | operational_stack | `cron(0 1 ? * MON *)` (America/Los_Angeles, not UTC) | table |
| `life-platform-dlq-consumer` | operational_stack | `rate(6 hours)` | table |
| `life-platform-freshness-checker` | operational_stack | `cron(45 9 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `life-platform-permanence` | operational_stack | `cron(0 23 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `life-platform-qa-smoke` | operational_stack | `cron(30 11 ? * * *)` (America/Los_Angeles, not UTC) + `cron(45 11 * * ? *)` (America/Los_Angeles, not UTC) + `cron(45 23 * * ? *)` (America/Los_Angeles, not UTC) | table, table, table |
| `life-platform-traffic-digest` | operational_stack | `cron(0 9 ? * MON *)` (America/Los_Angeles, not UTC) | table |
| `milestone-digest` | email_stack | `cron(15 10 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `monday-compass` | email_stack | `cron(0 8 ? * MON *)` (America/Los_Angeles, not UTC) | table |
| `monthly-digest` | email_stack | `cron(0 9 ? * 1#1 *)` (America/Los_Angeles, not UTC) | table |
| `notion-journal-ingestion` | ingestion_stack | `cron(0 7,14,20 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `nutrition-review` | email_stack | `cron(0 10 ? * SAT *)` (America/Los_Angeles, not UTC) | table |
| `og-image-generator` | operational_stack | `cron(30 12 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `partner-weekly-email` | email_stack | `cron(30 10 ? * 1 *)` (America/Los_Angeles, not UTC) | table |
| `personal-baselines-compute` | compute_stack | `cron(0 1 1 * ? *)` (America/Los_Angeles, not UTC) | table |
| `pipeline-health-check` | operational_stack | `cron(10 10 * * ? *)` (America/Los_Angeles, not UTC) + `cron(30 7,11,15,19,23 * * ? *)` (America/Los_Angeles, not UTC) + `cron(58 9 * * ? *)` (America/Los_Angeles, not UTC) | table, table, table |
| `reading-recall-sweep` | operational_stack | `cron(0 9 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `recap-card-generator` | operational_stack | `cron(30 12 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `scenario-explorer` | compute_stack | `cron(10 5 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `site-stats-refresh` | operational_stack | `cron(0 12 * * ? *)` (America/Los_Angeles, not UTC) + `cron(0 16 * * ? *)` (America/Los_Angeles, not UTC) + `cron(0 20 * * ? *)` (America/Los_Angeles, not UTC) + `cron(0 8 * * ? *)` (America/Los_Angeles, not UTC) | table, table, table, table |
| `social-enrichment` | ingestion_stack | `cron(45 7 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `state-of-matthew` | compute_stack | `cron(30 12 ? * SUN *)` (America/Los_Angeles, not UTC) | table |
| `strava-data-ingestion` | ingestion_stack | `cron(10 5-22 * * ? *)` (America/Los_Angeles, not UTC) + `cron(20 10 * * ? *)` (America/Los_Angeles, not UTC) | table, table |
| `subscriber-onboarding` | email_stack | `cron(5 10 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `telegram-coach-worker` | serve_stack | `cron(0 20 * * ? *)` (America/Los_Angeles, not UTC) + `cron(0 9 * * ? *)` (America/Los_Angeles, not UTC) + `cron(15 10 ? * MON-FRI *)` (America/Los_Angeles, not UTC) | table, table, table |
| `todoist-data-ingestion` | ingestion_stack | `cron(0 7 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `voice-fidelity-harness` | compute_stack | `cron(0 8 1 * ? *)` (America/Los_Angeles, not UTC) | table |
| `weather-data-ingestion` | ingestion_stack | `cron(0 7,19 * * ? *)` (America/Los_Angeles, not UTC) | table |
| `wednesday-chronicle` | email_stack | `cron(0 18 ? * TUE *)` (America/Los_Angeles, not UTC) + `cron(0 8 ? * WED *)` (America/Los_Angeles, not UTC) + `cron(0 9 ? * MON *)` (America/Los_Angeles, not UTC) | table, table, table |
| `weekly-correlation-compute` | compute_stack | `cron(30 11 ? * SUN *)` (America/Los_Angeles, not UTC) | table |
| `weekly-digest` | email_stack | `cron(0 9 ? * SUN *)` (America/Los_Angeles, not UTC) | table |
| `weekly-plate` | email_stack | `cron(0 19 ? * FRI *)` (America/Los_Angeles, not UTC) | table |
| `weekly-signal` | email_stack | `cron(30 9 ? * SUN *)` (America/Los_Angeles, not UTC) | table |
| `whoop-data-ingestion` | ingestion_stack | `cron(0 5,9,13,17,21 * * ? *)` (America/Los_Angeles, not UTC) + `cron(20 11 * * ? *)` (America/Los_Angeles, not UTC) + `cron(30 10 * * ? *)` (America/Los_Angeles, not UTC) | table, table, table |
| `withings-data-ingestion` | ingestion_stack | `cron(5 7,10,14,17 * * ? *)` (America/Los_Angeles, not UTC) | table |

**Unscheduled lambdas (27)** — webhook/S3-trigger/invoked-on-demand: `bluesky-social-ingestion`, `chronicle-podcast`, `coach-computation-engine`, `coach-ensemble-digest`, `coach-narrative-orchestrator`, `coach-observatory-renderer`, `coach-quality-gate`, `coach-recommendation-writer`, `coach-state-updater`, `elena-state-updater`, `email-subscriber`, `food-delivery-ingestion`, `health-auto-export-webhook`, `inbound-auth-gate`, `insight-email-parser`, `life-platform-key-rotator`, `life-platform-og-image`, `life-platform-remediation-dispatcher`, `life-platform-site-api`, `life-platform-site-api-ai`, `macrofactor-data-ingestion`, `mastodon-social-ingestion`, `measurements-ingestion`, `progress-viewer`, `reading-cover-pipeline`, `telegram-webhook`, `youtube-social-ingestion`

## 2. DynamoDB Partitions (ADR-077 census)

### cross_phase (29)

`benchmarks`, `calibration`, `checkin_intake_pairs`, `chronicling`, `clinical`, `coach_corrections`, `coach_recommendations`, `coach_vision`, `dexa`, `effect_fits`, `eyeball_estimate`, `fitness_tests`, `genome`, `labs`, `may_tracker`, `milestones`, `mobility`, `nutrition_titration`, `progress_photos`, `public_corrections`, `recall_embeddings`, `research_findings`, `structured_predictions`, `subscribers`, `supplements`, `training_constraints`, `training_reference`, `weekly_checkin`, `weight_episodes`

### experiment_scoped (38)

`achievements`, `adaptive_mode`, `ai_analysis`, `anomalies`, `centenarian_progress`, `challenges`, `character_receipt`, `character_sheet`, `chronicle`, `circadian`, `coach_actions`, `computed_insights`, `computed_metrics`, `decisions`, `diary_claims`, `diary_reactions`, `discovery_annotations`, `early_warning_flag`, `engagement_state`, `experiments`, `field_notes`, `field_notes_held`, `forecast`, `habit_scores`, `hypotheses`, `illness_triad_flag`, `insights`, `ledger`, `nutrition_review`, `panelcast`, `protocols`, `public_forecast`, `recap_cards`, `rewards`, `scenarios`, `state_of_matthew`, `weekly_correlations`, `what_changed`

### raw_timeseries (44)

`apple_health`, `bluesky`, `day_grade`, `eightsleep`, `evening_checkin`, `evening_ritual`, `exposures`, `felt_probe`, `flourishing`, `food_delivery`, `food_responses`, `garmin`, `habit_causality`, `habitify`, `hevy`, `instagram`, `interactions`, `journal_quotes`, `life_events`, `macrofactor`, `macrofactor_meals`, `macrofactor_workouts`, `mastodon`, `measurements`, `mood`, `morning_note`, `notion`, `owner_words`, `private_intake`, `ruck_log`, `sick_days`, `state_of_mind`, `strava`, `temptations`, `tiktok`, `time_affluence`, `todoist`, `training_notes`, `travel`, `weather`, `whoop`, `withings`, `x`, `youtube`

### system_state (22)

`brief_trial`, `coach_gen_cache`, `composite_scores`, `deletion_log`, `dropbox_tracker`, `email_digest`, `email_log`, `experiment_suggestions`, `google_calendar`, `health_check`, `hevy_id_map`, `ingest_liveness`, `journal_analysis`, `named_human_contact`, `outbound_format`, `pending_writes`, `personal_baselines`, `qa_hook_matrix`, `qa_predict_dark`, `reader_feedback`, `routine_index`, `sleep_unified`

## 3. Consumer Edges (module → partition)

824 edges from the two-pass AST sweep (#2805 mechanism). Directions:
`read` (query/get/seam call), `write` (put/update/delete), `unknown` (partition
reference outside a recognized call). Site resolution is counted in §6 — a partition
built from a runtime variable is tagged dynamic in the model, never guessed.

### Writers and readers per partition

| Partition | Writers | Readers |
|-----------|---------|---------|
| `achievements` | — | — |
| `adaptive_mode` | adaptive_mode_lambda.py | tools_coach_checkin.py, tools_reading.py |
| `ai_analysis` | ai_expert_analyzer_lambda.py | ai_expert_analyzer_lambda.py, chronicle_data.py, coherence_sentinel_lambda.py, site_api_coach_narrative.py, site_api_coach_stance.py, state_of_matthew_lambda.py |
| `anomalies` | anomaly_detector_lambda.py | anomaly_detector_lambda.py, daily_brief_lambda.py |
| `apple_health` | freshness_checker_lambda.py, health_auto_export_lambda.py | ai_expert_analyzer_lambda.py, evening_nudge_lambda.py, freshness_checker_lambda.py, health_auto_export_lambda.py, instrument_presence.py, protein_nudge_runner.py, qa_smoke_lambda.py, site_api_autonomic.py, site_api_biomarkers.py, site_api_body.py, site_api_fingerprint.py, site_api_freshness.py, site_api_journey.py, site_api_meals.py, site_api_mind.py, site_api_physical.py, site_api_pulse.py, site_api_rollups.py, site_api_training.py, site_stats_refresh_lambda.py, tools_cgm.py, tools_correlation.py, tools_health.py, tools_lifestyle.py, tools_training.py |
| `benchmarks` | — | site_api_training.py |
| `brief_trial` | site_api_brief_response.py | site_api_brief_response.py |
| `calibration` | — | state_of_matthew_lambda.py |
| `centenarian_progress` | weekly_correlation_compute_lambda.py | — |
| `challenges` | challenge_generator_lambda.py, character_sheet_lambda.py | challenge_generator_lambda.py, site_api_social_challenges.py |
| `character_receipt` | — | qa_smoke_lambda.py, site_api_character.py |
| `character_sheet` | — | challenge_generator_lambda.py, coherence_sentinel_lambda.py, field_notes_lambda.py, monday_compass_lambda.py, site_api_ai_context.py, site_api_character.py, site_api_fulfillment.py, site_api_mind.py, site_api_rollups.py, site_stats_refresh_lambda.py, spiral_breaker.py |
| `checkin_intake_pairs` | — | checkin_intake_pairs.py, nudge_ledger_qa.py |
| `chronicle` | chronicle_approve_lambda.py, chronicle_email_sender_lambda.py, chronicle_store.py, wednesday_chronicle_lambda.py | ask_retrieval.py, chronicle_approve_lambda.py, chronicle_data.py, chronicle_email_sender_lambda.py, chronicle_podcast_lambda.py, chronicle_store.py, coach_panel_podcast_lambda.py, panelcast_desk.py, site_api_coach_narrative.py, site_writer.py, wednesday_chronicle_lambda.py |
| `circadian` | circadian_compliance_lambda.py | — |
| `clinical` | — | — |
| `coach_actions` | intelligence_common.py | intelligence_common.py |
| `coach_corrections` | coach_corrections.py | coach_corrections.py |
| `coach_credibility` | — | intelligence_common.py |
| `coach_gen_cache` | generation_cache.py | generation_cache.py |
| `coach_recommendations` | — | — |
| `coach_thread` | intelligence_common.py, training_notes.py | tools_coach_intelligence.py |
| `coach_vision` | — | coach_vision.py |
| `computed_insights` | daily_brief_lambda.py, daily_insight_compute_lambda.py | daily_insight_compute_lambda.py, weekly_signal_lambda.py |
| `computed_metrics` | acwr_compute_lambda.py, daily_metrics_compute_lambda.py | ai_calls.py, ai_expert_analyzer_lambda.py, ai_output_validator.py, anomaly_detector_lambda.py, coach_nudge_lambda.py, coherence_sentinel_lambda.py, daily_debrief_lambda.py, field_notes_lambda.py, monday_compass_lambda.py, recap_data.py, site_api_discovery.py, site_api_habits.py, tools_health.py, tools_training.py, weekly_digest_lambda.py |
| `day_grade` | daily_brief_lambda.py, daily_metrics_compute_lambda.py | adaptive_mode_lambda.py, coherence_sentinel_lambda.py, monday_compass_lambda.py, recap_data.py |
| `decisions` | — | site_api_thirdwall.py, tools_coach_recommendations.py |
| `deletion_log` | delete_user_data_lambda.py | — |
| `dexa` | — | ai_expert_analyzer_lambda.py, calibration_cadence.py, nutrition_review_lambda.py, shared_quantities.py, site_api_physical.py |
| `diary_claims` | tools_journal.py | site_api_diary.py, tools_coach_intelligence.py |
| `diary_reactions` | coach_diary_reaction.py | coach_diary_reaction.py, site_api_thirdwall.py |
| `discovery_annotations` | — | site_api_journey.py |
| `dropbox_tracker` | dropbox_poll_lambda.py | dropbox_poll_lambda.py |
| `early_warning_flag` | — | — |
| `effect_fits` | — | — |
| `eightsleep` | — | ai_expert_analyzer_lambda.py, site_api_sleep.py, tools_health.py, tools_nutrition.py, tools_training.py |
| `email_digest` | between_chronicle_lambda.py | between_chronicle_lambda.py |
| `email_log` | ai_review_pack_lambda.py, anomaly_detector_lambda.py, between_chronicle_lambda.py, chronicle_email_sender_lambda.py, chronicle_store.py, daily_brief_lambda.py, evening_nudge_lambda.py, insight_email_parser_lambda.py, milestone_digest_lambda.py, monday_compass_lambda.py, nutrition_review_lambda.py, partner_email_lambda.py, weekly_digest_lambda.py, weekly_plate_lambda.py, weekly_signal_lambda.py | ai_review_pack_lambda.py, anomaly_detector_lambda.py, between_chronicle_lambda.py, daily_brief_lambda.py, evening_nudge_lambda.py, insight_email_parser_lambda.py, milestone_digest_lambda.py, monday_compass_lambda.py, nutrition_review_lambda.py, partner_email_lambda.py, send_ledger.py, weekly_digest_lambda.py, weekly_plate_lambda.py, weekly_signal_lambda.py |
| `engagement_state` | adaptive_mode_lambda.py | ai_expert_analyzer_lambda.py, character_sheet_lambda.py, coach_chat_grounding.py, coach_panel_podcast_lambda.py, daily_brief_lambda.py, daily_debrief_lambda.py, monday_compass_lambda.py, monthly_digest_lambda.py, site_api_ai_context.py, site_api_freshness.py, state_of_matthew_lambda.py, tools_coach_checkin.py, weekly_digest_lambda.py |
| `evening_checkin` | evening_checkin.py | evening_checkin.py, tools_development_profile.py |
| `evening_ritual` | — | site_api_fulfillment.py |
| `experiment_suggestions` | site_api_social_experiments.py | — |
| `experiments` | experiment_close.py, tools_lifestyle.py | ai_expert_analyzer_lambda.py, chronicle_data.py, coach_nudge_lambda.py, daily_insight_compute_lambda.py, experiment_close.py, site_api_discovery.py, site_api_protocols.py, site_api_rollups.py, tools_lifestyle.py |
| `exposures` | — | — |
| `eyeball_estimate` | — | — |
| `felt_probe` | — | site_api_fulfillment.py |
| `field_notes` | field_notes_lambda.py, tools_lifestyle.py | ai_expert_analyzer_lambda.py, chronicle_data.py, field_notes_lambda.py, site_api_thirdwall.py, tools_lifestyle.py |
| `field_notes_held` | field_notes_lambda.py | — |
| `fitness_tests` | fitness_tests.py | — |
| `flourishing` | flourishing.py | theme_river.py, tools_journal.py |
| `food_delivery` | food_delivery_lambda.py | digest_utils.py, site_api_meals.py, site_api_nutrition.py |
| `food_responses` | — | — |
| `forecast` | forecast_engine_lambda.py | ai_calls.py, site_api_foresight.py, state_of_matthew_lambda.py |
| `garmin` | — | ai_expert_analyzer_lambda.py, site_api_fingerprint.py, site_api_physical.py, site_api_pulse.py, site_api_training.py |
| `genome` | — | nutrition_review_lambda.py |
| `habit_causality` | — | site_api_habits.py |
| `habit_scores` | daily_brief_lambda.py, daily_metrics_compute_lambda.py | adaptive_mode_lambda.py, coach_prediction_evaluator.py, failure_pattern_compute_lambda.py, monday_compass_lambda.py, recap_data.py, site_api_ai_context.py, site_api_habits.py, tools_development_profile.py |
| `habitify` | — | ai_expert_analyzer_lambda.py, habitify_lambda.py, intelligence_common.py, journal_analyzer_lambda.py, site_api_data.py, site_api_nutrition.py, tools_advice_queue.py, tools_development_profile.py |
| `health_check` | pipeline_health_check_lambda.py | site_api_status.py |
| `hevy` | hevy_common.py | ai_expert_analyzer_lambda.py, authoring_input_age.py, cardio_hr_store.py, coach_packet_deviations.py, coach_packet_today.py, daily_metrics_compute_lambda.py, field_notes_lambda.py, labelled_facts.py, plan_draft_evidence.py, plan_hevy_windows.py, recap_data.py, site_api_autonomic.py, site_api_nutrition.py, site_api_pulse.py, site_api_training.py, tools_advice_queue.py, tools_coach_packet.py, tools_correlation.py, tools_development_profile.py, tools_health.py, tools_nutrition.py, tools_plan.py, tools_strength.py, tools_training.py, tools_training_notes.py, training_notes.py, vacation_fund.py |
| `hevy_id_map` | routine_repo.py | routine_repo.py |
| `hypotheses` | hypothesis_engine_lambda.py | challenge_generator_lambda.py, state_of_matthew_lambda.py, tools_lifestyle.py |
| `ingest_liveness` | pipeline_health_check_lambda.py | — |
| `insights` | insight_email_parser_lambda.py, tools_lifestyle.py | site_api_ledger.py, tools_lifestyle.py |
| `intelligence_quality` | — | site_api_foresight.py, tools_data.py |
| `interactions` | — | site_api_fulfillment.py, site_api_mind.py, tools_social.py |
| `journal` | — | site_api_rollups.py |
| `journal_analysis` | — | ai_expert_analyzer_lambda.py, hypothesis_engine_lambda.py |
| `journal_quotes` | tools_journal.py | site_api_diary.py, site_api_thirdwall.py |
| `labs` | — | ai_expert_analyzer_lambda.py, calibration_cadence.py, nutrition_review_lambda.py |
| `ledger` | — | site_api_ledger.py |
| `life_events` | — | — |
| `macrofactor` | — | ai_expert_analyzer_lambda.py, freshness_checker_lambda.py, fuel_loop.py, nutrition_micronutrients.py, protein_nudge_runner.py, recap_data.py, site_api_body.py, site_api_meals.py, site_api_nutrition.py, site_api_pulse.py, site_api_rollups.py, site_api_sleep.py, site_stats_refresh_lambda.py, tools_advice_queue.py, tools_health.py, tools_labs.py, tools_nutrition.py, weekly_digest_extractors.py |
| `macrofactor_meals` | — | — |
| `macrofactor_workouts` | — | — |
| `may_tracker` | — | may_tracker.py |
| `measurements` | measurements_ingestion_lambda.py | ai_expert_analyzer_lambda.py, calibration_cadence.py, site_api_physical.py, tools_tape.py |
| `milestones` | — | — |
| `mobility` | mobility_repo.py | mobility_repo.py |
| `morning_note` | site_api_social_note.py | morning_note.py |
| `notion` | freshness_checker_lambda.py, notion_lambda.py | adaptive_mode_lambda.py, circadian_compliance_lambda.py, daily_insight_compute_lambda.py, daily_metrics_compute_lambda.py, evening_nudge_lambda.py, field_notes_lambda.py, freshness_checker_lambda.py, intelligence_common.py, notion_lambda.py, tools_journal.py, tools_social_connection.py |
| `nutrition_review` | nutrition_review_lambda.py | nutrition_review_lambda.py |
| `nutrition_titration` | titration.py | titration.py |
| `owner_words` | — | owner_words.py |
| `panelcast` | coach_panel_podcast_lambda.py, podcast_script_v2.py | coach_panel_podcast_lambda.py, podcast_script_v2.py, site_api_coach_ledger.py |
| `pending_writes` | — | — |
| `platform_memory` | daily_insight_compute_lambda.py, failure_pattern_compute_lambda.py, hypothesis_engine_lambda.py, weekly_plate_lambda.py | daily_insight_compute_lambda.py, weekly_plate_lambda.py |
| `private_intake` | — | intake_response.py |
| `progress_photos` | progress_capture.py | calibration_cadence.py, progress_capture.py |
| `protocols` | — | site_api_protocols.py |
| `public_forecast` | — | — |
| `qa_hook_matrix` | hook_liveness_qa.py | — |
| `qa_predict_dark` | qa_smoke_lambda.py | qa_smoke_lambda.py |
| `reader_feedback` | site_api_social_engage.py | — |
| `recall_embeddings` | — | — |
| `recap_cards` | recap_card_lambda.py | recap_card_lambda.py |
| `research_findings` | — | — |
| `rewards` | — | — |
| `routine_index` | routine_repo.py | routine_repo.py, routine_title.py, site_api_protocols.py |
| `ruck_log` | — | — |
| `scenarios` | — | site_api_foresight.py |
| `sick_days` | sick_day_checker.py, tools_sick_days.py | sick_day_checker.py, tools_sick_days.py |
| `state_of_matthew` | — | site_api_foresight.py |
| `strava` | enrichment_lambda.py | ai_expert_analyzer_lambda.py, cardio_hr_store.py, enrichment_lambda.py, intelligence_common.py, labelled_facts.py, monthly_digest_lambda.py, recap_data.py, site_api_autonomic.py, site_api_nutrition.py, site_api_physical.py, site_api_pulse.py, site_api_training.py, site_api_vitals_depth.py, site_stats_refresh_lambda.py, strava_lambda.py, tools_benchmark.py, tools_correlation.py, tools_health.py, tools_nutrition.py, tools_training.py, vacation_fund.py |
| `structured_predictions` | — | — |
| `subscribers` | canary_lambda.py, delete_user_data_lambda.py, email_subscriber_lambda.py | canary_lambda.py, delete_user_data_lambda.py, email_subscriber_lambda.py, site_api_social.py, site_api_social_engage.py, site_api_social_ladder.py, subscriber_onboarding_lambda.py, weekly_digest_lambda.py |
| `supplements` | habitify_lambda.py | habitify_lambda.py, site_api_nutrition.py, site_api_protocols.py |
| `temptations` | — | site_api_mind.py |
| `time_affluence` | — | — |
| `todoist` | — | daily_insight_compute_lambda.py, intelligence_common.py, site_api_fulfillment.py, site_api_sleep.py, tools_todoist.py |
| `training_constraints` | tools_training_notes.py, variant_rotation.py | note_requests.py |
| `training_notes` | training_notes_llm.py | tools_training_notes.py, training_notes_llm.py |
| `training_reference` | — | episode_detect_lambda.py, site_api_nutrition.py, site_api_training.py |
| `travel` | — | anomaly_detector_lambda.py, character_rest.py, tools_development_profile.py, tools_lifestyle.py |
| `weather` | tools_lifestyle.py | tools_lifestyle.py |
| `weekly_checkin` | — | — |
| `weekly_correlations` | weekly_correlation_compute_lambda.py | ai_expert_analyzer_lambda.py, daily_insight_compute_lambda.py, site_api_ai_context.py, site_api_discovery.py, site_api_journey.py, site_api_ledger.py, weekly_correlation_compute_lambda.py |
| `weight_episodes` | — | — |
| `what_changed` | weekly_correlation_compute_lambda.py | between_chronicle_lambda.py, site_api_ai_context.py, site_api_ledger.py, weekly_correlation_compute_lambda.py |
| `whoop` | whoop_lambda.py | ai_expert_analyzer_lambda.py, cardio_hr_store.py, enrichment_lambda.py, failure_pattern_compute_lambda.py, hevy_restamp_lambda.py, intake_response.py, monday_compass_lambda.py, site_api_autonomic.py, site_api_body.py, site_api_fingerprint.py, site_api_freshness.py, site_api_lambda.py, site_api_nutrition.py, site_api_physical.py, site_api_pulse.py, site_api_rollups.py, site_api_sleep.py, site_api_training.py, tools_correlation.py, tools_health.py, tools_hevy_routine.py, tools_plan.py, tools_training.py, weight_truth_qa.py, whoop_cycle_day.py, whoop_lambda.py |
| `withings` | — | ai_expert_analyzer_lambda.py, progress_viewer_lambda.py, recap_data.py, rhythm_channel.py, site_api_body.py, site_api_coach_profile.py, site_api_journey.py, site_api_nutrition.py, site_api_pulse.py, site_api_rollups.py, site_api_sleep.py, site_stats_refresh_lambda.py, tools_benchmark.py, tools_development_profile.py, tools_health.py, tools_nutrition.py, withings_lambda.py |
| `zone2_efficiency` | weekly_correlation_compute_lambda.py | — |

## 4. MCP Layer

**101 tools across 50 modules** (AST-counted from `mcp/registry.py`;
the same counter `deploy/sync_doc_metadata.py` uses). MCP modules appear in §3 as
readers under the `life-platform-mcp` lambda.

## 4b. Producer/Consumer Contracts (#2847)

The registry of pairs this platform KNOWS must agree (#2847 box 2). For each, the real
producer's output is round-tripped through the real consumer, then a disagreement is
injected into BOTH sides (`tests/test_pair_contract_sweep_2847.py`). Enrolling a pair is
one registry entry in `tests/pair_contract_registry.py`. **Floor** = named in
`KNOWN_MUST_AGREE_PAIRS` (only ever grows); **Enrolled** = a live `PairContract` backs it —
a floor row reading `no` is a rotted registry entry. Ratchet: `ENROLLED_FLOOR` = 16.
See `meta.scope_cuts` for why this is not a census of every must-agree pair.

| Pair | Producer | Consumer | Partition | Mutations | Floor | Enrolled |
|------|----------|----------|-----------|-----------|-------|----------|
| ai_analysis EXPERT# -> observatory card journaling prompt | `intelligence.ai_expert_analyzer_lambda::generate_and_cache` | `coach.coach_observatory_renderer::journaling_prompt_for_domain` | `ai_analysis` | 3 | yes | yes |
| apple_workouts map -> /api/zone2 Apple leg | `ingestion.health_auto_export_workouts::write_apple_workouts` | `web.site_api_autonomic::_compute_zone2_breakdown` | `apple_health` | 4 | yes | yes |
| apple_workouts map -> MCP get_zone2_breakdown Apple leg | `ingestion.health_auto_export_workouts::write_apple_workouts` | `mcp.tools_correlation::tool_get_zone2_breakdown` | `apple_health` | 3 | yes | yes |
| apple_workouts map -> MCP periodization weekly Zone 2 | `ingestion.health_auto_export_workouts::write_apple_workouts` | `mcp.tools_training::_zone2_by_iso_week` | `apple_health` | 3 | yes | yes |
| coach PREDICTION# graded row -> ledger line (latest_checked) | `coach.coach_prediction_evaluator::_update_prediction_status` | `coach.latest_checked::for_coach` | — | 5 | yes | yes |
| coach PREDICTION# resolutions -> the one record (K of N through <day>) | `coach.dispute_docket::_write_docket_prediction` | `coach.coach_record::record_from_rows` | — | 4 | yes | yes |
| coach grade correction -> the record, the Brier pair and the clean count read the corrected grade | `coach.grade_corrections::apply_correction` | `coach.coach_record::record_from_rows` | — | 3 | no | yes |
| computed_metrics -> canonical facts | `compute.daily_metrics_compute_lambda::store_computed_metrics` | `experiment.canonical_facts::build_canonical_facts` | `computed_metrics` | 4 | yes | yes |
| computed_metrics -> site-stats-refresh tier0_streak | `compute.daily_metrics_compute_lambda::store_computed_metrics` | `web.site_stats_refresh_lambda::resolve_tier0_streak` | `computed_metrics` | 3 | yes | yes |
| engagement_state -> /api/presence | `content.engagement_core::compute_public_presence` | `web.site_api_freshness::presence` | `engagement_state` | 5 | yes | yes |
| engagement_state public projection -> /api/ask grounding presence | `content.engagement_core::compute_public_presence` | `web.site_api_ai_context::_ask_fetch_computed_reads` | `engagement_state` | 3 | yes | yes |
| input_manifest -> character page projection | `common.input_manifest::build_input_manifest` | `web.site_api_character::_public_input_manifest` | `computed_metrics` | 4 | yes | yes |
| morning note row -> the coach fact | `web.site_api_social_note::_handle_morning_note` | `coach.morning_note::coach_fact` | `morning_note` | 6 | yes | yes |
| public_stats.json -> fingerprint broadcast projection | `content.site_writer::write_public_stats` | `content.fingerprint_broadcast::project_public` | — | 4 | yes | yes |
| send_ledger row -> replay guard + status page | `common.send_ledger::record_sent` | `common.send_ledger::already_sent` | — | 3 | yes | yes |
| source_freshness -> the absent coach (engine gate + v7 darkCoaches) | `web.site_api_freshness::source_freshness` | `health.instrument_presence::absent_coaches` | — | 5 | yes | yes |

## 5. Alarms + Routing

Every alarm whose name is a literal at its declaring call (explicit `alarm_name=`, a
positional local-factory call, or a `composite_alarm_name=`), with the SNS routing class
traced through the stack, the factory body under that call's own arguments, or the
helper the alarm variable is handed to. `via-composite` = the member routes nowhere
itself; its composite does. `unresolved` is stated, never guessed.

Routing: digest 112 · digest+paging 2 · digest+urgent 12 · paging 2 · paging+urgent 2 · urgent 26 · via-composite 3 — of 159 alarms (4 composite)

| Alarm | Stack | Kind | Routing | Via | Audience |
|-------|-------|------|---------|-----|----------|
| `ai-canary-blind` | monitoring_stack | metric | digest+urgent | factory:_alarm | reader |
| `ai-canary-heartbeat` | monitoring_stack | metric | digest+urgent | factory:_heartbeat_alarm | reader |
| `ai-canary-overall` | monitoring_stack | metric | digest+urgent | factory:_alarm | reader |
| `ai-daily-spend-high` | monitoring_token_alarms | metric | via-composite | declaration |  |
| `ai-daily-spend-high-genesis-window` | monitoring_token_alarms | composite ← `ai-daily-spend-high`, `token-alarm-genesis-window-active` | digest | declaration |  |
| `ai-daily-spend-high-urgent` | monitoring_token_alarms | composite ← `ai-daily-spend-high`, `token-alarm-genesis-window-active` | urgent | declaration |  |
| `ai-dev-session-month-high` | monitoring_token_alarms | metric | digest | factory:_token_alarm |  |
| `ai-tokens-daily-brief-runaway` | monitoring_token_alarms | metric | digest | factory:_token_alarm |  |
| `ai-tokens-platform-daily-total` | monitoring_token_alarms | metric | via-composite | declaration |  |
| `ai-tokens-platform-daily-total-genesis-window` | monitoring_token_alarms | composite ← `ai-tokens-platform-daily-total`, `token-alarm-genesis-window-active` | digest | declaration |  |
| `ai-tokens-platform-daily-total-urgent` | monitoring_token_alarms | composite ← `ai-tokens-platform-daily-total`, `token-alarm-genesis-window-active` | urgent | declaration |  |
| `between-chronicle-scrub-failed-closed` | monitoring_silence_alarms | metric | digest | declaration |  |
| `board-verdict-silence-7d` | monitoring_stack | metric | digest | declaration |  |
| `budget-tier-hardstop` | monitoring_stack | metric | urgent | factory:_alarm |  |
| `budget-tier-sustained-7d` | monitoring_stack | metric | digest | factory:_alarm |  |
| `budget-tier-unreadable` | monitoring_budget_alarms | metric | digest | declaration |  |
| `calibration-deadman` | mcp_stack | metric | urgent | declaration |  |
| `canary-no-invocations-1h` | operational_stack | metric | digest | declaration |  |
| `character-public-inputs-degraded` | monitoring_compute_alarms | metric | digest | factory:_compute_problem_alarm |  |
| `chronicle-autopublish-held` | monitoring_silence_alarms | metric | digest | declaration |  |
| `chronicle-delivery-heartbeat` | email_stack | metric | urgent | declaration |  |
| `chronicle-status-write-failed` | monitoring_silence_alarms | metric | digest | declaration |  |
| `cloudtrail-delivery-stale` | monitoring_stack | metric | digest | factory:_alarm |  |
| `coach-vision-no-invocations-7d` | compute_stack | metric | digest | declaration |  |
| `coherence-heartbeat` | monitoring_stack | metric | digest | factory:_heartbeat_alarm |  |
| `coherence-overall` | monitoring_stack | metric | digest | factory:_alarm |  |
| `commitments-ungraded` | monitoring_prediction_alarms | metric | digest | declaration |  |
| `compute-outputs-heartbeat` | monitoring_compute_alarms | metric | digest | factory:_compute_heartbeat_alarm |  |
| `compute-outputs-missing` | monitoring_compute_alarms | metric | digest | factory:_compute_problem_alarm |  |
| `compute-pipeline-stale` | monitoring_compute_alarms | metric | digest | factory:_compute_problem_alarm |  |
| `compute-pipeline-stale-heartbeat` | monitoring_compute_alarms | metric | digest | factory:_compute_heartbeat_alarm |  |
| `cost-governor-heartbeat` | monitoring_stack | metric | digest | factory:_heartbeat_alarm |  |
| `cost-metric-drift-sustained` | operational_stack | metric | digest | declaration |  |
| `daily-brief-duration-high` | monitoring_stack | metric | digest | factory:_alarm |  |
| `daily-brief-no-invocations-24h` | monitoring_stack | metric | urgent | factory:_alarm |  |
| `daily-brief-not-sent-24h` | monitoring_recovery_alarms | metric | urgent | declaration |  |
| `daily-debrief-no-invocations-24h` | monitoring_stack | metric | digest | factory:_alarm |  |
| `email-subscriber-errors` | web_stack | metric | urgent | helper:add_web_alarms |  |
| `expert-gate-infra-hold` | monitoring_silence_alarms | metric | digest | declaration |  |
| `field-notes-missing` | compute_stack | metric | digest | declaration |  |
| `fitness-battery-missed` | mcp_stack | metric | digest | declaration |  |
| `freshness-checker-errors` | operational_stack | metric | digest | constructor:create_platform_lambda |  |
| `freshness-interior-gap` | monitoring_stack | metric | digest | factory:_alarm |  |
| `freshness-interior-gap-heartbeat` | monitoring_stack | metric | digest | factory:_heartbeat_alarm |  |
| `freshness-sentinel-write-failed` | monitoring_silence_alarms | metric | digest | declaration |  |
| `grading-stalled` | monitoring_prediction_alarms | metric | digest | declaration |  |
| `hae-webhook-errors` | ingestion_stack | metric | digest | constructor:create_platform_lambda |  |
| `hae-webhook-no-invocations-24h` | monitoring_stack | metric | digest | declaration |  |
| `hevy-restamp-errors` | operational_stack | metric | digest | constructor:create_platform_lambda |  |
| `hevy-routine-cron-errors` | operational_stack | metric | digest | constructor:create_platform_lambda |  |
| `hevy-template-index-not-rebuilt-48h` | ingestion_stack | metric | digest | declaration |  |
| `ingest-auth-unhealthy-24h` | monitoring_stack | metric | urgent | declaration |  |
| `ingest-auth-unhealthy-dropbox` | monitoring_stack | metric | urgent | factory:_alarm |  |
| `ingest-auth-unhealthy-habitify` | monitoring_stack | metric | urgent | factory:_alarm |  |
| `ingest-auth-unhealthy-notion` | monitoring_stack | metric | digest | factory:_alarm |  |
| `ingest-auth-unhealthy-todoist` | monitoring_stack | metric | urgent | factory:_alarm |  |
| `ingest-auth-unhealthy-whoop` | monitoring_stack | metric | urgent | factory:_alarm |  |
| `ingest-consecutive-failures-eightsleep` | monitoring_stack | metric | urgent | factory:_alarm |  |
| `ingest-consecutive-failures-hevy` | monitoring_stack | metric | urgent | factory:_alarm |  |
| `ingest-consecutive-failures-strava` | monitoring_stack | metric | urgent | factory:_alarm |  |
| `ingest-consecutive-failures-whoop` | monitoring_stack | metric | urgent | factory:_alarm |  |
| `ingest-consecutive-failures-withings` | monitoring_stack | metric | urgent | factory:_alarm |  |
| `ingest-liveness-heartbeat` | monitoring_stack | metric | digest | factory:_heartbeat_alarm |  |
| `ingest-liveness-unhealthy` | monitoring_stack | metric | digest | factory:_alarm |  |
| `ingest-reconciliation-hevy` | monitoring_stack | metric | digest | factory:_alarm |  |
| `ingest-reconciliation-hevy-heartbeat` | monitoring_stack | metric | digest | factory:_heartbeat_alarm |  |
| `ingest-reconciliation-strava` | monitoring_stack | metric | digest | factory:_alarm |  |
| `ingest-reconciliation-strava-heartbeat` | monitoring_stack | metric | digest | factory:_heartbeat_alarm |  |
| `ingest-reconciliation-whoop` | monitoring_stack | metric | digest | factory:_alarm |  |
| `ingest-reconciliation-whoop-heartbeat` | monitoring_stack | metric | digest | factory:_heartbeat_alarm |  |
| `ingestion-error-coach-recommendation-writer` | compute_stack | metric | digest | constructor:create_platform_lambda |  |
| `ingestion-error-inbound-auth-gate` | operational_stack | metric | digest | constructor:create_platform_lambda |  |
| `ingestion-error-insight-email-parser` | operational_stack | metric | digest | constructor:create_platform_lambda |  |
| `ingestion-error-og-image-generator` | operational_stack | metric | digest | constructor:create_platform_lambda |  |
| `ingestion-error-pipeline-health-check` | operational_stack | metric | digest | constructor:create_platform_lambda |  |
| `ingestion-error-reading-cover-pipeline` | operational_stack | metric | digest | constructor:create_platform_lambda |  |
| `ingestion-error-reading-recall-sweep` | operational_stack | metric | digest | constructor:create_platform_lambda |  |
| `ingestion-error-recap-card-generator` | operational_stack | metric | digest | constructor:create_platform_lambda |  |
| `key-rotator-errors` | operational_stack | metric | digest | constructor:create_platform_lambda |  |
| `life-platform-alert-digest-errors` | monitoring_stack | metric | paging+urgent | factory:_alarm |  |
| `life-platform-alert-digest-queue-age` | monitoring_stack | metric | paging+urgent | factory:_alarm |  |
| `life-platform-between-chronicle-kill-switch-skip` | monitoring_stack | metric | digest | declaration |  |
| `life-platform-budget-tier-escalation` | monitoring_stack | metric | digest | factory:_alarm |  |
| `life-platform-canary-anthropic-failure` | operational_stack | metric | digest | factory:_canary_alarm |  |
| `life-platform-canary-ddb-failure` | operational_stack | metric | digest+paging | factory:_canary_alarm |  |
| `life-platform-canary-mcp-failure` | operational_stack | metric | digest | factory:_canary_alarm |  |
| `life-platform-canary-pitr-disabled` | operational_stack | metric | digest | factory:_canary_alarm |  |
| `life-platform-canary-s3-failure` | operational_stack | metric | digest+paging | factory:_canary_alarm |  |
| `life-platform-canary-subscribe-cleanup-failure` | operational_stack | metric | digest | factory:_canary_alarm |  |
| `life-platform-canary-subscribe-residue` | operational_stack | metric | digest | factory:_canary_alarm |  |
| `life-platform-chronicle-email-sender-kill-switch-skip` | monitoring_stack | metric | digest | declaration |  |
| `life-platform-daily-brief-errors` | monitoring_stack | metric | urgent | factory:_alarm |  |
| `life-platform-daily-brief-memory-high` | monitoring_stack | metric | digest | declaration |  |
| `life-platform-data-export-errors` | operational_stack | metric | digest | constructor:create_platform_lambda |  |
| `life-platform-ddb-item-size-warning` | monitoring_stack | metric | digest | factory:_alarm |  |
| `life-platform-ddb-throttled-requests` | monitoring_stack | metric | urgent | factory:_alarm |  |
| `life-platform-delete-user-data-errors` | operational_stack | metric | digest | constructor:create_platform_lambda |  |
| `life-platform-dlq-consumer-errors` | monitoring_stack | metric | urgent | factory:_alarm |  |
| `life-platform-dlq-depth-warning` | operational_stack | metric | digest | declaration |  |
| `life-platform-freshness-checker-not-emitting` | operational_stack | metric | digest | declaration |  |
| `life-platform-inbound-auth-gate-bypassed` | operational_stack | metric | digest | declaration |  |
| `life-platform-ingestion-dlq-messages` | monitoring_stack | metric | urgent | factory:_alarm |  |
| `life-platform-insight-email-parser-parse-failure` | operational_stack | metric | digest | declaration |  |
| `life-platform-og-image-errors` | web_stack | metric | urgent | helper:add_web_alarms |  |
| `life-platform-recursive-loop` | mcp_stack | metric | digest | declaration |  |
| `life-platform-remediation-dispatcher-errors` | monitoring_stack | metric | digest | factory:_alarm |  |
| `life-platform-s3-bucket-size-high` | monitoring_stack | metric | digest | factory:_alarm |  |
| `life-platform-weekly-signal-kill-switch-skip` | monitoring_stack | metric | digest | declaration |  |
| `mcp-auth-failures` | monitoring_stack | metric | digest | factory:_alarm |  |
| `mcp-server-duration-high` | mcp_stack | metric | digest | declaration |  |
| `mcp-throttles` | mcp_stack | metric | digest | declaration |  |
| `mcp-tool-duration-manage-hevy-routine` | mcp_stack | metric | digest | declaration |  |
| `mcp-tool-duration-plan-next-session` | mcp_stack | metric | digest | declaration |  |
| `mcp-warmer-error` | mcp_stack | metric | digest | constructor:create_platform_lambda |  |
| `mcp-warmer-no-invocations-24h` | mcp_stack | metric | digest | declaration |  |
| `monitoring-audit-critical-failed` | monitoring_profile | metric | digest+urgent | declaration |  |
| `monitoring-audit-silent` | monitoring_profile | metric | digest+urgent | declaration |  |
| `nightly-predraft-missing` | mcp_stack | metric | digest | declaration |  |
| `paging-budget-tier-3` | monitoring_stack | metric | paging | declaration |  |
| `paging-pipeline-dead` | monitoring_stack | metric | paging | declaration |  |
| `panel-weekly-grade-missing` | mcp_stack | metric | digest | declaration |  |
| `panelcast-autopublish-held` | monitoring_silence_alarms | metric | digest | declaration |  |
| `permanence-errors` | operational_stack | metric | digest | constructor:create_platform_lambda |  |
| `permanence-heartbeat` | operational_stack | metric | digest | declaration |  |
| `prediction-gradable-share-low` | monitoring_prediction_alarms | metric | digest | declaration |  |
| `predraft-not-committable` | mcp_stack | metric | digest | declaration |  |
| `prereg-overdue` | monitoring_prediction_alarms | metric | digest | declaration |  |
| `progress-viewer-errors` | web_stack | metric | urgent | helper:add_web_alarms |  |
| `qa-paused-by-budget` | monitoring_stack | metric | digest | factory:_alarm |  |
| `qa-smoke-failures` | monitoring_stack | metric | digest | factory:_alarm |  |
| `qa-smoke-heartbeat` | monitoring_stack | metric | digest | factory:_heartbeat_alarm |  |
| `qa-smoke-warnings` | monitoring_stack | metric | digest | factory:_alarm |  |
| `reader-call-accepted-spike` | serve_stack | metric | digest | declaration |  |
| `recall-index-failed-chronicle-approve` | monitoring_silence_alarms | metric | digest | declaration |  |
| `recall-index-failed-wednesday-chronicle` | monitoring_silence_alarms | metric | digest | declaration |  |
| `recap-card-no-invocations-24h` | operational_stack | metric | digest | declaration |  |
| `sensor-self-test-stale` | monitoring_stack | metric | digest | factory:_alarm |  |
| `site-api-ai-errors` | serve_stack | metric | digest+urgent | declaration | reader |
| `site-api-ai-throttles` | serve_stack | metric | digest+urgent | declaration | reader |
| `site-api-content-filter-fallback` | serve_stack | metric | digest+urgent | declaration | reader |
| `site-api-errors` | serve_stack | metric | digest+urgent | declaration | reader |
| `site-api-handled-5xx` | serve_stack | metric | digest+urgent | declaration | reader |
| `site-api-invocation-spike` | serve_stack | metric | digest | declaration | reader |
| `site-api-p95-latency-high` | serve_stack | metric | digest | declaration |  |
| `site-api-p95-latency-sustained` | serve_stack | metric | digest+urgent | declaration | reader |
| `site-api-throttles` | serve_stack | metric | digest+urgent | declaration | reader |
| `slo-ai-coaching-success` | monitoring_stack | metric | digest | factory:_alarm |  |
| `slo-daily-brief-delivery` | monitoring_stack | metric | urgent | factory:_alarm |  |
| `slo-mcp-availability` | mcp_stack | metric | digest | declaration |  |
| `slo-source-freshness` | monitoring_stack | metric | digest | factory:_alarm |  |
| `swallowed-permission-denial` | monitoring_denial_alarms | metric | digest | declaration |  |
| `telegram-coach-hold` | monitoring_silence_alarms | metric | digest | declaration |  |
| `telegram-event-sweep-heartbeat` | serve_stack | metric | digest | declaration |  |
| `telegram-webhook-errors` | serve_stack | metric | digest | declaration |  |
| `telegram-webhook-throttles` | serve_stack | metric | digest | declaration |  |
| `telegram-worker-errors` | serve_stack | metric | digest | declaration |  |
| `telegram-worker-throttles` | serve_stack | metric | digest | declaration |  |
| `token-alarm-genesis-window-active` | monitoring_token_alarms | metric | via-composite | declaration |  |
| `weekly-signal-delivery-heartbeat` | email_stack | metric | urgent | declaration |  |

**Reader-audience alarms (11, #3423):** escalate on FIRST red — 0h bar, not the 72h citation/aging window — in `scripts/check_alarm_citations.py` and `remediation/agent.py`. Curated in `scripts/platform_model_alarms.py::READER_AUDIENCE_ALARMS`, each with its blast-radius ruling.

- `ai-canary-blind` — same LifePlatform/AICanary probe family as ai-canary-overall — fires when the probe itself cannot reach the reader-facing /api/ask, /api/board_ask endpoints (distinguishes 'the watcher is broken' from 'the answers are bad', but both states mean the reader-facing AI surface is unwatched).
- `ai-canary-heartbeat` — dead-man's-switch on the same public-AI canary — a missed heartbeat means the reader-facing AI watch has gone dark, silently, exactly the failure mode #3413 hid inside.
- `ai-canary-overall` — the public-AI quality canary (ai_quality_canary_lambda.py: 'standing eyes on the public AI') invokes site-api-ai directly with probes against /api/ask and /api/board_ask — the exact alarm that sat lit ~31h through the #3413 board-504 incident this facet exists to fix.
- `site-api-ai-errors` — serve_stack — errors on the reader-facing AI endpoints (/api/ask, /api/board_ask).
- `site-api-ai-throttles` — serve_stack — throttling a reader hits directly on the AI endpoints.
- `site-api-content-filter-fallback` — serve_stack — the reader-facing AI content-filter fallback path.
- `site-api-errors` — serve_stack (CLAUDE.md: 'public serving path — site-api + site-api-ai, #793') — general error rate serving averagejoematt.com readers.
- `site-api-handled-5xx` — serve_stack — 5xx served directly to a reader's browser/API client.
- `site-api-invocation-spike` — serve_stack — an invocation spike on the reader-facing API (capacity/DoS blast radius reaches readers).
- `site-api-p95-latency-sustained` — serve_stack — p95 latency a reader directly experiences loading the site, held for 15 minutes (3 of 3 five-minute periods, #5821); the single-period `site-api-p95-latency-high` is its digest-only early signal and carries no audience tag.
- `site-api-throttles` — serve_stack — throttling a reader hits directly on the public API.

**Escalation tag without the urgent route (#5821):** every member above also publishes to `life-platform-alerts` (#3499) EXCEPT these, curated in `scripts/platform_model_alarms.py::READER_AUDIENCE_DIGEST_ONLY`:

- `site-api-invocation-spike` — #5821 (owner ruling 2026-11-11) — a traffic counter, not a broken door: 200/5 min is about the p95 of ordinary 5-minute traffic, so it flapped 51 times in 7 days and every email duplicated a digest line. Escalation on first red is kept; the urgent email is not.

## 5b. Privacy Tiers (field_tiers registry, ADR-155)

Source of truth: `lambdas/privacy/field_tiers.py` (#2803/#3045). Consent record for every
`owner_published` stamp: ADR-155 (2026-08-23).
Default: public — an unlisted source/field is TIER_PUBLIC by omission (field_tiers.py's stated rule).

| Source (partition) | Tier |
|--------------------|------|
| `cgm_readings` | owner_only |
| `checkin_intake_pairs` | owner_only |
| `clinical` | internal |
| `coach_recommendations` | owner_only |
| `coach_vision` | owner_only |
| `dexa` | owner_published |
| `early_warning_flag` | owner_only |
| `evening_checkin` | owner_only |
| `felt_probe` | owner_only |
| `fitness_tests` | owner_only |
| `flourishing` | owner_only |
| `genome` | owner_only |
| `hevy` | owner_only |
| `illness_triad_flag` | owner_only |
| `labs` | owner_published |
| `macrofactor` | owner_only |
| `may_tracker` | owner_only |
| `measurements` | owner_published |
| `mobility` | owner_only |
| `named_human_contact` | owner_only |
| `notion` | owner_only |
| `nutrition_titration` | owner_only |
| `pending_writes` | owner_only |
| `private_intake` | owner_only |
| `progress_photos` | owner_only |
| `reading` | owner_only |
| `research_findings` | owner_only |
| `sick_days` | owner_only |
| `state_of_mind` | owner_only |
| `strava` | owner_only |
| `supplements` | owner_only |
| `training_constraints` | owner_only |
| `weekly_checkin` | owner_only |

Field-level rulings (only non-default fields are declared):

| Source | Field | Tier |
|--------|-------|------|
| `apple_health` | `_rd_protein_hae` | owner_only |
| `apple_health` | `_rd_sleep_apple` | owner_only |
| `apple_health` | `apple_workouts` | owner_only |
| `apple_health` | `breathing_disturbances_apple` | owner_only |
| `apple_health` | `cardio_recovery_bpm_apple` | internal |
| `apple_health` | `hrv_sdnn_apple` | internal |
| `apple_health` | `respiratory_rate_apple` | internal |
| `apple_health` | `resting_heart_rate_apple` | internal |
| `apple_health` | `sleep_awake_min_apple` | owner_only |
| `apple_health` | `sleep_core_min_apple` | owner_only |
| `apple_health` | `sleep_deep_min_apple` | owner_only |
| `apple_health` | `sleep_end_apple` | owner_only |
| `apple_health` | `sleep_in_bed_end_apple` | owner_only |
| `apple_health` | `sleep_in_bed_hours_apple` | owner_only |
| `apple_health` | `sleep_in_bed_start_apple` | owner_only |
| `apple_health` | `sleep_record_kind_apple` | owner_only |
| `apple_health` | `sleep_rem_min_apple` | owner_only |
| `apple_health` | `sleep_source_apple` | owner_only |
| `apple_health` | `sleep_start_apple` | owner_only |
| `apple_health` | `sleep_total_hours_apple` | owner_only |
| `apple_health` | `sleep_unspecified_min_apple` | owner_only |
| `apple_health` | `spo2_pct_apple` | owner_only |
| `apple_health` | `walking_heart_rate_avg` | internal |
| `apple_health` | `walking_steadiness_pct` | internal |
| `apple_health` | `watch_last_reading_epoch_apple` | internal |
| `apple_health` | `wrist_temp_sleep_c_apple` | owner_only |
| `chronicle` | `evidence_json` | internal |
| `chronicle` | `evidence_ref` | internal |
| `chronicle` | `generation_provenance_json` | internal |
| `chronicle` | `preserved_item` | internal |
| `clinical` | `cross_device_same_day` | owner_only |
| `clinical` | `rhythm_ecg_avg_hr_bpm` | owner_only |
| `clinical` | `rhythm_ecg_classification` | owner_only |
| `clinical` | `rhythm_ecg_device` | owner_only |
| `clinical` | `rhythm_ecg_sample_start` | owner_only |
| `clinical` | `rhythm_med_at` | owner_only |
| `clinical` | `rhythm_med_dose_text` | owner_only |
| `clinical` | `rhythm_med_name` | owner_only |
| `clinical` | `rhythm_med_status` | owner_only |
| `clinical` | `rhythm_notification_at` | owner_only |
| `clinical` | `rhythm_notification_bpm` | owner_only |
| `clinical` | `rhythm_notification_device` | owner_only |
| `clinical` | `rhythm_notification_kind` | owner_only |
| `clinical` | `rhythm_notification_kind_inferred` | owner_only |
| `clinical` | `rhythm_notification_threshold_bpm` | owner_only |
| `eightsleep` | `awake_after_sleep_min` | owner_only |
| `eightsleep` | `awake_before_sleep_min` | owner_only |
| `eightsleep` | `bed_temp_c_avg` | owner_only |
| `eightsleep` | `bed_temp_c_max` | owner_only |
| `eightsleep` | `bed_temp_c_min` | owner_only |
| `eightsleep` | `device_id` | owner_only |
| `eightsleep` | `heavy_snore_minutes` | owner_only |
| `eightsleep` | `heavy_snore_pct` | owner_only |
| `eightsleep` | `hr_min_5m` | owner_only |
| `eightsleep` | `latency_out_min` | owner_only |
| `eightsleep` | `out_of_bed_min` | owner_only |
| `eightsleep` | `rmssd_median` | owner_only |
| `eightsleep` | `room_temp_c_avg` | owner_only |
| `eightsleep` | `room_temp_c_max` | owner_only |
| `eightsleep` | `room_temp_c_min` | owner_only |
| `eightsleep` | `short_awake_count` | owner_only |
| `eightsleep` | `sleep_debt_baseline_hours` | owner_only |
| `eightsleep` | `sleep_debt_calibrating` | owner_only |
| `eightsleep` | `sleep_debt_minutes` | owner_only |
| `eightsleep` | `snore_minutes` | owner_only |
| `eightsleep` | `snore_pct` | owner_only |
| `eightsleep` | `vendor_session_count` | owner_only |
| `eightsleep` | `vendor_sleep_quality_score` | owner_only |
| `eightsleep` | `vendor_sleep_routine_score` | owner_only |
| `eightsleep` | `vendor_waso_minutes` | owner_only |
| `eightsleep` | `wakeup_count` | owner_only |
| `reading` | `moodSnapshot` | owner_only |
| `reading` | `retentionScore` | owner_only |
| `whoop` | `hrv` | owner_published |
| `whoop` | `light_sleep_hours` | owner_published |
| `whoop` | `recovery_score` | owner_published |
| `whoop` | `rem_sleep_hours` | owner_published |
| `whoop` | `resting_heart_rate` | owner_published |
| `whoop` | `skin_temp_celsius` | owner_only |
| `whoop` | `sleep_consistency_percentage` | owner_only |
| `whoop` | `sleep_duration_hours` | owner_published |
| `whoop` | `slow_wave_sleep_hours` | owner_published |
| `whoop` | `spo2_percentage` | owner_only |
| `whoop` | `time_awake_hours` | owner_only |
| `withings` | `afib_result` | owner_only |
| `withings` | `bmr_kcal` | owner_only |
| `withings` | `body_temperature_c` | owner_only |
| `withings` | `bone_mass_kg` | owner_only |
| `withings` | `bone_mass_lbs` | owner_only |
| `withings` | `eda_feet` | owner_only |
| `withings` | `eda_left_foot` | owner_only |
| `withings` | `eda_right_foot` | owner_only |
| `withings` | `extracellular_water_kg` | owner_only |
| `withings` | `fat_free_mass_kg` | owner_published |
| `withings` | `fat_free_mass_lbs` | owner_published |
| `withings` | `fat_mass_kg` | owner_only |
| `withings` | `fat_mass_lbs` | owner_only |
| `withings` | `fat_ratio_pct` | owner_only |
| `withings` | `heart_pulse` | owner_only |
| `withings` | `height_m` | owner_only |
| `withings` | `hydration_kg` | owner_only |
| `withings` | `intracellular_water_kg` | owner_only |
| `withings` | `measurement_attrib` | owner_only |
| `withings` | `measurement_group_attribs` | owner_only |
| `withings` | `metabolic_age` | owner_only |
| `withings` | `muscle_mass_kg` | owner_only |
| `withings` | `muscle_mass_lbs` | owner_only |
| `withings` | `pr_interval_ms` | owner_only |
| `withings` | `pulse_wave_velocity_mps` | owner_only |
| `withings` | `qrs_interval_ms` | owner_only |
| `withings` | `qt_interval_ms` | owner_only |
| `withings` | `skin_temperature_c` | owner_only |
| `withings` | `temperature_c` | owner_only |
| `withings` | `vascular_age` | owner_only |
| `withings` | `visceral_fat_index` | owner_only |
| `withings` | `weight_kg` | owner_published |
| `withings` | `weight_lbs` | owner_published |

## 6. Coverage (honest numbers, ADR-104)

- Edge sites: 1439 total · 1033 resolved · 406 dynamic (unresolvable at AST time, tagged — never guessed)
- Schedules: 81 resolved · 0 dynamic of 81 scheduled lambdas (108 lambdas total)
- Alarms: 159 literal-named declarations across three idioms, 4 composite; routing digest 112 · digest+paging 2 · digest+urgent 12 · paging 2 · paging+urgent 2 · urgent 26 · via-composite 3 (dynamically-named per-Lambda `ingestion-error-*` alarms inside the constructor are a stated scope cut)
- Privacy: 29 owner-only + 3 owner-published sources; 95 owner-only + 11 owner-published fields — non-default entries only
- Schedules: 101 (lambda, cron) rows; UTC clock on fixed rows, zone + wall-clock if zoned (#4284)
- Record families referenced in code but outside the SOURCE_CLASS census (6): `coach_credibility`, `coach_thread`, `intelligence_quality`, `journal`, `platform_memory`, `zone2_efficiency` — special-cased in `phase_taxonomy` (category-split `platform_memory`, predicate-classified sk-families) or not yet live; `classify()` raises loudly for a genuinely unknown source by design
- Scope cuts: field-level edges wait on the #2797 per-field wiring registry · privacy tiers list only the registry's NON-default entries — an unlisted source/field is public by field_tiers.py's stated omission rule; field-level rows exist only where the registry declares them (withings today)

## 7. Cost-bearing surface (#3374 R1)

The five population counts whose growth means recurring spend, derived from the
registries that govern each estate (see `meta.authorities.cost_surface`). They are
exact-pinned against the hand-owned `model/cost_surface_baseline.json` by
`tests/test_platform_model_drift.py` — a PR that grows a count must bump the
baseline in the same diff, so a new cost-bearing surface cannot appear silently.

| Surface | Count | Registry |
|---------|-------|----------|
| ai_features | 31 | `lambdas/ai/budget_guard.py::_FEATURE_CUTOFF` |
| alarms | 159 | this model's alarms plane (CDK AST) |
| emf_namespaces | 35 | `deploy/emf_namespace_ledger.py::LEDGER` |
| schedules | 101 | this model's schedules plane (CDK AST) |
| secrets | 31 | `tests/test_secret_references.py::KNOWN_SECRETS` |

Scope cut (#3447 leg d, the alarms scope-cut pattern applied to secrets): `secrets` counts CODE REFERENCES (KNOWN_SECRETS, scanned lambdas/+mcp/ source only), never the live billable Secrets Manager estate — the two have already drifted (28 registry vs 26 live, 2026-09-02); a secret referenced only from `deploy/` (e.g. `life-platform/github-billing`, live+billed) is invisible to this count. `scripts/monthly_close.py` emits a read-only registry-vs-estate reconciliation at close.
