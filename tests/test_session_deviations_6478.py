"""tests/test_session_deviations_6478.py — what he did off script, asked about once, never the next prescription (#6478).

Owner ruling 1 (2026-11-30, on #6014), the coaching half: when he goes off script the debrief asks why and explains the
science, and the deviation never becomes the established pattern. `training.session_deviations.read` is the
deterministic read under that; `mcp.coach_packet_deviations` carries it on the coach-session packet.

Fixtures are SYNTHETIC (public repo): invented template ids and loads chosen in whole pounds, shaped like two real
session classes and nothing more —
  * a top-set RAMP: three prescribed working sets at one load and a rep range, performed as one set at the load and two
    climbing above it, the last under the rep floor at a high RPE;
  * an ADDED-VOLUME day: extra sets on a prescribed lift, an exercise the routine did not name, and the cardio block
    run well past its prescribed minutes.
A control session performed as prescribed yields no deviation. Each test names the mutation that reds it.
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

from training import session_deviations as sd  # noqa: E402
from training.routine_ir import ExerciseBlock, RoutineSpec, Set  # noqa: E402

LB = 0.45359237
SQUAT, ROW, PULLDOWN, FACE, FLY, BIKE, WALK = "SQ000001", "RW000002", "PD000003", "FP000004", "FL000005", "BK000006", "WK000007"
TMAP = {"squat": SQUAT, "cable_row": ROW, "lat_pulldown": PULLDOWN, "face_pull": FACE, "bike": BIKE}

CHARTER = {
    "progression.gain_rule": {"consecutive_same_type_exposures": 2},
    "effort_ceilings.overage_tolerance_rpe": 1,
    "split.session_minutes": {"lifting_ceiling": 75},
    "split.frequency": {"each_major_muscle_per_wk": 2},
}


def _cg(dotted, default=None):
    return CHARTER.get(dotted, default)


def _lift(key: str, lb: float, n: int, lo: int, hi: int) -> ExerciseBlock:
    return ExerciseBlock(movement_key=key, sets=[Set(weight_kg=lb * LB, rep_range_start=lo, rep_range_end=hi) for _ in range(n)])


def _cardio(key: str, minutes: int) -> ExerciseBlock:
    return ExerciseBlock(movement_key=key, sets=[Set(duration_seconds=minutes * 60)])


def _ir(*blocks: ExerciseBlock) -> RoutineSpec:
    return RoutineSpec(routine_id="r-synthetic", target_date="2026-01-05", archetype="lower", exercises=list(blocks))


def _sets(*rows: tuple[float, int, float | None]) -> list[dict]:
    return [{"type": "normal", "weight_kg": lb * LB, "reps": reps, "rpe": rpe, "duration_sec": None} for lb, reps, rpe in rows]


def _timed(minutes: int) -> list[dict]:
    return [{"type": "normal", "weight_kg": None, "reps": None, "rpe": None, "duration_sec": minutes * 60}]


def _workout(*exercises: tuple[str, str, list[dict]]) -> dict:
    return {"date": "2026-01-05", "exercises": [{"template_id": t, "name": n, "sets": s} for t, n, s in exercises]}


def _mv(key: str, presc: int, done: int, kind: str = "lifting", **intensity) -> dict:
    return {
        "movement_key": key,
        "programmed_working_sets": presc,
        "performed_working_sets": done,
        "kind": kind,
        "intensity": {"sets_over_ceiling": 0, **intensity},
    }


def _adh(movements: list[dict], missing=(), extra=()) -> dict:
    return {"status": "matched", "movements": movements, "missing": list(missing), "extra": list(extra)}


# ── the two session shapes the ruling names, and the control ─────────────────────────────────────────────
def _ramp_session():
    ir = _ir(_lift("squat", 200, 3, 4, 6), _lift("cable_row", 120, 3, 8, 10))
    done = _workout(
        ("SQ000001", "Squat (Barbell)", _sets((200, 6, 8), (215, 5, 8.5), (225, 3, 9.5))),
        ("RW000002", "Seated Cable Row", _sets((120, 10, 8), (120, 9, 8), (120, 8, 8.5))),
    )
    return ir, done, _adh([_mv("squat", 3, 3), _mv("cable_row", 3, 3)])


def _added_volume_session():
    ir = _ir(_lift("lat_pulldown", 140, 3, 8, 10), _lift("face_pull", 40, 2, 12, 15), _cardio("bike", 20))
    done = _workout(
        ("PD000003", "Lat Pulldown (Cable)", _sets(*[(140, 10, 8)] * 5)),
        ("FP000004", "Face Pull", _sets((40, 15, 8), (40, 14, 8.5))),
        ("FL000005", "Cable Fly", _sets((30, 12, 9), (30, 12, 9), (30, 11, 9.5))),
        ("BK000006", "Cycling", _timed(45)),
    )
    adh = _adh([_mv("lat_pulldown", 3, 5), _mv("face_pull", 2, 2), _mv("bike", 1, 1, kind="cardio")], extra=[FLY])
    return ir, done, adh


def test_a_top_set_ramp_is_named_with_the_rep_floor_and_a_question():
    """Mutation: drop the ramp branch, read the top set as the first set, or lose the rep-floor flag."""
    ir, done, adh = _ramp_session()
    out = sd.read(ir, done, adh, TMAP, charter_get=_cg)
    assert [d["kind"] for d in out["deviations"]] == [sd.RAMP]
    item = out["deviations"][0]
    assert item["movement"] == "Squat (Barbell)"
    assert item["said"] == "Squat (Barbell) climbed to 225 lb × 3 at RPE 9.5 against 200 lb × 4–6, under the rep floor"
    assert item["below_rep_floor"] is True and item["why_source"] == "progression.gain_rule"
    assert "deficit" in item["why"] and "2 same-type sessions" in item["why"] and "Reps under the floor" in item["why"]
    assert out["question"] == item["said"] + " — what was going on?"
    assert out["not_shown"] == 0


def test_an_added_volume_day_names_the_cardio_the_sets_and_the_added_exercise_in_priority_order():
    """Mutation: skip the stored set counts, count an extra cardio block as an added lift, or drop the cardio dose check."""
    ir, done, adh = _added_volume_session()
    out = sd.read(ir, done, adh, TMAP, charter_get=_cg)
    assert [d["kind"] for d in out["deviations"]] == [sd.CARDIO, sd.SETS, sd.EXTRA]
    said = [d["said"] for d in out["deviations"]]
    assert said == [
        "Cardio ran 45 min against 20 prescribed",
        "Lat Pulldown (Cable) got 5 working sets against 3 prescribed",
        "Cable Fly was added: 3 working sets not in the routine",
    ]
    assert "interference" in out["deviations"][0]["why"]
    assert "75-minute session ceiling" in out["deviations"][1]["why"]


def test_control_an_as_prescribed_session_yields_no_deviation():
    """Mutation: flag a set at the prescribed load (an lb/kg rounding), or a set within the charter's RPE tolerance."""
    ir = _ir(_lift("squat", 200, 3, 4, 6), _cardio("bike", 20))
    done = _workout(
        ("SQ000001", "Squat (Barbell)", _sets((200.5, 6, 8), (200, 5, 9.5), (200, 5, 9))),
        ("BK000006", "Cycling", _timed(22)),
    )
    adh = _adh([_mv("squat", 3, 3, sets_within_tolerance=1), _mv("bike", 1, 1, kind="cardio")])
    out = sd.read(ir, done, adh, TMAP, charter_get=_cg)
    assert out == {"deviations": [], "not_shown": 0, "question": None, "rule": sd.RULE}


