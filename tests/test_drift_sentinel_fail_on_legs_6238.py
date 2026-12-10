"""tests/test_drift_sentinel_fail_on_legs_6238.py - every sentinel leg is either in --fail-on or a named exclusion (#6238 F2).

Owner ruling 2026-12-10: the sentinel's warning legs join `--fail-on` so a red is a red. The legs
that were red on the 2026-12-09 drift record cannot join (they would red every run); they are
listed here with the reason. A NEW leg must be added to one side or the other, so it cannot sit
report-only by omission. Reads the workflow argv and the sweep source; nothing reaches AWS.
"""

from __future__ import annotations

import os
import re

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

EXCLUDED = {
    "cfn_drift": "6-stack IAM drift residue until the F4 attended cleanup",
    "oidc_iam": "same IAM residue (F4) plus the F3 AccessDenied crash",
    "s3_lifecycle": "forensic-journal-privacy rule differs live vs declared; owner-attended fix",
    "doc_literals": "red every run on the 2026-12-09 record",
    "github_config": "'unavailable' without the optional GH_POSTURE_TOKEN",
    "producer_census": "flaps with quiet producers (between-chronicle, elena-state-updater)",
}


def _fail_on():
    text = open(os.path.join(_ROOT, ".github", "workflows", "drift-sentinel.yml"), encoding="utf-8").read()
    m = re.search(r"drift_sentinel\.py --fail-on (\S+)", text)
    assert m, "no --fail-on in the workflow"
    return set(m.group(1).split(","))


def _sweep_checks():
    src = open(os.path.join(_ROOT, "deploy", "drift_sentinel.py"), encoding="utf-8").read()
    body = src[src.index("def run_sweep") :]
    body = body[: body.index("return {")]
    # check_postflight() spreads three sub-legs into the record (POSTFLIGHT_SUBCHECKS).
    sub = set(re.findall(r'"(\w+)"', re.search(r"POSTFLIGHT_SUBCHECKS\s*=\s*\(([^)]*)\)", src).group(1)))
    return sub | set(re.findall(r'^\s+"([a-z_]+)": check_', body, re.M)) | set(re.findall(r'^\s+"([a-z_]+)": \w+\(', body, re.M))


def test_every_leg_is_failing_or_named_exclusion():
    fail_on, legs = _fail_on(), _sweep_checks()
    assert {"codeql_alerts", "raw_replication", "cfn_drift"} <= legs, f"leg parse looks wrong: {legs}"
    unplaced = sorted(legs - fail_on - set(EXCLUDED))
    assert not unplaced, f"legs neither in --fail-on nor excluded with a reason: {unplaced}"
    assert not (fail_on & set(EXCLUDED)), "a leg is both failing and excluded"
    assert not (fail_on - legs), f"--fail-on names a leg the sweep does not produce: {sorted(fail_on - legs)}"
