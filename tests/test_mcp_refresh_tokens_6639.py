"""tests/test_mcp_refresh_tokens_6639.py — rotating OAuth refresh tokens on the remote MCP path (#6639).

The defect: `/token` issued only a 24 h `lps_` session bearer and no refresh token, so every 24 h the client
redid the whole `/authorize` flow, and the mobile sign-in sheet does not keep the 90-day approval cookie — the
owner re-entered the access code almost daily. These tests drive the real Lambda entry point with the Function
URL (payload 2.0) event shape and the form-encoded `/token` bodies a real OAuth client sends (RFC 6749 §4.1.3 /
§6: `application/x-www-form-urlencoded`, `client_id` in the body for a public client).

What they pin: the code exchange and every refresh return a refresh token; a refresh rotates (the presented
token is retired, a new one is minted in the same family); a retired token presented again revokes the whole
family (its refresh tokens AND the access sessions minted from it); a client_id mismatch, an expired family and
an unknown token are `invalid_grant`; the family never outlives 90 days from the original authorization; only an
HMAC of the token is stored and the plaintext never reaches a log line or a metric; no API key fails closed; an
API-key rotation kills every family. Synthetic values only — no real token, key or client id.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import re
import time
import urllib.parse
from types import SimpleNamespace
from unittest.mock import patch

from botocore.exceptions import ClientError

os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

from mcp import (
    core,  # noqa: E402
    handler as h,  # noqa: E402
)

_KEY = "secret"  # noqa: S105 — the same low-entropy fake key the sibling tests/test_mcp_oauth.py patches in
_CLIENT = "lp-0123456789ab"  # the shape /register mints
_REDIRECT = "https://claude.ai/api/mcp/auth_callback"
_HOST = "abcdefexample.lambda-url.us-west-2.on.aws"
_CTX = SimpleNamespace(
    function_name="life-platform-mcp", invoked_function_arn="arn:aws:lambda:us-west-2:000000000000:function:life-platform-mcp"
)


def _conditional_check_failed(op):
    """The exception boto3's Table resource raises for a failed ConditionExpression (wire shape)."""
    return ClientError({"Error": {"Code": "ConditionalCheckFailedException", "Message": "The conditional request failed"}}, op)


class _FakeTable:
    """A DynamoDB Table stand-in that EVALUATES the condition expressions the auth code uses
    (attribute_exists / attribute_not_exists, joined by AND) and applies `SET a = :v, ...` updates,
    so a conditional write that would fail in DynamoDB fails here too."""

    def __init__(self):
        self.store = {}

    @staticmethod
    def _cond_ok(item, cond, names):
        if not cond:
            return True
        for clause in cond.split(" AND "):
            m = re.fullmatch(r"(attribute_exists|attribute_not_exists)\((#?\w+)\)", clause.strip())
            assert m, f"fake table cannot evaluate condition clause {clause!r}"
            attr = names.get(m.group(2), m.group(2))
            present = item is not None and attr in item
            if (m.group(1) == "attribute_exists") != present:
                return False
        return True

    def put_item(self, Item, ConditionExpression=None, ExpressionAttributeNames=None):
        key = (Item["pk"], Item["sk"])
        if not self._cond_ok(self.store.get(key), ConditionExpression, ExpressionAttributeNames or {}):
            raise _conditional_check_failed("PutItem")
        self.store[key] = copy.deepcopy(Item)

    def get_item(self, Key, ConsistentRead=False):
        item = self.store.get((Key["pk"], Key["sk"]))
        return {"Item": copy.deepcopy(item)} if item is not None else {}

    def update_item(
        self,
        Key,
        UpdateExpression,
        ConditionExpression=None,
        ExpressionAttributeNames=None,
        ExpressionAttributeValues=None,
        ReturnValues=None,
    ):
        names = ExpressionAttributeNames or {}
        values = ExpressionAttributeValues or {}
        key = (Key["pk"], Key["sk"])
        item = self.store.get(key)
        if not self._cond_ok(item, ConditionExpression, names):
            raise _conditional_check_failed("UpdateItem")
        assert UpdateExpression.startswith("SET "), UpdateExpression
        item = copy.deepcopy(item) if item is not None else {"pk": Key["pk"], "sk": Key["sk"]}
        for assignment in UpdateExpression[4:].split(","):
            lhs, rhs = (s.strip() for s in assignment.split("="))
            item[names.get(lhs, lhs)] = values[rhs]
        self.store[key] = item
        return {"Attributes": copy.deepcopy(item)} if ReturnValues == "ALL_NEW" else {}


