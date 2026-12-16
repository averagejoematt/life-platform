"""#6681 — the MacroFactor mock-seed window is tagged synthetic, and every reader path skips it.

What #6679 found (2026-12-15): the 90 `macrofactor` rows 2025-11-24..2026-02-21 are the output of the deleted
`seeds/seed_macrofactor_mock.py` (one hard-coded `ingested_at`, reproduced 90/90 offline), and 668
`macrofactor_meals` rows were projected from them. Owner ruling: tag, never delete; readers skip the tag.

The tag is `synthetic=true` + the platform's existing `tombstone=true`, so these tests prove:
  1. the tag script selects by evidence (window AND stamp), refuses a changed partition, and is reversible;
  2. the MCP chokepoint and the site API's `_query_source` both drop a tagged row on a derived read;
  3. the meal backfill never re-projects a tagged day;
  4. an empty `get_nutrition` view says the window is before MacroFactor coverage.

Hermetic: in-memory table doubles; no AWS.
"""

from __future__ import annotations

import importlib.util
import os
import sys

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

from datetime import date, timedelta  # noqa: E402

import pytest  # noqa: E402

from mcp import core, tools_nutrition  # noqa: E402


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(_REPO, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tag = _load("tag_macrofactor_synthetic_6681", "deploy/tag_macrofactor_synthetic_6681.py")
backfill_meals = _load("backfill_meals", "deploy/backfill_meals.py")

RAW_PK = tag.RAW_PK
MEALS_PK = tag.MEALS_PK


def _mock_dates():
    d, out = date.fromisoformat(tag.WINDOW_FIRST), []
    while d.isoformat() <= tag.WINDOW_LAST:
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _raw(day, stamp=tag.MOCK_STAMP, **extra):
    return {"pk": RAW_PK, "sk": f"DATE#{day}", "date": day, "ingested_at": stamp, "food_log": [{"food": "x"}], "entries_count": 1, **extra}


def _meal(day, n, **extra):
    return {"pk": MEALS_PK, "sk": f"DATE#{day}#MEAL#{n:02d}", "date": day, **extra}


class _Table:
    """A partition double: pk equality, `Limit`/order/paging honoured, and UpdateItem recorded."""

    def __init__(self, rows):
        self.rows = rows
        self.updates = []

    def query(self, **kwargs):
        expr = kwargs["KeyConditionExpression"].get_expression()
        pk = expr["values"][0].get_expression()["values"][1]
        rows = sorted((r for r in self.rows if r["pk"] == pk), key=lambda r: r["sk"], reverse=not kwargs.get("ScanIndexForward", True))
        start = kwargs.get("ExclusiveStartKey", {}).get("i", 0)
        limit = kwargs.get("Limit") or len(rows)
        out = {"Items": rows[start : start + limit]}
        if start + limit < len(rows):
            out["LastEvaluatedKey"] = {"i": start + limit}
        return out

    def get_item(self, **_kwargs):
        return {}

    def update_item(self, **kwargs):
        self.updates.append(kwargs)
        return {}


def _full_partition():
    """The live shape: 90 mock days (668 meals across them), then real logging from 2026-02-23."""
    dates = _mock_dates()
    assert len(dates) == tag.EXPECTED_RAW
    rows = [_raw(d) for d in dates]
    meals = [_meal(d, n) for d in dates for n in range(1, 9)][: tag.EXPECTED_MEALS]
    real = [_raw("2026-02-23", stamp="2026-02-24T01:00:00Z"), _meal("2026-02-23", 1)]
    return rows + meals + real


# ── 1. the tag script: selection by evidence, a count lock, reversible ──────────────────────────


def test_selection_needs_both_the_window_and_the_mock_stamp():
    rows = [
        _raw("2025-12-01"),  # mock: tag
        _raw("2025-12-02", stamp="2026-03-01T00:00:00Z"),  # in window, real stamp: never tag
        _raw("2026-02-22"),  # mock stamp outside the window: never tag
        _raw("2025-12-03", tombstoned_reason=tag.REASON),  # already tagged
    ]
    to_tag, done = tag.select_raw(rows)
    assert [r["sk"] for r in to_tag] == ["DATE#2025-12-01"]
    assert [r["sk"] for r in done] == ["DATE#2025-12-03"]


def test_meals_are_selected_only_on_mock_dates():
    rows = [_meal("2025-12-01", 1), _meal("2025-12-01", 2), _meal("2026-02-23", 1)]
    to_tag, done = tag.select_meals(rows, {"2025-12-01"})
    assert [r["sk"] for r in to_tag] == ["DATE#2025-12-01#MEAL#01", "DATE#2025-12-01#MEAL#02"]
    assert done == []


def test_a_raw_tag_is_conditional_on_the_mock_stamp_and_sets_both_flags():
    req = tag.tag_request(RAW_PK, "DATE#2025-12-01", "2026-12-15T00:00:00Z", raw=True)
    assert "ingested_at = :stamp" in req["ConditionExpression"]
    assert "attribute_not_exists(tombstone)" in req["ConditionExpression"]
    assert req["ExpressionAttributeValues"][":stamp"] == tag.MOCK_STAMP
    for field in ("synthetic", "tombstone", "tombstoned_reason", "synthetic_reason", "tombstoned_at"):
        assert f"{field} = " in req["UpdateExpression"]
    meal_req = tag.tag_request(MEALS_PK, "DATE#2025-12-01#MEAL#01", "2026-12-15T00:00:00Z", raw=False)
    assert ":stamp" not in meal_req["ExpressionAttributeValues"]


def test_untag_removes_exactly_the_tag_fields_and_only_from_its_own_rows():
    req = tag.untag_request(RAW_PK, "DATE#2025-12-01")
    assert req["UpdateExpression"] == "REMOVE " + ", ".join(tag.TAG_FIELDS)
    assert req["ConditionExpression"] == "tombstoned_reason = :r"
    assert req["ExpressionAttributeValues"][":r"] == tag.REASON


def _run(monkeypatch, rows, *argv):
    import boto3

    t = _Table(rows)

    class _Res:
        def Table(self, _name):  # noqa: N802 — boto3's method name
            return t

    monkeypatch.setattr(boto3, "resource", lambda *_a, **_k: _Res())
    return tag.main(list(argv)), t


def test_dry_run_writes_nothing(monkeypatch):
    rc, t = _run(monkeypatch, _full_partition())
    assert rc == 0 and t.updates == []


def test_apply_tags_exactly_the_measured_rows(monkeypatch):
    rc, t = _run(monkeypatch, _full_partition(), "--apply")
    assert rc == 0
    keys = [u["Key"]["sk"] for u in t.updates]
    assert len(keys) == tag.EXPECTED_RAW + tag.EXPECTED_MEALS
    assert "DATE#2026-02-23" not in keys and "DATE#2026-02-23#MEAL#01" not in keys


def test_apply_is_refused_when_the_partition_changed(monkeypatch):
    rows = _full_partition()
    rows.remove(next(r for r in rows if r["sk"] == "DATE#2025-12-01"))
    rc, t = _run(monkeypatch, rows, "--apply")
    assert rc == 2 and t.updates == []


# ── 2. the read chokepoints drop a tagged row ───────────────────────────────────────────────────


def _tagged(row):
    return {**row, "synthetic": True, "tombstone": True, "tombstoned_reason": tag.REASON}


def test_mcp_query_source_skips_a_synthetic_tagged_row(monkeypatch):
    rows = [_tagged(_raw("2025-12-01")), _raw("2026-02-23", stamp="2026-02-24T01:00:00Z")]
    monkeypatch.setattr(core, "table", _Table(rows))
    got = core.query_source("macrofactor", "2025-11-01", "2026-03-01")
    assert [r["date"] for r in got] == ["2026-02-23"]


def test_mcp_query_source_skips_a_tagged_meal_row(monkeypatch):
    rows = [_tagged(_meal("2025-12-01", 1)), _meal("2026-02-23", 1)]
    monkeypatch.setattr(core, "table", _Table(rows))
    got = core.query_source("macrofactor_meals", "2025-11-01", "2026-03-01")
    assert [r["sk"] for r in got] == ["DATE#2026-02-23#MEAL#01"]


def test_site_api_query_source_skips_a_synthetic_tagged_row(monkeypatch):
    from web import site_api_common

    rows = [_tagged(_raw("2025-12-01")), _raw("2026-02-23", stamp="2026-02-24T01:00:00Z")]
    monkeypatch.setattr(site_api_common, "table", _Table(rows))
    got = site_api_common._query_source("macrofactor", "2025-11-01", "2026-03-01")
    assert [r["date"] for r in got] == ["2026-02-23"]


def test_coverage_starts_at_the_first_real_day(monkeypatch):
    rows = [_tagged(_raw(d)) for d in ("2025-11-24", "2025-12-01")] + [_raw("2026-02-23", stamp="2026-02-24T01:00:00Z")]
    cov = core.source_coverage("macrofactor", tbl=_Table(rows))
    assert cov["earliest_date"] == "2026-02-23"


# ── 3. the meal backfill never re-projects a tagged day ─────────────────────────────────────────


def test_meal_backfill_skips_tombstoned_raw_days():
    days = [_tagged(_raw("2025-12-01")), _raw("2026-02-23"), {"date": "2026-02-24", "food_log": []}]
    assert [d["date"] for d in backfill_meals.projectable_days(days)] == ["2026-02-23"]


# ── 4. get_nutrition names the coverage when a view is empty ───────────────────────────────────


def test_an_empty_nutrition_view_in_the_mock_window_reads_before_coverage(monkeypatch):
    monkeypatch.setattr(core, "source_coverage", lambda _src: {"earliest_date": "2026-02-23", "latest_date": "2026-12-14"})
    empty = {"error": "No MacroFactor data found for the requested range.", "start_date": "2025-12-01", "end_date": "2025-12-31"}
    result = core.annotate_empty_with_coverage(dict(empty), "macrofactor")
    assert result["coverage_status"] == "before_coverage"
    assert result["coverage"]["earliest_date"] == "2026-02-23"
    assert result["error"] == empty["error"]  # the original answer is kept, only annotated


@pytest.mark.parametrize("view", ["summary", "macros", "meal_timing", "micronutrients"])
def test_the_dispatcher_annotates_every_empty_view(monkeypatch, view):
    monkeypatch.setattr(core, "source_coverage", lambda _src: {"earliest_date": "2026-02-23", "latest_date": "2026-12-14"})
    monkeypatch.setattr(core, "table", _Table([]))
    result = tools_nutrition.tool_get_nutrition({"view": view, "start_date": "2025-12-01", "end_date": "2025-12-31"})
    assert result.get("error")
    assert result["coverage_status"] == "before_coverage"


def test_a_result_with_data_is_returned_untouched(monkeypatch):
    calls = []
    monkeypatch.setattr(core, "source_coverage", lambda _src: calls.append(1) or {})
    ok = {"days": 7, "start_date": "2026-03-01", "end_date": "2026-03-07"}
    assert core.annotate_empty_with_coverage(dict(ok), "macrofactor") == ok
    assert calls == []


def test_an_unreadable_coverage_never_changes_the_answer(monkeypatch):
    def boom(_src):
        raise RuntimeError("ddb down")

    monkeypatch.setattr(core, "source_coverage", boom)
    empty = {"error": "No MacroFactor data found.", "start_date": "2025-12-01", "end_date": "2025-12-31"}
    assert core.annotate_empty_with_coverage(dict(empty), "macrofactor") == empty
