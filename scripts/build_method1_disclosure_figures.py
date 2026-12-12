#!/usr/bin/env python3
"""scripts/build_method1_disclosure_figures.py — the figures of the two method 1 disclosures (#6408).

Owner decision 6 (2026-12-11, ``docs/PREDICTIONS_METHOD_V2.md``): both disclosure wordings are approved as drafted, and
this read-only command computes their figures from the stored method 1 ledger. The output is exactly the keys the
reader expects (``web.site_api_structured._M1_KEYS``, rendered by ``www/src/lib/structured.js::earlierBlock``) and is
committed as ``web.site_api_structured.METHOD_1_FIGURES``. Committing the figures does NOT publish them: nothing is
served while the method 2 public switch ``PUBLIC_LIVE`` is off (owner decision 7).

READ-ONLY. DynamoDB ``Query`` only; no write, no model call. Counts and whole-number percentages only — no reading, no
metric value and no call text leaves this command.

THE POPULATIONS (fixed by the 2026-11-29 review the owner approved; the site's own functions decide each one):

  PUBLIC RECORD  every ``PREDICTION#`` row of the coach seats (the operational seats + the retired one) that
                 ``common.prediction_publication.classify_call`` classes PUBLIC and that is visible in the current
                 cycle (``experiment.phase_filter.singleton_visible``).
  EVER GRADED    a public-record row whose FIRST grade (``original_grade.status`` when a correction kept one, else its
                 status) or whose current status is right ("confirmed") or wrong ("refuted").
  REMOVED        an ever-graded row whose current status is neither: it left the graded set under a later rule.
  GRADED NOW     ``coach.coach_record.decided_rows`` over the public rows, genesis = ``EXPERIMENT_START_DATE`` — the
                 set ``/api/calibration`` counts; "right" is ``coach_record.graded_status == "confirmed"``.
  NUMBER CALLS   graded-now calls with ``evaluation.type == "point"`` drawn from commentary (no ``source``).
  REPETITION     a number call whose stated figure is within ``REPEAT_TOLERANCE`` of a forecast-engine point issued
                 for that metric on the call's filing day (``USER#matthew#SOURCE#forecast`` / ``FORECAST#``).

Usage:
    python3 scripts/build_method1_disclosure_figures.py            # print the figures as JSON
    python3 scripts/build_method1_disclosure_figures.py --write    # and rewrite METHOD_1_FIGURES in the reader module
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from decimal import Decimal
from typing import Any, Callable, Iterable, Mapping, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
_LAMBDAS = os.path.join(_REPO, "lambdas")
if _LAMBDAS not in sys.path:
    sys.path.insert(0, _LAMBDAS)

from coach import coach_record  # noqa: E402
from coach.persona_registry import OPERATIONAL_COACH_IDS, RETIRED_COACH_IDS  # noqa: E402
from common import prediction_publication as PP  # noqa: E402
from experiment.phase_filter import singleton_visible  # noqa: E402

TABLE_NAME = "life-platform"
REGION = "us-west-2"
FORECAST_PK = "USER#matthew#SOURCE#forecast"
READER_MODULE = os.path.join(_LAMBDAS, "web", "site_api_structured.py")

#: The reader's keys, in its order (``web.site_api_structured._M1_KEYS``; a test pins the two together).
KEYS = (
    "as_of",
    "number_calls",
    "repeating_engine",
    "ever_graded",
    "removed",
    "removed_wrong",
    "removed_right",
    "first_pct",
    "now_n",
    "now_pct",
)
RIGHT, WRONG = "confirmed", "refuted"
GRADES = (RIGHT, WRONG)
#: A coach number call's metric -> the forecast engine's name for the same metric.
ENGINE_METRIC = {"recovery_score": "recovery_pct", "sleep_duration_hours": "sleep_hours", "weight_lbs": "weight_lbs"}
#: "The same figure": within this of an engine point (the approved review's rule).
REPEAT_TOLERANCE = 0.15


def seats() -> list:
    return list(OPERATIONAL_COACH_IDS) + [c for c in RETIRED_COACH_IDS if c not in OPERATIONAL_COACH_IDS]


def _plain(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, Mapping):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_plain(x) for x in v]
    return v


def first_grade(row: Mapping) -> Optional[str]:
    return (row.get("original_grade") or {}).get("status") or row.get("status")


def _pct(part: int, whole: int) -> Optional[int]:
    return round(100 * part / whole) if whole else None


def compute(
    rows_by_pk: Mapping[str, Iterable[Mapping]],
    forecasts: Iterable[Mapping],
    *,
    as_of: str,
    genesis: str,
    classify: Callable[[str, Mapping], tuple] = PP.classify_call,
) -> dict:
    """The figures, from the ledger rows of each seat (``{"COACH#<id>": rows}``) and the forecast engine's rows. Pure."""
    public: list = []
    now: list = []
    for pk, rows in rows_by_pk.items():
        pub = [dict(r) for r in rows if classify(pk, r)[0] == PP.PUBLIC]
        public += [r for r in pub if singleton_visible(r)]
        now += coach_record.decided_rows(pub, genesis=genesis)
    ever = [r for r in public if first_grade(r) in GRADES or r.get("status") in GRADES]
    gone = [r for r in ever if r.get("status") not in GRADES]

    points: dict = defaultdict(list)
    for f in forecasts:
        if f.get("point") is not None:
            points[(f.get("metric"), f.get("issued_date"))].append(float(f["point"]))
    number = [r for r in now if (r.get("evaluation") or {}).get("type") == "point" and not r.get("source")]
    same = 0
    for r in number:
        ev = r["evaluation"]
        pts = points.get((ENGINE_METRIC.get(ev.get("metric")), r.get("created_date")), [])
        try:
            stated = float(ev.get("threshold"))
        except (TypeError, ValueError):
            continue  # a number call with no readable figure repeats nothing
        same += any(abs(stated - p) <= REPEAT_TOLERANCE for p in pts)

    right_first = sum(1 for r in ever if first_grade(r) == RIGHT)
    right_now = sum(1 for r in now if coach_record.graded_status(r) == RIGHT)
    out = {
        "as_of": as_of,
        "number_calls": len(number),
        "repeating_engine": same,
        "ever_graded": len(ever),
        "removed": len(gone),
        "removed_wrong": sum(1 for r in gone if first_grade(r) == WRONG),
        "removed_right": sum(1 for r in gone if first_grade(r) == RIGHT),
        "first_pct": _pct(right_first, len(ever)),
        "now_n": len(now),
        "now_pct": _pct(right_now, len(now)),
    }
    return {k: out[k] for k in KEYS}