_REAL_TABLE = core.table


def setup_function(_fn):
    core.table = _FakeTable()
    h._BEARER_TOKEN_CACHE.clear()


def teardown_function(_fn):
    core.table = _REAL_TABLE  # #5813: never leak the fake into a later test on this worker
    h._BEARER_TOKEN_CACHE.clear()


# ── the wire: Function URL payload 2.0 events, through the real entry point ─────────────────────────
def _event(method, path, body=None, *, headers=None, b64=True, query=None):
    hdrs = {"host": _HOST, "user-agent": "synthetic-oauth-client/1.0", "x-forwarded-proto": "https"}
    hdrs.update(headers or {})
    event = {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": urllib.parse.urlencode(query or {}),
        "headers": hdrs,
        "requestContext": {
            "accountId": "anonymous",
            "apiId": "abcdefexample",
            "domainName": _HOST,
            "domainPrefix": "abcdefexample",
            "http": {"method": method, "path": path, "protocol": "HTTP/1.1", "sourceIp": "203.0.113.7", "userAgent": "synthetic"},
            "requestId": "00000000-0000-0000-0000-000000000000",
            "routeKey": "$default",
            "stage": "$default",
            "time": "13/Dec/2026:00:00:00 +0000",
            "timeEpoch": 1797120000000,
        },
        "isBase64Encoded": False,
    }
    if query:
        event["queryStringParameters"] = dict(query)
    if body is not None:
        if b64:
            event["body"] = base64.b64encode(body.encode()).decode()
            event["isBase64Encoded"] = True
        else:
            event["body"] = body
    return event


def _call(event):
    return h.lambda_handler(event, _CTX)


def _form_post(path, fields, b64=True):
    body = urllib.parse.urlencode(fields)
    return _call(_event("POST", path, body, headers={"content-type": "application/x-www-form-urlencoded"}, b64=b64))


def _pkce_pair():
    verifier = "v" * 64
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _passcode():
    """The access code the consent form expects, from the handler's own derivation (get_api_key is patched)."""
    return h._get_authorize_passcode()


def _authorize_code():
    """POST /authorize with the passcode (the consent form's own form-encoded submit) → the code in the 302."""
    verifier, challenge = _pkce_pair()
    resp = _form_post(
        "/authorize",
        {"redirect_uri": _REDIRECT, "state": "s1", "code_challenge": challenge, "code_challenge_method": "S256", "passcode": _passcode()},
    )
    assert resp["statusCode"] == 302, resp
    query = urllib.parse.parse_qs(urllib.parse.urlparse(resp["headers"]["Location"]).query)
    return query["code"][0], verifier


def _code_exchange(client_id=_CLIENT, b64=True):
    code, verifier = _authorize_code()
    fields = {"grant_type": "authorization_code", "code": code, "code_verifier": verifier, "redirect_uri": _REDIRECT}
    if client_id is not None:
        fields["client_id"] = client_id
    return _form_post("/token", fields, b64=b64)


def _refresh(refresh_token, client_id=_CLIENT, b64=True):
    fields = {"grant_type": "refresh_token", "refresh_token": refresh_token}
    if client_id is not None:
        fields["client_id"] = client_id
    return _form_post("/token", fields, b64=b64)


