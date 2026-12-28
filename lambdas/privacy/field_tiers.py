"""lambdas/privacy/field_tiers.py — per-field privacy tier, as structure (#2803, #3045).

WHY THIS EXISTS
---------------
A field's privacy tier was **prose**. `docs/SCHEMA.md` ruled `vascular_age`,
`metabolic_age` and `afib_result` **Tier-2 owner-only** — "never on a public surface and
never quoted into an AI narrative context" — and that ruling lived in exactly three
un-linked places: the SCHEMA paragraph, two comments in `withings_lambda.py`, and a
`TIER2_STRIP_FIELDS` literal inside `mcp/tools_data.py`. Nothing failed the build when a
consumer started reading one.

That is not hypothetical. #2782 swept the consumers of the new BodyScan fields and
concluded "all current consumers are field-selective"; #2809 measured it and the claim was
FALSE — `mcp/tools_data.py`'s generic row dumpers had been handing whole withings rows,
Tier-2 trio included, into Claude conversation context. The sweep enumerated
site_api_body/rollups/ai_context and `mcp/tools_health.py` and missed `tools_data.py`
entirely. ADR-154 concedes nothing leaked "only because prior sessions happened to build
them that way", and institutes a manual checklist.

A checklist is the thing that already failed. So the tier becomes a structural fact here,
and `tests/privacy_tier_wiring.py` derives the consumer set from the tree rather than from
a memory of who reads what — the "guard the SET, not the instance" rule, applied to the
class whose blast radius is public exposure of medical data.

THE #3045 EXPANSION (ADR-155, 2026-08-23)
-----------------------------------------
The 2026-08-23 external diligence review (DIL-008/DIL-011) found the registry held 3
fields while `docs/DATA_GOVERNANCE.md` named a whole Tier-2 catalogue in prose — every
other Tier-2 field was TIER_PUBLIC-by-omission, and `/api/vitals` + `/api/labs` were
serving HRV, RHR, recovery, weight and the named lab panel with no recorded decision.
ADR-155 records the owner's consent call: **the full currently-served public surface is
deliberately published**, and publication becomes an explicit `TIER_OWNER_PUBLISHED`
stamp here — never an omission. Every remaining DATA_GOVERNANCE Tier-2 row is ported
below, field-level where the row is a set of DDB fields, source-level where the row is a
whole partition. `tests/test_data_governance_tier_guard_3045.py` keeps the prose table
and this registry from ever disagreeing again.

WHAT THIS IS NOT
----------------
Not a scrubber and not a runtime gate. It is the *declaration*; enforcement lives in the
wiring test (build-time) and in each consumer's own field discipline (`_strip_tier2` in
`mcp/tools_data.py`, which now derives its strip set from here rather than restating it).
One copy of the ruling, many readers.
"""

from __future__ import annotations

# ── Tiers ─────────────────────────────────────────────────────────────────────
# 0  public           — may appear on averagejoematt.com and in AI narrative context
# 1  internal         — not published, but safe inside owner-facing tooling and AI context
# 2  owner-only       — NEVER a public surface, NEVER quoted into an AI narrative context.
#                       The owner's own MCP surface may return it *field-selectively*; a
#                       "dump the row" path must strip it (the #2809 distinction).
# 3  owner-published  — WAS Tier-2 by nature (raw personal health data), deliberately
#                       published by recorded owner consent (ADR-155). Visibility is
#                       equivalent to TIER_PUBLIC; the tier exists so that publication of
#                       a Tier-2-class field is always an explicit, dated stamp — never a
#                       default and never an omission. Numerically ABOVE TIER_OWNER_ONLY
#                       on purpose: a naive `tier >= TIER_OWNER_ONLY` restriction check
#                       fails CLOSED (over-strips) rather than leaking; the one sanctioned
#                       publication predicate is `is_publishable()` / `strip_map()` below.
TIER_PUBLIC = 0
TIER_INTERNAL = 1
TIER_OWNER_ONLY = 2
TIER_OWNER_PUBLISHED = 3

VALID_TIERS = frozenset({TIER_PUBLIC, TIER_INTERNAL, TIER_OWNER_ONLY, TIER_OWNER_PUBLISHED})

