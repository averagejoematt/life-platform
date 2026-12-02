"""form_answers.py — the one-sentence answer to a Hevy form note, read from a fixed symptom -> fix table (#6497).

The form follow-up email (`training.form_followup`, owner ruling R3 on #6014) used to open with the movement's generic cue
sheet, so a note that asked a specific thing ("my elbows flare out to the side — is that right?") got the same email as
"still not sure about my form", and a note that described the EXPECTED feel of a movement was never told it was expected.
Owner feedback 2026-12-01: more informative, answer the question.

WHAT THIS IS

  * A deterministic mapping, no model: the note's words -> ONE symptom (`detect_symptom`, narrowest first), and the
    movement's title -> ONE answer pattern (`pattern_for`: a title override, then the form / selection / anchor cue-sheet
    pattern). The pair indexes `_ANSWERS`, hand-written standard coaching guidance (practitioner consensus, the same
    footing as the cue sheets: `reviewed: False` until the owner says otherwise, no claim to prevent injury).
  * Every answer is ONE direct sentence that answers the note, then up to three cues, what he should feel, and when to
    stop or go lighter. A symptom the table has no entry for on that movement falls back to the movement's one most
    important check ("Your note doesn't name a specific fault, so ..."), and a movement with no entry at all says so
    plainly — `answered: False` — rather than inventing an answer. Nothing here is generated.
  * `note_cue` is the short cue the lift's NEXT Hevy note carries after a form note (`lift_note.compose_blocks`,
    `form_cues=`): one phone line, no banned token, never a family cue's own words (lint L1 / L8).

General guidance for the movement, never an assessment of his form: nothing here has seen him lift.
"""

from __future__ import annotations

import re
from typing import Any

ANSWERS_VERSION = "form-answers@1.0.0"
REVIEWED = False  # hand-written general guidance; no owner review recorded yet
MAX_CUES = 3

# ── the symptom a note names (first match wins, so the narrow ones come first) ──────────────────────────────────────
_SYMPTOMS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("pain", re.compile(r"\b(?:pain|painful|hurts?|hurting|sharp|twinge|tweak(?:ed)?|pinch(?:ing)?|strain(?:ed)?)\b")),
    ("elbows_flare", re.compile(r"elbows?\b.{0,60}\b(?:flar\w*|wide|out(?:wards?)?|to the sides?|walls?)|flar\w*.{0,30}\belbows?")),
    (
        "feel_location",
        re.compile(
            r"(?:feel|felt|feeling)\w*\b.{0,40}\b(?:lower part|upper part|just above|low(?:er)? (?:down|on|in)|"
            r"more (?:in|the|on)|mostly (?:in|the)|only (?:in|the))"
        ),
    ),
    (
        "range",
        re.compile(
            r"\bfully\b|full range|all the way|behind (?:my|the) back|deep enough|not (?:getting|going) (?:far|deep|low|high)|" r"\brange\b"
        ),
    ),
    ("variation", re.compile(r"variations?\b|the way you want|which (?:version|way|grip)|so many")),
    (
        "not_feeling_target",
        re.compile(r"engag\w*|(?:not|n'?t|never) (?:really )?(?:feel\w*|work\w*|hit\w*|activat\w*)|can'?t feel"),
    ),
)
SYMPTOMS = tuple(s for s, _ in _SYMPTOMS) + ("general",)


def detect_symptom(note: str) -> str:
    """The one symptom a note names (`_SYMPTOMS`, first match wins), else "general"."""
    t = " ".join(str(note or "").lower().replace("’", "'").split())
    return next((sid for sid, rx in _SYMPTOMS if rx.search(t)), "general")


# ── the movement a note is about ────────────────────────────────────────────────────────────────────────────────────
# A title override is checked before the cue-sheet patterns: the seated calf raise reads its own answers (the bent knee
# moves the work to a different part of the calf than the straight-knee raise the `calf_raise` sheet describes).
_TITLE_OVERRIDES: tuple[tuple[str, re.Pattern[str]], ...] = (("seated_calf_raise", re.compile(r"seated\s+calf")),)


def pattern_for(title: str) -> str | None:
    """The answer pattern for a movement title: an override, then the form, selection and anchor cue-sheet patterns."""
    from training import form_cue_sheets, selection_cue_sheets

    t = " ".join(str(title or "").lower().split())
    if not t:
        return None
    hit = next((pid for pid, rx in _TITLE_OVERRIDES if rx.search(t)), None)
    return (
        hit
        or form_cue_sheets.pattern_of(t)
        or selection_cue_sheets.pattern_of(t)
        or form_cue_sheets.anchor_of("", {"title": title})
        or None
    )


