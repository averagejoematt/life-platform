"""mobility_repo.py — the one reader and writer of the owner-only `mobility` partition.

  DATE#<day>#PLAN#<session id>   the routine as planned, written once
  DATE#<planned day>#DONE#<session id>   what was performed, from his word, the timer code, or both; `date` is the day he
                                 did it. One record per session; `#<start>` or `#again` is added only when he says he did it twice
  TEST#DATE#<day>#…              a trial run of the timer or the tools, never his record
  STATE#profile                  the pose preferences, and the limitations wider than one pose
  CATALOG#<pose id>              a pose only his old app had, in the shape of config/mobility_catalog.json

It is a partition of its own, not a Hevy workout, so no strength metric, workout number or activity
total can see it. A plan with no result is `unknown`, never done. Every reader here asks for `DATE#` keys, so a test
record cannot reach coverage, the no-repeat window, the kind rotation or the history.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Sequence

from botocore.exceptions import ClientError
from common.pacific_time import pacific_date_of, shift_day_key

from training.mobility_generator import HistoryDay, Profile
from training.mobility_routine import Performed, Routine, Step

PK = "USER#matthew#SOURCE#mobility"
PROFILE_MAPS = ("avoid", "versions", "feels")
PROFILE_SETS = ("excluded", "cannot_yet", "uncertain", "confirmed", "favoured", "disliked", "equipment")
_MAX_DAYS_OFF_PLAN = 31  # how far from its planned day a session may be done, and so how wide a reader looks
_ATTEMPTS = 5


@dataclass(frozen=True)
class Said:
    """What he said about a session, in words. `skipped` and `changed` are step indexes; `everything` is "as planned"
    for the ones not named. Naming only what differed says less: the rest counts as done unless the timer shows otherwise."""

    day: str | None
    everything: bool
    skipped: frozenset[int]
    changed: dict[int, str]
    minutes: int | None
    notes: str
    felt: dict[int, str] = field(default_factory=dict)  # step -> how that pose was


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _refused(e: ClientError) -> bool:
    return e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


def performed_day(p: Performed) -> str:
    return pacific_date_of(p.started_at) or p.routine.date


def _keyed(item: dict[str, Any], test: bool) -> dict[str, Any]:
    return {**item, "sk": f"TEST#{item['sk']}", "test": True} if test else item


def put_plan(
    table: Any,
    routine: Routine,
    origin: str = "planned",
    catalog_version: str = "",
    ask: str = "",
    seq: int = 0,
    test: bool = False,
    replaces: str = "",
    why: Sequence[str] = (),
) -> bool:
    """True when written; False when this session was already planned. `ask` is the request it answers, `seq` its place in the
    day, `replaces` the session a new limitation took it over from."""
    item = {
        "sk": f"DATE#{routine.date}#PLAN#{routine.session_id}",
        "session_id": routine.session_id,
        "date": routine.date,
        "kind": routine.kind,
        "mode": routine.mode,
        "context": routine.context,
        "origin": origin,
        "catalog_version": catalog_version,
        "ask": ask,
        "seq": seq,
        "replaces": replaces,
        "why": list(why),
        "steps": [dict(s.__dict__) for s in routine.steps],
        "recorded_at": _now(),
    }
    try:
        table.put_item(
            Item={**_keyed(item, test), "pk": "USER#matthew#SOURCE#mobility"},
            ConditionExpression="attribute_not_exists(pk)",
        )
    except ClientError as e:
        if _refused(e):
            return False
        raise
    return True


def _routine(row: dict[str, Any]) -> Routine:
    def whole(value: Any) -> int | None:
        return None if value is None else int(value)

    steps = tuple(
        Step(
            s["pose_id"],
            s["name"],
            s["side"],
            whole(s["seconds"]),
            whole(s["reps"]),
            int(s["est_seconds"]),
            int(s["transition_s"]),
            s["reason"],
        )
        for s in row["steps"]  # steps-truth: the poses of a routine, not a step count
    )
    return Routine(row["session_id"], row["date"], row["kind"], row["mode"], row["context"], steps)


def get_plan(table: Any, session_id: str, date: str, test: bool = False) -> Routine | None:
    row = table.get_item(Key={"pk": PK, "sk": f"{'TEST#' if test else ''}DATE#{date}#PLAN#{session_id}"}).get("Item")
    return _routine(row) if row else None


def _blank(routine: Routine) -> dict[str, Any]:
    return {
        "session_id": routine.session_id,
        "date": routine.date,
        "planned_date": routine.date,
        "kind": routine.kind,
        "mode": routine.mode,
        "context": routine.context,
        "started_at": "",
        "ended_at": "",
        "minutes": None,
        "notes": "",
        "rest_done": False,
        "steps": [
            {"pose_id": s.pose_id, "side": s.side, "end": None, "held_s": None, "word": None, "tap": None, "confirm": None, "change": ""}
            for s in routine.steps
        ],
    }


def _settle(row: dict[str, Any]) -> None:
    """Work out `confirm` for every pose from what is known, so the order in which words and code arrived cannot matter:
    his word about that pose, else his answer on the timer page, else "the rest was done" where the timer does not disagree."""
    for step in row["steps"]:  # steps-truth: poses
        rest = "done" if row["rest_done"] and step["end"] in (None, "timer") else None
        step["confirm"] = step["word"] or step["tap"] or rest
    row["confirmed"] = _confirmed(row["steps"])  # steps-truth: poses


def _confirmed(steps: list[dict[str, Any]]) -> bool | None:
    """His word over the whole session: True if he did any of it, False if none, None while a pose the timer ran is unanswered."""
    answers = [s["confirm"] for s in steps if s["confirm"] or s["end"] == "timer"]
    return None if not answers or None in answers else any(a != "not_done" for a in answers)


def _add_notes(row: dict[str, Any], notes: str) -> None:
    if notes and f"\n{notes}\n" not in f"\n{row['notes']}\n":
        row["notes"] = f"{row['notes']}\n{notes}".strip()


def _add_code(row: dict[str, Any], performed: Performed, notes: str) -> None:
    """The timer's facts, and the answers tapped on its page. What he said in words stands over both."""
    _add_notes(row, notes)
    if performed.ended_at < row["ended_at"]:
        return  # an older code of a session he later resumed
    row.update(started_at=performed.started_at, ended_at=performed.ended_at, date=performed_day(performed))
    answered = any(p.confirm for p in performed.steps)
    for step, p in zip(row["steps"], performed.steps):  # steps-truth: poses
        if answered or p.end != step["end"]:  # a code without answers never erases the ones he gave
            step["tap"] = p.confirm
        step.update(end=p.end, held_s=p.held_s)


