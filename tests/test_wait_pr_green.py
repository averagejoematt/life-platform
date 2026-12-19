"""tests/test_wait_pr_green.py — #3103: the one blessed PR-check watcher must never lie.

The 2026-08-23/24 session hand-rolled ~12 ad-hoc PR-check watchers and hit every
failure mode this test file exists to structurally forbid:

  1. a short-sha `actions/runs?head_sha=` query silently returning EMPTY (exits
     instantly, reads as done) — `deploy/wait_pr_green.sh` never constructs that
     query at all; it delegates to `gh pr checks`, which gh itself scopes correctly,
     and independently resolves the PR's head via the full 40-char sha before
     comparing anything.
  2. "no checks reported" read as done — MUST be a failure, never a pass.
  3. an EXPECTED check that never attaches is invisible to a naive fail-filter —
     the mutation proof below: an absent expected check in the fixture exits
     nonzero even when every check that DID report is green.
  4. reading the verdict and merging in the same command — structurally impossible
     here, because this script contains no `gh pr merge` call at all (asserted
     below by a static sweep, not just by reading the code once).

Fixture mode (`--fixture FILE`) makes the evaluator testable with ZERO network and
ZERO `gh` calls — every test below runs the real script as a subprocess, under real
bash, against static JSON fixtures shaped exactly like `gh pr checks --json
name,state,bucket` output. Several tests additionally shadow `gh` with a PATH stub
that hard-fails if invoked, proving fixture mode never shells out.
"""

import json
import os
import stat
import subprocess
import tempfile

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SCRIPT = os.path.join(_REPO, "deploy", "wait_pr_green.sh")

_BASELINE = [
    "Collect + deploy-critical + format",
    # #3117: renamed off the `#`-comment-truncated wire name (`Full unit suite
    # (pre-merge,` — see the script's own BASELINE_CHECKS comment for the incident).
    "Full unit suite (pre-merge, issue 3025)",
    "API-before-frontend sequencing check (#2831)",
    "gitleaks (PR commit range only, not full history)",
    "v9 web gate verdict (www build, required)",
    # #6705: codeql.yml no longer runs on PRs (private repo; weekly + dispatch only).
]


def _check(name, state, bucket):
    return {"name": name, "state": state, "bucket": bucket}


def _all_green_checks(extra=None):
    checks = [_check(n, "SUCCESS", "pass") for n in _BASELINE]
    if extra:
        checks.extend(extra)
    return checks


def _write_fixture(checks):
    fd, path = tempfile.mkstemp(suffix=".json", dir=tempfile.gettempdir())
    with os.fdopen(fd, "w") as f:
        json.dump(checks, f)
    return path


