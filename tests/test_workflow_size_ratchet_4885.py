"""tests/test_workflow_size_ratchet_4885.py — a down-only size ratchet on .github/workflows (#4885, D5).

ci-cd.yml grew 1440 -> 1748 lines with 831 inline ``run:`` lines and nothing policed it. This records,
per workflow, the physical line count and the inline ``run:`` line count, and FAILS on growth in
either. Shrinking is always allowed (tighten the number — that is the ratchet doing its job). A new
workflow has no entry and so is held to its measured size by being added here in the same PR.

The fix for a red is to move the shell into a tested ``scripts/`` or ``deploy/`` entrypoint (the
precedent: deploy/validate_lambda_map.sh), not to raise a number.
"""

import pathlib

import yaml

_REPO = pathlib.Path(__file__).resolve().parent.parent
_WF = _REPO / ".github" / "workflows"

# workflow -> (physical lines, inline run: lines). Down-only. Named *_COUNTS: a *_BASELINE name is
# read as a gate registry by the census.
WORKFLOW_SIZE_COUNTS: dict = {
    "ci-cd.yml": (1730, 744),  # #5316: the rollback loop moved to deploy/rollback_fleet.sh
    "ci-lint.yml": (395, 108),  # #5723: the SBOM step's shell moved to deploy/generate_sbom.sh (was 436/148 after #5473)
    "ci-test.yml": (439, 124),
    "citation-network-check.yml": (
        104,
        24,
    ),  # 2026-11-01: the two live pytest halves + the auto-filed tracker moved here from the pre-merge lane (owner direction)
    "codeql.yml": (
        87,
        1,
    ),  # #6705: no upload; ONE run line calling scripts/codeql_sarif_gate.py (the SARIF-vs-baseline verdict) — was (137, 0)
    "config-drift.yml": (280, 154),
    "cron-freshness.yml": (149, 3),
    "dependabot-automerge.yml": (105, 37),
    "deploy-wedge-watch.yml": (153, 46),
    "docs-ci.yml": (296, 14),
    "eval-harvest.yml": (79, 10),
    "fresh-eyes.yml": (96, 11),
    "golden-brief-eval.yml": (199, 39),
    "drift-sentinel.yml": (112, 15),  # #6349: the drift sentinel's own workflow (the step relocated from remediation-agent.yml)
    "hae-webhook-ingress-drift.yml": (77, 5),
    "operating-calendar.yml": (67, 13),
    "pii-endpoint-sweep.yml": (119, 17),
    "panel-rubric-gate.yml": (82, 4),  # #5072: the panel rubric gate (new on the wave-2 PR; the owner's review of it is named there)
    "iam-gate-pr.yml": (60, 4),  # #5221: the additive-IAM gate at PR time (new on the followups-a integration PR)
    "monitoring-profile.yml": (45, 2),  # #6747: the monitoring profile synth contract at PR time (new; both run lines call an entrypoint)
    "layer-pip-audit.yml": (84, 3),  # #5473: the layer-manifest pip-audit (weekly + PRs on the manifests)
    "pr-checks.yml": (414, 44),
    "raw-kms-readability.yml": (112, 15),
    "remediation-agent.yml": (184, 33),
    "secret-scan.yml": (89, 13),
    "served-coach-facts.yml": (80, 15),
    "site-deploy.yml": (
        696,
        154,
    ),  # 2026-11-12: the Site API readiness gate (api-readiness + deferred jobs, the api_readiness input), each run ONE line calling deploy/www_api_readiness.py — the same module as web-preview-deploy.yml; was (650, 152)
    "surface-drift.yml": (51, 1),
    "v4-gate.yml": (170, 31),
    "visual-qa.yml": (
        311,
        97,
    ),  # #6223: the public artifact upload became a private archive copy; both archive legs moved to deploy/archive_qa_sweep.sh
    "webkit-mobile-qa.yml": (174, 26),
    "web-gate.yml": (
        131,
        6,
    ),  # #5530: the v9 build gate (new); its shell lives in scripts/check_www_build.py + tests/web_preview_gate.py; #5534: +2 path lines (deploy/www_owned_paths.py); required-check PR: +46 lines / +2 run lines — the scope + verdict jobs, each ONE line calling scripts/check_web_gate_required.py (was 84, 4); #5609: +1 path line (scripts/www_verbatim.py, the rule both www gates call)
    "web-preview-deploy.yml": (
        302,
        17,
    ),  # #6083: +1 job (public-copies, both targets) whose one step is the pinned boto3 install (the ci_pins.py form, two lines) + ONE line calling scripts/check_public_copies.py, and the rollback job's needs/if/env carry its verdict (the decline lives in deploy/www_root_rollback.sh) — was (281, 14). 2026-11-14: +2 run lines in the existing build step (no new step, so the census's positional step ids hold) — the pinned Pillow for the share cards the build script draws (scripts/v9_og_images.py), installed via ci_pins.py because the dark-flag sweep requires the job to install what its scripts import — was (280, 12). #5534: preview + ROOT targets, four root-only jobs (smoke, visual, record-previous, rollback); every run line is one tested entrypoint (deploy/www_deploy_target.py, www_build_target.sh, www_preview_sync.sh, www_root_rollback.sh) — was (72, 5) at #5530; 2026-11-12 (run 43124939822): +2 jobs (api-readiness, deferred) + the api_readiness input, each run ONE line calling deploy/www_api_readiness.py — was (228, 10)
    "web-deploy-resume.yml": (
        69,
        1,
    ),  # #6348: +9 lines, none of them shell — the retry_failed dispatch input, the env line that carries it, and the header's failed-is-terminal policy; still ONE run line (deploy/www_api_readiness.py resume). Was (60, 1), new 2026-11-12
    "wrap-nightly.yml": (137, 11),  # #5316 box 2 + #5143 box 4: two AWS read-only legs (matrix rows + header, one guarded pip line)
}


