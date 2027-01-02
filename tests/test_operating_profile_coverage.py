"""#6748 — no model-calling job is outside the operating profile's catalogue.

`lambdas/ai/operating_profile_catalogue.py` names the governing key of every model-calling job.
This file holds that census against the tree, in both directions, so "all scheduled AI off"
cannot have an exception nobody wrote down:

  1. ROUTES    — every `model_routing.ROUTES` name has a `ROUTE_KEY` row, and no row is stale.
  2. FEATURES  — every `budget_guard._FEATURE_CUTOFF` feature is mapped to its one key or listed
                 as shared with a reason; `coach_narrative` is never mapped to a single key.
  3. FUNCTIONS — every deployed function with a call path to a model call has a job row; every
                 job row names a function that exists and still has such a path.
  4. SCHEDULES — every schedule-table row of such a function is a job's row, or is listed (with
                 a reason) as a row whose run makes no model call.
     A function that serves more than one schedule row, or a schedule and another door, is judged
     per BRANCH (`BRANCHES`): the row is a job if and only if the code it runs can call a model.
  5. WORKFLOWS — every scheduled workflow that can reach the model plumbing is a job's workflow,
                 or is listed (with a reason) as making no scheduled model call.
  6. NO UNGOVERNED SCHEDULED JOB — a job row may carry no key only when a pull request or a
                 person triggers it.

RATCHET: `FUNCTIONS_EXCUSED` is empty and stays empty. A function that can call a model gets a
row; there is no list to add it to instead.

LIMIT: the unit is a schedule row, not a model-calling stage. A single run with two stages under two
keys (the daily brief; the nightly smoke check, which judges prose AND repairs the recall index) is
found as one caller, and a second stage with no row of its own is not seen here. Each stage also
passes a budget feature, and rule 2 is what makes a NEW feature name its key. A model call placed
inline in a shared `lambda_handler` IS found, except in a handler that already holds one for another
door (`INLINE_HANDLERS`).

Discovery is `tests/operating_profile_reach.py` (what it sees and does not see is stated there).
The pure check functions below take their inputs as arguments; the planted cases at the bottom
prove each can fail.
"""

# premerge-gate: derives the model-calling functions, schedule rows and scheduled workflows from the tree (call graph over lambdas/ and mcp/, workflow YAML)

from __future__ import annotations

import ast
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lambdas"))
sys.path.insert(0, os.path.join(REPO, "tests"))

import operating_profile_reach as reach  # noqa: E402
from ai import (  # noqa: E402
    model_routing,
    operating_profile_catalogue as cat,
)

#: Functions that can call a model and have no job row. Empty, and it never grows.
FUNCTIONS_EXCUSED: tuple = ()

_MIN_REASON = 30

#: schedule row → the function that row runs (in the handler's own file, or `package.module.name`).
#: Required for every function `needs_branches` names; `hevy-backfill` is its one model-calling stage.
BRANCHES: dict[str, str] = {
    "wednesday-chronicle": "_handler_core",
    "wednesday-chronicle#StoryQuestionsMonday": "_send_story_questions",
    "wednesday-chronicle#OwnerWordsQuestionTuesday": "_send_tuesday_question",
    "chronicle-approve": "_sweep_stale_drafts",
    "coach-history-summarizer": "_compress_coach",
    "coach-history-summarizer#PublicBrief": "coach.public_brief.handle_event",
    "coach-history-summarizer#StructuredRound": "coach.structured_round_door.handle_event",
    "telegram-coach-worker#TelegramEventOutbound": "_speak_unsolicited",
    "telegram-coach-worker#TelegramMorningCheckin": "_morning_checkin",
    "telegram-coach-worker#TelegramEveningCheckin": "coach.evening_checkin.run_prompt",
    "hevy-backfill": "_derive_training_notes",
    "hevy-backfill#HevyReconciliation": "reconcile",
    "hevy-backfill#HevyTemplateIndexRebuild": "rebuild_template_index",
    "life-platform-qa-smoke": "check_steps",
    "life-platform-qa-smoke#MonitoringAuditMidday": "operational.monitoring_audit.run",  # #6747: report-only, no model call
    "life-platform-qa-smoke#MonitoringAuditNight": "operational.monitoring_audit.run",
    "life-platform-mcp-warmer": "mcp.warmer.nightly_cache_warmer",
    "life-platform-mcp-warmer#NightlyPredraft": "mcp.nightly_predraft.lambda_entry",
    "life-platform-mcp-warmer#PanelWeeklyGrade": "mcp.panel_weekly_grade.lambda_entry",
}


