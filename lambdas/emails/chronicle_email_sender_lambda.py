"""
Chronicle Email Sender Lambda — v1.0.0 (BS-03)
Delivers the weekly Chronicle installment to confirmed email subscribers.

Architecture decision (Board vote 4-0 — Marcus/Jin/Elena/Priya):
  Separate Lambda from wednesday-chronicle. Clean separation of concerns.
  Independent DLQ, independent retry, independent alarm.
  Viktor guard: no installment found this week → clean no-op, never fail.

Schedule: EventBridge cron(10 15 ? * WED *) — Wed 8:10 AM PT
  Chronicle fires at 8:00 AM, writes a DRAFT installment to DDB (needs approval).
  This Lambda fires at 8:10 AM, reads the latest PUBLISHED installment (within
  the last 7 days), sends to subscribers. On an approval Wednesday the draft is
  usually still unapproved at 8:10, so this trigger is really a catch-up guard
  for whatever installment hasn't been delivered yet — chronicle-approve's own
  post-publish invoke (chronicle_approve_lambda._invoke_email_sender) is the
  trigger that normally delivers a fresh installment. #2112: both triggers used
  to unconditionally send, causing a stale-then-fresh double-send on approval
  Wednesdays — closed via the delivered_at marker (see _get_this_weeks_installment
  / _mark_installment_delivered below); whichever trigger fires first delivers.

DynamoDB reads:
  SOURCE#chronicle    — latest PUBLISHED, not-yet-delivered installment (within last 7 days)
  SOURCE#subscribers  — all confirmed subscribers (status=confirmed)

DynamoDB writes:
  SOURCE#chronicle    — delivered_at / sent_to_count stamped on the installment
                        row after a successful send (#2112)

SES delivery:
  Personalized unsubscribe link per email (CAN-SPAM compliance)
  Rate: 1 email/sec (configurable via SEND_RATE_PER_SEC — SES sandbox limit)
  Alarm: chronicle-email-sender-errors (via SNS alerts)

v1.0.0 — 2026-03-17 (BS-03)
"""

import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import boto3
from common.email_identity import CHRONICLE_SENDER  # #3568 — ONE sending vocabulary, gated against the SES-verified set
from common.journal_silence import reader_mail  # #5131: the one public-surface guard
from common.pacific_time import pacific_now, pacific_today  # #2817: THE Pacific frame — DATE#/day keys name Pacific calendar days
from common.reader_email import FOOTER_TEXT, head_meta, html_to_text, preheader_html, simple_content  # #6151 — the ONE reader envelope
from experiment.phase_filter import with_phase_filter  # ADR-058: default-deny pilot data

from emails import chronicle_heartbeat  # #6664: the week the heartbeat asks about + the missed-week record

try:
    from common.platform_logger import get_logger

    logger = get_logger("chronicle-email-sender")
except ImportError:
    logger = logging.getLogger("chronicle-email-sender")
    logger.setLevel(logging.INFO)

