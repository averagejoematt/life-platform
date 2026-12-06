"""#6469 — a lift routed out for weeks by a pain flag returns on a per-lift ramp, never at its full pre-route load.

THE SPECIMEN (2026-11-30 Hevy workflows review, finding year-8; simulation t4b). `live_load.layoff` keyed on ANY session, so a
squat the joint rule routed out for six weeks while everything else was trained came back through `same_role` at its pre-route
load (on the synthetic athlete below: one step OVER it) at the role's normal RPE 8, with no ramp.

Synthetic fixtures only (the sample-week profile and its simulated athlete; no reading from the owner's data). The end-to-end
part drives the real draft path (`progression_sim_5861` / `sample_weeks_5861`): weeks 0–6 are drafted once (a pain flag on the
squat in weeks 1–6), then weeks 7–8 are drafted under four pain histories — as recorded, the same days recorded with no pain
(a lift merely rotated out), drafted days with no record (cause unknown), and nothing read (the laptop path).
"""

from __future__ import annotations

import copy
import pathlib
import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "lambdas"), str(REPO / "scripts"), str(REPO / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

import progression_sim_5861 as sim  # noqa: E402
import sample_weeks_5861 as sw  # noqa: E402
from training import (  # noqa: E402
    exercise_library as xl,
    full_body_session as fbs,
    layoff_tiers as lt,
    pain_return as pr,
    training_charter,
)

LB = 0.45359237
SQUAT = "squat_barbell"
PAIN_WEEKS = range(1, 7)
RETURN_WEEKS = (7, 8)


def _lb(kg: float) -> float:
    return round(kg / LB / 2.5) * 2.5


# ── the end-to-end simulation (sim t4b) ──────────────────────────────────────────────────────────────────────────────────────
def _squat(week: dict) -> dict[str, dict]:
    """{role: {lb, note}} for the squat's drafted exposures this week."""
    out = {}
    for s in week["sessions"]:
        wires = [w for w in s.get("wire") or [] if sim._not_cardio(w)]
        for lift, w in zip(s.get("lifts") or [], wires):
            loads = [float(x["weight_kg"]) for x in w.get("sets") or [] if x.get("type") != "warmup" and x.get("weight_kg")]
            if lift["key"] == SQUAT and loads:
                out[s["role"]] = {"lb": _lb(max(loads)), "note": str(w.get("notes") or "")}
    return out


def _loads(week: dict) -> dict[tuple[str, str], float]:
    return sim._role_loads(week)


class _World:
    """Weeks 0–6 drafted once; `branch(history)` drafts weeks 7–8 from a deep copy under a pain-history mode."""

    def __init__(self) -> None:
        self.profile = sw.load_profiles()["a_large_deficit_experienced"]
        self.world = sw.build_world(self.profile, "approved")
        tid = sw._tid(self.world["catalog"]["movements"], SQUAT)
        self.tid = str(tid).upper()
        self.flag = {"pain_source": xl.PAIN_SOURCE_ID, "per_template": {tid: {"note_signals": {"pain_flag": True, "joint_discomfort": 1}}}}
        self.athlete = sim.Physiological()
        self.athlete.start(self.world["record"])
        self.store: list[dict] = []
        self.weeks: dict[int, dict] = {}
        for k in range(RETURN_WEEKS[0]):
            self.weeks[k] = self._week(k, self.world, self.athlete, self.store, "recorded")

    def _week(self, k: int, world: dict, athlete: sim.Physiological, store: list[dict], mode: str) -> dict:
        p = sim._shift(self.profile, k)
        athlete.next_week()
        world["overlay"] = self.flag if k in PAIN_WEEKS else None
        world["profile"] = world["profile"] | {"days": p["days"], "as_of": p["as_of"]}
        real_inputs, real_fbr = sw._inputs, fbs.full_body_routines

        def inputs(*a, **kw):
            inp = real_inputs(*a, **kw)
            if mode != "not_read":
                inp.pain_history = [self._as(r, mode) for r in store]
            if mode == "unknown_clear":  # the note layer reads clean: no pain-class note anywhere
                inp.pain_note_query = lambda tid, start, end: []
            if mode == "unknown_note_pain":  # one synthetic pain-class note on the squat in its gap
                inp.pain_note_query = lambda tid, start, end: _pain_rows(self.tid, tid, sim._shift(self.profile, 3)["days"][1])
            return inp

        def fbr(inp, *a, **kw):
            out = real_fbr(inp, *a, **kw)
            got = pr.index_field(out[0])
            store.append({"target_date": inp.target_date} | ({pr.SNAPSHOT_KEY: got} if got is not None else {}))
            return out

        with patch.object(sw, "_inputs", inputs), patch.object(fbs, "full_body_routines", fbr):
            week = sw.generate_week(p, "approved", world, perform=athlete.perform)
        world["record"] = list(world["record"]) + list(week["performed"])
        return week

    def _as(self, row: dict, mode: str) -> dict:
        """The index row as the history mode sees it (only the pain weeks' rows differ)."""
        if mode == "rotated" and pr.SNAPSHOT_KEY in row:
            return row | {pr.SNAPSHOT_KEY: []}  # every day recorded, nothing kept out for pain: the lifts were merely rotated
        if mode.startswith("unknown"):
            return {k: v for k, v in row.items() if k != pr.SNAPSHOT_KEY}
        return row

    def branch(self, mode: str) -> dict[int, dict]:
        world, athlete, store = copy.deepcopy(self.world), copy.deepcopy(self.athlete), copy.deepcopy(self.store)
        return {k: self._week(k, world, athlete, store, mode) for k in RETURN_WEEKS}


@pytest.fixture(scope="module")
def runs() -> dict:
    w = _World()
    modes = ("recorded", "rotated", "unknown", "unknown_clear", "unknown_note_pain", "not_read")
    return {"base": w, **{m: w.branch(m) for m in modes}}


def _pain_rows(flagged: str, tid: str, day: str) -> list[dict]:
    """A stored note-layer record (synthetic words) on `flagged`'s template, for the query of that template only."""
    if str(tid).upper() != str(flagged).upper():
        return []
    return [{"sk": f"DATE#{day}#WORKOUT#syn6469#0", "date": day, "note_raw": "knee pain 6/10, sharp at the bottom", "signals": []}]


def test_the_pain_weeks_record_the_squat_on_every_draft(runs):
    """The record exists: every draft in the pain weeks names the squat's template on its routine-index row."""
    w = runs["base"]
    days = {d for k in PAIN_WEEKS for d in sim._shift(w.profile, k)["days"]}
    rows = [r for r in w.store if r["target_date"] in days]
    assert rows and all(w.tid in r.get(pr.SNAPSHOT_KEY, []) for r in rows), rows
    assert all(not _squat(w.weeks[k]) for k in PAIN_WEEKS), "the flag still stands: the squat is routed out"


def test_a_lift_out_six_weeks_for_pain_returns_lighter_at_rpe_7_with_the_ramp_line(runs):
    pre = _squat(runs["base"].weeks[0])["lower_heavy"]["lb"]
    back = _squat(runs["recorded"][7])["lower_heavy"]
    assert back["lb"] < pre, f"the first session back must be lighter than the pre-route {pre} lb: {back}"
    assert back["lb"] >= pre * 0.85, back  # the ladder's re-entry rung (about 10 % lighter), not a collapse
    first = back["note"].split("\n")
    assert any("RPE 7" in ln for ln in first[:2]), back["note"]
    assert "back after a pain-route pause" in back["note"] and "rebuild over 3 sessions" in back["note"], back["note"]
    assert "stop the lift" in back["note"], back["note"]


def test_the_defect_is_what_an_unread_history_still_does(runs):
    """Must-fail control: with nothing read (the laptop path — and main before #6469) the squat comes back at or over its
    pre-route load at the role's normal effort. If this ever stops holding, the e2e above is not testing the fix."""
    pre = _squat(runs["base"].weeks[0])["lower_heavy"]["lb"]
    back = _squat(runs["not_read"][7])["lower_heavy"]
    assert back["lb"] >= pre and "pain-route" not in back["note"], back


def test_exposures_two_and_three_rebuild_and_never_pass_the_old_load(runs):
    base, rec = runs["base"].weeks[0], runs["recorded"]
    pre = {role: v["lb"] for role, v in _squat(base).items()}
    seq = [(k, role, v) for k in RETURN_WEEKS for role, v in sorted(_squat(rec[k]).items(), key=lambda x: x[0] != "lower_heavy")]
    ramp = seq[:3]
    assert len(ramp) == 3, seq
    loads = [v["lb"] for _k, _r, v in ramp]
    assert loads[0] < loads[2] and loads == sorted(loads), f"the ramp rebuilds: {loads}"
    assert all(v["lb"] <= pre[role] for _k, role, v in ramp), (ramp, pre)
    assert all("rebuilding" in v["note"] for _k, _r, v in ramp[1:]), ramp
    assert all(any("RPE 7" in ln for ln in v["note"].split("\n")[:2]) for _k, _r, v in ramp), ramp
    after = seq[3:]
    assert after and all("pain-route" not in v["note"] for _k, _r, v in after), "exposure 4 is the normal model again"


def test_a_lift_merely_rotated_out_follows_the_normal_ladder(runs):
    """Every drafted day recorded, none naming a pain exclusion: the normal ladder — exactly what an unread history does."""
    for k in RETURN_WEEKS:
        assert _squat(runs["rotated"][k]) == _squat(runs["not_read"][k]), k
        assert _loads(runs["rotated"][k]) == _loads(runs["not_read"][k]), k
    assert all("pain-route" not in v["note"] and "after a gap" not in v["note"] for v in _squat(runs["rotated"][7]).values())


def test_an_unrecorded_history_falls_back_to_the_same_ramp_without_claiming_pain(runs):
    pre = _squat(runs["base"].weeks[0])["lower_heavy"]["lb"]
    back = _squat(runs["unknown"][7])["lower_heavy"]
    assert back["lb"] < pre and any("RPE 7" in ln for ln in back["note"].split("\n")[:2]), back
    assert "back on this lift after a gap" in back["note"] and "pain" not in back["note"].lower(), back


def test_an_unrecorded_gap_whose_notes_read_clean_is_a_rotation_not_a_ramp(runs):
    """Unrecorded is not unavailable (coordinator refinement): the drafts carry no record, but the note layer reads clean for
    the squat and its joint group over the gap — the normal ladder, exactly what an unread history does."""
    for k in RETURN_WEEKS:
        assert _squat(runs["unknown_clear"][k]) == _squat(runs["not_read"][k]), k
        assert _loads(runs["unknown_clear"][k]) == _loads(runs["not_read"][k]), k


def test_an_unrecorded_gap_with_a_pain_note_takes_the_ramp_with_the_stop_line(runs):
    pre = _squat(runs["base"].weeks[0])["lower_heavy"]["lb"]
    back = _squat(runs["unknown_note_pain"][7])["lower_heavy"]
    assert back["lb"] < pre and any("RPE 7" in ln for ln in back["note"].split("\n")[:2]), back
    assert "back after a gap with a pain note" in back["note"] and "stop the lift" in back["note"], back


def test_lifts_that_never_left_keep_their_loads(runs):
    """Controls: every (lift, role) served in every pain week drafts the same load in week 7 whatever the pain history."""
    base = runs["base"].weeks
    stayed = set.intersection(*(set(_loads(base[k])) for k in PAIN_WEEKS))
    assert stayed and not any(k == SQUAT for k, _r in stayed)
    for mode in ("recorded", "rotated", "unknown", "unknown_clear", "unknown_note_pain"):
        got, ref = _loads(runs[mode][7]), _loads(runs["not_read"][7])
        diff = {k: (got.get(k), ref.get(k)) for k in stayed if got.get(k) != ref.get(k)}
        assert not diff, f"{mode}: {diff}"


def test_the_return_weeks_lint_clean(runs):
    for k in RETURN_WEEKS:
        assert sw.lint_problems(runs["recorded"][k]) == [], k


# ── the pure parts ───────────────────────────────────────────────────────────────────────────────────────────────────────────
TARGET = "2026-06-30"


def _hist(days: dict, state: str = pr.READ, start: str = "2026-04-01", trained: tuple = ()) -> dict:
    return {"state": state, "from": start, "days": days, "trained": list(trained)}


def _rows(*dates: str, kg: float = 100.0, reps: int = 5, role: str = "lower_heavy") -> list[dict]:
    return [{"date": d, "role": role, "sets": [{"kg": kg, "reps": reps, "rpe": 8.0}] * 3} for d in dates]


def test_the_cause_reads_pain_unknown_or_known_clear():
    ids = {"T1"}
    assert pr.cause(_hist({"2026-06-10": ["T1"]}), ids, "2026-06-01", TARGET) == pr.CAUSE_PAIN
    assert pr.cause(_hist({"2026-06-10": ["T2"]}), ids, "2026-06-01", TARGET) is None
    assert pr.cause(_hist({"2026-06-10": None}), ids, "2026-06-01", TARGET) == pr.CAUSE_UNKNOWN
    assert pr.cause(_hist({}, state=pr.READ_FAILED), ids, "2026-06-01", TARGET) == pr.CAUSE_UNKNOWN
    assert pr.cause(_hist({}, state=pr.NOT_READ), ids, "2026-06-01", TARGET) is None
    assert pr.cause(_hist({}, start="2026-06-05"), ids, "2026-06-01", TARGET) == pr.CAUSE_UNKNOWN  # the gap predates the read
    assert pr.cause(_hist({"2026-06-01": ["T1"]}), ids, "2026-06-01", TARGET) is None  # the day he trained it is not the gap


def test_the_plan_numbers_the_exposures_after_the_gap():
    hist = _hist({"2026-05-20": ["T1"]}, trained=("2026-05-10", "2026-05-20", "2026-06-01"))
    assert pr.plan(_rows("2026-05-10"), {"T1"}, TARGET, hist)["exposure"] == 1
    got = pr.plan(_rows("2026-06-25", "2026-06-20", "2026-05-10"), {"T1"}, TARGET, hist)
    assert (got["exposure"], got["gap_days"], got["pre"]) == (3, 41, "2026-05-10")
    assert pr.plan(_rows("2026-06-28", "2026-06-25", "2026-06-20", "2026-05-10"), {"T1"}, TARGET, hist) is None  # exposure 4


def test_an_unknown_cause_needs_the_hold_line_and_training_inside_the_gap():
    unread = _hist({}, state=pr.READ_FAILED, trained=("2026-06-25",))
    assert pr.plan(_rows("2026-06-24"), {"T1"}, TARGET, unread) is None  # 6 days: a week off is just a week off
    assert pr.plan(_rows("2026-06-15"), {"T1"}, TARGET, unread)["cause"] == pr.CAUSE_UNKNOWN
    whole_layoff = _hist({}, state=pr.READ_FAILED, trained=("2026-06-15",))
    assert pr.plan(_rows("2026-06-15"), {"T1"}, TARGET, whole_layoff) is None  # nothing trained inside: the ladder's own rule
    pain = _hist({"2026-06-26": ["T1"]})
    assert pr.plan(_rows("2026-06-24"), {"T1"}, TARGET, pain)["cause"] == pr.CAUSE_PAIN  # any length after a pain exclusion


def test_the_ramp_targets_follow_the_ladder():
    ten = 1 - lt.ladder()["reentry_lighter_pct"] / 100.0
    first, mid, last = pr.targets(100.0, lt.reentry_from_days(), "barbell")
    assert first <= 100.0 * ten + 1e-6 and first >= 100.0 * ten - 2.3 and first <= mid <= last == 100.0
    assert pr.targets(100.0, lt.reentry_from_days() - 1, "barbell") == [100.0, 100.0, 100.0]


def test_moving_only_the_charter_ladder_moves_the_ramp(monkeypatch):
    """Mutation control: the re-entry line and the lighter percentage are the charter's, never a copy here."""
    real = training_charter.charter_value
    lad = {**lt.ladder(), "reentry_from_days": 30, "reentry_lighter_pct": 20}
    monkeypatch.setattr(training_charter, "charter_value", lambda k, d=None: dict(lad) if k == "layoff_ladder" else real(k, d))
    assert pr.targets(100.0, 29, "barbell")[0] == 100.0
    assert pr.targets(100.0, 30, "barbell")[0] <= 80.0


def _e() -> dict:
    return {"movement_key": "x", "live_effort": 9}


def test_the_ramp_caps_effort_sets_the_stop_line_and_names_why():
    e, hist = _e(), _hist({"2026-06-10": ["T1"]}, trained=("2026-06-10",))
    rows = _rows("2026-05-20")
    d = pr.ramp(e, {"kg": 100.0, "mode": "hold"}, rows, rows, hist, {"T1"}, TARGET, 3, "barbell")
    assert d["mode"] == "down" and d["kg"] < 100.0 and e["live_effort"] == lt.EXPOSURE_CAPS["rpe_max"] and e["live_stop"]
    assert d["clause"].startswith("Lighter today: back after a pain-route pause") and "pain-route pause" in d["why"]


def test_a_rebuild_step_waits_after_a_session_back_under_the_floor_or_on_a_hold_day():
    hist = _hist({"2026-06-10": ["T1"]}, trained=("2026-06-10",))
    under = _rows("2026-06-25", kg=90.0, reps=2) + _rows("2026-05-20")
    d = pr.ramp(_e(), None, under, under, hist, {"T1"}, TARGET, 3, "barbell")
    assert d["kg"] == 90.0 and d["mode"] == "hold", d
    fine = _rows("2026-06-25", kg=90.0, reps=5) + _rows("2026-05-20")
    assert pr.ramp(_e(), None, fine, fine, hist, {"T1"}, TARGET, 3, "barbell")["mode"] == "up"
    held = pr.ramp(_e(), None, fine, fine, hist, {"T1"}, TARGET, 3, "barbell", hold="slump week")
    assert held["kg"] == 90.0, held


def test_the_rebuild_never_drops_under_the_session_he_came_back_at():
    """Exposure 2 after a return at the full load (a return drafted before the record existed): it holds, never lighter."""
    hist = _hist({"2026-06-10": ["T1"]}, trained=("2026-06-10",))
    full = _rows("2026-06-25", kg=100.0, reps=5) + _rows("2026-05-20")
    d = pr.ramp(_e(), None, full, full, hist, {"T1"}, TARGET, 3, "barbell")
    assert d["kg"] == 100.0 and d["mode"] == "hold", d
    stronger = _rows("2026-06-25", kg=110.0, reps=5) + _rows("2026-05-20")  # came back above the old load: never pulled under
    assert pr.ramp(_e(), None, stronger, stronger, hist, {"T1"}, TARGET, 3, "barbell")["kg"] == 110.0


def test_the_normal_models_step_down_still_wins():
    hist, rows = _hist({"2026-06-10": ["T1"]}), _rows("2026-05-20")
    d = pr.ramp(_e(), {"kg": 70.0, "mode": "down"}, rows, rows, hist, {"T1"}, TARGET, 3, "barbell")
    assert d["kg"] == 70.0


def test_no_same_role_exposure_leaves_the_engine_load_but_still_caps():
    e = _e()
    assert pr.ramp(e, None, [], _rows("2026-05-20"), _hist({"2026-06-10": ["T1"]}), {"T1"}, TARGET, 3, "barbell") is None
    assert e["live_effort"] == lt.EXPOSURE_CAPS["rpe_max"]


def test_the_read_injects_unrecorded_days_and_fails_safe(monkeypatch):
    rows = [
        {"target_date": "2026-06-10", pr.SNAPSHOT_KEY: ["T1"]},
        {"target_date": "2026-06-10"},  # a floor variant: no record — its day is recorded by its sibling
        {"target_date": "2026-06-12"},  # a draft before #6469
    ]
    got = pr.read(SimpleNamespace(pain_history=rows), TARGET)
    assert got["state"] == pr.READ and got["days"] == {"2026-06-10": ["T1"], "2026-06-12": None}

    class Boom:
        def __iter__(self):
            raise RuntimeError("throttled")

    assert pr.read(SimpleNamespace(pain_history=Boom()), TARGET)["state"] == pr.READ_FAILED
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    assert pr.read(SimpleNamespace(), TARGET)["state"] == pr.NOT_READ
    assert pr.read(SimpleNamespace(pain_history=rows), "")["state"] == pr.NOT_READ  # no session day: never raises


def test_the_lambda_reader_queries_the_routine_index_once_and_a_failure_is_unknown(monkeypatch):
    from training import routine_repo

    calls = []

    def rows(start, end, cap):
        calls.append((start, end))
        return [{"target_date": "2026-06-20", pr.SNAPSHOT_KEY: []}], False

    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "synthetic-6469")
    monkeypatch.setattr(routine_repo, "index_rows", rows)
    got = pr.read(SimpleNamespace(), TARGET)
    assert got["state"] == pr.READ and got["days"] == {"2026-06-20": []} and calls == [(got["from"], TARGET)]
    monkeypatch.setattr(routine_repo, "index_rows", lambda *a: (_ for _ in ()).throw(RuntimeError("throttled")))
    assert pr.read(SimpleNamespace(), TARGET)["state"] == pr.READ_FAILED
    monkeypatch.setattr(routine_repo, "index_rows", lambda *a: ([], True))  # past the scan cap: the newest days are missing
    assert pr.read(SimpleNamespace(), TARGET)["state"] == pr.READ_FAILED


