"""tests/test_operating_profile_never_retires.py — a mode is reversible; the one-way stop is a different thing (#6748, #6395).

Whatever the operating profile holds, `narrative_cadence.RETIRED_ON` stays None, `retired()` and `repointed()` stay False,
and the one-time ask close-out still refuses to run. Nothing a mode reaches can set or call any of them.
"""

# premerge-gate: sweeps lambdas/ mcp/ scripts/ (rglob) for an import of the one-way ask close-out

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "lambdas", ROOT / "tests", ROOT / "deploy"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import close_coach_asks_6395 as closer  # noqa: E402
from ai import operating_profile_catalogue as cat  # noqa: E402
from coach import narrative_cadence, narrative_stop  # noqa: E402
from narrative_mode_fakes import Profile, document  # noqa: E402

DAY = "2026-12-10"


def test_no_mode_or_switch_retires_the_narratives_or_arms_the_close_out(monkeypatch):
    profile = Profile(monkeypatch)
    profile.set_day(DAY)
    docs = [None, *(document(m, since="2026-12-01") for m in cat.NARRATIVE_MODES)]
    docs += [document(since="2026-12-01", scheduled_ai_except_extractors="off"), document(since="2026-12-01", all_ai="off")]
    for doc in docs:
        profile.write(doc)
        assert narrative_cadence.RETIRED_ON is None
        assert narrative_cadence.retired(DAY) is False and narrative_stop.repointed() is False
        with pytest.raises(RuntimeError):  # it refuses before it reads: there is no table here
            closer.close_open_asks(None, ["sleep_coach"], DAY, apply=True, log=lambda *_a: None)


def test_nothing_deployed_or_scripted_imports_the_close_out():
    offenders = []
    for top in ("lambdas", "mcp", "scripts"):
        for path in sorted((ROOT / top).rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            if "close_coach_asks" not in source:
                continue
            for node in ast.walk(ast.parse(source)):
                names = [a.name for a in node.names] if isinstance(node, (ast.Import, ast.ImportFrom)) else []
                names += [node.module or ""] if isinstance(node, ast.ImportFrom) else []
                if any("close_coach_asks" in n for n in names):
                    offenders.append(str(path.relative_to(ROOT)))
    assert not offenders, offenders
