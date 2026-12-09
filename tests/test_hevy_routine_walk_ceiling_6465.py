"""tests/test_hevy_routine_walk_ceiling_6465.py — the routine walk is bounded, and its bound is a raise, never a quiet
"not found" (#6465).

PR #6514 made `iter_routines` read every page the account reports, which removed the 100-routine horizon that let a
replayed commit POST a duplicate. It also removed every hard bound: the walk ended only on `page_count`, a short page,
or a page with no unseen routine. A listing that mis-reports `page_count` (or omits it and keeps serving full pages of
fresh ids) walked until the Lambda timed out. Now the walk stops at `ROUTINE_PAGE_LIMIT` pages and RAISES
`RoutineListTruncated` when more pages remain; it never truncates silently. The strict lookup turns that into
`HevyRetryable` so an unlanded replay refuses instead of POSTing blind. A walk that ends inside the ceiling is unchanged.

Fixture = the wire: the real walk, lookup and create code against the in-memory Hevy (Hevy's `{page, page_count,
routines}` listing, pageSize capped at 10; tests/hevy_identity_fakes), or a bare `list_routines` stand-in where the test
needs a listing Hevy should never serve. Ids and titles are synthetic.
"""

from __future__ import annotations

import logging

import pytest
from training import hevy_write_client as wc

from tests.hevy_identity_fakes import install_hevy, wire_exercises

FOLDER = 700


def _posts(hevy):
    return [c for c in hevy.calls if c == ("POST", "/v1/routines")]


def _list_reads(hevy):
    return [c for c in hevy.calls if c == ("GET", "/v1/routines")]


def _runaway_listing(pages_read, page_count=None, guard=None):
    """A listing that never ends: every page is full and new. `page_count` is what each page reports (None omits it).
    `guard` fails the test outright if the walk reads past it — without the ceiling the walk would otherwise spin forever.
    `pytest.fail` raises a BaseException, so no fail-soft `except Exception` in the code under test can swallow it."""
    guard = guard if guard is not None else wc.ROUTINE_PAGE_LIMIT + 5

    def _list(page=1, page_size=10, throttle=True):
        pages_read.append(page)
        if page > guard:
            pytest.fail(f"the routine walk read page {page} and kept going: it has no ceiling")
        body = {"page": page, "routines": [{"id": f"run-{page}-{i}", "title": f"synthetic {page} {i}"} for i in range(page_size)]}
        if page_count is not None:
            body["page_count"] = page_count
        return body

    return _list


def test_a_routine_at_row_140_of_150_is_found_by_the_lookup_and_nothing_is_posted(monkeypatch):
    """More than 100 routines across 15 pages: the idempotency lookup reads every page and links, never POSTs."""
    hevy = install_hevy(monkeypatch)
    hevy.seed(150, FOLDER)
    rows = [r["id"] for r in hevy.listing()]
    target = rows[139]
    hevy.routines[target]["title"] = "Synthetic - Lower - 9 - 1"

    resp = wc.create_routine({"routine": {"title": "Synthetic - Lower - 9 - 1", "exercises": wire_exercises("AAAA0003")}})

    assert resp.get("linked_existing") is True and resp["routine"]["id"] == target, resp
    assert _posts(hevy) == [], "a routine past row 100 was not seen and a duplicate was POSTed"
    assert len(_list_reads(hevy)) == 14, "the walk stops at the page holding the match (row 140 is on page 14)"


def test_a_runaway_page_count_raises_at_the_ceiling_instead_of_walking_forever(monkeypatch):
    pages: list[int] = []
    monkeypatch.setattr(wc, "list_routines", _runaway_listing(pages, page_count=10**6))

    with pytest.raises(wc.RoutineListTruncated, match="ceiling"):
        list(wc.iter_routines())
    assert pages == list(range(1, wc.ROUTINE_PAGE_LIMIT + 1)), "the walk reads exactly the ceiling's pages, then raises"


