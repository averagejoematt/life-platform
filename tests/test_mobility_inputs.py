"""What leans a session for a while: how he feels, his lifting, his walking and cycling (owner direction, 2026-12-28)."""

import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lambdas"))

from training import mobility_inputs as mi  # noqa: E402
from training.mobility_catalog import load_catalog, touches  # noqa: E402
from training.mobility_generator import HistoryDay, Influences, Profile, Request, Settings, generate, ruled_out  # noqa: E402

CAT, DAY, S = load_catalog(), "2026-12-30", Settings()


def workout(note, day="2026-12-29", name="Leg Press (Machine)", sets=3):
    rows = [{"set_type": "normal", "reps": 8, "weight_lbs": 100.0}] * sets
    return {"date": day, "exercises": [{"name": name, "template_id": "AAAA1111", "notes": note, "sets": rows}]}


def heard(note, profile=Profile(), day="2026-12-29"):
    return {a: e["kind"] for a, e in mi.feelings(profile, DAY, [workout(note, day)], {}).feels.items()}


@pytest.mark.parametrize(
    "note, area, kind",
    [("Hips tight today", "hips", "tight"), ("calves stiff, good session", "calves_ankles", "tight"),
     ("Hamstrings really sore from Monday", "hamstrings", "sore"), ("lower back a bit stiff", "lower_back", "tight")],
)  # fmt: skip
def test_a_workout_note_can_say_an_area_is_tight_or_sore(note, area, kind):
    assert heard(note) == {area: kind}


@pytest.mark.parametrize(
    "note",
    ["pull down felt good", "grip not through pain", "foot hurt from the plate", "keep lats tight", "hips not sore anymore",
     "hips were tight but it eased off, hips loosened", "chest tight on the bike", "stay tight, brace", "tight grip on the bar", "knees stiff", ""],
)  # fmt: skip
def test_notes_that_ask_for_nothing_set_nothing(note):
    assert {a: k for a, k in heard(note).items() if a != "hips" or "were tight" not in note} == {}


def test_old_notes_and_notes_older_than_his_word_set_nothing():
    assert heard("hips tight", day="2026-12-23") == {}
    settled = Profile(feels={"hips": mi.said("settled", "2026-12-29")})
    assert heard("hips tight", settled) == {"hips": "settled"}
    assert heard("hips tight", settled, day="2026-12-30") == {"hips": "tight"}  # a newer note counts again


def test_open_pain_holds_its_area_until_he_settles_it():
    note = {"T1": {"date": "2026-12-10", "text": "Left knee 6/10, sharp. Hips fine"}, "T2": {"date": "2026-12-12", "text": "sharp pain"}}
    f = mi.feelings(Profile(), DAY, [], note)
    assert set(f.new_pain) == {"knees"} and f.unplaced == ("2026-12-12",)
    barred = ruled_out(CAT, mi.held_out(Profile(favoured=frozenset(CAT)), f.feels))
    assert {i for i, p in CAT.items() if touches(p, "knees")} <= barred  # a "like" lifts nothing
    settled = Profile(feels={"knees": mi.said("settled", "2026-12-12")})
    assert not mi.feelings(settled, DAY, [], note).new_pain
    far = "2027-03-01"  # it never fades
    assert mi.pain_areas(mi.feelings(Profile(feels=f.feels), far, [], {}).feels) == {"knees": "pain"}


def test_he_is_asked_about_pain_once_after_a_week():
    pain = {"knees": {**mi.said("pain: stairs", "2026-12-23"), "asked": False}}
    assert pain["knees"]["words"] == "stairs"
    assert mi.due_a_question(pain, "2026-12-29", S) == [] and mi.due_a_question(pain, DAY, S) == ["knees"]
    assert mi.due_a_question({"knees": {**pain["knees"], "asked": True}}, DAY, S) == []


