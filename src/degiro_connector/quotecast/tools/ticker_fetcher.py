from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
import json
import logging
import time
from typing import Any

import requests

from degiro_connector.core.constants.headers import TRADER_BASE_URL
from degiro_connector.core.exceptions import (
    DeGiroHTTPError,
    DeGiroTransportError,
    DeGiroValidationError,
    SessionExpiredError,
)
from degiro_connector.core.http import (
    build_http_session,
    missing_default_headers,
    quote_path_segment,
    redact_secret,
)
from degiro_connector.quotecast.models.metric import MetricType
from degiro_connector.quotecast.models.ticker import Ticker, TickerRequest
from degiro_connector.quotecast.urls import (
    QUOTECAST,
    QUOTECAST_VERSION,
)


def _check_session_reset_payload(text: str) -> None:
    """Raise ``SessionExpiredError`` if any frame in the JSON batch is ``sr``."""
    stripped = text.strip()
    if not stripped:
        return
    try:
        frames = json.loads(stripped)
    except json.JSONDecodeError:
        return
    if isinstance(frames, list) and any(
        isinstance(item, dict) and item.get("m") == "sr" for item in frames
    ):
        raise SessionExpiredError('A new Quotecast "session_id" is required.')


def _send_quotecast(
    *,
    active_session: requests.Session,
    owns_session: bool,
    method: str,
    url: str,
    display_url: str,
    secret: str,
    timeout: float,
    params: dict[str, Any] | None = None,
    data: str | None = None,
) -> tuple[requests.Response, int]:
    extra_headers = None if owns_session else missing_default_headers(active_session)
    req = requests.Request(
        method=method,
        url=url,
        params=params,
        data=data,
        headers=extra_headers,
    )
    prepped = active_session.prepare_request(request=req)
    start_ns = time.perf_counter_ns()
    try:
        response = active_session.send(request=prepped, timeout=timeout)
    except requests.RequestException as exc:
        raise DeGiroTransportError(redact_secret(str(exc), secret), exc) from exc
    duration_ns = time.perf_counter_ns() - start_ns

    if response.status_code == 401:
        raise SessionExpiredError(
            "Quotecast session unauthorized or expired.",
            status_code=response.status_code,
            response_text=response.text,
        )
    if not response.ok:
        raise DeGiroHTTPError(
            status_code=response.status_code,
            url=display_url,
            response_text=response.text,
        )
    return response, duration_ns


