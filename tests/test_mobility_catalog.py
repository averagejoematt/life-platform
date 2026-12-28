"""The mobility catalogue: generic, complete enough to programme from, and free of anything personal."""

import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))

from training import mobility_catalog as mc  # noqa: E402
from training.mobility_routine import SESSION_KINDS  # noqa: E402

CATALOG = mc.load_catalog()


def test_ids_are_unique_kebab_case():
    assert len(CATALOG) >= 40
    assert all(re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", i) and CATALOG[i].id == i for i in CATALOG)


def test_easier_links_resolve_and_never_loop():
    for pose in CATALOG.values():
        seen = {pose.id}
        while pose.easier:
            assert pose.easier in CATALOG and pose.easier not in seen
            pose = CATALOG[pose.easier]
            seen.add(pose.id)


def test_researched_regressions_are_encoded():
    links = {"saddle": "half-saddle", "pigeon": "figure-4-pigeon", "dolphin": "puppy-dog"}
    assert {k: CATALOG[k].easier for k in links} == links
    assert CATALOG["half-front-split"].easier == "half-split"


def test_vocabularies_and_doses():
    for p in CATALOG.values():
        assert p.primary and set(p.primary + p.secondary) <= set(mc.REGIONS)
        assert p.position in mc.POSITIONS and p.type in mc.TYPES and p.difficulty in (1, 2, 3)
        assert 0 < p.minimum <= p.default <= p.maximum
        assert (p.dose_kind == "reps") == (p.rep_seconds is not None)


@pytest.mark.parametrize("kind", [k for k in SESSION_KINDS if k != "targeted"])
def test_every_session_kind_has_enough_poses(kind):
    eligible = [p for p in CATALOG.values() if p.type != "breathing" and mc.fits(p, kind)]
    assert len(eligible) >= 8


def test_enough_breathing_to_close_a_sleep_session():
    assert sum(p.type == "breathing" for p in CATALOG.values()) >= 3


def test_the_public_file_holds_nothing_personal():
    text = open(os.path.join(ROOT, "config", mc.CATALOG_BASENAME), encoding="utf-8").read().lower()
    for word in ("exclude", "cannot", "limitation", "matthew", "pain", "sessions"):
        assert word not in text, word


def test_a_broken_catalogue_is_refused():
    row = {
        "id": "x", "name": "X", "primary": ["hips"], "type": "static", "unilateral": False,
        "position": "seated", "default": 60, "minimum": 30, "maximum": 90, "difficulty": 1,
    }  # fmt: skip
    assert mc.parse({"version": "0", "poses": [row]})["x"].dose_kind == "seconds"
    for bad in ({"easier": "nope"}, {"primary": ["elbow"]}, {"default": 10}, {"position": "flying"}, {"dose_kind": "reps"}):
        with pytest.raises(ValueError):
            mc.parse({"version": "0", "poses": [{**row, **bad}]})
