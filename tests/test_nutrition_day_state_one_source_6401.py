"""#6401 — a module under lambdas/ or mcp/ cannot bring its own rule for what a complete food day is.

THE ONE SOURCE is `health.nutrition_logging` (`day_state`, `is_incomplete`, `complete_logs`, `intake_day`). Before
#6401 the rule existed in at least five shapes (a three-state classifier in the Saturday review, a stub-only filter in
the coach inputs, a `> 200 kcal` line on the buddy page, a `partial_at_export` read in the check-in pairs, and no rule
at all in the Sunday extractor), which is how one week read as "7 of 7 days logged" in one email and "no complete day"
in another.

# premerge-gate: sweeps lambdas/ and mcp/ for a food-day reader that does not go through health.nutrition_logging

WHAT THIS CATCHES (two arms, both over every .py file under lambdas/ and mcp/, read as TOKENS so a comment or a
docstring never counts):

  1. RAW MARKS. A module that spells one of the stored marks a completeness rule is built from — the string literals
     `"partial_at_export"` / `"entries_count"`, or a call to the bare stub predicate `is_zero_entry_day` — must be
     listed in `RAW_MARK_OWNERS` with what it does with the mark. A new module that reads a mark is a new rule until
     someone says otherwise.
  2. INTAKE READERS. A module that reads a day's intake totals by their stored names (`"total_calories_kcal"` /
     `"total_protein_g"`) must either use the shared definition (it names `nutrition_logging`, or one of its
     functions) or be listed in `INTAKE_READERS_WITHOUT_THE_RULE` with the reason it needs none.

WHAT IT CANNOT CATCH, stated so nobody leans on it for more:

  * a module that names `nutrition_logging` and then ignores it, or uses it on one path and not another;
  * a rule written purely in numbers on values another module handed over ("under 600 kcal is a dark day") — the
    titration line and the plateau screen are deliberate examples; they NARROW the shared rule, and reviewing that a
    new one does too is a human's job;
  * a reader that reaches the totals through a field name passed in as data (the generic metric series in
    `coach.metric_trailing_series` and `coach.coach_computation_engine`, which apply `is_incomplete` to every row for
    exactly that reason);
  * anything outside lambdas/ and mcp/ (site JavaScript, scripts/).

Both lists are shrink-or-explain: an entry whose module no longer needs it fails the test, so the lists cannot rot
into a blanket allowance.
"""

from __future__ import annotations

import ast
import io
import os
import tokenize

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOTS = ("lambdas", "mcp")

THE_SOURCE = "lambdas/health/nutrition_logging.py"
RAW_MARKS = frozenset({"partial_at_export", "entries_count"})
STUB_PREDICATE = "is_zero_entry_day"
INTAKE_FIELDS = frozenset({"total_calories_kcal", "total_protein_g"})
#: Naming any of these means the module reads food days through the shared definition.
SHARED_NAMES = frozenset({"nutrition_logging", "is_incomplete", "complete_logs", "is_partial_export", "intake_day", "day_state"})

_WRITER = "the writer or its validator: it stores the mark, it does not interpret a day"
_PROJECTION = "names the mark in a served/projected field list and classifies through nutrition_logging"
_FORMAT = "reads entries_count to detect the export FORMAT (diary vs summary), not whether a day is complete"

#: module -> what it does with a raw completeness mark. The definition itself is `THE_SOURCE`.
RAW_MARK_OWNERS = {
    "lambdas/coach/grading_quality.py": "defines is_zero_entry_day, the stub half nutrition_logging.is_stub delegates to (#5552)",
    "lambdas/coach/lead_daily_read.py": "tells the lead a stub day was not logged, then the partial case via nutrition_logging",
    "lambdas/coach/structured_round.py": "a synthetic stampless probe row asks nutrition_logging how it classifies one (fail closed); real rows go through complete_logs (#6408)",
    "lambdas/content/engagement_core.py": "names entries_count in a projection; the logged-day test is nutrition_logging.is_stub",
    "lambdas/emails/freshness_checker_lambda.py": "a field-presence spot check on the newest row (is the field there), not a day rule",
    "lambdas/ingestion/ingestion_validator.py": _WRITER,
    "lambdas/ingestion/macrofactor_lambda.py": _WRITER,
    "lambdas/operational/habit_cross_source_qa.py": "lists the fields a cross-source QA compares; no day is classified",
    "lambdas/operational/public_brief_qa.py": "asks whether an export REACHED a day (coverage for Monday's brief), not whether the day is complete",
    "lambdas/web/site_api_series.py": _PROJECTION,
    "mcp/tools_advice_queue.py": "returns the entry count beside nutrition_logging.day_state (log_state)",
    "mcp/tools_labs.py": _FORMAT,
    "mcp/tools_nutrition.py": "returns the entry count beside nutrition_logging.day_state (log_state)",
}

