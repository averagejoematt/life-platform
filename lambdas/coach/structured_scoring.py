"""structured_scoring.py — the scores of a structured prediction (method 2, #6408). Pure: no I/O, no clock.

  * quantile answers (q10, q50, q90): the PINBALL loss, averaged over the three quantiles, in the metric's own unit;
    and whether the reading fell inside [q10, q90] (the 80% interval's coverage);
  * probability answers: the BRIER score against the outcome (1 when the event happened, else 0);
  * skill against a reference: ``1 - (mean forecaster loss / mean reference loss)`` over the SAME resolved questions —
    positive means the forecaster lost less. A ratio inside one question family, so no unit is ever pooled with another;
  * uncertainty: a block bootstrap BY ROUND. Every answer in a round comes from one model call over one evidence
    snapshot, so answers inside a round are not independent of each other; the round is the unit that is resampled.
    That successive rounds are independent of each other is an ASSUMPTION, not a finding (they share evidence and
    the metrics are autocorrelated). ``block_rounds=2`` resamples adjacent pairs of rounds as a SENSITIVITY check on
    that assumption; it does not measure an effective sample size, and neither interval is a significance test;
  * a result is scored inside one segment (``segment_of``: method, registry, prompt and model version) and never
    across two, and never includes a shakedown row (``scored_rows``).

The bootstrap is seeded: the same pairs give the same interval on every run.
"""

from __future__ import annotations

import random
from typing import Iterable, Mapping, Optional, Sequence

QUANTILE_LEVELS = (0.1, 0.5, 0.9)
QUANTILE_KEYS = ("q10", "q50", "q90")
INTERVAL_NOMINAL = 0.8
PROB_MIN, PROB_MAX = 0.02, 0.98
BOOTSTRAP_RESAMPLES = 10000
BOOTSTRAP_SEED = 6408
CI_LEVEL = 0.95
#: A reference mean loss at or below this is treated as zero: the skill ratio is undefined, and is reported so.
ZERO_LOSS = 1e-9


def pinball(level: float, quantile: float, actual: float) -> float:
    """The pinball loss of one quantile at one level: ``level * (actual - q)`` when the reading is above the
    quantile, ``(1 - level) * (q - actual)`` when it is below. Zero only when the quantile equals the reading."""
    diff = actual - quantile
    return level * diff if diff >= 0 else (level - 1.0) * diff


def pinball_mean(answer: Mapping, actual: float) -> float:
    """Mean pinball loss over q10, q50 and q90, in the metric's unit."""
    return sum(pinball(lv, float(answer[k]), actual) for lv, k in zip(QUANTILE_LEVELS, QUANTILE_KEYS)) / len(QUANTILE_LEVELS)


def covered(answer: Mapping, actual: float) -> bool:
    """True when the reading is inside the stated 80% interval, ends included."""
    return float(answer["q10"]) <= actual <= float(answer["q90"])


def brier(probability: float, happened: bool) -> float:
    return (float(probability) - (1.0 if happened else 0.0)) ** 2


def clamp_probability(p: float) -> float:
    return min(PROB_MAX, max(PROB_MIN, float(p)))


def skill(forecaster_losses: Sequence[float], reference_losses: Sequence[float]) -> Optional[float]:
    """``1 - mean(forecaster) / mean(reference)`` over paired losses; None when there is no pair or the reference's
    mean loss is zero (a reference that was exactly right every time leaves no ratio to report)."""
    if not forecaster_losses or len(forecaster_losses) != len(reference_losses):
        return None
    ref = sum(reference_losses) / len(reference_losses)
    if not ref > ZERO_LOSS:  # zero, vanishing or not a number: undefined — never infinite, never a favourable figure
        return None
    return 1.0 - (sum(forecaster_losses) / len(forecaster_losses)) / ref


def coverage(flags: Iterable[bool]) -> Optional[dict]:
    """``{"covered", "n", "share"}`` for a list of interval hits; None when empty."""
    flags = [bool(f) for f in flags]
    if not flags:
        return None
    return {"covered": sum(flags), "n": len(flags), "share": sum(flags) / len(flags)}


def _percentile(sorted_vals: Sequence[float], q: float) -> float:
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def resample_rounds(rounds: list, block_rounds: int, rng: random.Random) -> list:
    """One moving-block resample of ``rounds`` (ordered): blocks of ``block_rounds`` consecutive rounds drawn with
    replacement until the resample holds EXACTLY ``len(rounds)`` rounds — the last block drawn is truncated when it
    would overrun (owner observation (c), 2026-11-29), so an odd-sized sample under two-round blocks keeps its round
    count instead of gaining one."""
    blocks = [rounds[i : i + block_rounds] for i in range(len(rounds) - block_rounds + 1)]
    out: list = []
    while len(out) < len(rounds):
        out += blocks[rng.randrange(len(blocks))][: len(rounds) - len(out)]
    return out


