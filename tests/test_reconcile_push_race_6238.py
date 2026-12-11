"""tests/test_reconcile_push_race_6238.py — losing the reconcile push race is neutral, not red (#6238 F8).

SDLC review 2026-12-10, F8: on a merge burst every run's `Reconcile derived artifacts` job
regenerates, commits and pushes to main at once. A push rejected because main moved
(`! [rejected] main -> main (fetch first)`) was retried once and then `exit 1`. Runs
48459567996 / 48459583227 / 48459599019 (2026-12-10T02:49Z) went red on that job alone,
the code was fine, and the newer tip's own run reconciled the tree minutes later.

This harness runs the step's REAL `run:` text, read out of ci-cd.yml (never a copy, which would
drift and pass forever). It runs under bash in a throwaway clone of a throwaway bare "origin".
The step's generators are replaced by stubs that dirty one whitelisted doc. A `git` wrapper on
PATH simulates the concurrent merge: just before each of this run's pushes it lands a commit on
origin from a second clone. A pre-receive hook simulates the other failure, branch protection:
the push is rejected and main does NOT move.

  * raced on BOTH attempts  -> exit 0, build_sha = the newer tip (pre-fix: exit 1)
  * raced on attempt 1 only -> the retry pushes the reconcile commit (unchanged)
  * protection rejects, main unmoved -> still exit 1, never neutral, never green
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

REPO = Path(__file__).resolve().parent.parent
CI_CD = REPO / ".github" / "workflows" / "ci-cd.yml"
REAL_GIT = shutil.which("git")
STEP_ID = "reconcile"


def reconcile_shell() -> str:
    doc = yaml.safe_load(CI_CD.read_text())
    steps = [s for s in doc["jobs"]["reconcile"]["steps"] if s.get("id") == STEP_ID]
    assert len(steps) == 1, "expected exactly one step with id: reconcile in the reconcile job"
    return steps[0]["run"].replace("${{ github.event_name }}", "push")


def _generator_paths(shell: str) -> list[str]:
    body = shell[shell.index("run_generators() {") : shell.index("}", shell.index("run_generators() {"))]
    return re.findall(r"python3 (\S+\.py)", body)


def _git(cwd, *args):
    return subprocess.run([REAL_GIT, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _write_exe(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)


@pytest.fixture
def world(tmp_path):
    """origin (bare) <- seed commit; `work` is the runner's checkout; `other` lands concurrent merges."""
    shell = reconcile_shell()
    origin, seed, work, other, bindir = (tmp_path / n for n in ("origin.git", "seed", "work", "other", "bin"))
    for d in (seed, bindir):
        d.mkdir()
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(seed, "init", "-q", "-b", "main")
    for k, v in (("user.name", "t"), ("user.email", "t@example.invalid")):
        _git(seed, "config", k, v)
    # Every generator the step names exists as a stub; the first dirties a whitelisted doc
    # with a value derived from the tree, so a regenerate on a newer tip still has a delta.
    gens = _generator_paths(shell)
    assert gens, "run_generators() lists no generators"
    for i, rel in enumerate(gens):
        p = seed / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            "import pathlib, subprocess\n"
            "n = subprocess.run(['git', 'rev-list', '--count', 'HEAD'], capture_output=True, text=True).stdout.strip()\n"
            "pathlib.Path('docs').mkdir(exist_ok=True)\n"
            "pathlib.Path('docs/RECONCILED.md').write_text('derived from ' + n + ' commits\\n')\n"
            if i == 0
            else "pass\n"
        )
    (seed / "docs").mkdir(exist_ok=True)
    (seed / "docs" / "RECONCILED.md").write_text("stale\n")
    _git(seed, "add", "-A")
    _git(seed, "commit", "-q", "-m", "feat: the merge this run reconciles (#1)")
    _git(seed, "remote", "add", "origin", str(origin))
    _git(seed, "push", "-q", "origin", "main")
    merged = _git(seed, "rev-parse", "HEAD")
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    _git(tmp_path, "clone", "-q", str(origin), str(other))
    for repo in (work, other):
        for k, v in (("user.name", "t"), ("user.email", "t@example.invalid")):
            _git(repo, "config", k, v)
    races = tmp_path / "races_left"
    races.write_text("0")
    # The concurrent merge: before each `git push` this run makes, if races_left > 0, a commit
    # lands on origin from the second clone — exactly what a sibling merge does mid-run.
    _write_exe(
        bindir / "git",
        "#!/bin/sh\n"
        'if [ "$1" = "push" ]; then\n'
        f'  n=$(cat "{races}")\n'
        '  if [ "$n" -gt 0 ]; then\n'
        f'    echo $((n - 1)) > "{races}"\n'
        f'    cd "{other}" && "{REAL_GIT}" pull -q origin main && echo "$n" >> concurrent.txt && "{REAL_GIT}" add -A '
        f'&& "{REAL_GIT}" commit -q -m "feat: a concurrent merge" && "{REAL_GIT}" push -q origin main && cd - >/dev/null\n'
        "  fi\n"
        "fi\n"
        f'exec "{REAL_GIT}" "$@"\n',
    )
    _write_exe(bindir / "gh", "#!/bin/sh\nexit 0\n")
    return {"tmp": tmp_path, "origin": origin, "work": work, "bin": bindir, "races": races, "merged": merged, "shell": shell}


