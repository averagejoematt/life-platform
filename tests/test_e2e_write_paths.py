"""tests/test_e2e_write_paths.py — E2E regression coverage for the interactive write paths (#1438).

The only reader-facing WRITE features on averagejoematt.com — experiment/challenge vote,
follow, challenge check-in, subscribe/confirm/unsubscribe, board_question, submit_finding,
predict_week, nudge — previously had zero end-to-end coverage: unit tests called handlers
directly with stubbed internals, so a routing regression, a rate-limiter wiring break, or
a storage-shape drift was invisible until a reader hit it.

These tests drive each path END TO END through the REAL entry points:

    Function-URL event → web.site_api_lambda.lambda_handler (routing + envelope
    validation + method gate) → the real handler → the real rate_limiter module →
    stored effect → READBACK through the corresponding public GET endpoint.

against a faithful in-memory harness:
  * `E2ETable` — a mini DynamoDB engine that actually evaluates the ConditionExpression /
    UpdateExpression / KeyConditionExpression / FilterExpression grammar these paths use
    (attribute_not_exists puts, ADD counters, if_not_exists TTLs, REMOVE, string + boto3
    condition objects) — so the real `rate_limiter.check_rate_limit` and the real dedup
    rows run unmodified, not monkeypatched away.
  * `FakeS3Client` / `FakeSes` — keyed object store + send recorder.
  * Frozen clock — every `datetime.now()` / `time.time()` these modules consume is pinned
    to one instant, so rate buckets and the predict-week ISO week can never straddle a
    window boundary mid-test (no wall-clock time bombs).

Isolation (ADR-104 — test data never masquerades as real): NOTHING here touches live AWS
(conftest fakes credentials process-wide; every boto3 surface is replaced). Zero live
writes, zero real per-IP rate-limit quota consumed. Belt-and-braces, every identifier is
still unmistakably test-tagged (`e2e-test-*`, RFC-5737 TEST-NET IPs, `.e2e-invalid` mail
domain), and `test_writes_stay_inside_sanctioned_partitions` runs the full sweep and then
proves the written partition set stays inside the SEC-01 LeadingKeys allowlist parsed
from the live role policy — i.e. no write path can silently reach a data partition the
public role isn't scoped to.

Rate limiting: exercised deterministically through the real DynamoDB-backed limiter
against the harness table (the 429s below are the real code path, not stubs). The
subscribe 60/5min budget is proven by pre-seeding its atomic counter at the limit —
never by issuing 60 requests against anything real.

Gating posture (#1438 acceptance criterion 4): this file is part of the standard offline
unit suite — CI job `test` runs it on EVERY push (pre-deploy lane; a failure reds main
and fires notify-failure). It is deliberately NOT marked `deploy_critical`: per
docs/CONVENTIONS.md §4a that lane is reserved for deploy-artifact/wiring contracts, and
product-behavior regression coverage is explicitly excluded from it.
"""

from __future__ import annotations

import copy
import io
import json
import re
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError  # #3118: the fake S3 must be able to refuse a conditional put

# ── Frozen clock ──────────────────────────────────────────────────────────────
# One instant for the whole harness: mid-week, mid-hour, mid-5-minute-bucket, so
# no rate-limit window or ISO-week boundary can be straddled between two calls.

_FROZEN_DT = datetime(2026, 7, 15, 12, 34, 56, tzinfo=timezone.utc)
_FROZEN_EPOCH = int(_FROZEN_DT.timestamp())


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return _FROZEN_DT.astimezone(tz) if tz else _FROZEN_DT.replace(tzinfo=None)


# ── Condition-expression evaluation (string grammar) ─────────────────────────


def _resolve_name(token: str, names: dict) -> str:
    token = token.strip()
    return names.get(token, token) if token.startswith("#") else token


def _strip_outer_parens(expr: str) -> str:
    expr = expr.strip()
    while expr.startswith("(") and expr.endswith(")"):
        depth, wraps_all = 0, True
        for i, ch in enumerate(expr):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and i != len(expr) - 1:
                    wraps_all = False
                    break
        if not wraps_all:
            break
        expr = expr[1:-1].strip()
    return expr


def _split_top_bool(expr: str, op: str) -> list:
    """Split on top-level ' OP ' occurrences (outside parentheses)."""
    token = f" {op} "
    parts, depth, i, last = [], 0, 0, 0
    upper = expr.upper()
    while i < len(expr):
        ch = expr[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and upper.startswith(token, i):
            parts.append(expr[last:i])
            i += len(token)
            last = i
            continue
        i += 1
    parts.append(expr[last:])
    return [p.strip() for p in parts if p.strip()]


def _eval_str_condition(expr: str, item: dict, names: dict, values: dict) -> bool:
    """Evaluate the string condition grammar the write paths use: `a = :v`,
    attribute_exists / attribute_not_exists, parenthesized AND/OR."""
    expr = _strip_outer_parens(expr)
    parts = _split_top_bool(expr, "OR")
    if len(parts) > 1:
        return any(_eval_str_condition(p, item, names, values) for p in parts)
    parts = _split_top_bool(expr, "AND")
    if len(parts) > 1:
        return all(_eval_str_condition(p, item, names, values) for p in parts)
    m = re.fullmatch(r"attribute_not_exists\(\s*([#\w.]+)\s*\)", expr)
    if m:
        return _resolve_name(m.group(1), names) not in item
    m = re.fullmatch(r"attribute_exists\(\s*([#\w.]+)\s*\)", expr)
    if m:
        return _resolve_name(m.group(1), names) in item
    m = re.fullmatch(r"([#\w.]+)\s*=\s*(:\w+)", expr)
    if m:
        return item.get(_resolve_name(m.group(1), names)) == values[m.group(2)]
    raise NotImplementedError(f"E2ETable: unsupported string condition {expr!r}")


def _eval_obj_condition(cond, item) -> bool:
    """Evaluate a boto3 conditions object (Key/Attr trees) against an item."""
    from boto3.dynamodb.conditions import AttributeBase

    def resolve(v):
        return item.get(v.name) if isinstance(v, AttributeBase) else v

    op = cond.expression_operator
    vals = cond._values
    if op == "AND":
        return all(_eval_obj_condition(c, item) for c in vals)
    if op == "OR":
        return any(_eval_obj_condition(c, item) for c in vals)
    attr = vals[0]
    name = attr.name if isinstance(attr, AttributeBase) else attr
    actual = item.get(name)
    if op == "=":
        return actual == resolve(vals[1])
    if op == "begins_with":
        return isinstance(actual, str) and actual.startswith(resolve(vals[1]))
    if op == "BETWEEN":
        return actual is not None and resolve(vals[1]) <= actual <= resolve(vals[2])
    if op in ("<", "<=", ">", ">="):
        other = resolve(vals[1])
        if actual is None:
            return False
        return {"<": actual < other, "<=": actual <= other, ">": actual > other, ">=": actual >= other}[op]
    raise NotImplementedError(f"E2ETable: unsupported condition operator {op!r}")


def _eval_condition(cond, item: dict, names: dict, values: dict) -> bool:
    if isinstance(cond, str):
        return _eval_str_condition(cond, item, names, values)
    return _eval_obj_condition(cond, item)


# ── UpdateExpression application ──────────────────────────────────────────────

_IF_NOT_EXISTS = re.compile(r"if_not_exists\(\s*([#\w.]+)\s*,\s*(:\w+)\s*\)")


def _split_top_commas(s: str) -> list:
    parts, depth, cur = [], 0, []
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip()]


def _apply_update_expression(item: dict, expr: str, names: dict, values: dict) -> None:
    """Apply the ADD / SET / REMOVE grammar the write paths use (incl. if_not_exists)."""
    tokens = re.split(r"\b(ADD|SET|REMOVE)\b", f" {expr} ")
    clauses = dict(zip(tokens[1::2], tokens[2::2]))
    for assign in _split_top_commas(clauses.get("SET", "")):
        target, rhs = (part.strip() for part in assign.split("=", 1))
        tname = _resolve_name(target, names)
        m = _IF_NOT_EXISTS.fullmatch(rhs)
        if m:
            base = _resolve_name(m.group(1), names)
            item[tname] = item[base] if base in item else values[m.group(2)]
        elif rhs.startswith(":"):
            item[tname] = copy.deepcopy(values[rhs])
        else:
            raise NotImplementedError(f"E2ETable: unsupported SET rhs {rhs!r}")
    for pair in _split_top_commas(clauses.get("ADD", "")):
        target, val = pair.split()
        tname = _resolve_name(target, names)
        item[tname] = item.get(tname, 0) + values[val]
    for target in _split_top_commas(clauses.get("REMOVE", "")):
        item.pop(_resolve_name(target, names), None)


