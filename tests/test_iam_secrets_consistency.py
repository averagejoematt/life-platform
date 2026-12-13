#!/usr/bin/env python3
"""
tests/test_iam_secrets_consistency.py — IAM/Secrets Manager consistency linter.

R8-8: Prevents IAM policy drift by cross-referencing secret ARN patterns
in role_policies.py against a known-secrets list.

Born from Architecture Review #8 Finding-1: COST-B created `ingestion-keys`
references in IAM that weren't in the documented 9-secret list. This class
of bug caused 3 production incidents (Mar 8, Mar 12, Feb 28).

Rules:
  S1  Every secret ARN in role_policies.py must reference a known secret
  S2  No secret references to deleted/deprecated secrets
  S3  Every known secret must be referenced by at least one IAM policy

Run:  python3 -m pytest tests/test_iam_secrets_consistency.py -v

v1.0.0 — 2026-03-13 (Architecture Review #8)
"""

import os
import re
import sys

import pytest

# #416 / ADR-117: deploy-critical lane (IAM/Secrets Manager consistency linter).
pytestmark = pytest.mark.deploy_critical

# ── Add cdk/ and cdk/stacks/ to path ─────────────────────────────────────────
# cdk/ is needed so `from stacks.constants import ...` resolves as a package.
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CDK_DIR = os.path.join(ROOT, "cdk")
CDK_STACKS = os.path.join(CDK_DIR, "stacks")
sys.path.insert(0, os.path.abspath(CDK_DIR))
sys.path.insert(0, os.path.abspath(CDK_STACKS))

# ── Stub aws_cdk so role_policies.py imports without CDK installed ────────────
import types


class _PolicyStatement:
    def __init__(self, sid="", actions=None, resources=None, **kwargs):
        self.sid = sid
        self.actions = list(actions or [])
        self.resources = list(resources or [])


_iam_stub = types.ModuleType("aws_cdk.aws_iam")
_iam_stub.PolicyStatement = _PolicyStatement
_cdk_stub = types.ModuleType("aws_cdk")
_cdk_stub.aws_iam = _iam_stub
sys.modules.setdefault("aws_cdk", _cdk_stub)
sys.modules["aws_cdk.aws_iam"] = _iam_stub

import importlib
import inspect
import pathlib

import role_policies as rp

# ══════════════════════════════════════════════════════════════════════════════
# Known secrets — the single source of truth for what exists in AWS.
# Update this list when adding or removing Secrets Manager secrets.
# Must match ARCHITECTURE.md "Secrets Manager" section.
# ══════════════════════════════════════════════════════════════════════════════

