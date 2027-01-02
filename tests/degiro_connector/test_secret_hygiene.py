"""No error, repr, or decoding path exposes session ids, tokens, or passwords."""

from __future__ import annotations

from collections.abc import Callable
import json
from typing import Any
from unittest.mock import Mock

from pydantic import BaseModel, TypeAdapter, ValidationError
import pytest
import requests

from degiro_connector.core.exceptions import (
    DeGiroError,
    DeGiroHTTPError,
    DeGiroValidationError,
    SessionExpiredError,
)
from degiro_connector.core.http import (
    decode_response_text,
    quote_path_segment,
    redact_secret,
    response_encoding,
)
from degiro_connector.quotecast.charts import ChartService
from degiro_connector.quotecast.models.chart import ChartRequest, Interval, SeriesSpec
from degiro_connector.quotecast.stream import QuoteStream
from degiro_connector.quotecast.transport import HttpQuotecastTransport
from degiro_connector.trading.auth import authenticate, remember_device
from degiro_connector.trading.client import TradingClient
from degiro_connector.trading.models.account import UpdateOption, UpdateRequest
from degiro_connector.trading.models.credentials import Credentials
from degiro_connector.trading.models.login import Login
from degiro_connector.trading.models.session import TradingSession
from degiro_connector.trading.transport import (
    AuthMode,
    TradingTransport,
    TransportResponse,
    build_http_session,
)

pytestmark = [pytest.mark.trading, pytest.mark.quotecast]

SID = "SID-0123456789abcdef"


def _response(
    content: bytes | str | dict[str, Any],
    *,
    status: int = 200,
    content_type: str | None = "application/json",
) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    if isinstance(content, dict):
        content = json.dumps(content)
    response._content = content.encode() if isinstance(content, str) else content
    if content_type is not None:
        response.headers["Content-Type"] = content_type
    response.encoding = requests.utils.get_encoding_from_headers(response.headers)
    return response


def _http(response: requests.Response) -> Mock:
    http_session = Mock(spec=requests.Session, headers={})
    http_session.request.return_value = response
    return http_session


def _assert_absent(error: DeGiroError, *secrets: str) -> None:
    """Search everything a logger or debugger can reach from *error*."""
    pending: list[object] = [error]
    seen: set[int] = set()
    exposed: list[str] = []
    while pending:
        item = pending.pop()
        if not isinstance(item, BaseException) or id(item) in seen:
            continue
        seen.add(id(item))
        exposed += [str(item), repr(item), repr(vars(item)), repr(item.args)]
        if callable(errors := getattr(item, "errors", None)):
            exposed.append(repr(errors()))
        pending += [item.__cause__, item.__context__, getattr(item, "cause", None)]
    for secret in secrets:
        assert secret not in "\n".join(exposed)


@pytest.mark.parametrize("charset", ["bogus", "hex", "undefined", "a\x00b"])
def test_unknown_charset_falls_back_to_utf8(charset: str) -> None:
    content_type = f"text/html; charset={charset}"
    response = _response("Société", status=401, content_type=content_type)
    assert response_encoding(response) == "utf-8"
    assert decode_response_text(response) == "Société"

    transport = TradingTransport(
        TradingSession(session_id=SID), http_session=_http(response)
    )
    with pytest.raises(SessionExpiredError) as exc_info:
        transport.request("GET", "https://example.test", auth=AuthMode.COOKIE)
    assert exc_info.value.response_text == "Société"


def test_binary_body_is_not_decoded_to_guess_its_charset() -> None:
    class _Undecodable(bytes):
        def decode(self, *args: Any, **kwargs: Any) -> str:
            raise AssertionError("binary body was decoded")

    response = _response(_Undecodable(b"%PDF-1.7"), content_type="application/pdf")
    assert response_encoding(response) == "utf-8"


@pytest.mark.parametrize("value", [123, None, b"abc", True])
def test_quote_path_segment_rejects_non_strings(value: Any) -> None:
    with pytest.raises(TypeError, match="order_id must be a string"):
        quote_path_segment(value, name="order_id")


