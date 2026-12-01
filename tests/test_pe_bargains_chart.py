import pandas as pd
import pytest

from data_pipeline import build_pe_chart, chart_to_png, sector_bargains

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def toy_sector():
    """Five made-up Tech stocks with P/E 10..50, so the sector median is 30."""
    return pd.DataFrame({
        "ticker": ["AAA", "BBB", "CCC", "DDD", "EEE"],
        "name": list("ABCDE"),
        "sector": ["Tech"] * 5,
        "trailing_pe": [50.0, 10.0, 30.0, 20.0, 40.0],
    })


def chart_texts(fig):
    """Return every text label drawn on a figure's axes."""
    return [t.get_text() for ax in fig.axes for t in ax.texts]


# --- Sector bargains ---

def test_bargains_are_below_median_and_cheapest_first():
    result = sector_bargains(toy_sector())
    assert result["ticker"].tolist() == ["BBB", "DDD"]  # 10 and 20; 30 is the median, not below it
    assert result["sector_median_pe"].tolist() == [30.0, 30.0]
    assert result["premium_vs_sector_pct"].tolist() == pytest.approx([-66.67, -33.33])


def test_bargains_top_limits_each_sector():
    assert sector_bargains(toy_sector(), top=1)["ticker"].tolist() == ["BBB"]


def test_bargains_measure_each_stock_against_its_own_sector(stocks_df):
    result = sector_bargains(stocks_df)
    by_sector = result.groupby("sector")["ticker"].apply(list).to_dict()
    # Fixture has 2-3 P/E stocks per sector, so exactly one sits below each median
    assert by_sector == {
        "Consumer Discretionary": ["AMZN"],
        "Energy": ["CVX"],
        "Financials": ["JPM"],
        "Health Care": ["PFE"],
        "Information Technology": ["NVDA"],
    }
    assert "INTC" not in result["ticker"].tolist()


def test_bargains_one_sector_and_unknown_sector(stocks_df):
    assert sector_bargains(stocks_df, sector="Energy")["ticker"].tolist() == ["CVX"]
    with pytest.raises(LookupError, match="Sector not found"):
        sector_bargains(stocks_df, sector="Crypto")


def test_bargains_endpoint(client, uploaded):
    response = client.get("/pe/bargains", params={"sector": "Information Technology"})
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["sector"] == "Information Technology"
    assert body[0]["sector_median_pe"] == pytest.approx(25.43, abs=0.01)
    assert [b["ticker"] for b in body[0]["bargains"]] == ["NVDA"]
    assert client.get("/pe/bargains", params={"sector": "Crypto"}).status_code == 404
    assert client.get("/pe/bargains", params={"top": 0}).status_code == 422


# --- P/E chart ---

def test_chart_reports_hidden_outliers(stocks_df):
    fig = build_pe_chart(stocks_df)
    assert "1 stock with P/E above 100 not shown" in chart_texts(fig)  # Tesla, 454.6
    assert fig.axes[0].get_xlim() == (0, 100)
    chart_to_png(fig)


def test_chart_highlights_stock_including_off_axis(stocks_df):
    fig = build_pe_chart(stocks_df, ticker="nvda")
    assert "NVDA 16.3" in chart_texts(fig)
    chart_to_png(fig)
    fig = build_pe_chart(stocks_df, ticker="TSLA")
    assert "TSLA 454.6 →" in chart_texts(fig)  # drawn at the edge with an arrow
    chart_to_png(fig)


def test_chart_png_is_a_real_image(stocks_df):
    png = chart_to_png(build_pe_chart(stocks_df))
    assert png.startswith(PNG_SIGNATURE)


def test_chart_endpoint(client, uploaded):
    response = client.get("/pe/chart", params={"ticker": "NVDA"})
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(PNG_SIGNATURE)
    assert client.get("/pe/chart", params={"ticker": "NOPE"}).status_code == 404
    assert client.get("/pe/chart", params={"ticker": "INTC"}).status_code == 400