KNOWN_SECRETS = [
    "life-platform/whoop",
    "life-platform/withings",
    "life-platform/strava",
    "life-platform/garmin",
    "life-platform/eightsleep",
    "life-platform/eightsleep-client",  # PR 3 (2026-05-03): client credential alongside user creds
    "life-platform/ai-keys",  # #6351: RETIRED — no reader, no grant (tests/test_no_legacy_anthropic_key_path_6351.py). Still exists in AWS; moves to DELETED_SECRETS when the owner deletes it.
    "life-platform/habitify",
    "life-platform/ingestion-keys",  # COST-B bundle: Notion + Habitify + Todoist + Dropbox + HAE webhook keys
    "life-platform/mcp-api-key",  # MCP server auth (90-day auto-rotation via key-rotator Lambda)
    "life-platform/site-api-ai-key",  # R17-04: isolated Anthropic key for site-api. #6351: RETIRED — no reader, no grant; moves to DELETED_SECRETS when the owner deletes it.
    "life-platform/notion",  # Notion API key (also in ingestion-keys bundle)
    "life-platform/dropbox",  # Dropbox API key (also in ingestion-keys bundle)
    "life-platform/todoist",  # Todoist API token — read by MCP write tools (mcp/tools_todoist.py:22). Created 2026-02-21. TD-23 added to mcp_server() IAM.
    "life-platform/hevy",  # ADR-060 / SPEC_HEVY §2.4: api_key (+ vestigial webhook_secret) for hevy-backfill. Created 2026-05-25; hevy-webhook FunctionURL retired 2026-07-06 (#756).
    "life-platform/hevy-write",  # ADR-066 (2026-05-31): write-capable Hevy key for hevy-routine-cron + MCP manage_hevy_routine. Separate from read per Yael bundling rule.
    "life-platform/github-dispatch-token",  # ADR-064 (2026-05-29): fine-grained PAT for remediation-dispatcher Lambda → GitHub repository_dispatch. Rotates ~2026-08-27. #4022 (2026-09-23): also read by qa-smoke's closure_probe_qa leg (env-gated, same PAT, comment+close only).
    "life-platform/subscriber-token-secret",  # #106 (2026-05-30): HMAC signing key for subscriber tokens, dedicated (was sha256(anthropic-api-key)).
    "life-platform/google-tts",  # 2026-06-14: Google Cloud Chirp 3: HD API key for the podcasts (chronicle-podcast + coach-panel-podcast). Created as a prerequisite.
    "life-platform/pexels",  # 2026-06-29: Pexels API key for editorial cover imagery (wednesday-chronicle + coach-panel-podcast). Created with the editorial-image feature.
    "life-platform/ritual-token-secret",  # #769 (ADR-124): dedicated HMAC signing key for the evening-ritual one-tap links (mint: evening-nudge, verify: site-api). Must be created in Secrets Manager before deploy.
    # #3760: the private progress viewer. Its OWN key — never the subscriber/ritual one, because a key that signs two
    # credential families lets either one forge the other. Mint: telegram-coach-worker (the one-time link). Verify:
    # progress-viewer (the link and the session cookie). Must be created in Secrets Manager before the deploy (the
    # viewer answers 503 until it exists — never 200).
    #
    # DELIBERATELY NOT YET IN docs/ARCHITECTURE.md's Secrets Manager table: that table is the LIVE inventory, stamped
    # with a live-verified count and date, and `scripts/check_doc_facts.py` reds when the rows outnumber the stamp. A
    # secret that has not been created yet is not live, so it joins the table on the `--refresh-secrets` run AFTER the
    # one-time `aws secretsmanager create-secret` (named in #3760's PR). KNOWN_SECRETS here is the DECLARED set and is
    # what the IAM lockstep reads, so the grant is checked from the moment it ships.
    "life-platform/progress-photos-signing",
    "life-platform/site-api-origin-secret",  # #815 R22-SEC-03: the x-amj-origin CloudFront gate value. Resolved at CDK deploy time into serve/web env; #1589 added a runtime read by the AI-quality canary so its direct-invoke probes can present the header.
    "life-platform/ip-hash-salt",  # #3620 (security ROW4): the salt for every reader ip_hash in site_api_social_engage.py. Read at runtime by site-api through secret_cache; the doors answer 503 until it exists (fail-closed, never an unsalted fallback).
    "life-platform/youtube",  # #1669 (epic #1668): inbound-social YouTube channel id (key `channel_id`). Keyless RSS needs no token — this secret carries only the owner-supplied channel id. Must be created in Secrets Manager before the source goes live (GetSecretValue-only IAM).
    "life-platform/bluesky",  # #1676 (epic #1668): inbound-social Bluesky handle (key `handle`). Keyless public AppView pull needs no token — this secret carries only the owner-supplied handle. Must be created in Secrets Manager before the source goes live (GetSecretValue-only IAM).
    "life-platform/mastodon",  # #1676 (epic #1668): inbound-social Mastodon instance + handle (keys `instance`/`handle`). Keyless public REST pull needs no token — this secret carries only the owner-supplied instance/handle. Must be created in Secrets Manager before the source goes live (GetSecretValue-only IAM).
    "life-platform/digest",  # #1623 (2026-07-26): private milestone-digest recipient list + reply-to — real people's contact details, operator-provisioned, NEVER in git (DATA_GOVERNANCE). Digest runs disarmed (logged no-op) until Matthew creates it.
    "life-platform/continuity-contacts",  # #1400 (2026-08-10): continuity contacts for the Permanence Contract's dead-man's switch — real people's contact details, owner-provisioned, NEVER in git (DATA_GOVERNANCE). The switch runs disarmed (falls back to the operator address and reports contacts_configured=false) until it exists.
    "life-platform",  # Wildcard prefix — pipeline_health_check reads all secrets to verify they exist
    "life-platform/telegram",  # #2364: Telegram coach chat (tokens + allow-list + webhook_secret)
    # #5513 (c): the HAE webhook's own bearer token, split out of the ingestion-keys bundle (key
    # `health_auto_export_api_key`). Owner-provisioned 2026-11-16 by copying the bundle value; since the
    # follow-up it is the webhook's ONLY secret (no bundle fallback, no bundle grant).
    "life-platform/hae-webhook",
]

# Secrets that have been permanently deleted — must not appear in IAM policies.
DELETED_SECRETS = [
    "life-platform/api-keys",  # Permanently deleted 2026-03-14
    "life-platform/webhook-key",  # PR 3 (2026-05-03): deleted 2026-03-14 per HANDOVER_v3.7.84. cdk/stacks/role_policies.py:326 still has a stale comment referencing it; removed in PR 3.
    "life-platform/google-calendar",  # Permanently deleted 2026-03-15 (ADR-030)
    "life-platform/anthropic-api-key",  # Phase 1.4 (2026-05-16): orphan in AWS — soft-deleted with 7d recovery window. Permanent deletion 2026-05-23.
    "life-platform/macrofactor",  # 2026-05-25: created earlier today for MF Tier 1 (unofficial Firebase API), blocked by App Check, torn down same day. ADR-061 documents the attempt + removal.
]