_REGISTRY = "a metric/field registry, label map or prompt text: names the field, reads no day rows"
_SEAM = "reads ONE day handed over by a gather that already applied nutrition_logging.intake_day"
_ROW = "evaluates the single row its caller chose; the caller applies the shared rule"

#: module -> why it reads intake totals without naming the shared definition.
INTAKE_READERS_WITHOUT_THE_RULE = {
    "lambdas/ai/ai_context.py": _SEAM + " (daily_brief_lambda.gather_daily_data)",
    "lambdas/ai/ai_summaries.py": _SEAM + " (daily_brief_lambda.gather_daily_data)",
    "lambdas/coach/coach_moves.py": _REGISTRY,
    "lambdas/coach/coach_stance.py": _REGISTRY,
    "lambdas/coach/dispute_docket.py": _REGISTRY,
    "lambdas/coach/prediction_emission.py": _REGISTRY,
    "lambdas/coach/public_brief.py": _REGISTRY,
    "lambdas/coach/structured_registry.py": _REGISTRY
    + " (the Method 2 question registry; the round reads food through complete_logs, #6408)",
    "lambdas/common/food_log_state.py": "the ARRIVAL half of the definition (was an export received), which nutrition_logging.day_state calls",
    "lambdas/common/macrofactor_fields.py": "the declaration of the stored field names (#4580)",
    "lambdas/content/brief_editorial.py": _SEAM + " (daily_brief_lambda.gather_daily_data)",
    "lambdas/content/html_builder.py": _SEAM + " (daily_brief_lambda.gather_daily_data)",
    "lambdas/emails/brief_trial.py": _SEAM + " (daily_brief_lambda.gather_daily_data)",
    "lambdas/emails/nutrition_review_lambda.py": "classifies every day through emails.nutrition_week.day_completeness, which is nutrition_logging.day_state",
    "lambdas/emails/weekly_plate_lambda.py": "lists foods and days to the panel, states no code-built average; suppressed since #6176",
    "lambdas/experiment/eyeball_calibration.py": _REGISTRY,
    "lambdas/experiment/measurable_metrics.py": _REGISTRY,
    "lambdas/health/protein_engine.py": _ROW,
    "lambdas/health/scoring_engine.py": _SEAM + " (daily_metrics_compute_lambda)",
    "lambdas/ingestion/ingestion_validator.py": _WRITER,
    "lambdas/operational/habit_cross_source_qa.py": "lists the fields a cross-source QA compares; no day is classified",
    "lambdas/web/prediction_reason.py": _REGISTRY,
    "lambdas/web/site_api_calls.py": _REGISTRY,
    "lambdas/web/site_api_pairs.py": "names metric pairs; the series behind them is weekly_correlation_compute's, which applies intake_day",
}


def _tokens(path: str) -> tuple[set, set]:
    """(string literals, identifier names) of one module — comments and docstring PROSE never match a whole literal."""
    with open(path, encoding="utf-8") as fh:
        src = fh.read()
    literals: set = set()
    names: set = set()
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type == tokenize.NAME:
            names.add(tok.string)
        elif tok.type == tokenize.STRING:
            try:
                value = ast.literal_eval(tok.string)
            except (SyntaxError, ValueError):
                continue  # an f-string: never a bare field literal
            if isinstance(value, str):
                literals.add(value)
    return literals, names


def _modules() -> dict:
    out = {}
    for root in ROOTS:
        for dirpath, _dirs, files in os.walk(os.path.join(REPO, root)):
            for name in files:
                if name.endswith(".py"):
                    full = os.path.join(dirpath, name)
                    out[os.path.relpath(full, REPO)] = _tokens(full)
    return out


