"""tests/test_protein_measured_days_6430.py — the protein-floor tripwire counts MEASURED days, and a partial log is no day.

#6430 (seen 2026-11-29 in the plan for 11-30): `protein_floor_missed` printed "N of 7 days below floor" with the 7 a
literal, so an unlogged day read as a miss, and a half-logged MacroFactor day was graded as a whole one — it dragged
the 7-day means and produced fat / carbohydrate / fibre "floor misses" in the nutrition critics.

Holds:
  1. THE 11-23..11-29 SHAPE (5 measured days, 3 under the floor, 2 unlogged): the row reads "3 of 5 measured days",
     and its state follows the tripwire's own `threshold_days` (read, never typed) over the measured days.
  2. A PARTIAL DAY (logged calories under the labelled heuristic's share of his own trailing median) is flagged,
     left out of the protein count, the fat / carbohydrate / fibre floors and the means, and named in the output —
     in the plan's row, the stage-1 status, the critics, the fuel loop, the draft's 🟢 gate and the coach packet.
  3. CONTROL: a normal LOW day (well above the heuristic's threshold) is still a measured day, and still a miss.
  4. The rule does not run on a thin record (below `min_reference_days` logged days) — no day is called partial.

Synthetic round numbers only (the repo is public): a whole day is 2000 kcal, a low whole day 1200 kcal, a partial
log 100 kcal; protein is the floor plus or minus 20 g, the floor read from the charter. No AWS, no clock (the plan's
Pacific today is pinned), no model.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

_REPO = Path(__file__).resolve().parent.parent
os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
sys.path.insert(0, str(_REPO / "lambdas"))
sys.path.insert(0, str(_REPO))

from common.pacific_time import shift_day_key  # noqa: E402
from health import (
    nutrition_critics as nc,  # noqa: E402
    nutrition_logging as nl,  # noqa: E402
    protein_engine,  # noqa: E402
)
from training import owner_redlines, plan_engine  # noqa: E402

from mcp import (
    draft_standing_constraint as dsc,  # noqa: E402
    fuel_loop,  # noqa: E402
    nutrition_critics_inputs as nci,  # noqa: E402
    tools_coach_packet as tcp,  # noqa: E402
    tools_plan as tp,  # noqa: E402
)
from tests.food_fixture_stamps import stamped  # noqa: E402

TARGET = "2026-11-30"  # the plan's day
TODAY = "2026-11-30"  # pinned: the window is the 7 completed days 11-23..11-29
WINDOW = [shift_day_key("2026-11-29", -i) for i in range(6, -1, -1)]
FLOOR = float(protein_engine.range_low())
HIT, MISS = FLOOR + 20, FLOOR - 20
WHOLE, LOW_WHOLE, PARTIAL = 2000.0, 1200.0, 100.0
THRESHOLD = int(next(t for t in owner_redlines.TRIPWIRES if t["id"] == "protein_floor_missed")["threshold_days"])


def _history() -> dict[str, dict[str, float]]:
    """The 21 days before the window: every day a whole logged day — the partial-day rule's reference."""
    return {shift_day_key(WINDOW[0], -i): {"calories_kcal": WHOLE, "protein_g": HIT} for i in range(1, 22)}


def _week(shape: dict[str, tuple[float, float] | None]) -> dict[str, dict[str, float]]:
    days = _history()
    for d, v in shape.items():
        if v is not None:
            days[d] = {"calories_kcal": v[0], "protein_g": v[1]}
    return days


# the 11-23..11-29 shape: 5 measured (3 under), 2 unlogged
MEASURED_SHAPE = {
    WINDOW[0]: (WHOLE, MISS),
    WINDOW[1]: (WHOLE, HIT),
    WINDOW[2]: None,
    WINDOW[3]: (WHOLE, MISS),
    WINDOW[4]: (WHOLE, HIT),
    WINDOW[5]: (WHOLE, MISS),
    WINDOW[6]: None,
}
# the same week, the last day a partial log (it would be the 4th miss and the 6th "logged" day)
PARTIAL_SHAPE = {**MEASURED_SHAPE, WINDOW[6]: (PARTIAL, 10.0)}
# the threshold-crossing case: 2 whole-day misses + a partial log — 3 "misses" before #6430, 2 after
CROSSING_SHAPE = {**MEASURED_SHAPE, WINDOW[5]: (WHOLE, HIT), WINDOW[6]: (PARTIAL, 10.0)}
# control: the partial day is instead a LOW but whole day (60 % of his median) — still a measured miss
CONTROL_SHAPE = {**MEASURED_SHAPE, WINDOW[6]: (LOW_WHOLE, MISS)}


