"""manage_mobility: plan, log, history, profile."""

import importlib
import json
import os
import sys
from dataclasses import replace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "lambdas"), os.path.join(ROOT, "scripts"), os.path.join(ROOT, "tests")]
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
os.environ.setdefault("USER_ID", "matthew")

from mobility_page_codec import from_fragment, to_result_code  # noqa: E402
from test_mobility_repo import Table  # noqa: E402
from training.mobility_routine import Performed, PerformedStep  # noqa: E402

DAY = "2026-12-30"


@pytest.fixture
def tool(monkeypatch):
    mod = importlib.import_module("mcp.tools_mobility")
    table = Table()
    monkeypatch.setattr(mod, "_table", lambda: table)
    monkeypatch.setattr(mod, "pacific_today", lambda: DAY)
    monkeypatch.setattr("mcp.hevy_stretching.refresh", lambda *a: [])  # no routine on Hevy; test_mobility_hevy_link has them

    context = importlib.import_module("mcp.mobility_context")
    seen = {"now": context.Context()}
    monkeypatch.setattr(context, "read", lambda day: seen["now"])

    def call(**args):
        return mod.tool_manage_mobility(args)

    call.table, call.seen, call.context = table, seen, context.Context
    return call


def ran(url, *, skip=(), started="2026-12-31T04:10:00.000Z", end="timer", confirm=None):
    """The code the timer page would copy after this session."""
    r = from_fragment(url.split("#", 1)[1])
    steps = tuple(
        PerformedStep(i, "skipped" if i in skip else end, 3 if i in skip else s.est_seconds, None if i in skip else confirm)
        for i, s in enumerate(r.steps)
    )
    return to_result_code(Performed(r, started, "2026-12-31T04:30:00.000Z", steps))


def test_plan_log_history_round_trip(tool):
    plan = tool(action="plan", date=DAY, mode="standard", kind="hips")
    assert plan["timer_url"].startswith("https://averagejoematt.com/mobility/#r=") and 20 <= plan["minutes"] <= 25
    assert all(p["reason"] and p["dose"] for p in plan["poses"])
    before = tool(action="history")
    assert before["sessions"] == [] and before["not_logged"][0]["session_id"] == plan["session_id"]
    assert before["not_logged"][0]["status"] == "unknown"

    first = plan["poses"][0]["pose_id"]
    n = 2 if "each side" in plan["poses"][0]["dose"] else 1
    done = tool(action="log", result_code=ran(plan["timer_url"], skip=range(n)), notes="fine")
    assert done["status"] == "logged" and done["origin"] == "planned" and done["skipped"] == [plan["poses"][0]["name"]]
    after = tool(action="history")
    assert after["not_logged"] == [] and after["sessions"][0]["notes"] == "fine"
    assert first not in after["sessions"][0]["pose_ids"] and after["regions_7_days"] == after["regions_14_days"]


def test_the_timer_link_carries_no_reason_or_limitation(tool):
    tool(action="profile", set={"pigeon": "cannot_yet"})
    plan = tool(action="plan", date=DAY, mode="extended", kind="hips")
    assert all(s.reason == "" for s in from_fragment(plan["timer_url"].split("#", 1)[1]).steps)


def test_asking_again_returns_the_same_session_until_reseeded(tool):
    a = tool(action="plan", date=DAY, mode="standard")
    assert tool(action="plan", date=DAY, mode="standard")["session_id"] == a["session_id"]
    b = tool(action="plan", date=DAY, mode="standard", reseed=True)
    assert b["session_id"] != a["session_id"]
    assert tool(action="plan", date=DAY, mode="standard")["session_id"] == b["session_id"]
    longer = tool(action="plan", date=DAY, mode="in_lift", minutes=15)
    assert 14 <= longer["minutes"] <= 15 and tool(action="plan", date=DAY, mode="in_lift")["minutes"] <= 10


def test_a_stored_plan_is_not_reused_once_he_rules_a_pose_out(tool):
    a = tool(action="plan", date=DAY, mode="standard", kind="hips")
    out = a["poses"][0]["pose_id"]
    tool(action="profile", set={out: "exclude"})
    assert out not in [p["pose_id"] for p in tool(action="plan", date=DAY, mode="standard", kind="hips")["poses"]]


def test_a_hand_made_session_joins_the_history(tool):
    from mobility_link import build
    from training.mobility_routine import timer_url

    code = ran(timer_url(build(["pigeon:120", "cat-cow:10"], kind="hips", date=DAY, seed=1)))
    first = tool(action="log", result_code=code)
    assert first["status"] == "logged" and first["origin"] == "manual"
    assert tool(action="log", result_code=code)["status"] == "already_logged"
    assert sorted(tool(action="history")["sessions"][0]["pose_ids"]) == ["cat-cow", "pigeon"]
    assert len(tool.table.rows) == 2  # one plan, one result


