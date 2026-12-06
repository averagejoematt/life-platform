"""tests/test_real_readiness_inputs_6461.py — every routine writer drafts from the REAL readiness inputs (#6461).

Live finding (2026-11-30 Hevy workflows review, safety-1 / safety-12 / safety-13 / sc-12): the chat `draft`, the nightly
pre-draft and its shadow built `GeneratorInputs` with defaults — recovery yellow, ACWR safe, no 7-day volume, 2 days since the
last workout, no sleep — while the one writer with real inputs (the cron) is switched off. So the fatigue model never saw a red
morning, a red-band day was never excused at a held step, the re-entry variant never fired after a layoff, and stage 1 called a
forward-dated readiness `measured`. `training.generator_inputs` is now THE reader every writer calls.

Every value here is SYNTHETIC (no reading of the owner's data); Whoop rows carry the vendor's field names.

Failing-first on origin/main (with only this module present, unwired): 11 of the 13 tests red there — the writers type the
defaults, `excused_days` has no `red_days`, `red_day` is handed the accessory drop, stage 1 says `measured`. The two that pass on
main are the proposed-library rollback and the pure lower-bound helper. Mutation controls run on the lane (each reds its test):
  (M1) `_generator_inputs` reads nothing again (an empty Reading)              -> test_chat_draft_reads_a_red_short_sleep_morning
  (M2) `build` types the legacy 2 days                                         -> test_a_25_day_gap_drafts_the_re_entry_variant
  (M3) `live_session` stops passing `red_days` to `excused_days`              -> test_a_red_band_exposure_is_excused_in_the_live_draft
  (M4) `red_day` is the accessory drop alone again                             -> test_the_calibration_set_is_skipped_on_a_red_morning
  (M5) `_recovery_tier_and_status` ignores `is_forward_dated`                  -> test_stage_1_labels_a_forward_dated_readiness
  (M6) `tier_for_fatigue` returns the default tier on a failed read            -> test_a_failed_read_is_labelled_and_never_invents_a_value
  (M7) `live_load.excused_days` ignores `red_days`                             -> test_a_red_band_day_is_never_a_failed_exposure_at_a_held_step
  (M8) a morning older than the day before the session stands in              -> test_the_evening_draft_reads_that_mornings_score
"""

from __future__ import annotations

import copy
import json
import os
import pathlib
import sys
from unittest.mock import patch

import pytest

os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

REPO = pathlib.Path(__file__).resolve().parent.parent
for p in (REPO / "lambdas", REPO / "tests", REPO):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from common.pacific_time import shift_day_key  # noqa: E402
from training import (  # noqa: E402
    fatigue_model,
    generator_inputs as gi,
    live_load,
    live_session,
    routine_generator,
    selection_engine as se,
    training_charter as tc,
)

LIB = json.loads((REPO / "config" / "exercise_library.json").read_text())
LIVE_LIB = copy.deepcopy(LIB) | {"status": "approved", "approved_on": "2026-01-02"}
DAY = "2026-10-30"  # the #6378 harness's session day
KG = live_load.KG_PER_LB


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    from health import hr_regime

    monkeypatch.delenv(tc.PRIVATE_ENV_VAR, raising=False)
    monkeypatch.setattr(tc, "_from_s3", lambda key: None)
    monkeypatch.setattr(se, "load_library_failsoft", lambda: LIVE_LIB)
    monkeypatch.setattr(hr_regime, "is_rebaselining", lambda *a, **k: False)
    tc.reset_cache()
    yield
    tc.reset_cache()


# ── synthetic partitions ─────────────────────────────────────────────────────────────────────────────────────────────────
def _whoop(day: str, score: float, sleep: float, hrv: float = 50.0, rhr: float = 60.0) -> dict:
    return {"sk": f"DATE#{day}", "date": day, "recovery_score": score, "sleep_duration_hours": sleep, "hrv": hrv, "resting_heart_rate": rhr}


