"""emails/monthly_fold.py — the Monthly Coach's Letter, folded into the first-Sunday weekly (#6395, stage 2). BUILT DARK.

THE RULINGS
  * Owner, 2026-11-29 (#6395, rationalisation review gate 3): one weekly; the monthly letter folds into it.
  * Owner, 2026-12-11 (#6245 box 4, carried to #6395): the letter's three-minute length is handled when it folds
    into the first-Sunday weekly page.
  * Owner, 2026-12-11 (#6395): the staged order; stage 2 folds the monthly letter. No schedule is retired here.

DARK. Nothing here runs until ``outbound_trial.DARK[MONTHLY_INTO_FIRST_SUNDAY]`` is exactly ``True``. That ONE line
drives both sides: the Sunday send (``weekly_what_changed_send.send``) adds the month on a first Sunday, and the
``monthly-digest`` handler holds its own send. Off (the committed state) neither changes by a byte, and both schedules
keep running.

WHAT THE MONTH BLOCK IS
  * the letter's own windows: the 30 days through the day before the Sunday, against the 30 days before them
    (``monthly_digest_lambda.get_date_windows``'s rule, on the Sunday the weekly belongs to);
  * the Sunday email's ten measures, thresholds and rules (``sunday_what_changed.compare`` with ``MONTH``): what
    changed, what held steady and what is not known, both numbers on every line, an absence never shown as a zero, and
    food means over COMPLETE days only, withheld under a majority of the window (#6401);
  * no model call. Under option D (owner, 2026-11-29) a week has ONE integrated reading; the letter's six-voice board
    commentary is not carried into the page;
  * one line naming where the month's detail is on request.

THE LENGTH. The first-Sunday page is about three minutes: ``nutrition_review_compact.WORD_BUDGET`` words at its
reading pace. The weekly keeps its own upper bound (``WEEKLY_PAGE_WORDS``, the issue's ~400); the month block is
bounded by construction under the remainder (``MONTH_WORD_CAP``, held by a test on the longest block the rules can
print). The whole page's count is logged on every fold; nothing is cut to meet it.

WHICH SUNDAY. The Sunday the weekly belongs to is the Sunday on or before the run's Pacific day, so a Monday redrive
still folds the month into the first Sunday's page. "First" is day 1-7, the letter's own schedule
(``config/schedules.json`` monthly-digest, ``1#1``); a test holds the two schedules together.

NEVER SILENT. If the month cannot be read, the page carries one line saying so; the letter is held either way (its
hold does not depend on the page), so the line is what tells him the month is missing.

PURE apart from ``gather`` (DynamoDB reads through the caller's table). No clock: the day is always passed in.
"""

from __future__ import annotations

import html as _html
import re
from datetime import date, timedelta
from typing import Any, Callable, Optional

from common.pacific_time import parse_day_key  # THE calendar-day parse (#3741)

from emails import sunday_what_changed as swc
from emails.nutrition_review_compact import WORD_BUDGET, WORDS_PER_MINUTE

#: The weekly page's own upper bound (the issue's "about 400 words as an upper bound, not a target").
WEEKLY_PAGE_WORDS = 400
#: What the month block may take of the three-minute first-Sunday page.
MONTH_WORD_CAP = WORD_BUDGET - WEEKLY_PAGE_WORDS
#: The letter's windows: 30 days, against the 30 before (``monthly_digest_lambda.get_date_windows``).
WINDOW_DAYS = 30
#: A Sunday on day 1-7 of its month is the month's first Sunday (EventBridge ``1#1``).
FIRST_SUNDAY_LAST_DAY = 7

TITLE = "THE MONTH"
INTRO = (
    "The Monthly Coach's Letter, folded into the first Sunday's page: the letter's 30-day windows, compared by the "
    f"Sunday email's fixed thresholds (lifting: {swc.MONTH['thresholds']['lifting']:.0f} sessions over the 30 days); no model wrote it."
)
ON_REQUEST = "The month source by source is on request: get_date_range over these dates in a Claude session."
FAILED = "The month could not be read this time ({why}), so it is not shown. The Monthly Coach's Letter is folded into this page and was not sent on its own."
SUBJECT_TAIL = " · and the month"
LOG_TAG = "[#6395] month fold"

