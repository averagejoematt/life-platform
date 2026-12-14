#!/usr/bin/env python3
"""
v4_build_evidence.py — generate the archive pillars (Data · Protocols · Method).

v5 (2026-06-27): the old single "Evidence" door is split into THREE pillars, all
served by one base-aware engine (assets/js/evidence.js):
  • /data/      — The body + Mind & accountability readouts (top-nav door)
  • /protocols/ — supplements · experiments · challenges · discoveries (top-nav door)
  • /method/    — how-it-holds-up + the-machine + reset-log (footer-tier, no door)

Each pillar emits an app shell (horizontal GROUP tabs · left topic TILES · center
readout) + per-slug shells, with __ARCHIVE_BASE__/__ARCHIVE_DOOR__/__ARCHIVE_TITLE__
set per page so the shared engine routes within the right base. The registry is
embedded as window.__EVIDENCE_REGISTRY__ (filtered to the pillar's groups).

Read-only inputs; writes under site/{data,protocols,method}/. Run from repo root:
    python3 scripts/v4_build_evidence.py
"""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import v4_apply_chrome as _apply_chrome  # noqa: E402 — the post-build chrome normalizer (#3721)
from v4_chrome import doors_nav, robots_meta, site_footer  # noqa: E402  — shared doors nav + footer (#1009); #4604 held-page noindex
from v4_kit import loop_ribbon  # noqa: E402  — shared .loop-ribbon (#578)
from v4_proof import (  # noqa: E402  — #1395 static core + data-driven OG on the door hubs
    data_block_html,
    data_og,
    load_data_sources,
    load_protocols,
    protocols_block_html,
    protocols_og,
)

