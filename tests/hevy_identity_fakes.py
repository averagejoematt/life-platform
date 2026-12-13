"""Shared fakes for the Hevy commit-identity tests (#6371 #6381 #6385 #6386 #6387 #6388).

No moto (repo convention). Two fakes, each at the WIRE, not at the function the fix changed:

  * `PagedTable` — `reading_fakes.FakeTable` (a real Key-condition engine) that also pages like DynamoDB: a Query stops
    at `Limit` (and at an optional `page_size`, the 1 MB cut) and hands back `LastEvaluatedKey`; `ExclusiveStartKey`
    resumes after it. `FakeDdb(table).meta.client.transact_write_items` takes PLAIN Python values — the shape the
    RESOURCE's client (`_ddb.meta.client`) takes, since boto3 serializes on it — and REFUSES a pre-serialized
    `{"S": …}` value, which the real client would wrap again into a map DynamoDB rejects (live 2026-11-29). Atomic: every
    condition is evaluated before any item is written.
  * `FakeHevy` — an in-memory Hevy behind `urlopen_with_retry`: real `urllib.request.Request` objects in, the response
    shapes the Hevy API returns out (POST/PUT `{"routine": [ {...} ]}`, GET-by-id `{"routine": {...}}`, the paged
    `{"page", "page_count", "routines"}` listing, `pageSize` capped at 10; #6465: optionally listed folder by folder,
    newest first within a folder, as Hevy lists them). Every write moves `updated_at`. Ids are synthetic; the exercise
    titles are Hevy's public catalogue names. `PagedTable.put_item` refuses a pre-serialized or float value, as the
    resource Table would.
"""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.parse

_TYPE_KEYS = frozenset({"S", "N", "B", "BOOL", "NULL", "M", "L", "SS", "NS", "BS"})

from tests.reading_fakes import ConditionalCheckFailedException, FakeTable, _eval_condition


class TransactionCanceledException(Exception):
    """Named as boto3's class is: production catches `client.exceptions.TransactionCanceledException`."""


class PagedTable(FakeTable):
    def __init__(self, page_size: int | None = None):
        super().__init__()
        self.page_size = page_size
        self.queries: list[dict] = []

    def put_item(self, Item, **kw):
        """The RESOURCE Table serializes plain Python values itself — a pre-serialized `{"S": …}` would be stored as a map
        (#6465's pending-push row goes through here; the same refusal the transaction client below makes)."""
        for v in list(Item.values()) + list((kw.get("ExpressionAttributeValues") or {}).values()):
            if isinstance(v, dict) and len(v) == 1 and next(iter(v)) in _TYPE_KEYS:
                raise ValueError(f"pre-serialized value {v!r} on the resource Table: it would be stored as a map")
            if isinstance(v, float):
                raise TypeError("Float types are not supported. Use Decimal types instead.")  # boto3's own refusal
        return super().put_item(Item=Item, **kw)

    def query(self, **kw):
        self.queries.append(kw)
        items = super().query(**{k: v for k, v in kw.items() if k in ("KeyConditionExpression", "IndexName", "ScanIndexForward")})["Items"]
        start = kw.get("ExclusiveStartKey")
        if start:
            items = [it for it in items if it["sk"] > start["sk"]]
        limits = [x for x in (kw.get("Limit"), self.page_size) if x]
        n = min(limits) if limits else len(items)
        page = items[:n]
        out: dict = {"Items": page}
        # DynamoDB hands back a LastEvaluatedKey whenever the page stopped on a limit — even when nothing follows.
        if page and (len(items) > n or (kw.get("Limit") and len(page) == kw["Limit"])):
            out["LastEvaluatedKey"] = {"pk": page[-1]["pk"], "sk": page[-1]["sk"]}
        return out


class _Exceptions:
    TransactionCanceledException = TransactionCanceledException
    ConditionalCheckFailedException = ConditionalCheckFailedException


