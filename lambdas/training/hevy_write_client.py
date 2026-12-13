"""
hevy_write_client.py — urllib client for Hevy's write surface.

Uses life-platform/hevy-write (separate from read; Yael bundling rule).
Defensive client-side throttle (Hevy doesn't publish rate limits per
PREREQS §A.9). GET-before-PUT conflict guard via updated_at compare.

Public methods:
  list_routines, get_routine, create_routine, update_routine_with_guard
  update_title_only, verify_title_only  (#6474: the archive rename, title only)
  list_templates, get_template, create_template
  list_folders, create_folder
  get_workouts, get_workout_events  (Phase 2 adherence readback)

Exceptions:
  HevyAuthError      — 401/403   (do not retry; rotate the secret)
  HevyConflict       — updated_at mismatch on PUT (do not retry; resolve
                       conflict and re-author)
  HevyRetryable      — 429/5xx after retries exhausted (DLQ + alert)
  MovementUnmappable — re-exported from hevy_compiler
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import boto3
from common.http_retry import urlopen_with_retry
from common.secret_cache import get_secret_json

from training.hevy_compiler import MovementUnmappable  # noqa: F401  re-export

logger = logging.getLogger("hevy_write_client")

API_BASE = "https://api.hevyapp.com"
WRITE_SECRET_NAME = os.environ.get("HEVY_WRITE_SECRET", "life-platform/hevy-write")
MIN_INTERVAL_SECONDS = float(os.environ.get("HEVY_MIN_INTERVAL_SECONDS", "1.0"))

_sm = boto3.client("secretsmanager", region_name=os.environ.get("AWS_REGION", "us-west-2"))
_throttle_lock = threading.Lock()
_last_request_ts: list[float] = [0.0]


class HevyAuthError(Exception):
    pass


class HevyConflict(Exception):
    """Local IR's last-seen updated_at no longer matches Hevy. Refuses to clobber."""


class HevyRetryable(Exception):
    pass


class HevyWriteUnverified(HevyRetryable):
    """#6386: a PUT errored ambiguously (timeout, connection drop, 5xx) and a readback could not show it landed.

    NOT an in-app edit, and named apart from `HevyConflict` so the caller never reports one as the other. A subclass of
    `HevyRetryable` so an existing `except HevyRetryable` still catches it."""


class HevyOrphanCreated(Exception):
    """Hevy returned a 4xx on POST /v1/routines but ALSO created the routine
    (a quirk of Hevy's create-then-validate flow we observed on 2026-05-31:
    a body with unrecognized exercise_template_id values returned HTTP 400
    "Found invalid exercise template id" while still persisting the routine
    with title only).

    Carriers: hevy_routine_id + hevy_updated_at + the original status/body
    so the caller can link the orphan to the local IR and surface a warning
    instead of silently leaving an untracked routine behind.
    """

    def __init__(self, hevy_routine_id: str, hevy_updated_at: str | None, status: int, body: str):
        self.hevy_routine_id = hevy_routine_id
        self.hevy_updated_at = hevy_updated_at
        self.status = status
        self.body = body
        super().__init__(f"Hevy returned {status} but created routine {hevy_routine_id}")


def _api_key() -> str:
    s = get_secret_json(WRITE_SECRET_NAME, _sm)
    key = s.get("api_key") or s.get("apiKey")
    if not key:
        raise HevyAuthError(f"{WRITE_SECRET_NAME} missing api_key")
    return key


def _throttle(wait_for_interval: bool = True) -> None:
    """Hold requests `MIN_INTERVAL_SECONDS` apart. `wait_for_interval=False` (a paged routine-list READ, #6465) skips the
    sleep but still stamps the clock, so the write that follows a walk keeps its interval from the walk's last page."""
    with _throttle_lock:
        elapsed = time.time() - _last_request_ts[0]
        wait = MIN_INTERVAL_SECONDS - elapsed
        if wait > 0 and wait_for_interval:
            time.sleep(wait)
        _last_request_ts[0] = time.time()


def _request(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    query: dict[str, Any] | None = None,
    timeout: int = 30,
    throttle: bool = True,
) -> dict[str, Any]:
    url = f"{API_BASE}{path}"
    if query:
        url = f"{url}?{urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})}"
    headers = {"api-key": _api_key(), "Content-Type": "application/json", "Accept": "application/json"}
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    _throttle(wait_for_interval=throttle or method != "GET")
    # #501/X-11: only idempotent GETs get the full retry policy. A retried
    # POST/PUT after an ambiguous 5xx (Hevy applied the write, response just
    # never made it back) risks a duplicate-creation window — those mutations
    # get exactly one attempt, surfacing HevyRetryable immediately on 429/5xx
    # instead of silently re-sending the write.
    max_attempts = None if method == "GET" else 1
    try:
        with urlopen_with_retry(req, timeout=timeout, max_attempts=max_attempts) as resp:
            raw = resp.read()
            if not raw:
                return {}
            return json.loads(raw)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise HevyAuthError(f"Hevy {method} {path} → {e.code}") from e
        if e.code in (429, 500, 502, 503, 504):
            suffix = "after retries" if max_attempts is None else "not retried — non-idempotent"
            raise HevyRetryable(f"Hevy {method} {path} → {e.code} ({suffix})") from e
        raise


