"""tests/test_weekly_assessment_6395.py — the ONE integrated weekly assessment, built dark (#6395).

Owner decision 2026-11-29 (option D, weekly): one integrated cross-domain assessment by one model call over the
shared week-scope evidence package, deterministic checks, one bounded retry, the rule-based weekly as fallback.
Held here, with synthetic values only (the evidence package's own shifted-date fixtures):

  * each deterministic check with a failing example — including a numerically correct sentence that reverses a
    relationship (the study's real failure) and a number that IS in the package but not in the item cited for it;
  * the fallback on each trigger, and that it is always computed;
  * the history item is honoured (`communicate`) and "said" is persisted only when a weekly is actually sent;
  * the output and the mail have no coach names and no per-domain sections, and nothing is truncated;
  * with the switch off the Sunday email is byte-for-byte what main sends (golden digests);
  * the route table is unchanged for every existing workload;
  * nothing that serves the public reads the row or the modules.

No test reaches AWS, a model or a clock for an asserted value.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("AWS_REGION", "us-west-2")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("EMAIL_RECIPIENT", "owner@example.invalid")
os.environ.setdefault("EMAIL_SENDER", "platform@example.invalid")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "lambdas", ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from ai import model_routing  # noqa: E402
from common import outbound_trial as ot  # noqa: E402
from emails import sunday_what_changed as swc, weekly_assessment_mail as wam, weekly_what_changed_send as wws  # noqa: E402
from intelligence import evidence_package as ep, evidence_render as er, weekly_assessment as wa  # noqa: E402
from test_evidence_render_6395 import T, everything_package, everything_rows  # noqa: E402

COMMITTED_DARK = dict(ot.DARK)  # captured at import, before any fixture touches it
PT = T.PT


# ── synthetic packages ──────────────────────────────────────────────────────────────────────────
def related_rows() -> dict:
    """A quiet record in which calories and next-morning weight change move together (a supported relationship)."""
    rows = T.make_rows()
    for r in rows["macrofactor"]:
        day = dt.date.fromisoformat(r["sk"][5:])
        nxt = next((w for w in rows["withings"] if w["sk"] == f"DATE#{(day + dt.timedelta(days=1)).isoformat()}"), None)
        if nxt:
            nxt["weight_lbs"] += (r["total_calories_kcal"] - 2100) / 150.0
    return rows


def quiet_package(said: tuple = ()) -> dict:
    return T.build(related_rows(), T.LAST, "week", said=said)


def thin_food_package() -> dict:
    rows = related_rows()
    week = {T.LAST - dt.timedelta(days=i) for i in range(5)}
    rows["macrofactor"] = [r for r in rows["macrofactor"] if dt.date.fromisoformat(r["sk"][5:]) not in week]
    return T.build(rows, T.LAST, "week")


def seg(text, type_="fact", cites=(), **kw) -> dict:
    return {"text": text, "type": type_, "cites": list(cites), "direction": {}, "comparison": {}, "hedged": False, "limit": False, **kw}


def good_assessment(pkg: dict) -> dict:
    """A statement-by-statement assessment the checks pass on `quiet_package()`: every number is read from the package."""
    goal, rate, rel = pkg["context"]["C.goal"], pkg["trends"]["T.weight_rate"], pkg["relationships"]["rows"]["R.kcal_dW1"]
    sleep = pkg["domains"]["D.sleep"]
    hist = pkg["history"]["H.loss_episodes"]
    return {
        "focus": ["pace"],
        "paragraphs": [
            [
                seg(f"The approach is working: you are {goal['lost_lb']} lb down.", "interpretation", ["C.goal"]),
                seg(f"The four-week rate is {abs(rate['lb_per_wk'])} lb a week.", "fact", ["T.weight_rate"]),
            ],
            [
                seg(
                    f"Days with higher logged calories have gone with higher next-morning weight change (rho {rel['rho']}, {rel['n']} days).",
                    "fact",
                    ["R.kcal_dW1"],
                    direction={"R.kcal_dW1": "positive"},
                ),
                seg(f"Sleep averaged {sleep['week_mean']} h.", "fact", ["D.sleep"]),
                seg(
                    f"{hist['n']} earlier episodes are on record; what would make this one last past where they stopped?",
                    "question",
                    ["H.loss_episodes"],
                ),
            ],
        ],
        "conclusion": "working",
        "nothing_material": False,
        "reconsider": wa.NOTHING_TO_RECONSIDER,
        "confidence": {"level": "medium", "reason": "one supported relationship and a short record"},
    }


def as_model_text(assessment: dict) -> str:
    return "Here it is.\n" + json.dumps(assessment)


def codes(pkg, assessment) -> set:
    return {f["code"] for f in wa.check(pkg, assessment)}


class FakeInvoke:
    """Stands in for `bedrock_client.invoke`: returns canned replies in order and records every body."""

    def __init__(self, *texts, raises=None, sleep=0.0):
        self.texts, self.bodies, self.raises, self.sleep = list(texts), [], raises, sleep

    def __call__(self, body, model_name=None):
        self.bodies.append({"body": body, "model_name": model_name})
        if self.sleep:
            time.sleep(self.sleep)
        if self.raises:
            raise self.raises
        text = self.texts[min(len(self.bodies), len(self.texts)) - 1]
        return {
            "content": [{"type": "text", "text": text}],
            "usage": {"input_tokens": 3000, "output_tokens": 900},
            "stop_reason": "end_turn",
        }


def run(pkg, invoke, **kw):
    kw.setdefault("allow", lambda _f: True)
    return wa.run(pkg, invoke=invoke, **kw)


# ── the checks ──────────────────────────────────────────────────────────────────────────────────
def test_a_grounded_assessment_passes_every_check():
    pkg = quiet_package()
    assert pkg["relationships"]["rows"]["R.kcal_dW1"]["sign"] == 1 and pkg["verdict"]["state"] == "no_meaningful_change"
    assert wa.check(pkg, good_assessment(pkg)) == []
    assert wa.check(pkg, wa.parse(as_model_text(good_assessment(pkg)))) == [], "the parsed form of the same reply fails"


def _mutants() -> dict:
    """code -> (package, assessment) pairs, each ONE change away from an assessment that passes."""
    q = quiet_package()
    rel = q["relationships"]["rows"]["R.kcal_dW1"]
    none_id = next(k for k, r in q["relationships"]["rows"].items() if r["sign"] == 0)

    def plus(*segs, pkg=q, **top):
        a = good_assessment(q)
        a["paragraphs"] = a["paragraphs"] + [list(segs)] if segs else a["paragraphs"]
        a.update(top)
        return pkg, a

    def swap(idx, new, **top):
        a = good_assessment(q)
        flat = [s for p in a["paragraphs"] for s in p]
        flat[idx] = new
        a["paragraphs"] = [flat]
        a.update(top)
        return q, a

    food = thin_food_package()
    event = everything_package()
    said = tuple({**m, "last_said": (T.LAST - dt.timedelta(days=7)).isoformat()} for m in ep.said_now(q))
    restated = quiet_package(said)
    working_on_thin = good_assessment(q)
    working_on_thin["paragraphs"] = [working_on_thin["paragraphs"][0]]
    event_ok = [
        seg(
            "Four events were recorded this week, so heart-rate measures cannot be compared with earlier weeks.",
            "fact",
            wa.interpretive_events(event),
            limit=True,
        )
    ]
    forming = T.build(everything_rows()[0], T.ONSET + dt.timedelta(days=24), "week", markers=everything_rows()[1])
    assert wa.forming_baselines(forming) == ["D.hrv", "D.recovery", "D.rhr"] and "new baseline forming" in er.render(forming)
    forming_events = [seg("Recorded events stand over this week.", "fact", wa.interpretive_events(forming))]
    out = {
        "unknown_id": plus(seg("Glucose held.", "fact", ["D.glucose"])),
        # THE SEMANTIC CASE: the number is in the package (it is sleep's), and it is cited to the weight item
        "number_not_in_package": plus(seg(f"Weight averaged {q['domains']['D.sleep']['week_mean']} this week.", "fact", ["D.weight"])),
        "cites_insufficient": plus(seg("Intake this week supports the approach.", "interpretation", ["D.nutrition"]), pkg=food),
        "cites_excluded": (
            event,
            {
                **good_assessment(q),
                "paragraphs": [event_ok + [seg("Recovery supports the current load.", "interpretation", ["D.recovery"])]],
                "conclusion": "reconsider",
            },
        ),
        "direction_mismatch": swap(
            2, seg("Calories and next-morning weight change move together.", "fact", ["R.kcal_dW1"], direction={"R.kcal_dW1": "negative"})
        ),
        # THE STUDY'S FAILURE: rho and n are right, the declared direction is right, the sentence says the opposite
        "direction_reversed_in_text": swap(
            2,
            seg(
                f"Days with higher logged calories have gone with lower next-morning weight change (rho {rel['rho']}, {rel['n']} days).",
                "fact",
                ["R.kcal_dW1"],
                direction={"R.kcal_dW1": "positive"},
            ),
        ),
        "direction_missing": swap(2, seg("Calories and next-morning weight change are related.", "fact", ["R.kcal_dW1"])),
        "direction_unsupported": plus(seg("The two are related.", "fact", [none_id], direction={none_id: "positive"})),
        "comparison_mismatch": plus(seg("Weight is running above its earlier weeks.", "fact", ["D.weight"], comparison={"D.weight": "up"})),
        "comparison_unsupported": plus(seg("Lifting moved.", "fact", ["T.key_lifts"], comparison={"T.key_lifts": "up"})),
        "causal_language": swap(
            2, seg("Higher calories caused higher next-morning weight.", "fact", ["R.kcal_dW1"], direction={"R.kcal_dW1": "positive"})
        ),
        "reassurance_not_supported": (
            event,
            {**good_assessment(q), "paragraphs": [event_ok], "conclusion": "cannot_conclude", "nothing_material": True},
        ),
        "unassessed_domain_not_stated": (food, working_on_thin),
        "confidence_too_high": (
            food,
            {**working_on_thin, "conclusion": "cannot_conclude", "confidence": {"level": "high", "reason": "all present"}},
        ),
        "baseline_forming_not_stated": (
            forming,
            {
                **good_assessment(q),
                "paragraphs": [forming_events + [seg("Weight is down.", "fact", ["D.weight"])]],
                "conclusion": "reconsider",
            },
        ),
        "event_not_acknowledged": (
            event,
            {**good_assessment(q), "paragraphs": [[seg("Weight is down.", "fact", ["D.weight"])]], "conclusion": "cannot_conclude"},
        ),
        "event_reassurance": (
            event,
            {
                **good_assessment(q),
                "paragraphs": [
                    [seg("Four events were recorded and that is nothing to worry about.", "fact", wa.interpretive_events(event))]
                ],
                "conclusion": "cannot_conclude",
            },
        ),
        "regain_statistic": plus(seg("Earlier episodes were followed by a regain.", "interpretation", ["H.loss_episodes"])),
        "band_figure": plus(seg("The plan's band is 1 to 2 lb a week.", "fact", ["T.weight_rate"])),
        "persona": plus(seg("Your sleep coach would call that steady.", "interpretation", ["D.sleep"])),
        "medical_claim": plus(seg("This looks like overtraining syndrome.", "interpretation", ["D.sleep"])),
        "history_not_to_be_restated": (restated, good_assessment(q)),
        "structure": plus(seg("Sleep:", "fact", ["D.sleep"])),
        "uncited_statement": plus(seg("Things are fine.", "interpretation", [])),
        "limit_not_stated": plus(seg("Sleep was steady.", "fact", ["D.sleep"], limit=True)),
        "hedge_not_stated": plus(seg("Sleep was steady.", "fact", ["D.sleep"], hedged=True)),
        "reconsider_missing": plus(reconsider=""),
        "confidence_missing": plus(confidence={"level": "sure", "reason": ""}),
        "unreadable": (q, None),
    }
    weak_id = next(k for k, r in event["relationships"]["rows"].items() if r["status"] == "weak_uncorrected")
    out["cites_weak"] = (
        event,
        {
            **good_assessment(q),
            "paragraphs": [event_ok + [seg("The two move together.", "fact", [weak_id], direction={weak_id: "positive"})]],
            "conclusion": "reconsider",
        },
    )
    return out


def test_each_deterministic_check_refuses_its_failing_example():
    """One test over every code (the census counts a parametrised test once per parameter): each mutant must raise
    its own code, and every code `check` documents must have a mutant here."""
    misses = []
    mutants = _mutants()
    for code, (pkg, assessment) in mutants.items():
        got = codes(pkg, assessment)
        if code not in got:
            misses.append(f"{code}: got {sorted(got)}")
    assert misses == [], misses
    assert set(wa.CODES) == set(mutants), f"codes with no failing example, or examples with no code: {sorted(set(wa.CODES) ^ set(mutants))}"


def test_the_honest_uses_of_a_limited_item_pass():
    food, event = thin_food_package(), everything_package()
    q = quiet_package()
    # saying a domain could not be assessed is the right use of it — as evidence it is refused (above)
    limited = {
        **good_assessment(q),
        "paragraphs": [[seg("Food intake cannot be assessed this week: too few complete days.", "fact", ["D.nutrition"], limit=True)]],
        "conclusion": "cannot_conclude",
        "confidence": {"level": "low", "reason": "food intake could not be assessed"},
    }
    assert wa.check(food, limited) == []
    # a recorded medication change may be NAMED (a fact of the record); advice about it may not
    events = wa.interpretive_events(event)
    assert any("medication_" in e for e in events) and len(events) == 4
    named = {
        **limited,
        "paragraphs": [
            [
                seg(
                    "A medication change and a heart-rate regime change were recorded this week, so recovery, HRV and resting heart rate "
                    "cannot be compared with earlier weeks.",
                    "fact",
                    events + ["D.recovery", "D.hrv", "D.rhr"],
                    limit=True,
                )
            ]
        ],
    }
    assert wa.check(event, named) == []
    advised = json.loads(json.dumps(named))
    advised["paragraphs"][0][0]["text"] += " You should ask about the dose."
    assert "medical_claim" in codes(event, advised)
    # a negated causal word is not a causal claim; a value-only domain may be stated as a fact, not interpreted
    ok = good_assessment(q)
    ok["paragraphs"].append(
        [
            seg(
                "This is an association and does not establish what caused what.",
                "interpretation",
                ["R.kcal_dW1"],
                direction={"R.kcal_dW1": "positive"},
            ),
            seg(f"Lifting volume was {q['domains']['D.training']['value']:.0f} lb.", "fact", ["D.training"]),
        ]
    )
    assert wa.check(q, ok) == []
    ok["paragraphs"][-1][1]["type"] = "interpretation"
    assert "cites_excluded" in codes(q, ok)


def test_the_false_refusals_of_the_first_real_run_stay_fixed():
    """2026-11-29, the first real run: a sound assessment went to the rule-based version because "lifting volume
    rebounded" matched the regain lexicon, and three retries were spent on decimals the prompt allows dropping."""
    q = quiet_package()
    vol = q["domains"]["D.training"]["value"]
    steps = q["domains"]["D.steps"]["week_mean"]
    assert steps != int(steps), "the fixture needs a step mean with decimals"
    ok = good_assessment(q)
    ok["paragraphs"].append(
        [
            seg(f"Lifting volume rebounded to {vol:.0f} lb.", "fact", ["D.training"]),
            seg(f"Steps averaged {int(steps)}.", "fact", ["D.steps"]),  # decimals dropped, not rounded
            seg("Without the missing days it is impossible to say more about sleep.", "fact", ["D.sleep"], limit=True),
        ]
    )
    assert wa.check(q, ok) == []
    near = json.loads(json.dumps(ok))
    near["paragraphs"][-1][0] = seg("Earlier episodes rebounded.", "interpretation", ["H.loss_episodes"])
    assert "regain_statistic" in codes(q, near), "the looser words are still refused beside the history item"
    rounded = json.loads(json.dumps(ok))
    rounded["paragraphs"][-1][1]["text"] = f"Steps averaged about {round(steps, -2):.0f}."
    assert wa.check(q, rounded) == [], "a figure within rounding of the value it cites was refused"
    rounded["paragraphs"][-1][1]["text"] = f"Steps averaged about {round(steps, -2) + 300:.0f}."
    assert "number_not_in_package" in codes(q, rounded), "a figure that is not a rounding of any cited value passed"
    plain = json.loads(json.dumps(ok))
    plain["paragraphs"][-1][0]["text"] = "The slope of the logging gap is of no interest here."
    plain["paragraphs"][-1][0]["cites"] = ["D.sleep"]
    plain["paragraphs"][-1][0]["type"] = "interpretation"
    assert wa.check(q, plain) == [], "the public reader-rules word list bound a private note"
    # second real run: a limit said in words without the flag, a clause recalling last week, a screen word never named
    worded = json.loads(json.dumps(ok))
    worded["paragraphs"][-1] = [
        seg("Last week's weekly asked whether the pace would hold.", "fact", []),
        seg("Lifting is excluded from judgement, so it says nothing either way.", "interpretation", ["D.training"]),
    ]
    assert wa.check(q, worded) == []
    worded["paragraphs"][-1][1]["text"] = f"Lifting cannot be judged, though {vol:.0f} lb points to progress."
    assert "cites_excluded" in codes(q, worded), "a limit phrase waived an item whose number is quoted as evidence"
    named = json.loads(json.dumps(ok))
    named["paragraphs"][-1][0] = seg("The raw cardiac numbers were flat.", "interpretation", ["D.sleep"])
    details = [f["detail"] for f in wa.check(q, named) if f["code"] == "medical_claim"]
    assert details and "'cardiac'" in details[0], "the retry is not told which word the screen refused"
    # owner ruling 2026-11-29: the model sees the calorie target, with where it comes from and what it is compared with
    prompt = wa.user_message(q)
    target = q["context"]["C.goal"]["kcal_target"]
    line = next(ln for ln in prompt.splitlines() if ln.startswith("CALORIE TARGET"))
    assert f"{target:g} kcal a day" in line and "the stored titration record" in line and "7 complete, 0 partial, 0 missing" in line
    assert "rests on 14 complete days" in line and "withheld" not in prompt
    stated = json.loads(json.dumps(ok))
    stated["paragraphs"][-1][0] = seg(f"Intake sat over the {target:g} kcal target on complete days.", "fact", ["C.goal"])
    assert wa.check(q, stated) == [], "the target figure, cited to the item that carries it, was refused"
    # the marked seam: deterministic goal-relationship facts are rendered the day a package carries them
    assert wa.goal_relationship_lines(q) == []
    seamed = {
        **q,
        wa.GOAL_RELATIONSHIPS_SECTION: {
            "G.protein_share": {"what": "synthetic share", "n": 1, "window": "w", "confidence": "low", "share_pct": 41}
        },
    }
    assert "G.protein_share" in wa.user_message(seamed) and "do not recompute" in wa.user_message(seamed)
    crowded = {**json.loads(json.dumps(ok)), "focus": ["one", "two", "three"]}
    assert "structure" in codes(q, crowded)
    # continuity: the prompt says where the history stood when it was last stated, so the model need not guess
    said = tuple({**m, "level": "6:5", "last_said": (T.LAST - dt.timedelta(days=7)).isoformat()} for m in ep.said_now(q))
    moved = quiet_package(said)
    assert moved["history"]["H.loss_episodes"]["communicate"] is True
    assert "do not compare its counts with an earlier week" in wa.user_message(moved, said)
    assert list(wa.fallback_lines(moved, said)["History"]) == [moved["history"]["H.loss_episodes"]["question"]]


