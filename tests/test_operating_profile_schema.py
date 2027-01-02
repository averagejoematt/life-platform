"""#6748 — what the operating-profile parameter may say (`ai.operating_profile.validate`).

A document that fails validation is never half-applied: the reader logs it as unreadable and
answers with the default profile. These tests pin what is refused:

  * the master switches take `on` / `off` only;
  * `exceptions` may name only the keys the catalogue allows (the Chronicle) — there is no way
    to write a second, unlisted exception;
  * `revert` is required whenever `until` is set, and carries no history fields of its own;
  * a mode must be one the key's catalogue row lists; `coach_narratives` must say since when and
    what it was before;
  * every change says who, why, when and when it is reviewed.

And what the catalogue itself must satisfy, since the parameter is validated against it.
"""

from __future__ import annotations

import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lambdas"))

from ai import (  # noqa: E402
    operating_profile as op,
    operating_profile_catalogue as cat,
)

VALID = {
    "v": 1,
    "profile": "BALANCED",
    "scheduled_ai_except_extractors": "on",
    "on_demand_ai": "on",
    "exceptions": [],
    "modes": {
        "coach_narratives": {"mode": "off", "since": "2026-03-02", "prev": "weekly"},
        "coach_daily_reaction": {"mode": "off"},
    },
    "until": "2026-04-01T08:00:00Z",
    "revert": {"profile": "BALANCED", "modes": {}},
    "change": {"who": "owner", "why": "a planned pause", "made_at": "2026-03-01T18:00:00Z", "review_on": "2026-04-01"},
}


def _with(path, value):
    """VALID with one nested field replaced (`...` deletes it)."""
    doc = copy.deepcopy(VALID)
    node = doc
    for part in path[:-1]:
        node = node[part]
    if value is ...:
        del node[path[-1]]
    else:
        node[path[-1]] = value
    return doc


def test_the_example_document_is_valid():
    assert op.validate(VALID) == []
    minimal = {"v": 1, "profile": "FULL", "change": VALID["change"]}
    assert op.validate(minimal) == []


#: (what is wrong, the document, a fragment the error must contain)
REFUSED = [
    ("not an object", [], "JSON object"),
    ("a version this reader does not know", _with(("v",), 2), "v must be"),
    ("no version", _with(("v",), ...), "v must be"),
    ("an unknown profile", _with(("profile",), "THRIFTY"), "profile must be one of"),
    ("a profile that is not a string", _with(("profile",), ["FULL"]), "profile must be one of"),
    ("a master that is not on/off", _with(("scheduled_ai_except_extractors",), "paused"), "scheduled_ai_except_extractors must be one of"),
    ("the retired switch name", {**VALID, "scheduled_ai": "off"}, "unknown fields"),
    ("an emergency switch that is not on/off", {**VALID, "all_ai": "stop"}, "all_ai must be one of"),
    ("a misspelt emergency switch", {**VALID, "all_AI": "off"}, "unknown fields"),
    ("a boolean master", _with(("on_demand_ai",), False), "on_demand_ai must be one of"),
    ("an exception the catalogue does not allow", _with(("exceptions",), ["coach_narratives"]), "exceptions may only name"),
    ("an allowed exception beside a disallowed one", _with(("exceptions",), ["chronicle", "observatory"]), "exceptions may only name"),
    ("exceptions that are not a list", _with(("exceptions",), "chronicle"), "exceptions may only name"),
    ("a mode for an unknown key", _with(("modes", "coach_sermons"), {"mode": "off"}), "unknown key"),
    ("a mode the key does not have", _with(("modes", "coach_daily_reaction"), {"mode": "weekly"}), "is not one of"),
    ("a bare-string mode", _with(("modes", "coach_daily_reaction"), "off"), "must be an object with a mode"),
    ("a mode that is not a string", _with(("modes", "coach_daily_reaction"), {"mode": ["off"]}), "is not one of"),
    ("narratives with no history", _with(("modes", "coach_narratives"), {"mode": "off"}), "since and prev are required"),
    ("since without prev", _with(("modes", "coach_narratives"), {"mode": "off", "since": "2026-03-02"}), "come together"),
    ("a since that is not a day", _with(("modes", "coach_narratives", "since"), "March"), "YYYY-MM-DD"),
    ("a prev the key does not have", _with(("modes", "coach_narratives", "prev"), "daily"), "prev 'daily' is not one of"),
    ("an unexpected mode field", _with(("modes", "coach_daily_reaction"), {"mode": "off", "until": "x"}), "unexpected fields"),
    ("a since later than until", _with(("modes", "coach_narratives", "since"), "2026-04-02"), "since is after until"),
    ("a profile that slows the narratives, undated", _with(("modes",), {}), "must say since when"),
    ("a switch whose change is not dated", _with(("change", "made_at"), "yesterday"), "change.made_at must be an ISO-8601 instant"),
    ("a switch day that is not a day", {**VALID, "switches_since": "March"}, "switches_since must be a YYYY-MM-DD day"),
    ("a since in another ISO spelling", _with(("modes", "coach_narratives", "since"), "20260302"), "YYYY-MM-DD"),
    ("until with no revert", _with(("revert",), None), "revert is required when until is set"),
    ("an until with no offset", _with(("until",), "2026-04-01T08:00:00"), "ISO-8601 instant"),
    ("an until that is only a day", _with(("until",), "2026-04-01"), "ISO-8601 instant"),
    ("a revert with an unknown profile", _with(("revert", "profile"), "THRIFTY"), "revert.profile must be one of"),
    ("a revert with its own expiry", _with(("revert", "until"), "2026-05-01T08:00:00Z"), "revert: unexpected fields"),
    (
        "a revert mode carrying history",
        _with(("revert", "modes"), {"coach_narratives": {"mode": "full", "since": "2026-04-01", "prev": "off"}}),
        "unexpected fields",
    ),
    ("a revert with a disallowed exception", _with(("revert", "exceptions"), ["reader_ask"]), "revert.exceptions may only name"),
    ("no change record", _with(("change",), ...), "change is required"),
    ("a change with no reason", _with(("change", "why"), ""), "change is missing"),
    ("a change with no review date", _with(("change", "review_on"), ...), "change is missing"),
    ("an unknown top-level field", {**VALID, "sprint": {}}, "unknown fields"),
]


