"""Options analytics: IV rank, IV percentile, expected move, strategy builder.

IV rank and percentile use a 252-day window of 30-day realized historical
volatility as a proxy for the implied vol distribution. When you want true IV
rank (current IV vs historical IVs), build a nightly cache that stores ATM IV
from each day's chain pull and swap `_hist_vols` for that series.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

import numpy as np
import pandas as pd

from tos_core.chains import (
    OptionChainResult,
    OptionContract,
    fetch_option_chain,
    fetch_price_history,
)


# ── Volatility metrics ────────────────────────────────────────────────────────

def _hist_vols(symbol: str, window: int = 30, lookback_days: int = 252) -> np.ndarray:
    """Rolling `window`-day annualized realized volatility over the past year."""
    df = fetch_price_history(symbol, period_type="year", period=1)
    if len(df) < window + 1:
        raise ValueError(f"Not enough price history for {symbol} (need {window + 1} bars)")
    log_returns = np.log(df["close"] / df["close"].shift(1)).dropna()
    rolling_std = log_returns.rolling(window).std().dropna()
    annualized = rolling_std * math.sqrt(252)
    return annualized.values[-lookback_days:]


def iv_rank(symbol: str) -> dict:
    """IV rank: where current ATM IV sits in the past year's vol range (0–100)."""
    chain = fetch_option_chain(symbol)
    current_iv = chain.atm_iv()
    if current_iv is None:
        raise ValueError(f"Could not determine ATM IV for {symbol}")

    hv = _hist_vols(symbol)
    hv_min, hv_max = hv.min(), hv.max()
    rank = (current_iv - hv_min) / (hv_max - hv_min) * 100 if hv_max > hv_min else 50.0

    return {
        "symbol": symbol,
        "current_iv": round(current_iv, 4),
        "iv_rank": round(rank, 1),
        "hv_min_1y": round(float(hv_min), 4),
        "hv_max_1y": round(float(hv_max), 4),
        "underlying_price": chain.underlying_price,
    }


def iv_percentile(symbol: str) -> dict:
    """IV percentile: % of past-year days where vol was lower than today's IV."""
    chain = fetch_option_chain(symbol)
    current_iv = chain.atm_iv()
    if current_iv is None:
        raise ValueError(f"Could not determine ATM IV for {symbol}")

    hv = _hist_vols(symbol)
    pct = float(np.mean(hv < current_iv) * 100)

    return {
        "symbol": symbol,
        "current_iv": round(current_iv, 4),
        "iv_percentile": round(pct, 1),
        "underlying_price": chain.underlying_price,
    }


def expected_move(symbol: str, expiration: date) -> dict:
    """±1σ expected move for a given expiration using ATM straddle IV."""
    chain = fetch_option_chain(symbol, from_date=expiration, to_date=expiration)
    exp_contracts = chain.by_expiration(expiration)
    if not exp_contracts:
        raise ValueError(f"No contracts found for {symbol} expiring {expiration}")

    calls = [c for c in exp_contracts if c.contract_type == "CALL"]
    if not calls:
        raise ValueError(f"No calls found for {symbol} expiring {expiration}")

    atm_call = min(calls, key=lambda c: abs(c.strike - chain.underlying_price))
    dte = atm_call.dte
    if dte <= 0:
        raise ValueError("Expiration is today or in the past")

    iv = atm_call.implied_volatility
    S = chain.underlying_price
    # 1σ move = S * IV * sqrt(T), where T is in years
    move = S * iv * math.sqrt(dte / 365)

    return {
        "symbol": symbol,
        "expiration": str(expiration),
        "dte": dte,
        "underlying_price": S,
        "atm_iv": round(iv, 4),
        "expected_move_1sd": round(move, 2),
        "upper_1sd": round(S + move, 2),
        "lower_1sd": round(S - move, 2),
    }


# ── Strategy builder ──────────────────────────────────────────────────────────

@dataclass
class StrategyLeg:
    contract: OptionContract
    quantity: int  # positive = long, negative = short

    @property
    def premium(self) -> float:
        # use mark for fair value; positive = cash received (short), negative = paid (long)
        return -self.quantity * self.contract.mark

    @property
    def delta(self) -> float:
        return self.quantity * self.contract.delta

    @property
    def gamma(self) -> float:
        return self.quantity * self.contract.gamma

    @property
    def theta(self) -> float:
        return self.quantity * self.contract.theta

    @property
    def vega(self) -> float:
        return self.quantity * self.contract.vega


@dataclass
class Strategy:
    name: str
    symbol: str
    underlying_price: float
    legs: list[StrategyLeg] = field(default_factory=list)

    @property
    def net_premium(self) -> float:
        return sum(leg.premium for leg in self.legs)

    @property
    def net_delta(self) -> float:
        return sum(leg.delta for leg in self.legs)

    @property
    def net_gamma(self) -> float:
        return sum(leg.gamma for leg in self.legs)

    @property
    def net_theta(self) -> float:
        return sum(leg.theta for leg in self.legs)

    @property
    def net_vega(self) -> float:
        return sum(leg.vega for leg in self.legs)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "symbol": self.symbol,
            "underlying_price": self.underlying_price,
            "net_premium": round(self.net_premium, 2),
            "net_delta": round(self.net_delta, 4),
            "net_gamma": round(self.net_gamma, 4),
            "net_theta": round(self.net_theta, 4),
            "net_vega": round(self.net_vega, 4),
            "legs": [
                {
                    "symbol": leg.contract.symbol,
                    "contract_type": leg.contract.contract_type,
                    "strike": leg.contract.strike,
                    "expiration": str(leg.contract.expiration),
                    "dte": leg.contract.dte,
                    "quantity": leg.quantity,
                    "mark": leg.contract.mark,
                    "iv": round(leg.contract.implied_volatility, 4),
                    "delta": round(leg.contract.delta, 4),
                }
                for leg in self.legs
            ],
        }


