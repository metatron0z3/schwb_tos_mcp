"""Historical backfill — one-time setup job to seed historical data.

Run via: make backfill SYMBOL=TSLA START=2024-01-01
"""
from __future__ import annotations

import logging
from datetime import UTC, date, timedelta

from tos_core.chains import fetch_option_chain, fetch_price_history
from tos_core.collectors.chain_snapshot import _chain_to_rows
from tos_core.collectors.intraday_bars import _bars_to_rows
from tos_core.db.questdb import get_questdb

log = logging.getLogger(__name__)

# Per-symbol backfill start dates from the plan
BACKFILL_STARTS: dict[str, date] = {
    "TSLA": date(2024, 1, 1),
    "NVDA": date(2024, 1, 1),
    "SPY":  date(2023, 1, 1),
    "QQQ":  date(2023, 1, 1),
    "AAPL": date(2024, 1, 1),
    "AMD":  date(2024, 1, 1),
    "META": date(2024, 1, 1),
    "AMZN": date(2024, 6, 1),
    "MSFT": date(2024, 6, 1),
    "SPX":  date(2024, 1, 1),
    "SPXW": date(2024, 1, 1),
    "GLD":  date(2024, 1, 1),
    "TLT":  date(2024, 1, 1),
}


def _trading_days(start: date, end: date) -> list[date]:
    """Approximate trading days (Mon–Fri, no holidays)."""
    days = []
    cur = start
    while cur <= end:
        if cur.weekday() < 5:
            days.append(cur)
        cur += timedelta(days=1)
    return days


def backfill_daily_bars(symbol: str, start: date, end: date | None = None) -> dict:
    """Backfill daily OHLCV bars from Schwab price history."""
    if end is None:
        end = date.today()
    qdb = get_questdb()

    years = max(1, (end - start).days // 365 + 1)
    df = fetch_price_history(
        symbol, period_type="year", period=min(years, 20), frequency_type="daily"
    )
    df = df[df.index.date >= start]  # type: ignore[attr-defined]

    if df.empty:
        log.warning("%s: no daily bar data returned", symbol)
        return {"symbol": symbol, "bars": 0}

    rows = _bars_to_rows(df, symbol, "1d")
    qdb.write_rows("underlying_intraday_bars", rows, ts_col="bar_ts")
    log.info("%s: backfilled %d daily bars (%s → %s)", symbol, len(rows), start, end)
    return {"symbol": symbol, "bars": len(rows)}


def backfill_chain_eod(symbol: str, target_date: date) -> dict:
    """Fetch EOD option chain for a single historical date.

    Schwab's historical chain endpoint: from_date=to_date=target_date.
    Note: Schwab may limit how far back historical chains go.
    """
    from datetime import datetime
    qdb = get_questdb()

    try:
        chain = fetch_option_chain(
            symbol, contract_type="ALL",
            from_date=target_date, to_date=target_date,
        )
    except Exception as e:
        log.warning("%s %s: chain fetch failed: %s", symbol, target_date, e)
        return {"symbol": symbol, "date": str(target_date), "rows": 0, "error": str(e)}

    ts = datetime.combine(target_date, datetime.min.time()).replace(tzinfo=UTC)
    ts = ts.replace(hour=20, minute=0)  # treat as 4pm ET close
    rows = _chain_to_rows(chain, ts)
    if rows:
        qdb.write_rows("options_chain_snapshots", rows, ts_col="snapshot_ts")

    return {"symbol": symbol, "date": str(target_date), "rows": len(rows)}


def backfill_symbol(symbol: str, start: date | None = None, end: date | None = None) -> dict:
    """Full backfill for one symbol: daily bars + EOD chain snapshots."""
    if start is None:
        start = BACKFILL_STARTS.get(symbol, date(2024, 1, 1))
    if end is None:
        end = date.today()

    bars_result = backfill_daily_bars(symbol, start, end)

    # EOD chain snapshots for each trading day
    days = _trading_days(start, end)
    chain_results = []
    for d in days:
        result = backfill_chain_eod(symbol, d)
        chain_results.append(result)
        if result.get("rows", 0) > 0:
            log.debug("%s %s: %d chain rows", symbol, d, result["rows"])

    total_chain_rows = sum(r.get("rows", 0) for r in chain_results)
    return {
        "symbol": symbol,
        "start": str(start),
        "end": str(end),
        "daily_bars": bars_result.get("bars", 0),
        "trading_days": len(days),
        "chain_rows": total_chain_rows,
    }


if __name__ == "__main__":
    import argparse

    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("symbol")
    parser.add_argument("--start", default=None)
    parser.add_argument("--end", default=None)
    args = parser.parse_args()

    start = date.fromisoformat(args.start) if args.start else None
    end = date.fromisoformat(args.end) if args.end else None
    result = backfill_symbol(args.symbol, start, end)
    print(result)
