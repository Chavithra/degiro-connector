import logging
import os

from degiro_connector.quotecast import (
    ChartRequest,
    Interval,
    QuotecastClient,
    SeriesSpec,
)

logging.basicConfig(level=logging.INFO)

user_token = int(os.environ["DEGIRO_USER_TOKEN"])
chart_request = ChartRequest(
    series=[
        SeriesSpec.info("360148977"),
        SeriesSpec.price("360148977"),
        SeriesSpec.ohlc("360148977"),
        SeriesSpec.volume("360148977"),
    ],
    period=Interval.P1D,
    resolution=Interval.PT60M,
    culture="fr-FR",
    tz="Europe/Paris",
)

with QuotecastClient(user_token=user_token) as client:
    chart = client.charts.get(chart_request)

for series in chart.series:
    print(series)
