"""Streamlit front end for the S&P 500 Stock Analysis API.

Start the API first:   python -m uvicorn main:app --reload
Then run this:         python -m streamlit run app.py

Every number on screen comes from an API endpoint; each section names the
endpoint it uses.
"""
import os
from datetime import date, timedelta

import altair as alt
import pandas as pd
import requests
import streamlit as st

from momentum_tab import render_momentum

API_URL = os.environ.get("API_URL", "http://127.0.0.1:8000")
INDEX_NAME = "S&P 500"
BENCHMARK = "SPY"
AXIS_CAP = 100  # P/E axes stop here so a few extreme stocks don't squash the charts
CHEAP, PRICEY, HIGHLIGHT = "#2a9d8f", "#e76f51", "#d62728"
STOCK_COLUMNS = ["ticker", "name", "sector", "sub_industry", "market_cap",
                 "price", "trailing_pe", "forward_pe", "trailing_eps"]
PRICE_COLUMNS = ["ticker", "date", "close", "volume"]

st.set_page_config(page_title="S&P 500 Explorer", layout="wide")


# --- API helpers ------------------------------------------------------------

@st.cache_data(ttl=300, show_spinner=False)
def fetch(path, params=None):
    """GET an API path. Returns (status_code, JSON body or image bytes)."""
    response = requests.get(f"{API_URL}{path}", params=params, timeout=60)
    if response.headers.get("content-type", "").startswith("image/"):
        return response.status_code, response.content
    return response.status_code, response.json()


def post(path, **kwargs):
    """POST to the API (never cached). Clears cached reads, since the data changed."""
    response = requests.post(f"{API_URL}{path}", timeout=900, **kwargs)
    st.cache_data.clear()
    return response.status_code, response.json()


def show_error(status, body):
    """Show the API's error message in plain text."""
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, list):  # FastAPI validation errors (422)
        detail = "; ".join(f"{'.'.join(map(str, d.get('loc', [])))}: {d.get('msg')}" for d in detail)
    st.error(f"API error {status}: {detail or body}")


def show_image(status, body):
    """Show a PNG returned by the API, or its error."""
    if status == 200:
        st.image(body)
    else:
        show_error(status, body)


def endpoint(text):
    st.caption(f"Endpoint: {text}")


def stock_tooltip():
    return [
        alt.Tooltip("ticker:N", title="Ticker"),
        alt.Tooltip("name:N", title="Company"),
        alt.Tooltip("sector:N", title="Sector"),
        alt.Tooltip("trailing_pe:Q", title="P/E", format=".1f"),
        alt.Tooltip("price:Q", title="Share price ($)", format=",.2f"),
        alt.Tooltip("market_cap_b:Q", title="Market cap ($B)", format=",.1f"),
    ]


def median_rule(value, label):
    """Dashed vertical line with a label, for a median P/E."""
    data = pd.DataFrame({"x": [value], "label": [label]})
    rule = alt.Chart(data).mark_rule(color="gray", strokeDash=[4, 4]).encode(x="x:Q")
    text = alt.Chart(data).mark_text(align="left", dx=4, dy=-6, color="gray").encode(
        x="x:Q", y=alt.value(0), text="label:N")
    return rule + text


def line_chart(df, y, y_title, color_title, y_format):
    """Interactive line chart: hover anywhere to see every line's value on that date."""
    hover = alt.selection_point(fields=["date"], nearest=True, on="pointerover", empty=False)
    base = alt.Chart(df).encode(
        x=alt.X("date:T", title=None),
        y=alt.Y(f"{y}:Q", title=y_title),
        color=alt.Color("series:N", title=color_title),
    )
    lines = base.mark_line()
    points = base.mark_circle(size=60).encode(
        opacity=alt.condition(hover, alt.value(1), alt.value(0)),
        tooltip=[alt.Tooltip("date:T", title="Date"), alt.Tooltip("series:N", title=color_title),
                 alt.Tooltip(f"{y}:Q", title=y_title, format=y_format)],
    ).add_params(hover)
    rule = alt.Chart(df).mark_rule(color="gray").encode(x="date:T").transform_filter(hover)
    return (lines + points + rule).properties(height=400).interactive(bind_y=False)


def ticker_labels(stocks):
    """Map 'AAPL — Apple Inc.' to 'AAPL', sorted by ticker."""
    return {f"{t} — {n}": t for t, n in sorted(zip(stocks["ticker"], stocks["name"].fillna("")))}


def date_range_input(label, default_start, default_end, key):
    """Date range picker; returns (start, end), or (None, None) while a range is half-picked."""
    picked = st.date_input(label, (default_start, default_end), key=key)
    return picked if len(picked) == 2 else (None, None)


# --- Load shared data ---------------------------------------------------------

try:
    health_status, health = fetch("/health")
