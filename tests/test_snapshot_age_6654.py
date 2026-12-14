"""#6654 — the homepage snapshot: a deterministic age check, and the one-day lag ruled advisory.

The v9 homepage is a static build rebuilt each morning (web-preview-deploy.yml, cron 15:30 UTC). Owner, 2026-12-13:
"Add a deterministic age check that fails when the scheduled daily rebuild genuinely goes stale. Treat an expected
one-day difference between a valid static snapshot and the live API as advisory rather than a production failure.
Verify both cases: a fresh snapshot with a later weigh-in, and a genuinely missed or rolled-back rebuild."

WIRE FIXTURES: tests/fixtures/reader_truth_snapshot_lag_6654.json holds the four `full note` lines of finding 539c6d
from /aws/lambda/life-platform-qa-smoke (12-02, 12-07, 12-08, 12-13), character counts as the log stamped them.
The snapshot instants below are the scheduled run's START times (`gh run list --workflow web-preview-deploy.yml
--event schedule`); the snapshot is taken a minute or two later, so each real age is slightly SMALLER than the one
used here — the fresh cases are conservative. On 2026-12-07 the visual gate failed and the root was rolled back to
the 12-06 build, so the page served the 12-06 snapshot.

Every clock is pinned (#4848): the judge takes `now`, assess_prose takes `utc_now` and `today_iso`.
"""

import json
import re
import sys
import types
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lambdas"))

from operational import (
    qa_check_reader_truth as q,  # noqa: E402
    qa_check_snapshot_age as qs,  # noqa: E402
    reader_truth_qa as rtq,  # noqa: E402
    reader_truth_rulings as R,  # noqa: E402
    snapshot_age as sa,  # noqa: E402
)
from operational.qa_check import CONTENT_TRUTH  # noqa: E402

WIRE = json.loads((ROOT / "tests" / "fixtures" / "reader_truth_snapshot_lag_6654.json").read_text(encoding="utf-8"))["notes"]
BY_DAY = {n["today"]: n for n in WIRE}
RULING = "snapshot_lag_beside_live_payload"

# the snapshot each run's page served (see the module docstring)
SERVED_SNAPSHOT = {
    "2026-12-02": "2026-12-02T15:37:47Z",
    "2026-12-07": "2026-12-06T15:32:44Z",  # rolled back to the 12-06 build
    "2026-12-08": "2026-12-08T15:33:21Z",
    "2026-12-13": "2026-12-13T15:33:45Z",
}


