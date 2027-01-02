"""#6748 — the operating profile's default is today's behaviour.

With `/life-platform/operating-profile` absent (the state it ships in), unreadable, or holding
anything that fails validation, the reader answers with the FULL profile and every existing
predicate answers exactly as it does without the reader:

  * the reader itself: every key may run under both triggers, both masters on, no exception,
    coach narratives `full` on every day of 2026–2027;
  * the cadence predicates (`coach.narrative_cadence`): Monday and Thursday, never retired;
  * the narrative stop (`coach.narrative_stop.repointed`): False;
  * the budget ladder (`ai.budget_guard.allow`): `tier < cutoff` for every feature at every
    tier, and the fail-closed set denied while the tier is unreadable.

Each is checked under every parameter state below, so the file stays the identity proof when
later changes wire callers to the reader: a caller that changes an answer while the parameter
is absent fails here.

No clock is read: the day ranges are fixed and no document here carries an expiry.
"""

from __future__ import annotations

import ast
import copy
import json
import logging
import os
import random
import subprocess
import sys
import types
from datetime import date, datetime, timedelta, timezone

import pytest
from botocore.exceptions import ClientError

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lambdas"))

from ai import (  # noqa: E402
    budget_guard,
    operating_profile as op,
    operating_profile_catalogue as cat,
)
from coach import narrative_cadence, narrative_stop  # noqa: E402

_FULL_DOCUMENT = {
    "v": 1,
    "profile": "FULL",
    "all_ai": "on",
    "scheduled_ai_except_extractors": "on",
    "on_demand_ai": "on",
    "exceptions": [],
    "modes": {"coach_narratives": {"mode": "full", "since": "2026-01-01", "prev": "full"}},
    "until": None,
    "revert": None,
    "change": {"who": "owner", "why": "starting state", "made_at": "2026-01-01T20:00:00Z", "review_on": "2026-02-01"},
}


def _client_error(code):
    return ClientError({"Error": {"Code": code, "Message": code}}, "GetParameter")


def _raises(exc):
    def get_parameter(**_):
        raise exc

    return get_parameter


def _returns(value):
    return lambda **_: {"Parameter": {"Value": value}}


#: state name → (get_parameter stub, the log token expected, whether a document is in force)
PARAMETER_STATES = {
    "absent": (_raises(_client_error("ParameterNotFound")), op.ABSENT_MARKER, False),
    "access_denied": (_raises(_client_error("AccessDeniedException")), op.UNREADABLE_MARKER, False),
    "ssm_outage": (_raises(RuntimeError("endpoint unreachable")), op.UNREADABLE_MARKER, False),
    "not_json": (_returns("FULL"), op.UNREADABLE_MARKER, False),
    "json_but_not_an_object": (_returns("[]"), op.UNREADABLE_MARKER, False),
    "missing_fields": (_returns('{"v": 1}'), op.UNREADABLE_MARKER, False),
    "wrong_types": (_returns('{"v": 1, "profile": [], "modes": [], "change": 3}'), op.UNREADABLE_MARKER, False),
    "unknown_mode": (
        _returns(
            json.dumps({**_FULL_DOCUMENT, "modes": {"coach_narratives": {"mode": "sometimes", "since": "2026-01-01", "prev": "full"}}})
        ),
        op.UNREADABLE_MARKER,
        False,
    ),
    "explicit_full": (_returns(json.dumps(_FULL_DOCUMENT)), "", True),
}


class _FakeSsm:
    def __init__(self, get_parameter):
        self._get = get_parameter
        self.reads = 0

    def get_parameter(self, **kwargs):
        self.reads += 1
        assert kwargs == {"Name": op.PARAMETER}
        return self._get(**kwargs)


def _fresh_cache(monkeypatch):
    """The cache as a new process has it."""
    monkeypatch.setattr(op, "_cache", {"doc": None, "read_at": 0.0, "ts": 0.0, "reason": ""})


