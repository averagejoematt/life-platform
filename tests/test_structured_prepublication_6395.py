"""tests/test_structured_prepublication_6395.py — section 9 condition 3, verified before ``PUBLIC_LIVE`` (#6395/#6408).

``scripts/verify_structured_prepublication.py`` builds the public method 2 payload in-process with ``PUBLIC_LIVE`` on
(only on the imported module, only for the call) and checks every served question against its stored row. Held here,
every value synthetic, every date fixed (no clock):

  * the payload goes through the real serialisation: ``site_api_structured.with_method_2`` (what the calibration route
    returns) behind the publication read door, then the static exporter's own reader
    (``publish_snapshot_structured.live_structured``); the switch is back to its committed False afterwards;
  * while the blinded answers are open: three sealed, none released, no violation, and ``--require-release`` exits 3;
  * once the round resolves: every blinded answer is released, reproduces its commitment from the served fields,
    equals the stored answer, and equals the commitment captured while it was sealed;
  * a leaked sealed answer, a tampered released answer, a commitment that moved since the capture, a stored
    question the payload dropped and a served question nothing stored are each a violation (exit 1);
  * the command refuses every AWS operation that is not a read, before a request is built.
"""

from __future__ import annotations

import copy
import json
import os
import sys

import pytest

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(_REPO, "lambdas"), os.path.join(_REPO, "scripts"), os.path.dirname(os.path.abspath(__file__))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import test_structured_cutover_6408 as CUT  # noqa: E402 — the method's synthetic rounds, filed and resolved for real
import test_structured_predictions_6408 as T  # noqa: E402
import verify_structured_prepublication as V  # noqa: E402
from coach import structured_resolver as RES  # noqa: E402
from common import structured_prediction_policy as POL  # noqa: E402
from web import site_api_structured as PUB  # noqa: E402

_food_rule = CUT._food_rule  # the cut-over file's autouse fixture: the food-completeness rule reads no store here


def _door(table):
    from web import narrative_publication as NPG

    return NPG.PublicationTable(table)


def _route(table):
    """What ``GET /api/calibration`` hands the exporter: the method 1 payload with ``with_method_2`` applied, as JSON."""

    def get(_path):
        resp = {"statusCode": 200, "body": json.dumps({"_meta": {}, "platform": {}})}
        return json.loads(PUB.with_method_2(resp, _door(table))["body"])

    return get


def _resolve_all(table):
    after = {m: {**s, **{T._day(CUT.ROUND, i): s[T.SUNDAY] for i in range(1, 15)}} for m, s in T.SERIES.items()}
    read = lambda m, s, e: sorted((d, v) for d, v in after.get(m, {}).items() if s <= d <= e)  # noqa: E731
    RES.resolve_due(table, T._day(CUT.ROUND, 15), read, lambda *_a: True)


def test_while_sealed_nothing_is_released_and_the_switch_returns_to_off(monkeypatch, tmp_path):
    table = CUT._resolved_record(monkeypatch, rounds=1)
    cap = tmp_path / "capture.json"
    assert V.main(["--capture", str(cap)], get=_route(table), table=table) == 0
    assert POL.PUBLIC_LIVE is False, "the switch is on only inside the call"
    block = V.served_block(_route(table), log=lambda _m: None)
    res = V.check(block, V.stored_questions(table))
    assert (res["sealed"], res["released_verified"], res["violations"]) == (3, 0, [])
    assert len(json.loads(cap.read_text())) == 3
    assert V.main(["--require-release"], get=_route(table), table=table) == 3