# The ADR that carries the consent record for every TIER_OWNER_PUBLISHED stamp in this
# file. A stamp without a consent record is not a decision — the guard test asserts this
# constant so the reference cannot rot silently.
OWNER_CONSENT_ADR = "ADR-155"
OWNER_CONSENT_DATE = "2026-08-23"

# ── The field registry ────────────────────────────────────────────────────────
# Keyed by the DDB partition `source`, then field name. ONLY non-default tiers are
# listed: an unlisted field is TIER_PUBLIC by omission, which is the honest default for
# this platform (it publishes almost everything on purpose). Adding a Tier-2 field here
# is what arms the build-time gate for it — see tests/privacy_tier_wiring.py.
#
# Provenance for the withings trio: docs/SCHEMA.md "Privacy tiers (PhenoAge posture)",
# ruled in #2782, corrected in #2809. The PhenoAge posture (ADR: age NEVER returned) is
# the same reasoning one layer up — an age-class derived number is identifying in a way
# the underlying measurement is not.
#
# Provenance for everything else: docs/DATA_GOVERNANCE.md "Tier 2 — Owner-only", ported
# row-by-row per #3045 (DIL-011). OWNER_PUBLISHED stamps carry the ADR-155 consent
# (verified served on the public surface 2026-08-23); OWNER_ONLY stamps are fields the
# public surface verifiably does NOT serve today.
FIELD_TIERS: dict[str, dict[str, int]] = {
    "withings": {
        # ── the #2782/#2809 trio (docs/SCHEMA.md ruling — unchanged) ──
        "vascular_age": TIER_OWNER_ONLY,  # age-class, #2782
        "metabolic_age": TIER_OWNER_ONLY,  # age-class, same posture
        "afib_result": TIER_OWNER_ONLY,  # event-class medical result (ECG screening)
        # #4642 capture-all: weigh-in attribution (device / ambiguous / manual) — owner-only until tiered
        "measurement_attrib": TIER_OWNER_ONLY,
        "measurement_group_attribs": TIER_OWNER_ONLY,
        # ── ADR-155 owner-published: served today on /api/vitals + the nutrition
        #    surface (weight + deltas + trends; lean mass drives the public protein
        #    floor in site_api_nutrition) ──
        "weight_kg": TIER_OWNER_PUBLISHED,
        "weight_lbs": TIER_OWNER_PUBLISHED,
        "fat_free_mass_kg": TIER_OWNER_PUBLISHED,
        "fat_free_mass_lbs": TIER_OWNER_PUBLISHED,
        # ── owner-only: written by withings_lambda (BodyScan 2, #2782), verifiably
        #    absent from every public payload as of 2026-08-23. DATA_GOVERNANCE rows:
        #    "Raw biometrics: heart rate" and "Body composition … body fat %". ──
        "heart_pulse": TIER_OWNER_ONLY,
        "fat_ratio_pct": TIER_OWNER_ONLY,
        "fat_mass_kg": TIER_OWNER_ONLY,
        "fat_mass_lbs": TIER_OWNER_ONLY,
        "muscle_mass_kg": TIER_OWNER_ONLY,
        "muscle_mass_lbs": TIER_OWNER_ONLY,
        "bone_mass_kg": TIER_OWNER_ONLY,
        "bone_mass_lbs": TIER_OWNER_ONLY,
        "hydration_kg": TIER_OWNER_ONLY,
        "visceral_fat_index": TIER_OWNER_ONLY,
        "extracellular_water_kg": TIER_OWNER_ONLY,
        "intracellular_water_kg": TIER_OWNER_ONLY,
        "pulse_wave_velocity_mps": TIER_OWNER_ONLY,
        "qrs_interval_ms": TIER_OWNER_ONLY,
        "pr_interval_ms": TIER_OWNER_ONLY,
        "qt_interval_ms": TIER_OWNER_ONLY,
        "eda_feet": TIER_OWNER_ONLY,
        "eda_left_foot": TIER_OWNER_ONLY,
        "eda_right_foot": TIER_OWNER_ONLY,
        "temperature_c": TIER_OWNER_ONLY,
        "body_temperature_c": TIER_OWNER_ONLY,
        "skin_temperature_c": TIER_OWNER_ONLY,
        "bmr_kcal": TIER_OWNER_ONLY,
        "height_m": TIER_OWNER_ONLY,
    },
    "whoop": {
        # ── ADR-155 owner-published: the /api/vitals set + the sleep-stage trio
        #    /api/sleep_detail serves today ──
        "recovery_score": TIER_OWNER_PUBLISHED,
        "hrv": TIER_OWNER_PUBLISHED,
        "resting_heart_rate": TIER_OWNER_PUBLISHED,
        "sleep_duration_hours": TIER_OWNER_PUBLISHED,
        "rem_sleep_hours": TIER_OWNER_PUBLISHED,
        "slow_wave_sleep_hours": TIER_OWNER_PUBLISHED,
        "light_sleep_hours": TIER_OWNER_PUBLISHED,
        # ── owner-only: raw biometrics the public surface does not serve ──
        "spo2_percentage": TIER_OWNER_ONLY,
        "skin_temp_celsius": TIER_OWNER_ONLY,
        "time_awake_hours": TIER_OWNER_ONLY,
        "sleep_consistency_percentage": TIER_OWNER_ONLY,
    },
    # #4970 (ADR-154 step 3, declared BEFORE the first watch reading is merged): the
    # Apple Watch's daily fields in the apple_health partition. Whoop's twins set the
    # posture — its SpO2 and skin temperature are owner-only, so the watch's are too, and
    # breathing disturbances (the sleep-apnea screen) is diagnostic-class like afib_result.
    # The watch's HRV / resting / walking HR, respiratory rate and cardio recovery are
    # INTERNAL: safe in AI context, not published — Whoop's HRV/RHR publication consent
    # (ADR-155) does not extend to a second instrument; #4980 owns any publication ruling.
    # Activity, daylight, audio, VO2 max and physical effort stay TIER_PUBLIC by omission
    # (behavioural / fitness numbers the site already publishes in kind).
    # Heart-RHYTHM data (AFib burden, ECG, notifications, medications) is #4972's lane.
    "apple_health": {
        "spo2_pct_apple": TIER_OWNER_ONLY,
        "wrist_temp_sleep_c_apple": TIER_OWNER_ONLY,
        "breathing_disturbances_apple": TIER_OWNER_ONLY,
        "hrv_sdnn_apple": TIER_INTERNAL,
        "resting_heart_rate_apple": TIER_INTERNAL,
        "walking_heart_rate_avg": TIER_INTERNAL,
        "respiratory_rate_apple": TIER_INTERNAL,
        "cardio_recovery_bpm_apple": TIER_INTERNAL,
        "walking_steadiness_pct": TIER_INTERNAL,
        "watch_last_reading_epoch_apple": TIER_INTERNAL,
        # ── #4971: the Apple Watch's own night (ingestion/health_auto_export_sleep.py
        #    APPLE_SLEEP_FIELDS). Owner-only like Whoop's unpublished sleep fields
        #    (time_awake_hours): raw biometrics no public surface serves, declared before
        #    the first watch night lands (ADR-154 step 3). Publication is a new ADR-155 stamp. ──
        "sleep_total_hours_apple": TIER_OWNER_ONLY,
        "sleep_in_bed_hours_apple": TIER_OWNER_ONLY,
        "sleep_core_min_apple": TIER_OWNER_ONLY,
        "sleep_deep_min_apple": TIER_OWNER_ONLY,
        "sleep_rem_min_apple": TIER_OWNER_ONLY,
        "sleep_awake_min_apple": TIER_OWNER_ONLY,
        "sleep_unspecified_min_apple": TIER_OWNER_ONLY,
        "sleep_start_apple": TIER_OWNER_ONLY,
        "sleep_end_apple": TIER_OWNER_ONLY,
        "sleep_in_bed_start_apple": TIER_OWNER_ONLY,
        "sleep_in_bed_end_apple": TIER_OWNER_ONLY,
        "sleep_source_apple": TIER_OWNER_ONLY,
        "sleep_record_kind_apple": TIER_OWNER_ONLY,
        "_rd_sleep_apple": TIER_OWNER_ONLY,
        # ── #5187: the timed protein entries HAE delivers intraday (ingestion/health_auto_export_protein.py).
        #    Owner-only like every nutrition detail (the nutrition-flags rule): per-entry food timing is never served publicly. ──
        "_rd_protein_hae": TIER_OWNER_ONLY,
        # ── #4973: every Apple workout, one summary per HAE workout id (ingestion/health_auto_export_workouts.py).
        #    Owner-only: per-workout heart-rate series summaries, device names and times; the route is never stored here. ──
        "apple_workouts": TIER_OWNER_ONLY,
    },
    # ADR-097 reading keyspace (BOOK#/READING# pks — a pseudo-source, see SOURCE_TIERS
    # note). The two named private fields from DATA_GOVERNANCE's reading row that exist
    # as literal item attributes; the rest of the row (RECALL# records, calibration
    # internals) is partition-shaped and carried by SOURCE_TIERS["reading"]. Enforcement
    # point: `reading_visibility.project_public` (server-side, spec §10).
    # #6664 (owner decision 2026-12-13, "keep sensitive source metadata private"): the chronicle generation's provenance
    # (source fingerprint + per-section digests + export watermarks, model ids, prompt hashes, quality findings) and the
    # whole prior edition a regeneration keeps (`PRIOR_EDITION#` records). INTERNAL: owner tooling may read them; no
    # public route, publisher or email does (content.chronicle_preservation; tests/test_chronicle_original_preservation_6664.py).
    "chronicle": {
        "generation_provenance_json": TIER_INTERNAL,
        "preserved_item": TIER_INTERNAL,
        # owner decision 2026-12-14 (evidence packs): the writer's input itself, kept once per (week, input) in an
        # `EVIDENCE#` record, and the row's pointer to it. Same rule: owner tooling only.
        "evidence_json": TIER_INTERNAL,
        "evidence_ref": TIER_INTERNAL,
    },
    "reading": {
        "retentionScore": TIER_OWNER_ONLY,
        "moodSnapshot": TIER_OWNER_ONLY,
    },
    # #4972 (owner ruling (c), 2026-10-17: heart-rhythm data is owner-only): the
    # heart-rhythm event channel's `RHYTHM#` rows inside the clinical partition. The
    # partition itself is TIER_INTERNAL (ADR-155 amendment — coach context admitted); these
    # fields are STRICTER, owner-only, so no AI narrative context and no public surface may
    # carry them, and every row dumper strips them (`strip_map`). Declared before the first
    # row exists (ADR-154's ordering). `tests/test_rhythm_channel_privacy_4972.py` holds
    # this set equal to `health.rhythm_channel.CHANNEL_FIELDS`.
    "clinical": {
        f: TIER_OWNER_ONLY
        for f in (
            "rhythm_ecg_classification",
            "rhythm_ecg_avg_hr_bpm",
            "rhythm_ecg_sample_start",
            "rhythm_ecg_device",
            "cross_device_same_day",
            "rhythm_notification_kind",
            "rhythm_notification_kind_inferred",
            "rhythm_notification_at",
            "rhythm_notification_bpm",
            "rhythm_notification_threshold_bpm",
            "rhythm_notification_device",
            "rhythm_med_name",
            "rhythm_med_dose_text",
            "rhythm_med_at",
            "rhythm_med_status",
        )
    },
    # #6670 (owner ruling 2026-12-14): the night-level fields from the fuller Eight Sleep
    # trends response start owner-only — off every public surface and out of AI narrative
    # context — until the owner rules per surface (ADR-118 retired the temperature surfaces;
    # bringing any back is a per-surface call). The pre-existing Eight Sleep fields keep
    # their tier (public by omission).
    "eightsleep": {
        f: TIER_OWNER_ONLY
        for f in (
            "snore_minutes",
            "heavy_snore_minutes",
            "snore_pct",
            "heavy_snore_pct",
            "vendor_waso_minutes",
            "wakeup_count",
            "sleep_debt_minutes",
            "sleep_debt_baseline_hours",
            "sleep_debt_calibrating",
            "vendor_sleep_quality_score",
            "vendor_sleep_routine_score",
            "latency_out_min",
            "vendor_session_count",
            "device_id",
            "awake_before_sleep_min",
            "awake_after_sleep_min",
            "out_of_bed_min",
            "short_awake_count",
            "bed_temp_c_avg",
            "bed_temp_c_min",
            "bed_temp_c_max",
            "room_temp_c_avg",
            "room_temp_c_min",
            "room_temp_c_max",
            "hr_min_5m",
            "rmssd_median",
        )
    },
}

