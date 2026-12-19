# module-size-exception: canonical per-source data-facet registry (#392/#498), not logic
# — SOURCE_REGISTRY is a dict of per-source facet rows plus their thin derivation helpers.
# Growth is linear in the number of SOURCES (~20 today, each ~10-25 facet lines +
# rationale comments), not in feature complexity, and #1256/DIL-028 just added one more
# machine-readable facet (`filename_legacy`) across five existing rows — exactly the shape
# this file is FOR. Splitting it (e.g. one file per source) would create a second place to
# look up a source's facets and reintroduce the exact enumeration drift #392/#2003/X-10
# eliminated by centralizing here — every consumer listed below reads ONE dict. See
# docs/ENGINEERING_STANDARDS.md §2 (registry/dispatch-table exemption) and the module
# docstring immediately below for the full list of derived consumers.
"""source_registry.py — THE canonical data-source registry (#392, facets #498).

One place a source's identity, staleness threshold, behavioral-vs-infrastructure
classification, and (since #498) every other per-source facet live. Derived by:
  - lambdas/emails/freshness_checker_lambda.py  (StaleSourceCount → the
    slo-source-freshness alarm — `to_digest=True` in monitoring_stack.py per
    ADR-052, so it lands in the daily alert digest; the alarm that wakes
    someone for a dead pipeline is paging-pipeline-dead at ≥8)
  - lambdas/web/site_api_data.py                (/api/source_freshness — the
    public pipeline board)
  - mcp/tools_labs.py::tool_get_freshness_status (operator MCP view)
  - lambdas/operational/pipeline_health_check_lambda.py (active-API + best-effort
    sets — was two hand-rolled lists, X-10)
  - lambdas/operational/qa_smoke_lambda.py      (required/optional/paused QA tiers
    — was three hand-rolled lists, X-10)
  - lambdas/operational/data_reconciliation_lambda.py (expected-days-per-week —
    was a hand-rolled tuple list, X-10)
  - mcp/config.py::SOURCES                      (queryable partition ids)
  - scripts/v4_build_data_sources.py            (site/data/data_sources.json is
    GENERATED from here — it self-labeled "single source of truth" while being a
    stale March copy missing hevy, X-10)

The freshness trio used to hand-mirror this data under "KEEP IN SYNC" comments and
drifted: withings/strava were classified infrastructure everywhere, macrofactor
was behavioral publicly but infrastructure in the checker, and the MCP mirror
still carried the pre-triage food_delivery 90-day threshold. Result: a quiet
logging stretch held the paging alarm red for days — training the operator to
ignore the one alarm class that once hid a six-week outage. #498 extends the same
cure to the remaining enumerations; `tests/test_source_enumeration_drift.py` is
the linter that keeps any module from growing its own list again.

Classification rule:
  behavioral      — a record exists only when Matthew DOES something (weighs in,
                    exercises, lifts, logs food, measures, journals). Staleness
                    is a logging lapse: reported honestly on every surface,
                    never paged.
  infrastructure  — the pipe runs without his participation (worn device,
                    webhook, scheduled API pull). Staleness means something
                    broke: pages via StaleSourceCount.

The tie-breaker is the sync mechanics, not the vendor: Whoop is worn 24/7 so
its data flows passively (infra), while Withings only produces a record when he
steps on the scale and Strava only when he moves (behavioral, even though both
sync themselves once the behavior happens).

Raw-S3 reality (X-9): the raw/ zone is three-generation fractured — legacy
`raw/{source}/` (todoist, weather), live `raw/matthew/{source}/…` (most), and
flat UUID-keyed `raw/hevy/{id}.json`. Each source's `raw_layout` documents its
ACTUAL shape. Do NOT mass-move: raw/* is a delete-protected prefix (ADR-046),
and replay tooling should read the layout from here instead of guessing.

Ships inside every function bundle (deploy/build_bundle.py, #781) so the
MCP and site-api Lambdas resolve it; stacks that bundle lambdas/ get the same
file at /var/task, which shadows the layer copy harmlessly.
"""

import re
from datetime import date, timedelta
from typing import Any, Optional, cast

# #1677: the CLOSED platforms' entries + their `inbound_mode` value, kept in a sibling
# (one registry, spliced in below) — see source_registry_closed_social.py.
from ingestion.source_registry_closed_social import CLOSED_SOCIAL_PASTE_SOURCES, INBOUND_PASTE_ONLY  # noqa: F401

# #2806/#2807/#2808: the social/broadcast channel derivation, split into a cohesive
# sibling (module-size ceiling, #1665) — re-exported so every existing caller keeps
# importing it via `ingestion.source_registry` unchanged. See source_registry_social.py.
from ingestion.source_registry_social import social_channel_source_ids  # noqa: F401

# Default staleness threshold when a source has no override (hours). The
# checker may still override its own default via the STALE_HOURS env var.
DEFAULT_STALE_HOURS = 48


