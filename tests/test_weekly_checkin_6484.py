"""tests/test_weekly_checkin_6484.py — the Sunday-morning transformation check-in (#6484, epic #6014).

Owner design approval 2026-11-30 (C1 YES, C2 YES, C3 AMENDED "protect muscle, keep pace"). What this holds:

  1. EVERY RULE, FIRST MATCH — unknown, data gap (each threshold at its boundary), lean risk as AMENDED (fast beyond
     tolerance AND a habit slip, or >= 2 anchors tripped), behind (two consecutive Sundays), hold (+ <= 1 nudge).
  2. THE C3 PACE GUARD — eat-to-the-floor is offered on lifting days only, and withheld when its projected effect would
     take the pace below the band's top edge (the boundary itself is allowed: it reaches the edge, never crosses it).
  3. THE LADDER — the lowest unmet rung plus at most one more; rung 3 only with lifting effort measured and steady and
     recovery not down; rung 4 only in proposal mode, with steps at the floor all 7 days and the 14-day rate also below.
  4. THE CAPS — never more than `max_levers` levers, every lever from the registry, never a deload (a sweep).
  5. THE SURFACE — the bullet shows pace only as in / above / below the band (no rate, no weight); the answer parser;
     the trial report (performed, not committed).
  6. THE STORE, THE ANSWER, THE TITRATION SWITCH — written once; a yes on the intake lever applies the titration's own
     proposal once; the switch ships off and an off switch leaves the titration's decision untouched.
  7. THE DEAD-MAN — a missing Sunday row is `missed_2` with its own alert once armed, and it rides the calibration block.
  8. OWNER-ONLY — no `lambdas/web/` or `lambdas/emails/` module imports any check-in module (the May tracker's
     contract-test pattern), the tier and the phase class are declared.
"""

# premerge-gate: #6484: os.walk sweep of lambdas/web/ and lambdas/emails/ — no published-surface module imports the owner-only weekly check-in

from __future__ import annotations

import itertools
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lambdas"))
sys.path.insert(0, str(ROOT))
os.environ.setdefault("S3_BUCKET", "test-bucket")  # the mcp package's config (the titration leg's parity test)
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

from training import (
    weekly_checkin as wc,  # noqa: E402
    weekly_checkin_store as store,  # noqa: E402
)

SAT = "2026-11-28"
SUN = "2026-11-29"
CFG = wc.settings()
FLOOR, CEIL = 3.0, 3.5
STEPS = 12000


def _steps(weekday=(STEPS,) * 5, weekend=(STEPS,) * 2):
    days = [{"date": wc.shift("2026-11-22", i), "steps": s} for i, s in enumerate(list(weekend[:1]) + list(weekday) + list(weekend[1:]))]
    return wc.steps_split(days, STEPS)


def _inputs(**over):
    """A clean on-pace week: every rule's negative fixture."""
    base = {
        "saturday": SAT,
        "pace28": {"rate_lb_wk": 3.25, "rate_se_lb_wk": 0.1, "provisional": False},
        "rate14": {"rate_lb_wk": 3.2, "rate_se_lb_wk": 0.3, "provisional": False},
        "band": {"floor_lb_wk": FLOOR, "ceiling_lb_wk": CEIL, "source": "charter rate band"},
        "weighins_7": 7,
        "weighins_14": 14,
        "weighin_days_missing_7": [],
        "food": {
            "complete_logs_7": 7,
            "incomplete_days_7": [],
            "under_floor_days": 0,
            "measured_days": 7,
            "lifting_days_under": 0,
            "lifting_shortfall_kcal": 0.0,
        },
        "protein": {"floor_days": 6, "measured_days": 7, "partial_days": []},
        "steps": _steps(),
        "walks": {"weekday_walk_days": 3, "weekend_longest_outside_min": 60.0},
        "anchors": {"state": "measured", "tripped": [], "down": []},
        "rpe_drift": {"state": "measured", "drifting": []},
        "recovery": {"state": "measured", "down": False},
        "bodyscan": {"state": "absent"},
        "tape": {"state": "ok"},
        "cardio": {"effort": "unknown", "hard_doses": None},
        "titration": {"week": "2026-11-30", "record": True, "proposal": None},
        "read_errors": {},
    }
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict) and not k.startswith("="):
            base[k] = {**base[k], **v}
        else:
            base[k.lstrip("=")] = v
    return base


def _ev(inputs=None, prior=None, decision=None, cfg=None, **over):
    return wc.evaluate(inputs or _inputs(**over), prior=prior, prior_decision=decision, cfg=cfg or CFG)


def _ids(row):
    return [lv["id"] for lv in row["levers"]]


def _below_row(sunday):
    return {"sunday": sunday, "rule": "hold", "pace": {"position": "below"}}


