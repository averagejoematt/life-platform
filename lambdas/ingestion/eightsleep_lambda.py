"""
eightsleep_lambda.py — Daily Eight Sleep ingestion Lambda.

Fetches one night of sleep data from the Eight Sleep cloud API and writes
a single DynamoDB record and S3 backup for that night.

Night attribution convention: sleep sessions starting on evening of date D
and ending on morning of D+1 are stored under DATE#(D+1) — i.e. the wake
date — matching the convention used by Whoop and Apple Health.

DynamoDB item:
  pk = USER#matthew#SOURCE#eightsleep
  sk = DATE#YYYY-MM-DD   (wake date)

Fields stored (raw):
  sleep_score              – Eight Sleep overall score (0–100)
  sleep_start              – ISO timestamp of sleep onset (UTC)
  sleep_end                – ISO timestamp of wake (UTC)
  sleep_duration_hours     – Total time asleep (hours)
  time_to_sleep_min        – Sleep onset latency (minutes from lying down to first sleep)
  awake_hours              – Total time in bed minus sleep (latency + WASO combined)
  light_hours              – Light NREM sleep (hours)
  deep_hours               – Deep / slow-wave sleep (hours)
  rem_hours                – REM sleep (hours)
  hr_avg                   – Average heart rate during sleep (bpm)
  hrv_avg                  – Average HRV during sleep (ms)
  respiratory_rate         – Breaths per minute (flag >18 sustained)
  toss_turn_count          – Restlessness proxy. OMITTED when the device did not report
                             tosses (Pod 6: tnt 0 with an empty series, #6670), with
  toss_turn_count_omitted_reason stating why — absence, never a fabricated 0 (ADR-104)
  bed_side                 – "left" or "right" (from secret)

Vendor state flags (stored exactly as the day entry carried them, #4635):
  vendor_incomplete        – the day's `incomplete` flag. Stored when the vendor sent a
                             boolean, True OR False; absent on rows written before
                             #4635 (absent = never read, NOT "complete").
  vendor_processing        – the day's `processing` flag, only when the vendor sent it
  vendor_lag_minutes       – the day's `lagMinutes`, only when the vendor sent it
                             What the flags mean in practice, measured on the
                             2026-09/10 archive: `incomplete: true` is the vendor
                             saying "this night's record is not final yet" at fetch
                             time — it is NOT a short-night detector. Of 9 flagged
                             nights, 8 reappear in the next evening's payload unflagged
                             with identical durations and a revised score (by up to 7
                             points); 1 is a genuinely short record. An UNFLAGGED night
                             can also be far short of the wrist device. So the writer
                             stores the night as sent and labels it; whether a flagged
                             night belongs in an average is a read-side decision.

Derived clinical fields (computed at ingestion, queryable by all MCP tools):
  time_in_bed_hours        – sleep + awake (total TIB)
  sleep_efficiency_pct     – sleep / TIB × 100  (clinical target ≥85%)
  waso_hours               – Wake After Sleep Onset = awake_hours − latency
  rem_pct                  – REM as % of TST  (norm 20–25%)
  deep_pct                 – Deep as % of TST (norm 15–25%)
  light_pct                – Light as % of TST (norm 40–60%)
                             NB: rem/deep/light_pct are OMITTED as a set — with
                             `stage_pct_omitted_reason` stating why — on nights where
                             the vendor's stage hours do not reconcile with TST (they
                             sometimes carry awake time TST excludes). Percent-of-TST
                             is undefined there; publishing it produced a live
                             light_pct of 106.7 on 2026-08-20 (ADR-104: absence, not
                             a clamped or fabricated figure).
  stage_pct_omitted_reason – present ONLY when the three above are omitted; states the
                             stage sum, the TST it was measured against, and the ratio
  sleep_onset_hour         – Local fractional hour of sleep onset  (e.g. 23.5 = 11:30 pm)
  wake_hour                – Local fractional hour of wake         (e.g. 7.25 = 7:15 am)
  sleep_midpoint_hour      – Midpoint of sleep session in local time (circadian marker;
                             used for Social Jetlag = |weekday − weekend midpoint|)

Clinical reference ranges:
  Sleep efficiency : ≥85% healthy; <80% consistently → CBT-I territory
  REM %            : 20–25% of TST; <15% on most nights → investigate
  Deep %           : 15–25% of TST; naturally declines with age
  Respiratory rate : 12–18 bpm normal; >18 sustained warrants attention
  Social jetlag    : |weekday midpoint − weekend midpoint| >1 h → metabolic risk

IAM requirements (reuses lambda-whoop-ingestion-role):
  - dynamodb:PutItem on life-platform table
  - s3:PutObject on matthew-life-platform bucket
  - secretsmanager:GetSecretValue + UpdateSecret on life-platform/eightsleep
  - CloudWatch Logs

Secret structure (life-platform/eightsleep):
  {
    "email":         "...",
    "password":      "...",
    "user_id":       "...",         # resolved once and cached
    "access_token":  "...",
    "refresh_token": "...",
    "bed_side":      "left",        # or "right"
    "timezone":      "America/Los_Angeles"
  }

Usage (manual trigger):
  aws lambda invoke \\
    --function-name eightsleep-data-ingestion \\
    --payload '{"date": "2024-12-25"}' \\
    --region us-west-2 /tmp/out.json

Default (no payload): ingests yesterday's wake date.
"""