def _mcp_ping(access_token):
    """A real MCP request on the protected path, Bearer in the header as the client sends it."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"})
    return _call(
        _event("POST", "/", body, headers={"content-type": "application/json", "authorization": f"Bearer {access_token}"}, b64=False)
    )


def _json(resp):
    return json.loads(resp["body"])


def _assert_invalid_grant(resp):
    assert resp["statusCode"] == 400, resp
    body = _json(resp)
    assert body["error"] == "invalid_grant", body
    assert "access_token" not in body and "refresh_token" not in body


def _rows(prefix):
    return {sk: item for (pk, sk), item in core.table.store.items() if pk == core._OAUTH_PK and sk.startswith(prefix)}


# ── the code exchange hands back a refresh token (both body encodings the Function URL can deliver) ────
def test_code_exchange_returns_a_refresh_token_with_the_access_token():
    with patch("mcp.handler.get_api_key", return_value=_KEY):
        for b64 in (True, False):
            resp = _code_exchange(b64=b64)
            assert resp["statusCode"] == 200, resp
            body = _json(resp)
            assert body["access_token"].startswith(core.SESSION_TOKEN_PREFIX)
            assert body["token_type"] == "Bearer"
            assert body["expires_in"] == core.SESSION_TOKEN_TTL_SECS  # same 24 h access lifetime as before
            assert body["refresh_token"].startswith(core.REFRESH_TOKEN_PREFIX)
            assert body["refresh_token"] != body["access_token"]
            assert resp["headers"]["Cache-Control"] == "no-store"  # RFC 6749 §5.1 — a token response is never cached
            assert _mcp_ping(body["access_token"])["statusCode"] == 200


def test_code_exchange_without_a_client_id_issues_no_refresh_token():
    """A refresh family is bound to the client_id; with none presented there is nothing to bind, so the
    exchange behaves exactly as before #6639 (access token only) rather than minting an unbound refresh token."""
    with patch("mcp.handler.get_api_key", return_value=_KEY):
        resp = _code_exchange(client_id=None)
        assert resp["statusCode"] == 200
        assert "refresh_token" not in _json(resp)
        assert not _rows("REFRESH#") and not _rows("RFAMILY#")
        # A family store failure degrades the same way — an access token, never a 500 and never an unstored token.
        real_put = core.table.put_item

        def failing_put(Item, **kw):
            if Item["sk"].startswith(("RFAMILY#", "REFRESH#")):
                raise RuntimeError("synthetic store failure")
            return real_put(Item, **kw)

        core.table.put_item = failing_put
        resp = _code_exchange()
        core.table.put_item = real_put
        assert resp["statusCode"] == 200 and "refresh_token" not in _json(resp)
        assert _mcp_ping(_json(resp)["access_token"])["statusCode"] == 200


# ── rotation ─────────────────────────────────────────────────────────────────────────────────────────
def test_refresh_returns_a_new_pair_and_retires_the_presented_token():
    with patch("mcp.handler.get_api_key", return_value=_KEY):
        first = _json(_code_exchange())
        resp = _refresh(first["refresh_token"])
        assert resp["statusCode"] == 200, resp
        second = _json(resp)
        assert second["token_type"] == "Bearer" and second["expires_in"] == core.SESSION_TOKEN_TTL_SECS
        assert second["access_token"].startswith(core.SESSION_TOKEN_PREFIX) and second["access_token"] != first["access_token"]
        assert second["refresh_token"].startswith(core.REFRESH_TOKEN_PREFIX) and second["refresh_token"] != first["refresh_token"]
        assert _mcp_ping(second["access_token"])["statusCode"] == 200
        # Same family: the two refresh rows share one family id, and the presented one is retired.
        rows = _rows("REFRESH#")
        assert len(rows) == 2 and len({r["family"] for r in rows.values()}) == 1
        assert sum(1 for r in rows.values() if r.get("retired")) == 1
        # The new token keeps working; it chains.
        third = _refresh(second["refresh_token"])
        assert third["statusCode"] == 200


def test_replaying_a_retired_token_revokes_the_whole_family():
    with patch("mcp.handler.get_api_key", return_value=_KEY):
        first = _json(_code_exchange())
        second = _json(_refresh(first["refresh_token"]))
        assert _mcp_ping(second["access_token"])["statusCode"] == 200
        # A replay of the retired token (a thief, or the legitimate client after a thief rotated first).
        _assert_invalid_grant(_refresh(first["refresh_token"]))
        # The family is dead: the live, never-used refresh token is refused…
        _assert_invalid_grant(_refresh(second["refresh_token"]))
        # …and every access session minted from the family stops authenticating at once.
        assert _mcp_ping(second["access_token"])["statusCode"] == 401
        assert _mcp_ping(first["access_token"])["statusCode"] == 401
        fam = _rows("RFAMILY#")
        assert len(fam) == 1 and next(iter(fam.values())).get("revoked") is True


