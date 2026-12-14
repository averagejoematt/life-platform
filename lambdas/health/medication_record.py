"""medication_record.py — the temporal fields of a medication record, and how they are read (#6407).

A medication record is a `MED#<slug>` row of the owner clinical record (`scripts/load_clinical_record.py` is its only
writer; the record file is kept outside the repository). This module adds OPTIONAL temporal fields to that row and
is the one reader of them. It is not a medication manager: it records when something started, changed or stopped,
how well the date is known, where the information came from and when the platform learned it.

OPTIONAL FIELDS (every existing row stays valid; none is required)
  start_date / end_date     YYYY-MM-DD: when the medication took effect / stopped. The EFFECTIVE date.
  date_precision            `exact` | `approximate` | `unknown` — how well those dates are known.
  dose_changes              a list of `{effective_date, dose, date_precision, recorded_at}`: one entry a change.
  provenance                where the information came from (the owner's own words: "owner", "discharge letter").
  recorded_at               the instant the platform learned of the record. NOT the effective date. The loader sets
                            it once (the record file's value, else the stored row's, else the stored row's
                            `updated_at`, else the load time) and never moves it.
  end_recorded_at           the instant the platform learned of the end date, when later than `recorded_at`.
  changes_hr_baseline       true when the OWNER says this medication bears on heart-rate numbers. Never inferred.

RULES
  * NOTHING IS INFERRED. A row with no `start_date` has no start date: it reads `date_precision: unknown`, and no
    date is taken from a note, a status, a load stamp, a journal entry or any other source.
  * A change is DATED only when it has an effective date AND a precision other than `unknown`.
  * EFFECTIVE DATE AND RECORDED DATE ARE DIFFERENT THINGS. A change is known at an instant only if it was recorded at
    or before it, whatever its effective date: a start that took effect in March and was written down in May was not
    known in April (`known_at`).
  * PRIVATE BY DEFAULT. The clinical source is `TIER_INTERNAL` in `privacy.field_tiers`: never publishable. A
    medication record, and anything derived from one, is never eligible for a public surface or a public
    prediction, whatever tier a future registry change gives the source (`PUBLIC_ELIGIBLE` is the constant False).

Pure: no AWS, no clock.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Mapping, Optional

from common.pacific_time import parse_iso_utc

PRECISION_EXACT, PRECISION_APPROXIMATE, PRECISION_UNKNOWN = "exact", "approximate", "unknown"
DATE_PRECISIONS = (PRECISION_EXACT, PRECISION_APPROXIMATE, PRECISION_UNKNOWN)
KIND_START, KIND_STOP, KIND_DOSE_CHANGE = "medication_start", "medication_stop", "medication_dose_change"
#: A medication record never becomes public-eligible. Not a tier lookup: a constant.
PUBLIC_ELIGIBLE = False
TEMPORAL_FIELDS = (
    "start_date",
    "end_date",
    "date_precision",
    "dose_changes",
    "provenance",
    "recorded_at",
    "end_recorded_at",
    "changes_hr_baseline",
)

_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _day(value: Any) -> Optional[str]:
    s = str(value or "")
    if not _DAY.match(s):
        return None
    try:
        datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        return None
    return s


def precision_of(entry: Mapping[str, Any], has_date: bool) -> str:
    """The stated precision; a dated entry that states none is `exact`, an undated one `unknown`."""
    stated = str(entry.get("date_precision") or "").lower()
    if not has_date:
        return PRECISION_UNKNOWN
    return stated if stated in DATE_PRECISIONS else PRECISION_EXACT


def validate(entry: Mapping[str, Any]) -> list[str]:
    """What is wrong with a medication entry's temporal fields (empty = fine). Field names only, never values."""
    bad: list[str] = []
    for f in ("start_date", "end_date"):
        if entry.get(f) is not None and _day(entry.get(f)) is None:
            bad.append(f"{f} is not a YYYY-MM-DD date")
    if entry.get("date_precision") is not None and str(entry["date_precision"]).lower() not in DATE_PRECISIONS:
        bad.append(f"date_precision is not one of {', '.join(DATE_PRECISIONS)}")
    start, end = _day(entry.get("start_date")), _day(entry.get("end_date"))
    if start and end and end < start:
        bad.append("end_date is before start_date")
    for f in ("recorded_at", "end_recorded_at"):
        if entry.get(f) is not None and parse_iso_utc(entry.get(f)) is None:
            bad.append(f"{f} is not an ISO-8601 instant")
    if entry.get("changes_hr_baseline") is not None and not isinstance(entry["changes_hr_baseline"], bool):
        bad.append("changes_hr_baseline is not true or false")
    changes = entry.get("dose_changes")
    if changes is not None and not isinstance(changes, list):
        bad.append("dose_changes is not a list")
    for i, c in enumerate(changes if isinstance(changes, list) else ()):
        if not isinstance(c, Mapping):
            bad.append(f"dose_changes[{i}] is not an object")
            continue
        if c.get("effective_date") is not None and _day(c.get("effective_date")) is None:
            bad.append(f"dose_changes[{i}].effective_date is not a YYYY-MM-DD date")
        if c.get("date_precision") is not None and str(c["date_precision"]).lower() not in DATE_PRECISIONS:
            bad.append(f"dose_changes[{i}].date_precision is not one of {', '.join(DATE_PRECISIONS)}")
        if c.get("recorded_at") is not None and parse_iso_utc(c.get("recorded_at")) is None:
            bad.append(f"dose_changes[{i}].recorded_at is not an ISO-8601 instant")
    return bad