def _lean_row(sunday):
    return {"sunday": sunday, "rule": "lean_risk", "pace": {"position": "above"}}


FAST = {"rate_lb_wk": 4.0, "rate_se_lb_wk": 0.1}  # 4.0 - 0.125 tolerance > 3.5: faster than the band top beyond it
SLOW = {"rate_lb_wk": 2.5, "rate_se_lb_wk": 0.1}  # 2.5 + 0.125 < 3.0: below the floor beyond it


# ── the charter block ──────────────────────────────────────────────────────────


def test_the_rule_values_are_the_charters_and_the_switch_ships_off():
    assert CFG["readable"] and CFG["max_levers"] == 2 and CFG["behind_sundays"] == 2
    assert (CFG["min_weighins_7d"], CFG["min_weighins_14d"], CFG["min_food_logs_7d"]) == (4, 10, 5)
    assert (CFG["food_under_days"], CFG["protein_days_min"], CFG["anchors_down_min"], CFG["maintenance_after"]) == (3, 5, 2, 3)
    assert CFG["titration_via_checkin"] is False, "today's titration behaviour holds until he turns the switch on"


# ── 1. the rules ───────────────────────────────────────────────────────────────


def test_a_clean_on_pace_week_holds_and_says_nothing_changes():
    row = _ev()
    assert row["rule"] == "hold" and row["levers"] == [] and row["pace"]["position"] == "in"
    assert row["bullet"].endswith("Nothing changes this week.")
    assert row["pk"] == wc.PK and row["sk"] == "WEEK#" + SUN and row["read_through"] == SAT and row["tier"] == "owner_only"


@pytest.mark.parametrize(
    "over,gap",
    [
        ({"weighins_7": 3}, True),
        ({"weighins_7": 4}, False),
        ({"weighins_14": 9}, True),
        ({"weighins_14": 10}, False),
        ({"food": {"complete_logs_7": 4}}, True),
        ({"food": {"complete_logs_7": 5}}, False),
    ],
)
def test_the_data_gap_fires_below_each_threshold_and_not_at_it(over, gap):
    row = _ev(**over)
    assert (row["rule"] == "data_gap") is gap, row["rule"]
    if gap:
        assert _ids(row) == ["close_the_gap"], "a data gap proposes ONE lever and nothing else changes"


def test_the_gap_lever_names_the_log_and_the_days():
    row = _ev(
        weighins_7=2, weighin_days_missing_7=["2026-11-24", "2026-11-26"], food={"complete_logs_7": 3, "incomplete_days_7": ["2026-11-25"]}
    )
    (lv,) = row["levers"]
    assert "weigh-ins" in lv["text"] and "2026-11-24" in lv["text"] and "2026-11-25" in lv["text"]
    assert lv["binds"]["kind"] == "logging"


def test_a_gap_comes_before_lean_risk():
    assert _ev(weighins_7=3, pace28=FAST, food={"under_floor_days": 4})["rule"] == "data_gap"


def test_a_broken_read_is_unknown_never_his_gap():
    row = _ev(read_errors={"weigh_ins": "ClientError"}, weighins_7=None, weighins_14=None)
    assert row["rule"] == "unknown" and row["levers"] == []
    assert any(f["id"] == "unreadable" and f["label"] == "read_failed" for f in row["facts"])


def test_lean_risk_needs_pace_faster_than_the_top_beyond_tolerance_and_a_slip():
    assert _ev(pace28=FAST, food={"under_floor_days": 3})["rule"] == "lean_risk"
    # a hair over the top but inside the tolerance is not fast: hold, nothing trimmed
    assert _ev(pace28={"rate_lb_wk": 3.6, "rate_se_lb_wk": 0.1}, food={"under_floor_days": 3})["rule"] == "hold"
    # in the band with the same slip: not lean risk (the amendment: pace stays the target)
    assert _ev(food={"under_floor_days": 5})["rule"] == "hold"
    # fast with no habit slipping: ahead, hold
    row = _ev(pace28=FAST)
    assert row["rule"] == "hold" and any(f["id"] == "ahead_no_slip" for f in row["facts"])


@pytest.mark.parametrize(
    "slip",
    [
        {"food": {"under_floor_days": 3}},
        {"protein": {"floor_days": 4}},
        {"recovery": {"state": "measured", "down": True}},
        {"rpe_drift": {"state": "measured", "drifting": ["bench"]}},
    ],
)
def test_each_habit_slip_with_fast_pace_is_lean_risk(slip):
    assert _ev(pace28=FAST, **slip)["rule"] == "lean_risk"


