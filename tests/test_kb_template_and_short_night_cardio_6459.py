"""tests/test_kb_template_and_short_night_cardio_6459.py — two nightly-draft engine errors that each forced a chat repair (#6459).

1. THE KETTLEBELL TEMPLATE (2026-12-08). The kettlebell slot (`kettlebell_deadlift`) compiled to Hevy's Sumo Deadlift template.
   `hevy_template_cache.resolve_movement` read the S3 cache BEFORE the catalog hint, and the cache still held the hint it had
   promoted before the catalog moved the slot to his custom 'Deadlift (Kettlebell)' template (#6025). The catalog hint is now
   authoritative for a hinted movement — the rule `adherence_calc._ir_movement_to_template` already reads by — and a stale
   promoted entry is replaced when it is read. The cache still answers for a movement with no hint (a reconciled custom one).

2. THE SHORT NIGHT (2026-12-06). The live cardio fit dropped the week's hard conditioning dose on a short night that was the
   day's ONLY strain signal, while the measured readiness tier was green and the fatigue model itself read the day `normal`
   (one strain signal is noise to it). That is no longer a strained read on a measured green morning, nor (owner decision
   2026-12-10, delegated on #6459) on a measured yellow one; red readiness, a strained state, and a short night on a morning
   whose tier was not measured keep the drop.

Every value here is synthetic (template ids, tiers, minutes). Pure: no AWS — every S3 seam is stubbed or booby-trapped.
"""

from __future__ import annotations

import os
import pathlib
import sys
import time

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "lambdas"))
sys.path.insert(0, str(REPO))
os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("TABLE_NAME", "test-table")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

from training import (
    hevy_template_cache as tc,  # noqa: E402
    live_program as lp,  # noqa: E402
)
from training.hevy_template_cache import MovementUnmappable  # noqa: E402

STALE = "AAAA0001"  # synthetic: the template a superseded hint promoted (a barbell lift's)
CUSTOM = "00000000-0000-4000-8000-000000006459"  # synthetic: the custom template the catalog now names
RECONCILED = "BBBB0002"  # synthetic: a title-reconciled custom template (no catalog hint on purpose)

CATALOG = {
    "movements": {
        "kettlebell_deadlift": {"title": "Deadlift (Kettlebell)", "hevy_template_id_hint": CUSTOM, "primary_muscle": "other"},
        "no_hint_movement": {"title": "Synthetic Reconciled Lift", "primary_muscle": "back"},
        "hinted_fresh": {"title": "Synthetic Hinted Lift", "hevy_template_id_hint": "CCCC0003"},
    }
}


def _cache(**movements):
    return {"version": 1, "movements": {k: dict(v) for k, v in movements.items()}, "updated_at": 0, "loaded_at": time.time()}


@pytest.fixture(autouse=True)
def _reset():
    tc._reset_cache_for_tests()
    yield
    tc._reset_cache_for_tests()


# ── 1. the kettlebell template ─────────────────────────────────────────────────────────────
def test_a_stale_promoted_cache_entry_never_outranks_the_catalog_hint(monkeypatch):
    """The 2026-12-08 shape: the cache holds the superseded hint; the compiler must push the catalog's custom template, and
    the stale entry is replaced so the next read agrees. Fails before the fix (the cache was read first -> STALE)."""
    cache = _cache(kettlebell_deadlift={"hevy_template_id": STALE, "source": "hint", "set_at": 1})
    written = []
    monkeypatch.setattr(tc, "_load_cache", lambda: cache)
    monkeypatch.setattr(tc, "_load_catalog", lambda: CATALOG)
    monkeypatch.setattr(tc, "_write_s3_json", lambda key, payload: written.append((key, payload)))

    assert tc.resolve_movement("kettlebell_deadlift") == CUSTOM
    assert cache["movements"]["kettlebell_deadlift"]["hevy_template_id"] == CUSTOM
    assert written, "the stale entry is written back corrected"


def test_peek_reads_the_hint_first_and_never_writes(monkeypatch):
    """The read-only resolver (stall check, readback report, critics' evidence) agrees with the write path and never writes."""
    cache = _cache(kettlebell_deadlift={"hevy_template_id": STALE, "source": "hint", "set_at": 1})
    monkeypatch.setattr(tc, "_load_cache", lambda: cache)
    monkeypatch.setattr(tc, "_load_catalog", lambda: CATALOG)

    def _boom(*a, **k):
        raise AssertionError("peek_template_id must never write config/")

    monkeypatch.setattr(tc, "_write_s3_json", _boom)
    assert tc.peek_template_id("kettlebell_deadlift") == CUSTOM


def test_the_cache_still_answers_for_a_movement_with_no_hint(monkeypatch):
    """Control: a title-reconciled custom template (no hint on purpose) and a key the catalog no longer lists still resolve
    from the cache; an agreeing entry is returned without a write; no hint and no entry still fails loudly."""
    cache = _cache(
        no_hint_movement={"hevy_template_id": RECONCILED, "source": "reconciled", "set_at": 1},
        retired_key={"hevy_template_id": "DDDD0004", "source": "hint", "set_at": 1},
        hinted_fresh={"hevy_template_id": "CCCC0003", "source": "hint", "set_at": 1},
    )
    monkeypatch.setattr(tc, "_load_cache", lambda: cache)
    monkeypatch.setattr(tc, "_load_catalog", lambda: CATALOG)

    def _boom(*a, **k):
        raise AssertionError("an agreeing or unhinted cache hit never writes")

    monkeypatch.setattr(tc, "_write_s3_json", _boom)
    assert tc.resolve_movement("no_hint_movement") == RECONCILED
    assert tc.resolve_movement("retired_key") == "DDDD0004"
    assert tc.resolve_movement("hinted_fresh") == "CCCC0003"
    assert tc.peek_template_id("no_hint_movement") == RECONCILED
    cache["movements"].pop("no_hint_movement")
    with pytest.raises(MovementUnmappable):
        tc.resolve_movement("no_hint_movement")


