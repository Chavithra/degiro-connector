"""Pure immutable QuoteSnapshot accumulator (zero DataFrame dependencies)."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from typing import Any
from zoneinfo import ZoneInfo

from degiro_connector.quotecast.models.metric import (
    Metric,
    MetricKey,
    MetricType,
    NumericMetric,
    TextMetric,
    load_timezone,
    validate_response_timing,
    validate_vwd_id,
)
from degiro_connector.quotecast.models.stream import QuoteBatch

__all__ = ["InstrumentSnapshot", "QuoteSnapshot"]

_LAST_DATE_FIELDS = (MetricType.LastDate, MetricType.LastTime)


def _parse_local_datetime_utc(
    date_str: str,
    time_str: str,
    tz: ZoneInfo,
) -> datetime | None:
    try:
        naive = datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M:%S")
        utc = naive.replace(tzinfo=tz).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None
    if utc.astimezone(tz).replace(tzinfo=None) != naive:
        return None
    return utc


def _metric_text(metrics: Mapping[MetricType, Metric], metric_type: MetricType) -> str:
    metric = metrics.get(metric_type)
    return "" if metric is None else str(metric.value).strip()


def _instrument_last_datetime_utc(
    metrics: Mapping[MetricType, Metric],
    tz: ZoneInfo,
) -> datetime | None:
    date_str = _metric_text(metrics, MetricType.LastDate)
    time_str = _metric_text(metrics, MetricType.LastTime)
    if not date_str or not time_str:
        return None
    return _parse_local_datetime_utc(date_str, time_str, tz)


@dataclass(frozen=True, slots=True)
class InstrumentSnapshot:
    vwd_id: str
    metrics: Mapping[MetricType, Metric]
    response_datetime: datetime
    request_duration: timedelta

    def __post_init__(self) -> None:
        validate_vwd_id(self.vwd_id)
        utc_dt = validate_response_timing(self.response_datetime, self.request_duration)
        copied: dict[MetricType, Metric] = {}
        for metric_type, metric in self.metrics.items():
            if not isinstance(metric_type, MetricType):
                raise TypeError(
                    f"metrics key must be MetricType, "
                    f"got {type(metric_type).__name__}."
                )
            if not isinstance(metric, (NumericMetric, TextMetric)):
                raise TypeError(
                    "metrics values must be NumericMetric or TextMetric, "
                    f"got {type(metric).__name__}."
                )
            if metric.vwd_id != self.vwd_id or metric.metric_type is not metric_type:
                raise ValueError(
                    f"Metric {metric!r} does not match ({self.vwd_id!r}, "
                    f"{metric_type!r})."
                )
            copied[metric_type] = metric
        object.__setattr__(self, "response_datetime", utc_dt)
        object.__setattr__(self, "metrics", MappingProxyType(copied))

    def last_datetime_utc(
        self,
        *,
        source_tz: str = "Europe/Paris",
    ) -> datetime | None:
        """Combine ``LastDate`` and ``LastTime`` into a UTC-aware ``datetime``.

        Returns ``None`` unless both are known and form a valid local time.
        """
        return _instrument_last_datetime_utc(
            self.metrics, load_timezone(source_tz, "source_tz")
        )


def _evict_keys(
    instruments: dict[str, InstrumentSnapshot],
    keys: Iterable[MetricKey],
) -> None:
    for key in keys:
        current = instruments.get(key.vwd_id)
        if current is None or key.metric_type not in current.metrics:
            continue
        remaining = {
            mt: m for mt, m in current.metrics.items() if mt is not key.metric_type
        }
        if remaining:
            instruments[key.vwd_id] = InstrumentSnapshot(
                vwd_id=key.vwd_id,
                metrics=remaining,
                response_datetime=current.response_datetime,
                request_duration=current.request_duration,
            )
        else:
            del instruments[key.vwd_id]


def _merge_batch_metrics(
    instruments: dict[str, InstrumentSnapshot],
    batch: QuoteBatch,
) -> None:
    grouped: dict[str, dict[MetricType, Metric]] = {}
    for metric in batch.metrics:
        grouped.setdefault(metric.vwd_id, {})[metric.metric_type] = metric
    for vwd_id, updates in grouped.items():
        existing = instruments.get(vwd_id)
        merged = dict(existing.metrics) if existing is not None else {}
        merged.update(updates)
        instruments[vwd_id] = InstrumentSnapshot(
            vwd_id=vwd_id,
            metrics=merged,
            response_datetime=batch.response_datetime,
            request_duration=batch.request_duration,
        )


def snapshot_columns(
    metrics_by_instrument: Iterable[Collection[MetricType]],
) -> tuple[list[MetricType], bool]:
    """Return the metric columns and whether to add ``LastDatetimeUTC``.

    ``LastDatetimeUTC`` is added once any instrument has a ``LastDate``. It replaces
    ``LastDate`` and ``LastTime`` unless an instrument has only one of them, whose
    value would otherwise be lost.
    """
    groups = list(metrics_by_instrument)
    ordered = list(dict.fromkeys(mt for metrics in groups for mt in metrics))
    has_last_date = MetricType.LastDate in ordered
    if has_last_date and all(
        (MetricType.LastDate in metrics) == (MetricType.LastTime in metrics)
        for metrics in groups
    ):
        ordered = [mt for mt in ordered if mt not in _LAST_DATE_FIELDS]
    return ordered, has_last_date


def _build_row(
    inst: InstrumentSnapshot,
    columns: list[MetricType],
    tz: ZoneInfo | None,
) -> dict[str, Any]:
    row: dict[str, Any] = {"vwd_id": inst.vwd_id}
    for metric_type in columns:
        metric = inst.metrics.get(metric_type)
        row[metric_type.value] = None if metric is None else metric.value
    if tz is not None:
        row["LastDatetimeUTC"] = _instrument_last_datetime_utc(inst.metrics, tz)
    row["request_duration_s"] = inst.request_duration.total_seconds()
    row["response_datetime_utc"] = inst.response_datetime
    return row


class QuoteSnapshot:
    """Immutable snapshot of latest subscribed metrics keyed by ``vwd_id``."""

    __slots__ = ("_instruments",)

    def __init__(
        self,
        _instruments: Mapping[str, InstrumentSnapshot] | None = None,
    ) -> None:
        self._instruments: Mapping[str, InstrumentSnapshot] = MappingProxyType(
            dict(_instruments or {})
        )

    def apply(
        self,
        batch: QuoteBatch,
        *,
        evict_on_unsubscribe: bool = True,
    ) -> QuoteSnapshot:
        """Return a new ``QuoteSnapshot`` with *batch* applied."""
        if not batch.metrics and not batch.unregistered:
            return self
        next_instruments = dict(self._instruments)
        _merge_batch_metrics(next_instruments, batch)
        if evict_on_unsubscribe:
            _evict_keys(next_instruments, batch.unregistered)
        return QuoteSnapshot(_instruments=next_instruments)

    def to_rows(
        self,
        *,
        source_tz: str = "Europe/Paris",
    ) -> list[dict[str, Any]]:
        """Return flat, DataFrame-ready row dicts with UTC-aware datetimes."""
        tz = load_timezone(source_tz, "source_tz")
        if not self._instruments:
            return []
        columns, has_last_date = snapshot_columns(
            inst.metrics for inst in self._instruments.values()
        )
        row_tz = tz if has_last_date else None
        return [
            _build_row(inst, columns, row_tz) for inst in self._instruments.values()
        ]

    def get(self, vwd_id: str, metric_type: MetricType) -> Metric | None:
        inst = self._instruments.get(vwd_id)
        return None if inst is None else inst.metrics.get(metric_type)

    def instrument(self, vwd_id: str) -> InstrumentSnapshot | None:
        return self._instruments.get(vwd_id)

    @property
    def vwd_ids(self) -> tuple[str, ...]:
        return tuple(self._instruments.keys())

    @property
    def instruments(self) -> Mapping[str, InstrumentSnapshot]:
        return self._instruments

    @property
    def is_empty(self) -> bool:
        return not self._instruments

    def __len__(self) -> int:
        return len(self._instruments)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, QuoteSnapshot):
            return NotImplemented
        return self._instruments == other._instruments

    def __repr__(self) -> str:
        return f"QuoteSnapshot({dict(self._instruments)!r})"
