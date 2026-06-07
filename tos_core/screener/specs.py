"""Scan spec schema.

A ScanSpec is a declarative description of a screen:
  - universe: list of tickers to evaluate
  - filters: conditions that must ALL be true (AND semantics)
  - sort_by / sort_dir / limit: ranking and truncation

Supported filter fields (computed per ticker):
  iv_rank, iv_percentile, atm_iv, underlying_price,
  avg_volume_30d (from price history), dte (nearest expiration)

Example YAML equivalent:
    name: high_iv_rank_premium_sellers
    universe: [SPY, QQQ, AAPL, TSLA, NVDA, AMZN, META, GOOGL]
    filters:
      - {field: iv_rank, op: gte, value: 50}
      - {field: underlying_price, op: gte, value: 10}
    sort_by: iv_rank
    sort_dir: desc
    limit: 10
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, model_validator


Op = Literal["gt", "lt", "gte", "lte", "eq", "between"]


class Filter(BaseModel):
    field: str
    op: Op
    value: float | list[float]

    @model_validator(mode="after")
    def _check_between(self) -> "Filter":
        if self.op == "between":
            if not isinstance(self.value, list) or len(self.value) != 2:
                raise ValueError("'between' requires value=[low, high]")
        return self

    def matches(self, actual: float) -> bool:
        v = self.value
        match self.op:
            case "gt":
                return actual > float(v)  # type: ignore[arg-type]
            case "lt":
                return actual < float(v)  # type: ignore[arg-type]
            case "gte":
                return actual >= float(v)  # type: ignore[arg-type]
            case "lte":
                return actual <= float(v)  # type: ignore[arg-type]
            case "eq":
                return actual == float(v)  # type: ignore[arg-type]
            case "between":
                lo, hi = v  # type: ignore[misc]
                return lo <= actual <= hi
        return False


class ScanSpec(BaseModel):
    name: str
    universe: list[str]
    filters: list[Filter]
    sort_by: str | None = None
    sort_dir: Literal["asc", "desc"] = "desc"
    limit: int = 20

    def to_json(self) -> str:
        return self.model_dump_json(indent=2)

    @classmethod
    def from_json(cls, s: str) -> "ScanSpec":
        return cls.model_validate_json(s)

    @classmethod
    def from_file(cls, path: Path) -> "ScanSpec":
        return cls.model_validate_json(path.read_text())


# ── Built-in scan templates ───────────────────────────────────────────────────

BUILTIN_SCANS: dict[str, ScanSpec] = {
    "high_iv_rank_premium_sellers": ScanSpec(
        name="high_iv_rank_premium_sellers",
        universe=["SPY", "QQQ", "AAPL", "TSLA", "NVDA", "AMZN", "META", "GOOGL", "MSFT", "GLD"],
        filters=[
            Filter(field="iv_rank", op="gte", value=50),
            Filter(field="underlying_price", op="gte", value=10),
        ],
        sort_by="iv_rank",
        sort_dir="desc",
        limit=10,
    ),
    "low_iv_rank_debit_buyers": ScanSpec(
        name="low_iv_rank_debit_buyers",
        universe=["SPY", "QQQ", "AAPL", "TSLA", "NVDA", "AMZN", "META", "GOOGL"],
        filters=[
            Filter(field="iv_rank", op="lte", value=30),
        ],
        sort_by="iv_rank",
        sort_dir="asc",
        limit=10,
    ),
}
