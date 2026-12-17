"""#6679 — a truncated backfill must be visible, and "never ingested" must not read as "nothing happened".

What happened (2026-12-15): a chat asked for a weigh-in on a date the platform had never stored and
answered "no weigh-in". Measured against the Withings API the same day:
  * the one-time 2026-02-21 import missed three weigh-in days (2025-12-31, 2026-01-05, 2026-01-20) and
    kept ONE measure group per day, so 19 days where the scale stored pulse and weight as two groups
    with the same timestamp were left with the pulse only;
  * `get_date_range` returned `items: []` with nothing to say whether the days were inside the ingested
    span, and `get_freshness_status` read only the newest row, so it could not see a history that
    starts late.

Hermetic: an in-memory table double; no AWS, no vendor call.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from datetime import date, timedelta
from decimal import Decimal

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO)
sys.path.insert(0, os.path.join(_REPO, "lambdas"))

os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_REGION", "us-west-2")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "FAKE")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "FAKE")

import pytest  # noqa: E402
from common.pacific_time import pacific_today  # noqa: E402
from ingestion import (
    source_registry,  # noqa: E402
    withings_lambda as wl,  # noqa: E402
)

from mcp import core, tools_data, tools_labs  # noqa: E402

_spec = importlib.util.spec_from_file_location("backfill_withings_6679", os.path.join(_REPO, "deploy", "backfill_withings_6679.py"))
bf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bf)

PK = "USER#matthew#SOURCE#withings"


class _Table:
    """A partition double that honours the key ORDER, `Limit` and paging — the coverage reads depend on all three."""

    def __init__(self, rows_by_source):
        self.rows_by_source = rows_by_source
        self.queries = 0

    def query(self, **kwargs):
        self.queries += 1
        expr = kwargs["KeyConditionExpression"].get_expression()
        pk = expr["values"][0].get_expression()["values"][1]
        src = pk.rsplit("#", 1)[-1]
        rows = sorted(self.rows_by_source.get(src, []), key=lambda r: r["sk"], reverse=not kwargs.get("ScanIndexForward", True))
        start = kwargs.get("ExclusiveStartKey", {}).get("i", 0)
        limit = kwargs.get("Limit") or len(rows)
        page = rows[start : start + limit]
        out = {"Items": page}
        if start + limit < len(rows):
            out["LastEvaluatedKey"] = {"i": start + limit}
        return out

    def get_item(self, **_kwargs):
        return {}


def _row(src, day, **extra):
    return {"pk": f"USER#matthew#SOURCE#{src}", "sk": f"DATE#{day}", "date": day, **extra}


def _days_ago(n):
    return (date.fromisoformat(pacific_today()) - timedelta(days=n)).isoformat()


# ── 1. coverage_status: the words a caller can repeat ─────────────────────────


COV = {"earliest_date": "2012-06-04", "latest_date": "2026-12-15"}


@pytest.mark.parametrize(
    "start,end,rows,expected",
    [
        ("2011-01-01", "2011-12-31", False, "before_coverage"),
        ("2027-01-01", "2027-01-31", False, "after_coverage"),
        ("2012-01-01", "2012-07-01", True, "partly_outside_coverage"),
        ("2026-12-01", "2027-01-31", True, "partly_outside_coverage"),
        ("2025-12-28", "2026-01-03", False, "within_coverage"),
        ("2026-02-01", "2026-02-11", True, "within_coverage"),
    ],
)
def test_coverage_status_names_where_the_window_sits(start, end, rows, expected):
    status, _note = core.coverage_status(COV, start, end, rows)
    assert status == expected


def test_an_empty_window_inside_coverage_is_not_claimed_as_nothing_happened():
    """The exact chat failure: empty inside the span must carry a note that it is not proof of absence."""
    status, note = core.coverage_status(COV, "2025-12-28", "2026-01-03", False)
    assert status == "within_coverage"
    assert note and "not proof" in note


def test_a_window_with_rows_inside_coverage_carries_no_note():
    assert core.coverage_status(COV, "2026-02-01", "2026-02-11", True) == ("within_coverage", None)


def test_a_source_with_nothing_ingested_says_so():
    status, note = core.coverage_status({"earliest_date": None, "latest_date": None}, "2026-01-01", "2026-01-31", False)
    assert status == "no_ingested_data" and "says nothing" in note


# ── 2. source_coverage: both ends, as the read sees them ──────────────────────


def test_coverage_reads_both_ends_of_the_partition():
    t = _Table({"withings": [_row("withings", d) for d in ("2026-02-02", "2012-06-04", "2026-12-15")]})
    assert core.source_coverage("withings", tbl=t) == {"earliest_date": "2012-06-04", "latest_date": "2026-12-15"}


def test_hidden_rows_are_skipped_across_pages_not_answered_as_empty(monkeypatch):
    """A filter applied after `Limit` would answer "no rows" for a page of pilot rows; the edge read must page on."""
    monkeypatch.setattr(core._phase_filter, "source_reads_cross_phase", lambda _s: False)
    rows = [_row("withings", f"2025-01-{d:02d}", phase="pilot") for d in range(1, 31)]
    rows.append(_row("withings", "2026-03-01", phase="experiment"))
    t = _Table({"withings": rows})
    assert core.source_coverage("withings", tbl=t)["earliest_date"] == "2026-03-01"
    assert t.queries >= 3, "30 hidden rows over 25-item pages: the read had to page"


def test_a_derived_read_skips_superseded_rows():
    rows = [_row("withings", "2012-06-04", tombstone=True), _row("withings", "2013-01-01")]
    assert core.source_coverage("withings", tbl=_Table({"withings": rows}))["earliest_date"] == "2013-01-01"


def test_first_ingested_date_reads_every_phase():
    rows = [_row("withings", "2012-06-04", phase="pilot"), _row("withings", "2026-03-01", phase="experiment")]
    assert core.first_ingested_date("withings", tbl=_Table({"withings": rows})) == "2012-06-04"


# ── 3. get_date_range carries the coverage ────────────────────────────────────


def test_get_date_range_labels_a_window_before_coverage(monkeypatch):
    t = _Table({"withings": [_row("withings", "2012-06-04"), _row("withings", "2026-12-15")]})
    monkeypatch.setattr(tools_data, "table", t)
    monkeypatch.setattr(tools_data, "query_source", lambda *a, **k: [])
    out = tools_data.tool_get_date_range({"source": "withings", "start_date": "2011-01-01", "end_date": "2011-01-31"})
    assert out["items"] == []
    assert out["coverage_status"] == "before_coverage"
    assert out["coverage"]["earliest_date"] == "2012-06-04"
    assert "never ingested" in out["coverage_note"]


def test_get_date_range_aggregated_path_also_carries_coverage(monkeypatch):
    t = _Table({"withings": [_row("withings", "2012-06-04"), _row("withings", "2026-12-15")]})
    monkeypatch.setattr(tools_data, "table", t)
    monkeypatch.setattr(tools_data, "query_source", lambda *a, **k: [])
    out = tools_data.tool_get_date_range({"source": "withings", "start_date": "2010-01-01", "end_date": "2012-12-31"})
    assert "aggregated" in out and out["coverage_status"] == "partly_outside_coverage"


# ── 4. the regression the issue asks for: a truncated backfill fails the freshness check ──


def _freshness(monkeypatch, rows):
    monkeypatch.setattr(tools_labs, "table", _Table({"withings": rows}))
    return tools_labs.tool_get_freshness_status({"sources": ["withings"]})


def test_the_registry_declares_where_withings_history_starts():
    assert source_registry.history_start("withings") == "2012-06-04"


def test_a_truncated_backfill_fails_the_freshness_check(monkeypatch):
    """Fresh at the end, truncated at the start: the newest-row read alone answered green."""
    out = _freshness(monkeypatch, [_row("withings", "2026-02-02"), _row("withings", _days_ago(1))])
    stale = {s["source"]: s for s in out["stale_sources"]}
    assert "withings" in stale, out
    row = stale["withings"]
    assert row["status"] == "truncated_history" and row["truncated_start"] is True
    assert row["earliest_date"] == "2026-02-02" and row["history_start"] == "2012-06-04"
    assert out["stale_count"] == 1 and out["status"] != "green"


def test_control_a_complete_history_reads_fresh(monkeypatch):
    """The must-pass control: the same fresh end, with the start the vendor holds."""
    out = _freshness(monkeypatch, [_row("withings", "2012-06-04"), _row("withings", _days_ago(1))])
    assert [s["source"] for s in out["fresh_sources"]] == ["withings"]
    assert out["fresh_sources"][0]["earliest_date"] == "2012-06-04"
    assert out["stale_count"] == 0


def test_a_stale_and_truncated_source_is_counted_once(monkeypatch):
    out = _freshness(monkeypatch, [_row("withings", "2026-02-02"), _row("withings", "2026-03-01")])
    row = out["stale_sources"][0]
    assert row["status"] == "stale" and row["truncated_start"] is True
    assert out["stale_count"] == 1


def test_an_unreadable_start_never_moves_the_verdict(monkeypatch):
    monkeypatch.setattr(tools_labs, "first_ingested_date", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom")))
    out = _freshness(monkeypatch, [_row("withings", "2012-06-04"), _row("withings", _days_ago(1))])
    assert out["fresh_sources"][0]["earliest_date"] is None and out["stale_count"] == 0


def test_history_start_is_validated(monkeypatch):
    monkeypatch.setitem(source_registry.SOURCE_REGISTRY["withings"], "history_start", {"date": "2012-6-4", "evidence": "x"})
    with pytest.raises(ValueError):
        source_registry._validate_history_start()
    monkeypatch.setitem(source_registry.SOURCE_REGISTRY["withings"], "history_start", {"date": "2012-06-04"})
    with pytest.raises(ValueError):
        source_registry._validate_history_start()


# ── 5. the repair script's plan: exactly the two defect shapes, nothing else ──


def _grp(ts, *types_values):
    return {"date": ts, "attrib": 0, "category": 1, "measures": [{"type": t, "value": v, "unit": -2} for t, v in types_values]}


TS = 1546630799  # 2019-01-04T19:39:59Z — the live two-groups-one-timestamp shape


def test_the_lambda_parser_merges_two_groups_with_one_timestamp():
    """Why the repair replays through the Lambda: its parser already keeps both groups' fields."""
    rec = wl._parse_measurements({"measuregrps": [_grp(TS, (11, 6000)), _grp(TS, (1, 9000))]})
    assert rec["weight_kg"] == 90.0 and rec["heart_pulse"] == 60.0


