"""superset_stations.py — the gym station rule (#6392) at every routine WRITER, not only the engine builder (#6457).

THE INCIDENT (2026-11-30, mid-workout). The routine he trained from was authored by the coaching chat through
`manage_hevy_routine draft_custom`. It put Bicep Curl (Machine) and Triceps Pushdown (cable stack) in one superset — the
first member's rest zero — and the commit pushed it to Hevy. `gym_stations.clash` returns the unpaired line for exactly
that pair, but the rule ran in one place: the engine builder (`full_body_session._prescription` →
`session_shape.unpair_station_clashes`). `draft_custom` took the author's `superset_id` verbatim and the commit gates
(the subtract-only gate, the week-commitment gate, the red-team binding) never asked about stations.

So the rule now holds at both ends of every writer, with NO second copy of it — every judgement is `gym_stations.clash`
(through `session_shape.unpair_station_clashes`, the engine's own pass):

  * `unpair_blocks` — the draft side, on routine-IR `ExerciseBlock`s (`mcp/draft_custom_session.finish_custom_draft`):
    a superset whose members need two fixed stations is unpaired; each member gets its own rest back the way the engine
    restores it (its own authored rest when it had one, else its exposure type's rest — `program_structure.EXPOSURES`,
    read off the block's engine tag); a superset left with one member (`session_shape.unpair_orphans`) is cleared too.
  * `commit_refusal` — the commit side (`tools_hevy_routine._action_commit`): a routine that STILL carries a two-station
    superset — on its exercises or on any branch's — refuses by name (`STATION_SUPERSET`), whatever wrote it. Like the
    critic veto and the subtract-only gate it has no override: the red-team owner override (#4066) is scoped to the
    binding. The fix it names is a re-draft, and a re-draft through `draft_custom` now unpairs.

A `tmpl:<id>` block (a title the chat resolved to a Hevy template) joins the library by its template id; a movement the
library cannot name is its own unknown fixed station (`gym_stations`' fail-safe: the worst case is an unpaired superset).
"""

from __future__ import annotations

from typing import Any

from training import gym_stations, session_shape

ERROR_CODE = "STATION_SUPERSET"
RULE = f"a superset holds at most one fixed gym station — {gym_stations.RULING}"


def _library(lib: dict[str, Any] | None) -> dict[str, Any] | None:
    if lib is not None:
        return lib
    from training import selection_engine as se

    return se.load_library_failsoft()


def _station_key(key: str, lib: dict[str, Any] | None) -> str:
    """The key `gym_stations.clash` reads: a `tmpl:<id>` block becomes the library id with that template id (else itself)."""
    if not key.startswith("tmpl:"):
        return key
    tid = key[len("tmpl:") :].upper()
    hit = next((lid for lid, e in ((lib or {}).get("movements") or {}).items() if str(e.get("template_id") or "").upper() == tid), None)
    return hit or key


def _proxy(block: Any, lib: dict[str, Any] | None) -> dict[str, Any]:
    """The exposure shape `session_shape`'s passes read, for one block. The engine tag (`kind:pattern:intensity`, which
    `draft_custom_session.inherit_tags` stamps on a slot movement) names the exposure type; `custom` reads as an accessory."""
    tag = str(getattr(block, "rationale_tag", "") or "").split(":")
    kind, intensity = (tag[0], tag[-1]) if len(tag) == 3 else (None, None)
    out = {
        "movement_key": _station_key(str(getattr(block, "movement_key", "") or ""), lib),
        "superset_id": getattr(block, "superset_id", None),
        "rest_seconds": getattr(block, "rest_seconds", None),
        "kind": kind,
        "intensity": intensity,
    }
    if int(getattr(block, "rest_seconds", None) or 0) > 0:
        out["rest_unpaired_seconds"] = int(block.rest_seconds)  # the member's own rest, as the engine keeps it on a pair
    return out


def _title(block: Any, catalog: dict[str, Any] | None) -> str:
    key = str(getattr(block, "movement_key", "") or "")
    return str(((catalog or {}).get(key) or {}).get("title") or (block.rationale_tag if key.startswith("tmpl:") else key))


def say(titles: list[str]) -> str:
    """The one plain line the chat says for an unpaired superset."""
    return f"{' and '.join(titles)} run separately — different stations."