def _nutrition_tool(days: dict[str, dict[str, float]]):
    def tool(args):
        rows = [{"date": d, **v} for d, v in sorted(days.items()) if args["start_date"] <= d <= args["end_date"]]
        return {"period": {"days_with_data": len(rows)}, "daily_breakdown": rows} if rows else {"error": "No MacroFactor data found"}

    return tool


def _count(shape):
    with (
        patch("mcp.tools_plan.pacific_today", return_value=TODAY),
        patch("mcp.tools_nutrition.tool_get_nutrition", side_effect=_nutrition_tool(_week(shape))),
    ):
        return tp._protein_days_7d(TARGET)


def _row(shape):
    """The plan's `protein_floor_missed` row, built the way stage 1 builds it (`_protein_read` -> `_tripwire_states`)."""
    status: dict = {}
    with (
        patch("mcp.tools_plan.pacific_today", return_value=TODAY),
        patch("mcp.tools_nutrition.tool_get_nutrition", side_effect=_nutrition_tool(_week(shape))),
    ):
        missed, measured = tp._protein_read(TARGET, status)
    rows = plan_engine._tripwire_states(
        protein_days_missed_7d=missed,
        protein_days_measured_7d=measured,
        readiness_low_streak_days=None,
        anchor_lift_drop_pct=None,
        anchor_lift_drop_sessions=None,
        pain_flag_sites=None,
        pain_layer_status=None,
        input_states=status,
    )
    return next(r for r in rows if r["id"] == "protein_floor_missed"), status


# ── 1. the 11-23..11-29 shape: 3 of 5 MEASURED ────────────────────────────────────────────────────────────────
def test_the_row_reads_three_of_five_measured_days_not_of_seven():
    assert tuple(_count(MEASURED_SHAPE)) == (3, 5)
    row, _ = _row(MEASURED_SHAPE)
    assert "3 of 5 measured days below floor" in row["observed"], row["observed"]
    assert "of 7" not in row["observed"]
    assert row["state"] == ("tripped" if 3 >= THRESHOLD else "clear")


def test_the_state_follows_the_threshold_over_measured_days():
    """Two whole-day misses and a partial log: the partial is no miss, so the count sits below the threshold."""
    assert THRESHOLD == 3, "the fixture is shaped around the owner's threshold of 3 — re-shape it if the owner moves it"
    row, _ = _row(CROSSING_SHAPE)
    assert "2 of 5 measured days" in row["observed"] and row["state"] == "clear", row
    tripped, _ = _row(MEASURED_SHAPE)
    assert tripped["state"] == "tripped"


# ── 2. the partial day ───────────────────────────────────────────────────────────────────────────────────────
def test_a_partial_day_is_flagged_and_left_out_of_the_protein_count():
    pair = _count(PARTIAL_SHAPE)
    assert tuple(pair) == (3, 5), "the partial log is neither a miss nor a measured day"
    assert pair.partial["days"] == [WINDOW[6]] and pair.partial["evaluated"] is True
    row, status = _row(PARTIAL_SHAPE)
    assert row["observed"].startswith("3 of 5 measured days below floor; 1 partial day left out (2026-11-29)")
    assert "heuristic" in row["observed"] and "his own record" in row["observed"]
    assert status["protein_days_missed_7d"]["partial_days"]["days"] == [WINDOW[6]]


