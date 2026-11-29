"""tests/test_structured_predictions_6408.py — the structured prediction method, version 2, built dark (#6408).

What is held here:

  * the scores are the stated ones (pinball, Brier, interval coverage, skill, a seeded block bootstrap by round) and
    the evidence rule cannot turn a round count into a claim;
  * the registry is fixed data: its hash is pinned, every question's inputs are publication-eligible, and a question
    the owner controls directly is blinded;
  * the references and thresholds are computed from readings before the round day only, and frozen on the row;
  * a reply is filed whole or not at all, a filed round is never answered twice, and no write can replace a row;
  * the resolver scores forecaster and references on the same value, voids both on missing readings, and never
    rewrites a resolved row;
  * everything ships OFF: the committed switch is False, the partition is unclassified, nothing schedules the round;
  * method 1 is untouched: the daily evaluator's grades over a sample of method 1 calls equal a golden file generated
    from the evaluator as it stood on main before this change, and it never reads the method 2 partition;
  * an open blinded row reaches the owner only through ``owner_view``, and no owner-facing reader of predictions
    names the method 2 partition.

Every value is synthetic. Every date is fixed and passed in; nothing here reads the clock (#4848).
"""

from __future__ import annotations

import copy
import json
import math
import os
import sys
from datetime import datetime, timedelta

os.environ.setdefault("AWS_ACCESS_KEY_ID", "FAKE")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "FAKE")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("AWS_REGION", "us-west-2")
os.environ.setdefault("TABLE_NAME", "life-platform-test")
os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("USER_ID", "matthew")

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_REPO, "lambdas"))

import pytest  # noqa: E402
from coach import (  # noqa: E402
    coach_prediction_evaluator as ev,
    structured_references as REF,
    structured_registry as REG,
    structured_resolver as RES,
    structured_round as RND,
    structured_scoring as SC,
)
from common import public_brief_policy as BPOL, stats_core, structured_prediction_policy as POL  # noqa: E402

# premerge-gate: 6408: walks lambdas/, mcp/, scripts/, deploy/, qa/, www/, site/, .github/, cdk/, config/ and model/ for any reader of the method 2 partition outside the sanctioned set, and for any schedule of the round — a new reader that skips owner_view or public_view, a builder or publisher that names the partition, or a schedule row, must red before merge

ROUND = "2027-01-04"  # a Monday, after the HR regime marker's re-baselining window
SUNDAY = "2027-01-03"
REGISTRY_PIN = "5d23ef26a226fc5776f0da0cb72559a707a6dbfe55c48096d08684cd265f7edf"
GOLDEN = os.path.join(_REPO, "tests", "fixtures", "structured_predictions_6408", "v1_evaluations_golden.json")


def _day(s: str, delta: int) -> str:
    return (datetime.strptime(s, "%Y-%m-%d") + timedelta(days=delta)).strftime("%Y-%m-%d")


def _series(base: float, amp: float, days: int = 120, through: str = SUNDAY, every: int = 1, drift: float = 0.0) -> dict:
    """A deterministic synthetic daily series ending ``through`` (no randomness, no real reading)."""
    out = {}
    for i in range(days):
        if i % every:
            continue
        out[_day(through, -i)] = round(base + amp * math.sin(i * 0.9) + (i * 7 % 5) * amp * 0.1 - drift * i, 2)
    return out


SERIES = {
    "recovery_score": _series(60.0, 12.0),
    "hrv": _series(45.0, 6.0),
    "resting_heart_rate": _series(58.0, 3.0),
    "sleep_duration_hours": _series(7.0, 0.8),
    "sleep_score": _series(80.0, 6.0),
    "deep_pct": _series(18.0, 3.0),
    "rem_pct": _series(22.0, 3.0),
    "weight_lbs": _series(250.0, 0.6, drift=-0.3),
    "steps": _series(9000.0, 1500.0),
    "total_calories_kcal": _series(2200.0, 200.0),
    "total_protein_g": _series(180.0, 25.0),
    "total_volume_kg": _series(9000.0, 800.0, every=2),
}


def readings(metric, start, end):
    s = SERIES.get(metric)
    return None if s is None else sorted((d, v) for d, v in s.items() if start <= d <= end)


def _reply_from(asked, which=None):
    """A model reply that repeats each question's designated reference (or the named one)."""
    answers = []
    for a in asked:
        ref = a["references"][which or a["q"]["designated_reference"]] or a["references"][a["q"]["designated_reference"]]
        if "probability" in ref:
            answers.append({"id": a["q"]["id"], "probability": ref["probability"]})
        else:
            answers.append({"id": a["q"]["id"], "q10": ref["q10"], "q50": ref["q50"], "q90": ref["q90"]})
    return {"answers": answers}