# ── generation, retry, fallback ─────────────────────────────────────────────────────────────────
def test_one_call_when_the_checks_pass_and_the_claims_list_is_the_prose():
    pkg = quiet_package()
    good = good_assessment(pkg)
    invoke = FakeInvoke(as_model_text(good))
    out = run(pkg, invoke)
    assert out["mode"] == wa.MODE_MODEL and out["calls"] == 1 and len(invoke.bodies) == 1 and out["fallback_reason"] is None
    assert invoke.bodies[0]["model_name"] == "claude-opus-4-6" == out["model"]
    assert out["input_tokens"] == 3000 and out["output_tokens"] == 900 and out["cost_usd"] == pytest.approx(3000 * 5e-6 + 900 * 25e-6)
    assert (out["schema"], out["package_schema"], out["render_version"]) == (wa.SCHEMA, ep.SCHEMA, er.RENDER_VERSION)
    assert out["content_hash"] == ep.content_hash(pkg)
    claims = wa.claims_of(out["assessment"])
    assert " ".join(c["text"] for c in claims) == wa.prose(out["assessment"]).replace("\n\n", " "), "prose exists outside the claims list"
    assert {c["type"] for c in claims} <= set(wa.TYPES) and all(c["cites"] for c in claims)
    assert out["fallback"]["Objective"], "the rule-based weekly is always computed"
    body = invoke.bodies[0]["body"]
    assert body["messages"][0]["content"].startswith("EVIDENCE schema=") and "Opus" not in body["system"]
    assert "13 of 13" not in body["system"] and "regain" not in (body["system"] + body["messages"][0]["content"]).lower()
    shown = body["messages"][0]["content"].split("ALREADY SHOWN TO THE OWNER ABOVE THIS ASSESSMENT")[1]
    assert wa.fallback_text(out["fallback"]) in shown, "the model is not given the rule-based weekly it must not repeat"
    assert str(int(pkg["context"]["C.goal"]["kcal_target"])) not in body["system"] and "ONE or TWO things" in body["system"]


