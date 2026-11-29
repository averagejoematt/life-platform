"""
lambdas/web/site_api_data.py — domain-data endpoint handlers.

Extracted from lambdas/web/site_api_lambda.py (P1.1 Phase B step 6, 2026-05-26).
The vitals-adjacent cluster (glucose / sleep / circadian / phenoage / labs /
genome) and the intelligence-adjacent cluster (correlations / forecast /
scenarios / state_of_matthew / inference_receipt / wrong / pillar_coupling) were
split out into site_api_vitals.py and site_api_intelligence.py respectively
(#1240). What remains here is the genuine data grab-bag: habits, experiments,
the ledger/discoveries, pipeline freshness, and the S3-config passthroughs.

Endpoints routed from this module (kept in sync by tests/test_site_api_data_split.py):
  /api/changes-since, /api/observatory_week
  /api/cycle_compare, /api/survival
  /api/device_agreement, /api/last_sync, /api/source_freshness, /api/presence
  /api/discoveries, /api/ledger, /api/what_changed
  /api/experiments, /api/supplements, /api/vice_streaks, /api/fulfillment_ritual,
  /api/fulfillment_index
  /api/character_calibration (#1409 — felt-reality calibration ledger, aggregates only)
  /api/habits, /api/habit_streaks, /api/habit_registry
  /api/routine (#1066 — the prescribed training block, counts-only projection)
  /api/session (E3 #4182 — today's session as it will be lifted: names, sets × reps, the load in lb; owner ruling 2026-09-26)
  /api/tools_baseline, /api/platform_stats
  /api/protocols, /api/domains

  Handler bodies were extracted into cohesive web/site_api_{freshness,habits,
  protocols,ledger,fulfillment,rollups}.py modules (#1654). This file keeps the
  routed entrypoints as thin delegators plus the shared + monkeypatched state the
  split modules read back through the `_g` facade-globals hand-off (each delegator
  passes its own globals()), so routes, contracts, and the test monkeypatch surface
  are unchanged.
"""

import json
import os
import time
from datetime import datetime, timezone
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from common import activity_publication as _activity_publication
from experiment import habit_causality
from ingestion.source_registry import (  # #392: canonical source classification (bundled lambdas/ tree)
    DEFAULT_STALE_HOURS as _FRESHNESS_DEFAULT_STALE_HOURS,
    engagement_channels,
    manual_capture_sources,
    public_board_sources,
    public_paused_sources,
    stale_hours_overrides,
)

from web.site_api_common import (
    EXPERIMENT_START,
    PT,
    S3_REGION,
    USER_PREFIX,
    _decimal_to_float,
    _experiment_date,
    _is_blocked_vice,
    _load_s3_json,
    _query_source,
    config_cache_valid,
    logger,
    pre_start_meta,
    table,
)

# These names have no in-file use of their own — they are the facade's re-export /
# monkeypatch surface: the split handlers read them via the `_g` hand-off (`_g["<name>"]`,
# where _g is a delegator's globals()), and tests read/patch them on this module
# (e.g. sad._query_source, sad.EXPERIMENT_START, sad.PT). Referenced so the linter counts
# them as used.
__reexport__ = (_query_source, _experiment_date, pre_start_meta, EXPERIMENT_START, _FRESHNESS_DEFAULT_STALE_HOURS, PT, habit_causality)

# ── Split handler modules — the logic lives here; delegated to at call time. Each
# handler receives this facade's globals() (`_g`) from its delegator and reads the
# injectable/monkeypatched state via `_g["<name>"]`. The helpers do NOT import this
# module, so there is no import cycle.
from web import (
    site_api_freshness as _freshness,
    site_api_fulfillment as _fulfillment,
    site_api_habits as _habits,
    site_api_ledger as _ledger,
    site_api_protocols as _protocols,
    site_api_rollups as _rollups,
)