def test_tightness_fades_evenly_to_nothing_and_less_is_half():
    def share(day, words="tight"):
        return mi.influences({"hips": mi.said(words, DAY)}, day, {}, {}, S).tight.get("hips", 0)

    assert share(DAY) == 1 and share("2027-01-02") == pytest.approx(4 / 7) and share("2027-01-06") == 0
    assert share(DAY, "less tight") == 0.5
    for bad in ("tense", "less pain", ""):
        with pytest.raises(ValueError):
            mi.said(bad, DAY)
    with pytest.raises(ValueError):
        mi.area_of("knees", mi.said("tight", DAY))  # no stretch is mainly for a knee
    assert mi.area_of("Lower back", mi.said("sore", DAY)) == "lower_back"


def test_lifting_is_a_small_capped_credit_that_can_be_changed_or_switched_off():
    days = [workout("", f"2026-12-{d}", sets=6) for d in (24, 26, 28)] + [workout("", "2026-12-20", sets=30), workout("", DAY, sets=30)]
    credit = mi.strength_credit(days, DAY, S)
    assert credit["quads"] == 3.0 and credit["glutes"] == 3.0  # 18 and 9 sets, capped at 3 minutes
    assert mi.strength_credit(days, DAY, replace(S, strength_cap_min=10.0))["quads"] == 6.0
    assert (
        mi.strength_credit(days, DAY, replace(S, strength_sets_per_minute=0))
        == {}
        == mi.strength_credit(days, DAY, replace(S, strength_cap_min=0))
    )


def cardio(walk, ride, usual_two_days, **kw):
    rows = [
        {"date": "2026-12-29", "moving_min": walk, "weight_bearing": True},
        {"date": "2026-12-28", "moving_min": ride, "weight_bearing": False},
    ]
    hours = (usual_two_days * 6 + walk + ride) / 60
    return {"state": "read", "totals_are_floor": False, "window": {"end": "2026-12-29"}, "rows": rows,
            "totals": {"trailing_7d": {"hours": hours / 2}, "prior_7d": {"hours": hours / 2}}, **kw}  # fmt: skip


def test_his_ordinary_walking_leans_nothing():
    assert mi.cardio_lean(cardio(120, 0, 120), S)[0] == {}
    assert mi.cardio_lean(cardio(40, 0, 15), S)[0] == {}  # well over in share, but only by 25 minutes
    assert set(mi.cardio_lean(cardio(240, 0, 120), S)[0]) == {"calves_ankles", "hip_flexors"}


def test_cycling_counts_and_leans_to_its_own_areas():
    assert set(mi.cardio_lean(cardio(0, 90, 20), S)[0]) == {"quads", "hip_flexors"}
    assert set(mi.cardio_lean(cardio(60, 60, 20), S)[0]) == {"quads", "hip_flexors", "calves_ankles"}


def test_an_incomplete_cardio_record_leans_nothing_and_says_so():
    for block in (None, cardio(240, 0, 60, state="read_failed"), cardio(240, 0, 60, totals_are_floor=True)):
        lean, line = mi.cardio_lean(block, S)
        assert lean == {} and "not complete" in line


# ── on the session itself ───────────────────────────────────────────────────────────────────────────────────────────────


def made(now=Influences(), kind="full_body", mode="standard", seeds=60, profile=Profile(), history=(), settings=S):
    return [generate(CAT, profile, history, Request(DAY, kind, mode, "standalone"), settings, s, now) for s in range(seeds)]


def share(sessions, area):
    return sum(any(area in CAT[x.pose_id].primary for x in r.steps) for r in sessions) / len(sessions)


def test_a_tight_area_comes_up_more_and_says_why_but_never_takes_over():
    tight = Influences(tight={"hips": 1.0})
    before, after = made(), made(tight)
    assert share(after, "hips") > share(before, "hips")
    assert any("Your hips: tight" in s.reason for r in after for s in r.steps)
    for r in made(Influences(tight={"hips": 1.0}, sore={"hips": 1.0}, lean={"hips": "x"}), profile=Profile(favoured=frozenset(CAT))):
        assert len({CAT[s.pose_id].primary for s in r.steps}) >= 3  # everything pushing one way, and still a full-body session


