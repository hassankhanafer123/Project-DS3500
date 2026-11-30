import logging

import numpy as np
import pandas as pd

from .data_validator import validate_dataframe

logger = logging.getLogger(__name__)

STOCK_COLUMNS = ["ticker", "name", "sector", "sub_industry", "market_cap",
                 "price", "trailing_pe", "forward_pe", "trailing_eps"]
STOCK_NUMERIC = ["market_cap", "price", "trailing_pe", "forward_pe", "trailing_eps"]
PRICE_COLUMNS = ["ticker", "date", "close", "volume"]
PRICE_NUMERIC = ["close", "volume"]

# Yahoo format: 1-5 letters, optional share class (BRK-B, BF-B).
TICKER_PATTERN = r"^[A-Z]{1,5}(-[A-Z])?$"


def clean_tickers(df):
    """Normalize tickers to Yahoo format and drop rows whose ticker is invalid."""
    df = df.copy()
    df["ticker"] = df["ticker"].astype("string").str.strip().str.upper().str.replace(".", "-")
    valid = df["ticker"].str.fullmatch(TICKER_PATTERN).fillna(False).astype(bool)
    if (~valid).any():
        logger.warning("Dropped %d rows with bad tickers: %s",
                       (~valid).sum(), df.loc[~valid, "ticker"].tolist())
    return df[valid]


def clean_fundamentals(df, max_pe=1000):
    """Clean the stocks table and return (clean_df, report).

    P/E is only meaningful for profitable companies, so a P/E that is zero,
    negative, or above max_pe becomes missing; the stock itself is kept.
    """
    rows_before = len(df)
    df = validate_dataframe(df, ["ticker"] + STOCK_NUMERIC, STOCK_NUMERIC)
    invalid_numeric = rows_before - len(df)
    df = clean_tickers(df)
    bad_tickers = rows_before - invalid_numeric - len(df)

    before_dedup = len(df)
    df = df.drop_duplicates(subset="ticker", keep="first")
    duplicates = before_dedup - len(df)

    pe_nulled = 0
    for col in ("trailing_pe", "forward_pe"):
        bad = (df[col] <= 0) | (df[col] > max_pe)
        pe_nulled += int(bad.sum())
        df.loc[bad, col] = np.nan
    for col in ("market_cap", "price"):
        df.loc[df[col] <= 0, col] = np.nan

    for col in STOCK_COLUMNS:
        if col not in df.columns:
            df[col] = None
    df = df[STOCK_COLUMNS].sort_values("ticker").reset_index(drop=True)
    report = {
        "rows_before": rows_before,
        "rows_after": len(df),
        "invalid_numeric_removed": invalid_numeric,
        "bad_tickers_removed": bad_tickers,
        "duplicates_removed": duplicates,
        "pe_values_nulled": pe_nulled,
    }
    logger.debug("Cleaned fundamentals: %s", report)
    return df, report


def flag_price_spikes(df, max_move):
    """Mark one-day spikes: a move above max_move that reverses the next day."""
    returns = df.groupby("ticker")["close"].pct_change()
    next_returns = returns.groupby(df["ticker"]).shift(-1)
    return (returns.abs() > max_move) & (next_returns.abs() > max_move) & (
        np.sign(returns) != np.sign(next_returns))


def clean_prices(df, max_fill_days=3, max_daily_move=0.5):
    """Clean the daily prices table and return (clean_df, report).

    Short gaps (up to max_fill_days trading days) are forward-filled per ticker,
    longer gaps are dropped, and single-day data spikes are removed.
    """
    rows_before = len(df)
    df = validate_dataframe(df, PRICE_COLUMNS, PRICE_NUMERIC)
    invalid_numeric = rows_before - len(df)
    df = clean_tickers(df)
    bad_tickers = rows_before - invalid_numeric - len(df)

    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    bad_dates = int(df["date"].isna().sum())
    df = df.dropna(subset=["date"])

    before_dedup = len(df)
    df = df.drop_duplicates(subset=["ticker", "date"], keep="last")
    duplicates = before_dedup - len(df)

    df = df.sort_values(["ticker", "date"]).reset_index(drop=True)
    df.loc[df["close"] <= 0, "close"] = np.nan
    missing_before = int(df["close"].isna().sum())
    df["close"] = df.groupby("ticker")["close"].ffill(limit=max_fill_days)
    filled = missing_before - int(df["close"].isna().sum())
    unfillable = int(df["close"].isna().sum())
    df = df.dropna(subset=["close"]).reset_index(drop=True)

    spikes = flag_price_spikes(df, max_daily_move)
    df = df[~spikes].reset_index(drop=True)

    df["volume"] = df["volume"].fillna(0).astype("int64")
    df["date"] = df["date"].dt.strftime("%Y-%m-%d")
    report = {
        "rows_before": rows_before,
        "rows_after": len(df),
        "invalid_numeric_removed": invalid_numeric,
        "bad_tickers_removed": bad_tickers,
        "bad_dates_removed": bad_dates,
        "duplicates_removed": duplicates,
        "missing_prices_filled": filled,
        "missing_prices_removed": unfillable,
        "spikes_removed": int(spikes.sum()),
    }
    logger.debug("Cleaned prices: %s", report)
    return df[PRICE_COLUMNS], report
