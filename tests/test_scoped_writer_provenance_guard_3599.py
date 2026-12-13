"""tests/test_scoped_writer_provenance_guard_3599.py — the per-entrant scoped-writer guard (#3599 box 2).

WHAT THIS IS
  The #2119 guard asserts that a writer landing a NEW row on `COACH#`/`ENSEMBLE#` calls
  `experiment_stamp()`. Its scope is those two prefixes and nothing else, which leaves the
  partitions the 2026-09-05 forensic RCA actually indicted — the `USER#matthew#SOURCE#*`
  EXPERIMENT_SCOPED families — with no writer-side contract at all. #3513 (`insight_writer`
  never adopted a stamp; measured live at 109 unstamped rows), #3877 (the nudge writer) and
  this box are all the same shape. This file is that contract for the SOURCE tier.

WHAT A "SCOPED SOURCE WRITER" IS, AND WHO RULES ON IT
  A producer-dir function that calls `<expr>.put_item(...)` and names a `#SOURCE#<name>`
  family, where THE LIVE CENSUS says that family is EXPERIMENT_SCOPED. The ruling comes
  from `deploy/generated/pk_family_census.json`'s measured representative row — a real pk
  and a real sk off the live table — never from a synthetic sk invented here. That matters:
  `classify()` is sk-dependent, so grading `COACH#outbound_events` against a made-up
  `DATE#…` sk returns EXPERIMENT_SCOPED while its real `EVENT#…` rows are SYSTEM_STATE.
  A guard that invents its own fixture invents its own defects (fixture-must-be-the-wire).

THE THREE PROVENANCE CLASSES (the distinction is the point, #3598)
  * `stamped`      — `experiment_stamp_for` / `experiment_stamp` / `tag_record`, directly or
                     through a same-module private delegate. All three derive the phase from
                     the WRITE'S OWN DATE, so a countdown-window write cannot claim the
                     experiment it precedes.
  * `hand-stamped` — a literal `"phase"` key the writer sets itself. Not nothing, and not the
                     contract either: `{"phase": "experiment"}` written between the wipe and
                     genesis is exactly the row #3598 retired the constant default for.
  * `none`         — no provenance. The row relies entirely on the reset-time tagger.

  Green means "stamped". There is no waiver: the dated residue ledger this guard was sealed
  with (`ledgers/scoped_writer_residue_3599.py`, ten lines on 2026-09-20) drained to zero —
  nine writers stamped on 2026-12-10 (#6591), the last, `deploy/restart_ledger_reset.py::main`,
  on 2026-12-12 (#6594) — and was retired with its residue clauses (expiry, shrink, class
  change). A new `none` or `hand-stamped` writer reds until it routes its put through the
  stamp; reopening a waiver is a new ledger, registered in
  `scripts/obligation_carriers.py::RESIDUE_LEDGERS` with a carrier and an expiry.

WHAT THE GUARD CAN AND CANNOT SEE — measured, not asserted
  `reach_census()` is the honest version of the #3877 measurement comment, re-run with THIS
  guard's helpers. A pk assembled purely at runtime (a parameter, a dict field, a helper
  return) is invisible to any AST rule, and this file does not pretend otherwise:
  `test_a_runtime_assembled_pk_is_unobserved_by_this_guard` is an `xfail(strict=True)`, so
  the blind spot is a recorded fact that reds the day someone closes it and forgets to say
  so. What this guard DID close relative to #2119's helpers is the one-hop cases: the
  `#SOURCE#<name>` fragment inside an f-string whose user segment is a variable, and a
  module-level pk constant (`insight_writer._PK`) referenced by the writer.

WHY PRE-MERGE (tests/conftest.py::_PREMERGE_EXTRA_FILES)
  The verdict depends only on the repo tree, and the defect is introduced by the very PR
  that adds a writer. Post-merge is after the unstamped rows exist.
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PRODUCER_DIRS = [ROOT / "lambdas", ROOT / "mcp", ROOT / "deploy", ROOT / "scripts"]
EXCLUDED_DIRS = [ROOT / "deploy" / "archive"]  # retired one-shots, same exclusion as #2119
CENSUS_ARTIFACT = ROOT / "deploy" / "generated" / "pk_family_census.json"

# The stamping calls that satisfy the contract. Same vocabulary as the #2119 guard plus
# `tag_record` — the compute tier's equivalent chokepoint (it resolves `phase` from the
# write's own date and is what #3513 named as the thing insight_writer never adopted).
STAMP_CALLS = ("experiment_stamp", "experiment_stamp_for", "tag_record")

# The marker a `USER#…#SOURCE#<name>` pk is built from.
SOURCE_MARKER = "#SOURCE#"
_SOURCE_RE = re.compile(re.escape(SOURCE_MARKER) + r"([A-Za-z0-9_]+)")


@dataclass(frozen=True)
class Writer:
    """One producer function that lands a row on an EXPERIMENT_SCOPED SOURCE partition."""

    key: str  # "<path>::<function>"
    sources: tuple  # the SOURCE families it names, sorted
    provenance: str  # "stamped" | "hand-stamped" | "none"


# ── AST helpers ──────────────────────────────────────────────────────────────


def _str_chunks(node: ast.AST) -> list[str]:
    """The literal string pieces of a Constant or an f-string. An f-string's literal
    chunks survive its runtime holes, which is why `f"USER#{uid}#SOURCE#chronicle"` is
    readable here while its full pk value is not."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        return [v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str)]
    return []


