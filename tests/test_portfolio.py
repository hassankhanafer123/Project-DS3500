import numpy as np
import pandas as pd
import pytest

import main
from data_pipeline import (
    BENCHMARK,
    build_portfolio_chart,
    chart_to_png,
    portfolio_growth,
    portfolio_summary,
    resolve_holdings,
)

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
DATES = ["2026-11-02", "2026-11-03", "2026-11-04"]


def toy_prices():
    """Made-up closes: AAA +10% a day, BBB -20% then back to 50, SPY +1% a day."""
    closes = {
        "AAA": [100.0, 110.0, 121.0],
        "BBB": [50.0, 40.0, 50.0],
        "SPY": [400.0, 404.0, 408.04],
    }
    return pd.DataFrame([{"ticker": t, "date": d, "close": c, "volume": 0}
                         for t, values in closes.items() for d, c in zip(DATES, values)])


def toy_stocks():
    return pd.DataFrame({"ticker": ["AAA", "BBB"], "name": ["Aaa Corp", "Bbb Corp"],
                         "sector": ["Tech", "Energy"]})


def made_up_spy(prices_df):
    """Made-up SPY closes on the fixture dates, up 0.1% every day. Not real data."""
    dates = sorted(prices_df["date"].unique())
    return pd.DataFrame({"ticker": BENCHMARK, "date": dates,
                         "close": [500 * 1.001 ** i for i in range(len(dates))], "volume": 0})


# --- Math, hand-checked on toy data ---
# Each holding gets $0.50 of every $1. Portfolio per $1: 1.00, (1.10 + 0.80) / 2 = 0.95,
# (1.21 + 1.00) / 2 = 1.105, so the total return is 10.5% and the worst fall is 1.00 -> 0.95.

def test_equal_weight_buy_and_hold_math():
    summary = portfolio_summary(toy_prices(), toy_stocks(), ["AAA", "BBB"])
    assert summary["start_date"] == "2026-11-02"
    assert summary["end_date"] == "2026-11-04"
    assert summary["trading_days"] == 3
    assert summary["total_return_pct"] == pytest.approx(10.5)
    # rebalancing to 50/50 every day would give 0.95 x (1 + (10% + 25%) / 2) - 1 = 11.63%
    assert summary["benchmark_return_pct"] == pytest.approx(2.01)
    assert summary["excess_return_pct"] == pytest.approx(8.49)
    assert summary["max_drawdown_pct"] == pytest.approx(-5.0)
    assert summary["benchmark_max_drawdown_pct"] == 0.0
    daily = [0.95 / 1.0 - 1, 1.105 / 0.95 - 1]
    expected_vol = np.std(daily, ddof=1) * np.sqrt(252) * 100
    assert summary["volatility_pct"] == pytest.approx(expected_vol, abs=0.01)
    assert summary["benchmark_volatility_pct"] == pytest.approx(0.0, abs=1e-9)


def test_weights_drift_and_contributions_add_up():
    summary = portfolio_summary(toy_prices(), toy_stocks(), ["BBB", "AAA"])
    aaa, bbb = summary["holdings"]  # largest contribution first, whatever order was given
    assert (aaa["ticker"], aaa["name"], aaa["sector"]) == ("AAA", "Aaa Corp", "Tech")
    assert aaa["start_weight_pct"] == bbb["start_weight_pct"] == 50.0
    assert aaa["end_weight_pct"] == pytest.approx(1.21 / 2.21 * 100, abs=0.01)
    assert bbb["end_weight_pct"] == pytest.approx(1.00 / 2.21 * 100, abs=0.01)
    assert aaa["return_pct"] == pytest.approx(21.0)
    assert bbb["return_pct"] == pytest.approx(0.0)
    total = sum(h["contribution_pct"] for h in summary["holdings"])
    assert total == pytest.approx(summary["total_return_pct"], abs=0.01)


def test_missing_day_keeps_the_last_close():
    prices = toy_prices()
    prices = prices[~((prices["ticker"] == "BBB") & (prices["date"] == DATES[1]))]
    summary = portfolio_summary(prices, toy_stocks(), ["AAA", "BBB"])
    # BBB is held at 50 on the missing day: 1.00, (1.10 + 1.00) / 2 = 1.05, 1.105
    assert summary["trading_days"] == 3
    assert summary["total_return_pct"] == pytest.approx(10.5)
    assert summary["max_drawdown_pct"] == 0.0


def test_tickers_are_normalized_and_deduplicated(stocks_df):
    assert resolve_holdings(stocks_df, ["aapl", " AAPL ", "brk.b"]) == ["AAPL", "BRK-B"]


def test_bad_portfolios_raise(stocks_df):
    with pytest.raises(ValueError, match="at least one ticker"):
        resolve_holdings(stocks_df, ["", " "])
    with pytest.raises(LookupError, match="NOPE"):
        resolve_holdings(stocks_df, ["AAPL", "NOPE"])

    no_spy = toy_prices()[lambda df: df["ticker"] != BENCHMARK]
    with pytest.raises(LookupError, match="benchmark SPY"):
        portfolio_summary(no_spy, toy_stocks(), ["AAA"])

    two_days = toy_prices()[lambda df: df["date"] != DATES[0]]
    with pytest.raises(ValueError, match="at least 3 trading days"):
        portfolio_summary(two_days, toy_stocks(), ["AAA"])


# --- Real fixture prices (made-up SPY) ---

