"""weekly_assessment.py — the ONE integrated weekly assessment (#6395, owner decision 2026-11-29). OWNER-PRIVATE.

Sent only while the owner's switch row reads "live" (`emails.weekly_assessment_mail.switch_mode`).

THE DECISION. One integrated, cross-domain weekly assessment written by one model call (provisional
model: Opus 4.6) over the shared week-scope evidence package, with the rule-based weekly as fallback
and guard. It is strategic reflection — is the overall approach working, what holds across domains,
where sources conflict, what is worth reconsidering — not a recap and not a set of domain
commentaries. There are no coach sections, no coach names and no per-domain structure anywhere here.

WHO IS AUTHORITATIVE. The evidence package is, for every calculation and factual claim. The model
interprets, prioritises and synthesises; it is told to compute nothing, and a number it writes that is
not a number of an item it cites for that same statement is refused.

THE ORDER
  1. `fallback_lines(package)` — the rule-based weekly, ALWAYS computed, from the same package;
  2. the gates that send it without a model call: the budget guard pauses AI, the package is too thin
     (`thin_reason`), or there is not enough time left in the invocation;
  3. ONE call (`ROUTE`), which returns the assessment as statements, each carrying the item ids it
     cites, its type (fact / interpretation / question) and any direction it asserts — so the claims
     list IS the prose, statement for statement, and nothing in the prose is outside it;
  4. `check(...)` — deterministic, fail-closed (the codes are listed on `check`);
  5. on a failure, ONE retry with the reasons fed back (`MAX_CALLS` = 2 a week); if that fails too,
     the rule-based weekly is what is sent, labelled as such. Never a silent skip.

NO SECOND MODEL. Nothing here judges the output with a model (owner ruling). What the checks cannot
see is stated on `check`.

LENGTH. `SOFT_WORDS` is a guideline in the prompt and a recorded number afterwards. Nothing is ever
truncated or withheld for length.

NOT EXTRACTED. No prediction, ask or commitment is read out of the text; nothing here writes a row.
`run` returns a plain dict; the sender (`emails.weekly_assessment_mail`) owns the mail and the one
row written after a real send.
"""

from __future__ import annotations

import concurrent.futures
import re
import time
from typing import Any, Callable, Mapping, Optional, Sequence

from intelligence import evidence_claim_check, evidence_render
from intelligence.evidence_package import HISTORY_ID, SCOPE_WEEK, STANDING_PREFIXES, EvidenceState, content_hash, items_of

SCHEMA = "weekly_assessment/2"
ROUTE = "weekly_assessment"
MAX_CALLS = 2
MAX_TOKENS = 3000
SOFT_WORDS = 300  # the upper end of the prompt's 150-300 guideline; recorded against, never enforced
MAX_FOCUS = 2
MIN_ASSESSED_DOMAINS = 3
#: Seconds one call may need. Measured 2026-11-29 on six real calls: 19.3–22.8 s for a first call, 7.2–10.7 s for a
#: retry; this is twice the slowest. A call is not started with less than this (plus the reserve) left.
CALL_SECONDS = 45.0
#: Seconds kept back after the model work for the mail, the send and the row.
RESERVE_SECONDS = 15.0

MODE_MODEL, MODE_RULES = "model", "rule_based"
#: The model was asked and declared no focus: the rule-based weekly goes out alone. Not a failure and not a fallback
#: (owner ruling 2026-11-29: "do not require an AI commentary to exist every week").
MODE_NO_FOCUS = "rule_based_no_focus"
#: The version of the prompt (SYSTEM and the shape of the user message). Stored with every generated row.
PROMPT_VERSION = "weekly_prompt/4"  # /4: the two interpretive limits (owner, 2026-11-29); the goal facts are rendered
NOTHING_TO_RECONSIDER = "nothing to reconsider this week"
TYPES = ("fact", "interpretation", "question")
CONCLUSIONS = ("working", "reconsider", "cannot_conclude")
LEVELS = ("high", "medium", "low")

_INSUFF = EvidenceState.INSUFFICIENT_EVIDENCE.value
_EXCL = EvidenceState.EXCLUDED_FROM_INTERPRETATION.value
_NO = EvidenceState.NO_MEANINGFUL_CHANGE.value
_SIG = EvidenceState.SIGNIFICANT_CHANGE.value
_EVENT = EvidenceState.MATERIAL_CONTEXTUAL_EVENT.value

#: Every reason `check` can refuse an assessment for. `tests/test_weekly_assessment_6395.py` holds a failing example of each.
CODES: tuple[str, ...] = (
    "unreadable",
    "structure",
    "uncited_statement",
    "unknown_id",
    "number_not_in_package",
    "cites_excluded",
    "cites_insufficient",
    "cites_weak",
    "limit_not_stated",
    "hedge_not_stated",
    "direction_mismatch",
    "direction_unsupported",
    "direction_missing",
    "direction_reversed_in_text",
    "comparison_mismatch",
    "comparison_unsupported",
    "causal_language",
    "reassurance_not_supported",
    "unassessed_domain_not_stated",
    "confidence_too_high",
    "baseline_forming_not_stated",
    "confidence_missing",
    "reconsider_missing",
    "event_not_acknowledged",
    "event_reassurance",
    "history_not_to_be_restated",
    "regain_statistic",
    "band_figure",
    "persona",
    "medical_claim",
)

#: Why the rule-based version was sent, in the words the mail prints.
FALLBACK_REASONS: dict[str, str] = {
    "paused": "AI is paused by the budget guard this week",
    "thin": "the week's evidence was too thin for an assessment",
    "no_time": "there was not enough time left in the run to ask the model",
    "model_unavailable": "the model could not be reached",
    "checks_failed": "the model's assessment did not pass the fixed checks, twice",
}

