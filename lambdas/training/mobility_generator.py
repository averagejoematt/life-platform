"""mobility_generator.py — picks, orders and times a mobility session. Rules and weights only.

A pure function of (catalogue, profile, history, request, settings, seed): no clock, no storage, no
AI call. The same inputs give the same session; a new seed gives a different one.

How a session is built: score every eligible pose, draw the number of poses the mode calls for
(weighted, never two that do the same job), keep the draw whose dose ranges can fill the time, scale
the holds to fit, then order by body position so he gets up and down as little as possible.
"""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, field
from datetime import date as date_type
from typing import Any, Mapping, Sequence

from common.pacific_time import parse_day_key

from training.mobility_catalog import KIND_REGIONS, NEW_POSE_S, POSITIONS, SWITCH_S, Pose, fits, pose_steps, touches
from training.mobility_routine import CONTEXTS, MODES, SESSION_KINDS, Routine, Step, session_id_for

BODY_KINDS = ("full_body", "upper", "lower", "hips", "back_spine")  # the weekday rotation
_COUNT = {"express": (2, 3), "standard": (4, 5), "extended": (6, 7), "in_lift": (2, 3)}
_SECONDS = {"express": (600, 600, 600), "standard": (1200, 1380, 1500), "extended": (1800, 2100, 2400)}  # low, aim, high
_DRAWS = 200
_ROUND_S = 5
_SHORT_BY_S = 90


@dataclass(frozen=True)
class Profile:
    excluded: frozenset[str] = frozenset()
    cannot_yet: frozenset[str] = frozenset()
    favoured: frozenset[str] = frozenset()
    disliked: frozenset[str] = frozenset()
    equipment: frozenset[str] = frozenset()
    uncertain: frozenset[str] = frozenset()  # he cannot tell what it is, so it waits
    confirmed: frozenset[str] = frozenset()  # he said it is fine
    avoid: Mapping[str, str] = field(default_factory=dict)  # a joint, area or position he must keep out of -> his reason
    versions: Mapping[str, str] = field(default_factory=dict)  # pose -> which reading of it he does
    feels: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)  # area -> how it is for now; training.mobility_inputs


@dataclass(frozen=True)
class Settings:
    no_repeat_days: int = 3
    no_repeat_penalty: float = 0.25
    coverage: bool = True
    favoured_weight: float = 1.5
    disliked_weight: float = 0.4
    in_lift_default_s: int = 600
    in_lift_max_s: int = 900
    pre_lift_max_hold_s: int = 60
    # Rules of thumb for the time being, all of them his to change. None is a measurement.
    strength_sets_per_minute: float = 3.0  # working sets that count as one minute of stretching when choosing; 0 = off
    strength_cap_min: float = 3.0  # the most credit one area gets for a week of lifting; 0 = off
    cardio_weight: float = 1.2
    cardio_over: float = 1.5  # the last two days against his usual two days
    cardio_over_min: float = 30.0
    tight_weight: float = 2.0
    sore_weight: float = 1.6
    fade_days: int = 7
    boost_max: float = 2.0  # what all of these together may do to one pose
    pair_weight: float = 1.5  # an active drill beside a hold for the same area, or the other way round


@dataclass(frozen=True)
class Influences:
    """What leans one session. None of it is stretching done, and none of it can bring back a pose that is ruled out."""

    credit: Mapping[str, float] = field(default_factory=dict)  # area -> minutes of credit for lifting
    lean: Mapping[str, str] = field(default_factory=dict)  # area -> why (more walking or cycling than usual)
    tight: Mapping[str, float] = field(default_factory=dict)  # area -> 1 today, fading to 0
    sore: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Request:
    date: str
    kind: str | None
    mode: str
    context: str
    minutes: int | None = None
    before_lift: bool = False
    regions: tuple[str, ...] = ()


@dataclass(frozen=True)
class HistoryDay:
    date: str
    pose_ids: tuple[str, ...]
    kind: str | None
    seconds: Mapping[str, float] = field(default_factory=dict)  # pose -> how long he spent on it; the usual dose if not known


