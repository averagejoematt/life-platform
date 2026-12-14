"""redline_changelog.py — the v1 → v2 → v3 history of `training.owner_redlines` (#3753).

Moved out of `owner_redlines` unchanged (#4387, the #1665 size ratchet — the #4161
`redline_rate` precedent): history, not policy. `owner_redlines` re-exports both names, and
`owner_redlines.summary()` still carries them.
"""

from __future__ import annotations

from typing import Any

CHANGELOG_V1_TO_V2: list[str] = [
    "rate: the 0.5–1.0 %BW band is kept as the envelope; a scheduled absolute target replaces the unresolved "
    "'top of band vs widen' question — 3.0 lb/wk (cap 3.5) above 295 lb, then 2.5 / 2.0 / 1.5 stepping at 260 / 230 "
    "/ 200 lb, and a mandatory 12-week maintenance block at 200 (all five personas; Forbes 2000; Alpert 2005)",
    "energy: a NEW floor — 1,700 kcal any day, 1,800 on a lifting day, prescribed 2,000–2,300; the measured 1,533 "
    "kcal/day was the biggest problem in the record, too LOW (four of five personas; Longland 2016; Lichtman 1992)",
    "protein: the 180 g floor stays; a 200 g target, ≥6 of 7 days, 4 feedings of ~50 g is added (Helms 2014; Areta 2013)",
    "lifting: 2–3 sessions/wk → 5–6 on a 5-week load wave with 10–16 sets/muscle (strength + transformation coach; "
    "Schoenfeld 2016/2017; Murphy & Koehler 2022) — the 2–3 rule guarded a burnout failure mode he has never had",
    "walking: the 8.5 h floor is now PERMANENT (survives the cut), target 12–15 h at ≤105 bpm; walking collapse is the " "relapse prodrome",
    "medical cover: a NEW redline — baseline labs/ECG/gallbladder ultrasound/DXA/RMR, DXA every 8–12 weeks (physician)",
    "tripwires: anchor-lift drop 10% → 7.5% and the action now changes the DIET (+200 kcal) as well as holding load; "
    "readiness floor 34 → 40 (34 is Whoop's boundary, too late to be early); protein-missed action moves to the "
    "kitchen; nine NEW tripwires added that the engine does not yet evaluate (each says so)",
]
"""History. v2 was never approved; it is kept so the v3 diff below reads against something."""

