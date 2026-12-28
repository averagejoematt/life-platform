"""mcp/tools_mobility.py — `manage_mobility`: plan a stretching session, log it, read the history, keep the profile. OWNER-ONLY.

The rules are `training.mobility_generator`, the rows `training.mobility_repo` (a partition of its own, so nothing here
touches Hevy, a workout number or a training total). The session is played by the timer page; the link carries the poses
and times and nothing about why, because a reason line can name a pose he cannot do yet.
"""

from __future__ import annotations

import difflib
import json
from collections import Counter
from typing import Any, Optional

from common.pacific_time import pacific_today, parse_day_key, shift_day_key
from training import mobility_repo as repo
from training.mobility_catalog import REGIONS, Pose, catalog_version, load_catalog
from training.mobility_generator import Profile, Request, Settings, generate, ruled_out
from training.mobility_routine import MODES, SESSION_KINDS, Routine, from_result_code, timer_url

from mcp.utils import mcp_error

MANAGE_MOBILITY_DESCRIPTION = (
    "OWNER-ONLY. Stretching and mobility sessions, separate from strength training. action='plan': build a session for `date` "
    "and return the poses with the reason for each, the minutes and `timer_url`, the hands-free timer link to give him. "
    "mode='in_lift' (10 min, 15 at most) for the end of a lifting day; 'express' 10, 'standard' 20-25 or 'extended' 30-40 min "
    "on its own, any time of day. Leave `kind` out to rotate; 'pre_sleep' for a wind-down. The same request returns the same "
    "session; reseed=true for a different one. action='log': record a finished session from the code the timer page copies "
    "(a hand-made link's code is accepted too). action='history': what he performed, region counts, and planned sessions with "
    "no result, which are unknown, never done. action='profile': read or change what he cannot do yet, excludes, is uncertain "
    "about, likes or dislikes; change it only on his say-so. `waiting_for_him` lists poses kept out because nobody has confirmed "
    "what they are; only his 'fine' or 'like' lets one in. Never quoted on the site or in an email."
)

MANAGE_MOBILITY_INPUT = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["plan", "log", "history", "profile"], "description": "What to do."},
        "date": {"type": "string", "description": "plan: the day it is for, YYYY-MM-DD (default today, Pacific)."},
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
        "minutes": {"type": "integer", "description": "plan: a length within the mode's range."},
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
        "notes": {"type": "string", "description": "log: his words about the session (optional)."},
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


def _plan(args: dict[str, Any], table: Any) -> dict[str, Any]:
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
                return _summary(stored)
    history = repo.history(table, _back(date, _HISTORY_DAYS), date)
    routine = generate(catalog, profile, history, request, settings, seed=len(earlier))
    repo.put_plan(table, routine, catalog_version=catalog_version(), ask=ask, seq=len(earlier), test=test)
    return {**_summary(routine), "test": True} if test else _summary(routine)


def _log(args: dict[str, Any], table: Any) -> dict[str, Any]:
    performed = from_result_code(str(args.get("result_code") or ""))
    routine, catalog = performed.routine, load_catalog()
    unknown = sorted({s.pose_id for s in routine.steps} - set(catalog))
    if unknown:
        raise ValueError(f"the code names poses that are not in the catalogue: {', '.join(unknown)}")
    planned = repo.get_plan(table, routine.session_id, routine.date) is not None
    test = bool(args.get("test")) or (not planned and repo.get_plan(table, routine.session_id, routine.date, test=True) is not None)
    if test:
        planned = repo.get_plan(table, routine.session_id, routine.date, test=True) is not None
    elif not planned:  # made by hand (scripts/mobility_link.py): the code carries its own routine
        seq = len(repo.plans_on(table, routine.date))
        repo.put_plan(table, routine, origin="manual", catalog_version=catalog_version(), seq=seq)
    status = repo.put_done(table, performed, str(args.get("notes") or ""), test=test)
    steps = [{"pose_id": routine.steps[s.index].pose_id, "side": routine.steps[s.index].side, **s.__dict__} for s in performed.steps]
    outcome = _outcome(steps, catalog)
    return {
        **({"test": True} if test else {}),
        "status": status,
        "origin": "planned" if planned else "manual",
        "date": repo.performed_day(performed),
        "kind": routine.kind,
        "confirmed": performed.confirmed,
        **outcome,
        "note": "The timer ran for the poses in timer_only; he has not confirmed doing them." if outcome["timer_only"] else None,
    }


def _outcome(steps: list[dict[str, Any]], catalog: dict[str, Pose]) -> dict[str, list[str]]:
    """What happened to each pose, by side only where the sides differ. The timer running out is its own answer."""
    out: dict[str, list[str]] = {k: [] for k in ("done", "modified", "not_done", "timer_only", "skipped", "not_reached")}
    by_pose: dict[str, list[tuple[str, str]]] = {}
    for s in steps:
        ended = {"skipped": "skipped", "abandoned": "not_reached"}.get(s["end"]) or s["confirm"] or "timer_only"
        by_pose.setdefault(s["pose_id"], []).append((s["side"], ended))
    for pose_id, sides in by_pose.items():
        name = catalog[pose_id].name if pose_id in catalog else pose_id
        if len({ended for _, ended in sides}) == 1:
            out[sides[0][1]].append(name)
        else:
            for side, ended in sides:
                out[ended].append(f"{name}, {side}")
    return out


def _history(args: dict[str, Any], table: Any) -> dict[str, Any]:
    today, catalog = pacific_today(), load_catalog()
    days = min(max(1, int(args.get("days") or _HISTORY_DAYS)), _MAX_HISTORY_DAYS)
    rows = repo.done_rows(table, _back(today, days), today)
    sessions = [
        {
            **{k: r[k] for k in ("date", "kind", "mode", "started_at", "confirmed", "notes")},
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


def _pose_id(asked: str, catalog: dict[str, Pose]) -> str:
    names = {p.name.lower(): p.id for p in catalog.values()} | {i: i for i in catalog}
    if asked.strip().lower() in names:
        return names[asked.strip().lower()]
    near = difflib.get_close_matches(asked.strip().lower(), names, n=3)
    raise ValueError(f"no pose called {asked!r}; nothing was changed" + (f" (close: {', '.join(near)})" if near else ""))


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