LegSpec = dict  # {"contract_type": "CALL"|"PUT", "strike": float, "expiration": date, "quantity": int}


def build_strategy(symbol: str, legs: list[LegSpec]) -> dict:
    """Build a multi-leg strategy from leg specs and return Greeks + breakevens.

    leg spec keys: contract_type, strike, expiration (date), quantity (int, +long/-short)

    Example — bull put spread:
        legs = [
            {"contract_type": "PUT", "strike": 440, "expiration": date(2025, 1, 17), "quantity": -1},
            {"contract_type": "PUT", "strike": 430, "expiration": date(2025, 1, 17), "quantity":  1},
        ]
    """
    expirations = {date.fromisoformat(str(l["expiration"])) for l in legs}
    from_date = min(expirations)
    to_date = max(expirations)
    chain = fetch_option_chain(symbol, from_date=from_date, to_date=to_date)

    contract_map = {(c.contract_type, c.strike, c.expiration): c for c in chain.contracts}

    strategy_legs: list[StrategyLeg] = []
    for spec in legs:
        exp = date.fromisoformat(str(spec["expiration"]))
        key = (spec["contract_type"].upper(), float(spec["strike"]), exp)
        contract = contract_map.get(key)
        if contract is None:
            raise ValueError(
                f"No contract found: {spec['contract_type']} strike={spec['strike']} exp={exp}"
            )
        strategy_legs.append(StrategyLeg(contract=contract, quantity=int(spec["quantity"])))

    name = _infer_strategy_name(strategy_legs)
    strategy = Strategy(
        name=name,
        symbol=symbol,
        underlying_price=chain.underlying_price,
        legs=strategy_legs,
    )

    result = strategy.to_dict()
    result["breakevens"] = _compute_breakevens(strategy)
    result["max_profit"] = _max_profit(strategy)
    result["max_loss"] = _max_loss(strategy)
    return result


def _infer_strategy_name(legs: list[StrategyLeg]) -> str:
    if len(legs) == 1:
        q = legs[0].quantity
        return f"{'Long' if q > 0 else 'Short'} {legs[0].contract.contract_type.capitalize()}"
    if len(legs) == 2:
        calls = [l for l in legs if l.contract.contract_type == "CALL"]
        puts = [l for l in legs if l.contract.contract_type == "PUT"]
        if len(puts) == 2:
            longs = [l for l in puts if l.quantity > 0]
            shorts = [l for l in puts if l.quantity < 0]
            if longs and shorts:
                return "Bull Put Spread" if longs[0].contract.strike < shorts[0].contract.strike else "Bear Put Spread"
        if len(calls) == 2:
            longs = [l for l in calls if l.quantity > 0]
            shorts = [l for l in calls if l.quantity < 0]
            if longs and shorts:
                return "Bear Call Spread" if longs[0].contract.strike > shorts[0].contract.strike else "Bull Call Spread"
    if len(legs) == 4:
        return "Iron Condor"
    return "Custom Strategy"


def _compute_breakevens(strategy: Strategy) -> list[float]:
    """Simple breakeven calculation for single-expiration strategies."""
    S = strategy.underlying_price
    credit = strategy.net_premium  # positive = credit received

    legs = strategy.legs
    if len(legs) == 1:
        leg = legs[0]
        if leg.contract.contract_type == "CALL":
            be = leg.contract.strike + abs(leg.contract.mark) * (1 if leg.quantity > 0 else -1)
        else:
            be = leg.contract.strike - abs(leg.contract.mark) * (1 if leg.quantity > 0 else -1)
        return [round(be, 2)]

    if len(legs) == 2:
        strikes = sorted([l.contract.strike for l in legs])
        ctypes = {l.contract.contract_type for l in legs}
        if ctypes == {"PUT"}:
            # vertical put spread — breakeven is short strike ± net premium
            short_leg = next(l for l in legs if l.quantity < 0)
            return [round(short_leg.contract.strike + credit, 2)]
        if ctypes == {"CALL"}:
            short_leg = next(l for l in legs if l.quantity < 0)
            return [round(short_leg.contract.strike - credit, 2)]

    return []


def _max_profit(strategy: Strategy) -> float | None:
    """Max profit for defined-risk strategies (positive = profit)."""
    legs = strategy.legs
    if len(legs) == 1:
        leg = legs[0]
        if leg.quantity < 0:
            return round(abs(leg.premium), 2)  # short option: max profit = premium
        return None  # long option: theoretically unlimited for call

    if len(legs) == 2:
        net_credit = strategy.net_premium
        if net_credit > 0:
            return round(net_credit, 2)
        # debit spread: max profit = spread width - debit paid
        strikes = sorted(l.contract.strike for l in legs)
        width = strikes[1] - strikes[0]
        return round(width + net_credit, 2)

    return None


def _max_loss(strategy: Strategy) -> float | None:
    """Max loss for defined-risk strategies (negative = loss)."""
    legs = strategy.legs
    if len(legs) == 1:
        leg = legs[0]
        if leg.quantity > 0:
            return round(-abs(leg.premium), 2)  # long option: lose what you paid
        return None  # short naked: unlimited loss

    if len(legs) == 2:
        net_credit = strategy.net_premium
        strikes = sorted(l.contract.strike for l in legs)
        width = strikes[1] - strikes[0]
        if net_credit > 0:
            return round(-(width - net_credit), 2)  # credit spread: max loss = width - credit
        return round(net_credit, 2)  # debit spread: max loss = debit paid (negative)

    return None
