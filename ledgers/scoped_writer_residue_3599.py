"""ledgers/scoped_writer_residue_3599.py — the dated waiver ledger for #3599 box 2.

WHAT A LINE HERE MEANS
  "This writer lands a row on an EXPERIMENT_SCOPED `USER#matthew#SOURCE#*` partition
  without going through `experiment_stamp_for` / `experiment_stamp` / `tag_record`, we
  looked at it on the seed date, and here is why it is not being converted TODAY."

  It is not a pardon. Every line carries:
    * `provenance` — `none` (no phase attribute at all) or `hand-stamped` (a literal
      `phase` the writer types itself, the #3598 shape). If the observed class stops
      matching, the gate reds: a `none` waiver quietly becoming a hand-stamp is a
      different decision and gets re-read.
    * `expires`    — after this date the line stops working and the gate reds.
    * a CONDITION that is re-derived, never restated: all ten partitions below sit under
      `pk_census.TAGGER_REACHABLE_PREFIX`, so `deploy/restart_phase_tag.py` stamps them at
      the NEXT reset and an in-cycle unstamped row is the correct state, not a defect.
      `test_the_waiver_condition_is_re_derived_from_the_tagger_constant` reds if the
      tagger's reach is ever narrowed — at which point every line here is false.
  And the gate consumes the SHRINK list: a line whose writer starts stamping, or
  disappears, is named by the guard until it is deleted (`STALE`). That is the clause the
  2026-09-05 RCA says four earlier ledgers in this repo lacked (a11y-3 / OBS-7 / the alarm
  citations / pair_seam_residue at 285 rows) — they went stale in the GOOD direction and
  disarmed their own gates.

WHAT IS STILL EXPOSED WHILE A LINE IS LIVE
  One shape, named: a row written in the COUNTDOWN WINDOW — after the wipe, before
  genesis — is dated before `EXPERIMENT_START_DATE` and the tagger has already run, so it
  is served as current forever. That is #3513's defect exactly (measured live at 109 rows
  on `SOURCE#insights` before it was fixed). The eight `none` writers below are each one
  reset-day invocation away from it.

SEEDED FROM A MEASUREMENT, NOT A GUESS
  2026-09-20 PT (the live scan behind the census it grades against is stamped 2026-09-21Z):
  `scan_repo()` found 17 scoped-source writers — 7 already stamped (including
  #3513's two converted insight writers), 8 `none`, 2 `hand-stamped`. The ten below are the
  installed base at the seal. There is no path to green for an eleventh except stamping it
  or adding a line here in the diff, dated, with a reason.

DRAINED 2026-12-10 (#6591) — nine of the ten, one line left
  The shared `_EXPIRY = "2026-12-31"` would have red-mained 2027-01-01. Instead of moving it,
  each writer was re-read: nine now route their put through `experiment_stamp_for` (the
  class-gated stamp; post-genesis it writes the same `phase` the read filter already passes
  plus the `cycle`, so it is read-neutral in-cycle) and their lines are deleted:
  anomaly_detector.write_anomaly_record, chronicle_recap._write_recap,
  chronicle_store.store_installment + write_raw_cache, nutrition_review.store_weekly_summary,
  podcast_script_v2.write_show_memory, challenge_generator.store_challenge, and the two
  hand-stamps chronicle_approve._commit_recap (stamp as the floor, the installment's own
  phase/cycle still wins — #3485's archived-recap contract holds) and
  coach_panel_podcast._state_write. The one line left is re-dated on its own, with its own
  reason and an open carrier (#6594). No line here shares a date with another by default.
"""

from __future__ import annotations

SEED_DATE = "2026-09-20"  # Pacific, the frame date.today() reads in this gate (the scan itself is stamped 2026-09-21Z)

SCOPED_WRITER_RESIDUE: dict = {
    "deploy/restart_ledger_reset.py::main": {
        "sources": ("ledger",),
        "provenance": "none",
        "seeded": SEED_DATE,
        # Re-dated on its own 2026-12-10 (#6591), carrier #6594 — NOT a shared bump: the nine
        # other lines were drained by stamping their writers the same day.
        "expires": "2027-03-01",
        "carrier": "#6594",
        "reason": (
            "Written BY the reset, at the instant the phase flips. `LIFETIME#aggregate` and "
            "`CYCLE_TOTALS#NNN` are the durable roll-up the wipe's `pregenesis` mode deliberately "
            "skips (both sks are undated), so a phase stamp here would assign one cycle's label to "
            "a row that spans all of them. Converting this one is a taxonomy question (should the "
            "LIFETIME sk class be CROSS_PHASE?), not a writer fix. Re-read 2026-12-10: still true, "
            "and stamping the zeroed `TOTALS#current` would write `pilot` in the countdown window, "
            "which /api/ledger's get_item would then hide — a product change, not provenance. "
            "Dormant under the 2026-09-21 no-further-resets ruling, so no row is exposed while the "
            "line stands; #6594 carries the class decision."
        ),
    },
}
