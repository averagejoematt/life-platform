# Handover — 2027-01-01: the site publishes again; two chapters lost their approved editions

## Driving instruction
The owner asked for the daily site publishing fault to be fixed, then for the plain contact address to come off the public pages, and then to close the session. The at-rest model (ADR-175) still holds: no new development, one release per day, and each deploy needs his yes.

## What shipped (merged to main and live)
- **#6740** (12-31) — the Journey page publishes when there is no goal date, and the program week that spans New Year reads the same on its card and its page. The home page carries a snapshot from 7:35 am PT on 1 January.

## Open, waiting for the owner
- **#6742** — takes the plain contact address off public pages and docs, and adds a check that keeps it out. All 11 checks pass. Not merged or deployed, so the address is still on the live pages. #6663 deletes two files that #6742's allowlist names: whichever merges second drops those rows.
- **#6741** — the weigh-in count is printed with the period it covers. Checks pass. **Do not release it on 3 or 4 January** (owner).

## Changed outside this repo
- The older quiet-alert notice was turned off on 12-31 at the owner's request. That is deliberate: do not turn it back on without asking him.

## Found at the wrap, not fixed
- **Chapters 5 and 8 show their first editions again (#6745).** The Site API stopped serving their approved second editions between the builds of 12-31 and 1 January. The reason is in the Site API log, which could not be read because the AWS sign-in had expired.

## Verified live
- Main: CI/CD green on cf3d85fa0.
- Scheduled site run 53159362078 (1 January): build, sync, visual QA and smoke pass; only the public-copies guard fails.
- `/api/chapters` serves six editions, none for weeks 5 and 8.

## Gotchas
- **The public-copies guard lists four pages as leftovers; only two are.** The `first-edition` pages for weeks 5 and 8 belong to #6745. Do not remove them.
- **Sign in to AWS before the next piece of work.** The expired session makes the post-session check report 107 functions as drifted. Those are read errors, not drift.

**Build beat:** none — a repair to publishing, no new reader-facing feature
**Docs:** INCIDENT_LOG (+1 row, 1 corrected), OPERATING_KNOWLEDGE_LEDGER (+2)
**Decisions:** none needed — no governance decision for this repo
**Main:** green (cf3d85fa0)
**Incidents:** 1 row added — chapters 5 and 8 lost their approved editions (2027-01-01); the 12-24 site-rebuild row corrected
**Stash/hooks:** clean; one merged worktree removed, five with uncommitted work left alone
**Closures:** none by this session · DoD: scanned 3 since 12-29, hits 1 — #6734 closed itself as a false alarm, not-work
**Backlog:** Now 1 startable story; `NO REMEDY IN THE CORPUS` for the rest — at rest by owner design, floor not lowered. Filed #6745. No stale Later issues.
**Alarms:** unverified — AWS unreachable (sign-in expired)
**CI warnings:** 2 — public-copies guard → #6724 and #6745; AI-vision skipped → no action, weekly by design
**Ledger:** none — no standing machinery shipped (the check in #6742 is not merged)

## Residual / next picks
- **Read the Site API log for chapters 5 and 8, then repair or ask** — #6745
- **Decide on merging the contact-address change** — #6742
- **Release the weigh-in count fix, not on 3 or 4 January** — #6741
- **Remove the two real leftover pages, with the owner's yes** — #6724
- **Confirm a green scheduled site run and the snapshot-age check** — #6731
- **Update the alarm citations for #6731** once AWS can be read — #6731
- **Dependency updates** #6743, #6744, #6718, #6698, #6491 and #6490 are open — not-work — routine bumps, reviewed when development resumes
- **Access hardening, remaining steps, and the draft #6739** — not-work — tracked privately, each step waits for the owner's yes
- **First CDK deploy under the new limit:** watch it; if it is refused, stop and ask the owner — not-work — it happens with the next deploy
- **Plain-English alarm messages for this platform** — #6738
- **Mobility post-trial review, not before 2027-01-11** — #6732
- **Labs coach read behind the board** — #6733
- **Owner inputs, phone:** Health Auto Export "Workouts" automation — #6711; MacroFactor export — #6635
- **Owner inputs, training:** the fitness battery due 2026-12-13 lights two alarms — not-work — owner act, the action email repeats
- **Chronicle:** five drafts (weeks 12, 13, 14, 16 and 17) await the owner's approval — #6664
- **Panel episodes** for weeks 0, 4 and 10 are on owner holds — #6635
- **Before the repo goes private again (planned around 2027-01-01, still public):** suite length and Actions minutes — #6708; proofs on the flip — #6701
