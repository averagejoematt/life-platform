"""tests/test_gym_stations_6392.py — a superset holds at most ONE fixed gym station, so an equipment clash unpairs (#6392).

Owner-endorsed rule (2026-11-29, commercial gym): fixed stations are the cable stack, any machine, any bench, any rack or
barbell station; dumbbells, kettlebells, bands and bodyweight are portable and travel to the partner's station. Two
movements on the same cable stack are one station, and a cable movement that itself uses a bench at the stack shares it.
The stations come from `config/exercise_library.json` `equipment` lists (one portable table, unknown token = fixed). The
rule only ever UNPAIRS — each member keeps or gets back its own rest — and never adds a pair (owner ruling 2026-11-14,
#5811: no pair without his approval).

Must-pass cases (the issue's): 11-29 lateral_raise_machine + chest_supported_reverse_fly_dumbbell -> unpaired;
bicep_curl_cable + a free-standing dumbbell triceps extension -> stays paired; 11-18 seated_incline_curl_dumbbell + triceps_rope_pushdown
-> unpaired (he split this one himself in the gym).

Owner correction 2026-12-06 (#6014 station pass, library 0.4.3): the issue's "keep" case named the dumbbell kickback, which the
library listed as dumbbell-only. He runs it braced on a bench, was served it with the cable curl on 11-29 and 12-06, and
swapped it for a cable movement both times. The kickback now names its bench, so that pair UNPAIRS; the keep case is the
free-standing dumbbell triceps extension, which travels to the stack.

Mutation controls, run on the lane: (M1) make `gym_stations.clash` return None -> the unpair cases red; (M2) treat an
unknown token as portable -> the fail-safe test reds; (M3) drop the subset rule (any two non-empty stations clash) -> the
same-stack and the bench-at-the-stack tests red.
"""

from __future__ import annotations

import copy
import json
import os
import pathlib
import sys

os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

_REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO / "lambdas"))

from training import (  # noqa: E402
    gym_stations as gs,  # noqa: E402
    live_volume,
    program_structure,
    session_shape,
)

LIB = json.loads((_REPO / "config" / "exercise_library.json").read_text())
CATALOG = json.loads((_REPO / "config" / "movement_catalog.json").read_text())["movements"]

# (first slot member, second slot member) as the rotation served them
LATERAL_1129 = ("lateral_raise_machine", "chest_supported_reverse_fly_dumbbell")
CURLS_KEEP = ("bicep_curl_cable", "triceps_extension_dumbbell")
CURLS_1206 = ("bicep_curl_cable", "triceps_kickback_dumbbell")
CURLS_1118 = ("seated_incline_curl_dumbbell", "triceps_rope_pushdown")
SLOTS = {LATERAL_1129: ("db_lateral_raise", "reverse_pec_deck"), CURLS_KEEP: ("db_curl", "cable_tricep_pushdown")}
SLOTS[CURLS_1118] = SLOTS[CURLS_1206] = SLOTS[CURLS_KEEP]


def _acc(slot: str, key: str, rest: int = 60) -> dict:
    return {
        "kind": "accessory",
        "slot": slot,
        "movement_key": key,
        "intensity": "accessory",
        "sets": [{"reps": [10, 12]}] * 20,
        "rest_seconds": rest,
    }


def _over_cap(pair: tuple[str, str]) -> list[dict]:
    """Two accessories on the pair's slots, long enough that the estimate is over the lifting ceiling (so pairing runs)."""
    (sa, sb), (a, b) = SLOTS[pair], pair
    return [_acc(sa, a, rest=60), _acc(sb, b, rest=75)]


def _sids(ex: list[dict]) -> list:
    return [e.get("superset_id") for e in ex]


def _drafted(pair: tuple[str, str]) -> tuple[list[dict], dict]:
    """The generator's order: the charter's slot pairing (`pair_supersets`), then the draft's station post-pass."""
    ex = _over_cap(pair)
    rec = session_shape.pair_supersets(ex)
    assert rec and rec["pairs"], "the slot pairing must run first (the fixture is over the ceiling)"
    session_shape.unpair_station_clashes(ex, record=rec)
    return ex, rec


# ── the three must-pass cases, as the draft serves them ─────────────────────────────────────────────────────────
def test_the_1129_lateral_raise_machine_and_the_bench_reverse_fly_are_not_paired():
    ex, rec = _drafted(LATERAL_1129)
    assert _sids(ex) == [None, None], ex
    assert [e["rest_seconds"] for e in ex] == [60, 75]  # each keeps its own rest
    assert rec["pairs"] == [] and len(rec["unpaired"]) == 1, rec
    line = rec["unpaired"][0]["line"]
    assert line.startswith("unpaired: Lateral Raise (Machine)") and "Chest Supported Reverse Fly (Dumbbell)" in line, line
    assert "two fixed stations" in line and "lateral raise machine" in line and "flat bench" in line, line
    assert {e["station_unpaired"] for e in ex} == {line}  # both members carry the line for the rationale