class TickerFetcher:
    @staticmethod
    def build_logger() -> logging.Logger:
        return logging.getLogger(__name__)

    @staticmethod
    def build_session(
        headers: Mapping[str, str] | None = None,
        hooks: Mapping[str, Callable[..., Any] | list[Callable[..., Any]]] | None = None,
    ) -> requests.Session:
        """Setup a ``requests.Session`` object with default DEGIRO headers."""
        session = build_http_session(headers=headers)
        if hooks:
            session.hooks.update(hooks)
        return session

    @classmethod
    def get_session_id(
        cls,
        user_token: int,
        logger: logging.Logger | None = None,
        session: requests.Session | None = None,
        request_timeout: float = 30.0,
    ) -> str:
        """Retrieve the ``session_id`` necessary to access the data stream."""
        if logger is None:
            logger = cls.build_logger()
        owns_session = session is None
        active_session = cls.build_session() if session is None else session

        url = f"{QUOTECAST}/request_session"
        parameters = {"version": QUOTECAST_VERSION, "userToken": user_token}
        data = json.dumps({"referrer": TRADER_BASE_URL}, separators=(",", ":"))

        try:
            response, _ = _send_quotecast(
                active_session=active_session,
                owns_session=owns_session,
                method="POST",
                url=url,
                display_url=url,
                secret=str(user_token),
                timeout=request_timeout,
                params=parameters,
                data=data,
            )
            raw_text = response.content.decode(
                response.encoding or "utf-8",
                errors="replace",
            )
            try:
                response_dict = json.loads(raw_text)
            except json.JSONDecodeError as exc:
                raise DeGiroValidationError(raw_data=raw_text, cause=exc) from exc
        finally:
            if owns_session:
                active_session.close()

        sid = (
            response_dict.get("sessionId")
            if isinstance(response_dict, dict)
            else None
        )
        has_session = isinstance(sid, str) and bool(sid)
        logger.debug("get_session_id: received sessionId=%s", has_session)
        if not has_session or not isinstance(sid, str):
            raise DeGiroValidationError(
                raw_data=raw_text,
                cause=ValueError("Quotecast request_session returned no sessionId."),
            )
        return sid

    @classmethod
    def fetch_ticker(
        cls,
        session_id: str,
        session: requests.Session | None = None,
        logger: logging.Logger | None = None,
        request_timeout: float = 30.0,
    ) -> Ticker:
        """Fetch one batch of events from the Quotecast feed.

        Raises:
            SessionExpiredError: When DEGIRO signals a new ``session_id`` is required.
        """
        del logger
        encoded_sid = quote_path_segment(session_id, name="session_id")
        owns_session = session is None
        active_session = cls.build_session() if session is None else session

        url = f"{QUOTECAST}/{encoded_sid}"
        display_url = f"{QUOTECAST}/[REDACTED]"
        try:
            response, duration_ns = _send_quotecast(
                active_session=active_session,
                owns_session=owns_session,
                method="GET",
                url=url,
                display_url=display_url,
                secret=session_id,
                timeout=request_timeout,
            )
            raw_text = response.content.decode(
                response.encoding or "utf-8",
                errors="replace",
            )
            _check_session_reset_payload(raw_text)
            return Ticker(
                json_text=raw_text,
                response_datetime=datetime.now(timezone.utc),
                request_duration=timedelta(microseconds=duration_ns // 1000),
            )
        finally:
            if owns_session:
                active_session.close()

    @staticmethod
    def build_ticker_request_payload(ticker_request: TickerRequest) -> str:
        """Build a JSON payload such as:
        '{"controlData":"a_req(360017018.LastDate);a_req(360017018.LastPrice);"}'
        """
        request_function = (
            "a_req" if ticker_request.request_type == "subscription" else "a_rel"
        )
        parts = [
            f"{request_function}({product_id}.{metric_type.value});"
            for product_id, metric_type_list in ticker_request.request_map.items()
            for metric_type in metric_type_list
        ]
        return json.dumps({"controlData": "".join(parts)}, separators=(",", ":"))

    @classmethod
    def subscribe(
        cls,
        ticker_request: TickerRequest,
        session_id: str,
        session: requests.Session | None = None,
        logger: logging.Logger | None = None,
        request_timeout: float = 30.0,
    ) -> None:
        """Add or remove metrics from the data stream.

        Raises:
            SessionExpiredError: When DEGIRO signals a new ``session_id`` is required.
        """
        if logger is None:
            logger = cls.build_logger()
        encoded_sid = quote_path_segment(session_id, name="session_id")
        owns_session = session is None
        active_session = cls.build_session() if session is None else session

        url = f"{QUOTECAST}/{encoded_sid}"
        display_url = f"{QUOTECAST}/[REDACTED]"
        data = cls.build_ticker_request_payload(ticker_request=ticker_request)
        logger.debug("subscribe:data %s", data[:100])

        try:
            response, _ = _send_quotecast(
                active_session=active_session,
                owns_session=owns_session,
                method="POST",
                url=url,
                display_url=display_url,
                secret=session_id,
                timeout=request_timeout,
                data=data,
            )
            raw_text = response.content.decode(
                response.encoding or "utf-8",
                errors="replace",
            )
            _check_session_reset_payload(raw_text)
        finally:
            if owns_session:
                active_session.close()


class QuotecastSession:
    """Stateful Quotecast client keeping HTTP affinity and subscriptions."""

    def __init__(
        self,
        user_token: int,
        *,
        http_session: requests.Session | None = None,
        request_timeout: float = 30.0,
        logger: logging.Logger | None = None,
    ) -> None:
        self._user_token = user_token
        self._request_timeout = request_timeout
        self._logger = logger or logging.getLogger(self.__module__)
        self._owns_http_session = http_session is None
        self._http_session = (
            http_session
            if http_session is not None
            else TickerFetcher.build_session()
        )
        self._session_id: str | None = None
        self._subscriptions: dict[str, list[MetricType]] = {}

    @property
    def session_id(self) -> str | None:
        return self._session_id

    @property
    def subscriptions(self) -> dict[str, list[MetricType]]:
        return {k: list(v) for k, v in self._subscriptions.items()}

    def _require_session_id(self) -> str:
        if self._session_id is None:
            return self.connect()
        return self._session_id

    def connect(self) -> str:
        """Acquire a fresh Quotecast ``session_id`` on the owned HTTP session."""
        self._session_id = TickerFetcher.get_session_id(
            user_token=self._user_token,
            logger=self._logger,
            session=self._http_session,
            request_timeout=self._request_timeout,
        )
        return self._session_id

    def subscribe(
        self,
        request_map: Mapping[str, Sequence[MetricType]],
    ) -> None:
        """Subscribe to metrics and remember them for ``reconnect()``."""
        req = TickerRequest(
            request_type="subscription",
            request_map={k: list(v) for k, v in request_map.items()},
        )
        sid = self._require_session_id()
        TickerFetcher.subscribe(
            ticker_request=req,
            session_id=sid,
            session=self._http_session,
            logger=self._logger,
            request_timeout=self._request_timeout,
        )
        for vwd_id, metrics in req.request_map.items():
            existing = self._subscriptions.setdefault(vwd_id, [])
            for metric in metrics:
                if metric not in existing:
                    existing.append(metric)

    def unsubscribe(
        self,
        request_map: Mapping[str, Sequence[MetricType]],
    ) -> None:
        """Unsubscribe from metrics and update tracked subscriptions."""
        req = TickerRequest(
            request_type="unsubscription",
            request_map={k: list(v) for k, v in request_map.items()},
        )
        sid = self._require_session_id()
        TickerFetcher.subscribe(
            ticker_request=req,
            session_id=sid,
            session=self._http_session,
            logger=self._logger,
            request_timeout=self._request_timeout,
        )
        for vwd_id, metrics in req.request_map.items():
            existing = self._subscriptions.get(vwd_id)
            if existing is None:
                continue
            remaining = [m for m in existing if m not in metrics]
            if remaining:
                self._subscriptions[vwd_id] = remaining
            else:
                del self._subscriptions[vwd_id]

    def poll(self) -> Ticker:
        """Long-poll the Quotecast feed on the active session."""
        sid = self._require_session_id()
        return TickerFetcher.fetch_ticker(
            session_id=sid,
            session=self._http_session,
            logger=self._logger,
            request_timeout=self._request_timeout,
        )

    def reconnect(self) -> str:
        """Acquire a new ``session_id`` and replay all active subscriptions."""
        sid = self.connect()
        if self._subscriptions:
            req = TickerRequest(
                request_type="subscription",
                request_map=self.subscriptions,
            )
            TickerFetcher.subscribe(
                ticker_request=req,
                session_id=sid,
                session=self._http_session,
                logger=self._logger,
                request_timeout=self._request_timeout,
            )
        return sid

    def close(self) -> None:
        if self._owns_http_session:
            self._http_session.close()

    def __enter__(self) -> QuotecastSession:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()
