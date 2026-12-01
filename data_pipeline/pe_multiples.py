"""P/E multiples: filter and compare stocks by price-to-earnings ratio.

P/E = share price / earnings per share (EPS) over the last 12 months. It is the
price paid for $1 of yearly earnings, so a lower P/E means a cheaper stock
relative to its profits. A company with zero or negative earnings has no
meaningful P/E and is left out.
"""
import logging

import pandas as pd

from .yahoo import to_yahoo_symbol

logger = logging.getLogger(__name__)

PE = "trailing_pe"
INDEX_NAME = "S&P 500"


def with_pe(stocks):
    """Return only stocks that have a P/E (unprofitable companies have none)."""
    usable = stocks.dropna(subset=[PE])
    logger.debug("Stocks with a P/E: %d of %d", len(usable), len(stocks))
    return usable


def filter_by_pe(stocks, min_pe=None, max_pe=None, sector=None):
    """Return stocks whose P/E is in [min_pe, max_pe], optionally in one sector, cheapest first."""
    if min_pe is not None and max_pe is not None and min_pe > max_pe:
        logger.error("min_pe %s is greater than max_pe %s", min_pe, max_pe)
        raise ValueError("min_pe must be less than or equal to max_pe")

    df = with_pe(stocks)
    if sector is not None:
        df = df[df["sector"] == sector]
    if min_pe is not None:
        df = df[df[PE] >= min_pe]
    if max_pe is not None:
        df = df[df[PE] <= max_pe]
    df = df.sort_values([PE, "ticker"]).reset_index(drop=True)
    logger.debug("Filtered by P/E: sector=%s min=%s max=%s -> %d rows",
                 sector, min_pe, max_pe, len(df))
    return df


def sector_pe_summary(stocks):
    """Return the median P/E per sector (cheapest first), plus one row for the whole index."""
    df = with_pe(stocks)
    summary = (df.groupby("sector")[PE]
                 .agg(stocks="count", median_pe="median")
                 .reset_index()
                 .sort_values("median_pe"))
    index_row = pd.DataFrame([{"sector": INDEX_NAME, "stocks": len(df),
                               "median_pe": df[PE].median()}])
    summary = pd.concat([summary, index_row], ignore_index=True)
    return summary.round(2)


def compare_stock(stocks, ticker):
    """Return a stock's P/E next to its sector's median P/E and how far above/below it is.

    Raises LookupError if the ticker is not stored, ValueError if it has no P/E.
    """
    ticker = to_yahoo_symbol(ticker)
    match = stocks[stocks["ticker"] == ticker]
    if match.empty:
        logger.error("Ticker not found: %s", ticker)
        raise LookupError(f"Ticker not found: {ticker}")

    stock = match.iloc[0]
    if pd.isna(stock[PE]):
        logger.warning("No P/E for ticker=%s", ticker)
        raise ValueError(f"{ticker} has no usable P/E "
                         "(earnings are zero, negative, or unreported, or P/E is above 1000)")

    usable = with_pe(stocks)
    pe = float(stock[PE])
    sector_median = float(usable.loc[usable["sector"] == stock["sector"], PE].median())
    return {
        "ticker": ticker,
        "name": stock["name"],
        "sector": stock["sector"],
        "pe": round(pe, 2),
        "sector_median_pe": round(sector_median, 2),
        # + means more expensive than the typical stock in its sector, - means cheaper
        "premium_vs_sector_pct": round((pe / sector_median - 1) * 100, 2),
    }


def sector_bargains(stocks, top=5, sector=None):
    """Return the top stocks furthest below their sector's median P/E, per sector.

    A P/E of 15 is cheap for tech but expensive for energy, so each stock is
    measured against its own sector. Raises LookupError for an unknown sector.
    """
    df = with_pe(stocks).copy()
    if sector is not None and sector not in set(df["sector"]):
        logger.error("Sector not found: %s", sector)
        raise LookupError(f"Sector not found: {sector}")

    df["sector_median_pe"] = df.groupby("sector")[PE].transform("median")
    df["premium_vs_sector_pct"] = (df[PE] / df["sector_median_pe"] - 1) * 100
    df = df[df["premium_vs_sector_pct"] < 0]
    if sector is not None:
        df = df[df["sector"] == sector]

    df = (df.sort_values(["sector", "premium_vs_sector_pct"])
            .groupby("sector")
            .head(top)
            .rename(columns={PE: "pe"}))
    logger.debug("Sector bargains: sector=%s top=%d -> %d rows", sector, top, len(df))
    return df[["sector", "sector_median_pe", "ticker", "name", "pe",
               "premium_vs_sector_pct"]].round(2).reset_index(drop=True)
