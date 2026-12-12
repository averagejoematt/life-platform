"""tests/test_stage1_cpu_5813.py — plan_next_session's stage 1 is CPU-bound on the MCP Lambda; the second #5813 pass.

Live, 7 days to 2026-12-09: stage-1-only plan calls took 21.5-26.8 s. A read-only profile of the same call on the BUNDLE
layout (laptop, live DynamoDB, every non-read call refused, model off, 2026-12-11) made 308 DynamoDB calls and 14 S3 GETs
in ~10.4 s wall but ~5.0 s of CPU — and the function has 768 MB, under half a vCPU, so on Lambda the CPU is the time.
Three quarters of that CPU was inside DynamoDB calls: botocore's per-attribute parse of every response and the routine
pointers, each read three times (~125 GetItems). The pass, each held here at the wire or on its contract:

  1. ``common.ddb_fast_parse`` decodes ``GetItem``'s ``Item`` and ``BatchGetItem``'s ``Responses`` in C too, and
     ``register_session`` installs every handler on boto3's default session — which ``mcp_server`` does BEFORE the
     package import, so every module's own client carries it (checked in a fresh interpreter).
  2. ``common.call_memo`` (opened by ``plan_call_scope.plan_call``): the routine pointers once per stage 1, read
     together (``routine_repo.current_items``: one BatchGetItem per 100 ids, ``UnprocessedKeys`` asked again, a single
     id still its plain GetItem), the routine-index window once, the clinical partition once, the S3 config objects once.
     The routine kinds close when stage 2 starts and on any routine write.
  3. ``core.query_source``: a window inside one already read this call is a slice of it (never for strava).
  4. ``plan_timing``: one JSON log line per plan call — the post-deploy proof.

After (same profile, same day, identical stage-1 output): 157 DynamoDB calls, 5 S3 GETs, ~2.2 s CPU, ~6.7-7.0 s wall.
The fixture-level ratchet is ``tests/test_stage1_reads_5813.py::MAX_STAGE_1_DDB_CALLS``. Synthetic rows only.

Mutation controls (run on the lane, recorded on the PR): (M1) ``register_session`` skips the GetItem entry -> the
GetItem parity test reds on ``STATS``; (M2) ``mcp_server`` registers after ``from mcp.handler import`` -> the
fresh-interpreter test reds; (M3) ``current_items`` ignores ``UnprocessedKeys`` -> the retry test reds; (M4)
``stage_1_done`` no longer closes the routine kinds -> the stage-2 re-read test reds; (M5) ``_EXACT_WINDOW_ONLY``
emptied -> the strava test reds; (M6) ``_covered_read``'s bounds compared as day strings -> the odd-key test reds.
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

import boto3
import pytest
from botocore.awsrequest import AWSResponse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _k, _v in {"TABLE_NAME": "life-platform", "S3_BUCKET": "test-bucket", "USER_ID": "matthew", "AWS_REGION": "us-west-2"}.items():
    os.environ.setdefault(_k, _v)
if os.path.join(ROOT, "lambdas") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "lambdas"))

from common import call_memo, ddb_fast_parse as F  # noqa: E402
from training import off_script, routine_repo  # noqa: E402

from mcp import core, plan_call_scope  # noqa: E402

_CREDS = {"aws_access_key_id": "testing", "aws_secret_access_key": "testing", "aws_session_token": "testing"}


class _Raw:
    def __init__(self, body: bytes):
        self._body = body

    def stream(self, **_kw):
        yield self._body


def _routine_wire(rid: str, i: int) -> dict:
    """A synthetic routine pointer in DynamoDB wire form — the large nested map the pointer reads carry."""
    return {
        "pk": {"S": f"USER#matthew#ROUTINE#{rid}"},
        "sk": {"S": "VERSION#current"},
        "routine_id": {"S": rid},
        "target_date": {"S": f"2026-12-{(i % 28) + 1:02d}"},
        "hevy_routine_id": {"S": f"hevy-{rid}"},
        "status": {"S": "committed"},
        "version": {"N": "2"},
        "exercises": {
            "L": [
                {
                    "M": {
                        "movement_key": {"S": "tmpl:A1B2C3D4"},
                        "sets": {"L": [{"M": {"weight_kg": {"N": "80.5"}, "reps": {"N": "5"}, "type": {"S": "normal"}}}]},
                    }
                }
            ]
        },
        "tags": {"SS": ["legs", "synthetic"]},
        "flag": {"BOOL": True},
        "none": {"NULL": True},
    }


def _session_with_wire(answer):
    """A fresh boto3 session with the #5813 handlers registered, and a Table whose requests are answered at
    ``before-send`` by ``answer(op, body) -> (status, bytes)`` — the request is built and signed, the response goes
    through botocore's whole parse path."""
    session = boto3.session.Session(region_name="us-west-2", **_CREDS)
    assert F.register_session(session) is True
    resource = session.resource("dynamodb")
    sent: list = []

    def send(request, **_kw):
        op = request.headers["X-Amz-Target"].decode().split(".")[-1]
        body = json.loads(request.body)
        sent.append((op, body))
        status, raw = answer(op, body)
        return AWSResponse(request.url, status, {"Content-Type": "application/x-amz-json-1.0"}, _Raw(raw))

    resource.meta.client.meta.events.register("before-send.dynamodb", send)
    return resource, sent


