"""common/apple_health_export_sums.py — the Apple Health export.xml day sums that are not one source's day (#6684).

WHAT WAS WRONG (evidence: the parser code, recovered from git history)

Two imports parsed a native Apple Health `export.xml` into `apple_health` day rows:
  * the 2026-02-22 bulk import (3,864 rows, 2012-06-03 .. 2026-02-21; raw copy at `raw/apple_health/` and
    `raw/matthew/apple_health/`), written by `backfill_apple_health.py` / `apple_health_lambda.process_xml`
    of the initial commit (6d63d22e2);
  * the 2026-06-20 one-time import (7 rows, 2026-06-14 .. 06-20), which reused `apple_health_lambda.process_xml`
    unchanged in that respect (5f689a62b).

Both added EVERY `<Record>` of a summed type into the day's total — `day_sums[date][field] += value` — with no
`sourceName` filter and no overlap removal. An export holds every sample from every writer (the phone, a watch,
Garmin Connect, WHOOP and any other app with HealthKit write access); Apple's own day totals pick one source per
interval by priority, they never add the writers together. The repo's own later parser said so in 2026-05
("Naive summation produces 2x-30x inflated values", `backfill_apple_health_export_v16.py` v16.1), but it only
re-imported a 32-day window; the two imports above were never redone.

The raw zone keeps only the parsed day sums (no per-source breakdown) and the original export.xml was not retained,
so these days cannot be re-derived from data the platform holds. They are TAGGED instead
(`deploy/tag_apple_health_export_sums_6684.py`), field by field:

    aggregate_unreliable_fields   the summed fields whose stored value IS the parser's sum (a list of names)
    aggregate_unreliable_reason   EXPORT_SUM_REASON
    aggregate_unreliable_at       when the tag was written

A field a later writer has since replaced (the live webhook wrote some of the last bulk days) is not listed.

THE READ RULE. `mask_export_sums(source, rows)` returns `apple_health` rows without the listed fields, so a reader
sees the day as having no value for them (absent, never 0 — ADR-104) and falls through to its next source (the
steps resolver goes to Garmin, for example). Every other field on the row (gait, heart rate, sleep records,
workouts) is untouched. It runs inside the platform's one read seam (`common.strava_read_seam.strava_read_seam`),
which every generic DynamoDB reader already passes its rows through, and it honours that seam's explicit
`keep_duplicates` opt-out for a reader that must see the partition verbatim (a data export, an audit).

Nothing is deleted: the stored values stay on the row (capture-all, owner rule 2026-10-04).

Pure — no boto3, no I/O, no clock reads.
"""

from __future__ import annotations

from typing import Any, Iterable

SOURCE = "apple_health"

#: Row attributes the tag writes.
FIELDS_ATTR = "aggregate_unreliable_fields"
REASON_ATTR = "aggregate_unreliable_reason"
AT_ATTR = "aggregate_unreliable_at"
TAG_ATTRS = (FIELDS_ATTR, REASON_ATTR, AT_ATTR)

#: The one reason this module knows. A row tagged for another reason is masked the same way.
EXPORT_SUM_REASON = "export_multi_source_sum_6684"