# ── Routines ──────────────────────────────────────────────────────────────


def list_routines(page: int = 1, page_size: int = 10, throttle: bool = True) -> dict[str, Any]:
    """One page of the routine list. `throttle=False` is for the paged lookup walk only (#6465): Hevy publishes no rate
    limit (the 1 req/s here is defensive, ARCHITECTURE.md), the workout-events feed is already paged unthrottled by
    `hevy_common.fetch_events_page`, and a GET 429 is retried with backoff by `urlopen_with_retry`."""
    return _request("GET", "/v1/routines", query={"page": page, "pageSize": page_size}, throttle=throttle)


def get_routine(routine_id: str) -> dict[str, Any]:
    return _request("GET", f"/v1/routines/{routine_id}")


_ORPHAN_PROBE_WINDOW_SECONDS = 180

#: Routines per page of the lookup walk — Hevy's cap on /v1/routines (`HEVY_MAX_PAGE_SIZE`, #3670).
FIND_PAGE_SIZE = 10

#: Runaway ceiling for `iter_routines` — 100 pages x 10 = 1,000 routines, about ten times the account on 2026-12-06
#: (105). It bounds a walk that would otherwise never end (a mis-reported `page_count`, or a listing that keeps serving
#: fresh ids) so a Lambda cannot spin to its timeout. It is NOT a horizon the lookup quietly stops at: a walk that needs
#: more pages RAISES `RoutineListTruncated`, because a lookup that stopped short and answered "not found" is exactly the
#: duplicate POST #6465 removed. `ROUTINE_PAGE_HEADROOM` is the fraction of the ceiling past which every walk logs a warning.
ROUTINE_PAGE_LIMIT = 100
ROUTINE_PAGE_HEADROOM = 0.8


class RoutineListTruncated(RuntimeError):
    """The routine walk hit `ROUTINE_PAGE_LIMIT` with more pages still to read (#6465). Never a "not found": the
    fail-soft callers log it and proceed as on any unreadable list, the strict caller turns it into `HevyRetryable`."""


def _created_epoch(routine: dict[str, Any]) -> float | None:
    from common.pacific_time import parse_iso_utc  # #1964: THE ISO parser (aware; a tz-less stamp is UTC)

    when = parse_iso_utc(routine.get("created_at"))
    return when.timestamp() if when else None


def _norm_title(title: Any) -> str:
    return " ".join(str(title or "").split()).lower()


def iter_routines():
    """Every routine on the account, page by page, to the `page_count` Hevy reports (#6465). Raises what a read raises.

    No silent page cap. The cap this replaced (10 pages x 10 = 100 routines) was the idempotency mechanism's horizon,
    and Hevy lists routines FOLDER BY FOLDER (newest first within a folder), so a fresh routine in a later folder sits
    deep in the list: on 2026-11-30 the account held 101 routines, the newest Lower routine at row ~84, and the cap
    would have stopped seeing it within weeks — a replayed commit then POSTs a duplicate. The bound is the account's
    own `page_count` (the largest any page reported, so a routine added mid-walk still gets its page); a page with no
    `page_count` continues only while it is full, and a page that adds no routine the walk has not already seen ends it
    (a listing that ignores `page` would otherwise repeat forever). A walk that still has pages to read at
    `ROUTINE_PAGE_LIMIT` raises `RoutineListTruncated` — explicit, never a truncated "not found" — and an account whose
    `page_count` passes `ROUTINE_PAGE_HEADROOM` of the ceiling logs a warning on every walk, long before the raise.
    Every page is read without the 1 s write throttle (the clock is still stamped, so the write after a walk keeps its
    interval)."""
    page, page_count = 1, 0
    seen: set = set()
    warned = False
    while True:
        listing = list_routines(page=page, page_size=FIND_PAGE_SIZE, throttle=False)
        batch = listing.get("routines") or []
        fresh = [r for r in batch if r.get("id") not in seen]
        if batch and not fresh:
            logger.warning(f"iter_routines: page {page} repeats routines already read — the listing is not paging; stopping")
            return
        seen.update(r.get("id") for r in batch)
        yield from batch
        try:
            page_count = max(page_count, int(listing.get("page_count") or 0))
        except (TypeError, ValueError):
            pass
        if not warned and page_count >= ROUTINE_PAGE_LIMIT * ROUTINE_PAGE_HEADROOM:
            warned = True
            logger.warning(f"iter_routines: the account reports {page_count} routine pages; the walk's ceiling is {ROUTINE_PAGE_LIMIT}")
        more = page < page_count if page_count else len(batch) >= FIND_PAGE_SIZE
        if not batch or not more:
            return
        if page >= ROUTINE_PAGE_LIMIT:
            raise RoutineListTruncated(
                f"routine walk stopped at the {ROUTINE_PAGE_LIMIT}-page ceiling with more to read "
                f"(page_count={page_count or 'unreported'}); a lookup this short cannot say a routine is absent"
            )
        page += 1


def _find_by_title(title: str, created_after: float | None = None) -> dict[str, Any] | None:
    """The first routine titled `title` (case/whitespace-normalised) across EVERY page, optionally only one created at
    or after `created_after` (epoch seconds). Raises what the walk raises — the fail-soft decision is the caller's."""
    target = _norm_title(title)
    for r in iter_routines():
        if _norm_title(r.get("title")) != target:
            continue
        created = _created_epoch(r)
        if created_after is None or created is None or created >= created_after:
            return r
    return None