# ── The fakes ─────────────────────────────────────────────────────────────────


class E2ETable:
    """Mini DynamoDB engine faithful to the write paths' actual call grammar."""

    def __init__(self):
        self.store: dict = {}  # (pk, sk) -> item
        self.written_pks: list = []  # every pk a HANDLER wrote (seeds excluded)

    def seed(self, item: dict) -> None:
        """Test-setup write — stored but NOT logged as a handler write."""
        self.store[(item["pk"], item["sk"])] = copy.deepcopy(item)

    def put_item(self, Item=None, ConditionExpression=None, **_kw):
        key = (Item["pk"], Item["sk"])
        if ConditionExpression is not None and "attribute_not_exists" in str(ConditionExpression) and key in self.store:
            raise Exception("ConditionalCheckFailedException: the conditional request failed")
        self.store[key] = copy.deepcopy(Item)
        self.written_pks.append(Item["pk"])
        return {}

    def get_item(self, Key=None, **_kw):
        item = self.store.get((Key["pk"], Key["sk"]))
        return {"Item": copy.deepcopy(item)} if item is not None else {}

    def update_item(self, Key=None, UpdateExpression=None, ExpressionAttributeNames=None, ExpressionAttributeValues=None, **_kw):
        key = (Key["pk"], Key["sk"])
        item = self.store.setdefault(key, {"pk": Key["pk"], "sk": Key["sk"]})
        _apply_update_expression(item, UpdateExpression, ExpressionAttributeNames or {}, ExpressionAttributeValues or {})
        self.written_pks.append(Key["pk"])
        return {"Attributes": copy.deepcopy(item)}

    def query(
        self,
        KeyConditionExpression=None,
        FilterExpression=None,
        ExpressionAttributeNames=None,
        ExpressionAttributeValues=None,
        ScanIndexForward=True,
        Limit=None,
        Select=None,
        **_kw,
    ):
        names = ExpressionAttributeNames or {}
        values = ExpressionAttributeValues or {}
        items = [copy.deepcopy(v) for v in self.store.values() if _eval_condition(KeyConditionExpression, v, names, values)]
        if FilterExpression is not None:
            items = [it for it in items if _eval_condition(FilterExpression, it, names, values)]
        items.sort(key=lambda it: it.get("sk", ""), reverse=not ScanIndexForward)
        if Limit is not None:
            items = items[:Limit]
        count = len(items)
        if Select == "COUNT":
            items = []
        return {"Items": items, "Count": count}


class FakeS3Client:
    def __init__(self):
        self.objects: dict = {}  # key -> bytes
        self.put_keys: list = []  # every key a HANDLER wrote (seeds excluded)

    def seed_json(self, key: str, payload: dict) -> None:
        self.objects[key] = json.dumps(payload).encode()

    def get_object(self, Bucket=None, Key=None, **_kw):
        if Key not in self.objects:
            raise Exception(f"NoSuchKey: {Key}")
        return {"Body": io.BytesIO(self.objects[Key])}

    def head_object(self, Bucket=None, Key=None, **_kw):
        if Key not in self.objects:
            raise Exception(f"NoSuchKey: {Key}")
        return {"ContentLength": len(self.objects[Key])}

    def put_object(self, Bucket=None, Key=None, Body=None, **_kw):
        # #3118: honor S3's conditional put. Without this the fake would answer
        # "written" to a write the real bucket refuses, and the capture doors'
        # replay guard would be tested against a wire that cannot say no.
        if _kw.get("IfNoneMatch") == "*" and Key in self.objects:
            raise ClientError(
                {"Error": {"Code": "PreconditionFailed", "Message": "At least one of the pre-conditions you specified did not hold"}},
                "PutObject",
            )
        self.objects[Key] = Body.encode() if isinstance(Body, str) else Body
        self.put_keys.append(Key)
        return {}


class FakeSes:
    def __init__(self):
        self.sent: list = []

    def send_email(self, **kwargs):
        self.sent.append(kwargs)
        return {"MessageId": "e2e-test-message"}


# ── Test-tagged identity constants (ADR-104: unmistakably test data) ──────────

IP_A = "203.0.113.61"  # RFC 5737 TEST-NET-3 — never a real reader
IP_B = "203.0.113.62"
IP_C = "203.0.113.63"
LIB_ID = "e2e-test-experiment"
CATALOG_ID = "e2e-test-challenge"
LIVE_CHALLENGE_ID = "e2e-test-challenge_2026-07-13"
SUB_EMAIL = "e2e-test-subscriber@harness.e2e-invalid"


# ── Harness ───────────────────────────────────────────────────────────────────


class Harness:
    def __init__(self, monkeypatch):
        import boto3 as _boto3
        from common import rate_limiter
        from web import email_subscriber_lambda as sub, site_api_lambda as api, site_api_social as social

        self.api, self.social, self.sub = api, social, sub
        self.table = E2ETable()
        self.s3 = FakeS3Client()
        self.ses = FakeSes()

        assert social._RATE_LIMITER_READY, "rate_limiter must import — E2E exercises the REAL DDB-backed limiter"

        monkeypatch.setattr(social, "table", self.table)
        monkeypatch.setattr(sub, "table", self.table)
        monkeypatch.setattr(sub, "ses", self.ses)
        # Every runtime boto3.client(...) in these paths asks for "s3" — patch the one
        # shared factory so site_api_social, site_api_common._load_s3_json, and the
        # lambda_handler all see the same keyed object store.
        monkeypatch.setattr(_boto3, "client", self._client_factory)
        # Freeze every clock these modules consume (see module docstring).
        monkeypatch.setattr(social, "datetime", _FrozenDatetime)
        monkeypatch.setattr(sub, "datetime", _FrozenDatetime)
        monkeypatch.setattr(rate_limiter, "time", SimpleNamespace(time=lambda: _FROZEN_EPOCH))
        # Reset module caches so each test sees exactly its own seeded config.
        monkeypatch.setattr(social, "_challenge_catalog_cache", None)
        monkeypatch.setattr(social, "_challenges_cache", None)
        monkeypatch.setattr(social, "_library_ids_cache", (0.0, frozenset()))
        monkeypatch.setattr(social, "_nudge_counts", {})
        # #2237: one shared in-memory fallback store for every write door — it
        # replaced the per-endpoint `_nudge_rate_store` / `_finding_rate_store`.
        monkeypatch.setattr(social, "_FALLBACK_RATE_STORE", {})

        self.week_id = social._current_iso_week()  # derived from the frozen clock
        self._seed_configs()

    def _client_factory(self, service, **_kw):
        if service == "s3":
            return self.s3
        raise RuntimeError(f"E2E harness: unexpected boto3 client {service!r}")

    def _seed_configs(self):
        library = {
            "pillars": {"recovery": {"label": "Recovery", "icon": "moon"}},
            "experiments": [{"id": LIB_ID, "name": "E2E Test Experiment", "pillar": "recovery", "status": "proposed"}],
        }
        catalog = {
            "challenges": [
                {"id": CATALOG_ID, "name": "E2E Test Challenge", "public": True, "status": "available"},
                {"id": "e2e-private-challenge", "name": "E2E Private", "public": False},
            ]
        }
        self.s3.seed_json("site/config/experiment_library.json", library)
        self.s3.seed_json("site/config/challenges_catalog.json", catalog)
        self.s3.seed_json("config/challenges_catalog.json", catalog)  # /api/challenges overlay reads the root-config copy
        self.s3.seed_json(
            "site/config/current_challenge.json",
            {"week_id": self.week_id, "predict_metrics": [{"key": "weight", "label": "scale weight"}], "result": None},
        )

    def seed_live_challenge(self):
        self.table.seed(
            {
                "pk": "USER#matthew#SOURCE#challenges",
                "sk": f"CHALLENGE#{LIVE_CHALLENGE_ID}",
                "name": "E2E Test Challenge",
                "status": "active",
                "duration_days": 7,
                "daily_checkins": [],
            }
        )

    # -- invocation --------------------------------------------------------

    @staticmethod
    def event(path, method="POST", body=None, ip=IP_A, qs=None):
        """An envelope shaped like the WIRE.

        #1221 (2026-08-21): `/api/*` now carries an origin request policy forwarding
        `CloudFront-Viewer-Address`, and `extract_client_ip` FAILS CLOSED — an
        `x-forwarded-for` is caller-chosen, so it is deliberately ignored. A fixture
        that supplies the IP only via `x-forwarded-for`/`sourceIp` therefore models a
        request production no longer produces: every caller collapses into the shared
        fail-closed bucket and per-IP assertions stop meaning anything.

        All three are set, because CloudFront sends all three — and keeping the
        forgeable two present is what makes these tests prove the trusted header WINS,
        rather than proving it merely works when nothing competes with it.
        """
        return {
            "rawPath": path,
            "requestContext": {"http": {"method": method, "sourceIp": ip}},
            "headers": {"x-forwarded-for": ip, "CloudFront-Viewer-Address": f"{ip}:16225"},
            "queryStringParameters": qs,
            "body": json.dumps(body) if body is not None else None,
        }

    def call(self, path, method="POST", body=None, ip=IP_A, qs=None):
        """Full site-api round trip through the real lambda_handler (routing included)."""
        resp = self.api.lambda_handler(self.event(path, method, body, ip, qs), None)
        return resp["statusCode"], json.loads(resp["body"]) if resp.get("body") else {}

    def call_subscriber(self, method="POST", body=None, ip=IP_A, qs=None):
        resp = self.sub.lambda_handler(self.event("/api/subscribe", method, body, ip, qs), None)
        return resp