@dataclass(frozen=True)
class _Pick:
    pose: Pose
    weight: float
    reason: str
    gentle: bool = False  # no longer than its usual hold


def _day(key: str) -> date_type:
    day = parse_day_key(key)
    if day is None:
        raise ValueError(f"not a date: {key!r}")
    return day


def _days_before(day: str, earlier: str) -> int:
    return (_day(day) - _day(earlier)).days


def approved(pose: Pose, profile: Profile) -> bool:
    """May it be served as far as knowing the pose goes? A pose he already did needs its mechanics checked or his word. One
    we added, or one only his old app had, needs both. One with two readings waits until he says which, whatever its mark."""
    said = pose.id in profile.confirmed | profile.favoured
    if pose.versions:
        return False
    if pose.source == "common":
        return pose.verified or said
    return pose.verified and said and not needs_dose(pose)


def needs_dose(pose: Pose) -> bool:
    """An addition nobody we could read states a dose for. His approval alone does not let it in."""
    return pose.source == "curated" and not pose.dose_note


def limited(pose: Pose, profile: Profile) -> bool:
    """A limitation wider than one pose. It beats every mark and every priority; only he can lift it."""
    return any(touches(pose, area) for area in profile.avoid)


def ruled_out(catalog: Mapping[str, Pose], profile: Profile) -> frozenset[str]:
    """Every pose that must not be served: excluded, cannot do yet, uncertain, inside a limitation, or not approved.
    Ruling a pose out rules out its harder versions too, unless he has said that harder one itself is fine."""
    vouched = profile.confirmed | profile.favoured
    limits = profile.excluded | profile.cannot_yet

    def out(pose: Pose) -> bool:
        if pose.id in limits | profile.uncertain or limited(pose, profile) or not approved(pose, profile):
            return True
        easier = pose.easier
        while easier and pose.id not in vouched:
            if easier in limits:
                return True
            easier = catalog[easier].easier
        return False

    return frozenset(p.id for p in catalog.values() if out(p))


def default_kind(date: str, history: Sequence[HistoryDay], wind_down: bool = True, tight: Mapping[str, float] | None = None) -> str:
    """Sunday is pre-sleep unless it goes with a lift; otherwise the body kind he has gone longest without, among those that
    reach an area he called tight in the last few days."""
    if wind_down and _day(date).weekday() == 6:
        return "pre_sleep"
    last = {k: max((h.date for h in history if h.kind == k and h.pose_ids), default="") for k in BODY_KINDS}
    pressing = {a for a, left in (tight or {}).items() if left > 0.5}
    kinds = [k for k in BODY_KINDS if pressing & KIND_REGIONS[k]] or BODY_KINDS
    return min(kinds, key=lambda k: last[k])


def _target_seconds(request: Request, settings: Settings) -> int:
    asked = request.minutes * 60 if request.minutes else None
    if request.mode == "in_lift":
        return max(120, min(asked or settings.in_lift_default_s, settings.in_lift_max_s))
    low, aim, high = _SECONDS[request.mode]
    return max(low, min(asked or aim, high))


def _same_window(catalog: Mapping[str, Pose], pose_id: str) -> set[str]:
    """The pose and its alternatives: doing one rests them all."""
    group = catalog[pose_id].group if pose_id in catalog else None
    return {pose_id} | {p.id for p in catalog.values() if group and p.group == group}


def minutes_on(pose: Pose, done: HistoryDay) -> float:
    sides = 2 if pose.unilateral else 1
    return done.seconds.get(pose.id, pose.default * (pose.rep_seconds or 1) * sides) / 60


