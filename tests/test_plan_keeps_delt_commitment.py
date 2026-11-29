"""tests/test_plan_keeps_delt_commitment.py — the weekly plan never takes a side/rear-delt set the week commitment needs.

Live, 2026-11-30 upper-volume draft: the surplus step (ruling 9, shoulders over MAV) removed the face-pull slot, the week's
side+rear-delt sets fell under the charter band (`volume_priorities.sets_per_wk.side_rear_delts`, [14, 18]) and the commit
gate (`week_commitments.side_rear_delt_band`) refused the engine's own draft — every upper-volume day, so the chat repaired
it and asked him. Owner ruling 2026-11-29: "Keep the rear-delt slot" — shoulders may run a set over MAV, said.
Control: a slot outside the band list, or a week with sets to spare, may still give.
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

from training import live_volume  # noqa: E402


def _row(role, key, sets):
    return {"role": role, "slot": key, "key": key, "sets": sets, "kind": "accessory", "intensity": "accessory", "credit": {}}


WEEK = [
    _row("shoulders_arms", "lateral_raise_machine", 3),
    _row("shoulders_arms", "chest_supported_reverse_fly_dumbbell", 3),
    _row("upper_heavy", "db_lateral_raise", 2),
    _row("upper_heavy", "reverse_pec_deck", 3),
    _row("upper_volume", "face_pull", 3),
    _row("upper_volume", "cable_tricep_pushdown", 2),
]  # side+rear = 14, the band's floor


def test_a_band_member_at_the_floor_is_never_removed_or_trimmed():
    fp = next(r for r in WEEK if r["key"] == "face_pull")
    assert not live_volume._commitment_allows(fp, WEEK, fp["sets"])  # whole: 14 - 3 = 11 < 14
    assert not live_volume._commitment_allows(fp, WEEK, 1)  # one set: 13 < 14


def test_control_a_non_member_or_a_week_with_room_may_give():
    push = next(r for r in WEEK if r["key"] == "cable_tricep_pushdown")
    assert live_volume._commitment_allows(push, WEEK, push["sets"])
    roomy = WEEK + [_row("upper_volume", "band_pullaparts", 3)]  # 17
    fp = next(r for r in roomy if r["key"] == "face_pull")
    assert live_volume._commitment_allows(fp, roomy, 3)  # 17 - 3 = 14, still inside the band
