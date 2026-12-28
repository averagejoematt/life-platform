# MCP Tool Audit Ledger — the AUDITED_AT ratchet

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-09-06

Dated, reviewable record of every batch of MCP registry removals (issue #395, epic #345
"Less machine, same power", finding ER-04). Nothing disappears from the registry without
an entry here citing the usage telemetry that justified it. Git history is the archive —
every deleted function is recoverable from the commit referenced by each batch.

Companion ratchet: `tests/test_mcp_orphan_tools.py` (`AUDITED_AT`, orphan count, now 0)
and `tests/test_mcp_registry.py` (`EXPECTED_MIN/MAX_TOOLS`, now 50–81).

**This ledger governs removals only. Since 2026-09-06 it has a counterpart for ABSENCE:**
the miss log (`mcp/miss_log.py` → `s3://matthew-life-platform/mcp-audit/misses/`). Read the
correction in the 2026-09-06 section before citing any invocation telemetry — including the
telemetry in this file — as evidence for the next expand-or-prune decision.

## Ratchet history

| AUDITED_AT | Registered tools | `tool_` orphans | Event |
|---|---|---|---|
| 2026-05-16 | 116 | 70 | Allowlist born (Phase 4.8) |
| 2026-05-17 | 116 | 64 | V2 P4.1 — tools_calendar.py deleted (ADR-030) |
| **2026-07-08** | **143 → 60** | **64 → 0** | **#395 ER-04 prune — this record** |
| 2026-07-08 | 60 → 62 | 0 | #422 addition — `get_habit_reflection_queue` + `log_habit_reflection` (habit causality reflection loop, `mcp/tools_habits.py`). Deliberate add, not drift; within the 50–70 band. |
| **2026-09-06** | **76 → 81** | **0** | **#3668 addition — the surface index, the waiter, and three hot-path named tools.** `describe_platform_surfaces` + `get_platform_surface` (`mcp/tools_surfaces.py`, over the derived `mcp/surface_index.py`) reach all 108 owner-relevant site-API surfaces through TWO tools rather than 59; `get_experiment_cycle` + `get_habit_completion` + `get_platform_cost` (`mcp/tools_platform.py`) are the questions asked daily, where a named tool beats an index lookup. Band raised 76 → 81. See the correction below. |
| **2026-09-13** | **81 → 82** | **0** | **#3766 RESTORATION — `get_exercise_history`.** The first row in this table that undoes one of its own. The #395 prune removed it on 30 days of telemetry taken during a BUILD period (the #3668 correction below already records that flaw); three live surfaces kept naming it as a standard pre-flight pull, including the description of `get_exercise_notes`, the tool that inherited its callers. On 2026-09-13 the coach asked for a movement's history, found only the notes tool, read its honest zero over a DARK layer and reported 'no history' for a lift with 12 logged sessions and working sets to 104 kg × 5 — then prescribed no load. Restored with two changes: an exact `template_id` argument, and `rpe` + `note_raw` carried on every set. Band raised 81 → 82. |
| **2026-09-13** | **82 → 83** | **0** | **#3751 addition — `plan_next_session`.** The deterministic stage of the planning engine, reachable from every client. Over chat/MCP there was no planner at all: the tools returned data and one chat turn decided the session, while the 154-line structured procedure lived only in a skill file Claude Code runs — so the app the owner happened to open decided the quality of the plan. ONE tool, not fourteen: it fixes the call SET and computes the constraint block server-side with no model in the loop. Band raised 82 → 83. |
| **2026-09-23** | **84 → 85** | **0** | **#4078 addition — `manage_pending_writes`.** Four chat coaching sessions (09-08, 09-18, 09-20, 09-21) ended by telling the owner writes were "queued pending approval"; no queue existed, so each write died with its conversation. ONE tool with four actions (enqueue / list / approve / discard) over a persisted `SOURCE#pending_writes` partition, surfaced by `get_capture_queues` and aged by a qa-smoke dead-man — not four tools, for the #395 reason. What may be queued is DERIVED (`is_write_tool` over the live registry), never listed. Band raised 84 → 85. |
| **2026-09-23** | **85 → 86** | **0** | **#4082 addition — `get_coach_session_packet`.** The owner's audit of eight chat coaching sessions (09-14 → 09-22): each opened with 10+ calls re-verifying the same inputs (per-muscle sets, last session per type, a week of MacroFactor, walking hours, streaks, readiness, block position), and the wrong calls traced to the input skipped or read over a different window than the planner. ONE read returns the packet, every field from its canonical function (no second derivation, AST-guarded in `tests/test_coach_session_packet_4082.py`) with a measured / absent / read_failed state. **Ruling: a new tool, not a `view`.** `get_training`'s views are training analytics and the packet spans nutrition, recovery and the program; `plan_next_session` is at its size ceiling and is the planner, whose inputs this is. The name carries a read verb (`get_`) — `coach_session_packet` would classify as a WRITE in `mcp.audit`. Band raised 85 → 86. **Demote trigger:** zero invocations in any 30-day window after deploy (chat is not calling it) → retire it through this ledger. |
| **2026-10-04** | **86 → 87** | **0** | **#4584 addition — `log_owner_note`.** The owner ruled (2026-10-04) that he will give the site his own words "either via email or my claude chat program"; chat had no door that stores words as HIS and publishes them. ONE write tool over the `SOURCE#owner_words` store the email door also writes: `text` verbatim (the description forbids paraphrase and words written for him), optional `prompt` / `off_record` / `date`; it answers with the filter's verdict in plain words. No read tool: the public route `/api/owner_words` and `describe_platform_surfaces` already reach what is served. Band raised 86 → 87. **Demote trigger:** zero invocations in any 60-day window after deploy (he is using email instead) → retire it through this ledger; the store and the email door stay.
| **2026-10-11** | **86 → 87** | **0** | **#3759 addition — `get_coach_vision`.** The owner's field-selective read of the weekly coach-vision observation over his progress photos (`mcp/tools_coach_vision.py`, over `USER#matthew#SOURCE#coach_vision`, written by the Monday `coach-vision` Lambda). ONE read tool, not a `view` on an existing tool: the record is owner-only (Tier 2, `field_tiers.SOURCE_TIERS`) and the only other consumer is his Telegram coach thread, so it must not ride a tool any reader-facing surface or narrative path calls; `tests/test_coach_vision_isolation_3759.py` holds that set. The band it returns always carries `visual estimate, not a measurement` — the label is part of the field. Counts MEASURED by `tests/mcp_registry_ast.registered_fn_names` on this lane: 86 registered before the entry, 87 after (the #4584 row above recorded 86 → 87 by arithmetic; the measured count on 2026-10-11 main was 86). Within `EXPECTED_MAX_TOOLS = 87`, so no band change. **Demote trigger:** zero invocations in any 60-day window after the first live record (the owner is not reading it) → retire through this ledger. |
| **2026-10-19** | **87 → 88** | **0** | **#5073 addition — `get_may_tracker`.** The owner asked (training-panel review and rulings, 2026-10-18) for ONE weekly answer to "am I on pace for May, and which lever do I pull": the rate vs the charter band in lb and % of bodyweight, the target-date projection, waist, steps, anchor e1RMs, priority-muscle sets, fitness tests and the running gate, with AMBER/RED triggers naming the lever. **Ruling: a new tool, not a `view`.** The record is owner-only by ruling (no May countdown on a published surface), so it must not ride a tool a reader surface or a narrative path calls; `get_coach_session_packet` is the per-session packet and `get_training` is analytics. Counts MEASURED by `tests/mcp_registry_ast.registered_tool_names` on this lane: 87 before, 88 after. Band raised 87 → 88 (`tests/test_mcp_registry.py`). Registry lines paid inside the #1665 ceiling (description + input table beside the tool in `mcp/tools_may_tracker.py`). **Demote trigger:** zero invocations in any 60-day window after the first stored row → retire it through this ledger; the stored row and `latest_row()` for the coach context stay. |
| **2026-11-02** | **88 → 89** | **0** | **#5612 addition — `log_advice_link`.** Owner ruling F (2026-11-02, epic #5607): a structured relationship between coach recommendations and his recorded decisions, with acted_on / declined / partially_followed / unknown assigned ONLY on evidence, never inferred from behaviour that happens to align, and no backfill. ONE write tool, the sole writer of the `ADVICELINK#` sk family in the decisions partition (`mcp/tools_advice_links.py` over the registry `lambdas/coach/advice_links.py`); no read twin — `get_decisions` carries each decision's links and the per-state counts. **Ruling: a new tool, not an argument on `update_decision_outcome`.** That tool records the metric outcome and stamps `outcome_date` on every call; folding the link in would make every outcome write a potential state write and blur the one-writer guard (`tests/test_advice_links_5612.py`). Counts MEASURED by `tests/mcp_registry_ast.registered_tool_names` on this lane: 88 before, 89 after. Band raised 88 → 89. Registry lines paid inside the #1665 ceiling (description + input table beside the tool). **Demote trigger:** zero invocations in any 90-day window after deploy (the owner is not recording links) → retire through this ledger; stored links stay readable through `get_decisions`. |
| **2026-11-08** | **89 → 90** | **0** | **#5575 addition — `manage_training_phase`.** The #5574 ruling (owner, 2026-11-02; amends ADR-067) made the training phase computed: a weekly evaluator reads the charter's phase gates as met / not_met / unknown, writes a proposal when every gate of the next phase is met, and the phase changes at the next block start **unless the owner vetoes** — and an owner override stays available. Both are writes, so they need a door: ONE tool with three actions (`status` — the state, the pending proposal, the newest EVAL row with the one blocking gate, the transitions; `veto`; `override`, forward only — the phase never regresses) over the owner-only `training_constraints` `PHASE#` rows (docs/SCHEMA.md). **Ruling: a new tool, not a `view`.** The goal-weight gate reads the owner-only twin and the rows are Tier 2, so it must not ride `get_training` (analytics a narrative path reads); `get_may_tracker` is a read verb and the veto is a write. Counts MEASURED by `tests/mcp_registry_ast.registered_tool_names` on this lane: 89 before, 90 after. Band raised 89 → 90. Registry lines paid inside the #1665 ceiling (description + input table beside the tool in `mcp/tools_training_phase.py`). **Demote trigger:** no veto or override in the 12 months after the first proposal, and `status` uncalled in any 90-day window → fold `status` into `get_may_tracker` and retire the tool through this ledger.
| **2026-11-11** | **90 → 91** | **0** | **Addition — `get_advice_link_queue` (owner-approved coach accountability, 2026-11-12).** There are ~870 coach asks (`COMMITMENT#`) and no advice links, so every ask on the CR2 record pages reads "not recorded". `log_advice_link` stays the only writer and still requires Matthew's own words; this is the READ that makes the ask possible: the asks due in the last N days (default 14), most answerable first, each beside the decisions, owner notes and check-in answers in its window, plus Hevy / MacroFactor / Habitify activity labelled *context, not evidence*. Writes nothing, never names the `ADVICELINK#` family, never reads journal / State of Mind / video-diary data (Habitify through `common.activity_publication`; check-ins driven by a private or mixed source left out) — held by `tests/test_advice_queue.py` (with a must-fail control) and an extension of the AST sweep in `tests/test_advice_links_5612.py`. **Ruling: a new read tool, not a `view` on `get_decisions`** — it spans the coach partitions, his notes, check-ins and activity context, and must stay provably write-free beside the one writer. Counts MEASURED by `tests/mcp_registry_ast.registered_tool_names` on this lane: 90 before, 91 after. Band raised 90 → 91. Registry lines paid inside the #1665 ceiling (description + input table beside the tool; `get_decisions`' input table moved beside its tool). **Demote trigger:** zero invocations in any 90-day window after deploy → retire through this ledger. |
| **2026-11-16** | **91 → 92** | **0** | **#6087 addition — `log_challenge_checkin`.** Owner ruling 2026-11-16: a public interaction must never overwrite the canonical personal experiment record. The only writer of his challenge rows' `daily_checkins` was the anonymous `POST /api/challenge_checkin`, so his check-ins and a stranger's were the same write. That door now writes a separate reader partition and the Site API role lost its write grant on `USER#matthew#SOURCE#challenges`; his own check-in needed an owner-authenticated door. ONE write tool (`mcp/tools_challenges.py`), a same-date replace done as a `checkin_rev`-conditioned update (a concurrent write is retried on a fresh read, never lost), active challenges only, never a future day. **Ruling: an MCP tool, not a Site API owner-token route** — IAM cannot tell callers of one role apart, so only a door in a different Lambda lets the public role hold no write on the partition. Counts MEASURED by `tests/mcp_registry_ast.registered_tool_names` on this lane: 91 before, 92 after. Band raised 91 → 92. Registry lines paid inside the #1665 ceiling (description + input table beside the tool; `log_coach_checkin`'s input table moved beside its tool). **Demote trigger:** zero invocations in the 90 days after he next activates a challenge → retire through this ledger (the public door stays shut or reader-only either way). |
| **2026-11-22** | **92 → 93** | **0** | **#6158 addition — `manage_coach_recommendation`.** Owner ruling 2026-11-22 §1 (APPROVED FOR PILOT): ONE authoritative recommendation record — coach recommendation → his response → follow-up → recorded outcome. Two blind evaluations showed the coaches misstate his record because nothing records it: 45 decisions with no coach and no outcome, no advice link, no ask response. ONE tool with six actions (`record` — admitted only by the deterministic materiality rule; `respond` — accepted / declined / partially followed / deferred / still deciding, his explicit answer only, absence reads "not recorded"; `follow_up`; `outcome`, in the decision-outcome terms; `link_correction`; `list`) over a new owner-only `SOURCE#coach_recommendations` partition (docs/SCHEMA.md). **Ruling: a new tool, not an extension of `log_advice_link`** — an advice link must point at a coach row that already exists and lives in the publicly served decisions partition, and a chat recommendation has no such row; the record is private coaching, so it gets its own owner-only door and its own sole writer (`tests/test_recommendation_record_6158.py`). Counts MEASURED by `tests/mcp_registry_ast.registered_tool_names` on this lane: 92 before, 93 after. Band raised 92 → 93. Registry lines paid inside the #1665 ceiling (description + input table beside the tool in `mcp/tools_coach_recommendations.py`). **Demote trigger:** no `record` or `respond` in the 60 days after the two-week pilot starts → retire the tool through this ledger (the partition stays, owner-only). |
| **2026-11-22** | **94 → 95** | **0** | **#6208 addition — `manage_research_finding`.** Owner rulings 2026-11-22 (epic #6206): research findings had no home — no owner-only store with verified sources, dedupe or an append-only history, so a finding could not be traced to the recommendation or experiment it produced. ONE tool with seven actions (`record` — refused unless every source is verified, `strong` evidence rests on a full-text read, the risk tier and clinical review agree, and no live finding has the dedupe key; `add_source`; `set_state` — a tier-5 finding never reaches `approved_for_experiment`; `link` — a recommendation, an experiment, or a personal result copied from that experiment's analysis; `decide` — his words verbatim; `correct`; `list` — simulated rows only on request, overdue reviews flagged `stale`), not seven tools. Owner-only; the sole writer of `SOURCE#research_findings`; no network call in the Lambda (sources are verified on the laptop by `scripts/research_finding_verify.py`). No schedule, no ingestion, no coach prompt reads it. |
| **2026-11-26** | **95 → 96** | **0** | **#6292 addition — `manage_personal_hypothesis`.** Owner rulings 2026-11-26 (epic #6284): "Private, evidence-linked, revisable hypotheses I can inspect, confirm, correct or reject", held in the EXISTING findings partition ("do not create a redundant memory system"). ONE tool with nine actions — two direct reads (`list`, with a rejected hypothesis shown as rejected and the "propose retirement" flag; `get`, the history in plain language) and seven writes (`propose`, `add_evidence`, `note_conversation`, `owner_view` confirm/correct/reject/not_interested, `set_status`, `retire`, `reopen`), every write QUEUE-ONLY through the #6287 approval scope (a direct call writes nothing). **Ruling: a new tool, not more actions on `manage_research_finding`** — a finding is a direct owner write and a hypothesis never is; one tool whose every write needs the approval scope is one rule and one test, where a split tool would carry two write rules behind one name, and `manage_research_finding`'s description is already the longest in the registry. No literature source is required (findings keep that requirement). Counts MEASURED by `tests/mcp_registry_ast.registered_tool_names` on this lane: 95 before, 96 after. Band raised 95 → 96. Registry lines paid inside the #1665 ceiling (description + input table beside the tool). No schedule, no ingestion, no model call, no coach prompt reads it. **Demote trigger:** no approved `propose` in the 90 days after merge → retire the tool through this ledger (the rows stay, owner-only). |
| **2026-11-27** | **96 → 97** | **0** | **#6294 addition — `get_development_profile`.** Owner rulings 2026-11-26 (epic #6284): "A multidimensional personal-development profile that understands progress beyond physical fitness without inventing clinical scores." ONE read-only tool, no actions: nine life domains, each with a plain status (improving / steady / harder / mixed / not_enough_to_say), its basis (measured, counted from records, his own report, owner-confirmed records), the evidence items behind it, what was not observed, his last view of the line and the exact `log_coach_correction` call that records a disagreement. No overall score, level, percentage or ranking; missing evidence is never decline; a model's reading of his writing is never evidence; optional questionnaires deferred (an empty, named seam). **Ruling: a new tool, not a view on an existing one** — it reads across stores that a dozen existing read tools each cover one of (training, zone 2, weight, habits, experiments, decisions, recommendations, hypotheses, personal records, journal ratings, check-ins, corrections), and folding it into any one of them would give that tool a second, unrelated job; it writes nothing (`mcp/audit.py` classifies it a read). Counts MEASURED by `tests/mcp_registry_ast.registered_tool_names` on this lane: 96 before, 97 after. Band raised 96 → 97. Registry lines paid inside the #1665 ceiling (description + input table beside the tool). No schedule, no store, no model call, no site route, no coach prompt reads it. **Demote trigger:** no call in the 90 days after merge (the MCP audit trail) → retire the tool through this ledger. |
| **2026-11-30** | **97 → 98** | **0** | **#6484 addition — `manage_weekly_checkin`.** Owner design approval 2026-11-30 on #6014 (C1 YES, C2 YES, C3 AMENDED; ruling 7): ONE owner-only decision every Sunday morning that reads pace, steps, food, strength, recovery and body composition and proposes at most two lever changes for his yes or no; the titration step and the May tracker's lever asks fold into it. ONE tool with three actions — `read` (the stored check-in, his answer, the plan-card bullet), `preview` (computed live, writes nothing) and `answer` (his reply verbatim, recorded once as `DECISION#<sunday>`; each yes binds into next week, a no or no answer changes nothing). **Ruling: a new tool, not a `view`.** The record is owner-only and never published, and `answer` is a write, so it cannot ride `get_may_tracker` (a read verb) or `get_coach_session_packet` (the per-session packet, which carries the check-in's bullet read-only through the coach context). Counts MEASURED by `tests/mcp_registry_ast.registered_tool_names` on this lane: 97 before, 98 after. Band raised 97 → 98. Registry lines paid inside the #1665 ceiling (description + input table beside the tool in `mcp/tools_weekly_checkin.py`). **Demote trigger:** no `answer` in the 8 Sundays after the first stored check-in → retire `answer` and fold `read` into `get_may_tracker` through this ledger (the rows stay, owner-only). |
| **2026-12-11** | **98 → 99** | **0** | **#6473 addition — `log_tape_measurement`.** The tape-day prompt told the owner to "log it with your coach" but the only writer of `SOURCE#measurements` was the S3 CSV drop; chat had no door. ONE write tool that reuses the CSV writer's own field list, row parser, derived fields and phase stamp, merging per date and site (idempotent). No existing tool owns that partition; no read twin (`query_source`/the readers already serve it). Band raised 98 → 99. **Demote trigger:** zero invocations in any 90-day window spanning a tape-due date → retire it through this ledger; the CSV drop stays. |
| **2026-12-28** | **99 → 100** | **0** | **Addition — `manage_mobility`.** Plans and logs stretching sessions (owner-approved 2026-12-28): plan a session, log it from the timer page's code, read the history, keep the profile. ONE tool with four actions; no existing tool owns `SOURCE#mobility`, and keeping it off the strength tools is what keeps strength metrics untouched. |

