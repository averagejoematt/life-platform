"""operating_profile.py — read the operating profile and answer "may this AI job run?" (#6748).

One SSM String parameter, `/life-platform/operating-profile`, states the mode of each AI
capability. Its vocabulary (keys, modes, profiles) is `ai/operating_profile_catalogue.py`.

    {"v": 1, "profile": "FULL", "all_ai": "on", "scheduled_ai_except_extractors": "on",
     "on_demand_ai": "on", "exceptions": [],
     "modes": {"coach_narratives": {"mode": "full", "since": "2027-01-01", "prev": "full"}},
     "until": null, "revert": null,
     "change": {"who": "owner", "why": "...", "made_at": "2027-01-01T20:00:00Z", "review_on": "2027-02-01"}}

THE DEFAULT IS TODAY. With the parameter absent, or with no usable document ever read, every answer here is the
`FULL` profile: every key runs, every switch is on, coach narratives are `full`. So
shipping this module, and later wiring callers to it, changes nothing until the parameter is
written (`tests/test_operating_profile_default_is_today.py`).

The decision, in this order (`allowed`):

  1. `all_ai: off` is the emergency control: every key is refused under every trigger, whatever
     the exceptions, the modes and the other switches say. What it does to each key, and what it
     cannot reach, is `ALL_AI_CONSEQUENCES` and `ALL_AI_DOES_NOT_REACH` in the catalogue;
  2. a key in `STOPPED_ONLY_BY_ALL_AI` (the publish-time privacy classifier) runs;
  3. a scheduled job is refused while `scheduled_ai_except_extractors` is `off`, unless its key is
     a standing exception (the extractors: `State.standing_exceptions`) or is in the parameter's
     `exceptions` — the Chronicle included: it runs only when named there;
  4. an on-demand job is refused while `on_demand_ai` is `off` — independent of rule 3;
  5. otherwise the key's mode decides.

A READ THAT FAILS DOES NOT LIFT A STOP. Within a running process the last valid document stays in
force when a read fails or returns an invalid document, and each such read is logged at ERROR. Only
a deleted parameter (`ParameterNotFound`) goes back to the default. A process that has never read a
valid document has nothing to keep, so a failed FIRST read resolves to the default, AI running
(ADR-177 says why); it is retried within seconds, not minutes.

AN EMERGENCY STOP IS NEVER REFUSED. When the body is a JSON object whose `all_ai` is exactly `off`,
the stop applies whatever else in it is wrong: a fault is logged at ERROR
(`OPERATING_PROFILE_STOP_HAS_FAULTS`) and only the faulty part is dropped. An expiry counts as
faulty unless `until`, `revert` and `change.made_at` are all usable and `until` is the later; the
stop then holds until the document is corrected or replaced, and never expires by mistake.

The budget tier (`ai/budget_guard.py`) is a separate, later rule and is not read here.

Three states of the parameter, each named in the log:

  * absent               — INFO `OPERATING_PROFILE_ABSENT`: the expected state until it is written;
  * unreadable / invalid — ERROR `OPERATING_PROFILE_UNREADABLE reason=<class>` (a revoked grant,
                           an SSM error, a body that is not JSON, a document that fails
                           `validate`). The marker is stable so a metric filter can match it;
  * readable             — the document, cached for five minutes like the budget tier.

Expiry is computed, never scheduled: once `until` has passed, `resolve` returns the `revert`
state and records the change in the key's history, so nothing has to run for a pause to end.

Mode history: a key's entry carries `since` (a Pacific day) and `prev`, so `mode(key, day)`
answers for a PAST day with the mode that was in force then. A monitor that judges yesterday
must not judge it by today's mode. A profile whose narratives are not `full` must therefore come
with a `coach_narratives` entry. A `since` in the future takes effect on its day.

Switch history: a switch holds from the moment the document is read, never later, and it does not
rewrite the days before it. Its first day is `switches_since`, or the Pacific day of
`change.made_at` when that is not given; carry `switches_since` forward when a later edit leaves the
switches alone. An emergency stop with no usable date has the current day as its first day, so a
past day reads as before the stop until the date is fixed. A profile's narrative mode with no dated
entry (possible only in a stop) begins on that day too.

The document is the only record, so replacing it replaces the history. Whatever writes it must carry
the dates forward: `switches_since` when an edit leaves a switch off, and, when an edit lifts a stop,
the days it held. Ending a stop with `until` and `revert` keeps them; a plain document does not.

Pure functions (`validate`, `resolve`, `allowed`, `mode_on`) take the document, the state and the
clock as arguments. Only `load` touches SSM.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping, Optional

import boto3
from botocore.exceptions import ClientError
from common.pacific_time import PACIFIC, parse_day_key, parse_iso_utc

from ai import operating_profile_catalogue as cat
from ai.budget_guard import BudgetExceeded

logger = logging.getLogger(__name__)

PARAMETER = os.environ.get("OPERATING_PROFILE_PARAM", "/life-platform/operating-profile")
VERSION = 1
_REGION = os.environ.get("AWS_REGION", "us-west-2")
_CACHE_TTL_S = 300  # the budget tier's window: a change takes effect within five minutes
_COLD_RETRY_S = 15  # after a failed read with no last valid document: try again soon

ABSENT_MARKER = "OPERATING_PROFILE_ABSENT"
ABSENT_REASON = "ParameterNotFound"
UNREADABLE_MARKER = "OPERATING_PROFILE_UNREADABLE"
KEPT_MARKER = "OPERATING_PROFILE_KEPT_LAST_VALID"
STOP_FAULTS_MARKER = "OPERATING_PROFILE_STOP_HAS_FAULTS"

_SWITCHES = ("all_ai", "scheduled_ai_except_extractors", "on_demand_ai")
_REVERT_FIELDS = ("profile", *_SWITCHES, "exceptions", "modes")
_TOP_LEVEL = ("v", *_REVERT_FIELDS, "switches_since", "until", "revert", "change")
_CHANGE_REQUIRED = ("who", "why", "made_at", "review_on")


class ProfilePaused(BudgetExceeded):
    """An AI job the operating profile has switched off. A subclass of `BudgetExceeded`, so a
    caller that already skips cleanly on a budget stop skips the same way on a profile stop."""


class UnknownKeyError(KeyError):
    """A governing key with no `KEYS` row — a typo fails loudly, never as a silent allow."""


def _is_day(value: Any) -> bool:
    """Exactly YYYY-MM-DD: days are compared as strings, so another ISO spelling is not one."""
    parsed = parse_day_key(value) if isinstance(value, str) else None
    return parsed is not None and parsed.isoformat() == value and parsed > date.min  # a day with a day before it


def _pacific_day(instant: datetime) -> str:
    return instant.astimezone(PACIFIC).strftime("%Y-%m-%d")


# ── Validation ──────────────────────────────────────────────────────────────────────────
def _one_of(value: Any, options: Any) -> bool:
    """A string drawn from `options`. Anything JSON can hold that is not a string is refused, never raised on."""
    return isinstance(value, str) and value in options


def _validate_modes(modes: Any, where: str, history_fields: bool) -> list[str]:
    if not isinstance(modes, dict):
        return [f"{where} must be an object"]
    errors = []
    for key, entry in modes.items():
        spec = cat.KEYS.get(key)
        if spec is None:
            errors.append(f"{where}.{key}: unknown key")
            continue
        if not isinstance(entry, dict) or "mode" not in entry:
            errors.append(f"{where}.{key}: must be an object with a mode")
            continue
        allowed_fields = ("mode", "since", "prev") if history_fields else ("mode",)
        extra = sorted(set(entry) - set(allowed_fields))
        if extra:
            errors.append(f"{where}.{key}: unexpected fields {extra}")
        if not _one_of(entry["mode"], spec.modes):
            errors.append(f"{where}.{key}: mode {entry['mode']!r} is not one of {sorted(spec.modes)}")
        if not history_fields:
            continue
        since, prev = entry.get("since"), entry.get("prev")
        if (since is None) != (prev is None):
            errors.append(f"{where}.{key}: since and prev come together")
        if spec.history and since is None:
            errors.append(f"{where}.{key}: since and prev are required")
        if since is not None and not _is_day(since):
            errors.append(f"{where}.{key}: since must be a YYYY-MM-DD day")
        if prev is not None and not _one_of(prev, spec.modes):
            errors.append(f"{where}.{key}: prev {prev!r} is not one of {sorted(spec.modes)}")
    return errors


def _validate_settings(doc: Mapping[str, Any], where: str, history_fields: bool) -> list[str]:
    """The fields the document and its `revert` share: profile, masters, exceptions, modes."""
    errors = []
    if not _one_of(doc.get("profile"), cat.PROFILES):
        errors.append(f"{where}profile must be one of {sorted(cat.PROFILES)}")
    for switch in _SWITCHES:
        if switch in doc and not _one_of(doc[switch], cat.MASTER_VALUES):
            errors.append(f"{where}{switch} must be one of {list(cat.MASTER_VALUES)}")
    if "exceptions" in doc:
        exceptions = doc["exceptions"]
        if not isinstance(exceptions, list) or any(not _one_of(e, cat.EXCEPTION_KEYS) for e in exceptions):
            errors.append(f"{where}exceptions may only name {list(cat.EXCEPTION_KEYS)}")
    if "modes" in doc:
        errors += _validate_modes(doc["modes"], f"{where}modes", history_fields)
    return errors


def _switches_stop_narratives(settings: Mapping[str, Any]) -> bool:
    """True when a switch, not a mode, stops every scheduled narrative."""
    if settings.get("all_ai") == cat.OFF:
        return True
    profile = cat.PROFILES[settings["profile"]]
    master = settings.get("scheduled_ai_except_extractors", profile.scheduled_ai_except_extractors)
    return master == cat.OFF and cat.COACH_NARRATIVES not in settings.get("exceptions", profile.exceptions)


def _validate_history(doc: Mapping[str, Any]) -> list[str]:
    """The cross-field rules that keep a past day answerable. Runs on otherwise valid documents."""
    errors = []
    modes = doc.get("modes") or {}
    changed = cat.PROFILES[doc["profile"]].modes[cat.COACH_NARRATIVES] != cat.PROFILES[cat.DEFAULT_PROFILE].modes[cat.COACH_NARRATIVES]
    if changed and cat.COACH_NARRATIVES not in modes and doc.get("all_ai") != cat.OFF:
        errors.append(f"modes.{cat.COACH_NARRATIVES} is required: this profile changes the narratives, so it must say since when")
    until = _instant(doc["until"]) if doc.get("until") else None
    if until is not None:
        last = _pacific_day(until)
        errors += [f"modes.{key}: since is after until" for key, entry in modes.items() if (entry.get("since") or "") > last]
    return errors


def _is_later(until: Any, change: Any) -> bool:
    """True when `until` and the change's `made_at` are both instants, in that order."""
    made_at = change.get("made_at") if isinstance(change, dict) else None
    start, end = (_instant(v) if isinstance(v, str) else None for v in (made_at, until))
    return start is not None and end is not None and start < end


