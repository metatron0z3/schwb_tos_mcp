"""DDL for QuestDB time-series tables and PostgreSQL reference tables.

Run `make db-init` to create all tables.
"""
from __future__ import annotations

# ── QuestDB DDL ───────────────────────────────────────────────────────────────

QUESTDB_TABLES: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS options_chain_snapshots (
        snapshot_ts         TIMESTAMP,
        underlying_symbol   SYMBOL,
        expiry              DATE,
        days_to_expiry      INT,
        strike              DOUBLE,
        option_type         SYMBOL,
        bid                 DOUBLE,
        ask                 DOUBLE,
        last                DOUBLE,
        mark                DOUBLE,
        volume              LONG,
        open_interest       LONG,
        delta               DOUBLE,
        gamma               DOUBLE,
        theta               DOUBLE,
        vega                DOUBLE,
        rho                 DOUBLE,
        implied_vol         DOUBLE,
        iv_rank             DOUBLE,
        iv_percentile       DOUBLE,
        underlying_price    DOUBLE,
        in_the_money        BOOLEAN,
        theo_price          DOUBLE,
        intrinsic_value     DOUBLE,
        extrinsic_value     DOUBLE,
        bid_size            LONG,
        ask_size            LONG,
        last_trade_size     LONG,
        open_price          DOUBLE,
        high_price          DOUBLE,
        low_price           DOUBLE,
        net_change          DOUBLE,
        volatility_change   DOUBLE,
        multiplier          INT
    ) TIMESTAMP(snapshot_ts) PARTITION BY DAY WAL;
    """,

    """
    CREATE TABLE IF NOT EXISTS options_unusual_volume_events (
        detected_ts             TIMESTAMP,
        underlying_symbol       SYMBOL,
        expiry                  DATE,
        days_to_expiry          INT,
        strike                  DOUBLE,
        option_type             SYMBOL,
        moneyness               SYMBOL,
        otm_pct                 DOUBLE,
        volume                  LONG,
        prior_snapshot_volume   LONG,
        volume_delta            LONG,
        avg_volume_10d          DOUBLE,
        avg_volume_20d          DOUBLE,
        volume_ratio_10d        DOUBLE,
        volume_ratio_20d        DOUBLE,
        open_interest           LONG,
        vol_oi_ratio            DOUBLE,
        bid                     DOUBLE,
        ask                     DOUBLE,
        mark                    DOUBLE,
        ba_spread_pct           DOUBLE,
        implied_vol             DOUBLE,
        iv_rank                 DOUBLE,
        iv_percentile           DOUBLE,
        delta                   DOUBLE,
        gamma                   DOUBLE,
        theta                   DOUBLE,
        vega                    DOUBLE,
        underlying_price        DOUBLE,
        underlying_return_1d    DOUBLE,
        premium_total           DOUBLE,
        notional_value          DOUBLE,
        detection_method        SYMBOL,
        scanner_rank            INT,
        session                 SYMBOL
    ) TIMESTAMP(detected_ts) PARTITION BY DAY WAL;
    """,

    """
    CREATE TABLE IF NOT EXISTS options_sweep_events (
        event_ts            TIMESTAMP,
        underlying_symbol   SYMBOL,
        expiry              DATE,
        days_to_expiry      INT,
        strike              DOUBLE,
        option_type         SYMBOL,
        total_size          LONG,
        avg_fill_price      DOUBLE,
        premium             DOUBLE,
        exchange_count      INT,
        exchanges           STRING,
        time_window_ms      INT,
        side                SYMBOL,
        implied_vol         DOUBLE,
        delta               DOUBLE,
        underlying_price    DOUBLE,
        above_ask           BOOLEAN,
        below_bid           BOOLEAN
    ) TIMESTAMP(event_ts) PARTITION BY DAY WAL;
    """,

    """
    CREATE TABLE IF NOT EXISTS underlying_intraday_bars (
        bar_ts      TIMESTAMP,
        symbol      SYMBOL,
        resolution  SYMBOL,
        open        DOUBLE,
        high        DOUBLE,
        low         DOUBLE,
        close       DOUBLE,
        volume      LONG,
        vwap        DOUBLE,
        source      SYMBOL
    ) TIMESTAMP(bar_ts) PARTITION BY DAY WAL;
    """,

    """
    CREATE TABLE IF NOT EXISTS iv_surface_snapshots (
        snapshot_ts     TIMESTAMP,
        symbol          SYMBOL,
        expiry          DATE,
        days_to_expiry  INT,
        atm_iv          DOUBLE,
        call_25d_iv     DOUBLE,
        put_25d_iv      DOUBLE,
        skew_25d        DOUBLE,
        call_10d_iv     DOUBLE,
        put_10d_iv      DOUBLE,
        iv_rank         DOUBLE,
        iv_percentile   DOUBLE,
        hv_10d          DOUBLE,
        hv_20d          DOUBLE,
        hv_30d          DOUBLE,
        iv_hv_ratio     DOUBLE,
        term_slope      DOUBLE
    ) TIMESTAMP(snapshot_ts) PARTITION BY DAY WAL;
    """,

    """
    CREATE TABLE IF NOT EXISTS ticker_daily_summary (
        trade_date              TIMESTAMP,
        symbol                  SYMBOL,
        total_call_volume       LONG,
        total_put_volume        LONG,
        put_call_volume_ratio   DOUBLE,
        total_call_oi           LONG,
        total_put_oi            LONG,
        put_call_oi_ratio       DOUBLE,
        unusual_call_events     INT,
        unusual_put_events      INT,
        total_call_premium      DOUBLE,
        total_put_premium       DOUBLE,
        max_single_premium      DOUBLE,
        dominant_expiry         DATE,
        dominant_strike         DOUBLE,
        atm_iv                  DOUBLE,
        iv_rank                 DOUBLE,
        iv_change_1d            DOUBLE,
        underlying_open         DOUBLE,
        underlying_close        DOUBLE,
        underlying_return_1d    DOUBLE,
        underlying_volume       LONG,
        underlying_vol_ratio    DOUBLE
    ) TIMESTAMP(trade_date) PARTITION BY MONTH WAL;
    """,

    # ── UOA lifecycle tables ──────────────────────────────────────────────────

    """
    CREATE TABLE IF NOT EXISTS uoa_trade_validation_evidence_snapshots (
        snapshot_ts             TIMESTAMP,
        trade_key               SYMBOL,
        ticker                  SYMBOL,
        leg_index               INT,
        requested_expiry        DATE,
        requested_strike        DOUBLE,
        requested_option_type   SYMBOL,
        matched_expiry          DATE,
        matched_strike          DOUBLE,
        matched_option_type     SYMBOL,
        schwab_option_symbol    SYMBOL,
        match_status            SYMBOL,
        bid                     DOUBLE,
        ask                     DOUBLE,
        last                    DOUBLE,
        mark                    DOUBLE,
        mid                     DOUBLE,
        implied_vol             DOUBLE,
        delta                   DOUBLE,
        gamma                   DOUBLE,
        theta                   DOUBLE,
        vega                    DOUBLE,
        rho                     DOUBLE,
        volume                  LONG,
        open_interest           LONG,
        underlying_price        DOUBLE,
        evidence_source         SYMBOL,
        quality_flags           STRING
    ) TIMESTAMP(snapshot_ts) PARTITION BY DAY WAL;
    """,

    """
    CREATE TABLE IF NOT EXISTS uoa_option_lifecycle_snapshots (
        snapshot_ts             TIMESTAMP,
        trade_key               SYMBOL,
        ticker                  SYMBOL,
        leg_index               INT,
        schwab_option_symbol    SYMBOL,
        expiry                  DATE,
        strike                  DOUBLE,
        option_type             SYMBOL,
        side                    SYMBOL,
        days_since_trade        INT,
        days_to_expiry          INT,
        bid                     DOUBLE,
        ask                     DOUBLE,
        last                    DOUBLE,
        mark                    DOUBLE,
        mid                     DOUBLE,
        open_price              DOUBLE,
        high_price              DOUBLE,
        low_price               DOUBLE,
        close_price             DOUBLE,
        volume                  LONG,
        open_interest           LONG,
        implied_vol             DOUBLE,
        delta                   DOUBLE,
        gamma                   DOUBLE,
        theta                   DOUBLE,
        vega                    DOUBLE,
        rho                     DOUBLE,
        underlying_price        DOUBLE,
        intrinsic_value         DOUBLE,
        extrinsic_value         DOUBLE,
        mark_profit_per_share   DOUBLE,
        mark_return_pct         DOUBLE,
        bid_ask_spread_pct      DOUBLE,
        data_source             SYMBOL,
        quality_flags           STRING
    ) TIMESTAMP(snapshot_ts) PARTITION BY DAY WAL;
    """,

    """
    CREATE TABLE IF NOT EXISTS uoa_underlying_lifecycle_bars (
        bar_ts      TIMESTAMP,
        trade_key   SYMBOL,
        ticker      SYMBOL,
        resolution  SYMBOL,
        open        DOUBLE,
        high        DOUBLE,
        low         DOUBLE,
        close       DOUBLE,
        volume      LONG,
        vwap        DOUBLE,
        source      SYMBOL
    ) TIMESTAMP(bar_ts) PARTITION BY DAY WAL;
    """,
]

# ── PostgreSQL DDL ────────────────────────────────────────────────────────────

POSTGRES_TABLES: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS watchlist (
        id              SERIAL PRIMARY KEY,
        symbol          VARCHAR(20) NOT NULL UNIQUE,
        active          BOOLEAN DEFAULT TRUE,
        priority        INT DEFAULT 2,
        sector          VARCHAR(50),
        market_cap_tier VARCHAR(10),
        earnings_date   DATE,
        notes           TEXT,
        added_at        TIMESTAMPTZ DEFAULT NOW(),
        updated_at      TIMESTAMPTZ DEFAULT NOW()
    );
    """,

    """
    CREATE TABLE IF NOT EXISTS options_volume_baseline (
        symbol              VARCHAR(20),
        expiry              DATE,
        strike              DOUBLE PRECISION,
        option_type         CHAR(1),
        avg_volume_5d       DOUBLE PRECISION,
        avg_volume_10d      DOUBLE PRECISION,
        avg_volume_20d      DOUBLE PRECISION,
        avg_volume_30d      DOUBLE PRECISION,
        avg_oi_20d          DOUBLE PRECISION,
        pct_75_volume       DOUBLE PRECISION,
        pct_90_volume       DOUBLE PRECISION,
        pct_95_volume       DOUBLE PRECISION,
        trading_days_count  INT,
        computed_at         TIMESTAMPTZ DEFAULT NOW(),
        PRIMARY KEY (symbol, expiry, strike, option_type)
    );
    """,

    """
    CREATE EXTENSION IF NOT EXISTS "pgcrypto";
    CREATE TABLE IF NOT EXISTS signal_catalog (
        id                          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        detected_at                 TIMESTAMPTZ NOT NULL,
        symbol                      VARCHAR(20) NOT NULL,
        expiry                      DATE,
        days_to_expiry              INT,
        strike                      DOUBLE PRECISION,
        option_type                 CHAR(1),
        moneyness                   VARCHAR(5),
        otm_pct                     DOUBLE PRECISION,
        volume                      BIGINT,
        volume_ratio_20d            DOUBLE PRECISION,
        premium_total               DOUBLE PRECISION,
        implied_vol                 DOUBLE PRECISION,
        iv_rank                     DOUBLE PRECISION,
        delta                       DOUBLE PRECISION,
        underlying_price            DOUBLE PRECISION,
        detection_method            VARCHAR(30),
        underlying_return_1d        DOUBLE PRECISION,
        underlying_return_5d        DOUBLE PRECISION,
        iv_hv_ratio                 DOUBLE PRECISION,
        put_call_ratio_1d           DOUBLE PRECISION,
        days_to_earnings            INT,
        vix_at_detection            DOUBLE PRECISION,
        spy_return_5d               DOUBLE PRECISION,
        underlying_return_1d_fwd    DOUBLE PRECISION,
        underlying_return_2d_fwd    DOUBLE PRECISION,
        underlying_return_5d_fwd    DOUBLE PRECISION,
        underlying_return_10d_fwd   DOUBLE PRECISION,
        underlying_max_fav_5d       DOUBLE PRECISION,
        underlying_max_adv_5d       DOUBLE PRECISION,
        option_mark_at_1d           DOUBLE PRECISION,
        option_mark_at_5d           DOUBLE PRECISION,
        option_return_5d            DOUBLE PRECISION,
        direction_correct           BOOLEAN,
        move_5d_exceeded_1pct       BOOLEAN,
        move_5d_exceeded_3pct       BOOLEAN,
        ml_signal_score             DOUBLE PRECISION,
        ml_direction_score          DOUBLE PRECISION,
        ml_model_version            VARCHAR(50),
        ml_scored_at                TIMESTAMPTZ
    );
    CREATE INDEX IF NOT EXISTS idx_signal_catalog_symbol ON signal_catalog(symbol);
    CREATE INDEX IF NOT EXISTS idx_signal_catalog_detected_at ON signal_catalog(detected_at);
    """,

    """
    CREATE TABLE IF NOT EXISTS signal_clusters (
        cluster_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        detected_at             TIMESTAMPTZ NOT NULL,
        symbol                  VARCHAR(20) NOT NULL,
        contract_count          INT,
        call_count              INT,
        put_count               INT,
        dominant_expiry         DATE,
        dominant_type           CHAR(1),
        total_premium           DOUBLE PRECISION,
        max_single_premium      DOUBLE PRECISION,
        call_put_premium_ratio  DOUBLE PRECISION,
        strike_range_pct        DOUBLE PRECISION,
        dte_range               INT,
        weighted_delta          DOUBLE PRECISION,
        weighted_iv_rank        DOUBLE PRECISION,
        signal_ids              TEXT[],
        underlying_return_5d_fwd DOUBLE PRECISION,
        cluster_correct         BOOLEAN
    );
    """,

    """
    CREATE TABLE IF NOT EXISTS earnings_calendar (
        symbol              VARCHAR(20),
        earnings_date       DATE,
        earnings_time       VARCHAR(5),
        fiscal_quarter      VARCHAR(10),
        expected_eps        DOUBLE PRECISION,
        actual_eps          DOUBLE PRECISION,
        eps_surprise_pct    DOUBLE PRECISION,
        expected_move_pct   DOUBLE PRECISION,
        actual_move_pct     DOUBLE PRECISION,
        updated_at          TIMESTAMPTZ DEFAULT NOW(),
        PRIMARY KEY (symbol, earnings_date)
    );
    """,

    # ── UOA lifecycle tables ──────────────────────────────────────────────────

    """
    CREATE TABLE IF NOT EXISTS uoa_trade_requests (
        trade_key               VARCHAR(80) PRIMARY KEY,
        uoa_uuid                UUID,
        ticker                  VARCHAR(20) NOT NULL,
        primary_trade_date      DATE NOT NULL,
        video_release_date      DATE,
        underlying              TEXT,
        sector_tags             TEXT[],
        source_video            JSONB,
        selected_trade_role     VARCHAR(50),
        requested_start_date    DATE NOT NULL,
        requested_end_date      DATE,
        expiry_date             DATE,
        request_payload         JSONB NOT NULL,
        status                  VARCHAR(30) DEFAULT 'registered',
        created_at              TIMESTAMPTZ DEFAULT NOW(),
        updated_at              TIMESTAMPTZ DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS idx_uoa_trade_requests_ticker_date
        ON uoa_trade_requests(ticker, primary_trade_date);
    CREATE INDEX IF NOT EXISTS idx_uoa_trade_requests_status
        ON uoa_trade_requests(status);
    """,

    """
    CREATE TABLE IF NOT EXISTS uoa_trade_legs (
        id                          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        trade_key                   VARCHAR(80) REFERENCES uoa_trade_requests(trade_key)
                                        ON DELETE CASCADE,
        ticker                      VARCHAR(20),
        leg_index                   INT NOT NULL,
        side                        VARCHAR(10) NOT NULL,
        option_type                 CHAR(1) NOT NULL,
        strike                      DOUBLE PRECISION NOT NULL,
        expiry                      DATE NOT NULL,
        reported_price_per_share    DOUBLE PRECISION,
        reported_price_per_contract DOUBLE PRECISION,
        quantity_contracts          DOUBLE PRECISION,
        source_symbol_text          TEXT,
        schwab_option_symbol        VARCHAR(120),
        resolved_at                 TIMESTAMPTZ,
        resolution_status           VARCHAR(30) DEFAULT 'pending',
        resolution_notes            TEXT,
        UNIQUE (trade_key, leg_index)
    );
    CREATE INDEX IF NOT EXISTS idx_uoa_trade_legs_contract
        ON uoa_trade_legs(schwab_option_symbol);
    """,

    """
    CREATE TABLE IF NOT EXISTS uoa_trade_validation_data_requests (
        trade_key           VARCHAR(80) PRIMARY KEY
                                REFERENCES uoa_trade_requests(trade_key) ON DELETE CASCADE,
        requested_at        TIMESTAMPTZ DEFAULT NOW(),
        status              VARCHAR(30) DEFAULT 'queued',
        request_payload     JSONB NOT NULL,
        evidence_summary    JSONB,
        error               TEXT,
        updated_at          TIMESTAMPTZ DEFAULT NOW()
    );
    """,

    """
    CREATE TABLE IF NOT EXISTS uoa_collection_jobs (
        id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        job_type            VARCHAR(40) NOT NULL,
        status              VARCHAR(30) NOT NULL DEFAULT 'queued',
        input_payload       JSONB NOT NULL,
        output_payload      JSONB,
        records_requested   INT DEFAULT 0,
        records_succeeded   INT DEFAULT 0,
        records_failed      INT DEFAULT 0,
        error               TEXT,
        created_at          TIMESTAMPTZ DEFAULT NOW(),
        started_at          TIMESTAMPTZ,
        finished_at         TIMESTAMPTZ
    );
    """,

    """
    CREATE TABLE IF NOT EXISTS uoa_data_quality_audit (
        id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        trade_key   VARCHAR(80),
        ticker      VARCHAR(20),
        check_name  VARCHAR(80),
        severity    VARCHAR(20),
        message     TEXT,
        details     JSONB,
        created_at  TIMESTAMPTZ DEFAULT NOW()
    );
    """,

    """
    CREATE EXTENSION IF NOT EXISTS "pgcrypto";
    CREATE TABLE IF NOT EXISTS uoa_lifecycle_metrics (
        id                              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        computed_at                     TIMESTAMPTZ DEFAULT NOW(),
        trade_key                       VARCHAR(80) NOT NULL,
        ticker                          VARCHAR(20),
        metric_version                  VARCHAR(50),
        complete_through_expiry         BOOLEAN,
        first_profitable_mark_ts        TIMESTAMPTZ,
        profitable_snapshot_count       BIGINT,
        profitable_period_count         INT,
        max_mark_profit_per_share       DOUBLE PRECISION,
        max_mark_profit_ts              TIMESTAMPTZ,
        max_mark_return_pct             DOUBLE PRECISION,
        max_adverse_mark_loss_per_share DOUBLE PRECISION,
        max_adverse_mark_ts             TIMESTAMPTZ,
        entry_mark                      DOUBLE PRECISION,
        entry_bid                       DOUBLE PRECISION,
        entry_ask                       DOUBLE PRECISION,
        exit_mark_at_expiry             DOUBLE PRECISION,
        expired_itm                     BOOLEAN,
        expired_worthless               BOOLEAN,
        stop_50pct_hit                  BOOLEAN,
        stop_50pct_first_ts             TIMESTAMPTZ,
        take_profit_50pct_hit           BOOLEAN,
        take_profit_100pct_hit          BOOLEAN,
        data_quality_score              DOUBLE PRECISION,
        quality_flags                   TEXT,
        UNIQUE (trade_key, metric_version)
    );
    CREATE INDEX IF NOT EXISTS idx_uoa_lifecycle_metrics_trade_key
        ON uoa_lifecycle_metrics(trade_key);
    """,
]

def _w(sym: str, pri: int, sec: str, tier: str) -> dict:
    return {"symbol": sym, "priority": pri, "sector": sec, "market_cap_tier": tier}


WATCHLIST_SEED: list[dict] = [
    _w("TSLA", 1, "Consumer Discretionary", "mega"),
    _w("NVDA", 1, "Technology", "mega"),
    _w("SPY",  1, "ETF", "mega"),
    _w("QQQ",  1, "ETF", "mega"),
    _w("AAPL", 1, "Technology", "mega"),
    _w("AMD",  2, "Technology", "large"),
    _w("META", 2, "Technology", "mega"),
    _w("AMZN", 2, "Consumer Discretionary", "mega"),
    _w("MSFT", 2, "Technology", "mega"),
    _w("GLD",  3, "ETF", "large"),
    _w("TLT",  3, "ETF", "large"),
    _w("SPX",  2, "Index", "mega"),
    _w("SPXW", 2, "Index", "mega"),
    _w("PLTR", 2, "Defense AI", "large"),
    _w("SMCI", 2, "AI Infrastructure", "mid"),
]
