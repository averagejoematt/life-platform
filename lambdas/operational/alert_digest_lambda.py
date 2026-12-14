"""
alert_digest_lambda.py — ADR-050: daily-batched alarm digest.

Drains the life-platform-alerts-digest-queue SQS (fed by the
life-platform-alerts-digest SNS topic with raw message delivery), groups
by AlarmName, and sends ONE summary SES email at 8 AM PT.

#2827: SNS only fires on state TRANSITIONS, so an alarm that stays red
falls out of the digest entirely (one live alarm had been red 29 days on a
single transition). Every run now also does ONE read-only
describe-alarms(StateValue=ALARM) sweep and appends a "STILL IN ALARM"
section with each standing red's age — and a digest IS sent when standing
reds exist even if the transition queue is empty.

#5821: besides CloudWatch alarms the queue carries ops notices published through
common.ops_digest (a content-truth-only QA-smoke failure or a budget-tier change below
tier 3; the remediation hand-off left with the agent, #6654) in the same alarm-notification JSON shape, so they
group and render here with no special case.

If the queue is empty AND nothing is standing in ALARM, sends nothing
(no "all clear" emails).

ADR-170 (2026-11-21): the EMAIL carries only what the owner himself must do. The full
record above (every transition, every standing red) is still built each run and LOGGED
(`digest_record`); the email's first section is the live entries of
operational/owner_actions.py, with the instruction as its subject. The urgent topic
(`life-platform-alerts`) feeds this queue too, so an owner action raised there lands here.

ADR-170 amendment 2026-12-13 (#6654, owner direction: "one concise daily email for other
unresolved important alarms, identifying the condition, duration and required action"): the
same email also lists every IMPORTANT alarm still in ALARM at send time — important = its
AlarmActions name the urgent or the paging topic — with its condition, how long it has been
red (since when, Pacific) and the action (owner_actions.ALARM_WORDS). It is sent when an owner
action is live OR an important alarm is standing red. A fire that recovered before the send is
never listed (it stays in the logged record); a digest-only red is counted in one line. One
email a day at most; a red still standing tomorrow is listed again with its new age. This
function's own failure does not depend on this email: its two alarms page (ADR-143).

Replaces the previous model where every CloudWatch alarm produced an
immediate email — see DECISIONS.md ADR-050 for rationale.

Environment variables:
  DIGEST_QUEUE_URL   (required)
  EMAIL_RECIPIENT    (default awsdev@mattsusername.com)
  EMAIL_SENDER       (default awsdev@mattsusername.com)
  REGION             (default us-west-2)
"""

import json
import logging
import os
from collections import defaultdict
from datetime import datetime, timezone

import boto3
from common.pacific_time import PACIFIC, pacific_today  # #2798: the digest names the Pacific day
from common.send_guard import guarded_send_email, is_dry_run  # #2222: SES send-suppressor gate

from operational.owner_actions import (  # ADR-170
    SESSION_ACTION,
    STANDING_REMINDER_WEEKDAY,
    alarm_words_for,
    owner_action_for,
)

try:
    from common.platform_logger import get_logger

    logger = get_logger("alert-digest")
except ImportError:
    logger = logging.getLogger("alert-digest")
    logger.setLevel(logging.INFO)

REGION = os.environ.get("AWS_REGION", "us-west-2")
DIGEST_QUEUE_URL = os.environ["DIGEST_QUEUE_URL"]
EMAIL_RECIPIENT = os.environ.get("EMAIL_RECIPIENT", "awsdev@mattsusername.com")
EMAIL_SENDER = os.environ.get("EMAIL_SENDER", "awsdev@mattsusername.com")

# ADR-170 amendment 2026-12-13: an alarm is IMPORTANT when one of its AlarmActions is one of these
# topics. Matched on the ARN's last segment (the topic name), so no account id is hard-coded.
IMPORTANT_TOPICS = ("life-platform-alerts", "life-platform-paging")

# SQS receive-message caps at 10 per call. Loop until empty.
MAX_RECEIVE_BATCH = 10

sqs = boto3.client("sqs", region_name=REGION)
ses = boto3.client("sesv2", region_name=REGION)
cloudwatch = boto3.client("cloudwatch", region_name=REGION)


