"""common/garmin_quality.py — the ONE rule for Garmin values that are not measurements (#6682).

The retired Garmin direct-API writer (`garmin_lambda.py` v1.4–1.5 and `backfill_garmin.py`, deleted in
ef3659cbb / 1aec51eea) stored three fields from Garmin Connect's training-readiness and training-status
endpoints exactly as the vendor sent them. A read-only stress test (#6679, docs/audits/
BACKFILL_STRESS_TEST_2026-12-15.md) found that they read as measurements when they are not. The
investigation (audit doc lands with PR #6680), each conclusion marked evidence or inference:

``hrv_weekly_average`` = 511 — a "no value" sentinel. EVIDENCE.
    The writer took ``hrvWeeklyAverage`` from ``/metrics-service/metrics/trainingreadiness/{date}``
    (garth types it ``int``). Garmin's FIT profile (garmin-fit-sdk 21.223, ``hrv_status_summary``
    field 0 ``weekly_average``) defines that quantity as ``uint16``, scale 128, units ms. The FIT
    invalid value for ``uint16`` is 0xFFFF, and 0xFFFF / 128 = 511.99, which is 511 as an integer.
    On the partition, all 96 rows holding 511 lack ``hrv_status`` (Garmin had no HRV reading), and
    44 of the 47 rows holding any other value carry one. No RMSSD weekly mean is 511 ms. The exact
    server-side path from the FIT invalid to the JSON integer is not observable (inference), but the
    classification does not depend on it: any value outside ``HRV_WEEKLY_PLAUSIBLE_MS`` is withheld.

``recovery_time_hours`` holds MINUTES. EVIDENCE.
    The writer stored ``int(recoveryTime)`` under an ``_hours`` name with no conversion. garth's
    recorded payloads of the same endpoint (garth 0.7.11 ``tests/data/cassettes/
    test_training_readiness_data_get.yaml``) count down one unit per wall-clock minute: 2790 -> 2777
    across 13.6 minutes, and 2777 -> 2004 across 773.2 minutes, with no exercise in between. In hours,
    28 of 143 stored rows exceed the 96 h device maximum; in minutes every stored row is under 96 h.
    Readers therefore get ``recovery_time_hours`` = stored / 60 and the stored figure as
    ``recovery_time_minutes``. Residual inference: the unit was the same for this account in 2025-26
    as in garth's recording (it is an endpoint contract, not a device setting).

``garmin_chronic_load`` is not a tracked chronic load; ``garmin_acwr`` is derived from it.
    EVIDENCE that it is not a measurement: one value on 145 of 146 rows across seven months while
    ``garmin_acute_load`` on those same rows is non-zero on 34 of them and varies widely. A 28-day chronic load is
    a smoothed sum of the acute load and cannot stay flat while the acute load moves that far. That
    the constant is a vendor placeholder or initial value is INFERENCE. The single row that differs is
    a one-day departure a 28-day load cannot produce either (inference), so the whole field is
    withheld. ``garmin_acwr`` is the vendor's acute / chronic against that same chronic value, so it
    is withheld with it.

``garmin_acute_load`` = 0 is a real zero. EVIDENCE.
    All 111 zero rows have no Garmin-recorded activity in the trailing seven days; every row with
    activity load in that window is non-zero. It is left alone. It counts only Garmin-recorded
    training, which is what the field always meant.

Garmin ingestion is retired (ADR-074 amendment, #4640), so these rules apply to a closed historical
set (2025-11-26..2026-06-15 for these fields). ``deploy/repair_garmin_sentinels_6682.py`` applies the
same rule to the stored rows; until it runs, and after it, every generic reader gets the clean view
through :func:`garmin_read_seam`, which ``common.strava_read_seam.strava_read_seam`` calls for the
``garmin`` source — that seam is the one reader chokepoint the fleet already passes every DynamoDB
read through (and the AST guard in tests/test_shared_modules.py enforces).

Pure — no boto3, no I/O, no clock reads. Idempotent: a row already cleaned (by this seam or by the
repair) comes back unchanged.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, Optional

GARMIN_SOURCE = "garmin"

#: The vendor's "no weekly HRV" value: floor(0xFFFF / 128), the FIT uint16 invalid at scale 128.
HRV_WEEKLY_SENTINEL = 511
#: Inclusive bounds (ms) for a nightly-RMSSD weekly mean a reader may treat as a measurement.
HRV_WEEKLY_PLAUSIBLE_MS = (1.0, 300.0)
#: Garmin's device maximum recovery time, hours. A converted value above it is withheld.
RECOVERY_DEVICE_MAX_HOURS = 96

#: Fields the seam withholds on every garmin row (see the module docstring).
UNTRACKED_LOAD_FIELDS = ("garmin_chronic_load", "garmin_acwr")

#: Written by the seam (and the repair) beside a withheld or converted value.
HRV_OMITTED_REASON_FIELD = "hrv_weekly_average_omitted_reason"
HRV_VENDOR_RAW_FIELD = "hrv_weekly_average_vendor_raw"
RECOVERY_MINUTES_FIELD = "recovery_time_minutes"
LOAD_DEFAULT_FIELD = "garmin_chronic_load_default"
LOAD_OMITTED_REASON_FIELD = "garmin_load_omitted_reason"

HRV_SENTINEL_REASON = "vendor no-value code 511 (FIT uint16 invalid at scale 128), not a measurement; #6682"
HRV_RANGE_REASON = "outside the plausible weekly RMSSD range, not a measurement; #6682"
LOAD_REASON = (
    "garmin_chronic_load is constant across the partition while the acute load varies: "
    "not a tracked load; garmin_acwr derives from it; #6682"
)


def as_number(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None  # NaN -> None


def hrv_weekly_is_measurement(value: Any) -> bool:
    """True when a stored ``hrv_weekly_average`` may be read as a weekly RMSSD mean in ms."""
    f = as_number(value)
    if f is None or int(f) == HRV_WEEKLY_SENTINEL:
        return False
    lo, hi = HRV_WEEKLY_PLAUSIBLE_MS
    return lo <= f <= hi


def hrv_omitted_reason(value: Any) -> str:
    f = as_number(value)
    return HRV_SENTINEL_REASON if f is not None and int(f) == HRV_WEEKLY_SENTINEL else HRV_RANGE_REASON


def minutes_to_hours(minutes: Any) -> Any:
    """Stored minutes -> hours, 2 dp, in the caller's number type (Decimal stays Decimal)."""
    if isinstance(minutes, Decimal):
        return (minutes / Decimal(60)).quantize(Decimal("0.01"))
    f = as_number(minutes)
    return None if f is None else round(f / 60.0, 2)


