#!/usr/bin/env python3
"""backfill_adherence_regrade_2026_11.py — re-grade the stored Hevy adherence with the 2026-11-29 fixes (lane E, #6422).

Five fixes change what `health.adherence_calc.derive_adherence` stores on a workout row:

  * #6382 — the date fallback matches only a routine that reached Hevy and is not archived (`routine_repo.
    list_by_date_range(pushed_only=True)`): the 11-19 session was graded against a never-pushed draft, 09-27 was
    `ambiguous` across three archived routines.
  * #6379 — a same-purpose lift done in place of a missing slot fills the slot (`adherence_lift_swap`): the pec-deck
    sessions read `missing` + `extra` for one movement.
  * #6384 (+ #6025) — the catalog's primary muscle is the exercise library's (`per_muscle` credited Hevy's label: the Pallof press
    `shoulders`, the linear leg press `other`, and — the 2026-11-29 sweep — every generated entry whose library target maps
    unambiguously); the farmers walk credits traps (`back`) and the kettlebell deadlift's sets count toward glutes (owner
    rulings 2026-11-29 on #6014); and the kettlebell deadlift's slot reads only his own 'Deadlift (Kettlebell)' template, so
    a sumo deadlift logged under Hevy's Sumo Deadlift no longer fills it (#6025).
  * #6422 — a workout started from a Hevy routine grades against the platform routine committed to that Hevy id most
    recently BEFORE the workout began (`routine_repo.routine_for_hevy_id_at`), not the id's latest link for all time:
    Hevy reused one id for a June and a September routine, and the repaired map (#6381) named September for both.
  * #5796 (#5505, owner rulings 2026-11-08 and 2026-11-11) — a cardio machine swap paired with the missing programmed
    block is graded under the ONE counting rule the weekly conditioning count reads (`cardio_menu.swap_counts`): met at
    the logged RPE (set row, else his note), `done_effort_not_logged` with no RPE, never met on heart rate; and a
    programmed cardio block reads the RPE his note logs. Merged 2026-11-11 (PR #5809); rows graded before it, and every
    row lane E did not rewrite, still carry the carve-out's cardio `no`. Last in the order so the lane-E indices stand.
  * #6477 (owner ruling 5, 2026-11-30, superseding #5796's "never met on heart rate") — a cardio block's ride-scoped
    heart rate and the settings he writes are effort evidence (`training.cardio_effort.evidence`; a note RPE overrides).
    The step re-derives each row's cardio-HR join read-only (`cardio_hr_store.derive`: it now carries `ride_hr`, the fixed
    ride-scoped WHOOP join) and grades with it; the heart-rate anchor is read from the same re-derived rows
    (`exercise_history.cardio_sessions`), so a historical row is judged against the anchor that stood on its own date.

For every live workout row the script re-derives adherence from the row's RAW Hevy payload (`raw_ref`, S3 — the same
input ingestion graded) seven times, switching the fixes on one at a time, so each change is attributed to the fix that
made it: `v0` (all off) -> `+#6382` -> `+#6379` -> `+#6384` -> `+#6422` -> `+#5796` -> `+#6477` (= the code as merged).
The compared fields include the CARDIO verdict (`as_prescribed_by_kind.cardio`): on a lifting day the session verdict is
the lifting one, so a cardio-only change was invisible to the diff and never written. It prints a per-workout
before/after diff of the stored record against the fixed grade, with the attribution, and separately counts rows whose
stored record already differs from `v0` (code that changed since that row was graded — the apply refreshes those too).

ROWS WITH NO STORED GRADE (ingested before #412) are counted, not printed, and not written unless --include-ungraded: a
regrade corrects a grade, it does not invent the first one for a 2021 session.

LANE A (#6381, #6422). A workout matched through `hevy_routine_id` reverses the Hevy->platform id map. Rows whose Hevy
routine id is linked to more than one platform routine are reported as MULTI-LINKED with the routine they resolve to (by
push time since #6422) and the links they chose between; `--apply` still skips them unless `--include-lane-a-dependent`
is passed, so the resolved routine is read in the dry-run before it is written.

Dry-run by default — reads only (the Hevy partition, the id map, the routine rows, S3 raw payloads, the S3 template
cache, and since #6477 the Strava and WHOOP partitions the cardio-HR join reads). `--apply` writes ONLY the `adherence`
attribute on each changed row (owner-approved 2026-11-29); the driver runs it from main after the merge (and after #6381
for the lane-A rows). `--write-cardio-hr` (with `--apply`; NOT covered by the 2026-11-29 approval — the owner's call)
also writes the re-derived `cardio_hr` on rows whose join changed, so the stored row carries the `ride_hr` it was graded on.

    python3 scripts/backfill_adherence_regrade_2026_11.py                  # dry-run: every changed row, attributed
    python3 scripts/backfill_adherence_regrade_2026_11.py --since 2026-09-01
    python3 scripts/backfill_adherence_regrade_2026_11.py --since 2026-06-18 --until 2026-06-18   # one day
    python3 scripts/backfill_adherence_regrade_2026_11.py --apply          # write (lane-A rows skipped)
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from decimal import Decimal
from typing import Any, Iterator

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))

HEVY_PK = f"USER#{os.environ.get('USER_ID', 'matthew')}#SOURCE#hevy"
STEPS = ("#6382", "#6379", "#6384", "#6422", "#5796", "#6477")
PRE_6025_KB_TEMPLATE = ("D20D7BBE", "Sumo Deadlift")  # the kettlebell deadlift's template before #6025 (Hevy's Sumo Deadlift)
COMPARED = (
    "status",
    "matched_routine_id",
    "match_method",
    "overall_pct",
    "missing",
    "extra",
    "per_muscle",
    "verdict",
    "cardio_verdict",
    "substitutions",
)


def summary(adh: dict[str, Any] | None) -> dict[str, Any]:
    """The fields a reader sees, in plain types — what the diff compares. Pure."""
    a = _plain(adh or {})
    return {
        "status": a.get("status"),
        "matched_routine_id": a.get("matched_routine_id"),
        "match_method": a.get("match_method"),
        "overall_pct": a.get("overall_pct"),
        "missing": sorted(a.get("missing") or []),
        "extra": sorted(str(x).upper() for x in a.get("extra") or []),
        "per_muscle": a.get("per_muscle") or {},
        "verdict": (a.get("as_prescribed") or {}).get("verdict"),
        "cardio_verdict": ((a.get("as_prescribed_by_kind") or {}).get("cardio") or {}).get("verdict"),  # #5796
        "substitutions": sorted(f"{s.get('slot')}<-{s.get('movement_key')}" for s in a.get("substitutions") or []),
    }


def diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, tuple[Any, Any]]:
    """{field: (before, after)} over `COMPARED` for two `summary` dicts. Pure."""
    return {f: (before.get(f), after.get(f)) for f in COMPARED if before.get(f) != after.get(f)}


def attribute(grades: list[dict[str, Any]]) -> list[str]:
    """The fixes whose step changed the grade: `grades` is [v0, +#6382, …, +#6477] as `summary` dicts. Pure."""
    return [STEPS[i] for i in range(min(len(STEPS), len(grades) - 1)) if diff(grades[i], grades[i + 1])]


def _plain(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v) if v % 1 else int(v)
    if isinstance(v, list):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    return v


@contextlib.contextmanager
def fixes(on: int) -> Iterator[None]:
    """The first `on` of `STEPS` switched on (0 = the pre-fix grade, len(STEPS) = the code as merged)."""
    from health import adherence_calc as ac
    from training import cardio_effort as ce, routine_repo as rr

    saved = (rr.list_by_date_range, ac._lift_substitutions, ac._load_catalog, rr.routine_for_hevy_id_at)
    swap_saved = (ac._swap_credit, ac._cardio_sets_with_note_rpe)
    arms = (ce._hr_arm, ce._settings_arm)
    lister, real_catalog = saved[0], saved[2]()
    try:
        if on < 6:  # pre-#6477: an RPE was the only effort evidence (owner ruling 2026-11-11)
            ce._hr_arm = ce._settings_arm = lambda *a, **k: None
        if on < 1:  # pre-#6382: the date fallback listed every status
            rr.list_by_date_range = lambda s, e, limit=100, pushed_only=False: lister(s, e, limit)
        if on < 2:
            ac._lift_substitutions = lambda *a, **k: {}
        if on < 3:
            ac._load_catalog = lambda: _pre_6384(real_catalog)
        else:
            ac._load_catalog = lambda: real_catalog
        if on < 4:  # pre-#6422: the Hevy id's latest link, whenever the workout was done
            rr.routine_for_hevy_id_at = lambda h, at: _latest_link(rr, h)
        if on < 5:  # pre-#5796: a paired swap is read, never credited, and a cardio block's note RPE is not read
            ac._swap_credit = lambda *a, **k: None
            ac._cardio_sets_with_note_rpe = lambda exs: [st for ex in exs for st in ex.get("sets") or []]
        yield
    finally:
        rr.list_by_date_range, ac._lift_substitutions, ac._load_catalog, rr.routine_for_hevy_id_at = saved
        ac._swap_credit, ac._cardio_sets_with_note_rpe = swap_saved
        ce._hr_arm, ce._settings_arm = arms


def _latest_link(rr: Any, hevy_routine_id: str) -> Any:
    rid = rr.lookup_routine_id(hevy_routine_id)
    return rr.get_current(rid) if rid else None


def _pre_6384(catalog: dict[str, Any]) -> dict[str, Any]:
    """The catalog as it read before #6384: an overridden entry's muscle is Hevy's own label again (the named entries, the
    2026-11-29 sweep and the owner's farmers-walk ruling all record `primary_muscle_source`), and no volume-only credit. The
    same evening's #6025 template move rides this step too: the kettlebell deadlift reads Sumo Deadlift's id again."""
    from training.muscle_volume import HEVY_MUSCLE_GROUP

    out = json.loads(json.dumps(catalog))
    kb = (out.get("movements") or {}).get("kettlebell_deadlift")
    if kb:
        kb["hevy_template_id_hint"], kb["title"] = PRE_6025_KB_TEMPLATE
    for e in (out.get("movements") or {}).values():
        e.pop("volume_credit", None)  # the kettlebell deadlift's owner-ruled glutes/hamstrings credit
        if e.pop("primary_muscle_source", None):
            label, planner = HEVY_MUSCLE_GROUP.get(str(e.get("hevy_primary_muscle_group") or "other"), (None, "other"))
            e["primary_muscle"], e["volume_muscle"] = planner, label
    return out


def _query_all(table: Any, **kwargs: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    while True:
        resp = table.query(**kwargs)
        items.extend(resp.get("Items", []))
        if not resp.get("LastEvaluatedKey"):
            return items
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def multi_linked(table: Any) -> dict[str, list[str]]:
    """Hevy routine id -> its platform routine ids, for every Hevy id linked to MORE than one (the #6381 conflict)."""
    from boto3.dynamodb.conditions import Key
    from training.routine_repo import ID_MAP_PK

    links: dict[str, set[str]] = {}
    for r in _query_all(table, KeyConditionExpression=Key("pk").eq(ID_MAP_PK)):
        hid, rid = str(r.get("hevy_routine_id") or ""), str(r.get("routine_id") or "")
        if hid and rid:
            links.setdefault(hid, set()).add(rid)
    return {h: sorted(r) for h, r in links.items() if len(r) > 1}


def regrade(raw: dict[str, Any], cardio_hr: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """[v0, +#6382, …, +#6477] grades for one raw workout (the last is the merged code's grade, full record kept).
    `cardio_hr` is the row's re-derived cardio-HR join (#6477)."""
    from health import adherence_calc as ac

    out = []
    for on in range(len(STEPS) + 1):
        with fixes(on):
            out.append(ac.derive_adherence(raw, cardio_hr))
    return out


def fresh_joins(table: Any, rows: list[dict[str, Any]]) -> dict[str, dict[str, Any] | None]:
    """sk -> the row's cardio-HR join re-derived by the merged code (read-only: the Strava and WHOOP partitions), or the
    stored one when the row has no cardio block to join."""
    from training import cardio_hr_store

    user = HEVY_PK.split("#")[1]
    return {r["sk"]: cardio_hr_store.derive(table, user, r) or r.get("cardio_hr") for r in rows}


@contextlib.contextmanager
def reference_from(rows: list[dict[str, Any]], joins: dict[str, dict[str, Any] | None]) -> Iterator[None]:
    """#6477: the heart-rate anchor read from the same re-derived rows (`exercise_history.cardio_sessions`), never the
    live store's stale `cardio_hr` — each workout is judged against the anchor that stood on its own date."""
    from training import cardio_effort as ce
    from training.exercise_history import cardio_sessions

    sessions = [s for r in rows for _, s in cardio_sessions({**r, "cardio_hr": joins.get(r["sk"])})]
    saved = ce.load_reference_sessions
    try:
        ce.load_reference_sessions = lambda today=None: sessions
        yield
    finally:
        ce.load_reference_sessions = saved


@contextlib.contextmanager
def memoized_reads() -> Iterator[None]:
    """The routine-repo reads and the S3 template cache are identical across the grades of one workout (and across
    workouts): read each once per run. Read-only either way."""
    import functools

    from health import adherence_calc as ac
    from training import routine_repo as rr

    names = ("lookup_routine_id", "get_current", "list_by_date_range", "hevy_links")
    saved = {n: getattr(rr, n) for n in names} | {"_load_template_cache": ac._load_template_cache}
    try:
        for n in names:
            setattr(rr, n, functools.lru_cache(maxsize=None)(saved[n]))
        ac._load_template_cache = functools.lru_cache(maxsize=None)(saved["_load_template_cache"])
        yield
    finally:
        for n in names:
            setattr(rr, n, saved[n])
        ac._load_template_cache = saved["_load_template_cache"]


def plan(table: Any, s3: Any, since: str | None, until: str | None = None) -> list[dict[str, Any]]:
    """Every live workout row whose stored adherence differs from the merged code's grade, with its attribution."""
    from boto3.dynamodb.conditions import Key
    from common.pacific_time import shift_day_key
    from training.cardio_effort import REFERENCE_LOOKBACK_DAYS

    # #6477: the anchor's rows start REFERENCE_LOOKBACK_DAYS before the window, so the first workout has its own anchor
    lead = shift_day_key(since, -REFERENCE_LOOKBACK_DAYS) if since else ""
    window = Key("sk").between(f"DATE#{lead}", f"DATE#{until}#~" if until else "DATE#~")
    cond = Key("pk").eq(HEVY_PK) & (window if since or until else Key("sk").begins_with("DATE#"))
    every = [
        r for r in _query_all(table, KeyConditionExpression=cond) if "#WORKOUT#" in str(r.get("sk")) and not r.get("tombstoned_reason")
    ]
    rows = [r for r in every if not since or str(r["sk"])[5:15] >= since]
    joins = fresh_joins(table, every)
    with reference_from(every, joins):
        return _plan_rows(table, s3, rows, joins)


def _plan_rows(table: Any, s3: Any, rows: list[dict[str, Any]], joins: dict[str, dict[str, Any] | None]) -> list[dict[str, Any]]:
    conflicts = multi_linked(table)
    out = []
    for row in rows:
        bucket, _, key = str(row.get("raw_ref") or "").removeprefix("s3://").partition("/")
        if not key:
            continue
        payload = json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
        raw = payload.get("workout", payload) if isinstance(payload, dict) else payload
        grades = regrade(raw, joins.get(row["sk"]))
        fixed, stored = grades[-1], summary(row.get("adherence"))
        sums = [summary(g) for g in grades]
        hid = str(raw.get("routine_id") or "")
        out.append(
            {
                "sk": row["sk"],
                "date": str(row.get("date") or row["sk"][5:15]),
                "title": str(row.get("title") or ""),
                "changes": diff(stored, sums[-1]),
                "by": attribute(sums),
                "stale_before_fixes": bool(diff(stored, sums[0])),
                "graded": bool(row.get("adherence")),  # a row ingested before #412 has no stored grade at all
                "lane_a": conflicts.get(hid) if fixed and fixed.get("match_method") == "hevy_routine_id" else None,
                "record": fixed,
                "cardio_hr": joins.get(row["sk"]),
                "cardio_hr_changed": bool(joins.get(row["sk"]))
                and json.dumps(_plain(joins.get(row["sk"])), sort_keys=True, default=str)
                != json.dumps(_plain(row.get("cardio_hr")), sort_keys=True, default=str),
            }
        )
    return out


def report(rows: list[dict[str, Any]]) -> str:
    ungraded = [r for r in rows if not r["graded"]]
    changed = [r for r in rows if r["changes"] and r["graded"]]
    by_fix = {s: sum(1 for r in changed if s in r["by"]) for s in STEPS}
    lines = [
        f"scanned {len(rows)} workout rows; {len(ungraded)} carry no stored grade (ingested before #412 — not written unless "
        f"--include-ungraded); of the {len(rows) - len(ungraded)} graded, {len(changed)} differ from the merged code",
        f"  changed BY a lane-E fix: {sum(1 for r in changed if r['by'])} ({', '.join(f'{k}: {v}' for k, v in by_fix.items())})",
        f"  differ only because the stored grade predates other code (no lane-E fix moves them): "
        f"{sum(1 for r in changed if not r['by'])}",
        f"  MULTI-LINKED (#6381 — Hevy id linked to >1 platform routine; resolved by push time, #6422; skipped by --apply "
        f"unless --include-lane-a-dependent): {sum(1 for r in rows if r['lane_a'])}",
    ]
    for r in changed:
        tag = ", ".join(r["by"]) or "pre-existing drift"
        lines.append(f"\n{r['date']}  {r['title'][:40]}  [{tag}]" + _multi(r))
        for f, (a, b) in r["changes"].items():
            lines.append(f"    {f}: {json.dumps(a, default=str)} -> {json.dumps(b, default=str)}")
    for r in (r for r in rows if r["lane_a"] and not r["changes"]):
        lines.append(f"\n{r['date']}  {r['title'][:40]}  unchanged here" + _multi(r))
    return "\n".join(lines)


def _multi(r: dict[str, Any]) -> str:
    """A multi-linked row names the routine it resolves to and the links it chose between."""
    if not r["lane_a"]:
        return ""
    return f"  MULTI-LINKED: resolves to {(r['record'] or {}).get('matched_routine_id')} of {r['lane_a']}"


def apply(
    table: Any, rows: list[dict[str, Any]], include_lane_a: bool, include_ungraded: bool = False, write_cardio_hr: bool = False
) -> int:
    from common.numeric import floats_to_decimal

    n = 0
    for r in rows:
        if not r["changes"] or r["record"] is None or (r["lane_a"] and not include_lane_a) or (not r["graded"] and not include_ungraded):
            continue
        sets, values = ["adherence = :a"], {":a": floats_to_decimal(r["record"])}
        if write_cardio_hr and r.get("cardio_hr_changed"):
            sets.append("cardio_hr = :c")  # #6477: the join the grade read (owner approval required: --write-cardio-hr)
            values[":c"] = floats_to_decimal(r["cardio_hr"])
        table.update_item(
            Key={"pk": HEVY_PK, "sk": r["sk"]},
            UpdateExpression="SET " + ", ".join(sets),
            ConditionExpression="attribute_exists(sk)",
            ExpressionAttributeValues=values,
        )
        n += 1
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="write the changed grades (default: dry-run)")
    ap.add_argument("--since", help="only rows on/after this Pacific date (YYYY-MM-DD)")
    ap.add_argument("--until", help="only rows on/before this Pacific date (YYYY-MM-DD)")
    ap.add_argument(
        "--include-lane-a-dependent",
        action="store_true",
        help="also write rows on a Hevy id linked to >1 routine (resolved by push time, #6422)",
    )
    ap.add_argument("--include-ungraded", action="store_true", help="also grade rows ingested before #412 (no stored grade)")
    ap.add_argument(
        "--write-cardio-hr",
        action="store_true",
        help="#6477: with --apply, also write the re-derived cardio_hr on the changed rows (owner approval required)",
    )
    args = ap.parse_args(argv)

    import boto3

    region = os.environ.get("AWS_REGION", "us-west-2")
    table = boto3.resource("dynamodb", region_name=region).Table(os.environ.get("TABLE_NAME", "life-platform"))
    with memoized_reads():
        rows = plan(table, boto3.client("s3", region_name=region), args.since, args.until)
    print(report(rows))
    if not args.apply:
        print("\ndry-run — nothing written (pass --apply)")
        return 0
    n = apply(table, rows, args.include_lane_a_dependent, args.include_ungraded, args.write_cardio_hr)
    print(f"\nwrote adherence on {n} rows")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.join(ROOT, "deploy", "lib"))
    from prod_write_guard import install_prod_write_guard

    install_prod_write_guard()
    sys.exit(main(sys.argv[1:]))
