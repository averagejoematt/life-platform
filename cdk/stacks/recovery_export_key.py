"""cdk/stacks/recovery_export_key.py — the dedicated KMS key for the monthly table export (#6352).

WHY A SECOND KEY (owner decision 2026-11-29). The export exists to outlive the table. Encrypted under the table's
own key it would be lost with that key, the one loss it most needs to survive: "The recovery export should ideally
survive loss of the source table's encryption key while retaining appropriate encryption and access controls."
Standard S3 encryption would survive the key but drop the second lock on reading. A separate customer-managed key
does both. The comparison is in docs/DISASTER_RECOVERY.md.

THE KEY POLICY IS STATIC, ON PURPOSE. Two statements and no role in either:

  * ``KeyAdminAccess`` — the account root with ``kms:*``, the admin statement the table's key carries. It is also
    what lets IAM policies grant use of the key, which is how the export role gets it (below).
  * ``ProtectRecoveryKeyFromDeployScripts`` — Deny ``kms:ScheduleKeyDeletion`` and ``kms:DisableKey`` for the same two
    admin principals, in the same shape, as the bucket's ``ProtectDataFromDeployScripts`` (deploy/bucket_policy.json).
    KMS has no deletion-protection flag; this and RETAIN are the equivalent. It names two actions only, so
    ``kms:PutKeyPolicy`` stays with the account: break-glass is the bucket's — edit the Deny out, act, put it back.

  Naming the export role in the key policy would make the policy depend on a role that CloudFormation can replace,
  and the cfn-exec permissions boundary denies CloudFormation ``kms:PutKeyPolicy`` (deploy/derive_cfn_exec_boundary.py,
  ``DenyKeyDestruction``) — so the policy must never need a second write. Use is granted on the ROLE instead.

WHAT THE EXPORT ROLE GETS. ``kms:GenerateDataKey`` and ``kms:Decrypt`` on this key. DynamoDB writes the export to S3
with the caller's permissions, and S3 requires both for a multipart upload under SSE-KMS ("Amazon S3 must decrypt and
read data from the encrypted file parts before it completes the multipart upload" — S3 user guide, multipart upload
permissions). The role holds no ``s3:GetObject`` on the export prefix, so it cannot read an export back. Decrypting
for a RESTORE is an admin act (docs/DISASTER_RECOVERY.md), granted to no function.

Rent (ADR-103): $1/month for the key; each annual rotation adds $1/month for the retained key material, to a
ceiling of $3/month from the third year. Requests are a handful a month.
"""

from aws_cdk import (
    RemovalPolicy,
    aws_iam as iam,
    aws_kms as kms,
)

from stacks.constants import ACCT

RECOVERY_EXPORT_KEY_ALIAS = "alias/life-platform-recovery-export"

#: The two principals deploy/bucket_policy.json's ProtectDataFromDeployScripts names (pinned equal by
#: tests/test_backup_recoverability_6352.py).
ADMIN_PRINCIPAL_ARN_PATTERNS = (
    f"arn:aws:iam::{ACCT}:user/matthew-admin",
    f"arn:aws:iam::{ACCT}:role/aws-reserved/sso.amazonaws.com/*/AWSReservedSSO_AdministratorAccess_*",
)

#: What the export role may do with the key — the S3 multipart-upload pair, nothing else.
EXPORT_ROLE_KEY_ACTIONS = ("kms:GenerateDataKey", "kms:Decrypt")

#: See add_recovery_export_key: the deploy role's boundary denies kms:PutKeyPolicy, so KMS's lock-out check must be skipped.
BYPASS_POLICY_LOCKOUT_SAFETY_CHECK = True


def add_recovery_export_key(scope) -> kms.Key:
    """Create the key and its alias on `scope` (OperationalStack: us-west-2, the bucket's region, as KMS requires).

    BYPASS_POLICY_LOCKOUT_SAFETY_CHECK (#6352, 2026-11-30): KMS refuses to create a key whose policy would not let
    the CREATING principal change it later. The creator here is the CloudFormation execution role, whose permissions
    boundary (infra/iam/cdk-cfn-exec-boundary.boundary.json, DenyKeyDestruction) deliberately denies
    kms:PutKeyPolicy, so the first deploy failed with "The new key policy will not allow you to update the key
    policy in the future". Skipping that check grants nothing: the key stays administrable by the account root
    statement through IAM (the two admin identities), and stays out of CloudFormation's reach, which is the
    intent. The policy is static by design (see the module docstring); a future policy change is made by an admin,
    not by a stack update.
    """
    key = kms.Key(
        scope,
        "RecoveryExportKey",
        alias=RECOVERY_EXPORT_KEY_ALIAS,
        description="#6352: encrypts the monthly DynamoDB table export in backups/ddb-export/ - independent of the table key",
        enable_key_rotation=True,
        removal_policy=RemovalPolicy.RETAIN,
        policy=iam.PolicyDocument(
            statements=[
                iam.PolicyStatement(
                    sid="KeyAdminAccess",
                    principals=[iam.AccountRootPrincipal()],
                    actions=["kms:*"],
                    resources=["*"],
                ),
                iam.PolicyStatement(
                    sid="ProtectRecoveryKeyFromDeployScripts",
                    effect=iam.Effect.DENY,
                    principals=[iam.AnyPrincipal()],
                    actions=["kms:ScheduleKeyDeletion", "kms:DisableKey"],
                    resources=["*"],
                    conditions={"ArnLike": {"aws:PrincipalArn": list(ADMIN_PRINCIPAL_ARN_PATTERNS)}},
                ),
            ]
        ),
    )
    key.node.default_child.bypass_policy_lockout_safety_check = BYPASS_POLICY_LOCKOUT_SAFETY_CHECK
    return key


def grant_export_use(key: kms.Key, fn) -> None:
    """Let the export function's role encrypt an export under `key` (see the module docstring for why Decrypt)."""
    fn.add_to_role_policy(
        iam.PolicyStatement(
            sid="EncryptTableSnapshot",
            actions=list(EXPORT_ROLE_KEY_ACTIONS),
            resources=[key.key_arn],
        )
    )