@pytest.fixture(params=sorted(PARAMETER_STATES))
def parameter_state(request, monkeypatch):
    stub, token, has_document = PARAMETER_STATES[request.param]
    fake = _FakeSsm(stub)
    monkeypatch.setattr(op, "_client", lambda: fake)
    _fresh_cache(monkeypatch)
    return request.param, fake, token, has_document


def _days():
    day = date(2026, 1, 1)
    while day <= date(2027, 12, 31):
        yield day
        day += timedelta(days=1)


def test_the_reader_answers_full(parameter_state, caplog):
    name, fake, token, has_document = parameter_state
    with caplog.at_level(logging.INFO, logger=op.logger.name):
        state = op.state()
    assert (state.source == "parameter") is has_document, name
    default = op.DEFAULT
    assert (
        (state.profile, state.all_ai, state.scheduled_ai_except_extractors, state.on_demand_ai, state.exceptions)
        == (
            default.profile,
            default.all_ai,
            default.scheduled_ai_except_extractors,
            default.on_demand_ai,
            default.exceptions,
        )
        == ("FULL", "on", "on", "on", ())
    )
    for key in cat.KEYS:
        for trigger in cat.DECIDED_TRIGGERS:
            assert op.allowed(key, trigger) is True, (name, key, trigger)
        assert op.mode(key) == default.mode_on(key), (name, key)

    # one read per cache window, whatever the outcome
    assert fake.reads == 1, name
    text = caplog.text
    if token:
        assert token in text, (name, text)
    if token == op.UNREADABLE_MARKER:
        assert "reason=" in text and any(r.levelno == logging.ERROR for r in caplog.records), name
    else:
        assert op.UNREADABLE_MARKER not in text, (name, text)


def test_the_cadence_predicates_are_unchanged(parameter_state):
    name = parameter_state[0]
    assert narrative_cadence.RETIRED_ON is None
    assert narrative_cadence.NARRATIVE_WEEKDAYS == (0, 3) == cat.NARRATIVE_MODES[cat.FULL_MODE].weekdays
    n = 0
    for day in _days():
        expected = day.weekday() in (0, 3)  # Monday, Thursday
        assert narrative_cadence.is_narrative_day(day) is expected, (name, day)
        assert narrative_cadence.retired(day) is False, (name, day)
        in_force = op.narrative_mode(day)
        assert (in_force.weekdays, in_force.reads_weekly_brief, in_force.paused) == ((0, 3), False, False), (name, day)
        assert op.mode(cat.COACH_NARRATIVES, day) == cat.FULL_MODE, (name, day)
        n += 1
    assert n == 730
    assert narrative_cadence.max_gap_days() == 4


def test_the_narrative_stop_is_untouched(parameter_state):
    assert narrative_stop.repointed() is False, parameter_state[0]


def test_no_profile_and_no_narrative_mode_retires_anything(monkeypatch):
    """A pause is not the one-way stop: under every profile and every narrative mode, with the
    masters on or off, nothing is retired or repointed, and the reader has no route to an ask."""
    checked = 0
    for profile in cat.PROFILES:
        for narrative in cat.NARRATIVE_MODES:
            for master in cat.MASTER_VALUES:
                entry = {"mode": narrative, "since": "2026-01-01", "prev": "full"}
                doc = {**_FULL_DOCUMENT, "profile": profile, "scheduled_ai_except_extractors": master, "modes": {"coach_narratives": entry}}
                assert op.validate(doc) == []
                monkeypatch.setattr(op, "load", lambda doc=doc: doc)
                assert op.narrative_mode(date(2026, 6, 1)).paused is (master == "off" or narrative in ("consolidated", "on_demand", "off"))
                assert narrative_cadence.RETIRED_ON is None and not narrative_cadence.retired(date(2027, 12, 31))
                assert narrative_stop.repointed() is False, (profile, narrative, master)
                checked += 1
    assert checked == 50
    imported = set()
    for module in (op, cat):
        for node in ast.walk(ast.parse(open(module.__file__, encoding="utf-8").read())):
            if isinstance(node, ast.Import):
                imported |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported |= {f"{node.module}.{a.name}" for a in node.names}
    repo_imports = {name for name in imported if name.split(".")[0] in ("ai", "coach", "common", "deploy", "emails", "scripts")}
    assert repo_imports == {
        "ai.operating_profile_catalogue",
        "ai.budget_guard.BudgetExceeded",
        "common.pacific_time.PACIFIC",
        "common.pacific_time.parse_day_key",
        "common.pacific_time.parse_iso_utc",
    }, sorted(repo_imports)


