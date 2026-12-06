"""tests/test_fresh_pain_joint_rule_6467.py — a fresh pain note reaches the live joint rule through ONE classifier (#6467).

The 2026-11-30 Hevy workflows review (safety-2, safety-7): the live engine's pain flags came only from the hand-written private
overlay (last written 2026-11-15, nothing schedules it), the fatigue model's `pain_sessions` was read by nothing, and three
classifiers read the same notes three ways (the note layer's `record_pain_class`, the engine's `live_rules.note_class`, the
overlay tagger's `note_signal_tags`). A "knee 6/10, sharp" note logged yesterday changed nothing in the engine's joint rule.

Every test drives the real live functions over the repo's APPROVED library and catalog. The only seam is the one DynamoDB
table every live read goes through (`exercise_history._table`) plus `AWS_LAMBDA_FUNCTION_NAME` (the read runs inside a Lambda)
— both exist on origin/main, so the failing-first run is the same file. Every note text is SYNTHETIC.

Failing first on origin/main (1bac675dc): the fresh-note, unextracted-note, unread-hold, equipment-class and agreement tests
red there (no fresh read; the overlay tagger and the engine class ignore the record's signals; a contact note is `pain`).
Mutation controls run on the lane are listed in the PR body.
"""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import sys
from contextlib import ExitStack
from typing import Any
from unittest.mock import patch

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "lambdas"))
sys.path.insert(0, str(REPO))

from training import (  # noqa: E402
    exercise_history as eh,
    exercise_library as xl,
    fatigue_model,
    live_program,
    live_rules,
    live_safety,
    live_session,
    selection_engine as se,
    training_context_registry as tcr,
)
from training.training_notes_pain import DISCOMFORT, FORM_OR_EQUIPMENT, PAIN, pain_class, record_pain_class  # noqa: E402

DAY = "2026-12-07"
NOTE_DAY = "2026-12-05"
CATALOG: dict[str, Any] = json.loads((REPO / "config" / "movement_catalog.json").read_text(encoding="utf-8"))["movements"]
LIB = se.load_library_failsoft()
GOBLET = CATALOG["goblet_squat"]["hevy_template_id_hint"]
PRESS = CATALOG["leg_press"]["hevy_template_id_hint"]
PULL = CATALOG["lat_pulldown"]["hevy_template_id_hint"]
KNEE_NOTE = "knee 6/10, sharp on the way down"  # synthetic
EXPOSURES = ("goblet_squat", "leg_press", "lat_pulldown")
TEMPLATE_NOTE_SIGNAL = {"class": "pain_discomfort", "summary": "model read: something felt off around a joint", "confidence": 0.6}


def _ex(tid: str, title: str, note: str = "") -> dict[str, Any]:
    return {"template_id": tid, "title": title, "notes": note, "sets": [{"weight_kg": 40.0, "reps": 10}]}


def _workouts(note: str = KNEE_NOTE, day: str = NOTE_DAY) -> list[dict[str, Any]]:
    """The Hevy record: a lower morning with the note on the goblet squat, and an upper morning (the controls)."""
    return [
        {"date": "2026-12-01", "exercises": [_ex(PULL, "Lat Pulldown (Cable)")]},
        {"date": day, "exercises": [_ex(GOBLET, "Goblet Squat", note), _ex(PRESS, "Leg Press (Machine)")]},
    ]


def _head(tid: str, day: str, note: str, signals: list | None = None, n: int = 1) -> dict[str, Any]:
    return {
        "pk": f"USER#matthew#SOURCE#training_notes#EXERCISE#{tid}",
        "sk": f"DATE#{day}#WORKOUT#w{n}#0",
        "date": day,
        "note_raw": note,
        "signals": signals or [],
    }


class _Table:
    """The one DynamoDB seam: a Query over the note layer's per-template partition or the dismissal partition, read-only."""

    def __init__(self, notes: dict[str, list] | None = None, dismissals: list | None = None, fail: set[str] | None = None):
        self.notes, self.dismissals, self.fail, self.pks = notes or {}, dismissals or [], fail or set(), []

    @staticmethod
    def _pk(cond: Any) -> str:
        expr = cond.get_expression()
        for v in expr["values"]:
            if hasattr(v, "get_expression"):
                got = _Table._pk(v)
                if got:
                    return got
            elif isinstance(v, str) and v.startswith("USER#"):
                return v
        return ""

    def query(self, **kw: Any) -> dict[str, Any]:
        pk = self._pk(kw["KeyConditionExpression"])
        self.pks.append(pk)
        if pk == tcr.DISMISSAL_PK:
            if "DISMISSALS" in self.fail:
                raise RuntimeError("synthetic dismissal read failure")
            return {"Items": list(self.dismissals)}
        tid = pk.rsplit("#", 1)[-1]
        if tid.upper() in self.fail:
            raise RuntimeError("synthetic note read failure")
        return {"Items": list(self.notes.get(tid.upper(), []))}