def _hevy(day: str) -> dict:
    sets = [{"type": "normal", "weight_kg": 40.0, "reps": 8, "rpe": 8}]
    return {
        "sk": f"DATE#{day}#WORKOUT#w{day}",
        "date": day,
        "source_workout_id": f"w{day}",
        "exercises": [{"template_id": "X1", "sets": sets}],
    }


def _world(target: str, *, morning: tuple[float, float] = (20.0, 5.5), gap: int = 2, red_on: tuple[str, ...] = ()) -> dict:
    """A week of Whoop nights (green, sleep over the line) whose newest — the session day's morning — is `morning`; the last
    Hevy workout `gap` days before `target`; `red_on`: earlier red-band mornings."""
    nights = [_whoop(shift_day_key(target, -n), 80.0, 7.5) for n in range(1, 10)]
    nights = [_whoop(r["date"], 20.0, 7.5) if r["date"] in red_on else r for r in nights]
    return {
        "whoop": nights + [_whoop(target, *morning, hrv=40.0, rhr=66.0)],
        "computed_metrics": [{"sk": f"DATE#{shift_day_key(target, -1)}", "acwr_zone": "safe"}],
        "hevy": [_hevy(shift_day_key(target, -gap))],
    }


def _reader(world: dict, calls: list | None = None):
    def read(source: str, start: str, end: str) -> list:
        if calls is not None:
            calls.append(source)
        return [r for r in world.get(source, []) if start <= str(r.get("date") or r["sk"][5:15]) <= end]

    return read


def _boom(*a):
    raise RuntimeError("ddb down")


def _mcp_inputs(world_read, target: str, monkeypatch, **args):
    """The chat path: `mcp.tools_hevy_routine._generator_inputs` over the fixture partitions (the MCP reader patched)."""
    from mcp import core, shared_quantities, tools_hevy_routine as thr

    monkeypatch.setattr(core, "query_source_range", world_read)
    monkeypatch.setattr(shared_quantities, "z2_minutes_7d", lambda d, **k: 120.0)
    return thr._generator_inputs({"target_date": target, **args})


def _assess(inputs) -> dict:
    return fatigue_model.assess(**fatigue_model._assess_inputs(inputs, [], LIVE_LIB))


# ── 1. the chat / nightly path reads the real morning ────────────────────────────────────────────────────────────────
def test_chat_draft_reads_a_red_short_sleep_morning_FAILS_ON_MAIN(monkeypatch):
    """A red-band morning after a short night: the chat path's inputs carry red + the sleep (main: yellow, no sleep), and the
    fatigue model votes strain on BOTH — two signals, a strained day. Every field says where it was read."""
    inputs = _mcp_inputs(_reader(_world(DAY)), DAY, monkeypatch)
    assert inputs.recovery_tier == "red" and inputs.sleep_hours == 5.5 and inputs.days_since_last_workout == 2
    rec = inputs.readiness_inputs
    assert rec["recovery_tier"]["state"] == "measured" and rec["recovery_tier"]["as_of"] == DAY
    assert rec["recovery_tier"]["forward_dated"] is False
    a = _assess(inputs)
    assert {"readiness", "sleep"} <= set(a["strain_signals"]) and a["state"] in ("strained", "overreached"), a["strain_signals"]
    lines = gi.rationale_lines(inputs)
    assert "recovery red band" in lines[0] and "sleep short" in lines[0], lines
    assert not any(ch.isdigit() for ch in lines[0].split("recovery ", 1)[1].split(" band", 1)[0])  # a band, never a score


