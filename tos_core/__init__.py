"""
tos_core — importable business logic for the Schwab Trader API.

Importable three ways:
  - by tos_mcp (FastMCP server, for Claude/agents)
  - by tos_api (FastAPI sidecar, for marketai/NestJS)
  - directly in scripts/notebooks

No MCP or HTTP server code lives here.
"""
from tos_core.auth import get_client
from tos_core.chains import fetch_option_chain, OptionChainResult
from tos_core.analytics import iv_rank, iv_percentile, expected_move, build_strategy

__all__ = [
    "get_client",
    "fetch_option_chain",
    "OptionChainResult",
    "iv_rank",
    "iv_percentile",
    "expected_move",
    "build_strategy",
]