import gzip
import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

import boto3
from common.pacific_time import PACIFIC, parse_iso_utc  # bundled shared module: THE Pacific frame + ISO-8601 parser (#1964)

# OBS-1: Structured logger — JSON output for CloudWatch Logs Insights
try:
    from common.platform_logger import get_logger

    logger = get_logger("eightsleep")
except ImportError:
    logger = logging.getLogger("eightsleep")
    logger.setLevel(logging.INFO)

# ── Constants ──────────────────────────────────────────────────────────────────
SECRET_NAME = "life-platform/eightsleep"
# ── Config (env vars with backwards-compatible defaults) ──
REGION = os.environ.get("AWS_REGION", "us-west-2")
S3_BUCKET = os.environ["S3_BUCKET"]
DYNAMODB_TABLE = os.environ.get("TABLE_NAME", "life-platform")
USER_ID = os.environ.get("USER_ID", "matthew")
LOOKBACK_DAYS = int(os.environ.get("LOOKBACK_DAYS", "7"))

# Eight Sleep API bases
CLIENT_API = "https://client-api.8slp.net"
AUTH_API = "https://auth-api.8slp.net"

# OAuth2 client credentials — loaded from Secrets Manager at first use
_es_client_cache = None


def _get_es_client_creds():
    global _es_client_cache
    if _es_client_cache is not None:
        return _es_client_cache
    try:
        creds = json.loads(_cached_secret(secrets_client, "life-platform/eightsleep-client"))
    except Exception as e:
        # Never cache the FAILURE. Latching {} for the life of the container turns
        # one transient Secrets Manager throttle into empty client credentials on
        # every later login POST → 401 → the ADR-052 breaker trips → Eight Sleep
        # goes dark for 24h from a blip that had already cleared.
        logger.warning(f"[eightsleep] Failed to load client creds from Secrets Manager: {e}")
        return {}
    _es_client_cache = creds
    return _es_client_cache


# ── Night timezone ─────────────────────────────────────────────────────────────
def _night_zone(tz_name: str) -> tzinfo:
    """The IANA zone a night is read in — a ZONE, never one offset for the whole night.

    #4284 (found 2026-10-29): this used to return the zone's offset at INGEST time
    (`datetime.now(...).utcoffset()`) and every instant of the night was shifted by it.
    The 2026-11-01 07:15 PT run is PST (UTC-8) but the 10-31 bedtime it parses was PDT
    (UTC-7), so that night's onset and midpoint landed an hour early — and any night
    re-read across a DST boundary (the gap-aware lookback, a backfill) carried the
    same skew. Handing `_hour_of_day` the zone lets each instant convert at the offset
    in force at THAT instant, so a bedtime and a wake time either side of the boundary
    each get their own. An unknown zone name falls back to the platform's Pacific
    frame (DST-aware), never to a fixed offset.
    """
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return PACIFIC


# ── AWS clients (module-level — reused across Lambda warm invocations) ─────────
secrets_client = boto3.client("secretsmanager", region_name=REGION)
s3_client = boto3.client("s3", region_name=REGION)
dynamodb = boto3.resource("dynamodb", region_name=REGION)
table = dynamodb.Table(DYNAMODB_TABLE)

# COST-OPT-1: Cache secrets in warm Lambda containers (15-min TTL)
_secret_cache: dict[str, tuple[Any, float]] = {}


def _cached_secret(client, secret_id):
    import time as _t

    entry = _secret_cache.get(secret_id)
    if entry and _t.time() - entry[1] < 900:
        return entry[0]
    val = client.get_secret_value(SecretId=secret_id)["SecretString"]
    _secret_cache[secret_id] = (val, _t.time())
    return val


# ── Serialisation ──────────────────────────────────────────────────────────────
# Phase 4.2 (2026-05-16): canonical impl in lambdas/numeric.py.
from common.numeric import floats_to_decimal  # noqa: F401


# ── Secrets ────────────────────────────────────────────────────────────────────
def get_secret():
    return json.loads(_cached_secret(secrets_client, SECRET_NAME))


def save_secret(secret: dict):
    secrets_client.update_secret(
        SecretId=SECRET_NAME,
        SecretString=json.dumps(secret),
    )
    _secret_cache.pop(SECRET_NAME, None)  # Invalidate cache after token refresh


