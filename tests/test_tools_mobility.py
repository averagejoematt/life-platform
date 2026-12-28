"""manage_mobility: plan, log, history, profile."""

import importlib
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

    def call(**args):
        return mod.tool_manage_mobility(args)

    call.table = table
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
        return tool(action="log", result_code=ran(url, started=f"2026-12-31T04:{minute}:00.000Z", **kw))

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