def test_two_concurrent_refreshes_of_one_token_cannot_both_succeed():
    """Both requests read the row before either retires it; the conditional retire lets exactly one through,
    and the loser is treated as a replay (the family is revoked)."""
    with patch("mcp.handler.get_api_key", return_value=_KEY):
        first = _json(_code_exchange())
        (sk,) = _rows("REFRESH#").keys()
        stale = copy.deepcopy(core.table.store[(core._OAUTH_PK, sk)])  # what the second request read
        winner = _refresh(first["refresh_token"])
        assert winner["statusCode"] == 200
        real_get = core.table.get_item

        def stale_get(Key, ConsistentRead=False):
            if Key["sk"] == sk:
                return {"Item": copy.deepcopy(stale)}
            return real_get(Key, ConsistentRead=ConsistentRead)

        core.table.get_item = stale_get
        _assert_invalid_grant(_refresh(first["refresh_token"]))
        core.table.get_item = real_get
        _assert_invalid_grant(_refresh(_json(winner)["refresh_token"]))  # the race revoked the family


# ── binding and lifetime ─────────────────────────────────────────────────────────────────────────────
def test_a_client_id_mismatch_is_rejected_and_does_not_burn_the_token():
    with patch("mcp.handler.get_api_key", return_value=_KEY):
        first = _json(_code_exchange())
        _assert_invalid_grant(_refresh(first["refresh_token"], client_id="lp-ffffffffffff"))
        _assert_invalid_grant(_refresh(first["refresh_token"], client_id=None))  # an absent client_id is not a match
        _assert_invalid_grant(_refresh(first["refresh_token"], client_id=""))
        assert _refresh(first["refresh_token"])["statusCode"] == 200  # the right client still can


def test_the_family_lives_at_most_90_days_and_rotation_never_extends_it():
    with patch("mcp.handler.get_api_key", return_value=_KEY):
        before = int(time.time())
        first = _json(_code_exchange())
        ((_, fam),) = _rows("RFAMILY#").items()
        assert before + 90 * 86400 - 5 <= int(fam["expires"]) <= int(time.time()) + 90 * 86400
        second = _json(_refresh(first["refresh_token"]))
        _refresh(second["refresh_token"])
        for row in _rows("REFRESH#").values():
            assert int(row["expires"]) == int(fam["expires"]), "a rotation must not extend the family"
            assert int(row["ttl"]) >= int(row["expires"]), "every row carries a DynamoDB ttl"
        assert int(fam["ttl"]) >= int(fam["expires"])


def test_an_expired_family_is_rejected():
    with patch("mcp.handler.get_api_key", return_value=_KEY):
        first = _json(_code_exchange())
        # DynamoDB TTL deletion lags, so expiry is enforced in-process against the stored epoch.
        for row in list(_rows("RFAMILY#").values()) + list(_rows("REFRESH#").values()):
            row["expires"] = 1
        _assert_invalid_grant(_refresh(first["refresh_token"]))


def test_an_unknown_token_is_invalid_grant_and_counts_as_an_auth_failure(capsys):
    with patch("mcp.handler.get_api_key", return_value=_KEY):
        capsys.readouterr()
        _assert_invalid_grant(_refresh("lpr_" + "0" * 64))
        _assert_invalid_grant(_refresh(""))
        # A JSON body can carry any type; a non-string field is a refusal, never a crash.
        odd = json.dumps({"grant_type": "refresh_token", "refresh_token": ["lpr_x"], "client_id": 123})
        _assert_invalid_grant(_call(_event("POST", "/token", odd, headers={"content-type": "application/json"}, b64=False)))
        emitted = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
        assert sum(1 for e in emitted if e.get("EventType") == "AuthFailure") == 3


