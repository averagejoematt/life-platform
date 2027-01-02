"""narrative_pause_record.py — the ask grader's own record of the days no coach could follow up (#6748).

An ask with no machine check lapses for want of a coach's follow-up (`commitment_grading.evaluate`). While the coach
narratives are paused no coach can follow up, so those days are not part of its age, and after the pause it may not
lapse before its coach has had a turn. The operating profile cannot answer that alone: it remembers one change back, and
deleting the parameter erases even that. So the grader keeps the days itself, on one row of its own.

THE ROW. ``SYSTEM#narrative-pauses / DAYS#recorded``: ``paused_days`` (a string set) and ``recorded_to`` (the newest day
a run has judged). SYSTEM_STATE by the taxonomy's ``SYSTEM#`` rule: a reset neither tags nor wipes it. It is not written
until the first pause, so with no operating profile the grader writes what it always wrote.

NOTHING IS EVER TAKEN AWAY FROM IT. Days are added with ``ADD`` on a set, which is atomic and the same however often or in
whatever order it runs, so two overlapping runs merge and a run for an older day changes nothing. No day depends on
which asks a run managed to fetch. Growth is bounded by the calendar: at most one ten-character entry per day, a few
kilobytes per paused year, so nothing needs trimming and no trim can go wrong.

WHAT A RUN RECORDS, before it grades anything:
  * every day the profile in force says the coaches stood down (``narrative_cadence.standing_down``), judged afresh each
    run, so a pause written after that morning's run is still picked up;
  * when the last recorded day was a paused one, every day since it that no run recorded (nobody knows what it was, and
    the doubt goes to the ask), and today until the first narrative day. This is what survives a deleted parameter.

WHEN IN DOUBT NO ASK LAPSES. If the row cannot be read or written the answer is not ``known`` and the run lets nothing
lapse; the next good run decides. The same holds when the PROFILE cannot be read and a pause is on record, or the failure
is a passing one: the first day of a pause looks exactly like that. A profile that is denied or invalid with no pause on
record is the default profile, and the grader behaves as if there were none.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, NamedTuple

from common.pacific_time import parse_day_key

PK = "SYSTEM#narrative-pauses"
SK = "DAYS#recorded"
DAYS_FIELD = "paused_days"
MARK_FIELD = "recorded_to"

#: How far back a run looks for a pause it has no record of. Twice the longest window (90 days) is 180, so an ask whose
#: unrecorded pause is older than this has long been decided. It bounds the first write and one mistyped `since`; days
#: already on the record are never subject to it.
LOOK_BACK_DAYS = 400

#: Profile failures that do not pass by themselves: they read as the default profile unless a pause is on record.
_LASTING_FAULTS = ("ClientError.AccessDenied", "InvalidJSON", "InvalidDocument")


def _date(day: str) -> date:
    """A day key as a date. Anything else raises: in `record` that ends in "not known", never in a guess."""
    parsed = parse_day_key(day)
    if parsed is None:
        raise ValueError(f"not a YYYY-MM-DD day: {day!r}")
    return parsed


class PauseRecord(NamedTuple):
    """What one grading run knows of the paused days. ``known`` False: no ask may lapse in this run."""

    known: bool
    days: frozenset
    table: Any
    today: str
    logger: Any

    def lets_lapse(self, ask: dict, created: date, limit_days: int) -> bool:
        """True when an ask made on ``created`` may lapse today for want of follow-up, pauses considered."""
        if not self.known:
            return False
        lived_through = [d for d in self.days if created.isoformat() < d <= self.today]
        if (_date(self.today) - created).days - len(lived_through) <= limit_days:
            return False
        return not lived_through or self._coach_has_had_a_turn(ask, max(lived_through))

    def _coach_has_had_a_turn(self, ask: dict, last_paused: str) -> bool:
        """True once the ask's coach has written on or after the first scheduled narrative day past ``last_paused``.

        The narrative itself is the evidence, not the calendar: the grader runs hours before the brief, and a
        scheduled run can fail or be held. Read only for an ask that would otherwise lapse. Unreadable is no."""
        from coach import narrative_cadence

        if narrative_cadence.retired(self.today):
            return True  # the one-way stop (#6395) closes its asks by its own rule
        day, first = _date(last_paused), None
        while first is None and day.isoformat() < self.today:
            day += timedelta(days=1)
            first = day.isoformat() if narrative_cadence.is_narrative_day(day) else None
        if first is None:
            return False
        pk = ask.get("pk") or f"COACH#{ask.get('coach_id', '')}"
        try:
            resp = self.table.query(
                KeyConditionExpression="pk = :pk AND sk BETWEEN :s AND :e",
                ExpressionAttributeValues={":pk": pk, ":s": f"OUTPUT#{first}", ":e": f"OUTPUT#{self.today}#~"},
                ConsistentRead=True,
                Limit=1,
            )
            return bool(resp.get("Items"))
        except Exception as e:  # noqa: BLE001
            self.logger.warning("[#6748] could not read whether %s has written since the pause, so its ask stays open: %s", pk, e)
            return False


def _profile_fault_may_hide_a_pause(today: date, newest: str, days: set) -> bool:
    """True when this process could not read the operating profile and a pause may be in force."""
    from ai import operating_profile

    # Read directly, not through the cadence: there a reader that raises answers as if there were no pause, and here
    # that is the doubt itself. Raised, it reaches `record`, and no ask lapses.
    paused_now = operating_profile.narrative_mode(today).paused
    fault = operating_profile.read_fault()
    return bool(fault) and (paused_now or newest in days or not fault.startswith(_LASTING_FAULTS))


def _days_to_record(today: date, newest: str, days: set) -> set:
    """The stood-down days up to today that the record should hold, by the two rules of the module docstring."""
    from ai import operating_profile

    from coach import narrative_cadence

    found: set = set()
    key = today.isoformat()
    # "" is a pause whose first day the document no longer states: it may speak only for days no run has judged yet.
    after_newest = (_date(newest) + timedelta(days=1)).isoformat() if newest else ""
    starts = [first or after_newest for first, _last in operating_profile.narrative_pauses() if first <= key]
    if starts:
        earliest = today - timedelta(days=LOOK_BACK_DAYS)
        day = max(_date(min(starts)), earliest) if min(starts) else earliest
        while day <= today:
            if narrative_cadence.standing_down(day):
                found.add(day.isoformat())
            day += timedelta(days=1)
    if newest in days and newest < key:
        day = _date(newest) + timedelta(days=1)
        while day < today:
            found.add(day.isoformat())
            day += timedelta(days=1)
        if not narrative_cadence.is_narrative_day(today) and not narrative_cadence.retired(today):
            found.add(key)
    return found


def _advance_mark(table, key: dict, today: str) -> None:
    """Move ``recorded_to`` forward to today. A newer mark (an overlapping or later run) stands."""
    from botocore.exceptions import ClientError

    try:
        table.update_item(
            Key=key,
            UpdateExpression=f"SET {MARK_FIELD} = :today",
            ConditionExpression=f"attribute_not_exists({MARK_FIELD}) OR {MARK_FIELD} < :today",
            ExpressionAttributeValues={":today": today},
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise


def record(table, today_str: str, logger) -> PauseRecord:
    """Record the paused days up to ``today_str`` and return all of them. Call it before grading, on every run.

    The days are written before the mark, so a run that dies in between leaves a mark that only asks for them again."""
    unknown = PauseRecord(False, frozenset(), table, today_str, logger)
    key = {"pk": PK, "sk": SK}
    try:
        today = _date(today_str)
        row = table.get_item(Key={"pk": PK, "sk": SK}, ConsistentRead=True).get("Item") or {}
        days = {str(d) for d in row.get(DAYS_FIELD) or ()}
        mark = str(row.get(MARK_FIELD) or "")
        newest = max([mark, *days], default="")
        if _profile_fault_may_hide_a_pause(today, newest, days):
            logger.warning("[#6748] the operating profile could not be read and a pause may be in force: no ask lapses in this run")
            return unknown
        new = _days_to_record(today, newest, days) - days
        if new:
            merged = table.update_item(
                Key=key,
                UpdateExpression=f"ADD {DAYS_FIELD} :days",
                ExpressionAttributeValues={":days": new},
                ReturnValues="ALL_NEW",
            )
            days |= new | {str(d) for d in (merged.get("Attributes") or {}).get(DAYS_FIELD) or ()}
        if days and mark < today_str:
            _advance_mark(table, key, today_str)
        return PauseRecord(True, frozenset(days), table, today_str, logger)
    except Exception as e:  # noqa: BLE001 — a doubtful record must cost a day's lapses, never an ask
        logger.warning("[#6748] the record of paused days could not be read or written: no ask lapses in this run: %s", e)
        return unknown