# Per-source fields:
#   label          public board label
#   checker_label  the name used in freshness emails / alert lines
#   desc           public board description
#   category       public board grouping (Wearables / Inputs / Manual logs)
#   behavioral     True = staleness is a logging lapse, never pages
#   stale_hours    override of DEFAULT_STALE_HOURS (None = default). On a source
#                  carrying `cadence_months` this value is COMPUTED, never typed.
#   cadence_months (#3669) the declared cadence of an EPISODIC source, in months rather
#                  than hours: a clinical panel drawn "every 6 months or so", not a daily
#                  pipe. It is THE number for such a source — `stale_hours` is derived
#                  from it by `_derive_cadence_stale_hours()` immediately after the
#                  registry literal (months × `DAYS_PER_CADENCE_MONTH` × 24), and
#                  `/api/status`'s manual due-date panel reads `due_months()` instead of
#                  restating a cadence in the serving layer. That restatement is the drift
#                  #3669 closes: `DUE_MONTHS = {"labs": 6, …}` sat in
#                  `web/site_api_status.py` while the registry every freshness, staleness
#                  and coach surface derives from had no `labs` row at all — so "is this
#                  source healthy?" had a different answer depending on who was asked.
#   paused         intentionally off — shown as "paused", never counted stale
#   monitored      False = MCP-visibility only; excluded from the checker and
#                  the public board (currently just notion)
#
# #498 facets (X-10 — the hand-rolled enumerations these replace are noted per helper):
#   freshness      False = on NO freshness surface (checker/board/MCP) — registry-
#                  resident for the other facets only (supplements, dropbox;
#                  weather joined the freshness surfaces proper in #470).
#                  Default True.
#   partition      False = no `USER#…#SOURCE#<key>` DDB partition (dropbox is a
#                  transport pipe; its tracker lives elsewhere). Default True.
#   active_api     scheduled API *pull* that must attempt at least daily — the
#                  silent-auth-rot / 44-day-outage class (pipeline_health_check).
#   probe_functions
#                  (#4643) the Lambda functions the daily boot probe
#                  (pipeline_health_check) invokes with {"healthcheck": true} for this
#                  source: ((function_name, display_name), …). Covers the source's own
#                  ingestion function AND any scheduled enrichment that rides on it
#                  (strava → activity-enrichment, notion → journal-enrichment, the open
#                  social channels → social-enrichment). A function named on several
#                  sources is probed once, under the first source in registry order.
#                  A `paused` source keeps its entry and is reported paused, never
#                  invoked. Was a hand-written PIPELINES literal that omitted the Hevy
#                  poller and every enrichment function while still listing the paused
#                  one. Read by health_probe_targets(); tests/test_health_probe_registry_4643.py
#                  holds it equal to the scheduled functions in cdk/stacks/ingestion_stack.py.
#   best_effort    known-brittle by an accepted upstream cause; evaluated + logged
#                  but excluded from UnhealthySourceCount (pipeline_health_check).
#   expected_days  expected record days per week for gap reconciliation
#                  (data_reconciliation); None = event-driven, gaps are behavior.
#                  #5527: 7 on a monitored, non-behavioral source ALSO enrolls it in
#                  the freshness checker's interior-gap scan (interior_gap_source_keys()).
#   qa_tier        'required' (missing yesterday = FAIL) | 'optional' (warn) |
#                  None (not checked). Paused sources render ⏸ regardless (qa_smoke).
#   method         how the data arrives — public catalogue text (data_sources.json).
#   metrics        what the source measures — public catalogue text.
#   posture        value-per-source verdict from the 2026-07 data-source health
#                  review: 'load-bearing' | 'portfolio' | 'paused' | 'archive'.
#   raw_layout     the ACTUAL raw-S3 shape: {prefix, scheme, filename[, filename_legacy]
#                  [, note]} where scheme is 'date-tree' ({prefix}/{YYYY}/{MM}/{filename}),
#                  'flat-uuid' ({prefix}/{id}.json), 'timestamped', or 'date-folder'
#                  ({prefix}/{YYYY-MM-DD}/{filename} — one folder per EVENT date holding
#                  N documents, #3669's labs); None = no raw archive.
#                  filename names the CURRENT leaf form — do NOT assume {DD}.json. Every
#                  current date-tree write is 'YYYY-MM-DD.json'; the 2026-05-17 SIMP-2
#                  migration (ADR-056) flipped the legacy 'DD.json' form to the full date
#                  IN-PLACE within the same date tree (#1256) for the 7 sources it moved onto
#                  the framework that day (weather migrated separately, 2026-03-09, straight
#                  to 'YYYY-MM-DD.json' — no legacy generation exists for it).
#   filename_legacy  (DIL-028/#3042, reverified 2026-08-24) present ONLY on sources with
#                  LIVE-confirmed frozen pre-migration objects still on disk under the SAME
#                  prefix: garmin, todoist, eightsleep, withings, strava. Deliberately NOT a
#                  {filename_legacy, cutover_date} pair — live evidence rules out a clean date
#                  threshold: garmin's 2026-05-05..05-16 records were re-fetched by the NEW
#                  framework on 2026-05-19 (a post-migration gap-fill) and landed as
#                  'YYYY-MM-DD.json' despite representing PRE-migration calendar dates, while
#                  garmin's 2026-05-01..05-03 (fetched by the OLD code, never touched since)
#                  remain 'DD.json' — the generation a historical date resolves to depends on
#                  WHEN it was (re)written, not what date it names. A hard cutover would
#                  silently mis-resolve exactly the backfilled dates it exists to protect
#                  (#2278's failure mode again: a plausible key that resolves to nothing).
#                  habitify was fully backfilled to the new filename by a 2026-05-30 sweep —
#                  zero legacy objects survive there, so it carries no `filename_legacy`.
#                  Read by `raw_date_key_candidates()`, which returns every generation a
#                  replay/backfill tool should try for a historical date, current-generation
#                  first. `raw_date_key()` itself is UNCHANGED — current-generation only.
#                  Read this facet — never construct a key from the prefix alone;
#                  `raw_date_key()` builds the per-day key for you. A source that fans out
#                  into several raw trees (apple_health's HAE datatypes) carries them as a
#                  `sub_layouts` sub-dict, each with its own prefix/scheme/filename
#                  (#2278 — a prose `note` is not something a reader can resolve).
#                  `sub_layouts` also covers a temporal PREDECESSOR generation that lives
#                  under a wholly different prefix, not just a different leaf (whoop/#3128:
#                  a pre-2026-05-17 per-metric-type split at raw/matthew/whoop/{cycle,sleep,
#                  recovery,workout}/, where `filename_legacy` — same prefix, different leaf
#                  — doesn't fit).
#   unmodeled_legacy  (#3128) a DATED, documented exclusion for a real generation found live
#                  but deliberately left unresolved (no `sub_layouts`/`filename_legacy`
#                  entry) because modeling it is real effort beyond the finding PR's scope.
#                  {dated, prefix, scheme, filename, note} — read by no production code path
#                  (there is nothing to resolve yet); it exists so a registry reader sees an
#                  honest, sized gap instead of silently inferring a source has no more
#                  history. The alternative to `unmodeled_legacy` is always to model instead
#                  — this facet is for the case that's out of scope, not a shortcut around one
#                  that isn't.
#   day_key_frame  (#3257) WHICH CALENDAR the source's `DATE#YYYY-MM-DD` sort key names.
#                  Absent = 'pacific', the platform default: `ingestion_framework.py`
#                  stamps `pacific_today()` (truth audit 2026-07-10), so a framework
#                  source's day key is a PACIFIC calendar day. TWO sources declare 'utc':
#                  apple_health, where TD-19 Phase 2 (2026-05-03,
#                  docs/audits/TD-19_DATE_PARTITION_AUDIT.md) made
#                  health_auto_export_lambda.parse_date_str convert the device's source-tz
#                  timestamp to UTC BEFORE extracting the day, deliberately, so HAE's
#                  many sub-streams share one partition frame; and whoop (#3913), where the
#                  day key is UTC even though the framework stamps the LABEL — `fetch_day`
#                  turns each Pacific label into a UTC WINDOW and files what comes back
#                  under that label, measured 2,249/2,249 straddling rows UTC-keyed (#3677).
#                  The second entry is the reason this is a FACET and not "the HAE
#                  exception": the frame follows the fetch, not the stamp, and the only way
#                  to know which is to measure the partition.
#                  WHY THIS IS A FACET AND NOT A CONSTANT IN EACH CONSUMER: a `DATE#` day
#                  is a DAY, not an instant, so any consumer that ages it must anchor it —
#                  and it must anchor it in the frame that NAMED it. Anchoring a Pacific
#                  day at UTC midnight puts the day's start 7h (PDT) / 8h (PST) before it
#                  began. That is exactly what `/api/source_freshness` did to 11 of its 12
#                  board sources: a record stamped with today's Pacific date was served to
#                  readers as **21.7 hours old**, in the same payload that said
#                  `pacific_today: 2026-08-27`. `freshness_checker_lambda` had the same
#                  defect and was fixed to a blanket Pacific anchor two days earlier
#                  (452929f17/#2817) — which left the two consumers of these keys
#                  disagreeing by 7h, and made apple_health wrong in the other direction.
#                  Read via `day_key_frame_for()` / `utc_day_key_source_ids()`; never
#                  hardcode the frame at a call site and never CLAMP the resulting age
#                  (#3232 ruled the storage key correct — the defect is presentation).
#   day_key_frame_consequence
#                  (#3677) REQUIRED on any source whose `day_key_frame` is not the
#                  platform default: what the non-default frame COSTS a reader, in
#                  sentences, at the site of the exemption. A frame label on its own is
#                  a neutral-looking fact — 'utc' does not tell anyone that the owner's
#                  evening lands on tomorrow's key — so #3666's guard requires the note
#                  and `tests/test_ingestion_day_key_derivation_3666.py` fails a UTC
#                  source that carries none. Read via `day_key_frame_consequence_for()`.
#                  It is a RULING record, not a TODO: a source that should be flipped
#                  gets flipped, and one that is deliberately kept explains the keep.
#   inbound_mode   (#1677) how a record can arrive AT ALL. Absent = a fetch of some kind
#                  exists. 'paste-only' = the closed platforms (X/Instagram/TikTok):
#                  no client, no secret, no token path in this repo — the owner pastes
#                  or nothing arrives. Read by paste_only_source_ids(); do NOT infer it
#                  from active_api:False, which only means "not yet polling".
#   social_channel True = an inbound social/broadcast channel, fetched or paste-only
#                  (#2806/#2807/#2808 — rationale in source_registry_social.py). Read by
#                  social_channel_source_ids().
#   provider_reconcile
#                  True = OPT-IN source-of-truth reconciliation (DI-2/TR-07): a
#                  daily job diffs the PROVIDER API against stored records and
#                  emits MissingActivityCount{Source=<key>} — the one check that
#                  sees a silent drop the DDB high-water mark hides. Only sources
#                  whose provider exposes a queryable record list AND that aren't
#                  rate-limit-degraded qualify; garmin is EXPLICITLY excluded
#                  (ADR-123). Default absent/False. Read by provider_reconcile_source_ids().
#   upstream_changes
#                  (#4638) what happens to the STORE when Matthew edits or deletes a
#                  record in the vendor's app. {edits, deletes, window_days, standing,
#                  note}: `edits`/`deletes` are each one of UPSTREAM_CHANGE_BEHAVIOURS —
#                  'any_age' (propagates however old), 'inside_window' (propagates only
#                  while the day is inside the source's re-fetch window of `window_days`
#                  days), 'not_propagated' (the store keeps what it first saw).
#                  `standing` is 'stated_default' (the CURRENT behaviour, recorded so it
#                  is never unstated, while the owner's ruling on #4638 is pending) or
#                  'accepted' (ruled). Required on every member of
#                  UPSTREAM_CHANGES_REQUIRED (the polled/uploaded sources of #4638's
#                  set; habitify and notion are owned by #4632/#4631). Read by
#                  tests/test_upstream_changes_4638.py (no runtime reader yet).
#   oauth          (#1960) True = a CREDENTIALED API pull whose auth can DIE — an
#                  OAuth token that expires/gets revoked, or a static API key that
#                  gets rotated. This is exactly the set that routes through
#                  common/auth_breaker (directly or via the SIMP-2 framework's
#                  breaker hooks) and can therefore emit
#                  LifePlatform/OAuth IngestAuthHealthy = 0. Keyless pulls are
#                  False by omission: weather (Open-Meteo, no key) and youtube
#                  (per-channel RSS) have no credential to expire, so a per-source
#                  auth alarm on them could never fire. Webhook / manual sources
#                  (apple_health, measurements, food_delivery, supplements) have no
#                  outbound credential at all. Read by oauth_source_ids() —
#                  tests/test_oauth_alarm_coverage.py derives the required
#                  per-source alarm set from it, so a NEW credentialed source with
#                  no alarm fails CI instead of dying silently.
#   capture_channel  the manual capture channel that fills this source by hand
#                  (#746, Matthew's decision — originally THREE manual channels, HAE,
#                  Notion and MCP conversation; 'telegram' joined with progress_photos in
#                  #3757 and this comment's "three" went un-updated, which is the text
#                  issue 3571's premise ends up quoting. The live set is measured by
#                  `tests/test_source_registry_coverage_3669.py`, which pins it so a new
#                  value is a reviewed edit; whether 'dropbox' joins for macrofactor is an
#                  OWNER ruling still open on 3571 — do not extend the set here):
#                  'hae' (Health Auto Export webhook —
#                  CGM / water / BP / State of Mind), 'notion' (journal), 'mcp'
#                  (logged in an MCP conversation — measurements, food delivery),
#                  'telegram' (sent to the headcoach bot — progress photos, #3757).
#                  Absent = an automatic pipe (worn device / scheduled API pull)
#                  with no human in the capture loop. Only capture_channel sources
#                  are eligible for the evening nudge's gentle "gone quiet" mention
#                  and the public "manual source dark N days" degraded stamp — a
#                  dead Whoop token is a device outage the nudge can't fix, so it
#                  never lands here. Read by manual_capture_sources().
#   capture_channel_reason
#                  (#3571) the DATED written reason a source whose own `method`/`desc`
#                  text says "manual" nonetheless carries `capture_channel: None`. The
#                  #746 channel set is an OWNER decision, so a manual source whose channel
#                  isn't in it has exactly two honest states: a channel, or an explicit
#                  None with a reason saying why — never a missing key, which reads
#                  identically to "nobody looked". MacroFactor is the specimen: its method
#                  is 'Manual CSV export via Dropbox poller' and it has been dark for
#                  months, but `site/assets/js/evidence_meta.js` gates the public
#                  "dark Nd" chip on the manual facet, so the one load-bearing manual
#                  source that needed the disclosure was the one that could not render it.
#                  `tests/test_source_registry_coverage_3669.py` derives the denominator
#                  from the registry's own text — never a hand-listed set — so a NEW
#                  manual source cannot enter without answering the same question.
#   engagement_channel  (#914) the presence / quiet-stretch channel this source
#                  feeds (engagement_core.compute_presence — the "is Matthew still
#                  logging?" instrument, a DIFFERENT axis from freshness):
#                  {label, stale_days[, presence_predicate][, primary]}.
#                    label       reader-facing channel noun ("food", "training", …)
#                    stale_days  lag-adjusted days before the channel reads quiet
#                    presence_predicate  name of the engagement_core predicate that
#                                decides whether a DDB record counts as Matthew
#                                actually LOGGING that day (default: any record).
#                                habitify needs one because its pull writes a
#                                record EVERY day even at total_completed=0 — a
#                                14-day zero-completion stall read as gap_days=0.
#                    primary     True on exactly ONE channel (macrofactor/food) —
#                                the headline gap anchor.
#                  Replaces engagement_core's hand-rolled MANUAL_CHANNELS +
#                  CHANNEL_STALE_DAYS (the #498 drift class). Presence is a
#                  BEHAVIORAL surface: it narrates, it never pages — adding this
#                  facet must not touch any checker/paging projection.
#   evidence_for   (#3252, ADR-104 2026-08-28) the `ai.behavior_logs.LOG_CATEGORIES`
#                  tokens this source can SUBSTANTIATE — i.e. the categories whose
#                  "he did / did not do this" question a record from this source
#                  answers. It is the DENOMINATOR of an absence claim, and it is a
#                  deliberately different axis from every facet above it:
#                    * `behavioral` asks "does staleness mean a lapse or a break?"
#                    * `capture_channel` asks "did a human type it?"
#                    * `engagement_channel` asks "does it stop when he disengages?"
#                    * `evidence_for` asks "if he HAD done it, would this source know?"
#                  The 2026-08-28 owner ruling is why the third and the fourth are not
#                  the same list: an AUTO-SYNCED source counts as logging. If the data
#                  arrived, it was logged, whether or not Matthew typed it — so a
#                  narrative that says "you didn't log a run" is WRONG when Strava
#                  synced one. Strava therefore carries `evidence_for: ("workout",)`
#                  while carrying no `engagement_channel`, and an absence claim about
#                  workouts that consulted only Hevy is unsourced, not true.
#                  Read by ai.absence_sourcing.evidence_sources_by_category(); a source
#                  with no facet answers no absence question and is simply absent from
#                  every denominator. Absent for eating_window/fasting on purpose —
#                  NO source records them, which is itself the honest answer.
#   hae_datatypes  (apple_health only) per-sub-datatype liveness thresholds for the
#                  streams that all share the ONE apple_health partition, so a
#                  partition-level "fresh" can hide a months-dark sensor (D-4/#468).
#                  Migrated here from freshness_checker by #746 so every source
#                  threshold lives in this one registry. Each: {key, label, fields
#                  (any-of presence signals), stale_days, manual[, reader_surface]}.
#                  `manual` marks the streams Matthew captures by hand (CGM/water/
#                  BP/State of Mind) vs the passive device streams (steps/workouts)
#                  — only the manual ones are nudge-eligible. Read by
#                  hae_datatype_thresholds().
#                  `dead_man` (#4970) {field, stale_hours} is the one ALARMING bar on a
#                  sub-datatype: `field` holds an instant (epoch seconds), and older
#                  than `stale_hours` counts toward StaleSourceCount. Read by
#                  ingestion.watch_presence.check_dead_men(); today only `watch`.
#                  `device_group` (#4970) names the device whose metric group this entry is
#                  ("watch"): the day-level groups get their own per-group staleness row
#                  (`stale_days` is the bar) in get_freshness_status.device_metric_groups,
#                  read by ingestion.watch_presence.check_metric_groups(). Report-only.
#                  `evidence_for` (#3294) is the SUB-datatype's answer to the same
#                  question the source-level facet asks, and apple_health is the one
#                  source that needs both: every HAE stream shares ONE partition, so a
#                  DATE# row exists whether or not a workout happened. "When did this
#                  source last evidence a workout?" is answerable only from the FIELDS.
#                  Read by evidence_field_predicates(); a behavioral source needs no
#                  entry because its row IS the evidence (that is what `behavioral`
#                  means), which is why this facet lives on apple_health alone.
#   field_feeds    (#5097) the non-HAE form of the same idea: a FEED that arrives as
#                  fields on another channel's DATE# row, so the source-level
#                  `stale_hours` cannot see it go dark. Same row shape as
#                  `hae_datatypes` — {key, label, fields (any-of presence), stale_days,
#                  manual, note}. MacroFactor is the specimen: the diary export keeps
#                  the partition fresh daily while the adaptive expenditure (only the
#                  daily-summary export carries it) was last written 2026-04-04. Read
#                  by field_feed_thresholds(); the consumer that reports it is
#                  health/expenditure_reconciler.py. Narrates, never pages.
#   instrument_for (#4217) the coach(es) whose DOMAIN INSTRUMENT this source is — the
#                  sensor without which that coach's reads are ungrounded. Carried on the
#                  SOURCE (whoop -> sleep_coach) or, where a source is one partition fed by
#                  several sensors, on the `hae_datatypes` entry (cgm -> glucose_coach).
#                  Inverted by coach_instruments() into the coach -> instrument map the
#                  persona registry, the three generation gates (analyzer / stance /
#                  docket) and the coach serve surfaces all read — the map is DERIVED
#                  here, never hand-typed at a consumer (the v7 renderer's own
#                  COACH_SOURCE table is the defence-in-depth twin, held equal by a
#                  PairContract). A coach absent from every facet has NO single
#                  instrument (mind, explorer, the lead) and is never gated by absence.
#                  Whether a facet-bearing source is DARK is decided by
#                  health.instrument_presence, which reuses the SAME liveness the
#                  public /api/source_freshness board serves; a `behavioral` source can
#                  only ever be behavioral-stale, so a lapse in a hand-kept log never
#                  makes its coach absent — only a sensor that stopped does.
#                  `reader_surface` (#3204) is a SECOND, tighter threshold answering
#                  a DIFFERENT question. `stale_days` asks "has the capture habit
#                  lapsed?" — behavioural, deliberately lenient, it narrates and
#                  never pages. A sub-datatype that is ALSO published as
#                  current-looking daily statistics on a public endpoint has a
#                  reader-truth question too: "is the number this endpoint prints
#                  actually today's?" {endpoint, max_days_behind} answers that one,
#                  and BOTH the endpoint's ADR-104 absence label and the operator
#                  check derive from this single number, so the published label and
#                  the alert can never disagree (#2003: read the registry).
#                  Read by hae_reader_surfaces().
# Annotated explicitly: splicing in the closed-social section (#1677) otherwise widens
# the inferred value type to `object` and reds every facet helper under mypy.
SOURCE_REGISTRY: dict[str, dict[str, Any]] = {
    "whoop": {
        "label": "Whoop",
        "checker_label": "Whoop recovery/sleep",
        "oauth": True,  # #1960: credentialed pull — auth can die, routes through auth_breaker
        "desc": "Recovery, sleep, HRV",
        "category": "Wearables",
        "behavioral": False,  # worn 24/7 — data flows without participation
        "instrument_for": ("sleep_coach",),  # #4217: the sleep/recovery sensor — dark => Park is absent
        "stale_hours": None,
        "active_api": True,
        "probe_functions": (("whoop-data-ingestion", "Whoop"),),  # #4643: the daily boot probe's targets
        "expected_days": 7,
        "qa_tier": "required",
        "method": "OAuth API pull, 5x daily plus a recovery refresh",
        # #3913: the SECOND source whose DATE# key names a UTC calendar day — declared here
        # after measurement, not inherited from a default. #3677 measured the store and left
        # this facet as its named residual precisely because flipping it moves a reader-facing
        # age by 7h; #3913 is that flip, with the consumer sweep in the audit.
        "day_key_frame": "utc",
        "day_key_frame_consequence": (
            "MEASURED-UTC RULING (#3913, closing the residual #3677 named; measurement + consumer sweep in "
            "docs/audits/TD-19_DATE_PARTITION_AUDIT.md). A whoop DATE#{d} names the UTC day d, not the Pacific one: "
            "ingestion_framework enumerates Pacific date LABELS, but whoop's fetch_day turns each label into a UTC "
            "WINDOW ({d}T00:00:00.000Z..{d+1}T00:00:00.000Z) and transform files whatever that window returns under "
            "the same label. So every whoop reading from 17:00 PT (PDT; 16:00 PST) until Pacific midnight — an "
            "evening workout, the night's sleep onset — is stored under the FOLLOWING Pacific day's key: the sleep "
            "begun 2026-09-18 21:44 PT is on DATE#2026-09-19. Measured read-only on the live partition (#3677): of "
            "2,249 stored rows whose start straddles that boundary, ALL 2,249 are keyed by the UTC day and ZERO by "
            "the Pacific day, 2020-03-23..2026-09-19; re-measured whole-history 2026-09-21 on the live table (4,866 "
            "rows, keys 2020-03-20..2026-09-21), 2,250 of 2,250 straddling rows UTC-keyed, 0 Pacific, 0 neither — the "
            "count grew by exactly the one night that elapsed. NOT a defect in the store and NOT flipped at the writer: the "
            "reconciler agrees (MissingActivityCount{Source=whoop} = 0 on 30 of 30 daily runs) and re-framing the "
            "writer to Pacific would mint a phantom nightly gap — tests/test_whoop_reconciler_frame_3677.py fails "
            "anyone who tries. What this facet changes is only the ARITHMETIC that AGES the key: freshness_checker "
            "and site_api_freshness anchor whoop at UTC midnight through anchor_day_key, so whoop's reported age is "
            "7h (PDT) / 8h (PST) larger than the pre-#3913 Pacific anchor and no longer understates staleness."
        ),
        "metrics": "Recovery, sleep, HRV, resting HR, strain",
        "posture": "load-bearing",
        "raw_layout": {
            "prefix": "raw/matthew/whoop",
            "scheme": "date-tree",
            "filename": "YYYY-MM-DD.json",
            # #3128 (DIL-028 residual, live-confirmed 2026-08-25): the combined
            # date-tree above only goes back to 2026-05-17 (the SIMP-2 migration
            # date). Before that, whoop wrote a structurally distinct PER-METRIC
            # archive — a separate date tree per stream under
            # raw/matthew/whoop/{cycle,sleep,recovery,workout}/ — that the single
            # `raw_layout` above can't express (a different S3 PREFIX per stream,
            # not just a different leaf filename, so `filename_legacy` —
            # same-prefix-different-leaf — doesn't fit). Modeled below as
            # `sub_layouts`, the idiom apple_health's HAE fan-out already uses,
            # even though this occurrence is a temporal PREDECESSOR generation
            # rather than a currently-parallel stream. cycle/sleep/recovery are
            # plain DD.json date trees, live-confirmed 2026-03-09..2026-05-17 (70
            # objects each, e.g. `raw/matthew/whoop/cycle/2026/03/09.json`).
            # workout is denser still — one folder PER DAY holding one-or-more
            # per-workout UUID files (26 objects, live-confirmed
            # 2026-03-13..2026-04-14, e.g.
            # `raw/matthew/whoop/workout/2026/03/13/b8d9b2db-....json`) — no
            # single per-day key exists, so its `filename` is documentary only
            # (the `macrofactor` idiom: `raw_date_key` raises "unhandled leaf
            # filename" rather than guessing one).
            "sub_layouts": {
                "cycle": {"prefix": "raw/matthew/whoop/cycle", "scheme": "date-tree", "filename": "DD.json"},
                "sleep": {"prefix": "raw/matthew/whoop/sleep", "scheme": "date-tree", "filename": "DD.json"},
                "recovery": {"prefix": "raw/matthew/whoop/recovery", "scheme": "date-tree", "filename": "DD.json"},
                "workout": {
                    "prefix": "raw/matthew/whoop/workout",
                    "scheme": "date-tree",
                    "filename": "DD/{workout_uuid}.json",
                    "note": "one folder per day, 0-N per-workout UUID files inside — no per-day key; "
                    "raw_date_key() raises by design (macrofactor idiom).",
                },
            },
            # #3128: an EVEN OLDER third generation exists one prefix further
            # back — raw/whoop/{cycle,sleep,recovery,workout}/ (no `matthew`
            # user segment, the X-9 legacy-prefix family) — live-confirmed
            # 2020-03-01..2026-03-08 (2199 objects each for cycle/sleep/recovery,
            # 2546 for workout; every object's mtime is 2026-02-21, a one-time
            # bulk historical import, not organic daily writes). This is real,
            # evidence-based scope BEYOND #3128's named subtree, and modeling it
            # (a fifth generation, on top of workout's already-nested UUID
            # scheme) is real effort past this issue's Small estimate — left as
            # the dated, explicit exclusion #3128's own acceptance criteria
            # sanctions instead of silence: a walker reading this key knows
            # there's a real, sized, dated gap rather than inferring "whoop has
            # no more history."
            "unmodeled_legacy": {
                "dated": "2026-08-25",
                "prefix": "raw/whoop/{cycle,sleep,recovery,workout}",
                "scheme": "date-tree",
                "filename": "DD.json (workout: DD/{workout_uuid}.json)",
                "note": "no-user-segment predecessor of the sub_layouts above; live-confirmed 2020-03-01..2026-03-08 via "
                "read-only aws s3 ls, 2026-08-25 — 2199 objects each under cycle/sleep/recovery, 2546 under workout, all "
                "written 2026-02-21 (bulk import). File a follow-up if pre-2026-03 whoop replay is ever needed (#3128).",
            },
        },
        # TR-07 (#415): opt-in provider-diff reconciliation. Whoop pulls 5x daily
        # (#2204 — the hourly cron spent a refresh-token rotation every run) with
        # no rate-limit breaker, so a daily trailing-window diff (sleeps + workouts)
        # against the API is cheap and catches the late-workout / dropped-day silent
        # drop the DDB-only checks are blind to. whoop_lambda._reconcile.
        "provider_reconcile": True,
        # #4638: owner ruling 2026-10-17 "write it" (deletes → empty day). Re-fetch is refresh_trailing_days=2.
        "upstream_changes": {
            "edits": "inside_window",
            "deletes": "inside_window",
            "window_days": 2,
            "standing": "stated_default",
            "note": (
                "An edit (re-typed workout, revised score) inside the 2-day trailing re-fetch overwrites the "
                "stored record by id; older edits are never re-fetched. The daily _reconcile compares the vendor's "
                "trailing workout list with the store inside its 14-day window and REPORTS stored workout ids the "
                "vendor no longer lists, and changed sport or start/end, in the [RECONCILE] log and the run "
                'report (no metric since #5888). Since the owner\'s 2026-10-17 ruling on #4638 ("write it") a '
                "delete propagates as an empty day: when every stored workout of a day strictly inside the window is "
                "gone from a non-empty vendor list, each row is replaced by a tombstone (the day's recovery/sleep row "
                "is untouched); changed rows are reported only."
            ),
        },
    },
    "withings": {
        "label": "Withings",
        "checker_label": "Withings weight/body comp",
        "oauth": True,  # #1960: credentialed pull — auth can die, routes through auth_breaker
        "desc": "Weight & body composition",
        "category": "Wearables",
        # A record only exists when he steps on the scale. The scale syncs
        # itself, but the weigh-in is the behavior — a skipped week is a lapse,
        # not an outage. (Was infra on every surface; held the alarm red.)
        "behavioral": True,
        # Weigh-ins are sporadic (often ~weekly); a missed week before alerting.
        "stale_hours": 7 * 24,
        "active_api": True,
        "probe_functions": (("withings-data-ingestion", "Withings"),),  # #4643: the daily boot probe's targets
        "expected_days": 5,
        "qa_tier": "optional",  # weigh-ins are sporadic — a missing day is behavior
        # cadence reason (internal, kept out of the published method text): was hourly; ~5% of runs changed a row (#4641)
        "method": "OAuth API pull, 4x daily",
        # #6679: the first day the VENDOR holds, measured against its API — the freshness tool fails a
        # stored history that starts later (a truncated backfill), as well as a stale end. Read it
        # through history_start(), never by hand-stating the date.
        "history_start": {"date": "2012-06-04", "evidence": "Withings API first weigh-in, read 2026-12-15, #6679"},
        "metrics": "Weight, body composition",
        "posture": "load-bearing",
        "raw_layout": {
            "prefix": "raw/matthew/withings/measurements",
            "scheme": "date-tree",
            "filename": "YYYY-MM-DD.json",
            # DIL-028 reverify (2026-08-24): undocumented drift found live — 2026-05-01
            # through 2026-05-17 are still 'DD.json' on disk (2026-05-18 on is
            # 'YYYY-MM-DD.json'); the registry previously claimed a single generation.
            "filename_legacy": "DD.json",
            "note": "2026-05-17 SIMP-2 migration (ADR-056) flipped 'DD.json'→'YYYY-MM-DD.json'; frozen pre-migration objects remain (#1256) — use raw_date_key_candidates() for historical dates.",
            # #3570: a further, no-user-segment predecessor generation — same X-9
            # family whoop/todoist/weather already carry — found live 2026-09-06 by
            # the raw-zone drift check, previously undocumented for this source.
            "unmodeled_legacy": {
                "dated": "2026-09-06",
                "prefix": "raw/withings/measurements",
                "scheme": "date-tree",
                "filename": "DD.json",
                "note": "1155 objects, all written 2026-02-21 (a one-time bulk historical import — content dates "
                "2012-06..2026-03), live-confirmed via read-only aws s3 ls. Same X-9 no-user-segment predecessor "
                "shape as raw/whoop and raw/todoist; modeling a replay path is out of this Small story's scope. #3570.",
            },
        },
        # #914: weigh-ins are a manual engagement channel — he has to step on the
        # scale. Sporadic (~weekly is healthy), so a lenient ~10d before "quiet".
        "engagement_channel": {"label": "measurement", "stale_days": 10},
        # #4638: stated default (owner ruling pending). Only today is re-fetched (refresh_today).
        "upstream_changes": {
            "edits": "inside_window",
            "deletes": "not_propagated",
            "window_days": 1,
            "standing": "stated_default",
            "note": (
                "Today is re-fetched every run, so a weigh-in edited the same day propagates; past days are "
                "fetched only to fill gaps. A measurement deleted in the app is never removed from the store."
            ),
        },
    },
    "strava": {
        "label": "Strava",
        "checker_label": "Strava activities",
        "oauth": True,  # #1960: credentialed pull — auth can die, routes through auth_breaker
        "desc": "Activities & walks",
        "category": "Wearables",
        # Activities only exist when he exercises — a rest stretch is a lapse.
        "behavioral": True,
        "stale_hours": None,
        "active_api": True,
        "probe_functions": (
            ("strava-data-ingestion", "Strava"),
            ("activity-enrichment", "Activity Enrichment"),
        ),  # #4643: the daily boot probe's targets
        "expected_days": 5,
        "qa_tier": "optional",  # workouts are event-driven — a missing day is behavior
        "method": "OAuth API pull, hourly, 18 hours a day",
        "metrics": "Activities, walks, heart rate",
        "posture": "load-bearing",
        "raw_layout": {
            "prefix": "raw/matthew/strava/activities",
            "scheme": "date-tree",
            "filename": "YYYY-MM-DD.json",
            # DIL-028 reverify (2026-08-24): undocumented drift found live — March/April
            # 2026 activities are still 'DD.json' (e.g. 2026/03/03.json), June+ are
            # 'YYYY-MM-DD.json'; the registry previously claimed a single generation.
            "filename_legacy": "DD.json",
            "note": "2026-05-17 SIMP-2 migration (ADR-056) flipped 'DD.json'→'YYYY-MM-DD.json'; frozen pre-migration objects remain (#1256) — use raw_date_key_candidates() for historical dates.",
            # #3570: a further, no-user-segment predecessor generation — same X-9
            # family whoop/todoist/weather already carry — found live 2026-09-06 by
            # the raw-zone drift check, previously undocumented for this source.
            "unmodeled_legacy": {
                "dated": "2026-09-06",
                "prefix": "raw/strava/activities",
                "scheme": "date-tree",
                "filename": "DD.json",
                "note": "1173 objects, all written 2026-02-21 (a one-time bulk historical import — content dates "
                "2009-05..2026-03), live-confirmed via read-only aws s3 ls. Same X-9 no-user-segment predecessor "
                "shape as raw/whoop and raw/todoist; modeling a replay path is out of this Small story's scope. #3570.",
            },
        },
        # #3252: an activity IS a workout record, and it arrives without Matthew
        # typing anything. That is exactly the auto-synced case the 2026-08-28 ruling
        # settled — Strava is in the workout denominator even though it is not an
        # engagement channel.
        "evidence_for": ("workout",),
        # DI-2: the original source-of-truth reconciler (the Jun-2026 evening-walk
        # fix). strava_lambda._reconcile, wired in ingestion_stack. TR-07 generalized
        # this facet so whoop opts in the same way.
        "provider_reconcile": True,
        # #4638: stated default (owner ruling pending). Re-fetch is refresh_trailing_days=3 (full replace).
        "upstream_changes": {
            "edits": "inside_window",
            "deletes": "inside_window",
            "window_days": 3,
            "standing": "stated_default",
            "note": (
                "An edit (rename, sport type, trim) inside the 3-day trailing re-fetch propagates, and so does a "
                "PARTIAL delete there (the re-fetch is a full replace of the day). A day whose activities are ALL "
                "deleted is rewritten as an explicit empty, tombstoned day by the daily _reconcile (store → vendor, "
                "#4638) anywhere inside its 14-day window except the first and last day, at most 3 days per run, and "
                "never when the vendor list comes back wholly empty. An edit, or a partial delete, older than 3 days "
                "is not written: _reconcile REPORTS it (log + run report; no metric since #5888) "
                "and the store keeps what it first saw — unless that day also gains an activity the store lacks: "
                "every ingest run re-fetches the start day of a vendor id missing from the store within the last "
                "30 days (#5753, late manual entries), and that full replace carries the day's edits too."
            ),
        },
    },
    "eightsleep": {
        "label": "Eight Sleep",
        "checker_label": "Eight Sleep",
        "oauth": True,  # #1960: credentialed pull — auth can die, routes through auth_breaker
        "desc": "Sleep stages, HR, HRV",
        "category": "Wearables",
        "behavioral": False,  # he sleeps on it every night — passive
        "stale_hours": None,
        "active_api": True,
        "probe_functions": (("eightsleep-data-ingestion", "Eight Sleep"),),  # #4643: the daily boot probe's targets
        "expected_days": 7,
        "qa_tier": "optional",
        # cadence reason (internal, kept out of the published method text): was hourly; ~5% of runs changed a row (#4641)
        "method": "API pull, 4x daily mornings",
        "metrics": "Sleep stages, HR/HRV, restlessness",  # bed temp retired — ADR-118, #489
        "posture": "portfolio",
        # #6670: the hardware changed under the same source. A trend, baseline or comparison
        # that spans a boundary is reading a sensor change as much as a change in Matthew —
        # read it through device_epoch_start() (two dates share a device when it returns the same for both), never by hand-stating the date.
        # Evidence (read-only, 2026-12-14): the vendor device id changes at this wake date; the API
        # schema is unchanged; the Pod 6 sends tnt 0 with an empty series (tosses unreported).
        "device_boundaries": (
            {"date": "2026-12-13", "from_device": "Pod 3", "to_device": "Pod 6", "evidence": "vendor device id change, #6670"},
        ),
        "raw_layout": {
            "prefix": "raw/matthew/eightsleep",
            "scheme": "date-tree",
            "filename": "YYYY-MM-DD.json",
            # DIL-028 reverify (2026-08-24): undocumented drift found live — 2026-04-30
            # through 2026-05-16 are still 'DD.json' (e.g. 2026/05/01.json), 2026-05-17
            # on is 'YYYY-MM-DD.json'; the registry previously claimed a single generation.
            "filename_legacy": "DD.json",
            "note": "2026-05-17 SIMP-2 migration (ADR-056) flipped 'DD.json'→'YYYY-MM-DD.json'; frozen pre-migration objects remain (#1256) — use raw_date_key_candidates() for historical dates.",
            # #3570: a further, no-user-segment predecessor generation — same X-9
            # family whoop/todoist/weather already carry — found live 2026-09-06 by
            # the raw-zone drift check, previously undocumented for this source.
            "unmodeled_legacy": {
                "dated": "2026-09-06",
                "prefix": "raw/eightsleep",
                "scheme": "date-tree",
                "filename": "DD.json",
                "note": "882 objects, all written 2026-02-22 (a one-time bulk historical import — content dates "
                "2023-07..2026-03), live-confirmed via read-only aws s3 ls. Same X-9 no-user-segment predecessor "
                "shape as raw/whoop and raw/todoist; modeling a replay path is out of this Small story's scope. #3570.",
            },
        },
    },
    "apple_health": {
        "label": "Apple Health",
        "checker_label": "Apple Health",
        "desc": "Steps & active energy",
        "category": "Wearables",
        "behavioral": False,  # HAE webhook automations — passive
        "stale_hours": None,
        "active_api": False,  # webhook push — no cron to go stale
        "probe_functions": (("health-auto-export-webhook", "Health Auto Export"),),  # #4643: the daily boot probe's targets
        "expected_days": 7,
        "qa_tier": "required",
        "method": "Health Auto Export webhook, near-real-time",
        # #5042 (Refs #4976): the first day the Apple WATCH is the sensor behind this partition's
        # resting heart rate. The stored DATE# rows carry no per-reading device, and before the
        # watch the Apple Health RHR stream was other writers (the HAE drops of 10-15/10-16 carry
        # source "WHOOP" — Whoop's own app writing into Apple Health), so an all-history read
        # compares Whoop with Whoop. Determined from the raw HAE drops (read-only s3 cp of
        # raw/matthew/health_auto_export/2026/10/, 2026-10-18): the earliest resting-heart-rate
        # reading whose source is "Matthew's Apple Watch" is dated 2026-10-17. Readers that
        # mean "the watch" (the /api/device_agreement comparison) floor their window here.
        "watch_first_day": {
            "date": "2026-10-17",
            "determined_by": (
                "the earliest resting-heart-rate reading sourced \u201cMatthew\u2019s Apple Watch\u201d in the raw "
                "Health Auto Export drops (the stored daily rows carry no device)"
            ),
        },
        # #3257: the ONE source whose DATE# key names a UTC calendar day, not a Pacific
        # one — health_auto_export_lambda.parse_date_str converts to UTC before taking the
        # day (TD-19 Phase 2). Every consumer that ages this key must anchor it at UTC
        # midnight; the other 11 board sources anchor at Pacific midnight.
        "day_key_frame": "utc",
        # #3677: the RULING recorded 2026-09-19 — apple_health KEEPS the UTC frame, and
        # this note is the price of keeping it. It lives on the facet rather than in prose
        # because the exemption and its consequence have to travel together: `day_key_frame`
        # on its own reads as a neutral fact about a key, and it is not one.
        "day_key_frame_consequence": (
            "KEEP-UTC RULING (#3677, 2026-09-19; TD-19 Phase 2, docs/audits/TD-19_DATE_PARTITION_AUDIT.md). "
            "Because parse_date_str converts a reading's own offset-aware stamp to UTC before taking the day, "
            "EVERY apple_health reading taken from 17:00 PT (PDT; 16:00 PST) until Pacific midnight is stored "
            "under the FOLLOWING Pacific day's DATE# key — 33.14 fl_oz of water logged 2026-09-06 19:15 -0700 "
            "is on DATE#2026-09-07. So for the last ~7h of every Pacific day the row keyed with today's date is "
            "a partial NEXT-day record, and the owner's evening (water, CGM, BP, State of Mind, steps, workouts) "
            "is invisible to anything that asks for today. NOT flipped: 2,508 stored rows with no backfill, and "
            "a flip without one is a silent mid-history discontinuity in the platform's densest partition — a "
            "quieter defect than the one it fixes. Every consumer that presents these rows as today is "
            "enumerated with the ruling in the audit's 2026-09-19 section; two absorb the boundary explicitly "
            "(vitals_resolver #3287 takes the newest day PT has actually reached; site_api_freshness and "
            "freshness_checker anchor the age at UTC midnight through day_key_frame_for), the rest inherit it."
        ),
        # Owner ruling 2026-11-05: State of Mind is private activity — not named in the public catalogue
        # (/data/data_sources.json, /data/stack.json, /gear/); it still lands here (hae_datatypes below).
        "metrics": "Steps, active energy, CGM, blood pressure",
        # #3252: HAE pushes steps AND the `workouts` sub-datatype below — both are
        # passive captures, and both are evidence under the auto-sync ruling.
        "evidence_for": ("steps", "workout"),
        "posture": "load-bearing",
        "raw_layout": {
            "prefix": "raw/matthew/health_auto_export",
            "scheme": "timestamped",
            "note": "sub-datatypes also land at raw/matthew/{cgm_readings,blood_pressure,state_of_mind,workouts,additive_readings}/ — see sub_layouts",
            # #2278: the note above was prose only, so every reader of an HAE
            # sub-datatype hand-built its key from it — and one (the dormant BP
            # reader in mcp/tools_lifestyle.py) dropped the user segment entirely
            # and read a prefix nothing has ever written. These are the four
            # sub-streams health_auto_export_lambda.py fans out to; each is its
            # own date tree with a DD.json leaf (NOT the YYYY-MM-DD.json form the
            # SIMP-2 framework sources flipped to). Resolve via raw_date_key().
            #
            # #3119 (DIL-028 generation flip, same shape as the date-tree
            # `filename_legacy` rows below — garmin/todoist/eightsleep/withings/
            # strava — applied to the one 'timestamped' source): the TOP-LEVEL
            # payload archive's leaf flipped from wall-clock-only to a content
            # hash so a redelivery overwrites instead of minting a new object
            # (`save_raw_payload`, `health_auto_export_archive.py`). `filename`
            # is the current generation, `filename_legacy` the pre-#3119 one —
            # every object written before 2026-08-25 is `filename_legacy`
            # shaped, live-confirmed (e.g. `2026/02/25_002710.json`, cited in
            # docs/reviews/REVIEW_BUNDLE_2026-03-*.md), and stays exactly as
            # written (`raw/*` delete-protected — no rewrite, no migration).
            # UNLIKE the date-tree rows, `raw_date_key`/`raw_date_key_candidates`
            # still raise for this scheme (deliberately — a 'timestamped'
            # archive holds MANY objects per day, so there is no single
            # per-day key to guess either generation of). These two fields are
            # documentary here: a backfill tool resolves every object via a
            # LIST on `prefix` (which sees both generations with no filename
            # knowledge at all) and uses `filename`/`filename_legacy` only to
            # classify what it finds, not to construct a key.
            "filename": "DD_{contenthash16}.json",
            "filename_legacy": "DD_HHMMSS.json",
            "sub_layouts": {
                "cgm_readings": {
                    "prefix": "raw/matthew/cgm_readings",
                    "scheme": "date-tree",
                    "filename": "DD.json",
                    # #3570: no-user-segment predecessor, found live 2026-09-06.
                    "unmodeled_legacy": {
                        "dated": "2026-09-06",
                        "prefix": "raw/cgm_readings",
                        "scheme": "date-tree",
                        "filename": "DD.json",
                        "note": "163 objects, live-confirmed via read-only aws s3 ls; same X-9 no-user-segment "
                        "predecessor shape as raw/whoop. Modeling a replay path is out of this Small story's scope. #3570.",
                    },
                },
                "blood_pressure": {"prefix": "raw/matthew/blood_pressure", "scheme": "date-tree", "filename": "DD.json"},
                "state_of_mind": {
                    "prefix": "raw/matthew/state_of_mind",
                    "scheme": "date-tree",
                    "filename": "DD.json",
                    # #3570: no-user-segment predecessor, found live 2026-09-06.
                    "unmodeled_legacy": {
                        "dated": "2026-09-06",
                        "prefix": "raw/state_of_mind",
                        "scheme": "date-tree",
                        "filename": "DD.json",
                        "note": "1 object, live-confirmed via read-only aws s3 ls; same X-9 no-user-segment "
                        "predecessor shape as raw/whoop. Modeling a replay path is out of this Small story's scope. #3570.",
                    },
                },
                "workouts": {
                    "prefix": "raw/matthew/workouts",
                    "scheme": "date-tree",
                    "filename": "DD.json",
                    # #3570: no-user-segment predecessor, found live 2026-09-06.
                    "unmodeled_legacy": {
                        "dated": "2026-09-06",
                        "prefix": "raw/workouts",
                        "scheme": "date-tree",
                        "filename": "DD.json",
                        "note": "10 objects, live-confirmed via read-only aws s3 ls; same X-9 no-user-segment "
                        "predecessor shape as raw/whoop. Modeling a replay path is out of this Small story's scope. #3570.",
                    },
                },
                # #4628 (Q2 "b — readings stay in S3, one daily value per source in DynamoDB",
                # owner 2026-10-17): every delivered reading of the five ADDITIVE activity
                # fields, merged per READING day (the UTC DATE# day, day_key_frame above) and
                # deduped by the reading's own timestamp. The DynamoDB day value is the sum of
                # this object — `ingestion/health_auto_export_additive.py`. One object per field
                # because HAE's automations deliver the field groups concurrently (steps+active,
                # basal, distance+flights land in the same second), so a shared object would
                # lose a merge to a read-modify-write race.
                "additive_steps": {"prefix": "raw/matthew/additive_readings/steps", "scheme": "date-tree", "filename": "DD.json"},
                "additive_active_calories": {
                    "prefix": "raw/matthew/additive_readings/active_calories",
                    "scheme": "date-tree",
                    "filename": "DD.json",
                },
                "additive_basal_calories": {
                    "prefix": "raw/matthew/additive_readings/basal_calories",
                    "scheme": "date-tree",
                    "filename": "DD.json",
                },
                "additive_distance_walk_run_miles": {
                    "prefix": "raw/matthew/additive_readings/distance_walk_run_miles",
                    "scheme": "date-tree",
                    "filename": "DD.json",
                },
                "additive_flights_climbed": {
                    "prefix": "raw/matthew/additive_readings/flights_climbed",
                    "scheme": "date-tree",
                    "filename": "DD.json",
                },
            },
            # #3570 (DA-8, found by the 2026-09-05 /review full baseline, reverified
            # live 2026-09-06): a WHOLLY SEPARATE historical generation — a one-time
            # Apple Health full-export gz dump (YYYY/MM/DD.json.gz, 2012-onward
            # records), distinct from the HAE webhook sub-datatypes above (which are
            # live near-real-time captures, not a historical bulk export). It exists
            # in TWO real copies neither previous review named:
            #   raw/apple_health/            3864 objects, written 2026-02-21
            #   raw/matthew/apple_health/    3871 objects, written 2026-03-08
            # A third and fourth copy exist under raw/matthew/matthew/ — those are an
            # ACCIDENT (a recursive re-copy of the whole raw/matthew/ tree made during
            # the 2026-03-08 bulk import, not a real generation of apple_health's own
            # history) and are documented once, generically, in
            # NON_INGESTION_RAW_PREFIXES['raw/matthew/matthew'] below rather than here.
            # Read by scripts/check_raw_zone_drift.py; no production reader resolves a
            # key from this facet (same posture as `unmodeled_legacy` elsewhere —
            # modeling a REPLAY path for a one-time historical dump is out of this
            # story's Small scope; this exists so a registry reader sees a sized,
            # dated, explained gap instead of silently inferring apple_health has no
            # more history before the HAE webhook went live).
            "unmodeled_legacy": {
                "dated": "2026-09-06",
                "prefix": "raw/apple_health, raw/matthew/apple_health, raw/health_auto_export",
                "scheme": "date-tree",
                "filename": "YYYY/MM/DD.json.gz (raw/health_auto_export: timestamped, DD_HHMMSS.json)",
                "note": "Two real full-history Apple Health gz-export generations, live-confirmed 2026-09-06 via "
                "read-only aws s3 ls: raw/apple_health/ (3864 objects, written 2026-02-21) and "
                "raw/matthew/apple_health/ (3871 objects, written 2026-03-08). PLUS a no-user-segment predecessor "
                "of the HAE webhook payload archive itself — raw/health_auto_export/ (55 objects, written "
                "2026-02-24..2026-03-07) — same X-9 family as raw/whoop/raw/todoist. The similarly-named "
                "raw/matthew/matthew/apple_health/ and raw/matthew/matthew/matthew/apple_health/ are the "
                "recursive-copy ACCIDENT documented on NON_INGESTION_RAW_PREFIXES['raw/matthew/matthew'], not a "
                "third/fourth generation of this one. #3570.",
            },
        },
        # #746: the manual HAE capture channel. The partition itself is passive
        # (steps/water keep it alive), but the CGM/BP/State-of-Mind streams below
        # are hand-captured — Matthew wears a sensor, takes a reading, logs a mood.
        "capture_channel": "hae",
        # #746 (migrated from freshness_checker HAE_DATATYPES, D-4/#468): per-stream
        # liveness thresholds. Every HAE datatype lands in this SAME partition, so
        # partition-level "fresh" hides a sensor that went dark weeks ago while
        # steps/water keep writing. `fields` = any-of presence signals; `stale_days`
        # = the stream's own capture cadence (tuned #468 against 45-day HAE
        # telemetry); `manual` = Matthew captures it by hand (nudge-eligible) vs a
        # passive device stream. A lapse reports honestly, it never pages.
        "hae_datatypes": [
            # CGM: a sensor session runs continuously for ~10-14d then needs a new
            # sensor applied — 3d dark means the session lapsed and none was reapplied.
            # #3204: CGM is the one HAE sub-datatype ALSO published as a current-looking
            # daily stat block (/api/glucose: avg_mg_dl, time-in-range, as_of_date). When
            # the 2026-08-24 sensor session ended, the partition stayed fresh on steps and
            # water, this 3d behavioural bar had not yet tripped, and the endpoint served
            # 08-24's numbers for two more days — caught only by the nightly reader-truth
            # oracle. `max_days_behind: 1` is that oracle's own bar for a near-real-time
            # source (phase_plausibility.NEAR_REAL_TIME_ASOF_MAX_LAG_DAYS), promoted to a
            # first-class registry fact so the endpoint's absence label and the operator's
            # liveness view read ONE number.
            {
                "key": "cgm",
                "label": "CGM (glucose)",
                "fields": ["blood_glucose_avg", "blood_glucose_readings_count"],
                "stale_days": 3,
                "manual": True,
                "instrument_for": ("glucose_coach",),  # #4217: the glucose sensor — dark => Patel is absent
                "reader_surface": {"endpoint": "/api/glucose", "max_days_behind": 1},
            },
            # BP: spot-checked, not daily — a fortnight is a lenient "haven't cuffed in a while".
            {
                "key": "blood_pressure",
                "label": "Blood pressure",
                "fields": ["blood_pressure_systolic", "blood_pressure_diastolic"],
                "stale_days": 14,
                "manual": True,
            },
            # State of Mind: How-We-Feel check-ins are sporadic; 14d before it reads dark.
            {
                "key": "state_of_mind",
                "label": "State of Mind",
                "fields": ["som_avg_valence", "som_check_in_count", "som_mood_count"],
                "stale_days": 14,
                "manual": True,
            },
            # Workouts/recovery: passive Apple Watch capture — device stream, not hand-logged.
            {
                "key": "workouts",
                "label": "Workouts / recovery",
                "fields": ["recovery_workout_minutes", "breathwork_minutes"],
                "stale_days": 10,
                "manual": False,
                # #3294: apple_health carries `evidence_for: ("steps", "workout")` at the
                # SOURCE level, but its rows are one shared partition — a row exists every
                # day whether or not a workout happened. A consumer asking "when did this
                # source last evidence a workout?" therefore needs the FIELDS, not the row.
                "evidence_for": ("workout",),
            },
            # Water: logged in-app most days — 3d dark means the habit lapsed.
            {"key": "water", "label": "Water", "fields": ["water_intake_ml", "water_intake_oz"], "stale_days": 3, "manual": True},
            # Steps: passive device activity — a 413-dropped stream is a pipe fault, not a lapse.
            {
                "key": "steps",
                "label": "Steps / activity",
                "fields": ["steps"],
                "stale_days": 2,
                "manual": False,
                "evidence_for": ("steps",),
            },
            # ── #4970: the Apple Watch (Ultra 4, worn day and night from 2026-10-16) ──
            # The watch writes into this SAME partition, so the phone's steps/water keep
            # the partition "fresh" whether or not the watch is alive. Four day-level
            # liveness groups (behavioural bars: they narrate, never alarm) plus ONE
            # dead-man that DOES alarm (digest route). Field semantics, tiers and absence rules:
            # docs/SCHEMA.md "Apple Watch daily metrics (#4970)".
            #
            # The dead-man. `dead_man` = {field, stale_hours}: the newest watch-sourced
            # reading instant (any metric, `watch_last_reading_epoch_apple`, written
            # GREATEST-on-merge by the webhook) older than `stale_hours` is a silent watch
            # — dead battery, revoked Health access, a stuck background sync. 36 h is the
            # owner's bar (#4970): a full night plus a full day with no watch sample at all
            # is never "he took it off for a shower". Read by
            # ingestion.watch_presence.check_dead_men(); the freshness checker folds a
            # not-ok row into StaleSourceCount, the metric slo-source-freshness (to_digest=True)
            # alarms on — the daily digest route; no hand-built alarm, no new schedule. Resolution is the checker's
            # daily cadence: it fires on the first run after the 36 h mark (<= 60 h worst case).
            {
                "key": "watch",
                "label": "Apple Watch (any watch-sourced reading)",
                "fields": ["watch_last_reading_epoch_apple"],
                "stale_days": 2,
                "manual": False,
                "dead_man": {
                    "field": "watch_last_reading_epoch_apple",
                    "stale_hours": 36,
                    # Bootstrap grace (#4970 regression): the presence stamp only exists from the
                    # webhook deploy (2026-10-18 ~21:25Z), so until the first watch payload lands
                    # "no stamp" means "not armed yet", not "dead watch" — it paged the slo alarm
                    # at 21:34Z on a healthy watch. After this instant, no stamp in the lookback
                    # is a stale dead-man again.
                    "armed_after": "2026-10-20T00:00:00+00:00",
                },
            },
            # Overnight vitals: written once per sleep by the watch (wrist temperature needs
            # a Sleep Focus; breathing disturbances need sleep tracking). The watch is worn
            # nightly (owner ruling 2026-10-17), so two dark days means a missed capture.
            {
                "key": "watch_overnight_vitals",
                "device_group": "watch",
                "label": "Apple Watch overnight vitals",
                "fields": ["wrist_temp_sleep_c_apple", "respiratory_rate_apple", "spo2_pct_apple", "breathing_disturbances_apple"],
                "stale_days": 2,
                "manual": False,
            },
            # Heart (#6711): HRV (SDNN) and resting HR each carry their OWN 2-day bar. They
            # used to share one any-of group with walking HR, but they arrive on a different
            # HAE automation ("Heart": HRV / resting HR / HR) from walking HR ("Health Data"
            # and "Activity"). From 2026-11-13 to 12-04 the heart automation delivered nothing
            # (its catch-up payload was rejected with HTTP 413), and walking HR kept the shared
            # group green for all 23 days (docs/HAE_SETTINGS.md). The rule: a field that can
            # stall on its own is never an any-of member beside a field that cannot. Both
            # arrive daily from a watch worn day and night.
            {
                "key": "watch_hrv",
                "device_group": "watch",
                "label": "Apple Watch HRV (SDNN)",
                "fields": ["hrv_sdnn_apple"],
                "stale_days": 2,
                "manual": False,
            },
            {
                "key": "watch_resting_hr",
                "device_group": "watch",
                "label": "Apple Watch resting heart rate",
                "fields": ["resting_heart_rate_apple"],
                "stale_days": 2,
                "manual": False,
            },
            # Walking HR and cardio recovery ride the "Health Data" / "Activity" automations,
            # not the heart one. Walking HR is stored on almost every worn day (no gap over 2
            # days from 2026-10-18 to 12-15, the 12-07 export backfill included), so it holds
            # this group live on a rest day; cardio recovery lands only after a qualifying workout.
            {
                "key": "watch_heart",
                "device_group": "watch",
                "label": "Apple Watch walking HR / cardio recovery",
                "fields": ["walking_heart_rate_avg", "cardio_recovery_bpm_apple"],
                "stale_days": 2,
                "manual": False,
            },
            # Activity rings + exposure: every worn waking day carries stand hours at least.
            {
                "key": "watch_activity",
                "device_group": "watch",
                "label": "Apple Watch activity (exercise / stand / effort / daylight / audio)",
                "fields": [
                    "exercise_minutes_apple",
                    "stand_minutes_apple",
                    "stand_hours_apple",
                    "physical_effort",
                    "daylight_minutes_apple",
                    "environmental_audio_db_apple",
                ],
                "stale_days": 2,
                "manual": False,
            },
            # Fitness estimates: VO2 max needs an outdoor walk/run/hike with GPS and
            # walking steadiness is a weekly estimate — a fortnight dark means the
            # estimate stopped, not a missed day.
            {
                "key": "watch_fitness",
                "device_group": "watch",
                "label": "Apple Watch fitness estimates (VO2 max / walking steadiness)",
                "fields": ["vo2max", "walking_steadiness_pct"],
                "stale_days": 14,
                "manual": False,
            },
        ],
        # #4638: ACCEPTED -- owner ruling 2026-10-11 ~22:50Z: "accept not propagated". The webhook path is append-only by design:
        # merge_day_to_dynamo(monotonic_guard=True) never lowers a total, the per-reading maps never
        # overwrite an existing timestamp, and the rebuild-a-day path (monotonic_guard=False) has no
        # operator caller. tests/test_upstream_changes_4638.py pins all three facts.
        "upstream_changes": {
            "edits": "not_propagated",
            "deletes": "not_propagated",
            "window_days": None,
            "standing": "accepted",
            "note": (
                "A corrected amount is ignored and a deleted reading stays counted: per-reading maps never "
                "overwrite an existing timestamp, workouts dedup on id (id-less ones are dropped) and additive "
                "totals can only rise. The rebuild-a-day hook (merge_day_to_dynamo(monotonic_guard=False)) "
                "exists but no operator path calls it."
            ),
        },
    },
    "todoist": {
        "label": "Todoist",
        "checker_label": "Todoist tasks",
        "oauth": True,  # #1960: credentialed pull — auth can die, routes through auth_breaker
        "desc": "Tasks completed",
        "category": "Inputs",
        "behavioral": False,  # scheduled API pull
        # #471 (X-5): records are dated by completed DAY and ingestion runs 1x
        # daily, so the freshest record's age at its worst HEALTHY moment (just
        # before the next daily run, record dated the day before yesterday) is
        # ~62h. The old 48h threshold false-staled request-time surfaces (the
        # public board + MCP) ~14h every day; the paging alarm only stayed quiet
        # because its cron happened to sample outside the window. 72h is the
        # tightest bound that can't false-fire and still pages a real outage
        # within a day of the pipe breaking.
        "stale_hours": 72,
        "active_api": True,
        "probe_functions": (("todoist-data-ingestion", "Todoist"),),  # #4643: the daily boot probe's targets
        "expected_days": 7,
        "qa_tier": None,
        "method": "API pull, 1x daily (14:00 UTC)",
        "metrics": "Tasks completed",
        "posture": "portfolio",
        "raw_layout": {
            "prefix": "raw/todoist",
            "scheme": "date-tree",
            "filename": "YYYY-MM-DD.json",
            # Live-confirmed 2026-08-24 (DIL-028 reverify): 2026-05-01..05-16 remain
            # 'DD.json' (e.g. raw/todoist/2026/05/16.json), 2026-05-17 on is the new form.
            "filename_legacy": "DD.json",
            "note": "legacy — no user segment (X-9); 2026-05-17 SIMP-2 migration (ADR-056) flipped DD.json→YYYY-MM-DD.json, pre-migration objects are DD.json (#1256) — use raw_date_key_candidates() for historical dates.",
        },
    },
    "habitify": {
        "label": "Habitify",
        "checker_label": "Habitify habits",
        "oauth": True,  # #1960: credentialed pull — auth can die, routes through auth_breaker
        "desc": "Daily habit completions",
        "category": "Inputs",
        "behavioral": False,  # scheduled API pull writes a record daily
        "stale_hours": None,
        "active_api": True,
        "probe_functions": (("habitify-data-ingestion", "Habitify"),),  # #4643: the daily boot probe's targets
        "expected_days": 7,
        "qa_tier": "required",
        # cadence reason (internal, kept out of the published method text): kept hourly by decision (#3666 same-day freshness).
        # Per-habit notes + mood calls STOPPED 2026-10-17 (calls removed, not flagged), owner Q28 (#4644):
        # "yes, stop (2,928 calls/day for 0 notes)" — 0 notes in all 223 stored rows; run average was 36.5 s,
        # expected ~1 s. Supersedes the #422/#950 capture-channel reason. Rows written from this date carry no
        # `notes`/`mood`; earlier rows are untouched (#4641).
        "method": "API pull, hourly (24h)",
        "metrics": "Daily habit completions",
        "posture": "load-bearing",
        "raw_layout": {"prefix": "raw/matthew/habitify", "scheme": "date-tree", "filename": "YYYY-MM-DD.json"},
        # #914: the pull writes a record EVERY day (behavioral: False above is the
        # PIPE's classification) — presence must count only days he actually
        # completed a habit, or a total zero-completion stall reads as gap_days=0.
        "engagement_channel": {"label": "habits", "stale_days": 2, "presence_predicate": "habitify_completed"},
    },
    "macrofactor": {
        "label": "MacroFactor",
        "checker_label": "MacroFactor nutrition",
        "desc": "Nutrition log — manual end-of-day upload, ~24h behind by design",
        "category": "Manual logs",
        "behavioral": True,  # manual diary export — a skipped upload is a lapse
        "instrument_for": ("nutrition_coach",),  # #4217: the food log (behavioral — a lapse never darks Webb)
        # Manual-ish upload (not every day) — lenient threshold avoids
        # false-stale; the format-drift check is the real guard.
        "stale_hours": 96,
        "active_api": False,  # arrives via the Dropbox poller, not its own pull
        "expected_days": 6,
        "qa_tier": None,
        "method": "Manual CSV export via Dropbox poller, ~24h behind by design",
        "metrics": "Calories, macros, meals",
        "posture": "load-bearing",
        # #3571: EXPLICIT None, not an absent key. The facet was simply missing, which
        # reads identically to "nobody looked" — and because evidence_meta.js gates the
        # public "dark Nd" chip on the manual facet, the one load-bearing manual source
        # that had been dark for months was the one source that could not disclose it.
        # Whether 'dropbox' JOINS the #746 channel set ('hae'|'notion'|'mcp', Matthew's
        # decision) is an owner ruling, not an engineering one, and it is still open on
        # issue 3571 — so this records the honest state instead of pre-empting it.
        "capture_channel": None,
        "capture_channel_reason": (
            "2026-09-17: the Dropbox CSV drop is a manual capture channel in fact, but the #746 channel set "
            "('hae'|'notion'|'mcp') is an OWNER decision and whether 'dropbox' joins it is still open on "
            "issue 3571 (acceptance box 1). Until that ruling lands, macrofactor is deliberately NOT "
            "nudge-eligible and renders no 'dark Nd' chip — stated here rather than left as a missing key."
        ),
        # The facet said None ("CSVs land via the dropbox transport, not a raw/
        # archive") while macrofactor_lambda.archive_raw() has written a raw/ copy of
        # EVERY upload since 2026-02 — verified 2026-08-08: 48 objects under this
        # prefix. X-9's contract is that replay tooling READS the layout instead of
        # guessing, and a facet that denies a live archive is worse than a wrong one.
        # Documented, never moved (raw/* is delete-protected, ADR-046).
        "raw_layout": {
            "prefix": "raw/matthew/macrofactor",
            "scheme": "date-tree",
            "filename": "<uploaded-filename>.csv",
            # No per-day key exists: the YYYY/MM partition is the INGEST month (the
            # archive is stamped at upload time, not from the CSV's dates — one file
            # carries many days), and the leaf keeps whatever MacroFactor named the
            # export. raw_date_key() therefore raises on this source by design.
            "note": "ingest-month tree, uploaded filename as the leaf — one CSV holds many days, so there is no per-day key",
            # Each detected CSV format archives under its own subfolder (the nutrition
            # diary at the root). `unknown` is the #469 forensic path.
            "sub_layouts": {
                "workouts": {
                    "prefix": "raw/matthew/macrofactor/workouts",
                    "scheme": "date-tree",
                    "filename": "<uploaded-filename>.csv",
                },
                "daily_summary": {
                    "prefix": "raw/matthew/macrofactor/daily_summary",
                    "scheme": "date-tree",
                    "filename": "<uploaded-filename>.csv",
                },
                "unknown": {
                    "prefix": "raw/matthew/macrofactor/unknown",
                    "scheme": "date-tree",
                    "filename": "<uploaded-filename>.csv",
                    "note": "#469 forensic archive for an unrecognised export format, written just before the handler raises",
                },
                "exports": {
                    "prefix": "raw/matthew/macrofactor/exports",
                    "scheme": "date-tree",
                    "filename": "<uploaded-filename>.csv",
                    "note": "historical — written by the 2026-02 one-off backfill, not by the current lambda",
                },
            },
            # #3570: a further, no-user-segment predecessor generation — same X-9
            # family whoop/todoist/weather already carry — found live 2026-09-06 by
            # the raw-zone drift check, previously undocumented for this source.
            "unmodeled_legacy": {
                "dated": "2026-09-06",
                "prefix": "raw/macrofactor",
                "scheme": "date-tree",
                "filename": "<uploaded-filename>.csv",
                "note": "28 objects, written 2026-02-23..2026-03-07 (ingest-month content 2026-02..2026-03), "
                "live-confirmed via read-only aws s3 ls. Same X-9 no-user-segment predecessor shape as raw/whoop "
                "and raw/todoist; modeling a replay path is out of this Small story's scope. #3570.",
            },
        },
        # #914: the PRIMARY presence anchor — the daily-expected manual channel and
        # the first, most reliable thing to stop when routine breaks.
        # #5519: a row counts as LOGGING only when it holds diary entries — a summary-only stub
        # (`entries_count` 0, empty `food_log`: the app's pre-filled scheduled item, or an
        # emptied #4638 record) is the not-logged day, the same rule as every intake reader
        # (`health.nutrition_logging.is_stub`).
        "engagement_channel": {"label": "food", "stale_days": 2, "primary": True, "presence_predicate": "macrofactor_logged"},
        # #3252: the only source that records what he ate.
        "evidence_for": ("nutrition",),
        # #5097: the adaptive expenditure is a field feed — only the daily-summary export
        # carries it, the routine diary export does not, so `stale_hours` above (kept fresh
        # by the diary) cannot see it go dark. 7 days: the reconciliation reads it over the
        # 14-day loss-rate window and needs at least half of that window.
        "field_feeds": [
            {
                "key": "adaptive_expenditure",
                "label": "MacroFactor adaptive expenditure",
                "fields": ["expenditure_kcal"],
                "stale_days": 7,
                "manual": True,
                "note": "arrives only with the daily-summary export (the XLSX quick export, converted by dropbox-poll); the diary export carries no expenditure column",
            },
        ],
        # #4638: stated default (owner ruling pending). The diary export is a rolling 7-day window and
        # its date range is authoritative (macrofactor_lambda.absent_day_items).
        "upstream_changes": {
            "edits": "inside_window",
            "deletes": "inside_window",
            "window_days": 7,
            "standing": "stated_default",
            "note": (
                "Every diary upload re-writes each day it carries, so an edit propagates while the day is in "
                "the rolling 7-day export. A day emptied or deleted in the app is cleared once an upload "
                "carries rows on both sides of it: a stored day strictly inside the file's date range with no "
                "rows is replaced by an explicit empty, tombstoned record. A day older than the export window "
                "never changes; a daily-summary-format record is not touched by a diary import."
            ),
        },
    },
    "hevy": {
        "label": "Hevy",
        "checker_label": "Hevy strength sets",
        "oauth": True,  # #1960: credentialed pull — auth can die, routes through auth_breaker
        "desc": "Strength sets — logged when he lifts",
        "category": "Manual logs",
        "behavioral": True,  # a rest week must not read as an outage
        "instrument_for": ("physical_coach",),  # #4217: the lifting log (behavioral — a rest week never darks Reyes)
        "stale_hours": 7 * 24,
        "active_api": True,
        "probe_functions": (("hevy-backfill", "Hevy Poller"),),  # #4643: the daily boot probe's targets
        "expected_days": None,  # lifting is event-driven — gaps are training structure
        "qa_tier": None,
        # cadence reason (internal, kept out of the published method text): kept hourly by decision: cheap cursor first-page poll, walk-in workout same-day-visible (#4641, #3720)
        "method": "API-key pull, hourly (24h)",
        "metrics": "Strength sets, reps, load, rest times",
        "posture": "load-bearing",
        "raw_layout": {"prefix": "raw/hevy", "scheme": "flat-uuid", "note": "workout-UUID keyed, no date tree (X-9)"},
        # #914: lifting has legit rest days — lenient so a rest day never reads as
        # falling off (the interactive workout channel; macrofactor_workouts is a mirror).
        "engagement_channel": {"label": "training", "stale_days": 4},
        # #3252: strength sessions only. Hevy is ONE of three workout sources, which is
        # the whole point of the facet — Hevy-only evidence cannot carry "no training".
        "evidence_for": ("workout",),
        # #4638: the one source that already propagates at any age — the events feed carries
        # updates and deletes, and a delete writes a DELETE#WORKOUT#id tombstone that
        # hevy_common.resolve_tombstones() consumes (hevy_backfill_lambda, #475).
        "upstream_changes": {
            "edits": "any_age",
            "deletes": "any_age",
            "window_days": None,
            "standing": "stated_default",
            "note": "Hevy's events feed reports updated and deleted workouts at any age; deletes are tombstoned (#475).",
        },
        # #4643: opt-in provider reconciliation. Hevy's API has a one-call all-time count
        # (GET /v1/workouts/count) and no rate-limit degradation, so a daily compare of that
        # count with the stored, non-tombstoned DATE#…#WORKOUT# rows catches a drop the events
        # cursor walked past. hevy_backfill_lambda.reconcile, HevyReconciliation rule.
        "provider_reconcile": True,
    },
    "measurements": {
        "label": "Tape measure",
        "checker_label": "Tape measure check-ins",
        "desc": "Body measurements",
        "category": "Manual logs",
        "behavioral": True,
        "stale_hours": 60 * 24,  # 60 days — one missed session before alert
        "active_api": False,
        "expected_days": None,
        "qa_tier": None,
        "method": "Manual entry via MCP",
        "metrics": "Body tape measurements",
        "posture": "portfolio",
        "raw_layout": None,
        "capture_channel": "mcp",  # #746: entered by hand in an MCP conversation
    },
    # #3757: progress photos. Registered BEFORE the capture path exists, so no object is
    # ever written to a prefix `scripts/check_raw_zone_drift.py` does not know about — the
    # raw zone fractured into five generations precisely because prefixes appeared before
    # facets did (X-9/#498). Not monitored and not a freshness source: photos are a
    # deliberate weekly-ish act, and a missed week is a behavioural lapse rather than a
    # dead pipeline — the one thing a staleness alert must never conflate (#3720).
    "progress_photos": {
        "label": "Progress photos",
        "checker_label": "Progress photos",
        "desc": "Front / side / back body photos",
        "category": "Manual logs",
        "behavioral": True,
        "stale_hours": None,
        "freshness": False,
        "monitored": False,  # never paged, never on the public board — owner-only (Tier 2, #3757)
        # The registry feeds the PUBLIC data-source catalogue on averagejoematt.com
        # (scripts/v4_build_data_sources.py -> site/data/data_sources.json). A Tier-2
        # owner-only source must not advertise its own existence there, so it opts out the
        # same way the unprovisioned social channels do (#1669). Without this line the
        # catalogue would have carried a "Progress photos" row the day this merged.
        "catalog": False,
        "active_api": False,
        "expected_days": None,
        "qa_tier": None,
        "method": "Sent to the headcoach Telegram bot with a /progress caption",
        "metrics": "Body photos (owner-only; no public projection)",
        "posture": "portfolio",
        "capture_channel": "telegram",
        "raw_layout": {
            "prefix": "raw/matthew/progress_photos",
            "scheme": "date-tree",
            # #3758 corrected this from `<pose>.jpg`. Under `date-tree` the leaf sits in a
            # {YYYY}/{MM}/ directory, so a pose-only name gives three objects PER MONTH and
            # every week after the first silently overwrites the one before it — with no
            # error, in a source whose entire value is comparing two photos weeks apart.
            # The facet was written before a writer existed; the writer is what found it.
            "filename": "YYYY-MM-DD-<pose>.jpg",
        },
    },
    "food_delivery": {
        "label": "Food delivery",
        "checker_label": "Food delivery behavioral signal",
        "desc": "Delivery behavioral signal",
        "category": "Manual logs",
        "behavioral": True,
        # 14 days (was 90 — masked a 77-day gap, 2026-03-13 triage). Deliberately NOT a
        # `cadence_months` source although the upload is 6-monthly (#5006/#5108, owner ruling
        # 2026-10-23): this number is also how long the stored STREAK#current stays an honest
        # live-sounding claim after an upload (#2235), and a derived 6-month threshold would loosen
        # that. The 6-month UPLOAD cadence is the charter's `nutrition.food_delivery.upload_every_months`,
        # read by training.calibration_cadence's `food_delivery_upload` reminder row.
        "stale_hours": 14 * 24,
        "active_api": False,
        "expected_days": None,
        "qa_tier": None,
        "method": "Manual CSV upload every ~6 months (an upload ritual, paused between uploads; reminder via the calibration cadence)",
        "metrics": "Delivery-order behavioral signal (incl. longest-ever streak)",
        # PAUSED 2026-10-19 (#5108/#5006). Owner ruling 2026-10-23: it STAYS paused between uploads, so an
        # upload writes its rows but never un-pauses the source (the reminder, not a live read, is the ritual).
        # The evidence the pause was built on:
        # no delivery orders logged since 2026-03-28 (>200 days; the only S3 imports are the
        # 03-28 backfill CSVs). ADR-074 posture: off by design, shown as paused, never counted
        # stale, never a coach check-in context, no nudge, no "dark N days" stamp, and
        # get_food_delivery_streak_state returns None so the Nutrition-pillar modifier is neutral.
        # Data, raw prefix and the ingestion Lambda are untouched. Un-pause = delete `paused` and `paused_since` and restore `posture` to "portfolio".
        "paused": True,
        "paused_since": "2026-10-19",
        "posture": "paused",
        "raw_layout": None,
        "capture_channel": "mcp",  # #746: logged by hand in an MCP conversation
    },
    "garmin": {
        "label": "Garmin",
        "checker_label": "Garmin biometrics",
        "desc": "Garmin watch — delivered through Strava (direct API retired, ADR-074 amendment 2026-10-11)",
        "category": "Wearables",
        "behavioral": False,
        "stale_hours": None,
        # PAUSED 2026-06-03 — Garmin's anti-automation crackdown 429-blocks
        # server-side OAuth refresh from datacenter IPs. See ADR-074.
        "paused": True,
        # No active_api / best_effort: the direct function is retired (#4640), so the
        # pipeline-health probe has nothing to evaluate.
        "expected_days": 5,
        "qa_tier": None,  # paused sources render ⏸ from the paused flag
        "method": "Delivered through Strava — direct-API function retired 2026-10-11 (#4640, ADR-074)",
        "metrics": "Activities (via Strava)",
        # #3252: steps, and PAUSED (ADR-074) — the canonical stale-is-not-absent
        # case. A paused source cannot report, so it can neither confirm nor deny a
        # step absence; absence_sourcing returns `stale`, never `absent`, while it
        # is in a category denominator.
        "evidence_for": ("steps",),
        "posture": "paused",
        "raw_layout": {
            "prefix": "raw/matthew/garmin",
            "scheme": "date-tree",
            "filename": "YYYY-MM-DD.json",
            # Live-confirmed 2026-08-24 (DIL-028 reverify): 2026-05-01..05-03 remain
            # 'DD.json' (fetched by the pre-migration code, never touched since); 05-04 is
            # a genuine gap (no object either generation); 05-05..05-31 are ALL
            # 'YYYY-MM-DD.json' — including 05-05..05-16, which predate the 05-17 cutover
            # but were re-fetched by the NEW framework on 2026-05-19 (a post-migration
            # gap-fill) and so landed in the CURRENT format despite the date they name.
            # This is exactly why there is no `filename_legacy_cutover` date field: the
            # generation a historical date resolves to depends on when it was (re)written,
            # not what date it names.
            "filename_legacy": "DD.json",
            "note": "2026-05-17 SIMP-2 migration (ADR-056) flipped DD.json→YYYY-MM-DD.json mid-tree; frozen pre-migration objects remain (#1256) — use raw_date_key_candidates() for historical dates.",
            # #3570: a further, no-user-segment predecessor generation — same X-9
            # family whoop/todoist/weather already carry — found live 2026-09-06 by
            # the raw-zone drift check, previously undocumented for this source.
            "unmodeled_legacy": {
                "dated": "2026-09-06",
                "prefix": "raw/garmin",
                "scheme": "date-tree",
                "filename": "DD.json",
                "note": "1406 objects, all written 2026-02-23 (a one-time bulk historical import — content dates "
                "2022-04..2026-03), live-confirmed via read-only aws s3 ls. Same X-9 no-user-segment predecessor "
                "shape as raw/whoop and raw/todoist; modeling a replay path is out of this Small story's scope. #3570.",
            },
        },
        # TR-07 (#415): NO provider_reconcile facet — deliberate. Garmin is paused
        # (ADR-074, datacenter-IP 429 block) and even when live is capped at 4x/day
        # under the OAuth rate limit + best_effort. A reconciler would spend that
        # scarce request budget re-listing what ingestion already can't reliably
        # fetch, and would false-alarm on the accepted-degraded state. The honest
        # answer is DON'T reconcile — recorded as ADR-123. Revisit only if Garmin
        # ingestion itself is restored to a healthy cadence.
    },
    "notion": {
        "label": "Notion",
        "checker_label": "Notion journal",
        # Owner ruling 2026-11-06: "Remove the Notion Journal source from public data_sources.json." The journal
        # is private activity; the public catalogue (data_sources.json, stack.json, /gear/, the method page)
        # does not name it. It is still ingested, frozen-checked and read by the owner's tools.
        "catalog": False,
        "oauth": True,  # #1960: credentialed pull — auth can die, routes through auth_breaker
        "desc": "Journal entries",
        "category": "Inputs",
        "behavioral": True,  # journaling is the behavior
        # #746: derived from the real journaling cadence in DDB — distinct entry
        # days over Feb–May 2026 (…03-29, 04-01, 04-04, 05-02, 05-03, 05-16, 05-25)
        # show a median gap of ~9-10 days with occasional ~26-28d stretches.
        # 14 days is the "it's been about two weeks" mark the evening nudge uses
        # for its gentle mention — lenient enough not to nag a normal fortnight
        # gap. behavioral + monitored:False, so this NEVER pages; the threshold
        # only drives the kind nudge (#746) and the public "dark N days" stamp.
        "stale_hours": 14 * 24,
        "capture_channel": "notion",
        # Visible to the operator MCP view only — never paged, not on the
        # public board (the board mirrors the checker's monitored set).
        "monitored": False,
        "active_api": True,
        "probe_functions": (
            ("notion-journal-ingestion", "Notion"),
            ("journal-enrichment", "Journal Enrichment"),
            # Q39: the three feeds that owned this probe are retired (paused), and a paused source is never
            # invoked; social-enrichment is still scheduled daily, so a live source carries its probe.
            ("social-enrichment", "Social Enrichment"),
        ),  # #4643: the daily boot probe's targets
        "expected_days": 5,
        # was checked as a phantom "journal" partition in qa_smoke — the real
        # partition is notion (X-10; the check is warn-only either way).
        "qa_tier": "optional",
        # cadence reason (internal, kept out of the published method text): was hourly; 0 of 252 runs found a page (#4641).
        # Journal stays a channel at 3/day by the owner's word, Q33 2026-10-17 (#4644): "yes, keep polling at 3/day
        # (already cut)" — no further cadence change.
        "method": "API pull (journal database), 3x daily",
        "metrics": "Journal entries — the subjective layer",
        "posture": "portfolio",
        # #476/X-7: raw archive added — date-tree with a per-page suffix
        # (raw/matthew/notion/YYYY/MM/DD-<page_id>.json), since a day holds many entries.
        "raw_layout": {
            "prefix": "raw/matthew/notion",
            "scheme": "date-tree",
            "filename": "DD-<page_id>.json",
            "note": "per-page filename, not a plain date",
        },
        # #914: journaling is inherently intermittent — lenient tolerance. (Presence's
        # 4d "quiet" mark is narrative-only and deliberately tighter than the 14d
        # evening-nudge threshold above — different surface, different kindness.)
        "engagement_channel": {"label": "journal", "stale_days": 4},
        # #3252: the journal database is the only place an entry lands.
        "evidence_for": ("journal",),
    },
    # ── #1669 (epic #1668): inbound social ingestion — YouTube, the reference source.
    #    Modelled on `notion` (a behavioral, API-pulled, many-items-per-day source), but
    #    registry-resident for FACETS ONLY until the owner provisions the channel id
    #    (life-platform/youtube secret `channel_id` or YOUTUBE_CHANNEL_ID env). Keeping
    #    freshness:False + monitored:False + active_api:False keeps a not-yet-provisioned
    #    source off every freshness/QA/liveness surface (so it can't false-page while it
    #    has no data); flip active_api:True (and drop freshness:False) once the channel id
    #    is live and the first videos land. The raw_layout IS live from day one because
    #    the ingestion Lambda writes per-post raw archives immediately.
    "youtube": {
        "label": "YouTube",
        "checker_label": "YouTube posts",
        "desc": "Inbound social — Matthew's own YouTube videos (public voice)",
        "category": "Inputs",
        "behavioral": True,  # public posting is the behavior
        "social_channel": True,  # #2806/#2807/#2808: registry vocabulary for social/broadcast channels
        "stale_hours": None,
        "paused": True,  # Q39 tombstone: the entry stays, reported paused, never counted stale
        "freshness": False,  # registry-resident until the channel id is provisioned (#1669)
        "monitored": False,  # never paged; not on the public board yet
        "active_api": False,  # keyless RSS pull; flip True once the channel id is live
        "probe_functions": (("youtube-social-ingestion", "YouTube"),),  # #4643: the daily boot probe's targets
        "expected_days": None,  # sporadic — not a reconciliation source
        "qa_tier": None,
        # RETIRED schedule, owner Q39 2026-10-17 (#4644): "no — retire the three schedules". 0 rows in 756 scheduled runs across the three feeds
        # (#4641); the function stays deployed, invokable by hand, until accounts exist.
        "method": "Schedule retired 2026-10-17 (Q39) — no scheduled pull; function kept, invoke by hand if an account is provisioned",
        "metrics": "Video posts — the outbound public voice, ingested back in",
        "posture": "paused",
        # #1682 follow-up: deliberately NO capture_channel. YouTube is a scheduled,
        # keyless RSS pull with no human in the capture loop — per this registry's
        # contract (see the capture_channel doc above) an automatic pipe must not
        # carry one. A stray capture_channel here mislabelled youtube as a manual
        # "you forgot to log" source in evening nudges / coach check-ins / the data
        # API, and tripped test_capture_channels_are_matthews_four.
        # Not on the public /data/ + gear catalogues yet — the source is wired but
        # awaits owner channel-id provisioning + the S4 display story (epic #1668).
        "catalog": False,
        # Suffixed per-post layout (many videos per day) — mirrors the notion per-page
        # archive. The ingestion Lambda writes one file per video; the framework also
        # writes an incidental per-day feed snapshot (audit copy) under the same tree.
        "raw_layout": {
            "prefix": "raw/matthew/youtube",
            "scheme": "date-tree",
            "filename": "YYYY-MM-DD-<video_id>.json",
            "note": "per-post filename (many videos per day); a per-day feed snapshot (YYYY-MM-DD.json) is also written for audit",
        },
    },
    # ── #1676 (epic #1668): inbound social ingestion — Bluesky, extending the youtube
    #    reference source (#1669) to a second open platform. Same registry-resident,
    #    facets-only shape until the owner provisions the handle (life-platform/bluesky
    #    secret `handle` or BLUESKY_HANDLE env). Keeping freshness:False +
    #    monitored:False + active_api:False keeps a not-yet-provisioned source off every
    #    freshness/QA/liveness surface; flip active_api:True (and drop freshness:False)
    #    once the handle is live and the first posts land. The raw_layout IS live from
    #    day one because the ingestion Lambda writes per-post raw archives immediately.
    "bluesky": {
        "label": "Bluesky",
        "checker_label": "Bluesky posts",
        "desc": "Inbound social — Matthew's own Bluesky posts (public voice)",
        "category": "Inputs",
        "behavioral": True,  # public posting is the behavior
        "social_channel": True,  # #2806/#2807/#2808: registry vocabulary for social/broadcast channels
        "stale_hours": None,
        "paused": True,  # Q39 tombstone: the entry stays, reported paused, never counted stale
        "freshness": False,  # registry-resident until the handle is provisioned (#1676)
        "monitored": False,  # never paged; not on the public board yet
        "active_api": False,  # keyless public AppView pull; flip True once the handle is live
        "probe_functions": (("bluesky-social-ingestion", "Bluesky"),),  # #4643: the daily boot probe's targets
        "expected_days": None,  # sporadic — not a reconciliation source
        "qa_tier": None,
        # RETIRED schedule, owner Q39 2026-10-17 (#4644): "no — retire the three schedules". 0 rows in 756 scheduled runs across the three feeds
        # (#4641); the function stays deployed, invokable by hand, until accounts exist.
        "method": "Schedule retired 2026-10-17 (Q39) — no scheduled pull; function kept, invoke by hand if an account is provisioned",
        "metrics": "Posts — the outbound public voice, ingested back in",
        "posture": "paused",
        # Deliberately NO capture_channel — same #1682 rationale as youtube: a
        # scheduled, keyless pull with no human in the capture loop must not carry
        # one (would mislabel it a manual "you forgot to log" source).
        # Not on the public /data/ + gear catalogues yet — the source is wired but
        # awaits owner handle provisioning + the S4 display story (epic #1668).
        "catalog": False,
        # Suffixed per-post layout (many posts per day) — mirrors youtube.
        "raw_layout": {
            "prefix": "raw/matthew/bluesky",
            "scheme": "date-tree",
            "filename": "YYYY-MM-DD-<post_id>.json",
            "note": "per-post filename (many posts per day); a per-day feed snapshot (YYYY-MM-DD.json) is also written for audit",
        },
    },
    # ── #1676 (epic #1668): inbound social ingestion — Mastodon, extending the youtube
    #    reference source (#1669) to a third open platform (alongside bluesky). Same
    #    registry-resident, facets-only shape until the owner provisions the instance +
    #    handle (life-platform/mastodon secret `instance`/`handle` or
    #    MASTODON_INSTANCE/MASTODON_HANDLE env). Keeping freshness:False +
    #    monitored:False + active_api:False keeps a not-yet-provisioned source off every
    #    freshness/QA/liveness surface; flip active_api:True (and drop freshness:False)
    #    once the account is live and the first posts land. The raw_layout IS live from
    #    day one because the ingestion Lambda writes per-post raw archives immediately.
    "mastodon": {
        "label": "Mastodon",
        "checker_label": "Mastodon posts",
        "desc": "Inbound social — Matthew's own Mastodon posts (public voice)",
        "category": "Inputs",
        "behavioral": True,  # public posting is the behavior
        "social_channel": True,  # #2806/#2807/#2808: registry vocabulary for social/broadcast channels
        "stale_hours": None,
        "paused": True,  # Q39 tombstone: the entry stays, reported paused, never counted stale
        "freshness": False,  # registry-resident until the instance/handle is provisioned (#1676)
        "monitored": False,  # never paged; not on the public board yet
        "active_api": False,  # keyless public REST pull; flip True once the account is live
        "probe_functions": (("mastodon-social-ingestion", "Mastodon"),),  # #4643: the daily boot probe's targets
        "expected_days": None,  # sporadic — not a reconciliation source
        "qa_tier": None,
        # RETIRED schedule, owner Q39 2026-10-17 (#4644): "no — retire the three schedules". 0 rows in 756 scheduled runs across the three feeds
        # (#4641); the function stays deployed, invokable by hand, until accounts exist.
        "method": "Schedule retired 2026-10-17 (Q39) — no scheduled pull; function kept, invoke by hand if an account is provisioned",
        "metrics": "Posts — the outbound public voice, ingested back in",
        "posture": "paused",
        # Deliberately NO capture_channel — same #1682 rationale as youtube.
        # Not on the public /data/ + gear catalogues yet — the source is wired but
        # awaits owner instance/handle provisioning + the S4 display story (epic #1668).
        "catalog": False,
        # Suffixed per-post layout (many posts per day) — mirrors youtube/bluesky.
        "raw_layout": {
            "prefix": "raw/matthew/mastodon",
            "scheme": "date-tree",
            "filename": "YYYY-MM-DD-<post_id>.json",
            "note": "per-post filename (many posts per day); a per-day feed snapshot (YYYY-MM-DD.json) is also written for audit",
        },
    },
    # #1677 (epic #1668): the closed platforms — X, Instagram, TikTok. Paste-only, no
    # token; their entries and the rationale live in source_registry_closed_social.py,
    # spliced in here so SOURCE_REGISTRY stays the one dict every consumer reads.
    **CLOSED_SOCIAL_PASTE_SOURCES,
    "weather": {
        "label": "Weather",
        "checker_label": "Weather",
        "desc": "Seattle daily weather",
        "category": "Inputs",
        # #470: scheduled API pull, no participation required — infra, so an
        # outage pages instead of hiding behind a shrugged-off "logging lapse".
        # Was freshness: False (registry-resident for facets only, like
        # supplements/dropbox below) — a dead weather pipe was invisible on
        # every surface (checker/board/MCP). Default 48h threshold comfortably
        # covers the 2x-daily cron without false-staling.
        "behavioral": False,
        "stale_hours": None,
        "active_api": True,
        "probe_functions": (("weather-data-ingestion", "Weather"),),  # #4643: the daily boot probe's targets
        "expected_days": 7,
        "qa_tier": None,
        "method": "Open-Meteo API pull, 2x daily",
        "metrics": "Temperature, precipitation, daylight, conditions, sunrise/sunset, AQI",
        "posture": "portfolio",
        "raw_layout": {
            "prefix": "raw/weather",
            "scheme": "date-tree",
            "filename": "YYYY-MM-DD.json",
            "note": (
                "legacy layout — no user segment (X-9). Gap 2026-03-10 → 2026-08 (#1949): the "
                "03-09 IAM migration dropped the role's PutObject grant and the framework "
                "swallowed the AccessDenied; grant restored + failure unswallowed 2026-08-02. "
                "The gap is refetchable from Open-Meteo's archive API if ever needed (DDB was "
                "never affected)."
            ),
        },
    },
    # ── #498: registry-resident for facets only — freshness: False keeps every
    #    existing freshness surface (checker / public board / MCP view) unchanged. ──
    "supplements": {
        "label": "Supplements",
        "checker_label": "Supplements",
        "desc": "Supplement & medication log",
        "category": "Manual logs",
        "behavioral": True,
        "stale_hours": None,
        "freshness": False,
        "active_api": False,
        "expected_days": 7,
        "qa_tier": "optional",
        "method": "Habitify bridge (name-mapped habits)",
        "metrics": "Supplement & medication adherence",
        "posture": "load-bearing",  # medication-safety — never hide (ADR-077 dec A)
        "raw_layout": None,
    },
    # ── #3669: the clinical panel, registered ─────────────────────────────────────
    # 9 live DATE# records (2019-05-01 … 2026-04-03, read-only query 2026-09-17) plus a
    # PROVIDER#function_health#2025-spring row, carrying biomarkers, ASCVD 10-year risk,
    # clinician notes, the Galleri key and a biological-age delta. Until this entry the
    # partition was ABSENT from the registry that every freshness, staleness, coach-
    # inventory and MCP surface derives from — invisible to all of them — while
    # `/api/status` carried its own `DUE_MONTHS = {"labs": 6, …}`. A `raw_layout`-shaped
    # note existed in NON_INGESTION_RAW_PREFIXES, which is exactly why
    # scripts/check_raw_zone_drift.py passed over the gap: describing where the PDFs land
    # is not declaring a cadence, and a raw-layout facet is not a registry entry.
    # Owner ruling 2026-09-06: "labs i just do every 6 months or so and upload."
    "labs": {
        "label": "Blood labs",
        "checker_label": "Blood labs",
        "desc": "Blood biomarker panels — drawn and uploaded roughly every 6 months",
        "category": "Clinical",
        "behavioral": True,  # a draw happens when he books one; silence is never breakage
        "instrument_for": ("labs_coach",),  # #4217: the blood panel (behavioral, ~6-month cadence — never darks Okafor)
        "cadence_months": 6,  # THE cadence — `stale_hours` below is DERIVED from it
        "stale_hours": None,  # computed by _derive_cadence_stale_hours(); never typed here
        # freshness: False — DELIBERATE, and the reason is the instrument's own design.
        # freshness_checker_lambda's early-warning tier is a GLOBAL 24h constant
        # (WARNING_HOURS), so a source whose healthy state is ~4,000 hours old would sit
        # permanently 🟡 and put a permanent +1 floor under the WarningSourceCount metric —
        # an early-warning count that can never read 0 is the "train the operator to ignore
        # it" failure this module's own header was written about. The cadence is enforced
        # where an episodic cadence belongs: `/api/status`'s manual due-date panel, which
        # since #3669 derives its months from `due_months()` here. `availability_facet()`
        # also now reports labs LAGGING BY DESIGN, so a coach narrative can no longer read
        # a 5-month-old panel as a sync failure.
        "freshness": False,
        "active_api": False,
        "expected_days": None,  # episodic — a week with no draw is not a gap
        "qa_tier": None,
        "method": "Manual upload of the lab PDF/report after each draw (~6-month cadence) via scripts/ingest_lab_report.py",
        "metrics": "Blood biomarkers (episodic panels), ASCVD 10-year risk, clinician notes",
        "posture": "load-bearing",  # clinical truth — the deepest evidence the platform holds
        # #3571: manual-by-method, so the explicit answer is required rather than optional.
        "capture_channel": None,
        "capture_channel_reason": (
            "2026-09-17: a lab upload is manual capture, but the #746 channel set "
            "('hae'|'notion'|'mcp') is an OWNER decision and whether a direct-upload channel joins it is the "
            "same open ruling as 'dropbox' on issue 3571. Nudge-eligibility for a 6-month clinical cadence is "
            "also a separate question from the daily manual channels the nudge was built for — a 'you have not "
            "uploaded labs' nudge on day 3 of 180 would be noise. Stated, not left as a missing key."
        ),
        "raw_layout": {
            "prefix": "raw/matthew/labs",
            "scheme": "date-folder",
            "filename": "<draw-date>/<document>.pdf|.md",
            "note": (
                "one folder per DRAW DATE holding N documents (the PDF plus a markdown transcription). Written by "
                "scripts/ingest_lab_report.py (#4639: archive-first, then one DDB row with `provenance`) — not by "
                "any lambda in this file. 7 objects live-confirmed 2026-09-06 (#3570), all under one dated folder. "
                "DEXA documents have their own prefix since #4639 (raw/matthew/dexa, the `dexa` entry below) — a "
                "2026-09-06 note claimed they lived here; the live listing on 2026-10-17 held none. No per-day key: "
                "raw_date_key() raises for a non-date-tree scheme by design."
            ),
        },
    },
    # ── #4639 (epic #4625): dexa joins the registry — the #3669 residual, paid when the writer arrived.
    # Owner ruling 2026-10-17 (Q37 on #4644): a repeatable upload -> review -> store path for labs
    # and DEXA. `scripts/ingest_lab_report.py dexa` is that writer; a partition with a writer and a
    # cadence is a source, so the dated UNREGISTERED_PARTITIONS disposition and the serving-layer
    # `_DUE_MONTHS_UNREGISTERED["dexa"]` literal both retire here (the registry owns the number).
    "dexa": {
        "label": "DEXA",
        "checker_label": "DEXA scan",
        "desc": "Body-composition scans — a DXA scan about every 12 weeks, uploaded after each visit",
        "category": "Clinical",
        "behavioral": True,  # a scan happens when he books one; silence is never breakage
        # no `instrument_for`: physical_coach reads body composition but is not darked by a quarterly scan cadence (#4217 is for sensors)
        # #5061: 3 months = the charter's `calibration.dexa.every_weeks_approx` (12 weeks, owner rulings 2026-10-18) in this
        # registry's 30-day months (84 d -> 3). It was 12 MONTHS, so /api/status said "next due Mar 2027" while the owner-only
        # calibration prompt said overdue since June: two due dates for one scan. tests/test_calibration_cadence_5061.py holds the pair equal.
        "cadence_months": 3,  # THE cadence — `stale_hours` is DERIVED from it (same rule as labs)
        "stale_hours": None,  # computed by _derive_cadence_stale_hours(); never typed here
        # freshness: False for the same reason as labs — a ~2,200-hour healthy state would sit
        # permanently 🟡 under the checker's global 24h warning tier. The cadence is enforced
        # where an episodic cadence belongs: /api/status's due-date panel via due_months().
        "freshness": False,
        "active_api": False,
        "expected_days": None,  # episodic — a week with no scan is not a gap
        "qa_tier": None,
        "method": "Manual upload of the scan report after each visit (~12-week cadence) via scripts/ingest_lab_report.py",
        "metrics": "Body composition (lean/fat mass, body fat %, visceral fat), bone density, segmental and limb detail",
        "posture": "load-bearing",  # the body-composition truth Withings trends against
        # #3571: manual-by-method, so the explicit answer is required rather than optional.
        "capture_channel": None,
        "capture_channel_reason": (
            "2026-10-17: a scan upload is manual capture (about every 12 weeks since the 2026-10-18 charter, #5061); the #746 "
            "channel set ('hae'|'notion'|'mcp') is an OWNER decision (the same open ruling as labs on issue 3571). The due-date "
            "nudge is the owner-only calibration prompt (training.calibration_cadence), not a capture channel. Stated, not left as a missing key."
        ),
        "raw_layout": {
            "prefix": "raw/matthew/dexa",
            "scheme": "date-folder",
            "filename": "<scan-date>/<document>.pdf",
            "note": (
                "one folder per SCAN DATE holding the scan report(s), archived by scripts/ingest_lab_report.py "
                "BEFORE the DDB row is written (#4639). New prefix on 2026-10-17 — 0 objects until the next scan; "
                "the two stored scans (2025-05-10, 2026-03-30) predate the path and their reports are the owner's "
                "to back-archive or record as unavailable (the issue's last box). No per-day key: raw_date_key() "
                "raises for a non-date-tree scheme by design."
            ),
        },
    },
    "dropbox": {
        "label": "Dropbox poller",
        "checker_label": "Dropbox poll",
        "oauth": True,  # #1960: credentialed pull — auth can die, routes through auth_breaker
        "desc": "MacroFactor CSV transport",
        "category": "Inputs",
        "behavioral": False,
        "stale_hours": None,
        "freshness": False,
        "partition": False,  # a transport pipe — its tracker partition is SYSTEM_STATE
        "active_api": True,
        "probe_functions": (("dropbox-poll", "Dropbox Poll"),),  # #4643: the daily boot probe's targets
        "expected_days": None,
        "qa_tier": None,
        # cadence reason (internal, kept out of the published method text): was every 30 min; 6 of 672 polls found a file (#4641)
        "method": "Dropbox API poll every 2 hours (MacroFactor CSV transport)",
        "metrics": None,
        "posture": "load-bearing",  # nutrition's transport
        "raw_layout": None,
    },
}

