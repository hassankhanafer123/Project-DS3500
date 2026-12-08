"""
Tests for momentum slicing (feature 1 in the README).
Owner: Neel Gupta, branch feature/momentum

Like the rest of the suite, these never call Yahoo. Run from the repo root:
    python -m pytest tests/test_momentum.py -v
"""
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src import momentum_api, momentum_data
from src.momentum import (
    assign_buckets,
    build_momentum_report,
    clean_prices,
    compute_momentum,
    run_backtest,
)
from src.momentum_api import TTLCache

FIXTURE_PRICES = Path(__file__).resolve().parents[1] / "fixtures" / "sample_prices.csv"


def make_prices(n_days=300, n_tickers=20, start="2025-01-01"):
    """Ticker Tnn grows at a steady daily rate; a higher nn means faster growth, so stronger momentum."""
    dates = pd.bdate_range(start, periods=n_days)
    rates = np.linspace(-0.002, 0.002, n_tickers)
    return pd.DataFrame(
        {f"T{i:02d}": 100 * (1 + r) ** np.arange(n_days) for i, r in enumerate(rates)}, index=dates
    )


def write_prices_table(db_path, prices, if_exists="replace"):
    """Store a wide price frame in the same shape pipeline.py uses: prices(ticker, date, close, volume)."""
    rows = prices.rename_axis("date").reset_index().melt(id_vars="date", var_name="ticker", value_name="close")
    rows["date"] = rows["date"].dt.strftime("%Y-%m-%d")
    rows["volume"] = 1_000_000
    with closing(sqlite3.connect(db_path)) as conn:
        rows[["ticker", "date", "close", "volume"]].to_sql("prices", conn, if_exists=if_exists, index=False)
        conn.commit()


# ----------------------------------------------------------------------------- momentum math
def test_momentum_is_the_return_over_the_lookback():
    prices = pd.DataFrame(
        {"AAA": [100.0, 110.0, 120.0], "BBB": [50.0, 50.0, 40.0]},
        index=pd.bdate_range("2026-01-05", periods=3),
    )
    momentum = compute_momentum(prices, lookback=2)
    assert momentum["AAA"] == pytest.approx(0.20)
    assert momentum["BBB"] == pytest.approx(-0.20)
    assert list(momentum.index) == ["AAA", "BBB"]  # strongest first


def test_skip_leaves_out_the_latest_days():
    prices = pd.DataFrame({"AAA": [100.0, 110.0, 500.0]}, index=pd.bdate_range("2026-01-05", periods=3))
    assert compute_momentum(prices, lookback=1, skip=1)["AAA"] == pytest.approx(0.10)


def test_not_enough_history_is_a_clear_error():
    with pytest.raises(ValueError, match="Not enough price history"):
        compute_momentum(make_prices(n_days=50), lookback=63)


def test_buckets_are_equal_sized_and_ordered():
    momentum = pd.Series(np.arange(10.0), index=[f"T{i}" for i in range(10)])
    buckets = assign_buckets(momentum, n_buckets=5)
    assert buckets.value_counts().tolist() == [2, 2, 2, 2, 2]
    assert buckets["T0"] == 1 and buckets["T9"] == 5


def test_ties_still_give_equal_sized_buckets():
    momentum = pd.Series([0.1] * 6, index=list("ABCDEF"))
    assert assign_buckets(momentum, n_buckets=3).value_counts().tolist() == [2, 2, 2]


def test_stocks_with_missing_prices_are_left_out():
    prices = make_prices(n_days=30, n_tickers=4)
    prices["T00"] = np.nan
    momentum = compute_momentum(clean_prices(prices), lookback=20)
    assert "T00" not in momentum.index
    assert len(momentum) == 3


def test_backtest_uses_no_future_prices():
    # AAA rallies until the formation date, then crashes; BBB does the opposite.
    pre, post = 30, 10
    aaa = list(np.linspace(100, 200, pre)) + list(np.linspace(190, 50, post))
    bbb = list(np.linspace(100, 50, pre)) + list(np.linspace(60, 300, post))
    prices = pd.DataFrame({"AAA": aaa, "BBB": bbb}, index=pd.bdate_range("2026-01-05", periods=pre + post))
    result = run_backtest(prices, lookback=20, skip=0, n_buckets=2, holding=post)
    assert result["buckets"]["AAA"] == 2                               # the winner when buckets were formed...
    assert result["total_return"][2] == pytest.approx(50 / 200 - 1)    # ...then lost 75%
    assert result["spread"] < 0


def test_report_is_json_ready():
    report = build_momentum_report(make_prices(), lookback=126, skip=21, n_buckets=5, top_n=3, holding=63)
    assert report["n_stocks"] == 20
    assert [b["count"] for b in report["buckets"]] == [4, 4, 4, 4, 4]
    assert report["leaders"][0]["ticker"] == "T19"
    assert report["laggards"][0]["ticker"] == "T00"
    assert report["backtest"]["spread"] > 0  # steady trends: the winners kept winning
    json.dumps(report, allow_nan=False)      # fails if a NaN or numpy type slipped through