def test_the_partial_rule_is_a_labelled_heuristic_read_from_his_median():
    th = nl.partial_day_threshold([WHOLE] * 20)
    assert th["evaluated"] and th["median_kcal"] == WHOLE
    assert th["threshold_kcal"] == WHOLE * nl.PARTIAL_DAY_RULE["fraction_of_median"]
    assert nl.PARTIAL_DAY_RULE["kind"] == "heuristic" and "heuristic" in th["rule"]
    assert nl.is_partial_day(PARTIAL, th) and not nl.is_partial_day(LOW_WHOLE, th)
    assert not nl.is_partial_day(None, th), "an unlogged day is unmeasured, never partial"


def _mf_rows(shape) -> list[dict]:
    rows = []
    for d, v in sorted(_week(shape).items()):
        g = 10.0 if v["calories_kcal"] == PARTIAL else 100.0  # the floors' fields: a partial log misses all three
        rows.append(
            stamped(  # #6401: a stored row carries its import stamp; an unstamped food row is of unknown completeness
                {
                    "sk": f"DATE#{d}",
                    "date": d,
                    "total_calories_kcal": v["calories_kcal"],
                    "total_protein_g": v["protein_g"],
                    "total_fat_g": g,
                    "total_carbs_g": g * 2,
                    "total_fiber_g": g / 2,
                    "entries_count": 1 if v["calories_kcal"] == PARTIAL else 10,
                }
            )
        )
    return rows


def _critic_inputs(shape, monkeypatch) -> dict:
    """`nutrition_critics_inputs.resolve` over a faked MacroFactor partition; every other reader stubbed out (no AWS)."""
    rows = _mf_rows(shape)

    def query(source, start, end):
        return [r for r in rows if start <= r["date"] <= end] if source == "macrofactor" else []

    monkeypatch.setattr(nci, "query_source", query)
    monkeypatch.setattr(nci, "_lab_draws", lambda: None)
    monkeypatch.setattr(nci, "_walking_hours", lambda end: None)
    monkeypatch.setattr(nci, "_above_prescription_weeks", lambda end: (None, False))
    monkeypatch.setattr(nci, "_guidance_cap", lambda: None)
    monkeypatch.setattr(nci.shared_quantities, "dxa_scans", lambda end: [])
    return nci.resolve("2026-11-29", include_metabolic=False)["inputs"]


def test_the_critics_leave_the_partial_day_out_of_every_floor_and_mean(monkeypatch):
    inputs = _critic_inputs(PARTIAL_SHAPE, monkeypatch)
    assert inputs["partial_intake_days"]["days"] == [WINDOW[6]]
    assert inputs["intake_kcal_by_day"][-1] is None and inputs["fat_g_by_day"][-1] is None, "the partial day reads unlogged"
    md = nc.build_packets(inputs)["muscle_defense"]
    n = md["numbers"]
    assert (n["protein_days_missed_7d"], n["protein_days_measured_7d"]) == (3, 5)
    assert n["intake_days_measured_7d"] == 5 and n["mean_intake_kcal_7d"] == WHOLE, "the partial day does not drag the mean"
    for macro in ("fat", "carb", "fibre"):
        assert n[f"{macro}_days_missed_7d"] == 0 and n[f"{macro}_days_measured_7d"] == 5, macro
    assert n["partial_intake_days_7d"] == [WINDOW[6]]
    flag = next(f for f in md["flags"] if f["metric"] == "partial_intake_days_7d")
    assert flag["severity"] == "info" and "1 partial day left out (2026-11-29)" in flag["reason"]


def test_the_fuel_loop_floors_leave_the_partial_day_out():
    rows = _mf_rows(PARTIAL_SHAPE)

    def rows_reader(start, end):
        return [r for r in rows if start <= r["date"] <= end]

    out = fuel_loop.read_trigger(TODAY, protein_reader=lambda d: (3, 5), rows_reader=rows_reader)
    assert out["partial_days"]["days"] == [WINDOW[6]]
    for macro in fuel_loop.FLOOR_MACROS:
        assert (out["macros"][macro]["measured"], out["macros"][macro]["missed"]) == (5, 0), macro


def test_the_draft_green_gate_reads_of_measured_days():
    trip = dsc.protein_tripwire(TARGET, reader=lambda d: tp.ProteinCount(3, 5, {"days": [WINDOW[6]]}))
    assert trip["state"] == "tripped" and trip["measured"] == 5 and trip["partial_days"]["days"] == [WINDOW[6]]
    assert dsc.green_withheld_reason(trip) == "protein floor missed 3 of 5 measured days"


