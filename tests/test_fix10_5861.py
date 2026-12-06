"""#5861 fix round 10 — the ninth red team's conditions, as OUTCOMES on synthetic athletes, each with a must-fail control in the
same test. Synthetic profiles only (`tests/fixtures/sample_week_stress_profiles_fix10_5861.json` holds the ninth red team's eight,
ported). The load rule's decline athletes live in tests/test_consolidation_5861.py (`test_a_real_decline_steps_down_within_two_exposures`).

  * 2  a pain-flagged lift never steps up (the discomfort "lift" scope held nothing);
  * 3  an unreviewed movement is never a pain route (Banded Row UPS, defaulted all-low joint stress);
  * 4  one joint rule: a flag holds or routes every lift loading its joint at moderate+, the muscle keeps a route;
  * 5  the priority setting moves the week, the slump trim spares them (the served aims: tests/test_fix11_5861.py);
  * 6  one set-credit table (overhead press -> side delts, no hip-thrust quads, no leg-curl calves, rated secondaries);
  * 8  `same_role`: a new untitled session is not ignored for older titled rows; heavy rows never leak into the volume band;
  * 9  (fix round 11: the refill and the short-week rotation became the one spend step — tests/test_fix11_5861.py);
  * 10 the hard conditioning dose on the freest morning; no template slot over the 3-set cap;
  * the ninth red team's surviving mutant M3: indirect delt credit removed (M5's second lift is gone with the mechanism).
"""

from __future__ import annotations

import pathlib
import sys
from unittest.mock import patch

REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "lambdas"), str(REPO / "scripts"), str(REPO / "deploy")):
    if p not in sys.path:
        sys.path.insert(0, p)

import sample_weeks_5861 as sw  # noqa: E402
from training import live_load, live_pain, live_program, live_settings, live_volume  # noqa: E402

FIXTURES = REPO / "tests" / "fixtures"
PROFILES = sw.load_profiles()
FIX9 = sw.load_profiles(FIXTURES / "sample_week_stress_profiles_fix9_5861.json")
FIX10 = sw.load_profiles(FIXTURES / "sample_week_stress_profiles_fix10_5861.json")
KG = 0.45359237


def _week(prof: dict, patches: dict | None = None, settings: dict | None = None) -> dict:
    with patch.dict(sw.SETTINGS, settings or {}):
        world = sw.build_world(prof, "approved")
        ps_ = [patch.object(m, a, v) for (m, a), v in (patches or {}).items()]
        for p in ps_:
            p.start()
        try:
            week = sw.generate_week(prof, "approved", world)
        finally:
            for p in ps_:
                p.stop()
    return {"world": world, "week": week, "hard": sw.hard_sets_by_muscle(week, world["lib"], world["catalog"]["movements"])}


def _lines(w: dict) -> list[str]:
    return [ln for s in w["week"]["sessions"] for ln in list(s["rationale"]) + list(s.get("live_fit") or [])]


def _ups(w: dict) -> list[str]:
    return [ln for ln in _lines(w) if ln.startswith("load (live): ") and " — up: " in ln]


# ── 2. a pain-flagged lift holds its load ────────────────────────────────────────────────────────────────────────────────────
def test_a_pain_flagged_lift_never_steps_up():
    """The ninth red team (n1): bench with 'shoulder a bit achy 2/10' was served 'Heavier: 6 reps reached'. Every lift the pain
    rule keeps holds its load. Control: the hold dropped from the load decision -> the flagged bench steps up again."""
    w = _week(FIX9["n1_one_morning_knee_shoulder"])
    assert any(ln.startswith("load (live): Bench Press (Barbell)") and " — hold: shoulder flag" in ln for ln in _lines(w))
    assert not any("Bench Press (Barbell)" in ln for ln in _ups(w))
    decide = live_load.decide
    unheld = {(live_load, "decide"): lambda *a, **k: decide(*a, **(k | {"hold": None}))}
    off = _week(FIX9["n1_one_morning_knee_shoulder"], unheld)
    # #6468 RE-PIN (owner ruling 6, 2026-11-30): PINNED_BEFORE_6468 was "the flagged bench steps up again" — on ONE topped
    # session, the retired step. Off, the bench now waits on the gain rule's second session (the flag no longer names the hold).
    assert any(ln.startswith("load (live): Bench Press (Barbell)") and " — hold: the top once" in ln for ln in _lines(off))
    one = {(live_load, "earned"): lambda r, hi, t: live_load.topped(r[0], hi, t)}  # mutation: the retired one-exposure step
    assert any("Bench Press (Barbell)" in ln for ln in _ups(_week(FIX9["n1_one_morning_knee_shoulder"], unheld | one)))


