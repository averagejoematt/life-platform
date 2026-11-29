"""coach/weekly_coach_read.py — ONE weekly coach generation for the weekly page (#6395). Built dark.

THE RULING (owner, 2026-11-29, gate 3 batch 2): "one consolidated weekly coach generation, with contributions only
where a domain has something meaningful to communicate." Seven coaches each wrote 300-450 words every Monday and
Thursday to a place no surface shows. This is one generation a week: a short paragraph from a coach only when one of
ITS measures changed, and one line naming the coaches that stayed silent.

WHAT DECIDES WHO SPEAKS — code, not the model. The week's ten measures are the Sunday email's own
(``emails.sunday_what_changed.METRICS``, the same thresholds, read through ``emails.weekly_page.classify``). Each
measure belongs to one coach (``DOMAINS``). A coach speaks iff one of its measures moved past its threshold. A coach
with no measure on the list (glucose, labs, exploration) is always silent here; that is stated, not hidden.

THE ORDER (cost first, then honesty)
  1. budget: ``budget_guard.allow("coach_narrative")`` before any read or call;
  2. facts: the page's own lines, so the coaches cite the page's one form of each number; nobody speaking means NO
     model call at all;
  3. ONE narrative-tier call writes every speaking coach's paragraph and an optional ask, as JSON;
  4. the deterministic screens, per paragraph, fail-closed (``screen``): the coach was asked to speak; a word
     ceiling; every number is one of that coach's own facts, exactly (ADR-104/105); at least one figure is named;
     the medical-claim screen the coach reads already pass (``content.public_claim_screen``, never forked); the
     reader rules' banned terms; an ask is one action;
  5. the existing N-06 quality gate judge (``coach.coach_quality_gate``), one call per surviving paragraph, with the
     other paragraphs as its cross-coach comparison. A paragraph the judge fails is WITHHELD, not rewritten: a
     regeneration would be a second generation call per coach, which is what this module exists to stop;
  6. the row: ``COACH#weekly_read / WEEK#<last day of the week>``, with the facts shown, what was withheld and why
     (reason codes only, never the words), and the measured tokens and cost of the generation call.

WHAT IT NEVER WRITES. No ``PREDICTION#``, ``COMMITMENT#``, ``OUTPUT#``, ``THREAD#`` or coach state row, and it does
not invoke ``coach-state-updater``. The prediction ledger is produced by the Monday/Thursday narratives today; what
replaces that is an owner decision recorded on #6395, not something this module settles by accident.

PRIVATE. The row is owner mail. No site route, static build or MCP tool reads it
(``tests/test_weekly_page_6395.py`` holds that).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Iterable, Optional

logger = logging.getLogger(__name__)

PK = "COACH#weekly_read"
SK_PREFIX = "WEEK#"
SURFACE = "weekly_read"
BUDGET_FEATURE = "coach_narrative"
ROUTE = "coach_narrative.weekly_read"
MAX_PARAGRAPH_WORDS = 60  # the ceiling the screen enforces
#: What the prompt asks for. Lower than the ceiling on purpose: on the first real run (2026-11-29) the model was asked
#: for 60 and wrote past it for two of four coaches, and both were withheld. A model does not count words exactly.
PROMPT_PARAGRAPH_WORDS = 45
MAX_ASK_WORDS = 22
MAX_TOKENS = 900

#: (domain label on the page, coach id, the measures of ``sunday_what_changed.METRICS`` that are this coach's).
DOMAINS: tuple = (
    ("sleep", "sleep_coach", ("sleep", "recovery", "hrv", "rhr")),
    ("nutrition", "nutrition_coach", ("calories", "protein")),
    ("training", "physical_coach", ("weight", "lifting", "steps")),
    ("mind", "mind_coach", ("habits",)),
    ("glucose", "glucose_coach", ()),
    ("labs", "labs_coach", ()),
    ("exploration", "explorer_coach", ()),
)


def words(text: Any) -> int:
    """The page's own word count (``emails.weekly_page.words``): one definition of a word for both ceilings."""
    from emails.weekly_page import words as _words

    return _words(text)