# ── the table ───────────────────────────────────────────────────────────────────────────────────────────────────────
# Per pattern: `check` (the one most important check, for a note that names no specific fault), `feel`, `stop`, `cues`
# (the default three), `note_cue` (the next Hevy note's one line) and `symptoms` {symptom: {answer, cues?}}.
_PAIN_ANSWER = (
    "Your note mentions pain, so this email does not coach through it: skip or swap this lift until your next coach "
    "session has looked at the note, and stop any set that hurts."
)
_ANSWERS: dict[str, dict[str, Any]] = {
    "seated_calf_raise": {
        "check": "a full one-second pause in the bottom stretch on every rep, with no bounce out of it",
        "feel": "A deep stretch at the bottom and a strong burn in the lower half of the calf, below and beside the main "
        "bulge — the soleus, which a bent-knee calf raise trains most — not in the narrow cord just above the heel.",
        "stop": "Stop if the pain is sharp, or sits in the tendon at the back of the heel rather than the muscle; a hot burn "
        "in the calf is normal. To go lighter: take a plate off and keep the bottom pause.",
        "cues": [
            "Pad snug on the lower thighs, the balls of the feet on the edge, heels free.",
            "Lower until the heels are as low as they go and pause one second — no bounce.",
            "Push up through the big toe as high as you can, squeeze one second, then lower slowly.",
        ],
        "note_cue": "Up onto the big toe, hold the top.",
        "symptoms": {
            "feel_location": {
                "answer": "Feeling it in the lower half of the calf is exactly what this machine is meant to do: with the knees "
                "bent, the soleus — below and beside the main calf bulge — does most of the work (the narrow cord just above "
                "the heel is the Achilles tendon, and is not where the burn should be).",
            },
            "range": {
                "answer": "A full rep on this machine is heels as low as they go with a one-second pause, then up onto the big "
                "toe as high as you can — if either end is missing, take a plate off.",
            },
            "not_feeling_target": {
                "answer": "If you can't feel the calf working, the load is usually too heavy to reach both ends: go lighter "
                "until you can pause one second at the bottom and squeeze one second at the top of every rep.",
            },
        },
    },
    "calf_raise": {
        "check": "a full stretch at the bottom and the highest point you can reach at the top, no bouncing",
        "feel": "A deep stretch at the bottom and a hard squeeze high in the calf at the top.",
        "stop": "Stop if the pain is sharp or sits in the tendon at the back of the heel; a burn in the calf is normal. To go "
        "lighter: drop the load and keep the bottom pause.",
        "cues": [
            "Balls of the feet on the edge, heels free.",
            "Lower into a full stretch and hold it a second.",
            "Drive up onto the big toe as high as you can, no bounce.",
        ],
        "note_cue": "Up onto the big toe, hold the top.",
        "symptoms": {
            "feel_location": {
                "answer": "With straight knees most of the work should sit in the upper, meaty part of the calf; feeling it "
                "only low above the ankle usually means the knees are bending, so keep them straight but not locked.",
            },
            "range": {
                "answer": "A full rep is heels as low as they go with a one-second pause, then up onto the big toe as high as "
                "you can — if either end is missing, the load is too heavy.",
            },
        },
    },
    "overhead_triceps_extension": {
        "check": "the elbows stay where they are while the hands travel — only the forearms move",
        "feel": "A deep stretch in the back of the upper arm at the bottom, and the burn staying in the triceps — not the "
        "shoulders, chest or lower back.",
        "stop": "Stop if you feel a pinch at the front or top of the shoulder, or an ache in the elbow joint rather than the "
        "muscle. To go lighter: drop a plate, or do one arm at a time with a shorter stretch.",
        "cues": [
            "Rope attachment, staggered stance, a slight forward lean so the cable runs along your forearms.",
            "Elbows pointing forward, about shoulder-width apart — a little outward drift is fine.",
            "Lower until the hands are behind your head and you feel the stretch, then straighten the arms without the " "elbows moving.",
        ],
        "note_cue": "Elbows forward, shoulder-width.",
        "symptoms": {
            "elbows_flare": {
                "answer": "A little outward drift is normal, but elbows pointing out to the side walls is more than you want: go "
                "a plate lighter and think 'elbows forward', about shoulder-width; if they still flare, it is usually overhead "
                "shoulder mobility, so work one arm at a time or take a shorter stretch.",
                "cues": [
                    "Rope attachment, staggered stance, lean forward slightly so the cable runs along your forearms.",
                    "Elbows forward, about shoulder-width — think 'elbows forward' at the bottom, where they drift most.",
                    "If they still flare, work one arm at a time, or stop the stretch just short of where they drift out.",
                ],
            },
            "not_feeling_target": {
                "answer": "You're engaging it right if you feel the strongest stretch behind your head at the bottom and the "
                "burn in the back of the upper arm; if it's in the shoulders or lower back, go lighter and keep the elbows still.",
            },
        },
    },
    "lying_triceps_extension": {
        "check": "only the elbows bend — the upper arms stay tilted slightly back toward your head and do not swing",
        "feel": "A stretch in the back of the upper arm at the bottom, and the work staying in the triceps rather than the "
        "shoulders or chest.",
        "stop": "Stop if the elbow joint itself aches rather than the muscle. To go lighter: lighter dumbbells and a shorter "
        "range at the bottom.",
        "cues": [
            "Arms straight over the shoulders, then tilt the upper arms slightly back toward your head.",
            "Lower the dumbbells beside your head into a deep bend at the elbow; the upper arms stay still.",
            "Straighten the arms back up without the elbows flaring out to the sides.",
        ],
        "note_cue": "Upper arms tilted back, still.",
        "symptoms": {
            "not_feeling_target": {
                "answer": "When the triceps don't seem to work on this lift, the usual cause is the upper arms swinging so the "
                "chest and lats help: keep them tilted slightly back and still, and let only the elbows bend.",
            },
            "elbows_flare": {
                "answer": "Keep the elbows roughly shoulder-width and pointing at the ceiling; if they flare wide as the set "
                "gets hard, the dumbbells are too heavy for the last reps.",
            },
        },
    },
    "rear_delt_fly": {
        "check": "the arms sweep out wide in an arc ('hands to the walls'), not back like a row",
        "feel": "Work at the back of the shoulder; the shoulder blades move a little but don't pinch hard together.",
        "stop": "Stop if you feel a pinch at the front of the shoulder. To go lighter: lighter dumbbells and a shorter arc.",
        "cues": [
            "Chest on the pad, arms long with a soft bend in the elbows.",
            "Sweep the arms out to the sides in a wide arc — think 'hands to the walls'.",
            "Stop when the arms are about in line with your body, pause, and lower under control.",
        ],
        "note_cue": "Hands to the walls.",
        "symptoms": {
            "range": {
                "answer": "You don't need to get your arms behind your back on a rear-delt fly — the rear delts finish their "
                "work when the arms are about in line with your body, and pulling further just hands the load to the "
                "mid-back.",
            },
        },
    },
    "chest_fly": {
        "check": "the elbow angle stays fixed through the arc — if the elbows bend and straighten, it has turned into a press",
        "feel": "A stretch across the chest at the open position and the chest working as the hands come together, with the "
        "front of the shoulder comfortable.",
        "stop": "Stop if the front of the shoulder pinches at the open position. To go lighter: drop the weight and don't " "open as wide.",
        "cues": [
            "Handles at about shoulder height, a small fixed bend in the elbows.",
            "Bring the hands together in a wide arc in front of the lower chest — hug a big tree.",
            "Open slowly to the stretch you can control, the elbow angle unchanged.",
        ],
        "note_cue": "Fixed elbows, hug a tree.",
        "symptoms": {
            "variation": {
                "answer": "There are many good cable-fly setups; the one to use here is handles at about shoulder height, a "
                "small fixed bend in the elbows, hands meeting in front of the lower chest — keep that same setup every "
                "session so the loads compare.",
            },
        },
    },
    "lateral_raise": {
        "check": "lead with the elbows out to the sides and stop at about shoulder height, with the traps staying quiet",
        "feel": "A burn on the side of the shoulder, with the neck and upper traps staying quiet.",
        "stop": "Stop if you feel a pinch at the top of the shoulder; raise only as high as is comfortable. To go lighter: "
        "drop the weight and slow the lowering.",
        "cues": [
            "On the machine, line the shoulder joint up with the pivot; elbows slightly bent and fixed.",
            "Lead with the elbows out to the sides, up to about shoulder height.",
            "Lower over about two seconds without letting the weight touch down.",
        ],
        "note_cue": "Lead with the elbows.",
        "symptoms": {
            "not_feeling_target": {
                "answer": "If you feel it more in the traps or neck than the side of the shoulder, the weight is too heavy: go "
                "lighter, lead with the elbows, and stop at shoulder height.",
            },
        },
    },
    "triceps_pushdown": {
        "check": "the upper arms stay pinned at your sides — only the forearms move",
        "feel": "The back of the upper arm working hard as the arms straighten, the shoulders still.",
        "stop": "Stop if the elbow joint aches rather than the muscle. To go lighter: drop a plate and slow the return.",
        "cues": [
            "Stand close to the cable with a slight forward lean, upper arms pinned at your sides.",
            "Press to straight arms; with a rope, spread the ends apart at the bottom.",
            "Let the forearms come back up to about parallel under control.",
        ],
        "note_cue": "Elbows pinned at your sides.",
        "symptoms": {
            "not_feeling_target": {
                "answer": "If the shoulders or your bodyweight are doing the work, step closer, pin the elbows to your sides "
                "and go lighter until straightening the arms is the hard part.",
            },
        },
    },
    "carry": {
        "check": "walk tall with short, steady steps, the weights not swinging",
        "feel": "Grip, upper back and trunk all working to keep you upright and still.",
        "stop": "Stop when your grip starts to open or your posture breaks; set the weights down with a flat back. To go "
        "lighter: drop the load until you can walk tall the whole way.",
        "cues": [
            "Pick the weights up with a flat back, then stand tall, shoulders down and back.",
            "Short, steady steps; keep the weights from swinging or touching your hips.",
            "Grip hard and keep the shoulders from rolling forward.",
        ],
        "note_cue": "Walk tall, short steps.",
        "symptoms": {},
    },
    "biceps_curl": {
        "check": "the elbows stay at your sides — only the forearms travel, without swinging the torso",
        "feel": "The front of the upper arm doing the work through the whole range, not the lower back.",
        "stop": "Stop if the elbow or wrist joint aches rather than the muscle. To go lighter: drop the weight and slow the " "lowering.",
        "cues": [
            "Stand or sit tall, elbows by your sides.",
            "Curl up without swinging the torso.",
            "Lower all the way to straight arms under control.",
        ],
        "note_cue": "Elbows at your sides, no swing.",
        "symptoms": {},
    },
}


