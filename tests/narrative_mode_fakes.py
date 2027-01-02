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
        if self.doc is None:
            raise ClientError({"Error": {"Code": "ParameterNotFound", "Message": "absent"}}, "GetParameter")
        return {"Parameter": {"Value": json.dumps(self.doc)}}

    def write(self, doc):
        assert doc is None or op.validate(doc) == [], op.validate(doc)
        self.doc = doc
        self._reset()

    def set_day(self, day: str, hour_utc: int = 18):
        y, m, d = (int(p) for p in day.split("-"))
        self.now = _dt.datetime(y, m, d, hour_utc, 0, tzinfo=_dt.timezone.utc)
        self._reset()
