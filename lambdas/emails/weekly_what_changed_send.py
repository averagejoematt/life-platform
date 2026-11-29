"""emails/weekly_what_changed_send.py — the Sunday slot's trial send (#6176, item 1), beside the weekly digest.

While the outbound trial's ``SUNDAY_WHAT_CHANGED`` item is on, ``weekly_digest_lambda.lambda_handler`` hands its
Sunday slot here instead of building the Weekly Report: the same ``gather_all`` read, the same recipient, the same
replay ledger (so it never goes out twice in a week, and a mid-week rollback finds the week already recorded), and
no model call. The render is ``emails.sunday_what_changed``; the advice status is ``emails.advice_status``.

BUILT DARK (#6395): while ``outbound_trial.DARK[WEEKLY_INTEGRATED]`` is exactly True, the same slot sends the ONE
integrated weekly mail instead (``emails.weekly_assessment_mail``; one model call, two at most, with the rule-based
weekly as its fallback). Off, which is the committed state, nothing below changes by a byte. If that path cannot build
a mail at all, the email described above goes out with one line saying so: the slot never skips silently.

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


#: The one line the previous Sunday format carries when the assessment mail was live and could not be built.
ASSESSMENT_FAILED_NOTE = (
    "The weekly assessment could not be built this week, so this is the earlier Sunday format. Nothing was skipped silently."
)


def assessment_email(*, table: Any, user_id: str, context: Any, log: Callable[[str], Any]) -> Optional[tuple]:
    """(mail, recorder) for the integrated weekly assessment (#6395), or None when it could not be built.

    Called only while ``outbound_trial.DARK[WEEKLY_INTEGRATED]`` is exactly True. The model work is bounded by the
    time the invocation has left, so a slow model costs the assessment and never the mail."""
    import time

    from common.pacific_time import pacific_now

    from emails import weekly_assessment_mail

    try:
        advice = advice_status.read(table, user_id, *_assessment_window())
        left = context.get_remaining_time_in_millis() / 1000.0 if hasattr(context, "get_remaining_time_in_millis") else None
        return weekly_assessment_mail.prepare(
            table=table,
            user_id=user_id,
            now=pacific_now(),
            needs_you=weekly_assessment_mail.needs_you_from_advice(advice),
            deadline=None if left is None else time.monotonic() + left,
        )
    except Exception as e:  # noqa: BLE001 — never a silent skip: the earlier Sunday format goes out, saying why
        log(f"[#6395] weekly assessment could not be built ({type(e).__name__}: {e}); sending the earlier Sunday format")
        return None


def shadow(*, table: Any, user_id: str, context: Any, log: Callable[[str], Any]) -> str:
    """The shadow trial's step (#6395, owner approval 2026-11-29): AFTER the Sunday email is sent and recorded, build
    the week's rule-based weekly and one model reading and STORE them; send nothing. OFF unless the owner's switch row
    says shadow and today is one of its six Sundays. Whatever happens in here, the caller returns success: the email
    went, the ledger says so, and a failure in here is a log line and a row."""
    try:
        import time

        from common.pacific_time import pacific_now

        from emails import weekly_assessment_mail

        left = context.get_remaining_time_in_millis() / 1000.0 if hasattr(context, "get_remaining_time_in_millis") else None
        deadline = None if left is None else time.monotonic() + left
        return weekly_assessment_mail.shadow_run(table=table, user_id=user_id, now=pacific_now(), deadline=deadline, log=log)
    except Exception as e:  # noqa: BLE001 — belt and braces: nothing in the shadow step may reach the sender's result
        log(f"[#6395] shadow step failed and was swallowed ({type(e).__name__}: {e})")
        return f"failed: {type(e).__name__}"


def _assessment_window() -> tuple:
    from datetime import timedelta

    from common.pacific_time import pacific_now

    from emails import weekly_assessment_mail

    end = weekly_assessment_mail.as_of_for(pacific_now()).date() - timedelta(days=1)
    start, prior_end = end - timedelta(days=6), end - timedelta(days=7)
    return start.isoformat(), end.isoformat(), (prior_end - timedelta(days=6)).isoformat(), prior_end.isoformat()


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
    context: Any = None,
) -> dict:
    """Send the one Sunday email in the Weekly Report's slot. Returns the Lambda response."""
    assessed = None
    live = outbound_trial.is_live(outbound_trial.WEEKLY_INTEGRATED)  # #6395: built dark; off = everything below, unchanged
    if live:
        assessed = assessment_email(table=table, user_id=user_id, context=context, log=log)
    if assessed is not None:
        email, after_send = assessed
        log(f"[#6395] the Sunday slot sends the weekly assessment: {email['result']}")
    else:
        log("[#6176] outbound trial: the Sunday slot sends 'what changed and what matters', not the Weekly Report")
        result = gather()
        if result is None or result[0] is None:
            return {"statusCode": 500, "body": "Failed to gather data"}
        email, after_send = build(result[0], table=table, user_id=user_id), None
        if live:  # the assessment was live and failed: the earlier format goes out and says so
            email = {
                **email,
                "text": ASSESSMENT_FAILED_NOTE + "\n\n" + email["text"],
                "html": email["html"].replace("<h2 ", f'<p style="color:#374151;font-size:13px;">{ASSESSMENT_FAILED_NOTE}</p><h2 ', 1),
            }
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
        EmailTags=[{"Name": "message_type", "Value": "weekly_assessment" if assessed is not None else "weekly_what_changed"}],
    )
    if not dry_run:
        record(table, ledger_name, period_key)
        if after_send is not None:
            try:
                after_send()  # the mail went: only now is what it said "said" (#6395)
            except Exception as e:  # noqa: BLE001 — the mail is out; a lost row restates the history item, the safe direction
                log(f"[#6395] weekly assessment row not written ({type(e).__name__}: {e})")
    outbound_trial.sent(outbound_trial.SUNDAY_WHAT_CHANGED, "weekly-digest", log=log, dry_run=bool(dry_run), subject=email["subject"])
    log("DRY_RUN, not sent." if dry_run else f"Sent (what changed): {email['subject']}")
    if not dry_run and not live:
        shadow(table=table, user_id=user_id, context=context, log=log)  # after the send and its ledger row; never raises
    return {"statusCode": 200, "body": "What-changed email generated (DRY_RUN, not sent)." if dry_run else "What-changed email sent."}