def sk_for(week_end: str) -> str:
    return f"{SK_PREFIX}{week_end}"


def model() -> str:
    from ai.model_routing import model_for

    return model_for("coach_narrative.weekly_read")  # ROUTE, as the literal the route census reads


# ── who speaks ───────────────────────────────────────────────────────────────


def plan(rows: Iterable[dict], food_note: Optional[str] = None) -> dict:
    """Pure: who speaks and on which facts, from ``weekly_page.classify``'s rows.

    Returns ``{"speaking": [{domain, coach_id, facts, changed}], "silent": [domain, ...]}``. ``facts`` are the
    page's own lines for that coach's measures, in every state, so a coach can say what held beside what moved.
    """
    by_key = {r["key"]: r for r in rows}
    speaking: list = []
    silent: list = []
    for domain, coach_id, keys in DOMAINS:
        mine = [by_key[k] for k in keys if k in by_key]
        changed = [r["key"] for r in mine if r["state"] == "changed"]
        if not changed:
            silent.append(domain)
            continue
        facts = [f"[{'CHANGED' if r['state'] == 'changed' else r['state'].upper()}] {r['line']}" for r in mine]
        if domain == "nutrition" and food_note:
            facts.append(f"[NOTE] {food_note}")
        families = sorted({str(r.get("source") or "").lower().replace(" ", "_") for r in mine} - {""})
        speaking.append({"domain": domain, "coach_id": coach_id, "facts": facts, "changed": changed, "families": families})
    return {"speaking": speaking, "silent": silent}


# ── the prompt ───────────────────────────────────────────────────────────────


def _clip(value: Any, n: int = 220) -> str:
    return str(value or "").strip()[:n]


def voice_block(coach_id: str, spec: Optional[dict]) -> str:
    """The established voice of one coach, from its voice spec: the same fields the narrative prompt renders."""
    spec = spec or {}
    rules = spec.get("structural_voice_rules") or {}
    lines = [f"COACH {coach_id}: {spec.get('display_name', coach_id)}, {spec.get('domain', '')}"]
    for label, key in (("Sentence rhythm", "sentence_rhythm"), ("Uncertainty", "uncertainty_style"), ("Humor", "humor_style")):
        if rules.get(key):
            lines.append(f"- {label}: {_clip(rules[key])}")
    phrases = list((spec.get("anti_pattern_detection") or {}).get("phrase_blacklist") or [])[:8]
    if phrases:
        lines.append("- Never these phrases: " + json.dumps(phrases))
    return "\n".join(lines)


def system_prompt(speaking: list, specs: dict) -> str:
    from coach.reader_checks import READER_BANNED_TERMS

    banned = ", ".join(word for _p, word, _plain in READER_BANNED_TERMS)
    voices = "\n\n".join(voice_block(s["coach_id"], specs.get(s["coach_id"])) for s in speaking)
    return (
        "You write the coaches' block of one private weekly page that Matthew alone reads. Each coach listed below "
        "writes ONE short paragraph about its own domain, in its own established voice.\n\n"
        "Rules you must obey:\n"
        f"- One paragraph per coach listed under FACTS: two or three sentences, {PROMPT_PARAGRAPH_WORDS} words at most. A longer "
        "paragraph is thrown away whole. No other coach writes.\n"
        '- First person ("I"), speaking to him as "you". Never write your own name.\n'
        "- Use ONLY the figures in that coach's own FACTS, written exactly as they appear there. Do no arithmetic: "
        "never add, subtract, average, convert or re-round a number, and never state a figure from another coach's facts.\n"
        '- Name at least one figure, and say which week it is ("this week", "last week"). These are weekly figures.\n'
        "- Say what the change means for the coming week, in plain words. Correlative only: never say one thing "
        "caused another. One week is one week: no long-range projection.\n"
        "- No medical advice, no diagnosis, no medication, supplement or lab talk, and no warning about symptoms.\n"
        f'- "ask": at most ONE thing to do differently next week, one sentence of at most {MAX_ASK_WORDS} words, one '
        'action: a recommendation, never a list or a choice of options. Use "" when the facts do not support one. '
        "Do not repeat the ask inside the paragraph.\n"
        f"- Plain words. Never: {banned}.\n"
        "- No dates written as digits, and no dash used as punctuation.\n\n"
        'Return ONLY JSON, no preamble: {"contributions": [{"coach_id": "...", "paragraph": "...", "ask": "..."}]}\n\n'
        "THE VOICES\n\n" + voices
    )