@pytest.fixture()
def wp(monkeypatch):
    return Harness(monkeypatch)


# ══════════════════════════════════════════════════════════════════════════════
# experiment_vote — POST → counter row → readback via GET /api/experiment_detail
# ══════════════════════════════════════════════════════════════════════════════


def test_experiment_vote_roundtrip_dedup_and_validation(wp):
    status, body = wp.call("/api/experiment_vote", body={"library_id": LIB_ID}, ip=IP_A)
    assert (status, body["new_count"]) == (200, 1)

    # Readback through the public GET surface — the stored effect a reader sees.
    status, detail = wp.call("/api/experiment_detail", method="GET", qs={"id": LIB_ID})
    assert status == 200
    assert detail["votes"] == 1

    # Same IP re-vote inside 24h → the real dedup row 429s.
    status, body = wp.call("/api/experiment_vote", body={"library_id": LIB_ID}, ip=IP_A)
    assert status == 429

    # A different reader still lands.
    status, body = wp.call("/api/experiment_vote", body={"library_id": LIB_ID}, ip=IP_B)
    assert (status, body["new_count"]) == (200, 2)

    # Anti-pollution: an id that isn't in the library mints nothing.
    status, _ = wp.call("/api/experiment_vote", body={"library_id": "e2e-not-in-library"}, ip=IP_C)
    assert status == 400
    assert ("VOTES#experiment_library", "LIB#e2e-not-in-library") not in wp.table.store

    # The dedup rows key on a hashed IP — the raw address is never stored.
    assert all(IP_A not in sk and IP_B not in sk for (_pk, sk) in wp.table.store)


# ══════════════════════════════════════════════════════════════════════════════
# challenge_vote — POST → counter row → readback via GET /api/challenge_catalog
# ══════════════════════════════════════════════════════════════════════════════


def test_challenge_vote_roundtrip_and_private_rejection(wp):
    status, body = wp.call("/api/challenge_vote", body={"catalog_id": CATALOG_ID}, ip=IP_A)
    assert (status, body["new_count"]) == (200, 1)

    status, catalog = wp.call("/api/challenge_catalog", method="GET")
    assert status == 200
    votes = {ch["id"]: ch["votes"] for ch in catalog["challenges"]}
    assert votes[CATALOG_ID] == 1
    assert "e2e-private-challenge" not in votes  # public:false never surfaces

    status, _ = wp.call("/api/challenge_vote", body={"catalog_id": CATALOG_ID}, ip=IP_A)
    assert status == 429  # dedup row

    status, _ = wp.call("/api/challenge_vote", body={"catalog_id": "e2e-private-challenge"}, ip=IP_B)
    assert status == 404  # private challenges are not voteable

    status, _ = wp.call("/api/challenge_vote", body={"catalog_id": "e2e-unknown"}, ip=IP_B)
    assert status == 404


# ══════════════════════════════════════════════════════════════════════════════
# experiment_follow / challenge_follow — POST → follow row + real per-IP budget
# ══════════════════════════════════════════════════════════════════════════════


def test_experiment_follow_roundtrip_idempotency_and_rate_limit(wp):
    email = "e2e-test-follower@harness.e2e-invalid"
    status, body = wp.call("/api/experiment_follow", body={"email": email, "library_id": LIB_ID}, ip=IP_A)
    assert (status, body.get("followed")) == (200, True)

    # Stored effect: exactly one EXPERIMENT_FOLLOWS row, keyed on the email HASH.
    rows = [(sk, it) for (pk, sk), it in wp.table.store.items() if pk == "EXPERIMENT_FOLLOWS"]
    assert len(rows) == 1
    sk, item = rows[0]
    assert email not in sk and item["email"] == email and item["library_id"] == LIB_ID and item["notified"] is False

    # Readback: the follow shows up in the public follower_count.
    status, detail = wp.call("/api/experiment_detail", method="GET", qs={"id": LIB_ID})
    assert (status, detail["follower_count"]) == (200, 1)

    # Same email again → idempotent already_following, no duplicate row.
    status, body = wp.call("/api/experiment_follow", body={"email": email, "library_id": LIB_ID}, ip=IP_A)
    assert (status, body.get("already_following")) == (200, True)
    assert sum(1 for (pk, _sk) in wp.table.store if pk == "EXPERIMENT_FOLLOWS") == 1

    # Per-IP budget: 10 follows per IP per hour, and #2221 made that the ADVERTISED
    # ten — the counter is read AFTER its increment, so `>= 10` used to refuse the
    # tenth and the effective limit was nine. Requests 1+2 above consumed 2 (the
    # idempotent repeat is still a metered request), so 8 more distinct emails pass
    # and the eleventh 429s.
    for i in range(8):
        status, _ = wp.call("/api/experiment_follow", body={"email": f"e2e-test-f{i}@harness.e2e-invalid", "library_id": LIB_ID}, ip=IP_A)
        assert status == 200
    status, _ = wp.call("/api/experiment_follow", body={"email": "e2e-test-f7@harness.e2e-invalid", "library_id": LIB_ID}, ip=IP_A)
    assert status == 429


def test_challenge_follow_roundtrip(wp):
    email = "e2e-test-chfollow@harness.e2e-invalid"
    status, body = wp.call("/api/challenge_follow", body={"email": email, "catalog_id": CATALOG_ID}, ip=IP_A)
    assert (status, body.get("followed")) == (200, True)
    rows = [(sk, it) for (pk, sk), it in wp.table.store.items() if pk == "CHALLENGE_FOLLOWS"]
    assert len(rows) == 1 and rows[0][1]["catalog_id"] == CATALOG_ID and email not in rows[0][0]

    status, body = wp.call("/api/challenge_follow", body={"email": email, "catalog_id": CATALOG_ID}, ip=IP_A)
    assert (status, body.get("already_following")) == (200, True)

    status, _ = wp.call("/api/challenge_follow", body={"email": "not-an-email", "catalog_id": CATALOG_ID}, ip=IP_B)
    assert status == 400


# ══════════════════════════════════════════════════════════════════════════════
# challenge_checkin — #6087: POST → the READER partition, never the owner's row
# ══════════════════════════════════════════════════════════════════════════════


def _open_checkin_door(monkeypatch):
    from web import site_api_social_challenges as chal

    monkeypatch.setattr(chal, "PUBLIC_CHECKIN_LIVE", True)


def test_challenge_checkin_is_shut_by_default_and_writes_nothing(wp):
    wp.seed_live_challenge()
    status, _ = wp.call("/api/challenge_checkin", body={"challenge_id": LIVE_CHALLENGE_ID, "completed": True}, ip=IP_A)
    assert status == 403 and wp.table.written_pks == []