def unpair_blocks(blocks: list[Any], catalog: dict[str, Any] | None = None, lib: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """IN PLACE over routine-IR blocks: every two-station superset is unpaired, and any superset left with one member is
    cleared (each member's own rest back). Returns one row per superset it changed: the ids, the movements, the engine's
    line (`gym_stations.clash`'s, or the orphan line), the plain sentence and the rests now on the blocks."""
    lib = _library(lib)
    proxies = [_proxy(b, lib) for b in blocks]
    before = [p.get("superset_id") for p in proxies]
    session_shape.unpair_station_clashes(proxies, lib, catalog)
    lone = set(session_shape.unpair_orphans(proxies))
    rows: dict[Any, dict[str, Any]] = {}
    for b, p, sid in zip(blocks, proxies, before):
        if sid is None or p.get("superset_id") is not None:
            continue
        b.superset_id, b.rest_seconds = None, int(p["rest_seconds"])
        line = p.get("station_unpaired") or (
            f"unpaired: superset {sid} had one member — it runs alone with its own rest" if sid in lone else "unpaired"
        )
        row = rows.setdefault(sid, {"superset_id": sid, "movements": [], "titles": [], "rest_seconds": {}, "line": line})
        row["movements"].append(str(b.movement_key))
        row["titles"].append(_title(b, catalog))
        row["rest_seconds"][str(b.movement_key)] = b.rest_seconds
    for row in rows.values():
        row["say"] = say(row.pop("titles")) if len(row["movements"]) > 1 else None
    return list(rows.values())


def _exercise_lists(ir: Any) -> list[tuple[str, list[Any]]]:
    """Every exercise list the compiler may push: the routine's own, and each branch's (`RoutineBranch.exercises`)."""
    out = [("exercises", list(getattr(ir, "exercises", None) or []))]
    out += [(f"branch {getattr(br, 'label', '?')}", list(br.exercises)) for br in getattr(ir, "branches", None) or [] if br.exercises]
    return out


def clashes(ir: Any, lib: dict[str, Any] | None = None, catalog: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Every superset on `ir` whose members need two fixed stations — judged by `gym_stations.clash` and never changed."""
    found: list[dict[str, Any]] = []
    for where, blocks in _exercise_lists(ir):
        groups: dict[Any, list[Any]] = {}
        for b in blocks:
            if getattr(b, "superset_id", None) is not None:
                groups.setdefault(b.superset_id, []).append(b)
        if not groups:
            continue
        lib = _library(lib)
        for sid, members in groups.items():
            keys = [_station_key(str(m.movement_key), lib) for m in members]
            pairs = ((a, b) for i, a in enumerate(keys) for b in keys[i + 1 :])
            line = next((ln for a, b in pairs if (ln := gym_stations.clash(a, b, lib, catalog))), None)
            if line:
                found.append({"where": where, "superset_id": sid, "movements": [str(m.movement_key) for m in members], "line": line})
    return found


def audit(ir: Any) -> dict[str, Any]:
    """dry_run's report of what commit refuses on (fail-soft: a check that cannot run says so, by name)."""
    try:
        found = clashes(ir)
    except Exception as e:  # noqa: BLE001 — a preview never errors; commit itself fails closed
        return {"ok": None, "rule": RULE, "error": f"{type(e).__name__}: {e}"[:200]}
    return {"ok": not found, "rule": RULE, "two_station_supersets": found}


def commit_refusal(ir: Any, err: Any) -> dict[str, Any] | None:
    """`manage_hevy_routine commit`: the refusal when `ir` still carries a two-station superset, else None. `err` is the
    caller's error-envelope builder (message, error_code=..., suggestions=..., detail=...). Fails CLOSED and named: a
    check that cannot run on a routine with a superset refuses (a routine with no superset never reaches a read)."""
    try:
        found = clashes(ir)
    except Exception as e:  # noqa: BLE001
        return err(
            f"Refusing to commit — the gym station check (#6392) could not run: {type(e).__name__}: {e}"[:400], error_code=ERROR_CODE
        )
    if not found:
        return None
    return err(
        f"Refusing to commit — a superset needs two fixed gym stations ({gym_stations.RULING}): " + " | ".join(f["line"] for f in found),
        error_code=ERROR_CODE,
        suggestions=[
            f"Re-draft routine_id={getattr(ir, 'routine_id', '?')}: manage_hevy_routine draft_custom unpairs a two-station superset "
            "itself (each member keeps its own rest), and the engine's draft never pairs one.",
            "Or pair the two on one station (two moves on the same cable stack; dumbbells with a bench) — never two fixed stations.",
        ],
        detail={"two_station_supersets": found, "rule": RULE},
    )
