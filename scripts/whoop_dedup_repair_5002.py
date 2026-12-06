#!/usr/bin/env python3
"""scripts/whoop_dedup_repair_5002.py — the owner-approved repair of the historical Whoop day rows that
carry the PREVIOUS day's cycle (#5002, epic #4625 row 1). Read-only unless ``--apply`` is passed.

THE ROWS. Exactly the census's ``members`` (``whoop_daily_duplicates_5002.census``): a day row D whose
five cycle fields (``FIELDS``) equal D-1's and which carries no ``recovery_score``. The census's
``same_cycle_fields_with_recovery`` rows are NOT in scope: they are recorded (key + digest) so
``--verify`` can prove they were not touched.

OWNER DECISION (2026-12-06, "Remove and re-derive"). On each of those rows, and nothing else on it:
  * ``rederive`` — the archived raw Whoop data holds a cycle that STARTED on D (the live writer's rule,
    ``whoop_lambda._extract_cycle`` -> ``whoop_cycle_day.cycle_for_day`` on ``_utc_day``): SET the five
    fields to that cycle's values as the writer derives them, REMOVE any of the five it does not carry;
  * ``clear`` — no such archived cycle: REMOVE the five fields (the day reads as no cycle data).
Sleep, recovery, ``ingested_at`` and every other attribute stay as stored. ``cycle_id`` /
``cycle_start`` / ``cycle_end`` (which the writer also stores) are NOT written: the owner's scope is the
five fields.

THE ARCHIVE is resolved from the ``raw_layout`` facet in ``ingestion/source_registry.py`` only — the
combined date tree (``raw_date_key("whoop", d)``, envelope ``{fetched_at, raw: {cycle, ...}}``), the
per-metric ``sub_layouts["cycle"]`` tree, and the ``unmodeled_legacy`` no-user-segment tree whose
prefix/leaf come from that facet (the rows in scope are 2020..2026-02, which only that generation holds).

MODES
  --plan --out DIR      read-only: writes DIR/plan.json (plan_id = sha256 over the rows) + a SUMMARY.
  --apply --plan-in P --approved-plan-id ID --out DIR
                        refuses unless ID == the plan file's id == the id re-derived from the LIVE rows and
                        archive; writes the full pre-image export locally and to S3 at
                        ``backups/whoop-dedup-5002/<plan_id>/export.json`` (conditional put IfNoneMatch='*',
                        read back and hashed) BEFORE any write; then per row: a consistent read whose digest
                        must equal the plan's, and an ``update_item`` conditioned on every stored attribute
                        (and ``attribute_exists(pk)``, so no item is ever created) touching only the five fields.
                        The first refused row stops the run.
  --verify --plan-in P  re-runs detection: 0 rows of the duplicate shape, the recovery rows' digests unchanged.
  --rollback EXPORT [--apply]
                        restore the pre-images (local path or s3:// URI, sha256-verified) byte-for-byte with a
                        ``put_item`` conditioned on the row still being exactly as the apply left it. Without
                        ``--apply`` it only reports what it would restore.

Real values go only in ``--out`` (refused inside the repo). RUN (read-only):
  AWS_MAX_ATTEMPTS=1 python3 scripts/whoop_dedup_repair_5002.py --plan --out <dir outside the repo>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.environ.setdefault("AWS_MAX_ATTEMPTS", "1")
os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")

import backfill_public_variant_backup as bk  # noqa: E402 — S3Backups / BackupError / BackupExists / load_export
import whoop_daily_duplicates_5002 as census_mod  # noqa: E402
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer  # noqa: E402
from ingestion import (  # noqa: E402
    source_registry,  # noqa: E402
    whoop_cycle_day,
    whoop_lambda,
)

FIELDS = census_mod.FIELDS
BACKUP_PREFIX = "backups/whoop-dedup-5002"
PK = f"USER#{os.environ['USER_ID']}#SOURCE#whoop"
_SER, _DES = TypeSerializer(), TypeDeserializer()


class Refused(RuntimeError):
    """A precondition failed: nothing (further) is written."""


# ── the archive, from the raw_layout facet ──────────────────────────────────────────────────────────


def _legacy_cycle_layout() -> dict:
    """The ``unmodeled_legacy`` generation's cycle tree, read from the facet (prefix
    ``raw/whoop/{cycle,sleep,...}``, leaf ``DD.json``). Raises if the facet stops saying that."""
    legacy = source_registry.raw_layout_for("whoop").get("unmodeled_legacy") or {}
    prefix, leaf = str(legacy.get("prefix", "")), str(legacy.get("filename", "")).split(" ")[0]
    head, brace, rest = prefix.partition("{")
    streams = rest.partition("}")[0].split(",")
    if not brace or "cycle" not in streams or legacy.get("scheme") != "date-tree" or not leaf:
        raise ValueError(f"whoop unmodeled_legacy facet no longer names a cycle date tree: {legacy!r}")
    return {"prefix": head + "cycle" + rest.partition("}")[2], "scheme": "date-tree", "filename": leaf}


def archive_candidates(day: str) -> list:
    """(key, kind) for every generation that can hold ``day``'s cycle fetch, newest generation first."""
    from datetime import date as _date

    legacy = _legacy_cycle_layout()
    d = _date.fromisoformat(day)
    legacy_key = f"{legacy['prefix']}/{d:%Y}/{d:%m}/{source_registry._raw_leaf(legacy['filename'], d, 'whoop')}"
    return [
        (source_registry.raw_date_key("whoop", day), "combined"),
        (source_registry.raw_date_key("whoop", day, "cycle"), "cycle"),
        (legacy_key, "legacy_cycle"),
    ]


