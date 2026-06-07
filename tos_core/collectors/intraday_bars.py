"""Intraday bar collector — pulls 1m/5m/15m bars from Schwab price history."""
from __future__ import annotations

import logging
from datetime import UTC

from tos_core.chains import fetch_price_history
from tos_core.db.questdb import get_questdb

log = logging.getLogger(__name__)


def _bars_to_rows(df, symbol: str, resolution: str, source: str = "schwab") -> list[dict]:
    rows = []
    for ts, row in df.iterrows():
        rows.append({
            "bar_ts": (
                ts.to_pydatetime().replace(tzinfo=UTC)
                if ts.tzinfo is None
                else ts.to_pydatetime()
            ),
            "symbol": symbol,
            "resolution": resolution,
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": int(row["volume"]),
            "vwap": 0.0,
            "source": source,
        })
    return rows


def collect_intraday_bars(symbol: str, resolution: str = "1m") -> dict:
    """Fetch intraday bars for a symbol and write to QuestDB.

    resolution: '1m', '5m', '15m', '1d'
    """
    qdb = get_questdb()

    res_map = {
        "1m":  ("minute", 1),
        "5m":  ("minute", 5),
        "15m": ("minute", 15),
        "1h":  ("minute", 60),
        "1d":  ("daily",  1),
    }
    freq_type, freq = res_map.get(resolution, ("minute", 1))

    df = fetch_price_history(
        symbol,
        period_type="day",
        period=1,
        frequency_type=freq_type,
        frequency=freq,
    )

    if df.empty:
        return {"symbol": symbol, "resolution": resolution, "rows": 0}

    rows = _bars_to_rows(df, symbol, resolution)
    qdb.write_rows("underlying_intraday_bars", rows, ts_col="bar_ts")
    log.debug("%s %s: wrote %d bars", symbol, resolution, len(rows))
    return {"symbol": symbol, "resolution": resolution, "rows": len(rows)}


def collect_daily_bars(symbol: str, years: int = 2) -> dict:
    """Fetch daily OHLCV bars (up to `years` years back) and write to QuestDB."""
    qdb = get_questdb()
    df = fetch_price_history(symbol, period_type="year", period=years, frequency_type="daily")
    if df.empty:
        return {"symbol": symbol, "resolution": "1d", "rows": 0}
    rows = _bars_to_rows(df, symbol, "1d")
    qdb.write_rows("underlying_intraday_bars", rows, ts_col="bar_ts")
    log.debug("%s 1d: wrote %d daily bars", symbol, len(rows))
    return {"symbol": symbol, "resolution": "1d", "rows": len(rows)}


def collect_bars_for_symbols(symbols: list[str], resolution: str = "1m") -> list[dict]:
    results = []
    for sym in symbols:
        try:
            results.append(collect_intraday_bars(sym, resolution))
        except Exception as e:
            log.error("Bar collection failed for %s %s: %s", sym, resolution, e)
            results.append({"symbol": sym, "resolution": resolution, "error": str(e)})
    return results
