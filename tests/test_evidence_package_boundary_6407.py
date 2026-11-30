"""#6407 — the evidence package is an OWNER-PRIVATE artefact and is built dark.

Two structural facts, read from the tree:
  * nothing under `lambdas/` or `mcp/` imports the evidence modules yet except the modules themselves
    (dark: no handler, schedule or tool reads a package). A consuming lane adds itself to
    `ALLOWED_IMPORTERS` deliberately, in the PR that makes it a reader;
  * no module of the public publishing pipeline (`web.`, `content.`) may ever be on that list or reach
    the modules through any chain of imports.
"""

# premerge-gate: sweeps lambdas/ and mcp/ (rglob) for importers of the owner-private evidence modules

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVIDENCE_MODULES = frozenset(
    {
        "intelligence.evidence_package",
        "intelligence.evidence_core",
        "intelligence.evidence_sections",
        "intelligence.evidence_reads",
        "intelligence.evidence_claim_check",
    }
)
#: Modules outside those that may import them. #6394 adds the daily exception note: the pure note and the
#: daily-brief glue that builds a package, renders the note and stores the snapshot on the private run row.
ALLOWED_IMPORTERS: frozenset = frozenset(
    {
        "intelligence.evidence_render",  # #6395: the one compact rendering of a package for a model
        "intelligence.daily_note",  # #6394: the deterministic daily exception note (dark)
        "emails.brief_note_trial",  # #6394: the daily-brief glue that builds, renders and stores the snapshot (dark)
        "intelligence.weekly_assessment",  # #6395: the integrated weekly assessment (dark)
        "emails.weekly_assessment_mail",  # #6395: the owner's Sunday mail that carries it (dark)
    }
)
#: Owner-private modules that read a package as a dict WITHOUT importing the generator; the public pipeline may
#: not reach these either. None today: the compact rendering imports the generator, so the closure covers it.
PRIVATE_CONSUMERS: frozenset = frozenset()
#: #6394: the stored snapshot lives on the brief's private run row. The one public-pipeline module that touches
#: that partition spends a TOKEN# row and stamps an answer on a SEND# row; it may never read one back.
RUN_ROW_PARTITION = "brief_trial"
RUN_ROW_WEB_MODULE = "site_api_brief_response.py"
#: The public publishing pipeline: never a reader, directly or through another module.
PUBLIC_ROOT_PACKAGES = ("web.", "content.")


def _import_graph() -> dict[str, set[str]]:
    mods: dict[str, Path] = {}
    for p in (ROOT / "lambdas").rglob("*.py"):
        mods[".".join(p.relative_to(ROOT / "lambdas").with_suffix("").parts).removesuffix(".__init__")] = p
    for p in (ROOT / "mcp").rglob("*.py"):
        mods[".".join(p.relative_to(ROOT).with_suffix("").parts)] = p
    graph: dict[str, set[str]] = {}
    for name, p in mods.items():
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        deps: set[str] = set()
        for n in ast.walk(tree):  # lazy (in-function) imports count: a lazy reader is still a reader
            if isinstance(n, ast.Import):
                deps |= {a.name for a in n.names if a.name in mods}
            elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
                deps |= {n.module} & set(mods) | {f"{n.module}.{a.name}" for a in n.names if f"{n.module}.{a.name}" in mods}
        graph[name] = deps
    return graph


def _closure(graph: dict[str, set[str]], roots: list[str]) -> set[str]:
    seen, stack = set(roots), list(roots)
    while stack:
        for d in graph.get(stack.pop(), ()):
            if d not in seen:
                seen.add(d)
                stack.append(d)
    return seen


def _offenders(graph: dict[str, set[str]]) -> tuple[set[str], set[str]]:
    importers = {m for m, deps in graph.items() if deps & EVIDENCE_MODULES and m not in EVIDENCE_MODULES}
    public_roots = [m for m in graph if m.startswith(PUBLIC_ROOT_PACKAGES)]
    public = {m for m in public_roots if _closure(graph, [m]) & (EVIDENCE_MODULES | PRIVATE_CONSUMERS)}
    return importers - ALLOWED_IMPORTERS, public


def test_the_evidence_package_is_dark_and_unreachable_from_the_public_pipeline():
    graph = _import_graph()
    assert EVIDENCE_MODULES <= set(graph), "the evidence modules were not found — vacuous guard"
    assert sum(1 for m in graph if m.startswith(PUBLIC_ROOT_PACKAGES)) > 50, "the public roots were not found — vacuous guard"
    assert not [m for m in ALLOWED_IMPORTERS if m.startswith(PUBLIC_ROOT_PACKAGES)], "a public-pipeline module is on the allowlist"
    unlisted, public = _offenders(graph)
    assert not unlisted, f"modules import the owner-private evidence package without being listed as a reader: {sorted(unlisted)}"
    assert not public, f"a public-pipeline module can reach the owner-private evidence package: {sorted(public)}"
    assert PRIVATE_CONSUMERS <= set(graph), "the private consumers were not found — vacuous guard"
    assert not _run_row_readers(), f"a public-pipeline module can read the private run row: {_run_row_readers()}"


def _run_row_readers(sources: dict | None = None) -> list:
    """Public-pipeline files that name the run-row partition and could return a stored row: any file but the
    answer door, or the answer door reading a SEND# row or asking an update to return attributes of one."""
    if sources is None:
        roots = [ROOT / "lambdas" / "web", ROOT / "lambdas" / "content"]
        sources = {str(p.relative_to(ROOT)): p.read_text(encoding="utf-8") for r in roots for p in r.rglob("*.py")}
    assert any(n.endswith(RUN_ROW_WEB_MODULE) for n in sources), "the answer door was not found — vacuous guard"
    bad = []
    for name, src in sources.items():
        if f"SOURCE#{RUN_ROW_PARTITION}" not in src and "trial_pk(" not in src:
            continue
        if not name.endswith(RUN_ROW_WEB_MODULE):
            bad.append(name)
            continue
        for call in ast.walk(ast.parse(src)):
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)):
                continue
            text = ast.unparse(call)
            if "SEND#" not in text and "evidence" not in text:
                continue
            if call.func.attr in ("get_item", "query", "scan", "batch_get_item") or "ReturnValues" in text:
                bad.append(f"{name}:{call.lineno}")
    return bad


def test_the_sweep_can_fail():
    graph = _import_graph()
    graph["emails.fake_reader"] = {"intelligence.evidence_package"}
    graph["coach.fake_bridge"] = {"intelligence.evidence_reads"}
    graph["web.site_api_fake"] = {"coach.fake_bridge"}
    unlisted, public = _offenders(graph)
    assert unlisted == {"emails.fake_reader", "coach.fake_bridge"} and public == {"web.site_api_fake"}
    graph["content.fake_writer"] = {"intelligence.evidence_render"}
    assert "content.fake_writer" in _offenders(graph)[1], "the compact rendering is private too: it imports the generator"
    door = "lambdas/web/" + RUN_ROW_WEB_MODULE
    reads = 'def f(table):\n    return table.get_item(Key={"pk": "USER#matthew#SOURCE#brief_trial", "sk": "SEND#" + day})\n'
    assert _run_row_readers({door: reads}) == [door + ":2"]
    assert _run_row_readers({door: "x = 1\n", "lambdas/web/other.py": 'PK = "USER#matthew#SOURCE#brief_trial"\n'}) == [
        "lambdas/web/other.py"
    ]
