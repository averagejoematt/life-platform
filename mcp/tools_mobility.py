"""mcp/tools_mobility.py — `manage_mobility`: plan a stretching session, log it, read the history, keep the profile. OWNER-ONLY.

The rules are `training.mobility_generator`, the rows `training.mobility_repo` (a partition of its own, so nothing here
touches Hevy, a workout number or a training total). The session is played by the timer page; the link carries the poses
and times and nothing about why, because a reason line can name a pose he cannot do yet.
"""

from __future__ import annotations

import difflib
import json
import logging
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, Mapping, Optional, Sequence, Union

from common.pacific_time import pacific_today, parse_day_key, shift_day_key
from training import mobility_inputs as inputs, mobility_repo as repo
from training.hevy_note_types import MOBILITY_CUE_MARK, MOBILITY_NOTE_HEADING
from training.mobility_catalog import AREAS, REGIONS, Pose, catalog_version, choose_versions, load_catalog, merged
from training.mobility_generator import (
    HistoryDay,
    Influences,
    Profile,
    Request,
    Settings,
    approved,
    generate,
    limited,
    minutes_on,
    needs_dose,
    ruled_out,
)
from training.mobility_routine import MODES, SESSION_KINDS, Routine, Step, from_result_code, session_id_for, timer_url

from mcp import mobility_context
from mcp.utils import mcp_error