def _parse_alarm_payload(body):
    """SNS raw delivery puts the CloudWatch alarm JSON directly in the SQS body.

    Fall back to parsing the full SNS envelope (Message field) for safety in
    case raw delivery isn't enabled.
    """
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        return {"AlarmName": "unparseable", "NewStateReason": body[:200]}
    if isinstance(payload, dict) and "Message" in payload and "AlarmName" not in payload:
        try:
            inner = json.loads(payload["Message"])
            if isinstance(inner, dict):
                return inner
        except (TypeError, ValueError):
            pass
        # ADR-170: a plain-text publish on the urgent topic (a Panel hold, a budget tier-3
        # notice) arrives in its SNS envelope; its Subject is the line's name, so it can be
        # matched by owner_actions and grouped, instead of collapsing into `unparseable`.
        subject = payload.get("Subject")
        if subject:
            return {
                "AlarmName": str(subject)[:200],
                "NewStateValue": "NOTICE",
                "NewStateReason": str(payload["Message"])[:300],
                "StateChangeTime": payload.get("Timestamp", ""),
            }
        return {"AlarmName": "unparseable", "NewStateReason": str(payload["Message"])[:200]}
    return payload


def _drain_queue():
    """Pull all messages from the digest queue and delete them after parsing."""
    alarms = []
    while True:
        resp = sqs.receive_message(
            QueueUrl=DIGEST_QUEUE_URL,
            MaxNumberOfMessages=MAX_RECEIVE_BATCH,
            WaitTimeSeconds=1,
            VisibilityTimeout=60,
        )
        msgs = resp.get("Messages", [])
        if not msgs:
            break
        for m in msgs:
            alarms.append(_parse_alarm_payload(m.get("Body", "")))
        # Batch delete (SQS allows up to 10 per call, which matches MAX_RECEIVE_BATCH).
        sqs.delete_message_batch(
            QueueUrl=DIGEST_QUEUE_URL,
            Entries=[{"Id": str(i), "ReceiptHandle": m["ReceiptHandle"]} for i, m in enumerate(msgs)],
        )
    return alarms


def _group_by_alarm(alarms):
    """Dedupe by AlarmName. Count fires, keep first reason + latest state-change time."""
    grouped = defaultdict(lambda: {"count": 0, "reason": "", "last_state_change": "", "last_state": ""})
    seen = set()
    for a in alarms:
        name = a.get("AlarmName", "unknown")
        # ADR-170: an alarm routed digest+urgent now reaches this queue through both topics —
        # the same transition (name, state, time) is one fire, not two.
        ident = (name, a.get("NewStateValue", ""), a.get("StateChangeTime", ""))
        if ident[2]:
            if ident in seen:
                continue
            seen.add(ident)
        entry = grouped[name]
        entry["count"] += 1
        if not entry["reason"]:
            entry["reason"] = a.get("NewStateReason", "")[:300]
        # Keep latest state-change so the digest reflects current state.
        sc = a.get("StateChangeTime", "")
        if sc > entry["last_state_change"]:
            entry["last_state_change"] = sc
            entry["last_state"] = a.get("NewStateValue", "")
    return dict(grouped)


def _format_age(since):
    """Human age of a standing red: '29d 4h', '7h 12m', '45m'."""
    if not isinstance(since, datetime):
        return "age unknown"
    if since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)
    secs = max(0, int((datetime.now(timezone.utc) - since).total_seconds()))
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def _is_important(actions) -> bool:
    """ADR-170 amendment 2026-12-13: routed to the urgent or the paging topic (not digest-only)."""
    return any(str(arn).rsplit(":", 1)[-1] in IMPORTANT_TOPICS for arn in (actions or []))


def _since_pacific(since) -> str:
    """'Sat 12 Dec, 8:15 AM PT' — the owner reads Pacific time."""
    if not isinstance(since, datetime):
        return "an unknown time"
    if since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)
    local = since.astimezone(PACIFIC)
    return f"{local.strftime('%a')} {local.day} {local.strftime('%b')}, {local.hour % 12 or 12}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'} PT"


