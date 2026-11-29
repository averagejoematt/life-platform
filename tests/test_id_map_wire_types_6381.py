"""tests/test_id_map_wire_types_6381.py — the id-map transaction sends DynamoDB-typed values exactly once.

Live 2026-11-29: `routine_repo.upsert_id_map` (#6381) pre-serialized the Item and the condition value with TypeSerializer and
sent them through `_ddb.meta.client` — the RESOURCE's client, which serializes plain values itself — so the wire carried
{"M": {"S": {"S": "…"}}} and DynamoDB refused the whole transaction ("Incorrect operand type for operator or function … M"),
on the approved #6371 backfill and on every commit's id-map write since the deploy. The fake table in the #6381 suite did not
type-check, so it passed. This test reads the REAL boto3 client's request body just before signing (no network call).
Control: the pre-serialized form produces the nested map.
"""

from __future__ import annotations

import json
import os
import pathlib
import sys

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "FAKE")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "FAKE")
REPO = pathlib.Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "lambdas")):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest  # noqa: E402
from training import routine_repo  # noqa: E402


class _Sent(Exception):
    pass


def _wire(monkeypatch) -> dict:
    seen: dict = {}
    client = routine_repo._ddb.meta.client

    def grab(request, **kw):
        seen["body"] = json.loads(request.body)
        raise _Sent()

    client.meta.events.register("before-sign.dynamodb.TransactWriteItems", grab)
    monkeypatch.setattr(routine_repo, "lookup_routine_id", lambda hevy_id: None)
    try:
        with pytest.raises(_Sent):
            routine_repo.upsert_id_map("r-new", "hevy-1", "2026-11-29T19:41:44+00:00")
    finally:
        client.meta.events.unregister("before-sign.dynamodb.TransactWriteItems", grab)
    return seen["body"]


def test_the_id_map_transaction_carries_single_typed_values(monkeypatch):
    puts = [t["Put"] for t in _wire(monkeypatch)["TransactItems"]]
    hevy = next(p for p in puts if p["Item"]["sk"] == {"S": "HEVY#hevy-1"})
    assert hevy["Item"]["routine_id"] == {"S": "r-new"}
    assert hevy["Item"]["committed_at"] == {"S": "2026-11-29T19:41:44+00:00"}
    assert hevy["ExpressionAttributeValues"] == {":c": {"S": "2026-11-29T19:41:44+00:00"}}
    assert all("M" not in v for p in puts for v in p["Item"].values())  # no value double-wrapped as a map


def test_control_a_pre_serialized_value_is_double_wrapped_by_the_resource_client():
    from boto3.dynamodb.types import TypeSerializer

    client = routine_repo._ddb.meta.client
    seen: dict = {}

    def grab(request, **kw):
        seen["body"] = json.loads(request.body)
        raise _Sent()

    client.meta.events.register("before-sign.dynamodb.TransactWriteItems", grab)
    try:
        with pytest.raises(_Sent):
            client.transact_write_items(TransactItems=[{"Put": {"TableName": "t", "Item": {"pk": TypeSerializer().serialize("x")}}}])
    finally:
        client.meta.events.unregister("before-sign.dynamodb.TransactWriteItems", grab)
    assert seen["body"]["TransactItems"][0]["Put"]["Item"]["pk"] == {"M": {"S": {"S": "x"}}}