except requests.ConnectionError:
    st.error(f"Can't reach the API at {API_URL}.\n\n"
             "Start it in another terminal with `python -m uvicorn main:app --reload`, "
             "then refresh this page.")
    st.stop()

_, stocks_body = fetch("/stocks")
all_stocks = pd.DataFrame(stocks_body.get("data", []), columns=STOCK_COLUMNS)
all_stocks["market_cap_b"] = all_stocks["market_cap"] / 1e9

st.sidebar.title("S&P 500 Explorer")
page = st.sidebar.radio("Section", ["P/E multiples", "Mock portfolio", "Stock prices",
                                    "Browse stocks", "Data & status", "Sector vs. S&P 500",
                                    "Momentum slicing"])
st.sidebar.divider()
if health_status == 200:
    st.sidebar.success(f"API online · v{health.get('version')}")
else:
    st.sidebar.error("API not healthy")
st.sidebar.caption(f"{len(all_stocks)} stocks stored · `GET /health`, `GET /stocks`")
if st.sidebar.button("Reload data from API"):
    st.cache_data.clear()
    st.rerun()

if all_stocks.empty and page != "Data & status":
    st.warning("The API has no stock data yet. Load it in **Data & status** (sidebar), or run "
               "`python pipeline.py`, then press **Reload data from API**.")
    st.stop()


# --- P/E multiples -------------------------------------------------------------