def test_a_session_loaded_heavier_from_the_first_set_is_load_above_not_a_ramp():
    """Mutation: call every heavier top set a ramp."""
    ir = _ir(_lift("squat", 200, 3, 4, 6))
    done = _workout(("SQ000001", "Squat (Barbell)", _sets((215, 6, 8), (215, 5, 8.5), (215, 5, 9))))
    out = sd.read(ir, done, _adh([_mv("squat", 3, 3)]), TMAP, charter_get=_cg)
    assert [d["kind"] for d in out["deviations"]] == [sd.LOAD]
    assert out["deviations"][0]["said"] == "Squat (Barbell) worked at 215 lb × 6 at RPE 8 against 200 lb × 4–6"
    assert out["deviations"][0]["below_rep_floor"] is False


def test_effort_past_the_ceiling_plus_tolerance_and_a_skipped_slot_are_named_and_a_swap_is_not():
    """Mutation: name a set within tolerance, read a same-purpose swap as a skipped slot, or drop `missing`."""
    ir = _ir(_lift("cable_row", 120, 3, 8, 10), _lift("face_pull", 40, 2, 12, 15), _lift("lat_pulldown", 140, 3, 8, 10))
    done = _workout(
        ("RW000002", "Seated Cable Row", _sets((120, 10, 10), (120, 8, 10), (120, 8, 9))),
        ("ZZ000009", "Single Arm Pulldown", _sets((70, 10, 8), (70, 10, 8), (70, 9, 8))),
    )
    adh = _adh(
        [
            _mv("cable_row", 3, 3, sets_over_ceiling=2, max_rpe=10, ceiling_rpe=8, max_overage=2.0),
            _mv("face_pull", 2, 0),
            {**_mv("lat_pulldown", 3, 3), "substituted_by": {"template_id": "ZZ000009"}},
        ],
        missing=["face_pull"],
    )
    out = sd.read(ir, done, adh, TMAP, titles={"face_pull": "Face Pull"}, charter_get=_cg)
    assert [(d["kind"], d["movement"]) for d in out["deviations"]] == [(sd.EFFORT, "Seated Cable Row"), (sd.SKIPPED, "Face Pull")]
    assert out["deviations"][0]["said"] == "Seated Cable Row went to RPE 10 against a ceiling of 8"
    assert "ceiling plus 1 RPE" in out["deviations"][0]["why"]


