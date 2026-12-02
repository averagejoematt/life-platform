"""form_email.py — the form follow-up email itself: answer first, phone-first HTML, plain-text twin (#6497).

`training.form_followup` decides WHICH notes are mailed and WHEN (the next morning, once); this module decides what the
email SAYS and how it looks. Owner feedback 2026-12-01: "aesthetically a lot better, more informative, and direct links
rather than search queries". One email covers one exercise and every one of its notes due that morning:

  1. the ANSWER to his newest note, one direct sentence (`training.form_answers` — a fixed symptom -> fix table, no model),
     with his note quoted small beneath it; an older note due the same morning gets its own answer + quote below;
  2. a repeat call-out when this is a second or later form note on the lift (it is on the next coach session's list);
  3. NEXT SESSION: two or three cues, and the one cue his next Hevy note for this lift carries;
  4. what he should feel, and when to stop or go lighter;
  5. WATCH: verified videos from the approved channels (`training.form_video_library`), or a channel search link that
     says it is a search;
  6. the general-guidance label — nothing here has seen him lift.

The HTML is a single centred card with inline styles only, in the palette of the compact Morning Brief
(`content.brief_compact.CARD_STYLES`) so his inbox reads as one product; the text part is DERIVED from the same HTML
(`common.reader_email.html_to_text`), so the two can never say different things. Pure: no I/O beyond the static tables.
"""

from __future__ import annotations

from typing import Any

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_ORDINALS = {2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth"}
FOOTER_CADENCE = "One email per exercise, the morning after your note (your ruling, 29 Nov). Reply in a coach session to go further."


def short_day(day: str) -> str:
    """'2026-11-29' -> '29 Nov' (the key back unchanged when it does not parse)."""
    try:
        y, m, d = str(day)[:10].split("-")
        return f"{int(d)} {_MONTHS[int(m) - 1]}"
    except (ValueError, IndexError):
        return str(day)


def _styles() -> dict[str, str]:
    from content.brief_compact import CARD_STYLES

    s = dict(CARD_STYLES)
    s.update(
        {
            "title": "font-size:20px;font-weight:700;line-height:1.3;margin:0 0 14px;color:#111827;",
            "quote": "font-size:13px;line-height:1.45;color:#6b7280;margin:0 0 16px;padding-left:10px;border-left:3px solid #e5e7eb;",
            "flag": "font-size:14px;line-height:1.45;margin:4px 0 14px;padding:8px 12px;background:#f3f4f6;border-radius:6px;color:#374151;",
            "li": "font-size:15px;line-height:1.5;margin:0 0 8px;",
            "hevy": "font-size:14px;line-height:1.45;margin:0 0 10px;padding:8px 12px;background:#f3f4f6;border-radius:6px;",
            "btn": "display:block;padding:12px 14px;margin:0 0 8px;border:1px solid #d1d5db;border-radius:8px;text-decoration:none;"
            "color:#111827;",
            "btn_title": "font-size:15px;font-weight:600;line-height:1.35;color:#1d4ed8;",
            "btn_sub": "font-size:12px;line-height:1.4;color:#6b7280;",
            "foot": "font-size:12px;line-height:1.45;color:#6b7280;margin:18px 0 0;border-top:1px solid #e5e7eb;padding-top:12px;",
        }
    )
    return s


def _esc(text: Any) -> str:
    from content.brief_format import esc

    return esc(str(text if text is not None else ""))


def repeat_line(row: dict, rows: list[dict]) -> str:
    """ "This is the third form note on <exercise> since 13 Nov (13 Nov, 20 Nov, 27 Nov)." or "" for a first note."""
    from training.note_requests import repeat_of

    rep = repeat_of(row, rows)
    if not rep:
        return ""
    count = int(rep["count"])
    nth = _ORDINALS.get(count, f"{count}th")
    when = ", ".join(short_day(d) for d in rep["dates"])
    return f"This is the {nth} form note on {row.get('exercise_name')} since {short_day(rep['since'])} ({when})."


def _quote(row: dict) -> str:
    lines = [ln.strip() for ln in str(row.get("note_raw") or "").strip().splitlines() if ln.strip()]
    return "<br>".join(_esc(ln) for ln in lines)


def _link_html(lk: dict, exercise: str, s: dict[str, str]) -> str:
    if lk["kind"] == "video":
        title, sub = f"▶ {lk['title']}", f"{lk['channel']} · video"
    else:
        title, sub = f"Search {lk['channel']} for “{exercise}”", "a channel search — no verified video for this lift yet"
    return (
        f'<a data-link="{lk["kind"]}" href="{_esc(lk["url"])}" style="{s["btn"]}">'
        f'<div style="{s["btn_title"]}">{_esc(title)}</div><div style="{s["btn_sub"]}">{_esc(sub)}</div></a>'
    )


def _frame(body: str, preheader: str, s: dict[str, str]) -> str:
    from common.reader_email import preheader_html

    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="color-scheme" content="light"><title>Form follow-up</title></head>'
        f'<body style="{s["outer"]}">{preheader_html(preheader)}'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="{s["outer"]}"><tr>'
        '<td align="center" style="padding:12px 8px;">'
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="{s["card"]}"><tr>'
        f'<td style="{s["pad"]}">{body}</td></tr></table></td></tr></table></body></html>'
    )


