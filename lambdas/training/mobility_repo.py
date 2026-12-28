"""mobility_repo.py — the one reader and writer of the owner-only `mobility` partition.

  DATE#<day>#PLAN#<session id>   the routine as planned, written once
  DATE#<day>#DONE#<session id>#<started at>   what was performed, on the Pacific day it was started
  TEST#DATE#<day>#…              a trial run of the timer or the tools, never his record
  STATE#profile                  the pose preferences

It is a partition of its own, not a Hevy workout, so no strength metric, workout number or activity
total can see it. A plan with no result is `unknown`, never done. Every reader here asks for `DATE#` keys, so a test
record cannot reach coverage, the no-repeat window, the kind rotation or the history.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from botocore.exceptions import ClientError
from common.pacific_time import pacific_date_of

from training.mobility_generator import HistoryDay, Profile
from training.mobility_routine import Performed, Routine, Step

PK = "USER#matthew#SOURCE#mobility"
PROFILE_SETS = ("excluded", "cannot_yet", "uncertain", "confirmed", "favoured", "disliked", "equipment")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _refused(e: ClientError) -> bool:
    return e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


def performed_day(p: Performed) -> str:
    return pacific_date_of(p.started_at) or p.routine.date


def _keyed(item: dict[str, Any], test: bool) -> dict[str, Any]:
    return {**item, "sk": f"TEST#{item['sk']}", "test": True} if test else item


def put_plan(
    table: Any, routine: Routine, origin: str = "planned", catalog_version: str = "", ask: str = "", seq: int = 0, test: bool = False
) -> bool:
    """True when written; False when this session was already planned. `ask` is the request it answers, `seq` its place in the day."""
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


def put_done(table: Any, performed: Performed, notes: str = "", test: bool = False) -> str:
    """'logged', 'updated' (the same session, corrected or carried further) or 'already_logged'."""
    day, r = performed_day(performed), performed.routine
    steps: list[dict[str, Any]] = [
        {"pose_id": r.steps[s.index].pose_id, "side": r.steps[s.index].side, "end": s.end, "held_s": s.held_s, "confirm": s.confirm}
        for s in performed.steps
    ]
    item: dict[str, Any] = {
        "pk": PK,
        "sk": f"DATE#{day}#DONE#{r.session_id}#{performed.started_at}",
        "session_id": r.session_id,
        "date": day,
        "planned_date": r.date,
        "kind": r.kind,
        "mode": r.mode,
        "context": r.context,
        "started_at": performed.started_at,
        "ended_at": performed.ended_at,
        "confirmed": performed.confirmed,
        "notes": notes,
        "steps": steps,
        "recorded_at": _now(),
    }
    item = _keyed(item, test)
    try:
        # `pk` restated as the literal so the platform model's AST sweep sees this writer.
        table.put_item(Item={**item, "pk": "USER#matthew#SOURCE#mobility"}, ConditionExpression="attribute_not_exists(pk)")
        return "logged"
    except ClientError as e:
        if not _refused(e):
            raise
    stored = table.get_item(Key={"pk": PK, "sk": item["sk"]}).get("Item") or {}

    if item["ended_at"] < stored.get("ended_at", ""):
        return "already_logged"  # an older code of a session he later resumed
    if not any(step["confirm"] for step in steps):  # a code without answers never erases the ones he gave
        for step, before in zip(steps, stored.get("steps", ())):  # steps-truth: poses
            step["confirm"] = before["confirm"] if step["end"] == before["end"] else None
        item["confirmed"] = stored["confirmed"] if steps == stored["steps"] else None  # steps-truth: poses
    item["notes"] = notes or stored.get("notes", "")
    if all(item[k] == stored.get(k) for k in ("steps", "notes", "ended_at")):
        return "already_logged"
    table.put_item(Item={**item, "pk": "USER#matthew#SOURCE#mobility"})
    return "updated"


def _rows(table: Any, since: str, until: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": "pk = :pk AND sk BETWEEN :lo AND :hi",
        "ExpressionAttributeValues": {":pk": PK, ":lo": f"DATE#{since}", ":hi": f"DATE#{until}#~"},
    }
    while True:
        page = table.query(**kwargs)
        out += page.get("Items", [])
        if not page.get("LastEvaluatedKey"):
            return out
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def done_rows(table: Any, since: str, until: str) -> list[dict[str, Any]]:
    return [r for r in _rows(table, since, until) if "#DONE#" in r["sk"]]


def history(table: Any, since: str, until: str) -> list[HistoryDay]:
    """The performed sessions. A pose counts when a side ran its time and he did not say otherwise."""
    out = []
    for row in done_rows(table, since, until):
        poses = row["steps"]  # steps-truth: poses
        did = [s["pose_id"] for s in poses if s["end"] == "timer" and s.get("confirm") != "not_done"]
        out.append(HistoryDay(row["date"], tuple(dict.fromkeys(did)), row["kind"]))
    return out


def planned_unlogged(table: Any, since: str, until: str) -> list[Routine]:
    """Plans with no result. A re-planned session replaces the one before it: one per day and type, and one per lifting
    day. A session can be done a day off its plan, so match on the planned day, not the day it was done."""

    def slot(row: dict[str, Any], day: str) -> tuple[str, str]:
        return day, "in_lift" if row["context"] == "in_lift" else row["kind"]

    rows = _rows(table, since, until)
    done = {slot(r, r["planned_date"]) for r in rows if "#DONE#" in r["sk"]}
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for r in sorted((r for r in rows if "#PLAN#" in r["sk"]), key=lambda r: int(r["seq"])):
        latest[slot(r, r["date"])] = r
    return [_routine(r) for key, r in sorted(latest.items()) if key not in done]


def plans_on(table: Any, date: str) -> list[tuple[str, Routine]]:
    """(ask, routine) for every plan of a day, oldest first."""
    rows = [r for r in _rows(table, date, date) if "#PLAN#" in r["sk"]]
    return [(r["ask"], _routine(r)) for r in sorted(rows, key=lambda r: int(r["seq"]))]


def get_profile(table: Any) -> Profile:
    row = table.get_item(Key={"pk": PK, "sk": "STATE#profile"}).get("Item") or {}
    return Profile(**{name: frozenset(row.get(name) or ()) for name in PROFILE_SETS})


def put_profile(table: Any, profile: Profile) -> None:
    sets = {name: sorted(getattr(profile, name)) for name in PROFILE_SETS}
    table.put_item(Item={"pk": "USER#matthew#SOURCE#mobility", "sk": "STATE#profile", "updated_at": _now(), **sets})
