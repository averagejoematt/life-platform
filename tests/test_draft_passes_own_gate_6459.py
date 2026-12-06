"""tests/test_draft_passes_own_gate_6459.py — the engine's draft passes its own commit gate BY CONSTRUCTION (#6459).

2026-11-16 .. 11-30 (verified review findings ux-1 / sc-8): on about ten of eleven nights the engine's own draft was refused by
its own commit gate or departed from stage 1, and the chat rebuilt the routine. The refusal classes, each reproduced here on a
SYNTHETIC week shaped like the evidence (no reading of the owner's data):

  * the side/rear-delt band one set short after a live trim (`WEEK_COMMITMENT side_rear_delt_band`, 13 against [14, 18]);
  * the kettlebell slot removed by the live plan (`WEEK_COMMITMENT kettlebell`);
  * a recorded phase pick that cycles back onto the phase before (`WEEK_COMMITMENT rotation`, "held at a phase boundary").

Every assertion reads the GATE's own record (`week_commitments.week_record` / `commit_refusal`), never a restatement. Each
fix has its must-fail control. Plus the trims (`fit_sets`, `time_fit`) never take a stamped set, while a genuinely over-budget
morning still trims what is not stamped; and the nightly pre-draft's dry-run commit check (`mcp/predraft_commit_check.py`).
"""

from __future__ import annotations

import contextlib
import copy
import os
import pathlib
import sys
from types import SimpleNamespace as NS

import pytest

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "lambdas")):
    if p not in sys.path:
        sys.path.insert(0, p)

from training import (  # noqa: E402
    commit_binding,
    live_commitments as lc,
    live_volume,
    program_structure as ps,
    selection_engine as se,
    variant_rotation as vr,
    week_commitments as wc,
    week_floors,
)
from training.routine_generator import _load_json  # noqa: E402
from training.routine_ir import ExerciseBlock, RoutineSpec, Set  # noqa: E402

CAT = _load_json("movement_catalog.json")["movements"]
DAY = "2026-03-11"  # a synthetic program day: block 2, week 10 (phase 2's first week)
POS = {"week": 10, "block": 2}


def _rotation(role: str) -> dict:
    return vr.for_session({**POS, "session_role": role, "date": DAY}, CAT, read=False)


def _rx(role: str) -> dict:
    return ps.session_prescription_for_role(role, catalog_movements=CAT, accessory_variants=_rotation(role)["variants"])


def _committed(role: str, keys: list[tuple[str, int]], day: str) -> NS:
    """A routine committed this program week (the shape `week_commitments.week_days` reads)."""
    return NS(
        routine_id=f"synthetic-{role}",
        target_date=day,
        status="active",
        source_action="cron_generated",
        variant="ideal",
        hevy_pushed_at=f"{day}T12:00:00Z",
        inputs_snapshot={"calendar": {**POS, "session_role": role}},
        exercises=[NS(movement_key=k, sets=[NS(type="normal") for _ in range(n)]) for k, n in keys],
    )


def _keys(role: str) -> list[tuple[str, int]]:
    return [(e["movement_key"], len(e["sets"])) for e in _rx(role)["exposures"] if e.get("movement_key")]


def _ctx(routines: list) -> dict:
    lib = se.load_library_failsoft() or week_floors.library() or {}
    return {
        "target_date": DAY,
        "catalog": CAT,
        "lib": lib,
        "idx": se.key_index(lib, CAT),
        "overlay": None,
        "week_routines": (routines, None),
    }


def _shim(role: str, out: dict) -> NS:
    """This morning's draft as the commit gate reads one: its rotation record, its calendar and its exercises."""
    ex = [
        NS(movement_key=e["movement_key"], sets=[NS(type="normal") for _ in e["sets"]]) for e in out["exposures"] if e.get("movement_key")
    ]
    snap = {"rotation": _rotation(role), "calendar": {**POS, "session_role": role}}
    return NS(
        routine_id="synthetic-draft", target_date=DAY, variant="ideal", source_action="cron_generated", inputs_snapshot=snap, exercises=ex
    )


