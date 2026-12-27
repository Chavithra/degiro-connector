# CLI Reference

Complete reference for the `degiro-connector` CLI. For installation, quickstart, and workflow examples, see [README.md](../../../README.md#cli).

## Table of Contents

- [Configuration Files](#configuration-files)
- [Environment Variables](#environment-variables)
- [Global Parameters](#global-parameters)
- [Full Command Reference](#full-command-reference)
  - [Setup, Config, Auth & Schema](#setup-config-auth--schema)
  - [`account`](#account)
  - [`portfolio`](#portfolio)
  - [`orders`](#orders)
  - [`products`](#products)
  - [`company`](#company)
  - [`news`](#news)
  - [`favorites`](#favorites)
  - [`notes`](#notes)
  - [`securities-lending`](#securities-lending)

## Configuration Files

Default directory: `$XDG_CONFIG_HOME/degiro-connector/` (defaults to `~/.config/degiro-connector/`, mode `0700`):

| File | Mode | Secret? | Purpose |
|:-|:-|:-|:-|
| `config.json` | `0644` | No | Non-secret CLI defaults (`timeout`, `pretty_json`, `rich_help`, `allowlist`, `output`, `csv_delimiter`, `auto_login`) |
| `query_presets.json` | `0644` | No | Optional user-defined per-command JMESPath query presets |
| `credentials.json` | `0600` | Yes | Optional saved `Credentials` JSON (unknown keys ignored on import) |
| `device.json` | `0600` | Yes | `RememberedDevice` trust tokens (~30-day TTL) to skip in-app approval |
| `session.json` | `0600` | Yes | Active `TradingSession` saved by `setup`/`auth login`; deleted by `auth logout` |

## Environment Variables

| Environment Variable | Overrides / Purpose |
|:-|:-|
| `DEGIRO_CONFIG_DIR` | Base config directory (`--config-dir`) |
| `DEGIRO_CONFIG_FILE` | Path to `config.json` (`--config`) |
| `DEGIRO_CREDENTIALS_FILE` | Path to `credentials.json` (`--credentials-file`) |
| `DEGIRO_DEVICE_FILE` | Path to `device.json` (`--device-file`) |
| `DEGIRO_SESSION_FILE` | Path to `session.json` (`--session-file`) |
| `DEGIRO_QUERY_PRESETS_FILE` | Path to `query_presets.json` (`--query-presets-file`) |
| `DEGIRO_ALLOWLIST` | Default `--allowlist` preset(s) |
| `DEGIRO_OUTPUT` | Default `--output` format (`table`, `json`, `csv`) |
| `DEGIRO_CSV_DELIMITER` | Default `--csv-delimiter` (single char or `tab`) |
| `DEGIRO_PRETTY_JSON` | Default `--pretty-json` (`true`/`false`) |
| `DEGIRO_RICH_HELP` | Default `--rich-help` (`true`/`false`) |
| `DEGIRO_AUTO_LOGIN` | Default `--auto-login` (`true`/`false`) |
| `DEGIRO_TIMEOUT` | Default HTTP `--timeout` in seconds |
| `DEGIRO_SESSION_ID` | Active session ID (`--session-id`) |
| `DEGIRO_INT_ACCOUNT` | Account ID (`--int-account`) |
| `DEGIRO_USERNAME` | Login username for `setup`, `auth login`, or live fallback login |
| `DEGIRO_PASSWORD` | Login password for `setup`, `auth login`, or live fallback login |
| `DEGIRO_TOTP_SECRET` | Base32 TOTP secret for unattended 2FA login |
| `DEGIRO_ONE_TIME_PASSWORD` | Single-use 6-digit OTP code (takes precedence over `DEGIRO_TOTP_SECRET`) |

## Global Parameters

Global parameters work across all commands:

| Parameter | Default | Description |
|:-|:-|:-|
| `--output` | `table` | Output format: `table`, `json`, or `csv` |
| `--query` | — | Custom JMESPath expression applied to JSON output (mutually exclusive with `--query-preset`) |
| `--query-preset` | — | Named JMESPath query preset for the command (e.g. `portfolio`, `summary`, `full`) |
| `--query-presets-file` | `<config_dir>/query_presets.json` | Optional user JMESPath presets JSON file |
| `--columns` | — | Comma-separated column names to select/reorder in tabular output |
| `--csv-delimiter` | `,` | Single-character CSV delimiter (supports `;`, `tab`, `\t`) |
| `--no-header` | `False` | Omit header row in CSV and table output |
| `--pretty-json` / `--no-pretty-json` | `True` | Pretty-print or compact JSON output |
| `--rich-help` / `--no-rich-help` | `True` | Rich styling for `--help` and terminal tables (auto-disabled when piped) |
| `--auto-login` / `--no-auto-login` | `True` | Automatically log in and save `session.json` when no active session exists |
| `--out` | `stdout` | Write output to a file path instead of `stdout` |
| `--json` | — | Pass command arguments as JSON (inline string, `@file.json`, or `-` for `stdin`) |
| `--allowlist` | `all` | Comma-separated client-side operation allowlist preset(s) |
| `--config-dir` | `~/.config/degiro-connector` | Override base config directory |
| `--config` | `<config_dir>/config.json` | Override non-secret CLI defaults file |
| `--credentials-file` | `<config_dir>/credentials.json` | Override saved credentials file |
| `--device-file` | `<config_dir>/device.json` | Override remembered device file |
| `--session-file` | `<config_dir>/session.json` | Override active session file |
| `--session-id` | — | Explicit `TradingSession.session_id` |
| `--int-account` | — | Explicit DEGIRO `int_account` |
| `--timeout` | `30.0` | HTTP request timeout in seconds |

## Full Command Reference

Prefix every command below with `degiro-connector`. Optional parameters are suffixed with `?`. Run `degiro-connector <command> --help` for full option types, enum values, and defaults.

### Setup, Config, Auth & Schema

| Command | Parameters |
|:-|:-|
| `setup` | `--timeout?`, `--pretty-json?`, `--rich-help?`, `--allowlist?`, `--output?`, `--csv-delimiter?`, `--auto-login?`, `--username?`, `--import-credentials?`, `--clear-credentials?`, `--remember-device?`, `--forget-device?`, `--login?`, `--session-id?`, `--int-account?`, `--wait-in-app?` |
| `config show` | — |
| `auth login` | `--username?`, `--otp?`, `--wait-in-app?`, `--no-save?`, `--print-env?` |
| `auth status` | `--verify?` |
| `auth logout` | — |
| `schema` | `[target]` *(optional command path, e.g. `account.get-update` or `orders.check.limit`)* |

### `account`

| Command | Parameters |
|:-|:-|
| `account get-config` | — |
| `account get-client-details` | — |
| `account get-info` | — |
| `account get-overview` | `--from-date`, `--to-date` |
| `account get-account-report` | `--country`, `--lang`, `--format?`, `--from-date`, `--to-date` |
| `account get-position-report` | `--country`, `--lang`, `--format?`, `--from-date`, `--to-date` |
| `account get-upcoming-payments` | — |
| `account get-update` | `--request-list` *(JSON array, `@file.json`, or `-`)* |

### `portfolio`

| Command | Parameters |
|:-|:-|
| `portfolio get-value` | `--period` |
| `portfolio get-return` | `--period` |
| `portfolio get-transactions-history` | `--from-date`, `--to-date`, `--group-transactions-by-order?` |

### `orders`

All `check`, `confirm`, and `update` subcommands share the base order flags `--buy-sell`, `--product-id`, `--size`, and `--time-type`:

| Command | Additional Parameters |
|:-|:-|
| `orders check limit` | `--price` |
| `orders check market` | *(base flags only)* |
| `orders check stop-limit` | `--price`, `--stop-price` |
| `orders check stop-loss` | `--stop-price` |
| `orders confirm limit` | `--confirmation-id`, `--price` |
| `orders confirm market` | `--confirmation-id` |
| `orders confirm stop-limit` | `--confirmation-id`, `--price`, `--stop-price` |
| `orders confirm stop-loss` | `--confirmation-id`, `--stop-price` |
| `orders update limit` | `--order-id`, `--price` |
| `orders update market` | `--order-id` |
| `orders update stop-limit` | `--order-id`, `--price`, `--stop-price` |
| `orders update stop-loss` | `--order-id`, `--stop-price` |
| `orders delete` | `--order-id` *(no base flags)* |
| `orders get-history` | `--from-date`, `--to-date` *(no base flags)* |

### `products`

| Command | Parameters |
|:-|:-|
| `products search bonds` | `--bond-issuer-type-id`, `--bond-exchange-id`, `--search-text`, `--offset`, `--limit`, `--require-total`, `--sort-columns`, `--sort-types` |
| `products search etfs` | `--popular-only`, `--input-aggregate-types`, `--input-aggregate-values`, `--search-text`, `--offset`, `--limit`, `--require-total`, `--sort-columns`, `--sort-types` |
| `products search funds` | `--search-text`, `--offset`, `--limit`, `--require-total`, `--sort-columns`, `--sort-types` |
| `products search futures` | `--future-exchange-id`, `--underlying-isin`, `--search-text`, `--offset`, `--limit`, `--require-total`, `--sort-columns`, `--sort-types` |
| `products search leverageds` | `--popular-only`, `--input-aggregate-types`, `--input-aggregate-values`, `--search-text`, `--offset`, `--limit`, `--require-total`, `--sort-columns`, `--sort-types`, `--underlying-product-id?`, `--shortlong?` |
| `products search lookup` | `--search-text`, `--limit?`, `--offset?`, `--product-type-id?` |
| `products search options` | `--input-aggregate-types`, `--input-aggregate-values`, `--option-exchange-id`, `--underlying-isin`, `--search-text`, `--offset`, `--limit`, `--require-total`, `--sort-columns`, `--sort-types` |
| `products search stocks` | `--exchange-id?`, `--is-in-us-green-list?`, `--index-id?`, `--offset?`, `--limit?`, `--require-total?`, `--search-text?`, `--sort-columns?`, `--sort-types?`, `--stock-country-id?` |
| `products search warrants` | `--search-text`, `--offset`, `--limit`, `--require-total`, `--sort-columns`, `--sort-types` |
| `products get-info` | `--product-ids` *(repeatable)* |
| `products get-config` | — |
| `products get-underlyings` | `--future-exchange-id?`, `--option-exchange-id?` |

### `company`

| Command | Parameters | Auth |
|:-|:-|:-|
| `company get-profile` | `--product-isin` | Yes |
| `company get-ratios` | `--product-isin` | Yes |
| `company get-financial-statements` | `--product-isin` | Yes |
| `company get-estimates-summaries` | `--product-isin` | Yes |
| `company get-company-logo` | `--product-isin`, `--request-timeout?` *(requires `--out`)* | No |
| `company get-company-logo-url` | `--product-isin` | No |

### `news`

| Command | Parameters |
|:-|:-|
| `news get-agenda` | `--calendar-type`, `--classifications?`, `--company-name?`, `--countries?`, `--end-date`, `--limit?`, `--offset?`, `--sort-column?`, `--sort-type?`, `--start-date`, `--units?`, `--isin?` |
| `news get-by-company` | `--isin`, `--limit?`, `--offset?`, `--languages` |
| `news get-latest` | `--languages`, `--limit`, `--offset` |
| `news get-top-preview` | `--limit?`, `--category?`, `--product-list?` |

### `favorites`

| Command | Parameters |
|:-|:-|
| `favorites get` | — |
| `favorites create` | `--name` |
| `favorites rename` | `--list-id`, `--name` |
| `favorites move` | `--list-id`, `--position` |
| `favorites delete` | `--list-id` |
| `favorites add-product` | `--list-id`, `--product-id` |
| `favorites remove-product` | `--list-id`, `--product-id` |

### `notes`

| Command | Parameters |
|:-|:-|
| `notes get` | `--product-id` |
| `notes create` | `--product-id`, `--text` |
| `notes edit` | `--note-id`, `--text` |
| `notes delete` | `--note-id` |

### `securities-lending`

| Command | Parameters |
|:-|:-|
| `securities-lending get-status` | — |
| `securities-lending get-report-date` | — |
| `securities-lending get-report-snapshot` | `--date?` |
