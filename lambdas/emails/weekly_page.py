"""emails/weekly_page.py — the one weekly page (#6395). Built dark; the Sunday email is unchanged while it is.

THE RULING (owner, 2026-11-29, gate 3 batch 2): "one coherent weekly experience", about 400 words as an UPPER
BOUND, answering four questions: what materially changed, what remained stable, what should I do differently, is
there anything requiring my attention. It is an extension of the deterministic Sunday renderer
(``emails.sunday_what_changed``): the same ten measures, the same thresholds, the same line for each number, read
through ``classify`` so the two can never disagree about what "changed" means.

THE BLOCKS, in order, and when each is left out
  NEEDS YOU              always. The one ask he marked "not yet decided" (the same source the Sunday email reads), plus
                         anything the caller passes in ``needs_you``; "Nothing needs you this week." otherwise.
  WHAT CHANGED           always. One line per measure past its threshold, or one line saying none was.
  HELD STEADY            ONE line naming the measures that did not move. Left out when there are none.
  NOT KNOWN              a measure with no reading, and how many days carry a food log. Left out when nothing is unknown.
  WHAT TO DO DIFFERENTLY at most three asks, each from a coach whose paragraph passed every screen. Left out when
                         there is none: nothing here is written by this module.
  THE COACHES            one paragraph per coach that had something to say, one line naming the silent ones, one
                         line naming any withheld by a check. When no read is stored for the week it says so.
  A CHAPTER?             one line. It is wired to nothing yet (see the TODO on ``CHAPTER_LINE``).

THE BUDGET. ``MAX_WORDS`` is a ceiling, enforced in ``build``: when the page is over it, whole coach paragraphs are
dropped (the coach with the fewest changed measures first) and named on one line. A paragraph is never cut mid-way.

WHAT THIS VARIANT DROPS from the Sunday email (before-state 2 §5): the "two-week trial" footer, the ADVICE STATUS
lines that print the same words every week, and tool names in reader copy.

PURE: no table, no clock, no AWS, no model. Nutrition here is retrospective only (what was logged); the menu and
the shop stay in the Saturday review.
"""

from __future__ import annotations

import html as _html
import re
from typing import Any, Iterable, Optional

from common.pacific_time import parse_day_key

from emails import sunday_what_changed as swc

MAX_WORDS = 400
MAX_ASKS = 3
MAX_NEEDS_YOU = 5
MAX_NEEDS_YOU_WORDS = 30

#: How each measure is named on the one HELD STEADY line.
SHORT = {
    "weight": "weight",
    "recovery": "recovery",
    "hrv": "HRV",
    "rhr": "resting heart rate",
    "sleep": "sleep",
    "lifting": "lifting sessions",
    "steps": "steps",
    "calories": "food logged",
    "protein": "protein logged",
    "habits": "essential habits",
}

# TODO(#6395 -> batch 3): this line is a prompt and nothing else. The on-demand chapter draft ("yes" drafts one,
# "not this week" does nothing) is owned by gate 3 batch 3; until it lands no reply, link or control is attached, and
# the Wednesday draft still runs on its own schedule.
CHAPTER_LINE = "Was this a week worth a chapter?"

NOTHING_NEEDS_YOU = "Nothing needs you this week."
NO_COACH_READ = "No coach read is stored for this week."


_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’%.,-]*")


def words(text: Any) -> int:
    """Words in ``text``: tokens that start with a letter or a digit (a bullet or an arrow is not a word)."""
    return len(_WORD.findall(str(text or "")))


def _day(iso: Any) -> str:
    d = parse_day_key(str(iso or "")[:10])  # THE calendar-day parse (#3741)
    if d is None:
        return str(iso or "?")
    return f"{d.strftime('%b')} {d.day}"


def span(start: Any, end: Any) -> str:
    """'2026-03-01', '2026-03-07' -> 'Mar 1 – Mar 7'."""
    return f"{_day(start)} – {_day(end)}"


