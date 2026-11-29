"""daily_note.py — the deterministic daily exception note (#6394, owner decision 2026-11-29, option D).

OWNER-PRIVATE. The note is rendered from the day-scope evidence package (`intelligence.evidence_package`) and
the things only the owner can do. No model writes it. On a quiet day there is NO email: the absence of new
information is not a reason for a recap or a heartbeat, and intentional silence is a successful run.

THE DECISION RULE (fixed; `decide`)

  SEND when any of these holds
    1. the package holds a NEW recorded contextual event that OPENS a note (`event_opens`: every interpretive
       recorded event; a trip or a cycle start only when the package shows it changed what could be interpreted), or
    2. the package scores on a CROSS-DOMAIN topic (a "what followed the last times" line, two or more domains
       moving on one day, a multi-week trend, the composite rule, a source conflict, the multi-source anomaly
       verdict) whose sentence was not already sent, word for word, in the previous `REPEAT_DAYS` days, or
    3. it scores on a SINGLE-SOURCE deviation (one device's number off its own baseline: the device's app shows the
       same thing) that is LARGE (`SINGLE_SOURCE_LARGE_POINTS`) or PERSISTENT (`SINGLE_SOURCE_PERSIST_DAYS`). A
       routine single-source deviation never opens a note on its own (owner, 2026-11-29); it is a supporting line
       when a note is open for another reason (`SINGLE_SOURCE_OPENS_NOTE` True restores the wider rule), or
    4. a needs-you item OPENS a note under its class's policy (below), or
    5. a device-recorded heart-rhythm record is dated the data day (the compact brief's verified alert, kept).
  Otherwise SUPPRESS, and say which kind of silence it is (`SILENCE_REASONS`):
    no_meaningful_change           everything that normally reports was assessed and inside its range
    insufficient_evidence          something that normally reports could not be assessed (too little data)
    excluded_from_interpretation   something that normally reports is not compared because of recorded context
    no_new_information             the only material topics were sentences already sent, unchanged
    single_source_only             the only scored topics were routine single-source deviations
  A suppressed run never means "nothing changed" unless its class is the first one.

WHAT A SENT NOTE HOLDS (target `WORD_TARGET` words; a guideline, enforced softly by `fit`)

  * the lead: the single most decision-relevant topic, in plain words (`LEAD_FIRST`, then the package's own score). A recorded event leads and
    is acknowledged as a recorded fact, with what is therefore not being interpreted. No medical conclusion, no
    advice. The acknowledgement is never dropped to save words;
  * only the other topics that are material, each with its comparison and its n;
  * a cross-domain line where the package holds a SUPPORTED relationship that touches a topic shown, stated as an
    association with its n;
  * one line "Not assessed today: ..." whenever a domain that normally reports was excluded or insufficient, so
    silence about a domain is never read as reassurance. (Food is listed only as a needs-you gap: it does not
    normally report by a morning send. Lifting and habits have no deviation rule and are never assessed.);
  * at most `NEEDS_CEILING` needs-you items, due today;
  * one link, labelled as what it is: the public day record.
  No list of unchanged metrics, no recap, no recommendation, no answer link, no plan-band figure.

NEEDS-YOU IS NOT A TASK LIST (owner, 2026-11-29: "do not apply the same escalation philosophy to every outstanding
item"; "AJM should not repeatedly interrupt me to fulfil its own editorial or administrative processes")

  One policy per class (`NEEDS_POLICY`). An item OPENS a note only when it reaches a stage it has not been shown at;
  the stages are read from what earlier runs recorded, so a missed run surfaces it the next day and nothing repeats
  by age alone. An unchanged, previously communicated, non-urgent item never opens a note on its own.

    class             kind              opens a note                               afterwards
    pending_writes    time-sensitive    when new; once more at the queue's own     nothing
                                        stale mark (`PENDING_WRITES_STALE_DAYS`)
    food_export       data-quality      when the week's food can no longer be      nothing by age: only the next
                                        assessed; once more when the two-week       consequence
                                        checks lose their minimum
    habits_to_settle  weekly review     its Saturday, when there is something to   nothing on other days
                                        settle (the intended weekly review)
    chapter_draft     optional          once, when new                             one line in a note open for
                                                                                   another reason, at most weekly

  Why: a queued write holds something he was told was saved, and its context goes stale. A food gap matters when
  it changes what can be assessed, not when it gets older. The habits review is a review he chose, on its own day.
  A chapter draft is the platform's editorial process: telling him once is information, asking again is a chore.
  Alarm-backed owner steps (`operational.owner_actions`) arrive as their own email and are never items here.
  Ranking (`CLASS_ORDER`, #6397's): by what the wait holds up, then the longer wait, then key.

Pure: no AWS, no clock, no I/O.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

from common.pacific_time import day_in_words, parse_day_key, shift_day_key
from content import brief_compact as bc
from content.brief_format import esc

from intelligence import evidence_package as ep

FORMAT_VERSION = "exception-note-v1"
WORD_TARGET = 150  # the owner's 30 to 60 seconds; a guideline (`fit`), never a reason to drop an acknowledgement
TOPIC_CEILING = 3  # past the word target, this many topics stay in full and the rest are counted in one clause
NEEDS_CEILING = 3  # owner, 2026-11-29: no more than three
REPEAT_DAYS = ep.RESTATE_DAYS  # a sentence already sent, word for word, is not sent again inside this window
LINK_WORDS = "The public day record for "  # the one link says what it is (no private page exists)

SEND_REASONS = ("contextual_event", "significant_change", "verified_alert", "needs_you")
SILENCE_REASONS = (
    "no_meaningful_change",
    "insufficient_evidence",
    "excluded_from_interpretation",
    "no_new_information",
    "single_source_only",
)

CLASS_ORDER = ("chapter_draft", "pending_writes", "habits_to_settle", "food_export")
# One policy per class (module docstring). `stages` = how many times the class may open a note for one item.
NEEDS_POLICY = {
    "pending_writes": {"kind": "time_sensitive", "stages": 2},
    "food_export": {"kind": "data_quality", "stages": 2},
    "habits_to_settle": {"kind": "weekly_review", "stages": 1},
    "chapter_draft": {"kind": "optional", "stages": 1},
}
PENDING_WRITES_STALE_DAYS = 3  # coach.pending_writes.DEAD_MAN_DAYS: the queue's own "its context is going stale" mark
FOOD_GAP_AFFECTS_WEEK_DAYS = 7 - ep.min_complete_food_days(7) + 1  # the trailing week cannot reach the weekly minimum
FORTNIGHT_MIN_COMPLETE = 5  # the composite rule's own minimum of complete food days in 14 (evidence module)
RIDE_ALONG_DAYS = 7  # an optional item already told: at most one supporting line a week
# A trip and a cycle start are recorded context. They open a note, and make a day trial-eligible, only when the
# package shows they changed what could be interpreted (a domain is excluded because of them). Consumer rule over
# the package, owner 2026-11-29; the event classes themselves stay in `evidence_core.EVENT_KINDS`.
CONDITIONAL_EVENT_KINDS = ("travel", "experiment_cycle_start")
HABITS_WEEKDAY = 5  # Saturday: the weekly cadence the habits queue has had since #4622 / #5821
_QUEUE_WORDS = {"chapter_draft": "chapter drafts", "pending_writes": "queued writes", "habits_to_settle": "habits to settle"}

# THE LEAD is the first new material topic in this order: a recorded event, then the composite "reconsider" rule,
# then a stored alert (`LEAD_FIRST`, prefix match); after those, the topic the package scores highest, and at equal
# points the measured deviation before the history that explains it, then trends, conflicts and streaks (`TIE_ORDER`).
LEAD_FIRST = ("context:", "trend:deficit_strain", "alert:")
TIE_ORDER = ("dev:", "cross:", "trend:", "conflict:", "streak:")
# A "what followed the last times" line already states the deviation it speaks to, so that deviation is not listed twice.
_SPEAKS_TO = {"rec_next": "dev:rec", "dW_next": "dev:weight_change", "sleep_next": "dev:sleep_h"}
_DOMAIN_WORDS = {
    "D.sleep": "sleep",
    "D.recovery": "recovery",
    "D.hrv": "HRV",
    "D.rhr": "resting heart rate",
    "D.weight": "weight",
    "D.steps": "steps",
    "D.nutrition": "food",
}
_DOMAIN_ORDER = tuple(_DOMAIN_WORDS)
# Plain words for each event kind in `evidence_core.EVENT_KINDS` (the ONE place a kind is classed interpretive or
# routine). The kind and the date are all a note ever states: never a reason, a title, a name or a dose.
_EVENT_WORDS = {
    "sick_day": "a sick day",
    "travel": "a trip",
    "clinical_event": "a clinical event",
    "medication_start": "a medication start",
    "medication_stop": "a medication stop",
    "medication_dose_change": "a medication dose change",
    "hr_regime_change": "a heart-rate regime change",
    "hr_regime_exit": "the end of a heart-rate regime",
    "nutrition_strategy_change": "a change of the calorie target",
    "training_strategy_change": "a change of training plan",
    "appointment": "an appointment",
    "experiment_cycle_start": "the start of an experiment cycle",
}
_HR_EVENT_WORDS = _EVENT_WORDS["hr_regime_change"]
_CONDITION_WORDS = {
    "high_steps": "high-step days",
    "low_steps": "low-step days",
    "high_strain": "high-strain days",
    "low_kcal": "low-calorie days",
    "high_kcal": "high-calorie days",
    "short_sleep": "short nights",
    "late_onset": "late nights",
}
_OUTCOME_WORDS = {
    "rec_next": ("recovery the next morning", ""),
    "dW_next": ("the next-morning weight change", " lb"),
    "sleep_next": ("sleep the following night", " h"),
}
_METRIC_TOPIC = {
    "sleep_h": "dev:sleep_h",
    "rec": "dev:rec",
    "hrv": "dev:hrv",
    "rhr": "dev:rhr",
    "dW": "dev:weight_change",
    "steps": "dev:steps",
}
_METRIC_TOPIC["kcal"] = "dev:kcal"
_FALLING = {"trend:recovery_falling": ("T.recovery", "recovery", ""), "trend:sleep_falling": ("T.sleep", "sleep", " h")}
_FALLING["trend:steps_falling"] = ("T.steps", "steps", "")

ACK_WORDS = "Recorded for "
ACK_CLOSE = "This states what was recorded; it draws no conclusion from it."
NOT_ASSESSED_WORDS = "Not assessed today: "
ADMIN_LEAD = "This note is here for the step below, not for a change in your numbers."
ALERT_LEAD = "This note is here for the device record above. It is shown as recorded and nothing is concluded from it."
ADMIN_ASSESSED = "What could be assessed was inside its usual range."
ADMIN_INSUFFICIENT = "There is not enough data to say whether anything changed."

# What a note may never say unless the package verdict is `no_meaningful_change` (and then only `ADMIN_ASSESSED`).
REASSURANCE_RE = re.compile(
    r"\bnothing (?:material |important |meaningful |new )?(?:has )?changed\b|\bno (?:meaningful |material |important )?changes?\b"
    r"|\binside (?:its|their) usual range\b|\ball clear\b|\bon track\b|\bnothing to worry\b|\bas expected\b|\bnormal\b|\bnothing needs\b",
    re.I,
)
# A deterministic note states records and comparisons. It never advises, diagnoses or names a cause.
MEDICAL_RE = re.compile(
    r"\byou should\b|\bsee (?:a|your) (?:doctor|physician|cardiologist|clinician)\b|\bdiagnos\w*|\btreatment\b|\bdos(?:e|age)\b"
    r"|\bsymptoms?\b|\bcaused by\b|\bbecause you\b|\bis (?:safe|unsafe|dangerous|harmless)\b",
    re.I,
)
_FOOD_DAY_RE = re.compile(r"(?:the last is|the most recent on) ([A-Z][a-z]+ \d{1,2})")
_WORD = re.compile(r"[A-Za-z0-9][\w'’.,%/:+−-]*")


def words(text: str) -> int:
    return len(_WORD.findall(text or ""))


# ── small formatting helpers ─────────────────────────────────────────────────────────────────────────────────────


def _n(x: Any, nd: int = 1) -> str:
    try:
        f = float(x)
    except (TypeError, ValueError):
        return "unknown"
    if nd == 0 or f == int(f):
        return f"{int(round(f)):,}"
    return f"{f:.{nd}f}"


def _join(parts: Sequence[str]) -> str:
    parts = [p for p in parts if p]
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def _days_words(n: int) -> str:
    return "1 day" if n == 1 else str(max(0, n)) + " days"


def _waiting(n: int) -> str:
    return "new today" if n <= 0 else "waiting " + _days_words(n)


def _plural(n: int, one: str, many: str) -> str:
    return str(n) + " " + (one if n == 1 else many)


def days_between(a: Any, b: Any) -> Optional[int]:
    da, db = parse_day_key(str(a or "")), parse_day_key(str(b or ""))
    return (db - da).days if da and db else None


def sentence_id(sentence: str) -> str:
    """The identity of a sentence for the repeat rule: a short hash, so no health text is copied onto the run row."""
    return hashlib.sha256(sentence.encode("utf-8")).hexdigest()[:16]


# A stored verdict or a streak carries no measured value of its own, so its sentence differs from yesterday's only by
# the date. Its identity for the repeat rule is the topic and its level: said once, then again when the level changes
# or the window has passed. Every other topic's identity is its sentence, which changes when its numbers do.
_LEVEL_IDENTITY = ("alert:", "streak:")


def repeat_id(topic: Mapping[str, Any], sentence: str) -> str:
    if str(topic["id"]).startswith(_LEVEL_IDENTITY):
        return sentence_id("topic|" + str(topic["id"]) + "|" + str(topic.get("level", "")))
    return sentence_id(sentence)


# ── needs-you: the items (pure; each takes facts already read) ───────────────────────────────────────────────────


@dataclass(frozen=True)
class Item:
    key: str  # one of CLASS_ORDER
    what: str  # what it is and how long it has waited: one clause, counts and days only
    action: str  # the step, in a few words
    waited_days: int = 0
    parts: tuple = ()  # ((stable id, days waited, stage), ...): what the policy reads and the run row records

    @property
    def line(self) -> str:
        return self.what + ". " + self.action


def chapter_item(drafts: Sequence[Mapping[str, Any]], today: str) -> Optional[Item]:
    """`drafts` = [{"week": int | None, "day": the day it was drafted}]. Week number and wait only, never a title."""
    rows = sorted((d for d in drafts or [] if isinstance(d, Mapping) and d.get("day")), key=lambda d: str(d["day"]))
    if not rows:
        return None
    ages = [max(0, days_between(d["day"], today) or 0) for d in rows]
    weeks = [str(int(d["week"])) for d in rows if d.get("week") is not None]
    if len(rows) == 1:
        what = "Chapter draft" + (" for week " + weeks[0] if weeks else "") + ", " + _waiting(ages[0])
        action = "Approve or ask for changes in its preview email."
    else:
        what = str(len(rows)) + " chapter drafts" + (" (weeks " + _join(weeks) + ")" if weeks else "") + ", the oldest " + _waiting(ages[0])
        action = "Approve or ask for changes in each preview email."
    parts = tuple(("chapter_draft:" + str(d["day"]), a, 0) for d, a in zip(rows, ages))
    return Item("chapter_draft", what, action, ages[0], parts)


def pending_writes_item(enqueued_days: Sequence[Any], today: str) -> Optional[Item]:
    """`enqueued_days` = the Pacific day each open queued write was enqueued. A count and the oldest wait only."""
    days = sorted(str(d) for d in enqueued_days or [] if d)
    if not days:
        return None
    ages = {d: max(0, days_between(d, today) or 0) for d in days}
    oldest = ages[days[0]]
    what = _plural(len(days), "queued write", "queued writes") + " awaiting your yes or no, " + ("the oldest " if len(days) > 1 else "")
    parts = tuple(("pending_writes:" + d, a, 1 if a >= PENDING_WRITES_STALE_DAYS else 0) for d, a in sorted(ages.items()))
    return Item("pending_writes", what + _waiting(oldest), "Approve or discard in a Claude session.", oldest, parts)


def habits_item(skips: Sequence[tuple], today: str) -> Optional[Item]:
    """`skips` = [(day, n unconfirmed daily habits)]. On the queue's weekly day only; counts, never a habit name."""
    d = parse_day_key(str(today or ""))
    rows = sorted((str(day), int(n)) for day, n in skips or [] if day and int(n) > 0)
    if d is None or d.weekday() != HABITS_WEEKDAY or not rows:
        return None
    oldest = max(0, days_between(rows[0][0], today) or 0)
    n = sum(c for _, c in rows)
    what = _plural(n, "habit entry", "habit entries") + " to settle from " + _plural(len(rows), "day", "days")
    return Item("habits_to_settle", what, "Mark each done or not done in Habitify.", oldest, (("habits_to_settle:" + str(today), 0, 0),))


