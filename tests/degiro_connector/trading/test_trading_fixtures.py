# IMPORTATIONS STANDARD
import logging
import re

import pytest
import urllib3

from degiro_connector.trading.api import API as TradingAPI

logging.basicConfig(level=logging.FATAL)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


# TESTS FIXTURES
@pytest.mark.trading
def test_fixture_trading(trading):
    assert isinstance(trading, TradingAPI)


@pytest.mark.network
@pytest.mark.trading
def test_fixture_trading_connected(trading_connected):
    session_id = trading_connected.connection_storage.session_id

    assert isinstance(session_id, str)
    # The suffix is the name of the server: its length varies
    assert re.fullmatch(r"[0-9A-F]{32}\..+", session_id)
