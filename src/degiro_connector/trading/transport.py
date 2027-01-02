from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from http.cookiejar import Cookie, CookieJar
import json
import time
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, TypeAdapter, ValidationError
import requests

from degiro_connector.core.exceptions import (
    DeGiroAuthError,
    DeGiroTransportError,
    DeGiroValidationError,
    OperationNotAllowedError,
)
from degiro_connector.core.http import (
    build_http_session,
    build_validation_error,
    cookie_jar_lock,
    decode_response_text,
    missing_default_headers,
    quote_path_segment,
    raise_for_status,
    redact_request_error,
    redact_secret,
    redact_secrets,
    response_encoding,
)
from degiro_connector.trading.models.session import TradingSession
from degiro_connector.trading.operations import (
    READ_OPERATIONS,
    Operation,
    freeze_operations,
)
from degiro_connector.trading.urls import PRODUCTS_INFO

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
    secrets: tuple[str, ...] = field(default=(), repr=False, compare=False)

    @property
    def is_success(self) -> bool:
        return 200 <= self.status_code < 300

    @property
    def text(self) -> str:
        return self.content.decode(self.encoding, errors="replace")

    def validation_error(self, cause: Exception) -> DeGiroValidationError:
        """Describe why this body is unusable, with ``secrets`` scrubbed."""
        return build_validation_error(
            self.text, cause, lambda text: redact_secrets(text, self.secrets)
        )

    def _parse(self, parse: Callable[[str], _T]) -> _T:
        try:
            return parse(self.content.decode(self.encoding))
        except (UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
            error = self.validation_error(exc)
        # Raised outside ``except`` so the raw error is not kept as context.
        raise error from error.cause

    def json(self) -> Any:
        return self._parse(json.loads) if self.content.strip() else None

    def parse_model(self, model_cls: type[_ModelT]) -> _ModelT:
        return self._parse(model_cls.model_validate_json)

    def parse_adapter(self, adapter: TypeAdapter[_T]) -> _T:
        return self._parse(adapter.validate_json)

    def parse_dict(self) -> dict[str, Any]:
        payload = self.json()
        if not isinstance(payload, dict):
            raise self.validation_error(
                TypeError(f"Expected dict, got {type(payload).__name__}.")
            )
        return payload


DEGIRO_DOMAIN = "trader.degiro.nl"


def is_degiro_cookie_domain(domain: str | None) -> bool:
    """Return True if *domain* is ``trader.degiro.nl`` or a parent domain of it."""
    normalized = (domain or "").lstrip(".").lower()
    if "." not in normalized:
        return False
    return normalized == DEGIRO_DOMAIN or DEGIRO_DOMAIN.endswith(f".{normalized}")


def degiro_cookies(http_session: requests.Session) -> list[Cookie]:
    """List the cookies *http_session* sends to DEGIRO, read under the jar's lock."""
    jar = getattr(http_session, "cookies", None)
    if not isinstance(jar, CookieJar):
        return []
    with cookie_jar_lock(jar):
        return [cookie for cookie in jar if is_degiro_cookie_domain(cookie.domain)]


def remove_degiro_cookies(
    http_session: requests.Session, *, name: str | None = None
) -> None:
    """Remove DEGIRO cookies, or only those called *name*; keep other sites'."""
    jar = getattr(http_session, "cookies", None)
    if not isinstance(jar, CookieJar):
        return
    with cookie_jar_lock(jar):
        for cookie in degiro_cookies(http_session):
            if name is None or cookie.name == name:
                jar.clear(cookie.domain, cookie.path, cookie.name)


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


class SessionTransport(Transport, Protocol):
    """A transport that authenticates with a ``TradingSession``."""

    @property
    def trading_session(self) -> TradingSession: ...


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


def _encode_query(params: Mapping[str, Any] | None) -> dict[str, Any]:
    """Copy *params*, sending booleans as ``true``/``false``."""
    return {
        key: str(value).lower() if isinstance(value, bool) else value
        for key, value in (params or {}).items()
    }


class TradingTransport:
    def __init__(
        self,
        trading_session: TradingSession,
        *,
        http_session: requests.Session | None = None,
        request_timeout: float = 30.0,
        _owns_http_session: bool | None = None,
        _clear_session_cookies: bool = True,
    ) -> None:
        self._trading_session = trading_session
        self.request_timeout = request_timeout
        self._owns_http_session = (
            http_session is None if _owns_http_session is None else _owns_http_session
        )
        self._http_session = (
            http_session if http_session is not None else build_http_session()
        )
        # False only during login, whose JSESSIONID ``remember_device()`` needs.
        self._clear_session_cookies = _clear_session_cookies
        self._drop_session_cookies()

    @property
    def trading_session(self) -> TradingSession:
        return self._trading_session

    @trading_session.setter
    def trading_session(self, value: TradingSession) -> None:
        self._trading_session = value
        self._drop_session_cookies()

    def _drop_session_cookies(self) -> None:
        """Keep a server-set JSESSIONID from competing with ``trading_session``."""
        if self._clear_session_cookies:
            remove_degiro_cookies(self._http_session, name="JSESSIONID")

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
        session = self._trading_session
        return self._request_with_session(
            session,
            method,
            url,
            operation=operation,
            auth=auth,
            params=params,
            json_body=json_body,
        )

    def _prepare_request(
        self,
        session: TradingSession,
        url: str,
        *,
        auth: AuthMode,
        params: dict[str, Any] | None,
    ) -> tuple[str, str, dict[str, Any], dict[str, str]]:
        query = _encode_query(params)
        headers: dict[str, str] = {}
        acct = session.int_account
        needs_account = (
            auth
            in (AuthMode.QUERY, AuthMode.QUERY_AND_COOKIE, AuthMode.JSESSIONID_PATH)
            or "{int_account}" in url
        )
        if needs_account and acct is None:
            raise DeGiroAuthError(
                "int_account is required for this endpoint; pass "
                "fetch_int_account=True to authenticate() or set "
                "TradingSession.int_account."
            )
        display_url = url.replace("{int_account}", str(acct))
        request_url = _apply_auth(
            auth=auth,
            display_url=display_url,
            sid=session.session_id,
            acct=acct,
            query=query,
            headers=headers,
        )
        if not self._owns_http_session:
            headers.update(missing_default_headers(self._http_session, headers))
        return display_url, request_url, query, headers

    def _request_with_session(
        self,
        session: TradingSession,
        method: str,
        url: str,
        *,
        operation: Operation | None = None,  # label forwarded for guards/logging
        auth: AuthMode = AuthMode.QUERY,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | list[Any] | None = None,
    ) -> TransportResponse:
        del operation  # used by wrappers such as GuardedTransport
        display_url, request_url, query, headers = self._prepare_request(
            session, url, auth=auth, params=params
        )
        failure: requests.RequestException | None = None
        start_ns = time.perf_counter_ns()
        try:
            response = self._http_session.request(
                method=method,
                url=request_url,
                params=query,
                json=json_body,
                headers=headers or None,
                timeout=self.request_timeout,
                # A followed redirect drops the auth cookie, hides an expired
                # session behind a login page, and turns a write into a GET.
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            failure = redact_request_error(exc, session.session_id)
        if failure is not None:
            # Raised outside ``except`` so the raw error is not kept as context.
            raise DeGiroTransportError(str(failure), failure) from failure
        duration_ns = time.perf_counter_ns() - start_ns
        self._drop_session_cookies()
        raise_for_status(
            response.status_code,
            url=display_url,
            read_text=lambda: redact_secret(
                decode_response_text(response), session.session_id
            ),
        )
        return TransportResponse(
            content=response.content,
            headers={k.lower(): v for k, v in response.headers.items()},
            status_code=response.status_code,
            response_datetime=datetime.now(timezone.utc),
            request_duration=timedelta(microseconds=duration_ns // 1000),
            encoding=response_encoding(response),
            secrets=(session.session_id,),
        )

    def close(self) -> None:
        """Close only the owned local HTTP pool; never calls logout()."""
        if self._owns_http_session:
            self._http_session.close()


def _is_method_of(operation: Operation, method: str, url: str) -> bool:
    """Return False for a write request labelled as a read operation."""
    if operation not in READ_OPERATIONS or method.upper() in ("GET", "HEAD"):
        return True
    return (
        operation is Operation.PRODUCTS_GET_INFO
        and method.upper() == "POST"
        and url == PRODUCTS_INFO
    )


class GuardedTransport:
    """Wraps any transport and enforces an Operation allowlist before delegating."""

    def __init__(
        self,
        inner: Transport,
        allowed_operations: Collection[Operation],
    ) -> None:
        self._inner = inner
        self._allowed_operations = freeze_operations(allowed_operations)

    @property
    def allowed_operations(self) -> frozenset[Operation]:
        return self._allowed_operations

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
        if (
            not isinstance(operation, Operation)
            or operation not in self._allowed_operations
            or not _is_method_of(operation, method, url)
        ):
            raise OperationNotAllowedError(
                operation.value if isinstance(operation, Operation) else operation,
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
