import logging
import os

from degiro_connector.quotecast import QuotecastClient

logging.basicConfig(level=logging.INFO)

user_token = int(os.environ["DEGIRO_USER_TOKEN"])

with QuotecastClient(user_token=user_token) as client:
    with client.open_stream() as stream:
        session_id = stream.connect()
        print("You are now connected, session_id received:", bool(session_id))
