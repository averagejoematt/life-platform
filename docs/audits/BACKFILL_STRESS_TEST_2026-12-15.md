# Backfill stress test (#6679), 2026-12-15

Dates, counts, field names and verdicts only. Measured values are held privately, off-repo.

## Method

Read-only, run 2026-12-15. Every partition named in `lambdas/ingestion/source_registry.py` (plus the derived
`macrofactor_meals` and `macrofactor_workouts`) was read in full with a DynamoDB Query on
`USER#matthew#SOURCE#{source}`. Each source was checked five ways. (1) Coverage: first and last date, rows per month,
gaps longer than 3 days. (2) Provenance: rows grouped by `ingested_at`/`captured_at`, then the dates reconciled
against the source's `raw_layout` prefix in S3. (3) Templating: distinct values, runs of identical values, repeated
day signatures. (4) Range and unit checks. (5) Cross-source agreement on the same date, reported as an agreement
rate over every overlapping date, split into pilot (< 2026-03-30) and experiment windows. No vendor API was called.
The Withings row restates the vendor read made by `deploy/backfill_withings_6679.py` (dry run); it was not re-derived here.
Each finding below is marked as evidence or inference.

## Per-source table

| source | coverage | provenance | synthetic | range/units | cross-source | verdict | reason |
|---|---|---|---|---|---|---|---|
| withings | 2012-06-04..; 3 vendor days missing (2025-12-31, 2026-01-05, 2026-01-20) | 2026-02-21 bulk import; raw lacks the same 3 dates | no | 19 rows lack the weight the vendor holds (the import kept one measure group per day) | vs apple_health weight: 99% within 1 lb (1,108 pilot days); Apple holds a 2026-01-19 weigh-in | **FAIL** | lossy bulk import, not truncated: history starts 2012-06-04 as the vendor's does; repair is `deploy/backfill_withings_6679.py` |
| macrofactor | 2025-11-24..; real-data gaps match missing CSV uploads | 90 rows share one hand-written stamp `2026-02-22T23:00:00Z`; no CSV backs them | **yes, confirmed**: replaying `seeds/seed_macrofactor_mock.py` (seed 42) reproduces 90/90 rows exactly | n/a | contradicted by a private source on the same dates (figures withheld) | **FAIL** | 2025-11-24..2026-02-21 is mock data, not logged intake |
| macrofactor_meals (derived) | 2025-11-24..2026-06-18 | derived 2026-06-19 | inherits: 668 of 780 rows sit on mock dates | n/a | n/a | **FAIL** | built from the mock rows |
| garmin | 2022-04-25..2026-06-15, near-daily | 1,304 rows 2026-02-23 bulk; raw 1,406 dates = DDB 1:1, but raw holds parsed values only | sentinel/default, not template | `hrv_weekly_average` = 511 (sentinel) on 96/143 rows; `garmin_chronic_load` one constant on 145/146; `garmin_acute_load` 0 on 111/146; `recovery_time_hours` > 96 on 28/143 (likely minutes) | pilot `sleep_duration_seconds` vs Whoop: 10% within 1 h (n=272); RHR vs Whoop 55% within 3 bpm | **FLAG** | vendor sentinels and defaults stored as measurements |
| apple_health | 2012-06-03..; daily from 2016 | 3,864 rows 2026-02-22 bulk; raw has 3,864 per-day parsed objects; the original export.xml is not retained | no | `spo2_pct` stored 0–1 (1,235 rows) beside `spo2_pct_apple` 0–100 (140 rows); `body_fat_pct` 0–1 (255 rows); `basal_calories` implausibly high on 1,068 days; 2 RHR outliers (2020-12-01/02) | steps vs Garmin: 16% within 15% (n=1,356), no stable ratio | **FLAG** | mixed units; aggregate double-counting suspected (inference) |
| strava | 2009-05-27..; sparse before 2020 | 1,162 rows 2026-02-22 bulk; raw 1,173 dates = DDB 1:1 | no | 66 days store one session twice (65 = Hevy + WHOOP uploads); day totals include the duplicate on all 66 | n/a | **FLAG** | day-level totals double-count echoed uploads |
| whoop | 2020-03-20..; 14 gaps > 3 d (max 23 d) | pilot rows unstamped; raw sleep 2,199 dates, 372 without DDB sleep: sample of 40 = 38 empty + 2 nap-only | no | in range (1 outlier row 2022-01-14) | vs Eight Sleep same-night: 88% within 1 h pilot / 79% experiment; vs Apple-mirrored WHOOP: 92% within 15 min (n=1,261) | **PASS** | backfill matches the vendor's own HealthKit copy |
| eightsleep | 2023-07-23..; 8 gaps > 3 d (max 13 d) | 824 rows 2026-02-22 bulk; raw 882: 44 orphans are all off-by-one duplicates of an existing night (44/44) | no | in range (1 HRV outlier 2026-10-11) | vs Apple-mirrored Eight Sleep: 92% within 15 min (n=828) | **PASS** | complete and consistent |
| hevy | 2021-04-12..; gap 2025-11-08 → 2026-05 | 561 workout rows ↔ 561 raw UUID objects, 1:1; 421 legacy day rows (one stamp) all tombstoned | no | n/a | gap overlaps 10 days of lifting logged in MacroFactor | **PASS** | gap is a logging-app switch (inference from that overlap) |
| food_delivery (private) | withheld | one CSV import; CSV rows = DDB rows exactly | no | n/a | see macrofactor | **PASS** | private source: dates and figures withheld |
| measurements (tape) | 2 sessions: 2026-03-29, 2026-09-06 | session 1 seeded by script, session 2 from its import CSV; no unprocessed import, no pending write | no | n/a | n/a | **PASS** | the ~100-day gap is real: no session was captured |
| habitify | 2026-02-23.. (no history import) | first 35 rows (2026-02-23..03-30) have no `ingested_at` and no raw object | no | n/a | sampled raw day agrees with DDB | **FLAG** (low) | 35 rows untraceable; all-zero runs are unlogged days |
| todoist | 2022-03-17.. | 2026-02-22 bulk; raw 347 dates = DDB 1:1 | no | n/a | n/a | **PASS** | |
| notion (journal) | 2023-12-19.., sparse | vendor `created_at` on every row; 11 raw objects | no | n/a | n/a | **PASS** | gaps are behaviour |
| labs / dexa | 2019..2026 | 7 of 8 lab draws and both scans hand-seeded; no source document in the raw zone | no | n/a | n/a | **FLAG** (low) | unbacked provenance (already noted in registry for DEXA) |