def food_facts(package: Mapping[str, Any]) -> dict:
    """THE one read of food completeness a note may state, from the package's own food-day rule
    (`health.nutrition_logging`): `gap` = consecutive days up to the data day with no day confirmed complete,
    `last_complete` = the day before that gap, `complete_14` = days confirmed complete in the 14 to the data day.
    The gap item and the caveat on the "worth reconsidering" line both read THIS, so they name the same last day
    and cannot disagree. `consistent` is the arithmetic that must hold between the two counts."""
    streaks = package.get("streaks") or {}
    gap = int((streaks.get("S.food_gap") or {}).get("days") or 0)
    complete = int((streaks.get("S.intake_14d") or {}).get("n") or 0)
    return {
        "gap": gap,
        "last_complete": shift_day_key(package["period"]["end"], -gap),
        "complete_14": complete,
        "consistent": complete + min(gap, 14) <= 14,
    }


def food_item(package: Mapping[str, Any]) -> Optional[Item]:
    """The standing input gap, COUNTED (`food_facts`) and stated with its CONSEQUENCE: an item exists only once the
    gap changes what can be assessed. Stage 0: the trailing week can no longer hold the weekly minimum of complete
    days. Stage 1: the last 14 days no longer hold the two-week checks' minimum. One clause, no explanation, nothing
    about what was or was not eaten; missing data is never worded as an outcome."""
    f = food_facts(package)
    gap, last = f["gap"], f["last_complete"]
    if gap < FOOD_GAP_AFFECTS_WEEK_DAYS:
        return None
    stage = 1 if f["complete_14"] < FORTNIGHT_MIN_COMPLETE else 0
    so = ", so the two-week intake checks cannot run" if stage else ", so this week's food cannot be assessed"
    what = "No food day confirmed complete for " + _days_words(gap) + " (the last is " + day_in_words(last, weekday=False) + ")" + so
    return Item("food_export", what, "Export from MacroFactor when convenient.", gap, (("food_export:" + last, gap, stage),))


