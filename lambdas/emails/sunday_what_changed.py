"""emails/sunday_what_changed.py — the Sunday "what changed and what matters" owner email (#6176, item 1).

THE RULING (owner, 2026-11-22, section 9): one Sunday communication replaces the Sunday Weekly Report and the Monday
Compass. It carries AT MOST one decision, what changed this week against last, and an advice-status section that
reads honestly. One direct analytical voice — no board, no named coaches, no model call: every sentence below is
built by code from numbers already read by the weekly digest's ``gather_all``.

RULES THE RENDER KEEPS
  * at most one decision; when there is none it says "Nothing new needs you this week";
  * a metric with no reading in a week says so — it is listed under UNKNOWN, never shown as 0;
  * "changed" means the week-on-week move is at least the metric's stated threshold (``METRICS``); everything else is
    "did not change", with both numbers shown, so the reader can disagree with the threshold;
  * advice status comes ONLY from ``emails.advice_status`` (what he recorded); nothing is inferred from sensor,
    training or food data, and an empty record reads "not recorded";
  * no calorie target is stated: the owner has that question open (ruling 2026-11-22 section 10), so the food line
    reports what was logged and nothing about a target;
  * food means cover COMPLETE days only (#6401, ``health.nutrition_logging.day_state`` — the extractor applies it):
    a week under the stated minimum of complete days has no mean, says how many complete days it has, and is never
    compared; the count line says "complete days" because that is what it counts.

PURE: no table, no clock, no AWS. ``build(data, advice)`` returns ``{"subject", "text", "html"}``.
"""

from __future__ import annotations

import html as _html
from typing import Any, Callable, Optional

#: (key, label, getter, unit, decimals, threshold, source) — one row per metric. A getter reads one week's block.
Getter = Callable[[dict], Optional[float]]


def _g(*path: str) -> Getter:
    def get(week: dict) -> Optional[float]:
        cur: Any = week
        for p in path:
            if not isinstance(cur, dict):
                return None
            cur = cur.get(p)
        try:
            return None if cur is None else float(cur)
        except (TypeError, ValueError):
            return None

    return get


def _workouts(week: dict) -> Optional[float]:
    w = week.get("mf_workouts")
    if not isinstance(w, dict):
        return None
    return float(w.get("workout_count") or 0)


METRICS: tuple = (
    ("weight", "Weight (weekly mean)", _g("withings", "weight_avg"), " lb", 1, 1.0, "Withings"),
    ("recovery", "Recovery (mean)", _g("whoop", "recovery_avg"), "%", 0, 5.0, "Whoop"),
    ("hrv", "HRV (mean)", _g("whoop", "hrv_avg"), " ms", 1, 3.0, "Whoop"),
    ("rhr", "Resting heart rate (mean)", _g("whoop", "rhr_avg"), " bpm", 0, 2.0, "Whoop"),
    ("sleep", "Sleep (mean)", _g("sleep", "duration_avg_hrs"), " h", 1, 0.3, "Whoop"),
    ("lifting", "Lifting sessions", _workouts, "", 0, 1.0, "Hevy"),
    ("steps", "Steps (daily mean)", _g("apple", "steps_avg"), "", 0, 1000.0, "Apple Health"),
    ("calories", "Food logged (daily mean)", _g("macrofactor", "calories_avg"), " kcal", 0, 100.0, "MacroFactor"),
    ("protein", "Protein logged (daily mean)", _g("macrofactor", "protein_avg_g"), " g", 0, 10.0, "MacroFactor"),
    ("habits", "Essential habits (daily mean)", _g("habitify", "mvp_avg_pct"), "%", 0, 5.0, "Habitify"),
)


def _fmt(v: Optional[float], unit: str, dec: int) -> str:
    if v is None:
        return "no reading"
    s = f"{v:,.{dec}f}" if dec else f"{round(v):,}"
    return f"{s}{unit}"


