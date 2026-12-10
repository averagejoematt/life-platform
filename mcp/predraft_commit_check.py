"""predraft_commit_check.py — would `manage_hevy_routine commit` take the nightly pre-draft UNCHANGED? (#6459)

WHY THIS EXISTS
  On about ten of eleven nights (2026-11-16 .. 11-30) the engine's own pre-draft was refused by its own commit gate or departed
  from the session stage 1 served, so the evening chat rebuilt every routine (`draft_custom`, with a `departure_reason`) and
  nothing said so until a review counted them. #6459 makes the generator hold the gate's constraints by construction
  (`training.live_commitments`); this module is the dead-man that says so the first night it is not true.

WHAT IT RUNS — every refusal `tools_hevy_routine._action_commit` runs before the Hevy write, in its order, in DRY mode (nothing
is written to Hevy, no override is read):
  1. the Hevy field precheck (`_validate_ir_for_hevy` errors)       HEVY_PRECHECK_FAILED
  2. the critic veto, the malformed-routine conformance failure     CRITIC_VETO   (`coach.critics.veto_reason`)
  3. the subtract-only load floors                                  SUBTRACT_ONLY_VIOLATION (`hevy_prescription_gate`)
  4. the week commitments                                           WEEK_COMMITMENT (`week_commitments.commit_refusal`)
  5. the gym station rule                                           STATION_SUPERSET (`superset_stations.commit_refusal`)
  plus the stage-1 departure the chat repairs although commit takes it: a movement stage 1 served that the draft drops with
  no line of the engine's naming why (`plan_conformance.missing` without a `draft_line`)       STAGE1_DEPARTURE
  The red-team binding (#4066) is not re-checked: the pre-draft's own stage 2 just bound this version.
  A strained read's own set reduction is SANCTIONED (#6461 made readiness real): a week refusal it caused — the band short
  after the fatigue model took a band member's set (`fatigue_sanctioned`) — is recorded under `sanctioned`, never a failure.

THE RECORD — `committable_unchanged` true / false with every reason (`reasons`, `codes`); a check that could not run is named in
`degraded` and the verdict is then None (unknown is never a pass). The pre-draft writes it onto its marker (the audit row on the
routine; `inputs_snapshot` is outside the binding's content hash) and into NIGHTLY_PREDRAFT_SUMMARY, and emits
`LifePlatform/HevyRoutine::PredraftNotCommittable{Job=nightly_predraft}` = 1 when false, 0 when true (`emf_line`). The alarm
`predraft-not-committable` reads it (cdk/stacks/mcp_stack.py). Never raises. Both starts emit it — the 19:00 PT run and the
ingest-triggered run (`mcp/predraft_ingest.py`, summary under NIGHTLY_PREDRAFT_INGEST_SUMMARY): on 2026-12-09 the ingest run
drafted the routine commit refused, and the alarm, fed by the scheduled run alone, read 0.
"""

from __future__ import annotations

import json
import time
from typing import Any

METRIC = "PredraftNotCommittable"
ALARM = "predraft-not-committable"
STAGE1_DEPARTURE = "STAGE1_DEPARTURE"
SANCTIONED_FATIGUE = "SANCTIONED_FATIGUE"
"""A refusal the draft's own fatigue reduction caused (`fatigue_sanctioned`) — recorded under `sanctioned`, never a failure."""
MAX_REASON = 400


def _err(msg: str, **kw: Any) -> dict[str, Any]:
    return {"error": msg, "error_code": kw.get("error_code")}


def _precheck(ir: Any) -> tuple[str, str] | None:
    from mcp.tools_hevy_routine import _validate_ir_for_hevy

    errors = _validate_ir_for_hevy(ir)["errors"]
    return ("HEVY_PRECHECK_FAILED", "; ".join(errors)) if errors else None


def _veto(ir: Any) -> tuple[str, str] | None:
    from coach.critics import veto_reason

    why = veto_reason(ir)
    return ("CRITIC_VETO", str(why)) if why else None


def _floors(ir: Any) -> tuple[str, str] | None:
    from mcp.hevy_prescription_gate import SUBTRACT_ONLY_ERROR_CODE, prescription_gate, refusal_message

    msg = refusal_message(prescription_gate(ir))
    return (SUBTRACT_ONLY_ERROR_CODE, str(msg)) if msg else None


def fatigue_sanctioned(ir: Any, blocking: Any, routines: Any = ()) -> bool:
    """The side/rear-delt band row of a week refusal is one a strained read's own set reduction caused (the band is the one
    set-count commitment — the fatigue model never removes a movement): it blocks, and a band member on this draft, or on a routine
    committed in the same program week (`routines`), carries the fatigue model's `live_reduced` mark. Readiness is real since
    #6461: that trim is sanctioned."""
    from training import week_commitments as wc

    if "side_rear_delt_band" not in set(blocking or ()):
        return False
    week = (wc._calendar(ir)["block"], wc._calendar(ir)["week"])
    for r in [ir] + [x for x in routines or () if (wc._calendar(x)["block"], wc._calendar(x)["week"]) == week]:
        exposures = (((getattr(r, "inputs_snapshot", None) or {}).get("session_prescription") or {}).get("exposures")) or []
        for e in exposures:
            member = (wc.band_row([{"key": str(e.get("movement_key")), "sets": 1}]) or {}).get("member_sets") or [0]
            if e.get("live_reduced") and member[0]:
                return True
    return False


