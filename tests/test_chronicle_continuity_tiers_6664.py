"""tests/test_chronicle_continuity_tiers_6664.py — the Chronicle's continuity in two tiers, and the causal/inner-state rubric.

Owner decisions 2026-12-13 (#6664):
  6. Verified events and data are the authoritative historical context; prior unapproved drafts may inform narrative
     continuity only as explicitly provisional context, never as evidence. Fix the week-labelling bug; test held,
     missing, tombstoned and revised weeks.
  7. Causal claims and invented-feeling claims join the editorial review rubric; unsupported ones are flagged for
     correction or owner review; reflective writing and evidence-grounded uncertainty are preserved.

What is proven here (no model is called; every row is a synthetic row in the stored shape):
  1. every row is labelled by its OWN ``week_number`` — never by its position among the rows read (the G5 defect:
     week 10's text was checked as "Week 13");
  2. tiers: owner-approved rows are AUTHORITATIVE; drafts awaiting approval after the last approved week are
     PROVISIONAL; retired, sent-back, withdrawn and tombstoned rows are neither; a week nothing covers is MISSING —
     for a held draft, the live three-drafts case, a missing week, an earlier cycle's colliding week numbers and a
     revised (second-edition) installment;
  3. the writer's prompt marks every provisional draft as unapproved and not evidence, says nothing may be asserted on
     a draft alone, and names each gap;
  4. the critics never accept a provisional draft as a source: the callback/repeat memory, the fact read's request and
     the editor's packet carry no draft text, and a figure only a draft supports is flagged;
  5. the rubric names causal and inner-state claims in both directions, and the body's causal phrasing is a ``craft:``
     review note (the owner's preview), never a hold and never a rewrite by code;
  6. nothing here writes a row or changes an approval state.
"""

from __future__ import annotations

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lambdas"))

from content import autopublish_audit, story_craft, story_editor, story_pipeline, story_writers  # noqa: E402

PK = "USER#matthew#SOURCE#chronicle"

# the season calendar the rows below are keyed by: week N ends on the Tuesday N-1 weeks after 2026-09-08
_ENDS = [
    "2026-09-08",
    "2026-09-15",
    "2026-09-22",
    "2026-09-29",
    "2026-10-06",
    "2026-10-13",
    "2026-10-20",
    "2026-10-27",
    "2026-11-03",
    "2026-11-10",
    "2026-11-17",
    "2026-11-24",
    "2026-12-01",
    "2026-12-08",
    "2026-12-15",
]
WEEKS = [{"week": i + 1, "start": e, "end": e, "date": e, "day_first": 1, "day_last": 7} for i, e in enumerate(_ENDS)]


def _md(week: int, sentinel: str) -> str:
    return f'"Synthetic Week {week}"\n\nSYNTHETIC {sentinel}. He walked on the long loop and the scale moved.\n\n---\n*Week {week} of The Measured Life*'


def _published(week: int, sentinel: str, **extra):
    d = _ENDS[week - 1]
    return {
        "pk": PK,
        "sk": f"DATE#{d}",
        "date": d,
        "week_number": week,  # DynamoDB returns a Decimal; int() reads both
        "status": "published",
        "phase": "experiment",
        "title": f"Synthetic Week {week}",
        "approved_at": f"{d}T19:00:00Z",
        "content_markdown": _md(week, sentinel),
        **extra,
    }


def _draft(week: int, sentinel: str, **extra):
    row = _published(week, sentinel, **extra)
    row.pop("approved_at")
    return {**row, "status": "draft", "approval_token": "synthetic-token", "publish_hold": "craft hold", **extra}


def _retired(week: int, sentinel: str):
    row = _draft(week, sentinel)
    return {**row, "status": "retired", "retired_from_status": "changes_requested", "retired_at": "2026-12-01T00:00:00Z"}