def test_the_budget_ladder_is_unchanged(parameter_state, monkeypatch):
    name = parameter_state[0]
    features = sorted(budget_guard._FEATURE_CUTOFF) + ["a_feature_nobody_listed"]
    assert len(features) > 25, "the budget features were not found — vacuous"
    monkeypatch.setitem(budget_guard._cache, "readable", True)
    for tier in (0, 1, 2, 3):
        monkeypatch.setattr(budget_guard, "current_tier", lambda tier=tier: tier)
        for feature in features:
            expected = tier < budget_guard._FEATURE_CUTOFF.get(feature, 3)
            assert budget_guard.allow(feature) is expected, (name, feature, tier)
    # an unreadable tier still denies exactly the fail-closed set
    monkeypatch.setattr(budget_guard, "current_tier", lambda: 0)
    monkeypatch.setitem(budget_guard._cache, "readable", False)
    for feature in features:
        assert budget_guard.allow(feature) is (feature not in budget_guard.FAIL_CLOSED_FEATURES), (name, feature)


def test_importing_the_reader_reads_nothing():
    """The module builds no client and reads no parameter at import: only `load()` does. Run in a
    fresh interpreter whose boto3 refuses to build any client."""
    lambdas = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lambdas")
    code = (
        "import sys; sys.path.insert(0, sys.argv[1])\n"
        "import boto3\n"
        "def refuse(*a, **k): raise AssertionError('a client was built at import')\n"
        "boto3.client = boto3.resource = refuse\n"
        "from ai import operating_profile as op\n"
        "assert op._ssm is None and op._cache == {'doc': None, 'read_at': 0.0, 'ts': 0.0, 'reason': ''}\n"
        "assert op.DEFAULT.source == 'default' and op.DEFAULT.profile == 'FULL'\n"
    )
    env = {**os.environ, "AWS_CONFIG_FILE": os.devnull, "AWS_SHARED_CREDENTIALS_FILE": os.devnull, "AWS_DEFAULT_REGION": "us-west-2"}
    done = subprocess.run([sys.executable, "-c", code, lambdas], capture_output=True, text=True, env=env, timeout=120)
    assert done.returncode == 0, done.stderr


def test_a_cached_answer_is_not_re_read(monkeypatch):
    fake = _FakeSsm(_returns(json.dumps(_FULL_DOCUMENT)))
    monkeypatch.setattr(op, "_client", lambda: fake)
    _fresh_cache(monkeypatch)
    clock = {"now": 1_000_000.0}
    monkeypatch.setattr(op, "time", types.SimpleNamespace(time=lambda: clock["now"]))
    for _ in range(5):
        op.load()
    assert fake.reads == 1
    clock["now"] += op._CACHE_TTL_S + 1
    op.load()
    assert fake.reads == 2


# ── a read that fails after a good one ──────────────────────────────────────────────────
_STOP = {**_FULL_DOCUMENT, "all_ai": "off"}
_BAD_READS = {name: stub for name, (stub, token, _) in PARAMETER_STATES.items() if token == op.UNREADABLE_MARKER}
_BAD_READS["throttled"] = _raises(_client_error("ThrottlingException"))


class _Process:
    """One running process: a clock, and a parameter whose next answer the test sets."""

    def __init__(self, monkeypatch):
        self.now = 1_000_000.0
        self.fake = _FakeSsm(None)
        _fresh_cache(monkeypatch)
        monkeypatch.setattr(op, "_client", lambda: self.fake)
        monkeypatch.setattr(op, "time", types.SimpleNamespace(time=lambda: self.now))

    def read(self, stub, after=op._CACHE_TTL_S + 1):
        self.fake._get = stub
        self.now += after
        return op.state()


