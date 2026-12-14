"""tests/test_ledger_reset_provenance_6594.py — the ledger's roll-up rows have a class, and the reset stamps by it (#6594).

WHAT WAS OPEN
  `deploy/restart_ledger_reset.py::main` was the last line of the #3599 scoped-writer waiver
  ledger. It writes three rows on `USER#matthew#SOURCE#ledger`, and the whole partition was one
  SOURCE_CLASS entry (EXPERIMENT_SCOPED). So `experiment_stamp_for` would have put one cycle's
  label on `LIFETIME#aggregate`, which is the sum over every cycle.

WHAT IS PROVED HERE
  1. The taxonomy records a class per sk (`phase_taxonomy.SOURCE_SK_CLASS`): LIFETIME# is
     CROSS_PHASE, CYCLE_TOTALS# is EXPERIMENT_SCOPED on purpose, TOTALS#current / LEDGER# keep the
     partition default. Every other SOURCE partition is unaffected.
  2. The reclass mints no nightly finding. The live rows' shapes (read-only query, 2026-12-12:
     LIFETIME with no provenance attribute, 16 CYCLE_TOTALS rows with `cycle` only, TOTALS#current
     with none) leave the #3915 inverse census empty for the family. Synthetic values, real shapes.
  3. The writer's three puts carry exactly what `experiment_stamp_for` returns for their class and
     date: no stamp on LIFETIME, the closing run's `pilot` + cycle on CYCLE_TOTALS (the explicit
     --closing-cycle still wins), and the opening run's phase + cycle on TOTALS#current, which
     `singleton_visible` passes. That last one is read-neutral by construction.
  4. A dry run writes nothing.

Every expected stamp is derived from `experiment_stamp_for` / `cycle_for_date` under the same
pinned genesis and registry. No phase or cycle is pinned to a literal that a clock could move
(#4848). AWS is unreachable: boto3 is replaced on the module, and the CLI config points at
os.devnull. Run `main()` in-process, never the script, so the prod-write guard is not involved.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "lambdas") not in sys.path:
    sys.path.insert(0, str(ROOT / "lambdas"))

from common import constants  # noqa: E402
from experiment import (
    phase_taxonomy as tax,  # noqa: E402
    pk_census,  # noqa: E402
)
from experiment.phase_filter import singleton_visible  # noqa: E402

LEDGER_PK = "USER#matthew#SOURCE#ledger"

# A synthetic two-cycle world: cycle 1 closes, cycle 2 opens on GENESIS. Far from any real date.
GENESIS = "2031-03-03"
REGISTRY = {1: "2031-01-06", 2: GENESIS}
CLOSING = 1


def _load_reset_module():
    spec = importlib.util.spec_from_file_location("restart_ledger_reset_6594", ROOT / "deploy" / "restart_ledger_reset.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── 1. the classes ────────────────────────────────────────────────────────────
def test_the_ledger_partition_is_classed_per_sk():
    assert tax.classify(LEDGER_PK, "LIFETIME#aggregate") == tax.CROSS_PHASE
    assert tax.classify(LEDGER_PK, "CYCLE_TOTALS#017") == tax.EXPERIMENT_SCOPED
    assert tax.classify(LEDGER_PK, "TOTALS#current") == tax.EXPERIMENT_SCOPED
    assert tax.classify(LEDGER_PK, "LEDGER#2031-02-01#x") == tax.EXPERIMENT_SCOPED
    # the class decides the stamp: none at all on the all-cycles row
    assert tax.experiment_stamp_for(LEDGER_PK, "LIFETIME#aggregate", as_of=GENESIS) == {}
    assert tax.should_phase_stamp(LEDGER_PK, "CYCLE_TOTALS#017")
    # and a stamp that did land on LIFETIME would be reported, never silently allowed
    assert tax.forbidden_provenance(LEDGER_PK, "LIFETIME#aggregate", {"cycle": 3}) == ["cycle"]


def test_the_per_sk_rule_is_scoped_to_its_own_source():
    """A `LIFETIME#` sk on any other SOURCE partition takes that partition's class, never the ledger's."""
    assert set(tax.SOURCE_SK_CLASS) == {"ledger"}
    assert tax.classify("USER#matthew#SOURCE#insights", "LIFETIME#aggregate") == tax.SOURCE_CLASS["insights"]
    for source, rules in tax.SOURCE_SK_CLASS.items():
        assert source in tax.SOURCE_CLASS, f"{source}: a per-sk rule needs the partition's default class too"
        for prefix, cls in rules:
            assert prefix.endswith("#") and cls in tax.VALID_CLASSES, (source, prefix, cls)


# ── 2. the reclass mints no nightly finding ───────────────────────────────────
LIVE_SHAPES = [
    {"pk": LEDGER_PK, "sk": "LIFETIME#aggregate"},
    *({"pk": LEDGER_PK, "sk": f"CYCLE_TOTALS#{n:03d}", "cycle": n} for n in range(2, 18)),
    {"pk": LEDGER_PK, "sk": "TOTALS#current"},
]


def test_the_live_shapes_leave_the_inverse_census_empty():
    out = pk_census.scoped_stamp_audit([LIVE_SHAPES], genesis=constants.EXPERIMENT_START_DATE)
    assert "SOURCE#ledger" not in out["inverse_census"], out["inverse_census"]
    assert out["unruled_provenance"] == {}
    assert out["wrongly_stamped"] == [] and out["mis_stamped"] == {}


def test_the_census_would_see_cycle_totals_if_it_were_cross_phase(monkeypatch):
    """Must-fail control for the test above: the same 16 rows, classed CROSS_PHASE, ARE an unruled finding.
    That is why CYCLE_TOTALS# stays scoped (the #3915 rulings are owner-ruled)."""
    monkeypatch.setitem(tax.SOURCE_SK_CLASS, "ledger", (("LIFETIME#", tax.CROSS_PHASE), ("CYCLE_TOTALS#", tax.CROSS_PHASE)))
    out = pk_census.scoped_stamp_audit([LIVE_SHAPES], genesis=constants.EXPERIMENT_START_DATE)
    assert out["inverse_census"]["SOURCE#ledger"]["rows"] == 16
    assert out["inverse_census"]["SOURCE#ledger"]["verdict"] == pk_census.UNRULED


