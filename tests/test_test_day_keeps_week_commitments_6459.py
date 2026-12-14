"""tests/test_test_day_keeps_week_commitments_6459.py — a fitness-battery test day never trims the week's protected slots (#6459).

THE EVIDENCE (2026-12-13T04:58Z, the on-demand pre-draft for 2026-12-14; counts only). The shoulders+arms session that opens
program week 12 closes block 2, so it is the battery's test day (`fitness_tests.place_battery`). The generator had held the week:
the live session fit stamped the lateral raise, the reverse fly and the farmer's carry `live_protected` (the week's only carries
member, and both side/rear-delt band members). The battery then cut the session to the charter's minimum shape — ANCHORS ONLY —
and dropped all three. The commit gate refused the engine's own draft: WEEK_COMMITMENT, `BLOCK carries` and
`BLOCK side_rear_delt_band` (`committable_unchanged: false`). Reproduced read-only on the live inputs before the fix (the week
fails on exactly those two rows) and passes after it.

What is asserted, on a SYNTHETIC week (no reading of the owner's data), through the gate's own record (`commit_refusal`):
  * the setting: the engine's held, stamped shoulders+arms draft passes its own gate;
  * failing first: turned into the test day, it is refused (carries + side/rear-delt band) — this is what the 12-14 draft did;
    fixed: the test day keeps every stamped slot at its stamp, and the gate takes it unchanged;
  * the shape: the tests stay in the charter's order, the anchors keep the minimum shape, a protected slot is cut only to its
    stamp (with its reason line) and never counts against the anchor cap; what was kept is recorded;
  * control: a draft with no stamp (shadow, a chat-authored routine) keeps the anchors-only shape it always had.
"""

from __future__ import annotations

import copy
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

from training import (  # noqa: E402
    fitness_tests as ft,
    live_commitments as lc,
    program_structure as ps,
    selection_engine as se,
    variant_rotation as vr,
    week_commitments as wc,
    week_floors,
)
from training.routine_generator import _load_json  # noqa: E402
from training.routine_ir import ExerciseBlock, RoutineSpec, Set  # noqa: E402
from training.warmup_sets import working_set_count  # noqa: E402

CAT = _load_json("movement_catalog.json")["movements"]
DAY = "2026-03-16"  # a synthetic program day: block 2, week 12 — the week that closes the block (every_weeks 6)
POS = {"week": 12, "block": 2}
ROLE = "shoulders_arms"
CARRY = "farmers_walk"


def _rotation() -> dict:
    return vr.for_session({**POS, "session_role": ROLE, "date": DAY}, CAT, read=False)


def _rx() -> dict:
    return ps.session_prescription_for_role(ROLE, catalog_movements=CAT, accessory_variants=_rotation()["variants"])


def _ctx() -> dict:
    lib = se.load_library_failsoft() or week_floors.library() or {}
    # session 1 of the program week: nothing committed yet — the gate reads this draft for its role and the plan for the rest
    return {"target_date": DAY, "catalog": CAT, "lib": lib, "idx": se.key_index(lib, CAT), "overlay": None, "week_routines": ([], None)}


def _engine_draft(stamps: bool = True, extra_sets: int = 0) -> RoutineSpec:
    """The engine's shoulders+arms draft as the generator leaves it: held (`lc.hold`) and stamped; every block carries the
    generator's own rationale tag (`kind:pattern:intensity`), a warm-up and 3 working sets on each anchor. `extra_sets`: one more working set
    on every accessory than the plan (so a protected slot's cut to its stamp is visible)."""
    rx = _rx()
    out = copy.deepcopy(rx)
    lc.hold(out, rx, _rotation(), _ctx())
    exercises = []
    for e in out["exposures"]:
        if not e.get("movement_key"):
            continue
        n = 3 if e.get("kind") == "anchor" else len(e["sets"]) + extra_sets  # an anchor's top set + back-offs, over the minimum
        warm = [Set(type="warmup", weight_kg=10.0, reps=8)] if e.get("kind") == "anchor" else []
        exercises.append(
            ExerciseBlock(
                movement_key=e["movement_key"],
                sets=warm + [Set(weight_kg=20.0, reps=10, rep_range_start=8, rep_range_end=12) for _ in range(n)],
                notes="RPE 8–9",
                rationale_tag=f"{e['kind']}:{e.get('pattern') or e['movement_key']}:{e['intensity']}",
            )
        )
    snap = {"rotation": _rotation(), "calendar": {**POS, "session_role": ROLE}}
    if stamps:
        snap["session_prescription"] = {"exposures": out["exposures"]}
    return RoutineSpec(
        routine_id="synthetic-test-day",
        target_date=DAY,
        archetype="upper",
        variant="ideal",
        source_action="cron_generated",
        version=1,
        title="SHOULDERS+ARMS — W12",
        exercises=exercises,
        inputs_snapshot=snap,
    )


