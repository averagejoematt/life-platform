"""#6352 — backup recoverability: the monthly table export, the version-covering delete Deny, and the two alarms.

Each test pins a pair that must agree across two files, on the shape the consumer actually reads:

  * the Deny statement: both delete actions, the SAME two principals and no new exception;
  * the recovery key: its own key, retained, rotated, a static policy, no destroy for the admin principals;
  * the export: one prefix shared by the code, the role grant and the lifecycle rule, never a public one,
    never a replicated one, and a call DynamoDB's ImportTable can read back;
  * the previous-export check and the PITR check: both fail closed;
  * the alarms: each reads a signal something really emits, and each says what to do.

No AWS is reached: every client is a fake on the real call shape.
"""

# premerge-gate: 6352: an os.walk sweep of lambdas/, mcp/, deploy/, scripts/ and setup/ for a delete call that names an object version, plus the bucket-policy / lifecycle / replication JSON pins. Pure repo shape: a PR that adds a version delete, or loosens the Deny, must red before merge.

from __future__ import annotations

import ast
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(ROOT, "lambdas"),):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from operational import recovery_posture as rp  # noqa: E402

BUCKET_ARN = "arn:aws:s3:::matthew-life-platform"
TABLE_ARN = "arn:aws:dynamodb:us-west-2:111122223333:table/example"
KEY_ARN = "arn:aws:kms:us-west-2:111122223333:key/00000000-0000-0000-0000-000000000000"


def _read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def _json(rel: str) -> dict:
    return json.loads(_read(rel))


# ── B. the delete Deny ────────────────────────────────────────────────────────


def test_delete_deny_covers_versions_for_the_same_principals_and_nothing_else_changed():
    stmts = [s for s in _json("deploy/bucket_policy.json")["Statement"] if s.get("Sid") == "ProtectDataFromDeployScripts"]
    assert len(stmts) == 1, "exactly one delete-protection statement"
    st = stmts[0]
    assert st["Effect"] == "Deny"
    assert sorted(st["Action"]) == ["s3:DeleteObject", "s3:DeleteObjectVersion"]
    for prefix in ("raw", "config", "backups/ddb-export"):  # the export is kept under the same protection
        assert f"{BUCKET_ARN}/{prefix}/*" in st["Resource"]
    assert len(st["Resource"]) == 15, "14 prefixes before #6352, plus the export prefix; a change here is a decision"
    # The routine/exceptional split is this condition and nothing else: two admin principals, no carve-out.
    assert st["Principal"] == "*"
    assert st["Condition"] == {
        "ArnLike": {
            "aws:PrincipalArn": [
                "arn:aws:iam::205930651321:user/matthew-admin",
                "arn:aws:iam::205930651321:role/aws-reserved/sso.amazonaws.com/*/AWSReservedSSO_AdministratorAccess_*",
            ]
        }
    }
    assert "NotPrincipal" not in st and "NotAction" not in st and "NotResource" not in st


def test_no_code_path_deletes_an_object_version():
    """The Deny binds two human principals, but the claim in the PR is wider: nothing in the repo deletes a version
    at all, so no workflow was relying on the gap. A `VersionId` passed to a delete call is the only way to do it."""
    offenders = []
    for top in ("lambdas", "mcp", "deploy", "scripts", "setup"):
        for dirpath, dirnames, filenames in os.walk(os.path.join(ROOT, top)):
            dirnames[:] = [d for d in dirnames if d not in ("archive", "__pycache__", "node_modules")]
            for name in filenames:
                path = os.path.join(dirpath, name)
                rel = os.path.relpath(path, ROOT)
                if name.endswith(".py"):
                    try:
                        tree = ast.parse(_read(rel))
                    except SyntaxError:
                        continue
                    for node in ast.walk(tree):
                        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                            continue
                        if node.func.attr not in ("delete_object", "delete_objects"):
                            continue
                        if "VersionId" in ast.dump(node):
                            offenders.append(f"{rel}:{node.lineno}")
                elif name.endswith(".sh"):
                    for lineno, line in enumerate(_read(rel).splitlines(), 1):
                        if "delete-object" in line and "--version-id" in line and not line.lstrip().startswith("#"):
                            offenders.append(f"{rel}:{lineno}")
    assert not offenders, f"version deletes found (each needs an owner decision against the #6352 Deny): {offenders}"


# ── A. the export: one prefix, three files ────────────────────────────────────


