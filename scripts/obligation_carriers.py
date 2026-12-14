#!/usr/bin/env python3
"""scripts/obligation_carriers.py — a waiver, deferral or residue ledger carries a condition,
an expiry and a carrier, and the calendar probes it (#3597, epic #3592).

THE CLASS (root-cause class 7 of the 2026-09-05 forensic RCA — 15 member findings)
  A waiver, citation, exemption or deferral outlives its condition and has no carrier.
  `docs/PROPORTIONALITY.md` recorded two demote triggers that fired unnoticed for a month; a
  `fresh-eyes` row's own revisit trigger fired on 2026-07-26 and nobody noticed for a month;
  #2877's "fast-follow, not done here" for whoop/habitify was never ticketed (INT-3, fixed
  only when #3504 re-found it); and every residue ledger the review panel proposed would be
  this class on landing. The instances were each fixed; nothing owned the class.

THE RULE — three parts, one module, each part a registry with a derivation guard
  1. OBLIGATION VOCABULARY (`OBLIGATION_CUE_RE`). A block on a governed surface
     (`OBLIGATION_SURFACES`: the ADRs, the proportionality ledger, the alarm-citation
     registry, and the heartbeat exemptions read by AST) that states an obligation — `revisit`, `fast-follow`, `owner decides`, or a
     deferral to `later` / `step N` / `phase N` — must carry a HOME: a carrier `#N`, the
     `not-work — <home>` tag (the #1340 grammar, imported), or a DATE that the calendar
     probes. A date nobody probes is a wish; so a dated obligation is homed only when
     (surface, date) is registered in `DATED_OBLIGATIONS`, whose entries the daily calendar
     sweep reds once past (`scripts/operating_calendar.py --due`, exit 5), and whose window
     is capped at `MAX_EXPIRY_DAYS` so "revisit 2031-01-01" cannot be a home either.
     The same vocabulary is composed into the closure contract's residual cue
     (`scripts/closure_contract.RESIDUAL_CUE_RE`), whose `unhomed-residual` code is armed
     BLOCK by this issue — a closing comment saying "fast-follow" with no `#N` is the #2877
     shape on the surface where it happened.

     STRUCTURAL, NOT PHRASE-SUPPRESSED (the #2959 lesson). The cue only NOMINATES a block;
     the verdict is the structural presence of a home, exactly `check_residual_queue`'s
     "every bullet carries #N or not-work" rule. Bare `later` and bare `step N` are NOT cues:
     measured on 2026-09-23 they appear 40 and 5 times in DECISIONS.md, almost all narrative
     ("later that week", "step 4 of the wrap") — they are cues only inside a deferral
     construction (`deferred to later`, `parked until step 4`). Past tense (`revisited`) is
     history, not an obligation, and is not a cue.

     Pre-existing unhomed obligations are pinned, content-keyed and shrink-only, in
     `ledgers/obligation_residue_3597.py::OBLIGATION_RESIDUE` (the conformance-residue
     precedent): editing a pinned block re-keys it, and the only green path is a home.

  1b. THE DEMOTE FIELD. Every `Load-bearing` row of `docs/PROPORTIONALITY.md` carries
     `demote_by: YYYY-MM-DD` (the calendar reds a row past it) or `demote_when: <condition>`.
     A free-text **Demote trigger:** is read at a quarterly re-read; that is how two of them
     fired unnoticed for a month. The 81 rows that predate the rule are pinned in
     `ledgers/obligation_residue_3597.py::DEMOTE_FIELD_RESIDUE`; the drain is #6595 (successor of #4122).

  2. THE RESIDUE REGISTRY (`RESIDUE_LEDGERS`). Every residue/allowlist ledger — a
     dated, shrink-only record of accepted debt — is registered with a `carrier` (#N, the
     issue that owns draining it), a `condition` (what empties or retires it), an `expires`
     date (≤ MAX_EXPIRY_DAYS after `declared`; past it the calendar reds and the entry must
     be re-reviewed and re-dated or the ledger drained) and a `consumer` (the test that
     holds it shrink-only). The derivation guard: every module-level binding named
     `*_RESIDUE` in a tracked first-party Python file (`discover_residue_ledgers`) must be
     registered — a new ledger that is not reds — and so must every data-file ledger
     matching `DATA_LEDGER_GLOBS` (`tests/*_baseline.json`, `tests/*residue*.json`); every
     registered symbol must exist (no phantoms). A ledger whose name predates the
     convention would be registered by hand in the same dict.
     AN EMPTY LEDGER IS NOT DEBT (#6591). A binding whose value is an empty container literal
     (`{}`, `set()`, `frozenset()`, …) or a data file whose every non-`_meta` value is empty
     carries no accepted debt, so it needs no carrier and no date — it is not discovered, and
     a REGISTERED ledger that is empty is a finding ("drained — delete the row"), the same
     shrink consumer every ledger here has. Re-opening one (a first entry) makes it a ledger
     again: discovery finds it and the PR that grew it must register it with a fresh carrier
     and expiry. Drained this way on 2026-12-10: `mypy_clean_set.DIRTY` (its consumer pins it
     empty), `_UTC_DAY_RESIDUE` (pinned `== {}`) and `tests/truth_baseline.json` (`pages: {}`).
     Drained 2026-12-12: `scoped_writer_residue_3599.SCOPED_WRITER_RESIDUE` — its last writer
     stamps (#6594), so the file, its residue clauses and its row were deleted together.

  3. THE PROBE (`expired_carriers`). One pure function the operating calendar's daily
     dead-man calls: every registry entry, every dated obligation and every Load-bearing
     `demote_by:` row past its date. It
     is time-based on purpose and lives ONLY in the scheduled sweep — never in the unit
     suite, where a calendar date would red whichever innocent PR ran next (#2975).

  4. RETIRED AT REST (owner direction 2026-12-13, ADR-175 amendment, #6654). A residue row's
     dated REVIEW ("re-measure the drain and decide whether a sweep is worth a lane") is a
     development ritual; at rest nobody performs it, so its expiry only reds the calendar.
     A row may carry `retired_at_rest: (ruling day, reason, guard)` — the probe then never
     reds it and prints it as retired; the ledger, its rows, its ceiling and its shrink-only
     ratchet are untouched, and `guard` names the test that still holds them (it must exist
     and name the ledger). Each row carries its OWN reason (the 2026-12-07 no-blanket-waivers
     rule): `registry_findings` reds two rows sharing a reason. A Load-bearing proportionality
     row's `demote_by:` date retires the same way through `RETIRED_DEMOTE_BY`, keyed by the
     row's demote key; the row must keep its `demote_when:` condition. Reviving either is
     deleting the field.

THE DATE GRAMMAR IS NOT RE-TYPED HERE. `parse_day_literal` / `is_past` are imported from
`lambdas/operational/proof_probe.py` (#4022), whose `## Proof probe` block's `expires:`
line this rule generalises — one day parser for every expiry in the closure layer.

USAGE
  python3 scripts/obligation_carriers.py            # the live report: unhomed / pinned / registry
  python3 scripts/obligation_carriers.py --keys     # print the current unhomed keys (seeding aid)
  python3 scripts/obligation_carriers.py --demote-keys   # Load-bearing rows with no demote field
  python3 scripts/obligation_carriers.py --expired [--today YYYY-MM-DD]
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent


def _load_by_path(name: str, path: Path):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules.setdefault(name, mod)  # dataclasses resolve their module by name
    spec.loader.exec_module(mod)
    return sys.modules[name]


# The same module names closure_contract.py uses, so both scripts share ONE instance.
_PP = _load_by_path("_proof_probe_4022", ROOT / "lambdas" / "operational" / "proof_probe.py")
_RQ = _load_by_path("_check_residual_queue_1340", Path(__file__).resolve().parent / "check_residual_queue.py")
parse_day_literal = _PP.parse_day_literal  # imported, not copied (#4022)
is_past = _PP.is_past
NOT_WORK_TAG = _RQ.NOT_WORK_TAG  # `not-work —` — imported, not copied (#1340)

# ── 1. the obligation vocabulary ───────────────────────────────────────────────────────────
OBLIGATION_CUE_PATTERN = (
    r"\brevisit(?:s|ing)?\b(?!ed)"
    r"|\bre-visit\b"
    r"|\bfast[- ]?follow(?:s|-ups?)?\b"
    r"|\bowner (?:decides|to decide|will decide|must decide)\b"
    r"|\b(?:deferred|parked|punted|pushed|left) (?:to|until|for) (?:a )?(?:later\b|step \d+|phase \d+)"
)
OBLIGATION_CUE_RE = re.compile(OBLIGATION_CUE_PATTERN, re.I)
# A cue negated just before it names the ABSENCE of an obligation ("no revisit needed").
_NEGATION_RE = re.compile(r"\b(?:none|nothing|no|zero|without|not|never)\b(?:\s+\w+){0,2}\s*$", re.I)
CARRIER_RE = re.compile(r"#\d{2,6}\b")
ISO_DAY_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
MAX_EXPIRY_DAYS = 90

OBLIGATION_SURFACES: Tuple[str, ...] = (
    "docs/DECISIONS.md",
    "docs/PROPORTIONALITY.md",
    "docs/alarm_citations.json",
    # the heartbeat exemptions (#3506's ledger): one block per `("exempt", date, reason…)`
    # tuple in the module-level COVERAGE dict — read by AST, never by importing the test.
    "tests/test_heartbeat_completeness.py",
)

# (surface, YYYY-MM-DD) → the registration that makes a dated obligation a HOME.
# `declared` ≤ `expires` ≤ declared + MAX_EXPIRY_DAYS; the calendar reds past `expires`.
# Empty at seeding: no live obligation on a governed surface is homed by a date today.
DATED_OBLIGATIONS: Dict[Tuple[str, str], Dict[str, str]] = {}


def names_obligation(block: str) -> bool:
    """True when a block states an obligation — a cue NOT negated within two words before it."""
    for m in OBLIGATION_CUE_RE.finditer(block or ""):
        if not _NEGATION_RE.search(block[max(0, m.start() - 40) : m.start()]):
            return True
    return False


def markdown_blocks(text: str) -> List[str]:
    """The unit an obligation is stated in: each table row alone, otherwise a paragraph.

    Fenced code is skipped (a quoted example is not an obligation) and so are headings
    (a heading names a section; the paragraph under it states — and must home — the
    obligation)."""
    blocks: List[str] = []
    para: List[str] = []
    fenced = False

    def flush() -> None:
        if para:
            blocks.append("\n".join(para))
            para.clear()

    for line in (text or "").splitlines():
        if line.lstrip().startswith("```"):
            flush()
            fenced = not fenced
            continue
        if fenced:
            continue
        stripped = line.strip()
        if not stripped or re.match(r"^#{1,6}\s", stripped):
            flush()
            continue
        if stripped.startswith("|"):
            flush()
            if not re.fullmatch(r"\|[\s:|-]*\|?", stripped):
                blocks.append(stripped)
            continue
        para.append(line)
    flush()
    return blocks


def json_blocks(doc: Any) -> List[str]:
    """One block per top-level entry of a JSON registry — every string it carries, joined."""

    def strings(node: Any) -> Iterable[str]:
        if isinstance(node, str):
            yield node
        elif isinstance(node, dict):
            for v in node.values():
                yield from strings(v)
        elif isinstance(node, list):
            for v in node:
                yield from strings(v)

    if isinstance(doc, dict):
        return [f"{k}: " + " ".join(strings(v)) for k, v in doc.items() if not str(k).startswith("_")]
    return [" ".join(strings(doc))]


def exemption_blocks(source: str) -> List[str]:
    """One block per EXEMPT entry of a module-level ledger dict — `name: <every string in it>`.

    An exemption is a tuple whose first element is the bare name `EXEMPT` (the
    test_heartbeat_completeness.py grammar). Pure AST: the test module is never imported,
    so a surface read cannot run its module-level CDK parse."""
    try:
        tree = ast.parse(source or "")
    except SyntaxError:
        return []
    blocks: List[str] = []
    for node in tree.body:
        value = node.value if isinstance(node, (ast.Assign, ast.AnnAssign)) else None
        if not isinstance(value, ast.Dict):
            continue
        for k, v in zip(value.keys, value.values):
            if not (isinstance(v, ast.Tuple) and v.elts and isinstance(v.elts[0], ast.Name) and v.elts[0].id == "EXEMPT"):
                continue
            name = k.value if isinstance(k, ast.Constant) else "?"
            parts = [e.value for e in v.elts[1:] if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            blocks.append(f"{name}: " + " ".join(parts))
    return blocks


def surface_blocks(rel: str, text: str) -> List[str]:
    if rel.endswith(".py"):
        return exemption_blocks(text)
    if rel.endswith(".json"):
        try:
            return json_blocks(json.loads(text))
        except ValueError:
            return [text]
    return markdown_blocks(text)


def _cue_sentence(block: str) -> str:
    """The first sentence carrying a live cue — what the residue key hashes."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n", block):
        if names_obligation(sentence):
            return sentence
    return block