def _add_said(row: dict[str, Any], said: Said) -> None:
    _add_notes(row, said.notes)
    if said.day and not row["started_at"]:  # the timer knows when it ran
        row["date"] = said.day
    if said.minutes is not None:
        row["minutes"] = said.minutes
    row["rest_done"] = bool(row["rest_done"] or said.everything or said.skipped or said.changed)
    for i, step in enumerate(row["steps"]):  # steps-truth: poses
        if i in said.skipped:
            step.update(word="not_done", change="")
        elif i in said.changed:
            step.update(word="modified", change=said.changed[i])
        elif said.everything:
            step.update(word="done", change="")
        if i in said.felt:
            step["felt"] = said.felt[i]


def _runs(table: Any, routine: Routine, test: bool) -> dict[str, dict[str, Any]]:
    """Every record of one session, by its key: normally none or one."""
    key = f"{'TEST#' if test else ''}DATE#{routine.date}#DONE#{routine.session_id}"
    return {r["sk"].removeprefix("TEST#"): r for r in _between(table, key, f"{key}#~")}


def _save(
    table: Any, routine: Routine, test: bool, pick: Callable[[dict[str, Any], str], str], add: Callable[[dict[str, Any]], None]
) -> str:
    """Read the session's record, add to it, write it back only if nobody wrote in between; otherwise start over."""
    for _ in range(_ATTEMPTS):
        runs = _runs(table, routine, test)
        sk = pick(runs, f"DATE#{routine.date}#DONE#{routine.session_id}")
        stored = runs.get(sk)
        row = {**_blank(routine), **(stored or {})}
        row["steps"] = [dict(s) for s in row["steps"]]  # steps-truth: poses
        if [(x["pose_id"], x["side"]) for x in row["steps"]] != [(x.pose_id, x.side) for x in routine.steps]:  # steps-truth: poses
            raise ValueError("this session was recorded with different poses; nothing was changed")
        add(row)
        near = shift_day_key(routine.date, -_MAX_DAYS_OFF_PLAN) <= row["date"] <= shift_day_key(routine.date, _MAX_DAYS_OFF_PLAN)
        if not near:
            raise ValueError(
                f"that is more than {_MAX_DAYS_OFF_PLAN} days from the day it was planned for; plan it again for the day he did it"
            )
        _settle(row)
        if stored and all(row[k] == stored.get(k) for k in row):
            return "already_logged"
        rev = int(stored.get("rev", 0)) if stored else 0
        item = _keyed({**row, "sk": sk, "rev": rev + 1, "recorded_at": _now()}, test)
        unchanged: dict[str, Any] = {"ConditionExpression": "attribute_not_exists(pk)"}
        if stored:
            unchanged = {"ConditionExpression": "rev = :seen", "ExpressionAttributeValues": {":seen": rev}}
        try:
            # `pk` restated as the literal so the platform model's AST sweep sees this writer.
            table.put_item(Item={**item, "pk": "USER#matthew#SOURCE#mobility"}, **unchanged)
            return "updated" if stored else "logged"
        except ClientError as e:
            if not _refused(e):
                raise
    raise ValueError("the record kept changing while it was being written; nothing was saved, try again")


