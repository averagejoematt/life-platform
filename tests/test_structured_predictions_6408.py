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

# premerge-gate: 6408: walks lambdas/, mcp/, scripts/, deploy/, qa/, www/, site/, .github/, cdk/ and config/ for any reader of the method 2 partition outside the sanctioned set, and for any schedule of the round — a new reader that skips owner_view or public_view, a builder or publisher that names the partition, or a schedule row, must red before merge

ROUND = "2027-01-04"  # a Monday, after the HR regime marker's re-baselining window
SUNDAY = "2027-01-03"
REGISTRY_PIN = "6b730b5b44ff8d9e085fe99de4d936b8baba05507092ecfb7244a339d2f31ecb"
BLINDED = {"weight_lbs.w1.change.q", "total_protein_g.w1.mean.p", "total_volume_kg.w1.lifting_days.p"}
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
        ref = a["references"].get(which) or a["references"][a["q"]["designated_reference"]]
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


def phase_taxonomy_module():
    from experiment import phase_taxonomy

    return phase_taxonomy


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


def test_the_two_round_block_bootstrap_keeps_an_odd_sample_at_its_own_round_count():
    """Owner observation (c), 2026-11-29: with two-round blocks an odd number of rounds used to resample one round too
    many (ceil(n/2) whole blocks). The final block is truncated, so every resample holds exactly n rounds."""
    import random

    for n in (3, 5, 13):
        rounds = [f"r{r:02d}" for r in range(n)]
        rng = random.Random(7)
        for _ in range(200):
            got = SC.resample_rounds(rounds, 2, rng)
            assert len(got) == n and set(got) <= set(rounds)
    even = [f"r{r:02d}" for r in range(12)]
    assert all(len(SC.resample_rounds(even, 2, random.Random(s))) == 12 for s in range(20))
    odd = [(f"r{r:02d}", 0.0, 1.0) for r in range(13)]
    two = SC.block_bootstrap_skill(odd, block_rounds=2, resamples=200)
    assert (two["rounds"], two["n"], two["block_rounds"], two["lo"], two["hi"]) == (13, 13, 2, 1.0, 1.0)
    assert SC.block_bootstrap_skill(odd, resamples=50) == SC.block_bootstrap_skill(odd, block_rounds=1, resamples=50)


def test_twelve_rounds_permits_exploratory_wording_and_nothing_stronger():
    def r(lo, hi, rounds=12, n=84):
        return {"skill": (lo + hi) / 2, "lo": lo, "hi": hi, "rounds": rounds, "n": n}

    assert SC.evidence_level(r(0.1, 0.3, rounds=11, n=5000)) == SC.TOO_EARLY  # answers are not rounds
    for lo, hi in ((0.1, 0.3), (-0.3, -0.1), (-0.05, 0.2), (0.0, 0.0)):  # whatever was measured, the label is the same
        assert SC.evidence_level(r(lo, hi)) == SC.EXPLORATORY
        assert SC.evidence_level(r(lo, hi, rounds=52)) == SC.EXPLORATORY
    assert SC.evidence_level(None, rounds=12) == SC.UNDEFINED and SC.evidence_level(None, rounds=3) == SC.TOO_EARLY
    assert SC.evidence_level(None) == SC.TOO_EARLY
    assert {SC.TOO_EARLY, SC.EXPLORATORY, SC.UNDEFINED} == {"too_early", "exploratory", "undefined"}
    assert not any(hasattr(SC, name) for name in ("BETTER", "WORSE", "NO_DETECTABLE_DIFFERENCE", "EQUIVALENT"))


def test_an_undefined_skill_is_reported_as_undefined_never_as_a_number():
    assert SC.skill([0.0, 0.0], [0.0, 0.0]) is None  # the reference was exactly right: no ratio
    assert SC.skill([0.5], [1e-12]) is None and SC.skill([0.0], [1e-12]) is None  # vanishing loss: not a huge figure either way
    assert SC.skill([1.0], [float("nan")]) is None
    assert SC.skill([1e-6], [2e-6]) == pytest.approx(0.5)  # small but real losses still give their ratio
    zero = [(f"r{r:02d}", 0.2, 0.0) for r in range(12)]
    assert SC.block_bootstrap_skill(zero, resamples=50) is None
    assert SC.evidence_level(SC.block_bootstrap_skill(zero, resamples=50), rounds=12) == SC.UNDEFINED
    # one round with a real reference loss, eleven with none: resamples whose reference loss is zero are skipped,
    # and every figure that comes back is finite
    mixed = [("r00", 0.5, 1.0)] + [(f"r{r:02d}", 0.2, 0.0) for r in range(1, 12)]
    got = SC.block_bootstrap_skill(mixed, resamples=400)
    assert all(math.isfinite(got[k]) for k in ("skill", "lo", "hi")) and got["resamples"] < 400


def test_rounds_with_unequal_numbers_of_questions_are_still_resampled_whole():
    pairs = [(f"r{r:02d}", 0.9, 1.0) for r in range(12) for _ in range(19 if r % 3 else 4)]  # voids thin some rounds
    one, two = SC.block_bootstrap_skill(pairs, resamples=500), SC.block_bootstrap_skill(pairs, block_rounds=2, resamples=500)
    assert (one["rounds"], one["n"]) == (12, 8 * 19 + 4 * 4) and one["skill"] == pytest.approx(0.1)
    assert one["lo"] == pytest.approx(0.1) and one["hi"] == pytest.approx(0.1)  # every round agrees, so no spread to report
    assert two["block_rounds"] == 2 and two["rounds"] == 12  # the sensitivity run reports the same 12 rounds, not "6"
    assert "effective" not in " ".join(two) and "independent" not in " ".join(two)


def _resolved(
    round_id, family, f_loss, r_loss, *, model="m1", prompt="2.0.0", registry="2.1", shakedown=False, ref="trailing_history", key="pinball"
):
    return {
        "status": "resolved",
        "shakedown": shakedown,
        "round_id": round_id,
        "question_id": f"{family}.q",
        "family": family,
        "designated_reference": ref,
        "method_version": "2.0",
        "registry_version": registry,
        "prompt_version": prompt,
        "model": {"id": model},
        "resolution": {"score": {key: f_loss}, "reference_scores": {ref: {key: r_loss}}},
    }


def test_results_are_segmented_by_version_and_never_include_a_shakedown():
    rows = [_resolved(f"r{i}", "sleep_daily", 0.8, 1.0) for i in range(3)]
    assert SC.family_pairs(rows, "sleep_daily") == [(f"r{i}", 0.8, 1.0) for i in range(3)]
    for change in ({"model": "m2"}, {"prompt": "2.0.1"}, {"registry": "2.2"}):  # a mid-experiment change starts a segment
        mixed = rows + [_resolved("r9", "sleep_daily", 0.1, 1.0, **change)]
        assert len({SC.segment_of(r) for r in mixed}) == 2
        with pytest.raises(ValueError, match="more than one"):
            SC.family_pairs(mixed, "sleep_daily")
        assert SC.family_pairs([r for r in mixed if SC.segment_of(r) == SC.segment_of(rows[0])], "sleep_daily") == SC.family_pairs(
            rows, "sleep_daily"
        )
    # a shakedown round: resolved and scored on its own row, in no result and in no count of rounds
    shake = [_resolved("r7", "sleep_daily", 0.0, 1.0, shakedown=True), {**_resolved("r8", "sleep_daily", 0.0, 1.0), "shakedown": None}]
    assert SC.scored_rows(rows + shake) == rows and SC.scored_rounds(rows + shake) == 3
    assert SC.family_pairs(rows + shake, "sleep_daily") == SC.family_pairs(rows, "sleep_daily")
    assert SC.scored_rows([{**rows[0], "status": "void"}, {**rows[0], "status": "open"}, {**rows[0], "resolution": {}}]) == []


