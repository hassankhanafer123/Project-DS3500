import numpy as np
import pandas as pd
import pytest

from data_pipeline import clean_fundamentals, clean_prices, clean_tickers


def test_tickers_are_normalized_to_yahoo_format():
    df = pd.DataFrame({"ticker": ["brk.b", " aapl ", "BF.B", "MSFT"]})
    assert clean_tickers(df)["ticker"].tolist() == ["BRK-B", "AAPL", "BF-B", "MSFT"]


def test_bad_tickers_are_dropped():
    df = pd.DataFrame({"ticker": ["AAPL", "123", "TOOLONG", "", None, "AB-CD", "MSFT"]})
    assert clean_tickers(df)["ticker"].tolist() == ["AAPL", "MSFT"]


def test_real_fundamentals_pass_through_unchanged(stocks_df):
    clean, report = clean_fundamentals(stocks_df)
    assert len(clean) == len(stocks_df) == 12
    assert report["rows_after"] == 12
    # Intel has negative EPS, so Yahoo gives no trailing P/E: the stock stays, P/E is missing
    intel = clean.set_index("ticker").loc["INTC"]
    assert np.isnan(intel["trailing_pe"])
    assert intel["trailing_eps"] < 0


def test_fundamentals_cleaning_handles_dirty_rows(stocks_df):
    dirty = pd.concat([
        stocks_df,
        stocks_df[stocks_df["ticker"] == "AAPL"],                      # duplicate ticker
        pd.DataFrame([{"ticker": "BAD$", "market_cap": 1.0}]),         # bad ticker
        pd.DataFrame([{"ticker": "ZZZ", "market_cap": "n/a"}]),        # non-numeric value
    ], ignore_index=True)
    dirty.loc[dirty["ticker"] == "JPM", "trailing_pe"] = -5.0          # negative P/E
    dirty.loc[dirty["ticker"] == "XOM", "forward_pe"] = 5000.0         # absurd P/E

    clean, report = clean_fundamentals(dirty)
    by_ticker = clean.set_index("ticker")
    assert sorted(clean["ticker"]) == sorted(stocks_df["ticker"])
    assert report["duplicates_removed"] == 1
    assert report["bad_tickers_removed"] == 1
    assert report["invalid_numeric_removed"] == 1
    assert report["pe_values_nulled"] == 2
    assert np.isnan(by_ticker.loc["JPM", "trailing_pe"])
    assert np.isnan(by_ticker.loc["XOM", "forward_pe"])
    assert by_ticker.loc["XOM", "trailing_pe"] == pytest.approx(16.395939)


def test_fundamentals_missing_column_raises(stocks_df):
    with pytest.raises(ValueError, match="trailing_pe"):
        clean_fundamentals(stocks_df.drop(columns="trailing_pe"))


def test_real_prices_pass_through_unchanged(prices_df):
    clean, report = clean_prices(prices_df)
    assert report["rows_after"] == len(prices_df) == 240
    assert clean["ticker"].nunique() == 12
    assert clean.groupby("ticker").size().eq(20).all()


def one_ticker(prices_df, ticker="AAPL"):
    return prices_df[prices_df["ticker"] == ticker].reset_index(drop=True)


def test_short_price_gaps_are_filled(prices_df):
    aapl = one_ticker(prices_df)
    aapl.loc[[5, 6], "close"] = np.nan
    clean, report = clean_prices(aapl)
    assert report["missing_prices_filled"] == 2
    assert len(clean) == 20
    assert clean.loc[6, "close"] == aapl.loc[4, "close"]


def test_long_price_gaps_are_dropped_not_invented(prices_df):
    aapl = one_ticker(prices_df)
    aapl.loc[5:9, "close"] = np.nan                                     # 5-day gap
    clean, report = clean_prices(aapl, max_fill_days=3)
    assert report["missing_prices_filled"] == 3
    assert report["missing_prices_removed"] == 2
    assert len(clean) == 18


def test_one_day_spike_is_removed_but_real_drop_is_kept(prices_df):
    aapl = one_ticker(prices_df)
    msft = one_ticker(prices_df, "MSFT")
    aapl.loc[10, "close"] *= 3                                          # bad tick: up 200%, back next day
    msft.loc[15:, "close"] *= 0.4                                       # real crash: -60% and stays down
    clean, report = clean_prices(pd.concat([aapl, msft]))
    assert report["spikes_removed"] == 1
    assert aapl.loc[10, "date"] not in clean.loc[clean["ticker"] == "AAPL", "date"].tolist()
    assert (clean["ticker"] == "MSFT").sum() == 20


def test_duplicate_and_bad_rows_are_removed(prices_df):
    aapl = one_ticker(prices_df)
    dirty = pd.concat([
        aapl,
        aapl.iloc[[0]],                                                 # duplicate (ticker, date)
        pd.DataFrame([{"ticker": "AAPL", "date": "not-a-date", "close": 1, "volume": 1}]),
        pd.DataFrame([{"ticker": "AAPL", "date": "2026-12-01", "close": "x", "volume": 1}]),
        pd.DataFrame([{"ticker": "", "date": "2026-12-01", "close": 1, "volume": 1}]),
    ], ignore_index=True)
    clean, report = clean_prices(dirty)
    assert len(clean) == 20
    assert report["duplicates_removed"] == 1
    assert report["bad_dates_removed"] == 1
    assert report["invalid_numeric_removed"] == 1
    assert report["bad_tickers_removed"] == 1
    assert clean["date"].is_monotonic_increasing
