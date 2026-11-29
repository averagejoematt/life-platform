"""brief_needs_you.py — the compact Morning Brief with what needs the owner (#6394, owner approval 2026-11-29).

A NEW variant on the format switch (``compact_needs_you``). ``compact`` (``content.brief_compact``) is untouched and
stays the live value until the owner cuts over. Same delivery, same recipient, same one link; no model call is added.

What one email holds, in order:

  1. VERIFIED CRITICAL ALERTS, exactly as the compact brief shows them (``brief_compact.critical_alerts``).
  2. NEEDS YOU: at most ``MAIN_CEILING`` things only the owner can do, each as what it is, how long it has waited and
     the action in a few words. No item: "Nothing needs you today." Nothing is invented to fill a slot.
  3. THE NUMBERS: the compact brief's three metrics (recovery, weight, training), then one sentence per open
     multi-week item, stated IN FULL every time (direction, size, since when), then the one what-changed sentence.
  4. AT MOST ONE RECOMMENDATION, and only when the metric it is about crossed its threshold today and a main slot is
     free. A day on which nothing crossed a threshold shows none (counted on the send row, never shown).
  5. ALSO OPEN (n): every further open item, one short line each. An item is never dropped.
  6. NOT IN YET: one short line per input that has not arrived or could not be read. Absence is never worded as
     behaviour, and never as an outcome.
  7. ONE LINK, labelled as what it is: the public day record.

THE ITEM SOURCES (stored queues of things only the owner can do; ADR-170: never a system alarm)

  key               source (existing)                                   shown as
  chapter_draft     chronicle rows with status "draft" (the awaiting-    week number(s) + days waiting. Never the
                    approval state), tombstoned rows excluded            title or the prose. No link: see below.
  pending_writes    coach.pending_writes open rows (#4078): writes a     a count + the oldest wait. Never a summary
                    chat queued for his yes or no                        (the row is owner-only and may hold anything).
  habits_to_settle  habit-skip-review's queue (#4622), on its weekly     a count of entries and days. Never a habit
                    day only (``HABITS_WEEKDAY``, the #5821 cadence)     name.
  food_export       the food log's own arrival state                     a count of days, from ``FOOD_GAP_ITEM_DAYS``
                    (``common.food_log_state``)                          on; below it, one "not in yet" line.

  Deliberately NOT items (each is the owner's to overrule): the Sunday habit review (a report, not a step); open coach
  check-in questions (optional by their own contract, and they retire themselves after 72 h); requests he made in a
  Hevy note (the platform owes those, he does not); reading recalls, habit reflections and field notes (optional
  captures); and the alarm-backed owner steps in ``operational.owner_actions`` (a login to renew, an overdue
  calibration), which arrive as their own "Do:" email and are alarm state, not a stored queue this function can read.

  The chapter item carries NO approve link. The one-click link is real (the preview email's), but it publishes to
  subscribers and is bound to the exact text that email showed; this brief shows no draft text, and the brief function
  does not hold that link's address. The action therefore points at the preview email.

THE RANKING RULE (one rule, fixed, no clock, no model)

  Items are ordered by what the wait is holding up, in the fixed order of ``CLASS_ORDER``:
    1. chapter_draft     something that reaches other people is held until he acts
    2. pending_writes    something he was told was saved is not written yet, and its context goes stale
    3. habits_to_settle  his own record for closed days is not final
    4. food_export       an input the platform is waiting on
  Two items of one class (none today: each source yields one counted item) order by the longer wait, then by key.
  The first ``MAIN_CEILING`` are the main list; the rest are the "Also open" tail, in the same order.

THE WORD CEILING

  ``WORD_CEILING`` = 230 words outside verified alerts: 60 seconds at ``brief_compact.READING_WPM`` (230 words a
  minute, the speed every send row is measured at). The compact sends measured 164 to 250 words (43 to 65 seconds);
  this variant drops the standing paragraph and the repeated explanation, so its ceiling is the top of the owner's
  30 to 60 second range rather than the old 250. A quiet day is about 100 words (under 30 s). Past the ceiling the
  recommendation yields first, then the other `FIT_STEPS`; items, the tail, alerts and open-trend sentences never do.

Pure module: no AWS, no clock, no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from common.pacific_time import day_in_words, parse_day_key, shift_day_key

from content import brief_compact as bc, brief_trends
from content.brief_format import esc

FORMAT_VERSION = "needs-you-v1"

WORD_CEILING = 230  # 60 s at bc.READING_WPM (see the module docstring)
MAIN_CEILING = 3  # owner, 2026-11-29: no more than three genuinely important actions in the main brief
REC_CEILING = 1
CLASS_ORDER = ("chapter_draft", "pending_writes", "habits_to_settle", "food_export")
HABITS_WEEKDAY = 5  # Saturday (date.weekday()): the weekly cadence the habits queue has had since #4622 / #5821
FOOD_GAP_ITEM_DAYS = 3  # a STANDING gap: this many days with no export landing. Below it the lag is the source's own.

QUIET = "Nothing needs you today."
QUIET_AFTER_ALERT = "Beyond the alert above, no step is waiting on you."
NO_CHANGE = "No change beyond normal day-to-day variation."
NO_CHANGE_SO_FAR = "In the data that has arrived, no change is beyond normal day-to-day variation."
LINK_WORDS = "The public day record for "
EARLIER_EMAIL_WORDS = ("said in full", "earlier email", "previous brief", "as noted on")  # a trend never points back

_QUEUE_WORDS = {"chapter_draft": "chapter drafts", "pending_writes": "queued writes", "habits_to_settle": "habits to settle"}
_SUSTAINED_SIDE = {"low": "below", "high": "above"}


@dataclass(frozen=True)
class Item:
    key: str  # one of CLASS_ORDER
    what: str  # what it is and how long it has waited, one clause, no private detail
    action: str  # the step, in a few words
    waited_days: int = 0
    url: Optional[str] = None  # only a real one-click link that already exists (none today)

    @property
    def line(self) -> str:
        return self.what + ". " + self.action

    @property
    def short(self) -> str:
        return self.what + "."


@dataclass
class View:
    data_day: str
    main: list
    also: list
    unread: list  # the queues that could not be read (their keys): the brief then never claims nothing is waiting
    alerts: list
    metrics: list
    trend_lines: list  # [(brief_trends.TrendItem, sentence)]
    changed: str
    has_change: bool
    recs: list
    unknown: list
    detail_url: str
    pending_inputs: list = field(default_factory=list)
    trends: list = field(default_factory=list)
    recs_without_evidence: int = 0
    recs_no_slot: int = 0
    repeats_suppressed: int = 0
    dropped_voice: int = 0
    dropped_clearance: int = 0
    dropped_for_length: int = 0
    length_trims: list = field(default_factory=list)  # the FIT_STEPS applied, in order (recorded on the send row)
    held_recs: list = field(default_factory=list)
    respond_url: Optional[str] = None
    respond_rec: Any = None
    respond_note: Optional[str] = None
    follow_up: Optional[dict] = None  # #6158 pilot (dark), duck-typed with brief_compact.CompactView
    follow_up_url: Optional[str] = None

    @property
    def n_items(self) -> int:
        return len(self.main) + len(self.also)

    @property
    def quiet(self) -> bool:
        return not self.main and not self.also and not self.alerts and not self.unread


# ── helpers ──────────────────────────────────────────────────────────────────────────────────────────────────────


def days_between(a: Any, b: Any) -> Optional[int]:
    da, db = parse_day_key(str(a or "")), parse_day_key(str(b or ""))
    return (db - da).days if da and db else None


def _days_words(n: int) -> str:
    return "1 day" if n == 1 else str(max(0, n)) + " days"


def _waiting(n: int) -> str:
    return "new today" if n <= 0 else "waiting " + _days_words(n)


def _plural(n: int, one: str, many: str) -> str:
    return str(n) + " " + (one if n == 1 else many)


def _join(words: list) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


# ── the items (pure: each takes facts already read, and the brief's own day) ─────────────────────────────────────


def chapter_item(drafts: list, today: str) -> Optional[Item]:
    """`drafts` = [{"week": int | None, "day": the day it was drafted}]. Week number and wait only."""
    rows = sorted((d for d in drafts or [] if isinstance(d, dict) and d.get("day")), key=lambda d: str(d["day"]))
    if not rows:
        return None
    oldest = max(0, days_between(rows[0]["day"], today) or 0)
    weeks = [str(int(d["week"])) for d in rows if d.get("week") is not None]
    if len(rows) == 1:
        what = "Chapter draft" + (" for week " + weeks[0] if weeks else "") + ", " + _waiting(oldest)
        action = "Approve or ask for changes in its preview email."
    else:
        what = str(len(rows)) + " chapter drafts" + (" (weeks " + _join(weeks) + ")" if weeks else "") + ", the oldest " + _waiting(oldest)
        action = "Approve or ask for changes in each preview email."
    return Item("chapter_draft", what, action, oldest)


def pending_writes_item(enqueued_days: list, today: str) -> Optional[Item]:
    """`enqueued_days` = the Pacific day each open queued write was enqueued. A count and the oldest wait only."""
    days = sorted(str(d) for d in enqueued_days or [] if d)
    if not days:
        return None
    oldest = max(0, days_between(days[0], today) or 0)
    what = _plural(len(days), "queued write", "queued writes") + " awaiting your yes or no, " + ("the oldest " if len(days) > 1 else "")
    return Item("pending_writes", what + _waiting(oldest), "Approve or discard in a Claude session.", oldest)


def habits_item(skips: list, today: str) -> Optional[Item]:
    """`skips` = [(day, n unconfirmed daily habits)]. Shown on the queue's weekly day only; counts, never a name."""
    d = parse_day_key(str(today or ""))
    rows = sorted((str(day), int(n)) for day, n in skips or [] if day and int(n) > 0)
    if d is None or d.weekday() != HABITS_WEEKDAY or not rows:
        return None
    oldest = max(0, days_between(rows[0][0], today) or 0)
    n = sum(c for _, c in rows)
    what = _plural(n, "habit entry", "habit entries") + " to settle from " + _plural(len(rows), "day", "days")
    since = ", " + ("the oldest " if len(rows) > 1 else "") + "from " + day_in_words(rows[0][0]).split(",", 1)[0]  # within the past week
    return Item("habits_to_settle", what + since, "Mark each done or not done in Habitify.", oldest)


