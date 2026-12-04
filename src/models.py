from typing import Optional

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str
    version: str


class StockRecord(BaseModel):
    ticker: str
    name: Optional[str] = None
    sector: Optional[str] = None
    sub_industry: Optional[str] = None
    market_cap: Optional[float] = None
    price: Optional[float] = None
    trailing_pe: Optional[float] = None
    forward_pe: Optional[float] = None
    trailing_eps: Optional[float] = None


class PriceRecord(BaseModel):
    ticker: str
    date: str
    close: float
    volume: int


class StockListResponse(BaseModel):
    data: list[StockRecord]
    total_rows: int


class PriceListResponse(BaseModel):
    data: list[PriceRecord]
    total_rows: int


class SectorCount(BaseModel):
    sector: str
    stocks: int


class UploadReport(BaseModel):
    filename: str
    rows_stored: int
    cleaning_report: dict[str, int]


class RefreshRequest(BaseModel):
    tickers: Optional[list[str]] = Field(
        default=None, description="Tickers to pull. Omit to pull the full S&P 500.")
    period: str = Field(default="1y", description="Yahoo history period: 1mo, 6mo, 1y, 5y...")


class RefreshReport(BaseModel):
    tickers_requested: int
    stocks_stored: int
    prices_stored: int
    fundamentals_report: dict[str, int]
    prices_report: dict[str, int]


class SectorPE(BaseModel):
    sector: str
    stocks: int
    median_pe: float


class Bargain(BaseModel):
    ticker: str
    name: Optional[str] = None
    pe: float
    premium_vs_sector_pct: float


class SectorBargains(BaseModel):
    sector: str
    sector_median_pe: float
    bargains: list[Bargain]


class PEComparison(BaseModel):
    ticker: str
    name: Optional[str] = None
    sector: Optional[str] = None
    pe: float
    sector_median_pe: float
    premium_vs_sector_pct: float

class PortfolioHolding(BaseModel):
    ticker: str
    name: Optional[str] = None
    sector: Optional[str] = None
    start_weight_pct: float
    end_weight_pct: float
    return_pct: float
    contribution_pct: float


class PortfolioPerformance(BaseModel):
    benchmark: str
    start_date: str
    end_date: str
    trading_days: int
    total_return_pct: float
    benchmark_return_pct: float
    excess_return_pct: float
    volatility_pct: float
    benchmark_volatility_pct: float
    max_drawdown_pct: float
    benchmark_max_drawdown_pct: float
    holdings: list[PortfolioHolding]