def _verdict(role: str, out: dict, routines: list) -> dict:
    """The commit gate's own verdict on this morning as drafted — `commit_refusal` itself, the week read through its lister."""
    hit = wc.commit_refusal(_shim(role, out), lambda msg, **kw: {"error": msg, **kw}, lister=lambda a, b: list(routines))
    return {"verdict": "pass", "blocking": [], "lines": []} if hit is None else {"verdict": "fail", **hit["detail"]}


def _sets(out: dict, key: str) -> int:
    return next((len(e["sets"]) for e in out["exposures"] if e.get("movement_key") == key), 0)


# ── the band: one set short after a live trim (evidence 11-16, 11-22, 11-23, 11-25, 11-30) ──────────────────────────────
def _band_week() -> tuple[dict, dict, list]:
    """upper_heavy, the week's last band morning: shoulders+arms (6) and upper volume (3) committed; the live pass took one
    lateral-raise set (3 -> 2), so the week reads 13 against [14, 18] — the shape of the 11-25 and 11-30 refusals."""
    routines = [
        _committed("shoulders_arms", _keys("shoulders_arms"), "2026-03-08"),
        _committed("upper_volume", _keys("upper_volume"), "2026-03-09"),
        _committed("lower_volume", _keys("lower_volume"), "2026-03-10"),
    ]
    rx = _rx("upper_heavy")
    out = copy.deepcopy(rx)
    lat = next(e for e in out["exposures"] if e.get("movement_key") == "lateral_raise_machine")
    lat["sets"] = lat["sets"][:2]
    return rx, out, routines


def test_band_short_after_a_trim_is_refused_by_the_gate_as_drafted():
    """The failing-first reproduction: the morning as the live pass left it is refused by the gate's own record."""
    _rx_, out, routines = _band_week()
    rec = _verdict("upper_heavy", out, routines)
    assert rec["verdict"] == "fail" and "side_rear_delt_band" in rec["blocking"], rec["lines"]


def test_band_short_after_a_trim_is_held_by_the_generator_and_the_gate_passes():
    rx, out, routines = _band_week()
    lines = lc.hold(out, rx, _rotation("upper_heavy"), _ctx(routines))
    assert _sets(out, "lateral_raise_machine") == 3, lines
    assert any(ln.startswith("commitment (live): Lateral Raise") for ln in lines), lines
    rec = _verdict("upper_heavy", out, routines)
    assert rec["verdict"] == "pass", rec["lines"]
    # the stamp: neither band member may be trimmed now — the week sits at the band's floor
    stamps = {e["movement_key"]: e.get(lc.PROTECT) for e in out["exposures"]}
    assert stamps["lateral_raise_machine"] == 3 and stamps["db_rear_delt_rows"] == 2, stamps


def test_control_a_week_with_band_to_spare_is_not_grown_and_its_sets_may_go():
    """Control: the committed shoulders+arms day carried an extra rear-delt set (17 with this morning) — nothing is grown, and
    the stamp lets the trims take what the band can spare (the whole point of a minimal stamp: no over-protection)."""
    rx, out, routines = _band_week()
    routines[0] = _committed("shoulders_arms", _keys("shoulders_arms") + [("face_pull", 3)], "2026-03-08")
    lines = lc.hold(out, rx, _rotation("upper_heavy"), _ctx(routines))
    assert _sets(out, "lateral_raise_machine") == 2 and not lines, lines
    stamps = {e["movement_key"]: e.get(lc.PROTECT) for e in out["exposures"]}
    assert not stamps.get("lateral_raise_machine") or stamps["lateral_raise_machine"] < 2 or not stamps.get("db_rear_delt_rows"), stamps
    assert _verdict("upper_heavy", out, routines)["verdict"] == "pass"


def test_owner_ruling_band_wins_the_plans_surplus_step_never_takes_a_band_set_at_the_floor():
    """Owner 2026-11-29 ('Band wins, 19 is fine'): `allows` now reads the GATE's band reading (`week_commitments.band_row`)."""
    rows = [{"key": k, "sets": n} for k, n in _keys("shoulders_arms") + _keys("upper_volume") + _keys("upper_heavy")]
    lat = next(r for r in rows if r["key"] == "lateral_raise_machine")
    assert wc.band_row(rows)["member_sets"] == [14]
    assert not lc.allows(lat, rows, 1)
    curl = next(r for r in rows if r["key"] == "bicep_curl_cable")
    assert lc.allows(curl, rows, 2), "a slot that does not move the band may give"


