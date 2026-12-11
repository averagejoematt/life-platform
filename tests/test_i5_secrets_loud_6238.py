"""#6238 (craft review principal-6): the I5 required-secrets assert fails LOUDLY on a permissions error.

Before, any exception other than ResourceNotFound was swallowed, so an AccessDenied read as
"every secret present". These run the real test function against a stub client (no AWS).
"""

import pytest

from tests import test_integration_aws as t


class _Client:
    def __init__(self, exc=None, deleted=()):
        self._exc, self._deleted = exc, deleted

    def describe_secret(self, SecretId):
        if self._exc:
            raise self._exc
        return {"DeletedDate": 1} if SecretId in self._deleted else {}


class _Boto:
    def __init__(self, client):
        self._c = client

    def client(self, *_a, **_k):
        return self._c


def _run(monkeypatch, client):
    monkeypatch.setattr(t, "_get_boto3", lambda: _Boto(client))
    t.test_i5_required_secrets_exist()


def test_access_denied_fails_instead_of_passing(monkeypatch):
    with pytest.raises(Exception, match="AccessDeniedException"):
        _run(monkeypatch, _Client(exc=Exception("AccessDeniedException: not authorized")))


def test_missing_required_secret_still_reds(monkeypatch):
    # every describe says not-found: required secrets missing -> assertion
    with pytest.raises(AssertionError, match="I5 FAIL"):
        _run(monkeypatch, _Client(exc=Exception("ResourceNotFoundException")))


def test_all_present_passes_when_the_deleted_secret_is_gone(monkeypatch):
    class C(_Client):
        def describe_secret(self, SecretId):
            if SecretId in t.DELETED_SECRETS:
                raise Exception("ResourceNotFoundException")
            return {}

    _run(monkeypatch, C())
