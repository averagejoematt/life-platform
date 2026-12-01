#!/usr/bin/env python3
"""scripts/recompute_character_private_mixed.py — the MIXED-METHOD HISTORY of the private character recompute (#6329).

THE SITUATION. After the 2026-11-27 rollback the nightly compute kept writing each new day with the amended engine
(1.10.0, from the release, #6328), chained from the stored OLD-method rows before it. So the stored history is two runs:
old-method rows (engine 1.8.0) from the genesis, then a contiguous TAIL of rows the final engine already wrote. The
pre-amendment tree cannot read a tail row (a not-instrumented Relationships or a held pillar-day carries no raw score;
``compute_ema_level_score`` multiplies it), and a tail row is not a measurement of the old method anyway.

THE RULE. The boundary is the first stored sheet whose ``engine_version`` is the final tree's ``ENGINE_VERSION``. Every
row on or after it must be a final-method row and none before it may be (a non-contiguous history refuses, naming the
dates: it is not a shape this rule was designed for). Then every ladder step is replayed in TWO parts, each in its own
child process:

  part A  the step's own method (tree, patches, switches) over the old-method rows, genesis .. boundary - 1 — exactly as
          before; the old tree never sees a tail row
  part B  the FINAL method (``PLAN_SPEC`` on the final tree: the method those rows were written with) over the tail,
          boundary .. end, its chain (previous day, the 21-day histories, levels, XP, streaks, the shield) continuing
          from part A's replayed records (``chain_seed``) — what the nightly did on the boundary day, reading the stored
          old-method row before it

A step whose spec IS the final method (the plan step) runs in one part. So a tail row's method never changes along the
ladder; its values move only through the chain, and each move is attributed to the step whose change reached it (the
same reading as ``stress_days.changed_only_through_the_chain``). The last step is the plan: one consistent history
under the final method from the genesis to the latest stored day, which the next nightly continues from.

FIDELITY AND RESIDUAL OF THE TAIL. Two measurements, both in the plan file's ``method_history``:

  replay_residual (the ladder's first step, as for every row)  stored tail row vs part B of the fidelity step, whose
          chain is the OLD method's replay — so it also carries any old-row replay residual forward through the chain
  tail_replay_residual  stored tail row vs the final method's replay of the tail chained from the STORED rows before the
          boundary (what the nightly read) — the replay machinery's own fidelity on final-method rows, isolated from
          the old rows. Reported per date (attribute names and leaf counts, never values); not a method change. A
          verbatim pillar's ``drivers.no_data`` ORDER is expected here: the stored list followed the engine's map
          order, the replay reads the map in canonical order (#6329 stage 1) — same members, another order

After an apply every row is a final-method row: the boundary is the first date and every step runs as the plan step
(no attribution, 0 planned writes on ``--verify``).
"""

from __future__ import annotations

import json
import os
import re
import sys
from typing import Callable, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from recompute_character_private import (  # noqa: E402
    _IGNORE_STEP,
    PLAN_SPEC,
    PlanGuardError,
    _norm_step,
    canonical,
    changed_paths,
    shift,
    step_records,
)

_VERSION_RE = re.compile(r'^ENGINE_VERSION\s*=\s*"([^"]+)"', re.M)
TAIL_RULE = (
    "rows on or after the boundary were written by the final engine: every ladder step replays them under the final "
    "method, chained from that step's own replay of the rows before the boundary; they change only through the chain"
)


def final_engine_version(tree: str) -> str:
    """The final tree's ``ENGINE_VERSION``, read from its source (no import: the parent never loads an engine tree)."""
    with open(os.path.join(tree, "lambdas", "health", "character_engine.py"), encoding="utf-8") as fh:
        m = _VERSION_RE.search(fh.read())
    if not m:
        raise PlanGuardError("the final tree carries no ENGINE_VERSION")
    return m.group(1)


def method_boundary(sheets: dict, final_version: str) -> Optional[str]:
    """The first date whose stored sheet the final engine wrote, or None. Refuses a non-contiguous history."""
    dates = sorted(sheets)
    final = [d for d in dates if (sheets[d] or {}).get("engine_version") == final_version]
    if not final:
        return None
    stray = [d for d in dates if d >= final[0] and (sheets[d] or {}).get("engine_version") != final_version]
    if stray:
        raise PlanGuardError(
            f"the stored history is not old-method rows then a contiguous final-method tail: rows after {final[0]} carry another "
            f"engine version ({stray[:5]}) — re-plan the mixed-history rule before any dry run"
        )
    return final[0]


