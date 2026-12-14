"""
tests/test_remediation_agent.py — Phase 4: the agent's eyes on content.

Two things matter here:
  1. The agent reads the Coherence Sentinel's durable findings
     (coherence-log/latest.json) and surfaces them ONLY when they're flagging —
     an OK record is noise, not a signal.
  2. The SAFETY INVARIANT: nothing the agent proposes can merge without a human.
     Since #2833 (ADR-129 amendment 2026-08-30 — shadow is permanent) that is
     structural rather than a gate's allowlist: the auto-merge gate module and the
     auto-earn path are gone, the workflow has no merge step, and `gh pr merge` is
     disallowed in-band. The tests in the #2833 block below hold that shape.
"""

import os
import pathlib
import sys

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "remediation"))

import agent  # noqa: E402


class _Body:
    def __init__(self, data):
        self._data = data

    def read(self):
        return self._data


def _patch_s3(monkeypatch, payload):
    import json

    def _get(**kw):
        assert kw["Key"] == "coherence-log/latest.json"
        return {"Body": _Body(json.dumps(payload).encode())}

    monkeypatch.setattr(agent._s3, "get_object", _get)


def test_coherence_ok_record_is_not_a_signal(monkeypatch):
    _patch_s3(monkeypatch, {"status": "ok", "findings": [], "alarms": []})
    assert agent._coherence_findings() is None


def test_coherence_alarm_surfaces_only_flagging_findings(monkeypatch):
    _patch_s3(
        monkeypatch,
        {
            "status": "alarm",
            "date": "2026-06-28",
            "alarms": ["prediction_health"],
            "findings": [
                {"name": "prediction_health", "status": "alarm", "detail": "8 closed, 0 decided"},
                {"name": "facts_agreement", "status": "ok", "detail": "fine"},
                {"name": "endpoint_shape:vitals", "status": "warn", "detail": "thin"},
            ],
            "semantic": {"coherent": False, "issues": ["coach invented a weight number"]},
            "digest": "COHERENCE SENTINEL — ALARM",
        },
    )
    out = agent._coherence_findings()
    assert out is not None
    assert out["status"] == "alarm"
    names = {f["name"] for f in out["findings"]}
    assert names == {"prediction_health", "endpoint_shape:vitals"}  # the OK one is dropped
    assert out["semantic"]["coherent"] is False


def test_coherence_missing_artifact_is_fail_soft(monkeypatch):
    def _boom(**kw):
        raise RuntimeError("NoSuchKey")

    monkeypatch.setattr(agent._s3, "get_object", _boom)
    assert agent._coherence_findings() is None  # no raise


def test_coherence_is_in_the_actionable_signal_set(monkeypatch):
    # A flagging coherence record alone (no alarms/CI/DLQ) must count as actionable.
    _patch_s3(monkeypatch, {"status": "alarm", "findings": [{"name": "x", "status": "alarm"}], "alarms": ["x"]})
    monkeypatch.setattr(agent, "_cw", _Stub())
    monkeypatch.setattr(agent, "_sqs", _Stub())
    monkeypatch.setattr(agent.subprocess, "run", lambda *a, **k: _Stub(returncode=1, stdout="[]"))
    signals = agent.gather_signals(None)
    assert signals["coherence"] is not None


class _Stub:
    def __init__(self, **kw):
        self.__dict__.update(kw)

    def describe_alarms(self, **kw):
        return {"MetricAlarms": []}

    def get_queue_attributes(self, **kw):
        raise RuntimeError("no dlq in test")


# ── The safety invariant: content can never auto-merge ───────────────────────

_CONTENT_MARKERS = (
    "prompt",
    "coach",
    "bedrock",
    "ai_calls",
    "ai_summaries",
    "ai_expert",
    "canonical_facts",
    "narrative",
    "daily_brief",
    "panelcast",
    "chronicle",
)


# ── #2833: shadow is permanent — no self-merge path, no auto-earn path ──────
#
# The owner decision (issue #2833, 2026-08-29) retired `auto` mode outright. These tests
# hold the resulting SHAPE, not a gate's configuration: the gate module is gone, the
# workflow has no merge step, the agent forbids `gh pr merge` in-band, the earn marker
# machinery is gone, and a stale `auto` in SSM is coerced to shadow and REPORTED rather
# than honoured. IAM stays a human-merged class by the same structure (#2611's decision
# is now simply "everything is human-merged").

_WORKFLOW_PATH = pathlib.Path(_REPO, ".github", "workflows", "remediation-agent.yml")
_AGENT_SRC = pathlib.Path(agent.__file__).read_text(encoding="utf-8")


