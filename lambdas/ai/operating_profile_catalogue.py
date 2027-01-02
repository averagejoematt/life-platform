"""operating_profile_catalogue.py — the vocabulary of the operating profile (#6748).

The operating profile is one SSM parameter that states the mode of each AI capability
(`ai/operating_profile.py` reads it). This module is the registry that parameter is
validated against, and the census of which model-calling job each key governs:

  * `KEYS`      — every governing key: the modes it accepts and, per mode, which triggers may
                  run. `coach_narratives` has five modes; every other key is `on` / `off`.
  * `STANDING_EXCEPTIONS`, `ALL_AI_CONSEQUENCES`, `ALL_AI_DOES_NOT_REACH` — what keeps running
                  under the scheduled master, what the emergency control does to each key, and
                  what it cannot reach: data, so a command can print it before a change is made.
  * `PROFILES`  — the five named profiles. Each supplies the two master switches, the
                  exception list and a mode for EVERY key. `FULL` is today's behaviour and the
                  default when the parameter is absent, unreadable or invalid.
  * `AI_JOBS`   — one row per model-calling job: the deployed function (and schedule-table row)
                  or the CI workflow that runs it, how it is triggered, and its governing key.
  * `ROUTE_KEY` — every `model_routing.ROUTES` name → its key (None: a shared default route,
                  or a route that is not profile-governed; the calling job's row decides).
  * `FEATURE_KEY` / `FEATURE_SHARED` — every `budget_guard._FEATURE_CUTOFF` feature is in
                  exactly one of the two: mapped to the ONE key it belongs to, or listed with
                  the reason it spans several.

Leaf module: it imports nothing from the repo, so anything may read it.

Nothing here is enforced by itself. `tests/test_operating_profile_coverage.py` holds the
census against the tree in both directions: a deployed function or scheduled workflow that can
reach a model call with no row here fails, and a row naming something that no longer exists
fails. A scheduled job can never carry `key=None`, so there is no ungoverned scheduled job.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

# ── Triggers ────────────────────────────────────────────────────────────────────────────
SCHEDULED = "scheduled"  # a cron (EventBridge rule or a workflow `schedule:`)
ON_DEMAND = "on_demand"  # a person asked: an MCP tool, a reader question, a message reply
INVOKED = "invoked"  # a function another job invokes; it runs under its caller's trigger
PULL_REQUEST = "pull_request"  # a CI gate on a pull request
MANUAL = "manual"  # a workstation script, a manual workflow dispatch, or a function only run by hand
TRIGGERS = (SCHEDULED, ON_DEMAND, INVOKED, PULL_REQUEST, MANUAL)

#: The two triggers a decision is made for. An `invoked` job is decided under the trigger of
#: the run that invoked it (scheduled unless that run marked itself on-demand).
DECIDED_TRIGGERS = (SCHEDULED, ON_DEMAND)
#: Triggers a job may have with no governing key. Never `scheduled`.
UNGOVERNED_TRIGGERS = (PULL_REQUEST, MANUAL)

ON, OFF = "on", "off"
MASTER_VALUES = (ON, OFF)

_BOTH = frozenset(DECIDED_TRIGGERS)
_NONE: frozenset = frozenset()


@dataclass(frozen=True)
class Key:
    """One governing key. `modes` maps each accepted mode to the triggers that may run in it;
    `stale` says what stops being refreshed while the key is off."""

    modes: Mapping[str, frozenset]
    stale: str
    #: A `coach_narratives`-style key whose parameter entry must carry `since` and `prev`, so
    #: a monitor can judge a past day by the mode in force on that day.
    history: bool = False


def _switch(stale: str) -> Key:
    return Key(modes={ON: _BOTH, OFF: _NONE}, stale=stale)


# ── Coach narrative modes ───────────────────────────────────────────────────────────────
FULL_MODE, WEEKLY, CONSOLIDATED, ON_DEMAND_MODE = "full", "weekly", "consolidated", "on_demand"


@dataclass(frozen=True)
class NarrativeMode:
    """What a coach-narrative mode means to the cadence predicates and their consumers."""

    weekdays: tuple  # date.weekday() values a scheduled narrative is written on
    reads_weekly_brief: bool  # consumers read the weekly brief instead of a narrative
    paused: bool  # no scheduled narrative is expected: dead-mans and gauges stand down


#: `full` must equal `coach.narrative_cadence.NARRATIVE_WEEKDAYS` (Monday, Thursday) — held by
#: tests/test_operating_profile_default_is_today.py.
NARRATIVE_MODES: dict[str, NarrativeMode] = {
    FULL_MODE: NarrativeMode(weekdays=(0, 3), reads_weekly_brief=False, paused=False),
    WEEKLY: NarrativeMode(weekdays=(0,), reads_weekly_brief=False, paused=False),
    CONSOLIDATED: NarrativeMode(weekdays=(), reads_weekly_brief=True, paused=True),
    ON_DEMAND_MODE: NarrativeMode(weekdays=(), reads_weekly_brief=True, paused=True),
    OFF: NarrativeMode(weekdays=(), reads_weekly_brief=True, paused=True),
}

COACH_NARRATIVES = "coach_narratives"
CHRONICLE = "chronicle"
PRIVACY_CLASSIFIER = "privacy_classifier"

# ── The keys ────────────────────────────────────────────────────────────────────────────
KEYS: dict[str, Key] = {
    COACH_NARRATIVES: Key(
        modes={
            FULL_MODE: _BOTH,
            WEEKLY: _BOTH,
            CONSOLIDATED: _NONE,
            ON_DEMAND_MODE: frozenset({ON_DEMAND}),
            OFF: _NONE,
        },
        stale="the per-coach narratives, the compressed coach history, the ensemble digest, the coach dialogue, the voice check",
        history=True,
    ),
    "coach_weekly_brief": _switch("the weekly public coach brief"),
    "coach_daily_reaction": _switch("the coach daily reflection and the moves line"),
    "coach_memoir": _switch("the coach memoir"),
    "daily_short_pieces": _switch("the daily brief's short AI pieces, including the lead read"),
    CHRONICLE: _switch("the weekly Chronicle, its story questions, editor pass and recall index"),
    "panel_podcast": _switch("the panel podcast script"),
    "weekly_assessment": _switch("the weekly digest commentary and the integrated weekly assessment"),
    "predictions": _switch("the structured prediction round"),
    "observatory": _switch("the expert analysis behind the observatory pages"),
    "research_tail": _switch(
        "hypotheses, the state narration, challenges, field notes, the review pack, anomaly narration, the daily insight"
    ),
    "plan_grade": _switch("the weekly grade of the committed training plan"),
    "training_predraft": _switch("the nightly pre-draft of the next session"),
    "nutrition_review": _switch("the nutrition review"),
    "legacy_outbound": _switch("the daily debrief, Monday compass, weekly plate, monthly digest and partner email"),
    "owner_messaging": _switch("coach nudges and the scheduled check-in messages"),
    "progress_photo_read": _switch("the weekly progress-photo read"),
    "extractors": _switch("note, journal, social and conversation extraction: unprocessed entries stay pending until it is on again"),
    "entry_reactions": _switch("the coach's short reaction to a journal entry or a post"),
    "availability_probe": _switch("the model availability ping"),
    "ask_canary": _switch("the reader-question quality canary"),
    "sentinel_semantic": _switch("the coherence sentinel's semantic pass"),
    "qa_nightly_judge": _switch("the nightly reader-prose judge"),
    "qa_ci_judges": _switch("the scheduled reader-truth, vision, fresh-eyes and golden-brief judges"),
    "qa_comprehension": _switch("the scheduled comprehension judge"),
    "remediation": _switch("the remediation agent's scheduled run"),
    "owner_tools": _switch("model-backed owner tools: critics, retros, estimates, reading tools"),
    "owner_messaging_replies": _switch("replies to the owner's messages and check-in answers"),
    "reader_ask": _switch("reader questions and the retrieval embeddings behind them"),
    PRIVACY_CLASSIFIER: _switch("social posts classified while it is off: each one is held"),
}

#: Keys no mode and neither master can stop: only the emergency control `all_ai` does. The
#: publish-time sensitivity classifier is a privacy control and it fails closed: with no verdict
#: a post is held, and only a cleared post is public (privacy/broadcast_sensitivity_gate.py).
STOPPED_ONLY_BY_ALL_AI = (PRIVACY_CLASSIFIER,)

#: Keys that keep running while `scheduled_ai_except_extractors` is `off`, each with the reason
#: (owner ruling 2027-01-01). Every resolved state carries them. Their own mode still applies.
STANDING_EXCEPTIONS: dict[str, str] = {
    "extractors": "reading structure out of the owner's own entries is part of taking them in; it writes no reader-facing text",
}

#: The only keys the parameter's `exceptions` list may name: a scheduled job of such a key
#: still runs while `scheduled_ai_except_extractors` is `off`, provided its own mode allows it.
EXCEPTION_KEYS = (CHRONICLE,)


# ── The emergency control ───────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Consequence:
    """What `all_ai: off` does to a group of keys, and what becomes of the work not done."""

    keys: tuple
    effect: str
    afterwards: str


_NAMED_CONSEQUENCES: tuple = (
    Consequence(
        keys=("extractors",),
        effect="no note, journal entry, post or conversation is read by a model; the raw record is still stored",
        afterwards="nothing is marked done: unprocessed entries, posts and conversations stay pending, and the next sweeps take "
        "those inside their look-back; older ones need an explicit re-run over their dates. A workout note keeps its "
        "rule-based reading, marked incomplete, until a re-extract run",
    ),
    Consequence(
        keys=(PRIVACY_CLASSIFIER,),
        effect="no post can be cleared. Social ingestion runs by hand and classifies every post of the last 7 days again, so "
        "a run made now holds all of them: new posts stay unpublished, and a post that was public can leave the site",
        afterwards="the next run by hand, with AI on, classifies the last 7 days again: a held post can then be cleared and "
        "published by the classifier alone. An older post keeps the verdict it has",
    ),
    Consequence(
        keys=(CHRONICLE,),
        effect="no instalment, story question or editor pass is written. The Tuesday question and the draft sweep still run, and "
        "an instalment the owner approves is still published, without its search index entry",
        afterwards="a skipped edition is deferred: it may be written later from retained evidence, on explicit request only. "
        "A missing index entry is added by the nightly check",
    ),
    Consequence(
        keys=("entry_reactions",),
        effect="no coach reacts to an entry or a post",
        afterwards="an entry with no reaction is offered again by the next sweeps inside their look-back",
    ),
    Consequence(
        keys=("owner_tools", "owner_messaging_replies", "reader_ask"),
        effect="a request that needs a model is refused and says it is paused; data tools and data pages still answer",
        afterwards="nothing queues: ask again once it is on",
    ),
)
_NAMED = {key for row in _NAMED_CONSEQUENCES for key in row.keys}

#: Every key in exactly one row. The last row is the rest: what each leaves stale is its `KEYS` row.
ALL_AI_CONSEQUENCES: tuple = _NAMED_CONSEQUENCES + (
    Consequence(
        keys=tuple(key for key in KEYS if key not in _NAMED),
        effect="the job returns early; the surfaces it feeds keep their last dated output",
        afterwards="the next scheduled run writes for its own date; no backlog is generated",
    ),
)

#: What `all_ai: off` does not stop, each with the reason. Every job row with no key is here.
ALL_AI_DOES_NOT_REACH: dict[str, str] = {
    "ci.panel-rubric-gate": "a pull-request gate: it runs in CI when a pull request touches the training prompts",
    "dev.scripts": "workstation scripts: a person starts them, and the dev-session cap bounds them",
    "speech-synthesis": "text-to-speech providers are not called through the model chokepoint; they read text already written",
}

# ── Profiles ────────────────────────────────────────────────────────────────────────────
FULL = "FULL"
DEFAULT_PROFILE = FULL


@dataclass(frozen=True)
class Profile:
    #: Stops every scheduled model call (writing, judging, grading, forecasting, probing) except
    #: the extractors. Not "generation": half of what it stops is judgement, not writing.
    scheduled_ai_except_extractors: str
    on_demand_ai: str
    exceptions: tuple
    modes: Mapping[str, str]


def _modes(**overrides: str) -> dict[str, str]:
    """Every key at its running mode (`full` / `on`), then the overrides."""
    base = {key: (FULL_MODE if key == COACH_NARRATIVES else ON) for key in KEYS}
    unknown = set(overrides) - set(base)
    if unknown:
        raise KeyError(f"profile overrides name unknown keys: {sorted(unknown)}")
    base.update(overrides)
    return base


_BALANCED = {COACH_NARRATIVES: WEEKLY, "research_tail": OFF, "ask_canary": OFF}
_LEAN = {**_BALANCED, COACH_NARRATIVES: CONSOLIDATED, "coach_daily_reaction": OFF}
# PRESERVATION: every key a schedule drives is off except the standing exceptions, and so are
# reader questions. The owner's own on-demand tools and message replies keep their own master.
_PRESERVATION_RUNS = ("owner_tools", "owner_messaging_replies", *STOPPED_ONLY_BY_ALL_AI, *STANDING_EXCEPTIONS)
_PRESERVATION = {key: OFF for key in KEYS if key not in _PRESERVATION_RUNS}

PROFILES: dict[str, Profile] = {
    FULL: Profile(scheduled_ai_except_extractors=ON, on_demand_ai=ON, exceptions=(), modes=_modes()),
    "BALANCED": Profile(scheduled_ai_except_extractors=ON, on_demand_ai=ON, exceptions=(), modes=_modes(**_BALANCED)),
    "LEAN": Profile(scheduled_ai_except_extractors=ON, on_demand_ai=ON, exceptions=(), modes=_modes(**_LEAN)),
    "PRESERVATION": Profile(scheduled_ai_except_extractors=OFF, on_demand_ai=ON, exceptions=(), modes=_modes(**_PRESERVATION)),
    # Exactly PRESERVATION plus the one named exception: the Chronicle keeps its schedule.
    "PRESERVATION_KEEP_CHRONICLE": Profile(
        scheduled_ai_except_extractors=OFF, on_demand_ai=ON, exceptions=(CHRONICLE,), modes=_modes(**{**_PRESERVATION, CHRONICLE: ON})
    ),
}


# ── The census of model-calling jobs ────────────────────────────────────────────────────
RUN = "run"  # the whole invocation is the job: a gate belongs at the top of the handler
STAGE = "stage"  # a model-calling stage inside a run that also does deterministic work:
#                  a gate belongs at the stage, and the rest of the run continues


@dataclass(frozen=True)
class Job:
    """One model-calling job. Exactly one of `function` (a deployed Lambda) or `workflow`
    (a file under .github/workflows/) names where it runs; `script` rows run on a workstation.
    `schedule` is the job's row key in config/schedules.json when a cron drives it."""

    name: str
    trigger: str
    key: Optional[str]
    function: str = ""
    schedule: str = ""
    workflow: str = ""
    scope: str = RUN
    note: str = ""


