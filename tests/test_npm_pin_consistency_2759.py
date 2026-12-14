"""tests/test_npm_pin_consistency_2759.py — the npm leg of the CI pin guards (#2759).

Sibling of tests/test_ci_pin_consistency.py, which guards the PIP legs (`pip install
tool==X` second copies, `scripts/ci_pins.py` resolver arguments). This file guards the
npm shape of the same one-legged-pin class.

#6654 (2026-12-13): the remediation agent, its workflow and `remediation/package.json`
were retired, so the claude-code CLI has no install left in CI and its version-of-record
and Dependabot-leg tests left with it. The generic sweep below stays: any future global
npm install in a workflow must carry a version or resolve one from a manifest.

The history:

* `.github/workflows/remediation-agent.yml` installed the claude-code CLI with
  `npm install -g @anthropic-ai/claude-code` — no version on a toolchain install in a
  scheduled job that assumes `github-actions-remediation-role` via OIDC and holds a
  PR-writing `GITHUB_TOKEN`. Every run pulled whatever npm released that day.
* `.github/dependabot.yml` had no npm ecosystem entry covering it, so there was no
  automated bumper either — the zero-legged variant of the class that let the CDK CLI
  pin sit months stale (#2468).

The fix is the #2609 one-copy pattern applied to npm (the same treatment #2760 gives
the CDK CLI via cdk/package.json): the version of record is
`remediation/package.json`'s `@anthropic-ai/claude-code` devDependency, Dependabot's
npm ecosystem (`/remediation`) bumps it, and the workflow resolves it at install time.
These tests make each leg a checked fact and each regression shape a red, proven by
mutation on synthetic text (#2759 acceptance box 3):

* a BARE `npm install -g <pkg>` (no version, no resolver variable) in any workflow;
* a workflow literal `@anthropic-ai/claude-code@X` (a second copy that can only rot);
* the manifest losing the devDependency, or pinning a range instead of an exact
  version;
* dependabot.yml losing the npm `/remediation` ecosystem entry.

Deliberately a SEPARATE file from test_ci_pin_consistency.py: the pip guard is being
extended concurrently for #2760 (PR #2955 rewrites its `_GATED_TOOLS`/exception
blocks and appends its own #2760 guard section), and this file must land cleanly
before or after that PR. The pip-side sweep (`pip install <bare-name>`) is #2760's
`test_no_workflow_installs_an_unpinned_package`, not duplicated here.
"""

import os
import re
import subprocess

import pytest

# yaml is outside the deploy-critical lane's dep set (#2699/#2732 class) —
# importorskip so collection in the minimal lane never crashes; the full
# Unit Tests lane (PyYAML installed) still runs every test here.
yaml = pytest.importorskip("yaml")

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CLAUDE_CODE = "@anthropic-ai/claude-code"
_MANIFEST = "cdk/package.json"


def _tracked_files():
    out = subprocess.run(["git", "-C", _REPO, "ls-files", "-z"], capture_output=True, text=True, check=True).stdout
    return [p for p in out.split("\0") if p]


def _workflow_texts():
    """{repo-relative path: text} for every tracked workflow, DERIVED from git
    ls-files (the #2570 lesson: a hand-list of workflow files is how blind spots
    happen — a workflow is in scope the moment it exists)."""
    texts = {}
    for rel in _tracked_files():
        if rel.startswith(".github/workflows/") and rel.endswith((".yml", ".yaml")):
            with open(os.path.join(_REPO, rel), encoding="utf-8") as f:
                texts[rel] = f.read()
    return texts


# --- the bare-install sweep -----------------------------------------------------


def _bare_npm_installs(texts_by_path):
    """[(path, package), ...] for every package a global `npm install` line would
    resolve from the registry at whatever version released today.

    Not a finding: `@<version>`-suffixed packages (an exact literal is the
    SECOND-COPY guard's concern for claude-code, and the CDK CLI literal is
    #2760's), `$VAR`-resolved forms (`"pkg@${VERSION}"`, the manifest-resolved
    shape this repo standardizes on), and flags.
    """
    findings = []
    for path, text in sorted(texts_by_path.items()):
        for line in text.splitlines():
            line = re.sub(r"\s#.*$", "", line)
            m = re.search(r"\bnpm\s+install\s+(?:-g|--global)\s+(.*)$", line)
            if not m:
                continue
            # Stop at shell connectives so `… && next` is never read as packages.
            args = re.split(r"\s*(?:&&|\|\||;)\s*", m.group(1))[0]
            for tok in (t.strip("\"'") for t in args.split()):
                if not tok or tok.startswith("-"):
                    continue
                if "$" in tok:
                    continue  # resolved at install time from a manifest
                name, sep, _version = tok.rpartition("@")
                if not sep or not name:
                    # No version suffix. For a scoped package (`@scope/pkg`) the
                    # only `@` is at index 0, so rpartition leaves name empty —
                    # also bare.
                    findings.append((path, tok))
    return findings


def test_no_workflow_runs_a_bare_global_npm_install():
    """The #2759 box: a global npm install with no version and no resolver variable
    floats to latest inside CI — a red, whatever the package."""
    bad = _bare_npm_installs(_workflow_texts())
    assert not bad, (
        "workflow(s) install npm packages UNPINNED — the install floats to whatever "
        "released today, invisible to every pip-shaped pin guard (#2759). Put the "
        "version in a Dependabot-covered package.json and resolve it at install time "
        f"(the {_MANIFEST} / cdk/package.json pattern): {bad}"
    )


def test_bare_npm_install_guard_fires_on_the_shipped_defect():
    """Prove-red by mutation (#2759 acceptance): the exact line that shipped must be
    a finding — and the sanctioned forms must stay clean, or the fix is unshippable."""
    bad = _bare_npm_installs({"x.yml": "          npm install -g @anthropic-ai/claude-code\n"})
    assert bad == [("x.yml", _CLAUDE_CODE)], bad
    # Unscoped bare install is the same defect.
    assert _bare_npm_installs({"x.yml": "npm install -g aws-cdk --quiet"}) == [("x.yml", "aws-cdk")]
    ok = "\n".join(
        [
            "          CLAUDE_CODE_VERSION=$(node -p \"require('./tools/package.json')\")",
            '          npm install -g "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}"',
            # The CDK CLI in both its states: the #814 exact literal (main today)
            # and the #2760 manifest-resolved form (after PR #2955) — neither bare.
            "          npm install -g aws-cdk@2.1135.1 --quiet",
            '          npm install -g "aws-cdk@${CDK_CLI_VERSION}" --quiet',
            "          npm install -g pkg@1.0.0 && echo done",
        ]
    )
    assert not _bare_npm_installs({"x.yml": ok})


# premerge-gate: 2759: the npm leg of the same class — derives its workflow surface from `git ls-files` exactly like the pip guard above, so a new workflow with a bare `npm install -g` must red BEFORE the merge, not after.
