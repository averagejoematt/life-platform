"""
tests/test_fresh_eyes_discovery.py — offline unit tests for the pure parts of
scripts/fresh_eyes_discovery.py (#823's weekly unattended fresh-eyes routine).

Only the deterministic pieces are covered here (no AWS, no Playwright, no gh
CLI, no live network): the budget gate predicate, the vision-verdict parser,
the candidate flattener, the backlog dedup, the ranking, and the Sonnet-board
parser + fallback. Everything with real I/O (screenshot capture, Bedrock
calls, SES, gh) only runs for real inside the scheduled workflow.
"""

import json
import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import fresh_eyes_discovery as fed  # noqa: E402

# ── budget gate ──────────────────────────────────────────────────────────────


def test_should_skip_for_budget_below_tier_2_runs():
    assert fed.should_skip_for_budget(0) is False
    assert fed.should_skip_for_budget(1) is False


def test_should_skip_for_budget_at_or_above_tier_2_skips():
    assert fed.should_skip_for_budget(2) is True
    assert fed.should_skip_for_budget(3) is True


# ── parse_findings (Haiku vision verdict) ───────────────────────────────────


def test_parse_findings_happy_path():
    text = (
        "Here is my read.\n```json\n"
        '{"findings": [{"audience": "reddit_newcomer", "severity": "med", '
        '"note": "The loop diagram is below the fold on mobile"}]}\n```'
    )
    out = fed.parse_findings(text, "Home", "/", "mobile")
    assert len(out) == 1
    assert out[0]["audience"] == "reddit_newcomer"
    assert out[0]["severity"] == "med"
    assert out[0]["page"] == "Home"
    assert out[0]["path"] == "/"
    assert out[0]["viewport"] == "mobile"


def test_parse_findings_drops_unknown_audience():
    text = '{"findings": [{"audience": "martian", "severity": "high", "note": "n/a"}]}'
    assert fed.parse_findings(text, "Home", "/", "page") == []


def test_parse_findings_drops_empty_note():
    text = '{"findings": [{"audience": "matthew_daily", "severity": "low", "note": ""}]}'
    assert fed.parse_findings(text, "Home", "/", "page") == []


def test_parse_findings_defaults_bad_severity_to_low():
    text = '{"findings": [{"audience": "qs_enthusiast", "severity": "critical", "note": "something"}]}'
    out = fed.parse_findings(text, "Data hub", "/data/", "page")
    assert out[0]["severity"] == "low"


def test_parse_findings_no_json_is_empty():
    assert fed.parse_findings("I couldn't find anything notable.", "Home", "/", "page") == []


def test_parse_findings_empty_findings_list_is_valid():
    assert fed.parse_findings('{"findings": []}', "Home", "/", "page") == []


# ── extract_candidates ───────────────────────────────────────────────────────


def test_extract_candidates_flattens_lists_of_lists():
    a = [{"note": "a"}]
    b = []
    c = [{"note": "c1"}, {"note": "c2"}]
    assert fed.extract_candidates([a, b, c]) == [{"note": "a"}, {"note": "c1"}, {"note": "c2"}]


# ── dedup_against_backlog ────────────────────────────────────────────────────


def _cand(note, audience="reddit_newcomer", path="/", severity="med"):
    return {"note": note, "audience": audience, "path": path, "severity": severity, "page": "p", "viewport": "page"}


def test_dedup_drops_near_duplicate_of_open_issue_title():
    candidates = [_cand("the chronicle looks stale and hasn't updated in weeks")]
    open_titles = ["The chronicle looks stale and hasn't updated in weeks"]
    assert fed.dedup_against_backlog(candidates, open_titles) == []


def test_dedup_keeps_unrelated_candidate():
    candidates = [_cand("the cockpit pillar disclosure animation stutters on mobile Safari")]
    open_titles = ["Add a weekly fresh-eyes discovery routine"]
    survivors = fed.dedup_against_backlog(candidates, open_titles)
    assert len(survivors) == 1


def test_dedup_fail_open_when_no_open_titles():
    candidates = [_cand("anything")]
    assert fed.dedup_against_backlog(candidates, []) == candidates


# ── rank_candidates ───────────────────────────────────────────────────────────


def test_rank_prefers_multi_audience_echo_at_equal_severity():
    # One single-audience finding...
    single = _cand("the story hub tabs never load past chronicle", audience="reddit_newcomer", severity="med")
    # ...vs. the SAME theme (near-duplicate wording) raised independently by two
    # different audiences at the SAME severity. Echo across audiences should win
    # the tie (rank_candidates' docstring: "of the same severity").
    echoed_a = _cand("the pillar disclosure never reveals the day-grade replay detail", audience="matthew_daily", severity="med")
    echoed_b = _cand("pillar disclosure fails to reveal the day grade replay detail", audience="qs_enthusiast", severity="med")

    ranked = fed.rank_candidates([single, echoed_a, echoed_b], max_items=5)
    assert len(ranked) == 2  # echoed_a/echoed_b grouped into one
    assert ranked[0]["count"] == 2
    assert set(ranked[0]["audiences"]) == {"matthew_daily", "qs_enthusiast"}
    assert ranked[1]["count"] == 1


def test_rank_respects_max_items():
    distinct_notes = [
        "the loop diagram never appears above the fold",
        "sleep readout shows a blank chart frame",
        "the coaching roster links all 404",
        "protocols hub hides the experiment CTA",
        "training zone chart has no drawn geometry",
        "the chronicle hasn't published in three weeks",
        "nutrition delivery table is missing units",
        "the footer mega-menu overlaps the page content",
    ]
    candidates = [_cand(note, audience="reddit_newcomer") for note in distinct_notes]
    ranked = fed.rank_candidates(candidates, max_items=3)
    assert len(ranked) == 3


