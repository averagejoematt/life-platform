#!/usr/bin/env python3
"""scripts/verify_structured_prepublication.py — section 9, condition 3, verified BEFORE ``PUBLIC_LIVE`` (#6395/#6408).

THE CIRCLE IT BREAKS. ``docs/PREDICTIONS_METHOD_V2.md`` section 9 asks for "one sealed answer released, with its
commitment verified from the public payload" before the owner turns ``structured_prediction_policy.PUBLIC_LIVE`` on
(owner decision 7, 2026-12-11). The public payload is only served once ``PUBLIC_LIVE`` is on. This command builds that
payload anyway, in THIS process only, from the stored rows, read-only:

  1. ``PUBLIC_LIVE`` is set True on the imported module object (never in a file, never in SSM or DynamoDB);
  2. ``GET /api/calibration`` is served by the Site API's own ``lambda_handler`` (the real route: the publication read
     door, ``site_api_structured.with_method_2``, the JSON encoding the wire carries);
  3. its ``method_2`` block goes through the static exporter's own reader (``publish_snapshot_structured.live_structured``,
     which re-checks the field set and the sealing rule exactly as the v9 build would);
  4. every served question is checked against its stored row, read directly from the table.

WHAT IS ASSERTED, per question of the partition:
  * every stored question is served (none silently dropped);
  * SEALED (``is_sealed`` on the stored row): the served view carries the commitment the row filed and none of the
    answer, the references, the nonce or the resolution;
  * RELEASED blinded (blinded at filing, now resolved or void): the served view carries the answer, the references and
    the nonce; ``verify_commitment`` recomputes the served commitment from the served fields alone; the served answer
    equals the stored answer and the served commitment equals the stored one (unchanged since filing);
  * with ``--against FILE`` (a capture written earlier with ``--capture FILE``, while the question was still sealed):
    the commitment served at release is byte-for-byte the one served while it was sealed.

Condition 3 is shown met by a run that prints ``released and verified: N`` with N >= 1 and no violation
(``--require-release`` turns N = 0 into exit 3).

WHAT IT DOES NOT PROVE (only the real flip does): that the DEPLOYED site-api bundle is this checkout's code; that the
deployed role may read the partition; CloudFront's cached copy; the v9 build and its pages; the static snapshot as
published. It runs the checked-out code against live rows.

READ-ONLY BY CONSTRUCTION. Before any AWS client exists, a botocore hook refuses every operation that is not on a
short read list (Query, GetItem, BatchGetItem, Scan, GetObject, HeadObject, ListObjectsV2, GetParameter[s], and the
SSO credential exchange), and ``GetSecretValue`` is refused by name. A refused call is reported and fails the run. No
model is called and no Lambda is invoked; the route itself is read-only (CLAUDE.md, "Site API is primarily
read-only").

    python3 scripts/verify_structured_prepublication.py                      # check; exit 0 = no violation
    python3 scripts/verify_structured_prepublication.py --capture FILE       # also save the sealed commitments seen
    python3 scripts/verify_structured_prepublication.py --against FILE --require-release
Exit: 0 clean · 1 a violation · 2 the payload could not be built · 3 ``--require-release`` and nothing released yet.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable, Optional

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "lambdas", ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

TABLE = "life-platform"
REGION = "us-west-2"
SEALED_FORBIDDEN = ("answer", "references", "commitment_nonce", "resolution")
READ_OPERATIONS = re.compile(
    r"^(Query|GetItem|BatchGetItem|Scan|GetObject|HeadObject|ListObjectsV2|GetParameter|GetParameters|GetRoleCredentials|CreateToken)$"
)
REFUSED: list = []


# ── read-only guard ──────────────────────────────────────────────────────────────────────────────────────────────
def _refuse_non_reads(model: Any, **_kw: Any) -> None:
    name = getattr(model, "name", "")
    if name == "GetSecretValue" or not READ_OPERATIONS.match(name):
        from botocore.exceptions import ClientError

        REFUSED.append(name)
        raise ClientError({"Error": {"Code": "AccessDenied", "Message": f"read-only verification refused {name}"}}, name)


def install_read_only_guard() -> None:
    """Every botocore client created after this call refuses non-read operations before the request is built."""
    import botocore.session

    real = botocore.session.Session.create_client
    if getattr(real, "_read_only_6395", False):
        return

    def create_client(self: Any, *a: Any, **k: Any) -> Any:
        client = real(self, *a, **k)
        client.meta.events.register_first("before-call.*.*", _refuse_non_reads)
        return client

    create_client._read_only_6395 = True  # type: ignore[attr-defined]
    botocore.session.Session.create_client = create_client


# ── the payload, through the real route ──────────────────────────────────────────────────────────────────────────
def route_get(path: str) -> Any:
    """``GET path`` served in-process by the Site API's ``lambda_handler``; the parsed JSON body. Its log lines
    (route metrics printed to stdout) are swallowed."""
    from web import site_api_lambda

    event = {"rawPath": path, "requestContext": {"http": {"method": "GET", "sourceIp": "127.0.0.1"}}, "headers": {}}
    with contextlib.redirect_stdout(io.StringIO()):
        resp = site_api_lambda.lambda_handler(event, None)
    if resp.get("statusCode") != 200:
        raise RuntimeError(f"{path} answered {resp.get('statusCode')}")
    return json.loads(resp["body"])


def served_block(get: Callable[[str], Any], log: Callable[[str], None] = print) -> Optional[dict]:
    """The ``method_2`` block as the static exporter would take it, with ``PUBLIC_LIVE`` on in this process only."""
    import publish_snapshot_structured as PSS
    from common import structured_prediction_policy as POL

    was = POL.PUBLIC_LIVE
    POL.PUBLIC_LIVE = True
    try:
        return PSS.live_structured(get, log)
    finally:
        POL.PUBLIC_LIVE = was


def stored_questions(table: Any) -> dict:
    """``{(round_id, question_id): row}`` for every stored question row of the partition, read directly."""
    from common import structured_prediction_policy as POL
    from common.numeric import decimals_to_float

    kwargs = {
        "KeyConditionExpression": "pk = :pk AND begins_with(sk, :p)",
        "ExpressionAttributeValues": {":pk": POL.PARTITION_PK, ":p": POL.ROUND_SK_PREFIX},
    }
    rows: list = []
    while True:
        resp = table.query(**kwargs)
        rows += resp.get("Items", [])
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    return {
        (str(r.get("round_id")), str(r.get("question_id"))): decimals_to_float(r)
        for r in rows
        if POL.is_question_sk(r.get("sk")) and POL.ERRATUM_TAG not in str(r.get("sk"))
    }


# ── the checks ───────────────────────────────────────────────────────────────────────────────────────────────────
def _served_questions(block: dict) -> tuple:
    """``(current, at_filing)``: the record's question views (each question's state now) and the copies each round
    header carries (the questions as they were filed), both keyed ``(round_id, question_id)``."""
    record = block.get("record") if isinstance(block.get("record"), dict) else {}
    current = {(str(q.get("round_id")), str(q.get("question_id"))): q for q in record.get("questions") or []}
    at_filing: dict = {}
    for rnd in record.get("rounds") or []:
        for q in (rnd or {}).get("questions") or []:
            at_filing[(str(q.get("round_id") or (rnd or {}).get("round_id")), str(q.get("question_id")))] = q
    return current, at_filing


def _sha(row: Any) -> Optional[str]:
    c = (row or {}).get("commitment")
    return c.get("sha256") if isinstance(c, dict) else None


def _view_faults(name: str, row: dict, view: dict, prior: dict) -> list:
    """What is wrong with one served view of one stored question (empty when it is right)."""
    from common import structured_prediction_policy as POL

    if POL.is_sealed(row):
        faults = [f"{name}: sealed but served {k}" for k in SEALED_FORBIDDEN if k in view]
        if row.get("blinded") is True and (not _sha(view) or _sha(view) != _sha(row)):
            faults.append(f"{name}: sealed commitment served {_sha(view)!r}, stored {_sha(row)!r}")
        return faults
    if row.get("blinded") is not True:
        return []
    if any(k not in view for k in ("answer", "references", "commitment_nonce")):
        return [f"{name}: released but the served view lacks its answer, references or nonce"]
    if not POL.verify_commitment(view):
        return [f"{name}: released answer does not reproduce the served commitment"]
    if view.get("answer") != row.get("answer") or _sha(view) != _sha(row):
        return [f"{name}: released answer or commitment differs from the stored row"]
    if name in prior and prior[name] != _sha(view):
        return [f"{name}: commitment at release differs from the one served while sealed"]
    return []


def check(block: dict, stored: dict, prior: Optional[dict] = None) -> dict:
    """``{"violations": [...], "sealed": n, "released_verified": n, "not_blinded": n, "commitments": {key: sha}}``,
    counted per stored question (a question the payload carries twice, in the record and in its round, is checked in
    both places and counted once)."""
    from common import structured_prediction_policy as POL

    served, at_filing = _served_questions(block)
    prior = prior or {}
    out: dict = {"violations": [], "sealed": 0, "released_verified": 0, "not_blinded": 0, "commitments": {}}
    for key, row in sorted(stored.items()):
        name = "/".join(key)
        view = served.get(key)
        if not view:
            out["violations"].append(f"{name}: stored but not served")
            continue
        faults = _view_faults(name, row, view, prior)
        filed = at_filing.get(key)
        if filed is not None and row.get("blinded") is True:  # the round header's copy is the question as filed: sealed
            faults += [f"{name}: the round's filed copy carries {k}" for k in SEALED_FORBIDDEN if k in filed]
            if _sha(filed) != _sha(row):
                faults.append(f"{name}: the round's filed copy shows commitment {_sha(filed)!r}, stored {_sha(row)!r}")
        out["violations"] += faults
        if faults or row.get("blinded") is not True:
            out["not_blinded"] += 0 if faults else 1
            continue
        out["commitments"][name] = _sha(view)
        if POL.is_sealed(row):
            out["sealed"] += 1
        else:
            out["released_verified"] += 1
    for key in sorted(set(served) - set(stored)):
        out["violations"].append(f"{'/'.join(key)}: served but not stored")
    return out


def main(argv: Optional[list] = None, *, get: Optional[Callable[[str], Any]] = None, table: Any = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--capture", help="write the sealed and released commitments seen to this JSON file")
    ap.add_argument("--against", help="a capture written earlier; a released commitment must equal the sealed one")
    ap.add_argument("--require-release", action="store_true", help="exit 3 when no blinded answer is released yet")
    args = ap.parse_args(argv)

    if get is None or table is None:
        install_read_only_guard()
        os.environ.setdefault("AWS_REGION", REGION)
        import boto3

        table = table or boto3.resource("dynamodb", region_name=REGION).Table(TABLE)
        get = get or route_get
    prior = json.loads(Path(args.against).read_text(encoding="utf-8")) if args.against else None
    try:
        block = served_block(get, log=lambda s: print(s, file=sys.stderr))
    except Exception as e:  # noqa: BLE001 — a payload that cannot be built is its own exit code
        print(f"could not build the public payload: {type(e).__name__}: {e}")
        return 2
    if not block:
        print("could not build the public payload: /api/calibration carried no method_2 block with PUBLIC_LIVE on")
        return 2
    stored = stored_questions(table)
    res = check(block, stored, prior)
    if REFUSED:
        res["violations"].append(f"refused non-read operations: {sorted(set(REFUSED))}")
    for v in res["violations"]:
        print(f"VIOLATION {v}")
    print(
        f"questions stored: {len(stored)}; sealed now: {res['sealed']}; "
        f"released and verified: {res['released_verified']}; not blinded: {res['not_blinded']}; "
        f"violations: {len(res['violations'])}"
    )
    if args.capture:
        Path(args.capture).write_text(json.dumps(res["commitments"], indent=1, sort_keys=True) + "\n", encoding="utf-8")
    if res["violations"]:
        return 1
    if args.require_release and not res["released_verified"]:
        print("no blinded answer is released yet: condition 3 is not yet shown")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
