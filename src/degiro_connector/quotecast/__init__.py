"""Polars-free public API for ``degiro_connector.quotecast``."""

from degiro_connector.quotecast import urls
from degiro_connector.quotecast.charts import ChartService
from degiro_connector.quotecast.client import QuotecastClient
from degiro_connector.quotecast.models.chart import (
    Chart,
    ChartRequest,
    ChartSeries,
    Interval,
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
from degiro_connector.quotecast.models.metric import (
    Metric,
    MetricKey,
    MetricType,
    NumericMetric,
    TextMetric,
)
from degiro_connector.quotecast.models.stream import QuoteBatch, RejectionFrame
from degiro_connector.quotecast.snapshot import InstrumentSnapshot, QuoteSnapshot
from degiro_connector.quotecast.stream import QuoteStream
from degiro_connector.quotecast.transport import (
    HttpQuotecastTransport,
    QuotecastResponse,
    QuotecastTransport,
)

__all__ = [
    "Chart",
    "ChartRequest",
    "ChartSeries",
    "ChartService",
    "HttpQuotecastTransport",
    "InstrumentSnapshot",
    "Interval",
    "Metric",
    "MetricKey",
    "MetricType",
    "NumericMetric",
    "ObjectSeries",
    "OhlcBar",
    "OhlcSeries",
    "PricePoint",
    "PriceSeries",
    "QuoteBatch",
    "QuoteSnapshot",
    "QuoteStream",
    "QuotecastClient",
    "QuotecastResponse",
    "QuotecastTransport",
    "RawSeriesSpec",
    "RawTimeSeries",
    "RejectionFrame",
    "SeriesKind",
    "SeriesSpec",
    "SeriesSpecItem",
    "TextMetric",
    "VolumePoint",
    "VolumeSeries",
    "urls",
]