def test_the_cable_curl_and_a_free_standing_dumbbell_extension_stay_paired():
    ex, rec = _drafted(CURLS_KEEP)
    assert _sids(ex) == [1, 1] and ex[0]["rest_seconds"] == 0, ex
    assert rec["pairs"][0]["movements"] == list(CURLS_KEEP) and not rec.get("unpaired")


def test_the_1206_cable_curl_and_the_bench_kickback_are_not_paired():
    """Owner correction 2026-12-06: the kickback is a bench movement in his gym, so cable curl + kickback is two stations."""
    assert gs.station(LIB["movements"]["triceps_kickback_dumbbell"]["equipment"]) == {"bench_flat"}
    ex, rec = _drafted(CURLS_1206)
    assert _sids(ex) == [None, None] and rec["pairs"] == [], rec
    line = rec["unpaired"][0]["line"]
    assert "Triceps Kickback (Dumbbell)" in line and "flat bench" in line and "cable stack" in line, line


def test_every_dumbbell_movement_whose_title_names_a_bench_or_a_seat_has_a_fixed_station():
    """The class, not the one pair: a dumbbell-only entry whose title says bench, seated, pullover, spider or kickback would
    read as portable and pair with any station. The two floor movements need no bench and stay portable. The spider curl
    stays as it was on purpose: he runs it paired with the lying dumbbell triceps extension at ONE bench (2026-11-22), and the
    rule reads an incline and a flat bench as two stations, so naming its bench would unpair a superset that works."""
    import re

    floor = {"db_floor_flyes", "floor_press_dumbbell", "spider_curl"}
    loose = sorted(
        k
        for k, e in LIB["movements"].items()
        if e.get("equipment") == ["dumbbell"]
        and re.search(r"bench|seated|pullover|spider|kickback", str(e.get("title") or k).lower())
        and k not in floor
    )
    assert loose == [], loose


def test_the_1118_incline_curl_and_the_rope_pushdown_are_not_paired():
    ex, rec = _drafted(CURLS_1118)
    assert _sids(ex) == [None, None] and rec["pairs"] == [], rec
    assert "adjustable (incline) bench" in rec["unpaired"][0]["line"] and "cable stack" in rec["unpaired"][0]["line"]


# ── the post-pass: a pair made upstream, then rotated or swapped onto two stations ──────────────────────────────
def _paired(pair: tuple[str, str]) -> list[dict]:
    a, b = pair
    return [
        {**_acc("x", a), "superset_id": 1, "rest_seconds": 0, "rest_unpaired_seconds": 60},
        {**_acc("y", b), "superset_id": 1, "rest_seconds": 75, "rest_unpaired_seconds": 75},
    ]


def test_the_post_pass_unpairs_a_clash_and_restores_each_members_own_rest():
    ex = _paired(LATERAL_1129)
    lines = session_shape.unpair_station_clashes(ex)
    assert _sids(ex) == [None, None] and [e["rest_seconds"] for e in ex] == [60, 75]
    assert len(lines) == 1 and lines[0].startswith("unpaired: ")


def test_the_post_pass_leaves_a_one_station_pair_alone():
    ex = _paired(CURLS_KEEP)
    before = copy.deepcopy(ex)
    assert session_shape.unpair_station_clashes(ex) == [] and ex == before


def test_an_anchor_pair_unpaired_gets_its_own_intensity_rest_back():
    """A live full-body anchor pair carries no `rest_unpaired_seconds`: the first member's rest is its intensity's."""
    squat = {
        "kind": "anchor",
        "pattern": "squat",
        "intensity": "heavy",
        "movement_key": "squat_barbell",
        "sets": [],
        "superset_id": 2,
        "rest_seconds": 0,
    }
    pull = {
        "kind": "anchor",
        "pattern": "vertical_pull",
        "intensity": "moderate",
        "movement_key": "lat_pulldown",
        "sets": [],
        "superset_id": 2,
    }
    pull["rest_seconds"] = 180
    ex = [squat, pull]
    session_shape.unpair_station_clashes(ex)
    assert _sids(ex) == [None, None]
    assert squat["rest_seconds"] == program_structure.EXPOSURES["heavy"]["rest_seconds"]


