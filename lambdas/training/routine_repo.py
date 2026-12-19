"""
routine_repo.py — DynamoDB CRUD for the ROUTINE# partition.

Keys (per SPEC §SCHEMA addition):
  pk: USER#matthew#ROUTINE#<routine_id>
  sk: VERSION#<padded_version>      (e.g. VERSION#000001)
  sk: VERSION#current               (current-version pointer)

ID map:
  pk: USER#matthew#SOURCE#hevy_id_map
  sk: PLATFORM#<routine_id>         (value: hevy_routine_id)
  sk: HEVY#<hevy_routine_id>        (reverse lookup)

Writes are versioned; bump version + write a new VERSION#<n> item, then
update VERSION#current. The id-map write (#6381) is ONE transaction over both rows, and
HEVY#<id> names the LATEST routine committed to that Hevy routine (a stale commit cannot
overwrite a newer one: `committed_at` orders them). It used to be two conditional puts,
first-link-wins, whose second half failed silently — so a Hevy routine reused by a later
platform routine kept grading its workouts against the first one.
"""

from __future__ import annotations

import logging
import os
from typing import Any

import boto3
from botocore.exceptions import ClientError
from common import call_memo

from training.routine_ir import RoutineSpec, deserialize, serialize

logger = logging.getLogger("routine_repo")

TABLE_NAME = os.environ.get("TABLE_NAME", "life-platform")
USER_ID = os.environ.get("USER_ID", "matthew")
PK_PREFIX = f"USER#{USER_ID}#ROUTINE#"
ID_MAP_PK = f"USER#{USER_ID}#SOURCE#hevy_id_map"
INDEX_PK = f"USER#{USER_ID}#SOURCE#routine_index"

_ddb = boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "us-west-2"))
_table = _ddb.Table(TABLE_NAME)


class RoutineConflict(Exception):
    """Concurrent write detected via conditional check."""


def _pk(routine_id: str) -> str:
    return f"{PK_PREFIX}{routine_id}"


def _version_sk(version) -> str:
    # DDB round-trips Decimal -> float in deserialize, so `version` may arrive
    # as 1.0 rather than 1. Cast defensively.
    return f"VERSION#{int(version):06d}"


def get_current(routine_id: str) -> RoutineSpec | None:
    item = current_items([routine_id]).get(routine_id)  # #5813: one GetItem — once per plan call's stage 1
    return deserialize(item) if item else None


# #5813: BatchGetItem's per-request key cap, and how many times a partial answer's `UnprocessedKeys` are asked again
# before the rest are read one by one (a throttled batch never silently drops a routine).
BATCH_GET_MAX_KEYS = 100
BATCH_GET_RETRIES = 3


def _batch_client(table: Any) -> Any:
    """The resource-layer client behind a REAL boto3 Table (it serializes keys and deserializes items, as `Table` does),
    else None — a test's stand-in table gets the per-key `get_item` path it always had."""
    from boto3.resources.base import ServiceResource

    return table.meta.client if isinstance(table, ServiceResource) else None


def current_items(rids: list[str], table: Any = None) -> dict[str, dict | None]:
    """{routine id -> its stored `VERSION#current` item, or None when there is none}, for every id in `rids` (#5813).

    One BatchGetItem per 100 ids on a real table when more than one is unread (the GetItems it replaces were the same
    eventually consistent reads), else per-key GetItems — one id is always its plain GetItem. Inside a plan call's
    stage 1 (`common.call_memo.ROUTINE_POINTERS` open) each pointer is read once per call — the week check, the
    pre-draft's week gate and the off-script prescription map read the same ~45 — and every caller gets the stored item
    itself: the two consumers only read it (`deserialize` builds fresh containers; `off_script` reads loads off it). A
    raise is never stored."""
    table = _table if table is None else table
    key_of = getattr(table, "name", None) or id(table)
    out: dict[str, dict | None] = {}
    todo: list[str] = []
    for rid in dict.fromkeys(r for r in rids if r):
        hit = call_memo.get(call_memo.ROUTINE_POINTERS, (key_of, rid))
        if hit is call_memo.MISS:
            todo.append(rid)
        else:
            out[rid] = hit
    if todo:
        client = _batch_client(table) if len(todo) > 1 else None
        got = _batch_get_pointers(client, table, todo) if client is not None else _get_pointers(table, todo)
        for rid in todo:
            out[rid] = call_memo.put(call_memo.ROUTINE_POINTERS, (key_of, rid), got.get(rid))
    return out


