"""#6351 — no code path, Lambda environment or role reaches a legacy Anthropic API key.

Inference has been Bedrock-only since ADR-062 (one chokepoint, `lambdas/ai/bedrock_client.py`, IAM
auth). What survived the migration was not a fallback that could call the vendor API — the transport
(`common.retry_utils.call_anthropic_raw`) kept only the request BODY and dropped the URL and headers —
but four handlers that still FETCHED a key before every model call and threw the value away:

  * `ai-expert-analyzer`, `field-notes-generate` and `daily-insight-compute` read `life-platform/ai-keys`;
  * `life-platform-site-api-ai` read `life-platform/site-api-ai-key` and answered 503 when the read failed.

So the two secrets were live long-lived credentials readable by 40-odd roles, and a dependency that
would have broken (or, for the daily insight, silently switched off) the moment a grant was removed
without the code. This file pins the end state from four sides:

  1. no role-policy builder grants either secret (every builder is CALLED — an ARN assembled from an
     f-string or a helper is seen exactly as IAM would see it);
  2. no CDK stack source carries either secret name or either env-var name as a live string, which is
     where every Lambda environment entry comes from;
  3. no module under `lambdas/` or `mcp/` (plus the MCP entry points and the remediation runtime)
     carries the vendor API host, either env-var name or either secret name as a live string;
  4. no shell script, workflow or checked-in IAM document outside the archive names either secret.

"Live string" is an `ast.Constant` that is not a docstring: comments and docstrings may still tell the
history (several do), a string the interpreter can act on may not.

The whole-app `cdk synth` is deliberately NOT run here — `cdk/app.py` restages the Lambda bundle inside
the checkout on every synth, which races the tree sweeps under `pytest -n auto` (#3025). The synthesized
before/after counts (41 → 0 roles on `ai-keys`, 3 → 0 on `site-api-ai-key`, 29 → 0 environment entries)
were taken in the #6351 lane and are recorded in its PR.

The two secrets themselves still EXIST until the owner deletes them after a clean day; that is why
`KNOWN_SECRETS` (tests/test_iam_secrets_consistency.py, tests/test_secret_references.py) still lists
them, and why those two files are outside this file's scan surface.
"""

# premerge-gate: 6351: a repo-shape ratchet — rglob sweeps of lambdas/, mcp/, cdk/stacks/, deploy/, scripts/, .github/ and infra/iam/ for the two legacy Anthropic key secret names, their two env-var names and the vendor API host, plus every role-policy builder called for its resources. A PR that re-grants a key or re-adds the fetch must red BEFORE merge: after merge the grant is live on ~40 roles until the next deploy-iam approval.

from __future__ import annotations

import ast
import importlib
import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "cdk"))
sys.path.insert(0, str(ROOT / "cdk" / "stacks"))

LEGACY_SECRETS = ("life-platform/ai-keys", "life-platform/site-api-ai-key")
LEGACY_ENV_NAMES = ("ANTHROPIC_SECRET", "AI_SECRET_NAME")
VENDOR_API_HOST = "api.anthropic.com"

#: Generated or historical trees: staged copies of lambdas/ made by `cdk synth`, and the script archive.
_SKIP_PARTS = {"_bundle_staging", "_mcp_staging", "cdk.out", "node_modules", "__pycache__", "archive", ".venv"}


def _py_files(*roots: str) -> list[Path]:
    out: list[Path] = []
    for rel in roots:
        base = ROOT / rel
        if base.is_file():
            out.append(base)
            continue
        out.extend(p for p in sorted(base.rglob("*.py")) if not (_SKIP_PARTS & set(p.relative_to(ROOT).parts)))
    return out


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", None) or []
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
                ids.add(id(body[0].value))
    return ids