def _no_gh_path():
    """A PATH with a `gh` stub that hard-fails loudly if ever invoked — proves
    fixture mode makes zero network/`gh` calls, not merely that the tests didn't
    happen to trigger one."""
    stub_dir = tempfile.mkdtemp()
    stub = os.path.join(stub_dir, "gh")
    with open(stub, "w") as f:
        f.write('#!/usr/bin/env bash\necho "GH_WAS_CALLED $*" >&2\nexit 97\n')
    os.chmod(stub, os.stat(stub).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    # Keep real PATH for bash/jq/etc, just make our stub win for `gh`.
    return stub_dir + os.pathsep + os.environ.get("PATH", "")


def _run(args, path_override=None):
    env = dict(os.environ)
    if path_override:
        env["PATH"] = path_override
    return subprocess.run(
        ["bash", _SCRIPT] + args,
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )


# ── the mutation proof (#3103's explicit acceptance criterion) ────────────────


def test_absent_expected_check_exits_nonzero_even_when_everything_seen_is_green():
    # Every check that DID report is green; one baseline name never showed up.
    checks = [_check(n, "SUCCESS", "pass") for n in _BASELINE if n != "gitleaks (PR commit range only, not full history)"]
    path = _write_fixture(checks)
    p = _run(["--fixture", path, "--no-derive"], path_override=_no_gh_path())
    assert p.returncode != 0, p.stdout + p.stderr
    assert "NONGREEN gitleaks (PR commit range only, not full history) ABSENT" in p.stdout, p.stdout
    assert "GH_WAS_CALLED" not in p.stderr, "fixture mode must never shell out to gh"


# ── the other three named failure modes ────────────────────────────────────────


def test_all_green_exits_zero():
    path = _write_fixture(_all_green_checks())
    p = _run(["--fixture", path, "--no-derive"], path_override=_no_gh_path())
    assert p.returncode == 0, p.stdout + p.stderr
    assert "VERDICT SUCCESS" in p.stdout


def test_empty_checks_array_is_a_failure_never_a_pass():
    path = _write_fixture([])
    p = _run(["--fixture", path, "--no-derive"], path_override=_no_gh_path())
    assert p.returncode != 0, "an empty check list must never read as done (the swallowed-push class)"
    assert "swallowed push" in (p.stdout + p.stderr).lower()


def test_a_single_failed_check_fails_the_whole_set():
    checks = _all_green_checks()
    checks[0]["state"] = "FAILURE"
    checks[0]["bucket"] = "fail"
    path = _write_fixture(checks)
    p = _run(["--fixture", path, "--no-derive"], path_override=_no_gh_path())
    assert p.returncode != 0
    assert "NONGREEN Collect + deploy-critical + format FAILURE" in p.stdout, p.stdout
    assert "VERDICT FAIL" in p.stdout


def test_waiting_check_reported_distinctly_not_green_not_plain_fail():
    checks = _all_green_checks(extra=[_check("Deploy", "WAITING", "pending")])
    path = _write_fixture(checks)
    p = _run(["--fixture", path, "--no-derive", "--expect", "Deploy"], path_override=_no_gh_path())
    assert p.returncode == 2, "a WAITING gate is its own exit code — a human disposes leases"
    assert "WAITING Deploy" in p.stdout
    assert "NONGREEN Deploy" not in p.stdout, "WAITING must not be reported as a plain failure"
    assert "VERDICT WAITING" in p.stdout


def test_pending_check_alone_is_nonzero_in_fixture_mode():
    # A fixture is a single static snapshot — there is no "poll again later" in
    # fixture mode, so a still-pending check must surface as nonzero too, not as a
    # silent pass.
    checks = _all_green_checks(extra=[])
    checks[1]["state"] = "IN_PROGRESS"
    checks[1]["bucket"] = "pending"
    path = _write_fixture(checks)
    p = _run(["--fixture", path, "--no-derive"], path_override=_no_gh_path())
    assert p.returncode != 0, p.stdout + p.stderr


# ── --expect is additive, and duplicates are deduped ───────────────────────────


def test_expect_flag_adds_to_the_baseline_set():
    checks = _all_green_checks(extra=[_check("Custom gate", "SUCCESS", "pass")])
    path = _write_fixture(checks)
    p = _run(["--fixture", path, "--no-derive", "--expect", "Custom gate"], path_override=_no_gh_path())
    assert p.returncode == 0, p.stdout + p.stderr
    assert "GREEN Custom gate" in p.stdout


def test_expect_flag_for_a_missing_custom_check_still_fails():
    path = _write_fixture(_all_green_checks())
    p = _run(["--fixture", path, "--no-derive", "--expect", "Custom gate that never ran"], path_override=_no_gh_path())
    assert p.returncode != 0
    assert "NONGREEN Custom gate that never ran ABSENT" in p.stdout


# ── path-derived defaults (grounded in the real workflow `paths:` filters) ─────


def _derive(files_newline):
    script = f"""
set -uo pipefail
source '{_SCRIPT}' --source-only
derive_expected_checks '{files_newline}'
"""
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=15)


def test_deploy_only_change_gets_only_the_baseline():
    p = _derive("deploy/wait_pr_green.sh\\ntests/test_wait_pr_green.py")
    names = p.stdout.strip().split("\n")
    assert names == _BASELINE, p.stdout + p.stderr


def test_site_change_adds_the_v4_gate_checks():
    p = _derive("site/data/index.html")
    assert "Migration coverage + HTML well-formedness" in p.stdout
    assert "Render + accuracy gate (local render)" in p.stdout
    for n in _BASELINE:
        assert n in p.stdout


def test_lambdas_change_adds_wiki_drift_gates():
    p = _derive("lambdas/common/constants.py")
    assert "Wiki drift gates" in p.stdout


def test_claude_skill_change_adds_wiki_drift_gates():
    # The skill corpus is in docs-ci.yml's pull_request paths. The path is DERIVED from
    # the registry rather than typed: this assertion previously pinned
    # `.claude/commands/reconcile-branch.md`, and when the corpus moved to
    # `.claude/skills/<name>/SKILL.md` the literal silently stopped describing anything
    # real — a green test on a file that no longer exists.
    from skill_paths import require_skill

    rel = str(require_skill("reconcile-branch").relative_to(_REPO))
    p = _derive(rel)
    assert "Wiki drift gates" in p.stdout, f"{rel} must attract the wiki gates"


def test_claude_agent_change_adds_wiki_drift_gates():
    # Agents were in NO workflow path filter before #skills-registry — an agent prompt
    # could change and attract zero doc gates.
    from skill_paths import agent_files

    rel = str(agent_files()[0].relative_to(_REPO))
    p = _derive(rel)
    assert "Wiki drift gates" in p.stdout, f"{rel} must attract the wiki gates"