def obligation_key(rel: str, block: str) -> str:
    """Content key: path + a sha256 of the cue sentence, digits masked and whitespace folded.

    Digits are masked so a doc-literal sync rewriting a count in the same sentence does not
    re-key a pinned obligation (the reconcile bot edits these docs); any WORD edit re-keys it,
    and a re-keyed obligation must then be homed — the conformance-residue contract."""
    norm = re.sub(r"\d+", "0", re.sub(r"\s+", " ", _cue_sentence(block)).strip().lower())
    return f"{rel}::{hashlib.sha256(norm.encode('utf-8')).hexdigest()[:12]}"


def obligation_home(rel: str, block: str, dated: Optional[Dict[Tuple[str, str], Dict[str, str]]] = None) -> Tuple[Optional[str], str]:
    """(home, reason). home is `#N`, `not-work`, or `date:<day>`; None when unhomed.

    A date in the block is a home ONLY when (surface, date) is registered in the dated
    registry — the registration is what puts it on the calendar's daily probe."""
    registry = DATED_OBLIGATIONS if dated is None else dated
    m = CARRIER_RE.search(block)
    if m:
        return m.group(0), "carrier issue"
    if NOT_WORK_TAG.search(block):
        return "not-work", "explicit not-work tag"
    days = ISO_DAY_RE.findall(block)
    for d in days:
        if (rel, d) in registry:
            return f"date:{d}", "a registered, calendar-probed date"
    if days:
        return None, f"dated obligation ({', '.join(days[:3])}) with no calendar probe — register it in DATED_OBLIGATIONS or cite #N"
    return None, "obligation with no carrier (#N), no not-work tag and no calendar-probed date"