# ── fixed lexicons (small, stated, deterministic) ────────────────────────────────────────────────
_CAUSAL = re.compile(
    r"\b(caus(?:e|es|ed|ing)|because of|due to|driv(?:es|en|ing)|drove|leads? to|led to|results? in|resulted in|"
    r"as a result of|produc(?:es|ed|ing)|thanks to|responsible for|trigger(?:s|ed)?)\b",
    re.I,
)
_NEGATOR = re.compile(r"\b(not|no|never|cannot|can't|without|nor|neither|doesn't|does not|don't|isn't)\b[^.;]{0,40}$", re.I)
_REGAIN = re.compile(r"\b(regain\w*|13 of 13)\b", re.I)
#: Looser words for the same thing, refused only in a statement that cites the history item (a first real run refused
#: "lifting volume rebounded" under the wider pattern, and sent a sound assessment to the rule-based version).
_REGAIN_NEAR_HISTORY = re.compile(
    r"\b(rebound\w*|gain(?:ed|ing)? (?:it |the weight )?back|yo-?yo\w*|put (?:it |the weight )?back on|came back|what followed)\b", re.I
)
_BAND_FIGURE = re.compile(r"\bband\b\s*(?:of|is|was|at|from|:|=|\()?\s*[-−]?\d", re.I)
_PERSONA = re.compile(r"\b(coach(?:es|ing)?|the board|panel)\b", re.I)
_REASSURE = re.compile(r"\b(reassur\w+|nothing to worry|no cause for concern|not a concern|harmless|benign|safe|healthy|fine)\b", re.I)
_TREATMENT = re.compile(
    r"\b(dos(?:e|es|age)|mg|prescri\w+|doctor|physician|should|stop|start taking|increase|reduce|switch|side effects?)\b", re.I
)
_LIMIT = re.compile(
    r"\b(cannot|can't|can not|could not|exclud\w*|unavailable|impossible|no comparison|not yet|too early|unassess\w*|unreadable|not possible|no way to|without|not enough|too few|insufficient|not interpret\w*|not comparable|no conclusion|not assessed|"
    r"unknown|not known|does not support|do not support|unable|missing|incomplete|not judged|not be (?:read|compared|interpreted))\b",
    re.I,
)
_HEDGE = re.compile(
    r"\b(weak\w*|did not survive|does not survive|uncorrected|not established|not reliable|unreliable|tentative|may|might|not a finding)\b",
    re.I,
)
_NOTHING_MATERIAL = re.compile(r"\b(nothing (?:material|meaningful|notable|of note)|no (?:material|meaningful) change)\b", re.I)
_UP = re.compile(r"\b(rose|risen|rising|rise|up|increas\w+|climb\w+|jump\w+|higher|more|larger|greater|gain\w*)\b", re.I)
_DOWN = re.compile(r"\b(fell|fallen|falling|fall|down|decreas\w+|declin\w+|drop\w+|lower|less|smaller|fewer|los[st]\w*)\b", re.I)
#: A statement that only recalls what an earlier weekly said (and states no number) has no item to cite.
_CONTINUITY = re.compile(r"\b(last week's|last weekly|previous weekly|earlier weekly|the week-\d+ (?:weekly|assessment))\b", re.I)
_ROSE = re.compile(r"\b(rose|risen|rising|increased|climbed|jumped|went up)\b", re.I)
_FELL = re.compile(r"\b(fell|fallen|falling|decreased|declined|dropped|went down)\b", re.I)
_NUMBER = re.compile(r"(?<![\w.])[-+−]?\d[\d,]*(?:\.\d+)?")
_NOT_A_NUMBER = re.compile(r"\b1\s?RM\b|\b\d+(?:st|nd|rd|th)\b", re.I)
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’%.,-]*")
_UP_WORDS = frozenset({"positive", "+", "up", "higher", "increases", "with"})
_DOWN_WORDS = frozenset({"negative", "-", "down", "lower", "decreases", "against"})

#: Numbers a statement may use without citing an item for them: the days of a week, the stated windows and interval.
FRAME_NUMBERS = (7.0, 14.0, 28.0, 56.0, 95.0)

#: How a judged domain is named in prose (for the mail's not-assessed line and the fallback).
DOMAIN_WORDS: dict[str, str] = {
    "D.sleep": "sleep",
    "D.recovery": "recovery",
    "D.hrv": "HRV",
    "D.rhr": "resting heart rate",
    "D.weight": "weight",
    "D.steps": "steps",
    "D.nutrition": "food intake",
    "D.training": "lifting",
    "D.habits": "habits",
}

SYSTEM = """You write the interpretive part of one private weekly note for one person, from a deterministic evidence package about his own health data. Directly above your text he has ALREADY been shown the rule-based weekly, given to you below under ALREADY SHOWN: his progress, what crossed a fixed threshold, where sources disagree and what could not be assessed. He also has an app for each source. Repeating any of that is worth nothing to him. An accurate summary of what he already knows is a failure.

Your job is the judgement fixed rules cannot make. Work in this order.

STEP 1, DECIDE. Looking across all domains together, what are the ONE or TWO things that matter this week for whether his approach is working, whether it is sustainable, or whether something should change? Put the decision in "focus": zero, one or two short labels. If the rule-based weekly already says everything worth saying this week, return "focus": [] and "paragraphs": []: it is then sent alone, and that is a good outcome, not a failure. Do not write a reading for the sake of having one.
STEP 2, for each focus and nothing else: the evidence it rests on; the most plausible alternative explanation; what would have to be true for your reading to be wrong, or what would change it next week.
STEP 3, STOP. No tour of the domains. No statement about a domain that is not part of a focus. No restating of a number the rule-based weekly already shows unless your point needs it. No closing summary: the "reconsider" line is the close.

Binding rules:
1. The package is authoritative. Interpret, prioritise and connect; never calculate. Every number you write must be a number of an item you cite for that same statement, as the package writes it (decimals may be dropped). Use few numbers.
2. MEASUREMENT BEFORE BEHAVIOUR. Before you explain a change by what he did, rule out how it was measured: a source in its first weeks or a device newly worn (the watch-day counts and the usable-day counts show this), food days that are missing or partial, a heart-rate regime window or a baseline still forming, a block built on one or two days. If an artefact could explain it, say that first and say what would tell the two apart. Complete food exports do not establish complete dietary logging: a day counted complete says the export arrived whole, not that everything eaten was logged.
3. CALIBRATED VERBS. Write only what the package shows. One value is not a trend; two blocks are not a trajectory; "accelerating", "widening", "falling", "the highest", "the most", "consistently" each need the package to show exactly that across the blocks you cite. Do not build a story (a deficit that is "widening", a body that is "under strain") that no item states. Prefer "is", "was", "may", "cannot be told from this" to anything stronger than the evidence.
4. A relationship (an R. item) is an association over his own days: never write that one thing caused, drove, led to or produced another. An association between higher calories and next-morning weight does not establish whether higher intake was beneficial or counterproductive. A relationship whose status is weak_uncorrected is not a finding. If the package holds a stored correlation and a pre-registered test of the same question that disagree, say both or use neither.
5. Insufficient evidence is not a positive conclusion, and an inability to assess is never reassurance. A domain listed under NOT ASSESSED, and any item whose line is marked insufficient, excluded_from_interpretation or weak_uncorrected, may be mentioned only to say that it could not be assessed (set "limit", and use the words "cannot" or "could not"); never quote its number and never use it as evidence. Where a heart-rate baseline is forming, say that no comparison can be made yet. Missing data is never evidence of what he did.
6. A recorded event (a C.event item) is a fact of the record. Every one in the package must be cited once, with what it means for what can and cannot be compared; no medical conclusion and no reassurance.
7. The history item, when citable, is descriptive and predicts nothing. Use it only if it sharpens a question about sustainability, in one statement. Never mention what followed earlier episodes.
8. The calorie target may be stated where it bears on your point, together with how complete the intake it is compared with is (the CALORIE TARGET line gives its source and its limits). Never state the plan band's figures. If you need a relationship between two of his numbers (a share, a difference, a ratio), use one the package states; if the package does not state it, say in words that it matters and leave the figure out.
9. No diagnosis, no treatment or medication advice, no symptom warnings, no encouragement, no praise, no personas. Fixed checks refuse, wherever they appear: the words medication, dose, diagnosis, deficiency, disorder, syndrome, hormone, inflammation, cardiac, "lean mass", "lean tissue", "muscle loss" (write "fat-free mass", as the package does); any named disease or lab test; and "risk", "threshold" or "cut-off" in a sentence that also puts a number after below, under, above or over. Report what was measured and what it means for his choices; do not explain the body. The one exception: a recorded medication event may be named as "the recorded medication change".
10. Continuity: what the previous weekly concluded is listed. Say in one clause whether it still stands, has changed, or is closed; do not rediscover it and do not repeat its reconsider line unless it is still the most important thing.
11. Length follows content: usually 150 to 300 words, never padded. Plain second-person prose in one to three paragraphs. No headings, bullets or sign-off.

Return ONLY a JSON object, no preamble:
{{"focus": ["<short label>", ...],
 "paragraphs": [[{{"text": "...", "type": "interpretation", "cites": ["T.weight_rate"]}}, ...], ...],
 "conclusion": "working" | "reconsider" | "cannot_conclude",
 "nothing_material": false,
 "reconsider": "<one line: the one thing worth reconsidering and what would make that wrong>" | "{nothing}",
 "confidence": {{"level": "high" | "medium" | "low", "reason": "<one clause naming what limits it>"}}}}

Each paragraph is a list of statements; a statement is one or two sentences making ONE claim. The statements, read in order, ARE the assessment: nothing else of yours is shown to him. Each statement has:
- "text": the prose.
- "type": "fact" (restates the package), "interpretation" (your reading of it) or "question" (asks, asserts nothing).
- "cites": the ids of the items the statement rests on. A fact or an interpretation needs at least one.
- "direction": only when the statement cites a relationship that has a direction: {{"R.x": "positive" | "negative"}} (positive means the two move together).
- "comparison": only when the statement says a domain moved against its own earlier weeks: {{"D.x": "up" | "down" | "flat"}}, as the item's diff shows.
- "hedged": true when the statement says a cited relationship is weak or not established.
- "limit": true when the statement says a cited item could NOT be assessed, compared or interpreted. The words must say so.
"nothing_material" is true only if the assessment says nothing material changed this week."""


