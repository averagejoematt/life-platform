"""structured_round.py — the weekly structured prediction round: ONE forecaster, one model call (method 2, #6408).

WHAT A ROUND IS. On the round day (a Monday) every question in ``coach.structured_registry`` that can be asked is
answered once, with numbers only, by one model call over one stored evidence package. The answer, the three reference
forecasts, the frozen threshold, the resolution and void rules, the evidence hash, the model id and the prompt version
are written together and never rewritten.

THE ORDER, per run (``run``):
  1. the switches — committed, then runtime, then "is the partition classified" (a dry run skips all three and
     writes nothing);
  2. the day — a live round is filed only on the round weekday, for today (no backfill, ever);
  3. budget — the round's own feature (``structured_forecast``: it stops only at the platform's hard stop) and its
     monthly allowance (``MONTHLY_ALLOWANCE_USD``, summed from the cost recorded on the month's own round rows),
     before any read or call. A refusal is recorded as a MISSED round;
  4. an existing round is never refiled: no model call is made, and any question row missing from a filed round is
     restored from the round row's own frozen copy. Just before the model call the run writes a create-only claim
     (``claim_round``, ``CLAIM#ROUND#<day>``); a second run of the same day that finds it stops without a call. The
     read in this step is the cheap pre-check; the claim closes the window between that read and the filing write,
     so near-simultaneous runs (an async retry, a manual invoke beside the schedule) make at most one set of calls;
  5. the evidence — public-eligible series only (``public_eligible_evidence``), with a provenance record that must
     be publishable before the model is called;
  6. per question: the frozen terms and every reference that applies to it; a question for which ANY applicable
     reference cannot be computed is not asked this round (counted, with the reason), so a filed row always carries
     its complete reference set;
  7. ONE model call; if the reply does not validate, one more with the findings; if that fails the round is recorded
     as not filed and is not tried again (no answering until the answers look right);
  8. the write — the round row first (create-only: it is the claim and the complete frozen record), then one row per
     question (create-only).

VALIDATION IS ALL-OR-NOTHING. Every asked question must be answered exactly once, with finite numbers in the question's
bounds, ``q10 <= q50 <= q90`` with ``q10 < q90``, or a probability inside the allowed range. One bad answer refuses the
whole reply: a round that kept only its valid answers would be a population selected by the model's own mistakes.

THE MODEL SEES THE REFERENCES. The experiment asks whether the model adds anything to them, so each question shows
them and the row records that it did (``references_shown``).

SEALED ANSWERS. A blinded question's row carries a random ``commitment_nonce`` (128 bits from ``secrets``) and a
``commitment`` — ``structured_prediction_policy.commitment_sha256`` over the round, the question, the answer, the
references and the nonce. The commitment can be shown at filing without giving the answer away, which a bare hash of a
two-decimal probability would; the nonce, published with the answer at resolution, lets anyone recompute it.

A MISSED ROUND is a round day with no filed round. It is recorded on the day (a ``ROUND#<day>`` row with status
``missed`` and its reason) when the cause is known before the model is called — the budget stop or the allowance —
and as ``not_filed`` when the model answered invalidly twice. A round day with no row at all (the run never
started, or failed in transport) is counted as missed by its absence. No missed round is ever filed later.

SHAKEDOWN. ``run(..., shakedown=True)`` files a round whose row and every question row carry ``shakedown: true``
inside their hashed content. The designation is fixed at filing and cannot be assigned afterwards; a shakedown row is
resolved like any other and enters no scored result and no count of scored rounds
(``structured_scoring.scored_rows``).

NUTRITION. A question or evidence series read from the food log needs the shared day rule
(``health.nutrition_logging.complete_logs``, PR #6406): complete days only, judged from each row alone; a row with no
import stamp is completeness unknown and not complete (owner decision 2026-11-29). ``nutrition_ready`` is False
until that rule is importable and classifies a stampless row that way; until then no nutrition series is shown and
no nutrition question is asked.

THE EVIDENCE SEAM (#6407). ``public_eligible_evidence`` is the ONE place the forecaster's inputs come from. Today it
reads the public-brief's eligible metric series directly. When the owner-private evidence generator of #6407 lands
(every item carrying a privacy tier), this function is replaced by that generator's items filtered to the public
tier; the closing ``tier`` filter below is already the rule the swap must keep.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import secrets
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional

from ai.model_routing import model_for
from common import narrative_provenance as NP, public_brief_policy as BPOL, structured_prediction_policy as POL
from common.numeric import floats_to_decimal

from coach import structured_references as REF, structured_registry as REG
from coach.structured_scoring import PROB_MAX, PROB_MIN, QUANTILE_KEYS

logger = logging.getLogger(__name__)

PRODUCER = "coach.structured_round"
ROUTE = "coach_narrative.structured_forecast"
MODEL = model_for("coach_narrative.structured_forecast")  # the literal the route census reads
BUDGET_FEATURE = POL.BUDGET_FEATURE
PROMPT_VERSION = "2.0.0"
MAX_TOKENS = 2000
FORECASTER_ID = "generalist"
ROUND_WEEKDAY = 0  # Monday
EVIDENCE_DAYS = 28  # days of each series shown to the forecaster
READ_DAYS = 100  # days of each question metric read for the references (their samples reach back 56 + 15 days)
PUBLIC_TIER = "public"
EVIDENCE_PROVIDER = "public_brief_series/1"

#: The series the forecaster is shown, in order. Each is shown only while the publication policy derives it eligible
#: (``common.public_brief_policy.eligible_metrics``): every source it reads is classified public.
EVIDENCE_METRICS: tuple = (
    "recovery_score",
    "hrv",
    "resting_heart_rate",
    "sleep_duration_hours",
    "sleep_score",
    "deep_pct",
    "rem_pct",
    "weight_lbs",
    "steps",
    "total_calories_kcal",
    "total_protein_g",
    "total_volume_kg",
)
_UNITS = {
    "recovery_score": "%",
    "hrv": "ms",
    "resting_heart_rate": "bpm",
    "sleep_duration_hours": "hours",
    "sleep_score": "points",
    "deep_pct": "%",
    "rem_pct": "%",
    "weight_lbs": "lb",
    "steps": "steps",
    "total_calories_kcal": "kcal",
    "total_protein_g": "g",
    "total_volume_kg": "kg lifted, on days with a logged session",
}

#: Series read from the food log: complete food days only (``nutrition_ready``).
NUTRITION_METRICS = frozenset({"total_calories_kcal", "total_protein_g"})


#: A diary row with entries and a total but NO import stamp and no writer flag: completeness unknown. Owner decision
#: 2026-11-29: it is not a complete day. Synthetic; used only to ask the shared rule how it classifies such a row.
_STAMPLESS_PROBE = {"sk": "DATE#2000-01-03", "date": "2000-01-03", "entries_count": 5, "total_protein_g": 100.0, "food_log": [{}]}


def nutrition_ready() -> bool:
    """True when the shared nutrition day rule of PR #6406 is importable, agrees with the registry's frozen minimum,
    AND does not count a stampless diary row as complete (owner decision 2026-11-29: completeness unknown is not
    complete). Until that PR merges this is False: ``min_complete_days`` and ``complete_logs`` do not exist yet. A
    shared rule that still counted the stampless row would also leave it False — fail closed, no nutrition question."""
    try:
        from health import nutrition_logging as NL

        need = {q["target"]["min_days"] for q in REG.QUESTIONS if q.get("completeness") == REG.NUTRITION_DAY_STATE}
        minimum = getattr(NL, "min_complete_days")  # absent before PR #6406: AttributeError, so not ready
        complete_logs = getattr(NL, "complete_logs")
        return need <= {minimum(REG.WINDOW_DAYS)} and list(complete_logs([dict(_STAMPLESS_PROBE)])) == []
    except Exception:  # noqa: BLE001 — absent or changed: not ready
        return False


SYSTEM_PROMPT = (
    "You are the forecaster in a pre-registered forecasting experiment about one person's measured health data. "
    "Each week you answer a fixed list of dated questions with numbers only. Your answers are frozen when you give "
    "them and scored later against the readings: quantile answers by pinball loss, probability answers by Brier "
    "score.\n"
    "Each question shows statistical reference forecasts made from the same readings. The experiment measures whether "
    "your answers score better than those references. Where the evidence gives you no reason to differ, a reference "
    "is a good answer; depart from it only where the evidence supports it.\n"
    "Rules:\n"
    "- Use only the evidence given. Answer every question exactly once, by its id.\n"
    "- A quantile answer is three numbers in the question's unit: q10 <= q50 <= q90, with q10 below q90. The reading "
    "should fall below q10 one time in ten and above q90 one time in ten; an interval that is too narrow is penalised.\n"
    f"- A probability answer is one number from {PROB_MIN} to {PROB_MAX}: the chance that the stated event happens.\n"
    "- Numbers only. No words, no reasons.\n"
    'Return ONE JSON object and nothing else: {"answers": [{"id": "<question id>", "q10": n, "q50": n, "q90": n} for a '
    'quantile question, or {"id": "<question id>", "probability": n} for a probability question]}.'
)


def prompt_sha256() -> str:
    return hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


# ── 5. the evidence (public-eligible only) ──────────────────────────────────────────────────────
def public_eligible_evidence(round_day: str, readings: Callable, metrics: tuple = EVIDENCE_METRICS) -> list:
    """The forecaster's evidence items: one per eligible series, ``EVIDENCE_DAYS`` days through the day before the
    round day. SEAM (#6407): see the module note — this is the function the tiered generator replaces."""
    data_through = REF.day(round_day, -1)
    start = REF.day(data_through, -(EVIDENCE_DAYS - 1))
    eligible = set(BPOL.eligible_metrics())
    food_ok = nutrition_ready()
    items = []
    for metric in metrics:
        if metric not in eligible or (metric in NUTRITION_METRICS and not food_ok):
            continue  # fail closed: not derived public, or a food series before the complete-day rule is in place
        rows = readings(metric, start, data_through)
        if rows is None:
            continue  # a read error: the series is left out, never guessed
        series = REF.usable({str(d)[:10]: float(v) for d, v in rows}, metric, data_through)
        regime_id, floor = REF.regime_of(metric, data_through)
        items.append(
            {
                "tier": PUBLIC_TIER,
                "metric": metric,
                "unit": _UNITS.get(metric, ""),
                "sources": BPOL.metric_sources(metric) or [],
                "from": max(start, floor) if floor else start,
                "to": data_through,
                "regime_id": regime_id,
                "readings": [[d, series[d]] for d in sorted(series) if d >= start],
            }
        )
    return [i for i in items if i["tier"] == PUBLIC_TIER]


def evidence_text(items: list) -> str:
    lines = []
    for it in items:
        vals = ", ".join(f"{datetime.strptime(d, '%Y-%m-%d'):%a} {d[5:]}={v:g}" for d, v in it["readings"]) or "no readings"
        lines.append(f"{it['metric']} ({it['unit']}), {it['from']} to {it['to']}, {len(it['readings'])} readings: {vals}")
    return "\n".join(lines)


# ── 6. the questions of one round ────────────────────────────────────────────────────────────────
def question_text(q: Mapping, round_day: str, terms: Mapping) -> str:
    t = q["target"]
    first, last = REF.day(round_day, t["first_day"]), REF.day(round_day, t["last_day"])
    when = f"on {first:s} ({datetime.strptime(first, '%Y-%m-%d'):%A})" if first == last else f"over {first} to {last}"
    kind = t["kind"]
    if kind == REG.DAILY_LEVEL:
        what = f"{q['metric']} ({q['unit']}) {when}"
    elif kind == REG.WEEKLY_MEAN:
        what = f"the mean of {q['metric']} ({q['unit']}) {when}"
    elif kind == REG.WEEKLY_CHANGE:
        what = f"the mean of {q['metric']} {when} minus {terms['baseline']:g} (the mean of the 7 days before the round day), in {q['unit']}"
    else:
        what = f"the number of days {when} with a reading of {q['metric']}"
    if q["answer"] == REG.PROBABILITY:
        return f"Probability that {what} is at or above {terms['threshold']:g}."
    return f"Quantiles (q10, q50, q90) of {what}."


def _reference_text(refs: Mapping) -> str:
    parts = []
    for name, r in refs.items():
        parts.append(f"{name} p={r['probability']:g}" if "probability" in r else f"{name} {r['q10']:g}/{r['q50']:g}/{r['q90']:g}")
    return "; ".join(parts)


def build_questions(round_day: str, readings_by_metric: Mapping, registry: tuple = REG.QUESTIONS) -> tuple:
    """``(asked, not_asked)``: for each registry question, its frozen terms and applicable references — or the reason
    it cannot be asked this round (no readings, a term that cannot be computed, or an applicable reference that
    cannot be computed)."""
    data_through = REF.day(round_day, -1)
    asked, not_asked = [], {}
    food_ok = nutrition_ready()
    for q in registry:
        if q.get("completeness") == REG.NUTRITION_DAY_STATE and not food_ok:
            not_asked[q["id"]] = "nutrition_day_state_unavailable"
            continue
        raw = readings_by_metric.get(q["metric"])
        if raw is None:
            not_asked[q["id"]] = "readings_unavailable"
            continue
        series = REF.usable(raw, q["metric"], data_through)
        terms = REF.frozen_terms(q, series, data_through)
        if terms is None:
            not_asked[q["id"]] = "frozen_term_unavailable"
            continue
        refs = REF.references(q, series, data_through, terms)
        absent = [name for name in q["applicable_references"] if not refs.get(name)]
        if absent:  # all or none: a row never carries a partial reference set
            not_asked[q["id"]] = "reference_unavailable:" + ",".join(absent)
            continue
        asked.append({"q": q, "terms": terms, "references": refs, "text": question_text(q, round_day, terms)})
    return asked, not_asked


def user_prompt(round_day: str, items: list, asked: list) -> str:
    lines = [
        f"Round {round_day} (a Monday). Evidence: daily readings through {REF.day(round_day, -1)}. Days with no reading are absent.",
        evidence_text(items),
        "",
        "Questions (id | question | reference forecasts as q10/q50/q90 or p):",
    ]
    lines += [f"{a['q']['id']} | {a['text']} | {_reference_text(a['references'])}" for a in asked]
    return "\n".join(lines)


# ── 7. the model call and the validation ─────────────────────────────────────────────────────────
def _finite(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if math.isfinite(f) else None


def validate_answers(reply: Any, asked: list) -> tuple:
    """``(answers, findings)``: ``{question id: answer}`` when EVERY asked question has exactly one valid answer and
    nothing else was returned — otherwise ``(None, findings)``. Never a partial set."""
    findings: list = []
    rows = reply.get("answers") if isinstance(reply, Mapping) else None
    if not isinstance(rows, list):
        return None, ["the reply is not an object with an 'answers' list"]
    by_id = {a["q"]["id"]: a["q"] for a in asked}
    out: dict = {}
    for row in rows:
        qid = row.get("id") if isinstance(row, Mapping) else None
        q = by_id.get(qid)
        if q is None:
            findings.append(f"{qid!r}: not a question that was asked")
            continue
        if qid in out:
            findings.append(f"{qid}: answered more than once")
            continue
        lo, hi = q["bounds"]
        if q["answer"] == REG.PROBABILITY:
            p = _finite(row.get("probability"))
            if p is None or not (PROB_MIN <= p <= PROB_MAX) or any(k in row for k in QUANTILE_KEYS):
                findings.append(f"{qid}: needs one 'probability' from {PROB_MIN} to {PROB_MAX} and no quantiles")
                continue
            out[qid] = {"probability": round(p, 4)}
            continue
        qs = [_finite(row.get(k)) for k in QUANTILE_KEYS]
        if any(v is None for v in qs) or "probability" in row:
            findings.append(f"{qid}: needs numeric q10, q50 and q90 and no probability")
        elif not (qs[0] <= qs[1] <= qs[2]) or not qs[0] < qs[2]:
            findings.append(f"{qid}: needs q10 <= q50 <= q90 with q10 below q90")
        elif qs[0] < lo or qs[2] > hi:
            findings.append(f"{qid}: quantiles must lie between {lo:g} and {hi:g}")
        else:
            out[qid] = {k: round(v, 4) for k, v in zip(QUANTILE_KEYS, qs)}
    findings += [f"{qid}: not answered" for qid in by_id if qid not in out and not any(f.startswith(qid + ":") for f in findings)]
    return (out, []) if not findings else (None, findings)


def generate(invoke: Callable, user: str, correction: str = "") -> tuple:
    """``(parsed reply or None, usage, resolved model id)`` from ONE model call."""
    from ai.structured_json import parse_json_span

    msg = user + ("\n\nYour previous reply was refused:\n" + correction if correction else "")
    body = {"model": MODEL, "max_tokens": MAX_TOKENS, "system": SYSTEM_PROMPT, "messages": [{"role": "user", "content": msg}]}
    resp = invoke(body, model_name=MODEL) or {}
    text = next((b["text"] for b in resp.get("content") or [] if isinstance(b, dict) and isinstance(b.get("text"), str)), "")
    parsed = parse_json_span(text, "{")
    return (parsed if isinstance(parsed, dict) else None), dict(resp.get("usage") or {}), str(resp.get("model") or "")


def model_identity(reported: str = "") -> dict:
    """The model the round ran on: the route's name, the Bedrock id it resolves to, and what the reply reported."""
    try:
        from ai import bedrock_client

        resolved = bedrock_client.resolve_model_id(MODEL)
    except Exception:  # noqa: BLE001 — identity is recorded as far as it can be read
        resolved = ""
    return {"route": ROUTE, "name": MODEL, "id": resolved, "reported": reported}


def cost_of(usages: list) -> dict:
    try:
        from ai import bedrock_client

        model_id = bedrock_client.resolve_model_id(MODEL)
        usd = sum(bedrock_client.estimate_cost_usd(u, model_id) for u in usages)
    except Exception:  # noqa: BLE001 — cost is metadata
        usd = 0.0
    return {
        "calls": len(usages),
        "input_tokens": sum(int(u.get("input_tokens", 0) or 0) for u in usages),
        "output_tokens": sum(int(u.get("output_tokens", 0) or 0) for u in usages),
        "cost_usd": round(usd, 6),
    }


# ── 8. the rows ──────────────────────────────────────────────────────────────────────────────────
def question_row(
    round_day: str, a: Mapping, answer: Mapping, common: Mapping, nonce: Callable = lambda: secrets.token_hex(POL.NONCE_BYTES)
) -> dict:
    q, t = a["q"], a["q"]["target"]
    window_end = REF.day(round_day, t["last_day"])
    regime_id, _floor = REF.regime_of(q["metric"], REF.day(round_day, -1))
    frozen = {
        "method_version": POL.METHOD_VERSION,
        "registry_version": REG.REGISTRY_VERSION,
        "round_id": round_day,
        "forecaster_id": FORECASTER_ID,
        "question_id": q["id"],
        "question": a["text"],
        "family": q["family"],
        "primary": q["primary"],
        "metric": q["metric"],
        "source": q["source"],
        "unit": q["unit"],
        "horizon": q["horizon"],
        "target": {
            "kind": t["kind"],
            "window_start": REF.day(round_day, t["first_day"]),
            "window_end": window_end,
            "min_days": t["min_days"],
            "line": a["terms"]["line"],
            "baseline": a["terms"]["baseline"],
        },
        "answer_type": q["answer"],
        "answer": dict(answer),
        "threshold": a["terms"]["threshold"],
        "references": a["references"],
        "references_shown": True,
        "designated_reference": q["designated_reference"],
        "resolution_rule": q["resolution_rule"],
        "void_rule": q["void_rule"],
        "resolves_from": REF.day(window_end, q["settle_days"]),
        "void_from": REF.day(window_end, q["grace_days"]),
        "contamination": q["contamination"],
        "blinded": q["blinded"],
        "completeness": q.get("completeness"),
        "availability": q.get("availability"),
        "regime_id": regime_id,
        **common,
    }
    if q["blinded"]:
        frozen["commitment_nonce"] = nonce()
        frozen["commitment"] = {
            "sha256": POL.commitment_sha256(round_day, q["id"], frozen["answer"], frozen["references"], frozen["commitment_nonce"]),
            "scheme": POL.COMMITMENT_SCHEME,
        }
    return {
        "pk": POL.PARTITION_PK,
        "sk": POL.question_sk(round_day, q["id"]),
        **frozen,
        "row_sha256": canonical_sha256(frozen),
        "status": POL.OPEN,
    }


def build_round(round_day: str, items: list, asked: list, not_asked: dict, answers: Mapping, meta: Mapping) -> dict:
    """The round row — the complete frozen record: the evidence, every question row, the hashes, the model."""
    evidence_sha = canonical_sha256(items)
    families = sorted({s for it in items for s in it["sources"]})
    provenance = NP.stamp(families, producer=PRODUCER)
    common = {
        "filed_at": meta["filed_at"],
        "filed_on": round_day,
        "data_through": REF.day(round_day, -1),
        "evidence_sha256": evidence_sha,
        "evidence_view": EVIDENCE_PROVIDER,
        "model": meta["model"],
        "prompt_version": PROMPT_VERSION,
        "prompt_sha256": prompt_sha256(),
        "shakedown": bool(meta.get("shakedown", False)),
    }
    rows = [question_row(round_day, a, answers[a["q"]["id"]], common) for a in asked]
    return {
        "pk": POL.PARTITION_PK,
        "sk": POL.round_sk(round_day),
        "record": "round",
        "status": "filed",
        "method_version": POL.METHOD_VERSION,
        "registry_version": REG.REGISTRY_VERSION,
        "registry_sha256": REG.registry_sha256(),
        "round_id": round_day,
        "forecaster_id": FORECASTER_ID,
        **common,
        "evidence": items,
        "questions": rows,
        "not_asked": dict(not_asked),
        "round_sha256": canonical_sha256(sorted(r["row_sha256"] for r in rows)),
        "usage": meta.get("cost") or {},
        NP.PROVENANCE_KEY: provenance,
    }


def not_filed_row(round_day: str, reason: str, findings: list, meta: Mapping, status: str = "not_filed") -> dict:
    """A round day with no filed round, recorded once and never tried again: ``not_filed`` (the model was asked and did
    not validly answer) or ``missed`` (refused before the model was called: the budget stop or the allowance)."""
    return {
        "pk": POL.PARTITION_PK,
        "sk": POL.round_sk(round_day),
        "record": "round",
        "status": status,
        "reason": reason,
        "findings": [str(f)[:200] for f in findings[:30]],
        "method_version": POL.METHOD_VERSION,
        "registry_version": REG.REGISTRY_VERSION,
        "round_id": round_day,
        "filed_at": meta["filed_at"],
        "model": meta["model"],
        "prompt_version": PROMPT_VERSION,
        "usage": meta.get("cost") or {},
    }


def put_new(table: Any, item: dict) -> bool:
    """Create-only: a filed row is written once and can never be overwritten by this producer."""
    try:
        table.put_item(Item=floats_to_decimal(item), ConditionExpression="attribute_not_exists(sk)")
        return True
    except Exception as e:  # noqa: BLE001 — ConditionalCheckFailed (already filed) or a transport error
        logger.info("[structured_round] not written %s: %s", item.get("sk"), type(e).__name__)
        return False


def claim_round(table: Any, round_day: str, at_iso: str) -> bool:
    """Create-only: True for the ONE run that may call the model for ``round_day``. False when another run holds the
    claim — or when the write failed, which also stops this run (fail closed: no claim, no call)."""
    return put_new(
        table,
        {
            "pk": POL.PARTITION_PK,
            "sk": POL.claim_sk(round_day),
            "record": "claim",
            "round_id": round_day,
            "claimed_at": at_iso,
            "method_version": POL.METHOD_VERSION,
        },
    )


def restore_missing_rows(table: Any, round_row: Mapping) -> int:
    """Re-create (create-only) any question row a filed round's own frozen copy holds and the partition lacks."""
    return sum(1 for r in round_row.get("questions") or [] if put_new(table, dict(r)))


# ── 3. the allowance, and the default readings ───────────────────────────────────────────────────
#: Held back for the round about to run: two calls (the answer and one correction) at the measured cost of one.
ROUND_RESERVE_USD = 0.10


def month_spend(table: Any, today: str) -> float:
    """The model cost recorded on this calendar month's round rows (filed, not filed or shakedown alike)."""
    kwargs = {
        "KeyConditionExpression": "pk = :pk AND begins_with(sk, :p)",
        "ExpressionAttributeValues": {":pk": POL.PARTITION_PK, ":p": POL.round_sk(today[:7])},
    }
    total = 0.0
    while True:
        resp = table.query(**kwargs)
        total += sum(float((i.get("usage") or {}).get("cost_usd") or 0) for i in resp.get("Items", []) if POL.is_round_sk(i.get("sk")))
        if "LastEvaluatedKey" not in resp:
            return total
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def allowance_spent(table: Any, today: str) -> bool:
    """True when this round could take the month past ``MONTHLY_ALLOWANCE_USD``. An unreadable spend refuses the
    round (fail closed): the allowance is a ceiling, not a hope."""
    try:
        return month_spend(table, today) + ROUND_RESERVE_USD > POL.MONTHLY_ALLOWANCE_USD
    except Exception as e:  # noqa: BLE001
        logger.warning("[structured_round] month spend unreadable (%s) — round refused", type(e).__name__)
        return True


def complete_food_days(table: Any, metric: str, start: str, end: str) -> Optional[list]:
    """``[(day, value)]`` for a food-log metric over COMPLETE food days only — the read behind every use of a
    nutrition question: its threshold, its references and its resolution. A thin call: the shared rule
    (``health.nutrition_logging.complete_logs``, PR #6406) decides from each row alone; a partial day, a missing day
    and a row whose completeness is unknown (no import stamp) are no reading. None on a read error or before the rule
    is in place (``nutrition_ready``)."""
    try:
        from health import nutrition_logging as NL

        from coach import metric_trailing_series as MTS

        if not nutrition_ready():
            return None
        rows = NL.complete_logs(MTS.source_items(table, POL.USER_ID, "macrofactor", start, end))
        return sorted((NL.row_date(r)[:10], float(r[metric])) for r in rows if r.get(metric) is not None)
    except Exception as e:  # noqa: BLE001 — the rule is absent or the read failed: no reading, never a guess
        logger.info("[structured_round] complete food days unavailable for %s: %s", metric, type(e).__name__)
        return None


def default_readings(table: Any) -> Callable:
    """The production reader: the grader's own series read for every metric, and ``complete_food_days`` for a
    food-log metric."""
    from coach import metric_trailing_series as MTS

    def read(metric: str, start: str, end: str) -> Optional[list]:
        if metric in NUTRITION_METRICS:
            return complete_food_days(table, metric, start, end)
        return MTS.window_readings(table, POL.USER_ID, metric, start, end)

    return read


#: The runtime switch's name as a literal in the module that reads it, so the grant lockstep can check it against the
#: host role (#2824); ``tests/test_structured_cutover_6408.py`` pins it equal to ``POL.SWITCH_PARAM``.
SWITCH_PARAM = "/life-platform/structured-predictions"


# ── 1. the switches ──────────────────────────────────────────────────────────────────────────────
def runtime_switch_on(get_parameter: Optional[Callable] = None) -> bool:
    """True only when SSM ``SWITCH_PARAM`` reads ``on``. Absent, unreadable or anything else is OFF."""
    try:
        if get_parameter is None:
            import boto3

            get_parameter = boto3.client("ssm", region_name="us-west-2").get_parameter
        value = str(((get_parameter(Name=SWITCH_PARAM) or {}).get("Parameter") or {}).get("Value") or "")
        return value.strip() == "on"
    except Exception as e:  # noqa: BLE001 — an unreadable switch is off
        logger.info("[structured_round] switch unreadable (%s) — off", type(e).__name__)
        return False


def partition_classified() -> bool:
    """True when ``phase_taxonomy`` classifies the partition CROSS_PHASE (owner decision 2026-11-29: a restart alone
    never voids a filed prediction; only resolution, void and erratum touch one). Any other class, or none, and
    nothing can be filed."""
    try:
        from experiment import phase_taxonomy

        return phase_taxonomy.classify(POL.PARTITION_PK, POL.round_sk("2027-01-04")) == phase_taxonomy.CROSS_PHASE
    except Exception:  # noqa: BLE001 — unclassified (KeyError) or unreadable: not writable
        return False


# ── the run ──────────────────────────────────────────────────────────────────────────────────────
def prepare(round_day: str, readings: Callable) -> dict:
    """Everything a round is before the model is called: evidence, questions, references, the prompt. No write."""
    items = public_eligible_evidence(round_day, readings)
    start = REF.day(round_day, -READ_DAYS)
    by_metric: dict = {}
    eligible = set(BPOL.eligible_metrics())
    for metric in sorted({q["metric"] for q in REG.QUESTIONS}):
        rows = readings(metric, start, REF.day(round_day, -1)) if metric in eligible else None
        by_metric[metric] = None if rows is None else {str(d)[:10]: float(v) for d, v in rows}
    asked, not_asked = build_questions(round_day, by_metric)
    families = sorted({s for it in items for s in it["sources"]} | {s for a in asked for s in BPOL.metric_sources(a["q"]["metric"]) or []})
    return {
        "items": items,
        "asked": asked,
        "not_asked": not_asked,
        "user": user_prompt(round_day, items, asked),
        "publishable": NP.is_publishable(NP.stamp(families, producer=PRODUCER)),
    }


def answer(prep: Mapping, invoke: Callable) -> dict:
    """The model's validated answers for a prepared round: at most two calls (the second only after a refusal)."""
    usages: list = []
    findings: list = []
    reported = ""
    for attempt in range(2):
        reply, usage, reported = generate(invoke, prep["user"], "\n".join(findings[:20]) if attempt else "")
        usages.append(usage)
        answers, findings = validate_answers(reply, prep["asked"])
        if answers is not None:
            return {"answers": answers, "usages": usages, "reported": reported, "findings": []}
    return {"answers": None, "usages": usages, "reported": reported, "findings": findings}


def run(
    table: Any,
    *,
    today: str,
    persist: bool = True,
    shakedown: bool = False,
    invoke: Optional[Callable] = None,
    readings: Optional[Callable] = None,
    allow: Optional[Callable] = None,
    switch: Callable = runtime_switch_on,
    classified: Callable = partition_classified,
) -> dict:
    """The weekly round. Never raises. A dry run (``persist=False``) ignores the switches and writes nothing."""
    try:
        if persist:
            if not POL.ROUND_LIVE:
                return {"status": "off", "reason": "committed_switch_off"}
            if not switch():
                return {"status": "off", "reason": "runtime_switch_off"}
            if not classified():
                return {"status": "off", "reason": "partition_unclassified"}
            if datetime.strptime(today, "%Y-%m-%d").weekday() != ROUND_WEEKDAY:
                return {"status": "refused", "reason": "not_the_round_day"}
            have = table.get_item(Key={"pk": POL.PARTITION_PK, "sk": POL.round_sk(today)}).get("Item")
            if have:  # a round day is decided once: no second model call, only the repair of a filed round's own rows
                return {"status": "exists", "round_id": today, "restored": restore_missing_rows(table, have)}
            if allow is None:
                from ai import budget_guard

                allow = budget_guard.allow
            why = "budget_hard_stop" if not allow(BUDGET_FEATURE) else "monthly_allowance" if allowance_spent(table, today) else ""
            if why:  # a missed round: recorded on the day, never filed later
                put_new(table, not_filed_row(today, why, [], {"filed_at": datetime.now(timezone.utc).isoformat(), "model": {}}, "missed"))
                return {"status": "missed", "reason": why, "round_id": today}
        if readings is None:
            readings = default_readings(table)
        if invoke is None:
            from ai import bedrock_client

            invoke = bedrock_client.invoke
        prep = prepare(today, readings)
        if not prep["publishable"]:
            return {"status": "refused", "reason": "inputs_not_publishable"}
        if not prep["asked"]:
            return {"status": "held", "reason": "no_question_askable", "not_asked": prep["not_asked"]}
        if persist and not claim_round(table, today, datetime.now(timezone.utc).isoformat()):
            return {"status": "exists", "round_id": today, "reason": "round_claimed", "restored": 0}
        got = answer(prep, invoke)
        meta: dict = {
            "filed_at": datetime.now(timezone.utc).isoformat(),
            "model": model_identity(got["reported"]),
            "cost": cost_of(got["usages"]),
            "shakedown": shakedown,
        }
        if got["answers"] is None:
            if persist:
                put_new(table, not_filed_row(today, "answers_invalid", got["findings"], meta))
            return {"status": "not_filed", "reason": "answers_invalid", "findings": len(got["findings"]), **meta["cost"]}
        round_row = build_round(today, prep["items"], prep["asked"], prep["not_asked"], got["answers"], meta)
        out = {
            "status": "filed" if persist else "dry_run",
            "round_id": today,
            "asked": len(prep["asked"]),
            "not_asked": prep["not_asked"],
            "round_sha256": round_row["round_sha256"],
            **meta["cost"],
        }
        if not persist:
            out["round"] = round_row
            return out
        if not put_new(table, round_row):  # another run filed first: its answers stand, these are discarded
            return {"status": "exists", "round_id": today, "restored": 0}
        out["rows_written"] = restore_missing_rows(table, round_row)
        logger.info("[structured_round] %s filed: %d questions, %d not asked", today, out["asked"], len(prep["not_asked"]))
        return out
    except Exception as e:  # noqa: BLE001
        logger.warning("[structured_round] run failed: %s", e, exc_info=True)
        return {"status": "error", "error": str(e)[:300]}
