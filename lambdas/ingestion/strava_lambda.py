"""
strava_lambda.py — Strava ingestion via SIMP-2 framework (P4.1, 2026-05-17).

5th of 8. OAuth-refresh-on-expiry. Fetches activities per day (framework's
per-date loop); enriches with HR zones + recovery streams for activities
that have heartrate data.

Source-specific concerns preserved:
  - OAuth refresh with 5-min expiry buffer
  - Activity HR zone fetch (Phase 2 enrichment)
  - HR recovery streams for ≥10-min activities (Feature #8)
  - Multi-device dedup (Whoop + Garmin + Apple Watch overlap)
  - Field presence validation logging (F2.5)
  - Daily aggregates: total_distance, moving_time, elevation, zone2

DDB shape unchanged from pre-migration.
"""

import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import boto3

try:
    from common.platform_logger import get_logger

    logger = get_logger("strava")
except ImportError:
    logger = logging.getLogger("strava")
    logger.setLevel(logging.INFO)

from common.numeric import decimals_to_float
from common.strava_read_seam import dedup_activities  # #6685: day totals count each session once (the read seam's rule)

from ingestion import strava_population
from ingestion.ingestion_framework import IngestionConfig, run_ingestion

SECRET_NAME = os.environ.get("SECRET_NAME", "life-platform/strava")
REGION = os.environ.get("AWS_REGION", "us-west-2")
USER_ID = os.environ.get("USER_ID", "matthew")

# Module-level CloudWatch client for writeback-failure metric (P3.6 pattern)
_cw = boto3.client("cloudwatch", region_name=REGION)


# ── Strava API helpers ────────────────────────────────────────────────────────


# Strava's API base URL is moving (#6578). June 2026 announced https://api-v3.strava.com from
# 2027-01-04; Strava's December 2026 developer email WITHDREW that: the new base is
# https://v3.api.strava.com, NOT available on 2027-01-04, date "early 2027", to be announced.
# Strava asked integrators not to deploy the switch and to keep using the current base.
# The switch is therefore disarmed (SWITCH_DATE = None). When Strava confirms the date, set it
# here (UTC) and the date gate + legacy fallback below take over again.
# OAuth token refresh is NOT part of the announced change and stays on www.strava.com.
STRAVA_API_BASE_LEGACY = "https://www.strava.com/api/v3"
STRAVA_API_BASE_NEW = "https://v3.api.strava.com"
STRAVA_API_BASE_SWITCH_DATE = None  # unannounced — do not set until Strava confirms availability
STRAVA_OAUTH_TOKEN_URL = "https://www.strava.com/oauth/token"


def strava_api_base(now: datetime = None) -> str:
    """The REST base URL to call at `now` (default: the current instant)."""
    if STRAVA_API_BASE_SWITCH_DATE is None:
        return STRAVA_API_BASE_LEGACY
    now = now or datetime.now(timezone.utc)
    return STRAVA_API_BASE_NEW if now >= STRAVA_API_BASE_SWITCH_DATE else STRAVA_API_BASE_LEGACY


def _refresh_oauth(secret: dict) -> dict:
    """Refresh the access token using the refresh_token grant. Mutates+returns secret."""
    logger.info("Refreshing Strava access token...")
    data = urllib.parse.urlencode(
        {
            "client_id": secret["client_id"],
            "client_secret": secret["client_secret"],
            "refresh_token": secret["refresh_token"],
            "grant_type": "refresh_token",
        }
    ).encode()
    req = urllib.request.Request(STRAVA_OAUTH_TOKEN_URL, data=data, method="POST")
    from common.http_retry import urlopen_with_retry

    with urlopen_with_retry(req, timeout=30) as resp:
        result = json.loads(resp.read())
    secret["access_token"] = result["access_token"]
    secret["refresh_token"] = result["refresh_token"]
    secret["expires_at"] = result["expires_at"]
    return secret


def _strava_get(url: str, secret: dict) -> tuple:
    """GET with Bearer token; auto-refresh if token within 5 min of expiry."""
    if datetime.now(timezone.utc).timestamp() >= secret.get("expires_at", 0) - 300:
        secret = _refresh_oauth(secret)
    try:
        return _strava_open(url, secret), secret
    except urllib.error.URLError as e:
        # The new host's path layout is unverified until the 2027-01-04 cutover (#6578): a
        # connection/DNS failure or a 404 there retries ONCE on the legacy base. 401/429/5xx
        # (HTTPError with another code) are real errors and are never retried on the old base.
        if not url.startswith(STRAVA_API_BASE_NEW) or (isinstance(e, urllib.error.HTTPError) and e.code != 404):
            raise
        legacy_url = STRAVA_API_BASE_LEGACY + url[len(STRAVA_API_BASE_NEW) :]
        logger.warning("STRAVA-NEW-BASE-FALLBACK new base failed (%s) — retrying once on the legacy base", e)
        return _strava_open(legacy_url, secret), secret


def _strava_open(url: str, secret: dict):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {secret['access_token']}"})
    from common.http_retry import urlopen_with_retry

    with urlopen_with_retry(req, timeout=30) as resp:
        return json.loads(resp.read())


def _fetch_activities_in_range(secret: dict, after_ts: float, before_ts: float):
    """Page through all activities in a time window."""
    activities, page = [], 1
    while True:
        url = f"{strava_api_base()}/athlete/activities" f"?after={int(after_ts)}&before={int(before_ts)}&per_page=100&page={page}"
        batch, secret = _strava_get(url, secret)
        if not batch:
            break
        activities.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return activities, secret