def classify(this: dict, prior: dict) -> list[dict]:
    """Pure: one row per measure of ``swc.METRICS`` with its state (changed / steady / unknown) and its line.

    The lines are the Sunday email's own (``swc.compare`` builds the same strings from the same thresholds);
    ``tests/test_weekly_page_6395.py`` holds the two equal.
    """
    rows = []
    for key, label, get, unit, dec, threshold, source in swc.METRICS:
        cur, prev = get(this or {}), get(prior or {})
        if cur is None:
            state = "unknown"
            line = f"{label}: no {source} reading this week" + ("" if prev is None else f" (last week {swc._fmt(prev, unit, dec)})")
        elif prev is None:
            state = "unknown"
            line = f"{label}: {swc._fmt(cur, unit, dec)} this week; no {source} reading last week to compare"
        else:
            state = "changed" if abs(cur - prev) >= threshold else "steady"
            line = f"{label}: {swc._fmt(prev, unit, dec)} → {swc._fmt(cur, unit, dec)} ({swc._delta(cur, prev, unit, dec)})"
        rows.append({"key": key, "label": label, "state": state, "line": line, "source": source})
    return rows


def food_note(this: dict) -> Optional[str]:
    return swc.food_log_note(this)


def _join(names: list) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _clip_words(text: str, limit: int) -> str:
    parts = str(text or "").split()
    return " ".join(parts) if len(parts) <= limit else " ".join(parts[:limit]) + " …"


def needs_you_lines(advice: dict, extra: Iterable[str] = ()) -> tuple:
    """(lines, count of things that need him). The advice read is the Sunday email's own (``emails.advice_status``)."""
    items = []
    readable = bool((advice or {}).get("readable"))
    od = (advice or {}).get("open_decision") if readable else None
    if od:
        coach = str(od.get("coach_id") or "coach").replace("_", " ")
        items.append(
            f"You marked a {coach} ask ({od.get('ask_id')}) 'not yet decided' on {_day(od.get('since'))}. "
            "Decide: act on it or decline it."
        )
    items.extend(_clip_words(x, MAX_NEEDS_YOU_WORDS) for x in extra if str(x or "").strip())
    count = len(items)
    if count > MAX_NEEDS_YOU:
        items = items[:MAX_NEEDS_YOU] + [f"And {count - MAX_NEEDS_YOU} more."]
    if not readable:
        items.append("Your recorded decisions could not be read this week, so an open one may be missing here.")
    return (items or [NOTHING_NEEDS_YOU]), count


def _coach_order(contributions: list) -> list:
    """Drop order when the page is over its budget: fewest changed measures first, then last on the page first."""
    return sorted(range(len(contributions)), key=lambda i: (int(contributions[i].get("changed") or 0), -i))


def _sections(rows: list, needs: list, note: Optional[str], coach: Optional[dict], dropped: list) -> list:
    changed = [r["line"] for r in rows if r["state"] == "changed"]
    steady = [SHORT.get(r["key"], r["label"]) for r in rows if r["state"] == "steady"]
    unknown = [r["line"] for r in rows if r["state"] == "unknown"] + ([note] if note else [])
    out = [("NEEDS YOU", needs), ("WHAT CHANGED", changed or ["Nothing moved past its threshold this week."])]
    if steady:
        line = _join(steady)
        out.append(("HELD STEADY", [line[:1].upper() + line[1:] + "."]))
    if unknown:
        out.append(("NOT KNOWN", unknown))
    if coach is None:
        out.append(("THE COACHES", [NO_COACH_READ]))
    else:
        shown = [c for c in coach["contributions"] if c["coach_id"] not in dropped]
        asks = [f"{c['ask']} ({c['name']}, {c['domain']})" for c in shown if c.get("ask")][:MAX_ASKS]
        if asks:
            out.append(("WHAT TO DO DIFFERENTLY", asks))
        lines = [f"{c['name']}, {c['domain']}: {c['paragraph']}" for c in shown]
        if coach.get("silent"):
            lines.append(f"Silent this week: {_join(list(coach['silent']))}.")
        if coach.get("withheld"):
            lines.append(f"Withheld by a check: {_join(list(coach['withheld']))}.")
        over = [c["domain"] for c in coach["contributions"] if c["coach_id"] in dropped]
        if over:
            lines.append(f"Left out to keep this page short: {_join(over)}.")
        out.append(("THE COACHES", lines or ["No coach had a measure on this page."]))
    out.append(("A CHAPTER?", [CHAPTER_LINE]))
    return out