# ── never adds a pair (the negative control) ──────────────────────────────────────────────────────────────────
def test_the_rule_never_adds_a_pair():
    """Unpaired exposures on one station stay unpaired through the post-pass; and over every role (and every rotation
    variant of the two pair slots) the drafted pairs are a SUBSET of the slot pairs (the rule can only remove)."""
    ex = [_acc("db_curl", "bicep_curl_cable"), _acc("cable_tricep_pushdown", "triceps_kickback_dumbbell")]
    session_shape.unpair_station_clashes(ex)
    assert _sids(ex) == [None, None]

    def pairs(rx: dict) -> set:
        ex = rx["exposures"]
        return {
            (a["movement_key"], b["movement_key"])
            for a, b in zip(ex, ex[1:])
            if a.get("superset_id") and a["superset_id"] == b.get("superset_id")
        }

    variants = [{}, {"db_lateral_raise": LATERAL_1129[0], "reverse_pec_deck": LATERAL_1129[1], "db_curl": CURLS_1118[0]}]
    variants[1]["cable_tricep_pushdown"] = CURLS_1118[1]
    for role in program_structure.SESSION_TEMPLATES:
        for v in variants:
            kw = {
                "catalog_movements": CATALOG,
                "accessory_variants": v,
                "measured_minutes": {"median_minutes": 999.0, "n": 9, "role": role},
            }
            rx = program_structure.session_prescription_for_role(role, **kw)
            slot_pairs = pairs(rx)
            session_shape.unpair_station_clashes(rx["exposures"], record=rx["supersets"])
            assert pairs(rx) <= slot_pairs, (role, v)
            assert {tuple(p["movements"]) for p in (rx["supersets"] or {}).get("pairs") or []} <= slot_pairs | {
                (b, a) for a, b in slot_pairs
            }


# ── the station rule itself ───────────────────────────────────────────────────────────────────────────────────
def test_the_same_cable_stack_is_one_station():
    assert gs.clash("face_pull", "triceps_rope_pushdown", LIB, CATALOG) is None


def test_a_cable_movement_with_a_bench_at_the_stack_shares_it():
    assert gs.clash_of(["cable_stack", "bench_flat"], ["cable_stack"]) is None
    assert gs.clash_of(["cable_stack"], ["dumbbell", "bench_flat"]) is not None  # a bench away from the stack is a second station


def test_portable_kit_travels_and_bodyweight_needs_no_station():
    assert gs.clash_of(["dumbbell"], ["kettlebell"]) is None and gs.clash_of(["bodyweight"], ["machine_unspecified"]) is None
    assert gs.clash_of(["resistance_band"], ["leg_press_machine"]) is None


def test_an_unknown_token_or_movement_is_a_fixed_station():
    assert gs.station(["a_token_nobody_named"]) == frozenset({"a_token_nobody_named"})
    assert gs.clash_of(["a_token_nobody_named"], ["bench_flat"]) is not None
    assert gs.clash("no_such_movement_a", "no_such_movement_b", LIB, CATALOG) is not None


def test_the_portable_table_is_drawn_from_the_librarys_vocabulary():
    """No second station table: the portable set names library tokens only, and every other library token is fixed."""
    vocab = set(LIB["equipment_vocabulary"])
    assert gs.PORTABLE_EQUIPMENT <= vocab
    used = {t for m in LIB["movements"].values() for t in m.get("equipment") or []}
    assert used <= vocab
    assert {
        "cable_stack",
        "bench_flat",
        "bench_adjustable",
        "preacher_bench",
        "squat_rack",
        "barbell",
        "lateral_raise_machine",
    } <= vocab - gs.PORTABLE_EQUIPMENT
    assert {"dumbbell", "kettlebell", "resistance_band", "bodyweight"} <= gs.PORTABLE_EQUIPMENT


# ── the live full-body anchor pairs: the same rule, unpair only ───────────────────────────────────────────────
def _anchor(pattern: str, key: str) -> dict:
    return {"kind": "anchor", "pattern": pattern, "intensity": "moderate", "movement_key": key, "sets": [], "rest_seconds": 150}


def test_the_live_anchor_pairs_skip_a_two_station_pair():
    ex = [
        _anchor("squat", "squat_barbell"),
        _anchor("vertical_pull", "lat_pulldown"),
        _anchor("bench", "barbell_bench_press"),
        _anchor("row", "one_arm_db_row"),
    ]
    line = live_volume._pair_anchors(ex)
    by = {e["movement_key"]: e for e in ex}
    assert by["squat_barbell"].get("superset_id") is None and by["lat_pulldown"].get("superset_id") is None
    assert by["squat_barbell"]["rest_seconds"] == 150 and by["squat_barbell"]["station_unpaired"].startswith("unpaired: ")
    assert by["barbell_bench_press"]["superset_id"] == by["one_arm_db_row"]["superset_id"] is not None  # the row uses his bench
    assert line == ["paired sets (live): bench + row — a full-body morning's rest taken after each pair"]


