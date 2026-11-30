import sqlite3
from pathlib import Path


def get_connection(db_path):
    """Return a fresh connection with rows accessible by column name."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database(db_path):
    """Create the stocks and prices tables if they do not exist."""
    connection = get_connection(db_path)
    try:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS stocks (
                ticker TEXT PRIMARY KEY,
                name TEXT,
                sector TEXT,
                sub_industry TEXT,
                market_cap REAL,
                price REAL,
                trailing_pe REAL,
                forward_pe REAL,
                trailing_eps REAL
            );
            CREATE TABLE IF NOT EXISTS prices (
                ticker TEXT NOT NULL,
                date TEXT NOT NULL,
                close REAL NOT NULL,
                volume INTEGER,
                PRIMARY KEY (ticker, date)
            );
            CREATE INDEX IF NOT EXISTS idx_stocks_sector ON stocks (sector);
            CREATE INDEX IF NOT EXISTS idx_prices_date ON prices (date);
            """
        )
        connection.commit()
    finally:
        connection.close()
