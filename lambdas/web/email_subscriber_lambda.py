"""
Email Subscriber Lambda — v1.0.0 (BS-03)
Handles subscribe / confirm / unsubscribe for averagejoematt.com.

DynamoDB partition: USER#matthew#SOURCE#subscribers
SK pattern: EMAIL#<sha256_of_email>

Record schema:
  pk          USER#matthew#SOURCE#subscribers
  sk          EMAIL#<sha256>
  email       <plaintext email>
  status      pending_confirmation | confirmed | unsubscribed
  created_at  ISO timestamp (first subscribe request)
  confirmed_at ISO timestamp (when double opt-in completed)
  unsubbed_at ISO timestamp (when unsubscribed)
  source      subscribe_page | referral | ...  (see attribution note below)
  ip_hash     SHA256 of source IP (for abuse detection, non-identifying)

Attribution (#1621): three signals of DIFFERENT confidence are stored as SEPARATE
  attributes, never collapsed into one string, because "the UTM said reddit" and "the
  user typed Reddit" are not the same claim and the 60-day growth gate has to be able
  to tell them apart:
    attr_utm_source/_medium/_campaign  MEASURED — captured site-wide on landing by the
                                       browser attribution module, persisted in
                                       sessionStorage, posted with the form.
    attr_self_reported                 SELF-REPORTED — the free-text "how'd you find
                                       this?" field. A human's recollection.
    attr_referrer_host                 MEASURED, WEAK — HOST ONLY from the HTTP Referer
                                       header. Never the path, never the query string:
                                       a full Referer URL can carry PII and this
                                       partition's retention is unsigned. See
                                       `utm.referrer_host`.
  `source` remains populated for backward compatibility with every existing reader
  (the weekly digest's canary-excluding count, the newsletter send path, historical
  rows) and now carries the highest-confidence signal available, precedence
  UTM > free-text > referrer host > "subscribe_page". Existing rows are untouched.

Retention (#3044, supersedes #1350's 548-day window): unsubscribe ANONYMIZES the row
  in the same write — status=unsubscribed + unsubbed_at, plaintext `email` redacted to
  `[redacted]`, `ip_hash` dropped, `anonymized_at` stamped. The sk (the sha256 hash)
  is KEPT deliberately: it is the suppression record that prevents re-mailing and
  keeps the subscriber count honest, and it is one-way. The weekly
  `subscriber_retention_sweep` (delete_user_data_lambda) remains as the backstop for
  rows unsubscribed under the old policy or where this inline write failed — see the
  "Subscriber emails" row in docs/DATA_GOVERNANCE.md. A single subscriber can be
  hard-deleted on request (right-to-be-forgotten, including the hash) via
  `delete_user_data_lambda`'s `{"subscriber_email": "...", "confirm": "DELETE"}`
  event shape.

Unsubscribe auth (#3044, DIL-013): the link is tokenized — `?action=unsubscribe&t=`
  carries a signed short-lived token (common/unsubscribe_token.py, HMAC over the
  email HASH + expiry with the life-platform/subscriber-token-secret key). No sender
  puts a plaintext email in a URL anymore, and a GET without a valid token cannot
  mutate subscription state. Pre-token `email=` links already sitting in inboxes are
  honored (logged) until LEGACY_EMAIL_PARAM_SUNSET (2026-09-22), then rejected.
  Deliberately still a one-click GET: the token closes forgery, the redirect flow
  stays CAN-SPAM one-click, and a scanner prefetch can only enact the subscriber's
  own emailed link (same exposure as before, now scoped to the link holder).

Routes (via API Gateway query param ?action=):
  POST ?action=subscribe   — create pending record, send confirmation email
  GET  ?action=confirm     — confirm email, send welcome
  GET  ?action=unsubscribe — anonymize-at-unsubscribe (signed token `t=`; legacy
                             `email=` accepted until 2026-09-22)

Confirmation token: 32-byte random hex, stored in DDB, expires 48h.
Welcome email: Ava directive — warm, specific, on-brand.

v1.0.0 — 2026-03-16 (BS-03)
v1.1.0 — 2026-07-08 (#885): SEC-04 origin-header guard — 403 direct Function-URL
         requests when SITE_API_ORIGIN_SECRET is configured (CloudFront injects
         the X-AMJ-Origin header on the SubscriberLambdaOrigin origin).

Dry-run posture (#2291): this module is EVENT-driven (a reader's HTTP request via
the CloudFront /api/subscribe* Function URL), never scheduled, so it is exempt
from #2222's DEFAULT dry-run suppression — the declared `SES_EXEMPT_EVENT_DRIVEN`
marker below is what the guard test derives that exemption from, and it also
asserts the function has no EventBridge schedule= in cdk/stacks/. An EXPLICIT
`{"dry_run": true}` at the TOP LEVEL of the invoke event (an operator console
replay — a real HTTP request cannot place keys there: CloudFront/Function URL
events carry the client's data only under body/queryStringParameters/headers)
is still honored: sends route through common.send_guard.guarded_send_email and
the subscriber-record writes are suppressed.
"""

import hmac as _hmac
import json
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone

import boto3