def clean_garmin_row(row: Any) -> Any:
    """The reader's view of one garmin day row. Returns ``row`` itself when nothing changes.

    * ``hrv_weekly_average`` outside the plausible range (511 included) is removed; the reason is set.
    * ``recovery_time_hours`` holding minutes is restated in hours; the minutes are kept beside it.
      A row that already has ``recovery_time_minutes`` was converted before and is left alone.
    * ``garmin_chronic_load`` and ``garmin_acwr`` are removed; the reason is set.
    """
    if not isinstance(row, dict):
        return row
    out: Optional[Dict[str, Any]] = None

    def _copy() -> Dict[str, Any]:
        nonlocal out
        if out is None:
            out = dict(row)
        return out

    if "hrv_weekly_average" in row and not hrv_weekly_is_measurement(row["hrv_weekly_average"]):
        o = _copy()
        o.setdefault(HRV_OMITTED_REASON_FIELD, hrv_omitted_reason(row["hrv_weekly_average"]))
        del o["hrv_weekly_average"]

    if "recovery_time_hours" in row and RECOVERY_MINUTES_FIELD not in row:
        hours = minutes_to_hours(row["recovery_time_hours"])
        o = _copy()
        o[RECOVERY_MINUTES_FIELD] = row["recovery_time_hours"]
        if hours is None or float(hours) > RECOVERY_DEVICE_MAX_HOURS:
            del o["recovery_time_hours"]
        else:
            o["recovery_time_hours"] = hours

    present = [f for f in UNTRACKED_LOAD_FIELDS if f in row]
    if present:
        o = _copy()
        o.setdefault(LOAD_OMITTED_REASON_FIELD, LOAD_REASON)
        for f in present:
            del o[f]

    return row if out is None else out


def garmin_read_seam(rows: Any) -> Any:
    """Apply :func:`clean_garmin_row` to the shapes the fleet's readers return.

    ``rows`` may be a list of day rows, a {date: row} dict of them, a single row, or None.
    """
    if not rows:
        return rows
    if isinstance(rows, list):
        return [clean_garmin_row(r) for r in rows]
    if isinstance(rows, dict) and "sk" not in rows and "date" not in rows and all(isinstance(v, dict) for v in rows.values()):
        return {k: clean_garmin_row(v) for k, v in rows.items()}
    return clean_garmin_row(rows)
