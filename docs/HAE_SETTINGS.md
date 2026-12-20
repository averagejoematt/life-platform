# Health Auto Export: the expected phone configuration

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-12-19 (written from the owner's read-only phone inventory of 2026-12-07 and the webhook's own logs 2026-11-18 → 12-19, #6711)
> **Sources of truth:** the Health Auto Export (HAE) app on the owner's iPhone (the app is the only place these settings live; this page is the record to check it against) · `lambdas/ingestion/health_auto_export_lambda.py` (what the webhook does with each payload) · `lambdas/ingestion/source_registry.py` `apple_health.hae_datatypes` (the staleness bar each stream is held to)

HAE reads Apple Health on the phone and POSTs it to the platform's webhook. Nothing in the
repo can see the app's settings, so a phone-side change (a new automation, a widened date
range, a metric unticked) is invisible until a stream goes quiet. This page records the
configuration as it stood on 2026-12-07, so that the next phone change can be checked
against it. #4968 asked for it; #6711 wrote it.

**Nothing secret is recorded here.** The webhook URL, the `Authorization` header and every
other header are configured on the phone and are not written down in the repo. The key the
webhook checks lives in Secrets Manager under the `life-platform/` prefix.

## How a delivery reaches the platform

Phone (HAE automation) → API Gateway HTTP API `health-auto-export-api`, route `POST /ingest` →
Lambda `health-auto-export-webhook` → DynamoDB `SOURCE#apple_health` day rows, with the raw
payload archived to S3 under the `raw_layout` prefix that `source_registry.py` names.

- **Deliveries arrive only while the app is open.** The inventory found no background runs
  since 2026-11-07. Since then the app's own logs show only "App Foreground" and "Manual
  Export" runs. The webhook logs agree: requests arrive in bursts of one to a dozen within a
  few seconds, when the app is opened, and each automation that is due runs then. The time
  between two app opens is the delivery latency.
- **Each automation is an independent request.** One automation can fail for days while the
  others keep delivering. That is how the heart stream went dark for 23 days (2026-11-13 →
  12-04) with the `apple_health` partition fresh the whole time.