def _delta(cur: float, prev: float, unit: str, dec: int) -> str:
    # The move between the two numbers AS PRINTED, so the line never reads "52 → 53 (+0)".
    d = round(round(cur, dec) - round(prev, dec), dec)
    if d == 0:
        return "no change"
    sign = "+" if d > 0 else "−"
    mag = f"{abs(d):,.{dec}f}" if dec else f"{round(abs(d)):,}"
    return f"{sign}{mag}{unit}"


#: The food metrics: their mean is over complete days and is withheld under the extractor's stated minimum (#6401).
FOOD_KEYS = ("calories", "protein")


#: The words a comparison prints for its two windows (#6395). ``WEEK`` is the Sunday email's, unchanged; ``MONTH`` is
#: the first-Sunday month block's (``emails.monthly_fold``): the same rules over the monthly letter's 30-day windows.
WEEK: dict = {"this": "this week", "last": "last week", "one": "one week", "mean": "a weekly mean", "thresholds": {}}
MONTH: dict = {
    "this": "these 30 days",
    "last": "the 30 days before",
    "one": "one window",
    "mean": "a 30-day mean",
    "relabel": True,  # "Weight (weekly mean)" reads "Weight (mean)" over 30 days
    # a count over 30 days moves by one on almost any month: a month's lifting counts as changed at four sessions,
    # about one a week. Every other threshold is a move in a MEAN and stays the weekly one.
    "thresholds": {"lifting": 4.0},
}


def _food_withheld(week: dict, period: Optional[dict] = None) -> Optional[str]:
    """Why a week's food mean is withheld, in words, or None when it is not (#6401)."""
    mf = (week or {}).get("macrofactor")
    if not isinstance(mf, dict) or not mf.get("averages_withheld"):
        return None
    n = int(mf.get("complete_days") or 0)
    return f"{n} complete day{'s' if n != 1 else ''} of food data, under the {mf.get('min_complete_days')} {(period or WEEK)['mean']} needs"


def _over(week: dict) -> str:
    """ " over N complete days" for a week's food mean (#6401, owner ruling 2026-11-29: a weekly average based on four or
    five available days must be described as such). Empty when the week carries no count."""
    mf = (week or {}).get("macrofactor")
    n = mf.get("complete_days") if isinstance(mf, dict) else None
    return "" if n is None else f" over {int(n)} complete day{'s' if int(n) != 1 else ''}"


def compare(this: dict, prior: dict, period: Optional[dict] = None) -> dict:
    """Pure: split METRICS into changed / unchanged / unknown lines for this week vs last. A food mean always prints
    with the complete days it covers, and two food weeks are compared only when BOTH carry a mean and its count.

    ``period`` (#6395) names the two windows (``WEEK``, the default, or ``MONTH``); the rules are the same."""
    p = period or WEEK
    this_w, last_w = p["this"], p["last"]
    changed: list[str] = []
    unchanged: list[str] = []
    unknown: list[str] = []
    for key, label, get, unit, dec, threshold, source in METRICS:
        threshold = p["thresholds"].get(key, threshold)
        label = label.replace("weekly mean", "mean") if p.get("relabel") else label
        cur, prev = get(this or {}), get(prior or {})
        food = key in FOOD_KEYS
        n_cur, n_prev = (_over(this), _over(prior)) if food else ("", "")
        held_now = _food_withheld(this, p) if food else None
        held_before = _food_withheld(prior, p) if food else None
        last = "" if prev is None else f" ({last_w} {_fmt(prev, unit, dec)}{n_prev})"
        if held_now:
            # too few complete days this week: no mean is stated and nothing is compared
            unknown.append(f"{label}: not stated {this_w} ({held_now}){last}")
            continue
        if cur is not None and held_before:
            unknown.append(f"{label}: {_fmt(cur, unit, dec)}{n_cur} {this_w}; {last_w} had {held_before}, so there is no comparison")
            continue
        if cur is None:
            unknown.append(f"{label}: no {source} reading {this_w}{last}")
            continue
        if prev is None:
            unknown.append(f"{label}: {_fmt(cur, unit, dec)}{n_cur} {this_w}; no {source} reading {last_w} to compare")
            continue
        if food and not (n_cur and n_prev):
            # a food mean with no complete-day count behind it (a week block that predates #6401) is never compared
            unknown.append(
                f"{label}: {_fmt(cur, unit, dec)}{n_cur} {this_w}; the complete-day count for {p['one']} is not known, so there is no comparison"
            )
            continue
        line = f"{label}: {_fmt(prev, unit, dec)}{n_prev} → {_fmt(cur, unit, dec)}{n_cur} ({_delta(cur, prev, unit, dec)})"
        (changed if abs(cur - prev) >= threshold else unchanged).append(line)
    return {"changed": changed, "unchanged": unchanged, "unknown": unknown}