# ── 3. the writer ─────────────────────────────────────────────────────────────
class _Table:
    def __init__(self, txns, totals, lifetime):
        self.txns, self.totals, self.lifetime = txns, totals, lifetime
        self.puts: list = []
        self.updates: list = []

    def query(self, **_kw):
        return {"Items": list(self.txns)}

    def get_item(self, Key):
        row = {"TOTALS#current": self.totals, "LIFETIME#aggregate": self.lifetime}.get(Key["sk"])
        return {"Item": dict(row)} if row else {}

    def put_item(self, Item):
        self.puts.append(Item)
        return {}

    def update_item(self, **kw):
        self.updates.append(kw)
        return {}


class _Boto3:
    def __init__(self, table):
        self._table = table

    def resource(self, *_a, **_kw):
        table = self._table

        class _Resource:
            def Table(self, _name):  # noqa: N802 — boto3's spelling
                return table

        return _Resource()

    def client(self, *_a, **_kw):
        raise AssertionError("the explicit --closing-cycle path must not read SSM")


@pytest.fixture
def reset(monkeypatch):
    monkeypatch.setenv("AWS_CONFIG_FILE", os.devnull)
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", os.devnull)
    # The pipeline regenerates constants (step 3) and appends the registry (step 2b) before this
    # step runs; pin both to the synthetic world so stamp and expectation share one genesis.
    monkeypatch.setattr(constants, "EXPERIMENT_START_DATE", GENESIS)
    monkeypatch.setitem(tax._GENESES_CACHE, "value", dict(REGISTRY))
    mod = _load_reset_module()
    table = _Table(
        txns=[{"pk": LEDGER_PK, "sk": "LEDGER#2031-02-01#a"}],
        totals={"total_donated_usd": 10, "total_bounties_usd": 10, "total_punishments_usd": 0, "bounty_count": 1},
        lifetime={"total_donated_usd": 5, "total_bounties_usd": 5, "total_punishments_usd": 0, "bounty_count": 1},
    )
    monkeypatch.setattr(mod, "boto3", _Boto3(table))
    return mod, table


def _run(mod, monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["restart_ledger_reset.py", *argv])
    assert mod.main() == 0


def test_the_three_puts_carry_the_class_gated_stamp(reset, monkeypatch):
    mod, table = reset
    _run(mod, monkeypatch, "--apply", "--closing-cycle", str(CLOSING))
    by_sk = {p["sk"]: p for p in table.puts}
    assert set(by_sk) == {"LIFETIME#aggregate", f"CYCLE_TOTALS#{CLOSING:03d}", "TOTALS#current"}

    lifetime = by_sk["LIFETIME#aggregate"]
    assert "phase" not in lifetime and "cycle" not in lifetime  # CROSS_PHASE: no stamp at all

    closing_last_day = (date.fromisoformat(GENESIS) - timedelta(days=1)).isoformat()
    archive = by_sk[f"CYCLE_TOTALS#{CLOSING:03d}"]
    assert archive["phase"] == constants.EXPERIMENT_PHASE_PRIOR
    assert archive["cycle"] == CLOSING == tax.cycle_for_date(closing_last_day, REGISTRY)

    opening = by_sk["TOTALS#current"]
    expected = tax.experiment_stamp_for(LEDGER_PK, "TOTALS#current", as_of=GENESIS)
    assert {k: opening[k] for k in ("phase", "cycle")} == expected
    assert opening["phase"] == constants.EXPERIMENT_PHASE_CURRENT
    assert opening["cycle"] == tax.cycle_for_date(GENESIS, REGISTRY) == CLOSING + 1
    assert opening["total_donated_usd"] == 0 and opening["reset_cycle"] == CLOSING
    # Read-neutral: the stamped accumulator passes the singleton read every current-run reader uses.
    assert singleton_visible(opening)


def test_the_explicit_closing_cycle_wins_over_the_registry(reset, monkeypatch, capsys):
    """#951: the pipeline's --closing-cycle is authoritative. A registry that disagrees is reported, never written."""
    mod, table = reset
    _run(mod, monkeypatch, "--apply", "--closing-cycle", "7")
    archive = next(p for p in table.puts if p["sk"].startswith("CYCLE_TOTALS#"))
    assert archive["sk"] == "CYCLE_TOTALS#007" and archive["cycle"] == 7
    assert "WARN: closing cycle 7" in capsys.readouterr().out


def test_a_dry_run_writes_nothing_and_prints_the_provenance(reset, monkeypatch, capsys):
    mod, table = reset
    _run(mod, monkeypatch, "--closing-cycle", str(CLOSING))
    assert table.puts == [] and table.updates == []
    out = capsys.readouterr().out
    assert "provenance LIFETIME#aggregate" in out and "class forbids a stamp" in out
    assert "provenance TOTALS#current" in out
