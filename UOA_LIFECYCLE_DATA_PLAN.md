# UOA Trade Lifecycle Data Plan

This plan is for the `thinkorswim_mcp` repo. It was prepared from the Graphify scan and focused reads of `tos_core/db/schema.py`, `tos_core/db/migrations.py`, `tos_core/db/questdb.py`, `tos_core/db/postgres.py`, `tos_core/chains.py`, `tos_mcp/server.py`, and `tos_api/main.py`.

The consuming repo is `/Users/maurice/Documents/Code/scripts/unusual-option-volume`, a channel-specific YouTube trade extraction project. All new tables in this repo must use the `uoa_` prefix so channel-derived records stay separate from generic ToS/Schwab market-data tables.

## Boundary: Data Provider, Not Validator

The `unusual-option-volume` repo owns validation of trades extracted from YouTube. This server should not accept, reject, correct, or quarantine UOA trade records as business logic. Its job is to gather and export the Schwab/Thinkorswim evidence that the UOA repo needs for its own validation gate.

Required validation evidence from this server:

- ticker quote evidence around request time
- option chain evidence for extracted ticker/expiry/strike/type
- resolved Schwab option symbol for each extracted leg when available
- bid/ask/mark/last, IV, Greeks, volume, and open interest for matching contracts
- nearby candidate contracts when exact resolution fails
- underlying OHLCV for the trade-date-to-expiry window
- explicit data gaps for expired contracts or unavailable historical option data
- raw evidence payloads sufficient for the UOA repo to decide whether an extracted trade is validated, warning-only, rejected, or needs correction

Lifecycle collection should still be supported, but the UOA repo will decide which records are eligible for lifecycle analysis after it validates the extracted trade locally.

## Goal

Provide the missing market-data evidence and option lifecycle data needed to validate and evaluate trades extracted from the Unusual Option Activity channel:

- actual option mark / bid / ask / last path after the video trade date
- option OHLC or best available daily snapshot series
- Greeks path: delta, gamma, theta, vega, rho
- IV path and IV changes
- option volume and open interest path
- underlying OHLCV for the same lifecycle window
- computed lifecycle metrics: first profitable mark, profitable exit windows, max favorable excursion, max adverse excursion, stop-loss behavior, data-quality flags

The current UOA project already has underlying daily OHLCV. It does not have historical option marks, IV, Greeks, bid/ask, option volume, or OI. That gap caused the analyst to use intrinsic value only, which is not good enough for serious derivatives analysis.

## Existing Architecture To Reuse

Graphify points to these existing boundaries:

- QuestDB time-series tables are declared in `tos_core/db/schema.py` as `QUESTDB_TABLES`.
- PostgreSQL reference tables are declared in `tos_core/db/schema.py` as `POSTGRES_TABLES`.
- `tos_core/db/migrations.py` creates both sets from those lists.
- `tos_core/db/questdb.py` writes time-series rows via `QuestDBClient.write_rows(table, rows, ts_col=...)`; add new symbol columns to `_SYMBOL_COLS` for new QuestDB tables.
- `tos_core/db/postgres.py` already has `execute`, `fetchall`, `fetchone`, and `upsert_many`.
- `tos_core/chains.py` normalizes Schwab option chains into `OptionChainResult` and `OptionContract`, including bid, ask, mark, last, IV, Greeks, volume, and OI.
- `tos_mcp/server.py` is the right place to expose thin MCP tools that call core functions.
- `tos_api/main.py` is optional for REST sidecar support; MCP is the primary integration target for this task.

## Data Model

### PostgreSQL: request/reference/job tables

Add these DDL strings to `POSTGRES_TABLES`.

#### `uoa_trade_requests`

One row per trade record imported from the UOA repo.

Columns:

- `trade_key VARCHAR(80) PRIMARY KEY`
- `uoa_uuid UUID`
- `ticker VARCHAR(20) NOT NULL`
- `primary_trade_date DATE NOT NULL`
- `video_release_date DATE`
- `underlying TEXT`
- `sector_tags TEXT[]`
- `source_video JSONB`
- `selected_trade_role VARCHAR(50)`
- `requested_start_date DATE NOT NULL`
- `requested_end_date DATE`
- `expiry_date DATE`
- `request_payload JSONB NOT NULL`
- `status VARCHAR(30) DEFAULT 'registered'`
- `created_at TIMESTAMPTZ DEFAULT NOW()`
- `updated_at TIMESTAMPTZ DEFAULT NOW()`