def _cycle_payload(kind: str, doc: Any) -> dict:
    if kind == "combined":
        return ((doc or {}).get("raw") or {}).get("cycle") or {}
    return doc if isinstance(doc, dict) else {}


def derive_from_archive(day: str, read_json: Callable[[str], Any]) -> dict:
    """The archived cycle that STARTED on ``day``, through the live writer's own ``_extract_cycle``."""
    checked: list = []
    unscored = False
    for key, kind in archive_candidates(day):
        doc = read_json(key)
        checked.append({"key": key, "exists": doc is not None})
        if doc is None:
            continue
        payload = _cycle_payload(kind, doc)
        derived = whoop_lambda._extract_cycle(payload, day)  # THE writer's transform — no parallel copy
        five = {f: str(derived[f]) for f in FIELDS if f in derived}
        if five:
            return {"found": True, "key": key, "cycle_id": derived.get("cycle_id"), "set": five, "checked": checked}
        started = whoop_cycle_day.cycle_for_day(payload.get("records", []), day, whoop_lambda._utc_day)
        unscored = unscored or started is not None
    if unscored:
        reason = "archived: the cycle that started on the day is not SCORED"
    else:
        reason = "archived, no cycle started on the day" if any(c["exists"] for c in checked) else "no archive object"
    return {"found": False, "key": None, "reason": reason, "checked": checked}


# ── items: wire form, digest, conditions ────────────────────────────────────────────────────────────


def wire(item: dict) -> dict:
    """The DynamoDB-JSON form of an item (numbers as their stored strings); sets sorted for stability."""
    out = {}
    for k, v in item.items():
        w = _SER.serialize(v)
        if "B" in w or "BS" in w:
            raise Refused(f"binary attribute {k!r}: not handled by this repair")
        for t in ("SS", "NS"):
            if t in w:
                w = {t: sorted(w[t])}
        out[k] = w
    return out


def unwire(w: dict) -> dict:
    return {k: _DES.deserialize(v) for k, v in w.items()}