class _Table:
    """A read-only chronicle partition. Any write raises: continuity is a read (owner decision 8 / non-goal)."""

    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def query(self, **kw):
        self.calls.append("query")
        return {"Items": [dict(r) for r in self.rows]}

    def __getattr__(self, name):  # put_item, update_item, delete_item, ...
        raise AssertionError(f"continuity wrote to the table: {name}")


@pytest.fixture(autouse=True)
def _calendar(monkeypatch):
    from content import story_dossier

    monkeypatch.setattr(
        story_dossier, "season_weeks", lambda genesis=None, through=None: [w for w in WEEKS if w["end"] <= (through or "9")]
    )


def _live_rows():
    """The live shape of 2026-12: week 6 and week 10 approved, week 7 never written, weeks 8, 9 and 11 retired, three
    drafts (12, 13, 14) waiting; the week being written is 15."""
    return [
        _published(6, "APPROVED-W6"),
        _retired(8, "RETIRED-W8"),
        _retired(9, "RETIRED-W9"),
        _published(10, "APPROVED-W10 the scale read 292.6"),
        _retired(11, "RETIRED-W11"),
        _draft(12, "DRAFT-W12"),
        _draft(13, "DRAFT-W13 he logged 4,812 steps"),
        _draft(14, "DRAFT-W14"),
    ]


def _cont(rows, date, n):
    return story_pipeline.continuity_before(_Table(rows), PK, date, n)


# ── 1. labels: each row by its own week ─────────────────────────────────────


def test_the_live_case_labels_each_row_by_its_own_week_not_its_position():
    c = _cont(_live_rows(), "2026-12-15", 15)
    assert [e["week"] for e in c["authoritative"]] == [10, 6]
    assert [e["week"] for e in c["provisional"]] == [14, 13, 12]
    assert c["missing"] == [11]
    prev = story_pipeline.previous_texts(c)
    assert sorted(prev) == [6, 10], "the G5 defect: positional labels would key these 14 and 13"
    assert "APPROVED-W10" in prev[10] and "APPROVED-W6" in prev[6]
    assert story_pipeline._published_before(_Table(_live_rows()), PK, "2026-12-15", 15) == prev
    assert [e["date"] for e in c["authoritative"]] == ["2026-11-10", "2026-10-13"]


def test_a_row_without_week_number_is_labelled_by_its_date_and_a_row_at_or_after_this_week_is_not_its_past():
    row = _published(10, "NO-WEEK-FIELD")
    row.pop("week_number")
    c = _cont([row, _published(9, "W9")], "2026-12-15", 15)
    assert [e["week"] for e in c["authoritative"]] == [10, 9]
    # a row labelled week 15 dated before the week ends (a regenerated early row) is not week 15's past
    c = _cont([_published(10, "W10"), {**_draft(14, "W14"), "week_number": 15}], "2026-12-15", 15)
    assert c["provisional"] == [] and c["missing"] == [11, 12, 13, 14]


def test_last_week_in_the_callback_gate_is_week_n_minus_1_not_the_newest_row_held():
    prev = {10: _md(10, "the scale read 292.6")}
    sent = "Last week the scale read 301.4 pounds."
    assert story_craft.callback_findings(sent, prev), "the pre-#6664 reading (no week) still checks the newest row"
    assert story_craft.callback_findings(sent, prev, week=11), "week 11: last week IS week 10"
    assert story_craft.callback_findings(sent, prev, week=15) == [], "week 15: last week is 14, not week 10's text"


# ── 2. tiers: held, missing, tombstoned, revised ────────────────────────────


def test_a_held_draft_before_the_current_week_is_provisional():
    c = _cont([_published(8, "APPROVED-W8"), _draft(9, "HELD-W9")], "2026-11-10", 10)
    assert [e["week"] for e in c["authoritative"]] == [8]
    assert [(e["week"], e["status"]) for e in c["provisional"]] == [(9, "draft")]
    assert c["missing"] == []
    assert story_pipeline.previous_texts(c) == {8: _md(8, "APPROVED-W8")}
    assert story_pipeline.unverified_weeks(c) == [9]