# ── #3200: reconcile-owned-red classification ───────────────────────────────
#
# The incident (live, 2026-08-26): PR #3201's ONLY red was "Wiki drift gates",
# whose failing step named exactly ONE stale literal —
# `lambdas/web/platform_counts.py`, a path `deploy/agent_commit.sh` refuses to
# let ANY branch carry (#3101, no override). A human hand-verified the ❌ list
# named only reconcile-owned paths before merging by hand. This section proves
# the classifier that retires that hand-verification, mutation-proofed in BOTH
# directions per the issue's explicit acceptance criterion.


def _wiki_drift_check(state="FAILURE", bucket="fail", drift_files=None):
    check = {"name": "Wiki drift gates", "state": state, "bucket": bucket}
    if drift_files is not None:
        check["driftFiles"] = drift_files
    return check


def test_a_the_real_pr3201_shape_classifies_green_with_reconcile_owned_red():
    checks = _all_green_checks(extra=[_wiki_drift_check(drift_files=["lambdas/web/platform_counts.py"])])
    path = _write_fixture(checks)
    p = _run(["--fixture", path, "--no-derive", "--expect", "Wiki drift gates"], path_override=_no_gh_path())
    assert p.returncode == 4, p.stdout + p.stderr
    assert "RECONCILE-OWNED-RED Wiki drift gates: lambdas/web/platform_counts.py" in p.stdout, p.stdout
    assert "VERDICT GREEN-WITH-RECONCILE-OWNED-RED" in p.stdout
    assert "NONGREEN Wiki drift gates" not in p.stdout
    assert "GH_WAS_CALLED" not in p.stderr, "fixture mode must never shell out to gh"


def test_b_an_extra_non_reconcile_path_in_the_drift_list_still_fails():
    # The same shape as #3201, PLUS one path that is NOT reconcile-owned (a real
    # CDK stack file) — the whole check must still fail exactly as before #3200,
    # never silently wave a real file through alongside the generated one.
    checks = _all_green_checks(extra=[_wiki_drift_check(drift_files=["lambdas/web/platform_counts.py", "cdk/stacks/core_stack.py"])])
    path = _write_fixture(checks)
    p = _run(["--fixture", path, "--no-derive", "--expect", "Wiki drift gates"], path_override=_no_gh_path())
    assert p.returncode not in (0, 4), p.stdout + p.stderr
    assert "NONGREEN Wiki drift gates FAILURE" in p.stdout, p.stdout
    assert "VERDICT FAIL" in p.stdout
    assert "RECONCILE-OWNED-RED" not in p.stdout


def test_c_a_second_red_check_alongside_the_drift_red_still_fails():
    # Even a CLEAN reconcile-owned drift red must not rescue an unrelated red
    # check — #3200 classifies exactly one gate, never "something else failed
    # too but the drift gate looked fine."
    checks = _all_green_checks(extra=[_wiki_drift_check(drift_files=["lambdas/web/platform_counts.py"])])
    checks[0]["state"] = "FAILURE"
    checks[0]["bucket"] = "fail"
    path = _write_fixture(checks)
    p = _run(["--fixture", path, "--no-derive", "--expect", "Wiki drift gates"], path_override=_no_gh_path())
    assert p.returncode not in (0, 4), p.stdout + p.stderr
    assert "VERDICT FAIL" in p.stdout
    assert (
        "RECONCILE-OWNED-RED Wiki drift gates: lambdas/web/platform_counts.py" in p.stdout
    ), "the drift gate's own classification line should still print — it is the OTHER check that fails the set"


def test_an_empty_drift_files_list_is_never_vacuously_clean():
    checks = _all_green_checks(extra=[_wiki_drift_check(drift_files=[])])
    path = _write_fixture(checks)
    p = _run(["--fixture", path, "--no-derive", "--expect", "Wiki drift gates"], path_override=_no_gh_path())
    assert p.returncode not in (0, 4), p.stdout + p.stderr
    assert "NONGREEN Wiki drift gates" in p.stdout


def test_wiki_drift_gates_without_a_driftfiles_field_is_a_plain_nongreen():
    # Pre-#3200 shape (no driftFiles at all, e.g. a real-mode enrichment that
    # backed off) — must behave exactly as before: a plain terminal failure,
    # never accidentally classified.
    checks = _all_green_checks(extra=[_wiki_drift_check()])
    path = _write_fixture(checks)
    p = _run(["--fixture", path, "--no-derive", "--expect", "Wiki drift gates"], path_override=_no_gh_path())
    assert p.returncode not in (0, 4), p.stdout + p.stderr
    assert "NONGREEN Wiki drift gates FAILURE" in p.stdout


