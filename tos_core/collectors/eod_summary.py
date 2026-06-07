"""End-of-day summary job: aggregates daily chain data, refreshes baseline, fills follow-through.

Run at 4:15 PM ET daily.
"""
from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta

import numpy as np

from tos_core.db.postgres import get_postgres
from tos_core.db.questdb import get_questdb

log = logging.getLogger(__name__)


def aggregate_daily_summary(symbol: str, trade_date: date) -> dict | None:
    """Aggregate today's chain snapshots into a ticker_daily_summary row."""
    qdb = get_questdb()
    date_str = trade_date.isoformat()

    rows = qdb.query(
        f"SELECT option_type, volume, open_interest, mark, implied_vol, underlying_price, "
        f"underlying_price, strike, expiry "
        f"FROM options_chain_snapshots "
        f"WHERE underlying_symbol = '{symbol}' "
        f"AND snapshot_ts >= '{date_str}T20:00:00.000000Z' "
        f"AND snapshot_ts < '{date_str}T21:00:00.000000Z' "  # ~4pm ET
        f"LATEST ON snapshot_ts PARTITION BY option_type, expiry, strike"
    )

    if not rows:
        return None

    calls = [r for r in rows if r.get("option_type") == "C"]
    puts = [r for r in rows if r.get("option_type") == "P"]

    call_vol = sum(r.get("volume", 0) for r in calls)
    put_vol = sum(r.get("volume", 0) for r in puts)
    call_oi = sum(r.get("open_interest", 0) for r in calls)
    put_oi = sum(r.get("open_interest", 0) for r in puts)
    pc_vol_ratio = put_vol / call_vol if call_vol > 0 else 0.0
    pc_oi_ratio = put_oi / call_oi if call_oi > 0 else 0.0

    # Unusual events today
    ue_rows = qdb.query(
        f"SELECT option_type, premium_total FROM options_unusual_volume_events "
        f"WHERE underlying_symbol = '{symbol}' "
        f"AND detected_ts >= '{date_str}T13:30:00.000000Z' "
        f"AND detected_ts < '{date_str}T21:00:00.000000Z'"
    )
    call_events = [r for r in ue_rows if r.get("option_type") == "C"]
    put_events = [r for r in ue_rows if r.get("option_type") == "P"]
    call_premium = sum(r.get("premium_total", 0) for r in call_events)
    put_premium = sum(r.get("premium_total", 0) for r in put_events)
    max_premium = max((r.get("premium_total", 0) for r in ue_rows), default=0.0)

    # Dominant expiry/strike by unusual event count
    from collections import Counter
    expiry_counter = Counter(r.get("expiry") for r in ue_rows if r.get("expiry"))
    dominant_expiry = expiry_counter.most_common(1)[0][0] if expiry_counter else None
    dominant_exp_events = [r for r in ue_rows if r.get("expiry") == dominant_expiry]
    strike_counter = Counter(r.get("strike") for r in dominant_exp_events)
    dominant_strike = strike_counter.most_common(1)[0][0] if strike_counter else None

    # ATM IV from near-term chain
    underlying_price = rows[0].get("underlying_price", 0.0) if rows else 0.0
    near_calls = sorted(calls, key=lambda r: abs(r.get("strike", 0) - underlying_price))
    atm_iv = near_calls[0].get("implied_vol", 0.0) if near_calls else 0.0

    # Daily price bar
    bar_rows = qdb.query(
        f"SELECT open, close, volume FROM underlying_intraday_bars "
        f"WHERE symbol = '{symbol}' AND resolution = '1d' "
        f"AND bar_ts >= '{date_str}T00:00:00.000000Z' "
        f"AND bar_ts < '{(trade_date + timedelta(days=1)).isoformat()}T00:00:00.000000Z' "
        f"LIMIT 1"
    )
    bar = bar_rows[0] if bar_rows else {}
    underlying_open = bar.get("open", 0.0)
    underlying_close = bar.get("close", 0.0)
    underlying_vol = bar.get("volume", 0)
    ret_1d = (underlying_close / underlying_open - 1) if underlying_open > 0 else 0.0

    ts = datetime.combine(trade_date, datetime.min.time()).replace(tzinfo=UTC)

    return {
        "trade_date": ts,
        "symbol": symbol,
        "total_call_volume": call_vol,
        "total_put_volume": put_vol,
        "put_call_volume_ratio": round(pc_vol_ratio, 4),
        "total_call_oi": call_oi,
        "total_put_oi": put_oi,
        "put_call_oi_ratio": round(pc_oi_ratio, 4),
        "unusual_call_events": len(call_events),
        "unusual_put_events": len(put_events),
        "total_call_premium": round(call_premium, 2),
        "total_put_premium": round(put_premium, 2),
        "max_single_premium": round(max_premium, 2),
        "dominant_expiry": dominant_expiry,
        "dominant_strike": dominant_strike,
        "atm_iv": round(atm_iv, 6),
        "iv_rank": 0.0,
        "iv_change_1d": 0.0,
        "underlying_open": underlying_open,
        "underlying_close": underlying_close,
        "underlying_return_1d": round(ret_1d, 6),
        "underlying_volume": underlying_vol,
        "underlying_vol_ratio": 0.0,
    }


