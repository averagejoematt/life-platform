"""tests/test_predraft_single_start_6334.py — one nightly pre-draft run per target date at a time (#6334).

The live shape (warmer logs, 2026-11-16 → 11-30): on four nights the 19:00 PT run (START 03:00:04Z) and the Hevy
ingest trigger (START 03:00:15Z) drafted the same target date at once; the scheduled run lost on `RoutineConflict`
and logged `outcome=failed`. The issue also names an at-least-once redelivery of the scheduled event. Both are
driven here through the real entries (`nightly_predraft.lambda_entry`, `predraft_ingest._gate_and_run`), with the
claim ledger an in-memory table that EVALUATES the ledger's ConditionExpression (`tests/reading_fakes.py`).

  1. a redelivered scheduled start, arriving while the first is mid-draft → `duplicate`; ONE draft, ONE datapoint;
  2. the ingest start beside the scheduled one → it waits, then runs after it (never two runs at once, no failure);
  3. a stale claim (older than the warmer's timeout) is taken over; a fresh one is not (control);
  4. a different target date is unaffected;
  5. the claim is released after every run (a later start runs and finds the draft: `exists`, still one draft);
  6. an unwritable ledger fails OPEN (the run proceeds, named `unguarded`);
  7. the window is pinned to the warmer's CDK timeout.
"""

from __future__ import annotations

import ast
import json
import os
import threading
import time
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

from reading_fakes import FakeTable  # noqa: E402 - tests/ is on sys.path
from training.routine_ir import RoutineSpec, deserialize, serialize  # noqa: E402

from mcp import (
    idempotency,  # noqa: E402
    nightly_predraft as npd,  # noqa: E402
    predraft_claim as pc,  # noqa: E402
    predraft_ingest,  # noqa: E402
)

ROOT = Path(__file__).resolve().parents[1]
STACK = ROOT / "cdk" / "stacks" / "mcp_stack.py"
TODAY, TARGET, OTHER = "2026-09-23", "2026-09-24", "2026-09-25"
LIFTING = {"label": "Upper-heavy (session 1 of 4)", "archetype": "upper", "session_role": "upper_heavy", "prescription": {"x": 1}}
CRITICS = {
    "verdicts": [{"critic": "joints_tendons", "verdict": "approve"}],
    "binding": {"routine_id": "x", "version": 1, "content_hash": "x"},
    "model_ran": True,
    "veto": False,
    "recheck": {"passed": True},
    "ran_at": "2026-09-24T03:00:10Z",
}


class _LockedTable(FakeTable):
    """The ledger fake, made atomic across threads (DynamoDB's conditional put is)."""

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()

    def put_item(self, **kw):
        with self._lock:
            return super().put_item(**kw)


class _BrokenTable:
    def put_item(self, **_kw):
        raise RuntimeError("ProvisionedThroughputExceededException")

    def get_item(self, **_kw):
        raise RuntimeError("down")


class _World:
    """A routine repo (serialize/deserialize on every write), a drafting engine that counts, and the claim ledger."""

    def __init__(self, table=None):
        self.items: dict[str, dict] = {}
        self.table = table if table is not None else _LockedTable()
        self.drafts: list[str] = []
        self.in_run = 0
        self.max_in_run = 0
        self.lock = threading.Lock()
        self.on_draft = None  # a hook fired inside the draft — the moment a second start arrives

    # the routine repository
    def get_current(self, rid):
        item = self.items.get(rid)
        return deserialize(json.loads(json.dumps(item, default=str))) if item else None

    def put_versioned(self, ir):
        self.items[ir.routine_id] = serialize(ir)

    def list_by_date_range(self, start, end, limit=100):
        return [self.get_current(rid) for rid, it in self.items.items() if start <= it["target_date"] <= end]

    # the engine
    def draft(self, target_date):
        with self.lock:
            self.in_run += 1
            self.max_in_run = max(self.max_in_run, self.in_run)
        try:
            if self.on_draft:
                self.on_draft()
            self.drafts.append(target_date)
            rid = f"r-{target_date}"
            self.put_versioned(RoutineSpec(routine_id=rid, target_date=target_date, archetype="upper", created_by="cron"))
            return {"status": "drafted", "ideal_routine_id": rid}
        finally:
            with self.lock:
                self.in_run -= 1

    def stage_2(self, target_date, rid):
        ir = self.get_current(rid)
        ir.inputs_snapshot = {**ir.inputs_snapshot, "critics": CRITICS}
        ir.version += 1
        self.put_versioned(ir)
        return {"critics": {**CRITICS, "routine_version": ir.version}}

    def patches(self, stack):
        stack.enter_context(patch("training.routine_repo.get_current", side_effect=self.get_current))
        stack.enter_context(patch("training.routine_repo.put_versioned", side_effect=self.put_versioned))
        stack.enter_context(patch("training.routine_repo.list_by_date_range", side_effect=self.list_by_date_range))
        stack.enter_context(patch("common.pacific_time.pacific_today", return_value=TODAY))
        stack.enter_context(patch.object(pc, "_default_table", return_value=self.table))
        stack.enter_context(patch.object(npd, "sweep_expired", return_value={"archived": []}))
        stack.enter_context(patch.object(npd, "scheduled_session", return_value=LIFTING))
        stack.enter_context(patch.object(npd, "_switch", return_value={"source": "charter", "shadow": {"due": False}}))
        stack.enter_context(patch.object(npd, "_disruption", return_value={}))
        stack.enter_context(patch.object(npd, "_draft", side_effect=self.draft))
        stack.enter_context(patch.object(npd, "_stage_2", side_effect=self.stage_2))
        stack.enter_context(patch.object(npd, "_note_lint", return_value={"state": "off"}))
        stack.enter_context(patch.object(npd, "coach_context_brief", return_value={}))
        stack.enter_context(patch.object(npd, "_charter_version", return_value=None))
        for leg in (
            "_may_tracker_leg",
            "_fitness_battery_leg",
            "_calibration_leg",
            "_titration_leg",
            "_weekly_checkin_leg",
            "_fuel_loop_leg",
        ):
            stack.enter_context(patch.object(npd, leg, return_value={}))
        stack.enter_context(patch.object(npd, "_block_record", return_value=[]))
        stack.enter_context(patch.object(predraft_ingest, "credited_ids", side_effect=lambda ids, rows, day: list(ids)))

    def row(self, target=TARGET):
        return self.table.store.get((idempotency.LEDGER_PK, f"{pc.SCOPE}#{target}"))