def test_stage_two_pain_vetoes_join_the_index_record():
    critics = {
        "verdicts": [{"critic": "joints_tendons", "verdict": "veto", "redline": "pain_flag_loaded"}],
        "packet_numbers": {
            "joints_tendons": {"pain_flag[0]": True, "pain_flag[1]": True, "pain_dismissed[1]": True, "pain_flag[2]": False}
        },
        "draft_exercises": [{"movement_key": "squat_barbell"}, {"movement_key": "leg_press"}, {"movement_key": "leg_curl"}],
    }
    assert pr.stage2(critics) == {"squat_barbell"}
    overridden = critics | {"verdicts": [{"critic": "joints_tendons", "verdict": "veto", "owner_override": {"words": "x"}}]}
    assert pr.stage2(overridden) == set()
    ir = SimpleNamespace(inputs_snapshot={pr.SNAPSHOT_KEY: {"T9": "joint rule"}, "critics": critics})
    assert pr.index_field(ir) == ["T9", "squat_barbell"]
    assert pr.index_field(SimpleNamespace(inputs_snapshot={"critics": critics})) is None  # no engine record: unrecorded
    engine = {"session_prescription": {"live_session": {pr.SNAPSHOT_KEY: {"T8": "session fit: pain"}}}, "critics": critics}
    assert pr.index_field(SimpleNamespace(inputs_snapshot=engine)) == ["T8", "squat_barbell"]  # the engine draft's live mark