logger = logging.getLogger("tools_mobility")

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
    "about, likes or dislikes, and `avoid`, a joint, area or position he must stay out of; change it only on his say-so. A new "
    "limit replaces every open session it touches: give him the ones under `replanned` and say if a Hevy note was not updated. "
    "`feels` is how an area is for now (tight, sore, pain, settled); a plan's `why` says what shaped it, for the chat only. Ask what is "
    "under `ask_if_settled` once. `suggestions` are marks to offer him, never applied. "
    "`pose` returns one exercise in full: how to do it, cues, easier options, source. `waiting_for_him` lists poses kept out "
    "until he says 'fine' or 'like'; `needs_version` those kept out until he says which version he does; `needs_a_dose` those no source gives a dose for; `held_with_an_easier_one` those out because he limited their easier version. Never quoted on the "
    "site or in an email."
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
        "avoid": {
            "type": "object",
            "description": (
                "profile: {area: his reason, or false to lift it}. A joint (wrists, knees, neck, lower_back, shoulders, ankles), a "
                "region, or a position (standing, kneeling, seated, prone, supine). Beats every other mark."
            ),
        },
        "feels": {
            "type": "object",
            "description": (
                "profile or log: {area: how it is for now}, on his word: tight | less tight | sore | less sore | 'pain: his words' | "
                "settled. Tight and sore fade over a week; pain keeps the area out until he says settled."
            ),
        },
        "felt": {
            "type": "object",
            "description": "log: {pose: too_hard | helped | uncomfortable | pain}. Pain takes that pose out at once.",
        },
        "version": {"type": "object", "description": "profile: {pose: version id}, for a pose under `needs_version`."},
        "pose": {"type": "string", "description": "profile: return this exercise in full."},
        "private_poses": {
            "type": "array",
            "items": {"type": "object"},
            "description": "profile: store exercises only his old app had, in the catalogue's shape. All or nothing.",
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
_HARD_LIMITS = ("cannot_yet", "exclude")
_HISTORY_DAYS = 14  # what the rules look back over
_MAX_HISTORY_DAYS = 366
_DAYS_AHEAD = 31  # how far ahead a new limitation looks for sessions to replace
_OLD_LINK = "a link he already has still opens the old session; use the new one"


def _table() -> Any:
    from mcp.config import table

    return table


def _catalog(table: Any, profile: Optional[Profile] = None) -> dict[str, Pose]:
    """Every pose the rules may see: the public catalogue, his private ones, each on the version he does."""
    rows = repo.private_poses(table)
    public = load_catalog()
    return choose_versions(merged(public, rows) if rows else public, (profile or repo.get_profile(table)).versions)


def _back(day: str, days: int) -> str:
    return shift_day_key(day, -days)


def _dose(amount: int, reps: bool, each_side: bool) -> str:
    text = f"{amount} reps" if reps else f"{amount // 60}:{amount % 60:02d}"
    return f"{text} each side" if each_side else text


def _summary(r: Routine, catalog: Mapping[str, Pose]) -> dict[str, Any]:
    poses = []
    for s in r.steps:
        if s.side != "right":  # the right side repeats the left
            amount = s.reps if s.reps is not None else s.seconds
            dose = _dose(int(amount or 0), s.reps is not None, s.side == "left")
            pose = catalog.get(s.pose_id)
            cue = pose.cues[0] if pose and pose.cues else ""
            poses.append({"pose_id": s.pose_id, "name": s.name, "dose": dose, "cue": cue, "reason": s.reason})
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
    """The text for the Hevy routine's Stretching block: the poses to follow with any timer, each with one
    form cue, then the link on its own line. Never a reason or a limitation: a routine is not a private place."""
    kind = summary["kind"].replace("_", " ").capitalize()
    poses = [f"{p['name']} {p['dose']}" + (f"{MOBILITY_CUE_MARK}{p['cue']}" if p["cue"] else "") for p in summary["poses"]]
    return "\n".join([f"{MOBILITY_NOTE_HEADING}{kind} · {summary['minutes']} min", *poses, "", "Timer (optional):", summary["timer_url"]])


@dataclass(frozen=True)
class _View:
    """Everything one day's plan is decided on. `rules` is his profile with pain counted as a limitation."""

    kept: Profile
    rules: Profile
    catalog: Mapping[str, Pose]
    barred: frozenset[str]
    feelings: inputs.Feelings
    now: Influences
    cardio: str
    problems: tuple[str, ...]
    seen: mobility_context.Context


def _view(table: Any, day: str, profile: Optional[Profile] = None, seen: Optional[mobility_context.Context] = None) -> _View:
    """`seen` is the record already read in this call; several sessions are planned on one read."""
    kept, settings, today = profile or repo.get_profile(table), Settings(), pacific_today()
    seen = seen or mobility_context.read(min(day, today))
    feelings = inputs.feelings(kept, day, seen.workouts, seen.open_pain)
    lean, cardio = inputs.cardio_lean(seen.cardio, seen.usual_cardio, settings)
    if day > shift_day_key(today, 1):
        lean, cardio = {}, "Walking and cycling were left out: this session is too far ahead to know them"
    now = inputs.influences(feelings.feels, day, inputs.strength_credit(seen.workouts, day, settings), lean, settings)
    rules, catalog = inputs.held_out(kept, feelings.feels), _catalog(table, kept)
    problems = seen.problems
    if feelings.unplaced:
        problems += ("A workout note mentions pain without naming an area; ask him where before planning around it",)
    return _View(kept, rules, catalog, ruled_out(catalog, rules), feelings, now, cardio, problems, seen)


def lifting_day_session(date: str, minutes: Optional[int], store: bool, seen: Any = None) -> dict[str, Any]:
    """The stretching for one lifting day: the one already planned, else a new one. `store=False` is a preview of it. This runs
    inside a routine's commit, so pain first seen here is kept, and the other open sessions are replaced at his next plan."""
    table = _table()
    view = _view(table, date, seen=seen)
    if store and view.feelings.new_pain:
        pain = {area: {**entry, "to_replan": True} for area, entry in view.feelings.new_pain.items()}
        view = replace(view, kept=replace(view.kept, feels={**view.kept.feels, **pain}))
        repo.put_profile(table, view.kept)
    for _, stored in reversed(repo.plans_on(table, date)):
        if stored.mode == "in_lift" and not view.barred & {s.pose_id for s in stored.steps}:
            return _told(stored, view)
    return _session(_request({"date": date, "mode": "in_lift", "minutes": minutes}), table, view, store)


def _told(routine: Routine, view: _View) -> dict[str, Any]:
    """One session as the tool returns it, with what could not be read when it was made."""
    return {**_with_note(_summary(routine, view.catalog)), **({"not_known": list(view.problems)} if view.problems else {})}


def _with_note(summary: dict[str, Any]) -> dict[str, Any]:
    return {**summary, "hevy_note": _hevy_note(summary)} if summary["mode"] == "in_lift" else summary


@dataclass(frozen=True)
class _Asked:
    request: Request
    held_back: int
    test: bool
    reseed: bool


def _request(args: dict[str, Any]) -> _Asked:
    """The plan call, checked whole before anything is read or written."""
    date = str(args.get("date") or pacific_today())
    if parse_day_key(date) is None:
        raise ValueError("date must be YYYY-MM-DD")
    mode, kind = str(args.get("mode") or "standard"), args.get("kind")
    regions = tuple(sorted(args.get("regions") or ()))
    if mode not in MODES or (kind is not None and kind not in SESSION_KINDS):
        raise ValueError(f"mode must be one of {', '.join(MODES)} and kind one of {', '.join(SESSION_KINDS)}")
    if regions and kind is None:
        kind = "targeted"
    if kind == "targeted" and not regions:
        raise ValueError("a targeted session needs at least one region")
    if not set(regions) <= set(REGIONS):
        raise ValueError(f"unknown region: {', '.join(sorted(set(regions) - set(REGIONS)))}")
    minutes = int(args["minutes"]) if args.get("minutes") else None
    context = "in_lift" if mode == "in_lift" else "standalone"
    held_back = max(0, int(args.get("no_repeat_days", Settings().no_repeat_days)))
    request = Request(date, kind, mode, context, minutes, bool(args.get("before_lift")), regions)
    return _Asked(request, held_back, bool(args.get("test")), bool(args.get("reseed")))


def _plan(args: dict[str, Any], table: Any) -> dict[str, Any]:
    """The plan action: the session, why it is what it is, and anything a new pain note changed on the way."""
    asked = _request(args)
    view = _view(table, asked.request.date)
    extra: dict[str, Any] = {}
    if not asked.test:
        extra, view = _keep_pain(table, view)
    try:
        return {**_session(asked, table, view), **extra}
    except ValueError as e:
        if not extra:
            raise
        return {"session": None, "problem": str(e), **extra}  # what changed on the way is still told


def _keep_pain(table: Any, view: _View) -> tuple[dict[str, Any], _View]:
    """Pain from a workout note goes into his profile until he says it has settled, and the sessions it touches are replaced.
    Old pain is asked about once."""
    due = inputs.due_a_question(view.feelings.feels, pacific_today(), Settings())
    feels = {**view.kept.feels, **view.feelings.new_pain}
    fresh = bool(view.feelings.new_pain) or any(e.get("to_replan") for e in feels.values())
    if not fresh and not due:
        return {}, view
    feels = {a: {**{k: v for k, v in e.items() if k != "to_replan"}, **({"asked": True} if a in due else {})} for a, e in feels.items()}
    view = replace(view, kept=replace(view.kept, feels=feels))
    repo.put_profile(table, view.kept)
    replanned = _replace_open_plans(table, view.kept, view.catalog, view.seen) if fresh else []
    return {**({"ask_if_settled": due} if due else {}), **({"replanned": replanned} if replanned else {})}, view


def _session(asked_for: _Asked, table: Any, view: _View, store: bool = True) -> dict[str, Any]:
    request, held_back, test = asked_for.request, asked_for.held_back, asked_for.test
    date = request.date
    live = sorted(
        [a, e["kind"], e["since"], bool(e.get("less"))]
        for a, e in view.feelings.feels.items()
        if inputs.region(a) in {*view.now.tight, *view.now.sore}
    )
    # what he said since the last plan makes this a new request
    ask = json.dumps(
        [request.kind, request.mode, request.minutes, request.before_lift, request.regions, held_back, *([live] if live else [])]
    )
    if not asked_for.reseed and not test:
        for asked, stored in reversed(repo.plans_on(table, date)):
            if asked == ask and not view.barred & {s.pose_id for s in stored.steps}:
                return {**_told(stored, view), "why": repo.why_of(table, stored.session_id, date)}
    routine, why = _build(table, view, request, held_back, ask, store, test)
    summary = {**_told(routine, view), "why": why}
    return {**summary, "test": True} if test else summary


def _build(
    table: Any, view: _View, request: Request, held_back: int, ask: str, store: bool, test: bool = False, replaces: str = ""
) -> tuple[Routine, list[str]]:
    """Generate one session and keep it, with what shaped it."""
    date, earlier = request.date, repo.plans_on(table, request.date)
    history, settings = repo.history(table, _back(date, _HISTORY_DAYS), date), Settings(no_repeat_days=held_back)
    routine = generate(view.catalog, view.rules, history, request, settings, seed=len(earlier), now=view.now)
    done = _minutes_by_area([h for h in history if h.date > _back(date, 7)], view.catalog)
    why = inputs.why(view.feelings.feels, date, done, view.now.credit, view.cardio, settings)
    seq = len(repo.plans_on(table, date, test=True)) if test else len(earlier)
    if test:  # an id no real session can have, so neither record can ever be taken for the other
        routine = replace(routine, session_id=session_id_for(f"test|{date}", routine.kind, request.mode, routine.context, seq))
    kept = {"catalog_version": catalog_version(), "ask": ask, "seq": seq, "test": test, "replaces": replaces, "why": why}
    if store and not repo.put_plan(table, routine, **kept):
        routine = repo.get_plan(table, routine.session_id, date, test) or routine  # another call planned it first
    return routine, why


def _minutes_by_area(history: Sequence[HistoryDay], catalog: Mapping[str, Pose]) -> dict[str, float]:
    """Minutes of stretching he did, per area a pose is mainly for. A pose for two areas counts in both."""
    out: Counter[str] = Counter()
    for h in history:
        for pose in (catalog[i] for i in h.pose_ids if i in catalog):
            out.update({area: minutes_on(pose, h) for area in pose.primary})
    return {area: round(m, 1) for area, m in out.most_common()}


def _replace_open_plans(
    table: Any, profile: Profile, catalog: Mapping[str, Pose], seen: Optional[mobility_context.Context] = None
) -> list[dict[str, Any]]:
    """Every session still ahead of him that holds a pose he must not do gets a new one, in Hevy too. The old row stays."""
    today = pacific_today()
    until, barred = shift_day_key(today, _DAYS_AHEAD), ruled_out(catalog, inputs.held_out(profile))
    out = []
    for row in repo.open_plans(table, today, until):
        old = repo.routine_of(row)
        hit = sorted({s.name for s in old.steps if s.pose_id in barred})
        if not hit:
            continue
        told: dict[str, Any] = {"date": old.date, "old_session_id": old.session_id, "taken_out": hit, "old_link": _OLD_LINK}
        try:
            asked = json.loads(row["ask"]) if row["ask"] else [None, old.mode, None, False, [], 3]
            _, mode, minutes, before_lift, regions, held_back = asked[:6]
            request = Request(old.date, old.kind, mode, old.context, minutes, before_lift, tuple(regions))
            seen = seen or mobility_context.read(today)
            view = _view(table, old.date, profile, seen)
            new, _why = _build(table, view, request, held_back, row["ask"], True, replaces=old.session_id)
            told["session"] = _told(new, view)
        except ValueError as e:
            told["session"], told["problem"] = None, f"no safe session could be built ({e}); he should not do the old one"
        if old.mode == "in_lift":
            told["hevy"] = {"status": "nothing_to_update", "reason": "no routine on Hevy for that day shows the old session"}
        out.append(told)

    # What his phone shows is what counts, and that may be an older session than the last one planned.
    for shown in _refresh_hevy(today, until, barred, seen):
        same_day = [o for o in out if o["date"] == shown["date"] and "hevy" in o]
        if same_day:
            same_day[0]["hevy"] = shown["hevy"]
        else:
            out.append(shown)
    return out


def _refresh_hevy(since: str, until: str, barred: frozenset[str], seen: Any) -> list[dict[str, Any]]:
    try:
        from mcp import hevy_stretching

        return hevy_stretching.refresh(since, until, barred, seen)
    except Exception as e:  # noqa: BLE001 — the limitation is saved whatever Hevy does; he is told the notes may be old
        logger.warning("stretching notes not checked: %s", type(e).__name__)
        reason = f"the routines on Hevy could not be checked ({type(e).__name__}); a Stretching note may still show an old session"
        return [{"date": since, "hevy": {"status": "not_updated", "reason": reason}}]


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
    felt = args.get("felt") or {}
    if not isinstance(felt, dict) or not set(felt.values()) <= set(inputs.FELT):
        raise ValueError(f"felt is {{pose: one of {', '.join(inputs.FELT)}}}; nothing was changed")
    felt_at = {i: str(how) for asked, how in felt.items() for i in _named_steps(str(asked), routine)}
    out = {i for asked in skipped for i in _named_steps(str(asked), routine)}
    changed = {i: str(what) for asked, what in modified.items() for i in _named_steps(str(asked), routine)}
    if out & set(changed):
        raise ValueError("a pose cannot be both skipped and modified; nothing was changed")
    if not (args.get("as_planned") or out or changed or felt_at or minutes is not None):
        return None
    day = args.get("date")
    if day is None and routine.date > pacific_today():
        day = pacific_today()  # tomorrow's session, done today
    said_minutes, notes = None if minutes is None else int(minutes), str(args.get("notes") or "")
    return repo.Said(day, bool(args.get("as_planned")), frozenset(out), changed, said_minutes, notes, felt_at)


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
    """The log action. What hurt is kept out at once, on his word; anything milder only becomes a mark he is offered."""
    before, whole = repo.get_profile(table), _catalog(table, Profile())
    marked = _new_marks({"feels": args.get("feels")}, before, whole)  # refuses a bad entry before anything is written
    out, hurt = _log_session(args, table)
    if out.get("test"):
        return out
    changed = _new_marks({"set": dict.fromkeys(sorted(hurt & set(whole)), "cannot_yet")}, marked, whole)
    if changed != before:
        repo.put_profile(table, changed)
    catalog = choose_versions(whole, changed.versions)
    if hurt or _reports_pain(args):
        out["held_out_for_pain"], out["replanned"] = sorted(hurt), _replace_open_plans(table, changed, catalog)
    return {**out, "suggestions": _suggestions(table, changed, catalog)}


def _reports_pain(args: dict[str, Any]) -> bool:
    return any(str(v).strip().lower().startswith("pain") for v in (args.get("feels") or {}).values())


def _hurt(said: Optional[repo.Said], routine: Routine) -> set[str]:
    return {routine.steps[i].pose_id for i, how in said.felt.items() if how == "pain"} if said else set()


def _suggestions(table: Any, profile: Profile, catalog: Mapping[str, Pose]) -> dict[str, str]:
    today = pacific_today()
    return inputs.suggestions(repo.done_rows(table, _back(today, 28), today), profile, catalog)


def _log_session(args: dict[str, Any], table: Any) -> tuple[dict[str, Any], set[str]]:
    """The record, and the poses he said hurt."""
    again, notes = args.get("again"), str(args.get("notes") or "")
    if not args.get("result_code"):
        routine, test = _which(args, table)
        planned, said = True, _said(args, routine)
        logged = repo.is_logged(table, routine, test)
        if said is None and notes and logged:
            said = repo.Said(None, False, frozenset(), {}, None, notes)
        if said is None or not (logged or args.get("as_planned") or said.skipped or said.changed):
            raise ValueError("say whether he did it as planned (as_planned=true) or what he skipped or modified; nothing was changed")
        return _logged(table, routine, repo.put_said(table, routine, said, test, again), planned, test, again), _hurt(said, routine)

    performed = from_result_code(str(args["result_code"]))
    routine, catalog = performed.routine, _catalog(table)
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
    return _logged(table, routine, status, planned, test, again, performed.started_at), _hurt(said, routine)


def _logged(
    table: Any, routine: Routine, status: str, planned: bool, test: bool, again: Optional[bool], started_at: str = ""
) -> dict[str, Any]:
    """The record as it now stands, not the call that changed it."""
    row = repo.record_of(table, routine, test, again, started_at)
    outcome = _outcome(row["steps"], _catalog(table))  # steps-truth: poses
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
    said = row.get("minutes")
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
    today, catalog = pacific_today(), _catalog(table)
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
        "minutes_7_days": _minutes_by_area(repo.history(table, _back(today, 6), today), catalog),
        "suggestions": _suggestions(table, repo.get_profile(table), catalog),
        "not_logged": [
            {"session_id": r.session_id, "date": r.date, "kind": r.kind, "mode": r.mode, "status": "unknown"}
            for r in repo.planned_unlogged(table, _back(today, days), today)
        ],
    }