def _test_day(ir: RoutineSpec) -> RoutineSpec:
    """The generator's hook on the closing week's test-day role, no battery on file (the 12-14 state: `due`)."""
    entry = {"session_role": ROLE, "week": POS["week"], "week_basis": {"week_opened_on": DAY, "floor_days": 7}}
    assert ft.is_test_day(entry)
    [out] = ft.place_battery([ir], entry, [], [], CAT)
    assert out.title.startswith(ft.BATTERY_TITLE)
    return out


def _refusal(ir: RoutineSpec) -> dict | None:
    return wc.commit_refusal(ir, lambda msg, **kw: {"error": msg, **kw}, lister=lambda a, b: [])


def _stamps(ir: RoutineSpec) -> dict[str, int]:
    return {
        str(e["movement_key"]): int(e[lc.PROTECT]) for e in ir.inputs_snapshot["session_prescription"]["exposures"] if e.get(lc.PROTECT)
    }


def _sets(ir: RoutineSpec) -> dict[str, int]:
    return {b.movement_key: working_set_count(b.sets) for b in ir.exercises if not str(b.rationale_tag).startswith("fitness_test:")}


def test_the_setting_the_engines_held_draft_passes_its_own_gate_and_stamps_the_carry_and_the_band():
    ir = _engine_draft()
    stamps = _stamps(ir)
    assert CARRY in stamps, stamps
    assert any(wc.band_row([{"key": k, "sets": 1}], CAT)["member_sets"][0] for k in stamps), stamps
    assert _refusal(ir) is None


def test_failing_first_then_fixed_the_test_day_keeps_the_weeks_protected_slots_and_commits_unchanged():
    """12-14 reproduced: before #6459's fix the test day's anchors-only cut dropped the carry and the band members, and the gate
    refused with WEEK_COMMITMENT (carries, side_rear_delt_band). After it the gate takes the battery session unchanged."""
    ir = _test_day(_engine_draft())
    hit = _refusal(ir)
    assert hit is None, (hit or {}).get("error")
    kept = _sets(ir)
    for key, n in _stamps(ir).items():
        assert kept.get(key) == n, (key, n, kept)
    assert ir.inputs_snapshot["fitness_battery"]["kept_for_week_commitments"]
    assert any(line.startswith("fitness battery (#6459): kept") for line in ir.rationale)


def test_the_tests_keep_the_charters_order_and_the_anchors_keep_the_minimum_shape():
    ir = _test_day(_engine_draft())
    per, most = ft.minimum_shape()
    tags = [str(b.rationale_tag) for b in ir.exercises]
    order = [s for s in ft.protocol()["order"] if s != "minimum_session"]
    assert [t.split(":", 1)[1] for t in tags if t.startswith("fitness_test:")] == [
        s for s in order if str(ft.tests_spec(ft.protocol())[s]["catalog_key"]) in CAT
    ]
    anchors = [b for b in ir.exercises if str(b.rationale_tag).startswith("anchor:")]
    assert 1 <= len(anchors) <= most and all(working_set_count(b.sets) == per for b in anchors)
    assert all(any(s.type == "warmup" for s in b.sets) for b in anchors)  # the warm-ups stay
    # the lift block sits where the charter's order puts `minimum_session`: after the tests before it, ahead of the rest
    first_lift = next(i for i, t in enumerate(tags) if not t.startswith("fitness_test:"))
    last_lift = max(i for i, t in enumerate(tags) if not t.startswith("fitness_test:"))
    assert all(not t.startswith("fitness_test:") for t in tags[first_lift : last_lift + 1])


def test_a_protected_slot_is_cut_only_to_its_stamp_with_its_reason_line_and_outside_the_anchor_cap(monkeypatch):
    ir = _test_day(_engine_draft(extra_sets=1))
    stamps = _stamps(ir)
    for b in ir.exercises:
        if b.movement_key in stamps and not str(b.rationale_tag).startswith("anchor:"):
            assert working_set_count(b.sets) == stamps[b.movement_key]
            assert f"{stamps[b.movement_key]} sets today: {ft.PROTECTED_CUT_REASON}." in b.notes.split("\n")
    assert _refusal(ir) is None
    # an anchor cap of one: the protected slots are still kept (the cap counts anchors only)
    monkeypatch.setattr(ft, "minimum_shape", lambda: (2, 1))
    ir = _test_day(_engine_draft())
    assert sum(str(b.rationale_tag).startswith("anchor:") for b in ir.exercises) == 1
    assert set(_stamps(ir)) <= set(_sets(ir))


def test_control_a_draft_with_no_stamp_keeps_the_anchors_only_shape():
    """Shadow or a chat-authored routine carries no `live_protected` stamp: the test day is the charter's minimum session,
    byte-for-byte the shape it was (the commit gate then names the week, as before)."""
    ir = _test_day(_engine_draft(stamps=False))
    lifts = [b for b in ir.exercises if not str(b.rationale_tag).startswith("fitness_test:")]
    assert lifts and all(str(b.rationale_tag).startswith("anchor:") for b in lifts)
    assert ir.inputs_snapshot["fitness_battery"]["kept_for_week_commitments"] == []
    assert not any(line.startswith("fitness battery (#6459)") for line in ir.rationale)
