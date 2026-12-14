"""
podcast_script_v2.py — the two-pass podcast script engine + show memory (#547).

The single-call script was the tell of fake dialogue: one model wrote both
speakers. v2 writes Elena first (her voice, her memory, the show's callbacks),
then the guest coach separately IN THEIR OWN VOICE SPEC reacting to Elena's
ACTUAL lines. Disagreement segments cite the real record — the #540 inter-coach
threads and the ensemble's live unresolved topics — never invented banter. The
show-memory ledger (SHOW#memory in the panelcast partition) is deterministic
content from real records: past episodes' titles/pull-quotes/bets + guest
history; the prompt lands at least one callback when material exists.

Split out of coach_panel_podcast_lambda (the *_lambda size gate); dependencies
arrive via the `deps` dict so this module is pure enough to test without AWS:
  deps = {table, s3, bucket, user_id, writer_model, invoke,
          extract_json, elena_host_state, episode_angle, logger}

The output contract of build_weekly_script_v2 is identical to the v1 builder
({turns, open_bet, last_bet_result, pull_quote, episode_title}), so every
downstream gate — per-line ER-03, the safety gate, QA + revisions, HOLD,
human-in-loop — is untouched. Any failure returns {} and the caller falls back
to v1: the show never dies to an upgrade.
"""

import json
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from ai.ai_context import build_experiment_phase_context, format_experiment_phase_context  # #1086: mandatory phase block
from content import elena_canon as _canon  # #6155: the one Elena

# #1178: optional topical color — the caller fetches once per run into beats["zeitgeist"].
try:
    from emails.panelcast_zeitgeist import zeitgeist_prompt_block
except ImportError:  # bundle stages lambdas/ at the zip root
    if not TYPE_CHECKING:  # one canonical module name for mypy; runtime unchanged (#1656)
        from panelcast_zeitgeist import zeitgeist_prompt_block
try:  # #4536: the one Panel state-visibility predicate (tombstone, phase, and genesis)
    from emails.panelcast_desk import visible as _visible
except ImportError:
    if not TYPE_CHECKING:
        from panelcast_desk import visible as _visible

SHOW_MEMORY_SK = "SHOW#memory"
MAX_CALLBACKS = 10
MAX_GUEST_HISTORY = 12
TURN_CAP = 22

# #4514: each pass's output budget, sized from what the passes actually write. The
# coach-panel-podcast Sonnet writer calls (AnthropicOutputTokens, 1-min Maximum, 2026-09-17..10-01,
# n=10 calls) ran 1,678-2,246 tokens; two of them were CUT at the old 2,200 (09-25 pass-2,
# 10-01 pass-1), so 2,200 sat inside the distribution, not above it. 4,096 is ~1.8x the largest
# measured reply. Output bills only when produced, so a reply that fits costs the same.
PASS_MAX_TOKENS = 4096

# #4514: both passes run under a JSON schema (#4276's one door, ai.structured_json.call_json),
# so Bedrock constrains the shape. A schema refusal degrades to the old schema-less request.
ELENA_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "elena_turns": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"line": {"type": "string"}, "wants_from_guest": {"type": "string"}},
                "required": ["line", "wants_from_guest"],
                "additionalProperties": False,
            },
        },
        "open_bet": {"type": "string"},
        "last_bet_result": {
            "type": "object",
            "properties": {"outcome": {"type": "string", "enum": ["won", "lost", "open", "none"]}},
            "required": ["outcome"],
            "additionalProperties": False,
        },
        "pull_quote": {"type": "string"},
        "episode_title": {"type": "string"},
    },
    "required": ["elena_turns", "open_bet", "last_bet_result", "pull_quote", "episode_title"],
    "additionalProperties": False,
}
GUEST_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {"replies": {"type": "array", "items": {"type": "string"}}},
    "required": ["replies"],
    "additionalProperties": False,
}