def test_no_skill_is_computed_against_a_reference_a_row_does_not_have():
    rows = [_resolved(f"r{i}", "recovery_weekly_mean", 0.8, 1.0) for i in range(3)]
    with pytest.raises(ValueError, match="no ewma_v1 score"):  # the engine does not apply to a weekly mean: no comparison
        SC.family_pairs(rows, "recovery_weekly_mean", "ewma_v1")
    partial = rows + [
        {**_resolved("r3", "recovery_weekly_mean", 0.1, 1.0), "resolution": {"score": {"pinball": 0.1}, "reference_scores": {}}}
    ]
    with pytest.raises(ValueError):  # never a comparison over only the rows where the reference happened to exist
        SC.family_pairs(partial, "recovery_weekly_mean")
    # and the producer never files such a row: every applicable reference, or the question is not asked
    asked, _ = RND.build_questions(ROUND, SERIES)
    assert all(set(a["references"]) == set(a["q"]["applicable_references"]) and all(a["references"].values()) for a in asked)
    short = {
        m: ({d: v for d, v in sr.items() if d >= _day(SUNDAY, -12)} if m == "sleep_duration_hours" else sr) for m, sr in SERIES.items()
    }
    _, not_asked = RND.build_questions(ROUND, short)
    assert not_asked["sleep_duration_hours.d7.q"].startswith("reference_unavailable:")  # a non-designated one is enough


# ── the registry ──────────────────────────────────────────────────────────────────────────────────
def test_the_registry_is_fixed_data():
    ids = [q["id"] for q in REG.QUESTIONS]
    assert len(ids) == len(set(ids)) == 19
    eligible = set(BPOL.eligible_metrics())
    for q in REG.QUESTIONS:
        assert q["metric"] in eligible and q["metric"] in RND.EVIDENCE_METRICS, q["id"]
        assert BPOL.metric_sources(q["metric"]) == [q["source"]], q["id"]
        assert q["answer"] in (REG.QUANTILES, REG.PROBABILITY) and set(q["applicable_references"]) <= set(REG.REFERENCES)
        assert q["designated_reference"] in q["applicable_references"] and len(q["applicable_references"]) >= 2
        assert (REG.EWMA in q["applicable_references"]) is (q["target"]["kind"] == REG.DAILY_LEVEL), q["id"]
        assert q["target_day_convention"], q["id"]
        assert q["contamination"] in (POL.INDIRECT, POL.DIRECT), "no row is classed none: he can read an unsealed forecast"
        assert q["blinded"] or q["contamination"] != POL.DIRECT, q["id"]  # every direct question is blinded
        assert (q["answer"] == REG.PROBABILITY) is bool(q["threshold_rule"]), q["id"]
        assert q["resolution_rule"] and q["void_rule"] and 1 <= q["settle_days"] <= q["grace_days"]
        assert q["target"]["first_day"] >= 1, "no target on or before the round day"
        if q["designated_reference"] == REG.EWMA:
            assert q["target"]["kind"] == REG.DAILY_LEVEL, "the engine forecasts a day's level only"
    assert {q["family"] for q in REG.QUESTIONS if q["primary"]} == set(REG.PRIMARY_FAMILIES)
    assert {q["id"] for q in REG.QUESTIONS if q["blinded"]} == BLINDED
    assert not [q["id"] for q in REG.QUESTIONS if q["id"].endswith(".d1.p")], "the next-day probabilities were removed (owner 2026-11-29)"
    weight = REG.BY_ID["weight_lbs.w1.change.q"]  # the reference is named for what it is, and "weight does not move" is frozen too
    assert (
        weight["applicable_references"] == [REG.LAST_CHANGE_REPEATS, REG.HISTORY, REG.ZERO_CHANGE]
        and weight["designated_reference"] == REG.LAST_CHANGE_REPEATS
    )
    assert REG.NOTHING_CHANGES not in weight["applicable_references"]
    assert "wakes" in REG.BY_ID["sleep_duration_hours.d1.q"]["target_day_convention"]
    assert REG.BY_ID["total_volume_kg.w1.lifting_days.p"]["availability"] == REG.SOURCE_REPORTING
    # the pin: an edit to any question changes this hash and must come with a new REGISTRY_VERSION
    assert (REG.REGISTRY_VERSION, REG.registry_sha256()) == ("2.1", REGISTRY_PIN)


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
    assert not not_asked and len(asked) == 19
    future = {m: {**s, ROUND: 9e6, _day(ROUND, 1): 9e6} for m, s in SERIES.items()}  # readings on and after the round day
    again, _ = RND.build_questions(ROUND, future)
    assert [(a["terms"], a["references"]) for a in again] == [(a["terms"], a["references"]) for a in asked]
    for a in asked:
        q = a["q"]
        assert list(a["references"]) == q["applicable_references"] and all(a["references"].values()), q["id"]
        for ref in a["references"].values():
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
    # the weight question freezes the prior week's mean and asks for the change from it
    w = by_id["weight_lbs.w1.change.q"]
    weight = SERIES["weight_lbs"]
    assert w["terms"]["baseline"] == pytest.approx(sum(weight[_day(SUNDAY, -i)] for i in range(7)) / 7, abs=1e-3)

    def change(end):  # the week ending `end` against the week ending 8 days before it
        return sum(weight[_day(end, -i)] for i in range(7)) / 7 - sum(weight[_day(end, -8 - i)] for i in range(7)) / 7

    refs = w["references"]
    assert refs[REG.LAST_CHANGE_REPEATS]["latest"] == pytest.approx(change(SUNDAY), abs=1e-3), "the last change, repeated"
    past = [change(_day(SUNDAY, -i)) for i in range(56)]
    centre = REF.percentile(past, 0.5)
    assert refs[REG.ZERO_CHANGE]["q50"] == pytest.approx(0.0, abs=1e-4), "weight does not move: centred on zero"
    assert refs[REG.ZERO_CHANGE]["q90"] - refs[REG.ZERO_CHANGE]["q10"] == pytest.approx(
        REF.percentile(past, 0.9) - REF.percentile(past, 0.1), abs=1e-3
    ), "with the spread of the past changes"
    assert abs(refs[REG.LAST_CHANGE_REPEATS]["q50"] - 0.0) > 1.0 and centre < -1.0  # a falling series: the two references disagree
    assert REF.zero_change(REG.BY_ID["sleep_duration_hours.d1.q"], sleep, SUNDAY, {}) is None  # it applies to a change only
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
    assert not_asked["recovery_score.d1.q"].startswith("reference_unavailable:") and REG.EWMA in not_asked["recovery_score.d1.q"]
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
    assert (out["status"], out["asked"], out["calls"]) == ("dry_run", 19, 1)
    rnd = out["round"]
    assert rnd["sk"] == f"ROUND#{ROUND}" and rnd["registry_sha256"] == REG.registry_sha256() and len(rnd["questions"]) == 19
    assert rnd["evidence_sha256"] == RND.canonical_sha256(rnd["evidence"]) == RND.canonical_sha256(prep["items"])
    for row in rnd["questions"]:
        assert row["pk"] == POL.PARTITION_PK and row["sk"] == f"ROUND#{ROUND}#Q#{row['question_id']}"
        assert (row["method_version"], row["registry_version"], row["status"]) == ("2.0", "2.1", "open")
        assert (
            row["model"]["name"] == RND.MODEL
            and row["prompt_version"] == RND.PROMPT_VERSION
            and row["prompt_sha256"] == RND.prompt_sha256()
        )
        assert row["evidence_sha256"] == rnd["evidence_sha256"] and row["references_shown"] is True
        assert row["data_through"] == SUNDAY and row["target"]["window_start"] > ROUND
        assert row["resolves_from"] > row["target"]["window_end"] and row["void_from"] >= row["resolves_from"]
        assert row["references"][row["designated_reference"]] and row["resolution_rule"] and row["void_rule"]
        assert list(row["references"]) == REG.BY_ID[row["question_id"]]["applicable_references"] and all(row["references"].values())
        assert row["shakedown"] is False and "scored" not in row
        frozen = {k: v for k, v in row.items() if k not in ("pk", "sk", "row_sha256", "status")}
        assert row["row_sha256"] == RND.canonical_sha256(frozen)
    assert rnd["round_sha256"] == RND.canonical_sha256(sorted(r["row_sha256"] for r in rnd["questions"]))
    assert {r["question_id"] for r in rnd["questions"] if r["blinded"]} == BLINDED and rnd["shakedown"] is False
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
def test_committed_off_runs_nothing(monkeypatch):
    """Committed off is still a supported state (the rollback's last step): nothing runs, reads or resolves."""
    monkeypatch.setattr(POL, "ROUND_LIVE", False)
    table, invoke = Table(), Invoke({"answers": []})
    assert RND.run(table, today=ROUND, invoke=invoke, readings=readings) == {"status": "off", "reason": "committed_switch_off"}
    assert RES.resolve_due(table, ROUND) == {"status": "off"}
    assert table.calls == [] and invoke.calls == []
    from experiment import phase_taxonomy

    # owner decision 2026-11-29: CROSS_PHASE — a restart alone never voids, tags or hides a filed method 2 prediction
    assert phase_taxonomy.classify(POL.PARTITION_PK, f"ROUND#{ROUND}") == phase_taxonomy.CROSS_PHASE
    assert phase_taxonomy.never_touch(phase_taxonomy.CROSS_PHASE) and not phase_taxonomy.is_wipeable(phase_taxonomy.CROSS_PHASE)
    assert not phase_taxonomy.should_phase_stamp(POL.PARTITION_PK, f"ROUND#{ROUND}#Q#x") and RND.partition_classified() is True
    # #6408: the round's schedule row is the only schedule that names the round; it is enabled exactly when the
    # committed switch (read from the module, not this test's patch) is on
    import importlib

    committed = importlib.reload(POL).ROUND_LIVE
    rows = json.load(open(os.path.join(_REPO, "config", "schedules.json"), encoding="utf-8"))["schedules"]
    named = {k: v for k, v in rows.items() if "structured" in json.dumps(v)}
    assert (
        set(named) == {"coach-history-summarizer#StructuredRound"}
        and named["coach-history-summarizer#StructuredRound"]["enabled"] is committed
    )
    email = open(os.path.join(_REPO, "cdk", "stacks", "email_stack.py"), encoding="utf-8").read()
    assert "structured_round" not in email and "structured-predictions" not in email and "structured_predictions" not in email