# ── Auth ───────────────────────────────────────────────────────────────────────
def login(email: str, password: str, client_id: str = None, client_secret: str = None, **kwargs) -> dict:
    """OAuth2 password-grant. Returns {access_token, refresh_token, user_id}."""
    payload = json.dumps(
        {
            "client_id": client_id or _get_es_client_creds().get("client_id", ""),
            "client_secret": client_secret or _get_es_client_creds().get("client_secret", ""),
            "grant_type": "password",
            "username": email,
            "password": password,
        }
    ).encode()

    req = urllib.request.Request(
        f"{AUTH_API}/v1/tokens",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            "user-agent": "okhttp/4.9.3",
        },
        method="POST",
    )
    # Phase 3.5 (2026-05-16): retry on transient 429/5xx.
    from common.http_retry import urlopen_with_retry

    with urlopen_with_retry(req, timeout=30) as resp:
        data = json.loads(resp.read())

    return {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token", ""),
        "user_id": data["userId"],
    }


def refresh_token(secret: dict) -> dict:
    """Re-login to get a fresh token (Eight Sleep v1 has no refresh endpoint)."""
    token_data = login(secret["email"], secret["password"])
    secret["access_token"] = token_data["access_token"]
    secret["refresh_token"] = token_data["refresh_token"]
    return secret


def ensure_user_id(secret: dict) -> dict:
    """Resolve and cache user_id if missing from secret."""
    if secret.get("user_id"):
        return secret
    print("Resolving user_id from /v1/users/me ...")
    req = urllib.request.Request(
        f"{CLIENT_API}/v1/users/me",
        headers={"Authorization": f"Bearer {secret['access_token']}"},
    )
    # Phase 3.5 (2026-05-16): retry on transient 429/5xx.
    from common.http_retry import urlopen_with_retry

    with urlopen_with_retry(req, timeout=30) as resp:
        data = json.loads(resp.read())
    secret["user_id"] = data["user"]["userId"]
    print("Resolved user_id (cached into secret)")
    return secret


def api_get(path: str, access_token: str, params: dict = None) -> dict:
    url = CLIENT_API + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            "user-agent": "okhttp/4.9.3",
        },
    )
    # Phase 3.5 (2026-05-16): retry on transient 429/5xx.
    # Note: http_retry wraps the response and hides .headers — detect gzip via
    # magic bytes (1f 8b) instead of relying on the Content-Encoding header.
    from common.http_retry import urlopen_with_retry

    with urlopen_with_retry(req, timeout=30) as resp:
        raw = resp.read()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return json.loads(raw)


# ── Derived field helpers ──────────────────────────────────────────────────────


def _safe_float(val, divisor=1):
    """Convert val to float; return None on failure."""
    try:
        return round(float(val) / divisor, 2) if val is not None else None
    except (TypeError, ValueError):
        return None


def _vendor_bool(val):
    """A vendor boolean exactly as sent: True/False pass through, anything else
    (missing key, null, a non-boolean) is None so it is stripped rather than
    coerced — a missing `incomplete` must never be stored as False ("complete")."""
    return val if isinstance(val, bool) else None


def _vendor_number(val):
    """A vendor number exactly as sent (no rounding); None when it is not a number.
    `bool` is excluded on purpose — it is an `int` to Python and is not a number here."""
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    return val


def _hour_of_day(iso_ts: str, tz_offset: float | tzinfo = PACIFIC) -> float | None:
    """
    Extract local fractional hour (0.0–24.0) from an ISO UTC timestamp.

    `tz_offset` is a ZONE (`tzinfo`, the default and what `transform` passes — the
    instant converts at the offset in force at that instant, #4284) or a number of
    hours, which is a FIXED offset applied as given (explicit callers only).

    Examples:
      "2026-02-20T06:54:00.000Z"      with tz_offset=-8 → 22.9 (10:54 pm PST prev evening)
      "2026-02-21T18:06:30.000Z"      with tz_offset=-8 →  7.11 (7:06 am PST)
      "2026-02-20T22:54:00-08:00"     with tz_offset=-8 → 22.9 (already local)

    The timestamp's OWN offset is honoured: an offset-bearing string is converted
    into the target zone rather than being read as if it were UTC (which shifted
    the local hour by the offset, silently, with no error). A naive timestamp is
    still assumed to be UTC — the format Eight Sleep returns today.

    Returns a float where 23.5 = 11:30 pm and 6.75 = 6:45 am.
    """
    # #1964: the canonical parser, not an inline `.replace("Z", "+00:00")` fork. It
    # already implements exactly the two semantics this docstring promises — Z/z and
    # offset-bearing forms are honoured, and a tz-less stamp is UTC (never the runner's
    # local time). Hand-rolling it here passed the behaviour tests and tripped the #1964
    # ratchet on main, which is the guard doing its job: the fork is invisible until the
    # day someone edits one copy.
    dt = parse_iso_utc(iso_ts)
    if dt is None:
        return None
    try:
        zone = tz_offset if isinstance(tz_offset, tzinfo) else timezone(timedelta(hours=tz_offset))
        local = dt.astimezone(zone)
        return round(local.hour + local.minute / 60.0 + local.second / 3600.0, 2)
    except Exception:
        return None