def _maybe_recover_orphan(title: str | None, http_error: urllib.error.HTTPError) -> None:
    """Look for a routine matching `title` created in the last few minutes.

    Hevy can return HTTP 4xx on POST /v1/routines AND still persist the
    routine — observed 2026-05-31 with bad exercise_template_id values.
    If we find a match within the probe window, raise HevyOrphanCreated so
    the caller can link the id; otherwise return None (caller re-raises the
    original HTTPError). #6465: the probe walks every page — it read page 1 only, and a routine lands at the head of
    its FOLDER, not of the list.
    """
    if not title:
        return
    try:
        r = _find_by_title(title, created_after=time.time() - _ORPHAN_PROBE_WINDOW_SECONDS)
    except Exception:  # noqa: BLE001 — an unreadable list recovers nothing; the caller re-raises the 4xx
        return
    if r is None:
        return
    try:
        body_text = (http_error.read() or b"").decode("utf-8", errors="replace")
    except Exception:
        body_text = ""
    raise HevyOrphanCreated(hevy_routine_id=r.get("id"), hevy_updated_at=r.get("updated_at"), status=http_error.code, body=body_text)


def find_routine_by_title(title: str | None, strict: bool = False) -> dict[str, Any] | None:
    """The account's routine with this exact (case/whitespace-normalised) title, or None.

    Hevy publishes no idempotency key, so this read IS the idempotency mechanism for
    `create_routine` (#3115) — the same find-or-create shape `_ensure_folder` and the
    template resolver already use, which the routine create was the one write missing.
    It walks EVERY page (`iter_routines`, #6465): a lookup that stops short of the
    account's last routine is a duplicate POST waiting for the list to grow.

    Exact-title identity is sound here because the compiler renders titles through
    `routine_title.format_title` (`Phase - Type - N - Y`), so a genuinely new session
    gets a new counter and a re-push of the SAME session renders the same string. It is
    the same identity `_maybe_recover_orphan` has always used to recognise a 4xx-but-
    created routine. Fail-soft: any read error returns None and the POST proceeds —
    a duplicate routine is recoverable, a blocked push is a session Matthew can't train.
    `strict=True` (#6465) raises `HevyRetryable` instead: a caller that KNOWS an earlier
    POST of this routine may have landed (`routine_identity.create_once`'s pending row)
    must not POST blind.
    """
    if not title:
        return None
    try:
        return _find_by_title(title)
    except Exception as e:  # noqa: BLE001 — never block a push on a lookup (unless the caller said strict)
        if strict:
            raise HevyRetryable(f"routine lookup for {title!r} failed ({type(e).__name__}: {e}); an earlier push may have landed") from e
        logger.warning(f"find_routine_by_title({title!r}) lookup failed; POST proceeds: {e}")
        return None


def create_routine(body: dict[str, Any]) -> dict[str, Any]:
    """POST a new routine — find-or-create, never blind-create (#3115).

    A replayed commit (client timeout, cron re-run, retried MCP call) used to POST a
    second routine, because Hevy mints a fresh id per call and offers no idempotency
    header. The pre-flight title lookup makes the call converge instead: if the routine
    is already there, its id is returned and NOTHING is written remotely.

    Deliberately a link, not a PUT: an update here would have no `expected_updated_at`
    to check against, so it could clobber an edit Matthew made in the Hevy app — the
    exact thing `update_routine_with_guard` exists to refuse. The linked id means the
    NEXT commit takes the guarded update branch, which is where a content change belongs.
    """
    title = (body.get("routine") or {}).get("title") if isinstance(body, dict) else None
    existing = find_routine_by_title(title)
    if existing:
        logger.warning(f"routine {title!r} already exists in Hevy (id={existing.get('id')}) — linking, not creating a second one (#3115)")
        return {"routine": existing, "linked_existing": True}
    try:
        return _request("POST", "/v1/routines", body=body)
    except urllib.error.HTTPError as e:
        # Auth + retryable are already wrapped by _request; anything else that
        # surfaces here is a non-retryable 4xx (typically 400/422). Probe for
        # an orphan-created routine matching the title.
        _maybe_recover_orphan(title, e)
        raise


def routine_of(payload: dict[str, Any]) -> dict[str, Any]:
    """The routine object of a Hevy routine payload: `{"routine": {...}}`, `{"routine": [{...}]}` or the bare object."""
    rt = payload.get("routine", payload) if isinstance(payload, dict) else {}
    if isinstance(rt, list):
        rt = rt[0] if rt else {}
    return rt if isinstance(rt, dict) else {}


