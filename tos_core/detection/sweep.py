"""Sweep detection from chain snapshot diffs.

A sweep is inferred when a contract gains a large block of volume between
consecutive 5-minute snapshots at or above the ask price — signaling an
aggressive buyer who wanted immediate fills regardless of price.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tos_core.chains import OptionChainResult

# Volume gained above this between snapshots → likely a sweep
_SWEEP_MIN_DELTA: dict[str, int] = {
    "TSLA": 1000,
    "SPY":  5000,
    "SPX":  500,
    "SPXW": 500,
}
_DEFAULT_SWEEP_MIN_DELTA = 500


def _sweep_threshold(symbol: str) -> int:
    return _SWEEP_MIN_DELTA.get(symbol, _DEFAULT_SWEEP_MIN_DELTA)


def detect_sweeps(
    chain: OptionChainResult,
    prev_snapshot: dict[str, dict],  # contract_symbol → {"volume": int, "ask": float, "bid": float}
    ts: datetime | None = None,
) -> list[dict]:
    """Detect sweep-style volume prints from snapshot-to-snapshot volume diff.

    Args:
        chain: Current chain snapshot.
        prev_snapshot: Previous snapshot data keyed by contract symbol.
        ts: Event timestamp.

    Returns:
        List of sweep event dicts.
    """
    if ts is None:
        ts = datetime.now(UTC)

    threshold = _sweep_threshold(chain.symbol)
    sweeps: list[dict] = []

    for contract in chain.contracts:
        prev = prev_snapshot.get(contract.symbol)
        if prev is None:
            continue

        vol_delta = contract.volume - prev.get("volume", 0)
        if vol_delta < threshold:
            continue

        above_ask = contract.last >= contract.ask and contract.ask > 0
        below_bid = contract.last <= contract.bid and contract.bid > 0

        side = "UNKNOWN"
        if above_ask:
            side = "BUY"
        elif below_bid:
            side = "SELL"

        premium = contract.mark * vol_delta * 100

        sweeps.append({
            "event_ts": ts,
            "underlying_symbol": chain.symbol,
            "expiry": contract.expiration,
            "days_to_expiry": contract.dte,
            "strike": contract.strike,
            "option_type": contract.contract_type[0],
            "total_size": vol_delta,
            "avg_fill_price": contract.last or contract.mark,
            "premium": round(premium, 2),
            "exchange_count": 1,  # Schwab does not provide per-exchange breakdown
            "exchanges": "UNKNOWN",
            "time_window_ms": 300_000,  # 5-minute window
            "side": side,
            "implied_vol": contract.implied_volatility,
            "delta": contract.delta,
            "underlying_price": chain.underlying_price,
            "above_ask": above_ask,
            "below_bid": below_bid,
        })

    return sweeps
