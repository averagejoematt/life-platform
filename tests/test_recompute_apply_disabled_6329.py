"""tests/test_recompute_apply_disabled_6329.py — the private character recompute cannot write history at rest (#6329).

The replay depends on stored map key order, so a phased or resumed apply cannot reproduce its approved plan, and a
rolled-back plan cannot be re-applied (#6329). Owner, 2026-11-30: disable the unsafe apply/resume path before at rest;
preserve the data and the legitimate recovery mechanisms. These tests hold both halves: --apply refuses before any
store is opened, and --rollback still reaches the rollback routine.
"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))

import recompute_character_private as T  # noqa: E402
import recompute_character_private_apply as A  # noqa: E402  (main() imports it by this name)


def _no_store(*_a, **_k):
    raise AssertionError("a store was opened: the disabled apply must refuse before any read or write")


def test_apply_and_resume_refuse_before_touching_any_store(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(T, "APPLY_DISABLED", True)  # the switch is lifted for the approved apply; the refusal stays proven
    monkeypatch.setattr(T, "live_store", _no_store)
    for extra in ([], ["--phase", "receipts"], ["--from-date", "2026-10-01", "--limit", "5"]):
        rc = T.main(["--out", str(tmp_path), "--apply", "--plan-in", str(tmp_path / "plan.json"), "--approved-plan-id", "x", *extra])
        assert rc == 6, extra
    assert "#6329" in capsys.readouterr().err


def test_rollback_is_still_available(tmp_path, monkeypatch):
    seen = {}

    def _rollback(store, export, apply):
        seen.update(export=export, apply=apply)
        return {"refused": [], "verified": {"mismatches": []}}

    monkeypatch.setattr(T, "live_store", lambda **_k: object())
    monkeypatch.setattr(A, "rollback", _rollback)
    rc = T.main(["--out", str(tmp_path), "--rollback", str(tmp_path / "export.json"), "--apply"])
    assert rc == 0 and seen == {"export": str(tmp_path / "export.json"), "apply": True}
