"""
Core data access: profile, caching, DynamoDB queries, serialisation.
"""

import concurrent.futures
import contextvars
import hashlib
import hmac
import json
import os
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import experiment.phase_filter as _phase_filter  # #4061: the derived phase decision (module ref, so it stays patchable)
from boto3.dynamodb.conditions import Key

# ── Serialisation ──
from common.digest_utils import d2f as decimal_to_float  # shared bundled helpers (#970)
from common.strava_read_seam import strava_read_seam  # #4419: multi-device strava duplicates removed at the chokepoint
from ingestion.source_registry import METRIC_TRUTH  # #4630: metrics resolved per day, never by get_sot

from mcp.config import (
    _DEFAULT_SOURCE_OF_TRUTH,
    _LEAN_STRIP,
    API_SECRET_NAME,
    CACHE_PK,
    CACHE_TTL_SECS,
    FIELD_ALIASES,
    MEM_CACHE_TTL,
    PROFILE_PK,
    PROFILE_SK,
    USER_ID,
    USER_PREFIX,
    logger,
    secrets,
    table,
)


def get_api_key():
    try:
        return secrets.get_secret_value(SecretId=API_SECRET_NAME)["SecretString"]
    except Exception as e:
        logger.warning(f"Could not retrieve API key: {e}")
        return None


# ── Profile cache ──
_PROFILE_CACHE = None


def get_profile():
    global _PROFILE_CACHE
    if _PROFILE_CACHE is not None:
        return _PROFILE_CACHE
    try:
        resp = table.get_item(Key={"pk": PROFILE_PK, "sk": PROFILE_SK})
        _PROFILE_CACHE = decimal_to_float(resp.get("Item", {}))
    except Exception as e:
        logger.warning(f"Could not load profile: {e}")
        _PROFILE_CACHE = {}
    return _PROFILE_CACHE


def get_sot(domain: str) -> str:
    """Return the source-of-truth source name for a given domain.

    #4630 box 5: a metric with a registry truth facet (`METRIC_TRUTH` in
    ingestion/source_registry.py — steps today) is NOT answered here. Its truth is
    per-day (Whoop when the wrist has a count, Apple Health otherwise), so a single
    source name would be a second, wrong statement of it — and the stored profile's
    `source_of_truth.steps` (still "apple_health" in the row) would silently win.
    Callers resolve those through common.metric_truth instead.
    """
    if domain in METRIC_TRUTH:
        raise ValueError(
            f"get_sot({domain!r}): resolved per day by common.metric_truth (the METRIC_TRUTH registry facet), not a domain owner"
        )
    profile = get_profile()
    sot_overrides = profile.get("source_of_truth", {})
    return sot_overrides.get(domain, _DEFAULT_SOURCE_OF_TRUTH.get(domain, "strava"))


# ── In-memory cache ──
_MEM_CACHE: dict = {}


def mem_cache_get(key: str):
    entry = _MEM_CACHE.get(key)
    if entry and (time.time() - entry["ts"]) < MEM_CACHE_TTL:
        logger.info(f"[cache:mem] hit — {key}")
        return entry["data"]
    return None


def mem_cache_set(key: str, data):
    _MEM_CACHE[key] = {"data": data, "ts": time.time()}
    logger.info(f"[cache:mem] stored — {key}")


# ── DynamoDB pre-computed cache ──


def ddb_cache_get(cache_key: str):
    """Read a pre-computed result from DynamoDB. Returns None on miss/expiry."""
    try:
        resp = table.get_item(Key={"pk": CACHE_PK, "sk": f"TOOL#{cache_key}"})
        item = resp.get("Item")
        if not item:
            return None
        ttl = item.get("ttl")
        if ttl and float(ttl) < time.time():
            logger.info(f"[cache:ddb] stale — {cache_key}")
            return None
        payload = item.get("payload")
        if payload:
            logger.info(f"[cache:ddb] hit — {cache_key}")
            return json.loads(payload)
    except Exception as e:
        logger.warning(f"[cache:ddb] read error for {cache_key}: {e}")
    return None