---

## AUDITED_AT 2026-07-08 — the ER-04 prune (#395)

### Telemetry snapshot (the evidence every decision below cites)

- **Source:** CloudWatch metrics, namespace `LifePlatform/MCP`, metric `ToolInvocations`,
  dimension `ToolName` — emitted per dispatch by `mcp/handler.py::_emit_tool_metric` (EMF, COST-2).
- **Window:** 2026-06-08 → 2026-07-08 UTC (trailing 30 days), period=30d, statistic=Sum.
- **Account/region:** 205930651321 / us-west-2. Snapshot taken 2026-07-08.
- **Result:** 31 of 143 registered tools served at least one request. All 31 are kept —
  **no tool with a request in the window was removed.**

```json
{
 "window_utc": {
  "start": "2026-06-08",
  "end": "2026-07-08"
 },
 "namespace": "LifePlatform/MCP",
 "metric": "ToolInvocations",
 "tools_registered_at_snapshot": 143,
 "tools_invoked": 31,
 "invocations_by_tool": {
  "get_weight_loss_progress": 194,
  "get_sources": 102,
  "get_todoist_snapshot": 102,
  "manage_hevy_routine": 58,
  "get_workout_detail": 20,
  "get_readiness_score": 19,
  "get_workouts": 18,
  "get_coach_thread": 17,
  "get_mood": 13,
  "save_insight": 13,
  "get_deficit_sustainability": 12,
  "get_freshness_status": 12,
  "get_acwr_status": 11,
  "get_muscle_volume": 10,
  "get_nutrition": 10,
  "manage_reading": 10,
  "search_activities": 6,
  "get_daily_metrics": 3,
  "get_training": 3,
  "log_decision": 3,
  "get_coach_track_record": 2,
  "get_predictions": 2,
  "get_zone2_breakdown": 2,
  "create_experiment": 1,
  "find_days": 1,
  "get_constellation": 1,
  "get_intelligence_quality": 1,
  "get_reading_shelf": 1,
  "get_social_connection_trend": 1,
  "get_social_dashboard": 1,
  "list_experiments": 1
 }
}
```