def rank(items: Sequence[Optional[Item]]) -> list:
    """THE ranking rule (#6397's, unchanged): class order, then the longer wait, then key. Deterministic."""
    known = [i for i in items if i is not None and i.key in CLASS_ORDER]
    return sorted(known, key=lambda i: (CLASS_ORDER.index(i.key), -int(i.waited_days), i.key))


def _last(last_shown: Mapping[str, Any], pid: str) -> tuple:
    """(stage last shown at, data day last shown) for a part; (-1, None) when it was never shown."""
    rec = (last_shown or {}).get(pid)
    if rec is None:
        return -1, None
    if isinstance(rec, Mapping):
        return int(rec.get("stage", 0)), rec.get("day")
    return int(rec), None


def opens(item: Item, last_shown: Mapping[str, Any]) -> bool:
    """Does `item` OPEN a note today? Yes when some part is at a stage it has not been shown at (never shown = -1)."""
    return any(int(stage) > _last(last_shown, pid)[0] for pid, _age, stage in item.parts)


def rides_along(item: Item, last_shown: Mapping[str, Any], data_day: str) -> bool:
    """An optional item already told once: one line in a note that is open for another reason, at most weekly."""
    if NEEDS_POLICY[item.key]["kind"] != "optional" or opens(item, last_shown):
        return False
    days = [days_between(_last(last_shown, pid)[1], data_day) for pid, _a, _s in item.parts]
    return all(d is not None and d >= RIDE_ALONG_DAYS for d in days)


