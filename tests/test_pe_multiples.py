import numpy as np
import pandas as pd
import pytest

from data_pipeline import compare_stock, filter_by_pe, sector_pe_summary

# Hand-checked values from fixtures/sample_stocks.csv (12 stocks; INTC has no P/E).
# Info Tech P/E: NVDA 16.26, MSFT 25.43, AAPL 39.12 -> median 25.43 (MSFT)
# All 11 P/Es sorted: 13.26 15.56 16.03 16.26 16.40 [20.92] 25.43 39.12 40.84 40.87 454.65
IT_MEDIAN = 25.427977
INDEX_MEDIAN = 20.916733  # AMZN, the 6th of 11


def toy_stocks():
    """Made-up stocks for checking the filter bounds."""
    return pd.DataFrame([
        {"ticker": "AAA", "sector": "Tech", "trailing_pe": 10.0},
        {"ticker": "BBB", "sector": "Tech", "trailing_pe": 60.0},
        {"ticker": "CCC", "sector": "Tech", "trailing_pe": np.nan},
    ])


def test_pe_is_price_divided_by_eps(stocks_df):
    usable = stocks_df.dropna(subset=["trailing_pe"])
    calc = usable["price"] / usable["trailing_eps"]
    assert np.allclose(calc, usable["trailing_pe"], rtol=0.01)


def test_stocks_without_pe_are_left_out(stocks_df):
    assert "INTC" not in filter_by_pe(stocks_df)["ticker"].tolist()
    summary = sector_pe_summary(stocks_df).set_index("sector")
    assert summary.loc["Information Technology", "stocks"] == 3
    assert summary.loc["S&P 500", "stocks"] == 11


def test_filter_bounds_are_inclusive_and_sorted():
    assert filter_by_pe(toy_stocks(), min_pe=10, max_pe=60)["ticker"].tolist() == ["AAA", "BBB"]
    assert filter_by_pe(toy_stocks(), max_pe=59.99)["ticker"].tolist() == ["AAA"]


def test_filter_by_sector_and_range(stocks_df):
    result = filter_by_pe(stocks_df, min_pe=20, sector="Information Technology")
    assert result["ticker"].tolist() == ["MSFT", "AAPL"]


def test_filter_rejects_min_above_max(stocks_df):
    with pytest.raises(ValueError, match="min_pe"):
        filter_by_pe(stocks_df, min_pe=30, max_pe=10)


def test_sector_summary_medians(stocks_df):
    summary = sector_pe_summary(stocks_df).set_index("sector")
    assert summary.loc["Information Technology", "median_pe"] == pytest.approx(IT_MEDIAN, abs=0.01)
    assert summary.loc["S&P 500", "median_pe"] == pytest.approx(INDEX_MEDIAN, abs=0.01)
    # the index row is last, sectors above it are sorted cheapest first
    assert summary.index[-1] == "S&P 500"
    assert summary["median_pe"].iloc[:-1].is_monotonic_increasing


def test_compare_stock(stocks_df):
    nvda = compare_stock(stocks_df, "nvda")
    assert nvda["sector_median_pe"] == pytest.approx(IT_MEDIAN, abs=0.01)
    assert nvda["premium_vs_sector_pct"] == pytest.approx((16.263327 / IT_MEDIAN - 1) * 100, abs=0.01)
    assert compare_stock(stocks_df, "AAPL")["premium_vs_sector_pct"] > 0
    assert compare_stock(stocks_df, "brk.b")["ticker"] == "BRK-B"


def test_compare_stock_errors(stocks_df):
    with pytest.raises(LookupError):
        compare_stock(stocks_df, "NOPE")
    with pytest.raises(ValueError, match="INTC has no usable P/E"):
        compare_stock(stocks_df, "INTC")


def test_pe_endpoints(client, uploaded):
    response = client.get("/pe", params={"sector": "Information Technology", "min_pe": 20})
    assert response.status_code == 200
    assert [s["ticker"] for s in response.json()["data"]] == ["MSFT", "AAPL"]

    sectors = client.get("/pe/sectors")
    assert sectors.status_code == 200
    assert sectors.json()[-1]["sector"] == "S&P 500"

    nvda = client.get("/pe/NVDA")
    assert nvda.status_code == 200
    assert nvda.json()["premium_vs_sector_pct"] < 0


def test_pe_endpoint_errors(client, uploaded):
    assert client.get("/pe/NOPE").status_code == 404
    assert client.get("/pe/INTC").status_code == 400
    assert client.get("/pe", params={"min_pe": 30, "max_pe": 10}).status_code == 400