def test_challenge_checkin_roundtrip_isolation_replay_and_daily_limit(wp, monkeypatch):
    _open_checkin_door(monkeypatch)
    wp.seed_live_challenge()
    owner_key = ("USER#matthew#SOURCE#challenges", f"CHALLENGE#{LIVE_CHALLENGE_ID}")
    owner_before = copy.deepcopy(wp.table.store[owner_key])

    status, body = wp.call("/api/challenge_checkin", body={"challenge_id": LIVE_CHALLENGE_ID, "completed": True}, ip=IP_A)
    assert (status, body["checked_in"], body["duplicate"]) == (200, True, False)
    reader = [it for (pk, _sk), it in wp.table.store.items() if pk == f"CHALLENGE_CHECKINS#{LIVE_CHALLENGE_ID}"]
    assert len(reader) == 1 and reader[0]["completed"] is True

    # Readback through the public GET: the owner's progress is untouched by the reader's tap.
    status, data = wp.call("/api/challenges", method="GET")
    assert status == 200 and data["reader_checkins_open"] is True
    live = [c for c in data["challenges"] if c.get("origin") == "live" and c["challenge_id"] == LIVE_CHALLENGE_ID]
    assert len(live) == 1 and live[0]["progress"]["checkin_days"] == 0

    # Same IP, same challenge, same day → the REAL 1/day DDB rate limit 429s.
    status, _ = wp.call("/api/challenge_checkin", body={"challenge_id": LIVE_CHALLENGE_ID, "completed": True}, ip=IP_A)
    assert status == 429

    # A past day is refused; another reader is its own item. The owner row never changed.
    status, _ = wp.call(
        "/api/challenge_checkin", body={"challenge_id": LIVE_CHALLENGE_ID, "completed": False, "date": "2026-07-14"}, ip=IP_B
    )
    assert status == 400
    status, _ = wp.call("/api/challenge_checkin", body={"challenge_id": LIVE_CHALLENGE_ID, "completed": False}, ip=IP_B)
    assert status == 200
    assert wp.table.store[owner_key] == owner_before
    assert not [pk for pk in wp.table.written_pks if pk.startswith("USER#")]

    # Unknown challenge → 404, nothing minted.
    status, _ = wp.call("/api/challenge_checkin", body={"challenge_id": "e2e-ghost", "completed": True}, ip=IP_C)
    assert status == 404


# ══════════════════════════════════════════════════════════════════════════════
# experiment_suggest — POST → pending moderated row (no public readback by design)
# ══════════════════════════════════════════════════════════════════════════════


def test_experiment_suggest_stored_pending_and_rate_limited(wp):
    idea = "e2e-test suggestion: does a post-dinner walk change overnight HRV?"
    status, body = wp.call("/api/experiment_suggest", body={"idea": idea, "source": "e2e-test"}, ip=IP_A)
    assert (status, body["status"]) == (200, "received")

    # Stored effect: a pending, reader-attributed row in the moderation partition.
    # (Deliberately NO public GET reads this partition — suggestions are moderated;
    # the stored shape IS the contract.)
    rows = [it for (pk, _sk), it in wp.table.store.items() if pk == "USER#matthew#SOURCE#experiment_suggestions"]
    assert len(rows) == 1
    assert rows[0]["idea"] == idea and rows[0]["status"] == "pending" and rows[0]["submitted_by"] == "reader"

    status, _ = wp.call("/api/experiment_suggest", body={"idea": "too short"}, ip=IP_A)
    assert status == 400

    # Real limiter: 3/h per IP — the two 200-or-400 calls above consumed 2 budget
    # slots (the limiter increments before validation), so one more passes, then 429.
    status, _ = wp.call("/api/experiment_suggest", body={"idea": idea + " (variant three for the budget)"}, ip=IP_A)
    assert status == 200
    status, _ = wp.call("/api/experiment_suggest", body={"idea": idea + " (variant four for the budget)"}, ip=IP_A)
    assert status == 429


# ══════════════════════════════════════════════════════════════════════════════
# predict_week — POST → tally counters → readback via GET /api/predict_week
# ══════════════════════════════════════════════════════════════════════════════


def test_predict_week_roundtrip_dedup_and_window_guards(wp):
    week = wp.week_id
    status, body = wp.call("/api/predict_week", body={"week_id": week, "metric": "weight", "choice": "down"}, ip=IP_A)
    assert status == 200
    assert body["tallies"]["down"] == 1

    status, _ = wp.call("/api/predict_week", body={"week_id": week, "metric": "weight", "choice": "up"}, ip=IP_A)
    assert status == 429  # one prediction per IP per week per metric

    status, _ = wp.call("/api/predict_week", body={"week_id": week, "metric": "weight", "choice": "up"}, ip=IP_B)
    assert status == 200

    # Readback: the public GET tally reflects both readers.
    status, tally = wp.call("/api/predict_week", method="GET")
    assert status == 200
    assert tally["active"] is True and tally["week_id"] == week
    assert tally["tallies"]["weight"] == {"up": 1, "down": 1, "flat": 0}

    # Window/domain guards.
    assert wp.call("/api/predict_week", body={"week_id": "2026-W01", "metric": "weight", "choice": "up"}, ip=IP_C)[0] == 409
    assert wp.call("/api/predict_week", body={"week_id": week, "metric": "e2e-ghost", "choice": "up"}, ip=IP_C)[0] == 404
    assert wp.call("/api/predict_week", body={"week_id": week, "metric": "weight", "choice": "sideways"}, ip=IP_C)[0] == 400


# ══════════════════════════════════════════════════════════════════════════════
# board_question / submit_finding — POST → pending S3 capture (moderated queue)
# ══════════════════════════════════════════════════════════════════════════════


def test_board_question_stored_pending_hashed_and_rate_limited(wp):
    q = "e2e-test question: is my sleep actually improving month over month?"
    status, body = wp.call("/api/board_question", body={"question": q, "email": SUB_EMAIL}, ip=IP_A)
    assert (status, body["success"]) == (200, True)

    keys = [k for k in wp.s3.put_keys if k.startswith("reader_input/board_questions/")]
    assert len(keys) == 1
    stored = json.loads(wp.s3.objects[keys[0]])
    assert stored["status"] == "pending" and stored["question"] == q
    assert IP_A not in stored["ip_hash"]  # hashed, never raw
    assert SUB_EMAIL not in json.dumps(body)  # email captured privately, never echoed

    assert wp.call("/api/board_question", body={"question": "short"}, ip=IP_A)[0] == 400

    # Real limiter: 3/h — two consumed above, one more passes, the fourth 429s.
    assert wp.call("/api/board_question", body={"question": q + " (budget variant)"}, ip=IP_A)[0] == 200
    assert wp.call("/api/board_question", body={"question": q + " (budget variant two)"}, ip=IP_A)[0] == 429


def test_submit_finding_stored_content_stable_and_rate_limited(wp):
    body_payload = {"metric_a": "sleep", "metric_b": "hrv", "finding": "e2e-test finding: more sleep tracks higher hrv over time"}
    status, first = wp.call("/api/submit_finding", body=body_payload, ip=IP_A)
    assert (status, first["success"]) == (200, True)

    keys = [k for k in wp.s3.put_keys if k.startswith("reader_input/findings/")]
    assert len(keys) == 1
    stored = json.loads(wp.s3.objects[keys[0]])
    assert stored["status"] == "pending" and IP_A not in stored["ip_hash"]

    # A network retry of the identical submission overwrites the SAME object
    # (content-stable id) — no duplicate pending finding to triage.
    status, second = wp.call("/api/submit_finding", body=body_payload, ip=IP_A)
    assert status == 200 and second["finding_id"] == first["finding_id"]
    assert len({k for k in wp.s3.put_keys if k.startswith("reader_input/findings/")}) == 1

    # Real limiter: 3/h — third passes, fourth 429s.
    assert wp.call("/api/submit_finding", body=dict(body_payload, finding="e2e-test finding variant three here"), ip=IP_A)[0] == 200
    assert wp.call("/api/submit_finding", body=dict(body_payload, finding="e2e-test finding variant four here"), ip=IP_A)[0] == 429


# ══════════════════════════════════════════════════════════════════════════════
# nudge — POST → per-category per-IP budget (the stored effect IS the rate row)
# ══════════════════════════════════════════════════════════════════════════════