def _sleep_midpoint(onset_hour: float, wake_hour: float) -> float:
    """
    Compute sleep midpoint handling midnight crossing.
    e.g. onset=23.0, wake=7.0 → midpoint=3.0  (not 15.0)
    """
    if wake_hour <= onset_hour:  # session crosses midnight
        wake_hour += 24
    return round(((onset_hour + wake_hour) / 2.0) % 24, 2)


def compute_derived_fields(record: dict, tz_offset: float | tzinfo = PACIFIC) -> dict:
    """
    Compute all derived clinical fields from a parsed record dict.
    Safe to call on freshly-parsed records AND existing DynamoDB items
    (the backfill script uses this function directly).
    Returns a dict of NEW fields only — caller merges into existing record.
    """
    derived = {}

    sleep_h = record.get("sleep_duration_hours")
    awake_h = record.get("awake_hours")
    latency_min = record.get("time_to_sleep_min")
    rem_h = record.get("rem_hours")
    deep_h = record.get("deep_hours")
    light_h = record.get("light_hours")
    sleep_start = record.get("sleep_start")
    sleep_end = record.get("sleep_end")

    # ── Time in bed & sleep efficiency ────────────────────────────────────────
    if sleep_h is not None and awake_h is not None:
        tib = round(float(sleep_h) + float(awake_h), 2)
        derived["time_in_bed_hours"] = tib
        if tib > 0:
            derived["sleep_efficiency_pct"] = round(float(sleep_h) / tib * 100, 1)

    # ── WASO — true Wake After Sleep Onset ────────────────────────────────────
    # awake_hours from API = presenceDuration − sleepDuration
    # = latency + WASO combined.  Separating them:
    if awake_h is not None and latency_min is not None:
        latency_h = float(latency_min) / 60.0
        waso = max(round(float(awake_h) - latency_h, 2), 0.0)
        derived["waso_hours"] = waso

    # ── Stage percentages ─────────────────────────────────────────────────────
    #
    # THE DENOMINATOR CAN BE WRONG, AND THEN SO IS EVERY PERCENTAGE (2026-08-21).
    # These are "% of TST" by definition (see the field block at the top of this
    # module), and that only holds while the vendor's stage hours actually sum to
    # TST. On 2026-08-20 they did not: deep 0.15 + rem 0.42 + light 1.44 = 2.01h
    # against `sleep_duration_hours` 1.35h — the stages carried the 0.61h of
    # `awake_hours`, TST did not. Dividing anyway published **light_pct 106.7** to
    # /api/sleep_detail, a live reader-facing impossibility (the row read
    # deep 11.1 + rem 31.1 + light 106.7 = 148.9%).
    #
    # Note this is NOT a light-sleep problem: all three percentages come off the
    # same bad denominator, so `deep_pct` 11.1 was equally wrong (7.5% of the real
    # stage total) — it merely landed inside a plausible range and so read as fine.
    # Clamping light to 100 would have hidden the defect and fabricated a figure;
    # per ADR-104 the honest output for "we cannot compute this" is ABSENCE.
    #
    # So: reconcile first, and omit all three when the stages and TST disagree by
    # more than rounding. `stage_pct_omitted_reason` carries WHY, because a field
    # that silently vanishes is the failure mode this platform keeps re-learning —
    # a consumer must be able to tell "not measured" from "measured and dropped".
    if sleep_h and float(sleep_h) > 0:
        sh = float(sleep_h)
        stages = {"rem_pct": rem_h, "deep_pct": deep_h, "light_pct": light_h}
        present = {k: float(v) for k, v in stages.items() if v is not None}
        computed = {k: round(v / sh * 100, 1) for k, v in present.items()}

        # GUARD THE INVARIANT, NOT A PROXY FOR IT. The obvious check — "do the stage
        # hours reconcile with TST?" — over-fires badly: measured across all 991 stored
        # rows, 45 have stages exceeding TST (mostly 105-124%, a systematic vendor skew
        # where brief wake epochs land inside a stage), and only ONE of those 45 ever
        # produced a percentage over 100. Omitting on the reconciliation test would
        # therefore strip 44 nights of individually-plausible figures to fix one live
        # defect — trading a real regression for a cosmetic one.
        #
        # So the condition is the thing that actually cannot be true: a published
        # percentage outside [0,100]. All three go together when it trips, because they
        # share the denominator that produced it — on 2026-08-20 `light_pct` was 106.7
        # AND `deep_pct` was 11.1 when the honest figure against the stage total was
        # 7.5%. Fixing only the one that visibly broke would leave two wrong numbers
        # published and reading as correct.
        #
        # The systematic skew is real and separately tracked; it is an accuracy question
        # about the vendor's stage accounting, not a "this number is impossible" question.
        impossible = {k: v for k, v in computed.items() if not (0 <= v <= 100)}
        if impossible:
            stage_sum = sum(present.values())
            derived["stage_pct_omitted_reason"] = (
                f"{', '.join(f'{k}={v}' for k, v in sorted(impossible.items()))} is not a possible percentage — "
                f"stage hours sum to {round(stage_sum, 2)}h against TST {round(sh, 2)}h "
                f"({round(stage_sum / sh * 100)}%, stages appear to include awake time), so percent-of-TST is "
                "undefined for this night; rem/deep/light_pct are all omitted rather than published wrong"
            )
            logger.warning(
                "eightsleep stage percentages omitted (%s): stage_sum=%.2fh TST=%.2fh (%.0f%%) — %s",
                ", ".join(f"{k}={v}" for k, v in sorted(impossible.items())),
                stage_sum,
                sh,
                stage_sum / sh * 100,
                record.get("date") or record.get("sleep_start") or "unknown date",
            )
        else:
            derived.update(computed)

    # ── Circadian timing ──────────────────────────────────────────────────────
    onset_h = _hour_of_day(sleep_start, tz_offset) if sleep_start else None
    wake_h = _hour_of_day(sleep_end, tz_offset) if sleep_end else None

    if onset_h is not None:
        derived["sleep_onset_hour"] = onset_h
    if wake_h is not None:
        derived["wake_hour"] = wake_h
    if onset_h is not None and wake_h is not None:
        derived["sleep_midpoint_hour"] = _sleep_midpoint(onset_h, wake_h)

    return derived