def _get_pointers(table: Any, rids: list[str]) -> dict[str, dict | None]:
    """Per-key GetItems — the path for a table that is not a boto3 resource (and the rest of a throttled batch)."""
    return {rid: table.get_item(Key={"pk": _pk(rid), "sk": "VERSION#current"}).get("Item") for rid in rids}


def _batch_get_pointers(client: Any, table: Any, rids: list[str]) -> dict[str, dict | None]:
    import time as _time

    table_name = table.name
    by_pk = {_pk(rid): rid for rid in rids}
    found: dict[str, dict | None] = {}
    pending = [{"pk": pk, "sk": "VERSION#current"} for pk in by_pk]
    for chunk_at in range(0, len(pending), BATCH_GET_MAX_KEYS):
        keys = pending[chunk_at : chunk_at + BATCH_GET_MAX_KEYS]
        for attempt in range(BATCH_GET_RETRIES + 1):
            try:
                resp = client.batch_get_item(RequestItems={table_name: {"Keys": keys}})
            except ClientError as e:
                # #6603: a denied/failed BatchGetItem (an IAM grant gap) must not fail the routine lookup — read every
                # id not yet found one by one. The line carries the error code (AccessDeniedException) so the
                # `swallowed-permission-denial` filter (literal "AccessDenied") still fires: the gap stays visible.
                code = e.response.get("Error", {}).get("Code", "")
                logger.error(f"routine pointer BatchGetItem failed ({code}: {e}); falling back to per-key GetItem")
                left = [by_pk[k["pk"]] for k in pending[chunk_at:] if by_pk[k["pk"]] not in found]
                found.update(_get_pointers(table, left))
                return {rid: found.get(rid) for rid in rids}
            for item in (resp.get("Responses") or {}).get(table_name, []):
                rid = by_pk.get(item.get("pk"))
                if rid is not None:
                    found[rid] = item
            keys = ((resp.get("UnprocessedKeys") or {}).get(table_name) or {}).get("Keys") or []
            if not keys:
                break
            if attempt < BATCH_GET_RETRIES:
                _time.sleep(0.05 * (2**attempt))
        if keys:  # still unprocessed after the retries: read those one by one rather than report them absent
            found.update(_get_pointers(table, [by_pk[k["pk"]] for k in keys if k.get("pk") in by_pk]))
    return {rid: found.get(rid) for rid in rids}


def get_version(routine_id: str, version: int) -> RoutineSpec | None:
    resp = _table.get_item(Key={"pk": _pk(routine_id), "sk": _version_sk(version)})
    item = resp.get("Item")
    return deserialize(item) if item else None


def versioned_items(ir: RoutineSpec) -> list[dict]:
    """The three items `put_versioned` writes, in write order: VERSION#<n>, VERSION#current and the
    date-sorted `routine_index` row. Built ONCE here so stage 2's dry run (#4076) returns exactly the
    items a real run would put — never a hand-copied lookalike. Coerces `version` as the writer does."""
    # DDB round-trip may have turned version into a float; coerce.
    ir.version = int(ir.version)
    if ir.parent_version is not None:
        ir.parent_version = int(ir.parent_version)
    body = serialize(ir)
    pk = _pk(ir.routine_id)
    index_item = {
        "pk": INDEX_PK,
        "sk": f"DATE#{ir.target_date}#ROUTINE#{ir.routine_id}",
        "routine_id": ir.routine_id,
        "target_date": ir.target_date,
        "archetype": ir.archetype,
        "variant": ir.variant,
        "status": ir.status,
        # Hevy routine id (set once the routine is pushed) — lets routine_title
        # resolve a performed workout's type by the EXACT routine it came from
        # (workout.hevy_routine_id), not just nearest-date. Empty until commit.
        "hevy_routine_id": ir.hevy_routine_id or "",
    }
    # #5797: the RPE calibration marks (which set, which top rep) ride the index row, so the history loader joins them to
    # the performed workout by `hevy_routine_id` in ONE Query (`rpe_calibration.load_marks_failsoft`). Ints and strings only.
    marks = ((getattr(ir, "inputs_snapshot", None) or {}).get("rpe_calibration") or {}).get("marks")
    if marks:
        # a deserialized IR carries floats (Decimal -> float), which boto3 refuses: the numbers are re-cast to int
        index_item["rpe_calibration"] = [
            {
                **{k: str(m[k]) for k in ("movement_key", "template_id") if m.get(k) is not None},
                **{k: int(m[k]) for k in ("exposure", "target_reps", "set") if m.get(k) is not None},
            }
            for m in marks
        ]
    # #6469: what the draft kept out for pain (and stage 2's pain vetoes) rides the index row, so the per-lift return ramp reads a
    # window of them in ONE Query (`pain_return.read`); a draft with no record writes no field — its day reads unrecorded
    from training import pain_return

    excluded = pain_return.index_field(ir)
    if excluded is not None:
        index_item[pain_return.SNAPSHOT_KEY] = excluded
    return [{**body, "pk": pk, "sk": _version_sk(ir.version)}, {**body, "pk": pk, "sk": "VERSION#current"}, index_item]


