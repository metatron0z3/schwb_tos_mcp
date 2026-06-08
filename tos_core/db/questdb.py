"""QuestDB client: ILP writes via HTTP, SQL queries via HTTP /exec endpoint.

QuestDB ILP line format:
    table,tag1=v1,tag2=v2 field1=1.0,field2=2i,field3="str" timestamp_ns

SYMBOL columns → tags (indexed, string, no quotes)
All other columns → fields
Designated TIMESTAMP column → line timestamp (nanoseconds since epoch)
"""
from __future__ import annotations

import os
import threading
import time
from datetime import UTC, datetime
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv()

_DEFAULT_HOST = os.environ.get("TOS_QUESTDB_HOST", "localhost")
_DEFAULT_HTTP_PORT = int(os.environ.get("TOS_QUESTDB_HTTP_PORT", "9100"))
_DEFAULT_ILP_PORT = int(os.environ.get("TOS_QUESTDB_ILP_PORT", "9009"))


def _ts_ns(dt: datetime) -> int:
    """Convert a datetime to nanoseconds since epoch for ILP."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp() * 1_000_000_000)


def _ilp_value(v: Any) -> str:
    """Format a field value for ILP line protocol."""
    if isinstance(v, bool):
        return "t" if v else "f"
    if isinstance(v, int):
        return f"{v}i"
    if isinstance(v, float):
        if v != v:  # NaN
            return "0.0"
        return repr(v)
    if isinstance(v, str):
        escaped = v.replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'
    return repr(v)


class QuestDBClient:
    """HTTP client for QuestDB: ILP writes + SQL queries."""

    # SYMBOL columns are tags (indexed). Everything else is a field.
    _SYMBOL_COLS: dict[str, set[str]] = {
        "options_chain_snapshots": {"underlying_symbol", "option_type"},
        "options_unusual_volume_events": {
            "underlying_symbol", "option_type", "moneyness",
            "detection_method", "session",
        },
        "options_sweep_events": {"underlying_symbol", "option_type", "side"},
        "underlying_intraday_bars": {"symbol", "resolution", "source"},
        "iv_surface_snapshots": {"symbol"},
        "ticker_daily_summary": {"symbol"},
        # UOA lifecycle tables
        "uoa_trade_validation_evidence_snapshots": {
            "trade_key", "ticker",
            "requested_option_type", "matched_option_type",
            "schwab_option_symbol", "match_status", "evidence_source",
        },
        "uoa_option_lifecycle_snapshots": {
            "trade_key", "ticker", "schwab_option_symbol",
            "option_type", "side", "data_source",
        },
        "uoa_underlying_lifecycle_bars": {
            "trade_key", "ticker", "resolution", "source",
        },
    }

    def __init__(
        self,
        host: str = _DEFAULT_HOST,
        http_port: int = _DEFAULT_HTTP_PORT,
        ilp_port: int = _DEFAULT_ILP_PORT,
    ) -> None:
        self._base_url = f"http://{host}:{http_port}"
        self._ilp_url = f"http://{host}:{ilp_port}"
        self._http = httpx.Client(timeout=30.0)

    def write_rows(self, table: str, rows: list[dict], ts_col: str = "snapshot_ts") -> None:
        """Write rows to QuestDB using ILP over HTTP."""
        if not rows:
            return
        tag_cols = self._SYMBOL_COLS.get(table, set())
        lines: list[str] = []
        for row in rows:
            ts = row.get(ts_col)
            ts_ns = _ts_ns(ts) if isinstance(ts, datetime) else int(ts or time.time_ns())

            tags: list[str] = []
            fields: list[str] = []
            for k, v in row.items():
                if k == ts_col or v is None:
                    continue
                safe_k = k.replace(" ", "\\ ").replace(",", "\\,").replace("=", "\\=")
                if k in tag_cols:
                    safe_v = str(v).replace(" ", "\\ ").replace(",", "\\,").replace("=", "\\=")
                    tags.append(f"{safe_k}={safe_v}")
                else:
                    fields.append(f"{safe_k}={_ilp_value(v)}")

            if not fields:
                continue

            tag_str = ("," + ",".join(tags)) if tags else ""
            field_str = ",".join(fields)
            lines.append(f"{table}{tag_str} {field_str} {ts_ns}")

        payload = "\n".join(lines) + "\n"
        resp = self._http.post(
            f"{self._base_url}/write",
            content=payload.encode(),
            headers={"Content-Type": "text/plain; charset=utf-8"},
        )
        if resp.status_code not in (200, 204):
            raise RuntimeError(f"QuestDB ILP write failed {resp.status_code}: {resp.text[:500]}")

    def query(self, sql: str, limit: int | None = None) -> list[dict]:
        """Execute SQL and return rows as list of dicts."""
        params: dict[str, Any] = {"query": sql, "fmt": "json"}
        if limit is not None:
            params["limit"] = limit
        resp = self._http.get(f"{self._base_url}/exec", params=params, timeout=60.0)
        resp.raise_for_status()
        data = resp.json()
        if "error" in data:
            raise RuntimeError(f"QuestDB query error: {data['error']}")
        columns = [col["name"] for col in data.get("columns", [])]
        return [dict(zip(columns, row)) for row in data.get("dataset", [])]

    def execute(self, sql: str) -> dict:
        """Execute DDL/DML statement (CREATE TABLE, etc.)."""
        resp = self._http.get(
            f"{self._base_url}/exec",
            params={"query": sql},
            timeout=60.0,
        )
        resp.raise_for_status()
        return resp.json()

    def table_exists(self, table: str) -> bool:
        try:
            self.query(f"SELECT count() FROM {table} LIMIT 1")
            return True
        except Exception:
            return False

    def close(self) -> None:
        self._http.close()


# Module-level singleton
_instance: QuestDBClient | None = None
_lock = threading.Lock()


def get_questdb() -> QuestDBClient:
    global _instance
    with _lock:
        if _instance is None:
            _instance = QuestDBClient()
    return _instance
