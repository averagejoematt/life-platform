"""tests/test_shoulders_arms_draft_matches_program.py — a draft that departs from the served session is caught, never silent.

Live, 2026-11-29: stage 1 (`plan_next_session`) served shoulder press, lateral raise (machine), chest-supported reverse fly,
cable curl, kickback and the farmer's walk. The draft (`manage_hevy_routine draft`, the live engine's weekly plan) dropped the
reverse fly, added a chest fly the role does not program (#6365), and left the lateral raise with `superset_id` 1, rest 0 and
no partner (#6366) — and the predraft's stage 2 passed it.

This PR holds the wire and the gate; the weekly plan's fill / slot rule (the root of the drop and the fly) is a separate engine
change, re-ruled with the owner (#6365):

  * a one-member superset is unpaired at the end of the live fit (`session_shape.unpair_orphans`);
  * stage 2 diffs the draft against stage 1's session (`mcp.plan_conformance`): a missing or extra slot is FLAGGED with the
    engine's own line, a one-member superset FAILS (stored as a veto; `critics.veto_reason` refuses commit);
  * the rotation's PREVIOUS: the ledger kept `preacher_curl_machine` for block 2 phase 1, a machine the charter has since
    marked unavailable; Spider Curl is what the slot served and what stage 1 computes — an excluded recorded variant is
    recomputed.

Each test carries a must-fail control. Fixtures: the program's own movement keys; no body numbers.
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
from types import SimpleNamespace

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")

REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "lambdas")):
    if p not in sys.path:
        sys.path.insert(0, p)

from coach import critics  # noqa: E402
from training import session_shape, variant_rotation  # noqa: E402

from mcp import plan_conformance  # noqa: E402

CATALOG = json.loads((REPO / "config" / "movement_catalog.json").read_text())["movements"]


# ── 3. a one-member superset never reaches the wire ──────────────────────────────────────────────────────────────────
def test_a_superset_whose_partner_was_dropped_is_unpaired_with_its_rest_back():
    ex = [
        {"kind": "anchor", "movement_key": "db_shoulder_press", "rest_seconds": 180},
        {"kind": "accessory", "movement_key": "lateral_raise_machine", "superset_id": 1, "rest_seconds": 0, "rest_unpaired_seconds": 90},
        {"kind": "accessory", "movement_key": "bicep_curl_cable", "superset_id": 2, "rest_seconds": 0},
        {"kind": "accessory", "movement_key": "triceps_kickback_dumbbell", "superset_id": 2, "rest_seconds": 90},
    ]
    assert plan_conformance.lone_supersets(ex) == [{"superset_id": 1, "movement_key": "lateral_raise_machine"}]  # the 11-29 wire
    assert session_shape.unpair_orphans(ex) == [1]
    assert "superset_id" not in ex[1] and ex[1]["rest_seconds"] == 90
    assert ex[2]["superset_id"] == ex[3]["superset_id"] == 2 and ex[2]["rest_seconds"] == 0  # a real pair is untouched
    assert plan_conformance.lone_supersets(ex) == []


# ── stage 2: the draft diffed against stage 1's served session ───────────────────────────────────────────────────────
SERVED = {
    "prescription": {
        "exposures": [
            {"movement_key": k}
            for k in ("db_shoulder_press", "lateral_raise_machine", "chest_supported_reverse_fly_dumbbell", "bicep_curl_cable",
                      "triceps_kickback_dumbbell", "farmers_walk")  # fmt: skip
        ]
    }
}
LIVE_1129_DRAFT = [
    {"movement_key": "db_shoulder_press"},
    {"movement_key": "lateral_raise_machine", "superset_id": 1},
    {"movement_key": "bicep_curl_cable", "superset_id": 2},
    {"movement_key": "triceps_kickback_dumbbell", "superset_id": 2},
    {"movement_key": "farmers_walk"},
    {"movement_key": "cable_chest_fly"},
    {"movement_key": "cycling", "rationale_tag": "cardio:cycling:menu:easy"},
]


def test_the_11_29_draft_fails_stage_2_conformance_and_commit_refuses_it():
    rec = plan_conformance.check(SERVED, LIVE_1129_DRAFT, LIVE_1129_DRAFT, CATALOG, ["added (live): Cable Fly Crossovers 2 x 8-15"])
    assert rec["failed"] and rec["state"] == "failed"
    assert [m["movement_key"] for m in rec["missing"]] == ["chest_supported_reverse_fly_dumbbell"]
    assert [m["movement_key"] for m in rec["extra"]] == ["cable_chest_fly"]  # the bike is cardio, never a slot
    assert rec["extra"][0]["draft_line"].startswith("added (live): Cable Fly Crossovers")
    ir = SimpleNamespace(inputs_snapshot={"critics": {"verdicts": [{"critic": "joints_tendons", "verdict": "approve"}],
                                                      "plan_conformance": rec}})  # fmt: skip
    assert "superset 1 has one member" in (critics.veto_reason(ir) or "")


def test_a_draft_that_carries_the_served_session_agrees_and_a_missing_slot_alone_is_flagged_not_failed():
    agree = [dict(e) for e in SERVED["prescription"]["exposures"]] + [{"movement_key": "cycling", "rationale_tag": "cardio:x:menu:easy"}]
    rec = plan_conformance.check(SERVED, agree, agree, CATALOG)
    assert rec["state"] == "agrees" and not rec["failed"]
    ir = SimpleNamespace(inputs_snapshot={"critics": {"verdicts": [], "plan_conformance": rec}})
    assert critics.veto_reason(ir) is None
    flagged = plan_conformance.check(SERVED, agree[:2] + agree[3:], None, CATALOG)
    assert flagged["state"] == "differs" and not flagged["failed"] and flagged["missing"][0]["movement_key"].startswith("chest_supported")
    assert plan_conformance.summary_line(flagged).startswith("plan conformance FLAGGED: missing ")


# ── the rotation's previous variant ──────────────────────────────────────────────────────────────────────────────────
def _curl_slot(missing: list[str], unavailable: dict[str, str] | None = None) -> dict:
    slot = {"slot_id": "shoulders_arms.db_curl", "role": "shoulders_arms", "incumbent": "db_curl", "offset": 1, "pinned": None}
    pos = {"step": 3, "block": 2, "phase": 2, "phase_weeks": [4, 6], "phases_per_block": 2}
    rows = [
        {
            "sk": variant_rotation.ledger_sk(2, "shoulders_arms.db_curl"),
            "phase_1": {"variant": "preacher_curl_machine"},  # recorded 11-08, before the machine was marked unavailable
            "phase_2": {"variant": "bicep_curl_cable"},
        }
    ]
    return variant_rotation._slot_plan(slot, pos, CATALOG, rows, 2, missing, unavailable=unavailable)


def test_an_excluded_recorded_previous_variant_is_recomputed_as_stage_1_computes_it():
    s = _curl_slot(["preacher_curl_machine"])
    assert s["variant"] == "bicep_curl_cable" and s["source"] == "ledger"
    assert s["previous"] == "spider_curl", s["previous"]  # what the slot served on 11-15 and 11-22, and stage 1's previous
    # #6379: the library's inventory (the machine is unavailable there) excludes it the same way, with no charter entry
    assert _curl_slot([])["previous"] == "spider_curl"
    # control: while the machine is still available (neither the charter nor the library refuses it), the recorded variant stands
    assert _curl_slot([], {})["previous"] == "preacher_curl_machine"


# ── stage 2 judges the routine's own day ─────────────────────────────────────────────────────────────────────────────
def test_stage_2_defaults_to_the_routines_own_date_not_today():
    """The nightly stage-2 call passes only routine_id; defaulting to today critiqued tomorrow's routine against today's
    session. With no date the routine's own day is used; an explicit date is the caller's and is kept."""
    from mcp import tools_plan

    ir = SimpleNamespace(target_date="2026-11-30")
    assert tools_plan._routine_own_date({}, ir, "2026-11-29") == "2026-11-30"
    assert tools_plan._routine_own_date({"target_date": "2026-11-29"}, ir, "2026-11-29") == "2026-11-29"
    assert tools_plan._routine_own_date({}, SimpleNamespace(), "2026-11-29") == "2026-11-29"  # no routine date: today, as before
