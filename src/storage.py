import logging
import sqlite3

import pandas as pd

from data_pipeline.stock_cleaning import PRICE_COLUMNS, STOCK_COLUMNS
from data_pipeline.yahoo import to_yahoo_symbol

from .database import get_connection, initialize_database

logger = logging.getLogger(__name__)


def to_rows(df, columns):
    """Return DataFrame rows as tuples with NaN converted to None for SQLite."""
    values = df[columns].astype(object)
    values = values.where(pd.notna(values), None)
    return list(values.itertuples(index=False, name=None))


class StockStorage:
    def __init__(self, db_path="data/stocks.db"):
        self.db_path = db_path
        initialize_database(self.db_path)

    def _write(self, table, columns, df):
        """Insert or replace rows in one transaction."""
        rows = to_rows(df, columns)
        placeholders = ", ".join("?" for _ in columns)
        connection = get_connection(self.db_path)
        try:
            connection.executemany(
                f"INSERT OR REPLACE INTO {table} ({', '.join(columns)}) VALUES ({placeholders})",
                rows,
            )
            connection.commit()
            logger.debug("Stored %s in SQLite: rows=%d", table, len(rows))
        except sqlite3.Error:
            connection.rollback()
            logger.error("Failed to store %s; rolled back", table)
            raise
        finally:
            connection.close()
        return len(rows)

    def _read(self, sql, params, columns):
        """Run a SELECT and return the rows as a DataFrame."""
        connection = get_connection(self.db_path)
        try:
            rows = connection.execute(sql, params).fetchall()
            return pd.DataFrame([tuple(row) for row in rows], columns=columns)
        finally:
            connection.close()

    def save_stocks(self, df):
        """Insert or update fundamentals rows, keyed by ticker."""
        return self._write("stocks", STOCK_COLUMNS, df)

    def save_prices(self, df):
        """Insert or update daily price rows, keyed by (ticker, date)."""
        return self._write("prices", PRICE_COLUMNS, df)

    def clear(self):
        """Delete all stored stocks and prices."""
        connection = get_connection(self.db_path)
        try:
            connection.execute("DELETE FROM stocks")
            connection.execute("DELETE FROM prices")
            connection.commit()
        finally:
            connection.close()

    def get_stocks(self, sector=None, limit=None):
        """Return fundamentals ordered by ticker, optionally for one sector."""
        sql = f"SELECT {', '.join(STOCK_COLUMNS)} FROM stocks"
        params = []
        if sector is not None:
            sql += " WHERE sector = ?"
            params.append(sector)
        sql += " ORDER BY ticker"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        return self._read(sql, params, STOCK_COLUMNS)

    def get_stock(self, ticker):
        """Return one stock's fundamentals as a dict, or None."""
        df = self._read(f"SELECT {', '.join(STOCK_COLUMNS)} FROM stocks WHERE ticker = ?",
                        [to_yahoo_symbol(ticker)], STOCK_COLUMNS)
        return None if df.empty else df.iloc[0].to_dict()

    def get_prices(self, tickers=None, start=None, end=None):
        """Return prices ordered by ticker and date, filtered by tickers and date range."""
        sql = f"SELECT {', '.join(PRICE_COLUMNS)} FROM prices WHERE 1 = 1"
        params = []
        if tickers:
            sql += f" AND ticker IN ({', '.join('?' for _ in tickers)})"
            params.extend(to_yahoo_symbol(t) for t in tickers)
        if start is not None:
            sql += " AND date >= ?"
            params.append(str(start))
        if end is not None:
            sql += " AND date <= ?"
            params.append(str(end))
        sql += " ORDER BY ticker, date"
        return self._read(sql, params, PRICE_COLUMNS)

    def get_sectors(self):
        """Return each sector with its number of stored stocks."""
        return self._read(
            "SELECT sector, COUNT(*) AS stocks FROM stocks "
            "WHERE sector IS NOT NULL GROUP BY sector ORDER BY sector",
            [], ["sector", "stocks"])

    def count_stocks(self):
        """Return the number of stored stocks."""
        return int(self._read("SELECT COUNT(*) FROM stocks", [], ["n"])["n"].iloc[0])

    def count_prices(self):
        """Return the number of stored price rows."""
        return int(self._read("SELECT COUNT(*) FROM prices", [], ["n"])["n"].iloc[0])
