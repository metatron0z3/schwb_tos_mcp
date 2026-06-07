"""Unit tests for chains.py parsing logic — no live API calls."""
from __future__ import annotations

from datetime import date, datetime
from unittest.mock import MagicMock, patch

import pytest

from tos_core.chains import OptionChainResult, fetch_option_chain


_FAKE_CHAIN_RESPONSE = {
    "symbol": "SPY",
    "underlyingPrice": 450.0,
    "callExpDateMap": {
        "2025-03-21:14": {
            "450.0": [
                {
                    "symbol": "SPY_032125C450",
                    "putCall": "CALL",
                    "strikePrice": 450.0,
                    "expirationDate": "2025-03-21",
                    "daysToExpiration": 14,
                    "bid": 3.40,
                    "ask": 3.60,
                    "mark": 3.50,
                    "last": 3.45,
                    "totalVolume": 1234,
                    "openInterest": 5678,
                    "volatility": 20.5,
                    "delta": 0.50,
                    "gamma": 0.04,
                    "theta": -0.10,
                    "vega": 0.18,
                    "rho": 0.07,
                    "inTheMoney": False,
                    "theoreticalOptionValue": 3.48,
                }
            ]
        }
    },
    "putExpDateMap": {
        "2025-03-21:14": {
            "450.0": [
                {
                    "symbol": "SPY_032125P450",
                    "putCall": "PUT",
                    "strikePrice": 450.0,
                    "expirationDate": "2025-03-21",
                    "daysToExpiration": 14,
                    "bid": 3.30,
                    "ask": 3.50,
                    "mark": 3.40,
                    "last": 3.35,
                    "totalVolume": 900,
                    "openInterest": 4000,
                    "volatility": 21.0,
                    "delta": -0.50,
                    "gamma": 0.04,
                    "theta": -0.10,
                    "vega": 0.18,
                    "rho": -0.07,
                    "inTheMoney": False,
                    "theoreticalOptionValue": 3.38,
                }
            ]
        }
    },
}


def _mock_rl_call(response_data: dict):
    mock_resp = MagicMock()
    mock_resp.json.return_value = response_data
    mock_resp.status_code = 200

    mock_rl = MagicMock()
    mock_rl.call.return_value = mock_resp
    return mock_rl


class TestFetchOptionChain:
    def test_parses_calls_and_puts(self):
        with patch("tos_core.chains.get_rate_limited_client", return_value=_mock_rl_call(_FAKE_CHAIN_RESPONSE)):
            chain = fetch_option_chain("SPY")

        assert chain.symbol == "SPY"
        assert chain.underlying_price == 450.0
        assert len(chain.calls()) == 1
        assert len(chain.puts()) == 1

    def test_iv_converted_from_percent(self):
        with patch("tos_core.chains.get_rate_limited_client", return_value=_mock_rl_call(_FAKE_CHAIN_RESPONSE)):
            chain = fetch_option_chain("SPY")

        call = chain.calls()[0]
        # volatility: 20.5 (%) → 0.205 (decimal)
        assert abs(call.implied_volatility - 0.205) < 0.001

    def test_expiration_parsed(self):
        with patch("tos_core.chains.get_rate_limited_client", return_value=_mock_rl_call(_FAKE_CHAIN_RESPONSE)):
            chain = fetch_option_chain("SPY")

        assert chain.expirations() == [date(2025, 3, 21)]

    def test_to_dataframe_shape(self):
        with patch("tos_core.chains.get_rate_limited_client", return_value=_mock_rl_call(_FAKE_CHAIN_RESPONSE)):
            chain = fetch_option_chain("SPY")

        df = chain.to_dataframe()
        assert len(df) == 2
        assert "delta" in df.columns
        assert "iv" in df.columns
