"""tests/test_oidc_iam_access_denied_6238.py — an AccessDenied read is `unavailable`, never drift, never green (#6238 F3).

SDLC review 2026-12-10, F3. acc0e0af4 (#4544) added github-actions-readonly-role to
verify_oidc_iam.ROLES without widening the weekly sentinel identity's IAMRoleRead. From then
on iam:GetRole raised AccessDenied (CloudTrail 2026-12-09 19:58Z). verify() caught only
NoSuchEntity, so the comparator died with a traceback, and drift_sentinel.check_oidc_iam
booked the non-zero exit as `drift` with an empty mismatch list
(s3://…/drift-log/2026-12-09.json: oidc_iam {"status": "drift", "mismatches": []}). A real
trust change would have been indistinguishable from that crash.

The IAM client here is a REAL boto3 client with botocore's Stubber, so the AccessDenied is the
ClientError botocore itself raises (Error.Code "AccessDenied", HTTP 403). It is not a
hand-built exception. The responses replay the checked-in documents, so the roles the identity
CAN read compare clean. Only the readonly role and the cfn-exec boundary reads are denied, which
is the sentinel identity's shape. IAM is not changed (the grant is CDK IAM, owner-attended).
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import pytest

boto3 = pytest.importorskip("boto3")
from botocore.stub import Stubber  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "deploy"))

import derive_cfn_exec_boundary as boundary  # noqa: E402
import drift_sentinel as ds  # noqa: E402
import verify_oidc_iam as voi  # noqa: E402

DENIED_ROLE = "github-actions-readonly-role"
_CREATED = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _doc(name):
    return json.loads((REPO / "infra" / "iam" / name).read_text())


def _role(name, trust):
    return {
        "Role": {
            "Path": "/",
            "RoleName": name,
            "RoleId": "AROAEXAMPLEEXAMPLE01",
            "Arn": f"arn:aws:iam::123456789012:role/{name}",
            "CreateDate": _CREATED,
            # IAM returns the document URL-encoded; botocore's own after-call handler decodes it.
            "AssumeRolePolicyDocument": quote(json.dumps(trust)),
        }
    }


def _denied(stub, method, action, resource):
    stub.add_client_error(
        method,
        service_error_code="AccessDenied",
        service_message=f"User: arn:aws:sts::123456789012:assumed-role/sentinel/x is not authorized to perform: {action} on resource: {resource}",
        http_status_code=403,
    )


def sentinel_shaped_iam(deny=(DENIED_ROLE,)):
    """IAM as the sentinel identity sees it: every ROLES entry readable except `deny`, every
    cfn-exec boundary read denied. Calls are stubbed in verify()'s own order."""
    iam = boto3.client("iam", region_name="us-east-1", aws_access_key_id="x", aws_secret_access_key="x")
    stub = Stubber(iam)
    prov = _doc(voi.PROVIDER_FILE)
    stub.add_response(
        "get_open_id_connect_provider",
        {"Url": prov["Url"], "ClientIDList": prov["ClientIDList"], "ThumbprintList": prov["ThumbprintList"]},
    )
    for name, spec in voi.ROLES.items():
        if name in deny:
            _denied(stub, "get_role", "iam:GetRole", f"role {name}")
            continue
        stub.add_response("get_role", _role(name, _doc(spec["trust_file"])))
        stub.add_response(
            "get_role_policy",
            {
                "RoleName": name,
                "PolicyName": spec["inline_policy_name"],
                "PolicyDocument": quote(json.dumps(_doc(spec["permissions_file"]))),
            },
        )
    for name in boundary.CFN_EXEC_ROLE_NAMES:
        _denied(stub, "get_role", "iam:GetRole", f"role {name}")
    stub.activate()
    return iam, stub


def test_an_access_denied_role_read_is_unavailable_not_a_crash():
    iam, stub = sentinel_shaped_iam()
    checks, findings = voi.verify(iam)  # pre-fix: raised botocore ClientError (AccessDenied)
    stub.assert_no_pending_responses()
    drift, unavailable = voi.split_findings(findings)
    assert drift == [], f"an unreadable target is never drift: {drift}"
    assert [f["target"] for f in unavailable if f["status"] == "UNAVAILABLE"] == [DENIED_ROLE]
    assert {f["status"] for f in unavailable} == {"UNAVAILABLE", "BOUNDARY-UNREADABLE"}


