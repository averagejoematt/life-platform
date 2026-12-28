"""What the timer page does in JavaScript, in Python, for the tests: read a link, write a result code."""

from training import mobility_routine as mr


def from_fragment(fragment: str) -> mr.Routine:
    return mr._routine_from(mr._unpack("r=", fragment))


def to_result_code(p: mr.Performed) -> str:
    steps = [[mr._END_CODE[s.end], s.held_s, mr._CONFIRM_CODE[s.confirm] if s.confirm else None] for s in p.steps]
    return mr._pack("d=", {"v": 1, "r": mr._routine_obj(p.routine), "a": p.started_at, "z": p.ended_at, "p": steps})