def test_two_tripped_anchors_are_lean_risk_whatever_the_pace_and_one_is_not():
    assert _ev(anchors={"tripped": ["bench", "squat"]})["rule"] == "lean_risk"
    assert _ev(anchors={"tripped": ["bench"]})["rule"] == "hold"


def test_lean_levers_protein_first_then_hold_conditioning():
    row = _ev(pace28=FAST, protein={"floor_days": 3}, food={"under_floor_days": 4, "lifting_days_under": 3, "lifting_shortfall_kcal": 900})
    assert _ids(row) == ["protein_days", "hold_conditioning"]


# ── 2. the C3 pace guard ───────────────────────────────────────────────────────


def _guard(shortfall, rate=4.0):
    return _ev(
        pace28={"rate_lb_wk": rate, "rate_se_lb_wk": 0.1},
        food={"under_floor_days": 4, "lifting_days_under": 3, "lifting_shortfall_kcal": shortfall},
    )


def test_eat_to_floor_is_offered_on_lifting_days_when_the_pace_stays_above_the_top():
    row = _guard(1000)  # effect 1000/7/500 = 0.29 lb/wk < the excess 4.0 - 0.125 - 3.5 = 0.375
    assert _ids(row) == ["hold_conditioning", "eat_to_floor_lifting_days"]
    eat = row["levers"][1]
    assert eat["binds"]["days"] == "lifting" and "rest days are unchanged" in eat["text"]


def test_eat_to_floor_is_withheld_when_it_would_take_pace_below_the_band_top():
    row = _guard(2000)  # effect 0.57 lb/wk > the 0.375 excess
    assert "eat_to_floor_lifting_days" not in _ids(row)
    assert any(f["id"] == "eat_to_floor_withheld" and "below the band's top edge" in f["text"] for f in row["facts"])


def test_the_guard_boundary_reaches_the_top_edge_and_never_crosses_it():
    excess = 4.0 - 0.125 - 3.5
    at_edge = excess * 7 * CFG["kcal_per_lb_wk"]
    assert "eat_to_floor_lifting_days" in _ids(_guard(at_edge))
    assert "eat_to_floor_lifting_days" not in _ids(_guard(at_edge + 50))


def test_eat_to_floor_is_never_offered_when_lean_risk_came_from_anchors_at_an_in_band_pace():
    row = _ev(anchors={"tripped": ["bench", "squat"]}, food={"under_floor_days": 4, "lifting_days_under": 2, "lifting_shortfall_kcal": 300})
    assert row["rule"] == "lean_risk" and "eat_to_floor_lifting_days" not in _ids(row)


def test_three_lean_sundays_name_maintenance_as_his_call_never_a_lever():
    prior3 = [_lean_row("2026-11-22"), _lean_row("2026-11-15")]
    row = _ev(prior=prior3, pace28=FAST, food={"under_floor_days": 3})
    assert row["lean_risk_sundays"] == 3
    named = [f for f in row["facts"] if f["id"] == "maintenance_named"]
    assert named and "your call" in named[0]["text"] and all("maintenance" not in lv["id"] for lv in row["levers"])
    row2 = _ev(prior=prior3[:1], pace28=FAST, food={"under_floor_days": 3})
    assert not [f for f in row2["facts"] if f["id"] == "maintenance_named"]


# ── 3. behind and the ladder ───────────────────────────────────────────────────


def test_behind_needs_two_consecutive_sundays():
    once = _ev(pace28=SLOW)
    assert once["rule"] == "hold" and any(f["id"] == "below_once" for f in once["facts"])
    twice = _ev(pace28=SLOW, prior=[_below_row("2026-11-22")])
    assert twice["rule"] == "behind"
    gap_week = _ev(pace28=SLOW, prior=[_below_row("2026-11-15")])  # not last Sunday: the run broke
    assert gap_week["rule"] == "hold"


def test_a_rate_a_hair_under_the_floor_within_tolerance_is_never_behind():
    assert _ev(pace28={"rate_lb_wk": 2.95, "rate_se_lb_wk": 0.1}, prior=[_below_row("2026-11-22")])["rule"] == "hold"


def _behind(**over):
    return _ev(pace28=SLOW, prior=[_below_row("2026-11-22")], **over)


def test_the_ladder_starts_at_the_lowest_unmet_rung_plus_one():
    row = _behind(steps=_steps(weekday=(9000, 9000, 12500, 9000, 12000)), walks={"weekend_longest_outside_min": 30.0})
    assert _ids(row) == ["weekday_walks", "weekend_long_walk"]
    assert row["levers"][0]["binds"] == {"kind": "steps_walks", "weekdays": 2, "minutes": row["levers"][0]["binds"]["minutes"]}