def _findings(modules: dict) -> list:
    """Every offender, in one list, so a single run names them all."""
    found = []
    mark_users, bare_readers = set(), set()
    for rel, (literals, names) in sorted(modules.items()):
        if rel == THE_SOURCE:
            continue
        if literals & RAW_MARKS or STUB_PREDICATE in names:
            mark_users.add(rel)
            if rel not in RAW_MARK_OWNERS:
                what = sorted(literals & RAW_MARKS) + ([STUB_PREDICATE] if STUB_PREDICATE in names else [])
                found.append(f"{rel}: reads a raw completeness mark {what} — classify the day with health.nutrition_logging instead")
        if literals & INTAKE_FIELDS and not names & SHARED_NAMES:
            bare_readers.add(rel)
            if rel not in INTAKE_READERS_WITHOUT_THE_RULE:
                found.append(
                    f"{rel}: reads {sorted(literals & INTAKE_FIELDS)} without health.nutrition_logging — a partial or "
                    "missing day would be read as a day's intake (use complete_logs / intake_day / day_state)"
                )
    for rel in sorted(set(RAW_MARK_OWNERS) - mark_users):
        found.append(f"{rel}: listed in RAW_MARK_OWNERS but no longer reads a raw mark — remove the entry")
    for rel in sorted(set(INTAKE_READERS_WITHOUT_THE_RULE) - bare_readers):
        found.append(f"{rel}: listed in INTAKE_READERS_WITHOUT_THE_RULE but now uses the shared rule or reads no total — remove the entry")
    return found


def test_every_food_day_reader_goes_through_the_one_definition():
    modules = _modules()
    # population floors: a sweep that found nothing must not pass
    assert len(modules) > 300, f"the sweep found only {len(modules)} modules under {ROOTS} — it has gone blind"
    assert THE_SOURCE in modules, f"{THE_SOURCE} not found — the definition this guard protects has moved"
    literals, names = modules[THE_SOURCE]
    assert RAW_MARKS <= literals and "day_state" in names, "the definition no longer reads the stored marks it is defined over"
    readers = [rel for rel, (lits, nms) in modules.items() if lits & INTAKE_FIELDS and nms & SHARED_NAMES]
    assert len(readers) >= 20, f"only {len(readers)} modules read intake totals through the shared rule — the token read has gone blind"
    found = _findings(modules)
    assert not found, "food-day completeness has ONE definition (health.nutrition_logging, #6401):\n  " + "\n  ".join(found)


def test_the_guard_reds_on_a_planted_reader_and_a_planted_rule(tmp_path):
    """The guard's own proof, on a synthetic tree: a bare reader, a private rule and a stale entry each produce a finding."""
    pkg = tmp_path / "lambdas" / "emails"
    pkg.mkdir(parents=True)
    (pkg / "bare_reader.py").write_text('def avg(rows):\n    return sum(r["total_calories_kcal"] for r in rows) / len(rows)\n')
    (pkg / "private_rule.py").write_text('def whole(r):\n    return not r.get("partial_at_export") and r.get("entries_count", 0) > 2\n')
    (pkg / "good_reader.py").write_text(
        'from health import nutrition_logging\n\n\ndef avg(rows):\n    return [r["total_calories_kcal"] for r in nutrition_logging.complete_logs(rows)]\n'
    )
    (pkg / "prose_only.py").write_text(
        '"""Mentions total_calories_kcal and partial_at_export in a docstring only."""\n# entries_count in a comment\n'
    )
    modules = {os.path.relpath(str(p), str(tmp_path)): _tokens(str(p)) for p in pkg.glob("*.py")}
    found = _findings(modules)
    offenders = {f.split(":")[0] for f in found if "listed in" not in f}
    assert offenders == {"lambdas/emails/bare_reader.py", "lambdas/emails/private_rule.py"}, found
    # and every real entry is reported stale against a tree that has none of those modules
    stale = [f for f in found if "listed in" in f]
    assert len(stale) == len(RAW_MARK_OWNERS) + len(INTAKE_READERS_WITHOUT_THE_RULE)