def page_pe():
    sectors_status, sectors_body = fetch("/pe/sectors")
    _, pe_body = fetch("/pe")
    if sectors_status != 200 or not pe_body.get("data"):
        st.warning("No stocks have a P/E yet.")
        return

    summary = pd.DataFrame(sectors_body)
    index_median = float(summary.loc[summary["sector"] == INDEX_NAME, "median_pe"].iloc[0])
    sector_summary = summary[summary["sector"] != INDEX_NAME].copy()
    sector_order = sector_summary["sector"].tolist()  # cheapest first, as the API returns it

    stocks = pd.DataFrame(pe_body["data"])
    stocks["market_cap_b"] = stocks["market_cap"] / 1e9
    hidden_count = int((stocks["trailing_pe"] > AXIS_CAP).sum())
    labels = ticker_labels(stocks)

    st.title("P/E multiples")
    st.markdown(
        "**P/E (price-to-earnings)** = share price ÷ profit per share over the last 12 months. "
        "It's how many dollars investors pay for **\\$1 of a company's yearly profit**. "
        "Lower = cheaper relative to profits; higher = more expensive, usually because "
        "investors expect growth."
    )
    st.caption(f"{len(stocks)} of {len(all_stocks)} stocks have a usable P/E. Companies with zero "
               "or negative earnings have no meaningful P/E and are left out. Hover over any "
               "chart for details.")

    tab_sectors, tab_spread, tab_find, tab_compare = st.tabs([
        "1 · Sector P/E", "2 · P/E spread chart", "3 · Find stocks", "4 · Compare a stock"])

    with tab_sectors:
        st.subheader("Which sectors are cheap or expensive?")
        endpoint("`GET /pe/sectors` · the median (middle) P/E of each sector")

        cheapest, priciest = sector_summary.iloc[0], sector_summary.iloc[-1]
        c1, c2, c3 = st.columns(3)
        c1.metric(f"{INDEX_NAME} median P/E", f"{index_median:.1f}",
                  help="Half of all S&P 500 stocks have a P/E below this, half above.")
        c2.metric("Cheapest sector", cheapest["sector"], f"P/E {cheapest['median_pe']:.1f}",
                  delta_color="off")
        c3.metric("Most expensive sector", priciest["sector"],
                  f"P/E {priciest['median_pe']:.1f}", delta_color="off")

        cheaper, pricier = f"Cheaper than the {INDEX_NAME}", f"Pricier than the {INDEX_NAME}"
        sector_summary["vs_index_pct"] = (sector_summary["median_pe"] / index_median - 1) * 100
        sector_summary["verdict"] = sector_summary["vs_index_pct"].map(
            lambda pct: cheaper if pct < 0 else pricier)

        bars = alt.Chart(sector_summary).mark_bar().encode(
            x=alt.X("median_pe:Q", title="Median P/E"),
            y=alt.Y("sector:N", sort=sector_order, title=None),
            color=alt.Color("verdict:N", title=None, legend=alt.Legend(orient="bottom"),
                            scale=alt.Scale(domain=[cheaper, pricier], range=[CHEAP, PRICEY])),
            tooltip=[
                alt.Tooltip("sector:N", title="Sector"),
                alt.Tooltip("median_pe:Q", title="Median P/E", format=".1f"),
                alt.Tooltip("vs_index_pct:Q", title=f"vs {INDEX_NAME} median (%)", format="+.1f"),
                alt.Tooltip("stocks:Q", title="Stocks with a P/E"),
            ],
        )
        st.altair_chart((bars + median_rule(index_median, f"{INDEX_NAME} {index_median:.1f}"))
                        .properties(height=420), width="stretch")

        st.markdown(
            f"**What this says:** a typical **{cheapest['sector']}** stock costs "
            f"**\\${cheapest['median_pe']:.2f}** per \\$1 of profit, while a typical "
            f"**{priciest['sector']}** stock costs **\\${priciest['median_pe']:.2f}**. "
            "Sectors with slow, steady profits (banks, energy, utilities) usually trade at low "
            "P/Es; sectors where investors expect growth (tech, health care) trade higher. "
            "So compare a stock with **its own sector**, not the whole market."
        )
        with st.expander("See the numbers"):
            st.dataframe(
                sector_summary[["sector", "median_pe", "vs_index_pct", "stocks"]],
                hide_index=True, width="stretch",
                column_config={
                    "sector": "Sector",
                    "median_pe": st.column_config.NumberColumn("Median P/E", format="%.2f"),
                    "vs_index_pct": st.column_config.NumberColumn(
                        f"vs {INDEX_NAME} (%)", format="%+.1f",
                        help="Negative = this sector is cheaper than the market overall"),
                    "stocks": st.column_config.NumberColumn("Stocks with a P/E"),
                })

    with tab_spread:
        st.subheader("How spread out are P/Es inside each sector?")
        endpoint("`GET /pe/chart` · every dot is one stock; the box holds the middle half of "
                 "its sector")

        picked = st.selectbox("Highlight a stock (optional)", ["None", *labels], key="spread_pick")
        highlight = labels.get(picked)

        x_axis = alt.X("trailing_pe:Q", title="P/E", scale=alt.Scale(domain=[0, AXIS_CAP]))
        y_axis = alt.Y("sector:N", sort=sector_order, title=None)
        base = alt.Chart(stocks)
        boxes = base.mark_boxplot(extent=1.5, outliers=False, clip=True, color="#cfd8dc",
                                  size=26).encode(x=x_axis, y=y_axis)
        dots = base.transform_calculate(jitter="random() - 0.5").mark_circle(
            size=28, opacity=0.55, clip=True).encode(
            x=x_axis, y=y_axis,
            yOffset=alt.YOffset("jitter:Q", scale=alt.Scale(domain=[-1, 1])),
            color=alt.Color("sector:N", legend=None),
            tooltip=stock_tooltip(),
        )
        layers = boxes + dots + median_rule(index_median, f"{INDEX_NAME} median {index_median:.1f}")
        if highlight:
            layers += alt.Chart(stocks[stocks["ticker"] == highlight]).transform_calculate(
                shown_pe=f"min(datum.trailing_pe, {AXIS_CAP})").mark_point(
                size=220, filled=True, color=HIGHLIGHT, shape="diamond").encode(
                x=alt.X("shown_pe:Q", scale=alt.Scale(domain=[0, AXIS_CAP])), y=y_axis,
                tooltip=stock_tooltip())
        st.altair_chart(layers.properties(height=alt.Step(38)), width="stretch")

        if hidden_count:
            st.caption(f"The axis stops at P/E {AXIS_CAP}: {hidden_count} stocks above it aren't "
                       "drawn (the boxes still include them).")
        st.markdown(
            "**How to read it:** a **narrow box** means the sector's stocks are priced similarly; "
            "a **wide box** means P/Es vary a lot. Dots far to the right are much more expensive "
            "than their peers. The dashed line is the whole S&P 500's median."
        )
        with st.expander("The same chart as the API draws it (PNG from `/pe/chart`)"):
            status, png = fetch("/pe/chart", {"ticker": highlight} if highlight else None)
            show_image(status, png)

    with tab_find:
        st.subheader("Find stocks in a P/E range")
        endpoint("`GET /pe` · stocks whose P/E is inside your range, cheapest first")

        c1, c2 = st.columns([2, 1])
        low, high = c1.slider("P/E range", 0.0, float(AXIS_CAP), (0.0, 20.0), step=0.5,
                              help=f"Both ends are included. Setting the top to {AXIS_CAP} "
                                   "means no upper limit.")
        sector_choice = c2.selectbox("Sector", ["All sectors", *sector_order])
        params = {"min_pe": low if low > 0 else None,
                  "max_pe": high if high < AXIS_CAP else None,
                  "sector": None if sector_choice == "All sectors" else sector_choice}
        status, body = fetch("/pe", {k: v for k, v in params.items() if v is not None})
        found = pd.DataFrame(body["data"]) if status == 200 else pd.DataFrame()
        if status != 200:
            show_error(status, body)
        elif found.empty:
            st.info("No stocks match. Try widening the P/E range or choosing another sector.")
        else:
            found["market_cap_b"] = found["market_cap"] / 1e9
            found["outlook"] = [
                "No estimate" if pd.isna(f) else ("Profits expected to grow" if f < t
                                                  else "Profits expected to fall")
                for f, t in zip(found["forward_pe"], found["trailing_pe"])
            ]
            first = found.iloc[0]
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Stocks found", len(found))
            m2.metric("Median P/E of matches", f"{found['trailing_pe'].median():.1f}")
            m3.metric("Cheapest", first["ticker"], f"P/E {first['trailing_pe']:.1f}",
                      delta_color="off")
            m4.metric("Combined market value", f"${found['market_cap_b'].sum() / 1000:,.2f}T")

            legend_pick = alt.selection_point(fields=["sector"], bind="legend")
            scatter = alt.Chart(found).mark_circle(size=70).encode(
                x=alt.X("trailing_pe:Q", title="P/E"),
                y=alt.Y("market_cap_b:Q", title="Market cap ($ billions, log scale)",
                        scale=alt.Scale(type="log")),
                color=alt.Color("sector:N", title="Sector (click to focus)"),
                opacity=alt.condition(legend_pick, alt.value(0.85), alt.value(0.08)),
                tooltip=stock_tooltip() + [alt.Tooltip("outlook:N", title="Outlook")],
            ).add_params(legend_pick).interactive()
            st.altair_chart(scatter.properties(height=420), width="stretch")
            st.caption("Scroll to zoom, drag to pan, double-click to reset. Click a sector in the "
                       "legend to focus on it. Bigger companies sit higher.")

            st.dataframe(
                found[["ticker", "name", "sector", "trailing_pe", "forward_pe", "outlook",
                       "price", "trailing_eps", "market_cap_b"]],
                hide_index=True, width="stretch",
                column_config={
                    "ticker": "Ticker", "name": "Company", "sector": "Sector",
                    "trailing_pe": st.column_config.NumberColumn(
                        "P/E", format="%.1f", help="Price ÷ profit per share, last 12 months"),
                    "forward_pe": st.column_config.NumberColumn(
                        "Forward P/E", format="%.1f",
                        help="Price ÷ analysts' expected profit per share for next year"),
                    "outlook": st.column_config.TextColumn(
                        "Outlook", help="Forward P/E below P/E means analysts expect profits "
                                        "to grow; above means they expect profits to fall"),
                    "price": st.column_config.NumberColumn("Price", format="$%.2f"),
                    "trailing_eps": st.column_config.NumberColumn(
                        "Profit per share", format="$%.2f",
                        help="Earnings per share, last 12 months"),
                    "market_cap_b": st.column_config.NumberColumn("Market cap", format="$%.1fB"),
                })
            st.markdown(
                "**A low P/E isn't automatically a bargain.** If the outlook says profits are "
                "expected to fall, last year's profit may have been a one-off, which makes the "
                "P/E look cheaper than the business really is."
            )

    with tab_compare:
        st.subheader("Is this stock cheap or expensive for its sector?")
        endpoint("`GET /pe/{ticker}` · one stock's P/E next to its sector's median")

        options = list(labels)
        default = next((i for i, label in enumerate(options) if label.startswith("AAPL ")), 0)
        ticker = labels[st.selectbox("Stock", options, index=default, key="compare_pick")]
        status, result = fetch(f"/pe/{ticker}")
        if status != 200:
            show_error(status, result)
            return

        pe, median = result["pe"], result["sector_median_pe"]
        premium = result["premium_vs_sector_pct"]
        peers = stocks[stocks["sector"] == result["sector"]]
        cheaper_than = int((peers["trailing_pe"] > pe).sum())

        m1, m2, m3, m4 = st.columns(4)
        m1.metric(f"{result['ticker']} P/E", f"{pe:.1f}")
        m2.metric(f"{result['sector']} median", f"{median:.1f}")
        m3.metric("vs its sector", f"{premium:+.1f}%",
                  help="(P/E ÷ sector median − 1) × 100. Negative = cheaper than its sector.")
        m4.metric(f"vs {INDEX_NAME} median", f"{(pe / index_median - 1) * 100:+.1f}%")

        direction = "cheaper" if premium < 0 else "more expensive"
        message = (
            f"Investors pay **\\${pe:.2f}** for every \\$1 of {result['name']}'s yearly profit. "
            f"A typical {result['sector']} stock costs **\\${median:.2f}**, so "
            f"{result['ticker']} is **{abs(premium):.1f}% {direction}** than its sector. "
            f"It's cheaper than **{cheaper_than} of the {len(peers)}** {result['sector']} "
            "stocks with a P/E."
        )
        (st.success if premium < 0 else st.warning)(message)

        x_axis = alt.X("trailing_pe:Q", title="P/E",
                       scale=alt.Scale(domain=[0, max(AXIS_CAP, pe * 1.1)]))
        dots = alt.Chart(peers[peers["ticker"] != ticker]).transform_calculate(
            jitter="random() - 0.5").mark_circle(size=60, opacity=0.5, color="#90a4ae",
                                                 clip=True).encode(
            x=x_axis, y=alt.Y("jitter:Q", axis=None, scale=alt.Scale(domain=[-1, 1])),
            tooltip=stock_tooltip())
        star = alt.Chart(peers[peers["ticker"] == ticker]).mark_point(
            size=300, filled=True, shape="diamond", color=HIGHLIGHT).encode(
            x=x_axis, y=alt.value(80), tooltip=stock_tooltip())
        chart = dots + star + median_rule(median, f"Sector median {median:.1f}")
        st.altair_chart(chart.properties(height=160), width="stretch")
        st.caption(f"Every grey dot is another {result['sector']} stock; the red diamond is "
                   f"{result['ticker']}. Hover for details.")


