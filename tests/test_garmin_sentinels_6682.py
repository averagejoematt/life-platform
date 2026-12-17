"""#6682 — Garmin vendor sentinels and defaults never read as measurements.

Pins the reader rule (`common.garmin_quality`, reached through the `strava_read_seam` chokepoint)
and the stored-row repair (`deploy/repair_garmin_sentinels_6682.py`): plan, apply, idempotent
re-run and exact revert, against an in-memory table. Every fixture value is synthetic except the
vendor code 511, which is the subject of the test.
"""

import copy
import os
import sys
from decimal import Decimal

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
sys.path.insert(0, os.path.join(ROOT, "deploy"))

import repair_garmin_sentinels_6682 as repair  # noqa: E402
from common import garmin_quality as gq  # noqa: E402
from common.strava_read_seam import strava_read_seam  # noqa: E402

PK = "USER#matthew#SOURCE#garmin"


def _row(date, **fields):
    return {"pk": PK, "sk": f"DATE#{date}", "date": date, **fields}


# ── the evidence the rule rests on ────────────────────────────────────────────


def test_511_is_the_fit_uint16_invalid_at_the_weekly_average_scale():
    # FIT profile hrv_status_summary.weekly_average: uint16, scale 128, ms; uint16 invalid = 0xFFFF.
    assert int(0xFFFF / 128) == gq.HRV_WEEKLY_SENTINEL == 511


def test_recovery_minutes_reading_matches_a_minute_countdown():
    # garth's recorded trainingreadiness payloads (public library fixtures): the value fell by 773 over
    # 773.2 wall-clock minutes. Read as hours it would be a 115-day recovery.
    assert gq.minutes_to_hours(2777) == pytest.approx(46.28, abs=0.01)
    assert gq.minutes_to_hours(2777) <= gq.RECOVERY_DEVICE_MAX_HOURS < 2777


# ── the reader rule ───────────────────────────────────────────────────────────


def test_sentinel_hrv_is_withheld_and_a_real_one_is_kept():
    out = gq.clean_garmin_row(_row("2026-01-02", hrv_weekly_average=Decimal(511), training_readiness=Decimal(50)))
    assert "hrv_weekly_average" not in out
    assert out[gq.HRV_OMITTED_REASON_FIELD] == gq.HRV_SENTINEL_REASON
    assert out["training_readiness"] == Decimal(50)

    real = _row("2026-01-03", hrv_weekly_average=Decimal(40))
    assert gq.clean_garmin_row(real) is real  # nothing to change -> the same object


def test_hrv_plausibility():
    cases = [(511, False), (511.0, False), (0, False), (400, False), (None, False), (40, True), (Decimal("62.5"), True)]
    wrong = [(v, ok) for v, ok in cases if gq.hrv_weekly_is_measurement(v) is not ok]
    assert not wrong, wrong


def test_recovery_is_restated_in_hours_and_the_minutes_kept():
    out = gq.clean_garmin_row(_row("2026-01-02", recovery_time_hours=Decimal(1500)))
    assert out["recovery_time_hours"] == Decimal("25.00")
    assert out[gq.RECOVERY_MINUTES_FIELD] == Decimal(1500)
    assert gq.clean_garmin_row(out) is out  # idempotent: a converted row is never converted twice

    as_float = gq.clean_garmin_row(_row("2026-01-02", recovery_time_hours=90.0))
    assert as_float["recovery_time_hours"] == 1.5 and isinstance(as_float["recovery_time_hours"], float)


def test_recovery_above_the_device_max_even_in_minutes_is_withheld():
    out = gq.clean_garmin_row(_row("2026-01-02", recovery_time_hours=Decimal(97 * 60)))
    assert "recovery_time_hours" not in out and out[gq.RECOVERY_MINUTES_FIELD] == Decimal(97 * 60)


def test_untracked_load_is_withheld_and_acute_load_kept():
    out = gq.clean_garmin_row(_row("2026-01-02", garmin_chronic_load=Decimal(7), garmin_acwr=Decimal(0), garmin_acute_load=Decimal(0)))
    assert "garmin_chronic_load" not in out and "garmin_acwr" not in out
    assert out["garmin_acute_load"] == Decimal(0)  # a real zero: no Garmin-recorded training in the window
    assert out[gq.LOAD_OMITTED_REASON_FIELD] == gq.LOAD_REASON


def test_the_input_row_is_never_mutated():
    row = _row("2026-01-02", hrv_weekly_average=511, recovery_time_hours=60, garmin_chronic_load=7)
    before = copy.deepcopy(row)
    gq.clean_garmin_row(row)
    assert row == before


# ── the chokepoint ────────────────────────────────────────────────────────────


def test_the_read_seam_cleans_garmin_in_every_shape():
    row = _row("2026-01-02", hrv_weekly_average=511, steps=1000)
    (listed,) = strava_read_seam("garmin", [row])
    assert "hrv_weekly_average" not in listed and listed["steps"] == 1000
    assert "hrv_weekly_average" not in strava_read_seam("garmin", row)
    assert "hrv_weekly_average" not in strava_read_seam("garmin", {"2026-01-02": row})["2026-01-02"]
    assert strava_read_seam("garmin", None) is None and strava_read_seam("garmin", []) == []


def test_the_verbatim_opt_out_and_other_sources_pass_through():
    row = _row("2026-01-02", hrv_weekly_average=511)
    assert strava_read_seam("garmin", [row], keep_duplicates="verbatim export") == [row]
    other = {"sk": "DATE#2026-01-02", "hrv_weekly_average": 511}
    assert strava_read_seam("whoop", [other]) == [other]