# slug, title, blurb, group, mode, endpoint, root, legacy[, "unlisted"]
#   mode: data (fetch+render) · interactive (render+wire, no fetch) ·
#         editorial (authored content) · archive (link to preserved legacy)
#   "unlisted" (optional 9th element, #1109): the page is DELIBERATELY off the tile
#   rail / group tabs / topic count — reachable by direct URL + footer link only.
#   evidence.js keeps unlisted entries in BYSLUG (the direct URL still renders) but
#   excludes them from every menu surface. The flag records intent: every registry
#   page is either menu-listed or explicitly unlisted, never silently orphaned.
REGISTRY = [
    # ── The body ───────────────────────────────────────────────────────────
    (
        "vitals",
        "Vitals & pulse",
        "Today's weight, recovery, sleep, heart-rate variability and steps, with the daily trend.",
        "The body",
        "data",
        "/api/pulse",
        None,
        "/legacy/live/",
    ),
    (
        "physical",
        "Weight & composition",
        "Every weigh-in and the trend toward the goal, plus the body-composition scan.",
        "The body",
        "data",
        "/api/physical_overview",
        None,
        "/legacy/physical/",
    ),
    (
        "labs",
        "Bloodwork",
        "His blood tests — the results outside their reference range first.",
        "The body",
        "data",
        "/api/labs",
        None,
        "/legacy/labs/",
    ),
    (
        # #4182: unlisted (the 25-page reach set) — no sensor this cycle; /data/nutrition/ carries the honest line.
        "glucose",
        "Glucose & meals",
        "Blood sugar against meals — no sensor is being worn.",
        "The body",
        "data",
        "/api/glucose",
        None,
        "/legacy/glucose/",
        "unlisted",
    ),
    (
        "sleep",
        "Sleep",
        "Last night by two devices, recovery, and his usual bedtime.",
        "The body",
        "data",
        "/api/sleep_detail",
        None,
        "/legacy/sleep/",
    ),
    (
        "training",
        "Training & workouts",
        "Gym sessions, walks, steps, and whether the lifts are going up.",
        "The body",
        "data",
        "/api/training_overview",
        None,
        "/legacy/training/",
    ),
    (
        "nutrition",
        "Nutrition",
        "What he eats — calories, protein, and the days he logged.",
        "The body",
        "data",
        "/api/nutrition_overview",
        None,
        "/legacy/nutrition/",
    ),
    (
        # RQA-06 (#414): the computed 4-quadrant nervous-system view — distinct from
        # the vitals hero's raw strain-vs-recovery 2×2. Ported from the private tool.
        "autonomic",
        "Autonomic balance",
        "How stressed or recovered his nervous system reads, against his own baseline.",
        "The body",
        "data",
        "/api/autonomic_balance",
        None,
        None,
    ),
    (
        # RQA-07 (#414): the dedicated Zone-2 breakdown against the 150-min reference.
        "zone2",
        "Zone-2 training",
        "Minutes of easy cardio each week, against the common 150-minute guideline.",
        "The body",
        "data",
        "/api/zone2",
        None,
        None,
    ),
    # ── Mind & accountability ──────────────────────────────────────────────
    (
        "mind",
        # "Mood & journal", not "Mind & inner life" — Reading owns the Mind-pillar name
        # now (the tile below), so this one says exactly what it holds.
        "Mood & journal",
        "Mood, journal, temptations resisted, and meditation.",
        "Mind & accountability",
        "data",
        "/api/mind_overview",
        None,
        "/legacy/mind/",
    ),
    (
        # #4182: unlisted (the 25-page reach set) — served, off the 25-page reach set.
        "reading",
        "Reading",
        "Books finished, what's on the shelf, and the ideas kept — the Mind area.",
        "Mind & accountability",
        "data",
        "/api/reading_overview",
        None,
        None,
        "unlisted",
    ),
    (
        "habits",
        "Habits",
        "The daily habits he tracks, and how many he kept.",
        "Mind & accountability",
        "data",
        "/api/habits",
        None,
        "/legacy/habits/",
    ),
    (
        "vices",
        "Vice streaks",
        "Not published: the restraint habits he tracks stay private — no names, streaks or counts.",
        "Mind & accountability",
        "data",
        "/api/vice_streaks",
        None,
        "/legacy/accountability/",
    ),
    (
        # #1109: deliberately unlisted — linked from the footer Data column, not the
        # tile rail. The entry must stay (deleting it breaks /data/ledger/'s own
        # readout — evidence.js routes the direct URL through BYSLUG).
        "ledger",
        "The ledger",
        "Skin in the game — bounties earned, punishments donated.",
        "Mind & accountability",
        "data",
        "/api/ledger",
        None,
        "/legacy/ledger/",
        "unlisted",
    ),
    # ── The character ──────────────────────────────────────────────────────
    # The live RPG sheet, resurrected from the legacy site (2026-07). Same slug as
    # the /method/ editorial explainer — safe: registry_json filters by group and
    # each pillar writes its own dir, so this builds /data/character/ while the
    # explainer keeps /method/character/. See _REGROUP note below.
    (
        "character",
        "The character sheet",
        "The live RPG sheet — the seven areas, XP, streak-gated levels, and the figure drawn from the real numbers.",
        "The character",
        "data",
        "/api/character",
        None,
        "/legacy/character/",
    ),
    # #1126: the dedicated badge wall over the same /api/achievements the cockpit's
    # Journey lens and the character sheet's Unlocks read — one source of truth,
    # now a linkable, shareable page of its own.
    (
        "badges",
        "The badges",
        "Every mark the engine can award — earned ones lit, the rest honestly locked with what unlocks them.",
        "The character",
        "data",
        "/api/achievements",
        None,
        None,
    ),
    # #1379: the Daily Fingerprint wall — every attempt, every day, as a deterministic
    # mark of that day's real numbers. Watch attempt 3 die and attempt 7 begin.
    (
        "wall",
        "The wall",
        "Every attempt, every day — a deterministic mark of that day's real numbers, earned glow only. Watch attempts begin and die.",
        "The character",
        "data",
        "/api/wall",
        None,
        None,
    ),
    # ── Protocol & experiments ─────────────────────────────────────────────
    (
        # #4182: unlisted (the 25-page reach set) — /protocols/ IS the supplements readout — a second tile was a duplicate.
        "supplements",
        "Supplements",
        "What he takes every day, what each one should move, and what the evidence supports.",
        "Protocol & experiments",
        "data",
        "/api/supplements",
        None,
        "/legacy/supplements/",
        "unlisted",
    ),
    (
        "protocols",
        "Protocols",
        "Active deliberate interventions under test.",
        "Protocol & experiments",
        "data",
        "/api/protocols",
        None,
        "/legacy/protocols/",
    ),
    (
        "experiments",
        "Experiments",
        "What he'd try next, what it should move, and how we'd know it worked.",
        "Protocol & experiments",
        "data",
        "/api/experiments",
        None,
        "/legacy/experiments/",
    ),
    (
        "cycles",
        "Cycle vs cycle",
        "Same-window comparison across experiment restarts — what's different this time.",
        "Protocol & experiments",
        "data",
        "/api/cycle_compare",
        None,
        None,
    ),
    (
        # #4182: unlisted (the 25-page reach set) — served, off the 25-page reach set.
        "challenges",
        "Challenges",
        "Time-boxed challenges — activated, completed, XP earned. Read-only.",
        "Protocol & experiments",
        "data",
        "/api/challenges",
        None,
        "/legacy/challenges/",
        "unlisted",
    ),
    (
        "discoveries",
        "Discoveries",
        "Active hypotheses and the findings the engine surfaces.",
        "Protocol & experiments",
        "data",
        "/api/discoveries",
        None,
        "/legacy/discoveries/",
    ),
    # ── Credibility & the machine ──────────────────────────────────────────
    (
        "board",
        "The board",
        "The named AI experts who each bring a different take on the data — reads & roster.",
        "Credibility & the machine",
        "data",
        "/api/coaching-dashboard",
        None,
        "/legacy/coaches/",
    ),
    (
        "methodology",
        "Methodology",
        "How inputs become scores — N=1, the correlation engine, confidence.",
        "Credibility & the machine",
        "editorial",
        None,
        None,
        "/legacy/methodology/",
    ),
    (
        "character",
        "The character",
        "What the Character Level means — the seven areas, 100 levels, 5 tiers, and why level-ups are rare.",
        # Inline (not via _REGROUP): the slug also names the /data/ live sheet.
        "How it holds up",
        "editorial",
        None,
        None,
        None,
    ),
    (
        "build",
        "How it's built",
        "Build-in-public — the AI agents, the budget governor, and keeping a model honest about my own data.",
        "Credibility & the machine",
        "editorial",
        None,
        None,
        None,
    ),
    # #1379: the metric→visual contract for the Daily Fingerprint — documented on
    # /method/ so the mark's grammar is legible (AC2). Editorial (no endpoint).
    (
        "fingerprint",
        "The daily fingerprint",
        "How a day's real numbers become its mark — the metric→visual mapping, and why the glow can't be faked.",
        "The machine",
        "editorial",
        None,
        None,
        None,
    ),
    (
        "intelligence",
        "Intelligence",
        "Cross-source correlations the engine surfaces (correlative only).",
        "Credibility & the machine",
        "data",
        "/api/correlations",
        None,
        "/legacy/intelligence/",
    ),
    (
        "predictions",
        "Predictions",
        "The model's forward calls — logged, then scored against reality.",
        "Credibility & the machine",
        "data",
        "/api/predictions",
        None,
        "/legacy/predictions/",
    ),
    (
        "calibration",
        "Calibration scoreboard",
        "Every forecast graded against what actually happened — Brier scores and a reliability curve, per coach and platform-wide. The honesty moat, made public.",
        "Credibility & the machine",
        "data",
        "/api/calibration",
        None,
        None,
    ),
    (
        "voicefidelity",
        "Voice-fidelity scoreboard",
        "Can a blind panel tell the coaches apart? Monthly, a 3-judge Haiku panel guesses which coach wrote a blinded sample of their own real output — scored against ground truth, in public.",
        "Credibility & the machine",
        "data",
        "/api/voice_fidelity",
        None,
        None,
    ),
    (
        "scenarios",
        "Scenario explorer",
        "Pick a kind of day — see the distribution of what historically followed. Correlative by design.",
        "Credibility & the machine",
        "data",
        "/api/scenarios",
        None,
        None,
    ),
    (
        "benchmarks",
        "Benchmarks",
        "Where the numbers sit vs age-band and centenarian targets.",
        "Credibility & the machine",
        "data",
        "/api/benchmark_trends",
        None,
        "/legacy/benchmarks/",
    ),
    (
        "biology",
        "Biology & genome",
        "Genome risk by category — the baseline biology behind the numbers.",
        "Credibility & the machine",
        "data",
        "/api/genome_risks",
        None,
        "/legacy/biology/",
    ),
    (
        "platform",
        "The platform",
        "The architecture by the numbers — sources, tools, lambdas, tests.",
        "Credibility & the machine",
        "data",
        "/api/platform_stats",
        None,
        "/legacy/platform/",
    ),
    (
        "state",
        "The build",
        "How the building of this thing is actually going — the backlog decomposed, delivery rate, guard health, incidents, spend.",
        "Credibility & the machine",
        "data",
        # A static generated artifact rather than an /api/ route: every number is
        # derived at build time from the repo, GitHub and the public cost API, so
        # it needs no Lambda and no IAM. See scripts/build_platform_state.py.
        "/data/platform_state.json",
        None,
        None,
        # UNLISTED (#1109): this page serves the owner-as-builder, which is not one
        # of the four audiences PLATFORM_NORTH_STAR names, and it is not a station on
        # the causal loop every listed page has to answer to. Reachable by direct URL;
        # deliberately off the tile rail. NB unlisted is NOT private — the S3 website
        # endpoint serves site/* publicly (see #1905 /legacy). Nothing here is secret:
        # the repo is public and the cost figures are already on /method/receipts/.
        "unlisted",
    ),
    (
        "data",
        "Data sources",
        "Every source feeding the platform, what it measures, how often.",
        "Credibility & the machine",
        "data",
        "/data/data_sources.json",
        None,
        "/legacy/data/",
    ),
    (
        "pipeline",
        "Pipeline status",
        "Which sources are flowing, which are paused, and when each last updated — live.",
        "Credibility & the machine",
        "data",
        "/api/source_freshness",
        None,
        "/legacy/data/",
    ),
    (
        "tools",
        "Tools",
        "The MCP tools Claude uses to read the data back.",
        "Credibility & the machine",
        "data",
        "/api/platform_stats",
        None,
        "/legacy/tools/",
    ),
    (
        "postmortems",
        "Post-mortems",
        "What each dead cycle taught — duration, collapse, and what changed next.",
        "Protocol & experiments",
        "data",
        "/api/survival",
        None,
        None,
    ),
    (
        "survival",
        "The survival curve",
        "The model handicaps its own human — odds this cycle reaches day 30.",
        "Protocol & experiments",
        "data",
        "/api/survival",
        None,
        None,
    ),
    (
        # #1392: upgraded from the type-three-numbers widget to the full Mirror —
        # a reader's Whoop export scored on the platform's own instruments. The
        # page is CURATED (scripts/v4_build_mirror.py), not an archive shell, so
        # it carries the "external" flag: it keeps its tile in the section nav,
        # but the archive build never writes (or clobbers) its index.html, and
        # evidence.js follows the link as a real navigation instead of
        # SPA-rendering a slug that has no archive renderer.
        "mirror",
        "The Mirror",
        "Drop your Whoop export — scored by the same instruments that score me, laid over my distributions. Nothing leaves the page.",
        "Credibility & the machine",
        "data",
        None,
        None,
        None,
        "external",
    ),
    (
        "wrong",
        "The wrong page",
        "Every time the AI was wrong — caught claims, refuted calls, in public.",
        "Credibility & the machine",
        "data",
        "/api/wrong",
        None,
        None,
    ),
    (
        "verify",
        "Verify the data",
        "Cross-device agreement, public profile links, and a raw payload sample — everything a skeptic needs to check this is real.",
        "Credibility & the machine",
        "data",
        "/api/device_agreement",
        None,
        None,
    ),
    (
        "inference",
        "The inference receipt",
        "Every AI call, priced — the meter behind the hard budget ceiling, live.",
        "Credibility & the machine",
        "data",
        "/api/inference_receipt",
        None,
        None,
    ),
    (
        "cost",
        "Cost",
        "What running this costs — the radical-accessibility receipt.",
        "Credibility & the machine",
        "data",
        "/api/platform_stats",
        None,
        "/legacy/cost/",
    ),
    (
        # #1397 the Glass Engine. /method/inference/ prices the AI calls; this page
        # is the ENVELOPE around them — the ceiling, the projection, and what the
        # current tier has actually switched off.
        "receipts",
        "The receipts",
        "The live bill and the budget tier as an instrument — what is paused right now, and why.",
        "Credibility & the machine",
        "data",
        "/api/receipts",
        None,
        None,
    ),
    (
        "results",
        "Results",
        "Outcomes to date — what moved, and where the mechanisms live.",
        "Credibility & the machine",
        "data",
        "/api/journey",
        None,
        "/legacy/results/",
    ),
    (
        "explorer",
        "Explorer",
        "Today's raw record, straight from the pipeline.",
        "Credibility & the machine",
        "data",
        "/api/snapshot",
        None,
        "/legacy/explorer/",
    ),
    (
        "ask",
        "Ask the data",
        "Put a question to the experiment's data directly.",
        "Credibility & the machine",
        "interactive",
        None,
        None,
        "/legacy/ask/",
    ),
    (
        "kitchen",
        "The kitchen",
        "Meal intelligence from CGM + macros — fills as data accrues.",
        "Credibility & the machine",
        "editorial",
        None,
        None,
        "/legacy/kitchen/",
    ),
]