def words(text: Any) -> int:
    """Words in `text`: tokens that start with a letter or a digit."""
    return len(_WORD.findall(str(text or "")))


def model() -> str:
    from ai.model_routing import model_for  # noqa: PLC0415 — keeps the pure half importable without the AI stack

    return model_for("weekly_assessment")  # ROUTE, as the literal the route census reads


def system_prompt() -> str:
    return SYSTEM.format(nothing=NOTHING_TO_RECONSIDER)


# ── memory: what the previous weekly said ────────────────────────────────────────────────────────
def standing_ids(package: Mapping[str, Any], memory: Sequence[Mapping[str, Any]]) -> set[str]:
    """Topics of this package that an earlier SENT weekly already raised at the same level.

    The package's own `new` flag restates a standing topic after seven days, which at a weekly cadence
    is every week; the weekly therefore reads the memory itself: same id, same level = still open."""
    said = {str(m.get("id")): str(m.get("level", "")) for m in memory or ()}
    return {
        t["id"]
        for t in package.get("topics") or ()
        if t["id"].startswith(STANDING_PREFIXES) and said.get(t["id"]) == str(t.get("level", ""))
    }


def history_said(memory: Sequence[Mapping[str, Any]]) -> bool:
    """Whether an earlier SENT weekly has already stated the loss-episode history."""
    return any(str(m.get("id")) == HISTORY_ID for m in memory or ())


def target_line(package: Mapping[str, Any]) -> str:
    """The calorie target with its provenance, the period it is in force over, and the completeness of what it is
    compared with (owner rulings 2026-11-29: the model sees the figure where it is relevant and reliable, with where it
    comes from; the date a target was decided is not its effective date, and adherence is read over the effective
    period). The figures are the package's `G.calorie_target` / `G.intake_vs_target` items, computed once there; this
    line only points at them. A package without the goals section falls back to `C.goal` and says the date is not carried."""
    goals = package.get("goals") or {}
    g = goals.get("G.calorie_target") or {}
    goal = (package.get("context") or {}).get("C.goal") or {}
    intake = (package.get("streaks") or {}).get("S.intake_14d") or {}
    week = (package.get("domains") or {}).get("D.nutrition") or {}
    target = g.get("kcal_target") or goal.get("kcal_target")
    if not target:
        return "CALORIE TARGET: none is on record at this as-of instant."
    cite = "G.calorie_target" if g.get("kcal_target") else "C.goal"
    since = g.get("effective_from") or g.get("applies_from")
    through = g.get("effective_through") or g.get("applies_through")
    decided = g.get("decided_on")
    if since:
        period = (
            f"It is in force from {since}"
            + (f" through {through}" if through else "")
            + (f" (decided on {decided})" if decided and decided != since else "")
        )
        period += ". Read intake against it over that period only" + (
            f" (this week: {g['effective_period_in_week']}). " if g.get("effective_period_in_week") else ". "
        )
    else:
        stepped = sorted(
            str(item.get("date"))
            for cid, item in (package.get("context") or {}).items()
            if cid.startswith("C.event.") and item.get("kind") == "nutrition_strategy_change"
        )
        period = (
            f"It was stepped on {', '.join(stepped)} (a recorded event above). "
            if stepped
            else "The date it took effect is not carried in this package. "
        )
    days = week.get("food_days") or {}
    vs = goals.get("G.intake_vs_target")
    return (
        f"CALORIE TARGET (cite {cite}): {target:g} kcal a day. Source: the stored titration record, as in force at the as-of instant. "
        + period
        + (f"Intake against it is G.intake_vs_target ({vs.get('state') or vs.get('confidence')}); do not recompute it. " if vs else "")
        + f"What it can be compared with: this week's food days are {days.get('complete', 0)} complete, {days.get('partial', 0)} partial, "
        f"{days.get('missing', 0)} missing (D.nutrition is {week.get('state')}); the 14-day mean rests on {intake.get('n')} complete days "
        f"(S.intake_14d, confidence {intake.get('confidence')}). A comparison with the target is only as good as those counts."
    )