def test_nudge_per_category_budget_and_validation(wp):
    status, body = wp.call("/api/nudge", body={"category": "back_on_it"}, ip=IP_A)
    assert (status, body["success"]) == (200, True)
    assert body["category"] == "back_on_it"

    # Second tap, same category, same IP → the real 1/h/category budget 429s...
    assert wp.call("/api/nudge", body={"category": "back_on_it"}, ip=IP_A)[0] == 429
    # ...but a different category has its own budget, and so does another reader.
    assert wp.call("/api/nudge", body={"category": "you_got_this"}, ip=IP_A)[0] == 200
    assert wp.call("/api/nudge", body={"category": "back_on_it"}, ip=IP_B)[0] == 200

    assert wp.call("/api/nudge", body={"category": "e2e-not-a-category"}, ip=IP_C)[0] == 400
    # Routing contract: nudge is POST-only through the real dispatch table.
    assert wp.call("/api/nudge", method="GET", ip=IP_C)[0] == 405


# ══════════════════════════════════════════════════════════════════════════════
# subscribe → confirm → unsubscribe (email_subscriber_lambda, full lifecycle)
# ══════════════════════════════════════════════════════════════════════════════


def test_subscribe_confirm_unsubscribe_lifecycle(wp):
    import hashlib

    resp = wp.call_subscriber(body={"email": SUB_EMAIL})
    assert resp["statusCode"] == 200
    assert json.loads(resp["body"])["status"] == "pending_confirmation"

    email_hash = hashlib.sha256(SUB_EMAIL.encode()).hexdigest()
    record = wp.table.store[("USER#matthew#SOURCE#subscribers", f"EMAIL#{email_hash}")]
    assert record["status"] == "pending_confirmation"
    token = record["confirm_token"]
    assert len(token) == 64

    # The confirmation email carries the token link (fake SES — nothing sent).
    assert len(wp.ses.sent) == 1
    html = wp.ses.sent[0]["Content"]["Simple"]["Body"]["Html"]["Data"]
    assert token in html

    # Confirm via the emailed token → 302 to the confirmed page + status flip.
    resp = wp.call_subscriber(method="GET", qs={"action": "confirm", "token": token, "h": email_hash[:16]})
    assert resp["statusCode"] == 302 and "confirmed=true" in resp["headers"]["Location"]
    record = wp.table.store[("USER#matthew#SOURCE#subscribers", f"EMAIL#{email_hash}")]
    assert record["status"] == "confirmed" and "confirm_token" not in record
    assert len(wp.ses.sent) == 2  # welcome email

    # #3044: the welcome email carries the SIGNED unsubscribe link — token, no
    # plaintext address in any URL (the To: field is SES metadata, not a URL).
    welcome_text = wp.ses.sent[1]["Content"]["Simple"]["Body"]["Text"]["Data"]
    assert "action=unsubscribe&email=" not in welcome_text
    unsub_match = re.search(r"action=unsubscribe&t=([A-Za-z0-9.]+)", welcome_text)
    assert unsub_match, "welcome email must carry the signed unsubscribe link"
    unsub_token = unsub_match.group(1)
    assert SUB_EMAIL not in unsub_token and email_hash in unsub_token  # hash-carrying, PII-free

    # A GET with NO token (and no legacy email param) cannot mutate subscription state.
    resp = wp.call_subscriber(method="GET", qs={"action": "unsubscribe"})
    assert resp["statusCode"] == 302 and "error=invalid_token" in resp["headers"]["Location"]
    # Neither can a forged token.
    forged = unsub_token[:-4] + ("0000" if not unsub_token.endswith("0000") else "1111")
    resp = wp.call_subscriber(method="GET", qs={"action": "unsubscribe", "t": forged})
    assert resp["statusCode"] == 302 and "error=invalid_token" in resp["headers"]["Location"]
    record = wp.table.store[("USER#matthew#SOURCE#subscribers", f"EMAIL#{email_hash}")]
    assert record["status"] == "confirmed"  # both rejected GETs mutated nothing

    # Unsubscribe via the emailed token → anonymize-at-unsubscribe (#3044): the SAME
    # write flips the status AND scrubs the PII. The deletion-evidence assertion: the
    # plaintext address is GONE from the store the instant the redirect returns.
    resp = wp.call_subscriber(method="GET", qs={"action": "unsubscribe", "t": unsub_token})
    assert resp["statusCode"] == 302 and "unsubscribed=true" in resp["headers"]["Location"]
    record = wp.table.store[("USER#matthew#SOURCE#subscribers", f"EMAIL#{email_hash}")]
    assert record["status"] == "unsubscribed" and record["unsubbed_at"]
    assert record["email"] == "[redacted]" and record["anonymized_at"]
    assert "ip_hash" not in record
    assert record["email_hash"] == email_hash  # the suppression hash survives — that's the contract
    assert SUB_EMAIL not in json.dumps({k: v for k, v in record.items()})

    # Replay of the same (still-valid) token is a harmless no-op.
    resp = wp.call_subscriber(method="GET", qs={"action": "unsubscribe", "t": unsub_token})
    assert resp["statusCode"] == 302 and "unsubscribed=already" in resp["headers"]["Location"]

    # A bogus token never confirms.
    resp = wp.call_subscriber(method="GET", qs={"action": "confirm", "token": "0" * 64, "h": email_hash[:16]})
    assert resp["statusCode"] == 302 and "error=invalid_token" in resp["headers"]["Location"]


def test_unsubscribe_of_a_pending_row_voids_its_confirm_link_and_a_new_subscribe_still_works(wp):
    """#6173: a requester who unsubscribes before confirming has left for good. The late confirm click confirms nothing;
    a deliberate re-subscribe issues a fresh token that does confirm."""
    import hashlib

    wp.call_subscriber(body={"email": SUB_EMAIL})
    email_hash = hashlib.sha256(SUB_EMAIL.encode()).hexdigest()
    key = ("USER#matthew#SOURCE#subscribers", f"EMAIL#{email_hash}")
    old_token = wp.table.store[key]["confirm_token"]

    # The confirmation email now carries List-Unsubscribe; follow it while the row is still pending.
    headers = {h["Name"]: h["Value"] for h in wp.ses.sent[0]["Content"]["Simple"]["Headers"]}
    unsub_token = re.search(r"action=unsubscribe&t=([A-Za-z0-9.]+)", headers["List-Unsubscribe"]).group(1)
    resp = wp.call_subscriber(method="GET", qs={"action": "unsubscribe", "t": unsub_token})
    assert resp["statusCode"] == 302 and "unsubscribed=true" in resp["headers"]["Location"]
    record = wp.table.store[key]
    assert record["status"] == "unsubscribed" and record["email"] == "[redacted]"
    assert "confirm_token" not in record and "token_expires" not in record

    # The late confirm click: "invalid link", nothing confirmed, no welcome email.
    sent_before = len(wp.ses.sent)
    resp = wp.call_subscriber(method="GET", qs={"action": "confirm", "token": old_token, "h": email_hash[:16]})
    assert resp["statusCode"] == 302 and "error=invalid_token" in resp["headers"]["Location"]
    assert wp.table.store[key]["status"] == "unsubscribed" and len(wp.ses.sent) == sent_before

    # A deliberate re-subscribe issues a NEW token, and that one confirms.
    resp = wp.call_subscriber(body={"email": SUB_EMAIL})
    assert json.loads(resp["body"])["status"] == "pending_confirmation"
    new_token = wp.table.store[key]["confirm_token"]
    assert new_token != old_token
    resp = wp.call_subscriber(method="GET", qs={"action": "confirm", "token": new_token, "h": email_hash[:16]})
    assert resp["statusCode"] == 302 and "confirmed=true" in resp["headers"]["Location"]
    assert wp.table.store[key]["status"] == "confirmed"


def test_a_row_unsubscribed_before_the_fix_still_holding_a_token_is_not_confirmed(wp):
    """#6173 defence in depth: rows unsubscribed before unsubscribe began removing the token still carry one."""
    import hashlib

    email_hash = hashlib.sha256(SUB_EMAIL.encode()).hexdigest()
    token = "a" * 64
    wp.table.seed(
        {
            "pk": "USER#matthew#SOURCE#subscribers",
            "sk": f"EMAIL#{email_hash}",
            "email": "[redacted]",
            "email_hash": email_hash,
            "status": "unsubscribed",
            "confirm_token": token,
            "token_expires": "2999-01-01T00:00:00+00:00",
        }
    )
    resp = wp.call_subscriber(method="GET", qs={"action": "confirm", "token": token, "h": email_hash[:16]})
    assert resp["statusCode"] == 302 and "error=invalid_token" in resp["headers"]["Location"]
    assert wp.table.store[("USER#matthew#SOURCE#subscribers", f"EMAIL#{email_hash}")]["status"] == "unsubscribed"
    assert len(wp.ses.sent) == 0