# IA regroup (2026-06-18): the old "Credibility & the machine" held 19 topics (too many
# for one menu) — split into "How it holds up" (does the science hold up) + "The machine"
# (how it's built & runs). And the reset-only pages (cycles / post-mortems / survival) move
# to a footer-tier "The reset log" group — they're for Matt's own record, not readers.
_REGROUP = {
    "cycles": "The fresh starts",
    # Promoted out of the footer tier (2026-06-21): survival + post-mortems are the honesty
    # moat made literal — they show the collapses and handicap the attempt with small-n humility,
    # which is exactly the credibility a skeptic/clinician comes for. They belong in "How it holds up".
    "postmortems": "How it holds up",
    "survival": "How it holds up",
    "methodology": "How it holds up",
    # NB: no "character" entry here — _REGROUP is keyed by slug and the slug now
    # appears TWICE (the /data/ live sheet + the /method/ editorial explainer, whose
    # tuple carries "How it holds up" inline). A regroup entry would clobber both.
    "predictions": "How it holds up",
    "calibration": "How it holds up",  # #538: the calibration scoreboard sits with the credibility surfaces
    "voicefidelity": "How it holds up",  # #545: the blind voice-fidelity scoreboard — same credibility framing
    "scenarios": "How it holds up",
    "benchmarks": "How it holds up",
    "biology": "How it holds up",
    "wrong": "How it holds up",
    "results": "How it holds up",
    "mirror": "How it holds up",
    "verify": "How it holds up",  # #735: the credibility surface itself — cross-device agreement + raw samples
    "board": "The machine",
    "build": "The machine",
    "intelligence": "The machine",
    "platform": "The machine",
    "state": "The machine",  # unlisted, but grouped so any listing surface it reaches is coherent
    "data": "The machine",
    "pipeline": "The machine",
    "tools": "The machine",
    "inference": "The machine",
    "cost": "The machine",
    "receipts": "The machine",  # #1397 the Glass Engine — sits with cost + inference
    "explorer": "The machine",
    "ask": "The machine",
    "kitchen": "The machine",
}
REGISTRY = [(s, t, b, _REGROUP.get(s, g), *rest) for (s, t, b, g, *rest) in REGISTRY]

# #4182 (A-grade sweep): the rails show only the 25-page reach set (docs/SITE_TRANSFORMATION_V6.md
# ruling vi). Every other entry takes the existing "unlisted" flag — served at its URL, off the
# tile rail / group tabs / "All N topics" count. No page deleted, no URL moved.
_REACH_SET_TOPICS = {("physical", "The body"), ("labs", "The body"), ("sleep", "The body"), ("training", "The body")}
_REACH_SET_TOPICS |= {("nutrition", "The body"), ("experiments", "Protocol & experiments")}
_REACH_SET_TOPICS |= {("character", "How it holds up"), ("wrong", "How it holds up")}
REGISTRY = [e if (e[0], e[3]) in _REACH_SET_TOPICS or "unlisted" in e[8:] else (*e, "unlisted") for e in REGISTRY]

