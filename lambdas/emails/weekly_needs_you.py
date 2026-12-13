"""emails/weekly_needs_you.py — the weekly page's "Needs you" once the twice-weekly narratives stop (#6395 stage 0).

THE RULING (owner, 2026-12-12, on PR #6629, ruling 3): when the twice-weekly coach narratives stop, the weekly page's
"Needs you" is fed by the existing owner-action digest items and the #6420 exception note. No new machinery.

WHY. Today the page's one source is the coach ask he marked "not yet decided" (``emails.advice_status``), and only the
narratives create coach asks, so the section would go empty when they stop (the 2026-12-11 dependency inventory). This
module is the replacement. It owns no store, no schedule, no model call and no wording of its own for an item:

  1. OWNER ACTIONS (ADR-170). The entries of ``operational.owner_actions`` whose alarm is standing in ALARM when the
     page is built: the same match (``owner_action_for``) and the same instruction (``OwnerAction.do``) the daily digest
     mails, one line per action, in the registry's order. A standing owner red is what the digest itself re-surfaces
     once a week (``STANDING_REMINDER_WEEKDAY``). A notice-only owner action (a subject on the digest queue with no
     alarm behind it) is drained by the digest and cannot be seen from here, so the page does not claim it.
  2. THE EXCEPTION NOTE'S NEEDS-YOU QUEUES (#6394/#6420). ``emails.brief_note_trial.queue_items``, called exactly as the
     note calls it, for the week's last day (the Saturday the page's week ends on): chapter drafts awaiting approval,
     queued writes awaiting a yes or no, and, Saturday being the queue's review day, habit entries to settle. The
     note's own reads, its own ``daily_note.Item`` wording and its own ranking (``daily_note.rank``). The note's food
     item is not repeated: the page's rule-based lines already state the week's food gap from the same package rule.

A chapter draft that is also standing as the chronicle-approval owner action is one step, so the note's chapter line
is dropped when that action is listed.

FAIL-SOFT, NEVER SILENT. A source that cannot be read costs its lines, and ``unread`` names it, so an empty list is
never mistaken for "nothing needs you".

OWNER-PRIVATE: read by the weekly-digest sender only (``emails.weekly_what_changed_send``), and only while
``outbound_trial.DARK[NARRATIVE_CONSUMERS_REPOINTED]`` is exactly True.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Callable, Iterable, Optional, Sequence

#: The note's chapter line and this owner action are the same step (``operational.owner_actions``).
CHAPTER_ACTION_SHORT = "approve or hold the chronicle draft"
OWNER_ACTIONS_KEY = "owner_actions"
#: How an unread source is named in the one "not read" line.
SOURCE_WORDS = {
    OWNER_ACTIONS_KEY: "owner actions",
    "chapter_draft": "chapter drafts",
    "pending_writes": "queued writes",
    "habits_to_settle": "habits to settle",
}

_logger = logging.getLogger("weekly-needs-you")


# ── pure ─────────────────────────────────────────────────────────────────────────────────────────
def owner_actions_standing(alarm_names: Iterable[str]) -> list:
    """The owner actions (``OwnerAction``) the standing alarms ask for, once each, in the registry's order."""
    from operational.owner_actions import OWNER_ACTIONS, owner_action_for

    shorts = {a.short for a in (owner_action_for(str(n)) for n in alarm_names or ()) if a is not None}
    return [a for a in OWNER_ACTIONS if a.short in shorts]


def unread_line(unread: Sequence[str]) -> str:
    """One line naming the sources not read, or '' when every source was read."""
    names = [SOURCE_WORDS.get(k, k) for k in unread or ()]
    if not names:
        return ""
    return "Not read this week: " + ", ".join(names) + ". This list may be incomplete."


def compose(alarm_names: Iterable[str], items: Sequence[Any], unread: Sequence[str] = ()) -> dict:
    """Pure: ``{"lines": [...], "unread": str}``. Owner actions first (only he can take them), then the note's items
    in the note's own order. ``items`` are ``daily_note.Item``s."""
    from intelligence import daily_note as dn

    actions = owner_actions_standing(alarm_names)
    shorts = {a.short for a in actions}
    lines = [a.do for a in actions]
    for item in dn.rank(list(items or ())):
        if item.key == "chapter_draft" and CHAPTER_ACTION_SHORT in shorts:
            continue  # the same step, already listed as the owner action
        lines.append(item.line)
    return {"lines": lines, "unread": unread_line(unread)}


def as_list(needs: dict) -> list[str]:
    """The lines a page shows, with the unread line last when there is one."""
    return list(needs.get("lines") or []) + ([needs["unread"]] if needs.get("unread") else [])


# ── the reads ────────────────────────────────────────────────────────────────────────────────────
def standing_alarm_names(cloudwatch: Any) -> list[str]:
    """Every alarm name standing in ALARM (one read-only, paginated ``describe_alarms``). Raises on a read error."""
    names: list[str] = []
    params: dict = {"StateValue": "ALARM", "AlarmTypes": ["CompositeAlarm", "MetricAlarm"]}
    while True:
        resp = cloudwatch.describe_alarms(**params)
        for a in list(resp.get("MetricAlarms") or []) + list(resp.get("CompositeAlarms") or []):
            if a.get("AlarmName"):
                names.append(str(a["AlarmName"]))
        token = resp.get("NextToken")
        if not token:
            return names
        params["NextToken"] = token


def _cloudwatch() -> Any:
    import boto3

    return boto3.client("cloudwatch", region_name=os.environ.get("AWS_REGION", "us-west-2"))


def read(
    *,
    table: Any,
    user_id: str,
    week_end: str,
    log: Callable[[str], Any],
    cloudwatch: Optional[Any] = None,
    queue_items: Optional[Callable[..., tuple]] = None,
) -> dict:
    """``compose``'s dict for the week ending ``week_end`` (YYYY-MM-DD, the Saturday). Never raises."""
    from common.pacific_time import shift_day_key

    unread: list[str] = []
    try:
        alarms = standing_alarm_names(cloudwatch if cloudwatch is not None else _cloudwatch())
    except Exception as e:  # noqa: BLE001 — unread is said, never shown as nothing
        log(f"[#6395] needs you: the standing owner actions could not be read ({type(e).__name__})")
        alarms, unread = [], [OWNER_ACTIONS_KEY]
    try:
        if queue_items is None:
            from emails import brief_note_trial

            queue_items = brief_note_trial.queue_items
        # the note's data day is the day before its run: this is the note the week's Saturday would carry
        items, unread_queues = queue_items(table, f"USER#{user_id}#SOURCE#", user_id, shift_day_key(week_end, -1), _logger)
    except Exception as e:  # noqa: BLE001
        log(f"[#6395] needs you: the exception note's queues could not be read ({type(e).__name__})")
        items, unread_queues = [], ["chapter_draft", "pending_writes", "habits_to_settle"]
    needs = compose(alarms, items, unread + list(unread_queues))
    log(
        f"[#6395] needs you: {len(needs['lines'])} line(s) from the owner actions and the exception note"
        + (" (some unread)" if needs["unread"] else "")
    )
    return needs