def user_message(package: Mapping[str, Any], memory: Sequence[Mapping[str, Any]] = (), previous: Optional[Mapping[str, Any]] = None) -> str:
    shown = fallback_lines(package, memory)
    parts = [
        evidence_render.render(package, SCOPE_WEEK),
        "",
        target_line(package),
        "",
        "ALREADY SHOWN TO THE OWNER ABOVE THIS ASSESSMENT (the rule-based weekly; do not repeat it, interpret it):",
        fallback_text(shown),
        "",
    ]
    standing = sorted(standing_ids(package, memory))
    if previous:
        parts.append(
            f"THE PREVIOUS WEEKLY (week {previous.get('week_no')}, sent as the {str(previous.get('mode') or '').replace('_', '-')} version): "
            f"conclusion {previous.get('conclusion') or 'not recorded'}; reconsider: {previous.get('reconsider') or 'not recorded'}"
        )
    parts.append("ALREADY RAISED IN AN EARLIER WEEKLY AND UNCHANGED IN KIND: " + (", ".join(standing) or "nothing"))
    if history_said(memory) and evidence_render.HISTORY_ITEM in evidence_render.citable_ids(package):
        # Two real runs in a row wrote the change in the count wrong in words ("one fewer" for two): the model is no
        # longer asked to compare. The new position is printed by the rules above its text.
        parts.append(
            "THE HISTORY ITEM was stated in an earlier weekly and its new position is already shown above. Do not restate it "
            "and do not compare its counts with an earlier week. Cite it only if it sharpens a question about sustainability."
        )
    parts.append("")
    parts.append("Write the assessment now.")
    return "\n".join(parts)


# ── parsing ──────────────────────────────────────────────────────────────────────────────────────
def parse(text: Any, allow_empty: bool = False) -> Optional[dict]:
    """The model's JSON as a normalised assessment, or None when it cannot be read. `allow_empty` keeps a reply
    with no statement (the caller reads its `focus`); `check` refuses one either way."""
    from ai.structured_json import parse_json_span  # noqa: PLC0415 — the one door for model JSON (#4276)

    doc = parse_json_span(text, "{")
    if isinstance(doc, dict) and allow_empty and doc.get("paragraphs") is None and doc.get("focus") == []:
        doc = {**doc, "paragraphs": []}
    if not isinstance(doc, dict) or not isinstance(doc.get("paragraphs"), list):
        return None
    paragraphs: list[list[dict]] = []
    for para in doc["paragraphs"]:
        segs = []
        for s in para if isinstance(para, list) else []:
            if not isinstance(s, dict) or not str(s.get("text") or "").strip():
                continue
            segs.append(
                {
                    "text": " ".join(str(s["text"]).split()),
                    "type": str(s.get("type") or "").strip().lower(),
                    "cites": [str(c) for c in s.get("cites") or () if str(c).strip()],
                    "direction": (
                        {str(k): str(v).strip().lower() for k, v in (s.get("direction") or {}).items()}
                        if isinstance(s.get("direction"), dict)
                        else {}
                    ),
                    "comparison": (
                        {str(k): str(v).strip().lower() for k, v in (s.get("comparison") or {}).items()}
                        if isinstance(s.get("comparison"), dict)
                        else {}
                    ),
                    "hedged": s.get("hedged") is True,
                    "limit": s.get("limit") is True,
                }
            )
        if segs:
            paragraphs.append(segs)
    raw_conf = doc.get("confidence")
    conf: dict = raw_conf if isinstance(raw_conf, dict) else {}
    return {
        "focus": [" ".join(str(x).split()) for x in doc.get("focus") or () if str(x).strip()] if isinstance(doc.get("focus"), list) else [],
        "paragraphs": paragraphs,
        "conclusion": str(doc.get("conclusion") or "").strip().lower(),
        "nothing_material": doc.get("nothing_material") is True,
        "reconsider": " ".join(str(doc.get("reconsider") or "").split()),
        "confidence": {"level": str(conf.get("level") or "").strip().lower(), "reason": " ".join(str(conf.get("reason") or "").split())},
    }


def claims_of(assessment: Mapping[str, Any]) -> list[dict]:
    """The machine-readable claims list: every statement of the prose, in order."""
    return [s for para in assessment.get("paragraphs") or () for s in para]


def prose(assessment: Mapping[str, Any]) -> str:
    """The assessment as he reads it: the statements joined into paragraphs. Nothing is cut."""
    return "\n\n".join(" ".join(s["text"] for s in para) for para in assessment.get("paragraphs") or ())


# ── the checks ───────────────────────────────────────────────────────────────────────────────────
def _numbers(text: str) -> list[str]:
    """The number tokens of a statement as written (precision kept), less tokens that are not quantities."""
    cleaned = _NOT_A_NUMBER.sub(" ", text or "")
    return [m.group().replace(",", "").replace("−", "-").lstrip("+") for m in _NUMBER.finditer(cleaned)]


def _pool(obj: Any, values_only: bool = False) -> list[float]:
    """Every number an item carries, wherever it sits (values and the digits inside its strings). `values_only`
    leaves the strings out: the item's measured values, without the digits of its window and its dates."""
    if isinstance(obj, bool) or obj is None:
        return []
    if isinstance(obj, (int, float)):
        return [abs(float(obj))]
    if isinstance(obj, str):
        return [] if values_only else [abs(float(n)) for n in _numbers(obj)]
    if isinstance(obj, Mapping):
        return [n for v in obj.values() for n in _pool(v, values_only)]
    if isinstance(obj, (list, tuple)):
        return [n for v in obj for n in _pool(v, values_only)]
    return []


def _in_pool(stated: str, pool: Sequence[float]) -> bool:
    """A stated number is an item's number when some number of the item rounds OR truncates to it at the precision
    it was stated at (the prompt allows dropping decimals), by magnitude: prose may write a loss as a positive figure.
    A whole number written with trailing zeros and at least two figures kept ("41,200") matches a cited value it is
    the rounding of. A private note is not refused for rounding a figure it cites; a figure from nowhere still is."""
    want = abs(float(stated))
    step = 10.0 ** -(len(stated.split(".")[1]) if "." in stated else 0)
    digits = stated.lstrip("-").split(".")[0]
    zeros = len(digits) - len(digits.rstrip("0"))
    if "." not in stated and zeros and len(digits) - zeros >= 2:  # "41200": three figures kept, so +/- 50 of a cited value
        step = 10.0**zeros
        return any(abs(p - want) <= 0.5 * step + 1e-9 for p in pool)
    return any(abs(p - want) <= 0.5 * step + 1e-9 or 0 <= p - want < step for p in pool)


def _causal(text: str) -> bool:
    return any(not _NEGATOR.search(text[: m.start()]) for m in _CAUSAL.finditer(text or ""))


def _text_sign(text: str) -> int:
    """+1 / -1 when the statement's verbs of change all point one way, 0 when it has none or both."""
    up, down = bool(_ROSE.search(text)), bool(_FELL.search(text))
    return 1 if up and not down else -1 if down and not up else 0


def _pair_sign(text: str) -> int:
    """The relationship a statement SPELLS OUT, when it uses exactly two direction words: the same way twice is
    positive ("higher ... higher"), opposite ways negative ("higher ... lower"). 0 when it cannot be read."""
    hits = sorted([(m.start(), 1) for m in _UP.finditer(text)] + [(m.start(), -1) for m in _DOWN.finditer(text)])
    return hits[0][1] * hits[1][1] if len(hits) == 2 else 0