GROUP_ORDER = [
    "The body",
    "Mind & accountability",
    "The character",
    "Protocol & experiments",
    "How it holds up",
    "The machine",
    "The fresh starts",
]

# Authored editorial content (faithful to the preserved legacy + the locked docs).
EDITORIAL = {
    "fingerprint": (
        '<p class="rd-lede">Every day gets a mark — a small, code-drawn sigil that is a <strong>pure function of that day\'s real numbers</strong>. Same day, same data, same mark, down to the byte. It cannot be styled by hand and it cannot be faked; the glow is earned or it is absent.</p>'
        '<section class="rd-sec"><h2 class="rd-h">Deterministic by construction</h2>'
        "<p class=\"rd-prose\">The mark is seeded by a SHA-256 of the date plus that day's measured metrics. A tiny deterministic PRNG scatters the geometry — never Python's <code>random</code> (unseeded) or <code>hash()</code> (salted per process), both of which would make the mark drift. A unit test pins the invariant: identical inputs produce a byte-identical SVG across a hundred calls and across separate processes. The mark you see on the cockpit, on the share card, and on the wall is the one artifact.</p></section>"
        '<section class="rd-sec"><h2 class="rd-h">The metric → visual mapping</h2>'
        '<ul class="rd-tierlist">'
        "<li><strong>The core</strong> — its size grows with the day's overall score (the mean of what was measured).</li>"
        "<li><strong>The nodes</strong> — one per measured signal: recovery, sleep, steps, streak, HRV, strain. A node <em>lights</em> (ember) only when that signal is genuinely high.</li>"
        "<li><strong>The earned glow</strong> — the ember halo appears <em>only</em> on a strong day and grows with the score. A thin or low day withholds it entirely. There is no way to draw the glow without the numbers.</li>"
        "<li><strong>Warming up</strong> — fewer than three measured metrics renders a dashed, staged core: an honest low-data state, never a fabricated dense field.</li>"
        "</ul>"
        '<p class="rd-prose">Down is not red. A low day is sparse and quiet — the palette never turns to a warning colour, it simply doesn\'t light. The only colours are the ember (earned) and the ink tokens (structure); the mark themes with the page and adds nothing outside the design system.</p></section>'
        '<section class="rd-sec"><h2 class="rd-h">The wall</h2>'
        '<p class="rd-prose">Line every day up and you get <a href="/data/wall/">the wall</a> — every attempt, every day, as its own mark. The living attempt glows where it earned it; sealed attempts render date-only marks — their real metrics stay in the archive, just not displayed for a sealed cycle, so a dashed mark there is a display choice, never a claim the data is gone. A staged attempt (its genesis hasn\'t arrived yet) draws no marks at all. You can watch one attempt die, the next begin, and the next-next wait.</p></section>'
        '<p class="correlative">One life, marked in code, one day at a time. <span class="confidence conf-low">deterministic · earned-only</span></p>'
    ),
    "methodology": (
        '<p class="rd-lede">How raw inputs become scores — and why an experiment of one is built the way it is.</p>'
        '<section class="rd-sec"><h2 class="rd-h">Why N=1</h2>'
        '<p class="rd-prose">Population studies find the average effect across a group — real signal, but a statistical composite that may not resemble any individual. The N=1 approach turns that limitation into a feature: one subject means every measurement is directly relevant, with no between-person noise. The trade-off is external validity — you cannot generalise these results to you, and that is fine. <strong>The value is the framework, not the conclusions.</strong></p></section>'
        '<section class="rd-sec"><h2 class="rd-h">The correlation engine</h2>'
        '<p class="rd-prose">The core analytical layer is a rolling correlation engine that continuously computes Pearson <em>r</em> across metric pairs (sleep, recovery, nutrition, training, glucose). Running ~23 pairs at once creates a multiple-comparisons problem — the more tests you run, the more likely one is a false positive. So a Benjamini-Hochberg FDR correction controls the false-discovery rate across all simultaneous comparisons, and a minimum sample size is required before any correlation is surfaced.</p>'
        '<p class="rd-prose">A finding is only reported with its <em>p</em>-value alongside <em>r</em>, and an FDR-adjusted <em>q</em>-value used for filtering. Example: a confirmed pattern at p=0.003, n=47 paired days, BH-FDR q=0.014 — survives correction.</p></section>'
        '<section class="rd-sec"><h2 class="rd-h">The randomized start (SCED)</h2>'
        '<p class="rd-prose">The weakest point of any self-experiment is that you choose when it begins — and that choice is never innocent. You start the sleep intervention the week sleep is at its worst (so regression to the mean gets credited as an effect), or the week momentum is already building (so a coincident trend does). Single-case experimental design (SCED) closes that door: an experiment can pre-declare a <strong>7–14 day start window</strong>, frozen in the public pre-registration before any data exists, and the actual start date is <strong>drawn at random</strong> from it at creation. The draw — window, candidate count, drawn index, timestamp — is frozen in the same artifact, so the record proves the start was drawn, not chosen.</p>'
        '<p class="rd-prose">The randomness is what buys the statistics. At close, alongside the effect size and bootstrap CI, the verdict engine runs a <strong>start-point randomization test</strong>: the observed before/after difference is ranked against the same statistic computed at <em>every</em> start the window could have produced. A real intervention effect makes the actual start stand out; a pre-existing trend produces a similar number at every candidate start and is never credited — a pure linear trend scores p ≈ 1 by construction. Because the inference comes from the randomization actually performed, it stays valid under the day-to-day autocorrelation that breaks naive parametric tests on a daily N=1 series. The honest limit is stated with it: with k candidate starts the test can never report below p = 1/k, so it flags effects rather than fine-grading them.</p></section>'
        '<section class="rd-sec"><h2 class="rd-h">Confidence vocabulary</h2>'
        '<p class="rd-prose">Everything is correlative, never causal. Fewer than 12 observations is a <strong>preliminary pattern</strong>; fewer than 30 is <strong>low confidence</strong>. The character model rolls these into a Level (1–100) across five tiers — Foundation → Momentum → Discipline → Mastery → Elite — over seven pillars: Sleep, Movement, Nutrition, Metabolic, Mind, Relationships, and Consistency.</p></section>'
        '<p class="correlative">The model never computes in prose — it interprets pre-computed numbers only. <span class="confidence conf-low">N=1</span></p>'
    ),
    "character": (
        '<p class="rd-lede">The experiment has one number that tries to answer "is this actually working?" — the engine\'s score (he calls it the Character Level, a game-style level from 1 to 100), built from the seven areas of his life. Here\'s what it means.</p>'
        '<section class="rd-sec"><h2 class="rd-h">One level, seven pillars</h2>'
        '<p class="rd-prose">Every day the engine scores seven pillars of the life — <strong>Sleep, Movement, Nutrition, Metabolic health, Mind, Relationships, and Consistency</strong> — each from its own real data (wearables, the food log, habits, labs). Those seven are weighted and rolled into one overall <strong>Character Level</strong> from 1 to 100. It\'s the closest thing to a single answer to the only question that matters over months: is the whole life trending up, or just one corner of it?</p></section>'
        '<section class="rd-sec"><h2 class="rd-h">Five tiers</h2>'
        '<p class="rd-prose">The 100 levels are grouped into five tiers, each a band of twenty:</p>'
        '<ul class="rd-tierlist">'
        "<li><strong>Foundation</strong> — levels 1–20. Laying the base: the habits and the floor.</li>"
        "<li><strong>Momentum</strong> — levels 21–40. The base holds and starts compounding.</li>"
        "<li><strong>Discipline</strong> — levels 41–60. Consistency under load, not just on good weeks.</li>"
        "<li><strong>Mastery</strong> — levels 61–80. The system runs itself most days.</li>"
        "<li><strong>Elite</strong> — levels 81–100. The far end of what an N=1 can reach.</li>"
        "</ul>"
        '<p class="rd-prose">So a read like "<strong>Level 13 · Foundation</strong>" means level 13 of 100, still in the first tier: early, building the base, exactly where the opening months should sit. The tier is the chapter; the level is the page. This explainer is static by design — the <em>live</em> number is on <a href="/cockpit/">today\'s page</a> and <a href="/data/character/">the character sheet</a>, never hardcoded here where it would drift stale.</p></section>'
        '<section class="rd-sec"><h2 class="rd-h">Why level-ups are rare (and mean something)</h2>'
        '<p class="rd-prose">A level only moves after a sustained shift — roughly <strong>five or more days of real improvement</strong> to go up, and <strong>seven or more of decline</strong> to go down. That deliberate stickiness means a single great (or terrible) day can\'t swing it, and an "up" is earned, not noise. Expect only a handful of level events in a month. When a pillar crosses a tier line, that\'s a genuine milestone — the kind of thing the weekly chronicle writes about.</p>'
        # #913 → #6293 (owner ruling 2026-11-26): the absence line — the sheet never coasts on silence, and never reads it as decline.
        '<p class="rd-prose">The stickiness cuts both ways, and silence moves nothing. An unlogged daily habit still scores zero, but any other missing input is unknown rather than a failure: a day with no evidence earns or costs no XP, never moves a smoothed score, and never pushes a level down. A quiet stretch or a week off logging leaves the levels where the measured days put them — only measured days, sustained over the streak gate, can lower one.</p>'
        '<p class="rd-archive">The live sheet — today\'s levels, XP, the tier ladder, and the figure drawn from the real numbers — lives at <a href="/data/character/">/data/character/</a>. '
        # #1124: the rulebook — every number generated from the engine's real config, drift-checked.
        "And for the full rulebook — every weight, target, streak gate, and honest-absence rule, generated straight from the engine's config so it can't drift — read <a href=\"/method/game/\">The Game, Explained</a>.</p>"
        '<p class="correlative">It\'s a motivational lens on real data, not a medical score — every input is correlative and N=1. <span class="confidence conf-low">N=1</span></p></section>'
    ),
    "kitchen": (
        '<p class="rd-archive">The Kitchen is personalised meal intelligence — built from CGM response, macro tracking, and your real eating patterns. It needs data to work, and fills in automatically once daily nutrition logging and CGM readings accumulate over the first weeks. Until then, see Nutrition and Glucose &amp; meals for what\'s already flowing.</p>'
    ),
    "build": (
        '<p class="rd-lede">Most of these pages show the data. This one shows the machine that gathers it — built in public, by one person and a model, on a hard monthly budget ceiling enforced in code (the live number is on the <a href="/method/cost/">Cost page</a>).</p>'
        # Hand-authored inline-SVG architecture diagram (themes via CSS vars; zero runtime cost).
        '<figure class="arch-fig" aria-label="System architecture: ingest, store, serve, with one AI chokepoint">'
        # #3548: axe's svg-img-alt reads the SVG'S OWN name, not the wrapping
        # <figure>'s aria-label — a role="img" svg with no <title>/aria-label of
        # its own is an unnamed image to a screen reader even though the figure
        # around it is labelled. <title> + aria-labelledby names the svg itself.
        '<svg class="arch-svg" viewBox="0 0 760 250" role="img" aria-labelledby="archSvgTitle" preserveAspectRatio="xMidYMid meet">'
        '<title id="archSvgTitle">System architecture: ingest, store, serve, with one AI chokepoint</title>'
        '<defs><marker id="ahd" markerWidth="9" markerHeight="9" refX="7" refY="3" orient="auto">'
        '<path d="M0,0 L7,3 L0,6 Z" fill="var(--ink-faint)"/></marker></defs>'
        # ── Pipeline row: Sources → Ingest → Store → Compute → Serve ──
        '<g font-family="var(--font-mono)">'
        '<rect class="ab" x="8" y="22" width="132" height="62" rx="8"/>'
        '<text class="at" x="74" y="50">Sources</text><text class="as" x="74" y="68">20+ wearables · apps · labs</text>'
        '<rect class="ab" x="160" y="22" width="120" height="62" rx="8"/>'
        '<text class="at" x="220" y="50">Ingest</text><text class="as" x="220" y="68">15 λ · EventBridge</text>'
        '<rect class="ab" x="300" y="22" width="120" height="62" rx="8"/>'
        '<text class="at" x="360" y="50">Store</text><text class="as" x="360" y="68">S3 raw · DynamoDB</text>'
        '<rect class="ab" x="440" y="22" width="120" height="62" rx="8"/>'
        '<text class="at" x="500" y="50">Compute</text><text class="as" x="500" y="68">5 daily λ · Python</text>'
        '<rect class="ab" x="580" y="22" width="172" height="62" rx="8"/>'
        '<text class="at" x="666" y="50">Serve</text><text class="as" x="666" y="68">Site · MCP · Email · OG</text>'
        # arrows between stages
        '<line class="aa" x1="142" y1="53" x2="158" y2="53" marker-end="url(#ahd)"/>'
        '<line class="aa" x1="282" y1="53" x2="298" y2="53" marker-end="url(#ahd)"/>'
        '<line class="aa" x1="422" y1="53" x2="438" y2="53" marker-end="url(#ahd)"/>'
        '<line class="aa" x1="562" y1="53" x2="578" y2="53" marker-end="url(#ahd)"/>'
        # ── AI chokepoint band + governor ──
        '<rect class="ab abk" x="160" y="158" width="400" height="62" rx="8"/>'
        '<text class="at" x="360" y="184">bedrock_client.py — the one AI chokepoint</text>'
        '<text class="as" x="360" y="202">narrates pre-computed numbers · never does the math</text>'
        '<rect class="ab abg" x="580" y="158" width="172" height="62" rx="8"/>'
        '<text class="at" x="666" y="184">Budget governor</text><text class="as" x="666" y="202">tier 0–3 · caps the bill</text>'
        # dashed links: chokepoint feeds Compute + Serve; governor gates the chokepoint
        '<path class="ad" d="M500,158 L500,86" marker-end="url(#ahd)"/>'
        '<path class="ad" d="M540,158 C540,120 660,120 666,86" marker-end="url(#ahd)"/>'
        '<line class="ad" x1="580" y1="189" x2="562" y2="189" marker-end="url(#ahd)"/>'
        "</g></svg>"
        '<figcaption class="rd-figcap label">Ingest → store → serve. Every number is computed in Python; the model only narrates, through one Bedrock chokepoint, gated by a budget governor.</figcaption>'
        "</figure>"
        '<section class="rd-sec"><h2 class="rd-h">A board of AI experts with different takes</h2>'
        "<p class=\"rd-prose\">The coaching layer isn't one assistant — it's an ensemble of eight named personas (a sports scientist, a metabolic doctor, a behavioural coach, an N=1 statistician, and others) that each read the week from their own discipline. They disagree, and the disagreements are surfaced rather than averaged away — a single confident voice is exactly what an experiment of one should distrust. <em>(ADR-047 / ADR-055; <strong>coach_computation_engine.py</strong>.)</em></p></section>"
        '<section class="rd-sec"><h2 class="rd-h">Keeping a model honest about my own data</h2>'
        '<p class="rd-prose">The rule the whole system is built around: the model never does the math. Every number — correlations, scores, deltas — is computed in Python; the model only narrates pre-computed values, always as a correlation, never a causal claim, always with the confidence label attached. It cannot invent a statistic in prose because it is never handed the raw freedom to. All inference routes through one Bedrock chokepoint so there is a single place to audit what was asked and what came back. <em>(ADR-062; <strong>bedrock_client.py</strong>.)</em> <span class="confidence conf-low">interpretive only</span></p></section>'
        '<section class="rd-sec"><h2 class="rd-h">A governor that won\'t let the bill run away</h2>'
        '<p class="rd-prose">Putting an AI behind a public website is a way to get a surprise invoice. So a cost governor projects month-end spend every 8 hours and writes a budget tier (0–3). As the projection climbs, AI features degrade on purpose — first the heavy ensemble narratives pause, then the public ask-the-data endpoint returns a friendly "paused" instead of a charge, and at the ceiling even the daily brief skips inference. One traffic spike cannot empty the budget and dark-fire the site. <em>(ADR-063; <strong>cost_governor_lambda.py</strong> + <strong>budget_guard.py</strong>.)</em></p></section>'
        '<section class="rd-sec"><h2 class="rd-h">An agent that triaged the platform while I slept</h2>'
        '<p class="rd-prose">A self-healing agent ran three mornings a week (plus on-demand when an urgent alarm fired), triaging alarms, failed CI, and queue backlogs. For the narrow, provably-safe class the machinery once included a deterministic merge gate — an allowlist, a diff-size cap, and the test subset. The agent ran in shadow mode from July 2026 and the gate was retired on 2026-08-30, having never merged anything. The agent proposed on read-only credentials and the human held the keys; none of its proposals was ever merged. I switched it off in October 2026 and it was retired on 2026-12-13: the alarms that matter now come straight to me, in one daily email and, for the worst, a page. The engine\'s production deploy approval was never bypassed. <em>(ADR-064 / ADR-065 / ADR-129.)</em></p></section>'
        '<section class="rd-sec"><h2 class="rd-h">QA that looks at the screen, with a model\'s eyes</h2>'
        '<p class="rd-prose">After every deploy a headless browser walks the live site, opens the cockpit, exercises the interactions, and screenshots each page. Then a vision model reads each screenshot for things a pixel-diff would miss or false-alarm on — broken charts, overflow, a panel that rendered empty — robust to the fact that the underlying numbers change every day. The site you\'re reading was checked this way. <em>(ADR-076; <strong>qa/visual_qa.py</strong> + <strong>qa/visual_ai_qa.py</strong>.)</em></p></section>'
        # #741 — the career artifact: cross-link the published org-design essay.
        '<section class="rd-sec"><h2 class="rd-h">The essay: how this is actually run</h2>'
        '<p class="rd-prose">The org design behind all of this — sessions as employees who forget everything, deterministic gates holding the keys, one human owning everything irreversible, and the failure log as the credibility — is written up in full: <a href="/journal/essays/org-chart-of-one/">The Org Chart of One Human and N Agents</a>.</p></section>'
        '<p class="correlative">A note kept honest: the platform is deliberately further along than the result it documents. That\'s the joke, and the point — the engineering is the easy part; the weight is the hard part. This page is the receipt, not the trophy.</p>'
    ),
}