def user_message(speaking: list, week_label: str) -> str:
    parts = [f"The week: {week_label}.", ""]
    for s in speaking:
        parts.append(f"FACTS for {s['coach_id']}:")
        parts.extend(f"  {line}" for line in s["facts"])
        parts.append("")
    parts.append("Write the contributions now.")
    return "\n".join(parts)


def parse(text: str) -> list:
    """The model's JSON -> a list of ``{coach_id, paragraph, ask}`` dicts. Anything unreadable is ``[]``."""
    raw = str(text or "").strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return []
    try:
        doc = json.loads(raw[start : end + 1])
    except ValueError:
        return []
    out = []
    for c in doc.get("contributions") or [] if isinstance(doc, dict) else []:
        if isinstance(c, dict):
            out.append({k: str(c.get(k) or "").strip() for k in ("coach_id", "paragraph", "ask")})
    return out


# ── the screens ──────────────────────────────────────────────────────────────


def _allowed(facts: list) -> set:
    from ai.grounded_generation import numbers_in_text

    return numbers_in_text("\n".join(facts))


def _grounding_findings(text: str, facts: list, today: Optional[str]) -> list:
    """The registered grounding surface (tests/grounding_wiring.py): numbers, dates and freshness, against an
    allow-list built from exactly the facts that coach was shown. The EXACT number rule is in ``screen``."""
    from ai import grounded_generation as gg
    from common.constants import EXPERIMENT_START_DATE

    shown = "\n".join(facts)
    return gg.grounding_findings(
        text,
        allowed=gg.allowed_numbers(shown),
        allowed_dates=gg.allowed_dates(shown),
        generation_date_iso=today,
        start_date_iso=EXPERIMENT_START_DATE,
    )


def screen(paragraph: str, facts: list, today: Optional[str] = None) -> list:
    """Reason codes that withhold ``paragraph`` ([] means it may go to the judge). Deterministic, fail-closed."""
    from ai.grounded_generation import numbers_in_text
    from content import public_claim_screen

    from coach.reader_checks import banned_term

    text = str(paragraph or "").strip()
    if not text:
        return ["empty"]
    reasons = []
    if words(text) > MAX_PARAGRAPH_WORDS:
        reasons.append(f"over_{MAX_PARAGRAPH_WORDS}_words")
    cited = numbers_in_text(text)
    if not cited:
        reasons.append("no_figure_named")
    allowed = _allowed(facts)
    reasons += [f"uncited_number:{n:g}" for n in sorted(cited) if n not in allowed]
    reasons += [f"grounding:{f.get('type', 'finding')}" for f in _grounding_findings(text, facts, today)]
    reasons += [f"medical_claim:{c}" for c in public_claim_screen.medical_classes(text)]
    if banned_term(text):
        reasons.append("banned_term")
    return list(dict.fromkeys(reasons))


