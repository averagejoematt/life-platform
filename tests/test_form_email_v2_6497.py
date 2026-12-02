"""tests/test_form_email_v2_6497.py — the form follow-up email v2: answer first, per exercise, verified links (#6497).

Owner feedback 2026-12-01 on the form follow-up email (#5573, ruling R3): "could be aesthetically a lot better, more
informative, and direct links rather than search queries". The 30 Nov emails (re-rendered read-only 2026-12-01) opened with
a generic cue sheet, sent two near-identical emails for two notes on one lift, never told him the low-calf feel on a seated
calf raise is the expected one, linked channel SEARCHES, and skipped the newest calf note on the `opened_at` cutoff.

Each section names the defect it pins and fails on the code before #6497 (failing-first, run against origin/main 59fab3079):
  1. answer-first mapping (`training.form_answers`) — the email's first sentence answers HIS note;
  2. one email per exercise covering all its notes due that morning (`GROUPING_SWITCH` restores per-note);
  3. verified-link selection + the labelled search fallback (`training.form_video_library`);
  4. the cutoff keyed on the note's day, not the row's `opened_at` (#6474 ux-10);
  5. the library contract: every URL carries verified_on, a channel on the approved allowlist, and a title_match;
  6. the top cue on the lift's NEXT Hevy note, lint-clean (`lift_note.compose_blocks(form_cues=...)`).
Fixtures are synthetic paraphrases of the movement + symptom (no verbatim notes in a public repo). Nothing reaches AWS.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

import pytest

for _k, _v in (("TABLE_NAME", "life-platform-test"), ("USER_ID", "matthew"), ("S3_BUCKET", "test-bucket"), ("AWS_REGION", "us-west-2")):
    os.environ.setdefault(_k, _v)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lambdas"))
sys.path.insert(0, str(ROOT))

from training import form_followup as ff  # noqa: E402

TODAY, NOW = "2026-11-30", "2026-11-30T16:00:00Z"
OTE, OTE_TID = "Overhead Triceps Extension (Cable)", "B5EFBF9C"
CALF, CALF_TID = "Seated Calf Raise", "062AB91A"
RDF, RDF_TID = "Chest Supported Reverse Fly (Dumbbell)", "B582299E"


def _row(date, exercise, tid, note, *, opened="2026-11-29T20:00:00Z", **kw):
    sk = f"REQUEST#{date}#w-{date}#{tid}#0"
    return {
        "pk": "USER#matthew#SOURCE#training_constraints",
        "sk": sk,
        "request_id": sk[len("REQUEST#") :],  # noqa: E203
        "date": date,
        "exercise_name": exercise,
        "template_id": tid,
        "note_raw": note,
        "subtype": "form_guidance",
        "status": "open",
        "opened_at": opened,
        **kw,
    }


ELBOWS = _row("2026-11-29", OTE, OTE_TID, "still not sure im doing this right - elbows flare out to the sides instead of forward")
ENGAGE = _row("2026-11-25", OTE, OTE_TID, "still isnt obvious to me if im engaging it correctly")
CALF_LOW = _row("2026-11-20", CALF, CALF_TID, "form still not good - feel it more the very lower part just above the foot")
CALF_FULL = _row("2026-11-27", CALF, CALF_TID, "doesnt feel im doing the movement fully", opened="2026-11-28T00:00:12Z")


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    """#2376: every call here passes its day and instant; any path that would default one reads THESE constants instead of
    the wall clock (the Pacific day and the UTC instant `form_followup` stamps with)."""
    from common import pacific_time

    monkeypatch.setattr(pacific_time, "pacific_today", lambda *a, **k: TODAY)
    monkeypatch.setattr(ff, "_now_z", lambda: NOW)


def _allowlist():
    return json.loads((ROOT / "config" / "form_video_channel_allowlist.json").read_text())


def _library():
    return json.loads((ROOT / "config" / "form_video_library.json").read_text())


def _first_sentence(mail: dict) -> str:
    """The first line of the text part after the header and the exercise title — what an 8 am phone shows first."""
    lines = [ln for ln in mail["text"].splitlines() if ln.strip()]
    return lines[2]


# ── 1. answer first ─────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_elbow_question_is_answered_in_the_first_sentence():
    """Before: the first line was his own note; 'elbows flaring' sat only in a generic fault list."""
    mail = ff.render(ELBOWS, [ELBOWS], _allowlist(), _library())
    first = _first_sentence(mail)
    assert first.startswith("A little outward drift is normal"), first
    assert "shoulder-width" in first and "side walls" in first


def test_the_low_calf_feel_on_a_seated_raise_is_reassured_as_expected():
    """Before: the 20 Nov email gave the straight-knee sheet ('a hard squeeze at the top in the calf') and never said the
    low feel he described is what a bent-knee raise trains."""
    first = _first_sentence(ff.render(CALF_LOW, [CALF_LOW], _allowlist(), _library()))
    assert "exactly what this machine is meant to do" in first and "soleus" in first


@pytest.mark.parametrize(
    "exercise,note,symptom,expect",
    [
        (OTE, "not sure if im engaging it correctly", "not_feeling_target", "You're engaging it right if"),
        (CALF, "doesnt feel im doing the movement fully", "range", "A full rep on this machine"),
        (RDF, "i dont tend to get my arms behind my back", "range", "You don't need to get your arms behind your back"),
        ("Cable Fly Crossovers", "so many variations, never sure which one you want", "variation", "There are many good cable-fly setups"),
        (
            "Lying Db Tricep Extension",
            "doesnt really seem to be engaging triceps",
            "not_feeling_target",
            "When the triceps don't seem to work",
        ),
        (RDF, "still not sure my form is good", "general", "Your note doesn't name a specific fault"),
        (CALF, "sharp pain at the back of the heel today", "pain", "Your note mentions pain"),
    ],
)
def test_each_symptom_maps_to_its_answer(exercise, note, symptom, expect):
    from training import form_answers

    ans = form_answers.answer(exercise, note)
    assert ans["symptom"] == symptom and ans["answered"] and ans["answer"].startswith(expect), ans


def test_a_movement_with_no_answer_table_says_so_rather_than_inventing_one():
    from training import form_answers

    ans = form_answers.answer("Hack Squat", "elbows flare out")
    assert ans["answered"] is False and "can't answer this note" in ans["answer"]
    mail = ff.render(_row("2026-11-26", "Hack Squat", "ZZ", "not sure my form is right"), [], _allowlist(), _library())
    assert "can't answer this note" in _first_sentence(mail) and mail["answered"] is False


def test_a_pain_note_gets_no_coaching_and_no_hevy_cue():
    from training import form_answers

    ans = form_answers.answer(OTE, "elbow hurts at the bottom, sharp")
    assert ans["symptom"] == "pain" and ans["cues"] == [] and ans["note_cue"] == ""


def test_every_answer_pattern_is_complete_and_its_hevy_cue_is_lint_clean():
    """One test, every offender: each pattern carries check/feel/stop, 2–3 cues, a one-line Hevy cue with no banned token
    and no family cue's words (lint L1 / L8), and only known symptoms."""
    from training import form_answers as fa, hevy_note_grammar as g

    bad = []
    for pid in fa.patterns():
        e = fa._ANSWERS[pid]
        if not (e["check"] and e["feel"] and e["stop"] and 2 <= len(e["cues"]) <= fa.MAX_CUES):
            bad.append((pid, "shape"))
        cue = e["note_cue"]
        if g.phone_lines(cue) != 1 or any(re.search(p, cue, 0 if case else re.I) for p, _l, case in g.BANNED):
            bad.append((pid, "cue", cue))
        if any(fc in cue for fc in g.FAMILY_CUES.values()):
            bad.append((pid, "family cue words", cue))
        bad += [(pid, "symptom", s) for s in e["symptoms"] if s not in fa.SYMPTOMS]
        bad += [(pid, "symptom cues", s) for s, v in e["symptoms"].items() if len(v.get("cues") or e["cues"]) > fa.MAX_CUES]
    assert not bad, bad