FONTS = (
    '<link rel="preload" href="/assets/fonts/v4/pxiTypc9vsFDm051Uf6KVwgkfoSxQ0GsQv8ToedPibnr0SZe1ZuWi3g.woff2" as="font" type="font/woff2" crossorigin>'
    '<link rel="preload" href="/assets/fonts/v4/6NU78FyLNQOQZAnv9bYEvDiIdE9Ea92uemAk_WBq8U_9v0c2Wa0KxC9TeP2Xz5c.woff2" as="font" type="font/woff2" crossorigin>'
    '<link rel="preload" href="/assets/fonts/v4/-F63fjptAgt5VM-kVkqdyU8n1i8q131nj-o.woff2" as="font" type="font/woff2" crossorigin>'
    '<link rel="stylesheet" href="/assets/css/fonts.css">'
)
# #3048: extracted to a real asset so the site CSP can drop 'unsafe-inline' for
# scripts — synchronous head script, so theme still applies before first paint.
THEME = '<script src="/assets/js/boot_theme.js"></script>'
# Motion layer (v5): fail-open head guard + the deferred motion.js. Reveal-on-scroll,
# chart draw-in, hover lifts — reduced-motion aware; content shows if motion.js never runs.
MOTION_HEAD = '<script src="/assets/js/boot_motion.js"></script>'
MOTION_SCRIPT = '<script src="/assets/js/motion.js" defer></script>'
# The doors nav itself is the shared chrome partial (#1009): v4_chrome.doors_nav. This
# generator only supplies the <header> wrapper + brand and the active door path. Archive
# pages never carry the follow pill.
_ACTIVE_KEY_TO_DOOR = {
    "data": "/data/",
    "protocols": "/protocols/",
    "coaching": "/coaching/",
    "story": "/story/",
    "cockpit": "/cockpit/",
}