def put_versioned(ir: RoutineSpec) -> RoutineSpec:
    """Write a new immutable VERSION#<n> item and update VERSION#current.

    On first write (version=1), parent_version is None. On subsequent writes
    the caller is responsible for setting ir.parent_version = previous version
    and bumping ir.version. Refuses to overwrite an existing VERSION#<n>.
    The items are `versioned_items(ir)` (#4076).
    """
    history_item, pointer_item, index_item = versioned_items(ir)
    attempted_version = ir.version
    # #5813: a routine write ends the per-call routine memos (`common.call_memo`) — every later read is a plain read
    call_memo.close(call_memo.ROUTINE_POINTERS, call_memo.ROUTINE_INDEX)
    try:
        _table.put_item(
            Item=history_item,
            ConditionExpression="attribute_not_exists(pk) AND attribute_not_exists(sk)",
        )
    except _ddb.meta.client.exceptions.ConditionalCheckFailedException as e:
        # #3115: the caller bumps `ir.version` BEFORE calling us (`ir.parent_version =
        # ir.version; ir.version += 1`), so a refused write used to leave the in-memory
        # IR one version ahead of the store — the counter advanced on a write that never
        # happened, and the next attempt skipped a version number for no reason. Rewind
        # to the version this object actually has persisted before surfacing the conflict.
        if ir.parent_version is not None and ir.parent_version < attempted_version:
            ir.version = int(ir.parent_version)
        raise RoutineConflict(f"VERSION#{attempted_version:06d} for routine {ir.routine_id} already exists") from e

    _table.put_item(Item=pointer_item)
    # Date-sorted index for list_by_date_range; idempotent put (same routine
    # writes the same index sk every time).
    # `pk` restated as the literal partition so the platform model's AST sweep still sees this writer (#2805).
    _table.put_item(Item={**index_item, "pk": INDEX_PK})
    return ir


def stamp_charter_version(ir: RoutineSpec) -> RoutineSpec:
    """#5085: every drafted plan names the charter version that made it (`inputs_snapshot.charter_version`).
    Fail-soft — a charter that did not load stamps None, which says so; it never blocks a draft."""
    from training.training_charter import charter_version

    ir.inputs_snapshot = {**(getattr(ir, "inputs_snapshot", None) or {}), "charter_version": charter_version()}
    return ir


def stamp_library_version(ir: RoutineSpec) -> RoutineSpec:
    """#5773: every drafted plan names the exercise-library version it was made under (`inputs_snapshot.library_version`),
    as it names the charter's. Fail-soft — an unreadable library stamps None, which says so; it never blocks a draft."""
    from training import selection_engine

    try:
        version = selection_engine.library_version()
    except Exception as e:  # noqa: BLE001 — recording only
        logger.warning(f"library_version stamp failed ({type(e).__name__}: {e}); stamped None")
        version = None
    ir.inputs_snapshot = {**(getattr(ir, "inputs_snapshot", None) or {}), "library_version": version}
    return ir


def stamp_progression_basis(ir: RoutineSpec) -> RoutineSpec:
    """#5762: every drafted plan records, per movement, the progression basis it applied and whether it was a
    `step_due` step (`inputs_snapshot.progression_basis`, `training.progression_record`). Fail-soft — a record that
    cannot be built is named on the draft (`status: failed`), never a blocked draft; the block reader then derives it."""
    from training import progression_record

    try:
        return progression_record.stamp(ir)
    except Exception as e:  # noqa: BLE001 — recording only; the draft lands either way
        logger.warning(f"progression_basis stamp failed ({type(e).__name__}: {e}); the draft lands without it")
        ir.inputs_snapshot = {
            **(getattr(ir, "inputs_snapshot", None) or {}),
            "progression_basis": {"status": "failed", "error": str(e)[:200]},
        }
        return ir


#: A predecessor in one of these states does not hand its Hevy link to a re-draft: an archived routine was renamed
#: `[archived …]`, and a superseded one (#6371) pointed at ANOTHER routine's Hevy routine — carrying either would
#: aim the next commit at a routine that is not this one's.
_NO_CARRY_STATUSES = ("archived", "superseded")


