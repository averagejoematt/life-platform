"""mobility_catalog.py — the vendor-independent mobility pose catalogue: loader and schema check.

`config/mobility_catalog.json` is hand-owned, ships in the bundle, and is generic: the repo is public,
so what the owner can or cannot do lives in his private profile (`mobility_repo`), never here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from common import repo_config

from training.mobility_routine import Step

CATALOG_BASENAME = "mobility_catalog.json"

REGIONS = (
    "neck", "shoulders", "chest", "upper_back", "lats", "wrists", "lower_back", "hips", "hip_flexors",
    "glutes", "adductors", "hamstrings", "quads", "calves_ankles", "breath",
)  # fmt: skip
POSITIONS = ("standing", "kneeling", "seated", "prone", "supine")  # also the order a session runs in
TYPES = ("static", "active", "breathing", "soft_tissue")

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


def _pose(row: dict[str, Any]) -> Pose:
    def many(key: str) -> tuple[str, ...]:
        return tuple(row.get(key) or ())

    pose = Pose(
        id=row["id"], name=row["name"], aliases=many("aliases"), primary=many("primary"), secondary=many("secondary"),
        type=row["type"], unilateral=bool(row["unilateral"]), position=row["position"], dose_kind=row.get("dose_kind", "seconds"),
        default=row["default"], minimum=row["minimum"], maximum=row["maximum"], rep_seconds=row.get("rep_seconds"),
        difficulty=row["difficulty"], equipment=many("equipment"), easier=row.get("easier"), pattern=row.get("pattern"),
        cautions=many("cautions"), source=row.get("source", "common"), verified=bool(row.get("verified", False)),
        hevy_template_id=row.get("hevy_template_id"),
    )  # fmt: skip
    problems = []
    if not pose.primary or not set(pose.primary + pose.secondary) <= set(REGIONS):
        problems.append("regions")
    if pose.position not in POSITIONS or pose.type not in TYPES or pose.source not in ("common", "curated"):
        problems.append("vocabulary")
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
    for pose in poses:
        seen = {pose.id}
        link = pose.easier
        while link:
            if link not in catalog or link in seen:
                raise ValueError(f"mobility pose {pose.id!r}: bad easier link {link!r}")
            seen.add(link)
            link = catalog[link].easier
    return catalog


def _document() -> dict[str, Any]:
    with open(repo_config.config_path(CATALOG_BASENAME), encoding="utf-8") as fh:
        doc: dict[str, Any] = json.load(fh)
    return doc


def load_catalog() -> dict[str, Pose]:
    return parse(_document())


def catalog_version() -> str:
    return str(_document()["version"])