def validate(doc: Any) -> list[str]:
    """Every reason `doc` is not a valid operating-profile document; empty when it is valid. A
    faulty document whose `all_ai` is `off` still stops AI (`load`): what this finds is then logged."""
    if not isinstance(doc, dict):
        return ["the document must be a JSON object"]
    errors = []
    unknown = sorted(set(doc) - set(_TOP_LEVEL))
    if unknown:
        errors.append(f"unknown fields {unknown}")
    if doc.get("v") != VERSION:
        errors.append(f"v must be {VERSION}")
    errors += _validate_settings(doc, "", history_fields=True)

    until, revert = doc.get("until"), doc.get("revert")
    if until is not None and (not isinstance(until, str) or _instant(until) is None):
        errors.append("until must be an ISO-8601 instant with an offset")
    if until is not None and revert is None:
        errors.append("revert is required when until is set")
    if until is not None and doc.get("all_ai") == cat.OFF and not _is_later(until, doc.get("change")):
        errors.append("until must be later than change.made_at, or it cannot end a stop")
    if revert is not None:
        if not isinstance(revert, dict):
            errors.append("revert must be an object")
        else:
            extra = sorted(set(revert) - set(_REVERT_FIELDS))
            if extra:
                errors.append(f"revert: unexpected fields {extra}")
            errors += _validate_settings(revert, "revert.", history_fields=False)

    change = doc.get("change")
    if not isinstance(change, dict):
        errors.append("change is required")
    else:
        missing = [f for f in _CHANGE_REQUIRED if not isinstance(change.get(f), str) or not change.get(f)]
        if missing:
            errors.append(f"change is missing {missing}")
        elif doc.get("all_ai") != cat.OFF and _instant(change["made_at"]) is None:
            errors.append("change.made_at must be an ISO-8601 instant with an offset")
    if doc.get("switches_since") is not None and doc.get("all_ai") != cat.OFF and not _is_day(doc["switches_since"]):
        errors.append("switches_since must be a YYYY-MM-DD day")
    return errors or _validate_history(doc)


