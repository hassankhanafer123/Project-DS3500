import io
import logging
from datetime import date
from pathlib import Path
from typing import Optional

import pandas as pd
from fastapi import FastAPI, File, HTTPException, Query, Response, UploadFile

from src import (
    HealthResponse,
    PEComparison,
    PriceListResponse,
    RefreshReport,
    RefreshRequest,
    SectorCount,
    SectorPE,
    StockCache,
    StockListResponse,
    StockRecord,
    StockStorage,
    UploadReport,
    PortfolioPerformance,
    log_requests,
    setup_logging,
)
from data_pipeline import (
    build_pe_chart,
    chart_to_png,
    clean_fundamentals,
    clean_prices,
    compare_stock,
    fetch_fundamentals,
    fetch_prices,
    filter_by_pe,
    get_sp500_constituents,
    sector_pe_summary,
    BENCHMARK,
    build_portfolio_chart,
    portfolio_summary,
    portfolio_growth,
)
from data_pipeline.stock_cleaning import PRICE_COLUMNS, STOCK_COLUMNS
from data_pipeline.yahoo import to_yahoo_symbol
from src.momentum_api import router as momentum_router

setup_logging(verbose=True)
logger = logging.getLogger(__name__)

app = FastAPI(title="S&P 500 Stock Analysis API", version="2.0.0")
app.include_router(momentum_router)  # momentum slicing
app.middleware("http")(log_requests)
storage = StockStorage()
cache = StockCache()


def records(df):
    """Convert a DataFrame to JSON-safe records (NaN -> None)."""
    return df.astype(object).where(pd.notna(df), None).to_dict(orient="records")


async def read_csv_upload(file, required_columns):
    """Read an uploaded CSV, or raise HTTP 400 explaining what is wrong with it."""
    suffix = Path(file.filename or "").suffix.lower()
    if suffix != ".csv":
        logger.warning("Unsupported file format: %s", suffix)
        raise HTTPException(status_code=400, detail="Only CSV files are supported.")

    contents = await file.read()
    try:
        df = pd.read_csv(io.BytesIO(contents))
    except pd.errors.EmptyDataError:
        raise HTTPException(status_code=400, detail="The uploaded CSV file is empty.")
    except pd.errors.ParserError:
        raise HTTPException(status_code=400, detail="The uploaded file is not a valid CSV.")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="The CSV must be UTF-8 encoded.")

    missing = [col for col in required_columns if col not in df.columns]
    if missing:
        logger.warning("Missing columns: %s", missing)
        raise HTTPException(status_code=400,
                            detail=f"CSV is missing columns: {missing}. Required: {required_columns}")
    if df.empty:
        raise HTTPException(status_code=400, detail="The CSV has no data rows.")
    return df


@app.get("/health", response_model=HealthResponse)
def health_check():
    """Return the application status and version."""
    return HealthResponse(status="ok", version="2.0.0")


@app.post("/stocks/refresh", response_model=RefreshReport)
def refresh_stocks(request: RefreshRequest):
    """Pull fundamentals and prices from Yahoo Finance, clean them, and store them."""
    try:
        constituents = get_sp500_constituents()
    except Exception as error:
        logger.warning("Could not load S&P 500 list: %s", error)
        if request.tickers is None:
            raise HTTPException(status_code=502, detail="Could not load the S&P 500 ticker list.")
        constituents = None

    tickers = request.tickers or constituents["ticker"].tolist()
    tickers = [to_yahoo_symbol(t) for t in tickers]

    fundamentals = fetch_fundamentals(tickers, constituents=constituents)
    prices = fetch_prices(list(dict.fromkeys([*tickers, BENCHMARK])), period=request.period)
    if fundamentals.empty and prices.empty:
        raise HTTPException(status_code=502, detail="Yahoo Finance returned no data for those tickers.")

    stocks_clean, stocks_report = clean_fundamentals(fundamentals)
    prices_clean, prices_report = clean_prices(prices)
    stocks_stored = storage.save_stocks(stocks_clean)
    prices_stored = storage.save_prices(prices_clean)
    cache.invalidate()
    logger.info("Refreshed: tickers=%d stocks=%d prices=%d",
                len(tickers), stocks_stored, prices_stored)
    return RefreshReport(
        tickers_requested=len(tickers),
        stocks_stored=stocks_stored,
        prices_stored=prices_stored,
        fundamentals_report=stocks_report,
        prices_report=prices_report,
    )


@app.post("/upload/stocks", response_model=UploadReport)
async def upload_stocks(file: UploadFile = File(...)):
    """Clean and store a fundamentals CSV (columns: STOCK_COLUMNS)."""
    df = await read_csv_upload(file, STOCK_COLUMNS)
    try:
        clean, report = clean_fundamentals(df)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    stored = storage.save_stocks(clean)
    cache.invalidate()
    logger.info("Uploaded stocks: filename=%s stored=%d", file.filename, stored)
    return UploadReport(filename=file.filename, rows_stored=stored, cleaning_report=report)