def test_at_most_three_items_the_rest_counted():
    """Mutation: return every deviation (a lecture), or drop the count of the ones held back."""
    ir, done, adh = _added_volume_session()
    ir.exercises.insert(0, _lift("squat", 200, 3, 4, 6))
    done["exercises"].insert(0, {"template_id": SQUAT, "name": "Squat (Barbell)", "sets": _sets((200, 6, 8), (225, 3, 9.5))})
    adh["movements"].insert(0, _mv("squat", 3, 2))
    out = sd.read(ir, done, adh, TMAP, charter_get=_cg)
    assert len(out["deviations"]) == sd.MAX_ITEMS == 3
    assert [d["kind"] for d in out["deviations"]] == [sd.RAMP, sd.CARDIO, sd.SETS]
    assert out["not_shown"] == 1


def test_an_unprogrammed_walk_on_a_day_with_no_cardio_prescribed_is_not_a_deviation():
    """Mutation: flag any timed block the routine did not name (the walk is the charter's steps floor)."""
    ir = _ir(_lift("squat", 200, 3, 4, 6))
    done = _workout(("SQ000001", "Squat (Barbell)", _sets(*[(200, 5, 8)] * 3)), ("WK000007", "Treadmill", _timed(50)))
    out = sd.read(ir, done, _adh([_mv("squat", 3, 3)], extra=[WALK]), TMAP, charter_get=_cg)
    assert out["deviations"] == []