def test_the_routine_index_row_carries_the_record_only_when_the_draft_has_one():
    from training import routine_repo
    from training.routine_ir import RoutineSpec

    def spec(snap: dict) -> RoutineSpec:
        return RoutineSpec(
            routine_id="r-6469",
            target_date=TARGET,
            archetype="lower",
            variant="ideal",
            title="t",
            notes="",
            version=1,
            created_at="2026-06-29T00:00:00Z",
            created_by="test",
            source_action="test",
            status="draft",
            exercises=[],
            inputs_snapshot=snap,
        )

    assert routine_repo.versioned_items(spec({pr.SNAPSHOT_KEY: {"T1": "session fit: pain"}}))[2][pr.SNAPSHOT_KEY] == ["T1"]
    assert routine_repo.versioned_items(spec({pr.SNAPSHOT_KEY: {}}))[2][pr.SNAPSHOT_KEY] == []
    assert pr.SNAPSHOT_KEY not in routine_repo.versioned_items(spec({}))[2]


def test_the_chat_draft_stamps_its_record():
    ir = SimpleNamespace(inputs_snapshot={})
    pr.stamp(ir, {pr.SNAPSHOT_KEY: {"T1": "joint rule: pain flag"}})
    assert ir.inputs_snapshot[pr.SNAPSHOT_KEY] == {"T1": "joint rule: pain flag"}
    untouched = SimpleNamespace(inputs_snapshot={})
    pr.stamp(untouched, None)
    assert untouched.inputs_snapshot == {}


