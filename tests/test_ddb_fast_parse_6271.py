"""tests/test_ddb_fast_parse_6271.py — a DynamoDB Query page decoded in C gives exactly what botocore's parse gives (#6271).

Traced 2026-12 (issue #6271): the slow Site API routes are CPU-bound and two thirds of their CPU is botocore walking the
service model for every attribute of every row of a Query page. ``common.ddb_fast_parse`` decodes the page's ``Items``
with ``json.loads`` at ``before-parse`` and leaves the rest to botocore; boto3's ``TypeDeserializer`` runs as before.

The fixture is the wire: every case below hands REAL botocore a raw HTTP response body (answered at ``before-send``, so
the request is built and signed, and the response goes through the endpoint's whole parse path — never a Stubber,
which skips the parse this module replaces). Each case runs the same bytes through a client WITHOUT the handler and one
WITH it, and the deserialised result must be identical: values, Python types and key order.

What it pins:
  * PARITY for every AttributeValue type the table can hold on the fast path (S, N, BOOL, NULL, M, L, SS, NS, nested);
  * the CALL SHAPE: one wire round trip per page, every Query page decoded here (``STATS["fast"]``), the
    ``LastEvaluatedKey`` of a page still deserialised and followed, ``Count``/``ScannedCount`` kept;
  * FALLBACK, values unchanged: a binary value (``B``/``BS``, the one member botocore transforms), a non-JSON body, an
    error response (botocore's modeled error, the same ``ClientError`` code), and a ``GetItem`` (not registered);
  * the Site API's one table client carries the handler (``web.site_api_common``) — the symbol to verify after deploy.

Synthetic rows only.
"""

from __future__ import annotations

import base64
import json
import os
import sys
from decimal import Decimal

import boto3
import pytest
from botocore.awsrequest import AWSResponse
from botocore.exceptions import ClientError

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _k, _v in {"TABLE_NAME": "life-platform", "S3_BUCKET": "matthew-life-platform", "AWS_REGION": "us-west-2"}.items():
    os.environ.setdefault(_k, _v)
if os.path.join(ROOT, "lambdas") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "lambdas"))

from boto3.dynamodb.conditions import Key  # noqa: E402
from common import ddb_fast_parse as F  # noqa: E402

PK = "COACH#alpha_coach"


class _Raw:
    def __init__(self, body: bytes):
        self._body = body

    def stream(self, **_kw):
        yield self._body


def _row(i: int) -> dict:
    """One synthetic coach row in DynamoDB wire form: every non-binary AttributeValue type, nested."""
    return {
        "pk": {"S": PK},
        "sk": {"S": f"PREDICTION#pred_202612{i:02d}_synthetic"},
        "claim_natural": {"S": f"Synthetic walking counts will climb past line {i} — with a “quoted” word and é."},
        "confidence": {"N": "0.73"},
        "big": {"N": "12345678901234567890.5"},
        "tombstone": {"BOOL": False},
        "outcome": {"NULL": True},
        "tags": {"SS": ["beta", "alpha"]},
        "scores": {"NS": ["1", "2.5"]},
        "evaluation": {"M": {"verdict": {"S": "gradeable"}, "checks": {"L": [{"N": "1"}, {"S": "x"}, {"M": {"deep": {"BOOL": True}}}]}}},
        "history": {"L": [{"M": {"day": {"S": "2026-12-01"}, "v": {"N": "-3"}}}, {"NULL": True}]},
        "empty_map": {"M": {}},
        "empty_list": {"L": []},
    }


def _body(items: list, last: dict | None = None) -> bytes:
    doc: dict = {"Count": len(items), "Items": items, "ScannedCount": len(items)}
    if last is not None:
        doc["LastEvaluatedKey"] = last
    return json.dumps(doc).encode("utf-8")


