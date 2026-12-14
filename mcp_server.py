"""
life-platform MCP Server — thin entry point.
The actual implementation lives in the mcp/ package.
Handler: mcp_server.lambda_handler (unchanged from original).

Why the explicit def instead of `from mcp.handler import lambda_handler`:
  CI linters (test_lambda_handlers I6, test_cdk_handler_consistency H4) require
  a def lambda_handler to be present in the entry-point file so static analysis
  can confirm the handler contract without importing mcp dependencies.
"""

import logging

# #5813: every DynamoDB response the MCP process reads (Query/Scan pages, GetItem, BatchGetItem) decoded by the C JSON
# decoder instead of botocore's per-attribute model walk — plan_next_session's stage 1 is CPU-bound on this function.
# Registered on boto3's DEFAULT SESSION before the package import, because every module builds its own client at import
# and only a client created after the registration carries it. Same values out (common.ddb_fast_parse).
from common import ddb_fast_parse

_FAST_PARSE = ddb_fast_parse.register_session()

from mcp.handler import lambda_handler as _handler  # noqa: E402 — after the session registration above, on purpose

# The cold-start line the operator verifies after deploy: registered, and engaged (botocore >= 1.36 emits before-parse).
logging.getLogger().info(f"[ddb_fast_parse] mcp session registered={_FAST_PARSE} engaged={ddb_fast_parse.engaged()}")


def lambda_handler(event, context):
    """MCP server Lambda entry point — delegates to mcp.handler."""
    try:
        return _handler(event, context)
    except Exception:
        raise