def _budget_features() -> set:
    """`budget_guard._FEATURE_CUTOFF`'s keys, by AST (the module builds nothing at import, but the
    literal is the registry — the same lift the model-routing guard uses)."""
    tree = ast.parse(open(os.path.join(REPO, "lambdas", "ai", "budget_guard.py"), encoding="utf-8").read())
    for node in tree.body:
        target = node.targets[0] if isinstance(node, ast.Assign) else getattr(node, "target", None)
        if isinstance(target, ast.Name) and target.id == "_FEATURE_CUTOFF":
            return {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
    raise AssertionError("_FEATURE_CUTOFF was not found in budget_guard.py")


# ── the pure checks ─────────────────────────────────────────────────────────────────────
def catalogue_faults(jobs, keys) -> list[str]:
    """Rows that are malformed in themselves."""
    faults = []
    names = [job.name for job in jobs]
    faults += [f"duplicate job name {n!r}" for n in sorted({n for n in names if names.count(n) > 1})]
    for job in jobs:
        if job.trigger not in cat.TRIGGERS:
            faults.append(f"{job.name}: unknown trigger {job.trigger!r}")
        if job.key is None:
            if job.trigger not in cat.UNGOVERNED_TRIGGERS:
                faults.append(f"{job.name}: a {job.trigger} job has no governing key")
        elif job.key not in keys:
            faults.append(f"{job.name}: key {job.key!r} is not in KEYS")
        if job.function and job.workflow:
            faults.append(f"{job.name}: names both a function and a workflow")
        if not (job.function or job.workflow) and job.trigger != cat.MANUAL:
            faults.append(f"{job.name}: names neither a function nor a workflow")
        if job.schedule and not (job.function and job.trigger == cat.SCHEDULED):
            faults.append(f"{job.name}: a schedule row belongs to a scheduled function job only")
        if job.function and job.trigger == cat.SCHEDULED and not job.schedule:
            faults.append(f"{job.name}: a scheduled function job must name its schedule row")
        if job.scope not in (cat.RUN, cat.STAGE):
            faults.append(f"{job.name}: unknown scope {job.scope!r}")
    jobless = sorted(set(keys) - {job.key for job in jobs})
    faults += [f"key {k!r} governs no job" for k in jobless]
    return faults


def function_gaps(jobs, calling: dict, deployed: dict, excused=()) -> list[str]:
    """Model-calling functions with no row, and rows whose function is gone or no longer calls."""
    listed = {job.function for job in jobs if job.function}
    gaps = [
        f"{fn}: can call a model ({' > '.join(calling[fn])}) and has no AI_JOBS row" for fn in sorted(set(calling) - listed - set(excused))
    ]
    gaps += [f"{fn}: an AI_JOBS row names a function that is not deployed" for fn in sorted(listed - set(deployed))]
    gaps += [
        f"{fn}: has an AI_JOBS row but no call path to a model call — remove the row"
        for fn in sorted((listed & set(deployed)) - set(calling))
    ]
    return gaps


def schedule_gaps(jobs, rows: dict, calling: dict, without_call: dict) -> list[str]:
    """Schedule rows of model-calling functions that no job owns, and stale references."""
    owned = {job.schedule: job for job in jobs if job.schedule}
    gaps = []
    for key, fn in sorted(rows.items()):
        if fn in calling and key not in owned and key not in without_call:
            gaps.append(f"schedule row {key!r} ({fn} can call a model) has no AI_JOBS row and no listed reason")
    for key, job in sorted(owned.items()):
        if key not in rows:
            gaps.append(f"{job.name}: schedule row {key!r} is not in config/schedules.json")
        elif rows[key] != job.function:
            gaps.append(f"{job.name}: schedule row {key!r} runs {rows[key]!r}, not {job.function!r}")
    for key, reason in sorted(without_call.items()):
        if key not in rows:
            gaps.append(f"SCHEDULE_ROWS_WITHOUT_MODEL_CALL names {key!r}, which is not a schedule row")
        elif rows[key] not in calling:
            gaps.append(f"SCHEDULE_ROWS_WITHOUT_MODEL_CALL lists {key!r}, but its function cannot call a model — remove it")
        if key in owned:
            gaps.append(f"{key!r} is both a job's schedule row and listed as making no model call")
        if len(reason) < _MIN_REASON:
            gaps.append(f"SCHEDULE_ROWS_WITHOUT_MODEL_CALL[{key!r}] needs a reason")
    return gaps


#: handler file → the functions through which something OTHER than a schedule reaches a model.
#: With `BRANCHES` these are every way from the handler to a model, so a call placed in the handler
#: itself, or behind a new function, is a path that passes through none of them.
OTHER_DOORS: dict[str, tuple] = {
    "lambdas/emails/chronicle_approve_lambda.py": ("_handle",),  # the owner's click
    "lambdas/coach/coach_history_summarizer.py": ("_run_stance",),  # the weekly run's second call, and the event refresh
    # the nightly judge again, as the handler re-binds it for a deploy's smoke check (`skip_ai`: no model call)
    "lambdas/operational/qa_smoke_lambda.py": ("operational.qa_check_reader_truth.check_reader_truth",),
    "mcp_server.py": ("mcp.handler.handle_tools_call", "mcp.handler.handle_tools_list"),  # both read the tool registry
    "lambdas/ingestion/hevy_backfill_lambda.py": ("reextract_training_notes",),  # a repair run by hand
}

#: The handlers that themselves hold a model call, so the check above cannot be made for them.
INLINE_HANDLERS = {
    "lambdas/coach/telegram_worker_lambda.py": "the reply to an inbound message is written in lambda_handler itself",
}


def needs_branches(jobs, rows: dict, calling: dict) -> set:
    """Schedule rows that one path for the whole function cannot judge: the function has several
    rows, or a job that something other than a schedule triggers."""
    several = {fn for fn in rows.values() if sum(f == fn for f in rows.values()) > 1}
    other_door = {job.function for job in jobs if job.function and job.trigger != cat.SCHEDULED}
    return {key for key, fn in rows.items() if fn in calling and fn in several | other_door}


def branch_gaps(jobs, needed: set, paths: dict) -> list[str]:
    """Rows whose own code and whose catalogue entry disagree. `paths`: row → its branch's call path to a model."""
    owned = {job.schedule for job in jobs if job.schedule}
    gaps = [f"schedule row {key!r} needs a BRANCHES entry: its function does more than one thing" for key in sorted(needed - set(paths))]
    gaps += [f"BRANCHES names {key!r}, which does not need one — remove it" for key in sorted(set(paths) - needed)]
    for key in sorted(needed & set(paths)):
        if key in owned and not paths[key]:
            gaps.append(f"schedule row {key!r} has an AI_JOBS row, but the code it runs calls no model: a stop would silence it")
        if key not in owned and paths[key]:
            gaps.append(f"schedule row {key!r} runs code that can call a model ({' > '.join(paths[key])}) and has no AI_JOBS row")
    return gaps


def workflow_gaps(jobs, scheduled: dict, existing: set, without_call: dict) -> list[str]:
    """Scheduled workflows that can reach the plumbing with no row, and stale references."""
    owned = {job.workflow for job in jobs if job.workflow and job.trigger == cat.SCHEDULED}
    gaps = [
        f"{wf}: a scheduled workflow that can reach a model ({', '.join(scheduled[wf])}) with no AI_JOBS row and no listed reason"
        for wf in sorted(set(scheduled) - owned - set(without_call))
    ]
    for job in jobs:
        if job.workflow and job.workflow not in existing:
            gaps.append(f"{job.name}: workflow {job.workflow!r} does not exist")
    gaps += [
        f"{wf}: listed as a scheduled model-calling workflow, but no schedule or no path to a model was found"
        for wf in sorted(owned - set(scheduled))
    ]
    for wf, reason in sorted(without_call.items()):
        if wf not in scheduled:
            gaps.append(
                f"WORKFLOWS_WITHOUT_SCHEDULED_MODEL_CALL lists {wf!r}, which is no longer a scheduled workflow reaching the plumbing — remove it"
            )
        if wf in owned:
            gaps.append(f"{wf!r} is both a scheduled job's workflow and listed as making no scheduled model call")
        if len(reason) < _MIN_REASON:
            gaps.append(f"WORKFLOWS_WITHOUT_SCHEDULED_MODEL_CALL[{wf!r}] needs a reason")
    return gaps


def _existing_workflows() -> set:
    return set(os.listdir(os.path.join(REPO, ".github", "workflows")))


# ── the tree ────────────────────────────────────────────────────────────────────────────
def test_every_model_route_has_a_key():
    assert set(cat.ROUTE_KEY) == set(model_routing.ROUTES), (
        f"routes with no ROUTE_KEY row: {sorted(set(model_routing.ROUTES) - set(cat.ROUTE_KEY))}; "
        f"stale rows: {sorted(set(cat.ROUTE_KEY) - set(model_routing.ROUTES))}"
    )
    assert {k for k in cat.ROUTE_KEY.values() if k is not None} <= set(cat.KEYS)
    assert sum(len(routes.split()) for routes in cat._ROUTE_GROUPS.values()) == len(cat.ROUTE_KEY), "a route is listed under two keys"
    unkeyed = sorted(r for r, k in cat.ROUTE_KEY.items() if k is None)
    assert unkeyed == ["charter.judge_gate", "shared.narrative", "shared.workhorse"], unkeyed


def test_every_budget_feature_is_mapped_or_shared_with_a_reason():
    features = _budget_features()
    assert len(features) > 25, "the budget features were not found — vacuous"
    mapped, shared = set(cat.FEATURE_KEY), set(cat.FEATURE_SHARED)
    assert not mapped & shared, sorted(mapped & shared)
    assert (
        mapped | shared == features
    ), f"budget features with no row: {sorted(features - mapped - shared)}; stale rows: {sorted((mapped | shared) - features)}"
    assert set(cat.FEATURE_KEY.values()) <= set(cat.KEYS)
    assert sum(len(f.split()) for f in cat._FEATURE_GROUPS.values()) == len(cat.FEATURE_KEY), "a feature is listed under two keys"
    assert "coach_narrative" in shared, "coach_narrative gates six keys: mapping it to one would pause the other five with it"
    assert all(len(reason) >= _MIN_REASON for reason in cat.FEATURE_SHARED.values())


def test_the_catalogue_is_well_formed():
    assert catalogue_faults(cat.AI_JOBS, cat.KEYS) == []
    assert not [j.name for j in cat.AI_JOBS if j.trigger == cat.SCHEDULED and j.key is None], "a scheduled job has no governing key"


def test_every_model_calling_function_and_schedule_row_is_catalogued():
    calling, deployed, rows = reach.model_calling_functions(), reach.deployed_functions(), reach.schedule_rows()
    # the discovery is neither blind nor indiscriminate
    assert {"daily-brief", "wednesday-chronicle", "coach-nudge", "life-platform-canary", "life-platform-mcp-warmer"} <= set(
        calling
    ), sorted(calling)
    assert not {"whoop-data-ingestion", "character-sheet-compute", "daily-metrics-compute", "reading-recall-sweep"} & set(calling)
    assert len(calling) >= 35 and len(deployed) >= 100 and len(rows) >= 95, (len(calling), len(deployed), len(rows))
    assert set(rows.values()) <= set(
        deployed
    ), f"scheduled functions with no resolvable handler: {sorted(set(rows.values()) - set(deployed))}"

    assert FUNCTIONS_EXCUSED == (), "the excused list is empty and stays empty: give the function a job row"
    gaps = function_gaps(cat.AI_JOBS, calling, deployed, FUNCTIONS_EXCUSED)
    gaps += schedule_gaps(cat.AI_JOBS, rows, calling, cat.SCHEDULE_ROWS_WITHOUT_MODEL_CALL)
    assert not gaps, "the operating-profile catalogue and the tree disagree:\n  " + "\n  ".join(gaps)


def test_each_schedule_row_of_a_shared_function_is_judged_by_the_code_it_runs():
    calling, deployed, rows = reach.model_calling_functions(), reach.deployed_functions(), reach.schedule_rows()
    needed = needs_branches(cat.AI_JOBS, rows, calling)
    assert {"hevy-backfill#HevyReconciliation", "chronicle-approve", "life-platform-mcp-warmer"} <= needed, sorted(needed)
    paths = {key: reach.branch_reach(deployed[rows[key]], branch) for key, branch in BRANCHES.items()}
    gaps = branch_gaps(cat.AI_JOBS, needed, paths)
    assert not gaps, "the catalogue and the scheduled code disagree:\n  " + "\n  ".join(gaps)


def test_no_shared_handler_reaches_a_model_outside_its_named_branches():
    deployed, rows = reach.deployed_functions(), reach.schedule_rows()
    named: dict[str, set] = {}
    for key, branch in BRANCHES.items():
        named.setdefault(deployed[rows[key]], set()).add(branch)
    assert set(OTHER_DOORS) | set(INLINE_HANDLERS) <= set(named), "a row for a handler that is not shared"
    loose = {}
    for path, branches in named.items():
        found = reach.handler_reach_outside(path, frozenset(branches | set(OTHER_DOORS.get(path, ()))))
        if path in INLINE_HANDLERS:
            assert len(found) == 2, f"{path} no longer calls a model in its handler — remove it from INLINE_HANDLERS: {found}"
        elif found:
            loose[path] = " > ".join(found)
        # each door is needed: without it the path it stands for is found
        for door in OTHER_DOORS.get(path, ()):
            rest = branches | set(OTHER_DOORS[path]) - {door}
            assert reach.handler_reach_outside(path, frozenset(rest)), f"{path}: {door} reaches no model — remove it"
    assert not loose, f"a handler reaches a model by a way neither BRANCHES nor OTHER_DOORS names: {loose}"


def test_planted_a_model_call_inline_in_a_handler_branch_is_found(tmp_path, monkeypatch):
    source = (
        "from ai import bedrock_client\n\n\ndef _quiet():\n    return 1\n\n\n"
        "def lambda_handler(event, context):\n    if event.get('sweep'):\n        {}\n    return _quiet()\n"
    )
    for name, line, hit in (("inline_h", "return bedrock_client.invoke({})", True), ("quiet_h", "return 2", False)):
        (tmp_path / f"{name}.py").write_text(source.replace("{}", line, 1))
        found = reach.handler_reach_outside(str(tmp_path / f"{name}.py"), frozenset({"_quiet"}))
        assert bool(found) is hit, (name, found)


def test_the_recall_repair_in_the_smoke_check_has_its_own_row():
    """The one known second stage (LIMIT above): the nightly check embeds what the index missed."""
    assert reach.branch_reach(reach.deployed_functions()["life-platform-qa-smoke"], "operational.recall_freshness_qa.self_heal")
    assert [(j.key, j.trigger) for j in cat.AI_JOBS if j.name == "chronicle.recall-heal"] == [("chronicle", cat.SCHEDULED)]


def test_every_scheduled_model_calling_workflow_is_catalogued():
    scheduled = reach.scheduled_workflows()
    assert {"visual-qa.yml", "fresh-eyes.yml", "golden-brief-eval.yml", "remediation-agent.yml"} <= set(scheduled), sorted(scheduled)
    assert "pr-checks.yml" not in scheduled, "a workflow with no schedule was read as scheduled"
    gaps = workflow_gaps(cat.AI_JOBS, scheduled, _existing_workflows(), cat.WORKFLOWS_WITHOUT_SCHEDULED_MODEL_CALL)
    assert not gaps, "the operating-profile catalogue and the workflows disagree:\n  " + "\n  ".join(gaps)


# ── planted cases: each check can fail ──────────────────────────────────────────────────
def _job(**kw):
    base = {"name": "planted", "trigger": cat.SCHEDULED, "key": "chronicle", "function": "planted-fn", "schedule": "planted-fn"}
    return cat.Job(**{**base, **kw})


def test_planted_a_scheduled_job_with_no_key_is_a_fault():
    faults = catalogue_faults((_job(key=None),), {"chronicle": None})
    assert any("has no governing key" in f for f in faults), faults
    # a pull-request gate may go without one
    assert not [
        f
        for f in catalogue_faults((_job(key=None, trigger=cat.PULL_REQUEST, function="", schedule="", workflow="x.yml"),), {})
        if "governing key" in f
    ]
    assert any("not in KEYS" in f for f in catalogue_faults((_job(key="chronicles"),), {"chronicle": None}))
    assert any("governs no job" in f for f in catalogue_faults((_job(),), {"chronicle": None, "orphan": None}))
    assert any("must name its schedule row" in f for f in catalogue_faults((_job(schedule=""),), {"chronicle": None}))


def test_planted_an_uncatalogued_model_calling_function_is_a_gap():
    calling = {"planted-fn": ("h.run", "ai.bedrock_client.invoke"), "new-fn": ("n.run", "ai.bedrock_client.invoke")}
    deployed = {"planted-fn": "lambdas/h.py", "new-fn": "lambdas/n.py", "quiet-fn": "lambdas/q.py"}
    gaps = function_gaps((_job(),), calling, deployed)
    assert gaps == ["new-fn: can call a model (n.run > ai.bedrock_client.invoke) and has no AI_JOBS row"], gaps
    assert function_gaps((_job(), _job(name="n", function="new-fn", schedule="new-fn")), calling, deployed) == []
    assert any("not deployed" in g for g in function_gaps((_job(function="gone-fn"),), calling, deployed))
    assert any("remove the row" in g for g in function_gaps((_job(function="quiet-fn"),), calling, deployed))


def test_planted_an_unowned_schedule_row_is_a_gap():
    calling = {"planted-fn": ("h.run", "ai.bedrock_client.invoke")}
    rows = {"planted-fn": "planted-fn", "planted-fn#Second": "planted-fn", "quiet-fn": "quiet-fn"}
    gaps = schedule_gaps((_job(),), rows, calling, {})
    assert gaps == ["schedule row 'planted-fn#Second' (planted-fn can call a model) has no AI_JOBS row and no listed reason"], gaps
    reason = "this second rule only rebuilds an index and sends nothing"
    assert schedule_gaps((_job(),), rows, calling, {"planted-fn#Second": reason}) == []
    assert any("needs a reason" in g for g in schedule_gaps((_job(),), rows, calling, {"planted-fn#Second": "no"}))
    assert any("remove it" in g for g in schedule_gaps((_job(),), rows, calling, {"planted-fn#Second": reason, "quiet-fn": reason}))
    assert any("is not in config/schedules.json" in g for g in schedule_gaps((_job(schedule="planted-fn#Gone"),), rows, calling, {}))
    assert any("runs 'quiet-fn'" in g for g in schedule_gaps((_job(schedule="quiet-fn"),), rows, calling, {}))


def test_planted_a_row_and_its_branch_that_disagree_are_a_gap():
    rows = {"planted-fn": "planted-fn", "planted-fn#Second": "planted-fn", "quiet-fn": "quiet-fn"}
    calling = {"planted-fn": ("h.run", "ai.bedrock_client.invoke")}
    needed = needs_branches((_job(),), rows, calling)
    assert needed == {"planted-fn", "planted-fn#Second"}
    path = ("h.run", "ai.bedrock_client.invoke")
    assert branch_gaps((_job(),), needed, {"planted-fn": path, "planted-fn#Second": ()}) == []
    assert any("would silence it" in g for g in branch_gaps((_job(),), needed, {"planted-fn": (), "planted-fn#Second": ()}))
    assert any("has no AI_JOBS row" in g for g in branch_gaps((_job(),), needed, {"planted-fn": path, "planted-fn#Second": path}))
    assert any("needs a BRANCHES entry" in g for g in branch_gaps((_job(),), needed, {"planted-fn": path}))
    # one schedule row, but another door into the same function
    clicked = _job(trigger=cat.ON_DEMAND, schedule="")
    assert needs_branches((clicked,), {"planted-fn": "planted-fn"}, calling) == {"planted-fn"}


def test_planted_an_unlisted_scheduled_workflow_is_a_gap():
    scheduled = {"nightly-judge.yml": ("qa/judge.py",)}
    gaps = workflow_gaps((), scheduled, {"nightly-judge.yml"}, {})
    assert len(gaps) == 1 and "nightly-judge.yml" in gaps[0] and "no AI_JOBS row" in gaps[0], gaps
    row = _job(function="", schedule="", workflow="nightly-judge.yml")
    assert workflow_gaps((row,), scheduled, {"nightly-judge.yml"}, {}) == []
    assert any("does not exist" in g for g in workflow_gaps((row,), scheduled, set(), {}))
    assert any("no schedule or no path" in g for g in workflow_gaps((row,), {}, {"nightly-judge.yml"}, {}))
    assert any("remove it" in g for g in workflow_gaps((), {}, set(), {"old.yml": "it used to import the plumbing and no longer does"}))


def test_planted_the_walker_follows_a_re_exported_name(tmp_path, monkeypatch):
    """`handler → hub.call (re-exported) → transport.call → ai.bedrock_client.invoke` is found, and
    a sibling that only imports the hub is not."""
    pkg = tmp_path / "lambdas"
    (pkg / "ai").mkdir(parents=True)
    (pkg / "ai" / "__init__.py").write_text("")
    (pkg / "ai" / "bedrock_client.py").write_text("def invoke(body):\n    return {}\n")
    (pkg / "transport.py").write_text("from ai import bedrock_client\n\ndef call(x):\n    return bedrock_client.invoke(x)\n")
    (pkg / "hub.py").write_text("from transport import call  # re-export\n\ndef helper():\n    return 1\n")
    (pkg / "caller.py").write_text("def lambda_handler(e, c):\n    from hub import call\n    return call(e)\n")
    (pkg / "bystander.py").write_text("import hub\n\ndef lambda_handler(e, c):\n    return hub.helper()\n")
    monkeypatch.setattr(reach, "REPO", str(tmp_path))
    monkeypatch.setattr(reach.ge, "DEFAULT_ROOTS", (str(pkg), str(tmp_path)))
    reach.reach.cache_clear()
    try:
        found = reach.reach("lambdas/caller.py")[0]
        assert found[0].endswith("caller.lambda_handler") and found[1:] == ("hub.call", "transport.call", "ai.bedrock_client.invoke"), found
        assert reach.reach("lambdas/bystander.py")[0] == ()
    finally:
        reach.reach.cache_clear()