def food_gap_days(last_arrival_day: Any, today: str) -> Optional[int]:
    """Days since the newest food export landed (None when no arrival is on record)."""
    return days_between(last_arrival_day, today) if last_arrival_day else None


def food_item(last_arrival_day: Any, today: str, pending: bool) -> Optional[Item]:
    """The standing input gap, COUNTED: one clause, no explanation, and nothing about what was or was not eaten."""
    gap = food_gap_days(last_arrival_day, today)
    if not pending or gap is None or gap < FOOD_GAP_ITEM_DAYS:
        return None
    what = "No food export for " + _days_words(gap) + " (last one " + day_in_words(str(last_arrival_day), weekday=False) + ")"
    return Item("food_export", what, "Export from MacroFactor when convenient.", gap)


def rank(items: list) -> list:
    """THE ranking rule (module docstring): class order, then the longer wait, then key. Deterministic."""
    known = [i for i in items if i is not None and i.key in CLASS_ORDER]
    return sorted(known, key=lambda i: (CLASS_ORDER.index(i.key), -int(i.waited_days), i.key))


# ── open multi-week items, stated in full ────────────────────────────────────────────────────────────────────────


def _side(item) -> str:
    return str(item.sig).split(":", 1)[0]


def open_since(item, prior_sends: list, data_day: str) -> tuple:
    """(first data day of the unbroken run of sends that carried this item on the same side, truncated?).
    Read from the SEND# rows' `trend_notes`, the store the compact cadence already uses. A day with no send row ends
    the run, so the date can be later than the true start and never earlier. `truncated` = the run reaches the
    oldest row read, so the true start is at or before it."""
    by_day = {str(r.get("sk", ""))[5:15]: r for r in prior_sends or [] if isinstance(r, dict)}
    first, d = data_day, shift_day_key(data_day, -1)
    while d in by_day:
        note = next((n for n in by_day[d].get("trend_notes") or [] if isinstance(n, dict) and n.get("key") == item.key), None)
        if note is None or str(note.get("sig", "")).split(":", 1)[0] != _side(item):
            break
        first, d = d, shift_day_key(d, -1)
    return first, bool(by_day) and first == min(by_day) and first != data_day