_WORD = re.compile(r"\S*[A-Za-z0-9]\S*")
_HTML_END = "</div></body></html>"


def words(text: str) -> int:
    return len(_WORD.findall(text or ""))


# ── which Sunday, which windows ─────────────────────────────────────────────────────────────────
def sunday_of(day: date) -> date:
    """The Sunday on or before ``day`` (date.weekday(): Monday 0 ... Sunday 6)."""
    return day - timedelta(days=(day.weekday() + 1) % 7)


def is_first_sunday(day: date) -> bool:
    """Whether the weekly that ``day`` belongs to is the month's first-Sunday page."""
    return sunday_of(day).day <= FIRST_SUNDAY_LAST_DAY


def windows(sunday: date) -> dict:
    """The letter's two 30-day windows, computed for ``sunday`` exactly as the letter computes them for its run day."""
    cur_end, cur_start = sunday - timedelta(days=1), sunday - timedelta(days=WINDOW_DAYS)
    prior_end, prior_start = sunday - timedelta(days=WINDOW_DAYS + 1), sunday - timedelta(days=2 * WINDOW_DAYS)
    return {
        "cur_start": cur_start.isoformat(),
        "cur_end": cur_end.isoformat(),
        "prior_start": prior_start.isoformat(),
        "prior_end": prior_end.isoformat(),
    }


# ── the read ────────────────────────────────────────────────────────────────────────────────────
def _arm(full: dict, hevy: list, start: str, end: str, profile: dict) -> dict:
    """One 30-day window in the weekly block's shape, through the weekly digest's own extractors."""
    from emails import weekly_digest_extractors as X  # noqa: PLC0415 — the weekly's extractors, one definition each

    raw = {src: {d: r for d, r in (rows or {}).items() if start <= d <= end} for src, rows in full.items()}
    lifts = [r for r in hevy or () if start <= str(r.get("date") or "") <= end]
    return {
        "whoop": X.ex_whoop(raw["whoop"]),
        "sleep": X.ex_whoop_sleep(raw["whoop"]),
        "withings": X.ex_withings(raw["withings"]),
        "apple": X.ex_apple_health(raw["apple_health"], raw["whoop"]),
        "macrofactor": X.ex_macrofactor(raw["macrofactor"], profile, window_days=WINDOW_DAYS),
        "mf_workouts": X.ex_hevy_workouts(lifts),
        "habitify": X.ex_habitify(raw["habitify"], profile),
    }


def gather(
    table: Any,
    user_id: str,
    sunday: date,
    *,
    query_range: Optional[Callable[..., dict]] = None,
    query_range_list: Optional[Callable[..., list]] = None,
    profile: Optional[dict] = None,
) -> tuple[dict, dict, dict]:
    """(this month, the month before, windows): ONE 60-day read per source, split into the two windows. The reads are
    the weekly's own (``digest_utils``: day rows only, intake bounded at the Pacific today), and like the letter's
    ``fetch_range`` (#2150) each reads cross-phase exactly when its source's phase class says so
    (``source_reads_cross_phase``): sixty days can reach behind a genesis, and a month must not blank there.

    Each source is read beside the extractor that consumes it (``_arm``); there is no list of sources to keep."""
    from common import digest_utils  # noqa: PLC0415
    from experiment.phase_filter import source_reads_cross_phase  # noqa: PLC0415

    w = windows(sunday)

    def _q(source: str, start: str, end: str) -> dict:
        return digest_utils.query_range(table, source, start, end, user_id=user_id, include_pilot=source_reads_cross_phase(source))

    def _ql(source: str, start: str, end: str) -> list:
        return digest_utils.query_range_list(table, source, start, end, user_id=user_id, include_pilot=source_reads_cross_phase(source))

    q, ql = query_range or _q, query_range_list or _ql
    if profile is None:
        from intelligence.intelligence_common import fetch_profile  # noqa: PLC0415

        profile = fetch_profile(table, user_id)
    span = (w["prior_start"], w["cur_end"])
    full = {
        "whoop": q("whoop", *span),
        "withings": q("withings", *span),
        "apple_health": q("apple_health", *span),
        "macrofactor": q("macrofactor", *span),
        "habitify": q("habitify", *span),
    }
    hevy = ql("hevy", *span)
    this = _arm(full, hevy, w["cur_start"], w["cur_end"], profile or {})
    prior = _arm(full, hevy, w["prior_start"], w["prior_end"], profile or {})
    return this, prior, w