def _stop_in_force(doc: Mapping[str, Any]) -> dict:
    """A valid document for any object whose `all_ai` is `off`: the stop, plus each other part that
    is valid beside it. Never refuses, never raises; what was dropped is logged."""
    given = doc.get("change")
    given = given if isinstance(given, dict) else {}
    change = {f: given[f] if isinstance(given.get(f), str) and given[f] else "not given" for f in _CHANGE_REQUIRED}
    kept: dict[str, Any] = {"v": VERSION, "profile": cat.DEFAULT_PROFILE, "all_ai": cat.OFF, "change": change}
    faults = [] if doc.get("v") == VERSION else [f"v must be {VERSION}"]
    faults += [f"unknown field {f!r}" for f in doc if f not in _TOP_LEVEL]
    faults += [f"change.{f} is missing" for f in _CHANGE_REQUIRED if change[f] == "not given"]
    if _instant(change["made_at"]) is None:
        faults.append("change.made_at is not an instant: the stop is dated by switches_since, or else by the current day")
    if doc.get("switches_since") is not None and not _is_day(doc["switches_since"]):
        faults.append("switches_since is not a day")

    def keep(part: dict) -> None:
        nonlocal kept
        trial = {**kept, **part}
        try:
            errors = validate(trial)
        except Exception as e:  # noqa: BLE001 — whatever the part holds, the stop applies
            errors = [f"{sorted(part)}: {type(e).__name__}"]
        if errors:
            faults.extend(errors)
        else:
            kept = trial

    for field in ("profile", "scheduled_ai_except_extractors", "on_demand_ai", "exceptions", "switches_since"):
        if field in doc:
            keep({field: doc[field]})
    if doc.get("until") is not None or doc.get("revert") is not None:
        keep({"until": doc.get("until"), "revert": doc.get("revert")})
        if "until" not in kept:
            faults.append("until and revert are not used: the stop does not expire")
    modes = doc.get("modes", {})
    if isinstance(modes, dict):
        for key, entry in modes.items():
            keep({"modes": {**kept.get("modes", {}), key: entry}})
    else:
        faults.append("modes must be an object")
    if faults:
        logger.error("%s param=%s all_ai=off is in force; dropped: %s", STOP_FAULTS_MARKER, PARAMETER, "; ".join(faults))
    return kept


