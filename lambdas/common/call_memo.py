"""call_memo.py — one tool call's shared reads, made once, for the modules under lambdas/ (#5813).

`mcp.plan_call_scope` memoizes the plan call's duplicate reads, but a module under `lambdas/` cannot import `mcp`, and
three of stage 1's duplicates live there:

  * the routine pointers (`training.routine_repo`'s `VERSION#current` items) — read once by the week-commitment check,
    again by the pre-draft's week gate and again by the off-script prescription map: ~125 GetItems for ~45 routines;
  * the routine index window the week check and the pre-draft's week gate both read;
  * the S3 config objects the Lambda bundle does not stage (`config/movement_catalog.json`, 437 KB) — fetched from S3
    and parsed by four different loaders, ten times per stage 1;
  * the clinical partition (`health.clinical_facts.fetch_clinical_rows`) — read four times.

This is the same per-call memo, one level down. `mcp.plan_call_scope.plan_call` opens it (`scope`) for the call; outside
an open scope `get` always misses and `put` stores nothing, so every other tool, cron and test reads exactly as before.
What a kind holds is the caller's choice; the callers here keep only values no consumer can mutate through the memo (the
S3 body as `bytes`, re-parsed per caller) or hand out a fresh copy (`copy_rows`).

A kind can be closed before the scope ends (`close`): the routine kinds are closed when stage 2 starts
(`plan_call_scope.stage_1_done`), because stage 2 writes routines and must then read what it wrote. A write through
`routine_repo` also drops the routine it wrote (`drop`).

State lives in a ContextVar: it belongs to the thread running the tool and is dropped when the call returns. A pool
worker sees it only when it runs in a copy of the caller's context (`contextvars.copy_context().run`).
"""

from __future__ import annotations

import copy
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
from typing import Any, Iterator

ROUTINE_POINTERS = "routine_pointers"
ROUTINE_INDEX = "routine_index"
S3_CONFIG = "s3_config"
CLINICAL_ROWS = "clinical_rows"
KINDS = (ROUTINE_POINTERS, ROUTINE_INDEX, S3_CONFIG, CLINICAL_ROWS)

MISS = object()
_ACTIVE: ContextVar[dict[str, dict[Any, Any]] | None] = ContextVar("common_call_memo", default=None)


@contextmanager
def scope(*kinds: str) -> Iterator[None]:
    """Open a memo for each kind not already open; on exit restore what was open before."""
    current = _ACTIVE.get() or {}
    opened = [k for k in kinds if k not in current]
    if not opened:
        yield
        return
    token = _ACTIVE.set({**current, **{k: {} for k in opened}})
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def is_open(kind: str) -> bool:
    return (_ACTIVE.get() or {}).get(kind) is not None


def get(kind: str, key: Any) -> Any:
    """The value stored under (kind, key), else `MISS` — always `MISS` outside a scope for `kind`. The stored object
    itself: the caller decides whether it needs a copy."""
    memo = (_ACTIVE.get() or {}).get(kind)
    if memo is None:
        return MISS
    return memo.get(key, MISS)


def put(kind: str, key: Any, value: Any) -> Any:
    """Store `value` under (kind, key) while a scope for `kind` is open; return `value` itself."""
    memo = (_ACTIVE.get() or {}).get(kind)
    if memo is not None:
        memo[key] = value
    return value


def drop(kind: str, key: Any) -> None:
    """Forget (kind, key) — a write made the stored value stale."""
    memo = (_ACTIVE.get() or {}).get(kind)
    if memo is not None:
        memo.pop(key, None)


def close(*kinds: str) -> None:
    """Stop memoizing `kinds` for the rest of the open scope (every later read is a plain read)."""
    active = _ACTIVE.get()
    if active is None:
        return
    for k in kinds:
        active.pop(k, None)


_ATOMS = (str, int, float, bool, type(None), Decimal, bytes)


def copy_rows(value: Any) -> Any:
    """A deep copy of a JSON-shaped read result (dict / list / tuple of scalars) by a plain walk; anything else falls back
    to `copy.deepcopy` (a set from a DynamoDB string set, a Binary)."""
    if isinstance(value, _ATOMS):
        return value
    if type(value) is dict:
        return {k: copy_rows(v) for k, v in value.items()}
    if type(value) is list:
        return [copy_rows(v) for v in value]
    if type(value) is tuple:
        return tuple(copy_rows(v) for v in value)
    return copy.deepcopy(value)


def s3_body(client: Any, bucket: str, key: str) -> bytes:
    """`client.get_object(Bucket=bucket, Key=key)["Body"].read()`, once per call scope for (bucket, key). Raises as the
    plain read raises; a failed read is never stored."""
    hit = get(S3_CONFIG, (bucket, key))
    if hit is not MISS:
        return hit
    body = client.get_object(Bucket=bucket, Key=key)["Body"].read()
    return put(S3_CONFIG, (bucket, key), bytes(body))