def _plan(by_date, rows, last="2026-12-06"):
    return bf.plan(by_date, rows.get, wl.transform, last)


def test_plan_adds_only_the_fields_a_pulse_only_row_lacks():
    by_date = bf.bucket_by_date([_grp(TS, (11, 6000)), _grp(TS, (1, 9000))])
    rows = {"2019-01-04": {"heart_pulse_bpm": Decimal("60"), "measurement_timestamp": TS}}
    [(day, kind, fields)] = _plan(by_date, rows)
    assert (day, kind) == ("2019-01-04", "add-weight")
    assert {"weight_kg", "weight_lbs"} <= set(fields)
    assert "measurement_timestamp" not in fields, "a field the row holds is never overwritten"


def test_plan_creates_a_missing_weigh_in_and_leaves_matching_rows_alone():
    ts_missing, ts_ok = 1767182400, 1767873600  # 2025-12-31, 2026-01-08 (UTC)
    by_date = bf.bucket_by_date([_grp(ts_missing, (1, 9000)), _grp(ts_ok, (1, 9100))])
    rows = {"2026-01-08": {"weight_kg": Decimal("91.0")}}
    plan = {d: k for d, k, _ in _plan(by_date, rows)}
    assert plan == {"2025-12-31": "create", "2026-01-08": "ok"}