def draft_versioned(ir: RoutineSpec) -> RoutineSpec:
    """Persist a DRAFT idempotently (#3115) — the entry point every drafting path uses.

    `routine_id` is now derived from `(target_date, archetype, variant)` rather than a
    `uuid4` (`routine_generator._new_routine_id`), so a re-run of the authoring cron or
    a retried `manage_hevy_routine draft` lands on the SAME partition. A bare
    `put_versioned` at `version=1` would then hit the `attribute_not_exists` guard and
    raise `RoutineConflict`, which is not the answer either — a re-draft is legitimate.

    So adopt the stored routine: write the new draft as the NEXT version of it, and
    carry the Hevy linkage forward so the following commit takes the UPDATE branch
    instead of POSTing a second remote routine. That is the actual cure for "a replay
    of a fresh draft creates a second remote routine".

    An ARCHIVED predecessor's Hevy link is deliberately NOT carried: that routine has
    been renamed `[archived …]` and moved to the Archive folder in Hevy, so pointing a
    new draft at it would resurrect an archived routine rather than create today's.
    """
    stamp_charter_version(ir)
    stamp_library_version(ir)
    stamp_progression_basis(ir)
    existing = get_current(ir.routine_id)
    if not existing:
        return _record_rotation(put_versioned(ir))
    ir.parent_version = int(existing.version)
    ir.version = int(existing.version) + 1
    if existing.status not in _NO_CARRY_STATUSES:
        ir.hevy_routine_id = ir.hevy_routine_id or existing.hevy_routine_id
        ir.hevy_updated_at = ir.hevy_updated_at or existing.hevy_updated_at
        ir.hevy_folder_id = ir.hevy_folder_id or existing.hevy_folder_id
        ir.hevy_pushed_at = ir.hevy_pushed_at or existing.hevy_pushed_at
    logger.info(f"re-draft of {ir.routine_id} adopted as version {ir.version} (hevy={ir.hevy_routine_id or 'unpushed'})")
    return _record_rotation(put_versioned(ir))


