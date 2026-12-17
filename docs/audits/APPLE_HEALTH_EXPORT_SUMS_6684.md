# Apple Health export day sums and the live partial-day basal — #6684

Investigated 2026-12-15/16, read-only: DynamoDB Query on `USER#matthew#SOURCE#apple_health`, S3 List/Get/Head on the
raw zone, git history. Parent: #6679 (`docs/audits/BACKFILL_STRESS_TEST_2026-12-15.md`, proposed child 4). This page
gives counts, dates and field names only. No measured value is quoted.

## Verdict

| Question | Verdict | Basis |
|---|---|---|
| Were the bulk-import aggregates summed across sources? | **Yes, for every summed field.** | Evidence: the parser code (below) |
| Can the stored days be corrected from data the platform holds? | **No.** | Evidence: the raw objects hold only day sums, and the export is gone |
| Did more than one source write the same type on the flagged days? | Very likely, but not provable per day | Inference (below) |
| Is the live partial-day basal (2026-05..10) a writer bug? | **No.** It is a separate class, filed as #6692 | Evidence: the archive replay (below) |

## 1. The bulk import summed every writer

**Which rows.** Two runs parsed a native Apple Health `export.xml` into this partition:

- **The 2026-02-22 bulk import.** 3,864 rows, 2012-06-03..2026-02-21, stamped `ingested_at` 2026-02-22T03.
  Its raw copies are `raw/apple_health/` (3,864 objects) and `raw/matthew/apple_health/` (an identical copy, plus
  the next run's 7).
- **The 2026-06-20 one-time import.** 7 rows, 2026-06-14..20, stamped `ingested_at` 2026-06-20T17.

All 3,871 rows carry the same `ingested_at` as a raw export object for their date. The parser stamped both from one
clock read, so this proves which run wrote each row.

**The code.** The writer was `backfill_apple_health.py` / `apple_health_lambda.py` from the initial commit
(6d63d22e2). The June run reused `apple_health_lambda.process_xml`, which by 5f689a62b was unchanged in this respect.
For every `<Record>` whose type maps to a summed field it did:

    day_sums[start_date][field] += value

It had no `sourceName` filter and no overlap removal. The summed set (`SUM_TYPES`) contains:

- `steps`, `active_calories`, `basal_calories`, `flights_climbed`
- the walking/running and cycling distances (swimming and snow were added in June)
- 30 `nutrition_*` totals

An export holds every sample from every app with HealthKit write access. Apple's own day totals take one source per
interval; they do not add the writers together. So on any day where two writers recorded the same type, the stored
value is their total. The repo recorded this itself on 2026-05-02: `backfill_apple_health_export_v16.py` v16.1 says
"Naive summation produces 2x-30x inflated values" and adds source priority. But that fix re-imported only a 32-day
window (April 2026). The 3,871 rows above were never redone.

Averaged fields (`heart_rate`, gait, `spo2_pct`, `body_fat_pct`) are not part of this class. The percent fields are
#6683's.

## 2. Why the days cannot be re-derived

- **The raw objects keep only the parsed day sums.** A key union over all 3,864 objects finds no per-source field
  for any summed type. The only per-source data in them is `sleep_records[].source` and `workouts[].source`.
- **The export itself is gone.** `imports/apple_health/export.xml` is 0 B, and the `processed/*.xml.gz` objects are
  a 662 B DTD header each (stress test, #6679).

## 3. Whether several sources wrote on the flagged days (inference)

- Workouts in the export rows name these writer apps:
  - an Apple Watch: 2019 and 2021
  - Garmin Connect: 2022 to 2024
  - WHOOP: 2022 to 2024
  - Strava, Hevy, Strong and others
- Sleep records name WHOOP, Eight Sleep, Garmin Connect and the phone.
- Each of these apps can write steps or energy into HealthKit. The watch and Garmin Connect do so routinely.
- Writer presence does not separate the flagged days from the rest. A non-phone writer appears on 60% of the
  basal days above the stress test's plausibility bar and on 60% of those below it. So these records cannot show,
  day by day, how many sources wrote basal energy. That is the per-source breakdown the issue asks for, and it is
  not recoverable from what the platform holds.
- One basal value recurs on 48 days (2022-06-09..2022-08-26). That suggests a writer posting a fixed daily estimate.
- The stress test found steps agree with Garmin within 15% on only 16% of 1,356 days, with no stable ratio. That fits
  a varying number of summed writers.

## 4. What was done: tag, never delete

`deploy/tag_apple_health_export_sums_6684.py` works field by field:

- A field is listed in `aggregate_unreliable_fields` only when its stored value equals the parser's value in the raw
  object carrying the row's own `ingested_at`.
- A field the live webhook has since replaced is not listed.
- The tag also sets `aggregate_unreliable_reason` = `export_multi_source_sum_6684` and `aggregate_unreliable_at`.
- Nothing is changed or removed.

The read seam then hides the listed fields from every generic reader (`common.apple_health_export_sums`; the rule is
in `docs/SCHEMA.md` § apple_health).

**Dry run, 2026-12-16** (read-only; 4,161 day rows; 7,735 raw export objects read):

| | rows |
|---|---|
| Rows the two imports wrote | 3,871 (2012-06-03..2026-06-20) |
| To tag | **3,746** |
| No summed field from the export | 125 (123 early days with no summed field at all; 2 with every summed field replaced since) |

| Field | Rows tagged |
|---|---|
| `steps` | 3,604 |
| `distance_walk_run_miles` | 3,616 |
| `flights_climbed` | 3,092 |
| `basal_calories` | 2,476 |
| `active_calories` | 2,053 |
| `distance_cycling_miles` | 99 |
| each `nutrition_*` total | 49–353 |

Tagged rows per year: 2015 115, 2016 287, 2017–2019 365 each, 2020 366, 2021–2023 365 each, 2024 366, 2025 365,
2026 57.

Fields left untagged because a later writer replaced them: `basal_calories` 68, `active_calories` 20, `steps` 17,
`flights_climbed` 14, `distance_walk_run_miles` 5. All of these are on rows from 2025-12 to 2026-02, plus 2026-06-20.

Apply is refused unless the counts are still 3,871 and 3,746. `--untag --apply` reverses it.

**Effect once applied.** Each tagged field reads as absent on these days:

- Steps resolve to the next source in `METRIC_TRUTH["steps"]`. That is Garmin from 2022-04-25; before that there is
  no value.
- Apple energy history before 2026-02-22 reads as missing, not as a number.

Live rows from 2026-02-22 onward are untouched, except the 7 June export rows.

## 5. The live partial-day basal is a separate class

The stress test's live-window basal medians (2026-05..10) were measured against the raw delivery archive
(`raw/matthew/health_auto_export/`, every delivery replayed, each reading counted once by source and timestamp):

**The writer is not leaving a running value unfinalised.** From 2026-07 to 2026-11 the stored `basal_calories`
equals the sum of the delivered readings on 152 of 153 days (within 2%). These rows were rebuilt or written under
#4628.

**What the phone delivered covered only part of each day until the watch.** Until 2026-10-17 the only source of
basal readings in the deliveries is the phone. Those readings span a monthly median of 11–14 UTC hours per day (May–September):

| | days with ≥ 23 h covered |
|---|---|
| 2026-05-01..2026-10-17, phone | 2 of 170 |
| from 2026-10-18 (`watch_first_day` 2026-10-17), watch | 40 of 44 |

The step happens on the first full day of the watch. Coverage also falls short in April. In that month, the rows the
v16.1 source-priority script re-imported from a later export (phone only) are higher than the phone's delivered sum
on 30 of 30 days. So the phone recorded more than the export app delivered (inference: the gap is in delivery, not
in the phone's sensing).

**2026-05-01..2026-06-13 was never rebuilt.** The #4628 rebuild started at 2026-06-26, and the owner ruled to leave
2026-06-21..25 as stored. Its premise was that incremental delivery began 2026-06-21, but the May deliveries are
already incremental slices. On the 49 non-export days 2026-05-01..2026-06-25, stored basal is below the delivered
sum on 47.

The #4628 replay (`scripts/hae_additive_backfill_4628.py`) stops on the first of 14 deliveries from
2026-05-16/17 that are encrypted under the deleted S3 CMK (`docs/audits/RAW_KMS_UNREADABLE_INVENTORY_2026-10.md`,
#4634). It does not skip them.

This is filed as its own issue, #6692; the #6684 change leaves it alone.
