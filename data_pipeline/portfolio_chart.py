"""Line chart of a mock portfolio's value against SPY."""
import logging

import matplotlib

matplotlib.use("Agg")  # draw to memory; no window (the API runs without a screen)
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import pandas as pd

from .portfolio import BENCHMARK, portfolio_growth, resolve_holdings

logger = logging.getLogger(__name__)

STARTING_VALUE = 10_000
PORTFOLIO_COLOR = "#4C72B0"
BENCHMARK_COLOR = "#7F7F7F"
MAX_TICKERS_SHOWN = 8


def describe_holdings(holdings):
    """Return the tickers as one line, cut after MAX_TICKERS_SHOWN."""
    shown = ", ".join(holdings[:MAX_TICKERS_SHOWN])
    extra = len(holdings) - MAX_TICKERS_SHOWN
    return f"{shown} (+{extra} more)" if extra > 0 else shown


def build_portfolio_chart(prices, stocks, tickers, benchmark=BENCHMARK):
    """Return a matplotlib Figure: $10,000 in the equal-weight portfolio and in the benchmark.

    Raises the same errors as portfolio_summary: ValueError or LookupError.
    """
    holdings = resolve_holdings(stocks, tickers)
    values = portfolio_growth(prices, holdings, benchmark) * STARTING_VALUE
    dates = pd.to_datetime(values.index)
    portfolio_return = values["portfolio"].iloc[-1] / STARTING_VALUE - 1
    benchmark_return = values["benchmark"].iloc[-1] / STARTING_VALUE - 1

    fig, ax = plt.subplots(figsize=(10, 6))
    ax.plot(dates, values["portfolio"], color=PORTFOLIO_COLOR, linewidth=2,
            label=f"Portfolio, equal weight ({len(holdings)} stocks)")
    ax.plot(dates, values["benchmark"], color=BENCHMARK_COLOR, linewidth=1.5,
            linestyle="--", label=benchmark)
    ax.axhline(STARTING_VALUE, color="lightgray", linewidth=0.8, zorder=0)

    fig.suptitle(f"Portfolio {portfolio_return:+.1%} vs {benchmark} {benchmark_return:+.1%}",
                 fontweight="bold")
    ax.set_title(f"{describe_holdings(holdings)} | {values.index[0]} to {values.index[-1]}"
                 " | total return, dividends reinvested", fontsize=9, color="gray")
    ax.set_ylabel(f"Value of ${STARTING_VALUE:,} invested")
    ax.yaxis.set_major_formatter(mticker.StrMethodFormatter("${x:,.0f}"))
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.legend(loc="best")  # keep the legend off the lines
    fig.autofmt_xdate()
    fig.tight_layout()
    logger.debug("Built portfolio chart: holdings=%d days=%d", len(holdings), len(values))
    return fig
