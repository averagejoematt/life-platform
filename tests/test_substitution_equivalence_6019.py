"""#6019 — every live substitution passes THE equivalence rule (`library_integrity`, module doc 3): the same slot purpose,
function and stimulus, and no added joint stress (no joint two levels worse or raised to high), no added skill, impact or
ballistic load. An unavailable or excluded exercise with no equivalent drops and says so — never an unrelated fill.

Two choosers named a substitute without that rule:
  1. `selection_engine.fallbacks` — a slot's "If taken: X, then Y." line and the session fit's first replacement pool — took
     the slot's next eligible candidates. A slot's job spans patterns (the face-pull slot holds rear-delt rows AND reverse
     flies), so a reverse fly was told to swap to a row, and a skull crusher (elbow moderate) to a lying extension rated
     elbow HIGH.
  2. `live_session._replacement` — the session fit's served swap (equipment, pain, discomfort, joint, stacking) — and the
     vertical-pull last resort checked a joint only after a pain flag. An unavailable pulldown was served as a dumbbell
     pullover (an isolation lift), a discomfort-flagged deadlift as a hip-thrust machine (another pattern and target).

All fixtures are synthetic: the committed sample-week profiles and in-test library rows.
"""

from __future__ import annotations

import copy
import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "lambdas"), str(REPO / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import sample_weeks_5861 as sw  # noqa: E402
from training import (
    library_integrity as li,  # noqa: E402
    live_session as ls,  # noqa: E402
    live_week,  # noqa: E402
    routine_generator as rg,  # noqa: E402
    selection_engine as se,  # noqa: E402
    selection_live as sl,  # noqa: E402
    variant_rotation as vr,  # noqa: E402
)

LIBRARY = REPO / "config" / "exercise_library.json"


def _row(pattern: str, target: str = "triceps", job: str = "isolation", elbow: str = "moderate", category: str = "hypertrophy"):
    return {
        "pattern": pattern,
        "category": category,
        "job": job,
        "target": {"primary": target},
        "joint_stress": {"elbow": elbow, "shoulder": "low"},
    }


def _cand(mid: str) -> dict:
    return {"movement_id": mid, "catalog_key": mid, "title": mid, "tier": "A", "novel": False, "equipment": ["e_" + mid]}


SYNTH_LIB = {
    "movements": {
        "pick": _row("extension"),
        "elbow_high": _row("extension", elbow="high"),  # same job, elbow moderate -> high: breaks joint_stress
        "other_job": _row("press", job="compound"),  # a compound press for an isolation extension: function + stimulus
        "twin": _row("extension"),  # the one equivalent
    }
}


# ── 1. the selection's named fallbacks ───────────────────────────────────────
def test_fallbacks_name_only_the_picks_equivalents():
    ranked = [_cand(m) for m in ("pick", "elbow_high", "other_job", "twin")]
    got = [f["movement_id"] for f in se.fallbacks(ranked[0], ranked, novel_budget=1, lib=SYNTH_LIB)]
    assert got == ["twin"]
    # control: without the rule (no library) the slot's next candidates are named, the two offenders first
    assert [f["movement_id"] for f in se.fallbacks(ranked[0], ranked, novel_budget=1, lib=None)] == ["elbow_high", "other_job", "twin"]


def test_a_pick_with_no_equivalent_names_no_fallback():
    ranked = [_cand(m) for m in ("pick", "elbow_high", "other_job")]
    assert se.fallbacks(ranked[0], ranked, novel_budget=1, lib=SYNTH_LIB) == []


def test_the_rule_is_the_librarys_own_swap_clauses():
    assert li.substitution_problems(SYNTH_LIB, "pick", "twin") == []
    assert li.substitution_problems(SYNTH_LIB, "pick", "elbow_high") == ["joint_stress"]
    assert li.substitution_problems(SYNTH_LIB, "pick", "other_job") == ["function", "stimulus"]
    assert li.substitution_problems(SYNTH_LIB, "pick", "not_in_library") == ["function"]  # unjudged is unequal
    assert set(li.SWAP_CLAUSES) < set(li.FALLBACK_CLAUSES)
    # the build-time fallback check is the swap clauses plus the four that judge the fallback alone
    assert set(li.FALLBACK_CLAUSES) - set(li.SWAP_CLAUSES) == {"unavailable", "gated", "not_for_you_now", "unloggable"}


def _offenders(sel: dict, mv: dict, lib: dict) -> list[tuple]:
    out = []
    for s in sel["slots"]:
        a = (s.get("pick") or {}).get("movement_id")
        for f in s.get("fallbacks") or []:
            broken = li.substitution_problems(lib, str(a), str(f["movement_id"]))
            if broken:
                out.append((s["slot_id"], a, f["movement_id"], tuple(broken)))
    return out


def test_every_slot_fallback_in_every_synthetic_week_is_an_equivalent():
    """THE SET: every synthetic profile, a block's four rotation positions, shadow and live — every named fallback passes.
    Before #6019 this listed 29 distinct offenders (e.g. upper_heavy.cable_tricep_pushdown skull crusher -> lying extension,
    joint_stress; shoulders_arms.face_pull reverse fly -> rear-delt row, function + stimulus)."""
    catalog = rg._load_json("movement_catalog.json")["movements"]
    base = json.loads(LIBRARY.read_text())
    offenders: set[tuple] = set()
    checked = 0
    for name, prof in sorted(sw.load_profiles().items()):
        lib = sw.approved_library(base, prof)
        for week in (1, 4, 7, 10):
            pos = vr.position({"week": week, "block": 1})
            for live in (False, True):
                policy = (
                    sl.build_policy(lib, position=pos, rows=[], block_workouts=None, as_of=prof["as_of"], gate_eval=None) if live else None
                )
                sel = se.select_week(pos, copy.deepcopy(catalog), lib, None, rows=[], missing=[], policy=policy)
                checked += sum(len(s.get("fallbacks") or []) for s in sel["slots"])
                offenders |= {(name,) + o for o in _offenders(sel, lib["movements"], lib)}
    assert checked > 50, "the sweep must reach real fallbacks"
    assert not offenders, sorted(offenders)


# ── 2. the session fit's served swaps ────────────────────────────────────────
@pytest.fixture
def served_swaps(monkeypatch):
    """Every replacement the live session fit returns, as (from, to, chooser)."""
    got: list[tuple[str, str, str]] = []
    real_rep, real_vp = ls._replacement, live_week.vertical_pull_fallback

    def rep(e, *a, **k):
        new = real_rep(e, *a, **k)
        if new:
            got.append((str(e.get("movement_key")), new, "_replacement"))
        return new

    def vp(e, *a, **k):
        new = real_vp(e, *a, **k)
        if new:
            got.append((str(e.get("movement_key")), new, "vertical_pull_fallback"))
        return new

    monkeypatch.setattr(ls, "_replacement", rep)
    monkeypatch.setattr(live_week, "vertical_pull_fallback", vp)
    return got


def test_every_swap_a_synthetic_live_week_serves_is_an_equivalent(served_swaps):
    """THE SET for the served path: every synthetic profile's live week through the real drafting path. Before #6019 it
    served `lat_pulldown -> db_lat_pullovers` (stimulus: an isolation pullover for a compound pull, the equipment-limited
    profile) and `deadlift_barbell -> machine_hip_thrust` (purpose, function, stimulus, the high-fatigue profile)."""
    profiles = sw.load_profiles()
    weeks = {name: sw.generate_week(prof, "approved") for name, prof in sorted(profiles.items())}
    lib = json.loads(LIBRARY.read_text())
    catalog = rg._load_json("movement_catalog.json")["movements"]
    ctx = {"lib": lib, "catalog": catalog, "idx": se.key_index(lib, catalog)}
    assert served_swaps, "the synthetic weeks must exercise the swap path"
    bad = [(a, b, who, ls.swap_breaks(a, b, ctx)) for a, b, who in served_swaps if ls.swap_breaks(a, b, ctx)]
    assert not bad, bad
    # an exposure with no equivalent is skipped and says so (the equipment-limited profile's pulldown)
    fit = [ln for s in weeks["c_equipment_limited"]["sessions"] for ln in s.get("live_fit") or []]
    assert any(ln.startswith("skipped (live): Lat Pulldown") and "serves the same purpose" in ln for ln in fit), fit
    assert not any("DB Lat Pullovers" in ln and ln.startswith("swapped (live)") for ln in fit)


def test_the_replacement_skips_a_non_equivalent_and_takes_the_next(monkeypatch):
    """Unit: the pool's first servable member breaks the rule, the second passes — the second is served; with only the
    first, nothing is (the caller skips the exposure and says so)."""
    lib = {
        "movements": {
            "src": _row("extension"),
            "hot": _row("extension", elbow="high"),
            "ok": _row("extension"),
        }
    }
    catalog = {k: {"title": k, "skill_tier": 1, "hevy_type": "weight_reps"} for k in lib["movements"]}
    ctx = {"lib": lib, "catalog": catalog, "idx": {"to_lib": {k: k for k in catalog}, "to_cat": {k: k for k in catalog}}, "ceiling": 2}
    monkeypatch.setattr(ls, "_blocked", lambda k, c, anchor: None)
    monkeypatch.setattr(ls, "_servable", lambda k, c: None)
    monkeypatch.setattr("training.live_balance.library_fallbacks", lambda e, c: [])
    e = {"kind": "accessory", "movement_key": "src", "slot": "src"}
    monkeypatch.setattr(ls, "_slot_fallbacks", lambda e, r: ["hot", "ok"])
    assert ls._replacement(e, "equipment", ctx, {}, set()) == "ok"
    monkeypatch.setattr(ls, "_slot_fallbacks", lambda e, r: ["hot"])
    assert ls._replacement(e, "equipment", ctx, {}, set()) is None
