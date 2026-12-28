"""mcp/tools_mobility.py — `manage_mobility`: plan a stretching session, log it, read the history, keep the profile. OWNER-ONLY.

The rules are `training.mobility_generator`, the rows `training.mobility_repo` (a partition of its own, so nothing here
touches Hevy, a workout number or a training total). The session is played by the timer page; the link carries the poses
and times and nothing about why, because a reason line can name a pose he cannot do yet.
"""

from __future__ import annotations

import difflib
import json
from collections import Counter
from dataclasses import replace
from typing import Any, Mapping, Optional, Union

from common.pacific_time import pacific_today, parse_day_key, shift_day_key
from training import mobility_repo as repo
from training.hevy_note_types import MOBILITY_NOTE_HEADING
from training.mobility_catalog import REGIONS, Pose, catalog_version, load_catalog
from training.mobility_generator import Profile, Request, Settings, generate, ruled_out
from training.mobility_routine import MODES, SESSION_KINDS, Routine, Step, from_result_code, session_id_for, timer_url

from mcp.utils import mcp_error

MANAGE_MOBILITY_DESCRIPTION = (
    "OWNER-ONLY. Stretching and mobility sessions, separate from strength training. action='plan': build a session for `date` "
    "and return the poses with the reason for each, the minutes and `timer_url`, the hands-free timer link to give him (an in_lift plan "
    "also returns `hevy_note`, for the routine's Stretching block). "
    "mode='in_lift' (10 min, 15 at most) for the end of a lifting day; 'express' 10, 'standard' 20-25 or 'extended' 30-40 min "
    "on its own, any time of day. Leave `kind` out to rotate; 'pre_sleep' for a wind-down. The same request returns the same "
    "session; reseed=true for a different one. action='log': record a finished session from his words, the code the timer page "
    "copies, or both; the timer is optional. In words: as_planned=true, or `skipped` / `modified` for what differed (the rest counts "
    "as done), with `minutes` and `notes` if he gave them. Log only what he said. One session is one record: a second log adds to "
    "or corrects it, never a duplicate. A swap is the planned pose skipped and the swap in `notes`. action='history': what he performed, region counts, and planned sessions with "
    "no result, which are unknown, never done. action='profile': read or change what he cannot do yet, excludes, is uncertain "
    "about, likes or dislikes; change it only on his say-so. `waiting_for_him` lists poses kept out because nobody has confirmed "
    "what they are; only his 'fine' or 'like' lets one in. Never quoted on the site or in an email."
)

MANAGE_MOBILITY_INPUT = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["plan", "log", "history", "profile"], "description": "What to do."},
        "date": {"type": "string", "description": "YYYY-MM-DD, Pacific, default today. plan: the day it is for. log: the day he did it."},
        "mode": {
            "type": "string",
            "enum": ["express", "standard", "extended", "in_lift"],
            "description": "plan: length (default standard).",
        },
        "kind": {
            "type": "string",
            "enum": ["full_body", "upper", "lower", "hips", "back_spine", "pre_sleep", "targeted"],
            "description": "plan: session type; omit to rotate. 'targeted' needs `regions`.",
        },
        "minutes": {"type": "integer", "description": "plan: a length within the mode's range. log: how long it really took."},
        "regions": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "plan, targeted: any of neck, shoulders, chest, upper_back, lats, wrists, lower_back, hips, hip_flexors, glutes, "
                "adductors, hamstrings, quads, calves_ankles."
            ),
        },
        "before_lift": {"type": "boolean", "description": "plan: true only when it is done BEFORE lifting; holds stay at 60 s or less."},
        "no_repeat_days": {"type": "integer", "description": "plan: how many days a pose is held back after use (default 3, 0 = off)."},
        "reseed": {"type": "boolean", "description": "plan: a different session for the same request."},
        "test": {"type": "boolean", "description": "plan or log: a trial run. Kept apart; never counts in history, coverage or planning."},
        "result_code": {"type": "string", "description": "log: the code copied from the timer page (starts d=)."},
        "session_id": {"type": "string", "description": "log: which session; needed only when a day has more than one."},
        "as_planned": {"type": "boolean", "description": "log: he did every pose, except any in `skipped` or `modified`."},
        "skipped": {
            "type": "array",
            "items": {"type": "string"},
            "description": "log: poses he left out ('Pigeon', 'Pigeon, left', or 'all').",
        },
        "modified": {"type": "object", "description": "log: {pose: what he did differently}."},
        "again": {
            "type": "boolean",
            "description": "log: he did the same session a second time (false: he means the first). Only on his word.",
        },
        "notes": {"type": "string", "description": "log: his words about how it felt. Added to what is there."},
        "days": {"type": "integer", "description": "history: how far back (default 14)."},
        "set": {
            "type": "object",
            "description": "profile: {pose id or name: fine | uncertain | cannot_yet | exclude | like | dislike}. A bad entry changes nothing.",
        },
        "equipment": {"type": "array", "items": {"type": "string"}, "description": "profile: replaces the equipment he has (e.g. strap)."},
    },
    "required": ["action"],
}

