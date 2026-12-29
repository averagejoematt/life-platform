"""mobility_inputs.py — what leans a stretching session for a while: how he feels, his lifting, his walking and cycling.

Pure: rows in, small facts out; `mcp/tools_mobility.py` does the reading. Every number here is a programming rule of thumb in
`Settings`, not a measurement. Lifting credit in particular is never stretching he did: it is worked out for one plan, told
apart from his minutes, and stored nowhere.

How he feels (`feels` in the profile, one entry per area):
  tight     that area counts for more, less each day, gone after a week
  sore      the same, gentler: easy poses only, no hold beyond its usual length
  pain      every pose that targets or loads the area is out until he says it has settled. It never fades
  settled   what he said last; an older workout note cannot bring it back
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping, Sequence

from common.pacific_time import parse_day_key, shift_day_key

from training import muscle_volume
from training.mobility_catalog import AREAS, POSITIONS, REGIONS, Pose
from training.mobility_generator import Influences, Profile, Settings

FEELS = ("tight", "sore", "pain", "settled")
FELT = ("too_hard", "helped", "uncomfortable", "pain")  # about one pose of one session
FEEL_AREAS = tuple(a for a in AREAS if a not in POSITIONS)
NOTE_DAYS = 7  # how far back a workout note can make an area tight or sore; pain uses the lifting engine's own window

_MUSCLES: dict[str, tuple[str, ...]] = {  # the lifting record's muscle -> our areas
    "Chest": ("chest",),
    "Back": ("lats", "upper_back"),
    "Shoulders": ("shoulders",),
    "Quads": ("quads",),
    "Hamstrings": ("hamstrings",),
    "Glutes": ("glutes",),
    "Calves": ("calves_ankles",),
}
_SITES = tuple(
    (re.compile(rx), area)
    for rx, area in (
        (r"\b(?:lower|low)[ -]back\b|\blumbar\b", "lower_back"),
        (r"\b(?:upper|mid)[ -]back\b|\brhomboids?\b|\btraps?\b(?! ?-?bar)", "upper_back"),
        (r"\blats?\b(?! ?-?pull)", "lats"),
        (r"\bhip[ -]?flexors?\b", "hip_flexors"),
        (r"\bhips?\b(?![ -]?(?:flexor|thrust|hinge|abduct|adduct))", "hips"),
        (r"\bglutes?\b(?! ?-?bridge)", "glutes"),
        (r"\bgroin\b|\badductors?\b", "adductors"),
        (r"\bhamstrings?\b|\bhammies\b", "hamstrings"),
        (r"\bquads?\b", "quads"),
        (r"\bcalf\b(?! raise)|\bcalves\b|\bachilles\b|\bshins?\b", "calves_ankles"),
        (r"\bankles?\b", "ankles"),
        (r"\bknees?\b(?! raise)", "knees"),
        (r"\bwrists?\b", "wrists"),
        (r"\bneck\b", "neck"),
        (r"\bshoulders?\b(?! press)|\brotator cuff\b", "shoulders"),
        (r"\bchest\b(?! press)|\bpecs?\b(?! deck)", "chest"),
    )
)
_TIGHT = re.compile(r"\b(?:tight|tightness|stiff|stiffness)\b")
_SORE = re.compile(r"\b(?:sore|soreness)\b")
# "keep the lats tight" is a lifting cue; "not sore" and "hips tight but loosened up" ask for nothing
_NOT_A_COMPLAINT = re.compile(
    r"\b(?:no|not|isn't|wasn't|never|without|keep|keeps|kept|keeping|stay|stays|stayed|staying|brace[ds]?|bracing|squeeze[ds]?|core|grip|form|setup)\b"
    r"|\b(?:gone|settled|resolved|eased|loosened|went away)\b"
)


@dataclass(frozen=True)
class Feelings:
    """How he feels on one day. `new_pain` came from workout notes and is not in his profile yet."""

    feels: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    new_pain: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    unplaced: tuple[str, ...] = ()  # pain on a lift whose note names no area we know


def sites(text: str) -> list[str]:
    return [area for rx, area in _SITES if rx.search(text.lower())]


def _clauses(text: str) -> list[str]:
    return [c for c in re.split(r"[.;,\n]|\bbut\b", text.lower()) if c.strip()]


def _ago(day: str, since: str) -> int:
    a, b = parse_day_key(day), parse_day_key(since)
    return (a - b).days if a and b else 0


def said(value: Any, day: str) -> dict[str, Any]:
    """One `feels` value in his profile: 'tight', 'less tight', 'sore', 'less sore', 'settled', 'pain' or 'pain: his words'."""
    kind, _, words = str(value or "").partition(":")
    kind = kind.strip().lower()
    less = kind.startswith("less ")
    kind = kind.removeprefix("less ")
    if kind not in FEELS or (less and kind not in ("tight", "sore")):
        raise ValueError(f"unknown feeling {value!r}; use tight, less tight, sore, less sore, pain or settled; nothing was changed")
    return {"kind": kind, "since": day, "less": less, "words": words.strip(), "from": "him"}


def area_of(asked: Any, feeling: Mapping[str, Any]) -> str:
    area = str(asked).strip().lower().replace(" ", "_")
    if area not in FEEL_AREAS:
        raise ValueError(f"unknown area {asked!r}; use one of {', '.join(FEEL_AREAS)}; nothing was changed")
    if feeling["kind"] == "tight" and _region(area) not in REGIONS:
        raise ValueError(
            f"no stretch is mainly for the {area}; name the muscles around it (quads, hamstrings, calves_ankles); nothing was changed"
        )
    return area


def _region(area: str) -> str:
    return "calves_ankles" if area == "ankles" else area


def feelings(profile: Profile, day: str, workouts: Iterable[Mapping[str, Any]], open_pain: Mapping[str, Mapping[str, Any]]) -> Feelings:
    """His own entries, with what his workout notes add. `open_pain` is the lifting engine's list of pain notes still open.
    His latest word wins: a note older than what he said about that area adds nothing."""
    out = {area: dict(entry) for area, entry in profile.feels.items()}
    new_pain: dict[str, dict[str, Any]] = {}
    unplaced: list[str] = []

    def newer(area: str, since: str) -> bool:
        held = profile.feels.get(area)
        return held is None or str(held["since"]) < since

    for w in workouts:
        date = str(w.get("date") or "")[:10]
        if not shift_day_key(day, -NOTE_DAYS) < date <= day:
            continue
        for ex in w.get("exercises") or []:
            for clause in _clauses(str(ex.get("notes") or "")):
                kind = "sore" if _SORE.search(clause) else "tight" if _TIGHT.search(clause) else None
                if not kind or _NOT_A_COMPLAINT.search(clause):
                    continue
                for area in sites(clause):
                    # a tight chest during exercise is not a stretching request, and a joint has no stretch of its own
                    if area == "chest" or _region(area) not in REGIONS or not newer(area, date):
                        continue
                    if out.get(area, {}).get("kind") != "pain" and str(out.get(area, {}).get("since", "")) <= date:
                        out[area] = {"kind": kind, "since": date, "less": False, "words": "", "from": "a workout note"}
    for row in open_pain.values():
        since, text = str(row.get("date") or "")[:10], str(row.get("text") or "")
        hurts = [c for c in _clauses(text) if re.search(r"pain|hurt|sharp|ache|aching|strain|\d ?/ ?10|numb|tingl|pull", c)]
        where = sites(" . ".join(hurts)) or sites(text)
        if not where:
            unplaced.append(since)
        for area in where:
            if newer(area, since) and out.get(area, {}).get("kind") != "pain":
                out[area] = new_pain[area] = {"kind": "pain", "since": since, "less": False, "words": "", "from": "a workout note"}
    return Feelings(out, new_pain, tuple(sorted(unplaced)))


def _fade(entry: Mapping[str, Any], day: str, settings: Settings) -> float:
    """1 on the day he said it, down in even steps to 0; half of that once he says it is less."""
    left = 1 - max(0, _ago(day, str(entry["since"]))) / settings.fade_days
    return max(0.0, left) * (0.5 if entry.get("less") else 1.0)


def pain_areas(feels: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
    return {area: "pain" for area, entry in feels.items() if entry["kind"] == "pain"}


def held_out(profile: Profile, feels: Mapping[str, Mapping[str, Any]] | None = None) -> Profile:
    """The profile the rules see: pain is a limitation, and so beats every mark and every priority as the others do."""
    return replace(profile, avoid={**pain_areas(profile.feels if feels is None else feels), **profile.avoid})


def strength_credit(workouts: Sequence[Mapping[str, Any]], day: str, settings: Settings) -> dict[str, float]:
    """Minutes of credit per area for the working sets of the 7 days before `day`. A rule of thumb: full-range lifting keeps
    some of an area's range, so an untrained area is stretched first. A hard workout never adds stretching."""
    if not settings.strength_sets_per_minute or not settings.strength_cap_min:
        return {}
    muscles = muscle_volume.working_sets_by_muscle([dict(w) for w in workouts], shift_day_key(day, -7), shift_day_key(day, -1))["muscles"]
    out: dict[str, float] = {}
    for muscle, areas in _MUSCLES.items():
        minutes = float((muscles.get(muscle) or {}).get("total_sets") or 0) / settings.strength_sets_per_minute
        for area in areas if minutes else ():
            out[area] = round(min(minutes, settings.strength_cap_min), 1)
    return out