def _pose_id(asked: str, catalog: Mapping[str, Union[Pose, Step]], where: str = "") -> str:
    names = {a.lower(): i for i, p in catalog.items() for a in getattr(p, "aliases", ())}
    names |= {p.name.lower(): i for i, p in catalog.items()} | {i: i for i in catalog}
    if asked.strip().lower() in names:
        return names[asked.strip().lower()]
    near = difflib.get_close_matches(asked.strip().lower(), names, n=3)
    raise ValueError(
        f"no pose called {asked!r}{where and ' ' + where}; nothing was changed" + (f" (close: {', '.join(near)})" if near else "")
    )


def _entry(pose: Pose, profile: Profile) -> dict[str, Any]:
    """One exercise in full. Checked mechanics, evidence and his approval are three answers, never one."""
    marks = [name for name in repo.PROFILE_SETS if name != "equipment" and pose.id in getattr(profile, name)]
    return {
        **{k: getattr(pose, k) for k in ("id", "name", "how", "modify", "easier", "position", "source_url", "dose_note")},
        **{k: list(getattr(pose, k)) for k in ("cues", "primary", "secondary", "strain", "equipment", "cautions")},
        "sides": "each side" if pose.unilateral else "both together",
        "usual_dose": _dose(pose.default, pose.dose_kind == "reps", pose.unilateral),
        "mechanics_checked": pose.verified,
        "evidence": pose.evidence,
        "his_marks": marks,
        "needs_a_dose": needs_dose(pose),
        "inside_a_limitation": limited(pose, profile),
        "can_be_planned": approved(pose, profile)
        and not limited(pose, profile)
        and not {"excluded", "cannot_yet", "uncertain"} & set(marks),
        **({"versions": {k: v["label"] for k, v in pose.versions.items()}} if pose.versions else {}),
    }


