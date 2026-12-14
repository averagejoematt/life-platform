"""site_api_structured.py — the public read of the structured prediction record (method 2, #6408).

No route of its own (the approved page proposal: no new route). ``/api/calibration`` carries ``method_2`` =
``calibration_block(table)`` and ``/api/ledger_export`` labels every method 1 item ``method_version: "1"`` — BOTH only
while ``structured_prediction_policy.PUBLIC_LIVE`` is True; while it is False neither response changes by one byte and
nothing here reads the table (``{"state": "off"}``).

SEALING IS APPLIED HERE AS WELL AS AT THE TABLE. In the Site API ``table`` is the ``PublicationTable`` read door,
which already replaces every row of the partition with its ``public_view``. This function calls ``public_view`` again
on whatever it is handed: a caller that passed a raw table by mistake still serves an allowlisted view, and a row that
is already a public view passes through unchanged (the allowlist is idempotent).

What a reader gets: each round's header and, per question, either the full prediction (filed in the open: that is
what makes it pre-registered) or — for a sealed question — the question, its dates and its commitment hash only. The
answer, the references and the nonce appear when the question resolves, and the commitment can then be recomputed from
this payload alone (``structured_prediction_policy.verify_commitment``).
"""

from __future__ import annotations

import logging
from typing import Any

from common import structured_prediction_policy as POL

logger = logging.getLogger(__name__)

MAX_PAGES = 20


def public_record(table: Any) -> dict:
    """``{"state", "method_version", "rounds": [...], "questions": [...], "errata": [...]}`` — the public method 2
    record, newest round first; ``{"state": "off"}`` while the public switch is off."""
    if not POL.PUBLIC_LIVE:
        return {"state": "off"}
    kwargs = {
        "KeyConditionExpression": "pk = :pk AND begins_with(sk, :p)",
        "ExpressionAttributeValues": {":pk": POL.PARTITION_PK, ":p": POL.ROUND_SK_PREFIX},
    }
    rows: list = []
    for _ in range(MAX_PAGES):
        resp = table.query(**kwargs)
        rows += resp.get("Items", [])
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    from common.numeric import decimals_to_float  # a public payload is JSON: DynamoDB numbers leave as floats

    seen = [decimals_to_float(v) for v in (_view(r) for r in rows) if v]
    out: dict = {"state": "ok", "method_version": POL.METHOD_VERSION, "rounds": [], "questions": [], "errata": []}
    for v in seen:
        key = "errata" if "fault" in v else "questions" if "question_id" in v else "rounds"
        out[key].append(v)
    out["rounds"].sort(key=lambda r: str(r.get("round_id")), reverse=True)
    out["questions"].sort(key=lambda r: (str(r.get("round_id")), str(r.get("question_id"))), reverse=True)
    return out


def _view(row: Any) -> Any:
    """``public_view`` of a stored row; a row that is already a public view (no sort key: the table door made it) is
    re-cut by the same allowlists, sealed unless it is provably releasable."""
    if not isinstance(row, dict):
        return None
    if row.get("sk"):
        return POL.public_view(row)
    if "fault" in row:
        return {k: row[k] for k in POL.PUBLIC_ERRATUM_FIELDS if k in row}
    if "question_id" in row:
        fields = POL.PUBLIC_SEALED_FIELDS if POL.is_sealed(row) else POL.PUBLIC_QUESTION_FIELDS
        return {k: row[k] for k in fields if k in row}
    out = {k: row[k] for k in POL.PUBLIC_ROUND_FIELDS if k in row}
    out["questions"] = [v for v in (_view(q) for q in row.get("questions") or []) if v]
    return out


# ── the /api/calibration block: counts first, a result only from 12 scored rounds ───────────────────────────────
#: The reader's names for the question groups and the references (the approved page proposal, section B). Words only.
GROUPS = (
    ("recovery_daily", "Recovery, each day"),
    ("sleep_daily", "Sleep, each night"),
    ("weekly", "Weekly questions"),
)
REFERENCE_WORDS = {
    "ewma_v1": "the platform's forecast engine",
    "trailing_history": "the trailing history",
    "nothing_changes": "nothing changes",
    "last_change_repeats": "last week's change repeats",
    "zero_change": "zero change",
}
#: The designated reference of each primary family, as an exploratory sentence names it.
_FAMILY_WORDS = {"recovery_daily": "Recovery, each day", "sleep_daily": "Sleep, each night"}
_POSSESSIVE = {"ewma_v1": "the forecast engine's", "trailing_history": "the trailing history's"}

