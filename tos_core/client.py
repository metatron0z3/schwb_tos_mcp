"""Rate-limited Schwab REST wrapper.

All outbound Schwab calls go through RateLimitedClient, which enforces a
token-bucket at 110 req/min (safely below the 120/min hard limit) and
retries on HTTP 429 with a 60-second backoff.

Usage:
    from tos_core.client import get_rate_limited_client
    client = get_rate_limited_client()
    resp = client.call(lambda c: c.get_quotes(["SPY", "AAPL"]))
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import TypeVar

import httpx
import schwab

from tos_core.auth import get_client

_T = TypeVar("_T")

_MAX_RATE = 110.0      # tokens per minute
_BURST = 10            # short burst allowed
_429_BACKOFF = 62.0    # seconds to wait after a 429


class _TokenBucket:
    """Thread-safe token bucket for rate-limiting synchronous calls."""

    def __init__(self, rate_per_minute: float, burst: int) -> None:
        self._rate = rate_per_minute / 60.0  # tokens per second
        self._burst = burst
        self._tokens = float(burst)
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def acquire(self) -> None:
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last
            self._tokens = min(self._burst, self._tokens + elapsed * self._rate)
            self._last = now
            if self._tokens < 1:
                wait = (1 - self._tokens) / self._rate
                time.sleep(wait)
                self._tokens = 0.0
            else:
                self._tokens -= 1.0


class RateLimitedClient:
    """Wraps a schwab-py client with rate-limiting and 429 retry logic."""

    def __init__(self) -> None:
        self._client: schwab.client.Client | None = None
        self._bucket = _TokenBucket(_MAX_RATE, _BURST)
        self._lock = threading.Lock()

    def _get_client(self) -> schwab.client.Client:
        with self._lock:
            if self._client is None:
                self._client = get_client()
        return self._client

    def call(self, fn: Callable[[schwab.client.Client], httpx.Response]) -> httpx.Response:
        """Execute fn(client) with rate-limiting and 429 retry."""
        self._bucket.acquire()
        client = self._get_client()
        resp = fn(client)
        if resp.status_code == 429:
            time.sleep(_429_BACKOFF)
            self._bucket.acquire()
            resp = fn(client)
        resp.raise_for_status()
        return resp


# Module-level singleton — one bucket shared across all callers in this process
_client_instance: RateLimitedClient | None = None
_instance_lock = threading.Lock()


def get_rate_limited_client() -> RateLimitedClient:
    global _client_instance
    with _instance_lock:
        if _client_instance is None:
            _client_instance = RateLimitedClient()
    return _client_instance
