"""Box plot of P/E by sector, with an optional highlighted stock."""
import io
import logging

import matplotlib

matplotlib.use("Agg")  # draw to memory; no window (the API runs without a screen)
import matplotlib.pyplot as plt

from .pe_multiples import INDEX_NAME, PE, compare_stock, sector_pe_summary, with_pe

logger = logging.getLogger(__name__)

HIGHLIGHT_COLOR = "#d62728"


def build_pe_chart(stocks, ticker=None, cap=100):
    """Return a matplotlib Figure: one box per sector (cheapest on top), axis cut at cap.

    Boxes are computed from all stocks; only the axis stops at cap, and the
    number of stocks beyond it is written on the chart.
    """
    stock = compare_stock(stocks, ticker) if ticker is not None else None  # LookupError / ValueError
    df = with_pe(stocks)
    summary = sector_pe_summary(stocks)
    sectors = summary.loc[summary["sector"] != INDEX_NAME, "sector"].tolist()
    index_median = float(summary.loc[summary["sector"] == INDEX_NAME, "median_pe"].iloc[0])

    fig, ax = plt.subplots(figsize=(10, 6))
    groups = [df.loc[df["sector"] == s, PE] for s in sectors]
    ax.boxplot(groups, orientation="horizontal", tick_labels=sectors, widths=0.6,
               flierprops={"markersize": 3, "alpha": 0.5})
    ax.invert_yaxis()  # cheapest sector at the top
    ax.axvline(index_median, color="gray", linestyle="--", linewidth=1,
               label=f"{INDEX_NAME} median {index_median:.1f}")
    ax.legend(loc="upper right", fontsize=8)
    ax.set_xlim(0, cap)
    ax.set_xlabel("P/E (price / earnings per share, last 12 months)")
    ax.set_title("S&P 500 P/E by sector")

    hidden = int((df[PE] > cap).sum())
    if hidden:
        label = "stock" if hidden == 1 else "stocks"
        ax.text(0.99, 0.01, f"{hidden} {label} with P/E above {cap} not shown",
                transform=ax.transAxes, ha="right", va="bottom", fontsize=8, color="gray")

    if stock is not None:
        y = sectors.index(stock["sector"]) + 1
        x = min(stock["pe"], cap)
        ax.plot(x, y, "o", color=HIGHLIGHT_COLOR, markersize=9, zorder=3, clip_on=False)
        off_axis = stock["pe"] > cap
        arrow = " →" if off_axis else ""
        ax.annotate(f"{stock['ticker']} {stock['pe']:.1f}{arrow}", (x, y),
                    xytext=(-6 if off_axis else 6, 6), ha="right" if off_axis else "left",
                    textcoords="offset points", color=HIGHLIGHT_COLOR, fontweight="bold",
                    bbox={"facecolor": "white", "edgecolor": "none", "pad": 1})

    fig.tight_layout()
    logger.debug("Built P/E chart: sectors=%d hidden=%d ticker=%s", len(sectors), hidden, ticker)
    return fig


def chart_to_png(fig):
    """Render a Figure to PNG bytes and free its memory."""
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", dpi=120)
    plt.close(fig)
    return buffer.getvalue()