def _utc(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _fresh(day):
    return sa.is_fresh(_utc(SERVED_SNAPSHOT[day]), _utc(BY_DAY[day]["run_at"]))


def _f(note, page="/", category="temporal_contradiction", severity="high"):
    return {"page": page, "category": category, "severity": severity, "note": note}


def _fires(finding, today, fresh):
    return R.is_snapshot_lag_beside_live_payload(finding, today, fresh)


# ── 0. the fixtures are the wire ───────────────────────────────────────────────
def test_the_wire_notes_are_byte_complete():
    assert {n["today"]: n["chars"] for n in WIRE} == {"2026-12-02": 482, "2026-12-07": 773, "2026-12-08": 855, "2026-12-13": 693}
    for n in WIRE:
        assert len(n["note"]) == n["chars"], n["today"]


# ── 1. the threshold ───────────────────────────────────────────────────────────
def test_the_threshold_is_derived_from_a_daily_rebuild():
    """SNAPSHOT_MAX_AGE's derivation assumes ONE scheduled rebuild a day. If the schedule changes, re-derive it."""
    wf = (ROOT / ".github" / "workflows" / "web-preview-deploy.yml").read_text(encoding="utf-8")
    crons = re.findall(r'cron:\s*"([^"]+)"', wf)
    assert crons == ["30 15 * * *"], f"the rebuild schedule moved ({crons}) — re-derive snapshot_age.SNAPSHOT_MAX_AGE"
    assert sa.SNAPSHOT_MAX_AGE == timedelta(hours=26)


NOW = _utc("2026-12-13T19:33:00Z")


def _stamp(age):
    return (NOW - age).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.mark.parametrize(
    "age, state",
    [
        (timedelta(hours=4), "ok"),
        (timedelta(hours=25), "ok"),
        (timedelta(hours=26), "ok"),  # exactly at the threshold: not OLDER than it
        (timedelta(hours=26, seconds=1), "fail"),
        (timedelta(hours=27), "fail"),
    ],
)
def test_the_age_verdict(age, state):
    v = sa.assess_snapshot_age(_stamp(age), None, NOW)
    assert v["state"] == state, v
    assert v["source"] == "stamp"
    if state == "fail":
        assert "the daily rebuild did not land (failed, deferred or rolled back)" in v["message"]
        assert "27.0 h old" in v["message"] or "26.0 h old" in v["message"]


@pytest.mark.parametrize("stamp", ["", "yesterday", "2026-12-13T15:36:08", "2026-13-40T00:00:00Z"])
def test_an_unparseable_stamp_warns_never_fails(stamp):
    v = sa.assess_snapshot_age(stamp, "Sun, 01 Nov 2026 15:36:08 GMT", NOW)
    assert v["state"] == "warn" and "does not parse" in v["message"], v


def test_a_stamp_in_the_future_warns():
    assert sa.assess_snapshot_age("2026-12-14T19:33:00Z", None, NOW)["state"] == "warn"


def test_no_stamp_falls_back_to_last_modified_and_can_only_warn():
    fresh = sa.assess_snapshot_age(None, "Sun, 13 Dec 2026 15:36:08 GMT", NOW)
    assert fresh["state"] == "ok" and fresh["source"] == "last-modified" and "cannot see a rollback" in fresh["message"]
    stale = sa.assess_snapshot_age(None, "Fri, 11 Dec 2026 15:36:08 GMT", NOW)
    assert stale["state"] == "warn", "Last-Modified is the sync time, not the snapshot's clock: it may warn, never fail"
    assert sa.assess_snapshot_age(None, None, NOW)["state"] == "warn"
    assert sa.assess_snapshot_age(None, "not a date", NOW)["state"] == "warn"


def test_freshness_is_unknown_without_an_instant():
    assert sa.is_fresh(None, NOW) is None
    assert sa.is_fresh(NOW + timedelta(hours=1), NOW) is None  # a future stamp is not a build time
    assert sa.is_fresh(NOW - timedelta(hours=26), NOW) is True
    assert sa.is_fresh(NOW - timedelta(hours=26, seconds=1), NOW) is False


# ── 2. the check: one fetch, content-truth partition, fail-soft ──────────────────
HOME_HTML = '<p class="ed-dataline ed-stamp" data-snapshot-at="{at}">Snapshot taken <time datetime="{at}">…</time></p>'


def test_the_check_reads_the_stamp_the_fetch_recorded():
    at = "2026-12-12T15:32:00Z"
    surface = {"path": "/", **qs.home_snapshot_fields("/", HOME_HTML.format(at=at), {"Last-Modified": "Sun, 13 Dec 2026 15:36:08 GMT"})}
    assert surface["snapshot_at"] == _utc(at)
    [c] = qs.check_snapshot_age([surface], now=NOW)
    assert c.passed is False and c.partition == CONTENT_TRUTH, c.message
    assert "did not land" in c.message
    assert qs.home_snapshot_fields("/api/vitals", HOME_HTML.format(at=at), None) == {}


def test_the_check_passes_a_fresh_snapshot_and_warns_when_home_was_not_fetched():
    surface = {"path": "/", **qs.home_snapshot_fields("/", HOME_HTML.format(at="2026-12-13T15:33:45Z"), None)}
    [c] = qs.check_snapshot_age([surface], now=NOW)
    assert c.passed is True, c.message
    [w] = qs.check_snapshot_age([{"path": "/now/"}], now=NOW)
    assert w.passed is None and "not fetched" in w.message


def test_the_reader_truth_fetch_records_the_stamp_and_header_on_home(monkeypatch):
    class _Resp:
        def __init__(self, body, headers):
            self._b, self.headers = body.encode(), headers

        def read(self):
            return self._b

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _open(req, timeout=15):
        path = req.full_url[len(q.SITE_BASE_URL) :]
        if path == "/":
            return _Resp(HOME_HTML.format(at="2026-12-13T15:33:45Z"), {"Last-Modified": "Sun, 13 Dec 2026 15:36:08 GMT"})
        return _Resp("{}" if path.startswith("/api/") else "<p>page</p>", None)

    monkeypatch.setattr(q.urllib.request, "urlopen", _open)
    surfaces, warnings = q._fetch_reader_truth_surfaces()
    assert not warnings
    home = next(s for s in surfaces if s["path"] == "/")
    assert home["snapshot_at"] == _utc("2026-12-13T15:33:45Z")
    assert home["last_modified"] == "Sun, 13 Dec 2026 15:36:08 GMT"
    assert all("snapshot_at" not in s for s in surfaces if s["path"] != "/")


# ── 3. the two verified cases, replayed from the wire ──────────────────────────────
def test_case_fresh_snapshot_with_a_later_weigh_in_is_advisory():
    """12-02 and 12-13 FAILed qa-smoke-failures on a snapshot built that morning: both are the expected lag."""
    for day in ("2026-12-02", "2026-12-13"):
        n = BY_DAY[day]
        assert _fresh(day) is True, day
        assert _fires(_f(n["note"]), day, _fresh(day)) is True, day
        ids = [rid for rid, _l, fires, _r in R.advisory_rulings("2026-09-06", day, _fresh(day)) if fires(_f(n["note"]))]
        assert RULING in ids, (day, ids)


def test_case_rolled_back_rebuild_fails_the_age_check_and_is_not_advisory():
    """12-07: the root served the 12-06 build on Day 93. The age check FAILS, and the finding keeps its full severity
    on every leg: the snapshot is stale; the wire note's quoted weigh-in is not even recoverable (the apostrophe in
    "page's" breaks the evidence layer's quote pairing, so no dated weigh-in is parsed and the ruling cannot fire);
    and with that apostrophe removed, the weigh-in it quotes (5 December) is two days behind the payload's 7 December."""
    day, n = "2026-12-07", BY_DAY["2026-12-07"]
    served = SERVED_SNAPSHOT[day]
    v = sa.assess_snapshot_age(served, None, _utc(n["run_at"]))
    assert v["state"] == "fail" and "28.0 h old" in v["message"], v
    assert _fresh(day) is False
    assert _fires(_f(n["note"]), day, _fresh(day)) is False
    assert _fires(_f(n["note"]), day, True) is False
    repaired = n["note"].replace("The page's header", "The page header").replace("reflect today's", "reflect the")
    assert "5 december 2026" in " ".join(R._normalize_copy(x) for x in R.quoted_spans(repaired)), "the repaired note quotes the weigh-in"
    assert _fires(_f(repaired), day, True) is False, "the two-day gap alone keeps it gating, even were the snapshot fresh"


def test_the_12_08_note_is_advisory():
    """12-08 (a WARN that did not reproduce): the 12-08 build succeeded (run 48094992899), the page quoted the
    7 December weigh-in and the payload's weight_as_of was 2026-12-08 — the same one-day lag on a fresh snapshot."""
    day, n = "2026-12-08", BY_DAY["2026-12-08"]
    assert _fresh(day) is True
    assert _fires(_f(n["note"]), day, True) is True


# ── 4. the mutations: everything else survives at full severity ────────────────────
LAG_1213 = BY_DAY["2026-12-13"]["note"]


def test_a_stale_or_unknown_snapshot_keeps_the_finding():
    assert _fires(_f(LAG_1213), "2026-12-13", False) is False
    assert _fires(_f(LAG_1213), "2026-12-13", None) is False
    assert _fires(_f(LAG_1213), None, True) is False  # no phase clock: cannot check "not after today"


def test_another_page_or_category_keeps_the_finding():
    assert _fires(_f(LAG_1213, page="/data/"), "2026-12-13", True) is False
    assert _fires(_f(LAG_1213, page="/api/vitals"), "2026-12-13", True) is False
    assert _fires(_f(LAG_1213, category="duplicated_narrative"), "2026-12-13", True) is False


def test_a_two_day_gap_keeps_the_finding():
    note = LAG_1213.replace("277.4 lb on 12 December 2026", "277.4 lb on 11 December 2026")
    assert _fires(_f(note), "2026-12-13", True) is False


def test_a_payload_date_after_today_keeps_the_finding():
    note = LAG_1213.replace("12 December 2026", "13 December 2026", 1).replace(
        "'weight_as_of': '2026-12-13'", "'weight_as_of': '2026-12-14'"
    )
    assert _fires(_f(note), "2026-12-13", True) is False


def test_no_payload_field_or_no_quoted_weigh_in_keeps_the_finding():
    no_field = "Surface 1 states 'Latest weigh-in 277.4 lb on 12 December 2026' but the API shows 276 lb as of 2026-12-13."
    assert _fires(_f(no_field), "2026-12-13", True) is False
    unquoted = "The homepage says its latest weigh-in 277.4 lb on 12 December 2026 trails 'weight_as_of': '2026-12-13'."
    assert _fires(_f(unquoted), "2026-12-13", True) is False, "the page date must come from QUOTED page copy"
    two_weigh_ins = LAG_1213.replace(
        "'As of 13 December 2026", "'latest weigh-in 276.0 lb on 13 December 2026' and 'As of 13 December 2026"
    )
    assert _fires(_f(two_weigh_ins), "2026-12-13", True) is False, "two different quoted weigh-in dates: not adjudicable"


# PARAPHRASES (synthetic — the mutation, never evidence a class exists): the same objection worded three more ways,
# each quoting the page's data line and the payload's field. The verdict must not move with the wording.
PARAPHRASES = [
    "The homepage line 'Day 99 · latest weigh‑in 277.4 lb on 12 December 2026 · 49.9 lb below the 6 September start (327.3 lb)' "
    "is out of date: weight_as_of = 2026-12-13 in /api/vitals, so the reader sees yesterday's figure.",
    '\'latest weigh-in 277.4 lb on 12 December 2026\' — yet "weight_as_of": "2026-12-13". Stale headline.',
    "Two dates for one reading. Page: 'Latest weigh-in 277.4 lb on 12 December 2026'. API: weight_as_of is 2026-12-13 with 276 lb. "
    "Severe: a first-time reader is shown the wrong current weight.",
]


@pytest.mark.parametrize("note", [LAG_1213] + PARAPHRASES)
def test_the_ruling_is_wording_independent(note):
    assert _fires(_f(note), "2026-12-13", True) is True
    assert _fires(_f(note), "2026-12-13", False) is False


# ── 5. end to end: assess_prose plumbs the ONE instant into the ledger ─────────────
@pytest.fixture
def _frame(monkeypatch):
    monkeypatch.setattr("common.constants.EXPERIMENT_START_DATE", "2026-09-06")
    monkeypatch.setattr(rtq, "_cycle_probe", {"done": True, "value": 17})


def _judge(note):
    payload = json.dumps({"findings": [{"page": "/", "category": "temporal_contradiction", "severity": "high", "note": note}]})
    return lambda *a, **k: {"content": [{"type": "text", "text": payload}], "stop_reason": "end_turn"}


def _assess(note, snapshot_at, today="2026-12-13", run_at="2026-12-13T19:32:27Z"):
    pages = [{"name": "Home", "path": "/", "prose": "Day 99 · latest weigh-in 277.4 lb on 12 December 2026", "snapshot_at": snapshot_at}]
    findings, errors = rtq.assess_prose(pages, _judge(note), today_iso=today, utc_now=_utc(run_at))
    assert not errors, errors
    [f] = findings
    return f


def test_assess_prose_rules_the_fresh_case_advisory(_frame):
    f = _assess(LAG_1213, _utc(SERVED_SNAPSHOT["2026-12-13"]))
    assert f["severity"] == "low" and RULING in f[R.RULINGS_FIELD] and R.is_advisory(f)


def test_assess_prose_keeps_the_stale_and_the_unknown_case_at_full_severity(_frame):
    for at in (_utc("2026-12-12T15:33:45Z"), None):
        f = _assess(LAG_1213, at)
        assert f["severity"] == "high" and RULING not in (f.get(R.RULINGS_FIELD) or ()), at


def test_the_nightly_routes_the_fresh_lag_to_the_unalarmed_advisory_bucket(_frame, monkeypatch):
    """The whole path: one fetch → the age check OK → the 12-13 finding adjudicated, never in the alarmed FAIL."""
    import ai

    home = {
        "name": "Home",
        "path": "/",
        "prose": "Day 99",
        "frozen": False,
        "snapshot_stamp": "2026-12-13T15:33:45Z",
        "last_modified": None,
    }
    home["snapshot_at"] = _utc(home["snapshot_stamp"])
    monkeypatch.setattr(q, "_fetch_reader_truth_surfaces", lambda: ([dict(home)], []))
    monkeypatch.setattr(q, "_check_phase_plausibility", lambda surfaces: [])
    monkeypatch.setattr(q, "_check_frozen_artifacts", lambda surfaces: [])
    monkeypatch.setattr(q, "check_snapshot_age", lambda surfaces: qs.check_snapshot_age(surfaces, now=_utc("2026-12-13T19:32:27Z")))
    real = rtq.assess_prose
    monkeypatch.setattr(
        rtq, "assess_prose", lambda pages, invoke, **k: real(pages, invoke, today_iso="2026-12-13", utc_now=_utc("2026-12-13T19:32:27Z"))
    )
    for name, mod in (
        ("budget_guard", types.SimpleNamespace(allow=lambda f: True, current_tier=lambda: 0)),
        ("bedrock_client", types.SimpleNamespace(invoke=_judge(LAG_1213))),
    ):
        monkeypatch.setitem(sys.modules, f"ai.{name}", mod)
        monkeypatch.setattr(ai, name, mod, raising=False)
    checks = q.check_reader_truth()
    by = {c.name: c for c in checks}
    assert by["reader_truth:snapshot_age"].passed is True
    assert by["reader_truth:verdict"].passed is True, by["reader_truth:verdict"].message
    assert by["reader_truth:advisory"].chronic is True and RULING in by["reader_truth:advisory"].message