def _table(pages: list, *, fast: bool, status: int = 200):
    """A boto3 Table whose every request is answered from ``pages`` (raw bodies, in order) at ``before-send``."""
    resource = boto3.resource(
        "dynamodb", region_name="us-west-2", aws_access_key_id="testing", aws_secret_access_key="testing", aws_session_token="testing"
    )
    client = resource.meta.client
    sent: list = []

    def answer(request, **_kw):
        sent.append(json.loads(request.body))
        body = pages[min(len(sent), len(pages)) - 1]
        return AWSResponse(request.url, status, {"Content-Type": "application/x-amz-json-1.0"}, _Raw(body))

    client.meta.events.register("before-send.dynamodb", answer)
    if fast:
        assert F.register(client) is True
    return resource.Table("life-platform"), sent


def _query_all(table) -> tuple:
    kw: dict = {"KeyConditionExpression": Key("pk").eq(PK) & Key("sk").begins_with("PREDICTION#")}
    rows, meta = [], []
    while True:
        resp = table.query(**kw)
        rows += resp["Items"]
        meta.append((resp.get("Count"), resp.get("ScannedCount"), resp.get("LastEvaluatedKey")))
        if not resp.get("LastEvaluatedKey"):
            return rows, meta
        kw["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def _shape(value):
    """Value AND Python type AND key order, recursively — what 'identical' means here."""
    if isinstance(value, dict):
        return ("dict", [(k, _shape(v)) for k, v in value.items()])
    if isinstance(value, (list, tuple)):
        return (type(value).__name__, [_shape(v) for v in value])
    if isinstance(value, (set, frozenset)):
        return (type(value).__name__, sorted((_shape(v) for v in value), key=repr))
    return (type(value).__name__, value)


@pytest.fixture(autouse=True)
def _stats():
    saved = dict(F.STATS)
    F.STATS.update(fast=0, fallback=0)
    yield
    F.STATS.update(saved)


def test_every_non_binary_type_deserialises_identically_and_the_page_is_decoded_here():
    pages = [_body([_row(1), _row(2)])]
    plain, _ = _table(pages, fast=False)
    fast, _ = _table(pages, fast=True)
    want, want_meta = _query_all(plain)
    assert F.STATS == {"fast": 0, "fallback": 0}  # the plain client never calls the handler
    got, got_meta = _query_all(fast)
    assert _shape(got) == _shape(want)
    assert got_meta == want_meta == [(2, 2, None)]
    assert F.STATS == {"fast": 1, "fallback": 0}
    # the Python values a caller sees are boto3's own: Decimal, set, bool, None — never wire strings
    r = got[0]
    assert r["confidence"] == Decimal("0.73") and isinstance(r["confidence"], Decimal)
    assert r["big"] == Decimal("12345678901234567890.5")
    assert r["tags"] == {"alpha", "beta"} and r["scores"] == {Decimal("1"), Decimal("2.5")}
    assert r["tombstone"] is False and r["outcome"] is None
    assert r["evaluation"]["checks"][2] == {"deep": True}


def test_pages_are_followed_one_round_trip_each_with_the_key_deserialised():
    last = {"pk": {"S": PK}, "sk": {"S": "PREDICTION#pred_20261202_synthetic"}}
    pages = [_body([_row(1), _row(2)], last=last), _body([_row(3)])]
    plain, plain_sent = _table(pages, fast=False)
    fast, fast_sent = _table(pages, fast=True)
    want, want_meta = _query_all(plain)
    got, got_meta = _query_all(fast)
    assert _shape(got) == _shape(want) and len(got) == 3
    assert got_meta == want_meta
    assert got_meta[0][2] == {"pk": PK, "sk": "PREDICTION#pred_20261202_synthetic"}  # deserialised, as boto3 serves it
    assert len(fast_sent) == len(plain_sent) == 2  # one wire round trip per page, the second carrying the start key
    assert fast_sent[1]["ExclusiveStartKey"] == plain_sent[1]["ExclusiveStartKey"] == last
    assert F.STATS == {"fast": 2, "fallback": 0}


def test_a_binary_value_falls_back_to_botocore_and_still_reads_as_bytes():
    row = {**_row(1), "blob": {"B": base64.b64encode(b"\x00\x01synthetic").decode()}, "blobs": {"BS": [base64.b64encode(b"z").decode()]}}
    pages = [_body([row])]
    plain, _ = _table(pages, fast=False)
    fast, _ = _table(pages, fast=True)
    want, _ = _query_all(plain)
    got, _ = _query_all(fast)
    assert _shape(got) == _shape(want)
    assert got[0]["blob"].value == b"\x00\x01synthetic"  # decoded by botocore, never the base64 text
    assert F.STATS == {"fast": 0, "fallback": 1}


def test_a_string_that_only_looks_like_a_binary_marker_is_still_parity():
    row = {**_row(1), "B": {"S": "a map key named B forces the safe path"}}
    plain, _ = _table([_body([row])], fast=False)
    fast, _ = _table([_body([row])], fast=True)
    assert _shape(_query_all(fast)[0]) == _shape(_query_all(plain)[0])
    assert F.STATS["fallback"] == 1


def test_an_error_response_is_botocores_own_modeled_error():
    err = json.dumps({"__type": "com.amazonaws.dynamodb.v20120810#ValidationException", "message": "synthetic"}).encode()
    for fast in (False, True):
        table, _ = _table([err], fast=fast, status=400)
        with pytest.raises(ClientError) as exc:
            table.query(KeyConditionExpression=Key("pk").eq(PK))
        assert exc.value.response["Error"]["Code"] == "ValidationException"
    assert F.STATS == {"fast": 0, "fallback": 0}  # a non-200 never reaches the decode


def test_the_handler_leaves_anything_it_does_not_know_untouched():
    for body in (b"\xa1\x63not-json-cbor", b'{"Items": "not a list"}', b'{"Count": 0}', b"{not json"):
        resp = {"status_code": 200, "body": body, "headers": {}}
        custom: dict = {}
        F.handle_before_parse(response_dict=resp, customized_response_dict=custom)
        assert resp["body"] == body and custom == {}
    F.handle_before_parse(response_dict=None, customized_response_dict={})  # never raises
    assert F.STATS["fast"] == 0


def test_get_item_is_not_registered_and_parses_as_before():
    item = json.dumps({"Item": _row(1)}).encode()
    for fast in (False, True):
        table, _ = _table([item], fast=fast)
        got = table.get_item(Key={"pk": PK, "sk": "PREDICTION#pred_20261201_synthetic"})["Item"]
        assert got["confidence"] == Decimal("0.73")
    assert F.STATS == {"fast": 0, "fallback": 0}


def test_register_is_idempotent_one_handler_per_client():
    plain, _ = _table([_body([_row(1)])], fast=True)
    assert F.register(plain.meta.client) is True  # a second registration under the same unique id is a no-op
    assert F.register(boto3.resource("dynamodb", region_name="us-west-2")) is True  # a resource registers on its client
    _query_all(plain)
    assert F.STATS == {"fast": 1, "fallback": 0}  # decoded once, not twice


def test_a_target_without_an_event_system_is_refused_quietly():
    class _Double:  # what several suites hand site_api_common in place of boto3.resource(...)
        pass

    assert F.register(_Double()) is False
    assert F.register(None) is False


def test_engaged_reads_the_installed_botocore_version(monkeypatch):
    import botocore

    monkeypatch.setattr(botocore, "__version__", "1.35.99")
    assert F.engaged() is False
    monkeypatch.setattr(botocore, "__version__", "1.36.0")
    assert F.engaged() is True


def test_the_site_api_table_client_carries_the_handler():
    """The deployed symbol: ``web.site_api_common.dynamodb``'s client decodes a Query page here."""
    from web import site_api_common as SC

    client = SC.dynamodb.meta.client
    body = _body([_row(1)])

    def answer(request, **_kw):
        return AWSResponse(request.url, 200, {}, _Raw(body))

    client.meta.events.register("before-send.dynamodb.Query", answer, unique_id="test-6271-fast-parse")
    try:
        got = SC.dynamodb.Table("life-platform").query(KeyConditionExpression=Key("pk").eq(PK))["Items"]
    finally:
        client.meta.events.unregister("before-send.dynamodb.Query", unique_id="test-6271-fast-parse")
    assert got[0]["confidence"] == Decimal("0.73")
    assert F.STATS == {"fast": 1, "fallback": 0}
