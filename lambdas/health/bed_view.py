"""health/bed_view.py — get_daily_metrics(view="bed"): the owner's Eight Sleep night-level read (#6670).

Per wake date, the owner-only fuller-response fields (named from FIELD_TIERS, never a row dump) plus the
score and toss fields for context, each night labelled with the Pod that measured it (the registry's
`device_boundaries`). The MCP tool passes its own `query_source` as `read`, so the seam its tests patch
stays the one that runs. No I/O here.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from common.numeric import decimals_to_float as decimal_to_float
from common.pacific_time import pacific_today
from ingestion.source_registry import device_boundaries, device_epoch_start
from privacy.field_tiers import FIELD_TIERS, TIER_OWNER_ONLY

BED_DEFAULT_DAYS = 14
BED_MAX_DAYS = 120
_BED_CONTEXT_FIELDS = ("sleep_score", "toss_turn_count", "toss_turn_count_omitted_reason")


def _bed_device(day: str) -> str | None:
    """The device that measured `day`, from the registry's dated device boundaries (#6670)."""
    bounds = device_boundaries("eightsleep")
    start = device_epoch_start("eightsleep", day)
    if start is None:
        return bounds[0]["from_device"] if bounds else None
    return next(b["to_device"] for b in bounds if b["date"] == start)


def bed_daily_view(args: dict, read) -> dict[str, Any]:
    """The owner's per-night Eight Sleep read: the owner-only fuller-response fields, each night labelled
    with the device that measured it. Field-selective: the owner-only names come from FIELD_TIERS, never
    a row dump. A field the night does not carry is absent, never zero (ADR-104)."""
    end = args.get("end_date") or pacific_today()
    try:
        end_dt = datetime.strptime(str(end), "%Y-%m-%d")
        start = args.get("start_date") or (end_dt - timedelta(days=BED_DEFAULT_DAYS - 1)).strftime("%Y-%m-%d")
        start_dt = datetime.strptime(str(start), "%Y-%m-%d")
    except ValueError:
        return {"error": f"Could not parse start_date/end_date ({args.get('start_date')!r}, {end!r}) — expected YYYY-MM-DD."}
    if start_dt > end_dt or (end_dt - start_dt).days >= BED_MAX_DAYS:
        return {"error": f"start_date must be on or before end_date and the window at most {BED_MAX_DAYS} days."}
    owner_fields = sorted(f for f, t in FIELD_TIERS.get("eightsleep", {}).items() if t == TIER_OWNER_ONLY)
    nights = []
    for row in sorted(read("eightsleep", str(start), str(end)), key=lambda r: str(r.get("date") or r.get("sk") or "")):
        day = str(row.get("date") or str(row.get("sk", "")).replace("DATE#", ""))[:10]
        night = {"date": day, "device": _bed_device(day)}
        for f in (*_BED_CONTEXT_FIELDS, *owner_fields):
            if row.get(f) is not None:
                night[f] = row[f]
        nights.append(night)
    return decimal_to_float(
        {
            "start_date": str(start),
            "end_date": str(end),
            "nights": nights,
            "nights_with_fuller_fields": sum(1 for n in nights if any(f in n for f in owner_fields)),
            "device_boundaries": list(device_boundaries("eightsleep")),
            "note": (
                "Dates are wake dates. Each night names the bed that measured it; compare levels across a device "
                "boundary with care. A missing field is absent, not zero. Temperatures are the main session's hourly "
                "bed/room readings (C); rmssd_median is the median 5-minute RMSSD (ms)."
            ),
            "privacy": "Owner channel: these Eight Sleep fields are owner-only — never public and never quoted into an AI narrative.",
        }
    )