def _fetch_standing_alarms():
    """#2827: one read-only describe-alarms sweep for everything currently in ALARM.

    Returns [{name, since, age, reason, important, description}] sorted oldest-red
    first, or None when the sweep failed. Fail-open by design: a CloudWatch error
    must never block the owner-action email, so any failure logs and returns None,
    and the email says the alarm list could not be read.
    """
    standing = []
    try:
        params = {"StateValue": "ALARM", "AlarmTypes": ["CompositeAlarm", "MetricAlarm"]}
        while True:
            resp = cloudwatch.describe_alarms(**params)
            for a in list(resp.get("MetricAlarms", [])) + list(resp.get("CompositeAlarms", [])):
                since = a.get("StateTransitionedTimestamp") or a.get("StateUpdatedTimestamp")
                standing.append(
                    {
                        "name": a.get("AlarmName", "unknown"),
                        "since": since,
                        "age": _format_age(since),
                        "reason": (a.get("StateReason") or "")[:200],
                        "important": _is_important(a.get("AlarmActions")),
                        "description": (a.get("AlarmDescription") or "")[:400],
                    }
                )
            token = resp.get("NextToken")
            if not token:
                break
            params["NextToken"] = token
    except Exception as e:  # noqa: BLE001 — deliberate fail-open, see docstring
        logger.error("standing_alarm_sweep_failed: %s", e)
        return None

    def _sort_key(s):
        since = s["since"]
        if not isinstance(since, datetime):
            return datetime.max.replace(tzinfo=timezone.utc)
        return since if since.tzinfo else since.replace(tzinfo=timezone.utc)

    standing.sort(key=_sort_key)
    return standing


def _format_email(grouped, standing=None):
    standing = standing or []
    today = pacific_today()
    distinct = len(grouped)
    total = sum(g["count"] for g in grouped.values())
    subject = f"[LP digest {today}] {distinct} alarm(s), {total} fire(s)"
    if standing:
        subject += f", {len(standing)} still red"

    lines = [
        f"Life Platform alarm digest — {today}",
        f"{distinct} distinct alarm(s), {total} total fire(s) in the last 24h.",
        "",
    ]
    if grouped:
        lines.append("Per-alarm summary (sorted by fire count):")
        lines.append("")
        for name, entry in sorted(grouped.items(), key=lambda kv: -kv[1]["count"]):
            lines.append(f"• {name}  ×{entry['count']}  [{entry['last_state'] or 'ALARM'}]")
            if entry["reason"]:
                lines.append(f"    {entry['reason']}")
            if entry["last_state_change"]:
                lines.append(f"    last state change: {entry['last_state_change']}")
            lines.append("")
    else:
        lines.append("No new alarm state transitions in the last 24h.")
        lines.append("")
    if standing:
        # #2827: re-surface every standing red daily — SNS only fires on
        # transitions, so without this section a long-red alarm is invisible
        # after its one transition.
        lines.append(f"STILL IN ALARM ({len(standing)}) — standing reds, oldest first:")
        lines.append("")
        for s in standing:
            since_str = s["since"].strftime("%Y-%m-%d %H:%M UTC") if isinstance(s["since"], datetime) else "unknown"
            lines.append(f"• {s['name']}  red for {s['age']}  (since {since_str})")
            if s["reason"]:
                lines.append(f"    {s['reason']}")
            lines.append("")
        lines.append("A standing red stays in this section every day until it returns to OK.")
        lines.append("")
    lines.append("The email carries owner actions and important standing reds (ADR-170, amended 2026-12-13).")
    return subject, "\n".join(lines)


def _owner_items(grouped, standing, weekday):
    """ADR-170: the live entries only the owner can act on, one per action, newest cause first.

    A line counts when it fired in the window and is not back to OK, or — once a week, on
    STANDING_REMINDER_WEEKDAY — when it is still standing red from before.
    """
    items = {}
    for name, entry in grouped.items():
        action = owner_action_for(name)
        if action and entry.get("last_state") != "OK":
            items.setdefault(action.short, {"action": action, "signals": []})["signals"].append(
                f"{name} — {entry.get('reason') or 'no reason given'}"
            )
    if weekday == STANDING_REMINDER_WEEKDAY:
        for s in standing:
            action = owner_action_for(s["name"])
            if action and s["name"] not in grouped:
                items.setdefault(action.short, {"action": action, "signals": []})["signals"].append(
                    f"{s['name']} — still waiting on you, red for {s['age']}"
                )
    return list(items.values())