def unhomed_obligations(rel: str, text: str, dated: Optional[Dict[Tuple[str, str], Dict[str, str]]] = None) -> List[Tuple[str, str, str]]:
    """Pure. (key, excerpt, reason) for every obligation block on one surface with no home."""
    out: List[Tuple[str, str, str]] = []
    for block in surface_blocks(rel, text):
        if not names_obligation(block):
            continue
        home, reason = obligation_home(rel, block, dated)
        if home is None:
            out.append((obligation_key(rel, block), re.sub(r"\s+", " ", _cue_sentence(block)).strip()[:160], reason))
    return out


def live_unhomed_obligations(root: Path = ROOT) -> List[Tuple[str, str, str]]:
    out: List[Tuple[str, str, str]] = []
    for rel in OBLIGATION_SURFACES:
        path = root / rel
        if path.is_file():
            out.extend(unhomed_obligations(rel, path.read_text(encoding="utf-8")))
    return out


# ── 1b. every Load-bearing proportionality row carries a demote field ─────────────────────
# The ledger's own defect (the RCA's "row 52": two demote triggers fired unnoticed for a
# month). A free-text **Demote trigger:** is read by a human at a quarterly re-read; a
# `demote_by: YYYY-MM-DD` is read by the calendar every day. So a Load-bearing row carries
# `demote_by: <day>` (probed: past it, `operating_calendar.py --due` exits 5) or
# `demote_when: <measurable condition>` (a condition, homed like any obligation). Rows that
# predate the rule are pinned shrink-only in `ledgers/obligation_residue_3597.py::
# DEMOTE_FIELD_RESIDUE`, keyed on the digit-masked subsystem cell; the drain is #6595 (successor of #4122).
PROPORTIONALITY = "docs/PROPORTIONALITY.md"
_AT_REST_RULING_DEMOTE = "2026-12-13"  # the owner's at-rest direction (ADR-175 amendment, #6654)
DEMOTE_BY_RE = re.compile(r"\bdemote_by:\**\s*`?(\d{4}-\d{2}-\d{2})")
DEMOTE_WHEN_RE = re.compile(r"\bdemote_when:\**\s*`?[^\s`|]")
_LOAD_BEARING_RE = re.compile(r"^\**\s*Load-bearing\b")


def load_bearing_rows(text: str) -> List[Tuple[str, str]]:
    """(subsystem cell, whole row) for every table row whose POSTURE cell opens `Load-bearing`."""
    out: List[Tuple[str, str]] = []
    for line in (text or "").splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 2 and _LOAD_BEARING_RE.match(cells[1]):
            out.append((cells[0], line))
    return out


def demote_row_key(subsystem: str) -> str:
    """`docs/PROPORTIONALITY.md::<sha256-12>` of the subsystem cell, digits masked, space folded."""
    norm = re.sub(r"\d+", "0", re.sub(r"\s+", " ", subsystem).strip().lower())
    return f"{PROPORTIONALITY}::{hashlib.sha256(norm.encode('utf-8')).hexdigest()[:12]}"


def rows_missing_demote_field(text: str) -> List[Tuple[str, str]]:
    """Pure. (key, subsystem) for every Load-bearing row with neither `demote_by:` nor `demote_when:`."""
    return [
        (demote_row_key(sub), sub[:120])
        for sub, row in load_bearing_rows(text)
        if not (DEMOTE_BY_RE.search(row) or DEMOTE_WHEN_RE.search(row))
    ]


def demote_by_dates(text: str) -> List[Tuple[str, Optional[date]]]:
    """Pure. (subsystem, day-or-None) for every Load-bearing row carrying `demote_by:` —
    None when the literal is an impossible day, which the probe reports as UNPARSEABLE."""
    out: List[Tuple[str, Optional[date]]] = []
    for sub, row in load_bearing_rows(text):
        m = DEMOTE_BY_RE.search(row)
        if m:
            out.append((sub[:120], parse_day_literal(m.group(1))))
    return out