@app.post("/upload/prices", response_model=UploadReport)
async def upload_prices(file: UploadFile = File(...)):
    """Clean and store a daily prices CSV (columns: ticker, date, close, volume)."""
    df = await read_csv_upload(file, PRICE_COLUMNS)
    try:
        clean, report = clean_prices(df)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    stored = storage.save_prices(clean)
    cache.invalidate()
    logger.info("Uploaded prices: filename=%s stored=%d", file.filename, stored)
    return UploadReport(filename=file.filename, rows_stored=stored, cleaning_report=report)


@app.get("/stocks", response_model=StockListResponse)
def get_stocks(sector: Optional[str] = None, limit: int = Query(default=600, ge=1)):
    """Return stored stocks (optionally one sector) and the total stored count."""
    key = cache.make_key("stocks", sector=sector, limit=limit)
    cached = cache.get(key)
    if cached is not None:
        return cached

    df = storage.get_stocks(sector=sector, limit=limit)
    response = {"data": records(df), "total_rows": storage.count_stocks()}
    cache.set(key, response)
    logger.info("Retrieved stocks: sector=%s returned_rows=%d", sector, len(df))
    return response


@app.get("/stocks/{ticker}", response_model=StockRecord)
def get_stock(ticker: str):
    """Return one stock's fundamentals."""
    stock = storage.get_stock(ticker)
    if stock is None:
        raise HTTPException(status_code=404, detail=f"Ticker not found: {ticker.upper()}")
    return records(pd.DataFrame([stock]))[0]


@app.get("/sectors", response_model=list[SectorCount])
def get_sectors():
    """Return each sector with how many stored stocks it has."""
    key = cache.make_key("sectors")
    cached = cache.get(key)
    if cached is not None:
        return cached
    response = records(storage.get_sectors())
    cache.set(key, response)
    return response


@app.get("/sector-performance")
def get_sector_performance(
    start: Optional[date] = None,
    end: Optional[date] = None,
):
    """Compare equal-weighted sector portfolios against SPY."""

    if start and end and start > end:
        raise HTTPException(
            status_code=400,
            detail="start must be on or before end."
        )

    key = cache.make_key(
        "sector_performance",
        start=start,
        end=end
    )

    cached = cache.get(key)
    if cached is not None:
        return cached

    stocks = storage.get_stocks()

    if stocks.empty:
        raise HTTPException(
            status_code=404,
            detail="No stocks are stored."
        )

    tickers = stocks["ticker"].dropna().unique().tolist()

    prices = storage.get_prices(
        tickers=[*tickers, BENCHMARK],
        start=start,
        end=end
    )

    if prices.empty:
        raise HTTPException(
            status_code=404,
            detail="No price data available."
        )

    if BENCHMARK not in prices["ticker"].unique():
        raise HTTPException(
            status_code=404,
            detail="SPY benchmark prices are unavailable."
        )

    available = set(prices["ticker"].unique())
    sector_results = []

    for sector, group in stocks.groupby("sector"):
        sector_tickers = [
            ticker for ticker in group["ticker"].tolist()
            if ticker in available
        ]

        if not sector_tickers:
            continue

        sector_prices = prices[
            prices["ticker"].isin([*sector_tickers, BENCHMARK])
        ]

        try:
            growth = portfolio_growth(
                sector_prices,
                sector_tickers
            )
        except (LookupError, ValueError):
            continue

        sector_return = (
            growth["portfolio"].iloc[-1]
            / growth["portfolio"].iloc[0] - 1
        ) * 100

        benchmark_return = (
            growth["benchmark"].iloc[-1]
            / growth["benchmark"].iloc[0] - 1
        ) * 100

        sector_results.append({
            "sector": sector,
            "stock_count": len(sector_tickers),
            "return_pct": round(float(sector_return), 2),
            "benchmark_return_pct": round(
                float(benchmark_return), 2
            ),
            "excess_return_pct": round(
                float(sector_return - benchmark_return), 2
            ),
            "start_date": str(growth.index[0]),
            "end_date": str(growth.index[-1]),
        })

    if not sector_results:
        raise HTTPException(
            status_code=404,
            detail="No sectors have sufficient price history."
        )

    sector_results.sort(
        key=lambda x: x["excess_return_pct"],
        reverse=True
    )

    response = {
        "benchmark": BENCHMARK,
        "sectors": sector_results,
    }

    cache.set(key, response)

    return response



