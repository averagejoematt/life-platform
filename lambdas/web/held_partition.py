"""held_partition.py — a route's partition read answered from the rows this request already read whole (#6271).

THE DUPLICATE. An uncached ``/api/edition`` read every coach's ``PREDICTION#`` rows twice: once WHOLE, by the complete
publication snapshot (``web.publication_snapshot``: the complete taint and the public call-id map), and once PROJECTED,
by the record sweep (``web.site_api_coach_ledger._query_partition`` via ``site_api_calls.read``) — the same stored rows,
deserialised twice, on a Lambda whose uncached cost is that deserialisation.

THE ANSWER. ``table_for`` hands ``_query_partition`` a ``PublicationTable`` over ``HeldPartition`` — an in-memory
stand-in for the raw table that answers ONE partition's ``begins_with`` query from the snapshot's rows, evaluating the
query the way DynamoDB does (key order, ``ScanIndexForward``, ``Limit``, ``ExclusiveStartKey``/``LastEvaluatedKey``,
a top-level ``ProjectionExpression``). Everything above it is the production read path, unchanged: the narrative gate's
projection, the call publication policy's widen / filter / narrow and its ``Limit`` fill, ``gate_item`` and its per-
request taint, ``public_call_id.remember_read``, Decimal -> float. Every other call (the policy's reference lookups)
goes to the real raw table.

ONLY THE SAME ROWS. Rows stand in for a query only when the snapshot read that partition whole and successfully IN THIS
REQUEST (``publication_snapshot.request_rows``) from the very raw table the route's handle wraps — never a held read up
to its TTL old, never another table's. Otherwise ``table_for`` returns None and the route queries the table as before;
a query shape this stand-in does not evaluate raises ``Unsupported`` and the route queries the table as before. The
snapshot's own read is never bounded, sampled or projected: its completeness is the #6111 guarantee.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger("site_api")

#: The query parameters ``HeldPartition.query`` evaluates; any other (a filter, a count) is not served from held rows.
_EVALUATED = frozenset(
    {"KeyConditionExpression", "ScanIndexForward", "Limit", "ProjectionExpression", "ExpressionAttributeNames", "ExclusiveStartKey"}
)


class Unsupported(LookupError):
    """A query this stand-in does not evaluate exactly — the caller queries the real table instead."""


def _key_condition(kce: Any) -> tuple:
    """``(pk, sk_prefix)`` of a boto3 ``Key("pk").eq(..) & Key("sk").begins_with(..)`` condition, else ``Unsupported``."""
    found: dict = {}

    def walk(c: Any) -> None:
        get_expr = getattr(c, "get_expression", None)
        if get_expr is None:
            raise Unsupported("a key condition that is not a boto3 condition")
        expr = get_expr()
        op, values = expr.get("operator"), list(expr.get("values") or ())
        if op == "AND":
            for v in values:
                walk(v)
            return
        name = getattr(values[0], "name", None) if values else None
        if op == "=" and name == "pk" and len(values) == 2:
            found["pk"] = values[1]
        elif op == "begins_with" and name == "sk" and len(values) == 2:
            found["sk"] = values[1]
        else:
            raise Unsupported(f"key condition {op} on {name}")

    walk(kce)
    if set(found) != {"pk", "sk"}:
        raise Unsupported("a key condition without both the partition and a sort-key prefix")
    return found["pk"], found["sk"]


def _projected(proj: Any, names: dict) -> Optional[tuple]:
    """The top-level attribute names a ``ProjectionExpression`` keeps (None: no projection — the whole row)."""
    if not proj:
        return None
    out = []
    for tok in str(proj).split(","):
        tok = tok.strip()
        if not tok or "." in tok or "[" in tok:
            raise Unsupported(f"projection token {tok!r}")
        if tok.startswith("#") and tok not in names:
            raise Unsupported(f"projection alias {tok!r} has no name")
        out.append(names.get(tok, tok))
    return tuple(out)


class HeldPartition:
    """The raw table, except that a query of ``pk``/``prefix`` is answered from ``rows`` (that query's complete result,
    in ascending key order) exactly as DynamoDB would answer it. Every other attribute is the raw table's."""

    def __init__(self, raw: Any, pk: str, prefix: str, rows: list):
        self._raw = raw
        self._pk = pk
        self._prefix = prefix
        self._rows = sorted(rows, key=lambda r: str(r.get("sk") or ""))  # DynamoDB's order: UTF-8 bytes = code points

    def __getattr__(self, name: str) -> Any:
        if name == "_raw":  # not yet set (copy/pickle): never recurse
            raise AttributeError(name)
        return getattr(self._raw, name)

    def query(self, **kwargs: Any) -> dict:
        extra = set(kwargs) - _EVALUATED
        if extra:
            raise Unsupported(f"query parameters {sorted(extra)}")
        pk, prefix = _key_condition(kwargs.get("KeyConditionExpression"))
        if pk != self._pk or prefix != self._prefix:
            raise Unsupported(f"a query of {pk}/{prefix} against held {self._pk}/{self._prefix}")
        keep = _projected(kwargs.get("ProjectionExpression"), dict(kwargs.get("ExpressionAttributeNames") or {}))
        rows = self._rows if kwargs.get("ScanIndexForward", True) else self._rows[::-1]
        start = kwargs.get("ExclusiveStartKey")
        if start:
            sk = str(start.get("sk") or "")
            forward = kwargs.get("ScanIndexForward", True)
            rows = [r for r in rows if (str(r.get("sk") or "") > sk if forward else str(r.get("sk") or "") < sk)]
        limit = kwargs.get("Limit")
        page = rows[: int(limit)] if limit else rows
        items = [r if keep is None else {k: r[k] for k in keep if k in r} for r in page]
        out: dict = {"Items": items, "Count": len(items), "ScannedCount": len(items)}
        if limit and len(rows) > len(page) and page:
            out["LastEvaluatedKey"] = {"pk": self._pk, "sk": page[-1].get("sk")}
        return out