def test_a_draft_older_than_an_approved_week_is_superseded_and_dropped():
    c = _cont([_draft(7, "STALE-W7"), _published(8, "APPROVED-W8")], "2026-11-10", 10)
    assert c["provisional"] == [] and c["missing"] == [9]


def test_a_missing_week_between_installments_is_a_named_gap():
    c = _cont([_published(4, "W4"), _published(5, "W5")], "2026-10-20", 7)
    assert c["missing"] == [6]
    block = story_writers.continuity_block(c)
    assert "no installment covers Week 6" in block and "Do not invent what happened" in block
    # a gap between two approved rows earlier in the season is the writer's past it does not read: not listed
    c = _cont([_published(3, "W3"), _published(5, "W5")], "2026-10-13", 6)
    assert c["missing"] == [] and sorted(story_pipeline.previous_texts(c)) == [3, 5]


def test_an_earlier_cycles_tombstoned_rows_with_colliding_week_numbers_are_in_neither_tier():
    pilot = {"phase": "pilot", "tombstone": True, "tombstoned_at": "2026-09-05T00:00:00Z", "hidden": True, "cycle": 2}
    rows = [
        {**_published(1, "PILOT-W1"), "date": "2026-08-11", "sk": "DATE#2026-08-11", **pilot},
        {**_published(2, "PILOT-W2"), "date": "2026-08-25", "sk": "DATE#2026-08-25", **pilot},
        {**_draft(1, "PILOT-DRAFT-W1"), "date": "2026-09-01", "sk": "DATE#2026-09-01", **pilot},
        # an earlier row that carries no flag but a week number above the story's own: not this story's past
        {**_published(9, "STRAY-W9"), "date": "2026-07-14", "sk": "DATE#2026-07-14", "phase": "pilot"},
        _published(1, "CURRENT-W1"),
        _draft(2, "CURRENT-DRAFT-W2"),
    ]
    c = _cont(rows, "2026-09-22", 3)
    assert [(e["week"], e["date"]) for e in c["authoritative"]] == [(1, "2026-09-08")]
    assert [(e["week"], e["date"]) for e in c["provisional"]] == [(2, "2026-09-15")]
    everything = json.dumps(c)
    for gone in ("PILOT-W1", "PILOT-W2", "PILOT-DRAFT-W1", "STRAY-W9"):
        assert gone not in everything, gone


def test_retired_withdrawn_and_sent_back_rows_are_in_neither_tier():
    rows = [
        _published(5, "W5"),
        {**_published(6, "WITHDRAWN-W6"), "withdrawn": "owner", "withdrawn_at": "2026-12-02T00:00:00Z"},
        {**_draft(7, "SENT-BACK-W7"), "status": "changes_requested"},
        _retired(8, "RETIRED-W8"),
        {**_draft(9, "UNLISTED-W9"), "unlisted": True},
    ]
    c = _cont(rows, "2026-11-10", 10)
    assert [e["week"] for e in c["authoritative"]] == [5] and c["provisional"] == []
    assert c["missing"] == [6, 7, 8, 9]
    for gone in ("WITHDRAWN", "SENT-BACK", "RETIRED", "UNLISTED"):
        assert gone not in json.dumps(c)


def test_a_revised_installment_is_read_in_its_current_edition_with_its_label_from_the_row():
    revised = _published(
        4,
        "SECOND-EDITION",
        revisions=[
            {
                "at": "2026-11-05T10:00:00Z",
                "backup_ref": "s3://synthetic/backup.json",
                "fields": ["content_markdown"],
                "reason": "SYNTH-REASON",
            },
            {"at": "2026-11-21T10:00:00Z", "backup_ref": "s3://synthetic/b2.json", "fields": ["title"], "reason": "SYNTH-REASON-2"},
        ],
        corrected_at="2026-11-21T10:00:00Z",
        previous_title="FIRST-EDITION TITLE",
    )
    # redated: its date is not a season week end, so only its own week_number can label it
    revised.update({"date": "2026-09-30", "sk": "DATE#2026-09-30"})
    c = _cont([revised], "2026-10-06", 5)
    (e,) = c["authoritative"]
    assert e["week"] == 4 and "SECOND-EDITION" in e["text"] and "FIRST-EDITION" not in e["text"]
    block = story_writers.continuity_block(c)
    assert "Week 4 (2026-09-30), approved" in block
    assert "Corrected on 2026-11-05, 2026-11-21" in block and "current edition" in block
    assert "SYNTH-REASON" not in block, "a correction's reason can name what a privacy correction removed"


