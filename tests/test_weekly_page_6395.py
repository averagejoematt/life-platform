"""tests/test_weekly_page_6395.py — the one weekly page and its one coach generation, built dark (#6395).

Owner ruling 2026-11-29 (gate 3 batch 2). Held here, with synthetic values only (no reading from any real week):

  * THE PAGE (``emails.weekly_page``): the block order; which blocks are left out and when; the words the Sunday
    email printed every week are gone from this variant; a 400-word CEILING enforced by dropping whole coach
    paragraphs, never by cutting one; one line for the silent coaches;
  * WHO SPEAKS (``coach.weekly_coach_read``): a coach with no changed measure produces no prose, by code: it is not
    in the prompt, a paragraph returned for it is refused, and a week where nobody speaks makes no model call;
  * THE SCREENS: an uncited number, a medical claim, a banned term, an over-long paragraph, a paragraph naming no
    figure, a failed or unreachable judge each WITHHOLD the paragraph; the read side screens the stored words again;
  * WHAT IT NEVER WRITES: one row, ``COACH#weekly_read``; no prediction, ask, output or state row;
  * DARK: both switches ship exactly False and fail dark; with them off the Sunday "what changed" email and the
    Saturday review's compact render are byte-for-byte what main sends (golden digests), and the coach-read door
    returns before any read or call;
  * PRIVATE: nothing that serves the public reads the row.

No test reaches AWS, a model or a clock for an asserted value: every client is a fake and every day is passed in.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import sys
from pathlib import Path

import pytest

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("AWS_REGION", "us-west-2")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("EMAIL_RECIPIENT", "owner@example.invalid")
os.environ.setdefault("EMAIL_SENDER", "platform@example.invalid")
os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AI_VALIDATOR_AUTOLOAD", "off")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "lambdas") not in sys.path:
    sys.path.insert(0, str(ROOT / "lambdas"))

from coach import weekly_coach_read as wcr  # noqa: E402
from common import outbound_trial as ot  # noqa: E402
from emails import (  # noqa: E402
    nutrition_review_compact as nrc,
    sunday_what_changed as swc,
    weekly_page as wp,
    weekly_what_changed_send as wws,
)

COMMITTED_DARK = dict(ot.DARK)  # captured at import, before any fixture touches it

# ── synthetic weeks ─────────────────────────────────────────────────────────────────────────────

DATES = {"this_start": "2026-03-01", "this_end": "2026-03-07", "prior_start": "2026-02-22", "prior_end": "2026-02-28"}
TODAY = "2026-03-08"


def _week(weight=200.4, recovery=61, hrv=50.5, rhr=57, sleep=7.4, lifts=4, steps=9100, kcal=2100, protein=150, habits=80, days=5):
    return {
        "withings": {"weight_avg": weight},
        "whoop": {"recovery_avg": recovery, "hrv_avg": hrv, "rhr_avg": rhr},
        "sleep": {"duration_avg_hrs": sleep},
        "mf_workouts": {"workout_count": lifts},
        "apple": {"steps_avg": steps},
        "macrofactor": {"calories_avg": kcal, "protein_avg_g": protein, "days_logged": days},
        "habitify": {"mvp_avg_pct": habits},
    }


#: weight, recovery and lifting change; the other seven hold. Sleep and training speak; nutrition and mind do not.
THIS = _week()
PRIOR = _week(weight=202.0, recovery=52, hrv=49.5, sleep=7.3, lifts=3, steps=8900, kcal=2080, protein=148, habits=78)
DATA = {"this": THIS, "prior": PRIOR, "dates": DATES}
ADVICE = {"readable": True, "decisions_this_week": 1, "decisions_last_week": 0, "ask_answers_this_week": {}, "open_decision": None}

SLEEP_P = (
    "Recovery averaged 61% this week against 52% last week, while sleep held at 7.4 h. I read that as a steadier week, not a new level yet."
)
TRAIN_P = "You lifted 4 times this week, up from 3 last week, and weight went from 202.0 lb to 200.4 lb. One week does not make a trend."
SLEEP_ASK = "Keep the same lights-out time next week."
TRAIN_ASK = "Hold the fourth session next week."


def _model_json(*contribs):
    return json.dumps({"contributions": [{"coach_id": c, "paragraph": p, "ask": a} for c, p, a in contribs]})


class FakeInvoke:
    """Stands in for ``bedrock_client.invoke``: returns one canned Messages response and records every body."""

    def __init__(self, text):
        self.text, self.bodies = text, []

    def __call__(self, body, model_name=None):
        self.bodies.append(body)
        return {"content": [{"type": "text", "text": self.text}], "usage": {"input_tokens": 1000, "output_tokens": 200}}


class FakeTable:
    def __init__(self, item=None):
        self.puts, self.item = [], item

    def put_item(self, Item=None, **_kw):
        self.puts.append(Item)

    def get_item(self, Key=None, **_kw):
        return {"Item": self.item} if self.item and (Key["pk"], Key["sk"]) == (self.item["pk"], self.item["sk"]) else {}


def _pass(*_a, **_k):
    return {"passed": True, "score": 88}


def _specs(coach_id):
    return {"display_name": {"sleep_coach": "Coach S", "physical_coach": "Coach P"}.get(coach_id, coach_id), "domain": "test"}


def _run(text, judge=_pass, **kw):
    inv, table = FakeInvoke(text), FakeTable()
    out = wcr.run(DATA, table=table, today=TODAY, invoke=inv, judge=judge, allow=lambda f: True, load_spec=_specs, **kw)
    return out, inv, table


GOOD = _model_json(("sleep_coach", SLEEP_P, SLEEP_ASK), ("physical_coach", TRAIN_P, TRAIN_ASK))


def _coach_read(**over):
    out, _inv, _t = _run(GOOD)
    read = wcr.for_page(out["row"])
    read.update(over)
    return read


# ── the page ────────────────────────────────────────────────────────────────────────────────────


def test_the_page_and_the_sunday_email_agree_on_what_changed():
    """One set of thresholds: ``classify`` and the Sunday email's ``compare`` put every measure in the same place,
    with the same line. Mutation: change a threshold in classify (e.g. ``>`` for ``>=``) and the sets diverge."""
    for this, prior in ((THIS, PRIOR), (_week(), _week()), ({}, PRIOR), (THIS, {}), (_week(weight=201.0), _week(weight=202.0))):
        rows, cmp_ = wp.classify(this, prior), swc.compare(this, prior)
        assert [r["line"] for r in rows if r["state"] == "changed"] == cmp_["changed"]
        assert [r["line"] for r in rows if r["state"] == "steady"] == cmp_["unchanged"]
        assert [r["line"] for r in rows if r["state"] == "unknown"] == cmp_["unknown"]


def test_blocks_come_in_order_and_each_is_left_out_when_it_has_nothing():
    page = wp.build(DATA, ADVICE, _coach_read(), week_number=3)
    assert list(page["sections"]) == [
        "NEEDS YOU",
        "WHAT CHANGED",
        "HELD STEADY",
        "NOT KNOWN",
        "WHAT TO DO DIFFERENTLY",
        "THE COACHES",
        "A CHAPTER?",
    ]
    s = page["sections"]
    assert s["NEEDS YOU"] == [wp.NOTHING_NEEDS_YOU]
    assert len(s["WHAT CHANGED"]) == 3 and s["WHAT CHANGED"][0].startswith("Weight (weekly mean): 202.0 lb → 200.4 lb")
    assert s["HELD STEADY"] == ["HRV, resting heart rate, sleep, steps, food logged, protein logged and essential habits."]
    assert s["NOT KNOWN"] == ["Food was logged on 5 of 7 days. Whether everything eaten was logged is not known."]
    assert s["WHAT TO DO DIFFERENTLY"] == [f"{SLEEP_ASK} (Coach S, sleep)", f"{TRAIN_ASK} (Coach P, training)"]
    assert s["THE COACHES"][:2] == [f"Coach S, sleep: {SLEEP_P}", f"Coach P, training: {TRAIN_P}"]
    assert s["A CHAPTER?"] == [wp.CHAPTER_LINE]
    assert page["subject"] == "Week 3: 3 measures changed; nothing needs you"
    assert page["text"].startswith("Week 3 · Mar 1 – Mar 7\n") and "Compared with Feb 22 – Feb 28." in page["text"]
    # the text and the HTML carry the same lines
    for lines in s.values():
        for ln in lines:
            assert ln in page["text"] and __import__("html").escape(ln) in page["html"]

    # nothing steady, nothing unknown, no ask, no coach read: those blocks are absent, never printed empty
    all_moved = {"this": _week(days=7), "prior": _week(190, 40, 40, 50, 6, 1, 4000, 1500, 90, 40), "dates": DATES}
    all_moved["this"]["macrofactor"].pop("days_logged")
    bare = wp.build(all_moved, ADVICE, None)
    assert list(bare["sections"]) == ["NEEDS YOU", "WHAT CHANGED", "THE COACHES", "A CHAPTER?"]
    assert bare["sections"]["THE COACHES"] == [wp.NO_COACH_READ]
    quiet = wp.build({"this": _week(), "prior": _week(), "dates": DATES}, ADVICE, _coach_read(contributions=[]))
    assert quiet["sections"]["WHAT CHANGED"] == ["Nothing moved past its threshold this week."]
    assert "WHAT TO DO DIFFERENTLY" not in quiet["sections"]
    # a read stored for another week is not shown as this week's
    assert wp.build(DATA, ADVICE, _coach_read(week_end="2026-02-28"))["sections"]["THE COACHES"] == [wp.NO_COACH_READ]


def test_needs_you_reads_the_same_record_as_the_sunday_email_and_names_no_tool():
    od = {**ADVICE, "open_decision": {"coach_id": "sleep_coach", "ask_id": "ask_7", "since": "2026-03-02"}}
    page = wp.build(DATA, od, None, needs_you=["A draft is waiting."])
    assert page["sections"]["NEEDS YOU"] == [
        "You marked a sleep coach ask (ask_7) 'not yet decided' on Mar 2. Decide: act on it or decline it.",
        "A draft is waiting.",
    ]
    assert page["subject"].endswith("2 things need you")
    unreadable = wp.build(DATA, {"readable": False}, None)["sections"]["NEEDS YOU"]
    assert unreadable == ["Your recorded decisions could not be read this week, so an open one may be missing here."]
    many = wp.build(DATA, ADVICE, None, needs_you=[f"item {i}" for i in range(9)])["sections"]["NEEDS YOU"]
    assert len(many) == wp.MAX_NEEDS_YOU + 1 and many[-1] == "And 4 more."


def test_the_dead_strings_of_the_sunday_email_are_not_in_this_variant():
    """before-state 2 §5: the stale trial footer, the ADVICE STATUS lines that never change, tool names in reader copy."""
    od = {**ADVICE, "open_decision": {"coach_id": "sleep_coach", "ask_id": "ask_7", "since": "2026-03-02"}}
    text = wp.build(DATA, od, _coach_read(), week_number=3)["text"]
    old = swc.build(DATA, od, week_number=3)["text"]
    for dead in ("two-week trial", "ADVICE STATUS", "Morning Brief recommendations", "log_advice_link", "get_decisions", "Claude session"):
        assert dead in old, f"{dead!r} is no longer in the Sunday email: this check lost its control"
        assert dead not in text
    assert not re.search(r"\b(get|log|manage)_[a-z_]+\b", text), "a tool name reached reader copy"


def test_the_page_never_passes_400_words_and_never_cuts_a_paragraph():
    """The ceiling is a budget: over it, whole coach paragraphs go (fewest changed measures first) and are named.
    Mutation: remove the ``while words(text) > MAX_WORDS`` loop and the adversarial page below is ~560 words."""
    long_p = " ".join(["steady"] * 59) + " 7."
    contribs = [
        {"coach_id": c, "domain": d, "name": f"Coach {d}", "paragraph": long_p, "ask": " ".join(["act"] * 20) + ".", "changed": n}
        for c, d, n in (
            ("sleep_coach", "sleep", 4),
            ("nutrition_coach", "nutrition", 2),
            ("physical_coach", "training", 3),
            ("mind_coach", "mind", 1),
        )
    ]
    read = {"week_end": DATES["this_end"], "contributions": contribs, "silent": ["glucose", "labs", "exploration"], "withheld": []}
    all_moved = {"this": _week(), "prior": _week(190, 40, 40, 50, 6, 1, 4000, 1500, 90, 40), "dates": DATES}
    worst = wp.build(all_moved, ADVICE, read, week_number=3, needs_you=[" ".join(["waiting"] * 80)] * 9)
    assert worst["words"] <= wp.MAX_WORDS and wp.words(worst["text"]) == worst["words"]
    assert worst["dropped_for_length"][:2] == ["mind_coach", "nutrition_coach"], "the least-changed coach goes first"
    shown = [ln for ln in worst["sections"]["THE COACHES"] if ln.startswith("Coach ")]
    assert all(ln.endswith(long_p) for ln in shown), "a paragraph was cut instead of dropped whole"
    assert any(ln.startswith("Left out to keep this page short:") for ln in worst["sections"]["THE COACHES"])
    # a dropped coach's ask goes with it: no ask on the page without its paragraph
    for ask in worst["sections"].get("WHAT TO DO DIFFERENTLY", []):
        assert any(f"Coach {ask.split(', ')[-1].rstrip(')')}," in ln for ln in shown)
    # an ordinary week is far under the ceiling and drops nothing
    normal = wp.build(DATA, ADVICE, _coach_read(), week_number=3)
    assert normal["words"] < 250 and normal["dropped_for_length"] == []


# ── who speaks ──────────────────────────────────────────────────────────────────────────────────


def test_a_coach_speaks_only_when_one_of_its_measures_changed_and_the_rest_are_named_on_one_line():
    plan = wcr.plan(wp.classify(THIS, PRIOR), wp.food_note(THIS))
    assert [s["coach_id"] for s in plan["speaking"]] == ["sleep_coach", "physical_coach"]
    assert plan["silent"] == ["nutrition", "mind", "glucose", "labs", "exploration"]
    assert plan["speaking"][0]["changed"] == ["recovery"] and plan["speaking"][1]["changed"] == ["weight", "lifting"]
    # every measure of the Sunday email belongs to exactly one coach
    owned = [k for _d, _c, keys in wcr.DOMAINS for k in keys]
    assert sorted(owned) == sorted(m[0] for m in swc.METRICS) and len(set(owned)) == len(owned)

    out, inv, _t = _run(GOOD)
    system, user = inv.bodies[0]["system"], inv.bodies[0]["messages"][0]["content"]
    for silent in ("nutrition_coach", "mind_coach", "glucose_coach", "labs_coach", "explorer_coach"):
        assert silent not in system and silent not in user, f"{silent} was put in front of the model"
    assert "Protein logged" not in user and "Essential habits" not in user, "a silent coach's facts reached the prompt"
    page = wp.build(DATA, ADVICE, wcr.for_page(out["row"]))
    silent_lines = [ln for ln in page["sections"]["THE COACHES"] if ln.startswith("Silent this week")]
    assert silent_lines == ["Silent this week: nutrition, mind, glucose, labs and exploration."]


def test_a_coach_with_no_change_produces_no_prose_even_when_the_model_writes_some():
    """The rule is in code, not the prompt. Mutation: drop the ``cid not in asked`` branch and the nutrition paragraph ships."""
    sneaked = _model_json(
        ("sleep_coach", SLEEP_P, ""), ("nutrition_coach", "Protein averaged 150 g this week.", ""), ("sleep_coach", SLEEP_P, "")
    )
    out, _inv, _t = _run(sneaked)
    row = out["row"]
    assert [c["coach_id"] for c in row["contributions"]] == ["sleep_coach"]
    reasons = {(w["coach_id"], tuple(w["reasons"])) for w in row["withheld"]}
    assert ("nutrition_coach", ("not_asked_to_speak",)) in reasons and ("sleep_coach", ("not_asked_to_speak",)) in reasons
    assert ("physical_coach", ("no_paragraph_returned",)) in reasons


def test_a_week_where_nobody_speaks_makes_no_model_call():
    inv, table = FakeInvoke(GOOD), FakeTable()
    flat = {"this": _week(), "prior": _week(), "dates": DATES}
    out = wcr.run(flat, table=table, today=TODAY, invoke=inv, judge=lambda *a, **k: pytest.fail("judge called"), allow=lambda f: True)
    assert out["status"] == "written" and inv.bodies == [] and out["generation_calls"] == 0
    assert table.puts[0]["contributions"] == [] and len(table.puts[0]["silent"]) == len(wcr.DOMAINS)
    for unreadable in ("[AI_UNAVAILABLE]", "", "not json {", '{"contributions": []}'):
        out, _inv, t = _run(unreadable)
        assert out["status"] == "no_drafts" and t.puts == [], "an outage must not be stored as 'every coach was withheld'"
    paused = wcr.run(DATA, table=table, today=TODAY, invoke=inv, allow=lambda f: False)
    assert paused == {"status": "paused", "feature": "coach_narrative"} and inv.bodies == [], "the budget is asked before any call"


# ── the screens ─────────────────────────────────────────────────────────────────────────────────


def test_each_screen_withholds_the_paragraph_it_exists_for():
    facts = wcr.plan(wp.classify(THIS, PRIOR))["speaking"][0]["facts"]
    assert wcr.screen(SLEEP_P, facts) == []
    cases = {
        "uncited_number:63": "Recovery averaged 63% this week against 52% last week.",  # 63 is in nobody's facts
        "uncited_number:200.4": "Recovery averaged 61% this week and weight was 200.4 lb.",  # another coach's figure
        "no_figure_named": "Recovery rose this week and sleep held, which I read as a steadier week.",
        "medical_claim:medication": "Recovery averaged 61% this week, so ask your doctor to lower your blood pressure medication dose.",
        "banned_term": "Recovery averaged 61% this week; the mechanistic story is unclear.",
        f"over_{wcr.MAX_PARAGRAPH_WORDS}_words": "Recovery averaged 61% this week. " + " ".join(["more"] * 70),
        "empty": "   ",
    }
    for reason, text in cases.items():
        assert reason in wcr.screen(text, facts), f"{reason} did not fire on {text[:50]!r}: {wcr.screen(text, facts)}"

    # one bad paragraph is withheld; the good one beside it still ships; the page names the withheld domain only
    mixed = _model_json(("sleep_coach", cases["uncited_number:63"], ""), ("physical_coach", TRAIN_P, TRAIN_ASK))
    out, _inv, _t = _run(mixed)
    row = out["row"]
    assert [c["coach_id"] for c in row["contributions"]] == ["physical_coach"]
    assert row["withheld"] == [
        {"coach_id": "sleep_coach", "domain": "sleep", "reasons": ["uncited_number:63", "grounding:fabricated_number"]}
    ]
    assert cases["uncited_number:63"] not in json.dumps(row, default=str), "the withheld words were stored"
    page = wp.build(DATA, ADVICE, wcr.for_page(row))
    assert "Withheld by a check: sleep." in page["sections"]["THE COACHES"] and "63%" not in page["text"]


def test_an_ask_is_one_grounded_action_or_it_is_dropped_and_the_paragraph_stands():
    facts = wcr.plan(wp.classify(THIS, PRIOR))["speaking"][1]["facts"]
    assert wcr.screen_ask(TRAIN_ASK, facts) == [] and wcr.screen_ask("", facts) == []
    assert "ask_uncited_number:6" in wcr.screen_ask("Lift 6 times next week.", facts)
    assert "ask_medical_claim:medication" in wcr.screen_ask("Ask about changing your medication dose.", facts)
    assert any(r.startswith("ask_over_") for r in wcr.screen_ask(" ".join(["walk"] * 30) + ".", facts))
    out, _inv, _t = _run(_model_json(("physical_coach", TRAIN_P, "Lift 6 times next week.")))
    kept = out["row"]["contributions"][0]
    assert kept["paragraph"] == TRAIN_P and kept["ask"] == "" and kept["ask_dropped"] == ["ask_uncited_number:6"]
    page = wp.build(DATA, ADVICE, wcr.for_page(out["row"]))
    assert "WHAT TO DO DIFFERENTLY" not in page["sections"], "an ask that failed its screen reached the page"


def test_the_quality_gate_judge_withholds_and_an_unreachable_judge_never_passes():
    seen = []

    def judge(coach_id, text, spec, facts, others, today):
        seen.append((coach_id, sorted(others)))
        if coach_id == "sleep_coach":
            return {"passed": False, "score": 41}
        raise RuntimeError("judge unreachable")

    out, _inv, _t = _run(GOOD, judge=judge)
    row = out["row"]
    assert row["contributions"] == [] and out["judge_calls"] == 2 and out["generation_calls"] == 1
    assert seen == [("sleep_coach", ["physical_coach"]), ("physical_coach", ["sleep_coach"])], "each is judged beside the others"
    assert [(w["coach_id"], w["reasons"]) for w in row["withheld"]] == [
        ("sleep_coach", ["quality_gate"]),
        ("physical_coach", ["quality_gate"]),
    ]
    # the default judge is the EXISTING gate, in-process: same module, same function, the grounding verdict attached
    import inspect

    src = inspect.getsource(wcr.default_judge)
    assert "coach_quality_gate" in src and "_run_quality_gate" in src and "_number_grounding_report" in src
    assert inspect.signature(wcr.run).parameters["judge"].default is wcr.default_judge


def test_the_read_side_screens_the_stored_words_again():
    out, _inv, _t = _run(GOOD)
    row = json.loads(json.dumps(out["row"], default=str))
    row["contributions"][0]["paragraph"] = "Recovery averaged 61% this week; your LDL cholesterol result is a risk above 130."
    row["contributions"][1]["ask"] = "Ask about changing your medication dose."
    read = wcr.for_page(row)
    assert [c["coach_id"] for c in read["contributions"]] == ["physical_coach"] and read["contributions"][0]["ask"] == ""
    assert read["withheld"] == ["sleep"]
    table = FakeTable({**row, "pk": wcr.PK, "sk": wcr.sk_for(DATES["this_end"])})
    assert wcr.read(table, DATES["this_end"])["withheld"] == ["sleep"] and wcr.read(table, "2026-02-28") is None
    assert wcr.for_page(None) is None and wcr.for_page({}) is None


def test_one_generation_call_and_one_row_and_nothing_in_the_prediction_ledger():
    out, inv, table = _run(GOOD)
    assert out["status"] == "written" and len(inv.bodies) == 1, "ONE generation call for every speaking coach"
    assert out["input_tokens"] == 1000 and out["output_tokens"] == 200 and out["cost_usd"] > 0
    assert len(table.puts) == 1
    row = table.puts[0]
    assert (row["pk"], row["sk"]) == ("COACH#weekly_read", "WEEK#2026-03-07")
    assert row["week_start"] == "2026-03-01" and set(row["facts_shown"]) == {"sleep_coach", "physical_coach"}
    assert sorted(row["provenance"]["families"]) == ["apple_health", "hevy", "persona", "whoop", "withings"]  # every fact shown
    _dry, _i, dry_table = _run(GOOD, persist=False)
    assert _dry["status"] == "dry_run" and dry_table.puts == []
    # the module holds no writer or invoker for the narrative-era rows: the ledger stays where it is produced today
    src = (ROOT / "lambdas" / "coach" / "weekly_coach_read.py").read_text(encoding="utf-8")
    code = "\n".join(ln for ln in src.split('"""', 2)[2].splitlines() if not ln.strip().startswith("#"))
    for forbidden in (
        "PREDICTION#",
        "COMMITMENT#",
        "OUTPUT#",
        "THREAD#",
        "coach-state-updater",
        "prediction_emission",
        "record_output",
        ".invoke(",
    ):
        assert forbidden not in code, f"weekly_coach_read reaches {forbidden}"
    from ai import model_routing

    assert model_routing._tier_of(wcr.ROUTE) == model_routing.NARRATIVE, "narrative text runs on the narrative tier"


