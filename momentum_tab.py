"""
Streamlit section for momentum slicing (feature 1 in the README).
Owner: Neel Gupta, branch feature/momentum

app.py calls render_momentum() for the "Momentum slicing" sidebar section.
"""
from __future__ import annotations

import os
import time

import altair as alt
import pandas as pd
import requests
import streamlit as st

DEFAULT_API_URL = os.getenv("API_URL", "http://127.0.0.1:8000")

LOOKBACKS = {  # label -> (lookback trading days, skip trading days, phrase for the summary)
    "1 month": (21, 0, "Over the last month"),
    "3 months": (63, 0, "Over the last 3 months"),
    "6 months": (126, 0, "Over the last 6 months"),
    "12 months": (252, 0, "Over the last 12 months"),
    "12-1 (12 months, skip the latest month)": (252, 21, "Over the 12 months ending a month ago"),
}
BACKTESTS = {"Off": 0, "1 month ago": 21, "3 months ago": 63, "6 months ago": 126}
SLICE_NAMES = {2: "half", 3: "third", 4: "quarter", 5: "fifth", 6: "sixth",
               7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth"}
# Diverging red (weakest) -> gray -> blue (strongest), one set per Streamlit theme.
# Red/blue instead of red/green so colorblind readers can tell the ends apart; every
# adjacent pair was checked for color-vision-deficiency separation against its background.
BUCKET_STOPS = {
    "light": ["#b0172e", "#ee6a3a", "#a3a3a3", "#3a8fd9", "#2149a8"],
    "dark": ["#f53d6a", "#c99018", "#6c6c6c", "#1fa2de", "#8a72ff"],
}


def fetch_momentum(api_url: str, params: dict):
    """Call GET /momentum. Returns (data, error message, HTTP status, seconds taken)."""
    started = time.perf_counter()
    try:
        resp = requests.get(f"{api_url.rstrip('/')}/momentum", params=params, timeout=60)
    except requests.RequestException:
        return None, f"Can't reach the API at {api_url}. Start it with `python -m uvicorn main:app --reload`.", None, 0.0
    seconds = time.perf_counter() - started
    try:
        body = resp.json()
    except ValueError:
        body = {"detail": resp.text}
    if resp.status_code != 200:
        detail = body.get("detail") if isinstance(body, dict) else body
        if isinstance(detail, list):  # FastAPI's 422 validation errors
            detail = "; ".join(
                f"{e.get('loc', ['?'])[-1]}: {e.get('msg')}" if isinstance(e, dict) else str(e) for e in detail
            )
        return None, f"The API returned {resp.status_code}: {detail}", resp.status_code, seconds
    return body, None, 200, seconds


def _theme() -> str:
    try:
        return "dark" if st.context.theme.type == "dark" else "light"
    except AttributeError:  # older Streamlit without st.context.theme
        return "light"


def _bucket_colors(n: int) -> list[str]:
    """n colors from the theme's diverging stops: B1 = red end, Bn = blue end."""
    stops = [tuple(int(h[i:i + 2], 16) for i in (1, 3, 5)) for h in BUCKET_STOPS[_theme()]]
    colors = []
    for i in range(n):
        pos = i / (n - 1) * (len(stops) - 1) if n > 1 else len(stops) - 1
        lo = min(int(pos), len(stops) - 2)
        f = pos - lo
        a, b = stops[lo], stops[lo + 1]
        colors.append("#" + "".join(f"{round(x + (y - x) * f):02x}" for x, y in zip(a, b)))
    return colors


def _pct(value) -> str:
    return "—" if value is None or pd.isna(value) else f"{value:+.1%}"


def _moved(value) -> str:
    if value is None or pd.isna(value):
        return "had no data"
    return f"rose {value:.1%}" if value >= 0 else f"fell {abs(value):.1%}"


def _nice_date(iso: str) -> str:
    day = pd.Timestamp(iso)
    return f"{day:%b} {day.day}, {day.year}"


def render_momentum(api_url: str = DEFAULT_API_URL) -> None:
    """Draw the Momentum slicing section."""
    st.header("Momentum slicing")
    st.caption(
        "Ranks every S&P 500 stock by its past return, then splits the index into "
        "equal-sized buckets from weakest (B1) to strongest momentum."
    )

    c1, c2, c3, c4 = st.columns(4)
    lookback_label = c1.selectbox(
        "Lookback", list(LOOKBACKS), index=2, key="mom_lookback",
        help="How far back to measure each stock's return. 12-1 skips the latest month, because "
             "one-month returns tend to reverse. The 12-month options need two years of prices "
             "(python pipeline.py -p 2y).",
    )
    n_buckets = c2.slider("Buckets", 2, 10, 5, key="mom_buckets", help="5 = quintiles, 10 = deciles.")
    top_n = c3.slider("Leaders and laggards", 5, 25, 10, key="mom_top_n")
    backtest_label = c4.selectbox(
        "Backtest from", list(BACKTESTS), index=2, key="mom_backtest",
        help="Form the buckets this long ago, using only prices known then, and see how they did since.",
    )

    lookback, skip, phrase = LOOKBACKS[lookback_label]
    params = {"lookback": lookback, "skip": skip, "buckets": n_buckets, "top_n": top_n,
              "holding": BACKTESTS[backtest_label]}

    with st.spinner("Ranking the S&P 500…"):
        data, error, status, seconds = fetch_momentum(api_url, params)
    if error:
        (st.warning if status == 400 else st.error)(error)
        return

    source = "⚡ Served from the API cache" if data.get("cached") else "Computed fresh"
    st.caption(
        f"Returns from {_nice_date(data['window_start'])} to {_nice_date(data['window_end'])}, prices as of "
        f"{_nice_date(data['as_of'])}. {source} in {seconds * 1000:.0f} ms."
    )

    buckets = pd.DataFrame(data["buckets"])
    buckets["name"] = "B" + buckets["bucket"].astype(str)
    order = [f"B{i}" for i in range(1, n_buckets + 1)]
    colors = _bucket_colors(n_buckets)
    palette = alt.Scale(domain=order, range=colors)
    top_avg, bottom_avg = buckets["avg_momentum"].iloc[-1], buckets["avg_momentum"].iloc[0]

    part = SLICE_NAMES.get(n_buckets, "bucket")
    summary = (
        f"{phrase}, the strongest {part} of the S&P 500 {_moved(top_avg)} on average and the weakest "
        f"{part} {_moved(bottom_avg)}, a gap of {abs(data['spread'] or 0) * 100:.1f} percentage points."
    )
    if data["leaders"] and data["laggards"]:
        lead, lag = data["leaders"][0], data["laggards"][0]
        summary += f" {lead['ticker']} led at {_pct(lead['momentum'])}; {lag['ticker']} trailed at {_pct(lag['momentum'])}."
    st.info(summary)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Stocks ranked", data["n_stocks"], help=f"{data['n_excluded']} skipped for missing prices.")
    m2.metric(f"B{n_buckets} average return", _pct(top_avg))
    m3.metric("B1 average return", _pct(bottom_avg))
    m4.metric(f"Spread, B{n_buckets} minus B1", _pct(data["spread"]))

    left, right = st.columns(2)
    with left:
        st.markdown("**Average return by bucket**")
        st.altair_chart(
            alt.Chart(buckets).mark_bar().encode(
                x=alt.X("name:N", sort=order, title="Bucket (B1 = weakest)"),
                y=alt.Y("avg_momentum:Q", title="Average return over the lookback", axis=alt.Axis(format="%")),
                color=alt.Color("name:N", scale=palette, legend=None),
                tooltip=[
                    alt.Tooltip("label:N", title="Bucket"),
                    alt.Tooltip("count:Q", title="Stocks"),
                    alt.Tooltip("avg_momentum:Q", title="Average", format=".1%"),
                    alt.Tooltip("median_momentum:Q", title="Median", format=".1%"),
                ],
            ).properties(height=320)
        )
    with right:
        st.markdown(f"**Top {top_n} leaders and laggards**")
        movers = pd.concat([
            pd.DataFrame(data["leaders"]).assign(group="Leader"),
            pd.DataFrame(data["laggards"]).assign(group="Laggard"),
        ]).drop_duplicates("ticker")
        st.altair_chart(
            alt.Chart(movers).mark_bar().encode(
                x=alt.X("momentum:Q", title="Return over the lookback", axis=alt.Axis(format="%")),
                y=alt.Y("ticker:N", sort="-x", title=None, axis=alt.Axis(labelOverlap=False)),
                color=alt.Color(
                    "group:N",
                    scale=alt.Scale(domain=["Leader", "Laggard"], range=[colors[-1], colors[0]]),
                    legend=alt.Legend(title=None, orient="bottom"),
                ),
                tooltip=[
                    alt.Tooltip("ticker:N", title="Ticker"),
                    alt.Tooltip("momentum:Q", title="Return", format=".1%"),
                    alt.Tooltip("bucket:Q", title="Bucket"),
                    alt.Tooltip("rank:Q", title="Rank"),
                ],
            ).properties(height=max(320, 22 * len(movers)))
        )

    st.markdown("**Did past winners keep winning?**")
    backtest = data.get("backtest")
    if not backtest:
        st.info(data.get("backtest_note") or "Pick a backtest start to see how the buckets did afterwards.")
    else:
        paths = pd.DataFrame(backtest["paths"])
        paths["date"] = pd.to_datetime(paths["date"])
        paths["name"] = "B" + paths["bucket"].astype(str)
        weeks = 1 if backtest["holding"] <= 21 else 2 if backtest["holding"] <= 63 else 4
        text_color = "#fafafa" if _theme() == "dark" else "#31333f"
        base = alt.Chart(paths).encode(
            x=alt.X("date:T", title=None,
                    axis=alt.Axis(format="%b %-d", labelAngle=0, tickCount={"interval": "week", "step": weeks})),
            y=alt.Y("value:Q", title="Value of $100 invested", scale=alt.Scale(zero=False, nice=False, padding=12)),
            color=alt.Color("name:N", scale=palette, sort=order, legend=alt.Legend(title="Bucket", orient="bottom", direction="horizontal")),
        )
        lines = base.mark_line(strokeWidth=2)
        # name each line at its right end so identity never rests on color alone;
        # labels are nudged apart when lines finish close together
        last = paths.sort_values("date").groupby("name").tail(1).sort_values("value").reset_index(drop=True)
        span = paths["value"].max() - paths["value"].min()
        gap = max(span, 1) / 16
        last["label_y"] = last["value"]
        for i in range(1, len(last)):
            last.loc[i, "label_y"] = max(last.loc[i, "value"], last.loc[i - 1, "label_y"] + gap)
        end_dots = alt.Chart(last).mark_point(filled=True, size=40, opacity=1).encode(
            x="date:T", y="value:Q", color=alt.Color("name:N", scale=palette, sort=order, legend=None))
        end_labels = alt.Chart(last).mark_text(align="left", dx=8, fontSize=12, fontWeight="bold").encode(
            x="date:T", y="label_y:Q", text="name:N", color=alt.value(text_color))
        # crosshair: hovering anywhere shows every bucket's value on that date
        hover = alt.selection_point(fields=["date"], nearest=True, on="pointerover", empty=False, clear="pointerout")
        rule = alt.Chart(paths).transform_pivot("name", value="value", groupby=["date"]).mark_rule(
            color="gray", strokeWidth=1).encode(
            x="date:T",
            opacity=alt.condition(hover, alt.value(0.6), alt.value(0)),
            tooltip=[alt.Tooltip("date:T", title="Date", format="%b %-d, %Y")]
            + [alt.Tooltip(f"{name}:Q", title=name, format="$.2f") for name in reversed(order)],
        ).add_params(hover)
        st.altair_chart(
            alt.layer(lines, rule, end_dots, end_labels).properties(height=400, padding={"right": 30}),
            use_container_width=True,
        )
        spread = backtest["spread"]
        verdict = ("past winners kept winning" if spread is not None and spread > 0
                   else "past losers caught up" if spread is not None else "the result is unclear")
        st.caption(
            f"Buckets formed on {_nice_date(backtest['formation_date'])} using only prices known that day, then "
            f"held to {_nice_date(backtest['end_date'])} with equal weights, no rebalancing and no trading costs. "
            f"Since then the strongest bucket minus the weakest returned {_pct(spread)}: {verdict}."
        )

    st.markdown("**Full ranking**")
    rankings = pd.DataFrame(data["rankings"])
    options = ["All stocks"] + [f"B{i}" for i in range(n_buckets, 0, -1)]
    choice = st.selectbox("Show", options, key=f"mom_slice_{n_buckets}")
    view = rankings if choice == "All stocks" else rankings[rankings["bucket"] == int(choice[1:])]
    st.dataframe(
        view.assign(momentum=view["momentum"] * 100),
        hide_index=True,
        column_config={
            "rank": st.column_config.NumberColumn("Rank"),
            "ticker": st.column_config.TextColumn("Ticker"),
            "momentum": st.column_config.NumberColumn("Return (%)", format="%.1f"),
            "bucket": st.column_config.NumberColumn("Bucket"),
        },
    )
    st.download_button(
        "Download this slice as CSV",
        view.to_csv(index=False),
        file_name=f"momentum_{lookback}d_{choice.replace(' ', '_').lower()}.csv",
        mime="text/csv",
        key="mom_download",
    )

    with st.expander("How this is calculated"):
        st.markdown(
            "- **Momentum** = price at the end of the window ÷ price at the start − 1, using the split- and "
            "dividend-adjusted closes in the `prices` table. With 12-1, the window ends a month before the latest price.\n"
            "- **Buckets**: stocks are ranked and cut into equal-sized groups with `pd.qcut`; B1 is the weakest.\n"
            "- **Backtest**: buckets are formed in the past using only prices known then, and $100 is split "
            "equally across each bucket's stocks.\n"
            "- **Limits**: today's S&P 500 members only (survivorship bias), one backtest period, no trading "
            "costs. Results are cached for 5 minutes and cleared whenever the data is refreshed. Not investment advice."
        )
