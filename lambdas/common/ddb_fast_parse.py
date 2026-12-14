"""ddb_fast_parse.py — a DynamoDB ``Query`` page decoded by the C JSON decoder, not botocore's model walk (#6271).

THE COST. Traced end to end in 2026-12 (issue #6271), the Site API's slow routes are CPU-bound, and two thirds of
their CPU is one step: botocore turning each Query response's wire JSON into the typed ``{"S": ...}`` dicts the
``boto3`` resource layer then deserialises. botocore does that by walking the service model for every attribute of
every row in pure Python. The publication gates re-read every coach partition's graded record whole (~3,500
``PREDICTION#`` rows and ~1,300 ``OUTPUT#`` rows) whenever their 900 s cache has expired, which on this low-traffic
function is almost every ``/api/chapters`` and ``/api/edition`` request; that walk is what set their ~3 s p50.

THE FIX. On the DynamoDB JSON protocol the typed dicts botocore builds for ``Items`` ARE the wire JSON, member for
member, with one exception: a binary value (``B`` / ``BS``), which botocore base64-decodes. So a ``before-parse``
handler on the ``Query`` operation decodes the body with ``json.loads`` (C), hands botocore the ``Items`` list as an
already-parsed member, and leaves botocore to parse what remains (``Count``, ``ScannedCount``, ``LastEvaluatedKey``,
``ConsumedCapacity``, a few hundred bytes). boto3's own ``TypeDeserializer`` then runs on those ``Items`` exactly as
before, so a caller receives the same Python values (``Decimal``, ``set``, ``bool`` …) it always did.

FALLS BACK, NEVER GUESSES. The handler does nothing — botocore parses the page itself, as before — when:

  * the response is not a 200 (errors keep botocore's modeled error parsing);
  * the body is not JSON bytes carrying an ``Items`` list (another protocol, a shape this handler does not know);
  * the body carries a binary attribute value (``"B":`` / ``"BS":``) — the one member botocore transforms;
  * the installed botocore never emits ``before-parse`` (it was added in botocore 1.36): the handler is simply never
    called, and ``engaged()`` says so in the cold-start log line.

Registered on ONE client (the Site API's resource client, ``web.site_api_common``), for ``Query`` only.

#5813 — THE MCP. ``plan_next_session``'s stage 1 is CPU-bound on the MCP Lambda (768 MB, under half a vCPU): a read-only
profile on the bundle layout spent about three quarters of its CPU inside DynamoDB calls, and after the ``Query`` pages
the next largest share was ``GetItem``/``BatchGetItem`` on the routine pointers, whose items are large nested maps. So
the same rule covers two more members, each the wire JSON member for member: ``GetItem``'s ``Item`` (one map) and
``BatchGetItem``'s ``Responses`` (table -> list of maps; ``UnprocessedKeys`` stays botocore's). The fallbacks above
hold unchanged for every operation. ``register_session`` installs all of them on the default boto3 session, so every
client the MCP process creates after it — each module builds its own ``boto3.resource("dynamodb")`` at import — carries
them; ``mcp_server`` calls it before importing the package. The Site API's ``register`` stays ``Query``-only.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

logger = logging.getLogger("site_api")

#: The one event this module handles: botocore emits it with the raw response before its own parse.
EVENT = "before-parse.dynamodb.Query"
UNIQUE_ID = "ddb-fast-parse-6271"
#: A binary AttributeValue on the wire (``{"B": "<base64>"}`` / ``{"BS": [...]}``): botocore decodes those, json does not.
_BLOB_RE = re.compile(rb'"BS?"\s*:')
#: Pages decoded here (``fast``) and pages left to botocore (``fallback``), for the tests and the cold-start log line.
STATS: dict = {"fast": 0, "fallback": 0}


def _decode(member: str, kind: type, response_dict: Any, customized_response_dict: Any) -> None:
    """Move a 200 response's ``member`` (of type ``kind``) into ``customized_response_dict`` already decoded, and strip it
    from the body botocore parses. Any doubt — leave the response untouched."""
    if not isinstance(response_dict, dict) or not isinstance(customized_response_dict, dict):
        return
    if response_dict.get("status_code") != 200:
        return
    body = response_dict.get("body")
    if not isinstance(body, (bytes, bytearray)) or f'"{member}"'.encode() not in body:
        STATS["fallback"] += 1
        return
    if _BLOB_RE.search(body):
        STATS["fallback"] += 1
        return
    try:
        doc = json.loads(body)
    except ValueError:
        STATS["fallback"] += 1
        return
    if not isinstance(doc, dict) or not isinstance(doc.get(member), kind):
        STATS["fallback"] += 1
        return
    customized_response_dict[member] = doc.pop(member)
    response_dict["body"] = json.dumps(doc).encode("utf-8")
    STATS["fast"] += 1


def handle_before_parse(response_dict: Any = None, customized_response_dict: Any = None, **_kw: Any) -> None:
    """The ``Query`` (and ``Scan``) handler: a page's ``Items`` list decoded here."""
    _decode("Items", list, response_dict, customized_response_dict)