# ── 2. the short night on a green morning ──────────────────────────────────────────────────
@pytest.fixture
def fit_seams(monkeypatch):
    """The live fit with its library reads stubbed: the menu's machine is available, the host is upper-volume."""
    from training import live_balance, live_shape, live_week, selection_engine

    monkeypatch.setattr(selection_engine, "load_library_failsoft", lambda: {})
    monkeypatch.setattr(live_balance, "cardio_machine", lambda menu, lib: (menu, []))
    monkeypatch.setattr(lp, "live_rulings_hosts", lambda live: ["upper_volume"])
    monkeypatch.setattr(live_shape, "walk_prompt", lambda live, minutes=0: [])
    monkeypatch.setattr(live_week, "cardio_progress", lambda kind, live, minutes: (20, []))


def _live(**over):
    base = {"role": "upper_volume", "action": "maintain", "state": "normal", "strain": [], "tripwire": None, "cardio_strain": False}
    base.update(lifting_minutes=50, cap=75, aerobic={"line": "walks tracked apart"}, host="upper_volume", settings={})
    base.update(over)
    return base


def _fit(live):
    fitted, lines = lp.cardio_fit({"kind": "intervals", "machine": "cycling"}, live)
    return fitted, lines, live["cardio_reason"]["kind"]


def test_a_lone_short_night_on_a_green_morning_keeps_the_hard_dose(fit_seams):
    """The 2026-12-06 shape: fatigue `normal`, strain signals [sleep], measured tier green. Fails before the fix (dropped)."""
    fitted, lines, kind = _fit(_live(strain=["sleep"], readiness="green"))
    assert fitted is not None and kind == "served", (kind, lines)
    assert any("not a strained read" in line for line in lines), lines


def test_red_readiness_a_strained_state_and_an_unmeasured_tier_still_drop(fit_seams):
    """Controls: the stated drops are untouched — red readiness alone, a strained or overreached state (two or more signals,
    a short night among them), and a short night on a morning whose tier was not measured (owner decision 2026-12-10)."""
    cases = {
        "red readiness": _live(strain=["readiness"], readiness="red"),
        "strained": _live(state="strained", strain=["sleep", "weekly_sets"], readiness="green"),
        "overreached": _live(state="overreached", strain=["sleep", "weekly_sets", "strength"], readiness="green"),
        "unmeasured tier": _live(strain=["sleep"], readiness=None),
        "no readiness key (older callers)": _live(strain=["sleep"]),
    }
    for name, live in cases.items():
        fitted, lines, kind = _fit(live)
        assert fitted is None and kind == "dropped_strained", (name, kind, lines)
    fitted, _lines, kind = _fit(_live(readiness="green"))
    assert fitted is not None and kind == "served"  # control: no strain at all is served, as before


def test_a_lone_short_night_on_a_yellow_morning_keeps_the_hard_dose(fit_seams):
    """Owner decision 2026-12-10 (delegated on #6459): the 12-09 / 12-10 shape — fatigue `normal`, strain signals [sleep],
    measured tier yellow — serves the dose with the rationale line, as green does. Fails before the follow-up (dropped)."""
    fitted, lines, kind = _fit(_live(strain=["sleep"], readiness="yellow"))
    assert fitted is not None and kind == "served", (kind, lines)
    assert any("yellow-readiness morning is not a strained read" in line for line in lines), lines
    fitted, lines, kind = _fit(_live(strain=["sleep"], readiness=None))  # control: an unmeasured morning still drops
    assert fitted is None and kind == "dropped_strained", (kind, lines)


class _IR:
    def __init__(self, snapshot):
        self.inputs_snapshot = snapshot
        self.caps = {"session_minutes": 75}


def _snapshot(tier, state):
    from training.live_session import MARK

    rx = {
        "session_role": "upper_volume",
        "fatigue": {"state": "normal", "action": "maintain", "strain_signals": ["sleep"]},
        MARK: {"conditioning_host": "upper_volume"},
    }
    return {
        "session_prescription": rx,
        "recovery_tier": tier,
        "readiness_inputs": {"recovery_tier": {"state": state, "band": tier}},
        "session_shape": {"lifting_minutes": 50},
    }


def test_the_cardio_context_carries_the_tier_the_fatigue_model_voted_on(monkeypatch):
    """The drafted routine's own snapshot carries the tier into the fit: a measured green reads green; a tier the reader did not
    measure reads None (never the yellow default) — `generator_inputs.tier_for_fatigue`, the fatigue model's one rule."""
    from training import selection_engine

    monkeypatch.setattr(selection_engine, "load_library_failsoft", lambda: {})
    assert lp.cardio_context(_IR(_snapshot("green", "measured")))["readiness"] == "green"
    assert lp.cardio_context(_IR(_snapshot("Green", "caller_supplied")))["readiness"] == "green"
    assert lp.cardio_context(_IR(_snapshot("yellow", "measured")))["readiness"] == "yellow"
    assert lp.cardio_context(_IR(_snapshot("yellow", "read_failed")))["readiness"] is None
