import logging
import os

from degiro_connector.quotecast.models.metric import MetricType
from degiro_connector.quotecast.tools.ticker_fetcher import QuotecastSession
from degiro_connector.quotecast.tools.ticker_to_df import TickerToDF

logging.basicConfig(level=logging.INFO)

user_token = int(os.environ["DEGIRO_USER_TOKEN"])
ticker_to_df = TickerToDF()

with QuotecastSession(user_token=user_token) as qc:
    qc.subscribe(
        {
            "AAPL.BATS,E": [
                MetricType.LastDate,
                MetricType.LastTime,
                MetricType.LastPrice,
                MetricType.LastVolume,
            ],
        }
    )
    ticker = qc.poll()
    df = ticker_to_df.parse(ticker=ticker)
    print(df)