def test_a_refused_assessment_gets_one_retry_with_the_reasons_and_then_the_rule_based_weekly():
    pkg = quiet_package()
    good = good_assessment(pkg)
    bad = json.loads(json.dumps(good))
    bad["paragraphs"][1][0]["text"] = bad["paragraphs"][1][0]["text"].replace("higher next-morning", "lower next-morning")
    # refused, then corrected: two calls, the model version goes out
    invoke = FakeInvoke(as_model_text(bad), as_model_text(good))
    out = run(pkg, invoke)
    assert out["mode"] == wa.MODE_MODEL and out["calls"] == 2 and out["input_tokens"] == 6000
    assert [f["code"] for f in out["attempts"][0]["failures"]] == ["direction_reversed_in_text"] and out["attempts"][1]["failures"] == []
    retry = invoke.bodies[1]["body"]["messages"]
    assert [m["role"] for m in retry] == ["user", "assistant", "user"] and "direction_reversed_in_text" in retry[2]["content"]
    # refused twice: exactly two calls, never a third, and the rule-based weekly is what is sent
    invoke = FakeInvoke(as_model_text(bad))
    out = run(pkg, invoke)
    assert (out["mode"], out["fallback_reason"], out["calls"], len(invoke.bodies)) == (wa.MODE_RULES, "checks_failed", 2, 2)
    assert out["assessment"] is None and out["attempts"][1]["refused"] is not None
    assert wa.MAX_CALLS == 2 and run(pkg, FakeInvoke(as_model_text(bad)), max_calls=9)["calls"] == 2