# #885: the SAME SITE_API_ORIGIN_SECRET constant site_api_lambda / site_api_ai_lambda
# enforce (SEC-04 / #815) — imported, not a second os.environ.get, so the env-var name
# can never drift between the three guarded Function URLs (the convention
# tests/test_function_url_origin_header_validation.py pins). Empty string when the
# env var is unset → guard disabled (fail-open), so Lambda code deployed before the
# CloudFront header / env var can't break subscriptions. Always importable: every
# deploy path ships the full-tree bundle (#781), so web/site_api_common.py is
# guaranteed present alongside this module.
from common.client_ip import extract_client_ip, salted_ip_hash  # #1221 / #3620 (security ROW4)
from common.constants import EXPERIMENT_START_DATE  # #5939 — the welcome email's day counter
from common.email_identity import TRANSACTIONAL_SENDER  # #3568 — ONE sending vocabulary, gated against the SES-verified set
from common.pacific_time import PACIFIC, pacific_day_n, pacific_today  # #2414 Pacific day boundary; #5939 the one day-index formula
from common.reader_email import FOOTER_TEXT, head_meta, preheader_html, simple_content  # #6151 — the ONE reader envelope
from common.send_guard import guarded_send_email, is_dry_run  # #2291 — explicit dry_run honored
from common.subscriber_cadence import (  # #3564/#3565 — copy RENDERED from the senders' crons + the source registry, never re-typed
    confirmation_cadence_phrase,
    promise_sentence,
    signal_weekday,
    weekday_name,
)
from common.unsubscribe_token import (  # #3044 — signed one-click unsubscribe
    UNSUB_TOKEN_PARAM,
    get_unsub_secret,
    legacy_email_param_accepted,
    subscriber_email_hash,
    unsub_url_or_fallback,
    verify_unsub_token,
)
from common.utm import (
    normalize as _utm_normalize,  # #1621 — shared with the outbound link tagger
    referrer_host as _referrer_host,
)
from content.subscriber_retention import REDACTED_EMAIL  # #3044 — ONE redaction literal, shared with the sweep

# #3565: the confirmation email said "real biometric data from 19 sources" — a hand-typed
# number, stale by three sources and matching nothing on the platform. The registry is what
# makes the claim true, and scripts/doc_facts_og.py already names it "the ONE source of truth
# for the reader-facing card count" (as distinct from PLATFORM_FACTS' curated public-catalogue
# `data_sources`, which is a different, hand-maintained surface with no recorded exclusion
# rule). The og-home card derives from exactly this; now so does the first email a subscriber
# ever receives, and scripts/check_doc_facts.py's #1260 scan set was widened to cover this file.
from ingestion.source_registry import SOURCE_REGISTRY  # #3565 — reader-facing source count, derived

from web.site_api_common import SITE_API_ORIGIN_SECRET

try:
    from common.platform_logger import get_logger

    logger = get_logger("email-subscriber")
except ImportError:
    logger = logging.getLogger("email-subscriber")
    logger.setLevel(logging.INFO)

# AWS_REGION is set automatically by Lambda to the function's deployment region.
# email-subscriber deploys to us-east-1 (web_stack.py) but DDB is in us-west-2.
# DYNAMODB_REGION env var overrides to ensure cross-region DDB access.
REGION = os.environ.get("AWS_REGION", "us-east-1")  # Lambda's own region
DYNAMODB_REGION = os.environ.get("DYNAMODB_REGION", "us-west-2")  # DDB table region
SES_REGION = os.environ.get("SES_REGION", "us-west-2")  # SES verified identity region
TABLE_NAME = os.environ.get("TABLE_NAME", "life-platform")
S3_BUCKET = os.environ.get("S3_BUCKET", "matthew-life-platform")
USER_ID = os.environ.get("USER_ID", "matthew")
SENDER = os.environ.get("EMAIL_SENDER", TRANSACTIONAL_SENDER)
SITE_URL = os.environ.get("SITE_URL", "https://averagejoematt.com")

SUBSCRIBERS_PK = f"USER#{USER_ID}#SOURCE#subscribers"

# #2291: DECLARED trigger-type exemption from the DEFAULT SES dry-run suppression.
# The exemption axis is TRIGGER TYPE, not recipient consent: this handler runs only
# in direct response to a reader's HTTP request (CloudFront /api/subscribe* →
# Function URL), so a stray operator invoke with an empty event returns 405 and
# mails nobody. tests/test_ses_send_guard_set_2222.py derives the exempt set from
# this marker and fails if this function ever grows an EventBridge schedule=.
SES_EXEMPT_EVENT_DRIVEN = "reader HTTP request via CloudFront /api/subscribe*; double-opt-in mail to the requester only, never scheduled"

# #1621: the utm_* keys accepted off the subscribe POST body. A subset of utm.UTM_KEYS —
# content/term are ad-level detail this platform has no use for and no reason to retain.
UTM_BODY_KEYS = ("utm_source", "utm_medium", "utm_campaign")

dynamodb = boto3.resource("dynamodb", region_name=DYNAMODB_REGION)  # us-west-2
table = dynamodb.Table(TABLE_NAME)
ses = boto3.client("sesv2", region_name=SES_REGION)  # us-west-2 (verified identity)