# mark -> (the set it joins, the sets it leaves). An opinion never lifts a limit; only "fine" does.
_LIMITS = ("excluded", "cannot_yet", "uncertain", "confirmed")
_MARKS = {
    "fine": ("confirmed", (*_LIMITS, "favoured", "disliked")),
    "uncertain": ("uncertain", _LIMITS),
    "cannot_yet": ("cannot_yet", _LIMITS),
    "exclude": ("excluded", _LIMITS),
    "like": ("favoured", ("uncertain", "disliked")),
    "dislike": ("disliked", ("favoured",)),
}
_HISTORY_DAYS = 14  # what the rules look back over
_MAX_HISTORY_DAYS = 366


def _table() -> Any:
    from mcp.config import table

    return table


def _back(day: str, days: int) -> str:
    return shift_day_key(day, -days)


def _dose(amount: int, reps: bool, each_side: bool) -> str:
    text = f"{amount} reps" if reps else f"{amount // 60}:{amount % 60:02d}"
    return f"{text} each side" if each_side else text


def _summary(r: Routine) -> dict[str, Any]:
    poses = []
    for s in r.steps:
        if s.side != "right":  # the right side repeats the left
            amount = s.reps if s.reps is not None else s.seconds
            dose = _dose(int(amount or 0), s.reps is not None, s.side == "left")
            poses.append({"pose_id": s.pose_id, "name": s.name, "dose": dose, "reason": s.reason})
    return {
        "session_id": r.session_id,
        "date": r.date,
        "kind": r.kind,
        "mode": r.mode,
        "minutes": round(r.planned_seconds() / 60),
        "poses": poses,
        "timer_url": timer_url(r),
    }


def _hevy_note(summary: dict[str, Any]) -> str:
    """The text for the Hevy routine's Stretching block: the poses to follow with any timer, then the link on its own line."""
    kind = summary["kind"].replace("_", " ").capitalize()
    poses = [f"{p['name']} {p['dose']}" for p in summary["poses"]]
    return "\n".join([f"{MOBILITY_NOTE_HEADING}{kind} · {summary['minutes']} min", *poses, "", "Timer (optional):", summary["timer_url"]])


def lifting_day_session(date: str, minutes: Optional[int], store: bool) -> dict[str, Any]:
    """The stretching for one lifting day: the one already planned, else a new one. `store=False` is a preview of it."""
    table = _table()
    barred = ruled_out(load_catalog(), repo.get_profile(table))
    for _, stored in reversed(repo.plans_on(table, date)):
        if stored.mode == "in_lift" and not barred & {s.pose_id for s in stored.steps}:
            return _with_note(_summary(stored))
    return _plan({"date": date, "mode": "in_lift", "minutes": minutes}, table, store)


def _with_note(summary: dict[str, Any]) -> dict[str, Any]:
    return {**summary, "hevy_note": _hevy_note(summary)} if summary["mode"] == "in_lift" else summary