class FakeTxClient:
    exceptions = _Exceptions

    def __init__(self, table: FakeTable):
        self.table = table
        self.transactions: list[list[dict]] = []

    def transact_write_items(self, TransactItems):
        staged = []
        for op in TransactItems:
            put = op["Put"]
            item = dict(put["Item"])
            cond = put.get("ConditionExpression")
            for v in list(item.values()) + list((put.get("ExpressionAttributeValues") or {}).values()):
                if isinstance(v, dict) and len(v) == 1 and next(iter(v)) in _TYPE_KEYS:
                    raise ValueError(f"pre-serialized value {v!r} on the resource client: it would be double-wrapped as a map")
            if cond:
                values = dict(put.get("ExpressionAttributeValues") or {})
                if not _eval_condition(cond, self.table.store.get((item["pk"], item["sk"])), values):
                    raise TransactionCanceledException(f"ConditionalCheckFailed on {item['sk']}")
            staged.append(item)
        for item in staged:  # all or nothing
            self.table.store[(item["pk"], item["sk"])] = item
        self.transactions.append(staged)


class _Meta:
    def __init__(self, client):
        self.client = client


class FakeDdb:
    def __init__(self, table: FakeTable):
        self.meta = _Meta(FakeTxClient(table))


def install_store(monkeypatch, page_size: int | None = None) -> PagedTable:
    """One fake table behind routine_repo (routines, index, id map) and routine_title (index + performed reads)."""
    from training import routine_repo, routine_title

    table = PagedTable(page_size=page_size)
    monkeypatch.setattr(routine_repo, "_table", table)
    monkeypatch.setattr(routine_repo, "_ddb", FakeDdb(table))
    monkeypatch.setattr(routine_title, "_ddb_table", table)
    return table


class _Resp:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode()

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


#: #6474: the keys the Hevy spec declares on a routine PUT (`PutRoutinesRequestBody` / `…Exercise` / `…Set`,
#: tests/fixtures/hevy_openapi_5010, 2026-10-18). The fake 400s a PUT carrying any other key, so a body that echoes a
#: routine READ unstripped (`index`, the exercise `title`, `id`, `updated_at`) fails here as a strict API would.
_PUT_ROUTINE_KEYS = frozenset({"title", "notes", "folder_id", "exercises"})
_PUT_EXERCISE_KEYS = frozenset({"exercise_template_id", "superset_id", "rest_seconds", "notes", "sets"})
_PUT_SET_KEYS = frozenset({"type", "weight_kg", "reps", "distance_meters", "duration_seconds", "custom_metric", "rep_range"})


def _undeclared_put_keys(body: dict) -> list[str]:
    routine = body.get("routine") or {}
    bad = [f"routine.{k}" for k in routine if k not in _PUT_ROUTINE_KEYS]
    for i, ex in enumerate(routine.get("exercises") or []):
        bad += [f"exercises[{i}].{k}" for k in ex if k not in _PUT_EXERCISE_KEYS]
        for j, st in enumerate(ex.get("sets") or []):
            bad += [f"exercises[{i}].sets[{j}].{k}" for k in st if k not in _PUT_SET_KEYS]
    return bad