def update_routine_with_guard(routine_id: str, body: dict[str, Any], expected_updated_at: str | None) -> dict[str, Any]:
    """GET-before-PUT conflict guard. Refuses to clobber if remote updated_at moved.

    #6386, two halves of one defect (a PUT that errored but landed left `hevy_updated_at` stale, so the NEXT commit read
    its own write as an in-app edit and locked the routine out):
      * a moved `updated_at` whose content already IS this body is our own earlier write — no edit to clobber — so the
        PUT proceeds; only a moved timestamp over DIFFERENT content is `HevyConflict`;
      * an ambiguous PUT failure (timeout, dropped connection, 5xx) is reconciled by reading the routine back: when Hevy
        holds this body and `updated_at` moved, the write landed and the readback is returned as the response (so the
        caller advances `hevy_updated_at`); otherwise `HevyWriteUnverified`, never a conflict.
    """
    if expected_updated_at:
        remote_routine = routine_of(get_routine(routine_id))
        remote_updated = remote_routine.get("updated_at")
        if remote_updated and remote_updated != expected_updated_at:
            if not holds_body(remote_routine, body):
                raise HevyConflict(
                    f"routine {routine_id}: expected updated_at={expected_updated_at} but remote is {remote_updated} and its "
                    "content differs from this routine (an in-app edit)"
                )
            logger.info(f"routine {routine_id}: updated_at moved but Hevy already holds this content — our own earlier write (#6386)")
    try:
        return _request("PUT", f"/v1/routines/{routine_id}", body=body)
    except urllib.error.HTTPError:
        raise  # a definite 4xx: the caller reads Hevy's rejection body
    except (HevyRetryable, urllib.error.URLError, TimeoutError, ConnectionError) as e:
        return _reconcile_ambiguous_put(routine_id, body, expected_updated_at, e)


def _reconcile_ambiguous_put(routine_id: str, body: dict[str, Any], expected_updated_at: str | None, error: Exception) -> dict[str, Any]:
    """#6386: did the PUT that just errored land? Read it back; the readback IS the response when it did."""
    check = verify_commit_landed(routine_id, body, expected_updated_at)
    if check.get("verified"):
        logger.warning(f"PUT {routine_id} errored ({type(error).__name__}) but landed — reconciled updated_at={check.get('updated_at')}")
        return {
            "routine": {"id": routine_id, "updated_at": check.get("updated_at"), "folder_id": check.get("folder_id")},
            "reconciled": True,
        }
    raise HevyWriteUnverified(
        f"PUT routine {routine_id} errored ({type(error).__name__}: {error}) and a readback does not show it landed "
        f"({check.get('reason')}). This is NOT an in-app edit — re-run the commit."
    ) from error


def update_title_only(routine_id: str, body: dict[str, Any], live_routine: dict[str, Any]) -> dict[str, Any]:
    """PUT a title-only body built from `live_routine` (`hevy_compiler.title_only_update_body`, #6474), guarded STRICTLY.

    Hevy's API has no conditional PUT (no ETag, no If-Match in the spec), so the guard is a re-read immediately before the
    PUT: the routine's `updated_at` must still be the one `live_routine` was read at, or `HevyConflict` — something edited
    it between the read and this write, and the body no longer holds that edit. Stricter than `update_routine_with_guard`
    on purpose: there is no "our own earlier write" case here (a title-only body IS the live routine), and #6386's
    `holds_body` compares template ids, notes, rest and set COUNTS, so it would let a weight edit through. A routine read
    with no `updated_at` cannot be guarded and is refused the same way. An ambiguous PUT failure is reconciled by
    `verify_title_only`, as `_reconcile_ambiguous_put` does for a compiled body."""
    expected = str(live_routine.get("updated_at") or "")
    if not expected:
        raise HevyConflict(f"routine {routine_id}: the read carried no updated_at — nothing to guard a title-only PUT on")
    remote = str(routine_of(get_routine(routine_id)).get("updated_at") or "")
    if remote != expected:
        raise HevyConflict(f"routine {routine_id}: updated_at moved from {expected} to {remote} since it was read — edited meanwhile")
    try:
        return _request("PUT", f"/v1/routines/{routine_id}", body=body)
    except urllib.error.HTTPError:
        raise  # a definite 4xx: the caller reads Hevy's rejection
    except (HevyRetryable, urllib.error.URLError, TimeoutError, ConnectionError) as e:
        title = str((body.get("routine") or {}).get("title") or "")
        check = verify_title_only(routine_id, live_routine, title)
        if check.get("verified"):
            logger.warning(f"PUT {routine_id} (title only) errored ({type(e).__name__}) but landed — updated_at={check.get('updated_at')}")
            return {"routine": {"id": routine_id, "updated_at": check.get("updated_at")}, "reconciled": True}
        raise HevyWriteUnverified(
            f"PUT routine {routine_id} (title only) errored ({type(e).__name__}: {e}) and a readback does not show it landed "
            f"({check.get('reason')}). This is NOT an in-app edit — re-run."
        ) from e


#: #6474: two numbers in a Hevy routine (kg, reps, seconds, metres, a rep-range end) are the same number within this. A
#: lb-entered load is a long kg float that a store may round; 0.01 is far below any real change (the smallest plate step is
#: ~0.23 kg, a rep is 1), so a rounding never reads as an edit and an edit never reads as a rounding.
TITLE_ONLY_NUMBER_TOLERANCE = 0.01
#: How many field names a readback result carries per list (each a pattern with a count, never a value).
_READBACK_NAME_CAP = 12


def _norm_text(s: str) -> str:
    """Unicode-NFC and whitespace-collapsed: the same text, however a store re-spaces or re-composes it (#3938's note rule)."""
    import unicodedata

    return " ".join(unicodedata.normalize("NFC", s).split())