def _plain_resource(answer):
    session = boto3.session.Session(region_name="us-west-2", **_CREDS)
    resource = session.resource("dynamodb")

    def send(request, **_kw):
        op = request.headers["X-Amz-Target"].decode().split(".")[-1]
        status, raw = answer(op, json.loads(request.body))
        return AWSResponse(request.url, status, {}, _Raw(raw))

    resource.meta.client.meta.events.register("before-send.dynamodb", send)
    return resource


def _shape(value):
    if isinstance(value, dict):
        return ("dict", [(k, _shape(v)) for k, v in value.items()])
    if isinstance(value, (list, tuple)):
        return (type(value).__name__, [_shape(v) for v in value])
    if isinstance(value, (set, frozenset)):
        return (type(value).__name__, sorted((_shape(v) for v in value), key=repr))
    return (type(value).__name__, value)


@pytest.fixture(autouse=True)
def _stats():
    saved, calls = dict(F.STATS), dict(F.CALLS)
    F.STATS.update(fast=0, fallback=0)
    yield
    F.STATS.update(saved)
    F.CALLS.update(calls)


# ── 1. the decoder: GetItem / BatchGetItem parity, at the wire ─────────────────────────────────────────────────────────


def test_get_item_decoded_here_is_identical_and_a_miss_or_a_binary_is_botocores():
    def answer(op, body):
        sk = body["Key"]["sk"]["S"]
        if sk == "MISS":
            return 200, b"{}"
        item = _routine_wire("r1", 1)
        if sk == "BLOB":
            item["blob"] = {"B": base64.b64encode(b"\x00synthetic").decode()}
        return 200, json.dumps({"Item": item}).encode()

    fast, _ = _session_with_wire(answer)
    plain = _plain_resource(answer)
    for sk in ("VERSION#current", "MISS", "BLOB"):
        key = {"pk": "USER#matthew#ROUTINE#r1", "sk": sk}
        got = fast.Table("life-platform").get_item(Key=key).get("Item")
        assert _shape(got) == _shape(plain.Table("life-platform").get_item(Key=key).get("Item"))
    item = fast.Table("life-platform").get_item(Key={"pk": "x", "sk": "VERSION#current"})["Item"]
    assert item["version"] == Decimal("2") and item["tags"] == {"legs", "synthetic"} and item["flag"] is True and item["none"] is None
    assert item["exercises"][0]["sets"][0]["weight_kg"] == Decimal("80.5")
    # the two plain reads decoded here; the miss (no Item) and the binary read left to botocore
    assert F.STATS == {"fast": 2, "fallback": 2}, F.STATS


def test_batch_get_item_responses_decoded_here_identically_and_unprocessed_keys_stay_botocores():
    unprocessed = {"life-platform": {"Keys": [{"pk": {"S": "USER#matthew#ROUTINE#r9"}, "sk": {"S": "VERSION#current"}}]}}

    def answer(op, body):
        assert op == "BatchGetItem"
        return (
            200,
            json.dumps(
                {"Responses": {"life-platform": [_routine_wire("r1", 1), _routine_wire("r2", 2)]}, "UnprocessedKeys": unprocessed}
            ).encode(),
        )

    req = {"life-platform": {"Keys": [{"pk": "USER#matthew#ROUTINE#r1", "sk": "VERSION#current"}]}}
    fast, _ = _session_with_wire(answer)
    want = _plain_resource(answer).batch_get_item(RequestItems=req)
    got = fast.batch_get_item(RequestItems=req)
    assert _shape(got["Responses"]) == _shape(want["Responses"])
    assert (
        got["UnprocessedKeys"]
        == want["UnprocessedKeys"]
        == {"life-platform": {"Keys": [{"pk": "USER#matthew#ROUTINE#r9", "sk": "VERSION#current"}]}}
    )
    assert F.STATS == {"fast": 1, "fallback": 0}


