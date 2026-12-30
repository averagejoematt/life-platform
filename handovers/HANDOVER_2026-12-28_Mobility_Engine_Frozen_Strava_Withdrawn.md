# Handover — 2026-12-28: the mobility engine ships and freezes; Strava's address change withdrawn

## Driving instruction
A joint wrap of the averagejoematt sessions open on 12-28, run by one integrator. The owner asked for issues, docs and the handover to be brought up to date so that every session can be closed. The at-rest model (ADR-175) still holds.

## What shipped (all merged to main and deployed)
- **Mobility engine** — a private, rule-based planner for stretching sessions, replacing a paid app that ends 2027-01-01. Reference: `docs/MOBILITY.md`, ADR-176.
  - #6726: the planner, its own data partition, and an optional timer page.
  - #6728: logging in plain words, one record per session, a link in the Hevy routine.
  - #6729: exercise descriptions, wider limitations, replanning when a limitation changes.
  - #6730: sessions adapt to how he feels, lifting, walking and cycling.
- **#6727**: old chapters in the RSS copies warn instead of failing the public-copies guard.
- **The Strava and Pillow changes** are described in the carried section below (PRs 6723 and 6725).

## Strava API — carried from its 2026-12-28 wrap note (verbatim, except that the withdrawn hostname is described)
Strava withdrew the address change it had announced for 2027-01-04. The host named then will not exist; the new base is `v3.api.strava.com`, and the date is still to be announced. #6723 turns off the date switch, so the Strava ingest keeps using `www.strava.com/api/v3`. It is deployed and verified in the live package. #6578 stays open to set the date when Strava confirms it.

Deploying it required #6725, a scoped pip-audit waiver for the Pillow ImageMath advisory GHSA-rr9w-vmjp-9cg9, which has no fixed release. Independent security and architecture reviews found ImageMath unreachable and no untrusted image decoding. Removal is tracked on #6722, with a review by 2027-03-31.

Lesson: a blocking advisory on a dev-only dependency stops every Lambda deploy from main, and the deploy dead-man does not alarm on it. After a merge, check that the main run's Deploy job actually ran.

## Read-only discovery session — carried verbatim
A read-only discovery session ran on 2026-12-28. It made no code, infrastructure, data or issue changes. Its output is private and held outside the repository. No open work for this repo.

## Owner decisions
- Mobility: the release is complete, "subject to real-world validation"; development is frozen until 2027-01-11, and the timer gets no further work until its complexity is shown to be worthwhile.
- Mobility: "ensure mobility records do not inadvertently affect existing strength training metrics, workout numbering or activity totals". Held by `tests/test_mobility_isolation.py`.
- RSS freshness: warn on old chapters. "Do not publish any of my unapproved Chronicle drafts to resolve this issue."
- Strava switch off: "yes". Pillow waiver, after two independent reviews: "approved".

## Verified live
- CI/CD run 52467109628 (d5169a88b): deploy, smoke, visual QA and integration green, no rollback.
- Mobility: trial plans run against the deployed tool; the timer page and its new clips return 200. Strength, computed-metrics and routine partitions hashed identical before and after.
- Strava: the downloaded live package has the switch off. CI/CD run 52363659750 green.
- #6715: the five newest scheduled runs of both workflows green at the new cadence. Closed.

## Gotchas
- **The site rebuild has two faults, and fixing the first exposed the second.** Its check refuses a program week that spans New Year, and treats missing heart data as a broken page. A green `site-deploy` does not mean the daily homepage rebuild landed.
- **The local mypy was older than CI's pin**, so a type error passed locally and failed the PR. Use the pinned version.
- **An alarm's cause changes under a steady name.** Five of the seven lit alarms were new episodes under old citations.

**Build beat:** none — the engine is private and nothing reader-facing shipped.
**Docs:** `docs/MOBILITY.md` (new), README index, SITE_MAP_AND_INTENT, INCIDENT_LOG (+3), alarm_citations, OPERATING_KNOWLEDGE_LEDGER (+1). SCHEMA, DATA_GOVERNANCE and MCP_TOOL_CATALOG were updated in the PRs.
**Decisions:** ADR-176 filed
**Main:** green (547ca0a69)
**Incidents:** 3 rows added — Pillow advisory stopped Lambda deploys for ~2 h (12-28); daily site rebuild red since 12-24, open; six Eight Sleep nights the vendor never returned (12-22 → 12-27)
**Stash/hooks:** clean. `tests/a11y_shrink_ledger.json` was already modified before these sessions, belongs to none of them, and is left unstaged.
**Closures:** #6715 commented with live proof; #6717, #6721 and #6697 were auto-filed and auto-closed · DoD: scanned 1, hits 0
**Backlog:** Now 1 startable story, plus the bug #6731 filed there; `NO REMEDY IN THE CORPUS` for the rest — at rest by owner design, floor not lowered. Filed #6731, #6732, #6733; repaired #6578 and #6692. Later sweep: no stale issues.
**Alarms:** 7 lit, all re-cited at their live causes; one flap (`predraft-not-committable`) cited
**CI warnings:** 9 — coverage high-water and the 100.3 s test → #6720; 7 × playwright skips → no action, by design
**Ledger:** none — no standing machinery shipped (the mobility tool runs only on request)

## Residual / next picks
- **First: the daily homepage rebuild.** The public snapshot is from 2026-12-26 — #6731 (auto-filed tracker #6724)
- **Mobility post-trial review, not before 2027-01-11** — #6732
- **Labs coach read is 11 days behind the board** — #6733
- **Owner inputs, phone:** open Health Auto Export and turn off its "Workouts" automation — #6711; MacroFactor export — #6635
- **Owner inputs, training:** the fitness battery due 2026-12-13 is not logged; it lights two alarms — not-work — owner act, the action email repeats
- **Chronicle:** four drafts (weeks 12, 13, 14 and 16) await the owner's approval; week 15 was never generated (story-door hold) — #6664
- **Panel episodes** for weeks 0, 4 and 10 are on owner holds past 28 days — #6635
- **Before the repo goes private again (planned around 2027-01-01):** the suite must fit 55 minutes and the owner must choose how to handle Actions minutes — #6708; dead-man and CodeQL-fallback proof on the flip — #6701
- **Withings `lastupdate` proof still owed:** the daily runs are clean, but the log never says the path ran and found nothing — #6695
- **Strava:** set the switch date when Strava announces it — #6578
- **Pillow waiver:** remove on a fixed release, review by 2027-03-31 — #6722
- **`qa-smoke-heartbeat`** stayed OK through ~69 h without a run (12-16 → 12-19), unexplained — #6654
- **CI hygiene:** coverage high-water and the slow test — #6720
- **Dependabot:** 5 open alerts: `domutils` in `www/` (1 high, 2 medium) and Pillow (2 medium, waived on #6722); PRs #6718, #6698, #6491 and #6490 are open — not-work — triage at the next working session
- **Self-clearing alarms to glance at:** Strava reconcile after 2026-12-30, Eight Sleep gap after 2027-01-05 — not-work — file an issue only if still lit
- **Stale sources with no defect:** journal and tape measurements — not-work — owner-behavioural