def _norm_value(v: Any) -> Any:
    """A PUT-able value as a comparison sees it (#6474): None, missing, an empty or blank string and an object whose every
    member is empty are ONE value (nothing) — a store may write any of them for "not set"."""
    if v is None:
        return None
    if isinstance(v, str):
        return _norm_text(v) or None
    if isinstance(v, dict):
        kept = {k: x for k, x in ((k, _norm_value(x)) for k, x in v.items()) if x is not None}
        return kept or None
    return v


def _same_value(a: Any, b: Any) -> bool:
    """Equal after `_norm_value`, numbers numerically (20 == 20.0, within `TITLE_ONLY_NUMBER_TOLERANCE`)."""
    a, b = _norm_value(a), _norm_value(b)
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= TITLE_ONLY_NUMBER_TOLERANCE
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(_same_value(a[k], b[k]) for k in a)
    return a == b


def _raw_differs(a: dict, b: dict, key: str) -> bool:
    """The two reads disagree byte-wise on `key` — presence, type or value (20 vs 20.0, null vs missing)."""
    if (key in a) != (key in b):
        return True
    return json.dumps(a.get(key), sort_keys=True, default=str) != json.dumps(b.get(key), sort_keys=True, default=str)


def _superset_groups(exercises: list) -> list:
    """Each exercise's superset as the order its group first appears (None = no superset): the GROUPING the PUT carries,
    so a store that renumbers superset ids (0, 1 -> 1, 2) reads as unchanged and a regrouping does not."""
    seen: dict[str, int] = {}
    out: list = []
    for ex in exercises:
        sid = _norm_value(ex.get("superset_id")) if isinstance(ex, dict) else None
        if sid is None:
            out.append(None)
            continue
        key = repr(float(sid)) if isinstance(sid, (int, float)) and not isinstance(sid, bool) else repr(sid)
        out.append(seen.setdefault(key, len(seen)))
    return out


def _named(names: list[str]) -> list[str]:
    """Field paths collapsed to patterns with a count (`exercises[*].sets[*].rpe x6`), capped — names only, never values."""
    import re

    counts: dict[str, int] = {}
    for n in names:
        pat = re.sub(r"\[\d+\]", "[*]", n)
        counts[pat] = counts.get(pat, 0) + 1
    out = [p if c == 1 else f"{p} x{c}" for p, c in counts.items()]
    return out[:_READBACK_NAME_CAP] + ([f"(+{len(out) - _READBACK_NAME_CAP} more)"] if len(out) > _READBACK_NAME_CAP else [])


def title_only_differences(before: dict[str, Any], after: dict[str, Any]) -> dict[str, list[str]]:
    """How the routine Hevy holds after a title-only PUT (`after`) differs from the read the body was built from (`before`),
    by field NAME (#6474). Three lists, each of patterns, never values (loads and reps are health-adjacent; these reach logs):

      * `differs` — a PUT-ABLE field (`hevy_compiler.PUT_EXERCISE_FIELDS` / `PUT_SET_FIELDS`, the keys the body carried)
        that is not the same value (`_same_value`), the exercise or set count, or the superset grouping. Any entry means
        the routine Hevy holds is not his routine renamed.
      * `tolerated` — a PUT-able field equal after normalisation but not byte-for-byte (20 vs 20.0, null vs missing,
        re-spaced text, renumbered superset ids). Not a change; named so the next live run shows what Hevy rewrites.
      * `unchecked` — a field the PUT cannot carry that differs: the routine's own keys other than its title (`folder_id`,
        `created_at`, `updated_at`, any key the spec does not declare) and each exercise's or set's read-only keys
        (`index`, the template `title`, `rpe`, ...). Hevy regenerates these on a write, so they are not compared; named.

    The 2026-12-13 live run: all 5 renames landed and this check, comparing every read field including the read-only ones,
    called each one unverified."""
    from training.hevy_compiler import PUT_EXERCISE_FIELDS, PUT_SET_FIELDS

    differs: list[str] = []
    tolerated: list[str] = []
    unchecked: list[str] = []

    def put_able(a: dict, b: dict, key: str, name: str, same: bool | None = None) -> None:
        if not (_same_value(a.get(key), b.get(key)) if same is None else same):
            differs.append(name)
        elif _raw_differs(a, b, key):
            tolerated.append(name)

    for k in sorted((set(before) | set(after)) - {"title", "exercises"}):
        if _raw_differs(before, after, k) and k != "updated_at":
            unchecked.append(k)
    b_ex = [e for e in (before.get("exercises") or []) if isinstance(e, dict)]
    a_ex = [e for e in (after.get("exercises") or []) if isinstance(e, dict)]
    if len(b_ex) != len(a_ex):
        differs.append("exercises (count)")
        return {"differs": _named(differs), "tolerated": _named(tolerated), "unchecked": _named(unchecked)}
    b_groups, a_groups = _superset_groups(b_ex), _superset_groups(a_ex)
    for i, (be, ae) in enumerate(zip(b_ex, a_ex)):
        for k in sorted((set(be) | set(ae)) - {"sets"}):
            name = f"exercises[{i}].{k}"
            if k == "superset_id":
                put_able(be, ae, k, name, same=b_groups[i] == a_groups[i])
            elif k in PUT_EXERCISE_FIELDS:
                put_able(be, ae, k, name)
            elif _raw_differs(be, ae, k):
                unchecked.append(name)
        b_sets = [x for x in (be.get("sets") or []) if isinstance(x, dict)]
        a_sets = [x for x in (ae.get("sets") or []) if isinstance(x, dict)]
        if len(b_sets) != len(a_sets):
            differs.append(f"exercises[{i}].sets (count)")
            continue
        for j, (bs, as_) in enumerate(zip(b_sets, a_sets)):
            for k in sorted(set(bs) | set(as_)):
                name = f"exercises[{i}].sets[{j}].{k}"
                if k in PUT_SET_FIELDS:
                    put_able(bs, as_, k, name)
                elif _raw_differs(bs, as_, k):
                    unchecked.append(name)
    return {"differs": _named(differs), "tolerated": _named(tolerated), "unchecked": _named(unchecked)}