def _item_sign(item: Mapping[str, Any]) -> Optional[int]:
    """The sign of an item's own movement where the package states one unambiguously, else None."""
    for key in ("diff", "lb_per_wk", "watch_minus_scale_implied_kcal"):
        v = item.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return 1 if v > 0 else -1 if v < 0 else 0
    blocks = [b for b in item.get("blocks") or () if isinstance(b, (list, tuple)) and b and b[0] is not None]
    if len(blocks) >= 2:
        d = blocks[-1][0] - blocks[-2][0]
        return 1 if d > 0 else -1 if d < 0 else 0
    return None


def interpretive_events(package: Mapping[str, Any]) -> list[str]:
    """The recorded events of this package that an assessment must acknowledge: those the evidence module classes
    as interpretive (`evidence_core.EVENT_KINDS`: a medication start, stop or dose change, a clinical event, a sick
    day, a heart-rate regime entry or exit, travel, a strategy change, a cycle start). A routine one (an
    appointment) need not be cited. An event with no class is treated as interpretive: stated, not hidden."""
    return sorted(
        cid
        for cid, item in (package.get("context") or {}).items()
        if cid.startswith("C.event.") and item.get("interpretive", True) is not False
    )


def forming_baselines(package: Mapping[str, Any]) -> list[str]:
    """Domains whose heart-rate baseline is forming or stalled after a regime change (`health.hr_regime_lifecycle`,
    carried by the package as `baseline_state`). The assessment must carry that limitation whatever it concludes."""
    return sorted(
        did
        for did, item in (package.get("domains") or {}).items()
        if (item.get("baseline_state") or {}).get("state") in ("forming", "stalled")
    )


def blocked_domains(package: Mapping[str, Any]) -> list[dict]:
    """The reporting domains this package could not assess (insufficient or excluded), with the reason."""
    return [n for n in package["verdict"].get("not_assessed") or () if n.get("state") in (_INSUFF, _EXCL)]


def _medical(seg: Mapping[str, Any], items: Mapping[str, Any]) -> list[str]:
    from content import public_claim_screen  # noqa: PLC0415 — the existing medical-claim screen, reused, never forked

    classes = list(public_claim_screen.medical_classes(seg["text"]))
    names_event = any(str(items.get(c, {}).get("kind")).startswith("medication_") for c in seg.get("cites") or ())
    if "medication" in classes and names_event and not _TREATMENT.search(seg["text"]):
        classes.remove("medication")  # naming a recorded medication change is a fact of the record, not advice
    return classes


def _medical_words(text: str, cls: str) -> str:
    """The words of `text` the screen's class matched, quoted for the retry (a second real run failed twice on one
    word it was never shown). Empty when the class has no single pattern."""
    from content import brief_rec_screen  # noqa: PLC0415

    hits = [m.group() for name, rx in brief_rec_screen.CLAIM_CLASSES if name == cls for m in rx.finditer(text)]
    return f" (the words {', '.join(repr(h) for h in sorted(set(hits)))}; remove or rephrase them)" if hits else ""


def check(package: Mapping[str, Any], assessment: Optional[Mapping[str, Any]]) -> list[dict]:
    """Every reason this assessment may not be sent ([] = it may). Deterministic, fail-closed, no model.

    Through `evidence_claim_check.check_claims`: `unknown_id`, `number_not_in_package` (a number that is
    not a number of the items cited FOR THAT STATEMENT), `cites_excluded`, `cites_insufficient`,
    `cites_weak`, `direction_mismatch`, `direction_unsupported`, `causal_language`,
    `reassurance_not_supported`.
    Added here: `unreadable`, `structure`, `uncited_statement`, `history_not_to_be_restated`,
    `limit_not_stated` / `hedge_not_stated` (the flag is set and the words do not say it),
    `direction_missing`, `direction_reversed_in_text` (the declared direction is right and the sentence
    spells out the opposite — the study's failure), `comparison_mismatch`, `comparison_unsupported`,
    `unassessed_domain_not_stated` (a "working" conclusion over a domain that could not be assessed),
    `confidence_too_high`, `baseline_forming_not_stated` (a heart-rate baseline is forming after a regime change and
    no statement says no comparison can be made yet), `event_not_acknowledged`, `event_reassurance`, `regain_statistic`,
    `band_figure`, `persona`, `medical_claim`, `reconsider_missing`,
    `confidence_missing`.

    WHAT IT CANNOT SEE (stated, not hidden): a statement that cites the right items, uses their numbers
    and directions correctly and still reasons badly between them; an inference the package neither
    supports nor contradicts; whether the assessment is worth reading."""
    out: list[dict] = []

    def fail(where: Any, code: str, detail: str) -> None:
        out.append({"statement": where, "code": code, "detail": detail})

    if not assessment or not assessment.get("paragraphs"):
        fail(None, "unreadable", "the reply was not the JSON object asked for, or held no statement")
        return out
    ctx = _Ctx(package, fail)
    segs = claims_of(assessment)
    says_nothing = bool(assessment.get("nothing_material")) or any(_NOTHING_MATERIAL.search(s["text"]) for s in segs)
    _claim_failures(ctx, segs, says_nothing)
    for i, seg in enumerate(segs):
        _statement_failures(ctx, i, seg)
        _direction_failures(ctx, i, seg)
    _whole_failures(ctx, assessment, segs, says_nothing)
    return out


class _Ctx:
    """What every part of `check` reads: the package's items, what may be cited, and where a refusal is recorded."""

    def __init__(self, package: Mapping[str, Any], fail: Callable[[Any, str, str], None]):
        self.package = package
        self.fail = fail
        self.items: dict[str, Any] = dict(items_of(package))
        self.citable = evidence_render.citable_ids(package)
        self.topics = {t["id"]: t for t in package.get("topics") or ()}
        self.frame = set(FRAME_NUMBERS) | {float(package["period"]["week_no"])}
        self.view = dict(package)
        if evidence_render.HISTORY_ITEM not in self.citable:
            self.view["history"] = {}  # a history item that is not to be restated is not in the package claims are checked against

    def pool_of(self, cites: Sequence[str]) -> list[float]:
        return [n for c in cites for n in _pool(self.items.get(c) if c in self.citable else self.topics.get(c))]


def _claim_failures(ctx: _Ctx, segs: Sequence[Mapping[str, Any]], says_nothing: bool) -> None:
    """The shared claim check (`evidence_claim_check`), with the two honest uses of a limited item let through."""
    claims = [{"cites": s["cites"], "direction": dict(s["direction"]), "hedged": s["hedged"], "causal": _causal(s["text"])} for s in segs]
    base = evidence_claim_check.check_claims(ctx.view, claims, says_nothing_material=says_nothing or None)
    for f in base["failures"]:
        i = f["claim"]
        seg = segs[i] if i is not None else None
        code, detail = f["code"], f["detail"]
        if seg is not None and code in ("cites_excluded", "cites_insufficient"):
            cid = detail.split(" ")[0]
            value_only = ctx.items.get(cid, {}).get("judged") is False and ctx.items.get(cid, {}).get("state") is None
            if value_only and seg["type"] == "fact" and cid not in seg["comparison"]:
                continue  # stating the value of a value-only domain is a fact; interpreting it is not allowed
            own = _pool(ctx.items.get(cid), values_only=True)  # the item's measured values, not the digits of its dates
            quoted = any(_in_pool(n, own) for n in _numbers(seg["text"]) if abs(float(n)) not in ctx.frame)
            if _LIMIT.search(seg["text"]) and not quoted and cid not in seg["direction"] and cid not in seg["comparison"]:
                continue  # the statement SAYS the item could not be assessed and quotes none of its numbers: the honest use
        if code == "unknown_id" and evidence_render.HISTORY_ITEM in detail:
            code, detail = "history_not_to_be_restated", "the history item has been stated already and is not citable this week"
        ctx.fail(i, code, detail)


