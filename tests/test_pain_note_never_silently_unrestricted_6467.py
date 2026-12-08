"""tests/test_pain_note_never_silently_unrestricted_6467.py — an ambiguous or unavailable pain read is never a clear one.

Owner ruling 2026-12-07 on #6467 / #5800: the pain-note safety rule uses current, authoritative information; ambiguous or
unavailable safety data must not silently produce an unrestricted training recommendation; pain stays distinct from ordinary
soreness and from technique questions.

#6511 put the fresh note-layer read under the live joint rule and #5806 split the net into pain / discomfort / form. What was
still open, and is pinned here:

  1. A NOTE THE RULE CANNOT SETTLE read as "not pain" and moved nothing. It is now a REVIEW note
     (`training_notes_pain.safe_flag`): never a pain flag (it trips no tripwire and argues no deload) and never clear — the
     lift is held, and the draft says so. The pain tripwire reads `unknown` over it, not `clear`.
  2. A RECORD THE CLASSIFIER RAISED ON raised out of `fresh_pain.read`, which voided the whole live fit ("the prescription is
     unchanged") — every pain restriction in the draft was dropped by one malformed record.
  3. A VOID LIVE FIT, for any reason, left the prescription unrestricted. It now steps no load up, and says so.
  4. A PRIVATE OVERLAY THAT FAILED TO LOAD read exactly as an absent one: its pain tags silently became "no tags".

And the distinctions the ruling keeps: soreness / burn / tightness and a technique or set-up question restrict NOTHING.

Every test drives the real live functions over the repo's approved library; the seams are #6511's (`exercise_history._table`,
`AWS_LAMBDA_FUNCTION_NAME`) plus a stub `boto3.client` for the overlay cases (AWS is unreachable, never merely unconfigured).
Every note text and every signal summary is SYNTHETIC.

NEGATIVE CONTROL (run on the lane, in the PR body): this file against origin/main's sources — the ambiguous, classifier-error,
void-fit, overlay and tripwire tests are red there; the pain / soreness / technique controls are green on both.
"""

from __future__ import annotations

import copy
import os
import pathlib
import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

os.environ.setdefault("TABLE_NAME", "test-table")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "test-bucket")

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "lambdas"))
sys.path.insert(0, str(REPO))

from training import (  # noqa: E402
    deload_word,
    exercise_library as xl,
    live_program,
    live_safety,
    live_session,
    plan_engine,
    selection_engine as se,
    training_notes_pain as tnp,
)

import mcp.tools_plan as tp  # noqa: E402
import mcp.tools_training_notes as tn  # noqa: E402
from tests import (
    test_fresh_pain_joint_rule_6467 as h,  # noqa: E402 — #6511's harness: the real live rule over one table seam
    test_pain_read_fails_safe_6466 as s1,  # noqa: E402 — #6466's stage-1 wire (`_FakeTable`)
)
from tests.test_stage1_pain_evidence_4051 import LAT, PRESS, PRESS_TID, RDL, TODAY, _pain_row, _stage1  # noqa: E402

GOBLET, DAY, NOTE_DAY, EXPOSURES = h.GOBLET, h.DAY, h.NOTE_DAY, h.EXPOSURES
RPE = live_program.PAIN_RULE["pain_rpe"]["value"]


def _model(summary: str) -> list[dict[str, Any]]:
    """A model-tail `pain_discomfort` signal with the model's own summary (synthetic)."""
    return [{"class": "pain_discomfort", "summary": summary, "confidence": 0.7}]


# the model's summary says pain; the note's own words carry no pain word — the two reads of one note disagree
UNSETTLED_NOTE = "knee felt really off on the way down"
UNSETTLED_SIGNALS = _model("sharp knee pain on the descent")
SORENESS = (
    ("quads really sore, DOMS from Tuesday", _model("muscle soreness after the volume day")),
    ("forearm burn on the last set", []),
    ("hamstrings tight today", []),
    ("glutes sore, no pain", _model("soreness, no pain")),
)
TECHNIQUE = (
    ("should my elbows stay tucked on the way down?", []),
    ("is the seat too low? form check please", []),
    ("how deep should I go on these?", _model("asks how deep to go")),
    ("wrists felt uncomfortable on this machine, adjusted the pad", _model("something felt off around a joint")),
)