# ── dark ────────────────────────────────────────────────────────────────────────────────────────


def test_both_switches_ship_dark_and_only_an_exact_true_turns_one_on(monkeypatch):
    assert COMMITTED_DARK == {ot.WEEKLY_PAGE: False, ot.WEEKLY_COACH_READ: False} and set(ot.DARK_ITEMS) == set(COMMITTED_DARK)
    assert not set(ot.DARK_ITEMS) & set(ot.ITEMS), "a built-dark item must never sit on the consolidation switchboard"
    for bad in ("<missing>", None, 1, "true", "True", "on", [1], {"a": 1}, 1.0):
        for item in ot.DARK_ITEMS:
            trial = dict(COMMITTED_DARK)
            if bad == "<missing>":
                del trial[item]
            else:
                trial[item] = bad
            monkeypatch.setattr(ot, "DARK", trial)
            assert ot.is_live(item) is False, f"{item}={bad!r} started a send"
    monkeypatch.setattr(ot, "DARK", {ot.WEEKLY_PAGE: True, ot.WEEKLY_COACH_READ: False})
    assert ot.is_live(ot.WEEKLY_PAGE) is True and ot.is_live(ot.WEEKLY_COACH_READ) is False
    with pytest.raises(KeyError):
        ot.is_live("weekly_pgae")
    with pytest.raises(KeyError):
        ot.is_live(ot.SUNDAY_WHAT_CHANGED)


