from unittest.mock import Mock

import pytest
import requests

from degiro_connector.core.constants import headers as default_headers
from degiro_connector.core.exceptions import (
    DeGiroAuthError,
    DeGiroHTTPError,
    DeGiroTransportError,
    DeGiroValidationError,
    SessionExpiredError,
)
from degiro_connector.trading.models.session import TradingSession
from degiro_connector.trading.transport import AuthMode, TradingTransport

pytestmark = pytest.mark.trading


def _make_response(
    status_code: int = 200,
    content: bytes = b'{"ok": true}',
    headers: dict[str, str] | None = None,
    encoding: str | None = "utf-8",
) -> requests.Response:
    res = requests.Response()
    res.status_code = status_code
    res._content = content
    res.encoding = encoding
    if headers:
        res.headers.update(headers)
    return res


def test_auth_modes_and_url_substitution():
    session = Mock(spec=requests.Session)
    session.headers = {}
    session.request.return_value = _make_response(headers={"X-Test": "1"})

    trading_session = TradingSession(session_id="SID-123", int_account=42)
    transport = TradingTransport(
        trading_session,
        http_session=session,
        request_timeout=12.5,
    )

    transport.request(
        "GET",
        "https://example.test/api/{int_account}/items",
        auth=AuthMode.QUERY,
        params={"limit": 5},
    )
    kwargs = session.request.call_args.kwargs
    assert kwargs["url"] == "https://example.test/api/42/items"
    assert kwargs["params"] == {"limit": 5, "intAccount": 42, "sessionId": "SID-123"}
    assert kwargs["timeout"] == 12.5
    assert "cookie" not in kwargs["headers"]

    transport.request(
        "GET",
        "https://example.test/pa/client",
        auth=AuthMode.SESSION_QUERY,
    )
    kwargs = session.request.call_args.kwargs
    assert kwargs["params"] == {"sessionId": "SID-123"}
    assert "cookie" not in kwargs["headers"]

    transport.request(
        "GET",
        "https://example.test/config",
        auth=AuthMode.COOKIE,
    )
    kwargs = session.request.call_args.kwargs
    assert kwargs["params"] == {}
    assert kwargs["headers"]["cookie"] == "JSESSIONID=SID-123"

    transport.request(
        "GET",
        "https://example.test/news",
        auth=AuthMode.QUERY_AND_COOKIE,
    )
    kwargs = session.request.call_args.kwargs
    assert kwargs["params"] == {"intAccount": 42, "sessionId": "SID-123"}
    assert kwargs["headers"]["cookie"] == "JSESSIONID=SID-123"

    transport.request(
        "POST",
        "https://example.test/update/{int_account}",
        auth=AuthMode.JSESSIONID_PATH,
        json_body={"a": 1},
    )
    kwargs = session.request.call_args.kwargs
    assert kwargs["url"] == "https://example.test/update/42;jsessionid=SID-123"
    assert kwargs["params"] == {"intAccount": 42, "sessionId": "SID-123"}
    assert kwargs["json"] == {"a": 1}


@pytest.mark.parametrize(
    "bad_sid",
    ["", "   ", "SID with space", "SID\r\nX-Injected: 1", "SID;evil=1"],
)
def test_trading_session_rejects_invalid_session_id(bad_sid):
    with pytest.raises(ValueError, match="session_id"):
        TradingSession(session_id=bad_sid, int_account=1)


@pytest.mark.parametrize("bad_acct", [0, -1, True])
def test_trading_session_rejects_invalid_int_account(bad_acct):
    with pytest.raises(ValueError, match="int_account"):
        TradingSession(session_id="SID", int_account=bad_acct)


def test_default_headers_are_immutable():
    with pytest.raises(TypeError):
        default_headers.HEADERS["X-Mutated"] = "boom"  # type: ignore[index]


@pytest.mark.parametrize(
    "auth, url",
    [
        (AuthMode.QUERY, "https://example.test/a"),
        (AuthMode.QUERY_AND_COOKIE, "https://example.test/a"),
        (AuthMode.JSESSIONID_PATH, "https://example.test/a"),
        (AuthMode.COOKIE, "https://example.test/a/{int_account}"),
        (AuthMode.SESSION_QUERY, "https://example.test/a/{int_account}"),
    ],
)
def test_missing_int_account_fails_fast(auth, url):
    session = Mock(spec=requests.Session)
    session.headers = {}
    transport = TradingTransport(
        TradingSession(session_id="SID", int_account=None),
        http_session=session,
    )
    with pytest.raises(DeGiroAuthError):
        transport.request("GET", url, auth=auth)
    session.request.assert_not_called()


