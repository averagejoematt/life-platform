# Handover — 2026-12-29: account access hardened; alert rewrite drafted, not installed

## Driving instruction
The owner asked for AWS and GitHub access to follow one rule: the logins used for building cannot delete backups, switch off detection or change the guardrails, and rare destructive work needs the owner's hardware key. One change at a time, each after his yes, each with a rollback. The at-rest model (ADR-175) still holds.

This repo is public, so this page describes controls and not identifiers. The full record, the open items and the rollbacks are kept privately.

## What shipped here (merged to main)
- **#6736** — Claude Code's project settings use the project's own AWS login, and approving a deployment now always asks first.
- **#6737** — the limit on what CDK deployments may do also refuses sign-in configuration changes and root sessions. The owner applied it; the live policy matches the repo.

## What changed outside this repo
- Everyday work uses a builder login with limits. Elevated work is a separate login with a one-hour session and a fresh hardware-key sign-in per command.
- Organisation-level guardrails cover the accounts that hold backups and private data. They are recorded in a private repo, and a daily read-only check compares live settings with it.
- Sign-in sessions are capped at 8 hours.

## Drafted, not installed
- Plain three-line alert messages for the backup account, the guardrail update that protects them, and the elevated-login command are three draft pull requests in the private repo. The owner's instruction: nothing from them is installed or applied tonight.
- A printable page of ACT NOW steps is with the owner for review. Most of its steps have not been rehearsed.
- The same rewrite for this platform's alarms is #6738, not started.

## Owner decisions
- "Agents keep admin to build in their own account. No agent can delete backups, disable detection or change the guardrails. Matt approves the rare destructive job with his hardware key."
- Every message that reaches him: three short lines — what happened, INFO / CHECK / ACT NOW, and what to do.
- The AWS access model and its decision record stay in the private repo, not here (owner ruling, 2026-12-29).

## Verified live
- CDK limit: 40 of 40 permission checks as expected on the live version. The checks are simulations; no CDK deploy has run under it yet.
- Main: CI/CD run 52645747781 (b648fdd7a) green.
- The guardrail check: a manual run on 12-29 found no differences.

## Gotchas
- **A Claude Code session here now uses the builder login.** An AWS call that worked under the old administrator login may be refused; that can be the guardrail working. Ask the owner rather than looking for another route.
- **The deploy dead-man can be fooled by a partial run list.** On 12-29 GitHub's list omitted main's ten newest runs, so it reported main ahead of AWS (#6734). Check the newest run before redeploying.

**Build beat:** none — access and alert work, nothing reader-facing
**Docs:** INCIDENT_LOG (+1), OPERATING_KNOWLEDGE_LEDGER (+1). `docs/AWS_ACCESS.md` is now a one-line pointer to the private repo (#6739).
**Decisions:** ADR drafted for the owner's review, not filed — he asked to see it first
**Main:** green (b648fdd7a)
**Incidents:** 1 row added — deploy dead-man false alarm (12-29)
**Stash/hooks:** clean. `tests/a11y_shrink_ledger.json` and `docs/superpowers/` were there before this session, are not its work, and are left alone.
**Closures:** none by this session; #6734 closed itself after the false alarm was checked · DoD: scanned 0, hits 0
**Backlog:** Now 1 startable story; `NO REMEDY IN THE CORPUS` for the rest — at rest by owner design, floor not lowered. Filed #6738.
**Alarms:** every alarm red for more than 72 h is cited
**CI warnings:** 8 — coverage high-water → #6720; 7 × playwright skips → no action, by design
**Ledger:** none — no standing machinery shipped in this repo

## Residual / next picks
- **Access hardening, remaining steps** — not-work — tracked privately, each step waits for the owner's yes
- **No decision-log entry for the access model** — not-work — owner ruling 2026-12-29: it stays in the private repo; do not publish it here
- **First CDK deploy under the new limit:** watch it; if it is refused, stop and ask the owner — not-work — it happens with the next deploy
- **Plain-English alarm messages for this platform** — #6738
- **The daily homepage rebuild is still red**, so the public snapshot is ageing — #6731 (trackers #6724 and #6735)
- **Mobility post-trial review, not before 2027-01-11** — #6732
- **Labs coach read behind the board** — #6733
- **Owner inputs, phone:** Health Auto Export "Workouts" automation — #6711; MacroFactor export — #6635
- **Owner inputs, training:** the fitness battery due 2026-12-13 lights two alarms — not-work — owner act, the action email repeats
- **Chronicle:** four drafts (weeks 12, 13, 14 and 16) await the owner's approval — #6664
- **Panel episodes** for weeks 0, 4 and 10 are on owner holds — #6635
- **Before the repo goes private again (planned around 2027-01-01):** suite length and Actions minutes — #6708; proofs on the flip — #6701
- **Withings `lastupdate` proof** — #6695
- **Strava:** set the switch date when Strava announces it — #6578
- **Pillow waiver:** review by 2027-03-31 — #6722
- **`qa-smoke-heartbeat`** stayed OK through ~69 h without a run, unexplained — #6654
- **CI hygiene:** coverage high-water and the slow test — #6720
- **Dependabot:** 5 open alerts, `domutils` in `www/` first; PRs #6718, #6698, #6491 and #6490 are open — not-work — triage at the next working session
- **Five worktrees hold uncommitted work from earlier sessions** — not-work — their owners decide; the reaper never touches them
- **Self-clearing alarms to glance at:** Strava reconcile after 2026-12-30, Eight Sleep gap after 2027-01-05 — not-work — file an issue only if still lit