def _run_pass(deps: dict, body: dict, schema: dict, label: str) -> tuple:
    """One schema-constrained pass. Returns (parsed, stop_reason, detail). `parsed` is the
    schema path's dict, else the caller's tolerant extract_json of the raw text; `detail` is the
    decoder's message and position when neither yields an object."""
    from ai.structured_json import call_json, decode_error

    seen: dict = {}

    def _call(b: dict) -> dict:
        resp = deps["invoke"](b, model_name=b.get("model"))
        seen["resp"] = resp or {}
        return seen["resp"]

    parsed = call_json(_call, body, schema=schema, label=label)
    resp = seen.get("resp") or {}
    if not isinstance(parsed, dict):
        text = "".join(p.get("text", "") for p in (resp.get("content") or []) if isinstance(p, dict)).strip()
        tolerant = deps["extract_json"](text)
        parsed = tolerant if isinstance(tolerant, dict) else parsed
    detail = "" if isinstance(parsed, dict) else decode_error(parsed)
    return parsed, resp.get("stop_reason"), detail


def _fallback(logger, stage: str, stop_reason, detail: str) -> dict:
    """A pass that did not yield a usable object is UNEVALUATED, and the v1 fallback is counted
    by one greppable key (`v2_fallback=<stage>`) carrying the stop reason — never silent (#4514)."""
    logger.warning(
        "[panel] v2 %s UNEVALUATED stop_reason=%s detail=%s — falling back to v1 (v2_fallback=%s)",
        stage,
        stop_reason,
        detail or "parsed an object without the required fields",
        stage.split(" ")[0],
    )
    return {}


def load_show_memory(table, user_id, logger) -> dict:
    """The episode-memory ledger — callbacks + guest history. Absence = empty
    memory (seeded on the first v2 publish), never an error. #4536: a tombstoned,
    other-phase or pre-genesis row is absence too — a wiped cycle is not the show's memory."""
    memory: dict[str, list[dict[str, Any]]] = {"callbacks": [], "guest_history": []}
    try:
        it = _visible(table.get_item(Key={"pk": f"USER#{user_id}#SOURCE#panelcast", "sk": SHOW_MEMORY_SK}).get("Item"))
        if it:
            memory["callbacks"] = [dict(c) for c in (it.get("callbacks") or [])][-MAX_CALLBACKS:]
            memory["guest_history"] = [dict(g) for g in (it.get("guest_history") or [])][-MAX_GUEST_HISTORY:]
    except Exception as e:
        logger.warning("[panel] show memory read failed — %s", e)
    return memory


def write_show_memory(table, user_id, logger, week, title, pull_quote, guest_id, guest_name, open_bet) -> None:
    """Append this episode to the ledger (capped, idempotent per week, fail-soft)."""
    try:
        memory = load_show_memory(table, user_id, logger)
        cbs = [c for c in memory["callbacks"] if c.get("week") != week]
        cbs.append({"week": week, "title": title or "", "pull_quote": pull_quote or "", "open_bet": open_bet or ""})
        gh = [g for g in memory["guest_history"] if g.get("week") != week]
        gh.append({"week": week, "coach_id": guest_id, "name": guest_name or guest_id})
        from experiment.phase_taxonomy import experiment_stamp_for

        pk = f"USER#{user_id}#SOURCE#panelcast"
        table.put_item(
            Item={
                "pk": pk,
                "sk": SHOW_MEMORY_SK,
                "record_type": "show_memory",
                "callbacks": cbs[-MAX_CALLBACKS:],
                "guest_history": gh[-MAX_GUEST_HISTORY:],
                "updated_at": datetime.now(timezone.utc).isoformat(),
                **experiment_stamp_for(pk, SHOW_MEMORY_SK),  # #3599/#6591: the class-gated write-time stamp
            }
        )
    except Exception as e:
        logger.warning("[panel] show memory write failed — %s", e)