def _easier_than(catalog: Mapping[str, Pose], pose_id: str) -> list[str]:
    chain, link = [], catalog[pose_id].easier
    while link:
        chain.append(link)
        link = catalog[link].easier
    return chain


def _new_marks(args: dict[str, Any], profile: Profile, catalog: Mapping[str, Pose]) -> Profile:
    """The profile with this call's changes. Any bad entry raises, so nothing is half changed."""
    sets = {name: set(getattr(profile, name)) for name in repo.PROFILE_SETS}
    marks = args.get("set") or {}
    if wrong := [m for m in marks.values() if m not in _MARKS]:
        raise ValueError(f"unknown mark {wrong[0]!r}; use {', '.join(_MARKS)}; nothing was changed")
    for asked, mark in sorted(marks.items(), key=lambda m: m[1] in _HARD_LIMITS):  # a limit has the last word
        pose_id = _pose_id(str(asked), catalog)
        joins, leaves = _MARKS[mark]
        for name in leaves:
            sets[name].discard(pose_id)
        if mark in _HARD_LIMITS and pose_id not in getattr(profile, joins):
            # an earlier "fine" or "like" on a harder version was said before he knew this; he can say it again
            harder = {i for i in catalog if pose_id in _easier_than(catalog, i)}
            sets["confirmed"] -= harder
            sets["favoured"] -= harder
        sets[joins].add(pose_id)
    if args.get("equipment") is not None:
        sets["equipment"] = {str(e) for e in args["equipment"]}
    seen: Optional[mobility_context.Context] = None
    avoid, versions, feels = dict(profile.avoid), dict(profile.versions), dict(profile.feels)
    for area, value in (args.get("feels") or {}).items():
        feeling = inputs.said(value, pacific_today())
        area = inputs.area_of(area, feeling)
        if feeling["kind"] == "settled":  # the notes he has already written are what he is talking about
            seen = seen or mobility_context.read(pacific_today())
            feeling["covers"] = inputs.covered(area, seen.open_pain)
        feels[area] = inputs.after(feels.get(area), feeling)
    for area, reason in (args.get("avoid") or {}).items():
        area = str(area).strip().lower().replace(" ", "_")
        if area not in AREAS:
            raise ValueError(f"unknown area {area!r}; use one of {', '.join(AREAS)}; nothing was changed")
        if reason is False:
            avoid.pop(area, None)
        else:
            avoid[area] = reason if isinstance(reason, str) else ""
    for asked, version in (args.get("version") or {}).items():
        pose_id = _pose_id(str(asked), catalog)
        if version not in catalog[pose_id].versions:
            raise ValueError(f"{asked} has the versions {', '.join(catalog[pose_id].versions) or 'none'}; nothing was changed")
        versions[pose_id] = str(version)
    return Profile(**{name: frozenset(v) for name, v in sets.items()}, avoid=avoid, versions=versions, feels=feels)