def _since_words(first: str, truncated: bool, data_day: str) -> str:
    """The brief date (the morning after the data day) the item was first shown, in words."""
    if first == data_day:
        return ", first seen today"
    when = day_in_words(shift_day_key(first, 1), weekday=False)
    return (" since at least " if truncated else " since ") + when


def trend_sentence(item, status: dict, anomaly: dict, prior_sends: list, data_day: str) -> str:
    """One sentence, complete on its own: direction, size, since when. No band figure (#5074), no pointer to an
    earlier email, no proposal: the owner's targets are his."""
    if item.kind == "unknown":
        return item.full
    if item.key == "weight_rate":
        first, truncated = open_since(item, prior_sends, data_day)
        side, firm = _side(item), str(item.sig).endswith(":firm")
        verb = "has run " + side + " than" if firm else "may be running " + side + " than"
        out = "Your weight trend " + verb + " your plan's weekly band" + _since_words(first, truncated, data_day)
        rate, lo, hi = bc._f(status.get("weekly_rate_lbs")), bc._f(status.get("rate_ci_low")), bc._f(status.get("rate_ci_high"))
        if rate is not None:
            out += ": " + ("down " if rate < 0 else "up ") + bc._n(abs(rate), 1) + " lb a week " + brief_trends.TREND_WINDOW_WORDS
            if lo is not None and hi is not None:
                a, b = sorted((abs(lo), abs(hi)))
                out += " (likely " + bc._n(a, 1) + " to " + bc._n(b, 1) + ")"
        return out + "."
    m = next(
        (
            x
            for x in (anomaly or {}).get("sustained_metrics") or []
            if isinstance(x, dict) and "sustained:" + str(x.get("metric") or x.get("field")) == item.key
        ),
        {},
    )
    n = int(bc._f(m.get("streak_days")) or 0)
    label = str(m.get("label") or m.get("metric") or item.key.split(":", 1)[-1])
    out = label + " has been " + _SUSTAINED_SIDE.get(str(m.get("direction") or ""), "outside") + " its usual range"
    if n > 0:
        out += " for " + _days_words(n) + " in a row, since " + day_in_words(shift_day_key(data_day, -(n - 1)), weekday=False)
    return out + ": a reading, not a diagnosis."