def dispute_material(table, logger) -> str:
    """Genuine disagreement on the record: the latest #540 inter-coach thread
    (an ACTUAL exchange) + the ensemble's live unresolved topics. Empty string
    when nothing real exists — the show then has no Split fuel, it never
    invents banter."""
    from boto3.dynamodb.conditions import Key

    lines = []
    try:
        th = table.query(KeyConditionExpression=Key("pk").eq("ENSEMBLE#dispute"), ScanIndexForward=False, Limit=1).get("Items", [])
        if th:
            t = th[0]
            lines.append(f"AIRED DISPUTE ({t.get('week')}): {t.get('topic')}")
            for turn in list(t.get("turns") or [])[:3]:
                lines.append(f"  {turn.get('name', turn.get('speaker'))}: {str(turn.get('line', ''))[:220]}")
    except Exception as e:
        logger.warning("[panel] dispute thread read failed — %s", e)
    try:
        topics = table.query(
            KeyConditionExpression=Key("pk").eq("ENSEMBLE#disagreements") & Key("sk").begins_with("ACTIVE#"), Limit=10
        ).get("Items", [])
        for t in [t for t in topics if t.get("status") in (None, "unresolved")][:2]:
            lines.append(f"OPEN ARGUMENT (cycle_count {int(t.get('cycle_count') or 1)}): {t.get('topic')}")
    except Exception as e:
        logger.warning("[panel] disagreement topics read failed — %s", e)
    return "\n".join(lines)


def memory_block(memory: dict) -> str:
    if not memory.get("callbacks") and not memory.get("guest_history"):
        return ""
    parts = []
    if memory.get("callbacks"):
        parts.append(
            "SHOW MEMORY — past episodes (LAND AT LEAST ONE CALLBACK to one of these — a bet, a title, a line — where it fits naturally):\n"
            + "\n".join(
                f"  wk{c.get('week')}: \"{c.get('title', '')}\" — {c.get('pull_quote', '')[:120]}"
                + (f" (bet: {c.get('open_bet', '')[:90]})" if c.get("open_bet") else "")
                for c in memory["callbacks"][-5:]
            )
        )
    if memory.get("guest_history"):
        parts.append("GUEST HISTORY: " + ", ".join(f"wk{g.get('week')} {g.get('name')}" for g in memory["guest_history"][-6:]))
    return "\n\n".join(parts)


def guest_voice_spec(s3, bucket, guest_id: str) -> tuple:
    """(voice_rules_json, few_shot_example) from config/coaches/<id>.json."""
    try:
        obj = s3.get_object(Bucket=bucket, Key=f"config/coaches/{guest_id}.json")
        cfg = json.loads(obj["Body"].read())
        rules = json.dumps(cfg.get("structural_voice_rules") or {})[:1200]
        ex = (cfg.get("few_shot_examples") or [None])[0]
        if isinstance(ex, dict):
            ex = ex.get("output") or ex.get("text") or next(iter(ex.values()), None)
        return rules, (ex if isinstance(ex, str) else "")
    except Exception:
        return "", ""


def interleave_turns(elena_turns: list, coach_replies: list, cap: int = TURN_CAP) -> list:
    """elena[0], coach[0], elena[1], coach[1], … — pairs only, capped. Elena's
    closing line (if she has one more than the coach) stays as the sign-off."""
    turns = []
    n = min(len(elena_turns), len(coach_replies))
    for i in range(n):
        e = str(elena_turns[i].get("line", "") if isinstance(elena_turns[i], dict) else elena_turns[i]).strip()
        c = str(coach_replies[i]).strip()
        if e:
            turns.append({"speaker": "elena", "line": e})
        if c:
            turns.append({"speaker": "coach", "line": c})
    if len(elena_turns) == n + 1:
        closing = str(elena_turns[n].get("line", "") if isinstance(elena_turns[n], dict) else elena_turns[n]).strip()
        if closing:
            turns.append({"speaker": "elena", "line": closing})
    return turns[:cap]