# ── 3. unreviewed movements never enter a pain route ─────────────────────────────────────────────────────────────────────────
def test_an_unreviewed_movement_is_never_a_pain_route():
    """The ninth red team (n6): 'Banded Row UPS' — custom, unreviewed, joint stress defaulted to all-low — was the sharp-shoulder
    route for the overhead press (owner ruling 16: missing data never masquerades as suitability). Every route the pain rule
    serves is a REVIEWED movement. Control: the review check off -> the defaulted row is served again."""
    w = _week(FIX9["n6_garage_sharp_shoulder"])
    lib, cat = w["world"]["lib"], w["world"]["catalog"]["movements"]
    keys = {x["key"] for s in w["week"]["sessions"] for x in s["lifts"]}
    assert "banded_row_ups" not in keys
    routed = [ln.split(" -> ", 1)[1].split(" — ")[0] for ln in _lines(w) if ln.startswith("swapped (live): ") and " flag on " in ln]
    by_title = {(cat.get(k) or {}).get("title"): k for k in cat}
    assert routed and all(live_pain.reviewed(sw._lib_entry(lib, cat, by_title[t])) for t in routed if t in by_title)
    off = _week(FIX9["n6_garage_sharp_shoulder"], {(live_pain, "reviewed"): lambda entry: True})
    assert "banded_row_ups" in {x["key"] for s in off["week"]["sessions"] for x in s["lifts"]}


# ── 4. one joint rule ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_joint_flag_reaches_every_lift_loading_that_joint_and_the_muscle_keeps_a_route():
    """The ninth red team (r5): hip 4/10 on the split squat removed every squat while the deadlift (hip stress HIGH) stepped up.
    No lift loading the flagged joint at moderate or more steps up. Fix round 11 (the tenth red team: the same flag then left
    quads 0 and glutes 0 in a garage): a STATED score routes only the provoking lift — the squat and the deadlift stay, held at
    RPE <= 8 with the stop line, and quads, glutes and hamstrings keep hard sets. Controls: the flag scoped to the flagged lift
    alone -> the deadlift steps up again; the old reach (pattern group + HIGH stress routed) -> no deadlift, fewer quad sets."""
    w = _week(FIX10["r5_garage_hip_knee"])
    lib, cat = w["world"]["lib"], w["world"]["catalog"]["movements"]
    by_title = {(cat.get(k) or {}).get("title"): k for k in cat}
    for ln in _ups(w):
        title = ln[len("load (live): ") :].rsplit(" — ", 1)[0].rsplit(" ", 2)[0]
        assert live_program._stress(sw._lib_entry(lib, cat, by_title.get(title, "")), "hip") < 1, ln
    held = {x["key"]: x for s in w["week"]["sessions"] if s["role"] == "lower_heavy" for x in s["lifts"]}
    assert "deadlift_barbell" in held and "stop the lift" in held["deadlift_barbell"]["hevy_note"]
    assert all(w["hard"].get(m, 0) > 0 for m in ("hamstrings", "quadriceps", "glutes")), w["hard"]
    real = live_pain.hit

    def wide(entry, e, flags, ctx):  # control: the round-10 reach (a stated score routes the group and HIGH stress too)
        return real(entry, e, [f | {"severity": None} for f in flags], ctx)

    old = _week(FIX10["r5_garage_hip_knee"], {(live_pain, "hit"): wide})
    assert "deadlift_barbell" not in {x["key"] for s in old["week"]["sessions"] for x in s["lifts"]}
    assert old["hard"].get("quadriceps", 0) < w["hard"].get("quadriceps", 0)
    lift_only = {(live_pain, "scope"): lambda flag, light, tid: "lift"}
    off = _week(FIX10["r5_garage_hip_knee"], lift_only)
    # #6468 RE-PIN (owner ruling 6): PINNED_BEFORE_6468 was "the deadlift steps up again" on one topped session (retired); the
    # flag scoped away, the deadlift now waits on the gain rule's second session instead of the hip flag.
    assert any(ln.startswith("load (live): Deadlift (Barbell)") and " — hold: the top once" in ln for ln in _lines(off))
    one = {(live_load, "earned"): lambda r, hi, t: live_load.topped(r[0], hi, t)}  # mutation: the retired one-exposure step
    assert any("Deadlift (Barbell)" in ln for ln in _ups(_week(FIX10["r5_garage_hip_knee"], lift_only | one)))