Every registered tool NOT in the table above recorded **zero** invocations in the window
(no `ToolName` dimension value exists for it at all in the namespace).

### Keep set — 60 tools

**31 used in window (hard keep):**

`create_experiment`, `find_days`, `get_acwr_status`, `get_coach_thread`, `get_coach_track_record`, `get_constellation`, `get_daily_metrics`, `get_deficit_sustainability`, `get_freshness_status`, `get_intelligence_quality`, `get_mood`, `get_muscle_volume`, `get_nutrition`, `get_predictions`, `get_readiness_score`, `get_reading_shelf`, `get_social_connection_trend`, `get_social_dashboard`, `get_sources`, `get_todoist_snapshot`, `get_training`, `get_weight_loss_progress`, `get_workout_detail`, `get_workouts`, `get_zone2_breakdown`, `list_experiments`, `log_decision`, `manage_hevy_routine`, `manage_reading`, `save_insight`, `search_activities`

**29 kept-anyway (each with its reason):**

| Tool | Reason kept despite 0 invocations |
|---|---|
| `list_available_tools` | meta/plumbing — the tool-discovery surface itself |
| `get_date_range` | core data-access primitive — the only generic per-source time-series read |
| `get_daily_snapshot` | core data-access primitive — the only all-sources single-day read |
| `get_decisions` | read pair of used log_decision (decision-journal loop) |
| `update_decision_outcome` | lifecycle pair of used log_decision |
| `get_experiment_results` | lifecycle of used create_experiment/list_experiments (pre-registered experiment live) |
| `end_experiment` | lifecycle of used create_experiment |
| `get_insights` | read pair of used save_insight |
| `update_insight_outcome` | lifecycle pair of used save_insight |
| `evaluate_prediction` | lifecycle pair of used get_predictions (R21 prediction-integrity program active) |
| `write_platform_memory` | cross-session memory plumbing |
| `read_platform_memory` | cross-session memory plumbing |
| `list_memory_categories` | cross-session memory plumbing |
| `delete_platform_memory` | cross-session memory plumbing (hygiene path of the CRUD set) |
| `get_reading_recommendation` | ADR-097 Mind domain shipped 2026-06-30 — window under-covers (8 of 30 days) |
| `get_reading_profile` | ADR-097 shipped 2026-06-30 — window under-covers |
| `get_reading_history` | ADR-097 shipped 2026-06-30 — window under-covers |
| `get_due_recalls` | ADR-097 recall loop — shipped 2026-06-30, window under-covers |
| `get_reading_track_record` | ADR-097 shipped 2026-06-30 — window under-covers |
| `create_todoist_task` | write path beside heavily-used get_todoist_snapshot (102 invocations) |
| `update_todoist_task` | write path beside used get_todoist_snapshot |
| `close_todoist_task` | write path beside used get_todoist_snapshot |
| `get_exercise_notes` | shipped 2026-06-21 (window under-covers) — designed as standard pre-flight pull beside used hevy tools |
| `get_benchmark` | BENCH-1/ADR-089 (2026-06-19) — episodic by design; also gates via internal metabolic-adaptation signal |
| `manage_sick_days` | episodic write — the sole sick-day logging path; 30d without illness is expected, not evidence of death |
| `get_labs` | labs are quarterly-episodic; no lab draw fell inside the window |
| `get_cgm` | CGM sensor is worn episodically; sole CGM read surface |
| `get_field_notes` | field-notes program live; #533 interaction write-back shipped 2026-07-05 — window under-covers |
| `log_field_note_response` | #533 field-note→coach write-back shipped 2026-07-05 — the write path of a 3-day-old live program |

