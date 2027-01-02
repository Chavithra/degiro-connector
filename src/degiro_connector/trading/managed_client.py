from collections.abc import Callable, Collection
from functools import partial
import threading
from typing import Any, TypeVar

import requests

from degiro_connector.core.exceptions import SessionExpiredError
from degiro_connector.trading.auth import authenticate
from degiro_connector.trading.client import TradingClient, _authenticate_with_session
from degiro_connector.trading.models.credentials import Credentials
from degiro_connector.trading.models.login import RememberedDevice
from degiro_connector.trading.models.session import TradingSession
from degiro_connector.trading.operations import (
    READ_OPERATIONS,
    Operation,
    freeze_operations,
)
from degiro_connector.trading.transport import (
    AuthMode,
    TradingTransport,
    TransportResponse,
    build_http_session as build_http_session,
)

_ManagedClientT = TypeVar("_ManagedClientT", bound="ManagedTradingClient")


class RetryingTransport:
    """Wraps TradingTransport to re-authenticate and retry once on HTTP 401.

    By default only ``READ_OPERATIONS`` are retried so non-idempotent financial
    mutations (e.g. ``orders.confirm``, ``orders.update``, ``orders.delete``)
    are never blindly replayed.
    """

    def __init__(
        self,
        inner: TradingTransport,
        *,
        reauthenticate: Callable[[], TradingSession],
        retry_operations: Collection[Operation] = READ_OPERATIONS,
    ) -> None:
        self._inner = inner
        self._reauthenticate = reauthenticate
        self._retry_operations = freeze_operations(retry_operations)
        self._refresh_lock = threading.Lock()

    def _refresh_session(self, failed_session_id: str) -> TradingSession:
        with self._refresh_lock:
            if self._inner.trading_session.session_id == failed_session_id:
                self._inner.trading_session = self._reauthenticate()
            return self._inner.trading_session

    @property
    def trading_session(self) -> TradingSession:
        """The current session, which a refresh replaces."""
        return self._inner.trading_session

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
        session = self._inner.trading_session
        try:
            return self._inner._request_with_session(
                session,
                method,
                url,
                operation=operation,
                auth=auth,
                params=params,
                json_body=json_body,
            )
        except SessionExpiredError:
            if operation is None or operation not in self._retry_operations:
                raise
            refreshed = self._refresh_session(session.session_id)
            return self._inner._request_with_session(
                refreshed,
                method,
                url,
                operation=operation,
                auth=auth,
                params=params,
                json_body=json_body,
            )

    def close(self) -> None:
        self._inner.close()


class ManagedTradingClient(TradingClient):
    """TradingClient that re-authenticates and retries once on SessionExpiredError.

    By default only ``READ_OPERATIONS`` are retried; pass ``retry_operations``
    to opt specific additional operations in.

    Not thread-safe, whether or not ``http_session`` is supplied: create one
    client per thread.
    """

    def __init__(
        self,
        trading_session: TradingSession,
        *,
        reauthenticate: Callable[[], TradingSession],
        http_session: requests.Session | None = None,
        request_timeout: float = 30.0,
        allowed_operations: Collection[Operation] | None = None,
        retry_operations: Collection[Operation] = READ_OPERATIONS,
        _owns_http_session: bool | None = None,
    ) -> None:
        inner = TradingTransport(
            trading_session=trading_session,
            http_session=http_session,
            request_timeout=request_timeout,
            _owns_http_session=_owns_http_session,
        )
        retrying = RetryingTransport(
            inner,
            reauthenticate=reauthenticate,
            retry_operations=retry_operations,
        )
        super().__init__(
            trading_session=trading_session,
            allowed_operations=allowed_operations,
            _transport=retrying,
        )

    @classmethod
    def from_credentials(
        cls: type[_ManagedClientT],
        credentials: Credentials,
        *,
        device: RememberedDevice | None = None,
        fetch_int_account: bool = True,
        http_session: requests.Session | None = None,
        request_timeout: float = 30.0,
        allowed_operations: Collection[Operation] | None = None,
        retry_operations: Collection[Operation] = READ_OPERATIONS,
    ) -> _ManagedClientT:
        if (
            credentials.one_time_password is not None
            or credentials.in_app_token is not None
        ):
            raise ValueError(
                "ManagedTradingClient.from_credentials() cannot use single-use "
                "one_time_password or in_app_token; use totp_secret_key or "
                "RememberedDevice instead."
            )
        initial_session, active_http_session, owns_http_session = (
            _authenticate_with_session(
                credentials,
                device=device,
                fetch_int_account=fetch_int_account,
                http_session=http_session,
                request_timeout=request_timeout,
                session_factory=build_http_session,
            )
        )
        reauth_creds = (
            credentials.model_copy(update={"int_account": initial_session.int_account})
            if credentials.int_account is None
            and initial_session.int_account is not None
            else credentials
        )
        if http_session is None:

            def reauthenticate() -> TradingSession:
                with build_http_session() as auth_http:
                    return authenticate(
                        reauth_creds,
                        device=device,
                        http_session=auth_http,
                        request_timeout=request_timeout,
                        fetch_int_account=fetch_int_account,
                    )

        else:
            reauthenticate = partial(
                authenticate,
                reauth_creds,
                device=device,
                http_session=active_http_session,
                request_timeout=request_timeout,
                fetch_int_account=fetch_int_account,
            )
        try:
            return cls(
                trading_session=initial_session,
                reauthenticate=reauthenticate,
                http_session=active_http_session,
                request_timeout=request_timeout,
                allowed_operations=allowed_operations,
                retry_operations=retry_operations,
                _owns_http_session=owns_http_session,
            )
        except BaseException:
            if owns_http_session:
                active_http_session.close()
            raise