def _decide(note: str, signals: list | None = None, **record: Any) -> tuple[dict, dict, list]:
    """The live rule with `note` stored on the goblet squat as one note-layer record (and on the Hevy row)."""
    head = h._head(GOBLET, NOTE_DAY, note, signals) | record
    return h._decide(h._Table(notes={GOBLET: [head]}), h._workouts(note))


def _held(e: dict[str, Any] | None) -> bool:
    return bool(e) and bool((e.get("live_load") or {}).get("hold")) and e.get("live_effort", 99) <= RPE and bool(e.get("live_stop"))


def _all_untouched(by: dict[str, Any]) -> bool:
    return all(h._untouched(by.get(k)) for k in EXPOSURES)


def _pain_flags(flags: list) -> list:
    return [f for f in flags[:-1] if f.get("source") == "pain"]


# ── 1. the four cases the ruling names, through the live rule ────────────────────────────────────────────────────────────────
def test_a_fresh_pain_note_restricts_the_lift():
    """Control (green on origin/main since #6511): a pain-class note in the note layer flags the joint and restricts the lift."""
    by, ctx, flags = _decide(h.KNEE_NOTE)
    assert [f["joints"] for f in _pain_flags(flags)] == [["knee"]] and GOBLET.upper() in ctx["fresh_pain"]["open"]
    goblet = by.get("goblet_squat")
    assert goblet is None or goblet["movement_key"] != "goblet_squat", goblet


def test_soreness_restricts_nothing():
    """Sore, DOMS, burn, tight — with or without a model-tail read — are settled classes: no flag, no review, no hold."""
    bad = []
    for note, signals in SORENESS:
        by, ctx, flags = _decide(note, signals)
        fresh = ctx["fresh_pain"]
        if _pain_flags(flags) or fresh["open"] or fresh.get("review") or fresh["unread"] or not _all_untouched(by):
            bad.append((note, fresh["open"], fresh.get("review"), h._lines(flags)))
    assert not bad, bad


def test_a_technique_or_set_up_question_restricts_nothing():
    bad = []
    for note, signals in TECHNIQUE:
        by, ctx, flags = _decide(note, signals)
        fresh = ctx["fresh_pain"]
        if _pain_flags(flags) or fresh["open"] or fresh.get("review") or fresh["unread"] or not _all_untouched(by):
            bad.append((note, fresh["open"], fresh.get("review"), h._lines(flags)))
    assert not bad, bad


def test_a_note_the_rule_cannot_settle_is_held_and_says_so_never_unrestricted():
    """The model's own summary says pain, the words carry no pain word: not a pain flag (nothing is swapped or skipped), and
    not clear — the lift is held (load held, RPE cap, the stop line) with the reason on the draft. The other lifts are read
    cleanly and untouched."""
    by, ctx, flags = _decide(UNSETTLED_NOTE, UNSETTLED_SIGNALS)
    fresh = ctx["fresh_pain"]
    goblet = by["goblet_squat"]
    assert not h._untouched(goblet), "the defect: an unsettled note left the lift unrestricted"
    assert not _pain_flags(flags) and not fresh["open"], "a review note is never a pain flag"
    assert fresh["review"][GOBLET.upper()]["why"] == tnp.MODEL_READS_PAIN and fresh["state"] == "read"
    assert _held(goblet) and goblet["movement_key"] == "goblet_squat" and goblet["live_stop"] == live_safety.stop_line(None)
    said = " | ".join(h._lines(flags))
    assert "held (live): Goblet Squat — a note on Goblet Squat could not be settled as pain or not pain" in said
    assert "held for review, not treated as clear" in said
    assert h._untouched(by.get("lat_pulldown")) and h._untouched(by.get("leg_press"))


