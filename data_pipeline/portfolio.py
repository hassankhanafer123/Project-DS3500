"""Mock portfolio: an equal-weight, buy-and-hold basket of S&P 500 stocks vs SPY.

Each holding gets the same dollar amount on the first date that every holding
and the benchmark have a price. The shares are then held with no rebalancing,
so weights drift as prices move. Stored closes are split- and dividend-adjusted,
so every return here is a total return. The benchmark is adjusted SPY for the
same reason: ^GSPC is a price index that leaves out dividends.
"""
import logging

import numpy as np
import pandas as pd

from .yahoo import to_yahoo_symbol

logger = logging.getLogger(__name__)

BENCHMARK = "SPY"
TRADING_DAYS = 252  # trading days per year, used to annualize daily volatility
MIN_DAYS = 3        # three closes give two daily returns, the minimum for a volatility


def resolve_holdings(stocks, tickers):
    """Return the tickers in Yahoo format, without duplicates, in the order given.

    Raises ValueError if no ticker is given, LookupError if any is not a stored stock.
    """
    holdings = list(dict.fromkeys(to_yahoo_symbol(t) for t in tickers if str(t).strip()))
    if not holdings:
        logger.error("Portfolio has no tickers")
        raise ValueError("A portfolio needs at least one ticker.")

    stored = set(stocks["ticker"])
    unknown = [t for t in holdings if t not in stored]
    if unknown:
        logger.error("Portfolio tickers not found: %s", unknown)
        raise LookupError(f"Tickers not found: {unknown}")
    return holdings


def aligned_closes(prices, holdings, benchmark=BENCHMARK):
    """Return closes by date, one column per holding plus the benchmark.

    The table starts on the first date every column has a price. A missing day
    later on keeps the last close, so a holding is valued at its last known price.
    """
    columns = list(dict.fromkeys([*holdings, benchmark]))
    wide = (prices[prices["ticker"].isin(columns)]
            .pivot(index="date", columns="ticker", values="close")
            .sort_index())

    if benchmark not in wide.columns:
        logger.error("No stored prices for benchmark %s", benchmark)
        raise LookupError(f"No stored prices for benchmark {benchmark} in this date range. "
                          "A refresh loads it if it was never stored.")
    missing = [t for t in holdings if t not in wide.columns]
    if missing:
        logger.error("No stored prices for: %s", missing)
        raise LookupError(f"No stored prices for: {missing}")

    closes = wide[columns].ffill().dropna()
    if len(closes) < MIN_DAYS:
        logger.error("Only %d trading days with a price for every column", len(closes))
        raise ValueError(f"Need at least {MIN_DAYS} trading days where every holding and "
                         f"{benchmark} have a price; found {len(closes)}.")
    return closes


def portfolio_growth(prices, holdings, benchmark=BENCHMARK):
    """Return the value of $1 invested on the first date, by date, for the portfolio and the benchmark.

    Equal dollars go into each holding on day one and are then held, so the
    portfolio's value is the average of its holdings' growth. That is not the
    same as rebalancing back to equal weights every day.
    """
    closes = aligned_closes(prices, holdings, benchmark)
    growth = closes / closes.iloc[0]
    return pd.DataFrame({"portfolio": growth[holdings].mean(axis=1),
                         "benchmark": growth[benchmark]})


def total_return(values):
    """Return the change from the first value to the last, as a fraction."""
    return float(values.iloc[-1] / values.iloc[0] - 1)


def annualized_volatility(values):
    """Return the standard deviation of daily returns, scaled to a year."""
    return float(values.pct_change().std() * np.sqrt(TRADING_DAYS))


def max_drawdown(values):
    """Return the largest fall from a running peak, as a negative fraction (0.0 if it never fell)."""
    return float((values / values.cummax() - 1).min())


def pct(fraction):
    """Convert a fraction to a percent rounded to 2 decimals."""
    return round(float(fraction) * 100, 2)


def missing_to_none(value):
    """Return None for a missing value (NaN or None), otherwise the value."""
    return None if pd.isna(value) else value


def portfolio_summary(prices, stocks, tickers, benchmark=BENCHMARK):
    """Return the portfolio's performance against the benchmark and each holding's part in it.

    prices: daily closes (ticker, date, close) for the holdings and the benchmark.
    stocks: stored fundamentals, used to check tickers and to add names and sectors.
    Holdings are listed by contribution, largest first.
    """
    holdings = resolve_holdings(stocks, tickers)
    closes = aligned_closes(prices, holdings, benchmark)
    growth = closes / closes.iloc[0]
    portfolio = growth[holdings].mean(axis=1)
    bench = growth[benchmark]

    start_weight = 1 / len(holdings)
    end_value = growth[holdings].iloc[-1]  # what each holding's $1 is worth at the end
    info = stocks.drop_duplicates("ticker").set_index("ticker")
    rows = []
    for ticker in holdings:
        holding_return = end_value[ticker] - 1
        rows.append({
            "ticker": ticker,
            "name": missing_to_none(info.at[ticker, "name"]),
            "sector": missing_to_none(info.at[ticker, "sector"]),
            "start_weight_pct": pct(start_weight),
            "end_weight_pct": pct(end_value[ticker] / end_value.sum()),
            "return_pct": pct(holding_return),
            # day-one weight x the holding's return; these add up to the portfolio's return
            "contribution_pct": pct(start_weight * holding_return),
        })
    rows.sort(key=lambda row: (-row["contribution_pct"], row["ticker"]))

    portfolio_return = total_return(portfolio)
    benchmark_return = total_return(bench)
    summary = {
        "benchmark": benchmark,
        "start_date": str(closes.index[0]),
        "end_date": str(closes.index[-1]),
        "trading_days": len(closes),
        "total_return_pct": pct(portfolio_return),
        "benchmark_return_pct": pct(benchmark_return),
        # in percentage points: + means the portfolio beat the benchmark
        "excess_return_pct": pct(portfolio_return - benchmark_return),
        "volatility_pct": pct(annualized_volatility(portfolio)),
        "benchmark_volatility_pct": pct(annualized_volatility(bench)),
        "max_drawdown_pct": pct(max_drawdown(portfolio)),
        "benchmark_max_drawdown_pct": pct(max_drawdown(bench)),
        "holdings": rows,
    }
    logger.debug("Portfolio: holdings=%s %s to %s return=%s%% %s=%s%%",
                 holdings, summary["start_date"], summary["end_date"],
                 summary["total_return_pct"], benchmark, summary["benchmark_return_pct"])
    return summary