def _decide(table: _Table | None, workouts: list[dict[str, Any]], in_lambda: bool = True) -> tuple[dict[str, Any], dict, list]:
    """The live rule over an engine-shaped lower prescription: the ONE context builder (`live_session.pain_context`), the joint
    flags, the joint rule and the unread hold — with no private overlay at all (the fresh read is the only pain source)."""
    with ExitStack() as st:
        st.enter_context(patch.object(se, "load_overlay_failsoft", lambda: None))
        st.enter_context(patch.object(eh, "_table", lambda: table))
        st.enter_context(patch.dict(os.environ, {"AWS_LAMBDA_FUNCTION_NAME": "life-platform-mcp"} if in_lambda else {}))
        if not in_lambda:
            os.environ.pop("AWS_LAMBDA_FUNCTION_NAME", None)
        ctx, _ = live_session.pain_context(LIB, CATALOG, workouts, DAY, "lower_heavy")
    rx = {
        "session_role": "lower_heavy",
        "exposures": [{"movement_key": k, "kind": "accessory", "intensity": "accessory"} for k in EXPOSURES],
    }
    flags = live_program.joint_flags(ctx, workouts, set(ctx["discomfort"]) | set(ctx["light_discomfort"]))
    lines = live_program.apply_joint_rule(rx, ctx, {}, flags)
    if importlib.util.find_spec("training.fresh_pain"):  # absent on origin/main: the failing-first run reads the same rule
        from training import fresh_pain

        lines += fresh_pain.hold_unread(rx, ctx)
    by = {(e.get("live_swap") or {}).get("from") or e["movement_key"]: e for e in rx["exposures"]}
    return by, ctx, flags + [{"_lines": lines}]


def _lines(flags: list) -> list[str]:
    return flags[-1]["_lines"]


def _untouched(e: dict[str, Any] | None) -> bool:
    return bool(e) and not e.get("live_stop") and not (e.get("live_load") or {}).get("hold") and not e.get("live_swap")


# ── 1. a fresh note reaches the live joint rule ──────────────────────────────────────────────────────────────────────────────
def test_a_fresh_knee_pain_note_avoids_and_holds_the_knees_lifts_through_the_live_rule():
    """Yesterday's 'knee 6/10, sharp' on the goblet squat, in the note layer only (no overlay): the live joint rule flags the
    KNEE (the note's site), routes or drops the flagged lift and holds every other lift loading the knee with the stop line —
    not only the stage-2 critic's per-template veto. The upper pull (knee LOW) is untouched."""
    table = _Table(notes={GOBLET: [_head(GOBLET, NOTE_DAY, KNEE_NOTE)]})
    by, ctx, flags = _decide(table, _workouts())
    pain = [f for f in flags[:-1] if f.get("source") == "pain"]
    assert [f["joints"] for f in pain] == [["knee"]] and pain[0]["tier"] == "avoid" and pain[0]["severity"] == 6.0, pain
    goblet = by.get("goblet_squat")
    assert goblet is None or goblet["movement_key"] != "goblet_squat", goblet  # routed to a pain-free member, or skipped
    press = by.get("leg_press")
    assert press is None or press["movement_key"] != "leg_press" or (press["live_load"]["hold"] and press["live_stop"]), press
    assert _untouched(by.get("lat_pulldown")), by.get("lat_pulldown")
    assert any("knee" in ln for ln in _lines(flags)), _lines(flags)
    # the session fit (every exposure, anchors included) reads the same fresh flag through the one pain exclusion
    assert live_session._blocked("goblet_squat", ctx, True)[0] == "pain"
    from training import fresh_pain

    assert "the note layer" in str(fresh_pain.exclusion(live_session._entry("goblet_squat", ctx), ctx["overlay"]))
    assert se.pain_exclusion(live_session._entry("goblet_squat", ctx), ctx["overlay"]) is None  # no overlay tag: the fresh read alone
    assert f"USER#matthew#SOURCE#training_notes#EXERCISE#{GOBLET}" in table.pks


