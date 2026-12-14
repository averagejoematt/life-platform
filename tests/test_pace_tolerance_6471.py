"""tests/test_pace_tolerance_6471.py — ONE pace comparison with a tolerance, shared by three readers (#6471, #6484).

The 2026-11-30 Hevy review (transform-2) found `nutrition_critics.py` testing `loss < target` with no tolerance: a
rate a hair under the target asked for a logging audit on the same day another surface called the rate too fast.
`training.pace.position` is the one comparison; the weekly check-in, the May tracker and the nutrition critics call it.

What this holds:
  1. THE RULE — "above"/"below" only when the band edge lies outside rate +/- tolerance; tolerance = max(slope SE,
     the charter's share x band width). Both boundaries, both directions.
  2. ONE CONSTANT, CHARTER-OWNED — the share is read from `weekly_checkin.pace.tolerance_band_share`, never a literal
     in a reader; patching the charter moves every reader.
  3. #6471's SPECIMEN — a loss inside tolerance of the band is ONE verdict class (info, on the schedule), never an
     adherence audit; a loss clearly under it (on THE 28-day pace and the 14-day rate both, #6503) still is.
  4. THE DERIVATION GUARD — every reader that compares a loss rate to a band edge reaches it through `pace.position`
     (or `pace.served`, the critics' door into it) — AST: the three named modules call it, and the critic's bare
     `loss < tgt` is gone.
"""

from __future__ import annotations

import ast
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "lambdas"))
sys.path.insert(0, str(REPO))

from health import nutrition_critics as nc  # noqa: E402
from training import (
    owner_redlines as rl,  # noqa: E402
    pace,  # noqa: E402
)
from training.training_charter import charter_value  # noqa: E402

SHARE = charter_value("weekly_checkin.pace.tolerance_band_share")


# ── 1. the rule ────────────────────────────────────────────────────────────────
def test_the_share_is_the_charters_and_is_a_labelled_heuristic():
    assert isinstance(SHARE, (int, float)) and 0 < SHARE < 1
    assert "heuristic" in str(charter_value("weekly_checkin.pace.tolerance_label"))
    assert pace.settings()["tolerance_band_share"] == SHARE


@pytest.mark.parametrize(
    "rate,se,expected",
    [
        (3.25, None, "in"),
        (3.5 + 0.5 * SHARE * 0.5, None, "in"),  # a hair over the ceiling, inside the share tolerance
        (3.5 + 2 * SHARE * 0.5, None, "above"),  # outside it
        (3.0 - 0.5 * SHARE * 0.5, None, "in"),
        (3.0 - 2 * SHARE * 0.5, None, "below"),
        (3.9, 0.5, "in"),  # the slope's own SE is larger than the share and keeps an uncertain rate in
        (4.1, 0.5, "above"),
        (2.4, 0.5, "below"),
    ],
)
def test_position_calls_a_rate_out_of_band_only_beyond_its_tolerance(rate, se, expected):
    got = pace.position(rate, 3.0, 3.5, se_lb_wk=se, share=SHARE)
    assert got["position"] == expected, got
    assert got["tolerance_lb_wk"] == round(max(se or 0.0, SHARE * 0.5), 3)
    assert got["tolerance_basis"] == (pace.BASIS_SE if (se or 0) >= SHARE * 0.5 else pace.BASIS_SHARE)


def test_the_exact_boundary_is_in_the_band():
    tol = SHARE * 0.5
    assert pace.position(3.5 + tol, 3.0, 3.5, share=SHARE)["position"] == "in"  # rate - tol == ceiling: touches it
    assert pace.position(3.0 - tol, 3.0, 3.5, share=SHARE)["position"] == "in"


def test_unknown_is_unknown_never_in():
    for args in ((None, 3.0, 3.5), (3.2, None, 3.5), (3.2, 3.0, None)):
        assert pace.position(*args, share=SHARE)["position"] is None


def test_the_share_moves_with_the_charter(monkeypatch):
    real = pace.settings
    monkeypatch.setattr(pace, "settings", lambda reader=None: {**real(), "tolerance_band_share": 0.0})
    assert pace.position(3.51, 3.0, 3.5)["position"] == "above"
    monkeypatch.setattr(pace, "settings", lambda reader=None: {**real(), "tolerance_band_share": 1.0})
    assert pace.position(3.9, 3.0, 3.5)["position"] == "in"


def test_excess_over_ceiling_is_measured_from_the_low_end_of_the_interval():
    assert pace.excess_over_ceiling(4.2, 3.5, 0.2) == 0.5
    assert pace.excess_over_ceiling(3.6, 3.5, 0.2) == 0.0
    assert pace.excess_over_ceiling(None, 3.5, 0.2) is None


# ── 3. #6471's specimen ────────────────────────────────────────────────────────
TARGET = rl.rate_target_lb_per_wk(300.0)["target_lb_wk"]
BAND = rl.rate_target_lb_per_wk(300.0)


def _inputs(**over):
    base = {
        "window_end": "2026-09-20",
        "intake_kcal_by_day": [1600] * 14,
        "protein_g_by_day": [205] * 14,
        "lifting_day_flags": [True, True, False, True, True, True, False] * 2,
        "weight_lb": 300.0,
        "weight_trend_lb_wk": -TARGET,
        "weighin_count": 12,
        "weighin_span_days": 13,
        "rate_provisional": False,
        "weekly_loss_rates_lb_wk": [TARGET, TARGET],
        "weeks_since_genesis": 6,
    }
    base.update(over)
    return base


