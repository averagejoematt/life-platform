"""mobility_catalog.py — the vendor-independent mobility pose catalogue: loader and schema check.

`config/mobility_catalog.json` is hand-owned, ships in the bundle, and is generic: the repo is public,
so what the owner can or cannot do lives in his private profile (`mobility_repo`), never here. The poses only his old
app had live there too, as rows of the same shape (`merged`).

An entry states three separate things, and none stands in for another: `verified`, its mechanics were checked;
`evidence`, how good the source behind it is; and, in the profile alone, whether he approved it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping

from common import repo_config

from training.mobility_routine import Step

CATALOG_BASENAME = "mobility_catalog.json"

REGIONS = (
    "neck", "shoulders", "chest", "upper_back", "lats", "wrists", "lower_back", "hips", "hip_flexors",
    "glutes", "adductors", "hamstrings", "quads", "calves_ankles", "breath",
)  # fmt: skip
POSITIONS = ("standing", "kneeling", "seated", "prone", "supine")  # also the order a session runs in
TYPES = ("static", "active", "breathing", "soft_tissue")
JOINTS = ("wrists", "knees", "neck", "lower_back", "shoulders", "ankles")  # what a position can load or bend hard
EVIDENCE = ("study", "professional", "practitioner", "none")
ORIGINS = ("common", "curated", "private")  # a pose he already did / an addition of ours / one only his old app had
AREAS = tuple(dict.fromkeys(REGIONS[:-1] + JOINTS + POSITIONS))  # what a limitation can name
PRIVATE_PREFIX = "own-"  # marks a private pose, so the timer page never asks a server for its name
_HOW_MAX, _CUE_MAX = 260, 80

_UPPER = frozenset({"neck", "shoulders", "chest", "upper_back", "lats", "wrists"})
_LOWER = frozenset({"hip_flexors", "glutes", "adductors", "hamstrings", "quads", "calves_ankles", "hips"})
KIND_REGIONS: dict[str, frozenset[str]] = {
    "full_body": frozenset(REGIONS) - {"breath"},
    "upper": _UPPER,
    "lower": _LOWER,
    "hips": frozenset({"hips", "hip_flexors", "glutes", "adductors"}),
    "back_spine": frozenset({"upper_back", "lower_back", "lats"}),
    "pre_sleep": frozenset(REGIONS),
}


@dataclass(frozen=True)
class Pose:
    id: str
    name: str
    aliases: tuple[str, ...]
    primary: tuple[str, ...]
    secondary: tuple[str, ...]
    type: str
    unilateral: bool
    position: str
    dose_kind: str
    default: int
    minimum: int
    maximum: int
    rep_seconds: int | None
    difficulty: int
    equipment: tuple[str, ...]
    easier: str | None
    pattern: str | None
    cautions: tuple[str, ...]
    source: str
    verified: bool
    hevy_template_id: str | None
    how: str = ""
    cues: tuple[str, ...] = ()
    modify: str = ""
    source_url: str | None = None
    evidence: str = "none"
    dose_note: str = ""  # what the source says about dose; guidance, never applied by itself
    strain: tuple[str, ...] = ()
    group: str | None = None  # alternatives for one job: one of a type per session, one shared no-repeat window
    versions: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)  # readings that differ; out until he picks one


def touches(pose: Pose, area: str) -> bool:
    """Does the pose stretch, load or take the position of `area`? Read widely: this decides what a limit keeps out."""
    named = {"calves_ankles", "ankles"} if area in ("ankles", "calves_ankles") else {area}
    return bool(named & {*pose.primary, *pose.secondary, *pose.strain, pose.position})


def choose_versions(catalog: Mapping[str, Pose], chosen: Mapping[str, str]) -> dict[str, Pose]:
    """The catalogue with every pose he has named a version of settled on it."""
    out = dict(catalog)
    for pose_id, version in chosen.items():
        pose = out.get(pose_id)
        if pose and version in pose.versions:
            told = pose.versions[version]
            out[pose_id] = replace(pose, how=str(told["how"]), cues=tuple(told["cues"]), versions={})
    return out


def fits(pose: Pose, kind: str) -> bool:
    """Does the pose belong in this session kind? A pre-sleep session stays gentle and off the feet."""
    if not set(pose.primary) & KIND_REGIONS[kind]:
        return False
    return kind != "pre_sleep" or (pose.position != "standing" and pose.difficulty < 3)


NEW_POSE_S = 10  # seconds to move into a new pose, and to change sides
SWITCH_S = 8


def pose_steps(pose: Pose, amount: int, reason: str = "") -> list[Step]:
    """One pose as steps: once for both sides together, or left then right. `amount` is per side."""
    reps = pose.dose_kind == "reps"
    est = amount * (pose.rep_seconds or 1) if reps else amount
    sides = ("left", "right") if pose.unilateral else ("both",)
    return [
        Step(pose.id, pose.name, side, None if reps else amount, amount if reps else None, est, SWITCH_S if i else NEW_POSE_S, reason)
        for i, side in enumerate(sides)
    ]


def _pose(row: Mapping[str, Any]) -> Pose:
    def many(key: str) -> tuple[str, ...]:
        return tuple(row.get(key) or ())

    pose = Pose(
        id=row["id"], name=row["name"], aliases=many("aliases"), primary=many("primary"), secondary=many("secondary"),
        type=row["type"], unilateral=bool(row["unilateral"]), position=row["position"], dose_kind=row.get("dose_kind", "seconds"),
        default=int(row["default"]), minimum=int(row["minimum"]), maximum=int(row["maximum"]),
        rep_seconds=int(row["rep_seconds"]) if row.get("rep_seconds") else None, difficulty=int(row["difficulty"]), equipment=many("equipment"), easier=row.get("easier"), pattern=row.get("pattern"),
        cautions=many("cautions"), source=row.get("source", "common"), verified=bool(row.get("verified", False)),
        hevy_template_id=row.get("hevy_template_id"), how=row.get("how") or "", cues=many("cues"), modify=row.get("modify") or "",
        source_url=row.get("source_url"), evidence=row.get("evidence", "none"), dose_note=row.get("dose_note") or "",
        strain=many("strain"), group=row.get("group"), versions=row.get("versions") or {},
    )  # fmt: skip
    problems = []
    if not pose.primary or not set(pose.primary + pose.secondary) <= set(REGIONS):
        problems.append("regions")
    if pose.position not in POSITIONS or pose.type not in TYPES or pose.source not in ORIGINS or pose.evidence not in EVIDENCE:
        problems.append("vocabulary")
    if not set(pose.strain) <= set(JOINTS):
        problems.append("strain")
    if (pose.source == "private") != pose.id.startswith(PRIVATE_PREFIX) or not re.fullmatch(r"[a-z0-9-]+", pose.id):
        problems.append("private marker")
    texts = [(pose.how, pose.cues), *((v.get("how"), v.get("cues")) for v in pose.versions.values())]
    if not all(how and len(how) <= _HOW_MAX and 1 <= len(cues or ()) <= 2 and max(map(len, cues)) <= _CUE_MAX for how, cues in texts):
        problems.append("description")
    if not all(v.get("label") for v in pose.versions.values()):
        problems.append("version label")
    if (pose.source_url is None) != (pose.evidence == "none"):
        problems.append("source")
    if not 0 < pose.minimum <= pose.default <= pose.maximum:
        problems.append("dose range")
    if pose.dose_kind not in ("seconds", "reps") or (pose.dose_kind == "reps") != (pose.rep_seconds is not None):
        problems.append("dose kind")
    if problems:
        raise ValueError(f"mobility pose {pose.id!r}: bad {', '.join(problems)}")
    return pose


def parse(doc: dict[str, Any]) -> dict[str, Pose]:
    try:
        poses = [_pose(row) for row in doc["poses"]]
    except (KeyError, TypeError) as e:
        raise ValueError(f"malformed mobility catalogue: {e}") from e
    catalog = {p.id: p for p in poses}
    if len(catalog) != len(poses):
        raise ValueError("duplicate mobility pose id")
    _check_links(catalog)
    return catalog


def _check_links(catalog: Mapping[str, Pose]) -> None:
    for pose in catalog.values():
        seen = {pose.id}
        link = pose.easier
        while link:
            if link not in catalog or link in seen:
                raise ValueError(f"mobility pose {pose.id!r}: bad easier link {link!r}")
            seen.add(link)
            link = catalog[link].easier


def merged(public: Mapping[str, Pose], rows: Iterable[Mapping[str, Any]]) -> dict[str, Pose]:
    """The public catalogue and his private poses as one. A private row can neither replace a public pose nor pass as one."""
    try:
        own = [_pose({**row, "source": "private"}) for row in rows]
    except (KeyError, TypeError, AttributeError) as e:
        raise ValueError(f"malformed private pose: {e}") from e
    names = {p.name.lower() for p in public.values()} | {p.name.lower() for p in own}
    if len({p.id for p in own}) != len(own) or len(names) != len(public) + len(own):
        raise ValueError("two poses share an id or a name")
    catalog = {**public, **{p.id: p for p in own}}
    _check_links(catalog)
    return catalog


def _document() -> dict[str, Any]:
    with open(repo_config.config_path(CATALOG_BASENAME), encoding="utf-8") as fh:
        doc: dict[str, Any] = json.load(fh)
    return doc


def load_catalog() -> dict[str, Pose]:
    return parse(_document())


def catalog_version() -> str:
    return str(_document()["version"])