def test_export_prefix_agrees_across_code_role_and_lifecycle_and_is_neither_public_nor_replicated():
    prefix = rp.EXPORT_PREFIX + "/"
    assert prefix == "backups/ddb-export/"

    rules = {r["ID"]: r for r in _json("deploy/s3_lifecycle.json")["Rules"] if r["Filter"].get("Prefix") == prefix}
    assert set(rules) == {"ddb-export-expire-400d", "ddb-export-clean-delete-markers"}
    expire = rules["ddb-export-expire-400d"]
    assert expire["Status"] == "Enabled" and expire["Expiration"] == {"Days": 400}  # 12 monthly copies + margin
    assert expire["NoncurrentVersionExpiration"] == {"NoncurrentDays": 7}  # versioned bucket: the bytes go too
    assert expire["AbortIncompleteMultipartUpload"] == {"DaysAfterInitiation": 7}
    assert rules["ddb-export-clean-delete-markers"]["Expiration"] == {"ExpiredObjectDeleteMarker": True}

    role_src = _read("cdk/stacks/role_policies_operational.py")
    assert f'_s3("{prefix}*")' in role_src, "the export role's S3 write grant must name exactly the export prefix"
    assert f'"s3:prefix": ["{prefix}*"]' in role_src, "and it may list only that prefix"
    assert (
        '"s3:PutObjectAcl"' not in role_src
    ), "s3:PutObjectAcl is forbidden by the IAM gate and inert on a BucketOwnerEnforced bucket; adding it back is an owner decision"

    for st in _json("deploy/bucket_policy.json")["Statement"]:
        if st.get("Effect") == "Allow" and st.get("Principal") == "*":
            resources = [st["Resource"]] if isinstance(st["Resource"], str) else st["Resource"]
            assert not any("/backups/" in r or r.endswith("/*") and r == f"{BUCKET_ARN}/*" for r in resources), st["Sid"]

    for rule in _json("deploy/s3_replication.json")["Rules"]:
        assert not prefix.startswith(rule["Filter"]["Prefix"]), "the export is deliberately not replicated (see DISASTER_RECOVERY.md)"


NEW_ARN = f"{TABLE_ARN}/export/01700000000002-new"
ROOT_PREFIX = "backups/ddb-export/AWSDynamoDB/"


class _FakeDdb:
    def __init__(self, pitr="ENABLED", raise_on_describe=False):
        self.pitr = pitr
        self.raise_on_describe = raise_on_describe
        self.export_calls: list[dict] = []

    def export_table_to_point_in_time(self, **kwargs):
        self.export_calls.append(kwargs)
        return {"ExportDescription": {"ExportArn": NEW_ARN, "ExportStatus": "IN_PROGRESS"}}

    def describe_continuous_backups(self, TableName):  # noqa: N803 — boto3 kwarg casing
        if self.raise_on_describe:
            raise RuntimeError("AccessDeniedException")
        return {"ContinuousBackupsDescription": {"PointInTimeRecoveryDescription": {"PointInTimeRecoveryStatus": self.pitr}}}


class _FakeS3:
    """list_objects_v2 over a set of keys, on boto3's response shape (CommonPrefixes / Contents / KeyCount)."""

    def __init__(self, keys=()):
        self.keys = sorted(keys)

    def list_objects_v2(self, Bucket, Prefix, Delimiter=None, MaxKeys=None):  # noqa: N803
        assert Prefix.startswith(ROOT_PREFIX), "the role may list only under the export prefix"
        hits = [k for k in self.keys if k.startswith(Prefix)]
        if Delimiter:
            return {"CommonPrefixes": [{"Prefix": p} for p in sorted({Prefix + k[len(Prefix) :].split("/", 1)[0] + "/" for k in hits})]}
        return {"Contents": [{"Key": k} for k in hits], "KeyCount": len(hits)}


NOW = datetime(2026, 1, 20, 12, 0, tzinfo=timezone.utc)  # a fixed instant: nothing here reads the clock


def _id(when: datetime, tag: str) -> str:
    return f"0{int(when.timestamp() * 1000)}-{tag}"


def _start(ddb, s3=None, month="2026-01", now=NOW, force=False):
    return rp.start_table_snapshot(
        ddb, s3 or _FakeS3(), table_arn=TABLE_ARN, bucket="example-bucket", kms_key_arn=KEY_ARN, month=month, now=now, force=force
    )