# ── the kettlebell slot: removed by the live plan (evidence 11-17, 11-24) ──────────────────────────────────────────────
def _kb_week() -> tuple[dict, dict, list]:
    routines = [
        _committed("shoulders_arms", _keys("shoulders_arms"), "2026-03-08"),
        _committed("upper_volume", _keys("upper_volume"), "2026-03-09"),
    ]
    rx = _rx("lower_volume")
    out = copy.deepcopy(rx)
    out["exposures"] = [e for e in out["exposures"] if not live_volume._kb_slot(e)]  # what `live_volume.apply` does
    return rx, out, routines


def test_kb_slot_removed_by_the_live_plan_is_refused_by_the_gate_as_drafted():
    _rx_, out, routines = _kb_week()
    assert week_floors.library_status(data=week_floors.library()) == week_floors.LIBRARY_APPROVED, "the kettlebell switch is armed"
    rec = _verdict("lower_volume", out, routines)
    assert "kettlebell" in rec["blocking"], rec["lines"]


def test_kb_slot_the_week_commitment_needs_is_kept_at_its_template_place():
    rx, out, routines = _kb_week()
    lines = lc.hold(out, rx, _rotation("lower_volume"), _ctx(routines))
    keys = [e.get("movement_key") for e in out["exposures"]]
    assert "kettlebell_deadlift" in keys, lines
    template = [e.get("movement_key") for e in rx["exposures"]]
    assert keys == [k for k in template if k in keys], "restored at its own place in the template"
    assert any("kettlebell" in ln for ln in lines), lines
    kb = next(e for e in out["exposures"] if e.get("movement_key") == "kettlebell_deadlift")
    assert kb.get(lc.PROTECT) == len(kb["sets"]) and kb.get("live_kept") == ["kettlebell"]
    assert "kettlebell" not in _verdict("lower_volume", out, routines)["blocking"]


def test_control_a_week_with_a_kettlebell_elsewhere_keeps_the_plans_removal():
    """Control: when another committed day already carries a kettlebell movement the commitment is met — the live plan's
    removal (owner rulings #2/#6/#7) stands and nothing is restored."""
    rx, out, routines = _kb_week()
    routines.append(_committed("upper_heavy", _keys("upper_heavy") + [("kettlebell_deadlift", 2)], "2026-03-10"))
    lines = lc.hold(out, rx, _rotation("lower_volume"), _ctx(routines))
    assert "kettlebell_deadlift" not in [e.get("movement_key") for e in out["exposures"]] and not lines, lines


def test_a_fatigue_reduced_band_member_is_not_grown_back_and_the_check_calls_it_sanctioned(no_week):
    """#6461 made readiness real: a strained read's own set reduction is sanctioned. A band member the fatigue model reduced
    (`live_reduced`) is never grown back by the hold, and the pre-draft's commit check records the band refusal that reduction
    causes under `sanctioned` — committable, no alarm. Control: the same shortfall with no fatigue mark is a failure."""
    from mcp import predraft_commit_check as pcc

    rx, out, routines = _band_week()
    for e in out["exposures"]:
        if e.get("movement_key") in ("lateral_raise_machine", "db_rear_delt_rows"):
            e["live_reduced"] = 1  # what `for_live_draft` stamps after the fatigue model takes a set
    lc.hold(out, rx, _rotation("upper_heavy"), _ctx(routines))
    assert _sets(out, "lateral_raise_machine") == 2, "a sanctioned fatigue reduction is never grown back"
    ir = _shim("upper_heavy", out)
    ir.version, ir.inputs_snapshot["load_floors"] = 1, {"status": "applied", "movements": {}}
    ir.inputs_snapshot["session_prescription"] = {"exposures": out["exposures"]}
    rec = pcc.check(ir)
    assert rec["committable_unchanged"] is True and rec["sanctioned"] and not rec["codes"], rec
    for e in ir.inputs_snapshot["session_prescription"]["exposures"]:
        e.pop("live_reduced", None)
    assert "WEEK_COMMITMENT" in pcc.check(ir)["codes"], "control: without the fatigue mark the same shortfall fails"


