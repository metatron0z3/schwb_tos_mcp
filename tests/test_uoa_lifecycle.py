"""Tests for tos_core.uoa_lifecycle.

Covers: registration upserts, symbol resolution matching, metrics computation,
export payload shape, and data-quality audit for missing historical marks.
All DB/API calls are mocked — no live connections required.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime
from unittest.mock import MagicMock, patch

import pytest


# ── Helpers ───────────────────────────────────────────────────────────────────

def _mock_pg():
    pg = MagicMock()
    pg.fetchone.return_value = None
    pg.fetchall.return_value = []
    return pg


def _mock_qdb():
    qdb = MagicMock()
    qdb.query.return_value = []
    return qdb


# ── register_trade_batch ──────────────────────────────────────────────────────

class TestRegisterTradeBatch:
    def _run(self, requests, pg=None, qdb=None):
        if pg is None:
            pg = _mock_pg()
        if qdb is None:
            qdb = _mock_qdb()
        with (
            patch("tos_core.uoa_lifecycle.get_postgres", return_value=pg),
            patch("tos_core.uoa_lifecycle.get_questdb", return_value=qdb),
            patch("psycopg2.extras.execute_batch"),
        ):
            from tos_core.uoa_lifecycle import register_trade_batch
            return register_trade_batch(requests), pg

    def test_valid_request_is_upserted(self):
        req = {
            "trade_key": "tk-001",
            "ticker": "NVDA",
            "primary_trade_date": "2025-01-10",
            "requested_start_date": "2025-01-10",
            "expiry_date": "2025-02-21",
            "legs": [],
        }
        result, pg = self._run([req])
        assert result["registered"] == 1
        assert result["errors"] == []
        pg.execute.assert_called()

    def test_missing_trade_key_returns_error(self):
        result, _ = self._run([{"ticker": "NVDA", "primary_trade_date": "2025-01-10"}])
        assert result["registered"] == 0
        assert len(result["errors"]) == 1
        assert "missing" in result["errors"][0]["error"]

    def test_missing_primary_date_returns_error(self):
        result, _ = self._run([{"trade_key": "tk-x", "ticker": "AAPL"}])
        assert result["errors"][0]["trade_key"] == "tk-x"

    def test_leg_upserted_when_present(self):
        req = {
            "trade_key": "tk-002",
            "ticker": "TSLA",
            "primary_trade_date": "2025-01-15",
            "requested_start_date": "2025-01-15",
            "legs": [{
                "leg_index": 0, "side": "long", "option_type": "C",
                "strike": 350.0, "expiry": "2025-02-21",
                "reported_price_per_share": 4.50,
            }],
        }
        result, pg = self._run([req])
        assert result["registered"] == 1
        assert result["errors"] == []
        assert pg.execute.call_count >= 2  # trade + leg

    def test_suspicious_premium_flagged(self):
        req = {
            "trade_key": "tk-003",
            "ticker": "AAPL",
            "primary_trade_date": "2025-01-15",
            "requested_start_date": "2025-01-15",
            "legs": [{
                "leg_index": 0, "side": "long", "option_type": "C",
                "strike": 200.0, "expiry": "2025-03-21",
                "reported_price_per_share": 350.0,  # per-contract, suspicious
            }],
        }
        result, _ = self._run([req])
        assert result["audit_warnings"] >= 1

    def test_normal_premium_not_flagged(self):
        req = {
            "trade_key": "tk-004",
            "ticker": "AAPL",
            "primary_trade_date": "2025-01-15",
            "requested_start_date": "2025-01-15",
            "legs": [{
                "leg_index": 0, "side": "long", "option_type": "P",
                "strike": 190.0, "expiry": "2025-03-21",
                "reported_price_per_share": 3.20,
            }],
        }
        result, _ = self._run([req])
        assert result["audit_warnings"] == 0


# ── resolve_trade_leg_symbols ─────────────────────────────────────────────────

class TestResolveTradeLegs:
    def _contract(self, symbol, strike, ctype):
        c = MagicMock()
        c.symbol = symbol
        c.strike = strike
        c.contract_type = ctype
        return c

    def _run(self, legs, chain_contracts, pg=None):
        if pg is None:
            pg = _mock_pg()
        pg.fetchall.return_value = legs

        chain = MagicMock()
        chain.contracts = chain_contracts

        with (
            patch("tos_core.uoa_lifecycle.get_postgres", return_value=pg),
            patch("tos_core.uoa_lifecycle.get_questdb", return_value=_mock_qdb()),
            patch("tos_core.uoa_lifecycle.fetch_option_chain", return_value=chain),
            patch("psycopg2.extras.execute_batch"),
        ):
            from tos_core.uoa_lifecycle import resolve_trade_leg_symbols
            return resolve_trade_leg_symbols(None), pg

    def test_exact_match_resolves(self):
        legs = [{
            "trade_key": "tk-a", "leg_index": 0, "ticker": "NVDA",
            "strike": 600.0, "expiry": "2025-02-21",
            "option_type": "C", "side": "long",
        }]
        contracts = [self._contract(".NVDA250221C600", 600.0, "CALL")]
        result, pg = self._run(legs, contracts)
        assert result["resolved"] == 1
        assert result["not_found"] == 0
        # Verify it was written with 'resolved' status
        calls = [str(c) for c in pg.execute.call_args_list]
        assert any("resolved" in c for c in calls)

    def test_nearby_match_flags_audit_warning(self):
        legs = [{
            "trade_key": "tk-b", "leg_index": 0, "ticker": "AAPL",
            "strike": 200.0, "expiry": "2025-03-21",
            "option_type": "P", "side": "long",
        }]
        contracts = [self._contract(".AAPL250321P202.5", 202.5, "PUT")]
        result, pg = self._run(legs, contracts)
        # Within 5 pts → nearby
        assert result["resolved"] == 1
        assert result["audit_warnings"] >= 1

    def test_no_match_marks_not_found(self):
        legs = [{
            "trade_key": "tk-c", "leg_index": 0, "ticker": "SPY",
            "strike": 500.0, "expiry": "2025-01-17",
            "option_type": "C", "side": "long",
        }]
        result, pg = self._run(legs, [])  # empty chain
        assert result["not_found"] == 1
        assert result["resolved"] == 0


# ── compute_uoa_lifecycle_metrics ─────────────────────────────────────────────

class TestComputeMetrics:
    def _make_snaps(self, marks_per_share: list[float], entry: float = 3.0):
        snaps = []
        for i, m in enumerate(marks_per_share):
            ts = datetime(2025, 1, 10 + i, 16, 0, tzinfo=UTC)
            profit = m - entry
            pct = profit / entry if entry > 0 else 0.0
            snaps.append({
                "snapshot_ts": ts.isoformat(),
                "trade_key": "tk-m",
                "ticker": "NVDA",
                "leg_index": 0,
                "mark": m,
                "bid": m - 0.05,
                "ask": m + 0.05,
                "last": m,
                "mark_profit_per_share": profit,
                "mark_return_pct": pct,
                "data_source": "schwab_live",
                "intrinsic_value": max(0.0, m - 0.5),
                "strike": 600.0,
                "option_type": "C",
            })
        return snaps

    def _run(self, snaps, legs=None, req=None):
        pg = _mock_pg()
        if req is None:
            req = {
                "trade_key": "tk-m", "ticker": "NVDA",
                "primary_trade_date": date(2025, 1, 10),
                "expiry_date": date(2025, 2, 21),
            }
        pg.fetchone.return_value = req
        if legs is None:
            legs = [{
                "trade_key": "tk-m", "leg_index": 0,
                "side": "long", "option_type": "C",
                "strike": 600.0, "expiry": "2025-02-21",
                "reported_price_per_share": 3.0,
                "schwab_option_symbol": ".NVDA250221C600",
            }]
        pg.fetchall.return_value = legs
        pg.upsert_many = MagicMock()

        qdb = _mock_qdb()
        qdb.query.return_value = snaps

        with (
            patch("tos_core.uoa_lifecycle.get_postgres", return_value=pg),
            patch("tos_core.uoa_lifecycle.get_questdb", return_value=qdb),
        ):
            from tos_core.uoa_lifecycle import compute_uoa_lifecycle_metrics
            return compute_uoa_lifecycle_metrics("tk-m"), pg

    def test_first_profitable_mark_detected(self):
        snaps = self._make_snaps([2.5, 2.8, 3.5, 4.0], entry=3.0)
        result, pg = self._run(snaps)
        m = result["metrics"]
        assert m["first_profitable_mark_ts"] is not None
        assert m["profitable_snapshot_count"] == 2  # marks 3.5 and 4.0

    def test_max_profit_computed(self):
        snaps = self._make_snaps([3.0, 5.0, 4.5, 3.5], entry=3.0)
        result, _ = self._run(snaps)
        m = result["metrics"]
        assert m["max_mark_profit_per_share"] == pytest.approx(2.0, abs=0.01)

    def test_stop_50pct_flagged(self):
        snaps = self._make_snaps([3.0, 2.0, 1.4, 1.2], entry=3.0)  # 1.4 = -53%
        result, _ = self._run(snaps)
        m = result["metrics"]
        assert m["stop_50pct_hit"] is True
        assert m["stop_50pct_first_ts"] is not None

    def test_no_snapshots_returns_error(self):
        result, pg = self._run([])
        assert "error" in result
        pg.upsert_many.assert_called_once()
        upserted = pg.upsert_many.call_args[0][1][0]
        assert upserted["data_quality_score"] == 0.0

    def test_quality_flags_for_questdb_only_data(self):
        snaps = self._make_snaps([3.0, 4.0], entry=3.0)
        for s in snaps:
            s["data_source"] = "questdb_snapshot"
        result, _ = self._run(snaps)
        m = result["metrics"]
        assert "historical_snapshots_only" in m["quality_flags"]


# ── export payload shape ──────────────────────────────────────────────────────

class TestExportShape:
    def test_export_lifecycle_batch_shape(self):
        pg = _mock_pg()
        req = {
            "trade_key": "tk-e", "ticker": "AMD",
            "primary_trade_date": date(2025, 2, 1),
            "expiry_date": date(2025, 3, 21),
        }
        pg.fetchall.side_effect = [
            [req],         # uoa_trade_requests
            [],            # uoa_trade_legs
            [],            # uoa_data_quality_audit
        ]
        pg.fetchone.return_value = None  # no metrics yet

        qdb = _mock_qdb()
        qdb.query.return_value = []

        with (
            patch("tos_core.uoa_lifecycle.get_postgres", return_value=pg),
            patch("tos_core.uoa_lifecycle.get_questdb", return_value=qdb),
        ):
            from tos_core.uoa_lifecycle import export_trade_lifecycle_batch
            result = export_trade_lifecycle_batch(trade_keys=["tk-e"])

        assert result["source"] == "thinkorswim_mcp"
        assert "generated_at" in result
        assert len(result["records"]) == 1
        rec = result["records"][0]
        required = {
            "trade_key", "ticker", "primary_trade_date", "expiry_date",
            "request", "legs", "validation_market_data",
            "option_lifecycle_snapshots", "underlying_lifecycle_bars",
            "lifecycle_metrics", "quality_audit",
        }
        assert required <= set(rec.keys())

    def test_export_validation_data_shape(self):
        pg = _mock_pg()
        req = {
            "trade_key": "tk-v", "ticker": "SPY",
            "primary_trade_date": date(2025, 1, 5),
            "expiry_date": date(2025, 1, 17),
        }
        pg.fetchall.side_effect = [
            [req],  # uoa_trade_requests
            [],     # uoa_trade_legs
        ]
        pg.fetchone.return_value = None

        qdb = _mock_qdb()
        qdb.query.return_value = []

        with (
            patch("tos_core.uoa_lifecycle.get_postgres", return_value=pg),
            patch("tos_core.uoa_lifecycle.get_questdb", return_value=qdb),
        ):
            from tos_core.uoa_lifecycle import export_trade_validation_data
            result = export_trade_validation_data(["tk-v"])

        assert result["source"] == "thinkorswim_mcp"
        rec = result["records"][0]
        assert "validation_market_data" in rec
        assert "status" in rec["validation_market_data"]


# ── data quality audit for missing historical marks ───────────────────────────

class TestAuditMissingHistoricalMarks:
    def test_expired_contract_with_no_snapshots_emits_audit_row(self):
        pg = _mock_pg()
        req = {
            "trade_key": "tk-h", "ticker": "TSLA",
            "primary_trade_date": date(2024, 6, 1),
            "expiry_date": date(2024, 6, 21),  # expired
        }
        pg.fetchone.return_value = req
        pg.fetchall.return_value = [{
            "trade_key": "tk-h", "leg_index": 0,
            "ticker": "TSLA", "side": "long", "option_type": "C",
            "strike": 250.0, "expiry": "2024-06-21",
            "schwab_option_symbol": ".TSLA240621C250",
            "reported_price_per_share": 5.0,
        }]

        qdb = _mock_qdb()
        # QuestDB returns no snapshots for this expired contract
        qdb.query.return_value = []

        audit_rows_captured: list[dict] = []

        def fake_execute(sql, params=None):
            if "uoa_data_quality_audit" in str(sql):
                pass  # captured via psycopg2.extras mock
            return None

        pg.execute.side_effect = fake_execute

        with (
            patch("tos_core.uoa_lifecycle.get_postgres", return_value=pg),
            patch("tos_core.uoa_lifecycle.get_questdb", return_value=qdb),
            patch("tos_core.uoa_lifecycle.fetch_price_history", side_effect=Exception("no hist")),
            patch("psycopg2.extras.execute_batch") as mock_eb,
        ):
            from tos_core.uoa_lifecycle import collect_trade_lifecycle
            result = collect_trade_lifecycle("tk-h")

        # Should have emitted an audit row about missing historical option data
        audit_calls = [c for c in mock_eb.call_args_list
                       if "uoa_data_quality_audit" in str(c)]
        assert len(audit_calls) >= 1

        audit_args = mock_eb.call_args_list[-1][0][2]  # batch rows list
        check_names = [r.get("check_name", "") for r in audit_args]
        assert "no_historical_option_data" in check_names

        # lifecycle snapshots should be 0 (not using intrinsic fallback)
        assert result["lifecycle_snapshots_written"] == 0
