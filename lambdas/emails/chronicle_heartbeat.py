"""emails/chronicle_heartbeat.py — which installment the delivery heartbeat asks about, and the missed-week record (#6664).

Owner decisions, 2026-12-13 (#6664 items 4 and 5): a legitimate hold explains only the installment it belongs to; a
missing week is recorded explicitly and never fabricated; a budget hard stop that blocks generation is recorded and made
visible through an existing owner notification path.

THE WEEK THE HEARTBEAT ASKS ABOUT
  A Wednesday run covers the seven days ending yesterday and stores the installment under that window's last day
  (``common.content_cadence.installment_window``, the one statement of the window ``chronicle_data`` gathers by).
  ``expected_week_end(now)`` is that key for the latest scheduled run at or before ``now``
  (``content_cadence.last_scheduled_run``): from Wednesday 08:00 PT until the next Wednesday 08:00 PT it names the
  Tuesday just ended. A draft written by this Wednesday's run is therefore this week's hold, at the 08:10 cron and on
  any later approve-invoke; a draft from an earlier week is not.

THE MISSED-WEEK RECORD
  ``USER#<id>#SOURCE#chronicle`` / ``MISSED#<week end>``. It holds the week, why it was missed and when that was
  detected — no title, no text, no figures. It is written once (``attribute_not_exists(sk)``), never when a visible
  ``DATE#`` row exists for that week, and never updated or deleted afterwards. A real installment for the same week is
  a different key, so the record can neither block nor overwrite one.

  Why a key shape and not a status flag on a ``DATE#`` row: every reader of installments selects by ``DATE#`` — a
  ``BETWEEN DATE#a AND DATE#b`` range, ``begins_with(sk, "DATE#")``, or a ``get_item`` on ``DATE#<d>`` — and
  ``MISSED#`` sorts outside every one of those, so no installment reader can be handed a record without a code change.
  The one whole-partition reader (``web.ask_retrieval.coverage_gaps``) keeps only ``DATE#`` keys with
  ``status == "published"``. A flag on a ``DATE#`` row would instead need every one of those readers, and every future
  one, to remember to filter it. Belt and braces: the record's ``status`` is ``missed``, never ``published`` or
  ``draft``, so a reader that defaults a missing status to published still cannot take it for an installment.
  ``tests/test_chronicle_missed_week_6664.py`` proves the invisibility against each reader's real query shape.

  Writers: the generator (``wednesday_chronicle_lambda``) when the budget hard stop or a failure ends the run without
  an installment; the delivery heartbeat (``chronicle_email_sender_lambda``) when, after the generation window has
  closed, the week has neither an installment nor a record. Both use ``update_item`` — the sender's role grants
  ``UpdateItem`` on the table and no ``PutItem`` outside its status partition, and no new permission is needed.
  The record carries no write-time experiment stamp: the sender's role has no experiment-cycle read. A restart's
  tagger and wipe still date it from its key, like every other row in the partition.

  No past week is ever recorded automatically: the heartbeat records only the single week whose generation window
  closed most recently. A historical gap is recorded, if at all, by an explicit owner-authorized command.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from common.content_cadence import installment_window, last_scheduled_run

MISSED_PREFIX = "MISSED#"
RECORD_TYPE = "missed_installment"
MISSED_STATUS = "missed"

#: Why a week was missed. The owner's three: the budget hard stop, a generation failure, or no generation at all.
BUDGET_HARD_STOP = "budget_hard_stop"
GENERATION_FAILED = "generation_failed"
NOT_GENERATED = "not_generated"
REASONS = (BUDGET_HARD_STOP, GENERATION_FAILED, NOT_GENERATED)

#: Plain words for each reason (the session pre-flight prints these).
REASON_WORDS = {
    BUDGET_HARD_STOP: "not written: the AI budget hard stop (tier 3) stopped generation",
    GENERATION_FAILED: "not written: the generator ran and stored no installment (an error, or an automatic check withheld the text)",
    NOT_GENERATED: "not written: no installment and no generator record for the week (the generator did not run or died mid-run)",
}

#: How long after the scheduled 08:00 PT start a run may still be writing the week: the Lambda ceiling is 15 minutes
#: and Lambda's two async retries of a failed run land within about 50 minutes. Only after this does an absent row
#: mean "not generated" rather than "still being written".
GENERATION_GRACE = timedelta(hours=1)

#: The heartbeat's metric for a sanctioned hold (chronicle_email_sender_lambda.PAUSED_METRIC_NAME). Repeated here,
#: not imported, so the generator does not import the sender; tests pin the two equal.
METRIC_NAMESPACE = "LifePlatform/Email"
PAUSED_METRIC_NAME = "ChroniclePaused"


def expected_week_end(now: datetime) -> str:
    """The ``DATE#`` key (YYYY-MM-DD) of the installment the latest scheduled run at or before ``now`` writes."""
    return installment_window(last_scheduled_run(now))[1].isoformat()