def food_log_note(this: dict) -> Optional[str]:
    """How many days carry a COMPLETE food log — the honest limit on every food number above."""
    mf = (this or {}).get("macrofactor")
    if not isinstance(mf, dict):
        return None
    n = mf.get("complete_days", mf.get("days_logged"))
    if n is None:
        return None
    partial = int(mf.get("partial_days") or 0)
    inferred = min(partial, int(mf.get("partial_inferred_days") or 0))
    flagged = partial - inferred
    # #6401: the count is COMPLETE days. A day that is not counted is named by the state of the LOG and by what that
    # state is known from: the export itself marked it part of a day ("partly imported"), or it is inferred from
    # export timing ("not yet confirmed complete"). Neither is a statement about what was eaten.
    parts = []
    if flagged:
        parts.append(f"{flagged} more {'was' if flagged == 1 else 'were'} partly imported")
    if inferred:
        parts.append(f"{inferred} more {'is' if inferred == 1 else 'are'} not yet confirmed complete")
    unknown = int(mf.get("unknown_days") or 0)
    if unknown:  # #6401: a row with no import stamp — its completeness is unknown (owner ruling 2026-11-29)
        parts.append(f"{unknown} more {'has' if unknown == 1 else 'have'} completeness unknown")
    tail = f" {' and '.join(parts)}; not counted." if parts else ""
    return f"Complete days of food data: {int(n)} of 7.{tail} Whether everything eaten was logged is not known."


_STATE_WORDS = {
    "acted_on": "acted on",
    "declined": "declined",
    "partially_followed": "partly followed",
    "unknown": "no state recorded",
}


def _states(counts: dict) -> str:
    parts = [f"{_STATE_WORDS.get(k, k)} {v}" for k, v in sorted(counts.items()) if v]
    return ", ".join(parts)


def advice_lines(advice: dict) -> list[str]:
    """Pure: the ADVICE STATUS section, from ``emails.advice_status.read``'s dict. Never inferred."""
    if not advice or not advice.get("readable"):
        return ["Advice status could not be read this week, so none is shown. Nothing here is a zero."]
    lines = [
        "Morning Brief recommendations: not recorded. No store links a brief item to your answer yet.",
        f"Decisions you logged: {advice.get('decisions_this_week', 0)} this week, {advice.get('decisions_last_week', 0)} last week.",
    ]
    lines.append("Which decisions you linked to a coach recommendation: not read here (ask for get_decisions in a Claude session).")
    answered = advice.get("ask_answers_this_week") or {}
    if answered:
        lines.append(f"Coach asks you answered this week: {_states(answered)}.")
    else:
        lines.append("Coach asks you answered this week: none recorded.")
    lines.append("Only what you recorded counts here; nothing is inferred from sensor, training or food data.")
    return lines


def decision_lines(advice: dict) -> list[str]:
    od = (advice or {}).get("open_decision") if (advice or {}).get("readable") else None
    if not od:
        return ["Nothing new needs you this week."]
    return [
        f"You marked a {od.get('coach_id')} ask ({od.get('ask_id')}) 'not yet decided' on {od.get('since')}.",
        "The call: act on it or decline it, and record which (log_advice_link in a Claude session). "
        "It stays here until you do. This is the only decision in this email.",
    ]