# ── Sleep data parsing ─────────────────────────────────────────────────────────


# ── Bed-temperature ingestion: RETIRED (ADR-118, #489) ──────────────────────────
# The former fetch_temperature_data() called GET /v2/users/{id}/intervals, which
# has 404'd on every run for 4+ months (135×/week) and silently swallowed the
# error — so bed_temp_*/room_temp_*/temp_level_* were never written and every
# downstream surface (MCP env optimizer, the /data/sleep environment chart, the
# chronicle email, AI env analysis) rendered a permanent empty state.
#
# Investigation (2026-07-05): the /v2/intervals path is dead — the maintained
# community client (lukas-clarke/pyEight) no longer references it. The only
# current temperature source is the /v1/users/{id}/trends response we ALREADY
# fetch, where average bed/room temp appears (per pyEight) under
# sleepQualityScore.tempBedC / .tempRoomC and in a timeseries.tempRoomC array.
# We could not confirm those fields are populated for this account without a
# live-credential spike, and the surfaces have been empty 4+ months, so the
# honest call was to RETIRE the temperature surfaces rather than leave them
# empty. Reactivation lead is recorded in docs/DECISIONS.md ADR-118: a future
# attended session can read sleepQualityScore.tempBedC off the working trends
# payload and, if present, re-light the consumers. Removing the fetch also
# removes the silent 404-swallow (AC: "no silent 404-swallowing").


def _tnt_unreported(day: dict) -> str | None:
    """#6670: why a vendor `tnt` of 0 is a sensor gap, not a measured zero — or None.

    The Pod 6 (in use from wake date 2026-12-13) does not report tosses: the vendor
    sends day-level `tnt: 0` and an EMPTY `timeseries.tnt` on every session. On the
    Pod 3 the field read 24-47 and was never 0 across 112 measured nights, so a stored
    0 here is a sensor gap that every reader would take as a perfectly still night
    (ADR-104: absence, never a fabricated zero). Only the fuller response carries the
    session series this test needs; without it the vendor's 0 is stored as sent.
    The test is deliberately narrow — a zero with a non-empty series, or a night with
    no sessions block, keeps today's behaviour.
    """
    if day.get("tnt") != 0:
        return None
    sessions = day.get("sessions")
    if not isinstance(sessions, list) or not sessions:
        return None
    if any(((s or {}).get("timeseries") or {}).get("tnt") for s in sessions):
        return None
    return "vendor tnt is 0 with an empty per-session tnt series: the device did not report tosses for this night (sensor gap, not a measured zero)"


# ── Fuller-response fields (#6670) ─────────────────────────────────────────────
# Night-level summaries only. Series, the stage timeline, snoring episodes, the
# routine time windows and performanceWindows stay in the raw archive (S3) — a
# consumer that wants them reads raw; DynamoDB carries what a reader queries per night.
# Every field here is TIER_OWNER_ONLY (lambdas/privacy/field_tiers.py) until the owner
# rules per surface. Absence semantics: a field is absent when the vendor did not send
# its input — never 0 (ADR-104). The day-level fields were already in the plain trends
# payload; the session fields need the fuller call's `sessions[]`.


def _secs_to_min(v):
    n = _vendor_number(v)
    return round(n / 60.0, 1) if n is not None else None


def _series_values(session: dict, key: str) -> list:
    out = []
    for pt in ((session.get("timeseries") or {}).get(key)) or []:
        if isinstance(pt, (list, tuple)) and len(pt) == 2 and _vendor_number(pt[1]) is not None:
            out.append(float(pt[1]))
    return out