def test_a_deload_day_is_not_held_and_says_so():
    rx, out, routines = _kb_week()
    out["deload"] = True
    lines = lc.hold(out, rx, _rotation("lower_volume"), _ctx(routines))
    assert lines and "deload" in lines[0] and "kettlebell_deadlift" not in [e.get("movement_key") for e in out["exposures"]]


# ── the trims never take a stamped set; an over-budget morning still trims what is not stamped ─────────────────────────
def _stamped_morning() -> dict:
    rx, out, routines = _band_week()
    lc.hold(out, rx, _rotation("upper_heavy"), _ctx(routines))
    return out


def test_the_set_ceiling_trims_unstamped_sets_first_and_never_a_stamped_one():
    out = _stamped_morning()
    total = sum(len(e["sets"]) for e in out["exposures"])
    lib = se.load_library_failsoft() or {}
    live_volume.fit_sets(out, total - 3, CAT, lib, {})
    assert _sets(out, "lateral_raise_machine") == 3 and _sets(out, "db_rear_delt_rows") == 2
    assert sum(len(e["sets"]) for e in out["exposures"]) <= total - 3, "the over-budget morning still met its ceiling"


def test_control_without_the_stamp_the_same_ceiling_takes_a_band_set():
    """Control: the same morning with the stamps removed — the one trim order reaches a band member, which is exactly the
    pre-#6459 refusal (so the stamp, not the order, is what holds the week)."""
    out = _stamped_morning()
    for e in out["exposures"]:
        e.pop(lc.PROTECT, None)
    total = sum(len(e["sets"]) for e in out["exposures"])
    lib = se.load_library_failsoft() or {}
    live_volume.fit_sets(out, total - 3, CAT, lib, {})
    assert _sets(out, "lateral_raise_machine") + _sets(out, "db_rear_delt_rows") < 5


def _blocks(out: dict) -> list:
    return [
        ExerciseBlock(movement_key=e["movement_key"], sets=[Set(type="normal", reps=10) for _ in e["sets"]], rest_seconds=90)
        for e in out["exposures"]
    ]


def test_the_time_fit_never_takes_a_stamped_set(monkeypatch):
    from training import session_shape

    out = _stamped_morning()
    blocks = _blocks(out)
    monkeypatch.setattr(session_shape, "routine_minutes", lambda bl, mv: {"lifting_minutes": 3 * sum(len(b.sets) for b in bl)})
    cap = 3 * (sum(len(b.sets) for b in blocks) - 3)
    live_volume.time_fit(blocks, out, CAT, cap)
    by = {b.movement_key: len(b.sets) for b in blocks}
    assert by.get("lateral_raise_machine") == 3 and by.get("db_rear_delt_rows") == 2, by
    assert 3 * sum(by.values()) <= cap


# ── rotation: a recorded phase pick that cycles back (the 2026-12-01 lower_volume.machine_crunch shape) ─────────────────
def _cycled_rows(slot_id: str, variant: str) -> list[dict]:
    return [{"sk": vr.ledger_sk(2, slot_id), "block": 2, "phase_1": {"variant": variant}, "phase_2": {"variant": variant}}]


def test_a_ledger_pick_that_repeats_the_phase_before_is_rotated_and_the_rotation_row_passes():
    slot_id = "lower_volume.machine_crunch"
    base = vr.for_session({**POS, "session_role": "lower_volume", "date": DAY}, CAT, rows=[])
    slot = next(s for s in base["slots"] if s["slot_id"] == slot_id)
    assert len(slot["pool"]) >= 2, "the fixture needs a pool with another member"
    held = slot["pool"][1]
    rot = vr.for_session({**POS, "session_role": "lower_volume", "date": DAY}, CAT, rows=_cycled_rows(slot_id, held))
    s = next(x for x in rot["slots"] if x["slot_id"] == slot_id)
    assert s["previous"] == held and s["variant"] != held, s
    assert "repeats the phase before" in str(s.get("note")), s
    assert wc.rotation_problem(rot) is None