def test_a_writer_side_key_drift_hides_a_deviation_and_never_invents_one():
    """The #2847 seam disposition (ledgers/pair_seam_residue.py): the ramp session with the writer's `template_id` or
    `weight_kg` renamed yields NO item, never a fabricated skip or load. Mutation: derive skipped slots from unmatched
    sets instead of the stored `missing`, or default a missing load to 0."""
    ir, done, adh = _ramp_session()
    renamed_tid = {
        **done,
        "exercises": [{**{k: v for k, v in e.items() if k != "template_id"}, "tid": e["template_id"]} for e in done["exercises"]],
    }
    renamed_load = {
        **done,
        "exercises": [
            {**e, "sets": [{**{k: v for k, v in st.items() if k != "weight_kg"}, "w": st["weight_kg"]} for st in e["sets"]]}
            for e in done["exercises"]
        ],
    }
    for drifted in (renamed_tid, renamed_load):
        assert sd.read(ir, drifted, adh, TMAP, charter_get=_cg)["deviations"] == []


def test_the_rule_says_a_deviation_is_never_the_next_prescription():
    """Mutation: soften the rule the skills quote (owner ruling 1, 2026-11-30)."""
    assert "never the next prescription" in sd.RULE and "#6468" in sd.RULE


# ── the packet field: which session, and its read states ───────────────────────────────────────────────
@pytest.fixture
def packet_seams(monkeypatch):
    from training import routine_repo

    from mcp import coach_packet_deviations as cpd, tools_strength

    state: dict = {"rows": [], "ir": None}
    monkeypatch.setattr(tools_strength, "_read_hevy_all_phases", lambda s, e: ([r for r in state["rows"] if s <= r["date"] <= e], ["x"]))
    monkeypatch.setattr(routine_repo, "get_current", lambda rid: state["ir"] if rid == "r-synthetic" else None)
    monkeypatch.setattr(cpd, "_template_maps", lambda ir: (dict(TMAP), {}, {}))
    monkeypatch.setattr(sd, "_charter_value", _cg)
    return state


def _row(day: str, wid: str, start: str, workout: dict, adherence: dict | None) -> dict:
    row = {**workout, "sk": f"DATE#{day}#WORKOUT#{wid}", "date": day, "start_time": start, "title": "Lower"}
    if adherence is not None:
        row["adherence"] = {**adherence, "matched_routine_id": "r-synthetic"}
    return row


def test_packet_reads_the_matched_workout_of_the_newest_session_day(packet_seams):
    """Mutation: read the newest ROW (an ad hoc stretch logged after the lift), or an older day."""
    from mcp import coach_packet_deviations as cpd

    ir, done, adh = _ramp_session()
    packet_seams["ir"] = ir
    stretch = _workout(("ST000010", "Stretching", _timed(10)))
    packet_seams["rows"] = [
        _row("2026-01-02", "w0", "2026-01-02T14:00:00Z", _workout(), _adh([])),
        _row("2026-01-05", "w1", "2026-01-05T14:00:00Z", done, adh),
        _row("2026-01-05", "w2", "2026-01-05T16:00:00Z", stretch, {"status": "ad_hoc"}),
    ]
    value, status = cpd.deviations_last_session("2026-01-06")
    assert status["state"] == "measured"
    assert value["session"] == {"date": "2026-01-05", "weekday": "Mon", "title": "Lower", "routine_id": "r-synthetic"}
    assert [d["kind"] for d in value["deviations"]] == [sd.RAMP]
    assert "log_decision" in value["how_to_use"] and "NO note" in value["how_to_use"]


def test_packet_is_absent_with_a_reason_when_the_last_day_has_no_routine_or_no_session(packet_seams):
    """Mutation: fall back to an older matched session, or report an unmatched day as 'no deviations'."""
    from mcp import coach_packet_deviations as cpd

    value, status = cpd.deviations_last_session("2026-01-06")
    assert value is None and status["state"] == "absent" and "no Hevy session" in status["detail"]
    ir, done, adh = _ramp_session()
    packet_seams["ir"] = ir
    packet_seams["rows"] = [
        _row("2026-01-03", "w0", "2026-01-03T14:00:00Z", done, adh),
        _row("2026-01-05", "w1", "2026-01-05T14:00:00Z", done, {"status": "ad_hoc"}),
    ]
    value, status = cpd.deviations_last_session("2026-01-06")
    assert value is None and status["state"] == "absent" and "2026-01-05" in status["detail"] and "ad_hoc" in status["detail"]
