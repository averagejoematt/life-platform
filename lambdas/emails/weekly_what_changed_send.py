"""emails/weekly_what_changed_send.py — the Sunday slot's trial send (#6176, item 1), beside the weekly digest.

While the outbound trial's ``SUNDAY_WHAT_CHANGED`` item is on, ``weekly_digest_lambda.lambda_handler`` hands its
Sunday slot here instead of building the Weekly Report: the same ``gather_all`` read, the same recipient, the same
replay ledger (so it never goes out twice in a week, and a mid-week rollback finds the week already recorded), and
no model call. The render is ``emails.sunday_what_changed``; the advice status is ``emails.advice_status``.

It lives beside the digest rather than inside it so the digest does not grow past its module-size baseline (#1665).
Every dependency the digest owns (its table, SES client, gather and ledger write) is passed in.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Optional

from common import outbound_trial
from common.constants import EXPERIMENT_START_DATE
from common.send_guard import guarded_send_email

from emails import advice_status, sunday_what_changed


def week_number(this_end: str) -> Optional[int]:
    """The experiment week ``this_end`` falls in (1-based), or None before genesis / on a bad date."""
    try:
        days = (datetime.strptime(this_end, "%Y-%m-%d").date() - datetime.strptime(EXPERIMENT_START_DATE, "%Y-%m-%d").date()).days
    except (TypeError, ValueError):
        return None
    return days // 7 + 1 if days >= 0 else None


def build(data: dict, *, table: Any, user_id: str) -> dict:
    """The Sunday email from ``gather_all``'s data dict (no send)."""
    dates = data["dates"]
    advice = advice_status.read(table, user_id, dates["this_start"], dates["this_end"], dates["prior_start"], dates["prior_end"])
    return sunday_what_changed.build(data, advice, week_number=week_number(dates["this_end"]))


def build_page(data: dict, *, table: Any, user_id: str) -> dict:
    """The weekly page (#6395) from the same data dict: the same advice read, plus the stored coach read (no send)."""
    from coach import weekly_coach_read

    from emails import weekly_page

    dates = data["dates"]
    advice = advice_status.read(table, user_id, dates["this_start"], dates["this_end"], dates["prior_start"], dates["prior_end"])
    coach = weekly_coach_read.read(table, dates["this_end"])
    return weekly_page.build(data, advice, coach, week_number=week_number(dates["this_end"]))


COACH_READ_MODE = "weekly_coach_read"


def is_coach_read(event: Any) -> bool:
    """Whether this invocation asks for the weekly coach generation (#6395) instead of the Sunday send."""
    return isinstance(event, dict) and event.get("mode") == COACH_READ_MODE


def coach_read(event: dict, *, gather: Callable[[], Any], table: Any, log: Callable[[str], Any]) -> dict:
    """The ``{"mode": "weekly_coach_read"}`` door: ONE weekly coach generation, stored for the weekly page.

    Dark until ``outbound_trial.DARK[WEEKLY_COACH_READ]`` is exactly True: before that it logs one line and returns
    without a read or a model call. No schedule row invokes it; ``dry_run`` runs it without writing the row.
    """
    if not outbound_trial.is_live(outbound_trial.WEEKLY_COACH_READ):
        log("[#6395] weekly coach read is built dark (outbound_trial.DARK): no read, no model call, nothing stored")
        return {"statusCode": 200, "body": "Weekly coach read is dark — nothing generated."}
    from coach import weekly_coach_read

    result = gather()
    if result is None or result[0] is None:
        return {"statusCode": 500, "body": "Failed to gather data"}
    out = weekly_coach_read.run(result[0], table=table, persist=not event.get("dry_run"))
    out.pop("row", None)  # the row holds the coaches' words; the response and the log carry counts only
    log(f"[#6395] weekly coach read: {out}")
    return {"statusCode": 200 if out.get("status") != "error" else 500, "body": f"Weekly coach read: {out.get('status')}"}


def send(
    dry_run: bool,
    period_key: str,
    *,
    gather: Callable[[], Any],
    table: Any,
    ses: Any,
    sender: str,
    recipient: str,
    user_id: str,
    record: Callable[[Any, str, str], Any],
    ledger_name: str,
    log: Callable[[str], Any],
) -> dict:
    """Send the one Sunday email in the Weekly Report's slot. Returns the Lambda response."""
    log("[#6176] outbound trial: the Sunday slot sends 'what changed and what matters', not the Weekly Report")
    result = gather()
    if result is None or result[0] is None:
        return {"statusCode": 500, "body": "Failed to gather data"}
    page = outbound_trial.is_live(outbound_trial.WEEKLY_PAGE)  # #6395: built dark; off = the email below, unchanged
    email = (build_page if page else build)(result[0], table=table, user_id=user_id)
    guarded_send_email(
        ses,
        dry_run,
        FromEmailAddress=sender,
        Destination={"ToAddresses": [recipient]},
        Content={
            "Simple": {
                "Subject": {"Data": email["subject"], "Charset": "UTF-8"},
                "Body": {
                    "Text": {"Data": email["text"], "Charset": "UTF-8"},
                    "Html": {"Data": email["html"], "Charset": "UTF-8"},
                },
            }
        },
        ConfigurationSetName="life-platform-emails",
        EmailTags=[{"Name": "message_type", "Value": "weekly_page" if page else "weekly_what_changed"}],
    )
    if not dry_run:
        record(table, ledger_name, period_key)
    outbound_trial.sent(outbound_trial.SUNDAY_WHAT_CHANGED, "weekly-digest", log=log, dry_run=bool(dry_run), subject=email["subject"])
    log("DRY_RUN, not sent." if dry_run else f"Sent (what changed): {email['subject']}")
    return {"statusCode": 200, "body": "What-changed email generated (DRY_RUN, not sent)." if dry_run else "What-changed email sent."}