def test_the_coach_packet_averages_leave_the_partial_day_out(monkeypatch):
    days = _week(PARTIAL_SHAPE)
    packet_rows = [{"date": d, **days[d]} for d in WINDOW if d in days]
    whole = [r for r in packet_rows if r["calories_kcal"] != PARTIAL]
    res = {
        "period": {"days_with_data": len(packet_rows)},
        "daily_averages": {"calories_kcal": 1.0, "protein_g": 1.0},  # the tool's own (partial-inclusive) means: replaced
        "target_comparison": {"protein_g": {"target": FLOOR, "average": 1.0, "n": len(packet_rows)}},
        "daily_breakdown": packet_rows,
    }
    th = nl.partial_day_threshold([WHOLE] * 21)
    monkeypatch.setattr("mcp.tools_nutrition.tool_get_nutrition", lambda a: res)
    monkeypatch.setattr(tp, "_protein_days_7d", lambda d: tp.ProteinCount(3, 5, {**th, "days": [WINDOW[6]]}))
    value, _ = tcp._nutrition("2026-11-29")
    assert value["partial_days"]["days"] == [WINDOW[6]]
    assert value["calories_kcal"]["average"] == WHOLE and value["calories_kcal"]["partial_days_excluded"] == 1
    assert value["protein_g"]["vs_target"]["n"] == len(whole)
    assert value["protein_g"]["average"] == round(sum(r["protein_g"] for r in whole) / len(whole), 1)
    assert [r["date"] for r in value["daily"] if r.get("partial")] == [WINDOW[6]]


# ── 3. control: a low WHOLE day still counts ─────────────────────────────────────────────────────────────────
def test_control_a_normal_low_day_is_still_measured_and_still_a_miss(monkeypatch):
    pair = _count(CONTROL_SHAPE)
    assert tuple(pair) == (4, 6) and pair.partial["days"] == []
    row, status = _row(CONTROL_SHAPE)
    assert row["observed"] == "4 of 6 measured days below floor" and row["state"] == "tripped"
    assert "partial_days" not in status["protein_days_missed_7d"]
    n = nc.build_packets(_critic_inputs(CONTROL_SHAPE, monkeypatch))["muscle_defense"]["numbers"]
    assert (n["protein_days_missed_7d"], n["protein_days_measured_7d"]) == (4, 6) and "partial_intake_days_7d" not in n


# ── 4. a thin record: the rule does not run ──────────────────────────────────────────────────────────────────
def test_a_thin_record_calls_no_day_partial():
    shape = {d: (WHOLE, HIT) for d in WINDOW[:5]} | {WINDOW[5]: (PARTIAL, 10.0)}
    with (
        patch("mcp.tools_plan.pacific_today", return_value=TODAY),
        patch(
            "mcp.tools_nutrition.tool_get_nutrition",
            side_effect=_nutrition_tool({d: {"calories_kcal": v[0], "protein_g": v[1]} for d, v in shape.items()}),
        ),
    ):
        pair = tp._protein_days_7d(TARGET)
    assert pair.partial["evaluated"] is False and pair.partial["days"] == []
    assert tuple(pair) == (1, 6), "below min_reference_days the day is counted as logged, exactly as before"


# ── 5. composed with #6401: a day is read only when the export says complete AND the heuristic keeps it ───────────
def _stored(day: str, kcal: float, protein: float, **extra) -> dict:
    """A stored MacroFactor diary row; stamped after its day (complete under #6401) unless `extra` says otherwise."""
    g = 10.0 if kcal == PARTIAL else 100.0
    row = {
        "sk": f"DATE#{day}",
        "date": day,
        "total_calories_kcal": kcal,
        "total_protein_g": protein,
        "total_fat_g": g,
        "total_carbs_g": g * 2,
        "total_fiber_g": g / 2,
        "entries_count": 1 if kcal == PARTIAL else 10,
        **extra,
    }
    return row if extra.get("unstamped") is not None else stamped(row)