# ── #3669: an episodic cadence is declared ONCE, in months ────────────────────────
# A "month" here is 30 days — the convention `/api/status`'s manual due-date panel has
# always used (`due_date = last + timedelta(days=due_mo * 30)`), kept identical so the
# derivation changes no reader-facing date.
DAYS_PER_CADENCE_MONTH = 30


def _derive_cadence_stale_hours() -> None:
    """Fill `stale_hours` from `cadence_months` on every source that declares one.

    DERIVED, not restated. Two numbers for one cadence is precisely the drift #3669
    closes — `DUE_MONTHS["labs"] = 6` in the serving layer and a staleness threshold in
    the registry could disagree, and nothing would say so. The dict literal above cannot
    reference a sibling key, so the computation happens here, once, immediately after it;
    any `stale_hours` typed alongside a `cadence_months` is overwritten, never honoured.
    """
    for row in SOURCE_REGISTRY.values():
        months = row.get("cadence_months")
        if months is not None:
            row["stale_hours"] = int(months) * DAYS_PER_CADENCE_MONTH * 24


_derive_cadence_stale_hours()


# ── #3669: retired sources — a claim the live table can CONTRADICT ────────────────
# A source that is dead is not the same as a source that was never registered, and the
# difference has to be written down or the next audit rediscovers it. Each entry is a
# dated ruling with the evidence it rests on.
#
# The guard (`tests/test_source_registry_coverage_3669.py`) treats a retirement as a
# FALSIFIABLE claim: a retired key that shows up in the live pk-family census reds, so
# "retired" can never quietly become "actually still writing".
RETIRED_SOURCES: dict[str, dict[str, Any]] = {
    "inbound_email": {
        "dated": "2026-09-06",
        "owner_ruling": "agree on inbound email, i dont know what that is really",
        "reason": (
            "SES receiving setup residue, retired rather than registered. Evidence: ZERO DynamoDB rows in its "
            "entire life (no SOURCE#inbound_email family in the live pk census, re-confirmed 2026-09-17), and "
            "8 S3 objects total — the SAME 4 written twice by the old and new raw layouts "
            "(raw/inbound_email/ 2026-02-27, raw/matthew/inbound_email/ 2026-03-08), one of which is literally "
            "AMAZON_SES_SETUP_NOTIFICATION. Nothing has arrived in six months and the owner did not recognise "
            "the name. #3669."
        ),
        "raw_prefixes": ("raw/inbound_email", "raw/matthew/inbound_email"),
        "code_reference": (
            "lambdas/emails/insight_email_parser_lambda.py builds `raw/inbound_email/{messageId}` as its "
            "SES-direct-invocation fallback key. That reference is NOT removed: the insight-reply loop "
            "(reply to any platform email -> SES -> S3 -> parser) is live and writes its output to "
            "USER#matthew#SOURCE#insights, a different, healthy partition (1,505 rows). What is retired is the "
            "idea that `inbound_email` is a DATA SOURCE with a cadence — it is a landing prefix for a message "
            "the parser consumes, and it has never normalized a metric."
        ),
        "s3_disposition": (
            "The 8 objects are NOT deleted and cannot be: raw/* is delete-protected by bucket policy "
            "(ADR-032/033/046) for exactly this principal. This entry IS the tombstone — the durable, dated "
            "record that the prefix is dead, which is the only tombstone available."
        ),
    },
}


