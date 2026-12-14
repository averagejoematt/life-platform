"""tests/test_inter_coach_dialogue_retired_6395.py — inter-coach-dialogue stops with the narratives (#6395).

The weekly dispute airs the ensemble digest's ACTIVE# disagreement positions, which only the twice-weekly narratives
produce. #6395 retires it with them through the ONE constant the narrative stage already honours,
``narrative_cadence.RETIRED_ON``, instead of a schedule edit. Held here, every value synthetic and no live clock:

  * while ``RETIRED_ON`` is None (the committed value) the handler runs exactly as before: it reads the budget tier and
    the disagreement topics, and returns what it returned;
  * on and after ``RETIRED_ON`` it returns ``narratives_retired`` before ANY read: no tier read, no table query, no
    model call, no state-updater invoke;
  * the day before ``RETIRED_ON`` it still runs.
"""

from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
sys.path.insert(0, os.path.join(ROOT, "lambdas", "coach"))
os.environ.setdefault("TABLE_NAME", "life-platform-test")
os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

import inter_coach_dialogue_lambda as icd  # noqa: E402
from ai import budget_guard  # noqa: E402
from coach import narrative_cadence  # noqa: E402


class Table:
    """A synthetic table: records every query and returns no disagreement topics."""

    def __init__(self):
        self.queries = []

    def query(self, **kw):
        self.queries.append(kw)
        return {"Items": []}

    def put_item(self, **kw):  # pragma: no cover — reaching a write is the failure this file guards against
        raise AssertionError("the dialogue wrote while retired")


@pytest.fixture
def wired(monkeypatch):
    table, tiers = Table(), []
    monkeypatch.setattr(icd, "table", table)
    monkeypatch.setattr(icd, "load_influence_weights", lambda: {})
    monkeypatch.setattr(icd, "pacific_today", lambda: "2027-01-05")
    monkeypatch.setattr(budget_guard, "current_tier", lambda: tiers.append(1) or 0)
    return table, tiers


def test_committed_retired_on_is_none_so_the_guard_is_inert():
    assert narrative_cadence.RETIRED_ON is None, "RETIRED_ON is the owner's flip line; this PR must not set it"


def test_while_retired_on_is_none_the_handler_runs_as_before(monkeypatch, wired):
    table, tiers = wired
    monkeypatch.setattr(narrative_cadence, "RETIRED_ON", None)
    out = icd.lambda_handler({}, None)
    assert out["skipped"] == "no_qualifying_dispute" and out["topics_seen"] == 0
    assert tiers == [1] and len(table.queries) == 1, "the tier and the disagreement topics are read exactly as before"


def test_on_and_after_retired_on_nothing_is_read_and_no_dispute_airs(monkeypatch, wired):
    table, tiers = wired
    for day in ("2027-01-05", "2027-03-01"):
        monkeypatch.setattr(narrative_cadence, "RETIRED_ON", "2027-01-05")
        monkeypatch.setattr(icd, "pacific_today", lambda d=day: d)
        out = icd.lambda_handler({}, None)
        assert out == {"skipped": "narratives_retired", "retired_on": "2027-01-05", "day": day}
    assert tiers == [] and table.queries == [], "a retired run reads neither the tier nor the table"


def test_the_day_before_retired_on_the_dispute_still_runs(monkeypatch, wired):
    table, tiers = wired
    monkeypatch.setattr(narrative_cadence, "RETIRED_ON", "2027-01-06")
    out = icd.lambda_handler({}, None)
    assert out["skipped"] == "no_qualifying_dispute" and tiers == [1] and len(table.queries) == 1