# ── the note layer, where the drafts cannot say (coordinator refinement 1) ─────────────────────────────────────────────────
NOTE_LIB = {
    "movements": {
        "m1": {"template_id": "T1", "joint_stress": {"knee": "high", "hip": "moderate"}},
        "m2": {"template_id": "T2", "joint_stress": {"knee": "moderate"}},
        "m3": {"template_id": "T3", "joint_stress": {"shoulder": "high"}},
    }
}
NOTE_GAP_ROWS = _rows("2026-06-01")
NOTE_WORKOUTS = [
    {"date": "2026-06-10", "exercises": [{"template_id": "T2", "sets": [{"weight_kg": 50, "reps": 8}]}]},
    {"date": "2026-06-12", "exercises": [{"template_id": "T3", "sets": [{"weight_kg": 20, "reps": 10}]}]},
]


def _note_row(day: str, text: str) -> dict:
    return {"sk": f"DATE#{day}#WORKOUT#syn6469#0", "date": day, "note_raw": text, "signals": []}


def _unrecorded_plan(query) -> dict | None:
    hist = {"T1": NOTE_GAP_ROWS}
    history = _hist({"2026-06-05": None}, trained=("2026-06-10", "2026-06-12"))
    inputs = SimpleNamespace(pain_note_query=query, pain_note_dismissals=lambda: [])
    pr.check_notes(history, hist, {"lib": NOTE_LIB}, NOTE_WORKOUTS, TARGET, inputs)
    return pr.plan(NOTE_GAP_ROWS, {"T1"}, TARGET, history)


