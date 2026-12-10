# Frontier Review — 2026-12-10

> **Status:** research record · **Ritual:** `/frontier-plan` (second run; first was 2026-07-18) · **Owner:** Matthew
>
> Run on the owner's explicit approval (2026-12-10) under the **at-rest operating model**
> (2026-11-30, ADR-175): no new programmes, epics, automation or dashboards; about $50–70 a month
> at rest; bring material risks and decisions only. That model overrides the ritual's last step:
> **no GitHub issues or epics were filed.** The ranked list in §7 is returned for the owner to
> rule on. Classified against the three AJM pillars (owner, 2026-11-24): **Understand me ·
> Research for me · Learn what works for me.** Public repo: no health values appear here.

## 0. Verdict

**Hold on new capability.** The July frontier was built: of the 45 stories and epics filed under
`review:frontier-2026-07-18`, 40 are closed as completed and 5 as not planned. The gap now is not
coverage. It is use and closure, in the owner's own words on #6158: *none of the coaches has
really changed what he does.* The evidence below agrees. The one product in heavy daily use is
the training coach, which writes Hevy routines through Claude chat. Most other owner-facing
channels have gone quiet. The learning loop (recommendation, decision, outcome) has a single
recorded recommendation and no response.

So the ranked list is mostly **dated risks and decisions** (§7, items 1–3), **use before build**
(items 4–5) and **reductions** (items 6–8). It has one public-accuracy fix and no new features.
An honest frontier this quarter is a smaller platform the owner actually uses.

## 1. Method (proportionate to at-rest)

| Phase | What ran | What was deliberately skipped |
|---|---|---|
| 0 Load | North Star, Site Map, ADR-175, Operating Rhythm, the handover, the July review, the open backlog (63 open), the July label's 45 issues | Re-reading the full architecture/schema set (unchanged posture, at rest) |
| 1 Personas | One live Playwright walkthrough (JS executed) of `/`, `/start/`, `/story/`, `/coaches/`, `/data/`, `/system/` and the old `/next/v8/*` doors, as three personas. The load-bearing claims were re-checked by hand with `curl` (§4) | Three separate walkthroughs |
| 2 Flourishing | The July coverage map, updated with **used vs built** from live telemetry (§5) | A new literature sweep. July's evidence base stands, with three 2026 updates in §6 |
| 3 Field + AI | One blind, cited web sweep focused on cost levers, integration risk, redundancy and evidence updates. The two material vendor-terms claims and the Haiku 5.5 model card were re-fetched and confirmed (§6) | Market-sizing and adjacent-inspiration sweeps (no build is proposed) |
| 4 Ideation | **Not run.** Generating new feature ideas contradicts the at-rest ruling. §8 lists what is parked and why | The eight ideation lanes |
| 5 Verify + rank | Every count in §3 is a live read-only query, re-runnable from the commands named there. Ranking uses an at-rest rubric (§7) | Issue filing (owner constraint) |

Every read was read-only: CloudWatch, Cost Explorer, DynamoDB query and scan, MCP `get_freshness_status`, and public web pages. Nothing was written to AWS.

## 2. What became of the July backlog

All seven July epics are closed. Stories closed as completed include:

- the truth spine and honest badge semantics;
- the armed cold start;
- the OG/no-JS surface;
- the Ghost (BSTS counterfactuals) and SCED randomised starts;
- the felt-reality calibration ledger and progression receipts;
- the flourishing partition, the time-affluence proxy and the private intake ledger;
- the Detective, the Dispute Docket and the coach who texts first;
- the Coach Line, semantic recall and the 1M-context chronicle;
- the Mirror, the Replication Kit and Fork My Life-Stack;
- the Permanence Contract.

Five were closed as not planned: Counterfactual Save States, Monarch, the Broadcast, the video diary and the judge-with-error-bars.

**Reading:** July's diagnosis was *"the machinery of proof is world-class while the proof itself reads 0.0."* The machinery shipped. Whether the proof moved is a use question, and §3 is that question.

## 3. Use evidence (the centre of this review)

Each figure below is a live read taken 2026-12-10.