### Batch 1 — the 64-entry KNOWN_ORPHANS allowlist resolved (allowlist now EMPTY)

**22 renamed to underscore-named view implementations** (live code behind a
registered dispatcher; the `tool_` prefix now unambiguously means MCP-callable):

| Was | Now | Why it lives |
|---|---|---|
| `tool_get_cgm_dashboard` | `_get_cgm_dashboard` | view of kept get_cgm |
| `tool_get_fasting_glucose_validation` | `_get_fasting_glucose_validation` | view of kept get_cgm |
| `tool_get_daily_summary` | `_get_daily_summary` | view of kept get_daily_snapshot |
| `tool_get_latest` | `_get_latest` | view of kept get_daily_snapshot |
| `tool_get_lab_results` | `_get_lab_results` | view of kept get_labs |
| `tool_get_lab_trends` | `_get_lab_trends` | view of kept get_labs |
| `tool_get_out_of_range_history` | `_get_out_of_range_history` | view of kept get_labs |
| `tool_get_nutrition_summary` | `_get_nutrition_summary` | view of kept get_nutrition (USED) |
| `tool_get_macro_targets` | `_get_macro_targets` | view of kept get_nutrition (USED) |
| `tool_get_meal_timing` | `_get_meal_timing` | view of kept get_nutrition (USED) |
| `tool_get_micronutrient_report` | `_get_micronutrient_report` | view of kept get_nutrition (USED) |
| `tool_get_training_load` | `_get_training_load` | view of kept get_training (USED); also called by get_readiness_score (USED) |
| `tool_get_training_periodization` | `_get_training_periodization` | view of kept get_training (USED) |
| `tool_get_training_recommendation` | `_get_training_recommendation` | view of kept get_training (USED) |
| `tool_get_mood_trend` | `_get_mood_trend` | view of kept get_mood (USED) |
| `tool_get_state_of_mind_trend` | `_get_state_of_mind_trend` | view of kept get_mood (USED) |
| `tool_get_sick_days` | `_get_sick_days` | view of kept manage_sick_days |
| `tool_log_sick_day` | `_log_sick_day` | view of kept manage_sick_days |
| `tool_clear_sick_day` | `_clear_sick_day` | view of kept manage_sick_days |
| `tool_get_movement_score` | `_get_movement_score` | view of kept get_daily_metrics (USED) |
| `tool_get_energy_expenditure` | `_get_energy_expenditure` | view of kept get_daily_metrics (USED) |
| `tool_get_hydration_score` | `_get_hydration_score` | view of kept get_daily_metrics (USED) |

