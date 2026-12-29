"""Mobility stays private, and never moves a strength number (owner direction, 2026-12-28)."""

# premerge-gate: a repo-shape sweep: only the mobility modules may name the owner-only partition

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lambdas"))

from experiment.phase_taxonomy import CROSS_PHASE, classify  # noqa: E402
from privacy.field_tiers import TIER_OWNER_ONLY, source_tier_of  # noqa: E402

PARTITION = "SOURCE#mobility"
MODULES = ("mobility_repo", "mobility_generator", "mobility_routine", "mobility_catalog", "mobility_inputs")
OWN = {f"lambdas/training/{m}.py" for m in MODULES} | {"mcp/tools_mobility.py", "mcp/mobility_context.py"}


def _python(*tops):
    for top in tops:
        for path in sorted((ROOT / top).rglob("*.py")):
            yield path.relative_to(ROOT).as_posix(), path.read_text(encoding="utf-8")


def test_the_partition_is_declared_owner_only_and_survives_a_restart():
    assert source_tier_of("mobility") == TIER_OWNER_ONLY
    assert classify("USER#matthew#SOURCE#mobility", "DATE#2026-12-30#DONE#aaaaaaaaaaaa") == CROSS_PHASE


def test_nothing_in_the_fleet_reads_the_partition_but_its_own_repository():
    """No reader means no public route, no strength metric, no session count and no activity total can see a row."""
    registers = {"lambdas/privacy/field_tiers.py", "lambdas/experiment/phase_taxonomy.py", "lambdas/ingestion/source_registry.py"}
    readers = {
        rel
        for rel, text in _python("lambdas")
        if rel not in OWN | registers and (PARTITION in text or re.search(r"\bmobility_(repo|generator|routine|catalog|inputs)\b", text))
    }
    assert readers <= {"lambdas/experiment/config_anchor_registry.py"}, readers


def test_no_public_route_can_be_steered_to_the_partition():
    """The site role may read any SOURCE# partition, so privacy rests on routes naming their own. A partition name comes
    from a literal, a registry, or the request. The first two are checked here for `mobility`. For the third: no web
    module may put a request value straight into a partition name or a source reader."""
    from ingestion.source_registry import SOURCE_REGISTRY

    assert "mobility" not in SOURCE_REGISTRY  # the freshness and status boards read every registered source
    not_a_source = {"lambdas/web/site_api_habits.py", "lambdas/web/site_api_training.py"}  # words for a habit and a Hevy block
    asked = r"(?:qs|q|query|params|body|event)(?:\.get\(|\[)"
    steered = re.compile(r"(?:SOURCE#|USER_PREFIX\})\{" + asked + r"|(?:_query_source|_latest_item|_latest_item_asof)\(\s*" + asked)
    for rel, text in _python("lambdas/web"):
        assert rel in not_a_source or not re.search(r"[\"']mobility[\"']", text), rel
        assert not steered.search(text), rel
        assert "SOURCE_TIERS" not in text and "SOURCE_CLASS" not in text, rel  # the two registries that do name it


def test_mobility_never_touches_the_strength_record():
    for rel, text in _python("lambdas/training", "mcp"):
        if rel in OWN:
            assert not re.search(r"SOURCE#hevy|ROUTINE#|hevy_write_client|routine_repo", text), rel
