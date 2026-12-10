# Usage read — 2026-12-10

Window: 2026-09-01 to 2026-12-10 (the 90-day checkpoint). Ran read-only; the evidence pack is held privately and
this public record carries no counts, by design (`scripts/usage_read.py` header).

Decision (owner ruling 2026-12-10, #6332, #6238): next horizon = make the training-coach loop reliable and fast
first; then retire the unused tail through the existing audit ratchets (`docs/MCP_TOOL_AUDIT.md`, registry paused
facets). The 30/60/90-day checkpoint rows are deleted; the quarterly `usage-read` ritual carries the clock from here.