def test_the_low_back_is_the_spinal_load_case_of_the_one_joint_rule():
    """No separate spine rule: a flag on the spine routes every lift loading it HIGH (squat, deadlift, RDL, bent-over row) and
    holds the moderate ones, by the same `live_pain.hit` as every joint. Control: a HIGH-stress lift of another pattern under a
    pattern-group-only reach stays unrouted."""
    f = {"movement_id": "x", "joints": ["spinal_load"], "group": "squat", "tier": "avoid", "scope": "joint", "severity": None}
    ctx = {"idx": {"to_lib": {}}}
    deadlift = {"pattern": "hinge", "joint_stress": {"spinal_load": "high"}}
    db_rdl = {"pattern": "hinge", "joint_stress": {"spinal_load": "moderate"}}
    row = {"pattern": "horizontal_pull", "joint_stress": {"spinal_load": "high"}}
    assert live_pain.hit(deadlift, {}, [f], ctx)[0] == "avoid" and live_pain.hit(row, {}, [f], ctx)[0] == "avoid"
    assert live_pain.hit(db_rdl, {}, [f], ctx)[0] == "hold"
    assert live_pain.hit({"pattern": "curl", "joint_stress": {"spinal_load": "low"}}, {}, [f], ctx) is None
    assert live_pain.hit(deadlift, {}, [f | {"scope": "lift"}], ctx) is None  # control: the old pattern-only reach misses it
    # fix round 11: a STATED score routes only the provoking lift — the deadlift and the row hold (RPE 8, the stop line)
    assert (
        live_pain.hit(deadlift, {}, [f | {"severity": 6.0}], ctx)[0] == "hold"
        and live_pain.hit(row, {}, [f | {"severity": 6.0}], ctx)[0] == "hold"
    )
    assert live_pain.hit(deadlift, {}, [f | {"severity": 6.0, "sharp": True}], ctx)[0] == "avoid"  # sharp stays conservative


# ── 5. priority muscles bite (the served-week outcomes: tests/test_fix11_5861.py) ────────────────────────────────────────────
def test_changing_the_priority_setting_changes_the_served_week():
    """The ninth red team: naming back + glutes as the priority changed nothing (73 sets, identical counts). Control: the same
    setting -> the same week."""
    # #6459 re-pin (owner ruling 2026-12-02, "abs win"): the full week's ab dose now takes this profile's free minutes before a
    # priority aim, so the priority setting is shown on the same week with the ab dose off — the minutes it leaves
    z = {"abs_direct_sets_per_week": 0}
    base = _week(PROFILES["a_large_deficit_experienced"], settings=z)
    other = _week(PROFILES["a_large_deficit_experienced"], settings=z | {"priority_muscles": ["back", "glutes"]})
    assert other["hard"] != base["hard"]
    same = _week(PROFILES["a_large_deficit_experienced"], settings=z | {"priority_muscles": ["chest", "quadriceps"]})
    assert same["hard"] == base["hard"]


