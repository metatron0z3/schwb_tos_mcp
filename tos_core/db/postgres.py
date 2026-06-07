"""PostgreSQL client for reference tables (watchlist, signal_catalog, etc.).

Uses psycopg2 with a thread-safe connection pool.
"""
from __future__ import annotations

import os
import threading
from collections.abc import Generator
from contextlib import contextmanager

import psycopg2
import psycopg2.extras
import psycopg2.pool
from dotenv import load_dotenv

load_dotenv()

_DEFAULT_DSN = os.environ.get(
    "TOS_POSTGRES_DSN",
    "postgresql://tos:tos@localhost:5433/tos",
)


class PostgresClient:
    def __init__(self, dsn: str = _DEFAULT_DSN, min_conn: int = 1, max_conn: int = 5) -> None:
        self._pool = psycopg2.pool.ThreadedConnectionPool(
            min_conn, max_conn, dsn,
            cursor_factory=psycopg2.extras.RealDictCursor,
        )

    @contextmanager
    def cursor(self, autocommit: bool = False) -> Generator[psycopg2.extensions.cursor, None, None]:
        conn = self._pool.getconn()
        try:
            conn.autocommit = autocommit
            with conn.cursor() as cur:
                yield cur
            if not autocommit:
                conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            self._pool.putconn(conn)

    def execute(self, sql: str, params: tuple | dict | None = None) -> None:
        with self.cursor() as cur:
            cur.execute(sql, params)

    def fetchall(self, sql: str, params: tuple | dict | None = None) -> list[dict]:
        with self.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
            return [dict(r) for r in rows]

    def fetchone(self, sql: str, params: tuple | dict | None = None) -> dict | None:
        with self.cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return dict(row) if row else None

    def upsert_many(self, table: str, rows: list[dict], conflict_cols: list[str]) -> None:
        """Upsert rows using INSERT ... ON CONFLICT DO UPDATE."""
        if not rows:
            return
        cols = list(rows[0].keys())
        col_str = ", ".join(cols)
        placeholder = ", ".join(f"%({c})s" for c in cols)
        conflict = ", ".join(conflict_cols)
        updates = ", ".join(
            f"{c} = EXCLUDED.{c}"
            for c in cols
            if c not in conflict_cols
        )
        sql = (
            f"INSERT INTO {table} ({col_str}) VALUES ({placeholder}) "
            f"ON CONFLICT ({conflict}) DO UPDATE SET {updates}"
        )
        with self.cursor() as cur:
            psycopg2.extras.execute_batch(cur, sql, rows)

    def close(self) -> None:
        self._pool.closeall()


_instance: PostgresClient | None = None
_lock = threading.Lock()


def get_postgres() -> PostgresClient:
    global _instance
    with _lock:
        if _instance is None:
            _instance = PostgresClient()
    return _instance