def test_every_lock_must_open_before_a_round_is_filed(monkeypatch):
    live = _live(monkeypatch)
    table, invoke = Table(), Invoke({"answers": []})

    def run(today=ROUND, **over):
        return RND.run(table, today=today, invoke=invoke, readings=readings, **{**live, **over})

    assert run(switch=lambda: False) == {"status": "off", "reason": "runtime_switch_off"}
    assert run(classified=lambda: False) == {"status": "off", "reason": "partition_unclassified"}
    assert run(today=_day(ROUND, 1)) == {"status": "refused", "reason": "not_the_round_day"}
    assert table.calls == [] and invoke.calls == []
    monkeypatch.setattr(phase_taxonomy_module(), "classify", lambda pk, sk="", **kw: "experiment_scoped")
    assert RND.partition_classified() is False  # any class but CROSS_PHASE and nothing can be filed
    assert RND.runtime_switch_on(lambda Name: {"Parameter": {"Value": " on "}}) is True
    assert RND.runtime_switch_on(lambda Name: {"Parameter": {"Value": "ON"}}) is False
    assert RND.runtime_switch_on(lambda Name: (_ for _ in ()).throw(RuntimeError("no parameter"))) is False


# ── create-only writes ────────────────────────────────────────────────────────────────────────────
def test_a_filed_round_is_never_answered_twice_and_no_row_is_overwritten(monkeypatch):
    live = _live(monkeypatch)
    asked = RND.prepare(ROUND, readings)["asked"]
    table, invoke = Table(), Invoke(_reply_from(asked))
    out = RND.run(table, today=ROUND, invoke=invoke, readings=readings, **live)
    assert (out["status"], out["rows_written"], len(invoke.calls)) == ("filed", 19, 1)
    assert "round" not in out and "answers" not in json.dumps(out)  # a live run returns counts, never an answer
    puts = [c for c in table.calls if c[0] == "put"]
    assert len(puts) == 21 and [c[1] for c in puts[:2]] == [f"CLAIM#ROUND#{ROUND}", f"ROUND#{ROUND}"]
    assert all(c[2] == "attribute_not_exists(sk)" for c in puts)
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


def test_two_near_simultaneous_runs_of_one_round_day_make_one_set_of_model_calls(monkeypatch):
    """Owner observation (a), 2026-11-29: the get_item pre-check alone leaves a window between that read and the
    filing write. A create-only claim written just before the model call closes it: a run that finds the claim stops
    with no call. Simulated by interleaving: run B starts while run A is inside its model call."""
    live = _live(monkeypatch)
    asked = RND.prepare(ROUND, readings)["asked"]
    table = Table()
    second: dict = {}
    b_invoke = Invoke(_reply_from(asked, which=REG.NOTHING_CHANGES))

    class Interleaved(Invoke):
        def __call__(self, body, **kw):
            if not second:  # B runs to completion while A waits on the model: B passed the pre-check (no round row yet)
                second.update(RND.run(table, today=ROUND, invoke=b_invoke, readings=readings, **live))
            return super().__call__(body, **kw)

    a_invoke = Interleaved(_reply_from(asked))
    first = RND.run(table, today=ROUND, invoke=a_invoke, readings=readings, **live)
    assert first["status"] == "filed" and len(a_invoke.calls) == 1
    assert second == {"status": "exists", "round_id": ROUND, "reason": "round_claimed", "restored": 0} and b_invoke.calls == []
    claim = table.items[(POL.PARTITION_PK, POL.claim_sk(ROUND))]
    assert claim["record"] == "claim" and not POL.is_round_sk(claim["sk"]) and not POL.is_question_sk(claim["sk"])
    assert POL.public_view(claim, live=True) is None  # never a public row
    assert RND.month_spend(table, ROUND) == pytest.approx(float(table.items[(POL.PARTITION_PK, f"ROUND#{ROUND}")]["usage"]["cost_usd"]))

    class Unwritable(Table):  # the claim cannot be written (transport): no claim, no call
        def put_item(self, Item=None, ConditionExpression=None, **_kw):
            if Item["sk"].startswith(POL.CLAIM_SK_PREFIX):
                raise RuntimeError("synthetic transport fault")
            return super().put_item(Item=Item, ConditionExpression=ConditionExpression)

    c_invoke = Invoke(_reply_from(asked))
    assert RND.run(Unwritable(), today=ROUND, invoke=c_invoke, readings=readings, **live)["reason"] == "round_claimed"
    assert c_invoke.calls == []
    # a dry run (the rehearsal) writes nothing, the claim included
    dry = Table()
    assert RND.run(dry, today=ROUND, persist=False, invoke=Invoke(_reply_from(asked)), readings=readings)["status"] == "dry_run"
    assert not [c for c in dry.calls if c[0] == "put"]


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
    assert set(got["resolution"]["reference_scores"]) == {REG.NOTHING_CHANGES, REG.HISTORY, REG.EWMA}  # its applicable set
    assert got["resolution"]["reference_scores"][REG.HISTORY]["pinball"] == round(SC.pinball_mean(row["references"][REG.HISTORY], 7.4), 6)
    prob = _row("total_protein_g.w1.mean.p")
    at_line = {_day(prob["target"]["window_end"], -i): prob["threshold"] for i in range(4)}
    hit = RES.resolve_row(prob, at_line, prob["resolves_from"])["resolution"]
    assert hit["happened"] is True and hit["score"] == {"brier": round(SC.brier(prob["answer"]["probability"], True), 6)}
    weight = _row("weight_lbs.w1.change.q")
    week = {_day(weight["target"]["window_end"], -i): weight["target"]["baseline"] - 2.0 for i in range(7)}
    solved = RES.resolve_row(weight, week, weight["resolves_from"])["resolution"]
    assert solved["value"] == -2.0  # from the FROZEN baseline
    assert set(solved["reference_scores"]) == {REG.LAST_CHANGE_REPEATS, REG.HISTORY, REG.ZERO_CHANGE}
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


