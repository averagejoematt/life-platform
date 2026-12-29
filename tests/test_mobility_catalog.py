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
    text = re.sub(r"https://[^\"]+", "", text)  # a hospital leaflet's own file name is not about him
    for word in ("exclude", "cannot", "limitation", "matthew", "pain", "sessions"):
        assert word not in text, word


def test_a_broken_catalogue_is_refused():
    row = {
        "id": "x", "name": "X", "primary": ["hips"], "type": "static", "unilateral": False,
        "position": "seated", "default": 60, "minimum": 30, "maximum": 90, "difficulty": 1,
        "how": "Sit.", "cues": ["Sit tall"], "source_url": "https://example.com", "evidence": "practitioner",
    }  # fmt: skip
    assert mc.parse({"version": "0", "poses": [row]})["x"].dose_kind == "seconds"
    for bad in ({"easier": "nope"}, {"primary": ["elbow"]}, {"default": 10}, {"position": "flying"}, {"dose_kind": "reps"},
                {"how": ""}, {"cues": []}, {"cues": ["x" * 81]}, {"strain": ["elbow"]}, {"evidence": "none"}, {"source": "private"}):  # fmt: skip
        with pytest.raises(ValueError):
            mc.parse({"version": "0", "poses": [{**row, **bad}]})


def test_every_exercise_says_how_and_where_that_came_from():
    assert len(CATALOG) == 59
    for p in CATALOG.values():
        assert p.how and p.cues and p.modify and p.source_url.startswith("https://") and p.evidence != "none", p.id
        assert "pliability" not in f"{p.how}{p.cues}{p.modify}{p.source_url}{p.dose_note}".lower(), p.id
    assert sum(p.source == "curated" for p in CATALOG.values()) == 15


def test_descriptions_are_not_repeated_between_exercises():
    texts = [p.how for p in CATALOG.values()]
    assert len(set(texts)) == len(texts)


OWN = {
    "id": "own-made-up", "name": "Made Up", "primary": ["quads"], "type": "static", "unilateral": True, "position": "kneeling",
    "default": 120, "minimum": 60, "maximum": 180, "difficulty": 2, "easier": "half-saddle", "how": "Kneel.", "cues": ["Sit tall"],
}  # fmt: skip


def test_a_private_pose_joins_the_catalogue_but_never_replaces_part_of_it():
    both = mc.merged(CATALOG, [OWN])
    assert len(both) == len(CATALOG) + 1 and both["own-made-up"].source == "private"
    for bad in ({"id": "pigeon"}, {"id": "made-up"}, {"name": "Pigeon"}, {"easier": "nope"}, {"primary": ["elbow"]}, {"how": ""}):
        with pytest.raises(ValueError):
            mc.merged(CATALOG, [{**OWN, **bad}])
    with pytest.raises(ValueError):
        mc.merged(CATALOG, [OWN, OWN])


def test_the_repository_holds_no_private_pose():
    import subprocess

    tracked = subprocess.run(["git", "grep", "-lE", '"id": "own-'], cwd=ROOT, capture_output=True, text=True).stdout.split()
    assert set(tracked) <= {"tests/test_mobility_catalog.py", "tests/test_tools_mobility.py", "tests/test_mobility_generator.py"}
