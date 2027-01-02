"""tests/test_monitoring_profile_synth_6747.py — the monitoring profile's synth contract (#6747).

DEFECT CLASS OWNED: *the profile switch changes something it must not*. The contract itself is
proved on the REAL synthesized trees by deploy/check_monitoring_profile.py, in the PR workflow
that has the CDK library (.github/workflows/monitoring-profile.yml). This file runs in the
ordinary test lane, which does not: it drives that checker's comparison functions on small
fixture templates in the synthesized shape, so each finding it can raise is watched being
raised, and it holds the workflow to the inputs that can break the contract.
"""

from __future__ import annotations

import copy
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
for _p in (str(ROOT / "deploy"), str(ROOT / "lambdas")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import check_monitoring_profile as checker  # noqa: E402
from operational import monitoring_audit_registry as registry  # noqa: E402

WORKFLOW = ROOT / ".github" / "workflows" / "monitoring-profile.yml"
REPLACED = sorted(registry.omitted_alarms(registry.AUDIT))[0]
INPUT = sorted(registry.COMPOSITE_INPUTS)[0]
KEPT = "a-kept-alarm"
COMPOSITE = "a-kept-composite"


def _alarm(name, **extra):
    props = {
        "AlarmName": name,
        "Namespace": "Synthetic/Space",
        "MetricName": "Thing",
        "Period": 300,
        "Statistic": "Sum",
        "EvaluationPeriods": 2,
        "Threshold": 1,
        "ComparisonOperator": "GreaterThanOrEqualToThreshold",
        "TreatMissingData": "notBreaching",
    }
    props.update(extra)
    return {"Type": "AWS::CloudWatch::Alarm", "Properties": props}


def _default() -> dict:
    """A one-stack tree: a function, a replaced alarm on it, a kept alarm, and a kept composite
    whose rule takes a replaced alarm (the registry's composite input) and the kept alarm."""
    return {
        "Stack": {
            "Resources": {
                "Fn": {"Type": "AWS::Lambda::Function", "Properties": {"FunctionName": "synthetic-fn", "Code": {"S3Key": "aaa.zip"}}},
                "ReplacedAlarm": _alarm(REPLACED, Dimensions=[{"Name": "FunctionName", "Value": {"Ref": "Fn"}}]),
                "InputAlarm": _alarm(INPUT),
                "KeptAlarm": _alarm(KEPT),
                "Composite": {
                    "Type": "AWS::CloudWatch::CompositeAlarm",
                    "Properties": {
                        "AlarmName": COMPOSITE,
                        "AlarmRule": {
                            "Fn::Join": ["", ["ALARM(", {"Fn::GetAtt": ["InputAlarm", "Arn"]}, ") AND ALARM(", {"Ref": "KeptAlarm"}, ")"]]
                        },
                    },
                },
            }
        }
    }


def _shadow_full() -> dict:
    tree = _default()
    for index, name in enumerate(registry.AUDIT_ALARMS):
        tree["Stack"]["Resources"][f"Audit{index}"] = _alarm(name)
    return tree


def _shadow_audit() -> dict:
    tree = _shadow_full()
    del tree["Stack"]["Resources"]["ReplacedAlarm"]
    return tree


@pytest.fixture
def one_replaced(monkeypatch):
    """Shrink the registry to the fixture's two rows, so the fixture tree is a complete one."""
    rows = {REPLACED: registry.REPLACED[REPLACED], INPUT: registry.REPLACED[INPUT]}
    monkeypatch.setattr(registry, "REPLACED", rows)


def test_the_clean_fixture_has_no_findings(one_replaced):
    assert checker.profile_findings(_default(), _shadow_full(), _shadow_audit()) == []


def _findings(mutate_full=None, mutate_audit=None, mutate_default=None):
    default, full, audit = _default(), _shadow_full(), _shadow_audit()
    for tree, mutate in ((default, mutate_default), (full, mutate_full), (audit, mutate_audit)):
        if mutate:
            mutate(tree["Stack"]["Resources"])
    return checker.profile_findings(default, full, audit)


def test_full_changing_an_existing_alarm_is_a_finding(one_replaced):
    def _retune(resources):
        resources["KeptAlarm"]["Properties"]["Threshold"] = 2

    assert any(f"existing alarm {KEPT}: differs" in line for line in _findings(mutate_full=_retune))


def test_full_dropping_an_existing_alarm_is_a_finding(one_replaced):
    found = _findings(mutate_full=lambda r: r.pop("ReplacedAlarm"))
    assert any(f"existing alarm {REPLACED}: absent" in line for line in found)
    assert any("removed from the default tree: Stack/ReplacedAlarm" in line for line in found)


def test_full_adding_any_other_alarm_is_a_finding(one_replaced):
    found = _findings(mutate_full=lambda r: r.update(Extra=_alarm("an-unexpected-alarm")))
    assert any("shadow+full: added alarms" in line for line in found)


def test_audit_keeping_a_replaced_alarm_is_a_finding(one_replaced):
    found = _findings(mutate_audit=lambda r: r.update(ReplacedAlarm=_alarm(REPLACED)))
    assert any(f"replaced alarm still created: {REPLACED}" in line for line in found)


def test_audit_dropping_or_changing_a_kept_alarm_is_a_finding(one_replaced):
    assert any(f"kept alarm {KEPT}: absent" in line for line in _findings(mutate_audit=lambda r: r.pop("KeptAlarm")))

    def _reroute(resources):
        resources["KeptAlarm"]["Properties"]["AlarmActions"] = ["arn:aws:sns:us-west-2:000000000000:synthetic"]

    assert any(f"kept alarm {KEPT}: differs" in line for line in _findings(mutate_audit=_reroute))


def test_audit_dropping_a_composite_input_leaves_a_dangling_reference(one_replaced):
    found = _findings(mutate_audit=lambda r: r.pop("InputAlarm"))
    assert any("dangling reference Stack/Composite -> InputAlarm" in line for line in found)


def test_audit_removing_anything_but_a_replaced_alarm_is_a_finding(one_replaced):
    found = _findings(mutate_audit=lambda r: r.pop("Fn"))
    assert any("removed something that is not a replaced alarm: Stack/Fn" in line for line in found)


def test_the_default_tree_building_the_audits_alarms_is_a_finding(one_replaced):
    name = registry.AUDIT_ALARMS[0]
    found = _findings(mutate_default=lambda r: r.update(Early=_alarm(name)))
    assert any(f"default tree already builds the audit's alarm: {name}" in line for line in found)


def test_a_registry_row_no_stack_declares_is_a_finding(one_replaced, monkeypatch):
    monkeypatch.setitem(registry.REPLACED, "an-alarm-no-stack-declares", ("A-ERR", False))
    found = checker.profile_findings(_default(), _shadow_full(), _shadow_audit())
    assert any("registry names an alarm no stack declares: an-alarm-no-stack-declares" in line for line in found)


def test_composite_inputs_are_derived_and_held_to_the_registry(one_replaced, monkeypatch):
    assert checker.composite_inputs(_default()) == {INPUT, KEPT}
    monkeypatch.setattr(registry, "COMPOSITE_INPUTS", frozenset())
    found = checker.profile_findings(_default(), _shadow_full(), _shadow_audit())
    assert any("COMPOSITE_INPUTS" in line for line in found)


# ── the generated conditions ───────────────────────────────────────────────────


def test_a_condition_resolves_a_referenced_function_to_its_name():
    template = _default()["Stack"]
    entry = {"stack": "Stack", "logical_id": "ReplacedAlarm", "resource": template["Resources"]["ReplacedAlarm"]}
    condition = checker.condition_of(REPLACED, entry, template, disabled=set())
    assert condition["queries"] == [
        {
            "Id": "m",
            "MetricStat": {
                "Metric": {
                    "Namespace": "Synthetic/Space",
                    "MetricName": "Thing",
                    "Dimensions": [{"Name": "FunctionName", "Value": "synthetic-fn"}],
                },
                "Period": 300,
                "Stat": "Sum",
            },
            "ReturnData": True,
        }
    ]
    assert (condition["evaluation_periods"], condition["datapoints_to_alarm"], condition["threshold"]) == (2, 2, 1.0)
    assert condition["return_id"] == "m" and condition["treat_missing"] == "notBreaching" and "pause" not in condition


def test_an_unresolvable_dimension_refuses_to_generate():
    template = copy.deepcopy(_default()["Stack"])
    template["Resources"]["ReplacedAlarm"]["Properties"]["Dimensions"] = [
        {"Name": "FunctionName", "Value": {"Fn::ImportValue": "elsewhere"}}
    ]
    entry = {"stack": "Stack", "logical_id": "ReplacedAlarm", "resource": template["Resources"]["ReplacedAlarm"]}
    with pytest.raises(checker.SynthError):
        checker.condition_of(REPLACED, entry, template, disabled=set())


def test_an_expression_alarm_keeps_one_returned_series_and_its_period():
    resource = _alarm(REPLACED)
    for key in ("Namespace", "MetricName", "Period", "Statistic"):
        del resource["Properties"][key]
    resource["Properties"]["Metrics"] = [
        {"Id": "expr_1", "Expression": "FILL(a, 0) - FILL(b, 0)", "ReturnData": True},
        {
            "Id": "a",
            "MetricStat": {"Metric": {"Namespace": "Synthetic/Space", "MetricName": "A"}, "Period": 3600, "Stat": "Sum"},
            "ReturnData": False,
        },
        {
            "Id": "b",
            "MetricStat": {"Metric": {"Namespace": "Synthetic/Space", "MetricName": "B"}, "Period": 3600, "Stat": "Sum"},
            "ReturnData": False,
        },
    ]
    condition = checker.condition_of(
        REPLACED, {"stack": "Stack", "logical_id": "X", "resource": resource}, {"Resources": {}}, disabled=set()
    )
    assert condition["period"] == 3600 and condition["return_id"] == "expr_1"
    assert condition["queries"][0] == {"Id": "expr_1", "Expression": "FILL(a, 0) - FILL(b, 0)", "Period": 3600, "ReturnData": True}


def test_pause_facets_are_read_off_the_dimensions():
    from ingestion.source_registry import SOURCE_REGISTRY

    source = sorted(SOURCE_REGISTRY)[0]
    by_source = [
        {"Id": "m", "MetricStat": {"Metric": {"Namespace": "X", "MetricName": "Y", "Dimensions": [{"Name": "Source", "Value": source}]}}}
    ]
    assert checker._pause_facet(by_source, "GreaterThanOrEqualToThreshold", set()) == {"source": source}
    by_fn = [
        {
            "Id": "m",
            "MetricStat": {
                "Metric": {"Namespace": "AWS/Lambda", "MetricName": "Invocations", "Dimensions": [{"Name": "FunctionName", "Value": "f"}]}
            },
        }
    ]
    # A function with no enabled schedule pauses an ABSENCE condition, never an error count.
    assert checker._pause_facet(by_fn, "LessThanThreshold", {"f"}) == {"schedule_disabled": "f"}
    assert checker._pause_facet(by_fn, "GreaterThanOrEqualToThreshold", {"f"}) is None
    assert checker._pause_facet(by_fn, "LessThanThreshold", set()) is None


def test_the_base_comparison_ignores_only_the_code_asset_key():
    base, head = _default(), _default()
    head["Stack"]["Resources"]["Fn"]["Properties"]["Code"]["S3Key"] = "bbb.zip"
    assert checker.base_findings(base, head) == []
    head["Stack"]["Resources"]["KeptAlarm"]["Properties"]["Threshold"] = 9
    assert checker.base_findings(base, head) == ["default tree: Stack template differs from the base synth"]


def test_the_restore_covers_every_stack_that_owns_an_omitted_alarm():
    import json

    conditions = json.loads(checker.SPECS_PATH.read_text(encoding="utf-8"))["conditions"]
    stacks = checker.owning_stacks()
    assert stacks and set(stacks) == {conditions[n]["stack"] for n in registry.omitted_alarms(registry.AUDIT)}


# ── the lane the contract runs in ──────────────────────────────────────────────


def test_the_workflow_runs_the_checker_on_every_input_of_the_contract():
    text = WORKFLOW.read_text(encoding="utf-8")
    for path in (
        "'cdk/**'",
        "'config/schedules.json'",
        "'lambdas/operational/monitoring_audit_registry.py'",
        "'lambdas/operational/monitoring_audit_specs.json'",
        "'lambdas/ingestion/source_registry.py'",
        "'deploy/check_monitoring_profile.py'",
        "'.github/workflows/monitoring-profile.yml'",
    ):
        assert path in text, f"{path} is not in the workflow's path filter"
    assert "run: python3 deploy/check_monitoring_profile.py\n" in text  # unpiped: its exit code is the verdict
    assert "pip install --quiet -r cdk/requirements.txt" in text and "aws-role" not in text


def test_every_synthesized_tree_names_both_settings():
    """cdk.json's own context is laid under each tree, so a tree that left a setting out would change
    meaning the day that setting is switched on (it did: the default tree, at activation)."""
    registry = checker.registry
    keys = {registry.AUDIT_CONTEXT_KEY, registry.PROFILE_CONTEXT_KEY}
    for tree in (checker.AUDIT_OFF, checker.SHADOW_FULL, checker.SHADOW_AUDIT, checker.AUDIT_ALONE):
        assert set(tree) == keys
    assert checker.AUDIT_OFF[registry.AUDIT_CONTEXT_KEY] == registry.AUDIT_OFF
    assert checker.AUDIT_ALONE[registry.AUDIT_CONTEXT_KEY] == registry.AUDIT_OFF