def is_final(spec: dict) -> bool:
    return canonical({k: v for k, v in spec.items() if k != "emit"}) == canonical(PLAN_SPEC)


def _write(path: str, obj: dict) -> str:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, sort_keys=True)  # every map in canonical order (#6329)
    return path


def run_two_part(run: Callable, spec: dict, inputs: dict, workdir: str, name: str, boundary: Optional[str]) -> dict:
    """One ladder step over a mixed history: part A under ``spec`` before ``boundary``, part B under the final method
    from it, chained from part A. ``run(spec, inputs_path, name)`` runs one child. A step that IS the final method, or a
    history without a tail, runs in one part."""
    start = inputs["start"]
    if boundary is None or is_final(spec):
        return run(spec, _write(os.path.join(workdir, f"inputs_{name}.json"), inputs), name)
    if spec.get("emit") == "items":
        raise PlanGuardError("the plan step must be the final method (a two-part step never emits the planned items)")
    if boundary <= start:  # every row is a final-method row (after an apply): the whole window is the tail
        return run(dict(PLAN_SPEC), _write(os.path.join(workdir, f"inputs_{name}.json"), inputs), name)
    head = run(spec, _write(os.path.join(workdir, f"inputs_{name}_a.json"), dict(inputs, end=shift(boundary, -1))), f"{name}_a")
    tail_in = dict(inputs, start=boundary, chain_start=start, chain_seed=head["records"])
    tail = run(dict(PLAN_SPEC), _write(os.path.join(workdir, f"inputs_{name}_b.json"), tail_in), f"{name}_b")
    out = dict(head)
    out["records"] = {**head["records"], **tail["records"]}
    out["notes"] = (head.get("notes") or []) + (tail.get("notes") or [])
    out["effects_applied"] = {**(head.get("effects_applied") or {}), **(tail.get("effects_applied") or {})}
    out["tail"] = {"boundary": boundary, "meta": tail.get("meta")}
    return out


def tail_fidelity(run: Callable, inputs: dict, workdir: str, boundary: Optional[str], stored_engine: dict) -> dict:
    """The final method's replay of the tail chained from the STORED rows before the boundary, against the stored tail:
    {date: {"attributes": [...], "leaves": n}} for every tail date that does not reproduce (attribute names only)."""
    if boundary is None or boundary <= inputs["start"]:
        return {}
    seed = {d: r for d, r in inputs["sheets"].items() if inputs["start"] <= d < boundary}
    tail_in = dict(inputs, start=boundary, chain_start=inputs["start"], chain_seed=seed)
    res = run(dict(PLAN_SPEC), _write(os.path.join(workdir, "inputs_tail_fidelity.json"), tail_in), "tail_fidelity")
    out = {}
    for d, rec in sorted(step_records(res).items()):
        paths = changed_paths(_norm_step(stored_engine.get(d)), _norm_step(rec), ignore=_IGNORE_STEP)
        if paths:
            out[d] = {"attributes": sorted({p[0] for p in paths}), "leaves": len(paths)}
    return out


def method_history(sheets: dict, final_version: str, boundary: Optional[str], tail_residual: dict) -> dict:
    """The plan file's ``method_history`` section (outside the plan id)."""
    tail = sorted(d for d in sheets if boundary is not None and d >= boundary)
    return {
        "final_engine_version": final_version,
        "boundary": boundary,
        "old_method_rows": len(sheets) - len(tail),
        "final_method_rows": len(tail),
        "final_method_dates": tail,
        "rule": TAIL_RULE,
        "tail_replay_residual": tail_residual,
        "tail_replay_residual_dates": len(tail_residual),
    }


def summary_lines(mh: Optional[dict]) -> list:
    """The SUMMARY.md section for the mixed-method history."""
    if not mh:
        return []
    if mh.get("boundary") is None:
        return ["## Method history", "", "Every stored row is an old-method row: no final-method tail.", ""]
    res = mh.get("tail_replay_residual") or {}
    return [
        "## Method history (#6329)",
        "",
        f"- {mh['old_method_rows']} old-method rows, then {mh['final_method_rows']} rows the final engine "
        f"({mh['final_engine_version']}) already wrote, from {mh['boundary']}.",
        f"- Rule: {mh['rule']}.",
        f"- The final method's own replay of those rows, from the stored chain: {len(res)} of {mh['final_method_rows']} "
        "do not reproduce" + (f" ({', '.join(f'{d}: {len(v['attributes'])} attributes' for d, v in res.items())})." if res else "."),
        "",
    ]