def screen_ask(ask: str, facts: list) -> list:
    """Reason codes that drop an ask ([] keeps it). The paragraph stands or falls on its own."""
    from ai.grounded_generation import numbers_in_text
    from content import public_claim_screen

    from coach.reader_checks import ask_cardinality, banned_term

    text = str(ask or "").strip()
    if not text:
        return []
    reasons = []
    if words(text) > MAX_ASK_WORDS:
        reasons.append(f"ask_over_{MAX_ASK_WORDS}_words")
    allowed = _allowed(facts)
    reasons += [f"ask_uncited_number:{n:g}" for n in sorted(numbers_in_text(text)) if n not in allowed]
    reasons += [f"ask_medical_claim:{c}" for c in public_claim_screen.medical_classes(text)]
    if banned_term(text):
        reasons.append("ask_banned_term")
    if ask_cardinality(text):
        reasons.append("ask_more_than_one_action")
    return reasons


def default_judge(coach_id: str, text: str, spec: dict, facts: list, others: dict, today: str) -> dict:
    """The existing N-06 judge, in-process: the same prompt, schema, deterministic number verdict and thresholds."""
    from ai.quality_gate_contract import brief_with_grounding

    from coach import coach_quality_gate as qg

    brief = brief_with_grounding({"surface": SURFACE, "decision_class_ceiling": "directional", "facts": facts}, {}, _allowed(facts))
    grounding = qg._number_grounding_report(text, brief, today)
    return qg._run_quality_gate(coach_id, text, spec or {}, brief, other_outputs=others, grounding=grounding)


def apply_screens(drafts: list, speaking: list, specs: dict, *, judge: Optional[Callable], today: str) -> tuple:
    """(contributions, withheld) from the model's drafts. Only a coach that was asked to speak can pass."""
    asked = {s["coach_id"]: s for s in speaking}
    seen: set = set()
    passed: list = []
    withheld: list = []
    for d in drafts:
        cid = d.get("coach_id", "")
        if cid not in asked or cid in seen:  # a silent coach, an unknown id or a second paragraph produces no prose
            withheld.append({"coach_id": cid, "domain": (asked.get(cid) or {}).get("domain", ""), "reasons": ["not_asked_to_speak"]})
            continue
        seen.add(cid)
        s = asked[cid]
        reasons = screen(d.get("paragraph", ""), s["facts"], today)
        if reasons:
            withheld.append({"coach_id": cid, "domain": s["domain"], "reasons": reasons})
            continue
        ask_reasons = screen_ask(d.get("ask", ""), s["facts"])
        passed.append(
            {
                "coach_id": cid,
                "domain": s["domain"],
                "name": str((specs.get(cid) or {}).get("display_name") or cid),
                "paragraph": d["paragraph"].strip(),
                "ask": "" if ask_reasons else d.get("ask", "").strip(),
                "ask_dropped": ask_reasons,
                "changed": list(s["changed"]),
            }
        )
    for cid, s in asked.items():
        if cid not in seen:
            withheld.append({"coach_id": cid, "domain": s["domain"], "reasons": ["no_paragraph_returned"]})
    if judge is None:
        return passed, withheld
    kept: list = []
    for c in passed:
        others = {o["coach_id"]: o["paragraph"] for o in passed if o["coach_id"] != c["coach_id"]}
        try:
            report = (
                judge(c["coach_id"], c["paragraph"], specs.get(c["coach_id"]) or {}, asked[c["coach_id"]]["facts"], others, today) or {}
            )
        except Exception as e:  # noqa: BLE001 — an unreachable judge withholds; it never passes a paragraph unjudged
            report = {"passed": False, "error": type(e).__name__}
        c["gate_score"] = report.get("score")
        if report.get("passed") is True:
            kept.append(c)
        else:
            withheld.append(
                {"coach_id": c["coach_id"], "domain": c["domain"], "reasons": ["quality_gate"], "gate_score": report.get("score")}
            )
    return kept, withheld


# ── generation ───────────────────────────────────────────────────────────────