def needs_decision_lines(needs: dict) -> list[str]:
    """#6395 stage 0: the ONE DECISION section from ``emails.weekly_needs_you``'s dict (the owner actions and the
    exception note), still at most one decision: the first line, and a count of the rest with where each lives."""
    lines = list((needs or {}).get("lines") or [])
    out = [lines[0]] if lines else ["Nothing new needs you this week."]
    if len(lines) > 1:
        rest = len(lines) - 1
        out.append(f"{rest} more {'needs' if rest == 1 else 'need'} you; each is in the daily note or the owner-action email.")
    if (needs or {}).get("unread"):
        out.append(str(needs["unread"]))
    return out


def build(data: dict, advice: dict, *, week_number: Optional[int] = None, needs_you: Optional[dict] = None) -> dict:
    """Pure: the Sunday email from ``gather_all``'s data dict and ``advice_status.read``'s dict.

    ``needs_you`` (#6395 stage 0, passed only while that dark item is live) replaces the coach ask as the source of the
    one decision; None, the committed state, is the coach ask exactly as before."""
    dates = data.get("dates") or {}
    cmp_ = compare(data.get("this") or {}, data.get("prior") or {})
    decision = decision_lines(advice) if needs_you is None else needs_decision_lines(needs_you)
    food = food_log_note(data.get("this") or {})
    unknown = list(cmp_["unknown"]) + ([food] if food else [])

    week = f"Week {week_number}: " if week_number else ""
    if needs_you is not None:
        lead = "one decision" if needs_you.get("lines") else "nothing new needs you"
    elif (advice or {}).get("readable") and (advice or {}).get("open_decision"):
        lead = "one decision"
    else:
        lead = "nothing new needs you"
    n_changed = len(cmp_["changed"])
    subject = f"{week}{lead}; {n_changed} measure{'s' if n_changed != 1 else ''} changed this week"

    period = f"{dates.get('this_start', '?')} → {dates.get('this_end', '?')}, against {dates.get('prior_start', '?')} → {dates.get('prior_end', '?')}"
    sections = [
        ("ONE DECISION", decision),
        ("WHAT CHANGED (this week vs last)", cmp_["changed"] or ["Nothing moved past its threshold this week."]),
        ("WHAT DID NOT CHANGE", cmp_["unchanged"] or ["Nothing: every measure with two weeks of readings moved."]),
        ("ADVICE STATUS", advice_lines(advice)),
        ("UNKNOWN", unknown or ["Nothing: every measure has a reading in both weeks."]),
    ]
    footer = (
        f"Weeks: {period}. Sources: Withings, Whoop, Hevy, Apple Health, MacroFactor, Habitify and your decisions record, "
        "read-only. A measure counts as changed when it moved at least: weight 1 lb, recovery 5 points, HRV 3 ms, "
        "resting heart rate 2 bpm, sleep 0.3 h, lifting 1 session, steps 1,000, food 100 kcal, protein 10 g, habits 5 points. "
        "This email replaces the Sunday Weekly Report and the Monday Compass for a two-week trial (#6176)."
    )

    text_parts = []
    for title, lines in sections:
        text_parts.append(title)
        text_parts.extend(f"• {ln}" for ln in lines)
        text_parts.append("")
    text_parts.append("———")
    text_parts.append(footer)
    text = "\n".join(text_parts)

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
        f'<div style="max-width:640px;margin:0 auto;">'
        f'<p style="color:#6b7280;font-size:12px;margin:0 0 4px 0;">{esc(period)}</p>'
        + "".join(blocks)
        + f'<p style="color:#6b7280;font-size:12px;margin:28px 0 0 0;border-top:1px solid #e5e7eb;padding-top:12px;">{esc(footer)}</p>'
        "</div></body></html>"
    )
    return {"subject": subject, "text": text, "html": html, "sections": {t: list(ls) for t, ls in sections}}
