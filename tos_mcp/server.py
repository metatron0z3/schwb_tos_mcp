"""FastMCP server — thin tool handlers that delegate to tos_core.

Run:
    make serve-mcp          (stdio, for Claude Code / IDE integration)
    uv run python -m tos_mcp.server

All MCP tools are read-only. Order placement is not exposed here.
"""
from __future__ import annotations

from datetime import date
from typing import Literal

from fastmcp import FastMCP

from tos_core.analytics import (
    build_strategy,
    expected_move,
    iv_percentile,
    iv_rank,
)
from tos_core.chains import fetch_option_chain, fetch_price_history, fetch_quotes
from tos_core.screener.engine import list_scans, run_scan, save_scan
from tos_core.screener.specs import Filter, ScanSpec

mcp = FastMCP(
    "thinkorswim",
    instructions=(
        "Options-trading research server backed by the Charles Schwab Trader API. "
        "Provides option chains with Greeks, IV analytics, multi-leg strategy building, "
        "and declarative stock screening. All data is live — no paper trading or sandbox."
    ),
)


# ── Quotes & price history ────────────────────────────────────────────────────

@mcp.tool()
def get_quote(symbols: list[str]) -> dict:
    """Get real-time quotes for one or more symbols (e.g. ['SPY', 'AAPL'])."""
    return fetch_quotes(symbols)


@mcp.tool()
def get_price_history(
    symbol: str,
    period_type: Literal["day", "month", "year", "ytd"] = "year",
    period: int = 1,
    frequency_type: Literal["minute", "daily", "weekly", "monthly"] = "daily",
    frequency: int = 1,
) -> dict:
    """Get OHLCV price history for a symbol.

    Default: 1 year of daily bars.
    Returns a dict with 'columns' and 'data' (records format for easy parsing).
    """
    df = fetch_price_history(symbol, period_type, period, frequency_type, frequency)
    df_reset = df.reset_index()
    df_reset["datetime"] = df_reset["datetime"].astype(str)
    return {
        "symbol": symbol,
        "columns": list(df_reset.columns),
        "data": df_reset.values.tolist(),
        "rows": len(df_reset),
    }


# ── Option chains ─────────────────────────────────────────────────────────────

@mcp.tool()
def get_option_chain(
    symbol: str,
    contract_type: Literal["CALL", "PUT", "ALL"] = "ALL",
    from_date: str | None = None,
    to_date: str | None = None,
    strike_count: int | None = None,
) -> dict:
    """Fetch an option chain with full Greeks for a symbol.

    - contract_type: "CALL", "PUT", or "ALL"
    - from_date / to_date: ISO date strings (e.g. "2025-03-21") to filter expirations
    - strike_count: number of strikes above/below ATM to include

    Returns underlying price, all expirations, and per-contract Greeks (delta,
    gamma, theta, vega), IV, bid/ask, OI, and volume.
    """
    fd = date.fromisoformat(from_date) if from_date else None
    td = date.fromisoformat(to_date) if to_date else None

    chain = fetch_option_chain(symbol, contract_type, fd, td, strike_count)
    df = chain.to_dataframe()
    df["expiration"] = df["expiration"].astype(str)

    return {
        "symbol": chain.symbol,
        "underlying_price": chain.underlying_price,
        "timestamp": chain.timestamp.isoformat(),
        "expirations": [str(e) for e in chain.expirations()],
        "contract_count": len(chain.contracts),
        "columns": list(df.columns),
        "data": df.values.tolist(),
    }


# ── IV analytics ──────────────────────────────────────────────────────────────

@mcp.tool()
def get_iv_rank(symbol: str) -> dict:
    """IV rank for a symbol: where current ATM IV sits in the past year's vol range (0–100).

    High IV rank (>50) = elevated volatility → favors premium selling strategies.
    Low IV rank (<30) = suppressed volatility → favors debit buying strategies.
    """
    return iv_rank(symbol)


@mcp.tool()
def get_iv_percentile(symbol: str) -> dict:
    """IV percentile: % of past-year days where vol was lower than today's IV.

    Similar to IV rank but less distorted by single extreme events.
    """
    return iv_percentile(symbol)


@mcp.tool()
def get_expected_move(symbol: str, expiration: str) -> dict:
    """±1σ expected move for a symbol by expiration date (ISO string, e.g. '2025-03-21').

    Based on ATM IV from the option chain. Returns the upper and lower 1-standard-
    deviation price levels the market is pricing in by expiration.
    """
    return expected_move(symbol, date.fromisoformat(expiration))


# ── Strategy builder ──────────────────────────────────────────────────────────

@mcp.tool()
def build_options_strategy(symbol: str, legs: list[dict]) -> dict:
    """Build a multi-leg options strategy and compute net Greeks, credit/debit, and breakevens.

    Each leg dict must have:
      - contract_type: "CALL" or "PUT"
      - strike: float
      - expiration: ISO date string (e.g. "2025-03-21")
      - quantity: int (positive = long, negative = short)

    Examples:
      Bull put spread:  [{PUT, 440, date, -1}, {PUT, 430, date, +1}]
      Bear call spread: [{CALL, 460, date, -1}, {CALL, 470, date, +1}]
      Iron condor:      [{PUT, 430, -1}, {PUT, 420, +1}, {CALL, 460, -1}, {CALL, 470, +1}]
    """
    return build_strategy(symbol, legs)


# ── Screener ──────────────────────────────────────────────────────────────────

@mcp.tool()
def screen_list_scans() -> list[str]:
    """List all available scan names (built-in templates + user-saved scans)."""
    return list_scans()


@mcp.tool()
def screen_run_scan(scan_name: str) -> dict:
    """Run a named scan across its universe and return ranked matches with metrics.

    Built-in scans: high_iv_rank_premium_sellers, low_iv_rank_debit_buyers
    """
    return run_scan(scan_name)


@mcp.tool()
def screen_save_scan(
    name: str,
    universe: list[str],
    filters: list[dict],
    sort_by: str | None = None,
    sort_dir: Literal["asc", "desc"] = "desc",
    limit: int = 20,
) -> str:
    """Save a custom scan spec for later use.

    Each filter dict: {"field": str, "op": "gt"|"lt"|"gte"|"lte"|"eq"|"between", "value": float|[float,float]}
    Supported fields: iv_rank, iv_percentile, atm_iv, underlying_price
    """
    parsed_filters = [Filter(**f) for f in filters]
    spec = ScanSpec(
        name=name,
        universe=universe,
        filters=parsed_filters,
        sort_by=sort_by,
        sort_dir=sort_dir,
        limit=limit,
    )
    path = save_scan(spec)
    return f"Scan '{name}' saved to {path}"


# ── ToS desktop automation (Phase 3 stub) ────────────────────────────────────

@mcp.tool()
def request_tos_scan(scan_name: str) -> dict:
    """Request a thinkscript scan from the ToS desktop app (Phase 3).

    The ToS export worker must be running on a machine with thinkorswim desktop
    logged in. This tool enqueues the request and polls the watch folder for
    the exported CSV.

    NOT YET IMPLEMENTED — returns a placeholder until Phase 3 is built.
    """
    return {
        "status": "not_implemented",
        "message": (
            f"ToS automation worker (Phase 3) is not yet running. "
            f"Scan '{scan_name}' cannot be executed. "
            f"Use screen_run_scan() for API-based screening instead."
        ),
    }


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