@pytest.mark.skipif(not FIXTURE_PRICES.exists(), reason="fixtures/sample_prices.csv not found")
def test_works_on_the_recorded_yahoo_fixture(tmp_path):
    rows = pd.read_csv(FIXTURE_PRICES)
    rows.columns = [c.strip().lower() for c in rows.columns]
    if not {"ticker", "date", "close"} <= set(rows.columns):
        pytest.skip("fixture columns differ from the prices table")
    db = tmp_path / "fixture.db"
    with closing(sqlite3.connect(db)) as conn:
        rows.to_sql("prices", conn, index=False)
    prices = momentum_data.load_prices(str(db))
    if len(prices) < 3:
        pytest.skip("fixture has too few days")
    report = build_momentum_report(prices, lookback=min(21, len(prices) - 1), n_buckets=3, top_n=3, holding=0)
    assert report["n_stocks"] + report["n_excluded"] == prices.shape[1]
    assert sum(b["count"] for b in report["buckets"]) == report["n_stocks"]
    returns = [r["momentum"] for r in report["rankings"]]
    assert returns == sorted(returns, reverse=True)


# ----------------------------------------------------------------------------- API and cache
@pytest.fixture
def make_client(tmp_path, monkeypatch):
    """Builds a test app whose /momentum reads synthetic prices from a temporary data/stocks.db."""
    def _make(n_days=400, n_tickers=25):
        db = tmp_path / f"stocks_{n_days}.db"
        write_prices_table(db, make_prices(n_days, n_tickers))
        monkeypatch.setenv("STOCKS_DB_PATH", str(db))
        momentum_api.clear_momentum_cache()
        app = FastAPI()
        app.include_router(momentum_api.router)
        return TestClient(app)

    yield _make
    momentum_api.clear_momentum_cache()


def test_endpoint_returns_buckets_and_caches_by_parameters(make_client):
    client = make_client()
    params = {"lookback": 63, "buckets": 5, "top_n": 5, "holding": 21}

    first = client.get("/momentum", params=params)
    assert first.status_code == 200
    body = first.json()
    assert body["cached"] is False
    assert body["n_stocks"] == 25
    assert len(body["leaders"]) == 5 and len(body["buckets"]) == 5

    assert client.get("/momentum", params=params).json()["cached"] is True                     # same key: hit
    assert client.get("/momentum", params={**params, "buckets": 4}).json()["cached"] is False  # new key: miss


def test_new_data_clears_the_cache(make_client):
    client = make_client(n_days=300)
    first = client.get("/momentum", params={"lookback": 63})
    assert client.get("/momentum", params={"lookback": 63}).json()["cached"] is True

    # simulate POST /stocks/refresh: rewrite the prices table with one more trading day
    db = os.environ["STOCKS_DB_PATH"]
    write_prices_table(db, make_prices(n_days=301, n_tickers=25))
    info = os.stat(db)
    os.utime(db, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))  # make the change visible on any filesystem

    after = client.get("/momentum", params={"lookback": 63}).json()
    assert after["cached"] is False
    assert after["as_of"] > first.json()["as_of"]


def test_endpoint_rejects_out_of_range_input(make_client):
    client = make_client()
    assert client.get("/momentum", params={"buckets": 1}).status_code == 422
    assert client.get("/momentum", params={"lookback": 999}).status_code == 422
    assert client.get("/momentum", params={"top_n": "ten"}).status_code == 422


def test_endpoint_explains_when_history_is_too_short(make_client):
    client = make_client(n_days=100)
    resp = client.get("/momentum", params={"lookback": 252})
    assert resp.status_code == 400
    assert "Not enough price history" in resp.json()["detail"]
    assert "pipeline.py -p 2y" in resp.json()["detail"]


def test_endpoint_reports_a_missing_database(make_client, monkeypatch):
    client = make_client()
    monkeypatch.setenv("STOCKS_DB_PATH", "does/not/exist.db")
    assert client.get("/momentum").status_code == 503


def test_cache_entries_expire_after_the_ttl():
    now = [0.0]
    cache = TTLCache(ttl_seconds=300, clock=lambda: now[0])
    cache.set("key", "value")
    now[0] = 299
    assert cache.get("key") == "value"
    now[0] = 301
    assert cache.get("key") is None


def test_benchmark_etf_is_not_ranked(tmp_path):
    """SPY sits in the prices table as the portfolio benchmark, but it is not an S&P 500 stock."""
    days = pd.bdate_range("2026-01-01", periods=30)
    rows = pd.DataFrame(
        [{"ticker": t, "date": d.date().isoformat(), "close": 100.0 + i} for t in ("AAA", "SPY") for i, d in enumerate(days)]
    )
    db = tmp_path / "with_spy.db"
    with closing(sqlite3.connect(db)) as conn:
        rows.to_sql("prices", conn, index=False)
    assert list(momentum_data.load_prices(str(db)).columns) == ["AAA"]