def test_rank_empty_input_is_empty():
    assert fed.rank_candidates([]) == []


# ── parse_board (Sonnet synthesis) + fallback ────────────────────────────────


def test_parse_board_happy_path():
    text = '[{"title": "Fix the thing", "why": "it breaks the loop", "audience": "matthew_daily", "suggested_first_step": "do X"}]'
    board = fed.parse_board(text)
    assert len(board) == 1
    assert board[0]["title"] == "Fix the thing"


def test_parse_board_truncates_to_max_items():
    items = [{"title": f"item {i}"} for i in range(10)]
    text = str(items).replace("'", '"')
    board = fed.parse_board(text)
    assert len(board) == fed.MAX_BOARD_ITEMS


def test_parse_board_drops_non_dict_and_titleless_entries():
    text = '[{"title": "keep me"}, "a bare string", {"why": "no title here"}]'
    board = fed.parse_board(text)
    assert board == [{"title": "keep me"}]


def test_parse_board_no_array_is_empty():
    assert fed.parse_board("no structured board here") == []


def test_fallback_board_shape_from_ranked():
    ranked = [{"note": "some finding", "audiences": ["reddit_newcomer"], "pages": ["/"], "severity": "med", "count": 1, "score": 2.0}]
    board = fed.fallback_board(ranked)
    assert len(board) == 1
    assert board[0]["title"] == "some finding"
    assert "reddit_newcomer" in board[0]["audience"]


# ── #4035 box 4: the per-run artifact + the full-vision-outage red ─────────────


def test_write_run_artifact_records_tier_and_findings(tmp_path):
    """The artifact's whole job is naming the budget tier and finding count the run
    saw, so a 50s no-op run's own recorded shape says so — never inferred from
    wall-clock duration."""
    fed.write_run_artifact(str(tmp_path), status="ran", budget_tier=1, findings_count=3, ok=True)
    out = json.loads((tmp_path / fed.RUN_SUMMARY_FILENAME).read_text(encoding="utf-8"))
    assert out["budget_tier"] == 1
    assert out["findings_count"] == 3
    assert out["status"] == "ran"
    assert out["ok"] is True
    assert "generated_at" in out


def test_write_run_artifact_creates_missing_dir(tmp_path):
    target = tmp_path / "does" / "not" / "exist"
    fed.write_run_artifact(str(target), status="skipped_budget", budget_tier=2, findings_count=0, ok=True)
    assert (target / fed.RUN_SUMMARY_FILENAME).exists()


def test_is_full_vision_outage_true_when_every_call_fails():
    assert fed.is_full_vision_outage(screenshots_attempted=8, vision_call_failures=8) is True


def test_is_full_vision_outage_false_when_some_calls_succeed():
    assert fed.is_full_vision_outage(screenshots_attempted=8, vision_call_failures=3) is False


def test_is_full_vision_outage_false_when_nothing_attempted():
    # An empty page set is a config question (e.g. DOOR_PATHS pruned to nothing),
    # never mistaken for a systemic vision outage.
    assert fed.is_full_vision_outage(screenshots_attempted=0, vision_call_failures=0) is False


def test_main_reds_when_every_vision_call_fails(tmp_path):
    """MUTATION PROOF for box 4: reproduces the 2026-08-30 shape — screenshots
    captured fine, every Bedrock vision call raises, zero findings, zero
    UNREAD_PAGES. Before this fix that combination returned 0 (a clean-looking
    50s run); this test pins that it now returns 1 AND the per-run artifact
    records the outage rather than a false "ok": true.
    """
    shot = tmp_path / "home_desktop.png"
    shot.write_bytes(b"0" * 1024)  # > vision_read's 256-byte legibility floor
    fake_pages = [{"page": "Home", "path": "/", "screenshots": [{"kind": "page", "path": str(shot)}]}]

    def _always_fails_vision_read(bedrock, page_name, path, screenshot_path, viewport, model_name=None):
        fed.VISION_CALL_FAILURES.append(f"{page_name} ({viewport}) — simulated Bedrock outage")
        return []

    with (
        patch.object(fed, "_read_budget_tier", return_value=0),
        patch.object(fed, "_import_bedrock", return_value=object()),
        patch.object(fed, "capture_screenshots", return_value=fake_pages),
        patch.object(fed, "vision_read", side_effect=_always_fails_vision_read),
        patch.object(fed, "fetch_open_issue_titles", return_value=[]),
        patch.object(fed, "synthesize_board", return_value=[]),
        patch.object(fed, "audit_log"),
        patch.object(sys, "argv", ["fresh_eyes_discovery.py", "--screenshot-dir", str(tmp_path)]),
    ):
        rc = fed.main()

    assert rc == 1
    out = json.loads((tmp_path / fed.RUN_SUMMARY_FILENAME).read_text(encoding="utf-8"))
    assert out["ok"] is False
    assert out["budget_tier"] == 0
    assert out["findings_count"] == 0
    assert out["screenshots_attempted"] == 1
    assert out["vision_call_failures"] == 1


def test_fresh_eyes_sends_no_email_6238():
    """Owner ruling 2026-12-10 (#6238 F26, ADR-170): the weekly board is a report artifact, never a mail."""
    import inspect

    assert not hasattr(fed, "email_board") and not hasattr(fed, "RECIPIENT")
    src = inspect.getsource(fed)
    assert "sesv2" not in src and "send_email" not in src and "SendEmail" not in src
