from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
import math
from types import MappingProxyType
from typing import Any

from isodate import Duration

from degiro_connector.quotecast.models.metric import (
    has_space_or_control,
    load_timezone,
    validate_finite_float,
)


def _assert_finite_scalar(value: object) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"Non-finite float value is not allowed: {value!r}")


def _freeze_json_value(value: object) -> Any:
    _assert_finite_scalar(value)
    if isinstance(value, Mapping):
        return MappingProxyType({k: _freeze_json_value(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_json_value(item) for item in value)
    return value


def _validate_optional_finite_float(
    value: float | None,
    field_name: str,
) -> float | None:
    return None if value is None else validate_finite_float(value, field_name)


def _validate_non_empty_str(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string.")
    return value


def _validate_datetime(value: object, field_name: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{field_name} must be a datetime, got {type(value).__name__}.")


def _validate_spec_token(value: str, field_name: str) -> None:
    _validate_non_empty_str(value, field_name)
    if any(ch.isspace() or ch == ":" for ch in value):
        raise ValueError(f"{field_name} must not contain whitespace or ':': {value!r}")


class Interval(str, Enum):
    PT15S = "PT15S"
    PT30S = "PT30S"
    PT1M = "PT1M"
    PT5M = "PT5M"
    PT15M = "PT15M"
    PT30M = "PT30M"
    PT60M = "PT60M"
    PT1H = "PT1H"
    P1D = "P1D"
    P1W = "P1W"
    P1M = "P1M"
    P3M = "P3M"
    P6M = "P6M"
    P1Y = "P1Y"
    P3Y = "P3Y"
    P5Y = "P5Y"
    P10Y = "P10Y"
    P50Y = "P50Y"
    YTD = "YTD"


# Months, years, and YTD have no fixed length, so they are not compared.
_FIXED_DURATIONS: Mapping[Interval, timedelta] = MappingProxyType(
    {
        Interval.PT15S: timedelta(seconds=15),
        Interval.PT30S: timedelta(seconds=30),
        Interval.PT1M: timedelta(minutes=1),
        Interval.PT5M: timedelta(minutes=5),
        Interval.PT15M: timedelta(minutes=15),
        Interval.PT30M: timedelta(minutes=30),
        Interval.PT60M: timedelta(hours=1),
        Interval.PT1H: timedelta(hours=1),
        Interval.P1D: timedelta(days=1),
        Interval.P1W: timedelta(weeks=1),
    }
)


class SeriesKind(str, Enum):
    INFO = "info"
    PRICE = "price"
    VOLUME = "volume"
    OHLC = "ohlc"


@dataclass(frozen=True, slots=True)
class SeriesSpec:
    kind: SeriesKind
    issue_id: str
    prefix: str = "issueid"

    def __post_init__(self) -> None:
        if not isinstance(self.kind, SeriesKind):
            raise TypeError(
                f"kind must be a SeriesKind, got {type(self.kind).__name__}."
            )
        _validate_spec_token(self.issue_id, "issue_id")
        _validate_spec_token(self.prefix, "prefix")

    @classmethod
    def info(cls, issue_id: str, *, prefix: str = "issueid") -> SeriesSpec:
        return cls(kind=SeriesKind.INFO, issue_id=issue_id, prefix=prefix)

    @classmethod
    def price(cls, issue_id: str, *, prefix: str = "issueid") -> SeriesSpec:
        return cls(kind=SeriesKind.PRICE, issue_id=issue_id, prefix=prefix)

    @classmethod
    def volume(cls, issue_id: str, *, prefix: str = "issueid") -> SeriesSpec:
        return cls(kind=SeriesKind.VOLUME, issue_id=issue_id, prefix=prefix)

    @classmethod
    def ohlc(cls, issue_id: str, *, prefix: str = "issueid") -> SeriesSpec:
        return cls(kind=SeriesKind.OHLC, issue_id=issue_id, prefix=prefix)

    def to_wire(self) -> str:
        if self.kind is SeriesKind.INFO:
            return f"{self.prefix}:{self.issue_id}"
        return f"{self.kind.value}:{self.prefix}:{self.issue_id}"


@dataclass(frozen=True, slots=True)
class RawSeriesSpec:
    spec: str

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.spec, "spec")
        if any(ch.isspace() for ch in self.spec):
            raise ValueError(f"spec must not contain whitespace: {self.spec!r}")

    def to_wire(self) -> str:
        return self.spec


SeriesSpecItem = SeriesSpec | RawSeriesSpec


def _validate_series_items(
    series: Sequence[SeriesSpecItem],
) -> tuple[SeriesSpecItem, ...]:
    items = tuple(series)
    if not items:
        raise ValueError("series must contain at least one SeriesSpec item.")
    for item in items:
        if not isinstance(item, (SeriesSpec, RawSeriesSpec)):
            raise TypeError(
                "series items must be SeriesSpec or RawSeriesSpec, "
                f"got {type(item).__name__}."
            )
    return items


# Fields of ``ChartRequest``: set there, they are validated.
_RESERVED_PARAMS = frozenset(
    {"series", "period", "resolution", "format", "culture", "tz"}
)


def _validate_extra_params(
    extra_params: Mapping[str, str] | None,
) -> Mapping[str, str]:
    copied: dict[str, str] = {}
    for key, value in (extra_params or {}).items():
        _validate_non_empty_str(key, "extra_params key")
        if key in _RESERVED_PARAMS:
            raise ValueError(f"extra_params must not override {key!r}.")
        if not isinstance(value, str):
            raise TypeError(
                f"extra_params value for {key!r} must be str, "
                f"got {type(value).__name__}."
            )
        copied[key] = value
    if "callback" in copied and not copied["callback"].strip():
        raise ValueError("extra_params['callback'] must not be empty.")
    return MappingProxyType(copied)


def _validate_period(period: Interval, resolution: Interval) -> None:
    if not isinstance(period, Interval):
        raise TypeError(f"period must be an Interval, got {type(period).__name__}.")
    if not isinstance(resolution, Interval):
        raise TypeError(
            f"resolution must be an Interval, got {type(resolution).__name__}."
        )
    if resolution is Interval.YTD:
        raise ValueError("Interval.YTD is only valid as a period, not as a resolution.")
    length, step = _FIXED_DURATIONS.get(period), _FIXED_DURATIONS.get(resolution)
    if length is not None and step is not None and step > length:
        raise ValueError(
            f"resolution ({resolution.value}) must not exceed period ({period.value})."
        )


def _validate_culture(culture: str) -> str:
    if has_space_or_control(_validate_non_empty_str(culture, "culture")):
        raise ValueError(f"culture must not contain whitespace: {culture!r}")
    return culture


def _validate_tz(tz: str) -> str:
    if tz != "UTC":  # the default must work without a timezone database
        load_timezone(tz, "tz")
    return tz


@dataclass(frozen=True, slots=True, init=False)
class ChartRequest:
    series: tuple[SeriesSpecItem, ...]
    period: Interval
    resolution: Interval
    culture: str
    tz: str
    extra_params: Mapping[str, str]

    def __init__(
        self,
        series: Sequence[SeriesSpecItem],
        period: Interval,
        resolution: Interval,
        culture: str = "en-US",
        tz: str = "UTC",
        extra_params: Mapping[str, str] | None = None,
    ) -> None:
        validated_series = _validate_series_items(series)
        _validate_period(period, resolution)
        validated_culture = _validate_culture(culture)
        validated_tz = _validate_tz(tz)
        validated_extra = _validate_extra_params(extra_params)

        object.__setattr__(self, "series", validated_series)
        object.__setattr__(self, "period", period)
        object.__setattr__(self, "resolution", resolution)
        object.__setattr__(self, "culture", validated_culture)
        object.__setattr__(self, "tz", validated_tz)
        object.__setattr__(self, "extra_params", validated_extra)


def _validate_optional_timestamp(point: PricePoint | VolumePoint | OhlcBar) -> None:
    if point.timestamp is not None:
        _validate_datetime(point.timestamp, "timestamp")


@dataclass(frozen=True, slots=True)
class PricePoint:
    timestamp: datetime | None
    price: float | None

    def __post_init__(self) -> None:
        _validate_optional_timestamp(self)
        object.__setattr__(
            self, "price", _validate_optional_finite_float(self.price, "price")
        )


@dataclass(frozen=True, slots=True)
class VolumePoint:
    timestamp: datetime | None
    volume: float | None

    def __post_init__(self) -> None:
        _validate_optional_timestamp(self)
        object.__setattr__(
            self, "volume", _validate_optional_finite_float(self.volume, "volume")
        )


@dataclass(frozen=True, slots=True)
class OhlcBar:
    timestamp: datetime | None
    open: float | None
    high: float | None
    low: float | None
    close: float | None

    def __post_init__(self) -> None:
        _validate_optional_timestamp(self)
        for field_name in ("open", "high", "low", "close"):
            raw = getattr(self, field_name)
            object.__setattr__(
                self, field_name, _validate_optional_finite_float(raw, field_name)
            )


def _freeze_series(
    series: PriceSeries | VolumeSeries | OhlcSeries | RawTimeSeries, items: str
) -> None:
    """Validate the times of *series* and copy its *items* field to a tuple."""
    _validate_datetime(series.expires, "expires")
    _validate_datetime(series.start, "start")
    object.__setattr__(series, items, tuple(getattr(series, items)))


@dataclass(frozen=True, slots=True)
class PriceSeries:
    """Like every series, ``start`` and timestamps are in the requested ``tz``.

    DEGIRO sends them without an offset, so they are naive ``datetime`` objects.
    """

    id: str
    expires: datetime
    start: datetime
    resolution: timedelta | Duration
    points: tuple[PricePoint, ...]

    def __post_init__(self) -> None:
        _freeze_series(self, "points")


@dataclass(frozen=True, slots=True)
class VolumeSeries:
    id: str
    expires: datetime
    start: datetime
    resolution: timedelta | Duration
    points: tuple[VolumePoint, ...]

    def __post_init__(self) -> None:
        _freeze_series(self, "points")


@dataclass(frozen=True, slots=True)
class OhlcSeries:
    id: str
    expires: datetime
    start: datetime
    resolution: timedelta | Duration
    bars: tuple[OhlcBar, ...]

    def __post_init__(self) -> None:
        _freeze_series(self, "bars")


@dataclass(frozen=True, slots=True)
class RawTimeSeries:
    id: str
    expires: datetime
    start: datetime
    resolution: timedelta | Duration
    rows: tuple[tuple[Any, ...], ...]

    def __post_init__(self) -> None:
        _freeze_series(self, "rows")
        if not self.rows:
            return
        expected_width = len(self.rows[0])
        if expected_width == 0:
            raise ValueError("RawTimeSeries rows must not be empty.")
        frozen_rows: list[tuple[Any, ...]] = []
        for row in self.rows:
            if len(row) != expected_width:
                raise ValueError(
                    f"RawTimeSeries rows must have uniform width {expected_width}, "
                    f"got {len(row)}."
                )
            if row[0] is not None:
                _validate_datetime(row[0], "RawTimeSeries row[0]")
            frozen_rows.append(
                (row[0], *(_freeze_json_value(cell) for cell in row[1:]))
            )
        object.__setattr__(self, "rows", tuple(frozen_rows))


@dataclass(frozen=True, slots=True)
class ObjectSeries:
    id: str
    expires: datetime
    data: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "data", _freeze_json_value(dict(self.data)))


ChartSeries = PriceSeries | VolumeSeries | OhlcSeries | RawTimeSeries | ObjectSeries


@dataclass(frozen=True, slots=True)
class Chart:
    start: str
    end: str
    resolution: str
    series: tuple[ChartSeries, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "series", tuple(self.series))