# ── the read (DynamoDB Query only) ───────────────────────────────────────────────────────────────
def _query(table: Any, pk: str, prefix: str) -> list:
    from boto3.dynamodb.conditions import Key

    out, kw = [], {"KeyConditionExpression": Key("pk").eq(pk) & Key("sk").begins_with(prefix)}
    while True:
        r = table.query(**kw)
        out += [_plain(i) for i in r.get("Items", [])]
        if "LastEvaluatedKey" not in r:
            return out
        kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]


def read_live(table: Any) -> tuple:
    rows = {f"COACH#{s}": _query(table, f"COACH#{s}", "PREDICTION#") for s in seats()}
    return rows, _query(table, FORECAST_PK, "FORECAST#")


# ── the committed literal ────────────────────────────────────────────────────────────────────────
_LITERAL = re.compile(r"^METHOD_1_FIGURES = (?:None|\{\n.*?^\})$", re.MULTILINE | re.DOTALL)


def render(figs: Mapping) -> str:
    """``METHOD_1_FIGURES = {...}`` in the exploded form black keeps (one key per line, trailing comma)."""
    body = "".join(f"    {json.dumps(k)}: {json.dumps(figs[k])},\n" for k in KEYS)
    return "METHOD_1_FIGURES = {\n" + body.replace(": null,", ": None,") + "}"


def replace_literal(source: str, figs: Mapping) -> str:
    """The reader module's text with its one ``METHOD_1_FIGURES`` assignment replaced. Refuses anything but one."""
    found = _LITERAL.findall(source)
    if len(found) != 1:
        raise ValueError(f"expected exactly one METHOD_1_FIGURES assignment, found {len(found)}")
    return _LITERAL.sub(lambda _m: render(figs), source, count=1)


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--write", action="store_true", help="rewrite METHOD_1_FIGURES in lambdas/web/site_api_structured.py")
    args = ap.parse_args(argv)

    import boto3
    from common.constants import EXPERIMENT_START_DATE
    from common.pacific_time import pacific_today

    table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE_NAME)
    rows, forecasts = read_live(table)
    figs = compute(rows, forecasts, as_of=pacific_today(), genesis=EXPERIMENT_START_DATE)
    print(json.dumps(figs, indent=1))
    if any(figs[k] is None for k in KEYS):
        print("a figure is empty (no graded calls): nothing written", file=sys.stderr)
        return 2
    if args.write:
        with open(READER_MODULE, encoding="utf-8") as fh:
            src = fh.read()
        with open(READER_MODULE, "w", encoding="utf-8") as fh:
            fh.write(replace_literal(src, figs))
        print(f"wrote METHOD_1_FIGURES to {os.path.relpath(READER_MODULE, _REPO)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
