"""
Momentum slicing for S&P 500 stocks (feature 1 in the README).
Owner: Neel Gupta, branch feature/momentum

Questions it answers
  1. Which S&P 500 stocks have the strongest and weakest momentum right now?
  2. How far apart are the momentum winners and losers?
  3. When momentum buckets were formed a few months ago, did the winners keep winning?

Momentum is a stock's total return over a lookback window, optionally skipping the
most recent days:

    momentum = P[t - skip] / P[t - skip - lookback] - 1

The academic "12-1" signal uses lookback = 252 trading days and skip = 21, because
one-month returns tend to reverse.

Every function takes a wide price DataFrame (index = dates, columns = tickers,
values = adjusted close), so all of it can be tested without the API or database.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

MIN_COVERAGE = 0.5  # drop dates where fewer than half the tickers have a price (e.g. a partial download)


# --------------------------------------------------------------------------- cleaning
def clean_prices(prices: pd.DataFrame) -> pd.DataFrame:
    """Sorted unique dates, numeric positive prices, and no near-empty dates.

    pipeline.py has already cleaned the prices table (data_pipeline/stock_cleaning.py
    fills gaps of up to 3 days and removes bad ticks), so this only guards the analysis.
    It never invents prices: a stock missing a price at either end of a window is skipped.
    """
    if prices is None or prices.empty:
        raise ValueError("No price data to analyze.")
    out = prices.copy()
    out.index = pd.to_datetime(out.index)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    out = out.apply(pd.to_numeric, errors="coerce")
    out = out.where(out > 0)  # zero or negative prices are bad data
    return out.loc[out.notna().mean(axis=1) >= MIN_COVERAGE]


# --------------------------------------------------------------------------- momentum
def window_positions(n_rows: int, lookback: int, skip: int = 0) -> tuple[int, int]:
    """Row positions (start, end) of the momentum window, counted back from the last row."""
    if lookback < 1:
        raise ValueError("lookback must be at least 1 trading day.")
    if skip < 0:
        raise ValueError("skip can't be negative.")
    needed = lookback + skip + 1
    if n_rows < needed:
        raise ValueError(
            f"Not enough price history: this lookback needs {needed} trading days "
            f"but only {n_rows} are loaded. Pick a shorter lookback or load more history."
        )
    end = n_rows - 1 - skip
    return end - lookback, end


def compute_momentum(prices: pd.DataFrame, lookback: int, skip: int = 0) -> pd.Series:
    """Return over the window for every ticker, strongest first. Tickers missing either price are dropped."""
    start, end = window_positions(len(prices), lookback, skip)
    momentum = (prices.iloc[end] / prices.iloc[start] - 1).dropna()
    # sort by ticker first so ties come out in a stable, alphabetical order
    return momentum.sort_index().sort_values(ascending=False, kind="stable").rename("momentum")


def assign_buckets(momentum: pd.Series, n_buckets: int) -> pd.Series:
    """Equal-sized buckets by momentum rank: 1 = weakest, n_buckets = strongest."""
    if n_buckets < 2:
        raise ValueError("Use at least 2 buckets.")
    if len(momentum) < n_buckets:
        raise ValueError(f"Only {len(momentum)} stocks have enough data to split into {n_buckets} buckets.")
    ranks = momentum.rank(method="first")  # break ties so every bucket gets the same count
    return (pd.qcut(ranks, q=n_buckets, labels=False) + 1).astype(int).rename("bucket")


def summarize_buckets(momentum: pd.Series, buckets: pd.Series) -> pd.DataFrame:
    """GroupBy bucket: how many stocks and their average, median, min and max momentum."""
    frame = pd.DataFrame({"momentum": momentum, "bucket": buckets})
    return (
        frame.groupby("bucket")["momentum"]
        .agg(count="count", avg_momentum="mean", median_momentum="median",
             min_momentum="min", max_momentum="max")
        .reset_index()
    )


def bucket_paths(prices: pd.DataFrame, buckets: pd.Series) -> pd.DataFrame:
    """Value of $100 split equally across each bucket's stocks on the first row (buy and hold).

    Returns one row per date and one column per bucket.
    """
    tickers = buckets.index
    growth = prices[tickers] / prices[tickers].iloc[0] * 100
    return growth.T.groupby(buckets).mean().T


def run_backtest(prices: pd.DataFrame, lookback: int, skip: int, n_buckets: int, holding: int) -> dict:
    """Form buckets `holding` trading days ago using only prices known then, then track them to today."""
    if holding < 1:
        raise ValueError("holding must be at least 1 trading day.")
    needed = lookback + skip + holding + 1
    if len(prices) < needed:
        raise ValueError(
            f"Not enough history for a {holding}-day backtest with this lookback: "
            f"it needs {needed} trading days and {len(prices)} are loaded."
        )
    formation = len(prices) - 1 - holding
    known_then = prices.iloc[: formation + 1]  # nothing after the formation date, so no look-ahead
    momentum = compute_momentum(known_then, lookback, skip)
    buckets = assign_buckets(momentum, n_buckets)
    paths = bucket_paths(prices.iloc[formation:], buckets)
    total_return = paths.iloc[-1] / 100 - 1
    return {
        "formation_date": prices.index[formation],
        "end_date": prices.index[-1],
        "buckets": buckets,
        "paths": paths,
        "total_return": total_return,
        "spread": float(total_return.loc[n_buckets] - total_return.loc[1]),
    }


# --------------------------------------------------------------------------- report for the API
def bucket_label(bucket: int, n_buckets: int) -> str:
    if bucket == 1:
        return "B1 (weakest)"
    if bucket == n_buckets:
        return f"B{n_buckets} (strongest)"
    return f"B{bucket}"


def build_momentum_report(
    prices: pd.DataFrame,
    lookback: int = 126,
    skip: int = 0,
    n_buckets: int = 5,
    top_n: int = 10,
    holding: int = 63,
) -> dict:
    """Everything GET /momentum returns, as plain JSON-ready Python types."""
    if top_n < 1:
        raise ValueError("top_n must be at least 1.")
    if holding < 0:
        raise ValueError("holding can't be negative.")

    prices = clean_prices(prices)
    start, end = window_positions(len(prices), lookback, skip)
    momentum = compute_momentum(prices, lookback, skip)
    buckets = assign_buckets(momentum, n_buckets)
    summary = summarize_buckets(momentum, buckets)

    ranking = pd.DataFrame({
        "rank": range(1, len(momentum) + 1),
        "ticker": momentum.index,
        "momentum": momentum.to_numpy(),
        "bucket": buckets.loc[momentum.index].to_numpy(),
    })
    k = min(top_n, len(ranking))
    averages = summary.set_index("bucket")["avg_momentum"]

    report = {
        "params": {"lookback": lookback, "skip": skip, "buckets": n_buckets, "top_n": top_n, "holding": holding},
        "as_of": _iso(prices.index[-1]),
        "window_start": _iso(prices.index[start]),
        "window_end": _iso(prices.index[end]),
        "n_stocks": len(ranking),
        "n_excluded": int(prices.shape[1] - len(ranking)),
        "spread": _clean(averages.loc[n_buckets] - averages.loc[1]),
        "buckets": [
            {**_clean_row(row), "label": bucket_label(int(row["bucket"]), n_buckets)}
            for row in summary.to_dict("records")
        ],
        "leaders": _records(ranking.head(k)),
        "laggards": _records(ranking.tail(k).iloc[::-1]),
        "rankings": _records(ranking),
        "backtest": None,
        "backtest_note": "Backtest is off." if holding == 0 else None,
    }

    if holding > 0:
        try:
            bt = run_backtest(prices, lookback, skip, n_buckets, holding)
        except ValueError as exc:  # not enough history for the backtest: still return the ranking
            report["backtest_note"] = str(exc)
        else:
            report["backtest"] = {
                "formation_date": _iso(bt["formation_date"]),
                "end_date": _iso(bt["end_date"]),
                "holding": holding,
                "spread": _clean(bt["spread"]),
                "total_return": [
                    {"bucket": int(b), "label": bucket_label(int(b), n_buckets), "total_return": _clean(r)}
                    for b, r in bt["total_return"].items()
                ],
                "paths": [
                    {"date": _iso(day), "bucket": int(b), "value": _clean(value, 2)}
                    for b in bt["paths"].columns
                    for day, value in bt["paths"][b].items()
                ],
            }
    return report


# --------------------------------------------------------------------------- JSON helpers
def _iso(timestamp) -> str:
    return pd.Timestamp(timestamp).date().isoformat()


def _clean(value, digits: int = 6):
    """numpy/pandas scalars to plain Python; NaN and infinity to None (JSON can't hold NaN)."""
    if value is None:
        return None
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        value = float(value)
        return round(value, digits) if math.isfinite(value) else None
    return value


def _clean_row(row: dict) -> dict:
    return {key: _clean(value) for key, value in row.items()}


def _records(frame: pd.DataFrame) -> list[dict]:
    return [_clean_row(row) for row in frame.to_dict("records")]
