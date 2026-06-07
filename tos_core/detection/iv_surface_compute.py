"""Compute IV surface (term structure + skew) from a raw chain snapshot."""
from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from tos_core.chains import OptionChainResult

# HV windows in trading days
_HV_WINDOWS = [10, 20, 30]


def _hv(prices: list[float], window: int) -> float | None:
    """Annualized realized vol from a list of closing prices."""
    if len(prices) < window + 1:
        return None
    arr = np.array(prices[-(window + 1):])
    log_ret = np.log(arr[1:] / arr[:-1])
    return float(log_ret.std() * math.sqrt(252))


def _nearest_delta_iv(contracts: list, target_delta: float) -> float | None:
    """Find the contract whose abs(delta) is nearest to target_delta and return its IV."""
    if not contracts:
        return None
    best = min(contracts, key=lambda c: abs(abs(c.delta) - target_delta))
    if abs(abs(best.delta) - target_delta) > 0.15:  # too far, skip
        return None
    return best.implied_volatility


def compute_iv_surface(
    chain: OptionChainResult,
    close_prices: list[float] | None = None,
    ts: datetime | None = None,
) -> list[dict]:
    """Compute IV surface rows (one per expiration) from a chain snapshot.

    Args:
        chain: Full option chain with all expirations.
        close_prices: Last 60 daily closes for HV computation (optional).
        ts: Snapshot timestamp.

    Returns:
        List of iv_surface_snapshots rows, one per expiration.
    """
    if ts is None:
        ts = datetime.now(UTC)

    hv10 = _hv(close_prices, 10) if close_prices else None
    hv20 = _hv(close_prices, 20) if close_prices else None
    hv30 = _hv(close_prices, 30) if close_prices else None

    rows: list[dict] = []

    for expiry in chain.expirations():
        exp_contracts = chain.by_expiration(expiry)
        calls = [c for c in exp_contracts if c.contract_type == "CALL"]
        puts = [c for c in exp_contracts if c.contract_type == "PUT"]

        if not calls and not puts:
            continue

        dte = exp_contracts[0].dte if exp_contracts else 0

        # ATM IV: nearest-to-ATM call
        atm_call = (
            min(calls, key=lambda c: abs(c.strike - chain.underlying_price))
            if calls else None
        )
        atm_iv = atm_call.implied_volatility if atm_call else None

        # Delta-based skew
        call_25d = _nearest_delta_iv(calls, 0.25)
        put_25d = _nearest_delta_iv(puts, 0.25)
        call_10d = _nearest_delta_iv(calls, 0.10)
        put_10d = _nearest_delta_iv(puts, 0.10)
        skew_25d = (put_25d - call_25d) if (put_25d and call_25d) else None

        iv_hv_ratio = (atm_iv / hv20) if (atm_iv and hv20 and hv20 > 0) else None

        rows.append({
            "snapshot_ts": ts,
            "symbol": chain.symbol,
            "expiry": expiry,
            "days_to_expiry": dte,
            "atm_iv": atm_iv,
            "call_25d_iv": call_25d,
            "put_25d_iv": put_25d,
            "skew_25d": skew_25d,
            "call_10d_iv": call_10d,
            "put_10d_iv": put_10d,
            "iv_rank": None,  # enriched by caller
            "iv_percentile": None,
            "hv_10d": hv10,
            "hv_20d": hv20,
            "hv_30d": hv30,
            "iv_hv_ratio": iv_hv_ratio,
            "term_slope": None,  # computed after all expirations collected
        })

    # Compute term slope: diff between last and first expiry ATM IV
    valid = [r for r in rows if r["atm_iv"] is not None]
    if len(valid) >= 2:
        term_slope = valid[-1]["atm_iv"] - valid[0]["atm_iv"]
        for r in rows:
            r["term_slope"] = round(term_slope, 6)

    return rows
