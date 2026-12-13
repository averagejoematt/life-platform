#!/usr/bin/env python3
"""
restart_ledger_reset.py — reset the accountability ledger to $0 for a new run,
WITHOUT destroying history (ADR-077 decision F).

The ledger lives at pk=USER#matthew#SOURCE#ledger: LEDGER#<ts> transaction
records + a TOTALS#current aggregate that /api/ledger reads DIRECTLY (it does
not honour tombstones for the ledger). An experiment restart must zero
TOTALS#current so the new run starts at $0 — but "nothing is ever deleted":

  1. Roll the closing run's TOTALS#current into a durable LIFETIME#aggregate
     (cross_phase — never wiped), with a per-cycle breakdown. Lifetime-donated
     dollars is the strongest accountability anchor and must survive every reset.
  2. TOMBSTONE the LEDGER# transactions (+ phase=pilot + cycle=N) instead of
     hard-deleting them — they stay queryable as cycle history, hidden from the
     current run's views.
  3. Zero TOTALS#current for the fresh run.

Dry-run default; pass --apply to commit. Idempotent (safe to re-run).

    python3 deploy/restart_ledger_reset.py            # dry-run
    python3 deploy/restart_ledger_reset.py --apply    # commit
    python3 deploy/restart_ledger_reset.py --apply --closing-cycle 5

Cycle semantics (#951): the CYCLE_TOTALS# row + tombstone stamps describe the
CLOSING run, per this docstring and ADR-077. The restart pipeline bumps SSM
/life-platform/experiment-cycle right after the intelligence wipe — BEFORE this
script runs — so reading SSM here mislabels the closing totals with the NEW
cycle number (the 2026-07-11 reset archived cycle-4's closing totals as
CYCLE_TOTALS#005/cycle=5 while the wipe's tombstones said cycle=4). Pass
--closing-cycle explicitly (the pipeline now does); the SSM read remains only
as the standalone-invocation fallback.

Write-time provenance (#6594): every put goes through
`phase_taxonomy.experiment_stamp_for`, which reads the row's class from the taxonomy
(`SOURCE_SK_CLASS["ledger"]`) and returns `{}` where the class forbids a stamp. Both
dates come from ONE anchor, the opening run's genesis (`EXPERIMENT_START_DATE`, which
the pipeline regenerates at step 3, before this step runs):

  * LIFETIME#aggregate  CROSS_PHASE          -> no stamp at all. It spans every cycle.
  * CYCLE_TOTALS#<NNN>  EXPERIMENT_SCOPED    -> stamped as of the CLOSING run's last day
                                               (genesis - 1): `phase=pilot` + that run's
                                               cycle. The explicit `cycle` (#951's
                                               --closing-cycle) is written last and wins.
  * TOTALS#current      EXPERIMENT_SCOPED    -> stamped as of the OPENING run's first day
                                               (genesis): the current phase + the new cycle.

TOTALS#current is the one deliberate choice. Stamped with the write's own date it would
read `pilot` + the closing cycle, because a reset writes it in the countdown window. But
every value on the row is zero: it holds no closing-run data, and it exists only as the
new run's opening balance, so its provenance is the run it opens. This is also read-
neutral. `/api/ledger` (`lambdas/web/site_api_ledger.py`) reads the row with a bare
`get_item`, and the current phase passes every current-phase filter, so the page shows
$0 between the reset and genesis exactly as it did before the stamp. A `pilot` stamp
would be invisible today and would hide the row from the first reader that adds
`singleton_visible`. That would be a product change made in a provenance pass.
"""

from __future__ import annotations

import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import boto3
from boto3.dynamodb.conditions import Key

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lambdas"))  # experiment/, common/ (the bundled tree)

TABLE = "life-platform"
REGION = "us-west-2"
LEDGER_PK = "USER#matthew#SOURCE#ledger"
SSM_CYCLE_PARAM = "/life-platform/experiment-cycle"
DEFAULT_CYCLE = 2

