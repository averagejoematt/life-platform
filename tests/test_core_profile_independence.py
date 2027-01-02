"""#6748 — Core never reads the operating profile.

The operating profile sets the mode of AI jobs. Ingestion, deterministic compute, the shared
`common/` modules, the privacy and experiment packages, the evidence package and the MCP data
tools are Core: they must produce the same output whatever the parameter says, and the way to
hold that is that they never read it.

  1. ONLY LISTED FILES READ IT. A file under `lambdas/ mcp/ scripts/ deploy/ qa/ cdk/` reads the
     parameter when it imports `ai.operating_profile` (any import form, lazy or not) or carries
     the parameter's name in a string. Every such file must be in `READERS` or be the handler of
     a job the catalogue governs. Adding a reader is an edit to this file.
  2. CORE FILES NEVER DO, listed or not: `CORE` wins over both lists.
  3. NO CALL PATH EITHER. A deployed Core handler that cannot reach a model call, and every module of
     the evidence package, has no call path into the reader through any other module, so its run cannot depend on the parameter.
     (A Core handler that CAN reach a model call — an extraction stage inside an ingestion run —
     is gated at that stage, through the budget guard, never by importing the reader.)

The imports that read the parameter are direct, so this guard is direct; rule 3 is the
transitive half, on the same call graph as `tests/test_operating_profile_coverage.py`.
"""

# premerge-gate: sweeps lambdas/ mcp/ scripts/ deploy/ qa/ cdk/ (os.walk) for readers of the operating-profile parameter

from __future__ import annotations

import ast
import fnmatch
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lambdas"))
sys.path.insert(0, os.path.join(REPO, "tests"))

import operating_profile_reach as reach  # noqa: E402
from ai import operating_profile_catalogue as cat  # noqa: E402

READER_MODULE = "ai.operating_profile"
PARAMETER_NAME = "life-platform/operating-profile"
SWEPT = ("lambdas", "mcp", "scripts", "deploy", "qa", "cdk")
_SKIP_DIRS = {"__pycache__", "node_modules", "cdk.out", ".venv", "_staging", "_bundle_staging", "_mcp_staging", "layer-build"}

#: The files that may read the parameter, beyond the handlers of catalogued jobs.
READERS = frozenset(
    {
        "lambdas/ai/operating_profile.py",  # the reader itself
        "cdk/stacks/lambda_helpers.py",  # the read grant names the parameter
        "lambdas/ai/budget_guard.py",  # the allow() hook
        "lambdas/ai/bedrock_client.py",  # the chokepoint backstop
        "lambdas/coach/narrative_cadence.py",  # the cadence predicates
        "lambdas/coach/narrative_pause_record.py",  # which days no coach could follow up an ask
        "lambdas/coach/narrative_run.py",  # may a person ask for the narratives in this mode
        "lambdas/coach/narrative_stop.py",  # which row the narrative consumers read
        "lambdas/web/site_api_coach_narrative.py",  # the public "refresh paused" disclosure
        "scripts/operating_profile.py",  # the plan / apply / status command
    }
)

#: Core: never a reader. Patterns are repo-relative globs; `CORE_EXCEPT` are the model-calling
#: handlers that live in a Core directory.
CORE = (
    "lambdas/ingestion/*",
    "lambdas/compute/*",
    "lambdas/common/*",
    "lambdas/experiment/*",
    "lambdas/privacy/*",
    "lambdas/reading/reading_keys.py",
    "lambdas/intelligence/evidence_*.py",
    "mcp/tools_*.py",
)
CORE_EXCEPT = frozenset(
    {
        "lambdas/ingestion/journal_enrichment_lambda.py",
        "lambdas/ingestion/social_enrichment_lambda.py",
        "lambdas/compute/hypothesis_engine_lambda.py",
        "lambdas/compute/state_of_matthew_lambda.py",
        "lambdas/compute/coach_memoir_lambda.py",
        "lambdas/compute/coach_daily_reflection_lambda.py",
        "lambdas/compute/daily_insight_compute_lambda.py",
    }
)


def is_core(rel: str) -> bool:
    return rel not in CORE_EXCEPT and any(fnmatch.fnmatchcase(rel, pattern) for pattern in CORE)


