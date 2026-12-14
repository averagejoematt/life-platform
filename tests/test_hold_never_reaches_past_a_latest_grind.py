"""tests/test_hold_never_reaches_past_a_latest_grind.py — #6369: the load hold starts from a lighter latest grind, not the cycle's best.

Live, 2026-11-29: Shoulder Press (Dumbbell) was prescribed 95 lb x 3. The record: 11-15 85 x 8 @ 8, 95 x 8 @ 8.5, 95 x 6 @ 9.5;
11-22 (the latest) 90 x 8 @ 9, 90 x 8 @ 9, 90 x 8 @ 10. The #4408 hold (`load_ramp.achieved_hold`, also the #5428 achieved
floor) took the best RPE-adjusted load in its window — 95, from 11-15 — over a later session he stepped down for and still
ground out. Now, when the latest session moved a lower top load and its last working set was at RPE >= 9.5, the hold is that
session's own (`_latest_grind`), and the rationale says why.

Controls: the latest session lighter but comfortable (last set RPE 8) — the best still holds; the latest session the heaviest —
nothing changes. Fixtures are synthetic: loads from the incident, a fixed placeholder bodyweight.
"""

from __future__ import annotations

import os
import pathlib
import sys

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")

REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "lambdas")):
    if p not in sys.path:
        sys.path.insert(0, p)

from training import load_ramp  # noqa: E402
from training.routine_generator import floor_rule_label  # noqa: E402

LB = 0.45359237
TID = "878CD1D0"
BW = 200.0  # a placeholder bodyweight: every session in one band
SLOT = {"min_reps": 6, "target_reps": 8, "rpe_ceiling": 9}


def _s(w: float, r: int, rpe: float | None) -> dict:
    return {"weight_kg": w * LB, "reps": r, "rpe": rpe}


def _index(latest_last_rpe: float = 10, latest_load: float = 90) -> dict:
    return {
        TID: [
            {"date": "2026-11-15", "sets": [_s(85, 8, 8), _s(95, 8, 8.5), _s(95, 6, 9.5)], "top_weight_kg": 95 * LB},
            {
                "date": "2026-11-22",
                "sets": [_s(latest_load, 8, 9), _s(latest_load, 8, 9), _s(latest_load, 8, latest_last_rpe)],
                "top_weight_kg": latest_load * LB,
            },
        ]
    }


WEIGHTS = {"2026-11-15": BW, "2026-11-22": BW, "2026-11-29": BW}


def _hold(index: dict) -> dict:
    return load_ramp.achieved_hold(TID, index, WEIGHTS, BW, slot=SLOT, as_of="2026-11-29", since="2026-11-01")


def test_a_lighter_latest_grind_is_the_hold_not_the_cycles_best():
    h = _hold(_index())
    assert h["date"] == "2026-11-22" and round(h["weight_kg"] / LB) == 90, h
    assert h["held_kg"] <= 90 * LB + 1e-6  # never above the load he moved last
    assert h["stepped_down_from"]["date"] == "2026-11-15" and round(h["stepped_down_from"]["weight_kg"] / LB) == 95
    label = floor_rule_label({"ramp": {"hold": {"applies": True, "achieved": h}}, "basis": {}})
    assert "lighter than 2026-11-15" in label and "RPE 10" in label, label


def test_the_achieved_floor_reads_the_same_rule():
    """The #5428 14-day floor calls `achieved_hold` with `any_band`: it must not re-raise the load to 95."""
    h = load_ramp.achieved_hold(TID, _index(), WEIGHTS, BW, slot=SLOT, as_of="2026-11-29", since="2026-11-15", any_band=True)
    assert h["date"] == "2026-11-22" and h["held_kg"] <= 90 * LB + 1e-6, h


def test_control_a_lighter_but_comfortable_latest_session_keeps_the_best():
    h = _hold(_index(latest_last_rpe=8))
    assert h["date"] == "2026-11-15" and "stepped_down_from" not in h, h


def test_control_a_heavier_latest_session_is_unchanged():
    h = _hold(_index(latest_last_rpe=10, latest_load=100))
    assert "stepped_down_from" not in h, h


def test_control_without_the_rule_the_incident_holds_95():
    """Must-fail control: `_latest_grind` as the identity — the 11-29 prescription comes back."""
    real = load_ramp._latest_grind
    try:
        load_ramp._latest_grind = lambda best, by_date: best
        h = _hold(_index())
    finally:
        load_ramp._latest_grind = real
    assert h["date"] == "2026-11-15" and round(h["weight_kg"] / LB) == 95, h