def test_once_resolved_every_blinded_answer_is_released_unchanged_and_hash_matching(monkeypatch, tmp_path):
    table = CUT._resolved_record(monkeypatch, rounds=1)
    cap = tmp_path / "sealed.json"
    assert V.main(["--capture", str(cap)], get=_route(table), table=table) == 0
    _resolve_all(table)
    res = V.check(V.served_block(_route(table), log=lambda _m: None), V.stored_questions(table), json.loads(cap.read_text()))
    assert res["violations"] == [] and res["sealed"] == 0 and res["released_verified"] == 3
    assert V.main(["--against", str(cap), "--require-release"], get=_route(table), table=table) == 0
    moved = tmp_path / "moved.json"
    moved.write_text(json.dumps({k: "0" * 64 for k in json.loads(cap.read_text())}))
    assert V.main(["--against", str(moved)], get=_route(table), table=table) == 1, "a violation fails the command"


def test_a_leak_a_tamper_a_moved_commitment_and_a_dropped_question_are_each_violations(monkeypatch):
    table = CUT._resolved_record(monkeypatch, rounds=1)
    sealed_block = V.served_block(_route(table), log=lambda _m: None)
    stored_sealed = V.stored_questions(table)

    leak = copy.deepcopy(sealed_block)
    q = next(q for q in leak["record"]["questions"] if q.get("blinded") is True)
    q["answer"] = {"probability": CUT.SENTINEL}
    assert any("sealed but served answer" in v for v in V.check(leak, stored_sealed)["violations"])

    dropped = copy.deepcopy(sealed_block)
    gone = dropped["record"]["questions"].pop(0)
    for rnd in dropped["record"]["rounds"]:
        rnd["questions"] = [x for x in rnd["questions"] if x.get("question_id") != gone["question_id"]]
    assert any("stored but not served" in v for v in V.check(dropped, stored_sealed)["violations"])
    extra = copy.deepcopy(sealed_block)
    extra["record"]["questions"].append({**extra["record"]["questions"][0], "question_id": "invented.q"})
    assert any("served but not stored" in v for v in V.check(extra, stored_sealed)["violations"])

    _resolve_all(table)
    released = V.served_block(_route(table), log=lambda _m: None)
    stored = V.stored_questions(table)
    tamper = copy.deepcopy(released)
    for q in tamper["record"]["questions"]:
        if q.get("blinded") is True:
            q["answer"] = {"probability": 0.99}
    assert any("does not reproduce" in v for v in V.check(tamper, stored)["violations"])

    name = next(iter(V.check(released, stored)["commitments"]))
    moved = V.check(released, stored, {name: "0" * 64})["violations"]
    assert moved == [f"{name}: commitment at release differs from the one served while sealed"]


def test_a_leaking_payload_fails_the_command(monkeypatch):
    table = CUT._resolved_record(monkeypatch, rounds=1)
    honest = _route(table)

    def leaky(path):
        body = honest(path)
        for q in body["method_2"]["record"]["questions"]:
            if q.get("blinded") is True:
                q["answer"] = {"probability": CUT.SENTINEL}
        return body

    assert V.main([], get=leaky, table=table) == 2, "the exporter's own sealing check refuses the payload"


def test_the_command_refuses_every_operation_that_is_not_a_read(monkeypatch):
    import boto3
    import botocore.session
    from botocore.exceptions import ClientError

    monkeypatch.setattr(botocore.session.Session, "create_client", botocore.session.Session.create_client)  # restored after
    monkeypatch.setattr(V, "REFUSED", [])
    V.install_read_only_guard()
    kw = {"region_name": "us-west-2", "endpoint_url": "http://127.0.0.1:9", "aws_access_key_id": "x", "aws_secret_access_key": "y"}
    ddb = boto3.client("dynamodb", **kw)
    with pytest.raises(ClientError, match="read-only verification refused PutItem"):
        ddb.put_item(TableName="t", Item={"pk": {"S": "a"}, "sk": {"S": "b"}})
    with pytest.raises(ClientError, match="refused GetSecretValue"):
        boto3.client("secretsmanager", **kw).get_secret_value(SecretId="s")
    with pytest.raises(ClientError, match="refused InvokeModel"):
        boto3.client("bedrock-runtime", **kw).invoke_model(modelId="m", body=b"{}")
    assert V.REFUSED == ["PutItem", "GetSecretValue", "InvokeModel"]
