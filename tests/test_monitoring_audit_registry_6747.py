"""tests/test_monitoring_audit_registry_6747.py — the monitoring audit registry's guards (#6747).

DEFECT CLASS OWNED: *the registry and what it describes drift apart*. Each pair that must agree
is held here, from the real artifacts, in both directions where a direction exists:

  registry key            <->  an alarm the CDK stacks declare (AST, no CDK install)
  registry CRITICAL       <->  the alarm's routing in the platform model's alarm plane
  registry keys           <->  the generated conditions file's keys (exactly)
  registry check ids      <->  CHECKS (no orphan id, no check with nothing to evaluate)
  registry constants      <->  the literals the stack and the schedule table carry
  the `audit` profile     <->  selected nowhere; `full` is the default and omits nothing
  the kept routes         <->  never in the set the `audit` profile omits
  the handler             <->  an audit event runs only the audit; any other event never does

The audit's own two alarms and its schedule are built only when the `monitoring_audit`
context is `shadow`; that the default tree is unchanged is the synth contract
(deploy/check_monitoring_profile.py, tests/test_monitoring_profile_synth_6747.py).
"""

from __future__ import annotations

import ast
import json
import os
import pathlib
import sys

import pytest

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("EMAIL_RECIPIENT", "qa@example.com")
os.environ.setdefault("EMAIL_SENDER", "qa@example.com")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")

