from __future__ import annotations

from collections.abc import Mapping
import json
import logging
from typing import Any, Literal, overload

from pydantic import ValidationError
import requests

from degiro_connector.core.exceptions import (
    DeGiroHTTPError,
    DeGiroTransportError,
    DeGiroValidationError,
    SessionExpiredError,
)
from degiro_connector.core.http import (
    build_http_session,
    missing_default_headers,
    redact_secret,
)
from degiro_connector.quotecast import urls
from degiro_connector.quotecast.models.chart import Chart, ChartRequest


def _strip_jsonp(text: str, callback: str) -> str:
    stripped = text.strip().rstrip(";").strip()
    prefix = f"{callback}("
    if not stripped.startswith(prefix) or not stripped.endswith(")"):
        raise ValueError(f"Unexpected JSONP payload for callback {callback!r}.")
    return stripped[len(prefix):-1]


class ChartFetcher:
    def __init__(
        self,
        user_token: int,
        logger: logging.Logger | None = None,
        http_session: requests.Session | None = None,
        request_timeout: float = 30.0,
    ) -> None:
        self.__user_token = user_token
        self.__logger = logger or logging.getLogger(self.__module__)
        self._request_timeout = request_timeout
        self._owns_http_session = http_session is None
        self._http_session = (
            http_session if http_session is not None else self.build_session()
        )

    @staticmethod
    def build_session(
        headers: Mapping[str, str] | None = None,
    ) -> requests.Session:
        return build_http_session(headers=headers)

    @property
    def user_token(self) -> int:
        return self.__user_token

    @property
    def logger(self) -> logging.Logger:
        return self.__logger

    @staticmethod
    def build_params(
        chart_request: ChartRequest,
        user_token: int,
    ) -> dict[str, Any]:
        params = chart_request.model_dump(
            by_alias=True,
            exclude={"override"},
            exclude_none=True,
            mode="json",
        )
        if "userToken" not in params:
            params["userToken"] = user_token
        params.update(chart_request.override)
        return params

    @overload
    def get_chart(
        self,
        chart_request: ChartRequest,
        logger: logging.Logger | None = None,
        *,
        raw: Literal[True],
        session: requests.Session | None = None,
        request_timeout: float | None = None,
    ) -> dict[str, Any]: ...

    @overload
    def get_chart(
        self,
        chart_request: ChartRequest,
        logger: logging.Logger | None = None,
        raw: Literal[False] = False,
        session: requests.Session | None = None,
        request_timeout: float | None = None,
    ) -> Chart: ...

    def get_chart(
        self,
        chart_request: ChartRequest,
        logger: logging.Logger | None = None,
        raw: bool = False,
        session: requests.Session | None = None,
        request_timeout: float | None = None,
    ) -> Chart | dict[str, Any]:
        """Fetch chart data from DEGIRO's charting endpoint."""
        active_session = session if session is not None else self._http_session
        del logger  # retained in signature for call-site compatibility
        timeout = (
            self._request_timeout if request_timeout is None else request_timeout
        )
        params = self.build_params(
            chart_request=chart_request,
            user_token=self.__user_token,
        )
        secret_token = str(params.get("userToken", self.__user_token))
        extra_headers = (
            missing_default_headers(active_session)
            if session is not None or not self._owns_http_session
            else None
        )
        http_request = requests.Request(
            method="GET",
            url=urls.CHART,
            params=params,
            headers=extra_headers,
        )
        prepped = active_session.prepare_request(http_request)

        try:
            response = active_session.send(prepped, timeout=timeout)
        except requests.RequestException as exc:
            raise DeGiroTransportError(
                redact_secret(str(exc), secret_token),
                exc,
            ) from exc

        if response.status_code == 401:
            raise SessionExpiredError(
                "Quotecast chart request unauthorized.",
                status_code=response.status_code,
                response_text=response.text,
            )
        if not response.ok:
            raise DeGiroHTTPError(
                status_code=response.status_code,
                url=urls.CHART,
                response_text=response.text,
            )

        callback = str(params.get("callback", chart_request.callback))
        raw_text = response.content.decode(
            response.encoding or "utf-8",
            errors="replace",
        )
        try:
            response_map = json.loads(_strip_jsonp(raw_text, callback))
        except (ValueError, json.JSONDecodeError) as exc:
            raise DeGiroValidationError(raw_data=raw_text, cause=exc) from exc

        if not isinstance(response_map, dict):
            raise DeGiroValidationError(
                raw_data=raw_text,
                cause=TypeError(
                    f"Expected JSON object, got {type(response_map).__name__}."
                ),
            )
        if raw:
            return response_map
        try:
            return Chart.model_validate(obj=response_map)
        except ValidationError as exc:
            raise DeGiroValidationError(raw_data=raw_text, cause=exc) from exc

    def close(self) -> None:
        """Close the owned HTTP session, if any."""
        if self._owns_http_session:
            self._http_session.close()

    def __enter__(self) -> ChartFetcher:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()