def patterns() -> tuple[str, ...]:
    """Every pattern with answers — the contract test reads it."""
    return tuple(_ANSWERS)


def note_cue_for(title: str) -> str:
    """The short cue the lift's next Hevy note carries after a form note, or "" when the movement has no entry."""
    return str((_ANSWERS.get(pattern_for(title) or "") or {}).get("note_cue") or "")


def _sheet(title: str) -> dict[str, Any] | None:
    from training import form_cue_sheets, selection_cue_sheets

    return form_cue_sheets.sheet_for(title) or selection_cue_sheets.sheet_for(title)


def answer(title: str, note: str) -> dict[str, Any]:
    """The answer to one form note on one movement: {answered, pattern, symptom, answer, cues, feel, stop, note_cue}.

    `answered` is False only when the movement has no entry in the table (the answer then says so, honestly). A pain note
    gets the pain line whatever the movement, and no coaching through it."""
    pid = pattern_for(title)
    symptom = detect_symptom(note)
    entry = _ANSWERS.get(pid or "")
    base: dict[str, Any] = {"pattern": pid, "symptom": symptom, "version": ANSWERS_VERSION, "reviewed": REVIEWED}
    if symptom == "pain":
        return base | {"answered": True, "answer": _PAIN_ANSWER, "cues": [], "feel": "", "stop": "", "note_cue": ""}
    if entry is None:
        sheet = _sheet(title)
        return base | {
            "answered": False,
            "answer": f"The platform has no answer table for {title} yet, so it can't answer this note; your next coach "
            "session takes it up.",
            "cues": list((sheet or {}).get("cues") or [])[:MAX_CUES],
            "feel": str((sheet or {}).get("feels_right") or ""),
            "stop": "",
            "note_cue": "",
        }
    hit = (entry.get("symptoms") or {}).get(symptom)
    if hit:
        text = hit["answer"]
    elif symptom == "general":
        text = f"Your note doesn't name a specific fault, so here is the one check that matters most on this lift: {entry['check']}."
    else:
        text = f"The platform has no specific answer for that on this lift yet; the one check that matters most here: {entry['check']}."
    cues = list((hit or {}).get("cues") or entry["cues"])[:MAX_CUES]
    return base | {
        "answered": True,
        "answer": text,
        "cues": cues,
        "feel": entry["feel"],
        "stop": entry["stop"],
        "note_cue": entry["note_cue"],
    }