def _source_call(body, stdin=None):
    script = f"""
set -uo pipefail
source '{_SCRIPT}' --source-only
{body}
"""
    return subprocess.run(["bash", "-c", script], input=stdin, capture_output=True, text=True, timeout=15)


def test_reconcile_owned_pattern_is_extracted_from_agent_commit_sh_not_hand_listed():
    p = _source_call("_derive_reconcile_owned_pattern")
    pattern = p.stdout.strip()
    assert pattern, p.stdout + p.stderr
    # The regression proof: the derived pattern must be LIFTED VERBATIM out of
    # agent_commit.sh's own refusal list, never re-typed as a second copy that
    # can silently drift from the one real enforcement point (the issue calls
    # this out explicitly).
    agent_commit_path = os.path.join(_REPO, "deploy", "agent_commit.sh")
    with open(agent_commit_path, encoding="utf-8") as f:
        content = f.read()
    assert pattern in content, "the derived pattern must appear verbatim in agent_commit.sh"


def test_is_reconcile_owned_path_matches_the_generated_counter_module():
    p = _source_call('_is_reconcile_owned_path "lambdas/web/platform_counts.py" && echo OWNED || echo NOT_OWNED')
    assert p.stdout.strip() == "OWNED", p.stdout + p.stderr


def test_is_reconcile_owned_path_matches_any_docs_file_via_the_glob():
    # The regression proof for the array-splitting approach: `docs/*` must stay
    # a literal PATTERN, not get pathname-expanded against whatever docs/ files
    # happen to exist in the current directory (caught live while building this
    # — an unquoted `(${pattern})` array assignment silently did exactly that).
    p = _source_call('_is_reconcile_owned_path "docs/A_FILE_THAT_DOES_NOT_EXIST.md" && echo OWNED || echo NOT_OWNED')
    assert p.stdout.strip() == "OWNED", p.stdout + p.stderr


def test_is_reconcile_owned_path_rejects_a_real_source_file():
    p = _source_call('_is_reconcile_owned_path "cdk/stacks/core_stack.py" && echo OWNED || echo NOT_OWNED')
    assert p.stdout.strip() == "NOT_OWNED", p.stdout + p.stderr


def test_is_reconcile_owned_path_rejects_a_file_merely_under_lambdas_web():
    # lambdas/web/ holds ~130 hot endpoint modules; only the ONE generated
    # counter file is reconcile-owned. Sibling modules must never match.
    p = _source_call('_is_reconcile_owned_path "lambdas/web/site_api_common.py" && echo OWNED || echo NOT_OWNED')
    assert p.stdout.strip() == "NOT_OWNED", p.stdout + p.stderr


def test_extract_wiki_drift_files_parses_the_real_captured_log_shape():
    # Byte-for-byte grounded in run 32998950747 / job 98275389042 (2026-08-26,
    # PR #3201) — `gh run view --job <id> --log`'s own
    # JOBNAME<TAB>STEPNAME<TAB>TIMESTAMPZ<content> line shape, not a hand-typed
    # sample.
    raw_log = (
        "Wiki drift gates\tLiteral-drift gate (sync_doc_metadata --check)\t"
        "2026-08-26T18:18:42.0576789Z \n"
        "Wiki drift gates\tLiteral-drift gate (sync_doc_metadata --check)\t"
        "2026-08-26T18:18:42.0580151Z [lambdas/web/platform_counts.py]\n"
        "Wiki drift gates\tLiteral-drift gate (sync_doc_metadata --check)\t"
        "2026-08-26T18:18:42.0580910Z   ~ DISCOVERED_COUNTS test_count: 17381 → 17392\n"
        "Wiki drift gates\tLiteral-drift gate (sync_doc_metadata --check)\t"
        "2026-08-26T18:18:42.0594356Z   ❌ CHECK FAILED — 1 stale literal(s) across 1 file(s):\n"
        "Wiki drift gates\tLiteral-drift gate (sync_doc_metadata --check)\t"
        "2026-08-26T18:18:42.0594885Z        - lambdas/web/platform_counts.py\n"
        "Wiki drift gates\tLiteral-drift gate (sync_doc_metadata --check)\t"
        "2026-08-26T18:18:42.0595441Z   Fix: python3 deploy/sync_doc_metadata.py --apply\n"
    )
    p = _source_call("_extract_wiki_drift_files", stdin=raw_log)
    assert p.stdout.strip().splitlines() == ["lambdas/web/platform_counts.py"], p.stdout + p.stderr