#: The method 1 disclosure figures (wording approved 2026-11-29 and 2026-12-11), computed read-only from the stored
#: ledger by ``scripts/build_method1_disclosure_figures.py --write`` and committed with their as-of date. Owner
#: decision 7 (2026-12-11): they are committed BEFORE the public switch and served only once ``PUBLIC_LIVE`` is on;
#: re-run the command on publication day to refresh them. ``tests/test_structured_cutover_6408.py`` refuses
#: ``PUBLIC_LIVE`` without them; ``tests/test_method1_disclosure_figures_6408.py`` pins their shape to the command's.
METHOD_1_FIGURES = {
    "as_of": "2026-12-11",
    "number_calls": 65,
    "repeating_engine": 55,
    "ever_graded": 217,
    "removed": 114,
    "removed_wrong": 76,
    "removed_right": 38,
    "first_pct": 44,
    "now_n": 103,
    "now_pct": 54,
}
_M1_KEYS = (
    "as_of",
    "number_calls",
    "repeating_engine",
    "ever_graded",
    "removed",
    "removed_wrong",
    "removed_right",
    "first_pct",
    "now_n",
    "now_pct",
)


def _group_of(family: str) -> str:
    return family if family in ("recovery_daily", "sleep_daily") else "weekly"


def _signed_pct(v: float) -> str:
    return ("+" if v > 0 else "\u2212" if v < 0 else "") + f"{abs(v):.0f}%"


def exploratory_words(family: str, reference: str, result: dict) -> str:
    """The ONE form of words a primary family's result may take from 12 scored rounds (the proposal, section B): the
    change in the forecaster's mean loss against the designated reference's, and its interval. Never better, worse,
    the same, or "no difference"."""
    change = -100.0 * float(result["skill"])  # skill = 1 - f/r, so the loss change is -skill
    lo, hi = -100.0 * float(result["hi"]), -100.0 * float(result["lo"])
    way = "lower" if change < 0 else "higher"
    r = int(result["rounds"])
    return (
        f"Exploratory. {_FAMILY_WORDS.get(family, family)}: in {r} weekly rounds the forecaster's loss was {abs(change):.0f}% "
        f"{way} than {_POSSESSIVE.get(reference, REFERENCE_WORDS.get(reference, reference))} ({_signed_pct(lo)} to "
        f"{_signed_pct(hi)}, treating rounds as independent, which they are only roughly). This is a description of {r} "
        "weeks for one person, not a test. It does not show that the forecaster is better, worse or the same."
    )


def _counts(questions: list) -> list:
    out = []
    for key, label in GROUPS:
        rows = [q for q in questions if _group_of(str(q.get("family"))) == key and q.get("shakedown") is False]
        resolved = [q for q in rows if q.get("status") == POL.RESOLVED]
        quantile = [q for q in resolved if "covered" in ((q.get("resolution") or {}).get("score") or {})]
        out.append(
            {
                "group": key,
                "label": label,
                "resolved": len(resolved),
                "void": sum(1 for q in rows if q.get("status") == POL.VOID),
                "covered": sum(1 for q in quantile if q["resolution"]["score"]["covered"] is True),
                "coverage_of": len(quantile),
            }
        )
    return out


def _families(questions: list) -> tuple:
    """``(segment, [family result])`` over the NEWEST segment only (a change of model or prompt starts a new count)."""
    from coach import structured_registry as REG, structured_scoring as SC

    scored = SC.scored_rows(questions)
    if not scored:
        return None, [{"family": f, "evidence": SC.TOO_EARLY, "rounds": 0} for f in REG.PRIMARY_FAMILIES]
    newest = max(scored, key=lambda r: str(r.get("round_id")))
    seg = SC.segment_of(newest)
    rows = [r for r in scored if SC.segment_of(r) == seg]
    out = []
    for family in REG.PRIMARY_FAMILIES:
        fam = [r for r in rows if r.get("family") == family]
        rounds = len({r.get("round_id") for r in fam})
        entry: dict = {"family": family, "rounds": rounds, "reference": fam[0].get("designated_reference") if fam else None}
        result = None
        if rounds >= SC.MIN_ROUNDS_FOR_REPORT:
            pairs = SC.family_pairs(fam, family)
            result = SC.block_bootstrap_skill(pairs)
            sens = SC.block_bootstrap_skill(pairs, block_rounds=2)
            if sens:
                entry["sensitivity"] = {k: sens[k] for k in ("lo", "hi", "block_rounds")}
        entry["evidence"] = SC.evidence_level(result, rounds=rounds)
        if entry["evidence"] == SC.EXPLORATORY and result:
            entry.update({k: result[k] for k in ("skill", "lo", "hi", "rounds", "n")})
            entry["words"] = exploratory_words(family, entry["reference"], result)
        elif entry["evidence"] == SC.UNDEFINED:
            entry["words"] = f"{_FAMILY_WORDS.get(family, family)}: not computable (the reference's loss was zero)."
        out.append(entry)
    return {"method_version": seg[0], "registry_version": seg[1], "prompt_version": seg[2], "model_id": seg[3]}, out