def test_an_empty_lifting_week_is_a_zero_only_when_the_source_was_reporting():
    """An empty window is what a rest week AND an import outage both look like. The row resolves to zero only when the
    source's ingestion recorded a success after the window closed; otherwise it waits, and then it is void."""
    lifting = _row("total_volume_kg.w1.lifting_days.p")
    assert lifting["availability"] == REG.SOURCE_REPORTING and lifting["source"] == "hevy"
    zero = RES.resolve_row(lifting, {}, lifting["resolves_from"], True)
    assert zero["status"] == "resolved" and zero["resolution"]["value"] == 0.0 and zero["resolution"]["happened"] is False
    for unknown in (False, None):  # demonstrably not reporting, or the health record could not be read
        assert RES.resolve_row(lifting, {}, lifting["resolves_from"], unknown) is None  # waits: never a zero
        void = RES.resolve_row(lifting, {}, lifting["void_from"], unknown)
        assert void["status"] == "void" and void["resolution"]["void_reason"] == "source_unavailable" and "score" not in void["resolution"]
    three = {_day(lifting["target"]["window_end"], -i): 9000.0 for i in (0, 2, 4)}
    assert RES.resolve_row(lifting, three, lifting["void_from"], False)["status"] == "void"  # even logged days do not stand in
    assert RES.resolve_row(lifting, three, lifting["resolves_from"], True)["resolution"]["value"] == 3.0
    # the default check reads the ingestion health sentinel: a success AFTER the window's last day, nothing less
    end = lifting["target"]["window_end"]

    class Health:
        def __init__(self, stamp, quarantine=()):
            self.stamp, self.quarantine = stamp, list(quarantine)

        def get_item(self, Key=None, **_kw):
            assert Key == {"pk": "USER#system", "sk": "INGEST_HEALTH#hevy"}
            return {"Item": {"last_success_ts": self.stamp}} if self.stamp else {}

        def query(self, KeyConditionExpression=None, ExpressionAttributeValues=None, **_kw):
            assert ExpressionAttributeValues == {":pk": "USER#system", ":p": "INGESTION_QUARANTINE#hevy#WORKOUT#"}
            return {"Items": self.quarantine}

    assert RES.source_reporting(Health(_day(end, 1) + "T19:00:00+00:00"), "hevy", end) is True
    assert RES.source_reporting(Health(end + "T23:59:00+00:00"), "hevy", end) is False  # a success ON the last day has not seen it all
    # the day rows are PACIFIC days: 03:00 UTC the next day is the window's last evening in Seattle — not after it
    assert RES.source_reporting(Health(_day(end, 1) + "T03:00:00+00:00"), "hevy", end) is False
    assert RES.source_reporting(Health(_day(end, 1) + "T09:00:00+00:00"), "hevy", end) is True  # 01:00 Pacific, the next day
    assert RES.source_reporting(Health(_day(end, -3) + "T19:00:00+00:00"), "hevy", end) is False
    assert RES.source_reporting(Health(None), "hevy", end) is False and RES.source_reporting(object(), "hevy", end) is None
    # a quarantined event stopped holding the cursor: a later success no longer proves it was stored — unproven
    after = _day(end, 2) + "T19:00:00+00:00"
    assert RES.source_reporting(Health(after, [{"workout_id": "w-synthetic", "quarantined": True}]), "hevy", end) is False
    assert RES.source_reporting(Health(after, [{"workout_id": "w-synthetic", "quarantined": False, "fail_count": 1}]), "hevy", end) is True

    class Paged(Health):
        def query(self, **_kw):
            return {"Items": [], "LastEvaluatedKey": {"sk": "x"}}

    assert RES.source_reporting(Paged(after), "hevy", end) is None  # an unread page could hold a quarantine: the row waits
    assert not [r["question_id"] for r in _dry_round()[1]["round"]["questions"] if r.get("availability") and r["source"] != "hevy"]


def test_the_hevy_coverage_proof_rests_on_the_poller_as_it_is_written():
    """Owner observation (b), 2026-11-29: the lifting-days proof is the poller's cursor rule, not a lookback. Pinned
    here so a change to the poller that broke the proof reds this test: the cursor advances only on a complete walk,
    success is recorded only on a walk with no error and no truncation, a quarantined event is recorded where the
    resolver looks, and a day row is the workout's Pacific day."""
    poller = open(os.path.join(_REPO, "lambdas", "ingestion", "hevy_backfill_lambda.py"), encoding="utf-8").read()
    assert "if blocking_errors == 0 and not truncated:\n            save_since(poll_started_at)" in poller
    assert (
        'if errors:\n        _record_health(attempted=True, succeeded=False, exc="parse")\n    elif truncated:\n'
        '        _record_health(attempted=True, succeeded=False, exc="transport")\n    else:\n'
        "        _record_health(attempted=True, succeeded=True, exc=None)"
    ) in poller
    assert 'QUARANTINE_PK = "USER#system"' in poller and 'QUARANTINE_SK_PREFIX = f"INGESTION_QUARANTINE#{SOURCE}#WORKOUT#"' in poller
    assert RES.QUARANTINE_PK == "USER#system" and RES._quarantine_prefix("hevy") == "INGESTION_QUARANTINE#hevy#WORKOUT#"
    common = open(os.path.join(_REPO, "lambdas", "training", "hevy_common.py"), encoding="utf-8").read()
    assert 'return start_dt.astimezone(PACIFIC).strftime("%Y-%m-%d")' in common


def test_a_resolved_row_is_never_written_again(monkeypatch):
    live = _live(monkeypatch)
    table = Table()
    RND.run(table, today=ROUND, invoke=Invoke(_reply_from(RND.prepare(ROUND, readings)["asked"])), readings=readings, **live)
    later = dict(SERIES)
    later["sleep_duration_hours"] = {**SERIES["sleep_duration_hours"], **{_day(ROUND, k): 7.0 + 0.1 * k for k in range(1, 8)}}
    after = lambda m, s, e: sorted((d, v) for d, v in later.get(m, {}).items() if s <= d <= e)  # noqa: E731
    reporting = lambda _t, _s, _e: True  # noqa: E731
    stats = RES.resolve_due(table, _day(ROUND, 2), after, reporting)
    assert (stats["status"], stats["open"], stats["resolved"], stats["void"], stats["structured_resolved"]) == ("ok", 19, 1, 0, 1)
    key = (POL.PARTITION_PK, f"ROUND#{ROUND}#Q#sleep_duration_hours.d1.q")
    settled = copy.deepcopy(table.items[key])
    assert settled["status"] == "resolved" and float(settled["resolution"]["value"]) == pytest.approx(7.1)
    assert RES.write_resolution(table, settled, {"status": "void", "resolution": {"void_reason": "x"}}) is False
    assert table.items[key] == settled
    final = RES.resolve_due(table, _day(ROUND, 20), after, reporting)  # every window closed, most readings never arrived
    assert final["open"] == 18 and final["resolved"] + final["void"] == 18 and table.items[key] == settled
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
        assert NL.complete_logs([dict(RND._STAMPLESS_PROBE)]) == [], "owner decision 2026-11-29: a stampless row is not complete"
        assert RND.nutrition_ready() is True and NL.min_complete_days(7) == q["target"]["min_days"]
        return
    assert RND.nutrition_ready() is False
    prep = RND.prepare(ROUND, readings)
    assert prep["not_asked"] == {protein: "nutrition_day_state_unavailable"} and len(prep["asked"]) == 18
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