**42 deleted** (defined, never registered, unreachable from any kept tool;
cited telemetry: their would-be dispatchers also recorded 0 invocations):

`tool_get_aggregated_summary`, `tool_get_alcohol_sleep_correlation`, `tool_get_blood_pressure_correlation`, `tool_get_body_composition_snapshot`, `tool_get_caffeine_sleep_correlation`, `tool_get_character_sheet`, `tool_get_day_type_analysis`, `tool_get_energy_balance`, `tool_get_exercise_sleep_correlation`, `tool_get_exercise_variety`, `tool_get_exposure_correlation`, `tool_get_exposure_log`, `tool_get_gait_analysis`, `tool_get_glucose_exercise_correlation`, `tool_get_glucose_sleep_correlation`, `tool_get_group_trends`, `tool_get_habit_adherence`, `tool_get_habit_dashboard`, `tool_get_habit_health_correlations`, `tool_get_habit_stacks`, `tool_get_habit_streaks`, `tool_get_health_dashboard`, `tool_get_health_risk_profile`, `tool_get_health_trajectory`, `tool_get_journal_correlations`, `tool_get_keystone_habits`, `tool_get_level_history`, `tool_get_meditation_correlation`, `tool_get_next_lab_priorities`, `tool_get_non_scale_victories`, `tool_get_nutrition_biometrics_correlation`, `tool_get_personal_records`, `tool_get_pillar_detail`, `tool_get_ruck_log`, `tool_get_seasonal_patterns`, `tool_get_social_isolation_risk`, `tool_get_supplement_correlation`, `tool_get_weather_correlation`, `tool_log_exposure`, `tool_log_ruck`, `tool_remove_board_member`, `tool_update_board_member`