def _answers_html(answered: list[tuple[dict, dict]], s: dict[str, str]) -> str:
    """The newest note's answer LEADS (the first thing an 8 am phone shows), its note quoted beneath it. Each older note due
    the same morning follows as its own block — the note FIRST, then its answer — so no answer sits under the other note."""
    (row, ans), rest = answered[0], answered[1:]
    day = _esc(short_day(row.get("date")))
    out = f'<p data-answer="{_esc(ans["symptom"])}" style="{s["lead"]}">{_esc(ans["answer"])}</p>'
    out += f'<p data-note="{_esc(row.get("date"))}" style="{s["quote"]}">You wrote, {day}: {_quote(row)}</p>'
    for row, ans in rest:
        out += f'<p style="{s["h"]}">Your earlier note, {_esc(short_day(row.get("date")))}</p>'
        out += f'<p data-note="{_esc(row.get("date"))}" style="{s["quote"]}">You wrote: {_quote(row)}</p>'
        out += f'<p data-answer="{_esc(ans["symptom"])}" style="{s["p"]}font-weight:600;">{_esc(ans["answer"])}</p>'
    return out


def _plan_html(top: dict, s: dict[str, str]) -> str:
    out = ""
    if top["cues"]:
        out += f'<p style="{s["h"]}">Next session</p>'
        out += "".join(f'<p data-cue="" style="{s["li"]}"><b>{i}.</b> {_esc(c)}</p>' for i, c in enumerate(top["cues"], 1))
    if top["note_cue"]:
        out += f'<p data-hevy-cue="" style="{s["hevy"]}">Your next Hevy note for this lift carries: <b>{_esc(top["note_cue"])}</b></p>'
    if top["feel"]:
        out += f'<p style="{s["h"]}">What you should feel</p><p style="{s["p"]}">{_esc(top["feel"])}</p>'
    if top["stop"]:
        out += f'<p style="{s["h"]}">Stop or go lighter</p><p style="{s["p"]}">{_esc(top["stop"])}</p>'
    return out


def render_group(group: list[dict], rows: list[dict], allowlist: dict, library: dict, today: str = "") -> dict:
    """{subject, html, text, answered, note_cue, symptoms} for one exercise's notes due this morning (newest first)."""
    from common.reader_email import html_to_text

    from training import form_answers, form_video_library
    from training.note_requests import GENERAL_GUIDANCE_LABEL

    s = _styles()
    group = sorted(group, key=lambda r: (str(r.get("date") or ""), str(r.get("sk") or "")), reverse=True)
    newest = group[0]
    exercise = str(newest.get("exercise_name") or newest.get("template_id") or "this exercise")
    answered = [(r, form_answers.answer(exercise, str(r.get("note_raw") or ""))) for r in group]
    top = answered[0][1]
    head = "Form follow-up" + (f" · {short_day(today)}" if today else "")
    body = f'<p style="{s["head"]}">{_esc(head)}</p><p style="{s["title"]}">{_esc(exercise)}</p>'
    body += _answers_html(answered, s)
    body += _plan_html(top, s)
    rep = repeat_line(newest, rows)  # a fact, not a warning: neutral, after the plan
    if rep:
        body += f'<p data-repeat="" style="{s["flag"]}">{_esc(rep)} It is on the list for your next coach session.</p>'
    links = form_video_library.links_for(exercise, str(newest.get("template_id") or ""), allowlist, library)
    if links:
        body += f'<p style="{s["h"]}">Watch</p>' + "".join(_link_html(lk, exercise, s) for lk in links)
    body += f'<p style="{s["foot"]}">{_esc(GENERAL_GUIDANCE_LABEL)} Nothing here has seen you lift.<br>{_esc(FOOTER_CADENCE)}</p>'
    html = _frame(body, top["answer"], s)
    dates = " + ".join(short_day(r.get("date")) for r in reversed(group))
    subject = f"Form follow-up: {exercise} (your {dates} note{'s' if len(group) > 1 else ''})"
    return {
        "subject": subject,
        "html": html,
        "text": html_to_text(html),
        "answered": any(a["answered"] for _, a in answered),
        "note_cue": top["note_cue"],
        "symptoms": [a["symptom"] for _, a in answered],
        "links": [lk["kind"] for lk in links],
    }