def opening_items(items: Sequence[Optional[Item]], last_shown: Mapping[str, Any]) -> list:
    """The ranked items that open a note today, at most `NEEDS_CEILING`. One past the ceiling stays unshown and
    opens tomorrow."""
    return [i for i in rank(items) if opens(i, last_shown)][:NEEDS_CEILING]


# ── topics: which are material, and each one's sentence ──────────────────────────────────────────────────────────


def material_topics(package: Mapping[str, Any]) -> list:
    """The package's new, non-administrative topics that are a recorded event or score, lead first."""
    new = [t for t in package["topics"] if t["new"] and not t["admin"]]
    keep = [
        t
        for t in new
        if t["state"] == ep.EvidenceState.MATERIAL_CONTEXTUAL_EVENT.value or (t["points"] and t["state"] == "significant_change")
    ]

    def order(t: Mapping[str, Any]) -> tuple:
        first = next((i for i, p in enumerate(LEAD_FIRST) if t["id"].startswith(p)), len(LEAD_FIRST))
        tie = next((i for i, p in enumerate(TIE_ORDER) if t["id"].startswith(p)), len(TIE_ORDER))
        dom = _DOMAIN_ORDER.index(t["domain"]) if t.get("domain") in _DOMAIN_ORDER else len(_DOMAIN_ORDER)
        return (first, -int(t["points"]), tie, dom, t["id"])

    return sorted(keep, key=order)


def _event_words(item: Mapping[str, Any]) -> str:
    kind = str(item.get("kind") or "")
    if kind in _EVENT_WORDS:
        return _EVENT_WORDS[kind]
    return _HR_EVENT_WORDS if any(d in ("D.hrv", "D.rhr", "D.recovery") for d in item.get("excludes") or ()) else "a recorded event"


def event_opens(package: Mapping[str, Any], topic: Mapping[str, Any]) -> bool:
    """Does this recorded-event topic open a note and make the day trial-eligible? Every interpretive recorded event
    does, whatever its measurements' source. A `CONDITIONAL_EVENT_KINDS` event does only when some domain of the
    package is excluded because of it; otherwise it is stated as a supporting line in a note open for another reason."""
    if not str(topic["id"]).startswith("context:"):
        return False
    if str(topic.get("level")) not in CONDITIONAL_EVENT_KINDS:
        return True
    cited = set(topic.get("cites") or ())
    return any((d or {}).get("excluded_by") in cited for d in (package.get("domains") or {}).values())


def supporting_event_line(package: Mapping[str, Any], topics: Sequence[Mapping[str, Any]]) -> str:
    ctx = package.get("context") or {}
    events = [ctx[c] for t in topics for c in t["cites"] if c in ctx]
    if not events:
        return ""
    return "Also recorded for " + day_in_words(events[0]["date"]) + ": " + _join(sorted({_event_words(e) for e in events})) + "."


def acknowledgement(package: Mapping[str, Any], topics: Sequence[Mapping[str, Any]]) -> str:
    """The recorded fact, what is therefore not being interpreted, and nothing else. '' when no event is new."""
    ctx = package.get("context") or {}
    ids = [c for t in topics if t["id"].startswith("context:") for c in t["cites"] if c in ctx]
    events = [ctx[c] for c in ids]
    if not events:
        return ""
    dom = package.get("domains") or {}
    by_day: dict = {}
    for e in events:
        by_day.setdefault(e["date"], []).append(e)
    out = []
    for day in sorted(by_day):
        kinds = sorted({_event_words(e) for e in by_day[day]}, key=lambda w: (w != _HR_EVENT_WORDS, w))
        out.append(ACK_WORDS + day_in_words(day) + ": " + _join(kinds) + ".")
    for eid, e in zip(ids, events):
        # what the PACKAGE actually excluded because of this event (a reading taken the next morning may still have
        # been compared): the note never says more was set aside than was
        excluded = [_DOMAIN_WORDS[d] for d in _DOMAIN_ORDER if (dom.get(d) or {}).get("excluded_by") == eid and d != "D.nutrition"]
        if not excluded:
            continue
        whole = len(excluded) >= len(_DOMAIN_ORDER) - 1
        what = "none of the day's numbers is" if whole else _join(excluded) + (" are not" if len(excluded) > 1 else " is not")
        # the package clips an open window at the send day, so its end is not known here: "for now", never a date
        span = "" if e["through"] == e["date"] else " for now"
        out.append(
            _cap(
                "because of "
                + ("it" if len(events) == 1 else _event_words(e))
                + ", "
                + what
                + " compared with your baseline"
                + span
                + (", and nothing is concluded from it." if len(excluded) == 1 else ", and nothing is concluded from them.")
            )
        )
    return " ".join(out + [ACK_CLOSE])


def _dev_sentence(t: Mapping[str, Any], package: Mapping[str, Any]) -> str:
    d = (package.get("domains") or {}).get(t["domain"]) or {}
    did, n = t["domain"], d.get("n")
    if did == "D.weight":
        change = float(d.get("change_vs_prev_day") or 0)
        side = "up" if change > 0 else "down"
        return f"Weight was {side} {_n(abs(change))} lb overnight, a larger move than the day-to-day changes of your last 28 days (n {n})."
    if did == "D.steps":
        return f"Steps were {_n(d.get('v'), 0)} against a median of {_n(d.get('same_weekday_median'), 0)} on your recent same weekdays (n {n})."
    if did == "D.nutrition":
        return f"Food logged was {_n(d.get('v'), 0)} kcal against a median of {_n(d.get('med28'), 0)} over {n} complete days."
    label, unit = {
        "D.sleep": ("Sleep last night", " h"),
        "D.recovery": ("Recovery this morning", ""),
        "D.hrv": ("HRV this morning", " ms"),
        "D.rhr": ("Resting heart rate this morning", " bpm"),
    }[did]
    v, med = (
        (f"{float(d.get('v') or 0):.1f}", f"{float(d.get('med28') or 0):.1f}") if did == "D.sleep" else (_n(d.get("v")), _n(d.get("med28")))
    )
    return f"{label} was {v}{unit} against a median of {med}{unit} over your last 28 days (n {n})."


