import pandas as pd
import pytest

import main
from src import StockStorage


def test_uploads_persist_in_sqlite(test_storage, uploaded):
    assert uploaded["stocks"]["rows_stored"] == 12
    assert uploaded["prices"]["rows_stored"] == 240

    other = StockStorage(test_storage.db_path)
    assert other.count_stocks() == 12
    assert other.count_prices() == 240
    assert other.get_stocks()["ticker"].tolist() == sorted(
        pd.read_csv("fixtures/sample_stocks.csv")["ticker"])


def test_upload_is_idempotent(test_storage, uploaded, upload):

    upload("/upload/prices", "sample_prices.csv")
    assert test_storage.count_prices() == 240


def test_get_stocks_filters_by_sector(client, uploaded):
    response = client.get("/stocks", params={"sector": "Information Technology"})
    assert response.status_code == 200
    body = response.json()
    assert [s["ticker"] for s in body["data"]] == ["AAPL", "INTC", "MSFT", "NVDA"]
    assert body["total_rows"] == 12


def test_get_one_stock_accepts_index_style_ticker(client, uploaded):
    response = client.get("/stocks/brk.b")
    assert response.status_code == 200
    assert response.json()["sector"] == "Financials"
    assert client.get("/stocks/INTC").json()["trailing_pe"] is None
    assert client.get("/stocks/NOPE").status_code == 404


def test_sectors(client, uploaded):
    sectors = {s["sector"]: s["stocks"] for s in client.get("/sectors").json()}
    assert sectors["Information Technology"] == 4
    assert sum(sectors.values()) == 12


def test_prices_filter_by_ticker_and_date(client, uploaded):
    response = client.get("/prices", params={
        "tickers": ["AAPL", "MSFT"], "start": "2026-11-10", "end": "2026-11-20"})
    assert response.status_code == 200
    rows = response.json()["data"]
    assert {r["ticker"] for r in rows} == {"AAPL", "MSFT"}
    assert all("2026-11-10" <= r["date"] <= "2026-11-20" for r in rows)
    assert len(rows) == 2 * 9  # 9 trading days in that range
    bad = client.get("/prices", params={"start": "2026-11-20", "end": "2026-11-10"})
    assert bad.status_code == 400


def test_cache_hit_skips_database(client, uploaded, monkeypatch):
    first = client.get("/stocks", params={"sector": "Energy"})
    assert first.status_code == 200

    def fail(*args, **kwargs):
        pytest.fail("Database was called on a cache hit")

    monkeypatch.setattr(main.storage, "get_stocks", fail)
    monkeypatch.setattr(main.storage, "count_stocks", fail)
    second = client.get("/stocks", params={"sector": "Energy"})
    assert second.json() == first.json()


def test_upload_invalidates_cache(client, uploaded, upload):
    client.get("/stocks")
    key = main.cache.make_key("stocks", sector=None, limit=600)
    assert main.cache.get(key) is not None

    upload("/upload/stocks", "sample_stocks.csv")
    assert main.cache.get(key) is None


def test_bad_uploads_are_rejected(client):
    not_csv = client.post("/upload/stocks", files={"file": ("x.txt", b"a,b", "text/plain")})
    assert not_csv.status_code == 400
    wrong = client.post("/upload/prices",
                        files={"file": ("p.csv", b"title,rating\nA,1\n", "text/csv")})
    assert wrong.status_code == 400
    assert "missing columns" in wrong.json()["detail"]


def test_refresh_fetches_cleans_and_stores(client, test_storage, stocks_df, prices_df, monkeypatch):
    """Yahoo is replaced by the recorded fixtures; one dirty row is injected per table."""
    constituents = stocks_df[["ticker", "name", "sector", "sub_industry"]]
    calls = {}

    def fake_fundamentals(tickers, constituents=None):
        calls["fundamentals"] = list(tickers)
        return pd.concat([stocks_df, stocks_df.iloc[[0]]], ignore_index=True)

    def fake_prices(tickers, period):
        calls["period"] = period
        return pd.concat([prices_df, prices_df.iloc[[0]]], ignore_index=True)

    monkeypatch.setattr(main, "get_sp500_constituents", lambda: constituents)
    monkeypatch.setattr(main, "fetch_fundamentals", fake_fundamentals)
    monkeypatch.setattr(main, "fetch_prices", fake_prices)

    response = client.post("/stocks/refresh", json={"period": "1mo"})
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["tickers_requested"] == 12
    assert report["stocks_stored"] == 12
    assert report["prices_stored"] == 240
    assert report["fundamentals_report"]["duplicates_removed"] == 1
    assert report["prices_report"]["duplicates_removed"] == 1
    assert calls["period"] == "1mo"
    assert "BRK-B" in calls["fundamentals"]
    assert test_storage.count_prices() == 240