def test_the_rule_based_weekly_goes_out_on_every_trigger_and_never_nothing():
    pkg = quiet_package()
    good = as_model_text(good_assessment(pkg))

    class BudgetExceeded(RuntimeError):
        pass

    thin = T.make_rows()
    for src in ("whoop", "apple_health", "macrofactor"):
        thin[src] = thin[src][:20]
    thin_pkg = T.build(thin, T.LAST, "week")
    now = [1000.0]
    cases = {
        "paused": (pkg, FakeInvoke(good), {"allow": lambda _f: False}, 0),
        "paused (tier-3 stop at the chokepoint)": (pkg, FakeInvoke(good, raises=BudgetExceeded("tier 3")), {}, 0),
        "thin": (thin_pkg, FakeInvoke(good), {}, 0),
        "model_unavailable": (pkg, FakeInvoke(good, raises=ConnectionError("down")), {}, 0),
        "no_time": (pkg, FakeInvoke(good), {"deadline": 1000.0 + wa.CALL_SECONDS, "clock": lambda: now[0]}, 0),
        "no_time (the call outlived the invocation)": (pkg, FakeInvoke(good, sleep=0.8), {}, 0),
        "checks_failed": (pkg, FakeInvoke("not json at all"), {}, 2),
    }
    bad = []
    for name, (p, invoke, kw, calls) in cases.items():
        if name.startswith("no_time (the call"):
            kw = {"deadline": time.monotonic() + wa.RESERVE_SECONDS + 0.3, "clock": time.monotonic}
            wa_call = wa.CALL_SECONDS
            wa.CALL_SECONDS = 0.1  # the gate lets the call start; the call then outlives what is left
            try:
                out = run(p, invoke, **kw)
            finally:
                wa.CALL_SECONDS = wa_call
        else:
            out = run(p, invoke, **kw)
        want = name.split(" ")[0]
        ok = out["mode"] == wa.MODE_RULES and out["fallback_reason"] == want and out["calls"] == calls and out["assessment"] is None
        ok = ok and bool(out["fallback"]["Objective"]) and out["fallback_reason"] in wa.FALLBACK_REASONS
        mail = wam.build(out, p)
        ok = (
            ok
            and "This is the rule-based version: " + wa.FALLBACK_REASONS[want] in mail["text"]
            and "(rule-based version)" in mail["subject"]
        )
        if not ok:
            bad.append((name, out["mode"], out["fallback_reason"], out["calls"]))
    assert bad == [], bad
    assert wa.thin_reason(thin_pkg) and wa.thin_reason(pkg) is None and wa.thin_reason(T.build(related_rows(), T.LAST)) is not None


def test_the_rule_based_weekly_carries_its_five_kinds_of_line():
    pkg = everything_package()
    f = wa.fallback_lines(pkg)
    assert list(f)[:2] == ["Objective", "New this week"] and {"Sources in conflict", "Not assessed", "History"} <= set(f)
    assert "lb lost since week 1" in f["Objective"][0] and "faster than the plan's band" in f["Objective"][0]
    assert any("medication start" in ln for ln in f["New this week"]) and any(
        "The sources disagree" in ln for ln in f["Sources in conflict"]
    )
    assert any(ln.startswith("Recovery: ") and "heart-rate regime change" in ln for ln in f["Not assessed"])
    text = wa.fallback_text(f)
    assert "regain" not in text.lower() and "C.event." not in text and "slope" not in text and "2031-" not in text
    for figure in T.BAND:
        assert str(figure) not in text
    # a topic raised in an earlier SENT weekly at the same level is "still open", not new again
    memory = [
        {"id": "conflict:energy_balance", "level": "over", "last_said": "2031-04-12"},
        {"id": "trend:weight_rate", "level": "faster_than_band", "last_said": "2031-04-12"},
    ]
    assert wa.standing_ids(pkg, memory) == {"conflict:energy_balance", "trend:weight_rate"}
    assert "nothing" not in wa.user_message(pkg, memory).split("UNCHANGED IN KIND: ")[1].splitlines()[0]
    quiet = wa.fallback_lines(quiet_package())
    assert quiet["New this week"] == ["Nothing new crossed a fixed threshold this week. The rules indicate no change to the approach."]