def test_the_slump_trim_takes_non_priority_accessories_first():
    rx = {
        "exposures": [
            {"kind": "accessory", "movement_key": "chest_fly", "sets": [{}] * 3},
            {"kind": "accessory", "movement_key": "curl", "sets": [{}] * 3},
        ]
    }
    live_load.slump_trim(rx, {"chest_fly"})
    assert [len(e["sets"]) for e in rx["exposures"]] == [3, 2]
    rx["exposures"][0]["sets"] = [{}] * 3
    live_load.slump_trim(rx)  # control: no priority keys -> the priority fly is trimmed too
    assert len(rx["exposures"][0]["sets"]) == 2


# ── 6. one set-credit table ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_one_set_credit_table():
    """The ninth red team: the overhead press gave side delts 0 (doc 0.5), hip thrusts credited quadriceps, leg curls calves, the
    leaning split squat no glutes, the cossack no adductors. Kills the red team's M3 (indirect delt credit removed). Control:
    the table's delt credit emptied -> the press credits no side delt and a row no rear delt."""
    lib = sw.load_library() if hasattr(sw, "load_library") else None
    import json

    lib = lib or json.loads((REPO / "config" / "exercise_library.json").read_text())
    mv = lib["movements"]
    c = lambda mid: live_volume.credits(mv[mid])  # noqa: E731
    assert c("overhead_press_barbell").get("side_delts") == 0.5 and "abs" not in c("overhead_press_barbell")
    assert c("seated_row_machine").get("rear_delts") == 0.5 and c("bench_press_barbell").get("front_delts") == 0.5
    assert "quadriceps" not in c("hip_thrust_barbell") and "quadriceps" not in c("glute_bridge")
    assert "calves" not in c("seated_leg_curl") and "calves" not in c("lying_leg_curl_machine")
    assert c("leaning_bulgarian_split_squats").get("glutes") == 0.5 and c("db_cossack_squats").get("glutes") == 0.5
    table = live_settings.HEURISTICS["set_credit"]["value"]
    with patch.dict(live_settings.HEURISTICS["set_credit"], {"value": table | {"delt": {}}}):  # control
        assert not c("overhead_press_barbell").get("side_delts") and not c("seated_row_machine").get("rear_delts")


# ── 8. same_role ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_same_role_prefers_the_newest_rows_and_never_leaks_heavy_rows_into_the_volume_band():
    """The ninth red team: role-less titles on new sessions were ignored for 56 days in favour of older titled rows (progression
    frozen on stale data), and a heavy row at 6 reps sat inside the volume band's 'two under' slack (190 lb held 7 weeks on 8-12).
    Control: the old rule (titled rows only, band floor - 2) -> the stale titled row and the leaked heavy row."""
    row = lambda d, role, reps, kg=100.0: {"date": d, "role": role, "sets": [{"kg": kg, "reps": reps, "rpe": 8.0}]}  # noqa: E731
    rows = [row("2026-11-10", "", 9), row("2026-11-03", "lower_volume", 8), row("2026-10-27", "", 6, 120.0)]
    # fix round 14 (B2): an untitled row takes its role from its CONTENT (`live_load.content_role`, in `history`) — the band
    # test let a heavy day read the volume day's set; a row still role-less is no named role's reference
    got = live_load.same_role(rows, "lower_volume", "2026-11-14", 8, 12)
    assert [r["date"] for r in got] == ["2026-11-03"]
    assert live_load.same_role(rows, "lower_heavy", "2026-11-14", 4, 6) == []
    typed = [rows[0] | {"role": "lower_volume"}, rows[1], rows[2] | {"role": "lower_heavy"}]  # what content assigns them
    assert [r["date"] for r in live_load.same_role(typed, "lower_volume", "2026-11-14", 8, 12)] == ["2026-11-10", "2026-11-03"]
    assert [r["date"] for r in live_load.same_role(typed, "lower_heavy", "2026-11-14", 4, 6)] == ["2026-10-27"]
    any_role = live_load.same_role(rows, "", "2026-11-14", 8, 12)  # the any-role read keeps the band (the heavy row out)
    assert [r["date"] for r in any_role] == ["2026-11-10"]

    def old(rows, role, target_date, lo, hi):  # control: fix round 9's rule
        same = [r for r in rows if role and r["role"] == role]
        return same or [r for r in rows if not r["role"] and lo - 2 <= r["sets"][0]["reps"] <= max(hi, lo)]

    assert [r["date"] for r in old(rows, "lower_volume", "2026-11-14", 8, 12)] == ["2026-11-03"]
    assert "2026-10-27" in [r["date"] for r in old([rows[0], rows[2]], "", "2026-11-14", 8, 12)]


