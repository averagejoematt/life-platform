"""tests/operating_profile_reach.py — which deployed things can reach a model call (#6748).

The discovery half of `tests/test_operating_profile_coverage.py` and
`tests/test_core_profile_independence.py`. Two derivations, both from the tree:

  * **Deployed functions** — every function in `model/platform_model.json` plus the functions a
    CDK stack names through a `*_FUNCTION_NAME` constant (the MCP pair, which the model's
    `function_name=` literal scan does not see). For each, the shortest CALL path from its
    handler module to a model-call verb, on `tests/grant_enumeration.py`'s import-scoped call
    graph. An import closure is the wrong instrument here: most scheduled functions import the
    model plumbing through shared hubs and about half of those can call it, and treating the
    rest — deterministic compute and ingestion — as AI jobs would put them under the switch.
    One extension to that walker: a name a module merely re-exports
    (`ai.ai_calls.call_anthropic` is `ai.ai_transport`'s) is followed to where it is defined.

  * **Scheduled workflows** — every workflow with a `schedule:` trigger whose python steps
    reach the plumbing by IMPORT closure, or that configures a model SDK in its environment.
    Wide on purpose: the CI judges hand the chokepoint around as a callable, which a call graph
    cannot follow. Over-discovery costs one reasoned line in the catalogue; under-discovery
    would be a scheduled model call nobody listed.

Not seen: a model reached through `importlib` with a computed name, and a provider that is not
the Bedrock chokepoint (text-to-speech). The runtime backstop at the chokepoint, which lands
with the enforcement change, is what covers a call this file cannot see.
"""

from __future__ import annotations

import ast
import collections
import functools
import json
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tests"))

import grant_enumeration as ge  # noqa: E402

#: A call to one of these IS a model call: the Bedrock chokepoint's send functions and the batch submit.
MODEL_CALL_VERBS = frozenset(
    {
        ("ai.bedrock_client", "invoke"),
        ("ai.bedrock_client", "invoke_with_retry"),
        ("ai.bedrock_client", "embed_text"),
        ("ai.bedrock_batch", "submit_batch"),
    }
)
READER_MODULE = "ai.operating_profile"
#: Files whose import means "this can send to a model" for the workflow closure.
PLUMBING_FILES = frozenset({"lambdas/ai/bedrock_client.py", "lambdas/ai/bedrock_batch.py"})
_SDK_MARKERS = re.compile(r"ANTHROPIC_MODEL|claude-agent-sdk|CLAUDE_CODE_USE_BEDROCK")
_PY_STEP = re.compile(r"python3?\s+(?:-\w+\s+)*([\w./-]+\.py)")


# ── deployed functions ──────────────────────────────────────────────────────────────────
def _handler_file(handler: str) -> str | None:
    rel = handler.rsplit(".", 1)[0].replace(".", "/") + ".py"
    for root in ("lambdas", ""):
        if os.path.isfile(os.path.join(REPO, root, rel)):
            return os.path.join(root, rel)
    return None


def _constant_named_functions() -> dict[str, str]:
    """`X_FUNCTION_NAME = "name"` constants in a stack file that declares exactly one handler."""
    out: dict[str, str] = {}
    stacks = os.path.join(REPO, "cdk", "stacks")
    for name in sorted(os.listdir(stacks)):
        if not name.endswith(".py"):
            continue
        tree = ast.parse(open(os.path.join(stacks, name), encoding="utf-8").read())
        handlers = {
            kw.value.value
            for n in ast.walk(tree)
            if isinstance(n, ast.Call)
            for kw in n.keywords
            if kw.arg == "handler" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str)
        }
        if len(handlers) != 1:
            continue
        for n in tree.body:
            if (
                isinstance(n, ast.Assign)
                and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name)
                and n.targets[0].id.endswith("FUNCTION_NAME")
                and isinstance(n.value, ast.Constant)
                and isinstance(n.value.value, str)
            ):
                out[n.value.value] = next(iter(handlers))
    return out