def _region_state(
    catalog: Mapping[str, Pose], history: Sequence[HistoryDay], day: str
) -> tuple[dict[str, float], dict[str, int], dict[str, int]]:
    """(minutes per region, days since each region, days since each pose); a week counts double the week before."""
    load: dict[str, float] = {}
    region_days: dict[str, int] = {}
    pose_days: dict[str, int] = {}
    for h in history:
        ago = _days_before(day, h.date)
        if not 0 <= ago <= 14:
            continue
        for pose_id in h.pose_ids:
            for used in _same_window(catalog, pose_id):
                pose_days[used] = min(ago, pose_days.get(used, ago))
            if pose_id not in catalog:
                continue
            minutes = minutes_on(catalog[pose_id], h)
            for region in catalog[pose_id].primary:
                load[region] = load.get(region, 0.0) + minutes * (1.0 if ago <= 7 else 0.5)
                region_days[region] = min(ago, region_days.get(region, ago))
    return load, region_days, pose_days


def _pool(
    catalog: Mapping[str, Pose],
    profile: Profile,
    history: Sequence[HistoryDay],
    request: Request,
    kind: str,
    settings: Settings,
    now: Influences,
) -> list[_Pick]:
    load, region_days, pose_days = _region_state(catalog, history, request.date)
    barred, asked = ruled_out(catalog, profile), set(request.regions)
    direct = any(asked & set(p.primary) for p in catalog.values() if p.type != "breathing" and p.id not in barred)
    counted = {r: load.get(r, 0.0) + now.credit.get(r, 0.0) for r in {*load, *now.credit}}  # lifting credit only weighs the choice
    heaviest = max(counted.values(), default=0.0)
    tender = {p.id for p in catalog.values() if any(touches(p, a) for a in now.sore)}
    too_much = {i for i in tender if catalog[i].difficulty > 2}  # a sore area gets the easier poses
    vouched = profile.confirmed | profile.favoured

    def usable(p: Pose) -> bool:
        ready = set(p.equipment) <= profile.equipment or p.id in vouched  # approving one that needs a step says he has a step
        if not ready or p.type == "breathing":
            return False
        if kind == "targeted":  # an area no pose is mainly for (the neck) takes the poses that also reach it
            return bool(asked & set(p.primary if direct else p.primary + p.secondary))
        return fits(p, kind)

    def score(p: Pose) -> tuple[float, str]:
        weight, reason = 1.0, f"For your {' and '.join(p.primary).replace('_', ' ')}"
        if settings.coverage and heaviest:
            region = min(p.primary, key=lambda r: counted.get(r, 0.0))
            weight *= 1 + sum(heaviest - counted.get(r, 0.0) for r in p.primary) / (heaviest * len(p.primary))
            ago = region_days.get(region)
            label = region.replace("_", " ")
            if ago is None:
                reason = f"No {label} work in the last 14 days"
            elif load[region] < max(load.values()) / 2:
                reason = f"Less {label} work than other areas lately; last {ago} days ago"
        if settings.no_repeat_days and pose_days.get(p.id, 99) <= settings.no_repeat_days:
            weight *= settings.no_repeat_penalty
        if p.id in profile.favoured:
            weight, reason = weight * settings.favoured_weight, "One of your favourites"
        if p.id in profile.disliked:
            weight *= settings.disliked_weight
        boost, asked_for = _boost(p, now, settings)
        if asked_for:
            reason = f"{'; '.join(asked_for)}. {reason}"
        return weight * boost, reason

    best: dict[str, _Pick] = {}
    for pose in catalog.values():
        if not usable(pose):
            continue
        weight, reason = score(pose)
        stand_in: Pose | None = pose
        if pose.id in barred and pose.id not in profile.cannot_yet and not (approved(pose, profile) and limited(pose, profile)):
            continue  # only a pose he cannot do, or a limitation keeps out, hands its place to an easier one
        if pose.id in profile.excluded | profile.uncertain:
            continue
        while stand_in and stand_in.id in barred | too_much:
            stand_in = catalog[stand_in.easier] if stand_in.easier else None
        if stand_in is None or not usable(stand_in):
            continue
        if stand_in is not pose:
            reason = f"The easier version of {pose.name}"
        held = best.get(stand_in.id)
        if held is None or weight > held.weight:
            best[stand_in.id] = _Pick(stand_in, weight, reason, stand_in.id in tender)
    return list(best.values())