def test_an_unsubscribe_racing_the_confirm_write_wins(wp, monkeypatch):
    """#6173: the confirm flip is conditional on the row still being pending on this token."""
    import hashlib

    wp.call_subscriber(body={"email": SUB_EMAIL})
    email_hash = hashlib.sha256(SUB_EMAIL.encode()).hexdigest()
    token = wp.table.store[("USER#matthew#SOURCE#subscribers", f"EMAIL#{email_hash}")]["confirm_token"]
    seen = {}

    class _Conditional(Exception):
        response = {"Error": {"Code": "ConditionalCheckFailedException"}}

    def _lost_race(**kw):
        seen.update(kw)
        raise _Conditional()

    monkeypatch.setattr(wp.sub.table, "update_item", _lost_race)
    sent_before = len(wp.ses.sent)
    resp = wp.call_subscriber(method="GET", qs={"action": "confirm", "token": token, "h": email_hash[:16]})
    assert resp["statusCode"] == 302 and "error=invalid_token" in resp["headers"]["Location"]
    assert seen["ConditionExpression"] == "#s = :p AND confirm_token = :t"
    assert seen["ExpressionAttributeValues"][":p"] == "pending_confirmation" and seen["ExpressionAttributeValues"][":t"] == token
    assert len(wp.ses.sent) == sent_before  # no welcome email


def test_unsubscribe_legacy_email_param_grace_window(wp):
    """#3044: pre-token `email=` links (already in inboxes) are honored until the
    dated sunset — and the legacy path ALSO anonymizes on the spot. The harness
    clock is frozen at 2026-07-15, inside the grace window."""
    import hashlib

    email_hash = hashlib.sha256(SUB_EMAIL.encode()).hexdigest()
    wp.table.seed(
        {
            "pk": "USER#matthew#SOURCE#subscribers",
            "sk": f"EMAIL#{email_hash}",
            "email": SUB_EMAIL,
            "email_hash": email_hash,
            "status": "confirmed",
            "created_at": "2026-06-01T00:00:00+00:00",
            "ip_hash": "deadbeef",
        }
    )
    resp = wp.call_subscriber(method="GET", qs={"action": "unsubscribe", "email": SUB_EMAIL})
    assert resp["statusCode"] == 302 and "unsubscribed=true" in resp["headers"]["Location"]
    record = wp.table.store[("USER#matthew#SOURCE#subscribers", f"EMAIL#{email_hash}")]
    assert record["status"] == "unsubscribed"
    assert record["email"] == "[redacted]" and record["anonymized_at"] and "ip_hash" not in record


def test_subscribe_blocked_domain_is_silently_dropped(wp):
    resp = wp.call_subscriber(body={"email": "e2e-test@mailinator.com"})
    assert resp["statusCode"] == 200  # deliberately indistinguishable from success
    assert not any(pk == "USER#matthew#SOURCE#subscribers" for (pk, _sk) in wp.table.store)
    assert wp.ses.sent == []


def test_subscribe_rate_limit_via_preseeded_counter(wp):
    """The 60/5min/IP budget, proven WITHOUT issuing 60 requests: pre-seed the
    real atomic counter at the limit and show the next request trips 429 through
    the real read-modify path."""
    from common.client_ip import salted_ip_hash

    # #3620: the limiter salts this key now — seed under the SAME digest.
    ip_hash = salted_ip_hash(IP_C)
    bucket = _FROZEN_EPOCH // 300
    wp.table.seed({"pk": "SUBSCRIBE#rate_limit", "sk": f"IP#{ip_hash}#BUCKET#{bucket}", "req_count": 60})

    resp = wp.call_subscriber(body={"email": SUB_EMAIL}, ip=IP_C)
    assert resp["statusCode"] == 429
    # And the same request from an unthrottled IP still lands.
    assert wp.call_subscriber(body={"email": SUB_EMAIL}, ip=IP_B)["statusCode"] == 200


def _assert_subscribe_refused_untouched(wp, resp):
    assert resp["statusCode"] == 503, resp
    assert set(json.loads(resp["body"])) == {"error"}
    assert resp["headers"]["Retry-After"] == "60"
    assert not any(pk == "USER#matthew#SOURCE#subscribers" for (pk, _sk) in wp.table.store), "a refused signup wrote a subscriber row"
    assert "USER#matthew#SOURCE#subscribers" not in wp.table.written_pks
    assert wp.ses.sent == [], "a refused signup sent mail"


def test_subscribe_limiter_error_refuses_the_signup_6353(wp, monkeypatch):
    """#6353: a limiter that cannot count the request refuses it. Before, a counter
    error returned (allowed=True) and the signup went on to write and send."""
    real_update = wp.table.update_item
    limiter_calls = []

    def failing_counter(Key=None, **kw):
        if Key["pk"] == "SUBSCRIBE#rate_limit":
            limiter_calls.append(Key)
            raise RuntimeError("ProvisionedThroughputExceededException: injected limiter failure")
        return real_update(Key=Key, **kw)

    monkeypatch.setattr(wp.table, "update_item", failing_counter)
    resp = wp.call_subscriber(body={"email": SUB_EMAIL}, ip=IP_B)
    assert len(limiter_calls) == 1, "the injected failure must be the limiter's own write"
    _assert_subscribe_refused_untouched(wp, resp)

    # The refusal is the limiter's, not a broken door: with the counter back, the same request lands.
    monkeypatch.setattr(wp.table, "update_item", real_update)
    assert wp.call_subscriber(body={"email": SUB_EMAIL}, ip=IP_B)["statusCode"] == 200
    assert len(wp.ses.sent) == 1


def test_subscribe_without_the_ip_salt_refuses_the_signup_6353(wp, monkeypatch):
    """#6353: no salt means no bucket key, so no limit. That is a limiter error too."""
    monkeypatch.setattr(wp.sub, "salted_ip_hash", lambda *_a, **_kw: None)
    resp = wp.call_subscriber(body={"email": SUB_EMAIL}, ip=IP_B)
    _assert_subscribe_refused_untouched(wp, resp)
    assert "SUBSCRIBE#rate_limit" not in wp.table.written_pks


def test_subscribe_limiter_error_leaves_confirm_and_unsubscribe_alone_6353(wp, monkeypatch):
    """The limiter guards the POST signup only. Confirm and unsubscribe are token-gated
    GETs that never consult it, so a limiter outage must not strand a pending reader."""
    assert wp.call_subscriber(body={"email": SUB_EMAIL}, ip=IP_B)["statusCode"] == 200
    import hashlib

    email_hash = hashlib.sha256(SUB_EMAIL.encode()).hexdigest()
    token = wp.table.store[("USER#matthew#SOURCE#subscribers", f"EMAIL#{email_hash}")]["confirm_token"]

    def boom(*_a, **_kw):
        raise AssertionError("the limiter must not be consulted outside the POST signup")

    monkeypatch.setattr(wp.sub, "_check_subscribe_rate_limit", boom)
    resp = wp.call_subscriber(method="GET", qs={"action": "confirm", "token": token, "h": email_hash[:16]}, ip=IP_B)
    assert resp["statusCode"] == 302 and "confirmed=true" in resp["headers"]["Location"]


# ══════════════════════════════════════════════════════════════════════════════
# Isolation gate — the full sweep touches ONLY sanctioned interactive partitions
# ══════════════════════════════════════════════════════════════════════════════


