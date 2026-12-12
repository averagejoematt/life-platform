"""tools_tape.py — #6473: log a tape measurement from chat.

The coach's tape-day prompt says "log it with your coach", but the only writer was the S3 CSV drop
(`lambdas/ingestion/measurements_ingestion_lambda.py`). This tool writes the SAME row into the SAME partition
(`USER#<id>#SOURCE#measurements` / `DATE#<d>`) by calling that module's own field list, row parser, derived-field
computation and phase stamp — no second schema. Idempotent per date and site: a call merges its sites into that
date's row (a re-call with the same numbers changes nothing; a corrected number replaces the old one), and every
derived field is recomputed from the merged row. Privacy tier is unchanged: `measurements` is already a public
source (`common/narrative_provenance.py`), and the readers decide what is shown.
"""

from datetime import datetime, timezone

from boto3.dynamodb.conditions import Key
from common.pacific_time import pacific_today, parse_day_key

from mcp.config import USER_ID, table

PK = f"USER#{USER_ID}#SOURCE#measurements"
SOURCE_TAG = "mcp:log_tape_measurement"

LOG_TAPE_MEASUREMENT_DESCRIPTION = (
    "#6473: log a tape-measurement session from chat. Call it when Matthew gives you tape numbers (the tape-day "
    "prompt says 'log it with your coach'). `sites` maps site names to inches, e.g. {'waist_navel_in': 34.5, "
    "'waist_narrowest_in': 32.0}; valid sites are the measurements fields in docs/SCHEMA.md (neck_in, chest_in, "
    "waist_navel_in, waist_narrowest_in, waist_iliac_crest_in, hips_in, bicep_*_left/right_in, forearm_max_*_in, "
    "calf_*_in, thigh_*_in, thigh_upper_*_in, shoulder_width_in). Copy his numbers exactly; never estimate a site "
    "he did not give. date = the day measured, YYYY-MM-DD, default today (Pacific). Safe to repeat: the same date "
    "merges into one row, a re-sent site is replaced. measured_by only if he says who held the tape, else it stays "
    "'unrecorded'. The result lists what was stored and any required waist site still missing."
)

LOG_TAPE_MEASUREMENT_INPUT = {
    "type": "object",
    "properties": {
        "sites": {"type": "object", "description": "Site name -> inches (a number), e.g. {'waist_navel_in': 34.5}."},
        "date": {"type": "string", "description": "Optional: day measured, YYYY-MM-DD. Default: today (Pacific)."},
        "measured_by": {"type": "string", "description": "Optional: who held the tape. Default 'unrecorded'."},
        "notes": {"type": "string", "description": "Optional free-text note for the session."},
    },
    "required": ["sites"],
}


def _stored_dates():
    dates, kwargs = set(), {
        "KeyConditionExpression": Key("pk").eq(PK) & Key("sk").begins_with("DATE#"),
        "ProjectionExpression": "sk",
    }
    while True:
        resp = table.query(**kwargs)
        dates.update(i["sk"].replace("DATE#", "")[:10] for i in resp.get("Items", []))
        if "LastEvaluatedKey" not in resp:
            return dates
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def tool_log_tape_measurement(args):
    from ingestion import measurements_ingestion_lambda as w  # the CSV writer's own schema, parser and derivations

    args = args or {}
    sites = args.get("sites")
    if not isinstance(sites, dict) or not sites:
        return {"error": "sites is required: a map of site name to inches. Nothing was stored."}
    bad = sorted(k for k in sites if k not in w.MEASUREMENT_FIELDS)
    if bad:
        return {"error": f"unknown site(s) {bad}; valid: {list(w.MEASUREMENT_FIELDS)}. Nothing was stored."}
    clean = {}
    for k, v in sites.items():
        if isinstance(v, bool) or not isinstance(v, (int, float, str)):
            return {"error": f"{k} must be a number of inches. Nothing was stored."}
        parsed = w._parse_decimal_field(v)  # Decimal(str(v)): the writer's own number parse
        if parsed is None or not parsed.is_finite() or not (0 < parsed < 100):
            return {"error": f"{k}={v!r} is not a plausible inch value (0-100). Nothing was stored."}
        clean[k] = parsed
    today = pacific_today()
    day = args.get("date") or today
    if not isinstance(day, str) or len(day) != 10 or parse_day_key(day) is None:
        return {"error": f"date must be YYYY-MM-DD (got {day!r}). Nothing was stored."}
    if day > today:
        return {"error": f"date {day} is after today ({today}, Pacific). Nothing was stored."}

    key = {"pk": PK, "sk": f"DATE#{day}"}
    item = dict(table.get_item(Key=key).get("Item") or {})
    created = not item
    item.update(clean)
    sites_now = {f: item[f] for f in w.MEASUREMENT_FIELDS if f in item}
    for stale in (
        "waist_height_ratio",
        "bilateral_symmetry_bicep_in",
        "bilateral_symmetry_thigh_in",
        "limb_avg_in",
        "limb_avg_sites",
        "trunk_sum_in",
    ):
        item.pop(stale, None)  # a derived field is recomputed from the merged row, never carried
    try:
        height_in = int(table.get_item(Key={"pk": f"USER#{USER_ID}", "sk": "PROFILE#v1"}).get("Item", {}).get("height_inches", 69))
    except Exception:
        height_in = 69
    item.update(w._compute_derived(sites_now, height_in))
    dates = _stored_dates() | {day}
    item.update(
        {
            "pk": PK,
            "sk": f"DATE#{day}",
            "date": day,
            "unit": "in",
            "session_number": sorted(dates).index(day) + 1,
            "ingested_at": datetime.now(timezone.utc).isoformat(),
            "phase": w._phase_for(day),
        }
    )
    item.setdefault("source_file", SOURCE_TAG)
    item["measured_by"] = (args.get("measured_by") or "").strip() or item.get("measured_by") or w.MEASURED_BY_UNRECORDED
    if (args.get("notes") or "").strip():
        item["notes"] = args["notes"].strip()
    table.put_item(Item=item)
    return {
        "stored": True,
        "date": day,
        "created": created,
        "session_number": item["session_number"],
        "sites_stored": sorted(clean),
        "sites_on_row": sorted(sites_now),
        "missing_required": [f for f in w.REQUIRED_FIELDS if f not in sites_now],
        "waist_height_ratio": str(item.get("waist_height_ratio", "")),
    }
