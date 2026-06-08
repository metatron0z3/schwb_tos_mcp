"""FastMCP server — thin tool handlers that delegate to tos_core.

Run:
    make serve-mcp          (stdio, for Claude Code / IDE integration)
    uv run python -m tos_mcp.server

All MCP tools are read-only. Order placement is not exposed here.
"""
from __future__ import annotations

from datetime import date, datetime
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
        "declarative stock screening, unusual options volume detection, and signal catalog. "
        "All live data via Schwab API. Historical signals stored in QuestDB + PostgreSQL."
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

    Each filter dict: {"field": str, "op": "gt|lt|gte|lte|eq|between", "value": float|[float,float]}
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


# ── Unusual volume & signals (DB-backed) ─────────────────────────────────────

@mcp.tool()
def get_unusual_volume_events(
    symbol: str | None = None,
    start_ts: str | None = None,
    end_ts: str | None = None,
    min_ratio: float = 3.0,
    min_premium: float = 50_000,
    limit: int = 100,
) -> dict:
    """Query detected unusual options volume events from QuestDB.

    - symbol: filter to one ticker (optional)
    - start_ts / end_ts: ISO datetime strings (e.g. '2025-01-15T09:30:00Z')
    - min_ratio: minimum volume_ratio_20d (default 3.0)
    - min_premium: minimum premium_total in dollars (default 50000)
    """
    from tos_core.db.questdb import get_questdb
    qdb = get_questdb()

    conditions = [f"volume_ratio_20d >= {min_ratio}", f"premium_total >= {min_premium}"]
    if symbol:
        conditions.append(f"underlying_symbol = '{symbol.upper()}'")
    if start_ts:
        conditions.append(f"detected_ts >= '{start_ts}'")
    if end_ts:
        conditions.append(f"detected_ts <= '{end_ts}'")

    where = " AND ".join(conditions)
    rows = qdb.query(
        f"SELECT * FROM options_unusual_volume_events WHERE {where} "
        f"ORDER BY detected_ts DESC LIMIT {limit}"
    )
    return {"count": len(rows), "events": rows}


@mcp.tool()
def get_chain_snapshot(symbol: str, ts: str | None = None) -> dict:
    """Get the most recent (or specific-timestamp) option chain snapshot from QuestDB.

    - symbol: ticker symbol
    - ts: ISO datetime — if provided, returns the snapshot nearest to that time
    """
    from tos_core.db.questdb import get_questdb
    qdb = get_questdb()

    sym = symbol.upper()
    if ts:
        rows = qdb.query(
            f"SELECT * FROM options_chain_snapshots "
            f"WHERE underlying_symbol = '{sym}' "
            f"AND snapshot_ts <= '{ts}' "
            f"LATEST ON snapshot_ts PARTITION BY strike, option_type, expiry"
        )
    else:
        rows = qdb.query(
            f"SELECT * FROM options_chain_snapshots "
            f"WHERE underlying_symbol = '{sym}' "
            f"LATEST ON snapshot_ts PARTITION BY strike, option_type, expiry"
        )

    underlying_price = rows[0].get("underlying_price", 0) if rows else 0
    snapshot_ts = rows[0].get("snapshot_ts") if rows else None
    return {
        "symbol": sym,
        "snapshot_ts": snapshot_ts,
        "underlying_price": underlying_price,
        "contract_count": len(rows),
        "contracts": rows,
    }


@mcp.tool()
def get_signal_catalog(
    symbol: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    min_premium: float | None = None,
    option_type: Literal["C", "P", "ALL"] = "ALL",
    limit: int = 200,
) -> dict:
    """Query the signal catalog (all detected unusual volume events with follow-through).

    Returns signals with forward returns filled in (1d, 5d, 10d) by the nightly job.
    """
    from tos_core.db.postgres import get_postgres
    pg = get_postgres()

    conditions = []
    params: list = []
    if symbol:
        conditions.append("symbol = %s")
        params.append(symbol.upper())
    if start_date:
        conditions.append("detected_at >= %s")
        params.append(start_date)
    if end_date:
        conditions.append("detected_at <= %s")
        params.append(end_date)
    if min_premium:
        conditions.append("premium_total >= %s")
        params.append(min_premium)
    if option_type != "ALL":
        conditions.append("option_type = %s")
        params.append(option_type)

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    rows = pg.fetchall(
        f"SELECT * FROM signal_catalog {where} "
        f"ORDER BY detected_at DESC LIMIT {limit}",
        tuple(params) if params else None,
    )
    return {"count": len(rows), "signals": rows}