Also deleted, same rationale (imported by the registry but never registered, so they never
appeared on the orphan list): `tool_get_habit_tier_report`, `tool_get_strength_progress`,
`tool_get_strength_prs`, `tool_get_strength_standards`.

### Batch 2 — 83 registered-but-unused tools removed (0 invocations in window, each)

`activate_challenge`, `annotate_discovery`, `capture_baseline`, `checkin_challenge`, `compare_habit_periods`, `compare_periods`, `complete_action`, `complete_challenge`, `create_challenge`, `create_protocol`, `delete_todoist_task`, `get_adaptive_mode`, `get_allergies`, `get_autonomic_balance`, `get_blood_pressure_dashboard`, `get_board_of_directors`, `get_body_composition_trend`, `get_centenarian_benchmarks`, `get_character`, `get_coach_disagreements`, `get_coaching_summary`, `get_cross_source_correlation`, `get_decision_fatigue_signal`, `get_device_agreement`, `get_discovery_annotations`, `get_essential_seven`, `get_exercise_efficiency_trend`, `get_exercise_history`, `get_field_stats`, `get_food_delivery`, `get_food_log`, `get_garmin_summary`, `get_genome_insights`, `get_glucose_meal_response`, `get_habit_registry`, `get_habits`, `get_health`, `get_hr_recovery_trend`, `get_hypotheses`, `get_jet_lag_recovery`, `get_journal_entries`, `get_journal_insights`, `get_journal_sentiment_trajectory`, `get_lab_deltas`, `get_lactate_threshold_estimate`, `get_life_events`, `get_longitudinal_summary`, `get_measurement_trends`, `get_measurements`, `get_metabolic_adaptation`, `get_project_activity`, `get_rewards`, `get_sleep_analysis`, `get_strength`, `get_supplement_log`, `get_task_completion_trend`, `get_temptation_trend`, `get_todoist_projects`, `get_travel_log`, `get_vacation_fund`, `get_vice_streak_history`, `get_vice_streaks`, `get_weekly_summary`, `get_workout_frequency`, `get_workout_source_status`, `list_actions`, `list_challenges`, `list_protocols`, `list_todoist_tasks`, `log_interaction`, `log_ledger_entry`, `log_life_event`, `log_supplement`, `log_temptation`, `log_travel`, `manage_meals`, `retire_protocol`, `search_biomarker`, `search_journal`, `set_reward`, `update_character_config`, `update_hypothesis_outcome`, `update_protocol`

