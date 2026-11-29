"""structured_scoring.py — the scores of a structured prediction (method 2, #6408). Pure: no I/O, no clock.

  * quantile answers (q10, q50, q90): the PINBALL loss, averaged over the three quantiles, in the metric's own unit;
    and whether the reading fell inside [q10, q90] (the 80% interval's coverage);
  * probability answers: the BRIER score against the outcome (1 when the event happened, else 0);
  * skill against a reference: ``1 - (mean forecaster loss / mean reference loss)`` over the SAME resolved questions —
    positive means the forecaster lost less. A ratio inside one question family, so no unit is ever pooled with another;
  * uncertainty: a block bootstrap BY ROUND. Every answer in a round comes from one model call over one evidence
    snapshot, so answers inside a round are not independent of each other; the round is the unit that is resampled.
    ``block_rounds=2`` resamples adjacent pairs of rounds, for the case where neighbouring rounds are correlated too.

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
    if ref <= 0:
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
    data. Returns ``{"skill", "lo", "hi", "rounds", "n", "block_rounds", "resamples"}``; None with no pairs, with fewer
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
    blocks = [rounds[i : i + block_rounds] for i in range(len(rounds) - block_rounds + 1)]
    need = -(-len(rounds) // block_rounds)  # blocks per resample, rounded up
    rng = random.Random(seed)
    stats = []
    for _ in range(resamples):
        f_sum = r_sum = 0.0
        for _b in range(need):
            for rid in blocks[rng.randrange(len(blocks))]:
                for f_loss, r_loss in by_round[rid]:
                    f_sum += f_loss
                    r_sum += r_loss
        if r_sum > 0:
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


# ── the evidence level a result may be reported at (the wording itself is the page's; this is the rule) ──────────
#: The evidence size is counted in ROUNDS, never in answers: a round's answers share one model call and one snapshot.
MIN_ROUNDS_FOR_SKILL = 12
TOO_EARLY, NO_DETECTABLE_DIFFERENCE, BETTER, WORSE = "too_early", "no_detectable_difference", "better", "worse"


def evidence_level(one_round: Optional[dict], two_round: Optional[dict], other_reference_skills: Sequence[Optional[float]] = ()) -> str:
    """Which statement a family's result permits. A direction is stated only when there are at least
    ``MIN_ROUNDS_FOR_SKILL`` scored rounds (the count of answers is not evidence size and is not tested) AND the 95% interval
    against the DESIGNATED reference excludes zero under BOTH block lengths, on the same side. "Better" also needs the
    point skill against each other reference (``other_reference_skills``) to be zero or above: beating the designated
    reference while losing to another one is not added value. Reaching the round count is a checkpoint, not a result:
    an interval that includes zero reads as no detectable difference however many rounds have run."""
    if not one_round or one_round["rounds"] < MIN_ROUNDS_FOR_SKILL:
        return TOO_EARLY
    if not two_round:
        return NO_DETECTABLE_DIFFERENCE
    if one_round["lo"] > 0 and two_round["lo"] > 0:
        return BETTER if all(s is not None and s >= 0 for s in other_reference_skills) else NO_DETECTABLE_DIFFERENCE
    if one_round["hi"] < 0 and two_round["hi"] < 0:
        return WORSE
    return NO_DETECTABLE_DIFFERENCE
