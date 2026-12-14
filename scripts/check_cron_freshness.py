#!/usr/bin/env python3
"""scripts/check_cron_freshness.py — the dead-man for GitHub's cron scheduler (#3213,
epic #2799).

THE DEFECT THIS OWNS
--------------------
"A scheduled workflow stopped firing, and its absence is itself dark."

`scripts/advisory_failure_issue.py` (#1447) owns a scheduled run that FAILS. Nothing
owned a scheduled run that never happens. The two are different failures and this file
deliberately covers only the second — see NOT DUPLICATING THE ADVISORY FILER below.

WHAT IT DOES
------------
For every workflow ruled `watched` in `scripts/scheduled_workflow_registry.py`, ask the
Actions API for the newest run whose `event` is `schedule`, and compare its age against
that workflow's DERIVED cadence plus its declared grace window. Three verdicts, and the
first two are kept apart on purpose (#3213 box 3):

  ok           the newest scheduled run is inside cadence + grace
  stale        it fired before, and the newest fire is older than cadence + grace
  born         (#3982) ZERO scheduled runs yet, but the workflow's own BIRTH instant —
               plus one cadence + grace — has not passed yet. A cron registered an hour
               ago cannot have missed a deadline that has not arrived; see NEWBORN
               CRONS below. Not a finding.
  never-fired  the API reports ZERO scheduled runs for this workflow AND either its
               birth deadline has passed, or its birth cannot be established at all
               (no `A` commit for the workflow file reachable on main — "birth
               unknown", reported rather than assumed recent). This is not "late";
               nothing will ever auto-close it, and it reads identically to a healthy
               workflow on every other instrument in the repo.

Plus two states about the instrument rather than the subject, because a watcher that
cannot say "I could not look" is a watcher that reports health when it is blind:

  unverified   the API call for this workflow failed (auth, rate limit, network)
  unruled /    the registry and .github/workflows/ disagree — a scheduled workflow with
  orphaned     no ruling, or a ruling for a workflow that no longer has a cron. Reported
               as a finding, not skipped: that drift is this issue one layer down.

WHY THIS RUNS ON `push`, NOT ON A SCHEDULE (#3213 box 2 — the load-bearing constraint)
--------------------------------------------------------------------------------------
`.github/workflows/cron-freshness.yml` triggers on `push: branches: [main]` and
`workflow_dispatch`. It must NOT trigger on `schedule`, and the reason is not stylistic:

  * GitHub's two documented ways of silencing cron both act on the `schedule` trigger
    as a class. Scheduled runs "may be delayed or dropped during periods of high load",
    and scheduled workflows are AUTO-DISABLED after 60 days of repository inactivity.
    Either event silences every cron in the repo at once. A watcher on `schedule` is
    inside that blast radius and would go dark simultaneously with the thing it watches
    — it would be unable to detect its own absence, which is exactly the shape of the
    defect.
  * `push` is delivered by the repository-event path, not the cron scheduler. The
    inactivity auto-disable in particular CANNOT silence it, because a push IS the
    activity whose absence triggers that disable.

The residuals, stated rather than hidden:
  1. A push to main can mint zero workflow runs — the event-swallow class (#2662). That
     costs this check one push, not permanently: it holds no state between runs, so the
     next push re-evaluates from scratch. Bounded by push frequency, not by the length
     of the outage.
  2. If main receives no push for longer than a watched workflow's deadline, nothing
     reports. Bounded two ways: main takes multiple pushes on a normal working day, and
     `workflow_dispatch` plus this script's own CLI (run at session boot, offline-safe)
     cover the attended path. In a repo genuinely dormant for weeks the crons are being
     auto-disabled by GitHub anyway and there is no live surface to protect.
  3. This check reads GitHub's own API to learn about GitHub's own scheduler. An API
     that lies about run history defeats it. Not mitigated; it is the same trust
     boundary every other Actions-reading gate in this repo sits on.

NOT DUPLICATING THE ADVISORY FILER (#3213 box 3)
------------------------------------------------
`classify()` takes a TIMESTAMP and a deadline. It is not passed the run's `conclusion`
and has no parameter that could carry one, so "fired recently and failed" is structurally
indistinguishable from "fired recently and passed" here — both are `ok`. That is not a
convention to be remembered; it is the function signature, and
`tests/test_cron_freshness_3213.py` pins it with a failed-but-fresh run.

The workflow that runs this appends the SAME `.github/actions/advisory-failure-issue`
composite every other advisory workflow uses, under its own slug (`cron-freshness`). So
a detected stop becomes one deduped tracked issue that auto-closes on the next clean
run, reusing the filer rather than growing a second issue-filing path — and the slug
keeps it from ever colliding with the watched workflow's own auto-filed issue.

NEWBORN CRONS (#3982)
----------------------
Before this fix, a workflow's deadline for `never-fired` was computed the same way
regardless of history: cadence + grace measured against "now", with zero scheduled
runs read as an instant finding. That is correct for a workflow that has existed for
months and never once fired, and wrong for a workflow that was registered ten minutes
ago — its first cron literally cannot have happened yet.

The concrete before/after is #3980: PR #3976 registered `pii-endpoint-sweep.yml`
(cadence 24h, grace 14h) as `watched`. The very next push-triggered `cron-freshness`
run — three hours before the sweep's own first 14:10Z cron could exist — read its zero
scheduled runs as `never-fired` and auto-filed #3980. #3980's own recovery comment
records that it self-closed at 17:20Z the same day on the workflow's first green
scheduled run: correct eventually, but a false red for the ~14h of its own declared
grace window that the deadline should have covered from birth, not from registration.

The fix: a watched workflow with zero scheduled runs is judged from its BIRTH instant
— the oldest commit on `main` that added its `.github/workflows/<file>` (`git log
--diff-filter=A`, via `first_commit_time()`; a declared `registered_at` in the
registry row overrides it when present) — plus one cadence + grace, not from "now".
Inside that window the row renders `born` (not a finding); the deadline passing with
still-zero runs, or the birth being UNDISCOVERABLE at all (no `A` commit reachable —
e.g. a squash/rewrite, or a checkout too shallow to see it), both fall through to
`never-fired` exactly as before — an unknown birth is reported, never assumed recent.
`git log` needs real history to find that commit, which is why
`.github/workflows/cron-freshness.yml`'s checkout step is `fetch-depth: 0` — the
default shallow `fetch-depth: 1` checkout carries only the tip commit, so `git log
--diff-filter=A` would find nothing for any workflow file older than the last push and
every zero-run row would read as birth-unknown forever.

EXIT STATUS
-----------
  0  every watched workflow is inside its window (or --allow-unverified absorbed a
     blind run)
  1  at least one watched workflow is stale / never-fired, or the registry and
     .github/workflows/ have drifted apart
  2  the instrument is DARK — nothing could be verified at all. Deliberately not 0:
     "I could not look" reported as a pass is the single most repeated failure in this
     repo's incident log. Two distinct causes, and `--allow-unverified` covers only the
     first, on purpose:
       * every Actions lookup failed (no `gh`, no auth, rate limit, offline) — a
         property of the ENVIRONMENT the caller is in, so the offline local path may
         opt out with `--allow-unverified`, which is an explicit choice at that call
         site rather than a default;
       * PyYAML is not importable, so not one workflow could be PARSED — a broken
         install, not a blind network. That stays 2 with or without the flag: a run
         that cannot read its own subjects has no board to report on at all.

THE WORKFLOW-RED TENURE RULE (#5935)
------------------------------------
The board above judges WHEN a scheduled run happened, never whether it passed. The
other half had no owner: `operating-calendar.yml` was red on every scheduled run from
2026-09-30 for ~45 days, and nothing filed, because that workflow appends no advisory
filer and the #1447 filer only exists where a workflow opted in. Alarms had a tenure
rule (`ALARM_TENURE_ISSUE_DAYS`); workflow reds did not.

With `--tenure` (report) or `--file-tenure` (report AND act — what the workflow runs),
this module also reads the trailing `event: schedule` runs of EVERY scheduled workflow
in the registry (watched or not — a red is a red whether or not its cadence is watched)
and counts the consecutive red streak from the newest completed run backwards:

  * streak >= TENURE_RED_RUNS (3) and no owning issue -> ONE tracker is filed, carrying
    the `advisory-failure:` marker under the slug `workflow-red-tenure-<stem>`, so it
    dedups exactly like every other auto-filed tracker and satisfies the hygiene
    carve-out (`check_backlog_hygiene.is_tracker`: `auto-filed` + marker + no `type:*`
    + one `area:*` + a `**Close policy:**`).
  * an open tenure tracker -> its body's streak block is REFRESHED in place (a body
    edit sends no notification, the #5821 policy), keeping `red since` and days-red
    current; the boot brief reads days-red from that block.
  * the workflow already has an open #1447 advisory tracker (its own
    `workflow-slug:` marker) -> `owned`, nothing filed: one owning issue, never two.
  * the newest completed scheduled run is green -> the tenure tracker is closed with
    a recovery comment.

Cancelled/skipped runs are neither red nor green and are stepped over. The tracker
lands on the first push-to-main after the third red (this workflow's trigger), bounded
by main's push rate exactly as residual 2 above is.

USAGE
-----
    python3 scripts/check_cron_freshness.py                    # gate
    python3 scripts/check_cron_freshness.py --json             # machine-readable
    python3 scripts/check_cron_freshness.py --allow-unverified # offline / no gh auth
    python3 scripts/check_cron_freshness.py --tenure           # + the red-streak board (reads only)
    python3 scripts/check_cron_freshness.py --file-tenure      # + file/refresh/close tenure trackers (CI)

v1.0.0 — 2026-08-27 (#3213, epic #2799)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import advisory_failure_issue as afi  # noqa: E402 — #5935: the ONE tracker shape + dedup marker
from scheduled_workflow_registry import (  # noqa: E402
    REPO_ROOT,
    SCHEDULED_WORKFLOW_FLOOR,
    discover_scheduled_workflows,
    orphaned_policy_rows,
    unruled_workflows,
)

# Verdict vocabulary — module constants so the tests, the render and any future
# consumer share one spelling (check_main_green.py's shape).
OK = "ok"
STALE = "stale"
BORN = "born"  # #3982 — zero runs yet, but inside the birth deadline. Not a finding.
NEVER_FIRED = "never-fired"
UNVERIFIED = "unverified"
UNRULED = "unruled"
ORPHANED = "orphaned"

# BORN is deliberately absent: a newborn cron still inside its first cadence + grace
# window is not a finding, the entire point of #3982.
REPORTABLE = (STALE, NEVER_FIRED, UNRULED, ORPHANED)

# ── #3541: the live grace derivation ─────────────────────────────────────────
#
# scripts/scheduled_workflow_registry.py's WATCH_POLICY `grace_hours` is a snapshot
# taken from a founding-week measurement. #3237's own decode named the durable fix
# (disposition item 3): "re-deriving grace from the measured distribution rather than
# from the last maximum". These constants are that re-derivation's parameters, kept
# here (not the registry) because the registry is deliberately network-free — this
# module is the one IO layer allowed to call the Actions API.
GRACE_HISTORY_SAMPLE = 60  # trailing scheduled runs sampled per workflow
GRACE_MARGIN = 1.5  # multiplier over the observed max gap in that sample
# Fewer than this many historical runs is the NEWBORN case: too little history to
# safely widen (or narrow) the registry's declared grace. A workflow whose cron was
# added yesterday has no distribution to measure yet, and deriving "1.5x the one gap
# we happen to have seen" would be exactly the founding-week-snapshot mistake this
# fix exists to retire, just re-committed on a shorter clock. The newborn rule: fall
# back to the registry literal ALONE (never lowered, never live-widened) until the
# sample clears this floor.
NEWBORN_MIN_SAMPLES = 20


# ── pure classification (offline-tested) ─────────────────────────────────────


def classify(newest_created_at: str | None, deadline_hours: float, now: datetime) -> tuple[str, float | None]:
    """(verdict, age_hours) for one watched workflow.

    `newest_created_at` is the ISO timestamp of the newest `event: schedule` run, or
    None when the API reported no scheduled run at all.

    THE SIGNATURE IS THE CONTRACT (#3213 box 3): there is no `conclusion` parameter, so
    this function cannot express an opinion about whether the run passed. A red run that
    happened on time is `ok` here and belongs to scripts/advisory_failure_issue.py.
    """
    if newest_created_at is None:
        return NEVER_FIRED, None
    fired = _parse_iso(newest_created_at)
    if fired is None:
        # An unparseable timestamp is not evidence of health.
        return UNVERIFIED, None
    age = (now - fired).total_seconds() / 3600.0
    return (STALE if age > deadline_hours else OK), age


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        parsed = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def classify_newborn(birth_iso: str | None, deadline_hours: float, now: datetime) -> tuple[str, float | None]:
    """(verdict, age_hours) for a watched workflow with ZERO scheduled runs (#3982).

    Distinct from `classify()` on purpose: that function has no birth concept at all —
    a `None` newest-run reads as an instant `never-fired` there, correct for a workflow
    that has existed for months and simply never fired, but wrong for one registered
    minutes ago. This function is the newborn path `evaluate()` reaches for instead,
    the moment there is zero scheduled-run history.

    `birth_iso` is the workflow's own birth instant (its first `A` commit on main, or a
    declared `registered_at` override) — or `None` when that birth is UNDISCOVERABLE
    (no such commit reachable at all). An undiscoverable birth is always a finding: it
    is never treated as "recent" by default, because that would silently reopen the
    exact false-green risk this repo's dead-men exist to close. Otherwise the verdict
    is `born` while `now` is still inside one cadence + grace of the birth instant, and
    falls through to `never-fired` — identically to the pre-#3982 behaviour — once that
    deadline has passed with still no scheduled run.
    """
    if birth_iso is None:
        return NEVER_FIRED, None
    born = _parse_iso(birth_iso)
    if born is None:
        # An unparseable birth timestamp carries no more information than none at all.
        return NEVER_FIRED, None
    age = (now - born).total_seconds() / 3600.0
    return (BORN if age <= deadline_hours else NEVER_FIRED), age


def derive_live_grace_hours(
    timestamps_oldest_first: list[str], *, margin: float = GRACE_MARGIN, min_samples: int = NEWBORN_MIN_SAMPLES
) -> tuple[float | None, str]:
    """(derived_grace_hours_or_None, note) — #3541. Pure: takes a plain list of ISO
    timestamp strings (oldest first), never fetches anything.

    Fewer than `min_samples` parseable timestamps is the NEWBORN case: too little
    history to safely re-derive a grace window, so this deliberately returns `None`
    rather than a number computed from a sample too small to trust — the caller then
    falls back to the registry's declared `grace_hours` literal alone (never widened,
    never narrowed). Otherwise the derived grace is `margin` times the largest gap
    actually observed between consecutive fires in the sample — the #3237 disposition
    item 3 fix, generalised: a grace window built from the measured DISTRIBUTION,
    re-computed every run, rather than a founding-week snapshot of the last-seen max.
    """
    parsed = sorted(p for p in (_parse_iso(t) for t in timestamps_oldest_first) if p is not None)
    if len(parsed) < min_samples:
        return None, f"newborn: only {len(parsed)} scheduled run(s) observed (<{min_samples}) — registry literal used as-is"
    gaps_hours = [(b - a).total_seconds() / 3600.0 for a, b in zip(parsed, parsed[1:])]
    if not gaps_hours:
        return None, "newborn: fewer than two usable timestamps — no gap to measure"
    max_gap = max(gaps_hours)
    return max_gap * margin, f"live: max gap {max_gap:.2f}h over {len(parsed)} runs x {margin} margin = {max_gap * margin:.2f}h"


def effective_grace_hours(declared_grace_hours: float, live_grace_hours: float | None) -> float:
    """#3541: the registry literal is a FLOOR, never a ceiling — `max()`, not a
    replacement. A live derivation below the declared literal (a workflow that has
    recently started firing MORE reliably than its founding week) must not narrow the
    window; only a live measurement that exceeds the declared literal should widen it."""
    if live_grace_hours is None:
        return declared_grace_hours
    return max(float(declared_grace_hours), float(live_grace_hours))


def evaluate(
    rows: dict[str, dict[str, Any]],
    newest_by_file: dict[str, Any],
    now: datetime,
    birth_by_file: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """One finding per WATCHED row. Pure: `newest_by_file` and `birth_by_file` are both
    injected, never fetched.

    A file mapped to the sentinel `False` in `newest_by_file` means "the lookup itself
    failed" (as opposed to None, which means "the API answered, and the answer was zero
    runs"). Collapsing those two would let a rate-limited run report `never-fired` on a
    healthy workflow — the reverse of this instrument's whole purpose.

    `birth_by_file` (#3982, optional — every pre-existing caller keeps working
    unchanged) is only consulted for a zero-run row: `{file: iso_birth_string}`. A file
    absent from the map, or mapped to anything that is not a string, is an
    UNDISCOVERABLE birth — `classify_newborn` turns that into an immediate finding
    rather than a fresh one, so a caller that forgets to pass birth data gets the
    pre-#3982 behaviour (instant `never-fired`) rather than a silently lenient one.
    """
    findings: list[dict[str, Any]] = []
    for name, row in sorted(rows.items()):
        if not row.get("watched"):
            continue
        lookup = newest_by_file.get(name, False)
        newborn_note: str | None = None
        if lookup is False:
            verdict, age = UNVERIFIED, None
        elif lookup is None:
            birth_raw = (birth_by_file or {}).get(name)
            birth_iso = birth_raw if isinstance(birth_raw, str) else None
            verdict, age = classify_newborn(birth_iso, float(row["deadline_hours"]), now)
            if birth_iso is None:
                newborn_note = "birth unknown — no `A` commit found for this workflow file on main; reported, not assumed recent (#3982)"
            elif verdict == BORN:
                newborn_note = f"newborn: zero scheduled runs yet; born {birth_iso}, still inside its first cadence + grace window (#3982)"
            else:
                newborn_note = f"newborn: zero scheduled runs yet; born {birth_iso}, first cadence + grace window has elapsed (#3982)"
        else:
            verdict, age = classify(lookup, float(row["deadline_hours"]), now)
        findings.append(
            {
                "file": name,
                "name": row["name"],
                "crons": row["crons"],
                "cadence_hours": round(float(row["cadence_hours"]), 2),
                "grace_hours": row["grace_hours"],
                "deadline_hours": round(float(row["deadline_hours"]), 2),
                "newest_scheduled_run": lookup if lookup is not False else None,
                "age_hours": None if age is None else round(age, 2),
                "verdict": verdict,
                "newborn_note": newborn_note,
            }
        )
    return findings


def render(
    findings: list[dict[str, Any]],
    unruled: list[str],
    orphaned: list[str],
    scheduled_total: int,
    grace_notes: dict[str, str] | None = None,
) -> tuple[int, str]:
    """(exit_code, report). Pure — the whole verdict is decided here and unit-tested.

    `grace_notes` (#3541, optional — every pre-existing caller keeps working unchanged)
    is `{file: note}` from `derive_live_grace_hours`, printed under each finding so a
    reader can see WHY today's grace is what it is — live-derived, or the registry
    literal because the cron is newborn or the live lookup failed — rather than trusting
    an unlabelled number.
    """
    lines: list[str] = []
    add = lines.append
    add("=" * 78)
    add("SCHEDULED-WORKFLOW CADENCE WATCH — #3213 (a cron that stopped, not one that failed)")
    add("=" * 78)

    if scheduled_total < SCHEDULED_WORKFLOW_FLOOR:
        add("")
        add(f"  DARK: derived only {scheduled_total} scheduled workflow(s), floor is {SCHEDULED_WORKFLOW_FLOOR}.")
        add("  The derivation has gone blind — this is NOT a clean board. Fix the discovery,")
        add("  do not lower the floor.")
        return 2, "\n".join(lines)

    verdicts = [f["verdict"] for f in findings]
    n_watched = len(findings)
    n_unverified = verdicts.count(UNVERIFIED)
    reportable = [f for f in findings if f["verdict"] in REPORTABLE]

    add("")
    add(f"  scheduled workflows found   n = {scheduled_total}   (derived from .github/workflows/*.yml)")
    add(f"  watched by the registry     n = {n_watched}")
    add(f"  deliberately unwatched      n = {scheduled_total - n_watched}   (each with a stated reason)")
    add(f"  could NOT be verified       n = {n_unverified}")
    add("")

    for f in findings:
        mark = {OK: "  ok  ", STALE: " STALE", BORN: " BORN ", NEVER_FIRED: " NEVER", UNVERIFIED: " ????? "}.get(f["verdict"], " ???? ")
        age = "n/a" if f["age_hours"] is None else f"{f['age_hours']}h"
        # #3982: a zero-run row (BORN, or a NEVER_FIRED reached via the newborn path) has
        # no "newest sched run" at all — the age is since BIRTH, and saying otherwise
        # would misreport what is actually being measured.
        age_label = "since birth" if f["verdict"] == BORN or f.get("newborn_note") else "newest sched run"
        add(
            f"  [{mark}] {f['file']:<34} {age_label} {age} ago "
            f"(deadline {f['deadline_hours']}h = cadence {f['cadence_hours']}h + grace {f['grace_hours']}h)"
        )
        _note = (grace_notes or {}).get(f["file"])
        if _note:
            add(f"           grace (#3541): {_note}")
        if f["verdict"] == STALE:
            add(f"           cron {f['crons']} — newest scheduled run {f['newest_scheduled_run']}")
            add("           GitHub has not delivered this cron inside its window. This is an")
            add("           ABSENCE, not a failure: the #1447 advisory filer is armed on a run's")
            add("           result and has nothing to be armed on.")
        if f.get("newborn_note"):
            add(f"           {f['newborn_note']}")
        if f["verdict"] == BORN:
            add(f"           cron {f['crons']} — no scheduled run yet, and none expected until birth + deadline.")
            add("           Not a finding: the deadline above has not passed.")
        if f["verdict"] == NEVER_FIRED:
            add(f"           cron {f['crons']} — the API reports ZERO `event: schedule` runs, ever.")
            add("           Check the cron expression, and whether the workflow is disabled.")
        if f["verdict"] == UNVERIFIED:
            add("           the Actions API lookup failed — this row is UNKNOWN, not healthy.")

    for f in unruled:
        add(f"  [UNRULED] {f} has a `cron:` and no row in WATCH_POLICY.")
        add("           Silence about a scheduled workflow is not a ruling (#3213 box 5):")
        add("           add a row saying watched=True with a grace window, or watched=False")
        add("           with the reason it is safe to lose.")
    for f in orphaned:
        add(f"  [ORPHANED] WATCH_POLICY rules on {f}, which has no `cron:` (or no longer exists).")
        add("           A registry that rules on a workflow that is gone reads as coverage")
        add("           it does not have.")

    add("")
    if n_watched and n_unverified == n_watched and not reportable and not unruled and not orphaned:
        add("  DARK: not one watched workflow could be verified. `gh` is missing, unauthenticated,")
        add("  rate-limited or offline. This is NOT a clean board — pass --allow-unverified only")
        add("  when you have decided a blind run is acceptable at this call site.")
        return 2, "\n".join(lines)
    if reportable or unruled or orphaned:
        add(f"  VERDICT: {len(reportable) + len(unruled) + len(orphaned)} finding(s). See above.")
        return 1, "\n".join(lines)
    add("  VERDICT: every watched scheduled workflow has fired inside its window.")
    if n_unverified:
        add(f"  ({n_unverified} row(s) unverified — their state is unknown, not green.)")
    return 0, "\n".join(lines)


# ── IO (thin, everything above is pure) ──────────────────────────────────────


NEWEST_SAMPLE = 10


def newest_of(created_ats: list[str]) -> str | None:
    """The max of a page of `created_at` stamps — never trust the page's own order (#4520)."""
    stamps = [s for s in created_ats if s]
    return max(stamps) if stamps else None


def newest_scheduled_run(workflow_file: str) -> Any:
    """Newest `event: schedule` run's `created_at`, None if the API says there are none,
    or the sentinel False if the lookup itself failed.

    #4520: `per_page=1` + `workflow_runs[0]` intermittently returned a run ~640h old for a
    workflow scheduled every 15 min (deploy-wedge-watch 2026-10-01 17:01Z/18:26Z, config-drift
    17:27Z) while an identical query seconds later returned the 18:33Z run — the endpoint's
    first element is not reliably the newest. Read a page and take the max instead."""
    try:
        out = subprocess.run(
            [
                "gh",
                "api",
                f"repos/{{owner}}/{{repo}}/actions/workflows/{workflow_file}/runs?event=schedule&per_page={NEWEST_SAMPLE}",
                "--jq",
                "[.workflow_runs[].created_at]",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        ).stdout.strip()
        stamps = json.loads(out or "[]")
    except (subprocess.SubprocessError, OSError, ValueError):
        return False
    return newest_of(stamps)


def scheduled_run_history(workflow_file: str, per_page: int = GRACE_HISTORY_SAMPLE) -> Any:
    """The trailing `per_page` `event: schedule` runs' `created_at` timestamps for
    `workflow_file`, OLDEST FIRST (the shape `derive_live_grace_hours` wants).

    Sentinel-compatible with `newest_scheduled_run`: `False` on a failed lookup
    (auth/rate-limit/network — the caller must not read that as "zero history"), a
    (possibly empty) list on success. A short list is not a failure — it is exactly
    the newborn-cron signal `derive_live_grace_hours` is built to recognise.
    """
    try:
        out = subprocess.run(
            [
                "gh",
                "api",
                f"repos/{{owner}}/{{repo}}/actions/workflows/{workflow_file}/runs?event=schedule&per_page={per_page}",
                "--jq",
                "[.workflow_runs[].created_at] | reverse",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        ).stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return False
    if not out:
        return []
    try:
        parsed = json.loads(out)
    except json.JSONDecodeError:
        return False
    return parsed if isinstance(parsed, list) else False


def first_commit_time(workflow_file: str, repo_root: str | None = None) -> Any:
    """The ISO commit time of the OLDEST commit reachable from `HEAD` that added
    `.github/workflows/{workflow_file}` — this cron's BIRTH instant (#3982).

    `git log` (no `--reverse`) lists newest-first, and a file can carry more than one
    `A` (added) event across its life if it was ever deleted and re-added, so this
    takes the LAST line printed (the earliest) rather than the first.

    Returns None when the file has zero `A` events reachable from HEAD at all — a
    genuinely UNDISCOVERABLE birth (a history rewrite, or a checkout too shallow to see
    it — see the module docstring's NEWBORN CRONS section) — never guessed. Returns the
    sentinel False when the `git` invocation itself failed (not a git checkout, `git`
    missing), sentinel-compatible with `newest_scheduled_run`/`scheduled_run_history`
    above.

    `repo_root` defaults to this repo's real root; tests inject a synthetic git repo
    here rather than monkeypatching module state.
    """
    path = os.path.join(".github", "workflows", workflow_file)
    try:
        out = subprocess.run(
            ["git", "log", "--diff-filter=A", "--format=%cI", "--", path],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
            cwd=repo_root or REPO_ROOT,
        ).stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return False
    lines = [ln for ln in out.splitlines() if ln.strip()]
    return lines[-1] if lines else None


# ── #5935: the workflow-red TENURE rule ──────────────────────────────────────
#
# Pure pieces first (offline-tested in tests/test_workflow_red_tenure_5935.py), then the
# thin IO. The tracker shape and its dedup marker are advisory_failure_issue's — one
# filing contract for every machine-filed workflow tracker, never a second one.

TENURE_RED_RUNS = 3  # the third consecutive scheduled red files the owner
TENURE_SAMPLE = 30  # trailing scheduled runs read per workflow
TENURE_SLUG_PREFIX = "workflow-red-tenure-"
TENURE_AREA_LABEL = "area:infra"
RED_CONCLUSIONS = frozenset({"failure", "timed_out", "startup_failure"})
GREEN_CONCLUSIONS = frozenset({"success"})
STREAK_START = "<!-- workflow-red-streak:start -->"
STREAK_END = "<!-- workflow-red-streak:end -->"
RED_SINCE_RE = re.compile(r"<!-- workflow-red-since: (\S+) -->")
_ADVISORY_SLUG_RE = re.compile(r"^\s*workflow-slug:\s*['\"]?([A-Za-z0-9_.-]+)['\"]?\s*$", re.MULTILINE)

# plan actions
T_FILE, T_REFRESH, T_CLOSE, T_OWNED, T_BELOW, T_UNVERIFIED = "file", "refresh", "close", "owned", "below-tenure", "unverified"


def tenure_slug(workflow_file: str) -> str:
    """The stable dedup slug for a workflow's tenure tracker (never change it once issues exist)."""
    stem = workflow_file.rsplit(".", 1)[0] if workflow_file.endswith((".yml", ".yaml")) else workflow_file
    return TENURE_SLUG_PREFIX + stem


def advisory_slugs(yaml_text: str) -> list[str]:
    """The literal `workflow-slug:` values a workflow passes to the #1447 advisory filer.
    A templated slug (`${{ matrix.slug }}`) is not a literal and is not returned."""
    return _ADVISORY_SLUG_RE.findall(yaml_text or "")


def red_streak(runs: list[dict[str, Any]], sample: int = TENURE_SAMPLE) -> dict[str, Any]:
    """The consecutive-red streak at the head of a workflow's scheduled-run history.

    `runs` is a list of `{created_at, status, conclusion, html_url}`; it is sorted here
    newest-first rather than trusting the API's page order (#4520). In-progress runs and
    neutral conclusions (cancelled, skipped, ...) are stepped over — neither evidence of
    red nor of green. `lower_bound` is True when the whole sampled page was red, so the
    streak (and `red_since`) may extend further back than this read can see.
    """
    ordered = sorted((r for r in runs if r.get("created_at")), key=lambda r: str(r["created_at"]), reverse=True)
    streak, red_since, newest_red_url, latest, ended = 0, None, None, None, False
    for r in ordered:
        if r.get("status") != "completed":
            continue
        c = r.get("conclusion")
        if c in RED_CONCLUSIONS:
            latest = latest or "red"
            streak += 1
            red_since = r["created_at"]
            newest_red_url = newest_red_url or r.get("html_url")
        elif c in GREEN_CONCLUSIONS:
            latest = latest or "green"
            ended = True
            break
    return {
        "streak": streak,
        "red_since": red_since,
        "newest_red_url": newest_red_url,
        "latest": latest,
        "lower_bound": bool(streak and not ended and len(ordered) >= sample),
    }


def days_red(red_since: str | None, now: datetime) -> float | None:
    since = _parse_iso(red_since)
    return None if since is None else round((now - since).total_seconds() / 86400.0, 1)


def plan_tenure(
    streaks: dict[str, Any],
    open_issues: list[dict[str, Any]],
    slugs_by_file: dict[str, list[str]] | None = None,
    threshold: int = TENURE_RED_RUNS,
) -> list[dict[str, Any]]:
    """One planned action per workflow whose state calls for one. Pure.

    `streaks` maps workflow file -> `red_streak()` dict, or the sentinel False when the run
    lookup failed (reported UNVERIFIED, never read as green). `open_issues` is the
    `auto-filed` open-issue list. `slugs_by_file` names each workflow's own #1447 advisory
    slugs, so a workflow that already files its own tracker is `owned`, not double-filed.
    """
    plan: list[dict[str, Any]] = []
    for wf in sorted(streaks):
        info = streaks[wf]
        if info is False:
            plan.append({"file": wf, "action": T_UNVERIFIED, "issue": None})
            continue
        tracker = afi.find_open_issue(open_issues, tenure_slug(wf))
        owner = None
        for s in (slugs_by_file or {}).get(wf, []):
            owner = afi.find_open_issue(open_issues, s)
            if owner is not None:
                break
        streak = info["streak"]
        if tracker is not None:
            if info["latest"] == "green":
                plan.append({"file": wf, "action": T_CLOSE, "issue": tracker["number"]})
            elif streak:
                plan.append({"file": wf, "action": T_REFRESH, "issue": tracker["number"]})
            continue
        if streak >= threshold:
            if owner is not None:
                plan.append({"file": wf, "action": T_OWNED, "issue": owner["number"]})
            else:
                plan.append({"file": wf, "action": T_FILE, "issue": None})
        elif streak:
            plan.append({"file": wf, "action": T_BELOW, "issue": None})
    return plan


def build_streak_block(info: dict[str, Any], red_since: str | None, now: datetime) -> str:
    d = days_red(red_since, now)
    bound = "at least " if info.get("lower_bound") else ""
    return (
        f"{STREAK_START}\n"
        f"**Red since:** {red_since or 'unknown'} — **days red:** {bound}{d if d is not None else '?'} — "
        f"consecutive scheduled reds: {bound}{info['streak']} — newest red run: {info.get('newest_red_url') or 'n/a'}. "
        f"_Refreshed in place by the cron-freshness watcher on every push to main (a body edit sends no notification, #5821)._\n"
        f"<!-- workflow-red-since: {red_since or 'unknown'} -->\n"
        f"{STREAK_END}"
    )


def build_tenure_title(workflow_name: str) -> str:
    return f"[auto-filed] {workflow_name}: red on {TENURE_RED_RUNS}+ consecutive scheduled runs"


def build_tenure_body(workflow_file: str, workflow_name: str, info: dict[str, Any], now: datetime) -> str:
    slug = tenure_slug(workflow_file)
    return f"""Auto-filed by the **workflow-red tenure rule** (#5935, `scripts/check_cron_freshness.py --file-tenure`):
the scheduled workflow **{workflow_name}** (`.github/workflows/{workflow_file}`) has been red on
{TENURE_RED_RUNS} or more consecutive scheduled runs, and no open issue owned the red. A red that
persists with no owner is the class #5935 closed: `operating-calendar.yml` sat red for ~45 days.

{build_streak_block(info, info.get("red_since"), now)}

**Acceptance criteria:**
- [ ] The underlying failure is diagnosed and fixed (or explicitly dispositioned).
- [ ] The newest completed scheduled run of `{workflow_file}` is green — this issue then auto-closes with a recovery comment.

**Close policy:** auto-closes when the cron-freshness watcher (`.github/workflows/cron-freshness.yml`, every push to
main) next sees this workflow's newest completed scheduled run green. Repeat reds refresh the streak block
above in place, never a comment. Closing by hand while the workflow is still red just means the next watcher
run files a fresh issue.

**outcome_if_fixed:** this scheduled workflow is back to green, and the red it carried had an owner the whole time.

{afi.issue_marker(slug)}
"""


def refresh_tenure_body(body: str, info: dict[str, Any], now: datetime) -> str:
    """The tracker body with its streak block rewritten in place. `red since` stays the
    EARLIER of the recorded and the observed instant when this read could not see the
    streak's start (`lower_bound`); otherwise the observed start is exact and wins."""
    body = body or ""
    recorded = RED_SINCE_RE.search(body)
    red_since = info.get("red_since")
    if info.get("lower_bound") and recorded:
        prior = _parse_iso(recorded.group(1))
        seen = _parse_iso(red_since)
        if prior is not None and (seen is None or prior < seen):
            red_since = recorded.group(1)
    block = build_streak_block(info, red_since, now)
    i, j = body.find(STREAK_START), body.find(STREAK_END)
    if 0 <= i < j:
        return body[:i] + block + body[j + len(STREAK_END) :]
    return body.rstrip("\n") + "\n\n" + block + "\n"


def render_tenure(plan: list[dict[str, Any]], streaks: dict[str, Any], names: dict[str, str], now: datetime) -> str:
    lines = ["", "-" * 78, f"WORKFLOW-RED TENURE — #5935 (the {TENURE_RED_RUNS}rd consecutive scheduled red files ONE owner)", "-" * 78]
    if not plan:
        lines.append(f"  no scheduled workflow is red at the head of its scheduled history ({len(streaks)} read).")
    for p in plan:
        info = streaks.get(p["file"])
        if p["action"] == T_UNVERIFIED:
            lines.append(f"  [ ????? ] {p['file']:<34} run lookup failed — UNKNOWN, not green")
            continue
        d = days_red(info["red_since"], now)
        bound = ">=" if info["lower_bound"] else ""
        what = {
            T_FILE: "no owner — FILE a tenure tracker",
            T_REFRESH: f"owned by tenure tracker #{p['issue']} — refresh",
            T_CLOSE: f"green again — CLOSE tenure tracker #{p['issue']}",
            T_OWNED: f"owned by its own advisory tracker #{p['issue']}",
            T_BELOW: f"below tenure (<{TENURE_RED_RUNS})",
        }[p["action"]]
        red = (
            f"red {bound}{info['streak']} run(s), {bound}{d}d since {info['red_since']}" if info["streak"] else "newest completed run green"
        )
        lines.append(f"  [{p['action']:^9}] {p['file']:<34} {red} — {what}")
    return "\n".join(lines)


def apply_tenure(
    plan: list[dict[str, Any]],
    streaks: dict[str, Any],
    names: dict[str, str],
    open_issues: list[dict[str, Any]],
    client: Any,
    now: datetime,
) -> tuple[list[str], list[str]]:
    """Execute the plan through an advisory_failure_issue-shaped client. Returns
    (results, errors); one failed write never stops the rest."""
    results: list[str] = []
    errors: list[str] = []
    by_number = {i.get("number"): i for i in open_issues}
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    for p in plan:
        wf, action = p["file"], p["action"]
        try:
            if action == T_FILE:
                client.ensure_label(afi.MARKER_LABEL, afi.MARKER_LABEL_COLOR, afi.MARKER_LABEL_DESCRIPTION)
                created = client.create_issue(
                    title=build_tenure_title(names.get(wf, wf)),
                    body=build_tenure_body(wf, names.get(wf, wf), streaks[wf], now),
                    labels=[afi.MARKER_LABEL, TENURE_AREA_LABEL],
                )
                results.append(f"{wf}: created #{created.get('number')}")
                # Two pushes land seconds apart and their watcher runs race (the concurrency
                # group is per-sha, #3533): both can see no tracker and both create. Converge
                # after the fact — every racer keeps the LOWEST-numbered tracker and closes its
                # own if it is not that one, so the survivor is the same whichever run wins.
                twins = sorted(
                    i["number"]
                    for i in (client.list_open_issues(afi.MARKER_LABEL) or [])
                    if "pull_request" not in i and afi.issue_marker(tenure_slug(wf)) in (i.get("body") or "")
                )
                mine = created.get("number")
                if twins and mine is not None and mine != twins[0]:
                    client.comment(mine, f"Duplicate of #{twins[0]} — a concurrent watcher run filed the same tenure tracker first.")
                    client.close_issue(mine)
                    results.append(f"{wf}: closed duplicate #{mine} (keeps #{twins[0]})")
            elif action == T_REFRESH:
                body = (by_number.get(p["issue"]) or {}).get("body") or ""
                client.update_issue_body(p["issue"], refresh_tenure_body(body, streaks[wf], now))
                results.append(f"{wf}: refreshed #{p['issue']}")
            elif action == T_CLOSE:
                # #5821 box 4: recorded in the body, not a bot comment; the close is the notification.
                client.update_issue_body(
                    p["issue"],
                    afi.body_with_recovery(
                        (by_number.get(p["issue"]) or {}).get("body") or "",
                        f"Recovered — the newest completed scheduled run of `{wf}` is green (read {now_iso}).\n\n"
                        "Auto-closing per the close policy (#5935 tenure rule).",
                    ),
                )
                client.close_issue(p["issue"])
                results.append(f"{wf}: closed #{p['issue']}")
        except Exception as exc:  # noqa: BLE001 — collected and reported; one failure must not hide the rest
            errors.append(f"{wf}: {action} failed — {type(exc).__name__}: {exc}")
    return results, errors


def scheduled_runs(workflow_file: str, per_page: int = TENURE_SAMPLE) -> Any:
    """The trailing `event: schedule` runs (created_at, status, conclusion, html_url), or
    the sentinel False when the lookup failed — never an empty list standing in for one."""
    try:
        out = subprocess.run(
            [
                "gh",
                "api",
                f"repos/{{owner}}/{{repo}}/actions/workflows/{workflow_file}/runs?event=schedule&per_page={per_page}",
                "--jq",
                "[.workflow_runs[] | {created_at, status, conclusion, html_url}]",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        ).stdout.strip()
        parsed = json.loads(out or "[]")
    except (subprocess.SubprocessError, OSError, ValueError):
        return False
    return parsed if isinstance(parsed, list) else False


def _tenure_client() -> Any:
    """The advisory filer's urllib client. GITHUB_TOKEN, else GH_TOKEN (the cron-freshness
    step already exports GH_TOKEN for `gh`); None when neither is set."""
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    if not token:
        return None
    return afi.GitHubClient(os.environ.get("GITHUB_REPOSITORY", "averagejoematt/life-platform"), token)


def run_tenure(rows: dict[str, dict[str, Any]], now: datetime, act: bool, client: Any = None) -> tuple[str, dict[str, Any], list[str]]:
    """(report, json-able summary, errors) for the tenure pass over every scheduled workflow."""
    names = {f: r.get("name") or f for f, r in rows.items()}
    streaks: dict[str, Any] = {}
    for wf in sorted(rows):
        runs = scheduled_runs(wf)
        streaks[wf] = False if runs is False else red_streak(runs)
    slugs: dict[str, list[str]] = {}
    for wf in rows:
        try:
            with open(os.path.join(REPO_ROOT, ".github", "workflows", wf), encoding="utf-8") as fh:
                slugs[wf] = advisory_slugs(fh.read())
        except OSError:
            slugs[wf] = []
    errors: list[str] = []
    client = client if client is not None else (_tenure_client() if act else None)
    open_issues: list[dict[str, Any]] = []
    if client is not None:
        try:
            open_issues = list(client.list_open_issues(afi.MARKER_LABEL) or [])
        except Exception as exc:  # noqa: BLE001
            errors.append(f"listing open `{afi.MARKER_LABEL}` issues failed — {type(exc).__name__}: {exc}")
    elif act:
        errors.append("--file-tenure: no GITHUB_TOKEN/GH_TOKEN — cannot file or refresh tenure trackers")
    plan = plan_tenure(streaks, open_issues, slugs)
    report = render_tenure(plan, streaks, names, now)
    if client is None:
        report += "\n  (owners not read — no GitHub client; `file` here means 'would file if no owner exists')"
    results: list[str] = []
    if act and client is not None and not errors:
        results, apply_errors = apply_tenure(plan, streaks, names, open_issues, client, now)
        errors += apply_errors
        report += "".join(f"\n  -> {r}" for r in results)
    for e in errors:
        report += f"\n  ::error::tenure: {e}"
    return report, {"plan": plan, "streaks": streaks, "results": results, "errors": errors}, errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true", help="machine-readable findings on stdout")
    ap.add_argument(
        "--allow-unverified",
        action="store_true",
        help="a LOOKUP-blind run exits 0 instead of 2 (offline / no gh auth). Explicit by design. "
        "Does NOT cover an unimportable PyYAML — that is a broken install, not a blind network.",
    )
    ap.add_argument("--tenure", action="store_true", help="#5935: also print the scheduled red-streak board (reads only)")
    ap.add_argument(
        "--file-tenure",
        action="store_true",
        help="#5935: --tenure AND file/refresh/close the tenure trackers (the CI step; needs GITHUB_TOKEN or GH_TOKEN)",
    )
    args = ap.parse_args(argv)

    try:
        rows = discover_scheduled_workflows()
        unruled, orphaned = unruled_workflows(), orphaned_policy_rows()
    except ImportError:
        # NOT downgradable by --allow-unverified, deliberately: without a parser there
        # are no subjects, no registry cross-check and no board — nothing to opt out of.
        print("DARK: PyYAML is not importable, so no workflow could be parsed. NOT a clean board.", file=sys.stderr)
        return 2

    now = datetime.now(timezone.utc)
    watched_names = [name for name, row in rows.items() if row.get("watched")]
    newest = {name: newest_scheduled_run(name) for name in watched_names}

    # #3541: re-derive each watched workflow's grace from its OWN measured fire
    # history every run, rather than trusting the registry's founding-week snapshot
    # forever. The registry literal is a FLOOR (effective_grace_hours never narrows
    # it); a newborn cron (or a failed history lookup) falls back to that literal
    # alone, so a brand-new watched workflow never inherits a false-tight window
    # derived from a handful of its first-ever fires.
    grace_notes: dict[str, str] = {}
    for name in watched_names:
        if newest.get(name) is False:
            # The basic recency lookup already failed (auth/rate-limit/network) — this
            # row is already UNVERIFIED; don't spend a second Actions call learning the
            # same thing about its history.
            grace_notes[name] = "registry literal used — live history lookup skipped (recency lookup already unverified)"
            continue
        history = scheduled_run_history(name)
        if history is False:
            grace_notes[name] = "registry literal used — live history lookup failed (unverified)"
            continue
        live_grace, note = derive_live_grace_hours(history)
        grace_notes[name] = note
        declared = rows[name]["grace_hours"]
        effective = effective_grace_hours(declared, live_grace)
        if effective != declared:
            rows[name]["grace_hours"] = round(effective, 2)
            rows[name]["deadline_hours"] = round(rows[name]["cadence_hours"] + effective, 2)

    # #3982: a zero-run watched workflow is judged from its BIRTH instant, not from
    # "now" — only zero-run rows need one looked up at all. The registry's declared
    # `registered_at` (when present) overrides the derived first-commit-on-main lookup;
    # everything else falls through to `first_commit_time()`.
    birth: dict[str, Any] = {}
    for name in watched_names:
        if newest.get(name) is not None:
            continue
        override = rows[name].get("registered_at")
        birth[name] = override if isinstance(override, str) else first_commit_time(name)

    findings = evaluate(rows, newest, now, birth)
    code, report = render(findings, unruled, orphaned, len(rows), grace_notes)

    tenure_summary: dict[str, Any] | None = None
    if args.tenure or args.file_tenure:
        tenure_report, tenure_summary, tenure_errors = run_tenure(rows, now, act=args.file_tenure)
        report += "\n" + tenure_report
        if tenure_errors and code == 0:
            # A tenure write that failed is a blind owner, not a clean board (#5935).
            code = 1

    if args.json:
        print(
            json.dumps(
                {
                    "now": now.isoformat(),
                    "exit": code,
                    "findings": findings,
                    "unruled": unruled,
                    "orphaned": orphaned,
                    "grace_notes": grace_notes,
                    "birth": birth,
                    "tenure": tenure_summary,
                },
                indent=2,
            )
        )
    else:
        print(report)

    if code == 2 and args.allow_unverified:
        print("\n(--allow-unverified: the blind run is being treated as non-fatal at this call site.)")
        return 0
    return code


if __name__ == "__main__":
    sys.exit(main())
