"""Schema creation — run via `make db-init` or called programmatically on startup."""
from __future__ import annotations

import logging

from tos_core.db.postgres import get_postgres
from tos_core.db.questdb import get_questdb
from tos_core.db.schema import POSTGRES_TABLES, QUESTDB_TABLES, WATCHLIST_SEED

log = logging.getLogger(__name__)


def init_questdb() -> None:
    qdb = get_questdb()
    for ddl in QUESTDB_TABLES:
        try:
            result = qdb.execute(ddl.strip())
            if "error" in result:
                log.error("QuestDB DDL error: %s | SQL: %s", result["error"], ddl[:80])
            else:
                log.info("QuestDB table OK")
        except Exception as e:
            log.error("QuestDB DDL failed: %s", e)


def init_postgres() -> None:
    pg = get_postgres()
    for ddl in POSTGRES_TABLES:
        try:
            pg.execute(ddl.strip())
            log.info("Postgres table OK")
        except Exception as e:
            log.error("Postgres DDL failed: %s", e)

    # Seed watchlist if empty
    existing = pg.fetchall("SELECT symbol FROM watchlist")
    existing_symbols = {r["symbol"] for r in existing}
    for row in WATCHLIST_SEED:
        if row["symbol"] not in existing_symbols:
            pg.execute(
                "INSERT INTO watchlist (symbol, priority, sector, market_cap_tier) "
                "VALUES (%(symbol)s, %(priority)s, %(sector)s, %(market_cap_tier)s) "
                "ON CONFLICT (symbol) DO NOTHING",
                row,
            )
    log.info("Watchlist seeded (%d symbols)", len(WATCHLIST_SEED))


def init_all() -> None:
    log.info("Initializing QuestDB schema...")
    init_questdb()
    log.info("Initializing PostgreSQL schema...")
    init_postgres()
    log.info("Schema init complete.")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    init_all()