def _all_chunks(node: ast.AST) -> list[str]:
    out: list[str] = []
    for n in ast.walk(node):
        out += _str_chunks(n)
    return out


def _string_bindings(tree: ast.AST) -> dict:
    """name -> literal string chunks, for every module-scoped string assignment in the
    file — the ONE hop this guard resolves. Includes assignments made inside a function
    (the `global _PK; _PK = f"…"` initialiser shape `content/insight_writer.py` uses),
    because the binding is module-scoped wherever the statement sits. First binding wins;
    a name rebound to two different partitions is not a shape this repo has."""
    out: dict = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            chunks = _str_chunks(n.value)
            if chunks:
                out.setdefault(n.targets[0].id, chunks)
        if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.value is not None:
            chunks = _str_chunks(n.value)
            if chunks:
                out.setdefault(n.target.id, chunks)
    return out


def _functions(tree: ast.AST) -> dict:
    out: dict = {}
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[n.name] = n
    return out


def _put_item_calls(node: ast.AST) -> list:
    return [n for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "put_item"]


def _private_delegates(node: ast.AST) -> list:
    return [n for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id.startswith("_")]


def _stamps_directly(node: ast.AST) -> bool:
    """True iff a STAMP_CALLS call node appears in the subtree. AST, not substring — a
    docstring that merely mentions `experiment_stamp()` is not a stamp."""
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name) and f.id in STAMP_CALLS:
                return True
            if isinstance(f, ast.Attribute) and f.attr in STAMP_CALLS:
                return True
    return False


def _hand_stamps(node: ast.AST) -> bool:
    """True iff the function writes a literal `phase` key itself — `{"phase": …}` or
    `item["phase"] = …`."""
    for n in ast.walk(node):
        if isinstance(n, ast.Dict):
            for k in n.keys:
                if isinstance(k, ast.Constant) and k.value == "phase":
                    return True
        if isinstance(n, ast.Subscript):
            s = n.slice
            if isinstance(s, ast.Constant) and s.value == "phase":
                return True
    return False


def _provenance(fn: ast.AST, functions: dict) -> str:
    """The provenance class of one writer, resolving one hop into a same-module private
    delegate (the `_stamp(pk, sk)` / `_put_item(...)` pattern the coach tier uses)."""
    if _stamps_directly(fn):
        return "stamped"
    for call in _private_delegates(fn):
        callee = functions.get(call.func.id)
        if callee is not None and _stamps_directly(callee):
            return "stamped"
    return "hand-stamped" if _hand_stamps(fn) else "none"


# ── the scan ─────────────────────────────────────────────────────────────────


def scoped_source_classes() -> dict:
    """{source_name: class} from the COMMITTED live census — the measured ruling on which
    SOURCE families are EXPERIMENT_SCOPED. Refuses an artifact that cannot rule (a guard
    whose population is empty is a guard that passes by having nothing to check)."""
    families = (json.loads(CENSUS_ARTIFACT.read_text(encoding="utf-8")) or {}).get("families") or {}
    classes = {fam.split("#", 1)[1]: facet.get("class") for fam, facet in families.items() if fam.startswith("SOURCE#")}
    scoped = [s for s, c in classes.items() if c == "experiment_scoped"]
    assert (
        len(scoped) >= 20
    ), f"only {len(scoped)} EXPERIMENT_SCOPED SOURCE families in the committed census — truncated, not the live table"
    return classes