def _record_rotation(ir: RoutineSpec) -> RoutineSpec:
    """#5075: a persisted draft records its accessory rotation in the ledger (`variant_rotation.record_failsoft`, each phase
    `if_not_exists` — the first draft of a phase decides it, a re-draft reads it back). Fail-soft: the draft has landed."""
    from datetime import datetime, timezone

    from training import variant_rotation

    rotation = (getattr(ir, "inputs_snapshot", None) or {}).get("rotation")
    if rotation and (rotation.get("ledger_writes") or rotation.get("live_ledger_writes")):  # #5861: a live draft's own list
        variant_rotation.record_failsoft(rotation, _table, datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return ir


def index_rows(start_date: str, end_date: str, cap: int) -> tuple[list[dict], bool]:
    """The `routine_index` rows in [start_date, end_date], date order, walked across pages (#6388) — at most `cap`
    of them. Returns `(rows, truncated)`; `truncated` is True only when a row past the cap exists (one extra row is
    read to know). A single Query with `Limit` used to be the whole read, and a filter applied after it saw only the
    first page: November listed 5 drafts of 30."""
    # #5813: the week check and the pre-draft's week gate read the same window in one plan call — read once, a copy each
    hit = call_memo.get(call_memo.ROUTINE_INDEX, (start_date, end_date, cap))
    if hit is not call_memo.MISS:
        return call_memo.copy_rows(hit)
    rows, truncated = _index_rows_read(start_date, end_date, cap)
    call_memo.put(call_memo.ROUTINE_INDEX, (start_date, end_date, cap), call_memo.copy_rows((rows, truncated)))
    return rows, truncated


def _index_rows_read(start_date: str, end_date: str, cap: int) -> tuple[list[dict], bool]:
    from boto3.dynamodb.conditions import Key

    rows: list[dict] = []
    page: dict = {}
    while len(rows) <= cap:
        # the key condition stays a literal keyword of the call: the platform model's AST sweep reads the partition there (#2845)
        resp = _table.query(
            KeyConditionExpression=Key("pk").eq(INDEX_PK) & Key("sk").between(f"DATE#{start_date}", f"DATE#{end_date}#￿"),
            Limit=cap + 1 - len(rows),
            **page,
        )
        rows.extend(resp.get("Items", []))
        if not resp.get("LastEvaluatedKey"):
            break
        page = {"ExclusiveStartKey": resp["LastEvaluatedKey"]}
    return rows[:cap], len(rows) > cap


def _routine_ids(rows: list[dict]) -> list[str]:
    rids: list[str] = []
    for idx in rows:
        rid = idx.get("routine_id")
        if rid and rid not in rids:
            rids.append(rid)
    return rids


def is_pushed(ir: RoutineSpec) -> bool:
    """#6382: a routine he was SHOWN — it reached Hevy (`hevy_routine_id` set) and is not archived. A draft that never
    left the platform, or an archived plan, is not one."""
    return bool(str(getattr(ir, "hevy_routine_id", "") or "").strip()) and str(getattr(ir, "status", "") or "").lower() != "archived"


def _maybe_pushed(row: dict) -> bool:
    """The index row's own say, lenient: a row written before the index carried a field keeps its routine for the IR check."""
    return (
        not ("hevy_routine_id" in row and not str(row["hevy_routine_id"] or "").strip())
        and str(row.get("status") or "").lower() != "archived"
    )


def list_by_date_range(
    start_date: str, end_date: str, limit: int = 100, pushed_only: bool = False, status: str | None = None
) -> list[RoutineSpec]:
    """Query the date-sorted index partition (cheap), then GetItem each
    current-version pointer. Replaces an earlier Scan that hit the whole
    table and missed records when Limit cut off the page before the matches.
    The first `limit` routines in date order; `index_rows` pages the Query.

    `pushed_only` (#6382, opt-in; the default returns every status, as every other caller reads it) keeps only the
    routines `is_pushed` names — on Hevy and not archived. The filter runs BEFORE the `limit` cut, over every index row
    in the range up to `LIST_SCAN_CAP` (#6388's rule), first on the index row, then on the current routine.

    `status` (#6702, opt-in) keeps only routines whose CURRENT status is that value, by the same two-step rule
    `list_for_tool` uses: the index row's status first (a row without one is kept), then the current routine. It exists
    for memory, not speed: every full routine item read here is ~48 KB on average and boto3's parse of a 300-item
    batch peaked at ~179 MB, which in the 256 MB qa-smoke Lambda stalled `orphan_routine_drafts` until the 240 s
    timeout (2026-12-19). A status filter reads only the matching handful.
    """
    if status:
        want = status.lower()
        rows, _ = index_rows(start_date, end_date, LIST_SCAN_CAP)
        rows = [r for r in rows if not r.get("status") or str(r["status"]).lower() == want]
        return [ir for ir in _current_many(_routine_ids(rows)) if ir and (ir.status or "").lower() == want][:limit]
    if not pushed_only:
        rows, _ = index_rows(start_date, end_date, limit)
        return [ir for ir in _current_many(_routine_ids(rows)) if ir]
    rows, _ = index_rows(start_date, end_date, LIST_SCAN_CAP)
    return [ir for ir in _current_many(_routine_ids([r for r in rows if _maybe_pushed(r)])) if ir and is_pushed(ir)][:limit]


def _current_many(rids: list[str]) -> list[RoutineSpec | None]:
    """`[get_current(rid) for rid in rids]`, in that order (#5813): on the real table one BatchGetItem per 100 unread ids
    (`current_items`); on a stand-in table the GetItems in flight together, the first raise in `rids` order re-raised."""
    if len(rids) < 2:
        return [get_current(rid) for rid in rids]
    if _batch_client(_table) is not None:
        items = current_items(rids)
        return [deserialize(items[rid]) if items.get(rid) else None for rid in rids]
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=min(len(rids), 8)) as pool:
        futures = [pool.submit(get_current, rid) for rid in rids]
    return [f.result() for f in futures]


def _live_genesis() -> str | None:
    """The current cycle's genesis as a day key, read at CALL time (a re-anchor or a test
    monkeypatch lands without a module reload — the same shape as
    `phase_taxonomy.cycle_read_floor`). None when the constant is unavailable, and a None
    genesis means NOTHING is pre-genesis: the census falls back to counting every stale draft,
    which is the conservative direction (a widened census, never a silently narrowed one)."""
    try:
        from common import constants as _c

        g = str(getattr(_c, "EXPERIMENT_START_DATE", "") or "")
    except Exception:  # noqa: BLE001 — fail-soft: never break a census over the constant
        return None
    return g or None


ORPHAN_DRAFT_DAYS = 14
"""#4732: THE age at which an uncommitted live-cycle routine draft is dead. ONE constant, two readers:
the nightly pre-draft sweep (`mcp/nightly_predraft.py`, `STALE_DRAFT_DAYS`) ARCHIVES at this age and the
qa-smoke leg `data:orphan_routine_drafts` WARNS at this age, so a draft is never both "too old to be
fine" and "not old enough to be archived". Why 14, not the leg's old 7: the owner ruled it on 2026-10-11
(a chat-built or unmarked cron draft untouched 14 days, day passed, never pushed to Hevy, is
auto-archived) and a week-old draft can still be a session he means to commit. The 2026-10-12 18:31Z
read proved the split: sweep at 14 / leg at 7 left every 7-14 day draft in the gap, every night."""