def test_unrecorded_days_with_clean_notes_read_as_a_rotation():
    asked = []
    assert _unrecorded_plan(lambda tid, a, b: asked.append(tid) or []) is None
    assert set(asked) == {"T1", "T2"}, asked  # the lift and its joint group (T3 loads no knee) — one read each


def test_a_pain_note_on_the_lift_or_its_joint_keeps_the_ramp():
    own = _unrecorded_plan(lambda tid, a, b: [_note_row("2026-06-02", "knee pain 6/10, sharp")] if tid == "T1" else [])
    assert own["cause"] == pr.CAUSE_NOTE
    group = _unrecorded_plan(lambda tid, a, b: [_note_row("2026-06-10", "knee pain 6/10, sharp")] if tid == "T2" else [])
    assert group["cause"] == pr.CAUSE_NOTE


def test_a_pain_note_on_another_joint_or_outside_the_gap_does_not():
    other_site = _unrecorded_plan(lambda tid, a, b: [_note_row("2026-06-10", "shoulder pain 6/10, sharp")] if tid == "T2" else [])
    assert other_site is None
    before_gap = _unrecorded_plan(lambda tid, a, b: [_note_row("2026-05-20", "knee pain 6/10, sharp")] if tid == "T1" else [])
    assert before_gap is None


