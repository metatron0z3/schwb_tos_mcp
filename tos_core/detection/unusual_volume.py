"""Unusual options volume detection.

Runs after each chain snapshot. Compares current contract volume against the
20-day baseline from postgres. Returns detected events ready to write to
QuestDB options_unusual_volume_events and postgres signal_catalog.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tos_core.chains import OptionChainResult, OptionContract

# Per-symbol thresholds (premium minimum scales with stock price / typical size)
_SYMBOL_MIN_PREMIUM: dict[str, float] = {
    "AAPL": 100_000,
    "AMZN": 150_000,
    "MSFT": 150_000,
    "SPY":  500_000,
    "SPX":  500_000,
    "SPXW": 500_000,
}
_DEFAULT_MIN_PREMIUM = 50_000

VOLUME_RATIO_THRESHOLD = 3.0
MIN_ABSOLUTE_VOLUME = 500
MAX_DTE = 90
MIN_DTE = 1


def _min_premium(symbol: str) -> float:
    return _SYMBOL_MIN_PREMIUM.get(symbol, _DEFAULT_MIN_PREMIUM)


def _moneyness(contract: OptionContract, underlying_price: float) -> tuple[str, float]:
    """Returns (moneyness_label, otm_pct)."""
    if underlying_price <= 0:
        return "ATM", 0.0
    if contract.contract_type == "CALL":
        otm_pct = (contract.strike - underlying_price) / underlying_price * 100
    else:
        otm_pct = (underlying_price - contract.strike) / underlying_price * 100

    if abs(otm_pct) <= 2.0:
        label = "ATM"
    elif otm_pct > 0:
        label = "OTM"
    else:
        label = "ITM"
    return label, round(otm_pct, 4)


def _session(ts: datetime) -> str:
    """Classify time as PREMARKET / REGULAR / AFTERHOURS (ET)."""
    # ts is expected in UTC
    et_offset = -4  # EDT; use -5 for EST — simplified
    hour_et = (ts.hour + et_offset) % 24
    if 9 <= hour_et < 16 and not (hour_et == 9 and ts.minute < 30):
        return "REGULAR"
    if 4 <= hour_et < 9 or (hour_et == 9 and ts.minute < 30):
        return "PREMARKET"
    return "AFTERHOURS"


def detect_unusual_events(
    chain: OptionChainResult,
    baseline: dict[str, dict],  # (symbol, expiry_str, strike, opt_type) → baseline row
    prev_snapshot: dict[str, int] | None = None,  # contract_symbol → prior volume
    underlying_return_1d: float = 0.0,
    ts: datetime | None = None,
) -> list[dict]:
    """Detect unusual volume in a chain snapshot.

    Args:
        chain: The current option chain result.
        baseline: Dict keyed by (expiry_str, strike, type) → {avg_volume_20d, avg_volume_10d, ...}
        prev_snapshot: Prior volume per contract symbol (for volume_delta).
        underlying_return_1d: Today's underlying return so far (for context features).
        ts: Snapshot timestamp (defaults to now).

    Returns:
        List of event dicts ready to write to options_unusual_volume_events.
    """
    if ts is None:
        ts = datetime.now(UTC)

    events: list[dict] = []
    min_prem = _min_premium(chain.symbol)

    for contract in chain.contracts:
        if not (MIN_DTE <= contract.dte <= MAX_DTE):
            continue
        if contract.volume < MIN_ABSOLUTE_VOLUME:
            continue

        key = (str(contract.expiration), contract.strike, contract.contract_type[0])
        base = baseline.get(key)
        avg_20d = base["avg_volume_20d"] if base and base.get("avg_volume_20d") else None
        avg_10d = base["avg_volume_10d"] if base and base.get("avg_volume_10d") else None

        if avg_20d is None or avg_20d <= 0:
            continue

        ratio_20d = contract.volume / avg_20d
        ratio_10d = (contract.volume / avg_10d) if avg_10d and avg_10d > 0 else 0.0

        if ratio_20d < VOLUME_RATIO_THRESHOLD:
            continue

        premium = contract.mark * contract.volume * 100
        if premium < min_prem:
            continue

        moneyness, otm_pct = _moneyness(contract, chain.underlying_price)
        prior_vol = prev_snapshot.get(contract.symbol, 0) if prev_snapshot else 0
        vol_delta = contract.volume - prior_vol
        oi = max(contract.open_interest, 1)
        spread = contract.ask - contract.bid
        ba_spread_pct = (spread / contract.mark * 100) if contract.mark > 0 else 0.0
        notional = chain.underlying_price * abs(contract.delta) * contract.volume * 100

        events.append({
            "detected_ts": ts,
            "underlying_symbol": chain.symbol,
            "expiry": contract.expiration,
            "days_to_expiry": contract.dte,
            "strike": contract.strike,
            "option_type": contract.contract_type[0],
            "moneyness": moneyness,
            "otm_pct": otm_pct,
            "volume": contract.volume,
            "prior_snapshot_volume": prior_vol,
            "volume_delta": vol_delta,
            "avg_volume_10d": round(avg_10d or 0, 2),
            "avg_volume_20d": round(avg_20d, 2),
            "volume_ratio_10d": round(ratio_10d, 4),
            "volume_ratio_20d": round(ratio_20d, 4),
            "open_interest": contract.open_interest,
            "vol_oi_ratio": round(contract.volume / oi, 4),
            "bid": contract.bid,
            "ask": contract.ask,
            "mark": contract.mark,
            "ba_spread_pct": round(ba_spread_pct, 4),
            "implied_vol": round(contract.implied_volatility, 6),
            "iv_rank": 0.0,  # enriched downstream
            "iv_percentile": 0.0,
            "delta": contract.delta,
            "gamma": contract.gamma,
            "theta": contract.theta,
            "vega": contract.vega,
            "underlying_price": chain.underlying_price,
            "underlying_return_1d": underlying_return_1d,
            "premium_total": round(premium, 2),
            "notional_value": round(notional, 2),
            "detection_method": "chain_diff",
            "scanner_rank": 0,
            "session": _session(ts),
        })

    return events


def build_signal_catalog_row(event: dict, context: dict | None = None) -> dict:
    """Convert an unusual volume event into a signal_catalog row."""
    ctx = context or {}
    return {
        "detected_at": event["detected_ts"],
        "symbol": event["underlying_symbol"],
        "expiry": event.get("expiry"),
        "days_to_expiry": event.get("days_to_expiry"),
        "strike": event.get("strike"),
        "option_type": event.get("option_type"),
        "moneyness": event.get("moneyness"),
        "otm_pct": event.get("otm_pct"),
        "volume": event.get("volume"),
        "volume_ratio_20d": event.get("volume_ratio_20d"),
        "premium_total": event.get("premium_total"),
        "implied_vol": event.get("implied_vol"),
        "iv_rank": event.get("iv_rank"),
        "delta": event.get("delta"),
        "underlying_price": event.get("underlying_price"),
        "detection_method": event.get("detection_method"),
        "underlying_return_1d": event.get("underlying_return_1d"),
        "underlying_return_5d": ctx.get("underlying_return_5d"),
        "iv_hv_ratio": ctx.get("iv_hv_ratio"),
        "put_call_ratio_1d": ctx.get("put_call_ratio_1d"),
        "days_to_earnings": ctx.get("days_to_earnings"),
        "vix_at_detection": ctx.get("vix_at_detection"),
        "spy_return_5d": ctx.get("spy_return_5d"),
    }