def test_extract_wiki_drift_files_handles_multiple_files():
    raw_log = (
        "Wiki drift gates\tLiteral-drift gate (sync_doc_metadata --check)\t"
        "2026-08-26T18:18:42.0594356Z   ❌ CHECK FAILED — 2 stale literal(s) across 2 file(s):\n"
        "Wiki drift gates\tLiteral-drift gate (sync_doc_metadata --check)\t"
        "2026-08-26T18:18:42.0594885Z        - lambdas/web/platform_counts.py\n"
        "Wiki drift gates\tLiteral-drift gate (sync_doc_metadata --check)\t"
        "2026-08-26T18:18:42.0594999Z        - docs/DECISIONS.md\n"
        "Wiki drift gates\tLiteral-drift gate (sync_doc_metadata --check)\t"
        "2026-08-26T18:18:42.0595441Z   Fix: python3 deploy/sync_doc_metadata.py --apply\n"
    )
    p = _source_call("_extract_wiki_drift_files", stdin=raw_log)
    assert p.stdout.strip().splitlines() == ["lambdas/web/platform_counts.py", "docs/DECISIONS.md"], p.stdout + p.stderr


def test_extract_wiki_drift_files_parses_the_raw_rest_endpoint_log_shape():
    # #3209: `gh run view --job <id> --log` (the #3200 original source) reliably
    # omitted the failing step's own output for PR #3206's drift-gate job
    # (98291682348) while including 404-shaped lines for every OTHER step —
    # reproduced twice, not transient. `gh api repos/.../actions/jobs/<id>/logs`
    # returned the block reliably instead. That endpoint's shape has NO
    # `JOBNAME<TAB>STEPNAME<TAB>` prefix — just a bare `TIMESTAMPZ content` line —
    # so this is the regression proof that `_extract_wiki_drift_files` (unchanged
    # by #3209; only the log SOURCE moved) still parses it via its leading-timestamp
    # `sub()`, not the tab-split. These are the REAL bytes of that job's log
    # (`gh api repos/averagejoematt/life-platform/actions/jobs/98291682348/logs`,
    # captured 2026-08-26), not synthesized text.
    raw_log = (
        "2026-08-26T19:10:43.1516897Z [docs/SCHEMA.md] — already in sync ✓\n"
        "2026-08-26T19:10:43.1517391Z [docs/SLOs.md] — already in sync ✓\n"
        "2026-08-26T19:10:43.1517885Z [docs/TESTING.md] — already in sync ✓\n"
        "2026-08-26T19:10:43.1518941Z [docs/content/CAREER_ARTIFACT_SUBMISSION_KIT.md] — already in sync ✓\n"
        "2026-08-26T19:10:43.1519773Z [docs/content/ESSAY_ORG_CHART_OF_ONE.md] — already in sync ✓\n"
        "2026-08-26T19:10:43.1520184Z \n"
        "2026-08-26T19:10:43.1520364Z ============================================================\n"
        "2026-08-26T19:10:43.1521001Z   ❌ CHECK FAILED — 1 stale literal(s) across 1 file(s):\n"
        "2026-08-26T19:10:43.1521538Z        - lambdas/web/platform_counts.py\n"
        "2026-08-26T19:10:43.1522072Z   Fix: python3 deploy/sync_doc_metadata.py --apply\n"
        "2026-08-26T19:10:43.1522615Z ============================================================\n"
        "2026-08-26T19:10:43.1522940Z \n"
        "2026-08-26T19:10:43.1708661Z ##[error]Process completed with exit code 1.\n"
    )
    p = _source_call("_extract_wiki_drift_files", stdin=raw_log)
    assert p.stdout.strip().splitlines() == ["lambdas/web/platform_counts.py"], p.stdout + p.stderr


def test_enrich_wiki_drift_checks_json_sources_the_raw_rest_endpoint_not_gh_run_view():
    # #3209's actual code-level fix: `_enrich_wiki_drift_checks_json` must call
    # `gh api repos/${REPO}/actions/jobs/${jobid}/logs`, not
    # `gh run view --job ... --log` (the unreliable #3200 original). A static
    # sweep rather than a live-`gh` proof, matching how this function's other
    # fail-closed branches are already covered (it "is nothing but `gh`/`jq`
    # plumbing" per its own docstring — not unit-tested by invocation).
    code = "".join(_non_comment_lines(_SCRIPT))
    assert 'gh api "repos/${REPO}/actions/jobs/${jobid}/logs"' in code, "the reliable log source must be present"
    assert "gh run view --job" not in code, "the unreliable #3200 log source must be gone, not merely supplemented"


# ── structural guarantees: never merges, never truncates a sha ────────────────


def _non_comment_lines(path):
    """Lines of executable bash, with full-line `#` comments stripped — the header
    block deliberately NAMES the forbidden patterns in prose (documenting what NOT
    to do), so a plain substring search over the whole file would false-positive on
    its own warning comments. Inline trailing comments are left alone (none of the
    patterns under test appear as inline comments in this script)."""
    with open(path, encoding="utf-8") as f:
        return [line for line in f if not line.strip().startswith("#")]