def _instant(value: str) -> Optional[datetime]:
    """An ISO instant that states its own offset, or None. A bare local time is refused: an
    expiry must not depend on where the reader runs."""
    text = value.strip()
    if not (text.endswith(("Z", "z")) or "+" in text[10:] or "-" in text[10:]):
        return None
    instant = parse_iso_utc(text)
    try:  # the first and last days of the calendar can be written, and have no Pacific day
        return instant if instant is not None and _pacific_day(instant) else None
    except (OverflowError, ValueError):
        return None


# ── The resolved state ──────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class State:
    """What is in force at one instant. `history[key]` is the key's mode over time: ascending
    `(since_day, mode)` pairs, the first with an empty day (the mode before any recorded change)."""

    profile: str
    all_ai: str
    scheduled_ai_except_extractors: str
    on_demand_ai: str
    exceptions: tuple  # the keys the parameter names
    standing_exceptions: tuple  # the keys the catalogue excepts from the scheduled master, always
    history: Mapping[str, tuple]
    #: The same shape for the narratives as SCHEDULED runs see them: the master switch included.
    scheduled_narratives: tuple
    source: str  # "default" | "parameter" | "revert"

    def mode_on(self, key: str, day: Optional[str] = None) -> str:
        """The mode of `key` on Pacific day `day` (YYYY-MM-DD); the newest recorded mode when day is None."""
        try:
            entries = self.history[key]
        except KeyError:
            raise UnknownKeyError(f"unknown operating-profile key {key!r} — add a row to operating_profile_catalogue.KEYS") from None
        return _at(entries, day)


