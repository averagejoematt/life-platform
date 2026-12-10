"""training_notes_pain.py — the severity read of a pain-net note: `pain` / `discomfort` / `form_or_equipment` (#5800).

The note layer's pain NET (`training_notes.pain_lexicon_hit`, plus any `pain_discomfort` signal from the model tail) is
over-inclusive by design, and it is kept that way: a note it catches is never dropped. What changes here is what the net
is allowed to MOVE. Before #5800 every net hit was a `pain_flag`, and every flagged site tripped `pain_flag_named_site`
and argued for a deload — so a discomfort note, or one the model read as pain when it was about form or a machine's
set-up, could pull his program back. The tripwire's own signal is "a pain flag >= 3/10"; nothing read a severity.

THE RULE (deterministic; the model tail can put a note IN the net, never decide its class):
  pain               an explicit, un-negated pain word (the net's own `_PAIN_WORDS`, matched as whole words) or injury /
                     nerve phrase (`_PAIN_PHRASE_RE`: a pulled muscle, shin splints, numbness, tingling — #6562), OR a
                     stated n/10 at or above `SEVERITY_THRESHOLD` (the tripwire's 3/10) beside a region or sensation word.
                     NEGATED (#6562, owner ruling 2026-12-10): a negator before the word in its clause ("no knee pain"),
                     "-free" after it, and — conservatively — an EXPLICIT resolution or a stated 0/10 straight after it
                     ("knee pain gone / resolved / went away", "knee pain 0/10", "0/10 knee pain"). An improvement is not
                     a resolution: "pain is better", "pain gone down", "mostly gone", "pain 2/10" stay pain; so does a
                     resolution with a return cue ("gone until the last set", "came back", "flared") or a 0/10 beside any
                     higher stated score. A note naming a resolved site AND a new pain is pain (the new word is live).
  discomfort         in the net with no pain: a joint/region word with an un-negated ache word, an un-negated burn/sore/
                     tight word, or a model-tail `pain_discomfort` read with nothing more specific in the words.
  form_or_equipment  in the net with no pain and no sensation, and the note carries a form/technique or equipment/
                     set-up cue — the model read a form or set-up note as pain. ALSO (#6467) a note whose hurt the note itself
                     puts on the KIT — a contact cue ("digging into", "rubbing", "slipping", "from the <kit>") beside a kit word
                     (pad, plate, strap, socks, grip, ...), no joint or region named and no injury word ("sharp", "popped")
                     (`equipment_caused`): a plate digging into a shin is a set-up note, not a joint flag. A joint named, or
                     an injury word, keeps it `pain` (the conservative side). The minimum of #5800's set-up class.
  None               not in the net, or in it only through a negated pain word or a substring false hit ("stable").

Only `pain` is a `pain_flag`; only a `pain_flag` reaches `pain_flag_named_site`, `deload_word`'s `pain_note_sites`,
the steps ramp and the run gate. `discomfort` and `form_or_equipment` are listed and acted on nowhere.

THE ONE AUTHORITY (#6467, owner ruling 2026-12-07). Every reader of a note's pain class calls this module: the note layer's
extractor and MCP timeline, the live engine's fresh read (`fresh_pain`), the engine's `live_rules.note_class`, the overlay
tagger (`exercise_library.note_signal_tags`), the run gate and the may-tracker. The authoritative read is the STORED record's
own words and signals, classed here on every read (`record_pain_class`) — never a second lexicon, never the stored
`pain_flag` alone (before 1.3.0 that is the whole net), and an owner correction wins. Readers that act on the result enter
through `safe_flag`, which never raises and adds the REVIEW read below: a note the rule cannot settle is not a pain flag and
is not clear either — it is held.

Split from `training_notes.py` for the #1665 module-size ceiling. Pure: no I/O, no model. The lexicons stay in
`training_notes` (the library overlay, #5769, imports them from there), read lazily here to avoid an import cycle.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any, Iterable

PAIN = "pain"
DISCOMFORT = "discomfort"
FORM_OR_EQUIPMENT = "form_or_equipment"
PAIN_CLASSES = (PAIN, DISCOMFORT, FORM_OR_EQUIPMENT)
# A `pain_discomfort` signal carries one of these two (the issue's acceptance); a form/equipment note's signal reads
# `discomfort` — it is the RECORD's `pain_class` that says form_or_equipment.
SEVERITIES = (PAIN, DISCOMFORT)
# owner_redlines `pain_flag_named_site`: "a pain flag ≥ 3/10 ..." — the test suite pins the two together.
SEVERITY_THRESHOLD = 3.0
# The summary `merge_signals` writes on the pain signal it synthesizes for a lexicon hit; any other summary on a
# `pain_discomfort` signal is the model tail's own read.
SYNTHESIZED_SUMMARY = "deterministic pain-lexicon hit"
SEVERITY_SUMMARY = "stated pain severity at or above the tripwire threshold"  # the one `classify_pain` synthesizes

_NEGATORS = (
    r"no|not|without|zero|never|nothing|none|isn't|isnt|wasn't|wasnt|didn't|didnt|don't|dont|doesn't|doesnt|"
    r"haven't|havent|hasn't|hasnt|free\s+of|absence\s+of"
)
_NEGATION_RE = re.compile(r"\b(?:" + _NEGATORS + r")\b")
_UNSURE_RE = re.compile(r"\b(?:not\s+sure|unsure|maybe|might\s+be|could\s+be)\b")  # "not sure if it's pain" stays pain
_FREE_AFTER_RE = re.compile(r"^\s*-?\s*free\b")  # "pain-free", "pain free"
_CLAUSE_SPLIT_RE = re.compile(r"[.;!?\n,]|\bbut\b|\bthough\b|\bhowever\b|\bexcept\b")
_NEGATION_WORDS = 4  # a negator governs the next few words of its own clause, no further
# #6562: an explicit resolution or a 0/10 straight after the word ("knee pain gone", "pain: 0/10"). The filler between is a
# closed list — "mostly", "almost", "basically" are NOT in it, so a partial resolution stays pain.
_SETTLED_FILLER = (
    r"(?:[:=\-–—]\s*)?(?:(?:is|was|has|had|have|been|now|all|fully|completely|totally|entirely|finally|since|already|at|today)\s+){0,3}"
)
_RESOLVED_AFTER_RE = re.compile(
    r"^\s*" + _SETTLED_FILLER + r"(?:gone|resolved|went\s+away|gone\s+away|disappeared|cleared(?:\s+up)?|vanished)\b"
    r"(?!\s+(?:down|up)\b)"
)
_ZERO = r"0(?:\.0)?\s*(?:/|out\s+of)\s*10\b"
_ZERO_AFTER_RE = re.compile(r"^\s*" + _SETTLED_FILLER + r"(?:down\s+to\s+)?" + _ZERO)
_ZERO_BEFORE_RE = re.compile(r"(?<![\d.])" + _ZERO + r"\s*(?:[a-z']+\s+){0,2}$")
# anywhere in the clause after the word: the resolution was only for a while ("gone until set 3", "0/10 then 4/10")
_RETURN_IN_CLAUSE_RE = re.compile(r"\b(?:until|till|til|then|except|unless|when|while|after|still|only)\b")
# anywhere in the NOTE: the pain came back ("pain gone. came back on the last set") — a clause split must not hide it
_RETURN_IN_NOTE_RE = re.compile(
    r"\b(?:came\s+back|comes\s+back|coming\s+back|is\s+back|was\s+back|back\s+again|return(?:s|ed|ing)?|again|"
    r"flar(?:e|es|ed|ing)(?:\s+up)?|worse)\b"
)
_ACHE = ("ache", "aches", "aching", "achy", "achey")
_REVIEW_RE = re.compile(r"\b(?:burn(?:s|ing|ed)?|sore(?:ness)?|tight(?:ness)?)\b")
_SEVERITY_RE = re.compile(r"(?<![\d.])(\d{1,2}(?:\.\d)?)\s*(?:/|out\s+of)\s*10\b")
# a stated n/10 that is an effort / readiness scale, not a pain score
_SCALE_NOT_PAIN_RE = re.compile(r"\b(?:rpe|rir|effort|intensity|difficulty|energy|sleep|mood|level|lvl|stress|motivation)\b[^\d]{0,12}$")
_CONTACT_KIT = (
    r"pads?|plates?|bar|barbell|handles?|straps?|belt|socks?|shoes?|seat|bench|knurl\w*|grip|footplate|roller|collar|"
    r"sleeves?|chains?|cushion|hooks?|harness|rope"
)
# the note puts the hurt ON THE KIT: the kit pressed, rubbed or slipped, or the hurt came "from the <kit>"
_CONTACT_RE = re.compile(
    r"\b(?:dig(?:s|ging|ged)?(?:\s+in(?:to)?)?|rubb(?:ing|ed|s)|chaf\w*|blister\w*|press(?:es|ed|ing)?\s+into|slipp\w*|slid(?:ing|es)?)\b"
    r"|\b(?:from|because\s+of|due\s+to|caused\s+by)\s+(?:the\s+|my\s+|a\s+|that\s+)?(?:" + _CONTACT_KIT + r")\b"
)
_KIT_RE = re.compile(r"\b(?:" + _CONTACT_KIT + r")\b")
_INJURY_RE = re.compile(r"\b(?:sharp|shooting|stab\w*|popped|tweak\w*|strain\w*|spasm\w*|imping\w*|twinge\w*|pinched\s+nerve)\b")
# the joint rule's own sites (`live_safety.SITE_WORDS`, restated as one pattern: this module stays import-light) — a note naming
# one is never put on the kit
_SITE_RE = re.compile(
    r"\b(?:knees?|patell\w*|kneecap|menisc\w*|hips?|groin|back|lumbar|spine|sciatic\w*|shoulders?|rotator|cuff|elbows?|wrists?)\b"
)
_SETUP_KW = re.compile(
    r"\b(?:seat|pad|handle|handles|set\s?up|adjust(?:ed|ing)?|stance|grip|position|angle|cue|brace|bracing|foot\s+placement|"
    r"hand\s+placement|setting|pin|height|saddle|shoes?)\b"
)


@lru_cache(maxsize=1)
def _lexicon() -> dict[str, Any]:
    from training import training_notes as tn  # noqa: PLC0415 — lazy: training_notes re-exports this module

    alt = "|".join(re.escape(w) for w in sorted(set(tn._PAIN_WORDS), key=len, reverse=True))
    return {
        "pain_re": re.compile(r"\b(?:" + alt + r")(?:s|d|ed|es|ing|y|ly|ful|ment)?\b"),
        "phrase_re": tn._PAIN_PHRASE_RE,  # #6562: a pulled muscle, shin splints, numbness, tingling
        "regions": [re.compile(r"\b" + re.escape(r) + r"s?\b") for r in tn._JOINT_REGIONS],
        "ache_re": re.compile(r"\b(?:" + "|".join(_ACHE) + r")\b"),
        "strip": tn._strip_grip_modality,
        "net": tn.pain_lexicon_hit,
        "form_re": tn._FORM_RE,
        "equipment": list(tn._EQUIPMENT_KW),
    }


def _norm(text: str) -> str:
    return " ".join((text or "").lower().replace("’", "'").split())


def _negated(t: str, start: int, end: int) -> bool:
    """Is the word at t[start:end] negated within its own clause ("no knee pain", "pain-free", "didn't hurt")?"""
    if _FREE_AFTER_RE.match(t[end:]):
        return True
    clause = _CLAUSE_SPLIT_RE.split(t[:start])[-1]
    window = " ".join(clause.split()[-_NEGATION_WORDS:])
    if _NEGATION_RE.search(window) and not _UNSURE_RE.search(clause):
        return True
    return _settled(t, start, end, clause)


def _settled(t: str, start: int, end: int, before: str) -> bool:
    """#6562: is the word at t[start:end] explicitly resolved or rated 0/10 ("knee pain gone", "knee pain 0/10")? Conservative:
    only the closed resolution list or a 0/10, nothing after it in the clause saying it was only for a while, nothing in the note
    saying it came back, and no other stated score above zero (`stated_severity` reads the note's highest)."""
    after = t[end:]
    rest = _CLAUSE_SPLIT_RE.split(after)[0]
    if _UNSURE_RE.search(before + rest):
        return False
    resolved = _RESOLVED_AFTER_RE.match(after)
    zero_after = _ZERO_AFTER_RE.match(after)
    if not (resolved or zero_after or _ZERO_BEFORE_RE.search(before)):
        return False
    if not resolved and (stated_severity(t) or 0) > 0:
        return False  # "knee 0/10 warm-up, 4/10 top set": a higher score in the note keeps it pain
    matched = resolved or zero_after
    tail = rest[matched.end() :] if matched else rest
    return not _RETURN_IN_CLAUSE_RE.search(tail) and not _RETURN_IN_NOTE_RE.search(t)


def _live(pattern: re.Pattern, t: str) -> list[str]:
    return [m.group(0) for m in pattern.finditer(t) if not _negated(t, m.start(), m.end())]


_SHARP_RE = re.compile(r"\bsharp(?:ly|er|est|ness)?\b")


def mentions_sharp(note: str | None) -> bool:
    """Does the note say 'sharp' as a WORD (#6562)? A substring test read "sharpie" / "sharpened" as a sharp pain; the joint
    rule's mild line, the flag's reach and the low-discomfort set call this. Not negation-aware, on purpose: "not sharp" is
    still read as sharp — the conservative side of every caller (it widens a flag, never narrows one)."""
    return bool(_SHARP_RE.search(_norm(str(note or ""))))


def stated_severity(note_text: str) -> float | None:
    """The highest stated n/10 that reads as a pain score (an RPE / effort / energy scale excluded), or None."""
    t = _norm(note_text)
    scores = [float(m.group(1)) for m in _SEVERITY_RE.finditer(t) if not _SCALE_NOT_PAIN_RE.search(t[: m.start()])]
    scores = [s for s in scores if s <= 10]
    return max(scores) if scores else None


def pain_class(note_text: str, model_flag: bool = False) -> str | None:
    """`pain` | `discomfort` | `form_or_equipment` | None for one note (the module docstring is the rule).

    `model_flag` is True when the model tail put a `pain_discomfort` signal on the note — it puts the note in the net
    (so it is listed), and never makes it `pain` by itself.
    """
    lx = _lexicon()
    t = lx["strip"](_norm(note_text))
    if not t.strip():
        return None
    regions = any(r.search(t) for r in lx["regions"])
    live_ache = bool(_live(lx["ache_re"], t))
    sev = stated_severity(t)
    if (
        _live(lx["pain_re"], t)
        or _live(lx["phrase_re"], t)
        or (sev is not None and sev >= SEVERITY_THRESHOLD and (regions or live_ache or _REVIEW_RE.search(t)))
    ):
        return FORM_OR_EQUIPMENT if equipment_caused(note_text) else PAIN
    if not (lx["net"](note_text) or model_flag):
        return None
    if (regions and live_ache) or _live(_REVIEW_RE, t):
        return DISCOMFORT  # he named a sensation: "saddle sore" is discomfort even with a set-up word beside it
    if lx["form_re"].search(t) or any(k in t for k in lx["equipment"]) or _SETUP_KW.search(t):
        return FORM_OR_EQUIPMENT
    if model_flag or live_ache:
        return DISCOMFORT
    return None


def equipment_caused(note_text: str) -> bool:
    """The note puts its hurt on the kit (module doc, `form_or_equipment`): a contact cue and a kit word, no joint or region
    named, no injury word. Deterministic; a heuristic (#6467), conservative by construction — any joint word keeps `pain`."""
    lx = _lexicon()
    t = lx["strip"](_norm(note_text))
    if not (_CONTACT_RE.search(t) and _KIT_RE.search(t)) or _INJURY_RE.search(t) or lx["phrase_re"].search(t):
        return False
    return not any(r.search(t) for r in lx["regions"]) and not _SITE_RE.search(t)


def severity_of(cls: str | None) -> str:
    """The `severity` a `pain_discomfort` signal carries for a note of class `cls`."""
    return PAIN if cls == PAIN else DISCOMFORT


def model_flagged(signals: Iterable[dict] | None) -> bool:
    """A `pain_discomfort` signal the model tail wrote (not the one `merge_signals` synthesizes for a lexicon hit)."""
    return any(
        s.get("class") == "pain_discomfort" and s.get("summary") not in (SYNTHESIZED_SUMMARY, SEVERITY_SUMMARY) for s in signals or []
    )


def stamp_severity(signals: list[dict], cls: str | None) -> list[dict]:
    """Every `pain_discomfort` signal gets `severity` (`pain` | `discomfort`). Returns new dicts; the input is untouched."""
    return [{**s, "severity": severity_of(cls)} if s.get("class") == "pain_discomfort" else s for s in signals or []]


def classify_pain(signals: list[dict], pain_net: bool, raw: str, model_signals: list[dict] | None) -> tuple[list[dict], bool, str | None]:
    """The extractor's #5800 step over `merge_signals`' output: `(signals with severity, pain_net, pain_class)`.

    A `pain` note always carries a `pain_discomfort` signal and is always in the net — a stated "knee 5/10" with no
    lexicon word is pain by the tripwire's own threshold, so the record must say so where every reader looks."""
    cls = pain_class(raw, model_flag=model_flagged(model_signals))
    out = list(signals or [])
    if cls == PAIN and not any(s.get("class") == "pain_discomfort" for s in out):
        out.append({"class": "pain_discomfort", "summary": SEVERITY_SUMMARY, "confidence": 0.8})
    return stamp_severity(out, cls), bool(pain_net or cls == PAIN), cls


def record_flag(record: dict, correction: dict | None, signals: list | None) -> tuple[str | None, bool]:
    """`(pain_class, pain_flag)` for one stored head and its owner correction (#5800; one rule for every reader since #6467 —
    the MCP timeline and the live engine's fresh read call this). The class is read from the note's own words and signals
    (`record_pain_class`), so a record written before #5800 is classed with no rewrite; a correction that states `pain_flag`
    is his word and wins."""
    cls = record_pain_class({**record, "signals": signals if signals is not None else record.get("signals")})
    if correction and "pain_flag" in correction:
        flag = bool(correction.get("pain_flag"))
        return (correction.get("pain_class") or (PAIN if flag else (None if cls == PAIN else cls))), flag
    return cls, cls == PAIN


# ── the review read: a note the rule cannot settle is never read as "not pain" (#6467 / #5800, owner ruling 2026-12-07) ──────
CLASSIFIER_ERROR = "classifier_error"
STORED_PAIN_DIFFERS = "stored_pain_reread_differs"
MODEL_READS_PAIN = "model_reads_pain"
SCORE_WITHOUT_SITE = "score_without_site"
NO_TEXT = "no_text"
REVIEW_REASONS: dict[str, str] = {
    CLASSIFIER_ERROR: "the classifier raised on this note, so it has no class",
    STORED_PAIN_DIFFERS: "the record was stored as pain and today's read of its words is not pain",
    MODEL_READS_PAIN: "the model tail's own summary says pain and the deterministic rule finds no pain word in the note",
    SCORE_WITHOUT_SITE: "a stated n/10 at or above the tripwire's line with no site or sensation word, on a note the model flagged",
    NO_TEXT: "the record is in the pain net and carries no note text to read",
}
"""Why a note that is NOT `pain` still cannot be read as clear. A review note is never a `pain_flag`: it does not trip
`pain_flag_named_site` and argues no deload. It is never unrestricted either — the reader holds the lift (load held, no step
up) and says so, until his correction on the note (`pain_flag` true or false) or a dismissal settles it, or it leaves the window.
Soreness, burn, tightness and a form / technique / set-up note with none of these marks are NOT review notes: they move nothing."""


def review_reason(record: dict, correction: dict | None = None, signals: list | None = None) -> str | None:
    """The `REVIEW_REASONS` key when this stored note is not `pain` and its class is still unsettled, else None. Pure; raises
    only where `record_pain_class` would (`safe_flag` is the reader's never-raising entry)."""
    if correction and "pain_flag" in correction:
        return None  # his word settles it, either way
    sig = signals if signals is not None else record.get("signals")
    if record_pain_class({**record, "signals": sig}) == PAIN:
        return None
    raw = str(record.get("note_raw") or "")
    if not raw.strip():
        in_net = bool(record.get("pain_net")) or any(s.get("class") == "pain_discomfort" for s in sig or [])
        return NO_TEXT if in_net and record.get("pain_class") not in (DISCOMFORT, FORM_OR_EQUIPMENT) else None
    if equipment_caused(raw):
        return None  # #6467's kit rule: the note itself puts the hurt on the kit — a set-up note by its own words
    if record.get("pain_class") == PAIN:
        return STORED_PAIN_DIFFERS
    model = [
        s for s in sig or [] if s.get("class") == "pain_discomfort" and s.get("summary") not in (SYNTHESIZED_SUMMARY, SEVERITY_SUMMARY)
    ]
    if not model:
        return None
    pain_re = _lexicon()["pain_re"]
    if any(_live(pain_re, _norm(str(s.get("summary") or ""))) for s in model):
        return MODEL_READS_PAIN
    sev = stated_severity(raw)
    return SCORE_WITHOUT_SITE if sev is not None and sev >= SEVERITY_THRESHOLD else None


def safe_flag(record: dict, correction: dict | None, signals: list | None) -> tuple[str | None, bool, str | None]:
    """`(pain_class, pain_flag, review reason)` for one stored head — `record_flag` plus `review_reason`, and it NEVER raises:
    a record the classifier cannot read comes back `(None, False, CLASSIFIER_ERROR)`, which every reader holds on. This is the
    one entry the live engine's fresh read and the MCP timeline call, so a malformed record can never read as clear."""
    try:
        cls, flag = record_flag(record, correction, signals)
        return cls, flag, (None if flag else review_reason(record, correction, signals))
    except Exception:  # noqa: BLE001 — an unclassable note is held for review, never read as "no pain"
        return None, False, CLASSIFIER_ERROR


def record_pain_class(record: dict) -> str | None:
    """The class of one STORED note record, read from its own words and signals — so a record written before #5800
    (whose `pain_flag` is the whole net) is classed without a rewrite. A record with no note text keeps its stored
    verdict: `pain` when it was flagged, since nothing here can read it down."""
    raw = record.get("note_raw")
    if not str(raw or "").strip():
        return PAIN if record.get("pain_flag") else None
    return pain_class(str(raw), model_flag=model_flagged(record.get("signals")))


def census(records: Iterable[dict]) -> dict[str, int]:
    """Counts only — never note text — of the stored records the OLD flag set, by the new class (the #5800 replay)."""
    out = {"flagged_before": 0, PAIN: 0, DISCOMFORT: 0, FORM_OR_EQUIPMENT: 0, "none": 0}
    for r in records or []:
        if not (r.get("pain_net") if "pain_net" in r else r.get("pain_flag")):
            continue
        out["flagged_before"] += 1
        out[record_pain_class(r) or "none"] += 1
    return out
