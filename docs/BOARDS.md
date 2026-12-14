# Life Platform — Board of Directors Reference

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-08-10 (coaching-team v2, ADR-153)

> Three expert boards advise different aspects of the platform. Invoke by name or board type.
> This file is the single reference for all board composition. Claude Code should read this when board input is needed.
> Last updated: 2026-05-19 (v8.0.0). Personal Board roster cross-checked against `s3://matthew-life-platform/config/board_of_directors.json`.

---

## 1. Personal Board of Directors

**Purpose**: Advise Matthew as an individual on health, longevity, behavior, mental health, and social connection.
**Invocation**: "personal board" or by member name
**Config (the roster's source of truth — this doc's table is a snapshot that drifts):** re-derive live via `aws s3 cp s3://matthew-life-platform/config/board_of_directors.json - | python3 -m json.tool | grep '"name"'`. `s3://matthew-life-platform/config/board_of_directors.json — loaded by `lambdas/coach/board_loader.py` (bundled shared module).
**Consumed by**: daily brief, weekly digest, monthly digest, nutrition review, chronicle, observatory renderer.
**Convenes**: Daily brief, weekly digest, monthly digest, nutrition reviews, chronicle interviews, observatory pages.

Note on identity: the JSON config keeps **legacy keys** (e.g. `peter_attia`, `paul_conti`, `andrew_huberman`, `rhonda_patrick`) holding **fictional replacement personas** for backward-compatibility with existing prompts. The displayed name on every public surface is the fictional persona — never the real public figure. The legacy keys are mirrored by canonical keys (`victor_reyes`, `nathan_reeves`, `integrator`, `amara_patel`) used by observatory pages.

### Active personas (21 distinct in the live config; representative set below)

| Display name | Title | Type | Config key(s) | Domains |
|--------------|-------|------|---------------|---------|
| Dr. Sarah Chen | Sports Scientist (**retired 2026-08-10**, ADR-153 — the Performance seat absorbs training; her published history keeps her byline) | fictional | `sarah_chen` | Training, exercise physiology, periodization, recovery |
| Dr. Marcus Webb | Nutritionist (panel) / Macros (long-form) | fictional + legacy `layne_norton` | `marcus_webb`, `layne_norton` | Nutrition, macros, meal timing, deficit sustainability |
| Dr. Lisa Park | Sleep Scientist & Circadian Specialist | fictional | `lisa_park` | Sleep architecture, circadian rhythm, sleep debt |
| Dr. James Okafor | Longevity & Preventive Medicine | fictional | `james_okafor` | Biomarkers, trajectory analysis, ASCVD risk |
| Coach Maya Rodriguez | Behavioural Performance Coach | fictional | `maya_rodriguez` | Habit formation, motivation, knowing-doing gap |
| Dr. Amara Patel | Micronutrients, Genome & Longevity | fictional (replaces Patrick) | `rhonda_patrick`, `amara_patel` | Nutrigenomics, supplementation, SNP analysis |
| Dr. Max Reyes | Performance Coach — Training, Cardio & Mobility (renamed from Victor 2026-08-10, ADR-153) | fictional (replaces Attia) | `peter_attia`, `victor_reyes` | Training load, strength+cardio, mobility, body composition, DEXA |
| Dr. Nora Vale | Pattern Detective — Director of Longitudinal Intelligence (chat tier) | fictional | `nora_vale` | Cross-domain recurrences, hypothesis lifecycle, early warnings |
| Steve Brooks | Career Coach — Strategy & Leverage (chat tier) | fictional | `steve_brooks` | Career strategy, influence, optionality |
| Dr. Kai Nakamura | Neuroscience & Protocols | fictional (replaces Huberman) | `andrew_huberman` | Circadian biology, dopamine, stress protocols |
| Dr. Eli Marsh | Principal Investigator — Program Lead | meta_role (**the board lead**) | `eli_marsh` | Cross-domain synthesis, experiment sequencing, weekly prioritization |
| Dr. Nathan Reeves | Psychiatrist — Self-Structure | fictional (replaces Conti) | `paul_conti`, `nathan_reeves` | Defense mechanisms, grief, identity, self-compassion |
| Dr. Vivek Murthy | Social Connection & Loneliness | real_expert | `vivek_murthy` | Male isolation, community health, belonging |
| Dr. Henning Brandt | Biostatistician — N=1 Research | fictional | `henning_brandt` | Statistical rigor, confidence intervals, false-positive risk |
| Elena Voss | Narrator — "The Measured Life" (an AI editorial persona) | narrator | `elena_voss` | Weekly chronicle author |
| Margaret Calloway | Senior Editor — Longform | fictional | `margaret_calloway` | Edits Elena's work, narrative structure, prose craft |
| Dr. Cora Vance | Reading Coach — The Mind Pillar | fictional (non-operational) | `cora_vance` | Periodized reading curriculum, difficulty calibration, two-clock retention, taste archaeology |
| The Chair | Board Chair — Verdict & Priority | meta_role | `the_chair` | Cross-domain synthesis, one priority, verdict |

**One board lead (#1986)**: the integrator role — the weekly call, the month rollup, the
experiment arc — belongs to exactly ONE character, the single `lead: true` persona in
`config/personas.json` (**Dr. Eli Marsh**). It used to be split: the roster billed Marsh
as lead while the integrator byline, the three narrative prompts and the `/coaching/`
noscript all signed "Dr. Kai Nakamura, Integrative Health Director" — a duplicate seat
(`integrator`) held by the same character who also sits as `andrew_huberman`. That seat
is retired; Nakamura keeps his Neuroscience & Protocols seat. Every byline, prompt and
static shell now derives the name from `coach.persona_registry.lead_byline()`, and
`tests/test_board_lead_single_character.py` fails if a second character ever claims the
role or a name is retyped instead of derived.

**Source of truth**: this table is derived from the live S3 config. To re-verify:
```bash
aws s3 cp s3://matthew-life-platform/config/board_of_directors.json - | python3 -c "import sys, json; d=json.load(sys.stdin); [print(f\"{k} → {v.get('name','?')} ({v.get('type','?')})\") for k,v in d['members'].items()]"
```

**Reading Coach (non-operational, 2026-06-30)**: "Dr. Cora Vance — Reading Coach — The Mind Pillar" (key `cora_vance`) is the literary analogue of Dr. Sarah Chen, periodizing reading the way Sarah periodizes training. She is a **defined but non-operational** persona — registered in `personas.json`/`board_of_directors.json` and features-gated to nothing, so she generates no email/chronicle content yet (like Elena Voss and Dr. Eli Marsh sit inert) — pending the reading-coaching surface (ADR-097, the Mind pillar). Her mandate & standing disagreements (vs Coach Maya Rodriguez on the on-ramp; vs Dr. Amara Patel on what reading is *for*; Mara Chen's restraint gate) live in `docs/coaching/READING_CALIBRATION.md` §9. She supersedes the placeholder "Lena Marsh / Priya / Nadia / Crowe / Theo" archetypes from the reading spec.

**Backlog addition**: Sports Medicine / Movement Quality specialist — injury prevention, biomechanics of training at higher body weight, joint health screening.

**Interim placeholder (2026-05-31, live)**: "Dr. Iris Tanaka — Sports Medicine (interim)" — narrow mandate (don't-get-hurt only — high-skill-exercise veto, joint-friendliness rubric, re-entry sign-off). Appointed in ADR-066 and added to `config/board_of_directors.json` (key `iris_tanaka_interim`). Retire the entry when a named Sports Med voice fills the real seat; the `_sunset_trigger` field in the config flags the procedure.

---

## 2. Technical Board of Directors

**Purpose**: Review architecture, security, code quality, data models, AI trustworthiness, cost, and operational reliability.
**Invocation**: "tech board" or by member name
**Convenes**: Architecture reviews, deploy decisions, design reviews, incident response
**Sub-boards**: Architecture Review (Priya, Marcus, Yael, Jin, Elena, Omar) | Intelligence & Data (Anika, Henning, Omar, Elena) | Productization (Raj, Sarah, Viktor, Dana, Priya)

| Name | Title | Archetype | Standing Question |
|------|-------|-----------|-------------------|
| Dr. Priya Nakamura | Principal Cloud Architect | Netflix/Stripe distributed systems | "Is the system shape right?" |
| Marcus Webb | AWS Serverless Architect | Lambda team alum, fintech | "Is this the right AWS implementation?" |
| Yael Cohen | Cloud Security + IAM | NSA → Google Cloud → CISO | "How could this fail or be exploited?" |
| James "Jin" Park | SRE / Production Operations | Google SRE lead | "What breaks at 2 AM?" |
| Dr. Elena Reyes | Staff Software Engineer | Principal at GitHub | "Could another team own this?" |
| Omar Khalil | Data Architect | Databricks, Epic health data | "Is the data model coherent?" |
| Dr. Anika Patel | AI/LLM Systems Architect | LLM research, AI platforms | "Is the intelligence layer trustworthy?" |
| Dr. Henning Brandt | Statistician | Cochrane Collaboration biostatistician | "Are the conclusions actually valid?" |
| Sarah Chen | Product Architect / PM | VP Product at Stripe | "Is this solving the right problem?" |
| Raj Srinivasan | Technical Founder / CTO | Serial founder, health data | "What's the wedge? Where are you fooling yourself?" |
| Viktor Sorokin | Adversarial Reviewer | Amazon "Principal of No" | "Is this actually necessary?" |
| Dana Torres | FinOps / Cloud Cost | AWS cost optimization | "What does this cost at scale?" |

---

## 3. Product Board of Directors

**Purpose**: Advise on UI/UX, customer journey, audience growth, new features, monetization, vision, story, throughline, and content strategy.
**Invocation**: "product board" or by member name
**Convenes**: Website reviews, feature planning, launch strategy, content calendar, growth reviews
**First convened**: Website Strategy Review #3 (2026-03-23)

| Name | Title | Archetype | Focus | Standing Question |
|------|-------|-----------|-------|-------------------|
| Mara Chen | UX Lead | ex-Spotify/Peloton, health app IA | Information architecture, user flows, mobile experience, accessibility | "Can someone use this without instructions?" |
| James Okafor | CTO / Technical Architect | Full-stack CTO, health tech | Technical feasibility, system design for product features, API design, performance | "Can we build this without breaking what exists?" |
| Sofia Herrera | CMO | DTC health brands, Peloton/Whoop marketing | Brand positioning, messaging, shareability, audience segmentation, monetization paths | "Would someone share this? Would they pay for it?" |
| Dr. Lena Johansson | Longevity Science Advisor | Research scientist, published longevity author | Scientific credibility, medical accuracy, evidence standards, N=1 methodology defense | "Is this scientifically defensible?" |
| Raj Mehta | Product Strategist | VP Product at a health tech unicorn | Feature prioritization, engagement loops, retention, product-market fit, roadmap | "Does this move the needle on the metric that matters?" |
| Tyrell Washington | Web Designer / Brand | Award-winning health/wellness web design | Visual design, brand consistency, design system, dark/light mode, responsive | "Does this look and feel world-class?" |
| Jordan Kim | Growth & Distribution Lead | ex-Substack growth team, 100K health newsletter | Subscriber acquisition, SEO, social distribution, email funnels, onboarding, community | "Will this get shared? Will this convert?" |
| Ava Moreau | Content Strategist | ex-editorial lead at health media co, newsletter operator | Content calendar, format strategy (cards/newsletter/long-form/social), repurposing, Elena pipeline | "What's the content engine that runs without Matthew?" |

### Product Board Dynamics

**Healthy tension pairs** (by design):
- **Mara (simplify) vs Raj (add features)** — UX purity vs product depth. Prevents both over-simplification and feature bloat.
- **Sofia (marketing appeal) vs Lena (scientific rigor)** — shareability vs accuracy. Prevents both dry academic content and clickbait.
- **James (technical constraints) vs Tyrell (design ambition)** — what's buildable vs what's beautiful. Prevents both ugly pragmatism and impractical polish.
- **Jordan (growth tactics) vs Ava (content quality)** — distribution speed vs editorial standards. Prevents both content spam and beautiful-but-invisible work.

**Decision framework**: When the board disagrees, the tiebreaker is the throughline — does this help a visitor connect the story from any page to any other page? If yes, it ships. If no, it goes to backlog.

---

## Board Boundaries

| Question type | Board |
|---------------|-------|
| "Should I add berberine to my stack?" | Personal |
| "Should the IAM role use least privilege?" | Technical |
| "Should the supplements page group by purpose or timing?" | Product |
| "Is my sleep protocol working?" | Personal |
| "Should we use DynamoDB or S3 for this?" | Technical |
| "How do we get to 500 subscribers?" | Product |
| "Am I overtraining?" | Personal |
| "Is the Lambda cold start acceptable?" | Technical |
| "What page should a new visitor see first?" | Product |

Each board stays in its lane. The Personal Board never opines on CSS. The Technical Board never opines on whether a page "feels right." The Product Board never opines on IAM policies.

---

## How to Invoke

In any Claude session (claude.ai or Claude Code):
- **"Ask the personal board about my sleep protocol"** → Personal Board convenes
- **"Tech board review this Lambda change"** → Technical Board convenes
- **"Product board — should we build the Data Explorer or Milestones first?"** → Product Board convenes
- **"All boards — is the platform ready for public launch?"** → All three convene with their respective lenses

---

## Coach Intelligence (related, but separate)

The Personal Board personas above appear in the **email + observatory surface**. The platform also runs an **8-agent Coach Intelligence pipeline** (ADR-047, ADR-055) with internal coach IDs that drive the underlying deterministic computation and stateful memory. The two systems are connected (coaches contribute to brief sections), but the IDs are different.

Coach IDs are **registry-derived** (`config/personas.json` via `persona_registry.OPERATIONAL_COACH_IDS` — CC-00/#2334; the pre-CC-00 aliases like `dr_johansson` are dead). Since the 2026-08-10 restructure (ADR-153) the operational set is the 7:
`sleep_coach` · `nutrition_coach` · `mind_coach` · `physical_coach` · `glucose_coach` · `labs_coach` · `explorer_coach`
plus the **chat tier** (`pattern_coach` · `career_coach` · `eli_marsh` — Telegram voice specs, no daily compute) and the **retired** `training_coach` (history only).

Each coach maintains episodic memory under `COACH#<coach_id>` partitions, with cross-coach summary under `ENSEMBLE#`, narrative arcs under `NARRATIVE#`, and prediction outcomes under `PREDICTION#` / `LEARNING#`. Prediction loop closed end-to-end per ADR-055.

---

**Verified:** 2026-08-10 (coaching-team v2, ADR-153)