def topbar(active_key: str, brand_door: str) -> str:
    return (
        '<header class="ev-top"><a class="brand" href="/"><span class="brand-mark" aria-hidden="true"></span>'
        f'<span class="brand-name">averagejoematt</span> <span class="brand-door label">{esc(brand_door)}</span></a>'
        f"{doors_nav(_ACTIVE_KEY_TO_DOOR.get(active_key), with_follow=False)}</header>"
    )


def esc(s):
    return html.escape(str(s), quote=True)


# ── The three archive pillars, all served by one engine (assets/js/evidence.js).
#    Data + Protocols are top-nav doors; Method is footer-tier (the user's choice:
#    the machine / how-it-holds-up / reset-log demoted below the main pillars). ──
PILLARS = [
    {
        "dir": "data",
        "base": "/data/",
        "door": "data",
        "title": "Data",
        "nav_key": "data",
        "kicker": "the data · his numbers",
        "h1": "The Data",
        "lede": "Weight, sleep, training, eating, blood tests — what his devices and apps record.",
        "groups": ["The body", "Mind & accountability", "The character"],
    },
    {
        "dir": "protocols",
        "base": "/protocols/",
        "door": "protocols",
        "title": "Protocols",
        "nav_key": "protocols",
        "kicker": "the protocols · what he takes and tries",
        "h1": "The Protocols",
        "lede": "Supplements and experiments — each with what it should move, and how that's measured.",
        "groups": ["Protocol & experiments"],
    },
    {
        "dir": "method",
        "base": "/method/",
        "door": "method",
        "title": "Method",
        "nav_key": "data",  # footer-tier: no door of its own; nav keeps 5 doors
        "kicker": "the method · under the hood",
        "lead": "wrong",
        "h1": "The Method",
        "lede": "How every number here is made, and every time the machine was wrong — shown, not summarised.",
        "groups": ["How it holds up", "The machine", "The fresh starts"],
    },
]