def _first_sentence(text: str) -> str:
    text = " ".join((text or "").split())
    if not text:
        return ""
    cut = text.find(". ")
    return text if cut < 0 else text[: cut + 1]


def _important_groups(standing):
    """ADR-170 amendment 2026-12-13: the important standing reds, one group per family, oldest first.

    `standing` is already sorted oldest-red first, so each group's first member is its oldest and the
    groups come out in order of their oldest red. Owner-action alarms are not listed here — they have
    their own section and its weekly reminder rule.
    """
    groups: dict[str, dict] = {}
    for s in standing:
        if not s.get("important") or owner_action_for(s["name"]):
            continue
        words = alarm_words_for(s["name"])
        if words is not None:
            key, family, condition, check = words.family, words.family, words.condition, words.check
        else:
            # An important alarm with no words still appears: its own description, else its name.
            key, family = s["name"], s["name"]
            condition = (
                _first_sentence(s.get("description", "")) or f"The alarm {s['name']} is red ({s.get('reason') or 'no reason given'})."
            )
            check = ""
        g = groups.setdefault(key, {"family": family, "condition": condition, "check": check, "members": []})
        g["members"].append(s)
    return list(groups.values())


def _lower_priority_count(standing) -> int:
    return sum(1 for s in standing if not s.get("important") and not owner_action_for(s["name"]))


def _format_owner_email(items, groups, lower_count, sweep_ok=True):
    """The one daily email: owner actions first (unchanged), then the important standing reds."""
    today = pacific_today()
    lines = []
    if items:
        first = items[0]["action"].short
        subject = f"Do: {first}" + (f" (+{len(items) - 1} more)" if len(items) > 1 else "")
        lines += [f"Life Platform — what only you can do ({today})", ""]
        for i, item in enumerate(items, 1):
            a = item["action"]
            lines.append(f"{i}. {a.do}")
            lines.append(f"   Why you: {a.why_you}")
            for sig in item["signals"]:
                lines.append(f"   Signal: {sig[:300]}")
            lines.append("")
    else:
        n = sum(len(g["members"]) for g in groups)
        subject = f"Still red: {groups[0]['family']}" + (f" (+{n - 1} more)" if n > 1 else "")
    if groups:
        n = sum(len(g["members"]) for g in groups)
        lines += [f"Still red — {n} important alarm(s) ({today})", ""]
        for i, g in enumerate(groups, 1):
            oldest = g["members"][0]
            lines.append(f"{i}. {g['condition']}")
            lines.append(f"   Red for {oldest['age']}, since {_since_pacific(oldest['since'])}.")
            names = ", ".join(m["name"] + (f" ({m['age']})" if len(g["members"]) > 1 else "") for m in g["members"])
            lines.append(f"   Alarm(s): {names}")
            if g["check"]:
                lines.append(f"   First: {g['check']}")
            lines.append(f"   Then: {SESSION_ACTION}")
            lines.append("")
    if not sweep_ok:
        lines.append("The alarm list could not be read this morning (the CloudWatch read failed), so standing alarms are not listed.")
    elif lower_count:
        lines.append(f"{lower_count} lower-priority alarm(s) are also red; they wait for the next session.")
    return subject, "\n".join(lines).rstrip()


# #5573 R3 (owner, 2026-11-29: "Email per note, next morning") — the ADR-170 amendment: this path also mails each Hevy
# form note once, the morning after (`training.form_followup`). ON in the deployed Lambda (the runtime sets
# AWS_LAMBDA_FUNCTION_NAME) and OFF anywhere else unless the switch says "on" — so a test or a laptop import never
# reaches DynamoDB. Setting FORM_FOLLOWUP_EMAIL=off on the function is the kill switch; no CDK env is needed to turn it
# on, which keeps the stack delta IAM-only (the #2834 additive gate admits it).
FORM_FOLLOWUP_SWITCH = "FORM_FOLLOWUP_EMAIL"