def test_cookie_and_session_query_work_without_int_account():
    session = Mock(spec=requests.Session)
    session.headers = {}
    session.request.return_value = _make_response()
    transport = TradingTransport(
        TradingSession(session_id="SID", int_account=None),
        http_session=session,
    )

    assert (
        transport.request(
            "GET",
            "https://example.test/config",
            auth=AuthMode.COOKIE,
        ).status_code
        == 200
    )
    assert (
        transport.request(
            "GET",
            "https://example.test/client",
            auth=AuthMode.SESSION_QUERY,
        ).status_code
        == 200
    )


def test_external_session_headers_not_mutated_and_case_insensitive():
    session = Mock(spec=requests.Session)
    session.headers = {"user-agent": "custom-agent"}
    session.request.return_value = _make_response()

    transport = TradingTransport(
        TradingSession(session_id="SID", int_account=1),
        http_session=session,
    )
    transport.request("GET", "https://example.test/config", auth=AuthMode.COOKIE)

    sent_headers = session.request.call_args.kwargs["headers"]
    assert "User-Agent" not in sent_headers
    assert not any(k.lower().startswith("sec-ch-ua") for k in sent_headers)
    assert "Origin" in sent_headers
    assert session.headers == {"user-agent": "custom-agent"}

    # Plain requests.Session() gets consistent DEGIRO Chrome UA + Accept + Sec-CH-UA
    plain_session = requests.Session()
    plain_req = Mock(return_value=_make_response())
    plain_session.request = plain_req  # type: ignore[method-assign]
    plain_transport = TradingTransport(
        TradingSession(session_id="SID", int_account=1),
        http_session=plain_session,
    )
    plain_transport.request("GET", "https://example.test/config", auth=AuthMode.COOKIE)
    plain_headers = plain_session.request.call_args.kwargs["headers"]
    assert plain_headers["User-Agent"] == default_headers.HEADERS["User-Agent"]
    assert plain_headers["Accept"] == default_headers.HEADERS["Accept"]
    assert plain_headers["Sec-CH-UA"] == default_headers.HEADERS["Sec-CH-UA"]
    plain_session.close()


def test_transport_response_text_json_and_errors():
    session = Mock(spec=requests.Session)
    session.headers = {}
    transport = TradingTransport(
        TradingSession(session_id="SID", int_account=1),
        http_session=session,
    )

    session.request.return_value = _make_response(content=b"")
    empty_res = transport.request(
        "GET", "https://example.test/empty", auth=AuthMode.COOKIE
    )
    assert empty_res.text == ""
    assert empty_res.json() is None

    session.request.return_value = _make_response(content=b"   ")
    ws_res = transport.request("GET", "https://example.test/ws", auth=AuthMode.COOKIE)
    assert ws_res.json() is None

    session.request.return_value = _make_response(
        content=b'{"name": "caf\xe9"}',
        encoding="latin-1",
    )
    latin_res = transport.request(
        "GET", "https://example.test/latin", auth=AuthMode.COOKIE
    )
    assert latin_res.json() == {"name": "café"}

    session.request.return_value = _make_response(
        content=b'{"name": "\xff"}',
        encoding="utf-8",
    )
    bad_utf8_res = transport.request(
        "GET", "https://example.test/bad-utf8", auth=AuthMode.COOKIE
    )
    with pytest.raises(DeGiroValidationError):
        bad_utf8_res.json()

    session.request.return_value = _make_response(
        content=b"not-json",
        headers={"Content-Type": "text/plain"},
    )
    bad_json_res = transport.request(
        "GET", "https://example.test/bad", auth=AuthMode.COOKIE
    )
    assert bad_json_res.text == "not-json"
    assert bad_json_res.headers["content-type"] == "text/plain"
    with pytest.raises(DeGiroValidationError):
        bad_json_res.json()


def test_http_401_raises_session_expired_and_403_raises_http_error():
    session = Mock(spec=requests.Session)
    session.headers = {}
    transport = TradingTransport(
        TradingSession(session_id="SID", int_account=1),
        http_session=session,
    )

    session.request.return_value = _make_response(
        status_code=401,
        content=b"expired",
    )
    with pytest.raises(SessionExpiredError) as exc_info:
        transport.request("GET", "https://example.test/a", auth=AuthMode.COOKIE)
    assert exc_info.value.status_code == 401
    assert exc_info.value.response_text == "expired"

    session.request.return_value = _make_response(
        status_code=403,
        content=b"forbidden",
    )
    with pytest.raises(DeGiroHTTPError) as forbidden_exc:
        transport.request("GET", "https://example.test/a", auth=AuthMode.COOKIE)
    assert forbidden_exc.value.status_code == 403
    assert forbidden_exc.value.response_text == "forbidden"


