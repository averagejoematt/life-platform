# Hevy routine notes: the standard

**Status:** adopted 2026-10-27 (#5428), with the owner's rulings of 2026-10-27 applied (§0). Amended 2026-10-31 after blind re-grade #2 (draft `40f2c0b5`, panel C+/B−): the load rule (§3.1), the low-energy line, `New` vs a stale PREVIOUS and the held-top reason (§3.2), the pick-load W line (§3.3), carry units (§3.5) and intervals (§3.7), each with a linter rule (§8). Amended again after re-grade #3 (B−): no load rule over a one-set exercise 1 and its effort printed once (§3.1), the held-top reason is the load rule's own step (§3.2), the carry's start load and adjust rule (§3.5), and the intervals' easy talk words and two-way escape (§3.7). Re-grade #4 (B/B+): the load rule reaches a one-set exercise 1's other lifts (§3.1), the held-top reason names its timeline (§3.2), the feeler W row is the start load and its line the result rule (§3.3), the carry's load is on its rows (§3.5), and the interval escape uses the talk words and never drops below the hard level (§3.7). Re-grade #6 (2026-11-08, three live predrafts, panel C+) and the owner's rulings the same night: load-rule line 4 in plain words (§3.1), one layoff line `Same load all sets: ‹gap›.` in place of the three `No jumps` wordings and no W step line on a capped lift (§3.2, §3.8), a barbell or machine compound never asks him to find its load over unloaded rows (§3.3), and intervals at steady + 2 with a clock that names the rep length first and an escape that names the level either way (§3.7, owner ruling 2026-11-08). Amended 2026-11-10 (owner ruling, delegated): a first session back after a long layoff runs at the charter's layoff-return band behind a W row lighter than the work (§3.2, §3.3, lint L14), and a 10+ rep barbell compound climbs two W rows (§3.4, lint L15). Amended 2026-11-29 (#6429): a lift whose pattern the live engine rules familiar is never a layoff return, however old its own PREVIOUS — its stale reason names the variant, not the gap, and L14 reads the composer's `familiar_pattern` record (§3.2, §8). Amended 2026-11-30 (owner ruling, decision 9, #6460; shipped in #6481): the in-session load step is retired on every routine — the session block is two lines (§3.1), a held top-of-range lift and a carry say what moves them session to session (§3.2, §3.5), and the linter names the old wording (L3, L11, §8); R3 keeps its text as the record (§0). Amended 2026-12-10 (owner ruling on #5758): when the day's steps are projected behind, the session block carries ONE walk line after the low-energy line — `Walk: ~‹n› min today to close the step gap.` — its minutes the plan's gap-closing walk, absent on every other day (§3.1, lint L3). **Verified 2026-11-10.**

**The machine half:**
- `lambdas/training/hevy_note_grammar.py` — the words, line shapes and budgets every note producer builds from.
- `lambdas/training/hevy_note_lint.py` — the linter (rules L1–L15, §8), over the compiled wire body. `GRAMMAR_VERSION` 1.9.0, `LINT_VERSION` 1.9.0 since #5758 (the session block's optional walk line, owner ruling 2026-12-10); 1.8.0 was #6460 (the in-session load step retired everywhere; `hevy_note_grammar.is_in_session_step` recognises the old wording); 1.7.0 was #6429 (a familiar-pattern lift is not a layoff return); 1.6.0 was the owner's 2026-11-10 ruling (an easy first session back after a long layoff; a 10+ rep barbell compound climbs two W rows).

**The proof:** `tests/fixtures/hevy_notes_2026_10/a_grade.json` is the newest 10 of the 30 reviewed routines rewritten to this standard. `originals.json` is the same 10 as they were pushed (scrubbed for the public repo). `tests/test_hevy_note_lint_5428.py` holds that:
- every rewritten routine lints clean
- every original fails, with the named drift classes among its problems
- every rule has a mutation control that fires

The review that produced this standard graded the 30 routines published 2026-09-18 → 10-26 **C−** with a four-voice panel (strength coach, physical therapist, conditioning coach, plain-language editor). The same panel graded the rewritten corpus **A**.

**Scope:** every word the platform writes into a routine's **Pinned Routine Note** (`routine.exercises[].notes`, the clipboard-pin icon in the app). His Pinned Exercise Notes and Workout Notes (the plain-page icon) are his. The platform never writes them, and they render directly under ours (`hevy_note_types.py`).

## 0. Owner rulings (2026-10-27)

| # | Ruling | What it means here |
|---|---|---|
| R1 | "remove AF/ecg/and other references, i am no metorprolol" | No AF, ECG, Sinus, cardiology, beta-blocker or medication text on the wire. Cardio stays RPE- and talk-test-led (§3.7). The beta-blocker-era orthostatic cues ("sit up slowly") are retired. |
| R2 | Remove the daily gate | No pre-session check block. |
| R3 | Bigger in-session step | Two load steps (+10 lb) when top reps land at RPE ≤ 7; one step (+5 lb) at RPE 7.5–8.5; once per lift. (Re-grade #2, 2026-10-31: the line said "at RPE 8", so 7.5 and 8.5 — the PREVIOUS on three lifts that day — fell in neither branch; and "pins" read wrong on a dumbbell, where the step is lb per hand, so the line names lb. Re-grade #3: the line is two if/then lines with a unit on every step; a stack's step is its next plate (§5: a stack has no fixed step, and +10 lb on a 50 lb rope is 20 %); the rule heads exercise 1 only when exercise 1 has a later set. Re-grade #4: over a one-set exercise 1 it is addressed to the other lifts, so the session never loses its in-session rule.) The panel added two safeguards: **one step max under 40 lb**, since +10 on a 15 lb raise is +67 %; and the earlier RPE 8 / 7–8 caps **retire to the charter band 8–9**, so RPE 8 is never the top of a band. A capped first exposure (trap bar, crunch) opts out by name: `Same load all sets: ‹gap›.` (re-grade #6: was `No jumps …`). The step is the charter's `progression.gain_rule.step_lb`, so the line moves with it. **RETIRED 2026-11-30 (owner ruling, decision 9, #6460):** the in-session step is off on every routine — the engine's (off since the 2026-11-14 ruling) and the chat's `draft_custom` alike. No routine carries the session block's rule, a lift's "on later sets" reason or a carry's set-2 step; double progression, session to session, is the one load rule (the charter's gain rule, `progression.gain_rule`: the top of the range at or under the effort ceiling on two same-type sessions running, then up; a set he raised above the prescription moves the next load at most one step when it is clean and never when it is a grind, `progression.self_raised_load` — #6483). A held top-of-range lift reads `Same load: all sets to ‹n› reps, then up.` and a carry `Both RPE 7 or less → heavier next time.` (`hevy_note_grammar.is_in_session_step` recognises the old wording; lint L3 on the block, L11 on a lift). The text above is kept as the record of what was retired. |
| R4 | Dumbbell warm-up: one row | One W row on the first dumbbell compound ≥ 50 lb per hand, at about 60 %, rounded to the rack, × 8 (× 5 on a 4–6 top set). Barbell warm-ups as ruled 10-23. |
| R5 | Bookkeeping off Hevy | Protein, rate, badges, streaks and critic verdicts are chat-only. `daily_brief_lambda.py` carries none of them today (verified), so they live in the coach chat until the brief is given them. |
| R6 | Pinned exercise notes are his setup only | The platform never repeats setup (seat, handles, his treadmill default) and never contradicts it silently (§1.5). |
| R7 | (~04:50Z) "yes add it back - also i think we can remove the whole chest pain, diziness and things like that line - i know this stuff" | **The safety line is removed.** No chest-pain / dizziness / 911 line anywhere on the wire. **The low-energy option is back** as one line on exercise 1: `Low energy → first 2 lifts + easy cardio.` — or, when the session's only cardio is a hard kind (intervals, tempo, hills), `Low energy → first 2 lifts + cardio, no hard efforts.` (re-grade #2: the line promised easy cardio the session did not have). The session block is the session line and that line (§3.1; the load rule retired 2026-11-30, R3). |
| R8 | (~04:50Z) "when i meant warm up, i meant if it would recommend resistance band or body stretch before warm up, but if overkill skip" | **Warm-up text is at most one prep-movement cue per compound family**, from the existing #5049 table (`warmup_sets.WARMUP_MOVEMENT_CUES`): band pull-aparts before bench, hip hinges before a hinge, ankle and hip mobility before a squat. No general warm-up block. |
| — | Watch reminder (ruled 10-26) | `After: end watch cardio, restart Hevy.` on a cardio block that a Hevy block follows. |

## 1. Six principles

1. **Never restate the set rows.** Hevy shows, per row, the prescribed load × reps and the PREVIOUS column (e.g. "110lbs x 10 @ 8 rpe"). The note carries only what a row can't: the effort, a reason and a cue.
2. **Effort comes first.** Line 1 of every lift note is the RPE.
3. **One vocabulary.**
   - RPE for effort.
   - lb, with "per hand" on any dumbbell load the text has to name.
   - "min" on every clock time.
   - Fixed talk-test words per effort.
4. **Hevy is for the set; the chat is for the story.** Provenance, verdicts and bookkeeping are stored on the routine and never reach the wire.
5. **His notes sit under ours.** Ours never carries setup. When a prescribed dose departs from his usual, the note says `today`. It never contradicts him silently.
6. **Short is the budget.** Hevy shows notes in full, so every line is scroll. Exercise 1's set rows stay on the first phone screen. A note is never truncated to fit: if it's over budget, it fails the check and gets rewritten.

## 2. Where everything goes

| Content | Home |
|---|---|
| Sets, reps, load, W rows, rest, duration, superset | Native rows. Never repeated in the note |
| Last performance | Hevy's PREVIOUS column |
| Session line, low-energy line, the walk line when steps are behind | Head of exercise 1's note, then a blank line, then its own note |
| Effort, one reason, one cue | That exercise's note |
| Cardio level, ride-clock rule, effort, watch step | The cardio note |
| Setup | His pinned exercise note |
| Verdicts, provenance, streak, bookkeeping | Stored routine, the dry-run and the coach chat. One plain clause goes on an exercise when a critic **changed** a row |

## 3. Note types

**Notation:**
- `‹›` marks a value.
- `·` separates fields.
- `→` means "then do".
- `–` marks ranges.

### 3.1 Session block (head of exercise 1)

```
‹Day› · RPE ‹a–b› on big lifts
Low energy → first 2 lifts + easy cardio.
[Walk: ~‹n› min today to close the step gap.]      only when the day's steps are projected behind
```

- **Line 1, the session line** (`hevy_note_grammar.session_line`):
  - `‹Day›` is one of Upper volume · Upper heavy · Lower volume · Lower heavy · Shoulders + arms · Full body · Minimum · Travel.
  - The RPE is the compounds' band.
  - ≤ 60 characters.
- **Line 2, the low-energy line (R7):** the one branch the note carries. `Low energy → first 2 lifts + easy cardio.`, or `Low energy → first 2 lifts + cardio, no hard efforts.` when every cardio block of the session is a hard kind (`hevy_note_grammar.low_energy_line`; lint L3).
- **Line 3, the walk line (owner ruling 2026-12-10, #5758; overrides the 11-30 retirement of a step line for this case):** `Walk: ~‹n› min today to close the step gap.` (`hevy_note_grammar.walk_line`). One line, and only one. ‹n› is the plan's gap-closing walk (`training.step_gap_walk`: the steps ramp's target against the projection from same-kind days, sized by the evening nudge's one rule), never a number of the note's own; the goal, the projection and the floor stay on the stored routine (`inputs_snapshot.critics.steps_walk`, which records the line or why it was withheld under `hevy_note`) and the plan card. **Present only** when that offer's state is `walk`. **Absent** on an on-track or unknown day, when the steps ramp is held for a lower-leg cause (`strain_flag:` / `standing_constraint:`) or by the owner's deload record (`deload_record:`), and on a sick day logged for the day (`step_gap_walk.hevy_note`). Stage 2 places it (`session_block.sync_walk`, from `plan_stage2_run._Run.record`), the one step the nightly pre-draft and a chat draft both run before commit; a re-run replaces it, never stacks it, and takes it off when the day is no longer behind. It is not a gate or a reason: no narration of how it was sized. Lint L3.
- **No load rule (R3 retired, owner ruling 2026-11-30, decision 9, #6460).** Lines 3–4 — `Top reps at RPE 7 or less → +10 lb on later sets; 7.5–8.5 → +5 lb.` and `Dumbbells under 40 lb or a machine: next step only. One load change per lift.` (or their `Other lifts:` form over a one-set exercise 1) — are gone from every routine, on every path: the engine's draft and the chat's `draft_custom` write the same two-line block (`session_block.render`, `hevy_note_grammar.rule_lines` is empty in every mode). Load moves session to session by double progression; what moves a held lift is its own reason line (§3.2), never an in-session step. The old wording is still recognised (`hevy_note_grammar.is_in_session_step`) so a stored note is re-placed clean and the linter names it (L3 on the block, L11 on a lift).
- **Exercise 1's effort is printed once.** When its own line 1 would repeat the session line's band (`RPE 8–9`), it is dropped; a different effort (a capped `RPE 7`, `last set RPE 9–10`) stays (lint L6).
- **No safety line (R7).** The block carries no medical or warning-sign text.
- **Who writes it:** `routine_title.format_why_note` returns the block for every program role, and for a chat draft whose first note line is a session line. The compiler places it, then a blank line, then exercise 1's own note.
- **Budget:** ≤ 7 phone lines (`SESSION_BLOCK_MAX_LINES`, unchanged); measured: two note lines, 3 phone lines, since the low-energy line wraps at 40 characters (7 with the retired load rule); 5 with the walk line (two phone lines), still inside the room the retired rule left. Exercise 1's own note keeps the room it had beside the retired rule (3 phone lines, `lift_note._ex1_room`), so retiring the rule moved no composed note; widening it is a separate §7 decision. Exercise 1 total stays ≤ 11 (§7).

### 3.2 Lift (compound or isolation)

```
RPE ‹a–b›[, last set RPE ‹c–d›]        line 1, always
‹one reason›                            optional, only when it changes what he does
‹one cue›                               optional (§4), first exercise of a family only
If taken: ‹X›, then ‹Y›.                 the fallback line, when it fits (below)
```

**The fallback line (owner ruling 2026-11-11, #5771).** Every lift names its ranked same-stimulus fallback, so a missing or taken item is a swap, not a hole: `If taken: Lateral Raise (Machine), then Lateral Raise (Cable).` — at most two Hevy titles, best first, always the LAST line (`hevy_note_grammar.fallback_line`). It is not a reason (it never takes the reason slot) and not a cue (lint L8 never counts it as one).
- **Where the names come from** (`selection_engine.note_fallbacks`): an accessory slot's selection (its next eligible candidates, equipment-disjoint first); any other lift, an anchor included, its exercise-library entry's ranked fallbacks, kept only when each is usable today and keeps the lift's volume signature — an anchor whose fallbacks would all move the week's counts carries no line. Equipment the gym does not have (the inventory, or a learned "gym doesn't have X" note) is never named; contention ("X was taken", "no bench free") never removes a name. A lift served elsewhere in the session is not a fallback. Location is `home_gym`; the gym is never named.
- **On the wire only once the library is approved.** While it is `proposed` the names are recorded on `inputs_snapshot["note_fallbacks"]` (`render: false`) and the note is unchanged.
- **Priority when the budget (§7) is short:** the optional prep clause goes first; then the fallback line, two names to one, then gone; then an anchor's sheet cue. The family breathing / bracing cue never goes (§6.1). Same order when a critic clause overflows the note later (`session_block._fit`). A carry keeps its own four-line note (§3.5) and carries no fallback line.

**Reasons:**
- `Lighter: chase 12.`
- `Heavier: 15 reps was RPE 7.`
- `Heavier: 6 reps is a pass.`
- `Volume day: chase 12.`
- `Now aiming 10–12: 8s were RPE 8 three times.`
- `Same load: aim to leave one more rep.` (PREVIOUS ran to RPE 10 at this load and today's band is 8–9 — owner ruling 2026-10-30, #5428; `lift_note._same_load_after_a_grind`)
- `Same load: all sets to 15 reps, then up.` (held at PREVIOUS, which reached the top of the range at RPE ≤ 8.5: what moves it, session to session, in double progression's words, whatever the implement — `lift_note._held_at_top`, `hevy_note_grammar.held_top_line`; on a one-set lift `Same load: 15 reps again → +5 lb next session.` The live engine's own held reasons read the same way, e.g. `Same load: 15 reps at RPE 8 or less two sessions running, then up.` when one session has topped the range and the step waits for a second — `live_load.twice_clause`, #6483. Re-grades #3/#4 wrote this reason as the load rule on set 1, `Set 1: 15 reps at RPE 8.5 or less → next plate on later sets.`; retired 2026-11-30 with every in-session step, R3)
- `One set: 10 reps at RPE 9 or less two sessions running → +5 lb per hand.` (a one-set exercise 1 with no other reason: the gain rule's next-session step)
- `Lighter: first time in 2 years.` (a stale PREVIOUS, §3.3, more than one step from the row — re-grade #2)
- `Lighter: a move you train, on dumbbells.` (#6429: the same stale PREVIOUS on a lift whose PATTERN the live engine rules familiar — `live_load.familiar_keys`, a pattern logged in the last `familiar_days` — so it is not a layoff return and the reason names the variant, never the gap; `hevy_note_grammar.familiar_reason_line`. The 11-30 Chest Fly (Dumbbell), its own last session years back while he trains machine, cable and pectoral flys weekly, read `Lighter: first time in 3 years.` over the pick-load form and lint L14 flagged it)
- `Set 1 over RPE 9 → sets 2–3 at 195 lb.` (the only place a load appears; a threshold follows its band)
- `Same load all sets: first time in 19 weeks.` / `Same load all sets: 2nd session back after 5 weeks off.` / `Same load all sets: back after a break.` / `Same load all sets: new lift.` (a capped lift holds its load, and its line 1 is the cap's `RPE 7` — on a FIRST session back after a long layoff the charter's layoff-return band, `RPE 6–7`, owner ruling 2026-11-10). **One grammar** (re-grade #6, 2026-11-08, 3 of 4 voices: the line was worded three ways, `No jumps: 2 sets today, session 2 back.` / `No jumps today: session 2 back after a break.` / `No jumps: first time in 14 months.`, and "No jumps" next to a split squat read as a movement instruction): `Same load all sets: ‹gap›.`, where ‹gap› is `first time in ‹gap›` on exposure 1, `‹nth› session back after ‹gap› off` on a later exposure, `back after a break` when the gap is unknown, and `new lift` for a first-exposure gate on a lift never logged. Never a set count (the rows show it) and never a bare session ordinal (`hevy_note_grammar.layoff_line`, `LAYOFF_RE`; lint L1 refuses `No jumps`, L4 any other layoff wording).
- `New: replaces Calf Press (Machine).` (a rotated accessory, only when it is new to him: NO PREVIOUS at all. Hevy shows any PREVIOUS beside the row, however old; re-grade #2 read `New` over a 2024 PREVIOUS of 65 lb × 10 and a 35 lb row.)
- a critic clause (§3.8)

**Rules for reasons:**
- **A capped exposure** is one something capped: a critic's layoff set cap (§3.8), a first-exposure gate (trap bar, crunch), or the ramp's OD1 exposure cap where the engine set one on a ramped lift (`layoff_tiers.exposure_caps`). **A first session back after a long layoff is easy** (owner ruling 2026-11-10, charter 1.41.0 `effort_ceilings.layoff_return_rpe`; it supersedes the 2026-10-30 "no blanket layoff cap" for that first session only). "Long" is the layoff ladder's long line, `layoff_tiers.is_long_layoff` (90 days or more since his last session of the movement — owner ruling 2026-12-02, #6502, charter `layoff_ladder.long_ramp_from_days`); the session is the ramp's exposure 1, or — where the ramp set no cap — a PREVIOUS older than that line (`lift_note.is_layoff_return`). Its note is `RPE 6–7` (no last-set target) then the one layoff line (`Same load all sets: first time in ‹gap›.`: its load holds), and its rows carry ONE W row at half the work (`warmup_sets.layoff_warmup`, 50 % × 8 on the 5-lb step) — never the pick-load feeler at the work. A warmed compound already climbs below its work and gets no extra row. The 11-11 torso rotation (2 years off) read `RPE 8–9, last set RPE 9–10` with its W row at the working 100 lb. Exposures 2–3 keep the cap's `RPE 7`; a lift never logged is new, not a return (the pick-load form, §3.3). Lint L14. Otherwise a capped lift's note is `RPE 7`, then its layoff line. **A capped lift holds its load, so it never carries the W step line** (re-grade #6, 4 of 4 voices: the 11-06 standing calf raise read `No jumps: 3 sets today, 18 months off.` then `W at RPE 5 or less → one step, no more.`, one line saying hold and the next saying add). A feeler W row already on a stale lift stays, at the start load, as a warm-up at that load; its step line leaves (`session_block.add_capped_reason`; lint L4).
- **Every working row more than one step from PREVIOUS gets a reason.** The engine derives the Heavier / Lighter / Volume-day word from PREVIOUS, his last performed load on that template (`hevy_note_grammar.delta_word`; the draft writes PREVIOUS to `inputs_snapshot["previous_loads"]`).
- **A held load whose PREVIOUS reached the top of its range at RPE ≤ 8.5 gets a reason** (re-grade #2, 2026-10-31). Without it the row reads as "never progresses" (60 × 15 @ 8.5 held at 60). **One timeline** (re-grades #3 and #4; since 2026-11-30, #6460, the session-to-session one): the reason says what moves the load and when — `Same load: all sets to ‹n› reps, then up.` on a multi-set lift, the gain rule's next-session step on a one-set lift. Re-grades #3/#4 made it the in-session load rule on set 1 ("on later sets", today); that step is retired (R3) and the linter names it (L11). A reason over such a PREVIOUS that leaves its timeline open (`Same load: hit 15 again to move it up.`) fails (lint L4, `HELD_TOP_RE`).
- **A stale PREVIOUS still shows in Hevy.** A row more than one step from it gets a reason, never `New:` (lint L4). With rows that carry a load that reason is now the layoff line above (a stale PREVIOUS is past the OD1 line, so the lift is a first session back); `Lighter: first time in ‹gap›.` remains only over unloaded rows.
- **One exception inside a step (owner ruling 2026-10-30, #5428): the same load as a PREVIOUS that ran to RPE 10 gets `Same load: aim to leave one more rep.`** Two of the four 10-30 graders read a bare same-load row after a grind as a copy of the grind; the reason says the intent is a lower effort at the same load. A re-entry lift keeps its layoff clause instead (§6.3). (The same day the owner declined a blanket layoff cap; his 2026-11-10 ruling eases the FIRST session back after a long layoff only — the rule above.)
- A reason never repeats a number the rows already show.

**The RPE calibration line (owner ruling 2026-11-11, #5797; charter `calibration.rpe`).** On every third exposure of a non-barbell eligible lift (lat pulldown, one-arm DB row, the machine presses), the note gains one last line: `Last set to first slow rep; RPE = guess.` It is not a reason (it never explains a load) and it never says failure: the set stops at the first rep whose speed visibly drops (his standing no-grinding rule, 2026-10-10). The Hevy set's RPE field holds his prediction for the row's top rep; its reps hold what he did. Never on a barbell, a deload week, a red day, a capped or first-back exposure, a lift with no PREVIOUS, or a one-set lift; a note with no room for it under §7's budget defers it (`training.rpe_calibration`).

### 3.3 Pick-load (no history, or stale history)

Used when there is no logged load, or the newest one is over 180 days old or from a bodyweight more than 20 lb away. The engine's start load goes on the working rows, after a no-load **feeler W row of 8**. Owner ruling 2026-11-10: a lift whose stale PREVIOUS is on file and whose rows carry a load is a first session back after a long layoff (§3.2) — its W row is half the work and the W step line is not written; the feeler form below stays for a lift never logged, and for unloaded rows.

```
RPE ‹a–b›[, last set RPE ‹c–d›]
[‹one reason›]                              a stale PREVIOUS more than a step away, or New (no PREVIOUS)
W at RPE 5 or less → one step, no more.       the feeler W row is AT the start load; this is its result rule
```

- **The feeler W row is the start load** (8 reps at the working rows' load) and the W line is its result rule: `W at RPE 5 or less → one step, no more.` — §5's step for the implement (a stack's next plate), and **that step is the lift's one load change today: no second step after it** (re-grade #5: "→ next plate" alone left a double step open on a lift last done years ago). Re-grade #4: a "— lb" W row under "test the load." had nothing to act on. RPE 5 is the top of the talk table's full-sentences row: a start that easy is a step light. One phone line. `W set: up to 8 easy reps, find the load.` stays only where the rows carry no load (a chat draft). This is not an effort cap: the band and last-set target are unchanged (lint L4, L5).
- **A barbell or machine compound never goes out with no load on any row** (re-grade #6, 4 of 4 voices: the 11-06 Romanian deadlift (barbell) asked him to `find the load` at RPE 8–9 after heavy squats). The engine's start load comes from his history on that template (`routine_generator.prescription_floor`, the v0.3 ramp); with no session on file the floor is `no_history` and there is no basis for a load, and the platform does not invent one. Lint L4 fails the note instead, so the draft is flagged for a coach to choose the lift or the load. (The 11-06 case: on 2026-11-01 the owner relabelled every Romanian deadlift he had logged to Deadlift (Barbell), because those pulls were conventional; the RDL template has no rows left and a true RDL is a new movement. `program_structure.py` still names the RDL as the Lower-heavy moderate hinge, held for the stabilization window.)

### 3.4 Warm-up

- W rows climb, are rounded to 5 lb, sit below the work, and are never restated in the note.
- **Text: at most one prep-movement cue (R8)**, on the first compound of its family, from the #5049 table:
  - bench: `Band pull-aparts first.`
  - hinge: `Hip hinges first.`
  - squat: `Ankles + hips first.`
- No general warm-up block, no "then the ramp sets".
- Barbell: as owner-ruled 10-23, and (owner ruling 2026-11-10) a later barbell compound prescribed at 10+ reps (a working rep range whose top is 10 or more) climbs two rows, 50 % × 8 then 70 % × 5, not the single 70 % row: the 11-11 volume squat (225 × 8–12) sat behind one 160 × 5 because the RDL ahead of it took the session's first climb. Lint L15. Dumbbell: R4.
- A first session back after a long layoff: one W row at half the work (§3.2, lint L14).

### 3.5 Carry

```
RPE ‹a–b› · ‹n› lb per hand to start        his last carry load, also ON the rows (else: · pick the load per hand)
Tall, ribs down, bells off your legs.
Both RPE 7 or less → heavier next time.
Steps go in the yards box.
```

- **The start is his last carry**, per hand, and it goes **on the rows** (re-grade #4: in the note alone, the logged set recorded no load and the next PREVIOUS came back empty). His 2026-10-25 Farmers Walk logged 120 lb as the total of both hands; the catalog's dated convention (#5373) makes every carry from 2026-10-27 per hand, so the row carries 60 — what he types now — and the note says "60 lb per hand". A carry has no reps, so the weighted history skips it; `exercise_history` keeps it under its own `carry:‹template›` key. **The adjust rule is session to session, with one threshold** (owner ruling 2026-11-30, decision 9, #6460): `Both RPE 7 or less → heavier next time.` (`hevy_note_grammar.CARRY_NEXT_LINE`) — both sets at RPE ≤ 7 and he takes a heavier pair next session, which his log then carries into the next note's start load; anything harder stays. One line, so the note keeps its 4-line budget, and every carry carries it (lint L4). Re-grade #3's in-session form, `Set 1 at RPE 7 or less: +10 lb per hand.` for set 2, is retired with every in-session step (R3; lint L11 names it).

- Hevy's `Farmers Walk`, with the step count in the distance box.
- Load per hand from 10-27 (#5373).
- **The row is a step count, not metres** (re-grade #2). The routine writes the step count as the set's distance number, and his yards box shows that number as written: Hevy passes the number through unconverted (#5373). His own logged carries read back as whole numbers (50, 60, 60 on 2026-10-25); a yards-to-metres conversion would have stored 45.72. So a carry row is a whole number, every rendering of it says steps, and the note names no metres (lint L11).

### 3.6 Mobility

Optional: one cue at most, ≤ 2 phone lines. The default is no note, because the row shows the minutes.

### 3.7 Cardio

```
‹Machine› · ‹levels› · [hard ]RPE ‹a[–b]› (‹talk words›)     line 1
⌚ ride clock: ‹rule›                                          tempo / hills / intervals
As rep 1 ends: full sentences → reps at L‹hard + 1›; can't talk → reps at L‹hard − 1›.     intervals: the escape
‹one why›                                                     optional, a route choice only
After: end watch cardio, restart Hevy.                        when a Hevy block follows
```

- **The ⌚ line** reads `⌚ ride clock:` on a bike, elliptical or rower, and `⌚ walk clock:` on the treadmill. It is the same watch clock.
- **No minutes** (the row shows them). **No speed on a bike, elliptical or rower** (an output under the iPad).
- **Talk words:**

  | Talk words | RPE |
  |---|---|
  | full sentences | 4–5 |
  | short phrases | 6–7 |
  | a few words | 8 |

  - RPE and the talk test lead.
  - **The RPE on line 1 sits inside its talk words' row.** A menu band that straddles two rows is clipped to the row its talk test names. Hills 5–7 with "short phrases on the climbs" print `RPE 6–7 (short phrases)`; the incline walk 4–6 with "full sentences" prints `RPE 4–5 (full sentences)`. Lint L3.
  - **No HR target** until his zones are re-baselined after the 10-10 episode and the medication change. The platform's 120 / 105 bpm walking numbers date from 2026-09-30, before both. Once re-baselined, an HR may appear as a **secondary** check, never the lead target.
- **The clock rule:**
  - Read off the ride's own clock from 0, in whole minutes.
  - `min` on every time.
  - ≤ 3 levels, counting every level a ladder climbs through (`L11 → L15` is five). A bike hill is steady + 2. A treadmill hill climbs grades, 1% a step, and grades are not levels.
  - The ⌚ line is ≤ 110 characters.
  - Examples:
    - tempo: `⌚ ride clock: at min 5 and 15, full sentences → one level up, a few words → one down`
    - intervals: `⌚ ride clock: 2 min at L13 from min 6, 10, 14, 18, 22; else L11 (full sentences)` then its own line `As rep 1 ends: full sentences → reps at L14; can't talk → reps at L12.` Line 1 is `Recumbent · L11/L13 · hard RPE 8 (a few words)`. With the After line that is 7 phone lines on a 30-min ride; a ride whose five start minutes all have two digits (40 min) takes the clock to three, so the interval budget is 8 (§7). Re-grade #6: `L12 2 min at min 6` set two numbers side by side; the rep length now comes first and the level is named as one.
- **Intervals** (re-grade #2, 2026-10-31):
  - Every minute that is not a hard rep — the warm-up, the recoveries, the cool-down — is at his steady level (`else L11`), **with its talk words** (re-grade #3: they had none). The old example said `L10 between`, one under his steady L11, and named no level for min 0–6 or after min 24.
  - The talk check lands **as rep 1 ends**, not at a bare minute (min 8 was both the end of rep 1 and the start of the easy minutes).
  - **The escape uses the talk words** (re-grade #4). "A few words" is the target (line 1). Full sentences as rep 1 ends (too easy) → the reps one level up. Can't talk (too hard) → the reps one level down, which is still over his steady level: the old `none → L11` used a word the table does not have and dropped the reps to the recovery level, cancelling the intervals. Re-grade #6 (3 of 4 voices): `can't talk → 1 min at L12` could not be parsed mid-rep (L12 was already the rep level); each branch now names the level the reps move to. With hard = steady + 2 the can't-talk level is the old hard level (L12), so the escape still never drops below what the intervals were before the ruling.
  - The low-energy line on a session whose only cardio is intervals promises no easy cardio (§3.1).
  - Lint L9.
    - hills: `⌚ ride clock: 6% to min 6 · +1% every 2 min from min 6 to 14 · 10% to the end`
- **Levels come from his log:**
  - easy = his logged steady level (L11 today)
  - tempo = steady + 1
  - intervals: steady before, between and after the reps; **hard = steady + 2** (owner ruling 2026-11-08 on re-grade #6: steady + 1 was the L12 his tempo rides hold for 30 min at RPE 6–7; `hevy_note_grammar.INTERVAL_HARD_STEP`, not a charter number); the escape one level either way
  - hills start no steeper than his steepest logged grade
- **Treadmill:** speed and grade are settings, so they are prescribed. The note says `today` when they differ from his usual (his own "3.3 / 1.5 incline"), e.g. `Treadmill · today 3.0 mph, 6% → 10% · RPE 4–5 (full sentences)`.

### 3.8 Critic changes, minimum / travel, tests

- **A critic that changed a row** gets one plain clause, e.g. `2 sets today: first incline in 5 weeks.` Its set count is checked against the rows. Unchanged verdicts never reach the wire.
  - **A layoff clause always carries its reason** (§6.3): the gap from the verdict, else from PREVIOUS's date, else `back after a break`. It is never a bare `3 sets today.`
  - **A set cap on a capped exposure** (a gap of 90 days or more — the layoff ladder's long line — or unknown) takes the capped treatment: line 1 becomes `RPE 7`, and the clause is the lift's one layoff line, `Same load all sets: first time in 19 weeks.` — no set count (the rows show it), and the composer's own layoff line when it has one, so the two never disagree. The W step line leaves (§3.2); the family cue still fits.
  - The clause takes the lift's one reason slot (§3.2): a computed reason already there (`New: replaces …`, `Heavier: …`) gives way and stays on the stored record. A layoff line and an earlier critic clause keep their lines.
- **Minimum / travel:** the session line's `‹Day›`, then each lift as in §3.2.
- **Fitness test:** line 1 is `Test · ‹protocol›`, then the charter's protocol, one sentence per line, words unchanged (`fitness_tests.test_note`). There's no effort grammar, because the protocol is the effort (the bike test is "at RPE 6"). The cardio composer never writes over a test block. Lint: every line within the 120-character limit, and at most `TEST_MAX_LINES` (6) phone lines. That limit was chosen by the platform to fit the longest charter protocol (the assisted pull-up). A longer protocol gets shortened in the charter, never cut on the wire (#5428, 2026-11-08: the 11-01 and 11-07 predrafts linted the test blocks as lifts, and the six-minute walk went out as an incline menu dose).

## 4. Cue table (first exercise of each family per session)

| Family | Cue |
|---|---|
| Lying, seated or overhead press | `Breathe out on the press.` |
| Squat | `Brace each rep, breathe between reps.` |
| Hinge (RDL, trap bar) | `Brace; breathe out on the way up.` |
| Leg press / sled | `As deep as your hips stay on the pad.` |
| Calf press | `Full stretch at the bottom; knees soft.` |
| Row / pull | `Breathe out on the pull.` |
| Lying extension | `Elbows still.` |
| Crunch | `Breathe out on the crunch.` |
| Carry | `Tall, ribs down, bells off your legs.` |

Chat-era technique cues ("Elbows to hips, no lean-back", "Pause at the top for one count") count as the cue. A cue from the wrong family fails the check. The table is `hevy_note_grammar.FAMILY_CUES`.

**Anchor sheet cue (owner ruling 2026-11-11, #5779 D8; #5817).** Four lifts carry ONE still-visible technique cue from their cue sheet (`form_cue_sheets.anchor_note_cue`), rendered whether or not he films and whether or not he has approved the sheet yet (`reviewed: False` until he does):

| Lift | Sheet cue |
|---|---|
| Bench Press (Barbell) | `Stack wrists.` |
| Squat (Barbell) | `Knees track the toes.` |
| Deadlift (Barbell) | `Bar over mid-foot.` |
| Dumbbell Row (one-arm) | `Elbow to hip.` |

It sits on the cue line between the prep clause and the family cue (`Hip hinges first. Bar over mid-foot. Brace; breathe out on the way up.`). It outranks the prep clause and never displaces the family breathing cue (§6.1): the line is `prep + sheet + family` when that fits the budget (§7), else `sheet + family`, else the family cue's own forms; a critic clause that overflows drops the prep, then the sheet cue (`session_block._fit`). An anchor after its family's first exercise carries the sheet cue alone. An author's own cue (`draft_custom`) takes the slot instead. Every other movement's note is unchanged; the barbell bent-over row has no sheet because no program role serves it.

## 5. Vocabulary, numbers and units

- **Effort:** `RPE ‹n›`, `RPE ‹a–b›`, `last set RPE ‹c–d›`. Never RIR, "in the tank" or "leave N".
- **Units:**
  - lb only.
  - `per hand` after any dumbbell or carry load the text names. A delta after Up/Down is not a load.
  - `@` only before a load.
- **Row rounding:**

  | Implement | Step |
  |---|---|
  | Barbell | 5 lb |
  | Dumbbell | 5 lb at ≥ 50, 2.5 lb below |
  | Plate machine | 5 lb |
  | Stack / cable | a value he has logged on that machine |

  Round to the nearest step; ties go down. That includes a load carried forward from his log: a floor raise to a logged 44 lb dumbbell is 45 (`load_progression.round_to_implement`, barbell and dumbbell only).
- **Banned on the wire** (linter L1, `hevy_note_grammar.BANNED`):
  - **Engine and process:** issue numbers, version ids, §, critic / red team / charter / engine / platform / tripwire.
  - **Load-model words:** floor, ramp, anchor, band, e1RM.
  - **Code and rule jargon:** code identifiers, "standing-constraint", "subtract-only", "never up", "is a bug".
  - **Effort and units:** RIR / "in the tank", kg.
  - **Tiers and verdicts:** tier emoji, Whoop tiers, APPROVE / FLAG / CHANGE: / applied:.
  - **Voice:** third person, "as written", "Optional if …", "…".
  - **Bookkeeping:** protein, lb/wk, calories, badges, weigh-ins.
  - **Medical and gate text (R1):** citations, AF / ECG / Sinus / cardiology / beta-blocker / metoprolol / retake.
- **Symbols:** `·`, `→`, `–`, `~`, and `⌚` on the clock line only.

## 6. Safety facts that must never be dropped

1. **The breathing / bracing cue (§4)** on the first exercise of each family present.
2. **RPE + talk words on every cardio line 1.** No HR as the lead target.
3. **A critic's safety change** (a set cap after a layoff, a swap for a joint flag) keeps its clause.
4. **A route chosen for an injury** keeps its one-line why (e.g. `Bike, not treadmill: rest the feet.`).

(The generic warning-sign line that stood first here was removed by R7.)

## 7. Length budgets (phone lines at a conservative 40 characters)

| Note | Budget | A-grade corpus | Originals |
|---|---|---|---|
| Session block | ≤ 7 lines | 3 lines (76–93 characters; 7 lines, about 200 characters, before the load rule retired 2026-11-30) | 1,395–2,219 characters with the critics' block |
| Exercise 1 total | ≤ 11 lines | ≤ 11 | 25–60 lines |
| Lift note | ≤ 4 lines | ≤ 4 | 64 / 532 characters (median / max, compounds) |
| Cardio note | ≤ 6 lines (an interval ride ≤ 8: its escape line, re-grade #4, and a clock that names the rep length first, re-grade #6), ≤ 240 characters, line 1 ≤ 80, ⌚ ≤ 110, After ≤ 40 | ≤ 7 | 227 / 384 characters |
| Mobility | ≤ 2 lines | 0 | — |
| Any one line | ≤ 120 characters | | |
| Whole routine | ≤ 1,600 characters; the per-note caps bind first | 486–742 characters | 1,477 median / 5,027 max |

The 40 characters per line (`hevy_note_grammar.PHONE_CHARS`) is an inference. One screenshot of the next committed routine calibrates it. The test stays: exercise 1's first set row is visible without scrolling. The old 150-character "visible window" (#4070) is retired: Hevy shows a note in full (owner screenshots, 2026-10-26).

## 8. Validation rules (the linter's spec)

`lambdas/training/hevy_note_lint.py`. It runs:
- at every compile (`hevy_compiler.to_create_body` / `to_update_body`, the chokepoint the MCP tool, the nightly cron and the restamp share), in `HEVY_NOTE_LINT_MODE`. A problem logs a WARNING line; a clean lint logs one `hevy note lint (…): clean (…)` line;
- after the nightly predraft's stage 2, which compiles the drafted routine (compile only, no Hevy call) so the compiler's lint runs on it; the verdict is `note_lint` in `NIGHTLY_PREDRAFT_SUMMARY`;
- at `dry_run`, in `render_check.note_lint` (its problems also join `render_check.problems`, prefixed `note lint: `);
- in CI over the golden corpus and the archived originals.

**Modes:**
- `warn` (the default): log the problems; never change or block a write.
- `off`: skip.
- `enforce`: **declared, not built** (#6474 eng-5). Lane D2 of #5428 (the commit gate refusing on L1–L8 and L12) never landed, so no gate reads the lint and `enforce` behaves exactly as `warn`. The compiler itself only ever logs.

| ID | Rule |
|---|---|
| L1 | No banned token (§5). |
| L2 | No restated rows: `N × reps`, `Top 4–6 @`, `@ ‹n› lb`, `Last:` or `‹n› min ·` on cardio line 1. |
| L3 | Line-1 grammar by type: effort, carry, cardio or session. The session block is its session line and the low-energy line for the session's cardio, then at most ONE walk line in its own grammar (`WALK_LINE_RE`, #5758), nothing else (a test day's block is its session line alone); a second walk line, one off its grammar, or one not right after the low-energy line is named; a third line that is the retired load rule — either address, either line — is named as the in-session rule (`hevy_note_grammar.is_in_session_step`, #6460), any other extra line as off the grammar (§3.1). A cardio line 1's RPE sits inside its talk words' row (§3.7). |
| L4 | Text agrees with the rows: `‹n› sets today` (and the old `‹n› sets of`) = working rows; `W set: up to ‹n›` = W reps; a row more than one step from PREVIOUS carries a reason in the right direction (a stack or cable load has no fixed step, so it is not judged — the producer's rule too). PREVIOUS comes from `inputs_snapshot["previous_loads"]` (keyed by movement key: one load in lb, or one per working row), and the check reports itself "not checked" when that is absent. One load is his last session's TOP working load, so it is judged against the top row only (a top-set day's back-offs sit under it by design); a per-row list judges every row. Rep counts compare as numbers (a stored `8.0` is the text's `8`). Re-grade #2: the pick-load W line is not a reason; `New: replaces …` over any PREVIOUS fails; a load held at a PREVIOUS that reached the top of its range at RPE ≤ 8.5 needs a reason; `find the load.` over a loaded working row fails. Re-grade #3: a reason over a held top-of-range PREVIOUS must say what moves it (`HELD_TOP_RE`; since #6460 the session-to-session forms, §3.2); a carry carries its adjust rule, and its start load when his last carry is on file (§3.5). Re-grade #4: the held-top reason states the step's timeline; a feeler W line over loaded rows carries its result rule; a carry's start load is on its rows. Re-grade #6: a barbell or machine compound (catalog anchor family) with no load on any working row and `find the load.` fails; a layoff line is `Same load all sets: ‹gap›.` (`LAYOFF_RE`); a layoff line beside the W step line fails (a capped lift holds its load). |
| L5 | Loadable steps on every working and W row of a barbell or dumbbell. W rows ascend below the work. |
| L6 | One effort expression on a lift's line 1; exercise 1 does not repeat the session line's. |
| L7 | Budgets (§7). |
| L8 | Safety facts (§6): the first exercise of each family carries a cue (a fallback line, `If taken: …`, is never counted as one — #5771) and no cue comes from another family (the family comes from the catalog's anchor family, or a caller's classifier; an unknown family is reported "not checked"); a prep cue sits on its own family; no HR as the lead cardio target. |
| L9 | Clock lines: every number is a level, a grade or carries `min`; ≤ 3 levels, counting the levels a span or a ladder climbs through (the escape line's are not counted: it swaps the hard level for one beside it, so the ride as ridden still uses three — re-grade #6); a tempo, hill or interval ride has a clock line; intervals list their start minutes, put the hard level at his steady level + 2 (owner ruling 2026-11-08) and every other minute at the steady level with its talk words, never set a level beside the rep length (`L12 2 min`), check the talk test as rep 1 ends (never `at min ‹n›`), and move the reps one level up on full sentences and one level down on can't talk — still over the steady level. |
| L10 | An `After:` line exactly when a Hevy block follows the cardio. |
| L11 | `per hand` on dumbbell and carry loads only; no `pins` on a dumbbell lift; no `later sets` on a one-set lift; no in-session load step on any lift or carry — a lift's `on later sets` step or a carry's set-2 `+‹n› lb per hand` (retired 2026-11-30, #6460; `is_in_session_step`, the block's own is L3's); a carry row is a whole step count and its note names no metres (and says where the steps go); no mph off the treadmill. |
| L12 | Exercise 1 opens with the session block; nothing truncated (`…`). |
| L13 | R4: the first dumbbell compound ≥ 50 lb per hand has a W row. |
| L14 | Owner ruling 2026-11-10: a first session back after a long layoff (a reason naming `first time in ‹gap›`: the layoff line or a stale `Lighter:` / `Heavier:`) reads line 1 at no more than the charter's layoff-return band with no last-set target, and has a W row lighter than the work (owed over a working load of 10 lb or more; a W row at or over the work fails). Not on a lift whose note record (`inputs_snapshot["lift_notes"][key]`) carries `familiar_pattern: true` (#6429): the composer and the linter read that one predicate, `hevy_note_grammar.is_familiar_pattern`. |
| L15 | Owner ruling 2026-11-10: a barbell compound of the warm-up families at or over the 95-lb warm-up floor whose working rep range tops out at 10 or more has at least 2 W rows. |

**Proof the rules can fail.** Every rule has at least one mutation control, each a one-line break of the golden corpus (`MUTATIONS` in `tests/test_hevy_note_lint_5428.py`):
- restated rows; a `Last:` line; minutes on cardio line 1
- a set count ≠ rows; W text ≠ W rows; a row two steps off PREVIOUS with no reason; a reason pointing the wrong way
- a DB load without per hand; per hand on a barbell; mph on a bike
- kg; an issue number; ECG text; cardiology text; `@` before RPE; a bookkeeping emoji; the RED TEAM block
- the retired safety line back in the session block; a lift or cardio line 1 off the grammar
- an unloadable 192.9 back-off; W rows that don't climb
- two efforts on line 1
- exercise 1 off the first screen; a lift note over 4 lines
- HR as the lead target; the first press without its cue; the first press with a fallback line in place of its cue (#5771); a cue from the wrong family; a prep cue on the wrong lift
- a clock number without `min`; four levels; a tempo ride with no clock line; intervals without start minutes
- a missing After line; an After line with nothing after
- re-grade #2 (`REGRADE_2_MUTATIONS`, each asserting its own message): `New` over a PREVIOUS; a drop past a step with only the W line; `find the load` over a loaded row; a held top-of-range PREVIOUS at 8.5 with no reason; pins on a dumbbell; `later sets` on a one-set lift; exercise 1's effort twice; a hold reason against the load rule; a carry with no adjust rule; a carry with a last load and no start; easy interval minutes with no talk words; an escape that steps down to the recovery level; an escape with no too-hard branch; a feeler W line with no result rule; a carry's start load only in the note; metres on a carry; a carry row of 45.72 steps; easy cardio promised over intervals; between below steady; no warm-up / cool-down level; a talk check at a bare minute; a two-level escape
- re-grade #6 (lint 1.5.0, in `REGRADE_2_MUTATIONS`, each asserting its own message): a barbell compound and a machine compound with no load on any row and `find the load`; a W step line on a capped lift; the retired `No jumps` wording; a layoff line with a set count; a layoff line with a bare session ordinal; the old load-rule line 4; intervals at steady + 1; a level beside the rep length on the interval clock; the old one-minute escape at the rep level
- #6460 (lint 1.8.0, owner ruling 2026-11-30, in `REGRADE_2_MUTATIONS`): the retired load rule back on the block; the retired rule addressed to the other lifts; a lift's own in-session step (the retired held-top form); a carry's retired set-2 step
- #5758 (lint 1.9.0, owner ruling 2026-12-10, `tests/test_hevy_walk_line_5758.py`): two walk lines; a walk line off its grammar; an extra line on the block; a walk line after another extra line
- no session block; a truncated note
- the first DB compound with no W row
- (lint 1.6.0, owner ruling 2026-11-10) a first session back at the hard band; a first session back with its W row at the work; a 10+ rep barbell compound with one W row

## 9. What leaves Hevy

| Removed | Now |
|---|---|
| RED TEAM block, `applied:` | `inputs_snapshot["critics"]` and the dry-run; a plain clause when a row changed |
| "Last: 36.5kg …", "N sets of 8–12", restated loads | Hevy's rows and PREVIOUS |
| Load-model provenance | IR rationale and the dry-run |
| Subtract-only paragraph, "never up" | Each held lift's own reason line, session to session (§3.2); the session block's load rule, which first replaced it, retired 2026-11-30 (R3) |
| Daily gate, ECG branches, "Optional if the ECG is not sinus", beta-blocker cues | Retired (R1, R2) |
| The generic warning-sign line | Retired (R7) |
| "Warm up: X, then the ramp sets." | One prep cue per compound family (R8) |
| Protein, rate, 🟢, "you went over", streak, `inputs_current_through` | Coach chat (R5) |
| "his calibration", rationale tails, bike mph | Gone |

## 10. Still open

1. **HR re-baseline.** When should HR return as a secondary cardio check? After about 2–3 weeks of watch data off the drug, the zones can be re-derived. Until then RPE and the talk test only.
2. **The stale-anchor threshold** for the pick-load form: 180 days, or a 20 lb bodyweight gap? The code applies the 180 days (`lift_note.STALE_AFTER_DAYS`, since the 2026-10-30 re-grade). The bodyweight test waits on PREVIOUS carrying the weigh-in at its date.
3. **Brief wiring (R5).** Should the critic flags get a home in the daily brief, or stay chat-only?

(The low-energy minimum session, open in the review, was answered by R7.)
