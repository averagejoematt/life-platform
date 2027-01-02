#!/usr/bin/env python3
"""deploy/check_monitoring_profile.py — the monitoring profile's synth contract (#6747).

WHAT IT PROVES, by synthesizing the CDK app (offline: the app makes no lookups, no AWS)
  default        the tree with the audit off. Every alarm the registry names as replaced is there.
  shadow + full  the audit's own resources are built. Every alarm of the default tree is
                 BYTE-IDENTICAL, the only alarms added are the audit's two, and nothing else
                 is removed from any template.
  shadow + audit the replaced alarms are not created and every other alarm is byte-identical
                 to the default tree. No template is left referencing a resource that is gone.
  audit alone    refuses to synthesize: the replaced alarms may not be dropped from a tree
                 that does not also build the audit.
  the conditions lambdas/operational/monitoring_audit_specs.json — the metric condition the
                 audit evaluates for each replaced alarm — equals what the default tree's
                 templates say, and its `audit_alarms` block equals what the shadow tree says of
                 the audit's own two alarms (tests/test_monitoring_audit_heartbeat_6747.py
                 replays missed and crashed runs against it). GENERATED here (`--write`), never
                 hand-edited.

WHERE IT RUNS
  As the one gating step of the `Monitoring profile (PR)` workflow, triggered by every input of
  a synthesized alarm, so an alarm edited in cdk/stacks reds here until the conditions are
  regenerated. tests/test_monitoring_profile_synth_6747.py drives the pure
  comparison functions on fixture templates in the ordinary test lane (which has no CDK).

USAGE
  python3 deploy/check_monitoring_profile.py            # check; exit 1 on any finding
  python3 deploy/check_monitoring_profile.py --write    # regenerate the conditions file, then check
  python3 deploy/check_monitoring_profile.py --base-dir DIR   # also: default tree == a synth of another tree
  python3 deploy/check_monitoring_profile.py --stacks   # the stacks a restore to `full` must deploy (no synth)
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lambdas"))

from ingestion.source_registry import SOURCE_REGISTRY  # noqa: E402
from operational import monitoring_audit_registry as registry  # noqa: E402

SPECS_PATH = ROOT / "lambdas" / "operational" / "monitoring_audit_specs.json"
SCHEDULES_PATH = ROOT / "config" / "schedules.json"
ALARM_TYPES = ("AWS::CloudWatch::Alarm", "AWS::CloudWatch::CompositeAlarm")
SPECS_SCHEMA = "monitoring_audit_specs/1"
#: The property of a referenced resource that carries the physical name a metric dimension needs.
_NAME_PROPERTIES = ("FunctionName", "QueueName", "TableName", "BucketName")


class SynthError(RuntimeError):
    pass


# ── synth ──────────────────────────────────────────────────────────────────────


def synth(out: Path, context: dict[str, str] | None = None, tree: Path = ROOT) -> Path:
    """Synthesize `tree/cdk` into `out` with `context` laid over cdk.json's own. Runs the app
    directly (the CLI adds nothing offline), so only aws-cdk-lib and node are needed."""
    cdk_dir = tree / "cdk"
    merged = dict(json.loads((cdk_dir / "cdk.json").read_text(encoding="utf-8")).get("context", {}))
    merged.update(context or {})
    env = dict(os.environ, CDK_CONTEXT_JSON=json.dumps(merged), CDK_OUTDIR=str(out), JSII_SILENCE_WARNING_UNTESTED_NODE_VERSION="1")
    proc = subprocess.run([sys.executable, "app.py"], cwd=cdk_dir, env=env, capture_output=True, text=True, timeout=900)
    if proc.returncode != 0:
        raise SynthError((proc.stderr or proc.stdout).strip()[-800:])
    return out


def load_templates(synth_dir: Path) -> dict[str, dict]:
    """stack name -> template, for every template in a synth output directory."""
    return {p.name.split(".")[0]: json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(synth_dir).glob("*.template.json"))}


def alarms_in(templates: dict[str, dict]) -> dict[str, dict]:
    """alarm name -> {"stack", "logical_id", "resource"} for every alarm resource."""
    out: dict[str, dict] = {}
    for stack, template in templates.items():
        for logical_id, resource in template.get("Resources", {}).items():
            if resource.get("Type") in ALARM_TYPES:
                name = resource["Properties"]["AlarmName"]
                if name in out:
                    raise SynthError(f"alarm {name!r} is declared twice ({out[name]['stack']} and {stack})")
                out[name] = {"stack": stack, "logical_id": logical_id, "resource": resource}
    return out


# ── the comparisons (pure: fixture-tested without CDK) ─────────────────────────


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def changed_alarms(base: dict[str, dict], other: dict[str, dict], names) -> list[str]:
    """Names (of `names`) whose resource is absent from `other` or not byte-identical to `base`."""
    out = []
    for name in sorted(names):
        if name not in other:
            out.append(f"{name}: absent")
        elif (
            other[name]["stack"] != base[name]["stack"]
            or other[name]["logical_id"] != base[name]["logical_id"]
            or _canonical(other[name]["resource"]) != _canonical(base[name]["resource"])
        ):
            out.append(f"{name}: differs")
    return out


def removed_resources(base: dict[str, dict], other: dict[str, dict]) -> list[str]:
    """`Stack/LogicalId` of every resource in `base` that `other` no longer has."""
    out = []
    for stack, template in base.items():
        kept = other.get(stack, {}).get("Resources", {})
        out += [f"{stack}/{lid}" for lid in template.get("Resources", {}) if lid not in kept]
    return sorted(out)


def _references(node: Any):
    """Every logical id a template node points at (Ref, Fn::GetAtt, DependsOn, Fn::Sub ${Id})."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "Ref" and isinstance(value, str):
                yield value
            elif key == "Fn::GetAtt":
                yield value[0] if isinstance(value, list) else str(value).split(".")[0]
            elif key == "DependsOn":
                yield from ([value] if isinstance(value, str) else value)
            else:
                yield from _references(value)
    elif isinstance(node, list):
        for item in node:
            yield from _references(item)