Function bodies were deleted with the registrations. Ten modules emptied entirely and were
removed: `tools_adaptive`, `tools_board`, `tools_challenges`, `tools_character`,
`tools_food_delivery`, `tools_habits`, `tools_hypotheses`, `tools_measurements`,
`tools_protocols`, `tools_vacation`; plus `tools_meals` and `tools_sleep`.

Notes:
- `get_metabolic_adaptation` was removed as a tool but its implementation survives as
  `tools_nutrition._get_metabolic_adaptation` — kept `get_benchmark` consults it as a gate signal.
- `mcp/warmer.py` was trimmed to the surviving surface (training views + CGM dashboard).
- `delete_todoist_task` and `log_supplement` were removed from `_RATE_LIMITED_TOOLS` in
  `mcp/handler.py` (their tools no longer exist).
- Tests covering deleted tools went with them (`test_training_trend_regression.py`,
  trimmed sections of `test_business_logic.py`, `test_journal_signal_wiring.py`,
  `test_todoist_filters.py`, `test_health_window_guards.py`). `test_di1_movement_integrity.py`
  survives against the renamed `_get_movement_score` view.

### Judgment risks flagged (reversal is one `git revert` + re-register away)

- `get_sleep_analysis` removed — sleep is a core domain, but the tool logged 0 invocations in a
  fully-covered window; sleep questions are served by `get_daily_metrics`, `get_readiness_score`,
  and `get_date_range(source=whoop|eightsleep)`.
- `get_character`, `get_board_of_directors`, challenges, hypotheses, protocols: all site/email-served
  features whose MCP read surfaces went unused; engine and site are untouched.

## AUDITED_AT 2026-09-13 — the restoration (#3766)

### What came back, and why a removal ledger now records an un-removal

`get_exercise_history` — every logged set for one movement across all time (date, load,
reps, RPE, the note written on it, PR chronology, estimated-1RM trend).

It was removed by #395 with the honest justification of the time: zero recorded uses in
the 30-day telemetry window. The #3668 correction below had already found the flaw in that
evidence base — the window was a period when the platform was being BUILT, not used — and
this is the first case where the cost of a removal made on it is measurable.

