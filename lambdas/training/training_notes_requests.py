"""training_notes_requests.py — the deterministic `owner_request` detector of the note layer (#5573, spec §5d).

Split out of `training_notes.py` for the #1665 module-size ceiling and re-exported there, so
`training_notes.owner_request_of` is the name every caller uses. Pure: no I/O, no model.
"""

from __future__ import annotations

import re

# ── owner_request (taxonomy amendment 2026-11-08, #5573) ──────────────────────
# A note in which Matthew asks the PLATFORM for something. Three subtypes, decided in this precedence order
# (the more specific deliverable wins when a note carries two):
#   rule_request   — "we should create a rule for that": a standing rule he wants the platform to adopt.
#   form_guidance  — an ASK ("may need", "email me", "send me", "please") + a guidance MEDIUM ("youtube", "video",
#                    "research", "guidance", "email") + a FORM topic (the `_FORM_RE` words, or "how to"). All three:
#                    "watched a youtube video on form" has a medium and a topic and asks for nothing.
#   form_guidance  — (#6474 safety-9, 2026-12-12) a direct ask to CHECK his form ("can you check my form on this",
#                    `FORM_CHECK_RE` / `form_check_ask`), read before the question rule.
#   question       — a question mark after a word, "not sure how/if/whether…", "should I/we", "is this a good…".
#   form_guidance  — (#5573, 2026-11-29) a FORM CONCERN with no ask: a form topic + an uncertainty/persistence marker
#                    ("Still not sure my form is good"), read after the question rule (see `_FORM_CONCERN_RE`).
# Measured 2026-11-08 over every stored Hevy exercise note (633 noted exercise-sessions, 149 distinct texts,
# 2021-04 → 2026-11): exactly the three requests the issue names fire, nothing else does — a plain form note
# ("felt off on rep 6") carries a form word and no ask, and is the negative control.
OWNER_REQUEST_SUBTYPES = ("form_guidance", "question", "rule_request")
_RULE_REQUEST_RE = re.compile(
    r"\b(?:create|make|add|set\s+up|write)\s+(?:a\s+|the\s+|that\s+)?(?:new\s+)?rule\b|\b(?:need|want)s?\s+a\s+(?:new\s+)?rule\b"
)
_REQUEST_ASK_RE = re.compile(
    r"\b(?:e-?mail(?:ed)?\s+(?:me|it\s+to\s+me)|send\s+me|show\s+me|(?:may|might|would|will)\s+need|i\s+need|"
    r"need\s+(?:some\s+)?(?:help|guidance|research)|can\s+you|could\s+you|please|would\s+like)\b"
)
_REQUEST_MEDIUM_RE = re.compile(r"\b(?:youtube|video|videos|clip|tutorial|research|guidance|cue\s+sheet|e-?mail(?:ed)?|link)\b")
_REQUEST_HOW_TO_RE = re.compile(r"\bhow\s+to\b")
# #5573 (2026-11-29 acceptance): a FORM CONCERN is a form_guidance request with no ask phrase. His form-help notes since
# 11-09 mostly read "Still not sure my form is good" / "Form still not good on this machine" / "still isnt obvious to me if
# im engaging it correctly" — uncertainty about HOW to do the movement, never "email me". Fires on a form topic (the
# `_FORM_RE` words, or "doing it right / the way") plus an UNCERTAINTY or a PERSISTENCE marker. A report about one set
# ("felt off on rep 6", "form slipped on the last set") carries neither and stays a plain form note. Read AFTER the
# question rule, so a note whose real ask is a question ("not one of the better tricep exercises? …") stays a question.
_FORM_CONCERN_RE = re.compile(
    r"\bnot\s+sure\b|\bnever\s+sure\b|\bunsure\b|\b(?:not|isn'?t|is\s+not)\s+(?:obvious|clear)\b|"
    r"\bstill\s+(?:not|isn'?t|need|doesn'?t|unsure|struggl)|\bneed(?:s)?\s+(?:some\s+)?help\b|\bdouble\s+check\b|"
    r"\b(?:if|whether)\s+i'?m\s+(?:doing|engaging|getting|hitting)\b"
)
_FORM_CONCERN_TOPIC_RE = re.compile(r"\bdoing\s+(?:it|this|the\s+movement)\s+(?:right|correctly|properly|the\s+way)\b")
# #6474 safety-9 (owner ruling 2026-12-12: build the routing): a direct ask to CHECK his form — "can you check my form on
# this", "also need a form check" — with no medium and no concern marker. ONE pattern: `exercise_library.note_signal_tags`
# tags the same match `form_check_requested`, so the tag and the request can never disagree. A bare "need ... form" is not
# in it ("may need to lower the weight for perfecting form" is a note to self), and a negated ask ("no need to check form")
# is not an ask (`form_check_ask`). Read BEFORE the question rule: "form check?" is a form request, mailed (R3), not a
# question left for a chat.
FORM_CHECK_RE = re.compile(r"\b(?:check|double\s+check|help\s+(?:with|on)|look\s+at|review)\b.{0,25}\bform\b|\bform\s+(?:check|help)\b")
_FORM_CHECK_NEGATED_RE = re.compile(r"\b(?:no|not|don'?t|dont|never|without)\b(?:\s+\w+){0,2}\s*$")
_QUESTION_RE = re.compile(
    r"(?<=[a-z])\s*\?|\bnot\s+sure\s+(?:how|if|whether|why|what|which)\b|\bshould\s+(?:i|we)\b|"
    r"\bis\s+(?:this|it)\s+(?:a\s+)?(?:good|better|worse|bad|worth|ok|okay|right)\b"
)


def form_check_ask(text: str) -> str | None:
    """The phrase of a direct ask to check his form in `text` (lower-cased, whitespace-collapsed), or None. A match with a
    negation in the two words before it ("no need to check form") is not an ask. Pure (#6474 safety-9)."""
    for m in FORM_CHECK_RE.finditer(text or ""):
        if not _FORM_CHECK_NEGATED_RE.search(text[max(0, m.start() - 40) : m.start()]):  # noqa: E203
            return m.group(0)
    return None


def owner_request_of(note_text: str):
    """The owner's request in one note — `{"subtype", "matched"}` — or None (#5573). Deterministic; no model.

    `matched` is the phrases that decided it, so a reviewer can see why a row was raised without re-running this.
    """
    t = " ".join((note_text or "").lower().split())
    if not t:
        return None
    m = _RULE_REQUEST_RE.search(t)
    if m:
        return {"subtype": "rule_request", "matched": [m.group(0)]}
    ask, medium = _REQUEST_ASK_RE.search(t), _REQUEST_MEDIUM_RE.search(t)
    from training.training_notes import _FORM_RE  # the form_technique words — one list, read at call time (no cycle)

    topic = _FORM_RE.search(t) or _REQUEST_HOW_TO_RE.search(t)
    if ask and medium and topic:
        return {"subtype": "form_guidance", "matched": [ask.group(0), medium.group(0), topic.group(0)]}
    fc = form_check_ask(t)
    if fc:  # #6474 safety-9: "check my form" — a form request with no medium; before the question rule
        return {"subtype": "form_guidance", "matched": [fc]}
    q = _QUESTION_RE.search(t)
    if q:
        return {"subtype": "question", "matched": [q.group(0).strip()]}
    topic = topic or _FORM_CONCERN_TOPIC_RE.search(t)
    concern = _FORM_CONCERN_RE.search(t)
    if topic and concern:
        return {"subtype": "form_guidance", "matched": [concern.group(0), topic.group(0)]}
    return None