def _fetch_activity_zones(strava_id: str, secret: dict) -> tuple:
    """HR zones for a single activity. Returns ({zone1_sec, zone2_sec, ...}, secret)."""
    url = f"{strava_api_base()}/activities/{strava_id}/zones"
    try:
        result, secret = _strava_get(url, secret)
    except urllib.error.HTTPError as e:
        # Degrade gracefully — a missing/gated enrichment must NOT drop the activity.
        # 404/422 = no zones; 402 = Strava gates detailed data for this app/activity;
        # 429 = rate-limited. In all cases keep the summary activity.
        if e.code in (402, 404, 422, 429):
            logger.info("Strava zones skipped for %s (HTTP %s) — keeping summary", strava_id, e.code)
            return {}, secret
        raise
    zones = {}
    for z in result:
        if z.get("type") != "heartrate":
            continue
        for i, bucket in enumerate(z.get("distribution_buckets", []), start=1):
            zones[f"zone{i}_seconds"] = bucket.get("time", 0)
    return zones, secret


def _fetch_activity_streams(strava_id: str, secret: dict) -> tuple:
    """HR streams for recovery metric (60s drop after exercise)."""
    url = f"{strava_api_base()}/activities/{strava_id}/streams" f"?keys=heartrate,time&key_by_type=true"
    try:
        result, secret = _strava_get(url, secret)
    except urllib.error.HTTPError as e:
        # Same graceful degradation as zones — 402 (gated detailed data) / 429
        # (rate limit) / 404 / 422 must not drop the activity; keep the summary.
        if e.code in (402, 404, 422, 429):
            logger.info("Strava streams skipped for %s (HTTP %s) — keeping summary", strava_id, e.code)
            return {}, secret
        raise
    hr = result.get("heartrate", {}).get("data") if isinstance(result, dict) else None
    if not hr:
        return {}, secret
    peak = max(hr)
    peak_idx = hr.index(peak)
    after = hr[peak_idx : peak_idx + 60]
    if len(after) < 30:
        return {}, secret
    return {
        "hr_peak": peak,
        "hr_30s_recovery": peak - hr[peak_idx + 29],
        "hr_60s_recovery": peak - hr[peak_idx + 59] if len(after) >= 60 else None,
    }, secret


def _stored_enrichment(date_str: str) -> dict:
    """Per-activity vendor enrichment already stored for ``date_str``: {strava_id: {...}}.

    #4626: zones and the HR-recovery stream never change once the vendor has computed them,
    but the trailing-3-days refresh re-fetched both for every heart-rate activity on every run.
    Each entry carries the stored zone fields, any ``hr_recovery`` and the ``elapsed_time_seconds``
    they were computed against (an edit that changes the duration invalidates the reuse).
    Fail-soft: any read problem returns {} and the caller simply re-fetches, as before.
    """
    try:
        table = boto3.resource("dynamodb", region_name=REGION).Table(os.environ.get("TABLE_NAME", "life-platform"))
        item = table.get_item(Key={"pk": f"USER#{USER_ID}#SOURCE#strava", "sk": f"DATE#{date_str}"}).get("Item") or {}
    except Exception as e:  # noqa: BLE001 — enrichment reuse is an optimisation, never a dependency
        logger.warning("strava stored-enrichment read failed for %s (re-fetching): %s", date_str, e)
        return {}
    # #5255: boto3 hands every stored number back as Decimal, and a reused zone summed beside a
    # re-fetched (float) one in transform() raised `Decimal + float`, erroring the whole day on
    # every re-ingest. Normalise once, here at the read boundary, so nothing stored leaves as Decimal.
    item = decimals_to_float(item)
    out = {}
    for act in item.get("activities") or []:
        if not isinstance(act, dict) or not act.get("strava_id"):
            continue
        zones = {k: v for k, v in act.items() if k.startswith("zone") and k.endswith("_seconds") and k[4:-8].isdigit()}
        out[str(act["strava_id"])] = {
            "zones": zones,
            "hr_recovery": act.get("hr_recovery") or {},
            "elapsed": act.get("elapsed_time_seconds"),
        }
    return out


def _normalize(activity: dict, zone_data: dict = None, hr_recovery: dict = None) -> dict:
    result = {
        "strava_id": str(activity.get("id", "")),
        "name": activity.get("name", ""),
        "type": activity.get("type", ""),
        "sport_type": activity.get("sport_type", ""),
        "start_date": activity.get("start_date", ""),
        "start_date_local": activity.get("start_date_local", ""),
        "timezone": activity.get("timezone", ""),
        "moving_time_seconds": activity.get("moving_time"),
        "elapsed_time_seconds": activity.get("elapsed_time"),
        "distance_meters": activity.get("distance"),
        # #2331 / ADR-104: `if activity.get("distance")` collapsed a genuine zero to
        # absent, and un-collapsing it blindly would have swept every gym session into
        # the distance population. `strava_population` decides membership per activity
        # type AND per measurement channel — see that module for the rule and the
        # archive evidence behind it.
        "distance_miles": strava_population.distance_miles(activity, activity.get("distance")),
        "total_elevation_gain_meters": activity.get("total_elevation_gain"),
        "total_elevation_gain_feet": strava_population.elevation_gain_feet(activity, activity.get("total_elevation_gain")),
        "elev_high_meters": activity.get("elev_high"),
        "elev_low_meters": activity.get("elev_low"),
        "average_speed_ms": activity.get("average_speed"),
        "max_speed_ms": activity.get("max_speed"),
        "average_heartrate": activity.get("average_heartrate"),
        "max_heartrate": activity.get("max_heartrate"),
        "has_heartrate": activity.get("has_heartrate", False),
        "average_watts": activity.get("average_watts"),
        "max_watts": activity.get("max_watts"),
        "weighted_average_watts": activity.get("weighted_average_watts"),
        "kilojoules": activity.get("kilojoules"),
        "device_watts": activity.get("device_watts", False),
        "average_cadence": activity.get("average_cadence"),
        "pr_count": activity.get("pr_count", 0),
        "achievement_count": activity.get("achievement_count", 0),
        "kudos_count": activity.get("kudos_count", 0),
        "trainer": activity.get("trainer", False),
        "commute": activity.get("commute", False),
        "manual": activity.get("manual", False),
        "private": activity.get("private", False),
        "gear_id": activity.get("gear_id"),
        "device_name": activity.get("device_name"),
        "summary_polyline": activity.get("map", {}).get("summary_polyline", ""),
        "location_city": activity.get("location_city"),
        "location_state": activity.get("location_state"),
        "location_country": activity.get("location_country"),
    }
    if zone_data:
        result.update(zone_data)
    if hr_recovery:
        result["hr_recovery"] = hr_recovery
    return result