# ─────────────────────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────────────────────


def _email_hash(email: str) -> str:
    """SHA256 of lowercased email — used as SK and for dedup. Delegates to the ONE
    canonical hash in common.unsubscribe_token so mint and verify can never drift."""
    return subscriber_email_hash(email)


def _ip_hash(ip: str) -> "str | None":
    """Salted SHA256 of IP, or None when the salt is unavailable (#3620 security ROW4).

    Was `sha256(ip)[:16]` with no salt — a 2**32 keyspace over IPv4, exhaustible in
    minutes, sitting in a DDB record that PERSISTS until unsubscribe redacts it (the
    docstring's own "non-identifying" claim was false). The caller (`_handle_subscribe`)
    treats this as an OPTIONAL abuse-detection field, not a door to fail closed on: a
    missing salt omits `ip_hash` from the record rather than refusing the subscription
    — the field is write-only (nothing reads or enforces on it; see
    `lambdas/content/subscriber_retention.py`), so blocking growth's core funnel over it
    would trade a real feature for a diagnostic one no code consumes.
    """
    if not ip:
        return None
    return salted_ip_hash(ip, logger)


def _get_record(email_hash: str) -> dict | None:
    try:
        resp = table.get_item(Key={"pk": SUBSCRIBERS_PK, "sk": f"EMAIL#{email_hash}"})
        return resp.get("Item")
    except Exception as exc:
        logger.error("_get_record failed: %s", exc)
        return None


def _cors_headers():
    return {
        "Access-Control-Allow-Origin": SITE_URL,
        "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type",
    }


def _json_response(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {**_cors_headers(), "Content-Type": "application/json"},
        "body": json.dumps(body),
    }


def _redirect(url: str) -> dict:
    return {
        "statusCode": 302,
        "headers": {"Location": url, **_cors_headers()},
        "body": "",
    }


# ─────────────────────────────────────────────────────────────────────────────
# RATE LIMIT (replaces WAF SubscribeRateLimit: 60 req / 5min / IP)
# ─────────────────────────────────────────────────────────────────────────────

_RATE_LIMIT_MAX = 60
_RATE_LIMIT_WINDOW_SEC = 300
_RATE_LIMIT_PK = "SUBSCRIBE#rate_limit"
_LIMITER_UNAVAILABLE_RETRY_AFTER_SEC = 60


class _SubscribeLimiterUnavailable(Exception):
    """The per-IP subscribe limiter could not count this request (#6353)."""


def _check_subscribe_rate_limit(source_ip: str) -> tuple[bool, int]:
    """Per-IP rate-limit via DDB atomic counter on a 5-min time bucket.

    Mirrors the WAF rule it replaces (60 requests / 5min window / source IP).

    #6353: FAILS CLOSED. This door writes a subscriber row and sends mail to an
    address the caller chose, so a request the limiter could not count is refused
    (`_SubscribeLimiterUnavailable` -> the handler's 503), never admitted. It used
    to admit on any counter error and on a missing salt, which made the per-IP
    budget a control that switched itself off exactly when DynamoDB or Secrets
    Manager was degraded. The cost, stated: a signup attempted during such an
    outage gets a 503 and has to be retried; the write and the send it would
    have needed were at risk in the same outage anyway.

    Returns (allowed, count_in_window); raises _SubscribeLimiterUnavailable when
    the request could not be counted.
    """
    if not source_ip or source_ip == "unknown":
        # Not reachable from lambda_handler: extract_client_ip never returns an empty
        # identity (an absent trusted header collapses into ONE shared bucket, #1221).
        return True, 0

    # #3620 (security ROW4): never an unsalted digest. #6353: and never an uncounted
    # request either: without the salt there is no bucket key, so there is no limit.
    ip_hash = salted_ip_hash(source_ip, logger)
    if ip_hash is None:
        raise _SubscribeLimiterUnavailable("ip-hash salt unavailable")
    now_epoch = int(datetime.now(timezone.utc).timestamp())
    bucket = now_epoch // _RATE_LIMIT_WINDOW_SEC
    sk = f"IP#{ip_hash}#BUCKET#{bucket}"
    # TTL one hour past bucket end — long enough for DDB cleanup, short enough
    # to not waste storage. #951: the table's TTL is configured on attribute
    # `ttl` (mirrors rate_limiter.py, whose RATE# buckets ARE reaped) — this
    # wrote `expires_at` for months, so SUBSCRIBE#rate_limit rows accumulated
    # forever. deploy/fix_prologue_cycle_and_subscribe_ttl.py backfills the
    # stranded rows.
    ttl = (bucket * _RATE_LIMIT_WINDOW_SEC) + 3600

    try:
        result = table.update_item(
            Key={"pk": _RATE_LIMIT_PK, "sk": sk},
            UpdateExpression="ADD req_count :one SET #t = if_not_exists(#t, :ttl)",
            ExpressionAttributeNames={"#t": "ttl"},
            ExpressionAttributeValues={":one": 1, ":ttl": ttl},
            ReturnValues="UPDATED_NEW",
        )
        count = int(result.get("Attributes", {}).get("req_count", 1))
    except Exception as e:
        raise _SubscribeLimiterUnavailable(f"{type(e).__name__}: {e}") from e

    return (count <= _RATE_LIMIT_MAX), count