def topic_sentence(t: Mapping[str, Any], package: Mapping[str, Any]) -> str:
    """One plain sentence for a material topic, with its comparison and its n. Never a band figure."""
    tid = t["id"]
    if tid.startswith("dev:") and t.get("domain"):
        return _dev_sentence(t, package)
    if tid == "cross:multi_domain":
        return f"{t['level']} domains moved on the same day."
    if tid.startswith("cross:") and ">" in tid:
        cond, oid = tid[6:].split(">", 1)
        o = (((package.get("analogues") or {}).get("A." + cond) or {}).get("followed_by") or {}).get(oid) or {}
        what, unit = _OUTCOME_WORDS.get(oid, (oid, ""))
        if o:
            num = (lambda x: f"{float(x):+.1f}") if oid == "dW_next" else _n
            return (
                f"After your {o['n']} earlier {_CONDITION_WORDS.get(cond, cond + ' days')}, {what} had a median of {num(o['median'])}{unit} "
                f"against {num(o['all_days_median'])}{unit} on all days; this time it was {num(o['this_time'])}{unit}. "
                "A pattern in your own record, not a cause."
            )
    if tid == "trend:weight_rate":
        wr = (package.get("trends") or {}).get("T.weight_rate") or {}
        rate, ci = float(wr.get("lb_per_wk") or 0), wr.get("ci95") or [None, None]
        a, b = sorted(abs(float(x)) for x in ci) if None not in ci else (None, None)
        likely = f" (likely {_n(a)} to {_n(b)}, n {wr.get('n')})" if a is not None else ""
        side = "faster" if wr.get("vs_plan_band") == "faster_than_band" else "slower"
        clear = "" if wr.get("interval_clear_of_band") else "; the likely range still overlaps the band"
        return f"Your 28-day weight trend is {'down' if rate < 0 else 'up'} {_n(abs(rate))} lb a week{likely}, {side} than your plan's weekly band{clear}."
    if tid in _FALLING:
        item_id, label, unit = _FALLING[tid]
        vals = [b[0] for b in ((package.get("trends") or {}).get(item_id) or {}).get("blocks", [])[-4:]]
        if len(vals) == 4 and None not in vals:
            nd = 0 if label == "steps" else 1
            return f"Your weekly average {label} has fallen three weeks running, from {_n(vals[0], nd)}{unit} to {_n(vals[3], nd)}{unit}."
    if tid == "trend:lift_regress":
        return f"The best estimated one-rep max of your last three sessions is 5% or more under the three before: {_join(t['level'].split(','))}."
    if tid == "trend:deficit_strain":
        f = food_facts(package)
        tail = t["text"].split("together with:", 1)[-1].strip()
        # the same last complete day the gap item names (`food_facts`): two windows, one fact, never two stories
        recent = (", the most recent on " + day_in_words(f["last_complete"], weekday=False)) if f["gap"] >= 1 and f["complete_14"] else ""
        return (
            "Worth reconsidering: your weight has run faster than your plan's weekly band for seven days or more, together with "
            f"{tail}. This rests on the {_plural(f['complete_14'], 'food day', 'food days')} confirmed complete in the last 14{recent}, "
            "so under-logging cannot be ruled out."
        )
    if tid == "streak:short_sleep":
        return "Last night was the third night in a row under 7.0 h of sleep."
    if tid == "streak:no_weigh_in":
        return "No weigh-in for three days, so the weight trend has not been updated."
    if tid == "streak:sessions_low":
        return f"{_plural(int(t['level'] or 0), 'lifting session', 'lifting sessions')} in the last 7 days."
    if tid == "alert:load":
        return "The stored training-load alert is on for " + day_in_words(package["period"]["end"]) + "."
    if tid == "alert:anomaly":
        return f"The anomaly detector's stored verdict for {day_in_words(package['period']['end'])} is {t['level']}: more than one source was outside its usual range."
    return _cap(str(t["text"]).rstrip(".")) + "."


def relationship_line(package: Mapping[str, Any], shown: Sequence[Mapping[str, Any]], recent: frozenset = frozenset()) -> tuple:
    """(line, repeat id) for one SUPPORTED relationship that touches a topic shown: an association, with its n.
    ("", "") when there is none, or when the same relationship in the same direction was stated inside the window."""
    ids = {t["id"] for t in shown}
    rows = (package.get("relationships") or {}).get("rows") or {}
    best, best_id = None, ""
    for rid, x, y, _lag, _text in ep.RELATIONSHIPS:
        row = rows.get(rid) or {}
        if row.get("status") != "supported" or not row.get("sign") or not ({_METRIC_TOPIC.get(x), _METRIC_TOPIC.get(y)} & ids):
            continue
        key = sentence_id("relationship|" + rid + "|" + str(row["sign"]))
        if key in recent:
            continue
        if best is None or abs(float(row["rho"])) > abs(float(best["rho"])):
            best, best_id = row, key
    if best is None:
        return "", ""
    how = "tend to rise and fall together" if best["sign"] > 0 else "tend to move in opposite directions"
    return f"In your record, {best['what']} {how}: an association, not a cause (rho {best['rho']}, n {best['n']}).", best_id


def not_assessed_line(package: Mapping[str, Any], acknowledged: bool = False) -> str:
    """The domains that normally report by a morning send and could not be assessed, each with its honest state."""
    reports = {did for did, _n2, _l, _u, _m, rep in ep.DOMAINS if rep}
    ctx, dom = package.get("context") or {}, package.get("domains") or {}
    excluded: dict = {}
    insufficient = []
    for na in package["verdict"]["not_assessed"]:
        did = na["domain"]
        if did not in reports:
            continue
        if na["state"] == ep.EvidenceState.EXCLUDED_FROM_INTERPRETATION.value:
            excluded.setdefault(str((dom.get(did) or {}).get("excluded_by") or ""), []).append(did)
        else:
            insufficient.append(did)
    parts = []
    above = [d for eid in excluded if acknowledged and (ctx.get(eid) or {}).get("in_period") for d in excluded[eid]]
    if above:
        parts.append(_join([_DOMAIN_WORDS[d] for d in _DOMAIN_ORDER if d in above]) + " (not compared, as above)")
    for eid in sorted(excluded):
        names = _join([_DOMAIN_WORDS[d] for d in _DOMAIN_ORDER if d in excluded[eid]])
        event = ctx.get(eid) or {}
        if acknowledged and event.get("in_period"):
            continue
        elif event:
            parts.append(
                f"{names} (not compared this week because of {_event_words(event)} recorded {day_in_words(event['date'], weekday=False)})"
            )
        else:
            parts.append(names + " (not compared this week because of recorded context)")
    forming = [d for d in insufficient if (dom.get(d) or {}).get("baseline_state")]
    if forming:  # a new baseline after a heart-rate regime: the package's own count, never a comparison
        st = dom[forming[0]]["baseline_state"]
        names = _join([_DOMAIN_WORDS[d] for d in _DOMAIN_ORDER if d in forming])
        parts.append(f"{names} (a new baseline is forming: {st.get('n')} of {st.get('needed')} mornings, so no comparison yet)")
    rest = [d for d in insufficient if d not in forming]
    if rest:
        parts.append(_join([_DOMAIN_WORDS[d] for d in _DOMAIN_ORDER if d in rest]) + " (not enough data to say)")
    return (NOT_ASSESSED_WORDS + "; ".join(parts) + ".") if parts else ""