# ── the view ─────────────────────────────────────────────────────────────────────────────────────────────────────


def select_rec(recs: list, changed_by: dict, persona: tuple, free_slots: int) -> tuple:
    """(shown, counts). The compact brief's own screens (voice, high-stakes, unchanged repeat), then THIS variant's
    rule: a recommendation is shown only when the metric it is about crossed its threshold today
    (`brief_compact.EVIDENCE_OF`), and only into a free main slot. Nothing is manufactured on a quiet day."""
    passed, counts = bc.select_recs(recs, changed_by, persona)
    evidenced = []
    for r in passed:
        because = changed_by.get(bc.EVIDENCE_OF.get(r.key) or "")
        if because:
            r.changed_because = r.changed_because or because
            evidenced.append(r)
    shown = evidenced[: max(0, min(REC_CEILING, free_slots))]
    counts["recs_without_evidence"] = len(passed) - len(evidenced)
    counts["recs_no_slot"] = len(evidenced) - len(shown)
    return shown, counts


def build(
    *,
    data: dict,
    status: dict,
    recs: list,
    alerts: list,
    queue_items: list,
    unread: list,
    food_pending: bool,
    food_unknown: bool,
    previous_weight: Optional[tuple],
    previous_acwr: Optional[float],
    site_url: str,
    persona: tuple,
    trends: tuple = (),
    prior_sends: tuple = (),
) -> View:
    """Pure assembly from already-read inputs (the tests drive this directly). `queue_items` are the stored-queue
    items; the food item is derived here from the same arrival state the metrics read."""
    day = data.get("date") or ""
    today = shift_day_key(day, 1)
    open_trends = list(trends)
    weight_status = dict(status)
    if any(t.key == "weight_rate" and t.kind == "trend" for t in open_trends):
        weight_status["weekly_rate_lbs"] = None  # the rate is said once, in the trend sentence, never twice
    unknown, pending, metrics = [], [], []
    for m, u in (
        bc.recovery_metric(data, status),
        bc.weight_metric(data, weight_status, previous_weight),
        bc.training_metric(data, status, previous_acwr),
    ):
        unknown += u
        if m is not None:
            metrics.append(m)
    food = food_item(status.get("last_arrival_day"), today, food_pending)
    if food_pending:
        pending.append("food")
        if food is None:
            unknown.insert(0, "Food for " + day_in_words(day) + ": the export has not arrived yet.")
    elif food_unknown:
        pending.append("food")
        unknown.insert(0, "Food for " + day_in_words(day) + ": whether its export has arrived could not be read.")
    for key in unread:
        unknown.append("The " + _QUEUE_WORDS.get(key, key) + " list could not be read today.")
    ranked = rank(list(queue_items or []) + [food])
    main, also = ranked[:MAIN_CEILING], ranked[MAIN_CEILING:]
    changed_by = {m.key: m.changed for m in metrics if m.changed}
    shown, counts = select_rec(recs, changed_by, persona, MAIN_CEILING - len(main))
    first_change = next((m.changed for m in metrics if m.changed), None)
    return View(
        data_day=day,
        main=main,
        also=also,
        unread=list(unread or []),
        alerts=alerts,
        metrics=metrics[: bc.METRIC_CEILING],
        trend_lines=[(t, trend_sentence(t, status, data.get("anomaly") or {}, list(prior_sends), day)) for t in open_trends],
        changed=first_change or (NO_CHANGE_SO_FAR if unknown else NO_CHANGE),
        has_change=bool(first_change),
        recs=shown,
        unknown=unknown,
        detail_url=site_url.rstrip("/") + "/data/day/" + day + "/",
        pending_inputs=pending,
        trends=open_trends,
        **counts,
    )


