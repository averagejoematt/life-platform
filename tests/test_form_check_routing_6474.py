"""tests/test_form_check_routing_6474.py — a "check my form" note is a form request, so it reaches the form email (#6474 safety-9).

The 2026-11-30 Hevy review (safety-9): the note layer's `form_check_requested` tag (`exercise_library.note_signal_tags`) had
no consumer, and the request detector (`training_notes.owner_request_of`) missed the plain phrasing — "can you check my form
on this" raised no request row, so no form email (R3, owner 2026-11-29: "email per note, next morning", ADR-170's named
exception) and no coach-packet line. Owner ruling 2026-12-12: build the routing.

Now ONE pattern (`training_notes_requests.FORM_CHECK_RE`) decides both: the tag and a `form_guidance` request. A note
carrying the tag raises the request; the request is the existing row -> email path, unchanged. Every note here is
synthetic (public repo).

Clock: `today` / `now_iso` are passed to every call that would read one (#4848).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

for _k, _v in (("TABLE_NAME", "life-platform-test"), ("USER_ID", "matthew"), ("S3_BUCKET", "test-bucket"), ("AWS_REGION", "us-west-2")):
    os.environ.setdefault(_k, _v)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lambdas"))
sys.path.insert(0, str(ROOT))

from training import (
    exercise_library as el,  # noqa: E402
    form_followup as ff,  # noqa: E402
    note_requests as nr,  # noqa: E402
    training_notes as tn,  # noqa: E402
)

TODAY = "2026-12-12"
NOW = "2026-12-12T18:00:00Z"

# Synthetic phrasings of a direct ask to check his form — none of them carries the ask + medium + topic triple or a
# concern marker, so before #6474 every one returned None from the detector.
FORM_CHECK_ASKS = [
    "can you check my form on this",
    "check my form please",
    "also need a form check",
    "also need to check form - felt it in the elbow more than the muscle",
    "can you look at my form on the last set",
    "form check?",
]
# Not an ask to check form: a self-note, a report about a set, a past check, a negation.
NOT_FORM_CHECKS = [
    "may need to lower the weight for perfecting form",
    "felt off on rep 6",
    "Form slipped on the last set",
    "checked the pin height, form felt fine",
    "no need to check form on this one, it felt solid",
]


def test_a_direct_form_check_ask_is_a_form_guidance_request():
    """Failing-first: on main every ask below returned None (the detector needed an ask + a medium + a topic, or a
    concern marker). Mutation control: drop the FORM_CHECK_RE rule from `owner_request_of` — every one goes back to None.
    One test, every offender reported."""
    offenders = {n: tn.owner_request_of(n) for n in FORM_CHECK_ASKS if (tn.owner_request_of(n) or {}).get("subtype") != "form_guidance"}
    assert not offenders, offenders


def test_a_form_check_question_is_routed_as_a_form_request_not_a_question():
    """'form check?' carries a question mark: the form request wins (a question row waits for a chat; a form row is mailed)."""
    assert tn.owner_request_of("form check?")["subtype"] == "form_guidance"
    # the issue's existing question stays a question: no check ask, a '?' after a word
    pushdown = "is this one of the better tricep exercises? went lighter to focus on form."
    assert tn.owner_request_of(pushdown)["subtype"] == "question"


def test_non_asks_raise_nothing_and_carry_no_tag():
    offenders = {n: (tn.owner_request_of(n), el.note_signal_tags(n)) for n in NOT_FORM_CHECKS}
    offenders = {n: v for n, v in offenders.items() if v[0] is not None or "form_check_requested" in v[1]}
    assert not offenders, offenders


def test_the_tag_and_the_request_are_one_pattern():
    """safety-9 itself: the `form_check_requested` tag had no consumer. Every note that carries it now raises a form
    request (the consumer is the request row -> the morning form email), and the two read one function
    (`training_notes_requests.form_check_ask`) — the library keeps no pattern of its own."""
    assert not hasattr(el, "_FORM_CHECK_RE")
    tagged = [n for n in FORM_CHECK_ASKS + NOT_FORM_CHECKS if "form_check_requested" in el.note_signal_tags(n)]
    assert sorted(tagged) == sorted(FORM_CHECK_ASKS)
    unrouted = [n for n in tagged if (tn.owner_request_of(n) or {}).get("subtype") != "form_guidance"]
    assert not unrouted, unrouted


def test_a_form_check_note_reaches_the_morning_email_path():
    """End to end over the existing path: the note-layer item carries the owner_request signal, `raise_requests` writes a
    form_guidance row, and `form_followup.due` picks it the next morning. Nothing new is mailed beyond R3's 'per form note'."""
    rec = tn.extract_signals("can you check my form on this", llm_fn=None, date="2026-12-11")
    assert any(s["class"] == "owner_request" for s in rec["signals"])
    item = {
        "date": "2026-12-11",
        "workout_id": "w-synthetic",
        "workout_uid": "hevy:w-synthetic",
        "exercise_name": "Synthetic Press",
        "template_id": "SYNTH001",
        "occurrence": 0,
        "note_raw": "can you check my form on this",
        "note_hash": "h",
        "signals": rec["signals"],
    }

    class Table:
        def __init__(self):
            self.items = []

        def put_item(self, Item, **kw):
            self.items.append(Item)

        def query(self, **kw):
            return {"Items": []}

    t = Table()
    out = nr.raise_requests(t, [item], today=TODAY, now_iso=NOW, movements={})
    assert out["raised"] == 1 and out["subtypes"] == ["form_guidance"], out
    assert [r["sk"] for r in ff.due(t.items, TODAY)] == [t.items[0]["sk"]]


def test_the_extractor_version_moved():
    """The deterministic output moved, so the version moves (#3816)."""
    assert tn.ALGO_VERSION >= "note-extractor@1.6.0"