@pytest.mark.parametrize(
    "leaked",
    ["a+b/c é", "a%2Bb%2Fc%20%C3%A9", "a%2bb%2fc%20%c3%a9", "a%2bb%2Fc+%C3%a9"]
    + ["a+b/c%20%C3%A9", "a+b/c%20%c3%a9"],
)
def test_redact_secret_scrubs_every_url_encoding(leaked: str) -> None:
    assert redact_secret(f"<{leaked}>", "a+b/c é") == "<[REDACTED]>"


def test_login_repr_hides_device_id() -> None:
    login = Login(username="alice", password="pw", device_id="DEVICE-UUID-1")
    assert "DEVICE-UUID-1" not in repr(login)


@pytest.mark.parametrize(
    "bad", ["SIDé", "SID\u20ac", 'SID"x', "SID\\x", "S,ID", "S%2F"]
)
def test_trading_session_rejects_ids_a_cookie_cannot_carry(bad: str) -> None:
    with pytest.raises(ValueError, match="session_id") as exc_info:
        TradingSession(session_id=bad)
    assert bad not in str(exc_info.value)


class _Model(BaseModel):
    count: int


@pytest.mark.parametrize(
    ("body", "parse"),
    [
        (f'{{"sessionId": "{SID}"', lambda res: res.json()),
        (f'{{"sessionId": "{SID}"', lambda res: res.parse_model(_Model)),
        (f'{{"count": {{"id": "{SID}"}}}}', lambda res: res.parse_model(_Model)),
        (f'"{SID}"', lambda res: res.parse_adapter(TypeAdapter(int))),
        (f'["{SID}"]', lambda res: res.parse_dict()),
    ],
    ids=["json", "model-json", "model-schema", "adapter", "dict"],
)
def test_trading_validation_errors_hide_session_id(
    body: str, parse: Callable[[TransportResponse], object]
) -> None:
    transport = TradingTransport(
        TradingSession(session_id=SID), http_session=_http(_response(body))
    )
    res = transport.request("GET", "https://example.test", auth=AuthMode.COOKIE)
    assert SID in res.text  # only errors are scrubbed
    with pytest.raises(DeGiroValidationError) as exc_info:
        parse(res)
    _assert_absent(exc_info.value, SID)
    assert "[REDACTED]" in exc_info.value.raw_data


@pytest.mark.parametrize(
    "call",
    [
        lambda client: client.account.get_config(),
        lambda client: client.account.get_update(
            [UpdateRequest(option=UpdateOption.PORTFOLIO, last_updated=0)]
        ),
    ],
    ids=["get_config", "get_update"],
)
def test_account_service_errors_hide_session_id(
    call: Callable[[TradingClient], object],
) -> None:
    body = {"data": [SID], "portfolio": {"value": SID}}
    client = TradingClient(
        TradingSession(session_id=SID, int_account=1),
        http_session=_http(_response(body)),
    )
    with pytest.raises(DeGiroValidationError) as exc_info:
        call(client)
    _assert_absent(exc_info.value, SID)


def test_validation_error_without_secret_keeps_original_cause() -> None:
    transport = TradingTransport(
        TradingSession(session_id=SID), http_session=_http(_response('{"count": "x"}'))
    )
    res = transport.request("GET", "https://example.test", auth=AuthMode.COOKIE)
    with pytest.raises(DeGiroValidationError) as exc_info:
        res.parse_model(_Model)
    assert exc_info.value.raw_data == '{"count": "x"}'
    assert isinstance(exc_info.value.cause, ValidationError)
    assert exc_info.value.cause.errors()[0]["loc"] == ("count",)