def test_an_unreadable_note_layer_keeps_the_conservative_ramp(monkeypatch):
    def boom(tid, a, b):
        raise RuntimeError("throttled")

    assert _unrecorded_plan(boom)["cause"] == pr.CAUSE_UNKNOWN
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    assert _unrecorded_plan(None)["cause"] == pr.CAUSE_UNKNOWN  # no reader off a Lambda: unread, never clean


# ── the chat path (coordinator refinement 2) ───────────────────────────────────────────────────────────────────────────────
def _chat(monkeypatch, history_rows: list | None) -> tuple[Any, dict]:
    from test_draft_custom_safety_pass_6460 import CATALOG, KG, _draft, _lift

    pull = CATALOG["lat_pulldown"]["hevy_template_id_hint"]
    row = CATALOG["bicep_curl_machine"]["hevy_template_id_hint"]
    workouts = [
        {"date": "2026-10-20", "exercises": [{"template_id": pull, "sets": [{"weight_kg": 120 * KG, "reps": 10, "rpe": 8}] * 3}]},
        *[
            {"date": d, "exercises": [{"template_id": row, "sets": [{"weight_kg": 70 * KG, "reps": 12, "rpe": 8}] * 2}]}
            for d in ("2026-11-03", "2026-11-17", "2026-11-26")
        ],
    ]
    real = pr.read

    def read(inputs, target, wk=None):
        return real(SimpleNamespace(pain_history=history_rows) if history_rows is not None else SimpleNamespace(), target, wk)

    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    monkeypatch.setattr(pr, "read", read)
    ir, out = _draft([_lift("lat_pulldown", 120, 3, 8, 12), _lift("bicep_curl_machine", 70, 2, 10, 15)], workouts=workouts)
    return ir, out