def _proportionality_text(root: Path = ROOT) -> str:
    path = root / PROPORTIONALITY
    return path.read_text(encoding="utf-8") if path.is_file() else ""


# #6654: a Load-bearing row whose `demote_by:` date was a re-read at the (retired) quarterly proportionality pass.
# key = `demote_row_key(subsystem cell)` → (ruling YYYY-MM-DD, reason, guard path). The row keeps its `demote_when:`
# condition, and the date stays in the row text, so reviving the clock is deleting the entry here.
RETIRED_DEMOTE_BY: Dict[str, Tuple[str, str, str]] = {
    # **Evening check-in + the check-in → intake family** (#5106), demote_by 2027-01-31.
    "docs/PROPORTIONALITY.md::c4c7d14f975a": (
        _AT_REST_RULING_DEMOTE,
        "Retired at rest (#6654). The 2027-01-31 date was a re-read 'at the quarterly proportionality pass against the "
        "row count', and that pass was retired at rest on 2026-12-13. The row's own demote_when (28 consecutive prompted "
        "evenings with no check-in) still states when the nightly prompt is noise, and the prompt's dead-man still runs "
        "nightly in the qa-smoke invoke.",
        "lambdas/operational/nudge_ledger_qa.py",
    ),
}


# ── 2. the residue registry ────────────────────────────────────────────────────────────────
RESIDUE_NAME_RE = re.compile(r"^_?[A-Z][A-Z0-9_]*_RESIDUE$")
# Data-file ledgers: a committed debt baseline directly under tests/ (`a11y_baseline.json`,
# `truth_baseline.json`) or any `*residue*.json`. Non-recursive on purpose: tests/api_schemas/
# holds response SNAPSHOTS, not accepted debt. A new file matching these globs must register.
DATA_LEDGER_GLOBS: Tuple[str, ...] = ("tests/*_baseline.json", "tests/*residue*.json")
# "ledgers" added #4270 slice 1 — the first residue ledger (conformance_residue.py) moved
# out of tests/ into its own top-level ``ledgers/`` package; slice 2 moved pair_seam_residue,
# obligation_residue_3597 and scoped_writer_residue_3599 beside it. scoped_writer_residue_3599
# drained to zero and was deleted with its registry row on 2026-12-12 (#6594).
DISCOVERY_ROOTS: Tuple[str, ...] = ("tests", "scripts", "lambdas", "deploy", "mcp", "cdk", "ledgers")
REQUIRED_FIELDS: Tuple[str, ...] = ("carrier", "condition", "declared", "expires", "consumer")
# #6654: the at-rest retirement of a row's dated review — (ruling YYYY-MM-DD, reason, guard path).
RETIRED_AT_REST_FIELD = "retired_at_rest"
_AT_REST_RULING = "2026-12-13"  # the owner's at-rest direction (ADR-175 amendment, #6654); each row's REASON is its own

_SEEDED = "2026-09-23"
# #6591 (2026-12-10): the shared `_REVIEW_BY = "2026-12-21"` that every #3597-seeded row carried
# would have red the operating calendar on 2026-12-22, and both of its carriers (#4122, #3610)
# had closed. Each row was re-read on its own: three empty ledgers were drained (see the module
# docstring's "AN EMPTY LEDGER IS NOT DEBT"), the rest re-dated INDIVIDUALLY — each with its
# own date, the count measured that day, what drains it, and an OPEN carrier — in `redated`.
# Never move these dates in bulk (owner rule 2026-12-07: no blanket waivers).
_REVIEWED = "2026-12-10"
# 2026-12-13 (owner ruling): ONE open carrier for every row below that names `_REGISTRY_CARRIER`. #6595 was the
# successor of #4122; the gate census's carrier (#6596, successor of #3610) and the a11y ledger's owner (#5526)
# folded into it. Only the pointer moved — no date, row or count below changed in that fold.
_REGISTRY_CARRIER = "#6595"