def test_script_never_calls_gh_pr_merge():
    code = "".join(_non_comment_lines(_SCRIPT))
    assert "pr merge" not in code, "wait_pr_green.sh must never merge — the verdict is always a separate, deliberate command"


def test_script_never_hand_rolls_a_short_sha_actions_runs_query():
    code = "".join(_non_comment_lines(_SCRIPT))
    assert "actions/runs?head_sha=" not in code, "the short-sha query class this script exists to eliminate"


def test_script_rejects_a_non_full_sha_defensively():
    with open(_SCRIPT, encoding="utf-8") as f:
        content = f.read()
    assert "-ne 40" in content, "the full-sha assertion must be a literal length check, not a comment-only promise"


def test_missing_pr_number_and_missing_fixture_both_print_usage_and_exit_nonzero():
    # No network, no `gh` call — argument validation happens before either mode's
    # gh/fixture branch, so this must fail fast on argument shape alone.
    p = _run([], path_override=_no_gh_path())
    assert p.returncode != 0
    assert "usage:" in (p.stdout + p.stderr).lower()
    assert "GH_WAS_CALLED" not in p.stderr


# ── #3532: the expected set is DERIVED from the workflow YAML ────────────────
#
# THE DEFECT. `derive_expected_checks` carried two hand-written regexes restating
# v4-gate.yml's and docs-ci.yml's `pull_request.paths` filters. Both had drifted (the v4
# one missed `tests/js/**`, `package.json` and the two JS-graph scripts; the docs-ci one
# missed `.github/workflows/**` and six named gate scripts), and `surface-drift.yml` — a
# THIRD path-filtered PR workflow — was absent entirely. The four example paths the old
# tests checked all happened to be on the covered side of the drift, so the guard was
# green the whole time. These tests replace example-checking with SET parity: every glob
# in every live PR path filter must attract its workflow's check names.

_WORKFLOW_DIR = os.path.join(_REPO, ".github", "workflows")


