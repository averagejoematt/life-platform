"""Structured predictions, method version 2: identity, switches, the version label and the owner view (#6408).

THE QUESTION (owner decision 2026-11-29). "Does AI provide additional predictive value beyond appropriate statistical
reference forecasts?" One forecaster answers a fixed list of dated questions once a week with numbers; the references
answer the same questions from the same readings; both are frozen on the row at filing; the existing daily evaluator
resolves each row from the reading. Coach-versus-coach ranking is not what this record measures.

WHERE THE ROWS LIVE. A partition of their own, with a sort-key family of their own:

  ``USER#matthew#SOURCE#structured_predictions`` / ``ROUND#<round day>``                      the round (evidence, hash, model)
  ``USER#matthew#SOURCE#structured_predictions`` / ``ROUND#<round day>#Q#<question id>``      one answer per question
  ``USER#matthew#SOURCE#structured_predictions`` / ``ROUND#<round day>#Q#<id>#ERRATUM#<ts>``  a data or code fault, appended

Never a ``COACH#<id>`` partition and never a ``PREDICTION#`` sort key. That is how the two records stay apart by
construction: every method 1 reader (the coach record, the calibration producers, the ledger routes, the MCP ledger
tools, the nudge, the summarizer) queries ``COACH#<id>`` / ``PREDICTION#`` and so cannot return a method 2 row, and
nothing can add one into a method 1 total. A reader of this partition is written on purpose, through ``owner_view``.

THE VERSION BOUNDARY. A method 2 row carries ``method_version`` at filing. A method 1 row was never stamped and is
never rewritten: its version is a READ-TIME label (``method_version_of``: no stamp means "1"). No stored method 1 row
is edited, re-graded, voided or pooled by this change.

THE SWITCHES (both ship off; nothing is scheduled):
  * ``ROUND_LIVE`` — committed. False: the producer files nothing and the evaluator does not read this partition.
  * ``SWITCH_PARAM`` — the runtime switch (SSM). Only the value ``on`` files; absent, unreadable or anything else is
    off. The parameter is not created by this change and no role is granted a read of it.
A third lock is structural: the partition has no ``phase_taxonomy`` class yet (it lands with its ``docs/SCHEMA.md``
row), and the producer refuses to write into an unclassified partition.

WHEN A PREDICTION BECOMES PUBLIC (proposed; the owner's final approval is still needed, and ``PUBLIC_LIVE`` is off).
  * a question that is not blinded: at filing — question, answer, references, rules and hashes. Being readable before
    the outcome is what makes it pre-registered;
  * a blinded question: at filing only its commitment (``row_sha256``, salted by a nonce kept on the row), the question
    and its dates; the answer, the references and the nonce at resolution or void, when anyone can check the hash.
``public_view`` is that rule as an explicit allowlist of fields — a row is never served by removing fields from it.
While ``PUBLIC_LIVE`` is False it returns None for every row. The Site API's one read door
(``web.narrative_publication.PublicationTable``) passes every row of this partition through it.

OWNER BLINDING. A question whose outcome the owner controls directly (``contamination == "direct"``) is filed with
``blinded: true``. Until it resolves or is voided, ``owner_view`` removes the forecaster's answer and the references'
answers from the row, leaving the question (which is registry content he has approved), the dates and the row's
hash. Every owner-facing reader of this partition must go through it; ``tests/test_structured_predictions_6408.py``
holds the reader set.
"""

from __future__ import annotations

from typing import Any, Mapping

#: The committed switch. Turning it on is the owner's act (one reviewed line) after he has approved the final
#: registry, the evidence rules and the public presentation. ``tests/test_structured_predictions_6408.py`` pins it off.
ROUND_LIVE = False
#: The runtime switch (fail closed; only "on" files). Not created by this change.
SWITCH_PARAM = "/life-platform/structured-predictions"

METHOD_VERSION = "2.0"
#: The label a row with no ``method_version`` reads as. Method 1 rows are never stamped in storage.
LEGACY_METHOD_VERSION = "1"

USER_ID = "matthew"
SOURCE_NAME = "structured_predictions"
PARTITION_PK = f"USER#{USER_ID}#SOURCE#{SOURCE_NAME}"
ROUND_SK_PREFIX = "ROUND#"
QUESTION_TAG = "#Q#"
ERRATUM_TAG = "#ERRATUM#"

OPEN = "open"
RESOLVED = "resolved"
VOID = "void"
STATUSES = (OPEN, RESOLVED, VOID)

#: Behavioural-contamination classes: how far the owner's own choices decide the outcome.
NONE, INDIRECT, DIRECT = "none", "indirect", "direct"
CONTAMINATION_LEVELS = (NONE, INDIRECT, DIRECT)

#: What ``owner_view`` removes from an open blinded row.
BLINDED_FIELDS = ("answer", "references", "commitment_nonce")
BLINDED_NOTE = "hidden from the owner until this question resolves"


#: The committed public switch. False: ``public_view`` returns None for every row of the partition. Turning it on is
#: the owner's act, after the public presentation is approved.
PUBLIC_LIVE = False