# ── 9. pain-week time and short-week memory: the one spend step, tests/test_fix11_5861.py ─────────────────────────────────────
# ── 10. conditioning and the slot cap ────────────────────────────────────────────────────────────────────────────────────────
def test_the_hard_conditioning_dose_sits_on_the_freest_morning_and_no_slot_runs_past_three_sets():
    """The ninth red team: the dose was squeezed to 12-16 min on the one morning without room while another had 20 free minutes,
    and calf slots ran at 4 sets against the engine's own 3-set cap. Control: the morning load ignored -> the template host;
    the cap lifted -> a 4-set slot."""
    prof = PROFILES["a_large_deficit_experienced"]
    w = _week(prof, settings={"session_cap_includes_cardio": True})
    cat, lib = w["world"]["catalog"]["movements"], w["world"]["lib"]
    plan = live_volume.week_plan(cat, lib, 5)
    host = live_volume.conditioning_host(plan)
    assert host == plan["host"] and host not in ("lower_heavy", "upper_heavy")  # never heavy lower nor the morning before it
    hard = {s["role"] for s in w["week"]["sessions"] if s["cardio"].get("kind") in live_program.HARD_KINDS}
    assert hard <= {host}
    with patch.object(live_volume, "plan_minutes", lambda rows: 0.0):
        assert live_volume._host(plan["week"], plan["rows"]) == "shoulders_arms"  # control: the tie -> the template host
    assert max(x["working_sets"] for s in w["week"]["sessions"] for x in s["lifts"] if x["tag"].startswith("accessory:")) <= 3
    with patch.dict(live_settings.HEURISTICS["slot_max_sets"], {"value": 9}):
        assert max(r["sets"] for r in live_volume.week_plan(cat, lib, 5)["rows"] if r["kind"] == "accessory") > 3


# ── 7. the notes: no blocking lint problem on any live week ─────────────────────────────────────────────────────────────────
def test_no_live_note_carries_a_blocking_lint_problem():
    """The live note changes (one load rule, the R3 line, the load clauses) never trip the blocking note lint (L1 banned jargon,
    L6/L12 the session line). Control: a load clause written with the load-model jargon ('band') -> L1."""
    w = _week(PROFILES["a_large_deficit_experienced"])
    assert sw.lint_problems(w["week"]) == []
    decide = live_load.decide

    def jargon(*a, **k):
        d = decide(*a, **k)
        return d | {"mode": "down", "clause": "Lighter today: one band lower."} if d else d

    off = _week(PROFILES["a_large_deficit_experienced"], {(live_load, "decide"): jargon})
    assert any(" L1 " in p or p.startswith("L1") or "L1" in p for p in sw.lint_problems(off["week"]))
