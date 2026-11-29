"""committed_public_text.py — a sentence that IS a committed public catalog entry is not withheld text (#6134).

THE DEFECT. The wire half of the publication gate (``narrative_publication.is_tainted``) empties any served string
that carries a six-word run of a withheld graded coach row. A committed public catalog sentence can share such a
run with a withheld call that echoed it: live since #6120, ``challenges[id=log-every-meal-30].one_liner`` ("Log
every meal in MacroFactor for 30 straight days") is served empty on /api/challenge_catalog and /api/challenges.
Over-blanking is the safe direction, but it removes public copy and the owner ruled (2026-11-16) that the fix must
not weaken the gate.

THE RULE. A served string is exempt from the wire's run/equality match only when it is EXACTLY (byte-for-byte, no
normalisation) a string value of a committed public catalog in ``COMMITTED_PUBLIC_CATALOGS`` — read from the copy
SHIPPED IN THE CODE BUNDLE (deploy/build_bundle.py stages it), never from the runtime S3 copy the route serves. So:
  * a paraphrase, a fragment, a case change, or a longer string that merely contains a catalog sentence is still
    matched — only the whole committed sentence passes;
  * if the S3 copy drifts from the committed one, its strings stop matching and are blanked exactly as before;
  * the bundled file missing or unreadable means NO exemption (fail closed);
  * stored coach prose lives in DynamoDB, never in a committed catalog, so this hook cannot reach it. The read-time
    gate (``narrative_publication.gate_item``) still empties a withheld row's own text whatever it says.

LAUNDERING. Putting a withheld sentence verbatim into a catalog listed here is a reviewed commit to a file that is
already public in this public repository and served at /config/ on the site — that act IS publication, through
review, which no wire filter can or should stop. Adding a catalog to the list is a reviewed code change, pinned by
tests/test_publication_gate_catalog_text_6134.py.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from typing import Any, Optional

from common import repo_config

logger = logging.getLogger(__name__)

#: (bundled file name under config/, the list key whose entries' string values are the public sentences)
COMMITTED_PUBLIC_CATALOGS: tuple = (("challenges_catalog.json", "challenges"),)

_HASHES: Optional[frozenset] = None


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load(config_dir: Optional[str] = None) -> frozenset:
    out: set = set()
    base = config_dir or repo_config.config_dir()
    for name, list_key in COMMITTED_PUBLIC_CATALOGS:
        try:
            with open(os.path.join(base, name), encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError) as exc:
            logger.warning("[committed_public_text] %s unreadable (%s) — no exemption from it", name, type(exc).__name__)
            continue
        for entry in (doc.get(list_key) or []) if isinstance(doc, dict) else []:
            if isinstance(entry, dict):
                out.update(_sha(v) for v in entry.values() if isinstance(v, str) and v.strip())
    return frozenset(out)


def is_committed_public(text: Any) -> bool:
    """True only for a string that is byte-for-byte a value of a committed, bundled public catalog."""
    global _HASHES
    if not isinstance(text, str) or not text.strip():
        return False
    if _HASHES is None:
        _HASHES = _load()
    return _sha(text) in _HASHES


def reset() -> None:
    """Forget the loaded catalog (tests)."""
    global _HASHES
    _HASHES = None
