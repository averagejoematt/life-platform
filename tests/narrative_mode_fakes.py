"""tests/narrative_mode_fakes.py — set the operating profile and the clock for the coach-narrative mode tests (#6748).

`Profile` stands in for SSM with the reader's own code above it, so every document goes through the real validator: a
document the reader would refuse makes the test fail here instead of silently testing the default profile. `set_day`
freezes the reader's clock and the Pacific day read through `common.pacific_time`. No AWS client is built and no live clock is read.
"""

from __future__ import annotations

import datetime as _dt
import json

from ai import operating_profile as op
from botocore.exceptions import ClientError
from common.pacific_time import PACIFIC
from test_narrative_stop_6395 import Table


def document(mode="full", since="2026-03-02", prev="full", **fields):
    doc = {
        "v": 1,
        "profile": "FULL",
        "modes": {"coach_narratives": {"mode": mode, "since": since, "prev": prev}},
        "until": None,
        "revert": None,
        "change": {"who": "owner", "why": "synthetic test state", "made_at": f"{since}T15:00:00Z", "review_on": "2026-12-31"},
    }
    return {**doc, **fields}


class Profile:
    """The parameter: `doc` is the document, None is "absent". `write` takes effect on the next read."""

    def __init__(self, monkeypatch):
        self.doc = None
        self.error = ""  # an SSM error code: every read raises it until it is cleared
        self.now = _dt.datetime(2026, 3, 2, 18, 0, tzinfo=_dt.timezone.utc)
        outer = self

        class Clock(_dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return outer.now.astimezone(tz) if tz else outer.now.replace(tzinfo=None)

        monkeypatch.setattr(op, "datetime", Clock)
        monkeypatch.setattr("common.pacific_time.pacific_today", lambda: outer.now.astimezone(PACIFIC).strftime("%Y-%m-%d"))
        monkeypatch.setattr(op, "_client", lambda: self)
        for field, empty in (("doc", None), ("reason", ""), ("read_at", 0.0)):  # the reader keeps its last valid document:
            monkeypatch.setitem(op._cache, field, empty)  # start with none, and leave none behind for the next test
        self._reset = lambda: monkeypatch.setitem(op._cache, "ts", 0.0)
        self._reset()

    def get_parameter(self, **_kw):
        if self.error:
            raise ClientError({"Error": {"Code": self.error, "Message": "synthetic"}}, "GetParameter")
        if self.doc is None:
            raise ClientError({"Error": {"Code": "ParameterNotFound", "Message": "absent"}}, "GetParameter")
        return {"Parameter": {"Value": json.dumps(self.doc)}}

    def write(self, doc):
        assert doc is None or op.validate(doc) == [], op.validate(doc)
        self.doc = doc
        self._reset()

    def new_process(self):
        """Forget the last valid document, as a cold start does."""
        op._cache.update(doc=None, reason="", read_at=0.0)
        self._reset()

    def set_day(self, day: str, hour_utc: int = 18):
        y, m, d = (int(p) for p in day.split("-"))
        self.now = _dt.datetime(y, m, d, hour_utc, 0, tzinfo=_dt.timezone.utc)
        self._reset()


class DayTable(Table):
    """`Table` plus what the record of paused days uses: ADD on a string set, a conditional SET, BETWEEN, and ALL_NEW.

    Strict on purpose: an update this class does not understand fails the test. `fail` decides which calls raise: it is
    asked with the operation's name and its arguments, and every call is logged in `calls` in order. `lose_reply` is
    asked the same for a write that took effect: the write stands and the caller still sees an error, as on a time-out."""

    def __init__(self, rows):
        super().__init__(rows)
        self.calls: list = []
        self.fail = self.lose_reply = lambda _op, _kw: False

    def _replied(self, op, kw, reply=None):
        if self.lose_reply(op, kw):
            raise RuntimeError(f"synthetic lost reply to {op}")
        return reply

    def _called(self, op, kw):
        self.calls.append((op, kw))
        if self.fail(op, kw):
            raise RuntimeError(f"synthetic {op} failure")

    def get_item(self, **kw):
        self._called("get_item", kw)
        return super().get_item(**kw)

    def put_item(self, Item, **kw):
        self._called("put_item", {"Item": Item, **kw})
        if "ConditionExpression" in kw and not self._claim_is_free(Item, kw["ConditionExpression"], kw.get("ExpressionAttributeValues")):
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException", "Message": "synthetic"}}, "PutItem")
        super().put_item(Item, **kw)
        self._replied("put_item", {"Item": Item, **kw})

    def _claim_is_free(self, item, condition, values):
        """The claim on a day's roster (`coach.narrative_run.claim`): each clause it may use, and no other. A value sent
        and not used is refused, as DynamoDB refuses it."""
        row, values = self.store.get((item["pk"], item["sk"])), values or {}
        clauses = {
            "attribute_not_exists(pk)": lambda: row is None,
            "claimed_by = :holder": lambda: row is not None and row["claimed_by"] == values[":holder"],
            "lease_until < :now": lambda: row is not None and row["lease_until"] < values[":now"],
        }
        used = condition.split(" OR ")
        assert set(used) <= set(clauses) and all(any(name in clause for clause in used) for name in values), (condition, values)
        return any([clauses[clause]() for clause in used])

    def query(self, **kw):
        self._called("query", kw)
        return super().query(**kw)

    def _match(self, kce, eav, item):
        if isinstance(kce, str) and " BETWEEN " in kce:
            low, high = (eav[name] for name in kce.split(" BETWEEN ")[1].split(" AND "))
            return item["pk"] == eav[":pk"] and low <= item["sk"] <= high
        return super()._match(kce, eav, item)

    def update_item(self, **kw):
        self._called("update_item", kw)
        key, expr, values = kw["Key"], kw["UpdateExpression"], kw["ExpressionAttributeValues"]
        row = self.store.setdefault((key["pk"], key["sk"]), dict(key))
        condition = kw.get("ConditionExpression")
        if condition:
            field = expr.removeprefix("SET ").split(" = ")[0]
            assert condition == f"attribute_not_exists({field}) OR {field} < :today", condition
            if field in row and not row[field] < values[":today"]:
                raise ClientError({"Error": {"Code": "ConditionalCheckFailedException", "Message": "synthetic"}}, "UpdateItem")
        if expr.startswith("ADD "):
            field, name = expr.removeprefix("ADD ").split(" ")
            assert isinstance(values[name], set) and values[name], "DynamoDB refuses an empty set"
            row[field] = set(row.get(field) or ()) | values[name]
            assert kw.get("ReturnValues") == "ALL_NEW"
            return self._replied("update_item", kw, {"Attributes": dict(row)})
        super().update_item(**{k: v for k, v in kw.items() if k != "ConditionExpression"})
        return self._replied("update_item", kw, {})