Indexes:

- `idx_uoa_trade_requests_ticker_date (ticker, primary_trade_date)`
- `idx_uoa_trade_requests_status (status)`

#### `uoa_trade_legs`

One row per selected option leg.

Columns:

- `id UUID PRIMARY KEY DEFAULT gen_random_uuid()`
- `trade_key VARCHAR(80) REFERENCES uoa_trade_requests(trade_key) ON DELETE CASCADE`
- `leg_index INT NOT NULL`
- `side VARCHAR(10) NOT NULL` such as `long` or `short`
- `option_type CHAR(1) NOT NULL` with `C` or `P`
- `strike DOUBLE PRECISION NOT NULL`
- `expiry DATE NOT NULL`
- `reported_price_per_share DOUBLE PRECISION`
- `reported_price_per_contract DOUBLE PRECISION`
- `quantity_contracts DOUBLE PRECISION`
- `source_symbol_text TEXT`
- `schwab_option_symbol VARCHAR(120)` nullable until resolved
- `resolved_at TIMESTAMPTZ`
- `resolution_status VARCHAR(30) DEFAULT 'pending'`
- `resolution_notes TEXT`

Constraints / indexes:

- unique `(trade_key, leg_index)`
- index `(ticker)` is not present here, so either duplicate `ticker` or join through requests. Prefer duplicate `ticker VARCHAR(20)` for simpler operations if the implementation wants speed.
- `idx_uoa_trade_legs_contract (schwab_option_symbol)`

#### `uoa_trade_validation_data_requests`

Optional request-tracking table for market-data evidence that the UOA repo needs before it validates a newly extracted trade. This table stores requests and provider-side collection status only; validation decisions remain in the UOA repo.

Columns:

- `trade_key VARCHAR(80) PRIMARY KEY REFERENCES uoa_trade_requests(trade_key) ON DELETE CASCADE`
- `requested_at TIMESTAMPTZ DEFAULT NOW()`
- `status VARCHAR(30) DEFAULT 'queued'` with provider-side states such as `queued`, `collected`, `partial`, or `failed`
- `request_payload JSONB NOT NULL`
- `evidence_summary JSONB`
- `error TEXT`
- `updated_at TIMESTAMPTZ DEFAULT NOW()`

#### `uoa_collection_jobs`

Tracks batch jobs and re-runs.

Columns:

- `id UUID PRIMARY KEY DEFAULT gen_random_uuid()`
- `job_type VARCHAR(40) NOT NULL` such as `lifecycle_backfill`, `snapshot_refresh`, `export_batch`
- `status VARCHAR(30) NOT NULL DEFAULT 'queued'`
- `input_payload JSONB NOT NULL`
- `output_payload JSONB`
- `records_requested INT DEFAULT 0`
- `records_succeeded INT DEFAULT 0`
- `records_failed INT DEFAULT 0`
- `error TEXT`
- `created_at TIMESTAMPTZ DEFAULT NOW()`
- `started_at TIMESTAMPTZ`
- `finished_at TIMESTAMPTZ`

### QuestDB: time-series tables

Add these DDL strings to `QUESTDB_TABLES`, and add symbol/tag columns to `QuestDBClient._SYMBOL_COLS`.

#### `uoa_trade_validation_evidence_snapshots`

A time-series evidence table used before UOA-side validation. It captures the contract-resolution evidence this server found for an extracted trade leg. This is not a validation-result table.

Columns:

- `snapshot_ts TIMESTAMP`
- `trade_key SYMBOL`
- `ticker SYMBOL`
- `leg_index INT`
- `requested_expiry DATE`
- `requested_strike DOUBLE`
- `requested_option_type SYMBOL`
- `matched_expiry DATE`
- `matched_strike DOUBLE`
- `matched_option_type SYMBOL`
- `schwab_option_symbol SYMBOL`
- `match_status SYMBOL` with provider-side values such as `exact`, `nearby`, `not_found`, `ambiguous`
- `bid DOUBLE`
- `ask DOUBLE`
- `last DOUBLE`
- `mark DOUBLE`
- `mid DOUBLE`
- `implied_vol DOUBLE`
- `delta DOUBLE`
- `gamma DOUBLE`
- `theta DOUBLE`
- `vega DOUBLE`
- `rho DOUBLE`
- `volume LONG`
- `open_interest LONG`
- `underlying_price DOUBLE`
- `evidence_source SYMBOL`
- `quality_flags STRING`