def put_done(table: Any, performed: Performed, notes: str = "", test: bool = False, again: bool = False) -> str:
    """'logged', 'updated' (added to the record of the same session) or 'already_logged'."""

    def pick(runs: dict[str, Any], first: str) -> str:
        for sk, row in runs.items():
            if row["started_at"] == performed.started_at:
                return sk
        if first not in runs:
            return first
        if again:
            spoken = runs.get(f"{first}#again")
            return f"{first}#again" if spoken and not spoken["started_at"] else f"{first}#{performed.started_at}"
        if runs[first]["started_at"]:
            raise ValueError(
                f"this session is already recorded from a timer run that began {runs[first]['started_at']}; nothing was added. "
                "If he did the session a second time, log the code with again=true"
            )
        return first

    return _save(table, performed.routine, test, pick, lambda row: _add_code(row, performed, notes))


def _spoken_key(runs: dict[str, dict[str, Any]], first: str, again: bool | None, started_at: str) -> str:
    """Which record his words are about: the timer run they came with, else the only one, else the time he names."""
    ran = next((sk for sk, r in runs.items() if started_at and r["started_at"] == started_at), None)
    later = [sk for sk in runs if sk != first]
    if ran or first not in runs:
        return ran or first
    if again:
        return max(later, key=lambda sk: runs[sk]["recorded_at"]) if later else f"{first}#again"
    if later and again is None:
        raise ValueError(
            "this session is recorded twice; say again=true for the second time or again=false for the first; nothing was changed"
        )
    return first


def put_said(table: Any, routine: Routine, said: Said, test: bool = False, again: bool | None = None, started_at: str = "") -> str:
    """The same three answers as `put_done`, from what he said. `started_at` names the timer run his words came with."""
    return _save(table, routine, test, lambda runs, first: _spoken_key(runs, first, again, started_at), lambda row: _add_said(row, said))