# ── The source registry (partition-level tiers, #3045) ────────────────────────
# Some DATA_GOVERNANCE Tier-2 rows are not field sets but WHOLE partitions (journal full
# text, GPS traces, the private-intake ledger). Those are declared here, keyed by the DDB
# `source` segment (`USER#matthew#SOURCE#{source}`), plus three documented pseudo-sources:
#
#   * "cgm_readings" — the S3 raw reading stream (`raw/matthew/cgm_readings/…`), the
#     reading-level granularity DATA_GOVERNANCE's CGM row means. The DDB apple_health
#     daily aggregates it feeds (avg / time-in-range) are the served Tier-0 aggregate
#     surface by DATA_GOVERNANCE's own Tier-0 definition.
#   * "reading" — the ADR-097 BOOK#/READING# keyspace (not a SOURCE# partition).
#   * "labs" — the lab-results store served to `/api/labs` via the clinical.json
#     projection (also a queryable DDB partition).
#
# SEMANTICS — a SOURCE_TIERS entry declares the tier of the RAW ROW:
#   * TIER_OWNER_ONLY: the granular record is owner-only. Public surfaces may serve only
#     deliberate, gated PROJECTIONS of it (the Tier-0 aggregate path: rolled-up scores,
#     curated posts through the diary consent gates, privacy-flag-filtered meal views).
#     The row itself must never be serialized onto a public payload.
#   * TIER_OWNER_PUBLISHED: the source's content is deliberately published essentially
#     in full, by the ADR-155 consent (named structural carve-outs stay owner-only —
#     e.g. `_strip_genetic_biomarkers` on /api/labs, guarded absolute by
#     tests/test_public_genetic_privacy_absolute.py).
#
# ENFORCEMENT REACH (stated honestly): field-level tiers are enforced by the #2803
# wiring scan + `strip_map()`. Source-level tiers are a DECLARATION reconciled against
# DATA_GOVERNANCE by tests/test_data_governance_tier_guard_3045.py; their runtime
# enforcement lives in the named per-source gates (phase_taxonomy's NEVER-public class
# for private_intake, reading_visibility.project_public, the diary consent gates, the
# genetic strip) — not yet in a generic row-level scrubber.
SOURCE_TIERS: dict[str, int] = {
    # ── ADR-155 owner-published (verified served 2026-08-23) ──
    "labs": TIER_OWNER_PUBLISHED,  # /api/labs: full named-biomarker panel (value/unit/range/flag); genetic entries structurally stripped
    "dexa": TIER_OWNER_PUBLISHED,  # /api/* physical surface serves the full scan summary (owner decision 2026-06-06, now recorded)
    # #3719: tape measurements (waist, chest, arms, thighs) were already being served
    # publicly with NO tier declared and no consent stamp — publication by omission, which
    # is the one thing this registry exists to make impossible. The owner's ruling
    # (2026-09-13) is to KEEP publishing them, so the fix is the stamp, not a retraction.
    "measurements": TIER_OWNER_PUBLISHED,  # tape measurements served on the physical surface (owner consent 2026-09-13, ADR-155)
    # ── owner-only partitions (DATA_GOVERNANCE Tier-2 rows, ported per #3045) ──
    "genome": TIER_OWNER_ONLY,  # variants/identifiers (#1943); served risk projection is the gated non-variant surface
    "notion": TIER_OWNER_ONLY,  # journal entries, full text; publication only via the diary consent/publish gates
    "state_of_mind": TIER_OWNER_ONLY,  # mood / state-of-mind entries
    "macrofactor": TIER_OWNER_ONLY,  # nutrition logs (every meal, every calorie); public meal views pass the privacy flags + #5112's approved-name list (privacy.food_names)
    "strava": TIER_OWNER_ONLY,  # activity GPS traces (location is never public — DATA_GOVERNANCE PII definition)
    "hevy": TIER_OWNER_ONLY,  # workout details; public training surfaces serve aggregates (muscle volume, PRs)
    "sick_days": TIER_OWNER_ONLY,  # sick-day records
    # Aggregate carve-out (owner ruling 2026-09-27, #4244/#4333): per-nutrient supplement TOTALS are public on
    # /api/nutrition_overview via health.nutrient_intake; the rows themselves stay owner-only.
    "supplements": TIER_OWNER_ONLY,  # supplement LOGS (the public protocols page is curated content, not this partition)
    "reading": TIER_OWNER_ONLY,  # ADR-097 retention/recall keyspace; public shelf is reading_visibility.project_public
    "private_intake": TIER_OWNER_ONLY,  # #1405 — phase_taxonomy: NEVER public-served; MCP-only
    "flourishing": TIER_OWNER_ONLY,  # #1403 — raw daily PERMA row; only the Tier-0 aggregate pillar tier surfaces
    "felt_probe": TIER_OWNER_ONLY,  # #1409 — raw taps; only the deterministic calibration aggregate is served
    "cgm_readings": TIER_OWNER_ONLY,  # S3 raw glucose reading stream (reading-level); DDB daily aggregates are the served surface
    # #3757: progress photos. Declared BEFORE the first object exists — the whole point of
    # the row is that there is no window in which a photo is stored under no tier. There is
    # no public projection of this source and no aggregate carve-out: unlike hevy or
    # macrofactor, nothing derived from a progress photo is served publicly either.
    # #4036: owner dismissals of derived pain flags — the site, the date, and his VERBATIM
    # words about his own body. Declared before the first record exists (ADR-154's ordering,
    # the same posture as progress_photos). No public projection and no aggregate carve-out:
    # the only readers are the owner-facing planning surfaces.
    "training_constraints": TIER_OWNER_ONLY,
    # Mobility sessions and profile (owner direction 2026-12-28: private). What he planned, what he actually held, and
    # which poses he cannot do or avoids. Declared before the first row exists. No public projection, no carve-out.
    "mobility": TIER_OWNER_ONLY,
    # #4063: the named-human contact path's episode state — WHEN the owner went quiet and
    # whether/when a third party was told. Identity-free, but a disengagement record is a
    # behavioural fact about him. Declared before the first row exists (ADR-154 ordering).
    "named_human_contact": TIER_OWNER_ONLY,
    # #5121: the relapse early-warning flag — which lapse signals are active together and since when. A sensitive
    # mind state, so owner-only with no public projection; readers are the response owner's Telegram ping
    # (coach.coach_event_triggers) and the mind coach's own thread (coach.coach_domain_facts). Declared before the
    # first row exists (ADR-154's ordering).
    "early_warning_flag": TIER_OWNER_ONLY,
    # #4978: the early-illness / overload triad flag — which of resting heart rate, skin temperature and respiratory
    # rate rose above his own baseline on a night, by how much, and whether two together raised it. Raw-biometric
    # deviations (skin temperature is owner-only at the field level), so owner-only with no public projection; the one
    # reader is the Performance coach's own Telegram thread (coach.coach_domain_facts). Declared before the first row
    # exists (ADR-154's ordering).
    "illness_triad_flag": TIER_OWNER_ONLY,
    "progress_photos": TIER_OWNER_ONLY,  # body photos (S3 raw/matthew/progress_photos/ + the DDB index); no public projection, ever
    # #3759: the weekly coach-vision observation DERIVED from those photos — a sentence about
    # his body and a body-fat band that is an estimate, not a measurement. Takes the tier of
    # its input: no public projection, no aggregate carve-out, no thumbnail. Declared before
    # the first row exists (ADR-154's ordering). Readers are the owner's MCP tool and his own
    # Telegram coach thread; `tests/test_coach_vision_isolation_3759.py` holds that set.
    "coach_vision": TIER_OWNER_ONLY,
    # #5073: the weekly May tracker — his loss rate against the owner-only band and target date, the
    # projected weight there, waist, steps, anchor strength and the triggers with their levers. The
    # target date and the band are owner-only by ruling (no May countdown on any published surface),
    # so the row takes that tier whole. Declared before the first row exists (ADR-154's ordering).
    # Readers: the owner's MCP tool `get_may_tracker` and the coach-context assembly (#5071).
    "may_tracker": TIER_OWNER_ONLY,
    # #6484: the Sunday-morning check-in (WEEK#<sunday>) and his yes/no answer (DECISION#<sunday>) — the pace against the
    # owner-only band, the habits, the strength and recovery reads, and the levers proposed to him. Owner-only by the
    # design approval of 2026-11-30 (never published), so the row takes that tier whole. Declared before the first row
    # exists (ADR-154's ordering). Readers: the owner's MCP tool `manage_weekly_checkin` and the coach-context assembly.
    "weekly_checkin": TIER_OWNER_ONLY,
    # #5078: the fitness test battery (BATTERY#<date>) — his walk and bike distances, hang time and pull-up
    # assistance, trended toward the owner-only May target. Feeds the May tracker, so it takes that tier.
    # Declared before the first row exists (ADR-154's ordering). Readers: get_exercise_notes
    # action='fitness_tests', the May tracker and the coach packet (all owner channels).
    "fitness_tests": TIER_OWNER_ONLY,
    # #5096: the weekly calorie titration decision (WEEK#<monday>) — the week's target, the step and its inputs
    # (his loss rate against the owner-only band, the steps mean, his bodyweight). The band is owner-only by ruling,
    # so the row takes that tier whole. Declared before the first row exists (ADR-154's ordering). Readers: the
    # calorie resolver (`health.calorie_target`, which states only the kcal), the owner's nutrition-review email
    # and the calibration sweep's dead-man (owner Telegram).
    "nutrition_titration": TIER_OWNER_ONLY,
    # #5106: the evening check-in (hunger, stress, cravings, one word) and its weekly read against intake. Behavioural
    # self-report about him, so owner-only with no public projection; the weekly read is stored APART from the public
    # weekly_correlations record for exactly that reason. Declared before the first row exists (ADR-154's ordering).
    # Carve-out (owner ruling 2026-10-23, #5125 R5): the weekly partner letter — ONE SSM-resolved recipient, never a
    # public surface, never the model's prompt — reads a coarse projection (answered-evenings count + a
    # low/moderate/high band per rating) through `health.checkin_partner_view`; the rows themselves stay owner-only.
    # #5129 (no carve-out, an owner-surface read): the character sheet reads `stress` into Mind's stress_management,
    # which `health.character_privacy` holds OUT of the published pillar score and never names as a driver.
    # #5123 (no carve-out, an owner-surface read): `health.mood_read.owner_read` reads stress/hunger/cravings (never the
    # word) as the mood read's fallback for the owner's Telegram mind thread only; the published coach brief is journal-only.
    # #5126 (no carve-out, the same owner thread): `_mind_pack` adds the last seven evenings' ratings (never the word).
    # #5121 (no carve-out): `health.early_warning` reads row PRESENCE only for the owner-only early-warning flag.
    "evening_checkin": TIER_OWNER_ONLY,
    "checkin_intake_pairs": TIER_OWNER_ONLY,
    # #4078: chat writes queued for approval. A queued row carries the target write tool's exact
    # arguments — journal-grade text, a pain-site statement, a meal — so it takes the highest tier
    # of anything it can hold. Declared before the first row exists (ADR-154's ordering). MCP-only.
    "pending_writes": TIER_OWNER_ONLY,
    # #6158: the recommendation record — a coach's exact advice to him, the evidence it used, HIS answer in his
    # words, the follow-up he agreed and the outcome. Private coaching, so owner-only with no public projection and
    # no aggregate carve-out. Declared before the first row exists (ADR-154's ordering). Readers: the owner's MCP
    # tool `manage_coach_recommendation` and the coach-context pilot (his Telegram coach thread, the coach session
    # packet); `tests/test_recommendation_record_6158.py` holds that no public-pipeline module can reach it.
    "coach_recommendations": TIER_OWNER_ONLY,
    # #6208: the research findings store — the questions he is researching, the sources he read, how far they apply
    # to him, their risk tier (supplements, medication), his decisions in his words and his personal results. Private,
    # so owner-only with no public projection and no aggregate carve-out. Declared before the first row exists
    # (ADR-154's ordering). Reader and writer: the owner's MCP tool `manage_research_finding` only; no coach prompt,
    # page or email reads it — `tests/test_research_findings_6208.py` holds the publication boundary.
    # #6292: the same partition also holds his working hypotheses about himself (PERSONAL_HYPOTHESIS#, a second record
    # kind, `research/hypotheses.py`) — interpretations he reviews, confirms, corrects or rejects. Same tier, no new
    # source: reader and writer `manage_personal_hypothesis` only (writes queue-only); `tests/test_personal_hypotheses_6292.py`.
    "research_findings": TIER_OWNER_ONLY,
    # ── internal: never published, but inside owner-facing tooling and AI context ──
    # ADR-155 amendment (2026-10-12, owner ruling): the owner clinical record
    # (`scripts/load_clinical_record.py`, data kept off-repo) may enter the AI coaches'
    # context — `health.clinical_facts` renders it, with a non-disclosure instruction for
    # any coach whose output can reach a public page. No public projection of any kind.
    "clinical": TIER_INTERNAL,
}