def _at(entries: tuple, day: Optional[str]) -> str:
    if day is None:
        return entries[-1][1]
    current = entries[0][1]
    for since, value in entries[1:]:
        if since <= day:
            current = value
    return current


def _extended(entries: tuple, day: str, value: str) -> tuple:
    return entries if entries[-1][1] == value else entries + ((day, value),)


def _switched_off(entries: tuple, day: str) -> tuple:
    """`entries` up to `day`, then `off`: what a switch leaves of a mode's history."""
    return tuple(e for e in entries if e[0] < day) + ((day, cat.OFF),)


def _switch_day(settings: Mapping[str, Any], latest: str) -> str:
    """The first day the document's switches hold, never after `latest` (they are already in force)."""
    given = settings.get("switches_since")
    if _is_day(given):
        return min(str(given), latest)
    made_at = _instant(str((settings.get("change") or {}).get("made_at") or ""))
    return min(_pacific_day(made_at), latest) if made_at is not None else latest


def _settings_state(settings: Mapping[str, Any], source: str, latest: str = "") -> State:
    """One settings block as a state. `latest` is the last day its switches can have begun."""
    profile = cat.PROFILES[settings["profile"]]
    history: dict[str, tuple] = {}
    entries = settings.get("modes") or {}
    for key in cat.KEYS:
        entry = entries.get(key)
        if entry is None:
            history[key] = (("", profile.modes[key]),)
            usual = cat.PROFILES[cat.DEFAULT_PROFILE].modes[key]
            if cat.KEYS[key].history and profile.modes[key] != usual:  # undated: a stop, or a revert block
                history[key] = (("", usual), (_switch_day(settings, latest), profile.modes[key]))
        elif entry.get("since") is not None:
            history[key] = (("", entry["prev"]), (entry["since"], entry["mode"]))
        else:
            history[key] = (("", entry["mode"]),)
    scheduled = history[cat.COACH_NARRATIVES]
    if _switches_stop_narratives(settings):
        scheduled = _switched_off(scheduled, _switch_day(settings, latest))
    return State(
        profile=settings["profile"],
        all_ai=settings.get("all_ai", cat.ON),
        scheduled_ai_except_extractors=settings.get("scheduled_ai_except_extractors", profile.scheduled_ai_except_extractors),
        on_demand_ai=settings.get("on_demand_ai", profile.on_demand_ai),
        exceptions=tuple(settings.get("exceptions", profile.exceptions)),
        standing_exceptions=tuple(cat.STANDING_EXCEPTIONS),
        history=history,
        scheduled_narratives=scheduled,
        source=source,
    )


DEFAULT = _settings_state({"profile": cat.DEFAULT_PROFILE}, "default")


def resolve(doc: Optional[Mapping[str, Any]], now: datetime) -> State:
    """The state in force at `now` for a VALIDATED document (None: the default).

    After `until`, the answer is the `revert` settings. Each key whose mode the expiry changed
    gains a history entry dated the Pacific day of `until`, so days inside the window still
    answer with the mode they ran under — a window the master switch caused included.
    """
    if doc is None:
        return DEFAULT
    until = _instant(doc["until"]) if doc.get("until") else None
    before = _settings_state(doc, "parameter", latest=_pacific_day(min(now, until) if until else now))
    if until is None or now < until:
        return before
    after = _settings_state(doc["revert"], "revert")
    expired_on = _pacific_day(until)
    return State(
        profile=after.profile,
        all_ai=after.all_ai,
        scheduled_ai_except_extractors=after.scheduled_ai_except_extractors,
        on_demand_ai=after.on_demand_ai,
        exceptions=after.exceptions,
        standing_exceptions=after.standing_exceptions,
        history={key: _extended(before.history[key], expired_on, after.history[key][-1][1]) for key in cat.KEYS},
        scheduled_narratives=_extended(before.scheduled_narratives, expired_on, after.scheduled_narratives[-1][1]),
        source="revert",
    )


