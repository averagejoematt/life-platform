"""Structured predictions, method version 2: identity, switches, the version label and the owner view (#6408).

THE QUESTION (owner decision 2026-11-29). "Does AI provide additional predictive value beyond appropriate statistical
reference forecasts?" One forecaster answers a fixed list of dated questions once a week with numbers; the references
answer the same questions from the same readings; both are frozen on the row at filing; the existing daily evaluator
resolves each row from the reading. Coach-versus-coach ranking is not what this record measures.

WHERE THE ROWS LIVE. A partition of their own, with a sort-key family of their own:

  ``USER#matthew#SOURCE#structured_predictions`` / ``ROUND#<round day>``                      the round (evidence, hash, model)
  ``USER#matthew#SOURCE#structured_predictions`` / ``ROUND#<round day>#Q#<question id>``      one answer per question
  ``USER#matthew#SOURCE#structured_predictions`` / ``ROUND#<round day>#Q#<id>#ERRATUM#<ts>``  a data or code fault, appended
  ``USER#matthew#SOURCE#structured_predictions`` / ``CLAIM#ROUND#<round day>``                 the run that may call the model
  ``USER#matthew#SOURCE#structured_predictions`` / ``RUN#<day>``                              the scheduled run's outcome (dead-man)

The claim row is written create-only by the run that is about to call the model, so two near-simultaneous runs of
one round day (an async retry, a manual invoke beside the schedule) cannot both pay for an answer: the second finds
the claim and stops. It is not a ``ROUND#`` key, so no round count, spend sum or public read ever sees it.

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
  * a blinded question: at filing only its commitment (``commitment.sha256``, salted by a random nonce kept on the
    row), the question and its dates; the answer, the references and the nonce at resolution or void, when anyone can
    recompute the commitment from that public payload alone (``verify_commitment``).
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

import hashlib
import json
from decimal import Decimal
from typing import Any, Mapping

#: The committed switch. Turning it on is the owner's act (one reviewed line) after he has approved the final
#: registry, the evidence rules and the public presentation. ``tests/test_structured_predictions_6408.py`` pins it off.
ROUND_LIVE = True  # owner 2026-11-30: the first scored filing is Monday 2026-12-07
#: The first Monday a round is due — committed in the same reviewed change that turns ``ROUND_LIVE`` on (the cut-over
#: runbook). The dead-man (``operational.public_brief_qa.check_round_liveness``) judges no Monday before it. None while off.
FIRST_ROUND_DAY = "2026-12-07"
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
CLAIM_SK_PREFIX = "CLAIM#"
RUN_SK_PREFIX = "RUN#"

OPEN = "open"
RESOLVED = "resolved"
VOID = "void"
STATUSES = (OPEN, RESOLVED, VOID)
#: The only states in which a blinded answer may be released. Anything else — open, absent, malformed, a state a
#: later change invents — is sealed.
TERMINAL_STATUSES = (RESOLVED, VOID)

#: The round's own budget feature (``ai.budget_guard``): it stops only at the platform's hard stop (tier 3), not with
#: the coach narratives at tier 2. Owner decision 2026-11-29.
BUDGET_FEATURE = "structured_forecast"
#: The month's allowance for the forecaster's model calls, in USD (owner decision 2026-11-29). The producer adds up
#: the cost recorded on the month's own round rows and refuses a round that could exceed it.
MONTHLY_ALLOWANCE_USD = 0.75

#: Behavioural-contamination classes: how far the owner's own choices decide the outcome.
NONE, INDIRECT, DIRECT = "none", "indirect", "direct"
CONTAMINATION_LEVELS = (NONE, INDIRECT, DIRECT)

#: What ``owner_view`` removes from an open blinded row.
BLINDED_FIELDS = ("answer", "references", "commitment_nonce", "resolution")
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
    "commitment",
    "shakedown",
    "status",
)
PUBLIC_QUESTION_FIELDS = PUBLIC_SEALED_FIELDS + (
    "row_sha256",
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
    "shakedown",
    "not_asked",
)
PUBLIC_ERRATUM_FIELDS = ("method_version", "round_id", "question_id", "fault", "corrected_value", "original_status", "filed_at")


def is_partition(pk: Any) -> bool:
    return str(pk or "") == PARTITION_PK


def is_sealed(row: Any) -> bool:
    """True unless the row is PROVABLY releasable. Fail closed: an answer is released only when the row says
    ``blinded`` is exactly False, or its status is one of ``TERMINAL_STATUSES``. A row with no ``blinded`` flag or no
    status (a projected read), a malformed status, or a status this code does not know is sealed."""
    if not isinstance(row, Mapping):
        return True
    return not (row.get("blinded") is False or row.get("status") in TERMINAL_STATUSES)


# ── the commitment of a blinded answer ───────────────────────────────────────────────────────────
COMMITMENT_SCHEME = "sha256(canonical_json({round_id, question_id, answer, references, nonce})); numbers as 4-decimal strings"
NONCE_BYTES = 16  # 128 bits from the operating system's CSPRNG (``secrets``), hex-encoded


def _canonical(value: Any) -> Any:
    """Numbers as fixed 4-decimal strings, so the same answer hashes alike as a float, an int, a DynamoDB Decimal or
    a number re-read from served JSON."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float, Decimal)):
        return f"{float(value):.4f}"
    if isinstance(value, Mapping):
        return {str(k): _canonical(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical(v) for v in value]
    return str(value)


def commitment_sha256(round_id: Any, question_id: Any, answer: Any, references: Any, nonce: Any) -> str:
    """The commitment published for a blinded answer at filing. Anyone holding the five inputs — all of them in the
    row's public view once it resolves — can recompute it."""
    payload = {"round_id": round_id, "question_id": question_id, "answer": answer, "references": references, "nonce": nonce}
    return hashlib.sha256(json.dumps(_canonical(payload), sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def verify_commitment(public_row: Any) -> bool:
    """True when a released row's answer, references and nonce reproduce the commitment it showed while sealed. Uses
    only fields of the PUBLIC view."""
    if not isinstance(public_row, Mapping) or not isinstance(public_row.get("commitment"), Mapping):
        return False
    need = ("round_id", "question_id", "answer", "references", "commitment_nonce")
    if any(public_row.get(k) in (None, "") for k in need):
        return False
    return public_row["commitment"].get("sha256") == commitment_sha256(*(public_row[k] for k in need))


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


def claim_sk(round_day: str) -> str:
    """The create-only marker of the one run allowed to call the model for ``round_day``."""
    return f"{CLAIM_SK_PREFIX}{round_sk(round_day)}"


def run_sk(day: str) -> str:
    """The scheduled run's outcome stamp for ``day`` (``coach.structured_round_door.stamp``): counts and statuses only,
    read by the dead-man ``operational.public_brief_qa.check_round_liveness``. Not a ``ROUND#`` key: no count or public read sees it."""
    return f"{RUN_SK_PREFIX}{day}"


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


def owner_view(row: Any) -> Any:
    """The row as the owner may see it. A sealed row (``is_sealed``: fail closed) loses its answer, the references'
    answers, the nonce of its commitment and any resolution; a row that is provably releasable is returned unchanged.
    A round row's embedded copies of its questions are sealed the same way, and — because those copies keep the
    status they were filed with — a blinded copy there stays sealed; the question row itself carries the release.
    Never mutates its input."""
    if not isinstance(row, Mapping):
        return row
    if isinstance(row.get("questions"), list):
        return {**row, "questions": [owner_view(q) for q in row["questions"]]}
    if not is_sealed(row):
        return dict(row)
    out = {k: v for k, v in row.items() if k not in BLINDED_FIELDS}
    out["hidden"] = BLINDED_NOTE
    return out


def owner_rows(rows: Any) -> list:
    """``owner_view`` over a list — the one door an owner-facing reader of this partition uses."""
    return [owner_view(r) for r in rows or []]
