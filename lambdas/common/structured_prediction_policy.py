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
BLINDED_FIELDS = ("answer", "references")
BLINDED_NOTE = "hidden from the owner until this question resolves"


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
    """The row as the owner may see it. An open blinded row loses its answer and the references' answers; everything
    else (and every resolved or void row) is returned unchanged. Never mutates its input."""
    if not isinstance(row, Mapping):
        return row
    if not row.get("blinded") or row.get("status") != OPEN:
        return dict(row)
    out = {k: v for k, v in row.items() if k not in BLINDED_FIELDS}
    out["hidden"] = BLINDED_NOTE
    return out


def owner_rows(rows: Any) -> list:
    """``owner_view`` over a list — the one door an owner-facing reader of this partition uses."""
    return [owner_view(r) for r in rows or []]