Symbol/tag columns:

- `trade_key`, `ticker`, `requested_option_type`, `matched_option_type`, `schwab_option_symbol`, `match_status`, `evidence_source`

#### `uoa_option_lifecycle_snapshots`

This is the most important table. One row per option leg per observed snapshot. For current/future trades this can be collected live over time. For expired historical trades, Schwab may not expose true historical option chains; if unavailable, record gaps explicitly in data-quality tables and use any available EOD chain snapshots already collected.

Columns:

- `snapshot_ts TIMESTAMP`
- `trade_key SYMBOL`
- `ticker SYMBOL`
- `leg_index INT`
- `schwab_option_symbol SYMBOL`
- `expiry DATE`
- `strike DOUBLE`
- `option_type SYMBOL`
- `side SYMBOL`
- `days_since_trade INT`
- `days_to_expiry INT`
- `bid DOUBLE`
- `ask DOUBLE`
- `last DOUBLE`
- `mark DOUBLE`
- `mid DOUBLE`
- `open_price DOUBLE`
- `high_price DOUBLE`
- `low_price DOUBLE`
- `close_price DOUBLE`
- `volume LONG`
- `open_interest LONG`
- `implied_vol DOUBLE`
- `delta DOUBLE`
- `gamma DOUBLE`
- `theta DOUBLE`
- `vega DOUBLE`
- `rho DOUBLE`
- `underlying_price DOUBLE`
- `intrinsic_value DOUBLE`
- `extrinsic_value DOUBLE`
- `mark_profit_per_share DOUBLE`
- `mark_return_pct DOUBLE`
- `bid_ask_spread_pct DOUBLE`
- `data_source SYMBOL`
- `quality_flags STRING`

DDL shape:

```sql
CREATE TABLE IF NOT EXISTS uoa_option_lifecycle_snapshots (...) TIMESTAMP(snapshot_ts) PARTITION BY DAY WAL;
```

Symbol/tag columns for `QuestDBClient._SYMBOL_COLS`:

- `trade_key`, `ticker`, `schwab_option_symbol`, `option_type`, `side`, `data_source`

#### `uoa_underlying_lifecycle_bars`

Mirror the UOA lifecycle window in ToS/Schwab terms so option marks can be joined to the underlying path without depending on Yahoo/Stooq data.

Columns:

- `bar_ts TIMESTAMP`
- `trade_key SYMBOL`
- `ticker SYMBOL`
- `resolution SYMBOL` such as `1d`, `1h`, `15m`
- `open DOUBLE`
- `high DOUBLE`
- `low DOUBLE`
- `close DOUBLE`
- `volume LONG`
- `vwap DOUBLE`
- `source SYMBOL`

Symbol/tag columns:

- `trade_key`, `ticker`, `resolution`, `source`

#### `uoa_lifecycle_metrics`

One row per computation run per trade. QuestDB is acceptable because metrics are versioned over time; Postgres is also acceptable if the implementer prefers reference-style rows. Keep it `uoa_` either way.

Columns:

- `computed_ts TIMESTAMP`
- `trade_key SYMBOL`
- `ticker SYMBOL`
- `metric_version SYMBOL`
- `complete_through_expiry BOOLEAN`
- `first_profitable_mark_ts TIMESTAMP`
- `profitable_snapshot_count LONG`
- `profitable_period_count INT`
- `max_mark_profit_per_share DOUBLE`
- `max_mark_profit_ts TIMESTAMP`
- `max_mark_return_pct DOUBLE`
- `max_adverse_mark_loss_per_share DOUBLE`
- `max_adverse_mark_ts TIMESTAMP`
- `entry_mark DOUBLE`
- `entry_bid DOUBLE`
- `entry_ask DOUBLE`
- `exit_mark_at_expiry DOUBLE`
- `expired_itm BOOLEAN`
- `expired_worthless BOOLEAN`
- `stop_50pct_hit BOOLEAN`
- `stop_50pct_first_ts TIMESTAMP`
- `take_profit_50pct_hit BOOLEAN`
- `take_profit_100pct_hit BOOLEAN`
- `data_quality_score DOUBLE`
- `quality_flags STRING`