**The measurable cost.** 2026-09-13, a live coaching session. The coach was asked to
program Leg Extension (Machine). The only exercise-level tool left in the registry read the
DERIVED note-signal layer, which had been dark since it shipped (#3768). It returned
`sessions_with_notes: 0, timeline: []` — a clean, confident zero. The coach reported "no
history" and programmed the movement with no load. The raw partition held **twelve**
sessions for that template since 2024-01-13, with working sets to 104 kg × 5.

Three surfaces had gone on naming the deleted tool for eight weeks:
`docs/coaching/COACH_SESSION.md`, `docs/SCHEMA.md`, and — worst — the live description of
`get_exercise_notes`, which called it "a standard pre-flight pull". A shipped tool pointed
at a tool that did not exist.

**What changed on the way back in.** Two things, both from the incident:
- it accepts an exact Hevy `template_id` as well as a fuzzy name (a template id is not a
  substring of any name, so name-matching alone could never find it);
- every set carries `rpe`, and the exercise's `note_raw` travels with its sets, so "how
  heavy" and "how hard" arrive together.

**The ratchet this adds.** `tests/test_exercise_history_and_layer_status_3766_3767.py`
asserts that no live tool description names anything in this ledger's REMOVED set. Written
for this one instance, it immediately found three more live specimens — `create_todoist_task`
citing `get_todoist_projects`, and two `task_id` fields citing `list_todoist_tasks` — all
pruned by #395, all fixed in the same PR. Guard the set, not the instance.


## AUDITED_AT 2026-09-06 — the addition (#3668), and a correction to the evidence base

### The addition

Five tools, 76 → 81. The gap they close was measured by diffing the SERVED surface against
the TOOL surface:

```
site API endpoints                                    134
MCP tools (before)                                     76
endpoints with no name-overlapping tool                85
  minus reader-only surfaces                           26
OWNER-RELEVANT ENDPOINTS WITH NO MCP TOOL              59
```

Name-overlap is a weak proxy and 59 is a floor, not a precise count. The clustering was the
signal: habits, receipts and pre-registered hypotheses — three of the things the platform is
*for* — had no owner-facing read path at all.

**59 endpoints did NOT become 59 tools, and that is the whole design.** The #395 prune took the
registry 143 → 60 *because* an oversized tool list degrades selection; rebuilding toward 135
would have re-created the exact problem that prune solved. Instead:

| tool | role |
|---|---|
| `describe_platform_surfaces` | the index — every surface, its question, its params, and **the rule it applies** |
| `get_platform_surface` | the waiter — fetches any indexed surface, read-only, rule attached to every response |
| `get_experiment_cycle` | hot path: the cycle number, returned from `experiment_stamp()` and never re-derived |
| `get_habit_completion` | hot path: completion + streaks, with the date rule that produced them |
| `get_platform_cost` | hot path: the budget envelope + the AI inference receipt |

The index is **derived** from `site_api_lambda`'s route tables via
`deploy/endpoint_registry.discover_endpoint_records` — the same AST walk `sync_doc_metadata`
and the schema-completeness gate already share (#1436). It is not a list anyone maintains: a
route that ships tomorrow is in the index tomorrow, unannotated but reachable, and
`tests/test_mcp_surface_index_3668.py` plants a route into the source to prove it.

Reader-only surfaces are excluded by a registry (`READER_ONLY_SURFACES`) whose every entry
carries a written reason; **write endpoints are excluded by derivation** (POST-only), never by
listing. Payloads pass through `privacy.field_tiers.strip_map()` — the same declaration
`mcp/tools_data.py` reads, not a second copy of the ruling (#2803/#2809).

### The correction: build-period telemetry is not demand evidence for a use period

The #395 prune cited 30 days of `LifePlatform/MCP ToolInvocations` ending 2026-07-08. **That
decision stands.** What does not stand is reusing that telemetry — or any telemetry of the same
shape — as evidence for the *next* expand-or-prune decision.

Measured against the cycle registry, the window covered cycle 3 (6 days) and cycle 4 (28 days).
Cycle 4 is the second-longest of seventeen, so window LENGTH was not the defect. The population
was:

```
median cycle length            5 days
cycles lasting <= 2 days       8 of 17
cycles exceeding 15 days       2 of 17   (cycle 1: 61d, cycle 4: 28d)
```

**Absence of invocation is not evidence a tool is unwanted.** It is equally consistent with the
tool being unfindable, or with the owner never reaching the stage of a cycle where it applies.
Pruning on absence assumes the opportunity existed and was declined. Across seventeen cycles
averaging five days — in a period the owner describes as *building* the platform rather than
using it — most surfaces never had the chance. That is a measurement defect of the same class as
the rest of this backlog: **an instrument that cannot distinguish "no" from "never asked."**

`ToolInvocations` measures what was USED. It is structurally silent on what was WANTED, and the
cycle-number question that opened #3668 is the proof: it was asked, nothing answered it, and the
platform never learned it had been asked.

### The successor instrument

**The miss log** (`mcp/miss_log.py`), one JSON object per unanswerable request under
`s3://matthew-life-platform/mcp-audit/misses/YYYY/MM/DD/`. It records the surface asked for, the
caller's own phrasing, the reason nothing matched, and the near-miss names — inverting the
ratchet from *what was used* to *what was wanted*. It rides inside the existing `mcp-audit/`
prefix on purpose: the MCP role already holds `s3:PutObject` (and only PutObject) there, and
`deploy/bucket_policy.json` already denies `DeleteObject` on it, so the log is append-only and
delete-protected on day one. Fail-open by contract — a miss log that can break a tool call would
turn "I could not answer that" into "the platform is down".

**The next removal decision cites the miss log alongside the invocation telemetry, or it is not
evidence-based.** The owner began sustained conversational use in September 2026; that is the
first population for which usage data means anything.

## How to remove a tool after this record

1. Snapshot the trailing-30d `LifePlatform/MCP` ToolInvocations telemetry (as above).
2. Snapshot the miss log for the same window (`aws s3 ls --recursive s3://matthew-life-platform/mcp-audit/misses/`)
   — a tool with zero invocations and repeated misses naming it is WANTED, not dead (2026-09-06, #3668).
3. State explicitly what the window's cycle population was, and whether the tool had the
   opportunity to be reached in it. "No invocations" is not "declined" (see the correction above).
4. Add a dated `AUDITED_AT` section here: both telemetries, the removal list, each keep-anyway reason.
5. Delete registrations AND function bodies; keep `tests/test_mcp_orphan_tools.py` at zero orphans.
6. Update `EXPECTED_MIN/MAX_TOOLS` consciously and run `deploy/sync_doc_metadata.py --apply`.