def test_no_past_at_all_is_an_empty_view():
    c = _cont([], "2026-09-08", 1)
    assert c == {"week": 1, "authoritative": [], "provisional": [], "missing": []}
    assert story_writers.continuity_block(c) == ""


# ── 3. the writer's prompt marks the provisional tier ───────────────────────


def test_the_writer_context_marks_every_draft_as_provisional_and_not_evidence():
    c = _cont(_live_rows(), "2026-12-15", 15)
    ctx = story_writers._context({"week": 15}, {"lead": "x"}, {}, 15, c)
    approved_at = ctx.index("THE LAST APPROVED INSTALLMENT — Week 10 (2026-11-10)")
    drafts_at = ctx.index("LATER DRAFTS STILL AWAITING THE OWNER'S APPROVAL")
    assert approved_at < drafts_at < ctx.index("WEEK 15 DOSSIER")
    for w, d in ((12, "2026-11-24"), (13, "2026-12-01"), (14, "2026-12-08")):
        assert f"--- Week {w} ({d}) — {story_writers.PROVISIONAL_MARK} ---" in ctx
    assert ctx.count(story_writers.PROVISIONAL_MARK) == 4  # the heading + each of the three drafts
    assert "Nothing may be asserted as a fact, an event or a cause on the strength of a draft alone" in ctx
    assert "no installment covers Week 11" in ctx
    assert "APPROVED-W6" not in ctx, "the writer reads the latest approved installment; the gates keep the last two"
    assert "RETIRED" not in ctx
    # every draft's text sits AFTER the provisional heading, never under the approved one
    for s in ("DRAFT-W12", "DRAFT-W13", "DRAFT-W14"):
        assert ctx.index(s) > drafts_at
    # the standing rule is in the writers' system prompt too
    assert "UNAPPROVED DRAFT is not evidence" in story_writers.SEASON_BRIEF
    assert "A week listed as having no installment stays a gap" in story_writers.SEASON_BRIEF


def test_a_plain_previous_installment_renders_exactly_as_before():
    """The season runner passes a string: its prompt is byte-identical to the pre-#6664 shape."""
    ctx = story_writers._context({"week": 3}, {}, {}, 3, "PREV TEXT")
    assert "THE PREVIOUS INSTALLMENT (for continuity — do not repeat it):\nPREV TEXT\n\n" in ctx
    assert story_writers.authoritative_only("PREV TEXT") == "PREV TEXT"


# ── 4. the critics never take a draft as a source ───────────────────────────


def _gates(c, allowed=("292.6",)):
    g = story_pipeline._Gates(
        15, {"week": 15}, {}, {}, None, story_pipeline.previous_texts(c), unverified_weeks=story_pipeline.unverified_weeks(c)
    )
    g.allowed = set(allowed)
    return g