def cardio_lean(block: Mapping[str, Any] | None, settings: Settings) -> tuple[dict[str, str], str]:
    """(area -> why, one line for the session). Walking and cycling count only when the last two days were well above his own
    usual two days, taken from the rest of the same fortnight, so ordinary walking leans nothing."""
    if not block or block.get("state") != "read" or block.get("totals_are_floor"):
        return {}, "Walking and cycling were left out: the record is not complete"
    end, totals = str(block["window"]["end"]), block["totals"]
    two_days = [r for r in block["rows"] if shift_day_key(end, -1) <= r["date"] <= end]
    walked = sum(float(r["moving_min"]) for r in two_days if r["weight_bearing"])
    cycled = sum(float(r["moving_min"]) for r in two_days if not r["weight_bearing"])
    recent = walked + cycled
    usual = max(0.0, (float(totals["trailing_7d"]["hours"]) + float(totals["prior_7d"]["hours"])) * 60 - recent) / 12 * 2
    line = f"Walking and cycling, last two days: {round(recent)} min; usual for two days: {round(usual)} min"
    if recent < usual * settings.cardio_over or recent - usual < settings.cardio_over_min:
        return {}, f"{line}. Nothing added"
    out: dict[str, str] = {}
    if cycled >= settings.cardio_over_min:
        out |= dict.fromkeys(("quads", "hip_flexors"), "more cycling than usual")
    if walked >= settings.cardio_over_min:
        out |= dict.fromkeys(("calves_ankles", "hip_flexors"), "more walking than usual")
    return out, f"{line}. Leaning a little towards {', '.join(sorted(out)).replace('_', ' ')}" if out else f"{line}. Nothing added"