# key = `path::SYMBOL` for a Python ledger, or the file path for a data-file ledger.
RESIDUE_LEDGERS: Dict[str, Dict[str, Any]] = {
    "ledgers/conformance_residue.py::CONFORMANCE_RESIDUE": {
        "carrier": _REGISTRY_CARRIER,
        "condition": "empties when every exempted hand-typed enumeration is a registry projection (#2844)",
        "declared": _REVIEWED,
        "expires": "2027-02-12",
        "consumer": "tests/test_conformance_guard_2844.py",
        "redated": (
            "28 rows (33 at the 2026-09-23 seal): five converted in eleven weeks, each when a lane touched "
            "its file. No drain lane is scheduled under the at-rest model, so the review falls mid-quarter "
            "to decide whether the remaining enumerations are worth converting or worth ruling permanent."
        ),
        "retired_at_rest": (
            _AT_REST_RULING,
            "Retired at rest (#6654). "
            "The 2027-02-12 date only asked whether converting the 28 remaining hand-typed enumerations to registry "
            "projections is worth a lane. No lane runs at rest and the enumerations cannot move while no code changes, "
            "so missing the date harms nothing live. A new hand-typed enumeration still reds the conformance guard.",
            "tests/test_conformance_guard_2844.py",
        ),
    },
    "ledgers/pair_seam_residue.py::PAIR_SEAM_RESIDUE": {
        "carrier": _REGISTRY_CARRIER,
        "condition": "a row leaves when its seam disappears or a PairContract covers it (#2847)",
        "declared": _REVIEWED,
        "expires": "2027-02-26",
        "consumer": "tests/test_pair_seam_conformance_2847.py",
        "redated": (
            "271 rows (285 at the seal): fourteen seams retired or covered in eleven weeks, all as side "
            "effects of other work. The largest single ledger after the gate census; the review re-measures "
            "the rate and decides whether a PairContract sweep is worth a lane or the ledger is the steady state."
        ),
        "retired_at_rest": (
            _AT_REST_RULING,
            "Retired at rest (#6654). "
            "The 2027-02-26 date re-measured a drain that only ever happened as a side effect of other work, to decide "
            "whether a PairContract sweep earns a lane. That is a development decision. At rest no seam is added or "
            "removed, so the 271 rows cannot change; a new uncovered seam still reds the conformance test.",
            "tests/test_pair_seam_conformance_2847.py",
        ),
    },
    "ledgers/obligation_residue_3597.py::DEMOTE_FIELD_RESIDUE": {
        "carrier": _REGISTRY_CARRIER,
        "condition": "a pinned Load-bearing row leaves when it gains `demote_by: YYYY-MM-DD` or `demote_when: …`",
        "declared": _REVIEWED,
        "expires": "2027-01-22",
        "consumer": "tests/test_obligation_carriers_3597.py",
        "redated": (
            "79 rows (81 at the seal). Its natural drain is the quarterly proportionality re-read "
            "(`proportionality-reread`, 92-day cadence; last run 2026-08-27, so due since 2026-11-27): "
            "walking each Load-bearing row is exactly when it gains a demote field. Dated ~8 weeks after "
            "that re-read fell due, so the re-read, not another bump, is what clears it."
        ),
        "retired_at_rest": (
            _AT_REST_RULING,
            "Retired at rest (#6654). "
            "Its only drain was the quarterly proportionality re-read, which was itself retired at rest on 2026-12-13, "
            "so the 2027-01-22 date could only red. The 79 pinned rows stay pinned and shrink-only; a new Load-bearing "
            "row with neither demote_by nor demote_when still reds.",
            "tests/test_obligation_carriers_3597.py",
        ),
    },
    "ledgers/obligation_residue_3597.py::OBLIGATION_RESIDUE": {
        "carrier": _REGISTRY_CARRIER,
        "condition": "a pinned obligation leaves when its block gains a home (#N / not-work / a probed date)",
        "declared": _REVIEWED,
        "expires": "2027-01-29",
        "consumer": "tests/test_obligation_carriers_3597.py",
        "redated": (
            "44 rows (44 at the seal): zero homed in eleven weeks. Most blocks sit in docs/PROPORTIONALITY.md "
            "and docs/DECISIONS.md, which the same overdue proportionality re-read walks; one week after "
            "DEMOTE_FIELD_RESIDUE's date so the two reviews read one re-read's outcome, not one shared deadline."
        ),
        "retired_at_rest": (
            _AT_REST_RULING,
            "Retired at rest (#6654). "
            "The 2027-01-29 date waited on the same retired proportionality re-read and on an ADR pass no session "
            "performs at rest; none of its 44 blocks was homed in eleven weeks. An unhomed obligation added to a "
            "governed surface still reds, and an edit to a pinned block still re-keys it and must home it.",
            "tests/test_obligation_carriers_3597.py",
        ),
    },
    "ledgers/gate_census_unproven_residue.py::UNPROVEN_RESIDUE": {
        "carrier": _REGISTRY_CARRIER,  # was #6596 (the successor of #3610), folded 2026-12-13
        "condition": "a gate leaves when it is proven able to fail or adjudicated unprovable (#3000/#3610)",
        "declared": _REVIEWED,
        "expires": "2027-03-05",
        "consumer": "tests/test_gate_census_lane_3000.py",
        "redated": (
            "515 gates (540 at the seal): twenty-five proven or adjudicated in eleven weeks, one mutation at a "
            "time, with no dedicated drain lane. The estate cannot be paid down inside one quarter at that "
            "rate; the review re-measures and either re-dates on a new count or schedules a proving lane."
        ),
        "retired_at_rest": (
            _AT_REST_RULING,
            "Retired at rest (#6654). "
            "The 2027-03-05 date would re-count the 515 unproven gates and decide whether to schedule a proving lane, "
            "which is development work by definition. The census moves only with code changes; BASELINE_UNPROVEN_GATES "
            "is still never raised and a new gate with no verdict still reds the census.",
            "tests/test_gate_census_lane_3000.py",
        ),
    },
    "tests/test_fixture_frame_pairing_3222.py::_PT_PAIRED_RESIDUE": {
        "carrier": _REGISTRY_CARRIER,
        "condition": "a fixture leaves when its frame is paired to the clock it is read under (#3222)",
        "declared": _REVIEWED,
        "expires": "2027-03-10",
        "consumer": "tests/test_fixture_frame_pairing_3222.py",
        "redated": (
            "5 rows (4 at the seal; one added by ruling #4219 on 2026-09-27). Each row is a RECORDED RULING "
            "that its fixture's UTC frame is the handler's correct frame — not debt awaiting a fix — so the "
            "full 90-day window is the honest horizon: the review re-checks that each ruling still holds."
        ),
        "retired_at_rest": (
            _AT_REST_RULING,
            "Retired at rest (#6654). "
            "Each of the 5 rows is a recorded ruling that its fixture's UTC frame is the right one for its handler. "
            "The 2027-03-10 review only re-checked that the rulings still hold, and they cannot stop holding while "
            "neither the fixtures nor the handlers change. A new unpaired fixture still reds.",
            "tests/test_fixture_frame_pairing_3222.py",
        ),
    },
    "tests/test_reader_truth_structural_rulings_3337.py::TIEBREAK_RESIDUE": {
        "carrier": _REGISTRY_CARRIER,
        "condition": "a row leaves when its tiebreak is ruled structurally (#3337)",
        "declared": _REVIEWED,
        "expires": "2027-03-08",
        "consumer": "tests/test_reader_truth_structural_rulings_3337.py",
        "redated": (
            "2 rows (2 at the seal): is_vagueness_objection and is_self_refuted, each with its written "
            "tiebreak condition. The reader-truth judge is advisory since #3251, so neither row gates a "
            "deploy; the review asks whether a structural ruling has become cheap enough to make."
        ),
        "retired_at_rest": (
            _AT_REST_RULING,
            "Retired at rest (#6654). "
            "The reader-truth judge has been advisory since #3251, so neither of the 2 tiebreak rows gates anything "
            "live. The 2027-03-08 review only asked whether a structural ruling had become cheap enough to make. A new "
            "tiebreak row still reds.",
            "tests/test_reader_truth_structural_rulings_3337.py",
        ),
    },
    "tests/test_time_invariant_helpers_1964.py::_ISO_IDIOM_RESIDUE": {
        "carrier": _REGISTRY_CARRIER,
        "condition": "a site leaves when it reads the day through the time helpers (#1964)",
        "declared": _REVIEWED,
        "expires": "2027-02-19",
        "consumer": "tests/test_time_invariant_helpers_1964.py",
        "redated": (
            "10 files (10 at the seal): none converted since. Each is a mechanical move to "
            "common.pacific_time.parse_iso_utc in a deployed Lambda, so one lane could drain it; dated "
            "before the larger ledgers because it is the cheapest to finish."
        ),
        "retired_at_rest": (
            _AT_REST_RULING,
            "Retired at rest (#6654). "
            "The 2027-02-19 date marked the cheapest drain: moving 10 files to common.pacific_time.parse_iso_utc. That "
            "is a code change to deployed Lambdas, and code changes stop at rest; the existing call sites behave as "
            "they have since the seal. A new file using the idiom still reds.",
            "tests/test_time_invariant_helpers_1964.py",
        ),
    },
    "tests/a11y_baseline.json": {
        "carrier": _REGISTRY_CARRIER,  # was #5526 (owned the disarm fixes, landed by #6045), folded 2026-12-13
        "condition": "serious/critical rows each carry their own `issue` (#3548); rows leave on a harvest (#3546)",
        "declared": _REVIEWED,
        "expires": "2027-02-05",
        "consumer": "tests/test_a11y_shrink_deadman_3546.py",
        "redated": (
            "40 page rows across four sweeps (dark/light x desktop/mobile), recaptured 2026-12-09; the serious "
            "rows cite the registry carrier (#6595; until 2026-12-13 they cited #5526, the P2 that owned this ledger's "
            "guards). Dated first among the large ledgers because that fix is the live question."
        ),
        "retired_at_rest": (
            _AT_REST_RULING,
            "Retired at rest (#6654). "
            "The 2027-02-05 date re-measured the accepted axe debt (40 page rows, 34 serious) to decide whether fixing "
            "it is worth a lane, which is site development. What protects readers is unchanged: a new serious or "
            "critical violation still fails the visual-QA gate against this baseline, every serious row must still "
            "cite an open owner (tests/test_a11y_ledger_3548.py), and the shrink dead-man still reds a row left "
            "unharvested.",
            "tests/test_a11y_shrink_deadman_3546.py",
        ),
    },
    "ledgers/training_charter_residue.py::TRAINING_CHARTER_RESIDUE": {
        "carrier": "#5050",  # the W1 engine epic: each lane that moves a read onto the charter deletes its row
        "condition": "a site leaves when its hand copy of a charter value is replaced by a training_charter read (#5068, ADR-164)",
        "declared": "2026-10-18",
        "expires": "2027-01-15",  # declared + 89 days — inside MAX_EXPIRY_DAYS
        "consumer": "tests/test_training_charter_derivation_5068.py",
        "retired_at_rest": (
            _AT_REST_RULING,
            "Retired at rest (#6654). "
            "The 2027-01-15 date waited on the W1 training-engine epic (#5050), which is closed; moving the remaining "
            "hand copies onto charter reads is engine development. The ratchet still reds a new hand copy of a charter "
            "value, and any row whose live count fell.",
            "tests/test_training_charter_derivation_5068.py",
        ),
    },
}