# ── 2. every way a note is unsettled, and what settles it ────────────────────────────────────────────────────────────────────
def test_the_review_reasons_one_per_way_a_note_is_unsettled():
    cases = {
        tnp.MODEL_READS_PAIN: {"note_raw": UNSETTLED_NOTE, "signals": UNSETTLED_SIGNALS},
        tnp.STORED_PAIN_DIFFERS: {"note_raw": "knee felt a bit odd", "pain_class": "pain", "pain_flag": True, "signals": []},
        tnp.SCORE_WITHOUT_SITE: {"note_raw": "left side 6/10 today, did not like it", "signals": _model("reports a 6/10 on one side")},
        tnp.NO_TEXT: {"note_raw": "", "pain_net": True, "signals": []},
        tnp.CLASSIFIER_ERROR: {"note_raw": "felt fine", "signals": ["not-a-signal"]},
    }
    got = {why: tnp.safe_flag(rec, None, rec["signals"]) for why, rec in cases.items()}
    assert {why: g[2] for why, g in got.items()} == {why: why for why in cases}, got
    assert not any(g[1] for g in got.values()), "a review note is never a pain flag"
    assert set(cases) == set(tnp.REVIEW_REASONS), "every review reason has a case here"


def test_settled_classes_carry_no_review_reason():
    """Pain is a flag (not a review); soreness, technique, a kit note and a plain note are settled — nothing to review."""
    assert tnp.safe_flag({"note_raw": h.KNEE_NOTE}, None, []) == (tnp.PAIN, True, None)
    for note, signals in SORENESS + TECHNIQUE + (("plate digging into my shin, hurts", []), ("great pump, easy", [])):
        cls, flag, why = tnp.safe_flag({"note_raw": note, "signals": signals}, None, signals)
        assert (flag, why) == (False, None), (note, cls, flag, why)
    # #6511's kit rule is the note's own words: a record stored `pain` before it is a set-up note, not a disagreement
    stored = {"note_raw": "plate digging into my shin, hurts", "pain_class": "pain", "pain_flag": True, "signals": []}
    assert tnp.safe_flag(stored, None, []) == (tnp.FORM_OR_EQUIPMENT, False, None)


def test_his_correction_settles_an_unsettled_note_either_way():
    rec = {"note_raw": UNSETTLED_NOTE, "signals": UNSETTLED_SIGNALS}
    assert tnp.safe_flag(rec, {"pain_flag": False}, UNSETTLED_SIGNALS)[1:] == (False, None)
    assert tnp.safe_flag(rec, {"pain_flag": True}, UNSETTLED_SIGNALS)[1:] == (True, None)


def test_a_dismissal_of_the_site_releases_the_review_hold():
    table = h._Table(notes={GOBLET: [h._head(GOBLET, NOTE_DAY, UNSETTLED_NOTE, UNSETTLED_SIGNALS)]}, dismissals=[h._dismissal()])
    by, ctx, _flags = h._decide(table, h._workouts(UNSETTLED_NOTE))
    assert not ctx["fresh_pain"]["review"] and all(h._untouched(by.get(k)) for k in EXPOSURES)


def test_a_stored_pain_record_whose_words_no_longer_read_pain_is_held():
    by, ctx, flags = _decide("knee felt a bit odd", [], pain_class="pain", pain_flag=True)
    assert _held(by["goblet_squat"]) and not _pain_flags(flags)
    assert ctx["fresh_pain"]["review"][GOBLET.upper()]["why"] == tnp.STORED_PAIN_DIFFERS


# ── 3. the classifier erroring ───────────────────────────────────────────────────────────────────────────────────────────────
def test_a_record_the_classifier_raises_on_holds_its_lift_and_never_voids_the_read():
    """A malformed stored record (its signals are not dicts): before, the raise left `fresh_pain.read`, `pain_context` and
    the live fit — the whole draft lost its pain rule. Now that one lift is held and every other read stands."""
    by, ctx, flags = _decide("felt fine", ["not-a-signal"])
    assert ctx["fresh_pain"]["review"][GOBLET.upper()]["why"] == tnp.CLASSIFIER_ERROR
    assert _held(by["goblet_squat"]) and h._untouched(by.get("lat_pulldown"))
    assert "the classifier raised on this note" in " | ".join(h._lines(flags))


def test_a_classifier_that_raises_on_every_note_holds_every_noted_lift(monkeypatch):
    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("synthetic classifier failure")

    monkeypatch.setattr(tnp, "pain_class", boom)
    by, ctx, _flags = _decide(h.KNEE_NOTE)
    assert ctx["fresh_pain"]["review"][GOBLET.upper()]["why"] == tnp.CLASSIFIER_ERROR and _held(by["goblet_squat"])