def is_logged(table: Any, routine: Routine, test: bool = False) -> bool:
    return bool(_runs(table, routine, test))


def record_of(table: Any, routine: Routine, test: bool = False, again: bool | None = None, started_at: str = "") -> dict[str, Any]:
    """The record a log just wrote."""
    runs = _runs(table, routine, test)
    return runs[_spoken_key(runs, f"DATE#{routine.date}#DONE#{routine.session_id}", again, started_at)]


def _between(table: Any, lo: str, hi: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": "pk = :pk AND sk BETWEEN :lo AND :hi",
        "ExpressionAttributeValues": {":pk": PK, ":lo": lo, ":hi": hi},
        "ConsistentRead": True,
    }
    while True:
        page = table.query(**kwargs)
        out += page.get("Items", [])
        if not page.get("LastEvaluatedKey"):
            return out
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def _rows(table: Any, since: str, until: str, test: bool = False) -> list[dict[str, Any]]:
    prefix = "TEST#" if test else ""
    return _between(table, f"{prefix}DATE#{since}", f"{prefix}DATE#{until}#~")


def done_rows(table: Any, since: str, until: str) -> list[dict[str, Any]]:
    """By the day he did them, oldest first. The keys carry the planned day, so the read is wider than the answer."""
    wide = _rows(table, shift_day_key(since, -_MAX_DAYS_OFF_PLAN), shift_day_key(until, _MAX_DAYS_OFF_PLAN))
    rows = [r for r in wide if "#DONE#" in r["sk"] and since <= r["date"] <= until]
    return sorted(rows, key=lambda r: (r["date"], r["started_at"]))


def did(step: dict[str, Any]) -> bool:
    """His word if he gave one; otherwise the timer having run the pose out."""
    return step["confirm"] != "not_done" if step["confirm"] else step["end"] == "timer"


def _spent(row: dict[str, Any], planned: list[int] | None) -> dict[str, float]:
    """Seconds per pose he did: what the timer held; else his own total, shared out as planned; else the planned time, and that
    only because `did` means he confirmed it. A pose he did not do is not here."""
    steps = [(s, planned[i] if planned else None) for i, s in enumerate(row["steps"]) if did(s)]  # steps-truth: poses
    untimed = sum(p or 0 for s, p in steps if not s["held_s"])
    timed = sum(int(s["held_s"] or 0) for s, _ in steps)
    minutes = row.get("minutes")  # the first rows had no such key
    share = max(0, int(minutes) * 60 - timed) / untimed if minutes is not None and untimed else 1.0
    out: dict[str, float] = {}
    for s, p in steps:
        seconds = int(s["held_s"] or 0) or (p * share if p is not None else None)
        if seconds is not None:
            out[s["pose_id"]] = out.get(s["pose_id"], 0.0) + float(seconds)
    return out


def history(table: Any, since: str, until: str) -> list[HistoryDay]:
    """The performed sessions. A pose counts when he said he did a side, or a side ran its time and he did not say otherwise."""
    rows = done_rows(table, since, until)
    if not rows:
        return []
    days = [r["planned_date"] for r in rows]
    planned = {
        r["session_id"]: [int(s["est_seconds"]) for s in r["steps"]]  # steps-truth: poses
        for r in _rows(table, min(days), max(days))
        if "#PLAN#" in r["sk"]
    }  # steps-truth: poses
    out = []
    for row in rows:
        poses = [s["pose_id"] for s in row["steps"] if did(s)]  # steps-truth: poses
        out.append(HistoryDay(row["date"], tuple(dict.fromkeys(poses)), row["kind"], _spent(row, planned.get(row["session_id"]))))
    return out


def why_of(table: Any, session_id: str, date: str) -> list[str]:
    row = table.get_item(Key={"pk": PK, "sk": f"DATE#{date}#PLAN#{session_id}"}).get("Item") or {}
    return list(row.get("why") or [])