def due_week_end(now: datetime) -> str:
    """The latest week whose generation window has closed — the only week an absent row can be called not generated."""
    return expected_week_end(now - GENERATION_GRACE)


def missed_key(week_end: str) -> str:
    return f"{MISSED_PREFIX}{week_end}"


def _visible(item: Optional[dict]) -> bool:
    from experiment.phase_filter import singleton_visible

    return bool(item) and singleton_visible(item)


def installment_row(table, pk: str, week_end: str) -> Optional[dict]:
    """The visible ``DATE#<week_end>`` row, or None. A tombstoned (non-current phase) row is history, not this week's.

    Raises on a read error: the caller decides the fail direction."""
    item = table.get_item(Key={"pk": pk, "sk": f"DATE#{week_end}"}).get("Item")
    return item if _visible(item) else None


def record_missed(
    table,
    pk: str,
    week_end: str,
    reason: str,
    *,
    detail: str = "",
    detected_by: str,
    week_number: Any = None,
    now: Optional[datetime] = None,
    log: Callable[[str], None] = print,
) -> str:
    """Write the ``MISSED#<week_end>`` record once. Never raises; returns what happened.

    ``recorded`` · ``already_recorded`` (a record exists: the first one stands) · ``installment_exists`` (a visible
    ``DATE#`` row exists for the week, so nothing was missed) · ``unreadable`` (the installment read failed, so absence
    is unproven and nothing is written) · ``failed`` (the write itself failed)."""
    if reason not in REASONS:
        raise ValueError(f"unknown missed-week reason {reason!r}")
    try:
        if installment_row(table, pk, week_end) is not None:
            return "installment_exists"
    except Exception as e:  # noqa: BLE001 — absence unproven: write nothing
        log(f"[missed-week] installment read for {week_end} failed ({type(e).__name__}) — no record written")
        return "unreadable"
    when = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    values: dict = {
        ":rt": RECORD_TYPE,
        ":st": MISSED_STATUS,
        ":we": week_end,
        ":r": reason,
        ":d": str(detail or "")[:200],
        ":at": when,
        ":by": detected_by,
    }
    expr = "SET record_type = :rt, #s = :st, week_end = :we, reason = :r, detail = :d, detected_at = :at, detected_by = :by"
    if week_number is not None:
        from decimal import Decimal

        try:
            values[":wn"] = Decimal(int(week_number))
            expr += ", week_number = :wn"
        except (TypeError, ValueError):
            pass
    try:
        table.update_item(
            Key={"pk": pk, "sk": missed_key(week_end)},
            UpdateExpression=expr,
            ConditionExpression="attribute_not_exists(sk)",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues=values,
        )
    except Exception as e:  # noqa: BLE001 — a record write never fails the run
        if "ConditionalCheckFailed" in type(e).__name__ or "ConditionalCheckFailed" in str(e):
            return "already_recorded"
        log(f"[missed-week] record for {week_end} NOT written ({type(e).__name__}: {e})")
        return "failed"
    log(f"[missed-week] recorded {week_end}: {reason}" + (f" ({detail})" if detail else ""))
    return "recorded"


def emit_draft_hold(week_num: Any, date_str: str, *, log: Callable[[str], None] = print, cw=None) -> None:
    """The generator's half of the heartbeat: a draft it just stored is this week's sanctioned hold.

    The sender's 08:10 cron can run before a slow generation finishes (the desk takes 4-12 minutes); without this
    datapoint a draft stored at 08:12 would go unseen until the next week and the heartbeat would page over a
    legitimate hold. Fail-soft: a lost datapoint makes the heartbeat more likely to page, never less."""
    try:
        if cw is None:
            import os

            import boto3

            cw = boto3.client("cloudwatch", region_name=os.environ.get("AWS_REGION", "us-west-2"))
        cw.put_metric_data(
            Namespace=METRIC_NAMESPACE,
            MetricData=[{"MetricName": PAUSED_METRIC_NAME, "Value": 1.0, "Unit": "Count"}],
        )
        log(f"[dead-man] {PAUSED_METRIC_NAME}=1 (week {week_num} drafted {date_str}, awaiting the owner's approval)")
    except Exception as e:  # noqa: BLE001
        log(f"[dead-man] {PAUSED_METRIC_NAME} emit failed (non-fatal): {type(e).__name__}")