def block_bootstrap_skill(
    pairs: Iterable[tuple],
    *,
    block_rounds: int = 1,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
    level: float = CI_LEVEL,
) -> Optional[dict]:
    """The skill of ``pairs`` with a block-bootstrap interval.

    ``pairs``: ``(round_id, forecaster_loss, reference_loss)`` for every resolved question of ONE family. Rounds are
    ordered by id; blocks of ``block_rounds`` consecutive rounds are resampled with replacement (a moving block, so
    with ``block_rounds=2`` rounds 1-2, 2-3, 3-4 ... are the blocks) until the resample holds as many rounds as the
    data — exactly as many: the final block is truncated when necessary (``resample_rounds``). Returns ``{"skill", "lo", "hi", "rounds", "n", "block_rounds", "resamples"}``; None with no pairs, with fewer
    rounds than one block, or when the reference's mean loss is zero."""
    by_round: dict = {}
    for round_id, f_loss, r_loss in pairs:
        by_round.setdefault(str(round_id), []).append((float(f_loss), float(r_loss)))
    rounds = sorted(by_round)
    if not rounds or block_rounds < 1 or len(rounds) < block_rounds:
        return None
    flat = [p for r in rounds for p in by_round[r]]
    point = skill([f for f, _r in flat], [r for _f, r in flat])
    if point is None:
        return None
    rng = random.Random(seed)
    stats = []
    for _ in range(resamples):
        f_sum = r_sum = 0.0
        for rid in resample_rounds(rounds, block_rounds, rng):
            for f_loss, r_loss in by_round[rid]:
                f_sum += f_loss
                r_sum += r_loss
        if r_sum > ZERO_LOSS:
            stats.append(1.0 - f_sum / r_sum)
    if not stats:
        return None
    stats.sort()
    tail = (1.0 - level) / 2.0
    return {
        "skill": point,
        "lo": _percentile(stats, tail),
        "hi": _percentile(stats, 1.0 - tail),
        "rounds": len(rounds),
        "n": len(flat),
        "block_rounds": block_rounds,
        "resamples": len(stats),
    }


# ── which rows may be scored together, and what a result may be called ───────────────────────────
SEGMENT_FIELDS = ("method_version", "registry_version", "prompt_version", "model_id")


def segment_of(row: Mapping) -> tuple:
    """The stratum a row belongs to: method, registry, prompt and model. A change of any of them mid-experiment is a
    different forecaster or a different question list, so it starts a new segment; segments are never pooled."""
    model = row.get("model")
    model_id = model.get("id") if isinstance(model, Mapping) else None
    return (str(row.get("method_version")), str(row.get("registry_version")), str(row.get("prompt_version")), str(model_id))


def scored_rows(rows: Iterable[Mapping]) -> list:
    """The rows a result may be built from: resolved, with a score, and not filed as a shakedown. A row whose
    ``shakedown`` flag is anything but exactly False is left out (fail closed)."""
    out = []
    for r in rows or []:
        res = r.get("resolution") if isinstance(r, Mapping) else None
        if r.get("status") == "resolved" and r.get("shakedown") is False and isinstance(res, Mapping) and res.get("score"):
            out.append(r)
    return out


def scored_rounds(rows: Iterable[Mapping]) -> int:
    """How many rounds the scored rows come from — the size of the evidence. Shakedown rounds are not among them."""
    return len({r.get("round_id") for r in scored_rows(rows)})


def family_pairs(rows: Iterable[Mapping], family: str, reference: Optional[str] = None) -> list:
    """``(round_id, forecaster_loss, reference_loss)`` for one family of ONE segment against one reference (each row's
    own designated reference by default). Raises ``ValueError`` when the rows span more than one segment, and when any
    scored row of the family has no score for the reference: a comparison over only the rows where a reference
    happened to exist would be a selected sample, so there is none."""
    rows = [r for r in scored_rows(rows) if r.get("family") == family]
    if len({segment_of(r) for r in rows}) > 1:
        raise ValueError("rows of more than one model, prompt, registry or method version: score each segment on its own")
    pairs = []
    for r in rows:
        name = reference or r.get("designated_reference")
        ref = (r["resolution"].get("reference_scores") or {}).get(name)
        key = "brier" if "brier" in r["resolution"]["score"] else "pinball"
        if not isinstance(ref, Mapping) or key not in ref:
            raise ValueError(f"{r.get('question_id')} in round {r.get('round_id')} has no {name} score: no comparison")
        pairs.append((r["round_id"], float(r["resolution"]["score"][key]), float(ref[key])))
    return pairs


#: The first report is made at this many SCORED ROUNDS. The count of answers is not the size of the evidence.
MIN_ROUNDS_FOR_REPORT = 12
TOO_EARLY, EXPLORATORY, UNDEFINED = "too_early", "exploratory", "undefined"


def evidence_level(one_round: Optional[dict], rounds: Optional[int] = None) -> str:
    """What a family's result may be called. There are three answers and none of them is a verdict:

    * ``too_early`` — fewer than ``MIN_ROUNDS_FOR_REPORT`` scored rounds: counts and coverage only;
    * ``undefined`` — the skill cannot be computed (the reference's loss was zero): reported as undefined;
    * ``exploratory`` — the measured difference and its interval may be shown, described as exploratory.

    Nothing here returns "better", "worse", "equivalent" or "no difference". With one subject, two primary families
    and a result looked at again at 26 and 52 rounds, an interval is a description of what was measured under a
    stated assumption (rounds resampled as independent blocks), not a test. ``rounds`` is the number of scored
    rounds when there is no bootstrap result to read it from."""
    n = one_round["rounds"] if one_round else (rounds or 0)
    if n < MIN_ROUNDS_FOR_REPORT:
        return TOO_EARLY
    return EXPLORATORY if one_round else UNDEFINED