def _plan(args: dict[str, Any], table: Any, store: bool = True) -> dict[str, Any]:
    date = str(args.get("date") or pacific_today())
    if parse_day_key(date) is None:
        raise ValueError("date must be YYYY-MM-DD")
    mode, regions = str(args.get("mode") or "standard"), tuple(sorted(args.get("regions") or ()))
    kind = args.get("kind") or ("targeted" if regions else None)
    if mode not in MODES or (kind is not None and kind not in SESSION_KINDS):
        raise ValueError("unknown mode or kind")
    if set(regions) - set(REGIONS):
        raise ValueError(f"unknown region: {', '.join(sorted(set(regions) - set(REGIONS)))}")
    minutes = int(args["minutes"]) if args.get("minutes") else None
    request = Request(date, kind, mode, "in_lift" if mode == "in_lift" else "standalone", minutes, bool(args.get("before_lift")), regions)
    settings = Settings(no_repeat_days=max(0, int(args.get("no_repeat_days", Settings().no_repeat_days))))

    test = bool(args.get("test"))
    catalog, profile = load_catalog(), repo.get_profile(table)
    ask = json.dumps([kind, mode, minutes, request.before_lift, regions, settings.no_repeat_days])
    earlier = repo.plans_on(table, date)
    if not args.get("reseed") and not test:
        barred = ruled_out(catalog, profile)
        for asked, stored in reversed(earlier):
            if asked == ask and not barred & {s.pose_id for s in stored.steps}:
                return _with_note(_summary(stored))
    history = repo.history(table, _back(date, _HISTORY_DAYS), date)
    routine = generate(catalog, profile, history, request, settings, seed=len(earlier))
    seq = len(repo.plans_on(table, date, test=True)) if test else len(earlier)
    if test:  # an id no real session can have, so neither record can ever be taken for the other
        routine = replace(routine, session_id=session_id_for(f"test|{date}", routine.kind, mode, routine.context, seq))
    if store and not repo.put_plan(table, routine, catalog_version=catalog_version(), ask=ask, seq=seq, test=test):
        routine = repo.get_plan(table, routine.session_id, date, test) or routine  # another call planned it first
    summary = _with_note(_summary(routine))
    return {**summary, "test": True} if test else summary


def _named_steps(asked: str, routine: Routine) -> set[int]:
    """The steps he means: a pose is both its sides unless he names one."""
    if asked.strip().lower() == "all":
        return set(range(len(routine.steps)))
    name, _, side = asked.rpartition(",")
    side = side.strip().lower()
    if not name or side not in ("left", "right"):
        name, side = asked, ""
    pose_id = _pose_id(name, {s.pose_id: s for s in routine.steps}, "in that session")
    found = {i for i, s in enumerate(routine.steps) if s.pose_id == pose_id and side in ("", s.side)}
    if not found:
        raise ValueError(f"{name.strip()} has no separate {side} side; nothing was changed")
    return found


def _said(args: dict[str, Any], routine: Routine) -> Optional[repo.Said]:
    """What he said, checked against the session's own poses; None when the call says nothing in words."""
    skipped, modified, minutes = args.get("skipped") or [], args.get("modified") or {}, args.get("minutes")
    if not isinstance(skipped, list) or not isinstance(modified, dict):
        raise ValueError("skipped is a list of poses and modified is {pose: what changed}; nothing was changed")
    if minutes is not None and not 1 <= int(minutes) <= 180:
        raise ValueError("minutes must be between 1 and 180; nothing was changed")
    out = {i for asked in skipped for i in _named_steps(str(asked), routine)}
    changed = {i: str(what) for asked, what in modified.items() for i in _named_steps(str(asked), routine)}
    if out & set(changed):
        raise ValueError("a pose cannot be both skipped and modified; nothing was changed")
    if not (args.get("as_planned") or out or changed or minutes is not None):
        return None
    day = args.get("date")
    if day is None and routine.date > pacific_today():
        day = pacific_today()  # tomorrow's session, done today
    return repo.Said(
        day, bool(args.get("as_planned")), frozenset(out), changed, None if minutes is None else int(minutes), str(args.get("notes") or "")
    )


def _which(args: dict[str, Any], table: Any) -> tuple[Routine, bool]:
    """The planned session he is talking about, and whether it is a trial. Never a guess between two."""
    today, test = pacific_today(), bool(args.get("test"))
    day = str(args.get("date") or today)
    if parse_day_key(day) is None or day > today:
        raise ValueError("date must be YYYY-MM-DD and not in the future")
    if args.get("session_id"):
        wanted = str(args["session_id"])
        for trial in (test, True):
            found = repo.find_plan(table, wanted, day, trial)
            if found:
                return found, trial
        raise ValueError(f"no planned session {wanted}; nothing was changed")
    found_on = repo.loggable_on(table, day, test)
    if len(found_on) == 1:
        return found_on[0], test
    choices = found_on or repo.planned_unlogged(table, _back(today, _HISTORY_DAYS), today)
    listed = "; ".join(f"{r.session_id} ({r.date}, {r.mode}, {r.kind})" for r in choices)
    problem = f"{len(found_on)} sessions on {day}, say which by session_id" if found_on else f"no session was planned for {day}"
    raise ValueError(f"{problem}; nothing was changed" + (f". Planned: {listed}" if listed else ""))