# ── #3669: live SOURCE# partitions that are deliberately NOT registry sources ─────
# THE SET this issue closes. `SOURCE_REGISTRY` is the derivation point for how a source
# arrives, how often, and how stale is too stale — so a live `USER#…#SOURCE#<x>`
# partition that is absent from it is invisible to every derived check. The 2026-09-06
# ingestion audit named four such partitions; the live pk-family census run for #3669
# (2026-09-17, 99 families / 44,543 items; re-measured 2026-09-22 after `qa_hook_matrix` joined the
# census) measured 84 live SOURCE# families, of which 68
# had no registry entry — the audit's set was scoped to ingestion-shaped names and missed
# the rest.
#
# Most of those 67 need no entry and no exemption, and saying so is a DERIVATION rather
# than a list: a partition `phase_taxonomy` classifies EXPERIMENT_SCOPED or SYSTEM_STATE
# is written BY the platform (compute output, caches, ledgers, tracker rows). It has no
# capture cadence to declare and no staleness a freshness checker could enforce — the
# class IS its disposition. See `unregistered_source_partitions()`.
#
# What is left is this dict: live partitions in the CAPTURED classes (raw_timeseries /
# cross_phase) that still are not ingestion sources. Each carries a dated reason naming
# WHAT WRITES IT, because "I could not find a writer" is not evidence there isn't one.
UNREGISTERED_PARTITIONS: dict[str, dict[str, str]] = {
    # "dexa" LEFT this dict in #4639 (2026-10-17): it is a SOURCE_REGISTRY source now, with
    # `cadence_months` (3 since #5061) and a writer (scripts/ingest_lab_report.py) — the #3669 residual.
    "genome": {
        "dated": "2026-09-17",
        "reason": (
            "SNP clinical interpretations, 111 rows (GENE# sort keys). A ONE-OFF import, not a recurring "
            "source: there is no cadence to declare and no staleness that could mean anything — /api/status "
            "models it as category 'onetime' (green once data exists, blue before). Tier-2 owner-only "
            "(#1943), read by web/site_api_biomarkers.py and health/genome_coaching.py, written by no lambda."
        ),
    },
    "chronicling": {
        "dated": "2026-09-17",
        "reason": (
            "Pre-platform habit history, 16 rows. A FROZEN archive with no writer — imported once, read by "
            "mcp/helpers.py (habit source-of-truth) and emails/monthly_digest_lambda.py. Already public as "
            "posture 'archive' in site/data/data_sources.json. Nothing can go stale that nothing writes."
        ),
    },
    "calibration": {
        "dated": "2026-09-17",
        "reason": (
            "Forecast-calibration records, 2,479 rows, written by compute/forecast_engine_lambda.py and "
            "compute/hypothesis_engine_lambda.py (read by experiment/prereg_voids.py). Platform-derived "
            "grading of the platform's own predictions — cross_phase because calibration must survive a "
            "reset (ADR-105), not because anything captures it."
        ),
    },
    "coach_corrections": {
        "dated": "2026-09-17",
        "reason": (
            "6 rows, written by coach/coach_corrections.py — the owner's corrections to coach output, "
            "captured through the coach surface itself, not through an ingestion pipe. cross_phase because a "
            "correction outlives the cycle it was made in."
        ),
    },
    "day_grade": {
        "dated": "2026-09-17",
        "reason": (
            "1,147 rows, written by compute/daily_metrics_compute_lambda.py and "
            "compute/daily_insight_compute_lambda.py. A DERIVED daily grade over sources that ARE registered; "
            "its freshness is the freshness of its inputs plus its own cron, both already monitored."
        ),
    },
    "effect_fits": {
        "dated": "2026-09-17",
        "reason": (
            "1 row, written by experiment/effect_fitter.py — stored curve fits (ADR-105) over sources that ARE "
            "registered. Derived output, not captured data: nothing arrives from outside, so there is no cadence "
            "to declare and staleness would only restate its inputs."
        ),
    },
    "evening_ritual": {
        "dated": "2026-09-17",
        "reason": (
            "1 row (DATE#2026-07-29). Written by web/site_api_social_engage.py — the reader-facing one-tap "
            "connection widget (ADR-124), read by web/site_api_fulfillment.py and emails/evening_nudge_lambda.py. "
            "An interactive site write, not an ingested feed: there is no vendor to break and no cadence to "
            "enforce, and its ONE row is itself the honest answer about how much the widget is used."
        ),
    },
    "flourishing": {
        "dated": "2026-09-17",
        "reason": (
            "22 rows, written by health/flourishing.py + health/fulfillment_index.py from journal enrichment "
            "(ingestion/journal_enrichment_lambda.py). A derived wellbeing index over notion/journal data that "
            "IS registered."
        ),
    },
    "macrofactor_meals": {
        "dated": "2026-09-17",
        "reason": (
            "780 rows, written by health/meal_projection.py — a PROJECTION of the registered `macrofactor` "
            "source into per-meal records. Its staleness is macrofactor's staleness; a second registry entry "
            "would mint a second, disagreeable answer to one question."
        ),
    },
    "macrofactor_workouts": {
        "dated": "2026-09-17",
        "reason": (
            "431 rows, written by ingestion/macrofactor_lambda.py from the same Dropbox CSV drop as "
            "`macrofactor`. A FROZEN pre-Hevy strength archive (public posture 'archive' in "
            "site/data/data_sources.json); the live strength source is `hevy`, which is registered."
        ),
    },
    "milestones": {
        "dated": "2026-09-17",
        "reason": (
            "30 rows, written by health/milestone_ledger.py via compute/daily_metrics_compute_lambda.py — "
            "derived achievement records over registered sources, cross_phase so a reset cannot erase what "
            "was earned."
        ),
    },
    "platform_memory": {
        "dated": "2026-09-17",
        "reason": (
            "48 rows, written by ai/platform_memory.py (and consumed by daily_insight/weekly_plate/"
            "failure_pattern compute). The platform's own memory store — the one partition phase_taxonomy "
            "classifies PER CATEGORY at classify() time rather than in SOURCE_CLASS, so it has no single "
            "class to disposition it by. Written by the platform, never captured from outside."
        ),
    },
    "recall_embeddings": {
        "dated": "2026-09-17",
        "reason": (
            "944 rows, written by ai/semantic_recall.py — vector embeddings computed over content the "
            "platform already holds. Derived; cross_phase so recall survives a reset."
        ),
    },
    "sick_days": {
        "dated": "2026-09-17",
        "reason": (
            "8 rows, written by health/sick_day_checker.py and mcp/tools_sick_days.py — episodic illness "
            "marks captured in conversation. Their absence is the healthy state, so no cadence and no "
            "staleness threshold could be honest: a stale sick_days partition means he has not been ill."
        ),
    },
    "subscribers": {
        "dated": "2026-09-17",
        "reason": (
            "3 rows, written by web/email_subscriber_lambda.py + the social-ladder endpoints. Reader "
            "audience state, not a health data source; its liveness question is the subscribe endpoint's, "
            "which has its own checks."
        ),
    },
    "time_affluence": {
        "dated": "2026-09-17",
        "reason": (
            "22 rows, written by health/time_affluence.py (#1408) — a weekly derived Time-Affluence proxy "
            "(PROXY#/EDGE#) plus its probe, computed from todoist/calendar data that is already registered."
        ),
    },
    "training_notes": {
        "dated": "2026-09-17",
        "reason": (
            "43 rows, written by training/training_notes.py + training_notes_llm.py — the DERIVED note layer "
            "over hevy. #3768 already gave this layer its own dead-man in freshness_checker_lambda (it was "
            "dark for weeks while hevy reported fresh), which is the right instrument for a derived layer; a "
            "registry entry would duplicate it."
        ),
    },
    "training_reference": {
        "dated": "2026-09-17",
        "reason": (
            "14 rows, written by compute/episode_detect_lambda.py — reference episodes derived from the "
            "registered training sources, kept cross_phase so comparisons outlive a cycle."
        ),
    },
    "weight_episodes": {
        "dated": "2026-09-17",
        "reason": (
            "29 rows, written by compute/episode_detect_lambda.py — detected weight episodes derived from "
            "the registered `withings` source. Derived, cross_phase."
        ),
    },
    # ── #5524: the seven SOURCE# partitions the first census refresh since 2026-09-22 found with no
    # disposition. Row counts are deliberately NOT stated for the owner-only ones: a count of a private
    # partition is activity metadata, and this file is public.
    "checkin_intake_pairs": {
        "dated": "2026-11-10",
        "reason": (
            "Written by health/checkin_intake_pairs.write_day from compute/scenario_explorer_lambda.py — the weekly "
            "pairing of the owner's evening check-in with the same days' intake (#5106). DERIVED from registered "
            "inputs on a compute cron; no vendor feed, so no cadence of its own. TIER_OWNER_ONLY."
        ),
    },
    "clinical": {
        "dated": "2026-11-10",
        "reason": (
            "The owner clinical record: owner-written via scripts/load_clinical_record.py --apply; no lambda writes "
            "it (ADR-155 amendment, 2026-10-12). Documents arrive when a clinician produces one — there is no "
            "cadence a staleness check could hold. TIER_INTERNAL; raw documents are NON_INGESTION_RAW_PREFIXES."
        ),
    },
    "journal_quotes": {
        "dated": "2026-11-10",
        "reason": (
            "Consent records for journal lines the owner marks for publication, written by the MCP journal tool "
            "(mcp/tools_journal.py through content/journal_quotes.py's mark-time gate). An owner ACT, not a feed: "
            "nothing arrives on a schedule, so a staleness threshold would only measure how often he chooses to "
            "publish a line."
        ),
    },
    "may_tracker": {
        "dated": "2026-11-10",
        "reason": (
            "The weekly May tracker row, written by training/may_tracker.write_week via the MCP tool "
            "mcp/tools_may_tracker.py (#5073). DERIVED from registered sources (withings weight, apple_health steps, hevy strength). "
            "TIER_OWNER_ONLY; its liveness is its producer's, not a vendor's."
        ),
    },
    "nutrition_titration": {
        "dated": "2026-11-10",
        "reason": (
            "The weekly calorie titration decision, written by health/titration.write_decision from the nightly "
            "predraft's titration leg (mcp/titration_leg.py, #5096). DERIVED from registered sources; the leg "
            "carries its own dead-man (titration.deadman_row). TIER_OWNER_ONLY."
        ),
    },
    "public_corrections": {
        "dated": "2026-11-10",
        "reason": (
            "The public correction ledger of the scoring methods (owner rulings 2026-11-05/06): one item per "
            "method version, written by scripts/backfill_public_variant.py --apply and served by "
            "/api/character_config. Written once per methodology change, never on a cadence."
        ),
    },
    "training_constraints": {
        "dated": "2026-11-10",
        "reason": (
            "Owner-only training records keyed by sk family: pain-flag dismissals (DISMISSAL#, the MCP "
            "get_exercise_notes action, #4036), the weekly panel-rubric grade (PANEL#, mcp/panel_weekly_grade.py, "
            "#5072) and walking corrections (WALK_CORRECTION#). Owner acts and derived grades, not a vendor feed. "
            "TIER_OWNER_ONLY."
        ),
    },
    # ── #6591: the five SOURCE# partitions the 2026-12-11 (UTC) census refresh found with no disposition —
    # 106 live SOURCE# families, 88 with no registry entry. All five are in the CAPTURED classes
    # (raw_timeseries / cross_phase), so the taxonomy class alone does not disposition them; none is a vendor
    # feed. Row counts are again NOT stated: all five are TIER_OWNER_ONLY, and this file is public.
    "coach_recommendations": {
        "dated": "2026-12-10",
        "reason": (
            "The recommendation record (#6158): REC#<id> heads plus append-only REC#<id>#EV# events, written by the "
            "owner's MCP tool mcp/tools_coach_recommendations.py and, for the brief pilot's offers and his button "
            "answers only, by coach/recommendation_writer_lambda.py. Coaching advice and his responses to it, not a "
            "feed: an unanswered recommendation stays unanswered, so no staleness threshold could be honest. "
            "TIER_OWNER_ONLY; cross_phase like coach_corrections."
        ),
    },
    "evening_checkin": {
        "dated": "2026-12-10",
        "reason": (
            "The evening check-in (#5106): one DATE#<day> self-report row, written by coach/evening_checkin.py from "
            "his Telegram reply (coach/telegram_worker_lambda.py) or the MCP log_evening_intake tool. A row exists "
            "only on an evening he answers, so a staleness check would measure his replies, not a pipe. The prompt "
            "side already has its dead-man: COACH#evening_checkin EVAL#<day>, read nightly by "
            "operational/nudge_ledger_qa.py. TIER_OWNER_ONLY."
        ),
    },
    "research_findings": {
        "dated": "2026-12-10",
        "reason": (
            "The research findings store (#6208): FINDING#<id> and PERSONAL_HYPOTHESIS#<id> heads plus append-only "
            "#EV# events, written only through the owner's MCP tools mcp/tools_research_findings.py and "
            "mcp/tools_personal_hypotheses.py, the latter queue-only on his manage_pending_writes approval (row "
            "constructors in research/findings.py, research/hypotheses.py). "
            "Owner acts on evidence he chose to record, never on a schedule. TIER_OWNER_ONLY; cross_phase."
        ),
    },
    "structured_predictions": {
        "dated": "2026-12-10",
        "reason": (
            "Method 2 predictions (#6408): ROUND#<day> rows and their answers, CLAIM# and RUN#<day> stamps, written "
            "by coach/structured_round.py through the coach/structured_round_door.py Lambda door and resolved by "
            "coach/structured_resolver.py. Platform-generated forecasts, not captured data; the scheduled run has its "
            "own dead-man (the RUN# stamp read by operational/public_brief_qa.py). cross_phase: a filed prediction "
            "is a pre-registration."
        ),
    },
    "weekly_checkin": {
        "dated": "2026-12-10",
        "reason": (
            "The Sunday check-in (#6484): WEEK#<sunday> written once by training/weekly_checkin_store.py from the "
            "nightly predraft's leg (mcp/weekly_checkin_leg.py), and DECISION#<sunday> his answer through "
            "mcp/tools_weekly_checkin.py. DERIVED from registered sources plus an owner act; the store carries its "
            "own dead-man (weekly_checkin_store.deadman_row in the calibration_cadence block). TIER_OWNER_ONLY."
        ),
    },
}