# ─────────────────────────────────────────────────────────────────────────────
# SUBSCRIBE
# ─────────────────────────────────────────────────────────────────────────────

_BLOCKED_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "test.com",
    "test.org",
    "localhost",
    "invalid",
    "mailinator.com",
    "guerrillamail.com",
    "tempmail.com",
    "throwaway.email",
    "yopmail.com",
    "sharklasers.com",
    "guerrillamailblock.com",
    "grr.la",
    "dispostable.com",
}


def build_attribution(source: str = "", referrer: str = "", utm: dict | None = None) -> dict:
    """Resolve the three attribution signals into the attributes stored on the row.

    Returns a dict of ONLY the non-empty attributes to merge into the DDB item, plus
    the resolved `source` under the "source" key.

    Precedence for the backward-compatible `source` field is
    UTM > free-text > referrer host > "subscribe_page" — measured beats self-reported
    beats weak-measured beats nothing. The separate attr_* fields are always kept
    alongside so the collapse is never lossy.

    CANARY IS A HARD SHORT-CIRCUIT. The canary (`lambdas/operational/canary_lambda.py`)
    POSTs a synthetic subscriber every 4h with source='canary'; every count in the
    platform excludes it by `source <> 'canary'`. If a canary row ever picked up a UTM
    or referrer, `source` would resolve to that instead and the synthetic subscriber
    would silently enter the attribution numerator — corrupting the exact metric this
    story exists to produce. So canary short-circuits: source stays 'canary' and NO
    attribution attributes are written at all.
    """
    if source.strip() == "canary":
        return {"source": "canary"}

    utm = utm or {}
    attrs: dict = {}
    utm_source = _utm_normalize(utm.get("utm_source"))
    utm_medium = _utm_normalize(utm.get("utm_medium"))
    utm_campaign = _utm_normalize(utm.get("utm_campaign"))
    self_reported = source.strip()[:200]
    ref_host = _referrer_host(referrer)

    if utm_source:
        attrs["attr_utm_source"] = utm_source
    if utm_medium:
        attrs["attr_utm_medium"] = utm_medium
    if utm_campaign:
        attrs["attr_utm_campaign"] = utm_campaign
    if self_reported:
        attrs["attr_self_reported"] = self_reported
    if ref_host:
        attrs["attr_referrer_host"] = ref_host

    # The free-text field defaults to the literal 'subscribe-page' whenever the visitor
    # leaves it blank (the form sends `src || 'subscribe-page'`), so it is a real answer
    # only when it differs from that placeholder. Treating the placeholder as a
    # self-report is what made the old referrer fallback dead code.
    self_signal = self_reported if self_reported and self_reported != "subscribe-page" else ""
    attrs["source"] = utm_source or self_signal or ref_host or (self_reported or "subscribe_page")
    return attrs