def test_control_a_one_member_pool_still_holds(monkeypatch):
    """Control: with no other member the recorded hold stands (and the gate itself accepts a one-member pool)."""
    slot_id = "lower_volume.machine_crunch"
    real = vr.seed_pool
    monkeypatch.setattr(vr, "seed_pool", lambda inc, cat, **k: (lambda r: r | {"pool": r["pool"][:1]})(real(inc, cat, **k)))
    only = next(
        s for s in vr.for_session({**POS, "session_role": "lower_volume", "date": DAY}, CAT, rows=[])["slots"] if s["slot_id"] == slot_id
    )
    rot = vr.for_session({**POS, "session_role": "lower_volume", "date": DAY}, CAT, rows=_cycled_rows(slot_id, only["pool"][0]))
    s = next(x for x in rot["slots"] if x["slot_id"] == slot_id)
    assert s["variant"] == s["previous"] == only["pool"][0] and s["source"] == "ledger", s
    assert wc.rotation_problem(rot) is None


# ── the nightly pre-draft's dry-run commit check ────────────────────────────────────────────────────────────────────
def _ir(**snap) -> RoutineSpec:
    return RoutineSpec(
        routine_id="synthetic-pre-draft",
        target_date=DAY,
        archetype="upper",
        version=4,
        exercises=[
            ExerciseBlock(movement_key="lateral_raise_machine", sets=[Set(weight_kg=9.0, reps=12, rep_range_start=12, rep_range_end=15)])
        ],
        inputs_snapshot={"load_floors": {"status": "applied", "movements": {}}, **snap},
    )


@pytest.fixture
def no_week(monkeypatch):
    monkeypatch.setattr(wc, "_routines_around", lambda day, lister: [])


def test_commit_check_clean_draft_is_committable_unchanged(no_week):
    from mcp import predraft_commit_check as pcc

    rec = pcc.check(_ir())
    assert rec["committable_unchanged"] is True and not rec["reasons"] and not rec["degraded"], rec


def test_commit_check_names_each_refusal_class(no_week):
    from mcp import predraft_commit_check as pcc

    floor = {"status": "applied", "movements": {"lateral_raise_machine": {"status": "applied", "floor_kg": 11.0}}}
    assert pcc.check(_ir(load_floors=floor))["codes"] == ["SUBTRACT_ONLY_VIOLATION"]
    veto = {"verdicts": [{"critic": "joints_tendons", "verdict": "veto", "reason": "synthetic"}]}
    assert "CRITIC_VETO" in pcc.check(_ir(critics=veto))["codes"]
    dropped = {"plan_conformance": {"missing": [{"movement_key": "kettlebell_deadlift", "draft_line": None}]}}
    assert pcc.check(_ir(critics=dropped))["codes"] == [pcc.STAGE1_DEPARTURE]
    named = {"plan_conformance": {"missing": [{"movement_key": "x", "draft_line": "swapped (live): X -> Y — equipment"}]}}
    assert pcc.check(_ir(critics=named))["committable_unchanged"] is True, "a departure the engine names is not silent"
    rx, out, _r = _band_week()
    week_ir = lc._draft(out["exposures"], lc._counts(out["exposures"]), out, _rotation("upper_heavy"), DAY)
    week_ir.routine_id, week_ir.version, week_ir.inputs_snapshot["load_floors"] = (
        "synthetic-week",
        1,
        {"status": "applied", "movements": {}},
    )
    assert "WEEK_COMMITMENT" in pcc.check(week_ir)["codes"], "no committed routines: the plan for the rest, 13 against [14, 18]"


def test_commit_check_unknown_is_never_a_pass(no_week, monkeypatch):
    from mcp import predraft_commit_check as pcc

    def boom(ir):
        raise RuntimeError("synthetic")

    monkeypatch.setattr(pcc, "CHECKS", pcc.CHECKS[:-1] + (("stage_1", boom),))
    rec = pcc.check(_ir())
    assert rec["committable_unchanged"] is None and rec["degraded"], rec
    assert pcc.emf_line(rec, {"Job": "nightly_predraft"}) is None