def test_a_template_whose_records_cannot_be_parsed_is_unread_and_held(monkeypatch):
    from training import fresh_pain

    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("synthetic parse failure")

    monkeypatch.setattr(fresh_pain, "_heads", boom)
    by, ctx, flags = _decide("felt fine")
    assert GOBLET.upper() in ctx["fresh_pain"]["unread"] and ctx["fresh_pain"]["state"] in ("partial", "read_failed")
    assert _held(by["goblet_squat"]) and "pain notes could not be read for Goblet Squat" in " | ".join(h._lines(flags))


# ── 4. the read itself unavailable ───────────────────────────────────────────────────────────────────────────────────────────
def test_a_read_that_cannot_be_set_up_holds_every_lift():
    from training import fresh_pain

    fresh = fresh_pain.read([{"date": NOTE_DAY, "exercises": "not-a-list-of-blocks"}], DAY, query=lambda *_a: [], dismissals=lambda: [])
    assert fresh["state"] == "read_failed" and fresh["unread_all"] is True and not fresh["open"]
    _by, ctx, _flags = h._decide(h._Table(), h._workouts(note=""))
    rx = {"exposures": [{"movement_key": k, "kind": "accessory", "intensity": "accessory"} for k in EXPOSURES]}
    lines = fresh_pain.hold_unread(rx, ctx | {"fresh_pain": fresh})
    assert all(_held(e) for e in rx["exposures"]) and len(lines) == len(EXPOSURES), lines
    assert all("pain notes could not be read for" in ln for ln in lines)


def _overlay_decide(client: Any) -> tuple[dict, dict, list[str]]:
    """The live rule with the REAL overlay loader over a stub S3 client (no env or local overlay; AWS unreachable)."""
    from training import fresh_pain

    env = {
        "AWS_LAMBDA_FUNCTION_NAME": "life-platform-mcp",
        "AWS_CONFIG_FILE": os.devnull,
        "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
    }
    with (
        patch.dict(os.environ, env),
        patch.object(xl, "_overlay_from_local", lambda: None),
        patch.object(h.eh, "_table", lambda: h._Table()),
        patch("boto3.client", lambda *_a, **_k: client),
    ):
        os.environ.pop(xl.PRIVATE_ENV_VAR, None)
        ctx, _ = live_session.pain_context(h.LIB, h.CATALOG, h._workouts(note=""), DAY, "lower_heavy")
    rx = {"exposures": [{"movement_key": k, "kind": "accessory", "intensity": "accessory"} for k in EXPOSURES]}
    lines = fresh_pain.hold_unread(rx, ctx)
    return {e["movement_key"]: e for e in rx["exposures"]}, ctx, lines


