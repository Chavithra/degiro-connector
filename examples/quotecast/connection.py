import logging
import os

from degiro_connector.quotecast.tools.ticker_fetcher import QuotecastSession

logging.basicConfig(level=logging.INFO)

user_token = int(os.environ["DEGIRO_USER_TOKEN"])

with QuotecastSession(user_token=user_token) as qc:
    session_id = qc.connect()
    print("You are now connected, session_id received:", bool(session_id))
