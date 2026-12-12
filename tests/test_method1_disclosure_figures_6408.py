"""The method 1 disclosure figures command (#6408, owner decision 6, 2026-12-11).

``scripts/build_method1_disclosure_figures.py`` is run against a synthetic ledger shaped like the stored method 1 rows
(``COACH#<id>`` / ``PREDICTION#`` with ``status``, ``original_grade``, ``evaluation``, ``created_date``,
``outcome_date``, ``source``, ``phase``) and the forecast engine's ``FORECAST#`` rows. Every value here is synthetic.
The committed ``METHOD_1_FIGURES`` must have exactly the command's shape, which is exactly the reader's.
"""

from __future__ import annotations

import os
import sys

import pytest

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(_REPO, "scripts"), os.path.join(_REPO, "lambdas")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import build_method1_disclosure_figures as FIG  # noqa: E402
from common import prediction_publication as PP  # noqa: E402
from common.constants import EXPERIMENT_PHASE_CURRENT  # noqa: E402
from web import site_api_structured as PUB  # noqa: E402

GENESIS = "2026-01-05"
PRIVATE_MARK = "synthetic_private"


def _classify(pk, row):
    """Stands in for the publication registry: a row marked private is private, everything else public."""
    return (PP.PRIVATE, "test") if row.get(PRIVATE_MARK) else (PP.PUBLIC, "test")


def _row(pid, status, *, first=None, kind="directional", metric="recovery_score", figure=None, day="2026-01-10", **extra):
    row = {
        "pk": "COACH#sleep_coach",
        "sk": f"PREDICTION#{pid}",
        "prediction_id": pid,
        "status": status,
        "created_date": day,
        "outcome_date": "2026-01-20",
        "phase": EXPERIMENT_PHASE_CURRENT,
        "evaluation": {"type": kind, "metric": metric, **({"threshold": figure} if figure is not None else {})},
    }
    if first:
        row["original_grade"] = {"status": first}
    row.update(extra)
    return row


def _ledger():
    a = [
        # graded now, right; a number call repeating the engine's point for that day (within 0.15)
        _row("p1", "confirmed", kind="point", figure=60.1),
        # graded now, wrong; a number call that does NOT repeat (the engine said 60.0)
        _row("p2", "refuted", kind="point", figure=70.0),
        # graded now, right; a number call from a non-commentary source: not a commentary number call
        _row("p3", "confirmed", kind="point", figure=60.0, source="dispute_docket"),
        # first graded wrong, later removed from the graded set
        _row("p4", "excluded", first="refuted"),
        # first graded right, later removed
        _row("p5", "excluded", first="confirmed"),
        # first graded wrong, regraded right: ever graded, still graded, not removed
        _row("p6", "confirmed", first="refuted"),
        # never graded
        _row("p7", "pending"),
        # private: in no population
        _row("p8", "confirmed", **{PRIVATE_MARK: True}),
        # a wiped cycle's row: not visible, so not in the public record or the graded set
        _row("p9", "refuted", tombstone=True),
        # resolved before genesis: in the public record (ever graded) but not graded now
        _row("p10", "refuted", outcome_date="2025-12-20"),
    ]
    b = [_row("q1", "confirmed", kind="point", metric="sleep_duration_hours", figure=7.0, pk="COACH#physical_coach")]
    forecasts = [
        {"metric": "recovery_pct", "issued_date": "2026-01-10", "point": 60.0},
        {"metric": "sleep_hours", "issued_date": "2026-01-10", "point": 7.1},
        {"metric": "sleep_hours", "issued_date": "2026-01-11", "point": None},
    ]
    return {"COACH#sleep_coach": a, "COACH#physical_coach": b}, forecasts


def test_the_command_counts_each_population_on_a_synthetic_ledger():
    rows, forecasts = _ledger()
    got = FIG.compute(rows, forecasts, as_of="2026-02-01", genesis=GENESIS, classify=_classify)
    assert tuple(got) == FIG.KEYS
    # ever graded: p1 p2 p3 p4 p5 p6 p10 q1 (p7 never graded, p8 private, p9 not visible)
    assert got["ever_graded"] == 8
    assert (got["removed"], got["removed_wrong"], got["removed_right"]) == (2, 1, 1)
    # first grades right: p1 p3 p5 q1 -> 4 of 8
    assert got["first_pct"] == 50
    # graded now: p1 p2 p3 p6 q1 (p10 resolved before genesis); right: p1 p3 p6 q1
    assert (got["now_n"], got["now_pct"]) == (5, 80)
    # commentary number calls: p1 p2 q1 (p3 has a source); repeating the engine: p1 and q1
    assert (got["number_calls"], got["repeating_engine"]) == (3, 2)
    assert got["as_of"] == "2026-02-01"


def test_the_real_publication_rule_keeps_an_unreviewed_docket_bet_out():
    """With the real ``classify_call``, a dispute-docket bet is private (``unreviewed_bet``) and counts nowhere."""
    bet = _row("d1", "confirmed", source="dispute_docket")
    got = FIG.compute({"COACH#sleep_coach": [bet]}, [], as_of="2026-02-01", genesis=GENESIS)
    assert (got["ever_graded"], got["now_n"], got["first_pct"], got["now_pct"]) == (0, 0, None, None)


def test_the_command_emits_counts_and_percentages_only():
    rows, forecasts = _ledger()
    got = FIG.compute(rows, forecasts, as_of="2026-02-01", genesis=GENESIS, classify=_classify)
    for k, v in got.items():
        if k == "as_of":
            assert isinstance(v, str) and len(v) == 10
        else:
            assert isinstance(v, int) and not isinstance(v, bool) and v >= 0, f"{k} is not a count or a whole percentage"
    assert 0 <= got["first_pct"] <= 100 and 0 <= got["now_pct"] <= 100


def test_the_command_keys_are_the_reader_keys():
    assert FIG.KEYS == PUB._M1_KEYS


def test_the_committed_figures_have_the_command_shape():
    figs = PUB.METHOD_1_FIGURES
    if figs is None:
        pytest.skip("no figures committed")
    assert tuple(figs) == FIG.KEYS, "the committed literal is not the command's output shape"
    for k in FIG.KEYS:
        if k == "as_of":
            assert isinstance(figs[k], str) and len(figs[k]) == 10
        else:
            assert isinstance(figs[k], int) and not isinstance(figs[k], bool) and figs[k] >= 0
    assert figs["removed"] == figs["removed_wrong"] + figs["removed_right"], "a removed call was first graded right or wrong"
    assert figs["removed"] <= figs["ever_graded"] and figs["repeating_engine"] <= figs["number_calls"] <= figs["now_n"]
    assert PUB.method_1_block()["state"] == "ok"


def test_the_literal_round_trips_through_the_reader_module_text():
    src = "A = 1\nMETHOD_1_FIGURES = None\nB = 2\n"
    figs = {k: (f"2026-02-0{i}" if k == "as_of" else i) for i, k in enumerate(FIG.KEYS, 1)}
    out = FIG.replace_literal(src, figs)
    ns: dict = {}
    exec(out, ns)  # noqa: S102 - the text this test just built
    assert ns["METHOD_1_FIGURES"] == figs and ns["A"] == 1 and ns["B"] == 2
    again = FIG.replace_literal(out, {**figs, "now_n": 99})
    assert again.count("METHOD_1_FIGURES = ") == 1 and '"now_n": 99,' in again
    with pytest.raises(ValueError):
        FIG.replace_literal("A = 1\n", figs)