def test_a_figure_only_a_provisional_draft_supports_is_flagged():
    c = _cont(_live_rows(), "2026-12-15", 15)
    g = _gates(c)
    assert g.unverified == {11, 12, 13, 14}
    hits = story_pipeline._callbacks(g, "In Week 13 he logged 4,812 steps on the long loop.")
    assert hits and "Week 13, which has no approved installment" in hits[0] and "not evidence" in hits[0]
    assert story_pipeline._callbacks(g, "Last week he logged 4,812 steps.")[0].count("Week 14")
    assert story_pipeline._callbacks(g, "Week 11 went unrecorded, and 4,812 is not a number it holds.")  # a gap too
    # the same recall of the APPROVED week, carrying its own figure, passes; a figure this week's dossier holds passes
    assert story_pipeline._callbacks(g, "In Week 10 the scale read 292.6.") == []
    assert story_pipeline._callbacks(g, "In Week 13 the scale was near 292.6.") == []
    # the hard gates carry it (a corrective rewrite's input and, unanswered, a hold) — never a craft note
    md = '"T"\n\nIn Week 13 he logged 4,812 steps on the long loop.\n\n---\n*Week 15 of The Measured Life*'
    assert any("no approved installment" in f for f in g.post_deterministic(md, "end_turn"))
    assert not any(f.startswith(autopublish_audit.STYLE_PREFIXES) for f in g.post_deterministic(md, "end_turn"))


def test_the_critics_evidence_excludes_the_provisional_tier(monkeypatch):
    c = _cont(_live_rows(), "2026-12-15", 15)
    g = _gates(c)
    memory = json.dumps(g.previous) + json.dumps(g.context, default=str)
    for s in ("DRAFT-W12", "DRAFT-W13", "DRAFT-W14", story_writers.PROVISIONAL_MARK):
        assert s not in memory
    body = story_writers.fact_check_body("Some installment.", g.dossier, context=g.context)
    assert not any(s in json.dumps(body) for s in ("DRAFT-W12", "DRAFT-W13", "DRAFT-W14"))
    packet = story_editor.packet_for({"week": 15}, {}, {}, 15, story_writers.authoritative_only(c))
    assert "APPROVED-W10" in packet and "DRAFT-W1" not in packet and story_writers.PROVISIONAL_MARK not in packet
    assert "no installment covers Week 11" in packet  # the gaps stay: a gap is a fact about the record, not a draft's claim


@pytest.mark.parametrize("editor_on", [False, True])
def test_live_week_gives_drafts_to_the_writer_only(monkeypatch, editor_on):
    """End to end through ``live_week`` with every model faked: the writer's input carries the marked drafts; no fact
    read, no editor packet and no gate memory does; nothing is written."""
    from ai import bedrock_client, budget_guard
    from content import story_desk, story_dossier, story_ledger

    monkeypatch.setattr(story_dossier, "week_dossier", lambda table, w: ({"week": 15, "roster": []}, []))
    monkeypatch.setattr(story_ledger, "latest_visible", lambda table, pk, d: {})
    monkeypatch.setattr(story_desk, "run_desk", lambda dossier, ledger, week, log=print: {"top_line": ""})
    monkeypatch.setattr(story_pipeline, "load_private_calls", lambda table: story_pipeline.private_call_check.NOT_WIRED)
    monkeypatch.setattr(budget_guard, "allow", lambda feature: True)
    seen = {"writer": [], "fact": [], "editor": []}

    def write_chronicle(dossier, budget, ledger, *, week, previous=None, fix=None, prior_draft=None, invoke=None):
        seen["writer"].append(story_writers._context(dossier, budget, ledger, week, previous))
        return '"T"\n\nHe walked.\n\n---\n*Week 15 of The Measured Life*', "end_turn"

    def fact_check(text, dossier, *, context=None, invoke=None):
        seen["fact"].append(json.dumps(story_writers.fact_check_body(text, dossier, context=context)))
        return []

    def editor_call(body, model):
        seen["editor"].append(json.dumps(body))
        return {"stop_reason": "end_turn", "content": [{"type": "text", "text": json.dumps({"revision": "", "changes": []})}]}

    monkeypatch.setattr(story_writers, "write_chronicle", write_chronicle)
    monkeypatch.setattr(story_writers, "fact_check", fact_check)
    monkeypatch.setattr(
        story_writers,
        "write_episode",
        lambda *a, **k: (
            {"title": "t", "excerpt": "e", "turns": [{"speaker": "elena", "line": "I'm Elena Voss. This has been The Measured Life."}]},
            "end_turn",
        ),
    )
    monkeypatch.setattr(bedrock_client, "invoke_with_retry", editor_call)
    if editor_on:
        monkeypatch.setenv("STORY_EDITOR", "on")
    else:
        monkeypatch.delenv("STORY_EDITOR", raising=False)
    table = _Table(_live_rows())
    out = story_pipeline.live_week(table, "2026-12-15", log=lambda *_: None)
    assert out["week"] == 15 and table.calls == ["query"]
    assert seen["writer"] and all("DRAFT-W13" in w and story_writers.PROVISIONAL_MARK in w for w in seen["writer"])
    assert seen["fact"] and not any("DRAFT-W1" in f for f in seen["fact"])
    assert not any("DRAFT-W1" in e for e in seen["editor"])
    if editor_on:
        assert seen["editor"], "the editor ran and its packet was checked"


