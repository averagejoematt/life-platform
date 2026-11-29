"""tests/test_routine_list_paging_6388.py — `manage_hevy_routine list` returns every match, or says it is cut.

THE DEFECT (#6388). The listing was ONE index Query with `Limit` (default 50) and no `LastEvaluatedKey` loop, and the
status filter ran AFTER that cut: November held 30 drafts among more than 50 routines, and `list status=draft` showed 5.
No flag said the answer was partial.

Fixture = the wire: the paged fake DynamoDB stops a Query at `Limit` (and at a small page size standing in for the 1 MB
cut) and hands back `LastEvaluatedKey`, as DynamoDB does; routines are written through the real `put_versioned`, so the
index rows are the ones production writes.
"""

from __future__ import annotations

import pytest
from training import routine_repo
from training.routine_ir import RoutineSpec

from tests.hevy_identity_fakes import install_store


def _seed(n_active: int, n_draft: int):
    rid = 0
    for status, n in (("active", n_active), ("draft", n_draft)):
        for i in range(n):
            rid += 1
            day = f"2026-11-{(i % 28) + 1:02d}"
            routine_repo.put_versioned(
                RoutineSpec(
                    routine_id=f"r-{rid:03d}", target_date=day, archetype="upper", status=status, created_at=f"{day}T02:00:00+00:00"
                )
            )


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setattr("common.pacific_time.pacific_today", lambda: "2026-11-29")
    return install_store(monkeypatch, page_size=7)


def test_thirty_drafts_among_more_routines_all_come_back_under_a_status_filter(store):
    _seed(n_active=40, n_draft=30)
    out = routine_repo.list_for_tool({"start_date": "2026-11-01", "end_date": "2026-11-30", "status": "draft"})
    assert out["count"] == 30, out["count"]
    assert {r["status"] for r in out["routines"]} == {"draft"}
    assert out["truncated"] is False
    assert len(store.queries) > 1 and any("ExclusiveStartKey" in q for q in store.queries), "the Query was paged"


def test_a_deliberate_cap_sets_truncated(store):
    _seed(n_active=0, n_draft=30)
    out = routine_repo.list_for_tool({"start_date": "2026-11-01", "end_date": "2026-11-30", "status": "draft", "limit": 10})
    assert out["count"] == 10 and out["truncated"] is True and out["matched"] == 30


def test_the_walk_cap_sets_truncated(store, monkeypatch):
    monkeypatch.setattr(routine_repo, "LIST_SCAN_CAP", 12)
    _seed(n_active=0, n_draft=20)
    out = routine_repo.list_for_tool({"start_date": "2026-11-01", "end_date": "2026-11-30"})
    assert out["count"] == 12 and out["truncated"] is True


def test_NEGATIVE_CONTROL_a_single_page_result_is_unchanged(store):
    _seed(n_active=2, n_draft=3)
    out = routine_repo.list_for_tool({"start_date": "2026-11-01", "end_date": "2026-11-30"})
    assert out["count"] == 5 and out["truncated"] is False
    assert [r["target_date"] for r in out["routines"]] == sorted(r["target_date"] for r in out["routines"])
    everything = routine_repo.list_by_date_range("2026-11-01", "2026-11-30")
    assert len(everything) == 5 and routine_repo.list_by_date_range("2026-11-01", "2026-11-30", limit=3) == everything[:3]
