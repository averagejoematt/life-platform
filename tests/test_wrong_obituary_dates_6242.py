"""tests/test_wrong_obituary_dates_6242.py — a Wrong Feed card names the day the call was MADE (#6242).

THE DEFECT. /method/wrong/ printed one bare date on each obituary card: the LEARNING row's
``date``, which is the day the call was GRADED. A late re-grade made that read as nonsense —
the live card for a call made 2026-09-12 about 2026-09-13 was graded 2026-10-11 and printed
"REFUTED · 2026-10-11 · …  measured on September 13", i.e. a call apparently made four weeks
after the reading that refuted it. The reader-truth judge flagged exactly that (run
48925521322) and so would any reader. The data was right; the card did not say which date
it was showing. The fix serves the call's own day (``called_on``, the PREDICTION# ledger
row's ``created_date``) and labels both days.

Fixture values are synthetic (public repo); only the date shape mirrors the live row.
"""

import os
import sys

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
os.environ.setdefault("USER_ID", "matthew")
os.environ.setdefault("AWS_REGION", "us-west-2")

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_REPO, "lambdas"))

from web import site_api_foresight as fs  # noqa: E402

PID = "pred_20260912_synthetic_point_call"
LEARNING = {
    "pk": "COACH#physical_coach",
    "sk": f"LEARNING#2026-10-11#{PID}",
    "date": "2026-10-11",  # graded
    "prediction_id": PID,
    "status": "refuted",
    "evaluation_type": "point",
    "metric": "recovery_score",
    "condition": "within",
    "threshold": 50.0,
    "actual_value": 80.0,
    "reason": "recovery_score=80.00 on 2026-09-13 vs predicted 50 ±10 (±1 SD of the trailing 30-day personal series); |Δ|=30.00 → outside tolerance",
}
LEDGER_ROW = {"prediction_id": PID, "status": "refuted", "created_date": "2026-09-12", "outcome_date": "2026-10-11"}


class _Table:
    def query(self, **_kw):
        return {"Items": [dict(LEARNING)]}


def test_the_card_carries_the_call_day_beside_the_grading_day():
    (src,) = fs._obituary_sources(_Table(), "physical", [dict(LEDGER_ROW)])
    card = fs._wrong_obituary("physical", src)
    assert card["called_on"] == "2026-09-12"
    assert card["date"] == "2026-10-11"  # unchanged: still the grading day the feed sorts on
    assert "on September 13" in card["number"]
    # the sequence the card now states is coherent: called <= measured <= graded
    assert card["called_on"] < "2026-09-13" < card["date"]


def test_a_refutation_without_a_learning_row_still_carries_its_call_day():
    class _Empty:
        def query(self, **_kw):
            return {"Items": []}

    (src,) = fs._obituary_sources(_Empty(), "physical", [dict(LEDGER_ROW)])
    card = fs._wrong_obituary("physical", src)
    assert (card["called_on"], card["date"]) == ("2026-09-12", "2026-10-11")


def test_no_created_date_serves_none_never_a_guess():
    row = {k: v for k, v in LEDGER_ROW.items() if k != "created_date"}
    (src,) = fs._obituary_sources(_Table(), "physical", [row])
    assert fs._wrong_obituary("physical", src)["called_on"] is None


def test_the_og_permalink_meta_labels_both_days(monkeypatch):
    """The /moments/wrong/<id>/ shell + OG card carried the same bare date."""
    import json

    from web import og_moments

    obit = {
        "id": "abc123def456",
        "date": "2026-10-11",
        "called_on": "2026-09-12",
        "coach": "physical",
        "believed": "recovery score would come in at 50 ±10",
        "number": "recovery score measured 80 on September 13 — the call was 50 ±10",
        "what_changed": "It landed 30 from the call, outside the ±10 band.",
        "permalink": "/moments/wrong/abc123def456/",
        "og_image": "/moments/assets/wrong-abc123def456.png",
    }

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"obituaries": [obit]}).encode()

    class _S3:
        def __init__(self):
            self.puts = {}

        def put_object(self, **kw):
            self.puts[kw["Key"]] = kw

        def get_object(self, **kw):
            raise RuntimeError("no object")

    monkeypatch.setattr(og_moments.urllib.request, "urlopen", lambda *a, **k: _Resp())
    s3 = _S3()
    og_moments._sweep_wrong(s3)
    shell = s3.puts["generated/moments/wrong/abc123def456/index.html"]["Body"].decode()
    assert "physical · called 2026-09-12 · graded 2026-10-11 · REFUTED" in shell
    assert "physical · 2026-10-11 · REFUTED" not in shell