def test_register_session_counts_every_dynamodb_call_its_clients_make():
    fast, _ = _session_with_wire(lambda op, body: (200, b'{"Items": [], "Count": 0}'))
    before = F.CALLS["dynamodb"]
    for _ in range(3):
        fast.Table("life-platform").query(KeyConditionExpression="pk = :p", ExpressionAttributeValues={":p": "x"})
    assert F.CALLS["dynamodb"] - before == 3


def test_mcp_server_registers_before_the_package_builds_its_clients():
    """The deployed symbol, in a fresh interpreter: ``import mcp_server`` and the clients every module built at import —
    the MCP's own table, the routine repository, the query chokepoint's table — decode a GetItem here."""
    probe = (
        "import json, mcp_server\n"
        "from training import routine_repo\n"
        "from mcp import config, core\n"
        "from common import ddb_fast_parse as F\n"
        "out = {}\n"
        "for name, client in (('config', config.table.meta.client), ('routine_repo', routine_repo._table.meta.client),"
        " ('core', core.table.meta.client)):\n"
        '    resp, custom = {\'status_code\': 200, \'body\': b\'{"Item": {"a": {"S": "x"}}}\'}, {}\n'
        "    client.meta.events.emit('before-parse.dynamodb.GetItem', response_dict=resp, customized_response_dict=custom)\n"
        "    out[name] = custom.get('Item')\n"
        "print(json.dumps({'decoded': out, 'registered': mcp_server._FAST_PARSE}))\n"
    )
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([ROOT, os.path.join(ROOT, "lambdas")]),
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_SESSION_TOKEN": "testing",
        "AWS_CONFIG_FILE": os.devnull,
        "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
        "AWS_DEFAULT_REGION": "us-west-2",
        "S3_BUCKET": "test-bucket",
        "USER_ID": "matthew",
    }
    env.pop("AWS_PROFILE", None)
    res = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stderr[-2000:]
    got = json.loads(res.stdout.strip().splitlines()[-1])
    assert got["registered"] is True
    assert got["decoded"] == {name: {"a": {"S": "x"}} for name in ("config", "routine_repo", "core")}, got


# ── 2. the routine pointers: one batch, once per stage 1 ────────────────────────────────────────────────────────────


def _pointer_table(store: dict, *, unprocessed_first: int = 0, deny_batch: bool = False):
    """A real boto3 Table answering GetItem/BatchGetItem from ``store`` (routine id -> wire item) at the wire. The first
    BatchGetItem leaves its last ``unprocessed_first`` keys unprocessed."""
    state = {"batches": 0}

    def answer(op, body):
        if op == "GetItem":
            rid = body["Key"]["pk"]["S"].rsplit("#", 1)[-1]
            return 200, json.dumps({"Item": store[rid]} if rid in store else {}).encode()
        assert op == "BatchGetItem", op
        state["batches"] += 1
        if deny_batch:
            denied = {
                "__type": "com.amazonaws.dynamodb.v20120810#AccessDeniedException",
                "message": "not authorized to perform: dynamodb:BatchGetItem",
            }
            return 400, json.dumps(denied).encode()
        keys = body["RequestItems"]["life-platform"]["Keys"]
        assert len(keys) <= 100
        held = keys[len(keys) - unprocessed_first :] if (state["batches"] == 1 and unprocessed_first) else []
        rows = [store[k["pk"]["S"].rsplit("#", 1)[-1]] for k in keys if k not in held and k["pk"]["S"].rsplit("#", 1)[-1] in store]
        doc = {"Responses": {"life-platform": rows}, "UnprocessedKeys": {"life-platform": {"Keys": held}} if held else {}}
        return 200, json.dumps(doc).encode()

    resource, sent = _session_with_wire(answer)
    return resource.Table("life-platform"), sent


def test_current_items_reads_150_pointers_in_two_batches_and_a_missing_one_is_none():
    store = {f"r{i:03d}": _routine_wire(f"r{i:03d}", i) for i in range(150)}
    table, sent = _pointer_table(store)
    got = routine_repo.current_items([*store, "gone"], table)
    assert [op for op, _ in sent] == ["BatchGetItem", "BatchGetItem"]
    assert got["gone"] is None and len(got) == 151
    assert got["r007"]["routine_id"] == "r007" and got["r007"]["exercises"][0]["sets"][0]["weight_kg"] == Decimal("80.5")