def handle_subscribe(
    email: str, source_ip: str = "", referrer: str = "", source: str = "", utm: dict | None = None, dry_run: bool = False
) -> dict:
    """Create/update pending record and send confirmation email.

    source='canary' skips the confirmation email (the canary POSTs a synthetic
    subscriber every 4h to verify the flow; we don't want SES to send a real
    email to canary+<ts>@mattsusername.com which then bounces and floods inbox).

    `utm` is the measured attribution captured site-wide on landing (#1621) — see
    `build_attribution`. It is optional: a client that doesn't send it (an older
    cached page) still subscribes normally, just with weaker attribution.
    """
    email = email.strip().lower()
    if not email or "@" not in email or len(email) > 254:
        return _json_response(400, {"error": "Invalid email address."})

    # Block fake/disposable domains to prevent SES bounces
    domain = email.rsplit("@", 1)[-1]
    if domain in _BLOCKED_DOMAINS:
        logger.info("subscribe: blocked disposable domain %s", domain)
        # Return success silently — don't reveal we blocked it
        return _json_response(200, {"status": "pending_confirmation", "message": "Check your inbox."})

    is_canary = source == "canary"

    email_hash = _email_hash(email)
    now_iso = datetime.now(timezone.utc).isoformat()

    # Check existing record
    existing = _get_record(email_hash)
    if existing:
        status = existing.get("status", "")
        if status == "confirmed":
            # Already subscribed — return success silently (don't leak status)
            logger.info("subscribe: already confirmed %s", email_hash[:8])
            return _json_response(200, {"status": "pending_confirmation", "message": "Check your inbox."})
        if status == "unsubscribed":
            # Allow re-subscribe — reset to pending
            logger.info("subscribe: resubscribe from unsubscribed %s", email_hash[:8])

    # Generate confirmation token
    token = secrets.token_hex(32)
    token_exp = (datetime.now(timezone.utc) + timedelta(hours=48)).isoformat()
    confirm_url = f"{SITE_URL}/api/subscribe?action=confirm&token={token}&h={email_hash[:16]}"

    # Write DDB record. `attribution` carries the resolved `source` plus the separate
    # attr_* signals (#1621) — see build_attribution for the precedence and the canary
    # short-circuit. Spread AFTER the literal fields so `source` resolves to the
    # attributed value rather than the old collapsed expression.
    attribution = build_attribution(source=source, referrer=referrer, utm=utm)
    item = {
        "pk": SUBSCRIBERS_PK,
        "sk": f"EMAIL#{email_hash}",
        "email": email,
        "email_hash": email_hash,
        "status": "pending_confirmation",
        "created_at": now_iso,
        "confirm_token": token,
        "token_expires": token_exp,
        "updated_at": now_iso,
        **attribution,
    }
    # #3620 (security ROW4): `ip_hash` is fail-closed on the SALT, not on the
    # subscribe flow — a missing/unavailable salt omits the field (no unsalted
    # digest ever gets written) rather than refusing the subscription. See
    # `_ip_hash`'s docstring for why this field is safe to drop rather than block on.
    _iph = _ip_hash(source_ip)
    if _iph is not None:
        item["ip_hash"] = _iph
    if existing:
        # Preserve original created_at and confirmed_at if resubscribing
        item["created_at"] = existing.get("created_at", now_iso)
    if dry_run:
        # #2291: an explicit dry run writes nothing — no pending record, no token.
        logger.info("subscribe: dry run — subscriber write suppressed for %s", email_hash[:8])
    else:
        try:
            table.put_item(Item=item)
        except Exception as exc:
            logger.error("subscribe: DDB write failed: %s", exc)
            return _json_response(500, {"error": "Database error. Please try again."})

    # Send confirmation email (Ava: warm, specific, on-brand)
    # Skipped for canary synthetic subscribers — see handle_subscribe docstring.
    if is_canary:
        logger.info("subscribe: canary synthetic — skipping confirmation email for %s", email_hash[:8])
    else:
        if _send_confirmation_email(email, confirm_url, dry_run=dry_run):
            logger.info("subscribe: pending confirmation sent to %s", email_hash[:8])
        elif dry_run:
            logger.info("subscribe: DRY-RUN pending confirmation not sent to %s", email_hash[:8])
        else:
            logger.error("subscribe: pending confirmation NOT sent to %s (send failed)", email_hash[:8])
    body = {"status": "pending_confirmation", "message": "Check your inbox."}
    if dry_run:
        body["dry_run"] = True
    return _json_response(200, body)


def _confirmation_email_content(confirm_url: str) -> tuple[str, str]:
    """Build the confirmation email (subject, HTML). Factored out of the sender
    (the `_welcome_email_content` idiom) so the copy — and specifically the two
    figures it states, the cadence and the source count — can be asserted offline
    against their derivations without hitting SES (#3564/#3565).

    Ava Moreau directive: warm, specific, on-brand. Not 'please confirm your email'.
    """
    subject = f"One click to confirm — then the actual numbers {confirmation_cadence_phrase()}"
    html = f"""<!DOCTYPE html>
<html>
<head>{head_meta()}</head>
<body style="margin:0;padding:0;background:#0D1117;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
{preheader_html("One click confirms your subscription. The link expires in 48 hours.")}
<div style="max-width:520px;margin:40px auto;padding:40px 32px;background:#161b22;border-radius:8px;border:1px solid rgba(230,237,243,0.08);">

  <p style="font-family:'JetBrains Mono',monospace;font-size:11px;letter-spacing:3px;text-transform:uppercase;color:#F0B429;margin:0 0 24px;">The Weekly Signal</p>

  <h1 style="font-size:22px;font-weight:600;color:#E6EDF3;line-height:1.3;margin:0 0 16px;">
    You're almost in.
  </h1>

  <p style="font-size:15px;color:#8b949e;line-height:1.65;margin:0 0 32px;">
    One click to confirm. Then the actual numbers &mdash; live biometrics from
    {len(SOURCE_REGISTRY)} data sources, habit performance, what worked, what didn't.
    No filtered highlight reel.
  </p>

  <p style="font-size:14px;color:#8b949e;line-height:1.65;margin:0 0 32px;">
    {promise_sentence()}
  </p>

  <a href="{confirm_url}"
     style="display:inline-block;background:#F0B429;color:#0D1117;font-size:15px;font-weight:600;
            padding:14px 28px;border-radius:8px;text-decoration:none;">
    Confirm my subscription &rarr;
  </a>

  <p style="font-size:12px;color:{FOOTER_TEXT};margin:28px 0 0;line-height:1.6;">
    This link expires in 48 hours. If you didn't request this, you can safely ignore it.
  </p>

</div>
</body>
</html>"""
    return subject, html


