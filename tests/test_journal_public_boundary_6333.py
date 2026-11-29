"""tests/test_journal_public_boundary_6333.py — the publication half of the journal / public boundary (#6333).

Owner ruling 2026-11-29 (strict separation): private journal mood, energy, stress, themes and other personal content
must not flow into any generation path whose output can be published. The source half (the daily brief builds no
public field from its journal-carrying TL;DR) is held end to end in ``tests/test_daily_brief_behavior.py``
(``TestJournalPublicBoundary6333``). This file holds the publication chokepoint, which every writer of the brief's
model-written public lines goes through (``content.public_claim_screen.screen_public_lines``):

* ``content.site_writer.write_public_stats`` -> generated/public_stats.json
* ``content.site_writer.write_pulse_json`` -> generated/pulse.json and the /api/pulse row
* ``web.site_stats_refresh_lambda`` -> the refresh that re-publishes the lines it finds in public_stats.json

A model-written line is published only with a ``common.narrative_provenance`` record that passes ``eligibility``
(known, naming no private family). No record means withheld. Synthetic sentinel values only.
"""

from __future__ import annotations

# premerge-gate: sweeps lambdas/ for every module that writes the public brief-line fields (#2372, #6333)
import ast
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))

from common import narrative_provenance as NP  # noqa: E402
from content import (
    public_claim_screen as PCS,  # noqa: E402
    site_writer,  # noqa: E402
)

SENTINEL = "zzsentinel-journal-theme-6333"
LINE = f"Steady day; {SENTINEL} came up again."
NARRATIVES = {"platform": LINE, "body": "Currently at 250.0 lbs."}
PUBLIC_FAMILY = next(f for f, c in NP.SOURCE_FAMILIES.items() if c == NP.PUBLIC)
PRIVATE_FAMILIES = ("journal", "notion", "journal_presence", "mood_read", "journal_analysis", "journal_quotes")


def _rec(*families):
    return NP.stamp(families, producer="test_6333")


class _S3:
    def __init__(self):
        self.puts = {}

    def put_object(self, **kw):
        self.puts[kw["Key"]] = kw["Body"]
        return {}

    def get_object(self, **kw):  # the writer's optional reads (chronicle headline etc.) find nothing
        raise KeyError(kw.get("Key"))


def _screen(provenance):
    return PCS.screen_public_lines(LINE, LINE, dict(NARRATIVES), data_day="2026-11-28", last_arrival_day=None, provenance=provenance)


@pytest.mark.parametrize(
    "provenance",
    [None, {}, {"v": 99, "families": [PUBLIC_FAMILY]}, _rec(), _rec("not_a_registered_family")]
    + [_rec(PUBLIC_FAMILY, f) for f in PRIVATE_FAMILIES],
    ids=["none", "empty", "malformed", "no-families", "unknown-family"] + [f"with-{f}" for f in PRIVATE_FAMILIES],
)
def test_a_model_line_without_an_eligible_record_is_withheld(provenance):
    hero, excerpt, narratives = _screen(provenance)
    assert hero is None and excerpt is None
    assert "platform" not in narratives and narratives["body"] == "Currently at 250.0 lbs."  # deterministic lines stay
    assert SENTINEL not in json.dumps([hero, excerpt, narratives])


def test_a_line_whose_record_names_only_public_families_reaches_the_claim_rules():
    hero, excerpt, narratives = _screen(_rec(PUBLIC_FAMILY))
    assert hero == LINE and excerpt == LINE and narratives["platform"] == LINE


def test_every_journal_grade_family_is_private_in_the_registry():
    """The gate is only as strong as the registry: the journal and everything derived from it is PRIVATE."""
    assert all(NP.classify(f) == NP.PRIVATE for f in PRIVATE_FAMILIES)


def test_public_stats_carries_no_model_line_without_provenance():
    s3 = _S3()
    assert site_writer.write_public_stats(
        s3,
        vitals={"weight_lbs": 250.0},
        journey={"current_weight_lbs": 250.0},
        training={},
        brief_excerpt=LINE,
        group_narratives=dict(NARRATIVES),
        elena_hero_line=LINE,
        elena_hero_line_as_of="2026-11-28",
        brief_data_day="2026-11-28",
    )
    body = s3.puts[site_writer.PUBLIC_STATS_KEY]
    body = body.decode() if isinstance(body, bytes) else body
    assert SENTINEL not in body
    out = json.loads(body)
    assert out["elena_hero_line"] is None and out["elena_hero_line_as_of"] is None and out["brief_excerpt"] is None
    assert out["group_narratives"] == {"body": "Currently at 250.0 lbs."}


def test_pulse_falls_back_to_its_metric_line_without_provenance():
    s3 = _S3()
    assert site_writer.write_pulse_json(s3, vitals={}, journey={}, training={}, brief_excerpt=LINE, brief_data_day="2026-11-28")
    body = s3.puts[site_writer.PULSE_KEY]
    body = body.decode() if isinstance(body, bytes) else body
    assert SENTINEL not in body
    narrative = json.loads(body)["pulse"]["narrative"]
    assert narrative and narrative != LINE  # the deterministic, metrics-only fallback