# --- Mock portfolio --------------------------------------------------------------

def page_portfolio():
    st.title("Mock portfolio")
    st.markdown(
        "Pick some stocks. The portfolio puts **the same dollar amount in each** on the start "
        "date and holds them (no rebalancing), then compares the result with **SPY**, a fund "
        "that tracks the whole S&P 500. Prices include dividends."
    )
    endpoint("`GET /portfolio`, `GET /portfolio/chart`, and `GET /prices` for the hover chart")

    labels = ticker_labels(all_stocks)
    defaults = [label for label in labels if label.split(" — ")[0] in ("AAPL", "MSFT", "NVDA")]
    c1, c2 = st.columns([2, 1])
    picked = c1.multiselect("Stocks in the portfolio", list(labels), default=defaults)
    start, end = date_range_input("Date range", date.today() - timedelta(days=365), date.today(),
                                  key="portfolio_dates")
    if not picked or start is None:
        st.info("Pick at least one stock and a full date range.")
        return

    tickers = [labels[p] for p in picked]
    params = {"tickers": tickers, "start": str(start), "end": str(end)}
    status, result = fetch("/portfolio", params)
    if status != 200:
        show_error(status, result)
        return

    beat = result["excess_return_pct"] >= 0
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Portfolio return", f"{result['total_return_pct']:+.2f}%",
              f"{result['excess_return_pct']:+.2f} pts vs {BENCHMARK}")
    m2.metric(f"{BENCHMARK} return", f"{result['benchmark_return_pct']:+.2f}%")
    m3.metric("Volatility (yearly)", f"{result['volatility_pct']:.1f}%",
              f"{result['volatility_pct'] - result['benchmark_volatility_pct']:+.1f} pts vs {BENCHMARK}",
              delta_color="inverse",
              help="How much the value swings day to day, scaled to a year. Higher = bumpier ride.")
    m4.metric("Worst drop", f"{result['max_drawdown_pct']:.1f}%",
              f"{result['max_drawdown_pct'] - result['benchmark_max_drawdown_pct']:+.1f} pts vs {BENCHMARK}",
              help="Largest fall from a peak to a later low (max drawdown).")
    ending = 10_000 * (1 + result["total_return_pct"] / 100)
    spy_ending = 10_000 * (1 + result["benchmark_return_pct"] / 100)
    (st.success if beat else st.warning)(
        f"**\\$10,000** invested on {result['start_date']} would be worth **\\${ending:,.0f}** on "
        f"{result['end_date']}, versus **\\${spy_ending:,.0f}** in {BENCHMARK}. The portfolio "
        f"{'beat' if beat else 'trailed'} the market by "
        f"**{abs(result['excess_return_pct']):.2f} percentage points** over "
        f"{result['trading_days']} trading days."
    )

    # Growth of $10,000, rebuilt from /prices with the same equal-weight, buy-and-hold rule
    _, prices_body = fetch("/prices", {"tickers": [*tickers, BENCHMARK],
                                       "start": result["start_date"], "end": result["end_date"]})
    prices = pd.DataFrame(prices_body.get("data", []))
    if not prices.empty:
        closes = prices.pivot(index="date", columns="ticker", values="close").sort_index().ffill()
        closes = closes[[*tickers, BENCHMARK]].dropna()
        growth = closes / closes.iloc[0]
        values = pd.DataFrame({"Portfolio": growth[tickers].mean(axis=1) * 10_000,
                               BENCHMARK: growth[BENCHMARK] * 10_000})
        long = values.reset_index().melt("date", var_name="series", value_name="value")
        st.subheader("Growth of $10,000")
        st.altair_chart(line_chart(long, "value", "Value ($)", "Line", "$,.0f"), width="stretch")
        st.caption("Hover to compare both lines on any date. Scroll to zoom, drag to pan.")

    st.subheader("What each stock contributed")
    holdings = pd.DataFrame(result["holdings"])
    holdings["direction"] = holdings["contribution_pct"].map(
        lambda c: "Added to return" if c >= 0 else "Took away from return")
    bars = alt.Chart(holdings).mark_bar().encode(
        x=alt.X("contribution_pct:Q", title="Contribution to portfolio return (pts)"),
        y=alt.Y("ticker:N", sort="-x", title=None),
        color=alt.Color("direction:N", title=None, legend=alt.Legend(orient="bottom"),
                        scale=alt.Scale(domain=["Added to return", "Took away from return"],
                                        range=[CHEAP, PRICEY])),
        tooltip=[alt.Tooltip("ticker:N", title="Ticker"), alt.Tooltip("name:N", title="Company"),
                 alt.Tooltip("return_pct:Q", title="Stock's own return (%)", format="+.2f"),
                 alt.Tooltip("contribution_pct:Q", title="Contribution (pts)", format="+.2f"),
                 alt.Tooltip("end_weight_pct:Q", title="Share of portfolio at end (%)",
                             format=".1f")],
    )
    st.altair_chart(bars.properties(height=alt.Step(28)), width="stretch")
    st.caption("Contribution = starting share × the stock's return. The bars add up to the "
               "portfolio's total return. Winners grow into a bigger share of the portfolio by "
               "the end, because nothing is rebalanced.")
    st.dataframe(
        holdings[["ticker", "name", "sector", "return_pct", "contribution_pct",
                  "start_weight_pct", "end_weight_pct"]],
        hide_index=True, width="stretch",
        column_config={
            "ticker": "Ticker", "name": "Company", "sector": "Sector",
            "return_pct": st.column_config.NumberColumn("Stock return", format="%+.2f%%"),
            "contribution_pct": st.column_config.NumberColumn("Contribution", format="%+.2f pts"),
            "start_weight_pct": st.column_config.NumberColumn("Share at start", format="%.1f%%"),
            "end_weight_pct": st.column_config.NumberColumn("Share at end", format="%.1f%%"),
        })

    with st.expander("The same chart as the API draws it (PNG from `/portfolio/chart`)"):
        status, png = fetch("/portfolio/chart", params)
        show_image(status, png)


