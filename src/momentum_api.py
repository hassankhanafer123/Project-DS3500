"""
GET /momentum: ranks S&P 500 stocks by momentum and slices them into buckets.
Owner: Neel Gupta, branch feature/momentum

Registered in main.py with:

    from src.momentum_api import router as momentum_router
    app.include_router(momentum_router)

Caching follows the rest of the API: 5-minute TTL, cleared when the data changes.
  - Each response is cached under a key made of every query parameter (plus the
    database path), so repeating a query is instant and returns "cached": true.
  - The price matrix read from SQLite is cached too, so new parameter combinations
    skip the database.
  - Every request first checks data/stocks.db's last-modified stamp. A refresh or an
    upload rewrites the file, so the stamp changes and both caches are cleared.
"""
from __future__ import annotations

import logging
import threading
import time

from fastapi import APIRouter, HTTPException, Query

try:  # normal case: imported as src.momentum_api from main.py
    from . import momentum_data
    from .momentum import build_momentum_report
except ImportError:  # fallback if the files sit next to main.py instead of in src/
    import momentum_data
    from momentum import build_momentum_report

logger = logging.getLogger(__name__)
router = APIRouter(tags=["momentum"])

CACHE_TTL_SECONDS = 5 * 60  # same TTL as the rest of the API


class TTLCache:
    """Small thread-safe in-memory cache; each entry expires ttl_seconds after it was stored."""

    def __init__(self, ttl_seconds: float, clock=time.monotonic):
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._entries: dict = {}
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            stored_at, value = entry
            if self._clock() - stored_at >= self.ttl_seconds:
                del self._entries[key]  # expired
                return None
            return value

    def set(self, key, value) -> None:
        with self._lock:
            self._entries[key] = (self._clock(), value)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


response_cache = TTLCache(CACHE_TTL_SECONDS)  # key: (db path, every query parameter) -> response
price_cache = TTLCache(CACHE_TTL_SECONDS)     # key: db path -> price matrix shared by all queries
_seen_versions: dict = {}
_version_lock = threading.Lock()


def clear_momentum_cache() -> None:
    """Empty both caches."""
    response_cache.clear()
    price_cache.clear()


def _clear_if_data_changed(db_path: str) -> None:
    """Clear the caches the first time a new database stamp is seen (after a refresh or upload)."""
    version = momentum_data.data_version(db_path)
    with _version_lock:
        changed = _seen_versions.get(db_path) != version
        _seen_versions[db_path] = version
    if changed:
        clear_momentum_cache()


def _prices(db_path: str):
    prices = price_cache.get(db_path)
    if prices is None:
        prices = momentum_data.load_prices(db_path)
        price_cache.set(db_path, prices)
    return prices


def _with_load_hint(message: str) -> str:
    return f"{message} {momentum_data.LOAD_HINT}" if "history" in message.lower() else message


@router.get("/momentum")
def get_momentum(
    lookback: int = Query(126, ge=5, le=252, description="Trading days of past return to rank on: 21 ≈ 1 month, 63 ≈ 3, 126 ≈ 6, 252 ≈ 12."),
    skip: int = Query(0, ge=0, le=21, description="Latest trading days to leave out (21 with lookback=252 gives the academic 12-1 signal)."),
    buckets: int = Query(5, ge=2, le=10, description="Number of equal-sized buckets: 5 = quintiles, 10 = deciles."),
    top_n: int = Query(10, ge=1, le=50, description="How many leaders and laggards to return."),
    holding: int = Query(63, ge=0, le=126, description="Backtest: form the buckets this many trading days ago and track them since (0 = off)."),
):
    """Rank every stock by momentum, slice the index into buckets, and backtest the buckets."""
    db_path = momentum_data.get_db_path()
    _clear_if_data_changed(db_path)
    key = (db_path, lookback, skip, buckets, top_n, holding)

    cached = response_cache.get(key)
    if cached is not None:
        logger.info("momentum cache hit: %s", key)
        return {**cached, "cached": True}

    try:
        prices = _prices(db_path)
    except momentum_data.PriceDataError as exc:
        logger.error("momentum: price data unavailable: %s", exc)
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    try:
        report = build_momentum_report(
            prices, lookback=lookback, skip=skip, n_buckets=buckets, top_n=top_n, holding=holding
        )
    except ValueError as exc:
        logger.warning("momentum: can't compute %s: %s", key, exc)
        raise HTTPException(status_code=400, detail=_with_load_hint(str(exc))) from exc

    if report["backtest_note"]:
        report["backtest_note"] = _with_load_hint(report["backtest_note"])
    response_cache.set(key, report)
    logger.info("momentum computed and cached: %s", key)
    return {**report, "cached": False}
