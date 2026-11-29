"""#3251 (owner decision, option C1, 2026-08-30) and #6340 (owner ruling 2026-11-29) — the AI CI
gate cadence is a pin, not a comment.

The cadence today:

  VISION  weekly full surface (visual-qa.yml, Sunday) + on demand. The per-deploy copies
          (ci-cd.yml, site-deploy.yml) ask for `--ai-qa --ai-qa-max-tier 1` ONLY on an
          `ai_qa=true` workflow_dispatch; every push runs the deterministic sweep and hands it
          `--ai-qa-skipped "<reason>"` so the non-run is reported, never a silent pass (#4652).
  PROSE   the daily standalone (visual-qa.yml) on every fire unless the qa-level dial says
          lean/off; never on a per-deploy copy (#3251 C1: reader_truth_qa was $0.193/run = 81%
          of the $0.239 pair, n=16 deploy runs).

#6340 superseded C1's per-deploy vision pass on the corrected catch record: the catch C1
credited to the vision gate (2026-08-27) was the reader-truth prose judge's, per
docs/INCIDENT_LOG.md, and no AI-vision-only catch is recorded.

Why a test: the decision first existed only as prose in issue comments (#3251's own
finding), and the workflow flags are hardcoded literals that a well-meaning "keep the
three copies in sync" edit would re-align in either direction. A `--reader-truth`
re-added to a deploy copy silently re-prices the gate ~5x; a judge call moved back out of
its dispatch-only branch silently re-buys ~470 vision runs a month; one dropped from the
standalone silently removes the platform's only scheduled AI check. All red here.
scripts/gate_census.py's entry for the per-deploy job is held to the workflow's actual
invocation for the same reason. Cadence is a workflow question; the budget band is not
touched — the gates stay in ADR-125's operator-truth placement (cutoff 3).
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github" / "workflows"
PER_DEPLOY = ("ci-cd.yml", "site-deploy.yml")
STANDALONE = "visual-qa.yml"
_INVOKE = re.compile(r"^\s*python3 qa/visual_qa\.py\b.*$", re.M)


def _invocations(name: str) -> list[str]:
    lines = _INVOKE.findall((WF / name).read_text(encoding="utf-8"))
    assert lines, f"{name}: no `python3 qa/visual_qa.py` invocation found"
    return [ln.strip() for ln in lines]


# The sanctioned non-judge sweep lines, each with the guard it must sit behind. Both hand the sweep a
# reason (#4652). #6340: the cadence skip — every run that is not an `ai_qa=true` dispatch. #4589:
# ci-cd.yml's reader-surface SKIP, which still applies to a judge that WAS asked for.
_CADENCE_SKIP_INVOCATION = 'python3 qa/visual_qa.py --screenshot --ai-qa-skipped "${AI_QA_OFF}"'
_GATED_SKIP_INVOCATION = 'python3 qa/visual_qa.py --screenshot --ai-qa-skipped "${SKIP_REASON}"'
_SKIP_SITS_BEHIND = {
    "ci-cd.yml": {
        _CADENCE_SKIP_INVOCATION: 'if [ "${AI_QA}" != "true" ]; then',
        _GATED_SKIP_INVOCATION: 'elif [ "${RUN_AI}" = "false" ]; then',
    },
    "site-deploy.yml": {_CADENCE_SKIP_INVOCATION: "else"},
}
_JUDGE_SITS_BEHIND = {"ci-cd.yml": "else", "site-deploy.yml": 'if [ "${AI_QA}" = "true" ]; then'}


def _line_before(text: str, invocation: str) -> str:
    lines = [ln.strip() for ln in text.splitlines()]
    hits = [i for i, ln in enumerate(lines) if ln == invocation]
    assert len(hits) == 1, f"expected exactly one {invocation!r}, found {len(hits)}"
    return lines[hits[0] - 1]


def _ai_invocations(name: str) -> list[str]:
    """The judge-running invocation(s): every sweep line except the guarded, reason-carrying skip lines."""
    invs = _invocations(name)
    text = (WF / name).read_text(encoding="utf-8")
    for skip, guard in _SKIP_SITS_BEHIND[name].items():
        assert _line_before(text, skip) == guard, f"{name}: {skip!r} is not directly behind {guard!r}"
        invs = [c for c in invs if c != skip]
    return invs


def test_per_deploy_copies_run_the_vision_gate_only_and_only_when_asked():
    for name in PER_DEPLOY:
        text = (WF / name).read_text(encoding="utf-8")
        invs = _ai_invocations(name)
        assert len(invs) == 1, f"{name}: expected exactly one judge invocation, got {invs}"
        (cmd,) = invs
        flags = cmd.split()
        assert (
            "--screenshot" in flags and "--ai-qa" in flags and "--ai-qa-max-tier 1" in cmd
        ), f"{name}: the on-demand vision gate must keep the #1428 shape (--screenshot --ai-qa --ai-qa-max-tier 1): {cmd}"
        assert "--reader-truth" not in flags, (
            f"{name}: --reader-truth is back on a per-deploy copy — that reverses #3251's C1 decision "
            f"(~$0.19/run, 81% of the pair) without a recorded reversal: {cmd}"
        )
        # #6340: the judge is behind the ask, and the ask can only come from the dispatch input.
        assert _line_before(text, cmd) == _JUDGE_SITS_BEHIND[name], (
            f"{name}: the vision judge left its dispatch-only branch — that re-buys the per-deploy pass #6340 retired "
            "(owner ruling 2026-11-29) without a recorded reversal"
        )
        assert re.findall(r"^\s*AI_QA: (\S+ \S+ \S+)", text, re.M) == [
            "${{ github.event.inputs.ai_qa }}"
        ], f"{name}: AI_QA has another source"


def test_the_weekly_vision_pass_is_still_a_real_scheduled_path():
    """#6340 leans on it: with the per-deploy pass gone, visual-qa.yml's Sunday fire is the only SCHEDULED vision run."""
    text = (WF / STANDALONE).read_text(encoding="utf-8")
    (cmd,) = _invocations(STANDALONE)
    assert "steps.cadence.outputs.ai_qa_flag" in cmd, f"{STANDALONE}: the sweep no longer passes the vision flag: {cmd}"
    assert re.search(r'AI="--ai-qa(?: [^"]*)?"', text), f"{STANDALONE}: no branch of the cadence step turns the vision judge on"
    assert "schedule:" in text and "workflow_dispatch:" in text, f"{STANDALONE}: lost its schedule or its manual trigger"


