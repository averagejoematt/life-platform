"""owner_actions.py — ADR-170: the alarms and notices only the owner can act on.

The owner's inbox carries ONE kind of platform email: a step only he can take. Every alarm
and ops notice still reaches the digest queue and is logged in full each morning, but the
daily email is sent only when one of the entries below is live, and its subject is the
instruction ("Do: approve the chronicle draft"), not the alarm name.

Everything else (ADR-170, amended 2026-12-13):
  * an IMPORTANT alarm — one routed to the urgent or the paging topic — that is still red at
    send time is listed in the same daily email under its condition, its age and the action
    (`ALARM_WORDS` below). The owner's action for a code or config red is to open a Claude
    Code session in the repo (`SESSION_ACTION`); the session does the work;
  * a digest-only alarm is logged in the full record and counted in one line, never listed.

An entry belongs here only if the fix needs the owner himself: his approval, his login, his
body, or his money. "A human should look at it" is not enough — that is a session's job.
`tests/test_owner_action_inbox.py` holds every pattern to a real producer (a declared alarm
or a literal notice subject in source), so an entry cannot outlive the thing it matches.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass


@dataclass(frozen=True)
class OwnerAction:
    patterns: tuple[str, ...]  # fnmatch, matched case-insensitively against AlarmName / notice subject
    short: str  # the subject line's instruction: "approve the chronicle draft"
    do: str  # the whole step, imperative, with where to do it
    why_you: str  # why no machine or session can do it instead


OWNER_ACTIONS: tuple[OwnerAction, ...] = (
    OwnerAction(
        # #6664: `chronicle-delivery-heartbeat` left this entry. A draft awaiting approval is a sanctioned hold that
        # keeps the heartbeat OK, so the heartbeat red never means "approve the draft" — it means this week's
        # installment was not written or not delivered (ALARM_WORDS below).
        patterns=("chronicle-autopublish-held",),
        short="approve or hold the chronicle draft",
        do=(
            "Open the chronicle preview email and press Approve — or reply in a Claude session "
            "'hold week N' if you want it skipped. Nothing reaches subscribers until you do."
        ),
        why_you="A chronicle publishes to subscribers only with your approval (#4694).",
    ),
    OwnerAction(
        patterns=("panelcast-autopublish-held", "[panel] episode wk* held for review*"),
        short="approve or drop the held Panel episode",
        do="Listen to the held Panel episode and approve or drop it (a Claude session can fetch the draft and play it back).",
        why_you="A Panel episode publishes only with your approval (#4694).",
    ),
    OwnerAction(
        patterns=("ingest-auth-unhealthy*",),
        short="reconnect a data source",
        do=(
            "Reconnect the source named below — its login expired. Start a Claude session and say "
            "'re-auth <source>'; it walks you through the sign-in."
        ),
        why_you="Only you can sign in to your own accounts.",
    ),
    OwnerAction(
        patterns=("calibration-deadman",),
        short="log the overdue calibration",
        do="Take and log the overdue calibration this week — tape measurements, progress photos or the titration run.",
        why_you="Only you can take the measurement.",
    ),
    OwnerAction(
        patterns=("fitness-battery-missed",),
        short="do the fitness test battery",
        do="Do the fitness test battery and log it in Hevy (or tell the coach your results in a session).",
        why_you="Only you can do the test.",
    ),
    OwnerAction(
        patterns=("budget-tier-hardstop", "paging-budget-tier-3", "*budget tier raised *→3*"),
        short="decide on AI spend (paused at the ceiling)",
        do=(
            "All AI is paused at the monthly ceiling until the 1st. Decide: leave it paused, or raise "
            "the ceiling for the month (surge mode) — tell a Claude session which."
        ),
        why_you="Spending more money is your call (ADR-063 / ADR-133).",
    ),
)

# A standing owner red that did not newly fire re-surfaces once a week, not daily — a to-do
# repeated every morning is the noise ADR-170 removes. Monday = weekday 0 (Pacific).
STANDING_REMINDER_WEEKDAY = 0


def owner_action_for(name: str) -> OwnerAction | None:
    """The owner action an alarm name / notice subject asks for, or None (not the owner's job)."""
    n = (name or "").strip().lower()
    for action in OWNER_ACTIONS:
        # '[' is literal in our subjects ("[Panel] …"), never an fnmatch character class.
        if any(fnmatch.fnmatchcase(n, p.lower().replace("[", "[[]")) for p in action.patterns):
            return action
    return None


# ── ADR-170 amendment 2026-12-13 (#6654): the words for an important standing red ─────────────
# Owner direction 2026-12-13: "One concise daily email for other unresolved important alarms,
# identifying the condition, duration and required action." The alert digest lists every alarm
# routed to the urgent or the paging topic that is still in ALARM at send time; the entries
# below say what each family means and what to do. Each condition is taken from the alarm's own
# CDK declaration (its comment or AlarmDescription), not guessed. A family groups alarms that
# say the same thing, so one red day reads as one line group, not five.
#
# `tests/test_alert_digest_important_6654.py` holds every urgent- or paging-routed alarm the
# platform model declares in us-west-2 to an entry here or in OWNER_ACTIONS, so an alarm added to
# the urgent set without words reds a test instead of mailing a bare name.

#: The one honest action for a code or config red at rest: the session's pre-flight lists the
#: alarm and the session does the diagnosis and the fix.
SESSION_ACTION = "Open a Claude Code session in the repo; its pre-flight lists this alarm, and the session diagnoses and fixes it."


@dataclass(frozen=True)
class AlarmWords:
    patterns: tuple[str, ...]  # fnmatch, case-insensitive, against AlarmName
    family: str  # subject-sized: "the Morning Brief did not send"
    condition: str  # the condition in plain words, one or two sentences
    check: str = ""  # what the owner can check himself before a session, if anything


ALARM_WORDS: tuple[AlarmWords, ...] = (
    AlarmWords(
        patterns=("life-platform-alert-digest-errors", "life-platform-alert-digest-queue-age"),
        family="the alert email's sender failed",
        condition=(
            "The function that sends this email errored, or its queue has held a notification for 48 hours "
            "(the queue keeps them 25 hours, so older ones are lost). These two also page."
        ),
    ),
    AlarmWords(
        patterns=("paging-pipeline-dead",),
        family="the data pipeline is down",
        condition="Eight or more data sources are stale at once: the whole ingestion pipeline has stopped, not one device. This also pages.",
    ),
    AlarmWords(
        patterns=("life-platform-canary-ddb-failure", "life-platform-canary-s3-failure"),
        family="the site's storage is failing",
        condition="The canary cannot read the database (DynamoDB) or the bucket (S3) the site serves from: a serving outage. This also pages.",
    ),
    AlarmWords(
        patterns=(
            "daily-brief-not-sent-24h",
            "daily-brief-no-invocations-24h",
            "life-platform-daily-brief-errors",
            "slo-daily-brief-delivery",
        ),
        family="the Morning Brief did not send",
        condition="The Morning Brief did not go out: no send for a full day, the function did not run, or a run raised an error.",
        check="Check your inbox for this morning's brief.",
    ),
    AlarmWords(
        # #6664 (owner decision 2026-12-13): a missed Chronicle week reaches the owner here, in plain words. Only his
        # editorial hold on THIS week's installment keeps the heartbeat OK; a hold on an older week does not.
        patterns=("chronicle-delivery-heartbeat",),
        family="a Chronicle week was not written or not delivered",
        condition=(
            "No Chronicle installment reached subscribers for 7 days and no draft or decision of yours covers this "
            "week's: this week's installment was not written (the AI budget hard stop, a generation failure, or the "
            "generator did not run) or it was published and not delivered. Each missed week is recorded with its "
            "reason, which the session's pre-flight prints; nothing is written in its place."
        ),
        check="If this email also says AI is paused at the ceiling, the budget hard stop is why the week was not written.",
    ),
    AlarmWords(
        patterns=("weekly-signal-delivery-heartbeat",),
        family="the Weekly Signal did not send",
        condition="No Sunday Weekly Signal was delivered for 7 days in a row; subscribers missed it.",
    ),
    AlarmWords(
        patterns=("ingest-consecutive-failures-*",),
        family="a device's data is not arriving",
        condition="One data source's ingestion has failed 3 or more runs in a row (the source is the alarm name's last word).",
        check="Open that device's app and check it is logged in and syncing.",
    ),
    AlarmWords(
        patterns=("life-platform-ingestion-dlq-messages", "life-platform-dlq-consumer-errors"),
        family="ingestion runs are failing all retries",
        condition=(
            "An ingestion run failed every retry and is waiting in the dead-letter queue (kept 14 days), "
            "or the function that drains that queue is erroring."
        ),
    ),
    AlarmWords(
        patterns=("life-platform-ddb-throttled-requests",),
        family="the database is rejecting writes",
        condition="DynamoDB throttled writes to the platform table; a throttled write can drop data.",
    ),
    AlarmWords(
        patterns=("site-api-errors", "site-api-handled-5xx", "site-api-p95-latency-sustained", "site-api-throttles"),
        family="the site's API is failing for readers",
        condition=(
            "The public site's API is failing or slow for readers: errors raised, 5 or more 500 responses in 15 minutes, "
            "5-second responses held for 15 minutes, or requests refused at the concurrency cap."
        ),
        check="Open averagejoematt.com on your phone and see whether pages load.",
    ),
    AlarmWords(
        patterns=("site-api-ai-errors", "site-api-ai-throttles"),
        family="the site's AI answers are failing",
        condition="The site's AI function (the ask-the-coaches answers) raised errors or refused requests at its concurrency cap.",
    ),
    AlarmWords(
        patterns=("ai-canary-overall", "ai-canary-blind", "ai-canary-heartbeat"),
        family="the AI answer check failed",
        condition=(
            "The check over the public AI answers found a bad answer (empty, a vendor name, an ungrounded number, a "
            "blocked term), could not reach the answers at all, or has not run for 4 days."
        ),
    ),
    AlarmWords(
        patterns=("site-api-content-filter-fallback",),
        family="the privacy filter is on its fallback",
        condition=(
            "The site's privacy content filter could not load its word list and is serving the fail-closed fallback: "
            "pages hide more than they should; nothing private leaks."
        ),
    ),
    AlarmWords(
        patterns=("monitoring-audit-critical-failed",),
        family="the monitoring audit found a new critical failure",
        condition=(
            "In the last 24 hours the twice-daily monitoring audit found a critical check that had just begun failing, "
            "or that it could not read. It may have cleared since."
        ),
    ),
    AlarmWords(
        patterns=("monitoring-audit-silent",),
        family="a monitoring audit run was missed",
        condition=(
            "Fewer than two of the twice-daily monitoring audit runs completed in the last 26 hours: one was missed, "
            "did not finish, or could not read what it checks."
        ),
    ),
    AlarmWords(
        patterns=("ai-daily-spend-high-urgent", "ai-tokens-platform-daily-total-urgent"),
        family="AI spend ran high today",
        condition=(
            "AI spend or AI output for the day passed the runaway bar outside a reset window. "
            "The cost governor still caps the month, and the hard stop pages."
        ),
    ),
)


def alarm_words_for(name: str) -> AlarmWords | None:
    """The words for an important (urgent- or paging-routed) alarm, or None (the generic line applies)."""
    n = (name or "").strip().lower()
    for words in ALARM_WORDS:
        if any(fnmatch.fnmatchcase(n, p.lower()) for p in words.patterns):
            return words
    return None
