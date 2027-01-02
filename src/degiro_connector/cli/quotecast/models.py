"""Quotecast CLI input models, enum converters, and chart serialization."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from enum import Enum
import math
from typing import Annotated, Any, Literal, TypeVar

from cyclopts import Token as CycloptsToken
from isodate import Duration, duration_isoformat
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from degiro_connector.cli.quotecast.context import QuotecastContext
from degiro_connector.quotecast import (
    Chart,
    ChartRequest,
    ChartSeries,
    Interval,
    MetricType,
    ObjectSeries,
    OhlcBar,
    OhlcSeries,
    PricePoint,
    PriceSeries,
    RawSeriesSpec,
    RawTimeSeries,
    SeriesKind,
    SeriesSpec,
    SeriesSpecItem,
    VolumePoint,
    VolumeSeries,
)
from degiro_connector.quotecast.codec import normalize_subscription_map
from degiro_connector.quotecast.models.metric import load_timezone

DEFAULT_CHART_KINDS: tuple[SeriesKind, ...] = (
    SeriesKind.INFO,
    SeriesKind.PRICE,
    SeriesKind.OHLC,
    SeriesKind.VOLUME,
)
DEFAULT_QUOTE_METRICS: tuple[MetricType, ...] = (
    MetricType.LastDate,
    MetricType.LastTime,
    MetricType.LastPrice,
    MetricType.LastVolume,
)

_INTERVAL_LOOKUP: dict[str, Interval] = {item.value.lower(): item for item in Interval}
_SERIES_KIND_LOOKUP: dict[str, SeriesKind] = {
    item.value.lower(): item for item in SeriesKind
}
_METRIC_LOOKUP: dict[str, MetricType] = {
    item.value.lower(): item for item in MetricType
}

# ---------------------------------------------------------------------------
# Case-insensitive enum normalizers & Cyclopts converters
# ---------------------------------------------------------------------------


_EnumT = TypeVar("_EnumT", bound=Enum)


def _parse_enum_choice(
    value: Any,
    enum_cls: type[_EnumT],
    lookup: Mapping[str, _EnumT],
    label: str,
) -> _EnumT:
    if isinstance(value, enum_cls):
        return value
    if isinstance(value, str):
        match = lookup.get(value.strip().lower())
        if match is not None:
            return match
    valid = ", ".join(item.value for item in enum_cls)
    raise ValueError(f"Invalid {label} {value!r}. Valid choices: {valid}.")


def _parse_metric_type(value: Any) -> MetricType:
    if isinstance(value, MetricType):
        return value
    if isinstance(value, str):
        norm = value.strip().lower().replace("-", "").replace("_", "")
        match = _METRIC_LOOKUP.get(norm)
        if match is not None:
            return match
    raise ValueError(f"Unknown MetricType: {value!r}.")


def _parse_interval(value: Any) -> Interval:
    return _parse_enum_choice(value, Interval, _INTERVAL_LOOKUP, "interval")


def _parse_series_kind(value: Any) -> SeriesKind:
    return _parse_enum_choice(value, SeriesKind, _SERIES_KIND_LOOKUP, "series kind")


CliInterval = Annotated[Interval, BeforeValidator(_parse_interval)]
CliSeriesKind = Annotated[SeriesKind, BeforeValidator(_parse_series_kind)]
CliMetricType = Annotated[MetricType, BeforeValidator(_parse_metric_type)]


def _interval_converter(_type: Any, tokens: Sequence[CycloptsToken]) -> Interval:
    if len(tokens) != 1:
        raise ValueError("Expected a single interval value.")
    return _parse_interval(tokens[0].value)


def _series_kind_list_converter(
    _type: Any,
    tokens: Sequence[CycloptsToken],
) -> list[SeriesKind]:
    return [_parse_series_kind(tok.value) for tok in tokens]


def _metric_list_converter(
    _type: Any,
    tokens: Sequence[CycloptsToken],
) -> list[MetricType]:
    return [_parse_metric_type(tok.value) for tok in tokens]


# ---------------------------------------------------------------------------
# Canonical Chart serialization
# ---------------------------------------------------------------------------


def _unfreeze_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _unfreeze_json(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_unfreeze_json(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _iso_dt(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _iso_resolution(value: timedelta | Duration) -> str:
    return str(duration_isoformat(value))


_SERIES_KINDS: dict[type[ChartSeries], str] = {
    ObjectSeries: "info",
    PriceSeries: "price",
    VolumeSeries: "volume",
    OhlcSeries: "ohlc",
    RawTimeSeries: "raw",
}


def _serialize_points(
    points: Sequence[PricePoint | VolumePoint | OhlcBar], prefix: dict[str, str]
) -> list[dict[str, Any]]:
    return [
        {**prefix, **asdict(point), "timestamp": _iso_dt(point.timestamp)}
        for point in points
    ]


def _serialize_series(
    series: ChartSeries,
    *,
    include_series_id: bool = False,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "kind": _SERIES_KINDS[type(series)],
        "id": series.id,
        "expires": series.expires.isoformat(),
    }
    if isinstance(series, ObjectSeries):
        return {**result, "data": _unfreeze_json(series.data)}
    result["start"] = series.start.isoformat()
    result["resolution"] = _iso_resolution(series.resolution)
    if isinstance(series, RawTimeSeries):
        return {**result, "rows": _unfreeze_json(series.rows)}
    prefix = {"series_id": series.id} if include_series_id else {}
    if isinstance(series, OhlcSeries):
        return {**result, "bars": _serialize_points(series.bars, prefix)}
    return {**result, "points": _serialize_points(series.points, prefix)}


def serialize_chart(chart: Chart) -> dict[str, Any]:
    """Convert a ``Chart`` into JSON-native dicts with a ``kind`` discriminator."""
    counts = Counter(type(item) for item in chart.series)
    return {
        "start": chart.start,
        "end": chart.end,
        "resolution": chart.resolution,
        "series": [
            _serialize_series(item, include_series_id=counts[type(item)] > 1)
            for item in chart.series
        ],
    }


# ---------------------------------------------------------------------------
# Pydantic command input models & schema metadata
# ---------------------------------------------------------------------------


def _validate_source_tz(value: str) -> str:
    load_timezone(value, "source_tz")
    return value


def _parse_subscribe_spec(raw: str) -> tuple[str, list[MetricType]]:
    vwd_id, sep, raw_metrics = raw.partition("=")
    if sep != "=" or not vwd_id.strip():
        raise ValueError(
            f"Invalid --subscribe {raw!r}; expected 'VWD_ID=Metric1,Metric2'."
        )
    parts = [part.strip() for part in raw_metrics.split(",") if part.strip()]
    if not parts:
        raise ValueError(
            f"Invalid --subscribe {raw!r}; provide at least one metric after '='."
        )
    return vwd_id.strip(), [_parse_metric_type(part) for part in parts]


def _parse_subscribe_specs(
    items: list[str] | None,
) -> dict[str, list[MetricType]] | None:
    if not items:
        return None
    merged: dict[str, list[MetricType]] = {}
    for vwd_id, metrics in map(_parse_subscribe_spec, items):
        _merge_subscription_entries(merged, (vwd_id,), metrics)
    return merged


def _merge_subscription_entries(
    merged: dict[str, list[MetricType]],
    vwd_ids: Sequence[str],
    metrics: Sequence[MetricType],
) -> None:
    for vid in vwd_ids:
        existing = merged.setdefault(vid, [])
        for mt in metrics:
            if mt not in existing:
                existing.append(mt)


def _build_subscription_map(
    *,
    vwd_ids: list[str] | None,
    metrics: list[MetricType] | None,
    subscriptions: dict[str, list[MetricType]] | None,
) -> dict[str, tuple[MetricType, ...]]:
    if metrics and not vwd_ids:
        raise ValueError("--metric requires --vwd-id.")
    if not vwd_ids and subscriptions is None:
        raise ValueError(
            "Provide at least one --vwd-id or --subscribe "
            "(or subscriptions in --json)."
        )
    merged: dict[str, list[MetricType]] = {}
    if vwd_ids:
        chosen: Sequence[MetricType] = (
            tuple(metrics) if metrics else DEFAULT_QUOTE_METRICS
        )
        _merge_subscription_entries(merged, vwd_ids, chosen)
    if subscriptions is not None:
        for vid, sub_metrics in normalize_subscription_map(subscriptions).items():
            _merge_subscription_entries(merged, (vid,), sub_metrics)
    return normalize_subscription_map(merged)


def _parse_extra_params(items: list[str] | None) -> dict[str, str] | None:
    if not items:
        return None
    parsed: dict[str, str] = {}
    for raw in items:
        key, sep, val = raw.partition("=")
        if sep != "=" or not key.strip():
            raise ValueError(f"Invalid --extra-param {raw!r}; expected 'key=value'.")
        parsed[key.strip()] = val
    return parsed


class ChartCommandInput(BaseModel):
    """Input schema for ``degiro-connector quotecast chart``."""

    model_config = ConfigDict(extra="forbid")

    issue_id: str | list[str] | None = None
    kind: list[CliSeriesKind] | None = None
    prefix: str = "issueid"
    series: list[str] | None = None
    period: CliInterval = Interval.P1D
    resolution: CliInterval = Interval.PT60M
    culture: str = "fr-FR"
    tz: str = "Europe/Paris"
    extra_params: dict[str, str] | None = None

    def _normalized_issue_ids(self) -> list[str]:
        if isinstance(self.issue_id, str):
            return [self.issue_id]
        if isinstance(self.issue_id, list):
            return list(self.issue_id)
        return []

    @model_validator(mode="after")
    def _validate_selectors(self) -> ChartCommandInput:
        issue_ids = self._normalized_issue_ids()
        if not issue_ids and not self.series:
            raise ValueError("Provide at least one of --issue-id or --series.")
        if self.kind and not issue_ids:
            raise ValueError("--kind requires --issue-id.")
        return self

    def to_chart_request(self) -> ChartRequest:
        specs: list[SeriesSpecItem] = []
        issue_ids = self._normalized_issue_ids()
        if issue_ids:
            kinds: Sequence[SeriesKind] = (
                self.kind if self.kind else DEFAULT_CHART_KINDS
            )
            for iid in issue_ids:
                for kind in kinds:
                    specs.append(
                        SeriesSpec(kind=kind, issue_id=iid, prefix=self.prefix)
                    )
        if self.series:
            for raw in self.series:
                specs.append(RawSeriesSpec(raw))
        return ChartRequest(
            series=specs,
            period=self.period,
            resolution=self.resolution,
            culture=self.culture,
            tz=self.tz,
            extra_params=self.extra_params,
        )


class QuoteCommandInput(BaseModel):
    """Input schema for ``degiro-connector quotecast quote``."""

    model_config = ConfigDict(extra="forbid")

    vwd_ids: list[str] | None = None
    metrics: list[CliMetricType] | None = None
    subscriptions: dict[str, list[CliMetricType]] | None = None
    source_tz: str = "Europe/Paris"
    polls: int = Field(default=1, ge=1)
    max_heartbeats: int = Field(default=3, ge=0)

    @field_validator("source_tz")
    @classmethod
    def _check_source_tz(cls, value: str) -> str:
        return _validate_source_tz(value)

    @model_validator(mode="after")
    def _check_subscriptions(self) -> QuoteCommandInput:
        self.subscription_map()
        return self

    def subscription_map(self) -> dict[str, tuple[MetricType, ...]]:
        return _build_subscription_map(
            vwd_ids=self.vwd_ids,
            metrics=self.metrics,
            subscriptions=self.subscriptions,
        )


class StreamCommandInput(BaseModel):
    """Input schema for ``degiro-connector quotecast stream``."""

    model_config = ConfigDict(extra="forbid")

    vwd_ids: list[str] | None = None
    metrics: list[CliMetricType] | None = None
    subscriptions: dict[str, list[CliMetricType]] | None = None
    mode: Literal["snapshot", "batch"] = "snapshot"
    source_tz: str = "Europe/Paris"
    max_batches: int | None = Field(default=None, ge=1)
    duration: float | None = None
    auto_reconnect: bool = True
    max_reconnects: int | None = Field(default=None, ge=0)
    include_heartbeats: bool = False
    evict_on_unsubscribe: bool = True
    live: bool | None = None

    @field_validator("source_tz")
    @classmethod
    def _check_source_tz(cls, value: str) -> str:
        return _validate_source_tz(value)

    @field_validator("duration")
    @classmethod
    def _check_duration(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
            raise ValueError(
                f"duration must be a finite positive number, got {value!r}."
            )
        return float(value)

    @model_validator(mode="after")
    def _check_subscriptions(self) -> StreamCommandInput:
        self.subscription_map()
        return self

    def subscription_map(self) -> dict[str, tuple[MetricType, ...]]:
        return _build_subscription_map(
            vwd_ids=self.vwd_ids,
            metrics=self.metrics,
            subscriptions=self.subscriptions,
        )


@dataclass(frozen=True)
class QuotecastCommandSpec:
    name: str
    command_id: str
    summary: str
    model_cls: type[BaseModel]
    return_type: Any
    executor: Callable[[Any, QuotecastContext], Any]
    handles_output: bool = False