@functools.lru_cache(maxsize=None)
def deployed_functions() -> dict[str, str]:
    """function name → handler file (repo-relative), for every function with a resolvable handler."""
    model = json.load(open(os.path.join(REPO, "model", "platform_model.json"), encoding="utf-8"))
    handlers = {name: row["handler"] for name, row in model["lambdas"].items()}
    for name, handler in _constant_named_functions().items():
        handlers.setdefault(name, handler)
    out = {}
    for name, handler in handlers.items():
        path = _handler_file(handler)
        if path:
            out[name] = path
    return out


@functools.lru_cache(maxsize=None)
def schedule_rows() -> dict[str, str]:
    """schedule-table row key → function name (config/schedules.json, the one schedule registry)."""
    table = json.load(open(os.path.join(REPO, "config", "schedules.json"), encoding="utf-8"))["schedules"]
    return {key: row["function"] for key, row in table.items()}


def _plain(module: str, scope: str) -> tuple:
    """One module has two names here: `operational.x` and `lambdas.operational.x`."""
    return module.removeprefix("lambdas."), scope


def _walk(entry_file: str, branch: str = "", stop_at: frozenset = frozenset()) -> dict:
    """Every (module, scope) reachable from the entry file's scopes → its parent, breadth first.
    With `branch`, only from that one function: a name in the entry file, or `package.module.name`.
    The walk does not go past a function in `stop_at` (same spelling)."""
    path = os.path.join(REPO, entry_file)
    own = os.path.dirname(path)
    roots = tuple(ge.DEFAULT_ROOTS) if own in ge.DEFAULT_ROOTS else (own,) + tuple(ge.DEFAULT_ROOTS)
    module = ge._module_name(path, roots)
    entry = ge.facts(module, roots)
    if entry is None:
        return {}
    parent: dict = {(module, scope): None for scope in entry.scopes}
    if branch:
        where, _, scope = branch.rpartition(".")
        found = ge.facts(where, roots) if where else entry
        if found is None or scope not in found.scopes:
            raise LookupError(f"{entry_file}: no function {branch!r}")
        parent = {(where or module, scope): None}
    stops = {_plain(name.rpartition(".")[0] or module, name.rpartition(".")[2]) for name in stop_at}
    queue = collections.deque(parent)
    while queue:
        cur = queue.popleft()
        if _plain(*cur) in stops:
            continue
        facts = ge.facts(cur[0], roots)
        if facts is None:
            continue
        info = facts.scopes.get(cur[1])
        if info is None:
            # not defined here: a re-exported name resolves to where it was imported from
            target = facts.name_to_target.get(cur[1])
            targets = [target] if target else []
        else:
            targets = [t for tm, tf in sorted(info["calls"]) for t in ((tm, tf), (tm, ge.MODULE_SCOPE))]
        for nxt in targets:
            if nxt not in parent:
                parent[nxt] = cur
                queue.append(nxt)
    return parent


def _path_to(parent: dict, hit) -> list[str]:
    chain = []
    while hit is not None:
        if hit[1] != ge.MODULE_SCOPE:
            chain.append(f"{hit[0]}.{hit[1]}")
        hit = parent[hit]
    return list(reversed(chain))


@functools.lru_cache(maxsize=None)
def reach(entry_file: str) -> tuple:
    """(call path to a model verb or (), call path into the profile reader or ()) for one entry file."""
    parent = _walk(entry_file)
    verb = next((v for v in sorted(MODEL_CALL_VERBS) if v in parent), None)
    reader = next((s for s in sorted(parent) if s[0] == READER_MODULE), None)
    return (tuple(_path_to(parent, verb)) if verb else (), tuple(_path_to(parent, reader)) if reader else ())


