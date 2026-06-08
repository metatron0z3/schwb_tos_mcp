"""UOA trade lifecycle: registration, symbol resolution, evidence collection,
metrics computation, and export.

This module is a data provider only. Validation decisions (accept / reject /
quarantine) remain in the unusual-option-volume repo. Never make validation
judgements here — export evidence and let the UOA repo decide.

Export contract shape matches UOA_LIFECYCLE_DATA_PLAN.md.
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from datetime import UTC, date, datetime
from typing import Any

from tos_core.chains import OptionContract, fetch_option_chain, fetch_price_history
from tos_core.db.postgres import get_postgres
from tos_core.db.questdb import get_questdb

log = logging.getLogger(__name__)

_METRIC_VERSION = "uoa-lifecycle-v1"


def _now() -> datetime:
    return datetime.now(UTC)


def _serialize(v: Any) -> Any:
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def _qdb_row(row: dict) -> dict:
    """Convert date objects in a row to ISO strings for safe ILP serialization.

    QuestDB's _ilp_value() calls repr() on unknowns, which produces invalid
    ILP for date objects. We convert them to strings first.
    """
    out = {}
    for k, v in row.items():
        if isinstance(v, date) and not isinstance(v, datetime):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out


def _row_serialize(row: dict) -> dict:
    return {k: _serialize(v) for k, v in row.items()}


def _audit_row(
    trade_key: str,
    ticker: str,
    check_name: str,
    severity: str,
    message: str,
    details: dict | None = None,
) -> dict:
    return {
        "trade_key": trade_key,
        "ticker": ticker,
        "check_name": check_name,
        "severity": severity,
        "message": message,
        "details": json.dumps(details or {}),
    }


def _flush_audit(rows: list[dict]) -> None:
    if not rows:
        return
    pg = get_postgres()
    with pg.cursor() as cur:
        import psycopg2.extras
        psycopg2.extras.execute_batch(
            cur,
            "INSERT INTO uoa_data_quality_audit "
            "(trade_key, ticker, check_name, severity, message, details) "
            "VALUES (%(trade_key)s, %(ticker)s, %(check_name)s, "
            "%(severity)s, %(message)s, %(details)s)",
            rows,
        )


# ── Registration ──────────────────────────────────────────────────────────────

def register_trade_batch(requests: list[dict]) -> dict:
    """Upsert trade requests and legs from the UOA repo manifest.

    Each request dict should contain:
        trade_key, ticker, primary_trade_date, requested_start_date,
        request_payload, and optionally legs (list of leg dicts).

    Returns counts and per-row errors.
    """
    pg = get_postgres()
    registered = 0
    errors: list[dict] = []
    audit_rows: list[dict] = []

    for req in requests:
        trade_key = req.get("trade_key", "")
        ticker = req.get("ticker", "").upper()
        if not trade_key or not ticker:
            errors.append({"trade_key": trade_key, "error": "missing trade_key or ticker"})
            continue

        primary_date = req.get("primary_trade_date")
        requested_start = req.get("requested_start_date", primary_date)
        if not primary_date or not requested_start:
            errors.append({"trade_key": trade_key, "error": "missing primary_trade_date"})
            continue

        try:
            pg.execute(
                """
                INSERT INTO uoa_trade_requests (
                    trade_key, uoa_uuid, ticker, primary_trade_date,
                    video_release_date, underlying, sector_tags, source_video,
                    selected_trade_role, requested_start_date, requested_end_date,
                    expiry_date, request_payload, status
                ) VALUES (
                    %(trade_key)s, %(uoa_uuid)s, %(ticker)s, %(primary_trade_date)s,
                    %(video_release_date)s, %(underlying)s, %(sector_tags)s,
                    %(source_video)s, %(selected_trade_role)s, %(requested_start_date)s,
                    %(requested_end_date)s, %(expiry_date)s, %(request_payload)s,
                    'registered'
                )
                ON CONFLICT (trade_key) DO UPDATE SET
                    ticker                = EXCLUDED.ticker,
                    primary_trade_date    = EXCLUDED.primary_trade_date,
                    expiry_date           = EXCLUDED.expiry_date,
                    request_payload       = EXCLUDED.request_payload,
                    updated_at            = NOW()
                """,
                {
                    "trade_key": trade_key,
                    "uoa_uuid": req.get("uoa_uuid"),
                    "ticker": ticker,
                    "primary_trade_date": primary_date,
                    "video_release_date": req.get("video_release_date"),
                    "underlying": req.get("underlying"),
                    "sector_tags": req.get("sector_tags"),
                    "source_video": json.dumps(req.get("source_video") or {}),
                    "selected_trade_role": req.get("selected_trade_role"),
                    "requested_start_date": requested_start,
                    "requested_end_date": req.get("requested_end_date"),
                    "expiry_date": req.get("expiry_date"),
                    "request_payload": json.dumps(req.get("request_payload") or req),
                },
            )
            registered += 1
        except Exception as e:
            errors.append({"trade_key": trade_key, "error": str(e)})
            continue

        for leg in req.get("legs", []):
            leg_index = int(leg.get("leg_index", 0))
            opt_type = str(leg.get("option_type", "C")).upper()[0]
            rps = leg.get("reported_price_per_share")
            try:
                pg.execute(
                    """
                    INSERT INTO uoa_trade_legs (
                        trade_key, ticker, leg_index, side, option_type, strike, expiry,
                        reported_price_per_share, reported_price_per_contract,
                        quantity_contracts, source_symbol_text, resolution_status
                    ) VALUES (
                        %(trade_key)s, %(ticker)s, %(leg_index)s, %(side)s,
                        %(option_type)s, %(strike)s, %(expiry)s,
                        %(reported_price_per_share)s, %(reported_price_per_contract)s,
                        %(quantity_contracts)s, %(source_symbol_text)s, 'pending'
                    )
                    ON CONFLICT (trade_key, leg_index) DO UPDATE SET
                        side                        = EXCLUDED.side,
                        option_type                 = EXCLUDED.option_type,
                        strike                      = EXCLUDED.strike,
                        expiry                      = EXCLUDED.expiry,
                        reported_price_per_share    = EXCLUDED.reported_price_per_share,
                        reported_price_per_contract = EXCLUDED.reported_price_per_contract,
                        quantity_contracts          = EXCLUDED.quantity_contracts,
                        source_symbol_text          = EXCLUDED.source_symbol_text
                    """,
                    {
                        "trade_key": trade_key,
                        "ticker": ticker,
                        "leg_index": leg_index,
                        "side": leg.get("side", "long").lower(),
                        "option_type": opt_type,
                        "strike": float(leg.get("strike", 0)),
                        "expiry": leg.get("expiry"),
                        "reported_price_per_share": rps,
                        "reported_price_per_contract": leg.get("reported_price_per_contract"),
                        "quantity_contracts": leg.get("quantity_contracts"),
                        "source_symbol_text": leg.get("source_symbol_text"),
                    },
                )
            except Exception as e:
                errors.append({"trade_key": trade_key, "leg_index": leg_index, "error": str(e)})
                continue

            # Flag suspiciously large per-share prices (likely actually per-contract)
            if rps and float(rps) > 100:
                audit_rows.append(_audit_row(
                    trade_key, ticker, "suspicious_premium_units", "warning",
                    f"Leg {leg_index}: reported_price_per_share={rps} may be per-contract "
                    f"(transcript may say '$X each' meaning per contract, not per share). "
                    f"Expected per-share price <100 for most options.",
                    {"leg_index": leg_index, "reported_price_per_share": rps},
                ))

    _flush_audit(audit_rows)
    return {
        "registered": registered,
        "errors": errors,
        "audit_warnings": len(audit_rows),
    }


# ── Symbol resolution ─────────────────────────────────────────────────────────

def resolve_trade_leg_symbols(trade_key: str | None = None) -> dict:
    """Resolve each pending leg to a Schwab option symbol via the live chain.

    Updates uoa_trade_legs with schwab_option_symbol and resolution_status.
    Writes audit rows for failures and inexact matches.
    """
    pg = get_postgres()

    where = "WHERE l.resolution_status = 'pending'"
    params: tuple = ()
    if trade_key:
        where += " AND l.trade_key = %s"
        params = (trade_key,)

    legs = pg.fetchall(
        f"SELECT l.*, r.ticker FROM uoa_trade_legs l "
        f"JOIN uoa_trade_requests r USING (trade_key) {where}",
        params or None,
    )

    resolved = 0
    not_found = 0
    audit_rows: list[dict] = []

    # Group by (ticker, expiry) to batch chain fetches
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for leg in legs:
        groups[(leg["ticker"].upper(), str(leg["expiry"]))].append(leg)

    for (ticker, expiry_str), group_legs in groups.items():
        try:
            expiry_date = date.fromisoformat(expiry_str)
            chain = fetch_option_chain(
                ticker, contract_type="ALL",
                from_date=expiry_date, to_date=expiry_date,
            )
        except Exception as e:
            for leg in group_legs:
                pg.execute(
                    "UPDATE uoa_trade_legs SET resolution_status = 'failed', "
                    "resolution_notes = %s WHERE trade_key = %s AND leg_index = %s",
                    (f"chain fetch failed: {e}", leg["trade_key"], leg["leg_index"]),
                )
                audit_rows.append(_audit_row(
                    leg["trade_key"], ticker, "chain_fetch_failed", "error",
                    f"Could not fetch chain for {ticker} expiry {expiry_str}: {e}",
                    {"expiry": expiry_str, "error": str(e)},
                ))
                not_found += 1
            continue

        for leg in group_legs:
            tk = leg["trade_key"]
            li = int(leg["leg_index"])
            strike = float(leg["strike"])
            opt_type = str(leg["option_type"]).upper()
            contract_type_full = "CALL" if opt_type == "C" else "PUT"

            # Exact match first
            exact = [
                c for c in chain.contracts
                if c.contract_type == contract_type_full
                and abs(c.strike - strike) < 0.01
            ]
            if exact:
                pg.execute(
                    "UPDATE uoa_trade_legs SET schwab_option_symbol = %s, "
                    "resolved_at = NOW(), resolution_status = 'resolved' "
                    "WHERE trade_key = %s AND leg_index = %s",
                    (exact[0].symbol, tk, li),
                )
                resolved += 1
                log.info("Resolved %s leg %d → %s", tk, li, exact[0].symbol)
                continue

            # Nearby match within 5 points
            candidates = sorted(
                [c for c in chain.contracts if c.contract_type == contract_type_full],
                key=lambda c: abs(c.strike - strike),
            )
            if candidates and abs(candidates[0].strike - strike) <= 5.0:
                closest = candidates[0]
                pg.execute(
                    "UPDATE uoa_trade_legs SET schwab_option_symbol = %s, "
                    "resolved_at = NOW(), resolution_status = 'nearby', "
                    "resolution_notes = %s WHERE trade_key = %s AND leg_index = %s",
                    (
                        closest.symbol,
                        f"Nearest strike {closest.strike} used (requested {strike})",
                        tk, li,
                    ),
                )
                audit_rows.append(_audit_row(
                    tk, ticker, "inexact_strike_match", "warning",
                    f"Leg {li}: no exact {opt_type} strike {strike} — "
                    f"using nearest {closest.strike}",
                    {"requested_strike": strike, "matched_strike": closest.strike},
                ))
                resolved += 1
                continue

            # Not resolvable (expired or delisted)
            pg.execute(
                "UPDATE uoa_trade_legs SET resolution_status = 'not_found', "
                "resolution_notes = %s WHERE trade_key = %s AND leg_index = %s",
                (
                    f"No {opt_type} strikes available at expiry {expiry_str}",
                    tk, li,
                ),
            )
            audit_rows.append(_audit_row(
                tk, ticker, "symbol_not_resolved", "error",
                f"Leg {li}: could not resolve {ticker} {opt_type} strike={strike} "
                f"expiry={expiry_str} — may be expired or delisted",
                {"strike": strike, "option_type": opt_type, "expiry": expiry_str},
            ))
            not_found += 1

    _flush_audit(audit_rows)
    return {"resolved": resolved, "not_found": not_found, "audit_warnings": len(audit_rows)}


# ── Validation evidence collection ────────────────────────────────────────────

def collect_trade_validation_data(trade_key: str) -> dict:
    """Gather quote, chain, and contract evidence for all legs of a trade.

    Writes uoa_trade_validation_evidence_snapshots.
    Does not validate the trade — exports raw evidence for the UOA repo.
    """
    pg = get_postgres()
    qdb = get_questdb()
    ts = _now()

    req = pg.fetchone(
        "SELECT * FROM uoa_trade_requests WHERE trade_key = %s", (trade_key,)
    )
    if not req:
        return {"error": f"trade_key not found: {trade_key}"}

    ticker = req["ticker"].upper()
    legs = pg.fetchall(
        "SELECT * FROM uoa_trade_legs WHERE trade_key = %s ORDER BY leg_index",
        (trade_key,),
    )

    pg.execute(
        """
        INSERT INTO uoa_trade_validation_data_requests
            (trade_key, status, request_payload)
        VALUES (%s, 'collecting', %s)
        ON CONFLICT (trade_key) DO UPDATE SET status = 'collecting', updated_at = NOW()
        """,
        (trade_key, json.dumps({"trade_key": trade_key, "ticker": ticker})),
    )

    evidence_rows: list[dict] = []
    audit_rows: list[dict] = []
    contracts_found: list[dict] = []

    for leg in legs:
        li = int(leg["leg_index"])
        strike = float(leg["strike"])
        expiry_str = str(leg["expiry"])
        opt_type = str(leg["option_type"]).upper()
        contract_type_full = "CALL" if opt_type == "C" else "PUT"

        def _evidence_base(match_status: str, quality_flags: str = "") -> dict:
            return {
                "snapshot_ts": ts,
                "trade_key": trade_key,
                "ticker": ticker,
                "leg_index": li,
                "requested_expiry": date.fromisoformat(expiry_str),
                "requested_strike": strike,
                "requested_option_type": opt_type,
                "match_status": match_status,
                "evidence_source": "schwab_live",
                "quality_flags": quality_flags,
            }

        try:
            expiry_date = date.fromisoformat(expiry_str)
            chain = fetch_option_chain(
                ticker, contract_type="ALL",
                from_date=expiry_date, to_date=expiry_date,
            )
        except Exception as e:
            row = _evidence_base("not_found", f"chain_fetch_failed:{e}")
            row.update({"matched_expiry": None, "matched_strike": None,
                        "matched_option_type": None, "schwab_option_symbol": None})
            evidence_rows.append(row)
            audit_rows.append(_audit_row(
                trade_key, ticker, "chain_fetch_failed", "error",
                f"Leg {li}: chain fetch failed for {ticker} {expiry_str}: {e}",
                {"leg_index": li, "error": str(e)},
            ))
            continue

        candidates = sorted(
            [c for c in chain.contracts if c.contract_type == contract_type_full],
            key=lambda c: abs(c.strike - strike),
        )

        # Primary match
        if candidates and abs(candidates[0].strike - strike) < 0.01:
            primary, match_status = candidates[0], "exact"
            qf = ""
        elif candidates:
            primary, match_status = candidates[0], "nearby"
            qf = f"inexact_strike:requested={strike},matched={candidates[0].strike}"
            audit_rows.append(_audit_row(
                trade_key, ticker, "inexact_strike_match", "warning",
                f"Leg {li}: no exact {opt_type} strike {strike} — "
                f"using nearest {candidates[0].strike}",
                {"requested_strike": strike, "matched_strike": candidates[0].strike},
            ))
        else:
            primary, match_status = None, "not_found"
            qf = f"no_{opt_type}_at_expiry_{expiry_str}"
            audit_rows.append(_audit_row(
                trade_key, ticker, "symbol_not_resolved", "error",
                f"Leg {li}: no {opt_type} strikes at expiry {expiry_str}",
                {"strike": strike, "expiry": expiry_str},
            ))

        def _contract_fields(c: OptionContract | None, s: str = "") -> dict:
            if c is None:
                return {
                    "matched_expiry": None, "matched_strike": None,
                    "matched_option_type": None, "schwab_option_symbol": None,
                    "bid": None, "ask": None, "last": None,
                    "mark": None, "mid": None, "implied_vol": None,
                    "delta": None, "gamma": None, "theta": None, "vega": None, "rho": None,
                    "volume": None, "open_interest": None, "underlying_price": None,
                }
            return {
                "matched_expiry": c.expiration,
                "matched_strike": c.strike,
                "matched_option_type": opt_type,
                "schwab_option_symbol": c.symbol,
                "bid": c.bid, "ask": c.ask, "last": c.last,
                "mark": c.mark, "mid": c.mid,
                "implied_vol": c.implied_volatility,
                "delta": c.delta, "gamma": c.gamma,
                "theta": c.theta, "vega": c.vega, "rho": c.rho,
                "volume": c.volume, "open_interest": c.open_interest,
                "underlying_price": chain.underlying_price,
            }

        row = _evidence_base(match_status, qf)
        row.update(_contract_fields(primary))
        evidence_rows.append(row)

        if primary:
            contracts_found.append({
                "leg_index": li, "schwab_symbol": primary.symbol,
                "match_status": match_status, "bid": primary.bid,
                "ask": primary.ask, "mark": primary.mark,
                "iv": primary.implied_volatility, "delta": primary.delta,
            })

        # Up to 2 additional nearby candidates for UOA-side comparison
        for nc in candidates[1:3]:
            row = _evidence_base("nearby_candidate",
                                 f"candidate_strike:{nc.strike}")
            row.update(_contract_fields(nc))
            evidence_rows.append(row)

    if evidence_rows:
        qdb.write_rows(
            "uoa_trade_validation_evidence_snapshots",
            [_qdb_row(r) for r in evidence_rows],
            ts_col="snapshot_ts",
        )

    _flush_audit(audit_rows)

    evidence_summary = {
        "legs_checked": len(legs),
        "contracts_found": len(contracts_found),
        "contracts": contracts_found,
    }
    pg.execute(
        "UPDATE uoa_trade_validation_data_requests SET status = %s, "
        "evidence_summary = %s, updated_at = NOW() WHERE trade_key = %s",
        (
            "collected" if contracts_found else "partial",
            json.dumps(evidence_summary),
            trade_key,
        ),
    )

    return {
        "trade_key": trade_key,
        "ticker": ticker,
        "evidence_rows_written": len(evidence_rows),
        "contracts_found": len(contracts_found),
        "audit_rows": len(audit_rows),
    }


def export_trade_validation_data(trade_keys: list[str] | None = None) -> dict:
    """Export validation evidence in the shape consumed by the UOA repo."""
    pg = get_postgres()
    qdb = get_questdb()
    ts = _now()

    where, params = ("", ())
    if trade_keys:
        ph = ",".join(["%s"] * len(trade_keys))
        where = f"WHERE trade_key IN ({ph})"
        params = tuple(trade_keys)

    requests = pg.fetchall(f"SELECT * FROM uoa_trade_requests {where}", params or None)
    records = []

    for req in requests:
        tk = req["trade_key"]
        ticker = req["ticker"].upper()
        legs = pg.fetchall(
            "SELECT * FROM uoa_trade_legs WHERE trade_key = %s ORDER BY leg_index", (tk,)
        )
        val_req = pg.fetchone(
            "SELECT * FROM uoa_trade_validation_data_requests WHERE trade_key = %s", (tk,)
        )
        try:
            evidence = qdb.query(
                f"SELECT * FROM uoa_trade_validation_evidence_snapshots "
                f"WHERE trade_key = '{tk}' AND match_status IN ('exact','nearby') "
                f"ORDER BY snapshot_ts DESC LIMIT 200"
            )
        except Exception:
            evidence = []

        records.append({
            "trade_key": tk,
            "ticker": ticker,
            "primary_trade_date": str(req.get("primary_trade_date", "")),
            "expiry_date": str(req.get("expiry_date") or ""),
            "request": _row_serialize(dict(req)),
            "legs": [_row_serialize(dict(l)) for l in legs],
            "validation_market_data": {
                "status": val_req.get("status") if val_req else "not_collected",
                "evidence_summary": val_req.get("evidence_summary") if val_req else {},
                "contracts": [
                    {
                        "leg_index": e.get("leg_index"),
                        "match_status": e.get("match_status"),
                        "schwab_option_symbol": e.get("schwab_option_symbol"),
                        "requested_strike": e.get("requested_strike"),
                        "matched_strike": e.get("matched_strike"),
                        "requested_option_type": e.get("requested_option_type"),
                        "bid": e.get("bid"), "ask": e.get("ask"),
                        "mark": e.get("mark"), "mid": e.get("mid"),
                        "iv": e.get("implied_vol"), "delta": e.get("delta"),
                        "volume": e.get("volume"), "oi": e.get("open_interest"),
                        "underlying_price": e.get("underlying_price"),
                        "evidence_source": e.get("evidence_source"),
                        "snapshot_ts": str(e.get("snapshot_ts", "")),
                        "quality_flags": e.get("quality_flags", ""),
                    }
                    for e in evidence
                ],
            },
        })

    return {"generated_at": ts.isoformat(), "source": "thinkorswim_mcp", "records": records}


# ── Lifecycle collection ──────────────────────────────────────────────────────

def collect_trade_lifecycle(trade_key: str, refresh: bool = False) -> dict:
    """Collect option mark/Greeks path and underlying bars for a trade's lifecycle.

    - Future expiry: fetches live chain snapshot
    - Expired: uses existing options_chain_snapshots in QuestDB if available
    - Always fetches underlying daily bars covering trade_date → expiry
    - Writes uoa_option_lifecycle_snapshots and uoa_underlying_lifecycle_bars

    If historical option marks are unavailable, records an explicit audit gap
    rather than silently falling back to intrinsic value.
    """
    pg = get_postgres()
    qdb = get_questdb()
    ts = _now()
    today = date.today()

    req = pg.fetchone(
        "SELECT * FROM uoa_trade_requests WHERE trade_key = %s", (trade_key,)
    )
    if not req:
        return {"error": f"trade_key not found: {trade_key}"}

    ticker = req["ticker"].upper()
    trade_date_raw = req["primary_trade_date"]
    trade_date_d = (trade_date_raw if isinstance(trade_date_raw, date)
                    else date.fromisoformat(str(trade_date_raw)))
    expiry_date_raw = req.get("expiry_date")

    legs = pg.fetchall(
        "SELECT * FROM uoa_trade_legs WHERE trade_key = %s ORDER BY leg_index", (trade_key,)
    )

    lifecycle_rows: list[dict] = []
    bar_rows: list[dict] = []
    audit_rows: list[dict] = []

    # Determine entry marks: prefer reported_price_per_share when plausible (<100)
    entry_marks: dict[int, float] = {}
    for leg in legs:
        rps = leg.get("reported_price_per_share")
        if rps and 0 < float(rps) < 100:
            entry_marks[int(leg["leg_index"])] = float(rps)

    for leg in legs:
        li = int(leg["leg_index"])
        strike = float(leg["strike"])
        expiry_str = str(leg["expiry"])
        opt_type = str(leg["option_type"]).upper()
        contract_type_full = "CALL" if opt_type == "C" else "PUT"
        side = str(leg.get("side", "long")).lower()
        schwab_sym = leg.get("schwab_option_symbol") or ""
        leg_expiry = date.fromisoformat(expiry_str)
        is_expired = leg_expiry < today

        if not is_expired:
            # Live chain snapshot
            try:
                chain = fetch_option_chain(
                    ticker, contract_type="ALL",
                    from_date=leg_expiry, to_date=leg_expiry,
                )
                # Prefer exact Schwab symbol, fall back to strike/type match
                match: OptionContract | None = None
                if schwab_sym:
                    match = next((c for c in chain.contracts if c.symbol == schwab_sym), None)
                if match is None:
                    candidates = [
                        c for c in chain.contracts
                        if c.contract_type == contract_type_full
                        and abs(c.strike - strike) < 0.01
                    ]
                    match = candidates[0] if candidates else None

                if match:
                    entry_mark = entry_marks.setdefault(li, match.mark)
                    profit = (match.mark - entry_mark) if side == "long" else (entry_mark - match.mark)
                    pct = profit / entry_mark if entry_mark > 0 else 0.0
                    underlying = chain.underlying_price
                    intrinsic = max(0.0, (underlying - match.strike) if opt_type == "C"
                                   else (match.strike - underlying))
                    extrinsic = max(0.0, match.mark - intrinsic)
                    spread_pct = (match.ask - match.bid) / match.mark if match.mark > 0 else 0.0
                    lifecycle_rows.append({
                        "snapshot_ts": ts,
                        "trade_key": trade_key,
                        "ticker": ticker,
                        "leg_index": li,
                        "schwab_option_symbol": match.symbol,
                        "expiry": leg_expiry,
                        "strike": match.strike,
                        "option_type": opt_type,
                        "side": side,
                        "days_since_trade": (today - trade_date_d).days,
                        "days_to_expiry": (leg_expiry - today).days,
                        "bid": match.bid, "ask": match.ask,
                        "last": match.last, "mark": match.mark, "mid": match.mid,
                        "open_price": 0.0, "high_price": 0.0,
                        "low_price": 0.0, "close_price": match.mark,
                        "volume": match.volume, "open_interest": match.open_interest,
                        "implied_vol": match.implied_volatility,
                        "delta": match.delta, "gamma": match.gamma,
                        "theta": match.theta, "vega": match.vega, "rho": match.rho,
                        "underlying_price": underlying,
                        "intrinsic_value": round(intrinsic, 4),
                        "extrinsic_value": round(extrinsic, 4),
                        "mark_profit_per_share": round(profit, 4),
                        "mark_return_pct": round(pct, 6),
                        "bid_ask_spread_pct": round(spread_pct, 4),
                        "data_source": "schwab_live",
                        "quality_flags": "",
                    })
                else:
                    audit_rows.append(_audit_row(
                        trade_key, ticker, "contract_not_in_chain", "warning",
                        f"Leg {li}: contract not found in live chain",
                        {"strike": strike, "option_type": opt_type},
                    ))
            except Exception as e:
                audit_rows.append(_audit_row(
                    trade_key, ticker, "lifecycle_fetch_failed", "error",
                    f"Leg {li}: live chain fetch failed: {e}", {"error": str(e)},
                ))
        else:
            # Expired: try existing QuestDB chain snapshots
            snaps = qdb.query(
                f"SELECT snapshot_ts, strike, option_type, bid, ask, mark, last, "
                f"implied_vol, delta, gamma, theta, vega, rho, volume, open_interest, "
                f"underlying_price "
                f"FROM options_chain_snapshots "
                f"WHERE underlying_symbol = '{ticker}' "
                f"AND option_type = '{opt_type}' "
                f"AND ABS(strike - {strike}) < 0.5 "
                f"AND snapshot_ts >= '{trade_date_d.isoformat()}T13:30:00.000000Z' "
                f"AND snapshot_ts <= '{leg_expiry.isoformat()}T21:00:00.000000Z' "
                f"ORDER BY snapshot_ts ASC LIMIT 500"
            )

            if snaps:
                if li not in entry_marks and snaps:
                    entry_marks[li] = float(snaps[0].get("mark", 0) or 0)
                entry_mark = entry_marks.get(li, 0.0)

                for snap in snaps:
                    snap_ts_raw = snap.get("snapshot_ts")
                    try:
                        if isinstance(snap_ts_raw, str):
                            snap_dt = datetime.fromisoformat(snap_ts_raw.replace("Z", "+00:00"))
                        else:
                            snap_dt = snap_ts_raw or ts
                    except Exception:
                        snap_dt = ts

                    snap_date = snap_dt.date() if hasattr(snap_dt, "date") else today
                    mark = float(snap.get("mark", 0) or 0)
                    bid = float(snap.get("bid", 0) or 0)
                    ask = float(snap.get("ask", 0) or 0)
                    underlying = float(snap.get("underlying_price", 0) or 0)
                    snap_strike = float(snap.get("strike", strike) or strike)
                    profit = (mark - entry_mark) if side == "long" else (entry_mark - mark)
                    pct = profit / entry_mark if entry_mark > 0 else 0.0
                    intrinsic = max(0.0, (underlying - snap_strike) if opt_type == "C"
                                   else (snap_strike - underlying))
                    extrinsic = max(0.0, mark - intrinsic)
                    spread_pct = (ask - bid) / mark if mark > 0 else 0.0
                    lifecycle_rows.append({
                        "snapshot_ts": snap_dt,
                        "trade_key": trade_key,
                        "ticker": ticker,
                        "leg_index": li,
                        "schwab_option_symbol": schwab_sym,
                        "expiry": leg_expiry,
                        "strike": snap_strike,
                        "option_type": opt_type,
                        "side": side,
                        "days_since_trade": (snap_date - trade_date_d).days,
                        "days_to_expiry": max(0, (leg_expiry - snap_date).days),
                        "bid": bid, "ask": ask,
                        "last": float(snap.get("last", 0) or 0),
                        "mark": mark, "mid": (bid + ask) / 2 if bid and ask else mark,
                        "open_price": 0.0, "high_price": 0.0,
                        "low_price": 0.0, "close_price": mark,
                        "volume": int(snap.get("volume", 0) or 0),
                        "open_interest": int(snap.get("open_interest", 0) or 0),
                        "implied_vol": float(snap.get("implied_vol", 0) or 0),
                        "delta": float(snap.get("delta", 0) or 0),
                        "gamma": float(snap.get("gamma", 0) or 0),
                        "theta": float(snap.get("theta", 0) or 0),
                        "vega": float(snap.get("vega", 0) or 0),
                        "rho": float(snap.get("rho", 0) or 0),
                        "underlying_price": underlying,
                        "intrinsic_value": round(intrinsic, 4),
                        "extrinsic_value": round(extrinsic, 4),
                        "mark_profit_per_share": round(profit, 4),
                        "mark_return_pct": round(pct, 6),
                        "bid_ask_spread_pct": round(spread_pct, 4),
                        "data_source": "questdb_snapshot",
                        "quality_flags": "",
                    })
            else:
                # Explicit gap — do not silently fall back to intrinsic
                audit_rows.append(_audit_row(
                    trade_key, ticker, "no_historical_option_data", "error",
                    f"Leg {li}: {ticker} {opt_type} strike={strike} expiry={expiry_str} "
                    f"is expired with no snapshots in QuestDB. "
                    f"Cannot compute actual mark path — intrinsic fallback NOT used.",
                    {"strike": strike, "option_type": opt_type, "expiry": expiry_str,
                     "trade_date": str(trade_date_d)},
                ))

    if lifecycle_rows:
        qdb.write_rows(
            "uoa_option_lifecycle_snapshots",
            [_qdb_row(r) for r in lifecycle_rows],
            ts_col="snapshot_ts",
        )

    # Underlying daily bars: trade_date → min(expiry, today)
    end_d = min(
        (expiry_date_raw if isinstance(expiry_date_raw, date)
         else date.fromisoformat(str(expiry_date_raw)) if expiry_date_raw else today),
        today,
    )
    try:
        hist = fetch_price_history(ticker, period_type="year", period=2,
                                   frequency_type="daily", frequency=1)
        df = hist.reset_index()
        df = df[df["datetime"].dt.date >= trade_date_d]
        df = df[df["datetime"].dt.date <= end_d]
        for _, row_data in df.iterrows():
            bar_rows.append({
                "bar_ts": row_data["datetime"].to_pydatetime().replace(tzinfo=UTC),
                "trade_key": trade_key,
                "ticker": ticker,
                "resolution": "1d",
                "open": float(row_data.get("open", 0) or 0),
                "high": float(row_data.get("high", 0) or 0),
                "low": float(row_data.get("low", 0) or 0),
                "close": float(row_data.get("close", 0) or 0),
                "volume": int(row_data.get("volume", 0) or 0),
                "vwap": 0.0,
                "source": "schwab",
            })
        if bar_rows:
            qdb.write_rows("uoa_underlying_lifecycle_bars", bar_rows, ts_col="bar_ts")
    except Exception as e:
        audit_rows.append(_audit_row(
            trade_key, ticker, "underlying_bars_failed", "warning",
            f"Could not fetch underlying bars: {e}", {"error": str(e)},
        ))

    _flush_audit(audit_rows)

    status = "lifecycle_collected" if lifecycle_rows else "lifecycle_failed"
    pg.execute(
        "UPDATE uoa_trade_requests SET status = %s, updated_at = NOW() WHERE trade_key = %s",
        (status, trade_key),
    )
    return {
        "trade_key": trade_key,
        "lifecycle_snapshots_written": len(lifecycle_rows),
        "underlying_bars_written": len(bar_rows),
        "audit_rows": len(audit_rows),
    }


# ── Metrics computation ───────────────────────────────────────────────────────

def compute_uoa_lifecycle_metrics(
    trade_key: str,
    metric_version: str = _METRIC_VERSION,
) -> dict:
    """Compute lifecycle metrics from collected snapshots.

    Uses actual mark path only. If only intrinsic is available, sets quality_flags
    and data_quality_score accordingly — never falls back silently.
    """
    pg = get_postgres()
    qdb = get_questdb()

    req = pg.fetchone(
        "SELECT * FROM uoa_trade_requests WHERE trade_key = %s", (trade_key,)
    )
    if not req:
        return {"error": f"trade_key not found: {trade_key}"}

    ticker = req["ticker"].upper()
    expiry_date_raw = req.get("expiry_date")
    expiry_d = (date.fromisoformat(str(expiry_date_raw))
                if expiry_date_raw else None)

    snaps = qdb.query(
        f"SELECT * FROM uoa_option_lifecycle_snapshots "
        f"WHERE trade_key = '{trade_key}' ORDER BY snapshot_ts ASC LIMIT 5000"
    )
    if not snaps:
        metrics_row = {
            "trade_key": trade_key, "ticker": ticker,
            "metric_version": metric_version,
            "data_quality_score": 0.0,
            "quality_flags": "no_lifecycle_snapshots",
            "complete_through_expiry": False,
        }
        pg.upsert_many("uoa_lifecycle_metrics", [metrics_row],
                       conflict_cols=["trade_key", "metric_version"])
        return {"trade_key": trade_key, "error": "no lifecycle snapshots found"}

    legs = pg.fetchall(
        "SELECT * FROM uoa_trade_legs WHERE trade_key = %s ORDER BY leg_index", (trade_key,)
    )
    primary_leg = legs[0] if legs else {}
    side = str(primary_leg.get("side", "long")).lower()

    # Bucket snapshots by timestamp for multi-leg aggregation
    snap_by_ts: dict[str, list[dict]] = defaultdict(list)
    for s in snaps:
        snap_by_ts[str(s.get("snapshot_ts", ""))].append(s)
    sorted_ts = sorted(snap_by_ts.keys())

    # Entry values
    first_group = snap_by_ts[sorted_ts[0]] if sorted_ts else []
    entry_mark = sum(float(s.get("mark", 0) or 0) for s in first_group)
    entry_bid = sum(float(s.get("bid", 0) or 0) for s in first_group)
    entry_ask = sum(float(s.get("ask", 0) or 0) for s in first_group)

    # Prefer reported price when plausible
    rps = primary_leg.get("reported_price_per_share")
    if rps and 0 < float(rps) < 100:
        entry_mark = float(rps)

    quality_flags = "" if entry_mark > 0 else "zero_entry_mark"

    # Check if any data came from questdb_snapshot vs schwab_live
    has_questdb_only = all(
        s.get("data_source") == "questdb_snapshot" for s in snaps
    )
    if has_questdb_only:
        quality_flags = (quality_flags + ",historical_snapshots_only").lstrip(",")

    max_profit = 0.0
    max_profit_ts: str | None = None
    max_loss = 0.0
    max_loss_ts: str | None = None
    first_profitable_ts: str | None = None
    profitable_snaps = 0
    stop_50_hit = False
    stop_50_first_ts: str | None = None
    take_profit_50_hit = False
    take_profit_100_hit = False
    exit_mark = 0.0
    last_ts_key: str | None = None

    for ts_key in sorted_ts:
        group = snap_by_ts[ts_key]
        total_profit = sum(float(s.get("mark_profit_per_share", 0) or 0) for s in group)
        total_mark = sum(float(s.get("mark", 0) or 0) for s in group)

        if total_profit > 0:
            profitable_snaps += 1
            if first_profitable_ts is None:
                first_profitable_ts = ts_key

        if total_profit > max_profit:
            max_profit = total_profit
            max_profit_ts = ts_key
        if total_profit < max_loss:
            max_loss = total_profit
            max_loss_ts = ts_key

        if entry_mark > 0:
            loss_pct = -total_profit / entry_mark
            gain_pct = total_profit / entry_mark
            if loss_pct >= 0.5 and not stop_50_hit:
                stop_50_hit = True
                stop_50_first_ts = ts_key
            if gain_pct >= 0.5:
                take_profit_50_hit = True
            if gain_pct >= 1.0:
                take_profit_100_hit = True

        exit_mark = total_mark
        last_ts_key = ts_key

    # Expiry completion check
    complete = False
    expired_itm = False
    expired_worthless = False
    if expiry_d and last_ts_key:
        try:
            last_date = datetime.fromisoformat(
                last_ts_key.replace("Z", "+00:00")
            ).date()
        except Exception:
            last_date = None
        if last_date and last_date >= expiry_d:
            complete = True
            expired_worthless = exit_mark < 0.10
            last_group = snap_by_ts[last_ts_key]
            primary_last = next(
                (s for s in last_group if int(s.get("leg_index", -1)) == 0), None
            )
            if primary_last:
                expired_itm = float(primary_last.get("intrinsic_value", 0) or 0) > 0.01
    elif expiry_d and date.today() >= expiry_d:
        quality_flags = (quality_flags + ",expired_incomplete").lstrip(",")

    # Quality score: based on snapshot density and source
    snap_count = len(sorted_ts)
    quality_score = min(1.0, snap_count / 20)
    if not complete and expiry_d and date.today() >= expiry_d:
        quality_score *= 0.5

    def _ts_or_none(v: str | None):
        if not v:
            return None
        try:
            return datetime.fromisoformat(v.replace("Z", "+00:00"))
        except Exception:
            return None

    metrics_row = {
        "trade_key": trade_key,
        "ticker": ticker,
        "metric_version": metric_version,
        "complete_through_expiry": complete,
        "first_profitable_mark_ts": _ts_or_none(first_profitable_ts),
        "profitable_snapshot_count": profitable_snaps,
        "profitable_period_count": 1 if profitable_snaps > 0 else 0,
        "max_mark_profit_per_share": round(max_profit, 4),
        "max_mark_profit_ts": _ts_or_none(max_profit_ts),
        "max_mark_return_pct": round(max_profit / entry_mark, 6) if entry_mark > 0 else 0.0,
        "max_adverse_mark_loss_per_share": round(abs(max_loss), 4),
        "max_adverse_mark_ts": _ts_or_none(max_loss_ts),
        "entry_mark": round(entry_mark, 4),
        "entry_bid": round(entry_bid, 4),
        "entry_ask": round(entry_ask, 4),
        "exit_mark_at_expiry": round(exit_mark, 4),
        "expired_itm": expired_itm,
        "expired_worthless": expired_worthless,
        "stop_50pct_hit": stop_50_hit,
        "stop_50pct_first_ts": _ts_or_none(stop_50_first_ts),
        "take_profit_50pct_hit": take_profit_50_hit,
        "take_profit_100pct_hit": take_profit_100_hit,
        "data_quality_score": round(quality_score, 4),
        "quality_flags": quality_flags,
    }

    pg.upsert_many("uoa_lifecycle_metrics", [metrics_row],
                   conflict_cols=["trade_key", "metric_version"])

    return {"trade_key": trade_key, "metric_version": metric_version, "metrics": metrics_row}


# ── Batch lifecycle collection ────────────────────────────────────────────────

def collect_trade_lifecycle_batch(
    limit: int | None = None,
    status: str = "registered",
) -> dict:
    """Collect lifecycle data for multiple trades with the given status."""
    pg = get_postgres()
    sql = "SELECT trade_key FROM uoa_trade_requests WHERE status = %s ORDER BY created_at"
    if limit:
        sql += f" LIMIT {limit}"
    rows = pg.fetchall(sql, (status,))

    results = []
    for row in rows:
        tk = row["trade_key"]
        try:
            result = collect_trade_lifecycle(tk)
            results.append(result)
        except Exception as e:
            log.error("Lifecycle collection failed for %s: %s", tk, e)
            results.append({"trade_key": tk, "error": str(e)})

    return {
        "processed": len(results),
        "results": results,
    }


# ── Full lifecycle export ─────────────────────────────────────────────────────

def export_trade_lifecycle_batch(
    trade_keys: list[str] | None = None,
    tags_any: list[str] | None = None,
) -> dict:
    """Export full lifecycle data in the UOA repo import shape.

    Shape per record:
        trade_key, ticker, primary_trade_date, expiry_date, request, legs,
        validation_market_data, option_lifecycle_snapshots,
        underlying_lifecycle_bars, lifecycle_metrics, quality_audit
    """
    pg = get_postgres()
    qdb = get_questdb()
    ts = _now()

    conditions: list[str] = []
    params: list = []
    if trade_keys:
        ph = ",".join(["%s"] * len(trade_keys))
        conditions.append(f"trade_key IN ({ph})")
        params.extend(trade_keys)
    if tags_any:
        conditions.append("sector_tags && %s")
        params.append(tags_any)

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    requests = pg.fetchall(
        f"SELECT * FROM uoa_trade_requests {where}", tuple(params) if params else None
    )

    records = []
    for req in requests:
        tk = req["trade_key"]
        ticker = req["ticker"].upper()
        legs = pg.fetchall(
            "SELECT * FROM uoa_trade_legs WHERE trade_key = %s ORDER BY leg_index", (tk,)
        )
        metrics = pg.fetchone(
            "SELECT * FROM uoa_lifecycle_metrics WHERE trade_key = %s "
            "ORDER BY computed_at DESC LIMIT 1",
            (tk,),
        )
        audit = pg.fetchall(
            "SELECT * FROM uoa_data_quality_audit WHERE trade_key = %s ORDER BY created_at",
            (tk,),
        )

        try:
            lifecycle_snaps = qdb.query(
                f"SELECT * FROM uoa_option_lifecycle_snapshots "
                f"WHERE trade_key = '{tk}' ORDER BY snapshot_ts ASC LIMIT 2000"
            )
        except Exception:
            lifecycle_snaps = []

        try:
            underlying_bars = qdb.query(
                f"SELECT * FROM uoa_underlying_lifecycle_bars "
                f"WHERE trade_key = '{tk}' ORDER BY bar_ts ASC LIMIT 1000"
            )
        except Exception:
            underlying_bars = []

        records.append({
            "trade_key": tk,
            "ticker": ticker,
            "primary_trade_date": str(req.get("primary_trade_date", "")),
            "expiry_date": str(req.get("expiry_date") or ""),
            "request": _row_serialize(dict(req)),
            "legs": [_row_serialize(dict(l)) for l in legs],
            "validation_market_data": {"contracts": []},
            "option_lifecycle_snapshots": [_row_serialize(s) for s in lifecycle_snaps],
            "underlying_lifecycle_bars": [_row_serialize(b) for b in underlying_bars],
            "lifecycle_metrics": _row_serialize(dict(metrics)) if metrics else {},
            "quality_audit": [_row_serialize(dict(a)) for a in audit],
        })

    return {"generated_at": ts.isoformat(), "source": "thinkorswim_mcp", "records": records}


def get_trade_lifecycle(trade_key: str) -> dict:
    """Get full lifecycle data for a single trade."""
    result = export_trade_lifecycle_batch(trade_keys=[trade_key])
    records = result.get("records", [])
    return records[0] if records else {"error": f"trade_key not found: {trade_key}"}


def data_quality_report(trade_key: str | None = None) -> dict:
    """Return data quality audit rows, optionally filtered to one trade."""
    pg = get_postgres()
    where, params = ("", ())
    if trade_key:
        where = "WHERE trade_key = %s"
        params = (trade_key,)
    rows = pg.fetchall(
        f"SELECT * FROM uoa_data_quality_audit {where} "
        f"ORDER BY created_at DESC LIMIT 500",
        params or None,
    )
    return {
        "count": len(rows),
        "audit_rows": [_row_serialize(dict(r)) for r in rows],
    }
