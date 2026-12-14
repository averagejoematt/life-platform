"""tests/test_hevy_walk_line_5758.py — the Hevy note's ONE walk line when steps are behind (#5758, owner ruling 2026-12-10).

The ruling: when the day's steps are behind, the drafted routine's Hevy note carries one short walk line
(`Walk: ~‹n› min today to close the step gap.`). What this holds:
  * the line's minutes are the plan's gap-closing walk (`step_gap_walk.plan` -> `steps_nudge.walk_minutes`), never a
    number of the note's own;
  * it appears only when that offer's state is `walk`, and is ABSENT on an on-track day, an unknown day, a lower-leg hold
    on the steps ramp (a strain flag or a standing constraint), the owner's deload record, and a sick day logged on the day;
  * stage 2 (`plan_stage2_run._Run.record`) — the one step the nightly pre-draft and a chat draft both run before commit —
    places it as the session block's third line, once (a re-run or the narration pass never stacks it), and takes it off
    when the day is no longer behind;
  * the block still splits, keeps its low-energy sync, compiles, and lints clean (L3 admits one walk line in its grammar;
    a second one, or one off the grammar, is named — the mutation controls).

Synthetic fixtures only (step counts derived from the charter floor, no reading of the owner's data); no clock is read.
"""

from __future__ import annotations

import os
import sys
from dataclasses import asdict
from pathlib import Path

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")