def _cron(name: str, key: str, function: str, schedule: str = "", scope: str = RUN, note: str = "") -> Job:
    return Job(name=name, trigger=SCHEDULED, key=key, function=function, schedule=schedule or function, scope=scope, note=note)


AI_JOBS: tuple = (
    # ── Coach narratives ────────────────────────────────────────────────────────────────
    _cron("daily-brief.narratives", COACH_NARRATIVES, "daily-brief", scope=STAGE, note="the narrative stage and its fan-out"),
    Job("narratives.orchestrator", INVOKED, COACH_NARRATIVES, function="coach-narrative-orchestrator"),
    Job("narratives.quality-gate", INVOKED, COACH_NARRATIVES, function="coach-quality-gate"),
    Job("narratives.state-update", INVOKED, COACH_NARRATIVES, function="coach-state-updater"),
    Job("narratives.ensemble-digest", INVOKED, COACH_NARRATIVES, function="coach-ensemble-digest"),
    Job("narratives.stance-refresh", INVOKED, COACH_NARRATIVES, function="coach-history-summarizer", note="one coach, after an event"),
    _cron("history-compression", COACH_NARRATIVES, "coach-history-summarizer", note="the Sunday compression"),
    _cron("inter-coach-dialogue", COACH_NARRATIVES, "inter-coach-dialogue"),
    _cron("voice-fidelity", COACH_NARRATIVES, "voice-fidelity-harness"),
    # ── The other coach surfaces, each with its own key ─────────────────────────────────
    _cron("weekly-public-brief", "coach_weekly_brief", "coach-history-summarizer", "coach-history-summarizer#PublicBrief"),
    _cron("structured-round", "predictions", "coach-history-summarizer", "coach-history-summarizer#StructuredRound"),
    _cron("coach-memoir", "coach_memoir", "coach-memoir"),
    _cron("coach-daily-reaction", "coach_daily_reaction", "coach-daily-reflection"),
    _cron("daily-brief.short-pieces", "daily_short_pieces", "daily-brief", scope=STAGE),
    _cron("coach-vision", "progress_photo_read", "coach-vision"),
    # ── The Chronicle ───────────────────────────────────────────────────────────────────
    _cron("chronicle", CHRONICLE, "wednesday-chronicle"),
    _cron("chronicle.story-questions", CHRONICLE, "wednesday-chronicle", "wednesday-chronicle#StoryQuestionsMonday"),
    Job("chronicle.recall-index", ON_DEMAND, CHRONICLE, function="chronicle-approve", scope=STAGE, note="the owner's approval click"),
    _cron("chronicle.recall-heal", CHRONICLE, "life-platform-qa-smoke", scope=STAGE, note="embeds an installment the index missed"),
    Job("chronicle.narrator-state", INVOKED, CHRONICLE, function="elena-state-updater"),
    _cron("panel-podcast", "panel_podcast", "coach-panel-podcast", "coach-panel-podcast#PanelHoldSweep"),
    # ── Weekly and research ─────────────────────────────────────────────────────────────
    _cron("weekly-digest", "weekly_assessment", "weekly-digest", scope=STAGE, note="commentary and the integrated assessment"),
    _cron("expert-analysis", "observatory", "ai-expert-analyzer"),
    _cron("hypothesis-engine", "research_tail", "hypothesis-engine", scope=STAGE),
    _cron("state-of-matthew", "research_tail", "state-of-matthew", scope=STAGE),
    _cron("challenge-generator", "research_tail", "challenge-generator"),
    _cron("field-notes", "research_tail", "field-notes-generate"),
    _cron("review-pack", "research_tail", "ai-review-pack", scope=STAGE),
    _cron("anomaly-narration", "research_tail", "anomaly-detector", scope=STAGE),
    _cron("daily-insight", "research_tail", "daily-insight-compute", scope=STAGE),
    # ── Training and nutrition ──────────────────────────────────────────────────────────
    _cron("panel-weekly-grade", "plan_grade", "life-platform-mcp-warmer", "life-platform-mcp-warmer#PanelWeeklyGrade"),
    _cron("nightly-predraft", "training_predraft", "life-platform-mcp-warmer", "life-platform-mcp-warmer#NightlyPredraft"),
    _cron("nutrition-review", "nutrition_review", "nutrition-review", scope=STAGE),
    # ── Older outbound mail ─────────────────────────────────────────────────────────────
    _cron("daily-debrief", "legacy_outbound", "daily-debrief", scope=STAGE),
    _cron("monday-compass", "legacy_outbound", "monday-compass", scope=STAGE),
    _cron("weekly-plate", "legacy_outbound", "weekly-plate", scope=STAGE),
    _cron("monthly-digest", "legacy_outbound", "monthly-digest", scope=STAGE),
    _cron("partner-email", "legacy_outbound", "partner-weekly-email", scope=STAGE),
    # ── Owner messaging ─────────────────────────────────────────────────────────────────
    _cron("coach-nudge", "owner_messaging", "coach-nudge", scope=STAGE),
    _cron(
        "telegram.event-outbound", "owner_messaging", "telegram-coach-worker", "telegram-coach-worker#TelegramEventOutbound", scope=STAGE
    ),
    _cron(
        "telegram.morning-checkin", "owner_messaging", "telegram-coach-worker", "telegram-coach-worker#TelegramMorningCheckin", scope=STAGE
    ),
    Job("telegram.replies", ON_DEMAND, "owner_messaging_replies", function="telegram-coach-worker"),
    # ── Extractors: a stage inside ingestion runs; ingestion itself is never gated ───────
    _cron("hevy-notes", "extractors", "hevy-backfill", scope=STAGE),
    _cron("journal-enrichment", "extractors", "journal-enrichment", scope=STAGE),
    _cron("social-enrichment", "extractors", "social-enrichment", scope=STAGE),
    _cron("journal-enrichment.reaction", "entry_reactions", "journal-enrichment", scope=STAGE, note="a coach reacts to an entry"),
    _cron("social-enrichment.reaction", "entry_reactions", "social-enrichment", scope=STAGE, note="a coach reacts to a post"),
    # ── Probes and scheduled judges ─────────────────────────────────────────────────────
    _cron("model-ping", "availability_probe", "life-platform-canary", scope=STAGE),
    _cron("ask-canary", "ask_canary", "life-platform-ai-quality-canary"),
    _cron("sentinel-semantic", "sentinel_semantic", "life-platform-coherence-sentinel", scope=STAGE),
    _cron("qa-nightly-judge", "qa_nightly_judge", "life-platform-qa-smoke", scope=STAGE),
    Job("ci.visual-qa-judges", SCHEDULED, "qa_ci_judges", workflow="visual-qa.yml", note="reader-truth and vision passes"),
    Job("ci.comprehension", SCHEDULED, "qa_comprehension", workflow="visual-qa.yml"),
    Job("ci.fresh-eyes", SCHEDULED, "qa_ci_judges", workflow="fresh-eyes.yml"),
    Job("ci.golden-brief", SCHEDULED, "qa_ci_judges", workflow="golden-brief-eval.yml"),
    Job("ci.remediation-agent", SCHEDULED, "remediation", workflow="remediation-agent.yml", note="also gated by remediation-mode"),
    # ── On demand ───────────────────────────────────────────────────────────────────────
    Job("mcp.owner-tools", ON_DEMAND, "owner_tools", function="life-platform-mcp"),
    Job("reader.ask", ON_DEMAND, "reader_ask", function="life-platform-site-api-ai"),
    # ── Stopped only by the emergency control, and then every post is held ───────────────
    Job("sensitivity.bluesky", MANUAL, PRIVACY_CLASSIFIER, function="bluesky-social-ingestion", scope=STAGE),
    Job("sensitivity.mastodon", MANUAL, PRIVACY_CLASSIFIER, function="mastodon-social-ingestion", scope=STAGE),
    Job("sensitivity.youtube", MANUAL, PRIVACY_CLASSIFIER, function="youtube-social-ingestion", scope=STAGE),
    # ── Not profile-governed: bounded by the CI dial and the workstation cap ─────────────
    Job("ci.panel-rubric-gate", PULL_REQUEST, None, workflow="panel-rubric-gate.yml"),
    Job("dev.scripts", MANUAL, None, note="workstation scripts: the dev-session cap bounds them"),
)