@pytest.fixture
def world():
    w = _World()
    with ExitStack() as stack:
        w.patches(stack)
        yield w


def _scheduled(event=None):
    return json.loads(npd.lambda_entry(event if event is not None else dict(npd.JOB["event"]))["body"])


def _datapoints(out: str) -> list[dict]:
    return [json.loads(ln) for ln in out.splitlines() if ln.startswith("{") and npd.JOB["metric_name"] in ln]


def _seed(table, target, start, age_s):
    """A claim as another start would have left it, `age_s` seconds ago."""
    then = datetime.now(timezone.utc) - timedelta(seconds=age_s)
    idempotency.record(table, pc.SCOPE, target, {"start": start}, now=then)  # the ledger's own unconditional put


# ── 1. a redelivered scheduled start ──────────────────────────────────────────────────────
def test_a_redelivered_scheduled_start_mid_draft_is_a_duplicate_one_draft_one_datapoint(world, capsys):
    second: list[dict] = []
    world.on_draft = lambda: second.append(_scheduled()) if not second else None
    first = _scheduled()
    points = _datapoints(capsys.readouterr().out)
    offenders = []
    if first.get("outcome") != npd.DRAFTED:
        offenders.append(("the first start did not draft", first.get("outcome"), first.get("error")))
    if [s.get("outcome") for s in second] != [pc.DUPLICATE] or (second and second[0]["claim"].get("held_by") != pc.SCHEDULED):
        offenders.append(("the redelivered start was not a duplicate of the scheduled one", second))
    if world.drafts != [TARGET]:
        offenders.append(("not exactly one draft", world.drafts))
    if [p[npd.JOB["metric_name"]] for p in points] != [1]:
        offenders.append(("the dead-man saw other than ONE honest datapoint (the holder's)", points))
    assert not offenders, offenders


# ── 2. the live shape: the ingest trigger beside the scheduled run ────────────────────────
def test_the_ingest_start_beside_the_scheduled_run_waits_then_runs_never_concurrently(world, monkeypatch):
    in_draft, go = threading.Event(), threading.Event()

    def hold():  # the scheduled run, mid-draft, until the ingest start has seen the claim
        in_draft.set()
        assert go.wait(5)

    real_sleep = time.sleep

    def fake_sleep(_s):  # the poll interval, shortened; the first one lets the scheduled run finish
        go.set()
        real_sleep(0.02)

    world.on_draft = hold
    monkeypatch.setattr(pc.time, "sleep", fake_sleep)
    results: dict[str, dict] = {}
    a = threading.Thread(target=lambda: results.__setitem__("scheduled", _scheduled()))
    a.start()
    assert in_draft.wait(5)
    world.on_draft = None
    results["ingest"] = predraft_ingest._gate_and_run(["w-evening"], TARGET)
    a.join(5)
    offenders = []
    if results["scheduled"].get("outcome") != npd.DRAFTED:
        offenders.append(("the scheduled run did not draft", results["scheduled"].get("outcome"), results["scheduled"].get("error")))
    ingest = results["ingest"]
    if ingest.get("outcome") != npd.EXISTS or not (ingest.get("claim") or {}).get("waited_s"):
        offenders.append(("the ingest start did not wait for the scheduled run and then run", ingest.get("outcome"), ingest.get("claim")))
    if world.max_in_run != 1 or world.drafts != [TARGET]:
        offenders.append(("two runs drafted at once, or more than one draft", world.max_in_run, world.drafts))
    assert not offenders, offenders


