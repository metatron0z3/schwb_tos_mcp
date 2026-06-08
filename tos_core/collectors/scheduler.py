"""APScheduler-based job scheduler for all data collection jobs.

Run via: uv run python -m tos_core.collectors.scheduler

Jobs:
  - Chain snapshot + unusual detection: every 5 min, 9:30–16:00 ET Mon–Fri
  - Intraday bars (1m): every 1 min, 9:30–16:10 ET Mon–Fri
  - Intraday bars (5m): every 5 min, 9:30–16:10 ET Mon–Fri
  - IV surface: every 60 min, 9:30–16:00 ET Mon–Fri
  - EOD summary + baseline refresh: 4:15 PM ET Mon–Fri
  - Follow-through fill: 4:30 PM ET Mon–Fri
  - Earnings calendar refresh: 6:00 AM ET Mon–Fri
"""
from __future__ import annotations

import logging
import signal
import sys

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from dotenv import load_dotenv

from tos_core.db.postgres import get_postgres

load_dotenv()
log = logging.getLogger(__name__)


def _get_active_symbols() -> list[str]:
    try:
        pg = get_postgres()
        rows = pg.fetchall(
            "SELECT symbol FROM watchlist WHERE active = TRUE ORDER BY priority, symbol"
        )
        return [r["symbol"] for r in rows]
    except Exception as e:
        log.error("Failed to load watchlist: %s", e)
        return ["SPY", "QQQ", "TSLA", "NVDA", "AAPL"]


def job_chain_snapshots() -> None:
    from tos_core.collectors.chain_snapshot import collect_all_snapshots
    symbols = _get_active_symbols()
    results = collect_all_snapshots(symbols)
    total_events = sum(r.get("unusual_events", 0) for r in results)
    log.info("Chain snapshot: %d symbols, %d unusual events", len(symbols), total_events)


def job_intraday_bars_1m() -> None:
    from tos_core.collectors.intraday_bars import collect_bars_for_symbols
    symbols = _get_active_symbols()
    collect_bars_for_symbols(symbols, resolution="1m")


def job_intraday_bars_5m() -> None:
    from tos_core.collectors.intraday_bars import collect_bars_for_symbols
    symbols = _get_active_symbols()
    collect_bars_for_symbols(symbols, resolution="5m")


def job_iv_surface() -> None:
    from tos_core.collectors.iv_surface import collect_iv_surface_for_symbols
    symbols = _get_active_symbols()
    collect_iv_surface_for_symbols(symbols)


def job_eod() -> None:
    from tos_core.collectors.eod_summary import run_eod_job
    symbols = _get_active_symbols()
    result = run_eod_job(symbols)
    log.info("EOD job complete: %s", result)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    tz = "America/New_York"
    scheduler = BlockingScheduler(timezone=tz)

    # Chain snapshots: every 5 min, market hours Mon–Fri
    scheduler.add_job(
        job_chain_snapshots,
        CronTrigger(day_of_week="mon-fri", hour="9-15", minute="*/5", timezone=tz),
        id="chain_snapshots",
        max_instances=1,
        misfire_grace_time=60,
    )

    # 1m bars: every 1 min, market hours
    scheduler.add_job(
        job_intraday_bars_1m,
        CronTrigger(day_of_week="mon-fri", hour="9-16", minute="*", timezone=tz),
        id="intraday_bars_1m",
        max_instances=1,
        misfire_grace_time=30,
    )

    # 5m bars: every 5 min, market hours (intraday support/resistance ML pipeline)
    scheduler.add_job(
        job_intraday_bars_5m,
        CronTrigger(day_of_week="mon-fri", hour="9-16", minute="*/5", timezone=tz),
        id="intraday_bars_5m",
        max_instances=1,
        misfire_grace_time=60,
    )

    # IV surface: hourly, market hours
    scheduler.add_job(
        job_iv_surface,
        CronTrigger(day_of_week="mon-fri", hour="9-15", minute="30", timezone=tz),
        id="iv_surface",
        max_instances=1,
        misfire_grace_time=300,
    )

    # EOD summary + baseline refresh: 4:15 PM ET
    scheduler.add_job(
        job_eod,
        CronTrigger(day_of_week="mon-fri", hour="16", minute="15", timezone=tz),
        id="eod_job",
        max_instances=1,
        misfire_grace_time=300,
    )

    def _shutdown(signum, frame):
        log.info("Shutdown signal received, stopping scheduler...")
        scheduler.shutdown(wait=False)
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    log.info("TOS data collector scheduler starting. Press Ctrl+C to stop.")
    scheduler.start()


if __name__ == "__main__":
    main()