@pytest.mark.parametrize("bad", sorted(_BAD_READS))
def test_a_failed_or_invalid_read_keeps_an_emergency_stop(bad, monkeypatch, caplog):
    process = _Process(monkeypatch)
    assert process.read(_returns(json.dumps(_STOP))).all_ai == "off"
    for _ in range(3):  # however long it lasts
        caplog.clear()
        assert process.read(_BAD_READS[bad]).all_ai == "off"
        assert op.allowed("chronicle") is False and op.allowed("extractors") is False
        kept = [r for r in caplog.records if op.KEPT_MARKER in r.getMessage()]
        assert len(kept) == 1 and kept[0].levelno == logging.ERROR and op.UNREADABLE_MARKER in caplog.text
    assert process.fake.reads == 4, "a failed read is retried once a cache window, not on every call"


def test_a_recovered_read_replaces_the_kept_document(monkeypatch):
    process = _Process(monkeypatch)
    process.read(_returns(json.dumps(_STOP)))
    process.read(_BAD_READS["throttled"])
    assert process.read(_returns(json.dumps(_FULL_DOCUMENT))).all_ai == "on"
    assert process.read(_BAD_READS["throttled"]).all_ai == "on", "the newer document is the one kept"


def test_deleting_the_parameter_is_todays_behaviour_even_after_a_failed_read(monkeypatch):
    process = _Process(monkeypatch)
    process.read(_returns(json.dumps(_STOP)))
    assert process.read(_BAD_READS["ssm_outage"]).all_ai == "off"
    absent = PARAMETER_STATES["absent"][0]
    assert process.read(absent) is op.DEFAULT
    assert process.read(_BAD_READS["ssm_outage"]) is op.DEFAULT, "a deleted document does not come back"


def test_a_first_read_that_fails_is_the_default_and_is_retried_soon(monkeypatch):
    """The limit ADR-177 states: a new process has nothing to keep, so it runs until a read works."""
    process = _Process(monkeypatch)
    assert process.read(_BAD_READS["throttled"]) is op.DEFAULT
    assert process.read(_returns(json.dumps(_STOP)), after=op._COLD_RETRY_S - 1) is op.DEFAULT
    assert process.read(_returns(json.dumps(_STOP)), after=2).all_ai == "off"


# ── an emergency document with other faults ─────────────────────────────────────────────
_NOW = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)
_EMERGENCY = {
    "v": 1,
    "profile": "FULL",
    "all_ai": "off",
    "scheduled_ai_except_extractors": "on",
    "on_demand_ai": "on",
    "exceptions": [],
    "switches_since": "2026-03-08",
    "modes": {"coach_narratives": {"mode": "weekly", "since": "2026-03-02", "prev": "full"}, "chronicle": {"mode": "on"}},
    "until": "2026-04-01T08:00:00Z",
    "revert": {"profile": "FULL", "modes": {"chronicle": {"mode": "off"}}},
    "change": {"who": "owner", "why": "stop", "made_at": "2026-03-08T20:00:00Z", "review_on": "2026-04-01"},
}
_DROP = object()
_JUNK = (
    _DROP,
    None,
    "",
    "yesterday",
    "2026-03",
    "off",
    0,
    -1.5,
    True,
    [],
    ["x", 1],
    {},
    {"x": [None]},
    {"mode": "off", "since": "2099-01-01"},
)


def _paths(node, prefix=()):
    for name, value in node.items():
        yield prefix + (name,)
        if isinstance(value, dict):
            yield from _paths(value, prefix + (name,))


def _corrupt(doc, path, junk):
    doc = copy.deepcopy(doc)
    at = doc
    for step in path[:-1]:
        at = at.get(step) if isinstance(at, dict) else None
    if not isinstance(at, dict):
        return doc  # an earlier corruption already replaced the parent
    if junk is _DROP:
        at.pop(path[-1], None)
    else:
        at[path[-1]] = copy.deepcopy(junk)
    return doc