def test_a_readable_role_that_drifted_is_still_drift_beside_an_unavailable_one():
    """The point of the fix: the crash used to hide a REAL change on every other role."""
    iam = boto3.client("iam", region_name="us-east-1", aws_access_key_id="x", aws_secret_access_key="x")
    stub = Stubber(iam)
    prov = _doc(voi.PROVIDER_FILE)
    stub.add_response("get_open_id_connect_provider", {"Url": prov["Url"], "ClientIDList": prov["ClientIDList"], "ThumbprintList": []})
    for name, spec in voi.ROLES.items():
        if name == DENIED_ROLE:
            _denied(stub, "get_role", "iam:GetRole", f"role {name}")
            continue
        stub.add_response("get_role", _role(name, _doc(spec["trust_file"])))
        stub.add_response(
            "get_role_policy",
            {
                "RoleName": name,
                "PolicyName": spec["inline_policy_name"],
                "PolicyDocument": quote(json.dumps(_doc(spec["permissions_file"]))),
            },
        )
    for name in boundary.CFN_EXEC_ROLE_NAMES:
        _denied(stub, "get_role", "iam:GetRole", f"role {name}")
    stub.activate()
    _, findings = voi.verify(iam)
    drift, unavailable = voi.split_findings(findings)
    assert [f["target"] for f in drift] == ["oidc-provider:token.actions.githubusercontent.com"]
    assert any(f["target"] == DENIED_ROLE for f in unavailable)


def test_a_non_access_denied_error_still_raises():
    """Only AccessDenied is re-labelled — a throttle or a bug must not become `unavailable`."""
    iam = boto3.client("iam", region_name="us-east-1", aws_access_key_id="x", aws_secret_access_key="x")
    stub = Stubber(iam)
    stub.add_client_error("get_open_id_connect_provider", service_error_code="Throttling", http_status_code=400)
    stub.activate()
    with pytest.raises(Exception) as exc:
        voi.verify(iam)
    assert "Throttling" in str(exc.value)


def _main(monkeypatch, capsys, argv):
    iam, _ = sentinel_shaped_iam()
    monkeypatch.setattr(boto3, "client", lambda *a, **k: iam)
    monkeypatch.setattr(sys, "argv", ["verify_oidc_iam.py", *argv])
    code = voi.main()
    return code, capsys.readouterr().out


def test_json_reports_unavailable_apart_from_drift(monkeypatch, capsys):
    code, out = _main(monkeypatch, capsys, ["--json"])
    payload = json.loads(out)
    assert code == 0
    assert payload["drift"] == []
    assert any(f["target"] == DENIED_ROLE for f in payload["checks"]["unavailable"])


def test_strict_is_never_green_and_says_unavailable_not_drift(monkeypatch, capsys):
    code, out = _main(monkeypatch, capsys, ["--strict"])
    assert code == voi.EXIT_UNAVAILABLE != 0 and code != voi.EXIT_DRIFT
    assert "UNAVAILABLE —" in out and "DRIFT —" not in out


def test_the_sentinel_books_it_as_could_not_observe(monkeypatch):
    """End to end through drift_sentinel.check_oidc_iam with the comparator's REAL --json
    output: never `drift`, never `clean` — `degraded` with reason `unavailable`, which holds
    the sweep at degraded and fails `--fail-on oidc_iam`."""
    import io
    from contextlib import redirect_stdout

    iam, _ = sentinel_shaped_iam()
    monkeypatch.setattr(boto3, "client", lambda *a, **k: iam)
    monkeypatch.setattr(sys, "argv", ["verify_oidc_iam.py", "--json"])
    buf = io.StringIO()
    with redirect_stdout(buf):
        assert voi.main() == 0

    class _Done:
        returncode, stdout, stderr = 0, buf.getvalue(), ""

    monkeypatch.setattr("subprocess.run", lambda *a, **k: _Done())
    res = ds.check_oidc_iam()
    assert res["status"] == "degraded" and res["reason"] == "unavailable", res
    assert any(DENIED_ROLE in t for t in res["unavailable"])
    record = {"checks": {"oidc_iam": res}}
    assert ds.fail_on_findings(record, ["oidc_iam"]), "--fail-on oidc_iam must not pass an unreadable check"


def test_the_sweep_summary_names_it_without_calling_it_drift():
    res = {"status": "degraded", "reason": "unavailable", "detail": "x", "unavailable": ["[UNAVAILABLE] r"]}
    summary = ds._summary("degraded", {"cfn_drift": {"stacks": {}}, "oidc_iam": res})
    assert "unreadable" in summary and "OIDC/IAM identity drift" not in summary
