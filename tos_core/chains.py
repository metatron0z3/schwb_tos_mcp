"""Option chain fetch + normalization.

Fetches from Schwab /marketdata/v1/chains, parses the nested
callExpDateMap / putExpDateMap structure into flat OptionContract objects,
and wraps them in OptionChainResult for easy slicing.

Schwab chain response shape (relevant fields per contract):
    {
      "symbol": "SPY_011925C450",
      "putCall": "CALL",
      "strikePrice": 450.0,
      "expirationDate": "2025-01-19",
      "daysToExpiration": 14,
      "bid": 2.50, "ask": 2.55, "mark": 2.525, "last": 2.52,
      "totalVolume": 1234, "openInterest": 5678,
      "volatility": 18.5,          # annualized IV as a percentage
      "delta": 0.45, "gamma": 0.05, "theta": -0.12, "vega": 0.20, "rho": 0.08,
      "inTheMoney": false,
      "theoreticalOptionValue": 2.515
    }
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal

import pandas as pd
import schwab

from tos_core.client import get_rate_limited_client


@dataclass
class OptionContract:
    symbol: str
    strike: float
    expiration: date
    dte: int
    contract_type: Literal["CALL", "PUT"]
    bid: float
    ask: float
    mark: float
    last: float
    volume: int
    open_interest: int
    implied_volatility: float  # as a decimal, e.g. 0.185 for 18.5%
    delta: float
    gamma: float
    theta: float
    vega: float
    rho: float
    in_the_money: bool
    theoretical_value: float

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2


@dataclass
class OptionChainResult:
    symbol: str
    underlying_price: float
    timestamp: datetime
    contracts: list[OptionContract] = field(default_factory=list)

    def calls(self) -> list[OptionContract]:
        return [c for c in self.contracts if c.contract_type == "CALL"]

    def puts(self) -> list[OptionContract]:
        return [c for c in self.contracts if c.contract_type == "PUT"]

    def by_expiration(self, exp: date) -> list[OptionContract]:
        return [c for c in self.contracts if c.expiration == exp]

    def expirations(self) -> list[date]:
        return sorted({c.expiration for c in self.contracts})

    def by_delta_range(self, min_delta: float, max_delta: float) -> list[OptionContract]:
        """Filter by absolute delta value (puts have negative delta; this compares abs)."""
        return [c for c in self.contracts if min_delta <= abs(c.delta) <= max_delta]

    def atm_iv(self) -> float | None:
        """IV of the nearest-to-ATM call for the nearest expiration."""
        if not self.contracts:
            return None
        nearest_exp = self.expirations()[0]
        exp_calls = [c for c in self.calls() if c.expiration == nearest_exp]
        if not exp_calls:
            return None
        atm = min(exp_calls, key=lambda c: abs(c.strike - self.underlying_price))
        return atm.implied_volatility

    def to_dataframe(self) -> pd.DataFrame:
        rows = [
            {
                "symbol": c.symbol,
                "contract_type": c.contract_type,
                "strike": c.strike,
                "expiration": c.expiration,
                "dte": c.dte,
                "bid": c.bid,
                "ask": c.ask,
                "mark": c.mark,
                "iv": c.implied_volatility,
                "delta": c.delta,
                "gamma": c.gamma,
                "theta": c.theta,
                "vega": c.vega,
                "volume": c.volume,
                "open_interest": c.open_interest,
                "in_the_money": c.in_the_money,
            }
            for c in self.contracts
        ]
        return pd.DataFrame(rows)


def fetch_option_chain(
    symbol: str,
    contract_type: Literal["CALL", "PUT", "ALL"] = "ALL",
    from_date: date | None = None,
    to_date: date | None = None,
    strike_count: int | None = None,
) -> OptionChainResult:
    """Fetch and normalize an option chain from the Schwab API."""
    rl = get_rate_limited_client()

    ct_map = {
        "CALL": schwab.client.Client.Options.ContractType.CALL,
        "PUT": schwab.client.Client.Options.ContractType.PUT,
        "ALL": schwab.client.Client.Options.ContractType.ALL,
    }

    kwargs: dict = {
        "symbol": symbol,
        "contract_type": ct_map[contract_type],
        "include_underlying_quote": True,
    }
    if from_date:
        kwargs["from_date"] = from_date
    if to_date:
        kwargs["to_date"] = to_date
    if strike_count:
        kwargs["strike_count"] = strike_count

    resp = rl.call(lambda c: c.get_option_chain(**kwargs))
    data = resp.json()

    underlying_price = float(
        data.get("underlyingPrice")
        or data.get("underlying", {}).get("last", 0.0)
    )
    timestamp = datetime.now()
    contracts: list[OptionContract] = []

    for side_key, ctype in [("callExpDateMap", "CALL"), ("putExpDateMap", "PUT")]:
        exp_map = data.get(side_key, {})
        for exp_str, strike_map in exp_map.items():
            # exp_str looks like "2025-01-19:14" (date:dte)
            exp_date_str, dte_str = exp_str.split(":")
            exp_date = date.fromisoformat(exp_date_str)
            dte = int(dte_str)

            for _strike_str, option_list in strike_map.items():
                for opt in option_list:
                    contracts.append(
                        OptionContract(
                            symbol=opt.get("symbol", ""),
                            strike=float(opt.get("strikePrice", 0)),
                            expiration=exp_date,
                            dte=dte,
                            contract_type=ctype,  # type: ignore[arg-type]
                            bid=float(opt.get("bid", 0)),
                            ask=float(opt.get("ask", 0)),
                            mark=float(opt.get("mark", 0)),
                            last=float(opt.get("last", 0)),
                            volume=int(opt.get("totalVolume", 0)),
                            open_interest=int(opt.get("openInterest", 0)),
                            implied_volatility=float(opt.get("volatility", 0)) / 100.0,
                            delta=float(opt.get("delta", 0)),
                            gamma=float(opt.get("gamma", 0)),
                            theta=float(opt.get("theta", 0)),
                            vega=float(opt.get("vega", 0)),
                            rho=float(opt.get("rho", 0)),
                            in_the_money=bool(opt.get("inTheMoney", False)),
                            theoretical_value=float(opt.get("theoreticalOptionValue", 0)),
                        )
                    )

    return OptionChainResult(
        symbol=symbol,
        underlying_price=underlying_price,
        timestamp=timestamp,
        contracts=contracts,
    )


def fetch_quotes(symbols: list[str]) -> dict[str, dict]:
    """Fetch real-time quotes for a list of symbols. Returns raw Schwab quote dicts."""
    rl = get_rate_limited_client()
    resp = rl.call(lambda c: c.get_quotes(symbols))
    return resp.json()


def fetch_price_history(
    symbol: str,
    period_type: str = "year",
    period: int = 1,
    frequency_type: str = "daily",
    frequency: int = 1,
) -> pd.DataFrame:
    """Fetch OHLCV price history and return as a DataFrame with a DatetimeIndex."""
    rl = get_rate_limited_client()

    pt_map = {
        "day": schwab.client.Client.PriceHistory.PeriodType.DAY,
        "month": schwab.client.Client.PriceHistory.PeriodType.MONTH,
        "year": schwab.client.Client.PriceHistory.PeriodType.YEAR,
        "ytd": schwab.client.Client.PriceHistory.PeriodType.YEAR_TO_DATE,
    }
    ft_map = {
        "minute": schwab.client.Client.PriceHistory.FrequencyType.MINUTE,
        "daily": schwab.client.Client.PriceHistory.FrequencyType.DAILY,
        "weekly": schwab.client.Client.PriceHistory.FrequencyType.WEEKLY,
        "monthly": schwab.client.Client.PriceHistory.FrequencyType.MONTHLY,
    }

    resp = rl.call(
        lambda c: c.get_price_history(
            symbol=symbol,
            period_type=pt_map[period_type],
            period=period,
            frequency_type=ft_map[frequency_type],
            frequency=frequency,
        )
    )
    data = resp.json()
    candles = data.get("candles", [])
    if not candles:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    df = pd.DataFrame(candles)
    df["datetime"] = pd.to_datetime(df["datetime"], unit="ms", utc=True)
    df = df.set_index("datetime").sort_index()
    return df[["open", "high", "low", "close", "volume"]]