def _text(header: str, sections: list, footer: str) -> str:
    parts = [header, ""]
    for title, lines in sections:
        parts.append(title)
        parts.extend(f"• {ln}" for ln in lines)
        parts.append("")
    parts.append("———")
    parts.append(footer)
    return "\n".join(parts)


def build(
    data: dict, advice: dict, coach_read: Optional[dict] = None, *, week_number: Optional[int] = None, needs_you: Iterable[str] = ()
) -> dict:
    """Pure: the weekly page from ``gather_all``'s data dict, ``advice_status.read``'s dict and the stored coach read.

    ``coach_read`` is ``coach.weekly_coach_read.for_page``'s dict, or None when nothing is stored for the week.
    ``needs_you`` is the seam for the daily brief's "needs you" list (#6394); nothing passes it yet.
    """
    dates = data.get("dates") or {}
    this = data.get("this") or {}
    rows = classify(this, data.get("prior") or {})
    needs, n_needs = needs_you_lines(advice, needs_you)
    note = food_note(this)
    if coach_read is not None and str(coach_read.get("week_end") or "") != str(dates.get("this_end") or ""):
        coach_read = None  # a read stored for another week is not this week's read

    this_span = span(dates.get("this_start"), dates.get("this_end"))
    header = (f"Week {week_number} · " if week_number else "") + this_span
    footer = (
        f"Compared with {span(dates.get('prior_start'), dates.get('prior_end'))}. A measure counts as changed only "
        "past its fixed threshold, and a coach writes only when one of its own measures did."
    )

    dropped: list = []
    sections = _sections(rows, needs, note, coach_read, dropped)
    text = _text(header, sections, footer)
    contribs: list = list(coach_read["contributions"]) if coach_read else []
    order = _coach_order(contribs)
    while words(text) > MAX_WORDS and len(dropped) < len(order):  # the budget: whole paragraphs, never a cut sentence
        dropped.append(contribs[order[len(dropped)]]["coach_id"])
        sections = _sections(rows, needs, note, coach_read, dropped)
        text = _text(header, sections, footer)

    n_changed = sum(1 for r in rows if r["state"] == "changed")
    lead = "nothing needs you" if not n_needs else f"{n_needs} thing{'s' if n_needs != 1 else ''} need{'' if n_needs != 1 else 's'} you"
    week = f"Week {week_number}: " if week_number else ""
    subject = f"{week}{n_changed} measure{'s' if n_changed != 1 else ''} changed; {lead}"

    esc = _html.escape
    blocks = []
    for title, lines in sections:
        items = "".join(f'<li style="margin:0 0 6px 0;">{esc(ln)}</li>' for ln in lines)
        blocks.append(
            f'<h2 style="font-size:13px;letter-spacing:.06em;color:#374151;margin:22px 0 8px 0;">{esc(title)}</h2>'
            f'<ul style="margin:0;padding-left:18px;color:#111827;font-size:15px;line-height:1.5;">{items}</ul>'
        )
    html = (
        '<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="color-scheme" content="light">'
        '</head><body style="margin:0;padding:24px;background:#ffffff;font-family:-apple-system,Arial,sans-serif;">'
        '<div style="max-width:640px;margin:0 auto;">'
        f'<p style="color:#6b7280;font-size:12px;margin:0 0 4px 0;">{esc(header)}</p>'
        + "".join(blocks)
        + f'<p style="color:#6b7280;font-size:12px;margin:28px 0 0 0;border-top:1px solid #e5e7eb;padding-top:12px;">{esc(footer)}</p>'
        "</div></body></html>"
    )
    return {
        "subject": subject,
        "text": text,
        "html": html,
        "sections": {t: list(ls) for t, ls in sections},
        "words": words(text),
        "dropped_for_length": list(dropped),
    }