# ── fitting the ceiling ──────────────────────────────────────────────────────────────────────────────────────────

# What yields, in order, when a full day runs past WORD_CEILING. Each step removes words that say nothing new: the
# recommendation (advice, not a step only he can take), the sentence saying no number moved, then each metric's
# second clause (the comparison; the number, its day and its source stay). Items, the tail, alerts, open-trend
# sentences and "not in yet" lines are never trimmed.
FIT_STEPS = ("recommendation", "no_change_sentence", "metric_detail")


def fit_step(view: View) -> Optional[str]:
    """Apply the next unused step to `view`; its name, or None when nothing is left to yield."""
    for step in FIT_STEPS:
        if step in view.length_trims:
            continue
        view.length_trims.append(step)
        if step == "recommendation":
            if not view.recs:
                continue
            view.dropped_for_length += len(view.recs)
            view.recs = []
            view.respond_url = view.respond_rec = None
        elif step == "no_change_sentence" and view.has_change:
            continue
        return step
    return None


def _metric_text(view: View, m) -> str:
    return m.text.split(". ", 1)[0].rstrip(".") + "." if "metric_detail" in view.length_trims else m.text


def _shows_changed(view: View) -> bool:
    return view.has_change or "no_change_sentence" not in view.length_trims


# ── render ───────────────────────────────────────────────────────────────────────────────────────────────────────


def needs_words(view: View) -> Optional[str]:
    """The line that stands where the list would be, or None when there is a list."""
    if view.main:
        return None
    if view.unread:
        return "No step is known to be waiting on you, but not every list could be read today."
    return QUIET_AFTER_ALERT if view.alerts else QUIET


def subject(view: View, today_short: str) -> str:
    """Keeps the `Morning Brief | <day>` prefix (filters and the send ledger key on nothing else)."""
    parts = []
    if view.alerts:
        parts.append(_plural(len(view.alerts), "alert", "alerts"))
    if view.main:
        parts.append(_plural(len(view.main), "thing needs you", "things need you"))
        if view.also:
            parts.append(str(len(view.also)) + " more open")
    elif view.unread:
        parts.append("Some lists unread")
    elif not view.alerts:
        parts.append("Nothing needs you")
    return "Morning Brief | " + today_short + " | " + " · ".join(parts)


def link_label(data_day: str) -> str:
    """The one link says what it is: the PUBLIC day record (no private page exists, owner ruling 2026-11-26)."""
    return LINK_WORDS + day_in_words(data_day)


def render_text(view: View, today_short: str) -> str:
    """The plain-text part. Alert lines start with 'ALERT ' (the checker counts them apart from the word ceiling)."""
    out = ["Morning Brief · " + today_short, ""]
    for a in view.alerts:
        out += ["ALERT " + x for x in a.lines] + [""]
    out += (["Needs you:"] + [str(i) + ". " + it.line for i, it in enumerate(view.main, 1)]) if view.main else [needs_words(view) or ""]
    out += ["", "The numbers:"] + ["• " + _metric_text(view, m) for m in view.metrics]
    out += ["• " + s for _, s in view.trend_lines]
    out += ["What changed: " + view.changed] if _shows_changed(view) else []
    for r in view.recs:
        out += ["", "Suggested today: " + r.text] + (["Shown because: " + r.changed_because] if r.changed_because else [])
    if view.follow_up:
        out += ["", "Follow-up due: " + str(view.follow_up.get("text") or "")]
    if view.respond_url and view.respond_rec is not None:
        out += ["Your answer (optional): " + view.respond_url]
    if view.also:
        out += ["", "Also open (" + str(len(view.also)) + "):"] + ["• " + it.short for it in view.also]
    if view.unknown:
        out += ["", "Not in yet:"] + ["• " + u for u in view.unknown]
    out += ["", link_label(view.data_day) + ": " + view.detail_url, bc.NOT_MEDICAL]
    return "\n".join(out)


