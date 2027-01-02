# Trading Examples

These scripts show how to use the `TradingClient` public API.

**Scope**

- **Covers:** logging in, managing sessions, and calling every Trading service.
- **Does not cover:**
  - Charts and live quotes (see the [Quotecast examples](../quotecast/README.md)).
  - Method signatures (see the [Trading reference](../../src/degiro_connector/trading/README.md)).

## Table of Contents

- [1. Environment Variables](#1-environment-variables)
- [2. Example Index](#2-example-index)
  - [2.1. Getting Started & Auth (`auth/`)](#21-getting-started--auth-auth)
  - [2.2. Services (`services/`)](#22-services-services)

## 1. Environment Variables

The scripts read your credentials from environment variables, not from config files.

Copy `.env.example` to `.env` at the repository root and load it before running any script:

```bash
cp .env.example .env
set -a && source .env && set +a
python examples/trading/quickstart.py

# Or with uv (no need to export manually):
uv run --env-file .env python examples/trading/quickstart.py
```

Or export variables directly:

```bash
export DEGIRO_USERNAME="<your-username>"
export DEGIRO_PASSWORD="<your-password>"
export DEGIRO_TOTP_SECRET="<your-base32-totp-secret>"   # optional for password/in-app flows

# Only needed for auth/resume_session.py:
export DEGIRO_SESSION_ID="<your-session-id>"
export DEGIRO_INT_ACCOUNT="<your-int-account>"
```

## 2. Example Index

This index lists the scripts by topic, with what each one demonstrates.

### 2.1. Getting Started & Auth (`auth/`)

These scripts cover the ways to log in, reuse a session, and restrict a client (start with `quickstart.py`):

| Script | Demonstrates |
|:-|:-|
| [quickstart.py](quickstart.py) | `TradingClient.from_credentials`, product search,<br>`AccountSnapshot`, `DeGiroError` handling |
| [auth/2fa_and_in_app.py](auth/2fa_and_in_app.py) | `build_http_session`, `authenticate`, `logout`,<br>`TwoFactorRequiredError`, `InAppApprovalRequiredError` |
| [auth/remember_device.py](auth/remember_device.py) | `remember_device(http_session)` right after login<br>+ reusing `RememberedDevice` |
| [auth/resume_session.py](auth/resume_session.py) | Resuming a cached `TradingSession`<br>with a caller-managed `http_session` |
| [auth/managed_client.py](auth/managed_client.py) | `ManagedTradingClient.from_credentials`<br>for headless TOTP bots |
| [auth/read_only_guard.py](auth/read_only_guard.py) | `allowed_operations=READ_ONLY`, composing presets,<br>catching `OperationNotAllowedError` |

### 2.2. Services (`services/`)

These scripts show each `TradingClient` service, with one script per service:

| Script | Demonstrates |
|:-|:-|
| [services/account.py](services/account.py) | Config, details, info, overview,<br>CSV reports, upcoming payments, incremental `get_update` |
| [services/company.py](services/company.py) | Company profile, ratios,<br>financial statements, estimates summaries |
| [services/company_logo.py](services/company_logo.py) | Standalone unauthenticated<br>`get_company_logo_url` and `get_company_logo` |
| [services/favorites.py](services/favorites.py) | `favorites.get` (read-only by default)<br>commented CRUD with `WORKSPACE_WRITE_OPERATIONS` |
| [services/news.py](services/news.py) | Agenda, latest news,<br>news by company, top news preview |
| [services/notes.py](services/notes.py) | `notes.get` (read-only by default)<br>commented CRUD with `WORKSPACE_WRITE_OPERATIONS` |
| [services/orders.py](services/orders.py) | `LimitOrder`, `MarketOrder`, `StopLimitOrder`, `StopLossOrder`,<br>`check`, `confirm`, `update`, `delete`, `get_history` |
| [services/portfolio.py](services/portfolio.py) | Portfolio value, portfolio return,<br>transactions history |
| [services/products.py](services/products.py) | All product search variants (`Lookup`, `Stocks`, `ETFs`, `Funds`,<br>`Bonds`, `Leverageds`, `Warrants`, `Options`, `Futures`),<br>option/future underlyings, info, config |
| [services/securities_lending.py](services/securities_lending.py) | Securities lending status,<br>report date, and report snapshot |