def test_rung_three_needs_steady_lifting_effort_and_recovery_not_down():
    assert _ids(_behind()) == ["easy_blocks_plus10"]
    for over in (
        {"rpe_drift": {"state": "measured", "drifting": ["bench"]}},
        {"=rpe_drift": {"state": "absent", "drifting": None}},
        {"recovery": {"state": "measured", "down": True}},
        {"=recovery": {"state": "absent", "down": None}},
    ):
        row = _behind(**over)
        assert "easy_blocks_plus10" not in _ids(row), over
        assert any(f["id"] == "rung3_withheld" for f in row["facts"])


def test_rung_three_steps_to_a_second_hard_dose_after_the_easy_step_was_taken():
    took = {"answers": [{"lever_id": "easy_blocks_plus10", "answer": "yes"}]}
    assert _ids(_behind(**{})) == ["easy_blocks_plus10"]
    assert _ids(wc.evaluate(_inputs(pace28=SLOW), prior=[_below_row("2026-11-22")], prior_decision=took, cfg=CFG))[0] == "second_hard_dose"


ON = {**CFG, "titration_via_checkin": True}
DOWN = {"action": "down", "step_kcal": -150}


def test_the_intake_rung_never_fires_while_the_switch_is_off():
    row = _behind(rate14={"rate_lb_wk": 2.4}, titration={"proposal": DOWN}, **{"=rpe_drift": {"state": "absent", "drifting": None}})
    assert "intake_step" not in _ids(row) and any(f["id"] == "intake_direct" for f in row["facts"])


def test_the_intake_rung_needs_steps_at_the_floor_the_14_day_rate_below_and_the_titrations_own_step():
    base = dict(pace28=SLOW, rate14={"rate_lb_wk": 2.4, "rate_se_lb_wk": 0.2}, titration={"proposal": DOWN})
    base["=rpe_drift"] = {"state": "absent", "drifting": None}  # rung 3 withheld, so rung 4 is next
    prior = [_below_row("2026-11-22")]
    assert _ids(wc.evaluate(_inputs(**base), prior=prior, cfg=ON)) == ["intake_step"]
    lv = wc.evaluate(_inputs(**base), prior=prior, cfg=ON)["levers"][0]
    assert lv["binds"] == {"kind": "titration", "week": "2026-11-30", "step_kcal": -150}
    for bad in (
        {"rate14": {"rate_lb_wk": 3.2}},  # the 14-day rate is in the band: not the same side
        {"steps": _steps(weekday=(STEPS, STEPS, STEPS, STEPS, 11000))},  # one day under the floor
        {"titration": {"proposal": None}},  # the titration's own rule has no step
    ):
        assert "intake_step" not in _ids(wc.evaluate(_inputs(**{**base, **bad}), prior=prior, cfg=ON)), bad


# ── hold: at most one nudge ────────────────────────────────────────────────────


def test_an_on_pace_week_holds_with_at_most_one_habit_nudge():
    row = _ev(protein={"floor_days": 3}, steps=_steps(weekday=(9000,) * 5))
    assert row["rule"] == "hold" and _ids(row) == ["protein_days"]
    assert _ids(_ev(steps=_steps(weekday=(9000,) * 5))) == ["weekday_walks"]


# ── 4. the caps: <= 2 levers, registered, never a deload ───────────────────────


def _sweep():
    paces = [FAST, SLOW, {"rate_lb_wk": 3.25, "rate_se_lb_wk": 0.1}, {"rate_lb_wk": 3.6, "rate_se_lb_wk": 0.05}]
    slips = [{}, {"food": {"under_floor_days": 5, "lifting_days_under": 3, "lifting_shortfall_kcal": 400}}, {"protein": {"floor_days": 2}}]
    worlds = [
        {},
        {"anchors": {"tripped": ["bench", "squat", "row"]}},
        {"steps": _steps(weekday=(8000,) * 5)},
        {"walks": {"weekend_longest_outside_min": 0.0}},
    ]
    priors = [None, [_below_row("2026-11-22")], [_lean_row("2026-11-22"), _lean_row("2026-11-15")]]
    for p, s, w, pr, cfg in itertools.product(paces, slips, worlds, priors, (CFG, ON)):
        over = {"pace28": p, "rate14": {"rate_lb_wk": p["rate_lb_wk"]}, "titration": {"proposal": DOWN}, **s, **w}
        yield wc.evaluate(_inputs(**over), prior=pr, cfg=cfg)


def test_never_more_than_two_levers_never_an_unregistered_one_never_a_deload():
    rows = list(_sweep())
    assert len(rows) > 200
    for row in rows:
        assert len(row["levers"]) <= CFG["max_levers"]
        assert all(lv["id"] in wc.LEVERS for lv in row["levers"])
        text = " ".join([row["bullet"]] + [lv["text"] + lv["short"] for lv in row["levers"]]).lower()
        assert "deload" not in text, row["bullet"]
        assert [lv["n"] for lv in row["levers"]] == list(range(1, len(row["levers"]) + 1))
    assert {r["rule"] for r in rows} >= {"lean_risk", "behind", "hold"}


