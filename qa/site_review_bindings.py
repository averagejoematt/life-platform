#!/usr/bin/env python3
"""
site_review_bindings.py — the page→endpoint binding map for the holistic site review.

Single source of truth for "which /api/* endpoints render the numbers on this page",
so the review (qa/site_review.py + the /site-review skill) can corroborate what a
page DISPLAYS against the data it's BUILT FROM, and cross-check the same metric across
pages that should agree.

Three sources are reconciled here (see the Plan-agent findings):
  • Evidence topic → PRIMARY endpoint is generated from scripts/v4_build_evidence.REGISTRY
    at import time, so it can never drift from the live build.
  • Evidence SECONDARY endpoints (a renderer pulls more than its primary) + the
    Cockpit/Story/Home bindings are hand-curated from the JS modules (cited inline).
  • `metrics` lists ONLY the JSON paths whose response shape has been VERIFIED live
    (journey / snapshot / character / pulse). The cross-page consistency check fires
    only for a canonical metric seen from ≥2 distinct endpoints, so under-claiming here
    is safe (no false positives); over-claiming an unverified path is not.

`metrics` entry shape: {"name": <canonical cross-page key>, "path": <dotted path in THIS
endpoint's JSON>}. The canonical name groups observations across endpoints; the path says
where to read it in each. NB: /api/snapshot double-nests (journey.journey.*,
character.character.*) — verified 2026-06-20.

No third-party deps. Importable by qa/site_review.py and (later) the Phase-2 Lambda.
Run directly for the drift self-check:  python3 qa/site_review_bindings.py
"""

from __future__ import annotations

import os
import re
import sys

# ── Per-metric agreement tolerance for the cross-page consistency check ───────
#   key = canonical metric name; value = max allowed abs delta between endpoints.
#   weight: same-day weigh-in rounding ≈ 0.1 lb. counts/levels: exact. ratios: 0.5pp.
METRIC_TOLERANCE = {
    "current_weight_lbs": 0.1,
    "weight_lbs": 0.1,
    "lost_lbs": 0.5,
    "progress_pct": 0.5,
    "level": 0.0,
    "day_number": 0.0,
}