# ── 5. the rubric: causal and inner-state claims, both directions ───────────


def test_the_fact_rubric_names_causal_and_inner_state_claims_and_protects_reflection():
    r = " ".join(story_writers.FACT_RUBRIC.split())  # the rubric's prose, its line wraps folded
    assert "a causal claim — X caused, led to, drove or explained Y" in r
    assert "a feeling, motive, thought or inner state attributed to Matthew that no source records" in r
    assert "His own words the dossier" in r and "narrator's uncertainty" in r
    assert "never a firmer cause" in r and "never harden a hedge into a fact" in r
    assert "Do not report reflective writing that is honest about its footing" in r
    assert "An earlier draft that" in r and "never approved is not a source" in r
    assert story_writers.fact_check_body("x", {})["system"] == story_writers.FACT_RUBRIC


@pytest.mark.parametrize(
    "text",
    [
        "The late dinner led to a restless night.",
        "The short sleep caused the low recovery score.",
        "The deficit is why his resting heart rate climbed.",
        "Thanks to the walks, the scale moved.",
    ],
)
def test_causal_phrasing_in_the_body_is_a_craft_note(text):
    hits = story_writers.causal_findings(text)
    assert len(hits) == 1 and hits[0].startswith(autopublish_audit.STYLE_PREFIXES), hits
    assert text[:20] in hits[0]


@pytest.mark.parametrize(
    "text",
    [
        "Weeks of early mornings that no one made him keep.",
        'The pre-registered call read: "a lower calorie target causing the weight to trend down."',
        "The walks and the better sleep arrived in the same week; the data cannot say whether one drove the other.",
        "Perhaps the quieter week mattered. It is hard not to read the steadier mornings as relief, but one week is one week.",
        "He wrote that the hard part was the evenings.",
    ],
)
def test_reflective_writing_negation_and_quoted_predictions_are_not_flagged(text):
    assert story_writers.causal_findings(text) == []


def test_the_causal_note_reaches_the_review_and_never_the_hard_gates():
    g = story_pipeline._Gates(15, {"week": 15}, {}, {})
    md = '"T"\n\nThe late dinner led to a restless night.\n\n---\n*Week 15 of The Measured Life*'
    assert any("causal phrasing" in f for f in g.review("The late dinner led to a restless night."))
    assert any("causal phrasing" in f for f in g.craft_post(md))
    assert not any("causal phrasing" in f for f in g.post_deterministic(md, "end_turn"))
    # pure: the text is reported, never rewritten
    text = "The late dinner led to a restless night."
    story_writers.causal_findings(text)
    assert text == "The late dinner led to a restless night."


def test_the_episode_gate_is_unchanged():
    """The Panel's spoken-word causal check keeps its own (hard) pattern; #6664 adds the body read beside it."""
    turns = [{"speaker": "elena", "line": "No one made him keep it. I'm Elena Voss. This has been The Measured Life."}]
    assert any("causal phrasing" in f for f in story_writers.spoken_word_findings(turns))
