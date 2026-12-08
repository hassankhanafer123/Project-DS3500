# Project DS3500: S&P 500 Stock Analysis API

> **Status:** In progress. This repo started as the MP3 Movie API. The data layer is now repurposed for S&P 500 stocks (fetch, clean, store, serve). The four analysis features below are built on top of it next.

## Goal

Pull S&P 500 stock data from the Yahoo Finance API, split it into smaller datasets ("bundles"), and serve analysis of those bundles through a REST API.

## Features and owners

| # | Feature | Owner | Description |
|---|---------|-------|-------------|
| 1 | Momentum slicing | Neel | Rank and slice S&P 500 stocks by price momentum over a chosen lookback window. |
| 2 | Sector vs. S&P 500 | Lucas | Group stocks by sector and compare each sector's performance against the overall S&P 500. |
| 3 | P/E multiples | Hassan | Filter and compare stocks by price-to-earnings ratio, within a sector and across the whole index. |
| 4 | Mock portfolio | Braden | Let a user pick specific S&P 500 stocks into a mock portfolio list and visualize how it performs. |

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

## The data

Two SQLite tables in `data/stocks.db` (gitignored):

| Table | Key | Columns | Source |
|---|---|---|---|
| `stocks` | `ticker` | name, sector, sub_industry, market_cap, price, trailing_pe, forward_pe, trailing_eps | Ticker list + GICS sectors from Wikipedia's S&P 500 page; numbers from Yahoo `.info` |
| `prices` | `ticker`, `date` | close (split/dividend adjusted), volume | Yahoo daily history |

Tickers use Yahoo's format (`BRK-B`, not `BRK.B`); every endpoint accepts either.

Cleaning (`data_pipeline/stock_cleaning.py`), each step counted in the returned report:

- **Bad tickers:** trimmed, uppercased, `.` → `-`; anything that isn't a ticker is dropped.
- **Non-numeric values / duplicates:** rows dropped (duplicate prices keyed on ticker + date).
- **P/E:** zero, negative, or > 1000 becomes missing. The stock stays (unprofitable companies like Intel have no meaningful P/E).
- **Missing prices:** gaps of up to 3 trading days are forward-filled per ticker; longer gaps are dropped, not invented.
- **Outliers:** a one-day spike (> 50% move that reverses the next day) is a bad tick and removed. A real crash that stays down is kept.

## Get the data

```bash
pip install -r requirements.txt
python pipeline.py                      # full S&P 500, 1y of prices (~4 min)
python pipeline.py -t AAPL MSFT -p 6mo  # just a few tickers
python pipeline.py -o output/           # also write stocks.csv / prices.csv
python pipeline.py -p 2y                # 2 years of prices (needed for 12-month momentum)
```

## Run the API

```bash
python -m uvicorn main:app --reload
```

| Endpoint | What it does |
|---|---|
| `GET /health` | status + version |
| `POST /stocks/refresh` | pull from Yahoo, clean, store. Body: `{"tickers": ["AAPL"], "period": "1y"}` (omit `tickers` for the full index) |
| `POST /upload/stocks`, `POST /upload/prices` | clean and store a CSV instead (same columns as the tables) |
| `GET /stocks?sector=Energy` | fundamentals, optionally one sector |
| `GET /stocks/{ticker}` | one stock (404 if unknown) |
| `GET /sectors` | sectors and stock counts |
| `GET /prices?tickers=AAPL&tickers=MSFT&start=2026-01-01&end=2026-06-30` | daily prices |
| `GET /pe?min_pe=10&max_pe=20&sector=Information Technology` | P/E filter, cheapest first (bounds inclusive) |
| `GET /pe/sectors` | median P/E per sector, cheapest first, plus an `S&P 500` row |
| `GET /pe/{ticker}` | one stock's P/E vs its sector's median P/E, as a +/- percent |
| `GET /pe/chart?ticker=NVDA` | PNG box plot of P/E by sector, cheapest on top, axis cut at 100 (the chart says how many are past it); `ticker` marks one stock |
| `GET /portfolio?tickers=AAPL&tickers=MSFT&start=2026-01-01` | equal-weight, buy-and-hold return, volatility, and max drawdown vs SPY, with each holding's contribution |
| `GET /portfolio/chart?tickers=AAPL&tickers=MSFT` | PNG of $10,000 in the portfolio vs SPY |
| `GET /momentum?lookback=126&skip=0&buckets=5&top_n=10&holding=63` | momentum slicing: ranks every stock by its return over `lookback` trading days (leaving out the latest `skip`), splits the index into equal-sized buckets (B1 weakest), and returns bucket stats, leaders and laggards, the full ranking, and a backtest of buckets formed `holding` days ago |