def test_export_call_is_full_kms_encrypted_importable_and_idempotent_per_month():
    ddb = _FakeDdb()
    out = _start(ddb)
    assert ddb.export_calls == [
        {
            "TableArn": TABLE_ARN,
            "S3Bucket": "example-bucket",
            "S3Prefix": "backups/ddb-export",
            "S3SseAlgorithm": "KMS",
            "S3SseKmsKeyId": KEY_ARN,
            "ExportFormat": "DYNAMODB_JSON",  # what ImportTable reads back
            "ClientToken": "life-platform-table-snapshot-2026-01",
        }
    ], "no ExportType/IncrementalExportSpecification: a FULL export, one token per month"
    assert out["export_arn"] == NEW_ARN and out["previous_export"] is None and out["skipped"] is False


def test_an_incomplete_previous_export_raises_after_the_new_one_is_started():
    done = f"{ROOT_PREFIX}01700000000000-old/"
    bad = f"{ROOT_PREFIX}01700000000001-bad/"
    mine = f"{ROOT_PREFIX}01700000000002-new/_started"

    # The NEWEST earlier export has data files but no completion manifest.
    ddb = _FakeDdb()
    s3 = _FakeS3([done + "manifest-summary.json", done + "data/a.json.gz", bad + "data/a.json.gz", mine])
    with pytest.raises(RuntimeError, match="TABLE-SNAPSHOT-PREVIOUS-INCOMPLETE: export 01700000000001-bad"):
        _start(ddb, s3)
    assert len(ddb.export_calls) == 1, "this month's export is started before the complaint about last month's"

    # An older failure followed by a completed export is quiet, and this run's own folder is never judged.
    recovered = _FakeS3([f"{ROOT_PREFIX}01600000000000-bad/data/a.json.gz", done + "manifest-summary.json", mine])
    assert _start(_FakeDdb(), recovered)["previous_export"] == {"export_id": "01700000000000-old", "completed": True}


def test_one_export_a_month_however_the_runs_are_spaced():
    """DynamoDB's ClientToken lasts 8 hours; the month rule is ours, read from the bucket."""
    done = lambda i: [f"{ROOT_PREFIX}{i}/manifest-summary.json", f"{ROOT_PREFIX}{i}/data/a.json.gz"]  # noqa: E731
    running = lambda i: [f"{ROOT_PREFIX}{i}/_started"]  # noqa: E731

    # A completed export from 12 days ago, same Pacific month: the scheduled or a second manual run starts nothing.
    jan8 = _id(datetime(2026, 1, 8, 11, 0, tzinfo=timezone.utc), "jan")
    ddb = _FakeDdb()
    out = _start(ddb, _FakeS3(done(jan8)))
    assert out == {"skipped": True, "reason": "already exported for 2026-01", "export_id": jan8, "month": "2026-01"}
    assert ddb.export_calls == []

    # An export started an hour ago and still running also counts (two invocations minutes apart).
    hour_ago = _id(NOW - timedelta(hours=1), "run")
    ddb = _FakeDdb()
    assert _start(ddb, _FakeS3(running(hour_ago)))["skipped"] is True and ddb.export_calls == []

    # A hand-run export on 30 November does NOT block December's scheduled run two days later...
    nov30 = _id(datetime(2025, 11, 30, 20, 0, tzinfo=timezone.utc), "nov")
    dec1 = datetime(2025, 12, 1, 11, 0, tzinfo=timezone.utc)  # 03:00 Pacific
    ddb = _FakeDdb()
    assert _start(ddb, _FakeS3(done(nov30)), month="2025-12", now=dec1)["skipped"] is False and len(ddb.export_calls) == 1
    # ...and the month is the PACIFIC month: 2026-02-01 05:00Z is still 31 January in Seattle.
    late_jan = _id(datetime(2026, 2, 1, 5, 0, tzinfo=timezone.utc), "pt")
    ddb = _FakeDdb()
    assert _start(ddb, _FakeS3(done(late_jan)), month="2026-02", now=datetime(2026, 2, 1, 11, 0, tzinfo=timezone.utc))["skipped"] is False

    # A FAILED export from earlier in the month (no manifest, older than the grace) does not block the re-run;
    # the re-run starts, then complains about the failure.
    failed = _id(NOW - timedelta(days=3), "bad")
    ddb = _FakeDdb()
    with pytest.raises(RuntimeError, match="TABLE-SNAPSHOT-PREVIOUS-INCOMPLETE"):
        _start(ddb, _FakeS3([f"{ROOT_PREFIX}{failed}/data/a.json.gz"]))
    assert len(ddb.export_calls) == 1

    # `force` is the deliberate override, and an id in an unexpected shape never blocks an export.
    ddb = _FakeDdb()
    assert _start(ddb, _FakeS3(done(jan8)), force=True)["skipped"] is False and len(ddb.export_calls) == 1
    ddb = _FakeDdb()
    assert _start(ddb, _FakeS3(done("not-an-export-id")))["skipped"] is False