def _statement_failures(ctx: _Ctx, i: int, seg: Mapping[str, Any]) -> None:
    """One statement: its numbers against its own cited items, its shape, its flags and the banned content."""
    text, fail = seg["text"], ctx.fail
    pool = ctx.pool_of(seg["cites"])
    for n in _numbers(text):
        if abs(float(n)) not in ctx.frame and not _in_pool(n, pool):
            fail(
                i,
                "number_not_in_package",
                f"{n} is not a number of {seg['cites'] or 'any cited item'} (cite the item that carries it, or do not state it)",
            )
    if seg["type"] not in TYPES:
        fail(i, "structure", f"type {seg['type']!r} is not one of {TYPES}")
    if seg["type"] != "question" and not seg["cites"] and not (_CONTINUITY.search(text) and not _numbers(text)):
        fail(i, "uncited_statement", "a fact or an interpretation cites at least one item")
    if "\n" in text or text.lstrip().startswith(("#", "-", "•", "*")) or text.rstrip().endswith(":"):
        fail(i, "structure", "a statement is prose: no heading, bullet or label")
    if seg["limit"] and not _LIMIT.search(text):
        fail(i, "limit_not_stated", "limit is set and the words do not say the item could not be assessed")
    if seg["hedged"] and not _HEDGE.search(text):
        fail(i, "hedge_not_stated", "hedged is set and the words do not say the relationship is weak or not established")
    hit = _REGAIN.search(text) or (_REGAIN_NEAR_HISTORY.search(text) if evidence_render.HISTORY_ITEM in seg["cites"] else None)
    if hit:
        fail(
            i, "regain_statistic", f"{hit.group()!r}: what followed earlier episodes is not stated or alluded to (owner ruling 2026-11-29)"
        )
    if _BAND_FIGURE.search(text):
        fail(i, "band_figure", "the plan band's figures are never printed")
    if named := _PERSONA.search(text):
        fail(i, "persona", f"{named.group()!r}: no coach, board or panel is named")
    if any(c.startswith("C.event.") for c in seg["cites"]) and _REASSURE.search(text):
        fail(i, "event_reassurance", "a recorded event is acknowledged without reassurance or a medical conclusion")
    for cls in _medical(seg, ctx.items):
        fail(i, "medical_claim", f"the medical-claim screen found: {cls}{_medical_words(text, cls)}")


def _direction_failures(ctx: _Ctx, i: int, seg: Mapping[str, Any]) -> None:
    """One statement: a relationship's direction (declared, and as the sentence spells it) and a domain's movement."""
    text, fail, items = seg["text"], ctx.fail, ctx.items
    for cid in seg["cites"]:
        row = items.get(cid) or {}
        if row.get("sign") and not seg["limit"] and not seg["hedged"] and seg["type"] != "question":
            if cid not in seg["direction"]:
                fail(i, "direction_missing", f"{cid} has a direction in the package; the statement declares none")
                continue
            spelled = _pair_sign(text) if len(seg["cites"]) == 1 else 0
            if spelled and spelled != row["sign"]:
                was = "positive" if row["sign"] > 0 else "negative"
                fail(i, "direction_reversed_in_text", f"{cid} is {was} in the package; the sentence spells out the opposite")
    for cid, said in seg["comparison"].items():
        sign = _item_sign(items.get(cid) or {})
        want = 1 if said in _UP_WORDS else -1 if said in _DOWN_WORDS else 0
        if cid not in items or sign is None:
            fail(i, "comparison_unsupported", f"{cid} carries no stated movement to compare against")
        elif said == "flat":
            if (items[cid].get("state") or _NO) != _NO:
                fail(i, "comparison_mismatch", f"{cid} is {items[cid].get('state')} in the package; the statement says flat")
        elif want != sign:
            moved = "up" if sign > 0 else "down" if sign < 0 else "not at all"
            fail(i, "comparison_mismatch", f"{cid} moved {moved} in the package; the statement says {said}")
    comparable = [c for c in seg["cites"] if c.startswith("D.") and _item_sign(items.get(c) or {}) not in (None, 0)]
    if len(seg["cites"]) == 1 and len(comparable) == 1 and not seg["limit"]:
        spoken, sign = _text_sign(text), _item_sign(items[comparable[0]])
        if spoken and spoken != sign:
            moved = "up" if sign and sign > 0 else "down"
            fail(i, "comparison_mismatch", f"{comparable[0]} moved {moved} in the package; the sentence says the opposite")


def _whole_failures(ctx: _Ctx, assessment: Mapping[str, Any], segs: Sequence[Mapping[str, Any]], says_nothing: bool) -> None:
    """The assessment as a whole: the focus, recorded events, the conclusion, confidence and the two tail lines."""
    fail, package = ctx.fail, ctx.package
    conf = assessment.get("confidence") or {}
    if len(assessment.get("focus") or ()) > MAX_FOCUS:
        fail(None, "structure", f"focus holds at most {MAX_FOCUS} things; the assessment is about those and nothing else")
    cited = {c for s in segs for c in s["cites"]}
    for eid in interpretive_events(package):
        if eid not in cited:
            fail(None, "event_not_acknowledged", f"{eid} is a recorded event of this period and no statement cites it")
    forming = forming_baselines(package)
    if forming and not any(_LIMIT.search(s["text"]) and set(s["cites"]) & set(forming) for s in segs):
        fail(
            None,
            "baseline_forming_not_stated",
            f"{', '.join(forming)}: a new heart-rate baseline is forming and no statement says that no comparison can be made yet",
        )
    blocked = blocked_domains(package)
    conclusion = assessment.get("conclusion")
    if conclusion not in CONCLUSIONS:
        fail(None, "structure", f"conclusion {conclusion!r} is not one of {CONCLUSIONS}")
    if conclusion == "working" or says_nothing:
        limited = {c for s in segs if _LIMIT.search(s["text"]) for c in s["cites"]}
        for dom in blocked:
            if dom["domain"] not in limited:
                fail(
                    None,
                    "unassessed_domain_not_stated",
                    f"{dom['domain']} could not be assessed ({dom['state']}) and the assessment does not say so",
                )
    if conf.get("level") not in LEVELS or not conf.get("reason"):
        fail(None, "confidence_missing", "confidence needs a level and the reason that limits it")
    elif conf["level"] == "high" and blocked:
        fail(None, "confidence_too_high", "confidence cannot be high while a reporting domain could not be assessed")
    tail = [assessment.get("reconsider", ""), conf.get("reason", "")]
    if not tail[0]:
        fail(None, "reconsider_missing", f"reconsider is one line, or exactly {NOTHING_TO_RECONSIDER!r}")
    tail_pool = ctx.pool_of(sorted(cited))
    for n in (n for t in tail for n in _numbers(t)):
        if abs(float(n)) not in ctx.frame and not _in_pool(n, tail_pool):
            fail("reconsider/confidence", "number_not_in_package", f"{n} is not a number of any item the assessment cites")
    for t in tail:
        if again := _REGAIN.search(t):
            fail(
                "reconsider/confidence",
                "regain_statistic",
                f"{again.group()!r}: what followed earlier episodes is not stated or alluded to",
            )
        if _BAND_FIGURE.search(t):
            fail("reconsider/confidence", "band_figure", "the plan band's figures are never printed")