CHANGELOG_V2_TO_V3: list[str] = [
    "rate: 3.0 → 3.5 lb/wk above 275 lb (cap 4.0 above 295) — his own measured 2024–25 record (3.4 lb/wk over 32 weeks, "
    "W38 → W18; the 2026-09-20 packet's '2.7' divided by the wrong window) and clean trough labs; the taper now follows "
    "his fat fraction and the DXA gates (3.0 to 260 with 3.5 DXA-gated; 2.75 to 240), not a calendar",
    "floor: 1,700 → 1,800 on the 7-day mean (1,900 on a lifting day), no single day < 1,600 — 200 g protein + 65 g fat "
    "do not fit under 1,700; opening intake 2,100, titrated ±150 on the scale, never on an incomplete-log week",
    "lifting: six days on a wave, 10–16 sets/muscle, loads that MOVE → three or four full-body sessions, 6–10 sets/muscle, "
    "loads that HOLD, gains taken only when offered (retention was excellent last time; volume was the cost; the wave "
    "manufactures failures that raise calories for the wrong reason — Bickel 2011)",
    "walking: 12–15 h target → 13 h by week 6 with 16 h permitted in weeks 3–12; floor 8.5 h permanent, 10 h in maintenance "
    "(the engine that made the rate: 16–19 h/wk in the first nine weeks of 2024–25)",
    "landing: 12 weeks at 200 → deceleration from 240 lb in weight not weeks, rehearsal maintenance weeks at 260/240/220, "
    "land at 200–205 never 188, 26 weeks of maintenance in a 195–205 band with walking as the relapse vital sign",
    "medical: DXA 8–12 → 8 weeks fixed; ursodiol in every week the 14-day trend exceeds 3.0 lb/wk; baseline within two weeks "
    "including the week-0 DXA, RMR and gallbladder ultrasound; the stop/slow table",
    "new: fat floor 65 g and carb floor 120 g; the logging redline (7 of 7, 14 complete days before the first titration, "
    "a day < 600 kcal is dark); the adaptive-rate tripwires (loss_acceptable / excessive_clean / excessive_flagged / "
    "rate_ceiling / insufficient_adherent / insufficient_nonadherent), under_floor, walking_vs_fork, "
    "leverage_not_deterioration, lean_mass, sleep, weigh_in_dark, joy, post_goal_walking",
    "tripwire thresholds: readiness 40 on 3 days → recovery 7-day mean < 50 (5–7 days); strength → rolling 3-session e1RM "
    "median > 5 % below the 6-session baseline on 2 of 4 anchors (the engine still computes the simpler top-set drop and "
    "says so); rate_overshoot is cap-based with ursodiol on; volume_ceiling → 10 sets/muscle/wk; "
    "abstinence_violation_spiral folded into weigh_in_dark + logging_dark",
    "kept: protein 200/180 on ≥6 of 7 in 4 feedings, subtract-only authoring, the running gate (tightened), daily weighing, "
    "the Minimum Viable Week, the mood firewall, band-matched load anchoring with the detraining discount",
    "2026-10-18 (#5070, owner ruling): NO scheduled or automatic deload — the program-week-6 / block-lock deload (#4161) is "
    "retired; fatigue signals (performance drop, readiness streak, soreness/pain notes) become a RECOMMENDATION on the plan "
    "packet and in the critic's verdict, and a deload applies (-40 % sets, loads held, 7 days) only on the owner's recorded word",
    "2026-11-11 (#5802, owner rulings on the tripwire audit): leverage_not_deterioration DELETED — its action was 'log it; no "
    "action', so its sentence is folded into anchor_lift_strength_drop's note; post_goal_walking KEPT, dormant until the "
    "maintenance phase (`dormant_until`); deletion VETOED for medical_stop_lines, mood_declared, joy and lean_mass — readers "
    "built instead (mood_declared and joy over the check-in lane's input, #5819)",
    "2026-11-13 (#5916, owner ruling): the walking heart-rate cap and target (OD2, 2026-09-30) are RETIRED. Easy walking is "
    "prescribed and judged by the talk test plus RPE (`walking_floor_hr_wk.easy_rpe_max`); heart rate stays a recorded "
    "measurement and is never graded against a fixed ceiling. The walking hours, the walk count and the walk-length lines are unchanged",
    "2026-12-02 (#6459, owner ruling 'abs win'): `lifting_sessions_per_wk.total_hard_sets_wk` 60-75 -> 60-77. With the "
    "side/rear-delt band kept at its floor ('Band wins', 2026-11-29), ruling 6's press sets and the kettlebell slot the week's "
    "commitment keeps, the 75-set week had no room for the second direct ab slot; two more sets keep ruling #8's 4 ab sets",
]


RETIRED_WALKING_HR_LINE: dict[str, Any] = {
    "hr_ceiling_bpm": 120,  # drift-ok: a heart-rate ceiling in bpm, not a budget ceiling (ADR-133 scanner false-positive)
    "hr_target_bpm": 105,
    "stated": "2026-09-30",
    "retired": "2026-11-13",
    "by": "owner ruling 2026-11-13 (#5916): the talk test plus RPE replace the cap and the target",
}
"""History (#5916). The OD2 walking heart-rate cap and target, retired by the owner on 2026-11-13. Nothing prescribes or
grades against them: `owner_redlines.REDLINES["walking_floor_hr_wk"]` carries `intensity_by` and `easy_rpe_max` instead, and
this record is NOT part of `owner_redlines.summary()`. The one remaining reader is `training.recent_aerobic`'s two legacy
names, kept only for `coach.critics_aerobic`'s swap sentence until that file's own lane retires it."""
