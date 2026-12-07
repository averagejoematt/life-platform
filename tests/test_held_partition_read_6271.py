"""tests/test_held_partition_read_6271.py — an uncached /api/edition reads each coach's PREDICTION# rows once (#6271).

Measured 2026-12-06 (live data, read-only, every AWS call tallied): an uncached /api/edition issued 124 DynamoDB queries
— the complete publication snapshot's WHOLE read of every coach partition (``web.publication_snapshot``) and, for the
record and the settled calls, a second PROJECTED read of the same eight ``PREDICTION#`` partitions
(``site_api_calls.read`` -> ``site_api_coach_ledger._query_partition``). ``web.held_partition`` answers the second from
the first when — and only when — the snapshot read that partition whole in the same request. What this file holds:

  * EQUIVALENCE: the rows the route gets from held rows are the rows the direct query gives — after the narrative gate's
    projection, the call publication policy (a non-public call omitted), ``gate_item`` (provenance removed, a withheld
    call's words tainted for the wire), newest first, Decimal -> float — and the request's taint is the same;
  * the stand-in evaluates a query exactly as the fake DynamoDB below does (order, Limit, paging, projection), including
    the policy's Limit fill over a private row;
  * FALLBACK: no snapshot, a partition held from an EARLIER request, a failed whole read, another table, an unsupported
    query shape — each queries the table exactly as before;
  * FAIL CLOSED, unchanged: a partition that cannot be read still raises at the route, and the complete taint still
    refuses when a partition has no good read.

Synthetic rows only: invented coaches, claims and ids.
"""

from __future__ import annotations

import os
import sys
from decimal import Decimal

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _k, _v in {"TABLE_NAME": "life-platform", "S3_BUCKET": "matthew-life-platform", "AWS_REGION": "us-west-2"}.items():
    os.environ.setdefault(_k, _v)
if os.path.join(ROOT, "lambdas") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "lambdas"))

from boto3.dynamodb.conditions import Key  # noqa: E402
from common import narrative_provenance as NP  # noqa: E402
from web import (  # noqa: E402
    call_publication,
    held_partition as HP,
    narrative_publication as NPub,
    public_call_id,
    publication_snapshot as PS,
    site_api_coach_ledger as L,
)

ALPHA, BETA, DOCKET = "COACH#alpha_coach", "COACH#beta_coach", PS.DOCKET_PK
FILED = "2026-12-01T09:00:00+00:00"
PUBLIC_RECORD = {"v": NP.SCHEMA_VERSION, "families": ["apple_health"], "producer": "synthetic", "stamped_at": FILED}
PUBLIC_CLAIM = "Daily walking counts will climb past a modest line by the end of the coming test week."
UNRECORDED_CLAIM = "Average walking counts will settle above a gentle line before the synthetic month closes out."
PRIVATE_CLAIM = "The subject will log nine quiet hours across the stated testing fortnight without a single break."


def _call(day: int, slug: str, claim: str, *, verdict: str = "gradeable", metric: str = "steps", record=None) -> dict:
    pid = f"pred_202612{day:02d}_synthetic_{slug}"
    row = {
        "sk": f"PREDICTION#{pid}",
        "prediction_id": pid,
        "created_at": f"2026-12-{day:02d}T09:00:00.{day:06d}+00:00",
        "cycle": "17",
        "status": "resolved",
        "outcome": "correct",
        "confidence": Decimal("0.7"),
        "filing": {"verdict": verdict},
        "evaluation": {"metric": metric, "threshold": Decimal("8000")},
        "claim_natural": claim,
        "not_projected": "a stored attribute the predictions projection never asks for",
    }
    if record is not None:
        row[NP.PROVENANCE_KEY] = record
    return row


