# Data Governance — PII Classification + Retention Policy

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-12-13

Phase 7 (2026-05-16, refreshed 2026-07-18 — #1351 current-truth pass: repo visibility,
delete-lambda status, current data classes, subscriber-retention readiness #1350):
single source of truth for what data exists, who can see it, and how long it's kept.

This document covers two cross-cutting concerns:
1. **PII Classification** (P7.4) — what's personally identifiable and what's safe to expose
2. **Retention Policy** (P7.2) — per-data-type retention rules

If a clinician, lawyer, or compliance reviewer asks "what data do you hold and for how long," this is the answer.

---

## Data Classification

Every field falls into one of these tiers:

### Tier 0 — Public (no auth required)
Visible at `averagejoematt.com` to anyone:
- Daily/weekly aggregate scores (sleep score, recovery, training load — rolled up, no granular timestamps)
- Habit completion percentages (no per-habit detail)
- Character sheet level + pillar tier (not raw component values)
- Public stats (`public_stats.json`): weight, day count, total achievements
- Blog/chronicle content (written deliberately for public consumption)
- The nightly public archive at `/archive/*` (#1400, `docs/PERMANENCE_CONTRACT.md`) — a repackaging of the Tier 0 surface and **nothing else**. It widens no tier: its API arm is fetched with no credentials, so the Tier 1/2/3 projections are unreachable by construction, and its admission registry is gated by `tests/test_public_archive_privacy_gate_1400.py`. The published continuity document alongside it carries a day count and a state, never a location or an identity.
- **The morning note (#4189) — public by owner ruling, 2026-09-26 ~23:15 PT.** `USER#matthew#SOURCE#morning_note` / `MORNING_NOTE#<PT day>`: the owner's four words before the number (`sleep_word`, `body_word`, `mood_word`, `felt_recovered`) and the day. Asked on the build brief's two-step scale (`docs/design/v7/BUILD_WEEK_BRIEF.md` §5 item 3: "Tier 1 = the words and day served on Home and This week; Tier 2 = presence only") and ruled **Tier 1** — which is THIS document's Tier 0. The stored `tier` field carries the brief's scale (`coach.morning_note.NOTE_TIER_PUBLIC == 1`) and the read (`coach.morning_note.public_view`) honours the stored value, so a later re-ruling to presence-only is a data change, not a deploy. The words are the owner's own (an owner-token write, no reader input), screened at the door for blocked vice and tool-call residue; served on `GET /api/morning_note`, in the coach packet and in every coach's input.
- **His own words (#4584) — a CLEAN note is public by owner decision, 2026-10-04** (he supplies his words "either via email or my claude chat program"; a clean note goes on the site). `USER#matthew#SOURCE#owner_words` / `WORDS#<PT day>#<hash>`: his words EXACTLY as received, with the day, the channel (`chat` = the MCP tool `log_owner_note`; `email` = his reply to the Story Desk's Monday questions) and the question they answer. Every entry passes the fail-closed content filter (the off-repo vocabulary + real names + PII + tool-call residue) and the off-record marker or flag; a hit, an off-record mark, more than 4,000 characters or an unloadable vocabulary HOLDS it — stored, never served, and the served payload reads exactly like silence. Served on `GET /api/owner_words` (re-screened at serve time, then the Third Wall's all-or-nothing verbatim rule) and through it `/api/edition`'s `his_words`.

### Tier 1 — Subscriber-only (auth via subscriber token)
- Detailed per-metric trends and correlations
- Habit-specific completion data
- AI coaching responses (via `/api/ask`, `/api/board_ask`)

### Tier 2 — Owner-only (Matthew via MCP / dashboard)

> **Publication carve-out (ADR-155, signed 2026-08-23, `gate:owner`).** Parts of this
> tier are **deliberately published** by recorded owner consent: everything `/api/vitals`
> serves (HRV raw ms + averages, RHR, recovery %, sleep hours, weight + deltas/trends),
> everything `/api/labs` serves (the full named-biomarker panel, genetic entries
> structurally stripped), the sleep-stage trio on `/api/sleep_detail`, lean mass on the
> nutrition surface, and the DEXA scan summary on the physical surface. The machine
> registry `lambdas/privacy/field_tiers.py` is the enforcement point: a published field
> carries an explicit `TIER_OWNER_PUBLISHED` stamp; everything else in this tier is
> `TIER_OWNER_ONLY` and **never** reaches a public payload — by stamp, never by omission
> (DIL-008/DIL-011). `tests/test_data_governance_tier_guard_3045.py` fails CI if this
> section and the registry ever disagree.

- Raw biometrics: HRV, heart rate, sleep stages, CGM glucose readings, overnight vitals (SpO2, skin/wrist temperature, and the Apple Watch's breathing-disturbances screen — `apple_health` `spo2_pct_apple` / `wrist_temp_sleep_c_apple` / `breathing_disturbances_apple`, #4970; and every Apple workout's summary — heart-rate series, HR recovery, effort, device and times — `apple_health` `apple_workouts`, #4973, whose route is never stored in the table)
- Lab results (cholesterol, biomarkers, genome variants)
- Body composition (DEXA scan details, weight, body fat %)
- Nutrition logs (every meal, every calorie). The public meal views (`/api/frequent_meals`, `/api/protein_sources`, `/api/meal_glucose`) publish aggregates over the log, and a food NAME only when it is on the owner-approved list `lambdas/privacy/food_names.py` (owner ruling R5, 2026-10-23, #5112). The list ships empty (fail closed); an unapproved name is omitted and counted in `names_withheld`, never shown or pooled under a label. Held by `tests/test_food_name_allowlist_5112.py`.
- Journal entries (full text)
- State of mind / mood entries
- Activity GPS traces, workout details
- Sick day records, supplement logs
- Reading retention/recall (ADR-097): `retentionScore`, all `RECALL#` spaced-retrieval prompts + performance, the cognitive-reserve/longevity framing, reading×biometric correlations, session `moodSnapshot`/`location`, and reading-calibration internals. **Private by default, owner's toggle, owner's eyes** — a bad retention week is never reachable from a public surface (spec §10, enforced server-side in `reading_visibility.project_public`). NB: the *public* reading projection (current/finished shelf, public takeaways, input streak) is Tier 1.
- Private intake ledger (#1405): `USER#matthew#SOURCE#private_intake` — Matthew-private evening intake count, feeding `intake_response.py`'s dose-response analysis (n_eff / block-bootstrap CI). Classed `RAW_TIMESERIES` (ADR-077, never wiped); explicitly `NEVER public-served` (`lambdas/experiment/phase_taxonomy.py`) — MCP-only (`get_intake_response`), never a site endpoint.
- Flourishing PERMA projection (#1403): `USER#matthew#SOURCE#flourishing` — daily provenance-stamped PERMA projection over journal enrichment (`flourishing.py`). Raw daily row is owner-only; it feeds the Character Sheet's Relationships pillar component and the Mind pillar's `values_alignment` sub-score, both surfaced only as the Tier 0 aggregate pillar tier (never the raw daily score).
- Felt-reality calibration probe (#1409): `USER#matthew#SOURCE#felt_probe` — weekly Sunday one-tap self-report (0–4 × 3 axes). Raw taps are owner-only; `/api/character_calibration` serves only the deterministic r/CI/n_eff calibration aggregate (no item-level values, per `tests/test_felt_probe_1409.py`).
- Progress photos (#3757): `USER#matthew#SOURCE#progress_photos` (index rows) over `s3://matthew-life-platform/raw/matthew/progress_photos/YYYY/MM/YYYY-MM-DD-<pose>.jpg` — front / side / back body photos captured from the phone. **Owner-only, with no public projection of any kind.** Unlike `hevy` or `macrofactor`, which are owner-only rows with a deliberate Tier-0 aggregate surface above them, nothing derived from a progress photo is served publicly — there is no aggregate, no thumbnail and no count on any page. The coaches read them for body-composition analysis through owner-only paths. Classed `CROSS_PHASE` (ADR-077): a reset must never wipe them, because a before/after spanning attempts is the entire point and the images are unrecomputable. Viewing is a dedicated Lambda (`progress-viewer`, its own role — no `site_api*` role may name `raw/`, #3757) behind a 24-hour single-use link (#3760) that the head-coach bot texts on `/progress view`; the link is exchanged once for a 12-hour signed cookie, and the page (`/progress-photos/`, Lambda-rendered — never a `site/**` object, since every byte there is anonymously readable at the S3 origin) issues 10-minute presigned GETs. There is no CloudFront route to the prefix itself, the route is in no sitemap, feed, nav or QA page registry (`tests/test_progress_viewer_privacy_3760.py` is what holds that), and the bucket policy's `raw/*` delete-protection covers it. Replicated cross-region (DIL-027) for the same reason as the rest of `raw/`: it cannot be recomputed from anything.
- Coach vision observations (#3759): `USER#matthew#SOURCE#coach_vision` / `DATE#<set date>` — the Monday coach-vision read over the progress photos: what changed visually between this week's set and the prior one, and a body-fat band stored under the literal label `visual estimate, not a measurement` beside the nearest DEXA value and the tape trend it was anchored to, with the model id. **Owner-only, with no public projection of any kind** — it is a sentence about his body and an estimate that must never be mistaken for a measurement (ADR-104/105), so it takes the tier of its input and declares it before the first row exists (ADR-154's ordering). The only readers are the owner's MCP tool (`get_coach_vision`, field-selective) and his own Telegram coach thread; no site endpoint, email, chronicle or coach narrative reads the partition, and `tests/test_coach_vision_isolation_3759.py` holds that set. The producing role (`compute_coach_vision`) is the one compute role that may read the photo prefix, and only to show the photos to the model; it writes nothing but this partition. Classed `CROSS_PHASE` with the photos. Budget-gated with the reader-narrative band (ADR-125): a paused Monday writes nothing, never a fabricated band.
- Fitness test battery (#5078): `USER#matthew#SOURCE#fitness_tests` / `BATTERY#<date>` — his 6-minute walk and 20-minute bike distances, dead-hang time and assisted pull-up assistance, one row per test with its unit and protocol version, logged by the owner on a fixed cadence (or read from a battery logged in Hevy). **Owner-only, with no public projection of any kind** — the battery feeds the May tracker, whose target is owner-only by ruling (2026-10-18), so it takes that tier. Declared before the first row exists (ADR-154's ordering). The readers are owner channels: `get_exercise_notes action='fitness_tests'`, the May tracker's fitness section, the coach packet's `fitness_tests` field and the generator's test-day check. Classed `CROSS_PHASE`.
- Nutrition titration (#5096): `USER#matthew#SOURCE#nutrition_titration` / `WEEK#<monday>` — the weekly calorie titration decision: the week's calorie target, the step taken or the reason it held, and its inputs (the 14-day loss rate against the owner-only band in lb/wk and % of bodyweight, the steps mean, the complete-log count, which burn model matches the scale). **Owner-only, with no public projection of any kind** — the band is owner-only by ruling (2026-10-18), so the row takes that tier whole. Declared before the first row exists (ADR-154's ordering). The readers are the calorie resolver (`health.calorie_target`, which carries only the kcal and the reason onward), the owner's weekly nutrition-review email and the calibration sweep's dead-man (owner Telegram). Classed `CROSS_PHASE`.
- Evening check-in (#5106): `USER#matthew#SOURCE#evening_checkin` / `DATE#<day>` — the 20-second evening check-in (hunger, stress, cravings and, from #5123, mood on a 0-4 scale and one word), answered on the owner's Telegram coach chat or through MCP `log_evening_intake`; and its weekly read against intake, `USER#matthew#SOURCE#checkin_intake_pairs` / `WEEK#<iso-week>` (the joined days and the ADR-105 correlation verdicts) and, from #5211, one `DATE#<day>` row per settled day written the next morning (same partition, same owner-only tier). **Owner-only, with no public projection of any kind** — a behavioural self-report about him; the weekly read is stored apart from the public `weekly_correlations` record for that reason. Declared before the first row exists (ADR-154's ordering). Readers: the weekly correlation run and the owner's MCP `get_intake_response`; no web or email module reads either partition (`tests/test_evening_checkin_5106.py`). Two owner-ruled exceptions (#5125, 2026-10-23): `health.checkin_partner_view` gives the weekly partner letter (ONE SSM-resolved recipient, never a public surface, never the model's prompt) a coarse read of the `DATE#` day rows — the answered-evenings count and a low/moderate/high band per rating, never a score, a day, the intake columns or the word (R5); and `coach.named_human_contact` reads check-in row PRESENCE only, so an answered evening counts as platform use for the 7-day silence alert (R3) (`tests/test_partner_email_checkins_5125.py`). One owner-surface reader, not a projection (#5129): `character_sheet_lambda` reads the evening's `stress` into Mind's `stress_management` component, which `health.character_privacy` holds OUT of the published pillar score, coverage and confidence and never names on a driver list or level-up event — the score sits only in the stored component details the owner's MCP reads. Putting it into the public score is an owner ruling (`in_pillar_score: true` in `config/character_sheet.json`), not a default (`tests/test_stress_management_source_5129.py`). A second owner-surface reader, not a projection (#5123): `health.mood_read.owner_read` reads `stress`/`hunger`/`cravings`/`mood` (never the word) as the mood read's fallback when the journal is under its floor, and its lines render ONLY in the owner's own Telegram mind-coach thread (`coach.coach_domain_facts`); the coach narrative orchestrator's brief, whose generated text is served on the site, takes `mood_read.published_signal` (journal only — it has no check-in parameter) and `for_published` drops any non-journal read whole (`tests/test_mood_reads_checkin_5123.py`). A third owner-surface reader (#5126): the same mind-coach thread (`coach.coach_domain_facts._mind_pack`) also reads the last seven evenings — the answered count, each rating's mean and the latest evening's ratings, never the word — beside the early-warning protocol that coach owns. Mind-coach predictions about the check-in are kept as observations and are NOT graded from it: grading a public scorecard row from this partition would publish a read of it (an owner ruling). A fourth owner-surface reader (#5121): `health.early_warning` reads check-in row PRESENCE only (any of hunger / stress / cravings present, never a value or the word) for its `checkin_silence` signal, into the owner-only early-warning flag below. From checkin-intake-pairs@1.1.0 the weekly read and the day rows also carry the check-in's own `mood` rating and test it against intake (`checkin_mood_vs_kcal_over_target`) — same partition, same owner-only tier, no new reader; the partner projection's `PROJECTION` still names only `hunger`/`stress`/`cravings`, and `tests/test_evening_checkin_5106.py` holds the fail-closed control over every public reader (site API, reader emails, the public narrative and AI packages, every module naming the public `generated/`/`site/` prefix, the public correlation record and the publication classifier). Classed `RAW_TIMESERIES` (the check-in) and `CROSS_PHASE` (the weekly read).
- Relapse early-warning flag (#5121): `USER#matthew#SOURCE#early_warning_flag` / `DATE#<day>` — the daily read of which lapse signals are active together (the four pre-#5121 markers plus weigh-in cadence, food-log gaps, a step drop, check-in silence, a 7-day weight reversal and sessions below plan; thresholds in the charter's `early_warning` block) and whether two or more raise the flag. **Owner-only, with no public projection of any kind** — a relapse flag is a sensitive mind state, so the row is owner-only even though the weight it reads is Tier 1. Declared before the first row exists (ADR-154's ordering). Readers: the response owner's one Telegram text per episode on the owner's own seat (`coach.coach_event_triggers`, `failure_mode.response_owner`) and the mind coach's own thread (`coach.coach_domain_facts._mind_pack`); the shared brief context (`computed_insights.ai_context_block`, whose TL;DR is the homepage pull-quote) never carries it, the support contact is never told unless the owner opts in (epic #5120 R2, pending), and no web, email, content or site-generator module reads it (`tests/test_relapse_early_warning_5121.py`). Classed `EXPERIMENT_SCOPED`.
- Illness/overload triad flag (#4978): `USER#matthew#SOURCE#illness_triad_flag` / `DATE#<night>` — the nightly read of whether his resting heart rate, skin temperature and respiratory rate rose above his own baseline (each leg's value, baseline mean, deviation and n; the Apple Watch twins reported beside them, never counted; thresholds in the charter's `illness_triad` block) and whether two or more raise the flag. **Owner-only, with no public projection of any kind** — raw-biometric deviations, and skin temperature is owner-only at the field level. Declared before the first row exists (ADR-154's ordering). Writer: the anomaly detector, which keeps it OUT of its `anomalies` row (read by the chronicle and the daily brief) and out of its mail. Reader: the Performance coach's own Telegram thread (`coach.coach_domain_facts._physical_pack`); no web, email-content, content or site-generator module reads it (`tests/test_illness_triad_4978.py`). Classed `EXPERIMENT_SCOPED`.
- Weekly check-in (#6484): `USER#matthew#SOURCE#weekly_checkin` / `WEEK#<sunday>` and `DECISION#<sunday>` — the Sunday-morning read over data through Saturday: the 28-day pace against the owner-only band (stored as a position with its tolerance; the plan-card bullet shows only in / above / below, never a weight), the habit reads (food against the served floor, protein days, recovery, anchor effort), the anchor strength trip state, the levers proposed to him and his yes/no answer. **Owner-only, with no public projection of any kind** — the owner's design approval (2026-11-30, #6014) makes it an owner-only decision that is never published, and its pace reads the owner-only band, so the row takes that tier whole. Declared before the first row exists (ADR-154's ordering). The readers are the owner's MCP tool (`manage_weekly_checkin`), the coach-context assembly (owner channel) and the calibration sweep's dead-man (owner Telegram); no site endpoint or email module imports it, and `tests/test_weekly_checkin_6484.py` holds that set. Classed `CROSS_PHASE`.
- May tracker (#5073): `USER#matthew#SOURCE#may_tracker` / `WEEK#<monday>` — the weekly read of his pace toward the May 2027 target: the loss rate against the owner-only band, the weeks to the target date and the projected weight there, waist, steps against the floor and target, anchor strength, priority-muscle weekly sets, fitness tests, the distance to the running gate, and the AMBER/RED triggers with the lever each one names. **Owner-only, with no public projection of any kind** — the owner ruled (2026-10-18) that no May countdown appears on the site, and the target date and the band are owner-only, so the row takes that tier whole. Declared before the first row exists (ADR-154's ordering). The readers are the owner's MCP tool (`get_may_tracker`) and the coach-context assembly (#5071); no site endpoint or email module imports the tracker, and `tests/test_may_tracker_5073.py` holds that set. Classed `CROSS_PHASE`.
- Tape measurements (#3719): `USER#matthew#SOURCE#measurements` — waist, chest, arm and thigh circumferences, served on the physical surface. **Owner-published by the ADR-155 consent, dated 2026-09-13.** This row exists because they were already being served publicly with no tier declared at all — publication by omission, which is precisely what this registry exists to make impossible. The owner's ruling was to keep publishing them, so what changed is the stamp and not the surface.
- Owner pain-flag dismissals (#4036): `USER#matthew#SOURCE#training_constraints` / `DISMISSAL#<site>#<date>` — Matthew's own statement that a flagged body site is resolved, stored with the site he named, the date he said it and **his verbatim words**, plus the flag instance it dismisses (note date + movement). **Owner-only, with no public projection of any kind** — it is a sentence about his body and an injury history, and the only readers are the owner-facing planning surfaces (`plan_next_session`'s tripwire and the joints/tendons critic). Declared here before the first record exists, per ADR-154's ordering, so there is no window in which an owner statement about an injury is stored under no tier. Classed `CROSS_PHASE` (ADR-077): a reset must never wipe it, because wiping it would silently re-arm every site he has already said is resolved, and the input cannot be recomputed from anything.
- Mobility sessions and profile (owner direction, 2026-12-28): `USER#matthew#SOURCE#mobility` / `DATE#<day>#PLAN#<id>`, `DATE#<day>#DONE#<id>`, `STATE#profile` and `CATALOG#<pose id>` — the stretching sessions planned for him, what he actually held, and the poses he cannot do, avoids or prefers, his limitations with their reasons, where he is tight, sore or in pain, and the poses the public catalogue does not carry. **Owner-only, with no public projection of any kind**; the timer page is public but holds no data (the session travels in the link's fragment, without the reason lines; a private pose plays a chime, so its name is never requested from a server). `tests/test_mobility_isolation.py`.
- Named-human contact state (#4063): `USER#matthew#SOURCE#named_human_contact` / `STATE#current` — the episode de-dup and cooldown row for the disengagement check-in path (v0.3 §9/§13.3): the date Matthew last used the platform (the episode anchor), how many days quiet, and on which dates a check-in went out and in which mode (preview to the owner, or armed to the contact). **Owner-only, no public projection of any kind.** It carries no identity: the contact's name and address live ONLY in the private S3 object `config/coaching/named_human.json`, are read at send time, and are never written to DynamoDB, logs or this repo (`tests/test_named_human_contact_4063.py` greps the tree for the field shape). The email itself carries no health data — only that he has gone quiet and a nudge to check in. Declared before the first row exists (ADR-154's ordering). Classed `SYSTEM_STATE` (ADR-077): a reset must not wipe it, or the contact would be re-mailed for a stretch they were already told about. The support contact's two OWNER-side prompts (#5125, `coach.support_contact_prompts`) — the weekly "have you checked in with your support person this week?" text and the pre-agreed disruption call (a reminder to HIM once the #5121 early-warning flag or #5088 disruption mode has been up for a default 3 days) — go only to the owner's private Telegram lead seat, name the contact generically, and never read the private object (the Telegram worker holds no grant on it); their write-once claims ride the existing `COACH#outbound_events` ledger (`SUPPORT_CHECKIN#<week>` / `SUPPORT_CALL#<trigger>#<start>`), dates only. The silence alert above stays the ONLY path that reaches the contact (`tests/test_support_contact_prompts_5125.py`).
- Chat pending-writes queue (#4078): `USER#matthew#SOURCE#pending_writes` / `PENDING#<ts>-<hash8>` — writes a chat coaching session proposed and Matthew has not yet approved or discarded: the target write tool's name, its **exact arguments** (stored as JSON text), a one-line summary and optional context. **Owner-only, with no public projection of any kind** — a queued row can carry anything a write tool accepts (journal-grade text, a statement about his body, a meal), so it takes the highest tier of what it may hold. The only readers are MCP (`manage_pending_writes`, `get_capture_queues`) and the nightly qa-smoke age check, which reports ids, tools and ages, never the arguments. Declared before the first row exists (ADR-154's ordering). Classed `SYSTEM_STATE` (ADR-077): a workflow buffer — an approved write lands in its target partition under that partition's own class. Open rows never expire; resolved rows carry a 90-day `ttl`.
- Recommendation record (#6158, owner ruling 2026-11-22): `USER#matthew#SOURCE#coach_recommendations` / `REC#<rec_id>` and its append-only events `REC#<rec_id>#EV#<ts>#<kind>#<nnn>` — a coach's material, actionable recommendation in its exact words, the coach and channel, the evidence and context it used, its decision window, Matthew's explicitly reported answer (accepted / declined / partially followed / deferred / still deciding; absence reads "not recorded"), the follow-up day he agreed, the outcome and the corrections linked to it. **Owner-only, with no public projection of any kind** — private coaching in his own words. Declared before the first row exists (ADR-154's ordering). Writer: the owner's MCP tool `manage_coach_recommendation` only; nothing sets an answer from sensor, training or nutrition data. Readers: that tool and the coach-context pilot (`coach.coach_context_pilot`, dark behind its `LIVE` switch: his Telegram coach thread and the coach session packet); no web, email, content or site-generator module can reach it (`tests/test_recommendation_record_6158.py`). Classed `CROSS_PHASE`.
- Research findings store (#6208, owner rulings 2026-11-22, epic #6206): `USER#matthew#SOURCE#research_findings` / `FINDING#<finding_id>` and its append-only events `FINDING#<finding_id>#EV#<ts>#<kind>#<nnn>` — the questions Matthew is researching, the verified sources he read (PMID, DOI or an allow-listed guideline URL, each with its review depth), what the evidence says and how strong it is, how far it applies to him, its limitations and risk tier (supplements, electrolytes, medication), the responsible coach, its review-by date and state, links to recommendations and experiments, his decisions in his own words and his personal results copied from an experiment analysis. **Owner-only, with no public projection of any kind** — what he is considering about his own health. Declared before the first row exists (ADR-154's ordering). Writer and reader: the owner's MCP tool `manage_research_finding` only; no coach prompt, web, email, content or site-generator module can reach it (`tests/test_research_findings_6208.py`). Simulated findings are flagged by `origin` and left out of every default list. Classed `CROSS_PHASE`. **Second record kind (#6292, owner rulings 2026-11-26):** `PERSONAL_HYPOTHESIS#<hypothesis_id>` and its events `PERSONAL_HYPOTHESIS#<hypothesis_id>#EV#<ts>#<kind>#<nnn>` in the same partition — his working hypotheses about himself: an open question, competing explanations, the evidence for and against each with where it came from, a confidence in words, his own view (confirmed, corrected, rejected in his words, or not interested) and a status. An interpretation, never a diagnosis (a diagnostic-language tripwire refuses one). Same tier, same class, no new source; every write is queue-only (performed only by `manage_pending_writes` approve), reader and writer the owner tool `manage_personal_hypothesis`; no coach prompt, site route, email or content module can reach it, and the prompt seam for a later ruling is off (`tests/test_personal_hypotheses_6292.py`).
- Owner clinical record (ADR-155 amendment, 2026-10-12): `USER#matthew#SOURCE#clinical` — diagnoses and clinical events (`EVENT#<date>#<slug>`), medications (`MED#<slug>`), consumer-device ECG recordings (`ECG#<timestamp>#<device>`), clinical lab panels (`LABS#<date>`), intake history (`HISTORY#<date>`), his clinicians' standing guidance for coaches (`GUIDANCE#current`) and a `DOC#<date>#<slug>` index row per source document, with source documents under `s3://matthew-life-platform/raw/matthew/clinical/<YYYY-MM-DD>/`. **Never on a public surface — no projection, no aggregate, no count.** Unlike the rest of this tier it may enter AI coach context, by owner ruling: the registry tier is `TIER_INTERNAL` (`field_tiers.py`: "not published, but safe inside owner-facing tooling and AI context"). The one reader is `lambdas/health/clinical_facts.py`, rendered into the daily-brief coaches' input, the expert analyzer's shared system prompt and the owner's Telegram coach thread; on the first two, whose output can reach a public page, the block is guardrails only (the neutral `public_rules`; owner ruling 2026-10-14) and carries no clinical fact. Owner-written only (`scripts/load_clinical_record.py`, from a file kept outside this public repo — no clinical value is ever committed). Classed `CROSS_PHASE` (ADR-077): a reset must never hide a standing medical instruction.
- Heart-rhythm event channel (#4972, owner ruling (c) 2026-10-17: heart-rhythm data is owner-only): the `RHYTHM#ECG#<local-ts>#<device>`, `RHYTHM#HRNOTIF#<local-ts>#<kind>` and `RHYTHM#MEDLOG#<local-ts>#<name-hash>` rows inside `USER#matthew#SOURCE#clinical` — watch ECG results, high/low/irregular/hypertension heart-rate notifications and the medication log, written by the Health Auto Export webhook through `clinical_facts.put_channel_rows` (`lambdas/health/rhythm_channel.py`). **Stricter than the partition: every `rhythm_*` field and `cross_device_same_day` is `TIER_OWNER_ONLY`** in `field_tiers.FIELD_TIERS["clinical"]` — never a public surface, never an AI narrative context (the coach fact pack is #4977's ruling), stripped by every row dumper. **The one reader (#4972 part 2):** `rhythm_channel.read_events` hands neutral events (no medication name or dose, no device, no reading) to `health/rhythm_owner.py`, whose only importer is the daily brief email's owner-only "Heart rhythm" section (`emails/brief_lines.py`; the email goes to the owner alone, a demo brief omits it). Counts are stored records with n and window, and the one advice string is "discuss with your clinician" (`tests/test_rhythm_owner_4972.py`). Feeding it to any coach or model needs an owner ruling on the tier first. No event = no row; nothing is written to the `apple_health` day row. `tests/test_rhythm_channel_privacy_4972.py` sweeps the reader trees and walks every `/api/*` GET handler against a table holding a channel row.
- Eight Sleep fuller-response fields (#6670, owner ruling 2026-12-14): the night-level fields the `eightsleep` writer extracts from the fuller trends response — snoring time and share, the vendor's own WASO and wake-up count, the sleep-debt model, the vendor's quality and routine sub-scores, minutes to leave bed, the session count and main-session device id, awake time before and after sleep and out of bed, short awakenings, bed-surface and room temperature (avg/min/max), the lowest 5-minute heart rate and the median RMSSD (the full list is `field_tiers.FIELD_TIERS["eightsleep"]`). **Owner-only until the owner rules per surface** — off every public surface and out of AI narrative context; ADR-118 retired the temperature surfaces, and bringing any back is his call surface by surface. The series, the stage timeline and the snoring episodes stay in the raw archive only. The pre-existing Eight Sleep fields keep their tier.

### Tier 3 — Never exposed (system internal)
- OAuth refresh tokens, API keys, secrets
- Internal coach state (preamble drafts, prediction confidence scores)
- Raw S3 archives of source API responses
- DLQ messages, validation errors
- CloudWatch logs
- Rate limit counters

### PII Definition (regulatory framing)
Per typical health-data definitions, the following fields are **PII** regardless of tier:
- Name (Matthew)
- Email addresses (subscribers, recipients)
- Any biometric data tied to identity
- Journal entries (contain personal narrative)
- Reading notes/reflections (contain personal narrative) + spaced-retrieval responses
- Location data (Strava GPS traces, weather queries by city, reading-session location)
- Body composition images / DEXA scans

**No PII is in Tier 0.** Public site exposes aggregates only; never raw values tied to identity at granular timestamp resolution.

**Enforced structurally (ER-06):** `deploy/pii_surface_guard.py` + `tests/test_public_surface_pii_guard.py` scan the published `site/` surface fail-closed (blocked-vice keywords, SSN / 16-digit / non-allowlisted email, and a non-committed personal-literal denylist) — in CI and again inside `sync_site_to_s3.sh` before the S3 sync. This policy is no longer convention-only. See `docs/TESTING.md` §12.

---

## Retention Policy

### Hot tier (DynamoDB single table)

| Data type | Partition pattern | Retention | Notes |
|-----------|-------------------|-----------|-------|
| Computed daily metrics | `USER#matthew#SOURCE#{computed_metrics,daily_insight,character_sheet,adaptive_mode}` | **Forever** | Trend analysis needs full history |
| Raw daily ingestion | `USER#matthew#SOURCE#{whoop,withings,strava,...}` | **Forever** | Source of truth for analysis |
| Journal entries | `USER#matthew#SOURCE#notion` | **Forever** | Long-term reflection value |
| CGM readings | `USER#matthew#SOURCE#apple_health` | **Forever** | Pattern detection across years |
| Habit scores | `USER#matthew#SOURCE#habit_scores` | **Forever** | Streak + correlation analysis |
| Coach threads | `COACH#{coach_id}` | **Forever** | Coaching memory |
| Reading library (ADR-097) | `BOOK#{bookId}`, `READING#{bookId\|REC\|PROFILE\|IDEA#…}` | **Forever** | Durable identity data (CROSS_PHASE); private fields gated server-side |
| Sick days | `USER#matthew#SOURCE#sick_days` | **Forever** | Analysis context |
| Owner clinical record (ADR-155 amendment, 2026-10-12) | `USER#matthew#SOURCE#clinical` (`EVENT#`/`MED#`/`ECG#`/`LABS#`/`HISTORY#`/`GUIDANCE#current`/`DOC#`) | **Forever** | CROSS_PHASE clinical truth; `TIER_INTERNAL` — coach AI context only, never public; owner-written |
| Heart-rhythm event channel (#4972) | `USER#matthew#SOURCE#clinical` (`RHYTHM#ECG#`/`RHYTHM#HRNOTIF#`/`RHYTHM#MEDLOG#`) | **Forever** | CROSS_PHASE (the partition's class); fields `TIER_OWNER_ONLY` — no AI context, never public; one owner reader (the daily brief's owner section via `health/rhythm_owner.py`); webhook-written, conditional put (never overwritten) |
| Private intake / flourishing / felt-probe (2026-07 additions) | `USER#matthew#SOURCE#{private_intake,flourishing,felt_probe}` | **Forever** | RAW_TIMESERIES class (ADR-077, `phase_taxonomy.py`) — logged/derived owner facts; #1405, #1403, #1409 |
| **The morning note** (#4189, 2026-09-27) | `USER#matthew#SOURCE#morning_note` `sk=MORNING_NOTE#<PT day>` | **Forever** | RAW_TIMESERIES (ADR-077) — a logged self-report fact, same class as `evening_ritual`; **public by owner ruling 2026-09-26** (Tier 0 above). One row per Pacific day, owner-token write only |
| **His own words** (#4584, 2026-10-04) | `USER#matthew#SOURCE#owner_words` `sk=WORDS#<PT day>#<sha256[:12]>` | **Forever** | RAW_TIMESERIES (ADR-077) — his own words, same class as `morning_note`; a clean entry public (Tier 0 above, owner decision 2026-10-04), a held one stored and never served |
| **Inbound social posts** (#1668–#1677, #2603) | `USER#matthew#SOURCE#{youtube,bluesky,mastodon,x,instagram,tiktok}` `sk=DATE#{d}#{post_id}` (+ `sk=PASTE#{d}#{post_id}` staging on the closed three) | **Forever** | RAW_TIMESERIES (ADR-077). **Matthew's OWN public posts** — content he already published under his own name, captured back in (fetched where a free read path exists; **paste-only** for x/instagram/tiktok, which hold no token or client at all). Not third-party PII, so absent from `NON_OWNER_PII_PARTITIONS`, but **not therefore unguarded**: every row is stamped `origin` (`human`\|`platform`) by `lambdas/privacy/social_provenance.py`, and re-publication on any platform surface is **fail-closed** behind `lambdas/privacy/broadcast_sensitivity_gate.py` (#1673) — a row is displayable only on `sensitivity_status == "cleared"`, so a missing, unknown or errored verdict **holds** rather than publishes. Third parties named *inside* a post's `text` are governed by that gate + the editorial guardrails below, not by this row. |
| Rate limit counters | `RATE#{endpoint}#{ip_hash}` | **2 hours (DDB TTL)** | Auto-expire via `ttl` attribute (P1.7) |
| Auth failure markers | `USER#matthew#SOURCE#{src}` `sk=AUTH_FAILURE` | **24 hours (DDB TTL)** | Circuit breaker; auto-expire (P3.6) |
| Health check results | `USER#matthew#SOURCE#health_check` | **Forever** | Operational audit trail |
| **Subscriber emails** (#1350/#3044 — third-party PII) | `USER#matthew#SOURCE#subscribers` `sk=EMAIL#{sha256(email)}` | **Anonymize at unsubscribe — 0 days** (signed v2 2026-08-23, supersedes the 548-day window of 2026-07-25) | **SIGNED (#3044, 2026-08-23; supersedes #1350's 548-day window):** the unsubscribe handler (`web/email_subscriber_lambda.handle_unsubscribe`) anonymizes IN THE SAME WRITE that flips the status — plaintext `email` redacted to `[redacted]`, `ip_hash` dropped, `anonymized_at` stamped — while the sk (the sha256 hash), `status`, and timestamps are KEPT so the subscriber COUNT and confirmation state that public stats reference survive, and the hash is the suppression record that prevents re-mailing. Active (pending/confirmed) subscribers are never touched. The signed window + mode are a single constant: `lambdas/content/subscriber_retention.py::RETENTION_WINDOW_DAYS` (=0) / `RETENTION_MODE` (=`anonymize`). The weekly (Mon 08:00 UTC) `delete_user_data_lambda` `{"subscriber_retention_sweep": true, "apply": true}` EventBridge rule is now the BACKSTOP (legacy pre-v2 rows + any failed inline write — worst-case SLA ≤7 days); the attended equivalent is `python3 deploy/subscriber_retention_purge.py --mode anonymize --apply` (omit `--apply` for a dry run). A single subscriber can also be hard-deleted on request (including the hash) via `delete_user_data_lambda`'s `{"subscriber_email": "...", "confirm": "DELETE"}` shape — `/privacy/` states a 7-day SLA. **Pending-confirmation expiry (#3566, added 2026-09-06):** a `pending_confirmation` row is not covered by the policy above (it is never `unsubscribed`) and was previously retained forever once its confirm token expired — two 2026-07-03 rows sat 61+ days past their 2026-07-05 token expiry, still plaintext and still counted as live pending. The SAME weekly sweep now transitions any `pending_confirmation` row whose token has been expired more than `lambdas/content/subscriber_retention.py::PENDING_EXPIRY_GRACE_DAYS` (=7 days) to a terminal `status="expired"`, scrubbing PII the same way (`expired_pending_item`) — reported under its own `pending_expired_*` keys, never folded into the unsubscribe-retention count above. `tests/test_data_governance_retention_coverage.py` requires this signed row to keep naming a day-count window; `tests/test_subscriber_retention_sweep.py` asserts the window is 0 days and that no eligible row survives un-anonymized. |

### Warm tier (S3)

| Prefix | Retention | Lifecycle rule |
|--------|-----------|----------------|
| `raw/` (per-source archives) | Current: forever; **non-current versions: 7 days** | P1.3 — `raw-expire-noncurrent-versions-7d` |
| `raw/` (incomplete uploads) | **Abort after 7 days** | P1.3 — `raw-abort-incomplete-multipart-7d` |
| `uploads/` (HAE webhooks etc.) | **Current: 30 days; non-current: 7 days** | P1.3 — `uploads-expire-30d` |
| `reader_input/` (**third-party PII** — the two moderated reader-input doors, `/api/board_question` → `reader_input/board_questions/{id}.json` and `/api/submit_finding` → `reader_input/findings/{id}.json`; each record carries the reader's OPTIONAL `email` verbatim and an unsalted `ip_hash` (sha256(ip)[:16]) beside the text; #3559 / SEC-1) | **SIGNED 2026-12-10 (owner ruling, #6238 F18): 90 days from receipt, plus a per-record delete path, as a PRECONDITION of any new reader write door (#6088/#6114) — no door may open until BOTH ship: a `reader_input/` expiry rule at 90 days (current and non-current) in `s3_lifecycle.json`, and a `reader_input` event shape in `delete_user_data_lambda` that removes one reader's record by email or id.** The prefix holds no records today, so nothing is overdue; the two doors that exist write nothing live. Until the first door opens, no lifecycle rule exists, on the earlier reasoning: a moderation queue must not self-destruct under the owner (`uploads/`' 30-day expiry is why that prefix was not used). Not delete-protected, so the owner can purge a moderated record by hand; nothing is anonymously readable (no public-read bucket-policy statement, no CloudFront behaviour — `tests/test_reader_input_prefix_3559.py` derives both from `deploy/bucket_policy.json`). Until 2026-09-05 these records lived under `generated/` (anonymous `GetObject`, key derivable from the public answers feed); the five live objects were redacted in place that day and the write site moved. Open: salting `ip_hash` (a secret the doors do not yet hold), and the expiry rule and delete path named above | none (deliberate; see retention) |
| `generated/` (Lambda-written: OG images, dashboard, journals) | **Current: forever; non-current: 7 days (keep 1)** | P1.3 — `generated-expire-noncurrent-7d` |
| `generated/qa_archive/` (generation-time AI-surface archive: text + screenshots, #1441) | **Listed 90 days; bytes fully purged ≈ day 97** (audit-log class — the D3 review-pack evidentiary window). Versioned-bucket mechanics: delete marker at 90d → the noncurrent data version expires 7d later (own rule, NO keep-newest carve-out — the `generated/` keep-1 rule must not shield these write-once keys) → expired delete marker swept | #1441 — `qa-archive-expire-90d` + `qa-archive-clean-delete-markers` |
| `generated/archive/` (the nightly public permanence archive, #1400) | **Current: forever; non-current: 7 days (keep 1)** — inherits the `generated/` rule unchanged, and needs no rule of its own: the run overwrites three fixed keys in place rather than accumulating dated ones. The single dated artefact (`final-YYYY-MM-DD.tar.gz`) is written only if the continuity switch trips, and is meant to be permanent. | P1.3 — `generated-expire-noncurrent-7d` (inherited) |
| `config/` (platform config: filters, schemas) | **Current: forever; non-current: 30 days (keep 3)** | P1.3 — `config-expire-noncurrent-30d` |
| `deploys/` (Lambda deploy artifacts) | **Current: 30 days; non-current: 1 day (keep 1)** | Pre-existing (Expiration) + #2642 (`NoncurrentVersionExpiration` at 7d) + #3368 (tightened 7d → 1d) — `expire-lambda-deploy-artifacts` |
| `cloudtrail/` (audit logs) | **90 days** | P2.5 / P7 — `cloudtrail-expire-90d` |
| `mcp-audit/` (MCP write-audit trail, #753) | **90 days** (classed with `cloudtrail/` audit logs); Infrequent Access at 30 days | #886 — `mcp-audit-ia-30d-expire-90d` |
| `backups/ddb-export/` (the monthly whole-table DynamoDB export, #6352 — SSE-KMS under its own key `alias/life-platform-recovery-export`; restore procedure in `docs/DISASTER_RECOVERY.md`) | **400 days** (twelve monthly exports approved; the rule keeps at most 13); bytes purged 7 days after expiry; incomplete uploads aborted at 7 days | #6352 — `ddb-export-expire-400d` + `ddb-export-clean-delete-markers` |
| `backups/forensic/journal-privacy-20261104/` (private forensic evidence of the 2026-11-04/05 journal-privacy remediation: removed CI artifacts, git bundles, unpublished site/media originals) | **Until 2027-05-03** (owner ruling 2026-11-05: "keep private forensic backups with controlled access and retention"; ~90 days past remediation with a hard cap); no public grant, no CloudFront behaviour | #5607 — `forensic-journal-privacy-expire-2027-05-03` |
| `remediation-log/` (remediation audit ledger — agent runs, ADR-064; the `automerge/` sub-prefix is the retired gate's empty history, ADR-065/#2833) | **Forever**; only the `dispatch-dedupe/` sub-prefix (transient dedupe markers) expires at **1 day** | `remediation-dispatch-dedupe-expire-1d` |
| `site/` (published website) | **Current: forever; non-current: 7 days (keep 1)** — every content-hashed redeploy versions the whole tree; `rollback_site.sh` rebuilds from git and never reads noncurrent S3 versions, so this cannot break rollback | #2642 — `site-expire-noncurrent-7d` |
| `dashboard/`, `blog/` | **Forever** (static content) | None — long-lived public assets |

All lifecycle rules are declared in **`deploy/apply_s3_lifecycle.sh`** — the single source
of truth for the bucket's lifecycle configuration (the bucket is CDK-imported via
`Bucket.from_bucket_name`, so lifecycle lives outside IaC; see `docs/MANAGED_WHERE_LEDGER.md`).
Lifecycle expiration is executed by the S3 service itself — no IAM principal is evaluated
against the bucket policy — so it coexists with the `ProtectDataFromDeployScripts`
`s3:DeleteObject` Deny on `matthew-admin` (`deploy/bucket_policy.json`).

### Cold tier (none)
No Glacier or deep-archive tier is in use today. Could be added if compliance demands long-term retention with reduced costs.

### Logs

| Source | Retention |
|--------|-----------|
| Lambda CloudWatch Logs (most) | **30 days** (P1.1; `LOG_RETENTION_DEFAULT_DAYS`, the `lambda_helpers.py` default) |
| Lambda CloudWatch Logs (power-tuning) | **14 days** |
| Lambda CloudWatch Logs (security tier: canary, key-rotator, dlq-consumer, cf-auth, buddy-auth — registry `cdk/stacks/constants.py::SECURITY_TIER_LOG_FUNCTIONS`) | **90 days** — the three CDK-owned functions by construction (`lambda_helpers.py` derives the tier from the registry, #3278); the two Lambda@Edge auth gates (replica groups `/aws/lambda/us-east-1.<fn>` in EVERY region that ever served a request — CDK cannot own them) by `python3 deploy/apply_log_retention.py --apply`, idempotent; asserted weekly in all enabled regions by `deploy/drift_sentinel.py::check_log_retention`, and this row is asserted against the registry by `tests/test_security_log_retention_3278.py` |
| CloudTrail events | **90 days** (S3 lifecycle) |
| DLQ messages | **14 days** (SQS retention) |
| Validation errors archive (S3) | Forever in `validation-errors/` prefix |

### Secrets
- **Auto-refreshed on use**: OAuth (Whoop, Withings, Strava, Garmin, Eight Sleep) — rewritten on every successful ingestion
- **Auto-rotated 90d**: `life-platform/mcp-api-key` via key-rotator Lambda
- **Retired, never rotated again (#6351)**: `life-platform/ai-keys`, `life-platform/site-api-ai-key` (legacy Anthropic keys — no reader, no grant; vendor key disabled 2026-12-13, secrets in their deletion window, permanently removed 2027-01-01)
- **Manual rotation 180d**: Notion, Habitify, Dropbox, Eight Sleep client
- **Manual rotation 365d**: Todoist
- Staleness alerts: OAuth >60d, manual-rotation >120d (freshness checker, P2.6)

---

## Data Subject Rights (if ever required)

### Export
- Two distinct artefacts, and conflating them would be a privacy incident: `lambdas/operational/data_export_lambda.py` is the **owner's** full export (every partition, private `exports/` prefix, on demand); the #1400 nightly archive at `/archive/latest.tar.gz` is **public** and contains only the Tier 0 surface. The public archive makes no promise about the owner's export, and the owner's export never enters it — see `docs/PERMANENCE_CONTRACT.md` §6.
- `lambdas/operational/data_export_lambda.py` exists; the partitioned JSON dump is RETIRED (#6352, owner ruling 2026-12-10: the handler answers 410 and the role holds no table read or `exports/*` write). Its one schedule starts the monthly native table export to `backups/ddb-export/`. Generates a snapshot of all DDB partitions + S3 archive references.
- Census derives from `phase_taxonomy.SOURCE_CLASS` (#498/X-10), not a hand count — every non-`SYSTEM_STATE` source is covered automatically as new sources are added (105 non-`SYSTEM_STATE` of 125 classified sources as of 2026-11-22). The prior "audit P7.1 still outstanding" concern (a hand-maintained count that would silently drift) is resolved structurally by that dynamic derivation.

### Deletion
- `lambdas/delete_user_data_lambda.py` is **implemented, CDK-deployed** (`life-platform-delete-user-data`, `cdk/stacks/operational_stack.py`), **alarmed** (`life-platform-delete-user-data-errors`), and **unit-tested** (`tests/test_delete_user_data.py`). It wipes a user's DDB items + S3 objects + per-user Secrets Manager entries in one call, writes an audit record to `USER#admin#SOURCE#deletion_log`, and refuses protected users (`matthew`/`admin`/`system`) in code.
- **#1350 addition:** a second event shape (`{"subscriber_email": "...", "confirm": "DELETE"}`) deletes ONE subscriber row — the shape the generic `user_id` path structurally cannot reach, since subscriber rows live under the owner's pk namespace (`USER#matthew#SOURCE#subscribers`), not a per-user pk.
- **Trigger:** manual invocation only (`aws lambda invoke`, below) — there is no self-service request-driven web form. That gap (a public delete-my-data page) is real but distinct from "not yet wired"; the underlying capability exists, deployed, and tested. The Phase 6 multi-user roll-out (formally deferred per ADR-057) is the context for whether a self-service form is ever built.

### Access
- Matthew accesses everything via MCP (Claude Desktop); the `dash.averagejoematt.com` dashboard was retired 2026-12-12 (#6625).
- Subscribers see only Tier 0 + their interaction history (via subscriber token).

---

## Delete Procedure (today — via the deployed Lambda)

For a clean wipe of a test user's data, or a single subscriber's data, invoke
`life-platform-delete-user-data` directly. It performs the DDB scan+batch-delete,
S3 prefix cleanup, and per-user Secrets Manager deletion in one call — no separate
manual steps.

```bash
# ── Generic user wipe (never matthew/admin/system — refused in code) ──
USER_ID=test_user_to_delete

# 1. Dry run — counts what WOULD be deleted, deletes nothing
aws lambda invoke --function-name life-platform-delete-user-data \
  --payload "{\"user_id\":\"${USER_ID}\",\"dry_run\":true}" \
  --cli-binary-format raw-in-base64-out /tmp/plan.json && cat /tmp/plan.json

# 2. Real delete — requires the explicit confirm string
aws lambda invoke --function-name life-platform-delete-user-data \
  --payload "{\"user_id\":\"${USER_ID}\",\"confirm\":\"DELETE\"}" \
  --cli-binary-format raw-in-base64-out /tmp/result.json && cat /tmp/result.json

# ── Single subscriber (#1350) — narrower: touches ONE EMAIL# row only ──
EMAIL=person@example.com

aws lambda invoke --function-name life-platform-delete-user-data \
  --payload "{\"subscriber_email\":\"${EMAIL}\",\"dry_run\":true}" \
  --cli-binary-format raw-in-base64-out /tmp/sub_plan.json && cat /tmp/sub_plan.json

aws lambda invoke --function-name life-platform-delete-user-data \
  --payload "{\"subscriber_email\":\"${EMAIL}\",\"confirm\":\"DELETE\"}" \
  --cli-binary-format raw-in-base64-out /tmp/sub_result.json && cat /tmp/sub_result.json

# ── CloudTrail confirmation ──
# Wait ≤24h for CloudTrail to record the deletions; archive the trail entries
# as the audit trail of the deletion event (in addition to the Lambda's own
# USER#admin#SOURCE#deletion_log audit record).
```

For the RETENTION-WINDOW bulk purge/anonymize of already-unsubscribed subscriber
rows (distinct from the single-subscriber delete above), see `deploy/subscriber_retention_purge.py`
and the "Subscriber emails" retention row (#1350) — gated on Matthew signing a window.

---

## Compliance Posture (current state)

- **GDPR**: not a GDPR data subject (US-based, no EU users)
- **HIPAA**: not a covered entity (not a healthcare provider; data is self-tracked)
- **CCPA**: technically applicable if California user added; delete-account flow (P7.3) is implemented (`delete_user_data_lambda`, both full-user and single-subscriber shapes, #1350) — the remaining gap is a self-service web form (manual `aws lambda invoke` only today)
- **SOC2 / ISO 27001**: not pursued; would require formal access-control + audit-trail processes

If any of these become relevant (e.g., onboarding a second user from CA, sale of the platform, clinician handoff), Phases 6 + 7 of the audit plan address the remaining gaps. Phase 6 (multi-user / Cognito) was formally deferred in ADR-057 — see that ADR for re-open triggers.

---

## Audit Trail

| Date | Change | Reference |
|------|--------|-----------|
| 2026-05-16 | Initial document; consolidates per-data-type retention scattered across P1.1, P1.3, P1.7, P2.6, P3.6 | This commit |
| 2026-05-16 | S3 KMS encryption activated for new objects | P2.4 changelog v7.2.0 |
| 2026-05-17 | S3 KMS rollback to AES256 (website endpoint incompatibility) | ADR-053 (v7.20.0) |
| 2026-09-27 | The morning note (`SOURCE#morning_note`) registered Tier 0 — public by owner ruling 2026-09-26 (the brief's "Tier 1"), the ADR-154 order kept: ruled before the first write | #4189 (Refs #4182) |
| 2026-10-04 | His own words (`SOURCE#owner_words`) registered Tier 0 for a CLEAN entry only, by owner decision 2026-10-04, before the first write (ADR-154 order); a held entry is private by construction | #4584 (Refs #4580) |
| 2026-05-16 | CloudTrail multi-region + delivery restored after 3-month outage | P2.5 changelog v7.2.0 |
| 2026-05-17 | Two-tier alerting (urgent + daily digest) reduces inbox noise | ADR-052 (v7.x) |
| 2026-05-17 | Phase 6 multi-user / delete-user-data flow formally deferred | ADR-057 |
| 2026-05-19 | Doc re-verified post V2 closure; data_export + delete_user_data lambdas confirmed present | This commit |
| 2026-07-08 | `mcp-audit/` retention set: IA at 30d, expire at 90d — classed with `cloudtrail/` audit logs; `apply_s3_lifecycle.sh` made the declarative full-config source of truth | #886 |
| 2026-07-13 | Repo flipped PRIVATE (was public since inception) — closes the `docs/coaching/` exposure this doc's own scope note had flagged OPEN | [[project_repo_visibility]] |
| 2026-07-18 | #1351 current-truth pass: repo-visibility + delete-lambda claims corrected, data-export census note updated (dynamic, not a hand count), 2026-07 data classes (private_intake #1405, flourishing #1403, felt_probe #1409) added, Manual Delete Procedure rewritten around the deployed lambda; `scripts/check_doc_facts.py` now polices repo-visibility/delete-lambda-status/Verified-freshness claims on this doc | #1351 |
| 2026-07-18 | #1350 code half: "Raj directive" never-delete comment replaced with a pointer to this doc's (unsigned) retention row; `deploy/subscriber_retention_purge.py` purge/anonymize implementation + `delete_user_data_lambda` single-subscriber deletion shipped, one-command-ready pending Matthew's window sign-off | #1350 |
| 2026-09-14 | `recap/` added: the daily recap card moved OFF `generated/*` (anonymously readable under `PublicReadGenerated` at the S3 origin, with or without CloudFront). Eight daily cards and the weekly shipped there on deploy and were verified world-readable — http 200, byte-identical — at keys derivable from a date, with the prefix named in the public repo. Cards carry weight, cumulative loss, daily grade and habit misses by name. The exposed objects could not be DELETED (`ProtectDataFromDeployScripts` denies DeleteObject on `generated/*`) and were overwritten in place; the prefix moved, and `tests/test_public_write_prefix_registry_3741.py` now guards the SET — every write grant under an anonymously-readable prefix must declare that intent | #3741 |
| 2026-12-10 | `reader_input/` retention SIGNED (owner ruling, #6238 F18): 90 days + a delete path, a precondition of any reader write door; rule and delete shape ship with the first door (#6088) | #6238 |
| 2026-09-05 | `reader_input/` added (third-party PII, UNSIGNED): the two reader-input doors' moderation records moved OFF `generated/*` (anonymously readable under `PublicReadGenerated`; records carried `email` + `ip_hash`). Write site `web/site_api_capture_store.capture_key()`, serve-role grant, moderation script and the guard test moved as one set; existing objects are the owner's `aws s3 mv` | #3559 |
| 2026-07-19 | `generated/qa_archive/` added (90d, audit-log class): generation-time archive of every AI surface — text written by `lambdas/common/qa_archive.py` at each surface's publish point, screenshots by the daily standalone visual-qa sweep. No new PII class: archives the already-public reader-facing text plus rendered-page screenshots | #1441 |
| 2026-07-25 | #1350 [gate:owner] **SIGNED**: subscriber emails → anonymize 548 days (18 months) post-unsubscribe (was UNSIGNED). Signed window/mode centralized in `lambdas/content/subscriber_retention.py`; enacted weekly by `delete_user_data_lambda`'s `subscriber_retention_sweep` EventBridge rule (reuses existing IAM — no role change); guard test `tests/test_subscriber_retention_sweep.py` added | #1350 |
| 2026-08-18 | `deploys/` gained `NoncurrentVersionExpiration` (7d, keep 1) and `site/` gained a noncurrent-version rule (7d, keep 1) — closes 67 GB of unbounded noncurrent-version growth (`life-platform-s3-bucket-size-high` red 4.5 days). `imports/` found accumulating noncurrent versions under zero current bytes (2.23 GB) — flagged, not yet covered, out of scope for this pass | #2642 |
| 2026-08-23 | #3043 (DIL-001/DIL-012) containment: 5 PRIVATE-marked `docs/coaching/` files relocated to `s3://matthew-life-platform/config/coaching/`; scope note rewritten to the true PUBLIC posture (the pre-fix note still claimed PRIVATE, 34 days after the 07-20 public flip); `check_doc_facts.py` repo-visibility gate un-inverted (asserts LIVE visibility via `gh api`, was hardcoded "truth is PRIVATE"); structural marker guard `tests/test_no_private_markers_3043.py` added; dated risk acceptance for the historical exposure recorded in the diligence register | #3043 |
| 2026-08-23 | #3044 (DIL-003/DIL-013) **retention row re-signed v2**: subscriber emails → **anonymize AT unsubscribe (0 days)**; the handler scrubs inline, the weekly sweep demoted to backstop (≤7d worst case). Unsubscribe links tokenized fleet-wide (signed HMAC over the email hash — no plaintext email in URLs; legacy links sunset 2026-09-22); `/privacy/` copy rewritten to the implemented contract | #3044 |
| 2026-08-23 | #3045 (DIL-008/DIL-011, ADR-155, `gate:owner` signed): Tier-2 publication becomes a recorded decision — `TIER_OWNER_PUBLISHED` stamp added to `lambdas/privacy/field_tiers.py`; the full currently-served public surface (vitals set, labs panel, sleep-stage trio, lean mass, DEXA summary) stamped by explicit consent; every remaining Tier-2 prose row ported into the registry (field-level or source-level); this doc's Tier-2 section now GUARDED against the registry by `tests/test_data_governance_tier_guard_3045.py` — the twin-sources drift class is closed | #3045 |
| 2026-08-24 | DIL-026/#2799: `imports/` closed — gained `NoncurrentVersionExpiration` (7d, keep 1), same shape as `raw/`. Was the flagged-but-out-of-scope gap from #2642's pass (2.07 GB noncurrent measured under ~0 current bytes, unbounded age — confirmed again live). Lifecycle config externalized to `deploy/s3_lifecycle.json` (single writer for both `apply_s3_lifecycle.sh` and the new declared-vs-live drift assertion, `deploy/drift_sentinel.py::check_s3_lifecycle`, weekly). `life-platform-s3-bucket-size-high` re-derived 50GB → 65GiB from measured steady-state (deploys/ 7-day rolling churn dominates at ~41-44GB under the now-routine multi-agent deploy cadence, not a coverage gap — the existing #2642 rule is confirmed live and correctly configured) | #2799 |
| 2026-08-30 | #3278: the 90-day security-log tier was prose only — measured live: 30d in us-east-1/us-west-2, NEVER_EXPIRE in eu-west-2/eu-west-1/eu-central-1/us-east-2/us-west-1 (Lambda@Edge replica groups of the auth gates), and no group anywhere at 90. Decision: the CONFIGURATION moves to 90 (the row stands; it matches the CloudTrail/`mcp-audit/` 90d audit class) — declared once in `cdk/stacks/constants.py`, derived by CDK for the three regional functions, written by `deploy/apply_log_retention.py` for the edge replicas, asserted weekly across every enabled region by `drift_sentinel.check_log_retention` (+ `ec2:DescribeRegions` on the remediation role). `buddy-auth` added to the row — same auth-gate class, same edge mechanism | #3278 |
| 2026-08-31 | #3368 (fin-diligence): `deploys/` noncurrent-version expiry tightened 7d → 1d (keep-newest-1 retained). ~72GB of noncurrent deploy bundles measured under the 7d window (one-bundle fleet sweeps mint ~1.7GB each; 14 sweeps on 08-31 alone) and nothing reads them — the scripted rollback (`rollback_lambda.sh`, CI auto-rollback, `deploy_fleet.sh::seed_artifacts`) reads only the CURRENT `deploys/<fn>/previous.zip`; repo sweep found zero `list-object-versions`/VersionId S3 reads. Trade-off accepted: the MANUAL deep-rollback window (older versions via S3 versioning) shrinks to ~1 day + the 1 kept newest noncurrent generation; beyond that, re-deploy from a git ref | #3368 |
| 2026-11-14 | #5948: the Vices guardrail below was enforced by one renderer on one page (2026-06-23) while five public payloads (`/api/vice_streaks`, `/api/habits` `per_habit`, `/api/mind_overview`, `/api/habit_registry`, `/api/domains`) and the static `config/domains.json` + `config/protocols.json` served every restraint label. Enforcement moved to the serving side (`lambdas/common/restraint_publication.py`, exact-name allowlist of the two permitted categories, fail closed); the non-permitted categories now reach the wire as unlabelled aggregates only; the names were removed from the two static config files, a test fixture and three shape snapshots; guard `tests/test_restraint_labels_5948.py` (handler-level + a walk of every public GET route, each with a must-fail control). No new data class; no owner ruling relaxed or widened | #5948 |
| 2026-11-22 | #6162 re-verification against code: tier registry (`field_tiers.py` four tiers incl. `TIER_OWNER_PUBLISHED`), ADR-155 date, security-tier log functions and 30-day default, every referenced test/script path and the source census re-checked; corrected the stale data-export lambda path and the source census count (105 non-`SYSTEM_STATE` of 125) | #6162 |
| 2026-11-23 | #6224 (owner ruling 2026-11-23): restraint data checked against explicit owner approvals — none found for naming the two categories, their streaks, or the unlabelled aggregates of the private categories. All withheld at the API: `/api/vice_streaks` serves `{"published": false}`; `/api/mind_overview` `vice_streaks`/`vice_timeline` empty (the timeline's stored daily total also counted the never-public categories); `/api/habits` `restraints_unnamed` and restraint group shares removed; `/api/habit_registry` `restraints_unnamed` and restraint-only groups removed; restraint names leave `/api/domains` and `/api/protocols` habit lists. The `/data/vices/` page says plainly the section is not published | #6224 |
| 2026-11-25 | #6224 (owner rulings 2026-11-26): **Mind is not scored in public** — the public character method v2 (`character-public-v2`) gives Mind no score, level, tier, XP, driver or event and leaves it out of the composite, the headline level and the XP total (its inputs include private ones; no public proxy is computed in its place — "Do not replace private inputs with inferred or renamed equivalents"); public routes serve a not-scored state with its reason. **The food-delivery source is PRIVATE** in `common.activity_publication` (`ACTIVITY_PRIVATE_SOURCES`): its last-recorded date leaves the status board, `/api/source_freshness`, `/api/last_sync` and the public input manifest, and its Nutrition multiplier never reaches the public variant. **Streak milestones and the correlation metrics** (`tier0_streak`, `habit_pct` v2) are judged on public, non-restraint habits through the one restraint predicate; streak milestone entries written from the stored streak are not served, and correlation records stamped with an older method have those pairs withheld. Guard: `tests/test_public_mind_unscored_6224.py` (route walk across a food-delivery date change, and no Mind number on any public body, each with a must-fail control). **Containment:** until a verified recompute, `PUBLIC_CHARACTER_SCORES_PENDING_RECOMPUTE` serves the overall level, tier, XP, composite and level events (and every chain-carried pillar value) as "being recalculated" on every public route and file; `/api/character_config` describes the public method only; the public-copies guard fails an archived route copy carrying a withheld word or an older method version (#6223) | #6224 |

---

**Verified:** 2026-11-22


## Editorial guardrails (public surfaces) — canonical home

Migrated from the frozen BACKLOG archive (2026-07-10 — a live guardrail was buried in a
deprecated doc). On ANY public surface (site, OG images, RSS, podcasts, build beats):

- No employer / role / industry. Partner is never named.
- **Vices:** no restraint category is ever named publicly, and no restraint figure is published — no
  streak, relapse count, held/tracked total, adherence aggregate, or count of private categories (#6224,
  owner ruling 2026-11-23: "Check those disclosures against my explicit public-content approvals ... Where
  authorization is absent, withhold the data rather than silently grandfathering it into the public site").
  No explicit owner approval was found for naming alcohol or food delivery, for their streaks, or for the
  unlabelled aggregates of the other categories (the earlier wording of this line LIMITED naming to those two;
  it was an editorial guardrail from a 2026-06-07 review, not an approval). Publishing any of it again needs
  his explicit ruling recorded here. See
  `feedback_sensitive_content` policy — the two never-public vice categories (vocabulary in the ER-06 non-committed channel, #2370) must never be public.
  **Enforced on the serving side (#5948, #6224):** `lambdas/common/restraint_publication.py` is the one place that
  decides (`NAMED_CATEGORIES` empty, `RESTRAINT_DATA_PUBLISHED` False); `/api/vice_streaks` serves only
  `{"published": false}`, `/api/mind_overview` serves its restraint fields empty, `/api/habits` and
  `/api/habit_registry` carry no restraint row, count or group share. `tests/test_restraint_withheld_6224.py` and
  `tests/test_restraint_labels_5948.py` hold this sentence equal to that module and walk every public GET route
  for a planted restraint. Publishing anything here means editing this sentence AND that module, in one change.
- Bereavement content is opt-in only.
- Correlative framing always ("associated with", never "caused").
- Down-weeks are always visible — absence of bad data is a lie of omission (ADR-104).
- Chronological age is never published, **and neither is anything computed from it** (owner ruling 2026-11-14,
  superseding PhenoAge "Option A"). A value that is a function of the age is the age, at whatever precision its
  other inputs allow: the rounded Levine phenotypic age pinned it to about 1.1 years, because the formula is public
  and linear in age and its nine markers are public. So `/api/phenoage` reads no profile and serves the nine
  drivers plus a markers-only reference line; no public path may read `date_of_birth`
  (`tests/test_age_inversion.py` holds the set at zero, `tests/age_inversion_lib.py --live` is the attack, and the PII
  guard reds on a served phenotypic-age figure). The owner's own figure: `scripts/phenoage_private.py`, run locally.
  The same rule moved the public Mifflin-St Jeor TDEE estimate to a stated reference age (ADR-152, amendment
  2026-11-14): the formula carries −5 kcal per year of age, so the estimate at his real age was a second handle.
- **Coach calls (owner ruling 2026-11-05, method 2, effective 2026-11-05).** A prediction, ask or bet is
  published only when what it is ABOUT and what it is GRADED ON are public sources
  (`lambdas/common/prediction_publication.py`). A call about the private journal (whether, when or what he
  writes), about mood, felt sense or another private self-report, or graded on one is omitted from every public
  list, count, denominator, accuracy, ledger page, Day page and coach statistic — together with every row that
  names it (learnings, grade corrections, calibration voids, a bet's two sides). Nothing counts what was left out.
  Calls filed before the rule were reviewed one by one; the repo holds only the PUBLIC set, as digests
  (`lambdas/common/prediction_publication_registry.py`, regenerated by `scripts/prediction_publication_registry.py`),
  so it names no private call and says nothing about how many there are. A call filed after the rule is
  classified by its own structure the moment it exists: a call filed gradeable is about the metrics its stored
  specs name (metric → `measurable_metrics.METRIC_SOURCES` → `activity_publication`); an observation (a free-text
  subject) is unclassified and stays private (fail closed); words naming the journal only ever make a call private.
  The stored rows are never changed — every call keeps its full grading history for the owner's tools. The method
  and its history ride on `/api/predictions`, `/api/calibration`, `/api/ledger_export` and `/api/calls` (`method`).
  Owner rulings 2026-11-06: mood, felt-sense and self-report calls (a public morning note included), unnamed
  logging-gap calls, symptom-logging requests and every part of a bet with a private side stay private; a new bet and
  a new free-text observation wait for review. The review is REVIEW-ONLY and rides the monthly `fullreview-full`
  clock (moved from the retired weekly `fullreview-delta`, owner ruling 2026-11-13) (`docs/OPERATING_CALENDAR.md`); that clock was retired at rest
  2026-12-13 (#6654), so the review now runs on request and an unreviewed call stays private: `scripts/prediction_publication_registry.py review` writes a PROPOSED manifest
  to a private file outside the repo and approves nothing; approval is the owner's `approve` registry edit, by PR.
  Classification follows the actual source and content, not keywords alone (same day): training fatigue and RPE are
  public when the call is graded on physiology or training data; fatigue he rates or reports is a self-report; calls
  about personal cognition are private by default. A word the source does not explain holds a call for review.

## Scope note: the PII guard vs the repo itself

`deploy/pii_surface_guard.py` scans the **published site surface (`site/`) only** — it
has never scanned the repo tree. **The repo is PUBLIC** (deliberately, since the
2026-07-20 flip — [[project_repo_visibility]]), so repo visibility is **not** a privacy
control at all: anything tracked in the tree is world-readable by design. The real
controls for owner-private material are:

- **Relocation out of the tree.** Owner-private coaching material (Tier-2 owner
  biometrics/training calibration) lives at the S3 owner prefix
  `s3://matthew-life-platform/config/coaching/` (delete-protected `config/` prefix,
  owner credentials only) — relocated 2026-08-23 (#3043, DIL-001); see
  `docs/coaching/README.md` for the file list. What remains in `docs/coaching/` is
  deliberately public.
  The exercise library's N=1 half (#5769) lives there too: the private S3 object `config/coaching/exercise_library.private.json` — best set per 10-lb bodyweight band, coded tag counts from his Hevy exercise notes (never note text), equipment availability learned from swap notes, and every gate's private row including bodyweight threshold values. **Owner-only, no repo copy, no public projection**; the public half is `config/exercise_library.json`, which carries no bodyweight, load, body-composition number or note text (`tests/test_exercise_library_5769.py` scans it). Written only by `deploy/write_exercise_library_overlay.py --apply` (dry-run default, counts-only output); read fail-closed by `training.exercise_library.load_private_overlay`; gate completeness checked by `scripts/check_library_gates_private.py`, which prints ids and field names, never values. The gym is named nowhere — location id `home_gym` only.
- **The structural marker guard.** `tests/test_no_private_markers_3043.py` fails CI if
  any tracked file declares itself PRIVATE — the in-band marker in a public tree is
  itself the defect.
- **The live-visibility fact gate.** `scripts/check_doc_facts.py` verifies this doc's
  repo-visibility claims against the LIVE GitHub API (not a hardcoded truth — the
  pre-#3043 gate hardcoded "PRIVATE" and would have redded the honest correction).

Historical exposure of the five relocated files (world-readable 2026-05→2026-07-13 and
2026-07-20→2026-08-23) is accepted as history: a git-history rewrite was priced out
(1,454 retained GitHub pull refs keep the content reachable regardless) — dated risk
acceptance in `docs/reviews/DILIGENCE_2026-08-23_RESPONSE.md` (DIL-001). The
containment is forward-looking.