# #5696 (capture-all, interpret later): there is NO ingest-time dedupe. Until 2026-11 a
# `_dedup` here dropped any activity starting within 120 s of another, whatever its sport,
# and on a richness tie kept the EARLIER one — 7 vendor activities in the 90 days to
# 2026-11-10 were never stored, one of them the Apple Watch's own 10-18 walk, lost to a
# 17-minute WHOOP chunk of it. Every activity the vendor lists is stored; duplicate copies of
# one session are resolved at read time by `common.strava_read_seam` (same sport, starts
# within 15 min, or a cross-device >= 80% containment), which keeps the richer copy.


# ── SIMP-2 callbacks ──────────────────────────────────────────────────────────

_secret_cache = {"secret": None}


def authenticate(secret_data: dict) -> dict:
    """Refresh on every invocation if within 5-min expiry buffer (matches old)."""
    secret = dict(secret_data)
    if datetime.now(timezone.utc).timestamp() >= secret.get("expires_at", 0) - 300:
        secret = _refresh_oauth(secret)
    _secret_cache["secret"] = secret
    return secret


def fetch_day(credentials: dict, date_str: str) -> dict | None:
    """Fetch one local day of Strava activities, keyed by the activity's local date.

    A record is keyed by the activity's local calendar date (``start_date_local``)
    so the day matches how the platform reports it (Pacific). But Strava's
    ``/athlete/activities`` window is expressed in UTC *instants*, and the two
    clocks disagree at the day boundary: an evening-PT activity (e.g. a 17:00
    walk) has a UTC start on the *next* calendar day. A naive same-day UTC window
    therefore loses it both ways — it falls just past the end of its own local
    day's window, and is rejected by the local-date filter on the next day's
    window. (This silently dropped every post-17:00-PT activity; see the Jun 2026
    Walk-ingestion gap.)

    Fix: bracket the UTC window by ±1 day so it is a strict superset of every
    instant that can map to ``date_str`` in any timezone (offsets span UTC-12..+14,
    well within ±24h). The ``start_date_local`` filter below then assigns each
    activity to exactly one local date — no gap, no double-count, and correct even
    when traveling (we trust the activity's own local clock, not a fixed offset).
    Over-fetching the activity *list* is cheap; per-activity HR enrichment stays
    gated by the filter, so it is not multiplied.
    """
    secret = _secret_cache["secret"] or credentials
    day = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    window_start = day - timedelta(days=1)
    window_end = day + timedelta(days=2)
    activities, secret = _fetch_activities_in_range(
        secret,
        window_start.timestamp(),
        window_end.timestamp(),
    )
    _secret_cache["secret"] = secret
    if not activities:
        return None  # #5696: no ingest dedupe — every listed activity is stored (see the note above)
    enriched = []
    stored = None  # read lazily: only a heart-rate activity needs it
    for a in activities:
        if a.get("start_date_local", "")[:10] != date_str:
            continue  # ±1-day window over-fetches by design; keep only this local date
        zone_data, hr_recovery = {}, {}
        if a.get("has_heartrate") and a.get("id"):
            if stored is None:
                stored = _stored_enrichment(date_str)
            prior = stored.get(str(a["id"])) or {}
            # Reuse only what is stored AND was computed against the same duration.
            reusable = bool(prior) and prior.get("elapsed") == a.get("elapsed_time")
            if reusable and prior["zones"]:
                zone_data = prior["zones"]
            else:
                zone_data, secret = _fetch_activity_zones(str(a["id"]), secret)
            if (a.get("elapsed_time") or 0) >= 600:
                if reusable and prior["hr_recovery"]:
                    hr_recovery = prior["hr_recovery"]
                else:
                    hr_recovery, secret = _fetch_activity_streams(str(a["id"]), secret)
        enriched.append(_normalize(a, zone_data, hr_recovery if a.get("has_heartrate") else None))
    _secret_cache["secret"] = secret
    return {"activities": enriched} if enriched else None


