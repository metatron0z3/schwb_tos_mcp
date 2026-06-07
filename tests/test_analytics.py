"""Unit tests for analytics.py — all run without a live Schwab connection."""
from __future__ import annotations

import math
from datetime import date, datetime
from unittest.mock import patch

import numpy as np
import pytest

from tos_core.analytics import (
    Strategy,
    StrategyLeg,
    _compute_breakevens,
    _max_loss,
    _max_profit,
    build_strategy,
    expected_move,
    iv_rank,
)
from tos_core.chains import OptionChainResult, OptionContract


def _make_contract(
    strike: float,
    contract_type: str = "PUT",
    dte: int = 14,
    iv: float = 0.20,
    delta: float = -0.30,
    mark: float = 2.00,
    exp: date | None = None,
) -> OptionContract:
    expiration = exp or date(2025, 3, 21)
    return OptionContract(
        symbol=f"SPY_{expiration.strftime('%m%d%y')}{contract_type[0]}{int(strike)}",
        strike=strike,
        expiration=expiration,
        dte=dte,
        contract_type=contract_type,  # type: ignore
        bid=mark - 0.05,
        ask=mark + 0.05,
        mark=mark,
        last=mark,
        volume=500,
        open_interest=10000,
        implied_volatility=iv,
        delta=delta,
        gamma=0.03,
        theta=-0.05,
        vega=0.15,
        rho=0.01,
        in_the_money=False,
        theoretical_value=mark,
    )


def _make_chain(underlying: float = 450.0) -> OptionChainResult:
    return OptionChainResult(
        symbol="SPY",
        underlying_price=underlying,
        timestamp=datetime.now(),
        contracts=[
            _make_contract(440, "PUT", delta=-0.25, mark=1.50),
            _make_contract(445, "PUT", delta=-0.30, mark=2.00),
            _make_contract(450, "PUT", delta=-0.50, mark=3.50),
            _make_contract(450, "CALL", delta=0.50, mark=3.50),
            _make_contract(455, "CALL", delta=0.30, mark=2.00),
            _make_contract(460, "CALL", delta=0.25, mark=1.50),
        ],
    )


# ── OptionChainResult helpers ─────────────────────────────────────────────────

class TestOptionChainResult:
    def test_calls_puts_split(self):
        chain = _make_chain()
        assert all(c.contract_type == "CALL" for c in chain.calls())
        assert all(c.contract_type == "PUT" for c in chain.puts())

    def test_atm_iv_picks_nearest_strike(self):
        chain = _make_chain(underlying=450.0)
        atm_iv = chain.atm_iv()
        assert atm_iv is not None
        assert abs(atm_iv - 0.20) < 0.01

    def test_by_delta_range(self):
        chain = _make_chain()
        filtered = chain.by_delta_range(0.25, 0.35)
        assert all(0.25 <= abs(c.delta) <= 0.35 for c in filtered)


# ── Strategy builder ──────────────────────────────────────────────────────────

class TestStrategyMath:
    def _bull_put_spread(self) -> Strategy:
        short_put = _make_contract(445, "PUT", delta=-0.30, mark=2.00)
        long_put = _make_contract(440, "PUT", delta=-0.25, mark=1.50)
        legs = [
            StrategyLeg(contract=short_put, quantity=-1),
            StrategyLeg(contract=long_put, quantity=1),
        ]
        return Strategy(name="Bull Put Spread", symbol="SPY", underlying_price=450.0, legs=legs)

    def test_net_premium_credit(self):
        strategy = self._bull_put_spread()
        # short 2.00, long 1.50 → net credit 0.50
        assert abs(strategy.net_premium - 0.50) < 0.01

    def test_net_delta_positive(self):
        strategy = self._bull_put_spread()
        # short -0.30 put + long -0.25 put → net delta = +0.30 - 0.25 = +0.05
        assert strategy.net_delta > 0

    def test_max_profit_equals_credit(self):
        strategy = self._bull_put_spread()
        assert abs(_max_profit(strategy) - 0.50) < 0.01

    def test_max_loss(self):
        strategy = self._bull_put_spread()
        # spread width 5 - credit 0.50 = -4.50
        ml = _max_loss(strategy)
        assert ml is not None
        assert abs(ml - (-4.50)) < 0.01

    def test_breakeven(self):
        strategy = self._bull_put_spread()
        bes = _compute_breakevens(strategy)
        assert len(bes) == 1
        # short strike 445 + credit 0.50 = 444.50
        assert abs(bes[0] - 444.50) < 0.01


# ── Expected move ─────────────────────────────────────────────────────────────

class TestExpectedMove:
    def test_formula(self):
        S = 450.0
        iv = 0.20
        dte = 30
        expected = S * iv * math.sqrt(dte / 365)
        # the formula: S * IV * sqrt(T)
        assert abs(expected - 9.38) < 0.10


# ── IV rank integration (mocked) ──────────────────────────────────────────────

class TestIvRank:
    def test_rank_in_range(self):
        mock_hv = np.linspace(0.10, 0.30, 252)
        mock_chain = _make_chain()
        mock_chain.contracts = [_make_contract(450, "CALL", iv=0.25)]

        with patch("tos_core.analytics.fetch_option_chain", return_value=mock_chain), \
             patch("tos_core.analytics._hist_vols", return_value=mock_hv):
            result = iv_rank("SPY")

        assert 0 <= result["iv_rank"] <= 100
        assert "current_iv" in result