def _rows() -> list:
    return [
        (ALPHA, _call(2, "walking_line", PUBLIC_CLAIM, record=PUBLIC_RECORD)),  # public, publishable words
        (ALPHA, _call(3, "walking_settle", UNRECORDED_CLAIM)),  # public call, words withheld at the wire (tainted)
        (ALPHA, _call(4, "quiet_hours", PRIVATE_CLAIM, verdict="observation", metric="sleep_duration_hours")),  # not public
        (ALPHA, _call(1, "walking_first", PUBLIC_CLAIM + " Again.", record=PUBLIC_RECORD)),
        (ALPHA, {"sk": "COMMITMENT#commit_20261201_synthetic", "created_at": FILED, "commitment_natural": "Synthetic ask words."}),
        (ALPHA, {"sk": "LEARNING#l_20261201_synthetic", "created_at": FILED, "text": "A synthetic learning."}),
        (BETA, _call(5, "beta_walking", PUBLIC_CLAIM + " Beta.", record=PUBLIC_RECORD)),
    ]


class _Dynamo:
    """A faithful-enough DynamoDB table over in-memory rows: ``pk = x AND begins_with(sk, y)``, key order,
    ``ScanIndexForward``, ``Limit`` with ``LastEvaluatedKey``/``ExclusiveStartKey``, a ``ProjectionExpression`` of
    (aliased) top-level names, ``get_item``. Written independently of ``HeldPartition``; every query recorded."""

    def __init__(self, rows, fail_pk=None):
        self.rows, self.fail_pk, self.queries = rows, fail_pk, []

    def query(self, **kw):
        cond = kw["KeyConditionExpression"].get_expression()["values"]
        pk = cond[0].get_expression()["values"][1]
        prefix = cond[1].get_expression()["values"][1]
        self.queries.append((pk, prefix, "ProjectionExpression" in kw))
        if pk == self.fail_pk:
            raise RuntimeError("ProvisionedThroughputExceededException")
        rows = sorted((dict(r, pk=p) for p, r in self.rows if p == pk and r["sk"].startswith(prefix)), key=lambda r: r["sk"])
        if kw.get("ScanIndexForward") is False:
            rows.reverse()
        esk = kw.get("ExclusiveStartKey")
        if esk:
            idx = [r["sk"] for r in rows].index(esk["sk"])
            rows = rows[idx + 1 :]
        limit = kw.get("Limit")
        page, more = (rows[:limit], len(rows) > limit) if limit else (rows, False)
        if "ProjectionExpression" in kw:
            names = kw.get("ExpressionAttributeNames") or {}
            keep = [names.get(t.strip(), t.strip()) for t in kw["ProjectionExpression"].split(",")]
            page = [{k: r[k] for k in keep if k in r} for r in page]
        out = {"Items": page, "Count": len(page), "ScannedCount": len(page)}
        if more:
            out["LastEvaluatedKey"] = {"pk": pk, "sk": page[-1]["sk"]}
        return out

    def get_item(self, Key, **kw):
        hit = [dict(r, pk=p) for p, r in self.rows if p == Key["pk"] and r["sk"] == Key["sk"]]
        return {"Item": hit[0]} if hit else {}


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(PS, "partitions", lambda: (ALPHA, BETA, DOCKET))
    call_publication._LOOKUP_CACHE.clear()
    public_call_id.reset()
    PS.reset()
    NPub.begin_request()
    yield
    PS.reset()
    public_call_id.reset()
    NPub.begin_request()


def _open(table, *, snapshot: bool = True) -> None:
    """One Site API request's publication state, as ``site_api_lambda.publication_begin`` opens it."""
    NPub.begin_request()
    PS.begin_request(table if snapshot else None)


def _route_read(table, pk=ALPHA, projection=L._PREDICTION_PROJECTION_FIELDS, paginate=False):
    """The route's read and what it left in the request: (rows, this request's taint, served/withheld counts)."""
    rows = L._query_partition(pk, "PREDICTION#", projection, paginate, _g={"table": table})
    taint = (frozenset(NPub._TAINT_EXACT), frozenset(NPub._TAINT_SHINGLES))
    return rows, taint, (NPub._STATE["served"], NPub._STATE["withheld"])


def _direct(rows, **kw):
    raw = _Dynamo(rows)
    _open(NPub.wrap(raw), snapshot=False)
    return _route_read(NPub.wrap(raw), **kw), raw


