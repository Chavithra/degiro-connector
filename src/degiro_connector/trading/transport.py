from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from http.cookiejar import CookieJar
import json
import time
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, TypeAdapter, ValidationError
import requests

from degiro_connector.core.exceptions import (
    DeGiroAuthError,
    DeGiroHTTPError,
    DeGiroTransportError,
    DeGiroValidationError,
    OperationNotAllowedError,
    SessionExpiredError,
)
from degiro_connector.core.http import (
    build_http_session,
    missing_default_headers,
    quote_path_segment,
    redact_secret as _redact_secret,
)

__all__ = [
    "AuthMode",
    "DEGIRO_DOMAIN",
    "GuardedTransport",
    "TradingTransport",
    "Transport",
    "TransportResponse",
    "build_http_session",
    "is_degiro_cookie_domain",
    "missing_default_headers",
    "quote_path_segment",
]
from degiro_connector.trading.models.session import TradingSession
from degiro_connector.trading.operations import Operation


_ModelT = TypeVar("_ModelT", bound=BaseModel)
_T = TypeVar("_T")


class AuthMode(str, Enum):
    QUERY = "query"
    SESSION_QUERY = "session_query"
    COOKIE = "cookie"
    QUERY_AND_COOKIE = "query_and_cookie"
    JSESSIONID_PATH = "jsessionid_path"


@dataclass(frozen=True)
class TransportResponse:
    content: bytes
    headers: Mapping[str, str]
    status_code: int
    response_datetime: datetime
    request_duration: timedelta
    encoding: str = "utf-8"

    @property
    def is_success(self) -> bool:
        return 200 <= self.status_code < 300

    @property
    def text(self) -> str:
        return self.content.decode(self.encoding, errors="replace")

    def json(self) -> Any:
        if not self.content.strip():
            return None
        try:
            return json.loads(self.content.decode(self.encoding))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DeGiroValidationError(raw_data=self.text, cause=exc) from exc

    def parse_model(self, model_cls: type[_ModelT]) -> _ModelT:
        try:
            return model_cls.model_validate_json(self.content)
        except ValidationError as exc:
            raise DeGiroValidationError(raw_data=self.text, cause=exc) from exc

    def parse_adapter(self, adapter: TypeAdapter[_T]) -> _T:
        try:
            return adapter.validate_json(self.content)
        except ValidationError as exc:
            raise DeGiroValidationError(raw_data=self.text, cause=exc) from exc

    def parse_dict(self) -> dict[str, Any]:
        payload = self.json()
        if not isinstance(payload, dict):
            raise DeGiroValidationError(
                raw_data=self.text,
                cause=TypeError(f"Expected dict, got {type(payload).__name__}."),
            )
        return payload


DEGIRO_DOMAIN = "trader.degiro.nl"


def is_degiro_cookie_domain(domain: str) -> bool:
    """Return True if *domain* is ``trader.degiro.nl`` or a parent domain of it."""
    normalized = domain.lstrip(".").lower()
    if "." not in normalized:
        return False
    return normalized == DEGIRO_DOMAIN or DEGIRO_DOMAIN.endswith(f".{normalized}")


class Transport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        operation: Operation | None = None,
        auth: AuthMode = AuthMode.QUERY,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | list[Any] | None = None,
    ) -> TransportResponse: ...

    def close(self) -> None: ...


def _apply_auth(
    *,
    auth: AuthMode,
    display_url: str,
    sid: str,
    acct: int | None,
    query: dict[str, Any],
    headers: dict[str, str],
) -> str:
    match auth:
        case AuthMode.JSESSIONID_PATH:
            query.update({"intAccount": acct, "sessionId": sid})
            return f"{display_url};jsessionid={sid}"
        case AuthMode.QUERY:
            query.update({"intAccount": acct, "sessionId": sid})
            return display_url
        case AuthMode.SESSION_QUERY:
            query["sessionId"] = sid
            return display_url
        case AuthMode.COOKIE:
            headers["cookie"] = f"JSESSIONID={sid}"
            return display_url
        case AuthMode.QUERY_AND_COOKIE:
            query.update({"intAccount": acct, "sessionId": sid})
            headers["cookie"] = f"JSESSIONID={sid}"
            return display_url
        case _:
            raise ValueError(f"Unsupported AuthMode: {auth!r}")