def _main_session(day: dict) -> dict | None:
    """The day's main session by the vendor's own `mainSessionId`; None when it is not
    present or not found — the main session is never guessed (5 of 112 measured nights
    carried two sessions)."""
    sessions = day.get("sessions")
    main_id = day.get("mainSessionId")
    if not isinstance(sessions, list) or main_id is None:
        return None
    return next((s for s in sessions if isinstance(s, dict) and str(s.get("id")) == str(main_id)), None)


def parse_fuller_fields(day: dict) -> dict:
    """Night-level fields from the fuller trends day entry. Returns only present values."""
    import statistics

    sq = day.get("sleepQualityScore") or {}
    sr = day.get("sleepRoutineScore") or {}
    raw_debt = sq.get("sleepDebt")
    debt: dict = raw_debt if isinstance(raw_debt, dict) else {}
    out = {
        # day level — vendor-computed totals
        "snore_minutes": _secs_to_min(day.get("snoreDuration")),
        "heavy_snore_minutes": _secs_to_min(day.get("heavySnoreDuration")),
        "snore_pct": _vendor_number(day.get("snorePercent")),  # % of sleep time (4050 s / 20130 s -> 20)
        "heavy_snore_pct": _vendor_number(day.get("heavySnorePercent")),
        # vendor WASO is not waso_hours: waso_hours is derived (awake - latency); this is the vendor's own
        "vendor_waso_minutes": _secs_to_min(day.get("wasoDuration")),
        "wakeup_count": _vendor_number(day.get("wakeupCount")),
        "sleep_debt_minutes": _secs_to_min(debt.get("dailySleepDebtSeconds")),
        "sleep_debt_baseline_hours": (
            round(debt["baselineSleepDurationSeconds"] / 3600.0, 2)
            if _vendor_number(debt.get("baselineSleepDurationSeconds")) is not None
            else None
        ),
        "sleep_debt_calibrating": _vendor_bool(debt.get("isCalibrating")),
        "vendor_sleep_quality_score": _vendor_number(sq.get("total")),
        "vendor_sleep_routine_score": _vendor_number(sr.get("total")),
        "latency_out_min": _secs_to_min((sr.get("latencyOutSeconds") or {}).get("current")),
        "vendor_session_count": len(day["sessions"]) if isinstance(day.get("sessions"), list) else None,
    }
    main = _main_session(day)
    if main is not None:
        ss = main.get("stageSummary") or {}
        out.update(
            {
                "device_id": (main.get("device") or {}).get("id") or None,
                "awake_before_sleep_min": _secs_to_min(ss.get("awakeBeforeSleepDuration")),
                "awake_after_sleep_min": _secs_to_min(ss.get("awakeAfterSleepDuration")),
                "out_of_bed_min": _secs_to_min(ss.get("outDuration")),
                "short_awake_count": len(_series_values(main, "shortAwakes")) if "shortAwakes" in (main.get("timeseries") or {}) else None,
            }
        )
        # literal names, never built: tests/privacy_tier_wiring.py finds owner-only fields by name
        for key, f_avg, f_min, f_max in (
            ("tempBedC", "bed_temp_c_avg", "bed_temp_c_min", "bed_temp_c_max"),
            ("tempRoomC", "room_temp_c_avg", "room_temp_c_min", "room_temp_c_max"),
        ):
            vals = _series_values(main, key)
            if vals:
                out[f_avg] = round(statistics.fmean(vals), 2)
                out[f_min] = round(min(vals), 2)
                out[f_max] = round(max(vals), 2)
        hr = _series_values(main, "heartRate")
        if hr:
            out["hr_min_5m"] = round(min(hr), 1)
        # median, not mean: the 5-minute HRV/RMSSD series carry single-epoch artifacts
        # (a 503 ms point between 48 and 44 on a measured night)
        rmssd = _series_values(main, "rmssd")
        if rmssd:
            out["rmssd_median"] = round(statistics.median(rmssd), 1)
    return {k: v for k, v in out.items() if v is not None}