def test_an_unregistered_lever_cannot_be_built():
    with pytest.raises(KeyError):
        wc._lever("deload_week", "x", {})


# ── 5. the surface ─────────────────────────────────────────────────────────────


def test_the_bullet_shows_pace_against_the_band_never_a_rate_or_a_weight():
    row = _ev(pace28=FAST, protein={"floor_days": 3})
    b = row["bullet"]
    assert b.startswith("Week read: lean risk (pace above the band).") and "① " in b and "② " in b and b.endswith("Reply yes/no for each.")
    assert not re.search(r"\d+\.\d+|lb|kg|kcal", b), b


def test_the_bullet_with_one_lever_asks_once():
    b = _ev(weighins_7=2)["bullet"]
    assert "① close the logging gap" in b and b.endswith("Reply yes/no.") and "②" not in b


@pytest.mark.parametrize(
    "text,n,want",
    [
        ("yes", 2, {1: True, 2: True}),
        ("no", 2, {1: False, 2: False}),
        ("Yes to both", 2, {1: True, 2: True}),
        ("yes 1, no 2", 2, {1: True, 2: False}),
        ("1 yes 2 no", 2, {1: True, 2: False}),
        ("no 1 yes 2", 2, {1: False, 2: True}),
        ("yes ①", 2, {1: True}),
        ("y", 1, {1: True}),
    ],
)
def test_the_answer_parser(text, n, want):
    assert wc.parse_answer(text, n) == want


@pytest.mark.parametrize("text,n", [("", 2), ("maybe later", 2), ("yes 3", 2)])
def test_an_unreadable_answer_records_nothing(text, n):
    with pytest.raises(ValueError):
        wc.parse_answer(text, n)


def test_the_trial_report_says_performed_not_committed():
    took = {"answers": [{"lever_id": "weekday_walks", "answer": "yes"}, {"lever_id": "protein_days", "answer": "no"}]}
    row = wc.evaluate(_inputs(walks={"weekday_walk_days": 1}), prior_decision=took, cfg=CFG)
    (t,) = [f for f in row["facts"] if f["id"].startswith("trial_")]
    assert "not performed" in t["text"] and "1 weekdays" in t["text"]
    row2 = wc.evaluate(_inputs(walks={"weekday_walk_days": 2}), prior_decision=took, cfg=CFG)
    assert "— two scheduled weekday walks: performed" in [f for f in row2["facts"] if f["id"].startswith("trial_")][0]["text"]


def test_unknowns_name_the_inputs_still_missing():
    ids = {u["id"] for u in _ev()["unknowns"]}
    assert {"cardio_effort", "hard_doses", "tape_from_chat"} <= ids


# ── the cheap inputs built here ────────────────────────────────────────────────


def test_steps_split_weekday_and_weekend_and_an_absent_day_is_not_zero():
    days = [{"date": "2026-11-22", "steps": 15000}, {"date": "2026-11-23", "steps": 8000}, {"date": "2026-11-24", "steps": None}]
    s = wc.steps_split(days, STEPS)
    assert (s["weekday_mean"], s["weekday_days_measured"], s["weekday_days_at_floor"]) == (8000, 1, 0)
    assert (s["weekend_mean"], s["weekend_days_at_floor"], s["days_measured"]) == (15000, 1, 2)
    assert wc.steps_split(None, STEPS)["state"] == "read_failed"


def test_recovery_is_down_only_when_both_weeks_sit_below_their_own_baseline():
    steady = [60.0, 70.0] * 14
    down_week = [40.0] * 7
    assert wc.recovery_trend(steady + steady[:7] + steady[:7])["down"] is False
    assert wc.recovery_trend(steady + down_week + down_week)["down"] is True
    one = wc.recovery_trend(steady + steady[:7] + down_week)
    assert one["down"] is False and one["this_week_down"] is True
    assert wc.recovery_trend([None] * 42)["state"] == "absent"


def _sess(date, load, rpe, ident="T1"):
    return {"date": date, "identity": ident, "sets": [{"weight_lbs": load, "reps": 5, "rpe": rpe}]}


