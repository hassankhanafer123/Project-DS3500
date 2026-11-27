# Project DS3500: S&P 500 Stock Analysis API

> **Status:** In progress. This repo started as the MP3 Movie API. We are repurposing it to analyze S&P 500 stocks. The code still serves the movie dataset; the features below are what we are building next.

## Goal

Pull S&P 500 stock data from the Yahoo Finance API, split it into smaller datasets ("bundles"), and serve analysis of those bundles through a REST API.

## Features and owners

| # | Feature | Owner | Description |
|---|---------|-------|-------------|
| 1 | Momentum slicing | Neel | Rank and slice S&P 500 stocks by price momentum over a chosen lookback window. |
| 2 | Sector vs. S&P 500 | Lucas | Group stocks by sector and compare each sector's performance against the overall S&P 500. |
| 3 | P/E multiples | Hassan | Filter and compare stocks by price-to-earnings ratio, within a sector and across the whole index. |
| 4 | Mock portfolio | Brandon | Let a user pick specific S&P 500 stocks into a mock portfolio list and visualize how it performs. |

All four features share the same base:

1. **Fetch:** pull price history and fundamentals (sector, P/E) for S&P 500 tickers from Yahoo Finance.
2. **Bundle:** filter the full S&P 500 into smaller datasets (by sector, momentum, P/E range, or a custom ticker list).
3. **Serve:** expose each bundle and its analysis through API endpoints.

## How the existing code is reused

| Existing piece | Current role | New role |
|---|---|---|
| `main.py` | Movie endpoints (FastAPI) | Stock, bundle, and portfolio endpoints |
| `src/database.py`, `src/storage.py` | `movies` table in SQLite | Stock price and fundamentals tables |
| `src/cache.py` | Caches responses in FakeRedis | Caches Yahoo Finance pulls and analysis results so repeated requests skip the API |
| `data_pipeline/` | Validates and cleans movie CSVs | Validates and cleans stock data (missing prices, bad tickers, outliers) |
| `tests/` | Movie API tests | Tests for each feature |

## Run the API

```bash
pip install -r requirements.txt
python -m uvicorn main:app --reload
```

Then open http://127.0.0.1:8000/docs.

## Run the tests

```bash
python -m pytest tests -v
```