_MONEY_FIELDS = ("total_donated_usd", "total_bounties_usd", "total_punishments_usd")
_COUNT_FIELDS = ("bounty_count", "punishment_count")


def current_cycle() -> int:
    try:
        ssm = boto3.client("ssm", region_name=REGION)
        return int(ssm.get_parameter(Name=SSM_CYCLE_PARAM)["Parameter"]["Value"])
    except Exception:
        return DEFAULT_CYCLE


def _num(v) -> Decimal:
    try:
        return Decimal(str(v))
    except Exception:
        return Decimal(0)


def parse_closing_cycle(argv: list[str]) -> int | None:
    """Return the value of --closing-cycle N if present (supports = form), else None."""
    for i, arg in enumerate(argv):
        if arg == "--closing-cycle" and i + 1 < len(argv):
            return int(argv[i + 1])
        if arg.startswith("--closing-cycle="):
            return int(arg.split("=", 1)[1])
    return None


def _opening_genesis() -> str:
    """The genesis of the run this reset OPENS: `EXPERIMENT_START_DATE`, read when the step runs.

    Inside the pipeline that is the NEW genesis, because step 3 regenerates
    `lambdas/common/constants.py` before step 6b launches this script as a fresh process.
    Read lazily so a test can pin it."""
    from common.constants import EXPERIMENT_START_DATE

    return str(EXPERIMENT_START_DATE)[:10]


def _row_stamps(genesis: str) -> dict:
    """sk -> the write-time provenance for each row this reset puts (#6594).

    Every value comes from `experiment_stamp_for`, so the TAXONOMY decides whether a row
    takes a stamp at all. The `as_of` is the only thing chosen here, from one anchor (see
    the module docstring): the closing run's last day for its archive row, and the
    opening run's first day for the new run's zeroed accumulator."""
    from experiment.phase_taxonomy import experiment_stamp_for

    closing_last_day = (date.fromisoformat(genesis) - timedelta(days=1)).isoformat()
    return {
        "LIFETIME#aggregate": experiment_stamp_for(LEDGER_PK, "LIFETIME#aggregate", as_of=genesis),
        "CYCLE_TOTALS#": experiment_stamp_for(LEDGER_PK, "CYCLE_TOTALS#000", as_of=closing_last_day),
        "TOTALS#current": experiment_stamp_for(LEDGER_PK, "TOTALS#current", as_of=genesis),
    }