def test_a_sore_area_gets_easy_poses_and_no_long_holds():
    for r in made(Influences(sore={"quads": 1.0, "hips": 1.0}), kind="lower", mode="extended"):
        for s in r.steps:
            pose = CAT[s.pose_id]
            if touches(pose, "quads") or touches(pose, "hips"):
                assert pose.difficulty < 3 and (s.seconds or s.reps) <= pose.default


def test_pain_is_never_served_whatever_else_pushes_for_it():
    for area in ("knees", "lower_back", "hips", "shoulders"):
        everything = Profile(favoured=frozenset(CAT), feels={area: mi.said("pain", DAY)})
        now = Influences(tight={area: 1.0}, lean={area: "x"})
        for mode in ("express", "standard", "extended"):
            for kind in ("full_body", "lower", "upper", "pre_sleep"):
                for r in made(now, kind, mode, 6, mi.held_out(everything)):
                    assert not [s.pose_id for s in r.steps if touches(CAT[s.pose_id], area)]


def test_lifting_credit_moves_the_choice_towards_what_he_did_not_train():
    lifted = Influences(credit={"hamstrings": 3.0, "quads": 3.0, "glutes": 3.0})
    assert share(made(lifted, "lower", "express", 300), "hamstrings") < share(made(kind="lower", mode="express", seeds=300), "hamstrings")


def test_minutes_count_not_visits():
    long_hips = [HistoryDay("2026-12-26", ("pigeon", "childs-pose"), "hips", {"pigeon": 1200, "childs-pose": 30})]
    short_hips = [HistoryDay("2026-12-26", ("pigeon", "childs-pose"), "hips", {"pigeon": 30, "childs-pose": 1200})]
    off = replace(S, no_repeat_days=0)
    hips = CAT["pigeon"].primary[0]
    assert share(made(history=long_hips, settings=off, seeds=300), hips) < share(made(history=short_hips, settings=off, seeds=300), hips)


def test_the_same_facts_give_the_same_session():
    now = Influences(tight={"hips": 0.5}, credit={"chest": 2.0}, lean={"quads": "more cycling than usual"})
    assert made(now, seeds=5) == made(now, seeds=5)


def test_a_fresh_tight_area_picks_a_kind_that_reaches_it():
    last = [HistoryDay("2026-12-29", ("pigeon",), k) for k in ("lower", "hips", "full_body")]
    auto = Request(DAY, None, "standard", "standalone")
    assert generate(CAT, Profile(), last, auto).kind == "upper"
    assert generate(CAT, Profile(), last, auto, now=Influences(tight={"hamstrings": 1.0})).kind in ("lower", "full_body")
    assert generate(CAT, Profile(), last, auto, now=Influences(tight={"hamstrings": 0.3})).kind == "upper"


def test_a_mark_is_only_offered_after_two_in_a_row():
    def rows(*felt):
        return [{"steps": [{"pose_id": "frog", "felt": f}, {"pose_id": "frog", "felt": f}]} for f in felt]

    assert mi.suggestions(rows("too_hard"), Profile(), CAT) == {}
    assert mi.suggestions(rows("too_hard", "helped"), Profile(), CAT) == {}
    assert mi.suggestions(rows("helped", "too_hard", "uncomfortable"), Profile(), CAT) == {"frog": "cannot_yet"}
    assert mi.suggestions(rows("uncomfortable", "uncomfortable"), Profile(), CAT) == {"frog": "dislike"}
    assert mi.suggestions(rows("helped", "helped"), Profile(), CAT) == {"frog": "like"}
    assert mi.suggestions(rows("too_hard", "too_hard"), Profile(cannot_yet=frozenset({"frog"})), CAT) == {}