def test_writes_stay_inside_sanctioned_partitions(wp, monkeypatch):
    """#1438 acceptance criterion 2, made structural: run every write path, then
    prove (a) each site-api pk it wrote is covered by the SEC-01 LeadingKeys
    allowlist parsed from the LIVE role policy (so these writes are exactly what
    the public role could do in prod — nothing more), and (b) no write escaped
    into a real data partition (the only USER#… partitions touched are the two
    sanctioned interactive ones), and (c) S3 writes stay in the two moderated
    generated/ prefixes."""
    from fnmatch import fnmatch

    from test_site_api_write_scope import _site_api_leadingkeys

    wp.seed_live_challenge()
    assert wp.call("/api/experiment_vote", body={"library_id": LIB_ID}, ip=IP_A)[0] == 200
    assert wp.call("/api/challenge_vote", body={"catalog_id": CATALOG_ID}, ip=IP_A)[0] == 200
    assert wp.call("/api/experiment_follow", body={"email": SUB_EMAIL, "library_id": LIB_ID}, ip=IP_A)[0] == 200
    assert wp.call("/api/challenge_follow", body={"email": SUB_EMAIL, "catalog_id": CATALOG_ID}, ip=IP_A)[0] == 200
    from web import site_api_social_challenges as chal

    monkeypatch.setattr(chal, "PUBLIC_CHECKIN_LIVE", True)  # #6087: sweep the door open — it ships shut
    assert wp.call("/api/challenge_checkin", body={"challenge_id": LIVE_CHALLENGE_ID, "completed": True}, ip=IP_A)[0] == 200
    assert wp.call("/api/experiment_suggest", body={"idea": "e2e-test sweep suggestion payload"}, ip=IP_A)[0] == 200
    assert wp.call("/api/predict_week", body={"week_id": wp.week_id, "metric": "weight", "choice": "flat"}, ip=IP_A)[0] == 200
    assert wp.call("/api/nudge", body={"category": "watching"}, ip=IP_A)[0] == 200
    assert wp.call("/api/board_question", body={"question": "e2e-test sweep board question payload"}, ip=IP_A)[0] == 200
    assert wp.call("/api/submit_finding", body={"metric_a": "a", "metric_b": "b", "finding": "e2e-test sweep finding"}, ip=IP_A)[0] == 200

    site_api_pks = set(wp.table.written_pks)

    # (a) Every site-api write is inside the role's LeadingKeys scope.
    patterns = _site_api_leadingkeys()
    uncovered = sorted(pk for pk in site_api_pks if not any(fnmatch(pk, p) for p in patterns))
    assert not uncovered, f"E2E write escaped the SEC-01 LeadingKeys allowlist: {uncovered}"

    # The subscriber lambda (own role) — run its lifecycle too, then check (b)+(c).
    assert wp.call_subscriber(body={"email": SUB_EMAIL})["statusCode"] == 200
    subscriber_pks = set(wp.table.written_pks) - site_api_pks
    assert subscriber_pks <= {"USER#matthew#SOURCE#subscribers", "SUBSCRIBE#rate_limit"}

    # (b) No stray keys: the only USER#… partitions ANY write path touched are the
    # two sanctioned interactive ones (+ the subscriber lambda's own) — reader/experiment data partitions
    # (whoop, nutrition, chronicle, …) are untouchable from this surface.
    # #6087: USER#matthew#SOURCE#challenges left this set — a reader's check-in is CHALLENGE_CHECKINS#.
    sanctioned_user_partitions = {
        "USER#matthew#SOURCE#experiment_suggestions",
        "USER#matthew#SOURCE#subscribers",
    }
    user_pks = {pk for pk in wp.table.written_pks if pk.startswith("USER#")}
    assert user_pks <= sanctioned_user_partitions, f"write path escaped into a data partition: {user_pks - sanctioned_user_partitions}"

    # (c) S3 writes: only the two moderated capture prefixes (#3559: reader_input/, never the public generated/).
    assert all(k.startswith(("reader_input/findings/", "reader_input/board_questions/")) for k in wp.s3.put_keys), wp.s3.put_keys


# ══════════════════════════════════════════════════════════════════════════════
# #4189 — the morning note: POST owner write → MORNING_NOTE#<PT day> → GET Tier-1 read
# ══════════════════════════════════════════════════════════════════════════════
# Every case runs the WIRE: a Function-URL envelope → lambda_handler → the real route
# table → the real handler → E2ETable, whose put_item refuses a conditional put on an
# existing key (fixture = wire). The frozen clock is 2026-07-15 05:34 PT — a real
# 05:xx morning. Three mutation controls are named in the PR: the ConditionExpression,
# the owner-token check and the residue refusal each removed → the test named fails.

NOTE_PATH = "/api/morning_note"
NOTE_PK = "USER#matthew#SOURCE#morning_note"
NOTE_SECRET = "e2e-morning-note-secret"
NOTE_WORDS = {"sleep_word": "heavy", "body_word": "stiff", "mood_word": "steady", "felt_recovered": False}


def _note_today(wp) -> str:
    return wp.social.datetime.now(wp.social.PT).strftime("%Y-%m-%d")


def _note_token(wp, day=None) -> str:
    from content.ritual_link import sign_morning_note_token

    return sign_morning_note_token(NOTE_SECRET, day or _note_today(wp))


def _arm_owner(wp, monkeypatch):
    monkeypatch.setattr(wp.social, "_get_ritual_token_secret", lambda: NOTE_SECRET)


def _note_rows(wp) -> dict:
    return {sk: it for (pk, sk), it in wp.table.store.items() if pk == NOTE_PK}


def _owner_body(wp, **over) -> dict:
    return {**NOTE_WORDS, "token": _note_token(wp), **over}


def test_morning_note_owner_write_lands_one_row_and_the_get_serves_it_tier_1(wp, monkeypatch):
    _arm_owner(wp, monkeypatch)
    today = _note_today(wp)
    assert today == "2026-07-15", "the frozen clock is a 05:34 PT morning"

    status, body = wp.call(NOTE_PATH, body=_owner_body(wp))
    assert status == 200 and body["ok"] is True and body["replaced"] is False and body["date"] == today
    rows = _note_rows(wp)
    assert list(rows) == [f"MORNING_NOTE#{today}"]
    row = rows[f"MORNING_NOTE#{today}"]
    assert {k: row[k] for k in NOTE_WORDS} == NOTE_WORDS
    assert row["date"] == today and row["tier"] == 1 and row["source"] == "site_api_morning_note" and "replaced" not in row
    assert row["written_at"].startswith("2026-07-15T12:34:56"), "the UTC instant of the write, a field"
    assert "token" not in row and "ip_hash" not in row, "the token is a permission, never stored"

    # The public read, Tier 1: the words and the day.
    status, served = wp.call(NOTE_PATH, method="GET")
    assert status == 200 and served["state"] == "served" and served["date"] == today
    assert {k: served[k] for k in NOTE_WORDS} == NOTE_WORDS and served["written_at"] == row["written_at"]
    assert "notes" not in served
    status, week = wp.call(NOTE_PATH, method="GET", qs={"days": "7"})
    assert status == 200 and week["days_searched"] == 7 and [n["date"] for n in week["notes"]] == [today]


def test_morning_note_a_second_write_the_same_day_is_refused_unless_replace_is_explicit(wp, monkeypatch):
    """One note per Pacific day. MUTATION CONTROL: drop the ConditionExpression from the
    put_item → the second write overwrites `heavy` with `light` → this test fails."""
    _arm_owner(wp, monkeypatch)
    today = _note_today(wp)
    assert wp.call(NOTE_PATH, body=_owner_body(wp))[0] == 200
    status, body = wp.call(NOTE_PATH, body=_owner_body(wp, sleep_word="light"))
    assert status == 409 and today in body["error"] and body.get("date") == today
    rows = _note_rows(wp)
    assert len(rows) == 1 and rows[f"MORNING_NOTE#{today}"]["sleep_word"] == "heavy", "the first note stands"

    status, body = wp.call(NOTE_PATH, body=_owner_body(wp, sleep_word="light", replace=True))
    assert status == 200 and body["replaced"] is True
    rows = _note_rows(wp)
    assert len(rows) == 1 and rows[f"MORNING_NOTE#{today}"]["sleep_word"] == "light" and rows[f"MORNING_NOTE#{today}"]["replaced"] is True
    assert wp.call(NOTE_PATH, body=_owner_body(wp, replace="yes"))[0] == 400, "replace is a bool, not a word"