def verify_title_only(routine_id: str, live_before: dict[str, Any], title: str) -> dict[str, Any]:
    """Read the routine back after a title-only PUT and say whether it is the routine it was read as, renamed (#6474; the
    #3718 rule — a 200 is not evidence of state).

    Verified when Hevy now shows `title` (whitespace/Unicode-normalised) and every PUT-ABLE field — the fields the body
    carried, each exercise and set — is the same value as in the read the body was built from (`title_only_differences`:
    numbers numerically, None = missing = empty). Read-only fields (ids, `index`, the exercise `title`, `created_at`,
    `folder_id`, `rpe`) are NOT compared: Hevy regenerates them on a write, and comparing them made the 2026-12-13 live run
    report all 5 landed renames unverified. They are named in the result instead (`unchecked`), as are values equal only
    after normalisation (`tolerated`), so a live run records what Hevy rewrote — by field name, never by value.

    `updated_at` moving is not required when the title changed: the read did not carry this title, so Hevy showing it IS
    the write. Only when the title was already the new one (it proves nothing) must `updated_at` have moved.

    `reason` (on failure) names the failing comparison and field names only — it reaches the archive result and its log."""
    out: dict[str, Any] = {"verified": False, "reason": None, "updated_at": None, "title": None}
    try:
        rt = routine_of(get_routine(routine_id))
    except Exception as e:  # noqa: BLE001 - an unreadable routine is an unverified one
        out["reason"] = f"readback failed ({type(e).__name__}: {e})"
        return _logged(routine_id, out)
    if not rt:
        out["reason"] = "readback returned no routine"
        return _logged(routine_id, out)
    out["updated_at"] = rt.get("updated_at")
    shown, wanted, was = (_norm_text(str(x or "")) for x in (rt.get("title"), title, live_before.get("title")))
    if shown != wanted:
        which = "Hevy still shows the title it was read with" if shown == was else "Hevy shows a different title"
        out["reason"] = f"title not applied ({which})"
        return _logged(routine_id, out)
    out["title"] = str(rt.get("title") or "").strip()
    diff = title_only_differences(live_before, rt)
    out["tolerated"], out["unchecked"] = diff["tolerated"], diff["unchecked"]
    if diff["differs"]:
        out["differs"] = diff["differs"]
        out["reason"] = f"not a title-only change — {', '.join(diff['differs'])} differ from the routine it was built from"
        return _logged(routine_id, out)
    if was == wanted and str(rt.get("updated_at") or "") == str(live_before.get("updated_at") or ""):
        out["reason"] = (
            f"updated_at did not move (still {live_before.get('updated_at')}) and the title was already this one — no write shown"
        )
        return _logged(routine_id, out)
    out["verified"] = True
    return _logged(routine_id, out)


def _logged(routine_id: str, check: dict[str, Any]) -> dict[str, Any]:
    """One log line per title-only readback, names only: the failure reason, or what a verified readback tolerated or did
    not compare (the evidence the 2026-12-13 run lacked)."""
    if not check.get("verified"):
        logger.warning(f"title-only readback of {routine_id} NOT verified: {check.get('reason')}")
    elif check.get("tolerated") or check.get("unchecked"):
        logger.warning(
            f"title-only readback of {routine_id} verified; tolerated={check.get('tolerated')} unchecked={check.get('unchecked')}"
        )
    return check


# ── Exercise templates ────────────────────────────────────────────────────


# #3718 — wire-contract facts, stated once, beside the client that knows them.
UPDATE_BRANCH_NOTE = (
    "update — this commit targeted an EXISTING routine. folder_id is create-only in "
    "Hevy, so the routine cannot move folders no matter what this result says."
)
UNVERIFIED_NOTE = (
    "NOT VERIFIED: {reason}. The write was acknowledged by Hevy but a readback does not "
    "show it. Do NOT tell the athlete this session is ready — check the routine in the "
    "app before relying on it."
)


def _norm_note(text) -> str:
    return " ".join(str(text or "").split())