# ── 2. one email per exercise ───────────────────────────────────────────────────────────────────────────────────────
def test_two_notes_on_one_lift_due_the_same_morning_are_one_email_answering_both():
    """Before: two emails, identical apart from the quoted note."""
    groups = ff.groups([ENGAGE, CALF_LOW, ELBOWS], ff.GROUP_BY_EXERCISE)
    assert [[r["date"] for r in g] for g in groups] == [["2026-11-29", "2026-11-25"], ["2026-11-20"]]
    mail = ff.render(groups[0], [ENGAGE, ELBOWS], _allowlist(), _library())
    assert mail["subject"] == f"Form follow-up: {OTE} (your 25 Nov + 29 Nov notes)"
    assert mail["symptoms"] == ["elbows_flare", "not_feeling_target"]  # each note answered, newest first
    assert mail["text"].index("A little outward drift") < mail["text"].index("You're engaging it right")
    text = mail["text"]  # the older note's quote sits ABOVE its own answer, never under the other note's (persona QA)
    assert text.index("Your earlier note, 25 Nov") < text.index("engaging it correctly") < text.index("You're engaging it right")


def test_the_grouping_switch_restores_one_email_per_note(monkeypatch):
    monkeypatch.setenv(ff.GROUPING_SWITCH, "note")
    assert ff.grouping_mode() == ff.GROUP_BY_NOTE and len(ff.groups([ENGAGE, ELBOWS])) == 2
    monkeypatch.setenv(ff.GROUPING_SWITCH, "anything else")
    assert ff.grouping_mode() == ff.GROUP_BY_EXERCISE and len(ff.groups([ENGAGE, ELBOWS])) == 1