def ddb_cache_set(cache_key: str, data):
    """Write a pre-computed result to DynamoDB cache with a TTL."""
    try:
        ttl_epoch = int(time.time()) + CACHE_TTL_SECS
        table.put_item(
            Item={
                "pk": CACHE_PK,
                "sk": f"TOOL#{cache_key}",
                "payload": json.dumps(data, default=str),
                "ttl": Decimal(str(ttl_epoch)),
                "computed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        )
        logger.info(f"[cache:ddb] stored — {cache_key}")
    except Exception as e:
        logger.warning(f"[cache:ddb] write error for {cache_key}: {e}")


# ── OAuth authorization-code store (SEC-01 / #779) ──
# The remote MCP auth flow must not mint a bearer for an unbound request. /authorize
# issues a single-use, short-lived code bound to the client's PKCE challenge and
# redirect_uri; /token may only exchange a code this server actually issued. Codes
# live in the single table under a dedicated partition with a DDB TTL, and are
# consumed atomically (delete-if-exists) so a code can never be replayed.
_OAUTH_PK = f"OAUTH#{USER_ID}"
OAUTH_CODE_TTL_SECS = 600  # 10 min — an auth code is exchanged immediately in practice


def oauth_code_store(code: str, code_challenge: str, code_challenge_method: str, redirect_uri: str) -> bool:
    """Persist a server-issued authorization code with its PKCE binding. Returns True on success."""
    try:
        ttl_epoch = int(time.time()) + OAUTH_CODE_TTL_SECS
        table.put_item(
            Item={
                "pk": _OAUTH_PK,
                "sk": f"CODE#{code}",
                "code_challenge": code_challenge or "",
                "code_challenge_method": (code_challenge_method or "").upper(),
                "redirect_uri": redirect_uri or "",
                "ttl": Decimal(str(ttl_epoch)),
                "issued_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        )
        return True
    except Exception as e:
        logger.warning(f"[oauth] code store failed: {e}")
        return False


def oauth_code_consume(code: str):
    """Atomically consume a one-time authorization code. Returns the stored binding
    dict if the code existed, was unexpired, and had not already been consumed; else
    None. A conditional UpdateItem (set consumed=true only if the code exists and is
    unconsumed) is the atomic single-use gate — a forged or replayed code fails the
    condition. UpdateItem is used rather than DeleteItem because the MCP role's
    DeleteItem is deliberately scoped to the meal-prune partition only (see
    role_policies.mcp_server); the item is left to expire via its TTL."""
    if not code:
        return None
    try:
        # `consumed` is a DynamoDB reserved word — alias it via ExpressionAttributeNames.
        resp = table.update_item(
            Key={"pk": _OAUTH_PK, "sk": f"CODE#{code}"},
            UpdateExpression="SET #consumed = :t",
            ConditionExpression="attribute_exists(sk) AND attribute_not_exists(#consumed)",
            ExpressionAttributeNames={"#consumed": "consumed"},
            ExpressionAttributeValues={":t": True},
            ReturnValues="ALL_NEW",
        )
    except Exception as e:
        # ConditionalCheckFailedException (unknown/replayed code) lands here too — all
        # failure modes collapse to "invalid code", which is the correct client signal.
        logger.warning(f"[oauth] code consume rejected: {type(e).__name__}")
        return None
    item = resp.get("Attributes") or {}
    ttl = item.get("ttl")
    if ttl and float(ttl) < time.time():
        # DDB TTL deletion can lag; enforce expiry ourselves.
        return None
    return {
        "code_challenge": item.get("code_challenge", ""),
        "code_challenge_method": (item.get("code_challenge_method") or "").upper(),
        "redirect_uri": item.get("redirect_uri", ""),
    }


# ── Remote-session bearer store (SEC / #893) ──
# #779 hardened the /token *code exchange* (single-use, PKCE-bound, redirect-checked),
# but /token still handed back the permanent, key-derived Desktop bearer — so anyone
# who completes the (auto-approving) OAuth flow received a credential that never
# expires. Address possession thus implied a permanent bearer. Fix: /token now mints a
# random, short-lived, individually-revocable session bearer stored here. The static
# Desktop bearer path (hmac of the API key) is UNCHANGED — this is purely additive, so
# Claude Desktop keeps working while the remote (claude.ai) path gets expiring,
# revocable tokens that silently re-authorize on expiry.
SESSION_TOKEN_TTL_SECS = 86400  # 24h — matches the historical expires_in the client already expects
SESSION_TOKEN_PREFIX = "lps_"  # noqa: S105 — token *prefix* label, not a secret value; distinct from the static "lp_" Desktop bearer


def session_token_issue(family: str | None = None):
    """Mint + persist a random, short-lived session bearer. Returns the token string,
    or None if the store write failed. 256 bits of uuid4 (os.urandom-backed) entropy,
    mirroring the opaque-code idiom in _handle_authorize.

    #6639: a session minted by a refresh-token family carries the family id, so revoking
    the family (a replayed refresh token) kills its live access sessions too."""
    token = SESSION_TOKEN_PREFIX + uuid.uuid4().hex + uuid.uuid4().hex
    try:
        ttl_epoch = int(time.time()) + SESSION_TOKEN_TTL_SECS
        item = {
            "pk": _OAUTH_PK,
            "sk": f"SESSION#{token}",
            "ttl": Decimal(str(ttl_epoch)),
            "issued_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        if family:
            item["family"] = family
        table.put_item(Item=item)
        return token
    except Exception as e:
        logger.warning(f"[oauth] session token store failed: {e}")
        return None


def session_token_valid(token: str) -> bool:
    """True iff `token` is a known, unexpired, unrevoked session bearer. Expiry is
    enforced in-process because DDB TTL deletion can lag by up to ~48h; an explicit
    `revoked` flag allows immediate revocation ahead of TTL."""
    if not token or not token.startswith(SESSION_TOKEN_PREFIX):
        return False
    try:
        resp = table.get_item(Key={"pk": _OAUTH_PK, "sk": f"SESSION#{token}"})
    except Exception as e:
        logger.warning(f"[oauth] session token lookup error: {type(e).__name__}")
        return False
    item = resp.get("Item")
    if not item or item.get("revoked"):
        return False
    ttl = item.get("ttl")
    if ttl and float(ttl) < time.time():
        return False
    family = item.get("family")
    if family and not _refresh_family_live(str(family)):
        return False  # #6639: its refresh family was revoked (replay) — the session dies with it
    return True


def session_token_revoke(token: str) -> bool:
    """Revoke a session bearer immediately (sets revoked=true; the row still TTL-expires).
    Operational kill-switch for a leaked token. Uses a conditional UpdateItem because the
    MCP role's DeleteItem is scoped to the meal-prune partition only (role_policies.mcp_server)."""
    if not token or not token.startswith(SESSION_TOKEN_PREFIX):
        return False
    try:
        table.update_item(
            Key={"pk": _OAUTH_PK, "sk": f"SESSION#{token}"},
            UpdateExpression="SET #revoked = :t",
            ConditionExpression="attribute_exists(sk)",
            ExpressionAttributeNames={"#revoked": "revoked"},
            ExpressionAttributeValues={":t": True},
        )
        return True
    except Exception as e:
        logger.warning(f"[oauth] session token revoke rejected: {type(e).__name__}")
        return False


# ── Rotating refresh tokens (#6639) ──
# The 24 h session bearer alone made the client redo /authorize daily, and the mobile sign-in
# sheet does not keep the 90-day approval cookie, so the owner re-entered the access code almost
# every day. /token now also returns a refresh token (RFC 6749 §6), rotating per RFC 9700 §4.14:
#
# - FAMILY row `RFAMILY#<id>`: the client_id it is bound to, its absolute expiry (the original
#   authorization + 90 days; rotation never extends it) and a `revoked` flag. Sessions minted
#   from the family carry its id and are refused once it is revoked (session_token_valid).
# - TOKEN row `REFRESH#<hmac>`: only HMAC-SHA256(api key, domain ‖ token) is stored — never the
#   plaintext — so a table dump yields nothing to present, and an API-key rotation (90-day
#   auto-rotation) makes every outstanding refresh token unmatchable: refresh tokens are no more
#   permissive than sessions across a rotation (strictly less — sessions survive it).
# - Each use retires the presented row with a conditional UpdateItem (only one of two concurrent
#   refreshes can win) and mints the next token in the same family. A retired token presented
#   again — a replay, or the loser of a race — revokes the whole family.
#
# Only GetItem / PutItem / UpdateItem on the OAUTH# partition: the actions the MCP role already
# holds on the table (cdk/stacks/role_policies_serve.py `mcp_server`, sid "DynamoDB"). Rows are
# left to expire by their DynamoDB `ttl`; expiry is enforced in-process because TTL deletion lags.
REFRESH_TOKEN_PREFIX = "lpr_"  # noqa: S105 — token *prefix* label, not a secret value
REFRESH_FAMILY_MAX_SECS = 90 * 24 * 3600  # absolute: 90 days from the original authorization
REFRESH_CLIENT_ID_MAX_LEN = 256  # a client_id longer than any registration mints is never bound
_REFRESH_HASH_DOMAIN = b"life-platform-refresh-v1:"


def refresh_token_digest(token: str, api_key: str) -> str:
    """The stored form of a refresh token: HMAC-SHA256 under the API key, on its own domain."""
    return hmac.new(api_key.encode(), _REFRESH_HASH_DOMAIN + token.encode(), hashlib.sha256).hexdigest()


def _refresh_put(family: str, client_id: str, expires: int, api_key: str) -> str | None:
    """Mint one refresh token in `family` and store its digest. Returns the plaintext (for the
    response only) or None if the write failed."""
    token = REFRESH_TOKEN_PREFIX + os.urandom(32).hex()  # 256 bits from the OS CSPRNG
    try:
        table.put_item(
            Item={
                "pk": _OAUTH_PK,
                "sk": f"REFRESH#{refresh_token_digest(token, api_key)}",
                "family": family,
                "client_id": client_id,
                "expires": Decimal(str(expires)),
                "ttl": Decimal(str(expires)),
                "issued_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
            ConditionExpression="attribute_not_exists(sk)",
        )
        return token
    except Exception as e:
        logger.warning(f"[oauth] refresh token store failed: {type(e).__name__}")
        return None


def refresh_family_start(client_id: str, api_key: str) -> tuple[str, str] | None:
    """Open a refresh family at an authorization-code exchange. Returns (family_id, refresh_token)
    or None (no client_id to bind, no key, or a store failure — the caller then issues no refresh
    token)."""
    if not api_key or not client_id or len(client_id) > REFRESH_CLIENT_ID_MAX_LEN:
        return None
    family = uuid.uuid4().hex
    expires = int(time.time()) + REFRESH_FAMILY_MAX_SECS
    try:
        table.put_item(
            Item={
                "pk": _OAUTH_PK,
                "sk": f"RFAMILY#{family}",
                "client_id": client_id,
                "expires": Decimal(str(expires)),
                # Kept a session-lifetime past `expires` so a session minted just before the family
                # ends still finds its (live) family row rather than being cut short.
                "ttl": Decimal(str(expires + SESSION_TOKEN_TTL_SECS)),
                "issued_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
            ConditionExpression="attribute_not_exists(sk)",
        )
    except Exception as e:
        logger.warning(f"[oauth] refresh family store failed: {type(e).__name__}")
        return None
    token = _refresh_put(family, client_id, expires, api_key)
    return (family, token) if token else None


def refresh_family_revoke(family: str) -> bool:
    """Revoke a whole refresh family: every refresh token in it and every session minted from it
    stop working at once (both check the family row)."""
    if not family:
        return False
    try:
        table.update_item(
            Key={"pk": _OAUTH_PK, "sk": f"RFAMILY#{family}"},
            UpdateExpression="SET #revoked = :t",
            ConditionExpression="attribute_exists(sk)",
            ExpressionAttributeNames={"#revoked": "revoked"},
            ExpressionAttributeValues={":t": True},
        )
        return True
    except Exception as e:
        logger.warning(f"[oauth] refresh family revoke rejected: {type(e).__name__}")
        return False


def _refresh_family_row(family: str):
    try:
        return table.get_item(Key={"pk": _OAUTH_PK, "sk": f"RFAMILY#{family}"}, ConsistentRead=True).get("Item")
    except Exception as e:
        logger.warning(f"[oauth] refresh family lookup error: {type(e).__name__}")
        return None


def _refresh_family_live(family: str) -> bool:
    """True iff the family row exists and is not revoked (a session's 24 h may run past the
    family's own expiry; the refresh path enforces that expiry, not this check)."""
    row = _refresh_family_row(family)
    return bool(row) and not row.get("revoked")


def _is_conditional_failure(e: Exception) -> bool:
    """True for DynamoDB's ConditionalCheckFailedException (botocore ClientError shape)."""
    response = getattr(e, "response", None)
    code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
    return code == "ConditionalCheckFailedException"


def refresh_token_rotate(token: str, client_id: str, api_key: str) -> dict:
    """Redeem a refresh token (RFC 6749 §6) with rotation. Returns one of
    {"status": "ok", "family": id, "refresh_token": new}, {"status": "invalid"} (unknown, expired,
    client mismatch, revoked family, wrong key), {"status": "replay"} (a retired token: the family
    is now revoked) or {"status": "error"} (a store failure after the presented token was retired).
    Never logs the token or its digest."""
    if not api_key or not token or not token.startswith(REFRESH_TOKEN_PREFIX):
        return {"status": "invalid"}
    sk = f"REFRESH#{refresh_token_digest(token, api_key)}"
    try:
        row = table.get_item(Key={"pk": _OAUTH_PK, "sk": sk}, ConsistentRead=True).get("Item")
    except Exception as e:
        logger.warning(f"[oauth] refresh token lookup error: {type(e).__name__}")
        return {"status": "invalid"}
    if not row:
        return {"status": "invalid"}
    family = str(row.get("family") or "")
    if row.get("retired"):
        refresh_family_revoke(family)
        logger.warning("[oauth] retired refresh token presented — family revoked")
        return {"status": "replay"}
    bound = str(row.get("client_id") or "")
    if not client_id or not bound or not hmac.compare_digest(client_id.encode(), bound.encode()):
        return {"status": "invalid"}
    fam = _refresh_family_row(family)
    if not fam or fam.get("revoked"):
        return {"status": "invalid"}
    if not hmac.compare_digest(str(fam.get("client_id") or "").encode(), bound.encode()):
        return {"status": "invalid"}
    now = time.time()
    expires = int(fam.get("expires") or 0)
    if expires <= now or float(row.get("expires") or 0) <= now:
        return {"status": "invalid"}
    # The single-use gate: only one request can flip `retired` on this row. A loser of a race is a
    # replay by definition (it presented a token another request already redeemed).
    try:
        table.update_item(
            Key={"pk": _OAUTH_PK, "sk": sk},
            UpdateExpression="SET #retired = :t, #retired_at = :at",
            ConditionExpression="attribute_exists(sk) AND attribute_not_exists(#retired)",
            ExpressionAttributeNames={"#retired": "retired", "#retired_at": "retired_at"},
            ExpressionAttributeValues={":t": True, ":at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
        )
    except Exception as e:
        if not _is_conditional_failure(e):
            logger.warning(f"[oauth] refresh token retire error: {type(e).__name__}")
            return {"status": "error"}  # transient: the token is NOT retired, the client may retry
        refresh_family_revoke(family)
        logger.warning("[oauth] refresh token retire lost a race — family revoked")
        return {"status": "replay"}
    new_token = _refresh_put(family, bound, expires, api_key)  # same family, same absolute expiry
    if not new_token:
        return {"status": "error"}
    return {"status": "ok", "family": family, "refresh_token": new_token}


# ── DynamoDB queries ──

import re

from common.macrofactor_fields import NO_FUTURE_SOURCES, latest_day_condition

_SAFE_SOURCE = re.compile(r"^[a-zA-Z0-9_]+$")
#: #5431: sources whose DATE# rows are observations of a day that has happened — never read past today.
_NO_FUTURE_SOURCES = NO_FUTURE_SOURCES  # the ONE declaration lives in common/macrofactor_fields.py (box 2)

# ADR-058: phase filter — hides phase=pilot records. Applied to an EXPERIMENT_SCOPED
# source by default (the decision is derived per source since #4061 — see query_source)
# or whenever a caller passes include_pilot=False. Records without a phase attribute
# (genome, profile, config, board) pass through.
_PHASE_FILTER_EXPRESSION = "(#phase = :phase_experiment OR attribute_not_exists(#phase))"
_PHASE_FILTER_NAMES = {"#phase": "phase"}
_PHASE_FILTER_VALUES = {":phase_experiment": "experiment"}


def _apply_phase_filter(kwargs: dict, include_pilot: bool = False) -> dict:
    if include_pilot:
        return kwargs
    out = dict(kwargs)
    existing = out.get("FilterExpression")
    out["FilterExpression"] = f"({existing}) AND {_PHASE_FILTER_EXPRESSION}" if existing else _PHASE_FILTER_EXPRESSION
    names = dict(out.get("ExpressionAttributeNames") or {})
    names.update(_PHASE_FILTER_NAMES)
    out["ExpressionAttributeNames"] = names
    values = dict(out.get("ExpressionAttributeValues") or {})
    values.update(_PHASE_FILTER_VALUES)
    out["ExpressionAttributeValues"] = values
    return out


def _resolve_include_pilot(source, include_pilot):
    """The phase decision for one read: an explicit bool wins, `None` DERIVES it (#4061).

    `None` asks the taxonomy — `phase_filter.source_reads_cross_phase(source)` (#2109) — so
    a RAW_TIMESERIES / CROSS_PHASE / SYSTEM_STATE partition reads across every phase
    (bounded by the caller's DATE window, never by the phase tag) and an EXPERIMENT_SCOPED
    one keeps the ADR-058 filter. That helper is fail-soft and conservative: an unknown or
    unclassifiable source keeps the filter. Returns `(include_pilot, derived)`.
    """
    if include_pilot is None:
        return bool(_phase_filter.source_reads_cross_phase(source)), True
    return bool(include_pilot), False


def _resolve_include_pilot_key(pk, sk_prefix="", include_pilot=None):
    """`_resolve_include_pilot` for a DIRECT `_apply_phase_filter` caller that knows its key,
    not a bare source (#4088) — e.g. `USER#matthew` + `SOURCE#intelligence_quality#…`.

    `None` asks `phase_taxonomy.classify(pk, sk)`: anything but EXPERIMENT_SCOPED reads
    across every phase. Fail-soft and conservative, like `source_reads_cross_phase`: an
    unclassifiable key keeps the filter. Returns `(include_pilot, derived)`.
    """
    if include_pilot is not None:
        return bool(include_pilot), False
    try:
        from experiment import phase_taxonomy

        return phase_taxonomy.classify(pk, sk_prefix) != phase_taxonomy.EXPERIMENT_SCOPED, True
    except Exception:  # noqa: BLE001 — unclassifiable: keep the current-cycle filter
        return False, True


def query_source(source, start_date, end_date, lean=False, include_pilot=None):
    """Query DynamoDB by source + date range with full pagination.

    #4061: the phase decision is DERIVED at this chokepoint. `include_pilot=None` (the
    default) asks the source's taxonomy class, so no call site has to opt a raw timeseries
    back in — before this, 46 MCP read sites took the old `include_pilot=False` default
    and every RAW_TIMESERIES read (Strava's 230 pre-genesis days 2024-09-15..2025-05-10,
    all `phase=pilot`) was truncated at the current genesis. An EXPERIMENT_SCOPED source
    (computed_metrics, habit_scores, ...) still gets the ADR-058 filter. An explicit
    `include_pilot=True/False` wins and behaves exactly as before.

    A derived read also drops superseded rows (`tombstone=true`) — the item-level rule
    `phase_filter.singleton_visible` encodes for key reads, and the one #4030 needed the
    moment the filter came off `SOURCE#hevy` (421 legacy daily aggregates superseded in
    place, every date also covered by a per-workout row). An explicit bool does not.
    """
    if not source or not _SAFE_SOURCE.match(source):
        logger.warning(f"query_source: rejected invalid source name: {source!r}")
        return []
    if source in _NO_FUTURE_SOURCES:
        # #5431: intake is never read from a day after the Pacific today, whatever end the caller
        # passed — MacroFactor's export carries projected values for days that have not happened.
        end_date = min(end_date, pacific_today())
        if start_date > end_date:
            return []  # DynamoDB rejects a BETWEEN whose lower bound exceeds the upper
    # #5813: inside one plan_next_session call the same (source, window) is read once and each caller gets its own copy;
    # outside a plan call (every other tool, the crons) `memo_get` always misses and `memo_put` stores nothing. The key is
    # the READ, not the call's spelling: the RESOLVED phase decision (an explicit bool and a derived one that resolve the
    # same differ only in the tombstone drop, so `derived` is in the key), and never `lean` — a lean read is the same
    # query with `_LEAN_STRIP` removed afterwards, so the memo holds the full rows and a lean caller strips its own copy.
    from mcp import plan_call_scope

    include_pilot, derived = _resolve_include_pilot(source, include_pilot)
    memo_key = (source, start_date, end_date, include_pilot, derived)
    hit = plan_call_scope.memo_get(plan_call_scope.SOURCE_RANGE, memo_key)
    if hit is plan_call_scope.MISS and source not in _EXACT_WINDOW_ONLY:
        hit = _covered_read(source, start_date, end_date, include_pilot, derived)
    if hit is not plan_call_scope.MISS:
        return _lean(hit) if lean else hit
    pk = f"{USER_PREFIX}{source}"
    kwargs = _apply_phase_filter(
        {"KeyConditionExpression": Key("pk").eq(pk) & Key("sk").between(f"DATE#{start_date}", f"DATE#{end_date}~")},
        include_pilot=include_pilot,
    )
    items = []
    while True:
        response = table.query(**kwargs)
        items.extend(response.get("Items", []))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            break
        kwargs["ExclusiveStartKey"] = last_key
        logger.info(f"query_source paginating {source}: {len(items)} items so far")
    if derived:
        items = [i for i in items if not i.get("tombstone")]
    raw = strava_read_seam(source, decimal_to_float(items))  # #4419: every MCP history read of strava is deduped here
    plan_call_scope.memo_put(plan_call_scope.SOURCE_RANGE, memo_key, raw)
    return _lean(raw) if lean else raw


# #5813 (2026-12-11): a source whose stored rows are NOT a per-row function of the query — strava's read seam dedupes
# ACROSS rows (#4419), so a slice of a wider deduped window need not equal the narrower window deduped — is served from the
# per-call memo only for the exact window it was read over.
_EXACT_WINDOW_ONLY = frozenset({"strava"})


def _covered_read(source, start_date, end_date, include_pilot, derived):
    """#5813 (2026-12-11): inside a plan call, a window that lies inside a window ALREADY read for the same source and the
    same phase decision is that read's rows with `DATE#{start_date}` <= sk <= `DATE#{end_date}~` — exactly what the
    query returns: the key condition is that range on sk, and every other step of the read (the phase filter, the
    tombstone drop, the float cast) is per row. A copy, like every memo hit; `MISS` when no read covers it. Measured on
    the live stage-1 read set: 26 of 49 `query_source` reads lay inside an earlier one."""
    from mcp import plan_call_scope

    lo, hi = f"DATE#{start_date}", f"DATE#{end_date}~"

    def covers(key):
        # compared as the sk BOUNDS the two queries used, never as the date strings (a short or odd day key sorts differently)
        return key[0] == source and key[3] == include_pilot and key[4] == derived and f"DATE#{key[1]}" <= lo and hi <= f"DATE#{key[2]}~"

    return plan_call_scope.memo_slice(
        plan_call_scope.SOURCE_RANGE, covers, lambda rows: [r for r in rows if lo <= str(r.get("sk") or "") <= hi]
    )


def _lean(rows):
    """`rows` without the `_LEAN_STRIP` fields — what a `lean=True` read returns."""
    return [{k: v for k, v in item.items() if k not in _LEAN_STRIP} for item in rows]


def parallel_query_sources(sources, start_date, end_date, lean=False, include_pilot=None):
    """Query multiple DynamoDB sources concurrently.

    `include_pilot=None` (default) derives the phase decision PER SOURCE (#4061) — a mixed
    list that holds one experiment-scoped partition must not widen that one. An explicit
    bool applies to the whole fan-out, as before.
    """
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(sources), 5)) as pool:
        # #5813: each worker runs in a copy of the caller's context, so a plan call's per-call read memo (a ContextVar,
        # which a bare pool thread does not inherit) covers the fan-out too; outside a plan call the copy holds no memo.
        future_to_src = {
            pool.submit(contextvars.copy_context().run, query_source, src, start_date, end_date, lean, include_pilot): src
            for src in sources
        }
        for future in concurrent.futures.as_completed(future_to_src):
            src = future_to_src[future]
            try:
                results[src] = future.result()
            except Exception as e:
                logger.warning(f"parallel_query_sources failed for {src}: {e}")
                results[src] = []
    return results


def _edge_date(source, newest, include_pilot, derived, tbl=None):
    """The first (oldest) or last (newest) visible DATE# day of one partition, or None.

    Visibility is the read's own: the same phase decision `query_source` applies, and a derived
    read skips superseded rows. The phase test runs here, not as a FilterExpression, because a
    filter is applied after `Limit` and would answer "no rows" for a page of hidden ones."""
    pk = f"{USER_PREFIX}{source}"
    kwargs = {
        "KeyConditionExpression": latest_day_condition(pk, source) if newest else Key("pk").eq(pk) & Key("sk").begins_with("DATE#"),
        "ScanIndexForward": not newest,
        "Limit": 25,
        "ProjectionExpression": "sk, #phase, tombstone",
        "ExpressionAttributeNames": {"#phase": "phase"},
    }
    while True:
        resp = (tbl or table).query(**kwargs)
        for item in resp.get("Items", []):
            if not include_pilot and item.get("phase") not in (None, "experiment"):
                continue
            if derived and item.get("tombstone"):
                continue
            return item["sk"].split("#")[1]  # DATE#<day>[#suffix] — the stored Pacific day, not a clock read
        if "LastEvaluatedKey" not in resp:
            return None
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def source_coverage(source, include_pilot=None, tbl=None):
    """The ingested span of one source as a read sees it (#6679): `{"earliest_date", "latest_date"}`.

    An empty result outside this span means "not ingested", never "nothing happened" — a chat once
    answered "no weigh-in" for a day the platform had simply never stored. Two key-ordered reads,
    each normally one item."""
    if not source or not _SAFE_SOURCE.match(source):
        return {"earliest_date": None, "latest_date": None}
    include_pilot, derived = _resolve_include_pilot(source, include_pilot)
    return {
        "earliest_date": _edge_date(source, False, include_pilot, derived, tbl),
        "latest_date": _edge_date(source, True, include_pilot, derived, tbl),
    }


def first_ingested_date(source, tbl=None):
    """The oldest stored DATE# day of the raw partition, every phase included (#6679), or None."""
    if not source or not _SAFE_SOURCE.match(source):
        return None
    return _edge_date(source, False, True, False, tbl)


def annotate_empty_with_coverage(result, source):
    """#6681: an empty tool answer says WHERE the source's coverage is, so a window before the first stored day reads
    "never ingested" rather than "no data" (e.g. MacroFactor's tombstoned 2025-11-24..2026-02-21 mock seed rows). Applies only
    to a dict with `error` + `start_date` + `end_date`; anything else, or an unreadable edge, is returned untouched."""
    if not (isinstance(result, dict) and result.get("error") and result.get("start_date") and result.get("end_date")):
        return result
    try:
        coverage = source_coverage(source)
    except Exception:  # noqa: BLE001 — coverage is context; an unreadable edge never changes the answer
        return result
    status, note = coverage_status(coverage, result["start_date"], result["end_date"], 0)
    return {**result, "coverage": coverage, "coverage_status": status, **({"coverage_note": note} if note else {})}


def coverage_status(coverage, start_date, end_date, returned_rows):
    """Where a requested window sits against the ingested span, in words a caller can repeat (#6679).

    `within_coverage` with no rows is NOT proof the vendor holds nothing — it is the honest reading
    for a behavioural source (no weigh-in that day), and the case a missed import also produces."""
    earliest, latest = coverage.get("earliest_date"), coverage.get("latest_date")
    if earliest is None:
        return "no_ingested_data", "Nothing has been ingested for this source; an empty result says nothing about the days."
    if end_date < earliest:
        return "before_coverage", f"The window ends before ingested history starts ({earliest}); these days were never ingested."
    if start_date > latest:
        return "after_coverage", f"The window starts after the newest ingested day ({latest}); these days have not been ingested yet."
    if start_date < earliest or end_date > latest:
        return "partly_outside_coverage", f"Ingested history spans {earliest} → {latest}; days outside that span were never ingested."
    if not returned_rows:
        return "within_coverage", (
            "Inside the ingested span, but no row is stored for these days. For a behavioural source that usually "
            "means no measurement; it is not proof the vendor holds none."
        )
    return "within_coverage", None


def query_source_range(source, start_date, end_date, include_pilot=None):
    """Alias for query_source used by some tools (same derived default, #4061)."""
    return query_source(source, start_date, end_date, include_pilot=include_pilot)


# ── #4032 → #4061: the cross-phase read path is now the DEFAULT ─────────────────────
#
# #4032 added the two helpers below so a RAW_TIMESERIES read could opt out of the ADR-058
# filter one call site at a time; #4030/#4031/#4032 migrated three tools that way, and the
# other 46 sites kept the truncating default. #4061 moved the derivation into
# `query_source` itself (the chokepoint), so both helpers are now thin aliases for the
# derived default. They stay because their call sites name the intent, and
# `tests/test_mcp_query_source_derived_phase_4061.py` guards the SET of call sites.


def query_source_cross_phase(source, start_date, end_date, lean=False):
    """`query_source` with the phase decision derived from the taxonomy (#4032, alias since #4061)."""
    return query_source(source, start_date, end_date, lean=lean, include_pilot=None) or []


def parallel_query_sources_cross_phase(sources, start_date, end_date, lean=False):
    """`parallel_query_sources` with a per-source derived phase decision (#4032, alias since #4061)."""
    return parallel_query_sources(sources, start_date, end_date, lean=lean, include_pilot=None)


def phases_of(items) -> list:
    """The phase tags actually present in `items` — `unstamped` for rows carrying none."""
    return sorted({str(r.get("phase") or "unstamped") for r in (items or [])})


def phase_scope_block(reads: dict) -> dict:
    """The provenance a cross-phase answer carries: what was read, over what window, across which phases.

    `reads` maps a label (usually `"<source>_<window>"`) to the row list that came back.
    An answer that silently truncated at a cycle boundary is indistinguishable from an
    honest one; that read is the whole reason #4030/#4032 exist, so every surface that
    publishes a number off these reads states its scope alongside it.
    """
    return {
        "phase_filter": (
            "derived per source from phase_filter.source_reads_cross_phase (ADR-077/#2109) — "
            "a raw_timeseries partition is read across every phase, bounded only by the window"
        ),
        "sources": {label: {"rows": len(rows or []), "phases": phases_of(rows)} for label, rows in (reads or {}).items()},
    }


def date_diff_days(start, end):
    try:
        return (datetime.strptime(end, "%Y-%m-%d") - datetime.strptime(start, "%Y-%m-%d")).days
    except Exception:
        return 0


def pacific_today():
    """Today's date (YYYY-MM-DD) in Pacific time — the calendar day the data is keyed by.

    Data is keyed by the Pacific day a behavior occurred; deriving "today" from a raw
    UTC ``now`` selects tomorrow's (empty) PT day for any caller in the UTC-evening
    window. See ``docs/reviews/PLATFORM_AUDIT_2026-06-30.md`` BUG-03.

    #1964: this is now a thin DELEGATE, not a mirror. The old docstring's premise
    ("the MCP bundle resolves shared modules from the layer, not lambdas/") is
    stale — under the one-bundle rule (#781) ``stage_mcp()`` stages the whole
    ``lambdas/`` tree at the zip root, which is why this module already imports
    ``common.digest_utils`` at the top. A re-implementation here was a second
    Pacific frame that could drift from the canonical one; delegating means it
    cannot. Kept as a named function because ~10 ``mcp/tools_*`` modules import it.
    """
    from common.pacific_time import pacific_today as _pacific_today

    return _pacific_today()


def resolve_field(source, field):
    aliases = FIELD_ALIASES.get(source, {})
    return aliases.get(field, field)


# ── Derived-layer honesty (#3767, epic #3762) ────────────────────────────────
# A tool that reads a DERIVED partition (a projection some job computed) has two ways to
# return nothing, and they mean opposite things: "the thing you asked about did not
# happen" and "the layer that would know never ran". `get_exercise_notes` returned
# `sessions_with_notes: 0, timeline: []` — a clean, confident zero — at the same minute
# `get_freshness_status` reported that same layer `extractor_dark: true, 15/15 degraded`.
# The reader cannot tell those apart, and on 2026-09-13 a coach did not: it reported "no
# history" for a movement with twelve logged sessions.
#
# So a derived-layer read states its layer's status, and an unreadable layer returns
# `None`, never `0`. The owner's rule, verbatim: "empty should be indistinguishable from
# 'we couldn't look' only if it actually is."
LAYER_OK = "ok"
LAYER_DEGRADED = "degraded"
LAYER_DARK = "dark"
LAYER_UNKNOWN = "unknown"


def derived_layer_status(health: dict | None) -> tuple[str, str]:
    """(status, reason) for a derived layer, from its own health block.

    `health` is whatever the layer's health function returned — the shape is not assumed
    beyond `checked` / `extractor_dark` / `degraded`, so a layer with no health function
    yet resolves to `unknown` rather than silently reading as healthy.
    """
    if not isinstance(health, dict) or not health:
        return LAYER_UNKNOWN, "no health signal for this layer — status unknown, not healthy"
    if not health.get("checked"):
        return LAYER_UNKNOWN, f"the layer's own health check could not run ({health.get('error') or 'no reason given'})"
    # #3699: a layer that says it is degraded and cannot say WHY sends its reader back to
    # hypotheses. The producer supplies the tally; this is the sentence every consumer reads.
    why = health.get("degraded_reasons_note") or ""
    if health.get("extractor_dark"):
        noted = health.get("noted_exercise_sessions")
        return (
            LAYER_DARK,
            f"the producer is dark — {noted} noted session(s) in the last {health.get('lookback_days')}d produced "
            f"{health.get('degraded')} degraded and {health.get('missing_records')} missing record(s)"
            + (f" (degrade reasons: {why})" if why else "")
            + ". Counts from this layer are withheld: they would read as measured zeros.",
        )
    if health.get("degraded"):
        return (
            LAYER_DEGRADED,
            f"{health.get('degraded')} of {health.get('records_found')} recent record(s) are degraded — "
            "deterministic signals only, the semantic pass did not run on those" + (f" (degrade reasons: {why})" if why else "") + ".",
        )
    return LAYER_OK, ""