def test_unprocessed_keys_are_asked_again_never_reported_absent():
    store = {f"r{i}": _routine_wire(f"r{i}", i) for i in range(5)}
    table, sent = _pointer_table(store, unprocessed_first=2)
    with patch("time.sleep"):
        got = routine_repo.current_items(list(store), table)
    assert all(got[rid] and got[rid]["routine_id"] == rid for rid in store), got
    assert [op for op, _ in sent] == ["BatchGetItem", "BatchGetItem"]
    assert len(sent[1][1]["RequestItems"]["life-platform"]["Keys"]) == 2


def _denial_filter_term() -> str:
    """The swallowed-permission-denial filter's literal term, read from the CDK source (not a copy)."""
    src = (Path(__file__).resolve().parents[1] / "cdk" / "stacks" / "monitoring_denial_alarms.py").read_text()
    m = re.search(r"filter_pattern=logs\.FilterPattern\.literal\('\"([^\"]+)\"'\)", src)
    assert m, "the denial filter pattern moved — update this reader"
    return m.group(1)


def test_a_denied_batch_get_item_falls_back_to_per_key_and_still_trips_the_denial_filter(caplog):
    """#6603: AccessDenied on BatchGetItem reads the same items via GetItem and logs a line the alarm's filter matches."""
    store = {f"r{i}": _routine_wire(f"r{i}", i) for i in range(5)}
    ids = [*store, "gone"]
    want = routine_repo.current_items(ids, _pointer_table(store)[0])
    table, sent = _pointer_table(store, deny_batch=True)
    with caplog.at_level("ERROR", logger="routine_repo"):
        got = routine_repo.current_items(ids, table)
    assert got == want and got["gone"] is None and got["r3"]["routine_id"] == "r3"
    assert [op for op, _ in sent] == ["BatchGetItem"] + ["GetItem"] * 6
    lines = [r.getMessage() for r in caplog.records if _denial_filter_term() in r.getMessage()]
    assert len(lines) == 1, [r.getMessage() for r in caplog.records]


def test_a_non_client_error_from_batch_get_item_is_not_swallowed():
    client = MagicMock()
    client.batch_get_item.side_effect = ValueError("boom")
    table = MagicMock()
    table.name = "life-platform"
    with pytest.raises(ValueError):
        routine_repo._batch_get_pointers(client, table, ["a", "b"])


def test_one_id_is_its_plain_get_item():
    table, sent = _pointer_table({"r1": _routine_wire("r1", 1)})
    assert routine_repo.current_items(["r1"], table)["r1"]["routine_id"] == "r1"
    assert [op for op, _ in sent] == ["GetItem"]


def test_inside_a_plan_call_each_pointer_is_read_once_and_stage_2_reads_afresh():
    store = {f"r{i}": _routine_wire(f"r{i}", i) for i in range(6)}
    table, sent = _pointer_table(store)

    @plan_call_scope.plan_call
    def one_call():
        a = routine_repo.current_items(["r0", "r1", "r2"], table)
        b = routine_repo.current_items(["r1", "r2", "r3", "r4"], table)  # only r3, r4 are unread
        reads_in_stage_1 = len(sent)
        plan_call_scope.stage_1_done()
        routine_repo.current_items(["r0", "r1"], table)  # stage 2: closed — read again
        return {"a": sorted(a), "b": sorted(b), "stage_1": reads_in_stage_1, "all": len(sent)}

    out = one_call()
    assert out["a"] == ["r0", "r1", "r2"] and out["b"] == ["r1", "r2", "r3", "r4"]
    assert out["stage_1"] == 2, sent  # [r0 r1 r2] then [r3 r4]
    assert out["all"] == 3
    assert [len(b["RequestItems"]["life-platform"]["Keys"]) for _op, b in sent] == [3, 2, 2]
    routine_repo.current_items(["r0", "r1"], table)
    assert len(sent) == 4, "outside a plan call every read is a plain read"


