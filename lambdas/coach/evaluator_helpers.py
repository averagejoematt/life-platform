"""evaluator_helpers.py — small pure helpers of the daily prediction evaluator.

Moved verbatim out of ``coach_prediction_evaluator.py`` (#6408) to pay for the lines of the structured-prediction
hand-off added there: that module sits at its recorded size ceiling (``tests/test_module_size_guard.py``). Semantics
are unchanged, and the evaluator re-imports each name, so ``coach_prediction_evaluator._days_since`` (and the others)
read exactly as they did. ``_safe_float`` was deliberately NOT moved: the registered fingerprint of
``_get_ewma_trend`` (``experiment.methods_registry``) covers the helpers it calls by name in its own module.
"""

import re
from datetime import datetime
from decimal import Decimal

# Emitted when the marker has never been written (grading has produced nothing in
# this experiment cycle). Any value >= the 14-day alarm threshold works; 999 reads
# unambiguously as "never" in a dashboard without pretending to be a real day count.
_NEVER_DECIDED_DAYS = 999


def _scalar_to_decimal(val):
    """Coerce a SCALAR numeric value to a 6-dp Decimal for DynamoDB writes.

    Distinct contract from numeric.floats_to_decimal (#1207): this coerces a
    single value via float() (accepting ints/str), rounds to 6 dp, and returns
    None on None/unparseable input — it is NOT a recursive structure walker, so
    it is deliberately not consolidated into the canonical helper.
    """
    if val is None:
        return None
    try:
        return Decimal(str(round(float(val), 6)))
    except Exception:
        return None


def _slugify(text):
    """Create a URL-safe slug from text for LEARNING# sort keys."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower().strip())
    return slug[:60].strip("-")


def _days_since(today_str, prior_str):
    """Whole days between two YYYY-MM-DD strings (>= 0), or the never sentinel if
    prior is missing/unparseable."""
    if not prior_str:
        return _NEVER_DECIDED_DAYS
    try:
        d = (datetime.strptime(today_str, "%Y-%m-%d") - datetime.strptime(prior_str, "%Y-%m-%d")).days
        return max(0, d)
    except (ValueError, TypeError):
        return _NEVER_DECIDED_DAYS


def _narratives_retired(today_str) -> bool:
    """#6408: True on and after ``narrative_cadence.RETIRED_ON``. Then no new method 1 call is filed and the pending
    corpus only drains, so its composition says nothing about grading health: the evaluator stops emitting
    GradableShare and prediction-gradable-share-low (treat_missing NOT_BREACHING) stands down. grading-stalled, which
    also resets on a method 2 resolution, keeps watching. Unknown (an import or parse failure) is False: emit as before.

    #6748: also True while the narratives ``standing_down`` (a reversible pause, and the days after it until the first
    narrative). The same gauge for the same reason; it resumes with the narratives."""
    try:
        from coach import narrative_cadence

        return narrative_cadence.retired(today_str) or narrative_cadence.standing_down(today_str)
    except Exception:  # noqa: BLE001
        return False
