# OPERATING KNOWLEDGE LEDGER — where every memory-corpus rule lives

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-08-31

The operator's Claude Code memory directory (`docs/CONTINUITY.md` §4) is the one asset in
this system that lives on a single laptop. #2848's thesis is that a fresh session with **no**
personal memory must be able to operate the platform from repo artifacts alone — so every
durable **rule** in that directory needs a home in this repo, and the narrative that does
not need to be here needs to be *named* as not being here, rather than silently assumed.

This page is that registry. One row per file in the memory index: its type (from the file's
own prefix), its repo home (the page and section, or the file, that states the rule), and a
status. `docs/OPERATING_DISCIPLINE.md` Appendix A is the frozen 2026-08-27 audit of the
review-discipline half; this page supersedes it as the maintained answer and covers the
whole index.

**How it is kept true.** `tests/test_operating_knowledge_ledger_2848.py` holds this page
consistent with its own committed snapshot below: every snapshot file has exactly one row,
every `homed-here` / `already-homed` / `superseded` row cites a path git tracks, every
`narrative` / `off-repo` row states its reason, and the coverage counts match the rows. It
**cannot see the live memory directory** — that is outside git by design — so the live half
is a `/wrap` step (c) reflex: `python3 scripts/check_operating_knowledge_ledger.py --live`
lists any memory file with no row here. A row is added in the same wrap that writes the
memory file, or the guard has a hole exactly the width of the newest lesson.

**What a home is.** A repo page or file that states the rule in its own voice — never a
paste of the memory file, never the incident narrative in full, never personal detail. The
memory file keeps the narrative (the night it was learned, the numbers); the home keeps the
rule and the one measurement that makes it binding. Where a row cites a section ("§7") the
section heading is the anchor; where it cites a code file, the file's header docstring is.

## Status vocabulary

