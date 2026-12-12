# Structured predictions, method 2: the written method

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-12-11 · **APPROVED by the owner 2026-12-11** (#6408; decisions recorded under "Owner decisions (2026-12-11)" below) · **Sources of truth:** `lambdas/coach/structured_registry.py`, `lambdas/coach/structured_references.py`, `lambdas/coach/structured_scoring.py`, `lambdas/coach/structured_round.py`, `lambdas/coach/structured_resolver.py`, `lambdas/common/structured_prediction_policy.py`

This page writes down the method the weekly structured round already runs, says where the code differs from the brief, and records the owner's decisions on it. It changes no code. Nothing here is a health value: the repo is public.

**The question (owner decision 2026-11-29, "option D"):** does AI add predictive value beyond appropriate statistical reference forecasts? One forecaster answers a fixed list of dated questions once a week, in numbers. Simple statistical references answer the same questions from the same readings. Code scores both against what happened. A null result is a valid result and is reported as one.

**Live state (read-only, 2026-12-11):** one round filed (`ROUND#2026-12-07`, registry 2.1, prompt 2.0.0, not a shakedown), 19 questions asked, none skipped. Of the 19 rows, 6 are resolved and 13 are open. The public switch `PUBLIC_LIVE` is off, so nothing from method 2 is public.

"Already live" below means the code on `main` does it today. "Differs" means the code and this brief do not match, and the owner decides which one stands.

## 1. The question registry

**Already live:** `coach/structured_registry.py`, `REGISTRY_VERSION = "2.1"`. Every round row stores `registry_sha256()`, and `tests/test_structured_predictions_6408.py` pins that hash. Editing a question therefore fails the suite until the version is raised. A new version applies only to rounds filed after it and is never re-read against an earlier round.

**The round.** It runs on Monday (the round day, R) at 09:30 Pacific. It uses readings through Sunday (R-1). Every target lies after R: daily horizon `dk` is day R+k (Tuesday through the following Monday), and the weekly window `w1` is R+1 to R+7. The round day is neither evidence nor a target.

| Family | Questions | Answer | Data source (stored day row) | Designated reference | Other references | Sealed until resolved | Owner influence |
|---|---|---|---|---|---|---|---|
| `recovery_daily` (primary) | 7: horizons d1 to d7 | quantiles | Whoop recovery; the day he wakes | `ewma_v1` | `nothing_changes`, `trailing_history` | no | indirect |
| `sleep_daily` (primary) | 7: horizons d1 to d7 | quantiles | Whoop sleep duration; the day he wakes | `trailing_history` | `nothing_changes`, `ewma_v1` | no | indirect |
| `recovery_weekly_mean` | 1: w1 | quantiles | Whoop, mean of the window | `trailing_history` | `nothing_changes` | no | indirect |
| `sleep_weekly_mean` | 1: w1 | quantiles | Whoop, mean of the window | `trailing_history` | `nothing_changes` | no | indirect |
| `weight_weekly_change` | 1: w1 | quantiles | Withings: the window's mean minus the mean of the 7 days before R | `last_change_repeats` | `trailing_history`, `zero_change` | **yes** | indirect |
| `behaviour_probability` (protein) | 1: w1 | probability | MacroFactor, complete food days only | `trailing_history` | `nothing_changes` | **yes** | direct |
| `behaviour_probability` (lifting days) | 1: w1 | probability | Hevy, plus proof that the import was running | `trailing_history` | `nothing_changes` | **yes** | direct |

- **What can be asked:** only what is in the registry. A question is asked in a round only when every one of its applicable references can be computed. If one cannot, the question is skipped and the reason is recorded in the round's `not_asked` field. A filed row therefore always carries its complete set of references.
- **Probability thresholds** are frozen at filing. Protein: the median of the complete food days among the 28 days before R. Lifting days: the median of the previous 4 weeks, with a floor of 1.
- **Who resolves:** `coach-prediction-evaluator`, through `coach/structured_resolver.resolve_due`. It runs daily, after and apart from the method 1 grading pass. It calls no model and reads only the rule frozen on the row; it never consults the registry. Already live: 6 rows resolved this way.
- **Primary families:** `PRIMARY_FAMILIES = ("recovery_daily", "sleep_daily")`. Their skill is reported first. Every other family is reported beside them as secondary.

## 2. Answer formats

**Already live** (`structured_round.validate_answers`):
- **Quantiles:** three numbers in the question's unit, `q10 <= q50 <= q90` with `q10 < q90`, inside the question's bounds. Together they are an 80% interval and a middle value.
- **Probability:** one number from 0.02 to 0.98 (`PROB_MIN`, `PROB_MAX`), the chance that the stated event happens.
- **All-or-nothing validation:** every asked question is answered exactly once, with numbers only. A reply with one bad answer is refused as a whole. Keeping only the valid answers would let the model's own mistakes select the population. A refused reply gets one retry, with the findings. If that also fails, the round is recorded as `not_filed` and is never tried again.

## 3. Frozen grading

**Already live** (`coach/structured_scoring.py`, pure code with no I/O and no clock):
- **Quantile answers:** the pinball loss at each of the three levels, averaged, in the metric's own unit. Interval coverage (did the reading fall inside the 80% interval?) is reported beside it.
- **Probability answers:** the Brier score against the outcome (1 if it happened, 0 if not).
- **Skill against a reference:** `1 - (mean forecaster loss / mean reference loss)`, computed over the same resolved questions, inside one family and one segment. Above zero means the forecaster lost less. When the reference's mean loss is zero, the skill is reported as undefined, never as infinite.
- **Headline:** one skill figure per primary family, against that family's designated reference. The other references are shown beside it. Units are never pooled: every ratio stays inside one family, and no figure combines families.
- **Segments:** method, registry, prompt and model version together form a segment (`segment_of`). A change to any of them starts a new count, and segments are never pooled. Shakedown rows never enter a score (`scored_rows`, which fails closed).
- **When it may be reported:** nothing comparative appears before 12 scored rounds (`MIN_ROUNDS_FOR_REPORT`). From 12 rounds, the result is called *exploratory*, with the measured difference and its interval. No wording ever says "better", "worse", "equivalent" or "no difference" (`evidence_level`). The result is looked at again at 26 and 52 rounds.

**Differs from the brief:**
- **Log score:** the brief names "Brier/log" for probabilities. The live method computes the Brier score only.
- **CRPS:** the brief names "CRPS/pinball" for quantiles. The live method computes the mean pinball loss over the three levels, which is a coarse three-point version of CRPS. A true CRPS would need a full forecast distribution, and the answer format does not ask for one. See decision 3.
- **ADR-105 statistical floor:** ADR-105 makes `common/stats_core.py` the only sanctioned home for bootstrap code. `structured_scoring` carries its own round-block bootstrap instead. The reason is that stats_core's `moving_block_bootstrap_ci` resamples one series and has no way to resample whole rounds. See decision 5.

### The references, and how they were chosen

**Already live** (`coach/structured_references.py`): every reference is computed from the readings through R-1 and frozen on the row at filing, so no reference can be recomputed after the outcome is known.

| Brief's term | Live reference | What it says |
|---|---|---|
| Persistence | `nothing_changes` | The latest value of the target holds. Its spread is how much the target has moved over the same lead time in the last 56 days. |
| Persistence, for a weekly change | `last_change_repeats` / `zero_change` | Last week's change happens again / the level does not move. Each meaning of "nothing changes" has its own frozen name. |
| Climatology; base rate (probability questions) | `trailing_history` | The target's own recent values: 28 days for a daily target, 56 days of rolling 7-day windows for a weekly one. For a probability question it is the smoothed share of past values at or above the threshold: the base rate. |
| The platform's own forecast | `ewma_v1` | The forecast engine's EWMA at the question's lead time (daily levels only). This is the figure most method 1 calls repeated. |

- A reference's quantile answer is the 10th, 50th and 90th percentile of its sample.
- A reference built from fewer than 10 values is absent, never guessed. The question is then not asked.
- Heart-rate-derived metrics read nothing from before the active heart-rate regime marker (`health.hr_regime`).
- **How the designated reference was chosen:** fixed in the registry before the first round. It is never changed after a round is filed, and never picked because it is the one the forecaster beats. A change is a new registry version, for later rounds only.

### Dependent observations and overlapping horizons

- **Within a round:** every answer in a round comes from one model call over one evidence snapshot, so the answers are not independent of each other. The **round** is therefore the unit the bootstrap resamples: 10,000 resamples, fixed seed 6408, 95% interval. The 7 daily questions are 7 rows but one piece of evidence. The size of the evidence is counted in rounds, not in answers.
- **Across rounds:** target windows never overlap. Round R's last target is R+7, which is the next round day and is neither evidence nor target there; the next round's window starts at R+8. The underlying series are autocorrelated, though, so treating rounds as independent is a stated assumption, not a finding. As a sensitivity check, the bootstrap is run a second time on pairs of adjacent rounds (`block_rounds=2`). Neither interval is a significance test.

### Void rules and missing data

**Already live:**
- **A void row is void for everyone.** If the target value still cannot be computed on `void_from`, the row is void and neither the forecaster nor any reference is scored. Each question's void rule is in the registry and frozen on its row. Examples: a daily target is void with no reading 3 days after the day; a weekly mean is void with fewer than 5 of 7 readings; the weight change is void with fewer than 4 of 7 weigh-ins.
- **Lifting days:** an empty week counts as zero only if the Hevy import recorded a success on a Pacific day after the window closed, and no ingestion quarantine is live. Otherwise the row waits and then goes void (`source_unavailable`). An import outage is never read as a week without training.
- **Nutrition:** only complete food days count, under the shared day rule. A partial or stampless day is not a day of intake, and `structured_round.nutrition_ready` fails closed.
- **Evidence gaps:** a series with a read error is left out of the evidence, never guessed.
- **Missed rounds:** a missed round is recorded (`missed`, `not_filed`, or the absence of any row) and never filed later. The nightly dead-man `operational/public_brief_qa.check_round_liveness` checks each Monday.
- **Faults:** a data or code fault is recorded in an appended `ERRATUM` row. The original row keeps what it said.

### Behavioural contamination

**Already live:**
- Every question is classed `indirect` (his choices move the outcome through his body) or `direct` (the outcome IS his choice). None is classed `none`: he can read every unsealed forecast, and reading one can change what he does.
- **Sealed questions:** the two direct ones (protein, lifting days) and the weekly weight change (owner decision 2026-11-29). Their answers are hidden from him by `owner_view` until they resolve or go void; the code fails closed.
- **Commitments:** in public, a sealed question shows only a salted commitment hash at filing. The answer, the references and the key appear at resolution, and anyone can recompute the hash from them (`verify_commitment`).
- The public text says plainly that reading an unsealed forecast may change what he does.

## 4. Evidence provenance

**Already live:**
- **Public-eligible evidence only:** `structured_round.public_eligible_evidence`. It shows 28 days of each of 12 series, and only while the publication policy derives that series public (`public_brief_policy.eligible_metrics`). It ends with a filter that keeps only `tier == "public"`.
- **Before the model is called,** the round's provenance record must be publishable.
- **On every question row:** `evidence_sha256`, the model (`route`, `name`, `id`, plus the id the model reported), `prompt_version`, `prompt_sha256`, `registry_version`, `regime_id`, `filed_at`, `row_sha256`, and the frozen references with `references_shown: true`. The round row adds the evidence itself, `registry_sha256`, `round_sha256` and the call's cost.
- **The forecaster sees the references.** Every question shows them, and the system prompt says: "Where the evidence gives you no reason to differ, a reference is a good answer; depart from it only where the evidence supports it."
- **The public page says the experiment tests incremental value.** Drafted in `www/src/lib/structured.js` and `web/site_api_structured.py` behind `PUBLIC_LIVE`: "The forecaster is shown the statistical reference forecasts for each question and the experiment tests whether it adds anything to them."
- **Pending (not a difference):** the evidence seam for #6407. When the owner-private evidence generator lands, its public-tier items replace this function, and the `tier` filter is the rule they must keep.

## 5. One integrated forecaster

**Already live:** one forecaster (`FORECASTER_ID = "generalist"`) makes one model call per round across all domains. The model is the narrative tier, currently Sonnet 4.6, through route `coach_narrative.structured_forecast`. It runs under its own budget feature, `structured_forecast`, which stops only at tier 3, and a monthly allowance of $0.75 (`MONTHLY_ALLOWANCE_USD`). There is no panel. A panel would be added only with a stated scientific or product benefit, and as a new segment.

## 6. The weekly round, dark; version 1 kept apart

**Already live:**
- **Schedule:** `coach-history-summarizer`, mode `structured_round`, `cron(30 9 ? * MON *)`, America/Los_Angeles.
- **Dark:** filing has been live since 2026-12-07, after the owner moved the start earlier on 2026-11-30. "Dark" here means **not public**: `PUBLIC_LIVE = False`, and `public_view` returns nothing.
- **Version 1 apart:** method 2 rows live in their own partition (`USER#matthew#SOURCE#structured_predictions`, `ROUND#…`). Every method 1 reader queries `COACH#<id>` / `PREDICTION#` and so cannot return a method 2 row, and no method 1 total can include one.
- **No re-grading:** a method 1 row is never stamped, edited, re-graded or voided. Its version is a read-time label: no stamp means "1" (`method_version_of`).
- **How the v1 record is shown:** the method 1 track record is computed on read from the ledger (`web/site_api_coach_ledger.handle_calibration`) and is never stored. Its open calls keep being graded under the rules they were filed with.

**The issue's own read still to do (not yet ticked):**
1. Confirm that no `COACH#*` / `PREDICTION#` row carries a `method_version` field.
2. Confirm that no method 1 row changed status since 2026-12-07 except through ordinary grading of pending calls.

## 7. The two version 1 disclosures (wording APPROVED 2026-12-11)

The wording below already sits in `www/src/lib/structured.js` (`earlierBlock`) behind `PUBLIC_LIVE`. `<…>` marks a figure taken from `site_api_structured.METHOD_1_FIGURES`, which is rebuilt on publication day and committed in the same change that turns `PUBLIC_LIVE` on. Until then it is `None`, and the test suite refuses `PUBLIC_LIVE` without it.

> **Repetition of the platform's statistical forecasts.** Most of the number predictions in this record were not independent of the platform's own statistics. Of `<number_calls>` graded number calls drawn from the coaches' commentary, `<repeating_engine>` stated the same figure that the platform's statistical forecast had given that day. The coaches were shown that forecast when they wrote.

> **Retrospective selection of the graded predictions.** The set of graded predictions was chosen after the outcomes were known. `<ever_graded>` public calls were at some point graded right or wrong. `<removed>` of them were later removed from the graded set under rules written afterwards: `<removed_wrong>` that had been graded wrong and `<removed_right>` that had been graded right. As first graded `<first_pct>`% were right; of the `<now_n>` graded now, `<now_pct>`%. Neither figure is a fair summary of this experiment. Every original grade is kept and every change is recorded with its reason. (As of `<as_of>`.)

**Gap:** I found no script that computes `METHOD_1_FIGURES`. Searching `scripts/`, `deploy/`, `lambdas/` and `mcp/` for its field names finds only the reader. The "owner's one command" still has to be written, and it should be read-only (decision 6). Owner decision 6 approves building it, as a separate read-only change.

## 8. No new AI judge, no new public page

**Already live:**
- **No new judge:** resolution is deterministic (`structured_resolver`), and no model grades anything.
- **No new page:** method 2 has no route of its own. `/api/calibration` carries a `method_2` block, and `/api/ledger_export` labels method 1 items. Both happen only while `PUBLIC_LIVE` is on. The existing pages render it: the homepage coaches band, `/system/`, `/system/ledger/` and `/system/coaches/`. With no `structured.json` the static build is byte-identical to the build before this work (PR #6433).

## 9. Transition: current producers keep running, then `RETIRED_ON`

**Current producers keep running until the owner approves the replacement:**
- the Monday and Thursday narrative stage in `daily-brief` (coach-state-updater). It accounts for about 97% of method 1 calls and is the only producer of coach asks and per-coach memory rows;
- `coach-history-summarizer` (the Monday public brief; the Monday structured round, which is the only method 2 producer; the Sunday summary rows);
- `coach-prediction-evaluator`, the only grader for both methods.

**Proposed conditions for "replacement verified":**
1. Four consecutive Mondays filed, with the dead-man OK.
2. At least one round in which every question is resolved or void.
3. At least one sealed answer released, with its commitment verified from the public payload.
4. The section 6 reads done.

**Already re-pointed for the day the narratives stop** (PR #6433/#6414):
- `grading-stalled` resets on a method 2 resolution.
- On and after `RETIRED_ON`, `GradableShare` stops being emitted and `prediction-gradable-share-low` stands down.
- The `ENSEMBLE#digest` dead-man sees no cycle due.
- `coach_read_freshness_qa` needs no change, because every coach stops on the same day.

**Must be re-pointed or stood down first** (the #6395 dependency inventory, 2026-12-11, stage 0):
1. The coherence sentinel's narrative coverage. It raises no alarm, but it loses its narrative input.
2. The coach "latest read" site routes.
3. The recap cards and the moves sheet.
4. The Panel podcast.
5. The chronicle data.
6. QA smoke checks that expect a fresh narrative.
7. The Monday public brief and `check_public_brief_liveness`, if the brief retires with the narratives.
8. The coach-ask flow. The weekly page's "needs you" line is fed only by undecided coach asks, which only the narratives create (#6394 is the proposed feed). This is the owner's decision.

**Then,** following #6395: stage 1 disables the no-op suppressed senders; stage 2 folds the monthly letter into the first-Sunday page; stage 3 sets `narrative_cadence.RETIRED_ON` to a Pacific date and retires inter-coach-dialogue with it. Three things keep running throughout: the evaluator, the summarizer, and the stored v1 ledger.

**Setting `RETIRED_ON` is one reviewed line, and the owner's act.** It is never set in the same change as anything else on this list.

## Owner decisions needed

1. **Approve registry 2.1 as method 2's question list, unchanged.** Recommendation: approve. Any change becomes registry 2.2, applies to later rounds only, and starts a new segment that is never pooled with 2.1.
2. **Rounds filed before this approval (from 2026-12-07) count as scored.** Recommendation: count them. They were filed under the hashed, test-pinned registry and are not shakedowns. Excluding them now, after 6 outcomes are known, would be the retrospective selection that disclosure 2 describes.
3. **Scoring stays at the Brier score and three-level pinball loss; no log score or CRPS is added.** Recommendation: keep as live. The answer format gives no full distribution to score a CRPS against. A log score could be added later only as a new, declared segment, not retrofitted to filed rounds.
4. **Reporting: nothing comparative before 12 scored rounds; exploratory wording only; looks at 26 and 52 rounds.** Recommendation: approve as live.
5. **ADR-105 exception for the round-block bootstrap in `structured_scoring`.** Recommendation: record an ADR-105 amendment naming it as sanctioned (stats_core has no round-cluster resample) rather than moving code while rounds are filing.
6. **The two v1 disclosures (section 7), wording and figures.** Recommendation: approve the wording as drafted, and authorise one read-only command that computes `METHOD_1_FIGURES` from the ledger. It is the only build left before `PUBLIC_LIVE`.
7. **When `PUBLIC_LIVE` turns on.** Recommendation: once conditions 2 and 3 of section 9 hold and the figures are committed, after he has reviewed the rendered pages as representative output.
8. **The forecaster's model stays fixed through the first report.** Recommendation: keep Sonnet 4.6 for at least 12 scored rounds. A model or prompt change starts a new count.
9. **"Replacement verified" means section 9's four conditions.** Recommendation: approve. Then, once the stage 0 re-pointing and the coach-ask decision are done, the owner picks the `RETIRED_ON` date (target transition 2027-01-04).

## Owner decisions (2026-12-11)

The owner ruled on the nine decisions above on 2026-12-11:

1. **Approved as drafted.** Registry 2.1 is method 2's question list, unchanged.
2. **Approved as drafted.** Rounds filed from 2026-12-07 count as scored.
3. **Approved as drafted.** Scoring stays at the Brier score and the three-level pinball loss. No log score or CRPS is added.
4. **Approved as drafted.** Nothing comparative is reported before 12 scored rounds; the wording is exploratory only; the result is looked at again at 26 and 52 rounds.
5. **An ADR-105 amendment** names the `coach/structured_scoring.py` round-block bootstrap as sanctioned. No code moves while rounds are filing. The amendment is recorded under ADR-105 in [DECISIONS.md](DECISIONS.md).
6. **Both v1 disclosure wordings approved as drafted.** The read-only command that computes `METHOD_1_FIGURES` is to be built.
7. **`PUBLIC_LIVE` turns on only when all three hold:** section 9's conditions 2 and 3 are met, the figures are committed, and the owner has reviewed the rendered pages.
8. **Approved as drafted.** The forecaster's model (Sonnet 4.6) and prompt stay fixed for at least 12 scored rounds.
9. **Approved as drafted.** "Replacement verified" means section 9's four conditions. The owner then picks the `RETIRED_ON` date, after the stage 0 re-pointing and the coach-ask decision.
