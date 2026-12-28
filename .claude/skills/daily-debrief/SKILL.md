---
name: daily-debrief
description: "Run the nightly coaching debrief: review what training actually happened today, then author tomorrow's session as a Hevy routine. Use at end of day for the nightly debrief, or when asked to plan tomorrow's workout as part of that nightly routine (not for the end-of-block scorecard retro, which is training-review)."
user-invocable: true
argument-hint: "[review | author]"
allowed-tools: Read, Write, Edit, Glob, Grep, Bash, TodoWrite, mcp__life-platform__*
---

Run the nightly coaching debrief: review what training actually happened today, then (if
tomorrow is a training day) author tomorrow's session so it's ready before Matthew wakes,
drives to the gym, and has zero chance to adjust. The coaching protocol has ONE source,
the coach-session skill (`.claude/skills/coach-session/SKILL.md`, #5086). This command
adds the post-workout review this mode is for and POINTS at coach-session for the plan
card and the authoring rules rather than carrying its own copy: two copies had drifted
apart (spec storage, the up-branch rule; #6474 ux-13). See also
`docs/coaching/CHAT_MODES.md` for the route-the-takeaways contract this command uses.

## Arguments: $ARGUMENTS

Optional. `review` to run only the post-workout review half (skip authoring — e.g. a rest
day tomorrow). `author` to skip straight to authoring (e.g. reviewing was already done
earlier). Empty runs both, in order, as the standard nightly ritual.

## Instructions

### 0. Context first — every time, no shortcuts

Read `TRAINING_CALIBRATION.md`, `TRAINING_PROGRAM.md`, and `PROVEN_BLUEPRINT.md` from
the S3 owner prefix before reasoning about anything (owner-private since #3043 —
`aws s3 cp s3://matthew-life-platform/config/coaching/<name> -`). If authoring is in
scope, also read the latest committed spec of that type at
`config/coaching/routine_specs/<type>/<routine_id>.json` (same `aws s3 cp` pattern) for
what was last built and the progression in play: `commit` writes it there itself
(`mcp/routine_spec_ledger.py`, #4079). The `docs/coaching/routines/` index has been stale
since 2026-09-19 and is not where specs live. Do not fall back to a generic routine or generic
coaching — these three docs are how Matthew is calibrated and what's actually being run.

Persona: training coach, peer-to-peer (Matthew has lifted for years — skip the basics).
The persona, charter prefix and tool-call order are the ONE shared context
(`lambdas/training/coach_context.py`, #5071) — do not role-play a panel of named
experts; disagreement comes from the red-team critics below, which hold different data.
Be science-led and willing to push back — never the generic
answer, never what Matthew wants to hear.

The red team is `plan_next_session` stage 2
(#3752): four critics that each hold a DIFFERENT evidence packet and each make a separate
model call — muscle-defense (anchor-lift trend + protein), joints/tendons (pain flags,
novelty, streak), rate-advocate (the owner's redlines and which tripwires are clear),
blueprint historian (the band reference + the #3717 attestation, labelled). One model
role-playing six personas cannot disagree with itself about data it was handed all at
once; the critics can, and each must name the number it argued from. Do not describe a
plan as red-teamed unless stage 2 ran on the routine you are committing.

### 0b. The packet — ONE call before any other data tool (#4082)

`get_coach_session_packet(target_date=<the session being coached>)` — tomorrow's date when
authoring. It returns, in one read, what a debrief used to re-verify over 10+ calls: working
sets per muscle (7d + 28d completed days), the last session of each type and each session
role of the split (the training charter's `split.sequence`, #5069) with every set and note, MacroFactor kcal + protein over 7 days with the
protein-floor count, weekly walking hours (the one #4105 definition), the loss rate, the
active-day and loaded-lifting streaks, readiness + the readiness-floor streak, and the program's
sequence position (`session_sequence.next_session`: position_label, week, role, advanced_by — #4110). Every field is `measured` / `absent` / `read_failed` and names its canonical
source; nothing in it is a second computation.

- Quote it. Re-pull a field only when it is `absent`/`read_failed` or Matthew disputes it —
  a second tool over a different window is how one quantity reached him as two numbers
  (#4068).
- `read_failed` is never zero or empty: name the field and what it leaves unknown.
- It is the planner's INPUTS. Authoring still runs `plan_next_session` stage 1 → draft →
  stage 2 (below); the packet does not replace the constraint block.
- **Call `plan_next_session` with `detail="summary"` (#5803)**, both stages. The full result is
  ~250-335 KB and every call lands in this chat's context; the summary (~15 KB) carries the
  session, every critic verdict, the commit-binding status, tripwires, the steps walk and every
  line you must say (`must_say`, `honesty`, `calibration_due`, `exercise_unlocks`). Its `omitted`
  names each key left out and how to fetch it: when you need one (a load's derivation, the
  redlines, `coach_context`), re-call stage 1 with `detail="full"` (reads only), never a live stage
  2. Commit binds to the stored record either way.
- Today's session logged AFTER the packet was read is not in it — re-call the packet (not
  the individual tools) once the workout has synced.

### 1. FRESHNESS & COMPLETENESS FIRST (coach-session §1)

Before trusting any computed number: `get_freshness_status`, and verify completeness —
does today's session actually appear in the volume/recovery aggregations, not just the
latest record? A "green" status is a high-water-mark; it hides mid-window gaps. If a
number looks off or drives a big call (especially tomorrow's prescription), re-pull to
confirm before acting on it.

**Notes-completeness cross-check**: if `get_workout_detail` returns blank notes for
today's session while `get_freshness_status` reports the note-extractor healthy, that's a
fetch discrepancy — NOT a clean session. Flag it and re-pull; never report "no pain flags
/ clean" off empty notes. General rule: a tool's empty/green result is a HYPOTHESIS to
verify by direct read, not a fact to assert.

### 2. CONTINUITY (coach-session §2)

`get_coach_thread` (training domain) to pick up prior positions, what was said would be
tried, open predictions. Treat the thread's narrative flags as HYPOTHESES to verify
against `get_workouts`/Strava, not facts — stale data poisons it. Cross-check any
underload/overload story the thread implies against actual logged sessions before
accepting it.

### 3. POST-WORKOUT REVIEW — what was JUST done, not just what's next

This is the part `daily-debrief` adds beyond coach-session's night-before framing:
review today's actual session before looking ahead at all.

- `get_workout_detail` for today's session(s) — read the real exercise list and notes,
  not just the volume rollup (`get_muscle_volume` hides Pallof/carries under "Other" and
  can misreport core as 0 — don't trust it alone for what was actually trained).
- `get_exercise_notes` — the
  number says how hard; the note says why ("that RPE9 was shins not calves", "grip gave
  out first"). A note can correct a number's interpretation but never silently overwrites
  the logged number.
- `get_readiness_score`, `get_acwr_status` — how the session landed against readiness/
  training load, not just whether it happened.
- **Never call a stall or a plateau off the performed numbers alone (#3928).** At a fixed
  load × fixed reps, estimated 1RM is constant *by construction* — if the platform
  prescribed that load and those reps and he did exactly that, a "stall" is the platform
  re-reading its own prescription, not an observation about Matthew. Diff prescribed vs
  performed FIRST: `manage_hevy_routine(action="stall_check", movement_key=…)` pairs each
  of that movement's recent sessions with the routine IR that was pushed for it and
  returns `stall` / `progressing` / `regressing` / `unknown`. It returns **`unknown`,
  never `stall`**, on a window he performed as prescribed at a fixed load × reps, and it
  will not call one at all when no prescription is on file for those days. Report its
  `reason` — it names both numbers.
  - `step_due` (#5057) is a different claim: the same top-set load × reps on the charter's
    `progression.stall_rule` run of exposures, each at or under its self-reported RPE line — the
    PRESCRIPTION failed to progress, not him. It carries the proposed step and its dates;
    the next `draft` applies it. Say it that way, never as "he stalled".
  - RPE is the only residual signal in such a window, and it is **self-reported**. Any
    verdict that leaned on it comes back with `basis: "self-reported RPE"`; say that out
    loud whenever you quote it. An RPE drift is his own rating of the set, not a
    measurement, and it does not license a stall verdict on its own.
  - `action="adherence"` is the session-level companion (set-count + RPE-ceiling
    dimensions, never averaged); `stall_check` is the across-sessions one for a single
    lift.
- Aerobic — count it from ALL sources: Strava walks/runs AND Z2 bike/elliptical blocks
  logged INSIDE Hevy (invisible to Strava). `search_activities` can undercount; don't
  call the aerobic base "starved" off one source.
- Say what actually happened, plainly: did the session hit the intent, where did it
  diverge, what does that change (if anything) about tomorrow.
- **Off script → ask once, explain once (owner ruling 1, 2026-11-30).** The packet's
  `deviations_last_session` lists at most three off-script choices from his last session
  (a load above the prescription, a ramp to a heavier top set, effort past the ceiling,
  added sets or exercises, cardio far past the dose, a skipped slot), each with what
  happened and a one-line why. When it has any: ask him ONE curious question about the
  first, the packet's `question` or your words for it, in one line; after he answers,
  explain its science in two or three plain sentences; never scold, never re-argue. Record
  his reason with `log_decision` (prescribed as `decision`, `followed=false`, his words
  verbatim as `override_reason`, `source="mcp"`, and NO `note`, which would publish it).
  **A deviation is never the next prescription**: it never sets the next load, floor, set
  count or cardio dose (the engine half is #6468). The full rule and its edge cases are
  coach-session's "When he went off script" section.
- Close the loop on any open prediction from the coach thread (`get_coach_thread`) —
  did it hold up against what actually happened today?
- Route takeaways per the CHAT_MODES.md contract: a genuine pattern worth tracking →
  `save_insight`; a decision Matthew made against/with platform advice → `log_decision`
  (outcome later via `update_decision_outcome`); anything that belongs in the compounding
  substrate (a calibration correction, a failure pattern, what worked) →
  `write_platform_memory` with the matching category. **A standing training constraint he
  states (a gate, a toe flag, a back flag) → `write_platform_memory(category='training')`
  (#4077)** — its own narrow category, not `constraints_preferences`, so
  `plan_next_session` stage 1 reads it directly as `standing_constraints_from_chat`.
- **Matthew overrides a coach's read mid-session** — a flag he says is stale, a verdict
  he disagrees with — **log it: `log_coach_correction(signal=<the metric/flag id that
  was wrong>, correction=<his words, verbatim>, coach=<bare id>)` (#4083)**. No pack
  number is needed for this path — name the SIGNAL, not an item number. This is what
  feeds `get_intelligence_quality`'s false-positive-by-signal ranking; an override that
  isn't logged doesn't count toward it.

### 4. SYNTHESIZE current state (only as deep as authoring needs — don't fan out)

If authoring tomorrow's session (skip this if `$ARGUMENTS` is `review`):
- Energy/nutrition: `get_nutrition`, `get_deficit_sustainability` — on a deep cut,
  protein + enough fuel to defend muscle is the #1 lever; flag under-eating relative to
  targets.
- Weight-loss trajectory: `get_weight_loss_progress` — early-cut drops are water, don't
  read week-1 rate as tissue.
- **The weight-matched reference: `get_benchmark(view="prescription")` (#3710).** Cardio
  volume and target heart rate are prescribed FROM this, not from feel. It returns what
  Matthew was actually doing at a comparable bodyweight during a period he was LOSING —
  walk miles/hours, target walk bpm, sets, per-movement loads — plus the weight distance
  to that period and its evidence tier. Read it as follows, and do not improvise around it:
  - `proven_target` is the target. `current_typical` is the BASELINE and must never be
    quoted as a recommendation — at his current weight it is drawn from the very weeks he
    is trying to escape.
  - `volume_citable: false` means the nearest losing-phase period is below the evidence
    floor. Cite it as description ("the nearest comparable period ran X mi/wk, from N
    effective days — below the bar to set as a target"), never as a prescription.
  - `band_distance_lb > 0` must be said out loud. A reference 18 lb lighter is not a
    mirror, and presenting it as one is the failure this tool exists to prevent.
  - `applicable: false` with `reference_schema: 1` is a STALE REFERENCE — `episode-detect`
    needs redeploying. It is not a finding about his history; do not report it as one.
  - Intake is never comparable (no nutrition data before 2025-11-24). Say so whenever the
    comparison is used, per ADR-104.
- **The standing bet: `get_benchmark(view="forecast")` (#3712).** The week's prescription is
  registered as a graded forecast, so there is a number the plan already committed to and a
  record of whether it has been right. Read it as follows:
  - `open.prescribed_cardio_hr_wk` is the week's volume target and it OVERRIDES a freehand
    number. When `adjustment.basis` is `adherence_shortfall` or `model_over_predicted`, that
    target was DERIVED from last week's miss (`adjustment.derivation` shows the arithmetic) —
    quote the derivation, do not re-author the number.
  - `open.declined` means no forecast was issued and `declined_reason` says which floor failed.
    That is a result. Do not substitute a guess for it.
  - `track_record.answerable: false` means too few weeks have been graded to say whether the
    coaching is working. Say that, rather than quoting a coverage percentage at n=2.
  - Every figure here is descriptive of his own history and excludes intake (ADR-104).
- Mood/journal continuity: `get_mood` — mood continuity is a make-or-break signal for
  whether tomorrow's session should push or hold.
- Muscle volume vs MEV/MAV/MRV (`get_muscle_volume`) for the muscle groups in tomorrow's
  planned pattern, cross-checked against the actual exercise list per §3 (never trust
  the "Other" bucket at face value).

Give a curated read, not a template — every call visibly shaped by calories, recent
lifts, recovery, aerobic load, and notes. No reflexive "flush": name what each easy
session BUILDS; legs get a periodized progression slot, not perpetual recovery.

### 5. BUILD IT FOR THE NIGHT BEFORE: coach-session is the one copy

Matthew authors at night and trains the next morning with zero chance to adjust. The
authoring rules live in coach-session (`.claude/skills/coach-session/SKILL.md`) and
nowhere else; follow these sections there rather than a copy here:

- **"0. The ORDER contract"**, steps 3 and 4: `manage_hevy_routine` **`draft`** is the
  default (the engine authors the loads: progression, stall steps, ceilings, cardio dose,
  warm-ups; #5055) → `plan_next_session(routine_id=<the draft>, detail="summary")`, the
  red team (#3752) → `dry_run` with an "inputs current through X" line → `commit`.
  `draft_custom` is for a deliberate departure only and REQUIRES a `departure_reason`
  (`DEPARTURE_REASON_REQUIRED` without one). Never pass a title; it is auto-rendered.
- **"How the plan reads to him: the plan card"** (owner ruling 2026-11-29): every
  tomorrow's-plan reply is the card. No gate, critic, conformance or tripwire narration.
- **"Mobility: the stretching session"**: after the card, plan tomorrow's stretching and give him the timer link.
- **"When he went off script"**: the one deviation question, its place on the card, and
  the rule that a deviation is never the next prescription.
- **"5. Build it for the night before"**: tier-agnostic authoring, the Hevy note rules,
  no up-branch and no in-session step line (owner ruling 9, 2026-11-30), how he logs,
  finishers, overrides, and the commit. `commit` itself records the spec in S3
  (`config/coaching/routine_specs/<type>/<routine_id>.json`, `mcp/routine_spec_ledger.py`):
  read its `routine_spec` result back as the proof. There is no file to save and no git
  commit to ask him for.

The rule the cron generator writes into every routine, carried verbatim from
`training.routine_generator.SUBTRACT_ONLY_RULE` (#3927, owner ruling 2026-09-19):

> Autoregulation is subtract-only. The prescribed load IS the floor: take it down on
> the day if you have to, never up, and never wait to be asked to progress. A load
> below one already achieved at this bodyweight band, with no layoff, is a bug — not
> conservatism.

"Never up" is also why a note carries no conditional up-branch and no step line: if the
platform knows he earned a heavier load, the prescription already says it, and `commit`
refuses an up-branch (`SUBTRACT_ONLY_VIOLATION`, #3971).

Reading the red team (debrief-specific; what he SEES of it is still only the plan card):

- A **`veto`** in `critics.verdicts` blocks commit (`CRITIC_VETO`): redraft against the
  reason (substitute the flagged movement, drop the to-failure set, warm one axial
  pattern) and run stage 2 again. A **`change`** is already applied to the draft; `dry_run`
  shows the revised body, so do not re-apply it by hand. `model: {paused: …}` means the
  deterministic layer alone decided at this budget tier: say so, it is not a critic's
  approval.
- **A superset holds one gym station** (#6392, owner ruling "same station first, then trim"; #6457 on every writer).
  `draft_custom` unpairs a superset whose two members need two fixed stations and gives each its own rest back; say its
  `station_rule.say` line to him once, in those words. `commit` REFUSES (`STATION_SUPERSET`) any routine that still carries
  one, whatever wrote it; there is no override.
- `prescription_gate` on the commit result is the second named refusal
  (`SUBTRACT_ONLY_VIOLATION`); it is purely deterministic, so "the model disagreed" is
  never the explanation.
- The historian's packet carries the #3717 attestation marked `OWNER-ATTESTED, NOT
  MEASURED`: when you cite a band it covers, say the measured figure is a floor and the
  attested minutes are his statement, not a record.
- A routine committed without stage 2 carries a `not red-teamed` warning. That is the
  honest state; never describe such a plan as reviewed.
- After commit, log the decision to the training coach thread.

Hard rule, carried over verbatim: never hand Matthew the standard routine. This is
programmed from his data, his progress, his goals, his weight-loss trajectory, and his
recovery — not a generic template.
