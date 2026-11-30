import io
import logging
import time

import pandas as pd
import requests
import yfinance as yf

logger = logging.getLogger(__name__)

SP500_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
# Wikipedia rejects requests without a descriptive User-Agent.
USER_AGENT = "DS3500-project/1.0 (Northeastern course project)"

# Yahoo .info key -> our column name
INFO_FIELDS = {
    "shortName": "name",
    "marketCap": "market_cap",
    "currentPrice": "price",
    "trailingPE": "trailing_pe",
    "forwardPE": "forward_pe",
    "trailingEps": "trailing_eps",
}


def to_yahoo_symbol(ticker):
    """Convert an index ticker (BRK.B) to Yahoo's format (BRK-B)."""
    return str(ticker).strip().upper().replace(".", "-")


def get_sp500_constituents():
    """Return ticker, name, sector, and sub_industry for every S&P 500 company."""
    response = requests.get(SP500_URL, headers={"User-Agent": USER_AGENT}, timeout=30)
    response.raise_for_status()
    table = pd.read_html(io.StringIO(response.text))[0]
    df = table.rename(columns={
        "Symbol": "ticker",
        "Security": "name",
        "GICS Sector": "sector",
        "GICS Sub-Industry": "sub_industry",
    })[["ticker", "name", "sector", "sub_industry"]]
    df["ticker"] = df["ticker"].map(to_yahoo_symbol)
    logger.info("Loaded S&P 500 constituents: %d tickers", len(df))
    return df


def fetch_info(ticker, retries=2, pause=1.0):
    """Return Yahoo fundamentals for one ticker, or None if Yahoo has none."""
    for attempt in range(retries + 1):
        try:
            info = yf.Ticker(ticker).info
            break
        except Exception as error:  # yfinance raises many unrelated types
            if attempt == retries:
                logger.warning("Fundamentals failed: ticker=%s error=%s", ticker, error)
                return None
            time.sleep(pause * (attempt + 1))
    if not info or info.get("quoteType") is None:
        logger.warning("No fundamentals for ticker=%s", ticker)
        return None
    row = {"ticker": ticker, "sector": info.get("sector"), "sub_industry": info.get("industry")}
    row.update({ours: info.get(theirs) for theirs, ours in INFO_FIELDS.items()})
    return row


def fetch_fundamentals(tickers, constituents=None, pause=0.2):
    """Return one fundamentals row per ticker Yahoo knows.

    When constituents (from get_sp500_constituents) is given, its GICS sector,
    sub-industry, and name replace Yahoo's, so sectors match the official index.
    """
    rows = []
    for i, ticker in enumerate(tickers, start=1):
        row = fetch_info(ticker)
        if row is not None:
            rows.append(row)
        if i % 50 == 0:
            logger.info("Fetched fundamentals: %d/%d", i, len(tickers))
        time.sleep(pause)
    df = pd.DataFrame(rows, columns=["ticker", "name", "sector", "sub_industry",
                                     *[c for c in INFO_FIELDS.values() if c != "name"]])
    if constituents is not None and not df.empty:
        gics = constituents.set_index("ticker")[["name", "sector", "sub_industry"]]
        for col in gics.columns:
            df[col] = df["ticker"].map(gics[col]).fillna(df[col])
    logger.info("Fundamentals: requested=%d returned=%d", len(tickers), len(df))
    return df


def fetch_prices(tickers, period="1y", chunk_size=100):
    """Return daily split/dividend-adjusted prices as ticker, date, close, volume."""
    frames = []
    for start in range(0, len(tickers), chunk_size):
        chunk = list(tickers[start:start + chunk_size])
        raw = yf.download(chunk, period=period, auto_adjust=True, progress=False,
                          group_by="column", threads=False)
        if raw.empty:
            continue
        close = raw["Close"].stack().rename("close")
        volume = raw["Volume"].stack().rename("volume")
        long = pd.concat([close, volume], axis=1).reset_index()
        long.columns = ["date", "ticker", "close", "volume"]
        frames.append(long)
    if not frames:
        return pd.DataFrame(columns=["ticker", "date", "close", "volume"])
    df = pd.concat(frames, ignore_index=True)[["ticker", "date", "close", "volume"]]
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    logger.info("Prices: tickers=%d rows=%d", df["ticker"].nunique(), len(df))
    return df
