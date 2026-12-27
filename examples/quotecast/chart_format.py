import logging
import os

from degiro_connector.quotecast.models.chart import ChartRequest, Interval
from degiro_connector.quotecast.tools.chart_fetcher import ChartFetcher
from degiro_connector.quotecast.tools.series_formatter import SeriesFormatter

logging.basicConfig(level=logging.INFO)

user_token = int(os.environ["DEGIRO_USER_TOKEN"])
chart_request = ChartRequest(
    culture="fr-FR",
    period=Interval.P1D,
    requestid="1",
    resolution=Interval.PT60M,
    series=[
        "issueid:360148977",
        "price:issueid:360148977",
        "ohlc:issueid:360148977",
        "volume:issueid:360148977",
    ],
    tz="Europe/Paris",
)

with ChartFetcher(user_token=user_token) as chart_fetcher:
    chart = chart_fetcher.get_chart(
        chart_request=chart_request,
        raw=False,
    )

for series in chart.series:
    df = SeriesFormatter.format_series(series=series)
    print(df)