#: Every field the export parsers SUMMED per day (their `SUM_TYPES`, both versions: the initial commit's 36 plus
#: the two distances the 2026-06 version added). Averaged fields (heart rate, gait, the percent fields) are not here:
#: an average over every writer is a different question, and `spo2_pct` / `body_fat_pct` are #6683's.
EXPORT_SUM_FIELDS = frozenset(
    {
        "steps",
        "active_calories",
        "basal_calories",
        "flights_climbed",
        "distance_walk_run_miles",
        "distance_cycling_miles",
        "distance_swimming_miles",
        "distance_snow_miles",
        "nutrition_calories",
        "nutrition_protein_g",
        "nutrition_carbs_g",
        "nutrition_fat_g",
        "nutrition_fat_saturated_g",
        "nutrition_fat_mono_g",
        "nutrition_fat_poly_g",
        "nutrition_sugar_g",
        "nutrition_fiber_g",
        "nutrition_sodium_mg",
        "nutrition_cholesterol_mg",
        "nutrition_water_ml",
        "nutrition_potassium_mg",
        "nutrition_calcium_mg",
        "nutrition_iron_mg",
        "nutrition_magnesium_mg",
        "nutrition_vitamin_a_mcg",
        "nutrition_vitamin_c_mg",
        "nutrition_vitamin_d_mcg",
        "nutrition_vitamin_e_mg",
        "nutrition_vitamin_k_mcg",
        "nutrition_vitamin_b6_mg",
        "nutrition_vitamin_b12_mcg",
        "nutrition_zinc_mg",
        "nutrition_selenium_mcg",
        "nutrition_caffeine_mg",
        "nutrition_niacin_mg",
        "nutrition_thiamin_mg",
        "nutrition_riboflavin_mg",
        "nutrition_folate_mcg",
    }
)

#: Two stored values are the same number when they differ by no more than this (the parser rounded to 2 dp and the
#: Decimal cast keeps that, so the real difference is 0; the slack covers a float round trip).
MATCH_TOLERANCE = 0.011


def unreliable_fields(row: Any) -> frozenset:
    """The field names a row's tag lists (a list, a set or a DynamoDB string set); empty when untagged."""
    if not isinstance(row, dict):
        return frozenset()
    listed = row.get(FIELDS_ATTR)
    if not listed or isinstance(listed, (str, bytes)):
        return frozenset()
    try:
        return frozenset(str(f) for f in listed)
    except TypeError:
        return frozenset()


def mask_row(row: Any) -> Any:
    """A copy of `row` without the fields its tag lists; the row itself when it carries no tag."""
    drop = unreliable_fields(row)
    if not drop:
        return row
    return {k: v for k, v in row.items() if k not in drop}


def mask_export_sums(source: str, rows: Any) -> Any:
    """The read rule: `apple_health` rows lose their tagged fields; every other source passes through.

    `rows` takes the read seam's shapes: a list of day rows, a {date: row} dict of them, a single row, or None.
    """
    if source != SOURCE or not rows:
        return rows
    if isinstance(rows, list):
        return [mask_row(r) for r in rows]
    if isinstance(rows, dict) and FIELDS_ATTR not in rows and all(isinstance(v, dict) for v in rows.values()):
        return {k: mask_row(v) for k, v in rows.items()}
    return mask_row(rows)


def _num(v: Any):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def fields_still_from_export(row: dict, export_day: dict) -> list:
    """The summed fields whose stored value on `row` is the export parser's value in `export_day` (its raw object).

    Only a row the parser wrote qualifies at all: its `ingested_at` must equal the raw object's (the parser stamped
    both from one clock read). A field a later writer replaced no longer matches the parser's value and is left out.
    Sorted, so the tag is deterministic."""
    if not row or not export_day:
        return []
    stamp = row.get("ingested_at")
    if not stamp or str(stamp) != str(export_day.get("ingested_at")):
        return []
    out = []
    for field in EXPORT_SUM_FIELDS:
        parsed, stored = _num(export_day.get(field)), _num(row.get(field))
        if parsed is None or stored is None:
            continue
        if abs(stored - round(parsed, 2)) <= MATCH_TOLERANCE:
            out.append(field)
    return sorted(out)


def summarise(plan: Iterable[tuple]) -> dict:
    """Counts for a tagging plan of (date, fields) pairs: rows, per-field rows, rows per year. No values."""
    rows = 0
    per_field: dict[str, int] = {}
    per_year: dict[str, int] = {}
    for date, fields in plan:
        if not fields:
            continue
        rows += 1
        per_year[str(date)[:4]] = per_year.get(str(date)[:4], 0) + 1
        for f in fields:
            per_field[f] = per_field.get(f, 0) + 1
    return {"rows": rows, "per_field": dict(sorted(per_field.items())), "per_year": dict(sorted(per_year.items()))}