@pytest.mark.parametrize("damage", [lambda c: c[: len(c) // 2], lambda c: "hello", lambda c: ""])
def test_an_unreadable_code_is_refused_and_nothing_is_written(tool, damage):
    plan = tool(action="plan", date=DAY, mode="express")
    rows = len(tool.table.rows)
    assert "error" in tool(action="log", result_code=damage(ran(plan["timer_url"]))) and len(tool.table.rows) == rows


def test_a_code_naming_an_unknown_pose_is_refused(tool, monkeypatch):
    plan = tool(action="plan", date=DAY, mode="express")
    mod = importlib.import_module("mcp.tools_mobility")
    first = plan["poses"][0]["pose_id"]
    monkeypatch.setattr(mod, "load_catalog", lambda: {"x": None})
    rows = len(tool.table.rows)
    out = tool(action="log", result_code=ran(plan["timer_url"]))
    assert first in out["error"] and len(tool.table.rows) == rows


def test_profile_marks_are_all_or_nothing(tool):
    out = tool(action="profile", set={"Pigeon": "cannot_yet", "frog": "exclude"})
    assert out["cannot_yet"] == ["pigeon"] and out["excluded"] == ["frog"]
    assert "error" in tool(action="profile", set={"pigeon": "fine", "pidgeon": "exclude"})
    assert "error" in tool(action="profile", set={"pigeon": "maybe"})
    assert tool(action="profile")["cannot_yet"] == ["pigeon"]
    assert tool(action="profile", set={"pigeon": "fine"})["cannot_yet"] == []


@pytest.mark.parametrize("bad", [{"action": "nope"}, {"action": "plan", "mode": "huge"}, {"action": "plan", "date": "tomorrow"},
                                 {"action": "plan", "kind": "targeted"}, {"action": "plan", "minutes": "ten"}, {"action": "history", "days": "x"},
                                 {"action": "plan", "regions": ["elbowz"]}])  # fmt: skip
def test_bad_input_is_an_error_not_an_exception(tool, bad):
    assert "error" in tool(**bad) and not tool.table.rows


def test_the_log_says_what_was_done_and_never_more(tool):
    """The timer finishing is not him doing the stretches (owner, 2026-12-28)."""
    url = tool(action="plan", date=DAY, mode="express", kind="hips")["timer_url"]
    n = len(from_fragment(url.split("#", 1)[1]).steps)

    def log(minute, **kw):
        return tool(action="log", again=True, result_code=ran(url, started=f"2026-12-31T04:{minute}:00.000Z", **kw))

    quiet = log(10)
    assert quiet["confirmed"] is None and quiet["timer_only"] and quiet["done"] == [] and "not confirmed" in quiet["note"]
    done = log(11, confirm="done")
    assert done["confirmed"] is True and done["done"] and done["note"] is None
    refused = log(12, confirm="not_done")
    assert refused["confirmed"] is False and refused["not_done"] and refused["done"] == refused["timer_only"] == []
    skipped = log(13, skip=range(n))
    assert skipped["confirmed"] is None and skipped["skipped"] and skipped["not_reached"] == []
    left = log(14, end="abandoned")
    assert left["confirmed"] is None and left["not_reached"] and left["skipped"] == []
    sessions = tool(action="history")["sessions"]
    assert [s["confirmed"] for s in sessions] == [None, True, False, None, None] and sessions[2]["not_done"] == refused["not_done"]


def test_uncertain_and_inferred_poses(tool, monkeypatch):
    mod = importlib.import_module("mcp.tools_mobility")
    catalog = mod.load_catalog()
    monkeypatch.setattr(mod, "load_catalog", lambda: {**catalog, "low-dragon": replace(catalog["low-dragon"], verified=False)})
    start = tool(action="profile")
    assert "low-dragon" in start["waiting_for_him"] and "pigeon" not in start["waiting_for_him"]
    out = tool(action="profile", set={"low dragon": "fine", "pigeon": "uncertain"})
    assert "low-dragon" not in out["waiting_for_him"] and "pigeon" in out["waiting_for_him"]
    assert out["confirmed"] == ["low-dragon"] and out["uncertain"] == ["pigeon"]
    cleared = tool(action="profile", set={"pigeon": "like"})
    assert cleared["uncertain"] == [] and cleared["favoured"] == ["pigeon"]


def test_an_opinion_never_lifts_a_limit(tool):
    tool(action="profile", set={"frog": "exclude", "pigeon": "cannot_yet"})
    out = tool(action="profile", set={"frog": "dislike", "pigeon": "like"})
    assert out["excluded"] == ["frog"] and out["cannot_yet"] == ["pigeon"]
    assert tool(action="profile", set={"frog": "fine"})["excluded"] == []


def test_a_test_session_never_reaches_his_record(tool):
    """Owner, 2026-12-28: test records must not influence coverage, statistics or programming."""
    before = tool(action="plan", date=DAY, kind="hips")
    clean = {k: tool(action="history")[k] for k in ("sessions", "not_logged", "regions_7_days", "regions_14_days")}
    trial = tool(action="plan", date=DAY, kind="upper", mode="express", test=True)
    assert trial["test"] is True and "test" not in before
    done = tool(action="log", result_code=ran(trial["timer_url"], confirm="done"))  # known as a test from its plan
    assert done["test"] is True and done["status"] == "logged"
    by_hand = tool(action="log", result_code=ran(before["timer_url"], started="2026-12-31T05:00:00.000Z", confirm="done"), test=True)
    assert by_hand["test"] is True

    after = tool(action="history")
    assert {k: after[k] for k in clean} == clean
    assert tool(action="plan", date=DAY, kind="hips") == before
    fresh = tool(action="plan", date="2026-12-31", kind="upper")  # yesterday's test poses are not held back
    tool.table.rows = {k: r for k, r in tool.table.rows.items() if not k[1].startswith("TEST#")}
    del tool.table.rows[("USER#matthew#SOURCE#mobility", f"DATE#2026-12-31#PLAN#{fresh['session_id']}")]
    assert tool(action="plan", date="2026-12-31", kind="upper") == fresh


def test_a_test_record_is_marked_and_keyed_apart(tool):
    trial = tool(action="plan", date=DAY, kind="upper", test=True)
    tool(action="log", result_code=ran(trial["timer_url"]))
    assert len(tool.table.rows) == 2
    assert all(sk.startswith(f"TEST#DATE#{DAY}#") and row["test"] is True for (_, sk), row in tool.table.rows.items())
    real = tool(action="plan", date=DAY, kind="upper")
    assert "test" not in real and tool(action="log", result_code=ran(real["timer_url"])).get("test") is None


def names(plan):
    return [p["name"] for p in plan["poses"]]


def test_he_can_say_he_did_it_as_planned_with_no_code(tool):
    plan = tool(action="plan", date=DAY, mode="in_lift")
    out = tool(action="log", as_planned=True, minutes=11, notes="hips felt easier")
    assert out["status"] == "logged" and out["confirmed"] is True and out["done"] == names(plan) and out["note"] is None
    assert out["session_id"] == plan["session_id"] and out["minutes"] == 11
    after = tool(action="history")
    assert after["not_logged"] == [] and after["sessions"][0]["notes"] == "hips felt easier" and after["sessions"][0]["minutes"] == 11
    assert tool(action="log", as_planned=True, minutes=11, notes="hips felt easier")["status"] == "already_logged"


def test_he_can_say_what_he_skipped_and_changed(tool):
    plan = tool(action="plan", date=DAY, mode="standard", kind="hips")
    first, second = names(plan)[:2]
    out = tool(action="log", skipped=[first.lower()], modified={second: "with a cushion"})
    assert out["skipped"] == [first] and out["modified"] == [f"{second} (with a cushion)"] and out["done"] == names(plan)[2:]
    assert plan["poses"][0]["pose_id"] not in tool(action="history")["sessions"][0]["pose_ids"]


def test_one_side_can_be_skipped(tool):
    plan = tool(action="plan", date=DAY, mode="standard", kind="hips")
    sided = next(p["name"] for p in plan["poses"] if "each side" in p["dose"])
    out = tool(action="log", skipped=[f"{sided}, left"])
    assert out["skipped"] == [f"{sided}, left"] and f"{sided}, right" in out["done"]


def test_his_word_and_the_code_in_either_order_are_one_session(tool):
    plan = tool(action="plan", date=DAY, mode="in_lift")
    first = names(plan)[0]
    tool(action="log", skipped=[first], notes="short on time")
    out = tool(action="log", result_code=ran(plan["timer_url"], confirm="done"))
    assert out["status"] == "updated" and first not in out["done"] and out["not_done"] == [first]
    assert len(tool(action="history")["sessions"]) == 1
    other = tool(action="plan", date=DAY, mode="express", kind="upper")
    together = tool(action="log", result_code=ran(other["timer_url"]), as_planned=True, minutes=9)
    assert together["status"] == "logged" and together["done"] == names(other) and together["minutes"] == 9
    assert len(tool(action="history")["sessions"]) == 2


def test_the_whole_session_skipped_is_an_answer_not_a_session(tool):
    tool(action="plan", date=DAY, mode="in_lift")
    out = tool(action="log", skipped=["all"])
    assert out["confirmed"] is False and out["done"] == []
    after = tool(action="history")
    assert after["not_logged"] == [] and after["sessions"][0]["pose_ids"] == [] and after["regions_7_days"] == {}


def test_two_sessions_on_one_day_are_asked_about_never_guessed(tool):
    lift, night = tool(action="plan", date=DAY, mode="in_lift"), tool(action="plan", date=DAY, mode="express", kind="pre_sleep")
    out = tool(action="log", as_planned=True)
    assert lift["session_id"] in out["error"] and night["session_id"] in out["error"]
    assert tool(action="log", as_planned=True, session_id=night["session_id"])["kind"] == "pre_sleep"
    assert "error" in tool(action="log", skipped=["all"])  # still two: a correction must say which


def test_a_replaced_plan_is_not_offered(tool):
    tool(action="plan", date=DAY, mode="in_lift")
    new = tool(action="plan", date=DAY, mode="in_lift", reseed=True)
    assert tool(action="log", as_planned=True)["session_id"] == new["session_id"]


def test_yesterdays_session_by_its_day_or_its_id(tool):
    plan = tool(action="plan", date="2026-12-29", mode="in_lift")
    nothing_today = tool(action="log", as_planned=True)
    assert plan["session_id"] in nothing_today["error"]
    assert tool(action="log", as_planned=True, date="2026-12-29")["date"] == "2026-12-29"
    assert tool(action="log", as_planned=True, session_id=plan["session_id"])["status"] == "already_logged"


@pytest.mark.parametrize("bad", [{}, {"notes": "nice"}, {"minutes": 10}, {"skipped": ["pidgeon"]}, {"as_planned": True, "minutes": 0},
                                 {"as_planned": True, "minutes": 900}, {"as_planned": True, "date": "2026-12-31"}, {"skipped": "all"},
                                 {"as_planned": True, "session_id": "nope"}, {"modified": ["x"]}])  # fmt: skip
def test_a_log_that_says_too_little_or_names_nothing_real_writes_nothing(tool, bad):
    tool(action="plan", date=DAY, mode="in_lift")
    rows = dict(tool.table.rows)
    assert "error" in tool(action="log", **bad) and tool.table.rows == rows


def test_a_pose_both_skipped_and_changed_is_refused(tool):
    first = names(tool(action="plan", date=DAY, mode="in_lift"))[0]
    assert "error" in tool(action="log", skipped=[first], modified={first: "shorter"})


def test_feedback_can_be_added_later(tool):
    tool(action="plan", date=DAY, mode="in_lift")
    tool(action="log", as_planned=True)
    assert tool(action="log", notes="sore the next day")["status"] == "updated"
    assert tool(action="history")["sessions"][0]["notes"] == "sore the next day"


def test_a_spoken_log_of_a_trial_plan_stays_a_trial(tool):
    trial = tool(action="plan", date=DAY, mode="in_lift", test=True)
    assert "error" in tool(action="log", as_planned=True)  # a trial is never offered as his session
    assert tool(action="log", as_planned=True, session_id=trial["session_id"])["test"] is True
    assert tool(action="log", as_planned=True, test=True)["status"] == "already_logged"
    assert tool(action="history")["sessions"] == []


def test_a_second_run_with_words_is_one_more_record_not_two(tool):
    plan = tool(action="plan", date=DAY, mode="in_lift")
    tool(action="log", as_planned=True)
    second = {"result_code": ran(plan["timer_url"], started="2026-12-31T06:00:00.000Z"), "again": True, "as_planned": True, "minutes": 8}
    for status in ("logged", "already_logged"):
        out = tool(action="log", **second)
        assert out["status"] == status and out["minutes"] == 8
    assert len(tool(action="history")["sessions"]) == 2


def test_as_planned_clears_an_earlier_change(tool):
    first = names(tool(action="plan", date=DAY, mode="in_lift"))[0]
    tool(action="log", modified={first: "shorter"})
    assert tool(action="log", as_planned=True)["modified"] == []


def test_a_session_he_skipped_does_not_use_up_its_type(tool):
    before = tool(action="plan", date="2026-12-31", mode="standard", test=True)["kind"]
    tool(action="plan", date=DAY, mode="standard", kind=before)
    tool(action="log", skipped=["all"])
    assert tool(action="plan", date="2026-12-31", mode="standard")["kind"] == before


# ── from the review of #6728 ────────────────────────────────────────────────────────────────────────────────────────────


def test_the_description_says_how_to_log_without_a_timer():
    mod = importlib.import_module("mcp.tools_mobility")
    text = mod.MANAGE_MOBILITY_DESCRIPTION
    for part in ("reseed=true for a different one", "action='log'", "as_planned=true", "the timer is optional", "action='history'"):
        assert part in text, part


@pytest.mark.parametrize("words_first", [True, False])
def test_the_order_of_words_and_code_does_not_change_the_record(tool, words_first):
    plan = tool(action="plan", date=DAY, mode="standard", kind="hips")
    steps = from_fragment(plan["timer_url"].split("#", 1)[1]).steps
    first, last = names(plan)[0], names(plan)[-1]
    left_out = [i for i, s in enumerate(steps) if s.name == last]
    calls = [{"modified": {first: "used a strap"}}, {"result_code": ran(plan["timer_url"], skip=left_out)}]
    for call in calls if words_first else reversed(calls):
        out = tool(action="log", **call)
    assert out["modified"] == [f"{first} (used a strap)"] and out["skipped"] == [last]
    assert out["done"] == names(plan)[1:-1] and out["timer_only"] == []
    assert plan["poses"][-1]["pose_id"] not in tool(action="history")["sessions"][0]["pose_ids"]


def test_words_about_a_second_timer_run_join_it(tool):
    url = tool(action="plan", date=DAY, mode="in_lift")["timer_url"]
    tool(action="log", result_code=ran(url))
    tool(action="log", result_code=ran(url, started="2026-12-31T06:00:00.000Z"), again=True)
    assert "again" in tool(action="log", as_planned=True)["error"]  # which of the two?
    assert tool(action="log", as_planned=True, again=True, notes="better")["status"] == "updated"
    assert tool(action="log", notes="stiff", again=False)["status"] == "updated"
    assert [s["notes"] for s in tool(action="history")["sessions"]] == ["stiff", "better"]


def test_a_trial_never_shares_a_session_with_the_real_plan(tool):
    trial = tool(action="plan", date=DAY, mode="in_lift", kind="upper", test=True)
    longer = tool(action="plan", date=DAY, mode="in_lift", kind="upper", minutes=15, test=True)
    real = tool(action="plan", date=DAY, mode="in_lift", kind="upper")
    assert len({trial["session_id"], longer["session_id"], real["session_id"]}) == 3
    assert tool(action="log", result_code=ran(trial["timer_url"]))["test"] is True and tool(action="history")["sessions"] == []


def test_a_code_whose_poses_are_not_the_plans_is_refused(tool):
    from training.mobility_routine import timer_url

    plan = tool(action="plan", date=DAY, mode="standard")
    r = from_fragment(plan["timer_url"].split("#", 1)[1])
    rows = dict(tool.table.rows)
    out = tool(action="log", result_code=ran(timer_url(replace(r, steps=r.steps[1:]))))
    assert "different poses" in out["error"] and tool.table.rows == rows


def test_a_short_note_inside_a_longer_one_is_still_kept(tool):
    tool(action="plan", date=DAY, mode="in_lift")
    tool(action="log", as_planned=True, notes="left hip not tight")
    assert tool(action="log", notes="tight")["notes"] == "left hip not tight\ntight"
    assert tool(action="log", notes="tight")["status"] == "already_logged"


# ── Slice 2, release 1 ──────────────────────────────────────────────────────────────────────────────────────────────────

OWN = {
    "id": "own-made-up", "name": "Made Up", "primary": ["quads"], "type": "static", "unilateral": True, "position": "kneeling",
    "default": 120, "minimum": 60, "maximum": 180, "difficulty": 2, "how": "Kneel.", "cues": ["Sit tall"], "verified": True,
}  # fmt: skip


def test_a_private_pose_is_planned_logged_and_remembered_once_he_approves_it(tool):
    out = tool(action="profile", private_poses=[OWN])
    assert out["private_poses"] == 1 and "own-made-up" in out["waiting_for_him"]
    quads = {"action": "plan", "date": DAY, "mode": "express", "regions": ["quads"]}
    assert not any("own-made-up" in [p["pose_id"] for p in tool(**quads, reseed=True)["poses"]] for _ in range(15))
    tool(action="profile", set={"made up": "like"})
    plan = next(p for p in (tool(**quads, reseed=True) for _ in range(40)) if "Made Up" in names(p))
    done = tool(action="log", session_id=plan["session_id"], as_planned=True)
    assert "Made Up" in done["done"] and "own-made-up" in tool(action="history")["sessions"][0]["pose_ids"]
    assert tool(action="log", result_code=ran(plan["timer_url"]))["status"] == "updated"


def test_private_poses_are_stored_all_or_nothing(tool):
    for bad in ({**OWN, "id": "made-up"}, {**OWN, "id": "own-x", "name": "Pigeon"}, {"id": "own-y"}, "x"):
        assert "error" in tool(action="profile", private_poses=[OWN, bad]) and not tool.table.rows
    tool(action="profile", private_poses=[OWN])
    fixed = tool(action="profile", private_poses=[{**OWN, "how": "Kneel tall."}], pose="Made Up")
    assert fixed["pose"]["how"] == "Kneel tall."


def test_an_exercise_in_full_keeps_the_three_facts_apart(tool):
    pose = tool(action="profile", pose="couch stretch")["pose"]
    assert pose["mechanics_checked"] is True and pose["evidence"] == "professional" and pose["his_marks"] == []
    assert pose["can_be_planned"] is False and pose["how"] and pose["cues"] and pose["modify"] and pose["source_url"]
    after = tool(action="profile", set={"couch stretch": "fine"}, pose="couch stretch")["pose"]
    assert after["his_marks"] == ["confirmed"] and after["can_be_planned"] is True and after["evidence"] == pose["evidence"]


def test_he_names_the_version_he_does(tool):
    start = tool(action="profile", set={"wrist leans": "like"})
    assert set(start["needs_version"]["wrist-leans"]) == {"shoulders_forward", "hips_back"}
    assert "error" in tool(action="profile", version={"wrist leans": "sideways"})
    assert "error" in tool(action="profile", version={"pigeon": "hips_back"})
    out = tool(action="profile", version={"wrist leans": "hips_back"})
    assert out["needs_version"] == {} and out["versions"] == {"wrist-leans": "hips_back"}
    changed = tool(action="profile", version={"wrist leans": "shoulders_forward"}, pose="wrist leans")["pose"]
    assert "shoulders" in changed["how"] and changed["can_be_planned"] is True


def test_a_limitation_is_kept_with_its_reason_and_lifted_on_his_word(tool):
    out = tool(action="profile", avoid={"Lower back": "disc", "kneeling": "knee"})
    assert out["avoid"] == {"lower_back": "disc", "kneeling": "knee"} and "pigeon" in out["kept_out_by_avoid"]
    assert "error" in tool(action="profile", avoid={"elbow": "x"}, set={"frog": "exclude"})
    assert tool(action="profile")["excluded"] == []
    assert tool(action="profile", set={"pigeon": "fine"})["kept_out_by_avoid"] == out["kept_out_by_avoid"]  # a mark never lifts it
    assert tool(action="profile", avoid={"kneeling": False, "lower back": False})["kept_out_by_avoid"] == []


def test_a_new_limitation_replaces_every_open_session_and_no_other(tool):
    today = tool(action="plan", date=DAY, mode="standard", kind="hips")
    later = tool(action="plan", date="2027-01-02", mode="standard", kind="hips")
    done = tool(action="plan", date=DAY, mode="express", kind="upper")
    tool(action="log", session_id=done["session_id"], as_planned=True)
    trial = tool(action="plan", date=DAY, mode="standard", kind="hips", test=True)
    out = tool(action="profile", avoid={"kneeling": "knee", "seated": "knee"})["replanned"]
    assert {o["old_session_id"] for o in out} <= {today["session_id"], later["session_id"]} and out
    for o in out:
        assert o["session"]["session_id"] != o["old_session_id"] and o["session"]["kind"] == "hips" and "old_link" in o
        again = tool(action="plan", date=o["date"], mode="standard", kind="hips")
        assert again["session_id"] == o["session"]["session_id"]
    ids = {r["session_id"] for (_, sk), r in tool.table.rows.items() if "#PLAN#" in sk}
    assert {today["session_id"], later["session_id"], done["session_id"], trial["session_id"]} <= ids  # nothing is erased


def test_a_session_done_before_the_limitation_was_reported_can_still_be_logged(tool):
    old = tool(action="plan", date=DAY, mode="in_lift", kind="hips")
    out = tool(action="profile", set={names(old)[0]: "cannot_yet"})["replanned"][0]
    asked = tool(action="log", as_planned=True)["error"]  # which one did he do?
    assert old["session_id"] in asked and out["session"]["session_id"] in asked
    logged = tool(action="log", session_id=old["session_id"], as_planned=True)
    assert logged["status"] == "logged" and names(old)[0] in logged["done"]
    assert tool(action="history")["not_logged"] == []


def test_the_link_and_note_never_say_why(tool):
    tool(action="profile", avoid={"kneeling": "torn meniscus"}, set={"frog": "exclude"})
    plan = tool(action="plan", date=DAY, mode="in_lift")
    for text in (plan["hevy_note"], str(from_fragment(plan["timer_url"].split("#", 1)[1]))):
        assert "meniscus" not in text and "Frog" not in text and not any(p["reason"] in text for p in plan["poses"])


def test_a_call_with_one_bad_entry_changes_nothing_at_all(tool):
    tool(action="plan", date=DAY, mode="standard", kind="hips")
    before = json.dumps(tool.table.rows and [str(k) + str(v) for k, v in sorted(tool.table.rows.items())])
    good = {"set": {"sumo-squat": "exclude"}, "avoid": {"kneeling": "x"}, "private_poses": [OWN]}
    two = {"a": {"how": "Kneel.", "cues": ["Tall"]}}
    for bad in (
        {"pose": "no such pose"}, {"set": {"zzz": "fine"}}, {"avoid": {"elbow": "x"}}, {"version": {"wrist leans": "zzz"}},
        {"private_poses": [{**OWN, "versions": two}]}, {"private_poses": [{"name": "x"}]}, {"private_poses": [{**OWN, "id": "own-made_up"}]},
    ):  # fmt: skip
        assert tool(action="profile", **{**good, **bad})["error_code"] == "INVALID_ARG", bad
        assert json.dumps([str(k) + str(v) for k, v in sorted(tool.table.rows.items())]) == before, bad


def test_a_limit_on_an_easier_pose_takes_the_harder_one_out_whatever_he_said_before(tool):
    tool(action="profile", set={"saddle": "like"})
    out = tool(action="profile", set={"saddle": "fine", "half-saddle": "cannot_yet"})
    assert out["held_with_an_easier_one"] == ["saddle"]
    for _ in range(20):
        assert not {"Saddle", "Half Saddle"} & set(names(tool(action="plan", date=DAY, regions=["quads"], reseed=True)))
    assert tool(action="profile", set={"saddle": "fine"})["held_with_an_easier_one"] == []  # said again, knowing that


def test_an_addition_without_a_sourced_dose_is_not_put_to_him_as_a_choice(tool):
    out = tool(action="profile", set={"Shoulder CARs": "fine"})
    assert out["needs_a_dose"] == ["controlled-shoulder-rotations"] and out["confirmed"] == ["controlled-shoulder-rotations"]
    assert "controlled-shoulder-rotations" not in out["waiting_for_him"]


# ── Slice 2, release 2 ──────────────────────────────────────────────────────────────────────────────────────────────────


def lifted(note="", sets=9, day="2026-12-29"):
    rows = [{"set_type": "normal", "reps": 8, "weight_lbs": 100.0}] * sets
    return [{"date": day, "exercises": [{"name": "Leg Press (Machine)", "template_id": "T1", "notes": note, "sets": rows}]}]


def test_a_plan_says_what_shaped_it_and_keeps_that(tool):
    tool.seen["now"] = tool.context(workouts=lifted("hips tight today"), problems=("part of the record is missing",))
    plan = tool(action="plan", date=DAY, mode="in_lift")
    text = " | ".join(plan["why"])
    assert "Hips: tight, from a workout note 1 day ago, 6 days left" in text and "No stretching logged" in text
    assert "a planning rule, not stretching he did" in text and plan["not_known"] == ["part of the record is missing"]
    assert tool(action="plan", date=DAY, mode="in_lift")["why"] == plan["why"]
    shown = plan["hevy_note"] + str(from_fragment(plan["timer_url"].split("#", 1)[1]))
    assert not any(line in shown for line in plan["why"]) and "tight" not in shown.lower()


def test_lifting_never_becomes_mobility_minutes(tool):
    tool.seen["now"] = tool.context(workouts=lifted(sets=12))
    tool(action="plan", date=DAY)
    out = tool(action="history")
    assert out["minutes_7_days"] == {} and out["sessions"] == []
    assert not any("credit" in str(k) for k in out)


def test_minutes_come_from_what_happened(tool):
    plan = tool(action="plan", date=DAY, kind="hips", mode="express")
    tool(action="log", session_id=plan["session_id"], minutes=5)  # a figure with nothing confirmed is refused
    assert tool(action="history")["minutes_7_days"] == {}
    first = names(plan)[0]
    tool(action="log", session_id=plan["session_id"], skipped=[first])
    full = tool(action="history")["minutes_7_days"]
    tool(action="log", session_id=plan["session_id"], minutes=2)
    short = tool(action="history")["minutes_7_days"]
    assert full and set(short) == set(full) and sum(short.values()) < sum(full.values())


def test_a_timer_that_ran_counts_what_it_held_and_a_plan_alone_counts_nothing(tool):
    plan = tool(action="plan", date=DAY, kind="hips", mode="express")
    assert tool(action="history")["minutes_7_days"] == {}
    tool(action="log", result_code=ran(plan["timer_url"], skip=(0,)))
    steps = next(r for (_, sk), r in tool.table.rows.items() if "#DONE#" in sk)["steps"]
    assert steps[0]["end"] == "skipped" and 0 < sum(tool(action="history")["minutes_7_days"].values())


def test_saying_an_area_is_tight_makes_the_next_plan_a_new_one(tool):
    first = tool(action="plan", date=DAY)
    out = tool(action="profile", feels={"hamstrings": "tight"})
    assert out["feels"]["hamstrings"]["kind"] == "tight" and "replanned" not in out  # nothing unsafe, so nothing is replaced
    second = tool(action="plan", date=DAY)
    assert second["session_id"] != first["session_id"] and any("Hamstrings: tight, from him today" in w for w in second["why"])
    assert tool(action="plan", date=DAY)["session_id"] == second["session_id"]
    tool(action="profile", feels={"hamstrings": "settled"})
    assert not any("tight" in w for w in tool(action="plan", date=DAY)["why"])


def test_reported_pain_replaces_the_open_session(tool):
    plan = tool(action="plan", date=DAY, mode="standard", kind="hips")
    out = tool(action="profile", feels={"lower back": "pain: after deadlifts", "knees": "pain"}, set={names(plan)[0]: "like"})
    assert out["kept_out_by_pain"] and out["kept_out_by_avoid"] == [] and out["replanned"][0]["old_session_id"] == plan["session_id"]
    new = {p["pose_id"] for p in out["replanned"][0]["session"]["poses"]}
    assert not new & set(out["kept_out_by_pain"])
    assert "deadlifts" not in str(out["replanned"])
    assert tool(action="profile", feels={"lower back": "settled", "knees": "settled"})["kept_out_by_pain"] == []


def test_pain_in_a_workout_note_replaces_open_sessions_and_stays_until_he_settles_it(tool):
    old = tool(action="plan", date=DAY, mode="standard", kind="hips")
    tool.seen["now"] = tool.context(
        open_pain={"T1": {"date": DAY, "text": "both knees hurt, sharp pain"}, "T2": {"date": DAY, "text": "lower back pain"}}
    )
    plan = tool(action="plan", date=DAY, mode="standard", kind="hips")
    assert (
        plan["replanned"][0]["old_session_id"] == old["session_id"] and plan["session_id"] == plan["replanned"][0]["session"]["session_id"]
    )
    tool.seen["now"] = tool.context()  # the note has left the window
    kept = tool(action="profile")
    assert {a: e["kind"] for a, e in kept["feels"].items()} == {"knees": "pain", "lower_back": "pain"} and kept["kept_out_by_pain"]
    assert "replanned" not in tool(action="plan", date=DAY, mode="standard", kind="hips")


def test_a_trial_plan_learns_nothing_from_a_note(tool):
    tool.seen["now"] = tool.context(open_pain={"T1": {"date": DAY, "text": "knee pain, sharp"}})
    trial = tool(action="plan", date=DAY, test=True)
    assert any(w.startswith("Knees: held out") for w in trial["why"])
    assert not any("STATE#profile" in sk for _, sk in tool.table.rows)


def test_he_is_asked_once_whether_old_pain_has_settled(tool, monkeypatch):
    tool(action="profile", feels={"knees": "pain"})
    monkeypatch.setattr("mcp.tools_mobility.pacific_today", lambda: "2027-01-08")
    assert tool(action="plan", date="2027-01-08")["ask_if_settled"] == ["knees"]
    assert "ask_if_settled" not in tool(action="plan", date="2027-01-09")
    assert tool(action="profile")["feels"]["knees"]["kind"] == "pain"  # asking changes nothing


def test_a_pose_that_hurt_is_out_at_once_and_a_hard_one_is_only_offered(tool):
    plan = tool(action="plan", date=DAY, mode="standard", kind="hips")
    hurt, hard = names(plan)[:2]
    out = tool(action="log", session_id=plan["session_id"], as_planned=True, felt={hurt: "pain", hard: "too_hard"}, feels={"hips": "sore"})
    marks = tool(action="profile")
    assert out["held_out_for_pain"] == marks["cannot_yet"] and len(marks["cannot_yet"]) == 1 and marks["feels"]["hips"]["kind"] == "sore"
    assert out["suggestions"] == {}
    before = dict(tool.table.rows)
    for bad in ({"felt": {hard: "meh"}}, {"felt": {"Nope": "pain"}}, {"feels": {"hips": "tense"}}, {"feels": {"standing": "sore"}}):
        assert "error" in tool(action="log", session_id=plan["session_id"], as_planned=True, **bad)
    assert tool.table.rows == before


def test_a_trial_log_changes_no_mark(tool):
    plan = tool(action="plan", date=DAY, test=True)
    tool(action="log", session_id=plan["session_id"], as_planned=True, test=True, felt={names(plan)[0]: "pain"}, feels={"hips": "pain"})
    assert not any("STATE#profile" in sk for _, sk in tool.table.rows)


def test_the_record_is_read_and_each_part_may_fail_alone(monkeypatch):
    context = importlib.import_module("mcp.mobility_context")
    from mcp import core, shared_quantities

    row = {"sk": "DATE#2026-12-29#WORKOUT#x", "date": "2026-12-29", "exercises": [
        {"name": "Leg Press", "template_id": "t1", "notes": "left knee 6/10 sharp", "sets": [{"type": "normal", "reps": 8, "weight_kg": 50}]}]}  # fmt: skip
    monkeypatch.setattr(core, "query_source_range", lambda *a, **k: [row])
    monkeypatch.setattr(shared_quantities, "walking_layer", lambda *a, **k: 1 / 0)
    seen = context.read(DAY)
    assert seen.open_pain["T1"]["text"].startswith("left knee") and seen.cardio is None and seen.workouts[0]["exercises"]
    monkeypatch.setattr(core, "query_source_range", lambda *a, **k: 1 / 0)
    assert "not known" in context.read(DAY).problems[0]


def test_a_bad_plan_request_changes_nothing_and_an_impossible_one_loses_nothing(tool):
    old = tool(action="plan", date=DAY, kind="hips")
    tool.seen["now"] = tool.context(open_pain={"T1": {"date": DAY, "text": "hips hurt, sharp pain"}})
    before = dict(tool.table.rows)
    for bad in ({"mode": "bogus"}, {"kind": "arms"}, {"regions": ["elbow"]}, {"date": "soon"}, {"minutes": "ten"}):
        assert "error" in tool(action="plan", **{"date": DAY, **bad}) and tool.table.rows == before
    out = tool(action="plan", date=DAY, regions=["hips"])
    assert "no pose is left" in out["problem"] and out["session"] is None
    assert out["replanned"][0]["old_session_id"] == old["session_id"]


def test_pain_first_seen_by_the_lifting_commit_still_replaces_the_other_sessions(tool):
    old = tool(action="plan", date=DAY, kind="hips")
    tool.seen["now"] = tool.context(open_pain={"T1": {"date": DAY, "text": "hips hurt, sharp pain"}})
    mod = importlib.import_module("mcp.tools_mobility")
    mod.lifting_day_session(DAY, None, store=False)
    assert not any("STATE#profile" in sk for _, sk in tool.table.rows)  # a preview keeps nothing
    mod.lifting_day_session(DAY, None, store=True)
    tool.seen["now"] = tool.context()
    assert tool(action="profile")["feels"]["hips"]["kind"] == "pain"
    assert tool(action="plan", date=DAY, kind="upper")["replanned"][0]["old_session_id"] == old["session_id"]
    assert "replanned" not in tool(action="plan", date=DAY, kind="upper")


def test_everything_hurt_holds_everything_out(tool):
    plan = tool(action="plan", date=DAY, kind="hips")
    out = tool(action="log", session_id=plan["session_id"], as_planned=True, felt={"all": "pain"})
    assert sorted(out["held_out_for_pain"]) == sorted(p["pose_id"] for p in plan["poses"]) == tool(action="profile")["cannot_yet"]


def test_pain_is_only_cleared_by_settled(tool):
    tool(action="profile", feels={"hips": "pain"})
    for softer in ("tight", "sore", "less sore"):
        assert "settled" in tool(action="profile", feels={"hips": softer})["error"]
    assert tool(action="profile")["feels"]["hips"]["kind"] == "pain"
    tool(action="profile", feels={"hips": "settled"})
    assert tool(action="profile", feels={"hips": "tight"})["kept_out_by_pain"] == []


def test_settling_covers_the_notes_already_written_today(tool):
    note = {"T1": {"date": DAY, "text": "knee pain, sharp"}}
    tool.seen["now"] = tool.context(open_pain=note)
    tool(action="plan", date=DAY)
    tool(action="profile", feels={"knees": "settled"})
    assert "replanned" not in tool(action="plan", date=DAY) and tool(action="profile")["kept_out_by_pain"] == []
    tool.seen["now"] = tool.context(open_pain={**note, "T2": {"date": DAY, "text": "sharp knee pain again"}})
    tool(action="plan", date=DAY)
    assert tool(action="profile")["kept_out_by_pain"]


def test_less_tight_never_restarts_the_week(tool, monkeypatch):
    tool(action="profile", feels={"hips": "tight"})
    monkeypatch.setattr("mcp.tools_mobility.pacific_today", lambda: "2027-01-05")
    assert tool(action="profile", feels={"hips": "less tight"})["feels"]["hips"]["since"] == DAY


def test_area_names_and_region_order_make_no_difference(tool):
    first = tool(action="plan", date=DAY, regions=["hips", "calves_ankles"])
    assert tool(action="plan", date=DAY, regions=["calves_ankles", "hips"])["session_id"] == first["session_id"]
    tool(action="profile", feels={"ankles": "tight"})
    assert tool(action="plan", date=DAY, regions=["hips", "calves_ankles"])["session_id"] != first["session_id"]


def test_what_could_not_be_read_is_said_wherever_a_session_is_made(tool):
    tool(action="plan", date=DAY, kind="hips")
    tool.seen["now"] = tool.context(problems=("The lifting record could not be read",))
    mod = importlib.import_module("mcp.tools_mobility")
    assert mod.lifting_day_session(DAY, None, store=True)["not_known"]
    assert all(o["session"]["not_known"] for o in tool(action="profile", feels={"hips": "pain"})["replanned"])


def test_many_open_sessions_take_one_read_of_the_record(tool, monkeypatch):
    for day in range(1, 8):
        tool(action="plan", date=f"2027-01-0{day}", kind="hips")
    reads = []
    monkeypatch.setattr("mcp.mobility_context.read", lambda day: reads.append(day) or tool.context())
    assert len(tool(action="profile", feels={"hips": "pain"})["replanned"]) == 7 and len(reads) <= 2


def test_a_far_off_plan_does_not_pretend_to_know_the_cardio_before_it(tool):
    assert any("too far ahead" in w for w in tool(action="plan", date="2027-01-08")["why"])


def test_a_row_from_the_first_release_still_reads(tool):
    plan = tool(action="plan", date=DAY, kind="hips")
    tool(action="log", session_id=plan["session_id"], as_planned=True)
    row = next(r for (_, sk), r in tool.table.rows.items() if "#DONE#" in sk)
    for gone in ("minutes",):
        del row[gone]
    assert "error" not in tool(action="plan", date="2026-12-31") and tool(action="history")["minutes_7_days"]