# ── Non-ingestion / accidental raw/ prefixes (#3570) ──────────────────────────────
# Top-level prefixes live under `raw/` or `raw/matthew/` that are NOT accounted for by
# any source's `raw_layout` (or its `sub_layouts`/`unmodeled_legacy`) above, but ARE
# real, live S3 content a drift walker must not flag as an unexplained gap. Two kinds:
#   - a real non-ingestion capture prefix (inbound_email): no SOURCE_REGISTRY entry
#     because nothing in this file ingests it — a human uploads the object directly, or
#     it is intake-side capture rather than a normalized metric source. (`raw/matthew/labs`
#     LEFT this dict in #3669: labs is now a registry source and owns its own `raw_layout`,
#     so keeping a second description here would be the restatement the registry exists to
#     end. `known_prefix_roots()` picks it up from the facet either way.)
#   - a dated, explained ACCIDENT (matthew/matthew): a real generation gets a
#     `raw_layout`/`unmodeled_legacy` entry on its OWN source instead — this dict is
#     for content that isn't a source's history at all.
# Each entry: {dated, note}, keyed by the FULL prefix (raw/<x> or raw/matthew/<x>) —
# read by scripts/check_raw_zone_drift.py, which asserts every live top-level prefix
# under raw/ and raw/matthew/ is covered by either a raw_layout-derived root or an
# entry here. No production code path resolves a key from this dict — same posture as
# `unmodeled_legacy` (nothing to resolve; it exists so a reader sees an honest,
# explained gap instead of silently inferring one doesn't exist).
NON_INGESTION_RAW_PREFIXES: dict[str, dict[str, str]] = {
    "raw/matthew/clinical": {
        "dated": "2026-10-12",
        "note": "The owner clinical record's source documents (ECG exports, clinical reports) at "
        "raw/matthew/clinical/<YYYY-MM-DD>/<filename>, uploaded by the owner via "
        "scripts/load_clinical_record.py --apply — a human upload, not an ingestion source, so no "
        "SOURCE_REGISTRY raw_layout. Declared before the first object exists (the progress_photos "
        "posture, #3757). TIER_INTERNAL (ADR-155 amendment, 2026-10-12): no CloudFront route and no "
        "public projection; the DDB partition `clinical` indexes each document by `s3_key`.",
    },
    "raw/inbound_email": {
        "dated": "2026-09-06",
        "note": "Legacy no-user-segment inbound-email capture prefix, 4 objects live-confirmed 2026-09-06 — see "
        "raw/matthew/inbound_email below for the current one. Intake-side message capture, not a normalized "
        "SOURCE_REGISTRY metric source. #3570. RETIRED 2026-09-06 by owner ruling — the dated disposition and "
        "the evidence it rests on are in RETIRED_SOURCES['inbound_email'] above (#3669); these objects stay "
        "because raw/* is delete-protected.",
    },
    "raw/matthew/inbound_email": {
        "dated": "2026-09-06",
        "note": "Current inbound-email capture prefix, 4 objects live-confirmed 2026-09-06. Same non-metric "
        "posture as raw/inbound_email above. #3570. Same RETIRED_SOURCES['inbound_email'] disposition (#3669).",
    },
    "raw/matthew/matthew": {
        "dated": "2026-09-06",
        "note": "An ACCIDENT, not a fourth generation of anything: 9,634 objects total (apple_health 3864, a "
        "further-nested raw/matthew/matthew/matthew/apple_health/ 3246, garmin 1406, eightsleep 882, "
        "cgm_readings 149, health_auto_export 55, macrofactor 28, inbound_email 4), every object written "
        "2026-03-08, live-confirmed 2026-09-06 via read-only aws s3 ls — an accidental recursive re-copy of "
        "raw/matthew/** made during that day's bulk historical import (the nested .../matthew/matthew/apple_health/ "
        "is the SAME bug one level deeper, apple_health only). raw/* is delete-protected (ADR-032/033/046), so "
        "this cannot be cleaned up; DIL-028 replay tooling must treat raw/matthew/matthew/** as excluded, never "
        "as additional source history. #3570.",
    },
}