def allowed_in(state: State, key: str, trigger: str, day: Optional[str] = None) -> bool:
    """The decision for one key under one trigger (module docstring: the five rules, in order)."""
    if key not in cat.KEYS:
        raise UnknownKeyError(f"unknown operating-profile key {key!r} — add a row to operating_profile_catalogue.KEYS")
    if trigger not in cat.DECIDED_TRIGGERS:
        raise ValueError(f"trigger must be one of {cat.DECIDED_TRIGGERS}, not {trigger!r}")
    if state.all_ai == cat.OFF:
        return False
    if key in cat.STOPPED_ONLY_BY_ALL_AI:
        return True
    excepted = key in state.standing_exceptions or key in state.exceptions
    if trigger == cat.SCHEDULED and state.scheduled_ai_except_extractors == cat.OFF and not excepted:
        return False
    if trigger == cat.ON_DEMAND and state.on_demand_ai == cat.OFF:
        return False
    return trigger in cat.KEYS[key].modes[state.mode_on(key, day)]


def still_running(state: State, day: Optional[str] = None) -> dict[str, tuple]:
    """Every key that may still run, by trigger: what a reader of the setting is shown, so an
    exception is never something to infer."""
    return {t: tuple(key for key in cat.KEYS if allowed_in(state, key, t, day)) for t in cat.DECIDED_TRIGGERS}


def narrative_mode_in(state: State, day: Optional[str] = None) -> cat.NarrativeMode:
    """What the coach-narrative mode in force on `day` means to the cadence predicates. While a
    switch stops them no scheduled narrative is written, whatever the mode, so those days, and only
    those, answer with the `off` row."""
    return cat.NARRATIVE_MODES[_at(state.scheduled_narratives, day)]


def _day_before(day: str) -> str:
    parsed = parse_day_key(day)
    return (parsed - timedelta(days=1)).isoformat() if parsed else ""


def narrative_pauses_in(state: State) -> tuple:
    """The spans of days on which no scheduled narrative is written, ascending: `(first_day, last_day)`,
    `""` for a first day before the record begins and for a span still open. The days come from
    the same history `narrative_mode_in` reads, so the two cannot disagree about a day."""
    spans: list = []
    entries = state.scheduled_narratives
    for i, (since, value) in enumerate(entries):
        if not cat.NARRATIVE_MODES[value].paused:
            continue
        last = _day_before(entries[i + 1][0]) if i + 1 < len(entries) else ""
        if last and last < since:
            continue  # replaced on the day it began: no day was spent in it
        if spans and since and spans[-1][1] == _day_before(since):
            spans[-1] = (spans[-1][0], last)  # one pause, whatever it was called on each side
        else:
            spans.append((since, last))
    return tuple(spans)


# ── The SSM read ────────────────────────────────────────────────────────────────────────
#: `doc` is the last valid document and `read_at` when it was read; `ts` is the last attempt.
_cache: dict[str, Any] = {"doc": None, "read_at": 0.0, "ts": 0.0, "reason": ""}
_ssm = None
_SSM_INIT_LOCK = threading.Lock()  # boto3 client CREATION is not thread-safe (budget_guard, #3419)


def _client():
    global _ssm
    if _ssm is None:
        with _SSM_INIT_LOCK:
            if _ssm is None:
                _ssm = boto3.client("ssm", region_name=_REGION)
    return _ssm


def _read() -> tuple[Optional[dict], str]:
    """One uncached read → (document or None, reason). Never raises. An empty reason means a
    usable document was read; every other outcome names its class and returns None (the default)."""
    try:
        raw = _client().get_parameter(Name=PARAMETER)["Parameter"]["Value"]
    except ClientError as e:
        code = str((getattr(e, "response", None) or {}).get("Error", {}).get("Code") or "UnknownCode")
        if code == ABSENT_REASON:
            logger.info("%s param=%s — using the default profile (%s)", ABSENT_MARKER, PARAMETER, cat.DEFAULT_PROFILE)
            return None, ABSENT_REASON
        return None, _unreadable(f"ClientError.{code}", str(e))
    except Exception as e:  # noqa: BLE001 — the reader must never take a job down
        return None, _unreadable(f"Unexpected.{type(e).__name__}", str(e))
    try:
        doc = json.loads(raw)
    except (TypeError, ValueError) as e:
        return None, _unreadable("InvalidJSON", str(e))
    if isinstance(doc, dict) and doc.get("all_ai") == cat.OFF:
        return _stop_in_force(doc), ""
    try:
        errors = validate(doc)
    except Exception as e:  # noqa: BLE001 — a validator fault is an unreadable document, never a crash
        return None, _unreadable(f"Unexpected.{type(e).__name__}", str(e))
    if errors:
        return None, _unreadable("InvalidDocument", "; ".join(errors))
    return doc, ""