def test_http_error_and_transport_error():
    session = Mock(spec=requests.Session)
    session.headers = {}
    transport = TradingTransport(
        TradingSession(session_id="SID", int_account=1),
        http_session=session,
    )

    session.request.return_value = _make_response(status_code=500, content=b"boom")
    with pytest.raises(DeGiroHTTPError) as http_exc:
        transport.request("GET", "https://example.test/a", auth=AuthMode.COOKIE)
    assert http_exc.value.status_code == 500
    assert http_exc.value.response_text == "boom"

    session.request.side_effect = requests.Timeout("timed out")
    with pytest.raises(DeGiroTransportError) as net_exc:
        transport.request("GET", "https://example.test/a", auth=AuthMode.COOKIE)
    assert isinstance(net_exc.value.cause, requests.Timeout)


def test_session_id_redacted_in_http_and_transport_errors():
    session = Mock(spec=requests.Session)
    session.headers = {}
    sid = "SID/SECRET+TOKEN"
    transport = TradingTransport(
        TradingSession(session_id=sid, int_account=42),
        http_session=session,
    )

    session.request.return_value = _make_response(status_code=500, content=b"boom")
    with pytest.raises(DeGiroHTTPError) as http_exc:
        transport.request(
            "POST",
            "https://example.test/v5/order/{int_account}",
            auth=AuthMode.JSESSIONID_PATH,
        )
    assert http_exc.value.url == "https://example.test/v5/order/42"
    assert sid not in http_exc.value.url
    assert sid not in str(http_exc.value)
    assert ";jsessionid=" not in str(http_exc.value)

    session.request.side_effect = requests.ConnectionError(
        f"Failed for https://example.test/v5/order;jsessionid={sid}"
        "?sessionId=SID%2FSECRET%2BTOKEN"
    )
    with pytest.raises(DeGiroTransportError) as net_exc:
        transport.request(
            "POST",
            "https://example.test/v5/order",
            auth=AuthMode.JSESSIONID_PATH,
        )
    assert sid not in str(net_exc.value)
    assert "SID%2FSECRET%2BTOKEN" not in str(net_exc.value)
    assert "[REDACTED]" in str(net_exc.value)


def test_trading_session_init_and_swap_clear_only_degiro_jsessionid_cookies():
    http_session = requests.Session()
    http_session.cookies.set(
        "JSESSIONID", "OLD-SID", domain="trader.degiro.nl", path="/"
    )
    http_session.cookies.set(
        "JSESSIONID", "OTHER-SID", domain="other.example.com", path="/"
    )
    http_session.cookies.set(
        "deviceUUID", "keep-me", domain="trader.degiro.nl", path="/"
    )

    # __init__ clears stale DEGIRO JSESSIONID immediately without touching other domains
    transport = TradingTransport(
        TradingSession(session_id="INIT-SID", int_account=1),
        http_session=http_session,
    )
    assert http_session.cookies.get("JSESSIONID", domain="trader.degiro.nl") is None
    assert (
        http_session.cookies.get("JSESSIONID", domain="other.example.com")
        == "OTHER-SID"
    )
    assert (
        http_session.cookies.get("deviceUUID", domain="trader.degiro.nl") == "keep-me"
    )

    # Re-inject a DEGIRO JSESSIONID (e.g. from Set-Cookie during reauth) and swap
    http_session.cookies.set(
        "JSESSIONID", "MID-SID", domain="trader.degiro.nl", path="/"
    )
    transport.trading_session = TradingSession(session_id="NEW-SID", int_account=1)
    assert http_session.cookies.get("JSESSIONID", domain="trader.degiro.nl") is None
    assert (
        http_session.cookies.get("JSESSIONID", domain="other.example.com")
        == "OTHER-SID"
    )
    assert (
        http_session.cookies.get("deviceUUID", domain="trader.degiro.nl") == "keep-me"
    )
    http_session.close()


def test_close_ownership_semantics(mocker):
    external = Mock(spec=requests.Session)
    t_ext = TradingTransport(
        TradingSession(session_id="SID", int_account=1),
        http_session=external,
    )
    t_ext.close()
    external.close.assert_not_called()

    owned = Mock(spec=requests.Session)
    mocker.patch(
        "degiro_connector.trading.transport.build_http_session",
        return_value=owned,
    )
    t_owned = TradingTransport(TradingSession(session_id="SID", int_account=1))
    t_owned.close()
    owned.close.assert_called_once_with()