# Non-ingestion DDB partitions the MCP raw-data tools may query (clinical truths,
# archives, derived scores, HAE sub-partitions). Joined with the registry's
# partition-bearing keys by mcp_source_ids() — was mcp/config.SOURCES (X-10).
EXTRA_QUERYABLE_PARTITIONS = (
    "chronicling",
    # "labs" left this tuple in #3669 — it is a SOURCE_REGISTRY source now, so
    # mcp_source_ids() already derives it from the registry's partition-bearing keys.
    # Listing it twice would be the restatement this registry exists to end (the union
    # made it invisible, which is how a restatement survives). "dexa" left the same way in #4639.
    "genome",
    "clinical",  # ADR-155 amendment (2026-10-12): owner clinical record — owner-written, TIER_INTERNAL
    "state_of_mind",
    "habit_scores",
    "health_auto_export",
    "dropbox_poll",
    "time_affluence",  # #1408: weekly Time-Affluence proxy (PROXY#/EDGE#) + probe (DATE#) — derived, no ingestion
)


def _freshness_pool():
    """Sources that participate in freshness surfaces at all (#498: weather/
    supplements/dropbox are registry-resident for facets only)."""
    return {k: v for k, v in SOURCE_REGISTRY.items() if v.get("freshness", True)}


def _active_monitored():
    return {k: v for k, v in _freshness_pool().items() if not v.get("paused") and v.get("monitored", True)}


def checker_sources() -> dict:
    """{key: checker_label} for the sources the freshness checker monitors."""
    return {k: v["checker_label"] for k, v in _active_monitored().items()}


def stale_hours_overrides(keys=None) -> dict:
    """{key: hours} for sources with a non-default threshold."""
    pool = SOURCE_REGISTRY if keys is None else {k: SOURCE_REGISTRY[k] for k in keys if k in SOURCE_REGISTRY}
    return {k: v["stale_hours"] for k, v in pool.items() if v["stale_hours"] is not None}


def behavioral_source_keys() -> set:
    """Monitored sources whose staleness is a logging lapse — never pages."""
    return {k for k, v in _active_monitored().items() if v["behavioral"]}


#: A source that should land a record on all seven days of the week (`expected_days`).
EVERY_DAY = 7


def interior_gap_source_keys(registry=None) -> set:
    """The sources the interior-gap scan holds to a record-EVERY-day bar (#5527, DI-2b).

    Derived, never typed: a monitored, unpaused source whose `expected_days` is 7 and which is
    NOT behavioral. A missing day inside its present span can only be a pipeline miss or a
    measured vendor absence (the #2643 marker closes the latter honestly). A behavioral source
    — even one expected daily, like supplements via the Habitify bridge — has legitimate empty
    days, so it is excluded, exactly as the hand list's own comment said. The hand-typed
    `{"whoop", "apple_health", "eightsleep", "habitify"}` this replaces had already drifted:
    todoist and weather met the rule and were silently unscanned.

    `registry` is injectable so the must-fail control runs THIS rule over a planted row.
    """
    rows = SOURCE_REGISTRY if registry is None else registry
    # The same pool `_active_monitored()` draws (freshness-resident, monitored, unpaused), over `rows`.
    pool = {k: v for k, v in rows.items() if v.get("freshness", True) and v.get("monitored", True) and not v.get("paused")}
    return {k for k, v in pool.items() if v.get("expected_days") == EVERY_DAY and not v["behavioral"]}


# ── #2326: the quiet notice for load-bearing behavioral sources ────────────────
# DECISION (2026-08-09, #2326): YES — a source classified `behavioral: True` AND
# `posture: load-bearing` gets a NON-PAGING quiet notice once it has been silent
# far longer than its stale_hours. MacroFactor went 45 days dark (cycle 12 had
# zero nutrition data) while the Dropbox poller ran healthy — "behavioral means
# never page" had in practice also become "never mention": nothing an operator
# reads said so. The notice lives in the daily brief (a calm "quiet inputs"
# block, rendered by daily_brief_lambda next to the WR-48 Data Status banner).
#
# Explicitly NOT a reclassification to infrastructure: that would route these
# sources into StaleSourceCount and fire slo-source-freshness (`to_digest=True`,
# monitoring_stack.py) on a correct rest state (a skipped weigh-in, a rest
# week) — the exact mis-classification the header of this file warns about, and
# the drift #392 cured. `behavioral` stays True; the notice NEVER feeds a
# paging path.
#
# Distinct-signal contract: the `stale_hours` facets above are canonical and
# encode each WRITER's cadence (nutrition ~24h-lagged by design, weigh-ins
# ~weekly). The quiet threshold does not re-state or re-tune them — it derives:
# quiet_after_days = max(QUIET_NOTICE_MIN_DAYS, stale_hours × QUIET_NOTICE_FACTOR),
# i.e. "quiet for several multiples of a normal lapse", strictly beyond the
# staleness threshold, so a normal rest stretch never surfaces.
QUIET_NOTICE_FACTOR = 3
QUIET_NOTICE_MIN_DAYS = 14


def quiet_watch_sources() -> dict:
    """{key: {label, checker_label, quiet_after_days}} for every source whose
    facets are `behavioral: True` AND `posture: load-bearing` (#2326) — derived,
    never hand-typed. Only facet-level exclusions apply: `partition: False`
    (nothing to query) and `paused` (intentionally off). Note this deliberately
    ignores the `freshness`/`monitored` surface facets: supplements is
    freshness-surface-exempt (#498) yet medication-safety load-bearing (ADR-077
    dec A), and the quiet notice is precisely the surface of last resort."""
    out = {}
    for k, v in SOURCE_REGISTRY.items():
        if not v["behavioral"] or v.get("posture") != "load-bearing":
            continue
        if v.get("partition") is False or v.get("paused"):
            continue
        sh = v["stale_hours"] if v["stale_hours"] is not None else DEFAULT_STALE_HOURS
        out[k] = {
            "label": v["label"],
            "checker_label": v["checker_label"],
            "quiet_after_days": max(QUIET_NOTICE_MIN_DAYS, int(sh * QUIET_NOTICE_FACTOR / 24)),
        }
    return out


def public_board_sources() -> dict:
    """Active registry for /api/source_freshness (label/desc/category/behavioral)."""
    return {
        k: {"label": v["label"], "desc": v["desc"], "category": v["category"], "behavioral": v["behavioral"]}
        for k, v in _active_monitored().items()
    }


def public_paused_sources() -> dict:
    """Paused sources for the public board — shown, never counted stale."""
    return {k: {"label": v["label"], "desc": v["desc"], "category": v["category"]} for k, v in _freshness_pool().items() if v.get("paused")}


def mcp_sources() -> dict:
    """{key: checker_label} for the operator MCP view — everything on a freshness
    surface, including paused (resolve_source_state reports its true paused/
    rate-limited state) and MCP-only sources like notion."""
    return {k: v["checker_label"] for k, v in _freshness_pool().items()}


# ── #3516: the narrative availability facet ──────────────────────────────────
#
# WHY. Every AI narrative surface collapsed a source to AVAILABLE / not available
# (`coach_brief_input_gate.data_inventory`) or to a bare label (`ai_expert_analyzer`'s
# `movement_source_state: {"garmin": "paused"}`). With no REASON attached, coaches filled
# one in, and the one they reached for was a sync failure: live Day-0 output read "Garmin
# step data isn't syncing to my dashboard yet" and "MacroFactor isn't syncing yet — that's
# fine for today, but it needs to be running by tomorrow". Garmin is paused by ADR-074 and
# cannot report at all; MacroFactor is ~24h behind BY DESIGN. Neither is a sync problem,
# and on every day either is absent (Garmin: permanently) readers were told otherwise.
#
# `absence_sourcing`'s #3268 rule already says the right thing — "'no steps' grounded on a
# paused Garmin is a hole in the record, not a fact about Matthew" — but it is wired into
# grounded_generation/behavior_logs/pulse, not into the coach inventory. This is that same
# ruling as a facet the inventory can render, derived from `paused` / `stale_hours` /
# `method` rather than hand-typed at each surface.
AVAILABILITY_LIVE = "live"
AVAILABILITY_PAUSED = "paused"
AVAILABILITY_LAGGING = "lagging"


def availability_facet(source: str) -> dict:
    """{status, reason, lag_hours, caveat} — why `source` may legitimately be silent.

    status   AVAILABILITY_PAUSED  — the registry's `paused` facet is set. It CANNOT
                                    report; an absence is a hole in the record.
             AVAILABILITY_LAGGING — its `stale_hours` override exceeds the platform
                                    default, i.e. the registry itself expects gaps
                                    longer than a day between records.
             AVAILABILITY_LIVE    — neither; an absence is about the world, not the pipe.
    reason   the registry's own `method` string (falling back to `desc`) — never a
             sentence composed here, so the ADR reference and the cadence come from the
             one place they are maintained.
    lag_hours the `stale_hours` override for a lagging source, else None.
    caveat   THE one canonical sentence a narrative surface renders. Composed here, once,
             so the coach inventory and the analyzer's `movement_source_reason` cannot
             word the same fact two ways (that divergence is how the two live sentences
             got their different fictions).

    An unknown source id is `live` with an empty reason: a caller must never be able to
    manufacture a caveat by mistyping a key.
    """
    entry = SOURCE_REGISTRY.get(source) or {}
    reason = str(entry.get("method") or entry.get("desc") or "")
    if entry.get("paused"):
        caveat = (
            "PAUSED in the source registry: it CANNOT report, so an absence here is a hole in the record,"
            f" never a fact about Matthew and never a sync failure. Registry method: {reason}"
        )
        return {"status": AVAILABILITY_PAUSED, "reason": reason, "lag_hours": None, "caveat": caveat}
    hours = entry.get("stale_hours")
    if isinstance(hours, (int, float)) and hours > DEFAULT_STALE_HOURS:
        caveat = (
            f"LAGGING BY DESIGN: the registry expects up to {int(hours)}h between records before this source counts"
            f" as stale, so a recent absence here is the designed cadence, never a sync failure. Registry method: {reason}"
        )
        return {"status": AVAILABILITY_LAGGING, "reason": reason, "lag_hours": int(hours), "caveat": caveat}
    return {"status": AVAILABILITY_LIVE, "reason": reason if entry else "", "lag_hours": None, "caveat": ""}


def caveated_source_ids() -> set:
    """Every source whose absence needs a stated reason — THE SET, derived (#3516).

    A narrative surface that renders availability must render this facet for every member
    of this set that it lists. `tests/test_coach_source_facets_3516.py` asserts that over
    the whole registry rather than over the two sources the live defect happened to name,
    so a source becoming paused (or having its cadence loosened past the default) cannot
    silently go back to being narrated as a sync failure.
    """
    return {k for k in SOURCE_REGISTRY if availability_facet(k)["status"] != AVAILABILITY_LIVE}


def source_label(source: str) -> str:
    """The registry's human label for `source` ('Garmin', 'MacroFactor'), '' if unknown."""
    return str((SOURCE_REGISTRY.get(source) or {}).get("label") or "")


# ── #498 facet helpers — each replaces a named hand-rolled enumeration ─────────


def active_api_source_ids() -> list:
    """Scheduled API pulls that must attempt at least daily — the silent-auth-rot
    class. Replaces pipeline_health_check.ACTIVE_API_SOURCES."""
    return sorted(k for k, v in SOURCE_REGISTRY.items() if v.get("active_api"))


def paste_only_source_ids() -> list:
    """Closed platforms whose ONLY inbound path is a manual paste (#1677, epic #1668).

    Read by the paste ingestion Lambda so its channel set can never drift from the
    registry. See source_registry_closed_social.py for what the facet commits to.
    """
    return sorted(k for k, v in SOURCE_REGISTRY.items() if v.get("inbound_mode") == INBOUND_PASTE_ONLY)


def best_effort_source_ids() -> set:
    """Known-brittle by accepted upstream cause — evaluated, never counted
    unhealthy. Replaces pipeline_health_check.BEST_EFFORT_SOURCES."""
    return {k for k, v in SOURCE_REGISTRY.items() if v.get("best_effort")}


def health_probe_targets() -> list:
    """[(function_name, display_name, source_id)] for the daily boot probe (#4643).

    Derived from every source's `probe_functions` facet, in registry order, each
    function once (the first source naming it owns it). Paused sources stay IN the
    list — the probe reports them `paused` by the same facet and never invokes them —
    so the status page keeps showing the off-by-design row. Replaces the hand-written
    pipeline_health_check.PIPELINES ingestion rows."""
    seen: set = set()
    out: list = []
    for key, entry in SOURCE_REGISTRY.items():
        for fn_name, display in entry.get("probe_functions") or ():
            if fn_name in seen:
                continue
            seen.add(fn_name)
            out.append((fn_name, display, key))
    return out


def reconciliation_sources() -> list:
    """[(key, expected_days_per_week, desc)] for gap reconciliation over source
    partitions. Replaces the source rows of data_reconciliation.SOURCES (the
    computed partitions stay local to that lambda — they are compute outputs,
    not sources)."""
    return [(k, v["expected_days"], v["desc"]) for k, v in SOURCE_REGISTRY.items() if v.get("expected_days") and v.get("partition", True)]