def digest(item: dict) -> str:
    return hashlib.sha256(json.dumps(wire(item), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def condition_on(item: dict, absent: tuple = ()) -> tuple:
    """A ConditionExpression that holds only while the stored row equals ``item`` attribute by attribute
    (key attributes aside) and every name in ``absent`` is absent — always with ``attribute_exists(pk)``."""
    names, values, parts = {"#pk": "pk"}, {}, ["attribute_exists(#pk)"]
    for i, (k, v) in enumerate(sorted((k, v) for k, v in item.items() if k not in ("pk", "sk"))):
        names[f"#c{i}"], values[f":c{i}"] = k, v
        parts.append(f"#c{i} = :c{i}")
    for j, k in enumerate(a for a in absent if a not in item):
        names[f"#a{j}"] = k
        parts.append(f"attribute_not_exists(#a{j})")
    return " AND ".join(parts), names, values


def post_image(pre: dict, entry: dict) -> dict:
    """``pre`` with the entry's SET / REMOVE applied to the five fields only."""
    post = {k: v for k, v in pre.items() if k not in entry["remove"]}
    post.update({f: Decimal(s) for f, s in entry["set"].items()})
    return post


def _five(item: dict) -> dict:
    """The five fields, numerically normalised (DynamoDB may store 10.80 as 10.8)."""
    return {f: census_mod._norm(item.get(f)) for f in FIELDS}


def update_args(entry: dict, pre: dict) -> dict:
    """The ``update_item`` kwargs: SET/REMOVE name only FIELDS; conditioned on the whole stored row."""
    if any(f not in FIELDS for f in list(entry["set"]) + list(entry["remove"])):
        raise Refused(f"{entry['sk']}: a planned change names a field outside the five")
    cond, names, values = condition_on(pre, absent=FIELDS)
    sets, removes = [], []
    for i, f in enumerate(sorted(entry["set"])):
        names[f"#s{i}"], values[f":s{i}"] = f, Decimal(entry["set"][f])
        sets.append(f"#s{i} = :s{i}")
    for i, f in enumerate(sorted(entry["remove"])):
        names[f"#r{i}"] = f
        removes.append(f"#r{i}")
    expr = " ".join(x for x in (("SET " + ", ".join(sets)) if sets else "", ("REMOVE " + ", ".join(removes)) if removes else "") if x)
    args = {"Key": {"pk": pre["pk"], "sk": pre["sk"]}, "UpdateExpression": expr, "ConditionExpression": cond}
    args["ExpressionAttributeNames"], args["ExpressionAttributeValues"] = names, values
    return args


# ── the plan ────────────────────────────────────────────────────────────────────────────────────────


def plan_entry(item: dict, arch: dict, prev_arch: dict) -> dict:
    stored = {f: census_mod._norm(item.get(f)) for f in FIELDS}
    present = [f for f in FIELDS if f in item]
    if arch["found"]:
        action, sets = "rederive", arch["set"]
        remove = sorted(f for f in present if f not in sets)
    else:
        action, sets, remove = "clear", {}, sorted(present)
    entry = {"date": item["sk"][len("DATE#") :], "sk": item["sk"], "stored": stored, "item_digest": digest(item)}
    entry["archive"] = {k: arch.get(k) for k in ("found", "key", "cycle_id", "reason", "checked") if k in arch}
    entry.update({"action": action, "set": sets, "remove": remove})
    # A re-derived row whose true values equal the stored copy is not rewritten (no_op); the previous day's
    # archived cycle id is recorded so a re-derived row that still equals D-1 can be told apart from a copy.
    entry["no_op"] = _five(post_image(item, entry)) == _five(item)
    entry["prev_day_cycle_id"] = prev_arch.get("cycle_id")
    entry["condition_chars"] = len(update_args(entry, item)["ConditionExpression"])
    return entry


def plan_id_of(rows: list) -> str:
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def build_plan(items: list, read_json: Callable[[str], Any]) -> dict:
    """Deterministic: the same items + archive give the same rows and plan_id."""
    by_day = census_mod.day_rows(items)
    c = census_mod.census(items)
    rows = [
        plan_entry(by_day[m["date"]], derive_from_archive(m["date"], read_json), derive_from_archive(m["copies"], read_json))
        for m in c["members"]
    ]
    recovery = [{"sk": f"DATE#{m['date']}", "item_digest": digest(by_day[m["date"]])} for m in c["same_cycle_fields_with_recovery_members"]]
    after = census_mod.census(list(_simulated(by_day, rows).values()))
    left = [m["date"] for m in after["members"]]
    attested = attested_distinct(rows)
    summary = {
        "rows": len(rows),
        "rederive": sum(r["action"] == "rederive" for r in rows),
        "clear": sum(r["action"] == "clear" for r in rows),
        "raw_cycle_found": sum(bool(r["archive"]["found"]) for r in rows),
        "raw_cycle_missing": sum(not r["archive"]["found"] for r in rows),
        "no_archive_object": sum(r["archive"].get("reason") == "no archive object" for r in rows),
        "recovery_rows_left_untouched": len(recovery),
        "max_condition_chars": max((r["condition_chars"] for r in rows), default=0),
        "no_op_rederive": sum(r["no_op"] for r in rows),
        "simulated_shape_matches_after_apply": after["duplicates"],
        "simulated_shape_matches_attested_distinct_cycles": [d for d in left if d in attested],
        "simulated_unexplained_duplicates_after_apply": [d for d in left if d not in attested],
        "day_rows_read": c["day_rows_read"],
    }
    return {"plan_id": plan_id_of(rows), "issue": "#5002", "rows": rows, "recovery_rows_baseline": recovery, "SUMMARY": summary}


def attested_distinct(rows: list) -> set:
    """Dates re-derived from an archived cycle that started on D and whose id differs from the cycle that
    started on D-1: a five-field match with D-1 there is two vendor cycles with equal scores (e.g. an
    unworn strap's placeholder strain 0), not a copy — the shape detector cannot tell them apart."""
    return {
        r["date"]
        for r in rows
        if r["action"] == "rederive" and r["prev_day_cycle_id"] is not None and r["archive"]["cycle_id"] != r["prev_day_cycle_id"]
    }


def _simulated(by_day: dict, rows: list) -> dict:
    sim = dict(by_day)
    for r in rows:
        sim[r["date"]] = post_image(sim[r["date"]], r)
    return sim


# ── stores (boto3); tests pass stubs with the same surface ─────────────────────────────────────────


class DdbStore:
    def __init__(self, table: Any):
        self.table = table

    def items(self) -> list:
        from boto3.dynamodb.conditions import Key

        kwargs: dict = {"KeyConditionExpression": Key("pk").eq(PK) & Key("sk").begins_with("DATE#"), "ConsistentRead": True}
        out: list = []
        while True:
            resp = self.table.query(**kwargs)
            out.extend(resp.get("Items", []))
            if not resp.get("LastEvaluatedKey"):
                return out
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]

    def get(self, sk: str) -> Optional[dict]:
        return self.table.get_item(Key={"pk": PK, "sk": sk}, ConsistentRead=True).get("Item")

    def update(self, args: dict) -> None:
        self.table.update_item(**args)

    def put_if(self, item: dict, cond: tuple) -> None:
        expr, names, values = cond
        kw = {"Item": item, "ConditionExpression": expr, "ExpressionAttributeNames": names}
        if values:
            kw["ExpressionAttributeValues"] = values
        self.table.put_item(**kw)


def s3_json_reader(s3: Any, bucket: str) -> Callable[[str], Any]:
    def read(key: str) -> Any:
        try:
            return json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
        except s3.exceptions.NoSuchKey:
            return None

    return read


# ── apply / verify / rollback ──────────────────────────────────────────────────────────────────────


def load_plan(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        plan = json.load(fh)
    if plan.get("plan_id") != plan_id_of(plan.get("rows", [])):
        raise Refused(f"{path}: plan_id does not match a sha256 over its rows")
    return plan


def backup_export(s3b: Any, export: dict, out_dir: str) -> dict:
    """Local + conditional S3 put (IfNoneMatch='*'), both read back to the same sha256, BEFORE any write.
    A key that already exists is refused (never overwritten, never reused): roll back from it or re-plan."""
    body = json.dumps(export, sort_keys=True, indent=1).encode()
    sha = hashlib.sha256(body).hexdigest()
    local = os.path.join(out_dir, f"export_{export['plan_id']}.json")
    with open(local, "wb") as fh:
        fh.write(body)
    with open(local, "rb") as fh:
        if hashlib.sha256(fh.read()).hexdigest() != sha:
            raise bk.BackupError("the local export does not read back to its hash — no write made")
    key = f"{BACKUP_PREFIX}/{export['plan_id']}/export.json"
    try:
        s3b.put_new(key, body)
        if hashlib.sha256(s3b.get(key)).hexdigest() != sha:
            raise bk.BackupError("the S3 export does not read back to its hash — no write made")
        s3b.put_new(key + ".sha256", (sha + "\n").encode())
    except bk.BackupExists as exc:
        raise bk.BackupError(f"a backup already exists at {exc} — refusing (roll back from it, or re-plan) — no write made") from exc
    with open(local + ".sha256", "w", encoding="utf-8") as fh:
        fh.write(sha + "\n")
    return {"key": key, "sha256": sha, "local": local}


def apply_plan(plan_path: str, approved_id: str, store: Any, s3b: Any, read_json: Callable, out_dir: str) -> dict:
    plan = load_plan(plan_path)
    if approved_id != plan["plan_id"]:
        raise Refused(f"--approved-plan-id {approved_id!r} does not match the plan file's {plan['plan_id']!r}")
    items = store.items()
    live = build_plan(items, read_json)
    if live["plan_id"] != plan["plan_id"]:
        raise Refused(f"the plan re-derived from the live rows is {live['plan_id']}, not the approved {plan['plan_id']}")
    by_sk = {i["sk"]: i for i in items}
    rows = [{**r, "pre_image": wire(by_sk[r["sk"]])} for r in plan["rows"]]
    export = {"plan_id": plan["plan_id"], "pk": PK, "taken_at": datetime.now(timezone.utc).isoformat(), "rows": rows}
    backup = backup_export(s3b, export, out_dir)  # raises -> zero writes
    written: list = []
    skipped: list = []
    for r in rows:
        pre = unwire(r["pre_image"])
        now = store.get(r["sk"])
        if now is None or digest(now) != r["item_digest"]:
            raise Refused(f"{r['sk']} changed since the plan — stopped after {len(written)} write(s); backup {backup['key']}")
        if r["no_op"]:
            skipped.append(r["sk"])
            continue
        try:
            store.update(update_args(r, pre))
        except Exception as exc:  # noqa: BLE001 — ConditionalCheckFailedException and anything else stop the run
            raise Refused(f"{r['sk']} write refused ({exc}) — stopped after {len(written)} write(s); backup {backup['key']}") from exc
        written.append(r["sk"])
    result = {"plan_id": plan["plan_id"], "rows_written": len(written), "rows_no_op": len(skipped), "backup": backup}
    with open(os.path.join(out_dir, "apply_result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=1)
    return result


def verify(plan: dict, store: Any) -> dict:
    items = store.items()
    c = census_mod.census(items)
    by_sk = {i["sk"]: i for i in items}
    changed = [r["sk"] for r in plan["recovery_rows_baseline"] if r["sk"] not in by_sk or digest(by_sk[r["sk"]]) != r["item_digest"]]
    not_as_planned = [r["sk"] for r in plan["rows"] if _five(by_sk.get(r["sk"], {})) != _five(post_image({}, r))]
    # explained only when attested AND the row now holds exactly its planned (archive-derived) values
    planned = {r["date"]: _five(post_image({}, r)) for r in plan["rows"]}
    attested = {d for d in attested_distinct(plan["rows"]) if _five(by_sk.get(f"DATE#{d}", {})) == planned[d]}
    unexplained = [m["date"] for m in c["members"] if m["date"] not in attested]
    return {
        "ok": not unexplained and not changed and not not_as_planned,
        "duplicates": len(unexplained),
        "duplicate_dates": unexplained,
        "shape_matches_attested_distinct_cycles": sorted(m["date"] for m in c["members"] if m["date"] in attested),
        "recovery_rows": len(plan["recovery_rows_baseline"]),
        "recovery_rows_changed": changed,
        "planned_rows_not_in_planned_state": not_as_planned,
    }


def rollback(ref: str, store: Any, s3b: Any, apply: bool) -> dict:
    export = bk.load_export(ref, s3b)
    report: dict = {"plan_id": export["plan_id"], "apply": apply, "restored": [], "already_pre_image": [], "refused": []}
    for r in export["rows"]:
        pre = unwire(r["pre_image"])
        now = store.get(r["sk"])
        if now is not None and wire(now) == r["pre_image"]:
            report["already_pre_image"].append(r["sk"])
            continue
        post = post_image(pre, r)
        rest = {k: v for k, v in post.items() if k not in FIELDS}
        if now is None or _five(now) != _five(post) or wire({k: v for k, v in now.items() if k not in FIELDS}) != wire(rest):
            report["refused"].append(r["sk"])  # changed since the apply: never overwritten blind
            continue
        if apply:
            store.put_if(pre, condition_on(post, absent=tuple(r["remove"])))
        report["restored"].append(r["sk"])
    return report


# ── CLI ────────────────────────────────────────────────────────────────────────────────────────────


def _out_dir(path: Optional[str]) -> str:
    if not path:
        raise SystemExit("--out DIR is required")
    real = os.path.realpath(path)
    if real == ROOT or real.startswith(ROOT + os.sep):
        raise SystemExit(f"--out {path} is inside the repo: real values go only outside it")
    os.makedirs(real, exist_ok=True)
    return real


def _aws():
    import boto3

    region = os.environ["AWS_DEFAULT_REGION"]
    table = boto3.resource("dynamodb", region_name=region).Table(os.environ["TABLE_NAME"])
    s3 = boto3.client("s3", region_name=region)
    return DdbStore(table), s3, bk.S3Backups(s3, os.environ["S3_BUCKET"])


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true", help="read-only: write plan.json to --out")
    mode.add_argument("--verify", action="store_true", help="read-only: re-run detection against --plan-in")
    mode.add_argument("--rollback", metavar="EXPORT", help="restore pre-images (report only unless --apply)")
    mode.add_argument("--apply-plan", dest="apply_plan", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--apply", action="store_true", help="WRITE: alone, apply --plan-in; with --rollback, restore")
    ap.add_argument("--plan-in")
    ap.add_argument("--approved-plan-id")
    ap.add_argument("--out")
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--apply" in argv and not any(m in argv for m in ("--plan", "--verify", "--rollback")):
        argv.append("--apply-plan")  # --apply alone is the plan apply; --rollback X --apply is a restore
    args = ap.parse_args(argv)
    if args.apply and (args.plan or args.verify):
        ap.error("--apply does not combine with --plan or --verify")
    store, s3, s3b = _aws()
    read_json = s3_json_reader(s3, os.environ["S3_BUCKET"])
    try:
        if args.plan:
            out = _out_dir(args.out)
            plan = build_plan(store.items(), read_json)
            plan["generated_at"] = datetime.now(timezone.utc).isoformat()
            with open(os.path.join(out, "plan.json"), "w", encoding="utf-8") as fh:
                json.dump(plan, fh, indent=1, sort_keys=True)
            print(json.dumps({"plan_id": plan["plan_id"], "SUMMARY": plan["SUMMARY"], "plan": os.path.join(out, "plan.json")}, indent=1))
        elif args.apply_plan:
            if not (args.plan_in and args.approved_plan_id):
                raise Refused("--apply needs --plan-in and --approved-plan-id")
            print(json.dumps(apply_plan(args.plan_in, args.approved_plan_id, store, s3b, read_json, _out_dir(args.out)), indent=1))
        elif args.verify:
            if not args.plan_in:
                raise Refused("--verify needs --plan-in")
            res = verify(load_plan(args.plan_in), store)
            print(json.dumps(res, indent=1))
            return 0 if res["ok"] else 1
        else:
            print(json.dumps(rollback(args.rollback, store, s3b, args.apply), indent=1))
    except (Refused, bk.BackupError) as exc:
        print(f"REFUSED: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
