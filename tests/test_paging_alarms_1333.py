"""tests/test_paging_alarms_1333.py — ADR-143: the paging P1 set is named, tiny, wired.

Static-analysis guards (no CDK install / no AWS), mirroring
tests/test_serve_throttles_alarms.py: AST-parse the stack sources and assert
the ADR-143 posture holds in code:

  1. The dedicated topic exists in CoreStack (life-platform-paging) — never
     the alerts topic.
  2. The paged P1 set is exactly the ADR's named set (the named six since the
     2026-12-13 amendment, #6654 — the cap is the names, not a number).
  3. Each paging alarm in monitoring_stack routes to the paging topic; the
     paged canary legs in operational_stack pass page=True and the helper
     actually attaches the paging action on that flag.
  4. The out-of-band wire script exists and reads the sanctioned SecureString
     (the phone number itself must never appear in the repo).
  5. (#6654) The page is an EMAIL subscription on the paging topic (SMS measured
     non-delivering 2026-12-13), and the alert-digest sender's two alarms page.

Growing the paged set is an ADR-143 amendment: change the ADR first, then
this registry.
"""

import ast
import os
import re

_STACKS = os.path.join(os.path.dirname(__file__), "..", "cdk", "stacks")
_DEPLOY = os.path.join(os.path.dirname(__file__), "..", "deploy")

# The canonical paged P1 set (ADR-143, amended 2026-12-13 — #6654). The cap is these six NAMES:
# growing or changing the set is an ADR-143 amendment first, then this registry.
PAGED_P1_SET = {
    "paging-budget-tier-3",
    "paging-pipeline-dead",
    "life-platform-canary-ddb-failure",
    "life-platform-canary-s3-failure",
    "life-platform-alert-digest-errors",  # #6654: the daily alert email's sender pages its own failure
    "life-platform-alert-digest-queue-age",
}


def _src(name):
    with open(os.path.join(_STACKS, name)) as f:
        return f.read()


def _alarm_calls(tree):
    """All cloudwatch.Alarm(...) calls keyed by their alarm_name literal."""
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "Alarm":
            for kw in node.keywords:
                if kw.arg == "alarm_name" and isinstance(kw.value, ast.Constant):
                    out[kw.value.value] = node
    return out


def test_set_is_the_named_six_in_the_adr():
    """ADR-143 amendment 2026-12-13: the cap is the named six. Every name is written in the ADR's amendment."""
    assert len(PAGED_P1_SET) == 6, "ADR-143: the paged set is the named six — amend the ADR before changing it"
    with open(os.path.join(os.path.dirname(__file__), "..", "docs", "DECISIONS.md"), encoding="utf-8") as f:
        adr = f.read()
    start = adr.index("## ADR-143:")
    section = adr[start : adr.index("\n## ADR-144:", start)]
    assert "Amendment 2026-12-13 (#6654)" in section
    for name in PAGED_P1_SET:
        assert f"`{name}`" in section, f"{name} is paged but not named in ADR-143"


def test_core_stack_creates_dedicated_paging_topic():
    src = _src("core_stack.py")
    assert 'topic_name="life-platform-paging"' in src, "ADR-143: CoreStack must create the dedicated paging topic"


def test_monitoring_paging_alarms_exist_with_adr_thresholds():
    tree = ast.parse(_src("monitoring_stack.py"))
    alarms = _alarm_calls(tree)
    for name in ("paging-budget-tier-3", "paging-pipeline-dead"):
        assert name in alarms, f"ADR-143 paged alarm missing from monitoring_stack: {name}"
    tier3 = next(kw.value.value for kw in alarms["paging-budget-tier-3"].keywords if kw.arg == "threshold")
    assert tier3 == 3, "paging-budget-tier-3 must fire at the ADR-063 HARD cutoff (tier 3), not tier 2"
    dead = next(kw.value.value for kw in alarms["paging-pipeline-dead"].keywords if kw.arg == "threshold")
    assert dead >= 8, "paging-pipeline-dead pages on the total-failure class (>=8 stale sources), not one flaky source"


