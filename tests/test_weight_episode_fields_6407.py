"""#6407 — the stored loss-episode outcome fields are never presented as an observed maintenance outcome.

Owner ruling 2026-11-29: an episode's end is recorded only once weight has risen off its low, so the regain and
`outcome` fields restate the segmentation; the per-episode `confidence` is one fixed value. Readers show an episode
through `health.weight_episode_fields.for_display`. Values below are synthetic.
"""

# premerge-gate: sweeps lambdas/ and mcp/ (rglob) for modules that name the stored regain fields outside the writer and the display rule

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lambdas"))
for _k, _v in (
    ("AWS_REGION", "us-west-2"),
    ("USER_ID", "matthew"),
    ("TABLE_NAME", "life-platform"),
    ("DYNAMODB_TABLE", "x"),
    ("S3_BUCKET", "x"),
):
    os.environ.setdefault(_k, _v)

from compute import episode_detect_lambda as ed  # noqa: E402
from health import weight_episode_fields as wef  # noqa: E402

import mcp.tools_benchmark as tb  # noqa: E402

#: The only modules that may name the regain fields: the writer and the display rule.
ALLOWED_TO_NAME = frozenset({"lambdas/compute/episode_detect_lambda.py", "lambdas/health/weight_episode_fields.py"})
FIELD_NAMES = (wef.LEGACY_REGAIN_FIELD, wef.REGAIN_FIELD)

LOSS = {
    "sk": "DATE#2031-05-01",
    "episode_id": "2031-02-01_loss",
    "type": "loss",
    "start_date": "2031-02-01",
    "end_date": "2031-05-01",
    "w_start": 250.0,
    "w_end": 220.0,
    "magnitude_lb": 30.0,
    "duration_wk": 12.7,
    "rate_lb_wk": 2.4,
    "regain_180d_lb": 17.5,
    "outcome": "reversed",
    "confidence": "low",
}
REGAIN = {
    "sk": "DATE#2031-09-01",
    "type": "regain",
    "start_date": "2031-05-01",
    "end_date": "2031-09-01",
    "rate_lb_wk": 1.1,
    "confidence": "low",
}


def _naming(root: Path = ROOT) -> set[str]:
    out = set()
    for base in ("lambdas", "mcp"):
        for p in (root / base).rglob("*.py"):
            text = p.read_text(encoding="utf-8", errors="ignore")
            if any(name in text for name in FIELD_NAMES):
                out.add(p.relative_to(root).as_posix())
    return out


def test_only_the_writer_and_the_display_rule_name_the_regain_fields():
    naming = _naming()
    assert (
        naming >= ALLOWED_TO_NAME
    ), f"the writer or the display rule stopped naming the field (vacuous guard?): {sorted(ALLOWED_TO_NAME - naming)}"
    assert (
        naming == ALLOWED_TO_NAME
    ), f"a reader names the stored regain field instead of using for_display: {sorted(naming - ALLOWED_TO_NAME)}"


def test_the_sweep_can_fail(tmp_path):
    (tmp_path / "lambdas" / "web").mkdir(parents=True)
    (tmp_path / "mcp").mkdir()
    (tmp_path / "lambdas" / "web" / "site_api_fake.py").write_text('x = row["regain_180d_lb"]\n', encoding="utf-8")
    assert _naming(tmp_path) == {"lambdas/web/site_api_fake.py"}


def test_the_window_is_two_hundred_days_and_the_writer_stores_the_correctly_named_pair():
    assert wef.REGAIN_WINDOW_DAYS == ed.OUTCOME_LOOKAHEAD_DAYS == 200
    item = ed.build_episode_record({**LOSS, "peak_rate_lb_wk": 3.0})
    assert float(item["regain_180d_lb"]) == 17.5  # the stored name stays readable
    assert float(item[wef.REGAIN_FIELD]) == 17.5 and int(item[wef.REGAIN_WINDOW_FIELD]) == 200
    regain = ed.build_episode_record(
        {**REGAIN, "episode_id": "x", "w_start": 220.0, "w_end": 240.0, "magnitude_lb": 20.0, "duration_wk": 17.0}
    )
    assert wef.REGAIN_FIELD not in regain and wef.REGAIN_WINDOW_FIELD not in regain


def test_a_row_written_before_the_alias_reads_the_same_as_one_written_after():
    old = wef.for_display(LOSS)
    new = wef.for_display({**LOSS, wef.REGAIN_FIELD: 17.5, wef.REGAIN_WINDOW_FIELD: 200})
    assert old == new
    assert old[wef.REGAIN_FIELD] == 17.5 and old[wef.REGAIN_WINDOW_FIELD] == 200 and old["regain_basis"] == wef.REGAIN_BASIS
    for hidden in ("outcome", "confidence", "regain_180d_lb"):
        assert hidden not in old
    assert wef.for_display(REGAIN) == {k: v for k, v in REGAIN.items() if k != "confidence"}
    assert wef.regain_in_window({}) == (None, 200)


def test_the_episodes_view_presents_no_unqualified_outcome(monkeypatch):
    monkeypatch.setattr(tb, "_read_episodes", lambda: [dict(LOSS), dict(REGAIN)])
    r = tb._benchmark_episodes({})
    assert r["regain_note"] == wef.OUTCOME_QUALIFIER and "not a separate observation" in r["regain_note"]
    for row in r["episodes"]:
        assert "outcome" not in row and "confidence" not in row and "regain_180d_lb" not in row
    loss = r["episodes"][0]
    assert (
        loss["regain_in_window_lb"] == 17.5
        and loss["regain_window_days"] == 200
        and loss["regain_basis"] == "part_of_the_episode_definition"
    )
    assert "placeholder" in r["summary"]["confidence_note"]
    assert "reversed" not in str(r) and "held" not in str(r["episodes"])
    assert "not a separately observed outcome" in tb.GET_BENCHMARK_DESCRIPTION