@pytest.mark.parametrize("what,doc,fragment", REFUSED, ids=[r[0] for r in REFUSED])
def test_refused(what, doc, fragment):
    errors = op.validate(doc)
    assert errors, f"{what}: accepted"
    assert any(fragment in e for e in errors), (what, errors)


def test_the_only_nameable_exception_is_the_chronicle():
    assert cat.EXCEPTION_KEYS == ("chronicle",)
    assert op.validate(_with(("exceptions",), ["chronicle"])) == []
    for key in cat.KEYS:
        if key not in cat.EXCEPTION_KEYS:
            assert op.validate(_with(("exceptions",), [key])), f"{key} was accepted as an exception"


def test_every_profile_supplies_a_valid_mode_for_every_key():
    assert sorted(cat.PROFILES) == ["BALANCED", "FULL", "LEAN", "PRESERVATION", "PRESERVATION_KEEP_CHRONICLE"]
    for name, profile in cat.PROFILES.items():
        assert set(profile.modes) == set(cat.KEYS), name
        for key, mode in profile.modes.items():
            assert mode in cat.KEYS[key].modes, (name, key, mode)
        assert profile.scheduled_ai_except_extractors in cat.MASTER_VALUES and profile.on_demand_ai in cat.MASTER_VALUES, name
        assert set(profile.exceptions) <= set(cat.EXCEPTION_KEYS), name
        dated = {cat.COACH_NARRATIVES: {"mode": profile.modes[cat.COACH_NARRATIVES], "since": "2026-03-02", "prev": "full"}}
        assert op.validate({"v": 1, "profile": name, "modes": dated, "change": VALID["change"]}) == [], name


def test_full_runs_everything_and_is_the_default():
    full = cat.PROFILES[cat.DEFAULT_PROFILE]
    assert cat.DEFAULT_PROFILE == "FULL"
    assert (full.scheduled_ai_except_extractors, full.on_demand_ai, full.exceptions) == ("on", "on", ())
    for key, mode in full.modes.items():
        assert mode == ("full" if key == cat.COACH_NARRATIVES else "on"), key


def test_keep_chronicle_is_preservation_plus_the_one_named_exception():
    plain, kept = cat.PROFILES["PRESERVATION"], cat.PROFILES["PRESERVATION_KEEP_CHRONICLE"]
    assert plain.scheduled_ai_except_extractors == kept.scheduled_ai_except_extractors == "off"
    assert plain.on_demand_ai == kept.on_demand_ai
    assert plain.exceptions == () and kept.exceptions == ("chronicle",)
    differing = {key for key in cat.KEYS if plain.modes[key] != kept.modes[key]}
    assert differing == {"chronicle"}
    assert (plain.modes["chronicle"], kept.modes["chronicle"]) == ("off", "on")


def test_each_key_row_is_well_formed():
    for name, key in cat.KEYS.items():
        assert key.modes, name
        assert "off" in key.modes and key.modes["off"] == frozenset(), f"{name}: off must stop every trigger"
        for mode, triggers in key.modes.items():
            assert triggers <= set(cat.DECIDED_TRIGGERS), (name, mode)
        assert len(key.stale) >= 8, f"{name}: say what goes stale"
    assert set(cat.STANDING_EXCEPTIONS) <= set(cat.KEYS) and not set(cat.STANDING_EXCEPTIONS) & set(cat.EXCEPTION_KEYS)
    assert set(cat.STOPPED_ONLY_BY_ALL_AI) <= set(cat.KEYS) and set(cat.EXCEPTION_KEYS) <= set(cat.KEYS)
    assert not set(cat.STOPPED_ONLY_BY_ALL_AI) & set(cat.EXCEPTION_KEYS)
    # the narrative table and the key's modes are one vocabulary
    assert set(cat.NARRATIVE_MODES) == set(cat.KEYS[cat.COACH_NARRATIVES].modes)
    assert [k for k, v in cat.KEYS.items() if v.history] == [cat.COACH_NARRATIVES]
    for mode, row in cat.NARRATIVE_MODES.items():
        runs_on_schedule = cat.SCHEDULED in cat.KEYS[cat.COACH_NARRATIVES].modes[mode]
        assert bool(row.weekdays) is runs_on_schedule, f"{mode}: weekdays and the scheduled trigger disagree"
        assert row.paused is not runs_on_schedule, mode
        assert row.reads_weekly_brief is row.paused, mode
