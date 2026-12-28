"""The mobility routine document and its two link codecs."""

import base64
import json
import os
import sys
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lambdas"))

from mobility_page_codec import from_fragment, to_result_code  # noqa: E402
from training.mobility_routine import (  # noqa: E402
    Performed,
    PerformedStep,
    Routine,
    Step,
    from_result_code,
    session_id_for,
    timer_url,
    to_fragment,
)


def _step(pose="pigeon", side="left", seconds=120, reps=None, est=120, reason="hips are due"):
    return Step(pose, pose.title(), side, seconds, reps, est, 10, reason)


def _routine(n=4):
    steps = []
    for i in range(n):
        steps += [_step(f"pose-number-{i}", "left"), _step(f"pose-number-{i}", "right")]
    steps.append(_step("cat-cow", "both", None, 10, 50))
    return Routine("a1b2c3d4e5f6", "2026-12-30", "hips", "standard", "standalone", tuple(steps))


def _pack(prefix, obj):
    return prefix + base64.urlsafe_b64encode(zlib.compress(json.dumps(obj).encode())).decode().rstrip("=")


def test_fragment_round_trips_everything_but_the_reasons():
    r = _routine()
    back = from_fragment(to_fragment(r))
    assert back.session_id == r.session_id and back.kind == r.kind and len(back.steps) == len(r.steps)
    assert [(s.pose_id, s.name, s.side, s.seconds, s.reps, s.est_seconds, s.transition_s) for s in back.steps] == [
        (s.pose_id, s.name, s.side, s.seconds, s.reps, s.est_seconds, s.transition_s) for s in r.steps
    ]
    assert to_fragment(back) == to_fragment(r)


def test_the_link_never_carries_a_reason_line():
    r = Routine("a1b2c3d4e5f6", "2026-12-30", "hips", "express", "standalone", (_step(reason="easier version of Saddle"),))
    raw = to_fragment(r).split("=", 1)[1]
    payload = zlib.decompress(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))).decode()
    assert "easier" not in payload and "Saddle" not in payload
    assert all(s.reason == "" for s in from_fragment(to_fragment(r)).steps)


def test_a_step_has_exactly_one_kind_of_dose():
    with pytest.raises(ValueError):
        _step(seconds=60, reps=5)
    with pytest.raises(ValueError):
        _step(seconds=None, reps=None)


@pytest.mark.parametrize("bad", ["", "r=", "r=AAAA", "x=abc", "r=%%%", "r=" + "A" * 200])
def test_malformed_fragment_is_a_value_error(bad):
    with pytest.raises(ValueError):
        from_fragment(bad)


def test_wrong_shapes_are_value_errors():
    for obj in ([], {}, {"v": 1}, {"v": 1, "i": "x", "d": "y", "k": "hips", "m": "express", "c": "standalone", "s": [["a"]]}):
        with pytest.raises(ValueError):
            from_fragment(_pack("r=", obj))


def test_an_oversized_payload_is_refused():
    with pytest.raises(ValueError):
        from_fragment(_pack("r=", {"v": 1, "pad": "a" * 2_000_000}))


def test_a_long_standard_link_stays_short():
    assert len(timer_url(_routine(5))) < 1800
    assert timer_url(_routine()).startswith("https://averagejoematt.com/mobility/#r=")


def test_session_id_is_stable_and_seeded():
    a = session_id_for("2026-12-30", "hips", "standard", "standalone", 0)
    assert a == session_id_for("2026-12-30", "hips", "standard", "standalone", 0)
    assert a != session_id_for("2026-12-30", "hips", "standard", "standalone", 1)
    assert len(a) == 12 and int(a, 16) >= 0


def test_planned_seconds_counts_holds_and_transitions():
    r = Routine("a1b2c3d4e5f6", "2026-12-30", "hips", "express", "standalone", (_step(), _step(side="right")))
    assert r.planned_seconds() == 2 * (120 + 10)


def test_result_code_carries_its_own_routine():
    r = _routine(1)
    steps = (PerformedStep(0, "timer", 120, "done"), PerformedStep(1, "skipped", 31, None), PerformedStep(2, "abandoned", 0, None))
    p = Performed(r, "2026-12-31T04:00:00.000Z", "2026-12-31T04:06:00.000Z", steps)
    back = from_result_code("  " + to_result_code(p) + "\n")
    assert back.steps == steps and back.routine.session_id == r.session_id
    assert back.confirmed is True  # the only timed step was done


def test_confirmed_needs_every_timed_step_answered():
    r = Routine("a1b2c3d4e5f6", "2026-12-30", "hips", "express", "standalone", (_step(), _step(side="right")))

    def performed(*confirms):
        return Performed(r, "a", "b", tuple(PerformedStep(i, "timer", 120, c) for i, c in enumerate(confirms)))

    assert performed("done", "modified").confirmed is True
    assert performed("done", None).confirmed is None


def test_a_truncated_or_mismatched_result_code_is_refused():
    r = _routine(1)
    code = to_result_code(Performed(r, "a", "b", tuple(PerformedStep(i, "timer", 1, None) for i in range(3))))
    with pytest.raises(ValueError):
        from_result_code(code[:-12])
    with pytest.raises(ValueError):
        Performed(r, "a", "b", (PerformedStep(0, "timer", 1, None),))
