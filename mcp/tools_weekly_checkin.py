"""mcp/tools_weekly_checkin.py — the owner's door to the Sunday check-in: read it, preview it, answer it (#6484). OWNER-ONLY.

ONE tool, three actions, over the owner-only `weekly_checkin` partition (`training.weekly_checkin_store`):
  read     (default) the newest Sunday's stored check-in, his answer if any, and the bullet the plan card leads with
  preview  the check-in computed live for the coming Sunday (or a given `saturday`) — reads only, writes nothing
  answer   his yes/no, verbatim ("yes 1, no 2", "yes", "no"): recorded once as DECISION#<sunday>, and each yes binds
           (the titration's own step on its record in proposal mode; every other lever into next week's coach context)

Why a tool and not a view: the record is owner-only by the 2026-11-30 design approval (never published) and the answer is
a WRITE, so it must not ride `get_may_tracker` (a read verb) or any tool a reader surface or narrative path calls
(docs/MCP_TOOL_AUDIT.md, the #5073 / #5575 precedent). `tests/test_weekly_checkin_6484.py` holds that no
`lambdas/web/` or `lambdas/emails/` module imports it.
"""

from __future__ import annotations

from typing import Any

from common.pacific_time import pacific_today

MANAGE_WEEKLY_CHECKIN_DESCRIPTION = (
    "OWNER-ONLY. The Sunday-morning transformation check-in (#6484): ONE weekly read over data through Saturday — the "
    "28-day pace against the band (shown as in / above / below, never a weight), steps, food, protein, strength, recovery "
    "and body composition — and AT MOST TWO lever changes for his yes or no. action='read' (default): the newest Sunday's "
    "check-in, his answer if recorded, and `bullet` — the ONE plan-card line ('Week read: … Proposed: ① … ② … Reply "
    "yes/no'). action='answer': pass his reply VERBATIM as `answer`; it is recorded once and each yes binds into next "
    "week (a no or no answer changes nothing). action='preview': computes the coming Sunday's check-in live, writes "
    "nothing. Never proposes a deload; never quoted on the site or in an email."
)

MANAGE_WEEKLY_CHECKIN_INPUT = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["read", "preview", "answer"], "description": "read (default) | preview | answer"},
        "answer": {"type": "string", "description": "action=answer: his reply verbatim, e.g. 'yes 1, no 2', 'yes', 'no'."},
        "sunday": {"type": "string", "description": "action=answer/read: the check-in's Sunday (YYYY-MM-DD); default the newest."},
        "saturday": {"type": "string", "description": "action=preview: read through this Saturday (YYYY-MM-DD); default the coming one."},
    },
    "required": [],
}

PRIVACY = "owner-only: the pace, the band and every lever stay off the site and out of email"


def _view(envelope: dict[str, Any]) -> dict[str, Any]:
    row = envelope.get("row") or {}
    keep = ("sunday", "read_through", "rule", "week_read", "bullet", "levers", "facts", "unknowns", "titration_mode", "read_errors")
    return {**{k: v for k, v in envelope.items() if k not in ("row",)}, "checkin": {k: row.get(k) for k in keep} if row else None}


def tool_manage_weekly_checkin(args: dict[str, Any] | None) -> dict[str, Any]:
    from training import weekly_checkin as wc, weekly_checkin_store as store

    from mcp import core

    args = args or {}
    action = str(args.get("action") or "read").strip().lower()
    today = pacific_today()
    if action == "preview":
        from mcp import weekly_checkin_leg

        saturday = str(args.get("saturday") or wc.shift(wc.checkin_sunday(today), -1))[:10]
        row = weekly_checkin_leg.compute(saturday)
        return {"action": "preview", "written": False, "checkin": row, "privacy": PRIVACY}
    if action == "answer":
        words = str(args.get("answer") or "").strip()
        sunday = str(args.get("sunday") or wc.expected_sunday(today))[:10]
        try:
            got = store.record_answer(core.table, sunday, words, today)
        except ValueError as e:
            return {"action": "answer", "outcome": "unreadable", "error": str(e), "detail": "nothing was recorded; no answer = no change"}
        return {"action": "answer", **got, "privacy": PRIVACY}
    if action != "read":
        return {"error": f"unknown action {action!r}: read | preview | answer"}
    if args.get("sunday"):
        sunday = str(args["sunday"])[:10]
        env = {
            "state": "measured",
            "sunday": sunday,
            "row": store.read_row(core.table, sunday),
            "decision": store.read_decision(core.table, sunday),
        }
        if env["row"] is None:
            env["state"] = "absent"
    else:
        env = store.latest(core.table, today)
    return {"action": "read", **_view(env), "privacy": PRIVACY, "version": wc.CHECKIN_VERSION}