def _pull(ir) -> tuple[float, str]:
    b = next(b for b in ir.exercises if b.movement_key == "lat_pulldown")
    return max(s.weight_kg for s in b.sets if s.type != "warmup") / LB, str(b.notes or "")


def test_the_chat_caps_an_authored_lift_back_after_a_pain_exclusion_and_says_so(monkeypatch):
    from test_draft_custom_safety_pass_6460 import CATALOG

    pull = CATALOG["lat_pulldown"]["hevy_template_id_hint"]
    rows = [{"target_date": d, pr.SNAPSHOT_KEY: [pull]} for d in ("2026-11-03", "2026-11-17")]
    ir, out = _chat(monkeypatch, rows)
    lb, note = _pull(ir)
    assert lb <= 120 * 0.9 + 0.5, (lb, note)
    assert "RPE 7" in note and "back after a pain-route pause" in note and "stop the lift" in note, note
    say = out["safety_pass"]["say"]
    assert "back after a pain-route pause" in say and "capped at" in say, say


def test_the_chat_keeps_an_authored_load_when_the_lift_was_only_rotated_or_nothing_is_read(monkeypatch):
    rotated = [{"target_date": d, pr.SNAPSHOT_KEY: []} for d in ("2026-11-03", "2026-11-17")]
    for rows in (rotated, None):
        ir, out = _chat(monkeypatch, rows)
        lb, note = _pull(ir)
        assert abs(lb - 120) < 0.5 and "pain-route" not in note, (rows, lb, note)
        assert "pain-route" not in out["safety_pass"]["say"]