def provider_reconcile_source_ids() -> list:
    """Sources with OPT-IN source-of-truth reconciliation (DI-2/TR-07): the daily
    provider-API diff that catches a silent drop the DDB high-water mark hides.
    garmin is deliberately absent (ADR-123 — rate-limited/paused, not worth it)."""
    return sorted(k for k, v in SOURCE_REGISTRY.items() if v.get("provider_reconcile"))


# #4638: the `upstream_changes` facet's vocabulary and the set that must state it.
UPSTREAM_CHANGE_BEHAVIOURS = ("any_age", "inside_window", "not_propagated")
UPSTREAM_CHANGE_STANDINGS = ("stated_default", "accepted")
UPSTREAM_CHANGES_REQUIRED = ("apple_health", "hevy", "macrofactor", "strava", "whoop", "withings")


def oauth_source_ids() -> list:
    """Credentialed API pulls whose AUTH can die (#1960) — the set that routes
    through common/auth_breaker and can emit IngestAuthHealthy = 0, so the set
    that needs per-source auth alarm coverage. Keyless pulls (weather, youtube)
    and webhook/manual sources are excluded: no credential, nothing to expire.
    Authority for tests/test_oauth_alarm_coverage.py."""
    return sorted(k for k, v in SOURCE_REGISTRY.items() if v.get("oauth"))


def oauth_digest_only_source_ids() -> set:
    """OAuth sources whose auth alarm must route to the DAILY DIGEST rather than
    the URGENT page (#1960). Two registry-derived reasons, no hand-list:

      * `paused` / `best_effort` — the failure is an ACCEPTED upstream condition.
        ADR-074 removed `garmin-auth-unhealthy-24h` from paging for exactly this:
        a permanently-red alarm for an unfixable state trains the operator to
        ignore the channel. Restoring per-source coverage must not restore that.
      * `monitored: False` — operator-MCP visibility only (notion), never on a
        paging surface.

    Everything else pages: a dead credential on a monitored, live source is
    actionable within the hour."""
    return {
        k
        for k, v in SOURCE_REGISTRY.items()
        if v.get("oauth") and (v.get("paused") or v.get("best_effort") or not v.get("monitored", True))
    }


def qa_required() -> list:
    """[(key, label)] whose missing-yesterday record is a QA FAILURE.
    Replaces qa_smoke.REQUIRED."""
    return [(k, v["desc"]) for k, v in SOURCE_REGISTRY.items() if v.get("qa_tier") == "required" and not v.get("paused")]


def qa_required_oauth_source_ids() -> set:
    """#1934: the intersection that matters for auth-breaker paging — a source
    that is BOTH credentialed (auth can die, routes through auth_breaker) AND
    qa_required (a missing day is never "just behavior", it's a platform QA
    failure). A latched breaker on one of these must raise a DEDICATED
    `ingest-auth-unhealthy-{source}` signal, not just the weaker
    `ingest-consecutive-failures-{source}` family — that family needs 3
    consecutive failing runs (~2-3h delay) and conflates auth failures with
    transport/parse/throttle ones, so an operator can't tell "credential dead,
    rotate it" from "the upstream API had a rough hour" without opening logs.

    whoop was exactly this gap: qa_required, the platform's only fully-passive
    daily source, previously covered only by ingest-consecutive-failures-whoop
    (ER-01, 2026-06-12) — habitify (the other qa_required OAuth source) already
    had the dedicated alarm via #1960. Authority for
    tests/test_oauth_alarm_coverage.py."""
    required = {k for k, _ in qa_required()}
    return set(oauth_source_ids()) & required


def qa_optional() -> list:
    """[(key, label)] checked but warn-only (event-driven / manual sources).
    Replaces qa_smoke.OPTIONAL."""
    return [(k, v["desc"]) for k, v in SOURCE_REGISTRY.items() if v.get("qa_tier") == "optional" and not v.get("paused")]


def qa_paused() -> list:
    """[(key, note)] intentionally off — shown ⏸, never a fault.
    Replaces qa_smoke.PAUSED."""
    return [(k, v["desc"]) for k, v in SOURCE_REGISTRY.items() if v.get("paused")]


def mcp_source_ids() -> list:
    """Queryable source-partition ids for the MCP raw-data tools: every registry
    source with a DDB partition + the extra non-ingestion partitions.
    Replaces mcp/config.SOURCES."""
    keys = {k for k, v in SOURCE_REGISTRY.items() if v.get("partition", True)}
    return sorted(keys | set(EXTRA_QUERYABLE_PARTITIONS))


DEFAULT_DAY_KEY_FRAME = "pacific"


def day_key_frame_for(source: str) -> str:
    """'pacific' | 'utc' — which calendar a source's ``DATE#YYYY-MM-DD`` key names (#3257).

    THE ONE ADDRESS for this question. Both consumers of these keys that compute an AGE
    (``web/site_api_freshness.py`` for the public board, ``emails/freshness_checker_lambda.py``
    for the ops alert) resolve it here, so they cannot drift apart the way they did between
    452929f17 and #3257 — a 7-hour disagreement about the same record, with the reader-facing
    one wrong. Defaults to Pacific for an unknown key: the framework's ``pacific_today()``
    stamp is the platform default, and defaulting to the majority frame fails toward the
    right answer for any source that has not yet been classified.
    """
    return SOURCE_REGISTRY.get(source, {}).get("day_key_frame") or DEFAULT_DAY_KEY_FRAME


def day_key_frame_consequence_for(source: str) -> str:
    """The written consequence of a source's non-default ``day_key_frame`` (#3677), or ''.

    #3257 gave the platform one address for WHICH calendar a ``DATE#`` key names. What it
    could not carry is what the answer COSTS: 'utc' is a label a reader nods at, and it
    took #3677 to write down that it means every apple_health reading after 17:00 PT is
    filed on tomorrow's key — so the 8 PM evening nudge asks for today's State of Mind
    check-ins and is told there are none, seven hours after the check-in was recorded.
    The exemption and its price now travel together, and #3666's derivation guard fails a
    UTC-framed source that has no price written down.
    """
    return SOURCE_REGISTRY.get(source, {}).get("day_key_frame_consequence") or ""


def utc_day_key_source_ids() -> set:
    """Sources whose ``DATE#`` day key is a UTC calendar day (TD-19 Phase 2) — currently
    just apple_health. Derived from the facet so a second HAE-fed partition joins it by
    being declared, not by a consumer remembering."""
    return {k for k, v in SOURCE_REGISTRY.items() if v.get("day_key_frame") == "utc"}


def raw_layouts() -> dict:
    """{key: raw_layout} for sources with a raw-S3 archive — the X-9 three-
    generation reality, documented instead of guessed. No mass-move."""
    return {k: v["raw_layout"] for k, v in SOURCE_REGISTRY.items() if v.get("raw_layout")}


def raw_layout_for(source: str, sub: str | None = None) -> dict:
    """The raw_layout facet for `source` (or one of its `sub_layouts`, e.g.
    apple_health's per-datatype HAE trees).

    Raises rather than guessing: an unknown source, a source with no raw
    archive, or an unknown sub-stream is a caller bug, and the X-9 failure mode
    (#1256/#2278) is precisely a plausible-looking key that resolves to nothing.
    """
    try:
        entry = SOURCE_REGISTRY[source]
    except KeyError:
        raise KeyError(f"raw_layout_for: unknown source {source!r}") from None
    layout = cast("dict[str, Any] | None", entry.get("raw_layout"))
    if not layout:
        raise ValueError(f"raw_layout_for: source {source!r} has no raw-S3 archive")
    if sub is None:
        return layout
    subs = cast("dict[str, Any]", layout.get("sub_layouts") or {})
    try:
        return cast("dict[str, Any]", subs[sub])
    except KeyError:
        raise KeyError(f"raw_layout_for: source {source!r} has no raw sub-layout {sub!r} (have: {sorted(subs)})") from None


def raw_date_key(source: str, date_str: str, sub: str | None = None) -> str:
    """The ACTUAL raw-S3 key holding one day of `source` — X-9/#1256's cure.

    The raw/ zone is three-generation fractured in BOTH the prefix (user-segmented
    vs legacy vs flat) and the leaf filename (`YYYY-MM-DD.json` vs `DD.json`), so a
    hand-built key is a coin flip. #2278 is what that costs: a reader that omitted
    the user segment read a prefix nothing has ever written, and — because the
    caller swallowed NoSuchKey — reported "no readings on file" instead of failing.

    Every field here comes from the source's own `raw_layout`. `date_str` is
    ISO `YYYY-MM-DD` and is validated, so a malformed date raises instead of
    silently addressing a nonexistent object.
    """
    layout = raw_layout_for(source, sub)
    scheme = layout.get("scheme")
    if scheme != "date-tree":
        raise ValueError(f"raw_date_key: {source!r}{'/' + sub if sub else ''} is {scheme!r}, not a date tree — no per-day key exists")
    day = date.fromisoformat(date_str)
    return f"{layout['prefix']}/{day:%Y}/{day:%m}/{_raw_leaf(layout.get('filename'), day, source)}"


def _raw_leaf(filename: str | None, day: date, source: str) -> str:
    """The leaf segment for one `filename` convention on one calendar `day`.

    Shared by `raw_date_key` (current generation) and `raw_date_key_candidates`
    (every generation) so the two leaf-naming rules can never drift apart.
    """
    if filename == "YYYY-MM-DD.json":
        return f"{day:%Y-%m-%d}.json"
    if filename == "DD.json":
        return f"{day:%d}.json"
    raise ValueError(f"raw_date_key: unhandled leaf filename {filename!r} for {source!r}")


def raw_date_key_candidates(source: str, date_str: str, sub: str | None = None) -> list[str]:
    """Every PLAUSIBLE raw-S3 key for one day of `source` — for REPLAY/BACKFILL
    tooling walking historical dates (DIL-028/#3042 reverify).

    `raw_date_key()` returns the CURRENT-generation key only — correct for any
    date once the archive has fully moved onto it, which is the common case a
    caller resolving TODAY's or a recent gap's key wants. This function is for
    the harder case: a tool replaying an OLDER date on a source whose leaf
    filename changed over time (`filename_legacy` facet, #1256/#2278).

    There is deliberately no date-threshold parameter. Live evidence (garmin,
    2026-08-24) rules one out: a post-migration gap-fill can re-fetch a
    PRE-migration calendar date and write it in the NEW filename, so which
    generation a given date resolves to depends on when the object was
    (re)written, not what date it names — a single cutover would silently
    mis-resolve exactly the backfilled dates it exists to protect. Instead,
    every source with a documented `filename_legacy` gets BOTH candidates for
    EVERY date, current-generation first (the more likely hit for anything
    backfilled or native-recent); a caller checks existence across the list
    rather than trusting one guess.

    Sources with no `filename_legacy` facet return the single `raw_date_key()`
    result unchanged — this is a strict superset of that function's contract,
    never a behavior change to it.
    """
    primary = raw_date_key(source, date_str, sub)
    layout = raw_layout_for(source, sub)
    legacy_filename = layout.get("filename_legacy")
    if not legacy_filename:
        return [primary]
    day = date.fromisoformat(date_str)
    legacy_key = f"{layout['prefix']}/{day:%Y}/{day:%m}/{_raw_leaf(legacy_filename, day, source)}"
    return [primary, legacy_key]


def raw_year_prefix(source: str, year: int, sub: str | None = None) -> str:
    """The S3 listing prefix for one YEAR of `source` — `raw_date_key`'s sibling (#2286).

    A caller enumerating "which days exist" wants a prefix, not a key, and had no
    registry-resolved way to get one — so `mcp/tools_cgm.py` hand-built
    ``f"raw/{USER_ID}/cgm_readings/{year}/"`` and then reversed the same literal to
    parse the date back out of each key. Two hand-built forms of the same fact, either
    of which goes silently empty if the layout moves: exactly #2278's failure, which
    reported "no readings on file" rather than raising.

    Restricted to `date-tree` sources on purpose. A flat or timestamped archive has no
    per-year prefix, and inventing one would hand back a plausible string that lists
    nothing — the X-9 trap this function exists to close.
    """
    layout = raw_layout_for(source, sub)
    scheme = layout.get("scheme")
    if scheme != "date-tree":
        raise ValueError(
            f"raw_year_prefix: {source!r}{'/' + sub if sub else ''} is {scheme!r}, not a date tree — it has no per-year prefix"
        )
    return f"{layout['prefix']}/{int(year):04d}/"


# ── #3669: episodic cadence + partition-coverage derivations ──────────────────


def due_months() -> dict:
    """{key: months} for every source with a declared episodic cadence.

    THE source of the number `/api/status`'s manual due-date panel renders. It used to
    carry `DUE_MONTHS = {"labs": 6, …}` in the serving layer, restating a cadence the
    registry did not hold at all — two places to change, no way to notice when only one
    changed. `web/site_api_status.py` now starts from this dict, so the registry's
    `stale_hours` and the reader-facing "next due" date are the same number by
    construction (`tests/test_source_registry_coverage_3669.py` asserts it).
    """
    return {k: int(v["cadence_months"]) for k, v in SOURCE_REGISTRY.items() if v.get("cadence_months") is not None}


def manual_method_source_ids() -> list:
    """Every source whose OWN registry text says it is captured by hand (#3571).

    Derived from the `method`/`desc` prose, never a hand-listed set — that is the whole
    point: a new manual source enters this set by describing itself honestly, and must
    then answer the capture-channel question (a channel, or an explicit None with a dated
    `capture_channel_reason`) before the guard goes green. A hand list would have to be
    remembered, and the specimen that made #3571 — macrofactor, manual in its own method
    string, dark for months, no `capture_channel` key at all — is exactly what gets
    forgotten.
    """
    out = []
    for k, v in SOURCE_REGISTRY.items():
        text = " ".join(str(v.get(f) or "") for f in ("method", "desc"))
        if re.search(r"manual", text, re.IGNORECASE):
            out.append(k)
    return sorted(out)


# Taxonomy classes that ARE a disposition on their own: a partition the platform itself
# writes (compute output, cache, ledger, tracker row) has no capture cadence to declare.
# Named `..._CLASS_IDS` rather than `..._CLASSES` deliberately (#3315): the latter matches
# `gate_census._REGISTRY_NAME`, which would enrol these two taxonomy-class NAMES in the
# gate inventory as if they were exempted gates — a registry-name phantom. Watched: the
# `_CLASSES` spelling minted two unproven entrants on the #3000 lane.
PLATFORM_WRITTEN_TAXONOMY_CLASS_IDS = ("experiment_scoped", "system_state")


def unregistered_source_partitions(live_sources, class_of) -> list:
    """THE SET (#3669): live `SOURCE#<x>` partitions with no disposition at all.

    `live_sources`  an iterable of live source-partition names (the `SOURCE#` families
                    from `experiment.pk_census`, via the committed census artifact —
                    this function never scans; it takes the enumeration as input so the
                    CI gate and a live operator run share ONE rule).
    `class_of`      `family -> phase_taxonomy class | None`. INJECTED, with no default,
                    and that is deliberate: a `from experiment import phase_taxonomy`
                    here — even inside the function body — gives this module the edge
                    `source_registry -> phase_taxonomy -> coach.coach_checkin -> boto3`
                    (phase_taxonomy.py:149's lazy SSM read). `tests/
                    test_ci_dark_flag_sweep_3315.py` caught exactly that: three CI steps
                    that import this registry with no boto3 installed — the site-deploy
                    smoke job among them — started reaching a dependency their job never
                    installs. Callers pass `phase_taxonomy.SOURCE_CLASS.get`.

    A partition is dispositioned when ANY of these is true:
      * it has a `SOURCE_REGISTRY` entry — a cadence and a staleness threshold every
        derived check can enforce;
      * `phase_taxonomy` classifies it EXPERIMENT_SCOPED or SYSTEM_STATE — the platform
        writes it, so there is nothing to capture and nothing to page about;
      * it carries a dated `UNREGISTERED_PARTITIONS` entry with a written reason.

    Everything else is returned, sorted. An empty return is the property this issue
    bought: no live partition is invisible to every check at once.
    """
    undisposed = []
    for name in live_sources:
        if name in SOURCE_REGISTRY or name in UNREGISTERED_PARTITIONS:
            continue
        if class_of(name) in PLATFORM_WRITTEN_TAXONOMY_CLASS_IDS:
            continue
        undisposed.append(name)
    return sorted(undisposed)


# ── Device boundaries (#6670) ───────────────────────────────────────────────────
# A hardware change inside one source: same partition, same schema, different sensor.
# `date` is the first wake/record date on the new device.


def device_boundaries(source: str) -> tuple:
    """The source's dated device boundaries, oldest first (empty when it has none)."""
    return tuple(SOURCE_REGISTRY.get(source, {}).get("device_boundaries") or ())


def device_epoch_start(source: str, day: str) -> Optional[str]:
    """The first date of the device epoch `day` falls in — the newest boundary on or before
    `day` — or None when `day` precedes every boundary (or the source has none)."""
    dates = [b["date"] for b in device_boundaries(source) if b["date"] <= str(day)[:10]]
    return max(dates) if dates else None


def _validate_device_boundaries() -> None:
    for src, entry in SOURCE_REGISTRY.items():
        bounds = entry.get("device_boundaries")
        if bounds is None:
            continue
        prev = ""
        for b in bounds:
            d = b.get("date")
            if not (isinstance(d, str) and len(d) == 10 and d[4] == "-" and d[7] == "-"):
                raise ValueError(f"SOURCE_REGISTRY[{src!r}].device_boundaries: date must be an ISO day, got {d!r}")
            if not {"date", "from_device", "to_device", "evidence"} <= set(b):
                raise ValueError(
                    f"SOURCE_REGISTRY[{src!r}].device_boundaries: each boundary carries date, from_device, to_device, evidence"
                )
            if d <= prev:
                raise ValueError(f"SOURCE_REGISTRY[{src!r}].device_boundaries: dates must be strictly ascending")
            prev = d


_validate_device_boundaries()


# ── #6679: the vendor's own first day ───────────────────────────────────────────
# A source whose stored history starts AFTER this date lost its start to a truncated backfill;
# the freshness tool reports it beside staleness. Declared only where it was measured.


def history_start(source: str) -> Optional[str]:
    """The first day the vendor holds for `source` (an ISO day), or None when not declared."""
    facet = SOURCE_REGISTRY.get(source, {}).get("history_start")
    return facet["date"] if facet else None


def _validate_history_start() -> None:
    for src, entry in SOURCE_REGISTRY.items():
        facet = entry.get("history_start")
        if facet is None:
            continue
        d = facet.get("date") if isinstance(facet, dict) else None
        if not (isinstance(d, str) and len(d) == 10 and d[4] == "-" and d[7] == "-"):
            raise ValueError(f"SOURCE_REGISTRY[{src!r}].history_start: date must be an ISO day, got {d!r}")
        if not facet.get("evidence"):
            raise ValueError(f"SOURCE_REGISTRY[{src!r}].history_start: carries the evidence it was measured from")


_validate_history_start()


def retired_source_ids() -> list:
    """Sources explicitly RETIRED with a dated reason (#3669) — a falsifiable claim:
    one of these appearing in a live pk census means the retirement is wrong."""
    return sorted(RETIRED_SOURCES)


# ── #914: presence / quiet-stretch channels — registry-owned ───────────────────
# The severity ladder's thresholds live HERE, next to the engagement_channel facet
# definitions, so channel config and escalation policy are read from one place
# (engagement_core imports both). Presence NARRATES, it never pages (behavioral rule).
#
#   none  — present / light / planned pause: nothing to escalate.
#   soft  — quiet (primary gap 2-4d): a nudge-worthy lull.
#   loud  — dark (primary gap ≥ ENGAGEMENT_SEVERITY_LOUD_DARK_DAYS): a real stall
#           every narrative surface must acknowledge (the acknowledgment gate arms).
#   alarm — dark ≥ ENGAGEMENT_SEVERITY_ALARM_DARK_DAYS, OR
#           ≥ ENGAGEMENT_SEVERITY_ALARM_QUIET_CHANNELS channels quiet
#           ≥ ENGAGEMENT_SEVERITY_ALARM_CHANNEL_QUIET_DAYS days: the stall IS the
#           story — narratives must open on it.
ENGAGEMENT_SEVERITY_LOUD_DARK_DAYS = 5
ENGAGEMENT_SEVERITY_ALARM_DARK_DAYS = 10
ENGAGEMENT_SEVERITY_ALARM_QUIET_CHANNELS = 3
ENGAGEMENT_SEVERITY_ALARM_CHANNEL_QUIET_DAYS = 7


def engagement_channels() -> dict:
    """{key: {label, stale_days, presence_predicate, primary}} for the manual
    engagement channels (#914) — the sources that STOP when Matthew disengages.
    Replaces engagement_core's hand-rolled MANUAL_CHANNELS + CHANNEL_STALE_DAYS
    (the #498 drift class). presence_predicate is a NAME resolved by
    engagement_core.PRESENCE_PREDICATES (None = any DDB record counts)."""
    out = {}
    for k, v in SOURCE_REGISTRY.items():
        # cast: the registry's heterogeneous dict values infer as `object`; each
        # engagement_channel entry is a str-keyed sub-dict (no runtime effect).
        ch = cast("dict[str, Any]", v.get("engagement_channel"))
        if not ch:
            continue
        out[k] = {
            "label": ch["label"],
            "stale_days": ch["stale_days"],
            "presence_predicate": ch.get("presence_predicate"),
            "primary": bool(ch.get("primary")),
        }
    return out


def evidence_sources_by_category() -> dict:
    """{log_category: (source_id, …)} — the DENOMINATOR of an absence claim (#3252).

    Derived from the `evidence_for` facet, sorted for determinism. This is the one
    place the platform answers "which sources could have known?", and it exists so no
    consumer keeps its own list: a hand-typed set of "sources that count" is precisely
    how an auto-synced source (Strava) got silently excluded from a training-absence
    claim on the public board, which is the defect #3252 box 2 was filed for.

    A category with no source here has an EMPTY tuple, and that is an answer, not a
    gap — nothing in the pipeline records an eating window or a fast, so no ingest
    evidence can substantiate an absence claim about one.
    """
    out: dict[str, list[str]] = {}
    for key, row in SOURCE_REGISTRY.items():
        for category in cast("tuple[str, ...]", row.get("evidence_for") or ()):
            out.setdefault(str(category), []).append(key)
    return {c: tuple(sorted(v)) for c, v in sorted(out.items())}


def evidence_field_predicates(source: str, category: str) -> tuple:
    """The FIELDS on `source`'s DATE# rows whose presence evidences `category` (#3294).

    An empty tuple means "this source needs no field predicate" and has exactly two
    causes, which the caller must tell apart with `SOURCE_REGISTRY[source]["behavioral"]`:

      * a BEHAVIORAL source (Hevy, Strava, MacroFactor, Notion) — a row exists only
        when Matthew did the thing, so the ROW is the evidence and asking for a field
        would narrow the denominator all over again;
      * a source that does not answer for `category` at all — check
        `evidence_sources_by_category()` first, which is the denominator of record.

    Only apple_health carries the sub-facet today, because it is the only source whose
    streams share one partition: /api/pulse asked "when did he last train?" of Hevy
    alone precisely because a bare apple_health row-existence query answers "every day"
    and is therefore useless (#3294). Derived from the `hae_datatypes` entries' own
    `evidence_for`; never hand-listed at a consumer.
    """
    cat = str(category or "").strip().lower()
    row = SOURCE_REGISTRY.get(str(source or ""))
    if not isinstance(row, dict):
        return ()
    fields: list[str] = []
    for d in cast("list[dict[str, Any]]", row.get("hae_datatypes", []) or []):
        if cat in tuple(cast("tuple[str, ...]", d.get("evidence_for") or ())):
            fields.extend(str(f) for f in cast("list[str]", d.get("fields", []) or []))
    return tuple(sorted(set(fields)))


def engagement_primary_channel() -> str:
    """The single primary presence anchor (macrofactor/food)."""
    for k, v in engagement_channels().items():
        if v["primary"]:
            return k
    raise ValueError("no engagement_channel is marked primary")