def test_a_routine_write_ends_the_pointer_memo():
    table, sent = _pointer_table({"r1": _routine_wire("r1", 1), "r2": _routine_wire("r2", 2)})
    with call_memo.scope(*call_memo.KINDS):
        routine_repo.current_items(["r1", "r2"], table)
        assert call_memo.is_open(call_memo.ROUTINE_POINTERS)
        with patch.object(routine_repo, "_table") as t:
            t.put_item.return_value = {}
            from training.routine_ir import RoutineSpec

            routine_repo.put_versioned(RoutineSpec(routine_id="r1", target_date="2026-12-01", archetype="legs", version=1, exercises=[]))
        assert not call_memo.is_open(call_memo.ROUTINE_POINTERS) and not call_memo.is_open(call_memo.ROUTINE_INDEX)
        routine_repo.current_items(["r1", "r2"], table)
    assert len(sent) == 2


def test_the_off_script_prescription_map_is_the_same_batched_or_per_key():
    """``off_script.load_failsoft`` on the real table (one index Query + one BatchGetItem) gives the map the per-key path
    gives on a stand-in table."""
    store = {f"r{i}": _routine_wire(f"r{i}", i) for i in range(4)}
    index = [
        {
            "pk": {"S": "USER#matthew#SOURCE#routine_index"},
            "sk": {"S": f"DATE#2026-12-0{i + 1}#ROUTINE#r{i}"},
            "routine_id": {"S": f"r{i}"},
            "target_date": {"S": f"2026-12-0{i + 1}"},
            "hevy_routine_id": {"S": f"hevy-r{i}"},
        }
        for i in range(4)
    ]

    def answer(op, body):
        if op == "Query":
            return 200, json.dumps({"Items": index, "Count": len(index)}).encode()
        keys = body["RequestItems"]["life-platform"]["Keys"]
        return 200, json.dumps({"Responses": {"life-platform": [store[k["pk"]["S"].rsplit("#", 1)[-1]] for k in keys]}}).encode()

    resource, sent = _session_with_wire(answer)
    movements = {"tmpl:A1B2C3D4": {"equipment": "barbell"}}
    batched = off_script.load_failsoft(resource.Table("life-platform"), "2026-11-01", movements)
    assert [op for op, _ in sent] == ["Query", "BatchGetItem"]

    class _StandIn:
        def __init__(self):
            self.deser = boto3.dynamodb.types.TypeDeserializer()

        def query(self, **_kw):
            return {"Items": [{k: self.deser.deserialize(v) for k, v in r.items()} for r in index]}

        def get_item(self, Key):
            rid = Key["pk"].rsplit("#", 1)[-1]
            return {"Item": {k: self.deser.deserialize(v) for k, v in store[rid].items()}}

    assert batched and batched == off_script.load_failsoft(_StandIn(), "2026-11-01", movements)


# ── 3. the windows: a covered read is a slice, never for strava ─────────────────────────────────────────────────────


class _DateTable:
    """``query`` over synthetic day rows for any source, honouring the sk BETWEEN of the key condition."""

    def __init__(self, days):
        self.days, self.queries = days, []

    def query(self, **kw):
        self.queries.append(kw)
        cond = kw["KeyConditionExpression"]
        lo, hi = cond._values[1]._values[1], cond._values[1]._values[2]
        pk = cond._values[0]._values[1]
        rows = [{"pk": pk, "sk": f"DATE#{d}", "date": d, "v": Decimal(i)} for i, d in enumerate(self.days) if lo <= f"DATE#{d}" <= hi]
        return {"Items": rows}


_DAYS = [f"2026-11-{d:02d}" for d in range(1, 31)] + [f"2026-12-{d:02d}" for d in range(1, 11)]


def test_a_window_inside_one_already_read_is_its_slice_and_equals_a_fresh_read(monkeypatch):
    t = _DateTable(_DAYS)
    monkeypatch.setattr(core, "table", t)
    fresh = {w: core.query_source("whoop", *w) for w in (("2026-11-20", "2026-12-04"), ("2026-12-01", "2026-12-10"))}
    t.queries.clear()

    @plan_call_scope.plan_call
    def one_call():
        wide = core.query_source("whoop", "2026-11-13", "2026-12-10")
        a = core.query_source("whoop", "2026-11-20", "2026-12-04")
        a[0]["v"] = -1  # a slice is a copy
        b = core.query_source("whoop", "2026-12-01", "2026-12-10", lean=True)
        c = core.query_source("whoop", "2026-11-20", "2026-12-04")
        return {"wide": len(wide), "a": a, "b": b, "c": c}

    out = one_call()
    assert len(t.queries) == 1, t.queries
    assert out["c"] == fresh[("2026-11-20", "2026-12-04")] and out["b"] == core._lean(fresh[("2026-12-01", "2026-12-10")])
    assert out["c"][0]["v"] != -1