def _workflow_without_comments():
    return "\n".join(line for line in _WORKFLOW_PATH.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#"))


def test_automerge_gate_module_is_retired():
    assert not pathlib.Path(_REPO, "remediation", "automerge.py").exists(), "#2833 retired remediation/automerge.py — do not resurrect it"


def test_workflow_has_no_merge_step():
    wf = _workflow_without_comments()
    assert "automerge" not in wf, "the workflow still runs an auto-merge step"
    assert "gh pr merge" not in wf, "the workflow merges PRs — shadow is permanent (#2833)"


def test_agent_forbids_merging_in_band():
    assert '"Bash(gh pr merge *)"' in _AGENT_SRC, "the agent's disallowed_tools no longer forbids `gh pr merge`"


def test_no_auto_earn_machinery_remains():
    for name in ("earn_or_shadow_check", "EARN_MARKER_KEY", "AUTO_EARN_WINDOW_DAYS"):
        assert not hasattr(agent, name), f"{name} is back — the auto-earn path was retired by #2833"
    assert "auto_earn_marker" not in _AGENT_SRC


def test_live_modes_are_off_and_shadow_only():
    assert agent._LIVE_MODES == ("off", "shadow")


def _modes(monkeypatch, mode, tier="0"):
    values = {agent.MODE_PARAM: mode, agent.BUDGET_PARAM: tier}
    monkeypatch.setattr(agent, "_param", lambda name, default: values.get(name, default))


def test_gate_shadow_and_off_keep_their_semantics(monkeypatch):
    _modes(monkeypatch, "shadow")
    assert agent.gate() == "shadow"
    assert agent._stale_mode is None
    assert agent.stale_mode_escalation() is None
    _modes(monkeypatch, "off")
    assert agent.gate() is None
    _modes(monkeypatch, "shadow", tier="3")
    assert agent.gate() is None


def test_gate_coerces_retired_auto_to_shadow_and_reports_it(monkeypatch):
    """`auto` is rejected as a grant but not as a run: triage still happens (as shadow) and
    the operator gets a named needs-human line telling them the parameter is stale."""
    _modes(monkeypatch, "auto")
    assert agent.gate() == "shadow"
    item = agent.stale_mode_escalation()
    assert item is not None
    assert "'auto'" in item["issue"] and "shadow" in item["action"] and "remediation-mode" in item["action"]
    # and it clears again once the parameter is sane
    _modes(monkeypatch, "shadow")
    agent.gate()
    assert agent.stale_mode_escalation() is None


def test_clean_run_email_still_carries_a_stale_mode_line(monkeypatch):
    """The no-signals early return must not swallow the one deterministic line this run
    has to say — otherwise a stale `auto` is invisible exactly on quiet days."""
    _modes(monkeypatch, "auto")
    monkeypatch.setattr(
        agent,
        "gather_signals",
        lambda ev: {"alarms": [], "ci_failures": [], "dlq": {}, "coherence": None, "drift": None, "urgent": None},
    )
    emailed = {}
    monkeypatch.setattr(agent, "email_report", lambda report, mode: emailed.update(report=report, mode=mode))
    assert agent.main() == 0
    assert emailed["mode"] == "shadow"
    assert any("'auto'" in i["issue"] for i in emailed["report"]["needs_human"])


def test_prompt_and_taxonomy_keep_iam_human_merged():
    prompt = open(os.path.join(_REPO, "remediation", "prompt.md")).read()
    taxonomy = open(os.path.join(_REPO, "docs", "REMEDIATION_TAXONOMY.md")).read()
    assert "An IAM fix is never A" in prompt
    assert "Missing IAM grant" in taxonomy and "Bucket B" in taxonomy
    assert "Do NOT merge" in prompt


# ── #396: report-first skeleton, ack ledger ─────────────────────────────────────────────


def test_skeleton_report_lists_every_signal(tmp_path):
    signals = {
        "alarms": [{"name": "slo-source-freshness"}, {"name": "coherence-overall", "acked": {"bucket": "stale"}}],
        "ci_failures": [{"databaseId": 123, "displayTitle": "CI red on main"}],
        "dlq": {"depth": 2},
        "coherence": {"date": "2026-07-04"},
        "drift": {"status": "drift"},
        "urgent": None,
    }
    path = str(tmp_path / "report.json")
    skeleton = agent.write_skeleton_report(path, signals)
    import json as _json

    on_disk = _json.load(open(path))
    assert on_disk == skeleton
    assert on_disk["_skeleton"] is True
    kinds = [(d["kind"], d["id"]) for d in on_disk["untriaged"]]
    assert ("alarm", "slo-source-freshness") in kinds
    assert ("alarm", "coherence-overall") in kinds
    assert ("ci_failure", "123") in kinds
    assert ("dlq", "ingestion-dlq") in kinds
    assert ("coherence", "2026-07-04") in kinds
    assert ("drift", "weekly-drift") in kinds
    # A burned turn budget now yields THIS file — valid, buckets empty,
    # everything honestly listed as untriaged.
    assert on_disk["auto_fixed"] == [] and on_disk["needs_human"] == []


def test_annotate_acked_marks_unexpired_only():
    from datetime import datetime, timedelta, timezone

    now = datetime(2026, 7, 4, tzinfo=timezone.utc)
    ledger = {
        "slo-source-freshness": {
            "acked_at": (now - timedelta(days=2)).isoformat(),
            "expires": (now + timedelta(days=5)).isoformat(),
            "bucket": "needs_human",
            "conclusion": "behavioral quiet stretch — re-auth not needed",
        },
        "old-alarm": {
            "acked_at": (now - timedelta(days=20)).isoformat(),
            "expires": (now - timedelta(days=13)).isoformat(),
            "bucket": "stale",
            "conclusion": "expired ack",
        },
    }
    signals = {"alarms": [{"name": "slo-source-freshness"}, {"name": "old-alarm"}, {"name": "fresh-alarm"}]}
    agent.annotate_acked(signals, ledger, now=now)
    by_name = {a["name"]: a for a in signals["alarms"]}
    assert by_name["slo-source-freshness"]["acked"]["bucket"] == "needs_human"
    assert "acked" not in by_name["old-alarm"]  # expired — re-triage from scratch
    assert "acked" not in by_name["fresh-alarm"]


def test_update_ack_ledger_acks_needs_human_and_stale(monkeypatch):
    from datetime import datetime, timezone

    now = datetime(2026, 7, 4, tzinfo=timezone.utc)
    puts = {}
    monkeypatch.setattr(agent._s3, "put_object", lambda **kw: puts.update(kw))
    signals = {"alarms": [{"name": "slo-source-freshness"}, {"name": "ingest-liveness-unhealthy"}]}
    report = {
        "needs_human": [{"issue": "slo-source-freshness red", "action": "log a weigh-in"}],
        "stale": [{"summary": "ingest-liveness-unhealthy cleared after the 09:00 run"}],
        "auto_fixed": [],
        "prs": [],
    }
    ledger = agent.update_ack_ledger({}, report, signals, now=now)
    assert ledger["slo-source-freshness"]["bucket"] == "needs_human"
    assert ledger["ingest-liveness-unhealthy"]["bucket"] == "stale"
    assert puts.get("Key") == agent.ACK_LEDGER_KEY  # persisted


def test_update_ack_ledger_expires_old_entries(monkeypatch):
    from datetime import datetime, timedelta, timezone

    now = datetime(2026, 7, 4, tzinfo=timezone.utc)
    monkeypatch.setattr(agent._s3, "put_object", lambda **kw: None)
    ledger = {"dead": {"expires": (now - timedelta(days=1)).isoformat(), "bucket": "stale", "conclusion": ""}}
    out = agent.update_ack_ledger(ledger, {"needs_human": [], "stale": []}, {"alarms": []}, now=now)
    assert "dead" not in out


def test_prompt_instructs_incremental_report_and_ack_skip():
    src = open(os.path.join(os.path.dirname(__file__), "..", "remediation", "prompt.md")).read()
    assert "untriaged" in src
    assert "Report-first workflow" in src
    assert "Acked signals" in src
    assert "exact alarm name" in src


# ── #1228: orphan_functions triage must be region-aware ──────────────────────


def test_build_prompt_carries_region_aware_orphan_triage_rule():
    """#1228: the agent dismissed a live us-west-2 `orphan_functions` signal
    (email-subscriber) as a FALSE POSITIVE because the function name is
    "defined in web_stack.py" — without checking that web_stack.py deploys to
    us-east-1, a DIFFERENT region than the one the drift sentinel found the
    live orphan in. The assembled triage prompt (prompt.md + the taxonomy doc,
    via the REAL build_prompt code path the agent actually runs) must carry an
    explicit rule forbidding exactly that class of dismissal — grepping a
    function name into ANY stack file is not grounds for Bucket D unless that
    stack's deploy region matches the orphan's region."""
    signals = {
        "alarms": [],
        "ci_failures": [],
        "dlq": {},
        "coherence": None,
        "drift": {
            "status": "drift",
            "flagging": {"orphan_functions": {"status": "drift", "orphans": ["email-subscriber"]}},
        },
        "urgent": None,
    }
    prompt = agent.build_prompt("shadow", signals)
    low = prompt.lower()

    assert "orphan_functions" in prompt  # the signal itself made it into the prompt
    assert "region" in low
    # The rule must name the exact #1228 mistake as forbidden: a cross-region
    # stack definition clearing a same-region live orphan.
    assert "cross-region" in low or "different region" in low
    assert "false positive" in low
    assert "1228" in prompt  # traceable to the incident that motivated the rule


def test_taxonomy_forbids_cross_region_false_positive_dismissal():
    """The rubric doc itself (not just the assembled prompt) states the rule —
    REMEDIATION_TAXONOMY.md is read by a human too, not only fed to the agent."""
    src = open(os.path.join(os.path.dirname(__file__), "..", "docs", "REMEDIATION_TAXONOMY.md")).read()
    assert "orphan_functions" in src
    assert "STACKS" in src  # points at the region mapping the triage must consult
    low = src.lower()
    assert "cross-region" in low or "different region" in low
    assert "never" in low and "bucket d" in low


# ── #1201: the loop must fail loudly when triage doesn't complete ────────────


def test_triage_incomplete_flags_truncated_untriaged_run():
    # The exact #1201 failure mode: signals left untriaged + a truncated _raw tail.
    report = {
        "auto_fixed": [],
        "prs": [],
        "needs_human": [],
        "stale": [],
        "untriaged": [{"kind": "alarm", "id": "grading-stalled"}],
        "_raw": "Now let me create a branch and push this fix:",  # cut mid-sentence
    }
    assert agent.triage_incomplete(report) is True


def test_triage_complete_run_is_not_flagged():
    # All signals bucketed, no _raw → the loop closed; must NOT red the step.
    assert agent.triage_incomplete({"auto_fixed": [{"pr": "#9"}], "untriaged": []}) is False
    # Untriaged left over but the agent produced a parseable REPORT (no _raw) is an
    # honest partial, not the truncated-transcript failure — also not flagged.
    assert agent.triage_incomplete({"untriaged": [{"kind": "alarm", "id": "x"}]}) is False
    # A bare _raw with nothing untriaged (nothing left to close) is not flagged either.
    assert agent.triage_incomplete({"untriaged": [], "_raw": "..."}) is False


def test_triage_incomplete_non_dict_is_flagged():
    assert agent.triage_incomplete(None) is True


# ── #1204: alarm-aging escalation (deterministic, LLM-independent) ───────────


def _metric_alarm(name, age_hours, now):
    from datetime import timedelta

    return {
        "AlarmName": name,
        "StateReason": "Threshold Crossed",
        "MetricName": "M",
        "Namespace": "NS",
        "StateUpdatedTimestamp": now - timedelta(hours=age_hours),
    }


def test_aged_alarm_over_72h_becomes_named_needs_human_line(monkeypatch):
    # Synthetic describe-alarms: grading-stalled stuck 10 days (the real incident) +
    # a fresh 3h blip. Drive the REAL gather_signals → aged_alarm_escalations path.
    from datetime import datetime, timezone

    now = datetime(2026, 7, 16, 20, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(
        agent._cw,
        "describe_alarms",
        lambda **kw: {"MetricAlarms": [_metric_alarm("grading-stalled", 240, now), _metric_alarm("fresh-blip", 3, now)]},
    )
    monkeypatch.setattr(agent, "_coherence_findings", lambda: None)
    monkeypatch.setattr(agent.drift_report, "read_latest", lambda *a, **k: None)
    monkeypatch.setattr(agent.drift_report, "as_signal", lambda x, **kw: None)  # #3508: the agent now passes cfn_client=
    monkeypatch.setattr(agent._sqs, "get_queue_attributes", lambda **kw: (_ for _ in ()).throw(RuntimeError("no dlq")))
    monkeypatch.setattr(agent.subprocess, "run", lambda *a, **k: _Stub(returncode=1, stdout="[]"))

    signals = agent.gather_signals(None)
    esc = dict(agent.aged_alarm_escalations(signals, now=now))

    # > 72h escalates with a NAMED line carrying its age; < 72h does NOT.
    assert "grading-stalled" in esc
    assert "fresh-blip" not in esc
    issue = esc["grading-stalled"]["issue"]
    assert "grading-stalled" in issue  # named
    assert "10.0d" in issue and "240h" in issue  # carries age in days + hours


def test_acked_aged_alarm_is_not_re_escalated():
    # An already-acked alarm (a prior run's conclusion carried forward) is the
    # acknowledgement — it must NOT re-escalate until the ack expires.
    from datetime import datetime, timedelta, timezone

    now = datetime(2026, 7, 16, tzinfo=timezone.utc)
    signals = {
        "alarms": [{"name": "grading-stalled", "updated": (now - timedelta(hours=240)).isoformat(), "acked": {"bucket": "needs_human"}}]
    }
    assert agent.aged_alarm_escalations(signals, now=now) == []


def test_aged_alarm_unparseable_timestamp_never_false_fires():
    from datetime import datetime, timezone

    now = datetime(2026, 7, 16, tzinfo=timezone.utc)
    assert agent.aged_alarm_escalations({"alarms": [{"name": "x", "updated": ""}]}, now=now) == []
    assert agent.aged_alarm_escalations({"alarms": [{"name": "x", "updated": "not-a-date"}]}, now=now) == []


# ── #3423: reader-audience alarms escalate into this same needs_human email on
# FIRST red, not ALARM_AGE_ESCALATION_HOURS (72h) ──────────────────────────────
#
# ai-canary-overall went ALARM 2026-08-31 09:22 PT (16:22 UTC — the #3413
# `/api/board_ask` 504 P1) and sat lit ~31h with zero escalation into this same
# curated email, because it was under the 72h aging threshold. The replay below
# reconstructs the episode 38 minutes in.

_INCIDENT_AI_CANARY_OVERALL_FIRED_UTC = "2026-08-31T16:22:00+00:00"  # 2026-08-31 09:22 PT (PDT, UTC-7)


def test_replay_ai_canary_overall_does_not_escalate_under_the_old_72h_bar():
    """RED under the pre-#3423 logic: passing an explicit EMPTY audience map
    reproduces the flat 72h-only behavior byte-for-byte — the exact gap the
    incident measured."""
    from datetime import datetime, timedelta

    fired = datetime.fromisoformat(_INCIDENT_AI_CANARY_OVERALL_FIRED_UTC)
    now = fired + timedelta(minutes=38)
    signals = {"alarms": [{"name": "ai-canary-overall", "updated": fired.isoformat()}]}
    out = agent.aged_alarm_escalations(signals, now=now, audience={})
    assert out == [], "the pre-#3423 72h-only logic must NOT catch this 38-minute-old red — that silence IS the incident"


def test_replay_ai_canary_overall_escalates_at_first_red_under_the_new_policy():
    """GREEN under the #3423 policy: the same episode, tagged reader-audience,
    escalates into the curated needs_human email immediately."""
    from datetime import datetime, timedelta

    fired = datetime.fromisoformat(_INCIDENT_AI_CANARY_OVERALL_FIRED_UTC)
    now = fired + timedelta(minutes=38)
    signals = {"alarms": [{"name": "ai-canary-overall", "updated": fired.isoformat()}]}
    out = dict(agent.aged_alarm_escalations(signals, now=now, audience={"ai-canary-overall": "reader"}))
    assert "ai-canary-overall" in out
    assert "READER-AUDIENCE" in out["ai-canary-overall"]["issue"]
    assert (
        "38" in out["ai-canary-overall"]["issue"] or "1h" in out["ai-canary-overall"]["issue"] or "0h" in out["ai-canary-overall"]["issue"]
    )


def test_replay_against_the_real_shipped_registry_end_to_end():
    """Not a synthetic map — the default `audience=None` loads the real committed
    scripts/platform_model_alarms.py::READER_AUDIENCE_ALARMS registry off the
    committed model/platform_model.json. Proves the wiring, not just the
    mechanism."""
    from datetime import datetime, timedelta

    fired = datetime.fromisoformat(_INCIDENT_AI_CANARY_OVERALL_FIRED_UTC)
    now = fired + timedelta(minutes=38)
    signals = {"alarms": [{"name": "ai-canary-overall", "updated": fired.isoformat()}]}
    out = dict(agent.aged_alarm_escalations(signals, now=now))  # audience omitted -> real registry
    assert "ai-canary-overall" in out


def test_a_non_reader_alarm_still_needs_72h_even_with_a_reader_map_present():
    """Regression proof: a non-reader-audience alarm's threshold is untouched even
    when the SAME call carries a reader-audience map naming a different alarm."""
    from datetime import datetime, timedelta, timezone

    now = datetime(2026, 8, 2, tzinfo=timezone.utc)
    signals = {
        "alarms": [
            {"name": "ai-canary-overall", "updated": (now - timedelta(minutes=38)).isoformat()},
            {"name": "grading-stalled", "updated": (now - timedelta(hours=10)).isoformat()},
        ]
    }
    out = dict(agent.aged_alarm_escalations(signals, now=now, audience={"ai-canary-overall": "reader"}))
    assert set(out) == {"ai-canary-overall"}, "a non-reader alarm must not be swept up by a reader map for a different alarm"


def test_reader_audience_alarms_helper_reads_the_real_committed_model():
    audience = agent._reader_audience_alarms()
    assert audience.get("ai-canary-overall") == "reader"


def test_reader_audience_alarms_helper_degrades_on_missing_file(monkeypatch):
    monkeypatch.setattr(agent, "MODEL_PATH", "/does/not/exist/platform_model.json")
    assert agent._reader_audience_alarms() == {}


def test_reader_audience_alarms_helper_degrades_on_malformed_json(monkeypatch, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not valid json", encoding="utf-8")
    monkeypatch.setattr(agent, "MODEL_PATH", str(bad))
    assert agent._reader_audience_alarms() == {}


def test_ack_and_ratchet_escalations_carry_no_audience_parameter():
    """#3423 is explicitly scoped to aged_alarm_escalations — the ack-ratchet and
    stale-secret escalations are untouched."""
    import inspect

    assert "audience" not in inspect.signature(agent.ack_ratchet_escalations).parameters
    assert "audience" not in inspect.signature(agent.stale_secret_escalations).parameters


def test_main_surfaces_aged_alarm_into_needs_human(monkeypatch, tmp_path):
    # End-to-end non-vacuous proof: the agent transcript classifies grading-stalled
    # as STALE (never naming it in needs_human) yet the deterministic backstop lands
    # it in needs_human anyway. Without the #1204 wiring this assertion fails.
    import json as _json
    from datetime import datetime, timedelta, timezone

    old = (datetime.now(timezone.utc) - timedelta(hours=240)).isoformat()
    monkeypatch.setenv("REMEDIATION_REPORT_PATH", str(tmp_path / "r.json"))
    monkeypatch.setattr(agent, "gate", lambda: "shadow")
    monkeypatch.setattr(
        agent,
        "gather_signals",
        lambda ev: {
            "alarms": [{"name": "grading-stalled", "updated": old}],
            "ci_failures": [],
            "dlq": {},
            "coherence": None,
            "drift": None,
            "urgent": None,
        },
    )
    monkeypatch.setattr(agent, "load_ack_ledger", lambda: {})
    monkeypatch.setattr(agent, "build_prompt", lambda mode, signals: "prompt")
    transcript = (
        "Triaged grading-stalled → stale.\n"
        '```json\n{"auto_fixed": [], "prs": [], "needs_human": [], '
        '"stale": [{"summary": "grading-stalled looked cleared"}], "untriaged": []}\n```'
    )

    async def _fake(prompt):
        return transcript

    monkeypatch.setattr(agent, "run_agent", _fake)
    monkeypatch.setattr(agent, "update_ack_ledger", lambda *a, **k: {})
    monkeypatch.setattr(agent, "audit_log", lambda *a, **k: None)
    monkeypatch.setattr(agent, "email_report", lambda *a, **k: None)

    code = agent.main()
    report = _json.load(open(tmp_path / "r.json"))
    nh_text = _json.dumps(report["needs_human"])
    assert "grading-stalled" in nh_text
    assert "240h" in nh_text or "10.0d" in nh_text
    assert code == 0


def _run_main_with_transcript(monkeypatch, tmp_path, transcript):
    """Drive agent.main() end-to-end with a canned agent transcript, stubbing the
    boto3/SES/gh side-effects, and return main()'s exit code. Exercises the real
    skeleton → parse → exit-code path, so this test fails if the guard is removed."""
    monkeypatch.setenv("REMEDIATION_REPORT_PATH", str(tmp_path / "report.json"))
    monkeypatch.setattr(agent, "gate", lambda: "shadow")
    monkeypatch.setattr(
        agent,
        "gather_signals",
        lambda ev: {
            "alarms": [{"name": "grading-stalled"}],
            "ci_failures": [],
            "dlq": {},
            "coherence": None,
            "drift": None,
            "urgent": None,
        },
    )
    monkeypatch.setattr(agent, "load_ack_ledger", lambda: {})
    monkeypatch.setattr(agent, "build_prompt", lambda mode, signals: "prompt")

    async def _fake_run_agent(prompt):
        return transcript

    monkeypatch.setattr(agent, "run_agent", _fake_run_agent)
    monkeypatch.setattr(agent, "update_ack_ledger", lambda *a, **k: {})
    monkeypatch.setattr(agent, "audit_log", lambda *a, **k: None)
    monkeypatch.setattr(agent, "email_report", lambda *a, **k: None)
    return agent.main()


def test_main_reds_on_truncated_transcript(monkeypatch, tmp_path):
    # A mid-sentence transcript with no ```json fence → skeleton keeps the signal
    # untriaged, _raw is attached → main() must exit non-zero (a failed run).
    code = _run_main_with_transcript(monkeypatch, tmp_path, "Investigating grading-stalled. Now let me create a branch and push this fix:")
    assert code == 1


def test_main_green_on_completed_transcript(monkeypatch, tmp_path):
    # A well-formed REPORT with everything triaged → main() exits 0.
    transcript = (
        "Triaged grading-stalled → stale.\n"
        '```json\n{"auto_fixed": [], "prs": [], "needs_human": [], '
        '"stale": [{"summary": "grading-stalled cleared"}], "untriaged": []}\n```'
    )
    code = _run_main_with_transcript(monkeypatch, tmp_path, transcript)
    assert code == 0


# ── #1329: manual-rotation secret staleness → curated needs-human ──────────────
# Replaces freshness-checker's raw daily SNS (which re-fired unactioned for 12+
# days on the legacy Anthropic key secret, #1329 evidence) with a deterministic backstop —
# same shape as the #1204 alarm-aging escalation above. #6351 retired that secret from
# MANUAL_ROTATION_SECRETS (nothing reads it; it is revoked, not rotated), so these tests
# drive the same 132-day shape through a secret that is still on the list.


class _FakeSecretsManager:
    """Minimal describe_secret stub — DescribeSecret only, never GetSecretValue
    (this agent must never see key material)."""

    def __init__(self, last_changed):
        self._last_changed = last_changed  # {secret_name: datetime}

    def describe_secret(self, SecretId):
        if SecretId not in self._last_changed:
            raise RuntimeError(f"no such secret: {SecretId}")
        return {"LastChangedDate": self._last_changed[SecretId]}


def test_stale_secret_signals_flags_only_past_threshold():
    from datetime import datetime, timedelta, timezone

    now = datetime(2026, 7, 19, tzinfo=timezone.utc)
    sm = _FakeSecretsManager(
        {
            "life-platform/ingestion-keys": now - timedelta(days=132),  # #1329's real evidence: 132d
            "life-platform/todoist": now - timedelta(days=30),  # comfortably fresh
        }
    )
    out = agent.stale_secret_signals(now=now, sm_client=sm)
    ages = {s["name"]: s["age_days"] for s in out}
    assert ages == {"life-platform/ingestion-keys": 132}


def test_stale_secret_signals_describe_error_is_fail_soft():
    class _Boom:
        def describe_secret(self, SecretId):
            raise RuntimeError("AccessDenied")

    from datetime import datetime, timezone

    out = agent.stale_secret_signals(now=datetime(2026, 7, 19, tzinfo=timezone.utc), sm_client=_Boom())
    assert out == []  # a describe hiccup / missing IAM grant must not raise or false-fire


def test_stale_secret_escalation_carries_the_current_stale_item():
    # Non-vacuous proof this PR's acceptance criteria demands: the curated-email path
    # demonstrably carries the CURRENT stale item (132d, #1329's live evidence) —
    # driven through the real stale_secret_escalations(), not a mock of it.
    signals = {"secrets_stale": [{"name": "life-platform/ingestion-keys", "age_days": 132}]}
    esc = dict(agent.stale_secret_escalations(signals))
    assert "life-platform/ingestion-keys" in esc
    issue = esc["life-platform/ingestion-keys"]["issue"]
    assert "132d" in issue
    assert "12d past" in issue  # active age = 132 - MANUAL_ROTATION_STALE_DAYS(120)
    assert "#1329" in issue
    assert "docs/SECRETS_ROTATION.md" in esc["life-platform/ingestion-keys"]["action"]
    assert "rotate_ai_keys" not in esc["life-platform/ingestion-keys"]["action"]  # #6351: the script is retired


def test_stale_secret_escalation_recurrence_boundary_is_seven_days():
    # #1329's defined recurrence condition: active age (days past the rotation SLA)
    # > 7 days with no linked issue. Exactly at the boundary must NOT yet recur —
    # one day past must.
    at_boundary = {"secrets_stale": [{"name": "life-platform/todoist", "age_days": 127}]}  # active = 7
    past_boundary = {"secrets_stale": [{"name": "life-platform/todoist", "age_days": 128}]}  # active = 8
    assert agent.stale_secret_escalations(at_boundary) == []
    esc = dict(agent.stale_secret_escalations(past_boundary))
    assert "life-platform/todoist" in esc


def test_stale_secret_escalation_freshly_crossed_threshold_lets_llm_triage_first():
    # Just crossed 120d (121d → active age 1d) — under the recurrence window, so the
    # deterministic backstop stays quiet and the LLM triage sees it fresh, unescalated.
    signals = {"secrets_stale": [{"name": "life-platform/ingestion-keys", "age_days": 121}]}
    assert agent.stale_secret_escalations(signals) == []


def test_stale_secret_escalation_no_signals_is_empty():
    assert agent.stale_secret_escalations({}) == []
    assert agent.stale_secret_escalations({"secrets_stale": []}) == []


def test_main_surfaces_stale_secret_into_needs_human(monkeypatch, tmp_path):
    # End-to-end non-vacuous proof, mirroring test_main_surfaces_aged_alarm_into_needs_human:
    # the agent transcript never mentions the secret at all, yet the deterministic
    # backstop lands it in needs_human anyway. Without the #1329 wiring this fails.
    import json as _json

    monkeypatch.setenv("REMEDIATION_REPORT_PATH", str(tmp_path / "r.json"))
    monkeypatch.setattr(agent, "gate", lambda: "shadow")
    monkeypatch.setattr(
        agent,
        "gather_signals",
        lambda ev: {
            "alarms": [],
            "ci_failures": [],
            "dlq": {},
            "coherence": None,
            "drift": None,
            "urgent": None,
            "secrets_stale": [{"name": "life-platform/ingestion-keys", "age_days": 132}],
        },
    )
    monkeypatch.setattr(agent, "load_ack_ledger", lambda: {})
    monkeypatch.setattr(agent, "build_prompt", lambda mode, signals: "prompt")
    transcript = (
        "Nothing to triage this run.\n" '```json\n{"auto_fixed": [], "prs": [], "needs_human": [], "stale": [], "untriaged": []}\n```'
    )

    async def _fake(prompt):
        return transcript

    monkeypatch.setattr(agent, "run_agent", _fake)
    monkeypatch.setattr(agent, "update_ack_ledger", lambda *a, **k: {})
    monkeypatch.setattr(agent, "audit_log", lambda *a, **k: None)
    monkeypatch.setattr(agent, "email_report", lambda *a, **k: None)

    code = agent.main()
    report = _json.load(open(tmp_path / "r.json"))
    nh_text = _json.dumps(report["needs_human"])
    assert "life-platform/ingestion-keys" in nh_text
    assert "132d" in nh_text
    assert code == 0


def test_secrets_stale_signal_does_not_short_circuit_clean_run(monkeypatch, tmp_path):
    # A stale secret alone (no alarms/ci/dlq/coherence/drift/urgent) must still be
    # treated as an actionable signal, not swallowed by the "clean run" early-return
    # (which would email a bare {} and never mention the secret at all).
    import json as _json

    monkeypatch.setenv("REMEDIATION_REPORT_PATH", str(tmp_path / "r.json"))
    monkeypatch.setattr(agent, "gate", lambda: "shadow")
    monkeypatch.setattr(
        agent,
        "gather_signals",
        lambda ev: {
            "alarms": [],
            "ci_failures": [],
            "dlq": {},
            "coherence": None,
            "drift": None,
            "urgent": None,
            "secrets_stale": [{"name": "life-platform/ingestion-keys", "age_days": 132}],
        },
    )
    monkeypatch.setattr(agent, "load_ack_ledger", lambda: {})
    monkeypatch.setattr(agent, "build_prompt", lambda mode, signals: "prompt")

    async def _fake(prompt):
        return '```json\n{"auto_fixed": [], "prs": [], "needs_human": [], "stale": [], "untriaged": []}\n```'

    monkeypatch.setattr(agent, "run_agent", _fake)
    monkeypatch.setattr(agent, "update_ack_ledger", lambda *a, **k: {})
    monkeypatch.setattr(agent, "audit_log", lambda *a, **k: None)
    emailed = {}
    monkeypatch.setattr(agent, "email_report", lambda report, mode: emailed.update(report=report, mode=mode))

    code = agent.main()
    assert emailed.get("report") != {}  # NOT the clean-run bare-{} email
    assert "life-platform/ingestion-keys" in _json.dumps(emailed.get("report", {}).get("needs_human", []))
    assert code == 0


# ── #1960: the ack-age ratchet ──────────────────────────────────────────────
# The ack loop renewed forever. The 2026-07-28 review found
# `ingest-auth-unhealthy-24h` acked "duplicate, covered by source-specific alarms" —
# false for garmin/notion/todoist, which had no source-specific alarm at all — and
# the wrong ack was still being renewed on 2026-08-01 with 10 alarms simultaneously
# red. An ack must now carry its history and run out.


def _entry(now, *, renewals, first_days_ago, conclusion="duplicate, covered by source-specific alarms"):
    from datetime import timedelta

    return {
        "schema": agent.ACK_SCHEMA,
        "acked_at": now.isoformat(),
        "first_acked_at": (now - timedelta(days=first_days_ago)).isoformat(),
        "renewals": renewals,
        "expires": (now + timedelta(days=5)).isoformat(),
        "bucket": "stale",
        "conclusion": conclusion,
    }


def test_update_ack_ledger_counts_renewals_and_preserves_first_ack(monkeypatch):
    from datetime import datetime, timedelta, timezone

    monkeypatch.setattr(agent._s3, "put_object", lambda **kw: None)
    first = datetime(2026, 7, 1, tzinfo=timezone.utc)
    signals = {"alarms": [{"name": "ingest-auth-unhealthy-24h"}]}
    report = {"stale": [{"summary": "ingest-auth-unhealthy-24h — duplicate, covered by source-specific alarms"}]}

    ledger = agent.update_ack_ledger({}, report, signals, now=first)
    assert ledger["ingest-auth-unhealthy-24h"]["renewals"] == 0
    assert ledger["ingest-auth-unhealthy-24h"]["first_acked_at"] == first.isoformat()

    for i in (1, 2, 3):
        ledger = agent.update_ack_ledger(ledger, report, signals, now=first + timedelta(days=2 * i))
        assert ledger["ingest-auth-unhealthy-24h"]["renewals"] == i
        # The first-ack stamp is what makes the age honest — a renewal must not reset it.
        assert ledger["ingest-auth-unhealthy-24h"]["first_acked_at"] == first.isoformat()


def test_exhausted_ack_is_not_annotated_as_acked():
    from datetime import datetime, timezone

    now = datetime(2026, 8, 2, tzinfo=timezone.utc)
    ledger = {
        "fresh": _entry(now, renewals=1, first_days_ago=2),
        "worn-out": _entry(now, renewals=agent.ACK_MAX_RENEWALS, first_days_ago=21),
    }
    signals = {"alarms": [{"name": "fresh"}, {"name": "worn-out"}]}
    agent.annotate_acked(signals, ledger, now=now)
    by_name = {a["name"]: a for a in signals["alarms"]}
    assert by_name["fresh"]["acked"]["renewals"] == 1
    assert "acked" not in by_name["worn-out"], "an ack renewed past the ratchet is no longer an acknowledgement"


def test_ack_ratchet_escalates_the_wrong_duplicate_ack_with_its_age():
    """The exact live case: a wrong 'duplicate' ack renewed past the ratchet must
    reach needs_human naming the alarm, the renewal count, its age, and the stored
    conclusion the operator is being asked to re-verify."""
    from datetime import datetime, timezone

    now = datetime(2026, 8, 2, tzinfo=timezone.utc)
    ledger = {"ingest-auth-unhealthy-24h": _entry(now, renewals=4, first_days_ago=9)}
    signals = {"alarms": [{"name": "ingest-auth-unhealthy-24h"}]}
    out = agent.ack_ratchet_escalations(signals, ledger, now=now)
    assert len(out) == 1
    name, item = out[0]
    assert name == "ingest-auth-unhealthy-24h"
    assert "4x" in item["issue"]
    assert "9.0d" in item["issue"], "the escalation must carry the AGE, not just the count"
    assert "duplicate, covered by source-specific alarms" in item["issue"]
    assert "do not re-ack it" in item["action"]


def test_ack_ratchet_stays_quiet_under_the_threshold():
    from datetime import datetime, timezone

    now = datetime(2026, 8, 2, tzinfo=timezone.utc)
    ledger = {"a": _entry(now, renewals=agent.ACK_MAX_RENEWALS - 1, first_days_ago=6)}
    assert agent.ack_ratchet_escalations({"alarms": [{"name": "a"}]}, ledger, now=now) == []


def test_ack_ratchet_ignores_alarms_that_have_cleared():
    """The ratchet is about STILL-firing alarms. A stale ledger row for an alarm
    that is no longer in the signal set must not manufacture a page."""
    from datetime import datetime, timezone

    now = datetime(2026, 8, 2, tzinfo=timezone.utc)
    ledger = {"cleared-long-ago": _entry(now, renewals=9, first_days_ago=40)}
    assert agent.ack_ratchet_escalations({"alarms": []}, ledger, now=now) == []


def test_load_ack_ledger_drops_pre_ratchet_entries(monkeypatch):
    """Schema bump = the correction mechanism for the wrong ack. A v1 entry has no
    renewal history, so grandfathering it in at renewals=0 would hand the mislabeled
    'duplicate' ack three more free renewals. It is dropped and re-triaged."""
    import json as _json

    payload = {
        "ingest-auth-unhealthy-24h": {"acked_at": "2026-08-01T00:00:00+00:00", "expires": "2026-08-08T00:00:00+00:00", "bucket": "stale"},
        "keeper": {
            "schema": agent.ACK_SCHEMA,
            "acked_at": "2026-08-01T00:00:00+00:00",
            "expires": "2026-08-08T00:00:00+00:00",
            "renewals": 1,
        },
    }
    monkeypatch.setattr(agent._s3, "get_object", lambda **kw: {"Body": _Body(_json.dumps(payload).encode())})
    ledger = agent.load_ack_ledger()
    assert "ingest-auth-unhealthy-24h" not in ledger, "pre-ratchet acks must not survive the schema bump"
    assert "keeper" in ledger


def test_ratchet_escalation_reaches_the_report_through_main(monkeypatch, tmp_path):
    """End-to-end through main(): even if the LLM triage says nothing, a
    ratchet-exhausted ack lands in needs_human (deterministic backstop shape)."""
    import json as _json
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    entry = _entry(now, renewals=agent.ACK_MAX_RENEWALS + 1, first_days_ago=11)
    report_path = tmp_path / "r.json"
    monkeypatch.setenv("REMEDIATION_REPORT_PATH", str(report_path))
    monkeypatch.setattr(agent, "gate", lambda: "shadow")
    monkeypatch.setattr(
        agent,
        "gather_signals",
        lambda ev: {
            "alarms": [{"name": "ingest-auth-unhealthy-24h", "updated": now.isoformat()}],
            "ci_failures": [],
            "dlq": {},
            "coherence": None,
            "drift": None,
            "urgent": None,
        },
    )
    monkeypatch.setattr(agent, "load_ack_ledger", lambda: {"ingest-auth-unhealthy-24h": entry})
    monkeypatch.setattr(agent, "build_prompt", lambda mode, signals: "prompt")
    transcript = (
        "Carried the known auth alarm forward.\n"
        '```json\n{"auto_fixed": [], "prs": [], "needs_human": [], '
        '"stale": [{"summary": "known auth condition"}], "untriaged": []}\n```'
    )

    async def _fake(prompt):
        return transcript

    monkeypatch.setattr(agent, "run_agent", _fake)
    monkeypatch.setattr(agent, "update_ack_ledger", lambda *a, **k: {})
    monkeypatch.setattr(agent, "audit_log", lambda *a, **k: None)
    monkeypatch.setattr(agent, "email_report", lambda *a, **k: None)

    agent.main()

    on_disk = _json.loads(report_path.read_text())
    issues = " ".join(i.get("issue", "") for i in on_disk.get("needs_human", []))
    assert "ingest-auth-unhealthy-24h" in issues
    assert "renewed" in issues