@app.get("/prices", response_model=PriceListResponse)
def get_prices(
    tickers: list[str] = Query(default=[]),
    start: Optional[date] = None,
    end: Optional[date] = None,
):
    """Return daily prices, filtered by tickers and an inclusive date range."""
    if start and end and start > end:
        raise HTTPException(status_code=400, detail="start must be on or before end.")
    key = cache.make_key("prices", tickers=",".join(sorted(t.upper() for t in tickers)),
                         start=start, end=end)
    cached = cache.get(key)
    if cached is not None:
        return cached

    df = storage.get_prices(tickers=tickers, start=start, end=end)
    response = {"data": records(df), "total_rows": len(df)}
    cache.set(key, response)
    logger.info("Retrieved prices: tickers=%s returned_rows=%d", tickers, len(df))
    return response


@app.get("/pe", response_model=StockListResponse)
def get_pe_filter(
    min_pe: Optional[float] = Query(default=None, ge=0),
    max_pe: Optional[float] = Query(default=None, ge=0),
    sector: Optional[str] = None,
):
    """Return stocks with P/E in [min_pe, max_pe], optionally in one sector, cheapest first."""
    key = cache.make_key("pe", min_pe=min_pe, max_pe=max_pe, sector=sector)
    cached = cache.get(key)
    if cached is not None:
        return cached

    try:
        df = filter_by_pe(storage.get_stocks(), min_pe, max_pe, sector)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    response = {"data": records(df), "total_rows": len(df)}
    cache.set(key, response)
    logger.info("P/E filter: sector=%s min=%s max=%s returned_rows=%d",
                sector, min_pe, max_pe, len(df))
    return response


@app.get("/pe/sectors", response_model=list[SectorPE])
def get_pe_sectors():
    """Return the median P/E per sector, plus a row for the whole S&P 500."""
    key = cache.make_key("pe_sectors")
    cached = cache.get(key)
    if cached is not None:
        return cached

    summary = sector_pe_summary(storage.get_stocks())
    response = records(summary)
    cache.set(key, response)
    logger.info("P/E sector summary: sectors=%d", len(summary) - 1)
    return response


@app.get("/pe/chart", response_class=Response,
         responses={200: {"content": {"image/png": {}}}})
def get_pe_chart(ticker: Optional[str] = None):
    """Return a PNG box plot of P/E by sector; ?ticker= marks one stock on it."""
    try:
        fig = build_pe_chart(storage.get_stocks(), ticker)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    logger.info("P/E chart: ticker=%s", ticker)
    return Response(content=chart_to_png(fig), media_type="image/png")


@app.get("/pe/{ticker}", response_model=PEComparison)
def get_pe_comparison(ticker: str):
    """Compare one stock's P/E with its sector's median P/E."""
    key = cache.make_key("pe_compare", ticker=to_yahoo_symbol(ticker))
    cached = cache.get(key)
    if cached is not None:
        return cached

    try:
        response = compare_stock(storage.get_stocks(), ticker)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    cache.set(key, response)
    logger.info("P/E comparison: ticker=%s premium_vs_sector=%s%%",
                response["ticker"], response["premium_vs_sector_pct"])
    return response


# --- Mock portfolio (Braden) ---

@app.get("/portfolio", response_model=PortfolioPerformance)
def get_portfolio(
    tickers: list[str] = Query(...),
    start: Optional[date] = None,
    end: Optional[date] = None,
):
    """Equal-weight, buy-and-hold performance of the chosen stocks against SPY."""
    if start and end and start > end:
        raise HTTPException(status_code=400, detail="start must be on or before end.")
    # equal weight, so ticker order doesn't change the answer
    key = cache.make_key("portfolio", tickers=",".join(sorted({to_yahoo_symbol(t) for t in tickers})),
                         start=start, end=end)
    cached = cache.get(key)
    if cached is not None:
        return cached

    try:
        prices = storage.get_prices(tickers=[*tickers, BENCHMARK], start=start, end=end)
        response = portfolio_summary(prices, storage.get_stocks(), tickers)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    cache.set(key, response)
    logger.info("Portfolio: holdings=%d return=%s%% %s=%s%%", len(response["holdings"]),
                response["total_return_pct"], BENCHMARK, response["benchmark_return_pct"])
    return response


@app.get("/portfolio/chart", response_class=Response,
         responses={200: {"content": {"image/png": {}}}})
def get_portfolio_chart(
    tickers: list[str] = Query(...),
    start: Optional[date] = None,
    end: Optional[date] = None,
):
    """Return a PNG of $10,000 in the portfolio against SPY."""
    if start and end and start > end:
        raise HTTPException(status_code=400, detail="start must be on or before end.")
    try:
        prices = storage.get_prices(tickers=[*tickers, BENCHMARK], start=start, end=end)
        fig = build_portfolio_chart(prices, storage.get_stocks(), tickers)
    except LookupError as error:

        
        raise HTTPException(status_code=404, detail=str(error))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    logger.info("Portfolio chart: tickers=%s", tickers)
    return Response(content=chart_to_png(fig), media_type="image/png")
    