# ── the rule-based weekly: always computed ───────────────────────────────────────────────────────
_ISO_DAY = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_ITEM_REF = re.compile(r"\s*\((?:[A-Z]\.[\w.:-]+)\)")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _plain(text: Any) -> str:
    """A rule text in reader words: item ids dropped, days written as words."""
    text = _ITEM_REF.sub("", str(text or "").strip())
    text = _ISO_DAY.sub(lambda m: f"{_MONTHS[int(m.group(2)) - 1]} {int(m.group(3))}" if 1 <= int(m.group(2)) <= 12 else m.group(), text)
    text = text.replace("hr_regime_change", "heart-rate regime change").replace("hr regime change", "heart-rate regime change")
    for old, new in (
        ("weight slope", "weight rate"),
        (" this morning", ""),
        (" last night", ""),
        ("weekly SDs", "times its week-to-week spread"),
        ("(s)", "s"),
        ("_", " "),
    ):
        text = text.replace(old, new)
    return text


def _cap(text: Any) -> str:
    """A rule text as one mail line: reader words, a capital and a full stop."""
    text = _plain(text)
    return text[:1].upper() + text[1:] + ("" if text.endswith((".", "?")) else ".")


def objective_line(package: Mapping[str, Any]) -> str:
    """The one deterministic objective line of the header (also the first line of the rule-based weekly)."""
    goal = (package.get("context") or {}).get("C.goal") or {}
    rate = (package.get("trends") or {}).get("T.weight_rate") or {}
    parts = []
    if goal.get("lost_lb") is not None:
        share = (
            f", {goal['share_of_distance_to_goal_pct']:g}% of the way to {goal['goal_weight_lb']:g} lb"
            if goal.get("share_of_distance_to_goal_pct") is not None
            else ""
        )
        parts.append(f"{goal['lost_lb']:g} lb lost since week 1{share}.")
    else:
        parts.append("Progress against the goal could not be read this week (too few weigh-ins).")
    if rate.get("lb_per_wk") is not None:
        lo, hi = sorted(abs(x) for x in rate["ci95"])
        direction = "down" if rate["lb_per_wk"] < 0 else "up"
        band = {
            "faster_than_band": "faster than the plan's band",
            "slower_than_band": "slower than the plan's band",
            "within_band": "inside the plan's band",
        }.get(str(rate.get("vs_plan_band")), "")
        clear = (
            ""
            if not band or rate.get("vs_plan_band") == "within_band"
            else ("; the interval is clear of the band" if rate.get("interval_clear_of_band") else "; the interval still includes the band")
        )
        parts.append(
            f"Four-week rate {abs(rate['lb_per_wk']):g} lb a week {direction} (95% interval {lo:g} to {hi:g})"
            + (f", {band}{clear}." if band else ".")
        )
    else:
        parts.append("The four-week rate could not be computed (too few weigh-ins).")
    return " ".join(parts)


def fallback_lines(package: Mapping[str, Any], memory: Sequence[Mapping[str, Any]] = ()) -> dict:
    """The rule-based weekly from the same package: fixed rules, no model. Sections with no line are absent."""
    standing = standing_ids(package, memory)
    # the weight-rate topic is the objective line itself, so it is not printed twice
    topics = [t for t in package.get("topics") or () if t["state"] in (_SIG, _EVENT) and t["id"] != "trend:weight_rate"]
    conflicts = [t for t in topics if t["id"].startswith("conflict:")]
    rest = [t for t in topics if not t["id"].startswith("conflict:")]
    sections: dict[str, list[str]] = {
        "Objective": [objective_line(package)],
        "New this week": [_cap(t["text"]) for t in rest if t["id"] not in standing]
        or [
            (
                "Nothing else crossed a fixed threshold this week."
                if conflicts or any(t["id"] == "trend:weight_rate" and t["state"] == _SIG for t in package.get("topics") or ())
                else "Nothing new crossed a fixed threshold this week. The rules indicate no change to the approach."
            )
        ],
    }
    intake = (package.get("streaks") or {}).get("S.intake_14d") or {}
    floor, protein = intake.get("protein_floor_g"), intake.get("protein_mean_g")
    if floor and protein is not None and protein < floor and intake.get("confidence") != "insufficient":
        sections["Against the charter"] = [
            f"Protein averaged {protein:g} g over the {intake['n']} complete food days of the last 14, under the {floor:g} g floor."
        ]
    if any(t["id"] in standing for t in rest):
        sections["Still open from earlier weeks"] = [_cap(t["text"]) for t in rest if t["id"] in standing]
    if conflicts:
        sections["Sources in conflict"] = [_cap(t["text"]) for t in conflicts]
    blocked = blocked_domains(package)
    if blocked:
        sections["Not assessed"] = [_cap(f"{DOMAIN_WORDS.get(n['domain'], n['domain'])}: {n['reason']}") for n in blocked]
    history = (package.get("history") or {}).get(evidence_render.HISTORY_ITEM) or {}
    if history.get("communicate") and history.get("question"):
        first = (
            f"{history['n']} earlier loss episodes of 15 lb or more are on record since 2018; they ran a median of {history['median_weeks']:g} weeks. "
            "This describes the record and predicts nothing."
        )
        # stated before and citable again because its position changed: the question alone, with the new count
        sections["History"] = ([] if history_said(memory) else [first]) + [str(history["question"])]
    return sections


def fallback_text(sections: Mapping[str, Sequence[str]]) -> str:
    out: list[str] = []
    for title, lines in sections.items():
        out.append(f"{title}:")
        out.extend(f"• {ln}" for ln in lines)
        out.append("")
    return "\n".join(out).rstrip()


def thin_reason(package: Mapping[str, Any]) -> Optional[str]:
    """Why this package is too thin for a model to assess, or None. A thin week still gets the rule-based weekly."""
    if package.get("scope") != SCOPE_WEEK:
        return f"a {package.get('scope')} package is not a week"
    assessed = package["verdict"].get("assessed") or ()
    if len(assessed) < MIN_ASSESSED_DOMAINS:
        return f"{len(assessed)} domain(s) could be assessed; minimum {MIN_ASSESSED_DOMAINS}"
    if ((package.get("trends") or {}).get("T.weight_rate") or {}).get("lb_per_wk") is None:
        return "the weight rate could not be computed"
    return None