def test_commit_check_metric_is_1_only_when_not_committable():
    import json

    from mcp import predraft_commit_check as pcc

    dim = {"Job": "nightly_predraft"}
    bad = json.loads(pcc.emf_line({"committable_unchanged": False, "codes": ["WEEK_COMMITMENT"]}, dim))
    good = json.loads(pcc.emf_line({"committable_unchanged": True, "codes": []}, dim))
    assert (bad[pcc.METRIC], good[pcc.METRIC]) == (1, 0)
    assert bad["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "LifePlatform/HevyRoutine" and bad["Job"] == "nightly_predraft"


def test_commit_check_stamp_keeps_the_red_team_binding(monkeypatch):
    """The verdict lands on the marker as the next version; the binding hashes what the compiler pushes, not the snapshot."""
    from training import routine_repo

    from mcp import predraft_commit_check as pcc

    puts = []
    monkeypatch.setattr(routine_repo, "put_versioned", lambda ir: puts.append(ir) or ir)
    ir = _ir(nightly_predraft={"role": "primary"})
    before = commit_binding.content_hash(ir)
    pcc.stamp(ir, {"committable_unchanged": True}, "nightly_predraft")
    assert puts and int(ir.version) == 5 and ir.inputs_snapshot["nightly_predraft"]["commit_check"] == {"committable_unchanged": True}
    assert commit_binding.content_hash(ir) == before


def test_cdk_alarm_reads_the_metric_the_check_emits():
    import ast

    from mcp import predraft_commit_check as pcc

    tree = ast.parse((REPO / "cdk" / "stacks" / "mcp_stack.py").read_text(encoding="utf-8"))
    alarms = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and getattr(n.func, "attr", "") == "Alarm"
        and any(k.arg == "alarm_name" and getattr(k.value, "value", None) == pcc.ALARM for k in n.keywords)
    ]
    assert len(alarms) == 1
    src = ast.unparse(alarms[0])
    assert f"metric_name='{pcc.METRIC}'" in src and "'Job': 'nightly_predraft'" in src and "NOT_BREACHING" in src


# ── the CI fixture: every synthetic profile's engine drafts pass the commit gate UNMODIFIED for a full simulated week ────────
def _gate_offenders(week: dict) -> list[tuple[str, str, str]]:
    """Every commit refusal on each morning's routine as drafted, the week read as committed so far (the drafts before it):
    (profile, what refused — a week commitment id, SUBTRACT_ONLY_VIOLATION or STATION_SUPERSET, the message)."""
    from training import superset_stations

    from mcp import predraft_commit_check as pcc
    from mcp.hevy_prescription_gate import prescription_gate, refusal_message

    def err(msg, **kw):
        return {"error": msg, **kw}

    out = []
    committed = week["committed"]
    for i, ir in enumerate(committed):
        earlier = committed[:i]
        where = f"{ir.target_date} {ir.inputs_snapshot['calendar']['session_role']}"
        week_hit = wc.commit_refusal(ir, err, lister=lambda a, b, e=earlier: list(e))
        blocking = (week_hit or {}).get("detail", {}).get("blocking") or []
        if pcc.fatigue_sanctioned(ir, blocking, earlier):  # #6461: a strained read's own set reduction is sanctioned, never a failure
            blocking = [c for c in blocking if c != "side_rear_delt_band"]
        out += [(week["profile"], c, f"{where}: {week_hit['error'][:240]}") for c in blocking]
        floors = refusal_message(prescription_gate(ir, history_index={}, weight_index={}))
        out += [(week["profile"], "SUBTRACT_ONLY_VIOLATION", f"{where}: {floors[:240]}")] if floors else []
        station = superset_stations.commit_refusal(ir, err)
        out += [(week["profile"], "STATION_SUPERSET", f"{where}: {station['error'][:240]}")] if station else []
    return out


_SHORT = (
    "a 4-morning week: the gate counts the template of the role the week skips (shoulders+arms, never served) and ruling 3 holds"
    " a short week's delts at MEV — the hold does not run on a short week; the gate's short-week model is a follow-up"
)
KNOWN = {
    ("b_shoulder_flag_low_recovery", "free_weight_compounds"): (
        "the profile's shoulder pain flag routes every free-weight press (the pain rule wins; the gate has no pain exemption) — "
        "the pre-draft's commit check names the refusal; the chat records the departure"
    ),
    ("b_shoulder_flag_low_recovery", "kettlebell"): "a strained day introduces no movement new to him (fix round 12) — "
    "the synthetic athlete never logged a kettlebell",
    ("f_high_fatigue_poor_sleep", "kettlebell"): "a strained day introduces no movement new to him (fix round 12) — "
    "the synthetic athlete never logged a kettlebell",
    ("d_stalled_anchor_adherence_dip", "side_rear_delt_band"): _SHORT,
    ("e_short_week", "side_rear_delt_band"): _SHORT,
}
"""The refusals the generator CANNOT avoid by construction without breaking a higher rule, each named (#6459 PR body). The
test below fails on any refusal outside this list AND on an entry that no longer refuses (the list may only shrink)."""