def _send_confirmation_email(email: str, confirm_url: str, dry_run: bool = False) -> bool:
    """True only when the send call returned; a failure (or a dry run) is False (#6152)."""
    subject, html = _confirmation_email_content(confirm_url)
    unsub_url = unsub_url_or_fallback(email, SITE_URL)  # #6173: safe now that unsubscribe voids the confirm token
    try:
        guarded_send_email(
            ses,
            dry_run,
            FromEmailAddress=SENDER,
            Destination={"ToAddresses": [email]},
            # #6151: a text part derived from the HTML. #6173: it now carries List-Unsubscribe too — unsubscribing a
            # PENDING row removes its confirm_token, and handle_confirm confirms only a pending row, so a late confirm
            # click can no longer confirm an address that was already redacted.
            Content=simple_content(subject, html=html, unsub_url=unsub_url),
        )
        logger.info("DRY-RUN confirmation email not sent" if dry_run else "confirmation email sent")
        return not dry_run
    except Exception as exc:
        logger.error("_send_confirmation_email failed: %s", exc)
        return False


# ─────────────────────────────────────────────────────────────────────────────
# CONFIRM
# ─────────────────────────────────────────────────────────────────────────────


def handle_confirm(token: str, email_hash_prefix: str, dry_run: bool = False) -> dict:
    """Validate token, confirm subscription, send welcome email.

    #2291: an explicit dry run suppresses the status flip and the welcome email."""
    if not token or len(token) != 64:
        return _redirect(f"{SITE_URL}/subscribe/confirm/?error=invalid_token")

    # Find record by scanning for matching token (DDB has no GSI — acceptable
    # given low subscriber volume at launch; add GSI if >10K subs)
    # For now: email_hash_prefix (first 16 chars) narrows search
    try:
        resp = table.query(
            KeyConditionExpression="pk = :pk",
            FilterExpression="confirm_token = :t",
            ExpressionAttributeValues={
                ":pk": SUBSCRIBERS_PK,
                ":t": token,
            },
        )
        items = resp.get("Items", [])
    except Exception as exc:
        logger.error("confirm: DDB query failed: %s", exc)
        return _redirect(f"{SITE_URL}/subscribe/confirm/?error=server_error")

    if not items:
        logger.warning("confirm: no record for token %s", token[:8])
        return _redirect(f"{SITE_URL}/subscribe/confirm/?error=invalid_token")

    record = items[0]
    email = record.get("email", "")

    # Check expiry
    expires = record.get("token_expires", "")
    if expires and datetime.now(timezone.utc).isoformat() > expires:
        logger.warning("confirm: expired token for %s", record.get("email_hash", "")[:8])
        return _redirect(f"{SITE_URL}/subscribe/confirm/?error=token_expired")

    # Already confirmed
    if record.get("status") == "confirmed":
        return _redirect(f"{SITE_URL}/subscribe/confirm/?confirmed=already")

    # #6173: only a PENDING row can be confirmed. An unsubscribed row (including one unsubscribed before
    # unsubscribe began removing the token) answers "invalid link" and confirms nothing; re-subscribing issues a
    # fresh pending row and a new token.
    if record.get("status") != "pending_confirmation":
        logger.warning("confirm: token for a non-pending row (%s) refused", record.get("status"))
        return _redirect(f"{SITE_URL}/subscribe/confirm/?error=invalid_token")

    # Confirm
    now_iso = datetime.now(timezone.utc).isoformat()
    if dry_run:
        # #2291: dry run — report what would happen, flip nothing, mail nobody.
        logger.info("confirm: dry run — status flip suppressed for %s", record.get("email_hash", "")[:8])
    else:
        try:
            table.update_item(
                Key={"pk": SUBSCRIBERS_PK, "sk": record["sk"]},
                UpdateExpression="SET #s = :s, confirmed_at = :c, updated_at = :u REMOVE confirm_token, token_expires",
                # #6173: the flip happens only if the row is still pending on this token — an unsubscribe that lands
                # between the read above and this write wins.
                ConditionExpression="#s = :p AND confirm_token = :t",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":s": "confirmed", ":c": now_iso, ":u": now_iso, ":p": "pending_confirmation", ":t": token},
            )
        except Exception as exc:
            if getattr(exc, "response", {}).get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                logger.warning("confirm: row left pending before the flip (%s) — nothing confirmed", record.get("email_hash", "")[:8])
                return _redirect(f"{SITE_URL}/subscribe/confirm/?error=invalid_token")
            logger.error("confirm: DDB update failed: %s", exc)
            return _redirect(f"{SITE_URL}/subscribe/confirm/?error=server_error")

    logger.info("confirmed subscriber: %s", record.get("email_hash", "")[:8])
    _send_welcome_email(email, dry_run=dry_run)
    return _redirect(f"{SITE_URL}/subscribe/confirm/?confirmed=true")


# #5939 (r2:cpo-3): the "brand new" paragraph is true for the first two weeks only. A Day-69
# subscriber was told "the data is just starting to accumulate"; past this day the email says
# which day it is instead, from the experiment constants.
WELCOME_BRAND_NEW_MAX_DAY = 14

# #5939: the v9 doors (www/src/pages — `/`, `/story/`, `/data/`, `/system/`). The welcome email
# used to send a new reader to the legacy `/cockpit/` (placeholders until its JS ran) and
# `/story/chronicle/`. Never a `/legacy` link.
WELCOME_DOORS = (
    ("Today, on the front page (rebuilt every morning)", "/"),
    ("The story, chapter by chapter from the first one", "/story/"),
    ("The evidence (every number, every source)", "/data/"),
    ("How it works, and how the coaches' calls are graded", "/system/"),
)