def _log(args: dict[str, Any], table: Any) -> dict[str, Any]:
    again, notes = args.get("again"), str(args.get("notes") or "")
    if not args.get("result_code"):
        routine, test = _which(args, table)
        planned, said = True, _said(args, routine)
        logged = repo.is_logged(table, routine, test)
        if said is None and notes and logged:
            said = repo.Said(None, False, frozenset(), {}, None, notes)
        if said is None or not (logged or args.get("as_planned") or said.skipped or said.changed):
            raise ValueError("say whether he did it as planned (as_planned=true) or what he skipped or modified; nothing was changed")
        return _logged(table, routine, repo.put_said(table, routine, said, test, again), planned, test, again)

    performed = from_result_code(str(args["result_code"]))
    routine, catalog = performed.routine, load_catalog()
    unknown = sorted({s.pose_id for s in routine.steps} - set(catalog))
    if unknown:
        raise ValueError(f"the code names poses that are not in the catalogue: {', '.join(unknown)}")
    said = _said(args, routine)
    planned = repo.get_plan(table, routine.session_id, routine.date) is not None
    test = bool(args.get("test")) or (not planned and repo.get_plan(table, routine.session_id, routine.date, test=True) is not None)
    if test:
        planned = repo.get_plan(table, routine.session_id, routine.date, test=True) is not None
    plan = repo.get_plan(table, routine.session_id, routine.date, test)
    if plan and [(s.pose_id, s.side) for s in plan.steps] != [(s.pose_id, s.side) for s in routine.steps]:
        raise ValueError("the code has different poses from the session that was planned; nothing was changed")
    status = repo.put_done(table, performed, notes, test, bool(again))
    if not planned and not test:  # made by hand (scripts/mobility_link.py): the code carries its own routine
        seq = len(repo.plans_on(table, routine.date))
        repo.put_plan(table, routine, origin="manual", catalog_version=catalog_version(), seq=seq)
    if said and repo.put_said(table, routine, said, test, again, performed.started_at) == "updated" and status == "already_logged":
        status = "updated"
    return _logged(table, routine, status, planned, test, again, performed.started_at)


def _logged(
    table: Any, routine: Routine, status: str, planned: bool, test: bool, again: Optional[bool], started_at: str = ""
) -> dict[str, Any]:
    """The record as it now stands, not the call that changed it."""
    row = repo.record_of(table, routine, test, again, started_at)
    outcome = _outcome(row["steps"], load_catalog())  # steps-truth: poses
    return {
        **({"test": True} if test else {}),
        "status": status,
        "origin": "planned" if planned else "manual",
        **{k: row[k] for k in ("session_id", "date", "kind", "confirmed", "notes")},
        **_minutes(row),
        **outcome,
        "note": "The timer ran for the poses in timer_only; he has not confirmed doing them." if outcome["timer_only"] else None,
    }


def _minutes(row: dict[str, Any]) -> dict[str, Any]:
    """His own figure, and the time the timer counted down, which leaves out getting into each pose."""
    held = sum(int(s["held_s"] or 0) for s in row["steps"])  # steps-truth: poses
    said = row["minutes"]
    return {"minutes": None if said is None else int(said), "timer_minutes": round(held / 60) if row["started_at"] else None}