def test_concurrent_invocations_collapse_into_one_export():
    """The bucket check has a window: two invocations seconds apart both see no export. DynamoDB's idempotency
    closes it only if the token is the same and nothing else in the request varies."""

    def call(now):
        ddb = _FakeDdb()
        _start(ddb, _FakeS3(), now=now)
        return ddb.export_calls[0]

    first, second = call(NOW), call(NOW + timedelta(seconds=7))
    assert first == second, "two calls in one month must be byte-identical requests, or the token is not idempotent"
    assert first["ClientToken"] == rp.client_token("2026-01") == "life-platform-table-snapshot-2026-01"
    assert "ExportTime" not in first, "a caller-supplied ExportTime would differ between the two calls"

    # A forced run is a deliberate SECOND export: a token of its own, or it would be handed the failed one back.
    ddb = _FakeDdb()
    _start(ddb, _FakeS3(), force=True)
    forced = ddb.export_calls[0]["ClientToken"]
    assert forced == "life-platform-table-snapshot-2026-01-force-20260120T120000Z" and forced != first["ClientToken"]

    # If DynamoDB judges the second request different, it says ExportConflictException: already requested, not an error.
    class _Conflict(Exception):
        response = {"Error": {"Code": "ExportConflictException"}}

    class _Denied(Exception):
        response = {"Error": {"Code": "AccessDeniedException"}}

    class _Raising(_FakeDdb):
        def __init__(self, exc):
            super().__init__()
            self.exc = exc

        def export_table_to_point_in_time(self, **kwargs):
            raise self.exc

    out = _start(_Raising(_Conflict()))
    assert out["skipped"] is True and "already requested" in out["reason"]
    with pytest.raises(_Denied):  # every other failure stays loud
        _start(_Raising(_Denied()))


def test_pitr_check_fails_closed():
    assert rp.pitr_enabled(_FakeDdb(), "t")[0] is True
    assert rp.pitr_enabled(_FakeDdb(pitr="DISABLED"), "t")[0] is False
    ok, detail = rp.pitr_enabled(_FakeDdb(raise_on_describe=True), "t")
    assert ok is False and "unreadable" in detail, "a status that cannot be read is reported, never assumed healthy"


# ── wiring: the schedule, the handler branch, the canary ──────────────────────


def test_schedule_row_handler_branch_and_canary_wiring():
    row = _json("config/schedules.json")["schedules"]["life-platform-data-export#MonthlyTableSnapshot"]
    assert row["function"] == "life-platform-data-export"
    assert row["expression"] == "cron(0 3 1 * ? *)", "once a month — the lifecycle's 400 days is sized for twelve"

    stack = _read("cdk/stacks/operational_stack.py")
    assert f'schedule_input={{"export_type": "{rp.EXPORT_EVENT_TYPE}"}}' in stack
    assert '"TABLE_ARN": rp.TABLE_ARN, "EXPORT_KMS_KEY_ARN": recovery_export_key.key_arn' in stack
    assert 'EXPORT_KMS_KEY_ARN": rp.KMS_KEY_ARN' not in stack, "the export must not be encrypted under the table's key"

    handler = _read("lambdas/operational/data_export_lambda.py")
    assert "if export_type == recovery_posture.EXPORT_EVENT_TYPE:" in handler
    branch = handler.index("if export_type == recovery_posture.EXPORT_EVENT_TYPE:")
    assert branch < handler.index("sources_to_export = ALL_SOURCES"), "the snapshot branch returns before the JSON dump"

    canary = _read("lambdas/operational/canary_lambda.py")
    assert 'emit("CanaryPitrFail", 1)' in canary
    assert 'record("pitr' not in canary, "PITR status joins no canary lane: it must never gate or roll back a deploy"
    assert '"dynamodb:DescribeContinuousBackups"' in _read("cdk/stacks/role_policies_operational.py")
    assert '"CanaryPitrFail"' in stack and '"life-platform-canary-pitr-disabled"' in stack