def _pace_in(rate28, rate14=None, se=None):
    """#6503: the critic argues from THE pace (the check-in's 28-day read, `mcp.coach_pace.view`), never its 14-day rate."""
    from training import weekly_checkin as wc

    from mcp import coach_pace

    band = {"floor_lb_wk": BAND["low_lb_wk"], "ceiling_lb_wk": BAND["high_lb_wk"], "source": "test"}
    r14 = rate28 if rate14 is None else rate14
    inputs = {
        "pace28": {"rate_lb_wk": rate28, "rate_se_lb_wk": se, "provisional": False},
        "rate14": {"rate_lb_wk": r14, "rate_se_lb_wk": se, "provisional": False},
        "band": band,
    }
    return coach_pace.view(inputs, wc.settings(), "2026-09-20")


def _rate_flags(inputs):
    p = nc.build_deficit_advocate_packet(inputs)
    return p, [f for f in p["flags"] if f["metric"] == "pace_28d_lb_wk"]


def test_a_loss_within_tolerance_of_the_band_is_one_info_verdict_not_an_audit():
    width = BAND["high_lb_wk"] - BAND["low_lb_wk"]
    near = round(BAND["low_lb_wk"] - 0.5 * SHARE * width, 3)
    _p, flags = _rate_flags(_inputs(pace=_pace_in(near)))
    assert len(flags) == 1
    assert flags[0]["severity"] == "info" and flags[0]["to"] is None, flags[0]
    assert "adherence" not in flags[0]["reason"].lower()


def test_the_slopes_own_error_widens_the_tolerance():
    near = round(BAND["low_lb_wk"] - 0.35, 2)
    _p, flags = _rate_flags(_inputs(pace=_pace_in(near, se=0.4)))
    assert len(flags) == 1 and flags[0]["severity"] == "info"
    p, _ = _rate_flags(_inputs(pace=_pace_in(near, se=0.4)))
    assert p["numbers"]["pace_tolerance_lb_wk"] == 0.4


def test_a_loss_clearly_under_the_band_on_both_windows_is_still_the_adherence_audit():
    _p, flags = _rate_flags(_inputs(pace=_pace_in(1.5)))
    assert [f["to"] for f in flags] == ["adherence_audit"]


def test_under_the_band_on_the_28_days_only_is_no_audit():  # C1: an intake lever needs the 14-day rate on the same side
    _p, flags = _rate_flags(_inputs(pace=_pace_in(1.5, rate14=BAND["high_lb_wk"])))
    assert [f["severity"] for f in flags] == ["info"]


# ── 4. the derivation guard ────────────────────────────────────────────────────
READERS = ("lambdas/health/nutrition_critics.py", "lambdas/training/may_tracker.py", "lambdas/training/weekly_checkin.py")


def _calls_pace_position(path: pathlib.Path) -> bool:
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        # `served` is the critics' door into `position` (the served target to its cap, the charter band's width)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("position", "served"):
            if isinstance(node.func.value, ast.Name) and node.func.value.id in ("pace", "_pace"):
                return True
    return False


def test_every_reader_compares_through_the_one_pace_function():
    missing = [r for r in READERS if not _calls_pace_position(REPO / r)]
    assert not missing, f"these readers compare a loss rate to the band without training.pace.position: {missing}"


def test_the_critics_bare_loss_lt_target_is_gone():
    tree = ast.parse((REPO / READERS[0]).read_text())
    bare = [
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.Compare)
        and isinstance(n.left, ast.Name)
        and n.left.id == "loss"
        and any(isinstance(c, ast.Name) and c.id in ("tgt", "cap") for c in n.comparators)
    ]
    assert not bare, f"nutrition_critics compares the loss rate to the target with no tolerance at line(s) {bare} (#6471)"


# ── 5. the May tracker's triggers read the 28-day pace, not the 7-day week ─────────────
def test_the_tracker_triggers_on_the_28_day_pace_not_the_7_day_week():
    from training import may_tracker as mt

    floor = float(charter_value("governing_goal.rate_band_lb_per_wk.floor"))
    weight = float(charter_value("gated_movements.running.gate_lb")) + 60.0

    def week(monday, rate7, rate28, prior=None):
        sun = mt.shift(monday, 6)
        w = mt.weight_section(
            sun, {"rate_lb_wk": rate7, "counted": True, "status": "complete"}, {"rate_lb_wk": rate28, "provisional": False}, (sun, weight)
        )
        return mt.build_week(
            monday,
            weight=w,
            waist=mt.waist_section([], sun),
            steps=mt.steps_section([]),
            anchors=mt.anchors_section({}, sun),
            volume=mt.volume_section({"muscles": {}}),
            fitness=mt.fitness_section(None),
            prior=prior,
        )

    # a noisy 7-day week far under the floor, twice, while the 28-day pace sits in the band: no rate trigger
    prior = week("2026-10-05", floor - 1.0, floor + 0.2)
    row = week("2026-10-12", floor - 1.0, floor + 0.2, prior)
    assert row["weight"]["band_position_week"] == "below" and row["weight"]["pace_4wk"]["position"] == "in"
    assert "rate_below_floor" not in {t["id"] for t in row["triggers"]["fired"]}
    # the 28-day pace under the floor beyond its tolerance two weeks running: the trigger, which only NAMES its lever
    prior = week("2026-10-05", floor, floor - 0.6)
    row = week("2026-10-12", floor, floor - 0.6, prior)
    (t,) = [t for t in row["triggers"]["fired"] if t["id"] == "rate_below_floor"]
    assert "check-in" in t["asked_via"]
