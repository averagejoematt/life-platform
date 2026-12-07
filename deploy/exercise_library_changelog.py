"""exercise_library_changelog.py — the change-log lines `deploy/build_exercise_library.py` OWNS (`BUILDER_CHANGE_LOG`).

Extracted from the builder (#5861 FIX4) on the module-size seam (docs/ENGINEERING_STANDARDS.md §2: the builder sat at its 1000-line
ceiling): data only — `build_exercise_library.with_builder_changes` adds each line once and moves `version` to the highest. The
file's own lines are never rewritten.
"""

from __future__ import annotations

# Change-log lines the BUILDER owns: a rule change in this file (not an owner ruling on the file) records itself here, and
# `with_builder_changes` adds each line once and moves `version` to the highest. The file's own lines are never rewritten.
BUILDER_CHANGE_LOG = [
    {
        "version": "0.2.0",
        "date": "2026-11-12",
        "by": "#5857 (owner note 2026-11-12, PROPOSAL for the owner's review with the library)",
        "what": "Tiers grade QUALITY, not evidence: every per-target row's `tier` is S/A/B/C/D, derived by the written rubric "
        "(`quality_rubric`, docs/coaching/EXERCISE_LIBRARY.md) from length_bias, stability, resistance_profile, "
        "skill_complexity and joint_stress; `evidence_confidence` (rct_direct | rct_characteristic | consensus | "
        "none_reviewed) is its own field, and a direct trial moves a row at most one band, recorded with its citation "
        "(`evidence_adjustment`). The A/B/C evidence grade and `evidence_quality` are retired. Attribute rules: a named "
        "machine reads `machine_selectorized` (was `unknown`); the pec deck reads `lengthened` (was `unknown`). Target-label audit (owner-approved on PR #5858): "
        "Hevy's raw muscle label is replaced by the reviewed target for every row in deploy/exercise_library_targets.py, each "
        "with its reason and recorded on the entry as `target.audit`; the shoulder splits into side_delts / rear_delts / "
        "front_delts, shrugs move to traps, and compound or conditioning movements to full_body (no single-muscle tier).",
        "rule": "rubric weights are PROPOSED — owner to confirm; status stays proposed",
    },
    {
        "version": "0.3.0",
        "date": "2026-11-12",
        "by": "#5861 (owner brief 2026-11-12, PROPOSAL for the owner's review with the library)",
        "what": "Five objectives rated separately (`ratings`: hypertrophy per target, strength, functional, conditioning, "
        "mobility; null = not applicable, never forced), each by its own small categorical rubric (`quality_rubric`, rubric "
        "3.0.0) over reviewed `objective_inputs`. Hypertrophy keeps the v2 points as its stimulus profile, capped by load "
        "ceiling, limiter muscle and S criteria (stimulus-to-fatigue, stability, joints); body mass loads a bodyweight "
        "compound, a calisthenics ladder earns the load-step point, and any known glute length scores mid. Every movement "
        "gets a `category` (and `trunk_function` / `functions` where they apply), and a canonical layer (`canonical`, "
        "`variant`, `canonical_families`) consolidates the duplicate pairs and near-identical variants while every key and "
        "template id stays. Reviewed fixes: walking lunge no longer cardio, crossover step-up no longer a fly, cuff rotations "
        "no longer trunk flexion, weighted push-up / pull-up / chin-up free weight like the weighted dip, step-up and push-up "
        "length rules, Pallof press target, rear-delt fly attributes.",
        "rule": "rubric 3.0.0 terms and objective inputs are PROPOSED — owner to confirm; status stays proposed",
    },
    {
        "version": "0.3.1",
        "date": "2026-11-12",
        "by": "#5861 FIX2-DATA (second red team 2026-11-12, PROPOSAL for the owner's review with the library)",
        "what": "Unreviewed is not poor (rubric 3.2.0): an unknown input scores its term's NEUTRAL value (a fully unknown movement "
        "lands at B), never helps reach S (`inputs_known`), and every rating on unreviewed or unknown inputs carries "
        "`provisional: true` (+ `provisional_why`). A reviewed-input pass (deploy/exercise_library_input_review.py) covers every "
        "movement logged on 3+ days in the window, every S/A movement and the red team's named rows (Glute Ham Raise, Shrug "
        "(Machine)); a one-field input override no longer implies a full review. Evidence ordering: an untested form of a "
        "trial-backed movement ties it at best (the machine hip thrust no longer outranks the barbell hip thrust). Cuff, face-pull "
        "and pull-apart work leave loaded mobility (joint capacity, on functional). `programming_settings` carries the "
        "programming lane's owner-pending defaults.",
        "rule": "rubric 3.2.0 and the review pass are PROPOSED — owner to confirm; status stays proposed",
    },
    {
        "version": "0.3.2",
        "date": "2026-11-13",
        "by": "#5861 FIX4 (fourth red team, PROPOSAL for the owner's review with the library)",
        "what": "joint_stress gains knee + hip, a PAIN-MAP class rating (exercise_library_input_review.KNEE_HIP; never the rubric's joint "
        "cost, quality_rubric.RUBRIC_JOINTS); Hevy's built-in band pull-up (56808FD2) added; inputs corrected: landmine presses + trap "
        "pulldown moderate ceiling (S -> A), sleds submaximal (strength A -> B), Pallof rehab_control, ab wheel hypertrophy",
        "rule": "the knee/hip class rule and the input corrections are PROPOSED — owner to confirm; status stays proposed",
    },
    {
        "version": "0.3.3",
        "date": "2026-11-13",
        "by": "#5861 FIX6 (the owner's rulings of 2026-11-13 on the decision register — configuration, not activation)",
        "what": "`programming_settings` carries the owner's ruled values (build_exercise_library.OWNER_RULED_SETTINGS): the shared "
        "75-min cap, the 4-session short week, purposeful cardio only, top set + one back-off with a weekly lead lift, overhead "
        "press 3 sets, no KB hinge under strain, chest + quadriceps priority by stimulus and performance, the advisory loss-rate "
        "ceiling, no symptom warning line. Rubric 3.4.0: the glute stretch term at its top for any known length (ruling 17: the "
        "same S standard as other muscles, no exercise-specific trial required); a provisional rating never reaches S on any "
        "objective (ruling 16).",
        "rule": "rulings are configuration only — status stays proposed until the owner approves the library",
    },
    {
        "version": "0.3.4",
        "date": "2026-11-13",
        "by": "#5861 FIX7 (the sixth red team; owner rulings of 2026-11-13: hard_conditioning_doses = 1, ruling 17 clarified)",
        "what": "Rubric 3.5.0: glute stretch credit only for genuinely lengthened loading, the same standard as every muscle (owner "
        "ruling 2026-11-13) — the barbell hip thrust A by its trial's equivalence with the squat, no glute S; the press family's elbow "
        "(and the barbell bench's wrist) rated by implement; `programming_settings.hard_conditioning_doses` 1 (owner ruling).",
        "rule": "configuration and data only — status stays proposed until the owner approves the library",
    },
    {
        "version": "0.3.5",
        "date": "2026-11-13",
        "by": "#5861 FIX8 (the seventh red team, PROPOSAL for the owner's review with the library)",
        "what": "`programming_settings.abs_direct_sets_per_week` 4 (owner ruling #8, fix round 8): direct ab sets count in the "
        "weekly volume — ~4 challenging DIRECT sets a week (loaded ab work or trunk stabilisation), fewer on a 1-3 morning week, "
        "none added on a strained day; indirect trunk loading from compounds never counts; the week's only direct ab work is never "
        "what the time fit drops.",
        "rule": "an owner-ruled default — configuration only; status stays proposed until the owner approves the library",
    },
    {
        "version": "0.3.6",
        "date": "2026-11-13",
        "by": "#5861 fix round 9 (consolidation, PROPOSAL for the owner's review with the library)",
        "what": "Fix round 9: `programming_settings` reduced to the one live settings table (`training.live_settings.SETTINGS`, 7 "
        "keys, each with its ruling) — the dead alternatives the owner had ruled out are gone; rating bases drop the points "
        "arithmetic (rubric 3.6.0: the basis states each term's categorical input, the tiers and S criteria unchanged).",
        "rule": "configuration and data only — status stays proposed until the owner approves the library",
    },
    {
        "version": "0.3.7",
        "date": "2026-11-13",
        "by": "#5861 fix round 11 (the tenth red team; owner ruling #3 of fix round 8)",
        "what": "`pull_up_band` (Pull Up (Band)) gated behind `bw_pull` + `chain_pull_negative`, the pull-up negative's locked gates "
        "(owner ruling #3: all six bodyweight progressions AND the band pull-up gate stay LOCKED) — it was served ungated in a "
        "garage week. `unknown_input: locked`; it opens only on an approved readiness standard.",
        "rule": "data only — status stays proposed until the owner approves the library",
    },
    {
        "version": "0.3.8",
        "date": "2026-11-14",
        "by": "#5861 fix round 13 (library integrity, owner rulings 2026-11-14)",
        "what": "One integrity pass, enforced at build time (`training.library_integrity`). Fallbacks follow ONE equivalence rule "
        "(same purpose, movement function and stimulus; available, ungated, loggable, suitable) and an empty list is valid. "
        "Readiness chains are acyclic and measurable: the hanging chain is three ordered steps, the pull-up negative's tempo is "
        "owner-confirmed, an unused gate is gone, and the dead hang's and the kettlebell swing's other logged forms carry their "
        "gates. A movement with no Hevy template (or verified canonical mapping) is never selectable; the kettlebell deadlift "
        "left Hevy's Sumo Deadlift template and waits for its own; the hang high pull points at its real template. Availability "
        "carries five evidence states and only owner-confirmed or recently logged equipment is served. Bodyweight gates say "
        "plainly that an unset threshold is locked, and carry the accepted readiness standard. Nothing is unlocked.",
        "rule": "data and build-time validation only — status stays proposed until the owner approves the library",
    },
    {
        "version": "0.3.9",
        "date": "2026-11-14",
        "by": "#5861 fix round 14 (H4; owner rulings 2026-11-14)",
        "what": "The kettlebell swing's readiness path no longer waits on the kettlebell deadlift, a movement the engine does not "
        "serve: `chain_kb_swing` is the barbell deadlift at 3 x 5 or more at RPE <= 8 in 3 sessions across 2 weeks with no pain "
        "flag in 28 days (hinge strength and control), and every swing template also carries the owner's technique "
        "confirmation (`owner_confirmation_skill`). The swing stays locked; nothing is unlocked. A fallback is never rated up "
        "to high on a joint where its movement is below high (owner 2026-11-15: never a worse option for the affected joint): "
        "24 links went, the lists refilled with the next equivalent movement where one exists (18), one list is empty.",
        "rule": "data only — status stays proposed until the owner approves the library",
    },
    {
        "version": "0.4.1",
        "date": "2026-11-15",
        "by": "#6014 (owner ruling 2026-11-15, A and C; the library stays approved)",
        "what": "Equipment the owner confirmed present at home_gym is owner_confirmed and served: the seated row, shoulder press, hip "
        "thrust, hack squat, pullover and triceps machines, the chest-supported T-bar row, the 45-degree back extension and decline "
        "benches, the ab wheel, the Smith machine and the captain's chair (ruling A). The standing calf raise machine is unchanged "
        "(ruling B: owner unsure). The recent-inferred window never starts before the day he began training at home_gym "
        "(`HOME_GYM_SINCE`, May 2026, ruling C): a log from an earlier gym is no evidence a machine is here (no state moves "
        "on today's history). 20 movements become available; fallback lists recompute under the one equivalence rule (79 "
        "movements), since an available movement can now be a fallback. No tier, gate, rating or setting changes. The `_README` "
        "states the header's own status (it still said PROPOSED after the owner's approval; text only).",
        "rule": "data and one window rule, by owner ruling; status stays approved (approved_on unchanged)",
    },
    {
        "version": "0.4.2",
        "date": "2026-11-29",
        "by": "#6379 under the inventory rule of owner rulings 2026-11-11 and 2026-11-14 (a note about the gym overrides the logs): "
        "his own Hevy notes 2026-11-09 and 2026-11-16; owner-confirmable, the library stays approved",
        "what": "The pec deck is `unknown` at home_gym (owner-confirmable): it was served three weeks running and never performed, "
        "and his notes say he is still looking for one. Both movements that need it (Butterfly (Pec Deck), Chest Fly (Machine)) "
        "stop being served until he confirms it; fallback lists recompute under the one equivalence rule. No tier, gate, rating "
        "or setting changes. The three Pallof press rows drop `target_synced_from: shoulders`: the movement catalog now carries the "
        "library's own target for them (#6384), so there is no Hevy label left to sync from; no target moves.",
        "rule": "one evidence state, from his own notes; status stays approved (approved_on unchanged)",
    },
    {
        "version": "0.4.3",
        "date": "2026-12-06",
        "by": "#6014 station pass (owner ruling 2026-12-06, on the gym station rule of his ruling 2026-11-29, #6392); the library "
        "stays approved",
        "what": "Nine dumbbell movements done at a bench name the bench in `equipment` (the triceps kickback, row and kickback, "
        "inverted kickback, both dumbbell pullovers, the elbows-tucked dumbbell bench, the bench front squat, seated shrugs, the "
        "seated wrist curl), so the gym station rule reads a bench as their fixed station and no longer pairs "
        "one with a cable or machine movement: he was served Triceps Kickback (Dumbbell) + Bicep Curl (Cable) as a superset on "
        "2026-11-29 and 2026-12-06 and swapped the kickback for a cable movement both times. Availability and fallback lists "
        "recompute under their own rules. The spider curl is left as it was: he runs it paired with a bench triceps movement at "
        "one bench (2026-11-22), and a second bench token would unpair that. No tier, gate, rating, target or setting changes.",
        "rule": "equipment only, by owner ruling; status stays approved (approved_on unchanged)",
    },
]