@pytest.mark.parametrize(
    "body",
    [
        '{"SESSIONID": "SID-SECRET", "Password": "TOP-PW-1"}',
        '{"refreshToken": "TOK-SECRET", "echo": "TOP-PW-1"',
        '{"sessionId": ["SID-SECRET"], "jsessionId": "JS-SECRET", "a": "TOP-PW-1"}',
    ],
)
def test_login_validation_errors_hide_every_secret(mocker: Any, body: str) -> None:
    http_session = build_http_session()
    mocker.patch.object(http_session, "post", return_value=_response(body))
    with pytest.raises(DeGiroValidationError) as exc_info:
        authenticate(
            Credentials(username="alice", password="TOP-PW-1"),
            http_session=http_session,
        )
    _assert_absent(exc_info.value, "TOP-PW-1", "TOK-SECRET", "JS-SECRET")
    if '"SESSIONID"' in body:
        _assert_absent(exc_info.value, "SID-SECRET")


def test_login_http_error_hides_echoed_password(mocker: Any) -> None:
    http_session = build_http_session()
    response = _response("<p>TOP-PW-1</p>", status=500, content_type="text/html")
    mocker.patch.object(http_session, "post", return_value=response)
    with pytest.raises(DeGiroHTTPError) as exc_info:
        authenticate(
            Credentials(username="alice", password="TOP-PW-1"),
            http_session=http_session,
        )
    _assert_absent(exc_info.value, "TOP-PW-1")


def test_int_account_lookup_error_hides_session_id(mocker: Any) -> None:
    http_session = build_http_session()
    mocker.patch.object(
        http_session, "post", return_value=_response({"sessionId": SID})
    )
    details = _response({"data": {"intAccount": SID}})
    mocker.patch.object(http_session, "request", return_value=details)
    with pytest.raises(DeGiroValidationError) as exc_info:
        authenticate(
            Credentials(username="alice", password="pw-123"), http_session=http_session
        )
    _assert_absent(exc_info.value, SID)


@pytest.mark.parametrize(
    "body",
    [
        '{"userTokens": ["RAW-TOKEN-1"]}',
        '{"userTokens": "RAW-TOKEN-1"}',
        '{"userTokens": {"value": "RAW-TOKEN-1"}}',
        '{"userTokens": [["RAW-TOKEN-1"]]}',
        '{"tokens": [{"token": "RAW-TOKEN-1"}',
    ],
)
def test_remember_device_validation_errors_hide_tokens(mocker: Any, body: str) -> None:
    http_session = build_http_session()
    mocker.patch.object(http_session, "post", return_value=_response(body))
    with pytest.raises(DeGiroValidationError) as exc_info:
        remember_device(http_session)
    _assert_absent(exc_info.value, "RAW-TOKEN-1")


def test_remember_device_decodes_utf8_without_declared_charset(mocker: Any) -> None:
    http_session = build_http_session()
    body = '{"userTokens": [{"token": "Zoë"}]}'
    response = _response(body, content_type="text/plain")
    mocker.patch.object(http_session, "post", return_value=response)
    assert remember_device(http_session).user_tokens == [{"token": "Zoë"}]


def test_chart_json_error_hides_user_token_everywhere() -> None:
    service = ChartService(
        HttpQuotecastTransport(
            http_session=_http(
                _response(
                    'vwd.hchart.seriesRequestManager.sync_response({"t": 987654321,)'
                )
            )
        ),
        user_token=987654321,
    )
    request = ChartRequest([SeriesSpec.price("1")], Interval.P1D, Interval.PT1M)
    with pytest.raises(DeGiroValidationError) as exc_info:
        service.get(request)
    _assert_absent(exc_info.value, "987654321")
    assert exc_info.value.cause.__cause__ is None


def test_stream_json_errors_hide_session_id_and_user_token() -> None:
    http_session = _http(_response('{"userToken": 987654321,'))
    stream = QuoteStream(HttpQuotecastTransport(http_session=http_session), 987654321)
    with pytest.raises(DeGiroValidationError) as connect_error:
        stream.connect()
    _assert_absent(connect_error.value, "987654321")

    http_session.request.return_value = _response({"sessionId": SID})
    stream.connect()
    http_session.request.return_value = _response(f'[{{"m": "{SID}"')
    with pytest.raises(DeGiroValidationError) as poll_error:
        stream.poll()
    _assert_absent(poll_error.value, SID)
    assert isinstance(poll_error.value.cause, json.JSONDecodeError)