Symbol/tag columns:

- `trade_key`, `ticker`, `metric_version`

### PostgreSQL or QuestDB: data-quality audit

Add `uoa_data_quality_audit` in Postgres unless time-series querying is needed.

Columns:

- `id UUID PRIMARY KEY DEFAULT gen_random_uuid()`
- `trade_key VARCHAR(80)`
- `ticker VARCHAR(20)`
- `check_name VARCHAR(80)`
- `severity VARCHAR(20)`
- `message TEXT`
- `details JSONB`
- `created_at TIMESTAMPTZ DEFAULT NOW()`

Use this to record:

- missing premium
- suspicious premium units, for example transcript says `$3,500 each` but record has `price_per_share = 3500`
- unsupported option structures
- missing Schwab option symbol resolution
- unavailable historical option marks
- future expiry not complete
- partial windows

## Core Module To Add

Create `tos_core/uoa_lifecycle.py`.

Functions:

- `register_trade_batch(requests: list[dict]) -> dict`
  - Upsert `uoa_trade_requests` and `uoa_trade_legs`.
  - Normalize tickers, dates, option type, strike, expiry.
  - Preserve the full request object in `request_payload`.
  - Return counts and row-level errors.

- `collect_trade_validation_data(trade_key: str) -> dict`
  - Gather quote, chain, exact contract match, nearby candidates, mark/bid/ask/last, IV, Greeks, volume, OI, and underlying reference data for the extracted trade.
  - Write `uoa_trade_validation_evidence_snapshots` and update `uoa_trade_validation_data_requests`.
  - Return evidence only; do not decide whether the UOA trade is valid.

- `export_trade_validation_data(trade_keys: list[str] | None = None) -> dict`
  - Export validation evidence in the payload shape consumed by the UOA repo.
  - Include exact matches, nearby candidates, source timestamps, quality flags, and raw Schwab fields needed for UOA-side validation.

- `resolve_trade_leg_symbols(trade_key: str | None = None) -> dict`
  - Use Schwab option chain for ticker/expiry to match strike/type.
  - Write `schwab_option_symbol`, `resolved_at`, `resolution_status`.
  - If exact match fails, write a data-quality audit row.

- `collect_trade_lifecycle(trade_key: str, refresh: bool = False) -> dict`
  - For each leg, fetch option chain snapshots around the currently available date if possible.
  - For live/future trades, collect current chain snapshots and append to `uoa_option_lifecycle_snapshots`.
  - For historical expired trades, attempt to use existing `options_chain_snapshots` if they cover the period; otherwise write an audit gap.
  - Fetch underlying price history with `fetch_price_history` and write `uoa_underlying_lifecycle_bars`.
  - Compute metrics and write `uoa_lifecycle_metrics`.

- `compute_uoa_lifecycle_metrics(trade_key: str, metric_version: str = 'uoa-lifecycle-v1') -> dict`
  - Use actual mark/mid path where available.
  - Calculate first profitable mark timestamp, profitable periods, max favorable/adverse excursion, 50% stop hit, 50%/100% take-profit hit, expiry result, data-quality score.
  - Do not fall back to intrinsic value silently. If only intrinsic is available, set an explicit `quality_flags` value.

- `export_trade_lifecycle_batch(trade_keys: list[str] | None = None, tags_any: list[str] | None = None) -> dict`
  - Return JSON shaped for the UOA repo importer.
  - Each record should include `trade_key`, request metadata, `legs`, `option_lifecycle_snapshots`, `underlying_lifecycle_bars`, `lifecycle_metrics`, and `quality_audit`.

## MCP Tools To Add

Add thin handlers to `tos_mcp/server.py`:

- `uoa_register_trade_batch(requests: list[dict]) -> dict`
- `uoa_collect_trade_validation_data(trade_key: str) -> dict`
- `uoa_export_trade_validation_data(trade_keys: list[str] | None = None) -> dict`
- `uoa_resolve_trade_legs(trade_key: str | None = None) -> dict`
- `uoa_collect_trade_lifecycle(trade_key: str, refresh: bool = False) -> dict`
- `uoa_collect_trade_lifecycle_batch(limit: int | None = None, status: str = 'registered') -> dict`
- `uoa_get_trade_lifecycle(trade_key: str) -> dict`
- `uoa_export_trade_lifecycle_batch(trade_keys: list[str] | None = None, tags_any: list[str] | None = None) -> dict`
- `uoa_data_quality_report(trade_key: str | None = None) -> dict`

These tools should remain research/data tools only. Do not expose order placement.

## Optional REST Sidecar Endpoints

If REST is useful later, mirror only the export and registration endpoints in `tos_api/main.py`:

- `POST /uoa/trades/register`
- `POST /uoa/trades/collect/{trade_key}`
- `GET /uoa/trades/{trade_key}/lifecycle`
- `POST /uoa/trades/export`

MCP remains the integration target for the current UOA repo.

## Export Contract For `unusual-option-volume`

The UOA repo now has a bridge at `uov_mcp/thinkorswim_bridge.py` and expects exports with this shape:

```json
{
  "generated_at": "2026-06-07T00:00:00Z",
  "source": "thinkorswim_mcp",
  "records": [
    {
      "trade_key": "AAPL-2025-08-07",
      "ticker": "AAPL",
      "primary_trade_date": "2025-08-07",
      "expiry_date": "2026-02-20",
      "request": {},
      "legs": [],
      "validation_market_data": {"contracts": []},
      "option_lifecycle_snapshots": [],
      "underlying_lifecycle_bars": [],
      "lifecycle_metrics": {},
      "quality_audit": []
    }
  ]
}
```

The UOA importer writes each record to `results/thinkorswim_lifecycle/<trade_key>.json` and writes `results/thinkorswim_lifecycle/latest_import_manifest.json`.

## Implementation Sequence

1. Add DDL to `tos_core/db/schema.py`.
2. Add new symbol columns to `QuestDBClient._SYMBOL_COLS`.
3. Run `make db-init` and verify the `uoa_` tables exist.
4. Add `tos_core/uoa_lifecycle.py` with registration, symbol resolution, collection, metrics, export, and audit functions.
5. Add MCP tools in `tos_mcp/server.py` as thin wrappers around `tos_core.uoa_lifecycle`.
6. Add focused tests using mocked Schwab chains and mocked DB clients:
   - request registration upserts rows
   - option leg symbol resolution matches expiry/strike/type
   - metrics find first profitable mark and stop/take-profit events
   - export payload matches the UOA contract
   - data-quality audit records missing historical option marks instead of hiding gaps
7. In the UOA repo, run:

```bash
python3 uov_cli.py tos-request-manifest --limit 10
```

8. From this repo, call the new MCP `uoa_register_trade_batch` tool with the manifest `requests` array.
9. Run `uoa_collect_trade_validation_data` / `uoa_export_trade_validation_data` in the Thinkorswim repo.
10. Import that evidence into the UOA repo and run its local validation gate with `python3 uov_cli.py tos-validate-trades`.
11. Run lifecycle collection only for records the UOA repo marks as validated or acceptable with warnings.
12. Export lifecycle data and import it back in the UOA repo:

```bash
python3 uov_cli.py tos-import-lifecycle /path/to/uoa_lifecycle_export.json
```

## Important Constraints

- Prefix every new table with `uoa_`.
- Do not mutate generic `options_chain_snapshots`, `signal_catalog`, or watchlist semantics for channel-specific needs.
- Do not silently treat intrinsic value as actual option value. Use actual marks when available; otherwise emit a quality flag.
- Do not implement UOA business validation decisions in this repo. Export evidence; the UOA repo owns validation, correction, and quarantine behavior.
- Schwab may not provide full historical option OHLC for expired contracts. If unavailable, use previously collected snapshots and mark the gap explicitly.
- Treat suspicious premium units as data-quality warnings. Some UOA records currently contain values like `price_per_share = 3500`, likely parsed from transcript language meaning `$3,500 per contract`.
- Keep order placement out of all UOA tools.
