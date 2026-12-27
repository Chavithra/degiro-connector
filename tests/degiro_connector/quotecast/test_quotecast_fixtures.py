# IMPORTATIONS STANDARD
import logging

import pytest
import urllib3

# SETUP LOGGING
logging.basicConfig(level=logging.FATAL)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# TESTS FIXTURES
@pytest.mark.quotecast
@pytest.mark.network
def test_fixture_quotecast_session_id(quotecast_session_id):
    assert isinstance(quotecast_session_id, str)
    assert len(quotecast_session_id) == 36