def stale_draft_census(
    older_than_days: int = ORPHAN_DRAFT_DAYS, lookback_days: int = 120, today: str | None = None, genesis: str | None = None
) -> dict:
    """#4183: the orphan-draft census, partitioned by the genesis.

    #3772's question was "which drafts did the soft-timeout leave behind that nobody knows
    about?" — and the answer it computed was "every draft older than `older_than_days`
    inside the lookback", which on 2026-09-20 (the leg's FIRST night) was 22: eighteen of
    them June 2026 drafts from a cycle the 2026-09-06 reset had already closed. A draft whose
    target day is BEFORE the genesis is history — nobody can commit it to Hevy for a day the
    experiment does not count, and the reset never tombstones the ROUTINE# partition (it is
    SYSTEM_STATE by ruling, see phase_taxonomy), so the leg has to read the genesis itself.

    The routine rows carry no `phase`/`cycle` stamp (SYSTEM_STATE rows never do — verified
    on the wire 2026-09-26), so the ONE discriminator is the row's own `target_date`
    against the live genesis, compared as ISO day-key strings (#3609: never fromisoformat).

    Returns a dict, never a bare list, so the caller can NAME the window it used:
      live        — stale drafts targeting a day on/after the genesis (the actionable set)
      pre_genesis — stale drafts targeting a day before it (history, excluded by name)
      window      — {start, end, cutoff, genesis, today} exactly as the Query walked them
    Both lists are sorted oldest-created first. Read-only: one bounded index Query. This
    REPLACES #3772's `list_stale_drafts` (the unpartitioned list; its only caller was the leg).
    The listing a human asks for is `list_for_tool` (`manage_hevy_routine list`), unpartitioned.
    """
    from common.pacific_time import pacific_today, shift_day_key

    # #3609: day keys move through the platform's one day-key shifter, never a hand-rolled fromisoformat
    today_key = today or pacific_today()
    start = shift_day_key(today_key, -lookback_days)
    end = shift_day_key(today_key, 7)  # a draft may target a day still ahead
    cutoff = shift_day_key(today_key, -older_than_days)
    genesis_key = genesis if genesis is not None else _live_genesis()
    live: list[RoutineSpec] = []
    pre_genesis: list[RoutineSpec] = []
    # #6702: drafts only — reading every routine in the window in full is what exhausted the qa-smoke Lambda's memory
    for ir in list_by_date_range(start, end, limit=500, status="draft"):
        created = str(ir.created_at or "")[:10]
        if not (ir.status == "draft" and created and created <= cutoff):
            continue
        # A None genesis partitions nothing into history (see _live_genesis) — the widened
        # census is the honest failure, a narrowed one is the silent failure.
        if genesis_key and str(ir.target_date or "") < genesis_key:
            pre_genesis.append(ir)
        else:
            live.append(ir)
    order = lambda r: (str(r.created_at or ""), r.routine_id)  # noqa: E731
    return {
        "live": sorted(live, key=order),
        "pre_genesis": sorted(pre_genesis, key=order),
        "window": {"start": start, "end": end, "cutoff": cutoff, "genesis": genesis_key, "today": today_key},
    }


#: How many index rows one `list` walks before it stops and says so (#6388). A bound on the read, not on the answer:
#: the filters run over everything walked and only then is the page cut at `limit`.
LIST_SCAN_CAP = 1000


def list_for_tool(args: dict) -> dict:
    """#3772: the `manage_hevy_routine list` payload — date range plus `status` / `older_than_days` filters.
    Lives beside the listing it filters (and out of the 1000-line tool module).

    #6388: the filters run BEFORE the `limit` cut, over every index row in the range (paged), and `truncated` says
    whether anything matched past the cut — the old read took the first `limit` rows of ANY status and filtered
    after, so a status filter silently returned a fraction of the matches."""
    start = args.get("start_date") or args.get("date") or "2026-05-31"
    end = args.get("end_date") or args.get("date") or start
    limit = int(args.get("limit") or 50)
    status_filter = (args.get("status") or "").strip().lower()
    rows, scan_truncated = index_rows(start, end, LIST_SCAN_CAP)
    if status_filter:  # the index row carries the status `put_versioned` wrote; the current IR re-checks it below
        rows = [r for r in rows if not r.get("status") or str(r["status"]).lower() == status_filter]
    items = [ir for ir in _current_many(_routine_ids(rows)) if ir]
    # #3772: `status` and `older_than_days` filters, so orphaned drafts can be listed at all
    # (a draft the #3765 soft-timeout left behind was invisible to every caller).
    if status_filter:
        items = [ir for ir in items if (ir.status or "").lower() == status_filter]
    older = args.get("older_than_days")
    if older is not None and str(older).strip() != "":
        from common.pacific_time import pacific_today, shift_day_key

        cutoff = shift_day_key(pacific_today(), -int(older))  # #3609: no hand-rolled fromisoformat
        items = [ir for ir in items if str(ir.created_at or "")[:10] and str(ir.created_at or "")[:10] <= cutoff]
    matched = len(items)
    items = items[:limit]
    return {
        "status": "ok",
        "count": len(items),
        # #6388: True when the answer is cut — more matches than `limit`, or the walk stopped at LIST_SCAN_CAP rows
        "truncated": scan_truncated or matched > limit,
        "matched": matched,
        "filters": {k: v for k, v in (("status", status_filter or None), ("older_than_days", older)) if v is not None},
        "routines": [
            {
                "routine_id": ir.routine_id,
                "target_date": ir.target_date,
                "archetype": ir.archetype,
                "variant": ir.variant,
                "status": ir.status,
                "hevy_routine_id": ir.hevy_routine_id,
                "version": ir.version,
                "created_at": ir.created_at,
            }
            for ir in items
        ],
    }