#: Schedule-table rows of a model-calling function whose own run makes no model call.
SCHEDULE_ROWS_WITHOUT_MODEL_CALL: dict[str, str] = {
    "life-platform-qa-smoke#MonitoringAuditMidday": "the report-only monitoring audit (#6747): the event's mode is taken before the smoke check's handler, and it only reads metrics",
    "life-platform-qa-smoke#MonitoringAuditNight": "the report-only monitoring audit (#6747): the event's mode is taken before the smoke check's handler, and it only reads metrics",
    "wednesday-chronicle#OwnerWordsQuestionTuesday": "one fixed question by email (_send_tuesday_question)",
    "chronicle-approve": "the daily sweep holds a stale draft; only the owner's approval click indexes one",
    "telegram-coach-worker#TelegramEveningCheckin": "sends one fixed prompt and calls no model",
    "hevy-backfill#HevyReconciliation": "compares the vendor's workout count with the stored rows",
    "hevy-backfill#HevyTemplateIndexRebuild": "republishes the exercise template index from the vendor's catalogue",
    "life-platform-mcp-warmer": "the nightly cache warmer runs two deterministic data tools (mcp/warmer.py)",
}

#: Scheduled workflows that import the model plumbing without calling a model on a schedule.
WORKFLOWS_WITHOUT_SCHEDULED_MODEL_CALL: dict[str, str] = {
    "eval-harvest.yml": "harvests stored outputs into fixtures; it imports lambdas modules and sends nothing to a model",
    "pii-endpoint-sweep.yml": "a deterministic sweep of public endpoints; the import is transitive only",
    "served-coach-facts.yml": "a deterministic check of served facts; the import is transitive only",
    "web-preview-deploy.yml": "the vision judge runs only on a manual dispatch with ai_qa=true; a scheduled run reports it skipped",
    "webkit-mobile-qa.yml": "runs the screenshot pass without the AI flags",
}