def dangling_references(templates: dict[str, dict]) -> list[str]:
    """`Stack/LogicalId -> target` for every reference to a logical id the template does not define."""
    out = []
    for stack, template in templates.items():
        defined = set(template.get("Resources", {})) | set(template.get("Parameters", {}))
        for logical_id, resource in template.get("Resources", {}).items():
            for target in _references(resource):
                if target not in defined and not target.startswith("AWS::"):
                    out.append(f"{stack}/{logical_id} -> {target}")
        for name, output in template.get("Outputs", {}).items():
            for target in _references(output):
                if target not in defined and not target.startswith("AWS::"):
                    out.append(f"{stack}/Outputs.{name} -> {target}")
    return sorted(set(out))


def composite_inputs(templates: dict[str, dict]) -> set[str]:
    """Names of the alarms any composite alarm's rule references."""
    out: set[str] = set()
    for template in templates.values():
        resources = template.get("Resources", {})
        for resource in resources.values():
            if resource.get("Type") == "AWS::CloudWatch::CompositeAlarm":
                for target in _references(resource["Properties"].get("AlarmRule")):
                    name = resources.get(target, {}).get("Properties", {}).get("AlarmName")
                    if name:
                        out.add(name)
    return out


def profile_findings(default: dict[str, dict], shadow_full: dict[str, dict], shadow_audit: dict[str, dict]) -> list[str]:
    """Every way the three synthesized trees break the profile contract (empty = it holds)."""
    findings: list[str] = []
    base = alarms_in(default)
    full = alarms_in(shadow_full)
    audit = alarms_in(shadow_audit)
    replaced = set(registry.omitted_alarms(registry.AUDIT))
    own = set(registry.AUDIT_ALARMS)

    findings += [f"registry names an alarm no stack declares: {n}" for n in sorted(set(registry.REPLACED) - set(base))]
    inputs = composite_inputs(default) & set(registry.REPLACED)
    if inputs != set(registry.COMPOSITE_INPUTS):
        findings.append(f"registry COMPOSITE_INPUTS is {sorted(registry.COMPOSITE_INPUTS)}, the composites reference {sorted(inputs)}")
    findings += [f"default tree already builds the audit's alarm: {n}" for n in sorted(own & set(base))]

    findings += [f"shadow+full: existing alarm {line}" for line in changed_alarms(base, full, base)]
    if set(full) - set(base) != own:
        findings.append(f"shadow+full: added alarms are {sorted(set(full) - set(base))}, expected {sorted(own)}")
    findings += [f"shadow+full: removed from the default tree: {r}" for r in removed_resources(default, shadow_full)]

    kept = set(base) - replaced
    findings += [f"shadow+audit: kept alarm {line}" for line in changed_alarms(base, audit, kept)]
    findings += [f"shadow+audit: replaced alarm still created: {n}" for n in sorted(replaced & set(audit))]
    if set(audit) - set(base) != own:
        findings.append(f"shadow+audit: added alarms are {sorted(set(audit) - set(base))}, expected {sorted(own)}")
    gone = set(removed_resources(default, shadow_audit))
    expected_gone = {f"{base[n]['stack']}/{base[n]['logical_id']}" for n in replaced if n in base}
    findings += [f"shadow+audit: removed something that is not a replaced alarm: {r}" for r in sorted(gone - expected_gone)]
    findings += [f"shadow+audit: replaced alarm's resource still in the template: {r}" for r in sorted(expected_gone - gone)]
    findings += [f"shadow+audit: dangling reference {line}" for line in dangling_references(shadow_audit)]
    return findings