# Digests of what main renders for the synthetic week above (computed on origin/main before this change).
GOLDEN_SUNDAY = {
    "subject": "6ca86e511bc95aae6922339e744a73cc23b918688929e6641755185d608dd07b",
    "text": "36c675a14a4544fc45e37859d91b33656ced90ed0e4e0d42f7d8e8d18df434bb",
    "html": "f7c358d6f817c64c39aa6b0e24f710771208d138ccd7529e77b9e112586f6a79",
}
GOLDEN_SATURDAY = "93344c0f89c4a4c86dc62e4cd205b600b1acfad93c33b3841d8770824071d7fb"


def _sha(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _saturday_html():
    days = [{"date": f"2026-03-0{i}", "completeness": "complete"} for i in (1, 2, 3)] + [{"date": "2026-03-04", "completeness": "partial"}]
    week = nrc.week_line(days, {"avg_calories": 2100, "avg_protein_g": 150}, DATES, {"partial": "partly logged"}, "2026-03-06")
    return nrc.build(
        week_text=week,
        titration_html="<div>the coming week's card</div>",
        menu_html="<div>THE MENU AHEAD</div>",
        priorities=["One synthetic priority.", "A second one."],
        panel_state="ok",
        dates=DATES,
    )


class _Sent(list):
    def __call__(self, ses, dry, **kw):
        self.append(kw)
        return {"MessageId": "m"}


def _send(monkeypatch, table):
    sent = _Sent()
    monkeypatch.setattr(wws, "guarded_send_email", sent)
    monkeypatch.setattr(wws.advice_status, "read", lambda *a, **k: dict(ADVICE))
    monkeypatch.setattr(wws, "week_number", lambda _end: 3)
    resp = wws.send(
        False,
        "week:2026-W10",
        gather=lambda: (DATA, {}),
        table=table,
        ses=object(),
        sender="platform@example.invalid",
        recipient="owner@example.invalid",
        user_id="matthew",
        record=lambda *a: None,
        ledger_name="weekly_digest",
        log=lambda _m: None,
    )
    assert resp["statusCode"] == 200 and len(sent) == 1
    return sent[0]


def test_with_the_switches_off_the_sunday_email_and_the_saturday_review_are_byte_for_byte_unchanged(monkeypatch):
    """GOLDEN. The digests were taken from main's renderers; the switch-off send carries exactly those bytes, and
    turning the weekly page on changes nothing about the Saturday render (it reads neither switch)."""
    email = swc.build(DATA, ADVICE, week_number=3)
    assert {k: _sha(email[k]) for k in GOLDEN_SUNDAY} == GOLDEN_SUNDAY, "the Sunday 'what changed' email changed"
    assert _sha(_saturday_html()) == GOLDEN_SATURDAY, "the Saturday review's compact render changed"

    assert ot.DARK == COMMITTED_DARK
    msg = _send(monkeypatch, FakeTable())
    simple = msg["Content"]["Simple"]
    assert _sha(simple["Subject"]["Data"]) == GOLDEN_SUNDAY["subject"]
    assert _sha(simple["Body"]["Text"]["Data"]) == GOLDEN_SUNDAY["text"] and _sha(simple["Body"]["Html"]["Data"]) == GOLDEN_SUNDAY["html"]
    assert msg["EmailTags"] == [{"Name": "message_type", "Value": "weekly_what_changed"}]

    # cut-over of the page alone: the Sunday slot sends the page (reading the stored coach row); Saturday is untouched
    out, _inv, _t = _run(GOOD)
    stored = {**json.loads(json.dumps(out["row"], default=str)), "pk": wcr.PK, "sk": wcr.sk_for(DATES["this_end"])}
    monkeypatch.setattr(ot, "DARK", {ot.WEEKLY_PAGE: True, ot.WEEKLY_COACH_READ: False})
    page = _send(monkeypatch, FakeTable(stored))
    body = page["Content"]["Simple"]["Body"]["Text"]["Data"]
    assert "HELD STEADY" in body and f"Coach S, sleep: {SLEEP_P}" in body and "ADVICE STATUS" not in body
    assert page["EmailTags"] == [{"Name": "message_type", "Value": "weekly_page"}]
    assert _sha(_saturday_html()) == GOLDEN_SATURDAY
    for mod in ("nutrition_review_lambda.py", "nutrition_review_compact.py", "sunday_what_changed.py"):
        src = (ROOT / "lambdas" / "emails" / mod).read_text(encoding="utf-8")
        assert "is_live" not in src and "weekly_page" not in src and "DARK" not in src, f"{mod} reads the new switch"


def test_the_coach_read_door_is_dark_before_any_read_or_call(monkeypatch):
    from emails import weekly_digest_lambda as wd

    assert wws.is_coach_read({"mode": "weekly_coach_read"}) and not wws.is_coach_read({}) and not wws.is_coach_read(None)
    monkeypatch.setattr(wd, "gather_all", lambda: pytest.fail("a dark door read the week"))
    monkeypatch.setattr(wd.send_ledger, "should_skip_replay", lambda *a, **k: pytest.fail("the door fell through to the send path"))
    monkeypatch.setattr(wcr, "run", lambda *a, **k: pytest.fail("a dark door ran the generation"))
    assert ot.DARK == COMMITTED_DARK
    resp = wd.lambda_handler({"mode": "weekly_coach_read"}, None)
    assert resp == {"statusCode": 200, "body": "Weekly coach read is dark — nothing generated."}

    # cut over: the door gathers once, runs the generation, and answers with counts, never the words
    calls = []
    monkeypatch.setattr(ot, "DARK", {ot.WEEKLY_PAGE: False, ot.WEEKLY_COACH_READ: True})
    monkeypatch.setattr(wd, "gather_all", lambda: (DATA, {}))
    monkeypatch.setattr(
        wcr, "run", lambda data, **k: calls.append(k) or {"status": "written", "row": {"contributions": [SLEEP_P]}, "cost_usd": 0.01}
    )
    lines = []
    resp = wws.coach_read({"mode": "weekly_coach_read", "dry_run": True}, gather=wd.gather_all, table=object(), log=lines.append)
    assert resp == {"statusCode": 200, "body": "Weekly coach read: written"} and calls[0]["persist"] is False
    assert SLEEP_P not in "".join(lines), "the coaches' words reached the log"


# premerge-gate: 6395: an rglob sweep of the public tree (lambdas/web, mcp, www/src, site) for any reader of the private weekly coach row — a route, tool or page that starts serving it must red BEFORE merge.
def test_nothing_public_reads_the_weekly_page_or_its_coach_row():
    """Owner: "explicit separation between private content and any public weekly page". No public weekly page is
    built here, and the generation module has exactly one importer: the Sunday sender."""
    needles = ("weekly_coach_read", "COACH#weekly_read", "weekly_page")
    offenders = []
    for base, pattern in (("lambdas/web", "*.py"), ("mcp", "*.py"), ("www/src", "*"), ("site", "*.html"), ("site", "*.js")):
        root = ROOT / base
        if not root.is_dir():
            continue
        for path in root.rglob(pattern):
            if not path.is_file() or path.suffix in (".png", ".jpg", ".woff2", ".ico", ".webp", ".mp3", ".mp4"):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            offenders += [f"{path.relative_to(ROOT)}: {n}" for n in needles if n in text]
    assert offenders == [], offenders
    importers = set()
    for p in (ROOT / "lambdas").rglob("*.py"):
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, (ast.Import, ast.ImportFrom)) else []
            module = getattr(node, "module", "") or ""
            if "weekly_coach_read" in names or module.endswith("weekly_coach_read") or any(n.endswith("weekly_coach_read") for n in names):
                importers.add(str(p.relative_to(ROOT)))
    assert importers == {"lambdas/emails/weekly_what_changed_send.py"}, importers
