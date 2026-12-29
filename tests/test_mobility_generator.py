"""The rule-based mobility generator: every rule in the design's §6.2, one test each."""

import os
import sys
from dataclasses import replace
from datetime import date, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lambdas"))

from training.mobility_catalog import AREAS, POSITIONS, choose_versions, fits, load_catalog, touches  # noqa: E402
from training.mobility_generator import HistoryDay, Profile, Request, Settings, default_kind, generate, ruled_out  # noqa: E402
from training.mobility_routine import SESSION_KINDS  # noqa: E402

CAT = load_catalog()
KINDS = [k for k in SESSION_KINDS if k != "targeted"]
DAY = "2026-12-30"  # a Wednesday
EMPTY = Profile()


def gen(kind="full_body", mode="standard", seed=0, profile=EMPTY, history=(), context="standalone", settings=Settings(), **kw):
    return generate(CAT, profile, history, Request(DAY, kind, mode, context, **kw), settings, seed)


def poses(r):
    return list(dict.fromkeys(s.pose_id for s in r.steps))


def held(r):
    return sum(s.est_seconds for s in r.steps)


@pytest.mark.parametrize("mode,low,high,count", [("express", 540, 660, (2, 3)), ("standard", 1200, 1500, (4, 5)), ("extended", 1800, 2400, (6, 7))])  # fmt: skip
def test_length_and_pose_count_by_mode(mode, low, high, count):
    for kind in KINDS:
        for seed in range(25):
            r = gen(kind, mode, seed)
            assert low <= r.planned_seconds() <= high, (kind, seed, r.planned_seconds())
            assert count[0] <= len(poses(r)) <= count[1], (kind, seed, poses(r))


def test_in_lift_defaults_to_ten_minutes_and_stops_at_fifteen():
    def in_lift(**kw):
        return gen("lower", "in_lift", context="in_lift", **kw).planned_seconds()

    assert 540 <= in_lift() <= 600
    assert 840 <= in_lift(minutes=15) <= 900
    assert in_lift(minutes=20) <= 900


def test_every_dose_stays_inside_its_pose_range():
    for seed in range(40):
        for s in gen("full_body", "extended", seed).steps:
            assert CAT[s.pose_id].minimum <= (s.seconds or s.reps) <= CAT[s.pose_id].maximum


def test_same_inputs_same_routine_and_seeds_vary_it():
    assert gen(seed=4) == gen(seed=4)
    assert len({tuple(poses(gen(seed=i))) for i in range(20)}) > 10


def test_no_two_poses_do_the_same_job():
    for seed in range(60):
        jobs = [(CAT[p].primary, CAT[p].position) for p in poses(gen("hips", "standard", seed))]
        assert len(jobs) == len(set(jobs))


def test_excluded_poses_never_appear_even_when_half_the_catalogue_is_out():
    profile = Profile(excluded=frozenset(list(CAT)[::2]))
    for kind in KINDS:
        for mode in ("express", "standard", "extended"):
            for seed in range(15):
                assert not set(poses(gen(kind, mode, seed, profile))) & profile.excluded


def test_too_few_poses_gives_a_shorter_session_that_says_so():
    keep = {"figure-4-pigeon", "bound-angle"}
    r = gen("hips", "extended", profile=Profile(excluded=frozenset(set(CAT) - keep)))
    assert set(poses(r)) <= keep and "shorter" in r.steps[0].reason.lower()
    with pytest.raises(ValueError):
        gen("hips", profile=Profile(excluded=frozenset(CAT)))


def test_a_pose_he_cannot_do_yet_becomes_its_easier_version():
    profile = Profile(cannot_yet=frozenset({"pigeon", "double-pigeon"}), favoured=frozenset({"pigeon"}))
    seen = [s for seed in range(60) for s in gen("hips", "standard", seed, profile).steps]
    assert not {"pigeon", "double-pigeon"} & {s.pose_id for s in seen}
    assert any(s.pose_id == "figure-4-pigeon" and "easier version of Pigeon" in s.reason for s in seen)