class FakeHevy:
    """Hevy's routine + folder endpoints, in memory. `fail_next_put` makes the next PUT land and THEN error
    (`"timeout"` raises TimeoutError, an int raises that HTTP status) — #6386's landed-but-errored write."""

    def __init__(self):
        self.routines: dict[str, dict] = {}
        self.folders: list[dict] = []
        self.calls: list[tuple[str, str]] = []
        self._clock = 0
        self._ids = 0
        self.fail_next_put: object = None
        #: #6465: the next POST creates the routine and THEN fails — `"timeout"` (a lost response) or an int HTTP status
        #: (Hevy's 4xx-but-created quirk, 2026-05-31).
        self.fail_next_post: object = None
        #: #6465: list FOLDER BY FOLDER (in this folder order), newest first within a folder — the order Hevy lists
        #: routines in. None keeps insertion order.
        self.folder_order: list | None = None
        #: #6474: {routine id: changes} — an in-app edit that lands right AFTER the next GET of that routine is served (he
        #: edits it while a rename is between its read and its PUT). Fires once.
        self.edit_after_next_get: dict[str, dict] = {}
        #: #6474: how this Hevy rewrites a routine it stores on a PUT — the representation changes a real store plausibly
        #: makes without changing the routine (`HEVY_PUT_REWRITES`). Empty = stored as sent (the fake's default).
        self.put_rewrites: set[str] = set()

    def seed(self, n: int, folder_id: object, prefix: str = "seeded", start: int = 0) -> list[str]:
        """`n` pre-existing routines in `folder_id`, created before anything the test POSTs (synthetic titles)."""
        ids = []
        for i in range(n):
            rid = f"seed-{folder_id}-{start + i:04d}"
            self.routines[rid] = {
                "id": rid,
                "title": f"{prefix} {folder_id} {start + i}",
                "folder_id": folder_id,
                "created_at": f"2026-01-01T00:{(start + i) // 60 % 60:02d}:{(start + i) % 60:02d}Z",
                "updated_at": "2026-01-01T00:00:00Z",
                "exercises": [],
            }
            ids.append(rid)
        return ids

    def listing(self) -> list[dict]:
        items = list(self.routines.values())
        if self.folder_order is None:
            return items
        rank = {f: i for i, f in enumerate(self.folder_order)}
        newest_first = sorted(items, key=lambda r: str(r.get("created_at") or ""), reverse=True)
        return sorted(newest_first, key=lambda r: rank.get(r.get("folder_id"), len(rank)))

    def _tick(self) -> str:
        self._clock += 1
        return f"2026-11-15T19:{self._clock // 60:02d}:{self._clock % 60:02d}Z"

    def edit_in_app(self, routine_id: str, **changes) -> None:
        self.routines[routine_id].update(changes)
        self.routines[routine_id]["updated_at"] = self._tick()

    @staticmethod
    def _shape_exercises(sent_exercises: list) -> list[dict]:
        """Write-shape exercises as Hevy's routine READ returns them (`index`, the template's `title`, set `index`)."""
        return [
            {
                "index": i,
                "title": f"template {e.get('exercise_template_id')}",
                "notes": e.get("notes") or "",
                "exercise_template_id": e.get("exercise_template_id"),
                "superset_id": e.get("superset_id"),
                "rest_seconds": e.get("rest_seconds"),
                "sets": [{"index": j, **s} for j, s in enumerate(e.get("sets") or [])],
            }
            for i, e in enumerate(sent_exercises or [])
        ]

    def update_in_app(self, routine_id: str, exercises: list) -> None:
        """#6474: he accepts Hevy's post-workout "update routine" — the app rewrites the exercises (write shape in, read
        shape stored) and `updated_at` moves."""
        self.edit_in_app(routine_id, exercises=self._shape_exercises(exercises))

    def _store(self, rid: str, sent: dict, created_at: str | None = None) -> dict:
        now = self._tick()
        prev = self.routines.get(rid, {})
        rt = {
            "id": rid,
            "title": sent.get("title"),
            "folder_id": prev.get("folder_id", sent.get("folder_id")),
            "updated_at": now,
            "created_at": created_at or prev.get("created_at") or now,
            "exercises": self._shape_exercises(sent.get("exercises") or []),
        }
        self.routines[rid] = rt
        return rt

    def urlopen(self, req, timeout=30, max_attempts=None):
        url = urllib.parse.urlparse(req.full_url)
        method, path = req.get_method(), url.path
        query = dict(urllib.parse.parse_qsl(url.query))
        body = json.loads(req.data) if req.data else None
        self.calls.append((method, path))
        if path == "/v1/routines" and method == "GET":
            size = int(query.get("pageSize", 5))
            if size > 10:
                raise urllib.error.HTTPError(req.full_url, 400, "pageSize must be less than or equal to 10", {}, io.BytesIO(b"{}"))
            page = int(query.get("page", 1))
            items = self.listing()
            return _Resp({"page": page, "page_count": max(1, -(-len(items) // size)), "routines": items[(page - 1) * size : page * size]})
        if path == "/v1/routines" and method == "POST":
            self._ids += 1
            rt = self._store(f"hv-{self._ids:04d}", body["routine"])
            fail, self.fail_next_post = self.fail_next_post, None
            if fail == "timeout":
                raise TimeoutError("The read operation timed out")
            if fail:
                raise urllib.error.HTTPError(req.full_url, int(fail), "Bad Request", {}, io.BytesIO(b'{"error":"x"}'))
            return _Resp({"routine": [rt]})
        if path.startswith("/v1/routines/"):
            rid = path.rsplit("/", 1)[1]
            if rid not in self.routines:
                raise urllib.error.HTTPError(req.full_url, 404, "not found", {}, io.BytesIO(b'{"error":"Routine not found"}'))
            if method == "GET":
                resp = _Resp({"routine": self.routines[rid]})
                if rid in self.edit_after_next_get:
                    self.edit_in_app(rid, **self.edit_after_next_get.pop(rid))
                return resp
            if method == "PUT":
                undeclared = _undeclared_put_keys(body)
                if undeclared:  # the spec's PutRoutinesRequest* properties; read-only keys (index, title, id...) are not among them
                    raise urllib.error.HTTPError(req.full_url, 400, "Invalid request body", {}, io.BytesIO(json.dumps(undeclared).encode()))
                rt = self._store(rid, body["routine"])
                for kind in sorted(self.put_rewrites):
                    HEVY_PUT_REWRITES[kind](rt)
                fail, self.fail_next_put = self.fail_next_put, None
                if fail == "timeout":
                    raise TimeoutError("The read operation timed out")
                if fail:
                    raise urllib.error.HTTPError(req.full_url, int(fail), "Bad Gateway", {}, io.BytesIO(b""))
                return _Resp({"routine": [rt]})
        if path == "/v1/routine_folders" and method == "GET":
            return _Resp({"page": 1, "page_count": 1, "routine_folders": self.folders})
        if path == "/v1/routine_folders" and method == "POST":
            folder = {"id": 900 + len(self.folders), "title": body["routine_folder"]["title"]}
            self.folders.append(folder)
            return _Resp({"routine_folder": folder})
        raise AssertionError(f"FakeHevy: unhandled {method} {path}")


def _sets(rt: dict):
    for ex in rt.get("exercises") or []:
        yield from ex.get("sets") or []


def _floats(rt: dict) -> None:
    for st in _sets(rt):
        for k, v in st.items():
            if isinstance(v, int) and not isinstance(v, bool):
                st[k] = float(v)
    for ex in rt.get("exercises") or []:
        if isinstance(ex.get("rest_seconds"), int):
            ex["rest_seconds"] = float(ex["rest_seconds"])


def _round_2dp(rt: dict) -> None:
    for st in _sets(rt):
        if isinstance(st.get("weight_kg"), float):
            st["weight_kg"] = round(st["weight_kg"], 2)


def _nulls(rt: dict) -> None:
    for st in _sets(rt):
        for k in _PUT_SET_KEYS:
            st.setdefault(k, None)
    for ex in rt.get("exercises") or []:
        ex["notes"] = ex.get("notes") or None


def _rpe_null(rt: dict) -> None:
    for st in _sets(rt):
        st["rpe"] = None


def _renumber_supersets(rt: dict) -> None:
    for ex in rt.get("exercises") or []:
        if ex.get("superset_id") is not None:
            ex["superset_id"] = ex["superset_id"] + 10


def _respace_text(rt: dict) -> None:
    for ex in rt.get("exercises") or []:
        if isinstance(ex.get("notes"), str):
            ex["notes"] = " ".join(ex["notes"].split())


def _empty_rep_range(rt: dict) -> None:
    for st in _sets(rt):
        if st.get("rep_range") is None:
            st["rep_range"] = {"start": None, "end": None}


def _template_titles(rt: dict) -> None:
    for ex in rt.get("exercises") or []:
        ex["title"] = f"Hevy catalogue name {ex.get('exercise_template_id')}"


def _created_at_ms(rt: dict) -> None:
    rt["created_at"] = str(rt.get("created_at") or "").replace("Z", ".000Z")


#: #6474: each a way a real Hevy store plausibly re-represents a routine on a PUT, the routine unchanged (index regeneration
#: is the fake's own `_shape_exercises`: every stored exercise and set is re-indexed 0..n, and a set's read-only `rpe` is not
#: carried by the PUT body, so it is gone from the stored routine unless `rpe_null` writes it back as null).
HEVY_PUT_REWRITES = {
    "floats": _floats,  # 20 -> 20.0, 90 -> 90.0
    "round_2dp": _round_2dp,  # a lb-entered kg float stored at 2 decimals
    "nulls": _nulls,  # a missing set key returned as null, an empty note as null
    "rpe_null": _rpe_null,  # the read-only rpe returned as null
    "superset_ids": _renumber_supersets,  # same grouping, new ids
    "respace_text": _respace_text,  # note whitespace collapsed
    "empty_rep_range": _empty_rep_range,  # null rep_range returned as an all-null object
    "template_titles": _template_titles,  # the exercise title re-derived from the template
    "created_at_ms": _created_at_ms,  # created_at re-formatted
}


def template_ids(routine: dict) -> list[str]:
    """The template ids a Hevy routine object holds, in order (the wire key stays in this fake, per the isolation test)."""
    return [e.get("exercise_template_id") for e in routine.get("exercises") or []]


def wire_exercises(*tids: str) -> list[dict]:
    """A Hevy `exercises` list carrying these template ids, one empty set each."""
    return [{"exercise_template_id": tid, "sets": [{}]} for tid in tids]


def install_hevy(monkeypatch) -> FakeHevy:
    from training import hevy_write_client as wc

    hevy = FakeHevy()
    monkeypatch.setattr(wc, "urlopen_with_retry", hevy.urlopen)
    monkeypatch.setattr(wc, "_api_key", lambda: "test-key")
    monkeypatch.setattr(wc, "MIN_INTERVAL_SECONDS", 0.0)
    return hevy


# ── the chat commit, end to end over both fakes ───────────────────────────────────────────────────────────────────────
#: Hevy's public template ids are 8-hex; these are synthetic stand-ins keyed by catalog movement.
TEMPLATE_IDS = {"db_bench_press_flat": "AAAA0001", "machine_row": "AAAA0002", "goblet_squat": "AAAA0003"}
TODAY = "2026-11-15"


def stored_ir(routine_id: str, target_date: str, archetype: str = "upper", movements=("db_bench_press_flat", "machine_row"), **kw):
    """A draft persisted through the REAL `put_versioned` into the fake store, red-team bound (#4066)."""
    from training import routine_repo
    from training.routine_ir import ExerciseBlock, RoutineSpec, Set

    from tests.redteam_binding_testkit import bind

    ir = RoutineSpec(
        routine_id=routine_id,
        target_date=target_date,
        archetype=archetype,
        title=f"{archetype.title()} — {target_date}",
        exercises=[ExerciseBlock(movement_key=m, sets=[Set(type="normal", weight_kg=20.0, reps=10)] * 3) for m in movements],
        **kw,
    )
    bind(ir)
    routine_repo.put_versioned(ir)
    return ir


def install_commit_env(monkeypatch, today: str = TODAY):
    """Everything `_action_commit` reaches that is NOT this lane's subject, held still: the movement resolver (catalog
    hints), the subtract-only gate and the week ledger (their own suites), the spec ledger (S3), and the clock."""
    from mcp import tools_hevy_routine as t

    monkeypatch.setattr(t, "_make_resolver", lambda: (lambda mk: mk[len("tmpl:") :] if mk.startswith("tmpl:") else TEMPLATE_IDS[mk]))
    monkeypatch.setattr(t, "prescription_gate", lambda ir: {"verdict": "skipped", "skipped_reason": "fixture"})
    monkeypatch.setattr(t.week_commitments, "commit_refusal", lambda ir, err: None)
    monkeypatch.setattr("mcp.routine_spec_ledger.save_routine_spec", lambda ir: {"saved": False, "reason": "fixture"})
    monkeypatch.setattr("common.pacific_time.pacific_today", lambda: today)
    monkeypatch.setattr(  # #5576: the one phase source is the PHASE#STATE row — a Foundation row, no DDB read
        "training.routine_title.read_phase_state_row", lambda *a, **k: {"stage": "foundation", "title": "Foundation", "since": "2026-11-01"}
    )
    monkeypatch.setattr("training.routine_title.EXPERIMENT_START_DATE", "2026-11-01")
    return t


def commit(routine_id: str) -> dict:
    from mcp import tools_hevy_routine as t

    return t.tool_manage_hevy_routine({"action": "commit", "routine_id": routine_id})