# ── Source freshness registries (public pipeline-status feed, #392) ──────────
# Derived from the ONE canonical registry (source_registry.py). Kept on the facade
# because tests read/patch them here (sad._FRESHNESS_SOURCES, …) and the split
# freshness handlers read them back via the `_g` hand-off.
# Owner ruling 2026-11-03: every public liveness pool is restricted to PUBLIC sources
# (common.activity_publication) — the journal's freshness, sync and presence are private activity.
_FRESHNESS_SOURCES = _activity_publication.public_mapping(public_board_sources())
_FRESHNESS_STALE_HOURS = stale_hours_overrides(_FRESHNESS_SOURCES)
_FRESHNESS_PAUSED = _activity_publication.public_mapping(public_paused_sources())
_MANUAL_CAPTURE = _activity_publication.public_mapping(manual_capture_sources())

# #975: the manual engagement channels (food / training / habits) the engine derives
# from — read by the cockpit presence row via the `_g` hand-off. The journal channel is
# private activity and is not published (owner ruling 2026-11-03).
_ENGAGEMENT_CHANNELS = _activity_publication.public_mapping(engagement_channels())

# Genesis dates per cycle — the explicit record (SSM holds only the current cycle
# number). Read by the rollup handlers (cycle_compare / survival) via the `_g` hand-off;
# tests patch it here.
CYCLE_GENESES = {
    1: "2026-04-01",  # original launch (Day 1)
    2: "2026-06-01",  # first reset (ADR-077 tooling)
    3: "2026-06-08",  # baseline 311.62
    4: "2026-06-14",  # current run — Sunday-anchored routine (baseline 306.87)
    5: "2026-07-12",  # appended by restart_pipeline --close-cycle
    6: "2026-07-13",  # appended by restart_pipeline --close-cycle
    7: "2026-07-18",  # appended by restart_pipeline --close-cycle
    8: "2026-07-19",  # appended by restart_pipeline --close-cycle
    9: "2026-07-20",  # appended by restart_pipeline --close-cycle
    10: "2026-07-22",  # appended by restart_pipeline --close-cycle
    11: "2026-07-27",  # appended by restart_pipeline --close-cycle
    12: "2026-08-03",  # appended by restart_pipeline --close-cycle
    13: "2026-08-10",  # appended by restart_pipeline --close-cycle
    14: "2026-08-17",  # appended by restart_pipeline --close-cycle
    15: "2026-09-01",  # appended by restart_pipeline --close-cycle
    # CORRECTED IN PLACE 2026-09-04, not appended: the cycle-16 re-anchor was mis-dated to
    # Friday and caught ~1h in, before any weigh-in, brief or published prereg. Re-anchored
    # to the intended Saturday with --no-close-cycle, so cycle 16 keeps its number and no
    # 1-day phantom cycle enters this registry (which prereg_seal_gate.py iterates — a
    # closed-unsealed cycle 16 would have needed a permanent grandfather record).
    16: "2026-09-05",
    17: "2026-09-06",  # appended by restart_pipeline --close-cycle
}

# Genesis dates that were WRITTEN INTO THE RECORD and then abandoned — the reset ran and
# stamped rows with `tombstoned_reason = experiment_restart_<date>`, and only afterwards
# was the anchor moved. Maps the abandoned genesis date -> the cycle number it was
# opening, so a provenance read of those rows still RESOLVES (#3621).
#
# 2026-09-04 -> 16: the entry above says the cycle-16 re-anchor was corrected in place,
# which is true of this registry and false of the table. restart_intelligence_wipe.py
# writes `tombstoned_reason`/`cycle`/`tombstoned_at` with if_not_exists PRECISELY so a
# later reset can never overwrite the generation a record was first archived in (#1202,
# ADR-077) — which is exactly why an in-place correction here could not reach the rows
# the Friday run had already stamped. 328 of them were still live on 2026-09-20, all
# stamped cycle=15 (the cycle that run closed), and `closing_cycle_for_genesis` returned
# None for every one. Re-putting those 328 reason strings is REJECTED: it would destroy
# the record that the Friday genesis was written at all. The alias is how the record
# stays true in both directions — the Friday date happened, and it belongs to cycle 16.
ABANDONED_GENESES = {
    "2026-09-04": 16,
}