def generate(speaking: list, specs: dict, week_label: str, invoke: Callable) -> tuple:
    """(drafts, usage) from ONE model call."""
    mdl = model()
    body = {
        "model": mdl,
        "max_tokens": MAX_TOKENS,
        "system": system_prompt(speaking, specs),
        "messages": [{"role": "user", "content": user_message(speaking, week_label)}],
    }
    resp = invoke(body, model_name=mdl) or {}
    text = ""
    for block in resp.get("content") or []:
        if isinstance(block, dict) and isinstance(block.get("text"), str):
            text = block["text"]
            break
    return parse(text), dict(resp.get("usage") or {})


def _voice_spec(coach_id: str) -> Optional[dict]:
    """The coach's voice spec as the narratives read it: S3 ``config/coaches/`` first, the bundled file otherwise."""
    import os

    from coach.persona_core import load_voice_spec

    try:
        import boto3

        return load_voice_spec(coach_id, boto3.client("s3", region_name="us-west-2"), os.environ.get("S3_BUCKET", "matthew-life-platform"))
    except Exception:  # noqa: BLE001 — the bundled spec is the same file at deploy time
        return load_voice_spec(coach_id)


def _cost(usage: dict) -> dict:
    from ai import bedrock_client

    usd = bedrock_client.estimate_cost_usd(usage, bedrock_client.resolve_model_id(model())) if usage else 0.0
    return {
        "input_tokens": int(usage.get("input_tokens", 0) or 0),
        "output_tokens": int(usage.get("output_tokens", 0) or 0),
        "cost_usd": round(float(usd), 6),
    }


def build_row(week: dict, plan_: dict, contributions: list, withheld: list, cost: dict, calls: dict) -> dict:
    from common import narrative_provenance as NP
    from experiment.phase_taxonomy import experiment_stamp_for

    sk = sk_for(week["this_end"])
    row = {
        "pk": PK,
        "sk": sk,
        "week_start": week["this_start"],
        "week_end": week["this_end"],
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": model() if calls.get("generation") else "",
        "contributions": contributions,
        "silent": list(plan_["silent"]),
        "withheld": withheld,
        "facts_shown": {s["coach_id"]: list(s["facts"]) for s in plan_["speaking"]},
        "generation_calls": int(calls.get("generation", 0)),
        "judge_calls": int(calls.get("judge", 0)),
        "input_tokens": int(cost.get("input_tokens", 0)),
        "output_tokens": int(cost.get("output_tokens", 0)),
        "cost_usd": Decimal(str(cost.get("cost_usd", 0))),  # the generation call only; the judge meters its own
    }
    row.update(experiment_stamp_for(PK, sk))
    families = sorted({f for s in plan_["speaking"] for f in s.get("families") or []})
    row[NP.PROVENANCE_KEY] = NP.stamp(families + ["persona"], producer="coach.weekly_coach_read")
    return row


