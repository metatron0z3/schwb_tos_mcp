"""FastAPI sidecar for marketai integration (Phase 4).

Exposes tos_core over HTTP so the NestJS backend can call it without
touching Schwab credentials directly. Mirrors the MCP tools as REST endpoints.

Run:
    make serve-api          (port 8181)

This is a stub — endpoints are wired but error handling and auth middleware
are minimal until Phase 4.
"""
from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

import tos_core

app = FastAPI(
    title="thinkorswim API sidecar",
    description="HTTP interface to tos_core for marketai/NestJS integration",
    version="0.1.0",
)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/quotes")
def quotes(symbols: Annotated[list[str], Query()]) -> dict:
    try:
        return tos_core.fetch_quotes(symbols)
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))


@app.get("/chains/{symbol}")
def option_chain(
    symbol: str,
    contract_type: Literal["CALL", "PUT", "ALL"] = "ALL",
    from_date: str | None = None,
    to_date: str | None = None,
) -> dict:
    try:
        fd = date.fromisoformat(from_date) if from_date else None
        td = date.fromisoformat(to_date) if to_date else None
        chain = tos_core.fetch_option_chain(symbol, contract_type, fd, td)
        df = chain.to_dataframe()
        df["expiration"] = df["expiration"].astype(str)
        return {
            "symbol": chain.symbol,
            "underlying_price": chain.underlying_price,
            "data": df.to_dict(orient="records"),
        }
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))


@app.get("/iv/{symbol}/rank")
def get_iv_rank(symbol: str) -> dict:
    try:
        return tos_core.iv_rank(symbol)
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))


@app.get("/iv/{symbol}/percentile")
def get_iv_percentile(symbol: str) -> dict:
    try:
        return tos_core.iv_percentile(symbol)
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))


@app.get("/expected-move/{symbol}")
def get_expected_move(symbol: str, expiration: str) -> dict:
    try:
        return tos_core.expected_move(symbol, date.fromisoformat(expiration))
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))


class StrategyRequest(BaseModel):
    symbol: str
    legs: list[dict]


@app.post("/strategy")
def build_strategy_endpoint(req: StrategyRequest) -> dict:
    try:
        return tos_core.build_strategy(req.symbol, req.legs)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


def main() -> None:
    uvicorn.run("tos_api.main:app", host="0.0.0.0", port=8181, reload=True)


if __name__ == "__main__":
    main()