def test_one_stock_portfolio_is_that_stock(stocks_df, prices_df):
    prices = pd.concat([prices_df, made_up_spy(prices_df)], ignore_index=True)
    aapl = prices_df[prices_df["ticker"] == "AAPL"].sort_values("date")["close"]
    summary = portfolio_summary(prices, stocks_df, ["AAPL"])
    assert summary["total_return_pct"] == pytest.approx((aapl.iloc[-1] / aapl.iloc[0] - 1) * 100,
                                                        abs=0.01)
    assert summary["benchmark_return_pct"] == pytest.approx((1.001 ** 19 - 1) * 100, abs=0.01)
    assert summary["holdings"][0]["end_weight_pct"] == 100.0


def test_portfolio_value_is_the_average_of_each_holdings_growth(prices_df):
    prices = pd.concat([prices_df, made_up_spy(prices_df)], ignore_index=True)
    growth = portfolio_growth(prices, ["AAPL", "MSFT"])
    closes = prices_df.pivot(index="date", columns="ticker", values="close")
    expected = (closes["AAPL"] / closes["AAPL"].iloc[0] + closes["MSFT"] / closes["MSFT"].iloc[0]) / 2
    assert np.allclose(growth["portfolio"], expected)
    assert growth["portfolio"].iloc[0] == growth["benchmark"].iloc[0] == 1.0


def test_late_starting_holding_moves_the_start_date(stocks_df, prices_df):
    prices = pd.concat([prices_df, made_up_spy(prices_df)], ignore_index=True)
    first_two = sorted(prices_df["date"].unique())[:2]
    prices = prices[~((prices["ticker"] == "MSFT") & prices["date"].isin(first_two))]
    summary = portfolio_summary(prices, stocks_df, ["AAPL", "MSFT"])
    assert summary["start_date"] == sorted(prices_df["date"].unique())[2]
    assert summary["trading_days"] == 18


def test_chart_title_and_png(stocks_df, prices_df):
    prices = pd.concat([prices_df, made_up_spy(prices_df)], ignore_index=True)
    portfolio_return = portfolio_growth(prices, ["AAPL", "MSFT"])["portfolio"].iloc[-1] - 1
    fig = build_portfolio_chart(prices, stocks_df, ["AAPL", "MSFT"])
    title = fig._suptitle.get_text()
    assert title.startswith(f"Portfolio {portfolio_return:+.1%} vs SPY")
    assert chart_to_png(fig).startswith(PNG_SIGNATURE)


# --- Endpoints ---

@pytest.fixture
def stored_spy(test_storage, prices_df):
    test_storage.save_prices(made_up_spy(prices_df))


def test_portfolio_endpoint(client, uploaded, stored_spy, stocks_df, prices_df):
    response = client.get("/portfolio", params={"tickers": ["msft", "AAPL"]})
    assert response.status_code == 200, response.text
    body = response.json()
    expected = portfolio_summary(pd.concat([prices_df, made_up_spy(prices_df)], ignore_index=True),
                                 stocks_df, ["AAPL", "MSFT"])
    assert body["total_return_pct"] == pytest.approx(expected["total_return_pct"])
    assert {h["ticker"] for h in body["holdings"]} == {"AAPL", "MSFT"}
    # equal weight: the order tickers are given in doesn't change the answer
    again = client.get("/portfolio", params={"tickers": ["AAPL", "MSFT"]})
    assert again.json() == body


def test_portfolio_endpoint_date_window(client, uploaded, stored_spy):
    response = client.get("/portfolio", params={
        "tickers": ["AAPL"], "start": "2026-11-10", "end": "2026-11-20"})
    assert response.status_code == 200
    body = response.json()
    assert (body["start_date"], body["end_date"]) == ("2026-11-10", "2026-11-20")
    assert body["trading_days"] == 9
    assert body["benchmark_return_pct"] == pytest.approx((1.001 ** 8 - 1) * 100, abs=0.01)


def test_portfolio_endpoint_errors(client, uploaded):
    no_spy = client.get("/portfolio", params={"tickers": ["AAPL"]})
    assert no_spy.status_code == 404
    assert "SPY" in no_spy.json()["detail"]
    assert client.get("/portfolio", params={"tickers": ["NOPE"]}).status_code == 404
    assert client.get("/portfolio").status_code == 422
    backwards = client.get("/portfolio", params={
        "tickers": ["AAPL"], "start": "2026-11-20", "end": "2026-11-10"})
    assert backwards.status_code == 400


def test_portfolio_chart_endpoint(client, uploaded, stored_spy):
    response = client.get("/portfolio/chart", params={"tickers": ["AAPL", "MSFT", "NVDA"]})
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(PNG_SIGNATURE)
    assert client.get("/portfolio/chart", params={"tickers": ["NOPE"]}).status_code == 404


def test_refresh_also_stores_benchmark_prices(client, stocks_df, prices_df, monkeypatch):
    calls = {}

    def fake_fundamentals(tickers, constituents=None):
        calls["fundamentals"] = list(tickers)
        return stocks_df

    def fake_prices(tickers, period):
        calls["prices"] = list(tickers)
        return pd.concat([prices_df, made_up_spy(prices_df)], ignore_index=True)

    monkeypatch.setattr(main, "get_sp500_constituents",
                        lambda: stocks_df[["ticker", "name", "sector", "sub_industry"]])
    monkeypatch.setattr(main, "fetch_fundamentals", fake_fundamentals)
    monkeypatch.setattr(main, "fetch_prices", fake_prices)

    assert client.post("/stocks/refresh", json={"period": "1mo"}).status_code == 200
    assert BENCHMARK in calls["prices"]
    assert BENCHMARK not in calls["fundamentals"]  # SPY is the benchmark, not a stock
    assert client.get("/portfolio", params={"tickers": ["AAPL"]}).status_code == 200