def recorded_at(entry: Mapping[str, Any], existing: Optional[Mapping[str, Any]], now: str) -> str:
    """The instant the platform learned of the record, fixed at first sight: the entry's own value, else the
    stored row's, else the stored row's `updated_at` (the earliest evidence the store has), else `now`."""
    for candidate in (entry.get("recorded_at"), (existing or {}).get("recorded_at"), (existing or {}).get("updated_at")):
        if candidate and parse_iso_utc(candidate) is not None:
            return str(candidate)
    return now


def changes(row: Mapping[str, Any]) -> list[dict]:
    """The dated changes a stored row states, oldest first: `{kind, effective_date, date_precision, recorded_at,
    changes_hr_baseline}`. `recorded_at` is None when the store has no stamp for that change. A change with no
    effective date, or an `unknown` precision, is not in the list: nothing is inferred."""
    row_stamp = row.get("recorded_at") or row.get("updated_at")
    hr = row.get("changes_hr_baseline") is True
    out: list[dict] = []

    def add(kind: str, day: Optional[str], precision: str, stamp: Any) -> None:
        if day is None or precision == PRECISION_UNKNOWN:
            return
        out.append(
            {
                "kind": kind,
                "effective_date": day,
                "date_precision": precision,
                "recorded_at": str(stamp) if stamp else None,
                "changes_hr_baseline": hr,
            }
        )

    start, end = _day(row.get("start_date")), _day(row.get("end_date"))
    add(KIND_START, start, precision_of(row, start is not None), row_stamp)
    # an end date learned later carries its own stamp; without one it is known only from the row's LAST write
    add(KIND_STOP, end, precision_of(row, end is not None), row.get("end_recorded_at") or row.get("updated_at") or row_stamp)
    for c in row.get("dose_changes") or ():
        if isinstance(c, Mapping):
            day = _day(c.get("effective_date"))
            add(KIND_DOSE_CHANGE, day, precision_of(c, day is not None), c.get("recorded_at") or row.get("updated_at") or row_stamp)
    return sorted(out, key=lambda c: (c["effective_date"], c["kind"]))


def is_dated(row: Mapping[str, Any]) -> bool:
    """True when the row states at least one dated change."""
    return bool(changes(row))


def known_at(change: Mapping[str, Any], as_of: datetime) -> bool:
    """Was this change known to the platform at `as_of`? Only if it was RECORDED at or before it. A change with no
    recorded stamp is not known at any past instant."""
    stamp = parse_iso_utc(change.get("recorded_at"))
    return stamp is not None and stamp <= as_of