def test_strava_is_served_only_for_the_exact_window(monkeypatch):
    t = _DateTable(_DAYS)
    monkeypatch.setattr(core, "table", t)

    @plan_call_scope.plan_call
    def one_call():
        core.query_source("strava", "2026-11-13", "2026-12-10")
        core.query_source("strava", "2026-11-20", "2026-12-04")
        core.query_source("strava", "2026-11-13", "2026-12-10")
        return {}

    one_call()
    assert len(t.queries) == 2


def test_cover_is_decided_on_the_sk_bounds_not_the_day_strings(monkeypatch):
    """A short end key ("2026-12-1") sorts before "2026-12-10" as a string but its sk bound DATE#2026-12-1~ sorts AFTER
    DATE#2026-12-10~ — the wide read does not cover it, so it is read."""
    t = _DateTable(_DAYS)
    monkeypatch.setattr(core, "table", t)

    @plan_call_scope.plan_call
    def one_call():
        core.query_source("whoop", "2026-11-13", "2026-12-10")
        return {"odd": core.query_source("whoop", "2026-12-01", "2026-12-1")}

    one_call()
    assert len(t.queries) == 2


# ── 4. the other per-call reads ─────────────────────────────────────────────────────────────────────────────────────


def test_an_s3_config_object_is_fetched_once_per_call_and_parsed_per_caller(monkeypatch, tmp_path):
    from training import routine_generator

    gets = []

    class _S3:
        def get_object(self, Bucket, Key):
            gets.append(Key)
            body = json.dumps({"movements": {"squat": {"tier": 1}}}).encode()
            return {"Body": type("B", (), {"read": lambda self: body})()}

    monkeypatch.setattr(routine_generator, "CONFIG_DIR", str(tmp_path / "absent"))
    monkeypatch.setattr(routine_generator, "_s3_loader_client", _S3())

    @plan_call_scope.plan_call
    def one_call():
        a = routine_generator._load_json("movement_catalog.json")
        a["movements"]["squat"]["tier"] = 9
        b = routine_generator._load_json("movement_catalog.json")
        return {"b": b}

    assert one_call()["b"] == {"movements": {"squat": {"tier": 1}}}
    assert gets == ["config/movement_catalog.json"]
    routine_generator._load_json("movement_catalog.json")
    assert len(gets) == 2, "outside a plan call every load reads"


def test_the_clinical_partition_is_read_once_per_call_and_each_caller_gets_a_copy():
    from health import clinical_facts

    class _T:
        name = "life-platform"
        n = 0

        def query(self, **_kw):
            _T.n += 1
            return {"Items": [{"pk": "p", "sk": "EVENT#2026-12-01", "title": "synthetic"}]}

    t = _T()

    @plan_call_scope.plan_call
    def one_call():
        a = clinical_facts.fetch_clinical_rows(t)
        a[0]["title"] = "changed"
        return {"b": clinical_facts.fetch_clinical_rows(t)}

    assert one_call()["b"][0]["title"] == "synthetic" and _T.n == 1
    clinical_facts.fetch_clinical_rows(t)
    assert _T.n == 2


def test_the_taxonomy_match_cache_returns_a_fresh_dict_each_time():
    from training import muscle_volume as mv

    names = ["Squat (Barbell)", "Dumbbell Row", "Narrow Grip Bench Press", "Farmers Walk", "Treadmill Walk", "Zzz Unknown"]
    first = [mv.attribute_exercise(n) for n in names]
    first[1]["secondary"]["mutated"] = 1.0
    again = [mv.attribute_exercise(n) for n in names]
    assert "mutated" not in again[1]["secondary"]
    uncached = [mv._taxonomy_row.__wrapped__(n.lower(), 0) for n in names]
    assert [mv._taxonomy_row(n.lower(), id(mv.EXERCISE_TAXONOMY)) for n in names] == uncached


def test_every_plan_call_logs_one_plan_timing_line(capsys):
    @plan_call_scope.plan_call
    def stage_2_call(args):
        F.CALLS["dynamodb"] += 3
        plan_call_scope.stage_1_done()
        F.CALLS["dynamodb"] += 2
        return {"ok": True}

    stage_2_call({"routine_id": "r1"})
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith('{"plan_timing"')]
    assert len(lines) == 1
    t = lines[0]["plan_timing"]
    assert t["stage"] == 2 and t["ddb_calls_stage_1"] == 3 and t["ddb_calls_total"] == 5
    assert isinstance(t["stage_1_ms"], int) and isinstance(t["total_ms"], int)
