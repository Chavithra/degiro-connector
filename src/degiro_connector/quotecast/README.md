# Quotecast API Reference (`degiro_connector.quotecast`)

This is the reference for the `degiro_connector.quotecast` package, a typed client for DEGIRO's market data.

**Scope**

- **Covers:** historical charts, and real-time VWD Quotecast streaming.
- **Does not cover:**
  - Accounts and orders (see [Trading](../trading/README.md)).
  - How to get your `user_token` (see the [README](../../../README.md#4-trading-python-api)).

## Table of Contents

- [1. Architecture & Domain Glossary](#1-architecture--domain-glossary)
- [2. Quick Entrypoints](#2-quick-entrypoints)
  - [2.1. `QuotecastClient`](#21-quotecastclient)
  - [2.2. Raw HTTP Escape Hatch](#22-raw-http-escape-hatch)
- [3. Historical Charts (`client.charts`)](#3-historical-charts-clientcharts)
- [4. Real-Time Streaming (`QuoteStream` & `QuoteSnapshot`)](#4-real-time-streaming-quotestream--quotesnapshot)
- [5. DataFrame Interop](#5-dataframe-interop)
- [6. Models & Exceptions](#6-models--exceptions)

## 1. Architecture & Domain Glossary

This section describes how the package is built, and defines the terms used below:

- **Design:** it mirrors the architecture and error model of `TradingClient`.
- **Dependencies:** it needs no optional extra (`requests` + `isodate` only; zero `polars` or `pandas` dependency).

```text
core  <--  quotecast (pure Python + requests + isodate; zero DataFrame dependency)
```

These terms are used throughout this document:

| Term | Meaning |
|:--|:--|
| **`user_token`** | Strict positive integer DEGIRO account token authenticating chart and Quotecast session requests. |
| **`vwd_id`** | VWD instrument identifier string (e.g. `"360017018"` or `"AAPL.BATS,E"`).<br>May contain `.` and `,`, never whitespace or `;()`. |
| **`session_id`** | Ephemeral Quotecast feed session token bound to one sticky `requests.Session`.<br>Invalidated on `{"m": "sr"}` or HTTP `401`. |
| **`reference`** | Session-scoped integer handle mapped to `MetricKey(vwd_id, metric_type)`.<br>Mapped by `a_req` and released by `a_rel`.<br>Owned internally by `QuoteStream`. |
| **`QuoteBatch`** | One decoded long-poll response containing typed `metrics`, `unregistered` keys,<br>UTC-aware `response_datetime`, and non-negative `request_duration`. |
| **`QuoteSnapshot`** | Immutable pure-Python accumulator mapping each `vwd_id` to its latest `InstrumentSnapshot`. |
| **`SeriesSpec` / `RawSeriesSpec`** | Typed chart series selectors (`SeriesSpec.info/price/volume/ohlc(...)`)<br>plus raw escape hatch (`RawSeriesSpec("...")`). |
| **`ChartSeries`** | Discriminated union returned inside `Chart.series`:<br>`PriceSeries \| VolumeSeries \| OhlcSeries \| RawTimeSeries \| ObjectSeries`.<br>Timestamps are resolved to `datetime`. |

## 2. Quick Entrypoints

This section presents the main classes, which are all exported from the package root:

```python
from degiro_connector.quotecast import (
    ChartRequest,
    Interval,
    MetricType,
    QuoteSnapshot,
    QuotecastClient,
    SeriesSpec,
)
```

### 2.1. `QuotecastClient`

`QuotecastClient` is the single entry point for both charts and streams:

```python
QuotecastClient(
    user_token: int,
    *,
    http_session: requests.Session | None = None,
    request_timeout: float = 30.0,
)
```

It provides these members:

- `client.user_token`: validated integer DEGIRO user token (read-only).
- `client.transport`: `QuotecastTransport` (raw HTTP escape hatch; defaults to `HttpQuotecastTransport`).
- `client.charts`: `ChartService`.
- `client.open_stream(*, http_session=None, request_timeout=None) -> QuoteStream`: opens an independent `QuoteStream`.

  It has its own sticky HTTP session so long-polling never blocks `client.charts`.

  Callers own closing each returned `QuoteStream` (`with client.open_stream() as stream:`).
- Context manager (`__enter__` / `__exit__` / `close()`): closes only the owned HTTP session.
- Not thread-safe: use one client, and one stream, per thread.

### 2.2. Raw HTTP Escape Hatch

`client.transport.request` calls an endpoint that the client does not cover:

```python
response = client.transport.request(
    "GET",
    "https://charting.vwdservices.com/hchart/v1/deGiro/data.js",
    params={...},
    secret=str(user_token),
)
print(response.status_code, response.text)
```

`HttpQuotecastTransport` handles headers, secrets, and errors:

- Completes missing default DEGIRO headers on borrowed sessions (without mutating them).
- Redacts `secret` from transport errors and HTTP `401`/non-2xx `response_text`.
- Maps failures to `DeGiroTransportError`, `SessionExpiredError`, and `DeGiroHTTPError`.

## 3. Historical Charts (`client.charts`)

This section shows how to request historical charts, and what the response contains:

```python
req = ChartRequest(
    series=[
        SeriesSpec.info("360148977"),
        SeriesSpec.price("360148977"),
        SeriesSpec.volume("360148977"),
        SeriesSpec.ohlc("360148977"),
        # RawSeriesSpec("price:vwdkey:AAPL.BATS,E"),
    ],
    period=Interval.P1D,
    resolution=Interval.PT60M,
    culture="fr-FR",
    tz="Europe/Paris",
    extra_params=None,
)
chart = client.charts.get(req)
```

`Chart` contains `(start: str, end: str, resolution: str, series: tuple[ChartSeries, ...])`:

| Variant | Fields |
|:--|:--|
| `PriceSeries` | `id`, `expires`, `start`, `resolution`, `points: tuple[PricePoint(timestamp, price), ...]` |
| `VolumeSeries` | `id`, `expires`, `start`, `resolution`, `points: tuple[VolumePoint(timestamp, volume), ...]` |
| `OhlcSeries` | `id`, `expires`, `start`, `resolution`, `bars: tuple[OhlcBar(timestamp, open, high, low, close), ...]` |
| `RawTimeSeries` | `id`, `expires`, `start`, `resolution`, `rows: tuple[tuple[Any, ...], ...]` (first cell `datetime \| None`) |
| `ObjectSeries` | `id`, `expires`, `data: MappingProxyType[str, Any]`<br>(deeply frozen: nested dicts/lists become `MappingProxyType`/`tuple`;<br>non-finite floats rejected) |

All chart timestamps are resolved in pure Python.

DEGIRO sends them without an offset, so they are naive `datetime` values in the requested `tz` (`expires` is timezone-aware).

## 4. Real-Time Streaming (`QuoteStream` & `QuoteSnapshot`)

This section explains how to receive live quotes with `QuoteStream`, and accumulate them with `QuoteSnapshot`.

`QuoteStream` owns `session_id`, `subscriptions`, and the VWD `reference_map` together as a single state machine:

- `connect() -> str`: acquires a fresh `session_id` and resets `reference_map`.
- `subscribe(request_map: Mapping[str, Sequence[MetricType]]) -> None`: lazily connects and sends `a_req(...)`.

  Merges deduplicated subscriptions on success.
- `unsubscribe(request_map: Mapping[str, Sequence[MetricType]]) -> None`: validates input.

  Sends `a_rel(...)` if connected; idempotent before `connect()`.
- `poll() -> QuoteBatch`: long-polls the stream, decodes JSON **once**, and updates `reference_map` atomically.

  Returns `QuoteBatch(metrics, unregistered, response_datetime, request_duration, rejected)`.

  - **Rejections:** rejected symbols are dropped from `subscriptions` and listed in `rejected`.

    Raises `DeGiroValidationError` if a rejection cannot be matched to a symbol or no subscription remains.

    `RejectionFrame` is exported from `degiro_connector.quotecast` and `degiro_connector.quotecast.models`.
  - **Session reset:** clears `session_id` and `reference_map` on `SessionExpiredError` or a batch it cannot read.

    The next `poll()` or `subscribe()` opens a new session and replays active subscriptions.
- `reconnect() -> str`: calls `connect()` (automatically clearing stale references) and replays active subscriptions.
- `iter_batches(*, auto_reconnect: bool = False, max_reconnects: int | None = None) -> Iterator[QuoteBatch]`: yields batches continuously.

  - **Reconnects:** optional, after a session reset, a network error, HTTP 5xx or an unreadable batch.

    The first reconnect is immediate; consecutive ones wait 1, 2, 4… up to 30 seconds.
  - **Never retried:** a refused `user_token`, other HTTP errors and rejected subscriptions are raised.
- Properties: `session_id`, `subscriptions` (defensive copy), `reference_map` (defensive copy).
- `close()`: closes the owned HTTP session and forgets `session_id` and `reference_map`. A closed stream raises `RuntimeError` if used again.

`QuoteSnapshot` accumulates live quote state immutably:

```python
snapshot = QuoteSnapshot()
with QuotecastClient(user_token=user_token) as client:
    with client.open_stream() as stream:
        stream.subscribe({"AAPL.BATS,E": [MetricType.LastPrice, MetricType.LastVolume]})
        for batch in stream.iter_batches(auto_reconnect=True):
            if batch.metrics or batch.unregistered:
                snapshot = snapshot.apply(batch, evict_on_unsubscribe=True)
                print(snapshot.get("AAPL.BATS,E", MetricType.LastPrice))
```

Its methods handle timestamps and removed metrics as follows:

- `to_rows()` adds `LastDatetimeUTC` once any instrument has a `LastDate`.

  It replaces the `LastDate` and `LastTime` columns.

  If an instrument has only one of the two, both columns are kept.
- `LastDatetimeUTC` and `response_datetime_utc` are UTC-aware `datetime` values.
- `apply(batch)` evicts unregistered `(vwd_id, metric_type)` entries, unless you pass `evict_on_unsubscribe=False`.

Query helpers:

- Lookups: `get(vwd_id, metric_type)`, `instrument(vwd_id)`, `vwd_ids`, `instruments`.
- State: `is_empty`, `len(snapshot)`, value equality (`==`).
- Conversion: `to_rows(source_tz="Europe/Paris")`, `InstrumentSnapshot.last_datetime_utc(source_tz="Europe/Paris")`.

## 5. DataFrame Interop

Charts and snapshots load directly into any DataFrame library, as all models are plain Python dataclasses or row dicts:

```python
import polars as pl  # or pandas as pd

pl.DataFrame(price_series.points)
pl.DataFrame(snapshot.to_rows(source_tz="Europe/Paris"))
```

## 6. Models & Exceptions

This section lists the models, constants, and exceptions of the package:

- [Chart models](models/chart.py):
  - Chart & request: `Chart`, `ChartRequest`, `Interval`, `SeriesKind`, `SeriesSpec`, `RawSeriesSpec`.
  - Series: `PriceSeries`, `VolumeSeries`, `OhlcSeries`, `RawTimeSeries`, `ObjectSeries`.
- [Metric models](models/metric.py): `MetricType`, `MetricKey`, `NumericMetric`, `TextMetric`, `Metric = NumericMetric | TextMetric`.
- [Stream models](models/stream.py): `QuoteBatch`, `RejectionFrame`, `InstrumentSnapshot`, `QuoteSnapshot`.
- Note for minimal Linux containers: install `tzdata` if the base image lacks system zoneinfo data.

  It is required for IANA timezones such as `Europe/Paris`.
- URL constants: `degiro_connector.quotecast.urls` (`CHART`, `QUOTECAST`, `QUOTECAST_VERSION`).
- Exceptions: raises `DeGiroError` subclasses (`SessionExpiredError`, `DeGiroHTTPError`, `DeGiroTransportError`, `DeGiroValidationError`).