#: What a public reader may be given, field by field. A field not named here is never served.
PUBLIC_SEALED_FIELDS = (
    "method_version",
    "registry_version",
    "round_id",
    "question_id",
    "question",
    "family",
    "metric",
    "unit",
    "horizon",
    "answer_type",
    "threshold",
    "designated_reference",
    "resolution_rule",
    "void_rule",
    "resolves_from",
    "void_from",
    "contamination",
    "blinded",
    "filed_at",
    "row_sha256",
    "status",
)
PUBLIC_QUESTION_FIELDS = PUBLIC_SEALED_FIELDS + (
    "target",
    "answer",
    "references",
    "references_shown",
    "commitment_nonce",
    "evidence_sha256",
    "model",
    "prompt_version",
    "prompt_sha256",
    "regime_id",
    "scored",
    "resolution",
    "resolved_at",
)
PUBLIC_ROUND_FIELDS = (
    "method_version",
    "registry_version",
    "registry_sha256",
    "round_id",
    "status",
    "reason",
    "filed_at",
    "data_through",
    "evidence_sha256",
    "model",
    "prompt_version",
    "prompt_sha256",
    "scored",
    "not_asked",
    "round_sha256",
)
PUBLIC_ERRATUM_FIELDS = ("method_version", "round_id", "question_id", "fault", "corrected_value", "original_status", "filed_at")


def is_partition(pk: Any) -> bool:
    return str(pk or "") == PARTITION_PK


def is_sealed(row: Any) -> bool:
    """A blinded question that has not resolved: its answer may reach neither the owner nor the public."""
    return isinstance(row, Mapping) and bool(row.get("blinded")) and row.get("status") == OPEN


def _pick(row: Mapping, fields: tuple) -> dict:
    return {k: row[k] for k in fields if k in row}


def public_view(row: Any, live: Any = None) -> Any:
    """What a public reader may be given for one row of the partition, or None. Built from an allowlist; a sealed
    question yields its commitment and its question only; a round yields its header and its questions' public views
    (never the evidence values); anything unrecognised yields None. ``live`` defaults to ``PUBLIC_LIVE``."""
    if not (PUBLIC_LIVE if live is None else live) or not isinstance(row, Mapping):
        return None
    sk = str(row.get("sk") or "")
    if ERRATUM_TAG in sk:
        return _pick(row, PUBLIC_ERRATUM_FIELDS)
    if is_question_sk(sk) or (not sk and row.get("question_id")):
        return _pick(row, PUBLIC_SEALED_FIELDS if is_sealed(row) else PUBLIC_QUESTION_FIELDS)
    if is_round_sk(sk):
        out = _pick(row, PUBLIC_ROUND_FIELDS)
        out["questions"] = [
            v for v in (public_view({**q, "sk": q.get("sk") or question_sk("", "")}, live) for q in row.get("questions") or []) if v
        ]
        return out
    return None


def public_response(resp: Any, live: Any = None, every_row: bool = False) -> Any:
    """A DynamoDB ``query`` / ``scan`` / ``get_item`` response with every row of this partition replaced by its
    ``public_view`` (dropped when that is None). Rows of other partitions are untouched. ``every_row``: the caller
    asked for this partition by key, so every returned row is one of its rows whatever a projection left on it."""
    if not isinstance(resp, Mapping):
        return resp
    out = dict(resp)
    if isinstance(out.get("Items"), list):
        kept = []
        for it in out["Items"]:
            if every_row or (isinstance(it, Mapping) and is_partition(it.get("pk"))):
                seen = public_view(it, live)
                if seen is not None:
                    kept.append(seen)
            else:
                kept.append(it)
        out["Items"] = kept
        if "Count" in out:
            out["Count"] = len(kept)
    if isinstance(out.get("Item"), Mapping) and (every_row or is_partition(out["Item"].get("pk"))):
        seen = public_view(out["Item"], live)
        if seen is None:
            out.pop("Item")
        else:
            out["Item"] = seen
    return out


def round_sk(round_day: str) -> str:
    return f"{ROUND_SK_PREFIX}{round_day}"


def question_sk(round_day: str, question_id: str) -> str:
    return f"{round_sk(round_day)}{QUESTION_TAG}{question_id}"


def erratum_sk(round_day: str, question_id: str, at_iso: str) -> str:
    return f"{question_sk(round_day, question_id)}{ERRATUM_TAG}{at_iso}"


def is_question_sk(sk: Any) -> bool:
    s = str(sk or "")
    return s.startswith(ROUND_SK_PREFIX) and QUESTION_TAG in s and ERRATUM_TAG not in s


def is_round_sk(sk: Any) -> bool:
    s = str(sk or "")
    return s.startswith(ROUND_SK_PREFIX) and QUESTION_TAG not in s


def method_version_of(row: Any) -> str:
    """The method a prediction row was filed under. A row with no stamp is method 1 (a read-time label: method 1 rows
    are never written to). Never used to pool: a caller splits on this value, it does not sum across it."""
    v = row.get("method_version") if isinstance(row, Mapping) else None
    return str(v) if v not in (None, "") else LEGACY_METHOD_VERSION


def is_method_2(row: Any) -> bool:
    return method_version_of(row) != LEGACY_METHOD_VERSION


def owner_view(row: Any) -> Any:
    """The row as the owner may see it. An open blinded row loses its answer, the references' answers and the nonce of
    its commitment; everything else (and every resolved or void row) is returned unchanged. A round row's embedded
    copy of its questions gets the same treatment. Never mutates its input."""
    if not isinstance(row, Mapping):
        return row
    if isinstance(row.get("questions"), list):
        return {**row, "questions": [owner_view(q) for q in row["questions"]]}
    if not row.get("blinded") or row.get("status") != OPEN:
        return dict(row)
    out = {k: v for k, v in row.items() if k not in BLINDED_FIELDS}
    out["hidden"] = BLINDED_NOTE
    return out


def owner_rows(rows: Any) -> list:
    """``owner_view`` over a list — the one door an owner-facing reader of this partition uses."""
    return [owner_view(r) for r in rows or []]