def main() -> int:
    apply = "--apply" in sys.argv
    explicit = parse_closing_cycle(sys.argv)
    # Explicit beats SSM: by the time the pipeline runs this step, SSM already
    # holds the NEW cycle (bumped right after the wipe) — see module docstring.
    cycle = explicit if explicit is not None else current_cycle()
    if explicit is None:
        print(f"  (no --closing-cycle passed — using SSM {SSM_CYCLE_PARAM}; correct only OUTSIDE the restart pipeline)")
    table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE)
    now_iso = datetime.now(timezone.utc).isoformat()

    txns: list[dict] = []
    lek = None
    while True:
        kw = dict(KeyConditionExpression=Key("pk").eq(LEDGER_PK) & Key("sk").begins_with("LEDGER#"))
        if lek:
            kw["ExclusiveStartKey"] = lek
        resp = table.query(**kw)
        txns.extend(resp.get("Items", []))
        lek = resp.get("LastEvaluatedKey")
        if not lek:
            break
    totals = table.get_item(Key={"pk": LEDGER_PK, "sk": "TOTALS#current"}).get("Item") or {}
    lifetime = table.get_item(Key={"pk": LEDGER_PK, "sk": "LIFETIME#aggregate"}).get("Item") or {}

    # Compute the rolled-forward lifetime aggregate (closing run's totals added in).
    new_lifetime = {f: _num(lifetime.get(f)) + _num(totals.get(f)) for f in _MONEY_FIELDS}
    new_counts = {f: int(_num(lifetime.get(f)) + _num(totals.get(f))) for f in _COUNT_FIELDS}

    print(
        f"ledger reset — cycle={cycle} — {len(txns)} transaction(s); "
        f"TOTALS#current {'present' if totals else 'absent'}; "
        f"LIFETIME#aggregate {'present' if lifetime else 'absent'}"
    )
    print("  closing-run totals: " + ", ".join(f"{f}={totals.get(f, 0)}" for f in _MONEY_FIELDS))
    print("  lifetime after roll-forward: " + ", ".join(f"{f}={new_lifetime[f]}" for f in _MONEY_FIELDS))
    genesis = _opening_genesis()
    stamps = _row_stamps(genesis)
    for sk, stamp in stamps.items():
        print(f"  provenance {sk:<20} {stamp or '{} (class forbids a stamp)'}  (opening genesis {genesis})")
    stamped_cycle = stamps["CYCLE_TOTALS#"].get("cycle")
    if stamped_cycle is not None and stamped_cycle != cycle:
        print(
            f"  WARN: closing cycle {cycle}, but the genesis registry puts the day before {genesis} in cycle {stamped_cycle}; {cycle} is written"
        )
    print(f"  mode: {'APPLY' if apply else 'DRY RUN (pass --apply to commit)'}")
    if not apply:
        print("  (dry run — nothing changed; would tombstone txns, roll LIFETIME, zero TOTALS)")
        return 0

    # 1. Roll the closing totals into the durable LIFETIME aggregate (+ per-cycle row).
    item = {**stamps["LIFETIME#aggregate"], "pk": LEDGER_PK, "sk": "LIFETIME#aggregate", "updated_at": now_iso}
    item.update({f: new_lifetime[f] for f in _MONEY_FIELDS})
    item.update({f: new_counts[f] for f in _COUNT_FIELDS})
    table.put_item(Item=item)
    table.put_item(
        Item={
            **stamps["CYCLE_TOTALS#"],
            "pk": LEDGER_PK,
            "sk": f"CYCLE_TOTALS#{cycle:03d}",
            "cycle": cycle,  # #951: the explicit closing cycle wins over the stamp's registry lookup
            "closed_at": now_iso,
            **{f: _num(totals.get(f)) for f in _MONEY_FIELDS},
            **{f: int(_num(totals.get(f))) for f in _COUNT_FIELDS},
        }
    )

    # 2. Tombstone the transactions (keep history, hide from current run).
    for x in txns:
        table.update_item(
            Key={"pk": LEDGER_PK, "sk": x["sk"]},
            UpdateExpression="SET tombstone = :t, tombstoned_at = :ts, #p = :ph, #cyc = :c",
            ExpressionAttributeNames={"#p": "phase", "#cyc": "cycle"},
            ExpressionAttributeValues={":t": True, ":ts": now_iso, ":ph": "pilot", ":c": cycle},
        )

    # 3. Zero TOTALS#current for the fresh run.
    table.put_item(
        Item={
            **stamps["TOTALS#current"],
            "pk": LEDGER_PK,
            "sk": "TOTALS#current",
            "total_donated_usd": 0,
            "total_bounties_usd": 0,
            "total_punishments_usd": 0,
            "bounty_count": 0,
            "punishment_count": 0,
            "reset_at": now_iso,
            "reset_reason": "experiment_restart",
            "reset_cycle": cycle,
        }
    )
    print(
        f"  ✓ rolled LIFETIME (donated=${new_lifetime['total_donated_usd']}); "
        f"tombstoned {len(txns)} txn(s) as cycle {cycle}; TOTALS#current zeroed → run starts at $0."
    )
    return 0


if __name__ == "__main__":
    from lib.prod_write_guard import install_prod_write_guard  # #6116: under a test runner, no real AWS write

    install_prod_write_guard()
    raise SystemExit(main())
