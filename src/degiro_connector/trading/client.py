from collections.abc import Callable, Collection
from typing import TypeVar

import requests

from degiro_connector.trading.auth import authenticate
from degiro_connector.trading.models.credentials import Credentials
from degiro_connector.trading.models.login import RememberedDevice
from degiro_connector.trading.models.session import TradingSession
from degiro_connector.trading.operations import Operation
from degiro_connector.trading.services.account import AccountService
from degiro_connector.trading.services.company import CompanyService
from degiro_connector.trading.services.favorites import FavoritesService
from degiro_connector.trading.services.news import NewsService
from degiro_connector.trading.services.notes import NotesService
from degiro_connector.trading.services.orders import OrdersService
from degiro_connector.trading.services.portfolio import PortfolioService
from degiro_connector.trading.services.products import ProductsService
from degiro_connector.trading.services.securities_lending import (
    SecuritiesLendingService,
)
from degiro_connector.trading.transport import (
    GuardedTransport,
    SessionTransport,
    TradingTransport,
    Transport,
    build_http_session,
)

_ClientT = TypeVar("_ClientT", bound="TradingClient")


def _authenticate_with_session(
    credentials: Credentials,
    *,
    device: RememberedDevice | None,
    fetch_int_account: bool,
    http_session: requests.Session | None,
    request_timeout: float,
    session_factory: Callable[[], requests.Session] | None = None,
) -> tuple[TradingSession, requests.Session, bool]:
    owns_http_session = http_session is None
    factory = build_http_session if session_factory is None else session_factory
    active_http_session = http_session if http_session is not None else factory()
    try:
        trading_session = authenticate(
            credentials,
            device=device,
            http_session=active_http_session,
            request_timeout=request_timeout,
            fetch_int_account=fetch_int_account,
        )
    except BaseException:
        if owns_http_session:
            active_http_session.close()
        raise
    return trading_session, active_http_session, owns_http_session


class TradingClient:
    def __init__(
        self,
        trading_session: TradingSession,
        *,
        http_session: requests.Session | None = None,
        request_timeout: float = 30.0,
        allowed_operations: Collection[Operation] | None = None,
        _transport: SessionTransport | None = None,
        _owns_http_session: bool | None = None,
    ) -> None:
        self._session_transport: SessionTransport = (
            _transport
            if _transport is not None
            else TradingTransport(
                trading_session=trading_session,
                http_session=http_session,
                request_timeout=request_timeout,
                _owns_http_session=_owns_http_session,
            )
        )
        self.transport: Transport = (
            GuardedTransport(self._session_transport, allowed_operations)
            if allowed_operations is not None
            else self._session_transport
        )
        self.account = AccountService(self.transport)
        self.portfolio = PortfolioService(self.transport)
        self.orders = OrdersService(self.transport)
        self.products = ProductsService(self.transport)
        self.company = CompanyService(self.transport)
        self.news = NewsService(self.transport)
        self.favorites = FavoritesService(self.transport)
        self.notes = NotesService(self.transport)
        self.securities_lending = SecuritiesLendingService(self.transport)

    @classmethod
    def from_credentials(
        cls: type[_ClientT],
        credentials: Credentials,
        *,
        device: RememberedDevice | None = None,
        fetch_int_account: bool = True,
        http_session: requests.Session | None = None,
        request_timeout: float = 30.0,
        allowed_operations: Collection[Operation] | None = None,
    ) -> _ClientT:
        trading_session, active_http_session, owns_http_session = (
            _authenticate_with_session(
                credentials,
                device=device,
                fetch_int_account=fetch_int_account,
                http_session=http_session,
                request_timeout=request_timeout,
            )
        )
        try:
            return cls(
                trading_session=trading_session,
                http_session=active_http_session,
                request_timeout=request_timeout,
                allowed_operations=allowed_operations,
                _owns_http_session=owns_http_session,
            )
        except BaseException:
            if owns_http_session:
                active_http_session.close()
            raise

    @property
    def trading_session(self) -> TradingSession:
        """The session in use, e.g. to cache it or pass it to ``logout()``."""
        return self._session_transport.trading_session

    def __enter__(self: _ClientT) -> _ClientT:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        """Close only the owned local HTTP pool; never calls logout()."""
        self.transport.close()