@mcp.tool()
def get_signal_clusters(
    symbol: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = 50,
) -> dict:
    """Query signal clusters — multiple unusual volume events in the same ticker, grouped."""
    from tos_core.db.postgres import get_postgres
    pg = get_postgres()

    conditions = []
    params: list = []
    if symbol:
        conditions.append("symbol = %s")
        params.append(symbol.upper())
    if start_date:
        conditions.append("detected_at >= %s")
        params.append(start_date)
    if end_date:
        conditions.append("detected_at <= %s")
        params.append(end_date)

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    rows = pg.fetchall(
        f"SELECT * FROM signal_clusters {where} "
        f"ORDER BY detected_at DESC LIMIT {limit}",
        tuple(params) if params else None,
    )
    return {"count": len(rows), "clusters": rows}


@mcp.tool()
def get_iv_surface(symbol: str, ts: str | None = None) -> dict:
    """Get IV surface snapshot (term structure + skew) for a symbol.

    Returns ATM IV, 25-delta skew, and HV ratios per expiration.
    """
    from tos_core.db.questdb import get_questdb
    qdb = get_questdb()

    sym = symbol.upper()
    if ts:
        rows = qdb.query(
            f"SELECT * FROM iv_surface_snapshots "
            f"WHERE symbol = '{sym}' AND snapshot_ts <= '{ts}' "
            f"LATEST ON snapshot_ts PARTITION BY expiry"
        )
    else:
        rows = qdb.query(
            f"SELECT * FROM iv_surface_snapshots "
            f"WHERE symbol = '{sym}' "
            f"LATEST ON snapshot_ts PARTITION BY expiry"
        )

    snap_ts = rows[0].get("snapshot_ts") if rows else None
    return {"symbol": sym, "snapshot_ts": snap_ts, "surface": rows}


@mcp.tool()
def get_ticker_daily_summary(
    symbol: str,
    start_date: str,
    end_date: str | None = None,
) -> dict:
    """Get daily aggregated options metrics (P/C ratio, unusual event counts, IV) for a symbol."""
    from tos_core.db.questdb import get_questdb
    qdb = get_questdb()

    sym = symbol.upper()
    end = end_date or datetime.utcnow().strftime("%Y-%m-%d")
    rows = qdb.query(
        f"SELECT * FROM ticker_daily_summary "
        f"WHERE symbol = '{sym}' "
        f"AND trade_date >= '{start_date}T00:00:00.000000Z' "
        f"AND trade_date <= '{end}T23:59:59.000000Z' "
        f"ORDER BY trade_date ASC"
    )
    return {"symbol": sym, "count": len(rows), "summaries": rows}


@mcp.tool()
def get_underlying_bars(
    symbol: str,
    resolution: Literal["1m", "5m", "15m", "1h", "1d"] = "1d",
    start_ts: str | None = None,
    end_ts: str | None = None,
    limit: int = 500,
) -> dict:
    """Get intraday or daily OHLCV bars for a symbol from QuestDB.

    resolution: '1m', '5m', '15m', '1h', '1d'
    """
    from tos_core.db.questdb import get_questdb
    qdb = get_questdb()

    sym = symbol.upper()
    conditions = [f"symbol = '{sym}'", f"resolution = '{resolution}'"]
    if start_ts:
        conditions.append(f"bar_ts >= '{start_ts}'")
    if end_ts:
        conditions.append(f"bar_ts <= '{end_ts}'")

    where = " AND ".join(conditions)
    rows = qdb.query(
        f"SELECT bar_ts, open, high, low, close, volume, vwap "
        f"FROM underlying_intraday_bars "
        f"WHERE {where} ORDER BY bar_ts ASC LIMIT {limit}"
    )
    return {"symbol": sym, "resolution": resolution, "count": len(rows), "bars": rows}


@mcp.tool()
def get_watchlist() -> dict:
    """Get the current watchlist of symbols being collected."""
    from tos_core.db.postgres import get_postgres
    pg = get_postgres()
    rows = pg.fetchall(
        "SELECT symbol, active, priority, sector, market_cap_tier, earnings_date, notes "
        "FROM watchlist ORDER BY priority, symbol"
    )
    return {"count": len(rows), "symbols": rows}