def test_order_runs_by_position_with_sides_adjacent():
    for seed in range(30):
        r = gen("full_body", "extended", seed)
        order = [POSITIONS.index(CAT[p].position) for p in poses(r)]
        assert order == sorted(order)
        for a, b in zip(r.steps, r.steps[1:]):
            if a.side == "left":
                assert (b.pose_id, b.side) == (a.pose_id, "right")


def test_pre_sleep_ends_lying_down_then_breathing():
    for seed in range(20):
        ids = poses(gen("pre_sleep", "standard", seed))
        assert CAT[ids[-1]].type == "breathing" and CAT[ids[-2]].position == "supine"
        assert all(fits(CAT[i], "pre_sleep") for i in ids)


def test_breath_holds_only_when_he_asked_for_them():
    ids = {i for seed in range(60) for i in poses(gen("pre_sleep", "standard", seed))}
    assert "box-breathing" not in ids
    liked = Profile(favoured=frozenset({"box-breathing"}))
    assert "box-breathing" in {i for seed in range(60) for i in poses(gen("pre_sleep", "standard", seed, liked))}


def test_no_long_holds_before_a_lift():
    for seed in range(20):
        assert all(s.est_seconds <= 60 or s.reps for s in gen("lower", "express", seed, before_lift=True).steps)


def _share(pose_id, **kw):
    return sum(pose_id in poses(gen("hips", "standard", seed, **kw)) for seed in range(300))


def test_recent_poses_are_less_likely_but_not_banned():
    yesterday = [HistoryDay("2026-12-29", ("frog",), "hips")]
    fresh, recent = _share("frog"), _share("frog", history=yesterday)
    assert 0 < recent < fresh * 0.75
    assert _share("frog", history=yesterday, settings=Settings(no_repeat_days=0, coverage=False)) == _share(
        "frog", settings=Settings(coverage=False)
    )


def test_neglected_regions_are_favoured():
    history = [
        HistoryDay((date(2026, 12, 30) - timedelta(days=d)).isoformat(), ("bound-angle", "frog", "happy-baby"), "hips")
        for d in range(4, 12)
    ]
    glutes = lambda h: sum(
        "glutes" in CAT[s.pose_id].primary for i in range(200) for s in gen("hips", "standard", i, history=h).steps
    )  # noqa: E731
    assert glutes(history) > glutes(())


def test_likes_and_dislikes_move_the_odds():
    base = _share("frog")
    assert (
        _share("frog", profile=Profile(favoured=frozenset({"frog"}))) > base > _share("frog", profile=Profile(disliked=frozenset({"frog"})))
    )


def test_targeted_uses_only_the_regions_asked_for():
    r = generate(CAT, EMPTY, (), Request(DAY, "targeted", "express", "standalone", regions=("quads",)), Settings(), 0)
    assert all("quads" in CAT[p].primary for p in poses(r))
    with pytest.raises(ValueError):
        generate(CAT, EMPTY, (), Request(DAY, "targeted", "express", "standalone"), Settings(), 0)


def test_every_step_says_why():
    assert all(s.reason for kind in KINDS for s in gen(kind).steps)


def test_rotation_is_sleep_on_sunday_and_least_recent_otherwise():
    assert default_kind("2027-01-03", ()) == "pre_sleep"
    history = [HistoryDay(f"2026-12-{29 - i}", ("frog",), k) for i, k in enumerate(["full_body", "upper", "lower", "back_spine"])]
    assert default_kind(DAY, history) == "hips"
    assert default_kind(DAY, [*history, HistoryDay("2026-12-20", ("frog",), "hips")]) == "hips"
    assert gen(None, history=history).kind == "hips"


def test_two_versions_of_one_stretch_never_share_a_session():
    """Saddle and Half Saddle, on the real catalogue: linked by `easier`, so the same stretch twice."""
    from training.mobility_catalog import load_catalog

    real = load_catalog()

    def simplest(pose_id):
        while real[pose_id].easier:
            pose_id = real[pose_id].easier
        return pose_id

    for seed in range(40):
        r = generate(real, Profile(), [], Request("2026-12-30", "hips", "extended", "standalone"), Settings(), seed)
        families = [simplest(i) for i in dict.fromkeys(s.pose_id for s in r.steps)]
        assert len(families) == len(set(families)), families