def _need(it: Item, slot: str, text: str) -> str:
    link = (' <a data-need-link="" style="' + bc._C["link"] + '" href="' + esc(it.url) + '">Open</a>') if it.url else ""
    return (
        '<p data-need="'
        + slot
        + '" data-need-key="'
        + esc(it.key)
        + '" data-waited-days="'
        + str(int(it.waited_days))
        + '" style="'
        + bc._C["p" if slot == "main" else "small"]
        + '">'
        + esc(text)
        + link
        + "</p>"
    )


def render_html(view: View, today_short: str) -> str:
    """The whole email, in the compact brief's own frame and styles (inline only: what mail clients keep)."""
    c = bc._C
    body = '<p style="' + c["head"] + '">Morning Brief · ' + esc(today_short) + "</p>"
    for a in view.alerts:
        body += '<div data-alert="' + esc(a.kind) + '" style="' + c["alert"] + '">' + "<br>".join(esc(x) for x in a.lines) + "</div>"
    total = ' data-needs-total="' + str(view.n_items) + '"'
    if view.main:
        body += '<p data-needs-head=""' + total + ' style="' + c["h"] + '">Needs you</p>'
    for i, it in enumerate(view.main, 1):
        body += _need(it, "main", str(i) + ". " + it.line)
    words = needs_words(view)
    if words:
        body += (
            "<p data-needs-" + ("unread" if view.unread else "quiet") + '=""' + total + ' style="' + c["lead"] + '">' + esc(words) + "</p>"
        )
    body += '<p style="' + c["h"] + '">The numbers</p>'
    for m in view.metrics:
        body += '<p data-metric="' + m.key + '" data-source="' + esc(m.source) + '" data-as-of="' + esc(m.as_of) + '" data-q="' + m.key
        body += '" data-v="' + esc(m.value) + '"' + (' data-changed="1"' if m.changed else "") + ' style="' + c["p"] + '">'
        body += esc(_metric_text(view, m)) + "</p>"
    for t, sentence in view.trend_lines:
        body += '<p data-trend="' + t.kind + '" data-trend-mode="full" data-trend-key="' + esc(t.key) + '" style="' + c["p"] + '">'
        body += esc(sentence) + "</p>"
    if _shows_changed(view):
        changed_attr = ' data-changed="1"' if view.has_change else ""
        body += '<p data-what-changed=""' + changed_attr + ' style="' + c["p"] + '"><b>What changed.</b> ' + esc(view.changed) + "</p>"
    for r in view.recs:
        body += "<p" + bc._rec_attrs(r) + ' style="' + c["p"] + '"><b>Suggested today.</b> ' + esc(r.text)
        body += ((" <i>Shown because: " + esc(r.changed_because) + "</i>") if r.changed_because else "") + "</p>"
    if view.follow_up:
        body += '<p data-rec="follow_up" data-status="FOLLOW_UP" style="' + c["p"] + '">Follow-up due: '
        body += esc(str(view.follow_up.get("text") or "")) + "</p>"
    if view.respond_note:
        body += '<p style="' + c["small"] + '">' + esc(view.respond_note) + "</p>"
    if view.respond_url and view.respond_rec is not None:
        body += '<p style="' + c["small"] + '"><a data-respond="" style="' + c["link"] + '" href="' + esc(view.respond_url) + '">'
        body += "Answer (optional): done / not doing it / still deciding</a></p>"
    if view.also:
        body += '<p data-also-head="" style="' + c["h"] + '">Also open (' + str(len(view.also)) + ")</p>"
        for it in view.also:
            body += _need(it, "also", it.short)
    if view.unknown:
        body += '<p style="' + c["h"] + '">Not in yet</p>'
        for u in view.unknown:
            body += '<p data-unknown="" style="' + c["small"] + '">' + esc(u) + "</p>"
    body += '<p style="' + c["p"] + 'margin-top:14px;"><a data-detail-link="" style="' + c["link"] + '" href="' + esc(view.detail_url)
    body += '">' + esc(link_label(view.data_day)) + "</a></p>"
    body += '<p style="' + c["small"] + 'margin-top:10px;">' + bc.NOT_MEDICAL + "</p>"
    return bc._frame(body)