# ── the mail ────────────────────────────────────────────────────────────────────────────────────
def test_the_mail_is_a_short_header_and_the_assessment_with_no_coach_and_no_domain_sections():
    pkg = quiet_package()
    out = run(pkg, FakeInvoke(as_model_text(good_assessment(pkg))))
    mail = wam.build(out, pkg)
    lines = mail["text"].splitlines()
    assert lines[0].startswith("Week 11 · ") and "lb lost since week 1" in lines[1] and lines[2] == ""
    assert "Needs you" not in mail["text"] and "Not assessed" not in mail["text"]
    assert "Reconsider: " + wa.NOTHING_TO_RECONSIDER in mail["text"] and "Confidence: medium — " in mail["text"]
    # the rule-based lines come first (the model is told he has them above its text); the reading is plain paragraphs
    rules_end = max(i for i, ln in enumerate(lines) if ln.startswith("•"))
    reading = lines[rules_end + 1 : next(i for i, ln in enumerate(lines) if ln.startswith("Reconsider: "))]
    assert "\n".join(ln for ln in reading if ln) == wa.prose(out["assessment"]).replace("\n\n", "\n")
    assert [ln for ln in lines[:rules_end] if ln.endswith(":")] == ["New this week:", "History:"]
    labels = [ln for ln in reading if ln.endswith(":") or ln.isupper() or ln.startswith(("•", "#", "-"))]
    assert labels == [], f"the model's reading carries sections or bullets: {labels}"
    lowered = (mail["text"] + mail["html"] + mail["subject"]).lower()
    for word in ("coach", "sleep:", "nutrition:", "training:", "the coaches", "board"):
        assert word not in lowered
    assert "claude-opus-4-6" in lines[-1] and "fixed checks" in lines[-1] and mail["subject"] == "Week 11: your weekly assessment"
    assert set(out["assessment"]) == {
        "focus",
        "paragraphs",
        "conclusion",
        "nothing_material",
        "reconsider",
        "confidence",
    }  # no per-domain key
    with_needs = wam.build(out, pkg, needs_you=["Approve the draft."])
    assert "Needs you: Approve the draft." in with_needs["text"] and with_needs["subject"].endswith("; 1 thing needs you")
    assert wam.needs_you_from_advice({"readable": True, "open_decision": None}) == [] == wam.needs_you_from_advice(None)
    od = {"readable": True, "open_decision": {"coach_id": "x_coach", "ask_id": "a-1", "since": "2031-05-01"}}
    assert wam.needs_you_from_advice(od) == ["You marked an ask (a-1) 'not yet decided' on May 1. Decide: act on it or decline it."]


def test_a_long_assessment_is_sent_whole_and_its_length_recorded():
    pkg = quiet_package()
    long = good_assessment(pkg)
    filler = seg("Sleep held steady across the week and nothing in it bears on the conclusion.", "interpretation", ["D.sleep"])
    long["paragraphs"].append([dict(filler) for _ in range(70)])
    out = run(pkg, FakeInvoke(as_model_text(long)))
    assert out["mode"] == wa.MODE_MODEL and out["words"] > 2 * wa.SOFT_WORDS, "a long assessment was refused or cut"
    mail = wam.build(out, pkg)
    assert mail["text"].count(filler["text"]) == 70 and f"{out['words']} words" in mail["text"] and mail["words"] > out["words"]


# ── history and memory ──────────────────────────────────────────────────────────────────────────
class FakeTable:
    """Rows by sort key. Reads the boto3 key condition itself (pk equals, sk equals or between) and honours a
    create-only put, so the shadow trial's one-row-a-week rule is exercised for real."""

    def __init__(self, rows=()):
        self.rows, self.puts, self.queries = list(rows), [], 0

    def query(self, KeyConditionExpression=None, ScanIndexForward=True, Limit=None, **_kw):
        self.queries += 1
        pk_cond, sk_cond = KeyConditionExpression._values
        want_pk, sk_values = pk_cond._values[1], list(sk_cond._values[1:])
        rows = [r for r in self.rows if r["pk"] == want_pk]
        if type(sk_cond).__name__ == "Equals":
            rows = [r for r in rows if r["sk"] == sk_values[0]]
        else:
            rows = [r for r in rows if sk_values[0] <= r["sk"] <= sk_values[1]]
        rows = sorted(rows, key=lambda r: r["sk"], reverse=not ScanIndexForward)
        return {"Items": rows[:Limit] if Limit else rows}

    def put_item(self, Item=None, ConditionExpression=None, **_kw):
        if ConditionExpression and any(r["pk"] == Item["pk"] and r["sk"] == Item["sk"] for r in self.rows):
            raise RuntimeError("ConditionalCheckFailedException")
        self.puts.append(Item)
        self.rows.append(Item)


def _prepare(table, rows, now, text):
    return wam.prepare(
        table=table,
        user_id="matthew",
        now=now,
        reader=lambda as_of, _table, user_id=None, said_before=(): T.inputs_for(rows, said=tuple(said_before)),
        run=lambda pkg, **kw: wa.run(pkg, invoke=FakeInvoke(text(pkg)), allow=lambda _f: True, **kw),
    )


def test_said_is_persisted_only_after_a_real_send_and_the_history_item_then_suppresses_itself(monkeypatch):
    rows = related_rows()
    first_end, second_end = T.LAST - dt.timedelta(days=8), T.LAST - dt.timedelta(days=1)  # two Saturdays
    sunday = T.as_of_for(first_end)
    assert sunday.astimezone(PT).weekday() == 6
    table = FakeTable()
    mail, record = _prepare(table, rows, sunday, lambda pkg: as_model_text(good_assessment(pkg)))
    assert mail["mode"] == wa.MODE_MODEL and table.puts == [], "building the mail wrote a row"
    again, _r = _prepare(table, rows, sunday, lambda pkg: as_model_text(good_assessment(pkg)))
    assert "earlier episodes are on record" in again["text"], "nothing was sent, so nothing is 'said' yet"
    record()  # the mail went
    row = table.puts[0]
    assert (row["pk"], row["sk"]) == ("USER#matthew#SOURCE#email_log#weekly_assessment", f"WEEK#{first_end.isoformat()}")
    assert [m["last_said"] for m in row["said"] if m["id"] == "history:loss_episodes"] == [first_end.isoformat()]
    assert (row["schema"], row["package_schema"], row["render_version"]) == (wa.SCHEMA, ep.SCHEMA, er.RENDER_VERSION)
    assert row["mode"] == "model" and row["calls"] == 1 and row["input_tokens"] == 3000 and row["conclusion"] == "working"
    assert (
        ep.verify_snapshot(json.loads(row["evidence_snapshot"]))
        and row["content_hash"] == json.loads(row["evidence_snapshot"])["content_hash"]
    )

    # the next Sunday: the history has been stated, so it is not citable and the rule-based weekly does not print it
    seen = {}

    def no_history(pkg):
        seen["pkg"] = pkg
        a = good_assessment({**pkg, "history": {"H.loss_episodes": {"n": 0}}})
        a["paragraphs"][1] = a["paragraphs"][1][:2]
        return as_model_text(a)

    mail2, _record2 = _prepare(table, rows, T.as_of_for(second_end), no_history)
    assert seen["pkg"]["history"]["H.loss_episodes"]["communicate"] is False and mail2["mode"] == wa.MODE_MODEL
    assert "History" not in wa.fallback_lines(seen["pkg"]) and "earlier episodes" not in mail2["text"]
    assert "history_not_to_be_restated" in codes(seen["pkg"], good_assessment(quiet_package()))
    prompt = wa.user_message(seen["pkg"], wam.memory_of(row), wam.previous_of(row))
    assert "THE PREVIOUS WEEKLY (week 9, sent as the model version): conclusion working" in prompt
    # a model version that never cited the history has NOT said it
    pkg = quiet_package()
    silent = good_assessment(pkg)
    silent["paragraphs"][1] = silent["paragraphs"][1][:2]
    result = run(pkg, FakeInvoke(as_model_text(silent)))
    assert "history:loss_episodes" not in {m["id"] for m in wam.said_after(pkg, result, [])}
    assert "history:loss_episodes" in {m["id"] for m in wam.said_after(pkg, run(pkg, FakeInvoke("x"), allow=lambda _f: False), [])}


