"""Both transports decode response text the same way."""

from __future__ import annotations

from unittest.mock import Mock

import pytest
import requests

from degiro_connector.quotecast.transport import HttpQuotecastTransport
from degiro_connector.trading.models.session import TradingSession
from degiro_connector.trading.transport import AuthMode, TradingTransport

pytestmark = [pytest.mark.trading, pytest.mark.quotecast]


@pytest.mark.parametrize(
    ("content_type", "content", "expected"),
    [
        ("text/csv", "Société €".encode("utf-8"), "Société €"),
        ("text/csv", "Société".encode("latin-1"), "Société"),
        ("text/csv; charset=ISO-8859-1", b"\xc3\xa9", "Ã©"),
        ("text/csv; charset=utf-8", b"\xc3\xa9", "é"),
    ],
    ids=["undeclared-utf8", "undeclared-latin1", "declared-latin1", "declared-utf8"],
)
def test_text_keeps_accents(content_type: str, content: bytes, expected: str) -> None:
    response = requests.Response()
    response.status_code = 200
    response._content = content
    response.headers["Content-Type"] = content_type
    response.encoding = requests.utils.get_encoding_from_headers(response.headers)
    http_session = Mock(spec=requests.Session, headers={})
    http_session.request.return_value = response

    trading = TradingTransport(
        TradingSession(session_id="S"), http_session=http_session
    )
    quotecast = HttpQuotecastTransport(http_session=http_session)

    url = "https://example.test/report"
    assert trading.request("GET", url, auth=AuthMode.COOKIE).text == expected
    assert quotecast.request("GET", url).text == expected