# --- Stock prices ------------------------------------------------------------------

def page_prices():
    st.title("Stock prices")
    st.markdown("Daily closing prices, adjusted for splits and dividends.")
    endpoint("`GET /prices` · daily closes and volume for the stocks and dates you pick")

    labels = ticker_labels(all_stocks)
    defaults = [label for label in labels if label.split(" — ")[0] in ("AAPL", "MSFT")]
    c1, c2 = st.columns([2, 1])
    picked = c1.multiselect("Stocks", list(labels), default=defaults)
    with c2:
        start, end = date_range_input("Date range", date.today() - timedelta(days=365),
                                      date.today(), key="price_dates")
    add_spy = st.checkbox(f"Add {BENCHMARK} (the whole S&P 500) for comparison", value=True)
    as_change = st.toggle("Show % change from the first day", value=True,
                          help="Puts every stock on the same scale, so a $50 stock and a $500 "
                               "stock can be compared fairly.")
    if not picked or start is None:
        st.info("Pick at least one stock and a full date range.")
        return

    tickers = [labels[p] for p in picked] + ([BENCHMARK] if add_spy else [])
    status, body = fetch("/prices", {"tickers": tickers, "start": str(start), "end": str(end)})
    if status != 200:
        show_error(status, body)
        return
    prices = pd.DataFrame(body["data"])
    if prices.empty:
        st.info("No prices stored for those stocks and dates.")
        return

    prices = prices.sort_values(["ticker", "date"])
    prices["change_pct"] = prices.groupby("ticker")["close"].transform(
        lambda s: (s / s.iloc[0] - 1) * 100)
    prices["series"] = prices["ticker"]
    y, title, fmt = (("change_pct", "Change since first day (%)", "+.1f") if as_change
                     else ("close", "Closing price ($)", "$,.2f"))
    st.altair_chart(line_chart(prices, y, title, "Ticker", fmt), width="stretch")
    st.caption("Hover to compare every line on one date. Scroll to zoom, drag to pan, "
               "double-click to reset.")

    stats = prices.groupby("ticker").agg(
        first_close=("close", "first"), last_close=("close", "last"),
        high=("close", "max"), low=("close", "min"), avg_volume=("volume", "mean"),
        days=("close", "size")).reset_index()
    stats["change_pct"] = (stats["last_close"] / stats["first_close"] - 1) * 100
    st.dataframe(
        stats.sort_values("change_pct", ascending=False), hide_index=True, width="stretch",
        column_config={
            "ticker": "Ticker",
            "first_close": st.column_config.NumberColumn("First close", format="$%.2f"),
            "last_close": st.column_config.NumberColumn("Last close", format="$%.2f"),
            "change_pct": st.column_config.NumberColumn("Change", format="%+.1f%%"),
            "high": st.column_config.NumberColumn("Highest close", format="$%.2f"),
            "low": st.column_config.NumberColumn("Lowest close", format="$%.2f"),
            "avg_volume": st.column_config.NumberColumn(
                "Avg shares traded/day", format="%,.0f"),
            "days": st.column_config.NumberColumn("Trading days"),
        },
        column_order=["ticker", "first_close", "last_close", "change_pct", "high", "low",
                      "avg_volume", "days"])