# ── Evidence primary endpoints, generated from the live build registry ────────
def _evidence_primary():
    """slug -> primary endpoint, for data-mode evidence topics (from REGISTRY)."""
    here = os.path.dirname(os.path.abspath(__file__))
    scripts = os.path.join(here, "..", "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import v4_build_evidence as v  # noqa: E402

    out = {}
    for row in v.REGISTRY:
        slug, mode, endpoint = row[0], row[4], row[5]
        if mode == "data" and endpoint:
            out[slug] = endpoint
    return out


EVIDENCE_PRIMARY = _evidence_primary()

# Secondary endpoints an evidence renderer fetches BEYOND its primary
# (hand-curated from site/assets/js/evidence.js renderers; cite the renderer).
EVIDENCE_SECONDARY = {
    "character": ["/api/character_calibration"],  # #1409 felt-reality card — evidence_character.js:renderCharacter
    "physical": ["/api/weight_progress", "/api/journey"],  # evidence.js:renderPhysical
    "training": ["/api/strength_benchmarks", "/api/weekly_physical_summary", "/api/workouts"],  # renderTraining
    "sleep": ["/api/circadian"],  # renderSleep (#487: /api/sleep_reconciliation retired)
    "glucose": ["/api/meal_glucose"],  # renderGlucose (#2327: /api/meal_responses retired)
    "nutrition": ["/api/frequent_meals", "/api/protein_sources", "/api/meal_glucose"],  # renderNutrition · #4182 fold's blood-sugar line
    "habits": ["/api/habit_registry"],  # renderHabits
}

# Story intent per evidence topic — "what is this topic FOR" (the discoverer/skeptic door).
_EVIDENCE_INTENT = {
    "vitals": "today's body at a glance — the honest pulse",
    "physical": "the composition the scale hides — fat vs lean, biological age",
    "labs": "the inside view wearables can't see — 153 biomarkers over time",
    "glucose": "what food actually does to him — CGM married to meals",
    "sleep": "the recovery the training is borrowing against",
    "training": "the work going in — volume, zone-2, strength",
    "nutrition": "the deficit, honestly — calories, protein, adherence",
    "habits": "the small daily behaviours that compound",
    "board": "the AI team's current read — priority, actions, predictions",
    "pipeline": "does the data even arrive — source freshness, nothing hidden",
    "intelligence": "what the machine has discovered — FDR-corrected correlations",
    "predictions": "calls on the record — falsifiable, scored later",
    "scenarios": "what tends to follow days like the one you pick — correlative by design",
    "benchmarks": "him vs age-band and centenarian targets",
}

# ── The binding map ───────────────────────────────────────────────────────────
# Order = the narrative walk order the skill uses. door ∈ {home,cockpit,story,evidence}.
PAGE_BINDINGS = [
    {
        # #4588 cut-over: the kit front page (site/assets/js/ck_pages.js, data-ck-page="front") reads
        # /api/edition; the v5 home's /api/journey + /api/character reads moved with it to the
        # reference copy, which is out of the review. The front page's weight and level come from
        # the edition wire (today's weigh-in and the sheet block), so the cross-page check still
        # sees the front page beside the cockpit's /api/snapshot.
        "path": "/",
        "name": "Home (the dated edition)",
        "door": "home",
        "narrative_order": 1,
        "story_intent": "the hook: a dated edition of one man's public weight-loss experiment, with AI coaches whose every call is graded",
        "endpoints": [
            {
                "url": "/api/edition",
                "role": "primary",
                "metrics": [
                    {"name": "current_weight_lbs", "path": "blocks.today.data.weight_lbs"},
                    {"name": "level", "path": "blocks.sheet.data.character.level"},
                ],
            },
        ],
    },
    {
        "path": "/start/",
        "name": "Start here",
        "door": "home",
        "narrative_order": 101,  # #4588: one tap from the front page; after the v5 order, which is unchanged
        "story_intent": "the story in two minutes: who he is, what has happened so far, what is open now",
        "endpoints": [
            {"url": "/api/edition", "role": "primary", "metrics": []},
            {"url": "/journal/posts.json", "role": "secondary", "metrics": []},
            {"url": "/api/timeline", "role": "secondary", "metrics": []},
        ],
    },
    {
        "path": "/coaches/",
        "name": "The AI coaches",
        "door": "home",
        "narrative_order": 102,  # #4588: one tap from the front page
        "story_intent": "the coaches' graded record beside a simple guess, the team, one hit and one miss, this week's bet",
        "endpoints": [
            {"url": "/api/edition", "role": "primary", "metrics": []},
            {"url": "/api/coaches", "role": "secondary", "metrics": []},
            {"url": "/api/coach_docket", "role": "secondary", "metrics": []},
            {"url": "/api/calls", "role": "secondary", "metrics": []},
        ],
    },
    {
        "path": "/cockpit/",
        "name": "Cockpit",
        "door": "cockpit",
        "narrative_order": 2,
        "story_intent": "am I winning, and what is the one thing right now (the daily tool)",
        "endpoints": [  # site/assets/js/cockpit.js header + scope reads
            {
                "url": "/api/snapshot",
                "role": "primary",
                "metrics": [
                    {"name": "current_weight_lbs", "path": "journey.journey.current_weight_lbs"},
                    {"name": "lost_lbs", "path": "journey.journey.lost_lbs"},
                    {"name": "progress_pct", "path": "journey.journey.progress_pct"},
                    {"name": "level", "path": "character.character.level"},
                ],
            },
            {"url": "/api/weekly_priority", "role": "primary", "metrics": []},
            {"url": "/api/circadian", "role": "secondary", "metrics": []},
            {"url": "/api/journey_timeline", "role": "secondary", "metrics": []},
            {"url": "/api/achievements", "role": "secondary", "metrics": []},
            {"url": "/api/coach_analysis?domain=sleep", "role": "lazy", "metrics": []},  # disclosure
            {"url": "/api/observatory_week?domain=sleep", "role": "lazy", "metrics": []},  # week scope
            # Since-your-last-visit strip (2026-07-02): fetched only for a returning
            # visitor with a >=12h localStorage gap — conditional, so "lazy".
            {"url": "/api/changes-since", "role": "lazy", "metrics": []},
        ],
    },
    {
        # #4588 cut-over: /story/ is the kit story page (ck_pages.js, data-ck-page="story"): the latest
        # chapter and its podcast, then every chapter. The v4 hub's reads live on the reference copy.
        "path": "/story/",
        "name": "Story (the chapters)",
        "door": "story",
        "narrative_order": 3,
        "story_intent": "the narration: the latest weekly chapter and its podcast, then every chapter in order",
        "endpoints": [
            {"url": "/api/edition", "role": "primary", "metrics": []},
            {"url": "/journal/posts.json", "role": "primary", "metrics": []},
            {"url": "/panelcast/episodes.json", "role": "secondary", "metrics": []},
            {"url": "/podcast/episodes.json", "role": "secondary", "metrics": []},  # #1121 per-article read-aloud join
            {"url": "/journal/posts.json", "role": "secondary", "metrics": []},
            {"url": "/api/journey_timeline", "role": "secondary", "metrics": []},
        ],
    },
    {
        "path": "/story/chronicle/",
        "name": "Story · chronicle",
        "door": "story",
        "narrative_order": 4,
        "story_intent": "the weekly essay — Elena Voss narrates the week",
        "endpoints": [
            {"url": "/chronicle/posts.json", "role": "primary", "metrics": []},
            {"url": "/podcast/episodes.json", "role": "secondary", "metrics": []},  # #1121 per-article read-aloud join
        ],
    },
    {
        "path": "/story/journal/",
        "name": "Story · journal",
        "door": "story",
        "narrative_order": 5,
        "story_intent": "in his own words — the unmediated daily voice",
        "endpoints": [{"url": "/journal/posts.json", "role": "primary", "metrics": []}],
    },
    {
        "path": "/story/about/",
        "name": "Story · about",
        "door": "story",
        "narrative_order": 6,
        "story_intent": "who this is and why — the premise and the promise",
        "endpoints": [],  # editorial
    },
    {
        "path": "/story/attempts/",
        "name": "Story · the attempts",
        "door": "story",
        "narrative_order": 5.5,
        "story_intent": "the serial restarter's ledger — every attempt, its cause of death, and what changed; day-1 emptiness framed as stakes (#1375)",
        "endpoints": [
            {"url": "/api/survival", "role": "primary", "metrics": []},
            {"url": "/api/cycle_compare", "role": "secondary", "metrics": []},
        ],
    },
    {
        "path": "/story/agents/",
        "name": "Story · the agents",
        "door": "story",
        "narrative_order": 6.5,
        "story_intent": "the honesty machinery made visible — the watchdog agents policing the platform's own AI, and a weekly readout of what they caught (#399)",
        "endpoints": [{"url": "/api/agent_activity", "role": "primary", "metrics": []}],
    },
    {
        # #1846: the consent-gated diary shelf — the spoken counterpart of "in my own
        # words" (5), so narrative_order 5.2 seats it right beside the written channel
        # and ahead of the attempts ledger (5.5). Live endpoint, unlike theme-river.
        "path": "/story/diary/",
        "name": "Story · the diary shelf",
        "door": "story",
        "narrative_order": 5.2,
        "story_intent": "the spoken diary, only where he cleared it — dated cards with the day-mark and the lines he marked publishable; unconsented entries are invisible but counted, so the reader sees the shape of what is held back (#1846)",
        "endpoints": [{"url": "/api/diary_shelf", "role": "primary", "metrics": []}],
    },
    # #1427: three more /story/ pages joined visual_qa.PAGES.
    {
        "path": "/story/build/",
        "name": "Story · build dispatches",
        "door": "story",
        "narrative_order": 88,
        "story_intent": (
            "the build-in-public log — merged+deployed work only, never plans (#380/#736); "
            "also the fork-me front door: the page hands a builder the machine-readable stack "
            "manifest and its schema, so 'fork the architecture, not the data' is reachable "
            "without already knowing the URL (#2541)"
        ),
        # #2541: linked, not fetched — the editorial feed itself is still baked/JS-rendered.
        # Declared so the review corroborates that the door the page opens actually answers.
        "endpoints": [{"url": "/data/stack.json", "role": "primary", "metrics": []}],
    },
    {
        # #1399: the remediation agent's public track record
        "path": "/story/build/agent-review/",
        "name": "Story · the agent's performance review",
        "door": "story",
        "narrative_order": 100,
        "story_intent": "the self-healing agent gets the same public track record as the coaches — computed from its own audit log, security items allowlist-excluded (R22)",
        "endpoints": [{"url": "/story/build/agent-review/track-record.json", "role": "primary", "metrics": []}],  # build-time baked sidecar
    },
    {
        "path": "/story/panel/",
        "name": "Story · panelcast",
        "door": "story",
        "narrative_order": 89,
        "story_intent": "the no-touch podcast pipeline made listenable — weekly episodes over the chronicle (ADR-135)",
        "endpoints": [{"url": "/panelcast/episodes.json", "role": "primary", "metrics": []}],
    },
    {
        "path": "/story/timeline/",
        "name": "Story · timeline",
        "door": "story",
        "narrative_order": 90,
        "story_intent": "the whole arc on one axis — every dispatch/chronicle/journal entry plotted against the experiment day",
        "endpoints": [{"url": "/api/timeline", "role": "primary", "metrics": []}],
    },
    {
        # #1672 (The Social Membrane, epic #1668)
        "path": "/story/broadcast/",
        "name": "Story · broadcast",
        "door": "story",
        "narrative_order": 90.5,
        "story_intent": "the platform's self-hosted copy of Matthew's public voice — facade cards of his cleared, human-origin posts",
        "endpoints": [{"url": "/api/broadcast", "role": "primary", "metrics": []}],
    },
    {
        # #1679 (epic #1668 S11) — the provenance view of the Broadcast feed above.
        # narrative_order 90.55: between broadcast (90.5) and horizons (90.6), globally-unique.
        "path": "/story/membrane/",
        "name": "Story · membrane",
        "door": "story",
        "narrative_order": 90.55,
        "story_intent": "the loop made observable — what went out under the platform's name, what came back as his own voice, and the origin membrane that keeps the second from being an echo of the first",
        "endpoints": [{"url": "/api/membrane", "role": "primary", "metrics": []}],
    },
    {
        # #1707 (epic #1686 S3) — Horizons on the DATA door (near the reading shelf).
        # narrative_order 90.6: unused (broadcast=90.5, next is 91), globally-unique.
        "path": "/data/horizons/",
        "name": "Data · horizons",
        "door": "data",
        "narrative_order": 90.6,
        "story_intent": "the coach broadening the aperture — a weekly media pick, then a grounded retrospective on why it went out",
        "endpoints": [{"url": "/api/horizons", "role": "primary", "metrics": []}],
    },
    {
        "path": "/journal/essays/org-chart-of-one/",
        "name": "Essay · The Org Chart of One",
        "door": "story",
        "narrative_order": 96,
        "story_intent": "a standalone published essay — the one-person-as-org-chart framing of the whole project",
        "endpoints": [],  # editorial
    },
    # Door 4 "The Coaching" (/coaching/) — promoted out of Story (2026-06-20). narrative_order
    # keeps it story-adjacent (7.x via 71-73 to avoid renumbering the evidence block at 10-22).
    {
        "path": "/coaching/",
        "name": "Coaching · The Read (default)",
        "door": "coaching",
        "narrative_order": 71,
        "story_intent": "what the AI board is saying about you right now — the priority, the disagreements, each coach's live read",
        "endpoints": [
            {"url": "/api/coaching-dashboard", "role": "primary", "metrics": []},
            {"url": "/api/coach_team", "role": "primary", "metrics": []},
            {"url": "/api/weekly_priority", "role": "secondary", "metrics": []},
        ],
    },
    {
        # #1441: the fragmentless base page joined the visual sweep (its screenshot
        # is the ai_surface archive artifact) — it auto-selects the first roster
        # coach, so its data surface is the roster + that coach's read.
        "path": "/coaching/by-coach/",
        "name": "Coaching · By Coach",
        "door": "coaching",
        "narrative_order": 71.9,
        "story_intent": "each coach's read on your data — the per-coach entry point (defaults to the first roster coach)",
        "endpoints": [
            {"url": "/api/coaches", "role": "primary", "metrics": []},
            {"url": "/api/coach_team", "role": "secondary", "metrics": []},
        ],
    },
    {
        "path": "/coaching/by-coach/#physical_coach",
        "name": "Coaching · By Coach (read-on-data, deep-link)",
        "door": "coaching",
        "narrative_order": 72,
        "story_intent": "a coach's read sitting on top of the actual domain data — cardio/lifts/volume this week (the merged Performance seat since 2026-08-10)",
        "endpoints": [
            {"url": "/api/coach/physical_coach", "role": "primary", "metrics": []},
            {"url": "/api/coach_analysis?domain=training", "role": "primary", "metrics": []},
            {"url": "/api/observatory_week?domain=training", "role": "secondary", "metrics": []},
        ],
    },
    {
        "path": "/coaching/by-coach/#eli_marsh",
        "name": "Coaching · By Coach (head coach, lead tier)",
        "door": "coaching",
        "narrative_order": 72.1,
        "story_intent": "the head coach's program page — philosophy, cast sheet, and an honest-empty live record (he files no domain stances)",
        "endpoints": [
            {"url": "/api/coach/eli_marsh", "role": "primary", "metrics": []},
            {"url": "/api/coaches", "role": "secondary", "metrics": []},
        ],
    },
    {
        "path": "/coaching/scorecard/",
        "name": "Coaching · Scorecard (graded track record)",
        "door": "coaching",
        "narrative_order": 72.3,
        "story_intent": "the board's falsifiable record — every coach call graded confirmed/refuted/open by the evaluator",
        "endpoints": [{"url": "/api/predictions", "role": "primary", "metrics": []}],
    },
    {
        "path": "/coaching/team/",
        "name": "Coaching · The Team (roster/config)",
        "door": "coaching",
        "narrative_order": 72.5,
        "story_intent": "who the coaches are — personalities, voice, how each is built (reference)",
        "endpoints": [{"url": "/api/coaches", "role": "primary", "metrics": []}],
    },
    {
        "path": "/coaching/lab-notes/",
        "name": "Coaching · AI lab notes",
        "door": "coaching",
        "narrative_order": 73,
        "story_intent": "the Third Wall — the AI's weekly read against Matthew's response",
        "endpoints": [{"url": "/api/field_notes", "role": "primary", "metrics": []}],
    },
    # #1427: three more /coaching/ pages joined visual_qa.PAGES.
    {
        "path": "/coaching/coaches/",
        "name": "Coaching · The Team (legacy slug)",
        "door": "coaching",
        "narrative_order": 92,
        "story_intent": "who the coaches are, at the pre-promotion URL — kept 200 for old links/bookmarks",
        "endpoints": [{"url": "/api/coach_team", "role": "primary", "metrics": []}],
    },
    {
        "path": "/coaching/qa/",
        "name": "Coaching · Reader Q&A",
        "door": "coaching",
        "narrative_order": 93,
        "story_intent": "reader questions put to the board, answered on the record",
        "endpoints": [],  # editorial — moderated Q&A, not a live-data render
    },
    {
        "path": "/coaching/read/",
        "name": "Coaching · The Read",
        "door": "coaching",
        "narrative_order": 94,
        "story_intent": "the coaching door's long-form explainer of what 'the read' means",
        "endpoints": [],  # editorial
    },
    {
        "path": "/data/",
        "name": "Evidence hub",
        "door": "evidence",
        "narrative_order": 9,
        "story_intent": "the browsable archive — does the data hold up, can you copy it",
        "endpoints": [],  # the hub itself is a shell; topics carry the data
    },
]


def _build_evidence_bindings():
    """Append a binding for each evidence topic the visual sweep covers.

    Derived from THE page registry (qa/qa_manifest.py, #1426) — the archive
    pages carrying a visual def — so coverage matches the screenshots by
    construction; primary endpoint comes from REGISTRY, secondary from the
    hand-curated map above.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    # #1426: topic coverage now derives from THE page registry — the archive
    # pages in the visual sweep (qa_manifest entries with a visual def), same
    # lockstep as before but with the manifest as the one source.
    import qa_manifest  # noqa: E402

    swept = {
        p["path"]
        for p in qa_manifest.MANIFEST
        # topic pages only — the bare /data/ + /method/ hubs bind separately below
        if p.get("visual") and len(p["path"].strip("/").split("/")) == 2 and p["path"].split("/")[1] in ("data", "method")
    }
    evidence_topics = [p.strip("/").split("/")[1] for p in sorted(swept) if p.startswith("/data/")]
    method_topics = [p.strip("/").split("/")[1] for p in sorted(swept) if p.startswith("/method/") and p != "/method/character/"]

    order = 10
    for base, door, topics in (
        ("/data", "evidence", evidence_topics),
        ("/method", "method", method_topics),
    ):
        for slug in topics:
            endpoints = []
            primary = EVIDENCE_PRIMARY.get(slug)
            if primary:
                endpoints.append({"url": primary, "role": "primary", "metrics": []})
            for sec in EVIDENCE_SECONDARY.get(slug, []):
                endpoints.append({"url": sec, "role": "secondary", "metrics": []})
            PAGE_BINDINGS.append(
                {
                    "path": f"{base}/{slug}/",
                    "name": f"{'Evidence' if door == 'evidence' else 'Method'} · {slug}",
                    "door": door,
                    "narrative_order": order,
                    "story_intent": _EVIDENCE_INTENT.get(slug, f"the {slug} evidence"),
                    "endpoints": endpoints,
                }
            )
            order += 1


# v5 pillars the visual_qa sweep covers beyond the /data/ topics: the Protocols hub
# and the Method character explainer (door-coverage for protocols + method).
PAGE_BINDINGS.append(
    {
        "path": "/protocols/",
        "name": "The Protocols",
        "door": "protocols",
        "narrative_order": 80,
        "story_intent": "the levers — what gets changed to move the data",
        "endpoints": [{"url": "/api/supplements", "role": "primary", "metrics": []}],
    }
)
PAGE_BINDINGS.append(
    {
        "path": "/method/character/",
        "name": "Method · the character",
        "door": "method",
        "narrative_order": 81,
        "story_intent": "what the character level means — 7 pillars, 100 levels, 5 tiers",
        "endpoints": [],
    }
)
# #1427: the /method/ hub itself + /gear/ (footer "Technology" grouping) joined visual_qa.PAGES.
PAGE_BINDINGS.append(
    {
        "path": "/method/",
        "name": "Method hub",
        "door": "method",
        "narrative_order": 91,
        "story_intent": "the browsable archive of how the machine is built — does the pipeline hold up",
        "endpoints": [],  # the hub itself is a shell; topics carry the data
    }
)
PAGE_BINDINGS.append(
    {
        "path": "/gear/",
        "name": "The Gear",
        "door": "method",
        "narrative_order": 95,
        "story_intent": "the literal input list — every device/app feeding the platform, generated from source_registry.py",
        "endpoints": [],  # generated static page — no live fetch, the registry IS the data
    }
)
# S2 protocols uplevel (2026-07): the three upleveled topic pages joined visual_qa.PAGES.
PAGE_BINDINGS.append(
    {
        "path": "/protocols/experiments/",
        "name": "Protocols · experiments",
        "door": "protocols",
        "narrative_order": 83,
        "story_intent": "the N=1 instrument — the program arc, running progress, effect-size receipts",
        "endpoints": [
            {"url": "/api/experiments", "role": "primary", "metrics": []},
            {"url": "/api/experiment_synthesis", "role": "secondary", "metrics": []},
        ],
    }
)
PAGE_BINDINGS.append(
    {
        "path": "/protocols/challenges/",
        "name": "Protocols · challenges",
        "door": "protocols",
        "narrative_order": 84,
        "story_intent": "time-boxed challenges — the check-in grid, evidence, XP earned",
        "endpoints": [{"url": "/api/challenges", "role": "primary", "metrics": []}],
    }
)
PAGE_BINDINGS.append(
    {
        "path": "/protocols/supplements/",
        "name": "Protocols · supplements",
        "door": "protocols",
        "narrative_order": 85,
        "story_intent": "what's taken vs what's swallowed — evidence, adherence, the dissent",
        "endpoints": [{"url": "/api/supplements", "role": "primary", "metrics": []}],
    }
)
# #1427: the two remaining archive-generated protocols topics joined visual_qa.PAGES.
PAGE_BINDINGS.append(
    {
        "path": "/protocols/protocols/",
        "name": "Protocols · protocols",
        "door": "protocols",
        "narrative_order": 86,
        "story_intent": "the standing rules of the experiment — what's fixed, what's allowed to flex",
        "endpoints": [{"url": EVIDENCE_PRIMARY.get("protocols", "/api/protocols"), "role": "primary", "metrics": []}],
    }
)
PAGE_BINDINGS.append(
    {
        "path": "/protocols/discoveries/",
        "name": "Protocols · discoveries",
        "door": "protocols",
        "narrative_order": 87,
        "story_intent": "what changed the plan — the discoveries that fed back into the protocol",
        "endpoints": [{"url": EVIDENCE_PRIMARY.get("discoveries", "/api/discoveries"), "role": "primary", "metrics": []}],
    }
)
PAGE_BINDINGS.append(
    {
        "path": "/mind/",
        "name": "Mind · the reading shelf (ADR-097)",
        "door": "mind",
        "narrative_order": 82,
        "story_intent": "becoming a reader, measured by what he kept — the shelf, the roundedness, the habit",
        "endpoints": [
            {"url": "/api/reading_shelf", "role": "primary", "metrics": []},
            {"url": "/api/reading_overview", "role": "primary", "metrics": []},
        ],
    }
)
# #1427: the standalone utility pages (no live-data door of their own) joined visual_qa.PAGES.
# #5534 (2026-11-01, the v9 cut-over): the System door — how the platform works — four pages the build writes.
PAGE_BINDINGS.extend(
    [
        {
            "path": "/system/",
            "name": "System (v9)",
            "door": "method",
            "narrative_order": 103,
            "story_intent": "how the platform works: the coaches' graded record beside a simple guess, then the ledger, sources and methods",
            "endpoints": [
                {"url": "/api/coaches", "role": "primary", "metrics": []},
                {"url": "/api/predictions", "role": "secondary", "metrics": []},
            ],
        },
        {
            "path": "/system/ledger/",
            "name": "System · the ledger (v9)",
            "door": "method",
            "narrative_order": 104,
            "story_intent": "every prediction the coaches made, graded, with every correction and its original grade kept",
            "endpoints": [{"url": "/api/ledger_export", "role": "primary", "metrics": []}],
        },
        {
            "path": "/system/sources/",
            "name": "System · sources (v9)",
            "door": "method",
            "narrative_order": 105,
            "story_intent": "where each number comes from and how fresh it is",
            "endpoints": [{"url": "/api/source_freshness", "role": "primary", "metrics": []}],
        },
        {
            "path": "/system/everything-else/",
            "name": "Everything else on the site (v9 appendix)",
            "door": "method",
            "narrative_order": 106,
            "story_intent": "the footnote appendix: every kept page the four doors do not link, including the earlier front pages",
            "endpoints": [],  # editorial
        },
    ]
)
# #5585: the day pages are a route pattern, sampled at one fixed exemplar (qa/qa_manifest.py::_V9_SAMPLED names the
# same path) — every reading on it is /api/pulse_history's row for that date, against the exporter's own normals.
PAGE_BINDINGS.append(
    {
        "path": "/data/day/2026-10-16/",
        "name": "Data · one day, sampled (v9)",
        "door": "data",
        "narrative_order": 107,
        "story_intent": "one day since the start: what was recorded, each reading against its own recent normal, and the week it belongs to",
        "endpoints": [{"url": "/api/pulse_history", "role": "primary", "metrics": []}],
    }
)
# #5525: the chapter permalinks are a route pattern too, sampled at the same fixed exemplar _V9_SAMPLED names. The
# body is the published chapter as the exporter read it from the posts index (scripts/publish_snapshot.py).
PAGE_BINDINGS.append(
    {
        "path": "/story/week-06/",
        "name": "Story · one chapter permalink, sampled (v9)",
        "door": "story",
        "narrative_order": 107.5,
        "story_intent": "one published chapter as it was written, with the days it covers and where it sits in the story",
        "endpoints": [{"url": "/journal/posts.json", "role": "primary", "metrics": []}],
    }
)
# The Laboratory (L1, LAB_LIVE — owner GO 2026-11-09): /data/lab/ binds through the evidence-topic derivation above;
# its protocols page sits one level deeper, so it binds here. A static build from the publication snapshot.
PAGE_BINDINGS.append(
    {
        "path": "/data/lab/protocols/",
        "name": "Data · the Laboratory's protocols (v9)",
        "door": "data",
        "narrative_order": 108,
        "story_intent": "the supplement protocols: dose, timing, why, paused, and the evidence for and against each",
        "endpoints": [{"url": "/api/supplements", "role": "primary", "metrics": []}],
    }
)
# Findings over time (2026-11-11): each correlation pair the weekly run listed more than once, week by week.
PAGE_BINDINGS.append(
    {
        "path": "/data/lab/findings/",
        "name": "Data · the Laboratory's findings over time (v9)",
        "door": "data",
        "narrative_order": 112,
        "story_intent": "each correlation the weekly run listed in more than one week: how it held, with r and its interval each week",
        "endpoints": [{"url": "/api/discoveries", "role": "primary", "metrics": []}],
    }
)
# The Human Story (HS1, STORY_LIVE — owner GO 2026-11-09): the week-by-week timeline, a static build from the
# publication snapshot's approved, published installments. Never /story/timeline/ (the kept v8 page, bound above).
PAGE_BINDINGS.append(
    {
        "path": "/story/so-far/",
        "name": "Story · the story so far, week by week (v9)",
        "door": "story",
        "narrative_order": 109,
        "story_intent": "every program week with its days, and its installment where one was approved and published",
        "endpoints": [{"url": "/api/chapters", "role": "primary", "metrics": []}],
    }
)
# The Coaching Room's CR1 (room_public "cr1" — owner GO 2026-11-10): the coaches' verified record against a simple
# prediction that nothing changes, and "wrong this month". Static builds from the publication snapshot's calibration.json.
PAGE_BINDINGS.extend(
    [
        {
            "path": "/system/calibration/",
            "name": "System · the coaches, graded (CR1)",
            "door": "method",
            "narrative_order": 110,
            "story_intent": "the coaches' verified record on the forecasts that could be checked, against a simple prediction that nothing changes, with every excluded call and the uncertainty",
            "endpoints": [
                {"url": "/api/calibration", "role": "primary", "metrics": []},
                {"url": "/api/predictions", "role": "secondary", "metrics": []},
            ],
        },
        {
            "path": "/system/ledger/refuted/",
            "name": "System · wrong this month (CR1)",
            "door": "method",
            "narrative_order": 111,
            "story_intent": "the calls the coaches got wrong this month, as graded, with disputed and corrected grades set apart",
            "endpoints": [{"url": "/api/ledger_export", "role": "primary", "metrics": []}],
        },
    ]
)
# #6156: the rules-based platform forecast index — a fixed rule's weekly number against a guess that nothing changes;
# never a coach's call. Static build from the publication snapshot (forecasts.json, absent while the stream is dark).
PAGE_BINDINGS.append(
    {
        "path": "/system/forecasts/",
        "name": "System · the rules-based platform forecast",
        "door": "method",
        "narrative_order": 113,
        "story_intent": "the rules-based platform forecast, one a week from a fixed rule, each checked against a guess that nothing changes, and never a coach's call",
        "endpoints": [{"url": "/api/platform_forecasts", "role": "primary", "metrics": []}],
    }
)
PAGE_BINDINGS.append(
    {
        "path": "/privacy/",
        "name": "Privacy",
        "door": "utility",
        "narrative_order": 97,
        "story_intent": "the data-governance policy — what's collected, retained, and never made public",
        "endpoints": [],  # editorial
    }
)
# Sprint III (2026-11-14): the moments that explain it — a stranger's way in, built from the publication snapshot
# (journey, chapters, coaches, calibration, lab); each moment links its evidence.
PAGE_BINDINGS.append(
    {
        "path": "/story/moments/",
        "name": "Story · the moments that explain it (v9)",
        "door": "story",
        "narrative_order": 109.5,
        "story_intent": "the few documented moments that best explain the experiment so far, numbered on The Line, each tied to its evidence",
        "endpoints": [
            {"url": "/api/journey", "role": "primary", "metrics": []},
            {"url": "/api/chapters", "role": "primary", "metrics": []},
        ],
    }
)
# #6258 — the editorial release (owner authorisation, review 14, 2026-11-24): the featured path's two framing cards and its
# "What happens next" step, and the coaches introduced. Static builds from the publication snapshot.
PAGE_BINDINGS.extend(
    [
        {
            "path": "/story/start/rate-flag/",
            "name": "Story · start here, 1 of 3: The Rate Flag (v9)",
            "door": "story",
            "narrative_order": 108.1,
            "story_intent": "the featured path's first step: one ordinary week in November, framed, with a link into the chapter",
            "endpoints": [{"url": "/api/chapters", "role": "primary", "metrics": []}],
        },
        {
            "path": "/story/start/prologue/",
            "name": "Story · start here, 2 of 3: how it started (v9)",
            "door": "story",
            "narrative_order": 108.2,
            "story_intent": "the featured path's second step: the night before day one, framed, with a link into the prologue",
            "endpoints": [{"url": "/api/chapters", "role": "primary", "metrics": []}],
        },
        {
            "path": "/story/start/what-happens-next/",
            "name": "Story · what happens next (v9)",
            "door": "story",
            "narrative_order": 108.4,
            "story_intent": "three questions nobody can answer yet, each with the same current figures as the homepage, then the invitation to follow",
            "endpoints": [
                {"url": "/api/journey", "role": "primary", "metrics": []},
                {"url": "/api/calibration", "role": "secondary", "metrics": []},
            ],
        },
        {
            "path": "/system/coaches/",
            "name": "System · the coaches, introduced (v9)",
            "door": "method",
            "narrative_order": 110.5,
            "story_intent": "Park, Reyes and Webb in plain words, each with the record one level down, read live with its date",
            "endpoints": [{"url": "/api/calibration", "role": "primary", "metrics": []}],
        },
    ]
)
# #5920: the maintained policy at its own address — the owner's text from the generated twin (www/src/privacy/policy.json).
PAGE_BINDINGS.append(
    {
        "path": "/privacy/policy/",
        "name": "Privacy · the full policy (v9)",
        "door": "utility",
        "narrative_order": 97.5,
        "story_intent": "the full, current privacy policy: subscriber data, cookies and tracking, rights, the AI disclaimer, the permanence contract",
        # editorial; the live archive panel reads /archive/manifest.json + /archive/continuity.json (published documents,
        # not /api/* routes — qa/qa_manifest.py carries them as this row's api_deps, so the smoke's JSON-health sweep covers them)
        "endpoints": [],
    }
)
PAGE_BINDINGS.append(
    {
        "path": "/subscribe/",
        "name": "Subscribe",
        "door": "utility",
        "narrative_order": 98,
        "story_intent": "the follow-by-email opt-in — the reader-engagement funnel's front door",
        "endpoints": [],  # editorial + a client-side form; no page-render data fetch
    }
)
PAGE_BINDINGS.append(
    {
        "path": "/subscribe/confirm/",
        "name": "Subscribe · confirm",
        "door": "utility",
        "narrative_order": 99,
        "story_intent": "the confirm-email landing state — confirmed/already/expired/invalid/check-your-inbox, driven by query params",
        "endpoints": [],  # state comes from the confirm-link's own query params, not a fetch
    }
)

_build_evidence_bindings()


# ── Helpers ───────────────────────────────────────────────────────────────────
def bindings_for(path):
    """Return the binding record for a page path, or None."""
    for b in PAGE_BINDINGS:
        if b["path"] == path:
            return b
    return None


def all_endpoints():
    """Deduped list of every bound endpoint URL across all pages (stable order)."""
    seen, out = set(), []
    for b in PAGE_BINDINGS:
        for ep in b["endpoints"]:
            if ep["url"] not in seen:
                seen.add(ep["url"])
                out.append(ep["url"])
    return out


def metric_observations():
    """Map canonical metric name -> list of (page_path, endpoint_url, json_path).

    The plan for the consistency check: load each endpoint's captured JSON, read
    each declared path, and compare values for any metric seen from ≥2 endpoints.
    """
    obs = {}
    for b in PAGE_BINDINGS:
        for ep in b["endpoints"]:
            for m in ep.get("metrics", []):
                obs.setdefault(m["name"], []).append((b["path"], ep["url"], m["path"]))
    return obs


# ── Coverage guard: new doors must not silently escape the review ────────────────
# First path segment of a public route → its door.
_SEGMENT_TO_DOOR = {"": "home", "cockpit": "cockpit", "story": "story", "coaching": "coaching", "evidence": "evidence"}


def _sitemap_routes():
    """Public route paths from the generated sitemap — the authoritative indexable-page list."""
    here = os.path.dirname(os.path.abspath(__file__))
    sm = os.path.join(here, "..", "site", "sitemap.xml")
    if not os.path.exists(sm):
        return []
    with open(sm, encoding="utf-8") as f:
        txt = f.read()
    routes = []
    for loc in re.findall(r"<loc>([^<]+)</loc>", txt):
        m = re.match(r"https?://[^/]+(/.*)?$", loc.strip())
        routes.append(m.group(1) if (m and m.group(1)) else "/")
    return routes


def coverage_gaps():
    """Top-level doors that have public pages in the sitemap but NO PAGE_BINDINGS coverage.

    The door-level safety net: catches a whole new section/door shipped without QA
    registration (the /coaching/ blind spot, 2026-06-20). Per-page gaps inside the
    curated Evidence-topic subset are intentional and NOT flagged here.
    """
    bound_doors = {b["door"] for b in PAGE_BINDINGS}
    seen = set()
    for r in _sitemap_routes():
        seg = r.strip("/").split("/")[0] if r.strip("/") else ""
        door = _SEGMENT_TO_DOOR.get(seg)
        if door:
            seen.add(door)
    return sorted(seen - bound_doors)


# ── Drift self-check ────────────────────────────────────────────────────────────
def selfcheck():
    """Assert the binding map stays in sync with visual_qa.PAGES and REGISTRY.

    Returns (ok: bool, problems: list[str]). Run in __main__ and in the test suite.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import visual_qa  # noqa: E402

    problems = []
    bound_paths = {b["path"] for b in PAGE_BINDINGS}
    for pg in visual_qa.PAGES:
        if pg["path"] not in bound_paths:
            problems.append(f"PAGES path {pg['path']!r} has no PAGE_BINDINGS entry")

    # every evidence primary must equal the live REGISTRY endpoint
    for b in PAGE_BINDINGS:
        if b["door"] != "evidence" or b["path"] == "/data/":
            continue
        slug = b["path"].strip("/").split("/")[-1]
        want = EVIDENCE_PRIMARY.get(slug)
        got = next((e["url"] for e in b["endpoints"] if e["role"] == "primary"), None)
        if want and got != want:
            problems.append(f"evidence/{slug}: primary {got!r} != REGISTRY {want!r}")

    # narrative_order must be unique
    orders = [b["narrative_order"] for b in PAGE_BINDINGS]
    if len(orders) != len(set(orders)):
        problems.append("narrative_order values are not unique")

    # coverage: a new top-level door in the sitemap with no bindings is a blind spot
    for door in coverage_gaps():
        problems.append(
            f"sitemap has '{door}'-door pages but no PAGE_BINDINGS cover that door — " f"register them in visual_qa.PAGES + PAGE_BINDINGS"
        )

    return (not problems, problems)


if __name__ == "__main__":
    ok, problems = selfcheck()
    print(f"site_review_bindings: {len(PAGE_BINDINGS)} pages, {len(all_endpoints())} unique endpoints")
    print(f"cross-page metrics tracked: {sorted(metric_observations())}")
    if ok:
        print("✅ selfcheck passed — bindings in sync with visual_qa.PAGES and REGISTRY")
    else:
        print("❌ selfcheck FAILED:")
        for p in problems:
            print(f"   - {p}")
        sys.exit(1)