| status | meaning |
|---|---|
| `homed-here` | The rule had no repo home before the 2026-08-30 pass and was written into the cited home by it (#2848 PR 3) |
| `already-homed` | The rule was already stated in the cited home (by an earlier PR, a skill, or the code's own header) |
| `superseded` | The finding no longer holds — the machinery it describes was fixed or replaced; the cited file records the fix |
| `narrative` | Incident detail, a one-off measurement, or a session/program record — not a rule; stays in memory by design |
| `off-repo` | The subject deliberately lives outside this public repo (security-incident detail, an off-repo plan, tooling that is not in this tree) |
| `user` | Who the owner is — out of scope for this ledger, stays in memory |
| `index` | The memory index itself, or its annex |

## Coverage — 2026-11-25 (editorial-overhaul wrap: +15 rows — 6 feedback/reference (3 homed-here in ADR-172, ADR-174 and OPERATING_DISCIPLINE §3a.7; 2 already-homed in ADR-170 and the land skill §4; 1 narrative), 9 project (2 homed-here in ADR-172/173, 3 narrative, 4 off-repo); snapshot regenerated from the live directory and counters recomputed from the rows in the same edit). Prior: 2026-11-17 (sprint IV second wrap: +2 rows — 1 reference homed-here in the lane-agent brief, 1 feedback narrative; snapshot and counters recomputed from the rows in the same edit as the rows). Prior: 2026-11-16 (paydown wrap: +3 rows — 1 feedback homed-here in the wrap skill, 1 reference already-homed, 1 project narrative; snapshot and counters recomputed from the rows in the same edit). Prior: 2026-11-16 (sprint IV wrap: +3 rows — 2 reference already-homed, 1 project narrative; snapshot and counters recomputed from the rows in the same edit as the rows). Prior: 2026-11-15 (sprint III wrap: +4 rows — 1 feedback homed-here in the wrap skill, 1 reference already-homed, 2 project narrative (one is the training-lane session's, unledgered at this wrap); snapshot and counters recomputed from the rows in the same edit). Prior: 2026-11-14 (paydown wrap: +16 rows — 5 feedback, 3 reference (all already-homed), 8 project, nearly all inherited from the 11-03 → 11-14 sessions whose wraps did not land rows; snapshot regenerated from the live directory and counters recomputed from the rows in the same edit). Prior: 2026-11-02 (depth-restoration session: +5 project/feedback/reference narrative, +1 feedback narrative inherited from 11-01; snapshot regenerated from the live directory and counters recomputed from the rows in the same edit). Prior: 2026-11-01 (Session CR: +3 reference already-homed, +1 reference narrative inherited from CP/CQ; snapshot and counters recomputed from the rows in the same edit). Prior: 2026-10-31 (Session CQ: +2 reference already-homed, +1 project narrative; snapshot and counters recomputed from the rows in the same edit). Prior: 2026-10-31 (Session CN: +1 feedback narrative, +1 reference homed-here, +1 project narrative; snapshot and counters recomputed from the rows in the same edit). Prior: 2026-10-30 (Session CM: +1 reference narrative, +1 project narrative; snapshot and counters recomputed from the rows in the same edit). Prior: 2026-10-28 (Session CK: +1 reference narrative, +1 project narrative; snapshot and counters recomputed from the rows in the same edit). Prior: 2026-10-19 (Session BY: +2 project narratives — its own record and a parallel session's training-panel record; snapshot and counters recomputed from the rows)

## Coverage — 2027-01-01 (publishing-repair wrap: +3 rows — 2 project off-repo, 1 reference already-homed in the incident log; snapshot regenerated)

## Coverage — 2026-12-29 (access-hardening wrap: +1 row — 1 project off-repo; snapshot regenerated)

## Coverage — 2026-12-28 (joint wrap of mobility and Strava: +1 row — 1 project already-homed in `docs/MOBILITY.md`; snapshot regenerated)

## Coverage — 2026-12-19 (repo-privacy fallout wrap: +4 rows — 1 feedback superseded (an expired exception; the at-rest page is the rule), 1 reference already-homed in the incident log, 2 project narrative; snapshot regenerated from the live directory and counters recomputed from the rows in the same edit). Prior: 2026-12-14.

## Coverage — 2026-12-14 (joint wrap of the at-rest stabilization and Eight Sleep Pod 6 sessions: +5 rows — 2 feedback (1 already-homed in the runbook's at-rest page, 1 narrative), 1 reference already-homed in the source registry, 2 project (1 already-homed in the runbook, 1 off-repo); snapshot regenerated from the live directory and counters recomputed from the rows in the same edit). Prior: 2026-12-13.

## Coverage — 2026-12-13 (backlog pay-down wrap: +7 rows — 1 reference already-homed in the wrap skill (e10), 3 feedback (12-07 already-homed in closure_contract.py, 12-11 homed-here as OPERATING_DISCIPLINE §3a.12, 12-10 narrative), 3 project (1 narrative, 2 off-repo) inherited from 12-05..12-12 sessions; snapshot and counters updated in the same edit as the rows).

## Coverage — 2026-12-06 (joint wrap of Cost Review, Backlog Work and Hevy Troubleshooting: +21 rows, 11 of them inherited from 11-29..11-30 sessions whose wraps never landed the row; snapshot regenerated from the live directory and counters recomputed from the rows in the same edit). Prior: 2026-10-18 (Session BX: +1 feedback already-homed, +1 reference narrative, +1 project narrative; snapshot and counters recomputed from the rows in the same edit as the rows). Prior: 2026-10-15 (Session BU: +1 reference +1 project, both narrative; snapshot and counters recomputed from the rows in the same edit as the row). Prior: 2026-10-10 (Session BK: +2 project, both narrative, +1 index; snapshot and counters updated in the same edit as the rows). Prior: 2026-10-01 (Session BC: +1 feedback +1 project, both narrative; snapshot and counters updated in the same edit as the rows). Prior: 2026-10-01 (Session BB: +1 feedback +1 project, both narrative; snapshot and counters updated in the same edit as the rows). Prior: 2026-09-29 (Session AZ: +1 project, the session record; snapshot and counters updated in the same edit as the row). Prior: 2026-09-28 (Session AY: +3 feedback +2 reference +4 project — seven inherited from Session AX / the Sonnet burn-down whose wraps had not landed rows; snapshot regenerated from the live directory and counters recomputed by parsing the rows in the same edit). Prior: 2026-09-27 (Session AW: +3 feedback +3 reference +4 project, all narrative). Prior: 2026-09-25 (Session AT: +4 reference +3 project +1 index — four of them inherited from Sessions AR/AS, whose wraps never landed the rows; snapshot regenerated from the live directory and counters recomputed by parsing the rows in the same edit). Prior: 2026-09-22 (Session AQ: +2 reference +1 project this session — the second, the TTL-0 cache-policy constraint, from the attended afternoon; snapshot and counters updated from the rows in the same edit). Prior: 2026-09-21 (Session AP: +12 reference +1 feedback +4 project rows — 13 of them inherited from Sessions AM–AO whose wraps never landed the row; snapshot regenerated from the live directory). Prior: 2026-09-17 (Session AI: +3 reference +1 project this session, plus **12 inherited rows** for files Sessions AG/AH wrote whose ledger rows never landed — the backlog `--live` reports and the test reports are DIFFERENT SETS, which is why this cleared 10 then still failed on 6: `--live` compares the live directory against the ROWS, the test compares the SNAPSHOT against the rows, and a file missing from both is invisible to the first check. Snapshot regenerated from the live directory and counters recomputed by parsing the row table in the SAME edit as the rows; 450 rows / 450 snapshot files, `tests/test_operating_knowledge_ledger_2848.py` 18 passed). Prior: 2026-09-15 (Session AF: +2 reference +1 project this session; snapshot AND counters regenerated from the rows in the SAME edit as the rows, which is the whole lesson of the Session AE wrap — `--live` reported 0 unledgered and passed while the committed snapshot stayed stale and red-ed main. Counters here were recomputed by parsing the row table, never by arithmetic on the previous line). Prior: 2026-09-13 (Session AD: +1 project this session; snapshot regenerated from the live directory, clearing the 3-file drift the Session AB wrap left on main — the rows were added, the snapshot and counters were not, which red-walled CI/CD on `614990bd4` and every branch merged after it. Counters recomputed from the rows in the same edit). Prior: 2026-09-13 (Session AA: +3 reference this session, +3 inherited rows for files Session Z wrote on the unmerged #3713 branch whose ledger rows never reached main; counters recomputed from the rows themselves in the same edit). Prior: 2026-09-08 (Session Y: +1 reference +1 project this session; snapshot and counters recomputed from the list itself in the same edit). Prior: 2026-09-07 (Session X: +3 reference +1 feedback +1 project this session; snapshot regenerated from the live directory and counters recomputed from the rows, clearing an 11-file drift three earlier wraps had left). Prior: 2026-09-02 (Session S: +1 reference +1 project, snapshot + counters updated in the same edit as the rows). Prior: 2026-09-01 (Session Q: +1 reference +1 project, snapshot + counters updated in the same edit as the rows). Prior: 2026-09-01 (Session P: +2 reference +1 project; regenerated from the rows after CI caught the snapshot/coverage drift). Prior: 2026-08-31 (Session O: +1 reference; reconcile: +1 reference +1 project the N/fin-diligence wraps added as rows but not here; Session M: +3 reference)

<!-- LEDGER-COVERAGE:START -->
**Files in the memory index snapshot: 720** — feedback 82 · reference 347 · security 1 · project 282 · user 1 · index 7

**Rule-class files (feedback + reference + security): 430** — homed-here 106 · already-homed 231 · superseded 8 · narrative 66 · off-repo 19

**Program/session files (project): 282** — homed-here 2 · already-homed 17 · superseded 1 · narrative 245 · off-repo 16 · index 1

**Out of scope: user 1 · index 6**
<!-- LEDGER-COVERAGE:END -->

Of Appendix A's 35 `residual` entries: 26 were placed by this pass, 8 were already stated somewhere the
08-27 audit's phrase probe did not reach (the `/prove-it`, `/incident` and `/new-machinery` skills
of #3245 — merged the day after the audit — ADR-146's own text, and that page's own §4.2), and 1
is superseded (the severity-free write shipped in #2981).

## Snapshot of the memory index — 2026-11-25 (editorial-overhaul wrap: regenerated from the live directory, +15 files). Prior: 2026-10-31 (Session CP: +5 files — two references, one feedback, the new INDEX_site_rulings.md and this session's own). Prior: 2026-10-15 (Session BU: +2 files — a reference and this session's own). Prior: 2026-10-10 (Session BK: +3 files — this session's own, the BJ paydown session's, and the new INDEX_working_tools.md). Prior: 2026-10-03 (Story Desk: +1 file, this session's own). Prior: 2026-09-29 (Session AZ: +1 file, this session's own). Prior: 2026-09-28 (Session AY: regenerated from the live directory, +9 files). Prior: 2026-09-27 (Session AW: regenerated from the live directory, +10 files). Prior: 2026-09-26 (Session AU: +1 file, this session's own). Prior: 2026-09-25 (Session AT: regenerated from the live directory, +8 files). Prior: 2026-09-22 (Session AQ: +2 files, this session's own). Prior: 2026-09-17 (Session AI: regenerated from the live directory — +12 files across Sessions AG/AH/AI that had rows in neither place). Prior: 2026-09-13 (Session AD: regenerated from the live directory — +3 files, two of them rows the Session AB wrap added here but never to this block). Prior: 2026-09-07 (Session X: regenerated from the live directory — +11 files across Sessions V/W/X that were added as rows but never here, plus this session's 4). Prior: 2026-09-01 (Session P: +4 files — 2 reference, 2 project incl. Session O's own, which was added as a row but never to this block). Prior: 2026-08-31 (Session O: +1 reference; earlier reconcile +2)

The file list this ledger is checked against. Regenerate it by listing the memory
directory (`ls <memory-dir>/*.md`) and re-run the guard; a file added to memory and not to
this block is exactly what the `--live` check reports.

<!-- LEDGER-SNAPSHOT:START -->
```
INDEX_deployment.md
INDEX_more_pointers.md
INDEX_review_discipline.md
INDEX_site_rulings.md
INDEX_technical_conventions.md
INDEX_working_tools.md
MEMORY.md
feedback_agent_rubrics_never_outrank_owner_labels.md
feedback_at_rest_operating_model_2026_11_30.md
feedback_autonomy_envelope_week_of_2026_10_26.md
feedback_backlog_closure_rules_2026_12_07.md
feedback_backlog_rulings_2026_12_11.md
feedback_cap_review_rounds_with_a_finish_line.md
feedback_capture_all_interpret_later_2026_10_04.md
feedback_cardio_prescriptions_are_wrist_clock_rules.md
feedback_check_the_record_before_applying_an_owner_correction.md
feedback_chronicle_is_core_never_pause_for_cost_2026_12_13.md
feedback_clarify_conversationally.md
feedback_coach_chat_plan_card_2026_11_29.md
feedback_concurrent_session_worktree.md
feedback_default_keep_going.md
feedback_deploy_s3.md
feedback_deploy_two_prefixes.md
feedback_depth_elements_to_preserve_2026_11_02.md
feedback_dev_working_rules_2026_11_24.md
feedback_garmin_rate_limit.md
feedback_hae_water_dedup.md
feedback_harvest_times_come_from_the_schedule_source_in_utc.md
feedback_heartbeat_progress.md
feedback_hevy_carry_yards_are_steps_and_load_is_total.md
feedback_hevy_review_overrides_at_rest_2026_11_30.md
feedback_hevy_review_rulings_2026_11_30.md
feedback_hevy_rulings_2026_11_29.md
feedback_hevy_single_routine_source_echoes_counted_once.md
feedback_housekeeping_grant_2026_10_31.md
feedback_ideation_include_offsite_channels.md
feedback_inbox_only_owner_actions_2026_11_21.md
feedback_instagram_story_post_rulings_2026_09_27.md
feedback_inventory_dumps_capture_plaintext_secrets.md
feedback_joint_wrap_one_integrator.md
feedback_journal_activity_private_2026_11_03.md
feedback_loads_public_ruling_2026_09_26.md
feedback_minimal_palpitation_reminders.md
feedback_never_ask_inline_overnight.md
feedback_new_work_exception_2026_12_15.md
feedback_no_cycle_count_on_the_site_2026_09_26.md
feedback_no_topless_photos_on_the_site_2026_10_03.md
feedback_no_vice_or_restraint_data_public_2026_11_24.md
feedback_old_layouts_kept_as_reference_2026_10_18.md
feedback_one_integrated_public_experience_2026_11_26.md
feedback_overnight_no_prompts_compound_shell.md
feedback_owner_direction_vision_and_spending_2026_12_14.md
feedback_pacific_time_in_messages.md
feedback_partial_acceptance_is_not_a_close.md
feedback_portfolio_reset_rules_2026_11_27.md
feedback_post_launch_stabilization_2026_11_01.md
feedback_preserve_fable_delegate_mechanical_work.md
feedback_prod_deploy_authorization.md
feedback_read_the_clock_not_the_last_log_line.md
feedback_reader_credibility_first.md
feedback_recommend_dont_menu_for_training.md
feedback_rest_and_params_multifactor.md
feedback_review_ritual_model_identity.md
feedback_rulings_2026_09_27_session_ax.md
feedback_rulings_2026_09_30_session_bb.md
feedback_rulings_2026_10_02_session_bd.md
feedback_rulings_2026_10_30_session_cn.md
feedback_rulings_2026_12_10.md
feedback_sensitive_content.md
feedback_session_aw_deploy_grant_2026_09_26.md
feedback_site_clean_direction_confirmed_2026_10_03.md
feedback_site_ground_up_rethink_2026_09_26.md
feedback_site_job_the_cafe_test_2026_10_03.md
feedback_site_pacific_time.md
feedback_site_redesign_rulings_2026_10_04.md
feedback_site_v6_overnight_authority_2026_09_25.md
feedback_speed_over_calendar_2026_11_07.md
feedback_spend_the_fable_budget_before_reset_2026_09_26.md
feedback_squash_merge_drops_unpushed_commits.md
feedback_stop_when_a_helper_or_permission_blocks.md
feedback_subagent_pr_bodies_no_record_identifiers.md
feedback_synthetic_proofs_to_hit_targets.md
feedback_times_in_seattle_time.md
feedback_two_sessions_can_hold_opposite_owner_instructions.md
feedback_usage_headroom_before_fanout.md
feedback_verify_agent_findings.md
feedback_verify_sources_from_registry.md
feedback_watchers_exit_on_terminal_not_green.md
feedback_wrap_beside_a_concurrent_session.md
project_5656_release_2026_11_09.md
project_adr046_generated_prefix.md
project_afib_diagnosis_2026_10_10.md
project_agrade_d2_drain_2026_08_24.md
project_agrade_program_2026_08_23.md
project_ajm_cost_programme_2026_11_28.md
project_ajm_security_cleanup_2026_12_29.md
project_ajm_three_pillars.md
project_alarm_board_2026_08_15.md
project_apple_watch_ultra4_epic_2026_10_17.md
project_arch781_layer_retirement.md
project_at_rest_stabilization_pass_2026_12_13.md
project_backfill_integrity_6679_2026_12_15.md
project_backlog_blitz_2026_07_12.md
project_backlog_drain_2026_08_19.md
project_backlog_paydown_2026_07_08.md
project_backlog_paydown_2026_11_08.md
project_backlog_pm_2026_07_27.md
project_backlog_sweep_2026_07_11b.md
project_bodyscan2_wave_2026_08_16.md
project_bug_bash_2026_07_06.md
project_bug_bash_2026_08_14.md
project_bugbash_queue_2026_08_14.md
project_build_fingerprint.md
project_cc_series.md
project_character_math_v2.md
project_character_sheet_2026_07.md
project_charter_paydown_cycle14_2026_08_17.md
project_chat_journey_2026_07_18.md
project_chronicle_second_editions_2026_11_23.md
project_clean_sheet_review_2026_12_13.md
project_cloudfront_invalidation_path.md
project_coach_feedback_loops_2026_07_22.md
project_coach_opinion_engine.md
project_coach_portraits_program.md
project_coach_sim_harness_2026_08_10.md
project_coaching_brilliance_2026_08_10.md
project_coaching_redesign.md
project_coaching_room_dark_build_2026_11_08.md
project_coaching_room_dark_build_2026_11_09_rulings.md
project_coaching_team_v2_2026_08_10.md
project_coherence_program.md
project_compact_brief_and_outbound_2026_11_23.md
project_complexity_paydown_2026_07_08.md
project_conformance_guard_2026_08_17.md
project_craft_review_2026_07_21.md
project_cycle5_reset_2026_07_10.md
project_cycle6_reset_2026_07_13.md
project_data_source_health_review.md
project_data_source_sweep_2026_10_04.md
project_decision_sprint_2026_07_09.md
project_deep_context_2026_07_19.md
project_deploy_plane_cluster_2026_08_20.md
project_deploy_plane_unblock_2026_08_22.md
project_deploy_unblock_2026_08_18.md
project_depth_restoration_session_2026_11_02.md
project_design_pipeline_2026_07_18.md
project_doc_drift_guardrails_2026_07_13.md
project_editorial_release_2026_11_25.md
project_elite_review_2026_08_16.md
project_elite_uplevel_2026_07.md
project_epic_1890_live_honesty.md
project_epic_closeout_2026_07_12.md
project_epic_tails_drain_2026_08_21.md
project_estate_plan_2026_12_12.md
project_experience_editorial_review_2026_11_21.md
project_fable_graded_the_week_2026_08_16.md
project_fable_later_paydown.md
project_fable_next_batch.md
project_fable_paydown2_2026_07_11.md
project_fable_r21_batch.md
project_fable_triage_2026_08_20.md
project_fable_week_lane_a_2026_08_22.md
project_fable_week_session2_2026_08_23.md
project_financial_diligence_2026_08_31.md
project_frontier_review_2026_07_18.md
project_fuller_dinner_experiment_2026_10_25.md
project_fullreview_panel.md
project_gate_audit_2026_08_13.md
project_gate_owner_unblock_2026_08_02.md
project_gates_paid_for_themselves_2026_08_09.md
project_genesis_night_close_2026_07_12.md
project_golden_brief_eval_742.md
project_green_main_prereg_repo_private_2026_07_13.md
project_hae_heart_automation_dead_2026_12_05.md
project_harness_audit_2026_09_26.md
project_hevy_dev_day_2026_11_29.md
project_history_rewrite_2026_12_17.md
project_home_overflow_followup.md
project_honesty_pair_adr104.md
project_instagram_story_posts_2026_09_27.md
project_instruments_were_the_defect_2026_08_15.md
project_intelligence_direction_option_d_2026_11_29.md
project_intelligence_roadmap_2026_07.md
project_journey_day_acceptance_2026_11_02.md
project_launch_dates.md
project_life_os_foundation_2026_11_01.md
project_machinery_first_2026_08_22.md
project_max_opus_paydown_2026_08_22.md
project_melwood_export_resources.md
project_mind_and_platform_reviews_2026_10_18.md
project_mobile_pwa.md
project_mobile_uplevel_2026_07.md
project_mobility_engine_2026_12_28.md
project_monday_reset.md
project_next_paydown_2026_07_08.md
project_nonfable_drain_2026_08_11.md
project_nutrition_24h_lag.md
project_nutrition_panel_review_2026_10_18.md
project_nutrition_privacy_flags.md
project_nutrition_special_cards.md
project_observability_slice_2026_08_18.md
project_ops_backlog_2026_11_13.md
project_opus_batch_2026_07_05.md
project_opus_batch_2026_07_06.md
project_overnight_burn_2026_08_09.md
project_overnight_honesty_arc_2026_08_16.md
project_p1_rate_limit_identity_2026_08_21.md
project_panel_reset_selection.md
project_panelcast_quality_bar.md
project_parallel_session_hevy_rdl_2026_11_01.md
project_parity_audit_2026_11_02.md
project_paydown_2026_07_07.md
project_paydown_2026_11_13_night.md
project_paydown_2026_11_16.md
project_paydown_2026_11_17.md
project_personal_baselines_layer_outage.md
project_personal_intelligence_proposal_2026_11_26.md
project_phase_taxonomy.md
project_phenoage_privacy.md
project_physical_discovery_2026_12_31.md
project_plan_then_execute_2026_08_22.md
project_platform_audit_2026.md
project_platform_integrity_role_2026_11_22.md
project_platform_plan_2026_10_03.md
project_podcasts_google_tts.md
project_pr_render_gate_408.md
project_pre13_deferred.md
project_presence_quiet_stretch.md
project_privacy_6224_and_recompute_state_2026_11_27.md
project_privacy_guard_sweep_2026_08_08.md
project_product_assessments_2026_11_24.md
project_product_sprint_2026_11_14.md
project_qa_strategy_2026_07_18.md
project_queue_paydown_2026_08_10.md
project_r21_batch1_2_2026_07_06.md
project_r21_prediction_integrity.md
project_r22_build_paydown_2026_07_06.md
project_r22_consultancy_review.md
project_reader_engagement_loop.md
project_reading_mind_pillar.md
project_reconcile_and_branches_2026_07_05.md
project_reconcile_push_pat_rotation_2026_11_23.md
project_repo_privacy_remediation.md
project_repo_visibility.md
project_research_engine_spike_2026_11_22.md
project_reset_purges_site_config.md
project_review_backlog_program.md
project_review_remediation_2026_07_12.md
project_sdlc_review_2026_07_18.md
project_september_base_2026_08_18.md
project_serial_and_self_sustaining.md
project_session_a_2026_08_25.md
project_session_ab_2026_09_13.md
project_session_ac_2026_09_13.md
project_session_ad_2026_09_14.md
project_session_ae_2026_09_14.md
project_session_af_2026_09_15.md
project_session_ah_2026_09_16.md
project_session_ai_2026_09_17.md
project_session_aj_2026_09_18.md
project_session_al_2026_09_19.md
project_session_an_2026_09_20.md
project_session_ao_2026_09_20.md
project_session_ap_2026_09_21.md
project_session_aq_2026_09_21.md
project_session_ar_2026_09_23.md
project_session_as_2026_09_23.md
project_session_at_2026_09_24.md
project_session_au_2026_09_26.md
project_session_av_2026_09_26.md
project_session_aw_2026_09_26.md
project_session_aw_overnight_plan_2026_09_27.md
project_session_ax_2026_09_27.md
project_session_ay_2026_09_28.md
project_session_az_2026_09_29.md
project_session_b_2026_08_25.md
project_session_ba_2026_09_29.md
project_session_bb_2026_09_30.md
project_session_bc_2026_10_01.md
project_session_bd_2026_10_02.md
project_session_be_2026_10_02.md
project_session_bf_2026_10_03.md
project_session_bg_2026_10_04.md
project_session_bh_2026_10_04.md
project_session_bi_2026_10_04.md
project_session_bj_2026_10_04.md
project_session_bj_paydown_2026_10_04.md
project_session_bk_2026_10_09.md
project_session_bl_2026_10_10.md
project_session_bm_2026_10_10.md
project_session_bn_2026_10_11.md
project_session_bo_2026_10_11.md
project_session_bp_2026_10_12.md
project_session_bq_2026_10_12.md
project_session_br_2026_10_13.md
project_session_bs_2026_10_14.md
project_session_bt_2026_10_15.md
project_session_bu_2026_10_15.md
project_session_bv_2026_10_17.md
project_session_bw_2026_10_17.md
project_session_bx_2026_10_18.md
project_session_by_2026_10_18.md
project_session_bz_2026_10_18.md
project_session_c_2026_08_26.md
project_session_ca_2026_10_20.md
project_session_cb_2026_10_21.md
project_session_cc_2026_10_23.md
project_session_cd_2026_10_24.md
project_session_ce_2026_10_25.md
project_session_cf_2026_10_25.md
project_session_cg_2026_10_25.md
project_session_ch_2026_10_26.md
project_session_ci_2026_10_26.md
project_session_cj_2026_10_27.md
project_session_ck_2026_10_28.md
project_session_cl_2026_10_29.md
project_session_cm_2026_10_30.md
project_session_cn_2026_10_30.md
project_session_co_2026_10_31.md
project_session_cp_2026_10_31.md
project_session_cq_2026_10_31.md
project_session_cr_2026_10_31_v9_stage4.md
project_session_d_2026_08_26.md
project_session_e_2026_08_27.md
project_session_f_2026_08_27.md
project_session_g_2026_08_27.md
project_session_o_launch_2026_08_31.md
project_session_p_2026_09_01.md
project_session_q_2026_09_01.md
project_session_r_2026_09_01.md
project_session_s_2026_09_02.md
project_session_t_2026_09_02.md
project_session_u_2026_09_03.md
project_session_v_2026_09_05.md
project_session_w_2026_09_06.md
project_session_x_2026_09_07.md
project_session_y_2026_09_08.md
project_session_z_2026_09_08.md
project_sessions_am_an_2026_09_19.md
project_shipped_archive.md
project_silent_failure_drain_2026_08_15.md
project_site_worth_opening_2026_09_25.md
project_social_membrane_2026_07_21.md
project_sonnet_batch_session17.md
project_sonnet_burndown_2026_09_28.md
project_sprint3_rulings_2026_11_15.md
project_sprint4_site_2026_11_15.md
project_stolen_laptop_resilience_2026_07_11.md
project_story_desk_2026_10_01.md
project_sweep_2026_07_11.md
project_system_model_2026_08_17.md
project_telegram_coach_chat_2026_08_09.md
project_the_days_2026_11_27.md
project_throughput_session_2026_08_08.md
project_traffic_digest_measurement.md
project_training_engine_live_2026_11_15.md
project_training_panel_review_2026_10_18.md
project_training_truth_412.md
project_truth_audit.md
project_unblock_six_2026_07_10.md
project_uplevel_driver_and_board.md
project_uplevel_roadmap_2026_07.md
project_v5_coherence_redesign.md
project_visual_identity_system.md
project_visual_uplevel_2026_07.md
project_vlog_studio_2026_07_26.md
project_voice_studio_2026_07_19.md
project_walker_ajm_builds_2026_12_30.md
project_whoop_reauth.md
project_wiki_program_2026_07_10.md
project_wrong_day_and_wrong_gauge_2026_08_18.md
reference_a_band_is_not_a_contiguous_window.md
reference_a_behavioral_threshold_cannot_see_a_same_day_miss.md
reference_a_blanket_lease_reject_catches_another_lanes_deploy.md
reference_a_build_gate_rule_runs_on_the_live_scan_too.md
reference_a_byte_diff_is_not_a_visible_change.md
reference_a_cancelled_ci_rollup_hides_real_failures.md
reference_a_cdk_deploy_re_bundles_its_stacks_from_the_checkout_tip.md
reference_a_ceiling_sized_while_the_feature_was_dark.md
reference_a_check_after_truncation_launders_the_defect.md
reference_a_check_that_measures_nothing_returns_clean.md
reference_a_ci_gate_that_cannot_fail.md
reference_a_ci_warning_that_no_action_can_clear.md
reference_a_citation_string_is_not_an_owner.md
reference_a_client_cap_below_the_callee_p50.md
reference_a_clock_pin_leaks_when_a_module_bound_the_name_at_import.md
reference_a_colour_can_carry_a_claim.md
reference_a_comparison_gate_is_blind_when_both_sides_agree.md
reference_a_contact_sheet_review_misses_the_edge.md
reference_a_correct_rule_with_a_narrow_denominator.md
reference_a_dependency_missing_makes_a_gate_dark.md
reference_a_derived_artifact_needs_its_lane.md
reference_a_dry_run_that_only_gates_the_last_step.md
reference_a_filed_issues_mechanism_is_a_hypothesis.md
reference_a_float_sum_order_is_part_of_the_arithmetic.md
reference_a_gate_that_cannot_be_satisfied_trains_readers_to_skip_it.md
reference_a_generated_artifact_with_a_committed_twin.md
reference_a_lambda_at_its_memory_cap_times_out_silently.md
reference_a_lane_agent_can_go_silent_on_its_commit_step.md
reference_a_lane_fixes_keyword_closes_the_issue_on_merge.md
reference_a_lease_steward_that_pauses_is_not_a_steward.md
reference_a_measurement_that_aborts_reports_zero.md
reference_a_metric_named_for_a_total_that_reads_one_channel.md
reference_a_mutation_must_actually_mutate.md
reference_a_near_future_fixture_date_is_a_timed_red.md
reference_a_negated_closing_keyword_still_closes_the_issue.md
reference_a_new_config_file_needs_an_ownership_ruling_before_merge.md
reference_a_new_guard_script_moves_two_census_pins.md
reference_a_page_level_overflow_measure_is_blind.md
reference_a_page_of_logs_is_not_the_latest.md
reference_a_pair_contract_pins_a_writer_another_lane_retires.md
reference_a_parent_turn_can_stall_while_its_children_finish.md
reference_a_pct_suffix_is_not_one_semantic.md
reference_a_phone_chart_viewbox_must_follow_the_container.md
reference_a_piped_exit_code_is_not_a_test_result.md
reference_a_plans_lane_may_already_be_on_main.md
reference_a_pr_green_is_not_a_main_green_when_a_gate_keys_on_the_ci_event.md
reference_a_pre_declared_red_is_not_a_read_lane.md
reference_a_privacy_fix_has_three_copies.md
reference_a_privacy_removal_must_follow_images_artifacts_and_generated_json.md
reference_a_private_artifact_under_a_public_prefix.md
reference_a_proof_ledger_needs_its_own_freshness_guard.md
reference_a_registry_shaped_name_in_a_test_mints_phantom_gates.md
reference_a_replay_plan_id_must_not_hash_stored_key_order.md
reference_a_repo_side_fix_to_an_s3_read_config.md
reference_a_review_run_is_uncalibrated_when_graders_miss_every_withheld_issue.md
reference_a_rollback_whose_scope_cannot_reach_its_trigger.md
reference_a_squash_merge_carries_every_lane_commit_message.md
reference_a_squash_merge_redates_the_source_past_the_docs_stamp.md
reference_a_strict_schema_can_be_too_big_for_bedrock.md
reference_a_success_line_is_not_a_stored_row.md
reference_a_superseded_ci_run_never_deploys.md
reference_a_sweep_one_import_away.md
reference_a_sweep_that_restores_a_directory.md
reference_a_ten_minute_bash_cap_kills_the_pr_watcher.md
reference_a_test_that_plants_into_the_shared_tree.md
reference_a_text_match_reads_the_comment_explaining_it.md
reference_a_transform_can_be_correct_and_unreachable.md
reference_a_ttl_zero_cache_policy_cannot_carry_a_key_entry.md
reference_a_vacuous_negative_control.md
reference_a_verified_stamp_is_a_human_claim.md
reference_a_visual_gate_failure_silently_reverts_every_site_deploy.md
reference_a_well_formed_citation_is_not_a_true_one.md
reference_a_wire_guard_that_prunes_after_paging_shortens_pages.md
reference_a_writer_that_ignores_the_wipe_tombstone.md
reference_a_zombie_lease_steward_rejected_179_gates.md
reference_absence_read_as_success.md
reference_absent_check_invisible_to_fail_filter.md
reference_accuracy_gate_signed_metrics.md
reference_additive_iam_riding_a_config_change_is_owner_required.md
reference_adr099_score_inverts_priority.md
reference_agent_commit_and_the_throughput_fix.md
reference_agent_commit_directory_arg_destroys.md
reference_agent_commit_directory_is_not_a_name.md
reference_agent_commit_needs_allow_doc_literals_for_claude_md.md
reference_agent_commit_reverts_platform_counts_even_when_the_branch_owns_it.md
reference_ai_gate_blocking_deploys.md
reference_all_settled_over_an_incomplete_check_set.md
reference_an_enumeration_query_is_a_member_of_its_own_set.md
reference_an_epic_can_pass_every_box_and_fail_its_outcome.md
reference_an_instrument_in_deploy_cannot_run_in_a_lambda.md
reference_an_md5_on_the_source_is_not_proof_the_mutation_ran.md
reference_an_unread_non_2xx_fetch_body_blocks_networkidle.md
reference_api_before_frontend_autodeploy_race.md
reference_api_schema_capture_wholesale.md
reference_archive_a_routine_with_its_siblings.md
reference_arming_a_semantic_gate_needs_a_baseline.md
reference_asset_hasher_comment_paths.md
reference_asset_hashing_full_graph.md
reference_ast_walk_annassign_blindness.md
reference_astro_reference_fields_arrive_as_objects.md
reference_attest_never_backfill.md
reference_audit_mislabels_loadbearing_dirs.md
reference_auto_mode_classifier_prompts_regardless_of_allow_rules.md
reference_auto_mode_denies_pr_merge.md
reference_auto_mode_escalates_private_s3_config_reads.md
reference_autoclose_keyword_ignores_negation.md
reference_averagejoematt_dns_and_mail.md
reference_backlog_drain_epic_tails.md
reference_baselining_needs_severity_free_write.md
reference_bedrock_5_5_account_level_block.md
reference_bedrock_open_models_callable_2026_10_26.md
reference_black_corrupts_json.md
reference_black_pin_path_skew.md
reference_budget_ceiling_fractional_bands.md
reference_budget_tier_band_availability.md
reference_cdk_apigwv2_stage_route_settings.md
reference_cdk_asset_staging_glitch.md
reference_cdk_cli_bump_needs_a_local_install.md
reference_cdk_deploy_classifier_and_approval.md
reference_cdk_deploy_from_the_bang_runner_has_no_tty.md
reference_cdk_refactor_stack_split.md
reference_cdk_synth_python_resolution.md
reference_cfn_secret_dynamic_ref.md
reference_character_config_generated_page.md
reference_check_existing_page_before_building.md
reference_check_the_restart_archive_before_regenerating.md
reference_ci_artifact_quota_rollback.md
reference_ci_deploy_race_manual_overwrite.md
reference_ci_extracted_script_needs_checkout.md
reference_ci_masking_and_creds.md
reference_cicd_red_and_archive_moves.md
reference_clear_keeps_the_mcp_bridge.md
reference_closing_an_alarm_owner_issue_breaks_citations.md
reference_cloudfront_404_cache_smoke.md
reference_cloudfront_forwards_client_xff_unchanged.md
reference_cloudwatch_alarm_week_cap.md
reference_cloudwatch_per_day_cost_reads.md
reference_cloudwatch_query_form_errors_read_as_defects.md
reference_co_owned_record_reput_erases_merged_fields.md
reference_codeql_overlay_caches_fill_the_actions_cache_cap.md
reference_collect_only_lane_hides_infunction_imports.md
reference_concurrent_prs_union_breach_size_gate.md
reference_config_prefix_is_delete_denied.md
reference_conflict_resolution_ate_a_return.md
reference_conflicting_pr_mints_no_checks.md
reference_content_policy_allowlist_follows_path.md
reference_correction_invisible_by_render_filter.md
reference_cost_explorer_books_bedrock_a_day_late.md
reference_cost_tracker_sync_owned_rows.md
reference_coverage_tranche_x_privacy_gate_union_breach.md
reference_css_token_guard_vs_visual_qa.md
reference_dark_flag_waiver_reason_rots_when_reach_changes.md
reference_data_driven_dark_states.md
reference_delete_branch_closes_stacked_pr.md
reference_deny_one_partition_with_foranyvalue_leadingkeys.md
reference_deploy_api_before_frontend.md
reference_deploy_coach_intelligence_excludes_the_worker.md
reference_deploy_from_main_not_worktree_branch.md
reference_deploy_gate_approval_and_recovery.md
reference_deploy_timestamp_is_not_the_commit.md
reference_describe_alarms_hides_composites.md
reference_dev_session_ai_spend_cap.md
reference_discovery_bias_loose_but_gate_the_verb.md
reference_dispatch_pat_expiry.md
reference_doc_index_strict_ci_only.md
reference_doc_sync_literal_treadmill.md
reference_docs_current_truth_only.md
reference_docs_only_commit_reds_every_pr_not_main.md
reference_docsync_apply_writes_inside_conflict_blocks.md
reference_docsync_literal_cross_pr_drift.md
reference_docsync_stamp_is_utc.md
reference_driver_commits_strip_hook_literals.md
reference_dry_run_is_a_name_not_a_guarantee.md
reference_editions_withheld_at_serve_time.md
reference_eight_sleep_pod6_from_2026_12_13.md
reference_enumerate_all_leases_after_every_merge.md
reference_epic_checklists_stale_by_construction.md
reference_event_delay_vs_swallow_and_accumulated_deploys.md
reference_extract_the_right_real_source.md
reference_extraction_never_baseline_raise.md
reference_fail_closed_paths_need_a_live_proof.md
reference_fail_closed_scoped_to_artifact_not_lane.md
reference_failing_to_find_is_not_evidence_of_absence.md
reference_ffmpeg_slim_brew_and_ass_units.md
reference_fixture_must_be_the_wire.md
reference_freshness_window_writer_cadence.md
reference_frozen_artifact_supersede_annotation.md
reference_frozen_prereg_is_stamped_fix_the_test.md
reference_future_genesis_breaks_rules_not_just_tests.md
reference_gate_prose_is_a_parsed_interface.md
reference_gate_registration_before_deploy.md
reference_gated_run_is_a_deploy_group_lease.md
reference_genesis_week_present_none.md
reference_gh_hosts_yml_write_race.md
reference_gh_merge_takes_branch_not_integration_tree.md
reference_gh_merge_worktree_branch_switch.md
reference_gh_pr_checks_empty_is_not_green.md
reference_git_add_a_sweeps_concurrent_agent_edits.md
reference_git_checkout_path_destroys_your_own_edit.md
reference_git_stash_shared_across_worktrees.md
reference_github_env_protection_private_flip.md
reference_github_event_swallow_recovery.md
reference_github_oidc_sub_claim_carries_owner_and_repo_ids.md
reference_github_token_push_never_dispatches.md
reference_gitleaks_push_only.md
reference_golden_tests_wallclock.md
reference_google_tts_per_sentence_limit.md
reference_grounder_evidence_excludes_current_turn.md
reference_guard_the_set_not_the_instance.md
reference_habit_registry_rename_needs_id_first.md
reference_habitify_write_api_and_skill.md
reference_harness_must_track_its_call_site.md
reference_hazard_gate_before_model.md
reference_hevy_routine_notes_never_land.md
reference_hevy_treadmill_double_counts_with_strava.md
reference_iam_parity_codified_broken_state.md
reference_import_time_frozen_globals_test_trap.md
reference_in_the_bundle_is_not_on_the_path.md
reference_inrepo_worktree_pollutes_scanners.md
reference_integration_branch_lanes_and_the_gate_tip.md
reference_io_threshold_tall_sections.md
reference_isbad_is_a_scalar_detector.md
reference_issue_closed_against_unmerged_pr.md
reference_job_timeout_renders_as_cancelled.md
reference_judge_flake_ground_truth.md
reference_judge_reproducing_false_positive_shapes.md
reference_lambda_perf_measure_at_origin.md
reference_landing_several_preview_page_lanes.md
reference_lane_agents_stop_only_their_own_pids.md
reference_lane_branch_must_not_carry_counter_file.md
reference_launchd_tcc_documents.md
reference_layer_shipped_deps_dependabot_blind.md
reference_lease_steward_must_outlive_the_tip.md
reference_llm_json_maxtokens_truncation.md
reference_local_axe_blind_to_color_mix_contrast.md
reference_local_black_vs_pinned_black.md
reference_local_render_qa.md
reference_macrofactor_replay_goes_through_the_upload_prefix.md
reference_magicmock_pagination_oom_runner_shutdown.md
reference_mcp_bridge_key_rotation_detach.md
reference_mcp_bundle_needs_reading.md
reference_measure_before_accepting_a_defect_rate.md
reference_measure_before_believing_the_premise.md
reference_merge_queue_no_blind_add.md
reference_merge_verdict_separate_command.md
reference_merged_is_not_deployed.md
reference_module_relative_config_paths_must_not_encode_depth.md
reference_negated_closing_keyword_still_closes.md
reference_never_diagnose_from_a_truncated_log_line.md
reference_new_site_page_registries.md
reference_no_tool_attribution_trailers.md
reference_node_check_lazy_parse.md
reference_og_card_fonts_tofu.md
reference_one_cause_two_red_workflows.md
reference_one_datapoint_three_consumers.md
reference_orphan_gate_inline_writer_literal.md
reference_overnight_driver_mechanisms_2026_10_10.md
reference_package_import_breaks_sys_modules_stubs.md
reference_partition_scoped_sweep_rots_when_partition_gains_classes.md
reference_platform_facts_maintained_literal.md
reference_platform_logger_capture_and_dark_module_loggers.md
reference_pr_checks_lack_mypy_gate.md
reference_premerge_registration_moves_the_census.md
reference_prereg_dry_run_review.md
reference_prompt_structural_guarantees.md
reference_prose_about_a_closing_keyword_is_one.md
reference_push_ci_silent_death.md
reference_pytest_pipe_exit_code.md
reference_qa_smoke_alarm_window_load_bearing.md
reference_qa_smoke_runs_at_1130_pt.md
reference_r8st6_iam_review_gate.md
reference_rate_limit_must_charge_the_fanout.md
reference_read_for_a_later_adr_amendment.md
reference_read_the_deploy_critical_lane_by_name.md
reference_rebase_continue_phantom_wedge.md
reference_rebase_merge_queue_discipline.md
reference_reconcile_bot_handles_main_literals.md
reference_reconcile_job_cannot_derive_census.md
reference_reconcile_parent_run_owns_the_deploy.md
reference_reexport_is_not_a_patch_point.md
reference_regen_invoke_email_lambda_trap.md
reference_reject_a_gated_run_pinned_to_a_stale_sha.md
reference_removing_a_confound_reveals_the_second_defect.md
reference_reordering_sync_steps_changes_what_each_step_owns.md
reference_repo_claude_md_outranks_the_runtime_instruction.md
reference_rerun_reuses_the_original_merge_commit.md
reference_reset_pipeline_exits_0_over_ci_doc_gates.md
reference_reset_pipeline_owned_manifest_clobber.md
reference_retiring_stale_worktrees_bundle_by_ref_then_reap.md
reference_rollback_partial_fires_mixed_fleet.md
reference_ruff_full_dir_set.md
reference_s3_first_config_invalidates_local_measurement.md
reference_saturated_alarm_hides_its_own_findings.md
reference_scratchpad_is_shared_across_concurrent_agents.md
reference_security_docs_never_via_hand_twin.md
reference_session_limit_window_and_workflow_resume.md
reference_shallow_clone_git_gates.md
reference_shared_scratchpad_clobbers_pr_bodies.md
reference_ship_the_mechanism_print_the_residual.md
reference_single_file_deploy_strips_siblings.md
reference_site_api_layer_manual_attach.md
reference_site_deploy_superseded_skip.md
reference_site_js_test_and_build_pairs.md
reference_site_rollback_rerun_full_not_failed.md
reference_site_smoke_transient_timeout_rollback.md
reference_small_gap_reset_false_positive.md
reference_smoke_invalidation_race.md
reference_stack_census_prs_on_a_nonstrict_ruleset.md
reference_stale_behind_a_fresh_timestamp.md
reference_stale_data_row_reverts_code_deploy.md
reference_strava_uploader_setup_2026_10_26.md
reference_strptime_is_the_inverse_of_a_clock.md
reference_structural_set_is_not_a_ci_proxy.md
reference_suppressor_rules_must_be_structural.md
reference_svg_text_outline_and_theme_bake.md
reference_svg_type_floor_truth.md
reference_swallowed_push_no_runs_at_all.md
reference_task_notification_exit_codes_lie.md
reference_test_importing_aws_cdk_reds_ci.md
reference_test_layer_dep_import_collection_red.md
reference_the_acceptance_box_can_be_vacuous_on_its_own_incident.md
reference_the_cdk_asset_is_the_directory_not_the_zip.md
reference_the_census_enumerates_tracked_files.md
reference_the_closure_sweep_reads_your_own_verdict_prose.md
reference_the_doc_literal_merge_treadmill.md
reference_the_expired_lens_clocks_reset_only_through_review_full.md
reference_the_first_denial_masks_the_second.md
reference_the_publication_gate_empties_a_sentence_that_echoes_stored_words.md
reference_the_required_ci_job_runs_at_its_own_wallclock_ceiling.md
reference_the_root_smoke_pins_homepage_markup_pr_ci_never_runs_it.md
reference_the_rubric_can_be_the_finding_generator.md
reference_the_squash_message_is_a_fourth_text.md
reference_the_tip_does_not_carry_a_superset_of_its_ancestors_deploys.md
reference_time_dependent_gate_outside_its_window.md
reference_token_overlap_misses_structural_cloning.md
reference_two_module_size_guards.md
reference_unattended_lambda_invoke_stall.md
reference_uncommitted_worktree_reaped_while_session_idle.md
reference_verification_lessons_2026_11_23.md
reference_verify_bundle_boot_is_the_real_gate.md
reference_volatile_timestamp_in_asserted_blob.md
reference_withings_transient_refresh.md
reference_workflow_step_deps_and_first_apply.md
reference_worktree_agent_path_reuse.md
reference_worktree_case_insensitive_pollution.md
reference_wrap_gates_gather_is_not_read_only.md
reference_zero_checks_means_conflict_first.md
security_r22_mcp_token_exposure.md
user_who_is_matthew.md
```
<!-- LEDGER-SNAPSHOT:END -->

## Rule-class entries — `feedback_*`, `reference_*`, `security_*`

| memory file | type | home | status |
|---|---|---|---|
| `feedback_agent_rubrics_never_outrank_owner_labels.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §2.9 | already-homed |
| `feedback_clarify_conversationally.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §3a.2 | homed-here |
| `feedback_concurrent_session_worktree.md` | feedback | `.claude/agents/worktree-implementer.md` 0b/1 + `docs/CONVENTIONS.md` §7 + `docs/SITE_UPLEVEL_PLAYBOOK.md` § gotchas | already-homed |
| `feedback_default_keep_going.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §3a.3 + §5.2 | homed-here |
| `feedback_deploy_s3.md` | feedback | `CLAUDE.md` (Public Website: deploy) + `docs/SITE_UPLEVEL_PLAYBOOK.md` § deploy surface | already-homed |
| `feedback_deploy_two_prefixes.md` | feedback | superseded by the THREE-prefix rule — `docs/CONVENTIONS.md` §7 (#2019) | superseded |
| `feedback_garmin_rate_limit.md` | feedback | `docs/DECISIONS.md` ADR-074 + `docs/ACCOUNTS.md` | already-homed |
| `feedback_hae_water_dedup.md` | feedback | `docs/IDEMPOTENCY.md` + `docs/SCHEMA.md` (`_rd_water_intake_ml`) | already-homed |
| `feedback_heartbeat_progress.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §3a.1 | homed-here |
| `feedback_ideation_include_offsite_channels.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §3a.6 | homed-here |
| `feedback_instagram_story_post_rulings_2026_09_27.md` | feedback | — narrative: dated owner rulings on one post series, recorded where the posts are built | narrative |
| `feedback_never_ask_inline_overnight.md` | feedback | — off-repo: the unattended-driver brief that carries this rule lives in `~/.claude/plans/`, outside this tree | off-repo |
| `feedback_no_cycle_count_on_the_site_2026_09_26.md` | feedback | `docs/SITE_TRANSFORMATION_V7.md` §0/§14 and ADR-157 (the cycle count is internal; the public frame is the experiment and the day); the mechanism is the vocabulary ledger's `cycle` row in `ledgers/site_vocabulary_residue.py` (shrink-only, 2 unlisted pages) | homed-here |
| `feedback_no_topless_photos_on_the_site_2026_10_03.md` | feedback | `tests/test_site_chrome.py` (`test_no_withdrawn_asset_is_on_a_reader_surface`) guards an image the owner withdrew (#3761), registered by the digest of its stem (#6654); the wider rule (the 2026-10-03 photo ruling, on every reader surface, prototype or card) is an owner ruling with no repo home yet | homed-here |
| `feedback_partial_acceptance_is_not_a_close.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §2.1 + `.claude/skills/land/SKILL.md` §5 | already-homed |
| `feedback_prod_deploy_authorization.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §5 (placed by #3264) | already-homed |
| `feedback_rest_and_params_multifactor.md` | feedback | `docs/DECISIONS.md` (ADR-066/068: rest is a multi-factor coach judgment, never auto-set) | already-homed |
| `feedback_review_ritual_model_identity.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §3a.5 | homed-here |
| `feedback_rulings_2026_09_27_session_ax.md` | feedback | — narrative: dated owner rulings, each recorded on its own issue | narrative |
| `feedback_rulings_2026_09_30_session_bb.md` | feedback | — narrative: dated owner rulings, each recorded on its own issue (#4503, #4255, #4267) | narrative |
| `feedback_rulings_2026_10_02_session_bd.md` | feedback | — narrative: dated owner rulings, each recorded on its own issue (#4261, #4343/#4547, #3761, #4544) | narrative |
| `feedback_sensitive_content.md` | feedback | the mechanism: `docs/DATA_GOVERNANCE.md` + the content filter in `deploy/sync_site_to_s3.sh`; the vocabulary itself is OFF-repo by design (#2503) | already-homed |
| `feedback_site_clean_direction_confirmed_2026_10_03.md` | feedback | `docs/design/v8/README.md` + `site/assets/css/clean.css` and its drift checks in `scripts/check_css_tokens.py` (#4581) | already-homed |
| `feedback_site_redesign_rulings_2026_10_04.md` | feedback | — off-repo: the owner's design rulings for the site redesign, quoted; the plan they amend is private (`~/.claude/plans/`) and the build order is carried by epic 4580's stories | off-repo |
| `feedback_site_ground_up_rethink_2026_09_26.md` | feedback | `docs/SITE_TRANSFORMATION_V7.md` (§0 the ruling verbatim, §2 the order rule, §12 the cut-over bar) and ADR-157 — the site is one serialised investigation, nine reachable pages, graded against a Reddit/HN reader and the subject | homed-here |
| `feedback_site_job_the_cafe_test_2026_10_03.md` | feedback | `docs/design/v8/README.md` states the approved direction; epic #4580's Problem and rules carry the owner's test and the review loop | already-homed |
| `feedback_site_pacific_time.md` | feedback | `docs/CONVENTIONS.md` §7 (DATE# keys and reader-facing dates are Pacific) + `docs/IDEMPOTENCY.md` | homed-here |
| `feedback_site_v6_overnight_authority_2026_09_25.md` | feedback | — narrative: a dated one-night owner grant (merge authority on #4182's site PRs, the pillars call delegated, boards standing in for the interview); the durable rule it produced is ADR-156 | narrative |
| `feedback_squash_merge_drops_unpushed_commits.md` | feedback | `docs/CONVENTIONS.md` §3 | already-homed |
| `feedback_subagent_pr_bodies_no_record_identifiers.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §2.11 + `.claude/agents/issue-filer.md` | already-homed |
| `feedback_usage_headroom_before_fanout.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §3a.4 | homed-here |
| `feedback_verify_agent_findings.md` | feedback | `.claude/agents/finding-verifier.md` + `docs/OPERATING_DISCIPLINE.md` §1.1 | already-homed |
| `feedback_verify_sources_from_registry.md` | feedback | `CLAUDE.md` (read the registry facets) + `lambdas/ingestion/source_registry.py` | already-homed |
| `feedback_watchers_exit_on_terminal_not_green.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §3.5 | already-homed |
| `project_platform_plan_2026_10_03.md` | project | — off-repo: the plan covers private career and commercial options and lives in `~/.claude/plans/`; its build work is epic #4580 | off-repo |
| `project_session_ah_2026_09_16.md` | project | session record — the night's work, its numbers and the four text-match catches; the RULES it produced are homed in their own reference rows | narrative |
| `project_session_ai_2026_09_17.md` | project | session record — the corrections, the closures and their live evidence; the RULES it produced are homed in their own reference rows | narrative |
| `reference_a_cancelled_ci_rollup_hides_real_failures.md` | reference | `docs/CONVENTIONS.md` §4 (CI gate ordering) — the rule is "a `cancelled` rollup is not a timeout; enumerate the failed STEPS before concluding" | already-homed |
| `reference_a_check_after_truncation_launders_the_defect.md` | reference | `.claude/skills/prove-it/SKILL.md` Q4 (the full text, not a transform that removed the evidence) | homed-here |
| `reference_a_check_that_measures_nothing_returns_clean.md` | reference | `.claude/skills/prove-it/SKILL.md` Q3 (print the denominator) + `.claude/agents/finding-verifier.md` 7 | already-homed |
| `reference_a_ci_gate_that_cannot_fail.md` | reference | `.claude/skills/prove-it/SKILL.md` § dark (a ⚠ and exit 0) + `.claude/skills/land/SKILL.md` §1 + `docs/OPERATING_DISCIPLINE.md` §3.4 | already-homed |
| `reference_a_ci_warning_that_no_action_can_clear.md` | reference | `docs/CONVENTIONS.md` §4 (CI gate ordering / warning-channel hygiene) — the rule is "a warning no action can clear must be structurally suppressed, not acknowledged away"; the live instance is #3476 | already-homed |
| `reference_a_citation_string_is_not_an_owner.md` | reference | `docs/CONVENTIONS.md` §9 (alarm-citation gate, `scripts/check_alarm_citations.py`) | already-homed |
| `reference_a_client_cap_below_the_callee_p50.md` | reference | `lambdas/web/board_quality_gate.py` docstring (the measurement + derivation command) + `docs/DECISIONS.md` ADR-108 amendment 2026-09-01 | already-homed |
| `reference_a_comparison_gate_is_blind_when_both_sides_agree.md` | reference | `deploy/config_provenance_audit.py` (grade ONE artifact against the clock via its own `_built_at`, never against a peer that can agree with it while both are wrong) | already-homed |
| `reference_a_correct_rule_with_a_narrow_denominator.md` | reference | `.claude/skills/prove-it/SKILL.md` Q3 (is the denominator the live surface?) | homed-here |
| `reference_a_dependency_missing_makes_a_gate_dark.md` | reference | `.claude/skills/prove-it/SKILL.md` § what could make it dark; `scripts/skill_lint.py` header | already-homed |
| `reference_a_derived_artifact_needs_its_lane.md` | reference | `.claude/skills/new-machinery/SKILL.md` § traps | already-homed |
| `reference_a_filed_issues_mechanism_is_a_hypothesis.md` | reference | `docs/CONVENTIONS.md` §7 (a filed issue's stated mechanism is a hypothesis — reproduce before implementing; `describe-stack-events` is the decisive "did that deploy ship X") | homed-here |
| `reference_a_gate_that_cannot_be_satisfied_trains_readers_to_skip_it.md` | reference | `scripts/closure_sweep.py` (measure the corpus before scoping an exemption; never mint a synthetic signal to clear a gate) | already-homed |
| `reference_a_measurement_that_aborts_reports_zero.md` | reference | `.claude/skills/prove-it/SKILL.md` Q3 + `.claude/agents/finding-verifier.md` 7 + `scripts/mypy_disable_cost.py` header | already-homed |
| `reference_a_mutation_must_actually_mutate.md` | reference | `.claude/skills/new-machinery/SKILL.md` Q2 (mutation-proven both directions) + `docs/CONVENTIONS.md` §9a | already-homed |
| `reference_a_page_level_overflow_measure_is_blind.md` | reference | `tests/visual_qa.py` (measure overflow per CHILD against its container — page-level `scrollWidth` reads 0 when a child escapes a non-scrolling parent) | already-homed |
| `reference_a_pre_declared_red_is_not_a_read_lane.md` | reference | `docs/OPERATING_DISCIPLINE.md` §1.8 | already-homed |
| `reference_a_proof_ledger_needs_its_own_freshness_guard.md` | reference | `docs/CONVENTIONS.md` §9 + `tests/test_gate_census_2578.py` | already-homed |
| `reference_a_rollback_whose_scope_cannot_reach_its_trigger.md` | reference | `docs/CONVENTIONS.md` §4b (what the site auto-rollback can and cannot reach) + `docs/OPERATING_DISCIPLINE.md` §5.6 | homed-here |
| `reference_a_sweep_one_import_away.md` | reference | `docs/CONVENTIONS.md` §4a1 (#2924) + `tests/premerge_derivation.py` | already-homed |
| `reference_a_test_that_plants_into_the_shared_tree.md` | reference | `tests/test_direction_of_travel_ruling_3293.py` (a test that writes into the shared checkout is a race once the lane runs parallel — plant into tmp_path) | already-homed |
| `reference_a_text_match_reads_the_comment_explaining_it.md` | reference | `tests/test_pk_census_one_home_3860.py` (`_strip_docstrings` + its both-ways control — a check over source TEXT reads the prose explaining the check) | already-homed |
| `reference_a_transform_can_be_correct_and_unreachable.md` | reference | `.claude/skills/new-machinery/SKILL.md` § traps (set equality both directions) + `.claude/skills/land/SKILL.md` §4 | homed-here |
| `reference_a_vacuous_negative_control.md` | reference | `.claude/skills/prove-it/SKILL.md` Q1 + `.claude/agents/finding-verifier.md` 7 | already-homed |
| `reference_a_verified_stamp_is_a_human_claim.md` | reference | `docs/OPERATING_DISCIPLINE.md` §4.2 + `.claude/agents/finding-verifier.md` (standing cautions) | already-homed |
| `reference_a_zombie_lease_steward_rejected_179_gates.md` | reference | — narrative: one incident; the boot-time `ps` check for stale loops is in the off-repo driver brief | narrative |
| `reference_absence_read_as_success.md` | reference | `docs/CHARTER.md` (the derivation-guard primitive — derive, never trust a local copy) + the instance guards `tests/test_backup_agent_path_contract.py`, `scripts/check_main_green.py` HEAD-COVERAGE, #3378 | already-homed |
| `reference_absent_check_invisible_to_fail_filter.md` | reference | `docs/OPERATING_DISCIPLINE.md` §3.7 | already-homed |
| `reference_accuracy_gate_signed_metrics.md` | reference | `tests/accuracy_audit.py` (signed `progress_pct`) | already-homed |
| `reference_adr099_score_inverts_priority.md` | reference | `docs/OPERATING_DISCIPLINE.md` §2.7 | already-homed |
| `reference_agent_commit_and_the_throughput_fix.md` | reference | `.claude/agents/worktree-implementer.md` non-negotiables + `deploy/agent_commit.sh` header + `docs/CONVENTIONS.md` §12b | already-homed |
| `reference_agent_commit_directory_arg_destroys.md` | reference | fixed by #2897 — `docs/CONVENTIONS.md` §12b | superseded |
| `reference_agent_commit_directory_is_not_a_name.md` | reference | fixed by #2897 — `docs/CONVENTIONS.md` §12b (a directory now COVERS its files) | superseded |
| `reference_ai_gate_blocking_deploys.md` | reference | resolved by #1921 — `docs/DECISIONS.md` ADR-125 amendment (content findings no longer revert code) | superseded |
| `reference_an_enumeration_query_is_a_member_of_its_own_set.md` | reference | `docs/REVIEW_METHODOLOGY.md` (an enumeration written beside a registry is a member of the set it enumerates — derive the list, never hand-type it) | already-homed |
| `reference_an_epic_can_pass_every_box_and_fail_its_outcome.md` | reference | `docs/OPERATING_DISCIPLINE.md` §2.2 | already-homed |
| `reference_an_instrument_in_deploy_cannot_run_in_a_lambda.md` | reference | `lambdas/experiment/pk_census.py` (module docstring, "WHY IT LIVES HERE AND NOT IN deploy/" — deploy/ is never staged into the bundle) | homed-here |
| `reference_api_before_frontend_autodeploy_race.md` | reference | `docs/CONVENTIONS.md` §9 (`scripts/check_api_before_frontend.py`, #2831) | already-homed |
| `reference_api_schema_capture_wholesale.md` | reference | `docs/TESTING.md` § traps (API schema baselines are captured wholesale) | homed-here |
| `reference_arming_a_semantic_gate_needs_a_baseline.md` | reference | `.claude/skills/new-machinery/SKILL.md` § traps | already-homed |
| `reference_asset_hasher_comment_paths.md` | reference | `docs/SITE_UPLEVEL_PLAYBOOK.md` § gotchas (asset-hash bullet: comments count as edges) | homed-here |
| `reference_asset_hashing_full_graph.md` | reference | `docs/SITE_UPLEVEL_PLAYBOOK.md` § gotchas | already-homed |
| `reference_ast_walk_annassign_blindness.md` | reference | `tests/test_wallclock_fixture_bombs_2376.py`, `tests/test_site_api_namespace_guard_3002.py` (AnnAssign walked) | already-homed |
| `reference_audit_mislabels_loadbearing_dirs.md` | reference | — narrative: one audit's mislabelling; the rule it implies is CHARTER's registry primitive | narrative |
| `reference_auto_mode_classifier_prompts_regardless_of_allow_rules.md` | reference | — off-repo: the cause is the Claude Code permission MODE (auto mode's classifier decides independently of `permissions.allow`); the fix is the owner's mode choice, the session reflex is one fleet deploy per checkpoint in auto mode | off-repo |
| `reference_autoclose_keyword_ignores_negation.md` | reference | `docs/OPERATING_DISCIPLINE.md` §2.5 | already-homed |
| `reference_averagejoematt_dns_and_mail.md` | reference | `docs/INFRASTRUCTURE.md` (registrar vs hosted zone) + `docs/ACCOUNTS.md` | already-homed |
| `reference_backlog_drain_epic_tails.md` | reference | `docs/OPERATING_DISCIPLINE.md` §2.8 | already-homed |
| `reference_baselining_needs_severity_free_write.md` | reference | fixed by #2981 — `tests/truth_baseline_audit.py` (the write path is severity-free; gating stays high-only at read time) | superseded |
| `reference_black_corrupts_json.md` | reference | `docs/CONVENTIONS.md` §7 | already-homed |
| `reference_black_pin_path_skew.md` | reference | `docs/CONVENTIONS.md` §9 (pre-commit: the format gate resolves the pin) + `scripts/install_hooks.sh` | already-homed |
| `reference_budget_ceiling_fractional_bands.md` | reference | `docs/COST_TRACKER.md` § budget guardrails + `docs/DECISIONS.md` ADR-133 | already-homed |
| `reference_budget_tier_band_availability.md` | reference | `docs/DECISIONS.md` ADR-125 amendment (tier ≥1 is the default state) + `docs/COST_TRACKER.md` § tier residence | already-homed |
| `reference_cdk_apigwv2_stage_route_settings.md` | reference | — narrative: a one-off CDK construct workaround, dated | narrative |
| `reference_cdk_asset_staging_glitch.md` | reference | `docs/CONVENTIONS.md` §5 | already-homed |
| `reference_cdk_deploy_classifier_and_approval.md` | reference | `docs/CONVENTIONS.md` §4d.2 + `deploy/cdk_deploy.sh` | already-homed |
| `reference_cdk_refactor_stack_split.md` | reference | `docs/CONVENTIONS.md` §6 (moving a function between stacks) | homed-here |
| `reference_cdk_synth_python_resolution.md` | reference | `deploy/cdk_deploy.sh` (pins its own venv for synth) | already-homed |
| `reference_cfn_secret_dynamic_ref.md` | reference | — narrative: a one-off CloudFormation detail (region-local secret refs) | narrative |
| `reference_character_config_generated_page.md` | reference | `docs/SITE_AUTHORING.md` §3 (generated pages) + `scripts/v4_build_evidence.py` | already-homed |
| `reference_check_existing_page_before_building.md` | reference | `.claude/skills/design-implement/SKILL.md` (check the URL first) + `tests/qa_manifest.py` | already-homed |
| `reference_check_the_restart_archive_before_regenerating.md` | reference | `docs/RUNBOOK.md` § Restart Pipeline (two reset reflexes: `archived_to`) | homed-here |
| `reference_ci_artifact_quota_rollback.md` | reference | — narrative: a dated GitHub artifact-quota incident; the rollback rule is CONVENTIONS §4b | narrative |
| `reference_ci_deploy_race_manual_overwrite.md` | reference | `docs/CONVENTIONS.md` §6 (live-code drift) | already-homed |
| `reference_ci_extracted_script_needs_checkout.md` | reference | `docs/CONVENTIONS.md` §4 (gate ordering) + `.github/workflows/ci-lint.yml` | already-homed |
| `reference_ci_masking_and_creds.md` | reference | `docs/SITE_UPLEVEL_PLAYBOOK.md` § verification checklist (creds-blanked) + `docs/CONVENTIONS.md` §4 (FAKE-creds parity run) | already-homed |
| `reference_cicd_red_and_archive_moves.md` | reference | `scripts/check_main_green.py` (the wrap green-main gate) | already-homed |
| `reference_cloudfront_404_cache_smoke.md` | reference | `deploy/smoke_test_site.sh` (cache-aware reads, #1526) + `docs/CONVENTIONS.md` §9 (#2831) | already-homed |
| `reference_cloudfront_forwards_client_xff_unchanged.md` | reference | `docs/CONVENTIONS.md` §9a + `tests/test_rate_limit_identity_1221.py` | already-homed |
| `reference_cloudwatch_alarm_week_cap.md` | reference | — narrative: an AWS limit noted once; encoded in the alarm definitions | narrative |
| `reference_cloudwatch_query_form_errors_read_as_defects.md` | reference | `docs/OPERATING_DISCIPLINE.md` §1.3 + `.claude/agents/finding-verifier.md` 6 | already-homed |
| `reference_co_owned_record_reput_erases_merged_fields.md` | reference | `docs/INCIDENT_LOG.md` (the 2026-09-02 ACWR row records the class); the mechanical guard (co-owned-fields-survive-re-put contract test + merged-timestamp dead-man) is #3443's acceptance and lands with it | already-homed |
| `reference_collect_only_lane_hides_infunction_imports.md` | reference | `docs/CONVENTIONS.md` §4a (deploy-critical lane) + `tests/conftest.py` | already-homed |
| `reference_concurrent_prs_union_breach_size_gate.md` | reference | `docs/CONVENTIONS.md` §9 (lane-subset / union-breach class, #3025 full-suite pre-merge) | already-homed |
| `reference_conflict_resolution_ate_a_return.md` | reference | — narrative: a single merge-conflict slip; the class is the merge-train header's rule | narrative |
| `reference_conflicting_pr_mints_no_checks.md` | reference | `.claude/skills/reconcile-branch/SKILL.md` | already-homed |
| `reference_content_policy_allowlist_follows_path.md` | reference | `docs/DECISIONS.md` ADR-146 (path-keyed registries move in the same commit as the code) + `.claude/skills/journal-interview/SKILL.md` | already-homed |
| `reference_correction_invisible_by_render_filter.md` | reference | `docs/SITE_UPLEVEL_PLAYBOOK.md` § hard-won gotchas (check the renderer's filters) | homed-here |
| `reference_cost_tracker_sync_owned_rows.md` | reference | `docs/COST_TRACKER.md` header (sync-owned literals) | homed-here |
| `reference_coverage_tranche_x_privacy_gate_union_breach.md` | reference | `docs/CONVENTIONS.md` §9 (union-breach class) + `docs/ENGINEERING_STANDARDS.md` | already-homed |
| `reference_css_token_guard_vs_visual_qa.md` | reference | `docs/SITE_UPLEVEL_PLAYBOOK.md` § verification checklist (`tests/test_css_tokens.py` on any CSS diff) | homed-here |
| `reference_dark_flag_waiver_reason_rots_when_reach_changes.md` | reference | `docs/CONVENTIONS.md` §4 | homed-here |
| `reference_data_driven_dark_states.md` | reference | `docs/OPERATING_DISCIPLINE.md` §1.9 (a red on your PR is a hypothesis until it reds on pristine main) | homed-here |
| `reference_delete_branch_closes_stacked_pr.md` | reference | `docs/OPERATING_DISCIPLINE.md` §2.6 | already-homed |
| `reference_deploy_api_before_frontend.md` | reference | `docs/CONVENTIONS.md` §9 (#2831) + `deploy/smoke_test_site.sh` | already-homed |
| `reference_deploy_coach_intelligence_excludes_the_worker.md` | reference | `.claude/skills/deploy/SKILL.md` (special case: coach specs + worker, both halves) | homed-here |
| `reference_deploy_from_main_not_worktree_branch.md` | reference | `docs/CONVENTIONS.md` §2 | already-homed |
| `reference_deploy_gate_approval_and_recovery.md` | reference | `docs/CONVENTIONS.md` §4d + `deploy/approve_deployment.sh` | already-homed |
| `reference_deploy_timestamp_is_not_the_commit.md` | reference | `.claude/skills/land/SKILL.md` §4 + `deploy/verify_deployed_symbol.sh` | already-homed |
| `reference_describe_alarms_hides_composites.md` | reference | `deploy/restart_verify.py` (the #2116 leg, now passing AlarmTypes) + `tests/test_composite_alarm_lookup_3390.py` — the rule is pinned as an executable guard | already-homed |
| `reference_discovery_bias_loose_but_gate_the_verb.md` | reference | `.claude/skills/new-machinery/SKILL.md` § traps (strict on the verb, wide on the object) | homed-here |
| `reference_doc_index_strict_ci_only.md` | reference | `scripts/check_doc_index.py` header (Local == CI, #1965) | already-homed |
| `reference_doc_sync_literal_treadmill.md` | reference | `docs/CONVENTIONS.md` §4a1 (#2982/#3101) | already-homed |
| `reference_docs_current_truth_only.md` | reference | `docs/OPERATING_DISCIPLINE.md` §4.4 (write current truth, never intended truth) | homed-here |
| `reference_docs_only_commit_reds_every_pr_not_main.md` | reference | `docs/CONVENTIONS.md` §3 | homed-here |
| `reference_docsync_apply_writes_inside_conflict_blocks.md` | reference | `.claude/skills/reconcile-branch/SKILL.md` | already-homed |
| `reference_docsync_literal_cross_pr_drift.md` | reference | `docs/CONVENTIONS.md` §4c | already-homed |
| `reference_docsync_stamp_is_utc.md` | reference | `deploy/sync_doc_metadata.py` + `docs/CONVENTIONS.md` §4c | already-homed |
| `reference_driver_commits_strip_hook_literals.md` | reference | `docs/CONVENTIONS.md` § facts that drift (on a branch, none of that applies) + `deploy/agent_commit.sh` | already-homed |
| `reference_enumerate_all_leases_after_every_merge.md` | reference | `.claude/skills/land/SKILL.md` §3 + `docs/INCIDENT_LOG.md` 2026-08-30 | already-homed |
| `reference_epic_checklists_stale_by_construction.md` | reference | `.claude/skills/wrap/SKILL.md` (e8)/(e9) + `docs/CONVENTIONS.md` §4a2 closure DoD (lands with #3341; interim: the rule's own body + this row) | homed-here |
| `reference_event_delay_vs_swallow_and_accumulated_deploys.md` | reference | `.claude/skills/land/SKILL.md` §2 (delay is not swallow) + §4 (a cancelled superseded Deploy) | homed-here |
| `reference_extract_the_right_real_source.md` | reference | `.claude/skills/prove-it/SKILL.md` Q4 (is this the code path the running system takes?) | homed-here |
| `reference_extraction_never_baseline_raise.md` | reference | `docs/OPERATING_DISCIPLINE.md` §4.3 | already-homed |
| `reference_fail_closed_paths_need_a_live_proof.md` | reference | `.claude/skills/prove-it/SKILL.md` § dark: a fail-closed path | homed-here |
| `reference_fail_closed_scoped_to_artifact_not_lane.md` | reference | `deploy/sync_site_to_s3.sh` (content-filter hold: regen held, exit 0) | already-homed |
| `reference_failing_to_find_is_not_evidence_of_absence.md` | reference | `docs/REVIEW_METHODOLOGY.md` (a negative finding must state the search that produced it — rejecting one candidate is a result about that candidate, never about the set) | homed-here |
| `reference_ffmpeg_slim_brew_and_ass_units.md` | reference | — off-repo: the vlog studio's tooling lives outside this repo | off-repo |
| `reference_fixture_must_be_the_wire.md` | reference | `docs/CONVENTIONS.md` §9a + `.claude/skills/prove-it/SKILL.md` Q4 | already-homed |
| `reference_freshness_window_writer_cadence.md` | reference | `docs/CONVENTIONS.md` §7 (config mirror audit: the writer's own TTL) | already-homed |
| `reference_frozen_artifact_supersede_annotation.md` | reference | `docs/OPERATING_DISCIPLINE.md` §4.5 (a frozen artifact keeps its numbers and gains a note) + `lambdas/operational/weight_truth_qa.py` | homed-here |
| `reference_future_genesis_breaks_rules_not_just_tests.md` | reference | `docs/CONVENTIONS.md` §7 (a staged future genesis breaks genesis-anchored RUNTIME rules, not just tests — bound the floor by `today`, never skip pre-start) | homed-here |
| `reference_gate_prose_is_a_parsed_interface.md` | reference | `.claude/skills/new-machinery/SKILL.md` § traps (a gate's reason string is a parsed interface) + `scripts/harvest_eval_fixtures.py` | homed-here |
| `reference_gate_registration_before_deploy.md` | reference | `docs/CONVENTIONS.md` §9 (declare in `deploy/api_deploy_sequencing.json`, #2831) + `docs/INCIDENT_LOG.md` 2026-08-02 | already-homed |
| `reference_gated_run_is_a_deploy_group_lease.md` | reference | `docs/OPERATING_DISCIPLINE.md` §5.3–5.5 + `.claude/skills/land/SKILL.md` §3 | already-homed |
| `reference_genesis_week_present_none.md` | reference | `docs/RUNBOOK.md` § Restart Pipeline (the present-None gate) + `deploy/smoke_test_site.sh` | already-homed |
| `reference_gh_merge_takes_branch_not_integration_tree.md` | reference | `deploy/merge_train.sh` header + `.claude/skills/reconcile-branch/SKILL.md` | already-homed |
| `reference_gh_merge_worktree_branch_switch.md` | reference | `.claude/skills/reconcile-branch/SKILL.md` + `.claude/skills/worktree/SKILL.md` | already-homed |
| `reference_gh_pr_checks_empty_is_not_green.md` | reference | `docs/CONVENTIONS.md` §9 (pre-commit: `scripts/assert_pr_green.py`) + `docs/OPERATING_DISCIPLINE.md` §3.7 | already-homed |
| `reference_git_add_a_sweeps_concurrent_agent_edits.md` | reference | `docs/OPERATING_DISCIPLINE.md` §3.2 | already-homed |
| `reference_git_checkout_path_destroys_your_own_edit.md` | reference | `docs/OPERATING_DISCIPLINE.md` §3.3 | already-homed |
| `reference_git_stash_shared_across_worktrees.md` | reference | `docs/CONVENTIONS.md` §7 | already-homed |
| `reference_github_env_protection_private_flip.md` | reference | `docs/DECISIONS.md` (#1319 ADR: required-ness is an owner toggle) + `docs/MANAGED_WHERE_LEDGER.md` | already-homed |
| `reference_github_event_swallow_recovery.md` | reference | `.claude/skills/land/SKILL.md` §2 | already-homed |
| `reference_github_token_push_never_dispatches.md` | reference | `.claude/skills/land/SKILL.md` §2 + `docs/CONVENTIONS.md` §9 (`head_coverage`) | already-homed |
| `reference_gitleaks_push_only.md` | reference | `docs/CONVENTIONS.md` §4 + `.github/workflows/ci-lint.yml` | already-homed |
| `reference_golden_tests_wallclock.md` | reference | `docs/CONVENTIONS.md` §7 + `tests/test_wallclock_fixture_bombs_2376.py` | already-homed |
| `reference_google_tts_per_sentence_limit.md` | reference | `lambdas/ai/google_tts.py` header (#2148) | already-homed |
| `reference_grounder_evidence_excludes_current_turn.md` | reference | — narrative: fixed by #2518; the harness rule it produced is homed (call-site row above) | narrative |
| `reference_guard_the_set_not_the_instance.md` | reference | `.claude/skills/new-machinery/SKILL.md` Q2 + `docs/CHARTER.md` | already-homed |
| `reference_harness_must_track_its_call_site.md` | reference | `.claude/skills/prove-it/SKILL.md` Q4 (does the harness match the production call site?) + `scripts/coach_chat_sim.py` | homed-here |
| `reference_hazard_gate_before_model.md` | reference | `docs/PROPORTIONALITY.md` (clinical-lite hazard gate row) + `lambdas/ai/safety_contract.py` | already-homed |
| `reference_hevy_treadmill_double_counts_with_strava.md` | reference | `lambdas/training/walking_volume.py` (the #4068 time-overlap de-dup) + `lambdas/training/recent_aerobic.py` | already-homed |
| `reference_iam_parity_codified_broken_state.md` | reference | `docs/CONVENTIONS.md` §6 (parity is not capability) | homed-here |
| `reference_import_time_frozen_globals_test_trap.md` | reference | `docs/TESTING.md` § traps (import-time env globals are order-fragile) | homed-here |
| `reference_in_the_bundle_is_not_on_the_path.md` | reference | `.claude/skills/land/SKILL.md` (verify by walking the producer's import closure inside the deployed zip; a zip grep proves shipping, never reachability) | already-homed |
| `reference_inrepo_worktree_pollutes_scanners.md` | reference | `.claude/agents/worktree-implementer.md` 0b + `scripts/lane_worktree.py` | already-homed |
| `reference_io_threshold_tall_sections.md` | reference | — narrative: a front-end detail already in DESIGN_SYSTEM_V5 (IntersectionObserver threshold 0) | narrative |
| `reference_issue_closed_against_unmerged_pr.md` | reference | `docs/OPERATING_DISCIPLINE.md` §2.4 | already-homed |
| `reference_job_timeout_renders_as_cancelled.md` | reference | `docs/OPERATING_DISCIPLINE.md` §4.6 | homed-here |
| `reference_judge_flake_ground_truth.md` | reference | `docs/OPERATING_DISCIPLINE.md` §1.5 | already-homed |
| `reference_judge_reproducing_false_positive_shapes.md` | reference | `docs/OPERATING_DISCIPLINE.md` §1.5 (a reproduced verdict is not thereby real) | homed-here |
| `reference_lambda_perf_measure_at_origin.md` | reference | `.claude/skills/land/SKILL.md` §5 (measure at origin, post-deploy) | homed-here |
| `reference_lane_branch_must_not_carry_counter_file.md` | reference | `.claude/skills/reconcile-branch/SKILL.md` §0 ("no branch may carry the counter file") + `docs/CONVENTIONS.md` §3 | already-homed |
| `reference_launchd_tcc_documents.md` | reference | `docs/NEW_MACHINE_BOOTSTRAP.md` §3c | already-homed |
| `reference_layer_shipped_deps_dependabot_blind.md` | reference | `docs/CONVENTIONS.md` §1 (the layer is retired; the class is gone with it) | already-homed |
| `reference_lease_steward_must_outlive_the_tip.md` | reference | `docs/CONVENTIONS.md` §4 | homed-here |
| `reference_llm_json_maxtokens_truncation.md` | reference | `docs/CONVENTIONS.md` §7 (an LLM JSON call whose `max_tokens` truncates falls back silently) | homed-here |
| `reference_local_axe_blind_to_color_mix_contrast.md` | reference | `docs/CONVENTIONS.md` §7 (local axe blind to color-mix contrast — prove by arithmetic, read CI's report.json) | homed-here |
| `reference_local_black_vs_pinned_black.md` | reference | `docs/CONVENTIONS.md` §9 (the format gate resolves the pin) + `scripts/install_hooks.sh` | already-homed |
| `reference_local_render_qa.md` | reference | `.claude/agents/render-qa.md` § harness rules | already-homed |
| `reference_magicmock_pagination_oom_runner_shutdown.md` | reference | — narrative: one runner OOM diagnosis; the fix is in the test that caused it | narrative |
| `reference_mcp_bridge_key_rotation_detach.md` | reference | `docs/RUNBOOK.md` § MCP Server Failure (two transports) + `docs/NEW_MACHINE_BOOTSTRAP.md` §3b + `docs/SECRETS_MAP.md` | already-homed |
| `reference_clear_keeps_the_mcp_bridge.md` | reference | — off-repo: a Claude Code client behaviour (`/clear` keeps the MCP subprocess), not a platform rule | off-repo |
| `reference_mcp_bundle_needs_reading.md` | reference | `.claude/skills/deploy/SKILL.md` (mcp special case) + `deploy/build_bundle.py` | already-homed |
| `reference_measure_before_accepting_a_defect_rate.md` | reference | `docs/OPERATING_DISCIPLINE.md` §1.7 | already-homed |
| `reference_measure_before_believing_the_premise.md` | reference | `docs/OPERATING_DISCIPLINE.md` §1.2 + `.claude/agents/finding-verifier.md` 5 | already-homed |
| `reference_merge_queue_no_blind_add.md` | reference | `docs/OPERATING_DISCIPLINE.md` §3.2 + `deploy/agent_commit.sh` | already-homed |
| `reference_merge_verdict_separate_command.md` | reference | `docs/OPERATING_DISCIPLINE.md` §3.7 + `.claude/skills/land/SKILL.md` §1 | already-homed |
| `reference_merged_is_not_deployed.md` | reference | `docs/OPERATING_DISCIPLINE.md` §2.3 + `.claude/skills/land/SKILL.md` §4 | already-homed |
| `reference_module_relative_config_paths_must_not_encode_depth.md` | reference | `CLAUDE.md` (ADR-146 paragraph: `common.repo_config`) | already-homed |
| `reference_negated_closing_keyword_still_closes.md` | reference | `docs/OPERATING_DISCIPLINE.md` §2.5 | already-homed |
| `reference_never_diagnose_from_a_truncated_log_line.md` | reference | `docs/OPERATING_DISCIPLINE.md` §1.4 + `.claude/agents/finding-verifier.md` 8 | already-homed |
| `reference_new_site_page_registries.md` | reference | `docs/SITE_AUTHORING.md` + `tests/qa_manifest.py` | already-homed |
| `reference_no_tool_attribution_trailers.md` | reference | `CLAUDE.md` § Authorship + `tests/test_no_tool_attribution_3005.py` | already-homed |
| `reference_node_check_lazy_parse.md` | reference | `docs/SITE_UPLEVEL_PLAYBOOK.md` § verification checklist (`scripts/import_site_js_graph.mjs`) | already-homed |
| `reference_og_card_fonts_tofu.md` | reference | `docs/SITE_UPLEVEL_PLAYBOOK.md` § gotchas (verify generated PNGs) | homed-here |
| `reference_orphan_gate_inline_writer_literal.md` | reference | `docs/TESTING.md` § traps (the orphan-partition gate resolves writers by AST; no `-x`) + `tests/test_site_partition_orphans.py` | homed-here |
| `reference_package_import_breaks_sys_modules_stubs.md` | reference | `docs/DECISIONS.md` ADR-146 + `tests/bundle_stubs.py`; pointer added in `docs/TESTING.md` § traps | already-homed |
| `reference_partition_scoped_sweep_rots_when_partition_gains_classes.md` | reference | `docs/PHASE_TAXONOMY.md` lesson 15 (scope a repair by classification, never by container) | homed-here |
| `reference_platform_facts_maintained_literal.md` | reference | `docs/CONVENTIONS.md` § facts that drift + `deploy/sync_doc_metadata.py` | already-homed |
| `reference_platform_logger_capture_and_dark_module_loggers.md` | reference | `docs/MONITORING.md` § structured logging | homed-here |
| `reference_pr_checks_lack_mypy_gate.md` | reference | fixed 2026-08-09 — the PR lane runs the mypy + size gates; `docs/CONVENTIONS.md` §4a0 | superseded |
| `reference_premerge_registration_moves_the_census.md` | reference | `docs/CONVENTIONS.md` §4a1 | already-homed |
| `reference_prereg_dry_run_review.md` | reference | `docs/RUNBOOK.md` § Restart Pipeline (the attended dry-run-review posture) + `docs/OPERATING_DISCIPLINE.md` §4.5 | already-homed |
| `reference_prompt_structural_guarantees.md` | reference | `docs/DECISIONS.md` ADR-104 (grounded-generation gate) + `lambdas/ai/behavior_logs.py` | already-homed |
| `reference_prose_about_a_closing_keyword_is_one.md` | reference | `scripts/closure_contract.py` (`CLOSING_REF_RE` + the finding-code guard — GitHub ignores code spans and so must the parser) | already-homed |
| `reference_push_ci_silent_death.md` | reference | `docs/CONVENTIONS.md` §4d.1/4d.3 | already-homed |
| `reference_pytest_pipe_exit_code.md` | reference | `docs/OPERATING_DISCIPLINE.md` §3.4 | already-homed |
| `reference_qa_smoke_alarm_window_load_bearing.md` | reference | `docs/MONITORING.md` § active alarms (`qa-smoke-failures`) | homed-here |
| `reference_r8st6_iam_review_gate.md` | reference | `docs/CONVENTIONS.md` §4d.2 | already-homed |
| `reference_rate_limit_must_charge_the_fanout.md` | reference | `docs/CONVENTIONS.md` §7 (charge the fan-out, not the request) | homed-here |
| `reference_read_for_a_later_adr_amendment.md` | reference | `docs/OPERATING_DISCIPLINE.md` §4.1 | already-homed |
| `reference_read_the_deploy_critical_lane_by_name.md` | reference | `docs/CONVENTIONS.md` §4a + `.claude/skills/land/SKILL.md` §1 | already-homed |
| `reference_rebase_continue_phantom_wedge.md` | reference | `docs/CONVENTIONS.md` §4d.3 | already-homed |
| `reference_rebase_merge_queue_discipline.md` | reference | `deploy/merge_train.sh` + `.claude/skills/reconcile-branch/SKILL.md` | already-homed |
| `reference_reconcile_bot_handles_main_literals.md` | reference | `docs/CONVENTIONS.md` §4c | already-homed |
| `reference_reconcile_job_cannot_derive_census.md` | reference | `scripts/skill_lint.py` header + `.claude/skills/prove-it/SKILL.md` § dark: a missing dependency | already-homed |
| `reference_reexport_is_not_a_patch_point.md` | reference | `docs/TESTING.md` § traps (the old module is a re-export, not a patch point) | homed-here |
| `reference_regen_invoke_email_lambda_trap.md` | reference | `docs/RUNBOOK.md` § never a bare sync invoke (`dry_run`, async invoke); the no-gate half is superseded — the sender honours `dry_run` since #2111 | already-homed |
| `reference_reject_a_gated_run_pinned_to_a_stale_sha.md` | reference | `docs/OPERATING_DISCIPLINE.md` §5.3–5.5 + `.claude/skills/land/SKILL.md` §3 | already-homed |
| `reference_removing_a_confound_reveals_the_second_defect.md` | reference | `docs/OPERATING_DISCIPLINE.md` §2.12 | already-homed |
| `reference_reordering_sync_steps_changes_what_each_step_owns.md` | reference | `docs/CONVENTIONS.md` §7 (reordering a sync changes ownership — assert include sets disjoint); INCIDENT_LOG 2026-08-31 P1 | homed-here |
| `reference_repo_claude_md_outranks_the_runtime_instruction.md` | reference | `CLAUDE.md` Authorship section (the attribution-trailer ban OVERRIDES the harness instruction, which arrives fresh every session) | already-homed |
| `reference_rerun_reuses_the_original_merge_commit.md` | reference | `docs/CONVENTIONS.md` §6 CI-recovery table (rerun reuses the stale merge ref — update-branch, never rerun --failed) | already-homed |
| `reference_reset_pipeline_exits_0_over_ci_doc_gates.md` | reference | `CLAUDE.md` (Experiment Restart Pipeline) + the #3477 acceptance — the rule is "a green restart_pipeline.py is not a finished reset; run CI's twelve doc gates before pushing" | already-homed |
| `reference_reset_pipeline_owned_manifest_clobber.md` | reference | — narrative: a dated 2026-07-18 drill finding; the maintained procedure is RUNBOOK § Restart Pipeline | narrative |
| `reference_rollback_partial_fires_mixed_fleet.md` | reference | `docs/CONVENTIONS.md` §4d (`deploy_all=true` recovery) + `docs/RUNBOOK.md` § Rolling Back | already-homed |
| `reference_ruff_full_dir_set.md` | reference | `CLAUDE.md` (format gate paragraph) + `docs/CONVENTIONS.md` §4 | already-homed |
| `reference_s3_first_config_invalidates_local_measurement.md` | reference | `.claude/skills/prove-it/SKILL.md` Q4 (does the after actually contain the change?) + `scripts/coach_chat_sim.py` (`--local-specs`) | homed-here |
| `reference_saturated_alarm_hides_its_own_findings.md` | reference | `docs/CONVENTIONS.md` §9 (fired-and-cleared flap detector, #2912) + `docs/MONITORING.md` | already-homed |
| `reference_scratchpad_is_shared_across_concurrent_agents.md` | reference | `docs/OPERATING_DISCIPLINE.md` §3.1 + `.claude/agents/worktree-implementer.md` 0 | already-homed |
| `reference_security_docs_never_via_hand_twin.md` | reference | `docs/INCIDENT_LOG.md` 2026-08-30 row; structural home lands with #3336 (script applies `infra/iam/*.json` verbatim) | homed-here |
| `reference_shallow_clone_git_gates.md` | reference | `scripts/check_doc_index.py` header (shallow-clone caveat) | already-homed |
| `reference_shared_scratchpad_clobbers_pr_bodies.md` | reference | `docs/OPERATING_DISCIPLINE.md` §3.1 + `.claude/agents/worktree-implementer.md` 0 | already-homed |
| `reference_ship_the_mechanism_print_the_residual.md` | reference | `docs/OPERATING_DISCIPLINE.md` §2.10 | already-homed |
| `reference_single_file_deploy_strips_siblings.md` | reference | `CLAUDE.md` (Site API: full-tree bundle, never single-file) + `.claude/skills/deploy/SKILL.md` | already-homed |
| `reference_site_api_layer_manual_attach.md` | reference | `.claude/skills/deploy/SKILL.md` (site-api special case) + `docs/ARCHITECTURE.md` | already-homed |
| `reference_site_deploy_superseded_skip.md` | reference | `tests/test_site_deploy_supersede_guard.py` + `.github/workflows/site-deploy.yml` | already-homed |
| `reference_site_js_test_and_build_pairs.md` | reference | `docs/SITE_UPLEVEL_PLAYBOOK.md` § JS unit-test harness | already-homed |
| `reference_site_rollback_rerun_full_not_failed.md` | reference | `docs/CONVENTIONS.md` §4b (rerun the FULL workflow after an auto-rollback) | homed-here |
| `reference_site_smoke_transient_timeout_rollback.md` | reference | resolved by #1911 — `deploy/smoke_test_site.sh` header (exit 28 is named, never bare) | superseded |
| `reference_small_gap_reset_false_positive.md` | reference | `docs/RUNBOOK.md` § Restart Pipeline (two reset reflexes: the semantic gate is authoritative) | homed-here |
| `reference_smoke_invalidation_race.md` | reference | `deploy/smoke_test_site.sh` header + `deploy/README.md` (`deploy_convergence.py`, #2978) | already-homed |
| `reference_stack_census_prs_on_a_nonstrict_ruleset.md` | reference | `docs/CONVENTIONS.md` §7 (stack census-bumping PRs; re-rebase after each squash) | homed-here |
| `reference_stale_behind_a_fresh_timestamp.md` | reference | `docs/OPERATING_DISCIPLINE.md` §4.2 (run the generator's own `--check`) | already-homed |
| `reference_stale_data_row_reverts_code_deploy.md` | reference | `docs/CONVENTIONS.md` §8b (#2051 in the class ledger) + `docs/INCIDENT_LOG.md` 2026-08-04 | already-homed |
| `reference_strptime_is_the_inverse_of_a_clock.md` | reference | `docs/CONVENTIONS.md` §7 (DATE# keys name a Pacific day; strptime is invisible to the clock matchers) | homed-here |
| `reference_structural_set_is_not_a_ci_proxy.md` | reference | `docs/CONVENTIONS.md` §4a1 | already-homed |
| `reference_suppressor_rules_must_be_structural.md` | reference | `.claude/skills/incident/SKILL.md` (structural, or it will fail too) + `deploy/wait_pr_green.sh` | already-homed |
| `reference_svg_text_outline_and_theme_bake.md` | reference | `scripts/build_brand_assets.py` header | already-homed |
| `reference_svg_type_floor_truth.md` | reference | `docs/SITE_UPLEVEL_PLAYBOOK.md` § hard-won gotchas (the fs-ok floor sanction) + `scripts/check_css_tokens.py` | homed-here |
| `reference_swallowed_push_no_runs_at_all.md` | reference | `.claude/skills/land/SKILL.md` §2 + `docs/CONVENTIONS.md` §9 (`head_coverage`) | already-homed |
| `reference_task_notification_exit_codes_lie.md` | reference | `docs/OPERATING_DISCIPLINE.md` §3.6 | already-homed |
| `reference_test_importing_aws_cdk_reds_ci.md` | reference | `docs/CONVENTIONS.md` §4a1 table + `CLAUDE.md` (CDK facts by AST) | already-homed |
| `reference_test_layer_dep_import_collection_red.md` | reference | `docs/CONVENTIONS.md` §1 (the layer is retired) + `tests/conftest.py` | already-homed |
| `reference_the_acceptance_box_can_be_vacuous_on_its_own_incident.md` | reference | `scripts/check_merge_commit_closures.py` (`declared_set_for_pr` docstring — the literal box returns {} on PR #3862; run a new gate against its founding incident first) | homed-here |
| `reference_the_rubric_can_be_the_finding_generator.md` | reference | `docs/OPERATING_DISCIPLINE.md` §1.6 | already-homed |
| `reference_the_squash_message_is_a_fourth_text.md` | reference | `scripts/check_merge_commit_closures.py` + `scripts/hooks/guard_bash.py` (check 4 — a message supplied at merge time is validated by nothing) | homed-here |
| `reference_time_dependent_gate_outside_its_window.md` | reference | `.claude/skills/prove-it/SKILL.md` § dark: a window it never runs in; the fixture half in `docs/TESTING.md` § traps | homed-here |
| `reference_token_overlap_misses_structural_cloning.md` | reference | — narrative: a one-off measurement about a similarity metric | narrative |
| `reference_two_module_size_guards.md` | reference | `tests/conftest.py` (`_PREMERGE_EXTRA_FILES`: both size gates) + `docs/ENGINEERING_STANDARDS.md` | already-homed |
| `reference_verify_bundle_boot_is_the_real_gate.md` | reference | `.claude/skills/deploy/SKILL.md` (verify it BOOTS) + `docs/DECISIONS.md` ADR-146 | already-homed |
| `reference_volatile_timestamp_in_asserted_blob.md` | reference | `docs/TESTING.md` § traps (a substring asserted absent from `json.dumps`) | homed-here |
| `reference_withings_transient_refresh.md` | reference | `docs/REMEDIATION_TAXONOMY.md` + `deploy/archive/onetime/MANIFEST.md` | already-homed |
| `reference_workflow_step_deps_and_first_apply.md` | reference | `.claude/skills/prove-it/SKILL.md` § dark: a missing dependency; the first-apply half in `docs/OPERATING_DISCIPLINE.md` §5.8 | already-homed |
| `reference_worktree_agent_path_reuse.md` | reference | `.claude/agents/worktree-implementer.md` 0b + `scripts/lane_worktree.py` | already-homed |
| `reference_worktree_case_insensitive_pollution.md` | reference | `docs/CONVENTIONS.md` §7 | already-homed |
| `reference_zero_checks_means_conflict_first.md` | reference | `.claude/skills/land/SKILL.md` §2 (check `mergeable` BEFORE the swallow ladder — a CONFLICTING PR mints no checks) | already-homed |
| `security_r22_mcp_token_exposure.md` | security | — off-repo by design: security-incident detail stays out of the public repo (`docs/CONTINUITY.md` §4); the fixes are recorded on #779/#780/#893 and in `docs/DECISIONS.md` | off-repo |

## Program and session records — `project_*`

A `project_*` file is a body of work's narrative (what shipped, what is pending, the night's
forks). Its repo equivalent is the session handover, archived on the `session-archive`
branch (`docs/CONTINUITY.md` §1). The rows below name a home only where the file also
carries an operating rule.

| memory file | type | home | status |
|---|---|---|---|
| `project_adr046_generated_prefix.md` | project | `CLAUDE.md` (S3 prefix separation) + `docs/DECISIONS.md` ADR-046 | already-homed |
| `project_agrade_d2_drain_2026_08_24.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_agrade_program_2026_08_23.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_alarm_board_2026_08_15.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_arch781_layer_retirement.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_backlog_blitz_2026_07_12.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_backlog_drain_2026_08_19.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_backlog_paydown_2026_07_08.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_backlog_pm_2026_07_27.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_backlog_sweep_2026_07_11b.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_bodyscan2_wave_2026_08_16.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_bug_bash_2026_07_06.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_bug_bash_2026_08_14.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_bugbash_queue_2026_08_14.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_build_fingerprint.md` | project | `docs/CONVENTIONS.md` § facts that drift (live site build: `/version.json`) | already-homed |
| `project_cc_series.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_character_math_v2.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_character_sheet_2026_07.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_charter_paydown_cycle14_2026_08_17.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_chat_journey_2026_07_18.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_cloudfront_invalidation_path.md` | project | `docs/SITE_UPLEVEL_PLAYBOOK.md` § gotchas (invalidate the VIEWER path) + `docs/RUNBOOK.md` § never a bare sync invoke | already-homed |
| `project_coach_feedback_loops_2026_07_22.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_coach_opinion_engine.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_coach_portraits_program.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_coach_sim_harness_2026_08_10.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_coaching_brilliance_2026_08_10.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_coaching_redesign.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_coaching_team_v2_2026_08_10.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_coherence_program.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_complexity_paydown_2026_07_08.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_conformance_guard_2026_08_17.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_craft_review_2026_07_21.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_cycle5_reset_2026_07_10.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_cycle6_reset_2026_07_13.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_data_source_health_review.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_decision_sprint_2026_07_09.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_deep_context_2026_07_19.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_deploy_plane_cluster_2026_08_20.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_deploy_plane_unblock_2026_08_22.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_deploy_unblock_2026_08_18.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_design_pipeline_2026_07_18.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_doc_drift_guardrails_2026_07_13.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_elite_review_2026_08_16.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_elite_uplevel_2026_07.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_epic_1890_live_honesty.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_epic_closeout_2026_07_12.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_epic_tails_drain_2026_08_21.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_fable_graded_the_week_2026_08_16.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_fable_later_paydown.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_fable_next_batch.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_fable_paydown2_2026_07_11.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_fable_r21_batch.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_fable_triage_2026_08_20.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_fable_week_lane_a_2026_08_22.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_fable_week_session2_2026_08_23.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_financial_diligence_2026_08_31.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_frontier_review_2026_07_18.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_fullreview_panel.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_gate_audit_2026_08_13.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_gate_owner_unblock_2026_08_02.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_gates_paid_for_themselves_2026_08_09.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_genesis_night_close_2026_07_12.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_golden_brief_eval_742.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_green_main_prereg_repo_private_2026_07_13.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_home_overflow_followup.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_honesty_pair_adr104.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_instagram_story_posts_2026_09_27.md` | project | — narrative: a content program record | narrative |
| `project_instruments_were_the_defect_2026_08_15.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_intelligence_roadmap_2026_07.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_launch_dates.md` | project | `CLAUDE.md` (EXPERIMENT_START_DATE is the anchor) + `lambdas/common/constants.py` | already-homed |
| `project_machinery_first_2026_08_22.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_max_opus_paydown_2026_08_22.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_mobile_pwa.md` | project | — narrative: a product decision recorded in DESIGN_SYSTEM_V5's responsive rules; no operating rule | narrative |
| `project_mobile_uplevel_2026_07.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_monday_reset.md` | project | `docs/RUNBOOK.md` § Restart Pipeline + `docs/PHASE_TAXONOMY.md` | already-homed |
| `project_next_paydown_2026_07_08.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_nonfable_drain_2026_08_11.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_nutrition_24h_lag.md` | project | `.claude/skills/qa/SKILL.md` (nutrition ~24h-lag semantics) | already-homed |
| `project_nutrition_privacy_flags.md` | project | `docs/DATA_GOVERNANCE.md` | already-homed |
| `project_observability_slice_2026_08_18.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_opus_batch_2026_07_05.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_opus_batch_2026_07_06.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_overnight_burn_2026_08_09.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_overnight_honesty_arc_2026_08_16.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_p1_rate_limit_identity_2026_08_21.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_panel_reset_selection.md` | project | — narrative: one panel-selection detail; the reset procedure is RUNBOOK § Restart Pipeline | narrative |
| `project_panelcast_quality_bar.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_paydown_2026_07_07.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_personal_baselines_layer_outage.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_phase_taxonomy.md` | project | `docs/PHASE_TAXONOMY.md` | already-homed |
| `project_phenoage_privacy.md` | project | `docs/DATA_GOVERNANCE.md` (chronological age is never published) | already-homed |
| `project_plan_then_execute_2026_08_22.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_platform_audit_2026.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_podcasts_google_tts.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_pr_render_gate_408.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_pre13_deferred.md` | project | `CLAUDE.md` § Privacy (per-variant publication = PRE-13, deferred) | already-homed |
| `project_presence_quiet_stretch.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_privacy_guard_sweep_2026_08_08.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_qa_strategy_2026_07_18.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_queue_paydown_2026_08_10.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_r21_batch1_2_2026_07_06.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_r21_prediction_integrity.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_r22_build_paydown_2026_07_06.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_r22_consultancy_review.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_reader_engagement_loop.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_reading_mind_pillar.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_reconcile_and_branches_2026_07_05.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_repo_privacy_remediation.md` | project | — off-repo by design: the remediation plan is kept outside the repo | off-repo |
| `project_repo_visibility.md` | project | stale — the repo has been PUBLIC since 2026-07-20; `.claude/agents/issue-filer.md` states it | superseded |
| `project_reset_purges_site_config.md` | project | `docs/CONVENTIONS.md` §7 (three prefixes; `config/` ↔ `site/config/` parity) | already-homed |
| `project_review_backlog_program.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_review_remediation_2026_07_12.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_sdlc_review_2026_07_18.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_september_base_2026_08_18.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_serial_and_self_sustaining.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_session_a_2026_08_25.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_session_ax_2026_09_27.md` | project | — narrative: a session record | narrative |
| `project_session_ay_2026_09_28.md` | project | — narrative: a session record | narrative |
| `project_session_az_2026_09_29.md` | project | — narrative: a session record | narrative |
| `project_session_ba_2026_09_29.md` | project | — narrative: a session record | narrative |
| `project_session_bb_2026_09_30.md` | project | — narrative: a session record | narrative |
| `project_session_b_2026_08_25.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_session_c_2026_08_26.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_session_d_2026_08_26.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_session_e_2026_08_27.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_session_f_2026_08_27.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_session_g_2026_08_27.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_session_o_launch_2026_08_31.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_session_p_2026_09_01.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_session_q_2026_09_01.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_session_r_2026_09_01.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_session_s_2026_09_02.md` | project | session narrative — the durable rule went to its own reference file, the rest is handover-class history | narrative |
| `project_session_t_2026_09_02.md` | project | session narrative — durable rules went to the lease/swallow/gh-race reference files, the rest is handover-class history | narrative |
| `project_session_u_2026_09_03.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_shipped_archive.md` | project | index annex of MEMORY.md (terminal entries) | index |
| `project_silent_failure_drain_2026_08_15.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_social_membrane_2026_07_21.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_sonnet_batch_session17.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_sonnet_burndown_2026_09_28.md` | project | — narrative: a session record | narrative |
| `project_stolen_laptop_resilience_2026_07_11.md` | project | `docs/DISASTER_RECOVERY.md` + `docs/NEW_MACHINE_BOOTSTRAP.md` | already-homed |
| `project_story_desk_2026_10_01.md` | project | — narrative: the editorial session's Story Desk state (epic #4531 owns the work) | narrative |
| `project_sweep_2026_07_11.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_system_model_2026_08_17.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_telegram_coach_chat_2026_08_09.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_throughput_session_2026_08_08.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_traffic_digest_measurement.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_training_truth_412.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_truth_audit.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_unblock_six_2026_07_10.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_uplevel_driver_and_board.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_uplevel_roadmap_2026_07.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_v5_coherence_redesign.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_visual_identity_system.md` | project | `docs/DESIGN_SYSTEM_V5.md` (never reintroduce emoji; reach for the shared modules) | already-homed |
| `project_visual_uplevel_2026_07.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_vlog_studio_2026_07_26.md` | project | — off-repo: the studio lives outside the repo | off-repo |
| `project_voice_studio_2026_07_19.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_whoop_reauth.md` | project | `docs/RUNBOOK.md` § Common Issues (`ingest-auth-unhealthy-24h`, the auth breaker) + `docs/ACCOUNTS.md` | already-homed |
| `project_wiki_program_2026_07_10.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_wrong_day_and_wrong_gauge_2026_08_18.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `reference_gh_hosts_yml_write_race.md` | reference | laptop-local gh credential state — no repo file can hold the recovery (only the owner's `gh auth login`); the concurrency-hygiene half (fewer parallel gh pollers) is session discipline, not code | narrative |

## Out of scope

| memory file | type | home | status |
|---|---|---|---|
| `INDEX_review_discipline.md` | index | — the memory index itself | index |
| `project_session_v_2026_09_05.md` | project | — narrative: a session record (the `/review full` baseline + the forensic RCA), not a rule | narrative |
| `project_session_w_2026_09_06.md` | project | — narrative: a session record (the gate-census chain, cycle-17 Day 1), not a rule | narrative |
| `project_session_y_2026_09_08.md` | project | — narrative: a session record (unblock the site, build `/method/state/`, then the stabilise pass that found main red and two stranded leases), not a rule; its extracted rule is the `reference_isbad_is_a_scalar_detector` row below | narrative |
| `reference_isbad_is_a_scalar_detector.md` | reference | `site/assets/js/evidence_shared.js` (the `isBad` definition itself) + `tests/test_platform_state_3691.py` (the page-vs-artifact contract that catches a renderer showing nothing) | already-homed |
| `project_session_x_2026_09_07.md` | project | — narrative: a session record (the fixture privacy leak + the owner's ingestion audit), not a rule; its three extracted rules are the reference rows below | narrative |
| `reference_a_repo_side_fix_to_an_s3_read_config.md` | reference | `docs/CONVENTIONS.md` §7 (a config the runtime reads from S3 is not fixed by editing the repo copy — check `build_bundle.bundled_extra_paths()`, read the live object, and prefer deleting the second copy to synchronising it) | homed-here |
| `reference_attest_never_backfill.md` | reference | `lambdas/training/attested_training.py` module docstring (missing history gets a declared, labelled attestation layer that never merges into a measured field — never synthetic rows written into `SOURCE#hevy`/`SOURCE#strava`, which are indistinguishable from measured ones and sit under delete-protected `raw/*`) | homed-here |
| `reference_a_band_is_not_a_contiguous_window.md` | reference | `lambdas/compute/episode_detect_lambda.py` (`build_reference` + `weekly_covariates` — bucket a re-entrant series by its in-band DAY SET, never `min..max`; `n_eff` per contiguous visit, then summed) | homed-here |
| `reference_one_cause_two_red_workflows.md` | reference | `docs/CONVENTIONS.md` §7 (a red `lint` SKIPS CI/CD's `test`/`Plan`/`Deploy` — a skipped test job is not a passing one; two workflows red together usually share one cause; read the boot brief's main line at session START) | homed-here |
| `reference_a_byte_diff_is_not_a_visible_change.md` | reference | `tests/test_recap_coach_line_3749.py` (`test_every_layout_DRAWS_the_line_on_a_real_day`) — counts LIT PIXELS against a dense fixture built from a real logged day, parametrised over all four layouts; reverting the placement reds exactly `dense-session`. The byte-equality assertion is kept, deliberately, for the ABSENCE case only | homed-here |
| `reference_all_settled_over_an_incomplete_check_set.md` | reference | `deploy/wait_pr_green.sh` — the only sanctioned waiter (#3103); it derives the expected check set from the PR's changed paths and asserts each BY NAME, treating both 'no checks reported' and an absent expected check as failures rather than silent passes | homed-here |
| `reference_a_well_formed_citation_is_not_a_true_one.md` | reference | `scripts/check_alarm_citations.py` (#2996 closed-issue leg + #3501 contradicted-cause leg) — and #3793's acceptance carries the open question this exposed: whether #3501 can compare a citation's named cause against the run's ACTUAL failing check | homed-here |
| `reference_a_generated_artifact_with_a_committed_twin.md` | reference | `lambdas/training/hevy_template_index.py` — the producer's own module docstring names the key, the provenance fields (`_built_at`/`_sha256`) and the shrink guard, and its `INDEX_KEY` is the single literal both writer and reader derive from. The SET-level rule (classify every `config/*.json` generated-vs-hand-owned; no stale committed twin for a generated one) is filed as #3785 and has no home until it lands | homed-here |
| `reference_the_doc_literal_merge_treadmill.md` | reference | `deploy/merge_train.sh` (#3104) — the batch path itself is the rule's home; `--dry-run` is a complete rehearsal that stops before every mutation and names each PR's disposition | homed-here |
| `project_session_ae_2026_09_14.md` | project | n/a — session narrative, not a rule | narrative |
| `project_session_af_2026_09_15.md` | project | n/a — session narrative, not a rule | narrative |
| `reference_one_datapoint_three_consumers.md` | reference | `lambdas/operational/canary_lanes.py` — the lane registry's header states the failure-mode split and why `AccessDeniedException` is deliberately absent from `TRANSIENT_FAILURE_CODES`; the property is mutation-proved in `tests/test_canary_transient_lane_3830.py` (four directions, including the hole control) | homed-here |
| `reference_a_ceiling_sized_while_the_feature_was_dark.md` | reference | n/a YET — its home is the `coach-ensemble-digest` timeout comment in the compute stack plus its assertions, both of which live on PR #3834 and are NOT on main: that PR is complete and blocked on a swallowed push (zero workflow runs minted on two consecutive shas). Citing a home the repo does not yet contain would be the false claim this ledger exists to refuse. Re-home this row to `homed-here` in the same commit that lands #3834 (2026-09-16) | off-repo |
| `reference_the_first_denial_masks_the_second.md` | reference | `infra/iam/README.md` — the `KMSDecryptViaDynamoDB` entry in the Kept table states the layered-denial reason, the `kms:ViaService` scoping, and why it is a separate statement from the plain-`DescribeKey` Sid; the grant itself is pinned in `tests/test_sync_site_generator_steps_3681.py` (mutation-proved in both directions) | homed-here |
| `reference_a_success_line_is_not_a_stored_row.md` | reference | n/a — the rule (a success line must sit after the write, or carry the write's outcome) is the acceptance criteria of open issue #3829 and has no repo home until that lands | off-repo |
| `reference_a_private_artifact_under_a_public_prefix.md` | reference | `tests/test_public_write_prefix_registry_3741.py` (every `needs_s3_write`/`extra_s3_write` grant under an anonymously-readable prefix in `deploy/bucket_policy.json` must be declared intentional) + `tests/test_recap_card_private_3741.py` (the card's own prefix, with a must-fail control) | homed-here |
| `project_session_ad_2026_09_14.md` | project | — off-repo: a session narrative (what shipped, what broke, what was proved live); its one durable rule is homed in the reference row above | narrative |
| `reference_a_piped_exit_code_is_not_a_test_result.md` | reference | `docs/CONVENTIONS.md` §7 (`pytest --timeout` is not installed here — the flag errors and a piped shell still reports exit 0; read the `N passed` summary line, never the exit code) | homed-here |
| `reference_a_strict_schema_can_be_too_big_for_bedrock.md` | reference | `lambdas/ai/structured_json.py` (`grammar_rejected` documents the refusal shape — 'compiled grammar is too large', no `output_config` in the message — and `schema_findings` is the code-side shape check a schema-less reply still owes; the gap in `_schema_rejected` is tracked on #4276) | homed-here |
| `feedback_pacific_time_in_messages.md` | feedback | — off-repo: an audience convention for prose addressed to the owner, not a code or CI rule; the repo's own timestamps stay UTC by design | narrative |
| `feedback_reader_credibility_first.md` | feedback | — off-repo: a backlog PRIORITISATION ruling by the owner; ADR-099 owns the filing contract, but the ordering across its ranked output is the owner's call and belongs with him, not in a gate | narrative |
| `reference_a_writer_that_ignores_the_wipe_tombstone.md` | reference | `docs/PHASE_TAXONOMY.md` (ADR-077 has a reader half and needed a writer half — an archived row is `status: draft` plus a tombstone, and every WRITER must check the tombstone, not just readers) | already-homed |
| `reference_frozen_prereg_is_stamped_fix_the_test.md` | reference | `docs/CONVENTIONS.md` §7 (a SEALED pre-registration is never edited to make a test pass — the test is what is wrong; supersede by annotation) | already-homed |
| `reference_session_limit_window_and_workflow_resume.md` | reference | — narrative: a dated observation about model usage windows and workflow resume behaviour, not a repo rule | narrative |
| `reference_a_behavioral_threshold_cannot_see_a_same_day_miss.md` | reference | `lambdas/ingestion/source_registry.py` (the `behavioral` + `stale_hours` facets and their comments state why a behavioural source is lenient) and `cdk/stacks/ingestion_stack.py` §HevyBackfill (the #3720 comment states why the polling window is 24h and why moving the boundary only relocates the bug) | homed-here |
| `reference_a_page_of_logs_is_not_the_latest.md` | reference | `scripts/check_alarm_citations.py` (`fetch_qa_smoke_causes`'s #3729 comment states that filter_log_events pages by stream, that the read must follow nextToken, and that ordering is the caller's guarantee) | homed-here |
| `reference_a_pct_suffix_is_not_one_semantic.md` | reference | `tests/accuracy_audit.py` (the `_SIGNED_PCT_FIELDS` / `_ACHIEVEMENT_PCT_FIELDS` comment block states the three percent domains and why the achievement class is bounded rather than exempt) | homed-here |
| `project_session_z_2026_09_08.md` | project | — narrative: a session record, not a repo rule | narrative |
| `reference_a_sweep_that_restores_a_directory.md` | reference | `docs/CONVENTIONS.md` §7 (a verification sweep that ends in `git checkout -- <dir>` restores the WHOLE directory to HEAD, including your own uncommitted edits — commit before sweeping, or scope the restore to the paths the loop writes) | homed-here |
| `reference_a_ttl_zero_cache_policy_cannot_carry_a_key_entry.md` | reference | `tests/test_cloudfront_viewer_address_policies_1221.py` (`test_a_cache_policy_with_a_key_entry_has_caching_nominally_enabled` — every CachePolicy in `cdk/stacks/web_cloudfront_policies.py`: a key entry needs `max_ttl >= 1`, a `max_ttl 0` needs an empty key; the CloudFront constraint #3760's first Web deploy found by rolling back) | homed-here |
| `reference_the_census_enumerates_tracked_files.md` | reference | `tests/test_gate_census_lane_3000.py` (the `BASELINE_TOTAL_GATES` note records that gate_census enumerates through git's tracked-file listing, so an untracked new test file is invisible and the census must be measured after the tree is complete AND committed) and `tests/test_gate_census_2578.py` (the same reason at the proven-verdict ceiling) | homed-here |
| `reference_a_registry_shaped_name_in_a_test_mints_phantom_gates.md` | reference | `scripts/gate_census_enforcement.py` (the comment above `NOT_APPLICABLE_REASONS` already states that a registry-shaped name is expanded entry-by-entry into phantom gates and that the name deliberately matches none of `_REGISTRY_NAME`'s patterns) | already-homed |
| `reference_a_lease_steward_that_pauses_is_not_a_steward.md` | reference | `docs/INCIDENT_LOG.md` (the 2026-09-18 P3 row carries the 12.5h stranded-lease mechanism, the three-clause rule and the evicted-tip recovery) | homed-here |
| `project_session_aj_2026_09_18.md` | project | session narrative — the durable rules it points at are homed in their own rows above | narrative |
| `project_session_ab_2026_09_13.md` | project | — narrative: a session record (landing Session Z's held campaign and finding it inert), not a repo rule; its extracted rules are the two reference rows above and in [[reference_conflicting_pr_mints_no_checks]] | narrative |
| `project_session_ac_2026_09_13.md` | project | — narrative: a session record (the owner's week-one feature review — three epics filed, then the training-tools investigation), not a repo rule; its extracted rules are the two reference rows above | narrative |
| `MEMORY.md` | index | — the memory index itself | index |
| `user_who_is_matthew.md` | user | — out of scope: who the owner is stays in memory | user |
| `project_session_al_2026_09_19.md` | project | session record — the Fable drain's numbers, the merge posture's two reds, the audit's 194 → 35 split; the RULES it produced are homed in their own reference rows | narrative |
| `reference_a_pr_green_is_not_a_main_green_when_a_gate_keys_on_the_ci_event.md` | reference | `tests/test_doc_drift_date_stamp_2649.py` (`_gate_env()` builds the gate subprocess's env explicitly — `GITHUB_REF` removed, `GITHUB_EVENT_NAME` pinned — and one test asserts the push-to-main branch on purpose) | already-homed |
| `reference_a_visual_gate_failure_silently_reverts_every_site_deploy.md` | reference | incident narrative (09-16 → 09-19: three days of site merges published then auto-rolled-back by the #3652 scope check working as designed); the rule — read the LAST site-deploy's conclusion before merging `site/**` — is a driver reflex the `/land` skill's verify step already states, so this file keeps only the measurement | narrative |
| `reference_agent_commit_reverts_platform_counts_even_when_the_branch_owns_it.md` | reference | `deploy/agent_commit.sh` (the restore block's own comment: platform_counts.py is refused outright and diffed against the merge-base — the sync output is committed with a plain `git commit`, hook intact) | already-homed |
| `reference_an_md5_on_the_source_is_not_proof_the_mutation_ran.md` | reference | `scripts/gate_census_mutations.py` (module docstring: CPython validates a cached `.pyc` on mtime+size, so a byte-length-preserving edit runs the ORIGINAL module — purge `__pycache__` and run `-B` before reading a verdict) | already-homed |
| `reference_the_closure_sweep_reads_your_own_verdict_prose.md` | reference | `scripts/closure_contract.py` (`unhomed_residuals` / `RESIDUAL_CUE_RE`: a residual is named lexically and disposed structurally — `#N` or `not-work —` on the same block; the docstring says why a closing comment about another issue's lifecycle trips it) | already-homed |
| `reference_the_tip_does_not_carry_a_superset_of_its_ancestors_deploys.md` | reference | incident narrative (AK's five rejection comments written on a false premise); the rule — CI's Plan diffs `${GITHUB_SHA}~1 HEAD`, so a docs-only tip skips Deploy and an ancestor's fix ships from nobody; verify by shipped content — is stated in `docs/CONVENTIONS.md` §4d and the `/land` skill, so this file keeps the measurement | narrative |
| `feedback_read_the_clock_not_the_last_log_line.md` | feedback | `.claude/skills/wrap/SKILL.md` (the `date -u` heartbeat reflex; owner 2026-09-07) | already-homed |
| `project_session_an_2026_09_20.md` | project | — narrative: Session AN's record (the overnight drain, the split fleet) | narrative |
| `project_session_ao_2026_09_20.md` | project | — narrative: Session AO's record (the red-teamed plan, the treadmill fix, the trailer that reached main) | narrative |
| `project_session_ap_2026_09_21.md` | project | — narrative: Session AP's record (the ceiling, the migrate bug, the 9-hour stall) | narrative |
| `project_session_aq_2026_09_21.md` | project | — narrative: Session AQ's record (the flip that waited on a ruling, three lanes landed, the prompt that still stalls deploys) | narrative |
| `project_sessions_am_an_2026_09_19.md` | project | — narrative: Sessions AM+AN's posting-pack record | narrative |
| `reference_a_blanket_lease_reject_catches_another_lanes_deploy.md` | reference | `docs/CONVENTIONS.md` §4d (leases are actioned BY NAME, never `--status waiting` wholesale) | already-homed |
| `reference_a_cdk_deploy_re_bundles_its_stacks_from_the_checkout_tip.md` | reference | — narrative: the split-fleet read (build_info per function) is a handover duty stated in every deploy checkpoint line, not a repo rule yet | narrative |
| `reference_a_colour_can_carry_a_claim.md` | reference | `docs/DESIGN_SYSTEM_V5.md` (the earned-glow rule; a container's ground is result-neutral) | already-homed |
| `reference_a_contact_sheet_review_misses_the_edge.md` | reference | — narrative: one review-method slip on the posting pack; no repo gate encodes it | narrative |
| `reference_a_dry_run_that_only_gates_the_last_step.md` | reference | — narrative: a one-off script defect fixed by #3942; the class has no standing guard | narrative |
| `reference_a_lane_fixes_keyword_closes_the_issue_on_merge.md` | reference | `.claude/agents/worktree-implementer.md` (`Refs` only, never a closing keyword) + `scripts/closure_sweep.py` | already-homed |
| `reference_a_new_config_file_needs_an_ownership_ruling_before_merge.md` | reference | `deploy/config_ownership_audit.py` (the ruling guard)  | already-homed |
| `reference_a_parent_turn_can_stall_while_its_children_finish.md` | reference | — off-repo: the cause was a harness permission prompt on a compound deploy command; the fix is the owner's `permissions.allow` (prefix rules for the three deploy scripts, proposed 2026-09-21 with the diff) plus the session reflex of invoking deploy scripts bare | off-repo |
| `reference_a_squash_merge_carries_every_lane_commit_message.md` | reference | `scripts/install_hooks.sh` (the commit-msg refusal) + `.github/workflows/pr-checks.yml` (the PR-commit scan, #4007) | already-homed |
| `reference_hevy_routine_notes_never_land.md` | reference | — narrative: a vendor GET quirk (the routine note renders in-app, the API omits it); nothing in the repo depends on the GET | narrative |
| `reference_the_cdk_asset_is_the_directory_not_the_zip.md` | reference | `docs/CONVENTIONS.md` §1 (the content-addressed CDK asset sentence, #3988/#3999) | already-homed |
| `reference_the_required_ci_job_runs_at_its_own_wallclock_ceiling.md` | reference | `scripts/check_job_timeout_headroom.py` + `.github/workflows/pr-checks.yml` (the derivation comment on `timeout-minutes`, #4011) | already-homed |
| `INDEX_deployment.md` | index | — the memory index itself (the Deployment section's roll-up annex) | index |
| `project_session_ar_2026_09_23.md` | project | — narrative: a session record | narrative |
| `project_session_as_2026_09_23.md` | project | — narrative: a session record | narrative |
| `project_session_at_2026_09_24.md` | project | — narrative: a session record | narrative |
| `project_session_av_2026_09_26.md` | project | — narrative: a session record | narrative |
| `project_site_worth_opening_2026_09_25.md` | project | `docs/SITE_TRANSFORMATION_V6.md` | already-homed |
| `project_session_au_2026_09_26.md` | project | — narrative: a session record | narrative |
| `reference_a_ten_minute_bash_cap_kills_the_pr_watcher.md` | reference | — off-repo: the 600 s cap is the Claude Code Bash tool's, not this tree's; the reflex (arm the PR watcher as a Monitor) is session tooling | off-repo |
| `reference_auto_mode_escalates_private_s3_config_reads.md` | reference | — off-repo: the cause is the Claude Code permission MODE escalating private S3 reads; the reflex (paste private text into lane briefs) is session practice | off-repo |
| `reference_dispatch_pat_expiry.md` | reference | `docs/RUNBOOK.md` (the PAT rotation section: scopes, the 2027-09-23 expiry, 401 = expired vs 403 = scope, the silent-read recipe — PR #4145) | already-homed |
| `reference_unattended_lambda_invoke_stall.md` | reference | — off-repo: the cause is an unanswered Claude Code permission prompt; the event is the 2026-09-24 row in `docs/INCIDENT_LOG.md` | off-repo |

---

**Verified:** 2026-08-30 (#2848 — snapshot taken from the live memory index by file name only;
every `homed-here` row was written into its cited home in the same PR; every cited path
checked against the tree by `tests/test_operating_knowledge_ledger_2848.py`)
| `feedback_loads_public_ruling_2026_09_26.md` | feedback | — narrative: two owner rulings (E3 loads public, E2 Tier 1) recorded on #4182 and applied in PRs #4318/#4322 | narrative |
| `feedback_session_aw_deploy_grant_2026_09_26.md` | feedback | — narrative: a session-scoped owner deploy grant, not a standing rule | narrative |
| `feedback_spend_the_fable_budget_before_reset_2026_09_26.md` | feedback | — narrative: a one-week budget directive from the owner | narrative |
| `feedback_synthetic_proofs_to_hit_targets.md` | feedback | — narrative: an owner working preference for paydown planning (dated, with its consent limits) | narrative |
| `project_harness_audit_2026_09_26.md` | project | — narrative: a session record | narrative |
| `project_nutrition_special_cards.md` | project | — narrative: a program record | narrative |
| `project_session_aw_2026_09_26.md` | project | — narrative: a session record | narrative |
| `project_session_aw_overnight_plan_2026_09_27.md` | project | — narrative: a session record | narrative |
| `project_session_bc_2026_10_01.md` | project | — narrative: a session record | narrative |
| `project_session_bd_2026_10_02.md` | project | — narrative: a session record | narrative |
| `project_session_be_2026_10_02.md` | project | — narrative: a session record | narrative |
| `project_session_bf_2026_10_03.md` | project | — narrative: a session record | narrative |
| `project_session_bg_2026_10_04.md` | project | — narrative: a session record | narrative |
| `project_session_bh_2026_10_04.md` | project | — narrative: a session record | narrative |
| `reference_a_metric_named_for_a_total_that_reads_one_channel.md` | reference | — narrative: the #4244 finding; the rule now lives in `lambdas/health/nutrient_intake.py`'s header once PR #4333 lands | narrative |
| `reference_a_pair_contract_pins_a_writer_another_lane_retires.md` | reference | — narrative: the 2026-09-27 row in `docs/INCIDENT_LOG.md` carries the event; the merge-order reflex is session practice | narrative |
| `reference_additive_iam_riding_a_config_change_is_owner_required.md` | reference | `docs/CONVENTIONS.md` §4d (the OWNER-REQUIRED strand at the #2834 additive-IAM gate and its recovery) | already-homed |
| `project_session_bi_2026_10_04.md` | project | — narrative: a session record | narrative |
| `reference_habitify_write_api_and_skill.md` | reference | — off-repo: the Habitify write API and its skill live in the owner's user-level Claude skills, not in this tree | off-repo |
| `reference_habit_registry_rename_needs_id_first.md` | reference | — already-homed: the id-over-name rule is `scripts/check_habit_registry_drift.py` (#4644 Q26 in its docstring) and the registry writer is `scripts/apply_habit_core_flags.py`; this file is the ORDER (id + alias, rename, drift check) that an attended rename needs | already-homed |
| `feedback_hevy_single_routine_source_echoes_counted_once.md` | feedback | — already-homed: the counted-once rule is `lambdas/training/workout_identity.py` (#4973, its module docstring) and the Hevy-block-never-added rule is `lambdas/training/zone2_minutes.py`'s header; this file carries the owner's 2026-10-25 ruling that Hevy is the one routine source and names the Session CG stories that wire the resolver into every reader | already-homed |
| `feedback_hevy_carry_yards_are_steps_and_load_is_total.md` | feedback | — narrative: the owner's two logging conventions for carries (yards = steps; load = total carried) stated 2026-10-25; their repo home is the catalog fields `distance_unit_convention` / `load_convention` the Session CG carry stories add — re-home to `config/movement_catalog.json` when those land | narrative |
| `feedback_cardio_prescriptions_are_wrist_clock_rules.md` | feedback | — narrative: the owner's gym constraint (iPad over the console, no machine programming, the watch does not alert) stated 2026-10-25; its repo home is the `wrist_clock` rendering in `lambdas/training/cardio_note.py` the Session CG story adds — re-home when it lands | narrative |
| `reference_bedrock_5_5_account_level_block.md` | reference | — narrative: an AWS account state (agreementAvailability NOT_AVAILABLE for the 5.5 line), recorded on #4772 #4775 #4778; no repo surface can home an account-level block | narrative |
| `reference_cdk_cli_bump_needs_a_local_install.md` | reference | — narrative: a local-machine toolchain step (cdk/ has no lockfile; CI installs the CLI globally from package.json); no repo surface runs the laptop's hand apply | narrative |
| `reference_landing_several_preview_page_lanes.md` | reference | `docs/CONVENTIONS.md` §7 (a site PR that reads a route from the same merge rolls back until the API is live; lanes sharing the kit page gate land as one integration PR; render headroom) | homed-here |
| `feedback_capture_all_interpret_later_2026_10_04.md` | feedback | — narrative: an owner rule adopted from the 2026-10-04 data-source sweep; its repo home is the work under epic #4624 and is not written yet | narrative |
| `project_data_source_sweep_2026_10_04.md` | project | — narrative: a review record | narrative |
| `reference_dev_session_ai_spend_cap.md` | reference | `lambdas/ai/dev_session_cap.py` (the module docstring: the two limits, the override, what it never touches) | already-homed |
| `project_session_bj_2026_10_04.md` | project | — narrative: a session record | narrative |
| `project_session_bj_paydown_2026_10_04.md` | project | — narrative: a session record | narrative |
| `project_session_bk_2026_10_09.md` | project | — narrative: a session record | narrative |
| `feedback_overnight_no_prompts_compound_shell.md` | feedback | — off-repo: the unattended-driver brief and its permission-hygiene rule live in `~/.claude/plans/` and the session's workflow scripts, outside this tree | off-repo |
| `reference_overnight_driver_mechanisms_2026_10_10.md` | reference | — off-repo: the overnight driver's merge-train, deploy-batching and workflow-summary scripts live in the session scratchpad and `~/.claude/plans/`, outside this tree | off-repo |
| `project_session_bl_2026_10_10.md` | project | — narrative: a session record | narrative |
| `project_session_bm_2026_10_10.md` | project | — narrative: a session record | narrative |
| `project_session_bn_2026_10_11.md` | project | — narrative: a session record | narrative |
| `project_session_bo_2026_10_11.md` | project | — narrative: a session record | narrative |
| `project_session_bp_2026_10_12.md` | project | — narrative: a session record | narrative |
| `project_session_bq_2026_10_12.md` | project | — narrative: a session record | narrative |
| `project_session_br_2026_10_13.md` | project | — narrative: a session record | narrative |
| `project_session_bs_2026_10_14.md` | project | — narrative: a session record | narrative |
| `project_session_bt_2026_10_15.md` | project | — narrative: a session record | narrative |
| `reference_a_new_guard_script_moves_two_census_pins.md` | reference | — already-homed: the rule is `tests/test_gate_census_lane_3000.py` (#3536 per-entrant) + `tests/test_gate_census_2578.py` (the proven-count pin); this file is the lane-brief reminder to run both before pushing | already-homed |
| `reference_a_squash_merge_redates_the_source_past_the_docs_stamp.md` | reference | — already-homed: the gate is `scripts/check_doc_index.py` under `--strict` (engine-doc source drift, `committed > verified` by date, #973) and the remedy is its own printed ladder; this file is the lane-brief reminder to stamp on merge day and update-branch every open PR after a re-stamp on main | already-homed |
| `project_afib_diagnosis_2026_10_10.md` | project | — narrative: an owner health event and its data-regime consequence (post-10-10 HR metrics); the rule it implies (new regime → no cross-regime comparison) is not yet a repo rule | narrative |
| `INDEX_working_tools.md` | index | — the memory index itself (the Working Style tooling roll-up annex, split 2026-10-09) | index |
| `reference_auto_mode_denies_pr_merge.md` | reference | — off-repo: a Claude Code permission-mode behaviour on the driver's machine; no repo file decides it | off-repo |
| `reference_a_superseded_ci_run_never_deploys.md` | reference | — narrative: the 2026-09-29 row in `docs/INCIDENT_LOG.md` carries the event; the structural fix is issue 4472 | narrative |
| `reference_an_unread_non_2xx_fetch_body_blocks_networkidle.md` | reference | — narrative: the reflex lives in each v7 page's `getJSON` (PRs #4300 #4301 #4302 #4303) and in `tests/js/v7_*.test.mjs` | narrative |
| `reference_a_plans_lane_may_already_be_on_main.md` | reference | — narrative: the reflex is a planning step (grep origin/main + the issue's last Open/Waiting-on comment before briefing a lane); `.claude/agents/worktree-implementer.md` already tells the lane itself never to rebuild what is on main | narrative |
| `project_session_bu_2026_10_15.md` | project | — narrative: the session record; its one durable rule is `reference_a_plans_lane_may_already_be_on_main.md` | narrative |
| `project_session_bv_2026_10_17.md` | project | — narrative: the session record (its wrap never landed on main; Session BW's handover carries it); its durable rules are the alarm-citation `cause_observed` date format (#3493 row) and the six-minute synchronous-invoke loss, both on their issues | narrative |
| `project_session_bw_2026_10_17.md` | project | — narrative: the session record; its two durable rules are `reference_a_squash_merge_redates_the_source_past_the_docs_stamp.md` and the kit-gate clock pin (PR #4954, `tests/kit_page_gate.py`) | narrative |
| `feedback_old_layouts_kept_as_reference_2026_10_18.md` | feedback | — already-homed: the reference-copy step is in `docs/SITE_UPLEVEL_PLAYBOOK.md` §cut-over (PR #4985) and `docs/SITE_MAP_AND_INTENT.md`'s footnote appendix; this file is the owner's 2026-10-18 sentence that made it a standing rule | already-homed |
| `reference_integration_branch_lanes_and_the_gate_tip.md` | reference | — narrative: the mechanics of one night's integration-branch lane pattern (no pr-checks on a non-main base, the shared test tail, approve the gate at the tip, CDK applies serialise); the rules it leans on are `deploy/approve_deployment.sh`, CONVENTIONS §4d and the worktree-implementer skill — promote to CONVENTIONS if the pattern is used again | narrative |
| `project_session_bx_2026_10_18.md` | project | — narrative: the session record; its durable rules are `feedback_old_layouts_kept_as_reference_2026_10_18.md` and `reference_integration_branch_lanes_and_the_gate_tip.md` | narrative |
| `project_session_by_2026_10_18.md` | project | — narrative: the session record (the unfilled RULINGS paste, the brief, the AWS writes); its rule-class lessons are in its own Mechanics section and `docs/INCIDENT_LOG.md` 2026-10-18 | narrative |
| `project_training_panel_review_2026_10_18.md` | project | — narrative: a parallel session's training-panel review record (not Session BY's); its rulings live on #5067 | narrative |
| `project_mind_and_platform_reviews_2026_10_18.md` | project | — narrative: a parallel session's mind and platform review record; its findings live on their filed issues | narrative |
| `project_nutrition_panel_review_2026_10_18.md` | project | — narrative: a parallel session's nutrition-panel review record; its findings live on #5091–#5114 | narrative |
| `project_session_bz_2026_10_18.md` | project | — narrative: the session record (the May-2027 training charter W0→W3); its rule-class lessons are in its own gotchas and the handover | narrative |
| `project_session_ca_2026_10_20.md` | project | — narrative: the session record (the nutrition charter W0→W2); its rule-class lesson (an EventBridge rule targeting a Lambda is owner-required CDK) is homed in docs/CONVENTIONS.md §4d(2) | narrative |
| `project_session_cb_2026_10_21.md` | project | — narrative: the session record (charter follow-up waves A/B/C); its rule-class lesson (run the full suite and the CI mypy clean set on every wave tip before its PR) is homed off-repo in the wave kit `~/.claude/plans/charter-wave-kit/charter-wave.js` driver notes and the handover gotchas | narrative |
| `project_session_cc_2026_10_23.md` | project | — narrative: the session record (proofs for waves A–C, follow-up wave #5253, black CVE bump #5254); its rule-class lessons (run the full suite on every wave tip; bump a CVE'd pin rather than allowlist) are in the handover gotchas and the next plan | narrative |
| `project_session_cd_2026_10_24.md` | project | — narrative: the session record (rulings sitting, owner acts script, 47 PRs, CI safety jobs restored); its rule-class lessons (closingIssuesReferences before merge; restack charter/census in merge order) are in the handover gotchas | narrative |
| `project_session_ce_2026_10_25.md` | project | — narrative: the session record (plan review, proof harvest, three integration batches, the overnight hackathon, the live privacy leak); its rule-class lessons (gate merges on closingIssuesReferences; the charter is bundle-only; new partitions need a taxonomy class) are in the handover gotchas | narrative |
| `project_session_cf_2026_10_25.md` | project | — narrative: the session record (3-hour timebound proof sprint, 9 closures, PR #5366); its lessons (read `date -u` before timebox calls; grep main before briefing a lane; the literal Live-proof line) are in the handover gotchas | narrative |
| `project_session_cg_2026_10_25.md` | project | — narrative: the session record (attended 2 h owner-unblock sitting, 11 rulings, 5 closures, PR #5368); the durable lessons are the two reference files below and the handover gotchas | narrative |
| `feedback_autonomy_envelope_week_of_2026_10_26.md` | feedback | — off-repo: the owner's pre-approvals for the week of 2026-10-26 (merge + prod gate on code-only tips, additive-only CDK, synthetic proofs); time-boxed to that week, so it has no permanent repo home — the standing ask-first rule stays in the owner's global CLAUDE.md | off-repo |
| `project_fuller_dinner_experiment_2026_10_25.md` | project | — narrative: the owner's prepared-dinner experiment (from 2026-10-25) and its rulings; the menu behaviour is homed in `lambdas/health/weekly_menu.py` (`fixed_meals`, #5103) and the coach context in an owner-only platform memory | narrative |
| `project_session_ch_2026_10_26.md` | project | — narrative: the session record (attended gate sitting, 101 GitHub ops, wave 1 PR #5383); its lessons are the reconcile reference below and the handover gotchas | narrative |
| `project_session_ci_2026_10_26.md` | project | — narrative: the session record (unattended 15 h paydown, CH wave 2 + five build waves, #4776 trial closed); its lessons are the handover gotchas and the incident rows (#5405, #5406, #5412) | narrative |
| `project_session_cj_2026_10_27.md` | project | — narrative: the session record (waves 7–9: one Pacific platform timezone, the Hevy notes A-grade standard; 20 owner items walked); its lessons are the handover gotchas and the 2026-10-27 incident row | narrative |
| `project_session_ck_2026_10_28.md` | project | — narrative: the session record (Dependabot 42 → 0 via pillow-layer:3, waves 11–12 deployed); its lessons are the handover gotchas and the 2026-10-28 incident row | narrative |
| `project_session_cl_2026_10_29.md` | project | — narrative: the session record (open 77 → 69, PR #5476 deployed, ruling sheet); its lessons are the handover gotchas and the phantom-gate memory's recurrence note | narrative |
| `project_session_cm_2026_10_30.md` | project | — narrative: the session record (open 69 → 62, five failed synthetic proofs → fix lanes, PRs #5484–#5488); its lessons are the handover gotchas and the dry-run memory | narrative |
| `reference_dry_run_is_a_name_not_a_guarantee.md` | reference | — narrative: two dry-run paths that still wrote (traffic-digest metric, weekly-plate rows), both fixed in lanes #5478/#5482; the check-before-invoke reflex is the handover gotcha | narrative |
| `reference_bedrock_open_models_callable_2026_10_26.md` | reference | — narrative: a dated account-capability reading (open-weight models callable on Bedrock, Claude 5.5 agreement-blocked); the build path is #4776, the block is on #4772/#4775/#4778 | narrative |
| `reference_reconcile_parent_run_owns_the_deploy.md` | reference | homed-here: `.claude/skills/land/SKILL.md` §3 reconcile carve-out (Session CH wrap); structural guard tracked on #5384 | homed-here |
| `reference_strava_uploader_setup_2026_10_26.md` | reference | — narrative: the owner's app-side Strava uploader settings as of 2026-10-26; the platform recommendation doc is #5371's `docs/integrations/strava-best-practices-2026-10.md` (re-home when it lands) | narrative |
| `project_apple_watch_ultra4_epic_2026_10_17.md` | project | — narrative: the Apple Watch Ultra 4 epic's context record; its plan and rulings live on epic #4967 and #4968–#4980 | narrative |
| `feedback_rulings_2026_10_30_session_cn.md` | feedback | — narrative: the owner's 17 rulings of 2026-10-30 (9 closes/folds, #4517 re-scoped, #5474 retire whole, #5428 same-load reason, four stories released); each is recorded on its issue the same hour, the standard change is docs/coaching/HEVY_NOTE_STANDARD.md §3.2 (PR #5489) | narrative |
| `reference_cdk_deploy_from_the_bang_runner_has_no_tty.md` | reference | homed-here: `.claude/skills/land/SKILL.md` §3 (code-only merges deploy with no gate) is the rule's home; the `!`-runner TTY and the `-- --require-approval never` form are documented in deploy/cdk_deploy.sh's own usage line | homed-here |
| `project_session_cn_2026_10_30.md` | project | — narrative: the session record (open 62 → 51, rulings walked, four PRs merged + deployed, the owner's CDK deploy); its lessons are the handover gotchas and the cdk-deploy memory | narrative |
| `feedback_harvest_times_come_from_the_schedule_source_in_utc.md` | feedback | already-homed: `docs/CONVENTIONS.md` §1b (crons follow `platform_timezone`) and `config/schedules.json` state every schedule in platform time; the memory is the one plan-mode slip (a CDK comment's "11:30 AM PT" read as Z) and the reflex to print both in a harvest line | already-homed |
| `reference_a_clock_pin_leaks_when_a_module_bound_the_name_at_import.md` | reference | — narrative: one suite-order failure (#5431 lane, 2026-10-31); the structural fix is in code — `common.macrofactor_fields.latest_sk_ceiling` resolves the clock at call time and `tests/test_macrofactor_readers_today_bound_5431.py`'s autouse fixture pins every importer via `sys.modules`; re-home to docs/TESTING.md if a fixture-conventions section lands | narrative |
| `reference_a_lane_agent_can_go_silent_on_its_commit_step.md` | reference | — narrative: the driver reflex from the #5431 lane (compare the agent's last output timestamp to the clock; `git show --stat HEAD` after `deploy/agent_commit.sh`); a procedural guard would belong in `.claude/agents/worktree-implementer.md`, not written yet | narrative |
| `reference_macrofactor_replay_goes_through_the_upload_prefix.md` | reference | — narrative: the replay path for one owner act (copy the CSV to the `uploads/macrofactor/` trigger prefix; the archive key is AccessDenied by design, SEC-01); the layout itself is the `raw_layout` facet in `lambdas/ingestion/source_registry.py` | narrative |
| `project_session_co_2026_10_31.md` | project | — narrative: the session record (open 51 → 38, 18 closures, seven PRs deployed, 11 rulings); its lessons are the four own-file memories ledgered above and the handover gotchas | narrative |
| `INDEX_site_rulings.md` | index | — the memory index itself (the Working Style site-rulings roll-up annex, split 2026-10-31) | index |
| `feedback_housekeeping_grant_2026_10_31.md` | feedback | — narrative: a dated owner grant (2026-10-31, "take your recommended action on all 6") scoping which hygiene actions a quiet autonomous window may take (local/reversible git, cache, worktree, memory and settings-recording work) and which stay his (PAT, chronicle approval, subscriber sends); the standing envelope is `feedback_autonomy_envelope_week_of_2026_10_26.md` | narrative |
| `project_session_cp_2026_10_31.md` | project | — narrative: the session record (#5078 verified-shipped, four PRs merged, the hygiene sweep, three read-only audits → #5512–#5515); its lessons are the two reference files ledgered below and the issues themselves | narrative |
| `project_session_cq_2026_10_31.md` | project | — narrative: the session record (CloudTrail repaired live and PR #5517 merged + deployed, the /review full baseline that read UNCALIBRATED, #5518–#5527 filed); its lessons are the two reference files ledgered below and the issues themselves | narrative |
| `reference_a_review_run_is_uncalibrated_when_graders_miss_every_withheld_issue.md` | reference | already-homed: `scripts/review_carry_forward.py::calibration_verdict` is the rule (a non-empty `missed_by_graders` → UNCALIBRATED, run-level) and `.claude/skills/review/SKILL.md` Phase 2 states the planted/withheld controls; the file carries the 2026-10-31 measurement (Sonnet panel 0/4, verifiers 17/17) and the between-runs proposal, which is narrative until a PR lands it | already-homed |
| `reference_the_expired_lens_clocks_reset_only_through_review_full.md` | reference | already-homed: `scripts/operating_calendar.py` (`fullreview-full` probe regex, suffix-free; the `platform` lens's dated exemption) and `.claude/skills/review/SKILL.md`'s dispatch table are the rule; the file is the pointer that the boot brief's expired-lens list names the `full` panel | already-homed |
| `reference_codeql_overlay_caches_fill_the_actions_cache_cap.md` | reference | — narrative: a dated operational reading (Actions cache at the 10 GB cap from per-commit CodeQL overlay databases, pruned 2026-10-31 with `gh cache delete`); the durable fix is a CodeQL action-config change tracked on #5514, so the rule has no repo home yet | narrative |
| `reference_retiring_stale_worktrees_bundle_by_ref_then_reap.md` | reference | already-homed: `.claude/skills/land/SKILL.md` §5 (the DRIVER releases the lane after the verified merge) and `.claude/skills/worktree/SKILL.md` (inventory + retire); what this file adds is narrative (bundle by ref name, verify a handover's 'archived at' with `ls`, squash merges hide `--merged`) | already-homed |
| `reference_a_wire_guard_that_prunes_after_paging_shortens_pages.md` | reference | already-homed: `lambdas/web/site_api_ledger_export.py` module docstring (THE JOURNAL'S SILENCE) and ADR-167 state the rule (count and page after the same scrub the wire applies); the file is the diagnosis narrative (handler → Function URL → CDN) | already-homed |
| `reference_agent_commit_needs_allow_doc_literals_for_claude_md.md` | reference | already-homed: `deploy/agent_commit.sh`'s own refusal text names `ALLOW_DOC_LITERALS=1` and the doc-sync literal set; the file adds the stale-`index.lock` retry narrative | already-homed |
| `reference_astro_reference_fields_arrive_as_objects.md` | reference | already-homed: `www/src/lib/snapshot.js` (`plainIds`, the REFERENCE_FIELDS comment) is the rule; the render gate's forbidden-word scan (`tests/web_preview_gate.py`) is the net; the file is the pointer | already-homed |
| `reference_github_oidc_sub_claim_carries_owner_and_repo_ids.md` | reference | — narrative: an operational reading of the OIDC `sub` claim shape taken while repairing the deploy role trust (Session CP/CQ); the durable statement is the trust policy itself in `cdk/` and #4257's rule that the role trusts `environment:` subjects only | narrative |
| `project_session_cr_2026_10_31_v9_stage4.md` | project | — narrative: the Session CR record (the v9 Stage 4 plan, Phases 0–3, the Start-page refinement, the cut-over mechanics, the ledger's two privacy rules, the reversible re-grade, the root snapshot; the durable rules live in ADR-166/167, `www/README.md` and the issue threads) | narrative |
| `project_life_os_foundation_2026_11_01.md` | project | — narrative: a parallel session's record of the Life OS M0A foundation work (the bucket-guard and CI-role IAM PRs #5546/#5548 merged 2026-11-01); the durable statements are the CDK policies themselves | narrative |
| `feedback_depth_elements_to_preserve_2026_11_02.md` | feedback | — narrative: the owner's 2026-11-02 list of seven prototype sections to keep verbatim, all shipped the same night (#5579, #5583, #5585, #5586); the durable statement is the live pages | narrative |
| `feedback_post_launch_stabilization_2026_11_01.md` | feedback | — narrative: the owner's post-launch stabilization rules of 2026-11-01 (no features, homepage frozen until his visual review); a session-scoped ruling, superseded for the restoration work by his explicit go of 2026-11-02 | narrative |
| `project_depth_restoration_session_2026_11_02.md` | project | — narrative: the 2026-11-02 autonomous depth-restoration session record (milestones M0–M4 + pay-down, issue/PR/run numbers, merge discipline); the durable statements are the epic #5577's stories, `docs/design/v9/render/` and the shipped code under `www/` | narrative |
| `project_parallel_session_hevy_rdl_2026_11_01.md` | project | — narrative: a parallel session's record of relabelling 27 Hevy workouts RDL→Deadlift and filing #5573; the durable statement is the Hevy data itself and #5573 | narrative |
| `project_parity_audit_2026_11_02.md` | project | — narrative: the v9 parity audit and depth-restoration planning record (125 capabilities, the owner's decisions 1–9); the durable statements are the package delivered to the owner and the epic #5577 | narrative |
| `project_5656_release_2026_11_09.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_backlog_paydown_2026_11_08.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_coaching_room_dark_build_2026_11_08.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_coaching_room_dark_build_2026_11_09_rulings.md` | project | — narrative: a program/session record of owner rulings; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_journey_day_acceptance_2026_11_02.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_ops_backlog_2026_11_13.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_paydown_2026_11_13_night.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `project_product_sprint_2026_11_14.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` | narrative |
| `reference_a_phone_chart_viewbox_must_follow_the_container.md` | reference | — narrative: the 2026-11-02 rollback of the Journey's first root deploy on a 9.1 px phone label; the fix lives in the www islands (PR #5582, outside this ledger's recognised homes) and the visual sweep's SVG-text floor (#1210) is the net | narrative |
| `feedback_cap_review_rounds_with_a_finish_line.md` | feedback | — narrative: an owner working preference (2026-11-13) on how review rounds end — a fixed checklist, a different-model final check, then real data; it governs how a session runs a review, and no repo procedure states it yet | narrative |
| `feedback_journal_activity_private_2026_11_03.md` | feedback | — narrative: the owner's 2026-11-03 privacy ruling on journal activity and derived metadata; enforcement lives in the privacy tiering code and its tests, the ruling text stays in memory | narrative |
| `feedback_minimal_palpitation_reminders.md` | feedback | — off-repo: an owner preference about reminders on training surfaces that touches owner-only health context; it stays in memory by design | off-repo |
| `feedback_recommend_dont_menu_for_training.md` | feedback | — narrative: an owner working preference for training choices (one grounded recommendation, recorded and vetoable); the coach-session skill applies it | narrative |
| `feedback_speed_over_calendar_2026_11_07.md` | feedback | — narrative: the owner's 2026-11-07 pacing preference for approved reversible work; a session-steering preference, not a repo rule | narrative |
| `reference_a_build_gate_rule_runs_on_the_live_scan_too.md` | reference | `scripts/check_www_build.py` (the scan docstring: it runs on every deploy via `--scan-only`, so a fixture-only rule refuses the live build) | already-homed |
| `reference_qa_smoke_runs_at_1130_pt.md` | reference | `config/schedules.json` (the `life-platform-qa-smoke` entry is the schedule source; read it, never a remembered time) | already-homed |
| `reference_uncommitted_worktree_reaped_while_session_idle.md` | reference | `.claude/skills/worktree/SKILL.md` (park work as a patch or a commit on your own branch; the reaper never removes a lane with uncommitted changes) | already-homed |
| `feedback_preserve_fable_delegate_mechanical_work.md` | feedback | `.claude/skills/wrap/SKILL.md` ("Which model does which leg": lookups and briefed write-ups go to a cheaper model, the handover and memory stay on the session model) | homed-here |
| `project_sprint3_rulings_2026_11_15.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` and the PRs it names | narrative |
| `project_training_engine_live_2026_11_15.md` | project | — narrative: a program/session record (the training-lane session's); the repo's equivalent is the `session-archive` branch of `handovers/` and epic 6014 | narrative |
| `reference_a_float_sum_order_is_part_of_the_arithmetic.md` | reference | `docs/engines/CHARACTER.md` (the paragraph "The sum's order is part of the arithmetic") and `lambdas/health/progression_receipts.py::_replay_headline` | already-homed |
| `project_sprint4_site_2026_11_15.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` and the PRs it names | narrative |
| `reference_a_privacy_fix_has_three_copies.md` | reference | `.claude/skills/land/SKILL.md` (§4: the root, the preview and the archive are three copies; one command, `scripts/check_public_copies.py`) and `www/README.md` (the preview is empty outside a rehearsal) | already-homed |
| `reference_the_publication_gate_empties_a_sentence_that_echoes_stored_words.md` | reference | `lambdas/web/prediction_reason.py` (the `RULED_REASON` comment) and `tests/test_coaches_api.py` (the test that taints the rulings' stored sentences and holds the reason clear) | already-homed |
| `feedback_two_sessions_can_hold_opposite_owner_instructions.md` | feedback | — narrative: a cross-session coordination incident (two live sessions held opposite owner instructions about one publication state); no repo artifact governs what another session was told — the fail-closed hold in `lambdas/emails/panelcast_hold.py` is what made it harmless | narrative |
| `reference_a_negated_closing_keyword_still_closes_the_issue.md` | reference | `.claude/agents/worktree-implementer.md` (rule 3d: a `Refs` PR never puts a closing verb beside the issue number, not even negated) | homed-here |
| `feedback_wrap_beside_a_concurrent_session.md` | feedback | `.claude/skills/wrap/SKILL.md` (step (a) item 4: message the live peer, carry its handover verbatim as its own section, merge the residual queues) | homed-here |
| `reference_config_prefix_is_delete_denied.md` | reference | `deploy/bucket_policy.json` (Sid `ProtectDataFromDeployScripts`: `s3:DeleteObject` denied on `config/*` and the other data prefixes for the human admin principals) | already-homed |
| `project_paydown_2026_11_16.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` and the PRs it names | narrative |
| `project_paydown_2026_11_17.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` and the PRs it names | narrative |
| `feedback_check_the_record_before_applying_an_owner_correction.md` | feedback | `docs/DECISIONS.md` ADR-172 (an owner-dictated correction about who said or did what is checked against the published record before it is applied) | homed-here |
| `feedback_dev_working_rules_2026_11_24.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §3a.7 (state the finish line before the work starts; small scopes, cheaper models for mechanical work, no blind review loops, record what the checks caught; rigour where the risk is real) | homed-here |
| `feedback_inbox_only_owner_actions_2026_11_21.md` | feedback | `docs/DECISIONS.md` ADR-170 + `lambdas/operational/owner_actions.py` (the registry) + `tests/test_owner_action_inbox.py` | already-homed |
| `feedback_no_vice_or_restraint_data_public_2026_11_24.md` | feedback | `docs/DECISIONS.md` ADR-174 (rule 1: absent a recorded owner approval, behavioural and restraint data is withheld at the API, including derivable totals; an existing public surface is not approval) | homed-here |
| `reference_a_privacy_removal_must_follow_images_artifacts_and_generated_json.md` | reference | `.claude/skills/land/SKILL.md` §4 (the copies the guard does not enumerate yet — link-preview images, CI artifacts, generated JSON, outbound channels — and the stub-first ordering) + `docs/DECISIONS.md` ADR-174 rule 4 (#6223) | already-homed |
| `reference_verification_lessons_2026_11_23.md` | reference | — narrative: five verification traps from the 11-22 → 25 sessions with their one-off measurements; each is a session lesson, and no single repo page states them | narrative |
| `project_ajm_three_pillars.md` | project | — narrative: the owner's 2026-11-24 statement of the product's three pillars; no repo page records it yet (not `docs/PLATFORM_NORTH_STAR.md`, not `docs/CHARTER.md`) | narrative |
| `project_chronicle_second_editions_2026_11_23.md` | project | `docs/DECISIONS.md` ADR-172 (approval bound to a fingerprint; editions, not rewrites) + `scripts/chronicle_edition_verify.py`; the page-id map and hash locations stay in memory | homed-here |
| `project_compact_brief_and_outbound_2026_11_23.md` | project | `docs/DECISIONS.md` ADR-173 (compact brief default, standing consolidation, explicit switch); the live switch values and observation notes stay in memory | homed-here |
| `project_editorial_release_2026_11_25.md` | project | — narrative: the 2026-11-24 editorial release record (what went live, evidence location, open items); its first-person rule is ADR-174 rule 5 | narrative |
| `project_experience_editorial_review_2026_11_21.md` | project | — narrative: a program/session record; the repo's equivalent is the `session-archive` branch of `handovers/` and the PRs it names | narrative |
| `project_platform_integrity_role_2026_11_22.md` | project | — off-repo: the independent-verifier package and its manual scorecard live in a private folder outside the repo | off-repo |
| `project_product_assessments_2026_11_24.md` | project | — off-repo: the assessments and portfolio are a private package kept outside the repo by design | off-repo |
| `project_reconcile_push_pat_rotation_2026_11_23.md` | project | — off-repo: records a credential rotation; off-repo by design | off-repo |
| `project_research_engine_spike_2026_11_22.md` | project | — off-repo: the discovery spike's deliverables and private data extracts live in a private package outside the repo | off-repo |
| `INDEX_more_pointers.md` | index | — the memory index itself (older pointers moved out of the index for size, 2026-11-09) | index |
| `feedback_one_integrated_public_experience_2026_11_26.md` | feedback | — off-repo: the owner's product direction for restored capabilities (one public experience, an integration gate, a prototype before code); the rulings are kept verbatim in a private folder | off-repo |
| `feedback_times_in_seattle_time.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §3a.8 (times told to the owner are Seattle time; UTC in brackets only where a log needs it) | homed-here |
| `project_personal_intelligence_proposal_2026_11_26.md` | project | — off-repo: the personal-intelligence package, its directives and implementation plan live in a private folder outside the repo by design | off-repo |
| `project_privacy_6224_and_recompute_state_2026_11_27.md` | project | — narrative: the state of the #6224 incident and the held character recompute; the repo's record is `handovers/HANDOVER_LATEST.md` and the issues it names | narrative |
| `project_the_days_2026_11_27.md` | project | — narrative: the release record and owner rulings for The Days; the figure's rules are stated in `www/README.md` and the code it names | narrative |
| `reference_the_root_smoke_pins_homepage_markup_pr_ci_never_runs_it.md` | reference | `.claude/skills/land/SKILL.md` §4 (a page assertion the root smoke makes is held before the merge; change the smoke row in the same PR; dispatch the v9 deploy after a deploy-only fix) | homed-here |
| `INDEX_technical_conventions.md` | index | — index: a pointer list of technical-convention memories, no rule of its own | index |
| `feedback_at_rest_operating_model_2026_11_30.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §3a.9 (the platform runs at rest; known remedy, not new machinery) | homed-here |
| `feedback_coach_chat_plan_card_2026_11_29.md` | feedback | — narrative: owner rulings on the coach chat plan card; enforced in the code of #6503/#6507 | narrative |
| `feedback_hevy_review_overrides_at_rest_2026_11_30.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §3a.9 (training responds to use, safety excepted; the 30 Nov review was a one-off) | homed-here |
| `feedback_hevy_review_rulings_2026_11_30.md` | feedback | `docs/coaching/ENGINE_ARCHITECTURE.md` (two-session load step, the one layoff ladder) | already-homed |
| `feedback_hevy_rulings_2026_11_29.md` | feedback | — narrative: owner Hevy dev-day rulings 11-29, recorded on epic #6014 | narrative |
| `feedback_inventory_dumps_capture_plaintext_secrets.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §3a.11 (exclude environment values and origin headers at the source) | homed-here |
| `feedback_joint_wrap_one_integrator.md` | feedback | `.claude/skills/wrap/SKILL.md` (a)4 (several sessions run ONE wrap; peers hand over notes and hold merges) | homed-here |
| `feedback_portfolio_reset_rules_2026_11_27.md` | feedback | — narrative: owner backlog-portfolio rules of 11-27, recorded in the 11-27 handover | narrative |
| `feedback_stop_when_a_helper_or_permission_blocks.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §3a.10 (stop, explain, leave a patch; no second route) | homed-here |
| `project_ajm_cost_programme_2026_11_28.md` | project | — off-repo: the cost programme workspace lives in a private folder outside the repo; its live state is in `handovers/HANDOVER_LATEST.md` | off-repo |
| `project_hevy_dev_day_2026_11_29.md` | project | — narrative: the Hevy lane record 11-29 to 12-06; the repo record is the handover and epic #6014 | narrative |
| `project_intelligence_direction_option_d_2026_11_29.md` | project | — off-repo: the owner-approved direction study lives in the private cost-assessment folder; live state in the handover | off-repo |
| `reference_a_near_future_fixture_date_is_a_timed_red.md` | reference | `docs/INCIDENT_LOG.md` (2026-12-01 row) | already-homed |
| `reference_a_replay_plan_id_must_not_hash_stored_key_order.md` | reference | `scripts/recompute_character_private_replay.py` (canonical, key-order-independent replay) | already-homed |
| `reference_archive_a_routine_with_its_siblings.md` | reference | `docs/INCIDENT_LOG.md` (2026-11-30 row) | already-homed |
| `reference_cloudwatch_per_day_cost_reads.md` | reference | `.claude/skills/cost-diligence/SKILL.md` Phase 1 "Per-day reads" (hourly by Pacific day; boto3 times are local) | homed-here |
| `reference_cost_explorer_books_bedrock_a_day_late.md` | reference | `.claude/skills/cost-diligence/SKILL.md` Phase 1 "Per-day reads" (CE books Bedrock one day late) | homed-here |
| `reference_deny_one_partition_with_foranyvalue_leadingkeys.md` | reference | `cdk/stacks/lambda_helpers.py` (the ForAnyValue LeadingKeys deny and why) | already-homed |
| `reference_lane_agents_stop_only_their_own_pids.md` | reference | `docs/INCIDENT_LOG.md` (2026-12-05 row) | already-homed |
| `reference_wrap_gates_gather_is_not_read_only.md` | reference | `.claude/skills/wrap/SKILL.md` (a)4 (Phase 1 is not read-only) | homed-here |
| `project_estate_plan_2026_12_12.md` | project | — off-repo: the owner's estate and continuity plan; runbooks live off-repo in a private vault by design | off-repo |
| `project_hae_heart_automation_dead_2026_12_05.md` | project | — narrative: the HAE heart-data gap (11-13 to 12-04) and its 12-07 backfill; the repo record is the handover and `docs/INCIDENT_LOG.md` | narrative |
| `project_melwood_export_resources.md` | project | — off-repo: the Melwood NAS-archive export resources belong to the separate Melwood infrastructure repo | off-repo |
| `reference_closing_an_alarm_owner_issue_breaks_citations.md` | reference | `.claude/skills/wrap/SKILL.md` (e10) (an alarm lit >14 days needs an OPEN `#N`; `--decoded` and prose cannot release it) | already-homed |
| `feedback_backlog_closure_rules_2026_12_07.md` | feedback | `scripts/closure_contract.py` (the closure DoD registry: evidence-bound closes, homed residuals, live proof for instruments) | already-homed |
| `feedback_backlog_rulings_2026_12_11.md` | feedback | `docs/OPERATING_DISCIPLINE.md` §3a.12 (close on a pending confirmation event with a reopen trigger; per-issue rulings recorded on their issues) | homed-here |
| `feedback_rulings_2026_12_10.md` | feedback | — narrative: twelve owner rulings of 12-10, each recorded on its issue | narrative |
| `feedback_chronicle_is_core_never_pause_for_cost_2026_12_13.md` | feedback | `docs/RUNBOOK.md` "Running at rest" → "What is deliberately off" (weekly Chronicle generation stays on by owner decision and is not paused for cost; a held draft is kept and stays private) | already-homed |
| `feedback_owner_direction_vision_and_spending_2026_12_14.md` | feedback | — narrative: the owner's 12-14 product, architecture and spending direction; its rulings are recorded on #6654 and #6664 and the cost figures live in the private cost workspace | narrative |
| `reference_eight_sleep_pod6_from_2026_12_13.md` | reference | `lambdas/ingestion/source_registry.py` (the `device_boundaries` facet on the eightsleep entry: Pod 3 to Pod 6 at 2026-12-13) | already-homed |
| `project_at_rest_stabilization_pass_2026_12_13.md` | project | `docs/RUNBOOK.md` "Running at rest — the owner's page" (how alerts reach the owner, what is off, what is still open) | already-homed |
| `project_clean_sheet_review_2026_12_13.md` | project | — off-repo: a read-only clean-sheet study kept in a private workspace; nothing from it was implemented | off-repo |
| `feedback_new_work_exception_2026_12_15.md` | feedback | superseded — a one-time owner exception to the at-rest stop for #6679's repair work, expired with that work; the standing rule is `docs/RUNBOOK.md` "Running at rest — the owner's page" | superseded |
| `reference_a_lambda_at_its_memory_cap_times_out_silently.md` | reference | `docs/INCIDENT_LOG.md` (the 2026-12-19 qa-smoke hang row: a Lambda at its memory cap times out with no OOM line; measure the step against live data) | already-homed |
| `project_backfill_integrity_6679_2026_12_15.md` | project | — narrative: the 12-15→16 backfill-integrity session record; its rules landed with its PRs (#6690, #6693, #6694) | narrative |
| `project_history_rewrite_2026_12_17.md` | project | — narrative: the 12-17 author-email history rewrite record (sha map and backup locations, kept off-repo by design) | narrative |
| `project_mobility_engine_2026_12_28.md` | project | `docs/MOBILITY.md` (how it works, its rules, the freeze to 2027-01-11) and ADR-176; the review evidence stays off-repo | already-homed |
| `project_ajm_security_cleanup_2026_12_29.md` | project | — off-repo: the access-hardening record, its open items and its rollbacks are kept in a private repo and folder | off-repo |
| `reference_editions_withheld_at_serve_time.md` | reference | `docs/INCIDENT_LOG.md` (the 2027-01-01 row) and #6745 | already-homed |
| `project_walker_ajm_builds_2026_12_30.md` | project | — off-repo: work kept in a private repo and folder by design | off-repo |
| `project_physical_discovery_2026_12_31.md` | project | — off-repo: a private one-off study, kept in a private folder by design | off-repo |