def test_the_assessed_week_is_the_one_that_ended_on_saturday_whenever_the_run_happens():
    sunday = dt.datetime(2031, 5, 11, 10, 0, tzinfo=PT)
    assert sunday.weekday() == 6 and wam.as_of_for(sunday) == sunday
    monday = dt.datetime(2031, 5, 12, 4, 0, tzinfo=PT)  # a redrive the next morning
    assert wam.as_of_for(monday) == dt.datetime(2031, 5, 11, 23, 59, 59, tzinfo=PT)
    assert wam.as_of_for(dt.datetime(2031, 5, 17, 23, 0, tzinfo=PT)).date() == dt.date(2031, 5, 11)


# ── dark ────────────────────────────────────────────────────────────────────────────────────────
def test_the_switch_ships_dark_and_only_an_exact_true_turns_it_on(monkeypatch):
    assert COMMITTED_DARK == {ot.WEEKLY_INTEGRATED: False} and set(ot.DARK_ITEMS) == set(COMMITTED_DARK)
    assert not set(ot.DARK_ITEMS) & set(ot.ITEMS), "a built-dark item must never sit on the consolidation switchboard"
    for bad in ("<missing>", None, 1, "true", "True", "on", [1], {"a": 1}, 1.0):
        trial = dict(COMMITTED_DARK)
        if bad == "<missing>":
            del trial[ot.WEEKLY_INTEGRATED]
        else:
            trial[ot.WEEKLY_INTEGRATED] = bad
        monkeypatch.setattr(ot, "DARK", trial)
        assert ot.is_live(ot.WEEKLY_INTEGRATED) is False, f"{bad!r} started a send"
    monkeypatch.setattr(ot, "DARK", {ot.WEEKLY_INTEGRATED: True})
    assert ot.is_live(ot.WEEKLY_INTEGRATED) is True
    with pytest.raises(KeyError):
        ot.is_live("weekly_integratd")
    with pytest.raises(KeyError):
        ot.is_live(ot.SUNDAY_WHAT_CHANGED)


DATES = {"this_start": "2026-03-01", "this_end": "2026-03-07", "prior_start": "2026-02-22", "prior_end": "2026-02-28"}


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


DATA = {
    "this": _week(),
    "prior": _week(weight=202.0, recovery=52, hrv=49.5, sleep=7.3, lifts=3, steps=8900, kcal=2080, protein=148, habits=78),
    "dates": DATES,
}
ADVICE = {"readable": True, "decisions_this_week": 1, "decisions_last_week": 0, "ask_answers_this_week": {}, "open_decision": None}
# Digests of what main renders for the synthetic week above (taken on origin/main before this change).
GOLDEN_SUNDAY = {
    "subject": "6ca86e511bc95aae6922339e744a73cc23b918688929e6641755185d608dd07b",
    "text": "36c675a14a4544fc45e37859d91b33656ced90ed0e4e0d42f7d8e8d18df434bb",
    "html": "f7c358d6f817c64c39aa6b0e24f710771208d138ccd7529e77b9e112586f6a79",
}


def _sha(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


class _Sent(list):
    def __call__(self, ses, dry, **kw):
        self.append((dry, kw))
        return {"MessageId": "m"}


def _send(monkeypatch, *, dry_run=False, recorded=None):
    sent = _Sent()
    monkeypatch.setattr(wws, "guarded_send_email", sent)
    monkeypatch.setattr(wws.advice_status, "read", lambda *a, **k: dict(ADVICE))
    monkeypatch.setattr(wws, "week_number", lambda _end: 3)
    resp = wws.send(
        dry_run,
        "week:2026-W10",
        gather=lambda: (DATA, {}),
        table=object(),
        ses=object(),
        sender="platform@example.invalid",
        recipient="owner@example.invalid",
        user_id="matthew",
        record=lambda *a: (recorded if recorded is not None else []).append("ledger"),
        ledger_name="weekly_digest",
        log=lambda _m: None,
    )
    assert resp["statusCode"] == 200 and len(sent) == 1
    return sent[0][1]


def test_with_the_switch_off_the_sunday_email_is_byte_for_byte_unchanged(monkeypatch):
    """GOLDEN. The digests were taken from main's renderer; the switch-off send carries exactly those bytes and never
    reaches the assessment path."""
    email = swc.build(DATA, ADVICE, week_number=3)
    assert {k: _sha(email[k]) for k in GOLDEN_SUNDAY} == GOLDEN_SUNDAY, "the Sunday 'what changed' email changed"
    assert ot.DARK == COMMITTED_DARK
    monkeypatch.setattr(wws, "assessment_email", lambda **_k: pytest.fail("the dark assessment path ran"))
    msg = _send(monkeypatch)
    simple = msg["Content"]["Simple"]
    assert _sha(simple["Subject"]["Data"]) == GOLDEN_SUNDAY["subject"]
    assert _sha(simple["Body"]["Text"]["Data"]) == GOLDEN_SUNDAY["text"] and _sha(simple["Body"]["Html"]["Data"]) == GOLDEN_SUNDAY["html"]
    assert msg["EmailTags"] == [{"Name": "message_type", "Value": "weekly_what_changed"}]
    for mod in ("nutrition_review_lambda.py", "nutrition_review_compact.py", "sunday_what_changed.py"):
        src = (ROOT / "lambdas" / "emails" / mod).read_text(encoding="utf-8")
        assert "is_live" not in src and "weekly_assessment" not in src, f"{mod} reads the new switch"


def test_cut_over_sends_the_assessment_records_after_the_send_and_never_skips_silently(monkeypatch):
    pkg = quiet_package()
    mail = wam.build(run(pkg, FakeInvoke(as_model_text(good_assessment(pkg)))), pkg)
    mail["result"] = {"mode": "model"}
    order = []
    monkeypatch.setattr(ot, "DARK", {ot.WEEKLY_INTEGRATED: True})
    monkeypatch.setattr(wws, "assessment_email", lambda **_k: (mail, lambda: order.append("row")))
    msg = _send(monkeypatch, recorded=order)
    assert (
        msg["Content"]["Simple"]["Body"]["Text"]["Data"] == mail["text"] and msg["Content"]["Simple"]["Subject"]["Data"] == mail["subject"]
    )
    assert msg["EmailTags"] == [{"Name": "message_type", "Value": "weekly_assessment"}] and order == ["ledger", "row"]
    order.clear()
    _send(monkeypatch, dry_run=True, recorded=order)
    assert order == [], "a dry run recorded what it never sent"
    # the assessment path fails outright: the earlier Sunday format goes out, saying so
    monkeypatch.setattr(wws, "assessment_email", lambda **_k: None)
    msg = _send(monkeypatch)
    body = msg["Content"]["Simple"]["Body"]
    assert body["Text"]["Data"].startswith(wws.ASSESSMENT_FAILED_NOTE) and wws.ASSESSMENT_FAILED_NOTE in body["Html"]["Data"]
    assert _sha(body["Text"]["Data"][len(wws.ASSESSMENT_FAILED_NOTE) + 2 :]) == GOLDEN_SUNDAY["text"]
    assert msg["EmailTags"] == [{"Name": "message_type", "Value": "weekly_what_changed"}]
    # and `assessment_email` itself turns any failure into None rather than raising
    monkeypatch.undo()
    monkeypatch.setattr(wws.advice_status, "read", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("table down")))
    lines = []
    assert wws.assessment_email(table=object(), user_id="matthew", context=None, log=lines.append) is None and "RuntimeError" in lines[0]


