"""Pull S&P 500 data from Yahoo Finance, clean it, and store it in SQLite.

Usage:
    python pipeline.py                         # full S&P 500, 1 year of prices
    python pipeline.py -t AAPL MSFT -p 6mo     # a few tickers
    python pipeline.py -o output/ -v           # also write the cleaned CSVs
"""
import argparse
import logging
import sys
from pathlib import Path

from data_pipeline import (
    clean_fundamentals,
    clean_prices,
    fetch_fundamentals,
    fetch_prices,
    get_sp500_constituents,
    save_data,
    setup_logging,
    BENCHMARK,
)
from data_pipeline.yahoo import to_yahoo_symbol
from src.storage import StockStorage

logger = logging.getLogger(__name__)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Fetch and clean S&P 500 data from Yahoo Finance.")
    parser.add_argument("--tickers", "-t", nargs="+", help="Tickers to pull (default: all S&P 500).")
    parser.add_argument("--period", "-p", default="1y", help="Price history period (default: 1y).")
    parser.add_argument("--db", default="data/stocks.db", help="SQLite database path.")
    parser.add_argument("--output", "-o", help="Folder to also write stocks.csv and prices.csv.")
    parser.add_argument("--verbose", "-v", action="store_true", help="Show DEBUG logs.")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    setup_logging(args.verbose)
    try:
        constituents = get_sp500_constituents()
    except Exception as error:
        if not args.tickers:
            logger.error("Could not load the S&P 500 list: %s", error)
            return 1
        constituents = None
    tickers = args.tickers or constituents["ticker"].tolist()
    tickers = [to_yahoo_symbol(t) for t in tickers]

    stocks, stocks_report = clean_fundamentals(fetch_fundamentals(tickers, constituents))
    prices, prices_report = clean_prices(
        fetch_prices(list(dict.fromkeys([*tickers, BENCHMARK])), period=args.period))
    if stocks.empty and prices.empty:
        logger.error("Yahoo Finance returned no data.")
        return 1

    storage = StockStorage(args.db)
    storage.save_stocks(stocks)
    storage.save_prices(prices)
    logger.info("Fundamentals cleaning: %s", stocks_report)
    logger.info("Prices cleaning: %s", prices_report)
    logger.info("Stored %d stocks and %d price rows in %s",
                storage.count_stocks(), storage.count_prices(), args.db)

    if args.output:
        save_data(stocks, Path(args.output) / "stocks.csv")
        save_data(prices, Path(args.output) / "prices.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
