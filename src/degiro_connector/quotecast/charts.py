"""Historical chart service returning discriminated, timestamp-resolved series."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from degiro_connector.core.exceptions import DeGiroValidationError
from degiro_connector.quotecast import urls
from degiro_connector.quotecast.codec import (
    UNREADABLE_PAYLOAD_ERRORS,
    build_redacted_validation_error,
    is_finite_number,
    parse_iso_datetime,
    parse_times_spec,
    resolve_step_timestamp,
    strip_jsonp,
    validate_user_token,
)
from degiro_connector.quotecast.models.chart import (
    Chart,
    ChartRequest,
    ChartSeries,
    ObjectSeries,
    OhlcBar,
    OhlcSeries,
    PricePoint,
    PriceSeries,
    RawTimeSeries,
    VolumePoint,
    VolumeSeries,
)
from degiro_connector.quotecast.transport import QuotecastTransport

__all__ = ["ChartService"]

# Series class, its field for the items, the item class, and the cells in a row.
_TYPED_SERIES: dict[str, tuple[type[Any], str, type[Any], int]] = {
    "price": (PriceSeries, "points", PricePoint, 2),
    "volume": (VolumeSeries, "points", VolumePoint, 2),
    "ohlc": (OhlcSeries, "bars", OhlcBar, 5),
}
_DEFAULT_CALLBACK = "vwd.hchart.seriesRequestManager.sync_response"


def _require_str(mapping: dict[str, Any], key: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str):
        raise ValueError(f"Expected string for {key!r}, got {type(value).__name__}.")
    if not value.strip():
        raise ValueError(f"Expected non-empty string for {key!r}.")
    return value


def _parse_optional_float(value: object) -> float | None:
    if value is None:
        return None
    if not is_finite_number(value):
        raise ValueError(f"Expected finite number or None, got {value!r}.")
    return float(value)


def _require_row(row: object, *, expected_len: int | None, label: str) -> list[Any]:
    if not isinstance(row, list):
        raise ValueError(f"Expected list row for {label}, got {type(row).__name__}.")
    if expected_len is not None and len(row) != expected_len:
        raise ValueError(
            f"Expected {expected_len} elements in {label} row, got {len(row)}."
        )
    if expected_len is None and not row:
        raise ValueError(f"Expected non-empty row for {label}.")
    return row


def _parse_rows(
    raw: dict[str, Any], series_id: str, *, label: str, width: int | None
) -> tuple[dict[str, Any], list[tuple[datetime | None, list[Any]]]]:
    """Return the start and resolution, then each row as a timestamp and its cells."""
    times = _require_str(raw, "times")
    data = raw.get("data")
    if not isinstance(data, list):
        raise ValueError(
            f"Expected list data for timeseries {series_id!r}, "
            f"got {type(data).__name__}."
        )
    start, resolution = parse_times_spec(times)
    rows = []
    for row in data:
        step, *cells = _require_row(row, expected_len=width, label=label)
        timestamp = resolve_step_timestamp(
            start, resolution, _parse_optional_float(step)
        )
        rows.append((timestamp, cells))
    return {"start": start, "resolution": resolution}, rows


def _parse_timeseries(
    series_id: str, series_type: str, expires: datetime, raw: dict[str, Any]
) -> ChartSeries:
    prefix = series_id.split(":", 1)[0]
    kind = "ohlc" if series_type == "ohlc" else prefix
    fields: dict[str, Any] = {"id": series_id, "expires": expires}
    if kind not in _TYPED_SERIES:
        times, rows = _parse_rows(raw, series_id, label="raw", width=None)
        return RawTimeSeries(
            **fields, **times, rows=tuple((ts, *cells) for ts, cells in rows)
        )
    series_cls, items_field, item_cls, width = _TYPED_SERIES[kind]
    times, rows = _parse_rows(raw, series_id, label=kind, width=width)
    fields[items_field] = tuple(
        item_cls(ts, *map(_parse_optional_float, cells)) for ts, cells in rows
    )
    series: ChartSeries = series_cls(**fields, **times)
    return series


def _parse_series(raw: object) -> ChartSeries:
    if not isinstance(raw, dict):
        raise ValueError(f"Expected dict for series entry, got {type(raw).__name__}.")
    series_id = _require_str(raw, "id")
    series_type = _require_str(raw, "type")
    expires = parse_iso_datetime(_require_str(raw, "expires"))
    if series_type == "object":
        data = raw.get("data")
        if not isinstance(data, dict):
            raise ValueError(
                f"Expected dict data for object series {series_id!r}, "
                f"got {type(data).__name__}."
            )
        return ObjectSeries(id=series_id, expires=expires, data=data)
    if series_type in ("time", "ohlc"):
        return _parse_timeseries(series_id, series_type, expires, raw)
    raise ValueError(f"Unsupported chart series type: {series_type!r}")


def _parse_chart(payload: dict[str, Any]) -> Chart:
    raw_series = payload.get("series")
    if not isinstance(raw_series, list):
        raise ValueError(
            f"Expected list for 'series', got {type(raw_series).__name__}."
        )
    return Chart(
        start=_require_str(payload, "start"),
        end=_require_str(payload, "end"),
        resolution=_require_str(payload, "resolution"),
        series=tuple(_parse_series(item) for item in raw_series),
    )


class ChartService:
    def __init__(self, transport: QuotecastTransport, user_token: int) -> None:
        self._transport = transport
        self._user_token = validate_user_token(user_token)

    def get(self, request: ChartRequest) -> Chart:
        params: dict[str, Any] = {
            "callback": _DEFAULT_CALLBACK,
            "culture": request.culture,
            "format": "json",
            "period": request.period.value,
            "requestid": "1",
            "resolution": request.resolution.value,
            "series": [spec.to_wire() for spec in request.series],
            "tz": request.tz,
            "userToken": self._user_token,
        }
        params.update(request.extra_params)
        secret = str(params.get("userToken", self._user_token))
        response = self._transport.request(
            "GET",
            urls.CHART,
            display_url=urls.CHART,
            secret=secret,
            params=params,
            unauthorized_message="Quotecast chart request unauthorized.",
        )
        validation_error: DeGiroValidationError | None = None
        try:
            payload = strip_jsonp(response.text, callback=str(params["callback"]))
            return _parse_chart(payload)
        except DeGiroValidationError as exc:
            validation_error = build_redacted_validation_error(
                exc.raw_data,
                exc.cause,
                secret,
            )
        except UNREADABLE_PAYLOAD_ERRORS as exc:
            validation_error = build_redacted_validation_error(
                response.text,
                exc,
                secret,
            )
        # Raised outside ``except`` so neither __cause__ nor __context__ leaks secret.
        raise validation_error