# #1066: container cache for the training-phase registry (read by the routine handler
# via the `_g` hand-off; the routine test patches sad._load_phase_state).
_phase_state_cache = None
_phase_state_cache_at = None  # #2019 — TTL stamp; None = pinned (test injection)


def _days_dark(last_update: str, now: datetime) -> int | None:
    """Whole days between a source's newest YYYY-MM-DD record and `now`, floored at
    0; None when there is no last_update. The "dark N days" figure for the public
    degraded stamp — computed, never fabricated (ADR-104)."""
    if not last_update:
        return None
    try:
        last = datetime.strptime(last_update[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None
    return max(0, (now.date() - last.date()).days)


def _load_phase_state() -> dict:
    """The training phase the site names — the SAME source the Hevy titles read (#5576): the weekly phase evaluator's
    `PHASE#STATE` row (`routine_title.resolve_title_phase`: its title, and `since` = the recorded transition date), with
    config/training_phases.json (ADR-067, canonical root config/ prefix) as the fallback while no STATE row exists or it
    cannot be read. The file still supplies the ordered `phases`. Only `current` / `current_started` leave this function
    for the public route (`site_api_protocols.routine` projects exactly those two); `phase_source` stays internal.
    Container-cached like the other S3 config reads."""
    global _phase_state_cache, _phase_state_cache_at
    if _phase_state_cache is None or not config_cache_valid(_phase_state_cache_at):
        file_state = _load_s3_json("config/training_phases.json", "training_phases") or {}
        _phase_state_cache = _with_evaluator_phase(file_state)
        _phase_state_cache_at = time.monotonic()
    return _phase_state_cache


def _with_evaluator_phase(file_state: dict) -> dict:
    """#5576: `file_state` with `current` / `current_started` taken from the evaluator's STATE row when one is readable —
    through `routine_title`'s own reader and `phase_evaluator.title_phase`, so a phase change moves the site and the Hevy
    title prefix together. One GetItem on the one STATE key; nothing else in the partition is read (its other rows are
    owner-only, `privacy.field_tiers`). Fail-soft: an unreadable row is the file, unchanged."""
    try:
        from common.constants import EXPERIMENT_START_DATE
        from training import phase_evaluator, routine_title

        got = phase_evaluator.title_phase(routine_title.read_phase_state_row())
    except Exception as e:  # noqa: BLE001 — the site still names the file's phase
        logger.warning("[routine] phase STATE unread (%s) — the site reads training_phases.json", type(e).__name__)
        got = None
    if got is None:
        return {**file_state, "phase_source": "training_phases_json"}
    title, since = got
    return {**file_state, "current": title, "current_started": since or EXPERIMENT_START_DATE, "phase_source": "phase_evaluator_state"}


def _experiment_catalog(exclude_ids: set, exclude_names: set) -> list:
    """experiment_library.json → display items tagged origin='library', so the page
    shows the pipeline (planned/backlog experiments) even when nothing is running."""
    S3_BUCKET = os.environ.get("S3_BUCKET", "matthew-life-platform")
    out: list[dict[str, Any]] = []
    try:
        s3_client = boto3.client("s3", region_name=S3_REGION)
        obj = s3_client.get_object(Bucket=S3_BUCKET, Key="config/experiment_library.json")
        lib = json.loads(obj["Body"].read())
    except Exception as e:
        logger.warning("[experiments] library unavailable: %s", e)
        return out
    for exp in lib.get("experiments") or []:
        # #2240: same never-public-vocabulary screen the challenge routes apply —
        # name AND id (a keyword often lives only in the id, ER-06).
        if _is_blocked_vice(exp.get("name", "")) or _is_blocked_vice(exp.get("id", "") or ""):
            continue
        if exp.get("id") in exclude_ids:
            continue
        if (exp.get("name") or "").strip().lower() in exclude_names:
            continue
        # library status: 'active' = promoted/ready to run → "available"; else backlog.
        # #1984: in PRACTICE every status=="active" entry today is one of the standing
        # supplement protocols /protocols/discoveries also surfaces (site_api_ledger.
        # discoveries, #1089) — already running, not "available to start". This shelf
        # label is deliberately left generic rather than special-cased for supplements:
        # "active" can legitimately mean "promoted, ready to run" for a future non-
        # standing entry, and this catalog has no way to tell the two meanings apart
        # without the same registry cross-check discoveries() now does. See #1984 for
        # the open question of whether the library needs a dedicated status distinct
        # from "promoted, ready to run" for a carried standing protocol.
        shelf = "available" if exp.get("status") == "active" else "backlog"
        out.append(
            {
                "id": exp.get("id"),
                "name": exp.get("name", "Unnamed"),
                "status": shelf,
                "origin": "library",
                # Substitute the {duration} token in the library hypothesis_template (was
                # rendering literally: "16:8 fasting for {duration} days will reduce...").
                "hypothesis": (exp.get("hypothesis_template", "") or "").replace(
                    "{duration}", str(exp.get("suggested_duration_days") or "several")
                ),
                "pillar": exp.get("pillar", ""),
                "difficulty": exp.get("difficulty"),
                "evidence_tier": exp.get("evidence_tier"),
                "result_summary": exp.get("why_it_matters", "") or exp.get("description", ""),
                "planned_duration_days": exp.get("suggested_duration_days"),
                "tags": exp.get("tags", []),
                "votes": exp.get("votes", 0),
                # Source attribution: where the idea came from. #1983 — source_url is now
                # an EXPLICIT, resolved field on the entry (it must point at the paper
                # evidence_citation names), not the first evidence_for URL, which could
                # silently serve a different paper under the citation's label. Entries with
                # no verified source carry citation_status='no-direct-study' + a note, so a
                # reader can tell "unlinked" from "no study exists".
                "evidence_citation": exp.get("evidence_citation"),
                "source_url": exp.get("source_url") or ((exp.get("evidence_for") or [{}])[0] or {}).get("url"),
                "citation_status": exp.get("citation_status"),
                "citation_note": exp.get("citation_note"),
            }
        )
    # most-voted backlog first, then alphabetical
    out.sort(key=lambda x: (-(x.get("votes") or 0), x.get("name", "").lower()))
    return out


def _habits_from_habitify() -> list:
    """Latest Habitify record → [{name, group, frequency, scheduled_today}], filtered."""
    pk = f"{USER_PREFIX}habitify"
    resp = table.query(KeyConditionExpression=Key("pk").eq(pk), ScanIndexForward=False, Limit=1)
    items = _decimal_to_float(resp.get("Items", []))
    if not items:
        return []
    # Owner ruling 2026-11-03: a private habit (the journal, by Habitify id) is not a public habit.
    statuses = _activity_publication.public_habit_statuses(items[0].get("habit_statuses") or {})
    out = []
    for name, st in statuses.items():
        if _is_blocked_vice(name):
            continue
        st = st if isinstance(st, dict) else {}
        out.append(
            {
                "name": name,
                "group": st.get("group") or "Other",
                "frequency": st.get("periodicity") or "daily",
                "scheduled_today": bool(st.get("scheduled_today", True)),
            }
        )
    return out


def handle_tools_baseline() -> dict:
    """GET /api/tools_baseline — thin entrypoint; logic in rollups split module."""
    return _rollups.tools_baseline(_g=globals())


def handle_platform_stats() -> dict:
    """GET /api/platform_stats — thin entrypoint; logic in rollups split module."""
    return _rollups.platform_stats()


def handle_source_freshness() -> dict:
    """GET /api/source_freshness — thin entrypoint; logic in freshness split module."""
    return _freshness.source_freshness(_g=globals())


def handle_device_agreement() -> dict:
    """GET /api/device_agreement — thin entrypoint; logic in freshness split module."""
    return _freshness.device_agreement(_g=globals())


def handle_last_sync() -> dict:
    """GET /api/last_sync — thin entrypoint; logic in freshness split module."""
    return _freshness.last_sync(_g=globals())


def handle_presence() -> dict:
    """GET /api/presence — thin entrypoint; logic in freshness split module."""
    return _freshness.presence(_g=globals())


def handle_ledger() -> dict:
    """GET /api/ledger — thin entrypoint; logic in ledger split module."""
    return _ledger.ledger(_g=globals())


def handle_what_changed() -> dict:
    """GET /api/what_changed — thin entrypoint; logic in ledger split module."""
    return _ledger.what_changed(_g=globals())


def handle_discoveries() -> dict:
    """GET /api/discoveries — thin entrypoint; logic in ledger split module."""
    return _ledger.discoveries(_g=globals())


def handle_habit_streaks() -> dict:
    """GET /api/habit_streaks — thin entrypoint; logic in habits split module."""
    return _habits.habit_streaks(_g=globals())


def handle_experiments() -> dict:
    """GET /api/experiments — thin entrypoint; logic in protocols split module."""
    return _protocols.experiments(_g=globals())


def handle_supplements() -> dict:
    """GET /api/supplements — thin entrypoint; logic in protocols split module."""
    return _protocols.supplements(_g=globals())


def handle_routine() -> dict:
    """GET /api/routine — thin entrypoint; logic in protocols split module."""
    return _protocols.routine(_g=globals())


def handle_session() -> dict:
    """GET /api/session — thin entrypoint; logic in protocols split module (E3, #4182)."""
    return _protocols.session(_g=globals())


def handle_vice_streaks() -> dict:
    """GET /api/vice_streaks — thin entrypoint; logic in habits split module."""
    return _habits.vice_streaks(_g=globals())


def handle_character_calibration() -> dict:
    """GET /api/character_calibration — thin entrypoint; logic in fulfillment split module."""
    return _fulfillment.character_calibration(_g=globals())


def handle_fulfillment_ritual() -> dict:
    """GET /api/fulfillment_ritual — thin entrypoint; logic in fulfillment split module."""
    return _fulfillment.fulfillment_ritual(_g=globals())


def handle_fulfillment_index() -> dict:
    """GET /api/fulfillment_index — thin entrypoint; logic in fulfillment split module."""
    return _fulfillment.fulfillment_index(_g=globals())


def handle_habits() -> dict:
    """GET /api/habits — thin entrypoint; logic in habits split module."""
    return _habits.habits(_g=globals())


def handle_protocols() -> dict:
    """GET /api/protocols — thin entrypoint; logic in protocols split module."""
    return _protocols.protocols(_g=globals())


def handle_domains() -> dict:
    """GET /api/domains — thin entrypoint; logic in protocols split module."""
    return _protocols.domains(_g=globals())


def handle_habit_registry() -> dict:
    """GET /api/habit_registry — thin entrypoint; logic in habits split module."""
    return _habits.habit_registry(_g=globals())


def handle_changes_since(qs: dict = None) -> dict:
    """GET /api/changes-since — thin entrypoint; logic in rollups split module."""
    return _rollups.changes_since(qs, _g=globals())


def handle_observatory_week(qs: dict = None) -> dict:
    """GET /api/observatory_week — thin entrypoint; logic in rollups split module."""
    return _rollups.observatory_week(qs, _g=globals())


def handle_cycle_compare() -> dict:
    """GET /api/cycle_compare — thin entrypoint; logic in rollups split module."""
    return _rollups.cycle_compare(_g=globals())


def handle_survival() -> dict:
    """GET /api/survival — thin entrypoint; logic in rollups split module."""
    return _rollups.survival(_g=globals())