# ── Model routes → key ──────────────────────────────────────────────────────────────────
_ROUTE_GROUPS: dict[Optional[str], str] = {
    # None: the two shared default routes (whatever job calls them decides) and the
    # pull-request rubric gate (not profile-governed).
    None: "shared.narrative shared.workhorse charter.judge_gate",
    COACH_NARRATIVES: (
        "coach_narrative coach_narrative.history_summary coach_narrative.quality_gate coach_narrative.state_update "
        "ensemble inter_coach_dialogue voice_fidelity"
    ),
    "coach_weekly_brief": "coach_narrative.public_brief",
    "coach_daily_reaction": "coach_narrative.moves_cast coach_narrative.moves_line",
    "coach_memoir": "coach_narrative.memoir",
    "daily_short_pieces": "coach_narrative.lead_read",
    "predictions": "coach_narrative.structured_forecast",
    CHRONICLE: "chronicle coach_narrative.elena_state story.desk story.editor story.questions story.writer",
    "panel_podcast": (
        "chronicle.panel_podcast chronicle.panel_podcast_intro chronicle.panelcast_qa chronicle.panelcast_craft "
        "chronicle.panelcast_punch_up"
    ),
    "weekly_assessment": "weekly_digest weekly_assessment",
    "observatory": "expert_analyzer coach_thread_extract",
    "research_tail": (
        "state_of_matthew anomaly_detector challenge_generator daily_insight field_notes hypothesis_engine "
        "hypothesis_engine.check review_pack.critic"
    ),
    "plan_grade": "charter.judge",
    "training_predraft": "charter.narrative",
    "legacy_outbound": "daily_debrief monthly_digest partner_email",
    "progress_photo_read": "coach_vision",
    "extractors": "conversation_enrichment journal_enrichment social_enrichment training_notes",
    "availability_probe": "bedrock_canary",
    "ask_canary": "website_ai.quality_canary",
    "sentinel_semantic": "coherence_semantic",
    "qa_nightly_judge": "reader_truth_qa",
    "owner_tools": (
        "charter.retro eyeball_estimate horizons_retrospective nutrition.critics plan_critics reading.constellation "
        "reading.enrich reading.onboarding reading.recall"
    ),
    "owner_messaging_replies": "coach_chat_summary coach_checkin coach_telegram",
    "reader_ask": "website_ai semantic_recall.embed",
    PRIVACY_CLASSIFIER: "broadcast_sensitivity",
}
ROUTE_KEY: dict[str, Optional[str]] = {route: key for key, routes in _ROUTE_GROUPS.items() for route in routes.split()}