def test_a_blinded_answer_is_committed_with_a_random_nonce():
    rows, sealed, plain = _sealed_and_open()
    assert "commitment_nonce" not in plain and "commitment" not in plain
    asked = RND.prepare(ROUND, readings)["asked"]
    blinded = next(x for x in asked if x["q"]["blinded"])
    common = {"filed_at": "2027-01-04T17:00:00+00:00"}
    one = RND.question_row(ROUND, blinded, {"probability": 0.6}, common, nonce=lambda: "a" * 32)
    two = RND.question_row(ROUND, blinded, {"probability": 0.6}, common, nonce=lambda: "b" * 32)
    assert one["commitment"]["sha256"] != two["commitment"]["sha256"], "the same answer under another nonce must not hash alike"
    assert one["row_sha256"] != two["row_sha256"] and one["commitment"]["scheme"] == POL.COMMITMENT_SCHEME
    # the nonce: 128 bits from the operating system's generator, fresh for every row
    import secrets as _secrets

    drawn = []
    real = _secrets.token_hex
    try:
        _secrets.token_hex = lambda n=None: drawn.append(n) or real(n)
        nonces = {RND.question_row(ROUND, blinded, {"probability": 0.6}, common)["commitment_nonce"] for _ in range(50)}
    finally:
        _secrets.token_hex = real
    assert drawn == [16] * 50 and POL.NONCE_BYTES == 16 and len(nonces) == 50
    assert all(len(n) == 32 and int(n, 16) >= 0 for n in nonces)
    assert "commitment_nonce" not in POL.owner_view(one) and POL.owner_view(one)["commitment"] == one["commitment"]
    seen_round = POL.owner_view(rows)  # the round row's embedded copies are sealed the same way
    assert all("answer" not in q and "commitment_nonce" not in q for q in seen_round["questions"] if q["blinded"])