def test_a_redelivered_ingest_invoke_is_a_duplicate_at_once(world):
    _seed(world.table, TARGET, pc.ingest_start(["w-evening"]), age_s=5)
    out = predraft_ingest._gate_and_run(["w-evening"], TARGET)
    assert out["outcome"] == pc.DUPLICATE and out["claim"]["waited_s"] == 0 and world.drafts == []


def test_a_holder_that_never_finishes_inside_the_wait_leaves_a_duplicate(world, monkeypatch):
    monkeypatch.setattr(pc.time, "sleep", lambda _s: None)
    _seed(world.table, TARGET, pc.SCHEDULED, age_s=5)
    out = predraft_ingest._gate_and_run(["w-evening"], TARGET)
    assert out["outcome"] == pc.DUPLICATE and out["claim"]["waited_s"] >= pc.WAIT_S and world.drafts == []


# ── 3. stale takeover, with its control ───────────────────────────────────────────────────
def test_a_stale_claim_is_taken_over_and_a_fresh_one_is_not(world):
    _seed(world.table, TARGET, pc.SCHEDULED, age_s=10)
    fresh = _scheduled()
    _seed(world.table, TARGET, pc.SCHEDULED, age_s=pc.WINDOW_S + 5)  # the holder died at the Lambda timeout
    stale = _scheduled()
    assert (fresh["outcome"], stale["outcome"]) == (pc.DUPLICATE, npd.DRAFTED), (fresh, stale)
    assert world.drafts == [TARGET]


# ── 4. another date ───────────────────────────────────────────────────────────────────────
def test_a_claim_on_one_date_does_not_touch_another(world):
    _seed(world.table, TARGET, pc.SCHEDULED, age_s=10)
    out = _scheduled({"job": "nightly_predraft", "target_date": OTHER})
    assert out["outcome"] == npd.DRAFTED and world.drafts == [OTHER]
    assert world.row(TARGET)["released"] is False, "the other date's live claim was touched"


# ── 5. release after every run ────────────────────────────────────────────────────────────
def test_the_claim_is_released_after_every_run_and_a_later_start_finds_the_draft(world):
    first = _scheduled()
    released_after_success = world.row()["released"]
    later = _scheduled()
    with patch.object(npd, "run", side_effect=RuntimeError("boom")):
        crashed = _scheduled()
    assert (first["outcome"], later["outcome"], crashed["outcome"]) == (npd.DRAFTED, npd.EXISTS, npd.FAILED)
    assert released_after_success is True and world.row()["released"] is True
    assert world.drafts == [TARGET], "a sequential second start drafted again"


# ── 6. fail open ──────────────────────────────────────────────────────────────────────────
def test_an_unwritable_ledger_runs_the_start_unguarded():
    w = _World(table=_BrokenTable())
    with ExitStack() as stack:
        w.patches(stack)
        out = _scheduled()
    assert out["outcome"] == npd.DRAFTED and out["claim"]["state"] == "unguarded"


def test_the_summary_line_names_the_claim(world, caplog):
    caplog.set_level("INFO", logger="nightly_predraft")
    _seed(world.table, TARGET, pc.SCHEDULED, age_s=10)
    _scheduled()
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("NIGHTLY_PREDRAFT_SUMMARY"))
    body = json.loads(line.split(" ", 1)[1])
    assert body["outcome"] == pc.DUPLICATE and body["claim"]["held_by"] == pc.SCHEDULED


# ── 7. the window ↔ the warmer's timeout ──────────────────────────────────────────────────
def test_the_takeover_window_outlasts_the_warmers_cdk_timeout():
    tree = ast.parse(STACK.read_text(encoding="utf-8"))
    timeouts = [
        ast.literal_eval(next(k.value for k in call.keywords if k.arg == "timeout_seconds"))
        for call in ast.walk(tree)
        if isinstance(call, ast.Call)
        and any(k.arg == "function_name" and getattr(k.value, "id", None) == "WARMER_FUNCTION_NAME" for k in call.keywords)
    ]
    assert timeouts == [pc.WARMER_TIMEOUT_S], timeouts
    assert pc.WINDOW_S > pc.WARMER_TIMEOUT_S
