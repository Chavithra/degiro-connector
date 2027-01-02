# Quotecast Examples

These scripts show how to use the `QuotecastClient` public API, with no DataFrame dependency.

**Scope**

- **Covers:** fetching historical charts, and streaming live quotes.
- **Does not cover:**
  - Accounts and orders (see the [Trading examples](../trading/README.md)).
  - Method signatures (see the [Quotecast reference](../../src/degiro_connector/quotecast/README.md)).

## Table of Contents

- [1. Environment Variables](#1-environment-variables)
- [2. Example Index](#2-example-index)
  - [2.1. Historical Charts](#21-historical-charts)
  - [2.2. Real-Time Streaming](#22-real-time-streaming)

## 1. Environment Variables

The scripts read your `DEGIRO_USER_TOKEN` from the environment, not from config files.

Copy `.env.example` to `.env` at the repository root and load it before running any script:

```bash
cp .env.example .env
set -a && source .env && set +a
python examples/quotecast/chart.py

# Or with uv (no need to export manually):
uv run --env-file .env python examples/quotecast/chart.py
```

Or export `DEGIRO_USER_TOKEN` directly:

```bash
export DEGIRO_USER_TOKEN="<your-user-token>"
```

To retrieve your token, call `client.account.get_client_details()` in Python, or use the CLI:

```bash
degiro-connector trading account get-client-details --output json --query "data.id"
```

## 2. Example Index

This index lists the scripts by topic, with what each one demonstrates.

### 2.1. Historical Charts

These scripts fetch a chart with `client.charts.get(request)`:

| Script | Demonstrates |
|:-|:-|
| [chart.py](chart.py) | `QuotecastClient`, `ChartRequest`, `SeriesSpec`<br>(`info`, `price`, `ohlc`, `volume`), raw `ChartSeries` output |
| [chart_format.py](chart_format.py) | Discriminated `PriceSeries`, `VolumeSeries`, `OhlcSeries`,<br>and `ObjectSeries` displayed as DataFrame-style tables (stdlib only) |

### 2.2. Real-Time Streaming

These scripts open a `QuoteStream` with `client.open_stream()`:

| Script | Demonstrates |
|:-|:-|
| [connection.py](connection.py) | Opening a `QuoteStream` context manager<br>and calling `stream.connect()` |
| [realtime_one_shot.py](realtime_one_shot.py) | Subscribing to `MetricType` fields, single `stream.poll()`,<br>`QuoteSnapshot.apply`, and `snapshot.to_rows()` |
| [realtime_poller.py](realtime_poller.py) | Continuous `stream.iter_batches(auto_reconnect=True)` loop<br>with live `QuoteSnapshot.to_rows()` output and clean `Ctrl+C` exit |