# ── 3. verified links, and the labelled fallback ────────────────────────────────────────────────────────────────────
def test_a_lift_with_a_verified_video_links_the_video_not_a_search():
    """Before: three `/@<channel>/search?query=` links, the first three channels in file order (Squat University for a
    triceps extension)."""
    from training import form_video_library as fvl

    links = fvl.links_for(OTE, OTE_TID, _allowlist(), _library())
    assert links and all(lk["kind"] == "video" for lk in links)
    assert all("/search" not in lk["url"] and fvl.video_url_ok(lk["url"]) for lk in links)
    mail = ff.render(ELBOWS, [ELBOWS], _allowlist(), _library())
    assert "search?query" not in mail["html"] and links[0]["url"] in mail["html"]


def test_a_struck_channel_drops_its_video_and_the_fallback_is_labelled_a_search():
    from training import form_video_library as fvl

    allow = _allowlist()
    struck = dict(allow, channels=[c for c in allow["channels"] if "RenaissancePeriodization" not in c["url"]])
    links = fvl.links_for(OTE, OTE_TID, struck, _library())  # its only verified video is RP's
    assert links and all(lk["kind"] == "search" and "/search?query=" in lk["url"] for lk in links)
    assert all("RenaissancePeriodization" not in lk["url"] for lk in links)
    html = ff.render(ELBOWS, [ELBOWS], struck, _library())["html"]
    assert "a channel search — no verified video for this lift yet" in html


def test_a_lift_with_no_library_entry_or_no_video_falls_back_to_labelled_searches():
    from training import form_video_library as fvl

    for exercise, tid in (("Hack Squat", "ZZ"), ("Triceps Kickback (Dumbbell)", "6127A3AD")):
        links = fvl.links_for(exercise, tid, _allowlist(), _library())
        assert links and len(links) <= fvl.MAX_SEARCHES and {lk["kind"] for lk in links} == {"search"}, exercise


def test_an_unreadable_library_degrades_to_searches_never_a_guess(tmp_path):
    from training import form_video_library as fvl

    assert fvl.load_library(str(tmp_path / "missing.json")) == {}
    assert {lk["kind"] for lk in fvl.links_for(OTE, OTE_TID, _allowlist(), {})} == {"search"}


# ── 4. the cutoff is the note's day ─────────────────────────────────────────────────────────────────────────────────
def test_the_newest_calf_note_is_due_even_though_its_row_was_raised_before_the_ruling():
    """#6474 ux-10: the 27 Nov note's row was raised 28 Nov 00:00Z (before the 29 Nov ruling) and v1 skipped it while the
    older 20 Nov note, raised later by the backfill, was mailed."""
    due = ff.due([CALF_FULL], "2026-12-01")
    assert [r["date"] for r in due] == ["2026-11-27"]


def test_the_cutoff_window_holds_on_the_note_day():
    old = _row("2026-11-09", RDF, RDF_TID, "need to double check form", opened="2026-11-29T20:00:00Z")  # before the cutoff day
    stale = _row("2026-11-21", OTE, OTE_TID, "not sure", opened="2026-11-21T20:00:00Z")  # older than the max age by 12-06
    today_row = _row("2026-11-30", OTE, OTE_TID, "not sure")
    mailed = _row("2026-11-25", OTE, OTE_TID, "not sure", followup_email={"status": "sent"})
    question = dict(_row("2026-11-26", OTE, OTE_TID, "not sure"), subtype="question")
    assert ff.due([old, today_row, mailed, question], "2026-11-30") == []
    assert ff.due([stale], "2026-12-05") == [stale] and ff.due([stale], "2026-12-06") == []
    assert ff.FOLLOWUP_SINCE_DATE == "2026-11-20"