def transform(raw: dict, date_str: str) -> list[dict]:
    """Aggregate the day's activities into a single record.

    Population of the distance/elevation totals (#2331): `total_distance_miles` and
    `total_elevation_gain_feet` are EXTENSIVE sums over the whole day — an activity
    with no measured distance (a gym session, an indoor-trainer ride) contributes
    nothing, which is the same arithmetic whether its `distance_miles` is absent or a
    measured 0.0. So these two totals are invariant under the #2331 fix by design; the
    figures that move with population membership are the all-time percentiles built in
    `ingestion/enrichment_lambda.build_percentile_lookup`, whose denominator IS the
    measured population.
    """
    if not raw or not raw.get("activities"):
        return []
    activities = raw["activities"]
    # #6685: every listed activity is STORED (#5696), but the day TOTALS are summed over the seam's
    # deduped set, so a session two devices uploaded (Hevy's push + a WHOOP recording) counts once.
    # `common.strava_read_seam.dedup_activities` is the one rule; the read seam recomputes the same totals.
    counted = dedup_activities(activities)
    return [
        {
            "source": "strava",
            "date": date_str,
            "activity_count": len(counted),
            "activities": activities,
            "total_distance_miles": round(sum(a.get("distance_miles") or 0 for a in counted), 2),
            "total_moving_time_seconds": sum(a.get("moving_time_seconds") or 0 for a in counted),
            # Day-level kJ rollup. `_normalize` has always captured the per-activity
            # `kilojoules`, but nothing summed it — while four readers
            # (mcp/tools_health, tools_nutrition, helpers, tools_lifestyle) all read
            # a day-level `total_kilojoules` that no writer produced. The result was
            # a permanently-dark branch: every TDEE those tools returned came from
            # the 6 kcal/kg/h duration proxy, even on rides with a power meter.
            "total_kilojoules": round(sum(a.get("kilojoules") or 0 for a in counted), 1),
            # How much of the day's moving time that kJ figure actually covers —
            # only power-equipped activities report kilojoules, so without this a
            # reader cannot tell a fully-measured day from a ride-plus-run day and
            # would silently drop the run.
            "kilojoules_moving_time_seconds": sum(a.get("moving_time_seconds") or 0 for a in counted if a.get("kilojoules")),
            "total_elevation_gain_feet": round(sum(a.get("total_elevation_gain_feet") or 0 for a in counted), 1),
            "sport_types": sorted(set(a.get("sport_type", "") for a in counted)),
            "total_zone2_seconds": sum(a.get("zone2_seconds") or 0 for a in counted),
        }
    ]


# ── Enrichment carry-forward (#2250) ──────────────────────────────────────────
# `activity-enrichment` (cron(30 15)) writes `enriched_name`/`enriched_at` into the
# nested activities of an already-stored Strava day. This Lambda then re-fetches the
# trailing 3 days + today on every run (cron(10 <18 hours/day>)) and the framework
# stores the rebuilt day with a full put_item REPLACE — so the label lived ~40
# minutes (15:30 → 16:10 UTC) and was gone, on every day, forever, because
# enrichment only ever revisits YESTERDAY. Carry the two enrichment fields forward
# per activity so the two writers stop fighting over the same partition.

ENRICHMENT_CARRY_FORWARD_FIELDS = ("enriched_name", "enriched_at")


def _activity_identity(activity: dict):
    """Stable per-activity key across a re-fetch.

    `strava_id` is the API's own immutable id and is what `_normalize()` stores;
    the (name, start_date) fallback only matters for pre-`strava_id` legacy rows.
    """
    sid = activity.get("strava_id")
    if sid:
        return ("id", str(sid))
    name, start = activity.get("name"), activity.get("start_date")
    if name or start:
        return ("fallback", str(name), str(start))
    return None


def carry_forward_enrichment(existing: dict, new: dict) -> dict:
    """Re-apply activity-enrichment's write-back onto the rebuilt day record.

    Matched by activity identity, not position — a late-arriving activity shifts
    the list. A value present on the freshly-fetched activity always wins (the API
    is authoritative for everything it knows about); enrichment fields never come
    from the API, so in practice the stored value is what survives.
    """
    prior = {}
    for act in existing.get("activities") or []:
        if not isinstance(act, dict):
            continue
        key = _activity_identity(act)
        if key is None:
            continue
        keep = {f: act[f] for f in ENRICHMENT_CARRY_FORWARD_FIELDS if act.get(f) not in (None, "")}
        if keep:
            prior[key] = keep

    for act in new.get("activities") or []:
        if not isinstance(act, dict):
            continue
        for field, value in prior.get(_activity_identity(act), {}).items():
            if act.get(field) in (None, ""):
                act[field] = value

    # Day-level stamp the enricher also writes (UpdateExpression `enriched_at`).
    if existing.get("enriched_at") and not new.get("enriched_at"):
        new["enriched_at"] = existing["enriched_at"]
    return new


# ── Late entries (#5753) ──────────────────────────────────────────────────────
# The trailing 3-day re-fetch only revisits recent START days, so an activity entered in
# Strava late for an older day — 20673635694, a manual walk dated 2026-10-06 and typed in
# about two weeks later — was never fetched: its day was already "present", and the 14-day
# reconcile only REPORTS what the store lacks. Strava's list call cannot be asked by upload
# time (`after=`/`before=` filter on the activity's START time, and the summary activity
# carries no created/upload timestamp), so a cursor on the last poll handed to `after=`
# would never see a back-dated entry. What the list CAN answer is "which activities START in
# this window", and the store answers "which ids do we hold": a vendor id with a start day
# inside the window and no stored counterpart is, by definition, an entry that arrived after
# its day was last fetched. That day is handed back to the framework, which re-fetches it
# through `fetch_day` → `transform` → `_store_item` — the same full replace of that day, with
# `carry_forward_enrichment` applied, that a `date_override` run makes. Stateless on purpose:
# no cursor to persist or lose, and a day whose write fails is simply found again next run.
#
# Cost per run: one list page (100 activities) covers the default 30 days at his volume, plus
# one DynamoDB query; the ingest runs 18 times a day, well inside Strava's 100-per-15-min /
# 1,000-per-day read limit. HR enrichment is only paid for the day(s) found, at most
# LATE_ENTRY_MAX_DAYS_PER_RUN of them; `urlopen_with_retry` backs off on 429 as everywhere else.