| Signal | Reading | Source |
|---|---|---|
| Owner messages to coaches on Telegram | Aug 45 → Sep 21 → Oct 4 → Nov 0 → Dec 0 | DynamoDB scan, `CHAT#` rows with `role=matthew` |
| `telegram-webhook` invocations / month | Aug 51 → Sep 23 → Oct 4 → Nov 2 | CloudWatch `AWS/Lambda` |
| Evening check-in replies since 1 Aug | 1 row, in November | `SOURCE#evening_checkin` query |
| The learning loop (#6158 recommendation record) | 1 recommendation (24 Nov, training coach); **no response, follow-up or outcome event** | `SOURCE#coach_recommendations` query |
| MCP tools called in the last 30 days | **35 of 99**. The top real-use tools are `manage_hevy_routine` (187) and `plan_next_session` (94); the training coach accounts for the owner's daily use. The two most-called tools, `get_sources` and `get_todoist_snapshot`, are probably automated callers, which is unverified. No call to `get_flourishing_trend`, `get_social_connection_trend`, the reading tools or `get_habit_completion` | `LifePlatform/MCP::ToolInvocations` |
| Fleet | 108 Lambdas, 81 scheduled (99 crons), 158 alarms | `scripts/boot_brief.py` |
| Reader traffic (bot-filtered unique visitors / 7 d) | ~0.7–1.3k through the summer → **2.0–3.9k a week since November** | `LifePlatform/Traffic::UniqueVisitors7d` |
| AWS bill | Jul $98 · Aug $181 · Sep $137 · Oct $219 · Nov $183 · Dec 1–9 $30 (Bedrock books a day late) | Cost Explorer, unblended, tax included |
| Structured predictions v2 | First scored round filed 2026-12-07 (round row `filed` + 19 question rows) | `SOURCE#structured_predictions` |
| Owner use checkpoints (`docs/OPERATING_RHYTHM.md`) | **Never run.** The 30- and 60-day checkpoints were skipped by ruling, and the 90-day one is OVERDUE | `scripts/operating_calendar.py --due` |

**What it says:**

1. **Readers grew; the owner's conversational use did not.** Telegram coaching faded out between August and October. What survived is the training coach in Claude chat, which is the owner's *Learn what works for me* in practice.
2. **The learning loop has never closed once.** Since 27 November it has been named as "the next product outcome". It is blocked on a two-minute owner answer, not on code.
3. **December's pace is about $100 a month**, a rough read from nine days and not a forecast. The at-rest target is $50–70. ADR-175's remaining levers are behavioural, plus the reductions in §7.
4. **The roadmap input the platform designed for itself was never produced.** That input is the owner's observed-use checkpoint, and its absence is why this review cannot rank features honestly. Item 4 in §7 fixes the order: use read first, roadmap second.

## 4. Persona walkthrough (live, 2026-12-10)

**Confirmed by hand with `curl`:**

- **The old-design pages `/start/` and `/coaches/` still serve at their primary addresses.** Both carry `data-ck-base="/next/v8/"`. The homepage does not link to them, and they are missing from the v9 sitemap, whose equivalents are `/story/start/` and `/system/coaches/`. Every `/next/v8/*` link on them now returns a 301 to a different page:
  - `/next/v8/call/?id=…` goes to `/system/forecasts/`, and the call id is lost. "The whole call" never reaches the call.
  - `/next/v8/week/` and `/next/v8/sheet/` both go to `/`.
- **The two old pages headline a different record from the v9 pages.** They lead with the unverified ledger count (K of 102) and show no simple-guess figure beside it; that count comes from `/api/edition`. The v9 home and `/system/` show the graded record beside the guess, and that record has not yet beaten the guess: 37 v 39, on the 72 of 216 graded calls that could be checked fairly. The walkthrough also found the date on a `/start/` bind does not match the latest weigh-in on `/` and `/data/`.
- **No console errors** on any page. No blank binds. No overflow at 390 px.

**Persona notes:**

| Persona | Works | Friction | Missing |
|---|---|---|---|
| Weekly subscriber | The seven-day block; "nothing here is advice for yours"; email/RSS cadence | The newest published chapter is a month old (weeks 12–14 held); nothing transferable | One "what I'd copy / what didn't work" line a week |
| Technologist | The home page states dated, code-graded calls against a no-change guess, and reports the null result openly | Four different counts of the record across pages; call links dead-end | One worked example (forecast, guess, outcome) above the fold |
| Matthew | Honest absences ("no weigh-in · no gym session"); "next to settle" | Food tiles a week old under a today banner (MacroFactor last 4 Dec, stale per `get_freshness_status`); held chapters | "The one thing today": state is reported, a decision is not |

## 5. Flourishing coverage, built vs used

July asked what each flourishing pillar *measures*. December asks what each pillar actually *does* for the owner.

| Pillar (July map) | Built since July | Used in the last 30 days |
|---|---|---|
| Training / movement | Training engine, Hevy authoring, load rules, pain tripwires | **Yes, daily.** The only pillar with sustained owner use |
| Sleep / recovery / nutrition | Spine, unchanged | Ingesting. MacroFactor export lagging 6 days |
| Hedonic mood | Evening check-in, mood read | 1 check-in reply since August; `get_mood` called twice |
| SDT / eudaimonia / gratitude (the "dark" pillars) | `SOURCE#flourishing`, fulfillment index | No tool call. Notion journal stale 19 days |
| Relationships | Social connection trend | No tool call |
| Time affluence | Proxy meter | No tool call |
| Finance | Not built (Monarch closed as not planned) | n/a |
| Learning / mind | Reading pillar | No reading-tool call |

**Reading:** breadth is no longer the constraint, and adding pillars would make it worse. The July warning (Goodhart: an 80 % physiology dashboard starves the unmeasured pillars) has played out differently. The measurement for those pillars was built, and it went unused. Whether to keep it running is now a retirement question for #6332, not a build question.

## 6. Field and AI frontier, July → December 2026 (cited; the two vendor-terms claims re-fetched)

**Cost levers (Bedrock):**

- **No forced model migration this quarter.** Sonnet 4.6, Haiku 4.5 and Opus 4.6 have no Bedrock EOL date. Bedrock's lifecycle policy gives at least six months' Legacy notice ([lifecycle](https://docs.aws.amazon.com/bedrock/latest/userguide/model-lifecycle-legacy.html)). Anthropic's own "not sooner than" dates have passed for Haiku 4.5 and fall in February 2027 for Sonnet 4.6 and Opus 4.6 ([deprecations](https://platform.claude.com/docs/en/about-claude/model-deprecations)). Sonnet 4.5 went Legacy on Bedrock 8 days after Anthropic deprecated it, so a Legacy notice is a watch item.
- **Claude Haiku 5.5 is on Bedrock** (launched 2026-10-07, EOL no sooner than 2027-10-07, `us.anthropic.claude-haiku-5-5` available from us-west-2). Its cache floor is 512 tokens, against 4,096 for Haiku 4.5, so caching would actually apply to the platform's short prompts. Batch is not supported ([model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-haiku-5-5.html), re-fetched).
  - Anthropic list price is reported at a fraction of Haiku 4.5's ([pricing](https://platform.claude.com/docs/en/about-claude/pricing)). **The Bedrock price was not verified.**
  - **This account's request for 5.5 model access was denied by AWS Support. The re-request is already scheduled for 2026-12-29** (cost programme).
  - Sonnet 5/5.5 and Opus 5.5 list prices are reported below the 4.6 models. Not verified on Bedrock.
- **`global.` inference profiles are reported to be about 10 % cheaper than `us.`,** but requests can route outside the US. That is a data-residency trade on health prompts.

**Integration risks (the two material items; my reading of the text, not legal advice):**

- **Strava: [API Agreement/Policy](https://www.strava.com/legal/api_policy), effective 2026-06-01** (re-fetched). It prohibits:
  - use "in connection with the development, training, evaluation, or operation of any AI Application", including "ingestion into a context window" (§5.3);
  - storing Strava data "or any data derived from Strava Data, in any Persistent Index" (§5.5), with a cache limit of 7 days (§6.2);
  - display to anyone but that user (§2.3, §6.2).

  §3.5 lets subscribers use their own AI on their own data **through the Strava MCP**. Strava data reaches the platform's site API and AI-context modules (`lambdas/web/site_api_*.py`), so the platform conflicts with §5.3 and §5.5 as written. Separately, the base URL changes on **2027-01-04**.
- **Whoop: [API Terms](https://developer.whoop.com/api-terms-of-use/), effective 2026-10-06** (re-fetched). It prohibits:
  - building "databases" or "permanent copies" (§4.2.2);
  - "publicly display[ing]" WHOOP Data (§4.2.4);
  - using data to "create, develop, test, train, fine-tune or improve" an LLM "or other … AI model, application, or system" (§4.2.3).

  §1.6 and §7.1 let Whoop suspend access without notice. Whoop is the recovery spine, so this is a larger exposure than Strava, but likely lower enforcement risk for a single-user personal app. That last part is inference.
- **No action needed:** Withings (the Withings+ requirement applies only to accounts created after 2026-10-12); Garmin (developer programme paused, which confirms ADR-074); Hevy, Habitify and Health Auto Export (no dated breaking change found). For Todoist, confirm the ingester is on `/api/v1/`, since REST v2 returns 410.

**Redundancy:** no consumer coach was found that publishes whether its advice worked against a baseline. The products checked were WHOOP AI (memory and proactive check-ins, beta), Google Health Coach (GA in May), Oura Advisor, Garmin Active Intelligence and Strava Athlete Intelligence. Apple's AI coach has not shipped. Hevy Trainer overlaps the progression rules but not the coach. **The platform's one differentiator, publicly scored calls beside a simple guess, still has no competitor.** Structured predictions v2 is that differentiator, rebuilt honestly.

**Evidence updates:**

- **Orthosomnia:** ~31 % of US sleep-tracker users screened at risk ([*Sleep* 2026 abstract](https://academic.oup.com/sleep/article/49/Supplement_1/A246/8674102), Oura-funded). This supports the minimal-reminder posture.
- **LLM coaching:** the best randomised trial is still the 2025 JAMA AI-DPP trial: AI coaching was non-inferior to human coaching and had higher engagement ([JAMA](https://jamanetwork.com/journals/jama/fullarticle/2840703)). The small trials from 2026 show no edge from the LLM itself. **Engagement is the active ingredient**, which matches §3: the coach that gets used is the one that writes tomorrow's workout.
- **N-of-1:** the 2026 primers (Daza, [arXiv 2608.15526](https://arxiv.org/html/2608.15526); Konigorski et al., *Exp. Physiol.*) recommend reversal or multiple-baseline designs, randomised periods, modelled autocorrelation and CENT reporting. That is an audit checklist for the existing experiment pipeline, not a build.

## 7. The ranked list, for the owner's ruling

**Rubric (at rest).** The ritual's build rubric (Transform × Wow × Trust × Loop ÷ Effort) assumes building. At rest the question is different, so each item is scored 1–5 on four axes:

- **R**, risk if ignored;
- **U**, fit to use and the three pillars;
- **C**, run-rate effect (5 = clear saving, 3 = neutral, 1 = adds cost);
- **E**, effort (1 = minutes, 5 = a programme).

**Score = (R + U + C) / E.** Items 1–3 are dated, so they lead whatever their score.

| # | Item | R | U | C | E | Score | Recommendation |
|---|---|---|---|---|---|---|---|
| 1 | Podcast voice model shuts down 2026-12-18 (#6532) | 5 | 2 | 3 | 1 | 10.0 | **Decide by 12-15.** Migrate, which is the known and already-verified request shape, **or** let the podcast lapse and record its retirement. Lean: migrate, because it preserves the product |
| 2 | Strava API terms vs AI use and storage; base URL changes 2027-01-04 | 5 | 1 | 4 | 2 | 5.0 | **Decide before 2027-01-04.** Lean: **retire the Strava ingest.** Apple Health and Hevy already carry the workouts, and the Strava MCP is the sanctioned way to read it in chat. Alternative: ask Strava's developer team for written permission |
| 3 | Whoop API terms vs public display, databases and AI systems | 4 | 5 | 3 | 2 | 6.0 | **Decide.** Lean: record an explicit accept-the-risk ruling for a single-user app showing its own data, and send Whoop developer support one email asking for clarification. Fallback if refused: stop showing Whoop-derived values publicly. Retiring Whoop would gut the recovery spine |
| 4 | Run the overdue 90-day use checkpoint, fed by #6332's one-off usage read (existing issue, no new machinery) | 3 | 5 | 5 | 2 | 6.5 | **Do.** This is the roadmap input, not this review. §3 is a head start |
| 5 | Close the learning loop once: answer the one open recommendation (24 Nov) | 1 | 5 | 3 | 1 | 9.0 | **Do in the next coach session**, or rule that the recommendation loop is not how you want to work and retire it |
| 6 | Staged retirement of what §3 shows unused (Telegram coach line, the uncalled pillar tools and their scheduled feeders), through #6332's stages | 2 | 3 | 5 | 2 | 5.0 | **Approve stage 1 after item 4.** Trade-off to rule on: the owner-only early-warning and illness texts ride the Telegram channel, so retiring it needs a home for them or an explicit drop |
| 7 | D6: retire the remediation agent (prepared, unpushed; needs `owner-required-ack` and an attended CDK deploy) | 1 | 1 | 4 | 1 | 6.0 | **Approve.** It is already off by ruling, and removal is less machinery to keep green |
| 8 | Cheaper models: trial Haiku 5.5 on structured jobs (thinking off), scored against current output; leave `us.` profiles as they are | 2 | 2 | 5 | 3 | 3.0 | **Re-request access on 12-29 as already planned.** Trial only after access, and never migrate narrative without the quality check. Decline `global.` unless you are content with health prompts leaving the US |
| 9 | Old-design `/start/` and `/coaches/` at primary addresses: diverging record, dead-end call links | 3 | 2 | 3 | 1 | 8.0 | **Decide.** Lean: redirect both primary paths to their v9 equivalents and keep the old layout at a reference path, which honours the 2026-10-18 keep-as-reference ruling. Weekly readers are roughly 2–4× the summer level since November, so accuracy matters more than it did |
| 10 | Held chapters (weeks 12–14) and the stale MacroFactor export | 2 | 3 | 3 | 1 | 8.0 | **Owner action, no build:** approve, return or skip the held weeks (the neutral "No chapter was written." ruling exists), and run the food export |

**Rough run-rate effects.** Items 2, 6 and 7 lower cost; the amount is to be measured from the bill by #6332, per ADR-175 rule 4, and not estimated here. Item 8 is the only large lever, and it is blocked on AWS access. Nothing on the list raises the run rate.

**What I'd do first:** item 1 (dated, 8 days), then items 4 and 5 together in one sitting (minutes of owner time; they unblock everything else), then items 2 and 3 as one vendor-terms ruling before 2027-01-04.

## 8. Parked: deliberately not recommended

These would rank in a build quarter. Each waits on item 4's evidence of demand:

- **Publishing structured predictions** (`PUBLIC_LIVE`): one round filed so far. **Hold** until about six weekly rounds have resolved (mid/late January). It is the one genuinely frontier asset, so let it earn evidence before it is shown.
- **A weekly "what I'd copy / what didn't work" line** for subscribers. It would reuse the integrated weekly, with no new surface.
- **One worked call (forecast, guess, outcome) above the fold** on the home page, using existing data.
- **An "the one thing today" line** for the owner. The daily exception note may already be this; item 4 would tell.
- **An N-of-1 design audit** of the experiment pipeline against the 2026 primers (§6), as a checklist read rather than a build.
- **Everything new:** new pillars, new integrations, voice, agents, new pages. Rejected for this quarter by the at-rest model, and unsupported by §3.

## 9. Limits of this run

- One walkthrough, not three separate passes. The persona notes are a single agent's read. Only the claims in §4's "confirmed" list were re-checked by hand.
- The MCP split between owner calls and automated calls is inferred from tool names.
- Cost figures are Cost Explorer reads, and the December figure covers nine days. Neither is a forecast.
- The vendor-terms readings are plain-text readings by a non-lawyer.
- **No issues filed, nothing merged, nothing deployed, no AWS writes.**