# --- Browse stocks ----------------------------------------------------------------

def page_browse():
    st.title("Browse stocks")
    endpoint("`GET /sectors`, `GET /stocks`, `GET /stocks/{ticker}`")

    _, sectors_body = fetch("/sectors")
    sectors = pd.DataFrame(sectors_body)
    st.subheader("How many stocks are in each sector?")
    bars = alt.Chart(sectors).mark_bar(color="#5b8def").encode(
        x=alt.X("stocks:Q", title="Number of stocks"),
        y=alt.Y("sector:N", sort="-x", title=None),
        tooltip=[alt.Tooltip("sector:N", title="Sector"), alt.Tooltip("stocks:Q", title="Stocks")],
    )
    st.altair_chart(bars.properties(height=alt.Step(28)), width="stretch")

    st.subheader("All stocks")
    choice = st.selectbox("Sector", ["All sectors", *sorted(sectors["sector"].dropna())],
                          key="browse_sector")
    if choice == "All sectors":
        table = all_stocks
    else:
        _, body = fetch("/stocks", {"sector": choice})
        table = pd.DataFrame(body["data"])
        table["market_cap_b"] = table["market_cap"] / 1e9
    st.dataframe(
        table[["ticker", "name", "sector", "sub_industry", "price", "market_cap_b",
               "trailing_pe", "forward_pe", "trailing_eps"]],
        hide_index=True, width="stretch",
        column_config={
            "ticker": "Ticker", "name": "Company", "sector": "Sector",
            "sub_industry": "Sub-industry",
            "price": st.column_config.NumberColumn("Price", format="$%.2f"),
            "market_cap_b": st.column_config.NumberColumn(
                "Market cap", format="$%.1fB", help="Price × number of shares"),
            "trailing_pe": st.column_config.NumberColumn(
                "P/E", format="%.1f", help="Blank = no usable P/E (zero or negative earnings)"),
            "forward_pe": st.column_config.NumberColumn("Forward P/E", format="%.1f"),
            "trailing_eps": st.column_config.NumberColumn("Profit per share", format="$%.2f"),
        })
    st.caption(f"{len(table)} stocks. Click a column header to sort.")

    st.subheader("Look up one stock")
    labels = ticker_labels(all_stocks)
    ticker = labels[st.selectbox("Stock", list(labels), key="browse_pick")]
    status, stock = fetch(f"/stocks/{ticker}")
    if status != 200:
        show_error(status, stock)
        return
    st.markdown(f"### {stock['name']} ({stock['ticker']})")
    st.caption(f"{stock['sector']} · {stock['sub_industry']}")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Share price", f"${stock['price']:,.2f}" if stock["price"] is not None else "—")
    m2.metric("Market cap", f"${stock['market_cap'] / 1e9:,.1f}B"
              if stock["market_cap"] is not None else "—")
    m3.metric("P/E", f"{stock['trailing_pe']:.1f}" if stock["trailing_pe"] is not None else "None",
              help="None means earnings are zero or negative, so P/E isn't meaningful.")
    m4.metric("Profit per share (12 mo)", f"${stock['trailing_eps']:,.2f}"
              if stock["trailing_eps"] is not None else "—")