LATE_ENTRY_WINDOW_DAYS = int(os.environ.get("LATE_ENTRY_WINDOW_DAYS", "30"))
LATE_ENTRY_MAX_DAYS_PER_RUN = int(os.environ.get("LATE_ENTRY_MAX_DAYS_PER_RUN", "5"))


def late_entry_days(table, today) -> list:
    """Local days in the last LATE_ENTRY_WINDOW_DAYS holding a vendor activity the store lacks.

    ``today`` is the framework's Pacific date. The UTC list window is bracketed by a day on
    each side (the `fetch_day` pattern) and each activity is assigned to its own
    ``start_date_local`` day. Oldest days first — they leave the window soonest.
    """
    secret = _secret_cache["secret"]
    if not secret:
        return []
    first = today - timedelta(days=LATE_ENTRY_WINDOW_DAYS)
    after_ts = datetime(first.year, first.month, first.day, tzinfo=timezone.utc).timestamp() - 86400
    before_ts = datetime(today.year, today.month, today.day, tzinfo=timezone.utc).timestamp() + 2 * 86400
    api_activities, secret = _fetch_activities_in_range(secret, after_ts, before_ts)
    _secret_cache["secret"] = secret
    lo, hi = first.isoformat(), today.isoformat()
    in_window = [a for a in api_activities if lo <= str(a.get("start_date_local") or "")[:10] <= hi]
    if not in_window:
        return []
    stored_by_day = _fetch_stored_days(table, (first - timedelta(days=1)).isoformat(), (today + timedelta(days=1)).isoformat())
    stored = [a for day in sorted(stored_by_day) for a in stored_by_day[day]]
    missing = _activities_missing_from_store(in_window, stored)
    days = sorted({str(a.get("start_date_local"))[:10] for a in missing})
    if days:
        logger.warning(
            "[LATE-ENTRY] #5753 %d vendor activities absent from the store, on day(s) %s: %s",
            len(missing),
            days,
            [str(a.get("id")) for a in missing],
        )
    return days[:LATE_ENTRY_MAX_DAYS_PER_RUN]


# ── Framework config ──────────────────────────────────────────────────────────

_config = IngestionConfig(
    source_name="strava",
    secret_id=SECRET_NAME,
    s3_archive_prefix=f"raw/{USER_ID}/strava/activities",
    schema_version=1,
    enable_gap_detection=True,
    lookback_days=int(os.environ.get("LOOKBACK_DAYS", "7")),
    enable_secret_writeback=True,
    enable_item_size_guard=True,
    refresh_today=True,
    # Strava activities frequently sync from a watch/phone hours-to-days after
    # they happen — often after their local day has rolled past "today" — so they
    # land on a past date the store already considers present and were silently
    # dropped (the Jun 2026 afternoon-walk gap the DI-2 reconciler flagged).
    # Re-fetch the trailing 3 days every run so late arrivals are merged in.
    refresh_trailing_days=3,
    # #2250: ...and because that re-fetch is a full REPLACE, hand the stored record
    # to the merge above first so activity-enrichment's output survives it.
    carry_forward_fn=carry_forward_enrichment,
    # #5753: ...and an activity entered late for a day OLDER than that window is found by
    # id against the store and its start day re-fetched through the same path.
    extra_dates_fn=late_entry_days,
)


# ── Reconciliation (DI-2) ─────────────────────────────────────────────────────
# Every other freshness check in the platform reads only DynamoDB, so it can
# only see the high-water mark — it is blind to a *silent drop* where an activity
# the API has never makes it into the store (exactly the Jun 2026 evening-walk
# bug). Reconciliation is the one check that compares against the source of
# truth: pull a trailing window of activity IDs from the Strava API and diff it
# against what we stored. Any API activity with no stored counterpart is a gap.
# Emitted as LifePlatform/IngestReconciliation::MissingActivityCount{Source=strava}
# and alarmed in monitoring_stack — so the next silent drop pages us instead of
# hiding behind a green high-water mark.

RECONCILE_WINDOW_DAYS = int(os.environ.get("RECONCILE_WINDOW_DAYS", "14"))


def _parse_start(s) -> datetime | None:
    """Parse an ISO start_date (UTC 'Z') to an aware datetime; None if unparseable.

    Stored and API records use the same UTC basis, so a [:19] slice + UTC tz is a
    valid common clock for the tolerance comparison below.
    """
    if not s or not isinstance(s, str):
        return None
    try:
        return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _activities_missing_from_store(api_activities: list, stored_activities: list, tolerance_seconds: int = 120) -> list:
    """Return the API activities that have no counterpart in the store.

    An API activity counts as present if the store holds the same ``strava_id``. Only a
    stored activity WITHOUT a ``strava_id`` (a legacy row) can stand in for it by starting
    within ``tolerance_seconds`` — there is no other way to match one.

    #5696: the time-window match used to apply to every stored activity, mirroring the
    ingest ``_dedup`` that dropped any activity within 120 s of another. That rule is gone
    (every vendor activity is stored; the read seam resolves copies), so a stored sibling
    with its OWN id no longer hides a vendor activity the store lacks — that is exactly the
    activity the old rule failed to store, and this check is the one that can see it.
    """
    stored_ids = {str(s.get("strava_id")) for s in stored_activities if s.get("strava_id")}
    legacy_starts = [t for t in (_parse_start(s.get("start_date")) for s in stored_activities if not s.get("strava_id")) if t is not None]
    missing = []
    for a in api_activities:
        sid = str(a.get("id", ""))
        if sid and sid in stored_ids:
            continue
        t = _parse_start(a.get("start_date"))
        if t is not None and any(abs((t - ts).total_seconds()) <= tolerance_seconds for ts in legacy_starts):
            continue  # a legacy stored row with no id, starting at the same moment
        missing.append(a)
    return missing


