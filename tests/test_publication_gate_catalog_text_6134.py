"""tests/test_publication_gate_catalog_text_6134.py — a committed public catalog sentence is not withheld text (#6134).

The wire half of the publication gate blanked `challenges[id=log-every-meal-30].one_liner` because a withheld coach
call shares a six-word run with it. The fix exempts ONLY a byte-exact value of a committed, bundled public catalog
(web/committed_public_text.py). Positive cases prove the public sentence is served; adversarial cases prove nothing
else passes: the withheld words, near-copies, fragments, containing strings, a drifted runtime copy, a missing
bundle, and a withheld row's own text at the read gate. The withheld sentence used here is synthetic.
"""

from __future__ import annotations

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
sys.path.insert(0, os.path.join(ROOT, "deploy"))

from web import (
    committed_public_text as CPT,  # noqa: E402
    narrative_publication as NPub,  # noqa: E402
    publication_snapshot as PS,  # noqa: E402
)

with open(os.path.join(ROOT, "config", "challenges_catalog.json"), encoding="utf-8") as _fh:
    _CATALOG = json.load(_fh)
ONE_LINER = next(c["one_liner"] for c in _CATALOG["challenges"] if c["id"] == "log-every-meal-30")
# A synthetic withheld coach call that echoes the catalog sentence: shares six-word runs with it (the live shape).
WITHHELD = "Coach call: you will log every meal in MacroFactor for 30 straight days and hold the deficit"


@pytest.fixture(autouse=True)
def _seeded(monkeypatch):
    monkeypatch.setattr(PS, "complete", lambda: (frozenset(), frozenset()))
    NPub.reset_taint()
    CPT.reset()
    NPub._taint_text(WITHHELD)
    yield
    NPub.reset_taint()
    CPT.reset()


def test_the_live_shape_reproduces_without_the_exemption(monkeypatch):
    """Control: with the hook off, the committed one-liner IS blanked — the defect this issue is about."""
    monkeypatch.setattr(CPT, "is_committed_public", lambda _t: False)
    assert NPub.is_tainted(ONE_LINER)
    assert NPub.scrub_payload({"one_liner": ONE_LINER}) == {"one_liner": ""}


def test_the_committed_catalog_sentence_is_served():
    assert ONE_LINER == "Log every meal in MacroFactor for 30 straight days"
    assert not NPub.is_tainted(ONE_LINER)
    assert NPub.scrub_payload({"challenges": [{"id": "log-every-meal-30", "one_liner": ONE_LINER}]}) == {
        "challenges": [{"id": "log-every-meal-30", "one_liner": ONE_LINER}]
    }


@pytest.mark.parametrize(
    "text",
    [
        WITHHELD,  # the withheld call's own words
        ONE_LINER + " today",  # a longer string carrying the sentence
        "Coach: " + ONE_LINER,  # the sentence inside other words
        ONE_LINER.lower(),  # a case change is not the committed bytes
        ONE_LINER + ".",  # one character added
        "log every meal in MacroFactor for 30 straight",  # a fragment: still a six-word run
        "You will log every meal in MacroFactor for 30 straight days, as the coach called it",
    ],
)
def test_nothing_but_the_exact_committed_sentence_passes(text):
    assert NPub.is_tainted(text), text
    assert NPub.scrub_payload({"line": text}) == {"line": ""}


def test_a_drifted_runtime_copy_is_not_exempt():
    """The route serves the S3 copy; if it drifts from the committed bundle, its sentence is matched as before."""
    drifted = ONE_LINER.replace("30", "31")
    assert NPub.is_tainted(drifted)


def test_a_missing_bundled_catalog_means_no_exemption(tmp_path, monkeypatch):
    monkeypatch.setattr(CPT.repo_config, "config_dir", lambda: str(tmp_path))
    CPT.reset()
    assert not CPT.is_committed_public(ONE_LINER)
    assert NPub.is_tainted(ONE_LINER), "no committed file, no exemption: the gate fails closed"


def test_a_withheld_rows_own_text_is_still_emptied_at_the_read_gate():
    """The exemption reaches only the wire match. A withheld graded row whose words equal a catalog sentence is
    still withheld where it is read (no provenance record -> withheld, fail closed)."""
    row = {"pk": "COACH#sleep_coach", "sk": "PREDICTION#2026-11-01#synthetic", "claim": ONE_LINER, "status": "open"}
    gated = NPub.gate_item(row, strict=True)
    assert gated.get("claim") == "", gated
    assert gated.get(NPub.PUBLICATION_KEY, {}).get("state") == "withheld"


def test_the_committed_catalog_list_is_pinned_and_bundled():
    """Adding a catalog to the exemption is a reviewed code change; each listed catalog ships in the bundle."""
    import build_bundle  # noqa: PLC0415

    assert CPT.COMMITTED_PUBLIC_CATALOGS == (("challenges_catalog.json", "challenges"),)
    bundled = build_bundle.bundled_extra_paths()
    for name, _key in CPT.COMMITTED_PUBLIC_CATALOGS:
        assert f"config/{name}" in bundled
        with (
            open(os.path.join(ROOT, "config", name), encoding="utf-8") as a,
            open(os.path.join(ROOT, "site", "config", name), encoding="utf-8") as b,
        ):
            assert a.read() == b.read(), f"{name}: the committed copy and the public site copy differ"
