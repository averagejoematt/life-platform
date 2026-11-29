"""tests/test_hevy_index_walk_read_key_6350.py — hevy-backfill reads ONE secret, the read key.

WHY (#6350, the 2026-11-29 secrets blast-radius review)

`hevy-backfill` is an ingestion function: it polls workouts, reconciles a count and, once a
day, republishes `config/hevy_template_index.json` by walking the exercise-template
catalogue. Every one of those is a GET. But the walk borrowed
`training.hevy_write_client.list_templates`, and that client authenticates with
`life-platform/hevy-write` — so an ingestion role read the WRITE-capable key every day. It
worked only because the role's grant is the prefix `life-platform/hevy*`, which happens to
cover both names; nothing anywhere said the function needed the second secret.

The walk now uses `training.hevy_common.fetch_exercise_templates_page`, on the read key the
rest of the function already uses. These tests pin that from both ends:

  * the handler's whole reachable call graph names exactly one secret id, and
  * the read-key lister pages the catalogue the way the index walker expects.

This has to hold BEFORE the role's grant is narrowed to the read key alone: narrowing first
would deny the write-key read inside `rebuild_template_index`'s own `except`, and the index
would stop moving with no error — only the 48h `hevy-template-index-not-rebuilt-48h` alarm.

Synthetic values only. No test here reads a secret or reaches AWS or Hevy.

Run:  python3 -m pytest tests/test_hevy_index_walk_read_key_6350.py -q
"""

from __future__ import annotations

import ast
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import grant_enumeration as ge  # noqa: E402

REPO = ge.REPO
HANDLER = os.path.join(REPO, "lambdas", "ingestion", "hevy_backfill_lambda.py")
READ_SECRET = "life-platform/hevy"


def test_the_backfill_handler_reaches_only_the_read_secret():
    """The fleet sweep's own call graph (handler → every module it can reach) names one secret id."""
    reads = set(ge.consumer_refs(HANDLER)["secret"])
    assert reads == {READ_SECRET}, (
        f"hevy-backfill reaches {sorted(reads)}; it must read {READ_SECRET} and nothing else. If the handler has "
        "started importing training.hevy_write_client again (it reads life-platform/hevy-write), move the call to "
        "the read key in training.hevy_common instead (#6350)."
    )

    tree = ast.parse(open(HANDLER, encoding="utf-8").read())
    imported = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    assert "hevy_write_client" not in imported, "hevy_backfill_lambda.py imports the write client"
    rebuild = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "rebuild_template_index")
    attrs = {n.attr for n in ast.walk(rebuild) if isinstance(n, ast.Attribute)}
    assert "fetch_exercise_templates_page" in attrs, "rebuild_template_index no longer passes the read-key lister"


def test_the_read_key_lister_pages_the_catalogue_for_the_index_walker(monkeypatch):
    """Right paths, the walker's page size, the 1 req/s pace — and a short page ends the walk."""
    lambdas_dir = os.path.join(REPO, "lambdas")
    if lambdas_dir not in sys.path:
        sys.path.insert(0, lambdas_dir)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-west-2")
    from training import hevy_common, hevy_template_index as idx

    paths, sleeps = [], []

    def fake_get(path, timeout=30):
        paths.append(path)
        page = int(re.search(r"page=(\d+)", path).group(1))
        n = idx.PAGE_SIZE if page == 1 else 7
        return {"page": page, "exercise_templates": [{"id": f"T{page}-{i}", "title": f"Synthetic Lift {page}-{i}"} for i in range(n)]}

    monkeypatch.setattr(hevy_common, "hevy_get", fake_get)
    monkeypatch.setattr(hevy_common, "TEMPLATE_PAGE_INTERVAL_SECONDS", 1.0)
    monkeypatch.setattr(hevy_common.time, "sleep", sleeps.append)

    templates = idx.walk_templates(hevy_common.fetch_exercise_templates_page)

    assert len(templates) == idx.PAGE_SIZE + 7
    assert paths == [
        f"/v1/exercise_templates?page=1&pageSize={idx.PAGE_SIZE}",
        f"/v1/exercise_templates?page=2&pageSize={idx.PAGE_SIZE}",
    ]
    assert sleeps == [1.0], "pages after the first must keep the 1 req/s pace the write client had"

    payload = idx.build_payload(templates)
    assert payload["count"] == idx.PAGE_SIZE + 7, "the read-key response shape did not survive build_payload"