def reads_profile(source: str) -> bool:
    """True when the source imports the reader module or names the parameter in a string."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return PARAMETER_NAME in source or "operating_profile" in source
    package, _, leaf = READER_MODULE.rpartition(".")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(a.name == READER_MODULE or a.name.endswith("." + READER_MODULE) for a in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == READER_MODULE or module.endswith("." + READER_MODULE):
                return True
            if (module == package or module.endswith("." + package)) and any(a.name == leaf for a in node.names):
                return True
            if node.level and any(a.name == leaf for a in node.names):  # `from . import operating_profile`
                return True
            if node.level and module == leaf:  # `from .operating_profile import allowed`
                return True
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if PARAMETER_NAME in node.value or node.value == READER_MODULE or node.value.endswith("." + READER_MODULE):
                return True
    return False


def _swept_files() -> dict[str, str]:
    out = {}
    for root in SWEPT:
        for base, dirs, files in os.walk(os.path.join(REPO, root)):
            dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
            for name in files:
                if name.endswith(".py"):
                    path = os.path.join(base, name)
                    out[os.path.relpath(path, REPO)] = open(path, encoding="utf-8", errors="replace").read()
    return out


def _governed_handlers() -> set:
    deployed = reach.deployed_functions()
    return {deployed[job.function] for job in cat.AI_JOBS if job.key and job.function in deployed}


def offenders(sources: dict, allowed: set) -> tuple[list, list]:
    """(readers that are not listed, Core files that read) among `sources`."""
    readers = {rel for rel, text in sources.items() if reads_profile(text)}
    return sorted(r for r in readers if r not in allowed and not is_core(r)), sorted(r for r in readers if is_core(r))


def test_only_listed_files_read_the_profile_and_core_never_does():
    sources = _swept_files()
    assert len(sources) > 800, f"only {len(sources)} files swept — the sweep has gone blind"
    core = [rel for rel in sources if is_core(rel)]
    assert len(core) > 150, f"only {len(core)} Core files found — vacuous"
    for must_be_core in (
        "lambdas/ingestion/whoop_lambda.py",
        "lambdas/ingestion/hevy_backfill_lambda.py",
        "lambdas/compute/daily_metrics_compute_lambda.py",
        "lambdas/common/pacific_time.py",
        "lambdas/intelligence/evidence_package.py",
        "mcp/tools_data.py",
    ):
        assert must_be_core in sources and is_core(must_be_core), must_be_core
    assert not [r for r in READERS if is_core(r)], "a Core file is listed as a reader"
    assert CORE_EXCEPT <= set(sources), f"CORE_EXCEPT names files that are gone: {sorted(CORE_EXCEPT - set(sources))}"

    # the sweep sees the two readers that exist today
    readers = {rel for rel, text in sources.items() if reads_profile(text)}
    assert {"lambdas/ai/operating_profile.py", "cdk/stacks/lambda_helpers.py"} <= readers, sorted(readers)

    unlisted, core_readers = offenders(sources, set(READERS) | _governed_handlers())
    assert not core_readers, f"Core files read the operating profile: {core_readers}"
    assert not unlisted, f"files read the operating profile without being listed in READERS: {unlisted}"


def test_a_core_handler_with_no_model_call_cannot_reach_the_reader():
    deployed = reach.deployed_functions()
    core_handlers = {fn: path for fn, path in deployed.items() if is_core(path)}
    assert len(core_handlers) >= 20, f"only {len(core_handlers)} Core handlers found — vacuous"
    assert {"whoop-data-ingestion", "daily-metrics-compute", "character-sheet-compute"} <= set(core_handlers)
    # the evidence package has no handler of its own: its modules are walked as entries
    evidence = {path: path for path in _swept_files() if fnmatch.fnmatchcase(path, "lambdas/intelligence/evidence_*.py")}
    assert len(evidence) >= 6, f"only {len(evidence)} evidence modules found — vacuous"
    assert not [path for path in evidence if reach.reach(path)[0]], "an evidence module can call a model"
    reaching = {}
    for fn, path in sorted({**core_handlers, **evidence}.items()):
        to_model, to_reader = reach.reach(path)
        if to_reader and not to_model:
            reaching[fn] = " > ".join(to_reader)
    assert not reaching, f"Core handlers with no model call can reach the operating-profile reader: {reaching}"


# ── planted cases ───────────────────────────────────────────────────────────────────────
READS = [
    "from ai import operating_profile\n",
    "from ai import budget_guard, operating_profile as op\n",
    "import ai.operating_profile\n",
    "import ai.operating_profile as op\n",
    "from ai.operating_profile import allowed\n",
    "from lambdas.ai.operating_profile import allowed\n",
    "from lambdas.ai import operating_profile\n",
    "def f():\n    from ai import operating_profile\n    return operating_profile.allowed('chronicle')\n",
    "import importlib\nop = importlib.import_module('ai.operating_profile')\n",
    "from . import operating_profile\n",
    "from .operating_profile import allowed\n",
    "P = '/life-platform/operating-profile'\n",
    "ARN = 'arn:aws:ssm:*:*:parameter/life-platform/operating-profile'\n",
]
DOES_NOT_READ = [
    "from ai import operating_profile_catalogue\n",
    "from ai.operating_profile_catalogue import KEYS\n",
    "import ai.operating_profile_catalogue as cat\n",
    "from ai import budget_guard\nP = '/life-platform/budget-tier'\n",
    "# the operating profile is described in a comment only\nx = 1\n",
]


def test_planted_every_import_form_is_seen_and_the_catalogue_is_not_a_read():
    assert [s for s in READS if not reads_profile(s)] == []
    assert [s for s in DOES_NOT_READ if reads_profile(s)] == []


def test_planted_a_core_reader_and_an_unlisted_reader_are_both_named():
    sources = {
        "lambdas/ingestion/whoop_lambda.py": READS[0],
        "lambdas/compute/daily_metrics_compute_lambda.py": READS[7],
        "mcp/tools_data.py": READS[4],
        "lambdas/intelligence/evidence_package.py": READS[1],
        "lambdas/emails/some_new_lambda.py": READS[0],
        "lambdas/ai/budget_guard.py": READS[0],
        "lambdas/compute/coach_memoir_lambda.py": READS[0],
        "lambdas/emails/quiet.py": DOES_NOT_READ[0],
    }
    unlisted, core_readers = offenders(sources, set(READERS) | {"lambdas/compute/coach_memoir_lambda.py"})
    assert core_readers == [
        "lambdas/compute/daily_metrics_compute_lambda.py",
        "lambdas/ingestion/whoop_lambda.py",
        "lambdas/intelligence/evidence_package.py",
        "mcp/tools_data.py",
    ]
    assert unlisted == ["lambdas/emails/some_new_lambda.py"]
    # listing a Core file does not make it a permitted reader
    assert offenders({"lambdas/common/pacific_time.py": READS[0]}, {"lambdas/common/pacific_time.py"}) == (
        [],
        ["lambdas/common/pacific_time.py"],
    )


def test_planted_a_core_handler_reaching_the_reader_through_a_listed_module_is_seen(tmp_path, monkeypatch):
    """Rule 3 alone: the handler imports nothing forbidden, but a module it calls calls the reader."""
    pkg = tmp_path / "lambdas"
    (pkg / "ai").mkdir(parents=True)
    (pkg / "ai" / "__init__.py").write_text("")
    (pkg / "ai" / "operating_profile.py").write_text("def allowed(key, trigger=None):\n    return True\n")
    (pkg / "ai" / "bedrock_client.py").write_text("def invoke(body):\n    return {}\n")
    (pkg / "cadence.py").write_text("from ai import operating_profile\n\ndef is_day(d):\n    return operating_profile.allowed('k')\n")
    (pkg / "core_handler.py").write_text("import cadence\n\ndef lambda_handler(e, c):\n    return cadence.is_day(e)\n")
    (pkg / "plain_handler.py").write_text("def lambda_handler(e, c):\n    return 1\n")
    (pkg / "stage_handler.py").write_text(
        "import cadence\nfrom ai import bedrock_client\n\ndef lambda_handler(e, c):\n    return cadence.is_day(e) and bedrock_client.invoke(e)\n"
    )
    monkeypatch.setattr(reach, "REPO", str(tmp_path))
    monkeypatch.setattr(reach.ge, "DEFAULT_ROOTS", (str(pkg), str(tmp_path)))
    reach.reach.cache_clear()
    try:
        to_model, to_reader = reach.reach("lambdas/core_handler.py")
        assert to_model == () and to_reader[-1] == "cadence.is_day", (to_model, to_reader)
        assert reach.reach("lambdas/plain_handler.py") == ((), ())
        staged = reach.reach("lambdas/stage_handler.py")
        assert staged[0] and staged[1], staged  # a model-calling handler may reach it: gated at its stage
    finally:
        reach.reach.cache_clear()