# ── the recovery key: independent of the table key, static policy, no destroy for the admin principals ──


def test_recovery_key_is_retained_rotated_and_guarded_like_the_bucket():
    src = _read("cdk/stacks/recovery_export_key.py")
    tree = ast.parse(src)
    key_calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func) == "kms.Key"]
    assert len(key_calls) == 1, "exactly one key"
    kw = {k.arg: ast.unparse(k.value) for k in key_calls[0].keywords}
    assert kw["enable_key_rotation"] == "True" and kw["removal_policy"] == "RemovalPolicy.RETAIN"
    assert kw["alias"] == "RECOVERY_EXPORT_KEY_ALIAS" and 'RECOVERY_EXPORT_KEY_ALIAS = "alias/life-platform-recovery-export"' in src

    statements = [n for n in ast.walk(key_calls[0]) if isinstance(n, ast.Call) and ast.unparse(n.func) == "iam.PolicyStatement"]
    by_sid = {
        ast.literal_eval(k.value): {x.arg: ast.unparse(x.value) for x in st.keywords}
        for st in statements
        for k in st.keywords
        if k.arg == "sid"
    }
    assert set(by_sid) == {"KeyAdminAccess", "ProtectRecoveryKeyFromDeployScripts"}, "a static policy: no role is named in it"
    assert by_sid["KeyAdminAccess"]["principals"] == "[iam.AccountRootPrincipal()]" and by_sid["KeyAdminAccess"]["actions"] == "['kms:*']"
    deny = by_sid["ProtectRecoveryKeyFromDeployScripts"]
    assert deny["effect"] == "iam.Effect.DENY"
    # Two actions and no more: kms:PutKeyPolicy must stay available, or the Deny could never be lifted.
    assert sorted(ast.literal_eval(deny["actions"])) == ["kms:DisableKey", "kms:ScheduleKeyDeletion"]
    assert "ADMIN_PRINCIPAL_ARN_PATTERNS" in deny["conditions"] and "ArnLike" in deny["conditions"]

    # ...for the SAME two principals the bucket's delete Deny names.
    bucket = [x for x in _json("deploy/bucket_policy.json")["Statement"] if x.get("Sid") == "ProtectDataFromDeployScripts"][0]
    for arn in bucket["Condition"]["ArnLike"]["aws:PrincipalArn"]:
        assert arn.replace("205930651321", "{ACCT}") in src, f"{arn} is not in ADMIN_PRINCIPAL_ARN_PATTERNS"

    # The export role may encrypt (S3's multipart pair) and nothing else; it holds no read on the export prefix.
    assert 'EXPORT_ROLE_KEY_ACTIONS = ("kms:GenerateDataKey", "kms:Decrypt")' in src
    role_src = _read("cdk/stacks/role_policies_operational.py")
    export_fn = role_src[role_src.index("def operational_data_export") : role_src.index("def operational_delete_user_data")]
    assert (
        "s3:GetObject" not in export_fn and "needs_s3_read" not in export_fn
    ), "a role that can read exports must not hold Decrypt on their key"


# ── C. the alarms read real signals and say what to do ────────────────────────


def _alarm_calls(rel: str) -> dict[str, ast.Call]:
    """alarm_name -> the call that creates it (an `Alarm(...)` or the canary helper)."""
    out = {}
    for node in ast.walk(ast.parse(_read(rel))):
        if not isinstance(node, ast.Call):
            continue
        for kw in node.keywords:
            if kw.arg == "alarm_name" and isinstance(kw.value, ast.Constant):
                out[kw.value.value] = node
        if getattr(node.func, "id", "") == "_canary_alarm" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
            out[node.args[1].value] = node
    return out


