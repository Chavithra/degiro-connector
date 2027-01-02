# Degiro Connector

An unofficial typed Python client and CLI for DEGIRO's Trading and Quotecast APIs.

> [!NOTE]
> **v4 (`main`)** — For legacy **v3**, see the `3.x` branch.
>
> To upgrade from v3, read [MIGRATION.md](https://github.com/chavithra/degiro-connector/blob/main/MIGRATION.md).

Contributions and questions are welcome!

⭐ Hopefully you have starred the project ⭐

## Table of Contents

- [1. Scope](#1-scope)
- [2. Installation](#2-installation)
- [3. CLI](#3-cli)
- [4. Trading (Python API)](#4-trading-python-api)
- [5. Quotecast (Python API)](#5-quotecast-python-api)
- [6. References](#6-references)
- [7. Contributing](#7-contributing)
- [8. Disclaimer](#8-disclaimer)
- [9. License](#9-license)

## 1. Scope

`degiro-connector` gives access to your DEGIRO account and market data, in three parts:

- **Trading API:** read your account, portfolio, products, and news, and manage your orders.
- **Quotecast API:** fetch historical charts, and stream live quotes.
- **CLI:** use both APIs from the terminal.

This page only covers the first steps; the full documentation is listed in [References](#6-references).

## 2. Installation

The package is available on PyPI, and requires Python **>= 3.10**:

```bash
pip install "degiro-connector[all]"   # Python clients and CLI
pip install degiro-connector          # Python clients only
```

## 3. CLI

The `degiro-connector` command gives access to DEGIRO from your terminal, with one namespace per API: `trading` and `quotecast`.

**Trading** uses your DEGIRO credentials:

```bash
degiro-connector trading config-setup
degiro-connector trading products search stocks --search-text apple
degiro-connector --output json trading account get-info
```

Add `--allowlist read-only` after `trading` to block every write, including orders.

**Quotecast** uses your numeric `user_token`, which the Trading CLI can print:

```bash
degiro-connector trading account get-client-details --output json --query "data.id"
degiro-connector quotecast config-setup   # paste the token at the masked prompt
degiro-connector quotecast chart --issue-id 360148977
degiro-connector quotecast stream --vwd-id AAPL.BATS,E
```

Full reference: [CLI](https://github.com/chavithra/degiro-connector/blob/main/src/degiro_connector/cli/README.md).

## 4. Trading (Python API)

`TradingClient` gives typed access to your account, orders, products, and market news:

```python
import os

from degiro_connector.trading import READ_ONLY, Credentials, TradingClient

credentials = Credentials(
    username=os.environ["DEGIRO_USERNAME"],
    password=os.environ["DEGIRO_PASSWORD"],
    totp_secret_key=os.environ.get("DEGIRO_TOTP_SECRET") or None,
)

with TradingClient.from_credentials(
    credentials, allowed_operations=READ_ONLY
) as client:
    info = client.products.get_info([331868])
    details = client.account.get_client_details()

user_token = int(details["data"]["id"])  # needed by Quotecast, below
```

> [!WARNING]
> Without `READ_ONLY`, `client.orders.confirm`, `update` and `delete` execute **real financial orders**.

Full reference: [Trading API](https://github.com/chavithra/degiro-connector/blob/main/src/degiro_connector/trading/README.md).

## 5. Quotecast (Python API)

`QuotecastClient` fetches historical charts and streams live quotes, using only your `user_token`:

```python
from degiro_connector.quotecast import (
    ChartRequest, Interval, MetricType, QuotecastClient, QuoteSnapshot, SeriesSpec
)

request = ChartRequest(
    series=[SeriesSpec.price("360148977")],
    period=Interval.P1D,
    resolution=Interval.PT60M,
)

with QuotecastClient(user_token=user_token) as client:
    # Historical chart
    chart = client.charts.get(request)
    print(chart.series[0].points)

    # Real-time stream
    snapshot = QuoteSnapshot()
    with client.open_stream() as stream:
        stream.subscribe({"AAPL.BATS,E": [MetricType.LastPrice, MetricType.LastVolume]})
        for batch in stream.iter_batches(auto_reconnect=True):
            snapshot = snapshot.apply(batch)
            print(snapshot.to_rows())
```

Full reference: [Quotecast API](https://github.com/chavithra/degiro-connector/blob/main/src/degiro_connector/quotecast/README.md).

## 6. References

This section groups all the documentation of the project:

| Document | Covers |
|---|---|
| [CLI][cli] | Commands, flags, configuration, output formats, and exit codes. |
| [Trading API][trading] | Logging in, 2FA, errors, allowlists, and every service. |
| [Quotecast API][quotecast] | Charts, streaming, snapshots, and models. |
| [Trading examples][ex-trading] | Logging in, and every service. |
| [Quotecast examples][ex-quotecast] | Historical charts, and live streaming. |
| [Migration Guide][migration] | Upgrading from `v3` or `4.0.0`. |
| [Testing Guide][testing] | Running the tests and static checks. |

[cli]: https://github.com/chavithra/degiro-connector/blob/main/src/degiro_connector/cli/README.md
[trading]: https://github.com/chavithra/degiro-connector/blob/main/src/degiro_connector/trading/README.md
[quotecast]: https://github.com/chavithra/degiro-connector/blob/main/src/degiro_connector/quotecast/README.md
[ex-trading]: https://github.com/chavithra/degiro-connector/blob/main/examples/trading/README.md
[ex-quotecast]: https://github.com/chavithra/degiro-connector/blob/main/examples/quotecast/README.md
[migration]: https://github.com/chavithra/degiro-connector/blob/main/MIGRATION.md
[testing]: https://github.com/chavithra/degiro-connector/blob/main/tests/README.md

## 7. Contributing

For pull request, check these two points:

- **Branch:** target **`main`** for v4, and **`3.x`** for v3.
- **Tests:** run `pytest -m "not network"` first (see the [Testing Guide](https://github.com/chavithra/degiro-connector/blob/main/tests/README.md)).

## 8. Disclaimer

Please read these points before using the project:

- It is independent, and not affiliated with, endorsed by, or supported by DEGIRO or flatexDEGIRO.
- It uses undocumented APIs that may change without notice, and can execute real financial orders.
- Use it at your own risk, and ensure compliance with DEGIRO's Terms of Service.

## 9. License

`degiro-connector` is released under the [BSD-3-Clause License](https://github.com/chavithra/degiro-connector/blob/main/LICENSE).