# ── Budget features → key ───────────────────────────────────────────────────────────────
#: A budget feature that belongs to exactly ONE key. `coach_narrative` is deliberately not
#: here: that one feature gates the narratives, the weekly brief, the lead read, the moves
#: line, the memoir and the Chronicle's state update, which are six different keys.
_FEATURE_GROUPS: dict[str, str] = {
    COACH_NARRATIVES: "ensemble",
    CHRONICLE: "chronicle chronicle_editor",
    "daily_short_pieces": "daily_brief_ai",
    "predictions": "structured_forecast",
    "research_tail": "state_of_matthew",
    "plan_grade": "charter_judge",
    "training_predraft": "charter_narrative",
    "legacy_outbound": "daily_debrief",
    "owner_messaging": "coach_nudge",
    "progress_photo_read": "coach_vision",
    "extractors": ("conversation_enrichment journal_enrichment social_enrichment training_notes"),
    "entry_reactions": "coach_diary_reaction coach_social_reaction",
    "sentinel_semantic": "coherence_semantic",
    "qa_ci_judges": "visual_ai_qa",
    "qa_comprehension": "comprehension_qa",
    "owner_tools": "charter_retro eyeball_estimate horizons_retrospective nutrition_critics",
    PRIVACY_CLASSIFIER: "broadcast_sensitivity",
}
FEATURE_KEY: dict[str, str] = {feature: key for key, features in _FEATURE_GROUPS.items() for feature in features.split()}

#: Budget features with no single key, each with the reason.
FEATURE_SHARED: dict[str, str] = {
    "coach_narrative": "gates six keys: narratives, weekly brief, lead read, moves line, memoir, Chronicle state update",
    "website_ai": "reader questions (reader_ask) and the canary that probes them (ask_canary)",
    "reader_truth_qa": "the nightly judge in the Lambda (qa_nightly_judge) and the same judge in CI (qa_ci_judges)",
    "semantic_recall": "reader retrieval (reader_ask) and the Chronicle's recall index (chronicle)",
    "plan_critics": "on-demand critics (owner_tools) and the nightly pre-draft's red team (training_predraft)",
    "charter_judge_gate": "the pull-request rubric gate: not profile-governed",
}