def scan_module(rel_path: str, src: str, classes: dict) -> list:
    """Every scoped-source writer in ONE module's source text. The single core the repo
    sweep and the scratch-module controls both run — a control that exercised a private
    copy would prove nothing about what ships."""
    try:
        tree = ast.parse(src)
    except (SyntaxError, ValueError):
        return []
    functions = _functions(tree)
    bindings = _string_bindings(tree)
    out: list = []
    for name, fn in functions.items():
        if not _put_item_calls(fn):
            continue
        chunks = _all_chunks(fn)
        for n in ast.walk(fn):
            if isinstance(n, ast.Name) and n.id in bindings:
                chunks += bindings[n.id]
        sources = {s for chunk in chunks for s in _SOURCE_RE.findall(chunk)}
        scoped = tuple(sorted(s for s in sources if classes.get(s) == "experiment_scoped"))
        if scoped:
            out.append(Writer(key=f"{rel_path}::{name}", sources=scoped, provenance=_provenance(fn, functions)))
    return out


def _producer_files() -> list:
    seen: list = []
    for base in PRODUCER_DIRS:
        for path in sorted(base.rglob("*.py")):
            if any(excl in path.parents for excl in EXCLUDED_DIRS) or path in seen:
                continue
            seen.append(path)
    return seen


def scan_repo(classes: dict | None = None) -> list:
    classes = classes if classes is not None else scoped_source_classes()
    out: list = []
    for path in _producer_files():
        try:
            src = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        out += scan_module(path.relative_to(ROOT).as_posix(), src, classes)
    return sorted(out, key=lambda w: w.key)


def reach_census() -> dict:
    """What this guard can and cannot see, measured with its OWN helpers — the #3877
    comment's census, re-run. `put_item_functions` is the denominator; `pk_visible` is
    every writer naming a resolvable `#SOURCE#` family; `blind` is the remainder, whose
    pk exists only at runtime."""
    total = visible = 0
    blind_stamped = blind_unstamped = 0
    for path in _producer_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, ValueError, UnicodeDecodeError, OSError):
            continue
        functions = _functions(tree)
        bindings = _string_bindings(tree)
        for fn in functions.values():
            if not _put_item_calls(fn):
                continue
            total += 1
            chunks = _all_chunks(fn)
            for n in ast.walk(fn):
                if isinstance(n, ast.Name) and n.id in bindings:
                    chunks += bindings[n.id]
            if any(_SOURCE_RE.findall(chunk) for chunk in chunks):
                visible += 1
            elif _provenance(fn, functions) == "stamped":
                blind_stamped += 1
            else:
                blind_unstamped += 1
    return {
        "put_item_functions": total,
        "source_pk_visible": visible,
        "blind_stamped": blind_stamped,
        "blind_unstamped": blind_unstamped,
    }


# ── the verdict ──────────────────────────────────────────────────────────────


def findings(writers: list) -> list:
    """Every reason this guard would red, as readable strings: a scoped writer whose
    provenance is `none` or `hand-stamped`. The residue clauses (a dated waiver, its
    expiry, the shrink consumer, a class change) left with the drained ledger (#6594)."""
    return sorted(
        f"UNSTAMPED {w.key} writes EXPERIMENT_SCOPED {list(w.sources)} with provenance={w.provenance!r} — "
        "route its put through experiment_stamp_for (or experiment_stamp/tag_record)"
        for w in writers
        if w.provenance != "stamped"
    )


# ── the real tree ────────────────────────────────────────────────────────────


def test_every_scoped_source_writer_stamps():
    """The Set guard. A new writer landing an unstamped row on an EXPERIMENT_SCOPED
    SOURCE partition reds on the PR that adds it."""
    writers = scan_repo()
    assert len(writers) >= 15, f"only {len(writers)} scoped source writers found — the sweep has gone blind, not the repo clean"
    problems = findings(writers)
    assert not problems, "scoped-writer provenance (#3599 box 2):\n  " + "\n  ".join(problems)


def test_the_census_rules_the_class_not_a_synthetic_sk():
    """The ruling is the live census's, and it is not "everything under SOURCE# is
    scoped": `platform_memory` is CROSS_PHASE on the same measured artifact, so a guard
    that flagged every SOURCE writer would be flagging rows whose correct stamp is {}."""
    classes = scoped_source_classes()
    assert classes.get("insights") == "experiment_scoped"
    assert classes.get("chronicle") == "experiment_scoped"
    assert classes.get("platform_memory") == "cross_phase"