ROOT = pathlib.Path(__file__).resolve().parent.parent
for _p in (str(ROOT / "lambdas"), str(ROOT / "scripts"), str(ROOT / "cdk")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import platform_model_alarms as pma  # noqa: E402
from operational import (
    monitoring_audit as audit,  # noqa: E402
    monitoring_audit_registry as registry,  # noqa: E402
)

STACKS = ROOT / "cdk" / "stacks"
PROFILE_MODULE = STACKS / "monitoring_profile.py"
ALARMS = pma.extract_alarms(include_unbuilt=True)  # every DECLARED alarm, built or behind a context setting
CONDITIONS = audit.load_conditions()


# ── registry <-> the declared alarms ───────────────────────────────────────────


def test_every_replaced_alarm_is_declared_by_a_stack():
    unknown = sorted(set(registry.REPLACED) - set(ALARMS))
    assert not unknown, f"the registry names alarms no stack declares: {unknown}"


def test_no_composite_alarm_is_replaced():
    """A composite has no metric condition to evaluate."""
    composites = sorted(n for n in registry.REPLACED if ALARMS[n]["kind"] != "metric")
    assert not composites, composites


def test_the_audits_own_alarms_are_declared_and_never_replaced():
    assert set(registry.AUDIT_ALARMS) <= set(ALARMS)
    assert not set(registry.AUDIT_ALARMS) & set(registry.REPLACED)
    assert {ALARMS[n]["stack"] for n in registry.AUDIT_ALARMS} == {"monitoring_profile"}
    # Both take the routes the urgent-tier alarms they stand beside take.
    assert {ALARMS[n]["routing"] for n in registry.AUDIT_ALARMS} == {"digest+urgent"}


def test_critical_is_the_alarms_routing_restated():
    """CRITICAL <=> the alarm has an urgent or a paging route, per the model's alarm plane."""
    wrong = []
    for name, (_check, critical) in sorted(registry.REPLACED.items()):
        routing = ALARMS[name]["routing"]
        routed = "urgent" in routing or "paging" in routing
        if routed != critical:
            wrong.append(f"{name}: registry says critical={critical}, routing is {routing!r}")
    assert not wrong, "\n".join(wrong)


# ── registry <-> CHECKS ────────────────────────────────────────────────────────


def test_every_row_names_a_check_and_every_check_has_rows():
    used = {check for check, _critical in registry.REPLACED.values()}
    assert used == set(registry.CHECKS)
    for check_id, check in registry.CHECKS.items():
        assert check.title and 0 < check.latency_target_hours <= registry.LOOKBACK_HOURS, check_id
        assert registry.alarms_of(check_id), check_id


def test_the_lookups_agree_with_the_table():
    name, (check_id, critical) = sorted(registry.REPLACED.items())[0]
    assert name in registry.alarms_of(check_id) and registry.is_critical(name) is critical
    assert registry.is_critical("an-alarm-that-is-kept") is False


# ── registry <-> the generated conditions ──────────────────────────────────────


def test_the_conditions_file_covers_exactly_the_replaced_alarms():
    assert set(CONDITIONS) == set(registry.REPLACED), (
        f"missing: {sorted(set(registry.REPLACED) - set(CONDITIONS))}; extra: {sorted(set(CONDITIONS) - set(registry.REPLACED))} — "
        "regenerate with `python3 deploy/check_monitoring_profile.py --write`"
    )


def test_every_condition_is_evaluable():
    from ingestion.source_registry import SOURCE_REGISTRY

    bad = []
    for name, condition in sorted(CONDITIONS.items()):
        returned = [q["Id"] for q in condition["queries"] if q["ReturnData"]]
        if returned != [condition["return_id"]]:
            bad.append(f"{name}: returned ids {returned}")
        if condition["comparison"] not in audit._BREACH:
            bad.append(f"{name}: comparison {condition['comparison']}")
        if condition["treat_missing"] not in ("breaching", "notBreaching", "missing", "ignore"):
            bad.append(f"{name}: treat_missing {condition['treat_missing']}")
        if not 0 < condition["datapoints_to_alarm"] <= condition["evaluation_periods"] or condition["period"] < 60:
            bad.append(f"{name}: M-of-N {condition['datapoints_to_alarm']}/{condition['evaluation_periods']} period {condition['period']}")
        source = condition.get("pause", {}).get("source")
        if source is not None and source not in SOURCE_REGISTRY:
            bad.append(f"{name}: pause source {source!r} is not in the source registry")
        for query in condition["queries"]:
            for dim in query.get("MetricStat", {}).get("Metric", {}).get("Dimensions", []):
                if not isinstance(dim["Value"], str):
                    bad.append(f"{name}: unresolved dimension {dim}")
    assert not bad, "\n".join(bad)


def test_every_source_dimension_carries_a_pause_facet():
    """A condition on a source the registry can pause must be able to report paused."""
    from ingestion.source_registry import SOURCE_REGISTRY

    missing = []
    for name, condition in sorted(CONDITIONS.items()):
        for query in condition["queries"]:
            for dim in query.get("MetricStat", {}).get("Metric", {}).get("Dimensions", []):
                if dim["Name"] == "Source" and dim["Value"] in SOURCE_REGISTRY and condition.get("pause") != {"source": dim["Value"]}:
                    missing.append(name)
    assert not missing, missing


# ── registry constants <-> the stack and the schedule table ────────────────────


def _profile_tree() -> ast.Module:
    return ast.parse(PROFILE_MODULE.read_text(encoding="utf-8"))


def test_the_stack_literals_equal_the_registry_constants():
    tree = _profile_tree()
    literals = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    for constant in (
        *registry.AUDIT_ALARMS,
        *registry.AUDIT_SCHEDULE_KEYS,
        registry.AUDIT_NAMESPACE,
        registry.HEARTBEAT_METRIC,
        registry.NEW_CRITICAL_METRIC,
    ):
        assert constant in literals, f"{constant!r} is not a literal in cdk/stacks/monitoring_profile.py"
    declared = {
        kw.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        for kw in node.keywords
        if kw.arg == "alarm_name" and isinstance(kw.value, ast.Constant)
    }
    assert declared == set(registry.AUDIT_ALARMS)


def test_the_schedule_rows_run_the_audit_function_twice_a_day_twelve_hours_apart():
    rows = json.loads((ROOT / "config" / "schedules.json").read_text(encoding="utf-8"))["schedules"]
    minutes_of_day = []
    for key in registry.AUDIT_SCHEDULE_KEYS:
        row = rows[key]
        assert row["function"] == registry.AUDIT_FUNCTION and row.get("enabled", True)
        minute, hour, *rest = row["expression"][len("cron(") : -1].split()
        assert rest == ["*", "*", "?", "*"]
        minutes_of_day.append(int(hour) * 60 + int(minute))
    first, second = sorted(minutes_of_day)
    assert second - first == 12 * 60
    assert 12 < registry.LOOKBACK_HOURS


def test_the_audit_schedules_are_declared_live_only_when_the_context_builds_them():
    from stacks import schedule_table

    rows = schedule_table.load()
    for key in registry.AUDIT_SCHEDULE_KEYS:
        assert rows[key]["built_when"] == {registry.AUDIT_CONTEXT_KEY: registry.AUDIT_SHADOW}
        assert not schedule_table.is_built(rows[key], context={})
        assert schedule_table.is_built(rows[key], context={registry.AUDIT_CONTEXT_KEY: registry.AUDIT_SHADOW})
    assert schedule_table.is_built(rows[registry.AUDIT_FUNCTION], context={})
    context = json.loads((ROOT / "cdk" / "cdk.json").read_text(encoding="utf-8"))["context"]
    if context.get(registry.AUDIT_CONTEXT_KEY) != registry.AUDIT_SHADOW:
        import generate_platform_model as gpm

        modelled = {s.get("key") for s in gpm.extract_lambdas()[registry.AUDIT_FUNCTION]["schedules"]}
        assert registry.AUDIT_FUNCTION in modelled and not modelled & set(registry.AUDIT_SCHEDULE_KEYS)


def _discovery():
    sys.path.insert(0, str(ROOT / "deploy"))
    import alarm_discovery

    return alarm_discovery


def test_the_audit_alarms_are_modelled_live_only_when_the_context_builds_them():
    """The live census compares CloudWatch with the model by name, so an alarm no template holds may
    not be in the model — and no other alarm may leave it this way."""
    discovery, tree = _discovery(), _profile_tree()
    on = {registry.AUDIT_CONTEXT_KEY: registry.AUDIT_SHADOW}
    assert discovery._unbuilt_alarm_names(tree, context={}) == set(registry.AUDIT_ALARMS)
    assert discovery._unbuilt_alarm_names(tree, context={registry.AUDIT_CONTEXT_KEY: registry.AUDIT_OFF}) == set(registry.AUDIT_ALARMS)
    assert discovery._unbuilt_alarm_names(tree, context=on) == set()

    everywhere = {}
    for path in sorted(STACKS.glob("*.py")):
        for name in discovery._unbuilt_alarm_names(ast.parse(path.read_text(encoding="utf-8")), context={}):
            everywhere[name] = path.name
    assert everywhere == {name: PROFILE_MODULE.name for name in registry.AUDIT_ALARMS}, "an alarm left the census by a context setting"

    context = json.loads((ROOT / "cdk" / "cdk.json").read_text(encoding="utf-8"))["context"]
    unbuilt = discovery._unbuilt_alarm_names(tree, context=context)
    modelled = pma.extract_alarms()
    assert set(ALARMS) - set(modelled) == unbuilt
    assert not discovery._auto_discover_alarm_names() & unbuilt
    composites = discovery._auto_discover_composite_alarm_names()
    assert len(modelled) == discovery._auto_discover_alarm_count() + len(composites)


def test_the_census_is_clean_before_activation_and_still_strict():
    import check_alarm_census as census

    model = census.modelled({"alarms": pma.extract_alarms()})
    live = {name: region for name, region in model.items()}  # the estate as it stands: every built alarm is live
    assert not any(census.compare(live, model, accepted={}).values())
    # Another alarm missing from CloudWatch still reds, and so does an audit alarm that is live while unbuilt.
    gone = sorted(registry.REPLACED)[0]
    assert census.compare({n: r for n, r in live.items() if n != gone}, model, accepted={})["only-model"] == [gone]
    early = registry.AUDIT_SILENT_ALARM
    if early not in model:
        assert census.compare({**live, early: "us-west-2"}, model, accepted={})["only-live"] == [early]
        # And once the setting is on, a missing one reds.
        everything = census.modelled({"alarms": ALARMS})
        assert set(registry.AUDIT_ALARMS) <= set(census.compare(live, everything, accepted={})["only-model"])


def test_the_kept_alarms_are_not_audited_away():
    """These routes stay as alarms: each is the only route its signal has, or an input to one."""
    keep = {
        "ai-daily-spend-high-urgent",
        "ai-tokens-platform-daily-total-urgent",
        "token-alarm-genesis-window-active",
        "budget-tier-hardstop",
    }
    assert keep <= set(ALARMS) and not keep & registry.omitted_alarms(registry.AUDIT)


def test_the_audits_grants_cannot_change_an_alarm():
    source = PROFILE_MODULE.read_text(encoding="utf-8")
    actions = {
        node.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and ":" in node.value
        and node.value.split(":")[0] in ("cloudwatch", "s3")
    }
    actions.discard("s3:prefix")  # a condition key, not an action
    assert actions == {
        "cloudwatch:GetMetricData",
        "cloudwatch:DescribeAlarmHistory",
        "cloudwatch:DescribeAlarms",
        "s3:PutObject",
        "s3:GetObject",
        "s3:ListBucket",
    }


def test_the_report_prefix_is_one_value_on_both_sides():
    tree = _profile_tree()
    prefix = next(
        node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "REPORT_PREFIX" and isinstance(node.value, ast.Constant)
    )
    assert prefix == audit.REPORT_PREFIX


# ── the profile ────────────────────────────────────────────────────────────────


def test_full_is_the_default_and_omits_nothing():
    assert registry.DEFAULT_PROFILE == registry.FULL
    assert registry.validate_profile(None) == registry.FULL and registry.validate_profile("") == registry.FULL
    assert registry.omitted_alarms(registry.FULL) == frozenset()
    assert registry.validate_audit_mode(None) == registry.AUDIT_OFF


def test_audit_omits_the_replaced_alarms_except_composite_inputs():
    omitted = registry.omitted_alarms(registry.AUDIT)
    stay = registry.COMPOSITE_INPUTS | registry.EVALUATED_KEPT
    assert omitted == frozenset(registry.REPLACED) - stay
    assert stay <= set(registry.REPLACED) and not omitted & set(registry.AUDIT_ALARMS)


def test_an_unknown_setting_is_refused():
    with pytest.raises(ValueError):
        registry.validate_profile("partial")
    with pytest.raises(ValueError):
        registry.validate_audit_mode("on")


def test_the_audit_profile_is_selected_nowhere():
    """`audit` is built and tested and NOT selected: cdk.json may not carry it, and no deploy
    script, workflow or config file may pass it. (The restore script forces `full`.)"""
    context = json.loads((ROOT / "cdk" / "cdk.json").read_text(encoding="utf-8"))["context"]
    assert context.get(registry.PROFILE_CONTEXT_KEY, registry.FULL) == registry.FULL
    selecting = f"{registry.PROFILE_CONTEXT_KEY}={registry.AUDIT}"
    offenders = []
    for folder, pattern in ((".github/workflows", "*.yml"), ("deploy", "*.sh"), ("ci", "*.json"), ("config", "*.json")):
        for path in sorted((ROOT / folder).glob(pattern)):
            if selecting in path.read_text(encoding="utf-8", errors="replace"):
                offenders.append(str(path.relative_to(ROOT)))
    assert not offenders, offenders


def test_the_profile_is_applied_after_every_stack_and_before_synth():
    tree = ast.parse((ROOT / "cdk" / "app.py").read_text(encoding="utf-8"))
    order = []
    for node in tree.body:
        for call in ast.walk(node):
            if isinstance(call, ast.Call):
                func = call.func
                name = func.id if isinstance(func, ast.Name) else (func.attr if isinstance(func, ast.Attribute) else "")
                if name.endswith("Stack") or name in ("apply_monitoring_profile", "synth"):
                    order.append(name)
    assert order[-2:] == ["apply_monitoring_profile", "synth"], order
    assert order.count("apply_monitoring_profile") == 1 and all(n.endswith("Stack") for n in order[:-2])


def test_the_restore_script_forces_full_through_the_guarded_deploy():
    text = (ROOT / "deploy" / "monitoring_profile_restore.sh").read_text(encoding="utf-8")
    assert f"-c {registry.PROFILE_CONTEXT_KEY}={registry.FULL}" in text
    assert "deploy/cdk_deploy.sh" in text and 'check_monitoring_profile.py" --stacks' in text
    assert "lib/prod_write_guard.sh" in text
    assert "npx cdk" not in text and "aws " not in text.replace("AWS write", "")


# ── the handler ────────────────────────────────────────────────────────────────


def test_an_audit_event_runs_only_the_audit_and_any_other_event_never_does(monkeypatch):
    from operational import monitoring_audit_entry as entry, qa_smoke_lambda as qa

    calls = []
    monkeypatch.setattr(qa.boto3, "client", lambda *a, **k: object())
    monkeypatch.setattr(entry.monitoring_audit, "run", lambda event, **kw: calls.append(sorted(kw)) or {"statusCode": 200, "body": "{}"})

    def _sweep_must_not_run():
        raise AssertionError("the nightly sweep ran on an audit event")

    monkeypatch.setattr(qa, "check_steps", _sweep_must_not_run)
    assert qa.lambda_handler({"mode": registry.AUDIT_EVENT_MODE}, None) == {"statusCode": 200, "body": "{}"}
    assert calls == [["bucket", "cloudwatch", "dry_run", "now", "s3"]]

    class _SweepRan(Exception):
        pass

    def _sweep():
        raise _SweepRan()

    monkeypatch.setattr(qa, "check_steps", _sweep)
    for event in ({}, {"skip_ai": True}, {"source": "aws.events"}):
        with pytest.raises(_SweepRan):
            qa.lambda_handler(event, None)
    assert len(calls) == 1