# Secrets that are referenced in IAM but are known to be transitional.
# Add entries here during migrations; remove once IAM is updated.
# Format: {"secret_name": "reason it's allowed temporarily"}
TRANSITIONAL_ALLOWLIST = {
    # Example: "life-platform/ingestion-keys": "COST-B migration in progress — TB7-X",
}


# ── Helpers ───────────────────────────────────────────────────────────────────


def _policy_modules():
    """Every `role_policies*` module under cdk/stacks, not just the big one.

    #1400 split `operational_permanence()` into `role_policies_permanence.py`
    because `role_policies.py` sits at its recorded size ceiling. Scanning only
    the original module would have silently dropped that role's secret ARN out
    of S1/S2 — a gate that stops covering the thing it was written for. Derived
    by glob so the next sibling is covered on the day it lands.
    """
    mods = [rp]
    stacks_dir = pathlib.Path(ROOT) / "cdk" / "stacks"
    for path in sorted(stacks_dir.glob("role_policies_*.py")):
        mods.append(importlib.import_module(path.stem))
    return mods


def _all_policy_functions():
    found = {}
    for mod in _policy_modules():
        for name, obj in inspect.getmembers(mod, inspect.isfunction):
            if name.startswith("_") or obj.__module__ != mod.__name__:
                continue
            found[name] = obj
    return found


def _policy_variants(fn):
    """Every statement set a policy function can return: the defaults, plus each keyword-only
    boolean flipped. #5513 (g): `mcp_server(serves_requests=False)` is the warmer's role and the
    ONLY one holding life-platform/habitify — calling with defaults alone would drop it from S1/S2."""
    yield fn()
    for name, param in inspect.signature(fn).parameters.items():
        if param.kind is inspect.Parameter.KEYWORD_ONLY and isinstance(param.default, bool):
            yield fn(**{name: not param.default})


def _extract_secret_names_from_policies():
    """Extract all secret names referenced in IAM policy ARN patterns."""
    secret_refs = {}  # secret_name → [function_names]
    pattern = re.compile(r"arn:aws:secretsmanager:[^:]+:[^:]+:secret:([^\*\"]+)")

    for fn_name, fn in _all_policy_functions().items():
        stmts = [s for variant in _policy_variants(fn) for s in variant]
        for stmt in stmts:
            secrets_actions = {
                "secretsmanager:getsecretvalue",
                "secretsmanager:putsecretvalue",
                "secretsmanager:updatesecret",
                "secretsmanager:describesecret",
            }
            if not ({a.lower() for a in stmt.actions} & secrets_actions):
                continue
            for resource in stmt.resources:
                match = pattern.search(resource)
                if match:
                    secret_name = match.group(1).rstrip("*").rstrip("/")
                    # #6350: `name-??????` is the exact-secret form (`_secret_arn(name, exact=True)`) —
                    # six `?` for the random ARN suffix. The name is what precedes it.
                    if secret_name.endswith("-??????"):
                        secret_name = secret_name[: -len("-??????")]
                    if secret_name not in secret_refs:
                        secret_refs[secret_name] = []
                    if fn_name not in secret_refs[secret_name]:
                        secret_refs[secret_name].append(fn_name)

    return secret_refs


ALL_FUNCTIONS = _all_policy_functions()
SECRET_REFS = _extract_secret_names_from_policies()


# ══════════════════════════════════════════════════════════════════════════════
# Tests
# ══════════════════════════════════════════════════════════════════════════════


def test_s1_all_iam_secrets_are_known():
    """S1: Every secret referenced in IAM policies must be in the known-secrets list
    or the transitional allowlist."""
    unknown = []
    for secret_name, fn_names in SECRET_REFS.items():
        if secret_name not in KNOWN_SECRETS and secret_name not in TRANSITIONAL_ALLOWLIST:
            unknown.append(f"  '{secret_name}' (referenced by: {', '.join(fn_names)})")

    assert not unknown, (
        f"S1 FAIL: {len(unknown)} secret(s) referenced in IAM but not in KNOWN_SECRETS:\n" + "\n".join(unknown) + "\n\nEither:\n"
        "  (a) Add the secret to KNOWN_SECRETS if it exists in AWS\n"
        "  (b) Add to TRANSITIONAL_ALLOWLIST with a reason if migration is in progress\n"
        "  (c) Fix the IAM policy in role_policies.py to reference the correct secret\n"
        "\nThis is the exact class of bug that caused the Mar 8 / Mar 12 incidents."
    )