def _composed_rows() -> list[dict]:
    rows = [_stored(d, WHOLE, HIT) for d in _history()]
    rows += [
        _stored(WINDOW[0], WHOLE, MISS),  # stamped, normal: counted (a miss)
        _stored(WINDOW[1], WHOLE, HIT),  # stamped, normal: counted
        _stored(WINDOW[2], PARTIAL, 10.0),  # stamped complete, under the heuristic's threshold: out, #6430's label
        _stored(WINDOW[3], WHOLE, MISS, unstamped=True),  # no import stamp, normal calories: out as completeness unknown
        _stored(WINDOW[4], WHOLE, HIT),
        _stored(WINDOW[5], PARTIAL, 10.0, partial_at_export=True),  # the writer's flag: out as #6401 partial, not relabelled
        _stored(WINDOW[6], WHOLE, MISS),
    ]
    return [{k: v for k, v in r.items() if k != "unstamped"} for r in rows]


def _cross_phase(rows):
    def q(source, start, end):
        return [r for r in rows if start <= r["date"] <= end] if source == "macrofactor" else []

    return q


def test_composed_the_plan_count_reads_only_complete_days_the_heuristic_keeps():
    rows = _composed_rows()
    assert nl.day_state(rows[-5]) == nl.DAY_COMPLETE, "the heuristic-partial day is complete by its export metadata"
    assert nl.day_basis(rows[-4]) == nl.BASIS_UNKNOWN and nl.basis_words(nl.BASIS_UNKNOWN) == "completeness unknown"
    with (
        patch("mcp.tools_plan.pacific_today", return_value=TODAY),
        patch("mcp.tools_nutrition.query_source_cross_phase", side_effect=_cross_phase(rows)),
    ):
        pair = tp._protein_days_7d(TARGET)
    assert tuple(pair) == (2, 4), "measured = the four stamped normal days; the unknown, partial and heuristic days are out"
    assert pair.partial["days"] == [WINDOW[2]], "only the stamped-complete low day carries the heuristic's exclusion"
    assert "heuristic" in pair.partial["rule"] and "his own record" in pair.partial["rule"]


def test_composed_the_fuel_loop_floors_read_only_complete_days_the_heuristic_keeps():
    rows = _composed_rows()
    out = fuel_loop.read_trigger(TODAY, protein_reader=lambda d: (2, 4), rows_reader=lambda s, e: [r for r in rows if s <= r["date"] <= e])
    assert out["partial_days"]["days"] == [WINDOW[2]]
    for macro in fuel_loop.FLOOR_MACROS:
        assert (out["macros"][macro]["measured"], out["macros"][macro]["missed"]) == (4, 0), macro


def test_composed_the_coach_packet_keeps_each_exclusion_under_its_own_label():
    rows = _composed_rows()
    with (
        patch("mcp.tools_plan.pacific_today", return_value=TODAY),
        patch("mcp.tools_nutrition.query_source_cross_phase", side_effect=_cross_phase(rows)),
    ):
        value, _ = tcp._nutrition(WINDOW[6])
    daily = {r["date"]: r for r in value["daily"]}
    assert daily[WINDOW[2]]["log_state"] == nl.DAY_COMPLETE and daily[WINDOW[2]].get("partial") is True
    assert daily[WINDOW[3]]["log_state"] == nl.DAY_UNKNOWN and "partial" not in daily[WINDOW[3]]
    assert daily[WINDOW[5]]["log_state"] == nl.DAY_PARTIAL and "partial" not in daily[WINDOW[5]]
    assert daily[WINDOW[0]]["log_state"] == nl.DAY_COMPLETE and "partial" not in daily[WINDOW[0]]
    assert value["partial_days"]["days"] == [WINDOW[2]]
    assert value["complete_days"] == 5, "#6401's own count: the heuristic day is complete by its export metadata"
    assert value["calories_kcal"]["average"] == WHOLE and value["calories_kcal"]["partial_days_excluded"] == 1
    assert value["protein_g"]["average"] == FLOOR and value["protein_g"]["vs_target"]["n"] == 4
    assert "less 1 day the partial-day heuristic (#6430) left out" in value["averages_over"]