def _wpc():
    import importlib.util

    spec = importlib.util.spec_from_file_location("workflow_path_checks", os.path.join(_REPO, "deploy", "workflow_path_checks.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _glob_example(glob):
    """A concrete repo-relative path that a GitHub `paths:` glob must match."""
    if glob.endswith("/**"):
        return glob[:-3] + "/synthesized_example_3532.txt"
    if glob == "**":
        return "anything.txt"
    if "*" in glob:
        # `scripts/check_doc_*.py` / `scripts/v4_*.py` — fill the star in place.
        return glob.replace("*", "synth3532")
    return glob


def test_every_pr_path_filter_glob_attracts_its_checks():
    """SET parity, not examples: for EVERY glob in EVERY PR-triggered workflow's
    `paths:` filter, a synthesized matching path must derive that workflow's check
    names out of the shell function the watcher actually calls."""
    wpc = _wpc()
    themap = wpc.pr_path_conditional_checks()
    assert themap, "no path-conditional PR workflows discovered — the derivation is dark"
    by_glob = {}
    for check, globs in themap.items():
        for g in globs:
            by_glob.setdefault(g, set()).add(check)
    missing = []
    for glob, checks in sorted(by_glob.items()):
        example = _glob_example(glob)
        p = _derive(example)
        for check in sorted(checks):
            if check not in p.stdout:
                missing.append(f"{glob} -> {example}: expected {check!r}, got {p.stdout.strip()!r}")
    assert not missing, "path filters whose check never derives:\n" + "\n".join(missing)


def test_the_four_paths_the_issue_named_now_derive_their_checks():
    """#3532's own reproduction, pinned. Each of these printed ONLY the six baseline
    names before the YAML derivation landed."""
    for path, expected in (
        ("tests/js/coach_asof.test.mjs", "Migration coverage + HTML well-formedness"),
        ("package.json", "Render + accuracy gate (local render)"),
        (".github/workflows/docs-ci.yml", "Wiki drift gates"),
        ("scripts/skill_lint.py", "Wiki drift gates"),
        ("scripts/gate_census.py", "Wiki drift gates"),
        ("deploy/doc_platform_counts.py", "Wiki drift gates"),
        # Never in the old regexes at all — surface-drift.yml was invisible to the watcher.
        ("lambdas/web/site_api_coach.py", "Surface-drift gate (new pages/routes/crons/JS land registered)"),
        ("tests/api_schemas/anything.json", "Surface-drift gate (new pages/routes/crons/JS land registered)"),
    ):
        p = _derive(path)
        assert expected in p.stdout, f"{path} must derive {expected!r}; got:\n{p.stdout}{p.stderr}"


def test_negative_control_a_path_in_no_pr_filter_gets_only_the_baseline():
    # This very file plus the watcher itself: `deploy/**` is a PUSH filter, never a
    # pull_request one. If this ever fails, the derivation has gone permissive.
    p = _derive("deploy/wait_pr_green.sh\\ndeploy/workflow_path_checks.py")
    assert p.stdout.strip().split("\n") == _BASELINE, p.stdout + p.stderr


def test_glob_semantics_star_does_not_cross_a_slash():
    wpc = _wpc()
    assert wpc.path_matches_glob("scripts/v4_build_rss.py", "scripts/v4_*.py")
    assert not wpc.path_matches_glob("scripts/sub/v4_build_rss.py", "scripts/v4_*.py")
    assert wpc.path_matches_glob("site/a/b/c.html", "site/**")
    # The dotfile filters docs-ci.yml actually uses — a naive lstrip("./") eats the dot.
    assert wpc.path_matches_glob(".github/workflows/docs-ci.yml", ".github/workflows/**")
    assert wpc.path_matches_glob(".claude/skills/deploy/SKILL.md", ".claude/skills/**")


def test_the_stdlib_fallback_parser_agrees_with_pyyaml_on_every_workflow():
    """`.github/actions/setup-ci` installs NO packages (#3234), so the derivation must
    not hard-depend on PyYAML. The fallback is only trustworthy if it agrees with the
    real parser on the live corpus — asserted file by file, not on a sample."""
    yaml = __import__("pytest").importorskip("yaml")
    assert yaml  # the guard is the import itself
    wpc = _wpc()
    mismatches = []
    for fn in sorted(os.listdir(_WORKFLOW_DIR)):
        if not fn.endswith((".yml", ".yaml")):
            continue
        with open(os.path.join(_WORKFLOW_DIR, fn), encoding="utf-8") as f:
            text = f.read()
        a = wpc._parse_with_yaml(text)
        b = wpc._parse_without_yaml(text)
        if a != b:
            mismatches.append(f"{fn}:\n  yaml    : {a}\n  fallback: {b}")
    assert not mismatches, "fallback parser disagrees with PyYAML:\n" + "\n\n".join(mismatches)


def test_a_failed_derivation_refuses_to_watch_rather_than_truncating():
    """Fail-closed: if the derivation cannot run, the watcher aborts. The old shape
    (`done < <(derive_expected_checks …)`) discarded the exit status, so a broken
    derivation read as 'no path-conditional checks' — a silently truncated set."""
    path = _write_fixture(_all_green_checks())
    env = dict(os.environ)
    env["WAIT_PR_GREEN_DERIVE_CMD"] = "false"
    env["PATH"] = _no_gh_path()
    p = subprocess.run(["bash", _SCRIPT, "--fixture", path], capture_output=True, text=True, timeout=30, env=env)
    assert p.returncode != 0, p.stdout + p.stderr
    assert "refusing to watch a truncated set" in (p.stdout + p.stderr)


# ── #3532: an ATTACHED red is a red, expected or not ─────────────────────────


def test_an_unexpected_attached_red_fails_the_verdict():
    checks = _all_green_checks([_check("Some gate the derivation missed", "FAILURE", "fail")])
    path = _write_fixture(checks)
    p = _run(["--fixture", path, "--no-derive"], path_override=_no_gh_path())
    assert p.returncode == 1, p.stdout + p.stderr
    assert "NONGREEN Some gate the derivation missed" in p.stdout
    assert "VERDICT FAIL" in p.stdout


def test_an_unexpected_SKIPPED_check_is_not_a_red_positive_control():
    """The negative control that keeps the sweep from crying wolf: `skipping` is the
    NORMAL outcome for a path-conditional job on a PR that misses its paths, and
    `cancel` is what `cancel-in-progress` concurrency produces. Neither may fail a
    watch it was never asserted in."""
    checks = _all_green_checks(
        [
            _check("A path-conditional gate that legitimately skipped", "SKIPPED", "skipping"),
            _check("A superseded run cancelled by concurrency", "CANCELLED", "cancel"),
        ]
    )
    path = _write_fixture(checks)
    p = _run(["--fixture", path, "--no-derive"], path_override=_no_gh_path())
    assert p.returncode == 0, p.stdout + p.stderr
    assert "VERDICT SUCCESS" in p.stdout


def test_an_expected_check_keeps_its_stricter_treatment():
    # A SKIPPED check that we asserted BY NAME is still a hard red — unchanged by #3532.
    checks = _all_green_checks([_check("Wiki drift gates", "SKIPPED", "skipping")])
    path = _write_fixture(checks)
    p = _run(["--fixture", path, "--no-derive", "--expect", "Wiki drift gates"], path_override=_no_gh_path())
    assert p.returncode == 1, p.stdout + p.stderr
    assert "NONGREEN Wiki drift gates" in p.stdout


# ── #3659: gh 2.100.0 refuses a log body with escape sequences ───────────────
def _fake_gh(tmp_path, *, supports_flag: bool, body: str = "LOG BODY"):
    """A `gh` stub reproducing 2.100.0's behaviour on an Actions log.

    WITHOUT --allow-escape-sequences it prints NOTHING to stdout and writes only a
    warning to stderr, exiting 0 — so a caller that reads stdout gets an empty string
    and no error to notice. That silence is the whole defect.
    """
    gh = tmp_path / "gh"
    gh.write_text(
        "#!/usr/bin/env bash\n"
        'for a in "$@"; do\n'
        '  if [ "$a" = "--allow-escape-sequences" ]; then\n'
        + (f'    printf "%s" {body!r}; exit 0\n' if supports_flag else '    echo "unknown flag: --allow-escape-sequences" >&2; exit 1\n')
        + "  fi\n"
        "done\n"
        + (
            'echo "the response contains terminal escape sequences; pass --allow-escape-sequences to output it anyway" >&2\n' "exit 0\n"
            if supports_flag
            else f'printf "%s" {body!r}; exit 0\n'
        ),
        encoding="utf-8",
    )
    gh.chmod(0o755)
    return gh


def _run_fetch(tmp_path, gh):
    """Drive the script's own log-fetch idiom with `gh` stubbed on PATH."""
    snippet = (
        "REPO=owner/repo; jobid=1;\n"
        'raw_log=$(gh api --allow-escape-sequences "repos/${REPO}/actions/jobs/${jobid}/logs" 2>/dev/null) '
        '|| raw_log=$(gh api "repos/${REPO}/actions/jobs/${jobid}/logs" 2>/dev/null) || raw_log="";\n'
        'printf "%s" "$raw_log"\n'
    )
    return subprocess.run(
        ["bash", "-c", snippet],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{gh.parent}:{os.environ['PATH']}"},
    ).stdout


def test_MUST_FAIL_without_the_flag_the_log_body_is_EMPTY_and_nothing_errors(tmp_path):
    """The defect, reproduced: bare `gh api .../logs` yields zero bytes and exit 0.

    Measured live on this repo 2026-09-16 — bare returned 0 bytes, the flag returned
    49,934 bytes on the same job. Downstream, `_extract_wiki_drift_files` finds nothing
    in an empty string, the enrichment returns the checks unchanged, and a
    reconcile-owned literal drift degrades from RECONCILE-OWNED-RED (exit 4, mergeable)
    to a plain FAIL. The watcher does not get louder when it goes blind; it gets quieter.
    """
    gh = _fake_gh(tmp_path, supports_flag=True)
    bare = subprocess.run(
        ["bash", "-c", 'gh api "repos/o/r/actions/jobs/1/logs" 2>/dev/null; printf "|END"'],
        capture_output=True,
        text=True,
        # PATH is derived from the stub itself, so the dependency is explicit rather
        # than an unused local that only matters for its side effect.
        env={**os.environ, "PATH": f"{gh.parent}:{os.environ['PATH']}"},
    )
    assert bare.stdout == "|END", "the bare call should yield an EMPTY body — the stub does not reproduce gh 2.100.0"
    assert bare.returncode == 0, "and it should not error, which is why the failure is silent"


def test_WITH_the_flag_the_log_body_comes_back(tmp_path):
    assert _run_fetch(tmp_path, _fake_gh(tmp_path, supports_flag=True)) == "LOG BODY"


def test_an_OLDER_gh_that_lacks_the_flag_still_works_via_the_fallback(tmp_path):
    """The flag is recent. An older gh both lacks it AND does not need it — it never
    refused. Probing the flag rather than parsing `gh --version` keeps both directions
    working, and this is the control that proves the fallback is live."""
    assert _run_fetch(tmp_path, _fake_gh(tmp_path, supports_flag=False)) == "LOG BODY"


def test_the_script_passes_the_flag_and_keeps_a_bare_fallback():
    code = "".join(_non_comment_lines(_SCRIPT))
    assert (
        'gh api --allow-escape-sequences "repos/${REPO}/actions/jobs/${jobid}/logs"' in code
    ), "the raw-log fetch does not pass --allow-escape-sequences (#3659)"
    assert (
        'gh api "repos/${REPO}/actions/jobs/${jobid}/logs"' in code
    ), "the bare fallback for an older gh was removed — that breaks gh < 2.100"