def refresh_volume_baseline(symbol: str, days: int = 30) -> dict:
    """Recompute rolling average volume per contract from the last `days` of snapshots."""
    qdb = get_questdb()
    pg = get_postgres()

    cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat()

    # Get EOD volumes for each contract over the window
    rows = qdb.query(
        f"SELECT expiry, strike, option_type, volume "
        f"FROM options_chain_snapshots "
        f"WHERE underlying_symbol = '{symbol}' "
        f"AND snapshot_ts >= '{cutoff}' "
        f"LATEST ON snapshot_ts PARTITION BY expiry, strike, option_type"
    )

    if not rows:
        return {"symbol": symbol, "baseline_rows": 0}

    # Group by (expiry, strike, type)
    from collections import defaultdict
    groups: dict[tuple, list[int]] = defaultdict(list)
    for r in rows:
        key = (str(r.get("expiry", "")), float(r.get("strike", 0)), str(r.get("option_type", "")))
        groups[key].append(int(r.get("volume", 0)))

    baseline_rows = []
    for (expiry, strike, opt_type), volumes in groups.items():
        arr = np.array(volumes, dtype=float)
        baseline_rows.append({
            "symbol": symbol,
            "expiry": expiry,
            "strike": strike,
            "option_type": opt_type,
            "avg_volume_5d": float(np.mean(arr[-5:])) if len(arr) >= 5 else float(np.mean(arr)),
            "avg_volume_10d": float(np.mean(arr[-10:])) if len(arr) >= 10 else float(np.mean(arr)),
            "avg_volume_20d": float(np.mean(arr[-20:])) if len(arr) >= 20 else float(np.mean(arr)),
            "avg_volume_30d": float(np.mean(arr)),
            "avg_oi_20d": 0.0,
            "pct_75_volume": float(np.percentile(arr, 75)),
            "pct_90_volume": float(np.percentile(arr, 90)),
            "pct_95_volume": float(np.percentile(arr, 95)),
            "trading_days_count": len(arr),
        })

    pg.upsert_many(
        "options_volume_baseline",
        baseline_rows,
        conflict_cols=["symbol", "expiry", "strike", "option_type"],
    )
    log.info("%s: refreshed baseline for %d contracts", symbol, len(baseline_rows))
    return {"symbol": symbol, "baseline_rows": len(baseline_rows)}


def fill_followthrough(lag_days: int) -> int:
    """Fill forward returns in signal_catalog for signals that are now `lag_days` old."""
    pg = get_postgres()
    cutoff = (datetime.now(UTC) - timedelta(days=lag_days)).date()

    signals = pg.fetchall(
        f"SELECT id, symbol, detected_at FROM signal_catalog "
        f"WHERE detected_at::date = %s "
        f"AND underlying_return_{lag_days}d_fwd IS NULL",
        (cutoff,),
    )

    if not signals:
        return 0

    qdb = get_questdb()
    updated = 0

    for sig in signals:
        symbol = sig["symbol"]
        det_date = sig["detected_at"].date() if hasattr(sig["detected_at"], "date") else cutoff

        start = det_date.isoformat()
        end_date = (det_date + timedelta(days=lag_days + 2)).isoformat()

        bars = qdb.query(
            f"SELECT bar_ts, close FROM underlying_intraday_bars "
            f"WHERE symbol = '{symbol}' AND resolution = '1d' "
            f"AND bar_ts >= '{start}T00:00:00.000000Z' "
            f"AND bar_ts < '{end_date}T00:00:00.000000Z' "
            f"ORDER BY bar_ts ASC LIMIT {lag_days + 3}"
        )

        if len(bars) < 2:
            continue

        entry_close = bars[0].get("close", 0)
        fwd_close = bars[min(lag_days, len(bars) - 1)].get("close", 0)
        if entry_close <= 0:
            continue

        fwd_return = (fwd_close / entry_close) - 1
        col = f"underlying_return_{lag_days}d_fwd"

        pg.execute(
            f"UPDATE signal_catalog SET {col} = %s WHERE id = %s",
            (round(fwd_return, 6), sig["id"]),
        )
        updated += 1

    log.info("fill_followthrough(%dd): updated %d signals", lag_days, updated)
    return updated


def run_eod_job(symbols: list[str]) -> dict:
    """Full EOD job: summary + baseline refresh + follow-through fill."""
    today = date.today()
    qdb = get_questdb()
    results = {"date": str(today), "symbols": {}}

    for sym in symbols:
        try:
            summary = aggregate_daily_summary(sym, today)
            if summary:
                qdb.write_rows("ticker_daily_summary", [summary], ts_col="trade_date")
            baseline = refresh_volume_baseline(sym)
            results["symbols"][sym] = {
                "summary_written": summary is not None,
                "baseline_rows": baseline.get("baseline_rows", 0),
            }
        except Exception as e:
            log.error("EOD job failed for %s: %s", sym, e)
            results["symbols"][sym] = {"error": str(e)}

    for lag in [1, 5, 10]:
        n = fill_followthrough(lag)
        results[f"followthrough_{lag}d"] = n

    return results