# ── the block ───────────────────────────────────────────────────────────────────────────────────
def _day(iso: str) -> str:
    d = parse_day_key(iso)
    return f"{d.strftime('%b')} {d.day}" if d else str(iso)


def block(this: dict, prior: dict, w: dict) -> dict:
    """Pure: the month block from two 30-day windows. ``{heading, sections, text, html, words}``."""
    cmp_ = swc.compare(this, prior, swc.MONTH)
    heading = f"{TITLE}: {_day(w['cur_start'])} – {_day(w['cur_end'])}, against {_day(w['prior_start'])} – {_day(w['prior_end'])}"
    sections = [
        ("Changed", cmp_["changed"] or ["Nothing moved past its threshold over these 30 days."]),
        ("Held steady", cmp_["unchanged"] or ["Nothing: every measure with two windows of readings moved."]),
        ("Not known", cmp_["unknown"] or ["Nothing: every measure has a reading in both windows."]),
    ]
    return _render(heading, [INTRO], sections, [ON_REQUEST])


def failed_block(why: str) -> dict:
    """The one line the page carries when the month could not be read: the fold is never silent."""
    return _render(TITLE, [FAILED.format(why=why)], [], [])


def _render(heading: str, lead: list, sections: list, tail: list) -> dict:
    text_parts = ["", heading] + lead
    for title, lines in sections:
        text_parts.append(f"{title}:")
        text_parts.extend(f"• {ln}" for ln in lines)
    text_parts += tail
    text = "\n".join(text_parts) + "\n"

    esc = _html.escape
    p = 'style="margin:0 0 10px 0;color:#374151;font-size:13px;"'
    parts = [f'<h2 style="font-size:13px;letter-spacing:.06em;color:#374151;margin:28px 0 8px 0;">{esc(heading)}</h2>']
    parts += [f"<p {p}>{esc(ln)}</p>" for ln in lead]
    for title, lines in sections:
        items = "".join(f'<li style="margin:0 0 6px 0;">{esc(ln)}</li>' for ln in lines)
        parts.append(f'<p style="margin:12px 0 6px 0;color:#374151;font-size:13px;"><strong>{esc(title)}</strong></p>')
        parts.append(f'<ul style="margin:0 0 8px 0;padding-left:18px;color:#111827;font-size:15px;line-height:1.5;">{items}</ul>')
    parts += [f"<p {p}>{esc(ln)}</p>" for ln in tail]
    return {"heading": heading, "sections": {t: list(ls) for t, ls in sections}, "text": text, "html": "".join(parts), "words": words(text)}


def attach(email: dict, month: dict) -> dict:
    """The weekly mail with the month block after its last line (text and HTML) and the subject saying so. A new dict:
    the input is not changed."""
    html = email["html"]
    head, sep, tail = html.rpartition(_HTML_END)
    html = (head + month["html"] + sep + tail) if sep else (html + month["html"])
    return {**email, "subject": email["subject"] + SUBJECT_TAIL, "text": email["text"].rstrip("\n") + "\n" + month["text"], "html": html}


def fold(
    email: dict,
    *,
    table: Any,
    user_id: str,
    day: date,
    log: Callable[[str], Any],
    read: Optional[Callable[..., tuple]] = None,
) -> dict:
    """The first-Sunday page: ``email`` with the month attached, or ``email`` unchanged on any other Sunday. The caller
    asks only while the dark switch is live. A failed read attaches the one FAILED line, never nothing."""
    if not is_first_sunday(day):
        return email
    sunday = sunday_of(day)
    try:
        this, prior, w = (read or gather)(table, user_id, sunday)
        month = block(this, prior, w)
    except Exception as e:  # noqa: BLE001 — the page still goes, and says the month is missing
        month = failed_block(type(e).__name__)
    out = attach(email, month)
    total = words(out["text"])
    log(
        f"{LOG_TAG}: sunday={sunday.isoformat()} month_words={month['words']} page_words={total} "
        f"minutes={round(total / WORDS_PER_MINUTE, 1)} over_budget={total > WORD_BUDGET}"
    )
    return out