def _synthetic_weeks(patches: dict | None = None) -> dict:
    sys.path.insert(0, str(REPO / "scripts"))
    from unittest.mock import patch

    import sample_weeks_5861 as sw

    out = {}
    for name, prof in sw.load_profiles().items():
        world = sw.build_world(prof, "approved")
        with contextlib.ExitStack() as stack:
            for (mod, attr), repl in (patches or {}).items():
                stack.enter_context(patch.object(mod, attr, repl))
            out[name] = sw.generate_week(prof, "approved", world)
    return out


@pytest.fixture(scope="module")
def synthetic_weeks() -> dict:
    return _synthetic_weeks()


def test_every_synthetic_profiles_engine_drafts_pass_the_commit_gate_unmodified_for_a_full_week(synthetic_weeks):
    offenders = [o for week in synthetic_weeks.values() for o in _gate_offenders(week)]
    assert all(week["committed"] for week in synthetic_weeks.values())
    unexpected = [f"{p} {c} {m}" for p, c, m in offenders if (p, c) not in KNOWN]
    assert not unexpected, "\n".join(unexpected)
    stale = sorted(set(KNOWN) - {(p, c) for p, c, _m in offenders})
    assert not stale, f"no longer refused — remove from KNOWN: {stale}"


def test_mutation_control_without_the_hold_a_synthetic_week_is_refused():
    """Must-fail control: the same weeks drafted with the three construction points switched off — the hold, the plan's
    kettlebell slot (`kb_slot_needed`) and the band guard on the press trade (`allows`) — the gate refuses at least one
    morning (the pre-#6459 engine), so the fixture above can fail (it is not green by construction of the harness)."""
    weeks = _synthetic_weeks(
        {(lc, "hold"): lambda *a, **k: [], (lc, "kb_slot_needed"): lambda lib: False, (lc, "allows"): lambda r, rows, n: True}
    )
    offenders = [o for week in weeks.values() for o in _gate_offenders(week) if (o[0], o[1]) not in KNOWN]
    assert offenders, "the harness never exercises a refusal — the fixture would be green whatever the generator did"


def test_every_engine_working_load_sits_at_or_over_the_floor_the_gate_applies(synthetic_weeks):
    """The subtract-only class (evidence 11-17, 11-18, 11-25): the gate reuses the engine's own floor audit (`load_floors`, the
    live load model's decision written onto the row it reads), so every drafted working load clears it by construction —
    checked on every synthetic morning. Must-fail control: one working set taken a step under its floor is refused."""
    from mcp.hevy_prescription_gate import prescription_gate

    checked = 0
    for week in synthetic_weeks.values():
        for ir in week["committed"]:
            gate = prescription_gate(ir, history_index={}, weight_index={})
            assert gate["verdict"] in ("clean", "skipped"), (ir.target_date, gate.get("audit"))
            checked += int(gate["load_floors"].get("status") == "applied")
    assert checked, "no morning carried an applied floor audit — the check above would be vacuous"
    ir = next(
        copy.deepcopy(r)
        for w in synthetic_weeks.values()
        for r in w["committed"]
        if any((m or {}).get("floor_kg") for m in ((r.inputs_snapshot or {}).get("load_floors") or {}).get("movements", {}).values())
    )
    rows = ir.inputs_snapshot["load_floors"]["movements"]
    b = next(b for b in ir.exercises if (rows.get(b.movement_key) or {}).get("floor_kg"))
    top = next(s for s in b.sets if s.type != "warmup")
    top.weight_kg = float(rows[b.movement_key]["floor_kg"]) * 0.8
    assert prescription_gate(ir, history_index={}, weight_index={})["verdict"] == "refuse"


