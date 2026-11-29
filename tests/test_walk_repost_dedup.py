"""A manual Strava re-post of a recorded walk, its clock shifted whole hours, is the same walk — counted once.

Live record 2026-11-28: the watch walk `21159240991` (17:29:02Z, 221.9 min moving) and a manual, device-less `Walk`
`21165830912` starting 02:29:02Z on 11-29 — exactly +9 h 00 m 00 s — with no recording behind it. The two intervals never
overlap, so the #4068 time de-dup kept both and the week read 3.9 h of walking that never happened (the same pair shape
on 2026-10-06, 11-13 and 11-14). Fixtures below are the wire rows' shape (`USER#matthew#SOURCE#strava` day items), durations
and timestamps only."""

from __future__ import annotations

from training import recent_aerobic, walking_volume


def _recorded(start: str = "2026-11-28T17:29:02Z", moving: int = 13314, elapsed: int = 17046) -> dict:
    return {
        "strava_id": "21159240991",
        "name": "Morning Walk",
        "type": "Walk",
        "sport_type": "Walk",
        "manual": False,
        "device_name": "Apple Watch Ultra 4",
        "start_date": start,
        "start_date_local": "2026-11-28T09:29:02Z",
        "moving_time_seconds": str(moving),
        "elapsed_time_seconds": str(elapsed),
        "distance_meters": "18257.9",
        "distance_miles": "11.34",
    }


def _repost(start: str = "2026-11-29T02:29:02Z", moving: int = 13961) -> dict:
    return {
        "strava_id": "21165830912",
        "name": "Walk",
        "type": "Walk",
        "sport_type": "Walk",
        "manual": True,
        "device_name": None,
        "start_date": start,
        "start_date_local": "2026-11-28T18:29:02Z",
        "moving_time_seconds": str(moving),
        "elapsed_time_seconds": str(moving),
        "distance_meters": "34158.1",
        "distance_miles": "21.22",
        "summary_polyline": "",
    }


def _day(*activities: dict) -> list[dict]:
    return [{"pk": "USER#matthew#SOURCE#strava", "sk": "DATE#2026-11-28", "date": "2026-11-28", "activities": list(activities)}]


def _walk_hours(items: list[dict]) -> float:
    layer = walking_volume.build(window_start="2026-11-22", window_end="2026-11-28", strava_items=items, hevy_workouts=[])
    return float(layer["total_hr"])


def test_the_weekly_layer_counts_a_shifted_manual_repost_once():
    assert _walk_hours(_day(_recorded(), _repost())) == _walk_hours(_day(_recorded())) == round(13314 / 3600, 2)


def test_the_repost_is_named_in_the_dedup_record_with_its_shift():
    layer = walking_volume.build(
        window_start="2026-11-22", window_end="2026-11-28", strava_items=_day(_recorded(), _repost()), hevy_workouts=[]
    )
    removed = layer["dedup"]["removed"]
    assert len(removed) == 1 and removed[0]["hours_removed"] == round(13961 / 3600, 2)
    assert "+9 h" in removed[0]["why"] and "manual Strava copy" in removed[0]["why"]


def test_the_plan_block_carries_one_walk_row_and_the_48h_total_of_one_walk():
    block = recent_aerobic.build(target_date="2026-11-29", today="2026-11-29", strava_items=_day(_recorded(), _repost()), hevy_workouts=[])
    walks = [r for r in block["rows"] if r["date"] == "2026-11-28" and r["modality"] == "walk"]
    assert len(walks) == 1 and walks[0]["start_utc"].startswith("2026-11-28T17:29:02")
    assert block["totals"]["weight_bearing_hr_48h"] == round(13314 / 3600, 2)


def test_controls_a_manual_walk_that_mirrors_nothing_still_counts():
    # a hand-entered walk (:00 seconds, its own time) — no recording at a whole-hour offset: it is his record and counts
    alone = _repost(start="2026-11-29T02:30:00Z", moving=1800)
    assert _walk_hours(_day(_recorded(), alone)) == round((13314 + 1800) / 3600, 2)
    # a manual walk at a NON-whole-hour offset from the recording is not a re-post either
    off = _repost(start="2026-11-29T02:59:02Z", moving=1800)
    assert _walk_hours(_day(_recorded(), off)) == round((13314 + 1800) / 3600, 2)
    # a second RECORDED walk exactly 9 h later (device, not manual) is a real second walk
    second = _recorded(start="2026-11-29T02:29:02Z", moving=1800, elapsed=1800)
    assert _walk_hours(_day(_recorded(), second)) == round((13314 + 1800) / 3600, 2)