## Issue leads: outcomes

- **MacroFactor Dec 2025 looks templated: CONFIRMED synthetic.** Evidence: the 90-row stamp group, the 2026-03-06
  commit that added `seeds/seed_macrofactor_mock.py`, and an offline replay of that script matching 90/90 rows.
- **Garmin `hrv_weekly_average` out of range: CONFIRMED.** It is the value 511, a sentinel, on 96 rows. The load
  constants are also confirmed (145/146 and 111/146 rows). That they are device defaults is inference.
- **Sleep 2025-12-15, Whoop vs Eight Sleep > 3 h: the attribution-offset hypothesis is REFUTED.** Both sources key
  by wake date (2,060/2,103 and 1,055/1,102 rows). Same-key agreement is 88%, and ±1 day drops it to about 50%
  with zero start-time matches. That night both starts are 2 minutes apart, and Apple's mirrored copies reproduce
  both vendors' figures. So the two devices genuinely disagree. It is one of 51 such nights.
- **apple_health `spo2_pct` as a fraction: CONFIRMED** (1,235 rows), and `body_fat_pct` has the same problem.
- **Tape ~100-day gap: REAL.** Every import object and the pending-writes queue are accounted for.

## Proposed child issues

1. **MacroFactor 2025-11-24..2026-02-21 is mock seed data: remove or tag it, and its derived meals**
   - 90 `macrofactor` rows carry `ingested_at` 2026-02-22T23:00:00Z. Replaying `seeds/seed_macrofactor_mock.py` reproduces all 90.
   - 668 `macrofactor_meals` rows were derived from them. No reader excludes them today.
   - Remove them, or stamp them `synthetic: true` with every reader filtering on the stamp. Dry run first.
   - *Acceptance:* a query for those 90 dates returns no untagged row. `get_nutrition` and the meal layer return "outside coverage" for the window. A test with a synthetic-tagged fixture row proves readers skip it.

2. **Garmin: stored sentinels and defaults read as measurements**
   - `hrv_weekly_average` = 511 on 96 rows. `garmin_chronic_load`/`garmin_acute_load` are constant on most rows.
   - `recovery_time_hours` exceeds the 96 h device maximum on 28 rows, so it is probably minutes.
   - Null or tag the sentinel and default values. Confirm the recovery-time unit before converting it.
   - *Acceptance:* no `hrv_weekly_average` outside a physiological ms range. Constant-load rows are tagged. The unit decision is recorded with its evidence.

3. **apple_health: normalise fraction-scaled percent fields**
   - `spo2_pct` (1,235 rows) and `body_fat_pct` (255 rows) are stored 0–1. `spo2_pct_apple` is stored 0–100.
   - Pick one scale per field name and migrate idempotently, or rename the field to say it is a fraction.
   - *Acceptance:* every `*_pct` field in the partition is on a 0–100 scale (a range check over the full partition passes). A unit test pins the writer.

4. **apple_health bulk-export aggregates: basal/active energy and steps look multi-source summed**
   - `basal_calories` is implausibly high on 1,068 days, and one value repeats on 48 days in 2022.
   - Steps agree with Garmin within 15% on only 16% of 1,356 days.
   - Separately, live-window basal medians for 2026-05..10 are partial-day.
   - *Acceptance:* a per-source breakdown for a sample of the flagged days shows whether sources were summed. The affected days are corrected or tagged, and the live partial-day basal has its own finding.

5. **Strava day totals double-count echoed uploads**
   - On 66 days one session appears twice (65 are Hevy + WHOOP uploads of the same start and elapsed time).
   - `total_moving_time_seconds`/`activity_count` include the duplicate.
   - Dedup at the day-total level the same way activity-level readers already do.
   - *Acceptance:* a full-partition check finds no day whose total includes two activities with the same start and elapsed time, and a test fixture covers the echo case.

6. **(Low) Provenance gaps: habitify 2026-02-23..03-30 rows, hand-seeded labs/DEXA**
   - 35 habitify rows have no `ingested_at` and no raw object.
   - 7 lab draws and 2 DEXA scans were seeded by script with no source document archived.
   - Stamp them `provenance: seeded|unarchived` so coverage metadata (#6679 Bug 2) can report them. Owner-held documents can be back-archived later.
   - *Acceptance:* every row in these partitions carries an ingestion or provenance stamp.

Out of scope here and already tracked by #6679: Withings repair, and coverage metadata in the MCP tools.