def test_a_note_logged_before_the_layer_extracted_it_still_reaches_the_rule():
    """The extractor lags ingest: a Hevy note with no record on its day is classed from its own words by the same classifier."""
    by, _ctx, flags = _decide(_Table(), _workouts())
    assert [f["joints"] for f in flags[:-1] if f.get("source") == "pain"] == [["knee"]]
    assert _untouched(by.get("lat_pulldown"))


def test_a_note_older_than_the_joints_critics_window_does_not_flag():
    """The window is the stage-2 joints critic's 28 days, pinned equal; a note 29 days back flags nothing."""
    from training import fresh_pain

    from mcp.plan_draft_evidence import PAIN_LOOKBACK_DAYS

    assert fresh_pain.LOOKBACK_DAYS == PAIN_LOOKBACK_DAYS
    old = "2026-11-08"
    _by, _ctx, flags = _decide(_Table(notes={GOBLET: [_head(GOBLET, old, KNEE_NOTE)]}), _workouts(day=old))
    assert not [f for f in flags[:-1] if f.get("source") == "pain"]


# ── 2. the owner's dismissals hold ───────────────────────────────────────────────────────────────────────────────────────────
def _dismissal(on: str = NOTE_DAY) -> dict[str, Any]:
    return tcr.build_dismissal_record(
        site="knee",
        dismissed_on=on,
        words="synthetic: the knee is fine",
        movements=["Goblet Squat"],
        flag_note_date=NOTE_DAY,
        recorded_at=f"{on}T20:00:00Z",
    )


def test_a_dismissed_site_is_not_a_flag_and_a_later_note_re_arms_it():
    notes = {GOBLET: [_head(GOBLET, NOTE_DAY, KNEE_NOTE)]}
    by, ctx, flags = _decide(_Table(notes=notes, dismissals=[_dismissal()]), _workouts())
    assert not [f for f in flags[:-1] if f.get("source") == "pain"] and all(_untouched(by.get(k)) for k in EXPOSURES), flags
    assert ctx["fresh_pain"]["dismissals"] == "read" and not ctx["fresh_pain"]["open"]
    later = {GOBLET: notes[GOBLET] + [_head(GOBLET, "2026-12-06", "knee pain again 5/10", n=2)]}
    wk = _workouts() + [{"date": "2026-12-06", "exercises": [_ex(GOBLET, "Goblet Squat", "knee pain again 5/10")]}]
    _by, _ctx, flags = _decide(_Table(notes=later, dismissals=[_dismissal()]), wk)
    assert [f["joints"] for f in flags[:-1] if f.get("source") == "pain"] == [["knee"]]


def test_a_dismissal_that_cannot_be_read_is_never_honoured():
    table = _Table(notes={GOBLET: [_head(GOBLET, NOTE_DAY, KNEE_NOTE)]}, dismissals=[_dismissal()], fail={"DISMISSALS"})
    _by, ctx, flags = _decide(table, _workouts())
    assert ctx["fresh_pain"]["dismissals"] == "read_failed"
    assert [f["joints"] for f in flags[:-1] if f.get("source") == "pain"] == [["knee"]]


# ── 3. an equipment note is not a joint flag ─────────────────────────────────────────────────────────────────────────────────
KIT_NOTES = (
    "plate digging into my shin, hurts",
    "socks slipping on the platform, foot hurt",
    "hands hurt from the grip",
    "strap rubbing, painful",
)


def test_an_equipment_caused_note_is_form_or_equipment_and_flags_no_joint():
    """'socks', 'plate digging in', 'grip': the note puts the hurt on the kit — the set-up class, never a joint flag."""
    bad = []
    for note in KIT_NOTES:
        by, _ctx, flags = _decide(_Table(notes={GOBLET: [_head(GOBLET, NOTE_DAY, note)]}), _workouts(note))
        pain = [f for f in flags[:-1] if f.get("source") == "pain"]
        if pain_class(note) != FORM_OR_EQUIPMENT or pain or not all(_untouched(by.get(k)) for k in EXPOSURES):
            bad.append((note, pain_class(note), [f.get("joints") for f in pain]))
    assert not bad, bad


def test_a_joint_or_an_injury_word_keeps_a_kit_note_pain():
    """Conservative, not over-triggering: a joint named, or 'sharp', keeps the note `pain` whatever the kit word."""
    notes = ("knee pain from the pad position", "plate digging in, sharp pain", "bar digging into my lower back, hurts", KNEE_NOTE)
    assert {n: pain_class(n) for n in notes} == {n: PAIN for n in notes}


