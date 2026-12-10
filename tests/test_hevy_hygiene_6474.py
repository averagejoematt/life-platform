"""#6474 — the Hevy workflows review's low-severity hygiene checklist: the behavioural boxes fixed in one lane.

  eng-9     the hevy-backfill role reads the template-ID alias registry (the charter twin is
            `tests/test_charter_twin_grant_5220.py::LOGGED_DENIAL`).
  eng-10    the shared FakeTable refuses a float, as boto3's serializer does before any request is sent.
  eng-11    a FAILED cursor read never restarts the poll from INITIAL_SINCE (2023); a MISSING record still does.
  eng-13    the archive rename is read back before `archived` is recorded.
  cardio-8  a walking week's lower-leg pain flag honours the owner's dismissal, as the hold already did.

All synthetic values; no AWS (the table, the Hevy API and the IAM statements are in-memory).
"""

from __future__ import annotations

import fnmatch
import os
import sys
from decimal import Decimal

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "lambdas"))
sys.path.insert(0, os.path.join(ROOT, "lambdas", "ingestion"))
sys.path.insert(0, os.path.join(ROOT, "cdk"))
sys.path.insert(0, ROOT)
os.environ.setdefault("S3_BUCKET", "test-bucket")  # mcp.config reads these at import
os.environ.setdefault("USER_ID", "matthew")


# ── eng-9 ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_hevy_backfill_role_can_read_the_template_alias_registry():
    """adherence_calc._load_template_aliases runs on every ingest; AccessDenied there scores an alias template as missing."""
    from stacks import role_policies as rp

    key = "config/hevy_template_aliases.json"
    readable = False
    for st in rp.ingestion_hevy_backfill():
        if not any(a in ("s3:GetObject", "s3:*", "*") for a in st.actions):
            continue
        for r in (str(x) for x in st.resources):
            if r.startswith("arn:aws:s3:::") and "/" in r:
                readable = readable or fnmatch.fnmatch(key, r.split(":::", 1)[1].split("/", 1)[1])
    assert readable, "hevy-backfill cannot GetObject config/hevy_template_aliases.json (#6474 eng-9)"


# ── eng-10 ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_shared_fake_table_refuses_a_float_like_the_real_wire():
    from tests.reading_fakes import FakeTable

    t = FakeTable()
    t.put_item(Item={"pk": "P", "sk": "S", "n": Decimal("1.5"), "flag": True, "tags": ["a"], "m": {"k": Decimal("2")}})
    for bad in ({"n": 1.5}, {"m": {"inner": 0.1}}, {"xs": [Decimal("1"), 2.0]}):
        with pytest.raises(TypeError, match="Float types are not supported"):
            t.put_item(Item={"pk": "P", "sk": "S2", **bad})
    assert ("P", "S2") not in t.store, "a refused put stores nothing"
    with pytest.raises(TypeError, match="Float types are not supported"):
        t.put_item(Item={"pk": "P", "sk": "S3"}, ConditionExpression="attribute_not_exists(pk)", ExpressionAttributeValues={":v": 0.5})


# ── eng-11 ────────────────────────────────────────────────────────────────────────────────────────────────────────────
class _StateTable:
    def __init__(self, item=None, raises=False):
        self.item, self.raises = item, raises

    def get_item(self, Key):
        if self.raises:
            raise RuntimeError("ProvisionedThroughputExceededException (synthetic)")
        return {"Item": dict(self.item)} if self.item else {}


def test_a_missing_cursor_record_starts_from_initial_since_and_a_stored_one_is_returned(monkeypatch):
    from training import hevy_common as hc

    monkeypatch.setattr(hc, "_table", _StateTable())
    assert hc.load_since() == hc.INITIAL_SINCE
    monkeypatch.setattr(hc, "_table", _StateTable({"since_iso": "2026-12-01T10:00:00Z"}))
    assert hc.load_since() == "2026-12-01T10:00:00Z"


def test_a_failed_cursor_read_raises_and_never_restarts_from_2023(monkeypatch):
    from training import hevy_common as hc

    monkeypatch.setattr(hc, "_table", _StateTable(raises=True))
    with pytest.raises(hc.HevyStateUnread, match="refusing to restart"):
        hc.load_since()


def test_the_poll_fails_the_run_on_an_unread_cursor_and_fetches_nothing(monkeypatch):
    import hevy_backfill_lambda as mod
    from training import hevy_common as hc

    fetched, health = [], []
    monkeypatch.setattr(hc, "_table", _StateTable(raises=True))
    monkeypatch.setattr(mod, "load_since", hc.load_since)
    monkeypatch.setattr(mod, "_HAS_AUTH_BREAKER", False)
    monkeypatch.setattr(mod, "_INGEST_HEALTH_AVAILABLE", True)
    monkeypatch.setattr(mod, "record_ingest_health", lambda table, src, log, **kw: health.append(kw), raising=False)
    monkeypatch.setattr(mod, "classify_error", lambda e: "transport", raising=False)
    monkeypatch.setattr(mod, "fetch_events_page", lambda *a, **k: fetched.append(a) or {"events": []})
    monkeypatch.setattr(mod, "save_since", lambda ts: pytest.fail("the cursor must not be written on an unread run"))
    with pytest.raises(hc.HevyStateUnread):
        mod.lambda_handler({}, None)
    assert fetched == [], "an unread cursor walked the feed (from INITIAL_SINCE, the 2023 full-history re-walk)"
    assert health and health[-1]["succeeded"] is False