def calibration_entry(table: Any) -> dict:
    """What ``/api/calibration`` merges into its payload: ``{}`` while ``PUBLIC_LIVE`` is off (no read, no key, the
    response unchanged), else ``{"method_2": calibration_block(table)}``. A failure is stated, never a partial block."""
    if not POL.PUBLIC_LIVE:
        return {}
    try:
        return {"method_2": calibration_block(table)}
    except Exception as e:  # noqa: BLE001 — the method 1 payload stands; method 2 says it is unavailable
        logger.error("[calibration] method 2 block unavailable: %s", type(e).__name__)
        return {"method_2": {"state": "unavailable"}}


def with_method_2(resp: Any, table: Any) -> Any:
    """``/api/calibration``'s response with ``method_2`` added to its JSON body — ONLY while ``PUBLIC_LIVE`` is on and
    the response is a 200. Off, the response object is returned as it came (not re-encoded: byte-identical)."""
    if not POL.PUBLIC_LIVE or not isinstance(resp, dict) or resp.get("statusCode") != 200:
        return resp
    import json

    try:
        body = json.loads(resp["body"])
    except Exception:  # noqa: BLE001 — not a JSON object: served as it came
        return resp
    if not isinstance(body, dict):
        return resp
    body.update(calibration_entry(table))
    return {**resp, "body": json.dumps(body)}


def ledger_label(item: dict) -> dict:
    """``/api/ledger_export``'s read-time version label: every item there is a method 1 call (method 2 rows are never
    ``PREDICTION#`` rows), labelled ``"1"`` once the method 2 record is public; unchanged while it is off."""
    if POL.PUBLIC_LIVE and isinstance(item, dict):
        item["method_version"] = POL.method_version_of(item)
    return item


def calibration_block(table: Any) -> dict:
    """``/api/calibration``'s ``method_2``: counts, voids and coverage per group; scored, filed, missed and shakedown
    rounds; how many questions are sealed now; and, per primary family, its evidence label (``too_early`` until 12
    scored rounds, then ``exploratory`` with the measured change and its interval, or ``undefined``). Every figure is
    computed here from the allowlisted public views, so the page carries numbers and never derives one. Off: nothing
    is read."""
    rec = public_record(table)
    if rec.get("state") != "ok":
        return {"state": "off"}
    from coach import structured_registry as REG, structured_scoring as SC

    rounds, questions = rec["rounds"], rec["questions"]
    real = [r for r in rounds if r.get("shakedown") is False]
    segment, families = _families(questions)
    filed = sorted((r for r in real if r.get("status") == "filed"), key=lambda r: str(r.get("round_id")))
    return {
        "state": "ok",
        "method_version": POL.METHOD_VERSION,
        "registry_version": REG.REGISTRY_VERSION,
        "since": filed[0]["round_id"] if filed else None,
        "questions_per_round": len(REG.QUESTIONS),
        "rounds": {
            "filed": len(filed),
            "scored": SC.scored_rounds(questions),
            "missed": sum(1 for r in real if r.get("status") in ("missed", "not_filed")),
            "shakedown": sum(1 for r in rounds if r.get("shakedown") is True),
            "needed_for_report": SC.MIN_ROUNDS_FOR_REPORT,
        },
        "groups": _counts(questions),
        "sealed_now": sum(1 for q in questions if q.get("blinded") is True and POL.is_sealed(q)),
        "families": families,
        "segment": segment,
        "references": [{"label": label, "references": refs} for label, refs in _reference_table(REG)],
        "record": rec,
        "method_1": method_1_block(),
    }


#: The proposal's reference table (section B): one line per kind of question.
_KIND_WORDS = {
    "recovery_daily": "Recovery, each day",
    "sleep_daily": "Sleep, each night",
    "recovery_weekly_mean": "Recovery and sleep, weekly mean",
    "sleep_weekly_mean": "Recovery and sleep, weekly mean",
    "weight_weekly_change": "Weight, weekly change",
    "behaviour_probability": "Protein, lifting days",
}


def _reference_words(name: str, daily: bool) -> str:
    if name == "trailing_history":
        return "the last 28 days" if daily else "the last 8 weeks"  # structured_references DAILY_/WEEKLY_HISTORY_DAYS
    return REFERENCE_WORDS.get(name, name)


def _reference_table(REG) -> list:
    """``[(label, [reference words])]``: each kind of question with its applicable references, the designated one
    first, from the registry (so a registry change is a page change)."""
    seen: dict = {}
    for q in REG.QUESTIONS:
        label = _KIND_WORDS.get(q["family"], q["family"])
        if label in seen:
            continue
        refs = [q["designated_reference"]] + [r for r in q["applicable_references"] if r != q["designated_reference"]]
        seen[label] = [_reference_words(r, q["target"]["kind"] == REG.DAILY_LEVEL) for r in refs]
    return list(seen.items())


def method_1_block() -> dict:
    """The earlier experiment's two disclosures, as figures (the page writes the approved sentences around them)."""
    figs = METHOD_1_FIGURES
    if not isinstance(figs, dict) or any(figs.get(k) is None for k in _M1_KEYS):
        return {"state": "figures_pending"}
    return {"state": "ok", **{k: figs[k] for k in _M1_KEYS}}