# ── 4. a note that could not be read holds its lift ──────────────────────────────────────────────────────────────────────────
def test_a_lift_whose_pain_notes_could_not_be_read_is_held_and_says_so():
    """Owner boundary (#6014): conservative where verified pain context is unavailable — the goblet squat's partition read
    fails, so it is held (load held, RPE <= 8, the stop line) and the line names why; the pull, read cleanly, is untouched."""
    by, ctx, flags = _decide(_Table(fail={GOBLET.upper()}), _workouts(note=""))
    assert ctx["fresh_pain"]["unread"] == [GOBLET.upper()] and ctx["fresh_pain"]["state"] == "partial"
    goblet = by["goblet_squat"]
    rpe = live_program.PAIN_RULE["pain_rpe"]["value"]
    assert goblet["live_load"]["hold"] and goblet["live_effort"] <= rpe and goblet["live_stop"] == live_safety.stop_line(None)
    assert "held (live): Goblet Squat — pain notes could not be read for Goblet Squat" in " | ".join(_lines(flags))
    assert _untouched(by.get("lat_pulldown")) and _untouched(by.get("leg_press"))


# ── 5. controls ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_controls_no_note_and_no_reader_change_nothing():
    by, ctx, flags = _decide(_Table(), _workouts(note=""))
    assert not flags[:-1] and all(_untouched(by.get(k)) for k in EXPOSURES) and ctx["overlay"] is None
    by, ctx, flags = _decide(None, _workouts(), in_lambda=False)  # the laptop / test path: nothing read, nothing invented
    assert ctx["fresh_pain"]["state"] == "not_read" and ctx["overlay"] is None and not flags[:-1]


# ── 6. one classifier: the three readers agree on the same notes ────────────────────────────────────────────────────────────
MODEL = [TEMPLATE_NOTE_SIGNAL]
NOTE_SET = [
    # the 10-26 wrists SHAPE (synthetic): the layer reads a set-up note; the overlay read 'uncomfortable' + a joint as discomfort
    ("wrists felt uncomfortable on this machine, adjusted the pad", MODEL),
    # the 11-06 tendons SHAPE (synthetic): the model tail's read made it discomfort in the layer; the engine read None
    ("tendons behind the knees felt odd today", MODEL),
    ("knee 6/10, sharp on the way down", []),
    ("lower back a bit achy", []),
    ("no knee pain today, felt strong", []),
    ("plate digging into my shin, hurts", []),
    ("great pump, easy", []),
]


def _overlay_class(text: str, signals: list) -> str | None:
    tags = set(xl.note_signal_tags(text, signals))
    return (
        PAIN
        if "pain_flag" in tags
        else DISCOMFORT if "joint_discomfort" in tags else FORM_OR_EQUIPMENT if "form_or_equipment" in tags else None
    )


def test_the_three_readers_return_the_same_class_on_the_same_notes():
    """The note layer (`record_pain_class` on the stored record), the engine (`live_rules.note_class`; its LIGHT is its own
    refinement of the layer's None, never of a layer class) and the overlay tagger (`note_signal_tags`) agree note for note."""
    rows = []
    for text, signals in NOTE_SET:
        layer = record_pain_class({"note_raw": text, "signals": signals})
        engine = live_rules.note_class(text, signals)
        rows.append((text, layer, None if engine == live_rules.LIGHT else engine, _overlay_class(text, signals)))
    assert all(r[1] == r[2] == r[3] for r in rows), rows
    assert [r[1] for r in rows[:2]] == [FORM_OR_EQUIPMENT, DISCOMFORT]  # the two specimen shapes, as the layer reads them


def test_the_fatigue_models_discomfort_count_reads_the_records_signals():
    """The engine's repeated-discomfort count (`fatigue_model.movement_signals`) classes each note as its RECORD is — the
    tendons shape counts as discomfort once the stored signals ride along (the fresh read's `signals`)."""
    from training import fresh_pain

    note = NOTE_SET[1][0]
    wk = [{"date": d, "exercises": [_ex(GOBLET, "Goblet Squat", note)]} for d in ("2026-12-01", "2026-12-05")]
    bare = fatigue_model.movement_signals(wk, as_of=DAY)[GOBLET.upper()]["discomfort_sessions"]
    sig = {fresh_pain.signal_key(GOBLET, d): MODEL for d in ("2026-12-01", "2026-12-05")}
    read = fatigue_model.movement_signals(wk, as_of=DAY, signals=sig)[GOBLET.upper()]["discomfort_sessions"]
    assert (bare, read) == (0, 2)
