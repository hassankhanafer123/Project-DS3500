from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import main
from src import StockCache, StockStorage

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


@pytest.fixture
def stocks_df():
    """Real Yahoo fundamentals for 12 S&P 500 stocks (recorded 2026-11-30)."""
    return pd.read_csv(FIXTURES / "sample_stocks.csv")


@pytest.fixture
def prices_df():
    """Real Yahoo daily prices for the same 12 stocks, 2026-11-02 to 2026-11-30."""
    return pd.read_csv(FIXTURES / "sample_prices.csv")


@pytest.fixture
def test_storage(tmp_path):
    return StockStorage(tmp_path / "test_stocks.db")


@pytest.fixture
def client(test_storage, monkeypatch):
    monkeypatch.setattr(main, "storage", test_storage)
    monkeypatch.setattr(main, "cache", StockCache())
    with TestClient(main.app) as test_client:
        yield test_client


@pytest.fixture
def upload(client):
    """Return a helper that uploads a fixture CSV to an endpoint and returns the JSON."""
    def _upload(endpoint, filename):
        response = client.post(
            endpoint,
            files={"file": (filename, (FIXTURES / filename).read_bytes(), "text/csv")},
        )
        assert response.status_code == 200, response.text
        return response.json()
    return _upload


@pytest.fixture
def uploaded(upload):
    """Upload both real fixtures through the API."""
    return {
        "stocks": upload("/upload/stocks", "sample_stocks.csv"),
        "prices": upload("/upload/prices", "sample_prices.csv"),
    }