def _read_emergency(monkeypatch, doc):
    """What a NEW process does with this parameter body."""
    _fresh_cache(monkeypatch)
    monkeypatch.setattr(op, "_client", lambda: _FakeSsm(_returns(json.dumps(doc))))
    return op.state(now=_NOW)


def _assert_stopped(state, what, doc=_EMERGENCY):
    assert state.all_ai == "off", what
    assert op.still_running(state) == {cat.SCHEDULED: (), cat.ON_DEMAND: ()}, what
    assert op.narrative_mode_in(state).paused is True, what
    entry = (doc.get("modes") if isinstance(doc.get("modes"), dict) else {}).get("coach_narratives")
    if isinstance(entry, dict) and "off" in (entry.get("mode"), entry.get("prev")):
        return  # the document itself dates an earlier pause of the narratives: that is its history
    for past in ("2025-12-01", "2026-03-01", "2026-03-07"):
        assert op.narrative_mode_in(state, past).paused is False, (what, past)


def test_an_emergency_stop_applies_whatever_else_in_the_document_is_wrong(monkeypatch):
    """Every other field, at every depth, removed or replaced by junk: alone, then in random groups.
    The stop applies in a cold process, and no day before it is rewritten."""
    _assert_stopped(_read_emergency(monkeypatch, _EMERGENCY), "the document itself")
    fields = [path for path in _paths(_EMERGENCY) if path != ("all_ai",)]
    assert len(fields) > 20
    for path in fields:
        for junk in _JUNK:
            doc = _corrupt(_EMERGENCY, path, junk)
            _assert_stopped(_read_emergency(monkeypatch, doc), (path, junk), doc)
    rng = random.Random(6748)
    for _ in range(400):
        doc, picks = _EMERGENCY, [(rng.choice(fields), rng.choice(_JUNK)) for _ in range(rng.randint(2, 8))]
        for path, junk in picks:
            doc = _corrupt(doc, path, junk)
        _assert_stopped(_read_emergency(monkeypatch, {**doc, "sprint": 1}), picks, doc)
    _assert_stopped(_read_emergency(monkeypatch, {"all_ai": "off"}), "nothing but the switch")


def test_only_the_exact_switch_value_gets_that_treatment(monkeypatch):
    for value in ("OFF", "off ", False, 0, None, ["off"]):
        assert _read_emergency(monkeypatch, {"all_ai": value}) is op.DEFAULT, value
        assert op._cache["reason"] == "InvalidDocument"


@pytest.mark.parametrize(
    "broken",
    [
        {"until": "next week"},
        {"until": "2026-03-09"},
        {"revert": None},
        {"revert": {"profile": "THRIFTY"}},
        {"until": "2025-04-01T08:00:00Z"},  # the wrong year: before the stop was made
        {"change": {**_EMERGENCY["change"], "made_at": "today"}},  # nothing to compare `until` with
    ],
)
def test_an_expiry_that_cannot_be_trusted_never_ends_a_stop(broken, monkeypatch, caplog):
    _fresh_cache(monkeypatch)
    monkeypatch.setattr(op, "_client", lambda: _FakeSsm(_returns(json.dumps({**_EMERGENCY, **broken}))))
    with caplog.at_level(logging.ERROR, logger=op.logger.name):
        assert op.state(now=datetime(2030, 1, 1, tzinfo=timezone.utc)).all_ai == "off"
    assert op.STOP_FAULTS_MARKER in caplog.text and "until" in caplog.text


def test_a_sound_expiry_still_ends_a_stop_beside_another_fault(monkeypatch):
    _fresh_cache(monkeypatch)
    monkeypatch.setattr(op, "_client", lambda: _FakeSsm(_returns(json.dumps({**_EMERGENCY, "v": 9, "profile": "THRIFTY"}))))
    after = op.state(now=datetime(2026, 4, 5, tzinfo=timezone.utc))
    assert (after.source, after.all_ai, after.mode_on("chronicle")) == ("revert", "on", "off")