def _fetch_stored_days(table, start_date: str, end_date: str) -> dict:
    """The stored Strava activities across [start_date, end_date] (inclusive), by DATE# day.

    #4638: keyed by the row's own sort key (the local day the framework filed it under),
    so the store → vendor pass below can tell which stored DAY a vendor deletion emptied.
    """
    from boto3.dynamodb.conditions import Key

    pk = f"USER#{USER_ID}#SOURCE#strava"
    out: dict = {}
    kwargs = {
        "KeyConditionExpression": Key("pk").eq(pk) & Key("sk").between(f"DATE#{start_date}", f"DATE#{end_date}"),
        "ProjectionExpression": "sk, activities",
    }
    while True:
        resp = table.query(**kwargs)
        for item in resp.get("Items", []):
            day = str(item.get("sk", ""))[len("DATE#") :][:10]
            if day:
                out.setdefault(day, []).extend(item.get("activities", []) or [])
        lek = resp.get("LastEvaluatedKey")
        if not lek:
            break
        kwargs["ExclusiveStartKey"] = lek
    return out


# ── Store → vendor (#4638) ────────────────────────────────────────────────────
# DI-2 above only looks API → store: it finds what the vendor has and we lack. The
# opposite direction — what we hold that the vendor no longer has, or holds differently —
# is what an edit or a delete in the Strava app produces, and nothing looked there. The
# same 14-day list call answers it, so this pass costs no extra Strava request.
#
#   • absent  — a stored strava_id the vendor's trailing list no longer contains.
#   • changed — a stored id whose name, sport type or duration differs from the vendor's.
#   • emptied — a stored local day the vendor now has ZERO activities for, where every
#               stored id on it is absent. That day is rewritten as an explicit empty
#               record (the "successful list call that returns zero activities for a day
#               with a stored row writes the empty day" box).
#
# Each is a LifePlatform/IngestReconciliation metric with Source=strava. Only the empty
# day is ever written; an absent activity on a day that still has others, or a changed
# one, is REPORTED — the 3-day trailing re-fetch (a full replace) heals those inside its
# window, and older ones stay as first seen (the facet on source_registry says so).

# The field pairs compared for "changed": (stored key from _normalize, Strava API key).
STORE_VENDOR_COMPARED_FIELDS = (
    ("name", "name"),
    ("sport_type", "sport_type"),
    ("moving_time_seconds", "moving_time"),
    ("elapsed_time_seconds", "elapsed_time"),
)
# A run that would empty more stored days than this writes NONE of them and reports
# why: a token that silently lost its private-activity scope, or a vendor glitch that
# returns a short list, must never erase a fortnight of history in one pass.
MAX_EMPTIED_DAYS_PER_RUN = int(os.environ.get("STRAVA_MAX_EMPTIED_DAYS_PER_RUN", "3"))
EMPTIED_DAY_REASON = "strava_day_absent_from_vendor_list"


def _field_differs(stored_value, api_value) -> bool:
    """True when a stored field disagrees with the vendor's. A stored value that is absent
    or blank (a legacy row that never captured the field) is not comparable, never a diff."""
    if stored_value is None or stored_value == "":
        return False
    if isinstance(stored_value, str) or isinstance(api_value, str):
        return str(stored_value) != str(api_value or "")
    try:
        return float(stored_value) != float(api_value)
    except (TypeError, ValueError):
        return True


def _store_vendor_diff(api_activities: list, stored_by_day: dict, covered_from_ts: float, covered_to_ts: float) -> tuple:
    """(absent, changed) — stored activities the vendor's list lacks or describes differently.

    Only stored activities whose UTC start falls inside [covered_from_ts, covered_to_ts) are
    judged: the stored-side read is bracketed ±1 day wider than the API window (#472), and an
    activity outside the window the vendor was asked about is not evidence of anything.
    """
    api_by_id = {str(a.get("id")): a for a in api_activities if a.get("id") is not None}
    absent: list = []
    changed: list = []
    for day in sorted(stored_by_day):
        for s in stored_by_day[day]:
            if not isinstance(s, dict):
                continue
            sid = str(s.get("strava_id") or "")
            t = _parse_start(s.get("start_date"))
            if not sid or t is None or not (covered_from_ts <= t.timestamp() < covered_to_ts):
                continue
            api = api_by_id.get(sid)
            if api is None:
                absent.append({"id": sid, "date": day})
                continue
            fields = [
                stored_key for stored_key, api_key in STORE_VENDOR_COMPARED_FIELDS if _field_differs(s.get(stored_key), api.get(api_key))
            ]
            if fields:
                changed.append({"id": sid, "date": day, "fields": fields})
    return absent, changed


