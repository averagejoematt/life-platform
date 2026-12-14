"""
Chronicle Approve Lambda — v1.0.0 (FEAT-12)
Handles Matthew's one-click approve / request-changes decisions for Chronicle drafts.

Invoked via Lambda Function URL (HTTPS GET):
  ?date=YYYY-MM-DD&token=<hex32>&action=approve|request_changes

On approve:
  1. Validates token against DynamoDB draft record
  2. Writes pre-built journal post + posts.json to S3 (generated/journal/)
  3. Creates CloudFront invalidation for affected paths
  4. Updates DynamoDB status: draft → published
  5. Invokes chronicle-email-sender to deliver to subscribers
  6. Returns HTML confirmation page
  Steps 2-5 (and recap, ledger, recall, Elena, Panel) are `publish_side_effects` — the ONE owner
  every publish path calls, the season promote included (#4593).

On request_changes:
  1. Validates token
  2. Updates DynamoDB status: draft → changes_requested
  3. Returns HTML confirmation page (no email sent; Matthew regenerates manually)

Security:
  - Token is a 32-byte (64-char hex) secret generated at draft creation time.
  - Each draft has a unique token stored in DynamoDB and included only in the
    preview email sent to RECIPIENT. Not guessable, not reusable.
  - Function URL has AuthType=NONE (token provides application-layer auth).
  - DynamoDB status check prevents double-approvals.
"""

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any

import boto3
from common.journal_silence import public_body  # #5131: the one public-surface guard
from experiment.phase_filter import singleton_visible  # #3485: writers honour the wipe's tombstone too

try:
    from common.platform_logger import get_logger

    logger = get_logger("chronicle-approve")
except ImportError:
    logger = logging.getLogger("chronicle-approve")
    logger.setLevel(logging.INFO)