def live_string_hits(source: str, needles: tuple[str, ...], exact: tuple[str, ...] = ()) -> list[tuple[int, str]]:
    """`(lineno, needle)` for every non-docstring string constant that CONTAINS a needle or EQUALS an exact name.

    f-string fragments are `ast.Constant` children of a `JoinedStr`, so an ARN assembled as
    `f"arn:…:secret:life-platform/ai-keys*"` is seen. Env-var names are matched whole: `AI_SECRET_NAME`
    must not fire on some future `OPENAI_SECRET_NAME_PREFIX`.
    """
    tree = ast.parse(source)
    skip = _docstring_nodes(tree)
    hits: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)) or id(node) in skip:
            continue
        for n in needles:
            if n in node.value:
                hits.append((node.lineno, n))
        for n in exact:
            if node.value == n:
                hits.append((node.lineno, n))
    return hits


def _sweep(files: list[Path], needles: tuple[str, ...], exact: tuple[str, ...] = ()) -> list[str]:
    out = []
    for p in files:
        for lineno, needle in live_string_hits(p.read_text(encoding="utf-8"), needles, exact):
            out.append(f"{p.relative_to(ROOT)}:{lineno}: {needle}")
    return out


# ── 1. roles ───────────────────────────────────────────────────────────────────────────────────────


def _policy_builders() -> dict:
    """Every public policy builder in `role_policies.py` and each `role_policies_*.py` sibling (#1400's glob)."""
    found = {}
    names = ["role_policies"] + [p.stem for p in sorted((ROOT / "cdk" / "stacks").glob("role_policies_*.py"))]
    for name in names:
        mod = importlib.import_module(name)
        for fn_name, obj in inspect.getmembers(mod, inspect.isfunction):
            if fn_name.startswith("_") or obj.__module__ != mod.__name__:
                continue
            if any(p.default is inspect.Parameter.empty for p in inspect.signature(obj).parameters.values()):
                continue  # a helper that needs arguments is not a role's policy
            found[f"{name}.{fn_name}"] = obj
    return found


def grants_naming_a_legacy_secret(builders: dict) -> list[str]:
    out = []
    for name, fn in sorted(builders.items()):
        for stmt in fn() or []:
            for resource in getattr(stmt, "resources", []) or []:
                for secret in LEGACY_SECRETS:
                    if f":secret:{secret}" in str(resource):
                        out.append(f"{name}: {sorted(stmt.actions)} on {secret}")
    return out


def test_no_role_policy_grants_a_legacy_anthropic_key_secret():
    builders = _policy_builders()
    assert len(builders) >= 80, f"only {len(builders)} policy builders found — the enumeration has gone blind"
    hits = grants_naming_a_legacy_secret(builders)
    assert not hits, (
        "these roles are granted a legacy Anthropic API key secret. Inference is Bedrock/IAM (ADR-062); "
        "no handler reads a key, so no role may hold one (#6351):\n  " + "\n  ".join(hits)
    )


def test_MUTATION_a_restored_grant_reds():
    """The check sees a grant: one synthetic builder in the pre-#6351 shape is reported, by name."""
    from aws_cdk import aws_iam as iam

    def restored():
        return [
            iam.PolicyStatement(
                sid="Secrets",
                actions=["secretsmanager:GetSecretValue"],
                resources=["arn:aws:secretsmanager:us-west-2:000000000000:secret:life-platform/ai-keys*"],
            )
        ]

    hits = grants_naming_a_legacy_secret({"planted.restored": restored})
    assert hits == ["planted.restored: ['secretsmanager:GetSecretValue'] on life-platform/ai-keys"]


# ── 2. Lambda environments (every one is written in a CDK stack source) ────────────────────────────


def test_no_cdk_stack_source_names_a_legacy_secret_or_its_env_var():
    files = _py_files("cdk/stacks", "cdk/app.py")
    assert len(files) >= 30, f"only {len(files)} CDK sources found — the sweep has gone blind"
    hits = _sweep(files, LEGACY_SECRETS, LEGACY_ENV_NAMES)
    assert not hits, (
        "a CDK stack source carries a legacy Anthropic key secret name or its env-var name as a live string — "
        "that is a Lambda environment entry or a grant coming back (#6351):\n  " + "\n  ".join(hits)
    )


# ── 3. runtime code ────────────────────────────────────────────────────────────────────────────────