class TradingTransport:
    def __init__(
        self,
        trading_session: TradingSession,
        *,
        http_session: requests.Session | None = None,
        request_timeout: float = 30.0,
        _owns_http_session: bool | None = None,
    ) -> None:
        self._trading_session = trading_session
        self.request_timeout = request_timeout
        self._owns_http_session = (
            http_session is None
            if _owns_http_session is None
            else _owns_http_session
        )
        self._http_session = (
            http_session if http_session is not None else build_http_session()
        )
        self._clear_jsessionid_cookies()

    @property
    def trading_session(self) -> TradingSession:
        return self._trading_session

    @trading_session.setter
    def trading_session(self, value: TradingSession) -> None:
        self._trading_session = value
        self._clear_jsessionid_cookies()

    def _clear_jsessionid_cookies(self) -> None:
        jar = getattr(self._http_session, "cookies", None)
        if not isinstance(jar, CookieJar):
            return
        for cookie in list(jar):
            if cookie.name == "JSESSIONID" and is_degiro_cookie_domain(
                cookie.domain or ""
            ):
                jar.clear(domain=cookie.domain, path=cookie.path, name=cookie.name)

    def request(
        self,
        method: str,
        url: str,
        *,
        operation: Operation | None = None,  # label forwarded for guards/logging
        auth: AuthMode = AuthMode.QUERY,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | list[Any] | None = None,
    ) -> TransportResponse:
        del operation  # used by wrappers such as GuardedTransport
        query = dict(params) if params else {}
        headers: dict[str, str] = {}

        sid = self.trading_session.session_id
        acct = self.trading_session.int_account
        needs_account = (
            auth in (AuthMode.QUERY, AuthMode.QUERY_AND_COOKIE, AuthMode.JSESSIONID_PATH)
            or "{int_account}" in url
        )
        if needs_account and acct is None:
            raise DeGiroAuthError(
                "int_account is required for this endpoint; pass "
                "fetch_int_account=True to authenticate() or set "
                "TradingSession.int_account."
            )
        if "{int_account}" in url:
            url = url.replace("{int_account}", str(acct))
        display_url = url
        request_url = _apply_auth(
            auth=auth,
            display_url=display_url,
            sid=sid,
            acct=acct,
            query=query,
            headers=headers,
        )

        # Fill missing default headers without mutating caller-supplied http_session
        if not self._owns_http_session:
            headers.update(missing_default_headers(self._http_session, headers))

        start_ns = time.perf_counter_ns()
        try:
            response = self._http_session.request(
                method=method,
                url=request_url,
                params=query,
                json=json_body,
                headers=headers or None,
                timeout=self.request_timeout,
            )
        except requests.RequestException as exc:
            raise DeGiroTransportError(_redact_secret(str(exc), sid), exc) from exc
        duration_ns = time.perf_counter_ns() - start_ns

        if response.status_code == 401:
            raise SessionExpiredError(
                "DEGIRO session expired.",
                status_code=response.status_code,
                response_text=response.text,
            )
        if not response.ok:
            raise DeGiroHTTPError(
                status_code=response.status_code,
                url=display_url,
                response_text=response.text,
            )

        return TransportResponse(
            content=response.content,
            headers={k.lower(): v for k, v in response.headers.items()},
            status_code=response.status_code,
            response_datetime=datetime.now(timezone.utc),
            request_duration=timedelta(microseconds=duration_ns // 1000),
            encoding=response.encoding or "utf-8",
        )

    def close(self) -> None:
        """Close only the owned local HTTP pool; never calls logout()."""
        if self._owns_http_session:
            self._http_session.close()


class GuardedTransport:
    """Wraps any transport and enforces an Operation allowlist before delegating."""

    def __init__(
        self,
        inner: Transport,
        allowed_operations: Collection[Operation],
    ) -> None:
        self._inner = inner
        self.allowed_operations = frozenset(allowed_operations)

    def request(
        self,
        method: str,
        url: str,
        *,
        operation: Operation | None = None,
        auth: AuthMode = AuthMode.QUERY,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | list[Any] | None = None,
    ) -> TransportResponse:
        if operation is None or operation not in self.allowed_operations:
            raise OperationNotAllowedError(
                operation.value if operation is not None else None,
                url,
            )
        return self._inner.request(
            method,
            url,
            operation=operation,
            auth=auth,
            params=params,
            json_body=json_body,
        )

    def close(self) -> None:
        self._inner.close()
