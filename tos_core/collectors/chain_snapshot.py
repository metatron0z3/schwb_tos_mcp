"""Chain snapshot collector — runs every 5 minutes during market hours.

Fetches full option chain for every active watchlist symbol, writes to QuestDB,
detects unusual volume, writes events to QuestDB + postgres signal_catalog.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime

from tos_core.chains import OptionChainResult, fetch_option_chain
from tos_core.db.postgres import get_postgres
from tos_core.db.questdb import get_questdb
from tos_core.detection.sweep import detect_sweeps
from tos_core.detection.unusual_volume import build_signal_catalog_row, detect_unusual_events

log = logging.getLogger(__name__)

# Per-symbol cache: contract_symbol → {"volume": int, "ask": float, "bid": float}
_prev_snapshots: dict[str, dict[str, dict]] = {}


def _chain_to_rows(chain: OptionChainResult, ts: datetime) -> list[dict]:
    """Flatten an OptionChainResult into QuestDB row dicts."""
    rows = []
    for c in chain.contracts:
        intrinsic = max(0.0, (chain.underlying_price - c.strike) if c.contract_type == "CALL"
                        else (c.strike - chain.underlying_price))
        extrinsic = max(0.0, c.mark - intrinsic)
        rows.append({
            "snapshot_ts": ts,
            "underlying_symbol": chain.symbol,
            "expiry": c.expiration,
            "days_to_expiry": c.dte,
            "strike": c.strike,
            "option_type": c.contract_type[0],
            "bid": c.bid,
            "ask": c.ask,
            "last": c.last,
            "mark": c.mark,
            "volume": c.volume,
            "open_interest": c.open_interest,
            "delta": c.delta,
            "gamma": c.gamma,
            "theta": c.theta,
            "vega": c.vega,
            "rho": c.rho,
            "implied_vol": c.implied_volatility,
            "iv_rank": 0.0,
            "iv_percentile": 0.0,
            "underlying_price": chain.underlying_price,
            "in_the_money": c.in_the_money,
            "theo_price": c.theoretical_value,
            "intrinsic_value": round(intrinsic, 4),
            "extrinsic_value": round(extrinsic, 4),
            "bid_size": 0,
            "ask_size": 0,
            "last_trade_size": 0,
            "open_price": 0.0,
            "high_price": 0.0,
            "low_price": 0.0,
            "net_change": 0.0,
            "volatility_change": 0.0,
            "multiplier": 100,
        })
    return rows


def _get_baseline(symbol: str, pg) -> dict:
    """Load current volume baseline for a symbol from postgres."""
    rows = pg.fetchall(
        "SELECT expiry::text, strike, option_type, avg_volume_10d, avg_volume_20d "
        "FROM options_volume_baseline WHERE symbol = %s",
        (symbol,),
    )
    return {
        (r["expiry"], r["strike"], r["option_type"]): r
        for r in rows
    }


def collect_chain_snapshot(symbol: str) -> dict:
    """Fetch chain for one symbol, write to QuestDB, detect unusual + sweeps.

    Returns summary dict with counts.
    """
    ts = datetime.now(UTC)
    qdb = get_questdb()
    pg = get_postgres()

    chain = fetch_option_chain(symbol, contract_type="ALL")
    rows = _chain_to_rows(chain, ts)

    # Write full chain snapshot
    qdb.write_rows("options_chain_snapshots", rows, ts_col="snapshot_ts")
    log.debug("%s: wrote %d chain rows", symbol, len(rows))

    # Unusual volume detection
    baseline = _get_baseline(symbol, pg)
    prev_vols = {
        sym: d.get("volume", 0)
        for sym, d in _prev_snapshots.get(symbol, {}).items()
    }
    events = detect_unusual_events(chain, baseline, prev_vols, ts=ts)
    if events:
        qdb.write_rows("options_unusual_volume_events", events, ts_col="detected_ts")
        catalog_rows = [build_signal_catalog_row(e) for e in events]
        pg.upsert_many("signal_catalog", catalog_rows, conflict_cols=["id"])
        log.info("%s: %d unusual volume events detected", symbol, len(events))

    # Sweep detection
    prev_full = _prev_snapshots.get(symbol, {})
    sweeps = detect_sweeps(chain, prev_full, ts=ts)
    if sweeps:
        qdb.write_rows("options_sweep_events", sweeps, ts_col="event_ts")
        log.info("%s: %d sweep events detected", symbol, len(sweeps))

    # Update prev snapshot cache
    _prev_snapshots[symbol] = {
        c.symbol: {"volume": c.volume, "ask": c.ask, "bid": c.bid}
        for c in chain.contracts
    }

    return {
        "symbol": symbol,
        "ts": ts.isoformat(),
        "chain_rows": len(rows),
        "unusual_events": len(events),
        "sweep_events": len(sweeps),
    }


def collect_all_snapshots(symbols: list[str]) -> list[dict]:
    """Collect chain snapshots for all symbols. Errors per symbol are logged, not raised."""
    results = []
    for sym in symbols:
        try:
            results.append(collect_chain_snapshot(sym))
        except Exception as e:
            log.error("Chain snapshot failed for %s: %s", sym, e)
            results.append({"symbol": sym, "error": str(e)})
    return results