def _unreadable(reason: str, detail: str) -> str:
    logger.error("%s reason=%s param=%s detail=%s", UNREADABLE_MARKER, reason, PARAMETER, detail)
    return reason


def load() -> Optional[dict]:
    """The document in force: the parameter's, cached for five minutes.

    A failed read, or an invalid document, keeps the last valid one this process read, whatever it
    says: an SSM error must not lift a stop, and neither must a mistyped edit. None (the default
    profile) when the parameter does not exist, or when no valid document has been read yet.
    """
    now = time.time()
    cold_failure = _cache["doc"] is None and _cache["reason"] not in ("", ABSENT_REASON)
    if now - _cache["ts"] < (_COLD_RETRY_S if cold_failure else _CACHE_TTL_S):
        return _cache["doc"]
    doc, reason = _read()
    if reason in ("", ABSENT_REASON):
        _cache.update(doc=doc, read_at=now, reason=reason, ts=now)
        return doc
    _cache.update(reason=reason, ts=now)
    if _cache["doc"] is not None:
        logger.error("%s reason=%s age_s=%d param=%s", KEPT_MARKER, reason, now - _cache["read_at"], PARAMETER)
    return _cache["doc"]


def read_fault() -> str:
    """Why this process's last read of the parameter gave no valid document; "" when it did, or when there is none."""
    return "" if _cache["reason"] == ABSENT_REASON else str(_cache["reason"])


#: The last state this process resolved, and the document it came from: what `held` answers with.
_resolved: dict[str, Any] = {"doc": None, "state": None}


def held() -> State:
    """What this process already knew, for when the reader itself fails: the last state it resolved, or the default.
    A document that says `all_ai: off` is a stop even if nothing else could be made of it. Reads nothing."""
    doc = _cache["doc"]
    if doc is None:
        return DEFAULT
    if doc is not _resolved["doc"] and doc.get("all_ai") == cat.OFF:
        stop = {"profile": cat.DEFAULT_PROFILE, "all_ai": cat.OFF}
        return _settings_state(stop, "parameter", latest=_pacific_day(datetime.now(timezone.utc)))
    return _resolved["state"] or DEFAULT


def state(now: Optional[datetime] = None) -> State:
    """The state in force now. Never raises: a fault in here is logged like any failed read, and `held` answers."""
    try:
        doc = load()
        current = resolve(doc, now or datetime.now(timezone.utc))
    except Exception as e:  # noqa: BLE001 — a fault in the reader must not take a job down, or lift a stop
        _cache["reason"] = _unreadable(f"Unexpected.{type(e).__name__}", str(e))
        return held()
    _resolved.update(doc=doc, state=current)
    return current


def _day(day: Any, now: datetime) -> str:
    """`day` (a date or YYYY-MM-DD) as a day key; the Pacific day of `now` when omitted."""
    return _pacific_day(now) if day is None else str(day)[:10]


def mode(key: str, day: Any = None) -> str:
    """The mode of `key` on `day` (a date or YYYY-MM-DD, Pacific); today's mode when omitted."""
    now = datetime.now(timezone.utc)
    return state(now).mode_on(key, _day(day, now))


def allowed(key: str, trigger: str = cat.SCHEDULED) -> bool:
    """True if a job governed by `key` may run now under `trigger`."""
    now = datetime.now(timezone.utc)
    return allowed_in(state(now), key, trigger, _day(None, now))


def narrative_mode(day: Any = None) -> cat.NarrativeMode:
    """The coach-narrative mode in force on `day` (today when omitted), as the cadence predicates read it."""
    now = datetime.now(timezone.utc)
    return narrative_mode_in(state(now), _day(day, now))


def narrative_pauses() -> tuple:
    """`narrative_pauses_in` for the state in force now."""
    return narrative_pauses_in(state())