def test_the_rationale_lines_are_read_off_the_exposures_once_each():
    ex, _ = _drafted(LATERAL_1129)
    assert len(gs.station_lines(ex)) == 1


def test_the_generated_routine_says_the_unpair_on_its_rationale_and_the_wire_carries_no_pair():
    """End to end through the generator (the 4064 harness's upper_heavy, over the ceiling, so it pairs): a clash on the lateral
    raise pair leaves both blocks unpaired on the IR the compiler sends, and the rationale names it once."""
    from test_session_time_supersets_5799 import _upper_heavy_ir

    line = "unpaired: fixture — two fixed stations (gym station rule, #6392)"
    real = gs.clash
    with_clash = lambda a, b, *r, **k: line if "db_lateral_raise" in (a, b) else real(a, b, *r, **k)  # noqa: E731
    gs.clash = with_clash
    try:
        ir = _upper_heavy_ir()
    finally:
        gs.clash = real
    by = {b.movement_key: b for b in ir.exercises}
    assert by["db_lateral_raise"].superset_id is None and by["reverse_pec_deck"].superset_id is None
    assert by["db_lateral_raise"].rest_seconds and by["reverse_pec_deck"].rest_seconds  # each has its own rest back
    # unpaired, the session runs longer: the live time fit (the routine as written, to the ceiling, accessories first) may take
    # an accessory — a curl pair it leaves whole keeps its one superset id, a pair it splits leaves no one-member superset
    curls = [by[k].superset_id for k in ("db_curl", "cable_tricep_pushdown") if k in by]
    assert curls in ([None], [None, None]) or (len(curls) == 2 and curls[0] is not None and curls[0] == curls[1]), curls
    assert ir.rationale.count(line) == 1, ir.rationale
    rec = ir.inputs_snapshot["session_prescription"]["supersets"]
    assert [p["movements"] for p in rec["pairs"]] == [["db_curl", "cable_tricep_pushdown"]]
    assert [p["movements"] for p in rec["unpaired"]] == [["db_lateral_raise", "reverse_pec_deck"]]


# ── same station first (owner ruling 2026-11-29 on #6392: "Same station first, then trim") ───────────────────────────────
def _cand(key: str, tier: str = "A", n1: int = 0, novel: bool = False, exposures: int = 5) -> dict:
    entry = LIB["movements"].get(key) or {}
    return {
        "movement_id": key,
        "catalog_key": key,
        "title": CATALOG[key]["title"],
        "tier": tier,
        "n1": {"score": n1},
        "novel": novel,
        "exposures": exposures,
        "equipment": list(entry.get("equipment") or []),
    }


def _week_picks(lateral: dict, rear: dict, *, rotation: dict | None = None) -> list[dict]:
    rot = {"rotation": rotation} if rotation else {}
    return [
        {"slot_id": "upper_heavy.db_lateral_raise", "role": "upper_heavy", "incumbent": "db_lateral_raise", "pick": lateral | rot},
        {"slot_id": "upper_heavy.reverse_pec_deck", "role": "upper_heavy", "incumbent": "reverse_pec_deck", "pick": rear | rot},
    ]


def _env(recent: set | None) -> dict:
    tids = None if recent is None else {str(CATALOG[k]["hevy_template_id_hint"]).upper() for k in recent}
    return {"lib": LIB, "catalog": CATALOG, "policy": {"recent_tids": tids, "position": {}, "rows": None}}


def _full(lateral_pool: list[dict]) -> dict:
    return {"upper_heavy.db_lateral_raise": lateral_pool, "upper_heavy.reverse_pec_deck": [_cand("chest_supported_reverse_fly_dumbbell")]}