def _held(rows, **kw):
    raw = _Dynamo(rows)
    pub = NPub.wrap(raw)
    _open(pub)
    got = _route_read(pub, **kw)
    PS.complete()  # the wire's complete taint, as every Site API response makes it (no second read of a held partition)
    return got, raw


@pytest.mark.parametrize("projection", [L._PREDICTION_PROJECTION_FIELDS, None])
def test_the_route_gets_the_same_rows_and_taint_from_held_rows_as_from_its_own_query(fresh, projection):
    (direct, d_taint, d_counts), d_raw = _direct(_rows(), projection=projection)
    PS.reset()
    public_call_id.reset()
    (held, h_taint, h_counts), h_raw = _held(_rows(), projection=projection)

    assert (ALPHA, "PREDICTION#", projection is not None) in d_raw.queries
    assert [q for q in h_raw.queries if q[0] == ALPHA and q[1] == "PREDICTION#"] == [
        (ALPHA, "PREDICTION#", False)
    ], "the partition's PREDICTION# rows are read ONCE — whole, by the snapshot — and the route's query is answered from them"
    assert held == direct
    assert h_taint == d_taint and h_counts == d_counts
    # what the gate did, pinned so the equivalence is not vacuous
    sks = [r["sk"] for r in held]
    assert sks == sorted(sks, reverse=True), "newest first"
    assert not any("quiet_hours" in s for s in sks), "the non-public call is omitted"
    assert len(held) == 3
    assert all(NP.PROVENANCE_KEY not in r for r in held), "the provenance record never reaches a handler"
    assert all(isinstance(r["confidence"], float) for r in held), "Decimal -> float"
    assert ("not_projected" in held[0]) is (projection is None)
    assert NPub.is_tainted(UNRECORDED_CLAIM) and not NPub.is_tainted(PUBLIC_CLAIM)
    assert d_taint[0], "the unrecorded call's words were tainted for the wire on both paths"


def test_the_public_call_ids_the_route_registers_are_the_same(fresh):
    _direct(_rows())
    direct = dict(public_call_id._PUBLIC)
    PS.reset()
    public_call_id.reset()
    _held(_rows())
    assert public_call_id._PUBLIC == direct and direct


def test_the_stand_in_answers_every_query_shape_as_dynamodb_does():
    rows = _rows()
    raw = _Dynamo(rows)
    held = HP.HeldPartition(raw, ALPHA, "PREDICTION#", [dict(r, pk=p) for p, r in rows if p == ALPHA and r["sk"].startswith("PREDICTION#")])
    kce = Key("pk").eq(ALPHA) & Key("sk").begins_with("PREDICTION#")
    names = {"#f0": "status", "#f1": "sk", "#f2": "evaluation"}
    for forward in (True, False):
        for limit in (None, 1, 2, 3, 4, 10):
            kw: dict = {"KeyConditionExpression": kce, "ScanIndexForward": forward}
            if limit:
                kw["Limit"] = limit
            for proj in (None, "#f0, #f1, #f2"):
                k2 = dict(kw, **({"ProjectionExpression": proj, "ExpressionAttributeNames": names} if proj else {}))
                pages_h, pages_d, esk = [], [], None
                while True:
                    a = held.query(**(dict(k2, ExclusiveStartKey=esk) if esk else k2))
                    b = raw.query(**(dict(k2, ExclusiveStartKey=esk) if esk else k2))
                    assert a == b, (forward, limit, proj)
                    pages_h.append(a["Items"])
                    pages_d.append(b["Items"])
                    esk = a.get("LastEvaluatedKey")
                    if not esk:
                        break
                assert pages_h == pages_d


def test_the_policys_limit_fill_over_a_private_row_is_the_same():
    rows = _rows()
    raw = _Dynamo(rows)
    held = HP.HeldPartition(raw, ALPHA, "PREDICTION#", [dict(r, pk=p) for p, r in rows if p == ALPHA and r["sk"].startswith("PREDICTION#")])
    kce = Key("pk").eq(ALPHA) & Key("sk").begins_with("PREDICTION#")
    for limit in (1, 2, 3):
        kw = {"KeyConditionExpression": kce, "ScanIndexForward": False, "Limit": limit}
        a = NPub.PublicationTable(held).query(**kw)
        b = NPub.PublicationTable(raw).query(**kw)
        assert a == b
    assert [r["sk"] for r in a["Items"]][0].endswith("walking_settle"), "the private newest call was skipped and filled past"


