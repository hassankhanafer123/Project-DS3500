"""
Reads daily prices for the momentum feature from data/stocks.db.
Owner: Neel Gupta, branch feature/momentum

Uses the `prices` table that pipeline.py fills (ticker, date, close, volume),
where close is split- and dividend-adjusted.
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

from data_pipeline.portfolio import BENCHMARK

_HERE = Path(__file__).resolve().parent
REPO_ROOT = _HERE.parent if _HERE.name == "src" else _HERE
DEFAULT_DB_PATH = str(REPO_ROOT / "data" / "stocks.db")  # the STOCKS_DB_PATH environment variable overrides this
# SPY is stored in prices as the portfolio benchmark; it is an ETF, not an S&P 500 stock, so it is never ranked
PRICE_QUERY = "SELECT ticker, date, close FROM prices WHERE ticker != ?"
LOAD_HINT = "Run `python pipeline.py -p 2y` to download two years of prices."

_READ_ERRORS = (sqlite3.Error, getattr(pd.errors, "DatabaseError", sqlite3.Error), KeyError, ValueError)


class PriceDataError(RuntimeError):
    """The price data is missing or can't be read."""


def get_db_path() -> str:
    return os.getenv("STOCKS_DB_PATH", DEFAULT_DB_PATH)


def data_version(db_path: str) -> tuple:
    """A stamp that changes whenever the database file is written, e.g. by a refresh or an upload."""
    stamp = []
    for path in (Path(db_path), Path(f"{db_path}-wal")):  # -wal only exists if SQLite runs in WAL mode
        try:
            info = path.stat()
            stamp += [info.st_mtime_ns, info.st_size]
        except OSError:
            stamp += [None, None]
    return tuple(stamp)


def load_prices(db_path: str | None = None) -> pd.DataFrame:
    """Wide price matrix: index = dates, columns = tickers, values = adjusted close."""
    db_path = db_path or get_db_path()
    if not Path(db_path).is_file():
        raise PriceDataError(f"No database at {db_path}. {LOAD_HINT}")
    try:
        with closing(sqlite3.connect(db_path)) as conn:
            rows = pd.read_sql_query(PRICE_QUERY, conn, params=(BENCHMARK,))
        rows["date"] = _to_dates(rows["date"])
        prices = rows.pivot_table(index="date", columns="ticker", values="close", aggfunc="last")
    except _READ_ERRORS as exc:
        raise PriceDataError(f"Couldn't read the prices table ({exc}). {LOAD_HINT}") from exc
    prices = prices[prices.index.notna()]
    if prices.empty:
        raise PriceDataError(f"The prices table is empty. {LOAD_HINT}")
    return prices.sort_index()


def _to_dates(values) -> pd.DatetimeIndex:
    """Parse stored dates, with or without time zones, to plain calendar dates."""
    parsed = pd.to_datetime(pd.Series(values), utc=True, errors="coerce")
    return pd.DatetimeIndex(parsed).tz_localize(None).normalize()