def influences(feels: Mapping[str, Mapping[str, Any]], day: str, credit: Mapping[str, float], lean: Mapping[str, str], settings: Settings) -> Influences:  # fmt: skip
    faded = {k: {_region(a): _fade(e, day, settings) for a, e in feels.items() if e["kind"] == k} for k in ("tight", "sore")}
    live = {k: {a: f for a, f in v.items() if f > 0} for k, v in faded.items()}
    return Influences(credit=dict(credit), lean=dict(lean), tight=live["tight"], sore=live["sore"])


def due_a_question(feels: Mapping[str, Mapping[str, Any]], day: str, settings: Settings) -> list[str]:
    """Pain he has not mentioned for a week, asked about once."""
    return sorted(
        a for a, e in feels.items() if e["kind"] == "pain" and not e.get("asked") and _ago(day, str(e["since"])) >= settings.fade_days
    )


def why(
    feels: Mapping[str, Mapping[str, Any]], day: str, minutes: Mapping[str, float], credit: Mapping[str, float], cardio: str, settings: Settings
) -> list[str]:  # fmt: skip
    """What shaped the session, for the chat only."""
    out = []
    for area, e in sorted(feels.items()):
        name, ago = area.replace("_", " ").capitalize(), _ago(day, str(e["since"]))
        when = "today" if ago <= 0 else f"{ago} day{'' if ago == 1 else 's'} ago"
        if e["kind"] == "pain":
            out.append(f"{name}: held out, pain from {e['from']} {when}; stays out until he says it has settled")
        elif e["kind"] in ("tight", "sore") and _fade(e, day, settings) > 0:
            gentle = "; easy poses only" if e["kind"] == "sore" else ""
            out.append(
                f"{name}: {'less ' if e.get('less') else ''}{e['kind']}, from {e['from']} {when}, {settings.fade_days - max(0, ago)} days left{gentle}"
            )
    done = ", ".join(f"{a.replace('_', ' ')} {m:g}" for a, m in sorted(minutes.items(), key=lambda x: -x[1]) if m)
    out.append(f"Stretching done in the last 7 days, minutes: {done}" if done else "No stretching logged in the last 7 days")
    if credit:
        lifted = ", ".join(f"{a.replace('_', ' ')} {m:g}" for a, m in sorted(credit.items(), key=lambda x: -x[1]))
        out.append(f"Lifting, counted as a little credit when choosing (a planning rule, not stretching he did), minutes: {lifted}")
    out.append(cardio)
    return out


def suggestions(rows: Sequence[Mapping[str, Any]], profile: Profile, catalog: Mapping[str, Pose]) -> dict[str, str]:
    """{pose id: the mark to offer him}. Only his yes changes a mark: two in a row are needed, and one he has marked is left."""
    heard: dict[str, list[str]] = {}
    for row in rows:  # oldest first
        for pose_id, felt in dict.fromkeys((s["pose_id"], s.get("felt")) for s in row["steps"]):  # steps-truth: poses
            if felt:
                heard.setdefault(pose_id, []).append(felt)
    out = {}
    for pose_id, felt in heard.items():
        last = felt[-2:]
        if pose_id not in catalog or len(last) < 2 or pose_id in profile.excluded | profile.cannot_yet | profile.disliked:
            continue
        if set(last) <= {"too_hard", "uncomfortable"}:
            out[pose_id] = "cannot_yet" if "too_hard" in last else "dislike"
        elif set(last) == {"helped"} and pose_id not in profile.favoured:
            out[pose_id] = "like"
    return out