# ── the decision and the view ────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Decision:
    send: bool
    reason_class: str  # one of SEND_REASONS or SILENCE_REASONS
    reasons: tuple = ()  # every send class that held (empty when suppressed)


def shadow_eligible(package: Mapping[str, Any]) -> bool:
    """Is this day eligible for the offline shadow evaluation of a model-written daily (owner, 2026-11-29)? Yes at
    the package's model threshold (score >= 3), and yes when the package holds a NEW material contextual event,
    whatever the score: the package raises that topic only for an event `evidence_core.EVENT_KINDS` classes as
    interpretive and recorded, so a routine event (an appointment) and a needs-you item never qualify on their own.
    Eligibility is not a model call: the deterministic note acknowledges every such event either way."""
    new_event = any(
        t["new"] and t["state"] == ep.EvidenceState.MATERIAL_CONTEXTUAL_EVENT.value and event_opens(package, t) for t in package["topics"]
    )
    return bool(package["materiality"]["trigger"]["model_eligible"] or new_event)


# ── what kind of thing opened the note (the owner's question: "do my apps already tell me this?") ────────────────
# A SINGLE-SOURCE deviation is one device's number off its own baseline (`dev:*`), or one source's streak or stored
# load alert: the device's own app shows the same thing. CROSS-DOMAIN is what no single app shows: a "what followed
# the last times" line, two or more domains moving together, a multi-week trend against the plan, a source conflict,
# the composite rule, the multi-source anomaly verdict.
SINGLE_SOURCE_PREFIXES = ("dev:", "streak:", "alert:load")
SOURCE_APP = {
    "dev:sleep_h": "WHOOP",
    "dev:rec": "WHOOP",
    "dev:hrv": "WHOOP",
    "dev:rhr": "WHOOP",
    "dev:weight_change": "Withings",
    "dev:steps": "Apple Health",
    "dev:kcal": "MacroFactor",
    "streak:short_sleep": "WHOOP",
    "streak:no_weigh_in": "Withings",
    "streak:sessions_low": "Hevy",
    "alert:load": "the platform's own load ratio",
}
#: THE RULE (owner-approved 2026-11-29). False: a single-source deviation alone does NOT open a note. True is the
#: wider rule this replaced (any scored topic opens one), kept as a one-line switch. It still appears as a supporting line when a note is open for
#: another reason, and the package is unchanged, so evidence capture and shadow-trial eligibility are unaffected.
#: With False a note opens on a recorded event, a cross-domain topic, a needs-you item, a device rhythm record, or a
#: single-source deviation that is LARGE (`SINGLE_SOURCE_LARGE_POINTS`) or PERSISTENT (`SINGLE_SOURCE_PERSIST_DAYS`).
SINGLE_SOURCE_OPENS_NOTE = False  # owner, 2026-11-29: a routine single-source deviation does not justify a note
#: Large = the package's own strong level: a robust z of `evidence_package.Z_STRONG` (3.0) or more scores 2 points.
SINGLE_SOURCE_LARGE_POINTS = ep.POINTS_DEVIATION_STRONG
#: Persistent = the same single-source topic scored on this many consecutive data days, today included.
SINGLE_SOURCE_PERSIST_DAYS = 3


def is_single_source(topic_id: str) -> bool:
    return str(topic_id).startswith(SINGLE_SOURCE_PREFIXES)


def openers(package: Mapping[str, Any], fresh: Sequence[Mapping[str, Any]], prior_runs: Optional[Mapping[str, int]] = None) -> list:
    """The fresh non-event topics that may OPEN a note under the stricter option: every cross-domain topic; every
    topic on a day the package says two or more domains moved together; and a single-source topic that is large or
    has now scored `SINGLE_SOURCE_PERSIST_DAYS` days running (`prior_runs` = consecutive earlier days it scored)."""
    multi = any(t["id"] == "cross:multi_domain" and t["new"] and t["points"] for t in package["topics"])
    out = []
    for t in fresh:
        if t["id"].startswith("context:"):
            continue
        large = int(t["points"]) >= SINGLE_SOURCE_LARGE_POINTS
        persistent = int((prior_runs or {}).get(t["id"], 0)) + 1 >= SINGLE_SOURCE_PERSIST_DAYS
        if not is_single_source(t["id"]) or multi or large or persistent:
            out.append(t)
    return out


def trigger_type(view: "View", package: Optional[Mapping[str, Any]] = None) -> str:
    """The PRIMARY reason a sent note exists: the first of `view.categories` in the order event, cross_domain,
    single_source (a large or persistent one), needs_you, alert. '' when the note was not sent. `view.categories`
    holds every category that would have opened the note on its own."""
    return view.categories[0] if view.decision.send and view.categories else ""


def single_source_apps(view: "View") -> list:
    return sorted({SOURCE_APP.get(t, "one source") for t in view.material_ids if is_single_source(t)})


def decide(
    package: Mapping[str, Any],
    fresh: Sequence[Mapping[str, Any]],
    n_material: int,
    due: Sequence[Item],
    alerts: Sequence[Any],
    prior_runs: Optional[Mapping[str, int]] = None,
) -> Decision:
    """THE decision rule (module docstring). `fresh` = the material topics left after the repeat rule."""
    reasons = []
    if any(event_opens(package, t) for t in fresh):
        reasons.append("contextual_event")
    scored = [t for t in fresh if not t["id"].startswith("context:")]
    opening = scored if SINGLE_SOURCE_OPENS_NOTE else openers(package, fresh, prior_runs)
    if opening:
        reasons.append("significant_change")
    if alerts:
        reasons.append("verified_alert")
    if due:
        reasons.append("needs_you")
    if reasons:
        return Decision(True, reasons[0], tuple(reasons))
    if scored:
        return Decision(False, "single_source_only")
    if n_material:
        return Decision(False, "no_new_information")
    state = str(package["verdict"]["state"])
    return Decision(False, state if state in SILENCE_REASONS else "no_new_information")


