"""mobility_routine.py — the mobility routine document, and the two link codecs around it.

One document passes between the generator, the planner and whatever plays the session. It knows
nothing about Hevy. The timer page (site/assets/js/mobility_segments.js) reads and writes the same
JSON, so the short keys below are a wire contract:

  routine   v version(1) · i session id · d date · k kind · m mode · c context · s steps
  step      [pose_id, name, side "b|l|r", dose "s|r", amount, est_seconds, transition_s]
  result    v · r routine · a started · z ended · p performed steps
  performed [end "t|s|a", held_seconds, confirm "d|m|n" or null]

A link is "#r=" + base64url(zlib(json)). The fragment never reaches a server, and the reason lines
are left out of it on purpose: one of them can name a pose the owner cannot do yet.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import zlib
from dataclasses import dataclass
from typing import Any

SESSION_KINDS = ("full_body", "upper", "lower", "hips", "back_spine", "pre_sleep", "targeted")
MODES = ("express", "standard", "extended", "in_lift")
CONTEXTS = ("standalone", "in_lift")
SIDES = ("both", "left", "right")
END_STATES = ("timer", "skipped", "abandoned")  # how the step ended; "timer" is not "physically done"
CONFIRMS = ("done", "modified", "not_done")  # what the owner said afterwards

TIMER_BASE = "https://averagejoematt.com/mobility/"
_VERSION = 1
_MAX_JSON_BYTES = 64_000

_SIDE_CODE = {"both": "b", "left": "l", "right": "r"}
_END_CODE = {"timer": "t", "skipped": "s", "abandoned": "a"}
_CONFIRM_CODE = {"done": "d", "modified": "m", "not_done": "n"}
_SIDE_OF = {v: k for k, v in _SIDE_CODE.items()}
_END_OF = {v: k for k, v in _END_CODE.items()}
_CONFIRM_OF = {v: k for k, v in _CONFIRM_CODE.items()}


@dataclass(frozen=True)
class Step:
    pose_id: str
    name: str
    side: str
    seconds: int | None
    reps: int | None
    est_seconds: int  # equals `seconds` for a hold; the planning estimate for repetitions
    transition_s: int
    reason: str

    def __post_init__(self) -> None:
        if (self.seconds is None) == (self.reps is None):
            raise ValueError("a step has either seconds or reps")
        if self.side not in SIDES:
            raise ValueError(f"unknown side {self.side!r}")
        amount = self.seconds if self.seconds is not None else self.reps
        if not amount or amount < 1 or self.est_seconds < 1 or self.transition_s < 0:
            raise ValueError("a step needs a positive dose")


@dataclass(frozen=True)
class Routine:
    session_id: str
    date: str
    kind: str
    mode: str
    context: str
    steps: tuple[Step, ...]

    def __post_init__(self) -> None:
        if self.kind not in SESSION_KINDS or self.mode not in MODES or self.context not in CONTEXTS:
            raise ValueError("unknown session kind, mode or context")
        if not self.steps:
            raise ValueError("a routine needs at least one step")

    def planned_seconds(self) -> int:
        return sum(s.est_seconds + s.transition_s for s in self.steps)


@dataclass(frozen=True)
class PerformedStep:
    index: int
    end: str
    held_s: int
    confirm: str | None


@dataclass(frozen=True)
class Performed:
    routine: Routine
    started_at: str
    ended_at: str
    steps: tuple[PerformedStep, ...]

    def __post_init__(self) -> None:
        if [s.index for s in self.steps] != list(range(len(self.routine.steps))):
            raise ValueError("performed steps do not match the routine")

    @property
    def confirmed(self) -> bool | None:
        """His word on the steps whose timer ran out: True if he did any, False if he did none, None if any is unanswered
        or there were none. The timer alone is never a confirmation."""
        answers = [s.confirm for s in self.steps if s.end == "timer"]
        if not answers or None in answers:
            return None
        return any(a != "not_done" for a in answers)


def session_id_for(date: str, kind: str, mode: str, context: str, seed: int) -> str:
    return hashlib.sha256(f"{date}|{kind}|{mode}|{context}|{seed}".encode()).hexdigest()[:12]


def _pack(prefix: str, obj: dict[str, Any]) -> str:
    raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
    return prefix + base64.urlsafe_b64encode(zlib.compress(raw, 9)).decode().rstrip("=")


def _unpack(prefix: str, text: str) -> dict[str, Any]:
    text = text.strip().lstrip("#")
    if not text.startswith(prefix):
        raise ValueError(f"expected a code starting {prefix!r}")
    body = text[len(prefix) :]
    try:
        packed = base64.b64decode(body + "=" * (-len(body) % 4), altchars=b"-_", validate=True)
        inflater = zlib.decompressobj()
        raw = inflater.decompress(packed, _MAX_JSON_BYTES)
        if not inflater.eof:
            raise ValueError("the code is truncated or too large")
        obj = json.loads(raw)
    except (binascii.Error, zlib.error, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"unreadable code: {e}") from e
    if not isinstance(obj, dict) or obj.get("v") != _VERSION:
        raise ValueError("unknown code version")
    return obj


def _routine_obj(r: Routine) -> dict[str, Any]:
    steps = [
        [s.pose_id, s.name, _SIDE_CODE[s.side], "s" if s.seconds else "r", s.seconds or s.reps, s.est_seconds, s.transition_s]
        for s in r.steps
    ]
    return {"v": _VERSION, "i": r.session_id, "d": r.date, "k": r.kind, "m": r.mode, "c": r.context, "s": steps}


def _routine_from(obj: Any) -> Routine:
    try:
        steps = []
        for pose_id, name, side, dose, amount, est, transition in obj["s"]:
            if dose not in ("s", "r"):
                raise ValueError("unknown dose")
            seconds, reps = (int(amount), None) if dose == "s" else (None, int(amount))
            steps.append(Step(str(pose_id), str(name), _SIDE_OF[side], seconds, reps, int(est), int(transition), ""))
        return Routine(str(obj["i"]), str(obj["d"]), str(obj["k"]), str(obj["m"]), str(obj["c"]), tuple(steps))
    except (KeyError, TypeError) as e:
        raise ValueError(f"malformed routine: {e}") from e


def to_fragment(r: Routine) -> str:
    return _pack("r=", _routine_obj(r))


def timer_url(r: Routine, base: str = TIMER_BASE) -> str:
    return f"{base}#{to_fragment(r)}"


def from_timer_url(url: str) -> Routine:
    """The session a timer link holds, without the reasons, which never travel in it."""
    return _routine_from(_unpack("r=", url.partition("#")[2]))


def from_result_code(code: str) -> Performed:
    obj = _unpack("d=", "".join(code.split()))
    try:
        steps = tuple(
            PerformedStep(i, _END_OF[end], max(0, int(held)), _CONFIRM_OF[confirm] if confirm else None)
            for i, (end, held, confirm) in enumerate(obj["p"])
        )
        return Performed(_routine_from(obj["r"]), str(obj["a"]), str(obj["z"]), steps)
    except (KeyError, TypeError) as e:
        raise ValueError(f"malformed result: {e}") from e