def _welcome_day_paragraph(day: int) -> str:
    """The where-we-are paragraph, by experiment day (Pacific frame, Day 1 = genesis)."""
    if day <= WELCOME_BRAND_NEW_MAX_DAY:
        return (
            "Right now, the site is brand new and the data is just starting to accumulate. That's on purpose — I wanted you to be "
            "able to see the whole journey from the beginning, not just the polished version."
        )
    return (
        f"You're joining on day {day} of the experiment. Every day so far is on the site, from day 1 — the good weeks and the "
        "bad ones, not just the polished version."
    )


def _welcome_email_content(email: str, on_date: str | None = None) -> tuple[str, str]:
    """Build the welcome email (subject, plaintext body). Factored out of the
    sender so the copy + links can be verified offline without hitting SES.

    #5939: day-aware — the day comes from EXPERIMENT_START_DATE through
    `pacific_day_n` (``on_date`` defaults to the Pacific today), and the links are
    the v9 doors in WELCOME_DOORS, not the legacy cockpit/chronicle pages."""
    subject = "You're in. Here's what you just signed up for."
    unsub_url = unsub_url_or_fallback(email, SITE_URL)  # #3044 — signed token, never plaintext email
    day = pacific_day_n(EXPERIMENT_START_DATE, on_date or pacific_today())
    doors = "\n".join(f"-> {label}: {SITE_URL}{path}" for label, path in WELCOME_DOORS)
    body_text = f"""Hey —

You just subscribed to The Measured Life. Here is exactly what that means. {promise_sentence()}

Each one is a dispatch from the experiment: what the data showed, what I tried, what surprised me, and what I'm thinking about next.

This is a real experiment with real data. Not a highlight reel. The weeks the numbers go the wrong direction are in there too.

{_welcome_day_paragraph(day)}

A few things worth looking at while you're here:

{doors}

See you {weekday_name(signal_weekday())}.

— Matt

averagejoematt.com
Unsubscribe: {unsub_url}"""
    return subject, body_text


def _send_welcome_email(email: str, dry_run: bool = False) -> None:
    """Welcome email — direct dispatch from Matthew. Sets honest expectations
    and gives the subscriber one concrete thing to do right now."""
    subject, body_text = _welcome_email_content(email)
    unsub_url = unsub_url_or_fallback(email, SITE_URL)  # #6151: the List-Unsubscribe header (the body carries its own)

    try:
        guarded_send_email(
            ses,
            dry_run,
            FromEmailAddress=SENDER,
            Destination={"ToAddresses": [email]},
            # #6151: still text-only (its first line is its preview); gains List-Unsubscribe
            Content=simple_content(subject, text=body_text, unsub_url=unsub_url),
        )
        logger.info("DRY-RUN welcome email not sent" if dry_run else "welcome email sent")
    except Exception as exc:
        logger.error("_send_welcome_email failed: %s", exc)


# ─────────────────────────────────────────────────────────────────────────────
# UNSUBSCRIBE
# ─────────────────────────────────────────────────────────────────────────────


def handle_unsubscribe(email_hash: str, dry_run: bool = False) -> dict:
    """Anonymize-at-unsubscribe (#3044): ONE write flips status AND scrubs the PII —
    plaintext `email` -> `[redacted]`, `ip_hash` dropped, `anonymized_at` stamped.
    The sk (sha256 hash), status and timestamps are kept: that is the suppression
    contract that prevents re-mailing and keeps the subscriber count honest
    (docs/DATA_GOVERNANCE.md "Subscriber emails" row). Takes the HASH, not the
    address — the verified token never contained the address to begin with."""
    now_iso = datetime.now(timezone.utc).isoformat()

    existing = _get_record(email_hash)
    if not existing:
        # Not found — return success silently (don't leak subscription status)
        return _redirect(f"{SITE_URL}/subscribe/confirm/?unsubscribed=true")

    if existing.get("status") == "unsubscribed" and existing.get("anonymized_at"):
        return _redirect(f"{SITE_URL}/subscribe/confirm/?unsubscribed=already")

    if dry_run:
        # #2291: explicit operator dry run — report, write nothing.
        logger.info("unsubscribe: dry run — anonymize suppressed for %s", email_hash[:8])
        return _redirect(f"{SITE_URL}/subscribe/confirm/?unsubscribed=true")

    try:
        table.update_item(
            Key={"pk": SUBSCRIBERS_PK, "sk": f"EMAIL#{email_hash}"},
            # #6173: REMOVE the confirm token too, so a pending requester who unsubscribes has left for good.
            UpdateExpression=(
                "SET #s = :s, unsubbed_at = :u, updated_at = :u, email = :r, anonymized_at = :u "
                "REMOVE ip_hash, confirm_token, token_expires"
            ),
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":s": "unsubscribed", ":u": now_iso, ":r": REDACTED_EMAIL},
        )
    except Exception as exc:
        logger.error("unsubscribe: DDB update failed: %s", exc)
        return _redirect(f"{SITE_URL}/subscribe/confirm/?error=server_error")

    logger.info("unsubscribed+anonymized: %s", email_hash[:8])
    return _redirect(f"{SITE_URL}/subscribe/confirm/?unsubscribed=true")