def test_mcp_query_source_hands_garmin_rows_through_the_seam():
    # The MCP history chokepoint applies the seam to every source it reads (#4419); garmin rides it.
    src = open(os.path.join(ROOT, "mcp", "core.py")).read()
    assert "strava_read_seam(source, decimal_to_float(items))" in src


# ── the repair ────────────────────────────────────────────────────────────────


class _CondFail(Exception):
    response = {"Error": {"Code": "ConditionalCheckFailedException"}}


class FakeTable:
    """The UpdateItem subset the repair uses: SET a = :v | SET a = b, REMOVE a, conditions joined by AND."""

    def __init__(self, rows):
        self.rows = {r["sk"]: copy.deepcopy(r) for r in rows}

    def query(self, **_):
        return {"Items": [copy.deepcopy(r) for r in self.rows.values()]}

    def update_item(self, Key, UpdateExpression, ConditionExpression, ExpressionAttributeValues):
        row, vals = self.rows[Key["sk"]], ExpressionAttributeValues
        for cond in ConditionExpression.split(" AND "):
            if cond.startswith("attribute_not_exists("):
                if cond[len("attribute_not_exists(") : -1] in row:
                    raise _CondFail()
            else:
                a, v = cond.split(" = ")
                if row.get(a) != vals[v]:
                    raise _CondFail()
        set_part, _, remove_part = UpdateExpression.partition("REMOVE ")
        new = dict(row)
        for clause in set_part.replace("SET ", "", 1).split(", ") if set_part.strip() else []:
            a, v = clause.strip().split(" = ")
            new[a] = vals[v] if v.startswith(":") else row[v]
        for a in remove_part.split(", ") if remove_part else []:
            new.pop(a.strip(), None)
        self.rows[Key["sk"]] = new


def _partition():
    """Synthetic partition shaped like the finding: a flat chronic load beside a moving acute load."""
    rows = []
    for i in range(1, 21):
        d = f"2026-01-{i:02d}"
        rows.append(
            _row(
                d,
                hrv_weekly_average=Decimal(511) if i % 2 else Decimal(30 + i),
                recovery_time_hours=Decimal(i * 100),
                garmin_chronic_load=Decimal(7),
                garmin_acute_load=Decimal(0 if i < 15 else i),
                garmin_acwr=Decimal(0),
            )
        )
    rows.append(_row("2026-01-21", garmin_chronic_load=Decimal(9), garmin_acute_load=Decimal(3)))  # the one departure
    rows.append(_row("2026-01-22", steps=Decimal(1000)))  # nothing to repair
    return rows


def test_load_constant_is_derived_not_hardcoded():
    rows = _partition()
    assert repair.load_constant(rows) == Decimal(7)
    flat_acute = [dict(r, garmin_acute_load=Decimal(0)) for r in rows]
    assert repair.load_constant(flat_acute) is None  # no moving acute load -> no evidence -> nothing tagged
    varied = [dict(r, garmin_chronic_load=Decimal(i)) for i, r in enumerate(rows)]
    assert repair.load_constant(varied) is None


def test_plan_counts_and_conditions():
    constant, requests, counts = repair.build_plan(_partition(), "2026-12-15T00:00:00Z")
    assert constant == Decimal(7)
    assert counts == {"hrv": 10, "recovery": 20, "load": 20}
    assert len(requests) == 20  # the departure row and the steps-only row are untouched
    for _, req, parts in requests:
        cond = req["ConditionExpression"]
        assert "attribute_not_exists(garmin_quality_repair)" in cond
        assert "recovery_time_hours = :rm" in cond
        if "hrv" in parts:
            assert "REMOVE hrv_weekly_average" in req["UpdateExpression"]
        removed = req["UpdateExpression"].partition("REMOVE ")[2].split(", ")
        assert "garmin_chronic_load" not in removed  # tagged, never removed


def test_apply_rerun_and_revert_round_trip():
    original = _partition()
    table = FakeTable(original)
    _, requests, _ = repair.build_plan(table.query()["Items"], "2026-12-15T00:00:00Z")
    assert repair._write_all(table, [r for _, r, _ in requests]) == (20, 0)

    after = table.rows
    one = after["DATE#2026-01-01"]
    assert "hrv_weekly_average" not in one and one[gq.HRV_VENDOR_RAW_FIELD] == Decimal(511)
    assert one["recovery_time_hours"] == Decimal("1.67") and one[gq.RECOVERY_MINUTES_FIELD] == Decimal(100)
    assert one["garmin_chronic_load"] == Decimal(7) and one[gq.LOAD_DEFAULT_FIELD] is True
    assert after["DATE#2026-01-02"]["hrv_weekly_average"] == Decimal(32)  # a real value is not touched
    # a repaired row read through the seam is not converted a second time
    assert gq.clean_garmin_row(one)["recovery_time_hours"] == Decimal("1.67")

    # re-run: nothing planned; a stale plan's writes fail their conditions and are skipped
    _, again, _ = repair.build_plan(table.query()["Items"], "2026-12-16T00:00:00Z")
    assert again == []
    assert repair._write_all(table, [r for _, r, _ in requests]) == (0, 20)

    reverts = [q for q in (repair.revert_row(r) for r in table.query()["Items"]) if q]
    assert repair._write_all(table, reverts) == (20, 0)
    assert table.rows == {r["sk"]: r for r in original}  # exact restore


def test_the_script_never_deletes_a_row_and_installs_the_write_guard():
    src = open(os.path.join(ROOT, "deploy", "repair_garmin_sentinels_6682.py")).read()
    assert "delete_item" not in src and "batch_write" not in src
    assert "install_prod_write_guard()" in src