def _without_code_assets(node: Any) -> Any:
    """A template with every Lambda code asset key masked: the key is a hash of the bundle, so
    it moves with any change under lambdas/ and says nothing about the resources."""
    if isinstance(node, dict):
        return {k: ("<asset>" if k == "S3Key" else _without_code_assets(v)) for k, v in node.items()}
    if isinstance(node, list):
        return [_without_code_assets(item) for item in node]
    return node


def base_findings(base: dict[str, dict], default: dict[str, dict]) -> list[str]:
    """Stacks whose default-tree template differs from another tree's synth, code asset keys aside."""
    return [
        f"default tree: {stack} template differs from the base synth"
        for stack in sorted(set(base) | set(default))
        if _canonical(_without_code_assets(base.get(stack))) != _canonical(_without_code_assets(default.get(stack)))
    ]


# ── the generated conditions ───────────────────────────────────────────────────


def _resolve(value: Any, template: dict, where: str) -> str:
    """A dimension value as the literal string CloudWatch will see."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and "Ref" in value:
        props = template.get("Resources", {}).get(value["Ref"], {}).get("Properties", {})
        for key in _NAME_PROPERTIES:
            if isinstance(props.get(key), str):
                return props[key]
    raise SynthError(f"{where}: cannot resolve dimension value {value!r} to a literal name")


def _metric(metric: dict, template: dict, where: str) -> dict:
    out = {"Namespace": metric["Namespace"], "MetricName": metric["MetricName"]}
    dims = [{"Name": d["Name"], "Value": _resolve(d["Value"], template, where)} for d in metric.get("Dimensions", [])]
    if dims:
        out["Dimensions"] = dims
    return out


def _disabled_functions() -> set[str]:
    """Functions whose EVERY schedule row is disabled in config/schedules.json."""
    rows = json.loads(SCHEDULES_PATH.read_text(encoding="utf-8"))["schedules"]
    state: dict[str, list[bool]] = {}
    for row in rows.values():
        state.setdefault(row["function"], []).append(bool(row.get("enabled", True)))
    return {fn for fn, flags in state.items() if not any(flags)}


def _pause_facet(queries: list[dict], comparison: str, disabled: set[str]) -> dict | None:
    """What makes this condition a paused feature rather than a failure, read off its own
    dimensions: a source the source registry can pause (resolved at run time, so a source
    paused later needs no regeneration), or — for an ABSENCE condition only — a function with
    no enabled schedule. An error count on such a function is still a real finding."""
    absence = comparison.startswith("LessThan")
    for query in queries:
        metric = query.get("MetricStat", {}).get("Metric", {})
        for dim in metric.get("Dimensions", []):
            if dim["Name"] == "Source" and dim["Value"] in SOURCE_REGISTRY:
                return {"source": dim["Value"]}
            if absence and metric.get("Namespace") == "AWS/Lambda" and dim["Name"] == "FunctionName" and dim["Value"] in disabled:
                return {"schedule_disabled": dim["Value"]}
    return None


def condition_of(name: str, entry: dict, template: dict, disabled: set[str] | None = None) -> dict:
    """The audit's condition for one metric alarm resource: the GetMetricData queries that
    return its series, and the M-of-N threshold rule CloudWatch applies to it."""
    props = entry["resource"]["Properties"]
    if entry["resource"]["Type"] != "AWS::CloudWatch::Alarm":
        raise SynthError(f"{name}: a composite alarm has no metric condition and cannot be a replaced alarm")
    if "Metrics" in props:
        periods = {q["MetricStat"]["Period"] for q in props["Metrics"] if "MetricStat" in q}
        if len(periods) != 1:
            raise SynthError(f"{name}: expression over mixed periods {sorted(periods)}")
        period = periods.pop()
        queries = []
        for q in props["Metrics"]:
            if "MetricStat" in q:
                stat = q["MetricStat"]
                item = {
                    "Id": q["Id"],
                    "MetricStat": {"Metric": _metric(stat["Metric"], template, name), "Period": stat["Period"], "Stat": stat["Stat"]},
                    "ReturnData": bool(q.get("ReturnData", True)),
                }
            else:
                item = {"Id": q["Id"], "Expression": q["Expression"], "Period": period, "ReturnData": bool(q.get("ReturnData", True))}
            queries.append(item)
    else:
        period = props["Period"]
        stat_name = props.get("Statistic") or props["ExtendedStatistic"]
        queries = [
            {"Id": "m", "MetricStat": {"Metric": _metric(props, template, name), "Period": period, "Stat": stat_name}, "ReturnData": True}
        ]
    returned = [q["Id"] for q in queries if q["ReturnData"]]
    if len(returned) != 1:
        raise SynthError(f"{name}: expected exactly one returned series, got {returned}")
    evaluation_periods = int(props["EvaluationPeriods"])
    condition = {
        "stack": entry["stack"],
        "queries": queries,
        "return_id": returned[0],
        "period": int(period),
        "evaluation_periods": evaluation_periods,
        "datapoints_to_alarm": int(props.get("DatapointsToAlarm", evaluation_periods)),
        "threshold": float(props["Threshold"]),
        "comparison": props["ComparisonOperator"],
        "treat_missing": props.get("TreatMissingData", "missing"),
    }
    pause = _pause_facet(queries, condition["comparison"], _disabled_functions() if disabled is None else disabled)
    if pause:
        condition["pause"] = pause
    return condition


def build_specs(default: dict[str, dict], shadow_full: dict[str, dict]) -> dict:
    """The conditions file's content: one condition per audited alarm, from the default tree, and
    one per alarm of the audit's own, from the tree that builds them."""
    alarms = alarms_in(default)
    disabled = _disabled_functions()
    conditions = {}
    for name in sorted(registry.REPLACED):
        if name not in alarms:
            raise SynthError(f"registry names an alarm no stack declares: {name}")
        conditions[name] = condition_of(name, alarms[name], default[alarms[name]["stack"]], disabled)
    shadow = alarms_in(shadow_full)
    absent = [name for name in registry.AUDIT_ALARMS if name not in shadow]
    if absent:
        raise SynthError(f"the shadow tree does not build the audit's own alarms: {absent}")
    own = {name: condition_of(name, shadow[name], shadow_full[shadow[name]["stack"]], disabled) for name in registry.AUDIT_ALARMS}
    return {
        "schema": SPECS_SCHEMA,
        "generated_by": "deploy/check_monitoring_profile.py --write (from the synthesized templates; do not hand-edit)",
        "conditions": conditions,
        "audit_alarms": own,
    }