def test_send_due_mails_one_html_email_per_exercise_with_a_text_twin():
    from test_form_followup_5573 import FakeSES, FakeTable

    t = FakeTable()
    for r in (ELBOWS, ENGAGE, CALF_FULL):
        t.put_item(Item=dict(r))
    ses = FakeSES()
    out = ff.send_due(
        t, ses, sender="s@x", recipient="r@x", dry_run=False, today="2026-11-30", now_iso="2026-11-30T16:00:00Z", allowlist=_allowlist()
    )
    assert out["due"] == 3 and out["sent"] == 2 and len(ses.sent) == 2
    body = ses.sent[0]["Content"]["Simple"]["Body"]
    assert body["Html"]["Data"].startswith("<!DOCTYPE html>") and "A little outward drift" in body["Text"]["Data"]
    rows = {r["date"]: r for r in t.items.values()}
    assert all(rows[d]["followup_email"]["status"] == "sent" for d in ("2026-11-29", "2026-11-25", "2026-11-27"))
    assert rows["2026-11-27"]["status"] == "answered" and rows["2026-11-27"]["channel"] == "email"


# ── 5. the library contract ─────────────────────────────────────────────────────────────────────────────────────────
def test_every_library_video_is_verified_on_an_approved_channel_with_a_matching_title():
    """One test, every offender. The live re-check is `scripts/verify_form_video_library.py` (oEmbed); this pins the record."""
    from training import form_video_library as fvl

    lib, allowed = _library(), {c["url"].lower() for c in _allowlist()["channels"]}
    bad, seen_tids = [], {}
    for key, e in lib["exercises"].items():
        if not e.get("titles") or e.get("priority") not in ("form_note", "frequency"):
            bad.append((key, "entry shape"))
        for tid in e.get("template_ids") or []:
            if tid in seen_tids:
                bad.append((key, "template id also on", seen_tids[tid]))
            seen_tids[tid] = key
        if not e["videos"] and e.get("fallback") != "search":
            bad.append((key, "no video and no labelled fallback"))
        for v in e["videos"]:
            ch = str(v.get("channel_url") or "").lower()
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(v.get("verified_on") or "")):
                bad.append((key, v.get("url"), "verified_on"))
            if ch not in allowed or str(v.get("oembed_author_url") or "").lower() != ch:
                bad.append((key, v.get("url"), "channel not on the approved allowlist"))
            if not v.get("title_match") or v["title_match"].lower() not in str(v.get("oembed_title") or "").lower():
                bad.append((key, v.get("url"), "title_match"))
            if not fvl.video_url_ok(v.get("url")) or urlparse(v["url"]).netloc != "www.youtube.com":
                bad.append((key, v.get("url"), "not a single YouTube video"))
    assert not bad, bad
    order = [e["priority"] for e in lib["exercises"].values()]
    assert order == sorted(order, key=lambda p: p != "form_note"), "his form-note movements come first"


def test_the_library_ships_in_the_lambda_bundle():
    sys.path.insert(0, str(ROOT / "deploy"))
    import build_bundle

    assert "config/form_video_library.json" in build_bundle.bundled_extra_paths()


# ── 6. the cue on the lift's next Hevy note ─────────────────────────────────────────────────────────────────────────
def test_note_cues_take_the_newest_note_per_lift_inside_the_window():
    cues = ff.note_cues([ENGAGE, ELBOWS, CALF_LOW, CALF_FULL], "2026-12-02")
    assert cues == {
        OTE_TID: {"cue": "Elbows forward, shoulder-width.", "date": "2026-11-29"},
        CALF_TID: {"cue": "Up onto the big toe, hold the top.", "date": "2026-11-27"},
    }
    assert ff.note_cues([ELBOWS], "2026-12-28") == {}  # 29 days on: outside the window
    assert ff.note_cues([ELBOWS], "2026-11-29") == {}  # never on the note's own day


CATALOG = {
    "barbell_bench_press": {
        "title": "Bench Press (Barbell)",
        "equipment": "barbell",
        "anchor_family": "bench",
        "hevy_template_id_hint": "B",
    },
    "ote_cable": {"title": OTE, "equipment": "cable", "hevy_template_id_hint": OTE_TID},
    "seated_calf": {"title": CALF, "equipment": "machine", "hevy_template_id_hint": CALF_TID},
}


def _sess(date, lb):
    return {"date": date, "sets": [{"weight_kg": lb * 0.45359237, "reps": 10, "rpe": 8, "type": "normal"} for _ in range(3)]}