def measure(path: pathlib.Path) -> tuple:
    text = path.read_text(encoding="utf-8")
    lines = len(text.splitlines())
    doc = yaml.safe_load(text) or {}
    run_lines = 0
    for job in (doc.get("jobs") or {}).values():
        for step in (job or {}).get("steps") or []:
            run = step.get("run") if isinstance(step, dict) else None
            if isinstance(run, str):
                run_lines += len(run.splitlines())
    return lines, run_lines


def offenders(counts: dict, root: pathlib.Path = _WF) -> list:
    out = []
    for path in sorted(root.glob("*.yml")):
        lines, run_lines = measure(path)
        if path.name not in counts:
            out.append(f"{path.name}: not in WORKFLOW_SIZE_COUNTS (measured {lines} lines / {run_lines} run lines)")
            continue
        max_lines, max_run = counts[path.name]
        if lines > max_lines:
            out.append(f"{path.name}: {lines} lines > recorded {max_lines}")
        if run_lines > max_run:
            out.append(f"{path.name}: {run_lines} inline run lines > recorded {max_run}")
    return out


def test_workflows_do_not_grow():
    bad = offenders(WORKFLOW_SIZE_COUNTS)
    assert not bad, (
        "workflow size grew (#4885) — extract inline shell to a tested scripts/ or deploy/ entrypoint "
        "(see deploy/validate_lambda_map.sh) instead of raising a number:\n  " + "\n  ".join(bad)
    )


def test_mutation_appended_lines_go_red(tmp_path):
    """Control: appending lines to a workflow, with no reduction elsewhere, must be reported."""
    wf = tmp_path / "ci-cd.yml"
    src = _WF / "ci-cd.yml"
    wf.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    counts = {"ci-cd.yml": measure(wf)}
    assert offenders(counts, tmp_path) == []
    wf.write_text(wf.read_text(encoding="utf-8") + "# padding\n", encoding="utf-8")
    assert any("lines >" in o for o in offenders(counts, tmp_path))
    # and inline run growth is caught independently of file length
    text = src.read_text(encoding="utf-8")
    marker = "        run: bash deploy/validate_lambda_map.sh\n"
    assert marker in text
    wf.write_text(
        text.replace(marker, marker.replace("bash deploy/validate_lambda_map.sh", "|\n          echo a\n          echo b")),
        encoding="utf-8",
    )
    assert any("inline run lines" in o for o in offenders(counts, tmp_path))


def test_extracted_block_stays_extracted():
    text = (_WF / "ci-cd.yml").read_text(encoding="utf-8")
    assert "run: bash deploy/validate_lambda_map.sh" in text
