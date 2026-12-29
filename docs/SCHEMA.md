# Life Platform — Schema & Data Dictionary

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-12-13

**Table:** `life-platform` (us-west-2)
**Design:** Single-table with composite keys (no GSIs by default — ADR-005; reading domain adds GSI1 sparse due-date index + GSI2 overview index per ADR-097)
**Last updated:** 2026-12-29 (v8.6.0 — 101 MCP tools, 20 data sources, 108 Lambdas, 12 cached tools)

> Consolidated from SCHEMA.md + DATA_DICTIONARY.md (v3.7.32). For metric descriptions and feature guide, see PLATFORM_GUIDE.md.

---

## Source-of-Truth (SOT) Domains

Each health domain has exactly one authoritative source. When multiple devices measure the same thing, only the SOT source is used for scoring, grading, and coaching. The SOT mapping lives in the user profile and can be changed without code deploys.

| Domain | SOT Source | Why This Source |
|--------|-----------|-------------------|
| **Cardio** | Strava | GPS accuracy, activity classification |
| **Strength** | Hevy / MacroFactor Workouts | Set-level granularity (weight × reps × RIR) |
| **Physiology** (HRV, RHR, recovery) | Whoop | Clinical-grade sensor, worn 24/7 |
| **Nutrition** | MacroFactor | User-logged meals with per-food granularity |
| **Sleep Duration & Staging** | Whoop | Captures all sleep regardless of location (v2.55.0) |
| **Sleep Environment** | Eight Sleep | Pod sensor (pressure + temperature), unique to bed |
| **Body** (weight, body fat) | Withings | Smart scale, daily weigh-in |
| **Steps** | Whoop (`step_count`), else Apple Health | The read-side `METRIC_TRUTH` steps facet in `source_registry.py` (#4644 Q4); a day's figure, winner and losers come from `training.steps_resolver` (#5081) |
| **Tasks** | Todoist | Primary task manager |
| **Habits** | Habitify | Active tracking app |
| **Stress** | Garmin | Epix Gen 2 all-day HRV-derived stress score |
| **Body Battery** | Garmin | Proprietary Garmin metric |
| **Gait** | Apple Health | Apple Watch accelerometer via HAE webhook |
| **Energy Expenditure** | Apple Health | Apple Watch active + basal calories (real measurement) |
| **CGM** | Apple Health | Dexcom Stelo → HealthKit → webhook |
| **Caffeine** | Apple Health | Caffeine tracking app → HealthKit → webhook |
| **Water** | Apple Health | Water tracking app → HealthKit → webhook |
| **Journal** | Notion | Structured journal templates with AI enrichment |
| **Supplements** | Supplements (MCP) | Manual logging via `log_supplement` MCP tool |
| **Weather** | Weather (Open-Meteo) | Automated Lambda sync + on-demand MCP fetch |
| **State of Mind** | State of Mind (How We Feel) | Via Apple HealthKit → HAE webhook |

---

## Metric Overlap Map

Where multiple sources measure the same thing:

| Metric | SOT | Also Available From | Resolution |
|--------|-----|-------------------|------------|
| **HRV** | Whoop | Garmin (`hrv_last_night`), Eight Sleep (`hrv`), Apple Health (`hrv_sdnn_apple`) | Whoop for coaching; `get_device_agreement` cross-validates |
| **Resting Heart Rate** | Whoop | Garmin, Eight Sleep, Apple Health | Same cross-validation pattern |
| **Sleep Duration** | Whoop | Eight Sleep, Garmin, Apple Watch (`sleep_total_hours_apple`, #4971) | Whoop captures couch/travel sleep; the Apple night is stored beside it and read by no resolver (owner 2026-10-17 "keep both") |
| **Sleep Staging** | Whoop | Eight Sleep, Apple Watch (`sleep_*_min_apple`, #4971) | Whoop hours → pct via `normalize_whoop_sleep()` |
| **Steps** | Apple Health's Pacific-day `steps_pacific_day` from the first full day the watch was worn, 2026-10-18 (#6432, owner 2026-11-29); Whoop before it | Whoop after the switch; before it Apple Health (`steps`, the #4628 delivered-readings sum); Garmin (paused; 1,000 floor), Strava walks (a DERIVED estimate only) | **#6432 (owner 2026-11-29) supersedes the Whoop-first ruling from 2026-10-18 onward:** from that day Apple Health's Pacific-day total answers first and Whoop is the fallback; before it the earlier rule stands unchanged. **#5081:** one source per day, never a sum or a max — the first of `METRIC_TRUTH["steps"]`'s fallback order for the day's period with a positive count (`common.metric_truth.resolve_steps`; for days before 2026-10-18, owner #4644 Q4 "yes — Whoop when both devices have a count", now superseded from 2026-10-18). The day packet every training consumer reads is `training.steps_resolver.resolve_daily_steps` / `steps_range`: `{steps, winner, candidates, losers, degraded}` — `degraded` is `no_source` (steps null, never 0, ADR-104), `fallback` (the truth source had no count) or `partial_day` (the winning Whoop cycle is still open, #5002). A Strava walk is reported under `derived.strava_walks` (walking minutes × an assumed cadence, `measured: false`) and never merged — its steps are already in the wrist count. The Apple Watch's steps arrive through Apple Health, which is the truth source from 2026-10-18 (#6432). Computed on read; nothing stored. History (superseded): Apple was preferred under DI-1.4 with the Garmin "phantom 298" partial-sync guard — that guard survives as Garmin's `min_by_source` floor. A step count never, on its own, drives a sedentary/under-training verdict (Hevy-join, DI-1.2). `get_daily_metrics(view="movement")` carries `step_data_complete`/`step_coverage_pct`/`step_incomplete_dates` — the apple_health envelope can read "fresh" while the step field itself is missing for a day. |
| **Active Calories** | Apple Health | Garmin | Apple for TDEE; Garmin retained for training metrics |
| **Body Composition** | Withings (daily) | DEXA (semi-annual) | Withings for trending; DEXA for absolute accuracy |

### Three-Tier Source Filtering (HAE Webhook)

| Tier | Behavior | Metrics |
|------|----------|---------|
| **Tier 1** (Apple-exclusive) | All readings ingested | Steps, active/basal calories, gait, flights, water, caffeine, body mass (`weight_lbs` fallback, v1.4.2 — Withings API has sync delays) |
| **Tier 2** (Cross-device) | Filtered to Apple Watch only, `_apple` suffix | HR, RHR, HRV, respiratory rate, SpO2 |
| **Tier 3** (Skip) | Blocked at ingestion | Nutrition (MacroFactor SOT), sleep analysis from Whoop / Eight Sleep (their own pipelines are SOT — Apple's own night is stored since #4971, see "Apple sleep fields"), body fat % (`body_fat_percentage` — Withings SOT) |

---

## Known Data Gaps

| Gap | Period | Impact |
|-----|--------|--------|
| Habit tracking | 2025-11-10 → 2026-02-22 | No habit data. No fix possible. |
| Garmin | 2026-01-19 → 2026-02-23 | App sync issue. Backfilled from Feb 23 forward. |
| MacroFactor | Before 2026-02-22 | Mock data only; real import pending. |
| CGM | 2025-01-25 → 2026-02-24 | Dexcom gap. CGM data: Sep 2024–Jan 2025 + Feb 2026 onward. |
| Journal | Before 2026-02-24 | Notion system created Feb 24. No prior subjective data. |
| State of Mind | Before 2026-02-27 | How We Feel integration added v2.41.0. |
| Supplements | Before 2026-02-26 | Manual MCP logging started v2.36.0. |

---

## Upstream Edits and Deletes — What Reaches the Store (#4638)

**The rule: the store keeps what it first saw, unless a named re-fetch window or reconcile reaches back.** An edit or delete Matthew makes in a vendor's app propagates only through the paths below. Nothing else re-reads the vendor, and no source writes a vendor-side delete into the store except where a row says so. Verified 2026-10-27 against the code and each registry entry's `upstream_changes` facet (`lambdas/ingestion/source_registry.py`; the `UPSTREAM_CHANGES_REQUIRED` set). Owner ruling 2026-10-28 (#4638, option B): document, then fold into the epic row on #4625; reopen it if a stale vendor edit ever produces a wrong served number.

**Polled and uploaded sources (the facet is stated on the registry entry; `tests/test_upstream_changes_4638.py` pins it, and `tests/test_schema_upstream_changes_4638.py` pins this table to it).**

| Source | Edit in the app | Delete in the app | Window | Standing |
|--------|-----------------|-------------------|--------|----------|
| `hevy` | `any_age` | `any_age` | none (events feed) | stated_default |
| `strava` | `inside_window` | `inside_window` | 3 days | stated_default |
| `whoop` | `inside_window` | `inside_window` | 2 days | stated_default |
| `macrofactor` | `inside_window` | `inside_window` | 7 days | stated_default |
| `withings` | `inside_window` | `not_propagated` | 1 day | stated_default |
| `apple_health` | `not_propagated` | `not_propagated` | none | accepted |

`any_age` = reaches the store however old. `inside_window` = reaches the store only while the day is inside the source's re-fetch window of that many days. `not_propagated` = the store keeps what it first saw. `accepted` = ruled by the owner; `stated_default` = the current behaviour, written down so it is never unstated.

- **Hevy** — the only source that propagates at any age. Its events feed reports updated and deleted workouts whenever they happen; a delete is tombstoned (#475), not removed.
- **Strava** — the daily ingest re-fetches the trailing 3 days (`refresh_trailing_days=3`) as a full replace of each day, so an edit, a rename or a partial delete inside 3 days lands. An edit or a partial delete **older than 3 days is never written**, with one exception: since #5753 every ingest run lists the vendor's trailing 30 days by start time (`LATE_ENTRY_WINDOW_DAYS`) and, for any vendor id the store lacks (an activity entered late for an older day), re-fetches that activity's start day through the same full replace (at most 5 days a run, `LATE_ENTRY_MAX_DAYS_PER_RUN`) — so that day's other edits land with it. Strava cannot be asked by upload time, so this is a stateless id diff, not a cursor; it writes no new key. The daily store-to-vendor reconcile (#4638) compares the vendor's trailing 14 days with the store (10:20 Pacific) and **reports** the difference in the `[RECONCILE]` log and the run report (the `StoreOnlyActivityCount` / `ChangedActivityCount` metrics were retired by #5888; `EmptiedDayCount{Source=strava}` remains); it writes only one case: a day whose activities are **all** gone from Strava becomes an explicit empty, tombstoned day (anywhere inside the 14-day window except its first and last day, at most 3 days per run, and never when the vendor list comes back wholly empty). Live proof: the 2026-10-21 reconcile logged "every stored activity is gone from Strava — wrote the empty day", `EmptiedDayCount` 1. An old rename or sport-type edit has no live proof: the owner deferred the vendor-side test (2026-10-26), so that leg is code-only. Since #5669 the empty day keeps what it superseded: the day's stored activities ride along verbatim under `emptied_activities` (never under `activities`, so nothing counts them), and readers drop tombstoned rows as before.
- **Whoop** — the ingest re-fetches the trailing 2 days (`refresh_trailing_days=2`); an edit inside it overwrites the stored record by id, an older one is never re-fetched. The daily reconcile (11:20 Pacific) reports stored workout ids Whoop no longer lists and changed sport or start/end (in the `[RECONCILE]` log and the run report; the `StoreOnlyActivityCount` / `ChangedActivityCount` metrics were retired by #5888). A day whose workouts are **all** gone is replaced by tombstones (the day's recovery and sleep row is never touched; today is never emptied). A **partial** delete is reported but the stored row stays (stated here as the current behaviour; Whoop's own webhooks for update and delete exist and are unused). Live: the 2026-10-23 reconcile reported one stored workout gone and three changed. Since #5669 each tombstone keeps the stored workout row it replaced, verbatim, under `emptied_record` (the reconcile reads stored workout rows whole, not projected).
- **MacroFactor** — arrives through the Dropbox CSV export, so propagation is whatever a diary upload carries: every upload re-writes each day it holds, which makes an edit land while the day is in the rolling 7-day export. On a diary import the file's date range is authoritative: a stored day strictly inside it with no rows becomes an explicit empty, tombstoned record. A day older than the export window never changes. Proof is the unit test plus one read-only run against a real export (2026-10-10); no live emptied day has been observed.
- **Withings** — today is re-fetched on every run, so a same-day weigh-in edit lands; past days are fetched only to fill a gap. A measurement deleted in the app is never removed from the store.
- **Apple Health** (Health Auto Export push) — **accepted by the owner 2026-10-11**: the export is push-only and a rebuild cannot fetch what was never re-sent. A corrected amount is ignored and a deleted reading stays counted: per-reading maps never overwrite an existing timestamp, workouts dedup on id (id-less ones are dropped) and additive totals can only rise. The rebuild-a-day hook (`merge_day_to_dynamo(monotonic_guard=False)`) has no caller outside tests, and a test fails the moment one appears.

**The other registry sources** (owned elsewhere or without a vendor-side copy to drift from).

| Source | What an upstream change does |
|--------|------------------------------|
| `habitify` | Today and the trailing 1 day are re-fetched every run with an upgrade-only merge, so a tick made late reaches the store but an **un-tick does not withdraw a stored completion**; only an explicit correction run (`{"date_override": "YYYY-MM-DD", "correction": true}`) may, and it leaves a `corrections` audit trail (#4632; the rule is #4644 Q27, held for the owner). The supplement bridge then follows the stored day. |
| `supplements` | Follows the stored `habitify` day, not the vendor: the bridge re-derives its own entries from that day each run and retracts one no longer on it (#4632), so it inherits the `habitify` row. Entries logged by hand (`log_supplement`) have no upstream and are kept. |
| `notion` | A page edited inside the 2-day window re-ingests (the query ORs the `last_edited_time` window). A stored row is removed only on proof: the date was re-queried whole and Notion no longer returns its page (#4631). A page deleted outside the window is not looked for, so its row stays. |
| `eightsleep` | Today is re-fetched each run and gaps inside the 7-day lookback are filled; a past night is never re-fetched and a deleted session is never removed. |
| `todoist` | Gap fill only (7-day lookback, no refresh of a day already stored): a task changed after its day was first stored is not re-read. |
| `weather` | Today is re-fetched until its aggregates settle; a past day keeps its first-stored values. |
| `dropbox` | Transport for the MacroFactor CSV, not a store of its own: what it delivers is governed by the `macrofactor` row above. |
| `labs`, `dexa`, `measurements`, `progress_photos`, `food_delivery`, `x`, `instagram`, `tiktok` | No upstream to follow. The store holds the only copy, entered or uploaded by hand; a correction is a new write through the same path. |
| `garmin`, `youtube`, `bluesky`, `mastodon` | Paused. Nothing is polled, so nothing propagates; history is kept as stored. |

**Forcing a stale day to refresh.** The framework sources (`strava`, `whoop`, `withings`, `eightsleep`, `todoist`, `weather`, `habitify`) accept `{"date_override": "YYYY-MM-DD"}` and re-fetch that one day through their normal write path; for Strava this is a full replace of the day. It is an AWS invoke, so only the owner or the driver runs it, and Strava's token refresh rotates the stored secret. It was **not exercised** for #4638. It does not make a stored Hevy, Apple Health or MacroFactor day any more current than the table above says.

---

## Key Structure

| Attribute | Description |
|-----------|-------------|
| `pk` | Partition key — identifies the entity type and owner |
| `sk` | Sort key — enables range queries and versioning |

### Partition Key Patterns

| Entity | pk format | Example |
|--------|-----------|---------|
| Health source data | `USER#matthew#SOURCE#<source>` | `USER#matthew#SOURCE#whoop` |
| User profile | `USER#matthew` | `USER#matthew` |
| Reading — book catalog (ADR-097) | `BOOK#<bookId>` | `BOOK#9b1f…` |
| Reading — relationship / notes / recall | `READING#<bookId>` | `READING#9b1f…` |
| Reading — recommendation track record | `READING#REC` | `READING#REC` |
| Reading — calibration profile | `READING#PROFILE` | `READING#PROFILE` |
| Reading — Constellation idea (Phase E) | `READING#IDEA#<ideaId>` | `READING#IDEA#entropy` |

### Sort Key Patterns

| Entity | sk format | Example |
|--------|-----------|---------|
| Daily record | `DATE#YYYY-MM-DD` | `DATE#2026-02-22` |
| Whoop workout | `DATE#YYYY-MM-DD#WORKOUT#<id>` | `DATE#2026-03-29#WORKOUT#12345` |
| Hevy workout | `DATE#YYYY-MM-DD#WORKOUT#<id>` | `DATE#2026-05-25#WORKOUT#a1b2c3d4-…` |
| Hevy delete tombstone | `DELETE#WORKOUT#<id>` | `DELETE#WORKOUT#a1b2c3d4-…` |
| Lab provider metadata | `PROVIDER#<provider>#<period>` | `PROVIDER#function_health#2025-spring` |
| User profile | `PROFILE#v1` | `PROFILE#v1` |

**Which calendar is `YYYY-MM-DD`?** Not a formality — a `DATE#` key names a DAY, and any
consumer that AGES one has to anchor it in the calendar that named it or be wrong by
exactly the Pacific offset (7h PDT / 8h PST), silently. The answer per source is the
`day_key_frame` facet in `lambdas/ingestion/source_registry.py`, read through
`day_key_frame_for()` — **never** hardcoded at a call site. The default is **Pacific** (the
SIMP-2 framework stamps `pacific_today()`); as of 2026-09-19 the non-default members are
**`apple_health`** (UTC — `parse_date_str` converts the reading's offset-aware stamp to UTC
before taking the day, TD-19 Phase 2) and **`whoop`** (UTC — `fetch_day` turns each Pacific
date *label* into a UTC *window*, so the key names the UTC day; measured 2,249/2,249
straddling rows, #3677/#3913). Both carry a `day_key_frame_consequence` stating what the
frame costs a reader; `docs/audits/TD-19_DATE_PARTITION_AUDIT.md` carries the rulings and
the consumer sweeps.

---

## Key-Family Catalog

Every pk/sk family in the `life-platform` table, derived from code (writers = `put_item`/`update_item` call sites) and cross-checked against the ADR-077 phase registry (`lambdas/experiment/phase_taxonomy.py`). **Live?** = verified 2026-07-10 with a read-only `Query(Limit=1)`; "empty" = the query succeeded but the partition has no rows yet; "n/v" = pk contains a generated id, so existence is code-defined, not verified live. Every family below classifies via `phase_taxonomy.classify()` without raising (registry gap closed by #930/#951 — see "Registry coverage" below).

### The `USER#matthew#SOURCE#<source>` backbone

| family (pk / sk) | what it holds | writer | readers | phase class | live? |
|---|---|---|---|---|---|
| `…SOURCE#{whoop, withings, strava, garmin, apple_health, eightsleep, habitify, todoist, weather, macrofactor, macrofactor_workouts, hevy, notion}` / `DATE#<d>` (+ `DATE#<d>#WORKOUT#<id>` sub-items, `DELETE#WORKOUT#<id>` tombstones, `DATE#<d>#journal#<template>` for notion) | ingested device/app metrics | `lambdas/ingestion/*_lambda.py` (per source) | `mcp/tools_*`, `lambdas/web/site_api_*`, compute lambdas | raw_timeseries | ✓ (whoop, hevy sampled) |
| `…SOURCE#youtube` / `DATE#<d>#<post_id>` | **inbound-social foundation (#1669/#1670, epic #1668)** — Matthew's own posts, many-per-day (`#<post_id>` suffix); each row stamps `channel` + `origin` (`human`\|`platform`) provenance, plus `diary_session_slug` / `diary_cut_id` / `diary_surface` / `diary_cut_kind` / `diary_entry_date` / `diary_entry_sk` (#1845) when the post matches a `DIARY_PUBLISH#` row — the join that makes engagement readable per diary entry | `lambdas/ingestion/youtube_lambda.py` (keyless per-channel RSS) | `lambdas/privacy/social_provenance.py` exclusion predicates (S3/S4 pending); `lambdas/privacy/diary_publish.py` engagement rollup | raw_timeseries | empty (DORMANT — awaits `life-platform/youtube` channel_id) |
| `…SOURCE#{x, instagram, tiktok}` / `DATE#<d>#<post_id>` | **closed-platform inbound social (#1677, epic #1668)** — the same fact layer as `youtube`/`bluesky`/`mastodon`, but **paste-captured**: X needs a paid API tier, Instagram/TikTok need Business/Creator Graph tokens behind app review, and the owner's 2026-08-12 decision is not to provision any of it. Each row carries `channel`, `origin` (`human`\|`platform`, classified by the same `social_provenance` classifier a fetched post runs — pasting is *not* taken as proof of human authorship, so a syndicated echo is still caught), `capture: 'paste'` (the one honest difference — a reader of the row can tell how it arrived), `post_id`, `post_type`, `date`, `url`, `text`, `embed_url`, the channel-agnostic `title`/`description`/`thumbnail_url` broadcast-card trio (#2221), `published_at`, `author`. **On `origin: human` rows only**, the #1673 fail-closed gate stamps `sensitivity_status` (`cleared`\|`held`), `sensitivity_reason` and `sensitivity_categories`. No engagement counts — likes/views are not pasted; a future token-backed poll must cast them to `Decimal` at the transform. Empty values are dropped, not stored | `lambdas/ingestion/closed_social_paste_lambda.py` via the shared SIMP-2 framework (identical path for the Lambda handler and `scripts/paste_social_post.py --ingest`) | `lambdas/privacy/social_provenance.py` exclusion predicates, `broadcast_sensitivity_gate` consumers, `/story/broadcast/` | raw_timeseries | empty (paste-only — no post pasted yet) |
| `…SOURCE#{x, instagram, tiktok}` / `PASTE#<d>#<post_id>` | **the staging inbox for the three rows above.** Deliberately the *same partition* as the ingested row, under a distinct sk prefix that sorts entirely outside the `DATE#` range — so a `DATE#` query never sees staged pastes. This staged row **is the raw record**: nothing is fetched, so there is no API response to archive, and all three sources carry `raw_layout: None` with `enable_raw_archive=False` to match. Holds exactly the strings the owner pasted: `channel`, `capture: 'paste'`, `staged_at`, plus the normalized entry (`post_id` — derived from url+text+date when not supplied — `text`, `url`, `embed_url`, `published`, `author`, `date`). All values are strings; there is no numeric field on a pasted post. Idempotent on (channel, date, post_id) | `lambdas/ingestion/social_paste_inbox.py::stage_paste` | `staged_entries()` — this partition IS the `fetch_day` source the framework reads | raw_timeseries (one classification covers both sk forms — `phase_taxonomy.py:139-144`) | empty (paste-only — no post pasted yet) |
| `…SOURCE#{habit_causality, food_delivery, sick_days, measurements, state_of_mind, mood, travel, interactions, exposures, temptations}` / `DATE#<d>` (+ `#TXN#<id>`, `MONTH#`/`YEAR#`/`STREAK#current` for food_delivery) | user-logged facts (MCP log tools / HAE webhook); a `sick_days` clear is a `cleared_at`/`cleared_reason` tombstone every reader skips via `sick_day_checker.is_cleared` (#4378) | `mcp/tools_lifestyle.py`, `tools_social.py`, `tools_sick_days.py`, HAE lambda | same MCP domain tools, site_api | raw_timeseries | ✓ (temptations empty) |
| `…SOURCE#day_grade` / `DATE#<d>` | the Day-Grade series (see `docs/engines/SCORING.md`) | `daily_metrics_compute_lambda.py`, daily brief | site_api_vitals, MCP | raw_timeseries (ADR-077 dec C) | ✓ |
| `…SOURCE#time_affluence` / `EDGE#<sunday>` | **the weekly time-affluence edge test** — one row per ISO week keyed on its Sunday, holding the week's reported numbers and the test that produced them (`lambdas/health/time_affluence.py`). RAW_TIMESERIES: it is a measured weekly reading about how the time was spent, true of that week forever, so it is kept across a reset and genesis-anchored on read rather than tombstoned | `lambdas/health/time_affluence.py` | `emails/evening_nudge_lambda.py`, `web/site_api_social_engage.py`, `content/ritual_link.py` | raw_timeseries | ✓ |
| `…SOURCE#journal_quotes` / `QUOTE#<date>#<id>` | **consent-per-line verbatim quote marks** (#1568, ADR-142) — the owner's explicit approval of an exact line of his own journal for public use, frozen at mark time with the approved text. Follows its `notion` parent: RAW_TIMESERIES, kept forever and genesis-anchored on read. Revocation is an explicit unmark, never a reset wipe — a reset must not be able to withdraw or re-grant consent. An unmark is a conditional `UpdateItem` tombstone (#4377 — the MCP role has no `DeleteItem` here): `revoked_at` set once, `quote` + `grounding` REMOVEd, and every reader (`/api/journal_quotes`, the diary shelf, the tool's list/cap) skips the row via `journal_quotes.is_revoked`; a re-mark overwrites the stub | MCP `mark_journal_quote` | public quote surfaces | raw_timeseries | n/v (no line marked yet) |
| `…SOURCE#flourishing` / `DATE#<d>` | daily PERMA projection over journal enrichment (#1403): `values_lived[_count]`, `gratitude_count`, `flow`, `growth_signals_count`, `ownership_score`, `social_quality_score` + `enrichment_model`/`enrichment_schema_version` provenance per row | `journal_enrichment_lambda.py` via `lambdas/health/flourishing.py` (idempotent projection; `{"flourishing_only": true}` = zero-LLM backfill) | MCP `get_flourishing_trend` (`character_sheet_lambda` no longer reads it: no score uses it since engine v1.10.0, and the fetch was removed by #6293 decision 3) | raw_timeseries (fact layer, follows notion parent) | ✓ |
| `…SOURCE#private_intake` / `DATE#<d>` | **Matthew-PRIVATE** evening intake count (#1405): `intake_count` 0–4 + `intake_count_logged_at` + `source` (`evening_nudge_link`\|`mcp`). NEVER read by web/ or any public artifact — `tests/test_intake_privacy_contract.py` enforces both directions | signed nudge tap (`site_api_social._handle_ritual_log` write-only routing), MCP `log_evening_intake` | MCP `get_intake_response` + daily-brief line only (`lambdas/coach/intake_response.py`) | raw_timeseries | ✓ |
| `…SOURCE#felt_probe` / `DATE#<d>` | weekly felt-reality probe (#1409, Sunday one-tap ×3): `felt_vitality`/`felt_rest`/`felt_connection` 0–4 + `<metric>_logged_at` + `source`. Feeds the calibration ledger; item values NEVER served publicly (aggregates only per ADR-124 C-floor) | signed Sunday nudge tap (`site_api_social._handle_ritual_log` routing via `ritual_link.WEEKLY_PROBE_METRICS`) | `/api/character_calibration` (r + Fisher CI on n_eff vs 7-day mean pillar level_score, `experiment_gates` floors) | raw_timeseries | ✓ |
| `…SOURCE#{labs, dexa, genome, supplements}` / `DATE#<d>` (+ `PROVIDER#<provider>#<period>` for labs) | clinical/identity truths | `scripts/ingest_lab_report.py labs|dexa` (#4639: archive-first, review, `--apply`), genome one-off import, `log_supplement` | tools_labs, tools_health | cross_phase | ✓ (labs) |
| `…SOURCE#chronicling` / `DATE#<d>#journal#…` | frozen pre-platform archive | none (frozen) | story pages | cross_phase | n/v |
| `…SOURCE#subscribers` / `EMAIL#<sha256>` | audience identity | `web/email_subscriber_lambda.py`, `subscriber_onboarding_lambda.py` | `web/site_api_social.py` | cross_phase | ✓ |
| `…SOURCE#calibration` / `CALIB#<date>#<id>` | hypothesis + forecast resolution ledger (the long-run scoreboard) | `hypothesis_engine_lambda.py`, `forecast_engine_lambda.py` | scorecard/site, digests | cross_phase | ✓ |
| `…SOURCE#ledger` / `LIFETIME#aggregate` | the accountability ledger's all-cycles roll-up (ADR-072/077 dec F): the running sum of every closed run's totals. Classed per sk by `phase_taxonomy.SOURCE_SK_CLASS` (#6594); the rest of the partition is in the derived-intelligence table below. It spans every cycle, so it carries no `phase`/`cycle` stamp | `deploy/restart_ledger_reset.py` (at a reset; `experiment_stamp_for` returns `{}`) | none outside the reset tool | cross_phase | ✓ |
| `…SOURCE#effect_fits` / `FIT#<date>` | quarterly cross-pillar effect fits (#1411, ADR-105): per effect `status` (`fitted`\|`authored-prior`) + `reason` (`confirmed`\|`insufficient_n`\|`null_not_excluded`\|`sign_mismatch`), lagged-pair `r`, block-bootstrap `ci_95`, BH-FDR `p_adj`, AR(1)-corrected `n_eff`, per-target rows under `effects.<name>.targets[]`, run `summary`. Written by the weekly hypothesis cron when ≥90d since the last fit (`effect_fitter.refit_due`); every run recomputes from scratch so status moves both directions. Like `calibration`, it measures the platform's priors across the whole cross-cycle history | `compute/hypothesis_engine_lambda.py::refit_cross_pillar_effects` (via `lambdas/experiment/effect_fitter.py`) | `character_sheet_lambda` (badge merge), `/api/character_config`, `/api/wrong` | cross_phase | — (first fit pending) |
| `…SOURCE#benchmarks` / — | cut-benchmarking history (BENCH-1, ADR-089) | `mcp/tools_benchmark.py` | same | cross_phase | empty |
| `…SOURCE#coach_corrections` / `CORRECTION#<date>#<id8>` | Matthew's class-tagged corrections to weekly AI-review-pack items (#1689, epic #1687) | `lambdas/coach/coach_corrections.py::write_correction` (no writer wired yet — #1690's MCP tool + email parser call it) | `list_corrections`/`get_correction` (#1690 channels, future prompt-memory/gate work) | cross_phase | n/v (foundation story, no live writer) |
| `…SOURCE#mobility` / `DATE#<YYYY-MM-DD>#PLAN#<session_id>` | **a mobility session as planned** — `date` (the day it is for) + `kind` (`full_body` \| `upper` \| `lower` \| `hips` \| `back_spine` \| `pre_sleep` \| `targeted`) + `mode` (`express` \| `standard` \| `extended` \| `in_lift`) + `context` + `origin` (`planned` \| `manual`, a hand-made link imported from its result code) + `steps[]` (`pose_id`, `name`, `side`, `seconds` or `reps`, `est_seconds`, `transition_s`, `reason`) + `catalog_version` + `ask` (the request it answers) + `seq` + `recorded_at`. `replaces` (the session a new limitation made unsafe; that older row stays, and either can still be logged) + `why[]` (what shaped it: feelings, minutes done, lifting credit, cardio; chat only). Conditional put, never rewritten. Owner-only, CROSS_PHASE. Sole writer and reader: `lambdas/training/mobility_repo.py`, through MCP `manage_mobility` |
| `…SOURCE#mobility` / `DATE#<planned day>#DONE#<session_id>` | **what was performed** — ONE row per session, from his words, the timer's result code, or both; `#<started_at>` or `#again` is added to the key only when he says he did the session twice. `date` (the Pacific day he did it) + `planned_date` + `started_at`/`ended_at` (empty with no timer) + `minutes` (his figure or null) + `steps[]` (`pose_id`, `side`, `end` `timer` \| `skipped` \| `abandoned` \| null, `held_s`, `word` what he said, `tap` what he answered on the timer page, `change` his words on a modified pose, `felt` `too_hard` \| `helped` \| `uncomfortable` \| `pain` when he said, `confirm` `done` \| `modified` \| `not_done` \| null, worked out from the word, then the tap, then `rest_done`) + `rest_done` (he named what differed, so the rest was done unless the timer disagrees) + `confirmed` + `notes` + `rev`. `timer` means the timer ran out, never that the pose was physically completed. A PLAN with no DONE is `unknown`, never done. Every write is conditional on the `rev` it read |
| `…SOURCE#mobility` / `TEST#DATE#…` | **a trial run** — a PLAN or DONE row made with `test=true` (`test: true` on the row), same fields as above. No reader asks for this prefix, so it never counts in history, coverage, rotation or planning |
| `…SOURCE#mobility` / `STATE#profile` | **the mobility profile** — ONE row: `excluded`, `cannot_yet`, `uncertain`, `confirmed`, `favoured`, `disliked` (pose ids of `config/mobility_catalog.json`; a pose the catalogue marks `verified: false` is served only once `confirmed` or `favoured`; an addition or a private pose needs both checked mechanics and his mark) + `avoid` (a joint, area or position he must keep out of -> his words; it beats every mark) + `versions` (pose id -> which version he does) + `feels` (area -> `kind` `tight` \| `sore` \| `pain` \| `settled`, `since`, `less`, `words`, `from` `him` \| `a workout note`, `asked`, `heard` (day of the latest word), `cleared` + `covers` (when he settled it, and marks of the notes that covered), `to_replan`; tight and sore fade over 7 days when read, pain holds the area out until `settled`) + `equipment` + `updated_at` |
| `…SOURCE#mobility` / `CATALOG#<pose id>` | **a pose the public catalogue does not carry** — ONE row per pose, id prefixed `own-`: `entry` (the same fields as a `config/mobility_catalog.json` entry, read as `source: private` whatever it says) + `updated_at`. Overwritten by a corrected entry. Owner-only, CROSS_PHASE |
| `…SOURCE#training_constraints` / `DISMISSAL#<site>#<YYYY-MM-DD>` | **owner dismissals of derived pain flags (#4036)** — `site` (his words, e.g. `right lower back`) + `site_key` (normalized, and what is in the sk) + `dismissed_on` + `words` (VERBATIM) + `movements`/`movement_keys` + `flag_note_date` (the flag instance dismissed) + `recorded_at`/`recorded_via`. Read at runtime beside the flag layer by `plan_engine._tripwire_states` (the row becomes `dismissed_by_owner`, **never `clear`** — an absence and an override are different facts) and `coach/critics.py::build_joints_packet` (no `pain_flag_loaded` veto on the dismissed instance). RE-ARMS by date: a note dated after the dismissal trips the flag again and marks the dismissal superseded; the one comparison lives in `training/training_context_registry.resolve_flag`. **Tier 2 owner-only** (his verbatim words about his body; no public projection). CROSS_PHASE (ADR-077 ruling 2026-09-21): a reset that wiped it would silently re-arm every site he has already said is resolved, and the input — a sentence he said once — cannot be recomputed | `mcp/tools_training_notes.py::tool_get_exercise_notes` (`action='dismiss'`) | `plan_next_session` (stage 1 tripwire + stage 2 joints critic) | cross_phase | n/v (owner-only; first live entry pending) |
| `…SOURCE#training_constraints` / `BLOCKREVIEW#APPROVED#B<nnn>` | **the owner's approval of a block design review (#5776, epic #5770 S7)** — one row per training block (`B003` = block 3, the session sequence's block): `kind` (`block_design_approval`), `block` (Decimal), `pins` (per accessory SLOT `<role>.<template accessory>`: `catalog_key` — the approved movement — and `decision` `as_proposed` \| `alternative` (one of the proposal's ranked alternatives) \| `incumbent` (the template accessory); the owner-pinned slots of `variant_rotation.PINNED_SLOTS` are never rows here), `experiment` (null, or the owner-pinned one-block experiment: `slot_id`, `muscle`, `catalog_key`, `technique`, `experiment_id` — the `create_experiment` record it runs under — `hypothesis`, `outcome_metric`, `block`, `scope`), `library_version`, `issue`, `version`, `approved_at`, `tier: owner_only`. A re-approval of the same block overwrites it (his latest word holds). Read at draft time beside the rotation ledger (`training/block_design_review.load_failsoft` → `resolve`, from `variant_rotation.for_session`): with the library `approved`, drafting serves only these picks (`selection_engine.select_week(owner_pins=...)`); a block with no row serves the PRIOR block's pins (said so) WITHOUT its experiment; with neither, the #5075 pools serve. **Tier 2 owner-only** (his training plan; no public projection). CROSS_PHASE (the source's class): what he approved for which block is the record the next review reads | `scripts/block_design_review.py approve --apply` (owner-run from the `/training-review` skill, dry-run by default; never scheduled) | `training/block_design_review.py::load_failsoft` (the generator path, `variant_rotation.for_session`), `scripts/block_design_review.py propose` (the prior block's row, for "what it replaces") | cross_phase | n/v (first row at the owner's first block approval) |
| `…SOURCE#training_constraints` / `DELOAD#<YYYY-MM-DD>` | **the owner's recorded word that a deload starts (#5070, ruling 2026-10-18: no scheduled or automatic deload)** — `start_date` (in the sk) + `days` (default 7) + `sets_pct` (default −40) + `loads` (`held`) + `words` (VERBATIM) + `recorded_at`/`recorded_via`. Read at runtime beside the dismissals by `mcp/tools_plan.py::_deload_records` into `plan_engine.constraint_block` and by the generator path (`training/deload_word.load_records_failsoft`); for a day inside `[start_date, start_date + days)` the served session is a deload as written (`session_sequence.ledger`); with no record covering the day NOTHING cuts a set — fatigue signals only populate `deload_recommendation`. **Tier 2 owner-only** (his words). CROSS_PHASE (ADR-077): a reset must not erase the record of what he said | `mcp/tools_training_notes.py::tool_get_exercise_notes` (`action='deload'`) | `plan_next_session` (stage 1 `deload_recommendation`, the served session) | cross_phase | n/v (owner-only; first live entry pending) |
| `…SOURCE#training_constraints` / `SETRAISE#<movement_key>#<YYYY-MM-DD>` | **the owner's recorded word on a set-raise proposal (#5796)** — the plan's `set_raise_proposal` (a movement trained above its prescribed working sets in each of the last `progression.set_raise_proposal.weeks_running` complete weeks, `training/self_added_volume.py`) decided: `movement_key` + `decided_on` (both in the sk) + `decision` (`approved` \| `declined`) + `movement` + `from_sets` (the prescription the proposal was against) + `sets` (the approved count; a smaller raise than proposed is allowed) + `proposed_sets` + `weeks` [{week_start, performed}] + `words` (VERBATIM) + `recorded_at`/`recorded_via`, and on a decline `holds_until` (one block, the charter's `rotation.anchors_fixed_weeks`). Only a proposal the plan carries that day can be decided, and an approval past the `volume_ceiling` headroom is refused. Read by `mcp/tools_plan.py::_set_raise_records` (stage 1: `set_raise_word.attach` — a declined movement leaves the proposals until `holds_until`, an approval covers its count and raises the served session) and by the generator path (`training/set_raise_word.load_records_failsoft` in `full_body_session._prescription`, after the live fit): with no approval NOTHING changes a prescription; a session the plan trimmed below `from_sets` (deload, fatigue, short week) or one the raise would push past its set ceiling keeps the plan's count and says so (`set_raises`). **Tier 2 owner-only** (his words). CROSS_PHASE (ADR-077): a reset must not erase what he said | `mcp/tools_training_notes.py::tool_get_exercise_notes` (`action='set_raise'`) | `plan_next_session` (stage 1 `set_raise_proposal`, the served session), `manage_hevy_routine draft`, the nightly pre-draft | cross_phase | n/v (owner-only; first entry on his first decision) |
| `COACH#steps_nudge` / `STEPS_NUDGE#<YYYY-MM-DD>` · `EVAL#<YYYY-MM-DD>` | **the lifting-day steps nudge ledger (#5056)** — `STEPS_NUDGE#<date>` is the idempotency claim (conditional put BEFORE the send; `status` attempting→sent\|failed\|dry_run, `today_target`, `effective_steps`, `pace`, `text`, `charter_version`); `EVAL#<date>` is the dead-man's food, overwritten on every in-window (19:00-21:00 PT) tick with the verdict `reason` + `send`. Owner-only | `lambdas/emails/steps_nudge_runner.py` (via `coach_nudge_lambda`) | `nudge_ledger_qa.check_steps_nudge_liveness` | system_state | n/v (first live row pending) |
| `COACH#protein_nudge` / `PROTEIN_NUDGE#<YYYY-MM-DD>` · `EVAL#<YYYY-MM-DD>` | **the protein breakfast-nudge ledger (#5098)** — `PROTEIN_NUDGE#<date>` is the idempotency claim (conditional put BEFORE the send; `status` attempting→sent\|failed\|dry_run, `reason` (`behind_logged_below`; an absent day row withholds as `no_same_day_log`), `by` (the HH:MM PT the feedings were judged at), `text`, `charter_version`); `EVAL#<date>` is the dead-man's food, overwritten on every tick inside the charter's `nutrition.protein.breakfast_nudge` window with the verdict `reason` + `send` + `source` (`macrofactor_day_row` \| `hae_intraday` — which read decided it, #5187; `none` when neither existed). Owner-only | `lambdas/emails/protein_nudge_runner.py` (via `coach_nudge_lambda`) | `nudge_ledger_qa.check_protein_nudge_liveness` | system_state | n/v (first live row pending) |
| `COACH#evening_checkin` / `PROMPT#<YYYY-MM-DD>` · `EVAL#<YYYY-MM-DD>` | **the evening check-in prompt ledger (#5106)** — `PROMPT#<date>` is the once-a-day claim (conditional put BEFORE the Telegram send; `status` attempting→sent, `attempted_at`, `sent_at`); a bare chat reply counts as a check-in only on an evening whose `PROMPT#` row reads `sent`. `EVAL#<date>` is the dead-man's food, overwritten on every scheduled 20:00 PT run with the verdict `reason` (`sent` \| `dark` \| `quiet_hours` \| `already_logged` \| `already_prompted` \| `error:<class>`). Owner-only | `coach/evening_checkin.py::run_prompt` (via `telegram-coach-worker`, kind `evening_checkin`) | `coach/evening_checkin.py::capture_reply`, `nudge_ledger_qa.check_evening_checkin_liveness` | system_state | n/v (first live row pending) |
| `COACH#morning_checkin` / `EVAL#<YYYY-MM-DD>` | **the morning check-in outcome (#5132, the dead-man's food)** — one row per Pacific WEEKDAY, overwritten by every 17:15Z `TelegramMorningCheckin` run (never on a weekend): `reason` (`sent` \| a sanctioned skip `dark` \| `quiet_hours` \| `silence_respected` \| `budget` \| `capped` \| `held`; or the unsanctioned `empty` \| `error:<class>`), `evaluated_at`, `version`. Owner-only. `nudge_ledger_qa.check_morning_checkin_liveness` FAILS when the two newest completed weekdays carry neither a send nor a sanctioned skip, and WARNS when one sanctioned skip repeats for 5 weekdays | `coach/morning_checkin_ledger.py::stamp` (via `telegram-coach-worker`, kind `morning_checkin`) | `nudge_ledger_qa.check_morning_checkin_liveness` | system_state | n/v (first live row pending) |
| `COACH#public_brief` / `RUN#<cycle>` | **the weekly public-brief run stamp (#5846, the dead-man's input)** — one row per brief cycle (`<cycle>` = the Monday), overwritten by a re-run of the same cycle (a named-coach re-run merges its outcomes): `brief_cycle`, `run_on`, `status`, `results {<coach_id>: {status, reason, missing, stale}}`, `reason`/`feature`/`error`, `generated_at`. Statuses and metric names only, never brief text. The briefs themselves are `COACH#<coach_id>` / `PUBLIC_BRIEF#<cycle>` rows (below). system_state since #6591: run bookkeeping like the check-in `EVAL#` stamps, so a reset neither tags nor archives it | `coach/public_brief.py::stamp_run` (via `coach-history-summarizer`, event `{"mode": "public_brief"}`) | `operational/public_brief_qa.py` (nightly qa-smoke) | system_state | ✓ |
| `…SOURCE#training_constraints` / `MODE#disruption#<YYYY-MM-DD>` | **the owner's disruption-mode switch (#5088, ruling 2026-10-18: a late-December trip)** — `start_date` (in the sk) + `until` (the last day it covers) + `template` (`travel` \| `busy` \| `life` \| `lapse`, the charter's `disruption.templates`; `life` and `lapse` are the WHOLE-DAY templates of #5122 — the day's held/paused core habits, paused targets and grading and the streak-language rule are `disruption.whole_day`, read by `training/life_disruption.py` into the coach context and the owner's coach threads; `lapse` is the 72-hour protocol, `until` defaulting to its end, with no step-back-up week) + `words` (VERBATIM) + `recorded_at`/`recorded_via`; switching it off early adds `ended_on` (the first day back) + `end_words` + `ended_recorded_at` on the same item. Read at runtime by `mcp/tools_plan.py::_disruption_records` into `plan_engine.constraint_block.disruption` and by the generator path (`training/disruption.load_records_failsoft`); for a day inside `[start_date, until]` the drafted session is the short one (the `disruption` variant from the template's first pool + a `floor` from its second) and the plan HOLDS habits (charter step floor, protein floor, sleep floor, one short session) instead of targets; the `step_back_up.days` after it serve the club minimum, then the full split. With no record NOTHING changes — the coach only OFFERS the mode (`disruption.offer`). **Tier 2 owner-only** (his words; a travel record implies absence — no public projection, the `disruption` routine variant is hidden from the public routine door). CROSS_PHASE (ADR-077): a reset must not erase the record of what he said | `mcp/tools_training_notes.py::tool_get_exercise_notes` (`action='disruption'` / `'disruption_end'`) | `plan_next_session` (stage 1 `disruption`), `manage_hevy_routine draft`, the nightly pre-draft, the coach context's `day_mode` (#5122) and the daily coaches' language line (`ai/ai_calls.py`, the rule only — no mode, date or word) | cross_phase | n/v (owner-only; first live entry pending) |
| `…SOURCE#training_constraints` / `SHADOW#<YYYY-MM-DD>` | **the nightly pre-draft's v0.4-vs-charter shadow diff (#5080)** — one row per target date for the first `predraft_shadow.SHADOW_NIGHTS` (5) nights, then none: `persisted` (`charter` \| `v04`, the ONE plan the run drafted — SSM `/life-platform/training-plan-source`, absent = `charter`) + `shadow` (the other) + `charter` / `v04` sides (`session_role`, `exercises[]` {movement_key, sets, top_load_lb}, `total_sets`, `lifting_minutes`, `cardio_blocks`, `steps_target`, `deload`; the v0.4 side is the FROZEN builder `training/program_v04.build_session`, loads from his best logged e1RM over 90 days) + `diff` + a one-line `summary` + `revert_command` + `recorded_at`. Rewritten by a re-run for the same date. **Tier 2 owner-only** (his loads and session plan, not a reader surface; no public projection). CROSS_PHASE (ADR-077): the evidence for a cut-over decision, not a cycle metric | `mcp/nightly_predraft.py::run` → `mcp/predraft_shadow.py::write_report` | the owner (read in chat / a DDB read); `predraft_shadow.shadow_due` counts the rows to bound the window | cross_phase | n/v (owner-only; first live entry pending) |
| `…SOURCE#training_constraints` / `PANEL#<YYYY-MM-DD>` | **the weekly panel-rubric grade of the committed plan (#5072, epic #5067)** — one row per graded week, keyed on the SUNDAY of its Monday-Sunday Pacific week — the same `week_end` as the May tracker's `WEEK#<monday>` row (#5761: `panel_item` refuses any other key; one historical Saturday-keyed row, `PANEL#2026-10-24`, predates the guard and awaits the owner's reconcile; qa-smoke's `planning_loop_liveness` reds a week missing either row from the following Tuesday, reading `sk` only): `departures` (#5761: `committed`, `draft_custom` = how many committed routines departed from the engine's `draft`, `reasons` [{`target_date`, `reason` — the routine's `departure_reason`}]; on the grade only, never in the blinded judge body), `overall_score` + `overall_letter`, `target_met` (the charter's `panel_target`), `seat_scores` (seat -> 0-10) + `seats` (per criterion: score, evidence, `by` code\|judge; the seat's concession READ from the charter), `degraded` + `degraded_reasons` (a paused/failed judge, an unread constraint block, a negative control that passed), `rubric_outranked` (tripped outcome tripwires — outcomes outrank the rubric), `controls` (the four negative controls' verdicts), `trend` (delta vs the previous row), `judge` (status, route, usage, cost), `tier_check`, `calibration`, `rubric_version`, `charter_version`, `graded_at`, and `food` (#5110: the week's FOOD plan graded by the food seats — `overall_score`/`overall_letter`, `target_met`, `seat_scores`, `seats`, `seats_below_floor`, `concessions_unnamed`, `degraded` + reasons, its two negative controls, `judge`, `calibration`, and `quality` (#5105: the food-quality targets' hit or miss over the menu built by code — `checked`, `met`, `fibre_daily` {floor_g, days, met, under_dates}, `fatty_fish_per_week` {servings, range, met, days}, `misses`, `problems`; `checked: false` with its reason when no menu could be built; numbers and names only), `basis` (`menu` = graded on the week's code-built menu, `intended_feedings` = no menu was built, a degraded reason names why) + `menu` (`built`, `reason_code`, `fits_all`, `quality_met`, `unfit_days` count — codes only, never a food); null with a degraded reason when the food plan was not read). Scores and reasons only — the plan itself stays on its ROUTINE# rows. **Tier 2 owner-only** (no public projection; the grade names the owner's training). CROSS_PHASE (the source's class): a grade is a measurement of a plan, and the trend is the point | `mcp/panel_weekly_grade.py::store` (`training/panel_judge.panel_item`; the weekly `{"job": "panel_weekly_grade"}` run on the warmer's `PanelWeeklyGrade` rule, Monday 15:30Z — `config/schedules.json`, an owner `cdk_deploy.sh LifePlatformMcp` apply) | `mcp/panel_weekly_grade.py::read_history` (the trend) | cross_phase | n/v (first live entry pending) |
| `…SOURCE#training_constraints` / `PHASE#EVAL#<monday>` | **the weekly phase evaluation (#5575, epic #5067; the #5574 ruling)** — one row per evaluated Monday-Sunday Pacific week (idempotent: a re-run overwrites it): `week_start`/`week_end`/`as_of` (the Sunday), `phase` + `phase_title` (the phase the week was evaluated FROM), `next_phase` + `next_phase_title`, `gates[]` — each `{id, group (entry_gates \| entry_gates_any_of \| every_transition), metric, comparator, ref, threshold (public refs only — an `owner_twin:` gate carries `threshold_private: true` and never the value), value (the measured input: the 7-day-mean checkpoints `{as_of, mean_lbs, n, window_start, window_end, verdict}`, the performed sessions per week, the live pain flags, the run-gate state), verdict (`met` \| `not_met` \| `unknown` — missing data is unknown, never not_met), detail}` — `next_verdict`, `blocking_gate` `{id, verdict, detail}` (the one gate between him and the next phase; null when all are met), `action` (`proposed` \| `pending` \| `applied` \| `vetoed_until_next_block` \| `final_stage` \| `none` …), `pending`, `phase_after`, `reads` (each source `ok` or `read_failed: <class>`), `charter_version`, `version`, `stage_machine`, `evaluated_at`, `tier: owner_only`. Written LAST by the leg, so its presence implies the STATE/TRANSITION writes landed; the qa-smoke dead-man `phase_eval_liveness` (`lambdas/operational/phase_eval_qa.py`, reads `sk` only) reds a missing week. **Tier 2 owner-only** (the partition's tier) | `mcp/phase_evaluator_leg.py::evaluate_week` (the fail-soft leg on the Monday `PanelWeeklyGrade` run, `mcp/panel_weekly_grade.py::_phase_leg`) | `mcp/tools_training_phase.py::tool_manage_training_phase` (`status`), `lambdas/operational/phase_eval_qa.py` (sk only) | cross_phase | n/v (first row on the first Monday run after deploy) |
| `…SOURCE#training_constraints` / `PHASE#STATE` | **the current training phase (#5575)** — ONE row: `stage` (a `phases.order` id) + `title`, `since` (the block start it took effect, the override day, or the date the seed carried — the then hand-set start from the since-retired `config/training_phases.json`), `origin` (`seed` \| `evaluator` \| `owner_override`), `pending` (null, or the proposal `{to, proposed_on, status: pending \| vetoed, eval_key, vetoed_on, veto_words}` — a pending proposal takes effect at the first block start after `proposed_on` (`session_sequence.block_boundaries`) unless vetoed; a veto holds through the next block start), `last_eval`, `updated_at`, `version`, `tier: owner_only`. Seeded on the first run (the live row, 2026-11, carried the then hand-set phase and its start; since #5576 a seed is the charter's first phase); the phase never moves backwards (`training/stage_machine.py`). Since #5576 this row is the ONE training-phase source, read through `routine_title.current_phase`: the Hevy title (`title` + `since`; `since` anchors the per-type N counter) and the site's `/api/routine` block name the same phase. The hand-set `config/training_phases.json` it replaced is retired (no reader, no repo copy; the delete-denied S3 object is inert) | `mcp/phase_evaluator_leg.py::evaluate_week`, `mcp/tools_training_phase.py::tool_manage_training_phase` (`veto` / `override`) | `mcp/phase_evaluator_leg.py` (the weekly step), `mcp/tools_training_phase.py` (`status`), `lambdas/training/routine_title.py::current_phase` (the ONE accessor: the Hevy title + `lambdas/web/site_api_data.py::_load_phase_state` for `/api/routine`, #5576), `mcp/phase_evaluator_leg.py::phase_brief_field` (the coach packet's and `plan_next_session`'s `training_phase`, #5576) | cross_phase | n/v (first row on the first Monday run after deploy) |
| `…SOURCE#training_constraints` / `PHASE#TRANSITION#<effective_on>#<to>` | **one training-phase change (#5575)** — `from`/`to` (+ `from_title`/`to_title`), `effective_on`, `origin` (`evaluator` — applied at a block start from `proposed_on`/`proposal_eval`, recorded by `applied_by_eval` — or `owner_override` with his `words`), `recorded_at`, `version`, `tier: owner_only`. Append-only by key; never deleted | `mcp/phase_evaluator_leg.py::evaluate_week`, `mcp/tools_training_phase.py::tool_manage_training_phase` (`override`) | `mcp/phase_evaluator_leg.py::transitions` (`manage_training_phase` `status`) | cross_phase | n/v (none until the first phase change) |
| `…SOURCE#training_constraints` / `EXGATE#EVAL#<monday>` | **the weekly exercise-library gate evaluation (#5772, epic #5770)** — one row per evaluated Monday-Sunday Pacific week (idempotent: a re-run overwrites it): `week_start`/`week_end`/`as_of` (the Sunday), `library_version` + `library_status` (`proposed` \| `approved`), `gates` — per library gate id `{kind, state (unlocked \| locked — the ONLY two; an unknown input is `locked`), input (measured \| unknown \| not_set — the owner has not set the bodyweight value, reason `threshold not set by owner` \| cue — a clinical cue, never a lock), reason, value_seen (what was read: the 7-day mean bodyweight for a bodyweight gate, qualifying sessions/weeks per chain prerequisite, the run-gate state), unlock_condition, and for a per-movement kind (pain, equipment, owner confirmation, the charter's plyometric rule) carriers + carriers_locked + by_movement (the LOCKED carriers only)}` — `counts` {unlocked, locked, locked_unknown, locked_not_set, cue}, `movements` (the movements carrying an own gate: `{state, own_gates, own_gates_open, locked_by}` — what the next week compares against), `movements_locked`/`movements_total`, `newly_unlocked` [{movement_id, gates}], `announce` {state (`ok` \| `baseline: …` — the first evaluation is the baseline, nothing is new \| `held: library status proposed` — nothing reaches the drafting path before the owner approves the library), created}, `reads` (each source `ok` / `unread` / `read_failed: <class>`), `version`, `evaluated_at`, `tier: owner_only`. Written LAST by the leg. The bodyweight mean and every threshold stay on this owner-only row — the leg's log line and the panel run's summary carry gate ids, states and counts only. **Tier 2 owner-only** (the partition's tier) | `mcp/exercise_gates_leg.py::evaluate_week` (the fail-soft leg on the Monday `PanelWeeklyGrade` run, `mcp/panel_weekly_grade.py::_exercise_gates_leg`), over the pure `lambdas/training/exercise_gates.py::evaluate_gates` | `mcp/exercise_gates_leg.py::previous_eval` (the next week's newly-unlocked comparison) | cross_phase | n/v (first row on the first Monday run after deploy) |
| `…SOURCE#training_constraints` / `EXGATE#ANNOUNCE#<movement>#<gate>[+<gate>…]` | **the claim-once record of a newly unlocked movement (#5772)** — keyed by movement + its own gate set (a different gate set on the same movement is a different unlock): `movement_id`, `title`, `gates`, `week_start` (the evaluated week), `line` (the one sentence the coach says — names and gate ids, no number), `status` (`pending` → `announced`), `created_at`, `announced_at`, `version`, `tier: owner_only`. Created ONCE (`attribute_not_exists(sk)`) by the weekly leg, and only while the library is `approved`; `plan_next_session` stage 1 claims it with an update conditional on `status = pending`, so exactly one caller prints it; stage 2 and a dry run read without claiming. **Tier 2 owner-only** (the partition's tier) | `mcp/exercise_gates_leg.py::create_announcements` | `mcp/exercise_gates_leg.py::unlock_announcements_field` (`plan_next_session`'s `exercise_unlocks`, via `mcp/tools_plan.py::_training_fields`) | cross_phase | n/v (none until a movement unlocks under an approved library) |
| `…SOURCE#training_constraints` / `RETRO#<YYYY-MM-DD>` | **the block retro (#5079, epic #5051)** — one row per training block, keyed on the block's last day (a Sunday; the block is the charter's `rotation.anchors_fixed_weeks` weeks): `block_start`/`block_end`/`block_weeks`, `rows` (per scorecard row of `config/training_scorecard.json`: `score` 0-10, `letter`, `state` graded\|carried\|reference_carried, `code_score` + `code_rules` (each rule's score and evidence), `panel_median` + `seat_scores` + `seat_reasons` (the panel re-grade on route `charter.retro`), `prior_letter`, `change`, `fix_route`, and `override {computed, letter, reason}` when the session departed from the computed letter), `compared_with` (the previous RETRO# row — on the first retro the baseline row below), `movers`, `fixes` (graded rows below the scale's `fix_below`), `ungraded`, `predictions` (the #5089 charter predictions graded this block: sk, metric, verdict, evidence), `panel {status, route, usage, reason}`, `scorecard_version`, `charter_version`, `version`, `tier`, `graded_at`. **The baseline row** `RETRO#2026-10-18` (`kind: baseline`, written ONCE by `scripts/training_block_retro.py baseline --apply`, `block_retro.py::baseline_item`, conditional on absent) carries the 2026-10-18 review's letters per row (`rows.<id>.letter`, `state: baseline`) — the letters live only here, never in the public repo. **Tier 2 owner-only** (the source's tier; no public projection — the grades and the evidence name the owner's training and his target). CROSS_PHASE (the source's class): a block-over-block comparison is the point | `scripts/training_block_retro.py store --apply` + `baseline --apply` (`training/block_retro.py::retro_item` / `baseline_item`; owner-run from the `/training-review` skill, never scheduled) — the same run flips each graded `diary_claims` charter prediction from `observation` to its verdict (conditional on it still being open) and stamps `block_retro_grade` | `scripts/training_block_retro.py grade` (the previous retro, for the movers) | cross_phase | n/v (first row at the end of the first charter block) |
| `…SOURCE#training_constraints` / `ROTATION#B<nnn>#<role>.<accessory>` | **the accessory rotation ledger (#5075, epic #5050)** — one row per training block (`B001` = block 1, the session sequence's block, `rotation.anchors_fixed_weeks` weeks) and accessory SLOT (`<role>.<template accessory>`, e.g. `upper_heavy.db_curl`): `block` (Decimal), `slot_id`, `role`, `incumbent` (the template accessory), `issue`, and one top-level attribute per rotation phase (`phase_1`, `phase_2` — the charter's `rotation.accessory_slots_rotate_every_weeks`) holding `variant` (the catalog key the slot served), `weeks` ([first, last] week of the block, Decimal), `first_target_date` (the draft that first recorded it), `pool` (the vetted pool it was drawn from), `recorded_at`, `charter_version`. Each phase is written `if_not_exists`, so the FIRST draft of a phase decides it and every re-draft reads it back (a regenerated catalog or an `equipment.not_available` edit never swaps a movement mid-phase). Anchors and the owner's pinned slots (shoulders_arms' farmer's carry, ruling B3) are never rows. **Tier 2 owner-only** (his training plan; no public projection). CROSS_PHASE (the source's class): what served which weeks is the record a block retro and the variety measure read | `training/routine_repo.py::draft_versioned` → `training/variant_rotation.py::record_failsoft` (every drafting path: `manage_hevy_routine draft`, the nightly pre-draft, `hevy-routine-cron`) | `training/variant_rotation.py::load_rows_failsoft` (the generator path, `full_body_session._prescription`) | cross_phase | n/v (first row on the first draft after deploy) |
| `…SOURCE#training_constraints` / `REQUEST#<YYYY-MM-DD>#<workout id>#<template id>#<occurrence>` | **a request Matthew made in a Hevy exercise note (#5573)** — the note-layer `owner_request` signal (spec §5d) raised as a row: `request_id` (the sk suffix), `kind` (`owner_request`), `date` (the workout's Pacific day), `workout_id` + `workout_uid`, `exercise_name`, `template_id`, `occurrence`, `note_raw` (VERBATIM), `note_hash`, `subtype` (`form_guidance` \| `question` \| `rule_request`), `detected_by` (`deterministic` \| `haiku`), `matched` (the phrases that decided it), `status` (`open` → `answered` \| `declined`), `opened_at` (UTC instant), `reply_pending` (why it is still open), and on resolution `channel` (`coach_packet` \| `coach_chat` \| `email`) + `answered_at` / `declined_at` (UTC instants) + `reply` {kind `form_cue_sheet` \| `story_draft` \| `coach_answer` \| `form_followup_email`, label, text, …} / `decline_reason`. #5573 R3 (2026-11-29): a second or later `form_guidance` row on the same template carries `repeat` {count, since, dates} + `coach_flag` (`repeat_form_note`, listed on the packet's `flagged_for_coach`), and every `form_guidance` row whose NOTE is dated on or after 2026-11-20 (and at most 14 days old) gets `followup_email` {status `sending` → `sent`, claimed_at / sent_at (UTC), message_id, version} from `training/form_followup.py` (the alert-digest Lambda, 8 AM Pacific; since #6497 one email per exercise per morning, every due note answered in it — `FORM_FOLLOWUP_GROUPING=note` restores one per note; the cutoff is the note's day, not `opened_at`). Written ONCE (`attribute_not_exists(sk)`) by the Hevy ingest hook for notes within 14 days; a `form_guidance` request on a movement with a cue sheet (`training/form_cue_sheets.py`) and a `rule_request` (a drafted story, never filed or applied) are born answered; a `question` stays open for the coach chat, whose answer/decline is a put conditional on `status = open` — answered at most once by the store. **Tier 2 owner-only** (his verbatim notes; no public projection). CROSS_PHASE (the source's class): a request he made is not a cycle metric | `ingestion/hevy_backfill_lambda.py::_raise_note_requests` → `training/note_requests.py::raise_requests`; `mcp/tools_training_notes.py::tool_get_exercise_notes` (`action='answer_request'` / `'decline_request'`) | `get_coach_session_packet` (`note_requests`: open, `overdue_count` past 7 days, replies of the last 14 days), `get_capture_queues` (`note_requests`), `get_exercise_notes action='note_requests'` | cross_phase | n/v (first row on the next owner request in a Hevy note) |
| `…SOURCE#training_constraints` / `WALK_CORRECTION#<YYYY-MM-DD>` | **the owner's correction for a walk no counted source holds (#5669, ruling 2026-11-09: the 2026-10-20 outdoor walk at 55 min, never the 174-min WHOOP span)** — one row per Pacific day (the date is in the sk; `date` repeats it): `minutes` (Decimal, walking minutes he ruled), `kind` (`outdoor_walk` — the only counted kind, `walking_volume.CORRECTION_KINDS`), `basis` (free text: what the minutes rest on), `ruled_by`, `ruled_at`, `source` (`owner_correction`), `issue`, `tier: owner_only`, `recorded_at`. Written ONCE (`attribute_not_exists(sk)`); a change is a hand tombstone of the old row, never an overwrite. Vendor partitions hold vendor data only (capture-all), so the correction never goes into `strava`/`whoop`. Read by `training/walking_volume.py` (`query_corrections` → `apply_corrections`) through the shared walk-signal read: on a day with no counted walk the row counts as a LABELLED walk — its own `by_source.owner_correction` block, `method: owner_correction` on every row it rides, an honesty line — and resolves that day's `completeness` gap (moved to `completeness.resolved`); on a day that already holds a counted walk it is a `conflicts` entry with an honesty line and is NEVER added; with a device source unread it is `held`. Not read by `health/scoring_engine.py` or `training/steps_resolver.py` (public character scores are not re-graded). **Tier 2 owner-only** (the partition's tier; the minutes surface on the walking layer labelled `owner_correction`). CROSS_PHASE (the source's class): his ruling about a walk is not a cycle metric | `scripts/write_walk_correction.py --apply` (owner-run, dry-run by default) | `mcp/shared_quantities.py::_read_corrections` (→ `walking_layer`, `walking_layer_for_day`, `recent_aerobic_layer`, `z2_minutes_7d`, `weekly_walking_hours`), `lambdas/operational/hevy_routine_cron_lambda.py::_read_corrections` (→ `_z2_minutes_7d`) | cross_phase | n/v (first row: the 2026-10-20 correction, owner-applied after merge) |
| `…SOURCE#named_human_contact` / `STATE#current` | **the named-human contact path's episode de-dup / cooldown row (#4063, v0.3 §9/§13.3)** — ONE row: `episode_anchor` (the last day any engagement channel logged, or `none`) + `episode_quiet_days` + per-rung `quiet_sent_on`/`quiet_mode` and `four_week_sent_on`/`four_week_mode` (mode ∈ `preview` / `armed` / `superseded_*`) + the cross-episode cooldown pair `last_quiet_sent_on`/`last_quiet_sent_mode` + `updated_at`. Dates and modes ONLY — **the contact's identity is never written here**; it lives only in the private S3 object `config/coaching/named_human.json`, read at send time. Written only after an actual send. **Tier 2 owner-only** (a disengagement record is a behavioural fact about him; no public projection). SYSTEM_STATE (ADR-077): a reset must not wipe it, or the contact would be re-mailed for a stretch they were already told about | `coach/named_human_contact.py::run_leg` (a fail-soft leg of `evening-nudge`) | the same leg (next night's `decide`) | system_state | n/v (no row until the first preview send) |
| `…SOURCE#eyeball_estimate` / `ESTIMATE#<date>#<id8>`, `GRADE#<date>#<id8>` | **meal-photo macro estimates and their grades against MacroFactor truth** (#1390, epic #1080) — the reliability record for the model's eyeballing, not nutrition data (the module carries an isolation guard saying so). CROSS_PHASE for the same reason as `calibration` and `coach_corrections`: it measures the MODEL's accuracy across the whole cross-cycle history, and wiping it at a reset would discard the accumulating error distribution the public chart is built on | `lambdas/eyeball_calibration.py` | the eyeball accuracy chart | cross_phase | n/v (no graded probe yet) |
| `…SOURCE#coach_vision` / `DATE#<set date>` | **the weekly coach-vision observation over the progress photos** (#3759, epic #3743) — one row per photo set, written Mondays by the `coach-vision` Lambda from this week's set + the prior one: `qualitative` (the grounded observation, or null with `qualitative_withheld_reason`), `deltas`, `body_fat_estimate {low_pct, high_pct, label: "visual estimate, not a measurement", confidence}`, `anchors {dexa {scan_date, body_fat_pct, days_from_set}, tape_trend {latest, previous, waist_delta_in}}`, `photo_keys` (exactly what the model saw), `set_dates`, `model_id`, `data_class: visual_estimate`. **Tier 2, owner-only (`field_tiers.SOURCE_TIERS`)** — the only readers are the owner's MCP tool `get_coach_vision` and his Telegram coach thread; no site, email, chronicle or narrative path reads it (`tests/test_coach_vision_isolation_3759.py`). CROSS_PHASE with its input: a before/after read that spans attempts is the comparison the photos exist for | `coach/coach_vision_lambda.py` (via `coach/coach_vision.py`) | `mcp/tools_coach_vision.py`, `coach/telegram_worker_lambda.py` (owner-only; no public projection) | cross_phase | n/v |
| `…SOURCE#fitness_tests` / `BATTERY#<YYYY-MM-DD>` | **the fitness test battery (#5078, epic #5051)** — one item per battery date: `tests` {test id -> `{value, unit, protocol_version, source: explicit, notes?}`} for the charter's `calibration.fitness_tests.tests` (`six_minute_walk` m, `treadmill_20min_fixed` bpm — mean heart rate over minutes 10-20 of a fixed-setting 20-minute treadmill, lower is better, `setting`/`rpe` beside it, compared only within one HR-regime marker and one setting (#5798); a Hevy-read test whose heart-rate join does not hold is `state: invalid`, `value: null`, `reason`; `bike_20min_rpe6` m, `dead_hang` s, `assisted_pull_up` lb of assistance — lower is better), `date`, `protocol_version`, `charter_version`, `recorded_at`, `tier`, `version`. Built by `training/fitness_tests.py::build_battery_record` (refuses an unknown test or a non-number); a second write on the same date merges. Hevy is the second reader (`fitness_tests.from_hevy`, a workout titled `FITNESS TESTS` or logging 3+ tests); the record wins per test. Cadence (`fitness_tests.due`: ok/due/overdue/missed, the due week = the program week closing each block) and trend are computed on read, never stored. **Tier 2 owner-only (`field_tiers.SOURCE_TIERS`)**. CROSS_PHASE: a hand-taken measurement on a fixed cadence, unrecomputable | `mcp/tools_fitness_tests.py::action_log` (`get_exercise_notes action='fitness_test'`, via `training/fitness_tests.py::write_record`) | `get_exercise_notes action='fitness_tests'`, the May tracker's `fitness_tests` section, the coach packet's `fitness_tests` field, the generator's test-day check (`fitness_tests.load_records_failsoft`) — all owner channels; no public projection | cross_phase | n/v (first row when the owner logs the first battery) |
| `…SOURCE#may_tracker` / `WEEK#<monday>` | **the weekly May tracker (#5073, C6, epic #5067)** — one row per Monday-Sunday Pacific week, built by `training/may_tracker.py::build_week` from the sanctioned reads in `mcp/tools_may_tracker.py`: `weight` (the 7-day and 28-day loss rate from `mcp.shared_quantities`, the charter band through `training.rate_band` in lb/wk AND % of bodyweight, `band_position_week`, the guidance-cap STATE only, and `target` — weeks to `governing_goal.target_date` and the linear projection at the 4-week rate and at the band), `waist` (latest tape row, `absent` until one exists), `steps` (`steps_resolver` days vs `steps.floor`/`steps.target`), `anchors` (the four core anchors via `plan_engine.anchor_e1rm_trend`), `volume` (`volume_priorities.sets_per_wk` vs `working_sets_by_muscle`; a key the count lacks is `absent` with its parent bucket as context), `fitness_tests` (#5078: `fitness_tests.trend` + `fitness_tests.due` over the `fitness_tests` BATTERY# record and Hevy — `{state, cadence {state ok|due|overdue|missed|unknown, due_program_week, due_on, due_on_is_estimate}, trend}`), `running_gate` (#5090: `training.run_onramp.gate_state` — `gate_state` closed/prep/held/open/unknown, `reason`, `line`, `gate_lb`, `prep_from_lb`, `lb_to_gate`, `lb_to_prep`, `walking` {met, needed, hours_per_wk, weeks[{week_start, hours, pain_flag, verdict}]} from `shared_quantities.walking_layer`'s walking modality and each week's lower-leg pain note, `holds_read`, `holds` (the `steps_ramp.lower_leg_holds` causes), `held_since`, and `onramp` — Stage 4 progress from `run_onramp.stage_progress` over his run/walk notes back to the charter's `onramp.history_from`: {level, last_level, sessions_at_level, needed, rpe_max, held, stage4_done, next, reason}, null when Hevy was not read), `triggers {status, fired[{id, level, condition, lever, evidence}], unevaluated}`, `charter_version`, `version`, `built_at`. Every value is a `{state: measured|absent|read_failed, value, source}` cell (ADR-104). Overwritten nightly for the newest COMPLETED week by the fail-soft leg on the nightly pre-draft run (`nightly_predraft._may_tracker_leg`); idempotent. **Tier 2 owner-only (`field_tiers.SOURCE_TIERS`)** — the target date and the band are owner-only by ruling; readers are the owner's MCP tool `get_may_tracker` and `may_tracker.latest_row` for the coach-context assembly (#5071); no `lambdas/web/` or `lambdas/emails/` module imports it (`tests/test_may_tracker_5073.py`). CROSS_PHASE: a trajectory toward a dated target spans the campaign | `mcp/tools_may_tracker.py::nightly_leg` (via `training/may_tracker.py::write_week`) | `mcp/tools_may_tracker.py::tool_get_may_tracker`, `training/may_tracker.py::latest_row` (owner-only; no public projection) | cross_phase | n/v (first row on the first nightly run after deploy) |
| `…SOURCE#weekly_checkin` / `WEEK#<sunday>`, `DECISION#<sunday>` | **the Sunday-morning transformation check-in (#6484, epic #6014; owner design approval 2026-11-30, C1-C3 with C3 amended)** — `WEEK#<sunday>`: one row per Sunday, built on the Saturday 19:00 Pacific run over data through Saturday by `training/weekly_checkin.py::evaluate` from the reads in `mcp/weekly_checkin_leg.py`, written ONCE (conditional put): `sunday`, `read_through` (the Saturday), `rule` (`unknown` \| `data_gap` \| `lean_risk` \| `behind` \| `hold`, first match), `week_read`, `pace` {`window_days` 28, `rate_lb_wk`, `rate_se_lb_wk`, `position` (`above` \| `in` \| `below` \| null) and `raw_position` through `training.pace.position`, `tolerance_lb_wk`, `tolerance_basis` (`slope_standard_error` \| `band_width_share`), `band_floor_lb_wk` / `band_ceiling_lb_wk` / `band_source` (`health.titration.band_for`), `rate14_position`, `excess_over_ceiling_lb_wk`}, `habits` {`food_under_floor`, `protein_short`, `recovery_down`, `rpe_drifting`: true \| false \| null = unknown}, `lean_risk_sundays`, `levers` [≤ the charter's `weekly_checkin.max_levers`: {`n`, `id` (the `weekly_checkin.LEVERS` registry), `rung`, `short`, `text`, `binds`}], `facts` [{`id`, `text`, `label`}], `unknowns` [{`id`, `why`}], `bullet` (the plan-card line — pace as in / above / below the band, never a weight), `titration_mode` (`direct` \| `proposal`), `read_errors`, `version`, `charter_version`, `built_at`, `tier: owner_only`. `DECISION#<sunday>`: his answer, written ONCE by `manage_weekly_checkin` action `answer`: `answers` [{`n`, `lever_id`, `answer` (`yes` \| `no` \| `none`), `binds` (yes only)}], `words` (his reply, ≤ 200 chars), `answered_on`, `rule`. A yes on `intake_step` applies the coming week's `nutrition_titration` proposal (`health.titration.apply_proposal`, proposal mode only); every other yes rides the coach context's `accepted_trials`. No answer = no row = no change. **Tier 2 owner-only (`field_tiers.SOURCE_TIERS`)**; no `lambdas/web/` or `lambdas/emails/` module imports it (`tests/test_weekly_checkin_6484.py`). CROSS_PHASE: the two-Sunday / three-Sunday streaks and the trial report read earlier rows | `mcp/weekly_checkin_leg.py::run` (the nightly pre-draft's Saturday leg, via `training/weekly_checkin_store.py::write_row`); `mcp/tools_weekly_checkin.py` (`DECISION#`, via `weekly_checkin_store.record_answer`) | `mcp/tools_weekly_checkin.py::tool_manage_weekly_checkin`, `training/coach_context.py::checkin_section` (via `mcp/plan_helpers.py::_weekly_checkin`), the next Sunday's evaluation, the calibration sweep's dead-man row (`weekly_checkin_store.calibration_row_from_table`) | cross_phase | n/v (first row the Saturday after deploy) |
| `…SOURCE#nutrition_titration` / `WEEK#<iso-monday>` | **the weekly calorie titration decision (#5096, epic #5091; seam #5095)** — one row per Monday-Sunday Pacific week, keyed on the ISO Monday of the week it governs and written BEFORE that week (Friday night; the weekend runs retry), once (conditional put — the first decision stands): `kcal` (= `new_target_kcal`, the week's calorie target; a hold carries the previous target forward), `band_low` / `band_high` (the charter's prescribed band when the target has not moved, else [max(base, any-day floor), max(base + lifting uplift, lifting-day floor)], `health.calorie_target.titrated_band`, #5794), `action` (`hold` \| `up` \| `down`), `step_kcal` (signed, \|step\| ≤ the charter's `nutrition.titration.max_step_kcal`), `base_kcal`, `position` (`below` \| `in` \| `above` the loss-rate band), `out_of_band_reads`, `reason_code` (`proposed_via_checkin` — #6484, the charter switch `weekly_checkin.titration_via_checkin` on: the step held as `proposed` {`action`, `step_kcal`, `new_target_kcal`, `reason_code`, `reason`, `kcal`} until his yes on the Sunday check-in applies it and stamps `approved_on` / `approved_via: weekly_checkin` \| `insufficient_data` \| `too_early` \| `in_band` \| `awaiting_confirmation` \| `spacing` \| `logs_before_first_step` \| `steps_first` \| `steps_unknown` \| `walking_first` \| `walking_first_wait` \| `at_minimum` \| `step_up` \| `step_down` \| `maintenance_week` \| `maintenance_in_trend` \| `reverse_diet_step` \| `reverse_diet_entry` \| `reverse_diet_settled` \| `reverse_diet_gaining`, #5107), `reason` (short words, no body numbers — the resolver carries it into `provenance`), `detail` (the trend against the band), `inputs` {`trend_lb_wk`, `trend_pct_bw`, `trend_provisional`, `band` {floor/ceiling lb/wk and % of bodyweight, `source`, `guidance_capped`}, `steps_avg`, `steps_floor`, `complete_log_days` (days at or above the redlines' dark-day line), `complete_days_trailing`, `expenditure_best_match`, `last_step_date`, `base_source`, `experiment_day`, `read_errors`}, `charter_version`, `engine_version`, `decided_on`, `tier: owner_only`; on a week a dated planned maintenance window touches (#5107, charter `nutrition.maintenance_weeks`) also `maintenance_dates` (the window's dates inside the week), `maintenance_label`, `maintenance_kcal` (the expenditure reconciliation's best-matching model; absent when no actionable estimate, with `warning`), `maintenance_basis`, `maintenance_band_low` / `maintenance_band_high`; for two weeks after a window ends `maintenance_grades` [{`label`, `start`, `end`, `state` (`pass` \| `fail` \| `pending` \| `unknown`), `start_date`, `start_weight_lb`, `end_date`, `end_weight_lb`, `change_lb`, `pass_band_lb`, `reason`}]. `health.calorie_target.resolve` reads it FIRST (on a listed maintenance date it serves `maintenance_kcal`, no lifting uplift) (inside a Lambda through `titration.lambda_default_reader`, cached 15 min; elsewhere only when a reader is injected) — it outranks the charter's `nutrition.calories.target_kcal` for its week — and the any-day floor still clamps it. | `mcp/titration_leg.py` (the nightly pre-draft's titration leg, deciding through `health/titration.py::decide`) | `health/calorie_target.py::resolve` (every calorie surface), the owner's nutrition-review email (`build_titration_html`), the next week's decision (spacing, consecutive reads), the calibration sweep's dead-man row (`titration.calibration_row_from_table`) | cross_phase | n/v (first row the Friday after deploy) |
| `…SOURCE#evening_checkin` / `DATE#<d>` | **the 20-second evening check-in (#5106, epic #5093)** — one row per Pacific evening (a reply before 04:00 PT keys to the previous evening): `hunger`, `stress`, `cravings` (each 0-4, the scale `log_evening_intake`'s count uses; any may be absent when logged partially from MCP), `mood` (0-4, 0 = rough / 4 = great, from evening-checkin@1.1.0 — #5123, owner ruling 2026-10-25; optional, a three-number reply leaves it absent and the row is still complete), `word` (one lower-case word, ≤ 24 letters), `source` (`telegram` \| `mcp`), `logged_at` (ISO UTC), `date`, `version`. A second answer overwrites the fields it names in place (UpdateItem, `ReturnValues=UPDATED_OLD`), never a second row. **Owner-only, no public projection** | `coach/evening_checkin.py::write` — the Telegram reply (`telegram-coach-worker`, `capture_reply`) and MCP `log_evening_intake` (`mcp/tools_lifestyle.py` via `evening_checkin.mcp_log`) | `health/checkin_intake_pairs.py` (the weekly correlation run), `coach/evening_checkin.py::decide` (skip the prompt when tonight is already logged), `coach/named_human_contact.py` (row presence only — platform use for the silence alert, #5125 R3), `compute/character_sheet_lambda.py` (`stress` only → Mind `stress_management`, held OUT of the published pillar score and never a named driver, #5129 — `health/character_privacy.py`), `health/mood_read.py::owner_read` (`stress`/`hunger`/`cravings`/`mood` only, never `word` — the mood read's fallback when the journal is under its 5-entry floor, rendered ONLY in the owner's Telegram mind-coach thread via `coach/coach_domain_facts.py`; the published orchestrator brief takes `mood_read.published_signal`, journal only, #5123), `coach/coach_domain_facts.py::_checkin_lines` (the same thread, #5126: the last 7 evenings' count, rating means and latest ratings, never `word`, beside the early-warning protocol), `health/early_warning.py::gather` (row presence only, #5121 — the `checkin_silence` signal of the owner-only early-warning flag) | raw_timeseries | n/v (first row after deploy) |
| `…SOURCE#checkin_intake_pairs` / `WEEK#<iso-week>` | **the weekly check-in → intake read (#5106)** — written by the Sunday correlation run beside (and APART from) the public `weekly_correlations` record: `pairs` (every joined day in the 90-day window: `date`, `hunger`, `stress`, `cravings`, `mood` (the check-in's own 0-4 rating, from checkin-intake-pairs@1.1.0; None when the evening left it out), `mood_valence`, `kcal`, `target_kcal` (THE resolver's), `kcal_over_target`, `protein_hit` 1/0, `last_meal_min`; an incomplete food log (under the titration rule's complete-log line) carries None intake, never a low day), `correlations` (per pair, the engine's own fields — `pearson_r`, `n_days`, `n_eff`, `ci95_low/high`, `p_value`, `p_value_fdr`, `fdr_significant` (BH across this family — from 1.1.0 eight pairs, the eighth `checkin_mood_vs_kcal_over_target` on the check-in's own mood), `interpretation`, `direction` — plus `verdict`, the plain words, 'too early to say' below the engine's minimum n), `n_checkin_days`, `complete_log_kcal`, `charter_version`, `engine_version`, `computed_at`, `tier: owner_only` | `compute/weekly_correlation_compute_lambda.py` → `health/checkin_intake_pairs.py::run` | MCP `get_intake_response` (`checkin_intake`, via `coach/intake_response.py`) | cross_phase | n/v (first row the Sunday after deploy) |
| `…SOURCE#checkin_intake_pairs` / `DATE#<d>` | **the next-morning check-in → intake day pair (#5211, carries #5106's "pairs are written daily" box)** — one row per settled Pacific day, written the NEXT morning (after 04:00 PT) by `scenario-explorer`'s optional step (12:10Z, no new schedule) and overwritten in place (same sk every run): `hunger`, `stress`, `cravings`, `mood` (the check-in's own 0-4 rating, from 1.1.0; it never sets `has_checkin`, which counts the three complete-check-in ratings), `mood_valence`, `kcal`, `target_kcal`, `kcal_over_target`, `protein_hit` 1/0, `last_meal_min` — the SAME `join_day` the weekly record uses (an unfinished or absent food log is None, never a low day) — plus `has_checkin` and `state` (`checkin` \| `no_checkin`: a day with no check-in still gets a row, the explicit absent marker the dead-man reads), `complete_log_kcal`, `engine_version`, `computed_at`, `tier: owner_only`. Dead-man: `checkin_pair:day_row_liveness` in `nudge_ledger_qa` (nightly qa-smoke) | `compute/scenario_explorer_lambda.py::_write_checkin_pair` → `health/checkin_intake_pairs.py::write_day` | `health/checkin_partner_view.py` (the partner letter's coarse weekly read, check-in keys only — #5125 R5) | cross_phase | n/v (first row the morning after deploy) |
| `…SOURCE#recall_embeddings` / `DOC#<kind>#<date>` | semantic-recall index (#1384, epic #1080): one item per corpus doc (kind ∈ chronicle/coach_output/journal). The Titan-v2 vector rides as a base64-packed float32 **String** attribute `emb` (compact ≈1.4 KB/256-dim, sidesteps float→Decimal); each item carries its source `cycle` stamp + `artifact_pk`/`artifact_sk` (resolves the precedent to a real record) + `text_sha` (backfill idempotency) + `link`/`snippet`. **cross_phase on purpose** — cross-reset recall is the whole point, so the index survives resets and is read by a RAW query (no phase filter). NO vector DB, NO GSI (ADR-103) — re-examined against DynamoDB native vector search at GA and deliberately kept, with the measurements and a numeric revisit trigger in **ADR-150**: the small corpus loads in one Query, cosine is brute-forced in-Lambda | `lambdas/ai/recall_indexer.py` at PUBLISH (`chronicle_approve` + the direct-publish path — the corpus had no automated writer at all until then, and froze for 18 days), `deploy/backfill_recall_embeddings.py` (bulk catch-up), `bedrock_client.embed_text` | `lambdas/ai/semantic_recall.py` (coach precedent line in `ai_calls`; chronicle recall card rendered on the published post by `chronicle_render`), `lambdas/operational/recall_freshness_qa.py` (nightly: every published installment must be indexed) | cross_phase | live (17 rows at 2026-08-08; publish-time writer added) |

### Derived intelligence (EXPERIMENT_SCOPED — tagged + tombstoned + cycle-stamped at reset)

| family (pk / sk) | what it holds | writer | readers | live? |
|---|---|---|---|---|
| `…SOURCE#character_sheet` / `DATE#<d>` | daily character sheet (see `docs/engines/CHARACTER.md`) | `compute/character_sheet_lambda.py` | MCP `get_character`, site_api | ✓ |
| `…SOURCE#habit_scores` / `DATE#<d>` | tiered habit compliance detail | `compute/daily_metrics_compute_lambda.py` | tools_habits, character gather | ✓ |
| `…SOURCE#computed_metrics` / `DATE#<d>` | day grade + readiness + TSB + baselines (see `docs/engines/READINESS.md`) | `compute/daily_metrics_compute_lambda.py` | daily brief, site_api_vitals, MCP readiness | ✓ |
| `…SOURCE#computed_insights` / `DATE#<d>` | pre-computed daily insight | `compute/daily_insight_compute_lambda.py` | daily brief | n/v |
| `…SOURCE#early_warning_flag` / `DATE#<d>` | **the relapse early-warning flag (#5121, epic #5120)** — one row per evaluated day (the insight run's target day), overwritten on a re-run: `active` (bool — `min_signals` or more markers together; one alone never), `markers` (the active ids: the four pre-#5121 markers `journal_sparse` / `nutrition_gap` / `habit_declining` / `recovery_sliding` and the six cadence signals `weigh_in_cadence` / `food_log_gap` / `step_drop` / `checkin_silence` / `weight_reversal` / `sessions_below_plan`), `evidence` {marker id -> one plain line, for every evaluated signal, fired or not}, `unevaluated` (signals with no threshold or no data in the lookback — absent, never silent), `min_signals`, `charter_version` (the `early_warning` block's charter), `tier: owner_only`, `version`, `date`, plus `tag_record`'s `phase`/`run_id`/`computed_at`. Written every run so an inactive day ends an episode. **Tier 2 owner-only (`field_tiers.SOURCE_TIERS`)** — never in the shared brief context (`ai_context_block`) | `compute/daily_insight_compute_lambda.py` step 5c (`health/early_warning.py::run`) | `coach/coach_event_triggers.py::detect_early_warning` (the response owner's one Telegram text per episode, `failure_mode.response_owner`), `coach/coach_domain_facts.py::_mind_pack` (the mind coach's own thread) — owner channels only; no web, email, content or site-generator module (`tests/test_relapse_early_warning_5121.py`) | experiment_scoped | n/v (first row on the first insight run after deploy) |
| `…SOURCE#illness_triad_flag` / `DATE#<night>` | **the early-illness / overload triad flag (#4978, epic #4967)** — one row per evaluated night (the newest Whoop night on or the day before the anomaly detector's run), overwritten on a re-run: `active` (bool — `min_legs` or more legs up together; one alone never), `up` (the leg ids that rose: `rhr_up` / `temp_up` / `resp_up`), `legs` {leg -> `state` (`up` \| `normal` \| `unevaluated` \| `re-baselining`), `source` (`whoop` or `metric_truth:rhr_bpm`), and when scored `value`, `baseline`, `deviation`, `min_rise` (Decimal) and `baseline_n` (int)}, `evidence` {leg -> one line}, `corroboration` {leg -> the Apple Watch twin against its own baseline, reported, never counted}, `min_legs`, `rigor` (the heuristic-flag label), `charter_version`, `tier` (`owner_only`), `version`, plus the `tag_record` phase/run stamp. Thresholds are the charter's `illness_triad` block. **Owner-only** (`privacy.field_tiers`); never in the `anomalies` row or the anomaly mail | `health/illness_triad.py` (run by `emails/anomaly_detector_lambda.py`) | `coach.coach_domain_facts._physical_pack` (the Performance coach's own Telegram thread) | n/v |
| `…SOURCE#achievements` / `BADGE#<badge_id>` | **the achievement first-earn ledger (#1624)** — one row per badge the first time its condition is met, carrying `badge_id`, `label`, `earned_date`, `basis` (the measured values that satisfied it) and the write-time phase/cycle stamp. EXPERIMENT_SCOPED, not cross-phase: every badge condition is evaluated over phase-filtered current-cycle data (the Tier-0 streak restarts at 0, the character level returns to 1), so a first-earn carried across a reset would keep asserting "Week Warrior, earned 2026-03-14" while the same endpoint hides the streak that earned it. Tombstoned + cycle-stamped at reset, never deleted, so cycle N's badges stay navigable in the archive | `compute/daily_metrics_compute_lambda.py` via `health/achievement_rules.py::persist_first_earns` | `web/site_api_journey.py` | ✓ |
| `…SOURCE#insights` / `INSIGHT#<ts>#<digest_type>` | saved insights | `lambdas/content/insight_writer.py`, MCP `save_insight` | site_api_intelligence, `get_insights` | ✓ |
| `…SOURCE#hypotheses` / `HYPOTHESIS#<ISO-ts>` | pre-registered hypotheses + deterministic verdicts (see `docs/engines/HYPOTHESIS.md`) | `compute/hypothesis_engine_lambda.py` | `/api/hypotheses`, `get_hypotheses`, challenge generator | ✓ |
| `…SOURCE#forecast` / `FORECAST#<target>#<metric>#h<h>` (legacy `DATE#<d>` rows also live; `PRESCRIPTION#<week-end>` since #3712) | daily EWMA expectations (#541) + the weekly prescription bet (#3712) | `compute/forecast_engine_lambda.py`, `compute/episode_detect_lambda.py` | site_api_data, `get_predictions`, `get_benchmark(view="forecast")` | ✓ |
| `…SOURCE#state_of_matthew` / `DATE#<d>` | weekly narrated synthesis (#552) | `compute/state_of_matthew_lambda.py` | site, brief | ✓ |
| `…SOURCE#adaptive_mode` / `DATE#<d>` | daily adaptive coaching mode | `compute/adaptive_mode_lambda.py` | `get_adaptive_mode`, orchestrator | ✓ |
| `…SOURCE#engagement_state` / `STATE#current`, `DATE#<d>` | presence / quiet-stretch state: `presence_class` + `severity` ladder `none\|soft\|loud\|alarm` (#914/#921) + per-channel `channel_detail.<source>.dropout_streak_days` + `experiment_window_start` (#955: manual-channel windows clamp at genesis — pre-genesis logs out-of-window, gaps anchor at genesis, `_detect_return` never crosses the boundary; wearables/weight/travel stay cross-cycle); channels are the `engagement_channel` facet in `lambdas/ingestion/source_registry.py` (incl. withings `measurement`); feeds #913 neglect decay + `engagement_core.presence_prompt_block` (injected into all narrative prompts, deterministic acknowledgment gate à la ADR-108) | `compute/adaptive_mode_lambda.py` | character_sheet_lambda, narrative prompt builders (via `engagement_core`), site_api_ai | ✓ |
| `…SOURCE#{circadian, anomalies, scenarios, nutrition_review, centenarian_progress}` / `DATE#<d>` | per-domain daily/periodic computes | respective compute/email lambdas | site_api, MCP | ✓ (anomalies, scenarios) |
| `…SOURCE#weekly_correlations` / `WEEK#<w>` | weekly cross-metric correlations | `compute/weekly_correlation_compute_lambda.py` | site_api_correlation | ✓ |
| `…SOURCE#public_corrections` / `CORRECTION#<method version>` | the PUBLIC correction ledger of the scoring methods (owner rulings 2026-11-05/06): method versions, effective date, recalculation date, one list of reason categories, the correction notice, and per-date before/after rows of PUBLIC-method values only (`before` = the public method as if habit results had stayed unavailable). No method-1 value, no per-date reason: it cannot identify private activity (`lambdas/health/public_corrections.py`) | `scripts/backfill_public_variant.py --apply` | `/api/character_config` (`public_method.correction`) | cross_phase | n/v (first row on apply) |
| `…SOURCE#what_changed` / `SNAPSHOT#current`, `MONTH#<m>`, `STATE#first_seen` | SS-08 monthly delta + first-seen ledger | SS-08 compute | site_api_ai | ✓ |
| `…SOURCE#chronicle` / `DATE#<d>`, `WEEK#<w>` | the Wednesday chronicle narrative. **Invariant (#2367): the sk is the row's IDENTITY; the `date` attribute is display/as-of and MAY be rewritten by the ADR-077 `--keep-chronicle` carry-forward** — a carried lead-in keeps its sk, gets a new `date`, and is stamped `redated_at`/`redated_from_sk` (+ re-stamped `cycle`, phase=experiment, no tombstone — a shape no other chronicle row has). A `date`≠sk row WITHOUT `redated_from_sk` is drift (the #2352 wrong-accusation class); key freshness/identity logic on the sk, never the attribute. Enforced nightly by `check_chronicle_sk_date_invariant` (qa-smoke). **`status`** is `draft` · `changes_requested` · `published` · `retired` (#6178: set only by an owner-approved write; nothing publishes a retired row — the approve link, the stale sweep and `autopublish_audit` all refuse it). `publish_hold` is `craft_hold` or `legacy_hold` (a legacy-writer draft; `CHRONICLE_LEGACY_ELIGIBLE` decides whether it can become approvable). | `emails/wednesday_chronicle_lambda.py`; carry-forward: `deploy/restart_chronicle_handler.py::untombstone_and_redate` | chronicle sender, site_writer | ✓ |
| `…SOURCE#chronicle` / `PRIOR_EDITION#<date>#<generated_at>#<sha16>` | **a whole earlier edition of an installment row, kept before a regeneration replaced it** (#6664, owner decision 2026-12-13: "append-only historical editions so regeneration never silently overwrites the only original"). `source: chronicle_prior_edition`, `edition_of_sk` (the `DATE#` row), `preserved_at`, `preserved_reason` (`regeneration (force)` · `regeneration over a <status> row`), `preserved_sha256` (canonical SHA-256 of the kept item; `<sha16>` in the sk is its prefix, so the sk is content-addressed), `preserved_item` (the ENTIRE prior item as a map — its own `generated_at`, `generation_provenance_json`, approval decision and `revisions` included; restore = put it back). **Write-once** (`attribute_not_exists(sk)`), read back and compared before the row is written; if it cannot be written or does not read back equal, `PreservationFailed` and the row is not touched. The copy is a sibling, not a list entry, because desk rows measure ~120-128 KB and the 400 KB item limit would be crossed by the second regeneration inside the row. Nested one level so a restart tagger's top-level `phase`/`tombstone` stamp never edits the copy. Sorts after `DATE#`; every installment reader keys on `DATE#`, so it lists nowhere. **TIER_INTERNAL, never served** | `emails/chronicle_store.py::store_installment` via `content/chronicle_preservation.py::preserve_prior_edition` | none (owner recovery only) | experiment_scoped (rides the chronicle partition) | live after deploy |
| `…SOURCE#chronicle` / `EVIDENCE#<week end>#<sha16>` | **the input an installment's writer was handed, kept once** (#6664, owner decision 2026-12-14: "store the private evidence pack alongside each installment, write-once/versioned"). `source: chronicle_evidence`, `schema` (`chronicle-evidence/v1`), `evidence_of_sk` (the `DATE#` row), `week_end`, `week_number`, `kind` (`desk_dossier` · `legacy_user_message` · `legacy_user_message_rebuilt` when the week's text came from the raw cache), `encoding` (the canonical-JSON form name, or `text/utf-8`), `sha256` (of `evidence_json`'s UTF-8 bytes; `<sha16>` in the sk is its prefix, so the sk is content-addressed), `bytes`, `kept_at`, `evidence_json` (desk: the dossier as canonical JSON, whose SHA-256 equals the row's `generation_provenance_json.source_fingerprint.sha256`; legacy: the user message as sent, whose SHA-256 equals `prompts.user_message`). Holds only what the writer was already given (weekly aggregates, per-day figures, plan, roster, watermarks; ~21 KB for a desk week) — never the journal, which no writer input contains, and not the previous installments, which are their own rows. **Write-once** (`attribute_not_exists(sk)`) and read back before the row is written: a regeneration from a changed input adds a second record and never replaces the first; a re-run from the same input finds its record. A pack that cannot be kept (write failure, unequal read-back, over 250,000 bytes) is logged and **never refuses the installment** — the row's `evidence_ref.stored` is then `false`. Sorts after `DATE#`; every installment reader keys on `DATE#`, so it lists nowhere. Rides the weekly table export like every row of the partition. **TIER_INTERNAL, never served** | `emails/chronicle_store.py::store_installment` via `content/chronicle_preservation.py::keep_evidence` | none (owner recovery only) | experiment_scoped (rides the chronicle partition) | live after deploy |
| `…SOURCE#chronicle` / `CHAPTER_CORRECTION#<chapter_id>#<correction_id>` | **a dated public correction or qualification to a published chapter** (#6177, owner rulings 2026-11-22 §3/§7): `record_type: chapter_correction`, `chapter_id` (v9 id, `week-NN`), `correction_id`, `kind` (`correction`\|`qualification`), `published_said`, `record_shows`, `evidence`, `supersedes`, `proposed_at`/`proposed_via`; on approval only: `approvals [{by: owner, at, on, via, note}]`, `approved_at`, `dated_on`, `signature` ("<Kind>, <date> — Average Joe Matt editorial record", computed; never a persona). **Append-only**: written once under `attribute_not_exists(sk)`, approved once (`size(approvals) = 0`), the statement never updated, never deleted; a later record `supersedes` an earlier one, both stay served. Public ONLY when approved (`content.chapter_corrections.public_view`). The chronicle row and its pages are never touched. #6193: an owner-approved `chapter_correction_text_withheld` record at `CHAPTER_CORRECTION#<chapter_id>#<correction_id>#text-withheld` (`withheld_at`, `withheld_on`, `approvals`) withholds a SUPERSEDED correction's `published_said`/`record_shows`/`evidence` from the public view (served `text_withheld: true`); the correction record is never edited | `mcp/tools_chapter_corrections.py` (`manage_chapter_corrections`, the only writer) | `/api/chapters` `corrections` (`web/site_api_chapters.py`) → `scripts/publish_snapshot_chapter_corrections.py` → `/story/<id>/`, `/story/`, `scripts/v4_build_rss.py` | experiment_scoped (rides the chronicle partition) | live after deploy |
| `…SOURCE#chronicle` / `CHAPTER_EDITION#<chapter_id>#01` · `#NN` (NN ≥ 02) · `#01#archival#NN` | **second editions of a published chapter** (#6193, owner ruling 2026-11-22 §3), three record types in one sk family: `chapter_edition_original` (`#01`, the first edition's private evidence pointer — `row_sk`, `backup_prefix` under `backups/chronicle-editions/`, `objects [{source, backup_key, sha256}]`, `backed_up_at`; no text), `chapter_edition` (`#NN`: `edition`, `text` (markdown), `text_sha256`, `first_published`, `carries` [correction ids], `proposed_at`/`proposed_via`; on approval only `approvals [{by: owner, at, on, via, note, sha256}]` (bound to `text_sha256`), `approved_at`, `revised_on`, `signature` ("<Ordinal> edition, revised <date> — Average Joe Matt editorial record", computed)), `chapter_edition_archival` (`#01#archival#NN`: `archival_id`, `text`, `text_sha256`, `as_of` (optional day the rendered text stood), `proposed_at`; on approval `approvals`, `approved_at`, `approved_on`), `chapter_edition_restore_check` (`#01#restore`: `backup_prefix`, `objects [{backup_key, sha256}]`, `row_rebuilt: true`, `verified_at` — the passed restore rehearsal, written once by the backup script; no edition is approved or served without it), `chapter_edition_anchor` (`#anchor#<correction_id>`: `correction_id`, `passage` (the exact opening words), `proposed_at`; on approval `approvals`, `approved_at`, `approved_on` — places that approved correction beside its passage on the archival page; the correction itself is unchanged), `chapter_edition_withdrawal` (`<target sk>#withdrawn`: `kind` edition|archival, `number`, `withdrawn_at`, `withdrawn_on`, `approvals [{by: owner, …}]` — the owner's per-chapter rollback, #6193 B7). **Append-only**: written once (`attribute_not_exists(sk)`), approved once (`size(approvals) = 0`), text never updated, never deleted. Public ONLY with `chapter_editions.LIVE` True, owner-approved, after the `#01` backup, and through every publication gate (`content.chapter_editions.public_view`). The chronicle row, its journal page and the feed manifest are never touched | `mcp/tools_chapter_corrections.py` (`manage_chapter_corrections` edition actions) for `#NN` and archival rows; `scripts/chronicle_edition_backup.py` (owner-attended) for `#01` | `/api/chapters` `editions` (switch on only) → `scripts/publish_snapshot_chapter_editions.py` → `/story/<id>/` (the edition), `/story/<id>/first-edition/` (approved archival only; noindex) | experiment_scoped (rides the chronicle partition) | dark (`LIVE = False`) |
| `…SOURCE#chronicle` / `MISSED#<week end>` | **a Chronicle week that was not written** (#6664, owner decisions 2026-12-13): `record_type: missed_installment`, `status: missed` (never `published`/`draft`), `week_end`, `reason` (`budget_hard_stop` · `generation_failed` · `not_generated`), `detail` (the generator's exit code, e.g. `ai_error`, `story_door_hold`, or why the heartbeat recorded it), `detected_at`, `detected_by`, optional `week_number`. No title, text or figures. **Written once** (`attribute_not_exists(sk)`), never when a visible `DATE#` row exists for the week, never updated or deleted; a later installment for the week is a different key and wins. No past week is recorded automatically. A key shape, not a flag: every installment reader selects by `DATE#` (BETWEEN, begins_with, get_item), which `MISSED#` sorts outside; the one whole-partition reader (`ask_retrieval.coverage_gaps`) keeps `DATE#` + `status=published` only | `emails/wednesday_chronicle_lambda.py` (hard stop, failure, withheld text) and `emails/chronicle_email_sender_lambda.py` (no row and no record once the generation window closed), both through `emails/chronicle_heartbeat.record_missed` (`update_item`) | `scripts/hooks/session_preflight.py` (the boot line); no site, API, email or continuity reader (`tests/test_chronicle_missed_week_6664.py`) | experiment_scoped (rides the chronicle partition; unstamped at write, dated by its key at a restart) | live after deploy |
| `…SOURCE#recap_cards` / `DATE#<d>` | the daily recap card's picker record (#3741): `chosen`, every losing candidate's score, `absent_sources`, the privacy verdict, `delivered{telegram,email}`, `s3_key`, `outcome` (`sent`\|`rendered`\|`no_signal`\|`held`\|`blocked`). Written on EVERY run including the days that produce no card — 'a different card every day' is provable from this row, and 'no card' is explicable from it. The PNG lives at `recap/<d>.png` — a prefix with no CloudFront behaviour AND no anonymous read, because the card is private until the owner posts it (ADR-140 rule 5). It first shipped to `generated/recap/`, where `PublicReadGenerated` made every card world-readable at a date-derivable key; 'no CloudFront route' was asserted, and was never the property that mattered (2026-09-14, the #3559 class one prefix over). | `web/recap_card_lambda.py` | — (owner-facing; Telegram + email) | n/v |
| `…SOURCE#qa_hook_matrix` / `DATE#<d>` | the nightly hook-liveness matrix (#3615/#4015): one row per PT day keyed by `cycle_day`, the (hook × downstream artifact) liveness cells the qa-smoke `hooks:liveness_matrix` leg wrote that night. SYSTEM_STATE (ADR-077 ruling 2026-09-22): an operational instrument's own output, regenerated nightly, never evidence about the experiment — survives a reset, read genesis-anchored | `operational/hook_liveness_qa.py` (inside `qa_smoke_lambda`) | qa-smoke email, `check_alarm_citations` | n/v |
| `…SOURCE#progress_photos` / `DATE#<d>#<pose>` | the progress-photo index row (#3758): `pose` (front\|side\|back), `s3_key`, `bytes`, `sha256`, `telegram_file_unique_id`, `week_n`, `source_channel: telegram`. **Tier 2, owner-only (#3757/#3782)** — registered before the first byte could be stored, per ADR-154's ordering. The JPEG itself lives at `raw/matthew/progress_photos/<YYYY>/<MM>/<YYYY-MM-DD>-<pose>.jpg`; `raw/*` carries no anonymous `Allow` in the bucket policy (since 2026-11-04 they are `site/*` and the CloudFront-routed paths under `generated/`; `blog/*` and the rest of `generated/` lost theirs) and no CloudFront behaviour. The DATE in the LEAF is load-bearing — the registry's first draft said `<pose>.jpg`, which under `date-tree` overwrites every week of a month with the last. Idempotent on `telegram_file_unique_id`: a re-send is a no-op, a genuinely different file for the same day and pose is a retake and replaces it. | `coach/progress_capture.py` (via `telegram-worker`) | — (owner-only; no public projection) | n/v |
| `…SOURCE#clinical` / `EVENT#<date>#<slug>`, `MED#<slug>`, `ECG#<YYYY-MM-DDTHH:MM:SS>#<device>`, `LABS#<date>`, `HISTORY#<date>`, `GUIDANCE#current`, `PRIORITIES#current`, `APPT#<date>#<slug>`, `DOC#<date>#<slug>` | **the owner clinical record (ADR-155 amendment, 2026-10-12)** — `EVENT#`: a diagnosis or clinical event (`type`, `date`, `title`, `status`, free-form detail fields such as `interpretation`/`presentation`, optional `source_file`/`s3_key`); `MED#`: a medication (`name`, `dose`, `frequency`, `status` — rendered when `active`/`paused`; OPTIONAL temporal fields, #6407, read only through `health/medication_record.py`: `start_date`/`end_date` (the EFFECTIVE dates), `date_precision` (`exact` \| `approximate` \| `unknown`), `dose_changes` (`[{effective_date, dose, date_precision, recorded_at}]`), `provenance`, `recorded_at` (when the platform learned of the record — set once by the loader and kept on every reload, where `updated_at` moves), `end_recorded_at`, `changes_hr_baseline` (the owner's statement that it bears on heart-rate numbers; opens or extends a `health/hr_regime.py` regime). A row without them reads `date_precision: unknown`: no date is inferred from any other field or source. A change is known at an instant only if it was recorded at or before it, whatever its effective date. Never public-eligible); `ECG#`: one consumer-device recording (`recorded_at_local`, `tz`, `device`, `lead_config`, `verdict`, `avg_hr_bpm`, `source_file`, `sha256`, `s3_key`); `LABS#`: a clinical lab panel (`collection_date`, `biomarkers` in the `labs` per-marker shape `value`/`unit`/`ref_text`/`flag`/`category`); `HISTORY#`: an intake history questionnaire; `GUIDANCE#current`: the clinicians' standing `rules` for coaches (full, owner channel) and neutrally-worded `public_rules` (the only part a published-surface coach sees) with `effective`/`review_after`; `PRIORITIES#current` (#5111): `text` (a few plain lines naming what the owner-only coach context should weight), `updated_at` — `TIER_INTERNAL`, owner channel only, read by `training/lab_priorities.py` from the clinical rows a caller already holds (or, for the owner's Telegram training and nutrition threads, one `sk, text, updated_at` projection of the partition that also yields the `LABS#` draw dates for the next-draw line, #5111) and never by a published surface; written from `lab_priorities{}` in the `load_clinical_record.py` input. `APPT#` (#5059): a logged appointment (`date`, optional `kind`/`title`) — only the sort-key date is read, by `health/guidance_freshness.py`, which flags a `GUIDANCE#current.effective` older than the latest appointment on or before today (reference only, never a gate on intensity); `DOC#`: an index row per source document (`file`, `kind`, `s3_key`, `content_type`, `sha256`, `bytes`; the bytes stay in S3). Every row carries `source: clinical`, `schema_version: 1`, `updated_at`. Source documents at `raw/matthew/clinical/<YYYY-MM-DD>/<filename>`. **`TIER_INTERNAL` — never public; admitted to coach AI context by owner ruling.** No clinical value is ever committed: the data file lives outside the repo. | `scripts/load_clinical_record.py --apply` (owner-run; no lambda writes it) | `health/clinical_facts.py` → daily-brief coach inputs, expert-analyzer shared prompt, Telegram coach domain facts; `health/guidance_freshness.py` → `plan_next_session` `constraint_block.guidance_freshness` + the coach packet (owner channel, #5059); MCP raw-data tools | cross_phase | n/v |
| `…SOURCE#clinical` / `RHYTHM#ECG#<YYYY-MM-DDTHH:MM:SS>#<device-slug>`, `RHYTHM#HRNOTIF#<YYYY-MM-DDTHH:MM:SS>#<kind>`, `RHYTHM#MEDLOG#<YYYY-MM-DDTHH:MM:SS>#<name-hash10>` | **the owner-only heart-rhythm event channel (#4972, owner ruling (c) 2026-10-17)** — watch ECG results, high/low/irregular/hypertension heart-rate notifications and the medication log; field reference: "clinical — heart-rhythm event channel" below. The local wall-clock timestamp is the event's own (HAE sends it with its offset); the medication key carries a hash of the name, never the name. **Every channel field is `TIER_OWNER_ONLY`** (`field_tiers.FIELD_TIERS["clinical"]`) — stricter than the partition's `TIER_INTERNAL`: no AI narrative context, no public surface, stripped by the MCP row dumpers. Conditional put — first write wins, a re-delivery is a counted duplicate. | `ingestion/health_auto_export_lambda.py` → `health/rhythm_channel.py` → `clinical_facts.put_channel_rows` (the one lambda-side writer of the partition; refuses any non-`RHYTHM#` key) | `rhythm_channel.read_events` → `health/rhythm_owner.py` (neutral events; counts with n + window) → the daily brief email's owner-only section (`emails/brief_lines.py`). NOT rendered by `clinical_facts` (it also feeds published prompts); MCP raw-data tools see the row with every channel field stripped | cross_phase | n/v |
| `…SOURCE#panelcast` / — | The Panel podcast series state | `emails/coach_panel_podcast_lambda.py` | podcast lambdas | n/v |
| `…SOURCE#experiments` / `EXP#<id>` | experiment records | MCP `create_experiment`/`end_experiment` | site_api_vitals/social, `list_experiments` | ✓ |
| `…SOURCE#challenges` / `CHALLENGE#<slug>_<date>` | challenge records; `daily_checkins` is the OWNER's list (#6087: written only by the MCP tool `log_challenge_checkin`, `source: owner_mcp`, a version-conditioned same-date replace; an entry tagged `source: website` by the retired anonymous door is never served or counted) | `intelligence/challenge_generator_lambda.py`, `mcp/tools_challenges.py` | site_api_social (read-only), `achievement_rules` | ✓ |
| `…SOURCE#protocols` / `PROTOCOL#<id>` | protocol registry (the levers). **`spawned_by` is REQUIRED (#3621)** — a `HYPOTHESIS#<id>` the lever came out of, or the exact label `pre-platform / literature` meaning no platform hypothesis spawned it; `origin` keeps the prose about why the lever exists and is a separate field. Refused at the write by `experiment/protocol_levers.py::build_protocol_item`; the same predicate grades `site/config/protocols.json` (the S3 fallback `/api/protocols` serves). The named MCP writers (`create/update/retire_protocol`) were pruned by #395 and no longer exist. | `experiment/protocol_levers.py` via `deploy/seed_protocols.py` (the one write path) | site_api_protocols `/api/protocols` | ✓ |
| `…SOURCE#field_notes` / `WEEK#<iso-week>` | weekly field notes | `intelligence/field_notes_lambda.py` | chronicle, `get_field_notes` | ✓ |
| `…SOURCE#diary_reactions` / `DATE#<d>#<channel>#<entry_uid>` | one short coach reaction per thing Matthew said — a **V3-consented** Video Diary / Solo Recording entry (#1574) **or** a membrane-cleared public social post (#1675): `coach_id`/`coach_name`, `reaction`, `tone`, `theme` (the 8-way laundered public theme), `tier` (`allude`\|`quote`), `kind` (`diary`\|`social`), `entry_date`, `entry_uid`, optional cleared `quote`, and (social) `post_url`. The source record NEVER lands here — `lambdas/privacy/diary_consent.py` (diary) / `lambdas/privacy/social_consent.py` (social) reduces it to a leak-proof public context before generation. `entry_uid` = the #476/E-6 stable page suffix for a diary entry, the `post_id` for a social post, so two same-day records on one channel keep separate rows (#1756 fixed the collision) | `coach/coach_diary_reaction.py::store_reaction`, triggered inline per enriched record by `ingestion/journal_enrichment_lambda.py` (#1756) and `ingestion/social_enrichment_lambda.py` (#1675) — gate- + budget-gated, idempotent, fail-open | `/api/diary_reactions` → lab-notes | n/v (fires on the first consented diary entry / cleared post) |
| `…SOURCE#diary_claims` / `PREDICTION#<stated_date>#<slug>` | **the on-tape claims ledger** (#1841) — falsifiable claims the SUBJECT made on camera, in the canonical `PREDICTION#` record shape. **PRIVATE** (`visibility: "private"`) — no public surface reads this partition. Full field table in the "on-tape claims ledger" section below | MCP `manage_diary_claims` (`action='log'`) via `lambdas/privacy/diary_claims.py::admit_claim` — the deterministic gate; **graded** by `coach/coach_prediction_evaluator.py` (same scan, same code, same statuses as coach predictions); the four #5089 charter predictions (`source: charter_build`, `status: observation`) are graded instead by the block retro (`scripts/training_block_retro.py store --apply`, #5079), which sets `status` and `block_retro_grade` | MCP `manage_diary_claims` (`due`/`list`), `get_predictions` | n/v (fires on the first consented on-tape claim) |
| `…SOURCE#public_forecast` / `PREDICTION#pred_<cycle YYYYMMDD>_forecast_<rule>` | **the rules-based platform forecast** (#6156; owner ruling 2026-11-22 §5) — deterministic NUMBER calls from public series only, ONE a week in the pilot (`public_forecast_policy.FORECASTS_PER_CYCLE = 1`, weight), in the canonical `PREDICTION#` shape with `coach_id: ""` (never a coach's record, never the coaches-versus-guess sample, never a calibration total). Beside the canonical fields: `source: public_forecast`, `record: platform_forecast`, `label: rules-based platform forecast`, `author: forecast_rule`, `author_words: Rules-based platform forecast`, `forecast_cycle`, `rule_id`, `scoring {rule: closer_than_nothing_changes, version: 1, words, frozen_at: filing}`, `model {id, version, kind: deterministic_rule, method, words, prompt_version: null, prompt_version_note}`, `lineage {public_only, route: /api/series, url, metric, field, source_id, unit, served_as_of, window, n, readings [[day, value]], sha256}`, `baseline_at_filing {rule: nothing_changes, version, words, filed_value, filed_on, guess}`, `evaluation_rule` (the sentence), `submission_window {opens, closes, result_due, rule}`. The frozen `evaluation` is a `point` spec WITHOUT `tolerance`/`tolerance_rule` and with `scoring: closer_than_nothing_changes`, `scoring_version: 1`, `baseline_value`, `baseline_on`: the grader confirms it iff the forecast is strictly closer to the target-day reading than `baseline_value` (a tie is refuted), and stamps `baseline.right` as the complement — coach calls (no `scoring`) grade exactly as before. Written ONCE (`attribute_not_exists(sk)`): `created_at` is immutable. Classified PRIVATE (`public_forecast_dark`) by `common/prediction_publication.py` while `common/public_forecast_policy.STREAM_LIVE` is False | `coach/public_forecast.py::run`, riding the Monday `{"mode": "public_brief"}` run of `coach-history-summarizer` — files only when `STREAM_LIVE` AND SSM `/life-platform/public-forecast` = `on`; **graded** by `coach/coach_prediction_evaluator.py` (same scan as diary claims) | `/api/platform_forecasts` (`web/site_api_platform_forecasts.py`, empty while dark) → `www` `/system/forecasts/<id>/`; the reader-call door as `forecast:<prediction id>`; `scripts/public_forecast_dry_run.py`, `scripts/public_forecast_backtest.py` (public data, write nothing) | n/v (off: both switches default off) |
| `…SOURCE#public_forecast` / `RUN#<cycle>` | the forecast run's outcome per rule for the cycle (the dead-man's input), overwritten by a re-run | `coach/public_brief.py::handle_event` → `coach/public_forecast.py::stamp` | `operational/public_brief_qa.py::check_public_forecast_liveness` | n/v |
| `…SOURCE#structured_predictions` / `ROUND#<round day>` | **a structured prediction round, method 2** (#6408) — one row per weekly round day, the complete frozen record: `status` (`filed`, `not_filed` or `missed`), `reason`, `findings` (a `not_filed` row's validation findings, at most 30, never an answer), `method_version`, `registry_version`, `registry_sha256`, `round_id`, `filed_on` (the round day), `forecaster_id`, `filed_at`, `data_through`, `evidence` (the public-eligible series shown to the forecaster), `evidence_sha256`, `evidence_view`, `model {route, name, id, reported}`, `prompt_version`, `prompt_sha256`, `shakedown` (frozen at filing: a shakedown round enters no scored result), `questions` (a frozen copy of every question row), `not_asked {question id: reason}`, `round_sha256`, `usage {calls, input_tokens, output_tokens, cost_usd}` (the month's allowance is summed from this), `provenance`. Create-only (`attribute_not_exists(sk)`): a round day is decided once. **CROSS_PHASE** (owner decision 2026-11-29): a restart never tags, wipes or hides it | `coach/structured_round.py::run` (off: `common/structured_prediction_policy.ROUND_LIVE`, SSM `/life-platform/structured-predictions`) | `coach/structured_round.py` (idempotence, row repair, `month_spend`); `web/site_api_structured.py::public_record` (unrouted; `public_view` only) | n/v |
| `…SOURCE#structured_predictions` / `ROUND#<round day>#Q#<question id>` | **one answer to one registry question** (`coach/structured_registry.py`) — `round_id`, `forecaster_id`, `method_version`, `registry_version`, `question_id`, `question`, `family`, `primary`, `metric`, `source`, `unit`, `horizon`, `target {kind, window_start, window_end, min_days, line, baseline}`, `answer_type`, `answer` (`{q10, q50, q90}` or `{probability}`), `threshold`, `references` (each APPLICABLE reference's answer, frozen; never a partial set), `references_shown`, `designated_reference`, `resolution_rule`, `void_rule`, `resolves_from`, `void_from`, `contamination` (`indirect` / `direct`), `blinded`, `completeness` (a nutrition question: the shared complete-day rule, `health.nutrition_logging.complete_logs`; a stampless row is not complete), `availability` (`source_reporting`: resolved only when the source's ingestion recorded a success on a Pacific day after the window and holds no quarantined event), `commitment_nonce` + `commitment {sha256, scheme}` (blinded rows only), `shakedown`, `regime_id`, `row_sha256`, `status` (`open` / `resolved` / `void`), and at resolution `resolution {value, happened, resolved_on, resolver_version, score, reference_scores}` or `{void_reason}` + `resolved_at`. Never a `PREDICTION#` row and never in a `COACH#` partition: method 1 readers cannot return it. A sealed row (blinded and not resolved or void; fail closed) reaches the owner only through `structured_prediction_policy.owner_view` and the public only as its commitment (`public_view`) | `coach/structured_round.py` (create-only); `coach/structured_resolver.py::write_resolution` (conditional on `status = open`) | `coach/structured_resolver.py::resolve_due` (from `coach-prediction-evaluator`, daily); `mcp/tools_data.py::_get_latest` (through `owner_rows`) | n/v |
| `…SOURCE#structured_predictions` / `CLAIM#ROUND#<round day>` | the claim of the ONE run that may call the model for a round day: `record: claim`, `round_id`, `claimed_at`, `method_version`. Written create-only just before the model call, so a second near-simultaneous run (an async retry, a manual invoke) stops without a call. Not a `ROUND#` key: no round count, spend sum or public read sees it | `coach/structured_round.py::claim_round` (create-only) | `coach/structured_round.py::run` (its own write's condition) | n/v |
| `…SOURCE#structured_predictions` / `RUN#<day>` | the scheduled round run's outcome (the dead-man's input), overwritten by a re-run of the day: `record: run`, `run_on`, `status`, `reason`/`error`, `round_id`, `asked`, `rows_written`, `restored`, `method_version`, `generated_at`. Counts and statuses only, never an answer. Not a `ROUND#` key: no round count, spend sum or public read sees it. Written on every scheduled run except while the committed switch is off, or when a live run is dated before `FIRST_ROUND_DAY` (refused `before_first_round_day` before any read; nothing is filed early) | `coach/structured_round_door.py::stamp` (from `coach-history-summarizer` `{"mode": "structured_round"}`) | `operational/public_brief_qa.py::check_round_liveness` (nightly qa-smoke) | n/v |
| `…SOURCE#structured_predictions` / `ROUND#<round day>#Q#<question id>#ERRATUM#<ts>` | an appended correction of a data or code fault on a resolved or void row: `record`, `round_id`, `question_id`, `method_version`, `fault`, `corrected_value`, `original_status`, `filed_at`. The original row is never rewritten | `coach/structured_resolver.py::file_erratum` (create-only) | none yet | n/v |
| `…SOURCE#discovery_annotations` / — | discovery annotations | MCP `annotate_discovery` | `get_discovery_annotations` | n/v |
| `…SOURCE#ledger` / `TOTALS#current`, `LEDGER#<id>`, `CYCLE_TOTALS#<n>` | accountability ledger (ADR-072/077 dec F). `TOTALS#current` is the current run's accumulator and `LEDGER#` its transactions (tombstoned + `phase=pilot` + `cycle` at a reset). `CYCLE_TOTALS#<n>` is ONE closed run's closing totals, carrying `cycle=<n>`: EXPERIMENT_SCOPED by an explicit per-sk rule (`phase_taxonomy.SOURCE_SK_CLASS`, #6594), stamped `phase=pilot` as of the closing run's last day, and never tombstoned (undated). `TOTALS#current` is stamped with the current phase + new cycle, as of the genesis of the run it opens | `deploy/restart_ledger_reset.py` (at a reset, through `experiment_stamp_for`; the MCP `log_ledger_entry` writer is gone) | `web/site_api_ledger.py` (`TOTALS#current` via bare `get_item`, `LEDGER#`) | ✓ |
| `…SOURCE#ai_analysis` / `EXPERT#<name>` | expert-lens analyses | `intelligence/ai_expert_analyzer_lambda.py` | chronicle, site_api_intelligence | ✓ |
| `…SOURCE#decisions` / `DECISION#<ISO-ts>` | logged decisions + outcomes | `mcp/tools_decisions.py` | `get_decisions` | ✓ |
| `…SOURCE#decisions` / `ADVICELINK#<decision-ts>#<ref_kind>#<coach_id>#<ref_id>` | **advice links (#5612, ruling F)** — ONE logged decision ↔ ONE coach recommendation, `state` ∈ {`acted_on`,`declined`,`partially_followed`,`unknown`}, evidence required for every state but `unknown`; absence of a row = `unknown`; no backfill. Field table in the Decisions section below | MCP `log_advice_link` ONLY (`mcp/tools_advice_links.py`, registry `lambdas/coach/advice_links.py`) | `get_decisions` (owner); no public reader | n/v (fires on the first owner link) |
| `…SOURCE#rewards` / `REWARD#<id>` | reward definitions | `lambdas/content/output_writers.py` (MCP `set_reward`) | `get_rewards` | empty |
| `…SOURCE#platform_memory` / `MEMORY#<category>#<date>` | platform memory — **split by category**: durable categories (baseline_snapshot, re_entry, cycle_marker, cycle, life_context, constraints_preferences, training, personal_record) are cross_phase; coach running-state categories are experiment_scoped. Canonical taxonomy = `lambdas/ai/platform_memory.py` (#1482) | `mcp/tools_memory.py`, failure-pattern/insight/hypothesis computes | `read_platform_memory`, digests, coach prompt injection (`platform_memory_block`) | ✓ |

### Coach intelligence tier (`pk COACH#<coach_id>` — all EXPERIMENT_SCOPED)

| sk family | what it holds | writer | readers | live? |
|---|---|---|---|---|
| `STANCE#<date>` + `STANCE#latest` | evidence-derived coach stance (see `docs/engines/COACH_STANCE.md`) | `coach/coach_history_summarizer.py` | site_api_coach, orchestrator | ✓ (partition) |
| `OUTPUT#<date>#<type>` | generated coach narratives | `coach/coach_state_updater.py` | summarizer, observatory | ✓ (partition) |
| `THREAD#<date>#<slug>` | open coaching threads | `coach/coach_state_updater.py` | summarizer | ✓ (partition) |
| `PREDICTION#<id>`, `LEARNING#<date>#<slug>`, `CONFIDENCE#<subdomain>`, `COMMITMENT#<id>` | predictions + graded outcomes + per-subdomain confidence. `PREDICTION#` statuses: `pending`/`confirming` → `confirmed`/`refuted`/`inconclusive`/`expired`, **plus `observation` (#3046)** — a qualitative claim with no deterministic grading path, stamped `gradeable_by: "none"` at emission (`coach/prediction_emission.py`) and never counted as pending; gradable records carry `gradeable_by: "deterministic"`. **A graded row carries `baseline` (#4585)** — the "nothing changes" rule's verdict on the same call, frozen beside the grade: `{rule: "nothing_changes", version, right: bool}` or `{…, unscorable: "<reason>"}`, plus `filed_value`/`filed_on` (the metric's last reading before the filing day) for number and yes/no calls; absent = not yet scored, never a miss (`coach/coach_baseline.py`). **#4618:** a number (`point`) call's `evaluation.target_date` is the day its own sentence names (`coach/prediction_windows.py::sentence_target_day` — "tomorrow" is the Pacific day after `created_date`); a call due more than 365 days after filing is written as an `observation` carrying `emission_refused` (the reason); a corrected row keeps its earlier state under `verdict_correction` (a re-graded or withdrawn verdict: prior status, reason, target day, reading) or `respecified_from` / `respecified_at` / `respecified_reason` (a pending call whose target or window was re-derived). **#4617:** a dated direction call is graded across its own stated window (`coach/prediction_direction_window.py`); its `outcome_notes` JSON carries `window` — `{start, end, first_date, first_value, last_date, last_value, averaged_over, readings, change, band, band_rule, direction}` in the metric's own units — and a call re-graded by `scripts/regrade_direction_calls_4617.py` keeps its prior status and reason under `verdict_correction` (`issue: "#4617"`) | **#5533 (epic #5529):** every row the evaluator grades carries `quality_flags` ⊆ {`logging_gap`, `low_power`, `proxy_metric`} and `evaluator_version` (also inside `outcome_notes`; `coach/grading_quality.py`), and an HR-metric call graded across the 2026-10-10 regime marker carries `outcome_notes.hr_regime` (`{marker_date, requested_start, since, window_end, excluded_days_n}`). **A corrected grade keeps its history** (owner requirement B): `corrections[]` — one `{original_status, original_outcome_date, original_outcome_notes, corrected_status, corrected_outcome_date, corrected_outcome_notes, corrected_at, reason, evaluator_version}` per correction, appended — and `original_grade` (the first grade's `status/outcome/outcome_date/outcome_notes/baseline/quality_flags/evaluator_version` + `snapshot_at`, written once); the `status/outcome/outcome_date/outcome_notes` fields are then set to the corrected values (`coach/grade_corrections.py::apply_correction`, written AFTER the `CORRECTION#` ledger row below) **#5607 (owner ruling 2026-11-03, item 6):** a row filed from rules v1 on carries `filing_rules_version` and `filing` — `{filing_rules_version, verdict: gradeable|observation, reason (a `coach/filing_rules.py::REASONS` code), reason_text, window_start, window_end, stated_window_days, window_basis, outcome_clause}`; a gradeable spec stores its frozen `window_start`/`window_end`, and a conditional is `evaluation.type: "conditional"` with `branches[]` — `{antecedent: {metric, op, threshold, aggregate: mean|run, run_days, window_start, window_end, window_basis, text, known_at_filing, held_at_filing, observed_at_filing}, outcome: <directional/point/machine spec>}`, graded by `coach/conditional_branches.py` (only the branch whose antecedent held; none held → `expired`). Rows filed before v1 carry neither field and are never re-specified by the rules | `coach/coach_state_updater.py` (writes), `coach/coach_prediction_evaluator.py` (grades + stamps `baseline`), `coach/dispute_docket.py` (docket rows + `baseline`), `scripts/backfill_coach_baseline_4585.py` (one-off back-fill), `scripts/regrade_tomorrow_calls_4618.py` / `scripts/regrade_direction_calls_4617.py` / `deploy/regrade_predictions.py` (#5533; the one correction path from here on, dry-run by default), `coach_checkin.py` | track-record pages, stance engine | ✓ (partition) |
| `CORRECTION#<prediction_id>#<corrected_at>` | **the grade-correction ledger (#5533)** — one row per corrected grade, written BEFORE the prediction row changes: `prediction_id`, `prediction_sk`, `coach_id` + the same nine entry fields as the row's `corrections[]` item. Rides the partition's class (a reset archives it with the prediction it corrects). The run's aggregate impact is one `EVALUATOR#coach_prediction` / `CORRECTION#SUMMARY#<ts>` row (SYSTEM_STATE: `{issue, evaluator_version, graded_as_of, selected, actions, reasons, headline {before/after/delta k,n}, per_coach, changes[], applied}`) | `coach/grade_corrections.py` via `deploy/regrade_predictions.py --apply` | the v9 ledger (planned, epic #5529); `/api/predictions.by_coach[].quality` carries the clean count beside `record` | n/v (fires on the first `--apply`) |
| `EVALHOLD#<prediction_id>#<at>` | **the evaluation-hold audit (#5607, owner ruling 2026-11-03 item 2)** — one row per set/release, written BEFORE the prediction row changes: `action` (`set`/`release`), `prediction_id`, `prediction_sk`, `reason`, `actor` (`owner`), `ruling_ref`, `at`, `prior_status`, optional `issue`, plus `hold` (set) or `released_hold` (release). The prediction row's only change is the map `evaluation_hold` `{reason, set_at, set_by, ruling_ref, issue?}` — set only on a `pending`/`confirming` row; while present, the evaluator neither grades nor expires the row, `grade_corrections.write_first_grade` refuses it, and `/api/ledger_export` serves `grading_held` + `grading_held_reason` (status stays `pending`). Rides the partition's class | `scripts/evaluation_hold.py --apply` (dry-run by default) | `coach/evaluation_hold.py` (evaluator, `write_first_grade`), `/api/ledger_export` | n/v (fires on the first `--apply`) |
| `CLASSREVIEW#<prediction_id>#<at>` | **the classification-review audit (owner rulings 2026-11-03: a settled verdict "preserved ... but explicitly disputed and excluded from any claim that its outcome has been reliably verified, pending classification")** — one row per set/release/resolution, written BEFORE the prediction row changes: `action` (`set`/`release`/`resolved`), `prediction_id`, `prediction_sk`, `reason`, `actor`, `ruling_ref`, `at`, `prior_status`, optional `issue`, plus `verdict` (the grade as it stood: `status/outcome/outcome_date/outcome_notes/evaluator_version/quality_flags`) and `review` (set), `released_review` (release) or `resolved_review` + `ruled_status` + `verdict_changed` (resolved by an owner ruling). The prediction row's only change is the map `classification_review` `{reason (PUBLIC — served), set_at, set_by, ruling_ref, verdict, issue?}` — set only on a SETTLED row (`grade_corrections.is_settled`); `status`/`outcome`/`outcome_notes`/`evaluation`/`claim_natural` are never touched. While present: no automated grade writer changes the row (`write_first_grade`, non-ruling `apply_correction`, `revert_correction` refuse it and are conditional on its absence; `deploy/regrade_predictions.py`/`deploy/revert_regrade.py` never select it); the row is OUT of every verified aggregate (`coach_record.decided_rows`, `calibration_core.pairs_from_prediction_records`, the `/api/predictions` buckets, `latest_checked`) and disclosed as `under_review`; `/api/ledger_export` serves `classification_review` + `classification_review_reason` with the stored status. An owner ruling (`apply_correction(basis="ruling")`) resolves it: `resolves_classification_review` on the correction entry and the flag REMOVEd. Rides the partition's class | `scripts/classification_review.py --apply` (dry-run by default); `coach/grade_corrections.py::apply_correction` (resolution) | `coach/classification_review.py`, `coach/coach_record.py`, `experiment/calibration_core.py`, `/api/predictions`, `/api/calibration`, `/api/ledger_export`, `scripts/coach_grading_report.py`, the www ledger/day/coach pages | n/v (fires on the first `--apply`) |
| `VERIFY#<prediction_id>#<verified_at>` | **the verification record (owner 2026-11-09)** — APPEND-ONLY (`put_item` conditional on `attribute_not_exists(sk)`; a second verification is a new row), one per verification of a graded call: `record_type: verification`, `schema_version`, `prediction_id`, `prediction_sk`, `coach_id`, `claim_hash` (sha256 of the stored words — the words are not copied), `criteria_hash` (sha256 of the frozen `evaluation`, canonical JSON), `criteria_version` (`filing.filing_rules_version` or null), `original_status`/`original_outcome_date` (the FIRST grade — `original_grade` when corrected), `current_status`/`current_outcome_date` (copied, never restamped), `ruleset_version` (the evaluator version of the re-run), `grade_text_version` (`outcome_notes.algo_version`), `rerun_status`/`rerun_reason` (the current evaluator, pure, `write=False`), `classification` `{value, approved, ruling_ref}`, `under_classification_review`, `evidence[]` `{source, metric, dates {from, to, with_readings[]}, available}`, `verified_at`, `outcome` (`reproduced`/`corrected`/`could_not_verify`), `outcome_reason`, `verdict_unchanged` and — separately — `classification_validated` (true only with an owner classification ruling AND a reproduced/corrected verdict AND no classification review). The prediction row's only change is the pointer `latest_verification` `{sk, outcome, verified_at, ruleset_version, classification_validated}`, conditional on the row's status and on no newer pointer; `status`/`outcome`/`outcome_date`/`outcome_notes` and every original timestamp are never touched. Follows its call's publication class (`common/prediction_publication.py` REFERENCE). Rides the partition's class | `coach/verification_record.py::write_verification` — the ONE writer (`tests/test_settled_grade_writers_5613.py`), via `scripts/record_verification.py --apply` (dry-run by default) | `web/verification_fields.py` → `/api/ledger_export` + `/api/predictions` (`verification`, `evaluator_version`, `algo_version`, `verification_summary`), `/api/calibration` (`verification_summary` — the CR1 verified headline over calls whose `classification` is approved and checkable, `excluded_by_category` read from `classification.value`, the archived first grading — and its `verified` per coach and per stratum; the route reads `VERIFY#` projected to `sk, prediction_id, outcome, verified_at, classification`) | n/v (fires on the first `--apply`) |
| `PUBLIC_BRIEF#<cycle>`, `PUBLIC_BRIEF#<cycle>#EVIDENCE#<rec_id>`, `PUBLIC_BRIEF#<cycle>#REVISION#<at>#<n>` | **the public-safe coaching brief (owner ruling 2026-11-09, third, E; `docs/methods/PUBLIC_COACHING_BRIEF.md`)** — one per coach per weekly cycle (`<cycle>` = the Monday, platform time; none before `public_brief_policy.FIRST_CYCLE` = 2026-11-16, never for a past cycle). The BRIEF row is written once (`attribute_not_exists(sk)`, never rewritten): `brief_cycle`, `cycle_end`, `data_through`, `policy_version`, `observations[]` `{id, metric, label, unit, last7 {start, end, mean, n}, prior7 {…}, last28 {…}, latest {date, value}, source_refs[] {source, start, end}}` (computed, not written by the model), `interpretations[]` `{id, text, cites[] (observation ids)}`, `predictions[]` `{id, prediction_id, claim, metric, kind: direction\|level, direction, target, confidence, rationale, cites[]}`, `evaluation_criteria[]` `{prediction, prediction_id, type, metric, condition, threshold, tolerance, tolerance_rule, target_date, window_start, window_end, evaluation_window_days, filing_rules_version, rule_sentence}` (a copy of the filed `evaluation`, frozen at filing), `recommendations[]` `{id, text, rationale, check: null \| {metric, condition: at_least\|at_most, threshold}}`, `dropped_items` (counts per section of items that failed a check; no text), `model`, `calls`, `input_tokens`, `output_tokens`, `cost_usd`, `generated_at`, `generated_on`, `provenance` (families = the inputs' sources + `persona` [+ `prediction_ledger` and the previous brief's families when it was shown]). Each call is ALSO a `PREDICTION#` row in this partition with `source: "public_brief"` and `brief_ref {coach_id, brief_cycle, item}` — graded by the evaluator like every call, private (`prediction_publication.PUBLIC_BRIEF_DARK`) while `public_brief_policy.PUBLICATION_LIVE` is off. EVIDENCE rows (append-only, written the day after the recommendation's window closes at the earliest): `brief_cycle`, `recommendation_id`, `metric`, `condition`, `threshold`, `window_start`, `window_end`, `days_in_window`, `days_with_data`, `days_meeting`, `readings[] {date, value}`, `source_refs[]`, `state: recorded\|no_record`, `as_of`, `generated_at`, `provenance`. REVISION rows (append-only): `brief_cycle` (of the brief revised), `revised_in_cycle`, `target` (an item id of that brief), `kind: position_change`, `text`, `reason`, `generated_at`, `provenance`. Rides the partition's class | `coach/public_brief.py` (`coach-history-summarizer`, event `{"mode": "public_brief"}`, schedule `coach-history-summarizer#PublicBrief`) | `/api/coach_brief?coach=<id>` (`web/site_api_coach_brief.py`; 404 while dark) | n/v (dark; first cycle 2026-11-16) |
| `CHECKIN#<YYYY-MM-DD>#<uuid8>` | coach check-in loop (#917): a coach's question + Matthew's verbatim answer (field detail in [Coach Check-ins](#coach-check-ins-917)) | `mcp/tools_coach_checkin.py` (core: `lambdas/coach/coach_checkin.py`) | check-in queue tool, `recent_checkins_block` prompt injection | ✓ (partition) |
| `CHAT#<YYYY-MM-DD>#<uid8>` with `role: safety_event` | **the owner-channel safety event (#6303)** — one row when the Telegram safety gate answered a `self_harm` or `acute_symptom` message with fixed copy instead of a coach turn: `role: safety_event`, `record_type: owner_safety_event`, `hazard` (the class), `provenance: telegram`, `created_at`. **No message text** — his message is not stored as a turn either. Every chat reader filters to `role` matthew/coach, so the row reaches no prompt or summary. Lands on the addressed coach's partition (the room's for a group message). A `self_harm` hit also sets `safety_hold` + `safety_hold_ts` on `COACH#outbound_ledger` / `DAY#<date>`, which `coach_outbound.claim_outbound` reads to refuse every unsolicited text that Pacific day. Phase class cross_phase (the `CHAT#` family, ADR-153). Owner-only; no alarm, nothing notified | `coach/owner_safety.py::answer` (via `telegram-coach-worker`) | counts only (no reader in code) | ✓ (partition; first row on first hit) |
| `COMPRESSED#latest`, `MEMOIR#…`, `INTERACTION#…`, `RELATIONSHIP#state`, `VOICE#state`, `BRIEF#<date>` | compressed memory, memoirs, board Q&A, relationship/voice state | summarizer, memoir lambda, site-api-ai | summarizer, site_api_coach | ✓ (partition) |

**CHECKIN# phase classification is a PENDING follow-up (#917):** the rows currently inherit the COACH#\* default (experiment_scoped); the recommended class is **cross_phase** — qualitative history is exactly what ought to survive a reset (see the #917 PR body). The one-line registry addition in `lambdas/experiment/phase_taxonomy.py` is a deliberate separate change.

### Ensemble / narrative / eval families

| family (pk / sk) | what it holds | writer | readers | phase class | live? |
|---|---|---|---|---|---|
| `ENSEMBLE#digest` / `CYCLE#<date>` | cross-coach digest | `coach/coach_ensemble_digest.py` | digests, site | experiment_scoped | ✓ |
| `ENSEMBLE#disagreements` / `ACTIVE#<topic>` | live coach disagreements | ensemble digest | `get_coach_disagreements` | experiment_scoped | ✓ |
| `ENSEMBLE#dispute` / `THREAD#<week>#<slug>` | inter-coach dispute threads (#540) | `coach/inter_coach_dialogue_lambda.py` | site, chronicle | experiment_scoped | n/v |
| `ENSEMBLE#influence_graph` / — | static influence config | config seed | ensemble | system_state | n/v |
| `NARRATIVE#arc` / `STATE#current`, `HISTORY#<date>` | season/arc narrative state | narrative updater | chronicle | experiment_scoped | ✓ |
| `VOICEFIDELITY#<…>` / — | blind voice-fidelity scoreboard (#545) | `coach/voice_fidelity_harness.py` | scoreboard | cross_phase | empty (sampled pk) |
| `COACHSIM#scoreboard` / `latest`, `RUN#<date>`, `LIMITATIONS` | coach-chat simulation scoreboard — blind-panel AI-verdict rate + the LLM-free deterministic subset, on demand (#2539) | `coach/coach_sim_scoreboard.py` (written by `scripts/coach_sim_replay.py`) | scoreboard | cross_phase | n/v |
| `EVALRET#<surface>` / — | retained ADR-104 gate verdict/regen pairs (#812/#744) | `lambdas/experiment/eval_retention.py` | monthly eval harvest | cross_phase | n/v |

### Reading / Mind pillar (ADR-097 — all CROSS_PHASE; scheme in `lambdas/reading/reading_keys.py`)

| family (pk / sk) | what it holds | writer | readers | live? |
|---|---|---|---|---|
| `BOOK#<bookId>` / `META` | book catalog (bookId = 16-char sha1 of ISBN-13/OLID/title-slug) | `mcp/tools_reading.py` | reading tools, site_api_reading | ✓ |
| `READING#<bookId>` / `STATE`, `SESSION#<ts>`, `NOTE#<id>`, `RECALL#<id>` | relationship state machine, sessions, notes, spaced-recall prompts | `mcp/tools_reading.py` | reading tools, recall sweep | ✓ |
| `READING#REC` / `REC#<ts>` | recommendation track record | reading tools | `get_reading_track_record` | empty |
| `READING#PROFILE` / `CURRENT` | calibration profile (one item) | reading tools | `get_reading_profile` | ✓ |
| `READING#IDEA#<id>` / `META`, `EDGE#<otherId>` | Constellation nodes/edges (Phase E) | reading tools | `get_constellation` | n/v |
| `READING#NUDGE` / `RECALL_QUEUE#current` | recall-nudge queue | `reading/reading_recall_sweep_lambda.py` | `get_due_recalls` | ✓ |

**GSIs (the only two, ADR-097):** **GSI1** — sparse recall-due index: active `RECALL#` rows carry `GSI1PK="RECALL_DUE"` / `GSI1SK=<nextDue ISO>`; answered prompts drop out (attributes removed). Sweep = `GSI1SK <= now`. **GSI2** — reading state/time: STATE rows → `GSI2PK="READING_STATUS#<status>"` / `GSI2SK=<changedAt>`; SESSION rows → `GSI2PK="READING_SESSION"` / `GSI2SK=<date>`. Both verified live 2026-07-10 (GSI1 currently empty — sparse, nothing due; GSI2 `READING_STATUS#reading` returns rows).

### Audience interaction + ops (SYSTEM_STATE unless noted)

| family (pk / sk) | what it holds | writer | readers | phase class | live? |
|---|---|---|---|---|---|
| `VOTES#experiment_library` / `LIB#<id>`, `VOTES#challenges` / `CH#<id>`, `VOTES#predict_week`, `VOTES#rate_limit` | reader votes + vote rate buckets | `web/site_api_social.py` | same | system_state | ✓ (challenges) |
| `EXPERIMENT_FOLLOWS` / `EMAIL#<hash>#EXP#<id>`, `CHALLENGE_FOLLOWS` / `CHFOLLOW#…` | follow-interest records | `web/site_api_social.py` | same | system_state | empty |
| `READERCALL#<item id>` / `TAP#<ip_hash>`, `TALLY#<choice>` | **reader calls beside a coach's open call (#6088 built it dark; #6114 readies it, still switched off)** — `<item id>` is the call's PUBLIC `/api/ledger_export` item id (`<coach short id>:<prediction id>`), or — for a rules-based platform forecast (#6170) — `forecast:<prediction id>` (the forecast's word-free stored id). `TAP#` is the one-per-network dedup marker: the reader's own `choice`, `tapped_at` and `ttl` (the call's due day + 1 day + 3 days); no address, no text; `ip_hash` is the salted /64-or-address identity. `TALLY#<choice>` is an atomic `count` of reader calls per choice in the call's closed set (direction: `up`/`down`/`same`; number: `above`/`within`/`below`; platform forecast: `forecast`/`no_change`), served only once the call has closed. Never a `USER#…` or `COACH#…` key, and no owner read touches it (ADR-169) | `web/site_api_reader_call.py` (switches: committed `reader_call_rules.READER_CALL_LIVE` AND SSM `/life-platform/reader-call` = `on`) | same | system_state | empty (dark) |
| `CHALLENGE_CHECKINS#<challenge_id>` / `READER#<salted ip hash>#DATE#<day>` | **reader challenge check-ins (#6087)** — one item per reader × challenge × Pacific day (`challenge_id`, `date`, `completed`, `logged_at`, 180-day `ttl`; no free text), conditional put so a replay or a concurrent duplicate is a no-op. Never read into Matthew's challenge progress. The door is shut until `site_api_social_challenges.PUBLIC_CHECKIN_LIVE` is flipped | `web/site_api_social_challenges.py` | none yet | system_state | empty |
| `SUBSCRIBE#rate_limit` / — | subscribe rate counters | `web/email_subscriber_lambda.py` | same | system_state | n/v |
| `RATE#<endpoint>#<ip_hash>` / `HOUR#<bucket>` | per-IP atomic rate counters (ask/board_ask) | `lambdas/common/rate_limiter.py` | same | system_state (#951) | n/v |
| `BOARDSESS#<token>` / — | TTL'd board Q&A follow-up sessions (#546) | `web/site_api_ai_lambda.py` | same | system_state (#951) | n/v |
| `USER#matthew` / `PROFILE#v1` | the user profile (targets, weights, habit registry) | manual/setup | everything | cross_phase | ✓ |
| `USER#matthew` / `SOURCE#coach_thread…` | coach conversation memory | coach modules | coach pipeline | experiment_scoped | n/v |
| `USER#matthew` / `SOURCE#intelligence_quality…` | intelligence quality tracker | quality tracker | `get_intelligence_quality` | system_state | n/v |
| `USER#matthew#MEMORY` / `CYCLE#<n>#<label>` | durable restart-cycle memory | restart tooling | re-entry flows | cross_phase | ✓ |
| `USER#matthew#ROUTINE#<version>` / — | Hevy routine IR audit trail | `lambdas/training/routine_repo.py` | routine repo | system_state | n/v |
| `USER#matthew#MCP_IDEMPOTENCY` / `<scope>#<content key>` | **the MCP write-tool idempotency ledger (#3114/#3115)** — one claim row per guarded write (`claimed_at`, `released`, then the `payload` the first call returned, e.g. a Todoist task id), so a replayed tool call returns the first record's id instead of writing twice. Every row carries a 180-day `ttl` (a released claim 1 day). Kept OUT of the source partitions it guards so a partition query never counts a ledger row as a record. Classified system_state by #5524 (it had been unclassified since 2026-08-25). Non-tool scopes: `fuel_loop#<content key>` (#5792); `nightly_predraft#<target date>` (#6334) — the nightly pre-draft's one-run-at-a-time claim, the key the bare target date, `payload.start` the holder (`scheduled` \| `on_demand` \| `hevy_ingest:<content key of the workout ids>`) and `payload.started_at`; taken before the sweep or any draft write, released (`released: true`, 1-day `ttl`) when the run ends, otherwise a 2-day `ttl`; a claim older than 360 s (the warmer's 300 s timeout + 60) is taken over | `mcp/idempotency.py` (`claim` / `record` / `release`; `mcp/predraft_claim.py` for the pre-draft scope) | `mcp/idempotency.py::claim` (the replay check) | system_state | ✓ (72 rows 2026-10-31) |
| `USER#system` / `CANARY#…` etc. | ops state (canary, DLQ ledger) | operational lambdas | monitors | system_state | ✓ |
| `PULSE` / `DATE#<d>` | site pulse cache | pulse writer | site | system_state | ✓ |
| `BROADCAST_ORIGIN#<channel>` / `POST#<post_id>` | **the provenance membrane ledger (#1670, epic #1668)** — one row per post the platform syndicates OUT, so inbound ingestion can stamp its own echoes `origin: platform` and exclude them from the voice feed / enrichment / re-broadcast. SYSTEM_STATE (provenance is cross-phase truth — survives reset). Outbound writer is LIVE since #1679: `scripts/post_social.py` calls `social_provenance.record_broadcast_origin` after a successful post (fail-soft — a provenance miss warns, it never fails an already-sent post). Also read by `/api/membrane` (the #1679 dashboard's "what I said, where it went" side) | `scripts/post_social.py` via `lambdas/privacy/social_provenance.py` (write helper) | `social_provenance.classify_origin` inbound cross-ref; `web/site_api_social.handle_membrane` | system_state | empty (no post has been made through the poster yet) |
| `DIARY_PUBLISH#<channel>` / `POST#<post_id>` | **the diary-publication ledger (#1845, epic #1668)** — one row per diary cut Matthew posts, carrying the provenance chain `session_slug` / `cut_id` / `cut_file` / `cut_kind` / `cut_rank` / `surface` / `url` / `published_date` / `entry_date` / `entry_sk` (the source `SOURCE#notion` journal row, derived by `notion_lambda.build_sk`'s own rule). Provenance ONLY — never a word of tape. Keyed by `(channel, post_id)` so inbound ingestion can stamp matching posts with `diary_*` fields and join engagement back to the entry. SYSTEM_STATE (publication is historical fact — survives reset). **Separate partition from `BROADCAST_ORIGIN#` on purpose: a diary cut is Matthew on camera, published by hand, not a platform syndication echo.** Engagement reads are Goodhart-gated (`diary_publish.engagement_by_entry(purpose=…)`) | `scripts/sync_diary_publications.py` (manual, from the studio's `PUBLISH_LOG.md`) | `lambdas/ingestion/youtube_lambda.py` stamp; `diary_publish.engagement_by_entry` | system_state | empty (DORMANT — first row lands with the first published cut) |
| `CACHE#<…>` / — | generation/template caches | `generation_cache.py`, `hevy_template_cache.py` | same | system_state | n/v |
| `…SOURCE#qa_predict_dark` / `STATE#predict_dark` | qa-smoke's predict-the-week dark-streak counter (#1953) — one row (`last_dark_date`, `streak` int, `updated_at`) so a dark widget during a live cycle escalates WARN → FAIL at ≥2 consecutive nightly runs | `lambdas/operational/qa_smoke_lambda.py` | qa_smoke (self) | system_state | empty until first dark live-cycle night |
| `…SOURCE#coach_recommendations` / `REC#<rec_id>`, `REC#<rec_id>#EV#<ts>#<kind>#<nnn>` | **the ONE recommendation record (#6158, owner ruling 2026-11-22)** — the head row (`record_type=recommendation`): `rec_id` (`rec_<YYYYMMDD>_<coach_id>_<sha256(coach, day, words)[:8]>`), `coach_id`, `channel` (`telegram` \| `claude_chat` \| `coach_brief` \| `other`), `text` (the coach's EXACT words), `evidence` (list), `context`, `date`, `window_start`/`window_end` (the decision window), optional `decision_sk`, optional `finding_id` (`rf_<YYYYMMDD>_<8 hex>`, the research finding that motivated it, #6211 — absent by default, never backfilled, a link only: it implies no response and is not part of `rec_id`), `recorded_at`/`recorded_by=owner`, `admission.rule_version` (the deterministic admission rule that admitted it). Events (`record_type=recommendation_event`, append-only, `kind` = `response` \| `follow_up` \| `outcome` \| `correction_link`): `response` (`accepted` \| `declined` \| `partially_followed` \| `deferred` \| `not_yet_decided`, or `withdrawn`; NO row reads `not_recorded`), `words` (his, verbatim), `follow_up_on`, the decision-outcome terms `outcome_notes`/`outcome_metric`/`outcome_delta`/`effectiveness` (1-5), `correction_sk`. The newest event of a kind wins (`recommendation_record.fold`). **Tier 2 owner-only**, no public projection. CROSS_PHASE (his answers outlive any cycle, the coach_corrections reason) | `mcp/tools_coach_recommendations.py` (`manage_coach_recommendation`, the only writer) | the same tool (`list`), `lambdas/coach/coach_context_pilot.py` (dark: the Telegram coach thread + the coach session packet) | cross_phase | empty until the first recorded recommendation |
| `…SOURCE#research_findings` / `FINDING#<finding_id>`, `FINDING#<finding_id>#EV#<ts>#<kind>#<nnn>` | **the research findings store (#6208, owner rulings 2026-11-22)** — the head row (`record_type=research_finding`, written once, never rewritten): `finding_id` (`rf_<YYYYMMDD>_<sha256(dedupe_key)[:8]>`), `dedupe_key` (lowercase slug), `question` (20-500 chars), `sources` (1-12 of `{id_kind` `pmid` \| `doi` \| `guideline_url`, `id`, `design`, `review_depth` `abstract_only` \| `full_text`, `resolved_title`, `verified_on`, optional `pubtypes`, `claim_supported_by` `abstract_read` \| `full_text_read`, `supports_note` (20-400 chars), `verification {resolver, resolved_title, first_author, year, fetched_at, abstract_sha256?, subject_overlap {shared_terms, count, basis, low} (advisory, never refused), stamp}` — `stamp = sha256(id_kind\|id\|resolved_title\|fetched_at)[:16]`, recomputed on write so an edited title is refused}`), `evidence_summary`, `evidence_strength` (`strong` \| `moderate` \| `weak` \| `insufficient`; strong needs a full_text source), `applicability` (`{text, population_match` `direct` \| `partial` \| `poor}`), `limitations`, `risk_tier` (1-5), `touches`, `clinical_review_required`, `risk_rationale` (20-400 chars; risk fields can only be TIGHTENED by a correction), `responsible_coach` (persona id), `review_by`, `origin` (`prospective` \| `retrospective` \| `simulated`), `surfaced_by`, `day`, `recorded_at`/`recorded_by=owner`. Events (`record_type=research_finding_event`, append-only, `kind` = `state_change` \| `source_added` \| `correction` \| `link_recommendation` \| `link_experiment` \| `decision` \| `personal_result`): `from_state`/`to_state`/`reason`/`superseded_by` (+ `observed_on`/`observation_note` on `observation_recorded`; the allowed moves are `research.findings.TRANSITIONS`, closed states terminal), `source`, `field`/`value`/`previous`/`reason`, `rec_id`, `experiment_id`, `words` + `words_are` (`owner_verbatim` \| `owner_adopted_text` \| `session_summary`) + `provenance` + optional `authorizes` (`observation` \| `verdict`) (a decision; optional `publication_eligible`, read only by `research.findings.publishable`), `verdict` (`supported` \| `contradicted` \| `inconclusive`, copied from the experiment analysis) + `simulated`. State reads `newly_discovered` until the first `state_change`. `research.findings.fold` REPLAYS every event through the constructor and skips (counts in `invalid_events`) any row the rules would refuse. **Tier 2 owner-only**, no public projection. CROSS_PHASE | `mcp/tools_research_findings.py` (`manage_research_finding`, the only writer) | the same tool (`list`) only | cross_phase | empty until the first recorded finding |
| `…SOURCE#research_findings` / `PERSONAL_HYPOTHESIS#<hypothesis_id>`, `PERSONAL_HYPOTHESIS#<hypothesis_id>#EV#<ts>#<kind>#<nnn>` | **his working hypotheses about himself (#6292, owner rulings 2026-11-26) — a second record kind in the research findings partition, no new store.** Head (`record_type=personal_hypothesis`, written once, never rewritten): `hypothesis_id` (`ph_<sha256(dedupe_key)[:12]>` — no date, so a question is never proposed twice), `dedupe_key`, `question` (20-500), `explanations` (2-5 of `{key a..e, label 3-60, statement 20-400}`), `distinguishing` (what would tell them apart, 20-600), `confidence` (`{word` `too_early` \| `mixed` \| `leaning` \| `fairly_clear`, `leaning_toward?}` — a word, never a number), `questions_worth_asking` (<=5), `proposed_by`, `provenance`, `wording_is` (`owner_verbatim` \| `owner_adopted_text` \| `session_summary`), `day`, `recorded_at`/`recorded_by=owner`, `approved_via {pending_id, approved_at}` (the queue approval that performed the write; `fold` ignores a row without it). Events (`record_type=personal_hypothesis_event`, append-only, each with `approved_via`; `kind` = `evidence_added` \| `conversation_noted` \| `owner_view` \| `status_changed` \| `retired` \| `reopened`): `evidence {direction supports|counts_against|neutral, explanations [keys], evidence_kind (the #6287 vocabulary, `platform_memory.EVIDENCE_KINDS`), source_ref (opaque, never fetched), date + date_precision (day|month|season|year|unknown), statement}` (+ optional `confidence`/`previous_confidence`), `session_ref`, `view` (`confirm` \| `correct` \| `reject` \| `not_interested`) + `words` + `words_are` (`reject`/`not_interested`/`reopened` need `owner_verbatim`; a correction carries `changes` + `previous`; a confirmation an optional `endorses`), `from_status`/`to_status` (`exploratory` \| `supported` \| `contradicted` \| `unresolved`; `supported`/`contradicted` name an `explanation` and need evidence in that direction) + `reason`, a retirement `reason`. Status reads `exploratory` until the first change; `retired` comes only from a `retired` event. A `reject`/`not_interested` closes it until a `reopened` event in his words; nothing else is accepted meanwhile. At most 7 open at once; `list` flags `propose retirement` after 3 `conversation_noted` with no new evidence (never auto-retired). `research.hypotheses.fold` REPLAYS every event through the constructor (refused rows counted in `invalid_events`). A diagnostic-language tripwire (`DIAGNOSTIC_TERMS`) refuses a diagnosis or condition named as a claim. **Tier 2 owner-only**, no public projection, never in a coach prompt. CROSS_PHASE | `mcp/tools_personal_hypotheses.py` (`manage_personal_hypothesis`; every write only inside `manage_pending_writes` approve) | the same tool (`list`, `get`) only | cross_phase | empty until the first approved proposal |
| `…SOURCE#pending_writes` / `PENDING#<YYYYMMDDTHHMMSSZ>-<hash8>` | **chat writes queued for Matthew's approval (#4078)** — `pending_id` (the sk suffix), `status` (`pending` → `approving` → `approved`, or → `discarded`; a failed approval returns to `pending` with `last_error`), `target_tool` (a registered WRITE tool, derived via `mcp/audit.py::is_write_tool`), `target_args_json` (the exact arguments as canonical JSON TEXT — not a map, so ints and floats round-trip without a Decimal cast), `content_hash` (sha256 of tool + args; an identical open item is returned instead of duplicated), `summary`, `context`, `enqueued_at` + `enqueued_epoch` (int; age is computed from it, never parsed), and on resolution `resolved_at` / `resolution_note` / `result_excerpt` + a 90-day `ttl`. **Open rows never carry a `ttl`** — a pending row that self-expired would be the silent loss this partition exists to end. **Tier 2 owner-only** (a row carries whatever the target tool accepts). SYSTEM_STATE (ADR-077 ruling 2026-09-23): a workflow buffer; an approved write lands in its target partition under that partition's own class | `mcp/tools_pending_writes.py` (`manage_pending_writes` enqueue/approve/discard) | `get_capture_queues` (`pending_writes` section), `lambdas/operational/pending_writes_qa.py` (qa-smoke `data:pending_writes_age`, WARN past 3 days) | system_state | empty until the first chat enqueue |
| `…SOURCE#reader_feedback` / `FEEDBACK#<sha256[:12]>` | **the two-question reader door (#4182)** — one row per distinct (reader, page, answer, text): `id` (the sk suffix — `sha256(sha256(idempotency identity)[:16]:page:made_sense:looking_for)[:12]`, never the clock), `page` (a site pathname matching `^/[a-z0-9/_-]{0,80}$`), `made_sense` (`yes`/`partly`/`no`), `looking_for` (HTML-stripped free text ≤500, may be empty, blocked-vice screened at the door), `status` (`unread`), `submitted_at` (ISO UTC, a field — not in the key). Written with `attribute_not_exists(sk)`, so a replay is a no-op. **No email, no ip_hash, no address.** Owner-read only; never served publicly | `lambdas/web/site_api_social_engage.py` (`POST /api/page_feedback`) | owner read via `aws dynamodb query` (an MCP read is a named residual) | system_state | empty until the site form ships |
| `…SOURCE#morning_note` / `MORNING_NOTE#<PT day>` | **the morning note (#4189)** — the owner's four words before the number, one row per Pacific day: `date` (the PT day, also the sk suffix), `sleep_word` / `body_word` / `mood_word` (1–24 chars each, letters/spaces/hyphens only, blocked-vice + tool-call-residue screened at the door), `felt_recovered` (bool — his call, not the recovery score's), `written_at` (ISO UTC instant, a field), `tier` (the brief's ruling scale: `1` = words + day public; `2` = presence only), `source` (`site_api_morning_note`), `replaced` (only on an explicit `replace: true` overwrite). Written with `attribute_not_exists(sk)` — a second note the same day is REFUSED (409) unless the owner says `replace: true`. **No row = no note that morning; never a default (ADR-104).** Privacy: **public by owner ruling 2026-09-26** (DATA_GOVERNANCE Tier 0; the brief's "Tier 1") — the words and the day are served on `/api/morning_note` | `lambdas/web/site_api_social_note.py` (`POST /api/morning_note`, owner token = `content.ritual_link.sign_morning_note_token`) | `coach.morning_note` (the ONE derivation) → `GET /api/morning_note`, `mcp/tools_coach_packet.py` `morning_note`, `coach.coach_input_facts.coach_inputs` (every coach) | raw_timeseries | empty until the owner's first note |
| `…SOURCE#brief_trial` / `SWITCH#format` · `SEND#<data day>` · `TOKEN#<sha256 hex>` | **the Morning Brief hybrid-format trial (#6175, owner ruling 2026-11-22 §2)** — PRIVATE. `SWITCH#format`: `value` = `off` \| `hybrid` \| `measure` \| `compact` \| `exception_note` (absent or anything else = off; the ONE switch; `compact` = #6240, replaces the whole email; `exception_note` = #6394, LIVE since 2026-11-30: the deterministic daily exception note, which sends NO email on a quiet day). **An `exception_note` `SEND#<day>` row is written for a sent AND a suppressed run** (`variant: exception_note`, `format_version: exception-note-v1`): `outcome` (`sent`\|`suppressed`\|`failed`), `suppressed` (bool), `reason_class` (sent: `contextual_event`\|`significant_change`\|`verified_alert`\|`needs_you`; suppressed: `no_meaningful_change`\|`insufficient_evidence`\|`excluded_from_interpretation`\|`no_new_information`\|`single_source_only`), `reasons`, `verdict` (the package's), `score`, `score_topics`, `model_eligible`, `repeats_suppressed`, `trigger_type` (the primary reason: `event`\|`cross_domain`\|`single_source`\|`needs_you`\|`alert`), `trigger_categories` (every category that would have opened the note), `single_source_apps`, `queues_unread`, `needs_open`, `build_ms`, `decided_at` (suppressed) or `sent_at` (sent); a sent row adds `words`, `read_seconds_est`, `over_word_target`, `length_trims`, `lead_kind`, `topics_shown` (topic ids), `topics_not_listed`, `n_critical_alerts`, `needs_keys`, `needs_shown` (`{id, age, stage}`: the per-class policy's memory), `note_shown` (sentence hashes: the repeat rule's memory), `evidence_said` (`{id, level, last_said}`: the package's said-before memory), `check_violations`. No sentence of a note is stored. **Evidence fields (the note variant only):** `evidence_hash` (SHA-256 of the package's canonical bytes), `evidence_gz` (Binary: those bytes, gzip; about 15 to 20 KB raw, a few KB stored; removed 120 days after the data day by `brief_note_trial.prune_snapshots`, which then sets `evidence_pruned` and keeps the row), `evidence_schema`, `evidence_snapshot_schema`, `render_version`, `evidence_scope`, `evidence_as_of`, `evidence_bytes`, `evidence_gz_bytes`, `as_of_limited_sources`, and `evidence_not_stored` when the bytes were too large to keep. The package is derived facts with n, window and confidence, never raw source rows; it is owner-private (`privacy.publishable` false). A compact `SEND#<day>` row (`variant: compact`, `format_version: compact-v1`) carries: `words` (outside alerts), `alert_words`, `text_words`, `read_seconds_est`, `n_metrics`, `n_recs`, `n_critical_alerts`, `n_unknown`, `quiet_day`, `lead_kind`, `height_est_px`, `recs` (`{id, key, status, changed_because}`), `n_new`, `n_repeat`, `repeats_suppressed`, `dropped_voice`, `dropped_clearance`, `dropped_for_length`, `pending_inputs`, `food_pending`, `grade_provisional`, `budget_violations`, `fallback`, `respond_rec_id`, `response`; #6248 adds `held_recs` (list of `{key, classes, text}` — the ORIGINAL text of a held high-stakes recommendation, kept here for investigation and nowhere else), `n_held_medical`, `context_state` (`ordinary`\|`trend`\|`concern`\|`unknown`) and `trend_notes` (`{key, sig, kind, full}` — the next send's cadence input); a fallback send adds `fallback_reason`, `alert_check`, `n_critical_alerts`, `fallback_words`. `SEND#<day>` (one per send while not off): `variant`, `format_version`, `recs` (list of `{id, key, source, status NEW\|REPEAT, day_n, kind}`), `n_recs`/`n_new`/`n_repeat`, `decision` (rec id or absent), `food_pending`, `food_held_back`, `grade_provisional`, `hybrid_words`, `total_words`, `respond_rec_id`, `sent_at`, and once he answers `response` (`accepted`\|`declined`\|`still_deciding`; `not_recorded` until then), `response_word`, `response_at`, `response_rec_id`. `TOKEN#<sha256(domain+token)>`: `rec_id`, `rec_key`, `send_day`, `recipient_hash`, `created_at`, `expires_at` (epoch, 48 h), and once spent `used_at`, `response`, `response_status`. The raw token is never stored. **Never inferred: a response exists only when he pressed a button.** Interim seam for #6158's recommendation record (`coach.brief_recommendations`) | `lambdas/emails/brief_trial.py` (SEND#, TOKEN#), `lambdas/emails/brief_note_trial.py` (the evidence fields; `REMOVE evidence_gz` after 120 days), `lambdas/web/site_api_brief_response.py` (`POST /api/brief_response`: TOKEN# spend, SEND# answer; it never reads a SEND# row, held by `tests/test_evidence_package_boundary_6407.py`); the owner writes `SWITCH#format` | `emails.brief_trial` (switch, earlier SEND# keys for first-seen); `GET /api/brief_response` reads one TOKEN# row | system_state | empty until the switch is set |
| `…SOURCE#outbound_format` / `SWITCH#nutrition_review` | **an owner email's format switch (#6245, owner ruling 2026-11-23 outbound priority 1)** — PRIVATE, one row per email: `value` = `compact` \| `long`. Only the exact word `compact` (trimmed, any case) selects the three-minute Saturday Nutrition Review (`emails.nutrition_review_compact`); absent, unreadable or anything else = `long`, the email as it was. Rollback = the row back to `long` (or deleted); no deploy either way | the owner writes it (no code writes it) | `emails.nutrition_review_compact.read_format` (one GetItem per send) | system_state | empty until the owner activates the compact format |
| `…SOURCE#owner_words` / `WORDS#<PT day>#<sha256(channel, prompt, text)[:12]>` | **his own words, from chat or email (#4584)** — `text` (EXACTLY as received: no trim, no copyedit, no marker removed), `date` (the PT day the words are about), `received_at` (ISO UTC instant, a field), `channel` (`chat` \| `email`), `prompt` (the question they answer, optional), `verdict` (`clean`/`held`), `hold_kinds` (kinds only — never the matched term), `off_record` (bool), `source` (`owner_words`); email rows add `week`, `q`, `source_key`. Written with `attribute_not_exists(sk)`, so a replay writes nothing twice. **No row = he said nothing through either door; a held row is stored and never served, and the served payload cannot tell it from silence (ADR-104).** Privacy: a clean entry is public by owner decision 2026-10-04 (DATA_GOVERNANCE Tier 0); a held one is never served | `mcp/tools_owner_words.py` (`log_owner_note`, channel `chat`), `emails.insight_email_parser_lambda` (each answered Story Desk question, channel `email`) — both through `content.owner_words` | `GET /api/owner_words` (`web.site_api_thirdwall`) → `/api/edition` `his_words` (`web.site_api_edition`) | raw_timeseries | empty until his first note |
| `…SOURCE#{journal_analysis, health_check, dropbox_tracker, hevy_id_map, routine_index, email_log#<type>, google_calendar, composite_scores, sleep_unified}` | caches, trackers, sent-mail archive, dead partitions | various (email_log: email lambdas; hevy_id_map: routine_repo) | various | system_state | ✓ (email_log#daily_brief) |
| `INGEST_HEALTH#<source>`, `CANARY#<…>`, `ALERTSTATE#<…>`, `ENTITY_REGISTRY#current`, `BEHAVIOR_REGISTRY#current`, `USER#admin#SOURCE#deletion_log` | ingest liveness, synthetic monitors, alert dedup, static registries, deletion audit | ingestion_framework, operational lambdas | freshness checker, monitors | system_state (#951 — INGEST_HEALTH#/ALERTSTATE#/registries are sks on already-classified pks; CANARY#* and `deletion_log` classified directly) | n/v |

### Registry coverage (closed by #930/#951)

The former "families NOT in the phase-taxonomy registry" gap is closed — every catalogued family now classifies without raising (`tests/test_phase_taxonomy.py` pins each one). The 2026-07-11 sweep's additions:

- **SOURCE families** (were live-but-unclassified — a restart tagger `KeyError` risk): `weight_episodes` + `training_reference` (cross_phase — BENCH-1 14-year reference, per the writer's contract), `macrofactor_meals` + `training_notes` (raw_timeseries — derived projections of raw facts, following their parent partitions), `coach_gen_cache` + `ingest_liveness` + `personal_baselines` + `experiment_suggestions` + `email_digest` (system_state), plus writer-backed-but-empty `food_responses`/`life_events`/`ruck_log` (raw_timeseries) and `deletion_log` (system_state).
- **Non-SOURCE ops pks**, now `_PK_RULES` entries: `EVALUATOR#*`, `RATE#*`, `BOARDSESS#*`, `CANARY#*`, `SYSTEM#*` (dlq-ledger), `OAUTH#*` — all system_state (rows under `OAUTH#matthew`, all with a DynamoDB `ttl`, written by `mcp/core.py`: `SESSION#<token>` — `issued_at`, optional `family`, 24 h; `REFRESH#<hmac digest>` — `family`, `client_id`, `expires`, `issued_at`, the digest being an HMAC-SHA256 under the MCP API key, never the token; `RFAMILY#<id>` — `client_id`, `expires` (90-day absolute cap), `issued_at`, `revoked` once a retired token is replayed; #6639); `PERSONA#*` (Elena/Margaret narrator state) — cross_phase, preserving the de-facto spans-cycles behavior.
- `INGEST_HEALTH#*`, `ALERTSTATE#*`, `ENTITY_REGISTRY#*`, `BEHAVIOR_REGISTRY#*` needed no rule: they are **sk families on already-classified pks** (`USER#system`, `apple_health`, `journal_analysis`).

---

## Sources

Valid source identifiers: `whoop`, `withings`, `strava`, `todoist`, `apple_health`, `hevy`, `eightsleep`, `chronicling`, `macrofactor`, `macrofactor_workouts`, `macrofactor_export`, `garmin`, `habitify`, `notion`, `labs`, `dexa`, `genome`, `supplements`, `weather`, `travel`, `state_of_mind`, `habit_scores`, `character_sheet`, `computed_metrics`, `platform_memory`, `insights`, `decisions`, `habit_causality`, `hypotheses`, `chronicle`, `measurements`, `food_delivery`, `weight_episodes`, `training_reference`, `macrofactor_meals`, `evening_ritual`, `flourishing`, `private_intake`, `felt_probe`, `morning_note`, `owner_words`, `evening_checkin`, `checkin_intake_pairs`

Note: `chronicling` is a historical/archived source — not actively ingesting. `hevy` became the **primary** strength-training source on 2026-05-25 (see ADR-060) — actively ingesting via hourly `hevy-backfill` poll of the Hevy events API; older Hevy records exist as legacy daily aggregates that the MCP `_expand_legacy_aggregate` bridge surfaces as virtual per-workout views. `macrofactor_export` is the explicit source label for workouts arriving via the manual MacroFactor Dropbox CSV export path (Tier 2 — see ADR-061). `habit_scores`, `character_sheet`, `computed_metrics`, `platform_memory`, `insights`, `decisions`, `hypotheses`, `weight_episodes`, `training_reference`, and `macrofactor_meals` are derived/computed partitions, not raw ingested data (the last is a recomputable projection over the raw `macrofactor` food log — see below). `evening_ritual` is reader/self-reported, not device-ingested — see below.

Ingestion methods: API polling (scheduled Lambda), S3 file triggers (manual export), **webhook** (Health Auto Export push — also handles BP and State of Mind), **MCP tool write** (supplements), **on-demand fetch + scheduled Lambda** (weather)

---

## Field Reference by Source

> **Framework-stamped fields (all SIMP-2 framework sources):** `ingestion_framework.py` stamps `pk`, `sk`, `source`, `schema_version`, `ingested_at`, and `phase` (ADR-058: `pilot`/`experiment`) on every item it writes. These fields are not repeated in the per-source tables below.

### whoop

Daily records (`sk = DATE#YYYY-MM-DD`) + workout sub-items (`sk = DATE#YYYY-MM-DD#WORKOUT#<id>`).

**Daily fields:**
| Field | Type | Description |
|-------|------|-------------|
| `recovery_score` | number | 0–100 daily recovery |
| `hrv` | number | Heart rate variability (ms) |
| `resting_heart_rate` | number | RHR (bpm) |
| `strain` | number | 0–21 daily strain |
| `sleep_duration_hours` | number | Total sleep (hours) |
| `sleep_quality_score` | number | 0–100 sleep quality |
| `sleep_performance_percentage` | number | 0–100 sleep performance |
| `sleep_efficiency_percentage` | number | Sleep efficiency % |
| `sleep_consistency_percentage` | number | Circadian consistency % |
| `rem_sleep_hours` | number | REM sleep (hours) |
| `slow_wave_sleep_hours` | number | Deep/SWS sleep (hours) |
| `light_sleep_hours` | number | Light sleep (hours) |
| `time_awake_hours` | number | Time awake (hours) |
| `disturbance_count` | number | Sleep disturbances |
| `respiratory_rate` | number | Breaths/min |
| `spo2_percentage` | number | Blood oxygen % |
| `skin_temp_celsius` | number | Skin temperature °C |
| `kilojoule` | number | Daily energy (kJ) |
| `average_heart_rate` | number | Daily avg HR (bpm) |
| `max_heart_rate` | number | Daily max HR (bpm) |
| `step_count` | number | Whoop's own daily step count, from the day's cycle record (vendor field from 2026-09-21; absent before, never 0-filled). Stored per source beside Apple's `steps` — never merged or compared at write time; which count a reader shows is the read-side resolver's (#4630). Back-fill: `scripts/whoop_steps_backfill_4630.py` |
| `cycle_id` | number | The Whoop cycle id (the vendor's `id` on the cycle record) the row's cycle fields (`strain`, `kilojoule`, `average_heart_rate`, `max_heart_rate`, `step_count`) came from. **One cycle, one day row (#5002):** the row for D carries only the cycle whose `start` is on the UTC day D (`whoop_cycle_day.py::cycle_for_day`), and a cycle id already on the D-1 or D+1 row is refused (`drop_cycle_filed_elsewhere`). A day with no cycle started yet carries no cycle fields (an honest partial). Absent on rows written before #5002; those rows can hold the PRIOR day's still-open cycle copied field-for-field (`scripts/whoop_daily_duplicates_5002.py --dry-run` counts them; removal is the owner's later apply) |
| `cycle_start` | string | The cycle's `start` as the vendor sent it (ISO, UTC) — the instant that decides the row's day (#5002). Absent before #5002 |
| `cycle_end` | string | The cycle's `end` as the vendor sent it; **absent while the cycle is still open** (the vendor sends `null`), so a missing `cycle_end` beside a `cycle_start` marks a cycle still accruing strain/steps (#5002) |
| `sleep_start` | string | ISO timestamp |
| `sleep_end` | string | ISO timestamp |
| `sleep_onset_minutes` | number | Minutes after **UTC** midnight of the sleep-onset instant (`sleep_start` read as UTC, #4624) — not Pacific clock time: 21:44 PT is 04:44 UTC = 284. Read only by the `sleep_onset_consistency_7d` std-dev (midnight-wrapped), so the frame cancels there; convert before showing it as a clock time |
| `sleep_onset_consistency_7d` | number | 7-day onset consistency (std dev) |
| `nap_count` | number | Number of nap sessions (only present when ≥1 nap) |
| `nap_duration_hours` | number | Total nap sleep (hours, in-bed minus awake) |

**Workout sub-items** (`sk = DATE#YYYY-MM-DD#WORKOUT#<id>`). **One key per workout id:** the date is the UTC day the workout STARTED (#4629 box 3, #4644 Q11, the #3913 UTC frame; `whoop_lambda.py::workout_files_under`, the same `_utc_day` the reconciler expects). The vendor returns every workout that overlaps a fetch window, so before #4629 a workout running across 00:00 UTC was written under both days; those stored copies stay until the owner's approved removal (183 ids under two keys on 2026-10-16, `scripts/whoop_workout_history_4629.py --dry-run`). Until then a reader that counts or sums workout rows dedups by `workout_id`.
| Field | Type | Description |
|-------|------|-------------|
| `workout_id` | string | Whoop workout ID (v2 API UUID) |
| `sport_id` | number | Whoop sport type ID |
| `sport_name` | string | Whoop's own `sport_name` label, as the payload sends it (lowercase, hyphenated: `walking`, `weightlifting`, `functional-fitness`, `stretching`; #4629 box 2, `whoop_lambda.py::_extract_workout`). Absent when the vendor sends none — never guessed from `sport_id`. **Rows stored before #4629 still carry the removed hand-written table's label** (`Hiking` for the vendor's walking, `Cross Training` for weightlifting, `Sport_<id>` for unmapped ids — 21 of its 24 ids disagreed with the vendor) until the owner's relabel (#4644 Q10), which moves the old label to `legacy_sport_name`; a row whose `sport_name` differs from its `vendor_sport_name` is such a row |
| `vendor_sport_name` | string | Whoop's own `sport_name` label (capture-all, #4629). Equal to `sport_name` on every row written since #4629 — it names the provenance, so `sport_name == vendor_sport_name` marks a vendor-labelled row. Absent when the vendor sends none, and on rows stored before 2026-10-15 |
| `legacy_sport_name` | string | **Written 2026-10-18** on 1,478 rows (`whoop_workout_history_4629.py --apply --keep-label Yoga`, the owner's "relabel yes"; 15 Yoga rows and 1,044 pre-archive rows carry none). The pre-#4629 table label, kept as an alias by the relabel of stored history (#4644 Q10 recommended answer: "yes, vendor names, old label kept as an alias"). No writer in the repo produces it; `scripts/whoop_workout_history_4629.py --dry-run` counts the rows the relabel would touch |
| `start_time` | string | ISO timestamp |
| `end_time` | string | ISO timestamp |
| `strain` | number | Workout strain |
| `average_heart_rate` | number | Avg HR during workout |
| `max_heart_rate` | number | Max HR during workout |
| `kilojoule` | number | Energy (kJ) |
| `distance_meter` | number | Distance (meters) |
| `zone_0_minutes` through `zone_5_minutes` | number | Time in each HR zone (minutes), from the vendor's `zone_durations`. **Absent, not 0,** when Whoop's score is null (unscored workout) or a zone is missing — a missing value is never stored as 0 (ADR-104; `whoop_lambda.py::zone_minutes_from_score`, #4629) |

### withings
| Field | Type | Description |
|-------|------|-------------|
| `weight_kg` | number | Body weight (kg, source of truth) |
| `weight_lbs` | number | Body weight (lbs, derived) |
| `fat_mass_lbs` | number | Fat mass (lbs) |
| `fat_free_mass_lbs` | number | Fat-free/lean mass (lbs) |
| `fat_ratio_pct` | number | Body fat percentage |
| `muscle_mass_lbs` | number | Muscle mass (lbs) |
| `bone_mass_lbs` | number | Bone mass (lbs) |
| `hydration_kg` | number | Body water mass (kg) |
| `heart_pulse` | number | Heart rate at weigh-in (bpm) |
| `measurement_timestamp` | number | Unix epoch of measurement |
| `measurement_time_utc` | string | ISO timestamp of measurement |
| `measurement_attrib` | number | Withings attribution code of the day's latest group, as sent (0 device, 1 ambiguous, 2 manual …). Owner-only (#4642) |
| `measurement_group_attribs` | list | `{timestamp, attrib}` for every group bucketed to this DATE# (UTC), as sent; capture only, never selects the day's weigh-in (#4644). Owner-only (#4642) |
| `captured_at` | string | ISO timestamp of ingestion |

**History and the 2026-02-21 import (#6679).** Stored history starts at the vendor's own first weigh-in, 2012-06-04 (`history_start` on the registry entry; read it with `source_registry.history_start()`). Rows dated before 2026-02-22 came from a one-time import (`raw/withings/measurements/`) that carries `captured_at` but no `ingested_at`, and stores pulse as `heart_pulse_bpm` (the Lambda writes `heart_pulse`). That import kept one measure group per day and missed three weigh-in days; `deploy/backfill_withings_6679.py` replays them through the Lambda's own parser, adding only the fields a row lacks. `get_freshness_status` reports a stored start later than `history_start` as `truncated_history`, and `get_date_range` returns the ingested span (`coverage`, `coverage_status`) so an empty window is never read as "no weigh-in".

Two device modes (#3417, ADR-154 amendment 2026-09-01): a plain stand-on weigh writes **weight only**; a full scan (handles held) also writes the impedance-derived composition fields (fat/muscle/bone/hydration + the BodyScan 2 set below). Composition is therefore **behavioral/sparse** — present only on full-scan days (first: 2026-08-16). Absence of composition on a weigh-day means a basic weigh happened, not a device or pipeline failure (ADR-104). The `lean_mass_delta_14d`/`fat_mass_delta_14d` fields once documented here were **never written**: their computation was deleted 2026-07-04 (#486/B-3) having never produced a value, and stays deleted by recorded decision (ADR-154 amendment 2026-09-01).

Note: every mass metric is written in kg with a derived lbs twin — `fat_mass_kg`, `fat_free_mass_kg`, `muscle_mass_kg`, `bone_mass_kg` accompany the `*_lbs` fields above. Additional conditional fields are written whenever the device reports them (all in `MEAS_TYPES` in `withings_lambda.py`): `height_m`, `systolic_blood_pressure`, `diastolic_blood_pressure`, `temperature_c`, `body_temperature_c`, `skin_temperature_c`, `spo2_pct`, `pulse_wave_velocity_mps`, `vo2_max`, ECG intervals (`qrs_interval_ms`, `pr_interval_ms`, `qt_interval_ms`), and `vascular_age`.

**BodyScan 2 fields (#2782, first fired 2026-08-16 — owner-decided ingest-all):**
`extracellular_water_kg`, `intracellular_water_kg`, `visceral_fat_index` (unitless), `bmr_kcal` (label inferred from device class — BodyScan publishes BMR, value is kcal-scale), `eda_feet`/`eda_left_foot`/`eda_right_foot` (electrodermal activity / nerve health), `afib_result` (0 = screening ran, not detected — an event-class medical result, never a trend stat), `metabolic_age`, and segmental body composition `{fat_free_mass,fat_mass,muscle_mass}_{torso,left_arm,right_arm,left_leg,right_leg}_kg` (15 fields; no lbs twins). **Segment mapping is magnitude-inferred, not vendor-documented** — the `position` attribute→limb map in `SEGMENT_POSITIONS` was derived from the live 2026-08-16 capture (torso carries the dominant share; the type-173 five-segment sum equals scalar `fat_free_mass_kg` exactly, which pins the semantics); an anatomically absurd future reading means the mapping, not the body, changed. **VERIFIED LIVE 2026-08-22 (#2994), and until that date these 15 fields had never been written at all**: #2794 added the parsing branch and left the `getmeas` request built from `MEAS_TYPES` alone, which does not contain 173/174/175, so the transform could never be fed them — this paragraph described a capability the platform did not have, while the transform's own tests stayed green on a fixture the real request could not produce. After the fix the `2026-08-16` row carries all 15: torso 48.76 / legs 15.48, 15.35 / arms 6.33, 6.16 kg fat-free, summing to 92.08 = the scalar, so the mapping is now confirmed through the production path rather than from an exploratory unfiltered call. `spo2_pct` **zero is never stored** (the device transmits 0 on a failed measurement — ADR-104 absence, not a reading).

**Privacy tiers (PhenoAge posture):** `vascular_age`, `metabolic_age`, and `afib_result` are **Tier-2 owner-only** — never on a public surface and never quoted into an AI narrative context. **This paragraph is no longer the source of truth (#2803):** the ruling is now structure in `lambdas/privacy/field_tiers.py`, and `tests/privacy_tier_wiring.py` AST-derives every module mentioning a Tier-2 field and requires a recorded SAW/EXCLUDED decision per pair — a public/AI-family consumer may only be `EXCLUDED`, so a new reader of one of these fields fails the build before merge. `mcp/tools_data.py`'s strip set derives from the same registry rather than restating it. Edit the registry, not this line. **Correction (#2809, 2026-08-20):** the #2782 "all current consumers are field-selective" claim was FALSE — `mcp/tools_data.py`'s generic row dumpers (`_get_latest`, `_get_daily_summary`, `tool_get_date_range`, `_find_days_filter`) returned full withings rows, Tier-2 trio included, into Claude conversation context; #2782's sweep enumerated site_api_body/rollups/ai_context + `mcp/tools_health.py` and missed `mcp/tools_data.py` entirely. Fixed by a field strip at each dumper (`TIER2_STRIP_FIELDS` in `mcp/tools_data.py`) rather than by re-litigating the sanctioned exception — MCP remains the owner-only surface, but a "dump the row" path is not the same thing as a "pick fields on purpose" path, and only the latter is the sanctioned one. Any future consumer of the withings partition must pick fields explicitly, or strip Tier-2 explicitly if it can't — see the NEW_SIGNAL_PLAYBOOK step-7 consumer table, which now names `mcp/tools_data.py` so this miss can't repeat.

**SoT rulings (#2782):** weight/body-comp SoT = Withings (unchanged, now including segmental + water compartments). `heart_pulse` and `spo2_pct` are **ancillary** to Whoop (Whoop stays the HR/recovery truth surface); `bmr_kcal` is a cross-check against MacroFactor's expenditure model, never a substitute for it.

### strava
Day-level aggregates (rolled up from individual activities):

| Field | Type | Description |
|-------|------|-------------|
| `total_distance_miles` | number | Sum of all activity distances |
| `total_elevation_gain_feet` | number | Sum of elevation gain |
| `total_moving_time_seconds` | number | Sum of moving time |
| `activity_count` | number | Number of activities |
| `sport_types` | list | Sorted distinct sport types for the day |
| `total_zone2_seconds` | number | Sum of per-activity Zone 2 seconds |
| `total_kilojoules` | number | Energy output — **legacy-only** (pre-migration records; not written by current code, but still read by hypothesis engine and nutrition tools) |

Field aliases supported in queries:
- `distance_miles` → `total_distance_miles`
- `elevation_gain_feet` / `elevation_gain` → `total_elevation_gain_feet`

Individual activity records (inside `activities` list) include:

| Field | Type | Description |
|-------|------|-------------|
| `name` | string | Original Strava activity name (never overwritten) |
| `enriched_name` | string | Auto-generated label with location, stats, recovery context, percentile rank |
| `enriched_at` | string | ISO timestamp of last enrichment |
| `sport_type` | string | Activity type (Run, Hike, WeightTraining, etc.) |
| `distance_miles` | number \| null | Distance. **`null` means not measured, `0` means measured zero** — see the population rule below |
| `total_elevation_gain_feet` | number \| null | Elevation gain. Same null-vs-zero semantics as `distance_miles` |
| `moving_time_seconds` | number | Moving time |
| `average_heartrate` | number | Avg HR (bpm) |
| `max_heartrate` | number | Max HR (bpm) |
| `kilojoules` | number | Energy output |
| `pr_count` | number | Strava PRs set |
| `location_city` | string | City near activity start (new activities only) |
| `location_state` | string | State near activity start (new activities only) |
| `location_country` | string | Country (new activities only) |
| `start_date_local` | string | Local start time |
| `strava_id` | string | Strava activity ID |

Note: `location_*` fields are only populated on activities ingested after 2026-02-22. Historical records have null location.

Note: `enriched_name` is written nightly by the `activity-enrichment` Lambda. Original `name` is always preserved and never overwritten.

Note: `search_activities` searches both `name` and `enriched_name` — keyword searches will match renamed activities (e.g. "Machu Picchu", "Mailbox Peak") via the enriched label.

**Distance / elevation population rule (#2331, ADR-104).** Strava never omits `distance` or `total_elevation_gain` — it sends `0.0` for a bench-press session exactly as it sends `0.0` for a pancake-flat run. The derived `distance_miles` / `total_elevation_gain_feet` therefore state *whether the metric was measured for that activity*, and are `null` when it was not:

- **Out of population** — gym / court / studio / fixed-machine types (`WeightTraining`, `Workout`, `Yoga`, `HighIntensityIntervalTraining`, `Elliptical`, tennis and the rest): distance and elevation are not properties of the activity, so both stay `null`. Water sports (`Swim`, `Sail`, `Rowing`, …) are in the *distance* population but out of the *elevation* one.
- **No measurement channel** — `trainer: true` (indoor, no GPS — every WHOOP-synced session) or `manual: true` (hand-logged): a `0` there is an unmeasured field, so it stays `null`. A non-zero value on such a record is kept (a footpod treadmill run has a real distance).
- **Measured zero** — a distance-bearing type recorded with a device: `0` is stored as `0` and belongs in the distribution.

The per-type decision table is `lambdas/ingestion/strava_population.py`; its type set is checked against the machine-generated census `config/strava_activity_type_census.json` (regenerate with `python3 scripts/strava_type_census.py --write`). The raw `distance_meters` / `total_elevation_gain_meters` are always stored verbatim, so the derivation can be redone at any time — `scripts/reconcile_strava_measured_zero.py` does exactly that for historical rows.

This population is the denominator of every all-time "top N%" distance/elevation claim (`enrichment_lambda.build_percentile_lookup`, `search_activities`). The day-level `total_*` sums are unaffected: an absent value and a measured `0` both contribute nothing.

**Multi-device duplicates are STORED, and removed at the read seam (#4419).** When WHOOP and a Garmin (or Hevy's own push) both sent one session to Strava, the day row holds both copies (and, for rows written before #6685, its stored `activity_count` / `total_*` summed them; since #6685 the writer sums over `dedup_activities`, and `deploy/repair_strava_echo_totals_6685.py` recounts the old rows without touching `activities`) — 2024-09-04 → 2025-05-10 holds 394 walk records for ~211 walks. Readers never see that: every DynamoDB reader that can be handed this partition returns its rows through `common.strava_read_seam.strava_read_seam`, which drops the duplicate copies (`dedup_activities` — same sport and a start within 15 min, or different devices with ≥ 80% of the shorter one's interval inside the other), keeps the copy with the measured distance, takes its heart-rate family from the other copy when its own average is missing or < 70 bpm (the 2024 Garmin walk copies read 49–57), and recomputes the totals the writer carries with the writer's formula (`day_totals`, pinned to `strava_lambda.transform` by a parity test). Read-time only fields: `activities_deduped` (row), `duplicate_activity_count` (row, when something was dropped), `hr_from_strava_id` (activity, when its HR came from the dropped copy). `data_export_lambda` opts out by name and exports the partition verbatim. Garmin is paused (ADR-074), so live days are single-device and the seam is a no-op on them. **The ingest stores every activity the vendor lists (#5696)** — the 120 s any-sport drop `strava_lambda._dedup` applied until 2026-11 is gone (7 activities in the 90 days to 2026-11-10 were never stored, one the Apple Watch's own walk), so the seam is the only place a copy is removed. Its one exception to "richer copy wins" is the echo rule: Hevy's own push (`device_name` "Hevy") loses to a device recording covering ≥ 80% of its interval, and to any recording on an exact richness tie; a partial WHOOP chunk still loses to the push (#4627).

### todoist
| Field | Type | Description |
|-------|------|-------------|
| `completed_count` | number | Tasks completed that day |
| `active_count` | number | Active tasks at time of sync |
| `overdue_count` | number | Overdue tasks |
| `due_today_count` | number | Tasks due today |
| `priority_counts_vendor` | object | **The stored fact (#4635).** Active-task count per Todoist API priority integer, keyed by that integer as the vendor sent it (`"1"`..`"4"`; `"unknown"` only when a task carried no usable priority). The API scale is 1 = normal … 4 = urgent. Absent on rows written before #4635. |
| `priority_breakdown` | object | **Derived** from `priority_counts_vendor` in the app's order: `p1_urgent` = API 4, `p2_high` = API 3, `p3_medium` = API 2, `p4_normal` = API 1. On a row WITHOUT `priority_counts_vendor` the labels are mirrored (API 1 was stored as `p1_urgent`); `mcp/tools_todoist.py::priority_breakdown` is the read seam that returns the right view for both generations, and `deploy/repair_vendor_flags_4635.py` rewrites the old rows. |
| `completed_tasks` | list | List of completed task objects |
| `completions_by_project` | object | Completion count per project |
| `tasks_due_today` | list | List of today's due tasks |

A task object's `priority` (in `completed_tasks` and `tasks_due_today`) is the Todoist API integer exactly as sent — 4 is the app's p1. It is omitted when the vendor sent none; it is never defaulted.

### apple_health

Data ingested via two paths:
- **S3 XML import** — manual Apple Health export (full history, all fields below)
- **Health Auto Export webhook** — automated push from iOS app every 4 hours (CGM + selected metrics)

Both paths merge into the same `apple_health` DynamoDB records via `update_item` (no overwrites).

**Standard fields (XML export):**

| Field | Type | Description |
|-------|------|-------------|
| `steps` | number | Step count |
| `active_calories` | number | Active calories burned (daily sum) |
| `basal_calories` | number | Basal/resting calories (daily sum) |
| `vo2max` | number | Estimated VO2 max |
| `heart_rate` | number | Average heart rate (daily avg) |

Note: the XML import path (`apple_health_lambda.py` `QUANTITY_RECORDS`) writes many more fields than the rows above: `hrv_sdnn`, `weight_lbs`, `bmi`, `body_fat_pct`, `lean_mass_lbs`, `waist_inches`, `spo2_pct`, `respiratory_rate`, `resting_heart_rate`, `walking_heart_rate_avg`, `bp_systolic`/`bp_diastolic`, `blood_glucose_mgdl`, `walking_steadiness_pct`, `distance_cycling_miles`, ~36 `nutrition_*` fields, plus workout aggregates (`workouts`, `workout_count`, `workout_total_minutes`, `workout_types`), sleep aggregates, and CGM daily aggregates. **Caveat:** the XML path writes UNSUFFIXED HR/HRV/SpO2/respiratory fields with no Apple-device tier filtering — the Tier-2 `_apple` suffix system exists only in the HAE webhook Lambda.

**Percent scale (#6683): every `*_pct` field in this partition is a percent, 0–100.** The retired XML import path (the 2026-02-22 bulk run, the S3-trigger `apple_health_lambda` retired by #474, and its 2026-06-20 one-time run) copied HealthKit's "%" quantities as export.xml holds them, as 0–1 fractions: `spo2_pct`, `body_fat_pct`, `walking_steadiness_pct`, `walking_double_support_pct` and `walking_asymmetry_pct` on those rows. The HAE webhook, the only live writer, stores the same quantities as percents, pinned by `tests/test_apple_health_pct_scale_6683.py`. The decision: keep every field name and put the fraction rows on 0–100. No field is renamed and no reader rescales. `deploy/normalise_apple_health_pct_6683.py` holds the per-field scale rule (`SCALE_RULES`). It multiplies the fraction rows by 100 with conditional, idempotent writes. It runs as a dry run by default, and `--apply` needs owner approval. Its `--check` is the full-partition acceptance range check. Until that apply has run, the historical rows named above are still fractions. `walking_asymmetry_pct` is often a real sub-1 percent, so its scale is read from the row's `walking_double_support_pct` (the export path wrote both on one row). A row carrying `_rd_walking_asymmetry_pct` is webhook-written and stays as it is. The CGM `blood_glucose_time_*_pct` fields are computed `n / total * 100` by every writer and were always percents. A new `*_pct` field needs a rule in `SCALE_RULES` (the test fails on an unclassified webhook field, and `--check` fails on an unclassified stored one).

**Export day sums are multi-source sums (#6684).** Both XML import runs that wrote this partition — the 2026-02-22 bulk import (3,864 rows, 2012-06-03..2026-02-21) and the 2026-06-20 one-time import (7 rows, 2026-06-14..20) — added every `<Record>` of a summed type for the day across ALL HealthKit writers (`day_sums[date][field] += value`, no `sourceName` filter, no overlap removal). An export holds every writer's samples (phone, watch, Garmin Connect, WHOOP, other apps), so on a day more than one wrote the same type the stored value is their total, not one source's day. The raw zone keeps only the parsed sums and the original export.xml was not retained, so these days cannot be re-derived; they are tagged field by field:

| Field | Type | Description |
|-------|------|-------------|
| `aggregate_unreliable_fields` | list | The summed fields (`steps`, `active_calories`, `basal_calories`, `flights_climbed`, the distances, the `nutrition_*` totals; `common.apple_health_export_sums.EXPORT_SUM_FIELDS`) whose stored value IS the export parser's sum — matched against the raw export object carrying the row's own `ingested_at`. A field a later writer replaced is not listed. |
| `aggregate_unreliable_reason` | string | `export_multi_source_sum_6684` |
| `aggregate_unreliable_at` | string | ISO-8601 UTC time the tag was written |

**Read rule:** the platform read seam (`common.strava_read_seam.strava_read_seam`, which every generic reader already calls, and so the MCP `query_source` chokepoint, `digest_utils.query_range*` and the site API's `_query_source`) drops the listed fields from an `apple_health` row, so the day reads as having no value for them (absent, never 0) and a resolver falls through to its next source (steps go to Garmin, for example). Every other field on the row is untouched, the stored values are kept, and the seam's `keep_duplicates` opt-out returns the row verbatim. Writer of the tag: `deploy/tag_apple_health_export_sums_6684.py` (dry run by default; the owner runs `--apply`; `--untag --apply` reverses it). Method and counts: `docs/audits/APPLE_HEALTH_EXPORT_SUMS_6684.md`.

**Activity / energy fields (webhook — Tier 1, all readings):**

| Field | Type | Description |
|-------|------|-------------|
| `active_calories` | number | Active calories burned (daily sum — the #4628 delivered-readings sum, see `delivered_readings_only`) |
| `basal_calories` | number | Basal metabolic calories (daily sum — the #4628 delivered-readings sum) |
| `total_calories_burned` | number | Derived: active + basal (Apple Watch TDEE) |
| `steps` | number | Step count (daily sum — the #4628 delivered-readings sum) |
| `steps_pacific_day` | number | **#6432.** The PACIFIC calendar day's step total, on the `DATE#<Pacific day>` row: the sum of every counted reading (echoes out, #4969) in the additive steps archive whose own timestamp falls on that Pacific day — read from the two UTC-day objects the day straddles. `steps` stays the UTC-day sum (the #3677 keep-UTC frame, unchanged). Set by `health_auto_export_additive.apply_archived_sums` for both Pacific days a steps delivery touches (SET, never GREATEST); rows before it are filled by `scripts/hae_steps_pacific_backfill_6432.py` (dry-run by default; the owner/driver runs `--apply`). From `METRIC_TRUTH["steps"].effective_from` this is the Apple field the steps resolver reads; a post-switch row without it has no Apple candidate. |
| `flights_climbed` | number | Floors climbed (daily sum — the #4628 delivered-readings sum) |
| `distance_walk_run_miles` | number | Walking + running distance (daily sum, miles — the #4628 delivered-readings sum, counted **once per UTC minute**: #4968, since the 2026-10-25 HAE reconfiguration two automations deliver the same minute stamped at different run-seconds, so `health_auto_export_additive.day_value` sums the largest counted reading of each minute — `MINUTE_COLLAPSE_FIELDS`; the archive keeps every copy) |
| `distance_minute_collapse_4968` | map | **#4968 correction marker.** `{corrected_at, previous, rule}` on a row whose `distance_walk_run_miles` was recomputed from the additive archive under the once-per-minute rule by `scripts/hae_distance_minute_repair_4968.py --apply` (dry run by default; the owner/driver runs `--apply`, which backs the rows up to `backups/hae-distance-4968/` first). `previous` is the double-counted value it replaced. Absent on rows the repair did not change |
| `delivered_readings_only` | boolean | **#4628 (owner Q2 "b — readings stay in S3, one daily value per source in DynamoDB", Q3 "labelled 'what the phone delivered'", 2026-10-17).** `true` when the row's five additive fields (`steps`, `active_calories`, `basal_calories`, `distance_walk_run_miles`, `flights_climbed`) are the sum over unique reading timestamps of every reading the phone DELIVERED for this UTC day — each delivery merged into `raw/matthew/additive_readings/<field>/YYYY/MM/DD.json` (the `apple_health` raw_layout `additive_<field>` sub_layouts; resolve with `raw_date_key`), a re-sent reading counted once, a re-sent timestamp with a CHANGED quantity kept as a revision (every version in the object's `revisions` map, `{source: {timestamp: [[received_at, qty], ...]}}`, ordered by the webhook's receipt time — also stamped on each raw delivery as `received-at` S3 metadata — and the reading counts at its newest version; a version already delivered never moves it again), every device source summed (no cross-source max), written without GREATEST. It means *what the phone delivered*, not the day: on non-walk days the phone under-delivers against the wrist count, so this is not a complete daily step total (which device a steps read uses is the read-side truth facet, Q4). Absent on rows written before the fix, or by a delivery whose archive could not be read (that delivery keeps the old payload-max under GREATEST). Writer: `lambdas/ingestion/health_auto_export_additive.py`. Rows from 2026-06-21 stored before the fix are rebuilt from the raw delivery archive by `scripts/hae_additive_backfill_4628.py` (dry-run by default; the owner/driver runs `--apply`), which sets the same stamp — a rebuilt row holds what the phone delivered, and readings the phone never delivered cannot be recovered (#4628 box 4) |
| `_rdc_<field>` | map | **#4969 (owner ruling 2026-10-27, option c): an untagged copy of a watch-tagged minute counts once.** Companion of a generic `_rd_<field>` reading map: `{timestamp: "untagged" | "watch"}` for the readings delivered with NO source tag or with the watch's tag (`watch_presence.is_watch_source`, so the combined `Watch|Matt 17` tag counts; other devices are not listed). An untagged reading whose UTC minute also holds a watch-tagged reading is the same minute exported twice (the 2026-10-25 HAE reconfiguration re-sent the day tagged): the `_rd_` map keeps both keys (capture-all) and the day value — sum or mean — counts the tagged one. Two real devices in one minute are never resolved against each other, and an untagged minute with no watch reading still counts. The five additive fields apply the same rule to their archive object's `_unknown` bucket (`health_auto_export_additive.day_value`; the object keeps every copy). Absent on maps written before the guard, where no echo is inferred. Writer: `lambdas/ingestion/health_auto_export_echo.py`; one day's stored totals are re-derived by `scripts/hae_echo_rederive_4969.py` (dry run by default, counts only; the driver runs `--apply`) |
| `distance_cycling_miles` | number | Cycling distance (daily sum, miles) — 2026-06-20 capture-everything expansion |
| `distance_swimming_miles` | number | Swimming distance (daily sum, miles) — 2026-06-20 |
| `distance_snow_miles` | number | Downhill snow-sports distance (daily sum, miles) — 2026-06-20 |
| `vo2max` | number | Estimated VO₂ max (daily avg) — Apple/Watch is the only source; 2026-06-20 |
| `walking_heart_rate_avg` | number | Walking heart-rate average (daily avg) — 2026-06-20 |
| `walking_steadiness_pct` | number | Apple Walking Steadiness (daily avg, %, 0–100 — #6683) — fall-risk proxy; 2026-06-20 |
| `physical_effort` | number | Physical Effort / estimated MET intensity (daily avg) — 2026-06-20 |
| `cycling_ftp_watts` | number | Cycling Functional Threshold Power (daily avg, watts) — fitness benchmark; 2026-06-20 |
| `weight_lbs` | number | Body mass from HAE (Tier 1 fallback since v1.4.2 — Withings remains SOT but its API has sync delays) |

> **2026-06-20 capture-everything note:** the additive distances (`distance_cycling_miles`/`distance_swimming_miles`/`distance_snow_miles`) join `_ACTIVITY_MAX_FIELDS` — max-across-sources dedup (same as `steps`) to avoid iPhone + Watch + Strava double-counting. Per-sample *workout dynamics* (cycling/running power, cadence, ground contact, stride, vertical oscillation) are deliberately NOT promoted to daily fields — a daily average is noise; they are preserved in the raw S3 payload archive (`raw/{user}/health_auto_export/`) and the Workouts feed, surfaced per-workout if ever needed.

**Gait / mobility fields (webhook — Tier 1, Apple Watch exclusive):**

| Field | Type | Description |
|-------|------|-------------|
| `walking_speed_mph` | number | Average walking speed (mph) — strongest single mortality predictor |
| `walking_step_length_in` | number | Average step length (inches) — earliest aging gait marker |
| `walking_asymmetry_pct` | number | Left/right gait asymmetry (%, 0–100 — #6683; a sub-1 value is a real small percent) — injury/compensation indicator |
| `walking_double_support_pct` | number | Double support time (%, 0–100 — #6683) — balance/fall risk proxy |
| `_rd_walking_speed_mph`, `_rd_walking_step_length_in`, `_rd_walking_double_support_pct`, `_rd_walking_asymmetry_pct` | map | Reading-level map {timestamp: quantity} (#4628) — the gait day value is the MEAN of this merged map, so an incremental sync no longer overwrites the day with its own average |

Note: Gait metrics are Apple Watch exclusive. Walking speed <1.0 m/s (2.24 mph) is a clinical flag. Sustained asymmetry >3-4% indicates compensation for pain/injury. These fields are available from v1.1.0 of the webhook Lambda.

**Caffeine (webhook — Tier 1, SOT for caffeine):**

| Field | Type | Description |
|-------|------|-------------|
| `caffeine_mg` | number | Daily caffeine intake (mg, summed from water/caffeine tracking app) |
| `_rd_caffeine_mg` | map | Reading-level dedup map {timestamp: quantity} — incremental sync deduplication |

Note: Caffeine SOT moved from MacroFactor to Apple Health as of v2.28.0. Logged via dedicated water/caffeine app → Apple Health → webhook. MacroFactor `total_caffeine_mg` retained as secondary reference but is no longer authoritative.

**Audio exposure (webhook — Tier 1):**

| Field | Type | Description |
|-------|------|-------------|
| `headphone_audio_exposure_db` | number | Average headphone audio level (dBASPL) — hearing health |

**Cross-device reference fields (webhook — Tier 2, Apple Watch readings only):**

| Field | Type | Description |
|-------|------|-------------|
| `heart_rate_apple` | number | Average HR from Apple Watch only (bpm) |
| `resting_heart_rate_apple` | number | RHR from Apple Watch only (bpm) |
| `hrv_sdnn_apple` | number | HRV SDNN from Apple Watch only (ms) |
| `respiratory_rate_apple` | number | Respiratory rate from Apple Watch only (breaths/min) |
| `spo2_pct_apple` | number | SpO2 from Apple Watch only (%, 0–100 — #6683). The unsuffixed historical `spo2_pct` (XML path, no device filter) is a separate field on the same scale |

Note: Tier 2 fields are suffixed with `_apple` to avoid colliding with SOT fields from Whoop/Eight Sleep/Garmin. Readings from non-Apple devices (Eight Sleep, Whoop, MacroFactor) are filtered out at ingestion time. Use for cross-device validation via `get_device_agreement`.

**Apple Watch daily metrics (webhook — #4970, the Ultra 4 from 2026-10-16; ADR-154 steps 2, 3 and 6):**

Field names are fixed here so #4969's raw-capture diff and #4971/#4972 build on them. Every field below is written by the HAE webhook (`lambdas/ingestion/health_auto_export_lambda.py`; the watch entries are `WATCH_METRIC_DEFS` in its sibling `health_auto_export_watch.py`), with the privacy tier declared in `lambdas/privacy/field_tiers.py` (`apple_health`) before the first watch reading merges. **Tier** uses the governance scale: *public* (unlisted, TIER_PUBLIC by omission), *Tier 1 internal* (owner tooling and AI context, never published), *Tier 2 owner-only* (never a public surface, never quoted into an AI narrative). **Source filter:** "Apple device" = the webhook's Tier-2 `is_apple_device()` filter (iPhone or Watch source names); a vendor mirror (WHOOP, Withings) writing the same HealthKit type is dropped, so nothing here overwrites or averages with Whoop or Eight Sleep (capture-all per source; any combining is the read-side `METRIC_TRUTH` resolver, #4630/#4975). **Summarize:** the HAE automation should send raw samples (summarize OFF) for every field here: each is deduped by reading timestamp in a `_rd_<field>` map (the day value is the map's mean for averages, its sum for the additive fields), so a summarized daily point is also correct on its own, but switching mid-day between the two double-counts the additive ones.

| Field | HAE metric | Unit · day value | Tier | Source filter | Absence semantics (ADR-104) |
|-------|-----------|------------------|------|---------------|-----------------------------|
| `wrist_temp_sleep_c_apple` | Apple Sleeping Wrist Temperature | °C (degF converted on write) · mean of the night's samples | Tier 2 owner-only | Apple device | Absent = no sleep-tracked night with a Sleep Focus (not worn, or charging overnight). A 0 is a failed measurement, dropped as absent. The deviation from a 28-day baseline is a read-side derivation, never stored as a fact here |
| `respiratory_rate_apple` | Respiratory Rate | breaths/min · mean | Tier 1 internal | Apple device (WHOOP's mirror dropped) | Absent = no sleep-tracked night; 0 dropped as absent |
| `spo2_pct_apple` | Blood Oxygen Saturation | % · mean | Tier 2 owner-only | Apple device (WHOOP and Withings mirrors dropped) | Absent = no background or spot reading that day; 0 dropped as absent (the Withings SpO2 precedent, #2782) |
| `breathing_disturbances_apple` | Breathing Disturbances | events/hr · mean of the nights in the UTC day | Tier 2 owner-only (sleep-apnea screen, diagnostic-class) | Apple device | Absent = no sleep-tracked night. **0 IS a reading** (no disturbances), never dropped |
| `cardio_recovery_bpm_apple` | Cardio Recovery | bpm drop at 1 min · mean of the day's workouts | Tier 1 internal | Apple device | Absent = no qualifying workout that day (normal on a rest day, never a 0); 0 dropped as absent |
| `daylight_minutes_apple` | Time in Daylight | min · sum over unique timestamps | public | Apple device | Absent = no watch reading delivered for the day; 0 on a worn day is a real reading. A reader may read absence as 0 only on a day whose `watch_last_reading_epoch_apple` shows the watch was worn |
| `environmental_audio_db_apple` | Environmental Audio Exposure | dBASPL · sample mean (not a time-weighted Leq) | public | Apple device | Absent = no exposure samples that day |
| `exercise_minutes_apple` | Apple Exercise Time | min · sum over unique timestamps | public | Apple device | Absent = no watch reading delivered for the day, which is unknown, not 0, unless `watch_last_reading_epoch_apple` shows the watch was worn |
| `stand_minutes_apple` | Apple Stand Time | min · sum over unique timestamps | public | Apple device | Absent = no watch reading delivered for the day, which is unknown, not 0, unless `watch_last_reading_epoch_apple` shows the watch was worn |
| `stand_hours_apple` | Apple Stand Hour | hours stood · sum over unique timestamps | public | Apple device | Absent = no watch reading delivered for the day, which is unknown, not 0, unless `watch_last_reading_epoch_apple` shows the watch was worn |
| `watch_last_reading_epoch_apple` | (derived: any watch-sourced reading, every metric, mapped or not) | epoch seconds, UTC · GREATEST-on-merge | Tier 1 internal | source names an Apple Watch (`ingestion.watch_presence.is_watch_source`, NO-BREAK SPACE-normalised); a reading with no source never counts | The dead-man's presence stamp. Absent on a day with no watch-sourced reading; the `watch` registry dead-man (36 h) reads the newest one |

The watch also lights up fields mapped before it existed. They keep the names they have carried since the 2026-06-20 mapping (the historical XML import's rows use the same unsuffixed `vo2max` / `walking_heart_rate_avg` / `walking_steadiness_pct`), because a rename would split one metric's history across two names. The `apple_health` partition already names the source. Since #4970 the averaged ones take the same timestamp-keyed day mean, and the physiological ones drop a 0 as absent:

| Field | Tier | Absence semantics |
|-------|------|-------------------|
| `hrv_sdnn_apple` | Tier 1 internal (SDNN; Whoop's `hrv` is RMSSD, so the two are never averaged as-is) | Absent = watch not worn overnight or no background sample; 0 dropped |
| `resting_heart_rate_apple` | Tier 1 internal | Absent = not enough worn rest time for Apple to compute one; 0 dropped |
| `walking_heart_rate_avg` | Tier 1 internal | Absent = no qualifying walk that day; 0 dropped |
| `vo2max` | public | Estimate only after an outdoor walk, run or hike with GPS. Absent on most days, which is normal; the `watch_fitness` liveness bar is 14 days; 0 dropped |
| `walking_steadiness_pct` | Tier 1 internal (fall-risk class) | A weekly estimate. Absent on most days; 14-day bar |
| `physical_effort` | public | Absent = no activity samples (sedentary or not worn) |

**Freshness (registry `apple_health.hae_datatypes`):** `watch_overnight_vitals` (2 d), `watch_hrv` (2 d, `hrv_sdnn_apple` alone), `watch_resting_hr` (2 d, `resting_heart_rate_apple` alone), `watch_heart` (2 d, walking HR / cardio recovery), `watch_activity` (2 d) and `watch_fitness` (14 d) are day-level liveness groups: they narrate and never alarm. HRV and resting HR have had their own bars since #6711: they arrive on the phone's heart automation, which can stall alone, and inside the old any-of `watch_heart` group walking HR hid a 23-day heart stall (docs/HAE_SETTINGS.md). `watch` carries the one alarming bar, `dead_man: {field: watch_last_reading_epoch_apple, stale_hours: 36, armed_after: 2026-10-20T00:00Z}`; before `armed_after` an absent stamp is status `pending` (reported, never counted: the field exists only from the webhook deploy), after it an absent stamp is stale. The freshness checker (`ingestion.watch_presence.check_dead_men`) folds a stale or unreadable dead-man into `StaleSourceCount`, the metric the existing `slo-source-freshness` alarm watches (`to_digest=True`: it reaches the daily digest). The checker runs daily, so it fires on the first run after the 36 h mark (60 h at the latest). `get_freshness_status` reports the same rows as `device_dead_men`.

**Not here, by lane:** Apple sleep stages (`sleep_*_apple`) are #4971's. ECG results, heart-rate notifications, AFib burden and the medication log are #4972's (event-class rhythm data, owner-only). Workouts are #4973's (the `apple_workouts` map, below).

**Apple sleep fields (webhook `sleep_analysis` — Apple devices only, #4971, epic #4967):**

Writer: `lambdas/ingestion/health_auto_export_sleep.py` (`APPLE_SLEEP_FIELDS` is the field set; `tests/test_hae_apple_sleep_4971.py` pins every rule below). Owner ruling 2026-10-17: "keep both [Whoop and Apple Watch], so we can figure out whether we average the result set or determine primary and backup source" — so the watch's night is stored **beside** Whoop's and Eight Sleep's, never on their fields, and **no `METRIC_TRUTH` facet reads it as truth**; the dual-wear agreement study (#4974) reads it next to them. **Privacy: every field below is Tier-2 owner-only** (`lambdas/privacy/field_tiers.py`), like Whoop's unpublished `time_awake_hours` — publishing one is a new ADR-155 stamp.

- **Source filter.** HealthKit carries Whoop's and Eight Sleep's nights too, exported under `sleep_analysis` with `source: "WHOOP"` / `"Eight Sleep"` (live, 2026-10-04/05). A reading is kept only when every `|`-separated part of its source names an Apple device; a blank source is refused.
- **Day frame.** A night is filed under the morning it **ends**: the UTC day (apple_health's `day_key_frame`, the #3677 keep-UTC ruling) of the wake instant. For a wake before 17:00 PT that is the Pacific wake date; for an onset after 17:00 PT it is the key Whoop files the same night under (#3913). The cost: a wake after 17:00 PDT (16:00 PST) lands on the next day's key. Per-sample exports are grouped into sessions (a gap over 2 h splits) and each session is filed under its last sample's end — so a nap ending the same UTC day is counted in that day (Apple sends no nap flag).
- **Absence (ADR-104).** No Apple reading → no field, never 0. A stage with no sample is absent. HAE's aggregated export zero-fills, so there a night with core, deep and rem all 0 is **unstaged** and carries no stage fields (awake only if non-zero), and a 0 in-bed or unspecified value is absent; on a staged night a reported 0 is kept. Staleness and the watch dead-man are #4970's.
- **Re-sends.** Every reading is merged into `_rd_sleep_apple` keyed by its identity (stage, start, end, device; stored wins a collision — the #4628 unique-reading rule) and the night is recomputed from the whole map: stage minutes are the **union** of that stage's intervals, so an overlapping re-send counts once, never summed. A night-summary re-send never adds to another — the fullest (largest total, then in-bed) is the night. Per-sample readings outrank a summary; a field the recomputed night no longer carries is REMOVEd. If the stored map cannot be read the night is skipped, not written payload-only.

| Field | Type | Description |
|-------|------|-------------|
| `sleep_total_hours_apple` | number | Hours asleep (core + deep + rem + unspecified, as one interval union; aggregated export: `totalSleep`). Absent with no asleep reading |
| `sleep_in_bed_hours_apple` | number | Hours in bed (union of In Bed samples; aggregated: `inBed`, absent when 0) |
| `sleep_core_min_apple` | number | Core (light) sleep, minutes |
| `sleep_deep_min_apple` | number | Deep sleep, minutes |
| `sleep_rem_min_apple` | number | REM sleep, minutes |
| `sleep_awake_min_apple` | number | Awake within the session, minutes |
| `sleep_unspecified_min_apple` | number | Asleep with no stage (HealthKit `asleepUnspecified`; aggregated: `asleep`), minutes |
| `sleep_start_apple` | string | Sleep onset — the first asleep reading's start, ISO 8601 with the device's own offset |
| `sleep_end_apple` | string | Wake — the last asleep reading's end, ISO 8601 with the device's offset (its UTC day is the row's `DATE#`) |
| `sleep_in_bed_start_apple` | string | First In Bed start, ISO 8601 with offset (absent without in-bed data) |
| `sleep_in_bed_end_apple` | string | Last In Bed end, ISO 8601 with offset |
| `sleep_source_apple` | string | The device(s) that recorded the night, as HAE names them (`" \| "`-joined when more than one) |
| `sleep_record_kind_apple` | string | `samples` (per-stage readings) or `summary` (HAE's aggregated night) — which export shape the night was derived from |
| `_rd_sleep_apple` | map | Every Apple sleep reading delivered for the night, keyed by identity; summaries keep every vendor key (durations in hours, `units_reported` names the unit sent). Capture-all: the fields above are recomputed from it |

**HAE intraday protein (webhook `protein`, #5187, epic #5094):**

Writer: `lambdas/ingestion/health_auto_export_protein.py`. MacroFactor writes each logged food to Apple Health as it is logged and HAE exports those samples intraday (measured 2026-10-22: median about 1 h from the entry's own time to receipt; the daily MacroFactor row stays an end-of-day upload). The entries are stored **beside** the daily figure, never on it: the generic path still skips `protein`, and no daily protein field is written here. **Privacy: Tier-2 owner-only** (`lambdas/privacy/field_tiers.py`). Reader: `health.protein_engine.hae_feeding_rows` for the owner-only breakfast nudge (`emails.protein_nudge_runner`), only when the day's MacroFactor row is absent.

- **Day frame.** The UTC day of the entry's instant (the keep-UTC ruling, #3677); the reader filters on each entry's own Pacific date.
- **Re-sends.** HAE re-delivers a sample with the seconds jittered and the chunk split re-drawn (the pair sums to the same grams), so an entry is keyed by its UTC minute and the **latest delivery wins**. An unreadable stored map skips the day.
- **Absence.** A reading with no grams or time, or units other than grams, is skipped (ADR-104).
- **Planned entries.** MacroFactor files planned foods at their planned time, so an entry can be received before its own time; `seen_at` lets a reader tell.

| Field | Type | Description |
|-------|------|-------------|
| `_rd_protein_hae` | map | `{UTC-minute key: {t, g, source, units_reported, seen_at}}` — `t` the entry's instant (ISO 8601, device offset), `g` grams, `source` the vendor string, `seen_at` the payload's receipt instant. Capture-all; the nudge groups it into feedings on read |

**CGM / Blood Glucose fields (webhook):**

| Field | Type | Description |
|-------|------|-------------|
| `blood_glucose_avg` | number | Daily average glucose (mg/dL) |
| `blood_glucose_min` | number | Daily minimum glucose |
| `blood_glucose_max` | number | Daily maximum glucose |
| `blood_glucose_std_dev` | number | Glucose variability (std deviation) |
| `blood_glucose_cv` | number | Glycemic %CV = 100·sd/mean (Monnier; <36 = stable) — deterministic, `lambdas/health/glycemic.py` (#1406). Omitted on a thin/degenerate day (behavioral absence). |
| `blood_glucose_mage` | number | Mean Amplitude of Glycemic Excursions (Service 1970) over the day's time-ordered readings, swings >1 SD only — `lambdas/health/glycemic.py` (#1406). Omitted on a flat day (no excursion). |
| `blood_glucose_readings_count` | number | Number of readings that day |
| `blood_glucose_time_in_range_pct` | number | % of readings 70–180 mg/dL |
| `blood_glucose_time_below_70_pct` | number | % of readings <70 (hypoglycemia) |
| `blood_glucose_time_above_140_pct` | number | % of readings >140 (elevated) |
| `blood_glucose_time_in_optimal_pct` | number | % of readings 70–120 mg/dL (Attia optimal, stricter than 70-180) |
| `cgm_source` | string | `dexcom_stelo` (≥20 readings/day) or `manual` (<20) |
| `webhook_ingested_at` | string | ISO timestamp of last webhook write |

Note: Individual 5-minute CGM readings are stored in S3 at `raw/matthew/cgm_readings/YYYY/MM/DD.json` for detailed analysis. DynamoDB holds daily aggregates only.

Note: `cgm_source` auto-detects based on reading frequency. ≥20 readings/day indicates continuous monitor (Dexcom Stelo); fewer indicates manual finger-stick entries.

**Blood pressure fields (webhook v1.4.0):**

| Field | Type | Description |
|-------|------|-------------|
| `blood_pressure_systolic` | number | Daily average systolic (mmHg) |
| `blood_pressure_diastolic` | number | Daily average diastolic (mmHg) |
| `bp_systolic` | number | Duplicate of `blood_pressure_systolic` (written alongside it) |
| `bp_diastolic` | number | Duplicate of `blood_pressure_diastolic` (written alongside it) |
| `blood_pressure_pulse` | number | Daily average pulse from BP cuff (bpm) |
| `blood_pressure_readings_count` | number | Number of BP readings that day |

Note: Individual BP readings stored in S3 at `raw/matthew/blood_pressure/YYYY/MM/DD.json` for morning vs evening analysis. DynamoDB holds daily averages only. Data path: BP cuff → Apple Health → Health Auto Export webhook → DynamoDB + S3.

**Breathwork / mindfulness fields (webhook — via Breathwrk app → HealthKit → HAE):**

| Field | Type | Description |
|-------|------|-------------|
| `mindful_minutes` | number | Breathwork/meditation minutes from Breathwrk via HAE |

**Water intake fields (webhook — via water tracking app → HealthKit → HAE):**

| Field | Type | Description |
|-------|------|-------------|
| `water_intake_ml` | number | Daily water intake in milliliters (deduped from reading-level data) |
| `water_intake_oz` | number | Derived: water_intake_ml / 29.5735 (oz not tracked independently) |
| `_rd_water_intake_ml` | map | Reading-level dedup map {timestamp: quantity} — used for incremental sync deduplication |

**Recovery / flexibility fields (webhook — from HAE workouts payloads, e.g. Pliability/Breathwrk → HealthKit → HAE; not Apple Watch-specific):**

| Field | Type | Description |
|-------|------|-------------|
| `recovery_workout_minutes` | number | Total recovery-workout minutes (all categories) |
| `recovery_workout_sessions` | number | Total recovery-workout session count |
| `recovery_workout_types` | string | Comma-joined sorted set of categories present |
| `flexibility_minutes` | number | Stretching/flexibility minutes |
| `flexibility_sessions` | number | Stretching/flexibility session count |
| `breathwork_minutes` | number | Breathwork minutes |
| `breathwork_sessions` | number | Breathwork session count |
| `yoga_minutes` | number | Yoga minutes |
| `yoga_sessions` | number | Yoga session count |
| `pilates_minutes` | number | Pilates minutes |
| `pilates_sessions` | number | Pilates session count |
| `cooldown_minutes` | number | Cooldown minutes |
| `tai_chi_minutes` | number | Tai chi minutes |

**Apple workouts — every type (webhook `workouts`, #4973, epic #4967):**

Writer: `lambdas/ingestion/health_auto_export_workouts.py` (`tests/test_hae_workouts_all_types_4973.py` pins every rule below). The recovery fields above are unchanged; this map is **added beside them** and holds every workout type the payload carries (walks, runs, rides, lifts, recovery types alike). Capture-all, per source: HAE's own vendor keys are kept verbatim — no field is renamed, combined with Strava/Hevy/Whoop or picked as truth, and **no `METRIC_TRUTH` facet reads it**. Combining is the read-side resolver's job: `lambdas/training/workout_identity.py` takes these day rows directly (`apple_members`) and clusters an Apple / Strava / Hevy trio into ONE workout identity. **Privacy: Tier-2 owner-only** (`lambdas/privacy/field_tiers.py`); the route is never stored in the table.

- **Identity by vendor id.** Keyed by HAE's workout `id`. A re-send of the same workout is the same entry, field-merged (a top-level key the new copy carries replaces the stored one, `derived` is merged one level down; a key it lacks is kept — a partial re-send never erases a fuller summary). A workout with no `id` is not stored here (it stays in the raw payload archive). If the stored map cannot be read the day is skipped, never written payload-only.
- **Day frame.** The UTC day (apple_health `day_key_frame`, #3677) of the workout's `start`, via the webhook's `parse_date_str` — the day the `workouts` S3 sub-archive uses. An evening workout after 17:00 PDT is on the next `DATE#`; a reader resolving a Pacific day passes the neighbouring row too (a vendor id seen on both rows is one member).
- **Absence (ADR-104).** No workout → no map. A series HAE did not send → no `derived.series` entry, no HR bins, no `hr_recovery` (never 0). The watch dead-man and staleness are #4970's; a day without a workout is behaviour, not staleness.
- **Not here:** the route (GPS fixes), per-sample series, segments and splits — those stay only in the owner-only raw payload archive (`raw_layout` of `apple_health`, `save_raw_payload`).
- **HealthKit is an aggregator.** WHOOP, Hevy or a stretching app can write a workout into HealthKit, and HAE exports it here with its own `source.name`. It is stored (capture-all); the resolver treats it as the source `apple_health/<origin>`, distinct from the watch's own `apple_health`, so it folds into the watch's identity instead of being counted beside it.

| Field | Type | Description |
|-------|------|-------------|
| `apple_workouts` | map | `{<HAE workout id>: summary}`. Each summary keeps every vendor scalar and dict under HAE's own key (`id`, `name` = workout type, `start`/`end` with the device offset, `duration` s, `isIndoor`, `location` = Indoor/Outdoor, `activeEnergyBurned`/`totalEnergy` kcal, `distance`, `avgHeartRate`/`maxHeartRate`/`heartRate.{avg,max,min}` bpm, `estimatedEffortScore`, `intensity`, `elevationUp`, `stepCadence`, `temperature`, `humidity`, `source.{name,identifier}` = recording device/app, `metadata` …; each a `{qty, units}` dict as sent), `activities` (a multi-sport workout's legs, scalars/dicts only), and `derived`: `version`, `series.<vendor key>` = `{n, mean, min, max, units}` for every per-sample list (heart rate, active energy, steps, running power / stride length / ground-contact time / vertical oscillation — whatever HAE sends), `hr_seconds_by_bpm5` (seconds per 5-bpm bin of the HR series; no zone band assumed — #4627), `hr_recovery` (`end_bpm`, `bpm_60s`/`bpm_120s`, `drop_60s`/`drop_120s`, `samples`), `counts.<key>` for segments/splits/events, `route_points` (count only) |

### eightsleep

> **Device boundary (#6670):** the Pod 3 → Pod 6 swap takes effect at wake date **2026-12-13** (`device_boundaries` on the `eightsleep` registry entry; read it with `source_registry.device_epoch_start()` — two dates share a device when it returns the same for both). A trend or baseline that spans it compares two sensors.

| Field | Type | Description |
|-------|------|-------------|
| `sleep_score` | number | Eight Sleep sleep score |
| `hrv_avg` | number | Average HRV (ms) |
| `hr_avg` | number | Average heart rate (bpm) |
| `respiratory_rate` | number | Breaths per minute |
| `toss_turn_count` | number | Movement count — omitted when the device did not report tosses (Pod 6 from 2026-12-13: vendor `tnt` 0 with an empty series, #6670) |
| `toss_turn_count_omitted_reason` | string | Present only when `toss_turn_count` is omitted; states why (ADR-104) |
| `snore_minutes` | number | Vendor snoring time (min). **Owner-only** (#6670) |
| `heavy_snore_minutes` | number | Vendor heavy-snoring time (min). Owner-only |
| `snore_pct / heavy_snore_pct` | number | Snoring as % of sleep time (vendor). Owner-only |
| `vendor_waso_minutes` | number | The vendor's own WASO (min) — not `waso_hours`, which is derived (awake − latency). Owner-only |
| `wakeup_count` | number | Vendor wake-up count. Owner-only |
| `sleep_debt_minutes / sleep_debt_baseline_hours / sleep_debt_calibrating` | number / number / bool | Vendor sleep-debt model (daily debt, its baseline duration, whether it is still calibrating). Owner-only |
| `vendor_sleep_quality_score / vendor_sleep_routine_score` | number | The two vendor sub-scores behind `sleep_score`. Owner-only |
| `latency_out_min` | number | Minutes from waking to leaving bed (vendor). Owner-only |
| `vendor_session_count` | number | Sessions the vendor returned for the night (fuller call only). Owner-only |
| `device_id` | string | Vendor device id of the main session — the device boundary's evidence. Owner-only |
| `awake_before_sleep_min / awake_after_sleep_min / out_of_bed_min` | number | Main-session `stageSummary` (min). Owner-only |
| `short_awake_count` | number | Short awakenings in the main session's series. Owner-only |
| `bed_temp_c_avg/min/max`, `room_temp_c_avg/min/max` | number | Hourly bed-surface and room temperature over the main session (°C). Replaces the retired `bed_temp_*` (ADR-118). Ancillary: no other source measures bed temperature. Owner-only |
| `hr_min_5m` | number | Lowest 5-minute heart rate of the main session (bpm). Ancillary to Whoop (HR SoT). Owner-only |
| `rmssd_median` | number | Median 5-minute RMSSD of the main session (ms) — a median because single epochs carry artifacts. Ancillary to Whoop HRV. Owner-only |
| `sleep_duration_hours` | number | Time actually asleep (hours) |
| `time_in_bed_hours` | number | Total time in bed (hours, derived) |
| `sleep_efficiency_pct` | number | Sleep efficiency % (derived) |
| `waso_hours` | number | Wake after sleep onset (hours, derived) |
| `rem_hours` | number | REM sleep (hours) |
| `deep_hours` | number | Deep sleep (hours) |
| `light_hours` | number | Light sleep (hours) |
| `awake_hours` | number | Awake time (hours) |
| `rem_pct` | number | REM % of total sleep (derived) |
| `deep_pct` | number | Deep % of total sleep (derived) |
| `light_pct` | number | Light % of total sleep (derived) |
| `time_to_sleep_min` | number | Sleep onset latency (minutes) |
| `sleep_start` | string | ISO timestamp of sleep onset (UTC) |
| `sleep_end` | string | ISO timestamp of wake (UTC) |
| ~~`bed_temp_c`~~ | number | **RETIRED (ADR-118, #489)** — Eight Sleep temperature pipeline dead (dead `/v2/intervals` endpoint, never written for 4+ months). |
| ~~`bed_temp_f`~~ | number | **RETIRED (ADR-118, #489)** — see above. |
| ~~`bed_temp_min_c`~~ | number | **RETIRED (ADR-118, #489)** |
| ~~`bed_temp_max_c`~~ | number | **RETIRED (ADR-118, #489)** |
| ~~`room_temp_c`~~ | number | **RETIRED (ADR-118, #489)** |
| ~~`room_temp_f`~~ | number | **RETIRED (ADR-118, #489)** |
| ~~`temp_level_avg`~~ | number | **RETIRED (ADR-118, #489)** |
| ~~`temp_level_min`~~ | number | **RETIRED (ADR-118, #489)** |
| ~~`temp_level_max`~~ | number | **RETIRED (ADR-118, #489)** |
| `bed_side` | string | Left or right side of bed |
| `sleep_onset_hour` | number | Hour of sleep onset (derived) |
| `wake_hour` | number | Hour of wake (derived) |
| `sleep_midpoint_hour` | number | Midpoint hour (derived) |
| `vendor_incomplete` | boolean | The vendor's `incomplete` flag for this day entry, as sent (#4635). Stored for True AND False. **Absent = never read** (a row written before #4635, or a payload without the key) — not "complete". |
| `vendor_processing` | boolean | The vendor's `processing` flag, only when sent (#4635) |
| `vendor_lag_minutes` | number | The vendor's `lagMinutes`, only when sent, unrounded (#4635) |

**What `vendor_incomplete` does and does not say (#4635).** It is the vendor's statement,
at the moment of the fetch, that the night's record is not final. It is not a
short-night detector. Measured on the 2026-09/10 archive: of 9 flagged nights, 8
reappear in the next evening's payload unflagged with identical durations and a revised
score (by up to 7 points), and 1 is a genuinely short record; an unflagged night can
also fall far short of the wrist device. The stored row is the flagged fetch — a
stored date is not re-fetched — so on a flagged night the durations are the vendor's
final ones in 8 of 8 re-seen cases while `sleep_score` is the provisional one. The
writer stores the night as sent and never drops, alters or promotes it; whether a
flagged night belongs in an average, and with what label, is a read-side decision.

**The site reader's decision (`lambdas/web/site_api_sleep.py`, #4635).** It follows the
platform's partial-day rule (#1084: a day that is not final never enters a mean) and
reads the flag as a tri-state — True, False, or absent = unknown:
- `vendor_incomplete: true` — the night is **left out** of `/api/sleep_detail`'s
  `avg_score_window` / `avg_efficiency_window` (and their gated `30d_` twins) and out of
  every `/api/sleep_correlations` sleep-score series. It stays in `sleep_trend`, labelled:
  each row's `eightsleep.vendor_incomplete` carries the flag; when the latest night is
  flagged, `sleep_detail.vendor_incomplete` is true and `figure_scope.vendor_incomplete_note`
  says the headline score is provisional. `sleep_detail.avg_window_nights` is the n behind
  the averages and `sleep_detail.nights_vendor_incomplete` the count left out
  (`days_tracked` still counts every stored night).
- `false` or **absent** — included and unlabelled, exactly as before #4635. An absent flag
  is never read as "complete" nor as "incomplete"; the payload passes it through as `null`.
- Because the flag is not a short-night detector, this does not catch every short night
  (an unflagged night can be far short of the wrist device), and a flagged night with
  final durations is still excluded — the rule is "the vendor said not final", nothing more.

**SoT ruling — sleep duration/staging (#2921):** Whoop (wrist HRV/motion) and Eight
Sleep (mattress pressure sensor) each independently measure sleep duration, stage
breakdown (deep/rem/light), and efficiency for the same physical night, using
different sensing methods. **Neither is SoT for the other; there is no single
"sleep duration" truth surface, by design** — the SOT-Domains table above names
Whoop for Sleep Duration & Staging (coaching/scoring reads Whoop) and Eight Sleep
for Sleep Environment only, but that ruling governs which device DRIVES scoring —
it does not license blending one device's total against the other's stage hours,
or one device's percentage against the other's hours, into one implied breakdown.
`/api/sleep_detail` did exactly that until #2921: `total_sleep_hours` (Eight
Sleep) sat beside `deep_sleep_hours`/`rem_sleep_hours` (Whoop), and Eight Sleep's
own `deep_pct`/`rem_pct`/`light_pct` (its share of ITS OWN total) read as if they
described the Whoop hours next to them — every field individually correct, the
juxtaposition false. The endpoint now publishes both devices' own self-consistent
blocks (`sleep_detail.eightsleep`, `sleep_detail.whoop`, plus one pair per
`sleep_trend` row) — each built from that device's own hours ÷ that device's own
total, never blended. The pre-existing flat top-level fields (`deep_pct`/
`rem_pct`/`light_pct` are Eight Sleep's own; `deep_sleep_hours`/`rem_sleep_hours`
are Whoop's own; `total_sleep_hours` is Eight Sleep's own; `whoop_hours`/
`whoop_quality` are Whoop's own) are kept for compatibility — read by `/legacy`
and pinned by #1968/#2344/#2575/#2613's tests — but were never meant to be read as
one merged breakdown; that they could be read that way is the actual historical
defect, not a documentation gap. A consuming surface that wants one internally
coherent stage picture must pick ONE block. Same established pattern as
`sleep_detail.recovery_night_of` (#495/M-9): borrowing a figure across a device
boundary is fine — SAYING SO, every time, is the rule.

### hevy (strength training)
Hevy data is stored at the workout and set level, not day-level aggregates. Access via strength-specific MCP tools (`get_exercise_history`, `get_strength_prs`, etc.) rather than `get_date_range`.

**Per-workout items** (`sk = DATE#YYYY-MM-DD#WORKOUT#<id>`, from `lambdas/training/hevy_common.py::normalize_workout`):

| Field | Type | Description |
|-------|------|-------------|
| `source_workout_id` | string | Hevy workout ID |
| `workout_uid` | string | Stable cross-source dedupe key (`hevy:<workout_id>`) |
| `date` | string | YYYY-MM-DD |
| `title` | string | Workout title |
| `description` | string | Workout description (truncated to 1000 chars) |
| `start_time` | string | ISO timestamp |
| `end_time` | string | ISO timestamp |
| `duration_sec` | number | Workout duration (seconds) |
| `total_volume_kg` | number | Sum of weight × reps across all sets, warm-ups included (kg), as the TOTAL moved: a per-hand dumbbell load counts both hands (#6383, `hevy_common.stored_total_volume_kg`; the owner's rule in `training.logging_conventions`) |
| `exercises` | list | Per-exercise objects with sets (reps × weight); each exercise's `notes` is Hevy's Workout Note, verbatim |
| `owner_session_note` | string | Matthew's workout notes as session feedback (#5047): one `"<exercise>: <text>"` line per noted exercise, setup-marked lines (`📌`/`Setup:`/`Pinned:`, #5024) removed; `""` when none. Present from the first ingest after #5047; the three Hevy note types are mapped in `docs/integrations/hevy-changes-2026-10.md` §6 |
| `exercise_count` | number | Number of exercises |
| `set_count` | number | Total sets across exercises |
| `original_unit` | string | Unit hint from the raw payload |
| `raw_ref` | string | `s3://` path of the archived raw payload |
| `schema_version` | number | Item schema version |
| `ingested_at` | string | ISO timestamp |
| `phase` | string | ADR-058 phase tag (`pilot`/`experiment`) |

**Delete tombstones** (`sk = DELETE#WORKOUT#<id>`, written by `hevy_backfill_lambda.py` on Hevy deleted-events): `tombstone: true`, `tombstoned_at`, `tombstoned_reason: "hevy_event_delete"`. Reconciled by the next audit pass (the date isn't known at delete time).

**Event failure streak / quarantine** (`pk = USER#system`, `sk = INGESTION_QUARANTINE#hevy#WORKOUT#<id>` — beside the `INGESTION_STATE#hevy` cursor, NOT in the hevy source partition; #4643, written by `hevy_backfill_lambda.py` when one feed event fails to process): `workout_id`, `event_type`, `fail_count` (consecutive failing runs), `first_failed_at`, `last_failed_at`, `last_error`, `quarantined` (true from `HEVY_QUARANTINE_AFTER`, default 3, runs), `quarantined_at`. While `quarantined` is false the event holds the `since` cursor; once true it no longer does. Deleted when the event next processes cleanly. It is kept out of the source partition because sorting after `DATE#` does NOT hide a row from an open-ended `sk >= DATE#…` query — that query returns every later sk, and a projected read then sees it as an empty item (`routine_title._query_performed` counted the `DELETE#WORKOUT#` tombstones above as sessions that way until #4643 closed its range at `DATE#~`).

### macrofactor
| Field | Type | Description |
|-------|------|-------------|
| `total_calories_kcal` | number | Total calories consumed |
| `total_protein_g` | number | Protein (grams) |
| `total_carbs_g` | number | Carbohydrates (grams) |
| `total_fat_g` | number | Fat (grams) |
| `total_fiber_g` | number | Fiber (grams) |
| `total_sodium_mg` | number | Sodium (mg) |
| `total_caffeine_mg` | number | Caffeine (mg) |
| `total_omega3_total_g` | number | Omega-3 fatty acids total (grams) |
| `total_potassium_mg` | number | Potassium (mg) |
| `total_magnesium_mg` | number | Magnesium (mg) |
| `total_vitamin_d_mcg` | number | Vitamin D (mcg) |
| `food_log` | list | Nested list of individual food entries with per-item macros and timestamps (HH:MM format) |
| `entries_count` | number | Number of food-log entries that day |
| `protein_distribution_score` | number | % of meals (≥400 kcal) hitting ≥30g protein (Norton/Galpin MPS threshold) |
| `meals_above_30g_protein` | number | Count of meals meeting ≥30g protein target |
| `total_meals` | number | Distinct meals detected (eating occasions ≥400 kcal) |
| `total_snacks` | number | Eating occasions excluded as snacks (<400 kcal) |
| `micronutrient_sufficiency` | object | Per-nutrient map: {nutrient_key: {actual, target, pct}} — 6 nutrients tracked; omega-3 is two targets, `omega3_epa_dha_g` (EPA+DHA, summed from `total_omega3_epa_g` + `total_omega3_dha_g`) and `omega3_ala_g`, since #4245 (rows before it carry the retired single `omega3_total_g`). **FOOD-ONLY at rest** (#4244): the stored figure counts MacroFactor alone; every published surface serves the food + supplements join from `health.nutrient_intake.nutrient_intake` (adds `total` (= `actual`), `label`, `from_food`, `from_supplements`, `channels_counted`, and `missed_supplements` when a scheduled dose was not taken per the day's Habitify statuses) |
| `micronutrient_avg_pct` | number | Average food-only sufficiency across tracked nutrients (each capped at 100%) — served as `food_only_avg_pct` beside the joined `avg_pct` |
| `micronutrient_intake_channels` | list | `["food"]` — what the stored figure counted (#4244); the label travels with the number |

Note: `food_log` is a nested list within each day record. Access via `get_food_log` tool rather than `get_date_range`.

Note: the `total_*` nutrient rows above are a representative subset — the diary parser maps ~55 nutrient columns (`NUTRIENT_COLUMNS` in `macrofactor_lambda.py`), each written as a `total_*` field when present.

**Daily-summary CSV format (`_format: "daily_summary"` on a day it owns; #5097):** one row per day with the vendor's daily totals, no per-meal food log. Detected by `detect_csv_type` (Expenditure + Date + Calories columns). It is the ONLY MacroFactor export that carries the adaptive expenditure — the routine diary export (58 of the 59 uploads archived 2026-02..2026-10) has no such column. It arrives through the same Dropbox drop (MacroFactor's XLSX quick export, converted to CSV by `dropbox-poll`; dates arrive as Excel serials).

**Synthetic window (#6681).** Rows 2025-11-24..2026-02-21 (all stamped `ingested_at` 2026-02-22T23:00:00Z) are the output of the deleted `seeds/seed_macrofactor_mock.py`, not logged intake; real logging starts 2026-02-23. They and the `macrofactor_meals` rows projected from them carry `synthetic: true` + `synthetic_reason` and `tombstone: true` (`tombstoned_reason` `synthetic_seed_macrofactor_mock_6681`), so every derived read skips them and `get_nutrition` reports an empty window there as `before_coverage`. Kept, never deleted: `deploy/tag_macrofactor_synthetic_6681.py --untag --apply` reverses the tag. `deploy/backfill_meals.py` never re-projects a tombstoned day.

**Write semantics (#5097):** the summary is applied with UpdateItem, never PutItem. It OWNS a day with no diary food log (no row, a summary-only row, or an emptied tombstone — `entries_count` absent or 0): every field below plus `total_*`, `schema_version: 2`, `_format`, empty `food_log`, `entries_count: 0`, tombstone fields removed. On a day a diary owns it MERGES only the summary-owned fields, so the diary's `food_log`, `total_*` and derived scores stay. A diary re-write carries the stored summary-owned fields forward (`macrofactor_lambda.carry_summary_fields`). A summary row with no logged macros is not written even when it carries an expenditure (a food-less row would read as a logged day). Summary-owned fields (`macrofactor_lambda.is_summary_owned`), each one vendor column — capture-all, nothing picked:

| Field | Type | Description |
|-------|------|-------------|
| `expenditure_kcal` | number | MacroFactor adaptive expenditure (kcal/day) — vendor column `Expenditure`. Freshness: the `field_feeds` facet `adaptive_expenditure` of `macrofactor` in `source_registry.py` (7 days); the source-level `stale_hours` is kept fresh by the diary and cannot see this feed go dark |
| `tdee_kcal` | number | Alias of `expenditure_kcal` (#484: readers key off it) |
| `trend_weight_lbs` | number | MacroFactor trend weight (lbs) |
| `weight_lbs_macrofactor` | number | Scale weight as MacroFactor holds it (lbs) |
| `target_calories_kcal` / `target_protein_g` / `target_fat_g` / `target_carbs_g` | number | MacroFactor's own targets (absent when 0 / not set). The APP's calorie target is a drift signal only (`common.macrofactor_fields.app_target_kcal`, read by the character engine) — never the platform's target, which is `health.calorie_target` (#5095) |
| `steps_macrofactor` | number | Steps as MacroFactor holds them |
| `summary_total_<nutrient>` | number | The vendor's day total for every nutrient column (same `<nutrient>` names as `total_*`), kept beside the diary-derived `total_*` |
| `summary_unmapped_columns` | map | Any column the parser does not know, verbatim `{header: text}` — never dropped |
| `summary_ingested_at` | string | ISO timestamp of the last summary applied to the day |
| `summary_export_created_at` | string | When the export that wrote these summary fields was created — `YYYY-MM-DDTHH:MM:SS`, Pacific wall time, read from the export's filename (`MacroFactor-YYYYMMDDHHMMSS`); absent when the name carries no stamp (#5519) |
| `summary_coverage` | string | `complete` (the day was over when the export was created) or `partial_at_export` (the export's creation day — still being logged; with no filename stamp, the ingest day). Describes `summary_total_*`, and `total_*` only on a summary-owned (`entries_count` 0) row (#5519) |
| `summary_projected_<field>` | any | A day AFTER the export's creation day (and not after the ingest day) holds the vendor's projection — a pre-filled scheduled food, a projected expenditure — never intake. Each column lands here (`summary_projected_total_<nutrient>`, `summary_projected_expenditure_kcal`, `summary_projected_unmapped_columns`, …) plus `summary_projected_export_created_at` / `summary_projected_ingested_at`, merged ONLY onto a day that already has a row: never `total_*`, never a new row (#5519) |

**Export-time rule (#5519):** an export speaks for the days up to its own creation, not up to its ingest. A summary created 2026-10-26 21:12 and uploaded 10-30 had written its 10-28..10-30 rows (the scheduled 80 kcal / 15 g item) as `daily_summary` intake. The diary follows the same day: rows dated after the export's creation day are not written, and the creation day's row carries `partial_at_export: true`; every diary row from a stamped export carries `export_created_at`. The food channel's presence predicate (`engagement_channel.presence_predicate = macrofactor_logged`) counts a row as logging only when it holds diary entries (`health.nutrition_logging.is_stub` is false).

**Read side:** `health/expenditure_reconciler.py` sets `expenditure_kcal` (window mean), the ADR-152 TDEE and the flat Mifflin estimate against the scale-implied expenditure (mean intake + 3500 kcal x the shared 14-day loss rate); served as `expenditure_reconciliation` on `get_daily_metrics view=energy` (`mcp/tools_nutrition.expenditure_reconciliation`). Tunables: `nutrition.expenditure` in `config/training_charter.json`.

Note: `macrofactor_export` is a **read-side alias only** — no Lambda writes `source=macrofactor_export`; the MCP read layer maps `macrofactor_workouts` → `macrofactor_export` (`mcp/tools_hevy.py`).

### food_delivery (behavioral signal)

Quarterly CSV import with multiple item types per session. Source: `USER#matthew#SOURCE#food_delivery`.

**PAUSED 2026-10-19 (#5108/#5006, ADR-074 posture; pending owner confirmation):** no orders logged since 2026-03-28. Data and the raw prefix are kept; the registry marks the source `paused`, `get_food_delivery_streak_state` returns None (so the Nutrition-pillar modifier is neutral and the brief/digest lines are absent), and it is never a check-in question context. Un-pause = delete `paused`/`paused_since` and restore `posture` to `portfolio` in `source_registry.py`.

**Transaction items** (`sk = DATE#YYYY-MM-DD#TXN#NNN`):
| Field | Type | Description |
|-------|------|-------------|
| `date` | string | YYYY-MM-DD order date |
| `merchant` | string | Restaurant/service name |
| `platform` | string | Delivery platform (DoorDash, UberEats, etc.) |
| `amount` | number | Order amount ($) |
| `orders_that_day` | number | Total orders that calendar day |
| `is_binge_day` | boolean | True if 3+ orders in one day |
| `day_of_week` | string | Day name (e.g. "Friday") |
| `month` | string | YYYY-MM |
| `year` | number | YYYY |
| `import_date` | string | YYYY-MM-DD of the CSV import |

**Monthly aggregates** (`sk = MONTH#YYYY-MM`):
| Field | Type | Description |
|-------|------|-------------|
| `month` | string | YYYY-MM |
| `year` | number | YYYY |
| `order_count` | number | Total orders that month |
| `total_spend` | number | Total spend ($) |
| `avg_order_size` | number | Average order amount ($) |
| `delivery_index` | number | 0-10 normalized index (10 = worst month) |
| `binge_days` | number | Days with 3+ orders |
| `delivery_days` | number | Distinct days with ≥1 order |
| `orders_per_week` | number | Orders normalized per week |
| `platform_breakdown` | map | Spend per platform |
| `computed_at` | string | ISO timestamp |

**Annual summaries** (`sk = YEAR#YYYY`): per-year rollup with `order_count`, `total_spend`, `avg_order_size`, `binge_days`, `delivery_days`, `orders_per_week`, `computed_at`.

**Streak record** (`sk = STREAK#current`):
| Field | Type | Description |
|-------|------|-------------|
| `streak_days` | number | Current delivery-free streak |
| `streak_start` | string | YYYY-MM-DD streak began (day after last order) |
| `last_order_date` | string | Date of most recent order |
| `last_order_amount` | number | Total $ of the last order day |
| `last_order_merchant` | string | Merchant of the last order |
| `longest_ever_streak` | number | All-time longest clean streak |
| `longest_ever_start` | string | YYYY-MM-DD longest streak began |
| `longest_ever_end` | string | YYYY-MM-DD longest streak ended |
| `updated_at` | string | ISO timestamp |

**Freshness marker** (`sk = DATE#<import_date>`): written on every import with `import_date` and `records_imported` so the freshness checker sees the partition as fresh.

### measurements (body tape measurements)

Periodic (every 4-8 weeks) body tape measurements. Source: `USER#matthew#SOURCE#measurements`.

| Field | Type | Description |
|-------|------|-------------|
| `session_number` | number | Sequential session count |
| `measured_by` | string | Person taking measurements — read from the file's optional `measured_by` column, `"unrecorded"` when absent (#3662) |
| `unit` | string | Always "in" (inches) |
| `source_file` | string | `s3://` path of the source CSV, or `mcp:log_tape_measurement` for a row first written from chat (#6473 — same row, merged per date and site) |
| `notes` | string | Optional free-text notes from the CSV |
| `neck_in` | number | Neck circumference |
| `shoulder_width_in` | number | Shoulder width, acromion to acromion (#3663) |
| `chest_in` | number | Chest circumference |
| `waist_narrowest_in` | number | Waist at narrowest point (Attia priority) |
| `waist_navel_in` | number | Waist at navel (Attia priority — visceral fat proxy) |
| `waist_iliac_crest_in` | number | Waist at the iliac crest — the third standard waist landmark (#3663) |
| `hips_in` | number | Hip circumference |
| `bicep_relaxed_left_in` | number | Left bicep relaxed |
| `bicep_relaxed_right_in` | number | Right bicep relaxed |
| `bicep_flexed_left_in` | number | Left bicep flexed |
| `bicep_flexed_right_in` | number | Right bicep flexed |
| `forearm_max_left_in` | number | Left forearm at its widest (#3663) |
| `forearm_max_right_in` | number | Right forearm at its widest (#3663) |
| `calf_left_in` | number | Left calf |
| `calf_right_in` | number | Right calf |
| `thigh_left_in` | number | Left thigh (mid-thigh) |
| `thigh_right_in` | number | Right thigh (mid-thigh) |
| `thigh_upper_left_in` | number | Left thigh, upper — a DIFFERENT site from `thigh_left_in` (#3663) |
| `thigh_upper_right_in` | number | Right thigh, upper (#3663) |
| `waist_height_ratio` | number | Derived: waist_navel / height (target <0.5) |
| `bilateral_symmetry_bicep_in` | number | Derived: abs(R-L) relaxed bicep |
| `bilateral_symmetry_thigh_in` | number | Derived: abs(R-L) thigh (mid-thigh) |
| `limb_avg_in` | number | Derived: mean of the 4 sites in `LIMB_AVG_SITES` — relaxed biceps L/R + mid-thighs L/R. NOT widened by the #3663 forearm/upper-thigh sites, so the series stays comparable |
| `limb_avg_sites` | list | The site names `limb_avg_in` actually averaged on this row (#3663) — a stored average that says what it averaged |
| `trunk_sum_in` | number | Derived: waist_navel + waist_narrowest |

**Unmodelled columns are refused by name, not dropped (#3663).** A column in an
uploaded CSV/Excel file that is neither one of the numeric sites above nor
`date`/`notes`/`measured_by` ends the run with HTTP 422 naming every offending
header; nothing is written. Widen `MEASUREMENT_FIELDS` and this table together,
then re-drop the same object. (Before #3663 the surplus column was silently
discarded and the run returned 200 — the 2026-09-06 session measured 19 sites
into a 13-site schema and six values survived only because a human pasted them
into that row's `notes` by hand.)

### macrofactor_workouts (strength training from MacroFactor)

**SOT for:** strength training history (supplementary to Hevy — MacroFactor captures workouts logged within the app)

**Data source:** Granular CSV export from MacroFactor (More → Data Management → Data Export → Granular Export → Workouts). Backfilled via `backfill_macrofactor_workouts.py`.

**Coverage:** 422 items, 2021-04-12 → 2026-02-24

**Day-level summary fields:**

| Field | Type | Description |
|-------|------|-------------|
| `workouts_count` | number | Number of distinct workouts that day |
| `total_sets` | number | Total sets across all exercises |
| `total_volume_lbs` | number | Sum of (weight × reps) across all sets |
| `unique_exercises` | number | Count of distinct exercises performed |
| `ingested_at` | string | ISO timestamp of backfill |

**Nested `workouts` list — each workout:**

| Field | Type | Description |
|-------|------|-------------|
| `workout_name` | string | Name of workout (e.g. "Push", "Pull", "Legs") |
| `workout_duration_min` | number | Duration in minutes (if recorded) |
| `exercises` | list | List of exercise objects (see below) |

**Each exercise object:**

| Field | Type | Description |
|-------|------|-------------|
| `exercise_name` | string | Exercise name (e.g. "Bench Press (Barbell)") |
| `base_weight_lbs` | number | Exercise base/body weight (optional) |
| `sets` | list | List of set objects (see below) |

**Each set object:**

| Field | Type | Description |
|-------|------|-------------|
| `set_index` | number | 1-indexed set number within exercise |
| `set_type` | string | `normal`, `warmup`, `drop`, etc. |
| `weight_lbs` | number | Weight lifted (lbs) |
| `reps` | number | Repetitions |
| `rir` | number | Reps in reserve (optional) |
| `set_duration_sec` | number | Set duration in seconds (optional, for timed exercises) |
| `distance_yards` | number | Distance in yards (optional, for cardio exercises) |
| `distance_miles` | number | Distance in miles (optional) |

Note: This source stores the raw set-level granularity from MacroFactor, complementing Hevy data. Used by the Daily Brief training report for workout detection and volume tracking.

Note: Items can be large due to nested workout/exercise/set structure. Monitor against the 400KB DynamoDB item limit for days with very high training volume.

### garmin

**Status: paused (ADR-074)** — direct-API ingestion retired due to vendor anti-automation. Historical records remain queryable; fields below describe what the Lambda wrote.

**Cross-device biometrics (validate against Whoop / Eight Sleep / Apple Health):**

| Field | Type | Description |
|-------|------|-------------|
| `resting_heart_rate` | number | Daily RHR (bpm) — cross-check with Whoop |
| `hrv_last_night` | number | Overnight HRV average (ms) — cross-check with Whoop |
| `hrv_status` | string | POOR / FAIR / GOOD / EXCELLENT |
| `hrv_5min_high` | number | Best 5-min overnight HRV window (ms) |
| `avg_stress` | number | Daily avg physiological stress 0–100 (HRV-derived) |
| `max_stress` | number | Peak stress level of the day |
| `stress_qualifier` | string | CALM / BALANCED / STRESSFUL / VERY_STRESSFUL |
| `body_battery_high` | number | Peak Body Battery 0–100 |
| `body_battery_low` | number | Minimum Body Battery |
| `body_battery_end` | number | End-of-day Body Battery — readiness input |
| `avg_respiration` | number | Waking respiration (breaths/min) — cross-check with Eight Sleep |
| `sleep_respiration` | number | Sleep respiration (breaths/min) |
| `steps` | number | Step count — cross-check with Apple Health |

**Garmin-exclusive biometrics:**

| Field | Type | Description |
|-------|------|-------------|
| `spo2_avg` | number | Average blood oxygen % (Epix Gen 2+) |
| `spo2_low` | number | Lowest blood oxygen % |
| `vo2_max` | number | Garmin estimated VO2 max |
| `fitness_age` | number | Garmin fitness age estimate |
| `training_status` | string | Garmin training status label (e.g. PRODUCTIVE, MAINTAINING) |
| `training_readiness` | number | Garmin readiness 0–100 |
| `training_readiness_level` | string | Garmin readiness level label |
| `sleep_duration_seconds` | number | Garmin sleep duration (supplementary to Eight Sleep) |
| `sleep_score` | number | Garmin sleep score |
| `hr_zone_0_seconds` | number | Daily seconds in HR Zone 0 (very light) — **defined, not live**, see note below |
| `hr_zone_1_seconds` | number | Daily seconds in HR Zone 1 (light / Zone 2) — **defined, not live**, see note below |
| `hr_zone_2_seconds` | number | Daily seconds in HR Zone 2 (aerobic) — **defined, not live**, see note below |
| `hr_zone_3_seconds` | number | Daily seconds in HR Zone 3 (threshold) — **defined, not live**, see note below |
| `hr_zone_4_seconds` | number | Daily seconds in HR Zone 4 (max) — **defined, not live**, see note below |
| `zone2_minutes` | number | Convenience: Zone 1 seconds / 60 (longevity metric) — **defined, not live**, see note below |
| `intensity_minutes_moderate` | number | Moderate intensity minutes (WHO metric) |
| `intensity_minutes_vigorous` | number | Vigorous intensity minutes |
| `intensity_minutes_total` | number | mod + vig×2 (vigorous counts double per WHO) |
| `floors_climbed` | number | Floors ascended |
| `active_calories` | number | Active kcal burned |
| `bmr_calories` | number | Basal metabolic rate kcal |
| `total_calories_burned` | number | Total kcal (active + BMR) |
| `garmin_acute_load` | number | Garmin 7-day acute training load (replaces removed `training_load` — `extract_training_load` deleted) |
| `garmin_chronic_load` | number | Garmin 28-day chronic training load. **Not a tracked load on this partition — withheld by readers (#6682, note below)** |
| `garmin_acwr` | number | Acute:chronic workload ratio (acute / chronic). **Withheld by readers with `garmin_chronic_load` (#6682)** |
| `hrv_weekly_average` | number | 7-day HRV average (ms). **The vendor code 511 means "no value" — withheld by readers (#6682)** |
| `recovery_time_hours` | number | Garmin recommended recovery time. **Stored in MINUTES despite the name; readers restate it in hours (#6682)** |
| `garmin_activity_count` | number | Number of activities in `garmin_activities` |

Note: `hr_zone_{i}_seconds` covers **every** zone Garmin returns (0–5), not just 0–4 — the extractor enumerates the full `heartRateZones` array.

Note (#1809, 2026-07-26 review — live truth, not aspirational): `hr_zone_*_seconds` and
`zone2_minutes` are written by `extract_hr_zones` (`lambdas/ingestion/garmin_lambda.py`) IF
Garmin's `get_heart_rates` response carries a non-empty `heartRateZones` array — a
full-partition scan found it never has, on any of 1461 live garmin records. The
extractor is wired into every daily run (not dead code) and now logs at WARNING
(was silent at INFO) when the leg comes back empty or raises, so the persistent
gap is finally visible for investigation rather than silently degrading zone-2
milestones to single-source. Until that API leg is fixed, Strava's
`total_zone2_seconds` (line above) is the sole live Zone-2 source; the milestone
ledger's `zone2_accumulation` measurement discloses this per-day (`source_coverage`),
computed live rather than assumed.

Note (#6682, 2026-12-15 — vendor sentinels and defaults; the rule is `lambdas/common/garmin_quality.py`,
applied to every generic read by `common.strava_read_seam.strava_read_seam` for `source == "garmin"`, and
to the stored rows by `deploy/repair_garmin_sentinels_6682.py`, dry run by default, reversible with `--revert`).
The retired writer stored Garmin Connect's training-readiness and training-status values verbatim. Each
decision and what it rests on:

| Field | Decision | Basis |
|-------|----------|-------|
| `hrv_weekly_average` | Value 511, or anything outside 1–300 ms, is **not a measurement**: readers drop it and get `hrv_weekly_average_omitted_reason`; the repair moves the stored value to `hrv_weekly_average_vendor_raw` | **Evidence.** FIT profile `hrv_status_summary.weekly_average` is uint16, scale 128, ms. The uint16 invalid value 0xFFFF / 128 = 511.99, which is 511 as an integer. All 96 rows holding 511 lack `hrv_status`, and 44 of the 47 other rows carry one. The server-side path from the FIT invalid to the JSON value is not observable (inference). |
| `recovery_time_hours` | Stored value is **minutes**: readers get it /60 (2 dp) as hours, and the stored figure as `recovery_time_minutes`. Applies to all 143 rows, not only the 28 over 96 | **Evidence.** The writer stored `int(recoveryTime)` with no conversion. garth 0.7.11's recorded payloads of the same endpoint count down one unit per wall-clock minute (twice: 13 units over 13.6 min, 773 over 773.2 min). Read as hours, 28 rows exceed the 96 h device max; read as minutes, none does. Residual inference: the unit was the same for this account. |
| `garmin_chronic_load`, `garmin_acwr` | **Not a tracked load**: readers drop both and get `garmin_load_omitted_reason`. The repair only TAGS the 145 constant rows (`garmin_chronic_load_default = true`) and keeps the value | **Evidence** that it is not a measurement: one constant on 145 of 146 rows across seven months while `garmin_acute_load` on those rows is non-zero on 34 of them and varies widely, which a 28-day load cannot sit beside. **Inference** that the constant is a vendor placeholder, so the value is tagged, not changed. `garmin_acwr` is acute / that chronic. |
| `garmin_acute_load` | **Kept.** A zero is a real zero | **Evidence.** All 111 zero rows have no Garmin-recorded activity in the trailing seven days; it measures only Garmin-recorded training. |

The repair marks each row it writes with `garmin_quality_repair = "6682"` and `garmin_quality_repaired_at`.
Readers that must see the partition verbatim pass the seam's `keep_duplicates` reason (the data export does).

Note (v1.5.0 sleep expansion): also written when present — `deep_sleep_seconds`, `light_sleep_seconds`, `rem_sleep_seconds`, `awake_sleep_seconds`, `unmeasurable_sleep_seconds`, `sleep_start_local`/`sleep_end_local`, `sleep_spo2_avg`/`sleep_spo2_low`, `sleep_avg_respiration`/`sleep_lowest_respiration`, `restless_moments_count`, and sleep sub-scores `sleep_score_quality`, `sleep_score_duration`, `sleep_score_deep`, `sleep_score_rem`, `sleep_score_light`, `sleep_score_awakenings`.

**Garmin activities (Garmin-proprietary fields; Strava is SOT for GPS/distance/elevation):**

`garmin_activities` is a nested list. Each item:

| Field | Type | Description |
|-------|------|-------------|
| `garmin_activity_id` | string | Garmin activity ID |
| `activity_name` | string | Activity name |
| `activity_type` | string | Type key (running, cycling, etc.) |
| `start_time` | string | Local start time |
| `duration_secs` | number | Duration (seconds) |
| `distance_meters` | number | Distance (metres) |
| `avg_hr` | number | Average heart rate (bpm) |
| `max_hr` | number | Max heart rate (bpm) |
| `calories` | number | Calories burned |
| `avg_speed_mps` | number | Average speed (m/s) |
| `max_speed_mps` | number | Max speed (m/s) |
| `aerobic_training_effect` | number | Aerobic TE score 0–5 (Garmin proprietary) |
| `anaerobic_training_effect` | number | Anaerobic TE score 0–5 |
| `training_effect_label` | string | e.g. "Base Building", "Tempo" |
| `performance_condition` | number | Real-time fitness estimate at finish |
| `lactate_threshold_hr` | number | Estimated LT heart rate (bpm) |
| `lactate_threshold_speed_mps` | number | Estimated LT pace (m/s) |
| `activity_training_load` | number | Per-workout load contribution |
| `body_battery_change` | number | Body Battery drained by this activity |
| `normalized_power_watts` | number | Normalized power (cycling/running power meter) |
| `training_stress_score` | number | TSS (power-based) |
| `avg_cadence` | number | Average cadence (steps/min or rpm) |
| `stride_length_m` | number | Average stride length (m) |
| `ground_contact_time_ms` | number | Ground contact time (ms) |
| `vertical_oscillation_cm` | number | Vertical oscillation (cm) |
| `vertical_ratio_pct` | number | Vertical ratio % |

Note: `body_battery_end` (0–100) is used as the 5th component in `get_readiness_score` (10% weight).

Note: HRV/RHR cross-validation between Garmin and Whoop is available via `get_device_agreement` tool.

Note: Garmin auto-syncs activities to Strava. `garmin_activities` captures Garmin-proprietary analytics only; GPS/distance/elevation remains in `strava` source.

### habitify (P40 habits — active source)

**SOT for:** habits domain (replaced chronicling as of v2.7.0)

| Field | Type | Description |
|-------|------|-------------|
| `habits` | object | Map of habit name → count (Decimal: `1` = completed, `0` = not completed) |
| `habit_statuses` | object | Per-habit structured status map (TD-11): status, completed_at, `habit_id` (the vendor's habit id, string — #4632, additive; absent on rows ingested before it and when the vendor sends none), `aliases` (list of strings — #4632: every OTHER display name the same `habit_id` carried on the nearest earlier stored day, plus that entry's own `aliases`, derived at ingest from id continuity; absent when the habit was never renamed; the read side resolves a registry habit by its `habitify_id`, then its key/`habitify_names`, then these aliases — `lambdas/health/habit_identity.py`; the history before #4921 gains its ids and aliases through the owner-run `scripts/habit_alias_backfill_4632.py`, dry-run by default), `status_channel` (`logs`\|`journal` — #4632: which channel decided the status; only a `logs`-decided vendor `failed` may withdraw a stored completion, and only on an explicit correction run), `miss_source` (`vendor`\|`platform`, present only when status is `failed` — #3666), etc. Since #422 also carries `notes` (list of verbatim in-app note strings for that day, clipped), `notes_at` (their created timestamps) and `note_channel: "habitify_note"` when the habit has notes — the PRIMARY habit-causality capture channel (a note on a done day = driver context; on a skipped/failed day = the why-missed reason). Stored raw — the `trigger:`/`reward:` line-prefix convention is interpreted on read by `lambdas/habit_causality.parse_note`, never inferred (ADR-104). |
| `by_group` | object | Map of AREA name → group stats object (see below). #3666: the group set is DERIVED from Habitify's live `/areas` response, not the hardcoded nine P40 names — those had been renamed to `Core`/`Optimize`/`Vice`, which left `by_group` empty and `total_possible` 0 on every stored day. |
| `total_completed` | number | Total habits completed that day |
| `total_possible` | number | Total habits tracked that day |
| `pending_count` | number | Habits still pending (the Pacific day has not closed) — excluded from `completion_pct` denominator (TD-11 phantom-fail fix) |
| `failed_vendor_count` | number | #3666: misses Habitify itself reported (`failed` — the owner marked it in the app, or Habitify resolved it at the end of its own day; the API does not separate the two) |
| `failed_platform_count` | number | #3666: habits still `in_progress` when their PACIFIC day closed, resolved by the ingest Lambda. An inference, counted separately from a reported lapse |
| `completion_pct` | number | Pending-aware completion 0.0–1.0 |
| `completion_pct_strict` | number | Legacy strict completion (pending counts as miss), for comparison |
| `mood` | number | Habitify mood rating 1–5 (null if not logged) |
| `mood_label` | string | Terrible / Bad / Okay / Good / Excellent (null if not logged) |
| `skipped_count` | number | Habits explicitly skipped |
| `attribution` | string | #3666: which channel decided the day's completions — `logs` (every habit attributed from `GET /logs/{habit_id}`.`created_date` → Pacific day), `mixed`, or `journal_fallback` (the logs GET failed; the vendor's UTC-bucketed journal status was used instead). A degraded run is visible in the record, not only in a log line. |
| `upgrade_only_merges` | list | #3666: present only when a re-ingest RESTORED a status a later fetch had lost (`"Weigh In:failed->completed"`). `completed`/`skipped` are terminal for a Pacific day; `pending` may resolve to `failed` only once that day has closed. |
| `corrections` | list | #4632 (#4644 Q27, HELD on the owner's ruling): present only after an EXPLICIT correction run (`{"date_override": "YYYY-MM-DD", "correction": true}`) let the vendor's `failed` withdraw a stored completion (`"Collagen:completed->failed"`, newest 50). Carried forward by every later ordinary rewrite of the day, so the audit trail outlives the run. A fetch failure, a vanished habit or a platform-inferred miss never produces one. |
| `updated_at` | string | ISO timestamp of last write |

**Day attribution (#3666).** `DATE#` is a PACIFIC calendar day. A completion is attributed
to the Pacific day of its log's `created_date` — never to the UTC day Habitify's
`/journal` endpoint buckets by, and never to `progress.reference_date`, which merely
echoes the `target_date` that was queried. Habitify anchors a BACK-DATED completion at
00:00 local of the day it was marked for, so the same rule recovers a same-day tick, a
19:11 PT tick and a two-days-later catch-up. Non-daily habits (`periodicity` weekly /
monthly) keep the vendor's period-level `status`; their day-level evidence is
`completed_at`, present only on the day a log actually attributes to.

Each `by_group` entry:
```json
{
  "completed": 3,
  "possible": 5,
  "pct": 0.6,
  "habits_done": ["Cold Shower", "No alcohol", "Morning Sunlight"]
}
```

Valid P40 groups: `Data`, `Discipline`, `Growth`, `Hygiene`, `Nutrition`, `Performance`, `Recovery`, `Supplements`, `Wellbeing`.

Note: `Supplements` is new as of v2.7.0 — 19 individual supplement habits broken out from former grouped items.

Access via habit-specific MCP tools (`get_habit_adherence`, `get_habit_streaks`, etc.) for most queries.

### notion (journal — subjective layer)

**SOT for:** journal domain (added v2.16.0)

Notion journal uses multiple SK patterns per day (one per template type):

| SK Pattern | Template |
|-----------|----------|
| `DATE#YYYY-MM-DD#journal#morning` | Morning Check-In |
| `DATE#YYYY-MM-DD#journal#evening` | Evening Reflection |
| `DATE#YYYY-MM-DD#journal#weekly` | Weekly Reflection |
| `DATE#YYYY-MM-DD#journal#stressor#N` | Stressor Deep-Dive (numbered) |
| `DATE#YYYY-MM-DD#journal#health#N` | Health Event (numbered) |
| `DATE#YYYY-MM-DD#journal#video_diary#N` | Video Diary — Diary-Studio transcript (#1572, numbered/stable-suffix) |
| `DATE#YYYY-MM-DD#journal#solo_recording#N` | Solo Recording — local-Whisper solo-diary transcript (#1573, numbered/stable-suffix) |
| `DATE#YYYY-MM-DD#journal#journal#N` | Fallback for unstructured entries without a Template property (numbered) |

`#N` on the multi-per-day templates is a stable suffix — the last 12 hex characters of the Notion page id (#476). Rows written before #476 still carry a positional `#1`, `#2`, …; a row moves to its stable key the next time its page is re-fetched, taking every co-owned attribute with it (below), and no other row of the date is touched (#4631 — the reconcile's rules are in `docs/RUNBOOK.md`, "Notion journal").

**Common fields (all templates):**

| Field | Type | Description |
|-------|------|-------------|
| `template` | string | Morning / Evening / Stressor / Health Event / Weekly Reflection / Video Diary / Solo Recording |
| `channel` | string | Capture-channel provenance (#1572/#1573): `video_diary` for a Video Diary transcript, `solo_recording` for a local-Whisper solo-diary transcript, else `journal`. Provenance only — never feeds character scoring (same enrichment codes all three). Also projected onto the `flourishing` row as `channels`/`channel_entry_counts`. |
| `raw_text` | string | Concatenated text of all fields (for Haiku enrichment) |
| `notion_page_id` | string | Notion page UUID |
| `notion_last_edited` | string | Notion last_edited_time ISO |
| `created_at` | string | Notion page created_time ISO |
| `updated_at` | string | ISO timestamp of ingestion write |
| `body_text` | string | Page body content (fetched blocks), when present |

**`channel` backfill posture (#1840, decided 2026-07-27):** the `USER#matthew#SOURCE#notion`
records that predate channel stamping (everything ingested before the 2026-07-26 Notion schema
patch that added the Video Diary / Solo Recording select options) carry **no `channel` attribute
at all** — not `channel: "journal"`, simply absent. This is **by design, not backfilled**:
ingestion only rewrites a page's DDB item when that page is re-fetched (created or edited within
the sync window), so a historical entry only gains a `channel` stamp if it is individually
re-edited in Notion. No one-time backfill script was run against prod. **Any channel-segmented
analysis (e.g. comparing typed-journal vs. video-diary vs. solo-recording signal) must treat the
entire pre-2026-07-26 journal history as unlabelled** — filter/group on `channel` presence, don't
assume every record has one, and don't infer `channel == "journal"` for an absent attribute (an
absent `channel` means "ingested before provenance existed," which is a different fact than "this
was a typed journal entry").

Note: since notion Lambda v1.2.0, property extraction is **dynamic** — `extract_all_properties()` reads ALL properties from each Notion page. The per-template field tables below reflect the current Notion template configuration and can drift if templates change in Notion (no code change required).

**Morning Check-In fields:**

| Field | Type | Description |
|-------|------|-------------|
| `subjective_sleep_quality` | number | 1-5 |
| `morning_energy` | number | 1-5 |
| `morning_mood` | number | 1-5 |
| `physical_state` | list | Fresh, Sore, Stiff, Pain, Fatigued, Energized |
| `body_region` | list | Lower Back, Knees, Shoulders, Neck, Hips, General |
| `todays_intention` | string | Free text |
| `notes` | string | Free text |

**Evening Reflection fields:**

| Field | Type | Description |
|-------|------|-------------|
| `day_rating` | number | 1-5 |
| `stress_level` | number | 1-5 |
| `stress_source` | list | Work, Family, Health, Financial, Social, None |
| `energy_eod` | number | 1-5 |
| `workout_rpe` | number | 1-10 |
| `hunger_cravings` | list | Controlled, Hungry all day, Sugar cravings, Late-night snacking, Low appetite |
| `win_of_the_day` | string | Free text |
| `what_drained_me` | string | Free text |
| `notable_events` | string | Free text |
| `tomorrow_focus` | string | Free text |

**Stressor Deep-Dive fields:**

| Field | Type | Description |
|-------|------|-------------|
| `stress_intensity` | number | 1-10 |
| `stress_category` | string | Work, Family, Health, Financial, Social, Existential |
| `what_happened` | string | Free text |
| `physical_response` | list | Heart racing, Tension, Shallow breathing, Stomach, Headache, None |
| `what_i_did` | string | Free text |
| `resolution` | string | Resolved, Ongoing, Escalated, Accepted |

**Health Event fields:**

| Field | Type | Description |
|-------|------|-------------|
| `event_type` | string | Illness, Injury, Symptom, Medication Change, Supplement Change |
| `description` | string | Free text |
| `severity` | string | Mild, Moderate, Severe |
| `duration` | string | Hours, Days, Ongoing |
| `impact_on_training` | string | None, Modified, Skipped, Full Rest |

**Weekly Reflection fields:**

| Field | Type | Description |
|-------|------|-------------|
| `week_rating` | number | 1-5 |
| `biggest_win` | string | Free text |
| `biggest_challenge` | string | Free text |
| `what_would_i_change` | string | Free text |
| `emerging_pattern` | string | Free text |
| `next_week_priority` | string | Free text |

**Haiku-enriched fields (written by journal-enrichment Lambda):**

| Field | Type | Description |
|-------|------|-------------|
| `enriched_mood` | number | 1-5 synthesized mood score — a model reading; his own `morning_mood`/`day_rating` outranks it (#6286, `common.inferred_fields.resolve_rating`) |
| `enriched_energy` | number | 1-5 synthesized energy score — a model reading; his own `morning_energy`/`energy_eod` outranks it (#6286) |
| `enriched_stress` | number | 1-5 stress score (1=calm, 5=overwhelmed) — a model reading; his own `stress_level` outranks it (#6286) |
| `enriched_sentiment` | string | positive/neutral/negative/mixed |
| `enriched_emotions` | list | Precise emotional vocabulary |
| `enriched_themes` | list | Life themes (max 4) |
| `enriched_cognitive_patterns` | list | Model-inferred, unreviewed CBT-pattern labels (catastrophizing, reframing, etc.). Withheld from every prompt (#6286, `common.inferred_fields`) |
| `enriched_growth_signals` | list | Evidence of learning/growth |
| `enriched_avoidance_flags` | list | Model-inferred, unreviewed "things being avoided". Withheld from every prompt (#6286, `common.inferred_fields`) |
| `enriched_ownership` | number | 1-5 locus of control |
| `enriched_social_quality` | string | alone/surface/meaningful/deep |
| `enriched_flow` | boolean | Evidence of deep engagement |
| `enriched_values_lived` | list | Core values evidenced in actions |
| `enriched_gratitude` | list | Specific gratitude items |
| `enriched_alcohol` | boolean | Alcohol mention detected |
| `enriched_sleep_context` | string | Sleep-disruption context |
| `enriched_pain` | list | Pain mentions |
| `enriched_exercise_context` | string | Exercise context |
| `enriched_notable_quote` | string | Most revealing sentence |
| `enriched_at` | string | ISO timestamp of enrichment |

**Defense mechanism enrichment fields (v2.72.0, second Haiku pass):**

| Field | Type | Description |
|-------|------|-------------|
| `enriched_defense_patterns` | list | Model-inferred, unreviewed defense-mechanism labels — withheld from every prompt, never presented as detected (#6286, `common.inferred_fields`): intellectualization, avoidance, displacement, rationalization, isolation_of_affect, minimization, projection, denial, sublimation, humor_as_deflection, compartmentalization |
| `enriched_primary_defense` | string | Single most prominent defense (null if none) |
| `enriched_defense_context` | string | 1-sentence description of what's being defended against |
| `enriched_emotional_depth` | number | 1-5 emotional depth rating (1=very surface/avoidant, 5=deep processing) |
| `defense_enriched_at` | string | ISO timestamp of defense enrichment |

**Co-owned attributes — what a re-ingest carries (#4677).** The ingester rebuilds a journal row from what Notion sent and writes it whole, on first sight of a page and on every later edit. Attributes another pipeline merged onto the row afterwards are copied from the stored row first: every attribute whose name starts with a family declared in `lambdas/ingestion/journal_row_contract.py` (`JOURNAL_ROW_COWRITERS`) — today `enriched_` (journal-enrichment), `vocal_` (the vocal-metrics backfill) and `defense_` (a retired pass). Only attributes the fresh item lacks are copied, so a stored value never replaces one Notion just sent, and nothing outside those families is copied. A pipeline that starts writing onto journal rows declares its family there; `tests/test_journal_row_cowriters_4677.py` fails until it does. If the stored row cannot be read, the row is not rewritten on that run.

**Vocal metrics fields (#1842, `channel` = `video_diary` / `solo_recording` only):**

Deterministically computed from the session's local-Whisper SRT — pure timestamp/token
arithmetic, no LLM involvement (ADR-105: deterministic computation before any LLM
verdict). Written by `scripts/backfill_vocal_metrics.py` (a local script, not a Lambda —
the SRT lives only in the private studio tree and the Notion upload path never carries
it; see that script's docstring), which computes them via `lambdas/health/vocal_metrics.py`
(full metric definitions — WPM formula, pause threshold, exact filler-word list — live
in that module's docstring, the authoritative spec). ABSENT (field not written) on any
entry with no SRT — never zeroed or defaulted (ADR-104). `mean_pause_s` is additionally
absent (not `0`) when a session has zero qualifying pauses.

| Field | Type | Description |
|-------|------|--------------|
| `vocal_wpm` | number | Words per minute over the full transcript span (first-cue-start to last-cue-end) — deliberately INCLUDES intra-cue pause time in the denominator, since hesitation is part of the signal, not noise to average out |
| `vocal_mean_pause_s` | number | Mean duration (seconds) of pauses ≥ 0.5s between cues; absent (not present) if there were no qualifying pauses |
| `vocal_pauses_per_min` | number | Count of pauses ≥ 0.5s / (duration_s / 60) |
| `vocal_fillers_per_min` | number | Count of filler tokens (`um`, `umm`, `uh`, `uhh`, `erm` — case-insensitive whole-word match) / (duration_s / 60) |
| `vocal_duration_s` | number | Transcript-covered span in seconds: last cue end − first cue start |
| `vocal_word_count` | number | Total whitespace/punctuation-tokenized word count across all cues |
| `vocal_metrics_computed_at` | string | ISO timestamp the backfill script wrote this reading |

Exploratory-flag floor (AC3): `lambdas/vocal_metrics.MIN_N_FOR_VOCAL_STATS` (20 entries)
+ `vocal_metrics_state(n)` reuse the `eyeball_calibration.py` empty/low_n/reported
convention. No narrative surface reads vocal metrics yet as of #1842 — the helper is
there for the eventual consumer (most likely the correlation engine) to gate on.

### labs (blood work / biomarkers)

**SOT for:** biochemical/labs domain

Labs data uses the standard PK pattern but has an additional SK pattern for provider metadata:
- Draw records: `DATE#YYYY-MM-DD` (one item per blood draw date)
- Provider metadata: `PROVIDER#<provider>#<period>` (e.g. `PROVIDER#function_health#2025-spring`)

Each draw record contains all biomarkers from that blood draw as a nested `biomarkers` dict. Item sizes are small (~7-16 KB per draw) — well within the 400KB DynamoDB limit even for 100+ biomarkers.

**Draw record fields:**

| Field | Type | Description |
|-------|------|-------------|
| `draw_date` | string | YYYY-MM-DD collection date |
| `lab_provider` | string | e.g. `function_health`, `inside_tracker`, `gp_panel` |
| `lab_network` | string | Lab network e.g. `quest_diagnostics` |
| `specimen_id` | string | Lab accession number |
| `collection_date` | string | YYYY-MM-DD |
| `report_date` | string | YYYY-MM-DD |
| `biomarkers` | object | Map of biomarker_key → biomarker object (see below) |
| `out_of_range` | list | List of biomarker keys flagged high/low |
| `out_of_range_count` | number | Count of out-of-range biomarkers |
| `total_biomarkers` | number | Total biomarkers in this draw |
| `urinalysis` | object | Optional — urinalysis results if included |
| `metadata` | object | Patient info, physician, test round |
| `clinician_summary` | object | Optional — per-category clinician notes |

**Biomarker object structure:**

| Field | Type | Description |
|-------|------|-------------|
| `value` | number/string | Raw value (string for qualitative like "NEGATIVE", "<10") |
| `value_numeric` | number | Numeric value for trending (null for qualitative) |
| `unit` | string | Unit of measure |
| `ref_text` | string | Original reference range text |
| `ref_low` | number | Lower bound (null if one-sided or none) |
| `ref_high` | number | Upper bound (null if one-sided or none) |
| `flag` | string | `normal` / `high` / `low` / `carrier` / `noncarrier` |
| `category` | string | Biomarker category (see below) |
| `fh_category` | string | Function Health classification: `In Range` / `Out of Range` / `Other` |

**Biomarker categories:** `cbc`, `cbc_differential`, `cardiovascular`, `digestive`, `electrolytes`, `genetics`, `hormones`, `immune`, `inflammation`, `iron`, `kidney`, `lipids`, `lipids_advanced`, `liver`, `metabolic`, `minerals`, `omega_fatty_acids`, `prostate`, `thyroid`, `toxicology`, `vitamins`, `blood_type`

**Biomarker keys** are snake_case normalized names: `apob`, `ldl_c`, `testosterone_total`, `vitamin_d_25oh`, `hs_crp`, etc.

**One analyte, two stored spellings (`health.lab_units.MARKER_ALIASES`, #4639 / epic #4625).** High-sensitivity CRP is stored as `hs_crp` on the 2025-04-17 draw and as `crp_hs` on the 2026-04-03 draw. The canonical key is **`hs_crp`**; `crp_hs` is its alias. Stored history is not rewritten (capture-all: each draw keeps its writer's spelling) — a NEW draw through `scripts/ingest_lab_report.py` stores `hs_crp` only (a report row spelled `crp_hs` is stored as `hs_crp`; both in one report is refused as a duplicate), and every reader resolves either spelling (`labs_schema.biomarker_entry`, `labs_coaching` via `canonical_marker`). Add a new alias only for a spelling the live partition actually holds.

**Provider metadata fields:**

| Field | Type | Description |
|-------|------|-------------|
| `provider` | string | Provider name |
| `test_period` | string | e.g. "Spring 2025" |
| `total_biomarkers_tested` | number | Total across all draws |
| `in_range_count` | number | Function Health "In Range" count |
| `out_of_range_count` | number | Function Health "Out of Range" count |
| `biological_age_delta_years` | number | Years younger/older than chronological |
| `draw_dates` | list | List of draw date strings |
| `food_recommendations` | object | Enjoy/avoid lists + focus areas |
| `supplement_recommendations` | object | Reduce/maintain/consider lists |


**ASCVD Risk Score fields (on draw records):**

| Field | Type | Description |
|-------|------|-------------|
| `ascvd_risk_10yr_pct` | number/string | 10-year ASCVD risk percentage (Pooled Cohort Equations). String "insufficient_data..." if missing TC/HDL. |
| `ascvd_risk_category` | string | `low` (<5%), `borderline` (5-7.5%), `intermediate` (7.5-20%), `high` (>20%) |
| `ascvd_inputs` | object | All inputs used: age, sex, race, TC, HDL, SBP, bp_treated, is_diabetic, is_smoker, systolic_bp_source |
| `ascvd_equation` | string | "Pooled Cohort Equations (2013 ACC/AHA)" |
| `ascvd_caveats` | list | Any caveats (e.g. age extrapolation outside 40-79 range) |

Note: SBP currently uses estimate (125 mmHg) — `ascvd_inputs.systolic_bp_source` tracks provenance. Update when BP monitor data available.

**Provenance fields (every row written through the path, `schema_version: "v2"`, #4639):**

| Field | Type | Description |
|-------|------|-------------|
| `provenance.documents` | list | One `{file, s3_key, sha256, bytes, content_type}` per archived source document — archived under the registry's `raw_layout` (`raw/matthew/labs/<draw-date>/<file>`) BEFORE the row is written |
| `provenance.documents_unavailable_reason` | string | Only on a back-fill with no document to archive: why (the owner's words) |
| `provenance.lab` / `provenance.lab_network` / `provenance.drawn_date` | string | Who drew it, which network ran it, the collection date |
| `provenance.extraction_method` | string | `csv via scripts/ingest_lab_report.py` or `json via …` — how the figures left the report |
| `provenance.reviewer` | string | Who read the review table before `--apply` (default `matthew`) |
| `provenance.ingested_at` | string | ISO-8601 UTC |
| `ingested_at`, `ingestion_method`, `source` | string | Top-level copies kept for continuity with the hand-extracted 2026-04-03 row (`schema_version: "v1"`, per-document `*_s3_key` fields) |
| `biomarkers.<k>.previous_value` / `previous_date` | number / string | Filled from the newest prior draw (read through `health/labs_schema.py`) when the marker has one |
| `provenance.reports` | list | One per report read from a vendor PDF (2026-11-08, `health/quest_report.py`): `{file, format: quest_health_gorilla_print, accession_number, status, time_reported, fasting, collected_dates}` — patient name, DOB, phone, patient id and age are never read off the page |
| `accession_numbers` | list | The lab's specimen accession per report (the v1 row's `accession_number`, one per print). Owner-only by intent — no public projection reads it (`content/labs_scope.py` picks name/value/unit/range/flag) |
| `not_reported` | list | Results the lab printed WITHOUT a value (`SEE NOTE:`, `Not Reported`, `TNP`, `DNR`, `QNS`): `{marker, vendor_name, panel, value, report_note}` — kept, never stored as a biomarker value |
| `panel_notes` | object | panel name → the prose the print carries under a panel rather than a result (e.g. the urinalysis method note) |

**Vendor fields on a biomarker read from a Quest print (capture-all, epic #4625; strings as printed):** `vendor_name` (the test name, wrapped lines joined), `vendor_flag` (`high`/`low` from the printed H/L, else empty), `vendor_reference` (the printed range + unit), `vendor_previous_value` / `vendor_previous_date` / `vendor_previous_flag` (the lab's OWN prior result — distinct from the platform's `previous_value`), `lab_code` (the performing lab), `collected` (the panel's collection timestamp, UTC — a print can hold panels collected on an earlier day than the draw date), `ige_class` (an allergen's CLASS line), `report_note` (the prose printed under the result). `flag` on such a row is the vendor's: H/L → `high`/`low`; unflagged against a printed numeric range → `normal`; no printed range → empty (never inferred from a risk-band note — the 2026-04-03 hand row read `crp_hs` as `high` from the note; the print's out-of-range column was empty).

**Writer:** `scripts/ingest_lab_report.py labs <quest.pdf> [<quest2.pdf> …] --draw-date …` (the Quest result print a Function Health draw delivers, read by `lambdas/health/quest_report.py` through `pdftotext -layout` and archived as the source document; 2026-11-08) or `labs <report.csv|json> --draw-date … --document …` — dry run prints the review table; `--apply` archives the documents, then writes ONE `DATE#` row (`attribute_not_exists(sk)` unless `--overwrite`). The write REFUSES a marker key or a unit not in `lambdas/health/lab_units.py` (`LAB_UNITS`: the 189 marker keys and unit spellings the partition had stored on 2026-10-17, plus 10 results the archived prints carry that the hand-extracted 2026-04-03 row dropped), and a PDF test name not in `quest_report.QUEST_TEST_NAMES` refuses the draw by name; both tables grow by PR. No lambda writes this partition.

Access via labs-specific MCP tools (`get_lab_results`, `get_lab_trends`, `get_out_of_range_summary`).

### dexa (body composition scans)

**SOT for:** precision body composition (more accurate than Withings for lean mass, body fat, visceral fat)

**Key Pattern:**
- PK: `USER#matthew#SOURCE#dexa`
- SK: `DATE#YYYY-MM-DD` (one item per scan date)

Field names below are the LIVE shape (re-read from both stored scans 2026-10-17, #4639; an
earlier draft of this table carried `weight_lbs`/`lean_mass_lbs`/`bone_density` names that no
row has ever held). The authoritative leaf list is `lambdas/health/lab_units.py::DEXA_FIELDS`
(124 dotted paths); the unit of a numeric leaf is its own suffix (`_lb`, `_pct`, `_g`, `_kg_m2`,
`t_score`/`z_score` in SD).

| Field | Type | Description |
|-------|------|-------------|
| `scan_date` | string | YYYY-MM-DD |
| `provider` / `provider_address` | string | e.g. `dexafit_seattle` |
| `scan_type` | string | `dexa` |
| `body_composition.{total_mass_lb, lean_mass_lb, fat_mass_lb, bone_mineral_content_lb}` | number | Whole-body masses — the four leaves every reader depends on (`DEXA_REQUIRED`: `ai/ai_context.py` physical coach, `content/output_writers.py`, the #4166 training derivation) |
| `body_composition.{body_fat_pct, android_fat_pct, gynoid_fat_pct, ag_ratio}` | number | Fat distribution; `ag_ratio` is android/gynoid |
| `body_composition.{visceral_fat_lb, visceral_fat_g}` | number | Visceral adipose tissue |
| `bone.{t_score, z_score, bmc_lb, t_score_change}` · `bone.bmd_by_region.<region>.{bmd, percentile}` | number | Bone density; regions `head, arms, legs, trunk, ribs, pelvis, spine, total_body` |
| `indices.{ffmi_kg_m2, fmi_kg_m2, almi_kg_m2, almi_percentile, ffmi_rating, fmi_rating}` | number / string | Fat-free, fat and appendicular-lean mass indices |
| `limbs.<right_arm|left_arm|right_leg|left_leg>.{total_lb, lean_lb, fat_lb, fat_pct, lean_pct, mbr}` · `limbs.{arm_symmetry, leg_symmetry}` | number | Per-limb composition and symmetry |
| `segmental_fat.*` / `segmental_lean.*` | number | Segmental (arms/legs/trunk, left/right) masses and percentages |
| `body_score.{numeric, percentile, grade, rating, suggested_next_visit_days}` · `score_360.{score, biological_age, bio_age_rating}` | number / string | The provider's composite scores. **`score_360.biological_age` is an age-class metric: Tier 2, never on a public surface** (PhenoAge posture) |
| `changes_vs_baseline.*` / `targets.*` | number | The provider's deltas against the first scan and its targets |
| `provenance` | object | Same shape as the labs provenance block (`documents[]` archived under `raw/matthew/dexa/<scan-date>/<file>`, `scanner`, `scanned_date`, `extraction_method`, `reviewer`, `ingested_at`), #4639 |

**Writer:** `scripts/ingest_lab_report.py dexa <scan.csv|json> --scan-date … --provider … --document …` (#4639) — same archive-first / review / `--apply` contract as labs; refuses a leaf path not in `DEXA_FIELDS`, a non-number in a numeric leaf, a unit that contradicts the leaf's suffix, and a scan missing any of `DEXA_REQUIRED`. Registry: `SOURCE_REGISTRY["dexa"]` (`cadence_months: 3` since #5061 — the charter's ~12 weeks; it left `UNREGISTERED_PARTITIONS` in #4639). The two scans on file (2025-05-10, 2026-03-30) predate the path and carry no `provenance`.

### genome (SNP clinical interpretations)

**Key Pattern:**
- PK: `USER#matthew#SOURCE#genome`
- SK: `GENE#<gene_name>#SNP#<rsid>` (one item per SNP) or `SUMMARY` (aggregate record)

Stores ONLY clinical interpretations and actionable recommendations — no raw genome data (privacy by design).

**SNP record fields:**

| Field | Type | Description |
|-------|------|-------------|
| `gene` | string | Gene name (HGNC symbol) |
| `rsid` | string | dbSNP identifier ("rs" + digits) |
| `genotype` | string | Observed genotype (allele pair, "X;Y" notation) |
| `summary` | string | One-line clinical interpretation |
| `category` | string | See categories below |
| `risk_level` | string | `favorable` / `neutral` / `unfavorable` / `mixed` |
| `details` | string | Extended interpretation with study context |
| `actionable_recs` | list | Specific lifestyle/diet/supplement recommendations |
| `related_biomarkers` | list | Lab biomarkers this SNP influences (e.g. `["ldl_c", "homocysteine"]`) |
| `report_date` | string | Date of source report |
| `report_type` | string | `comprehensive_snp_interpretation` |

**Categories:** `metabolism`, `longevity`, `nutrient_metabolism`, `lipids`, `immune`, `taste`, `exercise`, `sleep`, `miscellaneous`, `statin_response`, `antioxidant`, `cardiovascular`, `caffeine`, `cancer_risk`

**Summary record (SK = SUMMARY):**

| Field | Type | Description |
|-------|------|-------------|
| `total_snps` | number | Count of SNP records |
| `risk_distribution` | object | Count per risk_level |
| `category_distribution` | object | Count per category |
| `key_actionable_themes` | list | Top-10 cross-SNP actionable themes |
| `blood_type` | string | e.g. "A_Rh_D_Positive" |
| `blood_type_date` | string | Date blood type was determined |

Note: `related_biomarkers` enables cross-referencing genome data with labs data. For example, a variant associated with elevated LDL can be correlated with actual LDL-C trends across GP blood draws (the genotype itself is owner-only and never named in the repo).

### chronicling (P40 habits — historical archive)

**Status:** Archived. Last record: 2025-11-09. Data preserved at `USER#matthew#SOURCE#chronicling`.

| Field | Type | Description |
|-------|------|-------------|
| `habits` | object | Map of habit name → count (Decimal: `1` = completed, `0` = not) |
| `by_group` | object | Map of P40 group name → group stats object (same format as habitify) |
| `total_completed` | number | Total habits completed that day |
| `total_possible` | number | Total habits tracked that day |
| `completion_pct` | number | Overall completion 0.0–1.0 |

Valid P40 groups (historical): `Data`, `Discipline`, `Growth`, `Hygiene`, `Nutrition`, `Performance`, `Recovery`, `Wellbeing`.

Note: Field names documented here match the actual DynamoDB records and MCP server code (`_habit_series()`). Previous documentation incorrectly listed `total_score` and `group_scores` — those field names were never used in practice.

Access via habit-specific MCP tools when `source_of_truth.habits` is set to `chronicling`.

### supplements (supplement & medication log)

**SOT for:** supplement tracking domain (added v2.36.0)

**Data source:** Manual logging via `log_supplement` MCP tool. Multiple entries per day appended to a list.

| Field | Type | Description |
|-------|------|-------------|
| `date` | string | YYYY-MM-DD |
| `supplements` | list | List of supplement entry objects (see below) |
| `updated_at` | string | ISO timestamp of last write |

**Each supplement entry object:**

| Field | Type | Description |
|-------|------|-------------|
| `name` | string | Supplement or medication name (e.g. "Magnesium Glycinate") |
| `dose` | number | Dosage amount (e.g. 500 for 500mg) |
| `unit` | string | Unit: mg, mcg, g, IU, ml, capsule, tablet |
| `timing` | string | When taken: morning, with_meal, before_bed, post_workout, evening, afternoon |
| `category` | string | supplement, medication, vitamin, mineral |
| `notes` | string | Optional free text |
| `logged_at` | string | ISO timestamp of when the entry was logged |

Access via `log_supplement`, `get_supplement_log`, `get_supplement_correlation` MCP tools.

Note: Daily Brief reads this partition to show today's logged supplements and 7-day adherence chips per supplement.

**Habitify supplement bridge:** the habitify ingestion Lambda's post-store hook (`supplement_bridge` in `habitify_lambda.py`) side-writes checked supplement habits into this partition. The day's record carries `bridge_source: "habitify"` and each bridged entry has `source: "habitify_bridge"` with dose/unit/timing from a hardcoded `SUPPLEMENT_MAP` (resolved by name, a registry `habitify_names` alias, or — same day — the habit id). Since #4632 each bridged entry carries `habit_id` and is keyed on it; the bridge re-derives its own entries in full from the stored habitify day every run, so a completion no longer on that day is **retracted** (removed; a row left with no entries is deleted). Manual `log_supplement` entries (any other `source`) are preserved when the read-before-merge succeeds (#480/E-5); if that read fails the bridge never retracts, but a write of bridge entries in that run can replace same-day manual entries (pre-existing behaviour).

### weather (Seattle daily weather)

**SOT for:** weather/environment domain (added v2.36.0)

**Data source:** Open-Meteo archive API (free, no auth, WMO-grade data), plus Open-Meteo's air-quality product for `aqi`. Ingestion path:
- **Scheduled Lambda** (`weather-data-ingestion`): EventBridge 2x daily (6am/6pm PT). Gap-aware backfill since #470 (`enable_gap_detection=True`, 7-day lookback) — a multi-day outage self-heals once the cron resumes; `refresh_today=True` keeps re-fetching today so its daily aggregates firm up between the two runs.

> **Historical:** an `get_weather_correlation` MCP tool once fetched and cached missing dates on demand. It was **pruned 2026-07-08** in the #395 tool audit (`docs/MCP_TOOL_AUDIT.md:157`) against 30-day EMF telemetry. The scheduled Lambda is now the only writer of this partition.

**Location:** Seattle, WA (47.6062, -122.3321)

| Field | Type | Description |
|-------|------|-------------|
| `date` | string | YYYY-MM-DD |
| `temp_high_f` | number | Daily high temperature (°F) |
| `temp_low_f` | number | Daily low temperature (°F) |
| `temp_avg_f` | number | Daily mean temperature (°F) |
| `humidity_pct` | number | Average relative humidity (%) |
| `precipitation_mm` | number | Total daily precipitation (mm) |
| `wind_speed_max_mph` | number | Peak wind speed (mph) |
| `pressure_hpa` | number | Average surface barometric pressure (hPa) |
| `daylight_hours` | number | Total daylight duration (hours) — Huberman: master circadian lever |
| `sunshine_hours` | number | Total sunshine duration (hours) — actual sun vs just daylight |
| `uv_index_max` | number | Peak UV index |
| `condition` | string | Human-readable sky condition (#2311), mapped from Open-Meteo's daily WMO 4677 `weather_code` via `_WMO_CONDITIONS`. **Omitted entirely when the code is not in the map** — honest absence, never a guessed condition (ADR-104) |
| `sunrise_local` | string | `HH:MM` local (America/Los_Angeles) sunrise (#2311). Omitted when the API returns no parseable timestamp |
| `sunset_local` | string | `HH:MM` local (America/Los_Angeles) sunset (#2311). Omitted when the API returns no parseable timestamp |
| `aqi` | number | **Max** hourly US AQI for the day (#2311), from Open-Meteo's separate air-quality product (`air-quality-api.open-meteo.com`, hourly `us_aqi`; same provider, no auth, one extra call). **Fail-soft:** an air-quality outage omits this field for the day and never fails the weather record; omitted when nothing was measured (ADR-104) |
| `ingested_at` | string | ISO timestamp of ingestion (Lambda-written records only) |

All four fields above are written by `transform()` in `lambdas/ingestion/weather_lambda.py` and have been live since **2026-08-09** (#2311). Per ADR-104 each is **omitted, not null-filled**, when its upstream value is absent — so a consumer must treat "key missing" as "not measured," never as zero.

Note: Barometric pressure <1008 hPa correlates with increased joint inflammation and headaches (Attia). Daylight hours <10h in Seattle winter months may require light therapy intervention.

Note: Daily Brief reads this partition to show weather context (temperature, daylight, precipitation, pressure) with coaching nudges.

Note: S3 raw backup at `raw/weather/YYYY/MM/YYYY-MM-DD.json` (Lambda path only) — the leaf filename is the **full date**, matching the `raw_layout` facet in `lambdas/ingestion/source_registry.py` (`prefix: raw/weather`, `scheme: date-tree`, `filename: YYYY-MM-DD.json`). This line previously read `DD.json`, the pre-SIMP-2 form. **Read the registry facet, never construct a raw key by hand** (#1256/#2286).

### state_of_mind (How We Feel / Apple Health State of Mind)

**SOT for:** state_of_mind domain (added v2.41.0)

**Data source:** How We Feel app → Apple HealthKit State of Mind → Health Auto Export webhook (separate Data Type automation from health metrics). Webhook Lambda v1.5.0 detects State of Mind payloads and processes them separately.

**Storage location:** there is **no** `SOURCE#state_of_mind` DynamoDB partition — the `som_*` daily aggregates below are merged into the **apple_health** partition (`pk = USER#matthew#SOURCE#apple_health`, `sk = DATE#YYYY-MM-DD`) via the HAE webhook Lambda's merge path. `state_of_mind` in the SOT table is a domain label, not a partition.

**S3 raw:** Individual check-ins stored at `raw/matthew/state_of_mind/YYYY/MM/DD.json` with full detail (timestamp, kind, valence, labels, associations, source).

**DynamoDB daily aggregates (in the apple_health partition):**

| Field | Type | Description |
|-------|------|-------------|
| `som_avg_valence` | number | Average valence for the day (-1.0 to +1.0) |
| `som_min_valence` | number | Lowest valence check-in |
| `som_max_valence` | number | Highest valence check-in |
| `som_check_in_count` | number | Total State of Mind check-ins |
| `som_mood_count` | number | Count of dailyMood entries |
| `som_emotion_count` | number | Count of momentaryEmotion entries |
| `som_top_labels` | string | Comma-joined most frequent emotion labels (e.g. `"content, anxious"`) — a string, not a list |
| `som_top_associations` | string | Comma-joined most frequent life area associations (e.g. `"work, health"`) — a string, not a list |

**Check-in kinds:** `dailyMood` (overall day rating) and `momentaryEmotion` (in-the-moment capture).

**Valence classifications:** very_unpleasant / unpleasant / slightly_unpleasant / neutral / slightly_pleasant / pleasant / very_pleasant

Note: Idempotent ingestion — deduplicates by timestamp on re-ingestion. Requires a separate HAE automation with Data Type = "State of Mind" (same URL + auth as existing health metrics automation).

Access via `get_state_of_mind_trend` MCP tool.

---

### clinical — heart-rhythm event channel (#4972, owner-only)

Rows under `USER#matthew#SOURCE#clinical` with sort keys `RHYTHM#…` (key-family row above). Written by the Health Auto Export webhook from the HAE `ecg`, `heartRateNotifications` and `medications` data types (shapes from the vendor's JSON v2 documentation — not yet captured live, #4968). **Owner ruling (c), 2026-10-17: heart-rhythm data is owner-only.** Every field below except the common envelope is **Tier 2, `TIER_OWNER_ONLY`**; `tests/test_rhythm_channel_privacy_4972.py` proves no `/api/*` route or public reader reaches them.

| Field | Row | Type | Tier | Notes |
|---|---|---|---|---|
| `rhythm_ecg_classification` | ECG | string | 2 owner-only | the device's rhythm classification, verbatim |
| `rhythm_ecg_avg_hr_bpm` | ECG | number | 2 owner-only | omitted when absent or 0 — never stored as 0 |
| `rhythm_ecg_sample_start` | ECG | ISO-8601 with offset | 2 owner-only | the recording's start instant |
| `rhythm_ecg_device` | ECG | string | 2 owner-only | HAE `source`, verbatim; slugged into the key |
| `cross_device_same_day` | ECG | bool | 2 owner-only | `true` when the Withings day row also holds an ECG result (`afib_result`) — the two are separate rows, never merged; absent otherwise |
| `rhythm_notification_kind` | HRNOTIF | `high`\|`low`\|`irregular`\|`hypertension`\|`unknown` | 2 owner-only | named by the payload when it says; otherwise inferred from shape |
| `rhythm_notification_kind_inferred` | HRNOTIF | bool | 2 owner-only | `true` when the kind was inferred (threshold vs readings, or an HRV series) |
| `rhythm_notification_at` | HRNOTIF | ISO-8601 with offset | 2 owner-only | the notification's instant |
| `rhythm_notification_bpm` | HRNOTIF | number | 2 owner-only | max reading (high) / min reading (low); omitted when the payload carries none |
| `rhythm_notification_threshold_bpm` | HRNOTIF | number | 2 owner-only | the configured threshold, when sent |
| `rhythm_notification_device` | HRNOTIF | string | 2 owner-only | HAE `source`, when sent |
| `rhythm_med_name` | MEDLOG | string | 2 owner-only | HAE `nickname`, else `displayText` |
| `rhythm_med_dose_text` | MEDLOG | string | 2 owner-only | `dosage` + `form`/`unit` as text; omitted when neither is sent |
| `rhythm_med_at` | MEDLOG | ISO-8601 with offset | 2 owner-only | the log entry's instant |
| `rhythm_med_status` | MEDLOG | string | 2 owner-only | lower-cased HAE `status` (e.g. taken / skipped), when sent |
| `channel`, `event_kind`, `event_date`, `source`, `ingested_by`, `schema_version`, `updated_at` | all | — | partition (1) | envelope: `channel: rhythm`, `event_kind: ecg\|hr_notification\|medication_log`, `event_date` = the event's local date |

**Absence (day 1):** no event = no row. Nothing is written to the `apple_health` day row, so no day row ever carries a 0 for any of these. **ECG de-duplication:** one row per instant + device — a recording within 60 s of an ECG the partition already holds (the loader's `ECG#` rows or another `RHYTHM#ECG#` spelling) is the same recording, stored once; a Withings-sourced ECG mirrored through Apple Health within 60 s of a Withings measurement timestamp is already stored on the Withings row and is skipped. Voltage samples are not stored in DynamoDB (they stay in the raw HAE archive, `raw/matthew/health_auto_export/`).

### evening_ritual (#769 — the C-floor two-scalar fulfillment ritual, ADR-124)

**SOT for:** the connection/mood micro-ritual described in ADR-124 ("A as primary + C as
the floor" — the backstop channel that keeps the fulfillment stream alive on days the
richer State of Mind gesture doesn't happen).

**Data source:** the evening-nudge email (`lambdas/emails/evening_nudge_lambda.py`) mints
two one-tap links per day (connection today, mood valence); tapping one hits
`GET /api/ritual_log` on the site-api Lambda (`lambdas/web/site_api_social.py::_handle_ritual_log`),
which writes directly to this partition. No app, no free text — two scalars, one tap each.

**Key:** `pk = USER#matthew#SOURCE#evening_ritual`, `sk = DATE#YYYY-MM-DD`.

| Field | Type | Description |
|-------|------|-------------|
| `connection` | number | Felt-connection scalar for the day, 0 (not at all) – 4 (deeply) |
| `connection_logged_at` | string | ISO-8601 UTC timestamp of the tap that set `connection` |
| `mood_valence` | number | Mood-valence scalar for the day, 0 (rough) – 4 (great) |
| `mood_valence_logged_at` | string | ISO-8601 UTC timestamp of the tap that set `mood_valence` |
| `source` | string | Always `"evening_nudge_link"` |

**Idempotency:** last-tap-wins, per metric independently — a `connection` tap never
disturbs an already-logged `mood_valence` (and vice versa), and re-tapping the same or a
different value for the same metric+day just overwrites it (plain `SET`, no
read-modify-write). A tap link is only valid for its exact (date, metric, value) —
forged/tampered links are rejected via an HMAC-SHA256 token (`lambdas/content/ritual_link.py`,
same pattern as the subscriber-token / chronicle-approve signed-link precedent).

**Publication posture (ADR-124 — build only, no new decisions):** individual daily
records in this partition are **never** publicly readable. The only public read surface
is `GET /api/fulfillment_ritual` (`lambdas/web/site_api_data.py::handle_fulfillment_ritual`),
which returns aggregate-only: a 7-day trend (dark days render as `null` — honest absence
per ADR-104, never a fabricated neutral), a cumulative check-in count, and the current
streak. The aggregate always publishes, bad weeks included — a channel that goes quiet
when the story is bad is not evidence.

---

### morning_note (#4189 — four words before the number)

**SOT for:** the owner's own read of a morning, written BEFORE he opens Whoop — the one
input two coaches asked for on consecutive days (09-24 sleep coach, 09-25 mind coach)
that the platform could not receive until this record existed.

**Data source:** the owner (only). `POST /api/morning_note`
(`lambdas/web/site_api_social_note.py::_handle_morning_note`) with a per-day owner token
signed by the ritual-link secret (`lambdas/content/ritual_link.py::sign_morning_note_token`
— the same signed-link owner check as `/api/ritual_log`; site-api has no other owner
identity, #4207). Rate-limited like every write door; every refusal happens before the
write.

**Key:** `pk = USER#matthew#SOURCE#morning_note`, `sk = MORNING_NOTE#YYYY-MM-DD` (the Pacific day).

| Field | Type | Description |
|-------|------|-------------|
| `date` | string | The Pacific day the note is FOR (equals the sk suffix); must be today PT at write time |
| `sleep_word` / `body_word` / `mood_word` | string | One word each (1–24 chars; letters, single spaces, hyphens), validated raw, blocked-vice + tool-call-residue (#4190) screened |
| `felt_recovered` | bool | His call, before the number — never coerced from a string |
| `written_at` | string | ISO-8601 UTC instant of the write (a field, never part of the key) |
| `tier` | number | The privacy ruling on the brief's two-step scale: `1` = words + day public (the 2026-09-26 ruling); `2` = presence only. `coach.morning_note.public_view` honours the STORED value |
| `source` | string | Always `"site_api_morning_note"` |
| `replaced` | bool | Present (true) only when the owner overwrote the day's note with `replace: true` |

**Idempotency:** one note per Pacific day — `attribute_not_exists(sk)`; a second write the
same day answers **409** naming the day, and only an explicit `replace: true` overwrites
(#4307's replace-by-key rule). **Absence semantics at birth (ADR-104/154):** no row means
"no note that morning" — never a default word, never yesterday carried forward; a failed
read is `read_failed`, never `absent`.

**Consumers (one derivation, `lambdas/coach/morning_note.py`):** `GET /api/morning_note`
(the latest note, `?days=N` for the window newest first), the coach packet field
`morning_note` (`mcp/tools_coach_packet.py`), and every coach's input
(`coach.coach_input_facts.coach_inputs` → `morning_note`, today's or yesterday's, with the
instruction to quote verbatim or not at all). Pair contract:
`tests/pair_contract_registry.py` "morning note row -> the coach fact".

**Publication posture:** public by owner ruling (2026-09-26 ~23:15 PT, BUILD_WEEK_BRIEF §5
item 3 answered "Tier 1"): the words and the day are served and may be quoted verbatim on
Home and This week. The site half (the owner-only box on Today, the Home line) is a
follow-up lane after the route is live.

---

### owner_words (#4584 — his own words, from chat or email)

**SOT for:** the words the site prints as his own (`/api/edition`'s `his_words`, ahead of the
`/api/decisions` note). Owner decision 2026-10-04: he supplies them "either via email or my
claude chat program", and a clean note is public.

**Data source:** the owner, through two doors, both writing through `lambdas/content/owner_words.py`:
- **chat** — the MCP tool `log_owner_note` (`mcp/tools_owner_words.py`): `text` (required, verbatim),
  optional `prompt`, `off_record`, `date` (default PT today; never after it).
- **email** — his reply to the Story Desk's Monday questions (`[SQ-W<n>]`, #4546), via
  `insight-email-parser`: one entry per ANSWERED question, the question as `prompt`, the answer as typed
  (`story_questions.parse_reply(..., keep_raw=True)`'s `raw`: his lines and the newlines between them, the
  `Q2:` label removed, nothing else). The chronicle's `STORYQA#W` row is written first and unchanged.

**Key:** `pk = USER#matthew#SOURCE#owner_words`, `sk = WORDS#YYYY-MM-DD#<sha256(channel, prompt, text)[:12]>`.

| Field | Type | Description |
|-------|------|-------------|
| `text` | string | His words EXACTLY as received — never trimmed, copyedited or stripped of a marker |
| `date` | string | The Pacific day the words are about (the sk's day) |
| `received_at` | string | ISO-8601 UTC instant the store received them (a field, never part of the key) |
| `channel` | string | `chat` or `email` |
| `prompt` | string | The question the words answer — optional; screened with the words, since it is served beside them |
| `verdict` | string | `clean` or `held` — a hit, an off-record marker or flag, tool-call residue, more than 4,000 characters, or an unloadable vocabulary holds |
| `hold_kinds` | list | The KIND of each hold (`vice`, `pii`, `real_name`, `off_record`, `tool_call_residue`, `too_long`, `filter_unavailable`) — never the matched term |
| `off_record` | bool | He marked it so (the flag, or "off record"/"OTR" in the text) — stored, never served |
| `source` | string | Always `"owner_words"` |
| `week`, `q`, `source_key` | number/number/string | Email rows only: the Story Desk week, the question number, the inbound message's S3 key |

**Idempotency:** `attribute_not_exists(sk)` on a content-hash key — a replayed tool call or a redelivered
email returns the entry already stored and writes nothing. **Absence semantics at birth (ADR-104/154):** no
row = nothing said; a failed read is `read_failed` (the route answers 503; the edition block is
`unavailable`), never silence. Silence prints as "Nothing in his own words yet." and is never filled.

**Consumers:** `GET /api/owner_words` (re-screens every entry, then the Third Wall's all-or-nothing verbatim
rule; up to the 10 newest served entries: `text`, `date`, `date_text`, `channel`, `prompt`) → `/api/edition`
`his_words` (the newest entry within 7 days leads, exactly as typed, with its date and prompt).

---

### weight_episodes (BENCH-1 — derived cut/regain ledger)

Computed source written weekly by the `episode-detect` Lambda (ADR-089). One item per
detected ≥15 lb loss/regain episode over the full Withings history. Cross-phase reference
data — written **without** a `phase` attribute (survives a reset; passes the ADR-058 filter).

**pk:** `USER#matthew#SOURCE#weight_episodes` · **sk:** `DATE#{end_date}` (trough for loss, peak for regain)

| Field | Type | Description |
|-------|------|-------------|
| `episode_id` | string | e.g. `2024-09-05_loss` |
| `type` | string | `loss` \| `regain` |
| `start_date` / `end_date` | string | episode bounds (YYYY-MM-DD) |
| `w_start` / `w_end` / `magnitude_lb` | number | smoothed weights + |Δ| |
| `duration_wk` / `rate_lb_wk` / `peak_rate_lb_wk` | number | duration + mean/peak weekly rate |
| `covariates_during` | map | `{walks_wk, walk_hr_wk, runs_wk, lift_sessions_wk, lift_sets_wk}` |
| `covariates_reliable` | bool | false when window start < 2020-01-01 (sparse Strava) |
| `post_trough_8wk` | map | `{walks_wk, walk_hr_wk}` (loss episodes only) |
| `regain_180d_lb` | number | loss only — the largest rise in the **200** days after the low (`OUTCOME_LOOKAHEAD_DAYS`). The name says 180 and is kept so stored rows stay readable; read it through `health.weight_episode_fields.regain_in_window` |
| `regain_in_window_lb` / `regain_window_days` | number / number | loss only — the same rise under its real window (200). Written beside the legacy field from #6407; derived on read for older rows |
| `outcome` | string | loss only — `held` (rise < magnitude/3) \| `reversed`. A cut of that same rise, **not** an observed maintenance outcome; never displayed |
| `confidence` | string | the fixed value `low` on every row: a placeholder, not a rating of any episode; never displayed |

**Methodology limitation (#6407, owner ruling 2026-11-29).** An episode's end is recorded only once the smoothed
weight has risen 12 lb off its low (`MIN_SWING_LB`). A completed loss episode therefore always shows a rise, and
"episodes followed by a regain" can never be fewer than all of them: it held at every swing, episode-size,
follow-up and smoothing setting tried. The regain and `outcome` fields are part of how an episode is defined, not
a separate observation, and are not evidence of historical sustainability or of future risk. The segmentation
remains valid for descriptive history (how many episodes, how long, how fast). A maintenance-outcome analysis
must define its observation points independently of the later rise and account for sparse weigh-ins and
overlapping periods; none exists yet. Readers show a row only through `health.weight_episode_fields.for_display`
(`tests/test_weight_episode_fields_6407.py`).

Access via `get_benchmark(view="episodes")`. PRIVATE.

### training_reference (BENCH-1 — proven by-band prescription, singleton)

Singleton computed source (ADR-089). Readers take the newest in-range record (the
`computed_metrics` read pattern). Cross-phase; no TTL; no `phase` attribute.

**pk:** `USER#matthew#SOURCE#training_reference` · **sk:** `DATE#{derived_date}`

| Field | Type | Description |
|-------|------|-------------|
| `bands` | map | by-bodyweight-band proven volumes, e.g. `{"300-309": {walks_wk, walk_hr_wk, runs_wk, lift_sessions_wk}}` |
| `proven_curve` | list | the 2024-09→2025-04 trajectory: `[{weight, days_from_start, cum_lost, walks_wk}, …]` |
| `source_window` | string | `2024-09-05..2025-04-30` |
| `derived_at` | string | ISO timestamp of the compute |
| `confidence` | string | `low` |
| `n_episodes_with_covariates` | number | episodes contributing covariates |
| `reference_schema` | number | `3` since #4427 (activities are distinct sessions); `2` = the twin-counted table, kept as history |
| `proven_bands` | map | the `bands` computation restricted to days inside a detected loss episode (#3709) |
| `cut_bands` / `cut_window` | map / string | the same computation restricted to the 2024–25 cut alone, `2024-09-04..2025-05-10` (#4427) |
| `method` | map | the session rule the activities rest on (`training.blueprint_rederive.method()`: cluster rule, hours, miles, heart-rate plausibility band) |
| `n` | map | per kind (`walk`, `run`) over the cut: raw device `records`, distinct `sessions`, hours both ways, rejected HR records |
| `supersedes` | map | the newest earlier record (`sk`, `reference_schema`, `method`); `status: superseded` + `reason` when that record was built by another method |

The strava read opts out of the #4419 seam (`keep_duplicates`) because the derivation
clusters every device's record itself (overlap ≥ half the shorter or starts within 5 min;
hours = the longest member's moving time; HR = the highest member average inside
70–220 bpm, else absent). `episode-detect` with `{"dry_run": true}` derives and returns
the table without writing anything.

Access via `get_benchmark(view="pace"/"maintenance")`. PRIVATE.

### macrofactor_meals (derived meal layer — best-effort meal grouping)

Recomputable projection (ADR-090) over the raw `macrofactor` food log, written by the
deterministic `meal_grouper` (bundled `lambdas/` tree). Groups individual food entries into the
meals they were eaten as. **Raw is never mutated** — `member_refs`/`sides` are pointers
into the `macrofactor` partition; `rollup` is a cached sum, raw wins on any disagreement.
Every record is an inference: `inferred:true` + `confidence`. Conservation holds — every
raw entry lands in exactly one group, so `sum(rollups) == raw daily totals`. Written by
`deploy/backfill_meals.py` (history) and `manage_meals regroup_day` (one day). No `phase`
attribute (a recompute artifact, not phase-scoped experiment data).

**pk:** `USER#matthew#SOURCE#macrofactor_meals` · **sk:** `DATE#YYYY-MM-DD#MEAL#<NN>` (ordinal = time order, e.g. `DATE#2026-06-18#MEAL#03`)

| Field | Type | Description |
|-------|------|-------------|
| `ordinal` | number | 1-based position within the day (time-ordered) |
| `meal_name` | string | display label, e.g. `Turkey Tacos` — **cosmetic; aggregates never key on this** |
| `template_id` | string \| null | e.g. `tpl_turkey_tacos`; null for snacks/uncategorized |
| `kind` | string | `meal` \| `snack` \| `uncategorized` (uncategorized = counted in totals, excluded from meal analytics) |
| `method` | string | `template` \| `content_split+template` \| `singleton` \| `uncategorized` |
| `confidence` | number | 0–1 coverage score (fraction of the cluster the template explains, by items + calories) |
| `signature` | string | `<sorted canonical tokens>#<hash>` — stable cluster identity; the analytics key |
| `time_window` | map | `{start, end}` (HH:MM) |
| `member_refs` | list | `[{idx, food_name, time, token}]` — pointers into raw |
| `sides` | list | orphan add-ons attached to the meal (`attached:true`) |
| `rollup` | map | cached `{calories_kcal, protein_g, carbs_g, fat_g, fiber_g, sugars_g}` |
| `algo_version` | string | e.g. `meal-grouper@1.1.0` — enables safe full-history recompute |

Locked params: `GAP_MIN=15`, `CONF_MIN=0.7`. Canonical vocabulary: `config/food_vocabulary.json`.
Access via `manage_meals` (`get_day` / `most_eaten` / `regroup_day` / `list_templates`). The
LLM namer for residual `uncategorized` clusters is Phase 2 (deferred).

---

### training_notes (derived note-signal layer — versioned, #951/#3816; occurrence-keyed, #3918)

Derived, exercise-keyed projection of Matthew's freeform Hevy exercise notes, written by
`lambdas/training/training_notes.py` (deterministic floor + bounded Haiku tail). Raw is
never mutated. Read by `get_exercise_notes` and `training_notes_health`.

**pk:** `USER#matthew#SOURCE#training_notes#EXERCISE#<template_id>` ·
**sk (head):** `DATE#YYYY-MM-DD#WORKOUT#<workout_id>#<occurrence>` · one head per exercise
**SESSION** (#3918). Corrections overlay at `DATE#…#WORKOUT#<id>#<occ>#CORRECTION` (win on read).

**2026-09-20 (#3918) — the head key names the OCCURRENCE.** It was one key per (workout,
template), so a workout logging the same template twice with two different notes put both
notes on ONE key (live: 2026-06-23 and 2026-09-10, both Treadmill). `<occurrence>` is the
0-based ordinal of that block among ALL appearances of its template in the workout's
exercise list — counted over every appearance, noted or not, so adding a note to the first
block never re-keys the second. New head field `occurrence` (number). **Read-compat, no
rewrite:** a pre-#3918 row (no suffix) READS as occurrence 0 (`occurrence_from_sk`), the
writer looks for it at its legacy key before deciding anything changed (an unchanged
re-extraction still writes nothing), and both readers de-duplicate a legacy row against
its migrated twin (`dedupe_head_rows`). `deploy/backfill_training_notes.py --migrate` is
the durable re-key of the two collision workouts (dry-run by default). `training_notes_health`
now counts ALL occurrence rows per (workout, template) and reports `occurrence_mismatches`
— under `Limit=1` it had counted one stored row twice and reported the collision as healthy.

**2026-09-19 (#3816) — a re-extraction no longer overwrites the head in place.** The
writer compares the candidate extraction against the stored head first and takes one of
three paths: identical (`note_hash`, `note_raw`, `signals`, `pain_flag`, `sentiment`,
`degraded`, `degraded_reason`, `extracted_by`, `algo_version` — `extracted_at` is
deliberately NOT compared) → **no write at all**; no stored head → write it; different →
copy the prior verbatim to its archive key FIRST, then write the head. New/changed
attributes:

| Field | Type | Where | Description |
|-------|------|-------|-------------|
| `version` | number | head | 1 on first write, +1 per superseding extraction |
| `first_extracted_at` | string | head | when this layer FIRST spoke about this workout+exercise; `extracted_at` moves, this does not |
| `supersedes` | map | head | `{algo_version, extracted_at, note_hash, sk}` of the extraction replaced — `sk` names the archived copy |
| `prior_archive_failed` | bool | head | present+true only when the prior could not be stored; the head never implies a lineage it does not have |
| `prior_unverified` | bool | head | present+true only when the stored head could not be READ (fail-soft, never fail-silent) |
| `record_kind` | string | archive | `prior_extraction` — the positive attribute a future reader excludes on |
| `superseded_head_sk` | string | archive | the head key this copy used to occupy |
| `archived_at` | string | archive | when the copy was taken (write-once; a re-archive of identical content is a no-op) |

**Archive sk:** `ARCHIVE#DATE#YYYY-MM-DD#WORKOUT#<id>#<16-hex extraction digest>`, same
pk. Two deliberate choices: (a) the `ARCHIVE#` **prefix** (not a suffix on the head key)
puts archived rows OUTSIDE both live readers' key ranges by shape — `get_exercise_notes`
scans `sk >= DATE#<start>` and `training_notes_health` uses
`begins_with(DATE#<d>#WORKOUT#)`, and `"ARCHIVE#" < "DATE#"` — so no reader needs to
remember a filter (mirror of the hevy partition's `DELETE#WORKOUT#` markers, which sort
the other way); (b) the key digests the **extraction content**, not `extracted_at`,
because the live corpus contains workouts logging one exercise template twice with two
different notes — under the pre-#3918 key scheme they collided on one head key, and a
timestamped archive key would mint new rows on every pass forever (the collision cause is
gone; the content-addressed key stays, and it is what `--migrate` recovers the displaced
notes from). The archive is therefore bounded by the number of
DISTINCT extractions that ever stood at that key. Chronology survives on the rows
themselves (each archived copy carries its own `extracted_at`).

`deploy/backfill_training_notes.py --report-overwrites` is the read-only preview of what
a re-run would version (no writes, no model calls).

---

## Profile Record

**pk:** `USER#matthew`  
**sk:** `PROFILE#v1`

| Field | Description |
|-------|-------------|
| `name` | Display name |
| `date_of_birth` | YYYY-MM-DD |
| `height_inches` | For BMR calculations |
| `biological_sex` | For Mifflin-St Jeor |
| `goal_weight_lbs` | Weight loss target |
| `journey_start_date` | Reference date for progress tracking |
| `timezone` | User timezone string |
| `day_grade_weights` | object | Per-component weights for day grade (sleep_quality, recovery, etc.) |
| `mvp_habits` | list | Habit names tracked in MVP scorecard (legacy, superseded by habit_registry) |
| `habit_registry` | map | 65-habit registry with tier/category/mechanism/synergy metadata (v2.47.0). Optional per-entry `habitify_names` (list): every name the habit has carried in Habitify — a renamed habit resolves through it, and a registry habit the day's Habitify row does not name is UNOBSERVED, never a miss (#4362, `scoring_engine.habitify_reading`). Optional per-entry `paused_since` (ISO date, #5007): from that day on the habit is NOT SCHEDULED (the `paused` source shape) — not a miss, not in the habit-reflection queue or the skipped-habits nag, out of scores, streaks and completion denominators, reported as `paused`; earlier days read as before. Set by `scripts/apply_habit_pause.py` (owner-run; Habitify is never edited); read via `common/habit_pause.py`. Optional per-entry `core` (string, #5124): the charter `habits.core` id this entry belongs to — the core-12 calculation set the habit score, the character sheet and the coaches read once any entry is flagged; every unflagged habit is retained and tracked, not scored. Set by `scripts/apply_habit_core_flags.py` (owner-run); read via `health/core_habits.py`; drift-checked by `scripts/check_habit_registry_drift.py` Optional per-entry `core_alias` (string, #6090): the charter's neutral public id for this entry's `core` id when the charter entry is marked `id_alias` — the private mapping: `health.core_habits.resolve_spec` grades and keys the habit by `core` (the stored id), so `core_status` / `component_details` keep their keys; written by `scripts/apply_habit_core_flags.py --alias` (owner-run, dry-run first) |
| `weight_loss_phases` | list | Phase objects with start_lbs, end_lbs, weekly_target_lbs |
| `demo_mode_rules` | object | Rules for demo/share sanitization (see below) |
| `source_of_truth` | object | Per-domain SOT overrides (see below) |

---

### Source-of-Truth block (inside profile)

The `source_of_truth` field overrides the default authoritative source per domain. If absent, the MCP server falls back to hardcoded defaults.

```json
{
  "cardio":              "strava",
  "strength":            "hevy",
  "physiology":          "whoop",
  "nutrition":            "macrofactor",
  "sleep":               "eightsleep",
  "body":                "withings",
  "steps":               "apple_health",
  "tasks":               "todoist",
  "habits":              "habitify",
  "stress":              "garmin",
  "body_battery":        "garmin",
  "gait":                "apple_health",
  "energy_expenditure":  "apple_health",
  "cgm":                 "apple_health",
  "caffeine":             "apple_health",
  "supplements":          "supplements",
  "weather":              "weather",
  "state_of_mind":        "state_of_mind",
  "journal":              "notion"
}
```

Change one field here (e.g. `"cardio": "garmin"`) to switch source ownership without any code changes.

---

### Demo Mode Rules (inside profile)

The `demo_mode_rules` field controls how the daily brief is sanitized when invoked with `{"demo_mode": true}`. Update in DynamoDB without redeployment.

```json
{
  "redact_patterns": ["<blocked keyword>", "<blocked keyword>", "alcohol", "bourbon"],
  "replace_values": {
    "weight_lbs": "•••",
    "calories": "•,•••",
    "protein": "•••"
  },
  "hide_sections": ["journal_pulse", "journal_coach", "weight_phase"],
  "subject_prefix": "[DEMO]"
}
```

**Available sections for `hide_sections`:** scorecard, readiness, training, nutrition, habits, cgm, weight_phase, guidance, journal_pulse, journal_coach, bod

---

## Travel Partition (v2.40.0)

**pk:** `USER#matthew#SOURCE#travel`
**sk:** `TRIP#<slug>_<start_date>` (e.g. `TRIP#london_2026-03-15`)

Written by `log_travel` MCP tool. Read by anomaly detector and daily brief for travel-aware behavior.

| Field | Type | Description |
|-------|------|-------------|
| `slug` | string | URL-safe city name (e.g. "london", "new_york") |
| `destination_city` | string | City name |
| `destination_country` | string | Country name |
| `destination_timezone` | string | IANA timezone (e.g. "Europe/London") |
| `home_timezone` | string | Always "America/Los_Angeles" |
| `tz_offset_hours` | number | Dest offset - home offset (e.g. +8 for London from Seattle) |
| `direction` | string | `eastbound` / `westbound` / `same_zone` |
| `start_date` | string | YYYY-MM-DD trip start |
| `end_date` | string | YYYY-MM-DD trip end (null if active) |
| `purpose` | string | `personal` / `work` / `family` / `vacation` |
| `status` | string | `active` / `completed` |
| `notes` | string | Free text |
| `created_at` | string | ISO timestamp |
| `updated_at` | string | ISO timestamp |

Integration points:
- **Anomaly detector v2.1.0:** Checks travel partition before alerting. If traveling, records anomalies but suppresses alert email with `severity: travel_suppressed`.
- **Daily Brief v2.5.0:** Shows travel banner with Huberman jet lag protocol when active trip detected.
- **Jet Lag Recovery tool:** Compares pre-trip baseline to post-return recovery curve.

---

## Anomalies Partition

**pk:** `USER#matthew#SOURCE#anomalies`
**sk:** `DATE#YYYY-MM-DD`

Written daily by `anomaly-detector` Lambda at 8:05am PT. The daily brief reads this record to decide whether to inject an anomaly section.

| Field | Type | Description |
|-------|------|-------------|
| `date` | string | YYYY-MM-DD |
| `anomalous_metrics` | list | List of flagged metric objects (see below) |
| `source_count` | number | Number of distinct sources with anomalies |
| `alert_sent` | boolean | Whether an alert email was sent |
| `hypothesis` | string | Haiku-generated root cause hypothesis (empty if no alert) |
| `severity` | string | `none` / `moderate` / `high` / `travel_suppressed` |
| `travel_mode` | boolean | True if date fell within an active trip (v2.1.0) |
| `travel_destination` | string | Destination city if traveling (v2.1.0) |
| `updated_at` | string | ISO timestamp of last write |

Each item in `anomalous_metrics`:
```json
{
  "source": "whoop",
  "field": "hrv",
  "label": "HRV",
  "yesterday_val": 38.5,
  "baseline_mean": 61.2,
  "baseline_sd": 8.4,
  "z_score": -2.70,
  "direction": "low",
  "pct_from_mean": -37.1
}
```

Alert logic: `severity = moderate/high` only when `source_count >= 2`. Single-source anomalies are recorded but do not trigger an alert email.

---

## Insights Partition

**pk:** `USER#matthew#SOURCE#insights`  
**sk:** `INSIGHT#<ISO-timestamp>` (e.g. `INSIGHT#2026-02-23T09:15:00`)

One item per saved insight. Written by `save_insight` MCP tool; updated by `update_insight_outcome`.

| Field | Type | Description |
|-------|------|-------------|
| `insight_id` | string | ISO timestamp (same as SK suffix) — used to reference the insight |
| `text` | string | Full insight text |
| `date_saved` | string | YYYY-MM-DD date saved |
| `source` | string | `chat` (default) or `email` |
| `status` | string | `open` / `acted` / `resolved` |
| `outcome_notes` | string | What happened when acted on (empty until updated) |
| `tags` | list | Optional string tags e.g. `["sleep", "caffeine"]` |
| `date_updated` | string | YYYY-MM-DD of last status update (added by `update_insight_outcome`) |

Stale flag: insights with `status=open` and `days_open >= 7` are flagged by `get_insights`. Weekly digest surfaces these as an "Open Insights" amber section (live since v3.5.0). The 7-day threshold was tightened from the original 14-day plan.

---

## Day Grade Partition

**pk:** `USER#matthew#SOURCE#day_grade`  
**sk:** `DATE#YYYY-MM-DD`

One item per day. Written by the Daily Brief Lambda after computing the weighted day grade, or by `retrocompute_day_grades.py` for historical backfill.

**Coverage:** 948 records (2023-07-23 → present). 947 retrocomputed + daily brief going forward.

| Field | Type | Description |
|-------|------|-------------|
| `date` | string | YYYY-MM-DD |
| `total_score` | number | Weighted composite 0-100 |
| `letter_grade` | string | A+ through F |
| `algorithm_version` | string | Current: "1.1" (v2.22.1 fixes: journal=None when no entries, hydration <118ml = not tracked) |
| `weights_snapshot` | object | Copy of day_grade_weights used for this computation |
| `computed_at` | string | ISO timestamp |
| `source` | string | "retrocompute" for backfilled records; absent for daily-brief-computed records |
| `component_sleep_quality` | number | 0-100 (or absent if no data) |
| `component_recovery` | number | 0-100 |
| `component_nutrition` | number | 0-100 |
| `component_movement` | number | 0-100 |
| `component_habits_mvp` | number | 0-100 |
| `component_hydration` | number | 0-100 |
| `component_journal` | number | 0-100 |
| `component_glucose` | number | 0-100 |
| `public` | map | **The PUBLIC variant** (owner ruling 2026-11-05, `lambdas/health/day_grade_public.py`, method `day-grade-public-v1`): `total_score`, `letter_grade`, `component_scores` (no `journal`; on a tier-weighted day no `habits_mvp`), `weights` (renormalised, no `journal`), `public_method_version`, `effective_from` (2026-09-06), `origin` (`live` \| `recomputed`), `computed_at`, optional `notes`. Written BESIDE the method-1 fields above, never over them — by `daily_metrics_compute_lambda.store_day_grade` live, by `scripts/backfill_public_variant.py --apply` for history. Every public reader reads it through `day_grade_public.public_grade` and gets nothing when it is absent (fail closed); MCP/emails keep the method-1 fields |

Retrocompute: Weight changes → instant recompute from stored components. Component formula changes → recompute from raw source data using `retrocompute_day_grades.py --write --force`.

---

## Habit Scores Partition (v2.47.0)

**pk:** `USER#matthew#SOURCE#habit_scores`  
**sk:** `DATE#YYYY-MM-DD`

One item per day. Written by the Daily Brief Lambda (v2.47.0+) after computing tier-weighted habit scores. Derived data — not raw ingested. Enables historical trending without recomputing from raw Habitify data.

| Field | Type | Description |
|-------|------|-------------|
| `date` | string | YYYY-MM-DD |
| `tier0_done` | number | Count of completed Tier 0 habits |
| `tier0_total` | number | Total applicable Tier 0 habits for this day |
| `tier0_pct` | number | Tier 0 completion percentage (0.0–1.0) |
| `tier1_done` | number | Count of completed Tier 1 habits |
| `tier1_total` | number | Total applicable Tier 1 habits |
| `tier1_pct` | number | Tier 1 completion percentage |
| `vices_held` | number | Count of vices successfully avoided |
| `vices_total` | number | Total tracked vices |
| `vice_streaks` | map | Per-vice streak snapshot: `{"No Alcohol": 14, "<blocked habit>": 7, ...}` |
| `synergy_groups` | map | Per-group completion %: `{"Sleep Stack": 0.8, "Morning Routine": 1.0, ...}` |
| `missed_tier0` | list | Names of missed Tier 0 habits (for pattern detection) |
| `composite_score` | number | Tier-weighted composite score (T0=3x, T1=1x, T2=0.5x); once the core-12 set is armed (#5124), the share of the day's KNOWN core habits done (0–100) |
| `scoring_method` | string | `tier_weighted_v1` — marks transition from binary scoring; `core_set_v1` once the core-12 calculation set is armed (#5124: any registry entry carries a `core` flag) |
| `core_done` / `core_known` / `core_total` | number | #5124, armed days only: core habits done, known (done + missed) and in the set (charter `habits.core`, `health.core_habits`) |
| `core_pct` | number | #5124: `core_done / core_known` (0.0–1.0); absent when no core habit was known — the character sheet's mind habit compliance reads it on a `core_set_v1` day |
| `core_status` | map | #5124: `{core_id: "done" \| "missed" \| "unknown"}` — ids, never habit names |
| `missed_core` | list | #5124: the missed core habits' charter labels |
| `core_charter_version` | string | #5124: the charter version the core set was read from |

Queried by MCP tools: `get_habit_tier_report`, `get_vice_streak_history`.

---

## Character Sheet Partition (v1.1.0)

**pk:** `USER#matthew#SOURCE#character_sheet`
**sk:** `DATE#YYYY-MM-DD`

One item per day. Computed by the backfill script initially, then by the Daily Brief Lambda (Phase 2). Contains the full character state: overall level, all 7 pillar scores, XP, tier info, cross-pillar effects, and level events. Sequential dependency — each day's computation requires the previous day's state for streak tracking and level transitions. Engine v1.1.0 adds confidence scoring, XP decay, progressive difficulty, and per-pillar EMA smoothing. Engine v1.2.0 (ADR-104) adds behavioral-absence semantics (an unlogged behavior scores 0, a missing sensor reading stays neutral), the coverage gate (thin-data days can't move levels), the raw-day gate on level-ups, graduated step bands, and per-pillar drivers provenance. Engine v1.3.0 (#913/#919) adds the deterministic `character_mood`, visible XP debt (the below-zero bleed, no longer hidden by a 0-floor), engagement-driven neglect atrophy, and the up-gate scale fix (`round(raw_score) >= target_level`) — mechanics in `docs/engines/CHARACTER.md`. Engine v1.10.0 (#6293 amendment) retires the debt, the decay and the atrophy (the fields stay, always 0 / `null`), stores an uninstrumented pillar (Relationships) as its reason with no number and lists it in `uninstrumented_pillars`, and scores only the T0/T1 habits 0 when absent.

| Field | Type | Description |
|-------|------|-------------|
| `date` | string | YYYY-MM-DD |
| `character_level` | number | Overall weighted level (1-100), uses `math.floor()` of weighted pillar average |
| `character_tier` | string | Current tier name: Foundation / Momentum / Discipline / Mastery / Elite |
| `character_tier_emoji` | string | Tier emoji |
| `character_xp` | number | Cumulative total XP across all pillars |
| `character_xp_debt` | number | v1.3.0 (#919): summed per-pillar `xp_debt`. Retired by #6293 (engine v1.10.0): always 0 — XP never falls |
| `character_mood` | string | v1.3.0 (#919): deterministic mood, `thriving` \| `steady` \| `fading` \| `dormant` — pure code (ADR-105), never narrated into existence |
| `character_mood_inputs` | map | v1.3.0 (#919): the inputs the mood verdict was derived from (presence class, 7d composite trend) — ADR-104 provenance |
| `neglect_decay` | map \| null | v1.3.0 (#919): today's engagement-atrophy state (gap days, multiplier); `null` when engaged or on a planned pause. Retired by #6293 (engine v1.10.0): always `null`. |
| `min_confidence` | number | Lowest pillar confidence (0.0–1.0). v1.1.0+ |
| `avg_confidence` | number | Average pillar confidence (0.0–1.0). v1.1.0+ |
| `active_effects` | list | Active cross-pillar effects (e.g., Sleep Drag, Training Boost) |
| `level_events` | list | Events that occurred this day (level_up, level_down, tier_up, tier_down) |
| `engine_version` | string | Version of character_engine.py that computed this record |
| `computed_at` | string | ISO timestamp of computation |
| `pillar_sleep` | map | Sleep pillar: raw_score, level_score, level, tier, xp_total, xp_delta, streak_above, streak_below, components |
| `pillar_movement` | map | Movement pillar (same structure) |
| `pillar_nutrition` | map | Nutrition pillar (same structure) |
| `pillar_metabolic` | map | Metabolic Health pillar (same structure) |
| `pillar_mind` | map | Mind pillar (same structure) |
| `pillar_relationships` | map | Relationships pillar (same structure) |
| `pillar_consistency` | map | Consistency meta-pillar (same structure) |
| `public` | map | **The PUBLIC variant** (owner ruling 2026-11-05, `lambdas/health/character_public.py`, method `character-public-v1`): the same record shape (`character_level`, `character_xp`, `character_mood`, `active_effects`, `level_events`, every `pillar_*`) computed by the same engine over PUBLIC inputs only, chained from the previous record's `public` (its own EMA/XP/streak/level state), plus `public_method_version`, `effective_from` (2026-09-06), `method_history`, `origin` (`live` \| `recomputed`), `computed_at`. Sleep/Movement/Nutrition/Metabolic carry method 1's raw score + components verbatim; Mind holds every non-public component out of sum and coverage; Relationships has no reading. Written beside the method-1 fields, never over them; absent when the chain it needs has no public variant (the live compute then fails closed). Every public reader reads it through `character_privacy.public_sheet` — never the method-1 fields, which stay the owner's (MCP, emails, coaches) |
| `habit_scores_status` | string | Owner rulings 2026-11-06 (the computation-order defect): the readiness of the day's `habit_scores` at compute time (`character_public.habit_scores_readiness`): `ready`, or `missing` / `wrong_day` / `before_day_closed` / `habitify_behind` / `unverified`. Absent on records written before the fix |

**Pillar sub-fields (each `pillar_*` map):**

| Field | Type | Description |
|-------|------|-------------|
| `raw_score` | number | Today's unsmoothed score (0-100) |
| `level_score` | number | EMA-smoothed score after cross-pillar effects |
| `level` | number | Discrete level (1-100), changes subject to progressive streak rules |
| `tier` | string | Pillar tier name |
| `tier_emoji` | string | Tier emoji |
| `xp_total` | number | Cumulative XP for this pillar (decays daily by `daily_xp_decay`); v1.3.0: the positive part only — the below-zero remainder goes to `xp_debt`. #6293 (engine v1.10.0): never falls — no daily decay; a measured day credits the positive part of its band. |
| `xp_delta` | number | Net XP change today (earned − decay) |
| `xp_debt` | number | v1.3.0 (#919): the hole dug below zero, capped at `leveling.xp_debt_cap` (100 = one level's worth) — good days pay debt before XP grows. Retired by #6293 (engine v1.10.0): always 0; a stored debt is forgiven. |
| `xp_earned` | number | Raw XP earned today before decay. v1.1.0+ |
| `xp_buffer` | number | XP within current level (0 to xp_per_level). Protects against level-down. v1.1.0+ |
| `confidence` | number | Data completeness confidence (0.0–1.0). v1.1.0+ |
| `data_coverage` | number | Ratio of available to max component weight (0.0–1.0). v1.1.0+ |
| `streak_above` | number | Consecutive days target_level > current_level |
| `streak_below` | number | Consecutive days target_level < current_level |
| `coverage_hold` | bool | ADR-104 (v1.2.0+): day was below `level_change_min_coverage` — no leveling signal, levels frozen both directions |
| `absent_behaviors` | list | ADR-104 (v1.2.0+): behavioral components with no data this day (scored 0 at full weight — "didn't happen") |
| `drivers` | map | ADR-104 (v1.2.0+): engine-computed provenance `{top, dragging, absent, no_data}` (component-name lists) — feeds the page's per-pillar "why" line |
| `neglect_decay` | map \| null | v1.3.0 (#919): this pillar's atrophy state when the engagement gap decayed its level score (`0.98^(gap−3)` after 3 dark days on behavioral-heavy pillars, floored at raw — config `leveling.neglect_decay`); `null` when not decaying Retired by #6293 (engine v1.10.0): always `null`. |
| `components` | map | Per-component scores: `{"component_name": {"score": N, "weight": W[, "absent": true]}, "_confidence": N, "_data_coverage": N, "_absent_behaviors": [...]}` |

Config: `s3://matthew-life-platform/config/character_sheet.json`  
Queried by MCP tools: `get_character_sheet`, `get_pillar_detail`, `get_level_history`.

---

## Character Progression Receipt Partition (#1373)

**pk:** `USER#matthew#SOURCE#character_receipt`
**sk:** `DATE#YYYY-MM-DD`

One item per character-sheet compute day — the audit-grade receipt for that day's XP/level changes, written by `compute/character_sheet_lambda.py::write_progression_receipt` immediately after the sheet stores (engine ≥ v1.7.0 captures the transitions at fire time; `store_character_sheet` strips the capture from the sheet item, so this partition is its only home). Built/replayed by the shared module `lambdas/health/progression_receipts.py`; served read-only by `/api/character_receipt` for the `/data/character/` drill-down. Sick-day freezes and pre-#1373 history have **no** receipt — one is never fabricated for a change with no recorded inputs (ADR-104). Numbers are stored at **full float precision** (no rounding) so a replay from the stored item feeds the engine bit-identical inputs and the digest is reproducible. Phase taxonomy: `experiment_scoped` (follows `character_sheet` — tagged + tombstoned + cycle-stamped at restart).

| Field | Type | Description |
|-------|------|-------------|
| `date` | string | YYYY-MM-DD of the sheet day this receipt audits |
| `engine_version` | string | `character_engine.ENGINE_VERSION` that produced the transitions (the formula version) |
| `receipt_schema_version` | number | Receipt layout version (1) |
| `config_hash` | string | sha256 of the canonical-JSON S3 engine config in force at compute time |
| `input_rows` | list | Contributing input-row **keys**, never copies: `{pk, sks:[...]}` groups for every DDB row that fed `assemble_data` (+ the 21-day EMA sheet window + credited challenges + the food-delivery streak row when its modifier applied), plus `{derived, values}` entries for key-less day-list projections (hevy/reading). Only rows actually fetched appear |
| `transitions` | map | `{day_number, pillars: {<pillar>: {inputs, outputs}}, headline: {inputs, outputs}}` — per-pillar: `inputs` = previous state (level/tier/streaks/xp_total/xp_debt/xp_buffer), `level_score` (post-modifier EMA), `unadjusted_level_score`, `raw_score`, `raw_score_unblended`, `data_coverage`, `presence_dark`, `not_instrumented`, `bonus_xp`; `outputs` = level/tier/streaks/coverage_hold/xp_earned/xp_delta/xp_total/xp_debt/xp_buffer + filtered `events`. Headline: `prev_character_level` → `character_level` + character-level events |
| `digest` | string | sha256 over the canonical JSON of (date, engine_version, receipt_schema_version, config_hash, input_rows, transitions) — the deterministic replay digest |
| `replay_verified` | bool | Write-time self-verify verdict (replay under the same config must reproduce the digest; `false` = nondeterminism, also emitted as the `ReceiptReplayMismatch` EMF metric in `LifePlatform/Character`) |
| `computed_at`, `run_id`, `phase` | — | Standard compute provenance via `tag_record` |
| `public` | map | The PUBLIC variant's own receipt (owner ruling 2026-11-05): the same fields over the public variant's transitions, digested and self-replayed against the public config (`character_public.public_config`), input rows restricted to public sources, plus `public_method_version`. The ONLY receipt `/api/character_receipt` serves (absent → `available: false`) |

Drift alarm: `qa_smoke_lambda.check_receipt_replay` replays the last 7 receipts nightly against the live engine + config — a mismatch with an **unchanged** config hash + engine version reds the QA report (real drift); config/engine changes since a receipt read as a labeled warning (`config_drift` / `engine_drift`), never silently re-rendered.

---

## Computed Metrics Partition (v2.82.0 / IC MAINT)

**pk:** `USER#matthew#SOURCE#computed_metrics`  
**sk:** `DATE#YYYY-MM-DD`

Pre-computed daily metrics written by `daily-metrics-compute` Lambda at 9:40 AM PT (before Daily Brief). The Daily Brief reads this partition first with inline fallback to raw source computation if absent.

| Field | Type | Description |
|-------|------|-------------|
| `date` | string | YYYY-MM-DD |
| `day_grade_total` | number | Weighted composite day grade (0-100) |
| `day_grade_letter` | string | A+ through F |
| `readiness_score` | number | 0-100 composite readiness |
| `readiness_level` | string | GREEN / YELLOW / RED |
| `hrv_7d_avg` | number | 7-day HRV rolling average (ms) |
| `hrv_7d_n` / `hrv_30d_n` | number | Readings behind each HRV average (#4999 — after the HR regime-marker cut and AF-day exclusion) |
| `hrv_7d_basis` / `hrv_30d_basis` | map | The HRV baseline's window: `since`, `through`, `n`, `excluded_days_n` (a count only), and `truncated_at_marker` / `requested_start` when an HR regime marker cut it (`lambdas/health/hr_regime.py`, #4999) |
| `readiness_state` | string | `re-baselining` on a date inside an HR regime marker's window (no score, colour `gray`); absent otherwise (#4999) |
| `hrv_trend` | string | improving / stable / declining |
| `weight_7d_avg` | number | 7-day weight rolling average (lbs) |
| `tsb` | number | Training Stress Balance (ATL-CTL) |
| `atl` | number | Acute Training Load (7-day) |
| `ctl` | number | Chronic Training Load (42-day) |
| `zone2_minutes_7d` | number | Zone 2 minutes in rolling 7 days |
| `consecutive_logging_days` | number | Streak of days with nutrition logged |
| `habit_streak_t0` | number | Consecutive days all Tier 0 habits completed |
| `computed_at` | string | ISO timestamp of computation |
| `computed_lag_days` | number | Pacific days between the row's `date` and the day it was written (#4637). `1` = the scheduled morning-after run; `>= 2` = a late or back-filled recompute (`event["date"]`). Written on scored and sick-day rows alike; absent on rows written before #4637. Trailing windows are anchored on `date + 1` regardless of this value. |

---

## Weekly Correlations Partition (R8-LT9, v3.7.20)

**pk:** `USER#matthew#SOURCE#weekly_correlations`  
**sk:** `WEEK#<iso_week>` (e.g. `WEEK#2026-W11`)

Pearson correlations between 20 key metric pairs computed weekly over a 90-day rolling window. Written by `weekly-correlation-compute` Lambda every Sunday at 11:30 AM PT. MCP tools can read this for instant correlation lookups without recomputing from raw sources.

| Field | Type | Description |
|-------|------|-------------|
| `week` | string | ISO week key (e.g. `2026-W11`) |
| `start_date` | string | Window start YYYY-MM-DD |
| `end_date` | string | Window end YYYY-MM-DD |
| `lookback_days` | number | Lookback window (default: 90) |
| `metric_methods` | map | Owner rulings 2026-11-05/06: the versioned method behind each derived metric — `day_grade` (`day-grade-public-v1`, the day_grade record's public variant) and `habit_pct` (`habit-pct-public-v1`, public habits only, `lambdas/health/habit_pct_public.py`) |
| `n_pairs` | number | Number of correlation pairs computed |
| `correlations` | map | Per-pair results (see below) |
| `computed_at` | string | ISO timestamp |
| `series_amendments` | list | Dated changes of a metric's definition (ADR-105, #5398): `training_mins` is the summed Strava activity times before `effective_from` and THE session count's minutes (a gym visit once) from it. Each entry: `amendment_id`, `effective_from`, `metrics`, `pairs`, `issue`, `change`. A window spanning the date mixes the two definitions |

**`correlations` sub-fields** (per pair, e.g. `correlations.hrv_vs_recovery`):

| Sub-field | Type | Description |
|-----------|------|-------------|
| `metric_a` | string | First metric name |
| `metric_b` | string | Second metric name |
| `pearson_r` | number | Pearson r (−1 to 1), null if <10 paired days |
| `r_squared` | number | r² (explained variance) |
| `n_days` | number | Paired data points used |
| `n_eff` | number | Autocorrelation-corrected effective n (AR(1)/Bartlett, stats_core #529); the p-value is computed on this, not `n_days` |
| `ci95_low` / `ci95_high` | number | Moving-block-bootstrap 95% CI on r (preserves day-to-day memory); null if <5 pairs |
| `p_value` | number | Two-tailed p on `n_eff` (anticonservative raw-n p replaced 2026-07-04) |
| `p_value_fdr` | number | Benjamini-Hochberg adjusted p across all pairs (R13-F15) |
| `fdr_significant` | bool | `p_value_fdr <= 0.05` |
| `interpretation` | string | strong/moderate/weak/negligible/insufficient_data |
| `direction` | string | positive/negative/null |

**Pairs computed:** hrv↔recovery, sleep_duration↔recovery, sleep_score↔recovery, hrv↔sleep_score, rhr↔recovery, tsb↔recovery, strain↔hrv, training_load↔hrv, training_mins↔recovery, protein↔recovery, calories↔hrv, carbs↔hrv, steps↔recovery, steps↔hrv, steps↔sleep, habit_pct↔day_grade, habit_pct↔recovery, tier0_streak↔day_grade, calories↔day_grade, readiness↔day_grade.

**Durability:** Retained indefinitely. One record per ISO week.

---

## Reading / Mind Partition (ADR-097, 2026-06-29)

The reading (Mind pillar) domain — a new source-of-truth domain on the shared table, using **top-level pks** (`BOOK#`, `READING#`), NOT the `USER#…#SOURCE#` convention. Written by the reading data layer (`lambdas/reading/`); the cover-pipeline Lambda (`reading-cover-pipeline`) caches covers. All reading records are taxonomy class **`CROSS_PHASE`** (durable identity data — never wiped or phase-filtered on an experiment reset). Two GSIs serve the access patterns (ADR-097).

**Public/private (spec §10, enforced server-side via `reading_visibility.project_public`):** PRIVATE fields — `retentionScore`, `lastProbeAt`, all `RECALL#` records, session `moodSnapshot`/`location`, recommendation `inputsSnapshot`, and profile calibration internals (`tasteHypothesis`/`ratchetPosition`/`seasonBias`/`trustLadderMode`) — are never serveable from a public endpoint.

| pk | sk | Entity | Notes |
|----|----|--------|-------|
| `BOOK#<bookId>` | `META` | catalog (shared facts) | `title, author, isbn13, olid, pageCount, format, domainTags[], themes[], era, difficulty{length,density,prose,structure,composite}, coverS3Key, coverSource, source, enrichedAt`. `bookId` = 16-char hash of ISBN-13/OLID, else slug(title+author). |
| `READING#<bookId>` | `STATE` | his relationship (state machine) | `status` (want\|reading\|finished\|abandoned), `startedAt/finishedAt/abandonedAt`, `abandonReason` (required on abandon), `currentPage, rating, curriculumPhaseAtStart`; **PRIVATE:** `retentionScore`, `lastProbeAt`. Carries **GSI2** (`READING_STATUS#<status>` / `<iso>`). |
| `READING#<bookId>` | `SESSION#<iso-ts>` | input event | `date, minutes, pages`; **PRIVATE:** `location, moodSnapshot`. Carries **GSI2** (`READING_SESSION` / `<date>`). |
| `READING#<bookId>` | `NOTE#<noteId>` | highlight\|reflection\|synthesis | `type, text, createdAt, public` (bool — only `public:true` is ever projected). |
| `READING#<bookId>` | `RECALL#<promptId>` | spaced retrieval (**PRIVATE, whole entity**) | `prompt, intervalIndex, nextDue, performanceHistory[]`. Carries **GSI1** (`RECALL_DUE` / `<nextDue>`) **only while due** (sparse). |
| `READING#REC` | `REC#<iso-ts>` | recommendation audit / track record | `bookId, reasonString, confidence, prediction{…}, status, resolvedOutcome, resolvedAt`; **PRIVATE:** `inputsSnapshot`. |
| `READING#PROFILE` | `CURRENT` | calibration state (one item) | `wheelDistribution` (public); **PRIVATE:** `tasteHypothesis, ratchetPosition, seasonBias, trustLadderMode`. |
| `READING#IDEA#<ideaId>` | `META` / `EDGE#<otherId>` | Constellation node / edge (Phase E) | nodes `{label, sourceBookIds[], recency}`; edges `{weight, rationale}`. |

**GSIs (ADR-097, additive):**
- **GSI1** (sparse recall-due): `GSI1PK="RECALL_DUE"`, `GSI1SK=<nextDue iso>`. Only active `RECALL#` prompts project. Sweep: `query GSI1 where GSI1SK <= now`.
- **GSI2** (state/time): `GSI2PK="READING_STATUS#<status>"` | `"READING_SESSION"`, `GSI2SK=<iso>`. Serves current-reading, queue, and history-by-date.

**Durability:** `CROSS_PHASE` — a person's library and reading history persist across experiment resets. Forever retention.

---

## What-Changed Partition (SS-08, 2026-06-30)

**pk:** `USER#matthew#SOURCE#what_changed`
**sk:** `SNAPSHOT#current` (the served record) · `STATE#first_seen` (the first-seen ledger)

Monthly "what changed" — real trailing-30d-vs-prior-30d deltas + correlations newly FDR-significant in the last 30 days, so a flat day still shows monthly motion. Written (non-fatal) by `weekly-correlation-compute` each run, piggybacking the series + correlations it already computes (no new queries/lambda). Served read-only at `/api/what_changed`; rendered in the `/now` cockpit "Month" scope. `EXPERIMENT_SCOPED` (wiped + cycle-stamped on reset, ADR-077).

**`SNAPSHOT#current` fields:**

| Field | Type | Description |
|-------|------|-------------|
| `week` | string | ISO week key |
| `window_start` / `window_end` | string | Trailing-30d window (YYYY-MM-DD) |
| `deltas` | list | Per-metric 30d-vs-prior averages — emitted only when both halves have ≥10 real days (never zero-filled); each: `{metric,label,unit,this_month_avg,prior_month_avg,delta,pct,direction,n_this,n_prior}` |
| `newly_unlocked` | list | Correlations first FDR-significant in the last 30 days; each: `{label,metric_a,metric_b,r,n,direction,interpretation,first_seen}` |
| `honest_null` | bool | True when nothing moved (deltas + newly_unlocked both empty) → a calm "steady month" |
| `computed_at` | string | ISO timestamp |

**`STATE#first_seen` fields:** `first_sig` (map of `correlation_label → ISO date first FDR-significant`; a pair is stamped once and never re-stamped, so a flickering pair is never re-announced) · `updated_at`.

**Durability:** A single current snapshot + the cumulative ledger (overwritten each run). EXPERIMENT_SCOPED.

---

## ~~Composite Scores Partition~~ (Removed v3.7.28 — ADR-025)

**Status: REMOVED.** This partition (`USER#matthew#SOURCE#composite_scores`) was consolidated into `computed_metrics` in v3.7.28 (CLEANUP-1 per ADR-025). No new data is written here. All fields previously in this partition now live in the `computed_metrics` partition. Existing historical records remain in DynamoDB but are not read by any Lambda or MCP tool.

**Migration:** `daily-metrics-compute` writes all composite fields directly to `computed_metrics`. MCP tools use `computed_metrics` for all lookups.

---

## Platform Memory Partition (IC-1, v2.86.0; taxonomy codified #1482)

**pk:** `USER#matthew#SOURCE#platform_memory`  
**sk:** `MEMORY#<category>#<date>#<content-hash10>` for every MCP write since #4171 (e.g. `MEMORY#training#2026-09-25#3f9a1c07be`) — **one row per note**; `MEMORY#<category>#<date>` (e.g. `MEMORY#failure_patterns#2026-03-09`) is the legacy one-row-per-category-day key that the compute Lambdas still write and every pre-#4171 row carries. Readers range/prefix on `MEMORY#<category>#<date…>`, so both forms are served together.

**Writes are additive (#4171, 2026-09-26 — P2 data loss).** The old key was one row per category per day with overwrite as the default, so approving a queued training note erased the injury note written 60 s earlier on `MEMORY#training#2026-09-25`. Now `write_platform_memory` puts every note on its own content-keyed row under `attribute_not_exists(sk)` (an identical replay converges — `mcp/idempotency.py` class CONTENT_KEY), and the **only** overwrite path is `replace_key=<exact sk>` under `attribute_exists(sk)` (an absent key is refused, never inserted). `delete_platform_memory` names a per-note row by `key=<exact sk>`. `read_platform_memory` returns each record's `sk` and sorts same-day rows newest-stored first.

**Delete is a SOFT delete (#4355, 2026-09-27).** The MCP role has no `dynamodb:DeleteItem` for this partition (checked live — `AccessDeniedException`), so `delete_platform_memory` runs a conditional `UpdateItem` tombstone instead — `deleted_at` (ISO instant) + `deleted_reason`, set once, never restamped (`attribute_exists(sk) AND attribute_not_exists(deleted_at)`). The row survives in DDB; every reader (`read_platform_memory`, `list_memory_categories`, the coach prompt's `select_conversation_memories`, and the compute readers of `fetch_memory_records`/`_load_intention_history`/`load_plate_history`) skips it from that instant on. This is a DIFFERENT flag from the experiment-restart `tombstone=true` (`experiment.phase_filter.singleton_visible`) — the two must not be conflated, or `restart_rollback.py --full-unwind` would resurrect a note Matthew asked deleted.

Structured key-value memory store for compounding intelligence — computed records (insight/digest/hypothesis Lambdas write directly) **plus, since #1482, conversation-derived records** written from chat via the MCP `write_platform_memory` tool (epic #1476: conversation as the fourth ingestion channel).

**The category taxonomy is CODE, not this table** — `lambdas/ai/platform_memory.py::MEMORY_CATEGORIES` is the canonical registry (the MCP write tool rejects unregistered categories; `phase_taxonomy.py`'s durable/scoped split must agree with each category's `durable` flag — both are test-enforced). The table below is the human-readable mirror:

| Category | Channels | Injection window | Privacy tier | Phase class | Purpose |
|----------|----------|-----------------|--------------|-------------|---------|
| `life_context` | conversation | 365d | coach_context | cross_phase | Durable life events/situation shared in chat (travel, work stress, family) |
| `constraints_preferences` | conversation | 730d | coach_context | cross_phase | Standing constraints + preferences (equipment, injuries, food dislikes, framing) |
| `training` | conversation | 730d | coach_context | cross_phase | Standing training constraints (the RDL gate, a toe flag, a back flag, #4077) — `plan_next_session` stage 1 reads it as `standing_constraints_from_chat`, distinct from `constraints_preferences` so it stays a single-domain, narrow read |
| `personal_record` | conversation (**queue-only**) | 365d; **none when `event_date` is set** | **private** (per-item opt-in to coach_context; never public_ok) | cross_phase | Reviewed personal record from chat with provenance (#6287) — see below |
| `coaching_calibration` | conversation, computed | 365d | coach_context | experiment_scoped | How to coach Matthew — computed response patterns + explicit chat asks |
| `failure_patterns` | conversation, computed | 180d | coach_context | experiment_scoped | Conditions preceding low days (computed attribution + chat-narrated failure modes) |
| `what_worked` | conversation, computed | 365d | coach_context | experiment_scoped | Episodic wins (issue alias: `episodic_wins`) |
| `weekly_plate` | computed | 60d | coach_context | experiment_scoped | Plate history for anti-repeat (nutrition domain only) |
| `personal_curves` | computed | 365d | coach_context | experiment_scoped | Personal response curves (IC-10) |
| `journey_milestone` | computed | 365d | public_ok | experiment_scoped | Milestones with biological significance (IC-6) |
| `insight` | computed | 90d | coach_context | experiment_scoped | Ad-hoc structured insights |
| `experiment_result` | computed | 365d | public_ok | experiment_scoped | Concluded experiment outcomes |
| `intention_tracking` | computed | 30d | coach_context | experiment_scoped | Stated intentions vs. outcomes (IC-8) |
| `hypothesis_monitoring` | computed | 60d | coach_context | experiment_scoped | Hypothesis-engine monitoring block (IC-16) |
| `baseline_snapshot` | computed | — | coach_context | cross_phase | Day-1 baseline capture |
| `re_entry`, `cycle_marker`, `cycle` | computed | — | private | cross_phase | Restart-tooling markers |

Aliases (normalized on MCP write/read): `failure_pattern` → `failure_patterns`, `episodic_wins` → `what_worked`.

**Privacy tiers** (per-category default; a per-record `privacy_tier` field may only *tighten* it): `public_ok` — a coach may cite it on public surfaces; `coach_context` — reaches coach prompts marked "(shared in confidence)", informs the read without its specifics being restated; `private` — never enters any generation prompt (MCP read only). #1483 will formalize the public-site side.

**Reviewed personal records (`personal_record`, #6287 — owner rulings 2026-11-26).** One category in this partition, not a second memory system. Rules, all code (`lambdas/ai/platform_memory.py`, `mcp/tools_memory.py`, `mcp/tools_pending_writes.py`):

- **Queue-only.** A direct `write_platform_memory(category="personal_record")` is refused and writes nothing. The row is written only inside `manage_pending_writes(action="approve")`, which sets `coach.pending_writes.approval_scope` (a context variable, not an argument) around its in-process call to the tool. Discarding a queued item writes nothing to this partition. `delete_platform_memory` tombstones a record as for every category.
- **Provenance fields** (validated at enqueue and again at the write):
  - `evidence_kind` (required) ∈ `owner_statement`, `confirmed_event`, `recollection`, `self_report`, `observed_pattern`, `ai_interpretation`, `competing_hypothesis`, `confirmed_insight`, `rejected_interpretation`.
  - `event_date` + `event_date_precision` ∈ `day` (`YYYY-MM-DD`), `month` (`YYYY-MM`), `season` (`YYYY-spring|summer|autumn|winter`, `fall`→`autumn`), `year` (`YYYY`), `unknown` (no date). A precision given with a date must match its shape; omitted, it is inferred.
  - `source_ref` — opaque string (e.g. a Notion page id), ≤200 chars, never fetched.
  - `owner_reviewed_at` (ISO instant of the approval) + `reviewed_via` (`manage_pending_writes:<pending_id>`) — **stamped by the approve path; a caller-supplied value is refused.**
  - `life_domains` (optional, #6294) — a list from the closed vocabulary `physical_capacity`, `behavioural_consistency`, `learning_and_experimentation`, `self_understanding`, `emotional_wellbeing`, `social_connection`, `meaning_and_fulfilment`, `confidence_and_agency`, `coping_and_flexibility` (= `platform_memory.LIFE_DOMAINS` = the keys of `health.development_profile.DOMAINS`). Which part of his life the record speaks to; a SEPARATE field from `domains` (coach ids). Allowed only when `evidence_kind` is `owner_statement`, `self_report`, `confirmed_event`, `recollection` or `confirmed_insight` — an interpretation, a competing hypothesis, a rejected interpretation or an observed pattern cannot be tagged. Set only through the approval queue like every other field; a row without it contributes to no self-report domain.
  - `life_direction` (optional, needs `life_domains`) ∈ `better`, `same`, `harder`, `unclear` — HIS reading of which way the record points. Read only by the owner-only `get_development_profile` (#6294), which needs at least 3 day-dated statements in each of two 90-day windows before it reads a direction; never rendered as the record's text, never in a coach prompt.
- **Tier.** `private` unless the queued item itself says `privacy_tier="coach_context"` (the category's `opt_in_tiers` — the only per-record loosening in the registry); `public_ok` is refused.
- **Injection.** Never when private. Never `ai_interpretation`, `competing_hypothesis` or `rejected_interpretation` (a rejected interpretation is kept so it is not re-proposed), and `observed_pattern` is not injected either until ruled otherwise. A row with no `owner_reviewed_at` is not injected. Injected lines carry their evidence kind and event date: `[<date> · personal_record · recollection, event 2019-summer] …`. A record with an `event_date` is exempt from the relevance window.
- `read_platform_memory` returns every provenance field.

**Coach prompt injection (#1482):** `platform_memory.platform_memory_block(coach_id)` renders the most recent conversation-channel records (`channel == "conversation"` only — honest provenance) that pass category/retention/privacy/domain filters into a bounded block (≤6 items, ≤1800 chars — ADR-063 budget) that `ai_calls._run_coach_v2_pipeline` injects into the daily-brief coach system prompt. The block sits above the few-shot block, so its numbers enter the ADR-104 fabrication allow-list — injected memories are valid grounding sources; the block's own rules require coaches to cite them as "you mentioned", never as measured data.

**Core fields (all memory records):**

| Field | Type | Description |
|-------|------|-------------|
| `category` | string | Canonical category (registry-validated on the MCP path) |
| `date` | string | YYYY-MM-DD date written |
| `summary` (or `text`/`note`) | string | Human-readable core — what the prompt block renders |
| `channel` | string | `conversation` (chat via MCP) or `computed` — stamped, not writer-supplied |
| `provenance` | string | `mcp` on the chat path; computed Lambdas write `written_by` instead |
| `privacy_tier` | string | Optional per-record tightening of the category default |
| `domains` | list | Optional bare coach ids the record is relevant to |
| `stored_at` / `written_at` | string | ISO timestamp |

---

## Insight Ledger Partition (IC-15, v2.87.0)

**pk:** `USER#matthew#SOURCE#insights`  
**sk:** `INSIGHT#<ISO-timestamp>` (e.g. `INSIGHT#2026-03-09T10:15:00`)

Universal write-on-generate: every email/digest Lambda appends a structured insight record after generation. Accumulates the raw material for all downstream IC compounding features.

| Field | Type | Description |
|-------|------|-------------|
| `insight_id` | string | ISO timestamp (SK suffix) |
| `text` | string | Full insight text |
| `date_saved` | string | YYYY-MM-DD |
| `source` | string | `chat` / `email` / `daily_brief` / `weekly_digest` / `chronicle` / etc. |
| `digest_type` | string | Lambda that generated this insight |
| `pillars` | list | Affected pillars e.g. `["sleep", "movement"]` |
| `data_sources` | list | DDB sources referenced |
| `confidence` | string | `high` / `medium` / `low` |
| `actionable` | boolean | Whether the insight has an action item |
| `semantic_tags` | list | e.g. `["hrv", "recovery", "caffeine"]` |
| `generated_text_hash` | string | SHA256 hash for deduplication |
| `status` | string | `open` / `acted` / `resolved` |
| `outcome_notes` | string | What happened when acted on |

---

## Decisions Partition (IC-19, v2.88.0)

**pk:** `USER#matthew#SOURCE#decisions`  
**sk:** `DECISION#<ISO-timestamp>`

Tracks platform-guided decisions and their outcomes. Builds trust-calibration dataset for knowing when to follow the system vs. override it.

| Field | Type | Description |
|-------|------|-------------|
| `decision_id` | string | ISO timestamp (SK suffix) |
| `date` | string | YYYY-MM-DD |
| `decision` | string | What the platform recommended |
| `context` | string | Why it was recommended |
| `followed` | boolean | Whether Matthew followed the advice |
| `outcome_metric` | string | Metric observed as outcome |
| `outcome_delta` | number | Change in outcome metric |
| `notes` | string | Free text notes |
| `logged_at` | string | ISO timestamp |

Access via `log_decision`, `get_decision_journal`, `get_decision_effectiveness` MCP tools.

### Advice links (`ADVICELINK#`, #5612 — owner ruling F, 2026-11-02)

**pk:** `USER#matthew#SOURCE#decisions` (same partition, so a link rides its decision's
EXPERIMENT_SCOPED class through the restart tag/tombstone; no new GSI)
**sk:** `ADVICELINK#<decision-ts>#<ref_kind>#<coach_id>#<ref_id>` — deterministic, so a
re-assertion overwrites the row and carries the superseded one in `previous`. Every
`DECISION#` reader narrows on `begins_with("DECISION#")` and never sees these rows.

The ruling: a state other than `unknown` is assigned ONLY on evidence the owner gave —
never inferred from behaviour that happens to match the advice — and historical decisions
stay `unknown` (a decision with no link row reads `unknown`; the `followed` boolean above is
not converted). Registry, validator and the eventual public contract:
`lambdas/coach/advice_links.py`; the one writer: MCP `log_advice_link`; guards:
`tests/test_advice_links_5612.py`.

| Field | Type | Description |
|-------|------|-------------|
| `decision_sk` | string | The linked `DECISION#<ts>` row (read before write; must exist in the current cycle) |
| `coach_id` | string | The recommending coach's persona id (`coach.persona_registry`) — checked against the referenced row |
| `ref_kind` | string | `prediction` (`COACH#<coach_id>` / `PREDICTION#<ref_id>`) · `coach_output` (`COACH#<coach_id>` / `OUTPUT#<YYYY-MM-DD>#<type>`) · `coach_action` (`USER#matthew` / `SOURCE#coach_actions#<ref_id>`) |
| `ref_id` | string | The recommendation's id within its kind (read before write; must exist) |
| `state` | string | `acted_on` / `declined` / `partially_followed` / `unknown` |
| `evidence` | map | `{asserted_by: "owner", asserted_at, text?, reference?}` — REQUIRED (text or reference) for every state but `unknown`; Matthew's own words or where he recorded them, verbatim |
| `recorded_at` | string | ISO timestamp of the assertion |
| `recorded_by` | string | `owner` (the only allowed value) |
| `previous` | list | Superseded assertions `{state, evidence, recorded_at, recorded_by}`, oldest first (max 20) |

Public surface: none (Coaching Room UI is not authorised), and no public shape ships before one is.
When one is authorised it renders per-state COUNTS only (`states` from `advice_links.state_counts`,
the decision count, the linked count and the basis sentence) — no decision, evidence or coach text.

---

## Habit Causality Partition (#422, EVR-01/02)

**pk:** `USER#matthew#SOURCE#habit_causality`
**sk:** `HABITDAY#<YYYY-MM-DD>#<habit-slug>` (slug via `habit_causality.slugify_habit`)

The Claude-sourced half of the habit causality layer (SECONDARY channel — the primary is
in-app Habitify notes, stored on the habitify record's `habit_statuses[name].notes`).
Written by the `log_habit_reflection` MCP tool with `update_item` merge semantics; read
back by `/api/habits` (merged with the Habitify channel, each value provenance-tagged) and
by `get_habit_reflection_queue` (to skip habit-days already answered). RAW_TIMESERIES in
the phase taxonomy — user-authored facts, kept forever.

| Field | Type | Description |
|-------|------|-------------|
| `habit` | string | Habit name as tracked (verbatim) |
| `date` | string | YYYY-MM-DD the reflection is about |
| `slug` | string | Key-safe habit slug (SK suffix) |
| `channel` | string | Always `claude_reflection` for this tool |
| `source` | string | `habit_causality` |
| `trigger` | string | What cued the habit (completed days) — verbatim, optional |
| `reward` | string | What it paid back — verbatim, optional |
| `why_missed` | string | Why a missed day slipped — verbatim, optional |
| `context` | string | Free-text reflection (an explicit `trigger:`/`reward:` prefix is lifted deterministically) |
| `updated_at` | string | ISO timestamp of last write |

All values are stored verbatim and rendered only when present — a habit-day with no
captured answer stays honestly empty on every surface (ADR-104, no inferred causes).

---

## Field Notes Partition (BL-04, v4.6.0)

**pk:** `USER#matthew#SOURCE#field_notes`
**sk:** `WEEK#<YYYY-WNN>` (e.g. `WEEK#2026-W14`)

Weekly AI-vs-Matthew lab notebook. AI generates three paragraphs every Sunday; Matthew responds via MCP tool. Uses `update_item` for Matthew's fields to never overwrite AI-generated content.

| Field | Type | Description |
|-------|------|-------------|
| `week` | string | ISO week identifier (e.g. `2026-W14`) |
| `week_label` | string | Display label (e.g. `Week 14 · Apr 1–7, 2026`) |
| `week_start` | string | YYYY-MM-DD (Monday) |
| `week_end` | string | YYYY-MM-DD (Sunday) |
| `week_number` | number | Week number within the year |
| `ai_present` | string | Present-signal paragraph (~150 words) |
| `ai_lookback` | string | Lookback paragraph (~120 words) |
| `ai_focus` | string | Forward-focus paragraph (~100 words) |
| `ai_generated_at` | string | ISO timestamp |
| `ai_model` | string | Model used (e.g. `claude-sonnet-4-6`) |
| `ai_tone` | string | `affirming`, `cautionary`, `mixed`, or `urgent` |
| `ai_domains` | list | Domains with notable signals |
| `ai_key_metrics` | map | Snapshot of key metrics for the week |
| `matthew_notes` | string | Matthew's prose response |
| `matthew_notes_at` | string | ISO timestamp of response |
| `matthew_agreement` | string | `agree`, `disagree`, or `mixed` |
| `matthew_disputed` | list | Specific AI claims Matthew disputes |
| `matthew_added` | string | What Matthew noticed the AI missed |
| `character_level` | number | Character level at end of week |
| `day_grade_avg` | number | Average day grade 0–100 |
| `platform_week` | number | Platform week number |

Access via `get_field_notes`, `log_field_note_response` MCP tools.

**Held-edition marker (#5128):** `pk: USER#matthew#SOURCE#field_notes_held`, `sk: WEEK#<iso-week>` — written when the grounding gate holds an edition (`generated: false, reason: grounding_held`) or the run crashes (`reason: generation_failed`); fields `week`, `generated`, `reason`, `detail`, `n_findings`, `held_at`. A later successful run flips it to `generated: true, reason: resolved`. A separate partition on purpose: `/api/field_notes` list mode queries the whole `field_notes` pk. Read by nothing but the owner/ops.

---

## Ledger Partition (BL-03, v4.6.0)

**pk:** `USER#matthew#SOURCE#ledger`

Achievement-linked charitable giving. Two record types under the same partition:

### Transaction Records

**sk:** `LEDGER#<ISO-timestamp>` (e.g. `LEDGER#2026-03-30T14:22:01.000Z`)

| Field | Type | Description |
|-------|------|-------------|
| `ledger_id` | string | ISO timestamp (SK suffix) |
| `date` | string | YYYY-MM-DD of the outcome |
| `type` | string | `bounty` or `punishment` |
| `amount_usd` | number | Dollar amount donated |
| `cause_id` | string | Cause identifier from `config/ledger.json` |
| `cause_name` | string | Denormalized cause name |
| `source_type` | string | `achievement`, `challenge`, or `experiment` |
| `source_id` | string | ID of the triggering record |
| `source_name` | string | Human-readable name |
| `source_badge_icon` | string | Emoji key |
| `outcome` | string | `earned`, `passed`, `failed`, or `abandoned` |
| `notes` | string | Optional context |
| `logged_at` | string | ISO timestamp |

### Running Totals Record

**sk:** `TOTALS#current` (single record, updated on every transaction)

| Field | Type | Description |
|-------|------|-------------|
| `total_donated_usd` | number | Grand total across all causes |
| `total_bounties_usd` | number | Total from successful outcomes |
| `total_punishments_usd` | number | Total from failed outcomes |
| `bounty_count` | number | Number of bounty transactions |
| `punishment_count` | number | Number of punishment transactions |
| `cause_count` | number | Distinct causes funded |
| `by_cause` | map | Per-cause breakdown: `{cause_id: {amount_usd, count, transactions[]}}` |
| `last_updated` | string | ISO timestamp |

Access via `log_ledger_entry` MCP tool. Config in `config/ledger.json` (S3).

---

## Journal Analysis Partition (v4.7.0)

**pk:** `USER#matthew#SOURCE#journal_analysis`
**sk:** `DATE#YYYY-MM-DD`

Cached theme/sentiment extraction from journal entries. Generated nightly by `journal-analyzer` Lambda using Claude Haiku. Auto-expires after 180 days via TTL.

| Field | Type | Description |
|-------|------|-------------|
| `date` | string | Journal entry date (YYYY-MM-DD) |
| `dominant_theme` | string | Primary theme: `personal_growth`, `relationships`, `health_body`, `work_ambition`, `anxiety_stress`, `gratitude`, `reflection`, `other` |
| `themes` | list | Up to 5 theme tags |
| `sentiment_score` | string | Float -1.0 to 1.0 (stored as string for DynamoDB) |
| `sentiment_label` | string | `very_positive`, `positive`, `neutral`, `negative`, `very_negative` |
| `energy_level` | string | `high`, `medium`, `low` |
| `word_count` | number | Word count of source journal entry |
| `one_line_summary` | string | Max 12-word factual summary |
| `analyzed_at` | string | ISO timestamp |
| `model` | string | AI model used (e.g. `claude-haiku-4-5-20251001`) |
| `ttl` | number | DynamoDB TTL epoch (180 days from analysis) |

Served via `GET /api/journal_analysis` (site API). Displayed on Mind observatory page as heatmap + charts.

---

## AI Analysis Partition (v4.7.0) — DEPRECATED

**pk:** `USER#matthew#SOURCE#ai_analysis`
**sk:** `EXPERT#mind` | `EXPERT#nutrition` | `EXPERT#training` | `EXPERT#physical`

**Status: DEPRECATED (v6.0.0).** Replaced by Coach Intelligence partitions (`COACH#`, `ENSEMBLE#`, `NARRATIVE#`). The `ai-expert-analyzer` Lambda is superseded by `coach-observatory-renderer`. Legacy `/api/ai_analysis` endpoint still functional as fallback. New data is written to `COACH#{coach_id}` partitions.

Cached weekly AI expert voice analyses. Generated Monday 6am PT by `ai-expert-analyzer` Lambda using Claude Sonnet. Auto-expires after 8 days via TTL.

| Field | Type | Description |
|-------|------|-------------|
| `expert_key` | string | `mind`, `nutrition`, `training`, `physical` |
| `analysis` | string | 2-3 paragraphs of prose analysis (~200 words) |
| `generated_at` | string | ISO timestamp |
| `data_snapshot` | string | JSON snapshot of input data (truncated to 5KB) |
| `ttl` | number | DynamoDB TTL epoch (8 days from generation) |

Served via `GET /api/ai_analysis?expert=<key>` (site API). Displayed on all 4 observatory pages via `renderAIAnalysisCard()`.

---

## Hypotheses Partition (IC-18; engine v2 per #530/ADR-105)

**pk:** `USER#matthew#SOURCE#hypotheses`  
**sk:** `HYPOTHESIS#<ISO-timestamp>`

Generated weekly by `hypothesis-engine` Lambda (Sunday 11 AM PT). Engine v2 (2026-07-04): each hypothesis carries a **frozen, pre-registered `test_spec`**; weekly checks are **deterministic** (effect size + moving-block-bootstrap 95% CI via `stats_core`) and the LLM only narrates resolutions. Lifecycle: `pending → confirming → confirmed`, or `refuted`, or `archived` (window expired undecided).

| Field | Type | Description |
|-------|------|-------------|
| `hypothesis_id` | string | Slug (e.g. `hyp_protein_deep_sleep`) |
| `hypothesis` | string | Hypothesis statement (one sentence) |
| `domains` | list | Pillars involved e.g. `["sleep", "nutrition"]` |
| `evidence` | string | Founding evidence (generation-time, cites dates/values) |
| `confirmation_criteria` | string | Prose criteria (numeric, human-readable) |
| `proposed_confirmation_criteria` | string | #3495: the generator's own criterion sentence, kept when the bar was re-derived and `confirmation_criteria` rewritten from the derived number (not served by `/api/hypotheses`) |
| `test_spec` | map | **FROZEN pre-registration** — `condition_metric`, `condition_op` (`>=`/`<=`/`median_split`), `condition_threshold`, `outcome_metric`, `direction` (`higher`/`lower`), `min_effect`, `lag_days`. Never revised after creation. Since #3552 also `min_days_per_arm` + `min_effect_provenance` (`{value, kind, source}`); since #3495 a derived bar also carries `min_effect_derivation` and `min_effect_basis` (`{metric, unit, window_days, statistic, value, k, n, n_floor, replaced?}` — `replaced` is the declared/model bar it superseded at the write) |
| `pre_registered_at` | string | ISO timestamp the spec was frozen (= created_at) |
| `engine_version` | number | 2 for v2 records; absent on v1 |
| `status` | string | `pending` / `confirming` / `confirmed` / `refuted` / `archived` |
| `deterministic_verdict` | string | Last check's computed verdict: `supported` / `contradicted` / `inconclusive` |
| `effect_size` | number | mean(outcome on condition days) − mean(comparison days), outcome units |
| `ci95_low` / `ci95_high` | number | Moving-block-bootstrap 95% CI on the effect |
| `cohens_d` | number | Standardized effect |
| `n_condition` / `n_comparison` | number | Days per arm at last check |
| `days_observed` | number | Qualifying days since pre-registration |
| `mean_condition` / `mean_comparison` | number | Arm means |
| `check_count` | number | Times checked |
| `last_checked` / `last_evidence` | string | Verdict trail (evidence is the deterministic sentence, + optional Haiku narration on resolutions) |
| `monitoring_window_days` | number | 7-30; confirmation requires the full window observed |
| `confidence` | string | LLM-stated `low`/`medium`/`high` — graded by the calibration ledger |
| `created_at` | string | ISO timestamp |
| `resolution` / `superseded_by` / `superseded_reason` / `superseded_effective_from` / `superseded_issue` / `superseded_at` | string | #5388: written on a record closed as superseded by a re-registration (`status: archived`, `resolution: superseded`): the successor's `hypothesis_id`, the reason in words (also `last_evidence`), the day the successor's registration starts, the issue and the write instant. Written once, conditional on the record still being open; no calibration-ledger row |
| `supersedes` / `re_registered_on` / `written_at` | string | #5388: on a successor record — the superseded `hypothesis_id`, the day it was registered as of, and the real write instant (its `created_at` / `pre_registered_at` carry the as-of day, so the check's `since_date` and the monitoring window anchor there) |

Access via `get_hypotheses`, `update_hypothesis_outcome` MCP tools; public at `/api/hypotheses`.

---

## Calibration Partition (#530/ADR-105, 2026-07-04)

**pk:** `USER#matthew#SOURCE#calibration`  
**sk:** `CALIB#<YYYY-MM-DD>#<hypothesis_id>`

One row per hypothesis **resolution** (confirmed / refuted / expired_undecided), written by the hypothesis engine at resolution time. The engine's long-run scoreboard — answers "do 'high confidence' hypotheses confirm more often?" (consumed by the calibration scoreboard story). Taxonomy class **`CROSS_PHASE`**: survives experiment resets (it measures the platform, not a cycle).

| Field | Type | Description |
|-------|------|-------------|
| `record_type` | string | `hypothesis_resolution` |
| `hypothesis_id` / `hypothesis` | string | What resolved |
| `stated_confidence` | string | The LLM's `low`/`medium`/`high` at creation |
| `outcome` | string | `confirmed` / `refuted` / `expired_undecided` |
| `predicted_direction` | string | From the frozen spec |
| `effect_size`, `ci95_low/high`, `cohens_d` | number | Final measured stats |
| `n_condition` / `n_comparison` / `days_observed` | number | Final arm sizes |
| `test_spec` | map | The frozen spec, copied for audit |
| `pre_registered_at` / `resolved_at` | string | The pre-registration proof pair |

**Forecast resolutions (#541, 2026-07-04):** the forecast engine writes a second record class
into this partition — `sk CALIB#<resolved-date>#forecast-<metric>-h<horizon>-<target-date>`,
`record_type = forecast_resolution` — one row per graded forecast (`point`/`lo`/`hi`/`confidence`
as frozen at issue, `actual`, `covered`, `abs_error`). Same CROSS_PHASE rationale: forecasting
skill is a property of the platform, not a cycle.

---

## Coach Corrections Partition (#1689, 2026-07-22)

**pk:** `USER#matthew#SOURCE#coach_corrections`
**sk:** `CORRECTION#<YYYY-MM-DD>#<id8>` (id8 = `uuid.uuid4().hex[:8]`)

The durable ledger for Matthew's corrections to weekly AI-review-pack items (#1594), tagged by
**error-class**, that epic #1687 "The Coach Correction Loop" feeds into prompt-memory, deterministic
gates, and pattern-extraction. This story (#1689) is the ledger only — storage plus a pure
item-builder and a mockable writer/reader in `lambdas/coach/coach_corrections.py`. The feedback CHANNELS
that populate it (an MCP tool `log_coach_correction` + an email-reply parser) are #1690; the
downstream consumers (prompt-memory injection, gate promotion) are S5/S6, all out of scope here.

Taxonomy class **`CROSS_PHASE`** (`lambdas/experiment/phase_taxonomy.py`): a correction Matthew makes about a
coach's error stays true across experiment resets — it is not a property of the current run, the
same rationale as the `calibration` and `EVALRET#` ledgers above. Never tagged, wiped, or
phase-filtered at restart.

| Field | Type | Description |
|-------|------|-------------|
| `correction_id` | string | The `id8` suffix of the sk |
| `item_ref` | map | What was corrected — the ledger stores whatever the caller passes (Decimal-cast, no schema enforced here). Two shapes in practice: the S1/#1688 ranked-pack convention `surface`/`coach`/`date`/`pack_number` (or `pack_item_ref`); and, since #4076/#4083, a live-session/override convention carrying `surface`/`coach`/`signal` — `signal` names the metric/flag id the correction was about, and is what `coach_corrections.false_positive_signal_ranking` groups by (surfaced via `get_intelligence_quality.owner_correction_signals`) |
| `correction_text` | string | The verbatim correction, as Matthew wrote it |
| `error_class` | string | One of `lambdas/coach_corrections.ERROR_CLASSES`: `stale-baseline` \| `ungrounded-behavioral` \| `cross-coach-inconsistency` \| `framing` \| `checkable-metric` \| `hedged-safe` \| `defense-held` \| `other`. An unrecognized tag from a caller normalizes to `other` rather than being dropped — see `error_class_raw` |
| `error_class_raw` | string | Present only when the caller passed a class outside `ERROR_CLASSES`: the original, unnormalized value, preserved so no tag is silently lost |
| `status` | string | `open` (all writes start here) → `applied-to-prompt` \| `applied-to-gate`, via `update_status()` |
| `created_at` | string | ISO-8601 UTC timestamp |

**Writer/reader interface (`lambdas/coach/coach_corrections.py`, all mockable — `table` is a boto3 Table
resource passed in, per the `ai_review_pack_lambda.record_email_send` idiom):**

- `build_correction_item(item_ref, correction_text, error_class, *, now=None, correction_id=None) -> dict` — PURE, no AWS; builds the item this table documents.
- `write_correction(table, item_ref, correction_text, error_class, *, now=None, correction_id=None) -> str` — puts the item, returns its `sk`. Raises on a DDB error (a correction is user-initiated feedback, not a best-effort side channel).
- `get_correction(table, sk) -> dict | None`
- `list_corrections(table, *, status=None, error_class=None, limit=100) -> list` — Query on the pk, newest first, with client-side status/error-class filtering. No new GSI (adding one requires an ADR).
- `update_status(table, sk, new_status) -> bool` — the open → applied-to-prompt/applied-to-gate transition; raises `ValueError` on an unrecognized status.
- `false_positive_signal_ranking(corrections, *, limit=20) -> list[dict]` (#4083) — PURE: ranks `item_ref.signal` by count, descending then alphabetical; a row with no `signal` (a weekly-pack correction) is skipped, never bucketed under `None`. Read via `get_intelligence_quality`'s `owner_correction_signals` field, not on a new schedule.

---

## Forecast Partition (#541, 2026-07-04)

**pk:** `USER#matthew#SOURCE#forecast` (taxonomy class **`EXPERIMENT_SCOPED`** — regenerated daily;
the graded record lives in the calibration partition above)

Written by `forecast-engine` (16:50 UTC daily): deterministic EWMA expectations
(`stats_core.ewma_forecast`, 80% intervals) for recovery / sleep duration / weight at h=1 and h=7.

**Two writers, one partition (#3712).** `episode-detect` also writes here, under the
`PRESCRIPTION#` prefix, and its grades land as ordinary `forecast_resolution` rows in the
calibration partition above — the same shape `calibration_core.pairs_from_forecast_resolution_rows`
already scores. The phase class is why: an open weekly bet is experiment-scoped and the grade is
cross-phase, which is exactly this partition's stated contract. Readers that must not mix the two
filter on `model`.

| sk | Contents |
|----|----------|
| `FORECAST#<target-date>#<metric>#h<horizon>` | One frozen forecast: `metric`, `source`, `field`, `unit`, `model` (`ewma-v1`), `horizon_days`, `issued_date`, `target_date`, `point`, `lo`, `hi`, `confidence` (0.8), `alpha`, `n_history`; after grading also `actual`, `covered`, `resolved_at` |
| `PRESCRIPTION#<target-week-end>` | **#3712 — the week's training prescription as a graded bet**, written weekly by `episode-detect` (Sun 17:00 UTC), NOT by the forecast engine: `model` (`prescription-cardio-loo@1`), `issued_date`, `target_week_start`/`target_week_end`, `prescribed_cardio_hr_wk`, `reference_band`, `point_lb_wk`, `lo_lb_wk`, `hi_lb_wk`, `confidence` (0.8), `n_weeks`, `slope_lb_per_cardio_hour`, `null_point_lb_wk`, `skill_vs_null`, `bias_correction_lb_wk`, `statement`, `intake_comparable` (always false) — or, when declined, `declined`/`declined_reason` and no point at all. After grading: `resolved_at`, `grade_status`, `covered`, `actual_lb_wk`, `abs_error_lb_wk`, `signed_error_lb_wk`, `beats_null`, `adherence`, `adjustment` (the derived next target + its arithmetic). **The `PRESCRIPTION#` prefix sorts strictly above the daily engine's `FORECAST#<lo>..FORECAST#<hi>#zzzz` query range, which is what keeps two models' coverage numbers from merging.** |
| `DATE#<issued-date>` | Daily summary consumed by `/api/forecast` + the coach prompt block: `forecasts` (today's issues, with `frame`), `resolutions_today` (expected-vs-actual), `coverage` (running interval-coverage overall + per horizon; `null` until something has resolved) |

---

## State of Matthew Partition (#552, 2026-07-05)

**pk:** `USER#matthew#SOURCE#state_of_matthew` (taxonomy class **`EXPERIMENT_SCOPED`** — regenerated
weekly; nothing it cites is lost by wiping it, since the source records it summarizes have their own
classes)

Written by `state-of-matthew` (Sunday 19:30 UTC, 30 min after `hypothesis-engine`): the weekly
executive brief — a deterministic assembly of the forecast engine (#541), the hypothesis engine's
live pre-registered bets (#530/ADR-105), the coach panel's current consensus/disputes (the
integrator digest), and the calibration scoreboard (#538), narrated by ONE weekly Haiku call
(ADR-104 grounded-generation gated — the model narrates, never computes). Read by
`GET /api/state_of_matthew`.

| sk | Contents |
|----|----------|
| `DATE#<issued-date>` | `sections_available` (bool per input — a source with genuinely nothing yet, e.g. calibration n=0 post-reset, is omitted rather than zero-filled), `forecast`/`hypotheses`/`coaches`/`calibration` (each `null` when unavailable), `highlight` (the one deterministically-picked notable item this week, or `null`), `narrative` (the Haiku prose, or a deterministic template if budget-tier-paused/ungrounded), `narrated` (bool — whether Haiku's text passed the grounding gate), `model`, `disclosure` |

---

## Chronicle Partition (v2.52.0)

**pk:** `USER#matthew#SOURCE#chronicle`  
**sk:** `DATE#YYYY-MM-DD` (Wednesday of each installment)

Stores Wednesday Chronicle installments by Elena Voss. Also published to the S3 `blog/` prefix (`blog.averagejoematt.com` retired 2026-12-12 (#6625); old links no longer resolve).

| Field | Type | Description |
|-------|------|-------------|
| `date` | string | YYYY-MM-DD (Wednesday) |
| `title` | string | Installment title |
| `thesis` | string | The central argument/idea of this installment |
| `body` | string | Full article text (HTML) |
| `word_count` | number | Approximate word count |
| `stats_line` | string | The week's numbers as one line (the dek under the title; the card engine and the manifest read it here) |
| `stats` | map | The same numbers, structured (#4191): `weight_lbs`, `week_grade_avg`, `t0_streak_days` — a key is absent when the line does not carry that number; the map is absent when it carries none. Derived from `stats_line` at write (`content.chronicle_schema.stats_fields`) |
| `content_markdown` | string | The quoted title, a blank line, the body. The model's bracketed stat header is dropped at the store (#4191, `strip_stat_header`); rows written before that still hold it, so reader surfaces go through `chronicle_schema.body_markdown` |
| `s3_key` | string | S3 path of published blog post |
| `installment_number` | number | Sequential installment number |
| `board_interview` | boolean | Whether this installment includes a BoD interview |
| `generated_at` | string | ISO timestamp |
| `revisions` | list of maps | Publication revision records (owner ruling 2026-11-05), appended by `scripts/chronicle_revision_apply.py --apply` on every row (`DATE#`, `RECAP#`) it revised: `{at, reason, backup_ref, fields}` — `backup_ref` is the private `s3://…/backups/chronicle-revisions/<date>/ddb/…json` copy of the whole original item (DynamoDB JSON), `fields` the top-level attributes changed. #6664: a regeneration that replaces an existing `DATE#` row appends one too, `{at, reason, backup_ref: "ddb:PRIOR_EDITION#…", fields, prior_status, prior_generated_at}`, and the new row carries the old row's records before it (append-only). No text. **Never served**: no public route or publisher reads it (`tests/test_chronicle_revision_apply.py` pins the readers) |
| `desk_editor_json` | string (JSON) | #6179, only when `STORY_EDITOR=on`: the Story Desk editor's record for the week — `model`, `accepted` (revisions kept), `rounds` (each `accepted`/`discarded`/`error` with the notes it was given and why a revision was discarded), `advisory`, `cost_usd`. Written beside `desk_craft_json` by `wednesday_chronicle_lambda._attach_desk_artifacts`; operator-only, never served |
| `generation_provenance_json` | string (JSON) | #6664 (owner decision 2026-12-13, original article preservation): what this edition was made from, written in the SAME put as the row by `chronicle_store.store_installment` on both writer paths (`content.chronicle_preservation.build`). `schema` (`chronicle-provenance/v1`), `writer` (`story_desk` · `legacy` · `legacy_cached_text`), `recorded_at`, `source_fingerprint {sha256, canonical}` — SHA-256 over the canonical serialisation (sorted keys, numbers normalised: `Decimal("1.50")` = `1.5`) of the desk dossier its writer was handed, or of the legacy writer's gathered data —, `window`, `sections {<name>: {sha256 (16 hex), records}}`, `export_watermarks {<source>: {kind, last_covered_date, last_batch_landed}}` (desk only; dates, never a reading), `context` (digests of the ledger read and the previous posts, desk only), `models` (the id each call site passes, resolved: desk `desk`/`writer`/`fact_read`/`editor`; legacy `writer`/`margaret_editor`), `prompts` (SHA-256 of each prompt/rubric text; legacy: of the exact `system`, `user_message` and `archive` it sent), `quality` (`ai3_warnings`, `schema_errors`, legacy `grounding_residual`/`grounding_corrected`/`presence_ack` — the checks that lived only in the 30-day logs; the desk's own findings stay in `desk_findings_json`). Absent on rows written before #6664, and on a run whose record could not be built (logged; the week is never held for it). **TIER_INTERNAL, never served** (`privacy.field_tiers`; `tests/test_chronicle_original_preservation_6664.py`) |
| `evidence_ref` | map | #6664 (owner decision 2026-12-14, evidence packs): where this edition's evidence pack is. `stored` (bool), `kind`, `sha256`, `bytes`, and `sk` (the `EVIDENCE#` record) when stored or `reason` when not (`over the 250000-byte limit` · `the record did not read back equal` · the exception class). Absent on rows written before 2026-12-14 and when the writer supplied no input to keep. A prior edition's `preserved_item` carries its own `evidence_ref`, so each edition points at what it saw. **TIER_INTERNAL, never served** |

---

## Cache Partition

**pk:** `CACHE#matthew`  
**sk:** `TOOL#<cache_key>`

Pre-computed results written nightly by the MCP Lambda warmer (EventBridge at 03:00 UTC). TTL: 26 hours. On a cache hit the MCP server returns the stored payload instantly without re-querying DynamoDB.

**Cached tools (12):**

| # | Cache Key Pattern | Tool | Added |
|---|-------------------|------|-------|
| 1 | `aggregated_summary_year_*` | `get_aggregated_summary` (yearly) | v2.14.0 |
| 2 | `aggregated_summary_month_*` | `get_aggregated_summary` (monthly) | v2.14.0 |
| 3 | `personal_records_all` | `get_personal_records` | v2.14.0 |
| 4 | `seasonal_patterns_all` | `get_seasonal_patterns` | v2.14.0 |
| 5 | `health_dashboard_today` | `get_health_dashboard` | v2.14.0 |
| 6 | `habit_dashboard_today` | `get_habit_dashboard` | v2.14.0 |
| 7 | `readiness_score_YYYY-MM-DD` | `get_readiness_score` | v2.34.0 |
| 8 | `health_risk_profile_all` | `get_health_risk_profile` | v2.34.0 |
| 9 | `body_comp_snapshot_latest` | `get_body_composition_snapshot` | v2.34.0 |
| 10 | `energy_balance_YYYY-MM-DD` | `get_energy_balance` | v2.34.0 |
| 11 | `day_type_analysis_YYYY-MM-DD` | `get_day_type_analysis` | v2.34.0 |
| 12 | `movement_score_YYYY-MM-DD` | `get_movement_score` | v2.34.0 |

Tools 7-12 check DDB cache on default queries; custom date ranges bypass cache and compute fresh. Warmer passes `_skip_cache: True` to force fresh computation.

---

## Query Patterns

### Fetch all records for a source in a date range
```
pk = "USER#matthew#SOURCE#whoop"
sk BETWEEN "DATE#2026-01-01" AND "DATE#2026-01-31"
```

### Fetch a single day across all sources
Requires N separate queries (one per source) with the same `DATE#YYYY-MM-DD` sort key — the MCP `get_daily_summary` tool handles this in parallel.

### Fetch the profile
```
pk = "USER#matthew"
sk = "PROFILE#v1"
```

---

## Data Flow

```
External API / flat file export
        ↓
Lambda ingest function
        ↓
S3 (raw backup): matthew-life-platform/
  └── raw/<source>/year=YYYY/month=MM/day=DD/
        ↓
DynamoDB (normalized): life-platform table
  └── pk: USER#matthew#SOURCE#<source>
      sk: DATE#YYYY-MM-DD
      [source-specific normalized fields]
        ↓
MCP Server (Lambda)
        ↓
Claude tools
```

---

## TTL Policy

> **TB7-14 (2026-03-13):** Per-partition retention policies documented. DynamoDB TTL is currently only enforced on `CACHE#matthew`. All other partitions use **application-level expiry** (enforced by query logic or Lambda code) or retain indefinitely. This table is the canonical reference.

DynamoDB TTL is enabled on the `life-platform` table using the `ttl` attribute.

| Partition | DDB TTL? | App-level expiry? | Policy | Enforcement | Notes |
|-----------|----------|-------------------|--------|-------------|-------|
| `CACHE#matthew` | ✅ Yes | — | 26 hours | `ttl` field set by `store_cache()` in `mcp_server.py` | Auto-expired by DDB background deletion. Avoids stale cache surviving past nightly warm cycle. |
| `BOARDSESS#{token}` | ✅ Yes | ✅ Yes (in-code) | ≤ 1 hour | `ttl` set by `_create_board_session()` in `site_api_ai_lambda.py` (#546); `_load_board_session()` also rejects expired items in-code (DDB deletion is lazy) | Short-lived public board follow-up sessions. Opaque token (`secrets.token_urlsafe`), **no PII** — only an IP hash, the coach transcript, a ≤3 counter, and the TTL. ADR-112. |
| `SOURCE#hypotheses` | ❌ No | ✅ Yes | 30 days | `expiry_date` field checked by `hypothesis-engine` Lambda + MCP tools | 30-day hard expiry enforced at application layer (v1.1.0). Expired hypotheses are never promoted regardless of evidence count. Status set to `expired`. |
| `SOURCE#platform_memory` | ❌ No | ❌ No | ~90 days (policy, not enforced) | Query window limits (fetch_memory_records lookback) | Categories accumulate indefinitely in DDB; lookback windows (30–90 days) mean old records are never read. No cleanup needed until corpus exceeds 1,000 items. |
| `SOURCE#insights` | ❌ No | ❌ No | ~180 days (policy, not enforced) | IC-16 lookback windows (30d for weekly, 90d for monthly) | Grows ~7 records/week (one per digest). At 180-day retention target: ~180 records. Low volume — no urgent cleanup need. Revisit when insight count exceeds 500 (trigger for Insights GSI, roadmap item #17). |
| `SOURCE#decisions` | ❌ No | ❌ No | Indefinite | — | Low volume (manual or inferred). Retained permanently for trust-calibration dataset. |
| `SOURCE#field_notes` | ❌ No | ❌ No | Indefinite | — | ~52 records/year (one per week). Retained permanently as longitudinal AI-human advisor relationship record. |
| `SOURCE#ledger` | ❌ No | ❌ No | Indefinite | — | Low volume (one per achievement/challenge/experiment outcome + one TOTALS record). Retained permanently for charitable giving history. |
| `SOURCE#journal_analysis` | ❌ No | ✅ Yes (180d) | 180 days TTL | — | One record per journal entry date. Claude Haiku theme/sentiment extraction. Auto-expires after 6 months; re-analyzed nightly. |
| `SOURCE#ai_analysis` | ❌ No | ✅ Yes (8d) | 8 days TTL | — | 4 records (one per expert: mind/nutrition/training/physical). Weekly Claude Sonnet analysis. Auto-expires if Lambda fails. |
| `SOURCE#anomalies` | ❌ No | ❌ No | Indefinite | — | One record per day. Grows at ~365 records/year. Lightweight — no cleanup needed. |
| All raw ingestion partitions | ❌ No | ❌ No | Indefinite | — | `whoop`, `strava`, `garmin`, `macrofactor`, etc. Retained permanently for longitudinal trend analysis. This is the core data asset. |
| All other derived partitions | ❌ No | ❌ No | Indefinite | — | `day_grade`, `character_sheet`, `computed_metrics`, `habit_scores`, `travel`, `supplements`, `journal`, `chronicle` — all retained permanently. |

**Why most partitions have no DDB TTL:** The platform's value is in longitudinal data. Deleting raw data or computed history would break trend tools, retrocompute, and the character sheet baseline. Only ephemeral/high-churn partitions (cache, expiring hypotheses) warrant TTL.

**How DDB TTL is set:** The `store_cache` function in `mcp_server.py` sets `ttl = int(time.time()) + 93600` (26 hours in seconds). DynamoDB background deletion occurs within ~48 hours of expiry — expired items may still be returned briefly before deletion, so MCP tools should check `ttl` against `time.time()` if freshness is critical.

**Adding TTL to new partitions:** Set `ttl` to a Unix epoch integer on any item you want auto-expired. No schema migration required — DynamoDB TTL operates on a per-item basis.

---

## Coach Intelligence Partitions (v6.0.0)

Eight domain-specific AI coaches with persistent state, voice, and learning. Replaces the legacy `ai_analysis` partition.

### Coach Output & State

**pk:** `USER#matthew#SOURCE#COACH#{coach_id}`

Where `coach_id` is one of: `sleep_coach`, `nutrition_coach`, `training_coach`, `mind_coach`, `physical_coach`, `glucose_coach`, `labs_coach`, `explorer_coach`.

**SK patterns:**

| SK | Purpose | Written By |
|----|---------|-----------|
| `OUTPUT#` | Latest coach analysis prose | coach-narrative-orchestrator |
| `THREAD#{date}` | Daily analysis thread (one per generation cycle) | coach-narrative-orchestrator |
| `LEARNING#{date}` | What the coach learned from this cycle | coach-state-updater |
| `PREDICTION#{date}` | Forward predictions with confidence | coach-narrative-orchestrator |
| `COMMITMENT#{id}` | Recommendations the coach must revisit; graded kept/broken (#532). **Statuses (#3553):** `pending` → `kept`/`broken` (the metric moved the committed way, or did not), `unresolved` (no machine-checkable action, window elapsed with no coach follow-up), `ungradeable` (there was never a grading path — the metric had fewer readings than the EWMA floor inside the commitment's own window, or the record was born against a dark/paused source and says so in `outcome_notes`). `ungradeable` is deliberately NOT `unresolved`: one is an absence of evidence, the other a lapse (ADR-104). A metric-backed check carries `action_check.gradeable: false` when it was refused at birth | coach-state-updater (write) / coach-prediction-evaluator (grade, via `coach/commitment_grading.py`) |
| `VOICE#state` | Persistent voice calibration state | coach-state-updater |
| `RELATIONSHIP#state` | Coach-user relationship state (rapport, trust, context) | coach-state-updater (deterministic, #536) |
| `CONFIDENCE#{subdomain}` | Per-subdomain confidence scores | coach-state-updater |
| `COMPRESSED#latest` | Compressed history summary (old threads rolled up) | coach-history-summarizer |

**OUTPUT# fields:**

| Field | Type | Description |
|-------|------|-------------|
| `coach_id` | string | Coach identifier |
| `analysis` | string | 2-4 paragraphs of coach analysis prose |
| `generated_at` | string | ISO timestamp |
| `cycle_date` | string | YYYY-MM-DD of the generation cycle |
| `lens` | string | Analytical lens used this cycle |
| `voice_version` | string | Voice spec version used |
| `quality_score` | number | Quality gate score (0.0-1.0) |
| `observatory_summary` | string\|null | Coach-register condensation (first person, speaks TO Matthew) — owner/coach surfaces only (#2418) |
| `key_recommendation` | string\|null | Single most actionable recommendation (coach register, #2418) |
| `elena_quote` | string\|null | Elena Voss meta-observation, third person (#2418) |
| `public_summary` | string\|null | **The PUBLIC-audience read (#2972)** — third person about Matthew, for site visitors; written through `coach/audience_guard.reader_safe` (owner-directed candidates held as null); the ONLY coach field the public board/blurb seams serve |
| `derived_prose_held` | bool | Present/true when the ADR-104 grounding gate held the derived-prose set (#2418) |

**THREAD#{date} fields:**

| Field | Type | Description |
|-------|------|-------------|
| `coach_id` | string | Coach identifier |
| `date` | string | YYYY-MM-DD |
| `analysis` | string | Full analysis text |
| `data_snapshot` | string | JSON of input metrics used |
| `lens` | string | Analytical lens applied |
| `predictions` | list | Forward-looking predictions |
| `prior_thread_ref` | string | SK of previous thread for continuity |
| `generated_at` | string | ISO timestamp |

**VOICE#state fields:**

| Field | Type | Description |
|-------|------|-------------|
| `coach_id` | string | Coach identifier |
| `voice_spec_version` | string | S3 config version |
| `tone_calibration` | map | Adjusted tone parameters |
| `vocabulary_preferences` | list | Preferred/avoided terms |
| `updated_at` | string | ISO timestamp |

**RELATIONSHIP#state fields (#536 — deterministic writer, no LLM):**

| Field | Type | Description |
|-------|------|-------------|
| `coach_id` | string | Coach identifier |
| `rapport_level` | number | 0.05-1.0 relationship strength |
| `interaction_count` | number | Cumulative engagement events (generation cycles + board Q&A + graded commitments) |
| `journey_phase` | string | `clinical` \| `familiar` \| `invested` — rule-based phase from rapport/interaction_count/tenure_days |
| `phase_history` | list | Append-only log of phase transitions (`{phase, date, rapport_level, interaction_count}`), capped at 20 — makes the arc auditable |
| `first_interaction_date` | string | YYYY-MM-DD of the coach's first generation cycle |
| `last_interaction_date` | string | YYYY-MM-DD this record was last updated (the signal-diff cursor) |
| `tenure_days` | number | Days between `first_interaction_date` and `last_interaction_date` |
| `trust_signals` | list | Rolling log of recent evidence strings (kept/broken commitments, confirmed/refuted predictions, board Q&A), capped at 8 |
| `context_summary` | string | One-line deterministic summary of phase/rapport/tenure. Owner-side only: not in the public `/api/coach/{id}` `dossier.relationship` projection (owner ruling 2026-11-15, #5611) |
| `updated_at` | string | ISO timestamp |

Written by `coach_state_updater.py` (`_update_relationship_state`) after every coach
generation cycle, using the pure rule engine in `lambdas/coach/relationship_engine.py`.
Signals are diffed against `last_interaction_date` so repeat runs never double-count.

**CONFIDENCE#{subdomain} fields:**

| Field | Type | Description |
|-------|------|-------------|
| `coach_id` | string | Coach identifier |
| `subdomain` | string | Specific metric/area (e.g. `hrv_trends`, `macro_adherence`) |
| `confidence` | number | 0.0-1.0 confidence in this subdomain |
| `sample_size` | number | Data points supporting this confidence |
| `last_prediction_accuracy` | number | Most recent prediction accuracy |
| `updated_at` | string | ISO timestamp |

**PREDICTION#{date} fields:**

| Field | Type | Description |
|-------|------|-------------|
| `coach_id` | string | Coach identifier |
| `date` | string | YYYY-MM-DD prediction was made |
| `predictions` | list | List of prediction objects with metric, expected_value, confidence, horizon_days |
| `evaluated` | boolean | Whether this prediction has been scored |
| `accuracy_score` | number | Prediction accuracy (null until evaluated) |
| `evaluated_at` | string | ISO timestamp of evaluation (null until evaluated) |

---

### On-tape claims ledger — `USER#matthew#SOURCE#diary_claims` (#1841)

The subject's OWN falsifiable claims, extracted at the `/vlog` route-the-takeaways close.
Same record shape as `PREDICTION#` above — deliberately, because that is what lets the
existing daily `coach-prediction-evaluator` grade them by adding ONE partition to its scan
instead of growing a second grader that would drift.

**pk:** `USER#matthew#SOURCE#diary_claims` · **sk:** `PREDICTION#{stated_date}#{slug}`
(`slug` = hard-truncated claim text + an 8-char sha256 of it, so the sk is also the
idempotency handle — re-logging the same claim on the same day overwrites, never duplicates).

**The split (ADR-105):** the `/vlog` interviewer PROPOSES candidates and takes consent per
claim; `lambdas/privacy/diary_claims.py::admit_claim` ADMITS. Admission requires a metric that
resolves through `measurable_metrics.METRIC_SOURCES`, an integer `horizon_days` in
[14, 365], and a gradable spec — `machine` (numeric threshold + `gt|gte|lt|lte|eq`) or
`directional` (an unambiguous direction). `qualitative` is **never** admitted: the evaluator
skips that type, so admitting one would seed a row that can never be graded. There is no
Bedrock call in this path and therefore no `budget_guard` feature.

| Field | Type | Description |
|-------|------|-------------|
| `claim_id` / `prediction_id` | string | `{stated_date}#{slug}` — same value under both names; `prediction_id` is what every prediction surface projects |
| `record_type` | string | `diary_claim` |
| `coach_id` | string | **Always `""`** — a claim is the subject's, not a coach's. The evaluator's `if bayesian_update and coach_id` guard and the `_write_learning_record` early-return both key on this, so a claim can never move a coach's Bayesian confidence or land a row on a `COACH#` partition |
| `claimant` | string | `matthew` |
| `source` | string | `video_diary` (the only admitted channel in #1841; widening is one entry in `diary_claims.VALID_CLAIM_SOURCES`) |
| `source_pk` / `source_sk` | string | Pointer to the diary entry the claim came from — `USER#matthew#SOURCE#notion` / `DATE#<d>#journal#video_diary#<suffix>`. Validated at admission against a real ingested entry; a dangling pointer is refused |
| `created_date` / `stated_date` | string | YYYY-MM-DD he said it. `created_date` is the evaluator's window anchor; `stated_date` is the same value under the diary's name |
| `claim_natural` | string | The claim in his words (≤400 chars) |
| `quote` | string | Optional verbatim line he said it in. **Private** — never a publishable quote (that is `mark_journal_quote`'s consent channel, separately) |
| `criterion` | string | The deterministic restatement, e.g. `weight_lbs < 300 by 2026-10-31` |
| `metric` | string | An allowlisted `measurable_metrics` key |
| `subdomain` | string | From `measurable_metrics.metric_subdomain` — drives the evaluator's domain-minimum window |
| `evaluation` | map | `{type: machine\|directional, metric, condition, threshold, evaluation_window_days}` — the spec the evaluator reads. Directional specs carry `threshold: null` by construction (C-3/#813) |
| `horizon_days` | number | Stated horizon, 14–365 |
| `grade_by` | string | **Frozen at admission** = `stated_date + horizon_days`. This is the claim's own deadline — the date the diary calls it back on tape. The evaluator additionally floors its window per domain (`DOMAIN_MIN_WINDOWS`), so a short-horizon claim can still be `pending` at `grade_by`; that is reported honestly, not hidden |
| `confidence` | number | 0.0–1.0. Word→float map is IDENTICAL to `coach_state_updater._parse_confidence` so a pooled Brier score stays meaningful |
| `confidence_stated` | string | The word he actually used (`low`/`medium`/`high`/`unknown`) |
| `status` | string | `pending` → `confirmed` \| `refuted` \| `inconclusive` \| `expired`. Same vocabulary, same grader as coach predictions |
| `outcome`, `outcome_date`, `outcome_notes` | string | Written by the evaluator only. **Absent until graded** (ADR-104 honest absence — never written as null) |
| `called_back_at` | string | ISO ts the claim was worked on tape (`action='called_back'`). Set = it stops appearing in the `due` list |
| `consent` / `consent_at` | bool / string | Explicit per-claim consent. `admit_claim` refuses anything where `consent is not True` — never inferred, silence means no |
| `visibility` | string | `private` — no public surface reads this partition. Publishing would need an explicit `diary_consent.py` marker, deliberately not wired |
| `schema_version` | number | 1 |
| `phase` / `cycle` | string / number | ADR-058 stamp (`phase_taxonomy.experiment_stamp`). Class `experiment_scoped` — a claim's grade-by date is anchored to the cycle it was made in |

**LEARNING#{date} fields:**

| Field | Type | Description |
|-------|------|-------------|
| `coach_id` | string | Coach identifier |
| `date` | string | YYYY-MM-DD |
| `observations` | list | New patterns or insights detected |
| `model_updates` | map | Parameter adjustments made |
| `confidence_changes` | map | Subdomain confidence deltas |

**COMPRESSED#latest fields:**

| Field | Type | Description |
|-------|------|-------------|
| `coach_id` | string | Coach identifier |
| `compressed_from` | string | Earliest date in compressed range |
| `compressed_to` | string | Latest date in compressed range |
| `thread_count` | number | Number of threads compressed |
| `summary` | string | Compressed narrative summary |
| `key_learnings` | list | Distilled insights from compressed threads |
| `compressed_at` | string | ISO timestamp |

**Example record (OUTPUT#):**
```json
{
  "pk": "USER#matthew#SOURCE#COACH#sleep_coach",
  "sk": "OUTPUT#",
  "coach_id": "sleep_coach",
  "analysis": "Your sleep architecture this week shows a pattern worth noting...",
  "generated_at": "2026-04-06T14:00:00Z",
  "cycle_date": "2026-04-06",
  "lens": "circadian_consistency",
  "voice_version": "1.0",
  "quality_score": 0.92
}
```

### Coach Check-ins (#917)

**pk:** `COACH#{coach_id}_coach` (bare pk, evaluator convention — same partition family as `STANCE#`/`PREDICTION#`/`LEARNING#`; NO `USER#matthew#SOURCE#` prefix)
**sk:** `CHECKIN#{YYYY-MM-DD}#{uuid8}`

The MCP check-in loop (#917): a coach asks Matthew a qualitative question via `get_coach_checkin_queue` (returns the standing open questions, max 3; generates + stores fresh ones only when the queue is empty), and `log_coach_checkin` records his answer **verbatim** (ADR-104 — never paraphrased) or an explicit skip (always valid, zero penalty). The asking coach rotates toward the longest-dark manual engagement channel (a paused source is never one, #5006), falling back to least-recently-asked; the coach who asked last never wins the dark-channel preference twice running (#5127). An open question leaves the queue unanswered — `status` `retired`, never a skip — when its driving source is paused or it has stood 72 h (a prescription follow-up: 7 days), so the next coach asks; the nightly `coach_checkin:queue_age` check (`operational/coach_checkin_queue_qa.py`, qa-smoke) WARNs on a question served past that window or standing on a paused source. Core logic: `lambdas/coach/coach_checkin.py`; MCP surface: `mcp/tools_coach_checkin.py` (took the registry 62 → 64 tools).

| Field | Type | Description |
|-------|------|-------------|
| `record_type` | string | Constant `coach_checkin` |
| `coach_id` | string | Bare coach id (e.g. `mind`) — the pk carries the `_coach`-suffixed form |
| `coach_name` | string | Display name of the asking coach |
| `question` | string | The coach's question (autonomy-supportive phrasing, never compliance-audit) |
| `status` | string | `open` \| `answered` \| `skipped` \| `retired` (#5127 — taken down unanswered by the queue; zero penalty) |
| `answer` | string | Matthew's answer, verbatim (ADR-104); absent until answered |
| `skipped` | boolean | True when the outcome was an explicit skip |
| `tags` | list | Lowercase topic words (1-3 at generation; up to 5 on logging) |
| `asked_at` | string | ISO timestamp the question was stored |
| `answered_at` | string | ISO timestamp of the answer/skip; absent while open |
| `provenance` | string | Constant `mcp` |
| `cycle` | number | SSM `/life-platform/experiment-cycle` at write time (fail-soft — absent if SSM unreadable) |
| `context_reason` | string | Why this coach asked (e.g. the overdue channel that picked it) |
| `generated_by` | string | `bedrock` \| `fallback` (canned question when generation is unavailable) |
| `source_key` | string | #5127: the manual-capture source whose darkness picked this coach; absent for rotation / explicit / follow-up asks (pre-#5127 rows say it only in `context_reason`, matched back by label) |
| `retired_at` / `retired_code` / `retired_reason` | string | #5127: when and why the queue retired an open question — `source_paused` \| `rotated`, plus the plain-words reason |
| `last_served_at` / `served_count` | string / number | #5127: when the queue last handed the question out, and how often — what the queue-age check reads to tell a stuck queue from a quiet week |

**Phase taxonomy:** PENDING follow-up (#917) — currently inherits the COACH#\* default (experiment_scoped); recommended cross_phase. See the note in the key-family catalog above.

### Conversational Self-Calibration (#1481, ADR-141)

**pk:** `COACH#{coach_id}_coach` (same bare partition family as above)
**sk:** `LEARNING#{YYYY-MM-DD}#conv-{checkin_uid}-{subdomain}` — deterministic per (answer, subdomain), so a replayed `log_coach_calibration` collides with the conditional put instead of double-counting. The same write also updates `CONFIDENCE#{subdomain}` in place.

After an ANSWERED check-in, the asking coach re-grades its per-subdomain confidence and records what it learned (`log_coach_calibration` → `lambdas/coach/coach_calibration.py` — deterministic, no LLM in the write path). Bounds and provenance rules: ADR-141.

**Conversation LEARNING# fields (in addition to the shared learning shape):**

| Field | Type | Description |
|-------|------|-------------|
| `record_type` | string | Constant `coach_learning` |
| `channel` | string | Constant `conversation` (the evaluator's data path stamps `data`) |
| `source` | string | Constant `conversation` |
| `evaluation_type` | string | Constant `conversation_calibration` |
| `status` | string | Constant `insight` — deliberately outside `confirmed`/`refuted`, so no hit-rate surface can absorb it |
| `subdomain` | string | The re-graded subdomain (normalized slug; reuse the evaluator vocabulary where it fits) |
| `takeaway` | string | What the coach learned — tight paraphrase, max 600 chars |
| `checkin_id` | string | The full `CHECKIN#...` sk this learning derives from (ADR-104 attribution BY ID) |
| `question` | string | The question that was asked (trimmed) |
| `answer_quote` | string | VERBATIM excerpt of Matthew's stored answer (validated substring, max 280 chars) — Matthew-private; public surfaces filter `channel=conversation` |
| `confidence_direction` | string | `up` \| `down` \| `hold` |
| `confidence_weight` | number | The applied pseudo-observation weight (0 when `hold`; clamped 0.1–1.0) |
| `created_at` | string | ISO timestamp |
| `cycle` | number | Experiment cycle at write time (fail-soft absent) |

**CONFIDENCE#{subdomain} provenance fields added by ADR-141** (both write paths):

| Field | Type | Description |
|-------|------|-------------|
| `source` | string | Channel of the LAST update: `data` (coach-prediction-evaluator) or `conversation` (coach_calibration) |
| `last_checkin_id` | string | The check-in behind the last conversational move (conversation path only) |
| `conversation_alpha` | number | Running conversational contribution to `alpha` (carried forward by the data path's full-item put) |
| `conversation_beta` | number | Running conversational contribution to `beta_param` |

### Ensemble Digest

**pk:** `USER#matthew#SOURCE#ENSEMBLE#digest`
**sk:** `CYCLE#{date}` (e.g. `CYCLE#2026-04-06`)

Cross-coach synthesis produced by `coach-ensemble-digest` Lambda. Identifies agreements, disagreements, and emergent themes across all 8 coaches.

| Field | Type | Description |
|-------|------|-------------|
| `cycle_date` | string | YYYY-MM-DD |
| `coach_count` | number | Coaches contributing to this digest |
| `consensus_themes` | list | Themes where multiple coaches agree |
| `disagreements` | list | Active cross-coach disagreements |
| `influence_scores` | map | Per-coach influence weight this cycle |
| `emergent_signals` | list | Patterns visible only in cross-coach view |
| `generated_at` | string | ISO timestamp |

### Ensemble Influence Graph

**pk:** `USER#matthew#SOURCE#ENSEMBLE#influence_graph`
**sk:** `CONFIG#v1`

Static configuration for how coaches influence each other's analyses. Loaded from `config/coaches/influence_graph.json`.

| Field | Type | Description |
|-------|------|-------------|
| `version` | string | Config version |
| `edges` | list | Directed influence edges: `{from_coach, to_coach, weight, relationship}` |
| `updated_at` | string | ISO timestamp |

### Ensemble Disagreements

**pk:** `USER#matthew#SOURCE#ENSEMBLE#disagreements`
**sk:** `ACTIVE#{slug}` (e.g. `ACTIVE#sleep-vs-training-volume`)

Tracks active cross-coach disagreements until resolved.

| Field | Type | Description |
|-------|------|-------------|
| `slug` | string | URL-safe disagreement identifier |
| `coaches_involved` | list | Coach IDs on each side |
| `topic` | string | What they disagree about |
| `positions` | map | Per-coach position summary |
| `evidence` | map | Per-coach supporting evidence |
| `status` | string | `active` / `resolved` |
| `opened_date` | string | YYYY-MM-DD first detected |
| `resolved_date` | string | YYYY-MM-DD resolution (null if active) |
| `resolution` | string | How it was resolved (null if active) |

### Narrative Arc

**pk:** `USER#matthew#SOURCE#NARRATIVE#arc`

Tracks the overarching narrative arc across coach generations.

| SK | Purpose |
|----|---------|
| `STATE#current` | Current arc state (active arc, phase, momentum) |
| `HISTORY#{date}` | Daily arc state snapshot |

**STATE#current fields:**

| Field | Type | Description |
|-------|------|-------------|
| `active_arc` | string | Current narrative arc identifier |
| `arc_phase` | string | Phase within arc (e.g. `rising_action`, `plateau`, `breakthrough`) |
| `momentum` | number | -1.0 to 1.0 narrative momentum |
| `arc_start_date` | string | YYYY-MM-DD arc began |
| `key_themes` | list | Dominant themes in current arc |
| `updated_at` | string | ISO timestamp |

**HISTORY#{date} fields:**

| Field | Type | Description |
|-------|------|-------------|
| `date` | string | YYYY-MM-DD |
| `arc` | string | Arc identifier at this date |
| `phase` | string | Phase at this date |
| `momentum` | number | Momentum value |
| `snapshot_at` | string | ISO timestamp |

### Coach Computation Results

**pk:** `USER#matthew#SOURCE#COACH#computation`
**sk:** `RESULTS#{date}` (e.g. `RESULTS#2026-04-06`)

Pre-computed metrics written by `coach-computation-engine`. EWMA smoothing, seasonal adjustments, and anomaly detection results consumed by all coach Lambdas.

| Field | Type | Description |
|-------|------|-------------|
| `date` | string | YYYY-MM-DD |
| `metrics` | map | Per-coach metric bundles (keyed by coach_id) |
| `ewma_state` | map | Current EWMA state for each tracked metric |
| `seasonal_adjustments` | map | Applied seasonal adjustment factors |
| `anomalies_detected` | list | Metrics flagging as anomalous this cycle |
| `computation_version` | string | Engine version |
| `computed_at` | string | ISO timestamp |

**Example record:**
```json
{
  "pk": "USER#matthew#SOURCE#COACH#computation",
  "sk": "RESULTS#2026-04-06",
  "date": "2026-04-06",
  "metrics": {
    "sleep_coach": {"hrv_ewma": 62.3, "sleep_duration_ewma": 7.1, "anomaly_flags": []},
    "nutrition_coach": {"protein_ewma": 168.5, "calorie_ewma": 2150, "anomaly_flags": ["fiber_low"]}
  },
  "computed_at": "2026-04-06T13:55:00Z"
}
```

---

## Intelligence Layer V2 Partitions (v6.4.0)

### Coach Actions (`SOURCE#coach_actions`)

**pk:** `USER#matthew`
**sk:** `SOURCE#coach_actions#{action_id}` (action_id = `{date}-{domain}`)

Tracks coach-issued actions with lifecycle: open → completed/expired/superseded.

| Field | Type | Description |
|-------|------|-------------|
| `action_id` | string | Unique action ID (`YYYY-MM-DD-domain`) |
| `coach_id` | string | Issuing coach (e.g., `glucose`, `physical`) |
| `domain` | string | Domain (sleep, nutrition, training, etc.) |
| `issued_date` | string | YYYY-MM-DD |
| `issued_week` | string | YYYY-WNN |
| `action_text` | string | The action recommendation |
| `status` | string | `open` / `completed` / `expired` / `superseded` |
| `completion_date` | string | When completed (null if open) |
| `completion_method` | string | `auto_detected` / `manual` / `expired` |
| `superseded_by` | string | action_id of replacement (null if active) |

### Intelligence Quality (`SOURCE#intelligence_quality`)

**pk:** `USER#matthew`
**sk:** `SOURCE#intelligence_quality#{date}#{coach_id}`

Post-generation validation results from the intelligence validator.

| Field | Type | Description |
|-------|------|-------------|
| `date` | string | Generation date |
| `coach_id` | string | Coach that was validated |
| `domain` | string | Coach's domain |
| `checks_run` | number | Number of validation checks executed |
| `errors` | number | Error-severity flags |
| `warnings` | number | Warning-severity flags |
| `flags` | list | `[{check, severity, detail, source_text}]` |
| `validated_at` | string | ISO timestamp |

---

## Aggregation Behavior

The MCP server automatically switches from raw daily records to monthly aggregates when a requested date window exceeds 90 days (`RAW_DAY_LIMIT = 90`). This keeps response payloads manageable and costs low.

---

**Verified:** 2026-06-06 — L-08 line-by-line cross-check of all per-source tables against lambdas/ingestion/* (see CHANGELOG v8.3.1).


### ADR-058: Phase attribute

Every DDB item under `USER#matthew#SOURCE#*` carries an optional `phase` attribute:

| Value         | Meaning                                                          |
|---------------|------------------------------------------------------------------|
| `experiment`  | Record dated on or after EXPERIMENT_START_DATE (currently 2026-09-06). |
| `pilot`       | Record dated before EXPERIMENT_START_DATE.                       |
| (unset)       | Cross-phase identity record: profile, config, subscribers, genome, field_notes, baseline_snapshot, re_entry. |

Records under wipe-list partitions (chronicle, coach_threads, predictions, hypotheses,
decisions, insights, challenges, experiments, character_sheet, habit_scores, certain
platform_memory categories) additionally carry `tombstone=true`, `tombstoned_at`,
`tombstoned_reason` after the §5 wipe. `hidden=true` on chronicle items specifically.

Read-path filtering is supplied by `lambdas/experiment/phase_filter.py::with_phase_filter()`.

---

## ROUTINE# Partition (ADR-066, 2026-05-31)

Hevy routine write-loop IR (system of record). Versioned, audit-replayable, indexed by random platform UUID.

### Per-routine items

| pk | sk | Notes |
|---|---|---|
| `USER#matthew#ROUTINE#<routine_id>` | `VERSION#<padded_version>` (e.g. `VERSION#000001`) | Immutable history item. `attribute_not_exists` ConditionExpression on write so concurrent first-writes can't collide. |
| `USER#matthew#ROUTINE#<routine_id>` | `VERSION#current` | Mutable pointer to the latest version; overwritten on every version bump. |

`routine_id` is a 32-char hex UUID assigned by the platform on `draft`/cron-generation; stable across all versions of that routine.

### ID-map items (platform ↔ Hevy)

| pk | sk | Fields | Notes |
|---|---|---|---|
| `USER#matthew#SOURCE#hevy_id_map` | `PLATFORM#<routine_id>` | `hevy_routine_id` | Forward lookup: the routine's Hevy routine. Written with the reverse row in ONE transaction (#6381). |
| `USER#matthew#SOURCE#hevy_id_map` | `HEVY#<hevy_routine_id>` | `routine_id`, `committed_at` (ISO-8601 UTC push time), `previous_routine_id` (only when the row changed hands) | Reverse lookup (`adherence_calc`): the LATEST routine committed to this Hevy routine — a write whose `committed_at` is older than the row's is refused (`RoutineConflict`). Rows before #6381 carry no `committed_at` and were first-link-wins; `scripts/backfill_hevy_identity_6371.py` repairs them. |
| `USER#matthew#SOURCE#hevy_id_map` | `PENDING#<routine_id>` | `title` (the rendered title the create sent), `body_hash` (16-hex sha256 of the create body), `started_at` (ISO-8601 UTC, the first POST of an unlanded series), `attempt_at` (ISO-8601 UTC, the compare-and-set token), `created_hevy_routine_id` (once the POST returned an id, or Hevy's 4xx-but-created orphan), `ttl` (14 days) | #6465 pending-push row (`routine_identity.create_once`, writer `routine_repo.put_pending_push`; both commit paths): written BEFORE the create POST by a conditional put (`attribute_not_exists(sk)`, or `attempt_at = :a` on a replay), so a replay links the routine by id, or — when the response was lost — runs a strict title walk over every page. Carries no `routine_id`/`hevy_routine_id` field, so the id-map readers (PLATFORM#/HEVY# and the regrade backfill's link scan) never read it as a link. |

### Versioned-item fields (selected — full shape in `lambdas/training/routine_ir.py:RoutineSpec`)

| Field | Type | Notes |
|---|---|---|
| `schema_version` | int | Pinned to `IR_SCHEMA_VERSION = 1`. Bumps require write-side migration. |
| `version` | int | Monotonic per `routine_id`. |
| `parent_version` | int \| null | Lineage. `null` on first write. |
| `target_date` | ISO date | The day this routine is for. |
| `archetype` | string | `upper` \| `lower` \| `full` \| `aerobic` \| `mobility` \| `rest`. |
| `variant` | string | `ideal` \| `floor` \| `re_entry`. |
| `status` | string | `draft` \| `active` \| `unverified` (pushed, but the readback did not show the write — #3718/#6385) \| `archived` \| `superseded` (shares another routine's Hevy routine; never committed again, its Hevy link never carried to a re-draft — #6371). |
| `sibling_routine_id` | string \| null | Pairs ideal ↔ floor. |
| `exercises[]` | list | Each has `movement_key`, `sets[]`, `joint_friendly_score`, `skill_tier`, `rationale_tag`. |
| `budget_used` | map | `muscle -> set_count`. |
| `inputs_snapshot` | map | Volume/recovery/ACWR/z2/landmarks_hash/catalog_hash at generation time — replayable audit trail. |
| `inputs_snapshot.readiness_inputs` | map | What the draft's readiness inputs were read from (#6461, `training.generator_inputs` — the one reader every writer calls; absent while the exercise library is proposed and on inputs a caller built itself): one entry per input (`recovery_tier`, `sleep_hours`, `acwr_flag`, `volume_7d`, `days_since_last_workout`, `red_days`, `medical_stop_lines`, `hrv_trend`, `rhr_trend`, `steps_by_day`, `aerobic_record`, `weights_by_day`) = `{state: measured \| absent \| read_failed \| caller_supplied, detail, as_of?, forward_dated?, band?, direction?, days?, lower_bound?}`. A Whoop morning dated before the session day is `forward_dated: true`; scores are stored as a band, never a number. Owner-only (the ROUTINE# partition). |
| `inputs_snapshot.cardio_plan` | map | The cardio menu's placement for this routine (#5076, `training.cardio_cues`): `kinds` (one menu kind per cardio block), `week_kinds_before` (this week's performed kinds — a ride whose own note names no kind counts as the kind the routine he performed prescribed, joined on the workout's `hevy_routine_id`; #5076 follow-up), `charter_version`, and `movement_minutes` (int) — the gym cardio minutes the routine adds to the day's steps/movement goal (`steps.gym_cardio_minutes_count_toward_movement`; read by #5056). Each block's own dose (`level`/`mph` or `incline_pct`/`mph`, `rpe`, `dose_reason`, and `level_basis` — where the base level came from; `the level his last ride's routine prescribed` when his last ride's note named no level and the level is the base of the routine he performed, joined on its `hevy_routine_id`, #5076 box 2) is on `inputs_snapshot.cardio_notes[]`, with `off_default` — `{reason, charter}` naming why the block is not the menu's default incline walk and the charter key that makes it so (`charter` null = an author-fixed machine), or null when it is the walk. |
| `inputs_snapshot.step_due` | list or map | The stall rule's step on a draft_custom routine (#5057, `mcp.draft_custom_session.attach_step_due` → `training.load_progression.stall_step`; thresholds from charter `progression.stall_rule`): one entry per block where the step is due — `movement_key`, `carried` (bool: the authored block already holds the step — heaviest non-warm-up load and the rep range's bottom), `basis`, `trigger`, `step_kind` (`reps`/`load`), `from_load_kg`, `from_reps`, `next_load_kg`, `next_reps`, `dates` (the qualifying exposures), `rpe_basis` (`self-reported`), `reason`, `charter_version`. `[]` when no step is due; `{status: "failed", error}` when the history read failed (fail-soft — the draft is never lost). The loads are the caller's verbatim (ADR-069): an uncarried step is named in the exercise note, never written. |
| `inputs_snapshot.charter_version` | string | The training charter version (`config/training_charter.json` `version`, via `training_charter.charter_version()`) the plan was drafted under (#5085); stamped by `routine_repo.draft_versioned` on every draft/draft_custom/predraft routine. Copied to the `nightly_predraft.charter_version` marker field (below) and to the `routine_spec_ledger.build_spec` row's `charter_version` (the committed-routine spec in S3, `schema_version` 1; the same row also carries a `departure_reason` key, below). `null` on routines drafted before the stamp. |
| `inputs_snapshot.progression_basis` | map | The engine's own progression record (#5762, `training.progression_record.stamp`; stamped by `routine_repo.draft_versioned` on every drafted routine, fail-soft — a failed build stores `{status: failed, error}`): `recorded_by` and `movements` = `{movement_key: {basis, step_due, applied, source, template_id, trigger?, step_kind?, next_load_kg?, next_reps?, reason?, load_convention?}}`. `basis` is one of the charter's `progression.bases` (`floor_raise` \| `hold` \| `step` \| `re_entry`, `load_progression.BASES`) or null when the engine applied none (a `draft_custom` block, `source: chat_authored` — its loads are the caller's, ADR-069); `step_due` is true for the stall rule's step (#5057); `applied` is true when the draft's working sets carry the engine's load. Built from `load_floors.movements[*].progression` (generator) and `step_due` (chat). No new key: a field of the existing versioned rows. Read by `progression_record.block_progression` (the `/training-review` retro's progression cells) and `panel_rubric.plan_features` (the weekly double-progression criterion); a routine drafted before #5762 is derived from the same fields (`record_of`, `recorded: false`). |
| `inputs_snapshot.departure_reason` | string or null | Why a `draft_custom` routine departs from the engine's `draft` (#5055): REQUIRED on `manage_hevy_routine draft_custom` (refused `DEPARTURE_REASON_REQUIRED` when missing or under 12 chars), whitespace-normalised, 12 or more chars (`mcp/draft_custom_session.py`). Absent/`null` on engine drafts and predrafts. Copied to the `routine_spec_ledger.build_spec` row's `departure_reason` key (S3, `schema_version` 1). Owner-only like the rest of the ROUTINE# IR. |
| `inputs_snapshot.nightly_predraft` | map | The nightly predraft marker (`mcp/nightly_predraft.py`, #5085 adds `charter_version`): `engine`, `role` (primary/sibling), `primary_routine_id`, `drafted_at`, `session_label`, `session_role`, `sequence_index` (#5795: the sequence slot drafted — the sweep archives the draft `sequence_done` once that slot is credited; `archived.credited_before` records the count it saw), `optional`, `seam`, and `charter_version` (the version that drafted it; same value as `inputs_snapshot.charter_version`). |
| `inputs_snapshot.rpe_calibration` | map | The RPE calibration set (#5797, owner ruling 2026-11-11; rules: charter `calibration.rpe`; built by `training.rpe_calibration.mark_session` on the program ideal): `marks` (one per calibrated exposure: `movement_key`, `template_id`, `exposure`, `target_reps` = the row's top rep, `set` = the working-set ordinal), `skipped` (eligible movement -> why no set today), `line` (the note line) and `report` (per eligible movement and pooled: the paired sets, `n`, `mean_error_rir`, `sd_rir`, `state` absent/descriptive/estimated, `interval`, `adjusts`). The `routine_index` row carries `marks` too (ints and strings only), so `exercise_history.load_history_indexes` joins them to the performed set by `hevy_routine_id` in one Query and stamps `calibration` (the pair) on that history session. Owner-only, like the rest of the IR. |
| `inputs_snapshot.pain_excluded` | map | What this draft kept out for pain (#6469, `training.pain_return`; the engine draft carries it on its live mark, `inputs_snapshot.session_prescription.live_session.pain_excluded`, the chat draft at the top level): template id (or catalog key) -> why — the live joint rule's `avoid` flags and every lift they routed or skipped, the session fit's `pain`/`discomfort` swaps and skips, the chat draft's joint rule (`live_custom`). `routine_repo.versioned_items` copies the ids, plus stage 2's standing joints-critic pain vetoes (`inputs_snapshot.critics`), onto the `routine_index` row as `pain_excluded` (a list; `[]` = recorded, nothing kept out). A draft without the field (written before #6469, a shadow draft) writes no index field, and its day reads UNRECORDED to the per-lift return ramp, never "no pain". Owner-only, like the rest of the IR. |
| `rationale` | list[string] | Human-readable log of why each block was chosen. |
| `caps` | map | `total_sets`, `session_minutes`, `weekly_volume_per_muscle`. Hard asserts in the generator. |
| `hevy_routine_id` | string \| null | Populated on push; null while local draft. |
| `hevy_updated_at` | ISO8601 \| null | Last value Hevy returned. Drives GET-before-PUT conflict guard. |
| `hevy_pushed_at` | ISO8601 \| null | When we last sent the body to Hevy. |
| `hevy_folder_id` | int \| null | Hevy routine folder. Immutable post-create per Hevy API (`folder_id` is absent from PUT body). |

### Retention

Indefinite — mirrors the `decisions` partition stance. The IR is the only audit trail of "what was programmed when, and why." Routines may be marked `status=archived` (title-only rename in Hevy to `[archived <day>] …`; Hevy has no DELETE and the API cannot move a routine between folders — the Archive folder is only ensured for a hand-drag, #6474), but their IR history stays.