def _profile(args: dict[str, Any], table: Any) -> dict[str, Any]:
    # Everything is read and checked before the first write, so a bad entry anywhere leaves all of it as it was.
    before, entries = repo.get_profile(table), args.get("private_poses") or []
    if not all(isinstance(e, dict) and e.get("id") for e in entries):
        raise ValueError("every private pose needs an id; nothing was changed")
    kept = {r["id"]: r for r in repo.private_poses(table)} | {e["id"]: e for e in entries}
    if len({e["id"] for e in entries}) != len(entries):
        raise ValueError("a private pose is given twice; nothing was changed")
    whole = merged(load_catalog(), kept.values()) if kept else load_catalog()  # every version still named, so one can be changed
    changed = _new_marks(args, before, whole)
    catalog = choose_versions(whole, changed.versions)
    asked = _pose_id(str(args["pose"]), catalog) if args.get("pose") else None

    for entry in entries:
        repo.put_private_pose(table, entry)
    if changed != before:
        repo.put_profile(table, changed)
    # Asked on every call that limits something, changed or not, so saying it again finishes a refresh that failed.
    limiting = any(m not in ("fine", "like") for m in (args.get("set") or {}).values()) or any(
        r is not False for r in (args.get("avoid") or {}).values()
    )
    limiting = limiting or _reports_pain(args)
    rules = inputs.held_out(changed)
    replanned = _replace_open_plans(table, changed, catalog) if limiting else []
    if asked:
        return {"pose": _entry(catalog[asked], rules), **({"replanned": replanned} if replanned else {})}
    out = ruled_out(catalog, rules)
    limits = changed.excluded | changed.cannot_yet
    return {
        **{name: sorted(getattr(changed, name)) for name in repo.PROFILE_SETS},
        **{name: dict(getattr(changed, name)) for name in repo.PROFILE_MAPS},
        "waiting_for_him": sorted(
            i
            for i, p in catalog.items()
            if i in out
            and i not in limits
            and not p.versions
            and not needs_dose(p)
            and not limited(p, rules)
            and (i in changed.uncertain or not approved(p, changed))
        ),
        "needs_version": {i: {k: v["label"] for k, v in p.versions.items()} for i, p in catalog.items() if p.versions},
        "needs_a_dose": sorted(i for i, p in catalog.items() if needs_dose(p)),
        "held_with_an_easier_one": sorted(
            i for i, p in catalog.items() if i in out - limits - changed.uncertain and approved(p, changed) and not limited(p, rules)
        ),
        "kept_out_by_avoid": sorted(i for i, p in catalog.items() if limited(p, changed)),
        "kept_out_by_pain": sorted(i for i, p in catalog.items() if limited(p, rules) and not limited(p, changed)),
        "poses_in_catalogue": len(catalog),
        "private_poses": sum(p.source == "private" for p in catalog.values()),
        "can_be_planned": len(catalog) - len(out),
        **({"replanned": replanned} if replanned else {}),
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