def _days_to_empty(api_activities: list, stored_by_day: dict, first_day: str, last_day: str) -> list:
    """Stored local days in [first_day, last_day] the vendor now has zero activities for.

    A day qualifies only when (a) it holds at least one stored activity, (b) no vendor
    activity's local start date is that day, and (c) EVERY stored activity on it carries a
    strava_id and none of those ids is still in the vendor list (an id still listed under a
    different day is an edited start time, not a deletion). Returns [(day, [ids])].
    """
    api_days = {str(a.get("start_date_local") or "")[:10] for a in api_activities}
    api_ids = {str(a.get("id")) for a in api_activities if a.get("id") is not None}
    out = []
    for day in sorted(stored_by_day):
        acts = [a for a in stored_by_day[day] if isinstance(a, dict)]
        if not acts or not (first_day <= day <= last_day) or day in api_days:
            continue
        ids = [str(a.get("strava_id") or "") for a in acts]
        if not all(ids) or any(i in api_ids for i in ids):
            continue
        out.append((day, ids))
    return out


def _empty_day_record(day: str, ids: list, activities: list | None = None) -> dict:
    """The explicit empty day: the transform() shape over zero activities (every extensive
    total is a true 0 — a sum over nothing), tombstoned so tombstone-aware readers read the
    day exactly like a day that never had an activity, and naming what was emptied.

    #5669 (capture-all, interpret later): `activities` — the stored activities the day held — ride
    along VERBATIM under `emptied_activities`, never under `activities`, so nothing counts them and
    nothing is lost. On 2026-10-21 this write erased the only stored copy of the 10-20 WHOOP walk
    (20669407754) from the table; only the raw S3 object still held it."""
    now = datetime.now(timezone.utc).isoformat()
    kept = {"emptied_activities": list(activities)} if activities else {}
    return {
        "pk": f"USER#{USER_ID}#SOURCE#strava",
        "sk": f"DATE#{day}",
        "source": "strava",
        "date": day,
        "schema_version": 1,
        "ingested_at": now,
        "activity_count": 0,
        "activities": [],
        "total_distance_miles": 0,
        "total_moving_time_seconds": 0,
        "total_kilojoules": 0,
        "kilojoules_moving_time_seconds": 0,
        "total_elevation_gain_feet": 0,
        "sport_types": [],
        "total_zone2_seconds": 0,
        "tombstone": True,
        "tombstoned_reason": EMPTIED_DAY_REASON,
        "tombstoned_at": now,
        "emptied_activity_ids": list(ids),
        **kept,
    }


def _write_empty_days(table, candidates: list, api_activity_count: int, stored_by_day: dict | None = None) -> dict:
    """Write each candidate empty day, behind the two guards. Never raises. `stored_by_day` (#5669):
    the stored activities by day, kept on each tombstone under `emptied_activities`."""
    if not candidates:
        return {"emptied": [], "skipped": None}
    if api_activity_count == 0:
        # A whole window with no vendor activities while the store holds some is far more
        # likely a lost scope or a vendor fault than a fortnight of deletions.
        return {"emptied": [], "skipped": "vendor_list_empty"}
    if len(candidates) > MAX_EMPTIED_DAYS_PER_RUN:
        return {"emptied": [], "skipped": f"over_cap({len(candidates)}>{MAX_EMPTIED_DAYS_PER_RUN})"}
    emptied = []
    for day, ids in candidates:
        try:
            table.put_item(Item=_empty_day_record(day, ids, [a for a in (stored_by_day or {}).get(day, []) if isinstance(a, dict)]))
            emptied.append(day)
            logger.warning("[RECONCILE] #4638 %s: every stored activity %s is gone from Strava — wrote the empty day", day, ids)
        except Exception as e:  # one failed write must not cost the report
            logger.error("[RECONCILE] #4638 %s: empty-day write failed (non-fatal): %s", day, e)
    return {"emptied": emptied, "skipped": None}


def _emit_store_vendor_metrics(absent_count: int, changed_count: int, emptied_count: int) -> None:
    # #5888: only EmptiedDayCount is emitted — it audits the one WRITE this pass makes. The absent/changed counts were
    # unalarmed, undashboarded series (+2 over the namespace budget); they stay in the [RECONCILE] warning log below
    # (non-zero cases only) and in the run's report body, which is where a human reads them.
    try:
        _cw.put_metric_data(
            Namespace="LifePlatform/IngestReconciliation",
            MetricData=[
                {
                    "MetricName": name,
                    "Dimensions": [{"Name": "Source", "Value": "strava"}],
                    "Value": float(value),
                    "Unit": "Count",
                }
                for name, value in (("EmptiedDayCount", emptied_count),)
            ],
        )
    except Exception as e:  # metric emission must never fail the run
        logger.warning("store→vendor metric emit failed (non-fatal): %s", e)


def _emit_reconciliation_metric(missing_count: int) -> None:
    try:
        _cw.put_metric_data(
            Namespace="LifePlatform/IngestReconciliation",
            MetricData=[
                {
                    "MetricName": "MissingActivityCount",
                    "Dimensions": [{"Name": "Source", "Value": "strava"}],
                    "Value": float(missing_count),
                    "Unit": "Count",
                }
            ],
        )
    except Exception as e:  # metric emission must never fail the run
        logger.warning("reconcile metric emit failed (non-fatal): %s", e)


