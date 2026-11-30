"""site_api_structured.py — the public read of the structured prediction record (method 2, #6408). NOT ROUTED.

The one function the method 2 presentation will read through, built before the pages so that its sealing can be tested
end to end now. It is in no route table, and while ``structured_prediction_policy.PUBLIC_LIVE`` is False it answers
``{"state": "off"}`` without reading anything.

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

from typing import Any

from common import structured_prediction_policy as POL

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
    seen = [v for v in (_view(r) for r in rows) if v]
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