def tier_of(source: str, field: str) -> int:
    """The declared tier for one field, defaulting to TIER_PUBLIC when unlisted."""
    return FIELD_TIERS.get(source, {}).get(field, TIER_PUBLIC)


def source_tier_of(source: str) -> int:
    """The declared partition-level tier for one source (TIER_PUBLIC when unlisted)."""
    return SOURCE_TIERS.get(source, TIER_PUBLIC)


def is_publishable(tier: int) -> bool:
    """The ONE publication predicate: may a value at `tier` appear on a public surface?

    True only for TIER_PUBLIC and TIER_OWNER_PUBLISHED — the second by explicit ADR-155
    consent, never by omission. Everything else (internal, owner-only, and any future
    tier this module does not know) is NOT publishable: unknown reads as restricted, so
    the predicate fails closed.
    """
    return tier in (TIER_PUBLIC, TIER_OWNER_PUBLISHED)


def fields_at_tier(tier: int, source: str | None = None) -> frozenset[str]:
    """Every field declared at `tier`, optionally narrowed to one source.

    Returns a flat set of field NAMES — callers that need the source split should read
    `FIELD_TIERS` directly. Used by the wiring test to build its scan vocabulary and by
    `mcp/tools_data.py` to build its strip set, so neither restates the ruling.
    """
    sources = [source] if source is not None else list(FIELD_TIERS)
    out: set[str] = set()
    for s in sources:
        out.update(f for f, t in FIELD_TIERS.get(s, {}).items() if t == tier)
    return frozenset(out)


def strip_map(tier: int = TIER_OWNER_ONLY) -> dict[str, frozenset[str]]:
    """`{source: {fields restricted at-or-above `tier`}}` — the shape a row-stripper wants.

    `mcp/tools_data.py`'s `TIER2_STRIP_FIELDS` is this, so the strip set cannot drift
    from the ruling the way it did before #2803: there was a literal there and a
    paragraph in SCHEMA.md, and nothing compared them.

    TIER_OWNER_PUBLISHED is NEVER in a strip set (#3045): those fields are deliberately
    published (ADR-155), so stripping them from the owner's own row dumps would be
    stricter than the public site — the numeric value sits above TIER_OWNER_ONLY only so
    that naive threshold checks fail closed, and this function is where the publication
    semantics are applied.
    """
    return {
        source: frozenset(f for f, t in fields.items() if t >= tier and t != TIER_OWNER_PUBLISHED)
        for source, fields in FIELD_TIERS.items()
        if any(t >= tier and t != TIER_OWNER_PUBLISHED for t in fields.values())
    }