# --- Data & status -----------------------------------------------------------------

def page_data():
    st.title("Data & status")

    st.subheader("API health")
    endpoint("`GET /health`")
    if health_status == 200:
        st.success(f"Status: **{health['status']}** · version {health['version']} · {API_URL}")
    else:
        show_error(health_status, health)

    st.subheader("Refresh from Yahoo Finance")
    endpoint("`POST /stocks/refresh` · downloads, cleans, and stores fresh data")
    tickers_text = st.text_input("Tickers (comma-separated). Leave blank for the full S&P 500.",
                                 placeholder="AAPL, MSFT, NVDA")
    period = st.selectbox("Price history", ["1mo", "3mo", "6mo", "1y", "2y", "5y"], index=3)
    if not tickers_text.strip():
        st.caption("The full S&P 500 takes about 4 minutes.")
    if st.button("Refresh data", type="primary"):
        tickers = [t.strip() for t in tickers_text.split(",") if t.strip()] or None
        with st.spinner("Downloading from Yahoo Finance..."):
            status, report = post("/stocks/refresh", json={"tickers": tickers, "period": period})
        if status != 200:
            show_error(status, report)
        else:
            st.success(f"Stored **{report['stocks_stored']}** stocks and "
                       f"**{report['prices_stored']:,}** daily prices "
                       f"({report['tickers_requested']} tickers requested).")
            show_cleaning("Fundamentals cleaning", report["fundamentals_report"])
            show_cleaning("Prices cleaning", report["prices_report"])

    st.subheader("Upload a CSV")
    endpoint("`POST /upload/stocks`, `POST /upload/prices` · cleans and stores your file")
    kind = st.radio("What's in the file?", ["Stocks (fundamentals)", "Daily prices"],
                    horizontal=True)
    path, columns = (("/upload/stocks", STOCK_COLUMNS) if kind.startswith("Stocks")
                     else ("/upload/prices", PRICE_COLUMNS))
    st.caption("Required columns: " + ", ".join(f"`{c}`" for c in columns))
    file = st.file_uploader("CSV file", type=["csv"])
    if file is not None and st.button("Upload"):
        status, report = post(path, files={"file": (file.name, file.getvalue(), "text/csv")})
        if status != 200:
            show_error(status, report)
        else:
            st.success(f"Stored **{report['rows_stored']:,}** rows from `{report['filename']}`.")
            show_cleaning("Cleaning report", report["cleaning_report"])