def test_s2_no_deleted_secrets_in_iam():
    """S2: No IAM policy may reference a permanently deleted secret."""
    violations = []
    for secret_name, fn_names in SECRET_REFS.items():
        if secret_name in DELETED_SECRETS:
            violations.append(f"  '{secret_name}' (referenced by: {', '.join(fn_names)})")

    assert not violations, (
        f"S2 FAIL: {len(violations)} DELETED secret(s) still referenced in IAM:\n"
        + "\n".join(violations)
        + "\n\nThese secrets no longer exist in AWS. Update role_policies.py to use "
        "the current secret name."
    )


def test_s3_all_known_secrets_referenced():
    """S3: Every known secret should be referenced by at least one IAM policy.
    Unreferenced secrets may indicate a stale KNOWN_SECRETS list or missing IAM."""
    # Some secrets are only accessed by the MCP server or operational Lambdas
    # that may use different access patterns. Only warn, don't fail.
    unreferenced = []
    for secret in KNOWN_SECRETS:
        if secret not in SECRET_REFS:
            unreferenced.append(secret)

    if unreferenced:
        # Soft check — some secrets are accessed via env var overrides or
        # non-standard patterns. Print warning but don't fail.
        import warnings

        warnings.warn(
            f"S3 INFO: {len(unreferenced)} known secret(s) not directly referenced "
            f"in any role_policies.py function: {unreferenced}. "
            f"This may be normal (a retired secret awaiting deletion, e.g. the two legacy Anthropic keys, #6351)."
        )


def test_s4_known_secrets_count_matches_architecture():
    """S4: The count of known secrets should match what ARCHITECTURE.md documents.
    Update KNOWN_SECRETS when adding or removing secrets."""
    # As of v3.7.84: 11 active secrets (R17-04 added life-platform/site-api-ai-key)
    # 2026-05-02 (TD-23): added life-platform/todoist (existed in AWS since 2026-02-21,
    # never registered in IAM until tonight — caused the AccessDeniedException that
    # prompted the patch).
    # 2026-05-03 (PR 3 / TD-13): full reconciliation against AWS. Added eightsleep-client
    # and anthropic-api-key; removed webhook-key (deleted 2026-03-14, was stale entry).
    # 2026-05-16 (Phase 1.4): soft-deleted orphan anthropic-api-key; removed from KNOWN_SECRETS.
    # 2026-05-25 (SPEC_HEVY): added life-platform/hevy + life-platform/macrofactor.
    # 2026-05-25 (later): removed life-platform/macrofactor — MF Tier 1 blocked by Firebase App Check, code path torn down. See ADR-061.
    # 2026-05-29 (ADR-064): added life-platform/github-dispatch-token for the remediation dispatcher.
    # 2026-05-30 (#106): added life-platform/subscriber-token-secret for dedicated subscriber-token HMAC.
    # 2026-05-31 (ADR-066): added life-platform/hevy-write for the Hevy routine write-loop (separate from read).
    # 2026-06-14: added life-platform/google-tts (Chirp 3: HD voices for the podcasts).
    # 2026-06-29: added life-platform/pexels (editorial cover imagery) — registered in
    #   KNOWN_SECRETS here as part of the audit CI-unmasking (it was in IAM, not the registry).
    # 2026-07-07 (#769, ADR-124): added life-platform/ritual-token-secret — dedicated HMAC
    #   key for the evening-ritual one-tap links (mint: evening-nudge, verify: site-api).
    # 2026-07-20 (#1589): added life-platform/site-api-origin-secret — pre-existing in AWS
    #   (CDK deploy-time env resolution since #815); first RUNTIME reader is the AI-quality
    #   canary, so it now needs registry membership.
    # Total = 22 actual secrets + 1 wildcard = 23.
    EXPECTED_COUNT = 32  # +1 2026-11-15: life-platform/hae-webhook (#5513 c)  # +1 2026-09-21: life-platform/progress-photos-signing (#3760)  # +1 2026-09-19: life-platform/ip-hash-salt (#3620)  # +1 2026-08-10: life-platform/continuity-contacts (#1400)  # +1 2026-08-09: life-platform/telegram (#2364)  # #1676: +life-platform/bluesky +life-platform/mastodon (inbound social, epic #1668)
    actual = len(KNOWN_SECRETS)
    assert actual == EXPECTED_COUNT, (
        f"S4 FAIL: KNOWN_SECRETS has {actual} entries, expected {EXPECTED_COUNT}. "
        f"If you added or removed a secret, update both KNOWN_SECRETS in this file "
        f"AND the ARCHITECTURE.md Secrets Manager table."
    )


# ══════════════════════════════════════════════════════════════════════════════
# Standalone runner
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import subprocess

    result = subprocess.run(
        ["python3", "-m", "pytest", __file__, "-v", "--tb=short"],
        cwd=ROOT,
    )
    sys.exit(result.returncode)
