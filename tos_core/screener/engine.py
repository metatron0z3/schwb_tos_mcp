"""Scan execution engine.

Fans out quote/chain/analytics calls across a universe, evaluates filters
in parallel (thread pool, respecting the shared rate-limit bucket), and
returns ranked results.
"""
from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from tos_core.analytics import iv_rank as compute_iv_rank, iv_percentile as compute_iv_pct
from tos_core.chains import fetch_quotes, fetch_option_chain
from tos_core.screener.specs import ScanSpec, BUILTIN_SCANS

_SCAN_DIR = Path(os.environ.get("TOS_SCAN_DIR", Path.home() / ".tos" / "scans"))


def _ensure_scan_dir() -> Path:
    _SCAN_DIR.mkdir(parents=True, exist_ok=True)
    return _SCAN_DIR


def _compute_ticker_metrics(symbol: str) -> dict:
    """Compute all filterable metrics for one ticker. Runs in a thread."""
    metrics: dict = {"symbol": symbol}
    try:
        ivr = compute_iv_rank(symbol)
        metrics["iv_rank"] = ivr["iv_rank"]
        metrics["atm_iv"] = ivr["current_iv"]
        metrics["underlying_price"] = ivr["underlying_price"]
        ivp = compute_iv_pct(symbol)
        metrics["iv_percentile"] = ivp["iv_percentile"]
    except Exception as e:
        metrics["_error"] = str(e)
    return metrics


def run_scan(scan_name: str) -> dict:
    """Execute a named scan and return ranked results.

    Looks up user-saved scans first, then built-in templates.
    """
    spec = _load_spec(scan_name)
    if spec is None:
        raise ValueError(
            f"Scan '{scan_name}' not found. "
            f"Available: {list_scans()}"
        )

    # Fan out metric computation across the universe (bounded thread pool)
    workers = min(len(spec.universe), 8)
    all_metrics: list[dict] = []

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_compute_ticker_metrics, sym): sym for sym in spec.universe}
        for future in as_completed(futures):
            result = future.result()
            if "_error" not in result:
                all_metrics.append(result)

    # Apply filters
    matched = []
    for metrics in all_metrics:
        if _passes_filters(metrics, spec):
            matched.append(metrics)

    # Sort
    if spec.sort_by and matched:
        matched.sort(
            key=lambda m: m.get(spec.sort_by, 0.0),
            reverse=(spec.sort_dir == "desc"),
        )

    return {
        "scan": scan_name,
        "universe_size": len(spec.universe),
        "matched": matched[: spec.limit],
        "match_count": len(matched),
    }


def _passes_filters(metrics: dict, spec: ScanSpec) -> bool:
    for f in spec.filters:
        val = metrics.get(f.field)
        if val is None:
            return False
        if not f.matches(float(val)):
            return False
    return True


def list_scans() -> list[str]:
    """Return names of all available scans (built-in + user-saved)."""
    names = list(BUILTIN_SCANS.keys())
    scan_dir = _ensure_scan_dir()
    for p in scan_dir.glob("*.json"):
        names.append(p.stem)
    return sorted(set(names))


def save_scan(spec: ScanSpec) -> str:
    """Save a scan spec to disk. Returns the path."""
    scan_dir = _ensure_scan_dir()
    path = scan_dir / f"{spec.name}.json"
    path.write_text(spec.to_json())
    return str(path)


def _load_spec(name: str) -> ScanSpec | None:
    scan_dir = _ensure_scan_dir()
    user_path = scan_dir / f"{name}.json"
    if user_path.exists():
        return ScanSpec.from_file(user_path)
    return BUILTIN_SCANS.get(name)