def test_monitoring_paging_alarms_route_to_paging_topic():
    src = _src("monitoring_stack.py")
    assert 'sns.Topic.from_topic_arn(self, "PagingTopic", PAGING_TOPIC_ARN)' in src
    for var in ("paging_budget_tier3", "paging_pipeline_dead"):
        assert re.search(rf"{var}\.add_alarm_action\(cw_actions\.SnsAction\(paging\)\)", src), f"{var} must route to the paging topic"
    # The dedicated-topic rule: no paging alarm may ride the alerts topic.
    assert "life-platform-paging" in src or "PAGING_TOPIC_ARN" in src


def test_operational_canary_outage_legs_page():
    src = _src("operational_stack.py")
    tree = ast.parse(src)
    paged, unpaged = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_canary_alarm":
            aname = node.args[1].value
            flags = {kw.arg: getattr(kw.value, "value", None) for kw in node.keywords}
            (paged if flags.get("page") else unpaged).add(aname)
    assert {
        "life-platform-canary-ddb-failure",
        "life-platform-canary-s3-failure",
    } <= paged, "the two outage canary legs must page (ADR-143)"
    assert "life-platform-canary-mcp-failure" in unpaged, "MCP canary is not a reader outage — digest only"
    # The helper must actually honour the flag with the paging topic.
    assert re.search(r"if page:\s*\n\s*a\.add_alarm_action\(cw_actions\.SnsAction\(local_paging_topic\)\)", src)


def test_paged_set_matches_wired_reality():
    """The registry above == every alarm the platform model traces to the paging topic, in any stack."""
    import sys

    scripts = os.path.join(os.path.dirname(__file__), "..", "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import platform_model_alarms as pma

    wired = {name for name, rec in pma.extract_alarms().items() if "paging" in rec["routing"].split("+")}
    assert wired == PAGED_P1_SET, f"paged wiring drifted from the ADR-143 registry: {wired ^ PAGED_P1_SET}"


def test_the_alert_digest_sender_pages_its_own_failure():
    """#6654: both sender alarms carry the paging action on a variable bound to the _alarm result."""
    src = _src("monitoring_stack.py")
    for var, name in (
        ("alert_digest_errors", "life-platform-alert-digest-errors"),
        ("alert_digest_queue_age", "life-platform-alert-digest-queue-age"),
    ):
        assert re.search(rf'{var} = _alarm\(\s*"\w+",\s*"{name}"', src), f"{name} must be bound to {var}"
        assert f"{var}.add_alarm_action(cw_actions.SnsAction(paging))" in src, f"{name} must page (ADR-143 amendment 2026-12-13)"


def test_the_paging_topic_has_an_email_subscription():
    """#6654: SMS measured 0 delivered on 2026-12-13; the page is an SNS email subscription in CoreStack."""
    tree = ast.parse(_src("core_stack.py"))
    subs = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "add_subscription"
        and isinstance(node.func.value, ast.Attribute)
        and node.func.value.attr == "paging_topic"
    ]
    assert len(subs) == 1, "CoreStack must subscribe exactly one endpoint to the paging topic in CDK"
    inner = subs[0].args[0]
    assert isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) and inner.func.attr == "EmailSubscription"
    assert isinstance(inner.args[0], ast.Name) and inner.args[0].id == "budget_email", "reuse the ops address, not a second literal"


def test_wire_script_reads_securestring_never_a_literal_number():
    path = os.path.join(_DEPLOY, "wire_paging_phone.sh")
    assert os.path.exists(path), "deploy/wire_paging_phone.sh is the sanctioned subscription path (ADR-143)"
    with open(path) as f:
        script = f.read()
    assert "/life-platform/paging-phone" in script and "--with-decryption" in script
    assert "life-platform-paging" in script
    assert not re.search(r"\+1\d{7,}", script), "a literal phone number must never enter the repo"
