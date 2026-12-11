"""field_note_weeks.py — the ONE read of the current experiment's weekly lab notes (#6520).

Two surfaces describe the same set of weeks: the experiment arc (``EXPERT#experiment_arc``, whose
``week_count`` is the number of notes it read) and the public week list (``/api/field_notes``).
The coherence sentinel's ``count_agreement`` compares the two. Before #6520 each surface carried
its own copy of the query, and the copies had already drifted: the arc read oldest-first and the
list newest-first, both with ``Limit: 52`` applied BEFORE the ADR-058 phase filter, and the list
had no ``WEEK#`` prefix. Once the partition holds more than 52 rows (it carries the pilot cycles'
notes too), the oldest-first read spends its 52 on pilot rows the filter then drops, and the two
counts part company with no error anywhere.

Both callers now read through ``current_week_notes``, so the arc's ``week_count`` at the moment it
is written is exactly the number of entries the list serves at that moment. Every page is read
(``common.query_pages``); no ``Limit``, because a cap applied before a filter is the drift itself.
"""

from __future__ import annotations

from typing import Any

from boto3.dynamodb.conditions import Key
from common.query_pages import query_pages

from experiment.phase_filter import with_phase_filter

FIELD_NOTES_SOURCE = "field_notes"
WEEK_SK_PREFIX = "WEEK#"


def field_notes_pk(user_prefix: str) -> str:
    return f"{user_prefix}{FIELD_NOTES_SOURCE}"


def current_week_notes(table: Any, user_prefix: str, *, newest_first: bool = False) -> list:
    """Every current-experiment ``WEEK#`` lab note, all pages, phase-filtered (ADR-058).

    Oldest first by default (the arc reads the run in order); ``newest_first`` for the week list.
    Raises what the query raises: each caller already owns its failure posture (the arc skips, the
    route reports an error), and an empty list here would be a count of zero, not an outage.
    """
    kwargs = with_phase_filter(
        {
            "KeyConditionExpression": Key("pk").eq(field_notes_pk(user_prefix)) & Key("sk").begins_with(WEEK_SK_PREFIX),
            "ScanIndexForward": not newest_first,
        }
    )
    return list(query_pages(table, **kwargs)["Items"])