def parse_trends_for_date(
    trends_data: dict,
    wake_date: str,
    bed_side: str,
    tz_offset: float | tzinfo = PACIFIC,
) -> dict | None:
    """
    Extract one night matching wake_date from the Eight Sleep trends API response.

    API response shape:
      {
        "days": [
          {
            "day":             "YYYY-MM-DD",   # local wake date
            "score":           76,
            "sleepDuration":   30870,          # seconds asleep
            "remDuration":     9180,
            "lightDuration":   16770,
            "deepDuration":    4920,
            "presenceDuration":49410,          # time in bed
            "sleepStart":      "<ISO UTC>",
            "sleepEnd":        "<ISO UTC>",
            "tnt":             36,
            "sleepQualityScore": {
              "hrv":             {"current": 36.2},
              "heartRate":       {"current": 56},
              "respiratoryRate": {"current": 12.8},
            },
            "sleepRoutineScore": {
              "latencyAsleepSeconds": {"current": 8040},
            },
          }, ...
        ]
      }
    """
    days = trends_data.get("days") or []
    if not days:
        print("No days found in trends response.")
        return None

    # `day` is the vendor's own local WAKE date, and fetch_day always asks for a
    # two-day window (from=D-1, to=D). A single returned night is therefore just
    # as likely to be D-1 as D — relabelling it as the requested date wrote the
    # same session under two DATE# keys (the 2026-07-10 double-stamp class), so a
    # non-matching night is no match at all, however many were returned.
    target = next((d for d in days if d.get("day") == wake_date), None)
    if target is None:
        print(f"No day matching {wake_date}. Available: {[d.get('day', '?') for d in days]}")
        return None

    def secs_to_hours(s):
        # ADR-104 both ways: a MEASURED zero (0 s of deep sleep, a night with no
        # awake time at all) is 0.0, not absence. Only a missing value is None.
        return round(s / 3600.0, 2) if s is not None else None

    sleep_s = target.get("sleepDuration")
    presence_s = target.get("presenceDuration")
    awake_s = max(presence_s - sleep_s, 0) if (sleep_s is not None and presence_s is not None) else None

    sq = target.get("sleepQualityScore") or {}
    sr = target.get("sleepRoutineScore") or {}

    hr_avg = _safe_float((sq.get("heartRate") or {}).get("current"))
    hrv_avg = _safe_float((sq.get("hrv") or {}).get("current"))
    resp_rate = _safe_float((sq.get("respiratoryRate") or {}).get("current"))

    latency_s = (sr.get("latencyAsleepSeconds") or {}).get("current")
    # latency 0 = asleep the moment he lay down (the best possible onset), not a
    # missing reading — and compute_derived_fields needs it to produce waso_hours.
    latency_min = round(float(latency_s) / 60.0, 1) if latency_s is not None else None

    sleep_start = target.get("sleepStart")
    sleep_end = target.get("sleepEnd")

    record = {
        "sleep_score": _safe_float(target.get("score")),
        "sleep_start": sleep_start,
        "sleep_end": sleep_end,
        "sleep_duration_hours": secs_to_hours(sleep_s),
        "time_to_sleep_min": latency_min,
        "awake_hours": secs_to_hours(awake_s),
        "light_hours": secs_to_hours(target.get("lightDuration")),
        "deep_hours": secs_to_hours(target.get("deepDuration")),
        "rem_hours": secs_to_hours(target.get("remDuration")),
        "hr_avg": hr_avg,
        "hrv_avg": hrv_avg,
        "respiratory_rate": resp_rate,
        "toss_turn_count": None if _tnt_unreported(target) else _safe_float(target.get("tnt")),
        "toss_turn_count_omitted_reason": _tnt_unreported(target),
        "bed_side": bed_side,
        # #4635: the vendor's own state flags for this day entry, stored as sent and
        # under a `vendor_` name so no reader mistakes them for a platform verdict.
        # The night's numbers above are NOT altered, dropped or promoted on the
        # strength of the flag — the writer labels, the read side interprets.
        "vendor_incomplete": _vendor_bool(target.get("incomplete")),
        "vendor_processing": _vendor_bool(target.get("processing")),
        "vendor_lag_minutes": _vendor_number(target.get("lagMinutes")),
    }
    # #6670: night-level fields from the fuller response (owner-only); never overrides a
    # field set above — a name collision would be a defect, so the parser's own wins.
    for k, v in parse_fuller_fields(target).items():
        record.setdefault(k, v)
    # Strip None values before computing derived fields
    record = {k: v for k, v in record.items() if v is not None}

    # ── Field presence validation (F2.5) ──────────────────────────────────────
    ES_CRITICAL = ["sleep_score", "sleep_duration_hours", "sleep_start", "sleep_end"]
    ES_EXPECTED = ["deep_hours", "rem_hours", "light_hours", "hr_avg", "hrv_avg", "respiratory_rate", "time_to_sleep_min"]
    missing_crit = [f for f in ES_CRITICAL if f not in record]
    missing_exp = [f for f in ES_EXPECTED if f not in record]
    if missing_crit:
        print(f"[VALIDATION] ⚠️ CRITICAL fields missing for {wake_date}: {missing_crit}")
    if missing_exp:
        print(f"[VALIDATION] Expected fields missing for {wake_date}: {missing_exp}")

    # Compute and merge all derived clinical fields
    record.update(compute_derived_fields(record, tz_offset))

    return record


# ── Core ingestion ─────────────────────────────────────────────────────────────

# ══════════════════════════════════════════════════════════════════════════════
# P4.1 SIMP-2 framework migration (2026-05-17)
# ══════════════════════════════════════════════════════════════════════════════

from ingestion.ingestion_framework import IngestionConfig, run_ingestion

_secret_cache_simp2 = {"secret": None}