# ── generation ───────────────────────────────────────────────────────────────────────────────────
def _retry_message(failures: Sequence[Mapping[str, Any]]) -> str:
    lines = [
        (
            f"- statement {f['statement']}: {f['code']} — {f['detail']}"
            if isinstance(f.get("statement"), int)
            else f"- {f['code']} — {f['detail']}"
        )
        for f in failures[:20]
    ]
    return (
        "The fixed checks refused that assessment. Statements are numbered from 0 in reading order. The reasons:\n"
        + "\n".join(lines)
        + "\nWrite the whole JSON object again, corrected. Remove or rewrite what was refused; do not compute a number to replace one that was refused."
    )


def _call(invoke: Callable, body: dict, model_name: str, timeout: Optional[float]) -> dict:
    """One call, abandoned after `timeout` seconds so a slow model costs the assessment, never the mail."""
    if timeout is None:
        return invoke(body, model_name=model_name) or {}
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(invoke, body, model_name=model_name).result(timeout=max(timeout, 0.1)) or {}
    finally:
        pool.shutdown(wait=False)


def _text_of(resp: Mapping[str, Any]) -> str:
    return "".join(b.get("text", "") for b in resp.get("content") or () if isinstance(b, dict) and isinstance(b.get("text"), str))


def run(
    package: Mapping[str, Any],
    *,
    memory: Sequence[Mapping[str, Any]] = (),
    previous: Optional[Mapping[str, Any]] = None,
    invoke: Optional[Callable] = None,
    allow: Optional[Callable[[str], bool]] = None,
    deadline: Optional[float] = None,
    clock: Callable[[], float] = time.monotonic,
    max_calls: int = MAX_CALLS,
) -> dict:
    """The weekly from a week-scope package. Never raises on a model failure; always returns something to send.

    `mode` is `model` (the checked assessment) or `rule_based` (with `fallback_reason`); `fallback` is
    always present. `deadline` is a `clock()` instant by which the caller must be sending."""
    sections = fallback_lines(package, memory)
    result: dict[str, Any] = {
        "schema": SCHEMA,
        "package_schema": package.get("schema"),
        "render_version": evidence_render.RENDER_VERSION,
        "prompt_version": PROMPT_VERSION,
        "content_hash": content_hash(package),
        "mode": MODE_RULES,
        "fallback_reason": None,
        "fallback": sections,
        "assessment": None,
        "attempts": [],
        "calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_usd": 0.0,
        "model": "",
        "words": words(fallback_text(sections)),
    }

    def rules(reason: str) -> dict:
        result.update(mode=MODE_RULES, fallback_reason=reason, assessment=None, words=words(fallback_text(sections)))
        return result

    if thin_reason(package):
        result["thin"] = thin_reason(package)
        return rules("thin")
    if allow is None:
        from ai import budget_guard  # noqa: PLC0415

        allow = budget_guard.allow
    try:
        if not allow(ROUTE):
            return rules("paused")
    except Exception:  # noqa: BLE001 — an unreadable guard is not a reason to skip the mail; the chokepoint's own stop still applies
        pass
    if invoke is None:
        from ai import bedrock_client  # noqa: PLC0415

        invoke = bedrock_client.invoke
    name = model()
    result["model"] = name
    messages: list[dict] = [{"role": "user", "content": user_message(package, memory, previous)}]
    system = system_prompt()
    failures: list[dict] = []
    for attempt in range(1, max(1, min(max_calls, MAX_CALLS)) + 1):
        left = None if deadline is None else deadline - clock() - RESERVE_SECONDS
        if left is not None and left < CALL_SECONDS:
            return rules("no_time" if attempt == 1 else "checks_failed")
        started = clock()
        try:
            resp = _call(invoke, {"model": name, "max_tokens": MAX_TOKENS, "system": system, "messages": messages}, name, left)
        except concurrent.futures.TimeoutError:
            result["attempts"].append({"attempt": attempt, "error": "timeout", "seconds": round(clock() - started, 1)})
            return rules("no_time")
        except Exception as e:  # noqa: BLE001 — an outage or the tier-3 stop: the rule-based weekly goes out
            result["attempts"].append({"attempt": attempt, "error": type(e).__name__, "seconds": round(clock() - started, 1)})
            return rules("paused" if type(e).__name__ == "BudgetExceeded" else "model_unavailable")
        usage = dict(resp.get("usage") or {})
        result["calls"] += 1
        result["input_tokens"] += int(usage.get("input_tokens", 0) or 0)
        result["output_tokens"] += int(usage.get("output_tokens", 0) or 0)
        result["cost_usd"] = round(result["cost_usd"] + _cost(usage, name), 6)
        raw = _text_of(resp)
        assessment = parse(raw, allow_empty=True)
        if assessment is not None and not assessment["focus"]:
            # no focus declared: the rule-based weekly stands alone; nothing of the model's is sent, so nothing is checked
            result["attempts"].append(
                {
                    "attempt": attempt,
                    "seconds": round(clock() - started, 1),
                    "input_tokens": int(usage.get("input_tokens", 0) or 0),
                    "output_tokens": int(usage.get("output_tokens", 0) or 0),
                    "stop_reason": resp.get("stop_reason"),
                    "failures": [],
                    "words": 0,
                    "refused": None,
                    "no_focus": {k: assessment[k] for k in ("conclusion", "reconsider", "confidence")},
                }
            )
            result.update(mode=MODE_NO_FOCUS, fallback_reason=None, assessment=None, words=words(fallback_text(sections)))
            return result
        if assessment is not None and not assessment["paragraphs"]:
            assessment = None
        failures = check(package, assessment)
        result["attempts"].append(
            {
                "attempt": attempt,
                "seconds": round(clock() - started, 1),
                "input_tokens": int(usage.get("input_tokens", 0) or 0),
                "output_tokens": int(usage.get("output_tokens", 0) or 0),
                "stop_reason": resp.get("stop_reason"),
                "failures": failures,
                "words": words(prose(assessment)) if assessment else 0,
                "refused": assessment if failures else None,
            }
        )
        if not failures and assessment is not None:
            result.update(mode=MODE_MODEL, fallback_reason=None, assessment=assessment, words=words(prose(assessment)))
            return result
        messages = messages[:1] + [
            {"role": "assistant", "content": raw or "(no reply)"},
            {"role": "user", "content": _retry_message(failures)},
        ]
    return rules("checks_failed")


def _cost(usage: Mapping[str, Any], model_name: str) -> float:
    if not usage:
        return 0.0
    from ai import bedrock_client  # noqa: PLC0415

    return float(bedrock_client.estimate_cost_usd(dict(usage), bedrock_client.resolve_model_id(model_name)))