def test_plan_reports_a_disagreeing_weight_and_never_writes_it():
    by_date = bf.bucket_by_date([_grp(1767873600, (1, 9100))])
    [(_d, kind, fields)] = _plan(by_date, {"2026-01-08": {"weight_kg": Decimal("88.0")}})
    assert kind == "weight-differs" and fields == {}


def test_plan_skips_a_day_with_no_weight_and_the_lambda_owned_window():
    height_only = _grp(1689508800, (4, 180))  # 2023-07-16: height, not a weigh-in
    recent = _grp(1765584000 + 86400 * 365, (1, 9000))  # past `last`
    plan = _plan(bf.bucket_by_date([height_only, recent]), {})
    assert [(d, k) for d, k, _ in plan] == [("2023-07-16", "no-weight-from-vendor")]


def test_a_created_row_is_phase_tagged_and_decimal():
    item = bf.build_create_item("2025-12-31", {"weight_kg": 90.0}, lambda _d: "pilot", 1, "2026-12-15T00:00:00+00:00")
    assert item["phase"] == "pilot" and item["pk"] == PK and item["sk"] == "DATE#2025-12-31"
    assert isinstance(item["weight_kg"], Decimal)


def test_fetch_follows_the_vendor_paging():
    pages = [
        {"status": 0, "body": {"measuregrps": [_grp(TS, (1, 9000))], "more": 1, "offset": 7}},
        {"status": 0, "body": {"measuregrps": [_grp(TS + 86400, (1, 9000))], "more": 0}},
    ]
    seen = []

    def post(_tok, params):
        seen.append(params.get("offset"))
        return pages[len(seen) - 1]

    assert len(bf.fetch_all("t", "2019-01-01", "2019-01-31", [1], post=post)) == 2
    assert seen == [None, 7]


def test_fetch_stops_on_401_and_never_refreshes():
    with pytest.raises(SystemExit) as exc:
        bf.fetch_all("t", "2019-01-01", "2019-01-31", [1], post=lambda *_: {"status": 401})
    assert "never refreshes" in str(exc.value)