def handle_get_item(response_dict: Any = None, customized_response_dict: Any = None, **_kw: Any) -> None:
    """The ``GetItem`` handler (#5813): the ``Item`` map decoded here. A miss (no ``Item``) is botocore's, as before."""
    _decode("Item", dict, response_dict, customized_response_dict)


def handle_batch_get_item(response_dict: Any = None, customized_response_dict: Any = None, **_kw: Any) -> None:
    """The ``BatchGetItem`` handler (#5813): ``Responses`` (table -> rows) decoded here; ``UnprocessedKeys`` is botocore's."""
    _decode("Responses", dict, response_dict, customized_response_dict)


#: #5813: DynamoDB API calls made by clients created after `register_session` (counted at ``before-call``, once per call
#: whatever its retries) — the per-call count `mcp.plan_call_scope` logs on every plan call (`plan_timing`).
CALLS: dict = {"dynamodb": 0}


def count_call(**_kw: Any) -> None:
    CALLS["dynamodb"] += 1


#: #5813: every operation the MCP process decodes here — event -> (handler, unique id).
SESSION_HANDLERS: dict = {
    EVENT: (handle_before_parse, UNIQUE_ID),
    "before-parse.dynamodb.Scan": (handle_before_parse, "ddb-fast-parse-scan-5813"),
    "before-parse.dynamodb.GetItem": (handle_get_item, "ddb-fast-parse-getitem-5813"),
    "before-parse.dynamodb.BatchGetItem": (handle_batch_get_item, "ddb-fast-parse-batchget-5813"),
}


def register(target: Any) -> bool:
    """Register the handler on ``target`` — a DynamoDB resource (its ``meta.client``) or a client. Idempotent; never
    raises — a target that cannot take it (a test double, another library) parses every page itself, as before. True
    when registered."""
    try:
        client = getattr(target.meta, "client", None) or target
        client.meta.events.register(EVENT, handle_before_parse, unique_id=UNIQUE_ID)
        return True
    except Exception as e:  # noqa: BLE001 — a speed-up that cannot be installed is not a failure
        logger.warning(f"[ddb_fast_parse] not registered ({type(e).__name__}) — botocore parses every page")
        return False


def register_session(session: Any = None) -> bool:
    """#5813: register every ``SESSION_HANDLERS`` entry, and the ``CALLS`` counter, on ``session`` (default: boto3's
    default session, created if absent), so every client created FROM it afterwards carries them. A client created earlier does not — call this
    before the modules that build their clients at import. Idempotent; never raises. True when registered."""
    try:
        if session is None:
            import boto3

            if boto3.DEFAULT_SESSION is None:
                boto3.setup_default_session()
            session = boto3.DEFAULT_SESSION
        events = session.events
        for event, (handler, unique_id) in SESSION_HANDLERS.items():
            events.register(event, handler, unique_id=unique_id)
        events.register("before-call.dynamodb", count_call, unique_id="ddb-call-count-5813")
        return True
    except Exception as e:  # noqa: BLE001 — a speed-up that cannot be installed is not a failure
        logger.warning(f"[ddb_fast_parse] session handlers not registered ({type(e).__name__}) — botocore parses every response")
        return False


def engaged() -> bool:
    """True when the installed botocore emits ``before-parse`` (1.36+), i.e. the handler will actually run."""
    try:
        import botocore

        major, minor = (int(x) for x in botocore.__version__.split(".")[:2])
        return (major, minor) >= (1, 36)
    except Exception:  # noqa: BLE001
        return False
