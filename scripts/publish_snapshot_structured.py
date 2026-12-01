#!/usr/bin/env python3
"""scripts/publish_snapshot_structured.py — the structured prediction record's data file (method 2, #6408).

WHEN IT IS WRITTEN. ``structured.json`` exists only when there is a public method 2 record to show:

  * live: ``GET /api/calibration`` (the public route; no credentials) carried ``method_2`` with ``state: "ok"``. The
    route carries no ``method_2`` key at all while ``common.structured_prediction_policy.PUBLIC_LIVE`` is off, so until
    the owner's switch no file is written, every method 2 section of the pages renders nothing, and the snapshot
    (manifest included) is byte-identical to one made without this module. A route that fails is the same: no file.
  * fixture: ONLY with ``WEB_STRUCTURED=1`` (a private, local review build — the deploy workflow never sets it), from
    ``www/content/fixtures/structured.json`` (synthetic, ``sample: true``).

WHAT IT CARRIES. The block as the route serves it — nothing recomputed (README requirement A) — checked against its
field set and one privacy rule, enforced here as well as at the Site API's read door: a question that is still SEALED
(blinded and neither resolved nor void) carries no answer, no references and no nonce. A file that breaks either rule
fails the export (exit 2); it never half-renders.
"""

from __future__ import annotations

import json
import os
from typing import Any, Callable

STRUCTURED_ENV = "WEB_STRUCTURED"
CALIBRATION_PATH = "/api/calibration"
FIELDS = (
    "state",
    "method_version",
    "registry_version",
    "since",
    "questions_per_round",
    "rounds",
    "groups",
    "sealed_now",
    "families",
    "segment",
    "references",
    "record",
    "method_1",
)
SEALED_FORBIDDEN = ("answer", "references", "commitment_nonce", "resolution")
TERMINAL = ("resolved", "void")


def fixture_enabled(env: dict | None = None) -> bool:
    """The private fixture switch: only the literal "1" (a local review build)."""
    return (os.environ if env is None else env).get(STRUCTURED_ENV) == "1"


def _sealed(q: dict) -> bool:
    """The same fail-closed rule as ``structured_prediction_policy.is_sealed``: released only when ``blinded`` is
    exactly False or the status is terminal."""
    return not (q.get("blinded") is False or q.get("status") in TERMINAL)


def validate(doc: Any) -> dict:
    """The data file, checked; raises ValueError on a malformed or leaking one."""
    if not isinstance(doc, dict) or doc.get("state") != "ok":
        raise ValueError("structured.json: state must be ok")
    body = {k: v for k, v in doc.items() if k not in ("source", "as_of", "sample")}
    if tuple(sorted(body)) != tuple(sorted(FIELDS)):
        raise ValueError(f"structured.json: must carry exactly {FIELDS}")
    record = doc["record"] if isinstance(doc["record"], dict) else {}
    questions = list(record.get("questions") or [])
    for rnd in record.get("rounds") or []:
        questions += list((rnd or {}).get("questions") or [])
    for q in questions:
        if not isinstance(q, dict):
            raise ValueError("structured.json: a question must be an object")
        if _sealed(q) and any(k in q for k in SEALED_FORBIDDEN):
            raise ValueError(f"structured.json: sealed question {q.get('round_id')}/{q.get('question_id')} carries its answer")
    for fam in doc["families"] or []:
        if fam.get("evidence") not in ("too_early", "exploratory", "undefined"):
            raise ValueError(f"structured.json: family {fam.get('family')} has evidence {fam.get('evidence')!r}")
    return doc


def live_structured(get: Callable[[str], Any], log: Callable[[str], None]) -> dict | None:
    """The data file from the public route, or None (nothing to write) when it served no live block."""
    try:
        body = get(CALIBRATION_PATH)
    except Exception as exc:  # noqa: BLE001 — a failing route is "no method 2 record", never a broken export
        log(f"  {CALIBRATION_PATH} unavailable ({exc}); no structured.json")
        return None
    block = (body or {}).get("method_2") if isinstance(body, dict) else None
    if not isinstance(block, dict) or block.get("state") != "ok":
        return None
    return validate({"source": [CALIBRATION_PATH], "as_of": body.get("as_of"), **block})


def fixture_structured(fixtures_dir: str) -> dict | None:
    path = os.path.join(fixtures_dir, "structured.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return validate(json.load(fh))


def resolve(mode: str, fixtures_dir: str, get: Callable[[str], Any], log: Callable[[str], None], env: dict | None = None) -> dict | None:
    if mode == "fixture":
        return fixture_structured(fixtures_dir) if fixture_enabled(env) else None
    return live_structured(get, log)


def attach(data_files: dict, mode: str, fixtures_dir: str, get: Callable[[str], Any], log: Callable[[str], None]) -> None:
    """``data_files["structured"]`` only when there is a public record — no key = no file. Raises ValueError."""
    doc = resolve(mode, fixtures_dir, get, log)
    if doc is not None:
        data_files["structured"] = doc


def write(out_dir: str, data_files: dict, files: dict, dump: Callable[[Any], str]) -> None:
    """Write ``structured.json`` and its manifest line, or remove a stale one: a switch-off export over a directory
    that had a record leaves no record behind (the snapshot is then byte-identical to one made without this module)."""
    import hashlib

    path = os.path.join(out_dir, "structured.json")
    doc = data_files.get("structured")
    if doc is None:
        if os.path.exists(path):
            os.remove(path)
        return
    text = dump(doc)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    files["structured.json"] = {
        "count": int((doc.get("rounds") or {}).get("filed") or 0),
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }
