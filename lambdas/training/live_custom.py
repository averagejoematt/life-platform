"""live_custom.py — the engine's live safety pass on a CHAT-authored routine (#6460).

THE GAP (2026-11-30 Hevy workflows review). Every routine he trained from since 11-22 was written by the coaching chat through
`manage_hevy_routine draft_custom`, and that path skipped the pass the engine's own draft runs once the exercise library is
approved: a fresh pain note held or routed nothing and printed no stop line; an isolation lift on a flagged joint was not
capped; the notes had no effort coherence, no phone-line caps and no 'If taken' line (10 fallback lines across 60 lifts, while
he logged 5 equipment-taken notes in two weeks); no recovery branches were stored; and 12 of 12 chat routines printed the
in-session "+10/+5 lb on later sets" step the 2026-11-14 ruling had taken off the engine (retired everywhere 2026-11-30,
decision 9 — `hevy_note_grammar.is_in_session_step`).

NOTHING HERE IS A RULE. Every judgement is the engine's own function, run over a proxy prescription built from the chat's
blocks (one exposure per lift, its movement joined to the catalog — a `tmpl:<id>` block by its template id):
  * `plan` (before the warm-ups and the notes): first the equipment check (`live_session._blocked` / `_replacement`, #6379),
    then the pain context (`live_session.pain_context`, the engine's one builder), the
    joint flags (`live_program.joint_flags`), the joint rule (`live_program.apply_joint_rule` — `live_pain`'s reach and
    routes), the pain assess line (`live_balance.pain_assess`) and the isolation cap (`live_rules.isolation_joint_cap`);
  * `fallbacks`: `selection_engine.note_fallbacks`, one pass per rank — reviewed Hevy-standard items first, an unreviewed custom
    never named (`_tier`);
  * `finish` (after the session block is placed): each lift's cap and reason (`live_program.cap_note`), its assess and stop
    lines (`live_program.stop_note`), then no in-session step, one effort and the note caps (`live_safety.finish_notes`).

WHAT DIFFERS, AND WHY. The chat's loads are the author's (ADR-069), so the two load outcomes the engine computes are applied to
the authored rows, never invented: a HELD lift's working rows are capped at Hevy's PREVIOUS (his last performed top load —
the engine's hold is 'no step up while a flag stands'), and a ROUTED lift takes its route's PREVIOUS (or no load, so the
composer writes the find-the-load form). A lift the rule skips leaves the routine. Every change is returned in `summary`,
one line the chat can say.

LIVE only, like the engine: the pass runs when `selection_engine.mode(lib) == "live"`; under a proposed library the engine's
own draft runs none of it either. The step strip (`live_safety.no_step`) runs in every mode — the ruling is everywhere.
Fail-soft: the caller names a failure; a safety pass never costs the draft.
"""

from __future__ import annotations

from typing import Any

ISSUE = "#6460"
ISSUE_EQUIPMENT = "#6379"
LB_PER_KG = 1 / 0.45359237
_KEY = "_custom_block"  # the proxy exposure's index into the chat's blocks (rides every copy the joint rule makes)
_BLOCK = "_custom_block_id"  # set once the joint rule's outcome is on the blocks: the block object the exposure became


def catalog_key(key: str, catalog: dict[str, Any]) -> str | None:
    """The catalog key a block names: itself, or — for a `tmpl:<id>` block — the catalog entry whose template hint it is."""
    if key in catalog:
        return key
    if not key.startswith("tmpl:"):
        return None
    tid = key[len("tmpl:") :].upper()
    return next((k for k, c in catalog.items() if str(c.get("hevy_template_id_hint") or "").upper() == tid), None)


def _template_id(key: str, catalog: dict[str, Any]) -> str | None:
    return str((catalog.get(key) or {}).get("hevy_template_id_hint") or "") or None


def _exposure(i: int, block: Any, ck: str, catalog: dict[str, Any]) -> dict[str, Any]:
    """One chat block as the exposure shape the joint rule reads: the engine tag's kind / pattern / intensity when the slot
    re-tagged it (`draft_custom_session.inherit_tags`), else an accessory; a carry's intensity is `carry`."""
    from training import lift_note, movement_cues

    entry = catalog.get(ck) or {}
    tag = str(getattr(block, "rationale_tag", "") or "").split(":")
    kind = tag[0] if len(tag) == 3 and tag[0] in ("anchor", "accessory") else "accessory"
    carry = movement_cues.family_of(ck, entry) == "carry" or entry.get("pattern") == "carry"
    return {
        "movement_key": ck,
        "kind": kind,
        "pattern": (tag[1] if kind == tag[0] else None) or entry.get("pattern"),
        "intensity": "carry" if carry else lift_note._intensity_of(block, entry),
        _KEY: i,
    }


def proxy(blocks: list[Any], catalog: dict[str, Any], role: Any, swapped: dict[int, tuple[str, str]] | None = None) -> dict[str, Any]:
    """The proxy prescription: one exposure per chat lift the catalog knows (cardio, mobility and timed blocks are not lifts).
    #6379: a block the equipment check re-pointed (`swapped`, by block identity) carries `live_swap` {from, code} — the record
    the engine's session fit writes — so the pain rule and the assess line know which lift it stands in for."""
    from training import lift_note

    out = []
    for i, b in enumerate(blocks):
        ck = None if lift_note._skip(b) else catalog_key(str(getattr(b, "movement_key", "") or ""), catalog)
        if ck:
            sw = (swapped or {}).get(id(b))
            out.append(_exposure(i, b, ck, catalog) | ({"live_swap": {"from": sw[0], "code": sw[1]}} if sw else {}))
    return {"session_role": role, "exposures": out}


def _working(block: Any) -> list[Any]:
    return [s for s in getattr(block, "sets", None) or [] if str(getattr(s, "type", "") or "normal").lower() not in ("warmup", "warm_up")]


def _previous_kg(history: dict[str, list] | None, tid: str | None, target: str) -> float | None:
    from training.exercise_history import previous_load

    prev = previous_load(history, tid, target)
    return float(prev["lb"]) / LB_PER_KG if prev and prev.get("lb") else None


def _hold_rows(block: Any, prev_kg: float | None) -> float | None:
    """A held lift's working rows capped at PREVIOUS (no step up while a flag stands). Returns the authored top kg it capped."""
    loads = [float(s.weight_kg) for s in _working(block) if getattr(s, "weight_kg", None)]
    if prev_kg is None or not loads or max(loads) <= prev_kg + 0.05:
        return None
    for s in _working(block):
        if getattr(s, "weight_kg", None) and float(s.weight_kg) > prev_kg:
            s.weight_kg = round(prev_kg, 4)
    return max(loads)


def _route_rows(block: Any, new: str, catalog: dict[str, Any], history: dict[str, list] | None, target: str) -> float | None:
    """A routed lift re-pointed at `new`: the authored load was for another movement, so its rows take the route's PREVIOUS,
    else carry no load (the composer then writes the find-the-load form). Returns the load it wrote."""
    prev = _previous_kg(history, _template_id(new, catalog), target)
    for s in _working(block):
        s.weight_kg = round(prev, 4) if prev is not None else None
    block.movement_key = new
    return prev


def _lb(kg: float | None) -> str:
    return f"{kg * LB_PER_KG:.0f} lb" if kg else "find the load"


def _title(key: str, catalog: dict[str, Any]) -> str:
    return str((catalog.get(key) or {}).get("title") or key)


def _apply(blocks: list[Any], rx: dict[str, Any], catalog: dict[str, Any], history: dict[str, list] | None, target: str) -> list[str]:
    """The joint rule's outcome on the chat's blocks, IN PLACE: skipped lifts leave, routed ones are re-pointed, held ones
    capped at PREVIOUS. Returns the summary lines (one per authored lift the pass changed)."""
    by_i = {int(e[_KEY]): e for e in rx["exposures"]}
    keep, said = [], []
    for i, b in enumerate(blocks):
        e = by_i.get(i)
        before = catalog_key(str(b.movement_key), catalog) or ""
        if e is None and before and not _skipped_lift(b):
            said.append(f"Dropped {_title(before, catalog)}: the pain rule takes it off today and no pain-free option is servable.")
            continue
        keep.append(b)
        if e is None:
            continue
        e[_BLOCK] = id(b)  # the note half finds its block by identity: a drop or the cardio block moves every index after it
        name = _title(before, catalog)
        if e.get("movement_key") != before:
            new = str(e["movement_key"])
            load = _route_rows(b, new, catalog, history, target)
            b.rationale_tag = f"{e.get('kind')}:{e.get('pattern') or new}:{e.get('intensity')}" if ":" in str(b.rationale_tag) else "custom"
            said.append(f"Swapped {name} for {_title(new, catalog)} ({_lb(load)}): pain flag, RPE {e.get('live_effort')} with a stop line.")
        elif (e.get("live_load") or {}).get("hold"):
            prev = _previous_kg(history, _template_id(before, catalog), target)
            held = f"held at last time's {_lb(prev)}" if _hold_rows(b, prev) else "load kept"
            said.append(f"{name}: {(e.get('live_load') or {}).get('why')}, {held}, RPE {e.get('live_effort')} + stop line.")
        elif e.get("live_stop"):
            said.append(f"{name}: capped at RPE {e.get('live_effort')} with a stop line (isolation, flagged joint).")
    blocks[:] = keep
    return said


def _skipped_lift(block: Any) -> bool:
    from training import lift_note

    return lift_note._skip(block)


def plan(ir: Any, catalog: dict[str, Any], workouts: list[dict[str, Any]] | None, history: dict[str, list] | None) -> dict[str, Any]:
    """The pre-note half, IN PLACE on `ir.exercises` (before the station rule, the warm-ups and the composer read them). Returns
    the record: `mode`, the engine's rationale `lines`, the chat's `say` lines, and `rx` (the proxy the note half reads)."""
    from training import fresh_pain, live_balance, live_program, live_rules, live_session, selection_engine as se

    lib = se.load_library_failsoft()
    mode = se.mode(lib)
    if mode != se.MODE_LIVE or not isinstance(lib, dict):
        return {"mode": mode, "lines": [], "say": [], "rx": None}
    target = str(getattr(ir, "target_date", "") or "")
    role = ((getattr(ir, "inputs_snapshot", None) or {}).get("calendar") or {}).get("session_role")
    ctx, _sig = live_session.pain_context(lib, catalog, workouts, target, role)
    lines, said, swapped = _fit_equipment(ir.exercises, catalog, ctx, history, target, role)  # #6379: before the pain rule reads
    rx = proxy(list(ir.exercises or []), catalog, role, swapped)
    swaps = [
        {"from": e["live_swap"]["from"], "to": e["movement_key"], "code": e["live_swap"]["code"]}
        for e in rx["exposures"]
        if e.get("live_swap")
    ]
    flags = live_program.joint_flags(ctx, workouts, set(ctx["discomfort"]) | set(ctx["light_discomfort"]))
    lines += live_program.apply_joint_rule(rx, ctx, {}, flags)
    held = fresh_pain.hold_unread(rx, ctx)  # #6467: a lift whose pain notes could not be read is held, and says so
    lines += held + live_balance.pain_assess(rx, ctx, flags, workouts)
    lines += live_rules.isolation_joint_cap(rx, ctx, flags)
    ramped = _ramp_returns(ir.exercises, rx, catalog, ctx, workouts, target)  # #6469: before a drop moves the block indices
    said += _apply(ir.exercises, rx, catalog, history, target) if flags or held else []
    said += ramped
    ir.rationale.extend(lines)
    from training import pain_return

    pain_return.stamp(ir, ctx)  # #6469: what the chat's joint rule kept out for pain, on the draft (the routine index carries it)
    return {"mode": mode, "flags": [_flag_row(f) for f in flags], "lines": lines, "say": said, "swaps": swaps, "rx": rx}