# ── eng-13 ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_an_acknowledged_rename_that_did_not_land_is_never_recorded_as_archived(monkeypatch):
    from training import routine_repo

    from mcp import tools_hevy_routine as t
    from tests.hevy_identity_fakes import commit, install_commit_env, install_hevy, install_store, stored_ir

    install_store(monkeypatch)
    hevy = install_hevy(monkeypatch)
    install_commit_env(monkeypatch)
    stored_ir("r-silent", "2026-11-15")
    committed = commit("r-silent")
    assert committed["status"] == "committed", committed
    hevy_id = committed["hevy_routine_id"]
    shown = hevy.routines[hevy_id]["title"]
    before = routine_repo.get_current("r-silent")

    real = hevy.urlopen

    def ack_without_applying(req, timeout=30, max_attempts=None):
        """A 200 for the PUT that stores nothing — the #3718 shape (Hevy agreed it received a request)."""
        if req.get_method() == "PUT":
            from tests.hevy_identity_fakes import _Resp

            return _Resp({"routine": [hevy.routines[hevy_id]]})
        return real(req, timeout, max_attempts)

    from training import hevy_write_client as wc

    monkeypatch.setattr(wc, "urlopen_with_retry", ack_without_applying)
    out = t.tool_manage_hevy_routine({"action": "archive", "routine_id": "r-silent"})
    assert out.get("error_code") == "HEVY_WRITE_UNVERIFIED", out
    after = routine_repo.get_current("r-silent")
    assert (after.status, after.version) == (before.status, before.version), "an unverified rename recorded nothing"
    assert hevy.routines[hevy_id]["title"] == shown

    # the same archive, with Hevy applying the PUT, verifies and records the readback's updated_at
    monkeypatch.setattr(wc, "urlopen_with_retry", real)
    ok = t.tool_manage_hevy_routine({"action": "archive", "routine_id": "r-silent"})
    assert ok["status"] == "archived", ok
    done = routine_repo.get_current("r-silent")
    assert done.status == "archived" and done.hevy_updated_at == hevy.routines[hevy_id]["updated_at"]


# ── cardio-8 ──────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def _public_charter(monkeypatch):
    from training import training_charter as tc

    monkeypatch.delenv(tc.PRIVATE_ENV_VAR, raising=False)
    monkeypatch.setattr(tc, "_from_s3", lambda key: None)
    tc.reset_cache()
    yield
    tc.reset_cache()


def _walking_fixture(tmt, sunday, weeks, hours, notes):
    strava = [
        {
            "date": tmt.mt.shift(sunday, -7 * k - 2),
            "activities": [{"type": "Walk", "sport_type": "Walk", "moving_time_seconds": hours * 3600}],
        }
        for k in range(weeks)
    ]
    hevy = [{"date": day, "exercises": [{"name": "Calf Raise", "notes": text, "sets": []}]} for day, text in notes]
    return strava, hevy


def test_a_dismissed_lower_leg_note_no_longer_breaks_its_walking_week(_public_charter):
    from training import training_charter as tc, training_context_registry as tcr

    from mcp import tools_may_tracker as tmt

    weeks = int(tc.charter_value("gated_movements.running.walking_weeks"))
    hours = int(float(tc.charter_value("gated_movements.running.walking_hours_per_wk"))) + 1
    sunday = "2027-02-28"
    pain_day = tmt.mt.shift(sunday, -7 * (weeks - 1) - 1)  # in the oldest week
    strava, hevy = _walking_fixture(tmt, sunday, weeks, hours, [(pain_day, "sharp pain in my left shin")])

    undismissed = tmt.running_inputs(sunday, strava, hevy)
    assert [w["pain_flag"] for w in undismissed["walking_weeks"]] == [False] * (weeks - 1) + [True]

    dismissal = tcr.build_dismissal_record(
        site="left shin", dismissed_on=tmt.mt.shift(pain_day, 1), words="the shin is fine", movements=["Calf Raise"],
        flag_note_date=pain_day, recorded_at=tmt.mt.shift(pain_day, 1) + "T08:00:00Z",
    )  # fmt: skip
    got = tmt.running_inputs(sunday, strava, hevy, [dismissal])
    assert [w["pain_flag"] for w in got["walking_weeks"]] == [False] * weeks, "the dismissed note still broke its week"

    # a later note on the same site re-arms the flag: that week is flagged again, the dismissed one stays clear
    rearm_day = tmt.mt.shift(sunday, -2)
    strava, hevy = _walking_fixture(
        tmt, sunday, weeks, hours, [(pain_day, "sharp pain in my left shin"), (rearm_day, "left shin pain again")]
    )
    rearmed = tmt.running_inputs(sunday, strava, hevy, [dismissal])
    assert [w["pain_flag"] for w in rearmed["walking_weeks"]] == [True] + [False] * (weeks - 1)