# ── #746: manual-source reliability — staleness surfaced kindly ────────────────


def manual_capture_sources(channel: str = None, include_paused: bool = False) -> dict:
    """{key: {label, channel, stale_hours}} for the manual-capture sources — the
    HAE / Notion / MCP-conversation channels Matthew fills by hand (#746,
    Matthew's decision).

    These are the ONLY sources eligible for the evening nudge's gentle "gone
    quiet" mention and the public "manual source dark N days" degraded stamp. An
    automatic pipe (worn device, scheduled pull) has no capture_channel, so a
    device outage — a dead Whoop token the nudge can't fix — is structurally
    excluded from both surfaces. Pass `channel` to filter to one lane
    ('hae' | 'notion' | 'mcp'). `stale_hours` falls back to the registry default.

    #5006: a source with `paused: True` (ADR-074 posture) is OFF BY DESIGN, so it is
    excluded unless `include_paused=True` — a paused channel must never be named the
    "longest-dark manual channel" in a coach check-in question, get a "gone quiet"
    nudge, or wear the public "dark N days" stamp. Un-pausing returns it with no
    other change."""
    out = {}
    for k, v in SOURCE_REGISTRY.items():
        ch = v.get("capture_channel")
        if not ch or (channel and ch != channel):
            continue
        if v.get("paused") and not include_paused:
            continue
        sh = v.get("stale_hours")
        out[k] = {"label": v["label"], "channel": ch, "stale_hours": sh if sh is not None else DEFAULT_STALE_HOURS}
    return out


def hae_datatype_thresholds() -> list:
    """Per-HAE-sub-datatype liveness thresholds (CGM/water/BP/State of Mind/
    steps/workouts) — the streams that share the single apple_health partition, so
    a partition-level "fresh" can hide a months-dark sensor (D-4/#468). Migrated
    here from freshness_checker by #746 so every source threshold lives in this one
    registry. Each: {key, label, fields, stale_days, manual}. The checker's
    HAE_DATATYPES aliases this; compute_datatype_liveness reads it."""
    return [dict(d) for d in cast("list[dict[str, Any]]", SOURCE_REGISTRY["apple_health"].get("hae_datatypes", []))]


def field_feed_thresholds(source: str) -> list:
    """The `field_feeds` rows of `source` (#5097) — feeds carried as fields on another
    channel's DATE# rows, each {key, label, fields, stale_days, manual, note}. [] for a
    source with none."""
    return [dict(d) for d in cast("list[dict[str, Any]]", SOURCE_REGISTRY.get(source, {}).get("field_feeds", []))]


def hae_reader_surfaces() -> dict:
    """The HAE sub-datatypes that are ALSO published as current-looking statistics on
    a reader endpoint, keyed by datatype key (#3204).

    Each value is the datatype's `reader_surface` facet widened with its `label` and
    behavioural `stale_days`, so a caller ruling on published currency never has to
    re-open the registry to phrase the verdict::

        {"cgm": {"endpoint": "/api/glucose", "max_days_behind": 1,
                 "label": "CGM (glucose)", "stale_days": 3}}

    A datatype with no `reader_surface` facet is absent from this map by
    construction: it is captured and narrated, but nothing publishes it as today's
    number, so it has no reader-truth bar to hold. `lambdas/health/sensor_absence.py`
    is the ONE consumer that turns these into an ADR-104 verdict."""
    out: dict[str, dict[str, Any]] = {}
    for d in cast("list[dict[str, Any]]", SOURCE_REGISTRY["apple_health"].get("hae_datatypes", [])):
        rs = d.get("reader_surface")
        if not rs:
            continue
        out[d["key"]] = {**rs, "label": d["label"], "stale_days": d.get("stale_days")}
    return out


def manual_hae_datatype_keys() -> set:
    """The HAE sub-datatypes Matthew captures by hand (CGM/water/BP/State of Mind)
    — nudge-eligible, unlike the passive device streams (steps/workouts) which a
    reminder-to-log can't fix (#746)."""
    return {d["key"] for d in cast("list[dict[str, Any]]", SOURCE_REGISTRY["apple_health"].get("hae_datatypes", [])) if d.get("manual")}


# ── #4217: the coach -> instrument map, DERIVED by inverting `instrument_for` ────────


def coach_instruments() -> dict:
    """{coach_id: {"source", "datatype" (or None), "label", "behavioral"}} — every coach
    that some registry facet names as the coach whose domain instrument it is (#4217).

    Inverted from the `instrument_for` facets (source-level, or on an apple_health
    `hae_datatypes` entry), so the map exists in ONE place: a source gaining or losing a
    coach here changes what the analyzer asks for, what the stance writer writes, what
    the docket admits and what `/api/coaches`/`/api/coach/<id>`/`/api/coaching-dashboard`
    serve, with no second table to drift. A coach named by NO facet is deliberately
    absent from the map — it has no single instrument and is never gated by absence.
    `behavioral` is carried through because a behavioral source can only ever be
    behavioral-stale (a lapse), never dark (a sensor that stopped) — see
    health.instrument_presence. Raises on a coach claimed by two facets: one coach, one
    instrument, or the absence rule has no single answer.
    """
    out: dict[str, dict[str, Any]] = {}

    def _claim(coach_id: str, row: dict[str, Any]) -> None:
        if coach_id in out:
            raise ValueError(
                f"coach_instruments: {coach_id!r} is claimed by two instrument_for facets ({out[coach_id]['source']} and {row['source']})"
            )
        out[coach_id] = row

    for sid, v in SOURCE_REGISTRY.items():
        for coach_id in cast("tuple[str, ...]", v.get("instrument_for") or ()):
            _claim(
                str(coach_id),
                {"source": sid, "datatype": None, "label": str(v.get("label") or sid), "behavioral": bool(v.get("behavioral"))},
            )
        for d in cast("list[dict[str, Any]]", v.get("hae_datatypes", []) or []):
            for coach_id in cast("tuple[str, ...]", d.get("instrument_for") or ()):
                _claim(
                    str(coach_id), {"source": sid, "datatype": str(d["key"]), "label": str(d.get("label") or d["key"]), "behavioral": False}
                )
    return out


def catalog_entries() -> list:
    """Public data-source catalogue rows for site/data/data_sources.json
    (generated by scripts/v4_build_data_sources.py — never hand-edited).
    Sorted: load-bearing first, then by label."""
    posture_rank = {"load-bearing": 0, "portfolio": 1, "paused": 2, "archive": 3}
    rows = []
    for k, v in SOURCE_REGISTRY.items():
        if not v.get("metrics"):
            continue  # transport pipes aren't data sources
        if v.get("catalog") is False:
            continue  # #1669: wired but not yet publicly advertised (e.g. awaiting owner provisioning)
        rows.append(
            {
                "id": k,
                "name": v["label"],
                "category": v["category"],
                "metrics": v["metrics"],
                "method": v["method"],
                "posture": v["posture"],
            }
        )
    return sorted(rows, key=lambda r: (posture_rank.get(r["posture"], 9), r["name"]))


# ── #4630: the per-metric TRUTH facet — which stored field answers "what was the day's X?" ──
#
# The owner rule of 2026-10-04 ("capture all, interpret later", docs/CONVENTIONS.md): every
# writer stores its own source's value under that source and never picks a winner; the
# precedence lives HERE, and ONE read-side resolver (lambdas/common/metric_truth.py) applies
# it. A consumer never names a source or a field for a metric listed below — it calls the
# resolver (tests/test_steps_truth_resolver_4630.py fails on a direct read of a steps field).
#
# Facets per metric:
#   truth_source     — the source that wins whenever it has a usable value
#   unit             — the unit every field below is stored in (the resolver never converts)
#   fallback_order   — the sources the resolver consults, in order; truth_source is first
#   field_by_source  — the stored DATE# row field that carries the metric for each source
#   min_by_source    — the smallest POSITIVE value that counts as "has a count" for a source;
#                      a positive value below it is absent for the day (not zero); 0 is a
#                      zero report (see overlap_rule)
#   overlap_rule     — what happens when more than one source has a usable value:
#                      first_positive_else_first_zero = the first source in fallback_order
#                      with a POSITIVE value wins; only when none has one does the
#                      highest-precedence zero report stand (a genuine 0-step day, #1658)
#   ruling           — where the precedence was decided (or is pending)
#   mode             — OPTIONAL (#4975), how the sources combine; absent means "primary":
#                      primary        = today's behaviour: `overlap_rule` over fallback_order
#                      primary_backup = truth_source when it has a usable value, else the ONE
#                                       source named in `backup`; the answer names source_used
#                      mean           = the mean of the sources with a usable value (positives
#                                       only while any source has one), with n_sources and the
#                                       per-source values returned
#                      Which mode a metric uses is the OWNER's ruling (#4975 gate:owner, after
#                      the #4974 dual-wear agreement study) — never set one without his words.
#   backup           — primary_backup only: the fallback source (must be in fallback_order)
#   effective_from   — OPTIONAL (#6432), an ISO day: the facet's truth_source / fallback_order /
#                      ruling apply from this DATE# day on; a day before it resolves through
#   before           — {truth_source, fallback_order, ruling[, field_by_source]}: the earlier period's precedence
#                      (and, optionally, the stored field each source carried the metric in then).
#                      Same set of sources as fallback_order (so the fetch set never depends on
#                      the date); every other facet key is shared by both periods
#
# steps: HELD on #4644 Q4. Built on the recommended answer "4: yes — Whoop when both devices
# have a count": the phone delivers roughly 0.27-0.62 of the wrist's count on days it is not
# carried (treadmill, bike), and the two agree closely on outdoor-walk days. Garmin is paused
# (ADR-074) and stays last so pre-pause history still resolves; its 1000 floor is the one the
# site readers already applied to drop the phantom ~298 partial-sync row.
# #4979 — dual wear (Whoop + Apple Watch). Optional facet keys, read ONLY by
# `common.metric_truth.dual_wear` (the resolver never consults a companion):
#   companions       — {source: field}: a second instrument's value for the same metric, stored
#                      and reported beside the truth, labelled; NOT in fallback_order, so no
#                      `resolve` answer changes
#   companion_units  — {source: unit} when a companion's statistic differs from `unit`
#   labels           — {source: label} overriding the registry's source label (the watch's
#                      Tier-2 fields are Apple-DEVICE readings, so "Apple Watch", not "Apple Health")
#   blend            — never | pending | active. `active` IS mode "mean" over fallback_order;
#                      `never` can never be mode "mean"; `pending` = both tracked, no blend yet
#   blend_ruling / blend_reason — the words the state rests on
WATCH_BLEND_RULING = (
    "owner 2026-10-23 (#4975, Session CD): 'Track both, then blend' — a labelled blended average per metric only where "
    "the 30-night study (#4974) shows the two devices agree; HRV is never blended"
)
METRIC_TRUTH_BLEND_STATES = ("never", "pending", "active")

# #6432: the apple_health field holding the PACIFIC calendar day's step total (written by
# ingestion.health_auto_export_additive; every other apple_health day field keeps the UTC frame, #3677).
APPLE_PACIFIC_STEPS_FIELD = "steps_pacific_day"

#: #6432: the first full day the Apple Watch was worn — the day after `watch_first_day` (owner ruling 2026-11-29).
STEPS_APPLE_FIRST_FULL_DAY = (
    date.fromisoformat(SOURCE_REGISTRY["apple_health"]["watch_first_day"]["date"]) + timedelta(days=1)
).isoformat()

METRIC_TRUTH: dict[str, dict[str, Any]] = {
    # #6432 — owner ruling 2026-11-29: "Apple step counts should be source of truth now I have an
    # Apple Watch." From `effective_from` Apple Health (HealthKit's merged phone + watch count)
    # answers and Whoop is the fallback; a day BEFORE it resolves through `before` — the #4644 Q4
    # order — so pre-watch history is never rewritten with phone-only counts.
    # The Apple field from the switch is `steps_pacific_day`, the PACIFIC-day total
    # (health_auto_export_additive.PACIFIC_STEPS_FIELD): `steps` is the UTC-day sum (#3677 keeps the
    # apple_health frame UTC), which runs 16:00/17:00 Pacific to 16:00/17:00 Pacific and puts every
    # evening walk on the next day's row. A post-switch row without the Pacific field (not yet
    # recomputed) has no Apple candidate, so Whoop answers it — never a UTC-day count. Before the
    # switch the Apple fallback keeps reading `steps`, unchanged.
    # `effective_from` is the watch's first FULL day worn: the day after the registry's
    # `watch_first_day`. The first watch reading is 18:54 Pacific on watch_first_day, so that day's
    # Apple count is mostly the phone's (owner ruling 2026-11-29: switch on the first full day).
    "steps": {
        "truth_source": "apple_health",
        "unit": "count/day",
        "fallback_order": ("apple_health", "whoop", "garmin"),
        "field_by_source": {"whoop": "step_count", "apple_health": APPLE_PACIFIC_STEPS_FIELD, "garmin": "steps"},
        "min_by_source": {"whoop": 1, "apple_health": 1, "garmin": 1000},
        "overlap_rule": "first_positive_else_first_zero",
        "ruling": (
            "owner ruling 2026-11-29 (#6432): 'Apple step counts should be source of truth now I have an Apple Watch' — "
            "measured over 43 days with both devices on UTC-day Apple rows: Apple Health a median 212 steps/day below Whoop, "
            "median ratio 0.95, higher on 20 of 43 days; on PACIFIC-day Apple totals from the first full day worn "
            "(2026-10-18..2026-11-28, 42 days): a median 344 below, median ratio 0.96, higher on 17 of 42"
        ),
        "effective_from": STEPS_APPLE_FIRST_FULL_DAY,
        "before": {
            "truth_source": "whoop",
            "fallback_order": ("whoop", "apple_health", "garmin"),
            "field_by_source": {"whoop": "step_count", "apple_health": "steps", "garmin": "steps"},
            "ruling": "#4644 Q4 'yes — Whoop when both devices have a count' (owner 'all recommended', recorded 2026-10-17)",
        },
    },
    # vo2_max (#4976): the Apple Watch's estimate from now on, Garmin's stored estimates for the
    # history before it (the direct Garmin feed is retired, #4640 — its rows stay and stay
    # readable). The two are different vendors' estimators, so a reader that draws an arc across
    # both carries each point's `source` and says when the arc spans more than one device.
    "vo2_max": {
        "truth_source": "apple_health",
        "unit": "ml/kg/min",
        "fallback_order": ("apple_health", "garmin"),
        "field_by_source": {"apple_health": "vo2max", "garmin": "vo2_max"},
        "min_by_source": {"apple_health": 10, "garmin": 10},
        "overlap_rule": "first_positive_else_first_zero",
        "ruling": "#4976 + owner ruling 2026-10-17 (a): keep Whoop and the Apple Watch; Garmin's feed is retired (#4640)",
    },
    # #4975: the three Whoop-only vitals the scattered tables (mcp/config.py domain owners,
    # web/vitals_resolver.py) used to state by hand. Each is ONE source on mode "primary" —
    # exactly today's answer. Whether Apple Watch joins as a backup or into a mean is the
    # owner's ruling after the #4974 agreement study; Apple's HRV is SDNN and Whoop's is RMSSD,
    # so a `mean` over them is not arithmetic until that ruling names a conversion.
    # Keys are the vitals output names, deliberately NOT a stored field name: a facet keyed
    # "hrv" would silently re-route anomaly_detector's per-field baseline through the resolver.
    "hrv_ms": {
        "truth_source": "whoop",
        "unit": "ms (RMSSD)",
        "fallback_order": ("whoop",),
        "field_by_source": {"whoop": "hrv"},
        "min_by_source": {"whoop": 0},
        "overlap_rule": "first_positive_else_first_zero",
        "mode": "primary",
        "ruling": "#4975 gate:owner (mean vs primary/backup, after #4974) — pending; encodes today's Whoop-only answer",
        # #4979: the watch's HRV rides beside Whoop's, labelled, and is NEVER blended (owner 2026-10-23).
        "companions": {"apple_health": "hrv_sdnn_apple"},
        "companion_units": {"apple_health": "ms (SDNN)"},
        "labels": {"apple_health": "Apple Watch"},
        "blend": "never",
        "blend_ruling": WATCH_BLEND_RULING,
        "blend_reason": "HRV is never blended: Whoop reports RMSSD in sleep, the Apple Watch reports SDNN spot readings — two statistics",
    },
    "rhr_bpm": {
        "truth_source": "whoop",
        "unit": "bpm",
        "fallback_order": ("whoop",),
        "field_by_source": {"whoop": "resting_heart_rate"},
        "min_by_source": {"whoop": 0},
        "overlap_rule": "first_positive_else_first_zero",
        "mode": "primary",
        "ruling": "#4975 gate:owner (mean vs primary/backup, after #4974) — pending; encodes today's Whoop-only answer",
        # #4979: the watch's value rides beside Whoop's, labelled; a blend waits on #4974 (owner 2026-10-23).
        "companions": {"apple_health": "resting_heart_rate_apple"},
        "labels": {"apple_health": "Apple Watch"},
        "blend": "pending",
        "blend_ruling": WATCH_BLEND_RULING,
    },
    "sleep_hours": {
        "truth_source": "whoop",
        "unit": "hours",
        "fallback_order": ("whoop",),
        "field_by_source": {"whoop": "sleep_duration_hours"},
        "min_by_source": {"whoop": 0},
        "overlap_rule": "first_positive_else_first_zero",
        "mode": "primary",
        "ruling": "#4975 gate:owner (mean vs primary/backup, after #4974) — pending; encodes today's Whoop-only answer",
        # #4979: the watch's value rides beside Whoop's, labelled; a blend waits on #4974 (owner 2026-10-23).
        "companions": {"apple_health": "sleep_total_hours_apple"},
        "labels": {"apple_health": "Apple Watch"},
        "blend": "pending",
        "blend_ruling": WATCH_BLEND_RULING,
    },
}

METRIC_TRUTH_OVERLAP_KINDS = ("first_positive_else_first_zero",)
# #4975: how a metric's sources combine. "primary" is the default and today's behaviour.
METRIC_TRUTH_MODES = ("primary", "primary_backup", "mean")


def _validate_metric_truth() -> None:
    """Import-time shape check: a truth facet that names an unknown source or a source
    with no field is a resolver that silently answers None — refuse it at import."""
    for metric, facet in METRIC_TRUTH.items():
        order = tuple(facet["fallback_order"])
        if not order or order[0] != facet["truth_source"]:
            raise ValueError(f"METRIC_TRUTH[{metric!r}]: fallback_order must start with truth_source")
        if len(set(order)) != len(order):
            raise ValueError(f"METRIC_TRUTH[{metric!r}]: fallback_order repeats a source")
        if facet["overlap_rule"] not in METRIC_TRUTH_OVERLAP_KINDS:
            raise ValueError(f"METRIC_TRUTH[{metric!r}]: unknown overlap_rule {facet['overlap_rule']!r}")
        for src in order:
            if src not in SOURCE_REGISTRY:
                raise ValueError(f"METRIC_TRUTH[{metric!r}]: {src!r} is not a registered source")
            if src not in facet["field_by_source"]:
                raise ValueError(f"METRIC_TRUTH[{metric!r}]: no field_by_source entry for {src!r}")
        mode = facet.get("mode", "primary")
        if mode not in METRIC_TRUTH_MODES:
            raise ValueError(f"METRIC_TRUTH[{metric!r}]: unknown mode {mode!r}")
        if mode == "primary_backup":
            backup = facet.get("backup")
            if backup not in order[1:]:
                raise ValueError(f"METRIC_TRUTH[{metric!r}]: primary_backup needs a `backup` from fallback_order other than truth_source")
        elif "backup" in facet:
            raise ValueError(f"METRIC_TRUTH[{metric!r}]: `backup` is only meaningful in mode primary_backup")
        _validate_dual_wear(metric, facet, order, mode)
        _validate_period(metric, facet, order)


def _validate_period(metric: str, facet: dict, order: tuple) -> None:
    """#6432: a dated precedence switch — `effective_from` and `before` go together, and the
    earlier order covers exactly the same sources (the fetch set is date-free)."""
    if ("effective_from" in facet) != ("before" in facet):
        raise ValueError(f"METRIC_TRUTH[{metric!r}]: `effective_from` and `before` go together")
    if "before" not in facet:
        return
    eff = facet["effective_from"]
    if not (isinstance(eff, str) and len(eff) == 10 and eff[4] == "-" and eff[7] == "-"):
        raise ValueError(f"METRIC_TRUTH[{metric!r}]: effective_from must be an ISO day, got {eff!r}")
    before = facet["before"]
    if not {"truth_source", "fallback_order", "ruling"} <= set(before) <= {"truth_source", "fallback_order", "ruling", "field_by_source"}:
        raise ValueError(f"METRIC_TRUTH[{metric!r}]: `before` carries truth_source, fallback_order, ruling (+ optional field_by_source)")
    if "field_by_source" in before and set(before["field_by_source"]) != set(facet["field_by_source"]):
        raise ValueError(f"METRIC_TRUTH[{metric!r}]: before.field_by_source must name the same sources as field_by_source")
    b_order = tuple(before["fallback_order"])
    if not b_order or b_order[0] != before["truth_source"]:
        raise ValueError(f"METRIC_TRUTH[{metric!r}]: before.fallback_order must start with before.truth_source")
    if len(set(b_order)) != len(b_order) or set(b_order) != set(order):
        raise ValueError(f"METRIC_TRUTH[{metric!r}]: before.fallback_order must be the same sources as fallback_order")


def _validate_dual_wear(metric: str, facet: dict, order: tuple, mode: str) -> None:
    """#4979: the companion / blend facet keys (see the WATCH_BLEND_RULING block)."""
    blend = facet.get("blend", "active" if mode == "mean" else "pending")
    if blend not in METRIC_TRUTH_BLEND_STATES:
        raise ValueError(f"METRIC_TRUTH[{metric!r}]: unknown blend {blend!r}")
    if blend == "never" and mode == "mean":
        raise ValueError(f"METRIC_TRUTH[{metric!r}]: blend 'never' cannot be mode mean")
    if (blend == "active") != (mode == "mean"):
        raise ValueError(f"METRIC_TRUTH[{metric!r}]: blend 'active' and mode 'mean' go together")
    for src in facet.get("companions", {}):
        if src not in SOURCE_REGISTRY:
            raise ValueError(f"METRIC_TRUTH[{metric!r}]: companion {src!r} is not a registered source")
        if src in order:
            raise ValueError(f"METRIC_TRUTH[{metric!r}]: companion {src!r} is also in fallback_order")


_validate_metric_truth()


def metric_truth(metric: str, day: Optional[str] = None) -> dict:
    """The truth facet for `metric` (a copy — callers cannot mutate the registry).

    `day` (ISO, optional, #6432): for a facet with a dated precedence switch, a day before its
    `effective_from` gets the `before` period's truth_source / fallback_order / ruling. No day
    means the current precedence (the facet as written).

    Raises KeyError for a metric with no facet: a resolver asked about an unresolved
    metric must fail loudly rather than guess a source."""
    facet = METRIC_TRUTH[metric]
    if day and "before" in facet and str(day)[:10] < facet["effective_from"]:
        facet = {**facet, **facet["before"]}
    return {
        **facet,
        "fallback_order": tuple(facet["fallback_order"]),
        "field_by_source": dict(facet["field_by_source"]),
        "min_by_source": dict(facet["min_by_source"]),
        "mode": facet.get("mode", "primary"),  # #4975: absent = primary (today's behaviour)
        "companions": dict(facet.get("companions", {})),  # #4979: absent = no second instrument
        "companion_units": dict(facet.get("companion_units", {})),
        "labels": dict(facet.get("labels", {})),
        "blend": facet.get("blend", "active" if facet.get("mode") == "mean" else "pending"),  # absent: follows the mode
    }