def _fit_equipment(
    blocks: list[Any], catalog: dict[str, Any], ctx: dict[str, Any], history: dict[str, list] | None, target: str, role: Any
) -> tuple[list[str], list[str], dict[int, tuple[str, str]]]:
    """#6379, IN PLACE: an authored lift the gym cannot serve (`live_session._blocked`'s `equipment` code — `equipment_access`,
    the one answer every prescriber reads: the charter's list, the library's home_gym inventory, the learned overlay) is swapped for the engine's own replacement
    (`live_session._replacement`: the anchor family's members, else the accessory's same-pattern, same-muscle library members)
    that loads the lift's worst-rated joint no more than it did, re-pointed with the route's PREVIOUS; with none, the lift
    leaves the routine. The chat path skipped this, so the pec deck the library holds at `unknown` was still authored and
    pushed (11-23). Returns (the rationale lines, the lines the chat says, {id(block): (the lift it replaced, "equipment")})."""
    from training import live_session as ls

    taken = {str(e["movement_key"]) for e in proxy(blocks, catalog, role)["exposures"]}
    lines: list[str] = []
    said: list[str] = []
    drop: set[int] = set()
    swapped: dict[int, tuple[str, str]] = {}
    for e in proxy(blocks, catalog, role)["exposures"]:
        hit = ls._blocked(str(e["movement_key"]), ctx, e.get("kind") == "anchor")
        if not hit or hit[0] != "equipment":
            continue
        old, b = str(e["movement_key"]), blocks[int(e[_KEY])]
        worst = ls._worst_joint(ls._entry(old, ctx))
        new = ls._replacement(e, "equipment", ctx, {}, taken, limit=(worst[0], worst[1] + 1) if worst else None)
        if new:
            taken.add(new)
            swapped[id(b)] = (old, "equipment")
            load = _route_rows(b, new, catalog, history, target)
            lines.append(f"swapped (live): {_title(old, catalog)} -> {_title(new, catalog)} — equipment: {hit[1]} ({ISSUE_EQUIPMENT})")
            said.append(f"Swapped {_title(old, catalog)} for {_title(new, catalog)} ({_lb(load)}): the gym can't serve it ({hit[1]}).")
        else:
            drop.add(id(b))
            lines.append(
                f"skipped (live): {_title(old, catalog)} — equipment: {hit[1]}; no same-purpose lift is available ({ISSUE_EQUIPMENT})"
            )
            said.append(f"Dropped {_title(old, catalog)}: the gym can't serve it ({hit[1]}) and no same-purpose option is available.")
    blocks[:] = [b for b in blocks if id(b) not in drop]
    return lines, said, swapped


def _ramp_returns(
    blocks: list[Any], rx: dict[str, Any], catalog: dict[str, Any], ctx: dict[str, Any], workouts: Any, target: str
) -> list[str]:
    """#6469, IN PLACE: an authored lift back after a pain-related exclusion (or a gap the drafts and notes cannot explain) takes
    the engine's per-lift return ramp (`pain_return.ramp`, the same predicate and loads): its working rows capped at the ramp
    load, RPE <= 7, the stop line after a pain pause, and the ramp line as its reason. A routed or skipped lift is the joint
    rule's. Returns one line per capped lift for the chat to say."""
    from training import live_load, pain_return

    lifts = []
    for e in rx["exposures"]:
        i = e.get(_KEY)
        b = blocks[int(i)] if i is not None and int(i) < len(blocks) else None
        if b is None or e.get("intensity") == "carry" or e.get("movement_key") != catalog_key(str(b.movement_key), catalog):
            continue
        lifts.append((e, b, str(_template_id(str(e["movement_key"]), catalog) or "").upper()))
    tids = {t for _e, _b, t in lifts if t}
    if not tids:
        return []
    hist = live_load.history(workouts, tids)
    history = pain_return.history_for(None, target, workouts, {t: hist.get(t) or [] for t in tids}, ctx)
    said = []
    for e, b, tid in lifts:
        work = _working(b)
        lo = min((int(getattr(s, "rep_range_start", None) or getattr(s, "reps", None) or 0) for s in work), default=0) or 1
        kit = (catalog.get(str(e["movement_key"])) or {}).get("equipment")
        mine = hist.get(tid) or []
        rows = live_load.on_script([r for r in mine if r["date"] < target], lo, kit)
        d = pain_return.ramp(e, None, rows, mine, history, {tid, str(e["movement_key"])}, target, lo, kit)
        if not e.get("live_pain_return"):
            continue
        e[_BLOCK] = id(b)
        authored = max((float(s.weight_kg) for s in work if getattr(s, "weight_kg", None)), default=None)
        if d is not None:
            e["live_clause"] = d["clause"]
            for s in work:
                if getattr(s, "weight_kg", None) and float(s.weight_kg) > d["kg"] + 0.05:
                    s.weight_kg = round(d["kg"], 4)
        name, where = _title(str(e["movement_key"]), catalog), e["live_pain_return"]
        load = (
            f"capped at {_lb(d['kg'])} (authored {_lb(authored)})"
            if d is not None and authored and authored > d["kg"] + 0.05
            else "load kept"
        )
        why = pain_return.SAY_WHY.get(where["cause"], pain_return.SAY_WHY[pain_return.CAUSE_UNKNOWN])
        n = pain_return.exposures_left(where)
        said.append(f"{name}: {why} ({where['gap_days']} days), {load}, RPE {e.get('live_effort')}, {n}.")
    return said