def test_morning_note_an_anonymous_or_wrong_day_token_is_refused_with_no_write(wp, monkeypatch):
    """The owner check. MUTATION CONTROL: remove the verify_morning_note_token branch → an
    anonymous POST lands a row → this test fails."""
    _arm_owner(wp, monkeypatch)
    body = dict(NOTE_WORDS)
    for bad in (
        body,
        {**body, "token": ""},
        {**body, "token": "f" * 32},
        {**body, "token": _note_token(wp, "2026-07-14")},
        {**body, "token": 7},
    ):
        status, resp = wp.call(NOTE_PATH, body=bad)
        assert status == 403, (bad, status, resp)
    assert _note_rows(wp) == {}
    # And a ritual tap token for today does not double as the owner's note token.
    from content.ritual_link import sign_ritual_token

    status, _ = wp.call(NOTE_PATH, body={**body, "token": sign_ritual_token(NOTE_SECRET, _note_today(wp), "connection", 3)})
    assert status == 403 and _note_rows(wp) == {}


def test_morning_note_tool_call_residue_in_a_word_is_refused_by_the_residue_guard(wp, monkeypatch):
    """#4190's refusal, BEFORE storage and BEFORE the shape regex. MUTATION CONTROL: remove the
    has_tool_call_residue branch → the letters regex still 400s, but with ITS reason → the
    message assertion fails (the guard's own reason is what proves the guard, not the status)."""
    _arm_owner(wp, monkeypatch)
    for field in ("sleep_word", "body_word", "mood_word"):
        status, body = wp.call(NOTE_PATH, body=_owner_body(wp, **{field: 'heavy</parameter><parameter name="x">'}))
        assert status == 400 and "residue" in body["error"] and body["field"] == field and body["fragment"] == "</parameter>", (field, body)
    assert _note_rows(wp) == {}


def test_morning_note_a_blocked_vice_word_is_refused_with_no_write(wp, monkeypatch):
    _arm_owner(wp, monkeypatch)
    monkeypatch.setattr(wp.social, "_is_blocked_vice", lambda text: "forbidden" in (text or ""))
    status, body = wp.call(NOTE_PATH, body=_owner_body(wp, mood_word="forbidden"))
    assert status == 400 and _note_rows(wp) == {}


@pytest.mark.parametrize(
    "over",
    [
        {"sleep_word": 999},
        {"sleep_word": ""},
        {"sleep_word": "x" * 25},
        {"body_word": "http://x.y"},
        {"body_word": "tired 2"},
        {"mood_word": ["ok"]},
        {"mood_word": "fine."},
        {"felt_recovered": "yes"},
        {"felt_recovered": 1},
        {"felt_recovered": None},
        {"date": "2026-07-14"},
        {"date": "2026-07-16"},
    ],
)
def test_morning_note_every_field_is_validated_raw_and_a_bad_one_is_a_400_with_no_write(wp, monkeypatch, over):
    _arm_owner(wp, monkeypatch)
    status, body = wp.call(NOTE_PATH, body=_owner_body(wp, **over))
    assert status == 400, (over, status, body)
    assert _note_rows(wp) == {}


def test_morning_note_words_are_whitespace_normalised_and_hyphens_and_spaces_pass(wp, monkeypatch):
    _arm_owner(wp, monkeypatch)
    status, body = wp.call(NOTE_PATH, body=_owner_body(wp, sleep_word="  well  rested ", body_word="not-bad", mood_word="Quietly hopeful"))
    assert status == 200, body
    row = _note_rows(wp)[f"MORNING_NOTE#{_note_today(wp)}"]
    assert (row["sleep_word"], row["body_word"], row["mood_word"]) == ("well rested", "not-bad", "Quietly hopeful")


def test_morning_note_get_with_no_row_is_absent_never_a_default(wp):
    status, body = wp.call(NOTE_PATH, method="GET")
    assert status == 200
    assert {k: body.get(k) for k in ("state", "reason", "days_searched", "as_of")} == {
        "state": "absent",
        "reason": "no note yet",
        "days_searched": 14,
        "as_of": "2026-07-15",
    }
    assert not any(k in body for k in NOTE_WORDS), "absence carries no default word"
    assert wp.call(NOTE_PATH, method="GET", qs={"days": "abc"})[0] == 400
    assert wp.call(NOTE_PATH, method="GET", qs={"days": "99"})[0] == 400
    assert wp.call(NOTE_PATH, method="GET", qs={"days": "0"})[0] == 400


def test_morning_note_get_serves_presence_only_for_a_presence_tier_row(wp):
    """The stored tier is honoured by the read: a re-ruling to presence-only is a data change."""
    wp.table.seed(
        {
            "pk": NOTE_PK,
            "sk": "MORNING_NOTE#2026-07-14",
            "date": "2026-07-14",
            **NOTE_WORDS,
            "written_at": "2026-07-14T12:30:00+00:00",
            "tier": 2,
            "source": "site_api_morning_note",
        }
    )
    status, body = wp.call(NOTE_PATH, method="GET")
    assert status == 200 and body["state"] == "present" and body["date"] == "2026-07-14"
    assert not any(k in body for k in NOTE_WORDS), body


def test_morning_note_get_is_newest_first_across_the_window_and_bounded(wp, monkeypatch):
    _arm_owner(wp, monkeypatch)
    wp.table.seed(
        {
            "pk": NOTE_PK,
            "sk": "MORNING_NOTE#2026-07-13",
            "date": "2026-07-13",
            **NOTE_WORDS,
            "written_at": "2026-07-13T12:00:00+00:00",
            "tier": 1,
        }
    )
    wp.table.seed(
        {
            "pk": NOTE_PK,
            "sk": "MORNING_NOTE#2026-06-01",
            "date": "2026-06-01",
            **NOTE_WORDS,
            "written_at": "2026-06-01T12:00:00+00:00",
            "tier": 1,
        }
    )
    assert wp.call(NOTE_PATH, body=_owner_body(wp, sleep_word="light"))[0] == 200
    status, body = wp.call(NOTE_PATH, method="GET", qs={"days": "7"})
    assert status == 200 and body["date"] == "2026-07-15" and body["sleep_word"] == "light"
    assert [n["date"] for n in body["notes"]] == ["2026-07-15", "2026-07-13"], "June 1 is outside the 7-day window"


def test_morning_note_signing_secret_unavailable_fails_closed_503_with_no_write(wp):
    """The harness's boto3 factory has no Secrets Manager — the facade's secret read raises,
    and the door answers 503 before any write (never an unauthenticated accept)."""
    status, body = wp.call(NOTE_PATH, body={**NOTE_WORDS, "token": "f" * 32})
    assert status == 503 and _note_rows(wp) == {}


def test_morning_note_rate_limit_counts_every_attempt_including_refused_ones(wp, monkeypatch):
    """A token guess costs a slot: the limiter runs before the owner check."""
    _arm_owner(wp, monkeypatch)
    statuses = [wp.call(NOTE_PATH, body={**NOTE_WORDS, "token": "0" * 32}, ip=IP_C)[0] for _ in range(11)]
    assert statuses[:10] == [403] * 10 and statuses[10] == 429, statuses
    assert _note_rows(wp) == {}
    # A different reader is not affected.
    assert wp.call(NOTE_PATH, body=_owner_body(wp), ip=IP_B)[0] == 200


def test_morning_note_get_is_not_a_write_and_post_only_verbs_are_refused(wp, monkeypatch):
    _arm_owner(wp, monkeypatch)
    before = list(wp.table.written_pks)
    wp.call(NOTE_PATH, method="GET")
    assert wp.table.written_pks == before, "a GET writes nothing (not even a rate counter)"
    resp = wp.api.lambda_handler(wp.event(NOTE_PATH, "PUT", NOTE_WORDS), None)
    assert resp["statusCode"] == 405


def test_morning_note_the_write_partition_is_the_read_partition_and_is_in_the_role_scope():
    """Derivation guard: the pk literal inside the door's put_item (the orphan test's
    requirement) and `coach.morning_note.MORNING_NOTE_PK` (every reader's spelling) are one
    string, and the SEC-01 LeadingKeys allowlist covers it."""
    import ast
    import pathlib
    from fnmatch import fnmatch

    from coach import morning_note as mn
    from test_site_api_write_scope import _site_api_leadingkeys

    src = (pathlib.Path(__file__).resolve().parents[1] / "lambdas" / "web" / "site_api_social_note.py").read_text(encoding="utf-8")
    literals = {
        n.value
        for n in ast.walk(ast.parse(src))
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.startswith("USER#") and "SOURCE#" in n.value
    }
    assert literals == {mn.MORNING_NOTE_PK} == {NOTE_PK}
    assert any(fnmatch(NOTE_PK, p) for p in _site_api_leadingkeys()), "cdk/stacks/role_policies_serve.py must carry the LeadingKey"
