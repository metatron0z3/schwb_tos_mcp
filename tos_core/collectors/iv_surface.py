"""IV surface snapshot collector — runs hourly during market hours."""
from __future__ import annotations

import logging
from datetime import UTC, datetime

from tos_core.chains import fetch_option_chain, fetch_price_history
from tos_core.db.questdb import get_questdb
from tos_core.detection.iv_surface_compute import compute_iv_surface

log = logging.getLogger(__name__)


def collect_iv_surface(symbol: str) -> dict:
    """Fetch chain, compute IV surface, write to QuestDB iv_surface_snapshots."""
    ts = datetime.now(UTC)
    qdb = get_questdb()

    chain = fetch_option_chain(symbol, contract_type="ALL")

    # Fetch 60 daily closes for HV computation
    try:
        df = fetch_price_history(symbol, period_type="month", period=3, frequency_type="daily")
        close_prices = df["close"].tolist() if not df.empty else None
    except Exception:
        close_prices = None

    rows = compute_iv_surface(chain, close_prices=close_prices, ts=ts)

    # Filter out rows with no ATM IV
    valid_rows = [r for r in rows if r.get("atm_iv") is not None]
    if valid_rows:
        qdb.write_rows("iv_surface_snapshots", valid_rows, ts_col="snapshot_ts")
        log.debug("%s: wrote %d IV surface rows", symbol, len(valid_rows))

    return {"symbol": symbol, "ts": ts.isoformat(), "expirations": len(valid_rows)}


def collect_iv_surface_for_symbols(symbols: list[str]) -> list[dict]:
    results = []
    for sym in symbols:
        try:
            results.append(collect_iv_surface(sym))
        except Exception as e:
            log.error("IV surface failed for %s: %s", sym, e)
            results.append({"symbol": sym, "error": str(e)})
    return results
