# Degiro Connector: Tests

## 1. Requirements

Install the development extras (which include `pytest` and `pytest-mock`):

```bash
pip install -e ".[dev,cli,quotecast]"
```

## 2. Running Tests

```bash
# All offline unit tests (recommended default)
pytest -m "not network"

# Only trading unit tests
pytest -m "trading and not network"

# Only quotecast unit tests
pytest -m "quotecast and not network"

# Only CLI tests
pytest tests/degiro_connector/cli

# Live network tests (requires valid DEGIRO credentials/user_token)
pytest -m network
```

## 3. Coverage

```bash
coverage run --source=degiro_connector -m pytest -m "not network"
coverage report -m
```

## 4. Layout

Tests mirror the package layout under `tests/degiro_connector/`:

- `tests/degiro_connector/trading/` — auth, transport, guardrails, `TradingClient`, `ManagedTradingClient`, and domain services.
- `tests/degiro_connector/cli/` — CLI auth/config, command reflection/discovery, execution, and tabular/CSV rendering.
- `tests/degiro_connector/quotecast/` — `ChartFetcher`, `SeriesFormatter`, `TickerFetcher`, and ticker parsing.
