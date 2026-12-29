# Mobility engine

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-12-28 (written at release; #6728, #6729, #6730, ADR-176)
> **Sources of truth:** `config/mobility_catalog.json` · `lambdas/training/mobility_{catalog,generator,inputs,repo,routine}.py` · `mcp/tools_mobility.py` · `site/mobility/`

A private planner for stretching and mobility sessions. It replaces a paid app. Rules and weights build
every session; there is no AI call, schedule, alarm or background job. **Development is frozen until
2027-01-11** (owner ruling 2026-12-28). The review after the trial is #6732.

## How it is used

- **In a coach chat**, through the MCP tool `manage_mobility`: `plan`, `log`, `history`, `profile`
  (parameters: `docs/MCP_TOOL_CATALOG.md`).
- **Logging** is in plain words. One session is one record: his words, the timer's result code, or both.
- **The timer page** (`/mobility/`) is optional. It is public, unindexed and holds no data: the session
  travels in the link's fragment, which browsers do not send to a server.
- **In Hevy**, a routine's Stretching block can carry the session's link. Its notes never carry reasons.

## How a session is built

1. **Rule out.** A pose must be approved and have a dose. Exclusions, limitations and pain always win over
   preferences and every weight below.
2. **Score** what is left: least-covered areas first, with a penalty for recent repeats.
3. **Lean**, within a cap: areas reported tight or sore (fading over a week), recent lifting, and walking or
   cycling each measured against its own usual level.
4. **Draw** a set that fits the time and does not double up on one job, scale the holds, then order by body position.

The same inputs and seed give the same session. The numbers are rules of thumb in
`mobility_generator.py::Settings`, not measurements. Credit for lifting is worked out for one plan and never
stored as stretching.

## Rules that must not be relaxed

| Rule | Where it holds |
|---|---|
| Pain keeps an area out until he says it has settled; it never fades | `mobility_inputs.py` |
| A new limitation or pain replaces unsafe open plans; the old plan row stays | `mobility_repo.py` |
| Approved, performed and verified are three separate facts. A planned session with no result is unknown, never done | `mobility_repo.py`, `mobility_catalog.py` |
| Nothing here changes strength metrics, workout numbering or activity totals | `tests/test_mobility_isolation.py` |
| Owner-only, with no public projection of any kind | `lambdas/privacy/field_tiers.py`, `docs/DATA_GOVERNANCE.md` |

## Storage

`USER#matthew#SOURCE#mobility`, kept across experiment resets (CROSS_PHASE). Row shapes are in
`docs/SCHEMA.md`. Trial runs use a `TEST#` prefix that no reader asks for.

## Changing the catalogue

Edit `config/mobility_catalog.json`, bump its `version` and add a `change_log` line. A pose the public
catalogue must not name goes in the private partition instead, never in the repo. Run
`python3 -m pytest tests/ -k mobility -q`.