def test_without_a_snapshot_the_route_queries_the_table(fresh):
    (rows, _t, _c), raw = _direct(_rows())
    assert raw.queries == [(ALPHA, "PREDICTION#", True)], "no snapshot: one projected query, no whole read"
    assert rows


def test_a_partition_held_from_an_earlier_request_is_not_served_the_route_queries(fresh):
    raw = _Dynamo(_rows())
    pub = NPub.wrap(raw)
    _open(pub)
    PS.complete()  # request 1: the whole read
    _open(pub)  # request 2, within the TTL
    n = len(raw.queries)
    rows, _t, _c = _route_read(pub)
    assert raw.queries[n:] == [(ALPHA, "PREDICTION#", True)], "a held read up to TTL_S old never stands in for a query"
    assert PS.request_rows(ALPHA, "PREDICTION#") is None
    assert rows


def test_a_failed_whole_read_falls_back_to_the_query_and_still_fails_closed(fresh):
    raw = _Dynamo(_rows(), fail_pk=ALPHA)
    pub = NPub.wrap(raw)
    _open(pub)
    with pytest.raises(RuntimeError):
        _route_read(pub)  # the snapshot's read failed, so the route queried — and that fails exactly as before
    assert raw.queries[-1] == (ALPHA, "PREDICTION#", True)
    with pytest.raises(PS.SnapshotUnavailable):
        PS.complete()  # the complete taint still refuses a partition with no good read


def test_the_snapshot_of_another_table_is_never_served(fresh):
    other = _Dynamo(_rows())
    _open(NPub.wrap(other))
    PS.ensure([ALPHA])
    assert PS.request_rows(ALPHA, "PREDICTION#") is not None
    mine = _Dynamo(_rows())
    assert HP.table_for(NPub.wrap(mine), ALPHA, "PREDICTION#") is None
    assert HP.table_for(mine, ALPHA, "PREDICTION#") is None, "only a publication handle is answered from held rows"


def test_an_unsupported_query_shape_is_queried_directly(fresh):
    from boto3.dynamodb.conditions import Attr

    raw = _Dynamo(_rows())
    pub = NPub.wrap(raw)
    _open(pub)
    kw = {"KeyConditionExpression": Key("pk").eq(ALPHA) & Key("sk").begins_with("PREDICTION#"), "FilterExpression": Attr("x").eq(1)}
    with pytest.raises(HP.Unsupported):
        HP.HeldPartition(raw, ALPHA, "PREDICTION#", []).query(**kw)
    handle, _resp = HP.first_page(ALPHA, "PREDICTION#", kw, pub)
    assert handle is pub, "the table itself answered"
    assert raw.queries[-1] == (ALPHA, "PREDICTION#", False) and PS.request_rows(ALPHA, "PREDICTION#") is not None


def test_only_the_kept_prefixes_of_snapshot_partitions_are_answered(fresh):
    raw = _Dynamo(_rows() + [("COACH#gamma_coach", _call(6, "gamma", PUBLIC_CLAIM, record=PUBLIC_RECORD))])
    pub = NPub.wrap(raw)
    _open(pub)
    PS.ensure([ALPHA])
    assert PS.request_rows(ALPHA, "LEARNING#") is None, "the snapshot keeps only the call and ask rows"
    assert [r["sk"][:11] for r in PS.request_rows(ALPHA, "COMMITMENT#")[1]] == ["COMMITMENT#"]
    n = len(raw.queries)
    kce = Key("pk").eq("COACH#gamma_coach") & Key("sk").begins_with("PREDICTION#")
    handle, _ = HP.first_page("COACH#gamma_coach", "PREDICTION#", {"KeyConditionExpression": kce}, pub)
    assert handle is pub and raw.queries[n:] == [("COACH#gamma_coach", "PREDICTION#", False)], "not a snapshot partition"