def _run_step(w):
    out, summary = w["tmp"] / "gh_output", w["tmp"] / "gh_summary"
    env = {
        "PATH": f"{w['bin']}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(w["tmp"]),
        "GITHUB_SHA": w["merged"],
        "GITHUB_OUTPUT": str(out),
        "GITHUB_STEP_SUMMARY": str(summary),
        "GITHUB_REPOSITORY": "example/repo",
        "GITHUB_RUN_ID": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    r = subprocess.run(["bash", "-c", w["shell"]], cwd=w["work"], env=env, capture_output=True, text=True, timeout=120)
    outputs = dict(line.split("=", 1) for line in (out.read_text().splitlines() if out.exists() else []) if "=" in line)
    return r, outputs


def _origin_tip(w):
    return _git(w["origin"], "rev-parse", "main")


def _origin_subject(w):
    return _git(w["origin"], "log", "-1", "--format=%s", "main")


def test_losing_the_race_on_both_attempts_is_neutral(world):
    """THE F8 case. Pre-fix: `::error::reconcile commit could not be pushed` and exit 1."""
    world["races"].write_text("2")
    r, outputs = _run_step(world)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "reconcile superseded" in r.stdout, r.stdout
    tip = _origin_tip(world)
    assert outputs.get("build_sha") == tip, (outputs, tip)
    assert _origin_subject(world) == "feat: a concurrent merge", "the newer tip is the concurrent merge, whose own run reconciles"


def test_losing_the_race_once_still_pushes_the_reconcile_commit(world):
    world["races"].write_text("1")
    r, outputs = _run_step(world)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "reconcile superseded" not in r.stdout
    assert _origin_subject(world).startswith("chore(reconcile): regenerate derived artifacts after merge [skip-reconcile]")
    assert outputs.get("build_sha") == _origin_tip(world)


def test_a_rejection_with_main_unmoved_still_reds(world):
    """The must-fail arm: branch protection (no concurrent push) is never folded into neutral."""
    hook = world["origin"] / "hooks" / "pre-receive"
    _write_exe(hook, "#!/bin/sh\necho 'protected branch' >&2\nexit 1\n")
    r, outputs = _run_step(world)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "branch protection is blocking the push" in r.stdout
    assert "reconcile superseded" not in r.stdout
    assert _origin_tip(world) == world["merged"]
    assert "build_sha" not in outputs


def test_no_race_pushes_the_reconcile_commit(world):
    r, outputs = _run_step(world)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _origin_subject(world).startswith("chore(reconcile)")
    assert outputs.get("build_sha") == _origin_tip(world)