def test_the_evening_draft_reads_that_mornings_score_and_says_it_is_not_tomorrows(monkeypatch):
    """The 19:00 PT pre-draft drafts TOMORROW: no row for tomorrow's morning exists, so the newest (today's) morning stands in —
    labelled forward-dated, with its own date. A score two mornings old does not stand in (absent; the default is said)."""
    tomorrow = shift_day_key(DAY, 1)
    inputs = _mcp_inputs(_reader(_world(DAY)), tomorrow, monkeypatch)
    rec = inputs.readiness_inputs["recovery_tier"]
    assert inputs.recovery_tier == "red" and rec["forward_dated"] is True and rec["as_of"] == DAY
    assert "not the session morning's" in gi.rationale_lines(inputs)[0]
    stale = _mcp_inputs(_reader(_world(DAY)), shift_day_key(DAY, 2), monkeypatch)
    assert stale.recovery_tier == "yellow" and stale.readiness_inputs["recovery_tier"]["state"] == "absent"
    assert gi.tier_for_fatigue(stale) is None and "yellow default stands" in gi.rationale_lines(stale)[0]


def test_a_green_morning_is_unchanged_control(monkeypatch):
    """Control: a green morning after a full night reads green, and the fatigue model votes no readiness or sleep strain."""
    inputs = _mcp_inputs(_reader(_world(DAY, morning=(85.0, 7.8))), DAY, monkeypatch)
    assert inputs.recovery_tier == "green" and inputs.sleep_hours == 7.8
    assert not {"readiness", "sleep"} & set(_assess(inputs)["strain_signals"])


def test_a_caller_value_wins_and_is_recorded_as_passed(monkeypatch):
    inputs = _mcp_inputs(_reader(_world(DAY)), DAY, monkeypatch, recovery_tier="green")
    assert inputs.recovery_tier == "green" and inputs.readiness_inputs["recovery_tier"]["state"] == "caller_supplied"


def test_a_failed_read_is_labelled_and_never_invents_a_value(monkeypatch):
    """Every read failing: each input is `read_failed`, the generator keeps its conservative defaults, the fatigue model reads
    the tier as UNKNOWN (not the yellow default's 'ok'), and the days since the last workout are None — no re-entry inferred."""
    inputs = _mcp_inputs(_boom, DAY, monkeypatch)
    rec = inputs.readiness_inputs
    for key in ("recovery_tier", "sleep_hours", "acwr_flag", "days_since_last_workout", "volume_7d", "red_days", "steps_by_day"):
        assert rec[key]["state"] == "read_failed", (key, rec[key])
    assert (inputs.recovery_tier, inputs.acwr_flag, inputs.volume_7d, inputs.days_since_last_workout) == ("yellow", "safe", {}, None)
    assert not hasattr(inputs, "sleep_hours") and not hasattr(inputs, "red_days")
    signals = {s["signal"]: s["state"] for s in _assess(inputs)["signals"]}
    assert signals["readiness"] == "unknown" and signals["sleep"] == "unknown", signals


def test_the_cron_and_the_chat_build_the_same_inputs(monkeypatch):
    """One reader, one construction: the cron's `_gather_inputs` and the chat's `_generator_inputs` agree field for field."""
    sys.path.insert(0, str(REPO / "lambdas" / "operational"))
    import hevy_routine_cron_lambda as cron

    read = _reader(_world(DAY, gap=12, red_on=(shift_day_key(DAY, -3),)))
    monkeypatch.setattr(cron, "_read_partition", read)
    monkeypatch.setattr(cron, "_z2_minutes_7d", lambda d: 120.0)
    a, b = cron._gather_inputs(DAY, False), _mcp_inputs(read, DAY, monkeypatch)
    keys = ("recovery_tier", "acwr_flag", "volume_7d", "days_since_last_workout", "sleep_hours", "red_days", "readiness_inputs")
    assert {k: getattr(a, k, None) for k in keys} == {k: getattr(b, k, None) for k in keys}
    assert a.days_since_last_workout == 12 and a.red_days == [shift_day_key(DAY, -3)]


def test_nothing_is_read_while_the_library_is_proposed(monkeypatch):
    """The one-flip rollback: a proposed library reads nothing and builds exactly the pre-#5861 inputs (2 days, yellow)."""
    monkeypatch.setattr(se, "load_library_failsoft", lambda: LIB | {"status": "proposed"})
    inputs = _mcp_inputs(lambda *a: pytest.fail("no read while proposed"), DAY, monkeypatch)
    assert (inputs.recovery_tier, inputs.days_since_last_workout) == ("yellow", gi.LEGACY_DAYS_SINCE)
    assert not hasattr(inputs, "readiness_inputs") and gi.rationale_lines(inputs) == []