- **The webhook is append-only.** A reading already stored for a timestamp is kept, and a
  later delivery of a different value for the same timestamp is ignored
  (`source_registry.py` `upstream_changes`, owner ruling #4638). See "Resting heart rate is
  revised on the watch" below for the one place this matters.

## Settings common to all 11 automations

| Setting | Value |
|---|---|
| Enabled | On |
| Type / format / version | REST API · JSON · v2 |
| Notify on Cache Update | On |
| Notify When Run | Off |
| URL, Authorization, headers | Set on the phone; never recorded in the repo |
| Preferred Sources | Not opened during the inventory |

App-wide: export unit system Imperial with Localize Units on; Include Empty Dates off; Back up
to iCloud Drive on; Live Activities on for Workouts only. The iPhone's per-app settings for
HAE had Background App Refresh on and Health read access granted for Heart Rate, HRV and
Resting Heart Rate.

## The 11 automations

"Since Last Sync" sends everything dated after the automation's last successful sync. "Today"
sends the current day whole, every run. "Every" is the automation's own interval. With
background runs absent, that interval only decides whether an automation is due when the app
is next opened.

| Automation | Data type | Metrics | Date range | Summarise | Time grouping | Batch | Every | Timeout (s) |
|---|---|---|---|---|---|---|---|---|
| Health Data | Health Metrics | 46 | Since Last Sync | On | Default | On | 1 h | 43,200 |
| Workouts | Workouts (routes on, workout metrics on) | n/a | Today | n/a | Minutes | Off | 4 h | 60 |
| Mental | State of Mind | n/a | Since Last Sync | n/a | n/a | On | 4 h | 60 |
| Water | Health Metrics | 2 | Since Last Sync | On | Default | Off | 2 h | 60 |
| Activity | Health Metrics | 22 | Since Last Sync | On | Default | On | 1 h | 86,400 |
| Blood | Health Metrics | 4 | Since Last Sync | Off | n/a | On | 12 h | 300 |
| Mindful Minutes | Health Metrics | 1 | Since Last Sync | Off | n/a | On | 1 h | 300 |
| Vitamins | Health Metrics | 24 | Since Last Sync | Off | n/a | On | 1 h | 300 |
| Heart | Health Metrics | 3 | Since Last Sync | On | Default | On | 1 h | 43,200 |
| Step counts | Health Metrics | 2 | Since Last Sync | On | Default | On | 1 h | 300 |
| Watch | Workouts (routes on, workout metrics on) | n/a | Today | n/a | Minutes | On | 1 h | 300 |

Health Data alone has a daily reminder set (08:00). The intervals for Workouts, Blood and
Mindful Minutes come from an earlier pass the same evening; the later pass could not read
them.

### Metric sets

Every count matched the count the app shows. Names below are HAE's labels.

- **Heart (3):** Heart Rate, Heart Rate Variability, Resting Heart Rate.
- **Step counts (2):** Active Energy, Step Count.
- **Water (2):** Caffeine, Water.
- **Blood (4):** Blood Glucose, Blood Oxygen Saturation, Blood Pressure, and one selection
  kept out of this public page (it is in the owner's private inventory).
- **Mindful Minutes (1):** Mindful Minutes.
- **Activity (22):** Cycling Cadence, Cycling Distance, Cycling Functional Threshold Power,
  Cycling Power, Cycling Speed, Distance Downhill Snow Sports, Flights Climbed, Physical
  Effort, Running Ground Contact Time, Running Power, Running Speed, Running Stride Length,
  Running Vertical Oscillation, Swimming Distance, Swimming Stroke Count, Walking + Running
  Distance, Walking Asymmetry Percentage, Walking Double Support Percentage, Walking Heart Rate
  Average, Walking Speed, Walking Step Length, and one selection kept out of this page.
- **Vitamins (24):** Biotin, Calcium, Folate, Iodine, Iron, Magnesium, Manganese, Molybdenum,
  Niacin, Pantothenic Acid, Phosphorus, Potassium, Riboflavin, Selenium, Thiamin, Vitamin A,
  Vitamin B12, Vitamin B6, Vitamin C, Vitamin D, Vitamin E, Vitamin K, Zinc, and one selection
  kept out of this page. The app warns that this automation's settings "may prevent automated
  syncing", and its runs on 2026-12-07 returned "No data was found".
- **Health Data (46):** Apple Exercise Time, Apple Sleeping Wrist Temperature, Apple Stand
  Hour, Apple Stand Time, Basal Body Temperature, Biotin, Blood Oxygen Saturation, Body Fat Percentage, Body Mass
  Index, Body Temperature, Breathing Disturbances, Calcium, Carbohydrates, Cardio Recovery,
  Chloride, Cholesterol, Environmental Audio Exposure, Height, Lean Body Mass, Niacin, Number
  of Times Fallen, Polyunsaturated Fat, Potassium, Protein, Respiratory Rate, Resting Energy,
  Sleep Analysis, Sugar, Time in Daylight, Toothbrushing, Total Fat, UV Exposure, Underwater
  Depth, Underwater Temperature, Waist Circumference, Walking + Running Distance, Walking
  Asymmetry Percentage, Walking Heart Rate Average, Walking Speed, Walking Step Length,
  Weight, Wheelchair Distance, and four selections kept out of this page.

**Not selected anywhere:** VO2 Max, Dietary Energy, Fiber, Sodium, Apple Move Time, Recovery
HRV. VO2 Max feeds `vo2max` (the `watch_fitness` bar), so while it stays unselected that
field only moves when an Apple Health export is backfilled.

**Selected twice:** the walking metrics (Health Data and Activity); Biotin, Calcium, Niacin
and Potassium (Health Data and Vitamins); Blood Oxygen Saturation (Health Data and Blood);
and one more selection shared by Health Data and Blood. The webhook's per-reading timestamp
maps make a reading that arrives twice count once.

## The 413 failure mode

API Gateway hands the request body to the Lambda in one synchronous invoke, and a Lambda
synchronous invoke accepts at most **6 MB**. A larger request never reaches the function:
API Gateway answers **HTTP 413 "Request Entity Too Large"**. The Lambda logs nothing, and only
the API Gateway access log (`/aws/apigateway/health-auto-export-api`) records it.

Why it sticks: a "Since Last Sync" automation sends everything since its last *successful*
sync. Once one catch-up is over the cap, every retry carries the same data plus whatever
arrived since, so it is rejected again and the sync point never advances. A short gap turns
into a permanent one.

What the logs show (2026-11-18 → 12-15 Pacific; the access log keeps 30 days):

- 98 of 358 requests were 413s. They ran at about one per app-open burst from 11-20 to 12-04,
  then 39 of 49 on 12-05, then none from 12-06 on.
- Not one heart payload (HRV / resting HR / HR) was accepted between the start of retention
  and 2026-12-05 18:59. Sixteen were accepted from then to 12-14.
- Heart payloads are the largest the webhook receives. The five largest accepted deliveries
  were all heart, up to about 2.5 MB after a gap of about 22 hours since the previous one. At
  that rate (an inference, not a measured threshold), **a heart stall of roughly two and a
  half days is enough to push its catch-up past the cap.** That is why the heart streams carry
  a 2-day bar.
- The app logged one Heart 413 (2026-12-04 17:32) that has no matching 413 line in the access
  log, so treat the access-log count as a floor, not a total.

Ways out, from least to most effort:

1. Lower the payload per request: keep Batch on, and set Time grouping to **Hours** rather than Default for
   Heart (heart rate at its default grouping is what grows fastest).
2. Run a Manual Export with a smaller date range to move the sync point past the backlog,
   then let the automation resume.
3. Backfill the gap from a full Apple Health export (the 2026-12-07 fill-only backfill, #6679,
   is the precedent).

## Workouts and Watch: one carrier is enough

Both automations export workouts for "Today" with routes and workout metrics. They differ
only in batching (off / on), interval (4 h / 1 h) and timeout (60 s / 300 s). What the
webhook logs show (2026-11-18 → 12-19):

- **13 workout deliveries in total.** Four arrived alone (11-20 → 11-26), one arrived alone on
  12-07, and from 12-06 on the rest came as **four pairs**. Within each pair the two payloads
  are byte-identical: they share one content-hashed raw-archive key and arrived in the same
  second (one pair four seconds apart). A pair appears when both automations are due at the
  same app open.
- **The single 12-07 delivery was Watch.** It arrived at 19:49:43, the time the app showed for
  Watch's last run. Workouts' last run was 18:45, and nothing carrying workouts reached the
  webhook in that burst, because the day's workouts all ended after 18:45.
- **Double delivery is harmless today, but only just.** The writer de-duplicates on the
  workout `id`. In two pairs the second copy wrote nothing new. In the other two pairs both
  copies ran concurrently and each reported its workouts as new. The S3 day file and the
  DynamoDB `apple_workouts` map still hold each workout exactly once (checked for every pair
  day), because both writers wrote identical content. Two *different* payloads racing the
  same day file could lose one side's additions.
- **Watch's 413s on 2026-12-05 (19:31, 19:32) do not fit a "Today" workout payload.** The
  largest workout payload accepted in retention is under 0.3 MB, about a twentieth of the
  cap. They came in two-second pairs within a long run of rejected requests that evening, so a
  wider date range (a manual export, or a setting since changed) is the likely cause. That is
  unproven.

**Recommendation:** keep **Watch** (1 h, batched, 300 s timeout) and turn **Workouts** off. In
every pair the second copy was byte-identical to the first, Watch alone carried 12-07, and
nothing in retention shows a workout that only Workouts delivered. (The four singles of
11-20 → 11-26 cannot be attributed to one automation from the logs.) Watch's batching and longer timeout make it the safer of the two
on a day with long routes.

## Resting heart rate is revised on the watch

The watch writes one resting-heart-rate sample per day, and it revises it. The sample's
start instant stays the same (around local midnight), while its value, its end and its
creation time change through the day. The final version is often written the next day. HAE's
"Since Last Sync" delivers the version that exists at the first sync after that start
instant. Two things then lock it in:

- HAE does not send the revised sample again. Each watch resting-HR start instant in log
  retention was delivered exactly once (10 instants, 10 deliveries).
- If it did, the webhook would ignore it, because the stored reading for that timestamp wins.

Measured against the full Apple Health export of 2026-12-07 (export 18:47 Pacific), the
stored `resting_heart_rate_apple` differed from the watch's final sample by a median of
about 11% over 22 paired days. On the 18 days where the stored timestamp matches an export
sample at the same instant, 14 held a different value, and 4 matched. The 2026-12-07 log
line "Source filter [resting_heart_rate]: kept 0 Apple readings, dropped 1 non-Apple" is not
part of this. That payload simply carried only the WHOOP sample, which the tier-2 filter
correctly drops.

HRV is not affected the same way: its samples are individual readings that are not revised.

## What sees a stall today

| Stall | Seen by | Pages? |
|---|---|---|
| Whole watch silent (no watch-sourced reading of any kind) | `watch` dead-man, 36 h (`watch_last_reading_epoch_apple`) | Yes: `StaleSourceCount` → `slo-source-freshness` (daily digest route) |
| Heart automation stalled (HRV / resting HR) | `watch_hrv`, `watch_resting_hr`, 2 days each (#6711) | No: narrated on `/api/source_freshness` and `get_freshness_status` |
| Activity automation stalled (walking HR) | `watch_heart`, 2 days | No: narrated |
| Steps stalled while the partition is fresh | the freshness checker's activity-integrity guard | Yes: SNS alert |

The per-metric bars report only, like every other `hae_datatypes` bar. Making a heart bar page
would mean folding it into `StaleSourceCount`, which is an owner decision (#6711).

## Checking the phone against this page

1. On the phone, open each automation read-only and compare it with the table above: date
   range, summarise, grouping, batch, interval, timeout, metric count.
2. In the app's activity log, look for "App Background" runs. Their absence means deliveries
   depend on opening the app.
3. Read-only on AWS: count 413s in the access log (`/aws/apigateway/health-auto-export-api`,
   status field `413`) and confirm that heart payloads are arriving (`Result:` lines in
   `/aws/lambda/health-auto-export-webhook` whose `metrics_received` includes
   `resting_heart_rate`).
4. Update this page and bump its Verified date when a setting changes on purpose.
