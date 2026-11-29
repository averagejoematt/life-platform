"""tests/test_critic_set_cap_contract.py — a critic's set cap reaches the routine, and "applied" means something moved.

Live, the 2026-11-30 upper-volume pre-draft (and the 2026-11-08 reverse fly): the joints critic capped a first-exposure
Chest Fly (Dumbbell) — 1 warm-up + 3 working sets — at 2 working sets, but sent `to = warmups + cap` (3, a TOTAL). The
apply step counts WORKING sets (#5428), so it read 3, cut nothing, and reported the change applied; the chat then told him
the review "capped it at 2 sets" while the routine still had 3. The critic now sends working sets, and the apply step
reports a set_count that moved nothing as not applied. Controls: a cap already met is "not applied" with its reason.
"""

from __future__ import annotations

import os
import pathlib
import sys
from types import SimpleNamespace

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "lambdas")):
    if p not in sys.path:
        sys.path.insert(0, p)

from coach import critics, critics_apply, critics_fatigue  # noqa: E402
from training.routine_ir import ExerciseBlock, Set  # noqa: E402
from training.warmup_sets import working_set_count  # noqa: E402

STALE = {"exposure": 1, "gap_days": None, "gap_class": "long"}


def _fly(working: int) -> SimpleNamespace:
    sets = [Set(type="warmup", reps=8, weight_kg=11.3)] + [
        Set(type="normal", rep_range_start=8, rep_range_end=15, weight_kg=11.3)
    ] * working
    return SimpleNamespace(exercises=[ExerciseBlock(movement_key="chest_fly_dumbbell", sets=list(sets))])


def _flag(working: int) -> dict:
    ex = {"label": "Chest Fly (Dumbbell)", "idx": 0, "top_weight_lbs": 25.0, "n_working_sets": working, "n_sets": working + 1}
    return critics._novel_again_flag(ex, "chest_fly_dumbbell", None, STALE)


def test_the_critics_cap_is_in_working_sets_and_reaches_the_routine():
    cap = critics_fatigue.stale_cap(STALE)
    flag = _flag(3)
    assert flag["severity"] == "change" and float(flag["to"]) == cap, flag  # was warmups + cap
    ir = _fly(3)
    applied, why = critics_apply._apply_one(ir, critics_apply.CHANGE_FIELD_RE.match(flag["field"]), flag["to"])
    assert applied and why is None
    assert working_set_count(ir.exercises[0].sets) == cap and ir.exercises[0].sets[0].type == "warmup"  # the W row stays


def test_control_a_set_count_that_moves_nothing_is_not_reported_applied():
    ir = _fly(2)
    applied, why = critics_apply._apply_one(ir, critics_apply.CHANGE_FIELD_RE.match("exercises[0].set_count"), 2)
    assert not applied and "nothing to cut" in why
    assert working_set_count(ir.exercises[0].sets) == 2