# ─────────────────────────────────────────────────────────────────────────────
# HANDLER
# ─────────────────────────────────────────────────────────────────────────────


def lambda_handler(event, context):
    try:
        method = event.get("requestContext", {}).get("http", {}).get("method", "GET").upper()
        params = event.get("queryStringParameters") or {}
        action = params.get("action", "").lower()

        # CORS preflight
        if method == "OPTIONS":
            return {"statusCode": 204, "headers": _cors_headers(), "body": ""}

        # #885: SEC-04 origin-header guard (mirrors site_api_lambda / site_api_ai_lambda).
        # CloudFront injects X-AMJ-Origin on the SubscriberLambdaOrigin origin
        # (web_stack.py); requests that bypass CloudFront and hit the Function URL
        # directly lack it and are rejected. Fail-open when the secret is unset.
        if SITE_API_ORIGIN_SECRET:
            req_headers = event.get("headers") or {}
            incoming = req_headers.get("x-amj-origin") or req_headers.get("X-AMJ-Origin") or ""
            if not _hmac.compare_digest(incoming, SITE_API_ORIGIN_SECRET):
                return _json_response(403, {"error": "Forbidden"})

        # #1221: key the per-IP subscribe rate limit off the CloudFront edge-appended
        # (last) X-Forwarded-For hop, not the client-controllable leftmost entry — via
        # the ONE shared helper so this can never drift from the site-api handlers.
        source_ip = extract_client_ip(event)

        # #2291: explicit operator dry run. Only a console/CLI invoke can set
        # top-level event keys — a real HTTP request's data arrives under
        # body/queryStringParameters/headers, which is_dry_run never consults —
        # so real traffic can never trip this.
        dry_run = is_dry_run(event)

        if action == "confirm":
            token = params.get("token", "")
            email_hash_pfx = params.get("h", "")
            return handle_confirm(token, email_hash_pfx, dry_run=dry_run)

        if action == "unsubscribe":
            # #3044: signed-token path — the ONLY durable way in. The token carries the
            # email HASH; a GET without a valid token cannot mutate subscription state.
            token = params.get(UNSUB_TOKEN_PARAM, "")
            if token:
                try:
                    secret = get_unsub_secret()
                except RuntimeError as exc:
                    logger.error("unsubscribe: signing secret unavailable: %s", exc)
                    return _redirect(f"{SITE_URL}/subscribe/confirm/?error=server_error")
                email_hash = verify_unsub_token(token, secret)
                if email_hash is None:
                    logger.warning("unsubscribe: invalid/expired token rejected")
                    return _redirect(f"{SITE_URL}/subscribe/confirm/?error=invalid_token")
                return handle_unsubscribe(email_hash, dry_run=dry_run)
            # Legacy plaintext-email links (pre-#3044 emails still in inboxes) — honored
            # until the dated sunset, logged each time, then rejected with no deploy.
            email = params.get("email", "")
            if email and legacy_email_param_accepted(datetime.now(PACIFIC).date()):
                logger.warning("unsubscribe: legacy plaintext-email link honored (sunset 2026-09-22)")
                return handle_unsubscribe(_email_hash(email), dry_run=dry_run)
            return _redirect(f"{SITE_URL}/subscribe/confirm/?error=invalid_token")

        # Default: subscribe (POST body)
        if method == "POST":
            # Replaces WAF SubscribeRateLimit: 60 requests / 5min / IP.
            try:
                allowed, count = _check_subscribe_rate_limit(source_ip)
            except _SubscribeLimiterUnavailable as exc:
                # #6353: refuse BEFORE the body is parsed. No subscriber write, no send.
                logger.error(f"Subscribe rate-limit check failed (fail-closed, request refused): {exc}")
                resp = _json_response(503, {"error": "Signups are briefly unavailable. Try again in a minute."})
                resp["headers"]["Retry-After"] = str(_LIMITER_UNAVAILABLE_RETRY_AFTER_SEC)
                return resp
            if not allowed:
                logger.info(f"Subscribe rate-limit hit ip={source_ip[:8]}... count={count}")
                return _json_response(429, {"error": "Too many requests. Try again in a few minutes."})
            try:
                body = json.loads(event.get("body") or "{}")
                email = body.get("email", "").strip()
                source = body.get("source", "").strip()
                # #1621: measured attribution, captured site-wide on landing. Read
                # permissively — these are optional extra fields, so a client that
                # omits them (or an old cached page) still subscribes normally.
                utm = {k: body.get(k) for k in UTM_BODY_KEYS if isinstance(body.get(k), str)}
            except Exception:
                return _json_response(400, {"error": "Invalid request body."})
            referrer = (event.get("headers") or {}).get("referer", "")
            return handle_subscribe(email, source_ip=source_ip, referrer=referrer, source=source, utm=utm, dry_run=dry_run)

        return _json_response(405, {"error": "Method not allowed."})
    except Exception as e:
        logger.error(f"Handler failed: {e}")
        raise
