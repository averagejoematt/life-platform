"""#6477 (owner ruling 5, 2026-11-30) + #6470 — cardio effort evidence, the ride-scoped HR join, the baseline test.

Owner ruling 5 (recorded on epic #6014): heart rate over the block plus the machine settings he writes count as effort
evidence; a note RPE is optional and overrides; a fixed-workload 20-min treadmill test every 2–3 weeks builds the
baseline. It supersedes the 2026-11-11 ruling "heart rate is not effort evidence until a baseline exists".

Every heart-rate value below is SYNTHETIC (round numbers chosen for the arithmetic), never one of his readings.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from health import adherence_calc, adherence_effort
from health.adherence_calc import calculate_adherence
from training import cardio_baseline, cardio_effort, cardio_hr, cardio_menu, cardio_note, cardio_progression
from training.routine_ir import ExerciseBlock, RoutineSpec, Set

FIXTURE = Path(__file__).parent / "fixtures" / "prescription_reconciliation_5796" / "swap_days_2026_10_29_to_11_10.json"
REAL_DAYS = json.loads(FIXTURE.read_text())["days"]
ANCHOR = 100.0  # synthetic


def _ref(anchor: float = ANCHOR, source: str = "heuristic_recent_easy") -> dict:
    return {"anchor_hr": anchor, "source": source, "label": cardio_effort.HEURISTIC}


def _floor(kind: str) -> float:
    return cardio_effort.hr_floor(kind, _ref())


# ── #6470: his structured rides read as the hard kinds they are (one parser) ───────────────────────────────────────────
INTERVAL_NOTE = "Level 10 for 5 mins, level 12 for 5 mins, level 14 for 5 mins, repeat 3"
RAMP_NOTE = "Up every minute to level 20 from 10 and then down"
PYRAMID_NOTE = "level 10 for 5, level 12 for 5, level 14 for 5, level 12 for 5, level 10 for 5"


def test_6470_structured_rides_classify_as_hard():
    """Failing-first on main: all three read `flat` / `easy`."""
    assert cardio_note.shape_of(INTERVAL_NOTE) == "intervals"
    assert cardio_menu.kind_of_performed("cycling", INTERVAL_NOTE) == "intervals"
    assert cardio_note.shape_of(RAMP_NOTE) == "hill"
    assert cardio_menu.kind_of_performed("cycling", RAMP_NOTE) == "hills"
    assert cardio_note.shape_of(PYRAMID_NOTE) == "hill"
    # the same parser structured_level reads (#6398/#6391): its shape says intervals / ramp
    assert cardio_progression.structured_level(INTERVAL_NOTE)["shape"]["form"] == "intervals"
    assert cardio_progression.structured_level(RAMP_NOTE)["shape"]["form"] == "ramp"


def test_6470_controls_stay_flat():
    for note in (
        "mostly level 12 with some 15",  # steady with surges
        "Level 11 flat",
        "level 9 for 20 and then level 6 for 10",  # two levels, one dominant
        "Last ride level 11; L9-10 is easy. Not the treadmill: the week is over the ramp.",  # prose: the word 'ramp', no climb
    ):
        assert cardio_note.shape_of(note) == "flat", note
        assert cardio_menu.kind_of_performed("cycling", note) == "easy", note


# ── the ride-scoped join: why it matched 1 ride in 11, and the fix ─────────────────────────────────────────────────────
def _whoop(start: str, end: str, hr: float = 120.0, sport: str = "cycling", wid: str = "w1") -> dict:
    return {"workout_id": wid, "sport_name": sport, "start_time": start, "end_time": end, "average_heart_rate": hr}


EVENING = {  # a Pacific-evening session: the Hevy row is 11-10, the WHOOP ride sits under its UTC date 11-11
    "date": "2026-11-10",
    "session_start": "2026-11-11T00:00:00Z",
    "session_end": "2026-11-11T02:00:00Z",
    "duration_sec": 2400,
    "block_start": "2026-11-11T01:10:00Z",
    "block_end": "2026-11-11T01:50:00Z",
    "modality": "cycling",
    "sibling_block_seconds": [600],
}


def test_the_evening_session_finds_its_ride_in_the_next_utc_partition():
    idx = {"2026-11-11": [_whoop("2026-11-11T01:08:00Z", "2026-11-11T01:48:00Z")]}
    # the defect: the Hevy row's own (Pacific) date partition only
    old = cardio_progression.join_whoop_hr(EVENING["session_start"], EVENING["session_end"], 2400, idx.get("2026-11-10") or [])
    assert old["status"] == "no_whoop_workouts"
    got = cardio_progression.session_hr(EVENING, idx)
    assert got["status"] == "ok" and got["scope"] == "ride" and got["average_heart_rate"] == 120


def test_a_late_started_watch_matches_by_the_block_window_and_a_session_record_never_does():
    late = _whoop("2026-11-11T01:16:00Z", "2026-11-11T01:50:00Z")  # 34 of 40 min: outside the 10% duration rule
    assert cardio_progression.session_hr({**EVENING, "block_start": None, "block_end": None}, {"2026-11-11": [late]})["status"] != "ok"
    assert cardio_progression.session_hr(EVENING, {"2026-11-11": [late]})["status"] == "ok"
    whole = _whoop("2026-11-11T00:00:00Z", "2026-11-11T02:00:00Z", sport="weightlifting")
    assert cardio_progression.session_hr(EVENING, {"2026-11-11": [whole]})["status"] == "no_ride_scoped_match"


def test_two_equal_blocks_are_told_apart_by_the_workouts_sport():
    s = {**EVENING, "duration_sec": 1800, "sibling_block_seconds": [1800], "block_start": "2026-11-11T01:00:00Z"}
    s["block_end"] = "2026-11-11T01:30:00Z"
    ride, walk = _whoop("2026-11-11T01:00:00Z", "2026-11-11T01:30:00Z", 130, "cycling", "a"), _whoop(
        "2026-11-11T01:30:00Z", "2026-11-11T02:00:00Z", 110, "walking", "b"
    )
    assert cardio_progression.join_whoop_hr(s["session_start"], s["session_end"], 1800, [ride, walk], sibling_block_seconds=[1800])[
        "status"
    ].startswith("ambiguous")
    got = cardio_progression.session_hr(s, {"2026-11-11": [ride, walk, dict(ride)]})  # the same workout twice: counted once
    assert got["status"] == "ok" and got["average_heart_rate"] == 130


def test_the_stored_join_carries_the_ride_scoped_heart_rate():
    workout = {
        "start_time": "2026-11-11T00:00:00Z",
        "end_time": "2026-11-11T02:00:00Z",
        "exercises": [
            {"name": "Leg Press", "sets": [{"reps": 10, "weight_kg": 50}]},
            {"name": "Cycling", "sets": [{"duration_sec": 2400}]},
            {"name": "Stretching", "sets": [{"duration_sec": 600}]},
        ],
    }
    rec = cardio_hr.join_workout(workout, [], [_whoop("2026-11-11T01:09:00Z", "2026-11-11T01:49:00Z")])
    (block,) = rec["blocks"]
    assert block["ride_hr"]["avg_hr"] == 120 and block["ride_hr"]["scope"] == "ride"


# ── THE predicate ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_order_rpe_overrides_then_hr_then_settings_then_nothing():
    hot, cold = {"avg_hr": _floor("tempo") + 5, "scope": "ride"}, {"avg_hr": _floor("tempo") - 5, "scope": "ride"}
    served = {"level": 12, "kind": "tempo"}
    # an RPE overrides the heart rate either way (the control: RPE still wins)
    assert cardio_effort.evidence("tempo", note="RPE 5", hr=hot, reference=_ref())["state"] == "not_met"
    assert cardio_effort.evidence("tempo", note="RPE 7", hr=cold, reference=_ref())["state"] == "met"
    assert cardio_effort.evidence("tempo", set_rpe=6, hr=cold, reference=_ref())["source"] == "rpe"
    # heart rate, when no RPE
    e = cardio_effort.evidence("tempo", hr=hot, reference=_ref())
    assert (e["state"], e["source"], e["hr_label"]) == ("met", "hr", cardio_effort.HEURISTIC)
    assert cardio_effort.evidence("tempo", hr=cold, reference=_ref())["state"] == "not_met"
    # heart rate with no anchor decides nothing: the settings do
    e = cardio_effort.evidence("tempo", note="Level 12 flat", hr=hot, served_settings=served, machine_key="cycling")
    assert (e["state"], e["source"]) == ("met", "settings")
    assert cardio_effort.evidence("tempo", note="Level 10 flat", served_settings=served, machine_key="cycling")["state"] == "not_met"
    # nothing at all: never met (the control: no evidence -> not met)
    e = cardio_effort.evidence("tempo", note="", hr=None, reference=_ref())
    assert e["state"] == cardio_effort.NO_EVIDENCE and not e["counts"]
    # duration first
    assert cardio_effort.evidence("tempo", note="RPE 8", performed_minutes=20, served_minutes=30)["state"] == "not_met"


def test_a_whole_session_heart_rate_is_never_evidence():
    assert cardio_effort.evidence("tempo", hr={"avg_hr": 999, "scope": "session"}, reference=_ref())["state"] == cardio_effort.NO_EVIDENCE


def test_settings_on_the_treadmill_and_the_bike_shapes():
    walk = {"mph": 3.0, "incline_pct": 8.0, "kind": "incline_treadmill_walk"}
    assert cardio_effort.settings_reach(walk, "3.0 / 8 incline", "treadmill", "incline_treadmill_walk")[0] is True
    assert cardio_effort.settings_reach(walk, "3.0 / 6 incline", "treadmill", "incline_treadmill_walk")[0] is False
    hard = {"level": 14, "easy_level": 12, "kind": "intervals"}
    assert cardio_effort.settings_reach(hard, INTERVAL_NOTE, "cycling", "intervals")[0] is True
    assert cardio_effort.settings_reach(hard, "Level 14 flat", "cycling", "intervals")[0] is False  # no interval shape
    hills = {"level": 10, "top": 14, "kind": "hills"}
    assert cardio_effort.settings_reach(hills, RAMP_NOTE, "cycling", "hills")[0] is True
    assert cardio_effort.settings_reach(hills, "no settings written", "cycling", "hills") is None


def test_the_band_is_anchored_and_steps_with_the_served_kind():
    assert _floor("tempo") > _floor("hills") > _floor("incline_treadmill_walk")
    assert cardio_effort.hr_floor("tempo", None) is None


def _walk(day: str, hr: float, note: str = "3.0 / 8 incline") -> dict:
    return {"date": day, "modality": "walking", "duration_sec": 2700, "note": note, "ride_hr": {"avg_hr": hr, "scope": "ride"}}


def test_the_reference_is_personalised_by_the_fixed_test_and_heuristic_before_it():
    walks = [_walk(f"2026-11-0{d}", 100 + d) for d in range(1, 6)]
    ref = cardio_effort.hr_reference(walks, "2026-11-20")
    assert ref["source"] == "heuristic_recent_easy" and ref["anchor_hr"] == 103 and ref["label"] == cardio_effort.HEURISTIC
    assert cardio_effort.hr_reference(walks[:2], "2026-11-20") is None  # fewer than ANCHOR_MIN_WALKS
    test = {"date": "2026-11-10", "modality": "walking", "duration_sec": 1200, "note": cardio_baseline.test_line(), "final_window_hr": 90.0}
    ref = cardio_effort.hr_reference([*walks, test], "2026-11-20")
    assert ref["source"] == "baseline" and ref["anchor_hr"] == 90 and ref["label"] == cardio_effort.PERSONALISED
    assert (
        ref["anchor_rpe"] is None
        and cardio_effort.hr_floor("tempo", ref) == 90 + (6 - cardio_effort.anchor_rpe()) * cardio_effort.BPM_PER_RPE_STEP
    )
    logged = cardio_effort.hr_reference([*walks, {**test, "note": test["note"] + "\nRPE 3"}], "2026-11-20")
    assert (
        logged["anchor_rpe"] == 3 and cardio_effort.hr_floor("tempo", logged) == 90 + (6 - 3) * cardio_effort.BPM_PER_RPE_STEP
    )  # his RPE on the test
    assert cardio_effort.hr_reference([*walks, test], "2026-11-10")["source"] == "heuristic_recent_easy"  # as of: before it
    # a ride is never judged against a walk's anchor (nor the treadmill test): its own easy rides, or no band
    assert cardio_effort.hr_reference([*walks, test], "2026-11-20", "cycling") is None
    rides = [{**_walk(f"2026-11-0{d}", 80 + d, note="Level 11 flat"), "modality": "cycling"} for d in range(1, 4)]
    assert cardio_effort.hr_reference([*walks, test, *rides], "2026-11-20", "cycling")["anchor_hr"] == 82


# ── the week's count reads the predicate ──────────────────────────────────────────────────────────────────────────────
CATALOG = adherence_calc._load_catalog()
TREADMILL_TID = next(t for t, k in cardio_menu.machine_template_ids(CATALOG).items() if k == "treadmill")


def _swap_session(day: str, hr: float | None, note: str = "") -> dict:
    s = {"date": day, "note": note, "duration_sec": 1800, "served_swap_kind": "tempo", "modality": "walking"}
    return {**s, "ride_hr": {"avg_hr": hr, "scope": "ride"}} if hr is not None else s


def _week(session: dict) -> dict:
    walks = [_walk(f"2026-11-1{d}", ANCHOR) for d in range(5)]  # Mon 11-16 week: the anchor walks are the week before
    return cardio_menu.history_context({TREADMILL_TID: [session, *walks]}, CATALOG, "2026-11-20")


def test_the_weekly_count_counts_a_swap_evidenced_by_heart_rate():
    assert "tempo" in _week(_swap_session("2026-11-18", _floor("tempo") + 5))["counted_kinds"]
    under = _week(_swap_session("2026-11-18", _floor("tempo") - 5))
    assert "tempo" not in under["counted_kinds"] and under["effort_not_logged_kinds"] == []
    nothing = _week(_swap_session("2026-11-18", None))
    assert "tempo" not in nothing["counted_kinds"] and nothing["effort_not_logged_kinds"] == ["tempo"]
    rpe = _week(_swap_session("2026-11-18", _floor("tempo") + 5, note="RPE 4"))  # the RPE overrides
    assert "tempo" not in rpe["counted_kinds"]


# ── the adherence grade reads the predicate ───────────────────────────────────────────────────────────────────────────
def _ir(day: dict) -> RoutineSpec:
    return RoutineSpec(
        routine_id=f"r-6477-{day['date']}",
        target_date=day["date"],
        archetype="upper",
        exercises=[
            ExerciseBlock(
                movement_key=b["movement_key"],
                rationale_tag=b["rationale_tag"],
                notes=b["notes"],
                sets=[Set(duration_seconds=s) for s in b["duration_seconds"]],
            )
            for b in day["served"]
        ],
    )


def _performed(day: dict, note: str = "") -> dict:
    return {"start_time": f"{day['date']}T18:00:00Z", "exercises": [{**ex, "notes": note} for ex in day["performed"]]}


def _hr(hr: float, modality: str = "walking") -> dict:
    return {"blocks": [{"exercise_index": 0, "modality": modality, "ride_hr": {"avg_hr": hr, "scope": "ride"}}]}


@pytest.fixture
def anchored(monkeypatch):
    walks = [_walk(f"2026-10-0{d}", ANCHOR) for d in range(1, 6)]
    rides = [{**_walk(f"2026-10-0{d}", ANCHOR, note="Level 11 flat"), "modality": "cycling"} for d in range(1, 6)]
    monkeypatch.setattr(cardio_effort, "load_reference_sessions", lambda today=None: walks + rides)


SWAP_DAY = next(d for d in REAL_DAYS if d["date"] == "2026-11-05")  # a tempo served on the bike, a treadmill walk done


def test_adherence_credits_a_swap_evidenced_by_heart_rate(anchored):
    ir, performed = _ir(SWAP_DAY), _performed(SWAP_DAY)
    kind = SWAP_DAY["served"][0]["rationale_tag"].split(":")[3]
    met = calculate_adherence(ir, performed, _hr(_floor(kind) + 5))["as_prescribed_by_kind"]["cardio"]
    assert met["verdict"] == "yes" and met.get("substituted_by")
    under = calculate_adherence(ir, performed, _hr(_floor(kind) - 5))["as_prescribed_by_kind"]["cardio"]
    assert under["verdict"] == "no" and "substituted_by" not in under
    nothing = calculate_adherence(ir, performed, None)["as_prescribed_by_kind"]["cardio"]
    assert nothing["verdict"] == "done_effort_not_logged"  # no evidence: never met
    rpe = calculate_adherence(ir, _performed(SWAP_DAY, note="RPE 3"), _hr(_floor(kind) + 5))["as_prescribed_by_kind"]["cardio"]
    assert rpe["verdict"] == "no"  # the RPE overrides


def _in_place_ir(note: str) -> RoutineSpec:
    return RoutineSpec(
        routine_id="r-6477-in-place",
        target_date="2026-11-18",
        archetype="aerobic",
        exercises=[
            ExerciseBlock(movement_key="cycling", sets=[Set(duration_seconds=1800)], notes=note, rationale_tag="cardio:cycling:menu:tempo")
        ],
    )


def _ride(note: str = "") -> dict:
    return {
        "start_time": "2026-11-18T18:00:00Z",
        "exercises": [{"exercise_template_id": "D8F7F851", "notes": note, "sets": [{"duration_seconds": 1800}]}],
    }


def test_adherence_grades_an_unlogged_block_by_its_heart_rate_or_settings(anchored):
    note, _ = cardio_note.compose(movement_key="cycling", minutes=30, target_date="2026-11-18", kind="tempo", facts={"last_level": 11})
    ir = _in_place_ir(note)
    level = cardio_note.read_line1(note)["level"]
    ride_hr = {k: _hr(_floor("tempo") + d, "cycling") for k, d in (("hot", 5), ("cold", -5))}
    assert calculate_adherence(ir, _ride(), ride_hr["hot"])["as_prescribed_by_kind"]["cardio"]["verdict"] == "yes"
    assert calculate_adherence(ir, _ride(), ride_hr["cold"])["as_prescribed_by_kind"]["cardio"]["verdict"] == "no"
    # no modality on the join: no anchor, so heart rate decides nothing (unknown, as before)
    assert calculate_adherence(ir, _ride(), _hr(_floor("tempo") + 5, None))["as_prescribed_by_kind"]["cardio"]["verdict"] == "unknown"
    settings = calculate_adherence(ir, _ride(f"Level {level} flat"), None)["as_prescribed_by_kind"]["cardio"]
    assert settings["verdict"] == "yes" and settings["effort_evidence"]["cycling"]["source"] == "settings"
    assert calculate_adherence(ir, _ride(), None)["as_prescribed_by_kind"]["cardio"]["verdict"] == "unknown"  # as before


# ── mutation control: forcing the predicate flips BOTH readers ───────────────────────────────────────────────────────
@pytest.mark.parametrize("forced", ["met", "not_met"])
def test_forcing_the_one_predicate_flips_both_readers(monkeypatch, forced):
    real = cardio_effort.evidence

    def force(*a, **k):
        out = real(*a, **k)
        return {**out, "state": forced, "counts": forced == "met", "source": "forced"}

    monkeypatch.setattr(cardio_effort, "evidence", force)
    week = _week(_swap_session("2026-11-18", None))
    cardio = calculate_adherence(_ir(SWAP_DAY), _performed(SWAP_DAY), None)["as_prescribed_by_kind"]["cardio"]
    if forced == "met":
        assert "tempo" in week["counted_kinds"] and cardio["verdict"] == "yes"
    else:
        assert "tempo" not in week["counted_kinds"] and cardio["verdict"] == "no"


# ── the baseline: the fixed-workload test every 2–3 weeks ─────────────────────────────────────────────────────────────
def _test_session(day: str, hr: float | None = 90.0) -> dict:
    s = {"date": day, "note": cardio_baseline.test_line() + "\nTreadmill, 20 minutes.", "duration_sec": 1200, "modality": "walking"}
    return {**s, "final_window_hr": hr} if hr is not None else s


def test_the_baseline_cadence_reads_the_charter_and_the_series():
    assert cardio_baseline.cadence_days() == (14, 21)
    walks = [_walk("2026-11-01", ANCHOR)]
    assert cardio_baseline.due(walks, "2026-11-20")["state"] == "overdue"  # none on record
    assert cardio_baseline.due([*walks, _test_session("2026-11-10")], "2026-11-20")["state"] == "not_due"
    assert cardio_baseline.due([_test_session("2026-11-05")], "2026-11-20")["state"] == "due"
    assert cardio_baseline.due([_test_session("2026-10-25")], "2026-11-20")["state"] == "overdue"
    series = cardio_baseline.series([_test_session("2026-10-25"), _test_session("2026-11-08", None), *walks])
    assert [(r["date"], r["state"]) for r in series] == [("2026-10-25", "valid"), ("2026-11-08", "invalid")]


def _spec_with_treadmill() -> RoutineSpec:
    block = ExerciseBlock(movement_key="treadmill", sets=[Set(duration_seconds=2700)], notes="")
    return RoutineSpec(routine_id="r-6477-base", target_date="2026-11-20", archetype="upper", exercises=[block])


def test_the_engine_serves_the_test_in_place_of_an_easy_walk_and_a_chat_draft_never(monkeypatch):
    from training.routine_generator import attach_cardio_cues

    monkeypatch.setattr(cardio_menu, "choose_kind", lambda **k: {"kind": "incline_treadmill_walk", "why": "easy", "needed": []})
    index = {TREADMILL_TID: [_walk("2026-11-01", ANCHOR)]}
    spec = _spec_with_treadmill()
    assert attach_cardio_cues(spec, catalog=CATALOG, cardio_index=index, whoop_index={}, routines_this_week=[], serve_baseline=True) == 1
    ex = spec.exercises[0]
    assert ex.rationale_tag == "fitness_test:treadmill_20min_fixed" and cardio_baseline.is_baseline_note(ex.notes)
    assert ex.sets[0].duration_seconds == 1200
    chat = _spec_with_treadmill()
    attach_cardio_cues(chat, catalog=CATALOG, cardio_index=index, whoop_index={}, routines_this_week=[])
    assert not chat.exercises[0].rationale_tag.startswith("fitness_test:")
    monkeypatch.setattr(cardio_menu, "choose_kind", lambda **k: {"kind": "hills", "why": "conditioning", "needed": []})
    hard = _spec_with_treadmill()
    attach_cardio_cues(hard, catalog=CATALOG, cardio_index=index, whoop_index={}, routines_this_week=[], serve_baseline=True)
    assert not hard.exercises[0].rationale_tag.startswith("fitness_test:")  # never a conditioning slot


# ── the rejoin re-grades the row when the heart rate lands ────────────────────────────────────────────────────────────
class _S3:
    def __init__(self, payload: dict):
        self.payload = payload

    def get_object(self, Bucket, Key):  # noqa: N803 — boto3's names
        return {"Body": io.BytesIO(json.dumps(self.payload).encode())}


def test_the_rejoin_regrades_adherence_only_when_the_grade_moves(monkeypatch):
    from training import cardio_hr_store

    item = {"sk": "DATE#2026-11-18#WORKOUT#x", "raw_ref": "s3://bucket/raw/hevy/x.json", "adherence": {"status": "matched", "verdict": "a"}}
    seen = {}

    def derive(raw, cardio_hr=None):
        seen["cardio_hr"] = cardio_hr
        return {"status": "matched", "verdict": "b", "computed_at": "now"}

    monkeypatch.setattr(adherence_calc, "derive_adherence", derive)
    joined = {"blocks": [{"ride_hr": {"avg_hr": 1}}]}
    assert cardio_hr_store.regrade_adherence(item, joined, s3=_S3({"workout": {"id": "x"}}))["verdict"] == "b"
    assert seen["cardio_hr"] is joined
    same = {**item, "adherence": {"status": "matched", "verdict": "b", "computed_at": "then"}}
    assert cardio_hr_store.regrade_adherence(same, joined, s3=_S3({})) is None
    assert cardio_hr_store.regrade_adherence({**item, "adherence": {"status": "ad_hoc"}}, joined, s3=_S3({})) is None


def test_adherence_effort_reads_the_block_by_its_position():
    performed = {"exercises": [{"exercise_template_id": "A"}, {"exercise_template_id": "B"}]}
    hr = adherence_effort.ride_hr_by_exercise(performed, {"blocks": [{"exercise_index": 1, "ride_hr": {"avg_hr": 1, "scope": "ride"}}]})
    assert adherence_effort.block_hr([performed["exercises"][1]], hr) == {"avg_hr": 1.0, "scope": "ride", "modality": None}
    assert adherence_effort.block_hr([performed["exercises"][0]], hr) is None


# ── the regrade's step switch ─────────────────────────────────────────────────────────────────────────────────────────
def test_the_regrade_step_switches_the_hr_and_settings_arms_and_restores_them():
    import importlib.util

    path = Path(__file__).resolve().parents[1] / "scripts" / "backfill_adherence_regrade_2026_11.py"
    spec = importlib.util.spec_from_file_location("backfill_adherence_regrade_2026_11_6477", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    assert script.STEPS[-1] == "#6477" and "cardio_verdict" in script.COMPARED
    hot = {"avg_hr": _floor("tempo") + 5, "scope": "ride"}
    with script.fixes(len(script.STEPS) - 1):
        assert cardio_effort.evidence("tempo", hr=hot, reference=_ref())["state"] == cardio_effort.NO_EVIDENCE
    with script.fixes(len(script.STEPS)):
        assert cardio_effort.evidence("tempo", hr=hot, reference=_ref())["state"] == "met"
    assert cardio_effort._hr_arm.__name__ == "_hr_arm" and cardio_effort._settings_arm.__name__ == "_settings_arm"


# ── a chat draft never carries the fixed-workload test (#6380's shared placement, #6458's draft_custom) ───────────────
def test_the_chat_draft_placement_never_serves_the_baseline(monkeypatch):
    import inspect

    from mcp import draft_standing_constraint as dcg, plan_cardio_pick

    seen = {}

    def capture(ir, target_date, constraint, archetype=None, serve_baseline=True):
        seen["serve_baseline"] = serve_baseline
        return None, {}

    monkeypatch.setattr(dcg, "append_cardio", capture)
    monkeypatch.setattr(dcg, "read_standing_constraint", lambda d: None)
    lift = ExerciseBlock(movement_key="db_lateral_raise", sets=[Set(reps=12, weight_kg=7)])
    ir = RoutineSpec(routine_id="r-6477-chat", target_date="2026-11-20", archetype="upper", exercises=[lift])
    plan_cardio_pick.place_custom_cardio(ir, "2026-11-20", {}, CATALOG["movements"])
    assert seen == {"serve_baseline": False}
    # the engine draft keeps the default: the test is served there when due
    monkeypatch.undo()
    assert inspect.signature(dcg.append_cardio).parameters["serve_baseline"].default is True