def test_the_commitment_is_verifiable_from_the_public_payload_alone():
    """An independent check: recompute the commitment with nothing but ``hashlib`` and ``json`` from the fields the
    PUBLIC view releases at resolution, after the row has been through DynamoDB's number type and a JSON round trip."""
    import hashlib
    from decimal import Decimal

    from common.numeric import decimals_to_float, floats_to_decimal

    def independent(public):
        def canon(v):
            if isinstance(v, bool) or v is None or isinstance(v, str):
                return v
            if isinstance(v, (int, float, Decimal)):
                return f"{float(v):.4f}"
            if isinstance(v, dict):
                return {str(k): canon(x) for k, x in v.items()}
            return [canon(x) for x in v]

        payload = {
            k: public[f]
            for k, f in (
                ("round_id", "round_id"),
                ("question_id", "question_id"),
                ("answer", "answer"),
                ("references", "references"),
                ("nonce", "commitment_nonce"),
            )
        }
        return hashlib.sha256(json.dumps(canon(payload), sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    for qid in sorted(BLINDED):
        filed = _row(qid)
        sealed_view = POL.public_view(filed, live=True)
        published_at_filing = sealed_view["commitment"]["sha256"]
        assert not {"answer", "references", "commitment_nonce", "row_sha256"} & set(sealed_view)
        stored = decimals_to_float(floats_to_decimal({**filed, "status": POL.RESOLVED, "resolution": {"value": 1.0}}))
        released = json.loads(json.dumps(POL.public_view(stored, live=True)))  # what a reader downloads
        assert independent(released) == published_at_filing == released["commitment"]["sha256"], qid
        assert POL.verify_commitment(released) is True
        as_ints = json.loads(json.dumps(released).replace(".0,", ",").replace(".0}", "}"))  # 3.0 served as 3: still verifies
        assert independent(as_ints) == published_at_filing
        tampered = {**released, "answer": {k: v + 0.01 for k, v in released["answer"].items()}}
        assert POL.verify_commitment(tampered) is False and independent(tampered) != published_at_filing
        assert POL.verify_commitment({**released, "commitment_nonce": "0" * 32}) is False
        assert POL.verify_commitment(sealed_view) is False  # nothing to verify with while sealed


def test_sealing_fails_closed_on_missing_malformed_or_unknown_state():
    blinded, plain = _row("weight_lbs.w1.change.q"), _row("recovery_score.d1.q")
    assert POL.is_sealed(blinded) and not POL.is_sealed(plain)
    assert not POL.is_sealed({**blinded, "status": POL.RESOLVED}) and not POL.is_sealed({**blinded, "status": POL.VOID})
    for status in (None, "", "OPEN", "Resolved", "resolved ", "confirmed", "pending", "expired", 1, True, ["resolved"], {"s": "resolved"}):
        row = {**blinded, "status": status}
        assert POL.is_sealed(row), status
        assert "answer" not in POL.owner_view(row) and "answer" not in POL.public_view(row, live=True), status
    no_status = {k: v for k, v in blinded.items() if k != "status"}  # a projected read that omits the status
    no_flag = {k: v for k, v in blinded.items() if k != "blinded"}  # ... or the blinded flag
    neither = {k: v for k, v in blinded.items() if k not in ("status", "blinded")}
    for row in (no_status, no_flag, neither, {"answer": blinded["answer"]}, {**blinded, "blinded": "false"}, {**blinded, "blinded": 0}):
        assert POL.is_sealed(row)
        assert not set(POL.BLINDED_FIELDS) & set(POL.owner_view(row))
        seen = POL.public_view({**row, "sk": blinded["sk"]}, live=True)
        assert not {"answer", "references", "commitment_nonce", "resolution"} & set(seen)
    assert POL.is_sealed(None) and POL.is_sealed("row")
    # an unblinded row whose projection lost its flag is sealed too: it costs a reader nothing true, and leaks nothing
    assert POL.is_sealed({k: v for k, v in plain.items() if k != "blinded"})
    # a sealed row that somehow carries a resolution does not show it
    assert "resolution" not in POL.owner_view({**blinded, "status": "open", "resolution": {"value": 1}})


def test_the_public_view_is_an_allowlist_and_is_off():
    rows, sealed, plain = _sealed_and_open()
    assert POL.PUBLIC_LIVE is False
    assert POL.public_view(sealed) is None and POL.public_view(plain) is None and POL.public_view(rows) is None
    seen = POL.public_view(sealed, live=True)
    assert set(seen) <= set(POL.PUBLIC_SEALED_FIELDS) and seen["commitment"] == sealed["commitment"]
    assert not {"answer", "references", "commitment_nonce", "target", "pk", "sk"} & set(seen) and str(SENTINEL) not in json.dumps(seen)
    assert not {"answer", "references", "commitment_nonce", "resolution", "row_sha256"} & set(POL.PUBLIC_SEALED_FIELDS)
    shown = POL.public_view(plain, live=True)
    assert shown["answer"] == plain["answer"] and set(shown) <= set(POL.PUBLIC_QUESTION_FIELDS), "filed in the open: pre-registered"
    opened = POL.public_view({**sealed, "status": POL.RESOLVED, "resolution": {"value": 1.0}}, live=True)
    assert opened["answer"] == {"probability": SENTINEL} and opened["commitment_nonce"] == sealed["commitment_nonce"]
    rnd = POL.public_view(rows, live=True)
    assert "evidence" not in rnd and "usage" not in rnd and len(rnd["questions"]) == 19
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
    assert "answer" not in got and got["commitment"] == sealed["commitment"]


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
    "config/schedules.json": "the round's own schedule row, shipped disabled (#6408 cut-over PR)",
    "cdk/stacks/compute_stack.py": "builds that schedule row on coach-history-summarizer (mode structured_round)",
    "cdk/stacks/role_policies_compute.py": "the summarizer's read of the round's runtime switch (text: a comment)",
    "scripts/publish_snapshot_structured.py": "the static build's data file: /api/calibration method_2 as served, re-checked for sealed answers",
    "www/src/lib/structured.js": "the pages' words around that data file (text: names the sealing rule it mirrors)",
    "scripts/gate_census_proofs.py": "this gate's own mutation record (text only)",
    "scripts/ai_budget_ledger.py": "the feature's AI budget ledger row (text only)",
    # #6395: section 9 condition 3 before PUBLIC_LIVE. Read-only by construction (a botocore hook refuses every non-read);
    # it builds the public payload in its own process and publishes nothing; --capture writes only where it is told.
    "scripts/verify_structured_prepublication.py": "the pre-publication check of the sealed answers: reads only, publishes nothing",
    # #6591: a MEASUREMENT artifact, not a builder or a publisher — deploy/write_pk_family_census.py writes the live
    # table's pk-family list there (one family key per live partition, a representative sk, no row content); CI tests and
    # the offline audit scripts read it, and no build, sync or publish path ships it. Exempted by its exact path: any
    # other file under deploy/generated/ that names the partition still reds.
    "deploy/generated/pk_family_census.json": "the read-only pk-family census: lists the partition's family name, no rows",
}


def test_nothing_that_builds_or_publishes_names_the_partition():
    """The static build, the generated-JSON writers, the public archive, the feeds and image generators, the export
    function, the deploy scripts, the QA harness and the workflows: none names the partition or its modules."""
    needles = (POL.SOURCE_NAME, "structured_prediction_policy", "structured_round", "structured_resolver", "structured_registry")
    found = set()
    # model/ is not walked: model/platform_model.json is a generated inventory that lists every module by name
    for top in ("scripts", "deploy", "qa", "www", "site", ".github", "cdk", "config"):
        for root, dirs, files in os.walk(os.path.join(_REPO, top)):
            # _bundle_staging: a git-ignored local copy of lambdas/ that the bundle-boot check stages; lambdas/ is swept above
            dirs[:] = [d for d in dirs if d not in ("node_modules", "dist", ".astro", "cdk.out", "__pycache__", "fonts", "_bundle_staging")]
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


# ── the budget feature, the allowance and a missed round (owner decision 2026-11-29) ──────────────
def test_the_round_has_its_own_budget_feature_and_allowance():
    from ai import budget_guard, model_routing

    assert RND.BUDGET_FEATURE == POL.BUDGET_FEATURE == "structured_forecast" and POL.MONTHLY_ALLOWANCE_USD == 0.75
    cutoff = budget_guard._FEATURE_CUTOFF
    assert cutoff["structured_forecast"] == 3 > cutoff["coach_narrative"], "it does not pause with the narratives at tier 2"
    assert model_routing.ROUTES["coach_narrative.structured_forecast"].feature == "structured_forecast"
    assert RND.MODEL == model_routing.TIER_MODELS[model_routing.NARRATIVE]


def test_a_round_the_budget_refuses_is_recorded_as_missed_and_never_filed_later(monkeypatch):
    live = _live(monkeypatch)
    good = Invoke(_reply_from(RND.prepare(ROUND, readings)["asked"]))
    table = Table()
    out = RND.run(table, today=ROUND, invoke=good, readings=readings, **{**live, "allow": lambda _f: False})
    assert out == {"status": "missed", "reason": "budget_hard_stop", "round_id": ROUND} and good.calls == []
    row = table.items[(POL.PARTITION_PK, f"ROUND#{ROUND}")]
    assert (row["status"], row["reason"]) == ("missed", "budget_hard_stop") and "questions" not in row
    again = RND.run(table, today=ROUND, invoke=good, readings=readings, **live)  # the budget is back the same day
    assert again["status"] == "exists" and good.calls == [] and table.items[(POL.PARTITION_PK, f"ROUND#{ROUND}")] == row
    # the allowance: the cost recorded on this month's own round rows, plus a reserve for the round about to run
    spent = Table()
    for i, cost in enumerate((0.30, 0.30, 0.06)):
        day = _day(ROUND, 7 * i)
        spent.items[(POL.PARTITION_PK, f"ROUND#{day}")] = {"pk": POL.PARTITION_PK, "sk": f"ROUND#{day}", "usage": {"cost_usd": cost}}
        spent.items[(POL.PARTITION_PK, f"ROUND#{day}#Q#x")] = {"pk": POL.PARTITION_PK, "sk": f"ROUND#{day}#Q#x", "usage": {"cost_usd": 9.0}}
    spent.items[(POL.PARTITION_PK, "ROUND#2026-12-28")] = {"pk": POL.PARTITION_PK, "sk": "ROUND#2026-12-28", "usage": {"cost_usd": 5.0}}
    assert RND.month_spend(spent, ROUND) == pytest.approx(0.66)  # January's round rows only: not December's, not question rows
    assert RND.allowance_spent(spent, ROUND) is True and RND.allowance_spent(Table(), ROUND) is False
    assert 0.66 + RND.ROUND_RESERVE_USD > POL.MONTHLY_ALLOWANCE_USD > 0.60 + RND.ROUND_RESERVE_USD
    late = _day(ROUND, 21)  # the fourth Monday of that January
    out = RND.run(spent, today=late, invoke=good, readings=readings, **live)
    assert out == {"status": "missed", "reason": "monthly_allowance", "round_id": late} and good.calls == []
    assert spent.items[(POL.PARTITION_PK, f"ROUND#{late}")]["status"] == "missed"

    class Unreadable(Table):
        def query(self, **kw):
            raise RuntimeError("throttled")

    assert RND.allowance_spent(Unreadable(), ROUND) is True  # a spend that cannot be read refuses the round


# ── shakedown rounds: designated at filing, in no scored result ───────────────────────────────────
def test_a_shakedown_round_is_designated_at_filing_and_never_scored(monkeypatch):
    live = _live(monkeypatch)
    asked = RND.prepare(ROUND, readings)["asked"]
    table = Table()
    out = RND.run(table, today=ROUND, shakedown=True, invoke=Invoke(_reply_from(asked)), readings=readings, **live)
    assert out["status"] == "filed"
    round_row = table.items[(POL.PARTITION_PK, f"ROUND#{ROUND}")]
    rows = [r for (_pk, sk), r in table.items.items() if POL.is_question_sk(sk)]
    assert round_row["shakedown"] is True and len(rows) == 19 and all(r["shakedown"] is True for r in rows)
    for r in rows:  # inside the hashed content: flipping it afterwards breaks the row's own hash
        frozen = {k: v for k, v in r.items() if k not in ("pk", "sk", "row_sha256", "status")}
        assert RND.canonical_sha256(json.loads(json.dumps(frozen, default=float))) == r["row_sha256"]
        assert RND.canonical_sha256({**json.loads(json.dumps(frozen, default=float)), "shakedown": False}) != r["row_sha256"]
    later = {**SERIES, "sleep_duration_hours": {**SERIES["sleep_duration_hours"], **{_day(ROUND, k): 7.0 for k in range(1, 8)}}}
    after = lambda m, s, e: sorted((d, v) for d, v in later.get(m, {}).items() if s <= d <= e)  # noqa: E731
    RES.resolve_due(table, _day(ROUND, 12), after, lambda _t, _s, _e: True)
    resolved = [json.loads(json.dumps(r, default=float)) for (_pk, sk), r in table.items.items() if POL.is_question_sk(sk)]
    assert sum(1 for r in resolved if r["status"] == "resolved") >= 8 and all(r["shakedown"] is True for r in resolved)
    assert SC.scored_rows(resolved) == [] and SC.scored_rounds(resolved) == 0  # resolved, and in no result and no round count
    assert "shakedown" not in open(os.path.join(_REPO, "lambdas", "coach", "structured_resolver.py")).read().split('"""', 2)[2]
    assert POL.public_view(round_row, live=True)["shakedown"] is True  # and a reader is told which rounds they were


# ── nutrition: complete food days only, in all three uses ─────────────────────────────────────────
#: The state the shared rule gives a row of each kind. ``unknown``: a diary row with no import stamp — completeness
#: unknown, NOT complete (owner decision 2026-11-29).
BASES = {
    "complete_confirmed": "complete",
    "partial_confirmed": "partial",
    "partial_inferred": "partial",
    "unknown": "unknown",
}
#: An incomplete day carries an absurd protein figure, so any use that let one through would show.
ABSURD = {"partial_inferred": 9999.0, "partial_confirmed": 1.0, "unknown": 5555.0}


def _food_table(monkeypatch, week_bases):
    """A stand-in for PR #6406's shared read (``complete_logs``: the rows that are a whole day's log, judged from each
    row alone) and a food log whose incomplete and unknown days carry absurd protein figures."""
    from coach import metric_trailing_series as MTS
    from health import nutrition_logging as NL

    rows = {}
    for i in range(1, 41):  # the 40 days before the round day
        if i % 5 == 0:
            basis = ("partial_inferred", "partial_confirmed", "missing_no_row")[i % 3]
        else:
            basis = "unknown" if i % 7 == 3 else "complete_confirmed"
        rows[_day(ROUND, -i)] = basis
    rows.update({_day(ROUND, k): b for k, b in zip(range(1, 8), week_bases)})

    def source_items(_table, _user, source, start, end):
        assert source == "macrofactor"
        out = []
        for d, basis in sorted(rows.items()):
            if start <= d <= end and basis != "missing_no_row":
                grams = 180.0 + (int(d[-2:]) % 7) if BASES[basis] == "complete" else ABSURD[basis]
                out.append({"sk": f"DATE#{d}", "total_protein_g": grams, "_basis": basis})
        return out

    seen = {"calls": 0}

    def complete_logs(items):
        seen["calls"] += 1
        return [r for r in items or () if BASES.get((r or {}).get("_basis")) == "complete"]

    monkeypatch.setattr(MTS, "source_items", source_items)
    monkeypatch.setattr(NL, "complete_logs", complete_logs, raising=False)
    monkeypatch.setattr(NL, "min_complete_days", lambda n=7: n // 2 + 1, raising=False)
    return rows, seen


def test_partial_and_unknown_food_days_reach_no_threshold_reference_or_resolution(monkeypatch):
    week = [
        "complete_confirmed",
        "partial_inferred",
        "unknown",
        "partial_confirmed",
        "complete_confirmed",
        "complete_confirmed",
        "complete_confirmed",
    ]
    rows, seen = _food_table(monkeypatch, week)
    read = RND.default_readings(object())
    got = dict(read("total_protein_g", _day(ROUND, -40), _day(ROUND, 7)))
    assert seen["calls"] >= 1, "the food reader is a call of the shared read, not a rule of its own"
    assert set(got) == {d for d, b in rows.items() if BASES.get(b) == "complete"}
    assert 180.0 <= min(got.values()) and max(got.values()) <= 186.0
    assert not {d for d, b in rows.items() if b == "unknown"} & set(got), "a stampless row is never a complete day"
    protein = "total_protein_g.w1.mean.p"

    def both(metric, start, end):  # every other series from the synthetic store, the food log through the real reader
        return read(metric, start, end) if metric in RND.NUTRITION_METRICS else readings(metric, start, end)

    asked = {a["q"]["id"]: a for a in RND.prepare(ROUND, both)["asked"]}[protein]
    complete_28 = [v for d, v in got.items() if _day(ROUND, -28) <= d <= _day(ROUND, -1)]
    # 1. the threshold: the median of the COMPLETE days among the 28 before the round day
    assert asked["terms"]["threshold"] == round(REF.percentile(complete_28, 0.5)) and 180 <= asked["terms"]["threshold"] <= 186
    # 2. the references: built from weekly means of complete days only — no 9999, 5555 or 1 can be inside them
    for name in (REG.NOTHING_CHANGES, REG.HISTORY):
        assert 0.02 <= asked["references"][name]["probability"] <= 0.98 and asked["references"][name]["n"] >= REF.MIN_SAMPLE
    series = REF.usable({d: v for d, v in got.items() if d < ROUND}, "total_protein_g", SUNDAY)
    means = [REF.target_value(series, _day(SUNDAY, -i), REG.BY_ID[protein]["target"]) for i in range(56)]
    assert all(m is None or 180.0 <= m <= 186.0 for m in means) and sum(m is not None for m in means) >= REF.MIN_SAMPLE
    # 3. the resolution: four complete days of the seven; the partial days and the unknown one are not intake
    row = next(r for r in _dry_round()[1]["round"]["questions"] if r["question_id"] == protein)
    window = dict(read("total_protein_g", row["target"]["window_start"], row["target"]["window_end"]))
    assert len(window) == 4 and max(window.values()) <= 186.0
    solved = RES.resolve_row(row, window, row["resolves_from"])["resolution"]
    assert 180.0 <= solved["value"] <= 186.0 and set(solved["reference_scores"]) == {REG.NOTHING_CHANGES, REG.HISTORY}
    # one complete day that turns out stampless (unknown) and the week is void for the forecaster and the references
    _food_table(monkeypatch, ["complete_confirmed", "partial_inferred", "unknown", "partial_confirmed", "unknown"] + week[5:])
    thin = dict(RND.default_readings(object())("total_protein_g", row["target"]["window_start"], row["target"]["window_end"]))
    assert len(thin) == 3 and RES.resolve_row(row, thin, row["void_from"])["status"] == "void"


def test_a_shared_rule_that_counts_a_stampless_row_keeps_every_nutrition_question_off(monkeypatch):
    """Owner decision 2026-11-29: a food row with no import stamp is completeness unknown, not complete. If the shared
    rule on main still counted it, the protein question is not asked and the food reader returns nothing."""
    from health import nutrition_logging as NL

    monkeypatch.undo()  # the real readiness check, without the fixture's stand-in
    monkeypatch.setattr(NL, "min_complete_days", lambda n=7: n // 2 + 1, raising=False)
    monkeypatch.setattr(NL, "complete_logs", lambda items: list(items or ()), raising=False)  # counts the stampless row
    assert RND.nutrition_ready() is False
    assert RND.complete_food_days(object(), "total_protein_g", _day(ROUND, -28), SUNDAY) is None
    monkeypatch.setattr(NL, "complete_logs", lambda items: [r for r in items or () if r.get("ingested_at")], raising=False)
    assert RND.nutrition_ready() is True  # a stampless row excluded: the rule the registry was approved against


def test_without_the_shared_rule_the_food_reader_returns_nothing(monkeypatch):
    from health import nutrition_logging as NL

    monkeypatch.undo()
    if hasattr(NL, "complete_logs"):
        pytest.skip("PR #6406 is merged: the shared rule exists")
    assert RND.complete_food_days(object(), "total_protein_g", _day(ROUND, -28), SUNDAY) is None
    assert RND.default_readings(object())("total_protein_g", _day(ROUND, -28), SUNDAY) is None


# ── the public read the presentation will use (unrouted, off) ─────────────────────────────────────
def test_a_sealed_row_never_leaves_through_the_method_2_public_read(monkeypatch):
    """End to end on the read path the method 2 presentation will use: a full round in the table, three questions
    sealed, read through the Site API's door AND through a raw table handed over by mistake."""
    from web import narrative_publication as NPG, site_api_structured as PUB

    live = _live(monkeypatch)
    asked = RND.prepare(ROUND, readings)["asked"]
    reply = _reply_from(asked)
    for a in reply["answers"]:
        if a["id"] in BLINDED:
            a.update({"probability": SENTINEL} if "probability" in a else {"q10": -4.242, "q50": -4.0, "q90": -3.0})
    table = Table()
    assert RND.run(table, today=ROUND, invoke=Invoke(reply), readings=readings, **live)["status"] == "filed"
    reads = len(table.calls)
    assert PUB.public_record(table) == {"state": "off"} and len(table.calls) == reads  # off: it reads nothing
    monkeypatch.setattr(POL, "PUBLIC_LIVE", True)
    nonces = [r["commitment_nonce"] for r in table.items.values() if r.get("commitment_nonce")]
    assert len(nonces) == 3  # the three sealed question rows (the round row holds the same three in its frozen copies)
    for handle in (NPG.wrap(table), table):
        out = PUB.public_record(handle)
        body = json.dumps(out, default=float)
        assert out["state"] == "ok" and len(out["rounds"]) == 1 and len(out["questions"]) == 19
        sealed = [q for q in out["questions"] if q["question_id"] in BLINDED]
        assert len(sealed) == 3 and all(set(q) <= set(POL.PUBLIC_SEALED_FIELDS) and q["commitment"]["sha256"] for q in sealed)
        assert all("answer" in q for q in out["questions"] if q["question_id"] not in BLINDED)  # filed in the open
        for needle in (str(SENTINEL), "4.242", *nonces, "commitment_nonce", '"evidence"', "ROUND#", "USER#"):
            assert needle not in body, needle
        assert all("answer" not in q for r in out["rounds"] for q in r["questions"] if q["question_id"] in BLINDED)
    # at resolution the answer, the references and the nonce are released, and the commitment checks out
    key = (POL.PARTITION_PK, f"ROUND#{ROUND}#Q#weight_lbs.w1.change.q")
    table.items[key].update(status=POL.RESOLVED, resolution={"value": -2.0, "resolved_on": _day(ROUND, 9)})
    opened = next(q for q in PUB.public_record(NPG.wrap(table))["questions"] if q["question_id"] == "weight_lbs.w1.change.q")
    assert float(opened["answer"]["q10"]) == pytest.approx(-4.242) and POL.verify_commitment(json.loads(json.dumps(opened, default=float)))
    still = [q for q in PUB.public_record(NPG.wrap(table))["questions"] if q["question_id"] in BLINDED and "answer" not in q]
    assert len(still) == 2


def test_a_public_reader_of_the_partition_must_go_through_the_gate():
    """Fails the build the moment a module under lambdas/web/ names the partition or its policy without using the
    allowlisted view — and the one that exists has no route of its own (it joins /api/calibration only while public)."""
    readers = []
    for root, _dirs, files in os.walk(os.path.join(_REPO, "lambdas", "web")):
        for name in files:
            if name.endswith(".py"):
                text = open(os.path.join(root, name), encoding="utf-8").read()
                if POL.SOURCE_NAME in text or "structured_prediction_policy" in text:
                    readers.append(name)
                    assert "public_view(" in text or "public_response(" in text, f"{name} reads method 2 rows outside the gate"
    assert sorted(readers) == ["narrative_publication.py", "site_api_structured.py"]
    routes = open(os.path.join(_REPO, "lambdas", "web", "site_api_lambda.py"), encoding="utf-8").read()
    assert "site_api_structured" not in routes and "public_record" not in routes


# ── the existing grading-stalled gauge, prepared for cut-over ─────────────────────────────────────
def test_a_method_2_resolution_resets_the_existing_grading_stalled_gauge(monkeypatch):
    stamped, emitted = [], []
    monkeypatch.setattr(ev, "_write_last_decided_date", lambda day: stamped.append(day))
    monkeypatch.setattr(ev, "_read_last_decided_date", lambda: "2027-01-01")
    monkeypatch.setattr(ev, "_cw", type("CW", (), {"put_metric_data": lambda self, **k: emitted.append(k)})())
    quiet = ev.emit_grading_liveness({"status": "off"}, 0, "2027-01-20")  # the method is off: exactly as before
    assert quiet["days_since_last_decided"] == 19 and quiet["decided_count"] == 0 and stamped == []
    live = ev.emit_grading_liveness({"structured_resolved": 2, "status": "ok", "resolved": 2}, 0, "2027-01-20")
    assert live["days_since_last_decided"] == 0 and stamped == ["2027-01-20"]
    assert live["decided_count"] == 0, "DecidedCount stays the method 1 count"
    assert RES.resolve_due(Table(), ROUND).get("structured_resolved", 0) == 0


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
        assert "method_version" not in v1 and POL.method_version_of(v1) == "1"
    row = _row("recovery_score.d1.q")
    assert POL.method_version_of(row) == "2.0"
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
    "lambdas/web/site_api_structured.py": "the public read the presentation will use: unrouted, off, every row through public_view",
    "lambdas/coach/structured_references.py": "the references: pure, reads no row (names the producer in its notes)",
    "lambdas/ai/budget_guard.py": "the feature's budget band (a comment names the policy module); reads no row",
    "lambdas/experiment/phase_taxonomy.py": "the partition's class (CROSS_PHASE); reads no row",
    "lambdas/ingestion/source_registry.py": "the partition's live-census disposition (UNREGISTERED_PARTITIONS, #6591); reads no row",
    "lambdas/coach/structured_round_door.py": "the Lambda door: runs the round, stamps RUN#<day> with counts only",
    "lambdas/operational/public_brief_qa.py": "the Monday dead-men: the round's reads the RUN# stamp and the round row's status only",
    "lambdas/coach/coach_history_summarizer.py": "the host: dispatches {mode: structured_round} to the door; reads no row (asserted below)",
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


def test_no_owner_facing_reader_reaches_the_partition_except_through_the_owner_view(monkeypatch):
    monkeypatch.setattr(POL, "ROUND_LIVE", False)  # judged on the committed-off answer shape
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
        if rel == "lambdas/coach/coach_history_summarizer.py":  # the round's host: the dispatch is its only mention
            lines = [ln for ln in open(os.path.join(_REPO, rel), encoding="utf-8") if any(n in ln for n in needles)]
            assert len(lines) == 3 and all("structured_round_door" in ln or '"structured_round"' in ln for ln in lines), lines
            continue
        assert rel not in found, rel
    # the detector is not blind: it finds the producer by the partition's own name
    assert POL.SOURCE_NAME in open(os.path.join(_REPO, "lambdas/common/structured_prediction_policy.py"), encoding="utf-8").read()
    # and the evaluator's hand-off returns counts, never a row
    assert set(RES.resolve_due(Table(), ROUND)) == {"status"}
