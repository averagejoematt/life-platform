"""test_corrections_select_by_relevance_6312.py — the per-coach bound is filled by relevance to the
receiving coach, not by recency across seats (#6312 follow-up, owner direction 2026-12-07).

#6313 folded the retired "training" seat into the physical coach (`persona_registry.ABSORBED_BY`).
With the live shape — 11 open corrections: 9 tagged `training`, 1 `physical`, 1 `mind` — the
newest-first bound of 5 filled with training rows and the one row logged to the physical coach's
OWN seat reached no coach at all. `coach_corrections.select_within_bound` reserves one slot per
seat the coach answers for, then fills by the #6149 rank order. All three readers (brief, Telegram
chat block, session packet) reach it through `open_corrections_for`, and each is exercised here.

Negative control: every test marked "RED ON MAIN" fails against the pre-fix `open_corrections_for`
(pure rank order, `scoped[:limit]`). Offline; clock-free (every row is written at a fixed instant and
stamped with its cycle, and the cycle is supplied, never read). Texts and ids are synthetic.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone

import pytest

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lambdas"))

from ai import ai_calls  # noqa: E402
from coach import coach_corrections as cc  # noqa: E402
from fakes import FakeDdbTable  # noqa: E402

CYCLE = 17
BOUND = cc.PROMPT_MEMORY_MAX_PER_COACH
UNRELATED = ("sleep_coach", "nutrition_coach", "glucose_coach", "labs_coach", "explorer_coach")


@pytest.fixture(autouse=True)
def _fixed_cycle(monkeypatch):
    monkeypatch.setattr(cc, "read_cycle", lambda *a, **k: CYCLE)


def _table():
    return FakeDdbTable(rows=[], query_hook=lambda t, **_kw: {"Items": list(t.store.values())})


def _write(table, coach, text, *, cid, day, surface="chat_coaching", cycle=CYCLE):
    ref = {"surface": surface, "coach": coach, "signal": cid}
    now = datetime.fromisoformat(f"{day}T18:00:00+00:00").astimezone(timezone.utc)
    return cc.write_correction(table, ref, text, "checkable-metric", now=now, correction_id=cid, cycle=cycle)


def _live_shape():
    """The live shape at 2026-12-07: 9 `training`, 1 `physical`, 1 `mind`, all open, all on chat_coaching.
    As live, the physical and mind rows are OLDER than the five newest training rows."""
    t = _table()
    training_days = ("2026-12-06", "2026-12-05", "2026-12-04", "2026-12-03", "2026-12-02", "2026-12-01", "2026-11-09", "2026-10-12")
    for n, day in enumerate(training_days):
        _write(t, "training", f"TRAINING-{n}: synthetic", cid=f"aaaa000{n}", day=day)
    _write(t, "training_coach", "TRAINING-8: synthetic", cid="aaaa0008", day="2026-09-30")  # the suffixed spelling, same seat
    _write(t, "physical", "PHYSICAL-0: synthetic", cid="bbbb0000", day="2026-11-08")
    _write(t, "mind", "MIND-0: synthetic", cid="cccc0000", day="2026-11-08")
    return t


def _texts(rows):
    return [r["correction_text"].split(":")[0] for r in rows]


def _block_lines(block):
    return [ln for ln in block.splitlines() if ln.startswith("- [")]


# ── the physical coach receives its own seat's correction, on every reader ──────────────
def test_brief_physical_coach_receives_the_physical_correction():
    """RED ON MAIN: the five newest training rows fill the bound and PHYSICAL-0 is dropped."""
    block = ai_calls._coach_corrections_block("physical_coach", table=_live_shape())
    assert "PHYSICAL-0" in block
    assert len(_block_lines(block)) == BOUND


def test_telegram_chat_block_for_the_performance_coach_receives_the_physical_correction():
    """RED ON MAIN (same displacement, through `chat_corrections_block`)."""
    for coach_id in ("physical", "physical_coach"):
        block = cc.chat_corrections_block(_live_shape(), coach_id)
        assert "PHYSICAL-0" in block, coach_id
        assert len(_block_lines(block)) == BOUND, coach_id


def test_session_packet_receives_the_physical_correction(monkeypatch):
    """RED ON MAIN: the packet reads as `training`, whose bound was also all-training."""
    import mcp.config
    from mcp import tools_coach_packet as pkt

    monkeypatch.setattr(mcp.config, "table", _live_shape())
    value, status = pkt._open_corrections("2026-12-07")
    labels = [v["correction_text"].split(":")[0] for v in value]
    assert status["state"] == "measured"
    assert "PHYSICAL-0" in labels and len(value) == BOUND
    assert sum(lab.startswith("TRAINING") for lab in labels) == BOUND - 1


# ── the training corrections still reach their coach; the bound and order hold ───────────
def test_training_corrections_still_reach_the_physical_coach_newest_first():
    """RED ON MAIN (the selected set). The newest four training rows keep their slots; the rest are bounded out."""
    rows = cc.open_corrections_for(_live_shape(), coach="physical_coach", surfaces=cc.OWNER_FACING_SURFACES)
    assert _texts(rows) == ["TRAINING-0", "TRAINING-1", "TRAINING-2", "TRAINING-3", "PHYSICAL-0"]
    assert [r["sk"] for r in rows] == sorted((r["sk"] for r in rows), reverse=True), "emitted in rank order (newest-first in class a)"


def test_the_bound_holds_on_every_coach_and_reader():
    t = _live_shape()
    for coach in ("physical_coach", "mind_coach") + UNRELATED:
        assert len(cc.open_corrections_for(t, coach=coach, surfaces=cc.OWNER_FACING_SURFACES)) <= BOUND, coach
    for limit in range(0, BOUND + 2):
        rows = cc.open_corrections_for(t, coach="physical_coach", surfaces=cc.OWNER_FACING_SURFACES, limit=limit)
        assert len(rows) == min(limit, 10), limit


def test_with_a_bound_of_one_the_coachs_own_seat_wins():
    """RED ON MAIN: with one slot the newest training row took it. Seats past the bound are ordered own seat first."""
    rows = cc.open_corrections_for(_live_shape(), coach="physical_coach", surfaces=cc.OWNER_FACING_SURFACES, limit=1)
    assert _texts(rows) == ["PHYSICAL-0"]
    rows = cc.open_corrections_for(_live_shape(), coach="training", surfaces=cc.OWNER_FACING_SURFACES, limit=1)
    assert _texts(rows) == ["TRAINING-0"], "the packet's own seat is `training`"


def test_a_seat_never_crowds_out_the_absorbed_seat_either():
    """RED ON MAIN. Symmetric: six newer PHYSICAL rows must not push every training row out of the physical coach's bound."""
    t = _table()
    for n in range(6):
        _write(t, "physical", f"PHYSICAL-{n}: synthetic", cid=f"dddd000{n}", day=f"2026-12-0{n + 1}")
    _write(t, "training", "TRAINING-OLD: synthetic", cid="eeee0000", day="2026-10-01")
    rows = cc.open_corrections_for(t, coach="physical_coach", surfaces=cc.OWNER_FACING_SURFACES)
    assert len(rows) == BOUND and "TRAINING-OLD" in _texts(rows)