def show_cleaning(title, report):
    """Show a cleaning report (step -> rows affected) as a small table."""
    st.markdown(f"**{title}**")
    st.dataframe(pd.DataFrame(list(report.items()), columns=["Step", "Rows"]),
                 hide_index=True)

def page_sector_performance():
    st.title("Sector vs. S&P 500")

    st.markdown(
        "Compare the performance of S&P 500 sectors against SPY. "
        "Each sector is an equal-weighted buy-and-hold portfolio "
        "of its available constituent stocks."
    )

    endpoint("`GET /sector-performance`")

    start, end = date_range_input(
        "Date range",
        date.today() - timedelta(days=365),
        date.today(),
        key="sector_dates"
    )

    if start is None:
        st.info("Select a complete date range.")
        return

    status, result = fetch(
        "/sector-performance",
        {"start": str(start), "end": str(end)}
    )

    if status != 200:
        show_error(status, result)
        return

    sectors = pd.DataFrame(result["sectors"])

    if sectors.empty:
        st.info("No sector data available.")
        return

    best = sectors.iloc[0]
    worst = sectors.iloc[-1]

    c1, c2, c3 = st.columns(3)

    c1.metric(
        "Best performing sector",
        best["sector"],
        f"{best['excess_return_pct']:+.2f} pts vs SPY"
    )

    c2.metric(
        "Worst performing sector",
        worst["sector"],
        f"{worst['excess_return_pct']:+.2f} pts vs SPY"
    )

    c3.metric(
        "Sectors analyzed",
        len(sectors)
    )

    st.subheader("Sector Returns vs. S&P 500")

    chart_data = sectors.melt(
        id_vars=["sector"],
        value_vars=["return_pct", "benchmark_return_pct"],
        var_name="series",
        value_name="value"
    )

    chart_data["series"] = chart_data["series"].map({
        "return_pct": "Sector",
        "benchmark_return_pct": "S&P 500 (SPY)"
    })

    chart = alt.Chart(chart_data).mark_bar().encode(
        x=alt.X("value:Q", title="Return (%)"),
        y=alt.Y("sector:N", sort="-x", title=None),
        color=alt.Color(
            "series:N",
            scale=alt.Scale(
                domain=["Sector", "S&P 500 (SPY)"],
                range=[CHEAP, "#64748b"]
            ),
            title=None
        ),
        yOffset="series:N",
        tooltip=[
            alt.Tooltip("sector:N", title="Sector"),
            alt.Tooltip("series:N", title="Comparison"),
            alt.Tooltip(
                "value:Q",
                title="Return (%)",
                format="+.2f"
            )
        ]
    )

    st.altair_chart(
        chart.properties(height=alt.Step(45)),
        width="stretch"
    )

    st.subheader("Sector Performance Summary")

    st.dataframe(
        sectors[
            [
                "sector",
                "stock_count",
                "return_pct",
                "benchmark_return_pct",
                "excess_return_pct",
                "start_date",
                "end_date"
            ]
        ].rename(columns={
            "sector": "Sector",
            "stock_count": "Stocks",
            "return_pct": "Sector Return (%)",
            "benchmark_return_pct": "SPY Return (%)",
            "excess_return_pct": "Difference (pts)",
            "start_date": "Start Date",
            "end_date": "End Date"
        }),
        hide_index=True,
        width="stretch",
        column_config={
            "Sector Return (%)":
                st.column_config.NumberColumn(format="%+.2f%%"),
            "SPY Return (%)":
                st.column_config.NumberColumn(format="%+.2f%%"),
            "Difference (pts)":
                st.column_config.NumberColumn(format="%+.2f")
        }
    )

    st.caption(
        "Positive differences indicate sector outperformance. "
        "Negative differences indicate underperformance. "
        "Returns are equal-weighted and include dividends."
    )


PAGES = {"P/E multiples": page_pe, "Mock portfolio": page_portfolio, "Stock prices": page_prices,
         "Browse stocks": page_browse, "Data & status": page_data, "Sector vs. S&P 500": page_sector_performance,
         "Momentum slicing": lambda: render_momentum(API_URL)}
PAGES[page]()