def _tracked_py(root: Path) -> List[str]:
    try:
        out = subprocess.run(["git", "ls-files", "--", *DISCOVERY_ROOTS], cwd=root, capture_output=True, text=True, check=True).stdout
        files = [ln for ln in out.splitlines() if ln.endswith(".py")]
    except (OSError, subprocess.CalledProcessError):
        files = []
    if not files:  # not a git checkout (a tmp fixture repo) — walk the roots instead
        files = [p.relative_to(root).as_posix() for r in DISCOVERY_ROOTS for p in sorted((root / r).rglob("*.py"))]
    return sorted(f for f in files if "/node_modules/" not in f and "/cdk.out/" not in f)


_EMPTY_CONSTRUCTORS = ("dict", "set", "frozenset", "list", "tuple")


def is_empty_literal(value: Optional[ast.expr]) -> bool:
    """True iff `value` is an empty container literal: `{}`, `[]`, `()`, `set()`, `frozenset()`,
    `dict()`, or one of those constructors wrapped round another empty literal
    (`frozenset({})`). A computed value, a non-empty literal or a bare annotation is NOT empty —
    the rule only exempts what it can see is empty, never what it cannot evaluate."""
    if value is None:
        return False
    if isinstance(value, ast.Dict):
        return not value.keys
    if isinstance(value, (ast.List, ast.Tuple, ast.Set)):
        return not value.elts
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id in _EMPTY_CONSTRUCTORS and not value.keywords:
        return not value.args or (len(value.args) == 1 and is_empty_literal(value.args[0]))
    return False


def _module_bindings(tree: ast.Module) -> Iterable[Tuple[str, Optional[ast.expr]]]:
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    yield t.id, node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            yield node.target.id, node.value


