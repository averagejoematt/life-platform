"""#5576 — the hand-edited config/training_phases.json is retired; the training phase has ONE source and ONE read.

# premerge-gate: a structural sweep of lambdas/ mcp/ deploy/ scripts/ cdk/ qa/ www/src/ site/assets/ — no reader of the retired phase file, and the PHASE#STATE key read in one place

Before #5576 three readers answered "what phase is Matthew in?" from two sources: the Hevy title read the evaluator's
PHASE#STATE row and fell back to the hand-set file; the site read the same row and fell back to the same file; the
evaluator seeded its first row from that file. Neither the evaluator's transition nor `manage_training_phase` ever wrote
the file, so any surviving fallback could split the Hevy title from the site the week the phase advances. Now:

  * the repo copy is gone (the S3 object stays — `config/` is delete-denied — and nothing reads it);
  * no shipped code (Python string literal, front-end text) names the file;
  * the PHASE#STATE key is used by exactly two modules: the evaluator that WRITES the row (`training.phase_evaluator`,
    which defines the key) and the ONE read (`training.routine_title.read_phase_state_row`, behind `current_phase`) —
    every other reader (the site, the coach packet, `plan_next_session`, `manage_training_phase`) goes through them;
  * the coach packet's phase brief and the title/site accessor name the same phase and start for the same row.
"""

from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lambdas"))
sys.path.insert(0, str(ROOT))

RETIRED = "training_phases.json"
PY_ROOTS = ("lambdas", "mcp", "deploy", "scripts", "cdk", "qa")
FRONT_END_ROOTS = ("www/src", "site/assets")
# The only modules allowed to name the STATE key: the writer that defines it, and the one read.
STATE_KEY_OWNERS = {"lambdas/training/phase_evaluator.py", "lambdas/training/routine_title.py"}


def _py_files(roots=PY_ROOTS):
    for root in roots:
        base = ROOT / root
        for dirpath, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in ("node_modules", "__pycache__", "cdk.out", ".venv")]
            for name in files:
                if name.endswith(".py"):
                    yield Path(dirpath) / name


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                ids.add(id(first.value))
    return ids


def retired_file_readers(files, root: Path = ROOT) -> list[str]:
    """Every non-docstring string literal naming the retired file — a key, a path, a log line that implies a read."""
    out = []
    for path in files:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        docs = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs and RETIRED in node.value:
                out.append(f"{path.relative_to(root)}:{node.lineno}")
    return out


def state_key_users(files, root: Path = ROOT) -> list[str]:
    """Every module outside the two owners that names the PHASE#STATE key (`SK_STATE`, or the literal key)."""
    out = []
    for path in files:
        rel = str(path.relative_to(root))
        if rel in STATE_KEY_OWNERS:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            named = (isinstance(node, ast.Attribute) and node.attr == "SK_STATE") or (isinstance(node, ast.Name) and node.id == "SK_STATE")
            literal = isinstance(node, ast.Constant) and node.value == "PHASE#STATE"
            if named or literal:
                out.append(f"{rel}:{node.lineno}")
    return out


def test_the_repo_copy_is_gone():
    assert not (ROOT / "config" / RETIRED).exists(), (
        "config/training_phases.json is back. It was retired by #5576: the training phase is the weekly evaluator's "
        "PHASE#STATE row (routine_title.current_phase); advance it with manage_training_phase override."
    )


def test_no_shipped_code_reads_the_retired_file():
    files = list(_py_files())
    assert len(files) > 500, f"the sweep found only {len(files)} Python files — it has gone blind"
    offenders = retired_file_readers(files)
    for root in FRONT_END_ROOTS:
        for dirpath, dirs, names in os.walk(ROOT / root):
            dirs[:] = [d for d in dirs if d != "node_modules"]
            for name in names:
                if name.endswith((".js", ".mjs", ".ts", ".astro", ".html", ".json")):
                    p = Path(dirpath) / name
                    if "training_phases" in p.read_text(encoding="utf-8", errors="ignore"):
                        offenders.append(str(p.relative_to(ROOT)))
    assert not offenders, f"the retired config/training_phases.json is named by shipped code (#5576): {offenders}"


def test_the_state_key_is_read_in_one_place():
    offenders = state_key_users(_py_files(("lambdas", "mcp")))
    assert not offenders, (
        "a module outside the evaluator (the writer) and routine_title.read_phase_state_row (the one read) names the "
        f"PHASE#STATE key — read the phase through routine_title.current_phase / read_phase_state_row instead: {offenders}"
    )


def test_the_sweeps_can_fail(tmp_path):
    """Non-vacuity: a planted reader of each kind is named."""
    planted = tmp_path / "planted.py"
    planted.write_text(
        '"""names training_phases.json in a docstring — allowed"""\n'
        "from training import phase_evaluator as pe\n"
        "KEY = 'config/training_phases.json'\n"
        "def f(t):\n"
        "    return t.get_item(Key={'sk': pe.SK_STATE}), 'PHASE#STATE'\n"
    )
    assert retired_file_readers([planted], tmp_path) == ["planted.py:3"]
    assert state_key_users([planted], tmp_path) == ["planted.py:5", "planted.py:5"]


def test_the_coach_brief_and_the_title_accessor_name_one_phase(monkeypatch):
    """The coach packet / plan_next_session phase brief (`phase_evaluator_leg.phase_brief_field`) and the title/site
    accessor (`routine_title.current_phase`) read the same row through the same GetItem and agree on phase + start."""
    from training import phase_evaluator as pe, routine_title as rt

    from mcp import phase_evaluator_leg as leg

    row = {"pk": pe.pk(), "sk": pe.SK_STATE, "stage": "build", "title": "Build", "since": "2026-11-16", "origin": "evaluator"}
    reads = []

    class _Table:
        def get_item(self, Key=None, **kw):
            reads.append(Key)
            return {"Item": dict(row)} if Key == {"pk": pe.pk(), "sk": pe.SK_STATE} else {}

        def query(self, **kw):
            return {"Items": []}

    table = _Table()
    monkeypatch.setattr(rt, "_table", lambda: table)
    monkeypatch.setattr(leg, "_charter_or_none", lambda: None)
    brief, status = leg.phase_brief_field(table)
    title, since, source = rt.current_phase()
    assert (brief["phase_title"], brief["since"]) == (title, since) == ("Build", "2026-11-16")
    assert source == rt.PHASE_SOURCE_STATE and status["state"] == "measured"
    assert reads and all(k == {"pk": pe.pk(), "sk": pe.SK_STATE} for k in reads)