P/E = price ÷ earnings per share over the last 12 months. Stocks with zero or negative earnings have no P/E and are left out of every P/E result (24 of 503 today).

Read responses are cached in FakeRedis for 5 minutes; any refresh or upload clears the cache.

Then open http://127.0.0.1:8000/docs.

### Momentum slicing (Neel)

`GET /momentum` ranks every S&P 500 stock by its trailing return and splits the index into equal-sized buckets: B1 is the weakest, B5 (or B10) the strongest. Momentum = close(t - skip) / close(t - skip - lookback) - 1, using the adjusted closes in `prices`. `lookback=252&skip=21` gives the academic "12-1" signal, which leaves out the latest month because one-month returns tend to reverse.

| Parameter | Default | Allowed | Meaning |
|---|---|---|---|
| `lookback` | 126 | 5-252 | trading days of past return (21 ≈ 1 month, 63 ≈ 3, 126 ≈ 6, 252 ≈ 12) |
| `skip` | 0 | 0-21 | latest trading days to leave out |
| `buckets` | 5 | 2-10 | number of equal-sized buckets |
| `top_n` | 10 | 1-50 | leaders and laggards to return |
| `holding` | 63 | 0-126 | backtest: form the buckets this many trading days ago and track them since (0 = off) |

The response has each bucket's count, average, median, min and max return, the leaders and laggards, the full ranking, and the backtest: each bucket's equal-weight, buy-and-hold value since formation, built only from prices known on the formation date. Out-of-range input returns 422, a lookback longer than the stored history returns 400 with the fix, and a missing database returns 503. Stocks missing a price at either end of the window are skipped, never filled in. The 12-month lookbacks need two years of prices: `python pipeline.py -p 2y`.

Caching follows the rest of the API: responses are cached for 5 minutes under a key made of every parameter, and the price matrix is cached too, so new parameter combinations skip SQLite. Every request checks the last-modified stamp of `data/stocks.db`, so a refresh or upload clears the momentum cache immediately.

In the UI, Momentum slicing is its own page in the sidebar; Streamlit lists files in `pages/` automatically, so `app.py` didn't need changes. The page is `pages/Momentum_slicing.py`, drawn by `momentum_tab.py`.

Code: `src/momentum.py` (pandas analysis), `src/momentum_data.py` (reads `prices`), `src/momentum_api.py` (endpoint and cache). Tests: `tests/test_momentum.py`, 15 tests covering the formula, the skip window, equal buckets with ties, missing prices, no look-ahead in the backtest, JSON-safe output, the recorded fixture prices, cache hits and misses, cache clearing on new data, TTL expiry, and the 422 / 400 / 503 responses.

Limitations: today's S&P 500 members only (survivorship bias); the backtest is one period with equal weights, no rebalancing and no trading costs; momentum can reverse sharply after market rebounds.

## Run the UI

A Streamlit app (`app.py`) puts every endpoint behind dropdowns, sliders, and interactive charts, with a plain-English explanation of each result. Keep the API running, then in a second terminal:

```bash
python -m streamlit run app.py
```

It opens at http://localhost:8501. The sidebar has five sections: P/E multiples, Mock portfolio, Stock prices, Browse stocks, and Data & status (health, refresh, CSV upload). Set `API_URL` if the API isn't at `http://127.0.0.1:8000`. Momentum slicing has its own page in the sidebar.

## Run the tests

```bash
python -m pytest tests -v
```

Tests never call Yahoo. They use `fixtures/sample_stocks.csv` and `fixtures/sample_prices.csv`, real Yahoo data for 12 stocks across 6 sectors recorded on 2026-11-30, and inject dirty rows on top.