# ── nothing reaches a coach it did not reach before ─────────────────────────────────────
def test_an_unrelated_coach_gets_nothing_new():
    t = _live_shape()
    for coach in UNRELATED:
        assert cc.open_corrections_for(t, coach=coach, surfaces=cc.OWNER_FACING_SURFACES) == [], coach
        assert ai_calls._coach_corrections_block(coach, table=t) == "", coach
        assert cc.chat_corrections_block(t, coach) == "", coach
    assert _texts(cc.open_corrections_for(t, coach="mind_coach", surfaces=cc.OWNER_FACING_SURFACES)) == ["MIND-0"]


def test_selection_never_widens_scope():
    """Every selected row is one `_item_ref_matches` already admits for that coach."""
    t = _live_shape()
    for coach in ("physical_coach", "training", "mind_coach") + UNRELATED:
        for r in cc.open_corrections_for(t, coach=coach, surfaces=cc.OWNER_FACING_SURFACES):
            assert cc._item_ref_matches(r, surface=None, coach=coach, surfaces=cc.OWNER_FACING_SURFACES), (coach, r["sk"])


# ── explicit corrections are never dropped for inferred ones ────────────────────────────
def test_explicit_rows_keep_their_slots_over_newer_coach_less_rows():
    """RED ON MAIN (PHYSICAL-0). Six newer coach-less rows take no slot from an explicit one."""
    t = _live_shape()
    for n in range(6):
        _write(t, None, f"SURFACE-WIDE-{n}: synthetic", cid=f"ffff000{n}", day=f"2026-12-0{n + 1}")
    rows = cc.open_corrections_for(t, coach="physical_coach", surfaces=cc.OWNER_FACING_SURFACES)
    assert _texts(rows) == ["TRAINING-0", "TRAINING-1", "TRAINING-2", "TRAINING-3", "PHYSICAL-0"]


def test_an_older_cycle_named_row_reserves_no_slot():
    """RED ON MAIN (PHYSICAL-0). The seat guarantee is for explicit CURRENT rows (#6149 class a); an older-cycle row stays ranked last."""
    t = _live_shape()
    _write(t, "physical", "PHYSICAL-PRIOR-CYCLE: synthetic", cid="9999aaaa", day="2026-12-07", cycle=CYCLE - 1)
    rows = cc.open_corrections_for(t, coach="physical_coach", surfaces=cc.OWNER_FACING_SURFACES)
    assert "PHYSICAL-PRIOR-CYCLE" not in _texts(rows) and "PHYSICAL-0" in _texts(rows)


def test_unreadable_cycle_still_reserves_the_seat(monkeypatch):
    """RED ON MAIN. The SSM-outage fallback stays newest-first, and the own seat still gets its slot."""
    monkeypatch.setattr(cc, "read_cycle", lambda *a, **k: None)
    rows = cc.open_corrections_for(_live_shape(), coach="physical_coach", surfaces=cc.OWNER_FACING_SURFACES)
    assert "PHYSICAL-0" in _texts(rows) and len(rows) == BOUND
    assert [r["sk"] for r in rows] == sorted((r["sk"] for r in rows), reverse=True)


def test_wildcard_coach_read_is_plain_rank_order():
    rows = cc.open_corrections_for(_live_shape(), coach=None, surfaces=cc.OWNER_FACING_SURFACES)
    assert len(rows) == BOUND and _texts(rows) == ["TRAINING-0", "TRAINING-1", "TRAINING-2", "TRAINING-3", "TRAINING-4"]