def test_a_reason_names_what_the_pose_is_for_when_there_is_no_history():
    from training.mobility_catalog import load_catalog

    real = load_catalog()
    r = generate(real, Profile(), [], Request("2026-12-30", "hips", "standard", "standalone"), Settings(), 1)
    for s in r.steps:
        assert real[s.pose_id].primary[0].replace("_", " ") in s.reason


# Every published pose is verified, so the rule is proved on two whose flag is taken away.
UNVERIFIED = {"low-dragon", "saddle"}
CAT = {i: replace(p, verified=p.verified and i not in UNVERIFIED) for i, p in CAT.items()}


def served(profile=EMPTY, kinds=("lower", "hips", "upper"), seeds=60, **kw):
    return {i for k in kinds for seed in range(seeds) for i in poses(gen(k, "standard", seed, profile, **kw))}


def test_a_pose_with_inferred_mechanics_waits_until_he_confirms_it():
    """Owner, 2026-12-28: inferred metadata is not verified, and an uncertain pose stays out until clarified."""
    assert UNVERIFIED and not served() & UNVERIFIED
    assert not served(Profile(disliked=frozenset(UNVERIFIED))) & UNVERIFIED  # an opinion is not a confirmation
    assert "low-dragon" in served(Profile(confirmed=frozenset({"low-dragon"})))
    assert "low-dragon" in served(Profile(favoured=frozenset({"low-dragon"})))


def test_an_uncertain_pose_stays_out_even_when_the_catalogue_is_sure():
    assert "pigeon" in served()
    assert "pigeon" not in served(Profile(uncertain=frozenset({"pigeon"}), favoured=frozenset({"pigeon"})))


@pytest.mark.parametrize("mark", ["cannot_yet", "excluded"])
@pytest.mark.parametrize("pose,harder", [("dragon", {"low-dragon"}), ("half-saddle", {"saddle"}), ("half-split", {"half-front-split"})])  # fmt: skip
def test_ruling_a_pose_out_rules_out_its_harder_versions(mark, pose, harder):
    everything = frozenset(CAT)
    others = everything - harder - {pose}
    assert served(Profile(confirmed=others)) & harder == harder - UNVERIFIED
    assert not served(Profile(confirmed=others, **{mark: frozenset({pose})})) & (harder | {pose})


def test_his_word_on_the_harder_pose_itself_wins():
    assert "half-front-split" in served(Profile(excluded=frozenset({"half-split"}), confirmed=frozenset({"half-front-split"})))


def test_every_session_fills_from_the_verified_poses_alone():
    for kind in KINDS:
        assert "Shorter" not in gen(kind, "extended").steps[0].reason


def test_sunday_is_a_wind_down_only_on_its_own():
    sunday = "2027-01-03"
    assert generate(CAT, EMPTY, (), Request(sunday, None, "standard", "standalone")).kind == "pre_sleep"
    assert generate(CAT, EMPTY, (), Request(sunday, None, "in_lift", "in_lift")).kind != "pre_sleep"
    assert generate(CAT, EMPTY, (), Request(sunday, None, "express", "standalone", before_lift=True)).kind != "pre_sleep"


def test_a_session_he_abandoned_does_not_use_up_its_turn():
    done = [HistoryDay("2026-12-2" + str(i), ("frog",), k) for i, k in enumerate(("full_body", "upper", "lower", "back_spine"))]
    assert default_kind(DAY, [*done, HistoryDay("2026-12-29", (), "hips")]) == "hips"


def test_a_tight_neck_gets_the_poses_that_reach_it():
    r = gen("targeted", "express", regions=("neck",))
    assert all("neck" in CAT[i].primary + CAT[i].secondary for i in poses(r))
    with pytest.raises(ValueError, match="breath"):
        gen("targeted", "express", regions=("breath",))


# ── Slice 2, release 1: approval, limitations, alternatives ─────────────────────────────────────────────────────────────

ADDED = {i for i, p in CAT.items() if p.source == "curated"}