def _flag_row(f: dict[str, Any]) -> dict[str, Any]:
    return {k: f.get(k) for k in ("title", "joints", "tier", "severity", "source", "scope")}


def _tier(ck: str, lib: dict[str, Any], idx: dict[str, Any]) -> int:
    """A fallback candidate's rank for a chat lift: 0 a reviewed Hevy-standard item, 1 a reviewed custom (a UUID template),
    2 an unreviewed standard item, 3 an unreviewed custom — never named (the library's inputs were never reviewed for it)."""
    from training import live_pain

    e = (lib.get("movements") or {}).get(idx["to_lib"].get(ck) or "") or {}
    return (0 if live_pain.reviewed(e) else 2) + (1 if "-" in str(e.get("template_id") or "") else 0)


NAMED_TIERS = (0, 1, 2)


def fallbacks(blocks: list[Any], catalog: dict[str, Any]) -> dict[str, Any]:
    """`selection_engine.note_fallbacks` for the chat's lifts, keyed by the BLOCK's movement key (a `tmpl:` block too) — what
    `lift_note.compose_blocks(fallbacks=…)` reads; `render` is the engine's switch (live only). Ranked by `_tier`: one pass per
    tier over a catalog holding the served lifts and the candidates at or under it, each pass filling what the last left, so a
    reviewed standard item always leads and an unreviewed custom is never named. Every filter inside is the engine's.

    #6019 (owner ruling 2026-12-13): every name is put to THE equivalence rule the engine's own swaps pass (`_title_problems`
    -> `live_session.swap_breaks` -> `library_integrity.substitution_problems`: the same purpose, function and stimulus, no
    added joint stress, skill, impact or ballistic load), both sides joined to the library as the engine joins them
    (`selection_engine.key_index`). A name the rule breaks, or cannot judge (a side the library does not hold), is dropped,
    never shown, and recorded on `dropped`; a lift left with none gets no 'If taken' line. A kept name's title is unchanged."""
    from training import selection_engine as se

    lib = se.load_library_failsoft()
    if not isinstance(lib, dict):
        return {"issue": ISSUE, "render": False, "by_key": {}}
    keys = {str(b.movement_key): catalog_key(str(b.movement_key), catalog) for b in blocks}
    served = [ck for ck in keys.values() if ck]
    idx = se.key_index(lib, catalog)
    ctx = {"lib": lib, "idx": idx, "by_title": _by_title(catalog)}
    tiers = {k: _tier(k, lib, idx) for k in catalog if k not in served}
    rotation = {"selection": {"mode": se.mode(lib)}}
    fb: dict[str, Any] = {}
    names: dict[str, list[str]] = {}
    dropped: dict[tuple[str, str], dict[str, Any]] = {}
    for t in NAMED_TIERS:
        cat = {k: v for k, v in catalog.items() if k in served or tiers.get(k, 9) <= t}
        fb = se.note_fallbacks(rotation, served, cat, lib=lib)
        for ck, titles in (fb.get("by_key") or {}).items():
            kept = []
            for title in titles:
                problems = _title_problems(ck, title, ctx)
                if problems:
                    dropped.setdefault((ck, title), {"movement_key": ck, "fallback": title, "problems": problems})
                else:
                    kept.append(title)
            names[ck] = list(dict.fromkeys(names.get(ck, []) + kept))[: se.MAX_FALLBACKS]
    by_key = {k: names[ck] for k, ck in keys.items() if ck and names.get(ck)}
    return fb | {"by_key": by_key, "dropped": list(dropped.values())}