def test_daily_standalone_is_the_prose_judges_home():
    text = (WF / STANDALONE).read_text(encoding="utf-8")
    (cmd,) = _invocations(STANDALONE)
    assert "steps.cadence.outputs.reader_truth_flag" in cmd, f"{STANDALONE}: the sweep no longer passes the reader-truth flag: {cmd}"
    assert (
        'RT="--reader-truth"' in text
    ), f"{STANDALONE}: the cadence step no longer defaults --reader-truth ON — the only CI prose check went dark"
    cleared = text.count('RT=""')
    assert cleared == 3, (
        f"{STANDALONE}: RT is cleared in {cleared} branches; exactly three are sanctioned — qa-level off, lean, and "
        "#4589's reader-surface SKIP (owner ruling 2026-10-03) — a fourth silently removes the platform's only CI "
        "prose truth-check"
    )
    # The #4589 clear is the one that is conditional on a computed diff: it must sit inside the SKIP arm.
    assert 'case "$V" in *"(#4589): SKIP"*) RT=""' in text, f"{STANDALONE}: the third RT clear is not the #4589 SKIP arm"
    assert text.index('RT="--reader-truth"') < text.index('RT=""'), f"{STANDALONE}: the default must be set before any branch clears it"


def test_gate_census_records_the_live_per_deploy_command():
    census = (ROOT / "scripts" / "gate_census.py").read_text(encoding="utf-8")
    m = re.search(r'"ci::ci-cd\.yml::visual-qa::\d+": Proof\(.*?command="([^"]+)"', census, re.S)
    assert m, "the per-deploy visual-qa census entry vanished from scripts/gate_census.py"
    (live,) = _ai_invocations("ci-cd.yml")
    assert m.group(1) == live, f"gate census says {m.group(1)!r} but ci-cd.yml runs {live!r} — update the census with the workflow (#3251)"


def test_c1_changed_cadence_not_the_budget_band():
    from ai import budget_guard  # lambdas/ on sys.path via conftest

    assert set(budget_guard.CI_GATE_FEATURES) == {"reader_truth_qa", "visual_ai_qa", "charter_judge_gate"}  # #5072 joined, same band
    for gate in budget_guard.CI_GATE_FEATURES:
        assert (
            budget_guard._FEATURE_CUTOFF[gate] == budget_guard._HARD_STOP_TIER
        ), f"{gate}: left the operator-truth placement — #3251 moved the prose judge's CADENCE, never its band (ADR-125)"