# ── 2. re-entry after a real layoff ──────────────────────────────────────────────────────────────────────────────────────
def _generate(inputs, logged_tid: str | None = None):
    """The #6378 harness's record (25 sessions, a shoulders+arms morning next); `logged_tid`: one exercise of that template
    logged on the record's last day, so the live draft holds an exposure of it."""
    from test_re_entry_role_6378 import _rows

    rows = _rows(0)
    if logged_tid:
        sets = [{"type": "normal", "weight_kg": 20.0, "reps": 10, "rpe": 9}]
        rows[-1] = {**rows[-1], "exercises": list(rows[-1]["exercises"]) + [{"template_id": logged_tid, "sets": sets}]}
    inputs.block_workouts, inputs.deload_records, inputs.disruption_records = rows, [], []
    inputs.fitness_batteries, inputs.rotation_rows = [], []
    with (
        patch.object(routine_generator, "_load_note_indexes", return_value=({}, {}, {}, {})),
        patch("training.full_body_session._carry_stride", return_value=None),
    ):
        return routine_generator.generate_routines(inputs)


def test_a_25_day_gap_drafts_the_re_entry_variant_FAILS_ON_MAIN(monkeypatch):
    """A 25-day gap read from the record: the generator's re-entry variant fires (main typed 2 days: it never did). Control: a
    2-day gap drafts ideal + floor only. The rationale says what the gap was read from. #6502 (owner ruling 2026-12-02, the ONE
    layoff ladder): this was a 12-day gap against the retired 7-day trigger; 12 days is now the ladder's hold rung (the same
    load at RPE <= 8, no re-entry variant), so the specimen moved to the re-entry rung and 12 days is a second control."""
    layoff = _generate(_mcp_inputs(_reader(_world(DAY, morning=(85.0, 7.8), gap=25)), DAY, monkeypatch))
    assert [r.variant for r in layoff] == ["ideal", "floor", "re_entry"], [r.variant for r in layoff]
    assert any("days since the last logged workout 25" in ln for ln in layoff[0].rationale), layoff[0].rationale[:4]
    assert layoff[0].inputs_snapshot["readiness_inputs"]["days_since_last_workout"]["as_of"] == shift_day_key(DAY, -25)
    recent = _generate(_mcp_inputs(_reader(_world(DAY, morning=(85.0, 7.8), gap=2)), DAY, monkeypatch))
    assert [r.variant for r in recent] == ["ideal", "floor"]
    hold = _generate(_mcp_inputs(_reader(_world(DAY, morning=(85.0, 7.8), gap=12)), DAY, monkeypatch))
    assert [r.variant for r in hold] == ["ideal", "floor"]  # the hold rung: no re-entry variant


def test_no_workout_in_the_window_is_a_measured_lower_bound():
    days, st = gi.days_since_last_workout([], DAY)
    assert days == gi.gap_window_days() and st["lower_bound"] is True and st["state"] == "measured"
    assert gi.days_since_last_workout(None, DAY) == (None, {"state": "read_failed", "detail": "the hevy read failed"})
    walk_only = [{"date": shift_day_key(DAY, -1), "exercises": [{"template_id": "W", "sets": []}]}]  # no set logged: not a workout
    assert gi.days_since_last_workout(walk_only + [_hevy(shift_day_key(DAY, -5))], DAY)[0] == 5


# ── 3. a red-band morning is excused at a held step (safety-13) ──────────────────────────────────────────────────────────
def _rows(*tops):
    out = []
    for i, (lb, reps, rpe) in enumerate(tops):
        out.append({"date": shift_day_key(DAY, -7 * (i + 1)), "role": "r", "sets": [{"kg": lb * KG, "reps": reps, "rpe": rpe}]})
    return out