REGION = os.environ.get("AWS_REGION", "us-west-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "life-platform")
S3_BUCKET = os.environ["S3_BUCKET"]
USER_ID = os.environ.get("USER_ID", "matthew")
CF_DIST_ID = os.environ.get("CF_DIST_ID", "E3S424OXQZ8NBE")
CHRONICLE_EMAIL_SENDER_ARN = os.environ.get("CHRONICLE_EMAIL_SENDER_ARN", "")
# #537: Elena's post-publish state extraction (name, not ARN — same account/region).
ELENA_STATE_UPDATER_NAME = os.environ.get("ELENA_STATE_UPDATER_NAME", "elena-state-updater")
# #734: the weekly Panel podcast is EVENT-DRIVEN — a published chronicle is the
# "this week earned an episode" trigger (the old standing Friday cron was retired).
COACH_PANEL_PODCAST_NAME = os.environ.get("COACH_PANEL_PODCAST_NAME", "coach-panel-podcast")

CHRONICLE_PK = f"USER#{USER_ID}#SOURCE#chronicle"
# #4694: the literal the stale-draft sweep logs when it refuses an unaudited draft — equal to
# content.autopublish_audit.HELD_TOKEN, and the MetricFilter behind the `chronicle-autopublish-held` alarm.
HELD_TOKEN = "CHRONICLE-AUTOPUBLISH-HELD"  # noqa: S105 — a log token, not a credential
# #6178: equal to content.autopublish_audit.RETIRED_STATUS (pinned by tests/test_chronicle_week_states_6178.py).
RETIRED_STATUS = "retired"

dynamodb = boto3.resource("dynamodb", region_name=REGION)
table = dynamodb.Table(TABLE_NAME)
s3 = boto3.client("s3", region_name=REGION)
cf = boto3.client("cloudfront", region_name="us-east-1")  # CF is global, endpoint is us-east-1
lam = boto3.client("lambda", region_name=REGION)


# ─────────────────────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────────────────────


def _html_response(status_code: int, title: str, body: str) -> dict:
    """Return a Lambda Function URL response with a minimal HTML page."""
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{title}</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, sans-serif;
      background: #0f0f0f; color: #f5f5f5;
      display: flex; align-items: center; justify-content: center;
      min-height: 100vh; margin: 0; padding: 24px; box-sizing: border-box;
    }}
    .card {{
      background: #1a1a1a; border-radius: 12px; padding: 48px;
      max-width: 500px; width: 100%; text-align: center;
    }}
    .icon {{ font-size: 48px; margin-bottom: 16px; }}
    h1 {{ font-size: 24px; font-weight: 600; margin: 0 0 12px; color: #fff; }}
    p {{ color: #aaa; line-height: 1.6; margin: 0 0 24px; font-size: 15px; }}
    a {{ color: #f59e0b; text-decoration: none; font-size: 14px; }}
  </style>
</head>
<body>
  <div class="card">
    {body}
    <a href="https://averagejoematt.com/chronicle/">View the Chronicle →</a>
  </div>
</body>
</html>"""
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "text/html; charset=utf-8"},
        "body": html,
    }


def _get_draft(date_str: str) -> dict | None:
    """Read the draft installment from DynamoDB by date."""
    try:
        resp = table.get_item(Key={"pk": CHRONICLE_PK, "sk": f"DATE#{date_str}"})
        item = resp.get("Item")
        if not item:
            logger.warning(f"No installment found for date {date_str}")
            return None
        return item
    except Exception as exc:
        logger.error("DDB get_item failed: %s", exc)
        return None


def _publishable(item: dict) -> bool:
    """#3485: a chronicle row the reset has archived is NEVER publishable, by any path.

    The 2026-09-03 reset tombstoned cycle 15's unpublished Week-1 draft (`tombstone`,
    `tombstoned_at`, `phase=pilot`, `cycle=15`) but left `status=draft`, and on Day 0 of
    cycle 16 the 48h sweep — which selected by status alone — published it: the story
    door, Home's chronicle beat and RECAP#latest all narrated the previous cycle the day
    before this one began. Readers honour the wipe through `singleton_visible` (#946);
    this is the same predicate on the WRITE side, so the guard cannot drift from the
    reader's definition of "current".
    """
    if not item:
        return False
    if item.get("tombstone") or item.get("tombstoned_at"):
        return False
    return singleton_visible(item)


MANIFEST_KEY = "generated/journal/posts.json"


def _merge_manifest(staged_json: str, post_key: str, failures: list | None = None) -> str | None:
    """The reading list to write on publish: the LIVE manifest with this one post's entry added or replaced.

    The staged manifest is a draft-time snapshot of every row. Written whole, it put two held weeks' titles and excerpts
    on the public list, dropped any week published since the draft, and rewrote an older post's excerpt (Week 10,
    2026-11-14). The live manifest stays the record for every other post; the snapshot contributes only the entry
    whose URL is this post's. Returns None (and records why) when that can't be done safely — the list is then left
    as it was, never rebuilt from the snapshot."""

    def _refuse(why: str) -> str | None:
        logger.warning("posts.json not written: %s", why)
        if failures is not None:
            failures.append(f"posts.json not written: {why}")
        return None

    parts = (post_key or "").split("/")
    if len(parts) < 3 or parts[0] != "generated":
        return _refuse(f"no journal post key to identify this post ({post_key!r})")
    post_url = "/" + "/".join(parts[1:-1]) + "/"
    try:
        staged = json.loads(staged_json) if isinstance(staged_json, str) else staged_json
        entry = next(p for p in staged.get("posts") or [] if p.get("url") == post_url)
    except (ValueError, StopIteration, AttributeError):
        return _refuse(f"the staged manifest has no entry for {post_url}")
    try:
        live = json.loads(s3.get_object(Bucket=S3_BUCKET, Key=MANIFEST_KEY)["Body"].read()).get("posts") or []
    except Exception as exc:
        if (getattr(exc, "response", None) or {}).get("Error", {}).get("Code") not in ("NoSuchKey", "404"):
            return _refuse(f"the live manifest could not be read ({exc})")
        live = []  # the first post ever published
    posts = [entry] + [p for p in live if p.get("url") != post_url]
    posts.sort(key=lambda p: (str(p.get("date", "")), int(p.get("sequence") or 0)), reverse=True)
    return json.dumps({"posts": posts, "updated_at": datetime.now(timezone.utc).isoformat()}, indent=2)


def _publish_to_s3(item: dict, failures: list | None = None) -> list[str]:
    """Write pre-built HTML artifacts to S3. Returns list of invalidated CF paths.

    The share-kit write stays fail-soft (it never blocks an approval), but #4729: when ``failures`` is passed the
    reason is appended to it, so ``publish_side_effects`` can report ``failed`` instead of a green ``ran``."""
    if not _publishable(item):
        raise ValueError(
            f"#3485: refusing to publish {item.get('sk') or item.get('date')}: the row is tombstoned or "
            f"belongs to a non-current phase ({item.get('phase')!r}, cycle {item.get('cycle')!r})"
        )
    invalidation_paths = []

    # Journal post
    journal_post_key = item.get("draft_journal_post_key", "")
    journal_post_html = item.get("draft_journal_post_html", "")
    journal_posts_json = item.get("draft_journal_posts_json", "")

    if journal_post_key and journal_post_html:
        s3.put_object(
            Bucket=S3_BUCKET,
            Key=journal_post_key,
            Body=public_body(journal_post_html.encode("utf-8"), "text/html; charset=utf-8"),
            ContentType="text/html; charset=utf-8",
            CacheControl="max-age=300",
        )
        logger.info("S3: wrote %s", journal_post_key)
        # /generated/journal/posts/week-NN/index.html → /journal/posts/week-NN/*
        week_dir = "/".join(journal_post_key.split("/")[1:-1])  # strip "generated/" prefix and filename
        invalidation_paths.append(f"/{week_dir}/*")

    if journal_posts_json:
        merged = _merge_manifest(journal_posts_json, journal_post_key, failures)
        if merged is not None:
            s3.put_object(
                Bucket=S3_BUCKET,
                Key=MANIFEST_KEY,
                Body=public_body(merged.encode("utf-8"), "application/json"),
                ContentType="application/json",
                CacheControl="max-age=300",
            )
            logger.info("S3: wrote %s", MANIFEST_KEY)
            invalidation_paths.append("/journal/posts.json")

    # #405: the per-chronicle share kit → its stable generated location (served via
    # the already-routed /moments/* behavior). Built at draft time; written on publish
    # so it never goes live ahead of the post it links to. Fail-soft.
    share_kit_json = item.get("draft_share_kit_json", "")
    if share_kit_json:
        try:
            kit = json.loads(share_kit_json) if isinstance(share_kit_json, str) else share_kit_json
            slug = (str(kit.get("canonical_url", "")).rstrip("/").split("/") or ["post"])[-1] or "post"
            kit_key = f"generated/moments/share-kits/{slug}/kit.json"
            s3.put_object(
                Bucket=S3_BUCKET,
                Key=kit_key,
                Body=public_body(
                    (share_kit_json if isinstance(share_kit_json, str) else json.dumps(kit)).encode("utf-8"), "application/json"
                ),
                ContentType="application/json",
                CacheControl="max-age=300",
            )
            logger.info("S3: wrote %s", kit_key)
            invalidation_paths.append(f"/moments/share-kits/{slug}/kit.json")
        except Exception as exc:
            logger.warning("share kit write failed (non-fatal): %s", exc)
            if failures is not None:
                failures.append(f"share kit write failed: {exc}")

    return invalidation_paths


def _invalidate_cloudfront(paths: list[str]) -> None:
    """Create a CloudFront invalidation for the given paths."""
    if not paths or not CF_DIST_ID:
        return
    # Always include the chronicle page
    all_paths = list(set(paths + ["/chronicle/*", "/journal/*"]))
    try:
        cf.create_invalidation(
            DistributionId=CF_DIST_ID,
            InvalidationBatch={
                "Paths": {"Quantity": len(all_paths), "Items": all_paths},
                "CallerReference": f"chronicle-approve-{datetime.now(timezone.utc).isoformat()}",
            },
        )
        logger.info("CloudFront invalidation created for %d paths", len(all_paths))
    except Exception as exc:
        logger.warning("CloudFront invalidation failed (non-fatal): %s", exc)


def _mark_published(date_str: str) -> None:
    """Update DynamoDB status to published and clear the approval token."""
    try:
        table.update_item(
            Key={"pk": CHRONICLE_PK, "sk": f"DATE#{date_str}"},
            UpdateExpression=(
                "SET #s = :published, approved_at = :now "
                "REMOVE approval_token, "
                "draft_journal_post_html, draft_journal_posts_json, draft_email_html, draft_recap_json, "
                "draft_share_kit_json"
            ),
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":published": "published",
                ":now": datetime.now(timezone.utc).isoformat(),
            },
        )
        logger.info("DDB: installment %s marked as published", date_str)
    except Exception as exc:
        logger.error("DDB update failed: %s", exc)


def _commit_ledger(item: dict) -> None:
    """#4533: when a Story Desk week publishes, its season ledger (threads, bets, asks, arcs) becomes LEDGER#{date} —
    the memory the next week's desk reads. Written on publish only, never on draft. Fail-soft."""
    raw = item.get("desk_ledger_json")
    if not raw:
        return
    try:
        from content import story_ledger
        from experiment.phase_taxonomy import experiment_stamp_for

        led = json.loads(raw)
        row = story_ledger.ledger_row(CHRONICLE_PK, led, cycle=str(item.get("cycle") or "17"))
        row.update(experiment_stamp_for(row["pk"], row["sk"]))  # #3599: the class-gated write-time stamp
        table.put_item(Item=row)
        logger.info("[#4533] season ledger committed for %s", led.get("date"))
    except Exception as exc:  # noqa: BLE001 — never blocks publishing the installment
        logger.warning("[#4533] ledger commit failed for %s: %s", item.get("date"), exc)


def _commit_recap(item: dict) -> None:
    """Phase 3: commit the week's pre-built 'previously on' recap to RECAP#latest +
    RECAP#{date} when the week is actually published. The recap is grounded in
    published history, so it only goes live alongside the week it summarizes.
    Fail-soft — a recap commit failure never blocks publishing the installment."""
    raw = item.get("draft_recap_json")
    if not raw:
        return
    try:
        recap = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(recap, dict) or not recap.get("story_so_far"):
            return
        date_str = item.get("date") or str(item.get("sk", "")).replace("DATE#", "")
        base = dict(recap)
        base["pk"] = CHRONICLE_PK
        base["source"] = "chronicle_recap"
        base["status"] = "published"
        base["generated_at"] = datetime.now(timezone.utc).isoformat()
        # #3485: the recap is EXPERIMENT_SCOPED intelligence — it carries the ADR-077
        # provenance of the installment it summarizes (the installment's own write-time
        # phase/cycle stamp, #1233), so /api/recap's phase guard sees a stale recap by
        # itself instead of relying on `experiment_day > day_n` (which passes the moment
        # Day 1 arrives). Inherited, not re-read from SSM: a recap's cycle IS its
        # installment's cycle, and this role holds no experiment-cycle grant.
        # #3599/#6591: the class-gated write-time stamp is the floor (phase + cycle from the write's
        # date, via the CYCLE_GENESES registry — no SSM grant needed post-genesis); the installment's
        # own provenance, where it carries one, still wins, so an archived installment's recap stays
        # hidden exactly as #3485 requires (tests/test_reset_writer_contract_3598.py).
        from experiment.phase_taxonomy import experiment_stamp_for

        base.update(experiment_stamp_for(CHRONICLE_PK, "RECAP#latest"))
        if item.get("phase"):
            base["phase"] = item["phase"]
        if item.get("cycle") is not None:
            base["cycle"] = item["cycle"]
        for sk in (f"RECAP#{date_str}", "RECAP#latest"):
            row = dict(base)
            row["sk"] = sk
            table.put_item(Item=row)
        logger.info("[recap] committed RECAP#latest + RECAP#%s on publish", date_str)
    except Exception as exc:
        logger.warning("[recap] _commit_recap failed (non-fatal): %s", exc)


def _index_for_recall(date_str: str, sk: str = "") -> None:
    """#1384 write-side: add the freshly published week to the semantic-recall corpus.

    Must run AFTER `_mark_published` — the indexer only accepts a `published` record, and
    the reader link it stores is derived from the published ordering, so a week indexed
    while still a draft would carry no link and could later change text.

    Fail-soft, like `_commit_recap`: publishing a week must never depend on an embedding
    call succeeding. A miss costs exactly one precedent and is reported by the qa_smoke
    freshness check rather than passing silently — which is what happened for the whole
    life of this feature, when no automated writer existed at all.
    """
    try:
        from ai import recall_indexer

        # #4593: `sk` only when the row's sk is not DATE#{date} (a re-dated lead-in the season promote republishes).
        status = recall_indexer.index_chronicle_installment(table, CHRONICLE_PK, date_str, **({"sk": sk} if sk else {}))
        # #2705: a `failed` status is not news at INFO. 2026-08-11 logged
        # "[recall] index 2026-08-11: failed" at INFO and sat unindexed for four
        # days — the publish path's only trace of a real miss, at the level nobody
        # greps. Fail-soft is still the contract; quiet is not part of it.
        if status == "failed":
            logger.error("[recall] index %s: FAILED — installment is NOT in the recall corpus", date_str)
        else:
            logger.info("[recall] index %s: %s", date_str, status)
    except Exception as exc:  # noqa: BLE001 — recall indexing is never load-bearing
        logger.warning("[recall] indexing failed for %s (non-fatal): %s", date_str, exc)


def _mark_changes_requested(date_str: str) -> None:
    """Update DynamoDB status to changes_requested."""
    try:
        table.update_item(
            Key={"pk": CHRONICLE_PK, "sk": f"DATE#{date_str}"},
            UpdateExpression="SET #s = :cr, changes_requested_at = :now",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":cr": "changes_requested",
                ":now": datetime.now(timezone.utc).isoformat(),
            },
        )
        logger.info("DDB: installment %s marked as changes_requested", date_str)
    except Exception as exc:
        logger.error("DDB update failed: %s", exc)


def _invoke_email_sender() -> None:
    """Async-invoke the chronicle-email-sender Lambda to deliver to subscribers."""
    if not CHRONICLE_EMAIL_SENDER_ARN:
        logger.warning("CHRONICLE_EMAIL_SENDER_ARN not set — subscriber send skipped")
        return
    try:
        lam.invoke(
            FunctionName=CHRONICLE_EMAIL_SENDER_ARN,
            InvocationType="Event",  # async
            Payload=json.dumps({"source": "chronicle-approve"}).encode(),
        )
        logger.info("Invoked chronicle-email-sender (async)")
    except Exception as exc:
        logger.warning("Failed to invoke chronicle-email-sender (non-fatal): %s", exc)


def _invoke_elena_state_updater(date_str: str) -> None:
    """#537: async-invoke Elena's post-publish state extraction. Runs ONLY on the
    publish paths (approve click + stale-draft sweep) — never at draft time, so a
    rejected draft can't poison her memory. Fail-soft: a missed invoke just means
    her notebook ages a week."""
    try:
        lam.invoke(
            FunctionName=ELENA_STATE_UPDATER_NAME,
            InvocationType="Event",  # async
            Payload=json.dumps({"date": date_str}).encode(),
        )
        logger.info("Invoked elena-state-updater for %s (async)", date_str)
    except Exception as exc:
        logger.warning("Failed to invoke elena-state-updater (non-fatal): %s", exc)


def _invoke_coach_panel_podcast() -> None:
    """#734: async-invoke the weekly Panel podcast now that a chronicle has
    published — the event-driven replacement for the retired Friday cron ("ships
    only when a week earns an episode"). Sends an empty-shaped event so the Panel's
    own reset-proof week-selection (_select_week_post: latest current-cycle post by
    date) runs UNCHANGED and it self-gates (idempotent + publish-or-HOLD). Fail-soft:
    a missed invoke just means no episode this cycle, never a broken approval."""
    try:
        lam.invoke(
            FunctionName=COACH_PANEL_PODCAST_NAME,
            InvocationType="Event",  # async
            Payload=json.dumps({"source": "chronicle-approve"}).encode(),
        )
        logger.info("Invoked coach-panel-podcast (async, event-driven)")
    except Exception as exc:
        logger.warning("Failed to invoke coach-panel-podcast (non-fatal): %s", exc)


# ─────────────────────────────────────────────────────────────────────────────
# PUBLISH-TIME SIDE EFFECTS — the ONE owner (#4593)
# ─────────────────────────────────────────────────────────────────────────────
#
# 2026-10-02 the season promote (scripts/season_promote.py) published the rebuilt week 4 by
# writing the chronicle row directly. Every side effect below lived inline in this file's two
# publish paths, so the third path ran none of them: no delivery email (chronicle-delivery-
# heartbeat lit), no share kit (qa-smoke's hook-liveness leg lit, and its AccessDenied read
# flapped swallowed-permission-denial). Every publish path now goes through
# `publish_side_effects`, and a path that does not want an effect DECLINES it by name with a
# reason — it cannot simply not know about it. tests/test_publish_side_effects_4593.py pins
# that the approve click, the sweep and the promote all call this function.

#: Every publish-time side effect, in the order they run. Adding one here is the whole wiring:
#: every caller either runs it or declines it by name.
SIDE_EFFECTS = (
    "s3_artifacts",  # journal post page + posts.json + share kit (+ CloudFront invalidation)
    "recap",  # RECAP#latest / RECAP#{date} from the draft's pre-built recap
    "ledger",  # LEDGER#{date} season memory from the row's desk ledger (#4533)
    "mark_published",  # status=published, approved_at, draft fields + token removed
    "recall_index",  # the semantic-recall corpus (#1384) — after mark_published
    "delivery",  # chronicle-email-sender (subscribers)
    "elena_state",  # elena-state-updater (#537)
    "panel_podcast",  # coach-panel-podcast (#734)
)
#: Effects a batch caller may fire ONCE for many rows instead of per row (the sweep).
DEFERRABLE = ("delivery", "panel_podcast")
NO_SEND = "no-send"


def _record_no_send(item: dict, date_str: str, reason: str) -> str:
    """#4593: a declined delivery is a DECISION on the row, not an absence. chronicle-email-sender reads
    `delivery_decision` and no-ops on it (so a cron inside the 7-day window cannot send what was declined),
    and an operator reading the row sees why it was never mailed. Never overwrites a real delivery."""
    if item.get("delivered_at"):
        return f"declined: {reason} (already delivered at {item.get('delivered_at')}; no decision stamped)"
    sk = str(item.get("sk") or f"DATE#{date_str}")
    table.update_item(
        Key={"pk": CHRONICLE_PK, "sk": sk},
        UpdateExpression="SET delivery_decision = :d, delivery_decision_reason = :r, delivery_decided_at = :n",
        ConditionExpression="attribute_not_exists(delivered_at)",
        ExpressionAttributeValues={":d": NO_SEND, ":r": reason, ":n": datetime.now(timezone.utc).isoformat()},
    )
    logger.info("[#4593] %s: delivery declined, no-send decision recorded (%s)", sk, reason)
    return f"declined: {reason} (no-send decision recorded)"


def publish_side_effects(item: dict, date_str: str, *, decline: dict | None = None, defer: tuple = ()) -> dict:
    """Run — or explicitly decline — every publish-time side effect for one installment.

    decline: {effect: reason} for an effect this path owns elsewhere or does not want. A declined
      delivery stamps a no-send decision on the row (``_record_no_send``).
    defer:   effects from ``DEFERRABLE`` the caller fires once itself after a batch.

    Returns {effect: "ran" | "declined: …" | "deferred" | "failed: …"} covering EVERY name in
    ``SIDE_EFFECTS``. ``s3_artifacts`` reports "failed: <what>" when ``_publish_to_s3`` fail-softs
    any artifact write (#4729) — a swallowed write is not "ran". ``_publish_to_s3`` still raises on an archived row (#3485), so nothing after it runs for one.
    """
    decline = dict(decline or {})
    defer = tuple(defer or ())
    unknown = (set(decline) | set(defer)) - set(SIDE_EFFECTS)
    if unknown:
        raise ValueError(f"#4593: unknown publish side effect(s) {sorted(unknown)} — known: {SIDE_EFFECTS}")
    if set(defer) - set(DEFERRABLE):
        raise ValueError(f"#4593: only {DEFERRABLE} can be deferred, not {sorted(set(defer) - set(DEFERRABLE))}")
    if set(decline) & set(defer):
        raise ValueError(f"#4593: {sorted(set(decline) & set(defer))} both declined and deferred")
    blank = [k for k, v in decline.items() if not str(v or "").strip()]
    if blank:
        raise ValueError(f"#4593: a declined side effect needs a reason: {blank}")

    sk = str(item.get("sk") or "")

    def _s3_artifacts() -> str | None:
        failures: list = []
        _invalidate_cloudfront(_publish_to_s3(item, failures=failures))
        return f"failed: {'; '.join(failures)}" if failures else None  # #4729: a fail-soft write is not "ran"

    runners = {
        "s3_artifacts": _s3_artifacts,
        "recap": lambda: _commit_recap(item),  # Phase 3: commit the "previously on" recap with the week
        "ledger": lambda: _commit_ledger(item),  # #4533: the season ledger the next week picks the story up from
        "mark_published": lambda: _mark_published(date_str),
        # #1384; the sk only for a re-dated row whose sk is not DATE#{date}
        "recall_index": lambda: _index_for_recall(date_str, sk) if sk and sk != f"DATE#{date_str}" else _index_for_recall(date_str),
        "delivery": _invoke_email_sender,
        "elena_state": lambda: _invoke_elena_state_updater(date_str),  # #537: published → update her memory
        "panel_podcast": _invoke_coach_panel_podcast,  # #734: a published week earns a Panel episode
    }
    out: dict = {}
    for effect in SIDE_EFFECTS:
        if effect in decline:
            reason = str(decline[effect]).strip()
            out[effect] = _record_no_send(item, date_str, reason) if effect == "delivery" else f"declined: {reason}"
            logger.info("[#4593] %s %s: %s", date_str, effect, out[effect])
        elif effect in defer:
            out[effect] = "deferred"
        else:
            result = runners[effect]()
            out[effect] = result if isinstance(result, str) and result.startswith("failed") else "ran"
    return out


# ─────────────────────────────────────────────────────────────────────────────
# STALE-DRAFT SWEEP (SS-01) — a reminder, never a publisher (owner ruling 2026-11-13).
# Until 2026-11-13 a daily schedule published any draft older than the review window that passed the deterministic
# audit (#4694), so a week could reach subscribers that nobody approved. The owner ruled that elapsed time is never
# consent: the sweep now publishes NOTHING. Every draft still unapproved past the window is held; the hold is announced
# ONCE (HELD_TOKEN → the `chronicle-autopublish-held` alarm, on the first sweep past the window — owner ruling
# 2026-11-26: no repeating daily reminder), with the audit's verdict, so the page says what an approval would still need. Publication takes the owner's approve click AND a passing audit (`approval_refusal`).
# ─────────────────────────────────────────────────────────────────────────────


def _find_stale_drafts(hours: float, max_days: float) -> list[dict]:
    """Chronicle DATE# drafts inside the auto-publish WINDOW: older than the review
    window (`hours`) but newer than `max_days`. The upper bound is the safety: a draft
    abandoned for weeks (changes-requested, superseded, a pre-genesis leftover) must NOT
    be resurrected — only a recently-unapproved one (the 'forgot to click' case)."""
    from boto3.dynamodb.conditions import Key

    now = datetime.now(timezone.utc).timestamp()
    stale_before = now - hours * 3600.0  # must be older than this
    too_old_before = now - max_days * 86400.0  # but newer than this
    out: list[dict[str, Any]] = []
    # Every page: chronicle rows carry full text, so one Query page (1 MB) stops weeks short of the newest draft
    # (2026-11-26: page 1 ended at DATE#2026-11-17 with the week-12 draft on page 2) and the sweep went quiet on it.
    items: list[dict[str, Any]] = []
    kw: dict[str, Any] = {"KeyConditionExpression": Key("pk").eq(CHRONICLE_PK) & Key("sk").begins_with("DATE#")}
    try:
        while True:
            resp = table.query(**kw)
            items += resp.get("Items", [])
            if not resp.get("LastEvaluatedKey"):
                break
            kw["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    except Exception as exc:
        logger.error("sweep: DDB query failed: %s", exc)
        return out
    for it in items:
        if it.get("status") != "draft":
            continue  # a published, changes_requested or RETIRED (#6178) row is never swept
        if not _publishable(it):
            # #3485: an archived draft (reset tombstone / previous-cycle phase) is not a
            # "forgot to click" case — it is history, and the sweep must never promote it.
            logger.info("sweep: skipping archived draft %s (tombstoned/non-current phase)", it.get("sk"))
            continue
        ga = str(it.get("generated_at") or "")
        try:
            ts = datetime.fromisoformat(ga.replace("Z", "+00:00")).timestamp()
        except Exception:
            continue  # no/unparseable timestamp → skip (don't auto-publish a malformed record)
        if too_old_before <= ts <= stale_before:
            out.append(it)
    return out


def _private_calls():
    """#6199 P: the calls the publication policy keeps private, read now; None when unreadable (the audit then refuses)."""
    from content import private_call_check

    try:
        return private_call_check.load(table)
    except Exception as e:  # noqa: BLE001 — fail closed: blocking_items turns None into a refusal
        logger.error("[#6199] private-call check: the coach calls could not be read (%s: %s) — the audit refuses", type(e).__name__, e)
        return None


def _audit_refusal(item: dict) -> list[str]:
    """#4694: the blocking items that keep an UNAPPROVED draft from publishing itself (empty = the audit passed).

    Fail-closed: an audit that cannot run is a refusal, never a pass. The approve click does not call this — an owner
    approval is the other way through."""
    try:
        from content import autopublish_audit

        return autopublish_audit.blocking_items(item, private_calls=_private_calls(), check_private_calls=True)
    except Exception as exc:  # noqa: BLE001 — a broken audit holds the week; it never waves it through
        return [f"the audit could not run: {exc}"]


def approval_refusal(item: dict) -> list[str]:
    """Owner ruling 2026-11-13: an approval publishes only a draft that ALSO passes the editorial, provenance and privacy
    audit (content/autopublish_audit) — the desk's open findings, the reader door, the dated weekdays, private activity.
    The craft hold is the one item an approval answers: it exists to wait for the owner's eye (#4545). Fail-closed like
    the sweep: an audit that cannot run refuses."""
    return [b for b in _audit_refusal(item) if not b.startswith("craft hold")]


def _first_notice(item: dict, hours: float, now: datetime | None = None) -> bool:
    """True on the ONE daily sweep that first finds this draft past the review window: its age is in
    [hours, hours + 24). Owner ruling 2026-11-26: no repeating daily approval reminder — one notification per draft,
    then silence. The window is read from the draft's own `generated_at`, so the sweep still writes nothing."""
    try:
        ts = datetime.fromisoformat(str(item.get("generated_at") or "").replace("Z", "+00:00"))
    except ValueError:
        return False
    age_h = ((now or datetime.now(timezone.utc)) - ts).total_seconds() / 3600.0
    return hours <= age_h < hours + 24.0


def _sweep_stale_drafts(hours: float, max_days: float = 10.0, dry_run: bool = False) -> list[dict]:
    """HOLD every draft unapproved past the review window; publish nothing (owner ruling 2026-11-13). Notify ONCE.

    Returns the held weeks. ``dry_run`` is kept for the scheduled event's shape; the sweep writes nothing either way."""
    held = []
    for item in _find_stale_drafts(hours, max_days):
        date_str = item.get("date") or str(item.get("sk", "")).replace("DATE#", "")
        wk = item.get("week_number", "?")
        blocking = _audit_refusal(item)
        if _first_notice(item, hours):
            # The token raises the `chronicle-autopublish-held` alarm (the daily digest) — on the first sweep past the
            # window only (owner ruling 2026-11-26: a single non-repeating notification, never a daily reminder). The
            # line names the week and what the audit still finds (an approval needs those too).
            logger.error(
                "%s Week %s (%s) held: unapproved for %sh, and elapsed time never publishes a chronicle (owner ruling "
                "2026-11-13); approve it from the preview email. The audit found %d blocking item(s). %s",
                HELD_TOKEN,
                wk,
                date_str,
                hours,
                len(blocking),
                blocking,
            )
        else:
            # Still held, already announced once: recorded without the alarm token, so nothing repeats.
            logger.info("chronicle draft Week %s (%s) still held, unapproved; the one notice has been given", wk, date_str)
        held.append({"date": date_str, "week": wk, "blocking": len(blocking)})
    logger.info("chronicle stale-draft sweep: %d draft(s) held, none published (hours=%s, dry_run=%s)", len(held), hours, dry_run)
    return held


# ─────────────────────────────────────────────────────────────────────────────
# HANDLER
# ─────────────────────────────────────────────────────────────────────────────


def lambda_handler(event: dict, context) -> dict:
    """Approve/request-changes (Function-URL GET) — or the scheduled stale-draft sweep (it holds, never publishes)."""
    logger.info("chronicle-approve: invoked")
    # SS-01 — scheduled sweep (EventBridge sends {"sweep": true} or source=aws.events).
    if isinstance(event, dict) and (event.get("sweep") or event.get("source") == "aws.events"):
        hours = float(os.environ.get("CHRONICLE_AUTOPUBLISH_HOURS", "48"))
        max_days = float(os.environ.get("CHRONICLE_AUTOPUBLISH_MAX_DAYS", "10"))
        held = _sweep_stale_drafts(hours, max_days, dry_run=bool(event.get("dry_run")))
        return {"statusCode": 200, "swept": [], "held": held}
    try:
        return _handle(event)
    except Exception as exc:
        logger.exception("chronicle-approve: unhandled error: %s", exc)
        return _html_response(
            500,
            "Error",
            '<div class="icon">⚠️</div>'
            "<h1>Something went wrong</h1>"
            "<p>An unexpected error occurred. Check CloudWatch logs for details.</p>",
        )


def _handle(event: dict) -> dict:
    """Inner handler logic, wrapped by lambda_handler for top-level exception catching."""
    # Parse query string params from Function URL event
    qs = event.get("queryStringParameters") or {}
    date_str = qs.get("date", "").strip()
    token = qs.get("token", "").strip()
    action = qs.get("action", "").strip().lower()

    # ── Validate inputs ──────────────────────────────────────────────────────
    if not date_str or not token or action not in ("approve", "request_changes"):
        return _html_response(
            400,
            "Invalid Request",
            '<div class="icon">⚠️</div>'
            "<h1>Invalid Link</h1>"
            "<p>This approval link is missing required parameters. "
            "Check the preview email for the correct link.</p>",
        )

    # ── Load draft ───────────────────────────────────────────────────────────
    item = _get_draft(date_str)
    if not item:
        return _html_response(
            404,
            "Not Found",
            '<div class="icon">🔍</div>' "<h1>Installment Not Found</h1>" f"<p>No Chronicle draft found for {date_str}.</p>",
        )

    current_status = item.get("status", "")
    stored_token = item.get("approval_token", "")
    week_num = item.get("week_number", "?")
    title = item.get("title", "Untitled")

    # ── Already processed? ───────────────────────────────────────────────────
    if current_status == "published":
        return _html_response(
            200,
            "Already Published",
            f'<div class="icon">✅</div>'
            f"<h1>Already Published</h1>"
            f"<p>Week {week_num}: &ldquo;{title}&rdquo; was already published.</p>",
        )

    if current_status == "changes_requested":
        return _html_response(
            200,
            "Changes Already Requested",
            f'<div class="icon">📝</div>'
            f"<h1>Changes Already Requested</h1>"
            f"<p>Week {week_num} is queued for regeneration. "
            f"Re-run the wednesday-chronicle Lambda to generate a new draft.</p>",
        )

    # #6178 (owner ruling 2026-11-22 §4): a week the owner RETIRED never publishes and never changes state from a link —
    # not by approve (one passing audit away from publishing otherwise), and not by request-changes. A still-live preview
    # link for it lands here.
    if str(current_status).strip().lower() == RETIRED_STATUS:
        logger.warning("chronicle-approve: refused %s for %s — the week is retired", action, date_str)
        return _html_response(
            409,
            "Retired",
            f'<div class="icon">🔒</div>'
            f"<h1>Week {week_num} is retired</h1>"
            "<p>You decided this week will not be published. Nothing was published and the draft is unchanged.</p>",
        )

    # ── Validate token ───────────────────────────────────────────────────────
    import hmac

    if not stored_token or not hmac.compare_digest(stored_token, token):
        logger.warning("chronicle-approve: token mismatch for %s", date_str)
        return _html_response(
            403,
            "Invalid Token",
            '<div class="icon">🔒</div>'
            "<h1>Invalid Token</h1>"
            "<p>The approval token is incorrect or has expired. "
            "Use the link from the preview email.</p>",
        )

    # ── The link must be for THIS revision (owner ruling 2026-11-06) ─────────
    # The token proves the link came from a preview email; the revision id proves the text is the one that email showed.
    # Recomputed from the row, so an edit since the link was minted — or a link minted before ids existed — is refused.
    from content import chronicle_revision

    link_rev = qs.get(chronicle_revision.REVISION_PARAM, "").strip()
    if not hmac.compare_digest(link_rev, chronicle_revision.revision_id(item)):
        logger.warning("chronicle-approve: revision mismatch for %s — the row changed since this link was minted", date_str)
        return _html_response(
            409,
            "Revision Changed",
            '<div class="icon">🔒</div>'
            "<h1>This link is for a different revision</h1>"
            f"<p>Week {week_num} has changed since this link was sent, or the link predates revision checks. "
            "Nothing was published. Review the current text and use a fresh preview.</p>",
        )

    # ── Perform action ───────────────────────────────────────────────────────
    if action == "approve":
        refusal = approval_refusal(item)
        if refusal:
            # Owner ruling 2026-11-13: approval AND a passing audit. Nothing is published; the row stays a draft.
            import html as _html

            logger.warning(
                "chronicle-approve: approval of Week %s (%s) refused — the audit found %d item(s)", week_num, date_str, len(refusal)
            )
            items = "".join(f"<li>{_html.escape(str(r))}</li>" for r in refusal)
            return _html_response(
                409,
                "Not Published",
                '<div class="icon">🔒</div>'
                "<h1>Not published: the audit is not clear</h1>"
                f"<p>Week {week_num} needs your approval <em>and</em> a clean editorial, provenance and privacy audit. "
                f"The audit still finds {len(refusal)} item(s). Nothing was published; the draft is unchanged.</p>"
                f"<ul>{items}</ul>",
            )
        logger.info("chronicle-approve: APPROVING Week %s (%s)", week_num, date_str)

        publish_side_effects(item, date_str)  # #4593: every side effect, none declined

        return _html_response(
            200,
            "Published!",
            f'<div class="icon">🎉</div>'
            f"<h1>Published!</h1>"
            f"<p>Week {week_num}: &ldquo;{title}&rdquo; is now live on averagejoematt.com.<br>"
            f"Subscribers will receive their email shortly.</p>",
        )

    else:  # request_changes
        logger.info("chronicle-approve: CHANGES REQUESTED for Week %s (%s)", week_num, date_str)
        _mark_changes_requested(date_str)

        return _html_response(
            200,
            "Changes Requested",
            f'<div class="icon">📝</div>'
            f"<h1>Changes Requested</h1>"
            f"<p>Week {week_num}: &ldquo;{title}&rdquo; has been flagged for revision.<br>"
            f"Re-run the wednesday-chronicle Lambda (with a new prompt if needed) to generate a new draft.</p>",
        )