def test_insight_writer_the_3513_fix_is_visible_through_the_one_hop_constant():
    """#3513's shipped fix is a real fixed instance of this class, and the ONLY reason
    this guard can see it is the module-constant hop (`_PK` is bound in `init()`, never in
    the writer's own body). Without that hop the writer is invisible and a regression
    there would be silent — the exact thing #3877 measured and could not fix."""
    src = (ROOT / "lambdas" / "content" / "insight_writer.py").read_text(encoding="utf-8")
    writers = {w.key: w for w in scan_module("lambdas/content/insight_writer.py", src, scoped_source_classes())}
    w = writers.get("lambdas/content/insight_writer.py::write_insight")
    assert w is not None, "write_insight is no longer visible to the guard — the one-hop pk resolution regressed"
    assert w.sources == ("insights",)
    assert w.provenance == "stamped"


def test_the_reset_ledger_writer_is_stamped():
    """#6594: the last writer the retired ledger waived. It reads `stamped` because `main`
    reaches `experiment_stamp_for` through its private `_row_stamps` delegate — the one hop
    this guard resolves. Named so a refactor that moves the stamp out of reach reds here
    with the writer's name rather than as an anonymous UNSTAMPED line."""
    writers = {w.key: w for w in scan_repo()}
    w = writers.get("deploy/restart_ledger_reset.py::main")
    assert w is not None, "restart_ledger_reset.main is no longer visible to the guard (its LEDGER_PK binding moved?)"
    assert w.sources == ("ledger",)
    assert w.provenance == "stamped"


# ── non-vacuity: the three legs box 2 names, on the wire shape ───────────────
#
# The pk in each scratch module is the REAL one from the census artifact
# (`USER#matthew#SOURCE#insights`), not a made-up partition, and each control runs
# `scan_module` — the same function the repo sweep runs.

_SCRATCH_UNSTAMPED = '''
def _write_scratch_insight(table, insight_id, text):
    """A scratch writer with no provenance at all — the #3513 defect, reconstructed."""
    item = {
        "pk": "USER#matthew#SOURCE#insights",
        "sk": f"INSIGHT#{insight_id}",
        "text": text,
        "status": "open",
    }
    table.put_item(Item=item)
'''

_SCRATCH_TAGGED = '''
def _write_scratch_insight(table, insight_id, text):
    """The same writer wrapped in tag_record — the contract satisfied."""
    from common.compute_metadata import tag_record

    item = tag_record(
        {
            "pk": "USER#matthew#SOURCE#insights",
            "sk": f"INSIGHT#{insight_id}",
            "text": text,
            "status": "open",
        },
        source_id="insights",
    )
    table.put_item(Item=item)
'''

_SCRATCH_RUNTIME_PK = '''
def _write_scratch_row(table, pk, insight_id, text):
    """The pk arrives as an ARGUMENT. Same partition at runtime, no literal anywhere —
    the shape no AST rule can rule on."""
    table.put_item(Item={"pk": pk, "sk": f"INSIGHT#{insight_id}", "text": text})
'''


def test_a_scratch_writer_to_source_insights_with_no_stamp_is_flagged():
    """Box 2 leg 1 — red."""
    writers = scan_module("scratch/insights_writer.py", _SCRATCH_UNSTAMPED, scoped_source_classes())
    assert [w.provenance for w in writers] == ["none"], writers
    problems = findings(writers)
    assert any("UNSTAMPED scratch/insights_writer.py::_write_scratch_insight" in p for p in problems), problems


def test_the_same_scratch_writer_wrapped_in_tag_record_is_green():
    """Box 2 leg 2 — green. Same module, same partition, one call different."""
    writers = scan_module("scratch/insights_writer.py", _SCRATCH_TAGGED, scoped_source_classes())
    assert [w.provenance for w in writers] == ["stamped"], writers
    assert findings(writers) == []


def test_a_hand_written_phase_key_is_not_counted_as_a_stamp():
    """#3598's class kept separate from `none`: a literal phase the writer types itself
    can claim the experiment for a pre-genesis write, so it is never green."""
    src = _SCRATCH_UNSTAMPED.replace('"status": "open",', '"status": "open",\n        "phase": "experiment",')
    writers = scan_module("scratch/insights_writer.py", src, scoped_source_classes())
    assert [w.provenance for w in writers] == ["hand-stamped"], writers
    assert any(p.startswith("UNSTAMPED") for p in findings(writers))


