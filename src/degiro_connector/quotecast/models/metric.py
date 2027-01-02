from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
import math
from typing import TypeGuard
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_FORBIDDEN_VWD_CHARS = frozenset(";()")


class MetricType(str, Enum):
    LastDate = "LastDate"
    LastTime = "LastTime"
    LastPrice = "LastPrice"
    LastVolume = "LastVolume"
    A1Price = "A1Price"
    A2Price = "A2Price"
    A3Price = "A3Price"
    A4Price = "A4Price"
    A5Price = "A5Price"
    A6Price = "A6Price"
    A7Price = "A7Price"
    A8Price = "A8Price"
    A9Price = "A9Price"
    A10Price = "A10Price"
    A1Volume = "A1Volume"
    A2Volume = "A2Volume"
    A3Volume = "A3Volume"
    A4Volume = "A4Volume"
    A5Volume = "A5Volume"
    A6Volume = "A6Volume"
    A7Volume = "A7Volume"
    A8Volume = "A8Volume"
    A9Volume = "A9Volume"
    A10Volume = "A10Volume"
    A1Orders = "A1Orders"
    A2Orders = "A2Orders"
    A3Orders = "A3Orders"
    A4Orders = "A4Orders"
    A5Orders = "A5Orders"
    A6Orders = "A6Orders"
    A7Orders = "A7Orders"
    A8Orders = "A8Orders"
    A9Orders = "A9Orders"
    A10Orders = "A10Orders"
    B1Price = "B1Price"
    B2Price = "B2Price"
    B3Price = "B3Price"
    B4Price = "B4Price"
    B5Price = "B5Price"
    B6Price = "B6Price"
    B7Price = "B7Price"
    B8Price = "B8Price"
    B9Price = "B9Price"
    B10Price = "B10Price"
    B1Volume = "B1Volume"
    B2Volume = "B2Volume"
    B3Volume = "B3Volume"
    B4Volume = "B4Volume"
    B5Volume = "B5Volume"
    B6Volume = "B6Volume"
    B7Volume = "B7Volume"
    B8Volume = "B8Volume"
    B9Volume = "B9Volume"
    B10Volume = "B10Volume"
    B1Orders = "B1Orders"
    B2Orders = "B2Orders"
    B3Orders = "B3Orders"
    B4Orders = "B4Orders"
    B5Orders = "B5Orders"
    B6Orders = "B6Orders"
    B7Orders = "B7Orders"
    B8Orders = "B8Orders"
    B9Orders = "B9Orders"
    B10Orders = "B10Orders"
    BidVolume = "BidVolume"
    BidPrice = "BidPrice"
    AskVolume = "AskVolume"
    AskPrice = "AskPrice"
    OpenPrice = "OpenPrice"
    HighPrice = "HighPrice"
    LowPrice = "LowPrice"
    PreviousClosePrice = "PreviousClosePrice"
    PreviousCloseDate = "PreviousCloseDate"
    CumulativeVolume = "CumulativeVolume"
    FullName = "FullName"
    RelativeDifference = "RelativeDifference"
    AbsoluteDifference = "AbsoluteDifference"


def is_strict_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def is_finite_number(value: object) -> TypeGuard[int | float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def validate_finite_float(value: object, field_name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must not be a boolean.")
    if not isinstance(value, (int, float)):
        raise TypeError(
            f"{field_name} must be int or float, got {type(value).__name__}."
        )
    if not is_finite_number(value):
        raise ValueError(f"{field_name} must be finite, got {value!r}.")
    return float(value)


def has_space_or_control(value: str) -> bool:
    return any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value)


def load_timezone(name: str, field_name: str) -> ZoneInfo:
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"{field_name} must be a non-empty timezone name.")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ValueError(
            f"Unknown timezone: {name!r} (or no timezone database; "
            "install the tzdata package)."
        ) from exc


def validate_vwd_id(vwd_id: str) -> str:
    if not isinstance(vwd_id, str) or not vwd_id:
        raise ValueError("vwd_id must be a non-empty string.")
    if has_space_or_control(vwd_id) or not _FORBIDDEN_VWD_CHARS.isdisjoint(vwd_id):
        raise ValueError(
            "vwd_id must not contain whitespace, control characters, or "
            f"delimiters: {vwd_id!r}"
        )
    return vwd_id


def validate_response_timing(
    response_datetime: datetime,
    request_duration: timedelta,
) -> datetime:
    if response_datetime.tzinfo is None or response_datetime.utcoffset() is None:
        raise ValueError("response_datetime must be timezone-aware.")
    if request_duration < timedelta(0):
        raise ValueError("request_duration must not be negative.")
    return response_datetime.astimezone(timezone.utc)


def _validate_metric_identity(vwd_id: str, metric_type: MetricType) -> None:
    validate_vwd_id(vwd_id)
    if not isinstance(metric_type, MetricType):
        raise TypeError(
            f"metric_type must be a MetricType, got {type(metric_type).__name__}."
        )


@dataclass(frozen=True, slots=True)
class MetricKey:
    vwd_id: str
    metric_type: MetricType

    def __post_init__(self) -> None:
        _validate_metric_identity(self.vwd_id, self.metric_type)


@dataclass(frozen=True, slots=True)
class NumericMetric:
    vwd_id: str
    metric_type: MetricType
    value: float

    def __post_init__(self) -> None:
        _validate_metric_identity(self.vwd_id, self.metric_type)
        coerced = validate_finite_float(self.value, "NumericMetric value")
        object.__setattr__(self, "value", coerced)

    @property
    def key(self) -> MetricKey:
        return MetricKey(vwd_id=self.vwd_id, metric_type=self.metric_type)


@dataclass(frozen=True, slots=True)
class TextMetric:
    vwd_id: str
    metric_type: MetricType
    value: str

    def __post_init__(self) -> None:
        _validate_metric_identity(self.vwd_id, self.metric_type)
        if not isinstance(self.value, str):
            raise TypeError(
                f"TextMetric value must be a str, got {type(self.value).__name__}."
            )

    @property
    def key(self) -> MetricKey:
        return MetricKey(vwd_id=self.vwd_id, metric_type=self.metric_type)


Metric = NumericMetric | TextMetric