def _reconcile(event: dict, context) -> dict:
    """Diff the trailing-window Strava API activity set against the store, both ways.

    API → store (DI-2): vendor activities the store lacks. Store → vendor (#4638): stored
    ids the vendor no longer lists, stored ids it describes differently, and stored days it
    now has nothing for — the last of which is the ONE write this path makes.
    """
    try:
        dynamodb = boto3.resource("dynamodb", region_name=REGION)
        table = dynamodb.Table(os.environ.get("TABLE_NAME", "life-platform"))
        secrets_client = boto3.client("secretsmanager", region_name=REGION)
        try:
            from common.secret_cache import get_secret_json

            secret_data = get_secret_json(SECRET_NAME, secrets_client)
        except ImportError:
            secret_data = json.loads(secrets_client.get_secret_value(SecretId=SECRET_NAME)["SecretString"])

        secret = authenticate(secret_data)
        # Strava rotates the refresh_token on refresh — persist it or the next
        # ingestion run's refresh fails on a stale token.
        if secret.get("access_token") != secret_data.get("access_token"):
            try:
                secrets_client.update_secret(SecretId=SECRET_NAME, SecretString=json.dumps(secret))
            except Exception as e:
                logger.warning("reconcile secret writeback failed (non-fatal): %s", e)

        # This day pair bounds a UTC-EPOCH window handed to the Strava API
        # (`after_ts`/`before_ts` below), not a DATE# key. The stored-side fetch it feeds
        # is already bracketed ±1 day precisely because DDB is Pacific-keyed and this
        # window is not (see the #472/C-1 note below) — converting it would shift the API
        # window rather than fix a frame mismatch that is already handled.
        # utc-exempt(#2811): vendor-frame API window bound, not a platform day key.
        today = datetime.now(timezone.utc).date()
        start = today - timedelta(days=RECONCILE_WINDOW_DAYS)
        after_ts = datetime(start.year, start.month, start.day, tzinfo=timezone.utc).timestamp()
        before_ts = datetime(today.year, today.month, today.day, tzinfo=timezone.utc).timestamp() + 86400
        api_activities, secret = _fetch_activities_in_range(secret, after_ts, before_ts)
        _secret_cache["secret"] = secret

        # #472 (C-1): DDB partitions are keyed by LOCAL (Pacific) date while the
        # API window above is UTC epochs, so a window-edge activity (the evening-PT
        # walk whose UTC start falls just inside the window) lives under a local
        # DATE# one day outside [start, today] and false-positives as missing.
        # Bracket the stored-side fetch by ±1 day — the ingestion-side pattern.
        # Extra stored rows only ADD id/time-tolerance match candidates; they can
        # never create a false gap.
        stored_by_day = _fetch_stored_days(table, (start - timedelta(days=1)).isoformat(), (today + timedelta(days=1)).isoformat())
        stored = [a for day in sorted(stored_by_day) for a in stored_by_day[day]]
        missing = _activities_missing_from_store(api_activities, stored)

        _emit_reconciliation_metric(len(missing))

        # #4638 store → vendor. Judged only a full day inside the API window's edges: a
        # local day can start up to 14h before its UTC date, so the first and the last
        # (today, still syncing) days of the window are never judged.
        absent, changed = _store_vendor_diff(api_activities, stored_by_day, after_ts + 86400, before_ts)
        candidates = _days_to_empty(
            api_activities, stored_by_day, (start + timedelta(days=1)).isoformat(), (today - timedelta(days=1)).isoformat()
        )
        written = _write_empty_days(table, candidates, len(api_activities), stored_by_day)
        _emit_store_vendor_metrics(len(absent), len(changed), len(written["emptied"]))
        if absent or changed or candidates:
            logger.warning(
                "[RECONCILE] #4638 store→vendor: %d stored ids gone from Strava %s, %d changed %s, empty days %s (skipped=%s)",
                len(absent),
                absent,
                len(changed),
                changed,
                written["emptied"],
                written["skipped"],
            )
        if missing:
            logger.warning(
                "[RECONCILE] %d Strava activities missing from store: %s",
                len(missing),
                [(str(a.get("id")), a.get("type"), a.get("start_date_local")) for a in missing],
            )
        else:
            logger.info(
                "[RECONCILE] clean — %d API activities all present in store (window=%dd)",
                len(api_activities),
                RECONCILE_WINDOW_DAYS,
            )
        return {
            "statusCode": 200,
            "body": json.dumps(
                {
                    "mode": "reconcile",
                    "window_days": RECONCILE_WINDOW_DAYS,
                    "api_activity_count": len(api_activities),
                    "stored_activity_count": len(stored),
                    "missing_count": len(missing),
                    "missing_ids": [str(a.get("id")) for a in missing],
                    "store_vendor": {
                        "absent_count": len(absent),
                        "absent": absent,
                        "changed_count": len(changed),
                        "changed": changed,
                        "empty_day_candidates": [day for day, _ in candidates],
                        "emptied_days": written["emptied"],
                        "empty_day_writes_skipped": written["skipped"],
                    },
                }
            ),
        }
    except Exception as e:
        # A reconcile failure (e.g. transient Strava outage) must NOT raise — that
        # would trip the ingestion-error-strava alarm on an unrelated cause. Skip
        # the metric for the day (alarm treats missing data as not-breaching).
        logger.error("[RECONCILE] failed (non-fatal): %s", e, exc_info=True)
        return {"statusCode": 200, "body": json.dumps({"mode": "reconcile", "error": str(e)})}


def lambda_handler(event: dict, context) -> dict:
    try:
        if event.get("healthcheck"):
            return {"statusCode": 200, "body": "ok"}
        if event.get("reconcile"):
            return _reconcile(event, context)
        return run_ingestion(_config, authenticate, fetch_day, transform, event, context)
    except Exception as e:
        logger.error("strava ingestion failed: %s", e, exc_info=True)
        raise