def _form_followup_on() -> bool:
    default = "on" if os.environ.get("AWS_LAMBDA_FUNCTION_NAME") else "off"
    return os.environ.get(FORM_FOLLOWUP_SWITCH, default).lower() == "on"


def _run_form_followups(dry_run: bool) -> dict:
    from training import form_followup

    table = boto3.resource("dynamodb", region_name=REGION).Table(os.environ.get("TABLE_NAME", "life-platform"))
    allowlist = form_followup.load_allowlist(boto3.client("s3", region_name=REGION))
    return form_followup.send_due(table, ses, sender=EMAIL_SENDER, recipient=EMAIL_RECIPIENT, dry_run=dry_run, allowlist=allowlist)


def _form_followups(dry_run: bool) -> dict | None:
    """The form follow-ups, fail-soft: a failure here is logged and reported, and the alarm digest still runs."""
    if not _form_followup_on():
        return None
    try:
        out = _run_form_followups(dry_run)
        logger.info("form_followups %s", {k: v for k, v in out.items() if k != "subjects"})
        return out
    except Exception as e:  # noqa: BLE001
        logger.error("form_followups_failed: %s", type(e).__name__)
        return {"error": type(e).__name__}


def lambda_handler(event: dict, context) -> dict:  # Phase 4.12 type hints
    dry_run = is_dry_run(event)
    try:
        form = _form_followups(dry_run)  # fail-soft on its own: the alarm digest below always runs
        out = _digest(event, dry_run)
        if form is not None:
            out["form_followups"] = form
        return out
    except Exception as e:
        logger.error("alert_digest_failed: %s", e)
        raise


def _digest(event: dict, dry_run: bool) -> dict:
    try:
        alarms = _drain_queue()
        swept = _fetch_standing_alarms()  # #2827: read-only, fail-open (None = the read failed)
        sweep_ok = swept is not None
        standing = swept or []
        if not alarms and not standing:
            logger.info("digest_empty sweep_ok=%s", sweep_ok)
            return {"statusCode": 200, "drained": 0, "standing": 0, "sent": False}

        grouped = _group_by_alarm(alarms)
        record_subject, record = _format_email(grouped, standing)
        # ADR-170: the full record is logged whole, every transition and every standing red.
        logger.info("digest_record %s\n%s", record_subject, record)

        weekday = datetime.strptime(pacific_today(), "%Y-%m-%d").weekday()
        items = _owner_items(grouped, standing, weekday)
        groups = _important_groups(standing)  # ADR-170 amendment 2026-12-13
        lower = _lower_priority_count(standing)
        base = {
            "statusCode": 200,
            "drained": len(alarms),
            "distinct": len(grouped),
            "standing": len(standing),
            "sweep_ok": sweep_ok,
            "owner_items": len(items),
            "important": sum(len(g["members"]) for g in groups),
            "lower_priority": lower,
            "record_subject": record_subject,
            "record": record,
        }
        if not items and not groups:
            logger.info(
                "digest_nothing_to_mail drained=%d distinct=%d standing=%d lower=%d", len(alarms), len(grouped), len(standing), lower
            )
            return {**base, "sent": False}
        subject, body = _format_owner_email(items, groups, lower, sweep_ok)

        guarded_send_email(
            ses,
            dry_run,
            FromEmailAddress=EMAIL_SENDER,
            Destination={"ToAddresses": [EMAIL_RECIPIENT]},
            Content={
                "Simple": {
                    "Subject": {"Data": subject, "Charset": "UTF-8"},
                    "Body": {"Text": {"Data": body, "Charset": "UTF-8"}},
                }
            },
        )
        logger.info(
            "owner_email_sent items=%d important=%d lower=%d drained=%d standing=%d sweep_ok=%s",
            len(items),
            base["important"],
            lower,
            len(alarms),
            len(standing),
            sweep_ok,
        )
        return {**base, "sent": True, "subject": subject, "body": body}
    except Exception as e:
        logger.error("alert_digest_failed: %s", e)
        raise