def _exercise_field_mismatches(sent_exercises: list, live_exercises: list) -> list[str]:
    """#3938: per-exercise, for the fields the readback carries: notes (whitespace-normalised),
    rest_seconds, and the set count. Only fields PRESENT in both sides are compared — a field the
    readback lacks is `unverifiable`, not a mismatch."""
    out: list[str] = []
    for i, (s_ex, l_ex) in enumerate(zip(sent_exercises, live_exercises)):
        if "notes" in s_ex and "notes" in l_ex and _norm_note(s_ex.get("notes")) != _norm_note(l_ex.get("notes")):
            out.append(
                f"exercises[{i}].notes differ (sent {len(str(s_ex.get('notes') or ''))} chars, Hevy holds {len(str(l_ex.get('notes') or ''))})"
            )
        if (
            "rest_seconds" in s_ex
            and "rest_seconds" in l_ex
            and s_ex.get("rest_seconds") is not None
            and s_ex.get("rest_seconds") != l_ex.get("rest_seconds")
        ):
            out.append(f"exercises[{i}].rest_seconds differ (sent {s_ex.get('rest_seconds')}, Hevy holds {l_ex.get('rest_seconds')})")
        if "sets" in s_ex and "sets" in l_ex and len(s_ex.get("sets") or []) != len(l_ex.get("sets") or []):
            out.append(f"exercises[{i}].sets count differs (sent {len(s_ex.get('sets') or [])}, Hevy holds {len(l_ex.get('sets') or [])})")
    return out


def readback_fields(check: dict, took_update_branch: bool) -> dict:
    """The commit-result keys that describe what Hevy ACTUALLY holds (#3718).

    Assembled here so the wire facts and the words describing them live together,
    and so a caller cannot report a verified commit while omitting the readback.
    `branch` appears only on the update path, where the folder provably cannot move.
    """
    out = {
        "verified": bool(check.get("verified")),
        "hevy_folder_id": check.get("folder_id"),
        "hevy_updated_at": check.get("updated_at"),
    }
    if took_update_branch:
        out["branch"] = UPDATE_BRANCH_NOTE
    # #3938: sent-but-unreturned fields ride in the result by name; a quiet commit stays quiet.
    if check.get("unverifiable"):
        out["unverifiable"] = list(check["unverifiable"])
    if check.get("mismatches"):
        out["mismatches"] = list(check["mismatches"])
    return out


def content_mismatch(body: dict, rt: dict) -> tuple[str, list[str]] | None:
    """Why the routine Hevy holds (`rt`) is NOT the routine this body sends — `(reason, field mismatches)` — or None
    when it is. Template ids in order, then every per-exercise field the readback carries (#3938). The one content
    comparison: the commit readback (#3718), the ambiguous-PUT reconcile (#6386) and the title-link ownership check
    (#6371) all read it."""
    sent_routine: dict[str, Any] = body["routine"] if isinstance(body.get("routine"), dict) else body
    sent_exercises = sent_routine.get("exercises", []) or []
    live_exercises = rt.get("exercises") or []
    sent = [str(e.get("exercise_template_id")) for e in sent_exercises]
    live = [str(e.get("exercise_template_id")) for e in live_exercises]
    if sent and live != sent:
        return f"content mismatch — sent {len(sent)} exercise(s), Hevy holds {len(live)}", []
    # #3938: notes and rest_seconds are where the gym-readable text lives, so a note that did not
    # land (truncated, dropped) is a write that did not apply, not a detail.
    mismatches = _exercise_field_mismatches(sent_exercises, live_exercises)
    if mismatches:
        return "content mismatch — " + "; ".join(mismatches[:3]), mismatches
    return None


def holds_body(rt: dict, body: dict) -> bool:
    """True when the routine Hevy holds (`rt`) IS this body — at least one exercise sent, and no content mismatch.
    The ownership tests (#6386's guard, #6371's link) read this; an empty body proves nothing, so it never matches."""
    sent_routine: dict[str, Any] = body["routine"] if isinstance(body.get("routine"), dict) else body
    return bool(sent_routine.get("exercises")) and bool(rt.get("exercises")) and content_mismatch(body, rt) is None