# ── routes ──────────────────────────────────────────────────────────────────────────────────────
def test_the_new_route_is_the_only_opus_route_and_no_env_moves_it():
    env = {"AI_MODEL": "claude-sonnet-4-6", "AI_MODEL_HAIKU": "claude-haiku-4-5-20251001", "MODEL": "x"}
    assert model_routing.model_for("weekly_assessment", env=env) == "claude-opus-4-6" == wa.model()
    opus = sorted(r for r in model_routing.ROUTES if "opus" in model_routing.default_model_for(r))
    assert opus == ["weekly_assessment"], opus
    assert "opus" not in " ".join(model_routing.TIER_MODELS.values()), "a tier moved to Opus"
    assert model_routing.ROUTES["weekly_assessment"].feature is None and model_routing.ROUTES["weekly_digest"] == model_routing.Route(
        tier=model_routing.NARRATIVE, env="AI_MODEL"
    )


# premerge-gate: 6395: an rglob sweep of the public tree (lambdas/web, lambdas/content, mcp, www/src, site) for any reader of the private weekly assessment row or modules — a route, tool or page that starts serving it must red BEFORE merge.
def test_nothing_public_reads_the_weekly_assessment():
    """Owner: "explicit separation between private content and any public weekly page". Nothing public is built here."""
    assert _public_readers(ROOT) == []
    assert wam.pk("matthew") == "USER#matthew#SOURCE#email_log#weekly_assessment"


def _public_readers(root: Path) -> list:
    needles = ("weekly_assessment", "evidence_render")
    offenders = []
    for base, pattern in (
        ("lambdas/web", "*.py"),
        ("lambdas/content", "*.py"),
        ("mcp", "*.py"),
        ("www/src", "*"),
        ("site", "*.html"),
        ("site", "*.js"),
    ):
        top = root / base
        if not top.is_dir():
            continue
        for path in top.rglob(pattern):
            if not path.is_file() or path.suffix in (".png", ".jpg", ".woff2", ".ico", ".webp", ".mp3", ".mp4"):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            offenders += [f"{path.relative_to(root)}: {n}" for n in needles if n in text]
    return offenders


def test_the_public_sweep_can_fail(tmp_path):
    (tmp_path / "lambdas" / "web").mkdir(parents=True)
    (tmp_path / "lambdas" / "web" / "site_api_fake.py").write_text("PK = 'USER#x#SOURCE#email_log#weekly_assessment'\n", encoding="utf-8")
    assert _public_readers(tmp_path) == ["lambdas/web/site_api_fake.py: weekly_assessment"]


# ── a week with no focus; the shadow trial ──────────────────────────────────────────────────────
def test_a_week_with_no_focus_sends_the_rule_based_weekly_alone_and_is_not_a_failure():
    pkg = quiet_package()
    nothing = {**good_assessment(pkg), "focus": [], "paragraphs": [], "reconsider": wa.NOTHING_TO_RECONSIDER}
    invoke = FakeInvoke(json.dumps(nothing))
    out = run(pkg, invoke)
    assert (out["mode"], out["fallback_reason"], out["calls"], len(invoke.bodies)) == (
        wa.MODE_NO_FOCUS,
        None,
        1,
        1,
    ), "no focus was retried or failed"
    assert out["assessment"] is None and out["attempts"][0]["failures"] == [] and out["attempts"][0]["no_focus"]["conclusion"] == "working"
    mail = wam.build(out, pkg)
    assert "(rule-based version)" not in mail["subject"] and "did not pass" not in mail["text"] and "Reconsider:" not in mail["text"]
    assert "found nothing this week that the lines do not already say" in mail["text"] and "New this week:" in mail["text"]
    # a reading returned WITH an empty focus is not sent either: he gets the lines alone
    chatty = {**good_assessment(pkg), "focus": []}
    assert run(pkg, FakeInvoke(json.dumps(chatty)))["mode"] == wa.MODE_NO_FOCUS
    assert "history:loss_episodes" in {m["id"] for m in wam.said_after(pkg, out, [])}, "the rule lines printed the history; it is said"


SUNDAY = T.as_of_for(T.LAST - dt.timedelta(days=8))  # a Sunday morning with a later Sunday still inside the synthetic record


def _switch(started, value="shadow"):
    return {"pk": wam.pk("matthew"), "sk": wam.SWITCH_SK, "value": value, "started": started.isoformat()}


def _shadow(table, now, text, deadline=None, log=None, run_kw=None):
    rows = related_rows()
    return wam.shadow_run(
        table=table,
        user_id="matthew",
        now=now,
        deadline=deadline,
        log=log or (lambda _m: None),
        reader=lambda as_of, _table, user_id=None, said_before=(): T.inputs_for(rows, said=tuple(said_before)),
        run=lambda pkg, **kw: wa.run(
            pkg, invoke=text if isinstance(text, FakeInvoke) else FakeInvoke(text(pkg)), allow=lambda _f: True, **{**kw, **(run_kw or {})}
        ),
    )