def registry_json(groups):
    out = []
    for entry in REGISTRY:
        slug, title, blurb, group, mode, endpoint, root, legacy = entry[:8]
        flags = set(entry[8:])  # optional trailing flags — today just "unlisted" (#1109)
        if group not in groups:
            continue
        e = {
            "slug": slug,
            "title": title,
            "blurb": blurb,
            "group": group,
            "mode": mode,
            "endpoint": endpoint,
            "root": root,
            "legacy": legacy,
        }
        if "unlisted" in flags:
            e["unlisted"] = True
        if "external" in flags:
            # #1392: a curated page that keeps its nav tile — evidence.js must follow
            # the link (no SPA select), and no consumer may expect an archive shell.
            e["external"] = True
        if mode == "editorial":
            e["editorial"] = EDITORIAL.get(slug, "")
        out.append(e)
    return out


# Per-slug metadata for the server-side skeleton pre-fill (#1474).
SLUG_META = {slug: (title, blurb, mode) for (slug, title, blurb, _g, mode, *_r) in REGISTRY}


def skeleton_readout_html() -> str:
    """Server-side twin of evidence.js's skeletonReadout() (#1019) — byte-for-byte
    the same anatomy (4 stat blocks · chart · two prose lines), baked into the
    generated shell so the FIRST paint reserves the readout's vertical space
    (#1474 CLS paydown). evidence.js re-assigns the identical markup on load, so
    the swap is a no-op reflow; the empty→content shift (measured ~0.46 on /data/*)
    is gone. Styles: .sk/.sk-b in evidence.css — a designed shimmer, reduced-motion
    aware, never a generic gray box."""
    stats = '<span class="sk-b sk-stat"></span>' * 4
    return (
        '<div class="sk" role="status" aria-label="Loading">'
        f'<div class="sk-stats" aria-hidden="true">{stats}</div>'
        '<span class="sk-b sk-chart" aria-hidden="true"></span>'
        '<span class="sk-b sk-line" aria-hidden="true"></span>'
        '<span class="sk-b sk-line sk-line--short" aria-hidden="true"></span></div>'
    )


def prefill_main(start_slug: str, door: str) -> dict:
    """Build-time-known content for the ev-main region so the async shell paints
    with its crumb/title/blurb/readout already in place (#1474). evidence.js
    overwrites each with identical content on load → no layout shift. The readout
    skeleton is baked only for data-mode start slugs (editorial/interactive slugs
    render their own body synchronously, no async gap to reserve)."""
    title, blurb, mode = SLUG_META.get(start_slug, ("", "", "data"))
    return {
        "crumb": f"{esc(door)} / {esc(start_slug)}",
        "title": esc(title),
        "blurb": esc(blurb),
        "readout": skeleton_readout_html() if mode == "data" else "",
    }


# Shared footer — the single source of truth is v4_chrome.site_footer() (#1009).
# Per-pillar since #1475: the footer wayfinder marks the reader's loop station, so it
# takes the SAME door the topbar's doors nav marks for this pillar.
def footer_for(nav_key: str) -> str:
    return site_footer(current_door=_ACTIVE_KEY_TO_DOOR.get(nav_key))


# #420/#595: per-slug OG card. A slug with its own data-driven card (drawn daily by the
# og-image sweep through the #595 engine) points its social preview at that card instead
# of the generic home card. Default remains og-home.png.
# #1237: the og-image sweep (lambdas/web/og_image_lambda.py PAGES) draws a fresh
# per-topic card daily; wire each evidence slug that has one so the link preview shows
# real topic numbers instead of the generic home card. tests/test_og_card_coverage.py
# is the regression guard — every card in PAGES must be referenced by a non-legacy page.
OG_CARD_BY_SLUG = {
    "character": "og-character.png",
    "sleep": "og-sleep.png",
    "glucose": "og-glucose.png",
    "training": "og-training.png",
    "nutrition": "og-nutrition.png",
    "mind": "og-mind.png",
    "labs": "og-labs.png",
    "experiments": "og-experiments.png",
    "wall": "og-fingerprint.png",  # #1379 — the wall shares the day's deterministic mark card
}


JUDGE_CAL_ARTIFACT = Path(__file__).resolve().parent.parent / "site" / "data" / "judge_calibration.json"


