"""evaluator_helpers.py — three small pure helpers of the daily prediction evaluator.

Moved verbatim out of ``coach_prediction_evaluator.py`` (#6408) to pay for the lines of the structured-prediction
hand-off added there: that module sits at its recorded size ceiling (``tests/test_module_size_guard.py``). Semantics
are unchanged, and the evaluator re-imports each name, so ``coach_prediction_evaluator._safe_float`` (and the other
two) read exactly as they did.
"""

import re
from decimal import Decimal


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


def _safe_float(item, field, default=None):
    """Safely extract a numeric value from a DynamoDB item."""
    if item and field in item:
        try:
            return float(item[field])
        except (TypeError, ValueError):
            return default
    return default


def _slugify(text):
    """Create a URL-safe slug from text for LEARNING# sort keys."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower().strip())
    return slug[:60].strip("-")