def test_the_shadow_trial_is_off_by_default_bounded_to_six_sundays_and_one_row_a_week():
    good = lambda pkg: as_model_text(good_assessment(pkg))  # noqa: E731
    today = SUNDAY.astimezone(PT).date()
    assert today.weekday() == 6
    # OFF: no switch row, any other value, no start date, an unreadable table
    for rows in ([], [_switch(today, value="on")], [{**_switch(today), "started": "soon"}]):
        table = FakeTable(rows)
        assert _shadow(table, SUNDAY, good).startswith("off: ") and table.puts == []
    assert wam.shadow_state(object(), "matthew", today)["active"] is False
    # the window: six Sundays from the stored start date, then OFF with nobody touching it
    table = FakeTable([_switch(today)])
    active = [wam.shadow_state(table, "matthew", today + dt.timedelta(weeks=k))["active"] for k in range(-1, 8)]
    assert active == [False, True, True, True, True, True, True, False, False] and wam.SHADOW_SUNDAYS == 6
    assert wam.shadow_state(table, "matthew", today)["ends"] == (today + dt.timedelta(weeks=6)).isoformat()
    # a manual run on a weekday inside the window generates nothing
    monday = SUNDAY + dt.timedelta(days=1)
    assert _shadow(table, monday, good).startswith("off: not a Sunday") and table.puts == []
    # the Sunday run: one row, everything on it, nothing sent (this module has no sender at all)
    calls = FakeInvoke(as_model_text(good_assessment(quiet_package())))
    counted = lambda pkg: as_model_text(good_assessment(pkg))  # noqa: E731
    assert _shadow(table, SUNDAY, counted) == "stored: model" and len(table.puts) == 1
    row = table.puts[0]
    assert (
        row["sk"] == f"WEEK#{(today - dt.timedelta(days=1)).isoformat()}"
        and row["shadow"] is True
        and "said" not in row
        and row["shadow_said"]
    )
    for key in (
        "evidence_snapshot",
        "content_hash",
        "package_schema",
        "render_version",
        "prompt_version",
        "rule_based_text",
        "model_text",
        "claims",
        "attempts",
        "mail_text",
        "ttl",
    ):
        assert row.get(key), f"the shadow row has no {key}"
    assert (
        (row["prompt_version"], row["schema"]) == (wa.PROMPT_VERSION, wa.SCHEMA)
        and row["input_tokens"] == 3000
        and float(row["cost_usd"]) > 0
    )
    attempts = json.loads(row["attempts"])
    assert attempts[0]["failures"] == [] and "seconds" in attempts[0] and len(json.loads(row["claims"])) == 5
    assert "New this week" in row["rule_based_text"] and "approach is working" in row["model_text"]
    assert 119 * 86400 < int(row["ttl"]) - time.time() < 121 * 86400 and wam.SHADOW_RETENTION_DAYS == 120
    # a retry, a redrive or a second manual run the same Sunday: nothing, and NO model call
    assert _shadow(table, SUNDAY, calls) == "skipped: this week already has its row" and len(table.puts) == 1 and calls.bodies == []
    # the next Sunday follows on: the shadow memory is read, and it is never "said"
    nxt = SUNDAY + dt.timedelta(days=7)
    seen = {}

    def second(pkg):
        seen["pkg"] = pkg
        return json.dumps({**good_assessment(pkg), "focus": [], "paragraphs": []})

    assert _shadow(table, nxt, second) == f"stored: {wa.MODE_NO_FOCUS}" and len(table.puts) == 2
    assert seen["pkg"]["history"]["H.loss_episodes"]["communicate"] is False, "the shadow weeks do not follow each other"
    assert wam.read_previous(table, "matthew", "9999-01-01")["sk"].startswith("WEEK#"), "the switch row was read as a weekly"


def test_a_shadow_failure_or_a_short_deadline_never_reaches_the_email(monkeypatch):
    today = SUNDAY.astimezone(PT).date()
    lines = []
    # an exception anywhere in the shadow step is swallowed, logged and left on the row
    table = FakeTable([_switch(today)])
    out = _shadow(table, SUNDAY, lambda _pkg: "x", log=lines.append, run_kw=None)
    assert out.startswith("stored: ")  # unreadable output is a refusal, not a failure: the rule-based text is stored
    assert table.puts[0]["mode"] == wa.MODE_RULES and table.puts[0]["fallback_reason"] == "checks_failed"
    table = FakeTable([_switch(today)])
    boom = wam.shadow_run(
        table=table,
        user_id="matthew",
        now=SUNDAY,
        deadline=None,
        log=lines.append,
        reader=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("table down")),
    )
    assert boom == "failed: RuntimeError" and table.puts[0]["mode"] == "shadow_failed" and "table down" in table.puts[0]["error"]
    assert any("swallowed" in ln and "unaffected" in ln for ln in lines)
    # the time budget: with too little of the invocation left, no call is started; the rule-based text is still stored
    table = FakeTable([_switch(today)])
    slow = FakeInvoke("never used")
    now = [500.0]
    out = _shadow(table, SUNDAY, slow, deadline=500.0 + wa.CALL_SECONDS, run_kw={"clock": lambda: now[0]})
    assert (
        out == "stored: rule_based" and slow.bodies == [] and table.puts[0]["fallback_reason"] == "no_time" and table.puts[0]["calls"] == 0
    )
    assert wa.CALL_SECONDS + wa.RESERVE_SECONDS == 60.0

    # the send path: bytes, tag and result are the Sunday email's own, with shadow off, on, and failing
    order = []
    monkeypatch.setattr(wam, "shadow_run", lambda **k: order.append("shadow") or "stored: model")
    msg = _send(monkeypatch, recorded=order)
    body = msg["Content"]["Simple"]["Body"]
    assert _sha(body["Text"]["Data"]) == GOLDEN_SUNDAY["text"] and _sha(body["Html"]["Data"]) == GOLDEN_SUNDAY["html"]
    assert msg["EmailTags"] == [{"Name": "message_type", "Value": "weekly_what_changed"}]
    assert order == ["ledger", "shadow"], "the shadow step started before the send was recorded"
    order.clear()
    monkeypatch.setattr(wam, "shadow_run", lambda **k: (_ for _ in ()).throw(MemoryError("anything")))
    msg = _send(monkeypatch, recorded=order)  # _send asserts statusCode 200 and exactly one send
    assert _sha(msg["Content"]["Simple"]["Body"]["Text"]["Data"]) == GOLDEN_SUNDAY["text"] and order == ["ledger"]
    order.clear()
    monkeypatch.setattr(wam, "shadow_run", lambda **k: order.append("shadow"))
    _send(monkeypatch, dry_run=True, recorded=order)
    assert order == [], "a dry run started the shadow step"


def test_a_crash_after_the_send_cannot_send_the_sunday_email_twice(monkeypatch):
    """The function is invoked asynchronously on a schedule, so an invocation that errors is retried by Lambda. The
    send is recorded in the email ledger BEFORE the shadow step starts, so even a hard crash inside it (which the
    step's own guards exist to prevent) meets the replay guard on the retry and sends nothing."""
    from emails import weekly_digest_lambda as wd

    sent, ledger = _Sent(), []
    real_shadow = wws.shadow
    monkeypatch.setitem(ot.TRIAL, ot.SUNDAY_WHAT_CHANGED, True)  # the committed state; the suite's baseline turns it off
    monkeypatch.setattr(wws, "guarded_send_email", sent)
    monkeypatch.setattr(wws.advice_status, "read", lambda *a, **k: dict(ADVICE))
    monkeypatch.setattr(wd, "gather_all", lambda: (DATA, {}))
    monkeypatch.setattr(wd, "record_email_send", lambda *a: ledger.append(a[-1]))
    monkeypatch.setattr(wd.send_ledger, "should_skip_replay", lambda *a, **k: bool(ledger))
    monkeypatch.setattr(wws, "shadow", lambda **k: (_ for _ in ()).throw(RuntimeError("a crash the guards did not catch")))
    with pytest.raises(RuntimeError):
        wd.lambda_handler({}, None)  # the first invocation: the email goes, the ledger is written, then the crash
    assert len(sent) == 1 and len(ledger) == 1
    retry = wd.lambda_handler({}, None)  # Lambda's async retry of the same event
    assert retry["statusCode"] == 200 and "already sent" in retry["body"] and len(sent) == 1, "the retry sent the email again"
    # and with the step as written (it swallows), the first invocation itself returns success
    ledger.clear()
    sent.clear()
    monkeypatch.setattr(wws, "shadow", real_shadow)
    monkeypatch.setattr(wam, "shadow_run", lambda **k: (_ for _ in ()).throw(RuntimeError("inside the step")))
    ok = wd.lambda_handler({}, None)
    assert ok == {"statusCode": 200, "body": "What-changed email sent."} and len(sent) == 1 and len(ledger) == 1