def test_the_two_alarms_each_carry_a_response_action_and_read_a_real_signal():
    recovery = _alarm_calls("cdk/stacks/monitoring_recovery_alarms.py")
    canary = _alarm_calls("cdk/stacks/operational_stack.py")
    assert set(recovery) == {"daily-brief-not-sent-24h"}, "no other new alarm (#6352)"
    alarms = {**recovery, "life-platform-canary-pitr-disabled": canary["life-platform-canary-pitr-disabled"]}

    for name, call in alarms.items():
        desc_kw = [kw for kw in call.keywords if kw.arg in ("alarm_description", "description")]
        assert desc_kw, f"{name}: no description"
        text = ast.literal_eval(desc_kw[0].value)
        assert text.startswith("#6352:") and len(text) <= 1024, f"{name}: CloudWatch caps AlarmDescription at 1024 chars"
        assert "aws " in text, f"{name}: the description must carry the command to run, not only the symptom"

    # No replication-failed alarm: the rule publishes no replication metrics, so such an alarm would read nothing.
    assert "Metrics" not in _json("deploy/s3_replication.json")["Rules"][0]["Destination"]

    # brief: the filter's two terms are the two lines the handler logs right after an accepted send
    src = _read("cdk/stacks/monitoring_recovery_alarms.py")
    assert 'BRIEF_SENT_LOG_TERMS = ("Sent: ", "Recovery brief sent: ", "MORNING-BRIEF-RUN outcome=suppressed")' in src
    # #6394: the third term is the run marker of an intentional no-send, read from the module that logs it
    assert 'RUN_SUPPRESSED = RUN_MARKER + " outcome=suppressed"' in _read("lambdas/emails/brief_trial.py")
    assert 'RUN_MARKER = "MORNING-BRIEF-RUN"' in _read("lambdas/emails/brief_trial.py")
    brief = _read("lambdas/emails/daily_brief_lambda.py")
    assert 'logger.info("Sent: " + subject)' in brief
    assert 'logger.info(f"Recovery brief sent: {_sb_subject}")' in brief
    # ...and a dry run's line must not satisfy either term (filter patterns are case-sensitive)
    dry = "[DRY_RUN] would have sent: subject (10 bytes)"
    assert not any(term in dry for term in ("Sent: ", "Recovery brief sent: "))
    # ...nor a dry run of a quiet day, nor a failed run's marker
    for line in ("[DRY_RUN] would have sent nothing: suppressed (no_meaningful_change)", "MORNING-BRIEF-RUN outcome=failed reason=render"):
        assert not any(term in line for term in ("Sent: ", "Recovery brief sent: ", "MORNING-BRIEF-RUN outcome=suppressed"))
    assert "TreatMissingData.BREACHING" in src, "a day with no send line is the failure, so missing data must breach"


def test_the_recovery_key_skips_kms_lockout_check_because_the_deploy_role_cannot_change_key_policies():
    """#6352 (2026-11-30): the first deploy failed with KMS's lock-out safety check, because the
    CloudFormation execution role's boundary denies kms:PutKeyPolicy. The key must skip that check, and the
    reason must still hold: the boundary still denies PutKeyPolicy, and the key policy's admin statement is
    still the account root (so the admin identities, not CloudFormation, can change the policy)."""
    src = _read("cdk/stacks/recovery_export_key.py")
    assert "BYPASS_POLICY_LOCKOUT_SAFETY_CHECK = True" in src
    assert "key.node.default_child.bypass_policy_lockout_safety_check = BYPASS_POLICY_LOCKOUT_SAFETY_CHECK" in src
    boundary = _json("infra/iam/cdk-cfn-exec-boundary.boundary.json")
    denied = set()
    for st in boundary["Statement"]:
        if st["Effect"] == "Deny" and "Action" in st:
            acts = st["Action"]
            denied.update(acts if isinstance(acts, list) else [acts])
    assert "kms:PutKeyPolicy" in denied, "if the boundary ever allows PutKeyPolicy, drop the bypass"


def test_export_role_is_narrowed_to_the_snapshot_only_6352():
    """Owner condition 3 (2026-12-10): no table read, no exports/* write, Decrypt-only on the table key."""
    role_src = _read("cdk/stacks/role_policies_operational.py")
    fn = role_src[role_src.index("def operational_data_export") : role_src.index("def operational_delete_user_data")]
    tree = ast.parse(fn)
    stmts = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and ast.unparse(n.func) == "iam.PolicyStatement":
            kw = {k.arg: ast.unparse(k.value) for k in n.keywords}
            stmts[ast.literal_eval(kw["sid"])] = kw
    assert set(stmts) == {"StartTableSnapshot", "KMS", "ListTableSnapshots", "WriteTableSnapshot"}
    assert stmts["KMS"]["actions"] == "['kms:Decrypt']"
    for banned in ("dynamodb:GetItem", "dynamodb:Query", "dynamodb:Scan", "exports/*", "GenerateDataKey", "PutObjectAcl"):
        assert banned not in fn.split('"""')[2], f"{banned} must not be granted to the export role"
    assert _read("lambdas/operational/data_export_lambda.py").index('statusCode": 410') > 0