ROOT = Path(__file__).resolve().parent.parent
for _p in (str(ROOT / "lambdas"), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from coach import critics  # noqa: E402
from common.pacific_time import shift_day_key  # noqa: E402
from training import (  # noqa: E402
    hevy_note_grammar as g,
    hevy_note_lint as lint,
    session_block,
    step_gap_walk as sgw,
    steps_nudge,
)
from training.hevy_compiler import to_create_body  # noqa: E402
from training.routine_ir import ExerciseBlock, RoutineSpec, Set  # noqa: E402
from training.routine_title import format_why_note  # noqa: E402
from training.training_charter import charter_value  # noqa: E402

DATE = "2026-11-12"  # a synthetic Thursday
FLOOR = int(charter_value("steps.floor"))
LOW, HIGH = FLOOR // 2, 2 * FLOOR
LIFTING_SESSION = {"source": "session_sequence", "prescription": {"anchors": ["squat"]}}
OFF_SESSION = {"source": "session_sequence", "prescription": None}
LB = 0.45359237
BLOCK2 = "Upper volume · RPE 8–9 on big lifts\nLow energy → first 2 lifts + easy cardio."


def _window(counts):
    n = len(counts)
    return {"days": [{"date": shift_day_key(DATE, -(n - i)), "steps": c, "degraded": None} for i, c in enumerate(counts)]}


PATTERN = ["lift", "lift", "off"] * 4 + ["lift", "lift"]
WINDOW = _window([LOW if k == "lift" else HIGH for k in PATTERN])
HEVY = [
    {"date": d["date"], "exercises": [{"title": "Squat (Barbell)", "sets": [{"weight_kg": 80, "reps": 8, "type": "normal"}]}]}
    for d, k in zip(WINDOW["days"], PATTERN)
    if k == "lift"
]


def _block(held_by=(), session=LIFTING_SESSION, sick=(), target=FLOOR):
    ramp = {"state": "holding" if held_by else "at_floor", "today_target": target, "floor": FLOOR, "date": DATE, "held_by": list(held_by)}
    block = {"date": DATE, "steps_ramp": ramp, "session": session}
    if sick:
        block["deload_recommendation"] = {"event_signals": {"sources": {"sick_days": {"state": "measured", "dates": list(sick)}}}}
    sgw.attach(block, WINDOW, HEVY)
    return block


def _ir():
    lift = ExerciseBlock(
        movement_key="incline_db_press",
        sets=[Set(type="warmup", weight_kg=50 * LB, reps=8)]
        + [Set(weight_kg=80 * LB, rep_range_start=8, rep_range_end=12) for _ in range(3)],
        notes="RPE 8–9\nBreathe out on the press.",
        skill_tier=2,
        rationale_tag="anchor:incline_db_press",
    )
    row = ExerciseBlock(
        movement_key="db_row",
        sets=[Set(weight_kg=90 * LB, rep_range_start=8, rep_range_end=12) for _ in range(3)],
        notes="RPE 8–9\nBreathe out on the pull.",
        skill_tier=2,
        rationale_tag="anchor:db_row",
    )
    ride = ExerciseBlock(movement_key="cycling", sets=[Set(duration_seconds=1800)], notes="Recumbent · L11 · RPE 4–5 (full sentences)")
    ir = RoutineSpec(
        routine_id="fixture-5758",
        target_date=DATE,
        archetype="upper",
        source_action="draft",
        inputs_snapshot={"calendar": {"session_role": "upper_volume"}},
        exercises=[lift, row, ride],
    )
    session_block.place_on_first(ir, band=[8, 9])  # the draft path's own placement (`_apply_recovery_adaptation`)
    return ir


def _stage2(ir, block, passes=1):
    """Stage 2's `_Run.record` over quiet deterministic critics (nothing to change), as the pre-draft runs it model-paused."""
    from mcp import plan_stage2_run

    quiet = {"numbers": {}, "flags": [], "unknown": [], "violations": []}

    def build(draft):
        return {cid: {**quiet, "critic": cid} for cid in critics.CRITIC_IDS}

    run = plan_stage2_run._Run.__new__(plan_stage2_run._Run)
    run.ir, run.build, run.target_date, run.overrides, run.recorder = ir, build, DATE, [], lambda *a: "synthetic"
    run.stale_caps = {}
    run.draft_exercises = [asdict(e) for e in ir.exercises]
    run.draft = critics.draft_summary(ir)
    run.packets = build(run.draft)
    run.floors = None
    verdicts = critics.run_critics(run.packets, run.draft, invoke=None, model_allowed=False, model_paused_reason="synthetic")
    rec = run.record(verdicts, False, "synthetic", block)
    for _ in range(passes - 1):  # the narration pass: restore the draft, re-apply the verdicts
        run.restore()
        rec = run.record(verdicts, True, None, block)
    return rec


def _block_lines(ir):
    return session_block.split(ir.exercises[0].notes)[0].split("\n")


def _expected_minutes():
    offer = sgw.plan(DATE, ramp={"today_target": FLOOR, "floor": FLOOR}, window=WINDOW, session=LIFTING_SESSION, hevy_rows=HEVY)
    assert offer["state"] == sgw.WALK
    return offer["walk_minutes"]


# ── the line and its source ─────────────────────────────────────────────────────


def test_the_line_is_one_short_line_with_no_banned_word():
    line = g.walk_line(25)
    assert line == "Walk: ~25 min today to close the step gap."
    assert g.WALK_LINE_RE.match(line) and len(line) <= g.LINE_MAX_CHARS and g.phone_lines(line) <= 2
    import re

    assert [lab for p, lab, case in g.BANNED if re.search(p, line, 0 if case else re.I)] == []
    assert g.walk_line(0) is None and g.walk_line(None) is None and g.walk_line("x") is None


def test_the_minutes_are_the_plans_gap_closing_walk():
    block = _block()
    offer = block["steps_ramp"]["walk_to_close_gap"]
    assert offer["state"] == sgw.WALK and offer["walk_minutes"] == steps_nudge.walk_minutes(FLOOR - LOW)
    assert offer["hevy_note"] == {"line": g.walk_line(offer["walk_minutes"]), "withheld_by": None}
    assert sgw.note_line(block) == f"Walk: ~{_expected_minutes()} min today to close the step gap."


def test_absent_when_the_day_is_not_behind():
    on_track = _block(session=OFF_SESSION)  # off days average over the floor: no gap
    assert on_track["steps_ramp"]["walk_to_close_gap"]["state"] == sgw.ON_TRACK
    assert (
        sgw.note_line(on_track) is None
        and on_track["steps_ramp"]["walk_to_close_gap"]["hevy_note"]["withheld_by"] == "offer_state:on_track"
    )
    unknown = _block(target=None)
    assert sgw.note_line(unknown) is None
    assert unknown["steps_ramp"]["walk_to_close_gap"]["hevy_note"]["withheld_by"] == "offer_state:unknown"
    assert sgw.note_line({}) is None and sgw.note_line({"steps_ramp": {}}) is None


def test_absent_when_the_ramp_holds_walking_or_the_day():
    for cause, why in (
        ("strain_flag:calf", "walking_held:strain_flag:calf"),
        ("standing_constraint:knee_entry", "walking_held:standing_constraint:knee_entry"),
        ("deload_record:2026-11-10", "day_held:deload_record:2026-11-10"),
    ):
        block = _block(held_by=[cause])
        offer = block["steps_ramp"]["walk_to_close_gap"]
        assert offer["state"] == sgw.WALK, "the projection still sees a gap; the hold is what withholds the line"
        assert sgw.note_line(block) is None and offer["hevy_note"]["withheld_by"] == why


def test_absent_on_a_sick_day_logged_on_the_day_and_present_when_the_sick_day_was_earlier():
    sick = _block(sick=[DATE])
    assert sgw.note_line(sick) is None and sick["steps_ramp"]["walk_to_close_gap"]["hevy_note"]["withheld_by"] == f"sick_day:{DATE}"
    earlier = _block(sick=[shift_day_key(DATE, -3)])
    assert sgw.note_line(earlier) == g.walk_line(_expected_minutes())


# ── stage 2 places it: the one step both draft paths run before commit ─────────


def test_stage_2_puts_the_walk_line_on_the_session_block_when_steps_are_behind():
    ir = _ir()
    assert _block_lines(ir) == BLOCK2.split("\n")
    rec = _stage2(ir, _block())
    want = g.walk_line(_expected_minutes())
    assert _block_lines(ir) == BLOCK2.split("\n") + [want]
    assert rec["steps_walk"]["hevy_note"]["line"] == want  # the stored record says what the note carries
    # exercise 1's own note is unchanged below the block
    assert session_block.split(ir.exercises[0].notes)[1] == "Breathe out on the press."


def test_stage_2_leaves_no_walk_line_on_every_absent_day():
    for block in (_block(session=OFF_SESSION), _block(held_by=["strain_flag:calf"]), _block(sick=[DATE]), {}):
        ir = _ir()
        _stage2(ir, block)
        assert _block_lines(ir) == BLOCK2.split("\n"), block.get("steps_ramp", {}).get("held_by")


def test_a_rerun_never_stacks_and_a_closed_gap_takes_the_line_off():
    ir = _ir()
    _stage2(ir, _block(), passes=2)  # deterministic pass + narration pass
    walks = [ln for ln in ir.exercises[0].notes.split("\n") if g.is_walk_line(ln)]
    assert len(walks) == 1
    _stage2(ir, _block())  # a second stage-2 run on the same routine
    assert [ln for ln in ir.exercises[0].notes.split("\n") if g.is_walk_line(ln)] == walks
    _stage2(ir, _block(session=OFF_SESSION))  # the next run finds the day on track
    assert not any(g.is_walk_line(ln) for ln in ir.exercises[0].notes.split("\n"))


def test_the_block_with_its_walk_line_splits_syncs_compiles_and_lints_clean():
    ir = _ir()
    _stage2(ir, _block())
    note = ir.exercises[0].notes
    block, own = session_block.split(note)
    assert block.split("\n")[2] == g.walk_line(_expected_minutes()) and own == "Breathe out on the press."
    # the low-energy sync keeps the walk line (a critic drop of the ride turns line 2 to the no-cardio form elsewhere)
    assert session_block.sync_low_energy(ir) is False and session_block.split(ir.exercises[0].notes)[0] == block
    # the compiler prints the block once (no separate WHY line) and the linter reads it clean
    why = session_block.why_note_for(ir, format_why_note(ir))
    assert why == ""
    body = to_create_body(ir, lambda k: "T-" + k, why_note=why)
    wire = body["routine"]["exercises"][0]["notes"]
    assert wire.startswith(block + "\n\n")
    l3 = [p for p in lint.lint_wire(body, ir).problems if p.rule in ("L3", "L7")]
    assert l3 == [], [p.message for p in l3]


# ── L3: one walk line, in its grammar (the mutation controls) ───────────────────


def _l3(extra):
    return [p.message for p in lint._block_rule_problems(extra)]


def test_lint_admits_one_walk_line_and_names_every_break():
    good = g.walk_line(20)
    assert _l3([]) == [] and _l3([good]) == []
    assert any("2 walk lines" in m for m in _l3([good, g.walk_line(30)]))
    assert any("off the grammar" in m for m in _l3(["Walk: ~20 minutes to hit the floor."]))
    assert any("more than the standard's lines" in m for m in _l3(["Drink water."]))
    assert any("right after the low-energy line" in m for m in _l3(["Drink water.", good]))
    assert any("in-session load rule" in m for m in _l3(["Top reps at RPE 7 or less → +10 lb on later sets; 7.5–8.5 → +5 lb."]))