def upsert_id_map(routine_id: str, hevy_routine_id: str, committed_at: str | None = None) -> dict:
    """Persist the platform <-> Hevy id mapping — both rows in ONE transaction (#6381).

    PLATFORM#<routine_id> names the routine's Hevy routine; HEVY#<hevy_routine_id> names the LATEST platform routine
    committed to it, ordered by `committed_at` (the commit's push time, ISO-8601 UTC): an older commit arriving late
    is refused with `RoutineConflict` rather than overwriting the newer link, and that refusal is the only one.

    Returns what the write did — `{"status": "created"|"unchanged"|"repointed", "previous_routine_id": …}` — so a
    caller REPORTS a repoint (a Hevy routine changing hands) instead of it happening in silence. Any other DynamoDB
    error raises: the callers surface it in their result (`routine_identity.link_id_map`), never "already present".
    """
    from datetime import datetime, timezone

    committed_at = committed_at or datetime.now(timezone.utc).isoformat()
    previous = lookup_routine_id(hevy_routine_id)
    # `_ddb.meta.client` is the RESOURCE's client: boto3 serializes plain Python values on it (TransformationInjector), so the
    # Item and the condition values go in RAW — pre-serializing them sent {"M": {"S": …}} and DynamoDB refused every write
    # ("Incorrect operand type … M", live 2026-11-29 on the #6371 backfill and on every commit's id-map write)

    def _put(item: dict, **cond) -> dict:
        return {"Put": {"TableName": TABLE_NAME, "Item": dict(item), **cond}}

    platform_row = {"pk": ID_MAP_PK, "sk": f"PLATFORM#{routine_id}", "hevy_routine_id": hevy_routine_id, "routine_id": routine_id}
    hevy_row = {"pk": ID_MAP_PK, "sk": f"HEVY#{hevy_routine_id}", "routine_id": routine_id, "hevy_routine_id": hevy_routine_id}
    hevy_row["committed_at"] = committed_at
    if previous and previous != routine_id:
        hevy_row["previous_routine_id"] = previous
    client = _ddb.meta.client
    try:
        client.transact_write_items(
            TransactItems=[
                _put(platform_row),
                _put(
                    hevy_row,
                    ConditionExpression="attribute_not_exists(sk) OR attribute_not_exists(committed_at) OR committed_at <= :c",
                    ExpressionAttributeValues={":c": committed_at},
                ),
            ]
        )
    except client.exceptions.TransactionCanceledException as e:
        raise RoutineConflict(
            f"id-map NOT written: Hevy routine {hevy_routine_id} is already linked to a routine committed after "
            f"{committed_at} (routine_id={routine_id} lost the order)"
        ) from e
    status = "created" if not previous else ("unchanged" if previous == routine_id else "repointed")
    return {
        "status": status,
        "routine_id": routine_id,
        "hevy_routine_id": hevy_routine_id,
        "previous_routine_id": hevy_row.get("previous_routine_id"),
    }


def lookup_hevy_id(routine_id: str) -> str | None:
    resp = _table.get_item(Key={"pk": ID_MAP_PK, "sk": f"PLATFORM#{routine_id}"})
    item = resp.get("Item")
    return item.get("hevy_routine_id") if item else None


def lookup_routine_id(hevy_routine_id: str) -> str | None:
    resp = _table.get_item(Key={"pk": ID_MAP_PK, "sk": f"HEVY#{hevy_routine_id}"})
    item = resp.get("Item")
    return item.get("routine_id") if item else None


