"""station_first.py — "same station first, then trim" (owner ruling 2026-11-29 on #6392), the selection half.

A charter superset pair (`split.supersets.pairs`) whose two served movements need two fixed gym stations cannot run as a
superset in his gym (`gym_stations`). The owner's order: FIRST prefer, for one of the pair's slots, a candidate that keeps the
pair on ONE fixed station with its partner's served movement; THEN, if no such candidate exists, the draft unpairs the pair
(`session_shape.unpair_station_clashes`) and the 75-minute fit trims in its normal order (owner ruling A4).

This module is only a TIE-BREAK over the selection engine's picks (`selection_engine.select_week`, after the lengthened pass),
the same shape as that pass: a slot's alternative must be in its eligible, servable, ranked pool (`full`), at the pick's
quality tier and N=1 score, no newer to him than the pick (never a movement with no logged exposure for one he has
logged), not served by another slot this week, and on the same primary
muscle (so the week's counts never move). It never touches a charter-pinned slot, an owner-approved pick or a live HOLD (the
rotation cadence); when no candidate keeps the pair on one station, today's pick stands. A changed pick carries
`station_first` (the movement it replaced and why), which the selection's rationale line prints (`selection_live.line_suffix`).
"""

from __future__ import annotations

from typing import Any

from training import gym_stations

RULING = gym_stations.RULING


def _key(p: dict[str, Any] | None) -> str | None:
    return ((p or {}).get("pick") or {}).get("catalog_key")


def _movable(p: dict[str, Any] | None) -> bool:
    from training import selection_live as live

    return bool(p and p.get("pick") and not p.get("pinned") and not p.get("owner_pin") and not live.held(p))


def _adds_novelty(p: dict[str, Any], c: dict[str, Any], env: dict[str, Any]) -> bool:
    """Live only: the swap would serve something he has not performed lately (`policy["recent_tids"]`, the novelty budget's
    record) that is also a change for the slot (`selection_live.changes_served`); with the record unread nothing can be shown
    familiar, so every swap counts as novelty. The preference never spends the week's novelty and never brings a load to find."""
    from training import selection_live as live

    policy, cat = env.get("policy"), env.get("catalog") or {}
    if not policy:
        return False
    recent = policy.get("recent_tids")
    if recent is None:  # the record was not read: familiarity cannot be shown, so the pick stands
        return True
    # only a movement he has performed lately (no load to find, nothing new to say), unless it is what the slot served last phase
    tid = str((cat.get(str(c.get("catalog_key"))) or {}).get("hevy_template_id_hint") or "").upper()
    swapped = {**p, "pick": {**c, "rotation": (p.get("pick") or {}).get("rotation")}}  # the slot's own previous variant
    return tid not in recent and live.changes_served(swapped, policy, cat)


def _alternative(p: dict[str, Any], partner: str, full: list[dict[str, Any]], taken: set[str], env: dict[str, Any]) -> tuple:
    """(rank index, candidate) — the best-ranked tie for `p`'s pick that shares one station with `partner`, else (None, None)."""
    cur, cat = p["pick"], env.get("catalog") or {}
    muscle = (cat.get(str(cur.get("catalog_key"))) or {}).get("primary_muscle")
    for i, c in enumerate(full):
        ck = c.get("catalog_key")
        if not ck or ck == cur.get("catalog_key") or ck in taken or (cat.get(ck) or {}).get("primary_muscle") != muscle:
            continue
        if c["tier"] != cur["tier"] or c["n1"]["score"] != cur["n1"]["score"] or (c.get("novel") and not cur.get("novel")):
            continue
        if int(c.get("exposures") or 0) == 0 and int(cur.get("exposures") or 0) > 0:  # never trades a logged lift for a new one
            continue
        if _adds_novelty(p, c, env):
            continue
        if gym_stations.clash(ck, partner, env.get("lib"), cat) is None:
            return i, c
    return None, None


def prefer(picked: list[dict[str, Any]], full: dict[str, list[dict[str, Any]]], env: dict[str, Any]) -> list[dict[str, Any]]:
    """IN PLACE over the week's picks: for each role's charter pair on two fixed stations, the best-ranked same-station tie for
    either slot replaces its pick (the lower rank index wins; the second slot on a tie). Returns one row per pair it judged."""
    from training import selection_engine as se
    from training.training_charter import charter_value

    by_slot = {p["slot_id"]: p for p in picked}
    rows: list[dict[str, Any]] = []
    for role in sorted({p["role"] for p in picked}):
        for pair in charter_value("split.supersets.pairs") or []:
            a = next((by_slot[f"{role}.{s}"] for s in pair["first"] if f"{role}.{s}" in by_slot), None)
            b = next((by_slot[f"{role}.{s}"] for s in pair["second"] if f"{role}.{s}" in by_slot), None)
            ka, kb = _key(a), _key(b)
            if not (a and b and ka and kb) or gym_stations.clash(ka, kb, env.get("lib"), env.get("catalog")) is None:
                continue
            taken = {k for q in picked if (k := _key(q))}
            options = [
                (i, -n, p, c, partner)
                for n, (p, partner) in enumerate(((a, kb), (b, ka)))
                if _movable(p)
                for i, c in [_alternative(p, partner, full.get(p["slot_id"]) or [], taken, env)]
                if c is not None
            ]
            if not options:
                rows.append({"role": role, "pair": pair["name"], "state": "no_same_station_candidate", "movements": [ka, kb]})
                continue
            _, _, p, c, partner = min(options, key=lambda o: (o[0], o[1]))
            was = p["pick"]
            why = f"{c.get('title') or c['catalog_key']} instead of {was.get('title') or was['catalog_key']} keeps the {pair['name']} pair on one station — {RULING}"
            p["pick"] = c | {
                "c_reason": was.get("c_reason"),
                "novel_terms": se._novel_terms(c),
                "week_repeat": was.get("week_repeat"),
                **{k: was[k] for k in ("rotation", "repeat") if k in was},
                "station_first": {"replaced": was["catalog_key"], "partner": partner, "why": why},
            }
            p["fallbacks"] = se.fallbacks(
                p["pick"], full.get(p["slot_id"]) or [], novel_budget=se.NOVELTY_PER_SLOT - int(c["novel"]), lib=env.get("lib")
            )
            rows.append({"role": role, "pair": pair["name"], "state": "same_station", "slot_id": p["slot_id"], "why": why})
    return rows