# ── the chat path honours the live model's sanctioned step-down (owner rulings R2/R2a, 2026-11-29) ───────────────────────
STEP_DAY = "2026-03-12"
RAMP_KG, STEPPED_KG = 18.1437, 17.0097  # synthetic: a 40 lb ramp floor, the live model's 37.5 lb grind step-down


def _engine_row(mode: str = "down") -> NS:
    """The same date's engine draft, its floor row as `live_load.set_loads` writes it (the shape of the 12-02 upper-heavy row)."""
    d = {"mode": mode, "kg": STEPPED_KG, "why": "two hard sessions at this load, reps not improving", "last": {"kg": RAMP_KG}}
    row = {"floor_kg": STEPPED_KG, "live_load": d}
    return NS(
        routine_id="synthetic-engine",
        source_action="cron_generated",
        variant="ideal",
        target_date=STEP_DAY,
        inputs_snapshot={"calendar": {"session_role": "upper_heavy"}, "load_floors": {"movements": {"db_rear_delt_rows": row}}},
    )


def _chat_draft(kg: float) -> RoutineSpec:
    sets = [Set(weight_kg=kg, reps=12, rep_range_start=8, rep_range_end=15) for _ in range(2)]
    return RoutineSpec(
        routine_id="synthetic-chat",
        target_date=STEP_DAY,
        archetype="upper",
        source_action="draft_custom",
        exercises=[ExerciseBlock(movement_key="db_rear_delt_rows", sets=sets, rationale_tag="accessory:horizontal_pull:accessory")],
        inputs_snapshot={"calendar": {"session_role": "upper_heavy"}},
    )


@pytest.fixture
def ramp_floor(monkeypatch):
    """The ramp floor at 40 lb for the lift (the v0.3 rule off, the floor function answering the 12-02 number)."""
    from training import routine_generator, routine_repo

    from mcp import hevy_prescription_gate as hpg

    monkeypatch.setattr(hpg, "v03_load_rule", lambda *a, **k: None)
    monkeypatch.setattr(routine_generator, "prescription_floor", lambda *a, **k: {"status": "ok", "floor_kg": RAMP_KG, "best_kg": RAMP_KG})
    engine: list = [_engine_row()]
    monkeypatch.setattr(routine_repo, "list_by_date_range", lambda a, b, *x, **k: list(engine))
    return engine


def _gate(ir):
    from mcp.hevy_prescription_gate import prescription_gate

    return prescription_gate(ir, history_index={}, weight_index={STEP_DAY: 283.0})


def test_a_chat_draft_carrying_the_engines_sanctioned_step_down_commits(ramp_floor):
    """Failing-first (origin/main refuses it: the 2026-12-02 upper-heavy shape — the engine stepped DB Rear Delt Rows down for
    two grinding sessions, R2a, and the chat path's recomputed ramp floor refused that load as SUBTRACT_ONLY)."""
    gate = _gate(_chat_draft(STEPPED_KG))
    assert gate["verdict"] == "clean", gate["audit"]
    row = gate["load_floors"]["movements"]["db_rear_delt_rows"]
    assert row["floor_kg"] == STEPPED_KG and "sanctioned step-down" in row["sanctioned_step_down"]["reason"]
    assert row["sanctioned_step_down"]["ramp_floor_kg"] == RAMP_KG


def test_control_an_unsanctioned_load_under_the_floor_is_still_refused(ramp_floor):
    assert _gate(_chat_draft(15.0))["verdict"] == "refuse", "under the sanctioned load too"
    ramp_floor[:] = [_engine_row(mode="hold")]  # the engine HELD the lift: nothing is sanctioned under the ramp floor
    assert _gate(_chat_draft(STEPPED_KG))["verdict"] == "refuse"
    ramp_floor[:] = []  # no engine draft that day
    assert _gate(_chat_draft(STEPPED_KG))["verdict"] == "refuse"


def test_the_generator_records_the_same_predicate_on_its_row():
    from training import live_load

    row = _engine_row().inputs_snapshot["load_floors"]["movements"]["db_rear_delt_rows"]
    step = live_load.sanctioned_step_down(row)
    assert step["kg"] == STEPPED_KG and step["from_kg"] == RAMP_KG
    assert live_load.sanctioned_step_down({"live_load": {"mode": "up", "kg": 20.0}}) is None