def test_rpe_drift_needs_flat_loads_and_a_real_rise():
    drift = {
        "bench": [_sess("2026-11-01", 200, 8), _sess("2026-11-08", 200, 8), _sess("2026-11-15", 200, 8.5), _sess("2026-11-22", 200, 9)]
    }
    assert wc.rpe_drift(drift, SAT)["drifting"] == ["bench"]
    heavier = {
        "bench": [_sess("2026-11-01", 200, 8), _sess("2026-11-08", 200, 8), _sess("2026-11-15", 215, 8.5), _sess("2026-11-22", 215, 9)]
    }
    assert wc.rpe_drift(heavier, SAT)["drifting"] == []
    assert wc.rpe_drift({"bench": drift["bench"][:3]}, SAT)["state"] == "absent"


def test_the_calendar():
    assert wc.checkin_sunday(SAT) == SUN and wc.checkin_sunday(SUN) == SUN
    assert wc.expected_sunday(SUN) == SUN and wc.expected_sunday(SAT) == "2026-11-22" and wc.expected_sunday("2026-11-30") == SUN


# ── 6. the store, the answer, the titration switch ─────────────────────────────


class _CondFail(Exception):
    pass


_CondFail.__name__ = "ConditionalCheckFailedException"


class FakeTable:
    def __init__(self):
        self.items = {}
        self.updates = []

    def put_item(self, Item, ConditionExpression=None):
        key = (Item["pk"], Item["sk"])
        if ConditionExpression and key in self.items:
            raise _CondFail("ConditionalCheckFailed")
        self.items[key] = dict(Item)

    def get_item(self, Key):
        it = self.items.get((Key["pk"], Key["sk"]))
        return {"Item": dict(it)} if it else {}

    def query(self, KeyConditionExpression, ExpressionAttributeValues, ScanIndexForward=True, **_kw):
        v = ExpressionAttributeValues
        rows = [i for (pk, sk), i in self.items.items() if pk == v[":pk"] and v[":lo"] <= sk <= v[":hi"]]
        return {"Items": sorted(rows, key=lambda i: i["sk"], reverse=not ScanIndexForward)}

    def update_item(self, Key, UpdateExpression, ConditionExpression, ExpressionAttributeNames, ExpressionAttributeValues):
        it = self.items[(Key["pk"], Key["sk"])]
        n, v = ExpressionAttributeNames, ExpressionAttributeValues
        if it.get(n["#rc"]) != v[":proposed"] or n["#via"] in it:
            raise _CondFail("ConditionalCheckFailed")
        for part in UpdateExpression[4:].split(", "):
            name, val = part.split(" = ")
            it[n[name]] = v[val]
        self.updates.append(Key)


def test_a_row_is_written_once():
    t = FakeTable()
    row = _ev()
    assert store.write_row(t, row) == "written" and store.write_row(t, {**row, "rule": "behind"}) == "exists"
    assert store.read_row(t, SUN)["rule"] == "hold"
    with pytest.raises(ValueError):
        store.write_row(t, {"pk": "USER#matthew#SOURCE#other", "sk": "WEEK#x"})


def test_an_answer_is_recorded_once_and_binds_its_yes_into_the_week():
    t = FakeTable()
    row = _behind(steps=_steps(weekday=(9000,) * 5), walks={"weekend_longest_outside_min": 10.0})
    store.write_row(t, row)
    got = store.record_answer(t, SUN, "yes 1, no 2", "2026-11-29")
    assert got["outcome"] == "recorded" and [a["answer"] for a in got["answers"]] == ["yes", "no"]
    assert got["bindings"] == [{"lever_id": "weekday_walks", "applied": "context", "where": got["bindings"][0]["where"]}]
    env = store.latest(t, "2026-11-30")
    assert env["state"] == "measured" and [a["lever_id"] for a in store.accepted_trials(env)] == ["weekday_walks"]
    assert store.record_answer(t, SUN, "no", "2026-11-29")["outcome"] == "exists", "the first answer stands"
    assert store.record_answer(t, "2026-11-22", "yes", "2026-11-29")["outcome"] == "no_checkin"


def test_no_answer_is_no_change():
    t = FakeTable()
    store.write_row(t, _behind(steps=_steps(weekday=(9000,) * 5)))
    assert store.accepted_trials(store.latest(t, "2026-11-30")) == []


def _titration_record(t, decision):
    from health import titration

    t.put_item(Item=titration.record_item(decision, "2026-11-27"))


def test_the_switch_off_leaves_the_titrations_decision_untouched_and_on_holds_it_as_a_proposal(monkeypatch):
    from health import titration

    assert titration.via_checkin() is False
    stepped = {"week": "2026-11-30", "action": "down", "step_kcal": -150, "base_kcal": 1600, "new_target_kcal": 1450, "reason": "x"}
    stepped.update(reason_code="step_down", position="below", out_of_band_reads=2)
    held = titration.as_proposal(stepped)
    assert held["action"] == "hold" and held["kcal"] == 1600 and held["reason_code"] == titration.PROPOSED
    assert held["proposed"]["action"] == "down" and held["proposed"]["new_target_kcal"] == 1450
    assert titration.as_proposal({**stepped, "action": "hold"})["action"] == "hold"
    monkeypatch.setattr(titration, "_default_charter_reader", lambda path: True if path == titration.CHECKIN_SWITCH_PATH else None)
    assert titration.via_checkin() is True
    monkeypatch.setattr(titration, "_default_charter_reader", lambda path: "true")  # a string is not the switch
    assert titration.via_checkin() is False