_HARD_RULES = (
    "HARD RULES: correlative only (never causal); use ONLY numbers present in the material; hedge anything on a small sample; "
    "process over outcome — never a report-card tone; handle a hard week with compassion; never open a line with 'Matt'. "
    "NEVER mention or allude to: a death, grief, a funeral, cancer, or any named family member; any specific vice or substance; "
    "or any body weight at all — no figure with its unit or bare, in digits or in words, from this experiment or an earlier year, "
    "and no amount lost or regained (the pace per week is the one figure allowed). Stay on training, sleep, recovery, habits, the deficit's effects, the bet, "
    "and the week's effort. Do NOT invent scenes, settings, times of day, anecdotes, or sensory detail — if it isn't in the data, "
    "it didn't happen. No AI tells: never say 'in this episode'; no tidy three-item lists; no neat bow at the end."
)


def build_weekly_script_v2(beats: dict, bible: dict, deps: dict) -> dict:
    """Two-pass episode: Elena writes HER half (voice + memory + real disputes),
    then the guest coach answers Elena's ACTUAL lines in their own voice spec.
    Same output contract as the v1 builder; {} on any failure (caller falls back)."""
    logger = deps["logger"]
    guest = beats.get("guest") or {}
    guest_id = guest.get("id", "")
    fmt = bible.get("weekly_format", {})
    memory = load_show_memory(deps["table"], deps["user_id"], logger)
    dispute = dispute_material(deps["table"], logger)
    others = [c for c in beats.get("coach_reads", []) if c["id"] != guest_id][:3]
    split_material = dispute or "\n".join(f"- {c['name']}: {c['summary']}" for c in others)

    # Pass 1 — Elena's half. She owns the structure, the bet, the title.
    elena_system = (
        f"{_canon.host_block()}\n\n"  # #6155: Elena from the one canon, not the bible's characters.elena
        f'You host "{bible.get("show_name", "The Measured Life")}". '
        "Write YOUR half of this week's episode: your opening hook, your framings and questions to the guest, and your sign-off. "
        "The guest's answers will be written separately — for each of your turns, say what you're asking or putting to them. "
        f"FORMAT:\n{json.dumps(fmt.get('segments', []))}\nSign-off line: {fmt.get('sign_off', '')}\n\n"
        f"TONE: {bible.get('tone', '')}\n\n{_HARD_RULES} "
        "If SHOW MEMORY is provided, land at least one natural callback — you remember your own show. If an AIRED DISPUTE or OPEN "
        "ARGUMENT is provided, that IS this week's Split segment — put the actual positions to the guest, "
        "don't soften them into agreement. "
        'OUTPUT ONLY JSON: {"elena_turns":[{"line":"<your words>","wants_from_guest":"<what their answer must address>"}], '
        '"open_bet":"<the one new falsifiable bet>", "last_bet_result":{"outcome":"won"|"lost"|"open"|"none"}, '
        '"pull_quote":"<one shareable line>", "episode_title":"<2-5 word hook>"}. 8-11 elena_turns (the last is your sign-off). No fences.'
    )
    _chron = beats.get("chronicle", "")
    _mem = memory_block(memory)
    # #914: a real logging stall is the week's context, not a detail to skip.
    _presence = f"{beats['presence_note']}\n\n" if beats.get("presence_note") else ""
    # #1086: the mandatory experiment-phase block — computed here if a caller
    # hands beats without one, so no path can build this prompt phase-blind.
    _phase = beats.get("phase_block") or format_experiment_phase_context(build_experiment_phase_context(None, beats.get("date")))
    # #1178: optional topical color — real headlines, at most 1-2 light quips, never load-bearing.
    _zg = zeitgeist_prompt_block(beats.get("zeitgeist") or [])
    elena_user = (
        f"WEEK {beats.get('week')}: {beats.get('title')}.\n\n"
        + f"{_phase}\n\n"
        + (f"CHRONICLE (background only, never quote it):\n{_chron[:3000]}\n\n" if _chron else "NO CHRONICLE THIS WEEK.\n\n")
        + _presence
        + f"GUEST: {guest.get('name')} — their recent read: {guest.get('summary', '')}\n\n"
        + f"THE SPLIT MATERIAL (real, on the record):\n{split_material}\n\n"
        + (f"{_mem}\n\n" if _mem else "")
        + f"{deps['elena_host_state']()}\n\n"
        + f"LAST WEEK'S OPEN BET (score it honestly): {beats.get('last_open_bet') or '(none)'}\n\n"
        + f"RECENT TOPICS (avoid repeating): {beats.get('recent_topics')}\n\n"
        + f"THIS WEEK'S ANGLE: {deps['episode_angle'](beats.get('week'))}\n\n"
        + (f"{_zg}\n\n" if _zg else "")
        + "Write the JSON now."
    )
    model = deps["writer_model"]
    elena, stop1, detail1 = _run_pass(
        deps,
        {"model": model, "max_tokens": PASS_MAX_TOKENS, "system": elena_system, "messages": [{"role": "user", "content": elena_user}]},
        ELENA_OUTPUT_SCHEMA,
        "panelcast_v2_pass1",
    )
    if not isinstance(elena, dict) or not isinstance(elena.get("elena_turns"), list) or len(elena["elena_turns"]) < 4:
        return _fallback(logger, "pass-1 (Elena)", stop1, detail1)

    # Pass 2 — the guest answers Elena's ACTUAL lines, in their own voice spec.
    v_rules, v_example = guest_voice_spec(deps["s3"], deps["bucket"], guest_id)
    ask_turns = elena["elena_turns"][:-1] if len(elena["elena_turns"]) > 1 else elena["elena_turns"]
    numbered = "\n".join(
        f"{i + 1}. Elena says: \"{t.get('line', '')}\""
        + (f" (address: {t.get('wants_from_guest', '')})" if isinstance(t, dict) and t.get("wants_from_guest") else "")
        for i, t in enumerate(ask_turns)
        if isinstance(t, dict)
    )
    coach_system = (
        f"You are {guest.get('name')}, an AI coach and this week's podcast guest. Elena's actual lines are below, in order. "
        "Write YOUR reply to each — react to what she ACTUALLY said (pick up her words, push back where you disagree, answer her "
        f"questions with your real read). Stay in your own voice. {_HARD_RULES}"
        + (f"\n\nYour voice rules: {v_rules}" if v_rules else "")
        + (f"\n\nA sample in your voice:\n{v_example}" if v_example else "")
        + '\n\nOUTPUT ONLY JSON: {"replies":["<reply to line 1>", "<reply to line 2>", ...]} '
        "— exactly one reply per Elena line, in order. No fences."
    )
    coach_user = (
        f"{_phase}\n\n"  # #1086: the guest sees the same phase clock Elena does
        f"YOUR RECENT READ (your only data source):\n{guest.get('summary', '')}\nThemes: {', '.join(guest.get('themes', []))}\n\n"
        + (
            f"THE SPLIT MATERIAL (real positions on the record — including possibly your own):\n{split_material}\n\n"
            if split_material
            else ""
        )
        + f"ELENA'S LINES:\n{numbered}\n\nWrite the JSON now."
    )
    coach, stop2, detail2 = _run_pass(
        deps,
        {"model": model, "max_tokens": PASS_MAX_TOKENS, "system": coach_system, "messages": [{"role": "user", "content": coach_user}]},
        GUEST_OUTPUT_SCHEMA,
        "panelcast_v2_pass2",
    )
    if not isinstance(coach, dict) or not isinstance(coach.get("replies"), list) or len(coach["replies"]) < 3:
        return _fallback(logger, "pass-2 (guest)", stop2, detail2)

    turns = interleave_turns(elena["elena_turns"], coach["replies"])
    if len(turns) < 8:
        return _fallback(logger, "interleave", None, f"only {len(turns)} turns after interleaving")
    return {
        "turns": turns,
        "open_bet": elena.get("open_bet"),
        "last_bet_result": elena.get("last_bet_result"),
        "pull_quote": elena.get("pull_quote"),
        "episode_title": elena.get("episode_title"),
        "script_engine": "two-pass-v2",
    }