def _outcome(steps: list[dict[str, Any]], catalog: dict[str, Pose]) -> dict[str, list[str]]:
    """What happened to each pose, by side only where the sides differ. The timer running out is its own answer."""
    out: dict[str, list[str]] = {k: [] for k in ("done", "modified", "not_done", "timer_only", "skipped", "not_reached")}
    by_pose: dict[str, list[tuple[str, str, str]]] = {}
    for s in steps:
        if s["confirm"] in ("done", "modified"):
            ended = s["confirm"]
        else:
            ended = {"skipped": "skipped", "abandoned": "not_reached", None: "skipped"}.get(s["end"]) or s["confirm"] or "timer_only"
        by_pose.setdefault(s["pose_id"], []).append((s["side"], ended, f" ({s['change']})" if s["change"] else ""))
    for pose_id, sides in by_pose.items():
        name = catalog[pose_id].name if pose_id in catalog else pose_id
        if len({(ended, change) for _, ended, change in sides}) == 1:
            out[sides[0][1]].append(name + sides[0][2])
        else:
            for side, ended, change in sides:
                out[ended].append(f"{name}, {side}{change}")
    return out


def _history(args: dict[str, Any], table: Any) -> dict[str, Any]:
    today, catalog = pacific_today(), load_catalog()
    days = min(max(1, int(args.get("days") or _HISTORY_DAYS)), _MAX_HISTORY_DAYS)
    rows = repo.done_rows(table, _back(today, days), today)
    sessions = [
        {
            **{k: r[k] for k in ("session_id", "date", "kind", "mode", "started_at", "confirmed", "notes")},
            **_minutes(r),
            "pose_ids": list(h.pose_ids),
            **_outcome(r["steps"], catalog),  # steps-truth: the poses of a session, not a step count
        }
        for r, h in zip(rows, repo.history(table, _back(today, days), today))
    ]

    def tally(window: int) -> dict[str, int]:
        done = repo.history(table, _back(today, window - 1), today)
        return dict(Counter(region for h in done for p in h.pose_ids if p in catalog for region in catalog[p].primary).most_common())

    return {
        "sessions": sessions,
        "regions_7_days": tally(7),
        "regions_14_days": tally(14),
        "not_logged": [
            {"session_id": r.session_id, "date": r.date, "kind": r.kind, "mode": r.mode, "status": "unknown"}
            for r in repo.planned_unlogged(table, _back(today, days), today)
        ],
    }


def _pose_id(asked: str, catalog: Mapping[str, Union[Pose, Step]], where: str = "") -> str:
    names = {p.name.lower(): i for i, p in catalog.items()} | {i: i for i in catalog}
    if asked.strip().lower() in names:
        return names[asked.strip().lower()]
    near = difflib.get_close_matches(asked.strip().lower(), names, n=3)
    raise ValueError(
        f"no pose called {asked!r}{where and ' ' + where}; nothing was changed" + (f" (close: {', '.join(near)})" if near else "")
    )


def _profile(args: dict[str, Any], table: Any) -> dict[str, Any]:
    profile, marks, equipment = repo.get_profile(table), args.get("set") or {}, args.get("equipment")
    sets = {name: set(getattr(profile, name)) for name in repo.PROFILE_SETS}
    catalog = load_catalog()
    for asked, mark in marks.items():
        if mark not in _MARKS:
            raise ValueError(f"unknown mark {mark!r}; use {', '.join(_MARKS)}; nothing was changed")
        pose_id = _pose_id(str(asked), catalog)
        joins, leaves = _MARKS[mark]
        for name in leaves:
            sets[name].discard(pose_id)
        sets[joins].add(pose_id)
    if equipment is not None:
        sets["equipment"] = {str(e) for e in equipment}
    changed = Profile(**{name: frozenset(v) for name, v in sets.items()})
    if marks or equipment is not None:
        repo.put_profile(table, changed)
    limited = ruled_out(catalog, Profile(excluded=changed.excluded, cannot_yet=changed.cannot_yet, confirmed=frozenset(catalog)))
    return {
        **{name: sorted(v) for name, v in sets.items()},
        "waiting_for_him": sorted(
            ruled_out(catalog, changed) & (changed.uncertain | {i for i, p in catalog.items() if not p.verified}) - limited
        ),
        "poses_in_catalogue": len(catalog),
    }


def tool_manage_mobility(args: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    args = args or {}
    actions = {"plan": _plan, "log": _log, "history": _history, "profile": _profile}
    action = str(args.get("action") or "").strip().lower()
    if action not in actions:
        return mcp_error(f"action must be one of: {', '.join(actions)}", error_code="INVALID_ACTION")
    try:
        return actions[action](args, _table())
    except (ValueError, TypeError, AttributeError) as e:
        return mcp_error(str(e), error_code="INVALID_ARG")