def _slot(row: dict[str, Any]) -> tuple[str, str]:
    """One session a day of each type, and one per lifting day: a re-plan replaces the one before it."""
    return row.get("planned_date", row["date"]), "in_lift" if row["context"] == "in_lift" else row["kind"]


def planned_unlogged(table: Any, since: str, until: str) -> list[Routine]:
    """Plans with no result, less the ones a later plan replaced."""
    rows = _rows(table, since, until)
    done = {_slot(r) for r in rows if "#DONE#" in r["sk"]}
    latest = {_slot(r): r for r in sorted((r for r in rows if "#PLAN#" in r["sk"]), key=lambda r: int(r["seq"]))}
    return [_routine(r) for key, r in sorted(latest.items()) if key not in done]


def loggable_on(table: Any, date: str, test: bool = False) -> list[Routine]:
    """The sessions of a day he could be talking about: the latest plan of each type, any plan already logged, and the one a
    limitation replaced, which he may have done before he reported it."""
    rows = _rows(table, date, date, test)
    logged = {r["session_id"] for r in rows if "#DONE#" in r["sk"]}
    plans = sorted((r for r in rows if "#PLAN#" in r["sk"]), key=lambda r: int(r["seq"]))
    latest = {_slot(r): r["session_id"] for r in plans}
    replaced = {r.get("replaces") for r in plans if r["session_id"] not in logged}
    return [_routine(r) for r in plans if r["session_id"] in logged | set(latest.values()) | replaced]


def find_plan(table: Any, session_id: str, near: str, test: bool = False) -> Routine | None:
    """A plan by its id alone, looked for around a day."""
    rows = _rows(table, shift_day_key(near, -_MAX_DAYS_OFF_PLAN), shift_day_key(near, _MAX_DAYS_OFF_PLAN), test)
    return next((_routine(r) for r in rows if r["sk"].endswith(f"#PLAN#{session_id}")), None)


def plans_on(table: Any, date: str, test: bool = False) -> list[tuple[str, Routine]]:
    """(ask, routine) for every plan of a day, oldest first."""
    rows = [r for r in _rows(table, date, date, test) if "#PLAN#" in r["sk"]]
    return [(r["ask"], _routine(r)) for r in sorted(rows, key=lambda r: int(r["seq"]))]


def open_plans(table: Any, since: str, until: str) -> list[dict[str, Any]]:
    """The plan rows still ahead of him: the latest of each type and day, with no result."""
    ahead = {r.session_id for r in planned_unlogged(table, since, until)}
    return [r for r in _rows(table, since, until) if "#PLAN#" in r["sk"] and r["session_id"] in ahead]


def routine_of(row: dict[str, Any]) -> Routine:
    return _routine(row)


def private_poses(table: Any) -> list[dict[str, Any]]:
    return [r["entry"] for r in _between(table, "CATALOG#", "CATALOG#~")]


def put_private_pose(table: Any, entry: dict[str, Any]) -> None:
    table.put_item(Item={"pk": "USER#matthew#SOURCE#mobility", "sk": f"CATALOG#{entry['id']}", "updated_at": _now(), "entry": entry})


def get_profile(table: Any) -> Profile:
    row = table.get_item(Key={"pk": PK, "sk": "STATE#profile"}).get("Item") or {}
    sets = {name: frozenset(row.get(name) or ()) for name in PROFILE_SETS}
    return Profile(**sets, **{name: dict(row.get(name) or {}) for name in PROFILE_MAPS})


def put_profile(table: Any, profile: Profile) -> None:
    sets = {name: sorted(getattr(profile, name)) for name in PROFILE_SETS}
    maps = {name: dict(getattr(profile, name)) for name in PROFILE_MAPS}
    table.put_item(Item={"pk": "USER#matthew#SOURCE#mobility", "sk": "STATE#profile", "updated_at": _now(), **sets, **maps})