def every(profile, seeds=25):
    return {i for k in KINDS for m in ("standard", "extended") for s in range(seeds) for i in poses(gen(k, m, s, profile))}


def test_an_addition_needs_checked_mechanics_a_sourced_dose_and_his_approval():
    assert not every(EMPTY) & ADDED  # checked and sourced is not approved
    assert not every(Profile(uncertain=frozenset(ADDED))) & ADDED
    approved = every(Profile(confirmed=frozenset(ADDED)), 60)
    assert "couch-stretch" in approved and "open-book" in approved
    assert "controlled-shoulder-rotations" not in approved  # no source gave a dose, so his word is not enough
    unchecked = replace(CAT["couch-stretch"], verified=False)
    assert "couch-stretch" in ruled_out({**CAT, "couch-stretch": unchecked}, Profile(confirmed=frozenset(ADDED)))


def test_a_pose_with_two_readings_waits_for_the_version_not_a_mark():
    for profile in (EMPTY, Profile(confirmed=frozenset({"wrist-leans"})), Profile(favoured=frozenset({"wrist-leans"}))):
        assert "wrist-leans" in ruled_out(CAT, profile)
    settled = choose_versions(CAT, {"wrist-leans": "hips_back"})
    assert "wrist-leans" not in ruled_out(settled, EMPTY) and "hips back" in settled["wrist-leans"].how
    assert "wrist-leans" in ruled_out(choose_versions(CAT, {"wrist-leans": "nope"}), EMPTY)


@pytest.mark.parametrize("area", AREAS)
def test_a_limitation_beats_every_mark_in_every_kind_and_mode(area):
    """Owner, 2026-12-28: explicit limitations always override, including when an easier alternative is picked."""
    everything = frozenset(CAT)
    for marks in (
        {"favoured": everything},
        {"confirmed": everything},
        {"confirmed": everything, "cannot_yet": frozenset({"saddle", "pigeon"})},
    ):
        profile = Profile(avoid={area: "said so"}, **marks)
        for kind in KINDS:
            for mode in ("express", "extended"):
                for seed in range(3):
                    try:
                        served_now = poses(gen(kind, mode, seed, profile))
                    except ValueError:
                        continue  # nothing left is an answer; a barred pose is not
                    assert not [i for i in served_now if touches(CAT[i], area)], (area, kind)


def test_a_limited_pose_hands_over_to_an_easier_one_only_if_that_is_allowed():
    knees = Profile(avoid={"kneeling": ""}, favoured=frozenset({"pigeon"}))
    seen = [s for seed in range(60) for s in gen("hips", "standard", seed, knees).steps]
    assert any(s.pose_id == "figure-4-pigeon" and "easier version of Pigeon" in s.reason for s in seen)
    both = Profile(avoid={"kneeling": ""}, excluded=frozenset({"figure-4-pigeon"}), favoured=frozenset({"pigeon"}))
    assert not {"pigeon", "figure-4-pigeon"} & {s.pose_id for seed in range(40) for s in gen("hips", "standard", seed, both).steps}


def test_alternatives_never_share_a_session_and_rest_together():
    fine = Profile(confirmed=frozenset(CAT))
    for kind in ("lower", "hips", "upper", "back_spine", "full_body"):
        for seed in range(60):
            used = [CAT[i] for i in poses(gen(kind, "extended", seed, fine))]
            jobs = [(p.group, p.type) for p in used if p.group]
            assert len(jobs) == len(set(jobs)), [p.id for p in used]
    yesterday = [HistoryDay("2026-12-29", ("heel-drop-calf-stretch",), "lower")]

    def share(history):
        off = Settings(coverage=False)
        return sum("bent-knee-calf-stretch" in poses(gen("lower", "standard", s, fine, history, settings=off)) for s in range(400))

    assert share(yesterday) < share(()) * 0.75


def test_a_hold_and_its_active_drill_may_share_a_session():
    pair = {"ninety-ninety-hold", "ninety-ninety-switches"}
    only = Profile(confirmed=frozenset(pair), excluded=frozenset(set(CAT) - pair))
    assert set(poses(gen("hips", "standard", 0, only))) == pair