def render_specs(specs: dict) -> str:
    return json.dumps(specs, indent=1, sort_keys=True) + "\n"


def specs_findings(default: dict[str, dict], shadow_full: dict[str, dict]) -> list[str]:
    try:
        wanted = render_specs(build_specs(default, shadow_full))
    except SynthError as exc:
        return [f"conditions: {exc}"]
    have = SPECS_PATH.read_text(encoding="utf-8") if SPECS_PATH.exists() else ""
    if have == wanted:
        return []
    return [
        f"{SPECS_PATH.relative_to(ROOT)} is stale against the synthesized templates — run `python3 deploy/check_monitoring_profile.py --write`"
    ]


# ── driver ─────────────────────────────────────────────────────────────────────

SHADOW = {registry.AUDIT_CONTEXT_KEY: registry.AUDIT_SHADOW}
#: Every tree names BOTH settings, so the verdict does not depend on which one cdk.json selects today.
AUDIT_OFF = {registry.AUDIT_CONTEXT_KEY: registry.AUDIT_OFF, registry.PROFILE_CONTEXT_KEY: registry.FULL}
SHADOW_FULL = {**SHADOW, registry.PROFILE_CONTEXT_KEY: registry.FULL}
SHADOW_AUDIT = {**SHADOW, registry.PROFILE_CONTEXT_KEY: registry.AUDIT}
AUDIT_ALONE = {registry.AUDIT_CONTEXT_KEY: registry.AUDIT_OFF, registry.PROFILE_CONTEXT_KEY: registry.AUDIT}


