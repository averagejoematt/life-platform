"""tests/test_scoped_writer_stamps_6591.py — the nine #3599 residue writers stamp at write time (#6591).

WHY THIS FILE EXISTS
  `ledgers/scoped_writer_residue_3599.py` waived ten writers that land rows on EXPERIMENT_SCOPED
  `USER#matthew#SOURCE#*` partitions without a write-time stamp, all expiring 2026-12-31 (it
  would have red-mained 2027-01-01). Nine were drained by routing their put through
  `experiment_stamp_for`. `tests/test_scoped_writer_provenance_guard_3599.py` proves each one
  CALLS the stamp (AST). This file proves what the call does to the row the writer actually puts:

  1. in-cycle (today, after genesis) the row carries exactly the class-gated stamp — the current
     phase, which `with_phase_filter` / `singleton_visible` already pass, plus the cycle. So the
     change is read-neutral in-cycle: the only new attribute a reader sees is `cycle`;
  2. a countdown-window write (the write date before `EXPERIMENT_START_DATE`) is stamped `pilot`,
     never the experiment it precedes. That is #3598's defect, and the hand-stamped
     `coach_panel_podcast._state_write` used to write exactly that shape (a constant
     `phase="experiment"`);
  3. `challenge_generator.store_challenge`'s collision path: a tombstoned prior-cycle row is
     treated as absent, and the re-issued challenge carries THIS cycle's stamp;
  4. `chronicle_approve._commit_recap` keeps #3485's contract: the installment's own phase/cycle
     still wins over the write-time floor (tests/test_reset_writer_contract_3598.py holds the
     archived-installment half).

Every expected stamp comes from `experiment_stamp_for` itself, called under the same clock. No
cycle number or phase is pinned to a literal that a live clock could move (#4848). Fixtures are
synthetic.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import date, timedelta

import pytest

for _k, _v in {
    "TABLE_NAME": "life-platform-test",
    "S3_BUCKET": "matthew-life-platform",
    "USER_ID": "matthew",
    "AWS_REGION": "us-west-2",
    "AWS_DEFAULT_REGION": "us-west-2",
    "EMAIL_RECIPIENT": "test@example.com",
    "EMAIL_SENDER": "noreply@example.com",
}.items():
    os.environ.setdefault(_k, _v)

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(_REPO, "lambdas"), os.path.join(_REPO, "lambdas", "emails")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from common.constants import EXPERIMENT_PHASE_CURRENT, EXPERIMENT_START_DATE  # noqa: E402
from experiment import phase_taxonomy  # noqa: E402
from experiment.phase_filter import singleton_visible  # noqa: E402
from experiment.phase_taxonomy import experiment_stamp_for  # noqa: E402

PK = "USER#matthew#SOURCE#"
_LOG = logging.getLogger("test_scoped_writer_stamps_6591")
PRE_GENESIS = (date.fromisoformat(EXPERIMENT_START_DATE) - timedelta(days=2)).isoformat()


class _Table:
    """Captures every put; `get_item` answers with `existing` (default: no row)."""

    def __init__(self, existing=None):
        self.puts: list = []
        self.existing = existing

    def put_item(self, **kwargs):
        self.puts.append(kwargs["Item"])
        return {}

    def get_item(self, **_kwargs):
        return {"Item": self.existing} if self.existing else {}


@pytest.fixture(autouse=True)
def _no_s3(monkeypatch):
    """store_installment archives the stored text to S3 (fail-soft). A test never reaches S3."""
    from common import qa_archive

    monkeypatch.setattr(qa_archive, "archive_text", lambda *a, **kw: None)


def _stamp_of(item: dict) -> dict:
    return {k: item[k] for k in ("phase", "cycle") if k in item}


# ── one runner per drained writer: (pk, sk, as_of) -> the Items it put ───────────────────────


def _run_anomaly(monkeypatch):
    import anomaly_detector_lambda as anomaly

    t = _Table()
    monkeypatch.setattr(anomaly, "table", t)
    day = phase_taxonomy._write_date()
    anomaly.write_anomaly_record(day, [], False, "synthetic", "low")
    return t.puts, {"as_of": day}


def _run_recap(monkeypatch):
    import chronicle_recap

    t = _Table()
    day = phase_taxonomy._write_date()
    chronicle_recap._write_recap({"story_so_far": "synthetic", "as_of": day}, day, _g={"USER_ID": "matthew", "table": t, "logger": _LOG})
    return t.puts, {}


def _run_installment(monkeypatch):
    import chronicle_store

    t = _Table()
    ok = chronicle_store.store_installment(
        "2030-01-02",
        3,
        "A synthetic week",
        "",
        "Synthetic body.",
        "<p>Synthetic body.</p>",
        [],
        False,
        _g={"table": t, "USER_ID": "matthew", "logger": _LOG},
    )
    assert ok is True
    return t.puts, {}


def _run_raw_cache(monkeypatch):
    import chronicle_store

    t = _Table()
    chronicle_store.write_raw_cache("2030-01-02", 3, "synthetic raw text", _g={"table": t, "USER_ID": "matthew", "logger": _LOG})
    return t.puts, {}


def _run_nutrition(monkeypatch):
    import nutrition_review_lambda as nr

    t = _Table()
    monkeypatch.setattr(nr, "table", t)
    day = phase_taxonomy._write_date()
    nr.store_weekly_summary({"this_end": day}, {"complete_days": 5})
    return t.puts, {"as_of": day}


def _run_show_memory(monkeypatch):
    from emails import podcast_script_v2 as psv2

    t = _Table()
    psv2.write_show_memory(t, "matthew", _LOG, 3, "Synthetic title", "a quote", "coach_x", "Coach X", "a bet")
    return t.puts, {}


def _run_panel_state(monkeypatch):
    from emails import coach_panel_podcast_lambda as panel

    t = _Table()
    monkeypatch.setattr(panel, "table", t)
    panel._state_write({"last_episode": {"week": 3}})
    return t.puts, {}


def _run_challenge(monkeypatch):
    from intelligence import challenge_generator_lambda as chg

    t = _Table()
    monkeypatch.setattr(chg, "table", t)
    chg.store_challenge({"name": "Synthetic walk", "domain": "movement", "difficulty": "easy", "duration_days": 7})
    return t.puts, {}


WRITERS = {
    "anomaly_detector_lambda.write_anomaly_record": _run_anomaly,
    "chronicle_recap._write_recap": _run_recap,
    "chronicle_store.store_installment": _run_installment,
    "chronicle_store.write_raw_cache": _run_raw_cache,
    "nutrition_review_lambda.store_weekly_summary": _run_nutrition,
    "podcast_script_v2.write_show_memory": _run_show_memory,
    "coach_panel_podcast_lambda._state_write": _run_panel_state,
    "challenge_generator_lambda.store_challenge": _run_challenge,
}


def test_every_drained_writer_puts_the_class_gated_stamp_in_cycle_and_pilot_in_the_countdown(monkeypatch):
    """One gate over the drained set (not one per writer). It reports every offender at once.

    In-cycle: each put row's phase/cycle equal `experiment_stamp_for(pk, sk, …)` under the same
    clock, and that phase is the current one, so `singleton_visible` passes the row as it passed
    the unstamped one. Countdown: with the write date moved before genesis, every row is `pilot`,
    and the hardcoded constant phase is gone."""
    offenders: list = []
    for name, run in WRITERS.items():
        puts, kw = run(monkeypatch)
        if not puts:
            offenders.append(f"{name}: wrote nothing")
            continue
        for item in puts:
            want = experiment_stamp_for(item["pk"], item["sk"], **kw)
            if not want:
                offenders.append(f"{name}: {item['pk']} {item['sk']} is not stamp-eligible — the fixture is not the wire")
            elif _stamp_of(item) != want:
                offenders.append(f"{name}: {item['sk']} put {_stamp_of(item)} — the class-gated stamp is {want}")
            elif item["phase"] != EXPERIMENT_PHASE_CURRENT or not singleton_visible(item):
                offenders.append(f"{name}: {item['sk']} in-cycle write is not visible ({_stamp_of(item)})")
    assert len(WRITERS) == 8, "the drained set is eight writers here plus _commit_recap below"
    assert not offenders, "in-cycle stamps:\n  " + "\n  ".join(offenders)

    # The countdown window: the write's own date is before genesis. The DATE#-keyed writers are
    # dated by their row (as_of), so they move with the day they are handed. Every other writer
    # is dated by the write.
    monkeypatch.setattr(phase_taxonomy, "_write_date", lambda: PRE_GENESIS)
    countdown: list = []
    for name, run in WRITERS.items():
        puts, _kw = run(monkeypatch)
        for item in puts:
            if item.get("phase") != "pilot":
                countdown.append(f"{name}: {item['sk']} written {PRE_GENESIS} (pre-genesis) carries phase={item.get('phase')!r}")
    assert not countdown, "a countdown-window write must be pilot (#3598):\n  " + "\n  ".join(countdown)


def test_a_tombstoned_prior_cycle_challenge_is_reissued_with_this_cycles_stamp(monkeypatch):
    """store_challenge's collision path: a wiped prior-cycle row with the same sk is absent to the
    dedup check (`singleton_visible`), and the put that re-issues it carries the current stamp
    and none of the tombstone attributes. A live (current) row with the same sk is still
    skipped, which is the control."""
    from intelligence import challenge_generator_lambda as chg

    tomb = {"tombstone": True, "phase": "pilot", "cycle": 1, "status": "candidate"}
    t = _Table(existing=tomb)
    monkeypatch.setattr(chg, "table", t)
    chg.store_challenge({"name": "Synthetic walk", "domain": "movement"})
    assert len(t.puts) == 1, t.puts
    item = t.puts[0]
    assert _stamp_of(item) == experiment_stamp_for(item["pk"], item["sk"])
    assert "tombstone" not in item and singleton_visible(item)

    live = _Table(existing={"phase": EXPERIMENT_PHASE_CURRENT, "status": "candidate"})
    monkeypatch.setattr(chg, "table", live)
    assert chg.store_challenge({"name": "Synthetic walk", "domain": "movement"}) is None and live.puts == []


@pytest.mark.parametrize("installment_phase", [None, "pilot"])
def test_commit_recap_floor_is_the_stamp_and_the_installments_provenance_wins(installment_phase, monkeypatch):
    """`_commit_recap`: with no installment provenance the recap carries the write-time stamp;
    with one (an archived installment is `pilot`) the installment's phase and cycle win,
    which is #3485's rule that a recap's cycle is its installment's cycle."""
    import chronicle_approve_lambda as approve

    t = _Table()
    monkeypatch.setattr(approve, "table", t)
    item = {"sk": "DATE#2030-01-02", "date": "2030-01-02", "draft_recap_json": json.dumps({"story_so_far": "synthetic"})}
    if installment_phase:
        item.update(phase=installment_phase, cycle=1)
    approve._commit_recap(item)
    assert {w["sk"] for w in t.puts} == {"RECAP#2030-01-02", "RECAP#latest"}
    want = {"phase": installment_phase, "cycle": 1} if installment_phase else experiment_stamp_for(approve.CHRONICLE_PK, "RECAP#latest")
    assert all(_stamp_of(w) == want for w in t.puts), [_stamp_of(w) for w in t.puts]