def _week(ir: Any) -> tuple[str, str] | None:
    from training import week_commitments

    hit = week_commitments.commit_refusal(ir, lambda msg, **kw: {"error": msg, **kw})
    if not hit:
        return None
    blocking = (hit.get("detail") or {}).get("blocking")
    week = [
        r for r in week_commitments._routines_around(getattr(ir, "target_date", None), None) if str(getattr(r, "status", "")) == "active"
    ]
    if fatigue_sanctioned(ir, blocking, week):
        if set(blocking) == {"side_rear_delt_band"}:
            return (SANCTIONED_FATIGUE, f"{hit['error']} — after the strained read's own set reduction (sanctioned)")
        rest = sorted(set(blocking) - {"side_rear_delt_band"})
        return (str(hit.get("error_code") or week_commitments.ERROR_CODE), f"{', '.join(rest)} (the band row sanctioned): {hit['error']}")
    return (str(hit.get("error_code") or week_commitments.ERROR_CODE), str(hit["error"]))


def _station(ir: Any) -> tuple[str, str] | None:
    from training import superset_stations

    hit = superset_stations.commit_refusal(ir, _err)
    return (str(hit.get("error_code") or superset_stations.ERROR_CODE), str(hit["error"])) if hit else None


def _stage1(ir: Any) -> tuple[str, str] | None:
    """A slot stage 1 served that the draft drops with no named reason (stage 2's conformance record on the routine)."""
    rec = ((getattr(ir, "inputs_snapshot", None) or {}).get("critics") or {}).get("plan_conformance") or {}
    silent = [m.get("movement_key") for m in rec.get("missing") or [] if not m.get("draft_line")]
    return (STAGE1_DEPARTURE, f"stage 1 served {', '.join(map(str, silent))}; the draft drops it with no reason named") if silent else None


CHECKS = (
    ("hevy_precheck", _precheck),
    ("critic_veto", _veto),
    ("prescription_gate", _floors),
    ("week_commitments", _week),
    ("station_rule", _station),
    ("stage_1", _stage1),
)


def check(ir: Any) -> dict[str, Any]:
    """The dry-run verdict on one routine IR (module doc). Never raises."""
    reasons: list[str] = []
    codes: list[str] = []
    degraded: list[str] = []
    sanctioned: list[str] = []
    for name, fn in CHECKS:
        try:
            hit = fn(ir)
        except Exception as e:  # noqa: BLE001 — named; the verdict is then unknown, never a pass
            degraded.append(f"{name}: {type(e).__name__}: {e}"[:200])
            continue
        if hit and hit[0] == SANCTIONED_FATIGUE:
            sanctioned.append(hit[1][:MAX_REASON])
        elif hit:
            codes.append(hit[0])
            reasons.append(f"{hit[0]}: {hit[1]}"[:MAX_REASON])
    verdict = False if reasons else (None if degraded else True)
    return {
        "committable_unchanged": verdict,
        "codes": codes,
        "reasons": reasons,
        "degraded": degraded,
        "sanctioned": sanctioned,
        "routine_id": getattr(ir, "routine_id", None),
        "routine_version": int(getattr(ir, "version", 0) or 0),
        "issue": "#6459",
    }


def emf_line(record: dict[str, Any] | None, dimension: dict[str, str]) -> str | None:
    """The EMF record: 1 when the pre-draft is NOT committable unchanged, 0 when it is; None (no datapoint) when unknown — the
    alarm treats missing data as not breaching, and the pre-draft's own dead-man covers a run that did not happen."""
    verdict = (record or {}).get("committable_unchanged")
    if verdict is None:
        return None
    return json.dumps(
        {
            "_aws": {
                "Timestamp": int(time.time() * 1000),
                "CloudWatchMetrics": [
                    {
                        "Namespace": "LifePlatform/HevyRoutine",
                        "Dimensions": [sorted(dimension)],
                        "Metrics": [{"Name": METRIC, "Unit": "Count"}],
                    }
                ],
            },
            **dimension,
            METRIC: 0 if verdict else 1,
            "Codes": ",".join((record or {}).get("codes") or []),
        }
    )


def stamp(ir: Any, record: dict[str, Any], marker: str) -> None:
    """Write the verdict onto the pre-draft's marker as the routine's next version (the audit row). The red-team binding is a
    hash of what the compiler pushes, never `inputs_snapshot`, so the stage-2 verdict stays bound. Raises (the caller names it)."""
    from training.routine_repo import put_versioned

    snap = dict(getattr(ir, "inputs_snapshot", None) or {})
    snap[marker] = {**(snap.get(marker) or {}), "commit_check": record}
    ir.inputs_snapshot = snap
    ir.parent_version = int(ir.version)
    ir.version = int(ir.version) + 1
    put_versioned(ir)