def test_must_fail_control_the_chokepoint(monkeypatch):
    """With the source rule disabled, the same sentinel reaches public_stats.json — so the tests above can fail."""
    monkeypatch.setattr(PCS.NP, "is_publishable", lambda _rec: True)
    s3 = _S3()
    site_writer.write_public_stats(
        s3, vitals={}, journey={}, training={}, brief_excerpt=LINE, elena_hero_line=LINE, brief_data_day="2026-11-28"
    )
    body = s3.puts[site_writer.PUBLIC_STATS_KEY]
    assert SENTINEL in (body.decode() if isinstance(body, bytes) else body)


def test_every_publisher_of_the_brief_lines_goes_through_the_chokepoint_and_none_asserts_provenance_it_lacks():
    """The set: each module that writes elena_hero_line / brief_excerpt to a public file calls screen_public_lines,
    and no call site hands it a record other than the writer's own ``ai_line_provenance`` argument (the refresh
    passes none at all: it cannot know what a preserved line was made from, so it withholds)."""
    publishers = {
        "lambdas/content/site_writer.py": 2,
        "lambdas/web/site_stats_refresh_lambda.py": 1,
    }
    for rel, n in publishers.items():
        tree = ast.parse(open(os.path.join(ROOT, rel), encoding="utf-8").read())
        calls = [c for c in ast.walk(tree) if isinstance(c, ast.Call) and getattr(c.func, "id", "") == "screen_public_lines"]
        assert len(calls) == n, (rel, len(calls))
        for c in calls:
            prov = [k for k in c.keywords if k.arg == "provenance"]
            if rel.endswith("site_stats_refresh_lambda.py"):
                assert not prov, "the refresh must not assert a provenance it cannot know"
            else:
                assert len(prov) == 1 and isinstance(prov[0].value, ast.Name) and prov[0].value.id == "ai_line_provenance"
    # and no other lambda module writes these public fields
    hits = []
    for base, _dirs, files in os.walk(os.path.join(ROOT, "lambdas")):
        for f in files:
            if f.endswith(".py"):
                path = os.path.join(base, f)
                src = open(path, encoding="utf-8").read()
                if '"elena_hero_line"' in src or "'elena_hero_line'" in src:
                    hits.append(os.path.relpath(path, ROOT))
    assert sorted(hits) == sorted([*publishers, "lambdas/content/public_claim_screen.py"]), hits  # + the chokepoint


def test_the_daily_brief_hands_the_writers_no_provenance():
    """The brief's only model-written candidate is the journal-carrying TL;DR: it passes no record, so even a
    regression that re-derived a public line from it would be withheld at the chokepoint."""
    src = open(os.path.join(ROOT, "lambdas/emails/daily_brief_lambda.py"), encoding="utf-8").read()
    assert "ai_line_provenance" not in src


def _untrusted_provenance_sites(tree, rel):
    """Every `ai_line_provenance=` keyword in `tree` whose value is not a code-authored record: a direct
    `<...>.stamp([...literal family names...], producer="...")` call. Anything else (a variable, a parsed model
    reply, a list built from data) is a provenance the code did not decide, so it is refused."""
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for kw in node.keywords:
            if kw.arg != "ai_line_provenance":
                continue
            v = kw.value
            ok = (
                isinstance(v, ast.Call)
                and getattr(v.func, "attr", getattr(v.func, "id", "")) == "stamp"
                and v.args
                and isinstance(v.args[0], (ast.List, ast.Tuple))
                and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in v.args[0].elts)
            )
            if not ok:
                bad.append(f"{rel}:{node.lineno}")
    return bad


def test_a_public_line_provenance_is_authored_by_code_never_asserted_by_the_model():
    """Owner ruling 2026-11-29: public-safe provenance must come from trusted code and authorized source metadata,
    not from the text's own generator. Every caller that hands the writers an `ai_line_provenance` must build it
    with narrative_provenance.stamp over family names written literally in code (today there are none)."""
    bad = []
    for base, _dirs, files in os.walk(os.path.join(ROOT, "lambdas")):
        for f in files:
            if f.endswith(".py"):
                path = os.path.join(base, f)
                bad += _untrusted_provenance_sites(ast.parse(open(path, encoding="utf-8").read()), os.path.relpath(path, ROOT))
    assert not bad, f"an ai_line_provenance not stamped from literal families in code: {bad}"
    # must-fail controls: a record taken from a model reply, or families built from data, are refused
    for src in (
        "write_public_stats(s3, ai_line_provenance=reply['provenance'])",
        "write_public_stats(s3, ai_line_provenance=NP.stamp(families_from_model, producer='x'))",
        "write_pulse_json(s3, ai_line_provenance={'v': 1, 'families': ['whoop']})",
    ):
        assert _untrusted_provenance_sites(ast.parse(src), "plant"), src
    assert not _untrusted_provenance_sites(ast.parse("write_public_stats(s3, ai_line_provenance=NP.stamp(['whoop'], producer='x'))"), "ok")