def test_an_unreported_page_count_with_endless_full_pages_also_raises(monkeypatch):
    pages: list[int] = []
    monkeypatch.setattr(wc, "list_routines", _runaway_listing(pages, page_count=None))

    with pytest.raises(wc.RoutineListTruncated, match="unreported"):
        list(wc.iter_routines())
    assert len(pages) == wc.ROUTINE_PAGE_LIMIT


def test_the_strict_lookup_refuses_a_truncated_walk_instead_of_answering_not_found(monkeypatch):
    """The replay path (`routine_identity.create_once`) calls the strict lookup: a walk that could not finish must not
    read as "the routine is absent, POST it"."""
    pages: list[int] = []
    monkeypatch.setattr(wc, "list_routines", _runaway_listing(pages, page_count=10**6))

    with pytest.raises(wc.HevyRetryable, match="earlier push may have landed") as exc:
        wc.find_routine_by_title("Synthetic - Upper - 1 - 1", strict=True)
    assert isinstance(exc.value.__cause__, wc.RoutineListTruncated)


def test_the_fail_soft_lookup_names_the_truncation_in_its_warning(monkeypatch, caplog):
    """The non-strict pre-flight keeps its documented contract (a blocked push is worse than a recoverable duplicate),
    but the miss is logged by name, never silent."""
    monkeypatch.setattr(wc, "list_routines", _runaway_listing([], page_count=10**6))

    with caplog.at_level(logging.WARNING, logger="hevy_write_client"):
        assert wc.find_routine_by_title("Synthetic - Upper - 1 - 1") is None
    assert any("lookup failed" in r.getMessage() and "ceiling" in r.getMessage() for r in caplog.records), caplog.text


def test_an_account_that_fills_the_ceiling_exactly_completes_and_one_more_routine_raises(monkeypatch):
    """The boundary, on the in-memory Hevy with a small ceiling: `page_count == ROUTINE_PAGE_LIMIT` is a complete walk;
    one routine past it is a raise."""
    monkeypatch.setattr(wc, "ROUTINE_PAGE_LIMIT", 12)
    hevy = install_hevy(monkeypatch)
    hevy.seed(120, FOLDER)
    assert len(list(wc.iter_routines())) == 120
    assert len(_list_reads(hevy)) == 12

    hevy.seed(1, FOLDER, start=120)
    with pytest.raises(wc.RoutineListTruncated):
        list(wc.iter_routines())


def test_an_account_past_the_headroom_logs_a_warning_long_before_the_raise(monkeypatch, caplog):
    monkeypatch.setattr(wc, "ROUTINE_PAGE_LIMIT", 10)
    hevy = install_hevy(monkeypatch)
    hevy.seed(80, FOLDER)  # 8 pages = 80% of a 10-page ceiling

    with caplog.at_level(logging.WARNING, logger="hevy_write_client"):
        assert len(list(wc.iter_routines())) == 80
    warnings = [r for r in caplog.records if "routine pages" in r.getMessage()]
    assert len(warnings) == 1, "one headroom warning per walk, not one per page"


def test_control_an_account_inside_the_headroom_walks_quietly(monkeypatch, caplog):
    monkeypatch.setattr(wc, "ROUTINE_PAGE_LIMIT", 10)
    hevy = install_hevy(monkeypatch)
    hevy.seed(70, FOLDER)

    with caplog.at_level(logging.WARNING, logger="hevy_write_client"):
        assert len(list(wc.iter_routines())) == 70
    assert not [r for r in caplog.records if "routine pages" in r.getMessage()]


def test_the_ceiling_leaves_real_headroom_over_the_account():
    """105 routines on 2026-12-06 (the #6465 ship note) = 11 pages. The ceiling is a runaway bound, not a horizon the
    account will reach: keep it well clear of the headroom warning today."""
    assert wc.ROUTINE_PAGE_LIMIT * wc.ROUTINE_PAGE_HEADROOM >= 11 * 5