def table_for(table: Any, pk: str, sk_prefix: str) -> Any:
    """A ``PublicationTable`` over ``HeldPartition`` for a read of ``pk``/``sk_prefix`` through ``table`` (the Site API's
    publication handle) — or None, when this request's snapshot did not read that partition whole from ``table``'s own
    raw table (the caller then queries ``table``, exactly as before)."""
    from web import narrative_publication as NPub, publication_snapshot

    if not isinstance(table, NPub.PublicationTable):
        return None
    held = publication_snapshot.request_rows(pk, sk_prefix)
    if held is None or held[0] is not table.wrapped:
        return None
    table._note_read()  # the request's table is the real one (web.public_call_id reads it), never the stand-in
    return NPub.PublicationTable(HeldPartition(table.wrapped, pk, sk_prefix, held[1]), strict=table._npg_strict)


def first_page(pk: str, sk_prefix: str, kwargs: dict, table: Any) -> tuple:
    """``(handle, response)``: the first page of ``table.query(**kwargs)`` and the handle its later pages are read
    through — answered from this request's whole read of ``pk`` when the snapshot keeps ``sk_prefix``'s rows.

    The partition's whole read is made here, now (``publication_snapshot.ensure``: a no-op when it is held within its
    TTL or already read in this request), rather than at the wire, where every Site API response makes it anyway
    (``narrative_publication.annotate`` -> ``publication_snapshot.complete``). A partition held from an earlier request
    is not re-read for this: the route then queries ``table`` as before."""
    from web import narrative_publication as NPub, publication_snapshot

    snap = publication_snapshot
    if isinstance(table, NPub.PublicationTable) and snap.active() and sk_prefix in snap.CALL_ROW_PREFIXES and pk in snap.partitions():
        snap.ensure([pk])
        held = table_for(table, pk, sk_prefix)
        if held is not None:
            try:
                return held, held.query(**kwargs)
            except Unsupported as e:
                logger.warning("[held_partition] %s/%s queried directly: %s", pk, sk_prefix, e)
    return table, table.query(**kwargs)