def test_a_yes_on_the_intake_lever_applies_the_titrations_own_step_once():
    from health import titration

    t = FakeTable()
    stepped = {"week": "2026-11-30", "action": "down", "step_kcal": -150, "base_kcal": 1600, "new_target_kcal": 1450, "reason": "x"}
    stepped.update(reason_code="step_down", position="below")
    _titration_record(t, titration.as_proposal(stepped))
    base = dict(pace28=SLOW, rate14={"rate_lb_wk": 2.4, "rate_se_lb_wk": 0.2}, titration={"proposal": DOWN})
    base["=rpe_drift"] = {"state": "absent", "drifting": None}
    row = wc.evaluate(_inputs(**base), prior=[_below_row("2026-11-22")], cfg=ON)
    assert _ids(row) == ["intake_step"]
    store.write_row(t, row)
    got = store.record_answer(t, SUN, "yes", "2026-11-29")
    assert got["bindings"][0]["applied"] == "applied"
    rec = titration.read_record(t, "2026-11-30")
    assert rec["action"] == "down" and int(rec["kcal"]) == 1450 and rec["approved_via"] == "weekly_checkin"
    assert titration.apply_proposal(t, "2026-11-30", "2026-11-29") == "already_applied"
    assert len(t.updates) == 1


def test_a_no_on_the_intake_lever_leaves_the_hold():
    from health import titration

    t = FakeTable()
    stepped = {"week": "2026-11-30", "action": "down", "step_kcal": -150, "base_kcal": 1600, "new_target_kcal": 1450, "reason": "x"}
    _titration_record(t, titration.as_proposal({**stepped, "reason_code": "step_down"}))
    base = dict(
        pace28=SLOW, rate14={"rate_lb_wk": 2.4}, titration={"proposal": DOWN}, **{"=rpe_drift": {"state": "absent", "drifting": None}}
    )
    store.write_row(t, wc.evaluate(_inputs(**base), prior=[_below_row("2026-11-22")], cfg=ON))
    store.record_answer(t, SUN, "no", "2026-11-29")
    assert titration.read_record(t, "2026-11-30")["action"] == "hold" and t.updates == []


# ── 7. the dead-man ────────────────────────────────────────────────────────────


def test_the_dead_man_alerts_a_sunday_with_no_row_once_armed():
    from training import calibration_cadence as cc

    miss = store.deadman_row(SUN, False, "2026-11-29")
    assert miss["state"] == cc.MISSED_2 and miss["kind"] == "weekly_checkin" and miss["cycle_start"] == SUN
    assert "No Sunday check-in was built for 2026-11-29" in cc.deadman_alert(miss)
    assert store.deadman_row(SUN, False, "2026-12-06")["state"] == cc.OK  # not armed yet
    assert store.deadman_row(SUN, True, "2026-11-29")["state"] == cc.OK
    assert store.deadman_row(SUN, None, "2026-11-29")["state"] == cc.READ_FAILED
    assert store.deadman_row("2026-12-01", False, "2026-11-29")["week"] == SUN  # midweek still expects the newest Sunday


def test_the_dead_man_rides_the_calibration_block_and_the_alert_path(monkeypatch):
    from coach import calibration_deadman_alert as cda
    from training import calibration_cadence as cc

    monkeypatch.setattr(wc, "settings", lambda reader=None: {**CFG, "dead_man_armed_from": "2026-11-01"})
    row = store.calibration_row_from_table(FakeTable(), SUN)
    assert row["state"] == cc.MISSED_2
    block = {"kinds": {store.CALIBRATION_KIND: row}}
    assert cc.deadman_kinds(block) == ["weekly_checkin"]
    (alert,) = cda.due(block)
    assert alert["own_alert"] is True and alert["event_id"].endswith(SUN)  # its own alert: never held as a nudge
    src = (ROOT / "lambdas/training/calibration_cadence.py").read_text()
    assert "weekly_checkin_store.calibration_row_from_table(table, today)" in src


def test_the_armed_date_is_a_sunday():
    assert wc._day(CFG["dead_man_armed_from"]).weekday() == 6


# ── 8. owner-only ──────────────────────────────────────────────────────────────

