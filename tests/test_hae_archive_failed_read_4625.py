"""tests/test_hae_archive_failed_read_4625.py — a failed read never replaces a day's Apple Health readings (#4625).

The four per-day archive writers (CGM, blood pressure, State of Mind, workouts) read the day's file, merge the new
delivery and write it back. A read that failed for any reason other than "the file does not exist yet" (throttle,
AccessDenied, a corrupt body) used to be logged as a warning and treated as an EMPTY file, so the write replaced every
earlier reading of the day with this delivery's. Now such a read writes nothing; the delivery's raw payload is archived
separately and a later delivery merges normally. The clean cases (new file, ordinary merge) are unchanged.
"""

from __future__ import annotations

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))

from ingestion import health_auto_export_archive as A  # noqa: E402


class _NoSuchKey(Exception):
    pass


class FakeS3:
    """get_object/put_object over a dict; `fail_reads` makes the next N reads raise like a throttled/denied S3."""

    class exceptions:  # noqa: N801 — boto3's shape
        NoSuchKey = _NoSuchKey

    def __init__(self):
        self.objects: dict = {}
        self.puts: list = []
        self.fail_reads = 0
        self.corrupt = False

    def get_object(self, Bucket, Key):  # noqa: N803
        if self.fail_reads:
            self.fail_reads -= 1
            raise RuntimeError("AccessDenied / SlowDown")
        if Key not in self.objects:
            raise _NoSuchKey(Key)
        body = b"{not json" if self.corrupt else self.objects[Key]

        class _B:
            def read(self_inner):
                return body

        return {"Body": _B()}

    def put_object(self, Bucket, Key, Body, ContentType):  # noqa: N803
        self.objects[Key] = Body.encode() if isinstance(Body, str) else Body
        self.puts.append(Key)


def _readings(*times):
    return [{"time": t, "value": 1} for t in times]


def _workouts(*ids):
    return [{"id": i, "start": f"2026-12-01T0{n}:00:00"} for n, i in enumerate(ids)]


WRITERS = [
    (A.save_cgm_readings_to_s3, _readings),
    (A.save_bp_readings_to_s3, _readings),
    (A.save_state_of_mind_to_s3, _readings),
    (A.save_workouts_to_s3, _workouts),
]


@pytest.mark.parametrize("save,make", WRITERS, ids=["cgm", "bp", "state_of_mind", "workouts"])
def test_a_failed_read_writes_nothing_and_the_day_survives(save, make):
    s3 = FakeS3()
    assert save(s3, "b", "matthew", "2026-12-01", make("a", "b")) == 2  # a new file is still created
    (key,) = s3.puts
    before = s3.objects[key]
    s3.fail_reads = 1
    assert save(s3, "b", "matthew", "2026-12-01", make("c")) == 0
    assert s3.objects[key] == before and len(s3.puts) == 1  # the day's earlier readings were not replaced


@pytest.mark.parametrize("save,make", WRITERS, ids=["cgm", "bp", "state_of_mind", "workouts"])
def test_after_a_failed_read_the_next_delivery_merges_onto_the_intact_day(save, make):
    s3 = FakeS3()
    save(s3, "b", "matthew", "2026-12-01", make("a", "b"))
    s3.fail_reads = 1
    save(s3, "b", "matthew", "2026-12-01", make("c"))  # skipped
    assert save(s3, "b", "matthew", "2026-12-01", make("b", "c")) == 1  # the retry: only "c" is new
    (key,) = set(s3.puts)
    assert len(json.loads(s3.objects[key])) == 3


@pytest.mark.parametrize("save,make", WRITERS, ids=["cgm", "bp", "state_of_mind", "workouts"])
def test_a_corrupt_stored_file_is_not_overwritten(save, make):
    s3 = FakeS3()
    save(s3, "b", "matthew", "2026-12-01", make("a"))
    (key,) = s3.puts
    s3.corrupt = True
    assert save(s3, "b", "matthew", "2026-12-01", make("z")) == 0
    assert len(s3.puts) == 1  # left for a human, never blind-replaced
