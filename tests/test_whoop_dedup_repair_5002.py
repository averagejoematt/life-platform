"""#5002 / epic #4625 row 1 — the owner-approved "remove and re-derive" repair of the historical Whoop day rows
that carry the previous day's cycle (``scripts/whoop_dedup_repair_5002.py``).

Everything runs on a stub store that EVALUATES the script's own ``update_item`` / ``put_item`` expressions
(``StubTable``), and a stub S3 that honours ``IfNoneMatch='*'`` — no AWS. Synthetic values only.

The fixture days (legacy ``raw/whoop/cycle/YYYY/MM/DD.json`` archive, the generation the live rows sit in):
  01-01  cycle A (started 01-01), recovery            — the source of a copy
  01-02  copy of A, no recovery; archive holds only A  -> CLEAR (four fields removed, sleep kept)
  01-03  cycle B, recovery
  01-04  copy of B, no recovery; archive holds C (started 01-04)  -> REDERIVE to C
  01-05  B's values WITH its own recovery              — a ``same_cycle_fields_with_recovery`` row: untouched
  01-06  cycle P (placeholder strain 0), recovery
  01-07  P's values, no recovery; archive holds Q (started 01-07, a DIFFERENT id, the SAME values)
         -> REDERIVE no-op: an attested distinct cycle, not a copy; verify does not count it

Mutation controls (run by hand, recorded in the PR):
  M1  ``apply_plan`` writes before ``backup_export``          -> test_no_write_before_the_backup_is_verified reds
  M2  ``update_args`` also SETs a sixth attribute            -> test_only_the_five_fields_change reds
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import random
import sys
from decimal import Decimal

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k, _v in {"S3_BUCKET": "test-bucket", "TABLE_NAME": "life-platform", "USER_ID": "matthew", "AWS_DEFAULT_REGION": "us-west-2"}.items():
    os.environ.setdefault(_k, _v)

import backfill_public_variant_backup as bk  # noqa: E402
import whoop_dedup_repair_5002 as R  # noqa: E402

PK = "USER#matthew#SOURCE#whoop"
D = Decimal


def _score(strain, kj, avg, mx):
    return {"strain": strain, "kilojoule": kj, "average_heart_rate": avg, "max_heart_rate": mx}


def _rec(cid, start_day, score, hour=6):
    return {"id": cid, "start": f"{start_day}T0{hour}:00:00.000Z", "end": None, "score_state": "SCORED", "score": score}


A, B, C = _score(10.5, 9000.123, 60, 150), _score(12.0, 11000.0, 65, 170), _score(4.25, 7000.5, 58, 120)
P = _score(0.0, 101.73, 63, 88)


def _five(s):
    return {
        "strain": D(str(round(s["strain"], 2))),
        "kilojoule": D(str(round(s["kilojoule"], 2))),
        "average_heart_rate": D(s["average_heart_rate"]),
        "max_heart_rate": D(s["max_heart_rate"]),
    }


def _items():
    sleep = {"sleep_duration_hours": D("7.5"), "hrv": D("55.1"), "ingested_at": "2021-01-10T00:00:00Z"}
    rows = {
        "2021-01-01": {**_five(A), "recovery_score": D(70), **sleep},
        "2021-01-02": {**_five(A), **sleep, "tags": {"b", "a"}},
        "2021-01-03": {**_five(B), "recovery_score": D(55)},
        "2021-01-04": {**_five(B), "sleep_efficiency": D("88.0"), "nested": {"x": [D(1), "y"]}},
        "2021-01-05": {**_five(B), "recovery_score": D(60)},
        "2021-01-06": {**_five(P), "recovery_score": D(40)},
        "2021-01-07": {**_five(P), "sleep_duration_hours": D("6")},
    }
    out = [{"pk": PK, "sk": f"DATE#{d}", "source": "whoop", "date": d, **v} for d, v in rows.items()]
    out.append({"pk": PK, "sk": "DATE#2021-01-04#WORKOUT#w1", "strain": D("3.0")})  # a sub-row: never touched
    return out


def _archive():
    days = {
        "2021-01-01": [_rec(1, "2021-01-01", A)],
        "2021-01-02": [_rec(1, "2021-01-01", A)],  # only the still-open prior cycle: no cycle started on 01-02
        "2021-01-03": [_rec(2, "2021-01-03", B)],
        "2021-01-04": [_rec(3, "2021-01-04", C), _rec(2, "2021-01-03", B)],
        "2021-01-05": [_rec(4, "2021-01-05", B)],
        "2021-01-06": [_rec(5, "2021-01-06", P)],
        "2021-01-07": [_rec(6, "2021-01-07", P), _rec(5, "2021-01-06", P)],
    }
    return {R.archive_candidates(d)[-1][0]: {"records": recs, "next_token": None} for d, recs in days.items()}


class ConditionFailed(Exception):
    pass


class StubTable:
    """Holds items by sk and EVALUATES the expressions the script builds (the subset it emits)."""

    def __init__(self, items, events):
        self.items = {i["sk"]: copy.deepcopy(i) for i in items}
        self.events = events

    def _check(self, cur, expr, names, values):
        for part in expr.split(" AND "):
            if part.startswith("attribute_exists("):
                ok = cur is not None and names[part[17:-1]] in cur
            elif part.startswith("attribute_not_exists("):
                ok = cur is None or names[part[21:-1]] not in cur
            else:
                n, v = part.split(" = ")
                ok = cur is not None and names[n] in cur and cur[names[n]] == values[v]
            if not ok:
                raise ConditionFailed(part)

    def update_item(self, Key, UpdateExpression, ConditionExpression, ExpressionAttributeNames, ExpressionAttributeValues):
        cur = self.items.get(Key["sk"])
        self._check(cur, ConditionExpression, ExpressionAttributeNames, ExpressionAttributeValues)
        for clause in ("SET ", "REMOVE "):
            if clause not in UpdateExpression:
                continue
            body = UpdateExpression.split(clause, 1)[1].split(" REMOVE ")[0]
            for a in body.split(", "):
                if clause == "SET ":
                    n, v = a.split(" = ")
                    cur[ExpressionAttributeNames[n]] = ExpressionAttributeValues[v]
                else:
                    cur.pop(ExpressionAttributeNames[a], None)
        self.events.append(("update", Key["sk"]))

    def put_item(self, Item, ConditionExpression, ExpressionAttributeNames, ExpressionAttributeValues=None):
        self._check(self.items.get(Item["sk"]), ConditionExpression, ExpressionAttributeNames, ExpressionAttributeValues or {})
        self.items[Item["sk"]] = copy.deepcopy(Item)
        self.events.append(("put", Item["sk"]))

    def get_item(self, Key, ConsistentRead):
        it = self.items.get(Key["sk"])
        return {"Item": copy.deepcopy(it)} if it else {}

    def query(self, **kw):
        return {"Items": [copy.deepcopy(i) for _, i in sorted(self.items.items())]}


class StubS3:
    def __init__(self, events, corrupt_get=False, fail_put=False):
        self.objs, self.events, self.corrupt_get, self.fail_put = {}, events, corrupt_get, fail_put

    def put_new(self, key, body):
        if self.fail_put:
            raise RuntimeError("AccessDenied")
        if key in self.objs:
            raise bk.BackupExists(key)
        self.objs[key] = body
        self.events.append(("s3put", key))

    def get(self, key):
        self.events.append(("s3get", key))
        return self.objs[key] + (b"x" if self.corrupt_get else b"")


@pytest.fixture
def env(tmp_path):
    events: list = []
    table = StubTable(_items(), events)
    store, arch = R.DdbStore(table), _archive()
    read = arch.get
    plan = R.build_plan(store.items(), read)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan, sort_keys=True))
    return {"table": table, "store": store, "read": read, "plan": plan, "path": str(path), "events": events, "out": str(tmp_path)}


def _apply(env, s3=None, approved=None):
    s3 = s3 or StubS3(env["events"])
    return R.apply_plan(env["path"], approved or env["plan"]["plan_id"], env["store"], s3, env["read"], env["out"]), s3


def _rows(plan):
    return {r["date"]: r for r in plan["rows"]}


# ── the plan ────────────────────────────────────────────────────────────────────────────────────────


def test_plan_is_deterministic(env):
    shuffled = _items()
    random.Random(7).shuffle(shuffled)
    again = R.build_plan(shuffled, env["read"])
    assert again["plan_id"] == env["plan"]["plan_id"] and again["rows"] == env["plan"]["rows"]
    assert (
        env["plan"]["plan_id"]
        == hashlib.sha256(json.dumps(env["plan"]["rows"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    )


def test_rederive_and_clear_are_planned_as_specified(env):
    rows, s = _rows(env["plan"]), env["plan"]["SUMMARY"]
    assert sorted(rows) == ["2021-01-02", "2021-01-04", "2021-01-07"], "exactly the census members, never the recovery row"
    clear, red, noop = rows["2021-01-02"], rows["2021-01-04"], rows["2021-01-07"]
    assert (
        clear["action"] == "clear"
        and clear["set"] == {}
        and clear["remove"] == ["average_heart_rate", "kilojoule", "max_heart_rate", "strain"]
    )
    assert clear["archive"]["found"] is False and clear["archive"]["reason"] == "archived, no cycle started on the day"
    assert red["action"] == "rederive" and red["archive"]["cycle_id"] == 3 and red["archive"]["key"] == "raw/whoop/cycle/2021/01/04.json"
    assert (
        red["set"] == {"strain": "4.25", "kilojoule": "7000.5", "average_heart_rate": "58", "max_heart_rate": "120"} and red["remove"] == []
    )
    assert noop["action"] == "rederive" and noop["no_op"] and noop["prev_day_cycle_id"] == 5 and noop["archive"]["cycle_id"] == 6
    assert (s["rederive"], s["clear"], s["raw_cycle_found"], s["raw_cycle_missing"], s["recovery_rows_left_untouched"]) == (2, 1, 2, 1, 1)
    assert s["simulated_unexplained_duplicates_after_apply"] == [] and s["simulated_shape_matches_attested_distinct_cycles"] == [
        "2021-01-07"
    ]


def test_rederived_values_come_through_the_live_writers_transform(env, monkeypatch):
    calls = []
    real = R.whoop_lambda._extract_cycle

    def spy(payload, day):
        calls.append(day)
        out = real(payload, day)
        return {**out, "strain": Decimal("99.99")} if out else out

    monkeypatch.setattr(R.whoop_lambda, "_extract_cycle", spy)
    plan = R.build_plan(env["store"].items(), env["read"])
    assert "2021-01-04" in calls and _rows(plan)["2021-01-04"]["set"]["strain"] == "99.99", "the plan must use the writer's function"


def test_archive_keys_come_from_the_raw_layout_facet():
    keys = [k for k, _ in R.archive_candidates("2021-03-09")]
    assert keys[0] == R.source_registry.raw_date_key("whoop", "2021-03-09")
    assert keys[1] == R.source_registry.raw_date_key("whoop", "2021-03-09", "cycle")
    assert keys[2] == "raw/whoop/cycle/2021/03/09.json"


def test_combined_generation_envelope_is_read(env):
    arch = {R.archive_candidates("2021-01-04")[0][0]: {"fetched_at": "x", "raw": {"cycle": {"records": [_rec(9, "2021-01-04", A)]}}}}
    got = R.derive_from_archive("2021-01-04", arch.get)
    assert got["found"] and got["cycle_id"] == 9 and got["checked"][0]["exists"]


# ── apply: approval, backup, conditional writes, only five fields ───────────────────────────────────


def test_approval_refuses_a_mismatch(env, tmp_path):
    with pytest.raises(R.Refused, match="does not match the plan file"):
        _apply(env, approved="0" * 64)
    tampered = json.loads(open(env["path"]).read())
    tampered["rows"][0]["set"] = {"strain": "1"}
    bad = tmp_path / "tampered.json"
    bad.write_text(json.dumps(tampered))
    with pytest.raises(R.Refused, match="sha256 over its rows"):
        R.apply_plan(str(bad), tampered["plan_id"], env["store"], StubS3(env["events"]), env["read"], env["out"])
    env["table"].items["DATE#2021-01-02"]["hrv"] = D("1")  # the live row moved after the plan
    with pytest.raises(R.Refused, match="re-derived from the live rows"):
        _apply(env)
    assert env["events"] == [], "a refused approval writes nothing — not even the backup"


@pytest.mark.parametrize("s3_kw", [{"corrupt_get": True}, {"fail_put": True}])
def test_no_write_before_the_backup_is_verified(env, s3_kw):
    before = copy.deepcopy(env["table"].items)
    with pytest.raises(Exception):
        _apply(env, s3=StubS3(env["events"], **s3_kw))
    assert not [e for e in env["events"] if e[0] in ("update", "put")] and env["table"].items == before


def test_backup_precedes_every_write_and_is_never_overwritten(env):
    result, s3 = _apply(env)
    ev = env["events"]
    first_write = next(i for i, e in enumerate(ev) if e[0] == "update")
    key = f"backups/whoop-dedup-5002/{env['plan']['plan_id']}/export.json"
    assert ev.index(("s3put", key)) < ev.index(("s3get", key)) < first_write
    assert hashlib.sha256(s3.objs[key]).hexdigest() == result["backup"]["sha256"] == s3.objs[key + ".sha256"].decode().strip()
    assert open(result["backup"]["local"], "rb").read() == s3.objs[key]
    assert result["rows_written"] == 2 and result["rows_no_op"] == 1
    with pytest.raises(R.Refused):  # a second apply: the live rows no longer re-derive the approved plan
        _apply(env, s3=s3)


def test_conditional_write_aborts_on_a_changed_row(env, monkeypatch):
    real_get = env["store"].get

    def stale_get(sk):  # the consistent read sees the plan's row, then the row moves before the write lands
        item = real_get(sk)
        env["table"].items["DATE#2021-01-02"]["hrv"] = D("1")
        return item

    monkeypatch.setattr(env["store"], "get", stale_get)
    with pytest.raises(R.Refused, match="DATE#2021-01-02 write refused"):
        _apply(env)
    assert "strain" in env["table"].items["DATE#2021-01-02"], "the refused row keeps its fields"
    assert not [e for e in env["events"] if e[0] == "update"]


def test_digest_check_stops_before_the_write(env, monkeypatch):
    real_get = env["store"].get
    monkeypatch.setattr(env["store"], "get", lambda sk: {**real_get(sk), "hrv": D("2")})
    with pytest.raises(R.Refused, match="changed since the plan"):
        _apply(env)
    assert not [e for e in env["events"] if e[0] == "update"]


def test_only_the_five_fields_change(env):
    before = copy.deepcopy(env["table"].items)
    _apply(env)
    after = env["table"].items
    assert set(after) == set(before), "no item created or deleted"
    for sk in before:
        rest_b = {k: v for k, v in before[sk].items() if k not in R.FIELDS}
        rest_a = {k: v for k, v in after[sk].items() if k not in R.FIELDS}
        assert R.wire(rest_a) == R.wire(rest_b), f"{sk}: a non-cycle attribute changed"
    assert not any(f in after["DATE#2021-01-02"] for f in R.FIELDS), "clear removes the five"
    assert after["DATE#2021-01-02"]["sleep_duration_hours"] == D("7.5") and after["DATE#2021-01-02"]["tags"] == {"a", "b"}
    assert {f: after["DATE#2021-01-04"][f] for f in ("strain", "kilojoule")} == {"strain": D("4.25"), "kilojoule": D("7000.5")}
    untouched = set(before) - {"DATE#2021-01-02", "DATE#2021-01-04"}
    assert all(R.wire(after[sk]) == R.wire(before[sk]) for sk in untouched)


def test_update_args_refuse_any_field_outside_the_five(env):
    pre = env["table"].items["DATE#2021-01-02"]
    with pytest.raises(R.Refused):
        R.update_args({"sk": pre["sk"], "set": {"recovery_score": "1"}, "remove": []}, pre)
    args = R.update_args({"sk": pre["sk"], "set": {}, "remove": ["strain"]}, pre)
    named = {v for k, v in args["ExpressionAttributeNames"].items() if k.startswith(("#s", "#r"))}
    assert named == {"strain"} and "attribute_exists(#pk)" in args["ConditionExpression"]


def test_apply_never_creates_an_item(env):
    gone = env["table"].items.pop("DATE#2021-01-02")
    entry = _rows(env["plan"])["2021-01-02"]
    with pytest.raises(ConditionFailed):
        env["store"].update(R.update_args(entry, gone))
    assert "DATE#2021-01-02" not in env["table"].items


# ── verify, the untouched recovery rows, rollback ──────────────────────────────────────────────────


def test_verify_reports_zero_after_apply_and_the_recovery_rows_unchanged(env):
    pre = R.verify(env["plan"], env["store"])
    assert not pre["ok"] and pre["duplicates"] == 2
    _apply(env)
    post = R.verify(env["plan"], env["store"])
    assert post["ok"] and post["duplicates"] == 0 and post["recovery_rows_changed"] == [] and post["recovery_rows"] == 1
    assert post["shape_matches_attested_distinct_cycles"] == ["2021-01-07"]
    env["table"].items["DATE#2021-01-05"]["recovery_score"] = D(1)
    assert R.verify(env["plan"], env["store"])["recovery_rows_changed"] == ["DATE#2021-01-05"]


def test_rollback_restores_byte_identical_pre_images(env):
    snapshot = {sk: R.wire(i) for sk, i in env["table"].items.items()}
    result, s3 = _apply(env)
    dry = R.rollback(result["backup"]["local"], env["store"], s3, apply=False)
    assert dry["restored"] == ["DATE#2021-01-02", "DATE#2021-01-04"] and not [e for e in env["events"] if e[0] == "put"]
    done = R.rollback(f"s3://test-bucket/{result['backup']['key']}", env["store"], s3, apply=True)
    assert done["refused"] == [] and done["already_pre_image"] == ["DATE#2021-01-07"]
    assert {sk: R.wire(i) for sk, i in env["table"].items.items()} == snapshot


def test_rollback_refuses_a_row_changed_since_the_apply(env):
    result, s3 = _apply(env)
    env["table"].items["DATE#2021-01-04"]["hrv"] = D("3")
    rep = R.rollback(result["backup"]["local"], env["store"], s3, apply=True)
    assert rep["refused"] == ["DATE#2021-01-04"] and env["table"].items["DATE#2021-01-04"]["hrv"] == D("3")


def test_rollback_refuses_an_export_that_fails_its_hash(env):
    result, s3 = _apply(env)
    with open(result["backup"]["local"], "ab") as fh:
        fh.write(b" ")
    with pytest.raises(bk.BackupError):
        R.rollback(result["backup"]["local"], env["store"], s3, apply=True)


def test_out_dir_inside_the_repo_is_refused():
    with pytest.raises(SystemExit):
        R._out_dir(os.path.join(ROOT, "tmp_whoop_plan"))