_IMPORT_RE = re.compile(
    r"^\s*(?:from|import)\s+[\w.]*\b(?:weekly_checkin|weekly_checkin_store|weekly_checkin_leg|tools_weekly_checkin)\b"
    r"|^\s*from\s+[\w.]+\s+import\s+[^#\n]*\b(?:weekly_checkin|weekly_checkin_store|weekly_checkin_leg|tools_weekly_checkin)\b",
    re.M,
)
PUBLISHED_TREES = ("lambdas/web", "lambdas/emails")


def importers(root: Path, trees=PUBLISHED_TREES) -> list[str]:
    hits = []
    for tree in trees:
        for dirpath, _dirs, files in os.walk(root / tree):
            for f in files:
                if f.endswith(".py"):
                    p = Path(dirpath) / f
                    if _IMPORT_RE.search(p.read_text(encoding="utf-8", errors="replace")):
                        hits.append(str(p.relative_to(root)))
    return sorted(hits)


def test_no_published_surface_imports_the_check_in():
    assert all((ROOT / t).is_dir() for t in PUBLISHED_TREES), "the sweep must reach the trees it claims"
    assert importers(ROOT) == [], "the weekly check-in is owner-only: never on the site, never in an email"


def test_the_sweep_catches_a_planted_importer(tmp_path):
    for tree in PUBLISHED_TREES:
        (tmp_path / tree).mkdir(parents=True)
    (tmp_path / "lambdas/web/x.py").write_text("from training import weekly_checkin\n")
    (tmp_path / "lambdas/emails/y.py").write_text("from mcp.tools_weekly_checkin import tool_manage_weekly_checkin\n")
    assert importers(tmp_path) == ["lambdas/emails/y.py", "lambdas/web/x.py"]


def test_the_tier_and_the_class_are_declared():
    from experiment import phase_taxonomy
    from privacy import field_tiers

    assert field_tiers.SOURCE_TIERS["weekly_checkin"] == field_tiers.TIER_OWNER_ONLY
    assert phase_taxonomy.SOURCE_CLASS["weekly_checkin"] == phase_taxonomy.CROSS_PHASE


# ── #6472: the in-session treadmill block is not the walk the offer asked for ──


def test_a_gym_only_day_did_not_walk_the_offer():
    from training import step_gap_walk as sgw

    day = "2026-11-24"
    hevy = [{"date": day, "exercises": [{"name": "Treadmill", "sets": [{"duration_sec": 2700, "type": "normal"}]}]}]
    assert sgw.performed_minutes(day, [], hevy) == 0.0
    offer = {"state": sgw.WALK, "walk_minutes": 30}
    (row,) = sgw.attribution([day], {day: 8000}, {day: offer}, {day: sgw.performed_minutes(day, [], hevy)})
    assert row["verdict"] == sgw.WALK_SHORT


def test_the_titration_leg_with_the_switch_off_passes_decide_through_unchanged(monkeypatch):
    from health import titration

    from mcp import titration_leg

    stepped = {"week": "2026-11-30", "action": "down", "step_kcal": -150, "base_kcal": 1600, "new_target_kcal": 1450}
    stepped.update(reason_code="step_down", reason="x")
    monkeypatch.setattr(titration_leg, "gather", lambda today: {"cfg": {}})
    monkeypatch.setattr(titration_leg, "history_has", lambda table, week: False)  # no table read in a unit test
    monkeypatch.setattr(titration, "decide", lambda **kw: dict(stepped))
    off = titration_leg.run("2026-11-27", dry_run=True)
    assert off["decision"] == stepped and off["action"] == "down" and off["step_kcal"] == -150
    monkeypatch.setattr(titration, "via_checkin", lambda reader=None: True)
    on = titration_leg.run("2026-11-27", dry_run=True)
    assert on["action"] == "hold" and on["decision"]["proposed"]["action"] == "down"


def test_only_the_session_packet_reads_the_check_in():
    """The bullet leads the plan card, which the session packet carries (coach-session skill); stage 1 and the pre-draft
    keep their pinned read set (tests/test_stage1_reads_5813.py), so no other caller asks for the read."""
    import ast as _ast

    calls = []
    for rel in ("mcp/tools_coach_packet.py", "mcp/tools_plan.py", "mcp/plan_helpers.py"):
        for node in _ast.walk(_ast.parse((ROOT / rel).read_text())):
            if isinstance(node, _ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "attach_coach_context":
                kw = {k.arg: k.value for k in node.keywords}
                calls.append((rel, isinstance(kw.get("with_checkin"), _ast.Constant) and kw["with_checkin"].value is True))
    assert ("mcp/tools_coach_packet.py", True) in calls
    assert [c for c in calls if c[1]] == [("mcp/tools_coach_packet.py", True)]