def run(work: Path, write: bool = False, base_dir: Path | None = None) -> list[str]:
    default = load_templates(synth(work / "default", AUDIT_OFF))
    shadow_full = load_templates(synth(work / "shadow_full", SHADOW_FULL))
    findings: list[str] = []
    if write:
        SPECS_PATH.write_text(render_specs(build_specs(default, shadow_full)), encoding="utf-8")
        print(f"wrote {SPECS_PATH.relative_to(ROOT)} ({len(registry.REPLACED)} conditions)")
    findings += specs_findings(default, shadow_full)
    shadow_audit = load_templates(synth(work / "shadow_audit", SHADOW_AUDIT))
    findings += profile_findings(default, shadow_full, shadow_audit)
    try:
        synth(work / "audit_alone", AUDIT_ALONE)
        findings.append("audit alone: synthesized, but the replaced alarms may not be dropped without the audit being built")
    except SynthError:
        pass
    if base_dir is not None:
        findings += base_findings(load_templates(base_dir), default)
    return findings


def owning_stacks() -> list[str]:
    """The stacks that own an alarm the `audit` profile omits (read from the conditions file):
    the stacks one deploy under `full` must cover to bring every omitted alarm back."""
    conditions = json.loads(SPECS_PATH.read_text(encoding="utf-8"))["conditions"]
    return sorted({conditions[name]["stack"] for name in registry.omitted_alarms(registry.AUDIT)})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--stacks", action="store_true", help="print the stacks that own an omitted alarm, one line, and exit (no synth)")
    ap.add_argument("--write", action="store_true", help="regenerate the conditions file before checking")
    ap.add_argument("--base-dir", type=Path, help="a synth output directory of another tree to compare the default tree against")
    ap.add_argument("--work", type=Path, help="directory for the synth outputs (default: a temp dir)")
    args = ap.parse_args(argv)
    if args.stacks:
        print(" ".join(owning_stacks()))
        return 0
    with tempfile.TemporaryDirectory(prefix="monitoring-profile-") as tmp:
        work = args.work or Path(tmp)
        work.mkdir(parents=True, exist_ok=True)
        try:
            findings = run(work, write=args.write, base_dir=args.base_dir)
        except SynthError as exc:
            print(f"::error::monitoring profile: synth failed: {exc}")
            return 1
    for line in findings:
        print(f"::error::monitoring profile: {line}")
    if findings:
        return 1
    print(
        f"monitoring profile: ok — {len(registry.REPLACED)} audited alarms, default/full byte-identical for every existing alarm, "
        f"audit drops exactly {len(registry.omitted_alarms(registry.AUDIT))}, conditions file current"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