def judge_calibration_block() -> dict | None:
    """#1374 AC2 — the quality-gate judge's own sensitivity/specificity, inlined.

    Read from the artifact `tests/judge_calibration.py --publish` writes, so the
    published figures cannot be hand-typed here and drift from the measurement.
    Inlined into the shell rather than fetched because the evidence pages navigate
    between topics client-side: a topic-scoped fetch would leave the panel empty on
    every arrival except a cold load of /method/calibration/ itself.

    A COMPACT projection — the full record (per-error scores, the margin analysis,
    the separability finding) stays at /data/judge_calibration.json, which the panel
    links to. Absent artifact ⇒ None ⇒ the panel renders its honest
    "not measured" state, never a stale hardcoded number.
    """
    try:
        art = json.loads(JUDGE_CAL_ARTIFACT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {
        "measured_at": art.get("measured_at"),
        "instrument": art.get("instrument"),
        "corpus_n": (art.get("corpus") or {}).get("n_total"),
        "figures": art.get("figures") or {},
        "must_ship_with": art.get("must_ship_with") or [],
        "margin_verdict": (art.get("margin") or {}).get("verdict"),
        "margin_reason": ((art.get("margin") or {}).get("reasons") or [""])[0],
    }


def shell(start_slug: str, canonical: str, title: str, desc: str, pillar, proof: str = "", og: dict | None = None) -> str:
    # #3048: build-time page data ships as ONE non-executable JSON island
    # (type="application/json" needs no script-src allowance) read by
    # assets/js/page_data.js — the hardened CSP has no 'unsafe-inline'.
    # "</" is escaped inside the payload so no JSON string can close the tag.
    judge_cal = judge_calibration_block() if any(s.get("slug") == "calibration" for s in registry_json(pillar["groups"])) else None
    registry = registry_json(pillar["groups"])
    lead = pillar.get("lead")
    if lead:
        # #4182: the lead topic is the rail's first tile, so its group becomes the first
        # tab (the group tabs follow first appearance); every other tile keeps its
        # registry order.
        registry = [e for e in registry if e["slug"] == lead] + [e for e in registry if e["slug"] != lead]
    page_data = {
        "registry": registry,
        "start": start_slug,
        "base": pillar["base"],
        "door": pillar["door"],
        "title": pillar["title"],
    }
    if judge_cal is not None:
        page_data["judge_calibration"] = judge_cal
    page_data_json = json.dumps(page_data).replace("</", "<\\/")
    og_image = f"https://averagejoematt.com/assets/images/{OG_CARD_BY_SLUG.get(start_slug, 'og-home.png')}"
    # #1395: the door HUBS carry a data-driven OG override (a dated, falsifiable number
    # in the title/description) + a <noscript> static core; the topic shells keep the
    # topical title/desc + per-slug card. `og` is a scripts/v4_proof._og_tags() dict.
    og_title = title
    og_desc = desc
    if og:
        og_title = og.get(("property", "og:title"), title)
        og_desc = og.get(("property", "og:description"), desc)
        og_image = og.get(("property", "og:image"), og_image)
    # Empty proof must leave the topic shells byte-identical (no stray blank line — it
    # would needlessly diff all ~48 topic pages and could conflict across concurrent PRs).
    proof_slot = f"{proof}\n    " if proof else ""
    pf = prefill_main(start_slug, pillar["door"])
    return f"""<!DOCTYPE html>
<html lang="en" data-door="{pillar["door"]}">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
  <title>{esc(title)}</title>
  <meta name="description" content="{esc(desc)}">
{robots_meta(canonical)}  <link rel="canonical" href="https://averagejoematt.com{canonical}">
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="averagejoematt">
  <meta property="og:url" content="https://averagejoematt.com{canonical}">
  <meta property="og:title" content="{esc(og_title)}">
  <meta property="og:description" content="{esc(og_desc)}">
  <meta property="og:image" content="{og_image}">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="{esc(og_title)}">
  <meta name="twitter:description" content="{esc(og_desc)}">
  <link rel="icon" href="/favicon.ico">
  {FONTS}
  <link rel="stylesheet" href="/assets/css/tokens.css">
  <link rel="stylesheet" href="/assets/css/evidence.css">
  {THEME}
  {MOTION_HEAD}
</head>
<body>
  <a class="skip" href="#ev">Skip to the content</a>
  {topbar(pillar["nav_key"], pillar["door"])}
  <main id="ev" class="ev-app">
    <div class="page-hero">
      <p class="ph-kicker label">{pillar["kicker"]}</p>
      <p class="hero-day label" data-bind="genesisStamp" data-reserve-line></p>
      <h1 class="ph-title">{esc(pillar["h1"])}</h1>
      <p class="ph-promise">{esc(pillar["lede"])}</p>
      {loop_ribbon(pillar["door"])}
    </div>
    {proof_slot}<nav class="ev-tabs" data-tabs aria-label="Sections"></nav>
    <div class="ev-layout">
      <aside class="ev-side" data-side aria-label="Topics"></aside>
      <section class="ev-main" data-main data-slug="{esc(start_slug)}">
        <p class="ev-crumbs" data-crumb>{pf["crumb"]}</p>
        <h2 class="topic-h1" data-title>{pf["title"]}</h2>
        <p class="topic-lede" data-blurb>{pf["blurb"]}</p>
        <div class="readout" data-readout>{pf["readout"]}</div>
        <p class="deeper" data-deeper></p>
      </section>
    </div>
  </main>
  {footer_for(pillar["nav_key"])}
  <script type="application/json" id="page-data">{page_data_json}</script>
  {MOTION_SCRIPT}
  <script type="module" src="/assets/js/evidence.js"></script>
</body>
</html>
"""


def main() -> int:
    total = 0
    for pillar in PILLARS:
        out = Path("site") / pillar["dir"]
        out.mkdir(parents=True, exist_ok=True)
        slugs = [r[0] for r in REGISTRY if r[3] in pillar["groups"]]
        if not slugs:
            continue
        # uplevel P4: the Data door lands on its RICHEST readout (the weight cockpit —
        # silhouette + rungs + cone), not registry-first "Vitals" whose sparse "fills
        # in" placeholders made the worst first impression on the page. Other pillars
        # keep registry order. Hash deep-links still win in evidence.js.
        first = "physical" if (pillar["dir"] == "data" and "physical" in slugs) else slugs[0]
        # #4182: a pillar may name a `lead` topic — the hub opens on it and the rail
        # starts with it (the Method hub leads with "The wrong page": every time the
        # machine was wrong is the promise its lede makes).
        if pillar.get("lead") in slugs:
            first = pillar["lead"]
        # #1395: the Data + Protocols HUBS get a <noscript> static core (real headline
        # numbers + as-of) and a data-driven OG override, so the crawler / no-JS / unfurl
        # view is real content, not a blank shell. Method is footer-tier (no unfurl
        # surface) and keeps the plain shell. Best-effort: an offline build (both API and
        # snapshot empty) yields "" and the hub ships without the block, never a fake.
        hub_proof, hub_og = "", None
        if pillar["dir"] == "data":
            summary = load_data_sources()
            hub_proof, hub_og = data_block_html(summary), data_og(summary)
        elif pillar["dir"] == "protocols":
            summary = load_protocols()
            hub_proof, hub_og = protocols_block_html(summary), protocols_og(summary)
        _apply_chrome.write_page(  # #3721
            out / "index.html",
            shell(first, pillar["base"], f"The {pillar['title']} — averagejoematt", pillar["lede"], pillar, proof=hub_proof, og=hub_og),
        )
        n = 0
        for slug, title, blurb, group, *rest in REGISTRY:
            if group not in pillar["groups"]:
                continue
            if "external" in rest[4:]:
                # #1392: curated page, built by its own script — writing the archive
                # shell here would clobber it (the stored-artifact-regen trap).
                continue
            d = out / slug
            d.mkdir(parents=True, exist_ok=True)
            _apply_chrome.write_page(  # #3721
                d / "index.html",
                shell(slug, f"{pillar['base']}{slug}/", f"{title} — The {pillar['title']} — averagejoematt", blurb, pillar),
            )
            n += 1
        total += n
        print(f"  {pillar['base']}: index + {n} topic shells")
    print(f"archive app: {total} topic shells across {len(PILLARS)} pillars (data · protocols · method).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