def _by_title(catalog: dict[str, Any]) -> dict[str, list[str]]:
    """Catalog keys by their Hevy title (lowercased) — the title `note_fallbacks` names a key by (`title`, else the key)."""
    out: dict[str, list[str]] = {}
    for k, c in catalog.items():
        out.setdefault(str(c.get("title") or k).strip().lower(), []).append(k)
    return out


def _title_problems(ck: str, title: str, ctx: dict[str, Any]) -> list[str]:
    """#6019: THE rule's clauses the fallback named `title` breaks standing in for the catalog key `ck`
    (`live_session.swap_breaks`, both sides through the engine's library join). A title no catalog entry carries cannot be
    judged: `function`. A title two catalog entries share (`Farmers Walk`) is judged for each, and every break counts."""
    from training import library_integrity as li, live_session

    fks = ctx["by_title"].get(" ".join(str(title or "").split()).lower())
    broken = {p for fk in fks or [] for p in live_session.swap_breaks(ck, fk, ctx)} if fks else {"function"}
    return [c for c in li.SWAP_CLAUSES if c in broken]


def authored_fallback_problems(key: str, line: str, catalog: dict[str, Any]) -> list[str]:
    """#6019 (owner ruling 2026-12-13): the clauses of THE equivalence rule an author's own `If taken: X, then Y.` line breaks
    for the lift `key` names — each name joined to the catalog by its exact title and judged as the engine's names are
    (`_title_problems`). A name no catalog title matches, a lift the catalog or library does not hold, or no library at all
    cannot be judged: `function`. Empty = every name stands in, and the author's line is kept as written."""
    from training import hevy_note_grammar as g, library_integrity as li, selection_engine as se

    lib = se.load_library_failsoft()
    ck = catalog_key(str(key), catalog)
    text = " ".join(str(line or "").split())
    if not isinstance(lib, dict) or not ck or not text.startswith(g.FALLBACK_HEAD):
        return ["function"]
    ctx = {"lib": lib, "idx": se.key_index(lib, catalog), "by_title": _by_title(catalog)}
    broken = {p for name in text[len(g.FALLBACK_HEAD) :].rstrip(".").split(g.FALLBACK_JOIN) for p in _title_problems(ck, name, ctx)}
    return [c for c in li.SWAP_CLAUSES if c in broken]


def finish(ir: Any, rx: dict[str, Any] | None) -> list[str]:
    """The note half, IN PLACE, after the session block is placed: each flagged lift's cap, reason, assess and stop lines (live
    only), then no in-session step (every mode), one effort and the note caps (live only). Returns the engine's lines."""
    from training import live_program, live_safety

    # the lifts only, as the engine's `annotate` sees them (its cardio block is appended after): a ride's clock is never cut
    blocks = [b for b in ir.exercises or [] if not _skipped_lift(b)]
    if rx is None:
        return live_safety.no_step(blocks, {})
    by_block = {e.get(_BLOCK): e for e in rx["exposures"] if e.get(_BLOCK) is not None}
    for b in blocks:
        e = by_block.get(id(b))
        if not e or not (e.get("live_effort") or e.get("live_stop") or e.get("live_assess")):
            continue
        why = (e.get("live_load") or {}).get("why")
        live_program.cap_note(b, e, e.get("live_clause") or (f"Same load: {why}." if why else None))  # #6469: the ramp line
        live_program.stop_note(b, e)
    return live_safety.finish_notes(blocks, rx)


def summary(record: dict[str, Any], dropped_steps: int) -> dict[str, Any]:
    """The `safety_pass` the tool returns: what the pass held, capped or added, and the one line the chat can say."""
    said = list(record.get("say") or [])
    fb = int(record.get("fallback_lines") or 0)
    parts = said + ([f"'If taken' line on {fb} lift(s)."] if fb else [])
    parts += [f"Removed {dropped_steps} in-session step line(s) (retired 2026-11-30)."] if dropped_steps else []
    return {
        "issue": ISSUE,
        "mode": record.get("mode"),
        "flags": record.get("flags") or [],
        "changes": said,
        "fallback_lines": fb,
        "step_lines_removed": dropped_steps,
        "say": " ".join(parts) or "Safety pass: nothing to change.",
    }
