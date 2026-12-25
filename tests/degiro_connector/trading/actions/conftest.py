import pytest

from degiro_connector.trading.models.credentials import Credentials


@pytest.fixture(scope="module")
def credentials() -> Credentials:
    """Fake credentials: the tests of this folder never reach the network."""

    return Credentials(int_account=1, username="unused", password="unused")
