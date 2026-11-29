"""tests/test_voice_fidelity_disclosure_5521.py — the voice-fidelity method note states the served roster and chance (#5521).

The disclosure hard-coded "8 coaches" and "Chance accuracy at an 8-coach roster is 12.5%" while the same payload served
`candidate_pool_size` 7 and `chance_accuracy_pct` 14.3. The note now reads both from the scoreboard the harness computed
(voice_fidelity_core.score_run), says the figure is an upper bound (older judgments were made against a larger roster,
where chance was lower), and drops the chance sentence when no pool size is served.
"""

from __future__ import annotations

import json
import os
import sys

os.environ.setdefault("AWS_ACCESS_KEY_ID", "FAKE")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "FAKE")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
os.environ.setdefault("S3_BUCKET", "test-bucket")
os.environ.setdefault("TABLE_NAME", "life-platform-test")
os.environ.setdefault("USER_ID", "matthew")

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO)
sys.path.insert(0, os.path.join(_REPO, "lambdas"))
sys.path.insert(0, os.path.join(_REPO, "tests"))

from ai import voice_fidelity_core as vfc  # noqa: E402
from fakes import FakeDdbTable  # noqa: E402
from web import (
    site_api_coach as coach_api,  # noqa: E402
    site_api_coach_ledger as ledger,  # noqa: E402
)


def _served(monkeypatch, **board):
    item = {"pk": "VOICEFIDELITY#scoreboard", "sk": "latest", "n": 56, "correct": 35, "accuracy_pct": 62.5, **board}
    monkeypatch.setattr(coach_api, "table", FakeDdbTable(store_items=[item]))
    resp = coach_api.handle_voice_fidelity({"queryStringParameters": None})
    assert resp["statusCode"] == 200, resp
    return json.loads(resp["body"])


def test_the_note_states_the_served_roster_and_chance(monkeypatch):
    k = 7
    chance = vfc.score_run([], candidate_pool_size=k)["chance_accuracy_pct"]  # the canonical calculation
    body = _served(monkeypatch, candidate_pool_size=k, chance_accuracy_pct=chance)
    note = body["disclosure"]
    assert body["chance_accuracy_pct"] == chance == 14.3
    assert f"the {k} coaches on the current roster" in note
    assert f"Chance accuracy with {k} coaches is {chance:g}% (one in {k})" in note
    assert "upper bound" in note
    assert "8 coaches" not in note and "12.5" not in note


def test_the_note_follows_a_roster_change(monkeypatch):
    note = _served(monkeypatch, candidate_pool_size=5, chance_accuracy_pct=20.0)["disclosure"]
    assert "the 5 coaches on the current roster" in note and "is 20% (one in 5)" in note


def test_no_pool_size_means_no_chance_claim(monkeypatch):
    note = _served(monkeypatch)["disclosure"]
    assert "Chance accuracy" not in note and "%" not in note
    assert "the coaches on the current roster" in note
    assert "never reset at a restart" in note


def test_no_roster_figure_is_typed_into_the_handler_source():
    import inspect

    src = inspect.getsource(ledger._voice_fidelity_disclosure) + inspect.getsource(ledger.handle_voice_fidelity)
    for literal in ("12.5", "8 coaches", "8-coach", "14.3", "7 coaches"):
        assert literal not in src, literal