def test_same_station_first_swaps_in_a_tie_that_keeps_the_pair_on_one_station_and_says_so():
    """The 11-29 pair (machine lateral raise + the bench reverse fly): the dumbbell lateral raise is an equal tie in the slot's
    pool, performed lately, and travels to the bench — it serves, and the selection line names the ruling."""
    from training import selection_live, station_first

    picked = _week_picks(_cand("lateral_raise_machine"), _cand("chest_supported_reverse_fly_dumbbell"))
    full = _full([_cand("lateral_raise_machine"), _cand("db_lateral_raise")])
    rows = station_first.prefer(picked, full, _env({"db_lateral_raise"}))
    pick = picked[0]["pick"]
    assert pick["catalog_key"] == "db_lateral_raise" and pick["station_first"]["replaced"] == "lateral_raise_machine", pick
    assert [r["state"] for r in rows] == ["same_station"] and picked[1]["pick"]["catalog_key"] == "chest_supported_reverse_fly_dumbbell"
    assert gs.clash("db_lateral_raise", "chest_supported_reverse_fly_dumbbell", LIB, CATALOG) is None
    assert "same station first" in selection_live.line_suffix(pick) and "#6392" in selection_live.line_suffix(pick)


def test_same_station_first_is_only_a_tie_break():
    """Never a worse tier or N=1 fit, never a movement new to him (or not performed lately), never one another slot serves this
    week, never a held pick (the live cadence), an owner pin or a charter pin; with no such tie today's pick stands, said."""
    from training import station_first

    cases = {
        "lower tier": ([_cand("db_lateral_raise", tier="B")], {"db_lateral_raise"}, None, {}),
        "worse fit": ([_cand("db_lateral_raise", n1=-1)], {"db_lateral_raise"}, None, {}),
        "new to him": ([_cand("db_lateral_raise", exposures=0)], {"db_lateral_raise"}, None, {}),
        # a change from what the slot served last phase, not performed lately: the week's novelty — never spent by the preference
        "not lately": ([_cand("db_lateral_raise")], set(), {"action": "rotate", "previous": "lateral_raise_machine"}, {}),
        "record unread": ([_cand("db_lateral_raise")], None, None, {}),
        "held (cadence)": ([_cand("db_lateral_raise")], {"db_lateral_raise"}, {"action": "hold", "previous": "x"}, {}),
        "owner pin": ([_cand("db_lateral_raise")], {"db_lateral_raise"}, None, {"owner_pin": {"state": "held"}}),
        "charter pin": ([_cand("db_lateral_raise")], {"db_lateral_raise"}, None, {"pinned": True}),
    }
    for name, (pool, recent, rotation, extra) in cases.items():
        picked = _week_picks(_cand("lateral_raise_machine"), _cand("chest_supported_reverse_fly_dumbbell"), rotation=rotation)
        for p in picked:
            p.update(extra)
        rows = station_first.prefer(picked, _full([_cand("lateral_raise_machine")] + pool), _env(recent))
        assert [p["pick"]["catalog_key"] for p in picked] == ["lateral_raise_machine", "chest_supported_reverse_fly_dumbbell"], name
        assert [r["state"] for r in rows] == ["no_same_station_candidate"], (name, rows)
    taken = _week_picks(_cand("lateral_raise_machine"), _cand("chest_supported_reverse_fly_dumbbell"))
    taken.append(
        {"slot_id": "shoulders_arms.db_lateral_raise", "role": "shoulders_arms", "incumbent": "x", "pick": _cand("db_lateral_raise")}
    )
    station_first.prefer(taken, _full([_cand("db_lateral_raise")]), _env({"db_lateral_raise"}))
    assert taken[0]["pick"]["catalog_key"] == "lateral_raise_machine"  # the week's no-repeats rule holds


def test_same_station_first_leaves_a_one_station_pair_alone():
    from training import station_first

    picked = _week_picks(_cand("db_lateral_raise"), _cand("chest_supported_reverse_fly_dumbbell"))
    before = copy.deepcopy(picked)
    assert station_first.prefer(picked, _full([_cand("lateral_raise_machine")]), _env({"lateral_raise_machine"})) == []
    assert picked == before


def test_then_trim_names_what_the_fit_took_after_a_split():
    """The live fixture week (the 5861 profile A): the upper-heavy pairs span two stations with every pick held, so they unpair
    and the 75-minute fit trims in its normal order — named on that morning's rationale, inside the ceiling (ruling A4)."""
    sys.path.insert(0, str(_REPO / "scripts"))
    import sample_weeks_5861 as sw

    prof = sw.load_profiles()["a_large_deficit_experienced"]
    world = sw.build_world(prof, "approved")
    week = sw.generate_week(prof, "approved", world)
    uh = next(s for s in week["sessions"] if s["role"] == "upper_heavy")
    assert any(ln.startswith("unpaired: ") for ln in uh["rationale"]), uh["rationale"]
    trim = [ln for ln in uh["rationale"] if ln.startswith("then trim (")]
    assert trim and "75-min cap" in trim[0] and "#6392" in trim[0], trim
    assert float(uh["lifting_minutes"]) <= 75.0