@dataclass
class View:
    data_day: str
    decision: Decision
    verdict: str
    ack: str
    lead: str
    lead_kind: str  # event | topic | admin
    lines: list  # the other material topics' sentences
    more: int  # material topics counted, not shown
    relationship: str
    relationship_id: str
    not_assessed: str
    needs: list
    unread: list
    alerts: list
    detail_url: str
    shown_ids: list = field(default_factory=list)  # sentence ids of every topic sentence in the note
    topics_shown: list = field(default_factory=list)
    repeats_suppressed: int = 0
    length_trims: list = field(default_factory=list)
    material_ids: list = field(default_factory=list)  # every fresh material topic, shown or folded (the trigger type reads it)
    categories: list = field(default_factory=list)  # EVERY category that would have opened this note on its own


def build(
    *,
    package: Mapping[str, Any],
    items: Sequence[Optional[Item]] = (),
    last_shown: Optional[Mapping[str, int]] = None,
    recent_sentences: Sequence[str] = (),
    alerts: Sequence[Any] = (),
    unread: Sequence[str] = (),
    site_url: str = "",
    prior_runs: Optional[Mapping[str, int]] = None,
) -> View:
    """Pure assembly: which topics are fresh, which items are due, the decision, and the sentences of the note.
    The food-gap item is ALWAYS derived here from this package (`food_facts`); one handed in is ignored, so a note's
    food statements have one source."""
    day = package["period"]["end"]
    items = [i for i in items or () if i is not None and i.key != "food_export"] + [food_item(package)]
    # "n domains moved together" is never a sentence of its own (the list shows it), so it is never a reason either
    material = [t for t in material_topics(package) if t["id"] != "cross:multi_domain"]
    seen = set(recent_sentences or ())
    fresh, sentences, repeats = [], {}, 0
    for t in material:
        s = "" if t["id"].startswith("context:") else topic_sentence(t, package)
        if s and repeat_id(t, s) in seen:
            repeats += 1
            continue
        fresh.append(t)
        sentences[t["id"]] = s
    due = opening_items(items, last_shown or {})
    decision = decide(package, fresh, len(material), due, alerts, prior_runs)
    if decision.send:  # an optional item already told once rides along, one line, at most weekly; it opened nothing
        riders = [i for i in rank(items) if i not in due and rides_along(i, last_shown or {}, day)]
        due = (due + riders)[:NEEDS_CEILING]
    opening_events = [t for t in fresh if event_opens(package, t)]
    ack = acknowledgement(package, opening_events)
    also_recorded = supporting_event_line(package, [t for t in fresh if t["id"].startswith("context:") and t not in opening_events])
    spoken = {_SPEAKS_TO.get(t["id"].split(">", 1)[-1]) for t in fresh if t["id"].startswith("cross:") and ">" in t["id"]}
    # not listed: "n domains moved together" (the list below shows it) and a deviation its own history line states
    body = [t for t in fresh if not t["id"].startswith("context:") and t["id"] != "cross:multi_domain" and t["id"] not in spoken]
    verdict = str(package["verdict"]["state"])
    if ack:
        lead, lead_kind, rest = ack, "event", body
    elif body:
        lead, lead_kind, rest = sentences[body[0]["id"]], "topic", body[1:]
    else:
        tail = ADMIN_ASSESSED if verdict == "no_meaningful_change" else ADMIN_INSUFFICIENT if verdict == "insufficient_evidence" else ""
        lead, lead_kind, rest = ((ADMIN_LEAD if due or not alerts else ALERT_LEAD) + (" " + tail if tail else "")), "admin", []
    shown = list(rest)  # every material topic, unless the note runs past the word target (`fit`)
    in_note = ([] if ack or not body else [body[0]]) + shown
    relationship, relationship_id = relationship_line(package, in_note, frozenset(seen))
    opened_by = [t["id"] for t in (fresh if SINGLE_SOURCE_OPENS_NOTE else opening_events + openers(package, fresh, prior_runs))]
    multi = any(t["id"] == "cross:multi_domain" and t["new"] and t["points"] for t in package["topics"])
    cats = []
    if opening_events:
        cats.append("event")
    scored_open = [t for t in opened_by if not t.startswith("context:")]
    if any(not is_single_source(t) for t in scored_open) or (multi and scored_open):
        cats.append("cross_domain")
    if any(is_single_source(t) for t in scored_open) and not multi:
        cats.append("single_source")
    if opening_items(items, last_shown or {}):
        cats.append("needs_you")
    if alerts:
        cats.append("alert")
    return View(
        data_day=day,
        decision=decision,
        verdict=verdict,
        ack=ack,
        lead=lead,
        lead_kind=lead_kind,
        lines=[sentences[t["id"]] for t in shown] + ([also_recorded] if also_recorded else []),
        more=0,
        relationship=relationship,
        relationship_id=relationship_id,
        not_assessed=not_assessed_line(package, acknowledged=bool(ack)),
        needs=list(due),
        unread=list(unread or ()),
        alerts=list(alerts or ()),
        detail_url=site_url.rstrip("/") + "/data/day/" + day + "/",
        shown_ids=[repeat_id(t, sentences[t["id"]]) for t in in_note] + ([relationship_id] if relationship_id else []),
        topics_shown=[t["id"] for t in fresh if t["id"].startswith("context:")] + [t["id"] for t in in_note],
        repeats_suppressed=repeats,
        material_ids=[t["id"] for t in fresh],
        categories=cats if decision.send else [],
    )


# What yields, in order, when a note runs past WORD_TARGET. The acknowledgement, the lead, the not-assessed line,
# the needs-you items, alerts and the link never yield: the target is a guideline, not a reason to hide something.
FIT_STEPS = ("relationship", "extra_topics")


def fit(view: View, today_short: str) -> View:
    for step in FIT_STEPS:
        if words(render_text(view, today_short)) <= WORD_TARGET:
            break
        if step == "relationship" and view.relationship:
            view.shown_ids = [x for x in view.shown_ids if x != view.relationship_id]
            view.relationship = view.relationship_id = ""
            view.length_trims.append(step)
        elif step == "extra_topics":
            keep = TOPIC_CEILING - (0 if view.lead_kind == "event" else 1)
            drop = len(view.lines) - keep
            if drop <= 0:
                continue
            view.more += drop
            view.shown_ids = view.shown_ids[: len(view.shown_ids) - drop]  # the relationship line has already yielded
            view.topics_shown = view.topics_shown[: len(view.topics_shown) - drop]
            view.lines = view.lines[:keep]
            view.length_trims.append(step)
    return view


