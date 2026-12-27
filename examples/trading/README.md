# Trading Examples (`4.0.0`)

All examples use the v4 `TradingClient` public API and read credentials from
environment variables instead of config files.

## Environment Variables

Copy [../../.env.example](../../.env.example) to `.env` at the repository root
and load it before running any script:

```bash
cp .env.example .env
set -a && source .env && set +a
python examples/trading/quickstart.py

# Or with uv (no need to export manually):
uv run --env-file .env python examples/trading/quickstart.py
```

Or export variables directly:

```bash
export DEGIRO_USERNAME="alice"
export DEGIRO_PASSWORD="secret"
export DEGIRO_TOTP_SECRET="JBSWY3DPEHPK3PXP"   # optional for password/in-app flows

# Only needed for resume_session.py:
export DEGIRO_SESSION_ID="cached-session-id"
export DEGIRO_INT_ACCOUNT="123456"
```

## Example Index

| Script | Demonstrates |
|:-|:-|
| [quickstart.py](quickstart.py) | `TradingClient.from_credentials`, product search, `AccountSnapshot`, `DeGiroError` handling |
| [auth_2fa_and_in_app.py](auth_2fa_and_in_app.py) | `build_http_session`, `authenticate`, `TwoFactorRequiredError`, `InAppApprovalRequiredError`, `logout` |
| [remember_device.py](remember_device.py) | `remember_device(http_session)` right after login + reusing `RememberedDevice` |
| [resume_session.py](resume_session.py) | Resuming a cached `TradingSession` with a caller-managed `http_session` |
| [managed_client.py](managed_client.py) | `ManagedTradingClient.from_credentials` for headless TOTP bots |
| [read_only_guard.py](read_only_guard.py) | `allowed_operations=READ_ONLY`, composing presets, catching `OperationNotAllowedError` |
| [orders.py](orders.py) | `LimitOrder`, `MarketOrder`, `StopLimitOrder`, `StopLossOrder`, `check`, `confirm`, `update`, `delete`, `get_history` |
| [account_and_reports.py](account_and_reports.py) | Config, details, info, overview, CSV reports, upcoming payments, incremental `get_update` |
| [portfolio_and_lending.py](portfolio_and_lending.py) | Portfolio value/return, transactions history, securities lending status & snapshots |
| [products_and_company.py](products_and_company.py) | Product search, info, config, underlyings, company profile/ratios/financials/estimates |
| [news_favorites_notes.py](news_favorites_notes.py) | Agenda, news feeds, favorites CRUD, product notes CRUD |
| [company_logo.py](company_logo.py) | Standalone unauthenticated `get_company_logo_url` and `get_company_logo` |