def _routine(history, form_cues):
    from training import lift_note
    from training.routine_ir import ExerciseBlock, RoutineSpec, Set

    lb = 0.45359237
    blocks = [
        ExerciseBlock(
            movement_key=k, sets=[Set(weight_kg=w * lb, rep_range_start=lo, rep_range_end=hi) for _ in range(3)], rationale_tag=tag
        )
        for k, w, lo, hi, tag in (
            ("barbell_bench_press", 185, 4, 6, "anchor:bench:moderate"),
            ("ote_cable", 40, 10, 12, "accessory"),
            ("seated_calf", 90, 10, 12, "accessory"),
        )
    ]
    rec = lift_note.compose_blocks(blocks, CATALOG, load_floors={}, history_index=history, target_date="2026-12-02", form_cues=form_cues)
    return RoutineSpec(
        routine_id="r6497", target_date="2026-12-02", archetype="full_body", title="t", exercises=blocks, inputs_snapshot=rec
    )


HISTORY = {"B": [_sess("2026-11-25", 185)], OTE_TID: [_sess("2026-11-29", 40)], CALF_TID: [_sess("2026-11-27", 90)]}


def test_the_top_cue_rides_the_next_hevy_note_and_lints_clean():
    from training import hevy_note_lint, session_block
    from training.hevy_compiler import to_create_body

    cues = ff.note_cues([ELBOWS, CALF_FULL], "2026-12-02")
    ir = _routine(HISTORY, cues)
    notes = {b.movement_key: b.notes for b in ir.exercises}
    assert "Elbows forward, shoulder-width." in notes["ote_cable"]
    assert "Up onto the big toe, hold the top." in notes["seated_calf"]
    assert "Full stretch at the bottom; knees soft." in notes["seated_calf"]  # the family cue is never displaced
    session_block.place_on_first(ir)
    body = to_create_body(ir, lambda k: "T-" + k, why_note=session_block.why_note_for(ir, ""))
    res = hevy_note_lint.lint_wire(body, ir, catalog=CATALOG)
    assert res.ok, res.lines()


def test_the_cue_is_spent_once_he_has_trained_the_lift_since_the_note_and_absent_without_cues():
    cues = ff.note_cues([ELBOWS], "2026-12-02")
    later = dict(HISTORY, **{OTE_TID: [_sess("2026-12-01", 40), _sess("2026-11-29", 40)]})  # most recent first
    assert "Elbows forward" not in {b.movement_key: b.notes for b in _routine(later, cues).exercises}["ote_cable"]
    plain = {b.movement_key: b.notes for b in _routine(HISTORY, None).exercises}
    assert "Elbows forward" not in plain["ote_cable"] and "big toe" not in plain["seated_calf"]


# ── 7. the verifier: the only way a URL gets into the library ───────────────────────────────────────────────────────
def _verifier():
    sys.path.insert(0, str(ROOT / "scripts"))
    import verify_form_video_library

    return verify_form_video_library


RP = "https://www.youtube.com/@RenaissancePeriodization"
CANDIDATE = {"url": "https://www.youtube.com/watch?v=abc", "channel_url": RP, "title_match": "Overhead Triceps Extension"}
LIVE = {"title": "Cable Overhead Triceps Extension", "author_url": RP}


def test_the_verifier_passes_a_live_matching_video_and_fails_each_way_one_can_be_wrong():
    v, allowed = _verifier(), {c["url"].lower() for c in _allowlist()["channels"]}
    other = "https://www.youtube.com/@someoneelse"
    assert v.check_video(CANDIDATE, allowed, fetch=lambda u: LIVE)[0]
    assert not v.check_video(CANDIDATE, allowed, fetch=lambda u: None)[0]  # removed, private or a bad id
    assert not v.check_video(CANDIDATE, allowed, fetch=lambda u: dict(LIVE, author_url=other))[0]  # another channel's video
    assert not v.check_video(CANDIDATE, allowed, fetch=lambda u: dict(LIVE, title="Leg Press"))[0]  # not this exercise
    assert not v.check_video(dict(CANDIDATE, channel_url=other), allowed, fetch=lambda u: dict(LIVE, author_url=other))[0]
    assert not v.check_video(dict(CANDIDATE, title_match=""), allowed, fetch=lambda u: LIVE)[0]  # no title_match, no pass


def test_the_verifier_exits_1_on_any_failure_and_0_when_every_record_matches(monkeypatch):
    v, lib = _verifier(), _library()
    recorded = {
        x["url"]: {"title": x["oembed_title"], "author_url": x["oembed_author_url"]} for e in lib["exercises"].values() for x in e["videos"]
    }
    monkeypatch.setattr(v, "oembed", lambda url, timeout=15.0: recorded.get(url))
    assert v.main([]) == 0  # offline: the stored oEmbed records satisfy the live check's own rules
    monkeypatch.setattr(v, "oembed", lambda url, timeout=15.0: None)
    assert v.main([]) == 1