@functools.lru_cache(maxsize=None)
def branch_reach(entry_file: str, branch: str) -> tuple:
    """The call path to a model verb from ONE branch of a handler, or (). The branch itself must be
    something the handler reaches, so a renamed or unrouted function is an error, not a silent ()."""
    parent = _walk(entry_file, branch)
    if _plain(*next(iter(parent))) not in {_plain(*node) for node in _walk(entry_file)}:
        raise LookupError(f"{entry_file}: nothing in the handler reaches {branch!r}")
    verb = next((v for v in sorted(MODEL_CALL_VERBS) if v in parent), None)
    return tuple(_path_to(parent, verb)) if verb else ()


@functools.lru_cache(maxsize=None)
def handler_reach_outside(entry_file: str, named: frozenset) -> tuple:
    """The call path from `lambda_handler` to a model verb that passes through none of `named`, or ()."""
    parent = _walk(entry_file, "lambda_handler", named)
    verb = next((v for v in sorted(MODEL_CALL_VERBS) if v in parent), None)
    return tuple(_path_to(parent, verb)) if verb else ()


def model_calling_functions() -> dict[str, tuple]:
    """function name → the call path from its handler to a model call, for every function that has one."""
    out = {}
    for name, entry_file in sorted(deployed_functions().items()):
        path = reach(entry_file)[0]
        if path:
            out[name] = path
    return out


# ── scheduled workflows ─────────────────────────────────────────────────────────────────
def _resolve_import(module: str, own_dir: str) -> str | None:
    parts = module.split(".")
    for root in (own_dir, os.path.join(REPO, "lambdas"), REPO, os.path.join(REPO, "qa"), os.path.join(REPO, "scripts")):
        for cand in (os.path.join(root, *parts) + ".py", os.path.join(root, *parts, "__init__.py")):
            if os.path.isfile(cand):
                return os.path.relpath(cand, REPO)
    return None


@functools.lru_cache(maxsize=None)
def _imports_of(rel: str) -> frozenset:
    """The repo python files one file imports directly (lazy imports and literal import_module calls included)."""
    path = os.path.join(REPO, rel)
    try:
        tree = ast.parse(open(path, encoding="utf-8").read())
    except (SyntaxError, UnicodeDecodeError, OSError):
        return frozenset()
    names: set = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            names |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
            names.add(n.module)
            names |= {f"{n.module}.{a.name}" for a in n.names}
        elif isinstance(n, ast.Call) and n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str):
            if getattr(n.func, "attr", getattr(n.func, "id", "")) in ("import_module", "__import__"):
                names.add(n.args[0].value)
    return frozenset(found for found in (_resolve_import(name, os.path.dirname(path)) for name in names) if found)


def import_closure(start_file: str) -> set:
    """Every repo python file `start_file` can import, lazily or not, through any chain."""
    seen, stack = {start_file}, [start_file]
    while stack:
        for found in _imports_of(stack.pop()):
            if found not in seen:
                seen.add(found)
                stack.append(found)
    return seen


def workflow_reach(text: str) -> list[str]:
    """Why one workflow's text can reach a model: the python steps whose import closure holds
    the plumbing, plus a marker when it configures a model SDK. Empty when it cannot."""
    scripts = sorted({m.group(1) for m in _PY_STEP.finditer(text) if os.path.isfile(os.path.join(REPO, m.group(1)))})
    why = [s for s in scripts if import_closure(s) & PLUMBING_FILES]
    if _SDK_MARKERS.search(text):
        why.append("<model SDK environment>")
    return why


@functools.lru_cache(maxsize=None)
def scheduled_workflows() -> dict[str, tuple]:
    """workflow file name → why it can reach a model, for every workflow with a `schedule:` trigger."""
    import yaml

    out = {}
    root = os.path.join(REPO, ".github", "workflows")
    for name in sorted(os.listdir(root)):
        if not name.endswith((".yml", ".yaml")):
            continue
        text = open(os.path.join(root, name), encoding="utf-8").read()
        doc = yaml.safe_load(text) or {}
        triggers = doc.get(True) or doc.get("on") or {}  # YAML reads a bare `on:` key as True
        if not (isinstance(triggers, dict) and "schedule" in triggers):
            continue
        why = workflow_reach(text)
        if why:
            out[name] = tuple(why)
    return out
