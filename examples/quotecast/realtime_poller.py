import logging
import os

from degiro_connector.quotecast import MetricType, QuoteSnapshot, QuotecastClient

logging.basicConfig(level=logging.INFO)

user_token = int(os.environ["DEGIRO_USER_TOKEN"])
snapshot = QuoteSnapshot()

with QuotecastClient(user_token=user_token) as client:
    with client.open_stream() as stream:
        stream.subscribe(
            {
                "AAPL.BATS,E": [
                    MetricType.LastDate,
                    MetricType.LastTime,
                    MetricType.LastPrice,
                    MetricType.LastVolume,
                ],
            }
        )

        try:
            for batch in stream.iter_batches(auto_reconnect=True):
                if batch.metrics or batch.unregistered:
                    snapshot = snapshot.apply(batch)
                    print(snapshot.to_rows())
        except KeyboardInterrupt:
            print("KeyboardInterrupt")
