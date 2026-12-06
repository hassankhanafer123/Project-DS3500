from data_pipeline import build_pe_chart, chart_to_png

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def chart_texts(fig):
    """Return every text label drawn on a figure's axes."""
    return [t.get_text() for ax in fig.axes for t in ax.texts]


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