REGION = os.environ.get("AWS_REGION", "us-west-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "life-platform")
USER_ID = os.environ.get("USER_ID", "matthew")
SENDER = os.environ.get("EMAIL_SENDER", CHRONICLE_SENDER)
SITE_URL = os.environ.get("SITE_URL", "https://averagejoematt.com")

# Rate limit: 1/sec for SES sandbox; increase after production access granted
SEND_RATE_PER_SEC = float(os.environ.get("SEND_RATE_PER_SEC", "1.0"))

SUBSCRIBERS_PK = f"USER#{USER_ID}#SOURCE#subscribers"
CHRONICLE_PK = f"USER#{USER_ID}#SOURCE#chronicle"

S3_BUCKET = os.environ.get("S3_BUCKET", "matthew-life-platform")

# ── #3563: the fail-soft SILENCE token (the #2654 shape) ─────────────────────
# `_record_email_send` must never fail an otherwise-successful send, so it
# swallows. That contract is right and it is also, by construction, silent: the
# swallowed write was an IAM AccessDeniedException on EVERY send from 2026-08-08
# to 2026-09-06, logged at INFO, and the only reader-visible symptom was
# /api/status reporting the flagship weekly product as red / "46d ago" while it
# shipped 3/3. The line now logs at ERROR and carries this literal token, which
# a CloudWatch MetricFilter in cdk/stacks/monitoring_silence_alarms.py mints into
# an alarm routed to the digest — so the next such denial is news within a day
# instead of four weeks. Twin-pinned to the CDK filter pattern by
# tests/test_denied_write_silence_3563.py.
STATUS_WRITE_FAILED_TOKEN = "CHRONICLE-STATUS-WRITE-FAILED"  # noqa: S105 — a log token, not a credential

dynamodb = boto3.resource("dynamodb", region_name=REGION)
table = dynamodb.Table(TABLE_NAME)
ses = boto3.client("sesv2", region_name=REGION)
cw = boto3.client("cloudwatch", region_name=REGION)

# ── #2820: the delivery dead-man's datapoint ─────────────────────────────────
# The Wednesday chronicle is a public subscriber promise, and before #2820 a
# silent no-send produced zero signal on every channel: the Viktor guard is a
# clean no-op, DLQ alarms need a crash, and qa_check_subscriber_promise verifies
# the SWITCH, not delivery. Every non-dry-run invocation now emits ONE datapoint
# on this metric; `chronicle-delivery-heartbeat` (email_stack.py) pages when the
# trailing 7 daily Sums are all < 1 — i.e. no delivery (and no sanctioned pause)
# reached subscribers for a week. Value semantics (ADR-104 — honest numbers):
#   N >= 1  actual SES sends delivered to subscribers this run
#   0       the promise was NOT fulfilled by this run (no-op, kill-switch,
#           zero subscribers, or a total send failure)
#
# #3865: the sanctioned budget pause USED TO be a `1` on this same metric, and that
# collided with a real send to a single subscriber — byte-identical values for "a
# subscriber received the chronicle" and "nobody did, deliberately". The subscriber
# count has been 1, so this was not hypothetical. Worse, the heartbeat below fires on
# a trailing-7d Sum < 1, so a WEEK of budget pauses read to the dead-man exactly like
# a week of successful delivery: the alarm could be silenced by the very state it
# exists to distinguish. The pause now has its own metric:
#
#   ChroniclePaused  1  a sanctioned hold — since #6664 ONLY the owner's editorial hold on
#                       the installment the heartbeat is asking about (a draft awaiting him, a
#                       week he retired, a publish he marked no-send). Until #6664 a budget
#                       pause (tier >= 2) was sanctioned too; owner decision 2026-12-13: the
#                       chronicle now stops only at the tier-3 hard stop, and a hard-stop week
#                       is RECORDED as missed and pages like any other missed week.
#
# The alarm's MEANING is unchanged — a sanctioned hold still keeps the dead-man
# quiet — because `chronicle-delivery-heartbeat` now evaluates the SUM of the two
# metrics rather than one overloaded number. What changed is that the two states are
# now separable by anything that reads them: the alarm, a dashboard, or a human.
# tests/test_chronicle_delivery_deadman_2820.py pins both halves, and a derivation
# guard there refuses any future non-zero LITERAL on the delivery metric, so this
# collision cannot be re-opened by adding another emit-and-skip site.
# A dead cron emits nothing at all — treat_missing=BREACHING makes that the
# loudest state of all. These two names are the contract the email_stack alarm
# is built against (tests/test_chronicle_delivery_deadman_2820.py).
METRIC_NAMESPACE = "LifePlatform/Email"
SENT_METRIC_NAME = "ChronicleSent"
#: #3865: the sanctioned-pause datapoint, deliberately NOT a value on SENT_METRIC_NAME.
PAUSED_METRIC_NAME = "ChroniclePaused"


def _emit_sent_metric(value: float, reason: str, metric_name: str = SENT_METRIC_NAME) -> None:
    """Emit a delivery-heartbeat datapoint. Fail-soft: a metrics outage must
    never fail (or retry-loop) an otherwise-successful send — but a failed emit
    is exactly a missing datapoint, so the dead-man still pages if it persists.

    `metric_name` exists so the sanctioned pause can be a datapoint on its OWN metric
    instead of a magic value on this one (#3865). It is the only caller that passes it."""
    try:
        cw.put_metric_data(
            Namespace=METRIC_NAMESPACE,
            MetricData=[{"MetricName": metric_name, "Value": float(value), "Unit": "Count"}],
        )
        logger.info("[dead-man] %s=%s (%s)", metric_name, value, reason)
    except Exception as exc:
        logger.warning("[dead-man] %s emit failed (non-fatal): %s", metric_name, exc)


def _chronicle_budget_paused() -> bool:
    """True when chronicle generation is budget-stopped — since #6664 only at the tier-3 hard stop
    (``budget_guard._FEATURE_CUTOFF["chronicle"] == 3``). NOT a sanctioned state any more: it only names the
    cause in the log line of a missed week, which pages like any other. Fails toward "not paused" (#2820)."""
    try:
        from ai.budget_guard import allow

        return not allow("chronicle")
    except Exception as exc:
        logger.warning("[dead-man] budget tier unreadable, treating week as NOT sanctioned: %s", exc)
        return False


# ─────────────────────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────────────────────


from common.digest_utils import d2f as _d2f  # shared bundled helpers (#970)
from common.unsubscribe_token import unsub_url_or_fallback  # #3044 — signed unsub link, never plaintext email


def _fmt_week(week_num) -> str:
    """Render week_number without a trailing '.0'. DDB stores it as a Decimal;
    the shared d2f() round-trip (Decimal -> float) turns a whole number like 0 or
    12 into 0.0 / 12.0, which then prints raw in an f-string (#2112 — the first
    live send rendered "Week 0.0"). Falls back to str() for the "?" placeholder."""
    try:
        return str(int(week_num))
    except (TypeError, ValueError):
        return str(week_num)


def _editorial_hold() -> str | None:
    """Why no installment is deliverable, when the reason is the owner's own editorial decision ON THIS WEEK — else None.

    #6664 (owner decision 2026-12-13): "A legitimate hold should only explain the installment to which it applies."
    Only the installment the heartbeat is asking about can be a hold — ``chronicle_heartbeat.expected_week_end``, the
    key the latest scheduled Wednesday run writes (its window is the generator's own, ``content_cadence``). That row
    decides: a ``draft`` awaits his approval, a ``retired`` week was sent back or dropped by him, a published row marked
    ``delivery_decision: no-send`` was published without a mailing. Until #6664 the NEWEST row in 60 days decided, so
    a draft from an older week kept the heartbeat quiet over a week that was never written. No row for this week
    (generation failed, stopped at the hard stop, or never ran) is NOT a hold, whatever older rows say. A tombstoned
    (non-current phase) row is history and is ignored. Fails toward paging on a read error."""
    week_end = chronicle_heartbeat.expected_week_end(pacific_now())
    try:
        row = chronicle_heartbeat.installment_row(table, CHRONICLE_PK, week_end)
    except Exception as exc:  # noqa: BLE001 — fail toward paging
        logger.warning("[editorial-hold] chronicle read failed (%s) — not treated as a hold", exc)
        return None
    if not row:
        return None
    week = _fmt_week(row.get("week_number", "?"))
    status = str(row.get("status") or "published").strip().lower()
    if status == "draft":
        return f"week {week} drafted {week_end}, awaiting the owner's approval"
    if status == "retired":
        return f"week {week} was sent back or retired by the owner"
    if status == "published" and row.get("delivery_decision") == "no-send":
        return f"week {week} was published with a no-send decision"
    return None


def _record_due_missed_week(budget_stopped: bool) -> str:
    """#6664: record the week whose generation window closed most recently, when it has no installment and no record.

    At the Wednesday 08:10 cron this is LAST week (this week's run may still be writing); on any later invoke it is
    this week. ``chronicle_heartbeat.record_missed`` writes nothing when a visible ``DATE#`` row exists, when the
    generator already recorded the week (its reason stands), or when the installment read fails. Never raises."""
    week_end = chronicle_heartbeat.due_week_end(pacific_now())
    detail = "no installment row and no generator record" + ("; the budget hard stop is in force" if budget_stopped else "")
    return chronicle_heartbeat.record_missed(
        table,
        CHRONICLE_PK,
        week_end,
        chronicle_heartbeat.NOT_GENERATED,
        detail=detail,
        detected_by="chronicle-email-sender",
        log=logger.info,
    )


def _get_this_weeks_installment() -> dict | None:
    """
    Get the most recent Chronicle installment published within the last 7 days.
    Viktor Sorokin guard: return None if nothing found — always a clean no-op.

    #2112: the Wednesday cron (10:15 UTC) and chronicle-approve's post-publish
    invoke both land on this same installment on an approval Wednesday — the cron
    fires first (drafts land 10 minutes earlier, before Matthew approves) and
    finds LAST week's published row, sends it stale, then approval sends the
    fresh one 10 minutes-to-hours later: two subscriber emails, one wrong. Rather
    than retire either trigger (cron is the fail-safe catch-up for an approval
    that lands hours/days later; the approve-invoke is the "send what was just
    approved" path — both are legitimate), the fix is per-installment delivery
    tracking: `delivered_at`/`sent_to_count` written by the handler after a
    successful send, checked here. Whichever trigger fires first delivers; the
    other one sees the marker and no-ops. The cron is thus demoted in practice to
    a catch-up guard for anything approve hasn't already sent — no code change to
    its schedule needed for that demotion to take effect.
    """
    today = pacific_now().date()
    week_ago = (today - timedelta(days=7)).isoformat()
    today_str = today.isoformat()

    try:
        resp = table.query(
            **with_phase_filter(
                {
                    "KeyConditionExpression": "pk = :pk AND sk BETWEEN :s AND :e",
                    "ExpressionAttributeValues": {
                        ":pk": CHRONICLE_PK,
                        ":s": f"DATE#{week_ago}",
                        ":e": f"DATE#{today_str}",
                    },
                    "ScanIndexForward": False,
                    "Limit": 1,
                }
            )
        )
        items = resp.get("Items", [])
        if not items:
            logger.info("No Chronicle installment found within last 7 days — no-op")
            return None
        installment = _d2f(items[0])
        # FEAT-12: Skip drafts — only send published installments to subscribers.
        if installment.get("status") == "draft":
            logger.info("Most recent Chronicle installment is still a draft — no-op (awaiting approval)")
            return None
        # #6194: only a PUBLISHED installment is ever mailed. A week the owner retired (or sent back) is not a draft, and
        # used to fall through this gate to the subscriber send. A row with no status at all is a legacy published row.
        _status = str(installment.get("status") or "published").strip().lower()
        if _status != "published":
            logger.info(
                "Most recent Chronicle installment (week %s) is %s, not published — no-op",
                _fmt_week(installment.get("week_number", "?")),
                _status,
            )
            return None
        # #2112: already delivered by the other trigger (cron or approve-invoke,
        # whichever fired first) — never re-send the same installment.
        if installment.get("delivered_at"):
            logger.info(
                "Most recent Chronicle installment (week %s) already delivered at %s — no-op",
                _fmt_week(installment.get("week_number", "?")),
                installment.get("delivered_at"),
            )
            return None
        # #4593: a publish path that declined delivery stamped the decision on the row
        # (chronicle_approve_lambda.publish_side_effects) — the cron must not send it anyway.
        if installment.get("delivery_decision") == "no-send":
            logger.info(
                "Most recent Chronicle installment (week %s) carries a no-send decision (%s) — no-op",
                _fmt_week(installment.get("week_number", "?")),
                installment.get("delivery_decision_reason", ""),
            )
            return None
        return installment
    except Exception as exc:
        logger.error("Failed to query Chronicle DDB: %s", exc)
        return None


def _mark_installment_delivered(date_str: str, sent_count: int) -> None:
    """#2112: stamp the installment as delivered right after a successful send so
    the OTHER trigger (cron vs. approve-invoke) sees the marker and no-ops instead
    of re-sending. Conditional on delivered_at not already existing — defense in
    depth against a genuine concurrent double-invoke, though the two triggers in
    practice fire minutes-to-hours apart, never truly concurrently. Fail-soft: a
    failed marker write is logged, never raised — it must not fail an otherwise-
    successful send."""
    try:
        table.update_item(
            Key={"pk": CHRONICLE_PK, "sk": f"DATE#{date_str}"},
            UpdateExpression="SET delivered_at = :now, sent_to_count = :n",
            ConditionExpression="attribute_not_exists(delivered_at)",
            ExpressionAttributeValues={
                ":now": datetime.now(timezone.utc).isoformat(),
                ":n": Decimal(int(sent_count)),
            },
        )
        logger.info("DDB: installment %s marked delivered_at (sent_to_count=%d)", date_str, sent_count)
    except Exception as exc:
        # A ConditionalCheckFailedException here means the other trigger already
        # marked it delivered between our read and this write — harmless, we
        # already sent (or are about to), just log it.
        logger.warning("Failed to mark installment %s delivered (non-fatal): %s", date_str, exc)


def _record_email_send(sent_count: int) -> None:
    """#2254: write the email_log row the status page reads for "Wednesday chronicle".

    This is the ONLY place a real reader-facing chronicle delivery happens, so it is the
    only honest place to claim one. The generator (wednesday-chronicle) used to write
    this row on its PREVIEW route — where nothing was sent to a reader, only a draft
    stored and an approval email raised — so the status page reported a successful weekly
    send for weeks whose draft was still sitting unapproved. The generator now logs its
    preview to email_log#wednesday_chronicle_preview; this row means mail was delivered.

    Fail-soft: a failed status write must never fail an otherwise-successful send."""
    today = pacific_today()
    try:
        table.put_item(
            Item={
                "pk": f"USER#{USER_ID}#SOURCE#email_log#wednesday_chronicle",
                "sk": f"DATE#{today}",
                "sent_at": datetime.now(timezone.utc).isoformat(),
                "status": "success",
                "sent_to_count": Decimal(int(sent_count)),
                "ttl": int(time.time()) + 86400 * 90,
            }
        )
    except Exception as exc:  # noqa: BLE001
        # ERROR, not INFO (#3563): the send succeeded but the row /api/status reads
        # does not exist, so the public status page is now WRONG about a delivery
        # that happened. Still fail-soft — the send is not undone — but no longer silent.
        logger.error("%s [status-tracking] email_log row NOT written for %s: %s", STATUS_WRITE_FAILED_TOKEN, today, exc)


def _get_confirmed_subscribers() -> list[dict]:
    """
    Query subscribers partition for all confirmed records.
    Uses FilterExpression (not GSI) — acceptable at <10K subscriber volume.
    Add GSI on (status, sk) when sub count exceeds ~10K.
    """
    confirmed: list[dict[str, Any]] = []
    try:
        kwargs = {
            "KeyConditionExpression": "pk = :pk",
            "FilterExpression": "#s = :confirmed",
            "ExpressionAttributeNames": {"#s": "status"},
            "ExpressionAttributeValues": {
                ":pk": SUBSCRIBERS_PK,
                ":confirmed": "confirmed",
            },
        }
        while True:
            resp = table.query(**kwargs)
            confirmed.extend(_d2f(item) for item in resp.get("Items", []))
            if "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    except Exception as exc:
        logger.error("Failed to query subscribers: %s", exc)
    return confirmed


# ─────────────────────────────────────────────────────────────────────────────
# EMAIL BUILDER
# ─────────────────────────────────────────────────────────────────────────────

# #6171: "The Board Speaks" is gone, along with the byline map and portrait lookup only it
# used. It printed an installment-stored sentence under the board member that week's number
# rotated to; nobody on the board had said it (ADR-104, the same finding #6159 fixed in the
# Weekly Signal). No producer had written the quote field for months and no stored row
# carries one, so no reader loses a section that ever held a real attribution.


def _extract_chronicle_preview(content_html: str, max_paragraphs: int = 3) -> str:
    """Extract first N paragraphs from Chronicle HTML for email preview."""
    import re

    paragraphs = re.findall(r"<p>(.*?)</p>", content_html, re.DOTALL)
    preview_paras = paragraphs[:max_paragraphs]
    return "\n".join(f"<p>{p}</p>" for p in preview_paras) if preview_paras else "<p>This week's chronicle is available on the site.</p>"


def _build_subscriber_email(installment: dict, subscriber: dict) -> tuple[str, str]:
    """Build the 5-section Weekly Signal email. Returns (subject, html)."""
    title = installment.get("title", "The Weekly Signal")
    week_num = _fmt_week(installment.get("week_number", "?"))
    date_str = installment.get("date", "")
    body_html = installment.get("content_html", "")

    subject = f'The Measured Life \u2014 Week {week_num}: "{title}"'

    sub_email = subscriber.get("email", "")
    unsub_url = unsub_url_or_fallback(sub_email, SITE_URL)  # #3044

    try:
        display_date = datetime.strptime(date_str, "%Y-%m-%d").strftime("%B %-d, %Y")
    except Exception:
        display_date = date_str

    # Parse weekly signal data
    signal_data: dict[str, Any] = {}
    try:
        raw = installment.get("weekly_signal_data", "{}")
        signal_data = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except Exception:
        pass

    wins_losses: dict[str, Any] = {}
    try:
        raw = installment.get("weekly_signal_wins_losses", "{}")
        wins_losses = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except Exception:
        pass

    featured_obs = signal_data.get("featured_observatory", {})

    # Chronicle preview
    preview_html = _extract_chronicle_preview(body_html)
    chronicle_url = f"{SITE_URL}/chronicle/"

    # ── Section 1: Week in Numbers ──
    def _num(val, suffix=""):
        return f"{val}{suffix}" if val else "\u2014"

    s1 = ""
    if signal_data:
        s1 = f"""
  <div style="background:#161b22;border-radius:8px;border:1px solid rgba(230,237,243,0.08);padding:24px 28px;margin-bottom:16px;">
    <p style="font-family:'JetBrains Mono',monospace;font-size:10px;letter-spacing:2px;text-transform:uppercase;color:#F0B429;margin:0 0 16px;">The Week in Numbers</p>
    <table style="width:100%;border-collapse:collapse;font-family:'JetBrains Mono',monospace;font-size:13px;color:#c9d1d9;">
      <tr>
        <td style="padding:6px 0;color:#8b949e;">Weight</td>
        <td style="padding:6px 0;text-align:right;"><a href="{SITE_URL}/live/" style="color:#E6EDF3;text-decoration:none;">{_num(signal_data.get('weight_lbs'), ' lbs')}</a></td>
      </tr>
      <tr>
        <td style="padding:6px 0;color:#8b949e;">Sleep avg</td>
        <td style="padding:6px 0;text-align:right;"><a href="{SITE_URL}/sleep/" style="color:#E6EDF3;text-decoration:none;">{_num(signal_data.get('avg_sleep_hours'), 'h')}</a></td>
      </tr>
      <tr>
        <td style="padding:6px 0;color:#8b949e;">Recovery</td>
        <td style="padding:6px 0;text-align:right;"><a href="{SITE_URL}/training/" style="color:#E6EDF3;text-decoration:none;">{_num(signal_data.get('avg_recovery_pct'), '%')}</a></td>
      </tr>
      <tr>
        <td style="padding:6px 0;color:#8b949e;">HRV</td>
        <td style="padding:6px 0;text-align:right;">{_num(signal_data.get('avg_hrv_ms'), ' ms')}</td>
      </tr>
      <tr>
        <td style="padding:6px 0;color:#8b949e;">Training</td>
        <td style="padding:6px 0;text-align:right;"><a href="{SITE_URL}/training/" style="color:#E6EDF3;text-decoration:none;">{_num(signal_data.get('training_sessions'))} sessions</a></td>
      </tr>
      <tr>
        <td style="padding:6px 0;color:#8b949e;">Habits</td>
        <td style="padding:6px 0;text-align:right;"><a href="{SITE_URL}/habits/" style="color:#E6EDF3;text-decoration:none;">{_num(signal_data.get('habit_pct'), '%')}</a></td>
      </tr>
      <tr style="border-top:1px solid rgba(230,237,243,0.08);">
        <td style="padding:8px 0 0;color:#F0B429;font-size:11px;">Day {signal_data.get('journey_days', '?')}</td>
        <td style="padding:8px 0 0;text-align:right;color:#F0B429;font-size:11px;">{_num(signal_data.get('weight_delta_journey_lbs'), ' lbs lost')}</td>
      </tr>
    </table>
  </div>"""

    # ── Section 2: Chronicle Preview ──
    s2 = f"""
  <div style="background:#161b22;border-radius:8px;border:1px solid rgba(230,237,243,0.08);padding:28px;margin-bottom:16px;">
    <h2 style="font-size:20px;font-weight:700;color:#E6EDF3;line-height:1.3;margin:0 0 16px;">{title}</h2>
    <div style="font-family:Georgia,'Times New Roman',serif;font-size:15px;color:#c9d1d9;line-height:1.8;">
      {preview_html}
    </div>
    <p style="margin:20px 0 0;">
      <a href="{chronicle_url}" style="color:#F0B429;font-size:14px;font-weight:600;text-decoration:none;">Continue reading \u2192</a>
    </p>
  </div>"""

    # ── Section 3: What Worked / What Didn't ──
    s3 = ""
    worked = wins_losses.get("worked", [])
    didnt = wins_losses.get("didnt_work", [])
    if worked or didnt:
        items_html = ""
        for w in worked[:3]:
            items_html += f'<tr><td style="padding:6px 0;color:#22c55e;font-size:13px;vertical-align:top;width:20px;">\u2713</td><td style="padding:6px 0;font-size:13px;color:#c9d1d9;"><strong style="color:#E6EDF3;">{w.get("headline", "")}</strong><br><span style="color:#8b949e;font-size:12px;">{w.get("detail", "")}</span></td></tr>'
        for d in didnt[:3]:
            items_html += f'<tr><td style="padding:6px 0;color:#f87171;font-size:13px;vertical-align:top;width:20px;">\u2717</td><td style="padding:6px 0;font-size:13px;color:#c9d1d9;"><strong style="color:#E6EDF3;">{d.get("headline", "")}</strong><br><span style="color:#8b949e;font-size:12px;">{d.get("detail", "")}</span></td></tr>'
        s3 = f"""
  <div style="background:#161b22;border-radius:8px;border:1px solid rgba(230,237,243,0.08);padding:24px 28px;margin-bottom:16px;">
    <p style="font-family:'JetBrains Mono',monospace;font-size:10px;letter-spacing:2px;text-transform:uppercase;color:#F0B429;margin:0 0 16px;">What Worked / What Didn't</p>
    <table style="width:100%;border-collapse:collapse;">{items_html}</table>
  </div>"""

    # ── Section 5: Explore the Observatory ──
    s5 = ""
    if featured_obs:
        obs_slug = featured_obs.get("slug", "sleep")
        obs_url = f"{SITE_URL}/{obs_slug}/"
        s5 = f"""
  <div style="background:#161b22;border-radius:8px;border:1px solid rgba(230,237,243,0.08);padding:24px 28px;margin-bottom:16px;">
    <p style="font-family:'JetBrains Mono',monospace;font-size:10px;letter-spacing:2px;text-transform:uppercase;color:#F0B429;margin:0 0 12px;">Explore the Observatory</p>
    <p style="font-size:15px;color:#E6EDF3;font-weight:600;margin:0 0 8px;">{featured_obs.get('name', '')}</p>
    <p style="font-size:13px;color:#8b949e;line-height:1.6;margin:0 0 16px;">{featured_obs.get('hook', '')}</p>
    <a href="{obs_url}" style="color:#F0B429;font-size:13px;font-weight:600;text-decoration:none;">Explore the data \u2192</a>
  </div>"""

    html = f"""<!DOCTYPE html>
<html>
<head>{head_meta()}<title>{title}</title></head>
<body style="margin:0;padding:0;background:#0D1117;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
{preheader_html(html_to_text(preview_html))}
<div style="max-width:600px;margin:0 auto;padding:0 16px;">

  <!-- Header -->
  <div style="padding:32px 0 24px;">
    <p style="font-family:'JetBrains Mono',monospace;font-size:11px;letter-spacing:3px;text-transform:uppercase;color:#F0B429;margin:0 0 8px;">The Weekly Signal</p>
    <p style="font-size:12px;color:#484f58;margin:0;">Week {week_num} \u2014 {display_date}</p>
  </div>

  {s1}
  {s2}
  {s3}
  {s5}

  <!-- Footer (CAN-SPAM) -->
  <div style="border-top:1px solid rgba(230,237,243,0.06);padding:20px 0 40px;">
    <p style="font-size:11px;color:{FOOTER_TEXT};margin:0 0 8px;line-height:1.6;text-align:center;">
      You subscribed to The Weekly Signal at averagejoematt.com.<br>
      This is a real person's real data, published every Wednesday.
    </p>
    <p style="font-size:11px;text-align:center;margin:0;">
      <a href="{unsub_url}" style="color:{FOOTER_TEXT};text-decoration:underline;">Unsubscribe</a>
      &nbsp;\u00b7&nbsp;
      <a href="{SITE_URL}" style="color:{FOOTER_TEXT};text-decoration:underline;">averagejoematt.com</a>
    </p>
  </div>

</div>
</body>
</html>"""

    return subject, html


# ─────────────────────────────────────────────────────────────────────────────
# HANDLER
# ─────────────────────────────────────────────────────────────────────────────


def lambda_handler(event, context):
    event = event or {}
    # #2111: {"dry_run": true} runs the full pipeline (installment lookup, subscriber
    # load, render) and returns a preview — but sends nothing and skips the kill-switch
    # gate below, so a diagnostic invoke is safe to run regardless of switch state.
    dry_run = bool(event.get("dry_run"))
    try:
        if not dry_run and os.environ.get("EXTERNAL_EMAILS_ENABLED", "true").lower() != "true":
            logger.info("[kill-switch] EXTERNAL_EMAILS_ENABLED=false — skipping Chronicle subscriber send")
            # #2820: a switched-off week is still an unfulfilled promise from the
            # reader's side — emit 0, not a sanctioned datapoint. The #1951
            # kill-switch alarm names the CAUSE; this dead-man tracks the OUTCOME.
            _emit_sent_metric(0, "kill-switch skip")
            return {"statusCode": 200, "body": "skipped: external emails disabled", "sent": 0, "skipped": True}

        logger.info("Chronicle Email Sender v1.0.0 — BS-03 — starting")

        # Viktor guard: is there an installment from this week?
        installment = _get_this_weeks_installment()
        if not installment:
            logger.info("No installment found this week — clean no-op")
            # #2820: the no-op stays clean but no longer SILENT. #6664: the only sanctioned no-send is the owner's
            # editorial hold on THIS week's installment (owner, 2026-11-30: "I should not need to publish a chapter to
            # maintain healthy operational status") — a draft awaiting his decision, a week he retired or sent back,
            # or a publish he marked no-send. Everything else emits 0 and, if no later run delivers within the week,
            # chronicle-delivery-heartbeat pages: a missing row (generation failed, never ran, or the tier-3 budget
            # hard stop — owner decision 2026-12-13, no longer sanctioned), a kill switch, no subscribers, a failed
            # send. (An already-delivered installment also lands here on the second trigger — its 0 is absorbed by
            # the real send's earlier datapoint.)
            hold = _editorial_hold()
            budget_stopped = False if hold else _chronicle_budget_paused()
            if hold:
                _emit_sent_metric(1, f"sanctioned editorial hold — {hold}", metric_name=PAUSED_METRIC_NAME)
            else:
                _emit_sent_metric(
                    0,
                    "no deliverable installment this week"
                    + (" — the budget hard stop (tier 3) stopped generation" if budget_stopped else ""),
                )
            if not dry_run:
                logger.info("[missed-week] due-week check: %s", _record_due_missed_week(budget_stopped))
            return {
                "statusCode": 200,
                "body": "No Chronicle installment found this week — no-op",
                "sent": 0,
                "skipped": True,
            }

        title = installment.get("title", "")
        week_num = _fmt_week(installment.get("week_number", "?"))
        date_str = installment.get("date", "")
        logger.info('Installment found — Week %s: "%s"', week_num, title)

        # Load confirmed subscribers
        subscribers = _get_confirmed_subscribers()

        if dry_run:
            preview_sub = subscribers[0] if subscribers else {"email": "preview@example.com"}
            subject, html = _build_subscriber_email(installment, preview_sub)
            logger.info(
                "[DRY_RUN] Week %s would send to %d subscriber(s) — sending nothing",
                week_num,
                len(subscribers),
            )
            return {
                "statusCode": 200,
                "dry_run": True,
                "subject": subject,
                "recipient_count": len(subscribers),
                "html_bytes": len(html),
                "week_num": week_num,
                "title": title,
            }

        if not subscribers:
            logger.info("No confirmed subscribers yet — no-op")
            # #2820: deliberately 0, NOT a sanctioned datapoint. The subscriber
            # query fail-softs to [] on a DDB error — treating an empty list as
            # sanctioned would let a broken read mask a missed delivery, the exact
            # silent class this dead-man exists to kill. A genuine zero-subscriber
            # state paging weekly is the operator learning something real.
            _emit_sent_metric(0, "no confirmed subscribers")
            return {"statusCode": 200, "body": "No confirmed subscribers", "sent": 0}

        logger.info("Sending to %d confirmed subscriber(s)", len(subscribers))

        # Send rate: 1/sec default (SES sandbox); bump SEND_RATE_PER_SEC after production access
        rate_delay = 1.0 / max(SEND_RATE_PER_SEC, 0.1)

        sent = failed = 0

        for i, sub in enumerate(subscribers):
            email = sub.get("email", "").strip()
            if not email:
                continue

            subject, html = _build_subscriber_email(installment, sub)
            unsub_url = unsub_url_or_fallback(email, SITE_URL)  # #6151: a signed link for the same subscriber as the footer (secret cached)

            try:
                ses.send_email(
                    FromEmailAddress=SENDER,
                    Destination={"ToAddresses": [email]},
                    # #6151: text part derived from the scrubbed HTML + List-Unsubscribe headers
                    Content=simple_content(reader_mail(subject), html=reader_mail(html), unsub_url=unsub_url),
                )
                sent += 1
                logger.info("Sent %d/%d (%s...)", i + 1, len(subscribers), email[:6])
            except Exception as exc:
                failed += 1
                logger.error("Failed send to %s...: %s", email[:6], exc)

            # Rate-limit between sends (skip delay after last subscriber)
            if i < len(subscribers) - 1:
                time.sleep(rate_delay)

        logger.info("Done — sent: %d, failed: %d, total: %d", sent, failed, len(subscribers))

        # #2112: mark delivered on ANY successful send so the other trigger
        # (cron vs. approve-invoke, whichever fires second) no-ops instead of
        # re-sending. Left unmarked on a total failure (sent == 0) so a future
        # trigger gets a genuine retry rather than a permanently-stuck installment.
        if sent > 0 and date_str:
            _mark_installment_delivered(date_str, sent)
        # #2254: the status-page send record belongs to the delivery, not to the
        # generator's preview. Written on any successful send (dry-run returns earlier).
        if sent > 0:
            _record_email_send(sent)

        # #2820: the delivery datapoint — the actual send count, honestly 0 on a
        # total failure (every SES call failed), in which case the installment is
        # also left unmarked above and a later trigger (or the dead-man) takes over.
        _emit_sent_metric(sent, f"SES sends completed ({sent}/{len(subscribers)})")

        return {
            "statusCode": 200,
            "body": f"Chronicle Week {week_num} sent to {sent}/{len(subscribers)} subscribers",
            "sent": sent,
            "failed": failed,
            "total": len(subscribers),
            "week_num": week_num,
            "title": title,
        }
    except Exception as e:
        logger.error("lambda_handler failed: %s", e, exc_info=True)
        raise