@pytest.mark.xfail(
    strict=True, reason="UNOBSERVED (#3599): a pk assembled only at runtime is invisible to any AST rule — see reach_census()"
)
def test_a_runtime_assembled_pk_is_unobserved_by_this_guard():
    """The blind spot, recorded as a failing expectation rather than an absence. If a
    future widening resolves this shape, this test XPASSes and `strict=True` reds — the
    guard's stated reach and its real reach cannot drift apart silently."""
    writers = scan_module("scratch/runtime_pk.py", _SCRATCH_RUNTIME_PK, scoped_source_classes())
    assert writers, "a runtime-assembled pk is now visible"


def test_the_guards_reach_is_measured_and_still_partial():
    """The number in the PR body has a home in the tree. This asserts the SHAPE of the
    measurement (a real denominator, a real blind set), not the exact figures, which move
    with every writer added — the figures are what `reach_census()` prints on demand."""
    census = reach_census()
    assert census["put_item_functions"] >= 150, census
    assert census["source_pk_visible"] >= 40, census
    assert census["blind_unstamped"] > 0, "the blind set is empty — either the repo changed profoundly or this measurement broke"


# ── #5931: a tag_record caller never puts a non-string under the provenance `phase` key ──
# The `stamped` class above trusts `tag_record` to own `phase`. It did not, when a writer
# had already put a DOMAIN value there: state_of_matthew stored its #1086 day/week/stage map
# under `phase`, the old tagger preserved any pre-set key, and `singleton_visible` rejected
# every cycle row, so /api/state_of_matthew served unavailable all cycle. tag_record now
# overwrites a non-string pre-set (tests/test_tag_record_phase_shape_5931.py holds the runtime
# and live-shape half); this sweep keeps the domain value from being written there at all.


def _is_phase_key(node) -> bool:
    return isinstance(node, ast.Constant) and node.value == "phase"


def _is_str_literal(node) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def non_string_phase_lines(src: str) -> list:
    """Lines where a `"phase"` dict key or `x["phase"] =` target gets a non-string-literal value."""
    hits = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Dict):
            hits += [v.lineno for k, v in zip(node.keys, node.values) if k is not None and _is_phase_key(k) and not _is_str_literal(v)]
        elif isinstance(node, ast.Assign) and not _is_str_literal(node.value):
            hits += [node.lineno for t in node.targets if isinstance(t, ast.Subscript) and _is_phase_key(t.slice)]
    return hits


def calls_tag_record(src: str) -> bool:
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Call):
            fn = node.func
            if (fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", None)) == "tag_record":
                return True
    return False


def tag_record_callers() -> list:
    out = []
    for path in _producer_files():
        if path.name == "compute_metadata.py":
            continue  # the tagger itself writes `record["phase"] = phase` by design
        try:
            src = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if "tag_record" in src and calls_tag_record(src):
            out.append(path)
    return out


def test_no_tag_record_caller_puts_a_non_string_under_phase():
    callers = tag_record_callers()
    names = {p.name for p in callers}
    # Bound the population so an empty sweep cannot pass vacuously (16 modules when written).
    assert "state_of_matthew_lambda.py" in names and len(callers) >= 10, sorted(names)
    offenders = [f"{p.relative_to(ROOT).as_posix()}:{ln}" for p in callers for ln in non_string_phase_lines(p.read_text(encoding="utf-8"))]
    assert not offenders, (
        "#5931: a tag_record caller sets `phase` to a non-string value. `phase` is the provenance attribute "
        "singleton_visible / with_phase_filter compare against; rename the domain field (e.g. `phase_context`): "
        f"{offenders}"
    )


def test_the_5931_sweep_flags_the_pre_fix_state_of_matthew_source():
    """Must-fail control: put the #1086 map back under `phase` and the sweep sees both writes."""
    src = (ROOT / "lambdas" / "compute" / "state_of_matthew_lambda.py").read_text(encoding="utf-8")
    assert '"phase_context":' in src
    reverted = src.replace('"phase_context":', '"phase":')
    assert calls_tag_record(reverted)
    assert len(non_string_phase_lines(reverted)) >= 2  # assemble_state + build_summary_item
    # a string literal is NOT flagged — the rule is "non-string", not "any phase key"
    assert non_string_phase_lines('x = {"phase": "experiment"}\ny = {}\ny["phase"] = "pilot"\n') == []


# premerge-gate: 3599 box 2: the SOURCE-tier sibling of the guard above — an AST sweep of lambdas/ mcp/ deploy/ scripts/ for every put_item writer landing a row on an EXPERIMENT_SCOPED `USER#matthew#SOURCE#*` partition with no write-time stamp. Pre-merge for the same reason as its #2119 sibling: the defect arrives in the diff of the PR that adds the writer, and post-merge is after the unstamped rows exist (#3513 m