def test_no_runtime_module_reaches_the_vendor_api_or_names_a_legacy_key():
    files = _py_files("lambdas", "mcp", "mcp_server.py", "mcp_bridge.py", "remediation")
    assert len(files) >= 300, f"only {len(files)} runtime modules found — the sweep has gone blind"
    hits = _sweep(files, (VENDOR_API_HOST, *LEGACY_SECRETS), LEGACY_ENV_NAMES)
    assert not hits, (
        "a runtime module carries the vendor API host, a legacy key secret name or its env-var name as a live "
        "string. Every model call goes through ai.bedrock_client (ADR-062): pass the Messages dict to "
        "common.retry_utils.call_anthropic_raw and fetch no key (#6351):\n  " + "\n  ".join(hits)
    )


def test_MUTATION_the_removed_shapes_red_and_history_in_prose_does_not():
    """Each shape #6351 removed is caught; a docstring or a comment that tells the history is not."""
    removed = (
        'import os\nAI_SECRET_NAME = os.environ.get("AI_SECRET_NAME", "life-platform/ai-keys")\n',
        'def f(sm):\n    return sm.get_secret_value(SecretId="life-platform/site-api-ai-key")\n',
        'import os\nname = os.environ.get("ANTHROPIC_SECRET")\n',
        'REGION, ACCT = "r", "a"\narn = f"arn:aws:secretsmanager:{REGION}:{ACCT}:secret:life-platform/ai-keys*"\n',
        'URL = "https://api.anthropic.com/v1/messages"\n',
    )
    for src in removed:
        assert live_string_hits(src, (VENDOR_API_HOST, *LEGACY_SECRETS), LEGACY_ENV_NAMES), f"not caught:\n{src}"
    history = (
        '"""Was a urllib POST to api.anthropic.com with a key from life-platform/ai-keys (ANTHROPIC_SECRET)."""\n'
        "def f():\n"
        '    """The role once held life-platform/site-api-ai-key."""\n'
        "    # AI_SECRET_NAME named it\n"
        '    return "bedrock"\n'
    )
    assert live_string_hits(history, (VENDOR_API_HOST, *LEGACY_SECRETS), LEGACY_ENV_NAMES) == []
    # an env name is matched whole, never as a substring of a different name
    assert live_string_hits('x = "OPENAI_SECRET_NAME_PREFIX"\n', (), LEGACY_ENV_NAMES) == []


# ── 4. scripts, workflows and the hand-applied IAM documents ───────────────────────────────────────

_TEXT_ROOTS = (("deploy", ("*.sh", "*.json")), ("scripts", ("*.sh", "*.command")), (".github", ("*.yml", "*.yaml")), ("infra", ("*.json",)))


def _text_files() -> list[Path]:
    out: list[Path] = []
    for rel, patterns in _TEXT_ROOTS:
        for pattern in patterns:
            out.extend(p for p in sorted((ROOT / rel).rglob(pattern)) if not (_SKIP_PARTS & set(p.relative_to(ROOT).parts)))
    return out


def test_no_script_workflow_or_iam_document_names_a_legacy_secret():
    text = _text_files()
    assert len(text) >= 60, f"only {len(text)} scripts/workflows/IAM documents found — the sweep has gone blind"
    hits = [
        f"{p.relative_to(ROOT)}: {secret}"
        for p in text
        for secret in LEGACY_SECRETS
        if secret in p.read_text(encoding="utf-8", errors="replace")
    ]
    hits += _sweep(_py_files("deploy", "scripts", "qa"), LEGACY_SECRETS, LEGACY_ENV_NAMES)
    assert not hits, (
        "a deploy/dev script, a workflow or a checked-in IAM document names a legacy Anthropic key secret — "
        "nothing reads it and nothing rotates it; it is revoked, not maintained (#6351):\n  " + "\n  ".join(hits)
    )
    assert not (ROOT / "deploy" / "rotate_ai_keys.sh").exists(), "the rotation script is retired to deploy/archive/onetime (#6351)"