def run(
    data: dict,
    *,
    table: Any,
    persist: bool = True,
    today: Optional[str] = None,
    invoke: Optional[Callable] = None,
    judge: Any = default_judge,
    allow: Optional[Callable] = None,
    load_spec: Optional[Callable] = None,
) -> dict:
    """The whole generation from ``gather_all``'s data dict. Never raises; returns ``{status, row?, ...}``.

    ``judge=None`` skips the model judge (a test of the deterministic screens says so explicitly); production and
    the offline examples run it.
    """
    try:
        if allow is None:
            from ai import budget_guard

            allow = budget_guard.allow
        if not allow(BUDGET_FEATURE):  # 1. budget FIRST
            return {"status": "paused", "feature": BUDGET_FEATURE}
        from emails import weekly_page

        week = dict(data.get("dates") or {})
        if not week.get("this_end") or not week.get("this_start"):
            return {"status": "no_week"}
        rows = weekly_page.classify(data.get("this") or {}, data.get("prior") or {})
        plan_ = plan(rows, weekly_page.food_note(data.get("this") or {}))  # 2. facts
        if today is None:
            from common.pacific_time import pacific_today

            today = pacific_today()
        contributions: list = []
        withheld: list = []
        cost = _cost({})
        calls = {"generation": 0, "judge": 0}
        if plan_["speaking"]:
            if load_spec is None:
                load_spec = _voice_spec
            specs = {s["coach_id"]: (load_spec(s["coach_id"]) or {}) for s in plan_["speaking"]}
            if invoke is None:
                from ai import bedrock_client

                invoke = bedrock_client.invoke
            drafts, usage = generate(plan_["speaking"], specs, weekly_page.span(week["this_start"], week["this_end"]), invoke)  # 3.
            calls["generation"] = 1
            cost = _cost(usage)
            if not drafts:  # an outage or unreadable output is not "every coach was withheld": store nothing
                logger.warning("[weekly_read] the generation returned nothing readable — no row written")
                return {"status": "no_drafts", **cost, "generation_calls": 1, "judge_calls": 0}

            def counting(*a, **k):  # counts the judge calls actually made
                calls["judge"] += 1
                return judge(*a, **k)

            contributions, withheld = apply_screens(
                drafts, plan_["speaking"], specs, judge=counting if judge is not None else None, today=today
            )  # 4. + 5.
        row = build_row(week, plan_, contributions, withheld, cost, calls)
        if persist:
            from common.numeric import floats_to_decimal

            table.put_item(Item=floats_to_decimal(row))  # 6.
        logger.info(
            "[weekly_read] %s: %d spoke, %d silent, %d withheld, calls=%s cost=%s",
            row["sk"],
            len(contributions),
            len(plan_["silent"]),
            len(withheld),
            calls,
            cost,
        )
        return {"status": "written" if persist else "dry_run", "row": row, **cost, **{f"{k}_calls": v for k, v in calls.items()}}
    except Exception as e:  # noqa: BLE001 — the weekly page renders without a coach block; it never fails on this
        logger.warning("[weekly_read] failed (non-fatal): %s", e)
        return {"status": "error", "error": f"{type(e).__name__}: {e}"}


# ── the read side: what the weekly page may show ─────────────────────────────


def for_page(row: Optional[dict]) -> Optional[dict]:
    """A stored row -> what the page renders, or None when there is nothing stored for the week.

    The medical-claim screen runs AGAIN here, on the words as stored: a row written before a screen changed is
    re-judged by today's screen, and a paragraph that trips it is moved to ``withheld``, never shown.
    """
    if not isinstance(row, dict) or not row.get("week_end"):
        return None
    from content import public_claim_screen

    shown: list = []
    withheld = [str(w.get("domain") or w.get("coach_id") or "") for w in row.get("withheld") or [] if isinstance(w, dict)]
    for c in row.get("contributions") or []:
        if not isinstance(c, dict) or not str(c.get("paragraph") or "").strip():
            continue
        if public_claim_screen.medical_classes(str(c["paragraph"])):
            withheld.append(str(c.get("domain") or c.get("coach_id") or ""))
            continue
        ask = str(c.get("ask") or "").strip()
        if ask and public_claim_screen.medical_classes(ask):
            ask = ""
        shown.append(
            {
                "coach_id": str(c.get("coach_id") or ""),
                "domain": str(c.get("domain") or ""),
                "name": str(c.get("name") or c.get("coach_id") or ""),
                "paragraph": str(c["paragraph"]).strip(),
                "ask": ask,
                "changed": len(c.get("changed") or []),
            }
        )
    return {
        "week_end": str(row["week_end"]),
        "contributions": shown,
        "silent": [str(d) for d in row.get("silent") or []],
        "withheld": sorted({w for w in withheld if w}),
    }


def read(table: Any, week_end: str) -> Optional[dict]:
    """The stored read for the week ending ``week_end``, ready for the page; None on absence or any read error."""
    try:
        from experiment.phase_filter import singleton_visible

        item = table.get_item(Key={"pk": PK, "sk": sk_for(week_end)}).get("Item")
        return for_page(item) if item and singleton_visible(item) else None
    except Exception as e:  # noqa: BLE001 — absence is the honest fallback
        logger.warning("[weekly_read] read failed: %s", e)
        return None