def verify_commit_landed(routine_id: str, body: dict, before_updated_at: str | None) -> dict:
    """Read the routine back from Hevy and say whether the write actually landed (#3718).

    Lives HERE, not in the MCP tool layer: `exercise_template_id` is Hevy wire
    schema, and tests/test_hevy_compiler_isolation.py holds that such knowledge
    stays in hevy_compiler.py / this client. The guard was right — the client
    owning "did this write land" is the correct shape anyway.

    THE INCIDENT. On 2026-09-08 a commit reported "Pushed. Foundation - Legs -
    1 - 3, filed in your Legs folder." The IR recorded hevy_routine_id, an
    hevy_folder_id of 3087819 (Legs) and hevy_pushed_at 23:00:03Z. Read live 29
    minutes later, that routine was in folder 3087806 (Archive), its updated_at
    was still 2026-09-07T04:05:50Z, and its contents were June's. Nothing
    reached Hevy, the owner was told it had, and he would have discovered it at
    the gym.

    The response to a write is the API agreeing it received a request. It is
    not evidence of state. This asks Hevy what it now holds and compares it to
    what we sent — template ids and set counts, plus whether updated_at moved.
    """
    out: dict[str, Any] = {"verified": False, "reason": None, "folder_id": None, "updated_at": None, "unverifiable": []}
    if not routine_id:
        out["reason"] = "no routine id returned"
        return out
    try:
        got = get_routine(routine_id)
    except Exception as e:  # noqa: BLE001 - an unreadable routine is an unverified one
        out["reason"] = f"readback failed ({type(e).__name__}: {e})"
        return out
    rt = routine_of(got)
    if not rt:
        out["reason"] = "readback returned no routine"
        return out

    out["folder_id"] = rt.get("folder_id")
    out["updated_at"] = rt.get("updated_at")

    sent_routine: dict[str, Any] = body["routine"] if isinstance(body.get("routine"), dict) else body
    # #3938: a field we SENT that the readback does not carry cannot be verified — say so by
    # name instead of passing over it in silence. Routine-level `notes` was exactly this for
    # the life of the feature (Hevy's routine object has no such field; the write is dropped).
    out["unverifiable"] = sorted(k for k in sent_routine if k not in rt)
    mismatch = content_mismatch(body, rt)
    if mismatch is not None:
        out["reason"] = mismatch[0]
        if mismatch[1]:
            out["mismatches"] = mismatch[1]
        return out
    if before_updated_at and str(rt.get("updated_at") or "") == str(before_updated_at):
        # The decisive check for the #3718 case: a PUT that changed nothing.
        out["reason"] = f"updated_at did not move (still {before_updated_at}) — the write did not apply"
        return out

    out["verified"] = True
    return out


def list_templates(page: int = 1, page_size: int = 100) -> dict[str, Any]:
    return _request("GET", "/v1/exercise_templates", query={"page": page, "pageSize": page_size})


def get_template(template_id: str) -> dict[str, Any]:
    return _request("GET", f"/v1/exercise_templates/{template_id}")


def create_template(body: dict[str, Any]) -> dict[str, Any]:
    return _request("POST", "/v1/exercise_templates", body=body)


# ── Folders ───────────────────────────────────────────────────────────────


# Hevy caps pageSize at 10 on every collection endpoint EXCEPT /v1/exercise_templates
# (verified live at 100). This default was 50 and 400'd every call for months (#3670):
#   pageSize=10 -> 200 · pageSize=11 -> 400 {"error":"pageSize must be less than or equal to 10"}
# _ensure_folder swallowed the 400, so every routine was created in the account root.
# Do not raise this above 10 — see scripts/diag_hevy_folders.py for the live sweep.
HEVY_MAX_PAGE_SIZE = 10


def list_folders(page: int = 1, page_size: int = HEVY_MAX_PAGE_SIZE) -> dict[str, Any]:
    return _request("GET", "/v1/routine_folders", query={"page": page, "pageSize": page_size})


#: Page ceiling for `list_all_folders` — 20 pages x 10 = 200 folders. A bound so a
#: mis-reported `page_count` cannot spin the client, NOT an expectation about the
#: account. A truncated sweep is reported by `folders_truncated`, never silently.
FOLDER_PAGE_LIMIT = 20


def list_all_folders(max_pages: int = FOLDER_PAGE_LIMIT) -> tuple[list[dict[str, Any]], bool]:
    """Every routine folder, walked across pages. Returns ``(folders, truncated)``.

    Why this exists (#3670, the half the page_size fix does NOT cover): capping
    `pageSize` at 10 makes the call 200 instead of 400, but it also makes ONE page
    a strictly smaller window than the broken `pageSize=50` ever asked for. A
    caller that reads page 1 only is correct exactly while the account holds <= 10
    folders; at 11 the target folder can sit on page 2, the find-or-create scan
    misses it, and the "fix" quietly creates a DUPLICATE folder instead of filing
    into the existing one. That is a worse failure than the 400, because it looks
    like success in Hevy too.

    Raises whatever `list_folders` raises — the fail-soft decision belongs to the
    caller (`hevy_routine_commit_report.ensure_folder`), which must name the miss
    in its own result rather than swallow it.
    """
    folders: list[dict[str, Any]] = []
    page = 1
    while True:
        payload = list_folders(page=page)
        batch = payload.get("routine_folders") or payload.get("folders") or []
        folders.extend(batch)
        try:
            page_count = int(payload.get("page_count") or 1)
        except (TypeError, ValueError):
            page_count = 1
        if not batch or page >= page_count:
            return folders, False
        if page >= max_pages:
            logger.warning(f"list_all_folders stopped at the {max_pages}-page bound (page_count={page_count})")
            return folders, True
        page += 1


def create_folder(title: str) -> dict[str, Any]:
    return _request("POST", "/v1/routine_folders", body={"routine_folder": {"title": title}})


# ── Workouts + events (Phase 2 readback) ──────────────────────────────────


def get_workouts(page: int = 1, page_size: int = 10) -> dict[str, Any]:
    return _request("GET", "/v1/workouts", query={"page": page, "pageSize": page_size})


def get_workout_events(since: str, page: int = 1, page_size: int = 10) -> dict[str, Any]:
    """ISO-8601 since cursor; returns events with type=updated|deleted."""
    return _request("GET", "/v1/workouts/events", query={"page": page, "pageSize": page_size, "since": since})


# ── Test seam ─────────────────────────────────────────────────────────────


def _reset_throttle_for_tests() -> None:
    with _throttle_lock:
        _last_request_ts[0] = 0.0