def _boost(pose: Pose, now: Influences, settings: Settings) -> tuple[float, list[str]]:
    """How much his body and his cardio lean towards a pose, capped as a whole, and why. An area it only also reaches counts half."""
    boost, why = 1.0, []
    for said, left, full in (("tight", now.tight, settings.tight_weight), ("sore", now.sore, settings.sore_weight)):
        for area, share in left.items():
            reach = 1.0 if area in pose.primary else 0.5 if area in pose.secondary else 0.0
            if reach:
                boost *= 1 + (full - 1) * share * reach
                why.append(f"Your {area.replace('_', ' ')}: {said}")
    leaning = [r for r in pose.primary if r in now.lean]
    if leaning:
        boost *= settings.cardio_weight
        why.append(f"{now.lean[leaning[0]].capitalize()}")
    return min(boost, settings.boost_max), why


def _simplest(pose: Pose, catalog: Mapping[str, Pose]) -> str:
    while pose.easier:
        pose = catalog[pose.easier]
    return pose.id


def _pairs(one: Pose, other: Pose) -> bool:
    """A hold and an active drill for the same area."""
    return one.type != other.type and bool(set(one.primary) & set(other.primary))


_MIXED = ("full_body", "upper", "lower")


def _draw(
    catalog: Mapping[str, Pose], pool: Sequence[_Pick], count: int, rng: random.Random, pair_weight: float = 1.0, mixed: bool = False
) -> list[_Pick]:
    """`mixed`: no area is the main one of more than half the poses, whatever pushes for it."""
    left = list(pool)
    out: list[_Pick] = []
    taken: set[object] = set()
    held: Counter[str] = Counter()
    while left and len(out) < count:
        # held to half as it goes; where that leaves nothing to draw, to half of the poses wanted
        for most in ((len(out) + 2) // 2, (count + 1) // 2):
            if room := [p for p in left if not mixed or all(held[a] < most for a in p.pose.primary)]:
                break
        else:
            break
        pick = rng.choices(room, weights=[p.weight * (pair_weight if any(_pairs(p.pose, o.pose) for o in out) else 1) for p in room])[0]
        left.remove(pick)
        same_job = (frozenset(pick.pose.primary), pick.pose.position)
        same_stretch = _simplest(pick.pose, catalog)  # Saddle and Half Saddle are one stretch
        jobs: set[object] = {same_job, same_stretch}
        if pick.pose.group:  # a hold and the active drill for it may share a session; two holds, or two drills, may not
            jobs.add((pick.pose.group, pick.pose.type))
        if not jobs & taken:
            taken |= jobs
            held.update(pick.pose.primary)
            out.append(pick)
    return out


def _bounds(pick: _Pick, request: Request, settings: Settings) -> tuple[int, int, int]:
    """(minimum, default, maximum) dose, with long holds cut back before a lift and none past the usual on a sore area."""
    pose = pick.pose
    if request.before_lift and pose.dose_kind == "seconds":
        cap = settings.pre_lift_max_hold_s
        return min(pose.minimum, cap), min(pose.default, cap), min(pose.maximum, cap)
    return pose.minimum, pose.default, pose.default if pick.gentle else pose.maximum


def _length(pose: Pose, amount: float) -> float:
    per_side = amount * (pose.rep_seconds or 1)
    return per_side * 2 + NEW_POSE_S + SWITCH_S if pose.unilateral else per_side + NEW_POSE_S


def _fit(picks: Sequence[_Pick], target: int, request: Request, settings: Settings) -> list[int]:
    """Scale every dose by one shared fraction of its own range so the session lands at or just under target."""
    bounds = [_bounds(p, request, settings) for p in picks]

    def total(level: int) -> float:
        return sum(_length(p.pose, b[level]) for p, b in zip(picks, bounds))

    lower, upper = (0, 1) if total(1) >= target else (1, 2)
    span = total(upper) - total(lower)
    share = min(1.0, max(0.0, (target - total(lower)) / span)) if span else 0.0
    out = []
    for pick, b in zip(picks, bounds):
        amount = b[lower] + share * (b[upper] - b[lower])
        step = _ROUND_S if pick.pose.dose_kind == "seconds" else 1
        out.append(max(b[0], int(amount // step * step)))
    return out


def _order(pick: _Pick) -> tuple[int, bool, bool, int]:
    p = pick.pose
    return POSITIONS.index(p.position), p.type == "breathing", p.type != "active", p.difficulty


def _closing_breath(catalog: Mapping[str, Pose], profile: Profile, rng: random.Random) -> list[_Pick]:
    """The breathing pose that ends a pre-sleep session. Breath holds only when he has favoured one."""
    options = [
        _Pick(p, settings_weight, "Ends the session with slow breathing")
        for p in catalog.values()
        if p.type == "breathing" and p.id not in ruled_out(catalog, profile)
        for settings_weight in [2.0 if p.id in profile.favoured else 1.0]
        if "breath_hold" not in p.cautions or p.id in profile.favoured
    ]
    return rng.choices(options, weights=[o.weight for o in options]) if options else []


def generate(
    catalog: Mapping[str, Pose],
    profile: Profile,
    history: Sequence[HistoryDay],
    request: Request,
    settings: Settings = Settings(),
    seed: int = 0,
    now: Influences = Influences(),
) -> Routine:
    if request.mode not in MODES or request.context not in CONTEXTS:
        raise ValueError("unknown mode or context")
    kind = request.kind or default_kind(request.date, history, request.context == "standalone" and not request.before_lift, now.tight)
    if kind not in SESSION_KINDS:
        raise ValueError(f"unknown session kind {kind!r}")
    if kind == "targeted" and not request.regions:
        raise ValueError("a targeted session needs at least one region")
    pool = _pool(catalog, profile, history, request, kind, settings, now)
    if not pool:
        if kind == "targeted" and not any(
            set(request.regions) & set(p.primary + p.secondary) for p in catalog.values() if p.type != "breathing"
        ):
            raise ValueError(f"the catalogue has no stretch for: {', '.join(request.regions)}")
        raise ValueError("no pose is left for this session; check the profile")

    rng = random.Random(f"{request.date}|{kind}|{request.mode}|{seed}")
    target = _target_seconds(request, settings)
    best: list[_Pick] = []
    best_miss = float("inf")
    capped = kind in _MIXED
    for n in range(2 * _DRAWS if capped else _DRAWS):
        if n == _DRAWS:  # too few poses to keep every area to half: a full session comes first, unless something is pushing an area
            if best_miss <= _SHORT_BY_S or (best and (now.tight or now.sore or now.lean)):
                break
            capped = False
        closing = _closing_breath(catalog, profile, rng) if kind == "pre_sleep" else []
        count = rng.randint(*_COUNT[request.mode]) - len(closing)
        drawn = _draw(catalog, pool, count, rng, settings.pair_weight, mixed=capped)
        if capped and max(Counter(a for p in drawn for a in p.pose.primary).values(), default=0) > (len(drawn) + 1) // 2:
            continue
        picks = sorted(drawn, key=_order) + closing
        lengths = [[_length(p.pose, b) for b in _bounds(p, request, settings)] for p in picks]
        low, high = sum(x[0] for x in lengths), sum(x[2] for x in lengths)
        miss = max(low - target, target - high, 0)
        if closing and not (len(picks) > 1 and picks[-2].pose.position == "supine"):
            miss += 10_000  # only if nothing he can do is done lying down
        if miss < best_miss:
            best, best_miss = picks, miss
        if not miss:
            break

    steps: list[Step] = []
    for pick, amount in zip(best, _fit(best, target, request, settings)):
        steps += pose_steps(pick.pose, amount, pick.reason)
    planned = sum(s.est_seconds + s.transition_s for s in steps)
    if planned < target - _SHORT_BY_S:
        why = "holds stay at a minute before lifting" if request.before_lift else "few poses fit your settings"
        steps[0] = Step(**{**steps[0].__dict__, "reason": f"{steps[0].reason}. Shorter than asked: {why}"})
    return Routine(
        session_id_for(request.date, kind, request.mode, request.context, seed),
        request.date,
        kind,
        request.mode,
        request.context,
        tuple(steps),
    )