@mcp.tool()
def update_watchlist(
    symbol: str,
    active: bool = True,
    priority: int = 2,
    notes: str | None = None,
) -> str:
    """Add or update a symbol in the watchlist.

    priority: 1=high, 2=medium, 3=low
    """
    from tos_core.db.postgres import get_postgres
    pg = get_postgres()
    sym = symbol.upper()
    pg.execute(
        "INSERT INTO watchlist (symbol, active, priority, notes, updated_at) "
        "VALUES (%(symbol)s, %(active)s, %(priority)s, %(notes)s, NOW()) "
        "ON CONFLICT (symbol) DO UPDATE SET active = EXCLUDED.active, "
        "priority = EXCLUDED.priority, notes = EXCLUDED.notes, updated_at = NOW()",
        {"symbol": sym, "active": active, "priority": priority, "notes": notes},
    )
    return f"Watchlist updated: {sym} active={active} priority={priority}"


@mcp.tool()
def get_earnings_calendar(
    symbol: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict:
    """Get earnings calendar entries. Optionally filter by symbol and/or date range."""
    from tos_core.db.postgres import get_postgres
    pg = get_postgres()

    conditions = []
    params: list = []
    if symbol:
        conditions.append("symbol = %s")
        params.append(symbol.upper())
    if start_date:
        conditions.append("earnings_date >= %s")
        params.append(start_date)
    if end_date:
        conditions.append("earnings_date <= %s")
        params.append(end_date)

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    rows = pg.fetchall(
        f"SELECT * FROM earnings_calendar {where} ORDER BY earnings_date ASC",
        tuple(params) if params else None,
    )
    return {"count": len(rows), "events": rows}


# ── UOA lifecycle tools ───────────────────────────────────────────────────────

@mcp.tool()
def uoa_register_trade_batch(requests: list[dict]) -> dict:
    """Register a batch of UOA trade requests from the unusual-option-volume repo.

    Each request dict must include: trade_key, ticker, primary_trade_date,
    requested_start_date, and optionally legs (list of leg dicts).

    Upserts rows into uoa_trade_requests and uoa_trade_legs.
    Returns registration counts and any per-row errors.
    """
    from tos_core.uoa_lifecycle import register_trade_batch
    return register_trade_batch(requests)


@mcp.tool()
def uoa_resolve_trade_legs(trade_key: str | None = None) -> dict:
    """Resolve pending trade legs to Schwab option symbols via the live chain.

    - trade_key: if provided, resolves only legs for that trade; otherwise all pending legs
    - Updates uoa_trade_legs with schwab_option_symbol and resolution_status
    - Emits audit rows for inexact strike matches and failures
    """
    from tos_core.uoa_lifecycle import resolve_trade_leg_symbols
    return resolve_trade_leg_symbols(trade_key)


@mcp.tool()
def uoa_collect_trade_validation_data(trade_key: str) -> dict:
    """Collect live chain evidence for all legs of a UOA trade.

    Fetches bid/ask/mark/Greeks and writes to uoa_trade_validation_evidence_snapshots.
    Exports evidence only — no validation decisions are made here.

    Returns counts of evidence rows written and any data quality audit rows.
    """
    from tos_core.uoa_lifecycle import collect_trade_validation_data
    return collect_trade_validation_data(trade_key)


@mcp.tool()
def uoa_export_trade_validation_data(trade_keys: list[str] | None = None) -> dict:
    """Export validation evidence for one or more trades in the UOA repo import shape.

    - trade_keys: list of trade_key strings; if omitted, exports all trades
    - Returns shape: {generated_at, source, records: [{trade_key, ticker,
      primary_trade_date, expiry_date, request, legs, validation_market_data}]}
    """
    from tos_core.uoa_lifecycle import export_trade_validation_data
    return export_trade_validation_data(trade_keys)


@mcp.tool()
def uoa_collect_trade_lifecycle(trade_key: str, refresh: bool = False) -> dict:
    """Collect option mark/Greeks path and underlying bars for a trade's full lifecycle.

    For live contracts: fetches current chain snapshot.
    For expired contracts: reads from options_chain_snapshots in QuestDB.
    Writes uoa_option_lifecycle_snapshots and uoa_underlying_lifecycle_bars.

    Never silently falls back to intrinsic value — emits explicit audit gaps
    if historical marks are unavailable.
    """
    from tos_core.uoa_lifecycle import collect_trade_lifecycle
    return collect_trade_lifecycle(trade_key, refresh=refresh)


@mcp.tool()
def uoa_collect_trade_lifecycle_batch(
    limit: int | None = None,
    status: str = "registered",
) -> dict:
    """Collect lifecycle data for multiple trades with the given status.

    - limit: max number of trades to process
    - status: uoa_trade_requests.status filter (default: 'registered')

    Returns per-trade results and counts.
    """
    from tos_core.uoa_lifecycle import collect_trade_lifecycle_batch
    return collect_trade_lifecycle_batch(limit=limit, status=status)


@mcp.tool()
def uoa_get_trade_lifecycle(trade_key: str) -> dict:
    """Get the full lifecycle data for a single UOA trade.

    Returns: request metadata, legs, option lifecycle snapshots,
    underlying bars, computed metrics, and quality audit rows.
    """
    from tos_core.uoa_lifecycle import get_trade_lifecycle
    return get_trade_lifecycle(trade_key)


@mcp.tool()
def uoa_export_trade_lifecycle_batch(
    trade_keys: list[str] | None = None,
    tags_any: list[str] | None = None,
) -> dict:
    """Export full lifecycle data for multiple trades in the UOA repo import shape.

    - trade_keys: filter to specific trades (optional)
    - tags_any: filter to trades with any of these sector_tags (optional)

    Returns shape: {generated_at, source, records: [{trade_key, ticker,
    primary_trade_date, expiry_date, request, legs, validation_market_data,
    option_lifecycle_snapshots, underlying_lifecycle_bars, lifecycle_metrics,
    quality_audit}]}
    """
    from tos_core.uoa_lifecycle import export_trade_lifecycle_batch
    return export_trade_lifecycle_batch(trade_keys=trade_keys, tags_any=tags_any)


@mcp.tool()
def uoa_compute_lifecycle_metrics(
    trade_key: str,
    metric_version: str = "uoa-lifecycle-v1",
) -> dict:
    """Compute lifecycle P&L metrics for a UOA trade from collected snapshots.

    Computes: max_profit, max_loss, first_profitable_mark_ts, stop/take-profit
    thresholds (50%/100%), expired_itm, expired_worthless, data_quality_score.

    Uses actual mark path only. Flags explicitly when historical marks are
    unavailable rather than falling back to intrinsic value.
    """
    from tos_core.uoa_lifecycle import compute_uoa_lifecycle_metrics
    return compute_uoa_lifecycle_metrics(trade_key, metric_version=metric_version)


@mcp.tool()
def uoa_data_quality_report(trade_key: str | None = None) -> dict:
    """Return data quality audit rows for UOA trades.

    - trade_key: if provided, returns audit rows for that trade only;
      otherwise returns the 500 most recent audit rows across all trades.

    Each row includes: trade_key, ticker, check_name, severity, message, details.
    """
    from tos_core.uoa_lifecycle import data_quality_report
    return data_quality_report(trade_key)


@mcp.tool()
def trigger_chain_snapshot(symbol: str) -> dict:
    """Trigger an on-demand chain snapshot for a symbol (outside the normal 5-min schedule).

    Fetches live chain data, writes to QuestDB, runs unusual volume detection.
    """
    from tos_core.collectors.chain_snapshot import collect_chain_snapshot
    return collect_chain_snapshot(symbol.upper())


@mcp.tool()
def get_volume_baseline(
    symbol: str,
    strike: float,
    expiry: str,
    option_type: Literal["C", "P"] = "C",
) -> dict:
    """Get the historical average volume baseline for a specific contract.

    Used to understand what 'normal' volume looks like for a given strike/expiry.
    """
    from tos_core.db.postgres import get_postgres
    pg = get_postgres()

    row = pg.fetchone(
        "SELECT * FROM options_volume_baseline "
        "WHERE symbol = %s AND expiry = %s AND strike = %s AND option_type = %s",
        (symbol.upper(), expiry, strike, option_type),
    )
    if row is None:
        return {"found": False, "symbol": symbol, "strike": strike, "expiry": expiry}
    return {"found": True, **row}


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
