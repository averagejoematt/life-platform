"""live_commitments.py — the week commitments the weekly plan must not undo (owner ruling 2026-11-29, "keep the rear-delt slot").

Kept apart from `live_volume` (its 1000-line ceiling). `live_volume._surplus` reads `allows` before it trims or removes a slot.
"""

from __future__ import annotations

from typing import Any


def allows(r: dict[str, Any], rows: list[dict[str, Any]], sets_off: int) -> bool:
    """Owner ruling 2026-11-29 ("keep the rear-delt slot"): the surplus step never takes a side/rear-delt set the charter's week
    commitment needs (`volume_priorities.sets_per_wk.side_rear_delts`, the band `week_commitments.side_rear_delt_band` blocks
    commit on). Removing the upper-volume face pull for MAV left the week under 14 and the commit gate refused the engine's
    own draft every upper-volume day. Shoulders may then sit a set over MAV, and the week says so. Fail-open on an unread band."""
    from training import volume_floors

    members = set(volume_floors.FLOOR_MOVEMENTS.get("side_rear_delts") or ())
    if str(r.get("key")) not in members:
        return True
    try:
        from training.training_charter import charter_value

        low = int((charter_value("volume_priorities.sets_per_wk.side_rear_delts") or [0])[0])
    except Exception:  # noqa: BLE001
        return True
    week = sum(int(x["sets"]) for x in rows if str(x.get("key")) in members)
    return week - int(sets_off) >= low