def data_ledger_is_empty(path: Path) -> bool:
    """A data-file ledger holds no debt when every value beside `_meta` is an empty container
    (`tests/truth_baseline.json` at `{"_meta": …, "pages": {}}`). Unreadable → not empty."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if isinstance(doc, list):
        return not doc
    if not isinstance(doc, dict):
        return False
    return all(isinstance(v, (dict, list)) and not v for k, v in doc.items() if k != "_meta")


def ledger_is_empty(root: Path, key: str) -> bool:
    """#6591: does the registered/discovered ledger at `key` hold zero entries right now?"""
    path, _, symbol = key.partition("::")
    target = root / path
    if not symbol:
        return target.is_file() and data_ledger_is_empty(target)
    try:
        tree = ast.parse(target.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return False
    values = [v for name, v in _module_bindings(tree) if name == symbol]
    return bool(values) and is_empty_literal(values[-1])


def discover_residue_ledgers(root: Path = ROOT) -> List[str]:
    """Every module-level `*_RESIDUE` binding in a first-party Python file, as `path::SYMBOL`,
    plus every data-file ledger — each only while it HOLDS an entry (#6591: an empty ledger is
    not debt; its first entry makes it discoverable again, so the PR that re-opens it must
    register it)."""
    found: List[str] = []
    for rel in _tracked_py(root):
        try:
            tree = ast.parse((root / rel).read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        for name, value in _module_bindings(tree):
            if RESIDUE_NAME_RE.match(name) and not is_empty_literal(value):
                found.append(f"{rel}::{name}")
    for pattern in DATA_LEDGER_GLOBS:
        found.extend(p.relative_to(root).as_posix() for p in sorted(root.glob(pattern)) if p.is_file() and not data_ledger_is_empty(p))
    return sorted(set(found))


def _symbol_exists(root: Path, key: str) -> bool:
    path, _, symbol = key.partition("::")
    target = root / path
    if not target.is_file():
        return False
    if not symbol:
        return True
    return re.search(rf"^{re.escape(symbol)}\s*[:=]", target.read_text(encoding="utf-8"), re.M) is not None


def registry_findings(
    registry: Optional[Dict[str, Dict[str, Any]]] = None,
    discovered: Optional[Iterable[str]] = None,
    root: Path = ROOT,
) -> List[str]:
    """Pure over its inputs. Every way the residue registry fails its contract."""
    reg = RESIDUE_LEDGERS if registry is None else registry
    found = discover_residue_ledgers(root) if discovered is None else list(discovered)
    problems: List[str] = []
    for key, entry in sorted(reg.items()):
        missing = [f for f in REQUIRED_FIELDS if not str((entry or {}).get(f) or "").strip()]
        if missing:
            problems.append(f"{key}: missing {', '.join(missing)} — a residue ledger carries a carrier, a condition and an expiry")
            continue
        if not re.fullmatch(r"#\d+", entry["carrier"].strip()):
            problems.append(f"{key}: carrier {entry['carrier']!r} is not an issue `#N`")
        declared, expires = parse_day_literal(entry["declared"]), parse_day_literal(entry["expires"])
        if declared is None or expires is None:
            problems.append(f"{key}: declared/expires must be YYYY-MM-DD (got {entry['declared']!r}/{entry['expires']!r})")
        elif not (declared < expires and (expires - declared).days <= MAX_EXPIRY_DAYS):
            problems.append(f"{key}: expires {expires} must fall within {MAX_EXPIRY_DAYS} days after declared {declared}")
        if not (root / entry["consumer"]).is_file():
            problems.append(f"{key}: shrink consumer {entry['consumer']} does not exist")
        elif (key.partition("::")[2] or Path(key).name) not in (root / entry["consumer"]).read_text(encoding="utf-8"):
            problems.append(f"{key}: shrink consumer {entry['consumer']} never names the ledger it is supposed to hold")
        if not _symbol_exists(root, key):
            problems.append(f"{key}: registered ledger does not exist (phantom entry)")
        elif ledger_is_empty(root, key):
            problems.append(
                f"{key}: the ledger is EMPTY — drained; delete its RESIDUE_LEDGERS row (an empty ledger carries no debt, "
                "and its first new entry makes discovery demand a fresh registration, #6591)"
            )
    for key in found:
        if key not in reg:
            problems.append(f"{key}: a residue ledger that is NOT in RESIDUE_LEDGERS — register it with a carrier, condition and expiry")
    return problems


def _retirement_defects(value: Any, root: Path, names: str) -> List[str]:
    """What is wrong with one `(ruling day, reason, guard path)` at-rest retirement, if anything (#6654)."""
    if not (isinstance(value, tuple) and len(value) == 3 and all(isinstance(v, str) and v.strip() for v in value)):
        return ["must be (ruling YYYY-MM-DD, reason, guard path), every part non-empty"]
    ruled, reason, guard = value
    problems: List[str] = []
    if parse_day_literal(ruled) is None:
        problems.append(f"ruling day {ruled!r} is not YYYY-MM-DD")
    if "#6654" not in reason or len(reason) < 120:
        problems.append("the reason must cite #6654 and say, for this row alone, why its date guards nothing live")
    target = root / guard
    if not target.is_file():
        problems.append(f"guard {guard} does not exist — a row may be retired only while a named check still holds it")
    elif names not in target.read_text(encoding="utf-8"):
        problems.append(f"guard {guard} never names {names!r}, so it cannot be what still holds it")
    return problems


def retirement_findings(
    registry: Optional[Dict[str, Dict[str, Any]]] = None,
    retired_demotes: Optional[Dict[str, Tuple[str, str, str]]] = None,
    proportionality_text: Optional[str] = None,
    root: Path = ROOT,
) -> List[str]:
    """Pure over its inputs. Every at-rest retirement (#6654) that breaks its contract: malformed, a guard that
    does not exist or does not name its ledger, a reason shared with another row (no blanket waivers, owner rule
    2026-12-07), or a retired `demote_by:` key that names no live dated Load-bearing row, or one with no
    `demote_when:` left."""
    reg = RESIDUE_LEDGERS if registry is None else registry
    dem = RETIRED_DEMOTE_BY if retired_demotes is None else retired_demotes
    ptext = _proportionality_text(root) if proportionality_text is None else proportionality_text
    problems: List[str] = []
    seen: Dict[str, str] = {}
    for key, entry in sorted(reg.items()):
        value = (entry or {}).get(RETIRED_AT_REST_FIELD)
        if value is None:
            continue
        names = key.partition("::")[2] or Path(key).name
        problems += [f"{key}: retired_at_rest {p}" for p in _retirement_defects(value, root, names)]
        if isinstance(value, tuple) and len(value) == 3:
            other = seen.setdefault(str(value[1]), key)
            if other != key:
                problems.append(f"{key}: retired_at_rest shares its reason with {other} — each row carries its own (no blanket waivers)")
    rows = {demote_row_key(sub): row for sub, row in load_bearing_rows(ptext)}
    for key, value in sorted(dem.items()):
        row = rows.get(key)
        if row is None or not DEMOTE_BY_RE.search(row):
            problems.append(f"{key}: RETIRED_DEMOTE_BY names no Load-bearing row carrying `demote_by:` (phantom — delete the entry)")
        elif not DEMOTE_WHEN_RE.search(row):
            problems.append(f"{key}: a row may retire its `demote_by:` date only while it keeps a `demote_when:` condition")
        problems += [f"{key}: RETIRED_DEMOTE_BY {p}" for p in _retirement_defects(value, root, "evening_checkin")]
        if isinstance(value, tuple) and len(value) == 3:
            other = seen.setdefault(str(value[1]), key)
            if other != key:
                problems.append(f"{key}: RETIRED_DEMOTE_BY shares its reason with {other} — each row carries its own")
    return problems


def _is_retired(value: Any) -> bool:
    """The probe's own reading: a well-formed (day, reason, guard) tuple. A malformed one stays LIVE (fail-closed)."""
    return isinstance(value, tuple) and len(value) == 3 and parse_day_literal(value[0]) is not None


def retired_at_rest(
    registry: Optional[Dict[str, Dict[str, Any]]] = None,
    retired_demotes: Optional[Dict[str, Tuple[str, str, str]]] = None,
    proportionality_text: Optional[str] = None,
) -> List[str]:
    """Printable lines for every retired-at-rest row the probe skips (#6654) — never a red, always visible."""
    reg = RESIDUE_LEDGERS if registry is None else registry
    dem = RETIRED_DEMOTE_BY if retired_demotes is None else retired_demotes
    ptext = _proportionality_text() if proportionality_text is None else proportionality_text
    out = [
        f"residue ledger {key} — review dated {entry.get('expires')} retired {entry[RETIRED_AT_REST_FIELD][0]}; still held by {entry[RETIRED_AT_REST_FIELD][2]}"
        for key, entry in sorted(reg.items())
        if _is_retired((entry or {}).get(RETIRED_AT_REST_FIELD))
    ]
    for sub, row in load_bearing_rows(ptext):
        value = dem.get(demote_row_key(sub))
        m = DEMOTE_BY_RE.search(row)
        if m and _is_retired(value):
            out.append(f"proportionality row {sub[:80]!r} — demote_by {m.group(1)} retired {value[0]}; its demote_when stays")
    return out


def dated_obligation_findings(dated: Optional[Dict[Tuple[str, str], Dict[str, str]]] = None) -> List[str]:
    reg = DATED_OBLIGATIONS if dated is None else dated
    problems: List[str] = []
    for (rel, day), entry in sorted(reg.items()):
        expires, declared = parse_day_literal(day), parse_day_literal((entry or {}).get("declared"))
        if rel not in OBLIGATION_SURFACES:
            problems.append(f"{rel}@{day}: not a governed obligation surface")
        if expires is None or declared is None:
            problems.append(f"{rel}@{day}: the date and `declared` must be YYYY-MM-DD")
        elif not (declared <= expires and (expires - declared).days <= MAX_EXPIRY_DAYS):
            problems.append(f"{rel}@{day}: a dated home must fall within {MAX_EXPIRY_DAYS} days of `declared` {declared}")
        if not str((entry or {}).get("what") or "").strip():
            problems.append(f"{rel}@{day}: `what` must say what is due on that date")
    return problems


# ── 3. the probe the calendar runs ─────────────────────────────────────────────────────────
def expired_carriers(
    today: date,
    registry: Optional[Dict[str, Dict[str, Any]]] = None,
    dated: Optional[Dict[Tuple[str, str], Dict[str, str]]] = None,
    proportionality_text: Optional[str] = None,
    retired_demotes: Optional[Dict[str, Tuple[str, str, str]]] = None,
) -> List[str]:
    """Pure over its inputs. Every residue ledger, dated obligation and Load-bearing
    `demote_by:` row strictly past its date on `today` (the file is read only when
    `proportionality_text` is None) — except a row retired at rest (#6654), which
    `retired_at_rest()` prints instead."""
    reg = RESIDUE_LEDGERS if registry is None else registry
    dreg = DATED_OBLIGATIONS if dated is None else dated
    dem = RETIRED_DEMOTE_BY if retired_demotes is None else retired_demotes
    ptext = _proportionality_text() if proportionality_text is None else proportionality_text
    out: List[str] = []
    for sub, row in load_bearing_rows(ptext):
        m = DEMOTE_BY_RE.search(row)
        if not m or _is_retired(dem.get(demote_row_key(sub))):  # #6654: a retired demote_by never reds
            continue
        day = parse_day_literal(m.group(1))
        if day is None or is_past(day, today):
            out.append(f"proportionality row {sub[:120]!r} — demote_by {day or 'UNPARSEABLE'} has passed: demote it, or re-date it")
    for key, entry in sorted(reg.items()):
        if _is_retired((entry or {}).get(RETIRED_AT_REST_FIELD)):  # #6654: retired at rest — printed, never red
            continue
        exp = parse_day_literal((entry or {}).get("expires"))
        if exp is None or is_past(exp, today):
            out.append(f"residue ledger {key} — expires {exp or 'UNPARSEABLE'} (carrier {(entry or {}).get('carrier', '?')})")
    for (rel, day), entry in sorted(dreg.items()):
        exp = parse_day_literal(day)
        if exp is None or is_past(exp, today):
            out.append(f"dated obligation {rel} @ {day} — {(entry or {}).get('what', '?')}")
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--keys", action="store_true", help="print every current unhomed obligation key")
    ap.add_argument("--demote-keys", action="store_true", help="print every Load-bearing row key with no demote field")
    ap.add_argument("--expired", action="store_true", help="the calendar probe: exit 1 if any entry is past its expiry")
    ap.add_argument("--today", default=None)
    args = ap.parse_args(argv)
    if args.keys:
        for key, excerpt, _reason in live_unhomed_obligations():
            print(f"{key}\t{excerpt}")
        return 0
    if args.demote_keys:
        for key, subsystem in rows_missing_demote_field(_proportionality_text()):
            print(f"{key}\t{subsystem}")
        return 0
    if args.expired:
        today = parse_day_literal(args.today) if args.today else date.today()
        if today is None:
            print(f"--today {args.today!r} is not YYYY-MM-DD")
            return 2
        lapsed = expired_carriers(today)
        for line in lapsed:
            print(f"EXPIRED  {line}")
        for line in retired_at_rest():
            print(f"RETIRED  {line}")
        print(f"{len(lapsed)} expired carrier(s) as of {today}")
        return 1 if lapsed else 0
    unhomed = live_unhomed_obligations()
    problems = registry_findings() + dated_obligation_findings() + retirement_findings()
    print(f"obligations unhomed on governed surfaces: {len(unhomed)}")
    print(f"Load-bearing proportionality rows with no demote_by/demote_when: {len(rows_missing_demote_field(_proportionality_text()))}")
    print(f"residue ledgers registered: {len(RESIDUE_LEDGERS)} · dated obligations: {len(DATED_OBLIGATIONS)}")
    for p in problems:
        print(f"PROBLEM  {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