def test_an_api_key_rotation_invalidates_every_refresh_token():
    """Sessions survive a key rotation today (their rows are not key-bound); refresh tokens must be no more
    permissive. The stored hash is an HMAC under the key, so after a rotation no presented token matches."""
    with patch("mcp.handler.get_api_key", return_value=_KEY):
        first = _json(_code_exchange())
    h._BEARER_TOKEN_CACHE.clear()
    with patch("mcp.handler.get_api_key", return_value=_KEY + "-rotated"):
        _assert_invalid_grant(_refresh(first["refresh_token"]))


# ── discovery ────────────────────────────────────────────────────────────────────────────────────────
def test_metadata_and_registration_advertise_the_refresh_grant():
    meta = _call(_event("GET", "/.well-known/oauth-authorization-server"))
    assert meta["statusCode"] == 200
    assert _json(meta)["grant_types_supported"] == ["authorization_code", "refresh_token"]
    reg = _call(_event("POST", "/register", json.dumps({"client_name": "synthetic", "redirect_uris": [_REDIRECT]}), b64=False))
    assert reg["statusCode"] == 201
    assert _json(reg)["grant_types"] == ["authorization_code", "refresh_token"]


# ── secrecy: the plaintext is never stored, logged or emitted ────────────────────────────────────────
def test_no_plaintext_refresh_token_in_stored_rows_or_logs(caplog, capsys):
    caplog.set_level("DEBUG")
    with patch("mcp.handler.get_api_key", return_value=_KEY):
        first = _json(_code_exchange())
        second = _json(_refresh(first["refresh_token"]))
        _refresh(first["refresh_token"])  # a replay walks the failure and revocation paths too
        _refresh("lpr_" + "1" * 64, client_id="lp-ffffffffffff")
    printed = capsys.readouterr()
    logged = caplog.text + printed.out + printed.err
    stored = json.dumps({f"{pk}|{sk}": v for (pk, sk), v in core.table.store.items()}, default=str)
    for token in (first["refresh_token"], second["refresh_token"]):
        secret_part = token[len(core.REFRESH_TOKEN_PREFIX) :]
        assert secret_part not in stored, "a refresh token's plaintext reached a DynamoDB row"
        assert secret_part not in logged, "a refresh token's plaintext reached a log line or an EMF record"
    # What IS stored is a 64-hex digest per token. That it is KEYED (an HMAC under the API key, not a bare hash a
    # table dump could test guesses against) is pinned red by the key-rotation test: an unkeyed digest survives a
    # rotation. (No test-side hashing here: CodeQL reads a digest of a response field as password hashing.)
    digests = [sk[len("REFRESH#") :] for sk in _rows("REFRESH#")]
    assert len(digests) == 2 and all(re.fullmatch(r"[0-9a-f]{64}", d) for d in digests)


# ── fail closed with no API key, as every other auth path does ───────────────────────────────────────
def test_no_api_key_fails_closed_on_both_grants():
    with patch("mcp.handler.get_api_key", return_value=_KEY):
        first = _json(_code_exchange())
        rows_before = copy.deepcopy(core.table.store)
        code, verifier = _authorize_code()
    h._BEARER_TOKEN_CACHE.clear()
    with patch("mcp.handler.get_api_key", return_value=""):
        # Exactly as the code exchange has always failed closed (#893): 500 server_error, before any lookup.
        resp = _refresh(first["refresh_token"])
        assert resp["statusCode"] == 500 and _json(resp) == {"error": "server_error"}
        resp = _form_post(
            "/token",
            {"grant_type": "authorization_code", "code": code, "code_verifier": verifier, "redirect_uri": _REDIRECT, "client_id": _CLIENT},
        )
        assert resp["statusCode"] == 500 and _json(resp) == {"error": "server_error"}
    # The refused refresh touched nothing: the token is not retired and no new family appeared.
    assert _rows("REFRESH#") == {sk: v for (pk, sk), v in rows_before.items() if pk == core._OAUTH_PK and sk.startswith("REFRESH#")}
    assert len(_rows("RFAMILY#")) == 1