class _S3Error(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


def _s3(code: str) -> Any:
    def get_object(**_kw: Any) -> None:
        raise _S3Error(code)

    return SimpleNamespace(get_object=get_object)


def test_an_overlay_that_failed_to_load_steps_no_load_up_and_says_so():
    """An S3 error on the private overlay is UNKNOWN pain tags, not no pain tags: every lift's load is held (no step up)."""
    by, ctx, lines = _overlay_decide(_s3("AccessDenied"))
    assert all((by[k].get("live_load") or {}).get("hold") for k in EXPOSURES), "the defect: a failed overlay read as no pain tags"
    assert ctx["overlay"] is None and ctx["fresh_pain"]["overlay"] == "failed"
    assert any("no load steps up today" in ln and "overlay could not be read" in ln for ln in lines), lines


def test_control_an_absent_overlay_restricts_nothing():
    """No overlay object at all is the ordinary case (and the laptop's): nothing is held for it."""
    by, ctx, lines = _overlay_decide(_s3("NoSuchKey"))
    assert ctx["overlay"] is None and ctx["fresh_pain"].get("overlay") in (None, "not_read")
    assert not lines and all(h._untouched(by[k]) for k in EXPOSURES)


def test_a_void_live_fit_steps_no_load_up_and_says_so(monkeypatch):
    """The pain rule runs inside the live fit. When the fit fails the prescription's lifts stand — and no load steps up."""

    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("synthetic pain-context failure")

    monkeypatch.setattr(live_session, "pain_context", boom)
    rx = {
        "session_role": "lower_heavy",
        "exposures": [{"movement_key": k, "kind": "accessory", "intensity": "accessory", "sets": [{"kind": "work"}]} for k in EXPOSURES],
    }
    inputs = SimpleNamespace(target_date=DAY)
    out = live_session.for_live_draft(copy.deepcopy(rx), {"selection": {"mode": se.MODE_LIVE}}, inputs, [], h.CATALOG)
    mark = out[live_session.MARK]
    assert mark["hold_all"], "the defect: a void fit left every load free to step up"
    assert mark["hold_all"] == live_session.PAIN_UNVERIFIED
    said = " | ".join(mark["lines"])
    assert "live session fit failed (RuntimeError)" in said and "no load steps up today" in said and "unverified" in said
    assert [e["movement_key"] for e in out["exposures"]] == list(EXPOSURES)


# ── 5. only pain feeds the tripwire and the deload; an unsettled note reads `unknown`, never `clear` ────────────────────────
def _note_row(tid: str, day: str, note: str, signals: list) -> dict[str, Any]:
    return {
        "pk": f"USER#matthew#SOURCE#training_notes#EXERCISE#{tid}",
        "sk": f"DATE#{day}#WORKOUT#syn6467",
        "date": day,
        "exercise_template": tid,
        "note_raw": note,
        "signals": signals,
        "pain_flag": False,
        "degraded": False,
    }


@pytest.fixture
def _clock(monkeypatch):
    monkeypatch.setattr(tp, "pacific_today", lambda: TODAY)  # #4848: the handler's clock frozen to the fixture day


def _deload_reasons(out: dict[str, Any]) -> list[str]:
    rec = deload_word.for_plan({}, TODAY, [], None, None, out["constraint_block"]["tripwires"], None)
    return [str(r) for r in ((rec or {}).get("reasons") or [])]


def test_an_unsettled_note_reads_unknown_on_the_tripwire_never_clear_and_argues_no_deload(monkeypatch, _clock):
    rows = s1._clean_rows() + [_note_row(PRESS_TID, "2026-09-17", UNSETTLED_NOTE, UNSETTLED_SIGNALS)]
    s1._wire(monkeypatch, rows)
    out = _stage1(None, health=s1._HEALTH_OK)
    row = _pain_row(out)
    assert row["state"] == "unknown", row
    assert row["state"] not in ("clear", "tripped"), "not clear (it is unsettled) and not tripped (only pain trips)"
    assert row["observed"] == [PRESS + s1.prs.UNSETTLED_SUFFIX], row["observed"]
    scope = out["constraint_block"]["pain_evidence"]
    assert scope["unreadable_template_ids"] == [PRESS_TID] and scope["movements_flagged"] == 0
    assert out["constraint_block"]["inputs"]["pain_evidence_scope"]["state"] == "read_failed"
    assert not any("pain" in r for r in _deload_reasons(out)), "only a pain-class note argues a deload"


def test_soreness_and_technique_notes_read_clear_on_the_tripwire(monkeypatch, _clock):
    """The distinctions hold on the plan side too: a sore note and a technique question leave the row `clear`, listed only."""
    rows = s1._clean_rows() + [
        _note_row(PRESS_TID, "2026-09-17", SORENESS[0][0], SORENESS[0][1]),
        _note_row(PRESS_TID, "2026-09-13", TECHNIQUE[2][0], TECHNIQUE[2][1]),
    ]
    s1._wire(monkeypatch, rows)
    out = _stage1(None, health=s1._HEALTH_OK)
    row = _pain_row(out)
    assert row["state"] == "clear" and "unread_movements" not in row, row
    assert {n["movement"] for n in out["constraint_block"]["pain_evidence"]["not_acted_on"]} == {PRESS}
    assert not any("pain" in r for r in _deload_reasons(out))


def test_the_batch_read_lists_an_unsettled_note_by_reason_and_never_by_text(monkeypatch):
    s1._wire(monkeypatch, [_note_row(PRESS_TID, "2026-09-17", UNSETTLED_NOTE, UNSETTLED_SIGNALS)])
    got = tn.pain_flags_for_templates([PRESS_TID], "2026-09-01", "ok")[PRESS_TID]
    assert got["pain_flag_any"] is False and got["pain_review_notes"] == [{"date": "2026-09-17", "reason": tnp.MODEL_READS_PAIN}]
    assert UNSETTLED_NOTE not in str(got["pain_review_notes"])


def test_the_engine_row_is_unknown_over_an_unsettled_movement_and_a_real_flag_still_trips():
    name = PRESS + s1.prs.UNSETTLED_SUFFIX
    scope = {"status": "read", "movements_considered": 3, "unreadable_movements": 1, "unreadable_movement_names": [name]}
    kw = dict(protein_days_missed_7d=0, readiness_low_streak_days=0, anchor_lift_drop_pct=None, anchor_lift_drop_sessions=None)
    row = next(
        t
        for t in plan_engine._tripwire_states(**kw, pain_flag_sites=None, pain_layer_status="ok", pain_evidence_scope=scope)
        if t["id"] == "pain_flag_named_site"
    )
    assert row["state"] == "unknown" and row["observed"] == [name]
    row = next(
        t
        for t in plan_engine._tripwire_states(**kw, pain_flag_sites=[RDL], pain_layer_status="ok", pain_evidence_scope=scope)
        if t["id"] == "pain_flag_named_site"
    )
    assert row["state"] == "tripped" and row["observed"] == [RDL] and row["unread_movements"] == [name]
    assert LAT not in str(row["observed"])


# ── 6. the return ramp never reads an unsettled note as a clean record ───────────────────────────────────────────────────────
def test_an_unsettled_note_in_the_gap_keeps_the_conservative_return_ramp():
    from tests import test_pain_route_return_ramp_6469 as r

    def query(tid: str, _a: str, _b: str) -> list[dict[str, Any]]:
        return [r._note_row("2026-06-02", UNSETTLED_NOTE) | {"signals": UNSETTLED_SIGNALS}] if tid == "T1" else []

    assert r._unrecorded_plan(query)["cause"] == r.pr.CAUSE_UNKNOWN
    assert r._unrecorded_plan(lambda *_a: []) is None  # control: clean notes still read as a rotation


# ── 7. stage 2: a drafted lift with an unsettled note is held at its last top set, exactly as an unread one ────────────────
def test_stage_2_holds_a_drafted_lift_whose_own_note_is_unsettled(monkeypatch):
    from coach import critics

    from mcp import plan_draft_evidence
    from tests.test_stage1_pain_evidence_4051 import LAT_TID

    ir = s1._ir([("Lat Pulldown", 130.0), ("Shoulder Press", 130.0)])  # both drafted a step above the 120 lb last top set
    tids = {f"tmpl:{i}": tid for i, tid in enumerate((LAT_TID, PRESS_TID))}
    monkeypatch.setattr(plan_draft_evidence, "_resolver", lambda: (lambda key: tids.get(key)))
    monkeypatch.setattr(plan_draft_evidence, "_core_anchor_identities", lambda: {})

    def history(args: dict[str, Any]) -> dict[str, Any]:
        row = {"date": "2026-09-17", "exercise_name": "x", "template_id": args["template_id"], "best_weight": 120.0, "sets": []}
        return {"sessions": [row]}

    def notes(args: dict[str, Any]) -> dict[str, Any]:
        review = [{"date": "2026-09-17", "reason": tnp.MODEL_READS_PAIN}] if args["template_id"] == PRESS_TID else []
        return {"pain_flag_any": False, "pain_dates": [], "timeline": [], "layer_status": "ok", "pain_review_notes": review}

    with patch("mcp.tools_strength.tool_get_exercise_history", history), patch("mcp.tools_training_notes.tool_get_exercise_notes", notes):
        rows = plan_draft_evidence._draft_exercise_rows(ir, TODAY)
    assert rows[1]["pain_read_error"] == f"PainNoteUnsettled: {tnp.MODEL_READS_PAIN}" and rows[1]["pain_flag_any"] is None
    assert "pain_read_error" not in rows[0] and rows[0]["pain_flag_any"] is False
    packet = s1._joints(ir, {"exercises": rows, "loaded_lifting_streak": 1, "pain_layer_status": "ok", "fatigue": None})
    v = critics.reconcile(critics.deterministic_verdict(packet), None, packet)
    hold = next(c for c in [v] + list(v.get("additional_changes") or []) if c["field"] == "exercises[1].weight_lbs")
    assert v["verdict"] == "change" and hold["to"] == 120.0, v