# ── render ───────────────────────────────────────────────────────────────────────────────────────────────────────


def link_label(data_day: str) -> str:
    return LINK_WORDS + day_in_words(data_day)


def subject(view: View, today_short: str) -> str:
    """Keeps the `Morning Brief | <day>` prefix (mail filters key on it). Says why the note exists, in a few words."""
    parts = []
    if view.alerts:
        parts.append(_plural(len(view.alerts), "alert", "alerts"))
    if view.lead_kind == "event":
        parts.append("A recorded event")
    n = len(view.lines) + view.more + (1 if view.lead_kind == "topic" else 0)
    if n:
        parts.append(_plural(n, "change", "changes"))
    if view.needs:
        parts.append(_plural(len(view.needs), "thing needs you", "things need you"))
    return "Morning Brief | " + today_short + " | " + " · ".join(parts or ["Note"])


def _more_words(view: View) -> str:
    return ("and " + _plural(view.more, "more change", "more changes") + ", not listed.") if view.more else ""


def _unread_words(view: View) -> list:
    return ["The " + _QUEUE_WORDS.get(k, k) + " list could not be read today." for k in view.unread]


def render_text(view: View, today_short: str) -> str:
    """The plain-text part. Alert lines start with 'ALERT ' (device records, shown as recorded)."""
    out = ["Morning Brief · " + today_short, ""]
    for a in view.alerts:
        out += ["ALERT " + x for x in a.lines] + [""]
    out += [view.lead]
    if view.lines or view.more:
        out += ["", "Also today:"]
        out += ["• " + s for s in view.lines] + ([f"• {_more_words(view)}"] if view.more else [])
    if view.relationship:
        out += ["", view.relationship]
    if view.not_assessed:
        out += ["", view.not_assessed]
    if view.needs:
        out += ["", "Needs you:"] + [str(i) + ". " + it.line for i, it in enumerate(view.needs, 1)]
    out += [""] + _unread_words(view) if view.unread else []
    out += ["", link_label(view.data_day) + ": " + view.detail_url, bc.NOT_MEDICAL]
    return "\n".join(out)


def render_html(view: View, today_short: str) -> str:
    """The whole email, in the compact brief's own frame and inline styles (what mail clients keep)."""
    c = bc._C
    body = '<p style="' + c["head"] + '">Morning Brief · ' + esc(today_short) + "</p>"
    for a in view.alerts:
        body += '<div data-alert="' + esc(a.kind) + '" style="' + c["alert"] + '">' + "<br>".join(esc(x) for x in a.lines) + "</div>"
    body += '<p data-note-lead="' + view.lead_kind + '" style="' + c["lead"] + '">' + esc(view.lead) + "</p>"
    if view.lines or view.more:
        body += '<p style="' + c["h"] + '">Also today</p>'
        for s in view.lines:
            body += '<p data-note-topic="" style="' + c["p"] + '">' + esc(s) + "</p>"
        if view.more:
            body += '<p data-note-more="' + str(view.more) + '" style="' + c["p"] + '">' + esc(_more_words(view)) + "</p>"
    if view.relationship:
        body += '<p data-note-relationship="" style="' + c["p"] + '">' + esc(view.relationship) + "</p>"
    if view.not_assessed:
        body += '<p data-not-assessed="" style="' + c["p"] + '">' + esc(view.not_assessed) + "</p>"
    if view.needs:
        body += '<p data-needs-head="" style="' + c["h"] + '">Needs you</p>'
        for i, it in enumerate(view.needs, 1):
            body += '<p data-need="' + esc(it.key) + '" data-waited-days="' + str(int(it.waited_days)) + '" style="' + c["p"] + '">'
            body += esc(str(i) + ". " + it.line) + "</p>"
    for u in _unread_words(view):
        body += '<p data-unknown="" style="' + c["small"] + '">' + esc(u) + "</p>"
    body += '<p style="' + c["p"] + 'margin-top:14px;"><a data-detail-link="" style="' + c["link"] + '" href="' + esc(view.detail_url)
    body += '">' + esc(link_label(view.data_day)) + "</a></p>"
    body += '<p style="' + c["small"] + 'margin-top:10px;">' + bc.NOT_MEDICAL + "</p>"
    return bc._frame(body)


# ── the hard checks: what a rendered note may never do (a violation sends the failure notice instead) ────────────


def check(view: View, text: str, html: str, package: Mapping[str, Any]) -> list:
    """Every hard violation in one rendered note, as codes. Run on what would be sent."""
    out = []
    body = "\n".join(x for x in text.splitlines() if not x.startswith("ALERT "))
    reassure = REASSURANCE_RE.search(body.replace(ADMIN_ASSESSED, "") if view.verdict == "no_meaningful_change" else body)
    if reassure:
        out.append("reassurance")
    new_event = any(
        t["new"] and t["state"] == ep.EvidenceState.MATERIAL_CONTEXTUAL_EVENT.value and event_opens(package, t) for t in package["topics"]
    )
    if new_event and ACK_WORDS not in body:
        out.append("event_unacknowledged")
    if not_assessed_line(package) and NOT_ASSESSED_WORDS not in body:
        out.append("not_assessed_missing")
    if MEDICAL_RE.search(body.replace(bc.NOT_MEDICAL, "")):
        out.append("medical_conclusion")
    if bc.MISSED_RE.search(body):
        out.append("missed_wording")
    if bc.CLEARANCE_RE.search(body):
        out.append("clearance")
    if len(view.needs) > NEEDS_CEILING:
        out.append("needs_over")
    if html.count("data-detail-link") != 1 or html.count("<a ") != 1 or "/data/day/" not in html or esc(LINK_WORDS) not in html:
        out.append("detail_link")
    if not text.strip() or not html.strip():
        out.append("empty")
    # food completeness is stated from ONE read: the counts must be arithmetically possible together, and every
    # "last complete day" a note names must be the same day
    named = set(_FOOD_DAY_RE.findall(body))
    if not food_facts(package)["consistent"] or len(named) > 1:
        out.append("food_contradiction")
    # a sentence is kept whole or dropped whole: every line of the body ends its sentence
    for line in body.splitlines()[1:]:
        line = line.strip()
        if line and not line.startswith(LINK_WORDS) and line not in ("Needs you:", "Also today:") and line[-1] not in ".:":
            out.append("truncated")
            break
    return out