def test_a_red_band_day_is_never_a_failed_exposure_at_a_held_step():
    """The engine's own step up (60 -> 65 after a topped 60 x 6) and the first exposure at 65 ground out at RPE 10: a too-heavy
    step, reverted (control). The same set on a red-band morning is the morning's, not the load's: it holds."""
    rows = _rows((65, 4, 10.0), (60, 6, 8.0))
    assert live_load.decide(rows, 4, 6, "dumbbell", target_rpe=8)["mode"] == "down"  # control: nothing excused
    excused = live_load.excused_days(None, {"T": rows}, red_days=[rows[0]["date"], "2000-01-01"])
    assert excused == [rows[0]["date"]]  # only an exposure date is excused
    assert live_load.decide(rows, 4, 6, "dumbbell", target_rpe=8, excused=set(excused))["mode"] == "hold"
    assert live_load.excused_days(None, {"T": rows}) == []  # control: no red days, no deload -> nothing excused


def test_a_red_band_exposure_is_excused_in_the_live_draft_FAILS_ON_MAIN(monkeypatch):
    """The wire: the reader's red-band mornings reach the live draft's `excused_days` (main: only a deload record did)."""
    from test_re_entry_role_6378 import _rows as block

    inputs = _mcp_inputs(_reader(_world(DAY, morning=(85.0, 7.8))), DAY, monkeypatch)
    served = _generate(inputs)[0]
    cat = routine_generator._load_json("movement_catalog.json")["movements"]
    tid = next(
        str(cat[b.movement_key]["hevy_template_id_hint"])
        for b in served.exercises
        if (cat.get(b.movement_key) or {}).get("hevy_template_id_hint")
    )
    red = str(block(0)[-1]["date"])[:10]
    inputs.red_days = [red]
    mark = _generate(inputs, tid)[0].inputs_snapshot["session_prescription"][live_session.MARK]
    assert red in [r["date"] for rows in mark["hist"].values() for r in rows]  # the exposure is in the draft's history
    assert red in mark["excused_days"], (red, mark["excused_days"])
    inputs.red_days = []
    assert red not in _generate(inputs, tid)[0].inputs_snapshot["session_prescription"][live_session.MARK]["excused_days"]  # control


def test_the_calibration_set_is_skipped_on_a_red_morning_FAILS_ON_MAIN(monkeypatch):
    """`rpe_calibration` never marks a calibration set on a red day; the draft handed it the accessory drop (never true under
    live). A red-band morning now skips every eligible lift with 'a red day'; a green one never does."""
    from training import rpe_calibration

    def skipped(morning):
        ideal = _generate(_mcp_inputs(_reader(_world(DAY, morning=morning)), DAY, monkeypatch))[0]
        return set((ideal.inputs_snapshot.get(rpe_calibration.SNAPSHOT_KEY) or {}).get("skipped", {}).values())

    red, green = skipped((20.0, 7.8)), skipped((85.0, 7.8))
    assert red == {"a red day"}, red
    assert "a red day" not in green, green


# ── 4. stage 1 labels a forward-dated readiness (sc-12) ──────────────────────────────────────────────────────────────────
def test_stage_1_labels_a_forward_dated_readiness_FAILS_ON_MAIN():
    from training.plan_engine import FORWARD_DATED, MEASURED, input_status

    from mcp.tools_plan import _recovery_tier_and_status

    fwd = {"readiness_score": 30, "date": "2026-11-30", "requested_date": "2026-12-01", "is_forward_dated": True}
    fwd["staleness_warning"] = "No data exists for the requested date (2026-12-01) yet."
    tier, st = _recovery_tier_and_status(fwd, input_status(MEASURED), input_status)
    assert tier == "red" and st["state"] == FORWARD_DATED and st["as_of"] == "2026-11-30" and "2026-12-01" in st["detail"]
    same = {**fwd, "date": "2026-12-01", "is_forward_dated": False}  # control: the requested day's own score
    assert _recovery_tier_and_status(same, input_status(MEASURED), input_status)[1]["state"] == MEASURED
