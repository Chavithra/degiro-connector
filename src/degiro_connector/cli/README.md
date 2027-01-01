# CLI Reference

Complete reference for the `degiro-connector` CLI.

## Table of Contents

- [1. Configuration Files](#1-configuration-files)
- [2. Environment Variables](#2-environment-variables)
- [3. Global Parameters](#3-global-parameters)
- [4. Full Command Reference](#4-full-command-reference)
  - [4.1. Setup, Config, Auth & Schema](#41-setup-config-auth--schema)
  - [4.2. `account`](#42-account)
  - [4.3. `portfolio`](#43-portfolio)
  - [4.4. `orders`](#44-orders)
  - [4.5. `products`](#45-products)
  - [4.6. `company`](#46-company)
  - [4.7. `news`](#47-news)
  - [4.8. `favorites`](#48-favorites)
  - [4.9. `notes`](#49-notes)
  - [4.10. `securities-lending`](#410-securities-lending)

## 1. Configuration Files

The CLI stores its configuration and session state under `$XDG_CONFIG_HOME/degiro-connector/`.

By default this resolves to `~/.config/degiro-connector/` with mode `0700`:

| File | Mode | Secret? | Purpose |
|:-|:-|:-|:-|
| `config.json` | `0644` | No | Non-secret CLI defaults:<br>`timeout`, `pretty_json`, `rich_help`, `allowlist`,<br>`output`, `csv_delimiter`, `auto_login` |
| `query_presets.json` | `0644` | No | Optional user-defined per-command JMESPath query presets |
| `credentials.json` | `0600` | Yes | Optional saved `Credentials` JSON<br>(unknown keys ignored on import) |
| `device.json` | `0600` | Yes | `RememberedDevice` trust tokens (~30-day TTL)<br>to skip in-app approval |
| `session.json` | `0600` | Yes | Active `TradingSession` saved by `setup` / `auth login`<br>Deleted by `auth logout` |

## 2. Environment Variables

All CLI configuration files, output defaults, and authentication parameters can be overridden with `DEGIRO_*` environment variables:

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
| `DEGIRO_ONE_TIME_PASSWORD` | Single-use 6-digit OTP code<br>(takes precedence over `DEGIRO_TOTP_SECRET`) |

## 3. Global Parameters

Global parameters work across all commands:

| Parameter | Default | Description |
|:-|:-|:-|
| `--output` | `table` | Output format: `table`, `json`, or `csv` |
| `--query` | — | Custom JMESPath expression applied to JSON output<br>(mutually exclusive with `--query-preset`) |
| `--query-preset` | — | Named JMESPath query preset for the command<br>(e.g. `portfolio`, `summary`, `full`) |
| `--query-presets-file` | `<config_dir>/query_presets.json` | Optional user JMESPath presets JSON file |
| `--columns` | — | Comma-separated column names to select/reorder in tabular output |
| `--csv-delimiter` | `,` | Single-character CSV delimiter<br>(supports `;`, `tab`, `\t`) |
| `--no-header` | `False` | Omit header row in CSV and table output |
| `--pretty-json` / `--no-pretty-json` | `True` | Pretty-print or compact JSON output |
| `--rich-help` / `--no-rich-help` | `True` | Rich styling for `--help` and terminal tables<br>(auto-disabled when piped) |
| `--auto-login` / `--no-auto-login` | `True` | Automatically log in and save `session.json`<br>when no active session exists |
| `--out` | `stdout` | Write output to a file path instead of `stdout` |
| `--json` | — | Pass command arguments as JSON<br>(inline string, `@file.json`, or `-` for `stdin`) |
| `--allowlist` | `all` | Comma-separated client-side operation allowlist preset(s) |
| `--config-dir` | `~/.config/degiro-connector` | Override base config directory |
| `--config` | `<config_dir>/config.json` | Override non-secret CLI defaults file |
| `--credentials-file` | `<config_dir>/credentials.json` | Override saved credentials file |
| `--device-file` | `<config_dir>/device.json` | Override remembered device file |
| `--session-file` | `<config_dir>/session.json` | Override active session file |
| `--session-id` | — | Explicit `TradingSession.session_id` |
| `--int-account` | — | Explicit DEGIRO `int_account` |
| `--timeout` | `30.0` | HTTP request timeout in seconds |

## 4. Full Command Reference

Prefix every command below with `degiro-connector`; optional parameters are suffixed with `?`.

Run `degiro-connector <command> --help` for full option types, enum values, and defaults.

### 4.1. Setup, Config, Auth & Schema

Manage initial onboarding, inspect configuration, control authentication sessions, and view command JSON Schemas:

| Command | Parameters |
|:-|:-|
| `setup` | `--timeout?`, `--pretty-json?`, `--rich-help?`, `--allowlist?`,<br>`--output?`, `--csv-delimiter?`, `--auto-login?`, `--username?`,<br>`--import-credentials?`, `--clear-credentials?`, `--remember-device?`, `--forget-device?`,<br>`--login?`, `--session-id?`, `--int-account?`, `--wait-in-app?` |
| `config show` | — |
| `auth login` | `--username?`, `--otp?`, `--wait-in-app?`,<br>`--no-save?`, `--print-env?` |
| `auth status` | `--verify?` |
| `auth logout` | — |
| `schema` | `[target]`<br>*(optional command path, e.g. `account.get-update` or `orders.check.limit`)* |

### 4.2. `account`

Inspect account configuration, client details, overviews, downloadable reports, upcoming payments, and incremental updates:

| Command | Parameters |
|:-|:-|
| `account get-config` | — |
| `account get-client-details` | — |
| `account get-info` | — |
| `account get-overview` | `--from-date`, `--to-date` |
| `account get-account-report` | `--country`, `--lang`, `--format?`,<br>`--from-date`, `--to-date` |
| `account get-position-report` | `--country`, `--lang`, `--format?`,<br>`--from-date`, `--to-date` |
| `account get-upcoming-payments` | — |
| `account get-update` | `--request-list`<br>*(JSON array, `@file.json`, or `-`)* |

### 4.3. `portfolio`

Retrieve historical portfolio valuations, returns, and transaction history:

| Command | Parameters |
|:-|:-|
| `portfolio get-value` | `--period` |
| `portfolio get-return` | `--period` |
| `portfolio get-transactions-history` | `--from-date`, `--to-date`,<br>`--group-transactions-by-order?` |

### 4.4. `orders`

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

### 4.5. `products`

Search financial instruments across asset classes, fetch product details and configuration, and list derivative underlyings:

| Command | Parameters |
|:-|:-|
| `products search bonds` | `--bond-issuer-type-id`, `--bond-exchange-id`, `--search-text`,<br>`--offset`, `--limit`, `--require-total`, `--sort-columns`, `--sort-types` |
| `products search etfs` | `--popular-only`, `--input-aggregate-types`, `--input-aggregate-values`,<br>`--search-text`, `--offset`, `--limit`,<br>`--require-total`, `--sort-columns`, `--sort-types` |
| `products search funds` | `--search-text`, `--offset`, `--limit`,<br>`--require-total`, `--sort-columns`, `--sort-types` |
| `products search futures` | `--future-exchange-id`, `--underlying-isin`, `--search-text`,<br>`--offset`, `--limit`, `--require-total`, `--sort-columns`, `--sort-types` |
| `products search leverageds` | `--popular-only`, `--input-aggregate-types`, `--input-aggregate-values`,<br>`--search-text`, `--offset`, `--limit`, `--require-total`,<br>`--sort-columns`, `--sort-types`, `--underlying-product-id?`, `--shortlong?` |
| `products search lookup` | `--search-text`, `--limit?`, `--offset?`, `--product-type-id?` |
| `products search options` | `--input-aggregate-types`, `--input-aggregate-values`, `--option-exchange-id`,<br>`--underlying-isin`, `--search-text`, `--offset`, `--limit`,<br>`--require-total`, `--sort-columns`, `--sort-types` |
| `products search stocks` | `--exchange-id?`, `--is-in-us-green-list?`, `--index-id?`, `--stock-country-id?`,<br>`--search-text?`, `--offset?`, `--limit?`, `--require-total?`,<br>`--sort-columns?`, `--sort-types?` |
| `products search warrants` | `--search-text`, `--offset`, `--limit`,<br>`--require-total`, `--sort-columns`, `--sort-types` |
| `products get-info` | `--product-ids` *(repeatable)* |
| `products get-config` | — |
| `products get-underlyings` | `--future-exchange-id?`, `--option-exchange-id?` |

### 4.6. `company`

Fetch company fundamentals, financial statements, analyst estimates, and public company logos:

| Command | Parameters | Auth |
|:-|:-|:-|
| `company get-profile` | `--product-isin` | Yes |
| `company get-ratios` | `--product-isin` | Yes |
| `company get-financial-statements` | `--product-isin` | Yes |
| `company get-estimates-summaries` | `--product-isin` | Yes |
| `company get-company-logo` | `--product-isin`, `--request-timeout?`<br>*(requires `--out`)* | No |
| `company get-company-logo-url` | `--product-isin` | No |

### 4.7. `news`

Query economic and earnings calendars, latest headlines, company-specific news, and top news previews:

| Command | Parameters |
|:-|:-|
| `news get-agenda` | `--calendar-type`, `--start-date`, `--end-date`, `--isin?`,<br>`--classifications?`, `--company-name?`, `--countries?`, `--units?`,<br>`--limit?`, `--offset?`, `--sort-column?`, `--sort-type?` |
| `news get-by-company` | `--isin`, `--limit?`, `--offset?`, `--languages` |
| `news get-latest` | `--languages`, `--limit`, `--offset` |
| `news get-top-preview` | `--limit?`, `--category?`, `--product-list?` |

### 4.8. `favorites`

List, create, rename, reorder, and delete watchlists, and manage products within them:

| Command | Parameters |
|:-|:-|
| `favorites get` | — |
| `favorites create` | `--name` |
| `favorites rename` | `--list-id`, `--name` |
| `favorites move` | `--list-id`, `--position` |
| `favorites delete` | `--list-id` |
| `favorites add-product` | `--list-id`, `--product-id` |
| `favorites remove-product` | `--list-id`, `--product-id` |

### 4.9. `notes`

Read, create, edit, and delete personal notes attached to products:

| Command | Parameters |
|:-|:-|
| `notes get` | `--product-id` |
| `notes create` | `--product-id`, `--text` |
| `notes edit` | `--note-id`, `--text` |
| `notes delete` | `--note-id` |

### 4.10. `securities-lending`

Inspect securities lending enrollment status, available report dates, and report snapshots:

| Command | Parameters |
|:-|:-|
| `securities-lending get-status` | — |
| `securities-lending get-report-date` | — |
| `securities-lending get-report-snapshot` | `--date?` |
