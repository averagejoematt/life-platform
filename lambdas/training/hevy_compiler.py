"""
hevy_compiler.py — Sole owner of the Hevy routine wire format.

Pure functions only — no I/O. Converts a RoutineSpec IR to the JSON body
that POST/PUT /v1/routines expects, and parses the response back into a
diff-friendly summary.

Wire-format isolation is enforced by tests/test_hevy_compiler_isolation.py;
no other module may construct keys like `exercise_template_id`. If the
Hevy API ever changes, one file changes.

Hevy API surface (verified 2026-05-31, see PREREQS §A):
  - POST /v1/routines body  → workout object
  - PUT  /v1/routines/{id}  → workout object WITHOUT folder_id (immutable)
  - Sets nullable; populate the fields appropriate for the exercise type.

Movement -> template resolution is delegated to the template_resolver
callable so this module stays I/O-free.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from training.hevy_note_types import PINNED_ROUTINE_NOTE_FIELD  # #5047: the ONE note field the platform writes
from training.routine_ir import ExerciseBlock, RoutineBranch, RoutineSpec, Set


def _primary_exercises(ir: RoutineSpec) -> list[ExerciseBlock]:
    """Pick the exercise list pushed as the routine's own set/rep content (#417 2b).

    Branchless routines (`ir.branches == []`) push `ir.exercises` unchanged —
    byte-identical to pre-#417 behavior. When branches exist, the RECOMMENDED
    branch's own `exercises` become the pushed exercise list, so the overnight
    re-stamp (which only re-orders/re-flags `recommended`) changes what the
    reader actually sees at the gym, not just a note. Every OTHER branch stays
    visible only in the notes menu (`render_branches_note`) — never pushed as
    the live set/rep list. Falls back to `ir.exercises` if the recommended
    branch carries no exercises of its own (e.g. a branch-light placeholder
    created before branches carried content).
    """
    if not ir.branches:
        return ir.exercises
    recommended = next((b for b in ir.branches if b.recommended), None)
    if recommended is not None and recommended.exercises:
        return recommended.exercises
    return ir.exercises


class MovementUnmappable(Exception):
    """Raised when a movement_key has no Hevy template_id and no resolver path."""


# Hevy's accepted set-type enum. Verified against 765 live sets (only normal/
# warmup ever observed) + the API docs. We historically authored "drop" — which
# Hevy 400-rejects (WORKORDER_HEVY_COMMIT_HARDENING, 2026-06-21) — and other
# aliases, so the wire boundary is the single place that normalizes them.
HEVY_SET_TYPES = ("normal", "warmup", "failure", "dropset")
_SET_TYPE_ALIASES = {
    "normal": "normal",
    "working": "normal",
    "work": "normal",
    "straight": "normal",
    "warmup": "warmup",
    "warm": "warmup",
    "warm-up": "warmup",
    "warm_up": "warmup",
    "failure": "failure",
    "fail": "failure",
    "amrap": "failure",
    "dropset": "dropset",
    "drop": "dropset",
    "drop-set": "dropset",
    "drop_set": "dropset",
}


def normalize_set_type(t: str | None) -> str | None:
    """Map an authored set type to Hevy's enum, or None if unmappable.

    None is the signal the dry_run validator uses to fail loudly naming the
    field. The compiler itself coerces an unmappable value to 'normal' so a
    skipped validation can never produce a silent 400 at commit.
    """
    if not t:
        return "normal"
    return _SET_TYPE_ALIASES.get(str(t).strip().lower())


def sanitize_note(note: str | None) -> str:
    """Strip characters that break the Hevy JSON write surface: C0/C1 control
    chars (except tab/newline) and lone surrogates. Emoji and ordinary unicode
    are PRESERVED — they are valid UTF-8 JSON and the 765-set live audit found
    no evidence Hevy rejects them; the dry_run validator surfaces (does not
    drop) non-ASCII so Matthew can decide. Lossless for real note content.
    """
    if not note:
        return ""
    out: list[str] = []
    for ch in note:
        o = ord(ch)
        if ch in ("\n", "\t"):
            out.append(ch)
        elif o < 0x20 or 0x7F <= o <= 0x9F:
            continue  # C0/C1 control
        elif 0xD800 <= o <= 0xDFFF:
            continue  # lone surrogate
        else:
            out.append(ch)
    return "".join(out)


def _set_to_wire(s: Set) -> dict[str, Any]:
    out: dict[str, Any] = {"type": normalize_set_type(s.type) or "normal"}
    if s.weight_kg is not None:
        out["weight_kg"] = s.weight_kg
    if s.reps is not None:
        out["reps"] = s.reps
    if s.distance_meters is not None:
        out["distance_meters"] = s.distance_meters
    if s.duration_seconds is not None:
        out["duration_seconds"] = s.duration_seconds
    if s.custom_metric is not None:
        out["custom_metric"] = s.custom_metric
    if s.rep_range_start is not None or s.rep_range_end is not None:
        out["rep_range"] = {"start": s.rep_range_start, "end": s.rep_range_end}
    return out


def _exercise_to_wire(ex: ExerciseBlock, template_resolver: Callable[[str], str]) -> dict[str, Any]:
    template_id = template_resolver(ex.movement_key)
    if not template_id:
        raise MovementUnmappable(f"movement_key={ex.movement_key!r} has no Hevy template_id")
    return {
        "exercise_template_id": template_id,
        "superset_id": ex.superset_id,
        "rest_seconds": ex.rest_seconds,
        PINNED_ROUTINE_NOTE_FIELD: sanitize_note(ex.notes),  # the app's Pinned Routine Note (#5047)
        "sets": [_set_to_wire(s) for s in ex.sets],
    }


def render_branches_note(branches: list[RoutineBranch]) -> str:
    """Render a routine's first-class branches into an annotated notes block (#417).

    Hevy holds ONE exercise list per routine, so the branch MENU lives in the
    notes field — the only place the write client can carry alternatives. Every
    branch is rendered (self-selection preserved: the reader can choose any of
    them); the `recommended` branch is starred. Branches render in `order`, so
    the overnight re-stamp re-ordering surfaces here directly. Pure — no I/O.

    Returns "" when there are no branches, so a routine that defines none
    compiles and pushes byte-identical to before (backward compat).
    """
    if not branches:
        return ""
    ordered = sorted(branches, key=lambda b: (b.order, b.label))
    lines = ["— CHOOSE YOUR BRANCH —"]
    for b in ordered:
        marker = "★" if b.recommended else "•"
        rec = " (recommended)" if b.recommended else ""
        cue = f" — {b.cue}" if b.cue else ""
        lines.append(f"{marker} {b.label.upper()}{rec}{cue}")
    lines.append("You choose — every branch is yours to take; the star is only a suggestion.")
    return "\n".join(lines)


# #3938 (2026-09-20): Hevy's v1 routine object has NO routine-level `notes` field. A PUT/POST
# that carries `routine.notes` is accepted and the field is silently dropped — every routine the
# platform ever committed read back with routine-level notes ABSENT while exercise-level notes on
# the same routines landed (12 of 12 September routines, `GET /v1/routines`; the object's keys are
# created_at, exercises, folder_id, id, title, updated_at). So the WHY line, the critics' verdicts
# and the branch menu — the text a reader needs at the gym — were written to a field nothing can
# read back, for the life of the feature. The wire no longer carries `routine.notes` at all; the
# composed note is placed on the FIRST exercise's notes (the channel that provably lands), ahead
# of whatever that exercise already carries. `verify_commit_landed` reports any sent field the
# readback lacks as `unverifiable`, so this class cannot go dark again.
# #5047 (2026-10-18): still true on the live spec — `routine.notes` is declared on the POST/PUT
# request bodies but NOT on the Routine read schema, and every routine GET that day had no
# routine-level note — so the session-level cues (the gate line, the stop list, the day's plan)
# stay on the first exercise's PINNED ROUTINE NOTE, never `routine.notes` and never a pinned
# exercise note (Matthew's; not in the API). docs/integrations/hevy-changes-2026-10.md §6.
def _place_routine_note(exercises: list[dict[str, Any]], composed: str, menu: str = "") -> list[dict[str, Any]]:
    """Place the routine-level text on exercises[0].notes; a routine with no exercises has nowhere to
    carry it and Hevy would reject the routine anyway (the tool's precheck names that).

    #5083 ordering rule (docs/integrations/hevy-render-table.md): the session WHY line first, then
    exercise 0's OWN note (its prescription line leads it), then the session menus (the branch menu)
    last — so a cut of the visible note lands on a menu, never on exercise 0's reason line."""
    if (composed or menu) and exercises:
        first = exercises[0]
        own = first.get(PINNED_ROUTINE_NOTE_FIELD) or ""
        if composed and own:
            # #5428 re-grade #3: a session line that already says exercise 1's effort is not repeated by its own note
            from training.session_block import dedupe_effort

            own = "\n".join(dedupe_effort(own.split("\n"), composed))
        parts = (composed, own, menu)
        first[PINNED_ROUTINE_NOTE_FIELD] = "\n\n".join(p for p in parts if p)
    return exercises


def _compose_notes(ir: RoutineSpec, why_note: str | None) -> tuple[str, str]:
    """(the base WHY note or ir.notes, the branch menu), both sanitized for the wire."""
    return sanitize_note(why_note if why_note is not None else ir.notes), sanitize_note(render_branches_note(ir.branches))


def _resolve_title(ir: RoutineSpec, title_context: dict[str, Any] | None) -> str:
    """If a title_context is supplied use the ADR-067 format; otherwise keep
    the IR title (or a deterministic fallback). Lazy-imports routine_title so
    compiler unit tests can omit context and stay I/O-free.
    """
    if title_context is None:
        return (ir.title or f"{ir.archetype}-{ir.target_date}")[:60]
    from training.routine_title import format_title

    return format_title(ir, title_context)


def _lint_notes(body: dict[str, Any], ir: RoutineSpec) -> None:
    """#5428: every writer (the MCP tool, the nightly cron, the restamp) compiles here, so the note linter sees every
    routine here. HEVY_NOTE_LINT_MODE warn (default): log the problems; off: skip. It never raises and never changes the
    body in any mode — enforce refuses at the commit gate, not in the compiler. No note is rewritten at compile time."""
    try:
        from training.hevy_note_lint import check_compiled

        check_compiled(body, ir)
    except Exception:  # noqa: BLE001 — a lint import or run failure must never block a routine write
        return


def to_create_body(
    ir: RoutineSpec,
    template_resolver: Callable[[str], str],
    title_context: dict[str, Any] | None = None,
    why_note: str | None = None,
) -> dict[str, Any]:
    """IR -> POST /v1/routines body. Includes folder_id (set-on-create only).

    title_context: optional ADR-067 context (phase / type_count_in_phase /
    all_time_count). If supplied, the compiler renders the title via
    routine_title.format_title. If None, falls back to ir.title.

    why_note: optional one-line WHY summary projected into the Hevy notes
    field. If None, falls back to ir.notes.
    """
    exercises = _place_routine_note(
        [_exercise_to_wire(ex, template_resolver) for ex in _primary_exercises(ir)], *_compose_notes(ir, why_note)
    )
    body = {
        "routine": {
            "title": _resolve_title(ir, title_context),
            "folder_id": ir.hevy_folder_id,
            "exercises": exercises,
        },
    }
    _lint_notes(body, ir)
    return body


def to_update_body(
    ir: RoutineSpec,
    template_resolver: Callable[[str], str],
    title_context: dict[str, Any] | None = None,
    why_note: str | None = None,
) -> dict[str, Any]:
    """IR -> PUT /v1/routines/{id} body. folder_id deliberately omitted
    (immutable per Hevy). title_context + why_note semantics match
    to_create_body."""
    exercises = _place_routine_note(
        [_exercise_to_wire(ex, template_resolver) for ex in _primary_exercises(ir)], *_compose_notes(ir, why_note)
    )
    body = {
        "routine": {
            "title": _resolve_title(ir, title_context),
            "exercises": exercises,
        },
    }
    _lint_notes(body, ir)
    return body


STRETCHING_TEMPLATE_ID = "527DA061"  # Hevy's built-in "Stretching", the block he logs mobility in
_ONLY_MINUTES_RE = re.compile(r"\s*\d+\s*min(ute)?s?\.?\s*", re.I)


def has_lifting(body: dict[str, Any]) -> bool:
    return any(s.get("reps") or s.get("rep_range") for ex in body["routine"]["exercises"] for s in ex["sets"])


def stretching_minutes(body: dict[str, Any]) -> int | None:
    """The minutes of the routine's Stretching block; None when it has no such block, or one with no time on it."""
    for ex in body["routine"]["exercises"]:
        if ex["exercise_template_id"] == STRETCHING_TEMPLATE_ID:
            return round(sum(s.get("duration_seconds") or 0 for s in ex["sets"]) / 60) or None
    return None


def stretching_blocks(body: dict[str, Any]) -> list[dict[str, Any]]:
    """The Stretching blocks of a request body, to read or change in place."""
    return [ex for ex in body["routine"]["exercises"] if ex.get("exercise_template_id") == STRETCHING_TEMPLATE_ID]


def set_stretching(body: dict[str, Any], note: str, minutes: int) -> None:
    """Put `note` on the compiled routine's Stretching block, adding the block at the end when there is none.

    Done to the wire body, never to the IR: the stored routine, its red-team binding and the note standard (which is about
    lifting cues) do not carry the timer link."""
    exercises = body["routine"]["exercises"]
    for ex in exercises:
        if ex["exercise_template_id"] == STRETCHING_TEMPLATE_ID:
            own = ex.get(PINNED_ROUTINE_NOTE_FIELD) or ""
            keep = own and not _ONLY_MINUTES_RE.fullmatch(own)
            ex[PINNED_ROUTINE_NOTE_FIELD] = sanitize_note(f"{own}\n\n{note}" if keep else note)
            return
    exercises.append(
        {
            "exercise_template_id": STRETCHING_TEMPLATE_ID,
            "superset_id": None,
            "rest_seconds": 0,
            PINNED_ROUTINE_NOTE_FIELD: sanitize_note(note),
            "sets": [{"type": "normal", "duration_seconds": minutes * 60}],
        }
    )


# #6474: the keys a PUT /v1/routines/{id} exercise and set may carry — the spec's `PutRoutinesRequestExercise` and
# `PutRoutinesRequestSet` properties (tests/fixtures/hevy_openapi_5010, 2026-10-18; pinned by test_title_only_archive_6474).
# A Hevy routine READ carries more: the routine's `id`, `folder_id`, `created_at` and `updated_at`, each exercise's `index`
# and `title` (the template's display name), each set's `index` (and, on older reads, `rpe`). Those are read-side only.
PUT_EXERCISE_FIELDS = ("exercise_template_id", "superset_id", "rest_seconds", PINNED_ROUTINE_NOTE_FIELD, "sets")
PUT_SET_FIELDS = ("type", "weight_kg", "reps", "distance_meters", "duration_seconds", "custom_metric", "rep_range")


def title_only_update_body(live_routine: dict[str, Any], title: str) -> dict[str, Any]:
    """The routine Hevy holds NOW (a GET's routine object), as a PUT body that changes only its title (#6474).

    The archive rename. Hevy has no PATCH, so a rename is a full-body PUT; compiling the platform's IR into that body
    overwrote — and the guard therefore refused — every routine he had updated in the app after a workout (Hevy prompts
    "update routine"). So the body is the live routine itself, field for field: each exercise and set projected onto the
    keys the PUT schema declares (values untouched, order kept), plus the new title. Dropped: every read-only field (see
    `PUT_EXERCISE_FIELDS`), and the routine-level `folder_id` — create-only on the wire the platform sends, as in
    `to_update_body` — and `notes`, which the read schema never returns (#3938) so there is nothing to carry. Pure; the
    values are copied, so the caller's live routine is never mutated."""
    exercises = []
    for ex in live_routine.get("exercises") or []:
        out = {k: ex[k] for k in PUT_EXERCISE_FIELDS if k in ex and k != "sets"}
        out["sets"] = [
            {k: (dict(s[k]) if isinstance(s[k], dict) else s[k]) for k in PUT_SET_FIELDS if k in s} for s in ex.get("sets") or []
        ]
        exercises.append(out)
    return {"routine": {"title": title, "exercises": exercises}}


def from_hevy_response(raw: dict[str, Any]) -> dict[str, Any]:
    """Parse a Hevy routine response into a diff-friendly summary.

    Used for: hevy_routine_id capture, updated_at conflict guard, round-trip
    test. Not a full IR — IR is the system of record.
    """
    routine = raw.get("routine", raw)
    if isinstance(routine, list):
        routine = routine[0] if routine else {}
    return {
        "hevy_routine_id": routine.get("id"),
        "title": routine.get("title", ""),
        "folder_id": routine.get("folder_id"),
        "notes": routine.get("notes", ""),
        "updated_at": routine.get("updated_at"),
        "created_at": routine.get("created_at"),
        "exercises": [
            {
                "exercise_template_id": e.get("exercise_template_id"),
                "set_count": len(e.get("sets", [])),
            }
            for e in routine.get("exercises", [])
        ],
    }