def authenticate(secret_data: dict) -> dict:
    """Reuse cached access_token; full re-login only if missing. Eight Sleep v1
    has no refresh-token endpoint — refresh = re-login with email/password, so
    we avoid proactive refresh to minimize token churn. fetch_day handles
    on-demand 401 → re-login."""
    secret = dict(secret_data)
    if not secret.get("access_token"):
        secret = refresh_token(secret)
    secret = ensure_user_id(secret)
    _secret_cache_simp2["secret"] = secret
    return secret


# #6670: the FULLER trends response, on the same single request. These three
# parameters add `days[].sessions[]` (stage timeline + stageSummary, 5-minute
# heartRate/hrv/rmssd, hourly tempBedC/tempRoomC, respiratoryRate, tnt, shortAwakes,
# snoring episodes) and change nothing else: measured live 2026-12-14 over 112 nights
# (2026-08-20..12-14), every shared day-level value was identical and the parser
# produced byte-identical records from both responses. Added to the existing call,
# never a second request — this is an unofficial API, and the request count and
# schedule stay where they are. The whole response is archived raw (the framework's
# `{"fetched_at", "raw"}` object); what reaches DynamoDB is still only what
# `parse_trends_for_date` extracts.
TRENDS_FULL_PARAMS = {"include-main": "false", "include-all-sessions": "true", "model-version": "v2"}


def _trends_params(from_date: str, to_date: str, tz: str) -> dict:
    return {"from": from_date, "to": to_date, "tz": tz, **TRENDS_FULL_PARAMS}


def fetch_day(credentials: dict, date_str: str) -> dict | None:
    """Fetch the fuller trends response for one wake_date (#6670). Bed temperature now
    arrives in the session series of this same call; the retired /v2/intervals fetch
    stays retired (ADR-118)."""
    secret = _secret_cache_simp2["secret"] or credentials
    user_id_es = secret["user_id"]
    token = secret["access_token"]
    bed_side = secret.get("bed_side", "left")
    tz = secret.get("timezone", "America/Los_Angeles")
    from_date = (datetime.strptime(date_str, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    try:
        trends = api_get(f"/v1/users/{user_id_es}/trends", token, params=_trends_params(from_date, date_str, tz))
    except urllib.error.HTTPError as e:
        if e.code == 401:
            logger.info("Eight Sleep 401 — re-logging in and retrying...")
            secret = refresh_token(secret)
            _secret_cache_simp2["secret"] = secret
            # #481/A-1: persist the fresh token. The framework writes the secret
            # back BEFORE fetch_day runs, so this 401-path re-login was never
            # persisted — every run started with the stale token and re-logged
            # in (126 password grants/week against an unofficial API). This is
            # save_secret()'s first call site; best-effort (a failed persist
            # just means one more re-login next run).
            try:
                save_secret(secret)
                logger.info("Eight Sleep fresh token persisted (401-path re-login)")
            except Exception as se:
                logger.warning("Eight Sleep token persist failed (non-fatal): %s", se)
            trends = api_get(f"/v1/users/{user_id_es}/trends", secret["access_token"], params=_trends_params(from_date, date_str, tz))
        else:
            raise
    return {"trends": trends, "bed_side": bed_side, "tz": tz}


def transform(raw: dict, date_str: str) -> list[dict]:
    """Parse sleep. Bed-temperature merge retired (ADR-118, #489)."""
    if not raw:
        return []
    # #4284: the ZONE, not an offset read off the clock now — each instant of the night
    # converts at its own offset, so a run on the far side of a DST boundary reads it right.
    parsed = parse_trends_for_date(raw["trends"], date_str, raw["bed_side"], tz_offset=_night_zone(raw["tz"]))
    if not parsed:
        return []
    return [
        {
            "source": "eightsleep",
            "date": date_str,
            **parsed,
        }
    ]


_config = IngestionConfig(
    source_name="eightsleep",
    secret_id=SECRET_NAME,
    s3_archive_prefix=f"raw/{USER_ID}/eightsleep",
    schema_version=1,
    enable_gap_detection=True,
    lookback_days=int(os.environ.get("LOOKBACK_DAYS", "7")),
    enable_secret_writeback=True,
    enable_item_size_guard=True,
    refresh_today=True,
    # #2643: a night the API never scores for the requested wake_date (Matthew
    # didn't sleep in the pod, or the vendor simply has no session) currently
    # vanished silently once it aged out of the gap-fill window — the interior-
    # gap alarm (source is in freshness_checker_lambda.DAILY_SOURCES — a record
    # every night is the expected shape) then holds red forever with no way to
    # self-clear. Eight Sleep is DAILY_SOURCES + behavioral=False (worn nightly,
    # passive), so "no record" here is always worth explaining, never a normal
    # rest day the way it is for Strava/Withings.
    record_gap_exhausted_absence=True,
)


def lambda_handler(event: dict, context) -> dict:
    try:
        if event.get("healthcheck"):
            return {"statusCode": 200, "body": "ok"}
        return run_ingestion(_config, authenticate, fetch_day, transform, event, context)
    except Exception as e:
        logger.error("eightsleep ingestion failed: %s", e, exc_info=True)
        raise