class Invoke:
    """A stand-in for ``bedrock_client.invoke``: returns the queued replies in order and counts its calls."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, body, model_name=None):
        self.calls.append(body)
        reply = self.replies[min(len(self.calls), len(self.replies)) - 1]
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return {"content": [{"type": "text", "text": text}], "usage": {"input_tokens": 3000, "output_tokens": 600}, "model": "synthetic"}


class ConditionFailed(Exception):
    pass


class Table:
    """Keyed like the live table; honours the conditions this change writes and records every call."""

    def __init__(self):
        self.items, self.calls = {}, []

    def put_item(self, Item=None, ConditionExpression=None, **_kw):
        self.calls.append(("put", Item["sk"], ConditionExpression))
        key = (Item["pk"], Item["sk"])
        if ConditionExpression == "attribute_not_exists(sk)" and key in self.items:
            raise ConditionFailed(key)
        self.items[key] = copy.deepcopy(Item)
        return {}

    def get_item(self, Key=None, **_kw):
        self.calls.append(("get", Key["sk"], None))
        item = self.items.get((Key["pk"], Key["sk"]))
        return {"Item": copy.deepcopy(item)} if item else {}

    def query(self, **kw):
        vals = kw["ExpressionAttributeValues"]
        self.calls.append(("query", vals[":pk"], None))
        rows = [
            v
            for (pk, sk), v in sorted(self.items.items())
            if pk == vals[":pk"] and sk.startswith(vals.get(":p") or vals.get(":prefix") or "")
        ]
        return {"Items": copy.deepcopy(rows)}

    def update_item(self, Key=None, ConditionExpression=None, ExpressionAttributeNames=None, ExpressionAttributeValues=None, **_kw):
        self.calls.append(("update", Key["sk"], ConditionExpression))
        item = self.items.get((Key["pk"], Key["sk"]))
        names = ExpressionAttributeNames or {}
        for clause in (ConditionExpression or "").split(" AND "):
            if clause == "attribute_exists(sk)" and item is None:
                raise ConditionFailed(Key)
            if " = " in clause:
                attr, value = clause.split(" = ")
                if (item or {}).get(names.get(attr, attr)) != ExpressionAttributeValues[value]:
                    raise ConditionFailed(Key)
        item.update(
            status=ExpressionAttributeValues[":new"],
            resolution=ExpressionAttributeValues[":r"],
            resolved_at=ExpressionAttributeValues[":at"],
        )
        return {}


@pytest.fixture(autouse=True)
def _complete_food_days(monkeypatch):
    """The shared nutrition day-state rule (PR #6406) is not on this branch's base, so ``nutrition_ready`` is False
    here. Every test but the ones that say otherwise runs as it will once that rule is importable."""
    monkeypatch.setattr(RND, "nutrition_ready", lambda: True)
    monkeypatch.setattr(RES, "nutrition_ready", lambda: True)


def _live(monkeypatch):
    monkeypatch.setattr(POL, "ROUND_LIVE", True)
    return {"switch": lambda: True, "classified": lambda: True, "allow": lambda _f: True}


def _dry_round():
    prep = RND.prepare(ROUND, readings)
    invoke = Invoke(_reply_from(prep["asked"]))
    out = RND.run(None, today=ROUND, persist=False, invoke=invoke, readings=readings)
    assert [(c["system"], c["model"]) for c in invoke.calls] == [(RND.SYSTEM_PROMPT, RND.MODEL)]
    return prep, out


# ── scoring ───────────────────────────────────────────────────────────────────────────────────────
def test_pinball_brier_and_coverage_are_the_stated_scores():
    answer = {"q10": 6.1, "q50": 7.0, "q90": 7.8}
    assert SC.pinball(0.1, 6.1, 7.4) == pytest.approx(0.13)
    assert SC.pinball(0.5, 7.0, 7.4) == pytest.approx(0.20)
    assert SC.pinball(0.9, 7.8, 7.4) == pytest.approx(0.04)
    assert SC.pinball_mean(answer, 7.4) == pytest.approx((0.13 + 0.20 + 0.04) / 3)
    assert SC.pinball_mean({"q10": 7.4, "q50": 7.4, "q90": 7.4}, 7.4) == 0
    assert SC.covered(answer, 6.1) and SC.covered(answer, 7.8) and not SC.covered(answer, 7.81)
    assert SC.brier(0.55, True) == pytest.approx(0.2025) and SC.brier(0.55, False) == pytest.approx(0.3025)
    assert SC.clamp_probability(1.0) == SC.PROB_MAX and SC.clamp_probability(0.0) == SC.PROB_MIN
    assert SC.coverage([True, False, True, True]) == {"covered": 3, "n": 4, "share": 0.75}
    # a wider interval is not free: it costs pinball loss even when it covers
    assert SC.pinball_mean({"q10": 4.0, "q50": 7.0, "q90": 10.0}, 7.4) > SC.pinball_mean(answer, 7.4)


def test_skill_is_a_ratio_of_mean_losses_on_the_same_questions():
    assert SC.skill([1.0, 1.0], [2.0, 2.0]) == pytest.approx(0.5)
    assert SC.skill([3.0], [2.0]) == pytest.approx(-0.5)
    assert SC.skill([], []) is None and SC.skill([1.0], [1.0, 2.0]) is None and SC.skill([1.0], [0.0]) is None


def test_the_bootstrap_resamples_rounds_not_questions_and_is_seeded():
    same = [(f"r{r:02d}", 1.0, 1.0) for r in range(12) for _ in range(7)]
    flat = SC.block_bootstrap_skill(same, resamples=300)
    assert (flat["skill"], flat["lo"], flat["hi"], flat["rounds"], flat["n"]) == (0.0, 0.0, 0.0, 12, 84)
    better = [(f"r{r:02d}", 0.8 + 0.02 * (r % 3), 1.0) for r in range(12) for _ in range(7)]
    one = SC.block_bootstrap_skill(better, resamples=300)
    assert one == SC.block_bootstrap_skill(better, resamples=300) and one["lo"] > 0
    # all of the advantage sits in ONE round: 84 questions, but one round's worth of evidence — the interval must say so
    lumpy = [(f"r{r:02d}", 0.0 if r == 0 else 1.0, 1.0) for r in range(12) for _ in range(7)]
    by_round = SC.block_bootstrap_skill(lumpy, resamples=2000)
    assert by_round["skill"] == pytest.approx(1 / 12) and by_round["lo"] == 0.0
    assert SC.block_bootstrap_skill([], resamples=10) is None
    assert SC.block_bootstrap_skill(same[:7], block_rounds=2, resamples=10) is None


def test_reaching_the_round_count_is_not_a_result():
    def r(lo, hi, rounds=12, n=84):
        return {"skill": (lo + hi) / 2, "lo": lo, "hi": hi, "rounds": rounds, "n": n}

    assert SC.evidence_level(r(0.1, 0.3, rounds=11), r(0.1, 0.3, rounds=11)) == SC.TOO_EARLY
    assert SC.evidence_level(r(0.1, 0.3, rounds=11, n=5000), r(0.1, 0.3, rounds=11, n=5000)) == SC.TOO_EARLY  # answers are not rounds
    assert SC.evidence_level(r(-0.05, 0.2), r(-0.1, 0.25)) == SC.NO_DETECTABLE_DIFFERENCE
    assert SC.evidence_level(r(0.02, 0.2), r(-0.01, 0.25)) == SC.NO_DETECTABLE_DIFFERENCE  # the wider interval governs
    assert SC.evidence_level(r(0.02, 0.2), r(0.01, 0.25)) == SC.BETTER
    assert SC.evidence_level(r(0.02, 0.2), r(0.01, 0.25), [0.03, 0.0]) == SC.BETTER
    assert SC.evidence_level(r(0.02, 0.2), r(0.01, 0.25), [0.03, -0.01]) == SC.NO_DETECTABLE_DIFFERENCE  # loses to another reference
    assert SC.evidence_level(r(-0.3, -0.02), r(-0.35, -0.01)) == SC.WORSE
    assert SC.evidence_level(None, None) == SC.TOO_EARLY and SC.evidence_level(r(0.02, 0.2), None) == SC.NO_DETECTABLE_DIFFERENCE


# ── the registry ──────────────────────────────────────────────────────────────────────────────────
def test_the_registry_is_fixed_data():
    ids = [q["id"] for q in REG.QUESTIONS]
    assert len(ids) == len(set(ids)) == 21
    eligible = set(BPOL.eligible_metrics())
    for q in REG.QUESTIONS:
        assert q["metric"] in eligible and q["metric"] in RND.EVIDENCE_METRICS, q["id"]
        assert BPOL.metric_sources(q["metric"]) == [q["source"]], q["id"]
        assert q["answer"] in (REG.QUANTILES, REG.PROBABILITY) and q["designated_reference"] in REG.REFERENCES
        assert q["contamination"] in (POL.INDIRECT, POL.DIRECT), "no row is classed none: he can read an unsealed forecast"
        assert q["blinded"] is (q["contamination"] == POL.DIRECT), q["id"]  # direct means blinded, and only direct
        assert (q["answer"] == REG.PROBABILITY) is bool(q["threshold_rule"]), q["id"]
        assert q["resolution_rule"] and q["void_rule"] and 1 <= q["settle_days"] <= q["grace_days"]
        assert q["target"]["first_day"] >= 1, "no target on or before the round day"
        if q["designated_reference"] == REG.EWMA:
            assert q["target"]["kind"] == REG.DAILY_LEVEL, "the engine forecasts a day's level only"
    assert {q["family"] for q in REG.QUESTIONS if q["primary"]} == set(REG.PRIMARY_FAMILIES)
    # the pin: an edit to any question changes this hash and must come with a new REGISTRY_VERSION
    assert (REG.REGISTRY_VERSION, REG.registry_sha256()) == ("2.0", REGISTRY_PIN)


# ── targets, thresholds, references ───────────────────────────────────────────────────────────────
def test_one_target_definition_serves_filing_and_resolution():
    r = {_day(SUNDAY, -i): float(i) for i in range(30)}  # the value i days before SUNDAY is i
    assert REF.target_value(r, SUNDAY, {"kind": REG.DAILY_LEVEL, "min_days": 1}) == 0.0
    assert REF.target_value(r, SUNDAY, {"kind": REG.WEEKLY_MEAN, "min_days": 5}) == pytest.approx(3.0)
    assert REF.target_value(r, SUNDAY, {"kind": REG.WEEKLY_CHANGE, "min_days": 4}) == pytest.approx(3.0 - 11.0)
    assert REF.target_value(r, SUNDAY, {"kind": REG.WEEKLY_CHANGE, "min_days": 4}, baseline=10.0) == pytest.approx(-7.0)
    assert REF.target_value(r, SUNDAY, {"kind": REG.WEEKLY_COUNT, "min_days": 0}) == 7.0
    sparse = {d: v for d, v in r.items() if d not in (_day(SUNDAY, -1), _day(SUNDAY, -2), _day(SUNDAY, -3))}
    assert REF.target_value(sparse, SUNDAY, {"kind": REG.WEEKLY_MEAN, "min_days": 5}) is None  # 4 of 7: below the minimum
    assert REF.target_value(sparse, SUNDAY, {"kind": REG.WEEKLY_COUNT, "min_days": 0}) == 4.0  # a count is never void
    assert REF.target_value({}, SUNDAY, {"kind": REG.DAILY_LEVEL, "min_days": 1}) is None


def test_references_are_built_from_readings_before_the_round_day_only():
    asked, not_asked = RND.build_questions(ROUND, SERIES)
    assert not not_asked and len(asked) == 21
    future = {m: {**s, ROUND: 9e6, _day(ROUND, 1): 9e6} for m, s in SERIES.items()}  # readings on and after the round day
    again, _ = RND.build_questions(ROUND, future)
    assert [(a["terms"], a["references"]) for a in again] == [(a["terms"], a["references"]) for a in asked]
    for a in asked:
        q = a["q"]
        assert a["references"][q["designated_reference"]], q["id"]
        assert (a["references"][REG.EWMA] is not None) is (q["target"]["kind"] == REG.DAILY_LEVEL), q["id"]
        for ref in filter(None, a["references"].values()):
            if q["answer"] == REG.PROBABILITY:
                assert SC.PROB_MIN <= ref["probability"] <= SC.PROB_MAX
            else:
                assert q["bounds"][0] <= ref["q10"] <= ref["q50"] <= ref["q90"] <= q["bounds"][1]


def test_each_reference_is_the_statistic_it_is_named_for():
    by_id = {a["q"]["id"]: a for a in RND.build_questions(ROUND, SERIES)[0]}
    sleep = SERIES["sleep_duration_hours"]
    last28 = [sleep[_day(SUNDAY, -i)] for i in range(28)]
    d1 = by_id["sleep_duration_hours.d1.q"]["references"]
    assert d1[REG.HISTORY]["q50"] == pytest.approx(REF.percentile(last28, 0.5), abs=1e-4) and d1[REG.HISTORY]["n"] == 28
    assert d1[REG.NOTHING_CHANGES]["latest"] == sleep[SUNDAY]
    moves = [sleep[_day(SUNDAY, -i)] - sleep[_day(SUNDAY, -i - 2)] for i in range(54)]  # the lead of d1 is 2 days
    assert d1[REG.NOTHING_CHANGES]["q50"] == pytest.approx(sleep[SUNDAY] + REF.percentile(moves, 0.5), abs=1e-4)
    fc = stats_core.ewma_forecast([sleep[_day(SUNDAY, -i)] for i in range(59, -1, -1)], horizon=2, confidence=0.80)
    assert d1[REG.EWMA]["q50"] == pytest.approx(fc["point"], abs=1e-4) and d1[REG.EWMA]["model"] == "ewma-v1"
    # a probability's threshold is the trailing median, frozen; its history reference is the smoothed share at or above it
    p = by_id["sleep_duration_hours.d1.p"]
    assert p["terms"]["threshold"] == round(REF.percentile(last28, 0.5), 2)
    hits = sum(1 for v in last28 if v >= p["terms"]["threshold"])
    assert p["references"][REG.HISTORY]["probability"] == pytest.approx((hits + 1) / 30, abs=1e-4)
    # the weight question freezes the prior week's mean and asks for the change from it
    w = by_id["weight_lbs.w1.change.q"]
    assert w["terms"]["baseline"] == pytest.approx(sum(SERIES["weight_lbs"][_day(SUNDAY, -i)] for i in range(7)) / 7, abs=1e-3)
    assert by_id["total_protein_g.w1.mean.p"]["terms"] == {
        "line": None,
        "threshold": round(REF.percentile([SERIES["total_protein_g"][_day(SUNDAY, -i)] for i in range(28)], 0.5)),
        "baseline": None,
    }


def test_heart_rate_metrics_never_read_across_the_regime_marker():
    from health import hr_regime

    marker = hr_regime.HR_REGIME_MARKERS[0]["date"]
    assert REF.regime_of("recovery_score", ROUND) == (f"hr-{marker}", _day(marker, 1))
    assert REF.regime_of("sleep_duration_hours", ROUND) == ("none", None)
    span = {_day(marker, i): 50.0 for i in range(-20, 21)}
    kept = REF.usable(span, "recovery_score", _day(marker, 20))
    assert min(kept) == _day(marker, 1) and len(kept) == 20
    assert len(REF.usable(span, "sleep_duration_hours", _day(marker, 20))) == 41
    # too few usable days: the reference is absent and the question is not asked — never a guess from mixed regimes
    early = _day(marker, 9)
    asked, not_asked = RND.build_questions(early, {m: _series(60.0, 10.0, through=_day(early, -1)) for m in SERIES})
    assert not_asked["recovery_score.d1.q"] in ("designated_reference_unavailable", "frozen_term_unavailable")
    assert "sleep_duration_hours.d1.q" in {a["q"]["id"] for a in asked}


# ── the evidence view ─────────────────────────────────────────────────────────────────────────────
def test_only_publication_eligible_series_reach_the_forecaster(monkeypatch):
    items = RND.public_eligible_evidence(ROUND, readings)
    assert [i["metric"] for i in items] == list(RND.EVIDENCE_METRICS)
    assert all(i["tier"] == RND.PUBLIC_TIER and i["to"] == SUNDAY and max(d for d, _v in i["readings"]) <= SUNDAY for i in items)
    assert set(RND.EVIDENCE_METRICS) <= set(BPOL.eligible_metrics())
    monkeypatch.setattr(BPOL, "eligible_metrics", lambda: [m for m in RND.EVIDENCE_METRICS if m != "total_protein_g"])
    shown = RND.public_eligible_evidence(ROUND, readings)
    assert "total_protein_g" not in [i["metric"] for i in shown]
    prep = RND.prepare(ROUND, readings)
    assert "total_protein_g" not in prep["user"] and prep["not_asked"]["total_protein_g.w1.mean.p"] == "readings_unavailable"
    # a metric that was never in the policy's list cannot be added by naming it
    assert RND.public_eligible_evidence(ROUND, readings, metrics=("journal_mood", "recovery_score"))[0]["metric"] == "recovery_score"


def test_a_round_whose_inputs_are_not_publishable_makes_no_model_call(monkeypatch):
    monkeypatch.setattr(RND.NP, "is_publishable", lambda _r: False)
    invoke = Invoke({"answers": []})
    assert RND.run(None, today=ROUND, persist=False, invoke=invoke, readings=readings) == {
        "status": "refused",
        "reason": "inputs_not_publishable",
    }
    assert invoke.calls == []


# ── validation, the model call, the rows ──────────────────────────────────────────────────────────
def test_a_valid_reply_becomes_frozen_rows():
    prep, out = _dry_round()
    assert (out["status"], out["asked"], out["calls"]) == ("dry_run", 21, 1)
    rnd = out["round"]
    assert rnd["sk"] == f"ROUND#{ROUND}" and rnd["registry_sha256"] == REG.registry_sha256() and len(rnd["questions"]) == 21
    assert rnd["evidence_sha256"] == RND.canonical_sha256(rnd["evidence"]) == RND.canonical_sha256(prep["items"])
    for row in rnd["questions"]:
        assert row["pk"] == POL.PARTITION_PK and row["sk"] == f"ROUND#{ROUND}#Q#{row['question_id']}"
        assert (row["method_version"], row["registry_version"], row["status"]) == ("2.0", "2.0", "open")
        assert (
            row["model"]["name"] == RND.MODEL
            and row["prompt_version"] == RND.PROMPT_VERSION
            and row["prompt_sha256"] == RND.prompt_sha256()
        )
        assert row["evidence_sha256"] == rnd["evidence_sha256"] and row["references_shown"] is True
        assert row["data_through"] == SUNDAY and row["target"]["window_start"] > ROUND
        assert row["resolves_from"] > row["target"]["window_end"] and row["void_from"] >= row["resolves_from"]
        assert row["references"][row["designated_reference"]] and row["resolution_rule"] and row["void_rule"]
        frozen = {k: v for k, v in row.items() if k not in ("pk", "sk", "row_sha256", "status")}
        assert row["row_sha256"] == RND.canonical_sha256(frozen)
    assert rnd["round_sha256"] == RND.canonical_sha256(sorted(r["row_sha256"] for r in rnd["questions"]))
    blinded = {r["question_id"] for r in rnd["questions"] if r["blinded"]}
    assert blinded == {"total_protein_g.w1.mean.p", "total_volume_kg.w1.lifting_days.p"}
    assert all(a["q"]["id"] in prep["user"] for a in prep["asked"]) and "nothing_changes" in prep["user"]


def test_a_reply_is_filed_whole_or_not_at_all():
    asked = RND.prepare(ROUND, readings)["asked"]
    good = _reply_from(asked)
    assert RND.validate_answers(good, asked)[1] == []

    def broken(change):
        reply = copy.deepcopy(good)
        change(reply["answers"])
        answers, findings = RND.validate_answers(reply, asked)
        assert answers is None and findings, change
        return findings

    quant = next(i for i, a in enumerate(good["answers"]) if "q10" in a)
    prob = next(i for i, a in enumerate(good["answers"]) if "probability" in a)
    broken(lambda a: a.pop())  # one question unanswered
    broken(lambda a: a.append(dict(a[0])))  # answered twice
    broken(lambda a: a.append({"id": "made_up.d1.q", "q10": 1, "q50": 2, "q90": 3}))  # not a question that was asked
    broken(lambda a: a[quant].update(q10=a[quant]["q90"] + 1))  # crossing quantiles
    broken(lambda a: a[quant].update(q10=a[quant]["q50"], q90=a[quant]["q50"]))  # a zero-width interval
    broken(lambda a: a[quant].update(q90=1e6))  # outside the metric's bounds
    broken(lambda a: a[quant].update(q50="about sixty"))  # not a number
    broken(lambda a: a[quant].update(q50=float("nan")))
    broken(lambda a: a[quant].update(probability=0.5))  # a probability on a quantile question
    broken(lambda a: a[prob].update(probability=1.0))  # outside the allowed range
    broken(lambda a: a[prob].update(q10=1, q50=2, q90=3))  # quantiles on a probability question
    assert RND.validate_answers("not json", asked)[0] is None and RND.validate_answers({"answers": {}}, asked)[0] is None


def test_one_correction_then_the_round_is_not_filed(monkeypatch):
    asked = RND.prepare(ROUND, readings)["asked"]
    good = _reply_from(asked)
    retried = Invoke("no json here", good)
    assert RND.run(None, today=ROUND, persist=False, invoke=retried, readings=readings)["status"] == "dry_run"
    assert len(retried.calls) == 2 and "refused" in retried.calls[1]["messages"][0]["content"]
    table, bad = Table(), Invoke({"answers": []}, {"answers": []}, good)
    out = RND.run(table, today=ROUND, invoke=bad, readings=readings, **_live(monkeypatch))
    assert (out["status"], out["reason"], len(bad.calls)) == ("not_filed", "answers_invalid", 2)  # never a third try
    row = table.items[(POL.PARTITION_PK, f"ROUND#{ROUND}")]
    assert row["status"] == "not_filed" and "questions" not in row
    again = RND.run(table, today=ROUND, invoke=bad, readings=readings, **_live(monkeypatch))
    assert again["status"] == "exists" and len(bad.calls) == 2  # recorded once; the round is not asked again


# ── the switches: everything ships off ────────────────────────────────────────────────────────────
def test_it_ships_off_and_nothing_schedules_it():
    assert POL.ROUND_LIVE is False
    table, invoke = Table(), Invoke({"answers": []})
    assert RND.run(table, today=ROUND, invoke=invoke, readings=readings) == {"status": "off", "reason": "committed_switch_off"}
    assert RES.resolve_due(table, ROUND) == {"status": "off"}
    assert table.calls == [] and invoke.calls == []
    assert RND.partition_classified() is False, "the class lands with the SCHEMA.md row, before the first round"
    for rel in ("config/schedules.json", "cdk/stacks/compute_stack.py", "cdk/stacks/email_stack.py", "cdk/stacks/role_policies_compute.py"):
        path = os.path.join(_REPO, rel)
        if os.path.exists(path):
            text = open(path, encoding="utf-8").read()
            assert "structured_round" not in text and "structured-predictions" not in text and "structured_predictions" not in text, rel


def test_every_lock_must_open_before_a_round_is_filed(monkeypatch):
    live = _live(monkeypatch)
    table, invoke = Table(), Invoke({"answers": []})

    def run(today=ROUND, **over):
        return RND.run(table, today=today, invoke=invoke, readings=readings, **{**live, **over})

    assert run(switch=lambda: False) == {"status": "off", "reason": "runtime_switch_off"}
    assert run(classified=lambda: False) == {"status": "off", "reason": "partition_unclassified"}
    assert run(today=_day(ROUND, 1)) == {"status": "refused", "reason": "not_the_round_day"}
    assert run(allow=lambda _f: False) == {"status": "paused", "feature": RND.BUDGET_FEATURE}
    assert table.calls == [] and invoke.calls == []
    assert RND.runtime_switch_on(lambda Name: {"Parameter": {"Value": " on "}}) is True
    assert RND.runtime_switch_on(lambda Name: {"Parameter": {"Value": "ON"}}) is False
    assert RND.runtime_switch_on(lambda Name: (_ for _ in ()).throw(RuntimeError("no parameter"))) is False


# ── create-only writes ────────────────────────────────────────────────────────────────────────────
def test_a_filed_round_is_never_answered_twice_and_no_row_is_overwritten(monkeypatch):
    live = _live(monkeypatch)
    asked = RND.prepare(ROUND, readings)["asked"]
    table, invoke = Table(), Invoke(_reply_from(asked))
    out = RND.run(table, today=ROUND, invoke=invoke, readings=readings, **live)
    assert (out["status"], out["rows_written"], len(invoke.calls)) == ("filed", 21, 1)
    assert "round" not in out and "answers" not in json.dumps(out)  # a live run returns counts, never an answer
    puts = [c for c in table.calls if c[0] == "put"]
    assert len(puts) == 22 and puts[0][1] == f"ROUND#{ROUND}" and all(c[2] == "attribute_not_exists(sk)" for c in puts)
    before = copy.deepcopy(table.items)
    other = Invoke(_reply_from(asked, which=REG.NOTHING_CHANGES))  # a different answer set
    again = RND.run(table, today=ROUND, invoke=other, readings=readings, **live)
    assert again == {"status": "exists", "round_id": ROUND, "restored": 0} and other.calls == [] and table.items == before
    # a question row lost after filing is restored from the round's own frozen copy — the same answer, no model call
    lost = (POL.PARTITION_PK, f"ROUND#{ROUND}#Q#recovery_score.d1.q")
    del table.items[lost]
    assert RND.run(table, today=ROUND, invoke=other, readings=readings, **live)["restored"] == 1
    assert table.items == before and other.calls == []
    assert RND.put_new(table, {**before[lost], "answer": {"q10": 1, "q50": 2, "q90": 3}}) is False and table.items == before


# ── the resolver ──────────────────────────────────────────────────────────────────────────────────
def _row(question_id):
    return next(copy.deepcopy(r) for r in _dry_round()[1]["round"]["questions"] if r["question_id"] == question_id)


def test_a_row_resolves_on_its_own_frozen_rule_and_scores_the_references_on_the_same_value():
    row = _row("sleep_duration_hours.d1.q")
    target = row["target"]["window_end"]
    assert RES.resolve_row(row, {target: 7.4}, target) is None  # not before resolves_from
    got = RES.resolve_row(row, {target: 7.4}, row["resolves_from"])
    assert got["status"] == "resolved" and got["resolution"]["value"] == 7.4
    assert got["resolution"]["score"] == {
        "pinball": round(SC.pinball_mean(row["answer"], 7.4), 6),
        "covered": SC.covered(row["answer"], 7.4),
    }
    assert set(got["resolution"]["reference_scores"]) == set(REG.REFERENCES)
    assert got["resolution"]["reference_scores"][REG.HISTORY]["pinball"] == round(SC.pinball_mean(row["references"][REG.HISTORY], 7.4), 6)
    prob = _row("recovery_score.d1.p")
    hit = RES.resolve_row(prob, {prob["target"]["window_end"]: prob["threshold"]}, prob["resolves_from"])["resolution"]
    assert hit["happened"] is True and hit["score"] == {"brier": round(SC.brier(prob["answer"]["probability"], True), 6)}
    weight = _row("weight_lbs.w1.change.q")
    week = {_day(weight["target"]["window_end"], -i): weight["target"]["baseline"] - 2.0 for i in range(7)}
    assert RES.resolve_row(weight, week, weight["resolves_from"])["resolution"]["value"] == -2.0  # from the FROZEN baseline
    # the registry is not consulted at resolution: a row keeps the rule it was filed with
    row["target"]["min_days"], row["question_id"] = 1, "no_longer_in_the_registry"
    assert RES.resolve_row(row, {target: 7.4}, row["resolves_from"])["status"] == "resolved"


def test_missing_readings_void_the_forecaster_and_the_references_alike():
    row = _row("recovery_score.w1.mean.q")
    end = row["target"]["window_end"]
    four = {_day(end, -i): 60.0 for i in range(4)}
    assert RES.resolve_row(row, four, row["resolves_from"]) is None  # inside the grace period: it waits
    assert RES.resolve_row(row, None, row["void_from"]) is None  # a read error is never a void
    void = RES.resolve_row(row, four, row["void_from"])
    assert void == {
        "status": "void",
        "resolution": {"void_reason": "missing_readings", "resolved_on": row["void_from"], "resolver_version": "2.0"},
    }
    assert "score" not in void["resolution"] and "reference_scores" not in void["resolution"]
    lifting = _row("total_volume_kg.w1.lifting_days.p")  # no session all week is a count of zero, not a void
    zero = RES.resolve_row(lifting, {}, lifting["resolves_from"])
    assert zero["status"] == "resolved" and zero["resolution"]["value"] == 0.0 and zero["resolution"]["happened"] is False


def test_a_resolved_row_is_never_written_again(monkeypatch):
    live = _live(monkeypatch)
    table = Table()
    RND.run(table, today=ROUND, invoke=Invoke(_reply_from(RND.prepare(ROUND, readings)["asked"])), readings=readings, **live)
    later = dict(SERIES)
    later["sleep_duration_hours"] = {**SERIES["sleep_duration_hours"], **{_day(ROUND, k): 7.0 + 0.1 * k for k in range(1, 8)}}
    after = lambda m, s, e: sorted((d, v) for d, v in later.get(m, {}).items() if s <= d <= e)  # noqa: E731
    stats = RES.resolve_due(table, _day(ROUND, 2), after)
    assert (stats["status"], stats["open"], stats["resolved"], stats["void"]) == ("ok", 21, 2, 0)  # d1.q and d1.p
    key = (POL.PARTITION_PK, f"ROUND#{ROUND}#Q#sleep_duration_hours.d1.q")
    settled = copy.deepcopy(table.items[key])
    assert settled["status"] == "resolved" and float(settled["resolution"]["value"]) == pytest.approx(7.1)
    assert RES.write_resolution(table, settled, {"status": "void", "resolution": {"void_reason": "x"}}) is False
    assert table.items[key] == settled
    final = RES.resolve_due(table, _day(ROUND, 20), after)  # every window closed, most readings never arrived
    assert final["open"] == 19 and final["resolved"] + final["void"] == 19 and table.items[key] == settled
    assert {r["status"] for (_pk, sk), r in table.items.items() if POL.is_question_sk(sk)} == {"resolved", "void"}
    # an erratum is appended beside the row; the row keeps what it said
    assert RES.file_erratum(table, settled, "synthetic source fault", 7.3, "2027-01-20T00:00:00+00:00") is True
    assert RES.file_erratum(table, settled, "a second write of the same erratum", 7.2, "2027-01-20T00:00:00+00:00") is False
    assert table.items[key] == settled
    assert table.items[(POL.PARTITION_PK, key[1] + "#ERRATUM#2027-01-20T00:00:00+00:00")]["fault"] == "synthetic source fault"


def test_the_rehearsal_script_refuses_an_open_round_and_a_path_inside_the_repository():
    sys.path.insert(0, os.path.join(_REPO, "scripts"))
    import structured_round_shakedown as SH

    outside = os.path.join(os.path.dirname(_REPO), "elsewhere", "out.json")
    assert SH.refuse(ROUND, outside, _day(ROUND, 10)) == ""
    assert "not a Monday" in SH.refuse(_day(ROUND, 1), outside, _day(ROUND, 30))
    assert "not all closed" in SH.refuse(ROUND, outside, _day(ROUND, 9))  # a rehearsal never shows an open prediction
    assert "inside the repository" in SH.refuse(ROUND, os.path.join(_REPO, "tests", "out.json"), _day(ROUND, 10))
    assert SH.refuse("next week", outside, ROUND)
    with pytest.raises(RuntimeError):
        SH.ReadOnlyTable(Table()).put_item(Item={})


# ── nutrition: the shared complete-day rule (owner amendment 2026-11-29) ──────────────────────────
def test_nutrition_questions_wait_for_the_shared_day_state_rule(monkeypatch):
    from health import nutrition_logging as NL

    monkeypatch.undo()  # the real readiness check, without the fixture's stand-in
    protein = "total_protein_g.w1.mean.p"
    q = REG.BY_ID[protein]
    assert (q["completeness"], q["target"]["kind"], q["target"]["min_days"]) == (REG.NUTRITION_DAY_STATE, REG.WEEKLY_MEAN, 4)
    assert {x["id"] for x in REG.QUESTIONS if x["metric"] in RND.NUTRITION_METRICS} == {protein}
    if hasattr(NL, "min_complete_days"):  # once PR #6406 is merged: the registry's frozen minimum IS the shared rule's
        assert RND.nutrition_ready() is True and NL.min_complete_days(7) == q["target"]["min_days"]
        return
    assert RND.nutrition_ready() is False
    prep = RND.prepare(ROUND, readings)
    assert prep["not_asked"] == {protein: "nutrition_day_state_unavailable"} and len(prep["asked"]) == 20
    assert not set(RND.NUTRITION_METRICS) & {i["metric"] for i in prep["items"]} and "total_protein_g" not in prep["user"]


def test_a_week_under_four_complete_food_days_is_void_for_everyone(monkeypatch):
    row = _row("total_protein_g.w1.mean.p")
    end = row["target"]["window_end"]
    three = {_day(end, -i): 190.0 for i in range(3)}  # the reader returns complete days only
    assert RES.resolve_row(row, three, row["resolves_from"]) is None
    void = RES.resolve_row(row, three, row["void_from"])
    assert void["status"] == "void" and "score" not in void["resolution"] and "reference_scores" not in void["resolution"]
    four = {**three, _day(end, -5): 150.0}
    got = RES.resolve_row(row, four, row["resolves_from"])["resolution"]
    assert (
        got["value"] == 180.0
        and got["happened"] is (180.0 >= row["threshold"])
        and set(got["reference_scores"]) == {REG.NOTHING_CHANGES, REG.HISTORY}
    )
    monkeypatch.setattr(RES, "nutrition_ready", lambda: False)  # the rule is not importable: the row waits, whatever the day
    assert RES.resolve_row(row, four, row["void_from"]) is None
    assert RES.resolve_row(_row("recovery_score.d1.q"), {_day(ROUND, 1): 60.0}, _day(ROUND, 2))["status"] == "resolved"


# ── sealed answers: the commitment, the public view, the Site API's read door ─────────────────────
SENTINEL = 0.4242


def _sealed_and_open():
    rows = _dry_round()[1]["round"]
    sealed = next(copy.deepcopy(r) for r in rows["questions"] if r["blinded"])
    sealed["answer"] = {"probability": SENTINEL}
    return rows, sealed, next(copy.deepcopy(r) for r in rows["questions"] if not r["blinded"])


def test_a_blinded_rows_hash_is_a_salted_commitment():
    rows, sealed, plain = _sealed_and_open()
    assert "commitment_nonce" not in plain and len(sealed["commitment_nonce"]) == 32
    a = RND.prepare(ROUND, readings)["asked"]
    blinded = next(x for x in a if x["q"]["blinded"])
    common = {"filed_at": "2027-01-04T17:00:00+00:00"}
    one = RND.question_row(ROUND, blinded, {"probability": 0.6}, common, nonce=lambda: "a" * 32)
    two = RND.question_row(ROUND, blinded, {"probability": 0.6}, common, nonce=lambda: "b" * 32)
    assert one["row_sha256"] != two["row_sha256"], "the same answer under another nonce must not hash alike"
    frozen = {k: v for k, v in one.items() if k not in ("pk", "sk", "row_sha256", "status")}
    assert one["row_sha256"] == RND.canonical_sha256(frozen), "the published nonce lets anyone check the commitment"
    assert "commitment_nonce" not in POL.owner_view(one) and POL.owner_view(one)["row_sha256"] == one["row_sha256"]
    seen_round = POL.owner_view(rows)  # the round row's embedded copies are sealed the same way
    assert all("answer" not in q for q in seen_round["questions"] if q["blinded"]) and SENTINEL != 0


def test_the_public_view_is_an_allowlist_and_is_off():
    rows, sealed, plain = _sealed_and_open()
    assert POL.PUBLIC_LIVE is False
    assert POL.public_view(sealed) is None and POL.public_view(plain) is None and POL.public_view(rows) is None
    seen = POL.public_view(sealed, live=True)
    assert set(seen) <= set(POL.PUBLIC_SEALED_FIELDS) and seen["row_sha256"] == sealed["row_sha256"]
    assert not {"answer", "references", "commitment_nonce", "target", "pk", "sk"} & set(seen) and str(SENTINEL) not in json.dumps(seen)
    assert not {"answer", "references", "commitment_nonce"} & set(POL.PUBLIC_SEALED_FIELDS)
    shown = POL.public_view(plain, live=True)
    assert shown["answer"] == plain["answer"] and set(shown) <= set(POL.PUBLIC_QUESTION_FIELDS), "filed in the open: pre-registered"
    opened = POL.public_view({**sealed, "status": POL.RESOLVED, "resolution": {"value": 1.0}}, live=True)
    assert opened["answer"] == {"probability": SENTINEL} and opened["commitment_nonce"] == sealed["commitment_nonce"]
    rnd = POL.public_view(rows, live=True)
    assert "evidence" not in rnd and "usage" not in rnd and len(rnd["questions"]) == 21
    assert all("answer" not in q for q in rnd["questions"] if q["blinded"]) and any("answer" in q for q in rnd["questions"])
    assert POL.public_view({"pk": POL.PARTITION_PK, "sk": "SOMETHING#else", "answer": 1}, live=True) is None
    assert POL.public_view({**plain, "private_note": "x"}, live=True).get("private_note") is None  # an unlisted field never leaves


class _AnyTable:
    """A table that answers every read with the same rows — the worst case for a gate keyed on the request."""

    def __init__(self, rows):
        self.rows, self.asked = rows, []

    def _pk(self, kw):
        vals = kw.get("ExpressionAttributeValues") or {}
        if ":pk" in vals:
            return vals[":pk"]
        cond = kw.get("KeyConditionExpression")
        try:
            return cond._values[0]._values[1] if cond.expression_operator == "AND" else cond._values[1]
        except Exception:  # noqa: BLE001
            return None

    def query(self, **kw):
        pk = self._pk(kw)
        self.asked.append(pk)
        return {"Items": [copy.deepcopy(r) for r in self.rows if r["pk"] == pk], "Count": 0}

    def scan(self, **kw):
        self.asked.append("SCAN")
        return {"Items": copy.deepcopy(self.rows)}

    def get_item(self, Key=None, **kw):
        self.asked.append(Key["pk"])
        hit = [r for r in self.rows if (r["pk"], r["sk"]) == (Key["pk"], Key["sk"])]
        return {"Item": copy.deepcopy(hit[0])} if hit else {}


def test_no_row_of_the_partition_leaves_through_the_site_apis_read_door(monkeypatch):
    from boto3.dynamodb.conditions import Key
    from web import narrative_publication as NPG

    rows, sealed, plain = _sealed_and_open()
    gated = NPG.wrap(_AnyTable([sealed, plain, rows]))
    by_values = {"KeyConditionExpression": "pk = :pk", "ExpressionAttributeValues": {":pk": POL.PARTITION_PK}}
    by_key = {"KeyConditionExpression": Key("pk").eq(POL.PARTITION_PK) & Key("sk").begins_with("ROUND#")}
    projected = {**by_key, "ProjectionExpression": "answer"}  # a projection that leaves no key on the row
    for kw in (by_values, by_key, projected):
        assert gated.query(**kw)["Items"] == [], kw
    assert "Item" not in gated.get_item(Key={"pk": sealed["pk"], "sk": sealed["sk"]})
    assert [r for r in gated.scan()["Items"] if r.get("pk") == POL.PARTITION_PK or "answer" in r] == []
    monkeypatch.setattr(POL, "PUBLIC_LIVE", True)  # the day the presentation is approved: unsealed rows, sealed commitments
    out = gated.query(**by_key)["Items"]
    assert len(out) == 3 and str(SENTINEL) not in json.dumps(out, default=str)
    assert [r for r in out if r.get("blinded") and r.get("question_id")][0].keys() <= set(POL.PUBLIC_SEALED_FIELDS)
    assert "commitment_nonce" not in json.dumps(gated.scan()["Items"], default=str)
    got = gated.get_item(Key={"pk": sealed["pk"], "sk": sealed["sk"]})["Item"]
    assert "answer" not in got and got["row_sha256"] == sealed["row_sha256"]


def test_a_sealed_row_never_appears_in_the_built_public_ledger(monkeypatch):
    """End to end over the route the static build's snapshot is made from (/api/ledger_export): with a sealed row in
    the table, the served payload carries none of it — and the same holds with the public switch on."""
    from web import narrative_publication as NPG, site_api_ledger_export as LE

    rows, sealed, plain = _sealed_and_open()
    for live in (False, True):
        monkeypatch.setattr(POL, "PUBLIC_LIVE", live)
        raw = _AnyTable([sealed, plain, rows])
        resp = LE.handle_ledger_export({"queryStringParameters": {}}, fetch=lambda: LE.fetch_rows(_table=NPG.wrap(raw)), today=ROUND)
        body = resp["body"] if isinstance(resp.get("body"), str) else json.dumps(resp, default=str)
        assert resp.get("statusCode") == 200, body[:300]
        assert raw.asked and POL.PARTITION_PK not in raw.asked, "the export reads coach partitions only"
        for needle in (str(SENTINEL), sealed["commitment_nonce"], "ROUND#", POL.SOURCE_NAME, sealed["question_id"]):
            assert needle not in body, needle
    from web import publication_snapshot

    assert POL.PARTITION_PK not in publication_snapshot.partitions()


#: Everything outside lambdas/ and mcp/ that may name the partition, and why (the same rule as PARTITION_READERS).
OTHER_NAMERS = {
    "scripts/structured_round_shakedown.py": "the rehearsal: read-only source reads, refuses an open round, writes outside the repo",
    "scripts/gate_census_proofs.py": "this gate's own mutation record (text only)",
}


def test_nothing_that_builds_or_publishes_names_the_partition():
    """The static build, the generated-JSON writers, the public archive, the feeds and image generators, the export
    function, the deploy scripts, the QA harness and the workflows: none names the partition or its modules."""
    needles = (POL.SOURCE_NAME, "structured_prediction_policy", "structured_round", "structured_resolver", "structured_registry")
    found = set()
    for top in ("scripts", "deploy", "qa", "www", "site", ".github", "cdk", "config", "model"):
        for root, dirs, files in os.walk(os.path.join(_REPO, top)):
            dirs[:] = [d for d in dirs if d not in ("node_modules", "dist", ".astro", "cdk.out", "__pycache__", "fonts")]
            for name in files:
                if name.endswith((".py", ".mjs", ".js", ".ts", ".astro", ".json", ".yml", ".yaml", ".sh", ".html", ".xml")):
                    path = os.path.join(root, name)
                    try:
                        text = open(path, encoding="utf-8").read()
                    except (UnicodeDecodeError, OSError):
                        continue
                    if any(n in text for n in needles):
                        found.add(os.path.relpath(path, _REPO))
    assert found == set(OTHER_NAMERS), sorted(found ^ set(OTHER_NAMERS))
    for rel in (
        "lambdas/operational/public_archive.py",
        "lambdas/operational/public_archive_registry.py",
        "lambdas/operational/data_export_lambda.py",
    ):
        assert not any(n in open(os.path.join(_REPO, rel), encoding="utf-8").read() for n in needles), rel


# ── the version boundary: method 1 is untouched ───────────────────────────────────────────────────
V1_TODAY = "2026-12-20"
V1_COACH = "sleep_coach"


def _v1_sources(source, start, end, include_pilot=False):
    """Synthetic source rows for the method 1 sample: a rising series, a flat one, and a gap on one target day."""
    rows = []
    for i in range(60):
        d = _day(V1_TODAY, -i)
        if not (start <= d <= end):
            continue
        if source == "whoop":
            rows.append({"sk": f"DATE#{d}", "sleep_duration_hours": round(7.5 - 0.02 * i + 0.3 * math.sin(i), 3), "sleep_score": 80.0})
        elif source == "withings" and d != "2026-12-15":
            rows.append({"sk": f"DATE#{d}", "weight_lbs": round(250.0 + 0.4 * i, 2)})
    return sorted(rows, key=lambda r: r["sk"])


def _v1_predictions():
    def pred(pid, created, spec, subdomain="sleep"):
        return {
            "pk": f"COACH#{V1_COACH}",
            "sk": f"PREDICTION#{pid}",
            "prediction_id": pid,
            "coach_id": V1_COACH,
            "subdomain": subdomain,
            "created_date": created,
            "claim_natural": f"synthetic method 1 call {pid}",
            "confidence": 0.5,
            "status": "pending",
            "evaluation": spec,
        }

    def point(metric, target, tol, created, days):
        return {
            "type": "point",
            "metric": metric,
            "condition": "within",
            "threshold": target,
            "tolerance": tol,
            "tolerance_rule": "synthetic",
            "target_date": _day(created, days),
            "evaluation_window_days": days,
        }

    def direction(metric, way, created, days):
        return {
            "type": "directional",
            "metric": metric,
            "condition": way,
            "threshold": None,
            "evaluation_window_days": days,
            "window_start": created,
            "window_end": _day(created, days),
        }

    return [
        pred("pred_v1_point_hit", "2026-12-10", point("sleep_duration_hours", 7.3, 1.0, "2026-12-10", 7)),
        pred("pred_v1_point_miss", "2026-12-10", point("sleep_duration_hours", 3.0, 0.5, "2026-12-10", 7)),
        pred("pred_v1_dir_up", "2026-12-08", direction("sleep_duration_hours", "up", "2026-12-08", 7)),
        pred("pred_v1_dir_flat", "2026-12-08", direction("sleep_score", "up", "2026-12-08", 7)),
        pred("pred_v1_weight_down", "2026-11-15", direction("weight_lbs", "down", "2026-11-15", 28), "body_composition"),
        pred("pred_v1_point_gap", "2026-11-17", point("weight_lbs", 252.0, 2.0, "2026-11-17", 28), "body_composition"),
        pred(
            "pred_v1_machine",
            "2026-12-10",
            {"type": "machine", "metric": "sleep_score", "condition": ">=", "threshold": 75.0, "evaluation_window_days": 7},
        ),
        pred("pred_v1_window_open", "2026-12-19", point("sleep_duration_hours", 7.0, 1.0, "2026-12-19", 7)),
    ]


def v1_sample_evaluations(evaluator) -> dict:
    """The evaluator's own main loop over the method 1 sample, with its source read replaced and nothing written."""
    saved = evaluator._fetch_range
    evaluator._fetch_range = _v1_sources
    try:
        evaluations, stats = evaluator._evaluate_all(_v1_predictions(), V1_TODAY, write=False)
    finally:
        evaluator._fetch_range = saved
    return json.loads(json.dumps({"evaluations": evaluations, "stats": stats}, sort_keys=True, default=str))


def test_method_1_grades_are_what_they_were_before_this_change():
    """The golden file was generated by ``v1_sample_evaluations`` over ``coach_prediction_evaluator.py`` as it stood on
    origin/main (bba547cd9) before this change. The evaluator on this branch must return the same thing."""
    got = v1_sample_evaluations(ev)
    want = json.load(open(GOLDEN, encoding="utf-8"))
    assert got == want
    statuses = {e["prediction_id"]: e["status"] for e in got["evaluations"]}
    assert len(statuses) >= 6 and {"confirmed", "refuted"} <= set(statuses.values()), "the sample must exercise real grades"


def test_the_method_1_scan_never_reads_the_method_2_partition(monkeypatch):
    table = Table()
    v2 = {"pk": POL.PARTITION_PK, "sk": f"ROUND#{ROUND}#Q#recovery_score.d1.q", "status": "open", "method_version": "2.0"}
    table.items[(v2["pk"], v2["sk"])] = v2
    monkeypatch.setattr(ev, "table", table)
    predictions, ungradeable = ev._fetch_predictions()
    queried = {c[1] for c in table.calls if c[0] == "query"}
    assert predictions == [] and ungradeable == [] and POL.PARTITION_PK not in queried and len(queried) >= 3
    assert table.items[(v2["pk"], v2["sk"])] == v2
    assert not any(pk.startswith("COACH#") for pk in (POL.PARTITION_PK,)) and not POL.ROUND_SK_PREFIX.startswith("PREDICTION#")


def test_the_version_is_a_read_time_label_for_method_1_and_a_stamp_for_method_2():
    for v1 in _v1_predictions():
        assert "method_version" not in v1 and POL.method_version_of(v1) == "1" and not POL.is_method_2(v1)
    row = _row("recovery_score.d1.q")
    assert POL.method_version_of(row) == "2.0" and POL.is_method_2(row)
    assert POL.method_version_of(None) == "1" and POL.method_version_of({"method_version": ""}) == "1"


# ── owner blinding ────────────────────────────────────────────────────────────────────────────────
def test_an_open_blinded_row_shows_the_owner_no_answer_and_no_reference():
    blinded, plain = _row("total_protein_g.w1.mean.p"), _row("recovery_score.d1.q")
    before = copy.deepcopy(blinded)
    seen = POL.owner_view(blinded)
    assert blinded == before, "owner_view never mutates the row"
    assert not set(POL.BLINDED_FIELDS) & set(seen) and seen["hidden"] == POL.BLINDED_NOTE
    assert seen["question_id"] == blinded["question_id"] and seen["row_sha256"] == blinded["row_sha256"]
    assert str(blinded["answer"]["probability"]) not in json.dumps(
        {k: v for k, v in seen.items() if k not in ("row_sha256", "evidence_sha256")}
    )
    assert POL.owner_view(plain) == plain
    for status in (POL.RESOLVED, POL.VOID):
        assert POL.owner_view({**blinded, "status": status})["answer"] == blinded["answer"]  # shown once it has resolved
    assert [r.get("hidden") for r in POL.owner_rows([blinded, plain])] == [POL.BLINDED_NOTE, None]


def test_the_one_owner_tool_that_reads_any_source_keeps_a_sealed_answer_sealed(monkeypatch):
    """``get_latest`` takes a caller-supplied source list and reads the newest row of the partition whatever its sort
    key — which, for this partition, is a question row of the latest round. It is the one existing reader that could
    return a method 2 row; every other MCP read of a named source is bounded to ``DATE#`` keys."""
    from mcp import tools_data as TD

    rows, sealed, plain = _sealed_and_open()
    monkeypatch.setattr(TD, "table", _AnyTable([sealed]))
    got = TD._get_latest({"sources": [POL.SOURCE_NAME]})[POL.SOURCE_NAME]
    assert got["question_id"] == sealed["question_id"] and got["hidden"] == POL.BLINDED_NOTE
    assert not {"answer", "references", "commitment_nonce"} & set(got) and str(SENTINEL) not in json.dumps(got, default=str)
    monkeypatch.setattr(TD, "table", _AnyTable([{**sealed, "status": POL.RESOLVED}]))
    assert TD._get_latest({"sources": [POL.SOURCE_NAME]})[POL.SOURCE_NAME]["answer"] == {"probability": SENTINEL}


#: Every module that may name the method 2 partition, and why. A reader added anywhere else fails the sweep below and
#: must either go through ``structured_prediction_policy.owner_rows`` and be listed here, or not read the partition.
PARTITION_READERS = {
    "lambdas/common/structured_prediction_policy.py": "defines the partition and owner_view",
    "lambdas/coach/structured_round.py": "the producer: writes rows, returns counts only on a live run",
    "lambdas/coach/structured_registry.py": "the question list: imports the contamination class names; reads no row",
    "lambdas/coach/structured_resolver.py": "the resolver: reads open rows, logs counts only",
    "lambdas/coach/coach_prediction_evaluator.py": "calls the resolver; reads no row itself and returns counts only",
    "lambdas/web/narrative_publication.py": "the Site API's one read door: every row of the partition leaves as public_view",
    "mcp/tools_data.py": "get_latest reads ANY named source with no DATE# prefix: its rows of this partition pass owner_rows",
}
#: The owner-facing surfaces that show OPEN predictions today (all read ``COACH#<id>`` / ``PREDICTION#`` or the two
#: sibling ledgers). None may come to read the method 2 partition except through ``owner_rows``.
OWNER_FACING_SURFACES = (
    "mcp/tools_coach_intelligence.py",  # get_predictions, get_coach_track_record, evaluate_prediction
    "mcp/tools_journal.py",  # the on-tape claims ledger tools
    "mcp/tools_coach_packet.py",  # get_coach_session_packet
    "mcp/coach_packet_today.py",
    "lambdas/emails/coach_nudge_lambda.py",  # "a verdict resolves tomorrow"
    "lambdas/coach/coach_nudge_engine.py",
    "lambdas/ai/ai_calls.py",  # the daily brief's coach inputs
    "lambdas/coach/coach_narrative_orchestrator.py",  # active predictions in the narrative brief
    "lambdas/coach/coach_history_summarizer.py",  # active predictions in compressed memory
    "lambdas/coach/coach_summarizer_support.py",
    "lambdas/coach/coach_domain_facts.py",  # a coach's still-open claims
    "lambdas/coach/coach_moves_sheet.py",  # the daily moves fact sheet
    "lambdas/compute/state_of_matthew_lambda.py",
    "lambdas/emails/weekly_digest_lambda.py",  # the weekly page's inputs
    "lambdas/emails/between_chronicle_lambda.py",
    "lambdas/content/story_dossier.py",
)


def test_no_owner_facing_reader_reaches_the_partition_except_through_the_owner_view():
    needles = (POL.SOURCE_NAME, "structured_prediction_policy", "structured_round", "structured_resolver")
    found = set()
    for top in ("lambdas", "mcp"):
        for root, _dirs, files in os.walk(os.path.join(_REPO, top)):
            for name in files:
                if name.endswith(".py"):
                    path = os.path.join(root, name)
                    if any(n in open(path, encoding="utf-8").read() for n in needles):
                        found.add(os.path.relpath(path, _REPO))
    assert found == set(PARTITION_READERS), sorted(found ^ set(PARTITION_READERS))
    for rel in OWNER_FACING_SURFACES:
        assert os.path.exists(os.path.join(_REPO, rel)), f"{rel} moved: re-point this enumeration"
        assert rel not in found, rel
    # the detector is not blind: it finds the producer by the partition's own name
    assert POL.SOURCE_NAME in open(os.path.join(_REPO, "lambdas/common/structured_prediction_policy.py"), encoding="utf-8").read()
    # and the evaluator's hand-off returns counts, never a row
    assert set(RES.resolve_due(Table(), ROUND)) == {"status"}