#: #6465: the pending-push row of a routine's create — `PENDING#<routine_id>` in the id-map partition (owner-only, beside
#: the links it precedes; every id-map reader keys on PLATFORM#/HEVY# or on `routine_id`, which this row does not carry).
PENDING_PUSH_SK = "PENDING#"
#: It self-expires (the table's `ttl`): a replay comes minutes to hours after the push it repeats.
PENDING_PUSH_TTL_DAYS = 14


def read_pending_push(routine_id: str) -> dict | None:
    """The pending-push row written before this routine's last create POST (#6465), or None."""
    resp = _table.get_item(Key={"pk": ID_MAP_PK, "sk": f"{PENDING_PUSH_SK}{routine_id}"})
    return resp.get("Item") or None


def put_pending_push(routine_id: str, row: dict, expect_attempt_at: str | None) -> dict:
    """Write the pending-push row with a compare-and-set (#6465): `expect_attempt_at=None` claims a routine with no row
    (`attribute_not_exists(sk)`); otherwise the row must still carry the `attempt_at` the caller read. A lost race —
    another commit of this routine started a push in between — raises `RoutineConflict`. Plain values only: this is
    the resource Table, which serializes them itself."""
    from datetime import datetime, timezone

    item = {
        **{k: v for k, v in row.items() if v is not None and k not in ("pk", "sk", "ttl")},
        "pk": ID_MAP_PK,
        "sk": f"{PENDING_PUSH_SK}{routine_id}",
        "ttl": int(datetime.now(timezone.utc).timestamp()) + PENDING_PUSH_TTL_DAYS * 86400,
    }
    cond: dict = {"ConditionExpression": "attribute_not_exists(sk)"}
    if expect_attempt_at is not None:
        cond = {"ConditionExpression": "attempt_at = :a", "ExpressionAttributeValues": {":a": expect_attempt_at}}
    try:
        _table.put_item(Item=item, **cond)
    except _ddb.meta.client.exceptions.ConditionalCheckFailedException as e:
        raise RoutineConflict(f"a push of routine {routine_id} started by another commit is in flight") from e
    return item


def hevy_links(hevy_routine_id: str) -> list[str]:
    """Every platform routine whose PLATFORM# row names this Hevy routine (#6422) — HEVY# keeps only the latest, the
    PLATFORM# rows keep them all. One paged Query over the id-map's PLATFORM# rows (a small partition), matched here."""
    from boto3.dynamodb.conditions import Key

    rids: list[str] = []
    page: dict = {}
    while True:
        resp = _table.query(KeyConditionExpression=Key("pk").eq(ID_MAP_PK) & Key("sk").begins_with("PLATFORM#"), **page)
        rids += [str(r["routine_id"]) for r in resp.get("Items", []) if r.get("hevy_routine_id") == hevy_routine_id and r.get("routine_id")]
        if not resp.get("LastEvaluatedKey"):
            return rids
        page = {"ExclusiveStartKey": resp["LastEvaluatedKey"]}


def routine_for_hevy_id_at(hevy_routine_id: str, at: str | None) -> RoutineSpec | None:
    """The platform routine committed to this Hevy routine most recently at or before `at` (a workout's start) — #6422.

    Hevy reuses a routine id across cycles (a98f6295: a June routine, then a September one), and HEVY#<id> names only
    the latest, so a June workout graded against September's plan. Each routine's `hevy_pushed_at` is the instant its
    commit handed `upsert_id_map` as `committed_at`. When the latest routine was pushed at or before `at` it is the
    answer, with no further read (every single-routine id). Otherwise the other PLATFORM# links are read and the
    latest one pushed by `at` wins; a `superseded` routine (#6371: it linked to another routine's Hevy id and wrote
    nothing) never does. No such link — or no readable `at` — is the latest routine, exactly as before."""
    from common.pacific_time import parse_iso_utc as _instant  # #1964: THE ISO parser (aware; a tz-less stamp is UTC)

    latest_rid = lookup_routine_id(hevy_routine_id)
    latest = get_current(latest_rid) if latest_rid else None
    start, pushed = _instant(at), _instant(getattr(latest, "hevy_pushed_at", None))
    if latest is None or start is None or pushed is None or pushed <= start:
        return latest
    earlier = [
        (when, ir)
        for ir in _current_many([r for r in hevy_links(hevy_routine_id) if r != latest_rid])
        if ir and ir.status != "superseded" and ir.hevy_routine_id == hevy_routine_id
        for when in [_instant(ir.hevy_pushed_at)]
        if when is not None and when <= start
    ]
    return max(earlier, key=lambda pair: pair[0])[1] if earlier else latest
